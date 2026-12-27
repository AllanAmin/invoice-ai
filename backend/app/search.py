"""Search by meaning: "stationery" also finds an invoice for paper and pens.

Google turns a text into 384 numbers (an embedding). Texts with a similar meaning get similar numbers,
and PostgreSQL (pgvector) finds the nearest ones."""
import logging

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import llm
from app.config import settings
from app.models import Document, Invoice

log = logging.getLogger(__name__)
URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents"
SIZE = 384
PER_REQUEST = 100  # the most Google accepts


def embed(texts: list[str], task: str) -> list[list[float]]:
    """task: RETRIEVAL_DOCUMENT for what is stored, RETRIEVAL_QUERY for what is searched."""
    if not settings.gemini_api_key:
        raise llm.LLMUnavailable("The AI key is not set. Add GEMINI_API_KEY to .env.")
    model = settings.gemini_embedding_model
    body = {
        "requests": [
            {"model": f"models/{model}", "content": {"parts": [{"text": text}]},
             "taskType": task, "outputDimensionality": SIZE}
            for text in texts
        ]
    }
    for _ in range(2):
        try:
            response = llm.client.post(
                URL.format(model=model), json=body, headers={"x-goog-api-key": settings.gemini_api_key}, timeout=20
            )
        except httpx.TransportError as error:
            log.warning("Embedding connection problem: %s", type(error).__name__)
            continue
        if response.status_code == 200:
            vectors = [item["values"] for item in response.json()["embeddings"]]
            if len(vectors) == len(texts):
                return vectors
        log.warning("Embedding answered with status %s", response.status_code)
        if response.status_code < 500:
            break
    raise llm.LLMUnavailable("Search by meaning is not available now. Search by name or number still works.")


def describe(invoice: Invoice) -> str:
    """What the invoice is about, in words. Numbers are left out: the normal search finds those."""
    items = "; ".join(item.description for item in invoice.line_items if item.description)
    parts = [("Supplier", invoice.supplier_name), ("Customer", invoice.customer_name), ("Items", items)]
    return ". ".join(f"{name}: {value}" for name, value in parts if value)[:4000] or "Invoice"


def embed_missing(db: Session, document_id: int | None = None, limit: int = 1000) -> int:
    """Gives invoices their embedding. Search is an extra, so a problem here never fails a document:
    the worker simply tries again later."""
    query = (
        select(Invoice).join(Document)
        .where(Invoice.embedding.is_(None))
        .options(selectinload(Invoice.line_items))
        .order_by(Invoice.id).limit(limit)
    )
    if document_id is not None:
        query = query.where(Invoice.document_id == document_id)
    else:
        query = query.where(Document.status.in_(["completed", "needs_review"]))
    invoices = db.scalars(query).all()
    done = 0
    for start in range(0, len(invoices), PER_REQUEST):
        group = invoices[start:start + PER_REQUEST]
        try:
            vectors = embed([describe(invoice) for invoice in group], "RETRIEVAL_DOCUMENT")
        except llm.LLMUnavailable as error:
            log.warning("Embeddings are postponed: %s", error)
            break
        for invoice, vector in zip(group, vectors):
            invoice.embedding = vector
        db.commit()
        done += len(group)
    return done
