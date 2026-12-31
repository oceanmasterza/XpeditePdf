"""Navigate an existing session's undo and redo lists with one verified replay."""

from .engine import guard

CHUNK = 2000
_NAMES = {
    "rotate": "Rotate page",
    "highlight": "Highlight",
    "markup": "Markup",
    "note": "Add note",
    "freehand": "Draw",
    "comment": "Edit comment",
    "remove_mark": "Remove mark",
    "delete": "Delete page",
    "move": "Move page",
    "reverse": "Reverse pages",
    "number_pages": "Page numbers",
    "duplicate": "Duplicate page",
    "append": "Append PDF",
    "insert_pdf": "Insert pages",
    "image": "Replace image",
    "table_row": "Edit table row",
    "edit_link": "Edit page link",
    "image_paint": "Change image opacity or blend mode",
    "crop_image": "Crop image",
    "visibility": "Change layer visibility",
    "vector": "Edit vector path",
    "crop_page": "Crop page",
    "resize_page": "Resize page",
    "deskew": "Straighten scan",
    "replace": "Replace text",
    "ocr": "Recognise text",
    "ocr_range": "Recognise text",
    "correct_ocr": "Correct OCR",
}


def _describe(op):
    # This is a strict projection. Never pass document text, paths, images or
    # OCR data to the UI in a history response.
    kind = op["kind"]
    title = _NAMES.get(kind, "Change")
    page = op["page"] + 1
    location = str(page)
    if kind == "background":
        title = "Remove background" if op["remove"] else "Set background"
        first, last = op["first"] + 1, op["last"]
        location = str(first) if first == last else f"{first}-{last}"
    elif kind == "number_pages":
        first, last = op["first"] + 1, op["last"]
        location = str(first) if first == last else f"{first}-{last}"
        if "watermark" in op:
            title = "Add watermark"
        elif "template" in op:
            title = "Add header" if op["position"].startswith("top-") else "Add footer"
        elif "remove" in op:
            title = {
                "header": "Remove header",
                "footer": "Remove footer",
                "watermark": "Remove watermark",
            }[op["remove"]]
    elif kind == "reorder":
        title = "Copy pages" if op["copy"] else "Move pages"
        first = op["at"] + 1
        last = op["at"] + len(op["selected"])
        location = str(first) if first == last else f"{first}-{last}"
    elif kind == "reverse":
        location = f"{op['first'] + 1}-{op['last'] + 1}"
    elif kind == "move":
        location = f"{page} to {op['target'] + 1}"
    elif kind == "ocr_range":
        location = f"{page}-{op['last'] + 1}"
    elif kind == "insert_pdf":
        first = op["at"] + 1
        last = op["at"] + op["last"] - op["first"]
        location = str(first) if first == last else f"{first}-{last}"
    elif kind == "append":
        location = "End"
    return [title, location]


def _validate(session, revision):
    if session.reason or type(revision) is not int or session.revision != revision:
        raise ValueError("The document changed. Open edit history again.")
    session.unchanged()


def describe(session, cancel, *, revision, focus=None):
    _validate(session, revision)
    current = len(session.past)
    total = current + len(session.future)
    if focus is None:
        focus = current
    if type(focus) is not int or not 0 <= focus <= total:
        raise ValueError("Choose an existing edit.")

    def entry(i):
        return session.past[i] if i < current else session.future[current - i - 1]

    start = (focus // CHUNK) * CHUNK
    rows = []
    for index in range(start, min(start + CHUNK, total + 1)):
        guard(cancel)
        rows.append(_describe(entry(index - 1)) if index else ["Original document", ""])
    saved = None
    if session.saved and len(session.saved) <= total:
        for i, op in enumerate(session.saved):
            guard(cancel)
            if op != entry(i):
                break
        else:
            saved = len(session.saved)
    guard(cancel)
    return dict(
        current=current,
        latest=total,
        baseline=saved,
        offset=start,
        rows=rows,
        revision=revision,
        focus=focus,
    )


def restore(session, cancel, progress, *, revision, step):
    _validate(session, revision)
    current = len(session.past)
    total = current + len(session.future)
    if type(step) is not int or not 0 <= step <= total or step == current:
        raise ValueError("Choose a different edit in this session.")
    guard(cancel)
    if step < current:
        past = session.past[:step]
        future = [*session.future, *reversed(session.past[step:])]
    else:
        cutoff = total - step
        past = [*session.past, *reversed(session.future[cutoff:])]
        future = session.future[:cutoff]
    # Only publish the new cursor after replay and its recovery checkpoint
    # have both succeeded. Do not expose intermediate histories to autosave.
    session._replay(past, cancel, progress=progress)
    session.past, session.future = past, future
