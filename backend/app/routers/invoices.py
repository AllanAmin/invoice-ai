"""Look at one invoice, correct it, approve it. And the numbers for the dashboard."""
import json
import logging
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.db import get_db
from app.llm import LLMUnavailable
from app.models import Correction, Document, Invoice, LineItem, User, ValidationIssue
from app.routers.documents import InvoiceOut, InvoiceSummary, IssueOut
from app.search import embed
from app.security import current_user
from app.validation import check_invoice, find_duplicates, validate
from app.worker import make_embeddings

log = logging.getLogger(__name__)
# Measured with real invoices: right answers are at 0.21-0.37, nonsense questions start at 0.40.
# Further away than this is not a useful answer.
MAX_DISTANCE = 0.39
MARGIN = 0.03  # and not much further away than the best answer

router = APIRouter(prefix="/api", tags=["invoices"], dependencies=[Depends(current_user)])

Amount = Annotated[Decimal, Field(max_digits=16, decimal_places=2)]
Exact = Annotated[Decimal, Field(max_digits=18, decimal_places=4)]


def short_text(limit: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=limit)]


class InvoiceRow(InvoiceSummary):
    file_name: str
    problems: int


class InvoiceList(BaseModel):
    total: int
    items: list[InvoiceRow]


class CorrectionOut(BaseModel):
    field: str
    old_value: str | None
    new_value: str | None
    user: str
    created_at: datetime


class InvoiceDetail(InvoiceOut):
    file_name: str
    file_type: str
    reviewed_by: str | None
    reviewed_at: datetime | None
    corrections: list[CorrectionOut]


class LineItemIn(BaseModel):
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None
    quantity: Exact | None = None
    unit_price: Exact | None = None
    amount: Amount | None = None


class InvoiceUpdate(BaseModel):
    """Send only what changes. approve = "a person looked at it and it is right"."""

    model_config = ConfigDict(extra="forbid")
    invoice_number: short_text(100) | None = None
    invoice_date: date | None = None
    supplier_name: short_text(255) | None = None
    customer_name: short_text(255) | None = None
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] | None = None
    subtotal: Amount | None = None
    tax: Amount | None = None
    total: Amount | None = None
    line_items: Annotated[list[LineItemIn], Field(max_length=1000)] | None = None
    approve: bool = False


class Stats(BaseModel):
    documents: dict[str, int]
    invoices: int
    needs_review: int
    problems: dict[str, int]
    totals: dict[str, Decimal]


@router.get("/stats", response_model=Stats)
def stats(db: Session = Depends(get_db)):
    def counts(query) -> dict:
        return {key: value for key, value in db.execute(query)}

    return Stats(
        documents=counts(select(Document.status, func.count()).group_by(Document.status)),
        invoices=db.scalar(select(func.count(Invoice.id))),
        needs_review=db.scalar(select(func.count(Invoice.id)).where(Invoice.needs_review)),
        problems=counts(
            select(ValidationIssue.rule, func.count())
            .join(Invoice)
            .where(Invoice.needs_review, ValidationIssue.severity == "error")
            .group_by(ValidationIssue.rule)
            .order_by(func.count().desc())
        ),
        # Money in different currencies must not be added together
        totals=counts(
            select(Invoice.currency, func.sum(Invoice.total))
            .where(Invoice.currency.is_not(None), Invoice.total.is_not(None))
            .group_by(Invoice.currency)
            .order_by(func.count().desc())
        ),
    )


@router.get("/invoices", response_model=InvoiceList)
def list_invoices(
    needs_review: bool | None = None,
    q: str | None = Query(None, max_length=200, description="What to look for"),
    by: Literal["text", "meaning"] = Query(
        "text", description="text: part of the number, a name or a line. meaning: the nearest topics, best first"),
    date_from: date | None = None,
    date_to: date | None = None,
    total_from: Decimal | None = None,
    total_to: Decimal | None = None,
    currency: str | None = Query(None, min_length=3, max_length=3),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    query = select(Invoice, Document.file_name).join(Document)
    if needs_review is not None:
        query = query.where(Invoice.needs_review == needs_review)
    if date_from:
        query = query.where(Invoice.invoice_date >= date_from)
    if date_to:
        query = query.where(Invoice.invoice_date <= date_to)
    if total_from is not None:
        query = query.where(Invoice.total >= total_from)
    if total_to is not None:
        query = query.where(Invoice.total <= total_to)
    if currency:
        query = query.where(Invoice.currency == currency.upper())
    order = [Invoice.id.desc()]
    text = (q or "").strip()
    if text and by == "meaning":
        try:
            [wanted] = embed([text], "RETRIEVAL_QUERY")
        except LLMUnavailable as error:
            raise HTTPException(503, str(error)) from None
        distance = Invoice.embedding.cosine_distance(wanted)
        best = db.scalar(select(func.min(distance)).where(Invoice.id.in_(query.with_only_columns(Invoice.id))))
        query = query.where(distance <= min(MAX_DISTANCE, (best or 0) + MARGIN))
        order = [distance, Invoice.id.desc()]
    elif text:
        columns = (Invoice.invoice_number, Invoice.supplier_name, Invoice.customer_name)
        query = query.where(
            or_(
                *(column.icontains(text, autoescape=True) for column in columns),
                Invoice.line_items.any(LineItem.description.icontains(text, autoescape=True)),
            )
        )
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.execute(
        query.options(selectinload(Invoice.issues)).order_by(*order).limit(limit).offset(offset)
    ).all()
    items = [
        {**InvoiceSummary.model_validate(invoice).model_dump(), "file_name": name,
         "problems": sum(issue.severity == "error" for issue in invoice.issues)}
        for invoice, name in rows
    ]
    return {"total": total, "items": items}


def detail(db: Session, invoice_id: int) -> InvoiceDetail:
    invoice = db.get(Invoice, invoice_id, populate_existing=True)
    if invoice is None:
        raise HTTPException(404, "Invoice not found")
    document = db.get(Document, invoice.document_id)
    changes = db.execute(
        select(Correction, User.email).join(User).where(Correction.invoice_id == invoice_id).order_by(Correction.id.desc())
    ).all()
    reviewer = db.get(User, invoice.reviewed_by) if invoice.reviewed_by else None
    return InvoiceDetail(
        **InvoiceOut.model_validate(invoice).model_dump(),
        file_name=document.file_name,
        file_type=document.file_type,
        reviewed_by=reviewer.email if reviewer else None,
        reviewed_at=invoice.reviewed_at,
        corrections=[
            CorrectionOut(field=c.field, old_value=c.old_value, new_value=c.new_value, user=email, created_at=c.created_at)
            for c, email in changes
        ],
    )


@router.get("/invoices/{invoice_id}", response_model=InvoiceDetail)
def get_invoice(invoice_id: int, db: Session = Depends(get_db)):
    return detail(db, invoice_id)


def items_text(items: list) -> str:
    """The lines as short text for the history."""
    return json.dumps(
        [[i.description, *(None if v is None else f"{v.normalize():f}" for v in (i.quantity, i.unit_price, i.amount))]
         for i in items],
        ensure_ascii=False,
    )


def apply_changes(db: Session, invoice_id: int, body: InvoiceUpdate, user: User) -> tuple[Invoice, set[str]]:
    """Puts the typed values into the invoice and remembers what changed. The caller commits, or not."""
    # Locked, so two people saving at once do not mix their changes
    invoice = db.get(Invoice, invoice_id, with_for_update=True)
    if invoice is None:
        raise HTTPException(404, "Invoice not found")
    if db.get(Document, invoice.document_id).status in ("queued", "processing"):
        raise HTTPException(409, "The document is still being processed")

    changed = set()

    def remember(field: str, old: str | None, new: str | None) -> None:
        changed.add(field)
        db.add(Correction(invoice_id=invoice.id, user_id=user.id, field=field, old_value=old, new_value=new))

    for field in body.model_fields_set - {"approve", "line_items"}:
        old, new = getattr(invoice, field), getattr(body, field)
        if old != new:
            remember(field, None if old is None else str(old), None if new is None else str(new))
            setattr(invoice, field, new)
    if "line_items" in body.model_fields_set:
        new_items = [LineItem(position=n, **item.model_dump()) for n, item in enumerate(body.line_items or [], start=1)]
        old_text, new_text = items_text(invoice.line_items), items_text(new_items)
        if old_text != new_text:
            remember("line_items", old_text, new_text)
            invoice.line_items = new_items

    if changed & {"supplier_name", "customer_name", "line_items"}:
        invoice.embedding = None  # it describes the old values
    if changed:
        # The doubt about a value is gone once a person has typed it. The AI answer itself is kept.
        result = dict(invoice.ai_result or {})
        result["notes"] = [note for note in result.get("notes", []) if note["field"] not in changed]
        invoice.ai_result = result
        invoice.reviewed_by = invoice.reviewed_at = None  # an old approval was for the old values
    return invoice, changed


@router.post("/invoices/{invoice_id}/check", response_model=list[IssueOut])
def check_changes(
    invoice_id: int, body: InvoiceUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """The problems the invoice would have with these values. Nothing is saved."""
    invoice, _ = apply_changes(db, invoice_id, body, user)
    db.flush()
    db.expire_all()  # read the values back with the same rounding as saved ones
    issues = check_invoice(invoice) + list(find_duplicates(db, [invoice]).values())
    answer = [IssueOut.model_validate(issue) for issue in issues]
    db.rollback()
    return answer


@router.patch("/invoices/{invoice_id}", response_model=InvoiceDetail)
def correct_invoice(
    invoice_id: int, body: InvoiceUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    invoice, changed = apply_changes(db, invoice_id, body, user)
    if body.approve:
        invoice.reviewed_by, invoice.reviewed_at = user.id, datetime.now(timezone.utc)
    document_id = invoice.document_id
    db.commit()
    validate(db, document_id)
    if changed:
        try:
            make_embeddings.delay()
        except Exception:  # Redis is down: the correction is saved, and the worker finds it later
            log.exception("Cannot queue the embeddings")
    return detail(db, invoice_id)
