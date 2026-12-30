"""A searchable bookmark tree. The only document operation here is goto(page)."""

from PySide6.QtCore import QAbstractItemModel, QModelIndex, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeView,
    QVBoxLayout,
)

from .theme import icon

GROUP_SIZE = 500


class Bookmarks(QAbstractItemModel):
    """Store links between flat pre-order positions, without widgets per bookmark."""

    def __init__(self, parent, items, count):
        super().__init__(parent)
        if len(items) > 100_000:
            raise ValueError("Too many bookmarks.")
        parents, positions, titles = [], [], []
        children = {}
        self.items = list(items)
        stack = [-1]
        for i, (depth, title, page) in enumerate(items):
            if (
                type(depth) is not int
                or not 0 <= depth < min(len(stack), 64)
                or not isinstance(title, str)
                or len(title) > 512
                or (page is not None and (type(page) is not int or not 0 <= page < count))
            ):
                raise ValueError("Invalid bookmark data.")
            parent_id = stack[depth]
            peers = children.setdefault(parent_id, [])
            parents.append(parent_id)
            positions.append(len(peers))
            titles.append(title.casefold())
            peers.append(i)
            stack[depth + 1 :] = [i]

        # Qt visits every visible sibling during layout, even with uniform
        # heights. Bound a single expansion without excluding search results.
        wide = [p for p, peers in children.items() if len(peers) > GROUP_SIZE]
        for parent_id in wide:
            peers = children[parent_id]
            groups = children[parent_id] = []
            for start in range(0, len(peers), GROUP_SIZE):
                block = peers[start : start + GROUP_SIZE]
                group = len(self.items)
                label = f"Entries {start + 1:,}–{start + len(block):,}"
                self.items.append([0, label, None])
                parents.append(parent_id)
                positions.append(len(groups))
                groups.append(group)
                children[group] = block
                for local, i in enumerate(block):
                    parents[i] = group
                    positions[i] = local
        self.parents, self.positions, self.titles = parents, positions, titles
        self.branches = children

    def columnCount(self, parent=QModelIndex()):
        return 2

    def rowCount(self, parent=QModelIndex()):
        if parent.column() > 0:
            return 0
        return len(self.branches.get(parent.internalId() - 1, ()))

    def at(self, i):
        if i < 0:
            return QModelIndex()
        return self.createIndex(self.positions[i], 0, i + 1)

    def index(self, row, column, parent=QModelIndex()):
        peers = self.branches.get(parent.internalId() - 1, ())
        if parent.column() > 0 or not (0 <= row < len(peers) and 0 <= column < 2):
            return QModelIndex()
        return self.createIndex(row, column, peers[row] + 1)

    def parent(self, index):
        return self.at(self.parents[index.internalId() - 1]) if index.isValid() else QModelIndex()

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return ("Title", "Page")[section]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            _, title, page = self.items[index.internalId() - 1]
            if index.column() == 0:
                return title
            return f"{page + 1:,}" if page is not None else "—"


class Outline(QDialog):
    def __init__(self, window, data):
        super().__init__(window)
        self.path = window.path
        self.revision = data["revision"]
        self.count = data["count"]
        try:
            self.model = Bookmarks(self, data["items"], self.count)
        except (KeyError, TypeError, ValueError):
            self.deleteLater()
            raise
        self.setWindowTitle("Bookmarks")
        self.resize(540, 510)
        self.setMinimumSize(390, 330)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        heading = QHBoxLayout()
        title = QLabel("Bookmarks")
        title.setObjectName("dialogHeading")
        heading.addWidget(title)
        heading.addStretch()
        self.status = QLabel()
        self.status.setObjectName("subtitle")
        heading.addWidget(self.status)
        layout.addLayout(heading)

        tools = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setMaxLength(200)
        self.search.setPlaceholderText("Find a bookmark")
        self.search.setAccessibleName("Find a bookmark")
        tools.addWidget(self.search, 1)
        self.matches = []
        self.position = 0
        self.previous, self.next = QPushButton(), QPushButton()
        for control, glyph, description, keys, step in (
            (self.previous, "arrow-up", "Previous match", "Shift+F3", -1),
            (self.next, "arrow-down", "Next match", "F3", 1),
        ):
            control.setIcon(icon(glyph, "#e2e8ed" if window.dark else "#23364a"))
            control.setAutoDefault(False)
            control.setAccessibleName(description)
            control.setToolTip(f"{description} ({keys})")
            control.clicked.connect(lambda checked=False, delta=step: self.advance(delta))
            QShortcut(QKeySequence(keys), self, activated=control.click)
            tools.addWidget(control)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.focus_search)
        layout.addLayout(tools)

        self.tree = QTreeView()
        self.tree.setAccessibleName("Document bookmarks")
        self.tree.setModel(self.model)
        self.tree.setUniformRowHeights(True)
        levels = max(row[0] for row in self.model.items) + 1
        self.tree.setIndentation(min(16, max(4, 256 // levels)))
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.tree.setColumnWidth(1, self.fontMetrics().horizontalAdvance("1,000,000") + 20)
        edge = "#394954" if window.dark else "#d9e1e8"
        self.tree.setStyleSheet(
            "QTreeView {selection-background-color:#08796f;selection-color:white;"
            f"border:1px solid {edge};}} QTreeView::item {{padding:5px 6px;}}"
            "QTreeView:focus {border:1px solid #18ac9d;}"
        )
        layout.addWidget(self.tree, 1)
        self.hint = QLabel()
        self.hint.setObjectName("subtitle")
        self.hint.setWordWrap(True)
        self.hint.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.hint)
        if data["warnings"]:
            note = QLabel()
            note.setTextFormat(Qt.TextFormat.PlainText)
            note.setWordWrap(True)
            note.setText(" ".join(data["warnings"]))
            layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.go = buttons.addButton("Go to page", QDialogButtonBox.ButtonRole.AcceptRole)
        self.go.setDefault(True)
        self.go.setObjectName("primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.tree.selectionModel().currentChanged.connect(self.selected)
        self.tree.activated.connect(self.activate)
        self.search.textChanged.connect(self.find)
        current_page = window.index
        self.initial = max(
            (
                (page, i)
                for i, (_, _, page) in enumerate(self.model.items)
                if page is not None and page <= current_page
            ),
            default=(0, 0),
        )[1]
        self.find("")
        self.search.setFocus()

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def find(self, text):
        query = text.strip().casefold()
        self.matches = (
            [i for i, title in enumerate(self.model.titles) if query in title] if query else []
        )
        self.previous.setEnabled(len(self.matches) > 1)
        self.next.setEnabled(len(self.matches) > 1)
        self.position = 0
        if self.matches:
            self.advance(0)
        elif query:
            self.tree.setCurrentIndex(QModelIndex())
            self.status.setText("No matches")
        else:
            self.tree.setCurrentIndex(self.model.at(self.initial))
            self.status.setText(f"{len(self.model.titles):,} total")

    def advance(self, step):
        if self.matches:
            self.position = (self.position + step) % len(self.matches)
            self.tree.setCurrentIndex(self.model.at(self.matches[self.position]))
            self.status.setText(f"{self.position + 1:,} of {len(self.matches):,} matches")

    def selected(self, index):
        if not index.isValid():
            self.go.setEnabled(False)
            self.hint.setText("Try another title or clear the search.")
            return
        i = index.internalId() - 1
        if self.matches and self.matches[self.position] != i:
            self.status.setText(f"{len(self.matches):,} matches")
        page = self.model.items[i][2]
        self.go.setEnabled(page is not None)
        if i >= len(self.model.titles):
            self.hint.setText("Expand this group to browse its bookmarks.")
        elif page is None:
            self.hint.setText("No local page for this entry. External actions are blocked.")
        else:
            self.hint.setText(
                f"Page {page + 1:,} of {self.count:,}   ·   Enter to go   ·   F3 to find next"
            )

    def activate(self, index):
        if not index.isValid():
            return
        if self.go.isEnabled():
            self.accept()
        else:
            row = index.siblingAtColumn(0)
            self.tree.setExpanded(row, not self.tree.isExpanded(row))

    def accept(self):
        index = self.tree.currentIndex()
        if not index.isValid() or not self.go.isEnabled():
            return
        page = self.model.items[index.internalId() - 1][2]
        window = self.parentWidget()
        if (
            window.path != self.path
            or self.revision != window.state.get("revision")
            or self.count != window.state.get("count")
            or page is None
            or not 0 <= page < self.count
        ):
            self.reject()
            window.notify("The document changed. Reopen Bookmarks.")
            return
        super().accept()
        window.goto(page)


def show(window, data):
    """Open on demand without starting a nested Qt event loop."""
    try:
        if not data["items"]:
            window.notify(" ".join(data["warnings"]) or "This PDF has no bookmarks.")
            return None
        dialog = Outline(window, data)
    except (KeyError, TypeError, ValueError):
        window.notify("The bookmark data could not be read safely.")
        return None
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.open()
    window.notify(f"{len(data['items']):,} bookmarks")
    return dialog
