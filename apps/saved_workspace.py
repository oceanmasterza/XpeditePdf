"""User-requested, account-local reading positions. No startup or shutdown hook."""

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QMessageBox
from shiboken6 import isValid

from core import workspace_store as store
from core.workspace_stamp import stamp_at

from .view_position import capture
from .workspace import Workspace


def _stamp(value):
    try:
        with store.hold_local(value) as path:
            return list(stamp_at(path))
    except (OSError, store.WorkspaceError):
        return None


def _available(view):
    return view["stamp"] == _stamp(view["path"])


def _record(win):
    if (
        win.busy
        or not win.original_stamp
        or win.print_job
        or win.presentation
        or win.review_dialog
        or win.password_path
        or win.saved_position is not None
        or win in win.workspace._dialogs
        or win in win.workspace._pending
        or win.state.get("revision") != 0
        or any(win.state.get(k) for k in ("reason", "dirty", "undo", "redo", "has_forms"))
    ):
        return None
    anchor = capture(win)
    if anchor is None:
        return None
    # The worker holds the original read-sharing lock. Confirm the same
    # file before recording its Windows change time, even on a clean tab.
    stamp = _stamp(win.path)
    if not stamp or stamp[:4] != win.original_stamp:
        return None
    view = dict(
        path=str(win.path),
        stamp=stamp,
        index=win.index,
        count=win.state["count"],
        zoom=win.zoom,
        flow=win.flow is not None,
        anchor=anchor,
    )
    return store.validate_view(view)


def snapshot(active):
    """Capture later actions separately from the exact tab identities being confirmed."""
    windows, tokens = [], []
    count = 0
    owners = [w for w in Workspace._shown if w.isVisible() and not w._closing]
    if active not in owners:
        raise store.WorkspaceError("The active window has changed.")
    for shell in owners:
        docs = shell.documents()
        tokens.append(
            (
                shell,
                shell.current(),
                tuple((doc, doc.open_generation, doc.model.epoch) for doc in docs),
            )
        )
        tabs = [_record(doc) for doc in docs]
        count += sum(
            bool(doc.path or doc.password_path or doc.busy or doc in shell._pending) for doc in docs
        )
        windows.append(dict(tab=shell.tabs.currentIndex(), tabs=tabs))
    original = dict(schema=store.SCHEMA, window=owners.index(active), windows=windows)
    result = store.filtered(original, lambda view: view is not None)
    if result is None:
        raise store.WorkspaceError(
            "Open an unedited local PDF and wait for its page to load before saving a workspace."
        )
    return store.validate(result), count - _size(result), tokens


def _size(data):
    return sum(len(group["tabs"]) for group in data["windows"])


def _describe(data):
    views, windows = _size(data), len(data["windows"])
    return f"{views} {'view' if views == 1 else 'views'} in {windows} {'window' if windows == 1 else 'windows'}"


def _confirm(win, title, question, text, action):
    box = QMessageBox(QMessageBox.Icon.Question, title, question, parent=win)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setInformativeText(text)
    accept = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    if not isValid(box):
        return False
    agreed = box.clickedButton() is accept
    box.deleteLater()
    return agreed


def perform(win, operation):
    shell = win.workspace
    if not shell or shell._closing or shell.current() is not win:
        return
    generation = win.open_generation

    def current():
        return (
            isValid(win)
            and win.workspace is shell
            and isValid(shell)
            and shell.current() is win
            and not shell._closing
            and win.open_generation == generation
        )

    try:
        with store.exclusive() as slot:
            if operation == "Save":
                captured = snapshot(shell)
                data, skipped, _ = captured
                notice = ""
                if skipped:
                    notice = (
                        f"Skipped {skipped} edited, restricted, pending or unavailable "
                        f"{'view' if skipped == 1 else 'views'}.\n\n"
                    )
                replace = slot.exists()
                if (
                    not _confirm(
                        win,
                        "Save workspace",
                        f"Save {_describe(data)} from this app?",
                        notice
                        + "Saves local PDF paths, file identities and reading positions for this "
                        "Windows account. Only open, unedited originals are included. The portable and "
                        "installed apps share one workspace. It stays on this PC after uninstall. "
                        "To remove it, choose Forget workspace before uninstalling."
                        + ("\n\nThis replaces your saved workspace." if replace else ""),
                        "Replace" if replace else "Save",
                    )
                    or not current()
                ):
                    return
                if captured != snapshot(shell):
                    raise store.WorkspaceError("A view changed. Save the workspace again.")
                slot.save(data)
                win.notify(f"Saved {_describe(data)} on this PC.")
                return
            if not slot.exists():
                win.notify("No workspace saved for this Windows account.")
                return
            if operation == "Forget":
                if (
                    _confirm(
                        win,
                        "Forget workspace",
                        "Remove the saved workspace from this PC?",
                        "Removes saved paths and positions for both apps. Open tabs, PDFs and edit recovery stay intact.",
                        "Forget",
                    )
                    and current()
                ):
                    slot.forget()
                    win.notify("Forgot the saved workspace.")
                return
            if operation != "Restore":
                return
            data = slot.restore()
            if (
                not _confirm(
                    win,
                    "Restore workspace",
                    f"Restore {_describe(data)}?",
                    "Opens local PDFs in new Reader windows. Your current windows and edits stay open. "
                    "Files are checked as you visit their tabs. Changed, missing or restricted files are skipped.",
                    "Restore",
                )
                or not current()
            ):
                return
            remaining = store.filtered(data, _available)
        if remaining is None:
            raise store.WorkspaceError(
                "No saved file is available unchanged. Open the originals manually."
            )
        skipped = _size(data) - _size(remaining)
        win.notify(f"Restoring {_describe(remaining)}. Skipped {skipped} unavailable or changed.")
        reopen(remaining)
    except store.WorkspaceError as error:
        if current():
            win.notify(str(error))


def reopen(data):
    """Build separate windows. Start one selected worker at a time, then load on visit."""
    pending = []
    for index, group in enumerate(data["windows"]):
        shell = Workspace()
        docs = [shell.current()]
        for _ in group["tabs"][1:]:
            docs.append(shell._add(False))
        shell.tabs.setCurrentWidget(docs[group["tab"]])
        for doc, tab in zip(docs, group["tabs"], strict=True):
            shell._pending[doc] = Path(tab["path"])
            shell._saved_views[doc] = tab
            shell.refresh(doc)
        shell.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, index != data["window"])
        shell.show()
        pending.append((shell, shell.current()))
    selected = pending.pop(data["window"])
    pending.insert(0, selected)

    def advance():
        while pending:
            shell, doc = pending.pop(0)
            if not isValid(shell) or shell not in Workspace._shown or shell.current() is not doc:
                continue
            if doc not in shell._saved_views:
                continue
            shell._load_pending(doc)
            if pending:
                QTimer.singleShot(40, lambda: check(doc))
            return

    def check(doc):
        if isValid(doc) and doc.workspace and doc.busy and not doc.bridge.dead:
            QTimer.singleShot(40, lambda: check(doc))
        else:
            advance()

    advance()


def open_tab(win, view):
    if win.path or win.busy or win.password_path or win.bridge.worker is not None:
        return
    win.open_generation += 1
    generation = win.open_generation

    def opened(state):
        if not isValid(win) or win.open_generation != generation or not win.workspace:
            return
        if state.get("skipped"):
            win.notify(
                "Skipped a changed or unavailable file. Use Open to check for interrupted edits."
            )
            return
        if (
            state.get("original_stamp") != view["stamp"][:4]
            or state.get("count") != view["count"]
            or state.get("reason")
            or state.get("revision") != 0
        ):
            win.notify("Could not confirm this view. Open the original manually.")
            return
        win.path = Path(view["path"])
        win.original_stamp = state.pop("original_stamp")
        win.index = view["index"]
        win.zoom = view["zoom"]
        win.side.show()
        win.revision(state, False, location=view)
        win.mode()

    win.job("restore_view", opened, "Opening saved view", view=view)
