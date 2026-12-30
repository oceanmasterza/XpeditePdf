"""Customise command order and visibility without changing document permissions."""

import os
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .theme import FocusDialog

GROUPS = {
    "tools": {
        "highlight": "Highlight selected text",
        "mark_text_button": "Mark text and add a comment",
        "find_button": "Find text",
        "undo": "Undo",
        "redo": "Redo",
        "translate": "Translate",
    },
    "edit_tools": {
        "rotate": "Rotate clockwise",
        "rotate_back": "Rotate anticlockwise",
        "pages_button": "Pages",
        "replace": "Replace text",
        "edit_image": "Edit image",
        "scan_button": "OCR or review this page",
        "batch_scan": "OCR range",
        "export_button": "Export",
    },
}


def defaults():
    return {group: [[name, True] for name in commands] for group, commands in GROUPS.items()}


def valid(data):
    if not isinstance(data, dict) or data.keys() != GROUPS.keys():
        return False
    for group, commands in GROUPS.items():
        rows = data[group]
        if not isinstance(rows, list) or len(rows) != len(commands):
            return False
        if not all(
            isinstance(row, list)
            and len(row) == 2
            and isinstance(row[0], str)
            and type(row[1]) is bool
            for row in rows
        ):
            return False
        if {key for key, _ in rows} != commands.keys() or not any(on for _, on in rows):
            return False
    return True


def location():
    profile = Path(os.environ.get("LOCALAPPDATA", ""))
    if not profile.is_absolute():
        raise OSError
    return profile / "PDFToRuleThemAll" / "toolbars-v1.json"


def load():
    try:
        with location().open("rb") as stream:
            raw = stream.read(4097)
        if len(raw) <= 4096:
            import json

            data = json.loads(raw)
            if valid(data):
                return data
    except (OSError, ValueError, RecursionError):
        pass
    return defaults()


def save(data):
    import json

    if not valid(data):
        raise ValueError("Invalid toolbar layout")
    path = location()
    path.parent.mkdir(exist_ok=True)
    payload = json.dumps(data, separators=(",", ":")).encode("ascii")
    dest = QSaveFile(str(path))
    if not dest.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError
    if dest.write(payload) != len(payload):
        dest.cancelWriting()
        raise OSError
    if not dest.commit():
        raise OSError


def arrange(win, data):
    if getattr(win, "toolbar_layout", None) == data:
        return
    win.toolbar_layout = data
    previous = win.reading_colours
    for group in GROUPS:
        rows = data[group]
        layout = getattr(win, group).layout()
        for name, _ in rows:
            layout.removeWidget(getattr(win, name))
        for index, (name, visible) in enumerate(rows):
            button = getattr(win, name)
            # Retain the original spacers and the fixed navigation controls.
            if group == "edit_tools" and index < 5:
                layout.insertWidget(index, button)
            else:
                layout.addWidget(button)
            button.setProperty("toolbarHidden", not visible)
            button.setVisible(visible)
            QWidget.setTabOrder(previous, button)
            previous = button
    QWidget.setTabOrder(previous, win.search)


def setup(win):
    win.toolbar_layout = defaults()
    arrange(win, load())
    for group in GROUPS:
        toolbar = getattr(win, group)
        toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        toolbar.customContextMenuRequested.connect(lambda _, key=group: show(win, key))


class Customise(FocusDialog):
    def __init__(self, win, group):
        super().__init__(win)
        self.setWindowTitle("Customise toolbars")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(488, 492)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = QLabel("Customise toolbars")
        title.setObjectName("dialogHeading")
        layout.addWidget(title)
        hint = QLabel(
            "Check the tools to show in all tabs. Use Space to toggle a tool and Alt+Up or Alt+Down to move it. Hidden tools remain in Find command (Ctrl+K)."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.tabs = QTabWidget()
        self.tabs.setAccessibleName("Toolbars")
        layout.addWidget(self.tabs, 1)
        self.lists = {}
        for name, title in (("tools", "Reader and Editor"), ("edit_tools", "Editor only")):
            box = QListWidget()
            box.setAccessibleName(title + " tools")
            box.setStyleSheet(
                "QListWidget::item {padding: 4px 8px;} QListWidget::item:selected {background: #08796f; color: white;}"
            )
            self.tabs.addTab(box, title)
            self.lists[name] = box
        self.tabs.setCurrentWidget(self.lists[group])
        self.status = QLabel()
        self.status.setWordWrap(True)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.up = QPushButton("Move up")
        self.down = QPushButton("Move down")
        self.up.clicked.connect(lambda: self.move_tool(-1))
        self.down.clicked.connect(lambda: self.move_tool(1))
        row.addWidget(self.up)
        row.addWidget(self.down)
        row.addStretch()
        self.reset = QPushButton("Restore defaults")
        self.reset.clicked.connect(lambda: self.populate(defaults()))
        row.addWidget(self.reset)
        layout.addWidget(self.status)
        footer = QHBoxLayout()
        layout.addLayout(footer)
        footer.addStretch()
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reject)
        footer.addWidget(self.cancel)
        self.apply = QPushButton("Save layout")
        self.apply.setObjectName("primary")
        self.apply.clicked.connect(self.accept)
        footer.addWidget(self.apply)
        for b in (self.up, self.down, self.reset, self.cancel, self.apply):
            b.setAutoDefault(False)
        for key, delta in (("Alt+Up", -1), ("Alt+Down", 1)):
            QShortcut(
                QKeySequence(key),
                self,
                activated=lambda step=delta: self.move_tool(step),
                autoRepeat=False,
            )
        self.populate(win.toolbar_layout)
        self.tabs.currentChanged.connect(self.refresh)
        for box in self.lists.values():
            box.itemSelectionChanged.connect(self.refresh)
            box.itemChanged.connect(self.refresh)
        self.tabs.currentWidget().setFocus()

    def populate(self, data):
        for group, box in self.lists.items():
            box.clear()
            for name, on in data[group]:
                item = QListWidgetItem(GROUPS[group][name])
                item.setData(Qt.ItemDataRole.UserRole, name)
                item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
                box.addItem(item)
            box.setCurrentRow(0)
        self.refresh()

    def settings(self):
        return {
            name: [
                [
                    box.item(i).data(Qt.ItemDataRole.UserRole),
                    box.item(i).checkState() == Qt.CheckState.Checked,
                ]
                for i in range(box.count())
            ]
            for name, box in self.lists.items()
        }

    def selected(self):
        box = self.tabs.currentWidget()
        items = box.selectedItems()
        return box.row(items[0]) if len(items) == 1 else -1

    def move_tool(self, step):
        box = self.tabs.currentWidget()
        row = self.selected()
        if row >= 0 and 0 <= row + step < box.count():
            item = box.takeItem(row)
            box.insertItem(row + step, item)
            box.setCurrentRow(row + step)
            box.setFocus()
            self.refresh()

    def refresh(self):
        box = self.tabs.currentWidget()
        row = self.selected()
        self.up.setEnabled(row > 0)
        self.down.setEnabled(0 <= row < box.count() - 1)
        allowed = valid(self.settings())
        self.apply.setEnabled(allowed)
        self.status.setText(
            "Navigation and zoom stay in place."
            if allowed
            else "Keep at least one tool checked on each toolbar."
        )

    def accept(self):
        from .window import Window

        data = self.settings()
        if not valid(data):
            return
        try:
            save(data)
        except OSError:
            self.status.setText("Could not save the layout. Check local storage and try again.")
            return
        for widget in QApplication.allWidgets():
            if isinstance(widget, Window):
                arrange(widget, data)
        super().accept()


def show(win, group="tools"):
    dialog = Customise(win, group)
    dialog.open()
    return dialog
