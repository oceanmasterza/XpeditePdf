"""Streaming, page-aligned bilingual review document."""

from collections.abc import Iterable, Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from html import escape
from pathlib import Path

from ..storage import publish_text
from .client import PAIRS, TranslationSession
from .direction import direction_notes


@dataclass(frozen=True)
class SourcePage:
    number: int
    source: str
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class TranslatedPage:
    number: int
    source: str
    text: str
    warnings: tuple[str, ...]


def _guard(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError("Translation cancelled.")


def translate_pages(
    pages: Iterable[tuple[int, str] | SourcePage],
    pair: str = "en-es",
    *,
    cancel=None,
    progress=None,
    total: int | None = None,
    glossary=None,
) -> Iterator[TranslatedPage]:
    """Translate (one-based PDF page number, text) pairs, in the supplied order.

    SourcePage also carries review notes from extraction.
    Pass total with progress for a determinate progress indicator. Exhaust the
    iterator or close it to release the inference process.
    """
    _guard(cancel)
    with TranslationSession(pair) as session:
        for done, page in enumerate(pages, start=1):
            _guard(cancel)
            if isinstance(page, SourcePage):
                number, source, notes = page.number, page.source, page.warnings
            else:
                number, source = page
                notes = ()
            if type(number) is not int or number < 1:
                raise ValueError("Page numbers start at 1.")
            if glossary is not None:
                result = glossary.translate(session, source, cancel=cancel)
            else:
                result = session.translate(source, cancel=cancel)
            warnings = direction_notes(source, pair) + tuple(result.warnings)
            if not source.strip():
                warnings = ("No extractable text. Run OCR on this page.",)
            if progress is not None:
                progress(done, total)
            _guard(cancel)
            yield TranslatedPage(number, source, result.text, notes + tuple(warnings))


_HEADER = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Bilingual review</title>
<style>
body { font: 1rem/1.55 "Segoe UI", sans-serif; color: #142534; background: #fff;
       margin: 2rem auto; padding: 0 4vw; max-width: 72rem; }
h1, h2, p { margin: 0; }
h1 { font-size: 1.6rem; font-weight: 600; }
header, h2 { break-after: avoid; }
header p { color: #45586a; }
section { margin-top: 2rem; border-top: .13rem solid #116c66; }
h2 { font-size: 1.15rem; padding: .7rem 0; }
aside { background: #fff6d9; color: #764408; padding: .5rem 1rem; }
.pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1.6rem;
        padding: .55rem 0; border-top: 1px solid #d7e0e6; break-inside: avoid; }
.pair p { white-space: pre-wrap; overflow-wrap: anywhere; }
.pair b { color: #125d59; font-weight: 600; }
@media screen and (max-width: 40rem) {
 .pair { display: block; }
 .pair p + p { margin-top: .4rem; padding-left: .8rem; border-left: .2rem solid #116c66; }
 .pair b + b::before { content: " / "; }
}
@media print { body { margin: 0; padding: 0; font-size: 10pt; } }
</style></head><body>
<header><h1>Bilingual review</h1>
<p>Extracted pages can include hidden text. Check names, figures and units against the original PDF before sharing.</p></header>
"""


def alignment_warning(source: str, target: str) -> str:
    """Detect unreliable physical line pairs before displaying any paired text."""
    if len(source) + len(target) > 250_000:
        return "Text is too long for line matching. Review each column independently."
    left, right = source.splitlines(), target.splitlines()
    if len(left) != len(right):
        return "Line counts differ. Review each column independently."
    if any(bool(a.strip()) != bool(b.strip()) for a, b in zip(left, right, strict=True)):
        return "Blank lines differ. Review each column independently."
    return ""


_ILLUSTRATED = (
    _HEADER.replace("default-src 'none';", "default-src 'none'; img-src data:;")
    .replace(
        "</style>",
        """
figure { margin: 0 0 1rem; min-width: 0; }
figure img { display: block; width: 100%; height: auto; box-sizing: border-box;
             border: 1px solid #cbd6de; background: white; object-fit: contain; }
figcaption { font-size: .875rem; margin-top: .4rem; color: #45586a; }
.reading { min-width: 0; }
.reading .pair:has(> p:empty + p:empty) { padding: 0; border: 0; }
.reading .pair:has(> p:empty + p:empty) p { margin: 0; padding: 0; border: 0; }
@media screen and (min-width: 68rem) {
 body { max-width: 94rem; }
 .spread { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 3fr);
           gap: 2rem; align-items: start; }
 figure { position: sticky; top: 1rem; }
 figure img { max-height: 76vh; }
}
@media print {
 figure { break-inside: avoid; }
 figure img { max-height: 52vh; }
}
</style>""",
    )
    .replace(
        "Extracted pages can include hidden text.",
        "Page images include visible edits and marks. Extracted pages can include hidden text.",
    )
)


def _write_preview(out, number, preview, cancel):
    from base64 import b64encode

    _guard(cancel)
    width, height, png = preview(number)
    _guard(cancel)
    if (
        type(width) is not int
        or type(height) is not int
        or not 0 < width <= 2400
        or not 0 < height <= 2400
        or not isinstance(png, bytes)
        or not png.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        or not png.endswith(b"\x00\x00\x00\x00IEND\xae\x42\x60\x82")
        or int.from_bytes(png[16:20], "big") != width
        or int.from_bytes(png[20:24], "big") != height
    ):
        raise ValueError("Invalid PNG page preview.")
    from io import BytesIO

    from PIL import Image

    try:
        with Image.open(BytesIO(png), formats=("PNG",)) as check:
            if check.mode != "RGB" or check.size != (width, height):
                raise ValueError("Unexpected page preview dimensions or colours.")
            check.verify()
    except (OSError, SyntaxError) as exc:
        raise ValueError("Invalid PNG page preview.") from exc
    out.write(
        f'<div class="spread"><figure><img width="{width}" height="{height}" '
        f'alt="Page {number} as displayed in the PDF" loading="lazy" '
        'src="data:image/png;base64,'
    )
    # Keep base64 chunk boundaries divisible by three. Don't retain an
    # entire encoded copy of this sheet or any pixels from earlier pages.
    step = 96 * 1024
    for start in range(0, len(png), step):
        _guard(cancel)
        out.write(b64encode(png[start : start + step]).decode("ascii"))
    out.write(
        '" /><figcaption>Page image for reference. Text in the image stays in its original language.'
        '</figcaption></figure><div class="reading">\n'
    )


def _write_page(out, page, pair, preview, cancel):
    names = {"en": "English", "es": "Spanish"}
    src, dst = pair.split("-")
    out.write(f"<section><h2>Page {escape(str(page.number))}</h2>\n")
    if preview is not None:
        if type(page.number) is not int or page.number < 1:
            raise ValueError("Invalid preview page number.")
        _write_preview(out, page.number, preview, cancel)
    for message in page.warnings:
        out.write(f"<aside>{escape(message)}</aside>\n")
    flagged = any(note in page.warnings for note in direction_notes(page.source, pair))
    if flagged:
        # Do not inherit the document language when the source is uncertain.
        out.write(
            f'<div class="pair"><b>Original (requested {names[src]})</b><b>{names[dst]}</b></div>\n'
        )
        src = ""
    else:
        out.write(f'<div class="pair"><b>{names[src]}</b><b>{names[dst]}</b></div>\n')
    warning = alignment_warning(page.source, page.text)
    if warning:
        out.write(f"<aside>{escape(warning)}</aside>\n")
        source, target = [page.source], [page.text]
    else:
        source, target = page.source.splitlines(), page.text.splitlines()
    for left, right in zip(source, target, strict=True):
        out.write(
            f'<div class="pair"><p lang="{src}" dir="auto">{escape(left)}</p>'
            f'<p lang="{dst}" dir="auto">{escape(right)}</p></div>\n'
        )
    if preview is not None:
        out.write("</div></div>\n")
    out.write("</section>\n")


def export_html(
    destination: str | Path,
    pages: Iterable[TranslatedPage],
    pair: str = "en-es",
    *,
    cancel=None,
    before_commit=None,
    preview=None,
) -> int:
    """Publish a review atomically, always closing the translated page iterator.

    The optional preview callback receives a one-based page number. It returns
    (pixel width, height, opaque RGB PNG bytes) from a trusted renderer.
    """
    if Path(destination).suffix.lower() not in (".html", ".htm"):
        raise ValueError("Choose an HTML file.")
    if pair not in PAIRS:
        raise ValueError("Choose en-es or es-en.")

    def verify():
        _guard(cancel)
        if before_commit is not None:
            before_commit()
            _guard(cancel)

    count = 0
    with ExitStack() as stack:
        stream = iter(pages)
        if hasattr(stream, "close"):
            stack.callback(stream.close)
        _guard(cancel)
        with publish_text(destination, verify) as out:
            out.write(_ILLUSTRATED if preview is not None else _HEADER)
            for page in stream:
                _guard(cancel)
                _write_page(out, page, pair, preview, cancel)
                count += 1
            if not count:
                raise ValueError("Choose at least one page.")
            out.write("</body></html>\n")
            # A producer can still fail during close. Commit only after that
            # final check. ExitStack handles early exits without a second close.
            stack.close()
            _guard(cancel)
    return count
