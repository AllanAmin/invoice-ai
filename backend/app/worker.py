"""The background worker. Celery takes jobs from Redis and runs the functions below."""
from celery import Celery
from sqlalchemy import func, select

from app.config import settings
from app.db import SessionLocal
from app.models import Document, ProcessingEvent
from app.pipeline import add_event, document_lock, process
from app.search import embed_missing

MAX_RECOVERIES = 2

celery = Celery("invoice-ai", broker=settings.redis_url)
celery.conf.update(
    task_ignore_result=True,  # results are in PostgreSQL
    worker_prefetch_multiplier=1,  # take one job at a time, so a long file does not hold others back
    broker_connection_retry_on_startup=True,
    task_soft_time_limit=3 * 60 * 60,
    beat_schedule={
        "recover": {"task": "recover_stuck", "schedule": 120},
        "embeddings": {"task": "make_embeddings", "schedule": 300, "options": {"expires": 280}},
    },
)


@celery.task(name="process_document")
def process_document(document_id: int) -> None:
    process(document_id)


@celery.task(name="make_embeddings")
def make_embeddings() -> None:
    """Every 5 minutes, and after a correction: invoices that have no embedding yet."""
    with SessionLocal() as db:
        embed_missing(db)


@celery.task(name="recover_stuck")
def recover_stuck() -> None:
    """Every 2 minutes: find documents whose worker crashed and queue them again."""
    with SessionLocal() as db:
        for document in db.scalars(select(Document).where(Document.status == "processing")):
            if document_lock(document.id).locked():
                continue  # a worker is busy with it
            db.refresh(document)
            if document.status != "processing":
                continue  # it finished just now
            tries = db.scalar(
                select(func.count()).where(
                    ProcessingEvent.document_id == document.id, ProcessingEvent.stage == "recovered"
                )
            )
            if tries >= MAX_RECOVERIES:  # this file crashes the worker every time
                document.status, document.error = "failed", "Processing stopped several times."
                add_event(db, document.id, "failed", document.error)
                db.commit()
                continue
            add_event(db, document.id, "recovered", "The worker stopped. Continuing.")
            db.commit()
            process_document.delay(document.id)
