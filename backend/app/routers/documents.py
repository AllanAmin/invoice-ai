"""Upload documents and follow their processing."""
import logging
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.db import get_db
from app.files import FileRejected, save_upload
from app.models import Document, DocumentPage, Invoice, ProcessingEvent, User
from app.page_image import page_image
from app.pipeline import add_event
from app.security import current_user
from app.validation import validate
from app.worker import process_document

log = logging.getLogger(__name__)
# Every endpoint here requires login
router = APIRouter(prefix="/api/documents", tags=["documents"], dependencies=[Depends(current_user)])

Status = Literal["queued", "processing", "completed", "needs_review", "failed"]
MEDIA_TYPES = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png"}


class UploadResult(BaseModel):
    file_name: str
    result: Literal["accepted", "duplicate", "rejected"]
    document_id: int | None = None
    message: str | None = None


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    file_name: str
    file_type: str
    file_size: int
    status: Status
    page_count: int | None
    pages_done: int
    pages_extracted: int
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class DocumentList(BaseModel):
    total: int
    items: list[DocumentOut]


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    stage: str
    message: str | None
    duration_ms: int | None
    created_at: datetime


class DocumentDetail(DocumentOut):
    events: list[EventOut]


class PageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    page_number: int
    sheet_name: str | None
    method: str
    ocr_confidence: float | None
    text: str


class LineItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    description: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None


class IssueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    rule: str
    field: str | None
    severity: Literal["error", "warning"]
    message: str


class InvoiceSummary(BaseModel):
    """null means: not found in the document."""

    model_config = ConfigDict(from_attributes=True)
    id: int
    document_id: int
    page_from: int
    page_to: int
    invoice_number: str | None
    invoice_date: date | None
    supplier_name: str | None
    customer_name: str | None
    currency: str | None
    subtotal: Decimal | None
    tax: Decimal | None
    total: Decimal | None
    needs_review: bool


class InvoiceOut(InvoiceSummary):
    line_items: list[LineItemOut]
    issues: list[IssueOut]


def find(document_id: int, db: Session = Depends(get_db)) -> Document:
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(404, "Document not found")
    return document


def enqueue(db: Session, document: Document) -> None:
    try:
        process_document.delay(document.id)
    except Exception:  # Redis is down: say so instead of leaving it "queued" forever
        log.exception("Cannot queue document %s", document.id)
        document.status, document.error = "failed", "The queue is not available. Try again."
        db.commit()


@router.post("", response_model=list[UploadResult], status_code=202)
def upload(files: list[UploadFile], user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Only saves the files and queues them, so the answer is fast. One bad file does not stop the others."""
    if len(files) > settings.max_files_per_upload:
        raise HTTPException(400, f"Upload at most {settings.max_files_per_upload} files at once")
    results = []
    for file in files:
        name = Path((file.filename or "file").replace("\\", "/")).name.replace("\x00", "")[-255:]
        try:
            path, file_type, size, sha256 = save_upload(file.file, name)
        except FileRejected as error:
            results.append(UploadResult(file_name=name, result="rejected", message=str(error)))
            continue

        existing = db.scalar(select(Document.id).where(Document.sha256 == sha256).limit(1))
        if existing:
            path.unlink()
            message = "This exact file was uploaded before."
            results.append(UploadResult(file_name=name, result="duplicate", document_id=existing, message=message))
            continue

        document = Document(
            uploaded_by=user.id, file_name=name, file_type=file_type, file_size=size,
            sha256=sha256, storage_path=str(path),
        )
        db.add(document)
        db.flush()
        add_event(db, document.id, "queued")
        db.commit()
        enqueue(db, document)
        results.append(UploadResult(file_name=name, result="accepted", document_id=document.id))
    return results


@router.get("", response_model=DocumentList)
def list_documents(
    status: Status | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    query = select(Document)
    if status:
        query = query.where(Document.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    items = db.scalars(query.order_by(Document.id.desc()).limit(limit).offset(offset)).all()
    return {"total": total, "items": items}


@router.get("/{document_id}", response_model=DocumentDetail)
def get_document(document: Document = Depends(find), db: Session = Depends(get_db)):
    events = db.scalars(
        select(ProcessingEvent).where(ProcessingEvent.document_id == document.id).order_by(ProcessingEvent.id)
    ).all()
    return {**DocumentOut.model_validate(document).model_dump(), "events": events}


@router.get("/{document_id}/pages", response_model=list[PageOut])
def get_pages(
    document: Document = Depends(find),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    return db.scalars(
        select(DocumentPage)
        .where(DocumentPage.document_id == document.id)
        .order_by(DocumentPage.page_number)
        .limit(limit)
        .offset(offset)
    ).all()


@router.get("/{document_id}/invoices", response_model=list[InvoiceOut])
def get_invoices(
    document: Document = Depends(find),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    return db.scalars(
        select(Invoice)
        .where(Invoice.document_id == document.id)
        .options(selectinload(Invoice.line_items), selectinload(Invoice.issues))
        .order_by(Invoice.page_from, Invoice.id)
        .limit(limit)
        .offset(offset)
    ).all()


@router.get("/{document_id}/file")
def get_file(document: Document = Depends(find)):
    """The original file. Only PDF, JPG and PNG open in the browser; others download."""
    if not Path(document.storage_path).is_file():
        raise HTTPException(404, "The stored file is missing")
    media_type = MEDIA_TYPES.get(document.file_type)
    return FileResponse(
        document.storage_path,
        filename=document.file_name,
        media_type=media_type or "application/octet-stream",
        content_disposition_type="inline" if media_type else "attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/{document_id}/pages/{page_number}/image")
def get_page_image(page_number: int, document: Document = Depends(find)):
    """One page as a picture, to compare with the extracted values."""
    picture = page_image(Path(document.storage_path), document.file_type, page_number)
    if picture is None:
        raise HTTPException(404, "There is no picture of this page")
    return Response(picture, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.delete("/{document_id}", status_code=204)
def delete_document(document: Document = Depends(find), db: Session = Depends(get_db)):
    """Removes the file and everything read from it."""
    if document.status in ("queued", "processing"):
        raise HTTPException(409, "Wait until the document is finished")
    numbers = [i.number_key for i in document.invoices if i.number_key]
    related = db.scalars(
        select(Invoice.document_id).where(Invoice.number_key.in_(numbers), Invoice.document_id != document.id).distinct()
    ).all()
    path = Path(document.storage_path)
    db.delete(document)
    db.commit()
    path.unlink(missing_ok=True)
    for document_id in related:  # they may no longer be duplicates
        validate(db, document_id)


@router.post("/{document_id}/reprocess", response_model=DocumentOut, status_code=202)
def reprocess(document: Document = Depends(find), db: Session = Depends(get_db)):
    """Try a failed document again. Pages that were read before are kept."""
    # Check and change in one step, so a double click queues it only once
    changed = db.execute(
        update(Document)
        .where(Document.id == document.id, Document.status.in_(["failed", "needs_review"]))
        .values(status="queued", error=None, finished_at=None)
    )
    if changed.rowcount == 0:
        raise HTTPException(409, "Only failed or needs-review documents can be processed again")
    add_event(db, document.id, "queued", "Processing again")
    db.commit()
    db.refresh(document)
    enqueue(db, document)
    return document
