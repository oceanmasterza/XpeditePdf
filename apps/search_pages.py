"""Collect page numbers from search slices, then browse the completed result."""

from array import array
from bisect import bisect_left

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSize, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)
from shiboken6 import isValid

from .table_selection import RowTable


class PageMatches:
    """A single document revision and query. Retain no worker reply or hit boxes."""

    def __init__(self, window, query):
        self.query = query
        self.source = self.identity(window)
        self.total = window.state["count"]
        self.pages = array("I")
        self.offset = 0

    @staticmethod
    def identity(window):
        return window.path, window.model.epoch, window.state.get("revision")

    def current(self, window):
        return (
            not window.busy
            and not window.bridge.dead
            and self.source == self.identity(window)
            and self.total == window.state.get("count")
            and self.query == window.search.text().strip()
        )

    def extend(self, reply):
        if not isinstance(reply, dict):
            raise ValueError("Invalid search results.")
        values = reply.get("pages")
        limit = reply.get("resume", self.total)
        if (
            type(reply.get("total")) is not int
            or reply["total"] != self.total
            or not isinstance(values, list)
            or len(values) > 2048
            or type(limit) is not int
            or not self.offset <= limit <= self.total
            or ("resume" in reply and limit == self.offset)
        ):
            raise ValueError("Incomplete page search. Please try again.")
        previous = self.offset - 1
        for page in values:
            if type(page) is not int or not previous < page < limit:
                raise ValueError("Unexpected page order in search results.")
            previous = page
        self.pages.extend(values)
        self.offset = limit

    def show(self, window):
        if not self.current(window):
            window.notify("The document or search changed. Run Find pages again.")
        elif not self.pages:
            window.canvas.hits = []
            window.canvas.update()
            window.match_controls()
            window.notify("No matching pages. Scans may need OCR.")
            window.search.setFocus()
        else:
            dialog = FindPages(window, self)
            window.notify(dialog.summary.text())
            dialog.open()


class ResultModel(QAbstractTableModel):
    """Show an ordered suffix of the compact page array without slicing it."""

    def __init__(self, pages, current, parent):
        super().__init__(parent)
        self.pages = pages
        self.current = current
        self.first = 0

    def from_page(self, number):
        self.beginResetModel()
        self.first = bisect_left(self.pages, number)
        self.endResetModel()

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 1

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.pages) - self.first

    def data(self, index, role):
        if not index.isValid():
            return None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            page = self.pages[self.first + index.row()]
            suffix = "   ·   current" if page == self.current else ""
            return f"Page {page + 1:,}{suffix}"
        return None


def label(text, name="subtitle"):
    item = QLabel()
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(name)
    item.setText(text)
    return item


class PageList(RowTable):
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Home, Qt.Key.Key_End):
            row = 0 if event.key() == Qt.Key.Key_Home else self.model().rowCount() - 1
            self.setCurrentIndex(self.model().index(row, 0))
        else:
            super().keyPressEvent(event)


class FindPages(QDialog):
    def __init__(self, window, matches):
        super().__init__(window)
        self.setWindowTitle("Matching pages")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(508, 424)
        self.matches = matches
        self.target = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        count = len(matches.pages)
        self.summary = label(
            f"{count:,} matching {'page' if count == 1 else 'pages'}", "dialogHeading"
        )
        head = QHBoxLayout()
        head.addWidget(self.summary, 1)
        self.start = QLineEdit()
        self.start.setFixedWidth(143)
        self.start.setPlaceholderText("From page…")
        self.start.setMaxLength(10)
        self.start.setAccessibleName("First page to include")
        self.start.setClearButtonEnabled(True)
        self.start.setToolTip("Show matching pages from this number   Ctrl+G")
        QShortcut(QKeySequence("Ctrl+G"), self, activated=self.start.setFocus)
        head.addWidget(self.start)
        layout.addLayout(head)
        query = self.fontMetrics().elidedText(matches.query, Qt.TextElideMode.ElideMiddle, 408)
        self.query = label(f"“{query}”")
        self.query.setAccessibleName(matches.query)
        layout.addWidget(self.query)

        body = QHBoxLayout()
        self.results = PageList()
        self.results.setAccessibleName("Matching pages")
        self.results.setAccessibleDescription("Choose a page and press Enter to see its matches.")
        self.results.setTabKeyNavigation(False)
        self.results.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.results.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.results.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.results.setShowGrid(False)
        self.results.horizontalHeader().hide()
        self.results.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.results.verticalHeader().hide()
        self.results.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.results.verticalHeader().setDefaultSectionSize(33)
        self.results.setStyleSheet("QTableView:focus {border:1px solid #18ac9d;}")
        self.model = ResultModel(matches.pages, window.index, self)
        self.results.setModel(self.model)
        body.addWidget(self.results, 1)
        detail = QVBoxLayout()
        self.preview = label("")
        self.preview.setAccessibleName("Selected page preview")
        self.preview.setMinimumSize(180, 194)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        paper = "#121920" if window.dark else "#e5eaef"
        self.preview.setStyleSheet(f"background:{paper}; border-radius:5px;")
        detail.addWidget(self.preview, 1)
        self.caption = label("")
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        detail.addWidget(self.caption)
        body.addLayout(detail, 1)
        layout.addLayout(body, 1)

        actions = QHBoxLayout()
        self.position = label("")
        actions.addWidget(self.position, 1)
        self.go = QPushButton("Go to page")
        self.go.setObjectName("primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self.accept)
        actions.addWidget(self.go)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reject)
        actions.addWidget(self.cancel)
        layout.addLayout(actions)

        self.pause = QTimer(self)
        self.pause.setSingleShot(True)
        self.pause.timeout.connect(self.load_preview)
        self.preview_timeout = QTimer(self)
        self.preview_timeout.setSingleShot(True)
        self.preview_timeout.timeout.connect(self.preview_unavailable)
        window.model.dataChanged.connect(self.thumbnail_changed)
        window.model.modelReset.connect(self.reject)
        window.search.textChanged.connect(self.reject)
        window.bridge.fatal.connect(self.reject)
        self.results.selectionModel().currentChanged.connect(self.selected)
        self.results.doubleClicked.connect(self.accept)
        self.start.textChanged.connect(self.filter)
        row = bisect_left(matches.pages, window.index)
        self.results.setCurrentIndex(self.model.index(row if row < count else 0, 0))
        self.results.setFocus()

    def filter(self):
        text = self.start.text().strip() or "1"
        number = int(text) if text.isdecimal() else 0
        valid = 1 <= number <= self.matches.total
        self.model.from_page(number - 1 if valid else self.matches.total)
        if self.model.rowCount():
            self.results.setCurrentIndex(self.model.index(0, 0))
            return
        self.target = None
        self.pause.stop()
        self.preview_timeout.stop()
        self.go.setEnabled(False)
        self.position.clear()
        self.caption.clear()
        self.preview.setText(
            "No later matching pages."
            if valid
            else f"Enter a page from 1 to {self.matches.total:,}."
        )

    def selected(self, index):
        if not index.isValid():
            return
        row = self.model.first + index.row()
        self.target = self.matches.pages[row]
        self.go.setEnabled(True)
        self.position.setText(f"Result {row + 1:,} of {len(self.matches.pages):,}")
        self.caption.setText(f"Page {self.target + 1:,} of {self.matches.total:,}")
        self.preview.setText("Preparing preview…")
        self.pause.start(120)
        self.preview_timeout.start(2400)

    def preview_unavailable(self):
        self.pause.stop()
        self.preview.setText("Preview unavailable")

    def load_preview(self):
        window = self.parentWidget()
        if self.target is None or not self.matches.current(window):
            return
        # Share the bounded thumbnail cache with the sidebar. Wait for
        # foreground painting to finish instead of queuing speculative work.
        model = window.model
        if self.target not in model.cache and (model.suspended or window.bridge.current):
            self.pause.start(120)
            return
        picture = model.data(model.index(self.target), Qt.ItemDataRole.DecorationRole)
        if picture:
            self.preview_timeout.stop()
            self.preview.setPixmap(picture.pixmap(QSize(136, 180)))
        else:
            self.preview.setText("Loading preview…")

    def thumbnail_changed(self, first, last):
        if self.target is not None and first.row() <= self.target <= last.row():
            self.load_preview()

    def accept(self):
        if not self.isVisible() or self.target is None or not self.go.isEnabled():
            return
        window = self.parentWidget()
        if not self.matches.current(window):
            self.reject()
            window.notify("The document or search changed. Run Find pages again.")
            return
        target = self.target
        super().accept()
        window.find(1, exact=target)

    def done(self, result):
        window = self.parentWidget()
        active = self.isActiveWindow()
        self.target = None
        self.pause.stop()
        self.preview_timeout.stop()
        super().done(result)
        if not isValid(window) or not window.isVisible() or not self.matches.current(window):
            return
        if result == QDialog.DialogCode.Rejected:
            window.search.setFocus()
        # Some Qt backends remember the search field but leave the application
        # with no active window. Restore only this dialog's visible owner.
        host = window.window()
        if (
            active
            and not host.isMinimized()
            and QApplication.applicationState() == Qt.ApplicationState.ApplicationActive
            and not QApplication.activeWindow()
            and not QApplication.activeModalWidget()
            and not QApplication.activePopupWidget()
        ):
            host.activateWindow()
