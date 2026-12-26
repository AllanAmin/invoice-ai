"""The result of reading one invoice, and the check that the AI invented nothing."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from pydantic import BaseModel

from app.values import letters_only, numbers_in, parse_date, parse_number, uses_decimal_comma

CURRENCY_SIGNS = {
    "BDT": ("৳", "tk", "taka", "টাকা"), "USD": ("$", "dollar"), "EUR": ("€", "euro"),
    "GBP": ("£", "pound"), "INR": ("₹", "rs", "rupee"), "JPY": ("¥", "yen"), "CNY": ("¥", "yuan", "rmb"),
    "CAD": ("$",), "AUD": ("$",), "SGD": ("$",), "PKR": ("rs", "rupee"),
}


class AIAdjustment(BaseModel):
    label: str
    amount: str


class AILineItem(BaseModel):
    description: str | None = None
    quantity: str | None = None
    unit_price: str | None = None
    amount: str | None = None


class AIInvoice(BaseModel):
    """Exactly what the AI answered: everything is still printed text."""

    page_from: int
    page_to: int
    continues_previous: bool = False
    invoice_number: str | None = None
    invoice_date_text: str | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    currency: str | None = None
    subtotal: str | None = None
    taxes: list[str] = []
    adjustments: list[AIAdjustment] = []
    total: str | None = None
    line_items: list[AILineItem] = []


class AIAnswer(BaseModel):
    invoices: list[AIInvoice]


@dataclass
class ItemData:
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


@dataclass
class InvoiceData:
    page_from: int
    page_to: int
    invoice_number: str | None = None
    invoice_date: date | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    currency: str | None = None
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None
    adjustments: list[tuple[str, Decimal]] = field(default_factory=list)
    items: list[ItemData] = field(default_factory=list)
    notes: list[dict] = field(default_factory=list)  # doubts a person should look at
    continues_previous: bool = False
    raw: dict | None = None

    def note(self, field_name: str, rule: str, message: str) -> None:
        self.notes.append({"field": field_name, "rule": rule, "message": message})


def clean(text: str | None, limit: int) -> str | None:
    text = " ".join((text or "").replace("\x00", "").split())
    return text[:limit] or None


def from_ai(answer: AIInvoice, text: str, first_page: int, last_page: int) -> InvoiceData:
    """Keep a value only if it is really printed in the document. Otherwise leave it empty and say so."""
    page_from = min(max(answer.page_from, first_page), last_page)
    data = InvoiceData(
        page_from=page_from,
        page_to=min(max(answer.page_to, page_from), last_page),
        continues_previous=answer.continues_previous,
        raw=answer.model_dump(),
    )
    printed_letters = letters_only(text)
    printed_numbers = numbers_in(text)

    def reject(name: str, value: str) -> None:
        data.note(name, "not_in_document", f"The AI gave '{value[:80]}', but it is not in the document.")

    for name, limit in (("invoice_number", 100), ("supplier_name", 255), ("customer_name", 255)):
        value = clean(getattr(answer, name), limit)
        if value and letters_only(value) and letters_only(value) in printed_letters:
            setattr(data, name, value)
        elif value:
            reject(name, value)

    comma = uses_decimal_comma(
        [answer.subtotal, answer.total, *answer.taxes, *(i.amount for i in answer.line_items)]
    )

    def amount(name: str, value: str | None) -> Decimal | None:
        if not value or not value.strip():
            return None
        number = parse_number(value, comma)
        if number is not None and abs(number) in printed_numbers:
            return number
        reject(name, value)
        return None

    data.subtotal = amount("subtotal", answer.subtotal)
    data.total = amount("total", answer.total)
    taxes = [amount("tax", value) for value in answer.taxes]
    if taxes and None not in taxes:  # part of the tax would be a wrong tax
        data.tax = sum(taxes, Decimal(0))
    for item in answer.adjustments:
        value = amount("adjustments", item.amount)
        if value is not None:
            data.adjustments.append((item.label[:100], value))
    for item in answer.line_items:
        row = ItemData(
            clean(item.description, 2000),
            amount("line_items", item.quantity),
            amount("line_items", item.unit_price),
            amount("line_items", item.amount),
        )
        if row != ItemData():
            data.items.append(row)

    if answer.invoice_date_text and answer.invoice_date_text.strip():
        if letters_only(answer.invoice_date_text) in printed_letters:
            data.invoice_date, certain = parse_date(answer.invoice_date_text)
            if data.invoice_date is None:
                data.note("invoice_date", "unreadable", f"Cannot read the date '{answer.invoice_date_text[:80]}'.")
            elif not certain:
                data.note("invoice_date", "ambiguous_date",
                          f"'{answer.invoice_date_text[:80]}' can be day/month or month/day.")
        else:
            reject("invoice_date", answer.invoice_date_text)

    code = (answer.currency or "").strip().upper()
    if code:
        # Sometimes the AI gives the printed sign. ¥ is left out: it can be Japan or China.
        sign_codes = {"$": "USD", "€": "EUR", "£": "GBP", "৳": "BDT", "₹": "INR", "TK": "BDT"}
        code = sign_codes.get(code.rstrip("."), code)
        words = set(text.casefold().replace(".", " ").replace(":", " ").split())
        signs = CURRENCY_SIGNS.get(code, ())
        printed = code in text.upper() or any(
            sign in words or (not sign.isascii() or sign == "$") and sign in text.casefold() for sign in signs
        )
        if len(code) == 3 and code.isalpha() and printed:
            data.currency = code
        else:
            reject("currency", code)
    return data


def merge(first: InvoiceData, rest: InvoiceData) -> None:
    """Join the second half of an invoice that was cut between two AI requests."""
    first.page_to = max(first.page_to, rest.page_to)
    for name in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "currency"):
        if getattr(first, name) is None:
            setattr(first, name, getattr(rest, name))
    for name in ("subtotal", "tax", "total"):  # totals are printed at the end
        if getattr(rest, name) is not None:
            setattr(first, name, getattr(rest, name))
    first.adjustments += rest.adjustments
    first.items += rest.items
    first.notes += rest.notes
    if first.raw and rest.raw:
        first.raw = {**first.raw, "continued": [*first.raw.get("continued", []), rest.raw]}


def same_invoice(first: InvoiceData, rest: InvoiceData) -> bool:
    if rest.page_from - first.page_to > 1:
        return False
    if first.invoice_number and rest.invoice_number:
        return letters_only(first.invoice_number) == letters_only(rest.invoice_number)
    return rest.continues_previous
