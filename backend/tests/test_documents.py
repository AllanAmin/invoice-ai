from pathlib import Path

import pytest
from redis.exceptions import ConnectionError
from sqlalchemy import select

from app import pipeline, worker
from app.models import Document, DocumentPage, ProcessingEvent
from app.pipeline import document_lock, process
from app.readers import Page
from app.routers import documents
from tests import samples
from tests.conftest import PASSWORD

URL = "/api/documents"


@pytest.fixture
def queued(monkeypatch):
    """Collects the queued ids instead of sending them to the real worker."""
    ids = []
    monkeypatch.setattr(worker.process_document, "delay", ids.append)
    return ids


@pytest.fixture(autouse=True)
def no_extraction(monkeypatch):
    """These tests are about files and text. test_extraction.py covers the AI part."""
    monkeypatch.setattr(pipeline, "extract_document", lambda *args: [])


@pytest.fixture
def api(client, user, queued):
    client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
    return client


def upload(api, *files):
    response = api.post(URL, files=[("files", file) for file in files])
    assert response.status_code == 202, response.text
    return response.json()


def test_everything_requires_login(client):
    assert client.get(URL).status_code == 401
    assert client.post(URL, files=[("files", ("a.csv", b"a,b"))]).status_code == 401
    for path in ("/1", "/1/pages", "/1/file"):
        assert client.get(URL + path).status_code == 401
    assert client.post(URL + "/1/reprocess").status_code == 401


def test_upload_process_and_read(api, queued):
    [result] = upload(api, ("invoice.pdf", samples.digital_pdf(2)))
    assert result["result"] == "accepted"
    assert queued == [result["document_id"]]
    url = f"{URL}/{result['document_id']}"
    assert api.get(url).json()["status"] == "queued"

    process(result["document_id"])

    body = api.get(url).json()
    assert (body["status"], body["page_count"], body["pages_done"]) == ("completed", 2, 2)
    assert [e["stage"] for e in body["events"]] == ["queued", "started", "text_read", "completed"]
    assert body["events"][-1]["duration_ms"] >= 0
    assert "storage_path" not in body
    pages = api.get(url + "/pages", params={"limit": 1, "offset": 1}).json()
    assert [p["page_number"] for p in pages] == [2]
    assert "INV-2041" in pages[0]["text"]


def test_one_bad_file_does_not_stop_the_others(api, queued):
    results = upload(
        api,
        ("good.csv", b"a,b\n1,2\n"),
        ("virus.exe", b"MZ"),
        ("fake.pdf", b"MZ this is a program"),
        ("empty.csv", b""),
        ("good.csv", b"a,b\n1,2\n"),
    )
    assert [r["result"] for r in results] == ["accepted", "rejected", "rejected", "rejected", "duplicate"]
    assert results[4]["document_id"] == results[0]["document_id"]
    assert len(queued) == 1


def test_file_name_cannot_escape_the_storage_folder(api, db):
    [result] = upload(api, ("../../etc/evil.csv", b"a,b\n1,2\n"))
    assert result["file_name"] == "evil.csv"
    path = Path(db.get(Document, result["document_id"]).storage_path)
    assert path.parent == Path(documents.settings.storage_dir)
    assert "evil" not in path.name


def test_too_large_file_is_rejected_and_removed(api, monkeypatch):
    before = set(Path(documents.settings.storage_dir).iterdir())
    monkeypatch.setattr(documents.settings, "max_file_mb", 0)
    [result] = upload(api, ("big.csv", b"a,b\n1,2\n"))
    assert result["result"] == "rejected" and "larger" in result["message"]
    assert set(Path(documents.settings.storage_dir).iterdir()) == before


def test_too_large_request(api, monkeypatch):
    monkeypatch.setattr(documents.settings, "max_request_mb", 0)
    assert api.post(URL, files=[("files", ("a.csv", b"a,b"))]).status_code == 413


def test_list_filter(api):
    [a, b] = upload(api, ("a.csv", b"a,1\n"), ("b.pdf", b"%PDF-broken"))
    process(a["document_id"])
    process(b["document_id"])
    assert api.get(URL).json()["total"] == 2
    failed = api.get(URL, params={"status": "failed"}).json()
    assert failed["total"] == 1
    assert "damaged" in failed["items"][0]["error"]
    assert api.get(URL, params={"status": "nonsense"}).status_code == 422


def test_original_file_can_be_downloaded(api):
    [result] = upload(api, ("a.csv", b"a,1\n"))
    response = api.get(f"{URL}/{result['document_id']}/file")
    assert response.content == b"a,1\n"
    assert response.headers["content-disposition"].startswith("attachment")
    assert response.headers["x-content-type-options"] == "nosniff"


def test_unknown_document(api):
    assert api.get(f"{URL}/999").status_code == 404


def test_queue_down_is_reported(api, monkeypatch):
    def broken(document_id):
        raise ConnectionError

    monkeypatch.setattr(worker.process_document, "delay", broken)
    [result] = upload(api, ("a.csv", b"a,1\n"))
    body = api.get(f"{URL}/{result['document_id']}").json()
    assert body["status"] == "failed" and "queue" in body["error"]


def test_reprocess_reads_only_the_failed_page(api, queued, monkeypatch):
    [result] = upload(api, ("a.pdf", samples.digital_pdf(3)))
    document_id = result["document_id"]
    skips = []

    def fake_read(path, file_type, skip):
        skips.append(set(skip))
        method = "failed" if len(skips) == 1 else "digital"
        pages = [Page(1, "digital", "one"), Page(2, method, "two"), Page(3, "digital", "three")]
        return 3, iter([p for p in pages if p.number not in skip])

    monkeypatch.setattr(pipeline, "read_document", fake_read)
    process(document_id)
    body = api.get(f"{URL}/{document_id}").json()
    assert body["status"] == "needs_review" and "1 of 3" in body["error"]

    assert api.post(f"{URL}/{document_id}/reprocess").status_code == 202
    assert api.post(f"{URL}/{document_id}/reprocess").status_code == 409  # double click
    process(document_id)
    body = api.get(f"{URL}/{document_id}").json()
    assert (body["status"], body["pages_done"], body["error"]) == ("completed", 3, None)
    assert skips == [set(), {1, 3}]
    assert len(queued) == 2


def test_two_workers_do_not_process_the_same_document(api, db):
    [result] = upload(api, ("a.csv", b"a,1\n"))
    lock = document_lock(result["document_id"])
    assert lock.acquire()
    process(result["document_id"])
    assert db.get(Document, result["document_id"]).status == "queued"
    lock.release()


def test_unexpected_error_hides_details(api, monkeypatch):
    def broken(*args):
        raise ValueError("secret internal detail")

    monkeypatch.setattr(pipeline, "read_document", broken)
    [result] = upload(api, ("a.csv", b"a,1\n"))
    process(result["document_id"])
    body = api.get(f"{URL}/{result['document_id']}").json()
    assert body["status"] == "failed" and "secret" not in body["error"]


def test_crashed_worker_is_recovered_then_given_up(api, queued, db):
    [result] = upload(api, ("a.csv", b"a,1\n"))
    document = db.get(Document, result["document_id"])
    document.status = "processing"  # as a crashed worker leaves it
    db.commit()
    queued.clear()

    lock = document_lock(document.id)
    lock.acquire()
    worker.recover_stuck()
    assert queued == []  # someone is still working on it
    lock.release()

    worker.recover_stuck()
    worker.recover_stuck()
    assert queued == [document.id, document.id]
    worker.recover_stuck()
    db.refresh(document)
    assert document.status == "failed"


def test_continue_after_a_crash(api, db):
    [result] = upload(api, ("a.pdf", samples.digital_pdf(3)))
    document = db.get(Document, result["document_id"])
    document.status = "processing"
    db.add(DocumentPage(document_id=document.id, page_number=1, method="digital", text="already read"))
    db.commit()
    process(document.id)
    texts = db.scalars(select(DocumentPage.text).order_by(DocumentPage.page_number)).all()
    assert len(texts) == 3 and texts[0] == "already read"
    assert db.scalar(select(ProcessingEvent.stage).order_by(ProcessingEvent.id.desc())) == "completed"
