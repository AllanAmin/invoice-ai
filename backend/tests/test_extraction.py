from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app import extraction
from app.columns import read_columns
from app.invoice_data import AIInvoice, from_ai
from app.llm import BadAnswer, LLMUnavailable
from app.models import Document, DocumentPage, Invoice
from app.pipeline import process

TEXT = """Dhaka Paper, Ltd.
Invoice No: INV-2041   Date: 25/01/2026
Bill to: Rahim Traders
Paper A4   10   150.00   1,500.00
Subtotal 1,500.00
VAT 15% 225.00
Total BDT 1,725.00"""


def ai_invoice(**changes) -> dict:
    return {
        "page_from": 1, "page_to": 1, "continues_previous": False,
        "invoice_number": "INV-2041", "invoice_date_text": "25/01/2026",
        "supplier_name": "Dhaka Paper, Ltd.", "customer_name": "Rahim Traders", "currency": "BDT",
        "subtotal": "1,500.00", "taxes": ["225.00"], "adjustments": [], "total": "1,725.00",
        "line_items": [{"description": "Paper A4", "quantity": "10", "unit_price": "150.00", "amount": "1,500.00"}],
        **changes,
    }


def read(**changes):
    return from_ai(AIInvoice(**ai_invoice(**changes)), TEXT, 1, 1)


def test_correct_answer_is_kept():
    data = read()
    assert (data.invoice_number, data.invoice_date) == ("INV-2041", date(2026, 1, 25))
    assert (data.supplier_name, data.customer_name) == ("Dhaka Paper, Ltd.", "Rahim Traders")
    assert (data.subtotal, data.tax, data.total) == (Decimal(1500), Decimal(225), Decimal(1725))
    assert data.currency == "BDT" and data.items[0].quantity == 10
    assert data.notes == []


@pytest.mark.parametrize(
    "field,answer,value",
    [
        ("invoice_number", "INV-9999", "invoice_number"),
        ("supplier_name", "Google Inc", "supplier_name"),
        ("total", "9,999.00", "total"),
        ("taxes", ["225.00", "11.00"], "tax"),
        ("currency", "USD", "currency"),
        ("invoice_date_text", "26/01/2026", "invoice_date"),
    ],
)
def test_invented_values_are_removed_and_reported(field, answer, value):
    data = read(**{field: answer})
    assert getattr(data, value) is None
    assert [(n["field"], n["rule"]) for n in data.notes] == [(value, "not_in_document")]


def test_currency_sign_becomes_a_code():
    data = from_ai(AIInvoice(**ai_invoice(currency="$")), TEXT.replace("BDT ", "$"), 1, 1)
    assert data.currency == "USD" and data.notes == []


def test_missing_values_stay_empty_without_a_note():
    data = read(customer_name=None, subtotal=None, taxes=[], currency=None)
    assert (data.customer_name, data.subtotal, data.tax, data.currency) == (None,) * 4
    assert data.notes == []


# --- whole documents ---------------------------------------------------------


@pytest.fixture
def document(db, user):
    def create(pages: list[str], file_type="pdf", sheets=None) -> Document:
        row = Document(uploaded_by=user.id, file_name="a", file_type=file_type, file_size=1, sha256="x",
                       storage_path="/none", page_count=len(pages))
        row.pages = [
            DocumentPage(page_number=i, method="digital", text=text, sheet_name=sheets and sheets[i - 1])
            for i, text in enumerate(pages, start=1)
        ]
        db.add(row)
        db.commit()
        return row

    return create


@pytest.fixture
def ai(monkeypatch):
    """`answer` gets the page numbers of a request and returns the AI answer."""

    def use(answer):
        asked = []

        def fake(system, text, schema):
            pages = [int(p.split("]")[0]) for p in text.split("[PAGE ")[1:]]
            asked.append(pages)
            return {"invoices": answer(pages)}

        monkeypatch.setattr(extraction, "ask_json", fake)
        return asked

    return use


def run(db, document):
    problems = extraction.extract_document(db, document, lambda: None)
    invoices = db.scalars(select(Invoice).order_by(Invoice.page_from)).all()
    return problems, invoices


def numbered_pages(count):
    return [TEXT.replace("2041", str(3000 + i)) for i in range(1, count + 1)]


def one_per_page(pages):
    return [ai_invoice(page_from=p, page_to=p, invoice_number=f"INV-{3000 + p}") for p in pages]


def test_long_document_is_read_in_parts(db, document, ai):
    asked = ai(one_per_page)
    row = document(numbered_pages(40))
    problems, invoices = run(db, row)
    assert sorted(map(len, asked)) == [10, 15, 15]
    assert problems == [] and [i.page_from for i in invoices] == list(range(1, 41))
    assert row.pages_extracted == 40


def test_invoice_cut_between_two_requests_is_joined(db, document, ai):
    def answer(pages):
        if pages[0] == 1:
            return [ai_invoice(page_from=14, page_to=15, subtotal=None, taxes=[], total=None)]
        return [ai_invoice(page_from=16, page_to=16, continues_previous=True, invoice_number=None)]

    ai(answer)
    problems, [invoice] = run(db, document([TEXT] * 17))
    assert (invoice.page_from, invoice.page_to, invoice.total) == (14, 16, Decimal(1725))
    assert len(invoice.line_items) == 2


def test_next_invoice_is_not_joined_when_both_have_no_number(db, document, ai):
    ai(lambda pages: [ai_invoice(page_from=p, page_to=p, invoice_number=None) for p in pages])
    _, invoices = run(db, document([TEXT] * 16))
    assert len(invoices) == 16


def test_too_long_answer_is_split(db, document, ai):
    def answer(pages):
        if len(pages) > 2 or 5 in pages:
            raise BadAnswer
        return one_per_page(pages)

    ai(answer)
    row = document(numbered_pages(8))
    problems, invoices = run(db, row)
    assert [i.page_from for i in invoices] == [1, 2, 3, 4, 6, 7, 8]
    assert "1 pages: 5" in problems[0]
    assert row.pages_extracted == 7  # page 5 is tried again on reprocess


def test_ai_limit_keeps_finished_work_and_continues_later(db, document, ai, monkeypatch):
    monkeypatch.setattr(extraction.settings, "ai_parallel_requests", 1)
    row = document(numbered_pages(30))

    def limited(pages):
        if pages[0] > 1:
            raise LLMUnavailable("The AI usage limit is reached.")
        return one_per_page(pages)

    ai(limited)
    row.status = "queued"
    db.commit()
    monkeypatch.setattr("app.pipeline.read_pages", lambda *args: [])
    process(row.id)
    db.refresh(row)
    assert row.status == "failed" and "14 of 30" in row.error  # invoice 15 waits: it could continue

    asked = ai(one_per_page)
    row.status = "queued"
    db.commit()
    process(row.id)
    db.refresh(row)
    invoices = db.scalars(select(Invoice)).all()
    assert row.status == "completed"
    assert min(p for pages in asked for p in pages) == 15
    assert sorted(i.page_from for i in invoices) == list(range(1, 31))


def test_file_without_invoice_needs_a_person(db, document, ai):
    ai(lambda pages: [])
    problems, invoices = run(db, document(["Meeting notes"]))
    assert invoices == [] and "No invoice" in problems[0]


# --- Excel and CSV -----------------------------------------------------------


def test_invoice_list_needs_no_ai(db, document, ai):
    asked = ai(lambda pages: [])
    sheet = "Company report\nInvoice No.\tDate\tVendor\tNet Amount\tVAT (15%)\tGrand Total\n" \
            "A-1\t2026-01-05\tDhaka Paper\t100\t15\t115\nA-2\t2026-01-06\tDhaka Paper\t200\t30\t230\n" \
            "Total\t\t\t300\t45\t345"
    problems, invoices = run(db, document([sheet], "xlsx", ["Jan"]))
    assert asked == [] and problems == []
    assert [(i.invoice_number, i.total) for i in invoices][:2] == [("A-1", Decimal(115)), ("A-2", Decimal(230))]
    assert len(invoices) == 2


def test_unknown_sheet_goes_to_the_ai(db, document, ai):
    asked = ai(lambda pages: [ai_invoice()])
    run(db, document([TEXT], "xlsx", ["Form"]))
    assert asked == [[1]]


def test_item_rows_are_grouped():
    [a, b] = read_columns([(1, "Invoice\tItem\tQty\tPrice\tAmount\tTotal\nA\tPen\t2\t5\t10\t30\nA\tBook\t1\t20\t20\t30"),
                           (2, "B\tBag\t1\t50\t50\t50")])
    assert (a.invoice_number, a.total, len(a.items)) == ("A", Decimal(30), 2)
    assert (b.page_from, b.items[0].amount) == (2, Decimal(50))


def test_total_per_item_is_not_the_invoice_total():
    [a] = read_columns([(1, "Invoice\tItem\tTotal\nA\tPen\t10\nA\tBook\t20")])
    assert a.total is None and [i.amount for i in a.items] == [10, 20]


def test_duplicate_rows_stay_visible():
    rows = read_columns([(1, "Invoice\tVendor\tTotal\nA\tX\t10\nA\tX\t10")])
    assert len(rows) == 2


def test_bad_cells_are_reported():
    [a, b] = read_columns([(1, "Invoice\tDate\tTotal\nA\t03/04/2026\tabc\nB\t04/05/2026\t5")])
    assert a.total is None
    assert {n["rule"] for n in a.notes} == {"unreadable", "ambiguous_date"}


def test_one_clear_date_explains_the_column():
    [a, _] = read_columns([(1, "Invoice\tDate\tTotal\nA\t03/04/2026\t1\nB\t25/04/2026\t5")])
    assert a.invoice_date == date(2026, 4, 3) and a.notes == []
