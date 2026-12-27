import httpx
import pytest

from app import llm, search
from app.models import Invoice, LineItem
from app.search import SIZE, embed_missing
from tests.test_invoices import add, api  # noqa: F401 (fixtures)
from tests.test_validation import make

TOPICS = ["paper", "steel", "tea"]


def vector(text):
    """A pretend embedding: one direction per topic."""
    values = [0.01] * SIZE
    for i, topic in enumerate(TOPICS):
        values[i] = float(topic in text.lower())
    return values


@pytest.fixture
def google(monkeypatch):
    requests = []

    def handle(request):
        import json
        body = json.loads(request.content)
        requests.append(body)
        texts = [r["content"]["parts"][0]["text"] for r in body["requests"]]
        return httpx.Response(200, json={"embeddings": [{"values": vector(t)} for t in texts]})

    monkeypatch.setattr(llm, "client", httpx.Client(transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(search.settings, "gemini_api_key", "secret-key")
    return requests


def about(number, item, **values):
    invoice = make(invoice_number=number, **values)
    invoice.line_items = [LineItem(position=1, description=item)]
    return invoice


def numbers(response):
    assert response.status_code == 200, response.text
    return [i["invoice_number"] for i in response.json()["items"]]


def test_nearest_meaning_comes_first(api, add, db, google):  # noqa: F811
    add("a.pdf", about("P", "A4 paper", supplier_name="One"), about("S", "Steel rod", supplier_name="Two"),
        about("T", "Black tea", supplier_name="Three"))
    assert embed_missing(db) == 3
    assert embed_missing(db) == 0  # nothing left to do
    assert google[0]["requests"][0]["taskType"] == "RETRIEVAL_DOCUMENT"
    assert numbers(api.get("/api/invoices", params={"q": "something with steel", "by": "meaning"})) == ["S"]
    assert google[-1]["requests"][0]["taskType"] == "RETRIEVAL_QUERY"


def test_filters_work_with_both_searches(api, add, db, google):  # noqa: F811
    from datetime import date
    add("a.pdf", about("OLD", "paper", invoice_date=date(2025, 5, 1)),
        about("NEW", "paper", invoice_date=date(2026, 5, 1), currency="USD"))
    embed_missing(db)
    for by in ("text", "meaning"):
        ask = lambda **p: numbers(api.get("/api/invoices", params={"q": "paper", "by": by, **p}))  # noqa: E731, B023
        assert sorted(ask()) == ["NEW", "OLD"]
        assert ask(date_from="2026-01-01") == ["NEW"]
        assert ask(date_to="2025-12-31") == ["OLD"]
        assert ask(currency="usd") == ["NEW"]
        assert ask(total_from="1726") == [] and len(ask(total_to="1725")) == 2


def test_correction_updates_the_embedding(api, add, db, google):  # noqa: F811
    document = add("a.pdf", about("P", "paper"))
    embed_missing(db)
    api.patch(f"/api/invoices/{document.invoices[0].id}", json={"line_items": [{"description": "tea"}]})
    db.expire_all()
    assert db.query(Invoice).one().embedding is None  # the worker makes a new one
    embed_missing(db)
    assert numbers(api.get("/api/invoices", params={"q": "tea", "by": "meaning"})) == ["P"]


def test_google_problem_is_harmless(api, add, db, monkeypatch):  # noqa: F811
    add("a.pdf", about("P", "paper"))
    monkeypatch.setattr(search.settings, "gemini_api_key", "secret-key")
    monkeypatch.setattr(llm, "client", httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429))))
    assert embed_missing(db) == 0
    assert api.get("/api/invoices", params={"q": "paper", "by": "meaning"}).status_code == 503
    assert numbers(api.get("/api/invoices", params={"q": "paper"})) == ["P"]
