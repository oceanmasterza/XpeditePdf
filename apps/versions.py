"""Keep, open and remove local edit versions of one PDF."""

from datetime import datetime
from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QVBoxLayout,
)
from shiboken6 import isValid

from .extract_choice import button, label
from .number_pages import _target


class Versions(QDialog):
    def __init__(self, window, data):
        super().__init__(window)
        self.setWindowTitle("Saved versions")
        self.request = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        layout.addWidget(label("Saved versions", "dialogHeading"))
        note = label(
            "Versions stay on this PC under your Windows account until removed. Keep the original and any appended PDFs in place. Save a PDF copy to share your changes.",
            "subtitle",
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        if window.state.get("undo"):
            row = QHBoxLayout()
            self.name = QLineEdit()
            self.name.setAccessibleName("Version name")
            self.name.setPlaceholderText("Name these edits")
            self.name.setMaxLength(80)
            row.addWidget(self.name, 1)
            self.keep = button("Keep version", "primary")
            self.keep.setEnabled(False)
            self.name.textChanged.connect(lambda text: self.keep.setEnabled(bool(text.strip())))
            self.keep.clicked.connect(lambda: self.choose("keep", label=self.name.text().strip()))
            row.addWidget(self.keep)
            layout.addLayout(row)
        self.items = QListWidget()
        self.items.setAccessibleName("Saved versions of this original")
        self.items.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        for entry in data["rows"]:
            date = datetime.fromtimestamp(entry["modified_ns"] / 1e9)
            steps = entry["steps"]
            summary = f"{date:%d %b %Y %H:%M:%S}    /    {steps:,} {'edit' if steps == 1 else 'edits'}    /    {(entry['size'] + 1023) // 1024:,} KiB    /    {entry['id'][:8]}"
            item = QListWidgetItem(entry["label"] + "\n" + summary)
            item.setToolTip("<p>" + escape(entry["label"]) + "<br>" + summary + "</p>")
            self.items.addItem(item)
        layout.addWidget(self.items, 1)
        fresh = not (window.state.get("undo") or window.state.get("redo"))
        hint = "Restoring keeps the saved version and opens its edits here for review."
        if not self.items.count():
            hint = "No versions yet. Make an edit, then return here to keep a version."
        elif not fresh:
            hint = "Compare with the current edits here. To restore, reopen the original in a fresh tab."
        if data["unavailable"]:
            hint += f" XpeditePdf could not list {data['unavailable']} version(s) because the original changed or the records are unreadable."
        status = label(hint, "subtitle")
        status.setWordWrap(True)
        layout.addWidget(status)
        self.align = QCheckBox("Match shifted pages when comparing (up to 10,000 pages per PDF)")
        self.align.setVisible(bool(self.items.count()))
        self.align.setEnabled(window.state["count"] <= 10_000)
        layout.addWidget(self.align)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.remove = button("Remove version\u2026", "tool")
        self.remove.clicked.connect(lambda: self.select_entry(data, "remove"))
        row.addWidget(self.remove)
        row.addStretch()
        close = button("Close", "tool")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        self.compare = button("Compare", "tool")
        self.compare.setToolTip("Compare current pages with this version without restoring it.")
        self.compare.clicked.connect(lambda: self.select_entry(data, "compare"))
        row.addWidget(self.compare)
        self.restore = button("Restore version", "primary")
        self.restore.clicked.connect(lambda: self.select_entry(data, "restore"))
        row.addWidget(self.restore)
        for action in self.findChildren(type(close)):
            action.setAutoDefault(False)

        def update_actions():
            selected = self.selected_row() is not None
            self.compare.setEnabled(selected)
            self.remove.setEnabled(selected)
            self.restore.setEnabled(fresh and selected)

        self.items.itemSelectionChanged.connect(update_actions)
        update_actions()
        rect = window.screen().availableGeometry()
        self.resize(min(610, rect.width() - 36), min(485, rect.height() - 60))

    def selected_row(self):
        # Windows accessibility selection can move independently of keyboard focus.
        selected = self.items.selectedItems()
        if len(selected) == 1:
            return self.items.row(selected[0])
        return None

    def select_entry(self, data, command):
        index = self.selected_row()
        if index is not None and 0 <= index < len(data["rows"]):
            row = data["rows"][index]
            options = dict(align=self.align.isChecked()) if command == "compare" else {}
            self.choose(command, token=row["id"], label=row["label"], **options)

    def choose(self, command, **payload):
        self.request = dict(command=command, **payload)
        self.accept()


def start(window):
    identity = _target(window)
    if identity is None:
        return
    revision = window.state["revision"]

    def show(data):
        if _target(window) != identity:
            return
        dialog = Versions(window, data)
        try:
            if (
                not dialog.exec()
                or not isValid(dialog)
                or _target(window) != identity
                or not dialog.request
            ):
                return
            request = dialog.request
        finally:
            if isValid(dialog):
                dialog.deleteLater()
        command = request["command"]
        if command == "compare":
            from .compare_dialog import saved_version

            saved_version(window, request["token"], request["label"], request["align"])
            return
        if command == "remove":
            box = QMessageBox(window)
            box.setTextFormat(Qt.TextFormat.PlainText)
            box.setWindowTitle("Remove saved version")
            box.setText(
                f"Remove {request['label']} ({request['token'][:8]}) permanently from this PC?"
            )
            box.setInformativeText(
                "The original PDF, exported copies and current edits will stay intact."
            )
            box.setStandardButtons(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel
            )
            box.setDefaultButton(QMessageBox.StandardButton.Cancel)
            if box.exec() != QMessageBox.StandardButton.Yes or _target(window) != identity:
                return

        def finished(result):
            if command == "restore":
                window.revision(result, False)
                window.notify("Version restored. Review the edits and save a copy.")
            else:
                window.notify(
                    "Version kept on this PC." if command == "keep" else "Saved version removed."
                )

        title = {
            "restore": "Restoring version",
            "keep": "Keeping version",
            "remove": "Removing version",
        }[command]
        window.job("versions", finished, title, revision=revision, **request)

    window.job("version_list", show, "Reading saved versions", revision=revision)
