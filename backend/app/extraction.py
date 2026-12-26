"""Finds the invoices in the pages of a document and saves them."""
import logging
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby

from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.columns import read_columns
from app.config import settings
from app.invoice_data import AIAnswer, InvoiceData, from_ai, merge, same_invoice
from app.llm import BadAnswer, LLMUnavailable, ask_json
from app.models import Document, DocumentPage, Invoice, LineItem
from app.prompts import EXTRACT_INVOICES, INVOICES_SCHEMA
from app.readers import DocumentError

log = logging.getLogger(__name__)
PAGES_PER_REQUEST = 15
LETTERS_PER_REQUEST = 40_000
PageText = tuple[int, str]  # page number, text


def extract_document(db: Session, document: Document, still_mine: Callable[[], None]) -> list[str]:
    """Returns problems to show to the user. Pages done in an earlier try are skipped."""
    rows = db.execute(
        select(DocumentPage.page_number, DocumentPage.text, DocumentPage.sheet_name)
        .where(DocumentPage.document_id == document.id, DocumentPage.method != "failed", ~DocumentPage.extracted)
        .order_by(DocumentPage.page_number)
    ).all()
    for_ai: list[PageText] = []
    if document.file_type in ("xlsx", "xls", "csv"):
        for _, group in groupby(rows, key=lambda row: row.sheet_name):
            pages = [(row.page_number, row.text) for row in group]
            invoices = read_columns(pages)
            if invoices is None:
                for_ai += pages
            else:
                save(db, document, invoices, [number for number, _ in pages])
    else:
        for_ai = [(row.page_number, row.text) for row in rows]

    unread = extract_with_ai(db, document, for_ai, still_mine)
    problems = []
    if unread:
        problems.append(f"The AI could not read {len(unread)} pages: {', '.join(map(str, unread[:20]))}.")
    if not db.scalar(select(func.count()).where(Invoice.document_id == document.id)):
        problems.append("No invoice was found in this file.")
    return problems


def extract_with_ai(
    db: Session, document: Document, pages: list[PageText], still_mine: Callable[[], None]
) -> list[int]:
    unread: list[int] = []
    # An invoice that reaches the end of a request may continue in the next one. It waits here,
    # and its pages are not marked as done, so a crash at this moment loses nothing.
    held: list[InvoiceData] = []
    waiting_pages: list[int] = []
    windows = list(split_pages(pages))
    pool = ThreadPoolExecutor(settings.ai_parallel_requests)
    try:
        # map() keeps the order of the windows, although several run at once
        for window, (found, bad) in zip(windows, pool.map(ask_about, windows)):
            still_mine()
            unread += bad
            if held and found and same_invoice(held[-1], found[0]):
                merge(held[-1], found.pop(0))
            ready, held = held + found, []
            waiting_pages += [number for number, _ in window if number not in bad]
            done = waiting_pages
            if ready and ready[-1].page_to >= window[-1][0]:
                start = ready[-1].page_from
                held = [i for i in ready if i.page_to >= start]
                ready = [i for i in ready if i.page_to < start]
                done = [n for n in waiting_pages if n < start]
            save(db, document, ready, done)
            waiting_pages = [n for n in waiting_pages if n not in done]
        save(db, document, held, waiting_pages)
    except LLMUnavailable as error:
        raise DocumentError(f"{error} {document.pages_extracted} of {document.page_count} pages are done.") from error
    finally:
        pool.shutdown(cancel_futures=True)
    return unread


def split_pages(pages: list[PageText]) -> Iterator[list[PageText]]:
    window: list[PageText] = []
    size = 0
    for page in pages:
        if window and (len(window) == PAGES_PER_REQUEST or size + len(page[1]) > LETTERS_PER_REQUEST):
            yield window
            window, size = [], 0
        window.append(page)
        size += len(page[1])
    if window:
        yield window


def ask_about(window: list[PageText]) -> tuple[list[InvoiceData], list[int]]:
    """Returns the invoices and the pages the AI could not handle."""
    text = "\n\n".join(f"[PAGE {number}]\n{page}" for number, page in window if page.strip())
    if not text:
        return [], []
    try:
        answer = AIAnswer.model_validate(ask_json(EXTRACT_INVOICES, text, INVOICES_SCHEMA))
    except (BadAnswer, ValidationError) as error:
        log.warning("Bad AI answer for pages %s-%s: %s", window[0][0], window[-1][0], type(error).__name__)
        if len(window) == 1:
            return [], [window[0][0]]
        # Usually the answer was too long. Ask about each half.
        middle = len(window) // 2
        first, bad_first = ask_about(window[:middle])
        second, bad_second = ask_about(window[middle:])
        if first and second and same_invoice(first[-1], second[0]):
            merge(first[-1], second.pop(0))
        return first + second, bad_first + bad_second
    # Compare with the page text only: "[PAGE 12]" is ours, not printed in the document
    printed = "\n".join(page for _, page in window)
    return [from_ai(item, printed, window[0][0], window[-1][0]) for item in answer.invoices], []


def save(db: Session, document: Document, invoices: list[InvoiceData], pages: list[int]) -> None:
    """Invoices and "these pages are done" are saved together: never one without the other."""
    for data in invoices:
        db.add(
            Invoice(
                document_id=document.id,
                page_from=data.page_from,
                page_to=data.page_to,
                invoice_number=data.invoice_number,
                invoice_date=data.invoice_date,
                supplier_name=data.supplier_name,
                customer_name=data.customer_name,
                currency=data.currency,
                subtotal=data.subtotal,
                tax=data.tax,
                total=data.total,
                ai_result={
                    "raw": data.raw,
                    "notes": data.notes,
                    "adjustments": [{"label": label, "amount": str(amount)} for label, amount in data.adjustments],
                },
                needs_review=bool(data.notes),
                line_items=[
                    LineItem(position=i, description=item.description, quantity=item.quantity,
                             unit_price=item.unit_price, amount=item.amount)
                    for i, item in enumerate(data.items, start=1)
                ],
            )
        )
    if pages:
        db.execute(
            update(DocumentPage)
            .where(DocumentPage.document_id == document.id, DocumentPage.page_number.in_(pages))
            .values(extracted=True)
        )
        document.pages_extracted = db.scalar(
            select(func.count()).where(DocumentPage.document_id == document.id, DocumentPage.extracted)
        )
    db.commit()
