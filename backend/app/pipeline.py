"""Processes one document from start to finish. Runs inside the worker."""
import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from redis.exceptions import LockError, RedisError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db import SessionLocal, redis_client
from app.extraction import extract_document
from app.models import Document, DocumentPage, Invoice, ProcessingEvent
from app.readers import DocumentError, read_document
from app.search import embed_missing
from app.validation import validate

log = logging.getLogger(__name__)
LOCK_SECONDS = 300


def document_lock(document_id: int):
    """While a worker holds this, no other worker touches the document.
    It ends by itself if the worker dies, which is how we notice a crash."""
    return redis_client.lock(f"document:{document_id}", timeout=LOCK_SECONDS, blocking=False, thread_local=False)


class KeepLock:
    """Renews the lock every minute, because one slow AI answer can take longer than the lock."""

    def __init__(self, lock):
        self.lock = lock
        self.lost = False
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def run(self) -> None:
        while not self.stop.wait(60):
            try:
                self.lock.reacquire()
            except LockError:
                self.lost = True
                return
            except RedisError:
                log.warning("Cannot renew the lock now, trying again")

    def check(self) -> None:
        if self.lost:
            raise LockError("Another worker may own this document now")

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()


def add_event(db: Session, document_id: int, stage: str, message: str | None = None, ms: int | None = None) -> None:
    db.add(ProcessingEvent(document_id=document_id, stage=stage, message=message, duration_ms=ms))


def process(document_id: int) -> None:
    lock = document_lock(document_id)
    if not lock.acquire():
        return
    try:
        with KeepLock(lock) as keeper, SessionLocal() as db:
            document = db.get(Document, document_id)
            if document is None or document.status not in ("queued", "processing"):
                return
            started = time.monotonic()
            document.status, document.error, document.finished_at = "processing", None, None
            add_event(db, document_id, "started")
            db.commit()
            try:
                problems = read_pages(db, document, keeper.check)
                add_event(db, document_id, "text_read", None, round((time.monotonic() - started) * 1000))
                db.commit()
                problems += extract_document(db, document, keeper.check)
                validate(db, document_id)
                doubtful = db.scalar(
                    select(func.count()).where(Invoice.document_id == document_id, Invoice.needs_review)
                )
                document.error = " ".join(problems) or None
                document.status = "needs_review" if problems or doubtful else "completed"
            except LockError:
                raise  # another worker owns the document now: change nothing
            except Exception as error:
                db.rollback()
                if isinstance(error, DocumentError):
                    message = str(error)
                else:
                    log.exception("Document %s failed", document_id)
                    message = "Unexpected error. Try again."
                document.status, document.error = "failed", message
            document.finished_at = datetime.now(timezone.utc)
            took = round((time.monotonic() - started) * 1000)
            add_event(db, document_id, document.status, document.error, took)
            db.commit()
            if document.status != "failed":
                embed_missing(db, document_id)
    finally:
        try:
            lock.release()
        except LockError:
            log.warning("Lock of document %s had already ended", document_id)


def read_pages(db: Session, document: Document, still_mine: Callable[[], None]) -> list[str]:
    """Saves the text of every page. Returns problems to show to the user."""
    # After a crash or retry, continue where we stopped: only failed pages are read again
    db.execute(
        delete(DocumentPage).where(DocumentPage.document_id == document.id, DocumentPage.method == "failed")
    )
    done = set(db.scalars(select(DocumentPage.page_number).where(DocumentPage.document_id == document.id)))
    document.page_count, pages = read_document(Path(document.storage_path), document.file_type, done)
    document.pages_done = len(done)
    db.commit()

    for page in pages:
        still_mine()
        db.add(
            DocumentPage(
                document_id=document.id,
                page_number=page.number,
                sheet_name=page.sheet,
                method=page.method,
                ocr_confidence=page.confidence,
                text=page.text.replace("\x00", ""),  # PostgreSQL cannot store this character
            )
        )
        document.pages_done += 1
        db.commit()

    failed = db.scalar(
        select(func.count()).where(DocumentPage.document_id == document.id, DocumentPage.method == "failed")
    )
    if failed == document.page_count:
        raise DocumentError("No page of this file could be read.")
    return [f"{failed} of {document.page_count} pages could not be read."] if failed else []
