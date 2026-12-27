import pytest
from PIL import Image

from app import readers
from app.readers import DocumentError, read_document
from tests import samples


@pytest.fixture
def read(tmp_path):
    def run(content: bytes, file_type: str, skip=()):
        path = tmp_path / f"file.{file_type}"
        path.write_bytes(content)
        count, pages = read_document(path, file_type, skip)
        return count, list(pages)

    return run


def test_digital_pdf_does_not_use_ocr(read, monkeypatch):
    monkeypatch.setattr(readers, "ocr_image", lambda image: pytest.fail("OCR was used"))
    count, pages = read(samples.digital_pdf(3), "pdf")
    assert count == 3
    assert [p.number for p in pages] == [1, 2, 3]
    assert {p.method for p in pages} == {"digital"}
    assert "INV-2041" in pages[0].text and "Page 3" in pages[2].text


def test_scanned_pdf_uses_ocr_and_keeps_order(read):
    count, pages = read(samples.scanned_pdf(3), "pdf")
    assert count == 3
    assert {p.method for p in pages} == {"ocr"}
    for number, page in enumerate(pages, start=1):
        assert "INV-2041" in page.text and f"scan {number}" in page.text.lower()
        assert page.confidence > 75


def test_skip_pages_already_done(read):
    count, pages = read(samples.digital_pdf(4), "pdf", skip={1, 3})
    assert count == 4
    assert [p.number for p in pages] == [2, 4]


@pytest.mark.parametrize("kind,file_type", [("PNG", "png"), ("JPEG", "jpg")])
def test_images(read, kind, file_type):
    _, [page] = read(samples.image_bytes(samples.image(), kind), file_type)
    assert "INV-2041" in page.text
    assert "Total 1725.00" in page.text  # label and amount stay on one line


def test_tiff_with_several_pages(read):
    second = samples.image(["Second page", "Total 99.50"])
    content = samples.image_bytes(samples.image(), "TIFF", save_all=True, append_images=[second])
    count, pages = read(content, "tiff")
    assert count == 2
    assert "INV-2041" in pages[0].text and "99.50" in pages[1].text


def test_poor_quality_image(read):
    _, [page] = read(samples.image_bytes(samples.poor_image()), "png")
    assert "INV-2041" in page.text and "1725.00" in page.text


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_rotated_scan(read, angle):
    lines = [*samples.LINES, "Payment is due within thirty days", "Thank you for your business"]
    picture = samples.image(lines, size=(1240, 1100)).rotate(angle, expand=True)
    _, [page] = read(samples.image_bytes(picture), "png")
    assert "INV-2041" in page.text


def test_transparent_png(read):
    picture = samples.image().convert("RGBA")
    picture.putdata([(0, 0, 0, 0) if p[:3] == (255, 255, 255) else p for p in picture.getdata()])
    _, [page] = read(samples.image_bytes(picture), "png")
    assert "INV-2041" in page.text


def test_blank_image_gives_empty_text(read):
    _, [page] = read(samples.image_bytes(Image.new("RGB", (800, 800), "white")), "png")
    assert page.text == "" and page.confidence == 0


def test_xlsx_with_several_sheets(read):
    count, pages = read(samples.xlsx(), "xlsx")
    assert count == 2  # the empty sheet is left out
    assert [p.sheet for p in pages] == ["January", "February"]
    assert pages[0].text == "Invoice\tDate\tTotal\nINV-1\t2026-01-05\t0.3"
    assert pages[1].text == "INV-2\t2026-02-06\t100"


def test_xls(read):
    _, [page] = read(samples.xls(), "xls")
    assert (page.sheet, page.text) == ("Old", "INV-3\t2026-03-07\t250.5")


@pytest.mark.parametrize(
    "content",
    [
        'name,total\n"Rahim, Ltd",5\nCafé,6\n'.encode("utf-8-sig"),
        "name;total\nRahim, Ltd;5\nCafé;6\n".encode("cp1252"),
        "name\ttotal\nRahim, Ltd\t5\nCafé\t6\n".encode("utf-16"),
    ],
)
def test_csv_encodings_and_separators(read, content):
    _, [page] = read(content, "csv")
    assert page.text == "name\ttotal\nRahim, Ltd\t5\nCafé\t6"


def test_long_sheet_is_split(read):
    rows = "\n".join(f"INV-{i},{i}" for i in range(450))
    count, pages = read(rows.encode(), "csv")
    assert count == 3
    assert sum(len(p.text.splitlines()) for p in pages) == 450


@pytest.mark.parametrize(
    "content,file_type,message",
    [
        (b"%PDF-1.7 broken", "pdf", "damaged"),
        (samples.digital_pdf(encrypt="secret"), "pdf", "password"),
        (b"\x89PNG\r\n\x1a\nbroken", "png", "damaged"),
        (b"PK\x03\x04broken", "xlsx", "damaged"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1broken", "xls", "damaged"),
        (b"\n\n,,\n", "csv", "no data"),
    ],
)
def test_corrupted_files_give_a_clear_message(read, content, file_type, message):
    with pytest.raises(DocumentError, match=message):
        read(content, file_type)


def test_cut_off_image_is_a_failed_page(read):
    content = samples.image_bytes(samples.image(), "JPEG")
    _, [page] = read(content[: len(content) // 2], "jpg")
    assert page.method == "failed"


def test_one_bad_page_does_not_stop_the_others(read, monkeypatch):
    real, calls = readers.ocr_image, []

    def sometimes_broken(image):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("Tesseract process timeout")
        return real(image)

    monkeypatch.setattr(readers, "ocr_image", sometimes_broken)
    monkeypatch.setattr(readers, "OCR_THREADS", 1)
    _, pages = read(samples.scanned_pdf(3), "pdf")
    assert [p.method for p in pages] == ["failed", "ocr", "ocr"]


def test_poor_scan_inside_a_pdf(tmp_path):
    """The page is enlarged before OCR. The specks must still be removed."""
    path = tmp_path / "poor.pdf"
    path.write_bytes(samples.image_bytes(samples.poor_image(), "PDF", resolution=110))
    _, pages = read_document(path, "pdf", set())
    text = next(iter(pages)).text
    assert "1725.00" in text and "Dhaka Paper" in text
