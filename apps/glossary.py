"""Edit a local, direction-specific glossary without mutating the PDF or live list."""

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from core.translation.glossary import read_file, validate, write_file

from .table_selection import RowTable, selected_index
from .text_choice import label

LANGUAGES = {"en": "English", "es": "Spanish"}


def document(win):
    if (
        not win.path
        or not win.ready
        or win.busy
        or win.bridge.dead
        or not win.state.get("can_copy")
        or not win.navigation.active()
    ):
        return None
    return win.bridge, win.path, win.model.epoch, win.state["revision"]


def count(items):
    return f"{len(items):,} {'entry' if len(items) == 1 else 'entries'}"


class Terms(QAbstractTableModel):
    def __init__(self, parent, languages, entries):
        super().__init__(parent)
        self.languages = languages
        self.entries = entries

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.entries)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 2

    def headerData(self, section, orientation, role):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.languages[section]
        return super().headerData(section, orientation, role)

    def data(self, index, role):
        if index.isValid() and role in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.AccessibleTextRole,
        ):
            return self.entries[index.row()][("source", "target")[index.column()]]


class GlossaryDialog(QDialog):
    def __init__(self, window, pair, identity):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Glossary for this document")
        self.identity = identity
        self.pair = pair
        self.initial = validate(window.glossaries.get(pair, []))
        self.changed = False
        self.closed = self.expired = False
        self.prompt = None
        self.languages = tuple(LANGUAGES[code] for code in pair.split("-"))
        self.direction = " → ".join(self.languages)
        self.model = Terms(self, self.languages, self.initial.copy())

        self.setMinimumSize(464, 362)
        screen = window.screen().availableGeometry()
        self.resize(min(660, screen.width() - 28), min(466, screen.height() - 60))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(7)
        top = QHBoxLayout()
        top.addWidget(label(self.direction, "dialogHeading"))
        top.addSpacing(6)
        self.count = label("", "subtitle")
        top.addWidget(self.count)
        top.addStretch()
        self.new = QPushButton("New term")
        self.new.setToolTip("Start a new entry (Ctrl+N)")
        self.new.clicked.connect(self.new_entry)
        top.addWidget(self.new)
        self.delete = QPushButton("Delete…")
        self.delete.clicked.connect(self.ask_delete)
        top.addWidget(self.delete)
        layout.addLayout(top)
        layout.addWidget(
            label(
                "Match whole words and phrases exactly, including case. Review each use in context. "
                "Keep numbers and units unchanged. Save JSON to keep entries after closing this tab.",
                "subtitle",
            )
        )

        self.table = RowTable()
        self.table.setAccessibleName("Glossary entries")
        self.table.setAccessibleDescription("Use arrow keys to select a term. Tab to edit it.")
        self.table.setModel(self.model)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setTabKeyNavigation(False)
        self.table.setWordWrap(False)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(self.fontMetrics().height() + 13)
        self.table.setMinimumHeight(80)
        self.table.setStyleSheet("QTableView:focus { border:1px solid #18ac9d; }")
        self.empty = label("Add your first term below.", "subtitle")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        QVBoxLayout(self.table.viewport()).addWidget(self.empty)
        layout.addWidget(self.table, 1)
        self.source, self.target = QLineEdit(), QLineEdit()
        fields = QHBoxLayout()
        for field, title in zip(
            (self.source, self.target),
            (self.languages[0] + " term or phrase", self.languages[1] + " translation"),
            strict=True,
        ):
            # Avoid Qt's implicit 32,767 UTF-16 unit truncation. The backend
            # validates the size of the entire encoded file on Add or Update.
            field.setMaxLength(2**31 - 1)
            field.setAccessibleName(title)
            field.setPlaceholderText(title)
            fields.addWidget(field)
        layout.addLayout(fields)
        edit = QHBoxLayout()
        self.keep = QCheckBox("Keep original")
        self.keep.setStyleSheet(
            "QCheckBox {border:1px solid transparent; padding:3px; spacing:7px;}"
            "QCheckBox:focus {border:1px solid #18ac9d; border-radius:4px;}"
            "QCheckBox::indicator:unchecked {border:1px solid #8195a8; border-radius:2px;}"
        )
        self.keep.setToolTip("Use the original spelling in both languages, for example a name.")
        self.keep.setAccessibleDescription(self.keep.toolTip())
        edit.addWidget(self.keep)
        edit.addStretch()
        self.revert = QPushButton("Revert")
        self.revert.clicked.connect(self.load_entry)
        edit.addWidget(self.revert)
        self.commit = QPushButton()
        self.commit.setObjectName("languageChoice")
        self.commit.clicked.connect(self.commit_entry)
        edit.addWidget(self.commit)
        layout.addLayout(edit)
        self.status = label("", "subtitle")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.status)

        foot = QHBoxLayout()
        self.load = QPushButton("Load JSON…")
        self.load.clicked.connect(self.import_file)
        self.save = QPushButton("Save JSON…")
        self.save.setToolTip("Save the list to a new local file. Existing files are protected.")
        self.save.clicked.connect(self.export_file)
        foot.addWidget(self.load)
        foot.addWidget(self.save)
        foot.addStretch()
        self.apply = QPushButton("Apply")
        self.apply.setObjectName("primary")
        self.apply.setToolTip("Use the list for this direction in the current tab (Ctrl+Enter)")
        self.apply.clicked.connect(self.accept)
        foot.addWidget(self.apply)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reject)
        foot.addWidget(self.cancel)
        layout.addLayout(foot)

        self.table.selectionModel().selectionChanged.connect(self.select)
        self.source.textChanged.connect(self.source_changed)
        self.target.textChanged.connect(self.refresh)
        self.keep.toggled.connect(self.keep_changed)
        self.source.returnPressed.connect(self.next_field)
        self.target.returnPressed.connect(self.commit_entry)
        self.setTabOrder(self.table, self.source)
        self.setTabOrder(self.source, self.target)
        self.setTabOrder(self.target, self.keep)
        self.setTabOrder(self.keep, self.commit)
        self.setTabOrder(self.commit, self.revert)
        self.setTabOrder(self.revert, self.apply)
        self.setTabOrder(self.apply, self.cancel)
        QShortcut(QKeySequence("Ctrl+N"), self, activated=self.new_entry)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.accept)
        remove = QShortcut(QKeySequence("Delete"), self.table, activated=self.ask_delete)
        remove.setContext(Qt.ShortcutContext.WidgetShortcut)
        window.bridge.fatal.connect(self.expire)
        self.row = -1
        self.load_entry()
        self.source.setFocus()

    def select(self):
        if self.dirty or self.prompt:
            with QSignalBlocker(self.table.selectionModel()):
                self.table.setCurrentIndex(self.model.index(self.row, 0))
            return
        self.row = selected_index(self.table).row()
        self.load_entry()

    def new_entry(self):
        if self.new.isEnabled() and not self.prompt:
            self.row = -1
            self.load_entry()
        self.source.setFocus()

    def load_entry(self):
        item = self.model.entries[self.row] if self.row >= 0 else dict(source="", target="")
        self.original = item
        self.count.setText(count(self.model.entries))
        self.empty.setVisible(not self.model.entries)
        with QSignalBlocker(self.table.selectionModel()):
            self.table.setCurrentIndex(self.model.index(self.row, 0))
        with QSignalBlocker(self.keep), QSignalBlocker(self.source), QSignalBlocker(self.target):
            self.source.setText(item["source"])
            self.target.setText(item["target"])
            self.previous = item["target"]
            self.keep.setChecked(self.row >= 0 and item["target"] == item["source"])
            self.target.setReadOnly(self.keep.isChecked())
        self.commit.setText("Update" if self.row >= 0 else "Add")
        self.refresh()

    def keep_changed(self, keep):
        if keep:
            self.previous = self.target.text()
        self.target.setReadOnly(keep)
        self.target.setText(self.source.text() if keep else self.previous)
        self.refresh()

    def source_changed(self):
        if self.keep.isChecked():
            self.target.setText(self.source.text())
        self.refresh()

    def next_field(self):
        if self.keep.isChecked():
            self.commit_entry()
        else:
            self.target.setFocus()
            self.target.selectAll()

    def message(self, text, error=False):
        self.status.setText(text)
        colour = "#ffb0a5" if self.parentWidget().dark else "#a4231c"
        self.status.setStyleSheet("color:" + colour if error else "")
        for field in (self.source, self.target):
            field.setAccessibleDescription(text)

    def refresh(self):
        self.entry = dict(source=self.source.text(), target=self.target.text())
        hidden = self.keep.isChecked() and self.previous != self.original["target"]
        self.dirty = self.entry != self.original or hidden
        free = not self.dirty and not self.expired
        self.table.setEnabled(free and bool(self.model.entries))
        self.new.setEnabled(free and self.row >= 0)
        self.delete.setEnabled(free and self.row >= 0)
        self.keep.setEnabled(not self.expired)
        self.revert.setEnabled(self.dirty and not self.expired)
        self.commit.setEnabled(self.dirty and not self.expired and all(self.entry.values()))
        self.load.setEnabled(free)
        self.save.setEnabled(free and bool(self.model.entries))
        self.apply.setEnabled(free and self.changed)
        if self.expired:
            self.message("The document changed. Copy any draft before closing.", True)
        elif self.dirty:
            self.message(self.commit.text() + " or revert this entry before continuing.")
        elif self.changed:
            self.message("Choose Apply to use the revised list in this tab.")
        else:
            self.message(
                "Choose New term to add another entry."
                if self.row >= 0
                else "Select a row to edit it, or enter a new term."
                if self.model.entries
                else "Use Keep original for names and labels."
            )

    def replace(self, entries, row=-1):
        with QSignalBlocker(self.table.selectionModel()):
            self.model.beginResetModel()
            self.model.entries = entries
            self.model.endResetModel()
        self.changed = entries != self.initial
        self.row = row
        self.load_entry()

    def commit_entry(self):
        if not self.commit.isEnabled() or self.prompt or not self.current():
            return
        entries = self.model.entries.copy()
        if self.row < 0:
            entries.append(self.entry)
        else:
            entries[self.row] = self.entry
        try:
            clean = validate(entries)
        except ValueError as error:
            self.message(str(error), True)
            return
        self.replace(clean, self.row)
        if self.row < 0:
            self.table.scrollToBottom()
            self.source.setFocus()
        else:
            self.table.setFocus()

    def ask_delete(self):
        if (
            not self.delete.isEnabled()
            or not self.current()
            or selected_index(self.table).row() != self.row
        ):
            return
        row = self.row
        self.confirm(
            "Delete",
            f"Delete entry {row + 1:,} from this list?",
            lambda: self.replace(self.model.entries[:row] + self.model.entries[row + 1 :]),
        )

    def import_file(self):
        if not self.load.isEnabled() or not self.current():
            return
        path = QFileDialog.getOpenFileName(self, "Load glossary", "", "Glossary (*.json)")[0]
        if not path or not self.current():
            return
        try:
            entries = read_file(path, self.pair)
        except OSError:
            self.message("Could not read the file. Check its location and permissions.", True)
            return
        except ValueError as error:
            self.message(str(error), True)
            return
        self.confirm(
            "Replace list",
            f"Replace this list with {count(entries)} from the file? "
            "Choose Apply afterwards to use it in this tab.",
            lambda: self.replace(entries),
        )

    def export_file(self):
        if not self.save.isEnabled() or not self.current():
            return
        path = QFileDialog.getSaveFileName(
            self,
            "Save glossary to a new file",
            f"Glossary-{self.pair}.json",
            "Glossary (*.json)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )[0]
        if path and self.current():
            try:
                write_file(path, self.pair, self.model.entries)
            except FileExistsError:
                self.message("Choose another name. Existing files are never replaced.", True)
            except OSError:
                self.message("Could not save the glossary. Check the folder and free space.", True)
            except ValueError as error:
                self.message(str(error), True)
            else:
                self.message(
                    "Saved the list to JSON." + (" Choose Apply to use it." if self.changed else "")
                )

    def current(self):
        if self.closed or self.expired or self.prompt:
            return False
        win = self.parentWidget()
        if document(win) != self.identity or win.glossaries.get(self.pair, []) != self.initial:
            self.expire()
            return False
        return True

    def expire(self):
        if self.closed:
            return
        self.expired = True
        if self.prompt:
            self.prompt.reject()
        self.source.setReadOnly(True)
        self.target.setReadOnly(True)
        self.refresh()

    def accept(self):
        if self.apply.isEnabled() and self.current():
            win = self.parentWidget()
            entries = [item.copy() for item in self.model.entries]
            win.glossaries[self.pair] = entries
            win.notify(f"Applied {count(entries)} to the {self.direction} glossary in this tab.")
            super().accept()

    def reject(self):
        if self.dirty or self.changed:
            self.confirm(
                "Discard changes",
                "Discard the unapplied glossary changes and close?",
                super().reject,
            )
        else:
            super().reject()

    def confirm(self, action, text, approved):
        if self.closed or self.prompt:
            return
        box = self.prompt = QMessageBox(self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setWindowTitle(action)
        box.setText(text)
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        confirm = box.addButton(action, QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)

        def finish():
            self.prompt = None
            box.deleteLater()
            if box.clickedButton() == confirm and (action == "Discard changes" or self.current()):
                approved()

        box.finished.connect(finish)
        box.open()

    def done(self, result):
        self.closed = True
        super().done(result)


def start(window, pair):
    identity = document(window)
    if identity is None or pair not in ("en-es", "es-en"):
        return None
    dialog = GlossaryDialog(window, pair, identity)
    dialog.open()
    return dialog
