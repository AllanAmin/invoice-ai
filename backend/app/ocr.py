"""Reads text from an image with Tesseract, including poor scans."""
from PIL import Image, ImageChops, ImageFilter, ImageOps
from pytesseract import Output, TesseractError, image_to_data, image_to_osd

GOOD_CONFIDENCE = 75
CLEAN_SIZE = 1800
TIMEOUT_SECONDS = 60


def to_gray(image: Image.Image) -> Image.Image:
    image = ImageOps.exif_transpose(image)  # phone photos store their rotation separately
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        image = image.convert("RGBA")
        white = Image.new("RGBA", image.size, "white")
        image = Image.alpha_composite(white, image)
    gray = image.convert("L")
    if max(gray.size) < 1800:  # Tesseract needs letters of about 30 pixels
        factor = min(3, 1800 / max(gray.size))
        gray = gray.resize((round(gray.width * factor), round(gray.height * factor)), Image.LANCZOS)
    return ImageOps.autocontrast(gray, cutoff=1)


def clean(gray: Image.Image) -> Image.Image:
    """Remove shadows and specks: compare every pixel with its blurred surroundings."""
    # In a large picture the specks are too big for the filter below, and OCR is slow
    if max(gray.size) > CLEAN_SIZE:
        gray = ImageOps.contain(gray, (CLEAN_SIZE, CLEAN_SIZE), Image.LANCZOS)
    background = gray.filter(ImageFilter.GaussianBlur(40))
    flat = ImageChops.subtract(gray, background, offset=200)
    return ImageOps.autocontrast(flat.filter(ImageFilter.MedianFilter(3)), cutoff=1)


def read(gray: Image.Image, page_mode: int) -> tuple[str, float, int]:
    """Returns text, average confidence (0-100), and a score to compare attempts."""
    data = image_to_data(
        gray, config=f"--oem 1 --psm {page_mode}", output_type=Output.DICT, timeout=TIMEOUT_SECONDS
    )
    lines: dict[tuple, list[str]] = {}
    confidences = []
    score = 0
    for i, word in enumerate(data["text"]):
        if word.strip():
            key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
            lines.setdefault(key, []).append(word)
            confidences.append(float(data["conf"][i]))
            # Count letters of clearly read words. A garbled page gives mostly single characters.
            letters = sum(c.isalnum() for c in word)
            if letters >= 2 and confidences[-1] >= 60:
                score += letters
    if not confidences:
        return "", 0.0, 0
    average = sum(confidences) / len(confidences)
    return "\n".join(" ".join(words) for words in lines.values()), average, score


def ocr_image(image: Image.Image) -> tuple[str, float]:
    """Try the normal way first. Only if the result is unsure, try harder and keep the best."""
    gray = to_gray(image)
    best = read(gray, page_mode=6)  # 6 keeps a table row on one line
    if best[1] >= GOOD_CONFIDENCE:
        return best[0], best[1]

    try:
        rotation = image_to_osd(gray, output_type=Output.DICT, timeout=TIMEOUT_SECONDS)["rotate"]
    except (TesseractError, RuntimeError):  # too little text to tell
        rotation = 0
    if rotation:
        gray = gray.rotate(-rotation, expand=True)
        best = max(best, read(gray, page_mode=6), key=lambda r: r[2])
    if best[1] < GOOD_CONFIDENCE:
        best = max(best, read(clean(gray), page_mode=6), key=lambda r: r[2])
    return best[0], best[1]
