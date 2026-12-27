"""Database tables. One class = one table."""
from datetime import date, datetime
from decimal import Decimal

from pgvector.sqlalchemy import Vector
from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, String, Text, UniqueConstraint, false, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db import Base
from app.values import letters_only, name_key

# Numeric, not float: float cannot store money exactly (0.1 + 0.2 != 0.3)
Money = Numeric(18, 2)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('admin', 'reviewer')", name="ck_users_role"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="reviewer")
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Document(Base):
    """One uploaded file."""

    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'processing', 'completed', 'needs_review', 'failed')",
            name="ck_documents_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    file_name: Mapped[str] = mapped_column(String(255))
    file_type: Mapped[str] = mapped_column(String(10))
    file_size: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64), index=True)  # same file = same hash
    storage_path: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    page_count: Mapped[int | None]
    pages_done: Mapped[int] = mapped_column(default=0)  # text read, for the progress bar
    pages_extracted: Mapped[int] = mapped_column(default=0, server_default="0")  # invoices found
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    finished_at: Mapped[datetime | None]

    pages: Mapped[list["DocumentPage"]] = relationship(cascade="all, delete-orphan")
    invoices: Mapped[list["Invoice"]] = relationship(cascade="all, delete-orphan")


class DocumentPage(Base):
    """Text of one PDF page, image, or spreadsheet sheet."""

    __tablename__ = "document_pages"
    __table_args__ = (UniqueConstraint("document_id", "page_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    page_number: Mapped[int]
    sheet_name: Mapped[str | None] = mapped_column(String(255))
    method: Mapped[str] = mapped_column(String(20))  # digital, ocr or spreadsheet
    ocr_confidence: Mapped[float | None]
    text: Mapped[str] = mapped_column(Text)
    extracted: Mapped[bool] = mapped_column(default=False, server_default=false())


class Invoice(Base):
    """One invoice. A long PDF can hold many. An empty field means "not found"."""

    __tablename__ = "invoices"
    __table_args__ = (Index("ix_invoices_supplier_number", "supplier_name", "invoice_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    page_from: Mapped[int]
    page_to: Mapped[int]
    invoice_number: Mapped[str | None] = mapped_column(String(100))
    invoice_date: Mapped[date | None]
    supplier_name: Mapped[str | None] = mapped_column(String(255))
    customer_name: Mapped[str | None] = mapped_column(String(255))
    currency: Mapped[str | None] = mapped_column(String(3))
    subtotal: Mapped[Decimal | None] = mapped_column(Money)
    tax: Mapped[Decimal | None] = mapped_column(Money)
    total: Mapped[Decimal | None] = mapped_column(Money)
    # Simplified copies for comparing. Set automatically below.
    number_key: Mapped[str | None] = mapped_column(String(255), index=True)
    supplier_key: Mapped[str | None] = mapped_column(String(255))
    customer_key: Mapped[str | None] = mapped_column(String(255))
    ai_result: Mapped[dict | None] = mapped_column(JSONB)  # untouched AI answer, kept for audit
    embedding: Mapped[list[float] | None] = mapped_column(Vector(384), deferred=True)  # for search by meaning
    needs_review: Mapped[bool] = mapped_column(default=False, index=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", name="fk_invoices_reviewed_by"))
    reviewed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    line_items: Mapped[list["LineItem"]] = relationship(
        cascade="all, delete-orphan", order_by="LineItem.position"
    )
    issues: Mapped[list["ValidationIssue"]] = relationship(
        cascade="all, delete-orphan", order_by="ValidationIssue.id"
    )

    @validates("invoice_number", "supplier_name", "customer_name")
    def set_key(self, field: str, value: str | None) -> str | None:
        if field == "invoice_number":
            self.number_key = letters_only(value or "") or None
        else:
            setattr(self, field.replace("_name", "_key"), name_key(value))
        return value


class LineItem(Base):
    __tablename__ = "line_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    position: Mapped[int]
    description: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    amount: Mapped[Decimal | None] = mapped_column(Money)


class ValidationIssue(Base):
    """A problem found by the validation rules."""

    __tablename__ = "validation_issues"
    __table_args__ = (CheckConstraint("severity IN ('error', 'warning')", name="ck_issues_severity"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    rule: Mapped[str] = mapped_column(String(50))
    field: Mapped[str | None] = mapped_column(String(50))
    severity: Mapped[str] = mapped_column(String(10))
    message: Mapped[str] = mapped_column(Text)


class Correction(Base):
    """A value changed by a person: who, when, from what, to what."""

    __tablename__ = "corrections"

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    field: Mapped[str] = mapped_column(String(50))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ProcessingEvent(Base):
    """History of a document: queued, OCR started, failed, retried ..."""

    __tablename__ = "processing_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(30))
    message: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
