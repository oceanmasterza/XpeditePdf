"""Open an on-demand comment list and recheck the chosen mark on its page."""

from pathlib import Path

from PySide6.QtWidgets import QApplication, QFileDialog
from shiboken6 import isValid

from core.comment_export import fingerprint
from core.worker import MAX_MARK_CHARS, MAX_MARK_ROWS

from . import review_marks
from .comment_list import CommentList


def verified(data, count):
    if type(data) is not dict:
        raise ValueError
    unavailable = data.get("authors_unavailable") is True
    if set(data) != {"rows", "authors_unavailable" if unavailable else "authors"}:
        raise ValueError
    rows = data["rows"]
    if type(rows) is not list or len(rows) > MAX_MARK_ROWS:
        raise ValueError
    authors = [""] * len(rows) if unavailable else data["authors"]
    if type(authors) is not list or len(authors) != len(rows):
        raise ValueError
    previous = 0
    remaining = MAX_MARK_CHARS
    for item, author in zip(rows, authors, strict=True):
        if type(item) is not list or len(item) != 3:
            raise ValueError
        index, kind, comment = item
        if (
            type(index) is not int
            or not previous <= index < count
            or type(kind) is not str
            or kind not in review_marks.KINDS
            or type(comment) is not str
            or type(author) is not str
            or len(author) > 512
            or len(comment) + len(author) > remaining
            or "\x00" in author
        ):
            raise ValueError
        author.encode("utf-8")
        remaining -= len(comment) + len(author)
        previous = index
    return rows, None if unavailable else authors


def _current(win):
    if (
        not isValid(win)
        or not win.isVisible()
        or not win.navigation.active()
        or win.print_job
        or win.bridge.stopping
        or QApplication.activeModalWidget() is not None
    ):
        return None
    return review_marks.target(win)


def _export(win, dialog, page, authors):
    def current():
        return (
            isValid(win)
            and isValid(dialog)
            and win.review_dialog is dialog
            and QApplication.activeModalWidget() is dialog
            and win.navigation.active(review=dialog)
            and not win.print_job
            and not win.bridge.stopping
            and review_marks.target(win) == page
        )

    if not current():
        return
    indices = list(dialog.model.visible)
    if not indices:
        return
    suggested = win.path.with_name(f"{win.path.stem} - comments.json")
    noun = "mark" if len(indices) == 1 else "marks"
    target = QFileDialog.getSaveFileName(
        dialog,
        f"Save {len(indices):,} matching {noun} with full comments",
        str(suggested),
        "JSON (*.json)",
        options=QFileDialog.Option.DontConfirmOverwrite,
    )[0]
    if not current() or not target:
        return
    if not Path(target).suffix:
        target += ".json"
    if Path(target).suffix.lower() != ".json":
        dialog.detail.setText("Choose a new file ending in .json.")
        return
    if indices != list(dialog.model.visible):
        dialog.detail.setText("The list changed. Check the filter and try again.")
        return
    expected = fingerprint(dialog.model.rows, indices, authors=authors)
    controls = (
        dialog.search,
        dialog.author,
        dialog.kind,
        dialog.commented,
        dialog.table,
        dialog.go,
        dialog.export,
    )
    for control in controls:
        control.setEnabled(False)
    dialog.detail.setText("Checking comments before saving…")
    dialog.dismiss.setText("Cancel")
    dialog.dismiss.setFocus()

    def cancel():
        if win.busy and not win.cancelling:
            win.cancel_job()

    dialog.rejected.connect(cancel)

    def saved(reply):
        if not isValid(win):
            return
        active = isValid(dialog) and win.review_dialog is dialog
        if active:
            dialog.rejected.disconnect(cancel)
        if type(reply) is dict and reply.get("occupied") is True and active:
            for control in controls:
                control.setEnabled(True)
            dialog.dismiss.setText("Close")
            dialog.detail.setText("Name already in use. Choose another.")
            dialog.export.setFocus()
            return
        if (
            type(reply) is dict
            and type(reply.get("rows")) is int
            and reply == {"rows": len(indices)}
        ):
            win.notify(f"Saved {len(indices):,} {noun} to {target}")
        else:
            win.notify("Could not confirm the JSON file. Check the destination before retrying.")
        if active:
            dialog.reject()

    win.job(
        "comment_export",
        saved,
        "Rechecking comments",
        revision=win.state["revision"],
        indices=indices,
        include_authors=authors is not None,
        expected=expected,
        target=target,
    )


def start(win):
    page = _current(win)
    if page is None:
        return
    count = win.state["count"]

    def received(data):
        if _current(win) != page or win.state["count"] != count:
            if isValid(win):
                win.notify("The document changed. Open All comments again.")
            return
        try:
            rows, authors = verified(data, count)
        except ValueError:
            win.notify("Could not verify the document comments.")
            return
        if not rows:
            win.notify("No visible marks or comments in this document.")
            return

        def open_mark(row):
            if _current(win) != page or type(row) is not int or not 0 <= row < len(rows):
                return
            dest, kind, comment = rows[row]
            first = row
            while first and rows[first - 1][0] == dest:
                first -= 1
            selection = row - first, kind, comment, dialog.match_offset

            def drawn():
                if _current(win) == (*page[:-1], dest):
                    review_marks.start(win, selection=selection)

            if dest == win.index:
                drawn()
            else:
                win.goto(dest, after_draw=drawn)

        def finished(_result):
            dialog.open_mark = None
            if isValid(win) and win.review_dialog is dialog:
                win.review_dialog = None
                win.model.modelReset.disconnect(dialog.reject)
                if win.key is not None:
                    win.navigation.resume()

        dialog = CommentList(win, rows, open_mark, authors=authors)
        if authors is None:
            dialog.author_notice.show()
        dialog.export.clicked.connect(lambda: _export(win, dialog, page, authors))
        win.review_dialog = dialog
        win.model.modelReset.connect(dialog.reject)
        dialog.finished.connect(finished)
        win.notify(f"Visible marks and comments in this document   {len(rows):,}")
        dialog.open()

    win.job("document_marks", received, "Reading document comments", include_authors=True)
