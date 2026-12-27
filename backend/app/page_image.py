"""Makes a picture of one page for the website."""
import io
import logging
from pathlib import Path
from threading import Lock

import pypdfium2 as pdfium
from PIL import Image, ImageOps

log = logging.getLogger(__name__)
WIDTH = 1100
pdfium_lock = Lock()  # the PDF library cannot do two things at the same time


def page_image(path: Path, file_type: str, number: int) -> bytes | None:
    """None if the file has no such page, or no pages at all (Excel, CSV)."""
    try:
        if file_type == "pdf":
            with pdfium_lock:
                pdf = pdfium.PdfDocument(path)
                try:
                    if not 1 <= number <= len(pdf):
                        return None
                    page = pdf[number - 1]
                    # Very long pages get smaller, so a strange file cannot use all memory
                    scale = min(WIDTH / page.get_width(), 4000 / page.get_height())
                    picture = page.render(scale=scale).to_pil().copy()
                finally:
                    pdf.close()
        elif file_type in ("jpg", "png", "tiff"):
            with Image.open(path) as image:
                if not 1 <= number <= getattr(image, "n_frames", 1):
                    return None
                image.seek(number - 1)
                picture = ImageOps.exif_transpose(image).convert("RGBA")
            picture = Image.alpha_composite(Image.new("RGBA", picture.size, "white"), picture)
            picture.thumbnail((WIDTH, 4000))
        else:
            return None
        out = io.BytesIO()
        picture.convert("RGB").save(out, "JPEG", quality=85)
        return out.getvalue()
    except Exception:
        log.exception("Cannot show page %s", number)
        return None
