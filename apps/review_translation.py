"""Read-only, paired review of the exact strings returned by offline translation."""

import re
from math import ceil

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPointF,
    Qt,
    QTextBoundaryFinder,
    QTimer,
    Signal,
)
from PySide6.QtGui import QKeySequence, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QVBoxLayout,
)

from core.translation.report import alignment_warning

LANGUAGES = {"en-es": ("English", "Spanish"), "es-en": ("Spanish", "English")}
BREAK = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")
ROWS = 96
CHARS = 16_384
PART = 1024


def line(text, start):
    """Start, end and next start. Keep the original line endings for copying."""
    match = BREAK.search(text, start)
    if match:
        return start, match.start(), match.end()
    return start, len(text), len(text)


def review_warning(source, target):
    warning = alignment_warning(source, target)
    if warning:
        return warning
    # Only explicit, matching separators can justify paired continuation rows.
    # HTML wraps intact paragraphs so does not need this extra display bound.
    for a, b in zip(source.splitlines(), target.splitlines(), strict=True):
        if a.count("\t") != b.count("\t"):
            return "Tab fields differ. Review each column independently."
        if max(len(a), len(b)) <= PART:
            continue
        left, right = a.split("\t"), b.split("\t")
        for i, (x, y) in enumerate(zip(left, right, strict=True)):
            if bool(x.strip()) != bool(y.strip()):
                return "Blank tab fields differ. Review each column independently."
            # The delimiter is part of the previous cell for exact copy.
            if max(len(x), len(y)) + (i < len(left) - 1) > PART:
                return "Long lines cannot be paired safely. Review each column independently."
    return ""


class Pairs(QAbstractTableModel):
    """Bound layout work and keep only offsets for previously viewed sections."""

    def __init__(self, source, translation, pair, parent=None):
        super().__init__(parent)
        if pair not in LANGUAGES:
            raise ValueError("Choose en-es or es-en.")
        left, right = LANGUAGES[pair]
        self.headers = (f"{left} · Original", f"{right} · Translation")
        self.texts = source, translation
        self.starts = [(line(source, 0), line(translation, 0), False)]
        self.continued = False
        self.load(0)

    def load(self, section):
        if not 0 <= section < len(self.starts):
            return
        left, right, fields = self.starts[section]
        rows = []
        length = 0
        while left[0] < left[2] or right[0] < right[2]:
            if len(rows) >= ROWS or length >= CHARS:
                break
            x, y = left[1], right[1]
            fields = fields or max(x - left[0], y - right[0]) > PART
            if fields:
                self.continued = True
                tab = self.texts[0].find("\t", left[0], x)
                other = self.texts[1].find("\t", right[0], y)
                fields = tab >= 0
                if fields != (other >= 0):
                    raise ValueError("Tab fields differ.")
                if fields:
                    x, y = tab + 1, other + 1
            if max(x - left[0], y - right[0]) > PART:
                raise ValueError("Unpaired long line.")
            row = self.texts[0][left[0] : x], self.texts[1][right[0] : y]
            rows.append(row)
            length += len(row[0]) + len(row[1])
            if fields and (x < left[1] or y < right[1]):
                left = (x, *left[1:])
                right = (y, *right[1:])
                continue
            left = line(self.texts[0], left[2])
            right = line(self.texts[1], right[2])
            fields = False
        if (left[0] < left[2] or right[0] < right[2]) and section + 1 == len(self.starts):
            self.starts.append((left, right, fields))
        self.beginResetModel()
        self.section, self.rows = section, rows
        self.endResetModel()

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 2

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.AccessibleTextRole,
        ):
            return self.rows[index.row()][index.column()]

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if (
            orientation == Qt.Orientation.Horizontal
            and 0 <= section < 2
            and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole)
        ):
            return self.headers[section]
        return super().headerData(section, orientation, role)


class PairTable(QTableView):
    copy_requested = Signal()

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class Paragraph(QStyledItemDelegate):
    """Use the same plain text layout for measuring and painting each cell."""

    @staticmethod
    def layout(text, font, width):
        layout = QTextLayout(text, font)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        option.setTabStopDistance(36)
        layout.setTextOption(option)
        height = 0
        layout.beginLayout()
        while (part := layout.createLine()).isValid():
            part.setLineWidth(max(1, width - 24))
            part.setPosition(QPointF(0, height))
            height += ceil(part.height()) + 3
        layout.endLayout()
        return layout, height + 16

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        opt.widget.style().drawControl(
            QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget
        )
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        ink = opt.palette.highlightedText() if selected else opt.palette.text()
        layout, _ = self.layout(index.data(), opt.font, opt.rect.width())
        painter.save()
        painter.setClipRect(opt.rect)
        painter.setPen(ink.color())
        layout.draw(painter, QPointF(opt.rect.left() + 11, opt.rect.top() + 8))
        painter.restore()


def label(text, kind):
    item = QLabel()
    item.setObjectName(kind)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setText(text)
    return item


def safe_end(text, start, limit):
    """Keep complete graphemes, accounting for Qt's UTF-16 offsets."""
    if start + limit >= len(text):
        return len(text)
    # One code point of lookahead distinguishes a boundary from end-of-input.
    chunk = text[start : start + limit + 1]
    # Qt 6.11 can insert a break between two regional indicators just
    # after a pictograph. Keep flag pairs together (Unicode GB12/13).
    if "\U0001f1e6" <= chunk[-1] <= "\U0001f1ff":
        i = limit
        while i and "\U0001f1e6" <= chunk[i - 1] <= "\U0001f1ff":
            i -= 1
        if i < limit:
            return start + limit - (limit - i) % 2
    encoded = chunk[:-1].encode("utf-16-le")
    finder = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, chunk)
    finder.setPosition(len(encoded) // 2)
    if finder.isAtBoundary():
        return start + limit
    cut = finder.toPreviousBoundary()
    return start + len(encoded[: 2 * max(0, cut)].decode("utf-16-le"))


class SeparateColumns:
    """Bound each editor even if a long source lost a line during translation."""

    section = 0
    continued = False

    def __init__(self, source, translation):
        self.texts = source, translation
        self.starts = [(0, 0)]
        self.escaped = {}
        self.load(0)

    def load(self, section):
        if not 0 <= section < len(self.starts):
            return
        self.section = section
        self.visible = []
        ends = []
        for i, (text, start) in enumerate(zip(self.texts, self.starts[section], strict=True)):
            end = safe_end(text, start, CHARS // 2)
            if start < len(text) and end == start:
                # A single cluster can be arbitrarily long. Keep the remaining
                # preview bounded and legible without painting partial clusters.
                self.escaped.setdefault(i, section)
            if i in self.escaped and section >= self.escaped[i]:
                end = min(start + CHARS // 18, len(text))
                part = " ".join(f"U+{ord(c):04X}" for c in text[start:end])
            else:
                part = text[start:end]
            self.visible.append(part)
            ends.append(end)
        if section == len(self.starts) - 1 and any(
            end < len(text) for end, text in zip(ends, self.texts)
        ):
            self.starts.append(tuple(ends))

    def columns(self):
        return self.visible


class TranslationReview(QDialog):
    def __init__(self, window, data, pair, index, selected):
        super().__init__(window)
        self.setWindowTitle("Offline translation · Review before use")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.source, self.translation = data["source"], data["translation"]
        self.warnings = tuple(data.get("warnings", ()))
        self.alignment = review_warning(self.source, self.translation)
        self.model = (
            SeparateColumns(self.source, self.translation)
            if self.alignment
            else Pairs(self.source, self.translation, pair, self)
        )
        screen = window.screen().availableGeometry()
        short = (
            not self.alignment
            and self.model.rowCount() <= 3
            and max(len(self.source), len(self.translation)) < 280
        )
        height = (355 if self.warnings else 295) if short else 580
        self.resize(min(880, screen.width() - 32), min(height, screen.height() - 64))
        body = QVBoxLayout(self)
        body.setContentsMargins(20, 16, 20, 16)
        body.setSpacing(10)

        header = QHBoxLayout()
        scope = "Selected text" if selected else "Extracted page"
        self.heading = label(f"Page {index + 1:,} · {scope}", "dialogHeading")
        header.addWidget(self.heading, 1)
        if window.path:
            name = self.fontMetrics().elidedText(
                window.path.name, Qt.TextElideMode.ElideMiddle, min(300, self.width() // 3)
            )
            file = label(name, "subtitle")
            file.setAccessibleName(window.path.name)
            header.addWidget(file)
        body.addLayout(header)
        self.guidance = label(
            "Check names, numbers and units. Extracted pages can include hidden text.",
            "subtitle",
        )
        self.guidance.setWordWrap(True)
        body.addWidget(self.guidance)

        self.warning = QPlainTextEdit()
        self.warning.setReadOnly(True)
        self.warning.setAccessibleName("Translation warnings")
        self.warning.setTabChangesFocus(True)
        ink, paper = ("#ffdea0", "#463727") if window.dark else ("#683c05", "#fff4d6")
        self.warning.setStyleSheet(
            f"QPlainTextEdit {{ background:{paper}; color:{ink}; border:0; "
            "border-left:3px solid #d99d29; padding:4px; }"
        )
        body.addWidget(self.warning)

        self.table = None
        self.fields = []
        if self.alignment:
            columns = QHBoxLayout()
            for name, role in zip(LANGUAGES[pair], ("Original", "Translation"), strict=True):
                heading = f"{name} · {role}"
                column = QVBoxLayout()
                column.addWidget(label(heading, "subtitle"))
                field = QPlainTextEdit()
                field.setReadOnly(True)
                field.setAccessibleName(heading)
                field.setTabChangesFocus(True)
                self.fields.append(field)
                column.addWidget(field, 1)
                columns.addLayout(column, 1)
            body.addLayout(columns, 1)
        else:
            self.paired_table(window, body)

        self.navigation = QHBoxLayout()
        self.previous = QPushButton("Previous section")
        self.next = QPushButton("Next section")
        self.position = label("", "subtitle")
        self.previous.clicked.connect(lambda: self.turn(-1))
        self.next.clicked.connect(lambda: self.turn(1))
        self.navigation.addWidget(self.previous)
        self.navigation.addWidget(self.position, 1, Qt.AlignmentFlag.AlignCenter)
        self.navigation.addWidget(self.next)
        body.addLayout(self.navigation)

        actions = QHBoxLayout()
        self.copy_source = QPushButton("Copy original")
        self.copy_translation = QPushButton("Copy translation")
        self.copy_source.clicked.connect(lambda: self.copy(self.source, "Original"))
        self.copy_translation.clicked.connect(lambda: self.copy(self.translation, "Translation"))
        self.status = label(
            "Copy buttons include all sections"
            if len(self.model.starts) > 1
            else "Ctrl+C copies a cell"
            if self.table is not None
            else "Scroll each column separately",
            "note",
        )
        self.copy_source.setToolTip("Copy the entire original, including all sections.")
        self.copy_translation.setToolTip("Copy the entire translation, including all sections.")
        self.done_button = QPushButton("Close")
        self.done_button.setObjectName("primary")
        self.done_button.setDefault(True)
        self.done_button.clicked.connect(self.reject)
        for button in (self.copy_source, self.copy_translation, self.previous, self.next):
            button.setAutoDefault(False)
        actions.addWidget(self.copy_source)
        actions.addWidget(self.copy_translation)
        actions.addWidget(self.status, 1)
        actions.addWidget(self.done_button)
        body.addLayout(actions)
        self.turn(0)
        (self.table if self.table is not None else self.fields[0]).setFocus()

    def paired_table(self, window, body):
        self.table = PairTable()
        self.table.setAccessibleName("Original and translation")
        self.table.setAccessibleDescription(
            "Use the arrow keys to compare cells. Ctrl+C copies the current cell."
        )
        self.table.setModel(self.model)
        self.table.setItemDelegate(Paragraph(self.table))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setTabKeyNavigation(False)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        edge = "#394954" if window.dark else "#d9e1e8"
        self.table.setStyleSheet(f"""
            QTableView {{ font:11pt "Segoe UI"; gridline-color:{edge}; }}
            QTableView:focus {{ border:1px solid #18ac9d; }}
            QTableView::item {{ padding:0; }}
        """)
        body.addWidget(self.table, 1)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.reflow)
        self.table.horizontalHeader().sectionResized.connect(lambda: self.timer.start(35))
        self.table.copy_requested.connect(self.copy_cell)

    def copy(self, text, name):
        QApplication.clipboard().setText(text)
        self.status.setText(name + " copied")

    def copy_cell(self):
        index = self.table.currentIndex()
        if index.isValid():
            self.copy(index.data(), "Cell")

    def turn(self, step):
        if step:
            self.model.load(self.model.section + step)
        self.previous.setEnabled(self.model.section > 0)
        self.next.setEnabled(self.model.section + 1 < len(self.model.starts))
        self.position.setText(f"Section {self.model.section + 1:,}")
        for item in (self.position, self.previous, self.next):
            item.setVisible(len(self.model.starts) > 1)
        warnings = list(self.warnings)
        if self.alignment:
            warnings.append(self.alignment)
            if any(self.model.section >= section for section in self.model.escaped.values()):
                warnings.append(
                    "An oversized combined character requires Unicode codes in the preview. "
                    "Copy buttons keep the complete, unchanged text."
                )
        if self.model.continued:
            warnings.append(
                "Long lines use one row per tab field. Copy buttons include all sections."
            )
        self.warning.setPlainText("\n".join(warnings))
        self.warning.setFixedHeight(
            self.warning.fontMetrics().lineSpacing() * min(4, len(warnings) + 1) + 20
        )
        self.warning.setVisible(bool(warnings))
        if self.table is None:
            for field, text in zip(self.fields, self.model.columns(), strict=True):
                field.setPlainText(text)
            return
        self.table.setCurrentIndex(self.model.index(0, 0))
        self.table.scrollToTop()
        self.timer.start(0)

    def reflow(self):
        for number, row in enumerate(self.model.rows):
            height = max(
                Paragraph.layout(text, self.table.font(), self.table.columnWidth(i) - 1)[1]
                for i, text in enumerate(row)
            )
            self.table.setRowHeight(number, max(38, height))


def show(window, data, pair, index, selected):
    dialog = TranslationReview(window, data, pair, index, selected)
    dialog.open()
    return dialog
