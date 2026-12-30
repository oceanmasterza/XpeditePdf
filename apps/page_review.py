"""Review possible blanks and repeats without changing the PDF."""

from dataclasses import dataclass, field
from time import monotonic_ns
from weakref import ref

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)
from shiboken6 import isValid

from core.review_rows import MAX_ROWS

from .review_rows import PreparedReview, ReviewRows
from .search_pages import PageList, label

FINDINGS = {"empty": "No page content", "white": "White scan", "repeat": "Possible repeat"}
CACHE_BYTES = 16 << 20
DISPLAY = Qt.ItemDataRole.DisplayRole


def _identity(win):
    return win.path, win.open_generation, win.model.epoch, win.state["count"], win.state["revision"]


def _allowed(win, *, background=False):
    return (
        win.editor
        and win.path
        and win.ready
        and not (win.busy or win.print_job or win.presentation)
        and not (win.bridge.stopping or win.bridge.dead)
        and not win.state.get("reason")
        and win.state.get("can_copy") is True
        and (background or not win.workspace or win.workspace.current() is win)
    )


@dataclass
class Report:
    identity: tuple
    rows: ReviewRows
    skipped: int
    extra: int
    selected: int = 0
    used: int = field(default_factory=monotonic_ns)

    @classmethod
    def read(cls, identity, data):
        total, revision = identity[-2:]
        if not isinstance(data, PreparedReview) or (total, revision) != (data.total, data.revision):
            raise ValueError
        return cls(identity, data.rows, data.skipped, data.extra)

    def summary(self):
        total = self.identity[-2]
        found = len(self.rows) + self.extra
        amount = "1 page to review" if found == 1 else f"{found:,} pages to review"
        if not found:
            amount = "No candidates found" if total > self.skipped else "No pages assessed"
        return f"{amount}    ·    {total - self.skipped:,} checked    ·    {self.skipped:,} skipped"


def _trim(win):
    """Keep the current comparison, evict older tables within the same window."""
    if not win.workspace:
        return
    remaining = CACHE_BYTES
    candidates = []
    for doc in win.workspace.documents():
        if doc.page_report is None:
            continue
        if doc.review_dialog is not None:
            remaining -= len(doc.page_report.rows.content)
        else:
            candidates.append(doc)
    for doc in sorted(candidates, key=lambda d: d.page_report.used, reverse=True):
        size = len(doc.page_report.rows.content)
        if size > remaining:
            doc.page_report = None
        else:
            remaining -= size


def start(win):
    if not _allowed(win) or win.review_dialog is not None:
        return
    identity = _identity(win)

    def show(expected):
        if not _allowed(win) or win.review_dialog is not None or identity != _identity(win):
            return
        report = expected()
        if report is None or report is not win.page_report:
            win.notify("Page review expired. Run the check again.")
            return
        report.used = monotonic_ns()
        win.notify(report.summary())
        win.navigation.pause()
        win.review_dialog = Review(win, report)
        win.review_dialog.open()

    def received(data):
        if not _allowed(win, background=True) or identity != _identity(win):
            return
        try:
            win.page_report = Report.read(identity, data)
        except ValueError:
            win.notify("Incomplete page review. Please try again.")
            return
        # A hidden tab can wait indefinitely. Charge the rows now and
        # let the window evict them without a second owner in its queue.
        expected = ref(win.page_report)
        _trim(win)
        win.present(lambda: show(expected))

    if win.page_report and win.page_report.identity == identity:
        show(ref(win.page_report))
    else:
        win.page_report = None
        win.job("page_review", received, "Checking pages", revision=identity[-1])


class Findings(QAbstractTableModel):
    def __init__(self, rows, parent):
        super().__init__(parent)
        self.rows = rows

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 3

    def headerData(self, section, orientation, role=DISPLAY):
        if role == DISPLAY and orientation == Qt.Orientation.Horizontal and 0 <= section < 3:
            return ("Page", "Finding", "Earlier page")[section]

    def data(self, index, role=DISPLAY):
        if not index.isValid():
            return None
        if role in (DISPLAY, Qt.ItemDataRole.AccessibleTextRole):
            page, kind, first = self.rows[index.row()]
            return (f"{page + 1:,}", FINDINGS[kind], f"{first + 1:,}" if first >= 0 else "—")[
                index.column()
            ]


class Review(QDialog):
    def __init__(self, win, report):
        super().__init__(win)
        self.setWindowTitle("Review pages")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.owner = win
        self.report = report
        self.serial = 0
        screen = win.screen().availableGeometry()
        self.resize(
            min(856, screen.width() - 24), min(486 if report.rows else 190, screen.height() - 44)
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        self.summary = label(report.summary(), "dialogHeading")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        hint = "Review before removing anything. Hidden text and fine details can differ."
        if report.extra:
            hint += f" Showing the first {MAX_ROWS:,} results. {report.extra:,} omitted."
        if report.skipped:
            hint += " Some pages were too complex or could not be checked."
        if not report.rows:
            hint = "This check can miss noisy scans and pages that look alike."
            if report.skipped:
                hint += " Some pages were too complex or could not be checked."
        description = label(hint)
        description.setWordWrap(True)
        layout.addWidget(description)
        self.pause = QTimer(self)
        self.pause.setSingleShot(True)
        self.pause.timeout.connect(self.preview)
        if report.rows:
            self.create_views(layout)
        actions = QHBoxLayout()
        self.position = label("")
        actions.addWidget(self.position, 1)
        if report.rows:
            self.go = QPushButton("Go to page")
            self.go.setObjectName("primary")
            self.go.setDefault(True)
            self.go.clicked.connect(self.accept)
            actions.addWidget(self.go)
            self.earlier = QPushButton("Go to earlier page")
            self.earlier.clicked.connect(lambda: self.visit(True))
            actions.addWidget(self.earlier)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        layout.addLayout(actions)
        win.model.modelReset.connect(self.reject)
        if report.rows:
            self.table.setCurrentIndex(self.model.index(report.selected, 0))
            self.table.setFocus()
        else:
            close.setFocus()

    def create_views(self, layout):
        body = QHBoxLayout()
        body.setSpacing(10)
        self.table = PageList()
        self.table.setAccessibleName("Pages to review")
        self.table.setAccessibleDescription(
            "Use the arrows to compare pages. Enter opens the selected page."
        )
        self.table.setTabKeyNavigation(False)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setStyleSheet("QTableView:focus {border:1px solid #18ac9d;}")
        self.model = Findings(self.report.rows, self)
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.table.verticalHeader().setDefaultSectionSize(34)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.ensurePolished()
        page_width = max(
            64, self.table.fontMetrics().horizontalAdvance(f"{self.report.identity[-2]:,}") + 28
        )
        header.resizeSection(0, page_width)
        header.resizeSection(2, max(106, page_width))
        self.table.setMinimumWidth(page_width + max(106, page_width) + 166)
        body.addWidget(self.table, 5)
        previews = QHBoxLayout()
        previews.setSpacing(10)
        body.addLayout(previews, 6)
        self.panels = []
        self.captions = []
        paper = "#121920" if self.owner.dark else "#e5eaef"
        for _ in range(2):
            panel = QVBoxLayout()
            caption = label("")
            caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
            panel.addWidget(caption)
            preview = QLabel()
            preview.setMinimumSize(120, 150)
            preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
            preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            preview.setStyleSheet(f"background:{paper}; border-radius:5px;")
            panel.addWidget(preview, 1)
            self.panels.append(preview)
            self.captions.append(caption)
            previews.addLayout(panel)
        layout.addLayout(body, 1)
        self.table.selectionModel().currentRowChanged.connect(self.choose)
        self.table.doubleClicked.connect(self.accept)

    def choose(self, index):
        if not index.isValid():
            return
        self.serial += 1
        self.report.selected = index.row()
        page, _, first = self.report.rows[index.row()]
        self.position.setText(f"Result {index.row() + 1:,} of {len(self.report.rows):,}")
        self.earlier.setEnabled(first >= 0)
        for pos, number in enumerate((page, first)):
            frame, caption = self.panels[pos], self.captions[pos]
            frame.setVisible(number >= 0)
            caption.setVisible(number >= 0)
            title = f"{'Earlier page' if pos else 'Page'} {number + 1:,}" if number >= 0 else ""
            caption.setText(title)
            frame.setAccessibleName(title + " preview")
            frame.setText("Loading…")
        self.pause.start(90)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.report.rows:
            self.pause.start(90)

    def current(self):
        win = self.owner
        return (
            win.review_dialog is self
            and self.isVisible()
            and _allowed(win)
            and self.report.identity == _identity(win)
            and win.page_report is self.report
        )

    def preview(self, pos=0):
        if not self.current():
            return
        page, _, first = self.report.rows[self.report.selected]
        index = page if not pos else first
        frame = self.panels[pos]
        dpr = frame.devicePixelRatioF()
        # Odd viewport widths can give one panel an extra pixel. Keep both
        # pages at exactly the same scale so one-pixel offsets are meaningful.
        targets = self.panels if first >= 0 else [frame]
        width = max(1, min(1200, round((min(p.width() for p in targets) - 16) * dpr)))
        height = max(1, min(1200, round((min(p.height() for p in targets) - 16) * dpr)))
        self.serial += 1
        serial = self.serial
        revision = self.report.identity[-1]

        def display(data):
            if not isValid(self) or serial != self.serial or not self.current():
                return
            image = data.get("image") if isinstance(data, dict) else None
            if (
                isinstance(image, QImage)
                and not image.isNull()
                and image.width() <= width
                and image.height() <= height
                and type(data.get("index")) is int
                and data["index"] == index
                and type(data.get("revision")) is int
                and data["revision"] == revision
            ):
                pixmap = QPixmap.fromImage(image)
                pixmap.setDevicePixelRatio(dpr)
                frame.setPixmap(pixmap)
            else:
                frame.setText("Preview unavailable")
            # The bridge keeps a single pending slide request per document.
            if pos == 0 and first >= 0:
                self.preview(1)

        self.owner.bridge.submit(
            "slide", display, index=index, revision=revision, width=width, height=height
        )

    def accept(self):
        self.visit(False)

    def visit(self, earlier):
        if not self.current() or not self.report.rows:
            self.reject()
            return
        page, _, first = self.report.rows[self.report.selected]
        target = first if earlier else page
        if target >= 0:
            win = self.owner
            super().accept()
            if isValid(win) and _allowed(win) and self.report.identity == _identity(win):
                win.goto(target)

    def done(self, result):
        win = self.owner
        if win.review_dialog is not self:
            return
        win.review_dialog = None
        self.pause.stop()
        self.serial += 1
        win.bridge.queue.pop(("slide",), None)
        win.model.modelReset.disconnect(self.reject)
        super().done(result)
        # A revision resets the model before the new page has a render key.
        if isValid(win) and win.key is not None:
            win.navigation.resume()
