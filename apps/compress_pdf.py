"""Export a smaller PDF without changing the current document or its undo history."""

from PySide6.QtWidgets import QMessageBox
from shiboken6 import isValid

from .extract_choice import revision


def _size(amount):
    if amount >= 1 << 20:
        return f"{amount / (1 << 20):,.2f} MiB"
    if amount >= 1024:
        return f"{amount / 1024:,.1f} KiB"
    return f"{amount:,} bytes"


def _summary(report):
    before, after = report["original"], report["written"]
    if not after:
        return "No smaller file. The original is unchanged."
    difference = before - after
    percent = difference * 100 / before
    if percent >= 99.95:
        savings = "over 99.9%"
    elif percent < 0.1:
        savings = "1 byte" if difference == 1 else f"{difference:,} bytes"
    else:
        savings = f"{percent:.1f}%"
    return f"Compressed copy saved   ·   {_size(before)} → {_size(after)}   ·   Saved {savings}"


def _available(window):
    return (
        isValid(window)
        and window.editor
        and window.ready
        and window.path
        and not window.busy
        and not window.print_job
        and not window.bridge.dead
        and not window.bridge.stopping
        and not window.state.get("reason")
        and window.state.get("can_copy")
        and window.navigation.active()
    )


def start(window):
    if not _available(window):
        return
    if window.state.get("undo"):
        QMessageBox.information(
            window,
            "Compress PDF",
            "To compress the edited document, first save a copy and open that copy.",
        )
        return
    expected = revision(window)
    window.notify("New PDF with current contents only. Previous revisions are excluded.")
    path = window.output_path("pdf", "compressed")
    if not isValid(window):
        return
    if not path:
        if revision(window) == expected:
            window.notify("Compression cancelled. No copy was saved.")
        return
    if not _available(window) or revision(window) != expected:
        window.notify("Document changed. Choose Compress PDF again.")
        return
    window.job(
        "compact",
        lambda data: window.notify(_summary(data)),
        "Compressing PDF",
        path=path,
        revision=expected[2],
    )
