from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.crosscheck import cross_check
from app.models import Document, Invoice, LineItem, ValidationIssue
from app.validation import check_invoice, validate
from tests.conftest import PASSWORD


def make(adjustments=(), notes=(), items=(("10", "150", "1500"),), **changes) -> Invoice:
    values = dict(
        page_from=1, page_to=1, invoice_number="INV-1", invoice_date=date(2026, 1, 5), supplier_name="Dhaka Paper Ltd",
        customer_name="Rahim", currency="BDT", subtotal=D(1500), tax=D(225), total=D(1725),
    )
    invoice = Invoice(**{**values, **changes})
    invoice.ai_result = {"notes": list(notes), "adjustments": [{"label": "x", "amount": a} for a in adjustments]}
    invoice.line_items = [
        LineItem(position=n, quantity=q and D(q), unit_price=p and D(p), amount=a and D(a))
        for n, (q, p, a) in enumerate(items, start=1)
    ]
    return invoice


def rules(invoice, severity=None):
    return [i.rule for i in check_invoice(invoice) if severity in (None, i.severity)]


@pytest.mark.parametrize(
    "good",
    [
        make(),
        make(adjustments=["-100"], total=D(1625)),  # discount after the subtotal
        make(adjustments=["-100"], subtotal=D(1400), tax=D(210), total=D(1610)),  # discount before the subtotal
        make(items=[("10", "172.50", "1725")]),  # prices include tax
        make(subtotal=None, tax=None, total=D(1500)),  # a simple receipt
        make(items=[("3", "33.33", "100"), (None, None, "1400")]),  # rounded unit price
        make(items=[]),
        make(total=D("1725.01")),  # one cent of rounding
    ],
)
def test_correct_invoices_have_no_errors(good):
    assert rules(good) == []


@pytest.mark.parametrize(
    "bad,rule",
    [
        (make(total=D(1752)), "total_mismatch"),
        (make(subtotal=None, tax=None, total=D(1400)), "total_mismatch"),
        (make(items=[("10", "150", "1400"), ("1", "100", "100")]), "line_amount"),
        (make(items=[("10", "120", "1200")]), "lines_mismatch"),
        (make(tax=D(2000), total=D(3500)), "tax_too_high"),
        (make(tax=D(-225), total=D(1275)), "mixed_signs"),
        (make(invoice_date=date.today() + timedelta(days=30)), "future_date"),
        (make(notes=[{"rule": "not_in_document", "field": "total", "message": "m"}], total=None), "not_in_document"),
    ],
)
def test_mistakes_are_errors(bad, rule):
    assert rules(bad, "error") == [rule]


@pytest.mark.parametrize("field", ["invoice_number", "invoice_date", "supplier_name", "total"])
def test_missing_required_field(field):
    assert rules(make(**{field: None}), "error") == ["missing"]


def test_missing_optional_fields_are_warnings():
    invoice = make(customer_name=None, currency=None)
    assert rules(invoice, "error") == [] and rules(invoice, "warning") == ["missing", "missing"]


def test_credit_note_is_a_warning():
    invoice = make(subtotal=D(-1500), tax=D(-225), total=D(-1725), items=[("-10", "150", "-1500")])
    assert rules(invoice) == ["negative_total"]


# --- with the database ---------------------------------------------------------


@pytest.fixture
def add(db, user):
    def create(name, *invoices, status="completed"):
        document = Document(uploaded_by=user.id, file_name=name, file_type=name.split(".")[-1], file_size=1,
                            sha256=name, storage_path="/none", status=status)
        document.invoices = list(invoices)
        db.add(document)
        db.commit()
        return document

    return create


def found(db, rule="duplicate"):
    return db.scalars(select(ValidationIssue.invoice_id).where(ValidationIssue.rule == rule)).all()


def test_duplicate_in_another_file(db, add):
    first = add("a.pdf", make())
    second = add("b.png", make(invoice_number="inv 1", supplier_name="DHAKA PAPER LIMITED", total=D(1700)))
    validate(db, first.id)
    validate(db, second.id)
    assert found(db) == [second.invoices[0].id]
    message = db.scalar(select(ValidationIssue.message).where(ValidationIssue.rule == "duplicate"))
    assert "a.pdf" in message and "1725.00 and 1700.00" in message
    assert first.invoices[0].needs_review is False and second.invoices[0].needs_review is True


def test_later_file_is_flagged_even_if_it_was_checked_first(db, add):
    first = add("a.pdf", make())
    second = add("b.pdf", make())
    validate(db, second.id)
    validate(db, first.id)
    assert found(db) == [second.invoices[0].id]
    db.refresh(second)
    assert second.status == "needs_review"


def test_same_number_from_other_supplier_is_fine(db, add):
    validate(db, add("a.pdf", make(), make(supplier_name="Khulna Steel")).id)
    assert found(db) == []


def test_excel_row_and_pdf_are_not_duplicates(db, add):
    add("a.pdf", make())
    validate(db, add("list.xlsx", make()).id)
    assert found(db) == []


def test_checking_again_replaces_old_issues(db, add):
    document = add("a.pdf", make(total=D(1)))
    validate(db, document.id)
    validate(db, document.id)
    assert len(found(db, "total_mismatch")) == 1
    document.invoices[0].total = D(1725)
    validate(db, document.id)
    assert found(db, "total_mismatch") == [] and document.invoices[0].needs_review is False


# --- cross-check ---------------------------------------------------------------


def test_cross_check(client, user, add):
    pdf = add(
        "a.pdf",
        make(invoice_number="A-1"),
        make(invoice_number="A-2"),
        make(invoice_number="A-O3", supplier_name="Khulna Steel"),  # OCR read 0 as O
        make(invoice_number="A-4"),
    )
    sheet = add(
        "b.xlsx",
        make(invoice_number="a1", supplier_name="DHAKA PAPER LIMITED", customer_name=None),
        make(invoice_number="A-2", total=D(1752)),
        make(invoice_number="A-03", supplier_name="Khulna Steel"),
        make(invoice_number="A-5", total=D(9)),
    )
    client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
    body = {"left_document_id": pdf.id, "right_document_id": sheet.id}
    result = client.post("/api/cross-check", json=body).json()
    assert [result[k] for k in ("match", "different", "only_left", "only_right")] == [1, 2, 1, 1]
    first, second, third, fourth, fifth = result["pairs"]
    assert first["result"] == "match"
    assert first["differences"] == [{"field": "customer_name", "left": "Rahim", "right": None, "kind": "missing"}]
    assert second["differences"] == [{"field": "total", "left": "1725.00", "right": "1752.00", "kind": "different"}]
    assert third["differences"][0]["field"] == "invoice_number"
    assert fourth["left"]["invoice_number"] == "A-4" and fifth["right"]["invoice_number"] == "A-5"


def test_cross_check_uses_every_invoice_once():
    left = [make(), make()]
    right = [make()]
    for number, invoice in enumerate(left + right):
        invoice.id = number
    assert [p.result for p in cross_check(left, right)] == ["match", "only_left"]


def test_cross_check_refuses_bad_requests(client, user, add):
    done, busy = add("a.pdf"), add("b.pdf", status="processing")
    url = "/api/cross-check"
    assert client.post(url, json={"left_document_id": 1, "right_document_id": 2}).status_code == 401
    client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
    for right, status in ((done.id, 400), (999, 404), (busy.id, 409)):
        body = {"left_document_id": done.id, "right_document_id": right}
        assert client.post(url, json=body).status_code == status
