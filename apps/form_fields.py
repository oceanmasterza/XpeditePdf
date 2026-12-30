"""Read-only field locations. The worker never supplies field values."""

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from .field_rows import KINDS, verified
from .table_selection import RowTable, selected_index
from .text_choice import label


def target(win):
    if (
        not win.path
        or not win.ready
        or win.busy
        or win.bridge.dead
        or getattr(win.bridge, "stopping", False)
        or getattr(win, "print_job", None)
        or not win.navigation.active()
        or win.state.get("can_copy") is not True
        or win.state.get("has_forms") is not True
    ):
        return None
    return (
        win.bridge,
        win.path,
        win.model.epoch,
        win.state["revision"],
        win.state["count"],
        win.index,
        win.key,
        win.flow,
    )


def current(win, identity):
    if target(win) == identity:
        return True
    if (
        not win.busy
        and not win.bridge.dead
        and win.navigation.active()
        and (win.bridge, win.path, win.model.epoch) == identity[:3]
    ):
        win.notify("The document or view changed. Open Form fields again.")
    return False


class FieldModel(QAbstractTableModel):
    """One row per visible field location. Repeated names may span several pages."""

    def __init__(self, fields, parent):
        super().__init__(parent)
        self.fields = fields
        self.rows = range(len(fields))

    def filter(self, query):
        term = query.strip().casefold()
        rows = range(len(self.fields))
        if term:
            rows = [
                i
                for i, f in enumerate(self.fields)
                if term in f.name.casefold()
                or term in f.label.casefold()
                or term in f.kind.casefold()
            ]
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 3

    def headerData(self, section, orientation, role):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return ("Field", "Type", "Page")[section]

    def item(self, index):
        if index.isValid() and 0 <= index.row() < len(self.rows):
            return self.fields[self.rows[index.row()]]

    def data(self, index, role):
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            field = self.item(index)
            if field:
                return (
                    field.label or field.name or "Unnamed field",
                    field.kind,
                    f"{field.page + 1:,}",
                )[index.column()]


class FormFields(QDialog):
    def __init__(self, win, identity, fields, messages):
        super().__init__(win)
        self.identity = identity
        self.closed = False
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Form fields")
        screen = win.screen().availableGeometry()
        self.resize(min(644, screen.width() - 28), min(470, screen.height() - 56))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(7)
        head = QHBoxLayout()
        head.addWidget(label("Form fields", "dialogHeading"))
        head.addStretch()
        self.count = label("", "subtitle")
        head.addWidget(self.count)
        layout.addLayout(head)
        signature = "Signature fields may be empty. Signatures have not been verified."
        notice = signature if signature in messages else "Signatures have not been verified."
        messages = [message for message in messages if message != signature]
        self.notice = label("This list omits field values. " + notice, "subtitle")
        layout.addWidget(self.notice)
        self.warnings = self.text_area("Inspection warnings", 2, warning=True)
        self.warnings.setPlainText("\n".join(messages))
        self.warnings.setVisible(bool(messages))
        layout.addWidget(self.warnings)

        self.query = QLineEdit()
        self.query.setPlaceholderText("Find by name, label or type")
        self.query.setAccessibleName("Find a form field")
        self.query.setMaxLength(512)
        self.query.setClearButtonEnabled(True)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.find)
        layout.addWidget(self.query)

        self.table = RowTable()
        self.table.setAccessibleName("Form field locations")
        self.table.setAccessibleDescription(
            "Use arrow keys to select a field. Press Enter to locate it."
        )
        self.model = FieldModel(fields, self)
        self.table.setModel(self.model)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setTabKeyNavigation(False)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setMinimumSize(350, 90)
        self.table.setStyleSheet("QTableView:focus { border:1px solid #18ac9d; }")
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        metrics = self.table.fontMetrics()
        header.resizeSection(1, max(map(metrics.horizontalAdvance, KINDS)) + 26)
        header.resizeSection(2, max(metrics.horizontalAdvance(f"{win.state['count']:,}"), 40) + 24)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(metrics.height() + 15)
        layout.addWidget(self.table, 1)

        self.details = self.text_area("Selected field details", 3)
        layout.addWidget(self.details)
        actions = QHBoxLayout()
        self.location = label("", "subtitle")
        actions.addWidget(self.location, 1)
        self.radios = any(f.kind == "Radio button" for f in fields)
        buttons = any(f.kind in ("Checkbox", "Radio button") and not f.read_only for f in fields)
        dropdowns = any(f.kind == "Dropdown" and not f.read_only for f in fields)
        writable_text = any(f.kind == "Text box" and not f.read_only for f in fields)
        supported = (buttons or dropdowns or writable_text) and all(
            f.kind in ("Text box", "Dropdown", "Checkbox", "Radio button") for f in fields
        )
        self.has_choices = supported and (buttons or dropdowns)
        self.has_text = supported and writable_text
        self.dropdown_only = dropdowns and not buttons
        self.mixed = supported and buttons and dropdowns
        self.include_dropdowns = self.opt_in(
            "Include dropdowns", "Show dropdown values and options in the review."
        )
        self.include_text = self.opt_in(
            "Include text fields", "Show current text values for review. Press Alt+T to toggle."
        )
        self.include_text.setVisible(self.has_text)
        self.location.setVisible(not self.mixed)
        self.review = QPushButton()
        self.review.setAutoDefault(True)
        self.review_title()
        self.review.clicked.connect(self.inspect)
        controls = [self.include_dropdowns, self.review]
        if self.has_text:
            QShortcut(QKeySequence("Alt+T"), self, activated=self.include_text.click)
            controls.insert(0, self.include_text)
            options = QHBoxLayout()
            layout.addLayout(options)
        else:
            options = actions
        if self.has_text or self.mixed:
            options.setSpacing(4)
        for widget in controls[:-1]:
            options.addWidget(widget)
        if self.has_text:
            options.addStretch()
        options.addWidget(self.review)
        if self.mixed:
            actions.addStretch()
        self.go = QPushButton("Go to field")
        self.go.setObjectName("primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self.accept)
        actions.addWidget(self.go)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.close_button)
        if self.mixed or self.has_text:
            for button in (self.review, self.close_button):
                button.setStyleSheet("QPushButton {padding:6px 4px;}")
        if self.has_text:
            edge = "#4c968d" if win.dark else "#287f78"
            self.review.setStyleSheet(
                f"QPushButton {{padding:6px 7px; border:1px solid {edge};}}"
                "QPushButton:focus {background:#08796f; color:white;}"
            )
        layout.addLayout(actions)
        order = [
            self.query,
            self.table,
            *controls,
            self.go,
            self.close_button,
            self.details,
            self.warnings,
        ]
        for first, second in zip(order, order[1:]):
            self.setTabOrder(first, second)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.filter)
        self.query.textChanged.connect(self.changed)
        self.table.selectionModel().selectionChanged.connect(self.selected)
        self.table.activated.connect(self.accept)
        win.bridge.fatal.connect(self.reject)
        self.filter()
        self.query.setFocus()

    def text_area(self, title, lines, *, warning=False):
        box = QPlainTextEdit()
        box.setReadOnly(True)
        box.setAccessibleName(title)
        box.setTabChangesFocus(True)
        box.setFixedHeight(lines * self.fontMetrics().lineSpacing() + 16)
        dark = self.parentWidget().dark
        fill = "#263643" if dark else "#f2f6f9"
        ink = "#e2e8ed" if dark else "#23364a"
        edge = fill
        if warning:
            fill = "#423422" if dark else "#fff6db"
            ink = "#ffe2a2" if dark else "#774107"
            edge = "#deaa59" if dark else "#cf8c18"
        box.setStyleSheet(
            f"QPlainTextEdit {{background:{fill}; color:{ink}; padding:1px 3px;"
            f"border:1px solid {fill}; border-left:3px solid {edge}; border-radius:4px;}}"
            "QPlainTextEdit:focus {border-color:#18ac9d;}"
        )
        return box

    def find(self):
        self.query.setFocus()
        self.query.selectAll()

    def changed(self):
        if len(self.model.fields) < 2000:
            self.filter()
            return
        # Coalesce rapid typing. Never navigate using a row from an earlier filter.
        self.table.setEnabled(False)
        self.go.setEnabled(False)
        self.count.setText("Filtering…")
        self.details.clear()
        self.location.clear()
        self.timer.start(110)

    def filter(self):
        self.timer.stop()
        self.model.filter(self.query.text())
        count, total = self.model.rowCount(), len(self.model.fields)
        self.count.setText(
            f"{count:,} of {total:,}"
            if count != total
            else f"{total:,} {'location' if total == 1 else 'locations'}"
        )
        self.table.setEnabled(bool(count))
        if count:
            self.table.setCurrentIndex(self.model.index(0, 0))
        self.selected()

    def selected(self):
        field = self.model.item(selected_index(self.table))
        self.go.setEnabled(bool(field) and not self.timer.isActive())
        if not field:
            self.location.clear()
            self.details.setPlainText(
                "Select a field."
                if self.model.rows
                else "No matching fields."
                if self.model.fields
                else "No visible form fields were found."
            )
            return
        # Radio buttons can share their full name and page number.
        left, top = field.rect[:2]
        self.location.setText(f"Left {left:,.1f} pt   ·   Top {top:,.1f} pt")
        lines = [f"{field.kind}   ·   Page {field.page + 1:,}"]
        if field.required:
            lines[0] += "   ·   Required"
        if field.read_only:
            lines[0] += "   ·   Read-only"
        if self.mixed:
            lines[0] += "   ·   " + self.location.text()
        lines.append(f"Name   {field.name or 'Unnamed field'}")
        if field.label:
            lines.append(f"Label   {field.label}")
        self.details.setPlainText("\n".join(lines))

    def opt_in(self, text, tip):
        box = QCheckBox(text, self)
        box.setToolTip(tip)
        box.setStyleSheet(
            "QCheckBox {border:1px solid transparent; border-radius:4px; padding:3px;}"
            "QCheckBox:focus {border-color:#18ac9d;}"
        )
        for key in ("Return", "Enter"):
            press = QShortcut(QKeySequence(key), box)
            press.setContext(Qt.ShortcutContext.WidgetShortcut)
            press.setAutoRepeat(False)
            press.activated.connect(box.click)
        box.toggled.connect(self.review_title)
        return box

    def review_title(self):
        text = self.has_text and self.include_text.isChecked()
        self.review.setVisible(self.has_choices or text)
        self.include_dropdowns.setVisible(self.mixed or (text and self.dropdown_only))
        if text:
            self.review.setText("Review form fields")
            self.review.setToolTip("Show current text and review changes for a new PDF.")
            return
        if self.dropdown_only:
            self.include_dropdowns.setChecked(False)
        enabled = self.dropdown_only or self.include_dropdowns.isChecked()
        self.review.setText(
            "Review form choices" if self.radios or enabled else "Review checkboxes"
        )
        self.review.setToolTip(
            "Review choices including dropdowns and save changes to a new PDF"
            if enabled
            else "Review current button choices and save changes to a new PDF"
        )

    def inspect(self):
        from .checkboxes import start

        if self.closed or not self.review.isVisible():
            return
        win = self.parentWidget()
        identity = self.identity
        if not current(win, identity):
            self.reject()
            return
        text = self.has_text and self.include_text.isChecked()
        dropdowns = (self.dropdown_only and not text) or (
            self.include_dropdowns.isVisible() and self.include_dropdowns.isChecked()
        )
        super().accept()
        if current(win, identity):
            start(win, radio=self.radios, dropdowns=dropdowns, text=text)

    def accept(self):
        if self.closed or self.timer.isActive() or not self.go.isEnabled():
            return
        field = self.model.item(selected_index(self.table))
        if not field:
            return
        win = self.parentWidget()
        if not current(win, self.identity):
            self.reject()
            return
        super().accept()
        # Dialog completion can itself run callbacks that switch documents.
        if not current(win, self.identity):
            return
        # Use the existing transient overlay in both view modes. A field
        # rectangle must never become an editable text search match.
        win.last_query = ""
        win.match_controls()
        win.goto(field.page, hits=[list(field.rect)])
        win.notify(f"Field location on page {field.page + 1:,}. Press Escape to clear.")

    def done(self, result):
        self.closed = True
        self.timer.stop()
        super().done(result)


def start(window):
    if getattr(window, "form_review", None):
        window.form_review.resume()
        return
    identity = target(window)
    if identity is None:
        return

    def received(data):
        if not current(window, identity):
            return
        if window.cancelling:
            window.notify("Field search cancelled.")
            return
        try:
            fields, warnings = verified(data, window.state["count"])
        except ValueError:
            window.notify("The form field list could not be verified.")
            return
        window.notify("Form field locations are for review only.")
        FormFields(window, identity, fields, warnings).open()

    window.job("form_fields", received, "Finding form fields")
