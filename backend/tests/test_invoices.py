from datetime import date
from decimal import Decimal as D

import pytest

from app.models import Document, Invoice
from app.validation import validate
from tests import samples
from tests.conftest import PASSWORD
from tests.test_validation import make


@pytest.fixture
def api(client, user):
    client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
    return client


@pytest.fixture
def add(db, user, tmp_path):
    def create(name, *invoices, status="completed", content=b"x"):
        path = tmp_path / name
        path.write_bytes(content)
        document = Document(uploaded_by=user.id, file_name=name, file_type=name.split(".")[-1], file_size=1,
                            sha256=name, storage_path=str(path), status=status)
        document.invoices = list(invoices)
        db.add(document)
        db.commit()
        if status == "completed":
            validate(db, document.id)
        return document

    return create


def test_login_is_required(client):
    for path in ("/api/stats", "/api/invoices", "/api/invoices/1", "/api/documents/1/pages/1/image"):
        assert client.get(path).status_code == 401
    assert client.patch("/api/invoices/1", json={}).status_code == 401
    assert client.post("/api/invoices/1/check", json={}).status_code == 401
    assert client.delete("/api/documents/1").status_code == 401


def test_correcting_a_value_checks_again_and_keeps_history(api, add, user):
    document = add("a.pdf", make(total=D(1752)))
    url = f"/api/invoices/{document.invoices[0].id}"
    assert api.get(url).json()["needs_review"] is True

    body = api.patch(url, json={"total": "1725.00"}).json()
    assert body["needs_review"] is False and body["issues"] == []
    [change] = body["corrections"]
    assert (change["field"], change["old_value"], change["new_value"], change["user"]) == (
        "total", "1752.00", "1725.00", user.email)
    assert api.get(f"/api/documents/{document.id}").json()["status"] == "completed"


def test_typed_value_replaces_the_ai_doubt(api, add):
    note = {"field": "total", "rule": "not_in_document", "message": "m"}
    document = add("a.pdf", make(total=None, notes=[note]))
    body = api.patch(f"/api/invoices/{document.invoices[0].id}", json={"total": "1725"}).json()
    assert body["issues"] == []


def test_line_items_can_be_corrected(api, add):
    document = add("a.pdf", make(items=[("10", "150", "4500")]))
    items = [{"description": "Paper", "quantity": "10", "unit_price": "150", "amount": "1500"}]
    body = api.patch(f"/api/invoices/{document.invoices[0].id}", json={"line_items": items}).json()
    assert body["issues"] == [] and body["line_items"][0]["description"] == "Paper"
    assert body["corrections"][0]["field"] == "line_items"
    again = api.patch(f"/api/invoices/{document.invoices[0].id}", json={"line_items": items}).json()
    assert len(again["corrections"]) == 1  # nothing changed, nothing to remember


def test_check_while_typing_saves_nothing(api, add):
    # A scan where 1,320 was read as 4,320: the line and the subtotal are both wrong
    items = [("4", "350", "1400.00"), ("6", "220", "4320.00")]
    document = add("a.pdf", make(items=items, subtotal=D("2720.00"), tax=D(408), total=D(3128)))
    url = f"/api/invoices/{document.invoices[0].id}"
    before = api.get(url).json()
    assert [i["rule"] for i in before["issues"]] == ["line_amount", "lines_mismatch"]

    def check(amount):
        lines = [{"quantity": "4", "unit_price": "350", "amount": "1400"},
                 {"quantity": "6", "unit_price": "220", "amount": amount}]
        return api.post(f"{url}/check", json={"line_items": lines}).json()

    assert check("1320") == []
    assert check("4320") == before["issues"]  # wrong again: the same messages come back
    assert api.get(url).json() == before


def test_check_while_typing_finds_duplicates(api, add):
    add("a.pdf", make(invoice_number="A-1"))
    document = add("b.pdf", make(invoice_number="A-2"))
    url = f"/api/invoices/{document.invoices[0].id}/check"
    assert [i["rule"] for i in api.post(url, json={"invoice_number": "A-1"}).json()] == ["duplicate"]
    assert api.post(url, json={}).json() == []


def test_approve_keeps_the_problem_visible(api, add, user):
    document = add("a.pdf", make(invoice_number=None))
    url = f"/api/invoices/{document.invoices[0].id}"
    body = api.patch(url, json={"approve": True}).json()
    assert body["needs_review"] is False and body["reviewed_by"] == user.email
    assert body["issues"][0]["rule"] == "missing"
    body = api.patch(url, json={"total": "9"}).json()
    assert body["needs_review"] is True and body["reviewed_by"] is None


@pytest.mark.parametrize("bad", [{"total": "abc"}, {"currency": "taka"}, {"invoice_number": " "}, {"id": 5}])
def test_bad_corrections_are_refused(api, add, bad):
    document = add("a.pdf", make())
    assert api.patch(f"/api/invoices/{document.invoices[0].id}", json=bad).status_code == 422


def test_no_corrections_while_processing(api, add):
    document = add("a.pdf", make(), status="processing")
    assert api.patch(f"/api/invoices/{document.invoices[0].id}", json={"total": "1"}).status_code == 409
    assert api.delete(f"/api/documents/{document.id}").status_code == 409


def test_list_and_stats(api, add):
    add("a.pdf", make(invoice_number="A-1"), make(invoice_number="A_2", total=D(1)))
    add("b.xlsx", make(invoice_number="B-3", currency="USD", supplier_name="Khulna Steel", invoice_date=date(2026, 2, 1)))
    assert api.get("/api/invoices").json()["total"] == 3
    waiting = api.get("/api/invoices", params={"needs_review": True}).json()
    assert [(i["invoice_number"], i["problems"], i["file_name"]) for i in waiting["items"]] == [("A_2", 1, "a.pdf")]
    assert api.get("/api/invoices", params={"q": "khulna"}).json()["total"] == 1
    assert api.get("/api/invoices", params={"q": "A_"}).json()["total"] == 1  # _ is not a wildcard
    body = api.get("/api/stats").json()
    assert body["documents"] == {"needs_review": 1, "completed": 1}
    assert (body["invoices"], body["needs_review"], body["problems"]) == (3, 1, {"total_mismatch": 1})
    assert body["totals"] == {"BDT": "1726.00", "USD": "1725.00"}


def test_delete_removes_file_and_duplicate_warning(api, add, db):
    first, second = add("a.pdf", make()), add("b.pdf", make())
    url = f"/api/invoices/{second.invoices[0].id}"
    assert api.get(url).json()["issues"][0]["rule"] == "duplicate"
    path = first.storage_path
    assert api.delete(f"/api/documents/{first.id}").status_code == 204
    assert api.get(f"/api/documents/{first.id}").status_code == 404
    assert api.get(url).json()["issues"] == []
    from pathlib import Path
    assert not Path(path).exists()
    assert db.query(Invoice).count() == 1


@pytest.mark.parametrize(
    "name,content,pages",
    [("a.pdf", samples.digital_pdf(2), 2), ("a.png", samples.image_bytes(samples.image()), 1)],
)
def test_page_picture(api, add, name, content, pages):
    document = add(name, content=content)
    url = f"/api/documents/{document.id}/pages/{{}}/image"
    response = api.get(url.format(pages))
    assert response.status_code == 200 and response.content.startswith(b"\xff\xd8")
    assert api.get(url.format(pages + 1)).status_code == 404
    assert api.get(url.format(0)).status_code == 404


def test_excel_has_no_picture(api, add):
    document = add("a.xlsx", content=samples.xlsx())
    assert api.get(f"/api/documents/{document.id}/pages/1/image").status_code == 404
