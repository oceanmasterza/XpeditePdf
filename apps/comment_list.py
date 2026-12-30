"""Browse the ordered marks in a single verified document revision."""

from bisect import bisect_left

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from .review_marks import KINDS, PART_SIZE
from .search_pages import PageList, label

_COLUMNS = ("Page", "Type", "Comment")


def _literal(name):
    # Expose line breaks and direction overrides instead of letting metadata
    # rearrange the displayed name. Preserve normal multilingual text.
    return "".join(c if c.isprintable() and c != "\\" else ascii(c)[1:-1] for c in name)


def _match_offset(note, query):
    """Translate a case-folded match back to the original text without an index per character."""
    needle = query.strip().casefold()
    if not needle or len(note) <= PART_SIZE:
        return 0
    folded = note.casefold()
    position = folded.find(needle)
    if position <= 0 or len(folded) == len(note):
        return max(0, position)
    # For instance, ß becomes ss. Only walk individual characters in the hit block.
    for start in range(0, len(note), PART_SIZE):
        block = note[start : start + PART_SIZE]
        size = len(block.casefold())
        if position < size:
            for i, char in enumerate(block):
                position -= len(char.casefold())
                if position < 0:
                    return start + i
        position -= size
    return 0


class Comments(QAbstractTableModel):
    """Keep original row numbers even when adjacent marks have identical text."""

    def __init__(self, rows, parent, *, authors=None):
        super().__init__(parent)
        self.rows = rows
        self.authors = authors if authors and any(name.strip() for name in authors) else None
        self.visible = range(len(rows))

    def filter(self, query, kind, commented, author=""):
        needle = query.strip().casefold()
        name = author.strip().casefold() if self.authors else ""
        visible = range(len(self.rows))
        if needle or kind or commented or name:
            visible = [
                i
                for i, (_, key, note) in enumerate(self.rows)
                if (not kind or key == kind)
                and (not commented or note.strip())
                and (not name or name in self.authors[i].casefold())
                and (not needle or needle in note.casefold())
            ]
        self.beginResetModel()
        self.visible = visible
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.visible)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(_COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if (
            role == Qt.ItemDataRole.DisplayRole
            and orientation == Qt.Orientation.Horizontal
            and 0 <= section < len(_COLUMNS)
        ):
            return _COLUMNS[section]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role not in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.AccessibleTextRole,
        ):
            return None
        page, kind, note = self.rows[self.visible[index.row()]]
        if index.column() == 0:
            return f"{page + 1:,}"
        if index.column() == 1:
            return KINDS[kind]
        excerpt = " ".join(note[:160].split())
        return (excerpt + ("…" if len(note) > 160 else "")) or "No comment"


class CommentList(QDialog):
    def __init__(self, window, rows, open_mark, *, authors=None):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Comments and marks")
        screen = self.screen().availableGeometry()
        self.resize(min(780, screen.width() - 32), min(560, screen.height() - 52))
        self.open_mark = open_mark
        self.model = Comments(rows, self, authors=authors)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(6 if self.model.authors else 8)
        head = QHBoxLayout()
        head.addWidget(label("Comments and marks", "dialogHeading"), 1)
        self.summary = label("")
        head.addWidget(self.summary)
        layout.addLayout(head)
        self.author_notice = label(
            "Author names could not be read. Showing marks from all authors."
        )
        self.author_notice.setWordWrap(True)
        self.author_notice.hide()
        layout.addWidget(self.author_notice)

        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("Filter comments…")
        self.search.setAccessibleName("Filter comment text")
        self.search.setToolTip("Find text in comments   Ctrl+F")
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.search.setFocus)
        filters.addWidget(self.search, 1)
        self.kind = QComboBox()
        self.kind.setAccessibleName("Mark type")
        self.kind.addItem("All types")
        for key, name in KINDS.items():
            self.kind.addItem(name, key)
        filters.addWidget(self.kind)
        self.commented = QCheckBox("With comments only")
        self.commented.setStyleSheet(
            "QCheckBox::indicator:unchecked {border:1px solid #8196a8; border-radius:2px;}"
        )
        filters.addWidget(self.commented)
        layout.addLayout(filters)

        self.table = table = PageList()
        table.setAccessibleName("Document marks")
        table.setAccessibleDescription("Use arrow keys to review comments. Enter opens the mark.")
        table.setTabKeyNavigation(False)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.setModel(self.model)
        table.verticalHeader().hide()
        table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        table.setStyleSheet("QTableView:focus {border:1px solid #18ac9d;}")
        table.ensurePolished()
        metrics = table.fontMetrics()
        table.verticalHeader().setDefaultSectionSize(max(30, metrics.height() + 10))
        columns = table.horizontalHeader()
        columns.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        columns.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        columns.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        last = rows[-1][0] + 1 if rows else 0
        columns.resizeSection(0, max(60, metrics.horizontalAdvance(f"{last:,}") + 22))
        columns.resizeSection(1, max(metrics.horizontalAdvance(s) for s in KINDS.values()) + 38)
        layout.addWidget(table, 3)

        self.detail = label("")
        layout.addWidget(self.detail)
        byline = QHBoxLayout()
        self.author_label = label("Unverified author")
        self.byline = QLineEdit()
        self.byline.setReadOnly(True)
        self.byline.setPlaceholderText("Not provided")
        self.byline.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.byline.setAccessibleName("Unverified author")
        self.byline.setStyleSheet("QLineEdit {border:none; padding:0; background:transparent;}")
        byline.addWidget(self.author_label)
        byline.addWidget(self.byline, 1)
        layout.addLayout(byline)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setTabChangesFocus(True)
        self.preview.setAccessibleName("Comment preview")
        self.preview.setStyleSheet("QPlainTextEdit:focus {border:1px solid #18ac9d;}")
        layout.addWidget(self.preview, 1)

        actions = QHBoxLayout()
        self.export = QPushButton("Save list…")
        self.export.setAutoDefault(False)
        self.export.setAccessibleName("Save filtered comments as JSON")
        self.export.setToolTip("Save all matching marks with full comment text to a new JSON file")
        actions.addWidget(self.export)
        actions.addStretch()
        self.go = QPushButton("Open mark")
        self.go.setObjectName("primary")
        self.go.setAutoDefault(False)
        self.go.clicked.connect(self.accept)
        actions.addWidget(self.go)
        self.dismiss = QPushButton("Close")
        self.dismiss.setAutoDefault(False)
        self.dismiss.clicked.connect(self.reject)
        actions.addWidget(self.dismiss)
        layout.addLayout(actions)

        # Append to the tab chain to preserve the existing keyboard route to Save list.
        self.author = QLineEdit()
        self.author.setClearButtonEnabled(True)
        self.author.setPlaceholderText("Author…")
        self.author.setAccessibleName("Filter by unverified author")
        self.author.setToolTip("Filter by author recorded in the PDF   Alt+A")
        filters.insertWidget(1, self.author, 1)
        self.author.setVisible(self.model.authors is not None)
        if self.model.authors:
            QShortcut(QKeySequence("Alt+A"), self, activated=self.author.setFocus)
        self.author.textChanged.connect(self.refresh)
        self.author.returnPressed.connect(table.setFocus)
        self.search.textChanged.connect(self.refresh)
        self.kind.currentIndexChanged.connect(self.refresh)
        self.commented.toggled.connect(self.refresh)
        table.selectionModel().currentRowChanged.connect(self.choose)
        table.activated.connect(self.accept)
        self.search.returnPressed.connect(table.setFocus)
        self.refresh()
        self.search.setFocus()

    def selected(self):
        index = self.table.currentIndex()
        if index.isValid():
            return self.model.visible[index.row()]

    def refresh(self):
        previous = self.selected()
        self.model.filter(
            self.search.text(),
            self.kind.currentData(),
            self.commented.isChecked(),
            self.author.text(),
        )
        count = self.model.rowCount()
        self.summary.setText(f"{count:,} of {len(self.model.rows):,}")
        self.export.setEnabled(bool(count))
        if count:
            pos = bisect_left(self.model.visible, previous or 0)
            if pos == count or self.model.visible[pos] != previous:
                pos = 0
            self.table.setCurrentIndex(self.model.index(pos, 0))
        else:
            self.choose()

    def choose(self):
        current = self.selected()
        self.go.setEnabled(current is not None)
        show_author = current is not None and self.model.authors is not None
        self.author_label.setVisible(show_author)
        self.byline.setVisible(show_author)
        self.byline.setText(_literal(self.model.authors[current]) if show_author else "")
        self.byline.setCursorPosition(0)
        if current is None:
            self.detail.setText("No matching marks." if self.model.rows else "No marks found.")
            self.preview.clear()
            self.preview.setPlaceholderText("")
            return
        page, kind, note = self.model.rows[current]
        detail = f"{KINDS[kind]}   ·   Page {page + 1:,}"
        self.match_offset = _match_offset(note, self.search.text())
        start = max(0, min(self.match_offset - 120, len(note) - PART_SIZE))
        if len(note) > PART_SIZE:
            detail += f"   ·   Characters {start + 1:,}–{start + PART_SIZE:,} of {len(note):,}"
        self.detail.setText(detail)
        self.preview.setPlaceholderText("No comment")
        self.preview.setPlainText(note[start : start + PART_SIZE] if note.strip() else "")

    def accept(self):
        current = self.selected()
        if current is None or self.open_mark is None or not self.isVisible():
            return
        callback, self.open_mark = self.open_mark, None
        super().accept()
        callback(current)
