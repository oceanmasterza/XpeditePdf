"""Constrained edits to existing content. Keep replay independent of external assets."""

import pymupdf as pdf

from . import placements
from .page_objects import detach_text_resources, page_text, text_trace, view_rotation
from .references import properties, reachable


def images(page, cancel=None):
    """Show restrictions known on this page before prompting for a replacement."""
    from .search_images import has_labels

    found = _inventory(page, cancel)
    if not found:
        return found
    labelled = has_labels(page.parent.this.fz_load_page(page.number))
    for item in found:
        try:
            placements.check_resource(page.parent, item["xref"])
        except ValueError as exc:
            item["blocked"] = str(exc)
        else:
            if labelled:
                item["blocked"] = (
                    "This page may have an accessible label. Replacing an image "
                    "could leave an incorrect description."
                )
    return found


def _inventory(page, cancel):
    """Return directly placed, visible XObjects. Ignore unused resource entries."""
    result = {}
    try:
        draws = placements.inspect(page, cancel)
    except (ValueError, RuntimeError, OverflowError) as error:
        reason = str(error)
    else:
        ambiguous = placements.coincident(draws)
        for index, draw in enumerate(draws):
            if not pdf.Rect(draw.rect).intersects(page.rect):
                continue
            item = result.setdefault(
                draw.xref,
                dict(
                    xref=draw.xref,
                    width=draw.width,
                    height=draw.height,
                    rect=list(draw.rect),
                    placements=[],
                ),
            )
            try:
                placements.supported(page, draw, ambiguous)
            except ValueError as error:
                item["reason"] = str(error)
            else:
                item["placements"].append(dict(occurrence=index, rect=list(draw.rect)))
        return list(result.values())
    for item in page.get_images(full=True):
        if item[-1] or item[0] in result:
            continue
        rect = page.get_image_bbox(item) * view_rotation(page)
        if rect.is_valid and not rect.is_infinite and rect.intersects(page.rect):
            result[item[0]] = dict(
                xref=item[0],
                width=item[2],
                height=item[3],
                rect=list(rect),
                placements=[],
                reason=reason,
            )
    return list(result.values())


def prepare(page, op, cancel, progress):
    kind = op["kind"]
    if kind == "ocr":
        from .ocr.overlay import prepare as recognize

        progress(0, 1)
        op["words"] = recognize(page, op["language"], cancel)
        progress(1, 1)
    elif kind == "image":
        if "occurrence" in op:
            placements.target(page, op, cancel)
        elif op["xref"] not in {info["xref"] for info in _inventory(page, cancel)}:
            raise ValueError("Image does not belong to this page.")
        from .creation import replacement

        op["image"], webp = replacement(op.pop("path"), cancel)
        if webp:
            op["webp"] = True
    elif kind == "replace":
        from .typography import prepare as plan_text

        plan_text(page, op, cancel)


def _nested_graphics(page, resources, objects, xref):
    # Global xref replacement also modifies indirect uses: masks, patterns,
    # Form XObjects, Type 3 glyphs, annotation appearances and thumbnails.
    # Only ordinary top-level XObject names have a checked placement below.
    m = pdf.mupdf
    yield from properties(resources, ("XObject",))
    for item in properties(objects):
        if m.pdf_to_num(item) != xref:
            yield item
    yield m.pdf_dict_gets(page, "Thumb")
    entries = m.pdf_dict_gets(page, "Annots")
    for i in range(m.pdf_array_len(entries)):
        yield m.pdf_dict_gets(m.pdf_array_get(entries, i), "AP")


def _check_image_change(doc, xref, cancel, *, global_change):
    # Image objects can appear through nested forms or on more than one page.
    # Replacing them would leave a stale invisible layer searchable on any of
    # those pages. Also enforce this on replay of older recovery files.
    from .search_images import has_labels

    placements.check_resource(doc, xref)
    m = pdf.mupdf
    native = pdf._as_pdf_document(doc)
    seen = set()
    for index in range(len(doc)):
        if cancel.is_set():
            raise InterruptedError("Image change cancelled.")
        node = m.pdf_lookup_page_obj(native, index)
        resources = m.pdf_dict_gets_inheritable(node, "Resources")
        objects = m.pdf_dict_gets(resources, "XObject")
        if global_change:
            roots = _nested_graphics(node, resources, objects, xref)
            if xref in reachable(roots, cancel, seen=seen):
                raise ValueError(
                    f"Page {index + 1} references this image through another resource. "
                    "Cannot verify nested drawings, masks or OCR. Choose one placement."
                )
        if any(m.pdf_to_num(item) == xref for item in properties(objects)):
            page = doc[index]
            try:
                boxes = [
                    pdf.Rect(draw.rect) * ~view_rotation(page)
                    for draw in placements.inspect(page, cancel)
                    if draw.xref == xref
                ]
            except (ValueError, RuntimeError, OverflowError):
                # The conservative fallback includes nested forms. Their image
                # positions cannot be mapped to direct content operands.
                boxes = page.get_image_rects(xref)
            else:
                # Copy-on-write can leave an unused name in a resource dict.
                if not boxes:
                    continue
            if has_labels(doc.this.fz_load_page(index)):
                raise ValueError(
                    f"Page {index + 1} may contain an accessible image label. "
                    "Replacing the image could leave an incorrect description."
                )
            spans = text_trace(page)
            if any(span["type"] == 3 or span["opacity"] <= 0 for span in spans):
                raise ValueError(
                    f"Page {index + 1} uses this image with invisible text. "
                    "Replacing it could leave incorrect OCR text. Replace the scan before OCR."
                )
            # Some scanners print normal text *under* an opaque page image.
            # Even visible text overlaid on a scan could describe the old image.
            if spans:
                if not boxes or any(
                    rect.intersects(pdf.Rect(span["bbox"])) for rect in boxes for span in spans
                ):
                    raise ValueError(
                        f"Page {index + 1} has overlapping or hidden text. "
                        "Replacing this image could leave stale OCR text."
                    )


def apply(doc, page, op, cancel):
    kind = op["kind"]
    if kind == "ocr":
        from .ocr.overlay import apply as add_layer
        from .ocr.word_store import unpack

        add_layer(page, unpack(op["words"], cancel))
    elif kind == "visibility":
        from .visibility import apply as apply_visibility

        apply_visibility(doc, op, cancel)
    elif kind == "vector":
        from .vectors import apply as edit_path

        edit_path(doc, page, op, cancel)
    elif kind == "table_row":
        from .table_row import apply as edit_row

        edit_row(doc, page, op, cancel)
    elif kind == "edit_link":
        from .edit_link import apply as apply_link

        apply_link(doc, op, cancel)
    elif kind == "image_paint":
        from .image_paint import apply as paint_image

        paint_image(doc, page, op, cancel)
    elif kind == "crop_image":
        from .crop import apply as crop_image

        crop_image(doc, page, op, cancel)
    elif kind == "image":
        _check_image_change(doc, op["xref"], cancel, global_change="occurrence" not in op)
        # Allocate the replacement directly. Page.replace_image() also registers
        # a second, unused image in page resources, confusing subsequent edits.
        native = pdf.mupdf
        first_new = doc.xref_length()
        from .history_media import Image as HistoryImage

        data = op["image"]
        if isinstance(data, HistoryImage):
            data = data.read(cancel)
        if op.get("webp") is True:
            from .webp_sheet import replacement_ref

            ref = replacement_ref(doc, data, cancel)
        else:
            image = native.fz_new_image_from_buffer(pdf.JM_BufferFromBytes(data))
            ref = native.pdf_add_image(pdf._as_pdf_document(doc), image)
        source = native.pdf_to_num(ref)
        # MuPDF can reuse an existing image by digest. Only compress a new
        # raw stream, and bound the temporary buffer needed during replay.
        if source >= first_new and doc.xref_get_key(source, "Filter")[0] == "null":
            kind, length = doc.xref_get_key(source, "Length")
            if kind == "int" and 4096 <= int(length) <= 16 * 1024**2:
                doc.update_stream(source, doc.xref_stream_raw(source), compress=True)
        if "occurrence" in op:
            placements.replace(page, op, ref, cancel)
        elif source != op["xref"]:
            doc.xref_copy(source, op["xref"])
    elif kind == "replace":
        if "format_version" in op:
            from .typography import apply as replace

            if op["format_version"] == 3:
                from .reflow import apply as reflow

                return reflow(doc, page, op, cancel)
            if op["format_version"] not in (1, 2):
                raise ValueError("Unsupported text edit format.")
            return replace(doc, page, op, cancel)
        # Preserve the exact black Helvetica layout of pre-v1 journals.
        detach_text_resources(page)
        box = pdf.Rect(op["box"])
        original_links = page.get_links()
        original_annotations = page.annot_xrefs()
        before = page_text(page, "words")
        outside = [w[4] for w in before if not pdf.Rect(w[:4]).intersects(box)]
        inner = pdf.Rect(
            box.x0 + 0.1, box.y0 + box.height * 0.35, box.x1 - 0.1, box.y1 - box.height * 0.35
        )
        page.add_redact_annot(inner, fill=False, cross_out=False)
        if not page.apply_redactions(images=0, graphics=0, text=0):
            raise ValueError("Text removal failed.")
        if page.get_links() != original_links or page.annot_xrefs() != original_annotations:
            raise ValueError("Cannot change this text without changing links or annotations.")
        if [w[4] for w in page_text(page, "words")] != outside:
            raise ValueError("Could not isolate this text without affecting nearby content.")
        # Encode explicitly so text resembling PDF operators remains literal.
        encoded = op["value"].encode("cp1252").hex()
        page.insert_text(
            (box.x0, op["baseline"]), f"[<{encoded}>]", fontsize=op["size"], fontname="helv"
        )
        if op["value"].strip() not in page_text(page):
            raise ValueError("The replacement did not extract correctly.")
    else:
        raise ValueError("Unknown edit")
