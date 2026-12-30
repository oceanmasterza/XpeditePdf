"""Range-based export and translation. Extracted page numbers are one-based."""

import json
from math import sqrt
from pathlib import Path

import pymupdf as pdf

from .engine import allows_copy, guard
from .reading_order import extracted
from .storage import publish_export, publish_pdf, publish_text


def _translation_text(page, cancel, *, selection=""):
    from .ink import check_ink
    from .text_layers import require_separate

    textpage = require_separate(page, cancel)
    source, notes = extracted(page, selection=selection, textpage=textpage)
    try:
        check_ink(page, cancel)
    except ValueError:
        # Translation can intentionally include a hidden OCR layer. Keep the
        # source available for review and flag the separate ink uncertainty.
        notes += (
            "Page colours could hide text. Check the wording and numbers in another PDF viewer.",
        )
    return source, notes


def _write_image(pix, fmt, stream, cancel):
    """Pixmap.save reopens .name and cannot write to a protected Windows handle."""
    from .snapshot import _Output, _Sink

    sink = _Sink(stream, cancel)
    output = _Output(sink)
    try:
        try:
            if fmt == "png":
                pdf.mupdf.fz_write_pixmap_as_png(output, pix.this)
            else:
                # Mirror Pixmap.save's default quality for our RGB render.
                pdf.mupdf.fz_write_pixmap_as_jpeg(output, pix.this, 95, 0)
        finally:
            output.fz_close_output()
    finally:
        sink.check()


def _positions(page, textpage, cancel):
    """Emit one page in displayed points using the Reader selection geometry."""
    from .page_objects import view_rotation
    from .reading_order import selection_words

    bounds = page.rect
    rotation = view_rotation(page)
    if bounds.is_empty or bounds.is_infinite:
        raise ValueError("Invalid page size.")
    for index, word in enumerate(selection_words(page, textpage=textpage)):
        if index % 128 == 0:
            guard(cancel)
        box = pdf.Rect(word[:4]) * rotation
        if box.is_empty or box.is_infinite:
            raise ValueError("Invalid word position.")
        box &= bounds
        if box.is_empty:
            continue
        yield word[4], box


def _write_words(stream, page, textpage, number, cancel):
    header = dict(page=number, width=page.rect.width, height=page.rect.height)
    stream.write(json.dumps(header, allow_nan=False)[:-1] + ', "words":[')
    for index, (text, box) in enumerate(_positions(page, textpage, cancel)):
        if index:
            stream.write(",")
        stream.write(
            json.dumps(dict(text=text, box=list(box)), ensure_ascii=False, allow_nan=False)
        )
    stream.write("]}")


def execute(action, session, cancel, progress, *, pdf_activity=None, **args):
    session.unchanged()
    doc = session.doc
    guard(cancel)
    if not allows_copy(session):
        raise ValueError("Copying is restricted in this document.")
    if action == "compact":
        from .compact import save

        return save(session, cancel, progress, activity=pdf_activity, **args)
    if action == "split":
        from .split import split

        return split(
            session, args["path"], args.get("chunk_size"), cancel, progress, ends=args.get("ends")
        )
    if action in ("translate", "bilingual"):
        from .translation import export_html, translate_checked, translate_pages
        from .translation.report import SourcePage

        pair = args["pair"]
        extra = {}
        if "glossary" in args:
            from .translation.glossary import Glossary

            extra["glossary"] = Glossary(args["glossary"])
            guard(cancel)
        if action == "translate":
            source, notes = _translation_text(doc[args["index"]], cancel, selection=args["text"])
            if not source.strip():
                raise ValueError("No text found. Run OCR on the page first.")
            result = translate_checked(source, pair, cancel=cancel, **extra)
            return dict(
                source=source, translation=result.text, warnings=notes + tuple(result.warnings)
            )
        first, last = args["first"], args["last"]
        if type(first) is not int or type(last) is not int or not 0 <= first < last <= len(doc):
            raise ValueError("Invalid range")
        indices = range(first, last)
        illustrated = args.get("illustrated", False)
        if type(illustrated) is not bool:
            raise ValueError("Choose whether to include page images.")

        def preview(number):
            from .translation.illustration import render

            guard(cancel)
            session.unchanged()
            if number - 1 not in indices:
                raise ValueError("Unexpected page in the translation.")
            return render(doc[number - 1], cancel)

        def pages():
            for number in indices:
                guard(cancel)
                source, notes = _translation_text(doc[number], cancel)
                if notes:
                    yield SourcePage(number + 1, source, notes)
                else:
                    yield number + 1, source
            session.unchanged()

        results = translate_pages(
            pages(), pair, cancel=cancel, progress=progress, total=len(indices), **extra
        )
        return dict(
            pages=export_html(
                args["path"],
                results,
                pair,
                cancel=cancel,
                before_commit=session.unchanged,
                preview=preview if illustrated else None,
            )
        )
    if action != "export":
        raise ValueError("Unknown document command")
    fmt = args["fmt"]
    words = args.get("words", False)
    if type(words) is not bool or (words and fmt != "json"):
        raise ValueError("Choose JSON for word positions.")
    path = Path(args["path"])
    if path.suffix.lower() != "." + fmt and not (fmt == "tiff" and path.suffix.lower() == ".tif"):
        raise ValueError(f"Choose a .{fmt} destination")
    first, last = args["first"], args["last"]
    if type(first) is not int or type(last) is not int or not 0 <= first < last <= len(doc):
        raise ValueError("Invalid range")
    if fmt in ("png", "jpeg", "webp", "svg") and last != first + 1:
        raise ValueError("Choose one page for PNG, JPEG, SVG or WebP. Use TIFF for multiple pages.")

    def verify():
        guard(cancel)
        session.unchanged()
        guard(cancel)

    if fmt == "pdf":
        staged = publish_pdf(path, verify)
    elif fmt in ("txt", "json", "xml"):
        # Text extraction on a single blank page legitimately emits zero bytes.
        staged = publish_text(path, verify, allow_empty=fmt == "txt")
    elif fmt in (
        "png",
        "jpeg",
        "webp",
        "tiff",
        "docx",
        "odt",
        "md",
        "svg",
        "pptx",
        "odp",
        "epub",
        "html",
    ):
        staged = publish_export(path, verify)
    else:
        raise ValueError("Unsupported export format.")
    with staged as temp:
        if fmt == "pdf":
            from .split import write_range

            write_range(session, temp, first, last, cancel, progress, activity=pdf_activity)
        elif fmt in ("pptx", "odp"):
            from .slide_export import write as write_slides

            return write_slides(doc, temp, first, last, cancel, progress, odp=fmt == "odp")
        elif fmt == "svg":
            from .svg import write as write_svg

            write_svg(doc[first], temp, cancel, progress)
        elif fmt == "md":
            from .markdown_export import write_markdown

            write_markdown(doc, temp, first, last, cancel, progress)
        elif fmt == "html":
            from .html_export import write as write_html

            write_html(doc, temp, first, last, cancel, progress)
        elif fmt == "epub":
            from .epub import write as write_epub

            write_epub(doc, temp, first, last, cancel, progress)
        elif fmt == "odt":
            from .odt import write as write_odt

            write_odt(doc, temp, first, last, cancel, progress)
        elif fmt == "docx":
            from .word_export import write_docx

            write_docx(doc, temp, first, last, cancel, progress)
        elif fmt == "tiff":
            from .tiff_export import write_tiff

            write_tiff(doc, temp, first, last, cancel, progress)
        elif fmt in ("png", "jpeg", "webp"):
            from .ink import require_raster

            page = doc[first]
            require_raster(page)
            zoom = min(
                2,
                sqrt(20_000_000 / page.rect.get_area()),
                12000 / max(page.rect.width, page.rect.height),
            )
            pix = page.get_pixmap(matrix=pdf.Matrix(zoom, zoom))
            guard(cancel)
            if fmt == "webp":
                from .webp_export import write

                write(pix, temp, cancel)
            else:
                _write_image(pix, fmt, temp, cancel)
        elif fmt in ("txt", "json", "xml"):
            from .text_layers import require_separate

            if fmt == "xml":
                from . import word_xml

                temp.write(word_xml.START)
            elif words:
                temp.write('{"schema":"astra.words","version":1,"unit":"pt","pages":[')
            elif fmt == "json":
                temp.write("[")
            previous_group = None
            for index in range(first, last):
                guard(cancel)
                page = doc[index]
                textpage = require_separate(page, cancel)
                if index != first and fmt == "json":
                    temp.write(",\n")
                if fmt == "xml":
                    word_xml.write_page(
                        temp, index + 1, page.rect, _positions(page, textpage, cancel)
                    )
                elif words:
                    _write_words(temp, page, textpage, index + 1, cancel)
                else:
                    from .plain_import import plain_text

                    restored = plain_text(page, textpage, cancel)
                    if restored is None:
                        text, _ = extracted(page, review=False, textpage=textpage)
                        group, explicit = None, True
                    else:
                        text, group, explicit = restored
                    if fmt == "txt" and index != first and (explicit or group != previous_group):
                        temp.write("\f")
                    previous_group = group
                    if fmt == "json":
                        json.dump(dict(page=index + 1, text=text), temp, ensure_ascii=False)
                    else:
                        temp.write(text)
                if index % 20 == 0:
                    progress(index - first + 1, last - first)
            if fmt == "xml":
                temp.write(word_xml.END)
            elif fmt == "json":
                temp.write("]}\n" if words else "]\n")
        guard(cancel)
    return dict(pages=last - first)
