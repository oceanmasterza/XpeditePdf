"""Review buttons, optional dropdowns and single-line text for a verified form copy."""

from collections import Counter
from pathlib import Path
from typing import NamedTuple

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QFont, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from .field_rows import Field, verified
from .form_fields import current, target
from .table_selection import RowTable, selected_index
from .text_choice import label


class Choice(NamedTuple):
    field: Field
    before: bool | str
    options: dict[str, Field] | None = None
    limit: int = 0

    def location(self, value):
        return self.options[value] if self.options else self.field


def option_name(value):
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= 64
        or not value.isascii()
        or not value.isprintable()
        or value != value.strip()
    ):
        raise ValueError
    return value.casefold()


def text_problem(value, limit, required):
    if len(value) > limit:
        return f"Use at most {limit} characters."
    if not value:
        return "This text field is required." if required else ""
    if not value.isascii() or not value.isprintable() or any(c in value for c in "()\\"):
        return "Use printable ASCII without parentheses or backslashes."
    if not value.strip():
        return "Spaces alone are not a valid entry."
    return ""


def draft_problem(choice, value):
    problem = text_problem(value, choice.limit, choice.field.required)
    if not problem and value != choice.before and value.rstrip(" ") == choice.before.rstrip(" "):
        return "Changing only trailing spaces has no visible effect. Edit the text or restore it."
    return problem


def choices(data, pages, *, radio=False, dropdowns=False, text=False):
    expected = {"boxes", "groups"} if radio or dropdowns or text else {"boxes"}
    if dropdowns:
        expected.add("dropdowns")
    if text:
        expected.add("texts")
    if not isinstance(data, dict) or set(data) != expected:
        raise ValueError
    boxes, groups = data["boxes"], data.get("groups", [])
    menus = data.get("dropdowns", [])
    texts = data.get("texts", [])
    if (
        not isinstance(boxes, list)
        or not isinstance(groups, list)
        or not isinstance(menus, list)
        or not isinstance(texts, list)
        or not 0 < len(boxes) + len(groups) + len(menus) + len(texts) <= 4096
    ):
        raise ValueError
    items, names = [], set()

    def reserve(item, keys):
        if (
            not isinstance(item, dict)
            or set(item) != keys
            or not isinstance(item["name"], str)
            or not item["name"]
            or item["name"] in names
        ):
            raise ValueError
        names.add(item["name"])

    for box in boxes:
        reserve(box, {"index", "name", "label", "rect", "checked", "required"})
        if type(box["checked"]) is not bool:
            raise ValueError
        items.append(
            dict(
                kind="Checkbox", read_only=False, **{k: v for k, v in box.items() if k != "checked"}
            )
        )
    for group in groups:
        reserve(group, {"name", "label", "required", "selected", "options"})
        options = group["options"]
        if (
            not isinstance(options, list)
            or not 2 <= len(options) <= 4096 - len(items)
            or not isinstance(group["selected"], str)
        ):
            raise ValueError
        known = set()
        for option in options:
            if not isinstance(option, dict) or set(option) != {"choice", "rect", "index"}:
                raise ValueError
            key = option_name(option["choice"])
            if key == "off" or key in known:
                raise ValueError
            known.add(key)
            items.append(
                dict(
                    kind="Radio button",
                    read_only=False,
                    name=group["name"],
                    label=group["label"],
                    required=group["required"],
                    index=option["index"],
                    rect=option["rect"],
                )
            )
    if len(items) + len(menus) + len(texts) > 4096:
        raise ValueError
    remaining = 16_384
    for menu in menus:
        reserve(menu, {"index", "rect", "name", "label", "required", "selected", "options"})
        options = menu["options"]
        if (
            not isinstance(options, list)
            or not 2 <= len(options) <= min(128, remaining)
            or not isinstance(menu["selected"], str)
            or len({option_name(value) for value in options}) != len(options)
            or menu["selected"] not in options
        ):
            raise ValueError
        remaining -= len(options)
        items.append(
            dict(
                kind="Dropdown",
                read_only=False,
                **{k: v for k, v in menu.items() if k not in ("selected", "options")},
            )
        )
    for entry in texts:
        reserve(entry, {"index", "rect", "name", "label", "required", "value", "limit"})
        value, limit = entry["value"], entry["limit"]
        # A blank required field may be awaiting its first entry.
        if (
            type(limit) is not int
            or not 1 <= limit <= 128
            or not isinstance(value, str)
            or text_problem(value, limit, False)
        ):
            raise ValueError
        items.append(
            dict(
                kind="Text box",
                read_only=False,
                **{k: v for k, v in entry.items() if k not in ("value", "limit")},
            )
        )
    fields, _ = verified(dict(fields=items, warnings=[]), pages)
    if any(f.name != item["name"] for f, item in zip(fields, items, strict=True)):
        raise ValueError
    rows = [Choice(fields[i], b["checked"]) for i, b in enumerate(boxes)]
    offset = len(boxes)
    for group in groups:
        options = {opt["choice"]: fields[offset + i] for i, opt in enumerate(group["options"])}
        selected = group["selected"]
        if selected not in options:
            raise ValueError
        rows.append(Choice(options[selected], selected, options))
        offset += len(options)
    for menu, field in zip(menus, fields[offset : offset + len(menus)], strict=True):
        # Unlike a radio group, all choices share the same page and widget.
        rows.append(Choice(field, menu["selected"], dict.fromkeys(menu["options"], field)))
    offset += len(menus)
    for entry, field in zip(texts, fields[offset:], strict=True):
        rows.append(Choice(field, entry["value"], limit=entry["limit"]))
    return rows


def display(value):
    if isinstance(value, str):
        return value
    return "Checked" if value else "Empty"


class ChoiceModel(QAbstractTableModel):
    def __init__(self, rows, parent):
        super().__init__(parent)
        self.rows = rows
        self.changed = set()
        self.bold = QFont(parent.table.font())
        self.bold.setBold(True)
        names = [c.field.label or c.field.name for c in rows]
        counts = Counter(name.casefold() for name in names)
        self.captions = [
            f"{name}   ·   {choice.field.name}"
            if counts[name.casefold()] > 1 and choice.field.label
            else name
            for name, choice in zip(names, rows, strict=True)
        ]
        self.values = [c.before for c in rows]
        self.invalid = {
            index: problem
            for index, item in enumerate(rows)
            if item.limit
            and (problem := text_problem(item.before, item.limit, item.field.required))
        }

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 4

    def headerData(self, section, orientation, role):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return ("Field", "Page", "Original", "New copy")[section]

    def state(self, row):
        return self.values[row]

    def data(self, index, role):
        if not index.isValid() or not 0 <= index.row() < len(self.rows):
            return
        row = index.row()
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            choice = self.rows[row]
            f = choice.location(self.state(row))
            return (
                self.captions[row],
                f"{f.page + 1:,}",
                display(choice.before),
                "Needs review" if row in self.invalid else display(self.state(row)),
            )[index.column()]
        if role == Qt.ItemDataRole.FontRole and index.column() == 3 and row in self.changed:
            return self.bold

    def set_value(self, row, value):
        choice = self.rows[row]
        self.values[row] = value
        if choice.limit:
            problem = draft_problem(choice, value)
            if problem:
                self.invalid[row] = problem
            else:
                self.invalid.pop(row, None)
        if choice.before == value:
            self.changed.discard(row)
        else:
            self.changed.add(row)
        self.dataChanged.emit(self.index(row, 1), self.index(row, 3))

    def changes(self):
        return [
            dict(name=self.rows[i].field.name, before=self.rows[i].before, checked=self.state(i))
            for i in sorted(self.changed)
            if self.rows[i].field.kind == "Checkbox"
        ]

    def replace_values(self, values):
        # The full candidate has already passed the same checks as manual edits.
        changed = {
            i
            for i, (item, value) in enumerate(zip(self.rows, values, strict=True))
            if item.before != value
        }
        self.values = values
        self.changed = changed
        self.invalid.clear()
        self.dataChanged.emit(self.index(0, 1), self.index(len(values) - 1, 3))

    def texts(self):
        return [
            dict(name=self.rows[i].field.name, before=self.rows[i].before, value=self.state(i))
            for i in sorted(self.changed)
            if self.rows[i].limit
        ]

    def selections(self, kind="Radio button"):
        return [
            dict(name=self.rows[i].field.name, before=self.rows[i].before, selected=self.state(i))
            for i in sorted(self.changed)
            if self.rows[i].field.kind == kind
        ]


class Review(QDialog):
    def __init__(self, win, identity, rows, *, dropdowns=False, text=False):
        super().__init__(win)
        self.identity = identity
        self.document = win.state
        self.dismissal = None
        self.grace = QTimer(self)
        self.grace.setSingleShot(True)
        self.grace.timeout.connect(self.allow_dismiss)
        self.pending = self.closed = self.expired = self.stopping = False
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.dropdowns = dropdowns
        self.include_text = text
        self.multi = text or dropdowns or any(row.options for row in rows)
        title = "Review form choices" if self.multi else "Review checkboxes"
        self.setWindowTitle("Review form fields" if text else title)
        # Apply inherited theme metrics before sizing the fixed-height text areas.
        # On Windows the system font can be larger than the dialog font.
        self.ensurePolished()
        screen = win.screen().availableGeometry()
        self.resize(
            min(724 if self.multi else 690, screen.width() - 28),
            min(520 if self.multi else 480, screen.height() - 56),
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(4 if dropdowns or text else 8)
        head = QHBoxLayout()
        head.addWidget(label(self.windowTitle(), "dialogHeading"))
        head.addStretch()
        self.count = label("", "subtitle")
        head.addWidget(self.count)
        self.data_button = QPushButton("Form data")
        self.data_button.setAutoDefault(False)
        menu = QMenu(self.data_button)
        self.import_data = menu.addAction("Import values from JSON…")
        self.export_data = menu.addAction("Export values to JSON…")
        self.import_data.triggered.connect(lambda: self.exchange(False))
        self.export_data.triggered.connect(lambda: self.exchange(True))
        self.data_button.setMenu(menu)
        head.addWidget(self.data_button)
        layout.addLayout(head)
        if text:
            help_text = (
                "Press Space to edit a row. Static printed text and default values stay unchanged. "
                "Do not use this for redaction."
            )
        elif dropdowns:
            help_text = (
                "Press Space to edit a row. Check printed labels before saving. "
                "Static text elsewhere stays unchanged."
            )
        elif self.multi:
            help_text = (
                "Select a row and press Space to change the new copy. "
                "Check option names against the printed labels. Changes are temporary until saved."
            )
        else:
            help_text = (
                "Select a row and press Space to change the new copy. "
                "The original stays open. Choices are temporary until saved."
            )
        self.guidance = label(help_text, "subtitle")
        layout.addWidget(self.guidance)
        self.table = RowTable()
        table_name = "Form choices" if self.multi else "Checkboxes in this form"
        self.table.setAccessibleName("Form fields to review" if text else table_name)
        self.table.setAccessibleDescription(
            "Use the arrow keys to select a row and Space to change a choice."
        )
        self.model = ChoiceModel(rows, self)
        self.table.setModel(self.model)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setTabKeyNavigation(False)
        self.table.setWordWrap(False)
        self.table.setShowGrid(False)
        self.table.setMinimumSize(385, 90)
        self.table.setStyleSheet("QTableView:focus {border:1px solid #18ac9d;}")
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        width = self.table.fontMetrics().horizontalAdvance
        header.resizeSection(1, max(width("Page"), width(f"{win.state['count']:,}")) + 24)
        bold = QFontMetrics(self.model.bold).horizontalAdvance
        option_width = max((bold(name) for c in rows if c.options for name in c.options), default=0)
        if text:
            option_width = max(option_width, bold("Needs review"))
        value_width = max(bold("New copy"), bold("Checked"), min(option_width, width("0") * 16))
        header.resizeSection(2, value_width + 22)
        # Keep room for the changed value's heavier type and cell insets.
        header.resizeSection(3, value_width + (48 if self.multi else 26))
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(self.table.fontMetrics().height() + 15)
        layout.addWidget(self.table, 1)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setTabChangesFocus(True)
        self.details.setFixedHeight(
            self.fontMetrics().lineSpacing() * (4 if self.multi else 3) + 18
        )
        self.details.setAccessibleName(
            "Selected form choice" if self.multi else "Selected checkbox details"
        )
        layout.addWidget(self.details)
        self.check = QCheckBox("Checked in new copy")
        self.check.toggled.connect(self.update_checkbox)
        layout.addWidget(self.check)
        pick = QHBoxLayout()
        self.pick_label = label("Choice in new copy")
        self.combo = QComboBox()
        self.combo.setAccessibleName("Choice in new copy")
        if dropdowns or text:
            self.combo.setStyleSheet("QComboBox:focus {border-color:#18ac9d;}")
        self.combo.setMinimumContentsLength(12)
        self.combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.combo.currentIndexChanged.connect(self.pick)
        self.pick_row = -1
        pick.addWidget(self.pick_label)
        pick.addWidget(self.combo, 1)
        layout.addLayout(pick)
        if text:
            line = QHBoxLayout()
            self.entry = QLineEdit()
            self.entry.setAccessibleName("Text in new copy")
            self.entry_label = label("Text in new copy")
            self.entry_label.setBuddy(self.entry)
            self.counter = label("", "subtitle")
            # Keep the whole draft visible to validation, even on a long paste.
            self.entry.setMaxLength(2**31 - 1)
            self.entry.setInputMethodHints(Qt.InputMethodHint.ImhNoPredictiveText)
            self.entry.textChanged.connect(self.typed)
            self.entry.returnPressed.connect(self.table.setFocus)
            self.entry_row = -1
            line.addWidget(self.entry_label)
            line.addWidget(self.entry, 1)
            line.addWidget(self.counter)
            layout.addLayout(line)
        self.status = label(
            "No submission or required-field validation. Signatures have not been verified.",
            "subtitle",
        )
        # Let QLabel expose its changing message as the accessible name.
        self.status.setAccessibleDescription("Form review and copy status")
        layout.addWidget(self.status)
        self.problem = QPlainTextEdit()
        self.problem.setAccessibleName("Save problem")
        self.problem.setReadOnly(True)
        self.problem.setTabChangesFocus(True)
        self.problem.setFixedHeight(self.fontMetrics().lineSpacing() * 2 + 18)
        self.problem.hide()
        layout.addWidget(self.problem)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.save_title = "Save form copy" if self.multi else "Save checked copy"
        self.save = QPushButton(self.save_title)
        self.save.setObjectName("primary")
        self.save.clicked.connect(self.accept)
        self.cancel = QPushButton("Close")
        self.cancel.clicked.connect(self.reject)
        self.handoff = QPushButton()
        self.handoff.setVisible(hasattr(win, "form_review"))
        self.handoff.clicked.connect(self.switch_mode)
        self.handoff.setToolTip(
            "Keep this draft in memory and view the original. Choose Resume form to return."
        )
        for button in (self.handoff, self.save, self.cancel):
            button.setAutoDefault(False)
            for key in ("Return", "Enter"):
                press = QShortcut(QKeySequence(key), button)
                press.setContext(Qt.ShortcutContext.WidgetShortcut)
                press.setAutoRepeat(False)
                press.activated.connect(button.click)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.setTabOrder(self.table, self.check)
        self.setTabOrder(self.check, self.combo)
        if text:
            self.setTabOrder(self.combo, self.entry)
            self.setTabOrder(self.entry, self.save)
        else:
            self.setTabOrder(self.combo, self.save)
        self.setTabOrder(self.save, self.cancel)
        self.setTabOrder(self.cancel, self.handoff)
        self.setTabOrder(self.handoff, self.details)
        self.setTabOrder(self.details, self.problem)
        space = QShortcut(QKeySequence("Space"), self.table)
        space.setContext(Qt.ShortcutContext.WidgetShortcut)
        space.setAutoRepeat(False)
        space.activated.connect(self.toggle)
        self.table.selectionModel().selectionChanged.connect(self.selected)
        self.table.setCurrentIndex(self.model.index(0, 0))
        self.table.setFocus()
        win.bridge.failed.connect(self.failed)
        win.bridge.fatal.connect(self.lost)
        win.bridge.progress.connect(self.progress)
        self.refresh()

    def selected(self):
        row = selected_index(self.table).row()
        if row < 0:
            self.details.clear()
            self.check.setEnabled(False)
            self.combo.setEnabled(False)
            if self.include_text:
                self.entry_row = -1
                with QSignalBlocker(self.entry):
                    self.entry.clear()
                self.entry.setEnabled(False)
            return
        item = self.model.rows[row]
        value = self.model.state(row)
        f = item.location(value)
        has_options = bool(item.options)
        self.combo.setVisible(has_options)
        self.pick_label.setVisible(has_options)
        self.check.setVisible(not has_options and not item.limit)
        if self.include_text:
            for widget in (self.entry, self.entry_label, self.counter):
                widget.setVisible(bool(item.limit))
            self.entry_row = row if item.limit else -1
            with QSignalBlocker(self.entry):
                self.entry.setText(value if item.limit else "")
            self.entry.setEnabled(bool(item.limit) and not self.pending and not self.expired)
            self.text_status(row)
        if has_options:
            # Rebinding the editor to a row must never edit that row's draft.
            with QSignalBlocker(self.combo):
                if self.pick_row != row:
                    self.combo.clear()
                    self.combo.addItems(list(item.options))
                    if self.dropdowns or self.include_text:
                        self.combo.setAccessibleDescription(f"{f.kind} · {f.name}")
                    self.pick_row = row
                self.combo.setCurrentText(value)
        elif not item.limit:
            with QSignalBlocker(self.check):
                self.check.setChecked(value)
        required = "   ·   Required" if f.required else ""
        kind = f"{f.kind}   ·   " if self.dropdowns or self.include_text else ""
        self.details.setPlainText(
            f"{kind}Page {f.page + 1:,}   ·   Left {f.rect[0]:,.1f} pt   ·   Top {f.rect[1]:,.1f} pt{required}\n"
            f"Name   {f.name}\nLabel   {f.label or 'None'}"
        )
        if has_options:
            self.details.appendPlainText(f"Original   {item.before}     ·     New copy   {value}")
        elif item.limit:
            self.details.appendPlainText(f"Original   {item.before or '(empty)'}")
        self.check.setEnabled(not self.pending and not self.expired)
        self.combo.setEnabled(not self.pending and not self.expired)

    def text_status(self, row):
        if self.pending or self.closed or self.expired:
            return
        item = self.model.rows[row]
        problem = self.model.invalid.get(row)
        if item.limit:
            count = len(self.model.state(row))
            self.counter.setText(f"{count:,} / {item.limit}")
            self.counter.setAccessibleName(f"{count:,} of {item.limit} characters")
            required = "Required" if item.field.required else "Optional"
            self.entry.setAccessibleDescription(
                f"{item.field.name}. {required}. {self.counter.accessibleName()}. {problem or ''}"
            )
        if problem:
            self.status.setText(problem)
        elif self.model.invalid:
            self.status.setText(
                f"Check the text in row {min(self.model.invalid) + 1:,} before saving."
            )
        elif item.limit:
            self.status.setText(
                "Printable ASCII without parentheses or backslashes. Spaces are preserved."
            )
        else:
            self.status.setText("No submission. Signatures have not been verified.")

    def typed(self, value):
        row = selected_index(self.table).row()
        if (
            self.pending
            or self.closed
            or self.expired
            or row < 0
            or row != self.entry_row
            or not self.model.rows[row].limit
        ):
            return
        self.model.set_value(row, value)
        self.text_status(row)
        self.refresh()

    def pick(self, index):
        row = selected_index(self.table).row()
        if (
            self.pending
            or self.closed
            or self.expired
            or row < 0
            or self.pick_row != row
            or not 0 <= index < self.combo.count()
        ):
            return
        option = self.combo.itemText(index)
        if option not in self.model.rows[row].options:
            return
        self.model.set_value(row, option)
        self.selected()
        self.refresh()

    def refresh(self):
        if not self.pending:
            self.grace.stop()
            if self.dismissal is not None:
                self.dismissal.reject()
        editable = not self.pending and not self.expired
        self.data_button.setEnabled(editable)
        self.export_data.setEnabled(editable and not self.model.invalid)
        self.table.setEnabled(not self.pending)
        self.check.setEnabled(editable and selected_index(self.table).isValid())
        self.combo.setEnabled(editable and selected_index(self.table).isValid())
        if self.include_text:
            self.entry.setEnabled(editable and self.entry_row >= 0)
        self.cancel.setText("Cancel save" if self.pending else "Close")
        self.cancel.setEnabled(not self.stopping)
        self.handoff.setEnabled(editable)
        self.handoff.setText(
            "Read in Reader" if getattr(self.parentWidget(), "editor", False) else "Edit in Editor"
        )
        self.save.setEnabled(editable and bool(self.model.changed) and not self.model.invalid)
        self.count.setText(f"{len(self.model.changed):,} of {len(self.model.rows):,} changed")

    def update_checkbox(self, checked):
        # An accessibility toggle changes checked state without emitting clicked.
        row = selected_index(self.table).row()
        if self.closed or self.pending or self.expired or row < 0:
            return
        item = self.model.rows[row]
        if item.limit or item.options:
            return
        self.model.set_value(row, checked)
        self.refresh()

    def toggle(self):
        row = selected_index(self.table).row()
        if self.closed or self.pending or self.expired or row < 0:
            return
        if self.model.rows[row].limit:
            self.entry.setFocus()
            self.entry.selectAll()
            return
        if self.model.rows[row].options:
            self.combo.setFocus()
            self.combo.showPopup()
            return
        self.check.setChecked(not self.model.state(row))

    def switch_mode(self):
        if self.pending or not self.isVisible() or not self.live():
            return
        win = self.parentWidget()
        win.form_review = self
        self.hide()
        win.toggle_editor()
        win.form_fields.setFocus()
        win.notify("Showing the original. Choose Resume form to return to your temporary draft.")

    def resume(self):
        win = self.parentWidget()
        identity = target(win)
        if self.closed or self.pending or identity is None or self.isVisible():
            return
        # Navigation may change the view but cannot transfer choices to another PDF.
        if (
            win.state is not self.document
            or identity[:2] != self.identity[:2]
            or identity[3:5] != self.identity[3:5]
        ):
            self.lost()
        else:
            self.identity = identity
        self.refresh()
        self.open()

    def live(self):
        if self.closed or self.expired:
            return False
        if not current(self.parentWidget(), self.identity):
            self.expired = True
            self.status.setText("The document changed. Close this review and open the form again.")
            self.refresh()
            return False
        return True

    def exchange(self, exporting):
        if self.pending or not self.isVisible() or not self.live():
            return
        from . import form_data

        model = self.model
        pages = self.document["count"]
        before = tuple(model.values)
        answer = QMessageBox.StandardButton

        def valid():
            return (
                not self.pending
                and self.isVisible()
                and self.live()
                and tuple(model.values) == before
            )

        def verify():
            if not valid():
                raise ValueError

        try:
            if exporting:
                if model.invalid:
                    return
                reply = QMessageBox.question(
                    self,
                    "Export form data?",
                    "The JSON file will contain every reviewed field name and value, including "
                    "unchanged values, in plain text. Save it only in a private folder.",
                    answer.Yes | answer.Cancel,
                    answer.Cancel,
                )
                if reply != answer.Yes or not valid():
                    return
                name, _ = QFileDialog.getSaveFileName(
                    self,
                    "Export form data",
                    "Form values.json",
                    "JSON files (*.json)",
                    options=QFileDialog.Option.DontConfirmOverwrite,
                )
                if not name or not valid():
                    return
                path = Path(name)
                if not path.suffix:
                    path = path.with_suffix(".json")
                form_data.save(path, model.rows, pages, before, verify)
                self.status.setText("Exported form data. The PDF and draft are unchanged.")
                return
            name, _ = QFileDialog.getOpenFileName(
                self, "Import form data", "", "JSON files (*.json)"
            )
            if not name or not valid():
                return
            values = form_data.load(Path(name), model.rows, pages)
            count = sum(a != b for a, b in zip(before, values, strict=True))
            if not count:
                self.status.setText("All imported values already match this draft.")
                return
            reply = QMessageBox.question(
                self,
                "Replace draft values?",
                f"Importing will change {count:,} of {len(values):,} draft values. "
                "This can replace unsaved edits. The PDF stays unchanged. "
                "Only the reviewed fields are matched. The document and printed questions "
                "may differ. Check the New copy column against the original before saving.",
                answer.Yes | answer.Cancel,
                answer.Cancel,
            )
            if reply != answer.Yes or not valid():
                return
            model.replace_values(values)
            self.problem.hide()
            self.problem.clear()
            self.selected()
            self.refresh()
            self.status.setText("Imported form data. Check the New copy column before saving.")
        except FileExistsError:
            self.status.setText("That file already exists. Choose a new name.")
        except (ValueError, OSError):
            if not self.expired:
                self.status.setText(
                    "Cannot export. Choose a new local JSON file and check the draft."
                    if exporting
                    else "Cannot import. Check the form layout, field values and local JSON file."
                )

    def accept(self):
        if self.pending or not self.model.changed or self.model.invalid or not self.live():
            return
        win = self.parentWidget()
        path = Path(win.path)
        name, _ = QFileDialog.getSaveFileName(
            self,
            self.save_title,
            str(path.with_name(path.stem + (" - filled.pdf" if self.multi else " - checked.pdf"))),
            "PDF files (*.pdf)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not name or not self.live() or not self.model.changed or self.model.invalid:
            return
        if not Path(name).suffix:
            name += ".pdf"
        payload = dict(changes=self.model.changes())
        if self.multi:
            payload["selections"] = self.model.selections()
        if self.dropdowns:
            payload["dropdowns"] = self.model.selections("Dropdown")
        if self.include_text:
            payload["texts"] = self.model.texts()
        self.problem.hide()
        self.problem.clear()
        self.pending = True
        self.refresh()
        self.status.setText("Checking the form and saving a new copy…")

        def completed(data):
            if not self.closed:
                self.saved(data)
            elif target(win) == self.identity:
                win.notify(
                    "The operation ended after dismissal. Check the destination before retrying."
                )

        win.job(
            "save_checkboxes",
            completed,
            "Saving form copy" if self.multi else "Saving checked copy",
            path=name,
            **payload,
        )

    def saved(self, data):
        if self.closed or not self.pending:
            return
        self.pending = self.stopping = False
        self.refresh()
        if not self.live():
            self.status.setText(
                "The document changed during saving. Check the output before retrying."
            )
            return
        win = self.parentWidget()
        if isinstance(data, dict) and set(data) == {"problem"} and isinstance(data["problem"], str):
            self.status.setText("Your changes are still in review.")
            self.problem.setPlainText(
                data["problem"][:500] or "Save failed. Check the destination."
            )
            self.problem.show()
            if self.dropdowns or self.include_text:
                # A save error consumes two lines previously available to the table.
                self.layout().activate()
                self.table.scrollTo(selected_index(self.table))
            win.notify("Form changes are still in review.")
            return
        n = len(self.model.changed)
        if (
            not isinstance(data, dict)
            or set(data) != {"changed"}
            or type(data["changed"]) is not int
            or data["changed"] != n
        ):
            self.lost()
            return
        word = "change" if n == 1 else "changes"
        kind = "form" if self.multi else "checkbox"
        win.notify(f"Saved {n:,} {kind} {word}. The original is still open.")
        super().accept()

    def progress(self, done, total):
        if self.pending and not self.stopping:
            self.status.setText(f"Saving and checking copy   {done:,} / {total:,}")

    def failed(self):
        if self.pending:
            self.pending = self.stopping = False
            self.status.setText("Save failed. Check the output before trying again.")
            self.refresh()

    def lost(self):
        if self.closed:
            return
        self.expired = True
        self.pending = self.stopping = False
        self.status.setText(
            "The review stopped. Check any output before retrying. Close and reopen the form."
        )
        self.refresh()

    def allow_dismiss(self):
        if self.stopping and self.pending and not self.closed:
            self.cancel.setText("Dismiss review")
            self.cancel.setEnabled(True)
            self.status.setText(
                "Still cancelling. Dismissing loses temporary choices. The copy may still be written."
            )

    def reject(self):
        if self.closed:
            return
        if self.stopping:
            if not self.cancel.isEnabled():
                return
            buttons = QMessageBox.StandardButton
            if self.dismissal is not None:
                return
            # Avoid a nested native event loop. A successful save may close
            # the review while the user is still deciding whether to discard.
            self.dismissal = QMessageBox(
                QMessageBox.Icon.Question,
                "Save still running",
                "Discard these choices and dismiss the review? The job can still finish. "
                "Check the destination before retrying.",
                buttons.Discard | buttons.Cancel,
                self,
            )
            self.dismissal.setDefaultButton(buttons.Cancel)
            self.dismissal.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self.dismissal.finished.connect(self.dismissed)
            self.dismissal.open()
            return
        if self.pending:
            self.stopping = True
            self.grace.start(10_000)
            self.refresh()
            self.status.setText("Cancelling…")
            self.parentWidget().cancel_job()
            return
        if self.model.changed:
            buttons = QMessageBox.StandardButton
            if (
                QMessageBox.question(
                    self,
                    "Discard choices?",
                    "Discard your temporary form choices?",
                    buttons.Discard | buttons.Cancel,
                    buttons.Cancel,
                )
                != buttons.Discard
            ):
                return
        super().reject()

    def dismissed(self, result):
        self.dismissal = None
        if (
            result == QMessageBox.StandardButton.Discard.value
            and self.stopping
            and self.pending
            and not self.closed
        ):
            self.pending = self.stopping = False
            self.parentWidget().notify(
                "Waiting for cancellation. Check any output before retrying."
            )
            super().reject()

    def done(self, result):
        if not self.pending:
            self.closed = True
            win = self.parentWidget()
            if getattr(win, "form_review", None) is self:
                win.form_review = None
                win.controls()
            super().done(result)


def start(win, *, radio=False, dropdowns=False, text=False):
    if getattr(win, "form_review", None):
        win.form_review.resume()
        return
    identity = target(win)
    if identity is None:
        return

    def received(data):
        if not current(win, identity):
            return
        if win.cancelling:
            win.notify("Review cancelled.")
            return
        try:
            rows = choices(data, win.state["count"], radio=radio, dropdowns=dropdowns, text=text)
        except ValueError:
            win.notify("Could not verify the form choices.")
            return
        win.notify("Reviewing form choices. The original is read-only.")
        Review(win, identity, rows, dropdowns=dropdowns, text=text).open()

    request = {"include_choices": True} if radio or dropdowns or text else {}
    if dropdowns:
        request["include_dropdowns"] = True
    if text:
        request["include_text"] = True
    win.job("inspect_checkboxes", received, "Checking form", **request)
