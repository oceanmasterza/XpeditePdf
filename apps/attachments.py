"""Review names as plain text. Never pass a document-supplied path to the OS."""

from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)
from shiboken6 import isValid

from .extract_choice import button, label
from .theme import FocusDialog


class Attachments(FocusDialog):
    def __init__(self, parent, report):
        super().__init__(parent)
        self.setWindowTitle("Attachments")
        self.resize(680, 405)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        title = "Portfolio attachments" if report["portfolio"] else "Document attachments"
        layout.addWidget(label(title, "dialogHeading"))
        note = label(
            "Includes indexed files, document associations and page attachments. The same file can appear in several places. Names and sizes come from the PDF.",
            "subtitle",
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setAccessibleName(title)
        self.tree.setHeaderLabels(["File name", "Entry or location", "Reported bytes"])
        for item in report["items"]:
            size = item["size"]
            row = QTreeWidgetItem(
                [item["name"], item["key"], f"{size:,}" if size is not None else "Unknown"]
            )
            self.tree.addTopLevelItem(row)
        for col in (0, 1):
            self.tree.setColumnWidth(col, 230)
        layout.addWidget(self.tree, 1)
        warning = label(
            "Attachments may be unsafe. XpeditePdf saves a separate .bin file and never opens it. Check the contents before use."
        )
        warning.setWordWrap(True)
        layout.addWidget(warning)
        controls = QHBoxLayout()
        controls.addStretch()
        close = button("Close", "tool")
        close.clicked.connect(self.reject)
        controls.addWidget(close)
        self.go = button("Save attachment\u2026", "primary")
        self.go.setEnabled(False)
        self.go.clicked.connect(self.accept)
        controls.addWidget(self.go)
        layout.addLayout(controls)
        self.tree.itemSelectionChanged.connect(
            lambda: self.go.setEnabled(bool(self.tree.selectedItems()))
        )


def start(window, *, add=False):
    def current():
        if (
            isValid(window)
            and window.isVisible()
            and window.ready
            and not window.busy
            and not window.print_job
            and window.path
            and not window.state.get("reason")
            and window.state.get("can_copy")
            and not window.bridge.dead
            and not window.bridge.stopping
            and (not window.workspace or window.workspace.current() is window)
            and not QApplication.activeModalWidget()
            and not QApplication.activePopupWidget()
        ):
            return window.bridge, window.open_generation, window.path, window.state["revision"]
        return None

    source = current()
    if not source:
        return

    if add:
        if not window.editor or window.state.get("undo"):
            window.notify("Save and reopen an editable copy before adding files.")
            return
        files, _ = QFileDialog.getOpenFileNames(
            window,
            "Attach files to a new PDF copy (32 files, 32 MiB total)",
            str(window.path.parent),
        )
        if not files or current() != source:
            return
        path = window.output_path("pdf", "with attachments")
        if path and current() == source:
            window.job(
                "attachment_add",
                lambda r: window.notify(f"Saved {r['count']} attachment(s) in {r['path']}"),
                "Adding and checking attachments",
                revision=source[-1],
                files=files,
                path=path,
            )
        return

    def reviewed(report):
        if current() != source:
            return
        if not report["items"]:
            window.notify("No indexed, document-associated or page attachments found.")
            return
        dialog = Attachments(window, report)
        try:
            if (
                dialog.exec() != QDialog.DialogCode.Accepted
                or not isValid(dialog)
                or not dialog.go.isEnabled()
            ):
                if current() == source:
                    window.notify("Attachment review closed.")
                return
            index = dialog.tree.indexOfTopLevelItem(dialog.tree.selectedItems()[0])
        finally:
            if isValid(dialog):
                dialog.deleteLater()
        if current() != source or index < 0:
            return
        path = window.output_path("bin", f"attachment {index + 1}")
        if current() != source:
            return
        if not path:
            window.notify("Attachment extraction cancelled.")
            return
        window.job(
            "attachment_save",
            lambda r: window.notify(f"Saved {r['size']:,} bytes to {r['path']}"),
            "Checking attachment",
            revision=source[-1],
            index=index,
            entry=report["items"][index],
            path=path,
        )

    window.job("attachment_list", reviewed, "Reading attachment index", revision=source[-1])
