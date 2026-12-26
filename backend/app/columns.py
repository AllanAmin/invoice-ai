"""Reads invoice lists from Excel and CSV by their column names. No AI: faster, free and exact."""
import re
from collections.abc import Sequence

from app.invoice_data import InvoiceData, ItemData, clean
from app.values import parse_date, parse_number, uses_decimal_comma

NAMES = {
    "invoice_number": "invoice invoiceno invoicenumber invoiceid invoicenum inv invno billno billnumber receiptno receiptnumber",
    "invoice_date": "date invoicedate billdate receiptdate issuedate dateofissue",
    "supplier_name": "supplier suppliername vendor vendorname seller sellername billfrom",
    "customer_name": "customer customername client clientname buyer buyername billto",
    "currency": "currency currencycode curr",
    "subtotal": "subtotal netamount net nettotal amountbeforetax taxableamount",
    "tax": "tax taxamount vat vatamount gst gstamount salestax totaltax",
    "total": "total totalamount grandtotal invoicetotal invoiceamount amountdue gross grossamount totaldue",
    "description": "description item itemname itemdescription product productname service particulars",
    "quantity": "quantity qty units",
    "unit_price": "unitprice price rate unitcost priceperunit",
    "amount": "amount lineamount linetotal itemtotal extendedprice",
}
FIELD_OF = {name: field for field, names in NAMES.items() for name in names.split()}
ITEM_FIELDS = ("description", "quantity", "unit_price", "amount")


def find_header(rows: Sequence[Sequence[str]]) -> tuple[int, dict[str, int]] | None:
    """The row with column names is often not the first one. Look at the first 20 rows."""
    best = None
    for index, row in enumerate(rows[:20]):
        columns: dict[str, int] = {}
        for position, cell in enumerate(row):
            name = re.sub(r"\(.*?\)", "", cell).casefold()
            field = FIELD_OF.get(re.sub(r"[^a-z]", "", name))
            if field and field not in columns:
                columns[field] = position
        good = "invoice_number" in columns and len(columns) >= 3 and columns.keys() & {"total", "subtotal", "amount"}
        if good and (best is None or len(columns) > len(best[1])):
            best = index, columns
    return best


def read_columns(pages: list[tuple[int, str]]) -> list[InvoiceData] | None:
    """`pages` are the pages of one sheet. Returns None if this is not a list of invoices."""
    rows = [(number, line.split("\t")) for number, text in pages for line in text.split("\n")]
    header = find_header([row for _, row in rows])
    if header is None:
        return None
    start, columns = header

    def get(row: list[str], field: str) -> str:
        position = columns.get(field)
        return row[position].strip() if position is not None and position < len(row) else ""

    body = [(number, {field: get(row, field) for field in columns}) for number, row in rows[start + 1 :]]
    # Leave out the "Total" row at the end. A row without invoice number stays if most cells are filled.
    body = [(n, r) for n, r in body if not re.fullmatch(r"(sub|grand)?\s*total:?|sum:?", r["invoice_number"], re.I)]
    body = [(n, r) for n, r in body if r["invoice_number"] or sum(map(bool, r.values())) >= max(3, len(columns) - 2)]

    money = [f for f in ("subtotal", "tax", "total", "amount", "unit_price") if f in columns]
    comma = uses_decimal_comma(r[f] for _, r in body for f in money)
    day_first = guess_day_first([r.get("invoice_date", "") for _, r in body])

    groups: dict[object, list[tuple[int, dict[str, str]]]] = {}
    has_items = bool(columns.keys() & {"description", "quantity", "unit_price"})
    for index, (number, row) in enumerate(body):
        # Several rows with the same number are the items of one invoice, but only if there are item columns.
        # Without them it is a duplicate, and must stay visible as one.
        key = (row["invoice_number"], row.get("supplier_name")) if has_items and row["invoice_number"] else index
        groups.setdefault(key, []).append((number, row))
    return [build(group, columns, has_items, comma, day_first) for group in groups.values()]


def guess_day_first(dates: list[str]) -> bool | None:
    """25/01/2026 in one row tells how to read 03/04/2026 in another."""
    parts = [m.groups() for d in dates if (m := re.match(r"(\d{1,2})[-/.](\d{1,2})[-/.]\d", d))]
    day = any(int(a) > 12 for a, _ in parts)
    month = any(int(b) > 12 for _, b in parts)
    return day if day != month else None


def build(group, columns, has_items: bool, comma: bool, day_first: bool | None) -> InvoiceData:
    rows = [row for _, row in group]
    data = InvoiceData(page_from=group[0][0], page_to=group[-1][0], raw={"source": "columns", "rows": rows[:50]})

    def only(field: str) -> str:
        """The value of the whole invoice. Different values in its rows are a problem to show, not to hide."""
        values = list(dict.fromkeys(row[field] for row in rows if row.get(field)))
        if len(values) > 1:
            data.note(field, "conflicting_values", f"The rows of this invoice have different values: {', '.join(values[:5])}"[:300])
            return ""
        return values[0] if values else ""

    def number(field: str, text: str):
        value = parse_number(text, comma)
        if text and value is None:
            data.note(field, "unreadable", f"'{text[:80]}' is not a number.")
        return value

    data.invoice_number = clean(only("invoice_number"), 100)
    data.supplier_name = clean(only("supplier_name"), 255)
    data.customer_name = clean(only("customer_name"), 255)
    currency = only("currency").upper()
    if re.fullmatch(r"[A-Z]{3}", currency):
        data.currency = currency
    elif currency:
        data.note("currency", "unreadable", f"'{currency[:80]}' is not a currency code.")
    date_text = only("invoice_date")
    data.invoice_date, certain = parse_date(date_text, day_first)
    if date_text and data.invoice_date is None:
        data.note("invoice_date", "unreadable", f"Cannot read the date '{date_text[:80]}'.")
    elif not certain:
        data.note("invoice_date", "ambiguous_date", f"'{date_text[:80]}' can be day/month or month/day.")

    # In an item list without its own amount column, a "total" that differs per row is the item's total
    item_amount = "amount"
    if has_items and "amount" not in columns and len({row.get("total") for row in rows}) > 1:
        item_amount = "total"
    elif not has_items and "total" not in columns and "amount" in columns:
        data.total = number("total", only("amount"))
    if item_amount != "total" and "total" in columns:
        data.total = number("total", only("total"))
    for field in ("subtotal", "tax"):
        if field in columns:
            setattr(data, field, number(field, only(field)))

    if has_items:
        for row in rows:
            data.items.append(ItemData(
                clean(row.get("description"), 2000),
                number("line_items", row.get("quantity", "")),
                number("line_items", row.get("unit_price", "")),
                number("line_items", row.get(item_amount, "")),
            ))
    return data
