"""Offline word recognition from a single rasterized PDF page.

Call on a background worker. The OCR process receives only PNG bytes.
Coordinates and sizes are pixels in the supplied raster, before PDF transforms.
"""

import math
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
from threading import Event
from time import monotonic


class OcrError(RuntimeError):
    """Recognition failed. The caller should leave the page untouched."""


class OcrCancelled(OcrError):
    """Cancelled before returning any page results."""


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    x: int
    y: int
    width: int
    height: int
    confidence: float  # Tesseract score, 0 to 100, not a calibrated probability
    line: tuple[int, int, int]  # block, paragraph, line


_ROOT = (
    Path(sys._MEIPASS) / "ocr"
    if hasattr(sys, "_MEIPASS")
    else Path(__file__).resolve().parents[2] / ".deps" / "ocr" / "runtime"
)
_NATIVE = {
    "tesseract.exe": "42e96818b5ced7365ee22735867d6ea81169c2a45a2c96e29937c97084e01768",
    "tesseract55.dll": "3b9321c4e95a8d4d5747c525f18c499cf73b8b19e7c285b8a6e97fc132f1ccbd",
    "leptonica-1.87.0.dll": "0016d1f720962f703f036b5c216f02675e5163d2c055278ad6adbcfb0ca653eb",
}
_LANGUAGES = {
    "eng": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
    "deu": "19d219bbb6672c869d20a9636c6816a81eb9a71796cb93ebe0cb1530e2cdb22d",
    "spa": "6f2e04d02774a18f01bed44b1111f2cd7f3ba7ac9dc4373cd3f898a40ea6b464",
    "fra": "ced037562e8c80c13122dece28dd477d399af80911a28791a66a63ac1e3445ca",
}
_HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
)


def available_languages() -> tuple[str, ...]:
    """Return installed language codes in UI order, with English first."""
    if not all((_ROOT / name).is_file() for name in _NATIVE):
        return ()
    return tuple(
        lang for lang in _LANGUAGES if (_ROOT / "tessdata" / f"{lang}.traineddata").is_file()
    )


def _verify_runtime(language: str):
    selected = language.split("+")
    if len(selected) != len(set(selected)) or any(code not in _LANGUAGES for code in selected):
        raise OcrError("Choose installed OCR languages only.")
    expected = _NATIVE | {f"tessdata/{code}.traineddata": _LANGUAGES[code] for code in selected}
    for name, digest in expected.items():
        with (_ROOT / name).open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                raise OcrError(
                    "OCR failed an integrity check. Reinstall its language pack and engine."
                )


def _parse(tsv: bytes, size: tuple[int, int]) -> list[Word]:
    try:
        rows = iter(tsv.decode("utf-8").splitlines())
        if next(rows) != _HEADER:
            raise ValueError
        page = next(rows).split("\t")
        if page[:2] != ["1", "1"] or tuple(map(int, page[8:10])) != size:
            raise ValueError
        words = []
        for row in rows:
            fields = row.split("\t", 11)
            if len(fields) != 12 or fields[1] != "1" or fields[0] not in {"2", "3", "4", "5"}:
                raise ValueError
            if fields[0] != "5" or not fields[11].strip():
                continue
            block, paragraph, line = map(int, fields[2:5])
            x, y, w, h = map(int, fields[6:10])
            score = float(fields[10])
            if not (
                0 <= x < x + w <= size[0]
                and 0 <= y < y + h <= size[1]
                and 0 <= score <= 100
                and fields[11].isprintable()
            ):
                raise ValueError
            words.append(Word(fields[11], x, y, w, h, score, (block, paragraph, line)))
        return words
    except (ValueError, StopIteration):
        raise OcrError("Invalid recognition output. No text layer was added.") from None


def _run(png: bytes, language: str, cancel: Event | None, timeout: float) -> bytes:
    args = [
        str(_ROOT / "tesseract.exe"),
        "stdin",
        "stdout",
        "--tessdata-dir",
        "tessdata",
        "-l",
        language,
        "--oem",
        "1",
        "-c",
        "tessedit_create_tsv=1",
    ]
    with (
        subprocess.Popen(
            args,
            cwd=_ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as process,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        # Writing stdin can itself block on Windows, so watch a separate I/O thread.
        deadline = monotonic() + timeout
        io = pool.submit(process.communicate, png)
        try:
            while not io.done():
                if cancel is not None and cancel.is_set():
                    raise OcrCancelled("OCR cancelled.")
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise OcrError("OCR timed out. Try a lower page resolution.")
                wait([io], timeout=min(remaining, 0.05))
            output, errors = io.result()
        finally:
            if process.poll() is None:
                process.kill()
        if process.returncode or b"Failed loading language" in errors:
            raise OcrError("OCR failed. Check the scan, language data and x64 Visual C++ runtime.")
        return output


def recognize(
    png: bytes,
    language: str = "eng",
    *,
    cancel: Event | None = None,
    timeout: float = 120.0,
) -> list[Word]:
    """Return words in reading order, or [] for a blank page.

    Use a code from available_languages() or combine codes such as 'eng+spa'.
    Input must be a single PNG generated by the page renderer. Errors, cancellation
    and timeouts never return partial words. Timeout is in seconds per page.
    """
    if cancel is not None and cancel.is_set():
        raise OcrCancelled("OCR cancelled.")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Expected a positive OCR timeout.")
    if len(png) < 33 or not png.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"):
        raise OcrError("Expected one PNG page for OCR.")
    size = struct.unpack_from(">II", png, 16)
    if min(size) == 0 or max(size) > 32767 or math.prod(size) > 48_000_000:
        raise OcrError("Page is too large or empty. Render at a lower resolution.")
    try:
        _verify_runtime(language)
        result = _parse(_run(png, language, cancel, timeout), size)
    except OSError as exc:
        raise OcrError("Could not load the offline OCR engine or selected language.") from exc
    if cancel is not None and cancel.is_set():
        raise OcrCancelled("OCR cancelled.")
    return result
