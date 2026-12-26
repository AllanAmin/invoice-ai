"""Compares the invoices of two documents: PDF with PDF, or PDF with Excel."""
from collections import defaultdict
from dataclasses import dataclass, field

from app.models import Invoice

FIELDS = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total")
KEYS = {"invoice_number": "number_key", "supplier_name": "supplier_key", "customer_name": "customer_key"}


@dataclass
class Difference:
    field: str
    left: str | None
    right: str | None
    kind: str  # "different", or "missing" when only one side has a value


@dataclass
class Pair:
    left: Invoice | None
    right: Invoice | None
    differences: list[Difference] = field(default_factory=list)

    @property
    def result(self) -> str:
        if self.right is None:
            return "only_left"
        if self.left is None:
            return "only_right"
        return "different" if any(d.kind == "different" for d in self.differences) else "match"


def compare(left: Invoice, right: Invoice) -> list[Difference]:
    differences = []
    for name in FIELDS:
        a, b = getattr(left, name), getattr(right, name)
        if a is None and b is None:
            continue
        if a is None or b is None:
            kind = "missing"
        else:
            # Names are compared without capitals, dots and "Ltd": 'Dhaka Paper, Ltd.' = 'DHAKA PAPER LIMITED'
            key = KEYS.get(name, name)
            if getattr(left, key) == getattr(right, key):
                continue
            kind = "different"
        differences.append(Difference(name, None if a is None else str(a), None if b is None else str(b), kind))
    return differences


def cross_check(left: list[Invoice], right: list[Invoice]) -> list[Pair]:
    pairs: list[tuple[Invoice, Invoice]] = []
    free = {invoice.id: invoice for invoice in right}

    def match(key) -> None:
        """Pair what is still alone on both sides and has the same key."""
        by_key = defaultdict(list)
        for invoice in free.values():
            if key(invoice) is not None:
                by_key[key(invoice)].append(invoice)
        for invoice in list(alone):
            same = by_key.get(key(invoice)) if key(invoice) is not None else None
            if same:
                other = same.pop(0)
                pairs.append((invoice, other))
                alone.remove(invoice)
                del free[other.id]

    alone = list(left)
    match(lambda i: (i.number_key, i.supplier_key, i.total) if i.number_key else None)
    match(lambda i: (i.number_key, i.supplier_key) if i.number_key and i.supplier_key else None)
    match(lambda i: i.number_key)
    # The number itself can be wrong (OCR reads 0 as O). Then supplier, date and total must all agree.
    match(lambda i: (i.supplier_key, i.invoice_date, i.total)
          if i.supplier_key and i.invoice_date and i.total is not None else None)

    result = [Pair(a, b, compare(a, b)) for a, b in pairs]
    result += [Pair(invoice, None) for invoice in alone]
    result.sort(key=lambda pair: (pair.left.page_from, pair.left.id))
    return result + [Pair(None, invoice) for invoice in free.values()]
