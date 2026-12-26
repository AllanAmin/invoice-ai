"""Saves uploaded files safely."""
import hashlib
import uuid
from pathlib import Path
from typing import BinaryIO

from app.config import settings

EXTENSIONS = {
    ".pdf": "pdf", ".jpg": "jpg", ".jpeg": "jpg", ".png": "png", ".tif": "tiff",
    ".tiff": "tiff", ".xlsx": "xlsx", ".xls": "xls", ".csv": "csv",
}
SIGNATURES = {
    "jpg": (b"\xff\xd8\xff",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "tiff": (b"II*\x00", b"MM\x00*"),
    "xlsx": (b"PK\x03\x04",),
    "xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
}


class FileRejected(Exception):
    """The message is shown to the user."""


def detect_type(file_name: str, start: bytes) -> str:
    """The name can lie (virus.exe renamed to invoice.pdf), so check the first bytes too."""
    file_type = EXTENSIONS.get(Path(file_name).suffix.lower())
    if file_type is None:
        raise FileRejected("File type not supported. Use PDF, JPG, PNG, TIFF, XLSX, XLS or CSV.")
    if not start:
        raise FileRejected("The file is empty.")
    if file_type == "pdf":
        ok = b"%PDF-" in start
    elif file_type == "csv":
        ok = b"\x00" not in start or start.startswith((b"\xff\xfe", b"\xfe\xff"))  # UTF-16 text
    else:
        ok = start.startswith(SIGNATURES[file_type])
    if not ok:
        raise FileRejected(f"The content is not a valid {file_type.upper()} file.")
    return file_type


def save_upload(source: BinaryIO, file_name: str) -> tuple[Path, str, int, str]:
    """Copy to storage in small pieces. Returns path, type, size and SHA-256."""
    chunk = source.read(1024 * 1024)
    file_type = detect_type(file_name, chunk[:1024])
    folder = Path(settings.storage_dir)
    folder.mkdir(parents=True, exist_ok=True)
    # A random name: the user's file name never becomes a path on our disk
    path = folder / f"{uuid.uuid4().hex}.{file_type}"
    digest, size = hashlib.sha256(), 0
    try:
        with path.open("wb") as target:
            while chunk:
                size += len(chunk)
                if size > settings.max_file_mb * 1024 * 1024:
                    raise FileRejected(f"The file is larger than {settings.max_file_mb} MB.")
                digest.update(chunk)
                target.write(chunk)
                chunk = source.read(1024 * 1024)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path, file_type, size, digest.hexdigest()
