"""Makes the labeled files for the evaluation. Always the same invoices, because the random seed is fixed.

The invoices are invented, so the right answers are known exactly and no real company data is used."""
import csv
import io
import random
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

import openpyxl
import pypdfium2
import xlwt
from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

SUPPLIERS = [
    "Padma Office Supply Ltd", "Meghna Steel Works", "Nordlicht Handels GmbH", "Harbor & Finch LLC",
    "Jamuna Textile Mills", "Blue Kettle Catering", "Orion Data Systems Inc", "Karnaphuli Traders",
    "Old Mill Printing Co", "Sundarban Honey House", "Maple Ridge Tools", "Vantage Freight Lines",
]
CUSTOMERS = [
    "Rahim Enterprise", "Green Valley School", "Lakeside Clinic", "Tanvir Builders", "Hotel Shapla",
    "Brightwater Studio", "Northgate Pharmacy", "Mitali Foundation", "Corner Bakery", "Delta Agro Farm",
]
ITEMS = [
    "A4 paper box", "Steel rod 12mm", "Cotton fabric roll", "Lunch for meeting", "Cloud server hosting",
    "Office chair", "Business cards", "Honey jar 500g", "Cordless drill", "Freight Dhaka to Chattogram",
    "Printer toner black", "Floor cleaning", "LED desk lamp", "Safety gloves pair", "Website maintenance",
]
CENT = Decimal("0.01")


@dataclass
class Label:
    """The right answer for one invoice. None = not printed, so the system must leave it empty."""

    invoice_number: str | None
    invoice_date: date
    supplier_name: str
    customer_name: str | None
    currency: str
    subtotal: Decimal
    tax: Decimal
    total: Decimal
    items: list[tuple[str, int, Decimal, Decimal]]
    discount: Decimal = Decimal(0)
    page: int = 1
    wrong: bool = False  # a mistake was planted: the system must ask for a review
    layout: int = 0


@dataclass
class Sample:
    name: str
    group: str
    content: bytes
    labels: list[Label] = field(default_factory=list)
    broken: bool = False  # must be refused or fail with a clear message


def invoice(rng: random.Random, number: int, layout: int, lines: int | None = None) -> Label:
    items = []
    for name in rng.sample(ITEMS, min(lines or rng.randint(1, 5), len(ITEMS))):
        quantity, price = rng.randint(1, 40), Decimal(rng.randint(150, 90000)) / 100
        items.append((name, quantity, price, quantity * price))
    while lines and len(items) < lines:
        name, quantity, price, amount = rng.choice(items[:15])
        items.append((f"{name} no. {len(items) + 1}", quantity, price, amount))
    subtotal = sum((i[3] for i in items), Decimal(0))
    discount = (subtotal * Decimal("0.05")).quantize(CENT) if layout == 3 else Decimal(0)
    rate = Decimal([15, 19, 8, 5][layout]) / 100
    tax = ((subtotal - discount) * rate).quantize(CENT, ROUND_HALF_UP)
    prefix = ["INV-", "RE", "#", "BILL/26/"][layout]
    return Label(
        invoice_number=f"{prefix}{number}", invoice_date=date(2025, 1, 1) + timedelta(rng.randint(0, 600)),
        supplier_name=rng.choice(SUPPLIERS), customer_name=rng.choice(CUSTOMERS),
        currency=["BDT", "EUR", "USD", "BDT"][layout], subtotal=subtotal, tax=tax,
        total=subtotal - discount + tax, items=items, discount=discount, layout=layout,
    )


def plain(value: Decimal) -> str:
    return f"{value:,.2f}"


def european(value: Decimal) -> str:
    return plain(value).translate(str.maketrans(",.", ".,"))


def draw(pdf: canvas.Canvas, inv: Label, printed_total: Decimal | None = None) -> int:
    """Four layouts that look different. Returns the number of pages."""
    width, height = A4
    layout, money = inv.layout, european if inv.layout == 1 else plain
    total = printed_total if printed_total is not None else inv.total
    pages = 1

    def text(x, y, value, size=10, bold=False, right=False):
        pdf.setFont("Times-Roman" if layout == 3 and not bold else "Times-Bold" if layout == 3 else
                    "Helvetica-Bold" if bold else "Helvetica", size)
        (pdf.drawRightString if right else pdf.drawString)(x, y, str(value))

    d = inv.invoice_date
    if layout == 0:  # title at the top, details on the right
        text(50, 790, inv.supplier_name, 17, True)
        text(545, 790, "INVOICE", 17, True, True)
        if inv.invoice_number:
            text(545, 760, f"Invoice No: {inv.invoice_number}", right=True)
        text(545, 745, f"Date: {d.day} {d:%B %Y}", right=True)
        if inv.customer_name:
            text(50, 745, f"Bill To: {inv.customer_name}")
        names, top = ("Description", "Qty", "Unit Price", "Amount"), 700
    elif layout == 1:  # European: German words, decimal comma
        text(50, 800, inv.supplier_name, 12, True)
        if inv.customer_name:
            text(50, 740, inv.customer_name, 11)
        text(50, 690, f"Rechnung Nr. {inv.invoice_number}" if inv.invoice_number else "Rechnung", 15, True)
        text(50, 672, f"Rechnungsdatum: {d:%d.%m.%Y}")
        names, top = ("Bezeichnung", "Menge", "Einzelpreis", "Betrag"), 640
    elif layout == 2:  # American: two boxes
        text(50, 790, "Invoice", 24, True)
        text(50, 768, inv.supplier_name, 11)
        pdf.rect(50, 690, 230, 55)
        text(58, 730, "BILLED TO", 8, True)
        text(58, 712, inv.customer_name or "", 11)
        pdf.rect(310, 690, 235, 55)
        text(318, 730, "INVOICE #" if inv.invoice_number else "", 8, True)
        text(318, 712, inv.invoice_number or "", 11)
        text(440, 730, "ISSUED", 8, True)
        text(440, 712, f"{d:%b} {d.day}, {d.year}", 11)
        names, top = ("Item", "Quantity", "Rate", "Total"), 655
    else:  # letter style, with a discount
        text(width / 2 - 90, 800, inv.supplier_name, 15, True)
        text(50, 755, f"Bill number {inv.invoice_number}, dated {d:%Y-%m-%d}" if inv.invoice_number else f"Dated {d:%Y-%m-%d}", 11)
        if inv.customer_name:
            text(50, 738, f"To: {inv.customer_name}", 11)
        names, top = ("Particulars", "Qty", "Price", "Amount (Tk)"), 700

    def header(y):
        for x, name in zip((50, 350, 445, 545), names):
            text(x, y, name, 10, True, x > 50)
        pdf.line(50, y - 6, 545, y - 6)

    y = top
    header(y)
    for name, quantity, price, amount in inv.items:
        y -= 20
        if y < 90:
            text(545, 50, "Continued on the next page", 8, right=True)
            pdf.showPage()
            pages += 1
            y = height - 70
            header(y)
            y -= 20
        text(50, y, name)
        for x, value in ((350, quantity), (445, money(price)), (545, money(amount))):
            text(x, y, value, right=True)
    if y < 190:
        pdf.showPage()
        pages += 1
        y = height - 60
    pdf.line(330, y - 10, 545, y - 10)
    words = [("Subtotal", "VAT 15%", "Total Due (BDT)"), ("Nettobetrag", "MwSt. 19%", "Gesamtbetrag EUR"),
             ("Subtotal", "Sales tax 8%", "Amount due (USD)"), ("Sub-total", "VAT 5%", "Grand Total BDT")][layout]
    rows = [(words[0], inv.subtotal)]
    if inv.discount:
        rows.append(("Less discount 5%", -inv.discount))
    for name, value in [*rows, (words[1], inv.tax), (words[2], total)]:
        y -= 26 if name == words[0] else 18
        text(445, y, name, 10, name == words[2], True)
        text(545, y, money(value), 10, name == words[2], True)
    pdf.showPage()
    return pages


def make_pdf(labels: list[Label], printed: Decimal | None = None) -> bytes:
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=A4, invariant=1)
    page = 1
    for label in labels:
        label.page = page
        page += draw(pdf, label, printed)
    pdf.save()
    return out.getvalue()


def scan(pdf: bytes, rng: random.Random, poor: bool) -> Image.Image:
    document = pypdfium2.PdfDocument(pdf)
    picture = document[0].render(scale=(125 if poor else 200) / 72).to_pil().convert("L")
    document.close()
    picture = picture.rotate(rng.uniform(-1.8, 1.8) if poor else rng.uniform(-0.4, 0.4), Image.BICUBIC, fillcolor=255)
    if poor:  # shadow from one side, specks, slightly out of focus
        shade = Image.linear_gradient("L").rotate(90 * rng.randint(0, 3)).resize(picture.size).point(lambda v: 120 + v * 0.53)
        picture = Image.blend(picture, Image.composite(picture, Image.new("L", picture.size, 60), shade), 0.7)
        for _ in range(6000):
            picture.putpixel((rng.randrange(picture.width), rng.randrange(picture.height)), rng.randrange(256))
        picture = picture.filter(ImageFilter.GaussianBlur(0.7))
    return picture


def saved(picture: Image.Image, kind: str, **options) -> bytes:
    out = io.BytesIO()
    picture.save(out, kind, **options)
    return out.getvalue()


def sheet_rows(labels: list[Label]) -> list[list]:
    head = ["Invoice No", "Date", "Supplier", "Customer", "Currency", "Subtotal", "VAT", "Total"]
    return [head] + [
        [i.invoice_number, i.invoice_date.isoformat(), i.supplier_name, i.customer_name, i.currency,
         float(i.subtotal), float(i.tax), float(i.total)] for i in labels
    ]


def spreadsheet(labels: list[Label], kind: str) -> bytes:
    rows = sheet_rows(labels)
    if kind == "csv":
        out = io.StringIO()
        csv.writer(out).writerows(rows)
        return out.getvalue().encode()
    binary = io.BytesIO()
    if kind == "xlsx":  # two sheets
        book = openpyxl.Workbook()
        half = len(labels) // 2 + 1
        for row in rows[:half]:
            book.active.append(row)
        second = book.create_sheet("More")
        for row in [rows[0], *rows[half:]]:
            second.append(row)
        book.save(binary)
    else:
        book = xlwt.Workbook()
        sheet = book.add_sheet("Invoices")
        for y, row in enumerate(rows):
            for x, value in enumerate(row):
                sheet.write(y, x, value)
        book.save(binary)
    return binary.getvalue()


def build() -> list[Sample]:
    rng = random.Random(2026)
    numbers = iter(range(7001, 9999))
    new = lambda layout, **options: invoice(rng, next(numbers), layout, **options)  # noqa: E731
    samples = []

    for n in range(24):
        label = new(n % 4)
        if n in (8, 9, 10, 11):  # one missing value each: the system must leave it empty
            label = replace(label, **{"invoice_number" if n % 2 else "customer_name": None})
        samples.append(Sample(f"digital-{n + 1:02}.pdf", "Digital PDF", make_pdf([label]), [label]))
    for n in range(3):
        labels = [new(rng.randrange(4)) for _ in range(10)]
        samples.append(Sample(f"batch-{n + 1}.pdf", "PDF with 10 invoices", make_pdf(labels), labels))
    for n in range(3):
        label = new(n, lines=60)
        samples.append(Sample(f"long-{n + 1}.pdf", "Invoice over several pages", make_pdf([label]), [label]))
    kinds = [("jpg", "JPEG", {"quality": 80}), ("png", "PNG", {}), ("tiff", "TIFF", {"compression": "tiff_lzw"}),
             ("pdf", "PDF", {"resolution": 200})]
    for poor, count in ((False, 12), (True, 12)):
        for n in range(count):
            label = new((n + n // 4) % 4)
            end, kind, options = kinds[n % 4]
            if poor and end == "pdf":
                options = {"resolution": 125}
            content = saved(scan(make_pdf([label]), rng, poor), kind, **options)
            name = "poor" if poor else "scan"
            samples.append(Sample(f"{name}-{n + 1:02}.{end}", "Poor scan" if poor else "Clean scan", content, [label]))
    for kind in ("xlsx", "xls", "csv"):
        labels = [new(rng.choice((0, 2))) for _ in range(15)]
        samples.append(Sample(f"list.{kind}", "Spreadsheet", spreadsheet(labels, kind), labels))
    for n in range(8):  # the printed total is wrong
        label = new(n % 4)
        printed = label.total + rng.choice((-1, 1)) * Decimal(rng.randint(500, 90000)) / 100
        content = make_pdf([label], abs(printed))
        label.total, label.wrong = abs(printed), True
        samples.append(Sample(f"mistake-{n + 1}.pdf", "Planted mistakes", content, [label]))
    for n in range(2):  # an invoice that was already sent, in a new file
        label = replace(samples[n * 5].labels[0], wrong=True)
        labels = [label, new(2)]
        samples.append(Sample(f"twice-{n + 1}.pdf", "Planted mistakes", make_pdf(labels), labels))

    good = make_pdf([new(0)])
    locked = io.BytesIO()
    pdf = canvas.Canvas(locked, encrypt="secret")
    draw(pdf, new(0))
    pdf.save()
    samples += [
        Sample("cut-off.pdf", "Broken files", good[:300], broken=True),
        Sample("password.pdf", "Broken files", locked.getvalue(), broken=True),
        Sample("empty.pdf", "Broken files", b"", broken=True),
        Sample("text-as-image.png", "Broken files", b"this is not a picture", broken=True),
        Sample("cut-off.jpg", "Broken files", b"\xff\xd8\xff\xe0" + b"\x00" * 200, broken=True),
        Sample("program.exe", "Broken files", b"MZ" + b"\x00" * 200, broken=True),
    ]
    return samples


def big_file(pages: int) -> Sample:
    rng = random.Random(1000)
    labels = [invoice(rng, 20000 + n, n % 4) for n in range(pages)]
    return Sample(f"big-{pages}.pdf", f"One PDF with {pages} pages", make_pdf(labels), labels)
