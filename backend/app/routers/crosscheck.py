"""Compare two documents."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crosscheck import cross_check
from app.db import get_db
from app.models import Document, Invoice
from app.routers.documents import InvoiceSummary
from app.security import current_user

router = APIRouter(prefix="/api/cross-check", tags=["cross-check"], dependencies=[Depends(current_user)])


class CrossCheckRequest(BaseModel):
    left_document_id: int
    right_document_id: int


class DifferenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    field: str
    left: str | None
    right: str | None
    kind: Literal["different", "missing"]


class PairOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    result: Literal["match", "different", "only_left", "only_right"]
    left: InvoiceSummary | None
    right: InvoiceSummary | None
    differences: list[DifferenceOut]


class CrossCheckResult(BaseModel):
    match: int = 0
    different: int = 0
    only_left: int = 0
    only_right: int = 0
    pairs: list[PairOut]


@router.post("", response_model=CrossCheckResult)
def compare_documents(body: CrossCheckRequest, db: Session = Depends(get_db)):
    ids = [body.left_document_id, body.right_document_id]
    if ids[0] == ids[1]:
        raise HTTPException(400, "Choose two different documents")
    sides = []
    for document_id in ids:
        document = db.get(Document, document_id)
        if document is None:
            raise HTTPException(404, f"Document {document_id} not found")
        if document.status not in ("completed", "needs_review"):
            # Half-read documents would show invoices as missing that are only not read yet
            raise HTTPException(409, f"'{document.file_name}' is not finished (status: {document.status})")
        sides.append(
            db.scalars(
                select(Invoice).where(Invoice.document_id == document_id).order_by(Invoice.page_from, Invoice.id)
            ).all()
        )
    pairs = [PairOut.model_validate(pair) for pair in cross_check(*sides)]
    counts = {name: sum(p.result == name for p in pairs) for name in ("match", "different", "only_left", "only_right")}
    return CrossCheckResult(**counts, pairs=pairs)
