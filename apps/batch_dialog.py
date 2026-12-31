"""Edit ordered batch rules and follow local jobs without blocking the Qt event loop."""

from collections import Counter
from pathlib import Path
from threading import Event, Lock, Thread

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core import batch_flow
from core.workspace_store import _absolute

from .search_pages import label
from .table_selection import selected_index

_STEPS = {
    "ocr": "OCR",
    "compress": "Compress PDF",
    "text": "Export text",
    "translate": "Translate",
    "json": "Page text as JSON",
    "words": "Word positions as JSON",
    "xml": "Word positions as XML",
}
_STATUS = {
    "running": "Running",
    "paused": "Paused",
    "completed": "Completed",
    "verified": "Verified",
    "review": "Needs review",
    "failed": "Failed",
    "existing": "Already exists",
    "unchanged": "Unchanged",
    "skipped": "Skipped",
    "cancelled": "Cancelled",
    "pending": "Pending",
}
_FINISHED = _STATUS.keys() - {"running", "paused"}


def _button(layout, title, callback):
    control = QPushButton(title)
    control.setAutoDefault(False)
    control.clicked.connect(callback)
    layout.addWidget(control)
    return control


def _hint(layout, text):
    note = label(text)
    note.setWordWrap(True)
    layout.addWidget(note)
    return note


def _description(row):
    parts = [_STATUS[row["status"]]]
    if step := row.get("step"):
        parts.append(_STEPS.get(step, step))
    if row.get("code") not in (None, "ok", "not_started", row["status"]):
        parts.append(row["code"].replace("_", " "))
    return " · ".join(parts)


class Files(QAbstractTableModel):
    columns = ("Source PDF", "Status", "Output")

    def __init__(self, parent):
        super().__init__(parent)
        self.paths = []
        self.rows = []

    def reset_files(self, paths):
        self.beginResetModel()
        self.paths = paths
        self.rows = [dict(status="pending")] * len(paths)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.paths)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole:
            return (
                self.columns[section] if orientation == Qt.Orientation.Horizontal else section + 1
            )

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role not in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.AccessibleTextRole,
        ):
            return None
        n = index.row()
        row = self.rows[n]
        return (str(self.paths[n]), _description(row), row.get("output") or "")[index.column()]


class Rule(QWidget):
    def __init__(self, data, changed):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 0, 0, 0)
        layout.setSpacing(4)
        form = QFormLayout()
        layout.addLayout(form)
        self.prefix = QLineEdit(data["prefix"])
        self.prefix.setPlaceholderText("Any filename")
        self.minimum = QLineEdit(str(data["min_bytes"]))
        self.maximum = QLineEdit(str(data["max_bytes"]))
        for title, field in (
            ("Filename prefix", self.prefix),
            ("Minimum bytes", self.minimum),
            ("Maximum bytes", self.maximum),
        ):
            form.addRow(title, field)
            field.setAccessibleName(title)
            field.textChanged.connect(changed)
        _hint(layout, "A maximum of 0 means no upper limit.")
        layout.addWidget(label("Run these steps", "title"))
        self.steps = {}
        grid = QGridLayout()
        grid.setVerticalSpacing(3)
        layout.addLayout(grid)
        for n, (key, title) in enumerate(_STEPS.items()):
            box = QCheckBox(title)
            box.setChecked(key in data["steps"])
            box.toggled.connect(changed)
            grid.addWidget(box, n // 2, n % 2)
            self.steps[key] = box
        self.order = QComboBox()
        self.order.setAccessibleName("Export order")
        self.order.addItems(["Text then translation", "Translation then text"])
        exports = [s for s in data["steps"] if s in ("text", "translate")]
        self.order.setCurrentIndex(int(exports == ["translate", "text"]))
        self.order.currentIndexChanged.connect(changed)
        layout.addWidget(self.order)
        layout.addStretch()

    def selected(self):
        steps = [key for key, box in self.steps.items() if box.isChecked()]
        both = "text" in steps and "translate" in steps
        self.order.setEnabled(both)
        if both and self.order.currentIndex():
            start = steps.index("text")
            steps[start : start + 2] = ["translate", "text"]
        return steps

    def value(self):
        sizes = [self.minimum.text().strip(), self.maximum.text().strip()]
        if any(not s.isascii() or not s.isdecimal() or len(s) > 19 for s in sizes):
            raise ValueError("Enter whole numbers of bytes.")
        low, high = map(int, sizes)
        if max(low, high) >= 2**63:
            raise ValueError("Sizes cannot exceed 9,223,372,036,854,775,807 bytes.")
        if high and low > high:
            raise ValueError("The maximum must be at least the minimum or 0 for unlimited.")
        if not self.selected():
            raise ValueError("Choose at least one step.")
        return dict(
            prefix=self.prefix.text(),
            min_bytes=low,
            max_bytes=high,
            steps=self.selected(),
        )


class Job(Thread):
    """No Qt references. Coalesce frequent updates for each document until the next paint."""

    def __init__(self, paths, folder, workflow):
        super().__init__(name="Batch workflow", daemon=False)
        self.args = paths, folder, workflow
        self.cancel = Event()
        self.pause = Event()
        self.lock = Lock()
        self.updates = {}
        self.result = None

    def progress(self, event):
        with self.lock:
            self.updates[event["index"]] = event.copy()

    def run(self):
        try:
            self.result = batch_flow.run_flow(
                *self.args, cancel=self.cancel, pause=self.pause, progress=self.progress
            )
        except Exception:
            # No paths, PDF contents or native diagnostics in error notifications.
            self.result = None

    def stop(self):
        self.cancel.set()
        self.pause.clear()

    def shutdown(self):
        self.stop()
        if self.ident is not None:
            self.join()


class BatchDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Batch workflows")
        self.setModal(True)
        self.job = None
        self.closing = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        QApplication.instance().aboutToQuit.connect(self.shutdown)
        layout = QVBoxLayout(self)
        layout.addWidget(label("Batch workflows", "dialogHeading"))
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.documents = QWidget()
        self.rules = QWidget()
        self.tabs.addTab(self.documents, "Documents")
        self.tabs.addTab(self.rules, "Rules")
        self.build_documents()
        self.build_rules()
        self.message = _hint(
            layout, "Add PDFs and choose an output folder. Review the rules before running."
        )
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.count = label("")
        actions.addWidget(self.count)
        actions.addStretch()
        self.run_button = _button(actions, "Run batch", self.start)
        self.run_button.setObjectName("primary")
        self.pause_button = _button(actions, "Pause", self.toggle_pause)
        self.stop_button = _button(actions, "Stop", self.stop)
        self.close_button = _button(actions, "Close", self.reject)
        self.insert_rule(0)
        self.controls()
        screen = self.screen().availableGeometry()
        self.resize(min(900, screen.width() - 32), min(640, screen.height() - 52))

    def build_documents(self):
        layout = QVBoxLayout(self.documents)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.add_files = _button(buttons, "Add PDFs…", self.choose_files)
        self.remove_files = _button(buttons, "Remove selected", self.remove_selected)
        buttons.addStretch()
        self.summary = label("")
        buttons.addWidget(self.summary)
        _hint(
            layout,
            "Uses saved PDFs on disk. Choose a private output folder. Intermediate PDFs and receipts are kept. Review the Rules tab before starting.",
        )
        self.files = Files(self)
        self.table = QTableView()
        self.table.setModel(self.files)
        self.table.setAccessibleName("Batch PDFs, status and output")
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setTabKeyNavigation(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.selectionModel().selectionChanged.connect(self.controls)
        self.table.selectionModel().currentRowChanged.connect(self.details)
        shortcut = QShortcut(
            QKeySequence.StandardKey.Delete, self.table, activated=self.remove_selected
        )
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        layout.addWidget(self.table, 1)
        self.detail = QPlainTextEdit()
        self.detail.setTabChangesFocus(True)
        self.detail.setFixedHeight(84)
        self.detail.setReadOnly(True)
        self.detail.setAccessibleName("Selected file details")
        layout.addWidget(self.detail)
        folder = QHBoxLayout()
        layout.addLayout(folder)
        folder.addWidget(label("Output folder"))
        self.folder = QLineEdit()
        self.folder.setAccessibleName("Output folder")
        self.folder.textChanged.connect(self.controls)
        folder.addWidget(self.folder, 1)
        self.browse = _button(folder, "Browse…", self.choose_folder)

    def build_rules(self):
        layout = QVBoxLayout(self.rules)
        commands = QHBoxLayout()
        layout.addLayout(commands)
        self.load = _button(commands, "Load rules…", self.load_rules)
        self.save = _button(commands, "Save rules…", self.save_rules)
        commands.addStretch()
        _hint(
            layout,
            "First matching rule wins. Unmatched PDFs are skipped. OCR and compression feed the later exports.",
        )
        body = QHBoxLayout()
        layout.addLayout(body, 1)
        left = QVBoxLayout()
        body.addLayout(left, 1)
        self.order = QListWidget()
        self.order.setAccessibleName("Rule priority")
        self.order.setWordWrap(True)
        self.stack = QStackedWidget()
        self.order.itemSelectionChanged.connect(self.rule_controls)
        left.addWidget(self.order)
        edit = QHBoxLayout()
        left.addLayout(edit)
        self.add_rule = _button(edit, "Add", self.new_rule)
        self.remove_rule = _button(edit, "Remove", self.delete_rule)
        self.up = _button(edit, "Up", lambda: self.move_rule(-1))
        self.down = _button(edit, "Down", lambda: self.move_rule(1))
        for button in (self.add_rule, self.remove_rule, self.up, self.down):
            button.setAccessibleName(f"{button.text()} rule")
        body.addWidget(self.stack, 1)
        options = QHBoxLayout()
        layout.addLayout(options)
        options.addWidget(label("OCR languages"))
        self.language = QComboBox()
        self.language.setAccessibleName("OCR languages")
        self.language.setEditable(True)
        self.language.addItems(["eng", "spa", "fra", "deu", "eng+spa"])
        options.addWidget(self.language)
        options.addStretch()
        options.addWidget(label("Translate"))
        self.pair = QComboBox()
        self.pair.setAccessibleName("Translation direction")
        self.pair.addItem("English to Spanish", "en-es")
        self.pair.addItem("Spanish to English", "es-en")
        options.addWidget(self.pair)
        _hint(
            layout,
            "Combine OCR languages with + using eng, spa, fra or deu. Translation needs the offline pack.",
        )

    def rule_controls(self):
        count, i = self.stack.count(), selected_index(self.order).row()
        self.stack.setEnabled(0 <= i < count)
        if 0 <= i < count:
            self.stack.setCurrentIndex(i)
        self.add_rule.setEnabled(0 <= i < count < 16)
        self.remove_rule.setEnabled(count > 1 and 0 <= i < count)
        self.up.setEnabled(i > 0)
        self.down.setEnabled(0 <= i < count - 1)

    def refresh_rules(self):
        for i in range(self.stack.count()):
            rule = self.stack.widget(i)
            name = rule.prefix.text() or "Any name"
            low, high = rule.minimum.text(), rule.maximum.text()
            if low != "0" or high != "0":
                name += f"  ·  {low}–{high if high != '0' else '∞'} bytes"
            steps = " → ".join(_STEPS[s] for s in rule.selected()) or "Choose a step"
            self.order.item(i).setText(f"{i + 1}. {name}  ·  {steps}")
        self.summary.setText(
            steps if self.stack.count() == 1 else f"{self.stack.count()} ordered rules"
        )
        self.rule_controls()

    def insert_rule(self, i, data=None):
        data = data or dict(prefix="", min_bytes=0, max_bytes=0, steps=["text"])
        self.stack.insertWidget(i, Rule(data, self.refresh_rules))
        self.order.insertItem(i, "")
        self.order.setCurrentRow(i)
        self.stack.setCurrentIndex(i)
        self.refresh_rules()

    def new_rule(self):
        # Insert before the current rule so the default catch-all stays last.
        i = selected_index(self.order).row()
        if not 0 <= i < self.stack.count() < 16:
            return
        self.insert_rule(i)
        self.stack.currentWidget().prefix.setFocus()

    def delete_rule(self):
        i = selected_index(self.order).row()
        if i < 0 or self.stack.count() <= 1:
            return
        rule = self.stack.widget(i)
        self.stack.removeWidget(rule)
        rule.deleteLater()
        self.order.takeItem(i)
        self.order.setCurrentRow(min(i, self.stack.count() - 1))
        self.refresh_rules()

    def move_rule(self, delta):
        i = selected_index(self.order).row()
        if i < 0 or not 0 <= i + delta < self.stack.count():
            return
        rule = self.stack.widget(i)
        self.stack.removeWidget(rule)
        self.stack.insertWidget(i + delta, rule)
        self.order.setCurrentRow(i + delta)
        self.refresh_rules()

    def workflow(self):
        rules = []
        for i in range(self.stack.count()):
            try:
                rule = self.stack.widget(i).value()
                if i + 1 < self.stack.count() and not (
                    rule["prefix"] or rule["min_bytes"] or rule["max_bytes"]
                ):
                    raise ValueError("Move the rule that matches every PDF to the end.")
            except ValueError as error:
                self.order.setCurrentRow(i)
                raise ValueError(f"Rule {i + 1}. {error}") from None
            rules.append(rule)
        return batch_flow.validate_flow(
            dict(
                version=1,
                rules=rules,
                language=self.language.currentText().strip(),
                pair=self.pair.currentData(),
            )
        )

    def load_rules(self):
        filename = QFileDialog.getOpenFileName(self, "Load batch rules", "", "Rules (*.json)")[0]
        if not filename:
            return
        try:
            flow = batch_flow.load_flow(Path(filename))
        except (OSError, ValueError):
            self.message.setText("Cannot load these rules. Check the file and workflow format.")
            return
        # Loading replaces every rule, even when no individual row is selected.
        self.order.clear()
        while self.stack.count():
            rule = self.stack.widget(0)
            self.stack.removeWidget(rule)
            rule.deleteLater()
        for i, data in enumerate(flow["rules"]):
            self.insert_rule(i, data)
        self.order.setCurrentRow(0)
        self.language.setCurrentText(flow["language"])
        self.pair.setCurrentIndex(self.pair.findData(flow["pair"]))
        self.message.setText("Rules loaded. Review the steps before running.")

    def save_rules(self):
        try:
            flow = self.workflow()
        except ValueError as error:
            self.message.setText(str(error))
            return
        filename = QFileDialog.getSaveFileName(
            self,
            "Save batch rules",
            "",
            "Rules (*.json)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )[0]
        if not filename:
            return
        try:
            path = Path(filename)
            batch_flow.save_flow(path if path.suffix else path.with_suffix(".json"), flow)
        except FileExistsError:
            self.message.setText("That name is already in use. Choose a new filename.")
        except (OSError, ValueError):
            self.message.setText("Could not save rules. Choose a new local JSON file.")
        else:
            self.message.setText("Rules saved.")

    def choose_files(self):
        names = QFileDialog.getOpenFileNames(self, "Add PDFs", "", "PDF documents (*.pdf)")[0]
        if names:
            paths = list(dict.fromkeys([*self.files.paths, *map(Path, names)]))
            if len(paths) > 100_000:
                self.message.setText("Choose up to 100,000 PDFs per batch.")
                return
            self.files.reset_files(paths)
            self.table.selectRow(0)
            self.controls()

    def remove_selected(self):
        if self.job:
            return
        selected = {index.row() for index in self.table.selectionModel().selectedRows()}
        self.files.reset_files([p for n, p in enumerate(self.files.paths) if n not in selected])
        self.details()
        self.controls()

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose output folder")
        if folder:
            self.folder.setText(folder)

    def controls(self):
        idle = self.job is None
        count = len(self.files.paths)
        self.count.setText(f"{count:,} PDF" if count == 1 else f"{count:,} PDFs")
        self.run_button.setEnabled(idle and bool(count and self.folder.text().strip()))
        self.pause_button.setEnabled(not idle and not self.job.cancel.is_set())
        self.stop_button.setEnabled(self.pause_button.isEnabled())
        self.remove_files.setEnabled(idle and self.table.selectionModel().hasSelection())
        for widget in (self.rules, self.add_files, self.folder, self.browse):
            widget.setEnabled(idle)

    def details(self):
        n = self.table.currentIndex().row()
        if n < 0:
            self.detail.clear()
            return
        row = self.files.rows[n]
        lines = [str(self.files.paths[n]), _description(row)]
        if row.get("rule"):
            lines[1] += f"   ·   Rule {row['rule']}"
        for step in row.get("steps") or [row]:
            if step.get("output"):
                lines.append(f"{_description(step)}   ·   {step['output']}")
            elif step.get("status") == "unchanged":
                lines.append("Compression produced no smaller copy.")
            for key, title in (("mixed", "Check text on pages"), ("unclassified", "Inspect pages")):
                if pages := step.get(key):
                    lines.append(title + " " + ", ".join(map(str, pages)))
        text = "\n".join(lines)
        if text != self.detail.toPlainText():
            self.detail.setPlainText(text)

    def start(self):
        if self.job or not self.files.paths or not self.folder.text().strip():
            return
        folder = Path(self.folder.text())
        if not folder.is_absolute() or not _absolute(str(folder / "result")):
            self.message.setText("Choose an absolute local output folder on a fixed drive.")
            return
        try:
            flow = self.workflow()
        except ValueError as error:
            self.tabs.setCurrentWidget(self.rules)
            self.message.setText(str(error))
            return
        self.tabs.setCurrentWidget(self.documents)
        paths = self.files.paths.copy()
        self.files.reset_files(self.files.paths)
        self.table.selectRow(0)
        self.job = Job(paths, folder, flow)
        self.destroyed.connect(self.job.shutdown)
        self.pause_button.setText("Pause")
        self.message.setText("Starting batch…")
        self.controls()
        try:
            self.job.start()
        except RuntimeError:
            self.destroyed.disconnect(self.job.shutdown)
            self.job = None
            self.message.setText("Could not start the batch worker.")
            self.controls()
            return
        self.timer.start(60)

    def toggle_pause(self):
        if self.job.pause.is_set():
            self.job.pause.clear()
            self.pause_button.setText("Pause")
            self.message.setText("Resuming…")
        else:
            self.job.pause.set()
            self.pause_button.setText("Resume")
            self.message.setText("Pause requested. Waiting for the current step to finish.")

    def stop(self):
        self.job.stop()
        self.message.setText("Stopping… Previously written files are kept.")
        self.controls()

    def poll(self):
        job = self.job
        count = len(self.files.paths)
        finished = not job.is_alive()
        with job.lock:
            updates, job.updates = job.updates, {}
        for i, row in updates.items():
            if type(i) is int and 1 <= i <= count and row.get("status") in _STATUS:
                self.files.rows[i - 1] = row
                if not job.cancel.is_set() and (
                    not job.pause.is_set() or row["status"] == "paused"
                ):
                    self.message.setText(f"PDF {i:,} of {count:,}   ·   {_description(row)}")
        if finished:
            self.timer.stop()
            self.destroyed.disconnect(job.shutdown)
            self.job = None
            if (
                isinstance(job.result, list)
                and len(job.result) == count
                and all(
                    isinstance(row, dict)
                    and row.get("index") == i
                    and row.get("status") in _FINISHED
                    for i, row in enumerate(job.result, 1)
                )
            ):
                self.files.rows = job.result
                totals = Counter(row["status"] for row in job.result)
                self.message.setText(
                    "   ·   ".join(f"{_STATUS[s]} {n:,}" for s, n in totals.items())
                )
            else:
                for i, row in enumerate(self.files.rows):
                    if row["status"] in ("running", "paused"):
                        self.files.rows[i] = dict(status="review", code="unconfirmed")
                self.message.setText("Batch incomplete. Check the output folder before retrying.")
            self.pause_button.setText("Pause")
            self.controls()
        if updates or finished:
            self.files.dataChanged.emit(self.files.index(0, 1), self.files.index(count - 1, 2))
            self.details()
        if finished and self.closing:
            self.closing = False
            super().reject()

    def done(self, result):
        if self.job:
            self.closing = True
            self.stop()
            return
        super().done(result)

    def shutdown(self):
        if self.job:
            self.job.shutdown()

    def closeEvent(self, event):
        if self.job:
            event.ignore()
            self.reject()
            return
        super().closeEvent(event)
