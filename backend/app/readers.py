"""Turns any supported file into pages of text.

PDF         1 page  = 1 PDF page (OCR only when the page has no real text)
JPG/PNG     1 page
TIFF        1 page  = 1 image inside the file
Excel/CSV   1 page  = up to 200 rows of one sheet
"""
import csv
import io
import logging
import os
import zipfile
from collections import deque
from collections.abc import Collection, Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path

import openpyxl
import pypdfium2 as pdfium
import xlrd
from PIL import Image

from app.ocr import ocr_image

log = logging.getLogger(__name__)
Image.MAX_IMAGE_PIXELS = 50_000_000  # Pillow refuses images over twice this size
OCR_THREADS = int(os.getenv("OCR_THREADS", "4"))
ROWS_PER_PAGE = 200
MAX_ROWS = 200_000
MAX_UNZIPPED_BYTES = 500 * 1024 * 1024


class DocumentError(Exception):
    """The whole file cannot be read. The message is shown to the user."""


@dataclass
class Page:
    number: int
    method: str  # digital, ocr, spreadsheet or failed
    text: str = ""
    confidence: float | None = None
    sheet: str | None = None


def read_document(path: Path, file_type: str, skip: Collection[int] = ()) -> tuple[int, Iterator[Page]]:
    """Returns the page count and the pages one by one. Pages in `skip` are already done."""
    if file_type == "pdf":
        return read_pdf(path, skip)
    if file_type in ("jpg", "png", "tiff"):
        return read_image(path, skip)
    pages = read_spreadsheet(path, file_type)
    return len(pages), (page for page in pages if page.number not in skip)


# --- PDF and images ---------------------------------------------------------


def ocr_page(number: int, image: Image.Image) -> Page:
    """One bad page must not stop the other 999."""
    try:
        text, confidence = ocr_image(image)
        return Page(number, "ocr", text, confidence)
    except Exception:
        log.exception("OCR failed on page %s", number)
        return Page(number, "failed")


def run_ocr(items: Iterable[Page | tuple[int, Image.Image]]) -> Iterator[Page]:
    """OCR several pages at once, in order, keeping only a few images in memory."""
    waiting: deque[Page | Future] = deque()
    with ThreadPoolExecutor(OCR_THREADS) as pool:
        for item in items:
            waiting.append(item if isinstance(item, Page) else pool.submit(ocr_page, *item))
            while waiting and (isinstance(waiting[0], Page) or waiting[0].done() or len(waiting) > OCR_THREADS * 2):
                first = waiting.popleft()
                yield first if isinstance(first, Page) else first.result()
        for item in waiting:
            yield item if isinstance(item, Page) else item.result()


def is_scanned(page: pdfium.PdfPage, text: str) -> bool:
    letters = sum(not c.isspace() for c in text)
    if letters < 20:
        return True
    if letters >= 200:
        return False
    # A little text plus a page-sized picture: a scan with a stamp or page number on it
    page_area = page.get_width() * page.get_height()
    for item in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = item.get_pos()
        if (right - left) * (top - bottom) > page_area / 2:
            return True
    return False


def read_pdf(path: Path, skip: Collection[int]) -> tuple[int, Iterator[Page]]:
    try:
        pdf = pdfium.PdfDocument(path)
        count = len(pdf)
    except pdfium.PdfiumError as error:
        if "password" in str(error).lower():
            raise DocumentError("The PDF is protected with a password.") from error
        raise DocumentError("The PDF is damaged and cannot be opened.") from error
    if count == 0:
        raise DocumentError("The PDF has no pages.")

    def pages() -> Iterator[Page | tuple[int, Image.Image]]:
        for number in range(1, count + 1):
            if number in skip:
                continue
            try:
                page = pdf[number - 1]
                text_page = page.get_textpage()
                text = text_page.get_text_bounded()
                text_page.close()
                if is_scanned(page, text):
                    # 300 dots per inch, less for poster-sized pages
                    scale = min(300 / 72, (25_000_000 / (page.get_width() * page.get_height())) ** 0.5)
                    item = number, page.render(scale=scale, grayscale=True).to_pil().copy()
                else:
                    item = Page(number, "digital", text.replace("\r\n", "\n"))
                page.close()
            except Exception:
                log.exception("Cannot read PDF page %s", number)
                item = Page(number, "failed")
            yield item

    def run() -> Iterator[Page]:
        try:
            yield from run_ocr(pages())
        finally:
            pdf.close()

    return count, run()


def read_image(path: Path, skip: Collection[int]) -> tuple[int, Iterator[Page]]:
    try:
        image = Image.open(path)
        count = getattr(image, "n_frames", 1)
    except Image.DecompressionBombError as error:
        raise DocumentError("The image is too large.") from error
    except Exception as error:
        raise DocumentError("The image is damaged and cannot be opened.") from error

    def pages() -> Iterator[Page | tuple[int, Image.Image]]:
        for number in range(1, count + 1):
            if number in skip:
                continue
            try:
                image.seek(number - 1)
                yield number, image.copy()
            except Exception:
                log.exception("Cannot read image %s", number)
                yield Page(number, "failed")

    def run() -> Iterator[Page]:
        try:
            yield from run_ocr(pages())
        finally:
            image.close()

    return count, run()


# --- Excel and CSV ----------------------------------------------------------


def cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time() else value.isoformat(" ")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, float):
        return f"{value:.10f}".rstrip("0").rstrip(".")  # 100.0 -> 100, hides 0.30000000000000004
    return " ".join(str(value).split())


def read_spreadsheet(path: Path, file_type: str) -> list[Page]:
    readers = {"xlsx": xlsx_sheets, "xls": xls_sheets, "csv": csv_sheets}
    pages: list[Page] = []
    total = 0
    try:
        for sheet, rows in readers[file_type](path):
            lines: list[str] = []
            for row in rows:
                line = "\t".join(cell_text(value) for value in row).rstrip()
                if not line:
                    continue
                total += 1
                if total > MAX_ROWS:
                    raise DocumentError(f"The file has more than {MAX_ROWS:,} rows.")
                lines.append(line)
            for start in range(0, len(lines), ROWS_PER_PAGE):
                text = "\n".join(lines[start : start + ROWS_PER_PAGE])
                pages.append(Page(len(pages) + 1, "spreadsheet", text, sheet=sheet))
    except DocumentError:
        raise
    except Exception as error:
        log.exception("Cannot read spreadsheet")
        raise DocumentError("The spreadsheet is damaged or protected and cannot be opened.") from error
    if not pages:
        raise DocumentError("The file has no data.")
    return pages


def xlsx_sheets(path: Path) -> Iterator[tuple[str, Iterable]]:
    # A tiny xlsx can unpack to many gigabytes ("zip bomb")
    with zipfile.ZipFile(path) as archive:
        if sum(item.file_size for item in archive.infolist()) > MAX_UNZIPPED_BYTES:
            raise DocumentError("The spreadsheet is too large when unpacked.")
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for sheet in book.worksheets:
            sheet.reset_dimensions()  # some programs save a wrong sheet size
            yield sheet.title, sheet.iter_rows(values_only=True)
    finally:
        book.close()


def xls_sheets(path: Path) -> Iterator[tuple[str, Iterable]]:
    with xlrd.open_workbook(path, on_demand=True) as book:

        def value(cell: xlrd.sheet.Cell) -> object:
            if cell.ctype == xlrd.XL_CELL_DATE:
                return xlrd.xldate_as_datetime(cell.value, book.datemode)
            if cell.ctype == xlrd.XL_CELL_ERROR:
                return "#ERROR"
            if cell.ctype == xlrd.XL_CELL_BOOLEAN:
                return bool(cell.value)
            return cell.value

        for sheet in book.sheets():
            yield sheet.name, ([value(cell) for cell in row] for row in sheet.get_rows())


def csv_sheets(path: Path) -> Iterator[tuple[str | None, Iterable]]:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")  # older Excel on Windows
    try:
        dialect: object = csv.Sniffer().sniff(text[:20_000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    yield None, csv.reader(io.StringIO(text, newline=""), dialect)
