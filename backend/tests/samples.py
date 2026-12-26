"""Makes small test files, so no real invoices are stored in the repository."""
import io
import random
from datetime import date

import openpyxl
import xlwt
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.pdfgen import canvas

LINES = [
    "INVOICE", "Invoice Number: INV-2041", "Supplier: Dhaka Paper Ltd",
    "Subtotal 1500.00", "Tax 225.00", "Total 1725.00",
]


def image(lines=LINES, size=(1240, 1000)) -> Image.Image:
    picture = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(picture)
    for i, line in enumerate(lines):
        draw.text((100, 80 + i * 110), line, fill="black", font=ImageFont.load_default(44))
    return picture


def poor_image() -> Image.Image:
    """Gray, blurred, with a shadow and specks."""
    picture = image().convert("L")
    shadow = Image.linear_gradient("L").resize(picture.size).point(lambda v: 90 + v * 0.6)
    picture = Image.composite(shadow, Image.new("L", picture.size, 40), picture)
    rng = random.Random(1)
    for _ in range(4000):
        picture.putpixel((rng.randrange(picture.width), rng.randrange(picture.height)), rng.randrange(256))
    return picture.filter(ImageFilter.GaussianBlur(1))


def image_bytes(picture: Image.Image, kind="PNG", **options) -> bytes:
    out = io.BytesIO()
    picture.save(out, kind, **options)
    return out.getvalue()


def digital_pdf(pages=1, encrypt=None) -> bytes:
    out = io.BytesIO()
    pdf = canvas.Canvas(out, encrypt=encrypt)
    for number in range(1, pages + 1):
        for i, line in enumerate([*LINES, f"Page {number}"]):
            pdf.drawString(72, 760 - i * 20, line)
        pdf.showPage()
    pdf.save()
    return out.getvalue()


def scanned_pdf(pages=1) -> bytes:
    first, *rest = [image([*LINES[:5], f"Scan {n}"]) for n in range(1, pages + 1)]
    return image_bytes(first, "PDF", save_all=True, append_images=rest, resolution=150)


def xlsx() -> bytes:
    book = openpyxl.Workbook()
    book.active.title = "January"
    book.active.append(["Invoice", "Date", "Total"])
    book.active.append(["INV-1", date(2026, 1, 5), 0.1 + 0.2])
    book.create_sheet("Empty")
    book.create_sheet("February").append(["INV-2", date(2026, 2, 6), 100.0])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def xls() -> bytes:
    book = xlwt.Workbook()
    sheet = book.add_sheet("Old")
    sheet.write(0, 0, "INV-3")
    sheet.write(0, 1, date(2026, 3, 7), xlwt.easyxf(num_format_str="YYYY-MM-DD"))
    sheet.write(0, 2, 250.5)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
