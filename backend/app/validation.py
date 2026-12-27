"""Checks every invoice: missing values, wrong sums, duplicates.

"error"   = a person must look at it (needs_review)
"warning" = shown, but does not stop the invoice
"""
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session, selectinload

from app.models import Document, Invoice, ValidationIssue

CENT = Decimal("0.01")
SPREADSHEETS = ("xlsx", "xls", "csv")
REQUIRED = {
    "invoice_number": ("error", "Invoice number"),
    "invoice_date": ("error", "Invoice date"),
    "supplier_name": ("error", "Supplier name"),
    "total": ("error", "Total"),
    "customer_name": ("warning", "Customer name"),
    "currency": ("warning", "Currency"),
}


@dataclass
class Issue:
    rule: str
    field: str | None
    severity: str
    message: str


def check_invoice(invoice: Invoice) -> list[Issue]:
    """Every check that needs only this one invoice."""
    details = invoice.ai_result or {}
    # Doubts from the extraction, such as a value the AI gave that is not in the document
    issues = [Issue(n["rule"], n["field"], "error", n["message"]) for n in details.get("notes", [])]
    noted = {issue.field for issue in issues}
    for field, (severity, label) in REQUIRED.items():
        if getattr(invoice, field) is None and field not in noted:
            issues.append(Issue("missing", field, severity, f"{label} was not found."))
    adjustments = sum((Decimal(a["amount"]) for a in details.get("adjustments", [])), Decimal(0))
    return issues + check_values(invoice) + check_sums(invoice, adjustments)


def check_values(invoice: Invoice) -> list[Issue]:
    issues = []
    if invoice.invoice_date and invoice.invoice_date > date.today() + timedelta(days=1):
        issues.append(Issue("future_date", "invoice_date", "error", f"The date {invoice.invoice_date} is in the future."))
    if invoice.total == 0:
        issues.append(Issue("zero_total", "total", "warning", "The total is zero."))
    # A credit note is negative everywhere. Mixed signs are a mistake.
    signs = {value > 0 for value in (invoice.subtotal, invoice.tax, invoice.total) if value}
    if len(signs) > 1:
        issues.append(Issue("mixed_signs", "total", "error", "Some of subtotal, tax and total are negative and some are not."))
    elif signs == {False}:
        issues.append(Issue("negative_total", "total", "warning", "The amounts are negative. Is this a credit note?"))
    if invoice.subtotal and invoice.tax and abs(invoice.tax) > abs(invoice.subtotal):
        issues.append(Issue("tax_too_high", "tax", "error", f"The tax {invoice.tax} is higher than the subtotal {invoice.subtotal}."))
    return issues


def check_sums(invoice: Invoice, adjustments: Decimal) -> list[Issue]:
    issues = []
    subtotal, tax, total = invoice.subtotal, invoice.tax or Decimal(0), invoice.total

    # Quantity x price = amount. The printed price is rounded, so allow half a cent for each unit.
    for item in invoice.line_items:
        if None in (item.quantity, item.unit_price, item.amount):
            continue
        expected = item.quantity * item.unit_price
        allowed = max(2 * CENT, abs(item.quantity) * CENT / 2)
        if abs(expected - item.amount) > allowed:
            issues.append(Issue(
                "line_amount", "line_items", "error",
                f"Line {item.position}: {item.quantity.normalize():f} x {item.unit_price.normalize():f} = "
                f"{expected.quantize(CENT)}, but the amount is {item.amount}.",
            ))

    amounts = [item.amount for item in invoice.line_items]
    items = sum(amounts, Decimal(0)) if amounts and None not in amounts else None
    allowed = CENT * (len(amounts) + 1)  # every line can be rounded by a cent

    if subtotal is not None and total is not None:
        expected = subtotal + tax + adjustments
        # A discount can also be taken off before the subtotal. Then subtotal + tax is already the total.
        if all(abs(e - total) > 2 * CENT for e in (expected, subtotal + tax)):
            parts = f"Subtotal {subtotal} + tax {tax}" + (f" + other {adjustments}" if adjustments else "")
            issues.append(Issue("total_mismatch", "total", "error", f"{parts} = {expected}, but the total is {total}."))
    elif items is not None and total is not None:
        # No subtotal printed. Prices can be with or without tax.
        if all(abs(e - total) > allowed for e in (items + tax + adjustments, items + adjustments)):
            issues.append(Issue(
                "total_mismatch", "total", "error", f"The lines add up to {items}, which does not fit the total {total}.",
            ))

    if subtotal is not None and items is not None:
        # The lines add up to the subtotal; or, if prices include tax, to the total; discounts can be in either
        possible = [subtotal, subtotal - adjustments]
        if total is not None:
            possible += [total, total - adjustments]
        if all(abs(items - value) > allowed for value in possible):
            issues.append(Issue(
                "lines_mismatch", "subtotal", "error", f"The lines add up to {items}, but the subtotal is {subtotal}.",
            ))
    return issues


def find_duplicates(db: Session, invoices: list[Invoice]) -> dict[int, Issue]:
    """Same number and same supplier = duplicate. The first one stays clean, later ones are flagged.

    An Excel row and a PDF of the same invoice are not duplicates: they belong together (see crosscheck.py).
    """
    keys = {i.number_key for i in invoices if i.number_key}
    if not keys:
        return {}
    rows = db.execute(
        select(Invoice.id, Invoice.number_key, Invoice.supplier_key, Invoice.total, Document.file_type,
               Document.file_name, Document.id.label("document_id"), Invoice.page_from)
        .join(Document)
        .where(Invoice.number_key.in_(keys))
        .order_by(Invoice.id)
    ).all()
    groups = defaultdict(list)
    for row in rows:
        groups[row.number_key, row.file_type in SPREADSHEETS].append(row)
    found = {}
    for group in groups.values():
        for position, row in enumerate(group):
            # Without a supplier name we cannot rule it out, so it counts as the same
            first = next(
                (o for o in group[:position] if not o.supplier_key or not row.supplier_key or o.supplier_key == row.supplier_key),
                None,
            )
            if first:
                message = f"Same invoice as in '{first.file_name}' (document {first.document_id}, page {first.page_from})."
                if first.total != row.total:
                    message += f" The totals differ: {first.total} and {row.total}."
                found[row.id] = Issue("duplicate", "invoice_number", "error", message)
    return found


def validate(db: Session, document_id: int) -> None:
    """Checks all invoices of a document again and replaces their old issues."""
    # One at a time: two workers finishing the same invoice together must see each other
    db.execute(text("SELECT pg_advisory_xact_lock(4201)"))
    own = select(Invoice.number_key).where(Invoice.document_id == document_id, Invoice.number_key.is_not(None))
    query = select(Invoice).options(selectinload(Invoice.line_items))
    # Also invoices elsewhere with the same numbers: they may have become (or stopped being) duplicates
    invoices = db.scalars(
        query.where((Invoice.document_id == document_id) | Invoice.number_key.in_(own))
    ).all()
    save_issues(db, invoices)
    update_status(db, {i.document_id for i in invoices} | {document_id})
    db.commit()


def save_issues(db: Session, invoices: Iterable[Invoice]) -> None:
    invoices = list(invoices)
    duplicates = find_duplicates(db, invoices)
    db.execute(delete(ValidationIssue).where(ValidationIssue.invoice_id.in_([i.id for i in invoices])))
    for invoice in invoices:
        issues = check_invoice(invoice)
        if invoice.id in duplicates:
            issues.append(duplicates[invoice.id])
        db.add_all(
            ValidationIssue(invoice_id=invoice.id, rule=i.rule, field=i.field, severity=i.severity, message=i.message)
            for i in issues
        )
        # The problems stay visible after a person approved the invoice, but it is no longer waiting
        invoice.needs_review = invoice.reviewed_at is None and any(i.severity == "error" for i in issues)
    db.flush()


def update_status(db: Session, document_ids: set[int]) -> None:
    """A finished document needs review if one of its invoices does, or if pages could not be read."""
    documents = db.scalars(
        select(Document).where(Document.id.in_(document_ids), Document.status.in_(["completed", "needs_review"]))
    )
    for document in documents:
        doubtful = db.scalar(
            select(Invoice.id).where(Invoice.document_id == document.id, Invoice.needs_review).limit(1)
        )
        document.status = "needs_review" if doubtful or document.error else "completed"
