"""Single-file UTF-8 HTML with page sections and embedded PNG previews."""

from base64 import b64encode
from hashlib import sha256
from html import escape
from xml.etree import ElementTree as ET

from . import chapter_export
from .creation import MAX_BYTES
from .engine import guard
from .word_export import _preview


def write(doc, stream, first, last, cancel, progress):
    digest = sha256()
    total = last - first + 1
    limit = "Choose fewer pages to keep HTML within 64 MiB."

    def emit(data):
        guard(cancel)
        if stream.tell() + len(data) > MAX_BYTES:
            raise ValueError(limit)
        digest.update(data)
        stream.write(data)

    for number, items in chapter_export.pages(doc, first, last, cancel):
        label = chapter_export.title(items, number)
        if number == first + 1:
            emit(
                (
                    '<!doctype html>\n<html lang="und"><head><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width, initial-scale=1">'
                    f"<title>{escape(label)}</title><style>{chapter_export.PRINT_STYLE}</style>"
                    "</head><body>\n"
                ).encode()
            )
        section = ET.Element("section", {"id": f"page-{number}", "aria-label": label})
        remaining = MAX_BYTES - stream.tell()

        def picture(item):
            nonlocal remaining
            data = _preview(doc, item)
            remaining -= 4 * ((len(data) + 2) // 3)
            if remaining < 0:
                raise ValueError(limit)
            return "data:image/png;base64," + b64encode(data).decode("ascii")

        chapter_export.populate(section, items, number, picture, cancel)
        # XML escapes '<' even in labels. HTML needs paired tags for empty
        # table cells but treats img as a void element.
        markup = ET.tostring(section, encoding="utf-8", short_empty_elements=False)
        emit(markup.replace(b"</img>", b""))
        emit(b"\n")
        progress(number - first, total)
    emit(b"</body></html>\n")
    stream.seek(0)
    check = sha256()
    while data := stream.read(1024**2):
        guard(cancel)
        check.update(data)
    if check.digest() != digest.digest():
        raise ValueError("Could not verify the saved HTML.")
    progress(total, total)
    guard(cancel)
