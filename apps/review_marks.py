"""Browse visible page marks and edit one current-session comment at a time."""

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRectF, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QListView,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.markup import check_comment

from .mark_draft import DraftDialog
from .marks import Comment
from .text_choice import label
from .theme import icon

PART_SIZE = 4096

KINDS = {
    "Highlight": "Highlight",
    "StrikeOut": "Strikethrough",
    "Underline": "Underline",
    "Squiggly": "Wavy underline",
    "Text": "Note",
    "Ink": "Drawing",
}


def target(window):
    if (
        not window.path
        or not window.ready
        or window.busy
        or window.bridge.dead
        or not window.state.get("can_copy", True)
    ):
        return None
    return window.bridge, window.path, window.model.epoch, window.state["revision"], window.index


def verified(data):
    if not isinstance(data, dict) or not isinstance(data.get("marks"), list):
        raise ValueError
    seen = set()
    for mark in data["marks"]:
        if not isinstance(mark, dict) or not isinstance(mark.get("comment"), str):
            raise ValueError
        if not isinstance(mark.get("kind"), str) or mark["kind"] not in KINDS:
            raise ValueError
        identifier = mark.get("identifier")
        if identifier is not None:
            if not isinstance(identifier, str) or not identifier.strip() or identifier in seen:
                raise ValueError
            seen.add(identifier)
            check_comment(mark["comment"])
    return data["marks"]


class MarkList(QAbstractListModel):
    def __init__(self, items, parent):
        super().__init__(parent)
        self.items = items

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role):
        if not index.isValid() or role not in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.AccessibleTextRole,
        ):
            return None
        row = index.row()
        item = self.items[row]
        note = item["comment"]
        excerpt = " ".join(note[:120].split()) + ("…" if len(note) > 120 else "")
        return f"{row + 1:,}. {KINDS[item['kind']]}   ·   {excerpt or 'No comment'}"


def coordinates(values, length):
    return (
        isinstance(values, (list, tuple))
        and len(values) == length
        and all(type(n) in (int, float) and -1e12 <= n <= 1e12 for n in values)
    )


class MarkPreview(QWidget):
    """Fit the canvas snapshot once per size. Mark bounds already include page rotation."""

    def __init__(self, window):
        super().__init__()
        self.setMinimumWidth(120)
        self.setMaximumWidth(240)
        self.setAccessibleName(f"Mark location on page {window.index + 1:,}")
        self.background = QColor("#121920" if window.dark else "#dde3e9")
        self.page = QRectF()
        self.area = QRectF()
        self.scaled = QImage()
        data = getattr(window.canvas, "data", None)
        if not isinstance(data, dict) or data.get("index", window.index) != window.index:
            return
        image = data.get("image")
        if not isinstance(image, QImage) or image.isNull() or not coordinates(data.get("size"), 2):
            return
        if min(data["size"]) >= 1e-6:
            self.page = QRectF(0, 0, *data["size"])
            self.image = image

    def locate(self, rect, name):
        self.area = QRectF()
        if self.page.isValid() and coordinates(rect, 4):
            x, y, right, bottom = rect
            if x < right and y < bottom:
                self.area = self.page.intersected(QRectF(x, y, right - x, bottom - y))
        self.setVisible(self.area.isValid())
        if not self.area.isValid():
            self.setAccessibleDescription("")
            return
        centre = self.area.center()
        self.setAccessibleDescription(
            f"{name}. Centre {centre.x() / self.page.width():.0%} from the left "
            f"and {centre.y() / self.page.height():.0%} from the top."
        )
        self.update()

    def paper(self):
        scale = min(
            (self.width() - 16) / self.page.width(), (self.height() - 16) / self.page.height()
        )
        paper = QRectF(0, 0, self.page.width() * scale, self.page.height() * scale)
        paper.moveCenter(QRectF(self.rect()).center())
        return paper

    def outline(self, paper):
        scale = paper.width() / self.page.width()
        box = QRectF(self.area.topLeft() * scale, self.area.size() * scale)
        return box.translated(paper.topLeft()).adjusted(-3, -3, 3, 3)

    def paintEvent(self, event):
        if not self.area.isValid():
            return
        paper = self.paper()
        size = (paper.size() * self.devicePixelRatioF()).toSize().expandedTo(QSize(1, 1))
        if self.scaled.size() != size:
            self.scaled = self.image.scaled(
                size,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.background)
        p.drawRoundedRect(self.rect(), 5, 5)
        p.drawImage(paper, self.scaled)
        box = self.outline(paper)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for colour, width in (("#ffffff", 4), ("#08796f", 2)):
            p.setPen(QPen(QColor(colour), width))
            p.drawRoundedRect(box, 2, 2)
        p.end()


class ReviewMarks(DraftDialog):
    def __init__(self, window, page, items, row=0):
        super().__init__(window)
        self.page = page
        self.row = -1
        self.dirty = self.closed = self.expired = False
        self.prompt = None
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Page comments")
        self.setMinimumSize(434, 398)
        area = window.screen().availableGeometry()
        self.resize(min(548, area.width() - 36), min(452, area.height() - 58))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.addWidget(label(f"Comments on page {window.index + 1:,}", "dialogHeading"), 1)
        count = len(items)
        header.addWidget(label(f"{count:,} {'mark' if count == 1 else 'marks'}", "subtitle"))
        self.jumps = []
        if window.state.get("count", 0) > 1:
            for title, glyph, key, step in (
                ("Previous", "chevron-left", "PgUp", -1),
                ("Next", "chevron-right", "PgDown", 1),
            ):
                jump = QPushButton()
                jump.setAutoDefault(False)
                jump.setObjectName("languageChoice")
                jump.setStyleSheet("QPushButton {padding:4px 7px;}")
                jump.setIcon(icon(glyph, "#e2e8ed" if window.dark else "#23364a", 16))
                jump.setAccessibleName(f"{title} page with comments")
                jump.setToolTip(f"{title} page with comments   Alt+{key}")
                jump.clicked.connect(lambda checked=False, direction=step: self.jump(direction))
                QShortcut(QKeySequence(f"Alt+{key}"), self, activated=jump.click)
                header.addWidget(jump)
                self.jumps.append((jump, step))
        layout.addLayout(header)

        self.model = MarkList(items, self)
        self.marks = QListView()
        self.marks.setAccessibleName("Marks on this page")
        self.marks.setAccessibleDescription("Use the arrow keys to review each mark and comment.")
        self.marks.setModel(self.model)
        self.marks.setUniformItemSizes(True)
        self.marks.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.marks.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.marks.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.marks.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.marks.setMinimumHeight(90)
        edge = "#647a8a" if window.dark else "#a7b6c1"
        self.marks.setStyleSheet(
            f"QListView {{border:1px solid {edge}; border-radius:5px;}}"
            "QListView:focus {border-color:#18ac9d;}"
            "QListView::item {padding:6px;}"
            "QListView::item:selected {background:#08796f; color:white;}"
        )
        body = QHBoxLayout()
        self.preview = MarkPreview(window)
        body.addWidget(self.marks, 2)
        body.addWidget(self.preview, 1)
        layout.addLayout(body, 3)

        detail = QHBoxLayout()
        self.caption = label("")
        detail.addWidget(self.caption, 1)
        self.part = QSpinBox()
        self.part.setAccessibleName("Part of long read-only comment")
        self.part.setPrefix("Part ")
        self.part.setKeyboardTracking(False)
        self.part.valueChanged.connect(self.read_part)
        detail.addWidget(self.part)
        self.revert = QPushButton("Revert")
        self.revert.clicked.connect(self.load)
        detail.addWidget(self.revert)
        layout.addLayout(detail)
        self.comment = Comment()
        self.comment.setAccessibleName("Comment")
        self.comment.setTabChangesFocus(True)
        self.comment.setMinimumHeight(78)
        self.comment.setStyleSheet(
            f"QPlainTextEdit {{border:1px solid {edge}; border-radius:5px; padding:5px;}}"
            "QPlainTextEdit:focus {border-color:#18ac9d;}"
        )
        layout.addWidget(self.comment, 2)
        self.status = label("", "subtitle")
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.remove = QPushButton("Remove mark…")
        self.remove.clicked.connect(self.ask_remove)
        buttons.addWidget(self.remove)
        buttons.addStretch()
        self.go = QPushButton("Apply comment")
        self.go.setObjectName("primary")
        self.go.clicked.connect(self.accept)
        buttons.addWidget(self.go)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)
        self.setTabOrder(self.marks, self.comment)
        self.setTabOrder(self.comment, self.go)
        self.setTabOrder(self.go, self.revert)
        self.setTabOrder(self.revert, self.remove)
        self.marks.selectionModel().currentChanged.connect(self.select)
        self.comment.textChanged.connect(self.validate)
        self.comment.rejected.connect(self.validate)
        window.bridge.fatal.connect(self.expire)
        self.marks.setCurrentIndex(self.model.index(row))
        self.marks.setFocus()

    def select(self, index):
        if not index.isValid() or self.dirty or self.prompt is not None:
            with QSignalBlocker(self.marks.selectionModel()):
                self.marks.setCurrentIndex(self.model.index(self.row))
            return
        self.row = index.row()
        self.load()

    def load(self):
        if self.expired:
            return
        item = self.model.items[self.row]
        self.identifier = (
            item.get("identifier") if not self.parentWidget().state.get("reason") else None
        )
        self.original = item["comment"]
        status = "Editable this session" if self.identifier else "Read only"
        name = f"{self.row + 1:,}. {KINDS[item['kind']]}"
        self.caption.setText(f"{name}   ·   {status}")
        self.preview.locate(item.get("rect"), name)
        self.comment.setReadOnly(not self.identifier)
        self.comment.setPlaceholderText("Add a comment…" if self.identifier else "No comment")
        # Avoid laying out a single unbounded imported line in the UI thread.
        # Editable drafts always retain their complete original value.
        parts = 1 if self.identifier else max(1, (len(self.original) + PART_SIZE - 1) // PART_SIZE)
        with QSignalBlocker(self.part):
            self.part.setRange(1, parts)
            self.part.setSuffix(f" of {parts:,}")
            self.part.setValue(1)
            self.part.setVisible(parts > 1)
        self.read_part(1)
        self.validate()

    def read_part(self, number):
        start = (number - 1) * PART_SIZE
        with QSignalBlocker(self.comment):
            self.comment.setPlainText(
                self.original if self.identifier else self.original[start : start + PART_SIZE]
            )

    def validate(self, error=""):
        editable = bool(self.identifier)
        note = self.model.items[self.row]["kind"] == "Text"
        value = self.comment.value()
        self.dirty = editable and value != self.original
        if editable and not error:
            try:
                check_comment(value)
                if note and not value:
                    raise ValueError("Enter a note or revert to remove this mark.")
            except ValueError as problem:
                error = str(problem)
        self.marks.setEnabled(not self.dirty)
        for button, step in self.jumps:
            button.setEnabled(
                not self.dirty
                and not self.expired
                and 0 <= self.page[-1] + step < self.parentWidget().state["count"]
            )
        self.revert.setEnabled((self.dirty or bool(error)) and not self.expired)
        self.go.setEnabled(self.dirty and not error and not self.expired)
        self.remove.setEnabled(editable and not self.dirty and not self.expired)
        if self.expired:
            text = "This page is no longer available. Copy your draft before closing."
        elif error:
            text = error
        elif self.dirty:
            text = "Apply or revert this draft before choosing another mark."
        elif self.part.maximum() > 1:
            text = "Read only. Change Part to read the rest of this comment."
        elif editable and note:
            text = "Edit the note or choose Remove mark to delete it."
        elif editable and self.original:
            text = "Clear the comment and apply to keep only the mark."
        elif editable:
            text = "Add a comment, then choose Apply comment."
        else:
            text = "Only unique marks added in this session can be changed."
        self.status.setText(text)
        self.comment.setAccessibleDescription(text)

    def expire(self):
        if self.closed:
            return
        self.expired = True
        self.preview.hide()
        if self.prompt:
            self.prompt.reject()
        if self.dirty:
            self.comment.setReadOnly(True)
            self.validate()
        else:
            super().reject()

    def current(self):
        window = self.parentWidget()
        if self.closed or self.expired or not self.identifier:
            return False
        if self.page == target(window) and not window.state.get("reason"):
            return True
        self.expire()
        window.notify("The page changed. Open Page comments again.")
        return False

    def accept(self):
        if self.closed or self.prompt or not self.go.isEnabled() or not self.current():
            return
        self.validate()
        if self.go.isEnabled():
            self.finish("comment", comment=self.comment.value())

    def finish(self, action, **args):
        window = self.parentWidget()
        if action == "comment":
            self.submit(
                action,
                self.status,
                (self.revert, self.remove, self.marks),
                identifier=self.identifier,
                **args,
            )
        else:
            super().accept()
            window.edit(action, identifier=self.identifier, **args)

    def jump(self, direction):
        window = self.parentWidget()
        if self.dirty or self.pending or self.closed or self.expired or self.prompt:
            return
        if self.page != target(window):
            self.expire()
            return
        self.reject()
        window.find_marks(direction)

    def ask_remove(self):
        if not self.dirty and self.current():
            self.confirm(remove=True)

    def reject(self):
        if self.dirty and not self.pending:
            self.confirm(remove=False)
        else:
            super().reject()

    def confirm(self, remove):
        if self.prompt or self.closed:
            return
        name = "Remove mark" if remove else "Discard changes"
        box = self.prompt = QMessageBox(self)
        box.setWindowTitle(name)
        box.setTextFormat(Qt.TextFormat.PlainText)
        if remove:
            kind = KINDS[self.model.items[self.row]["kind"]].lower()
            box.setText(
                f"Remove mark {self.row + 1:,} ({kind}) and its comment from page {self.page[-1] + 1:,}?"
            )
        else:
            box.setText("Discard the changes to this comment and close?")
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        approve = box.addButton(name, QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)

        def answered():
            self.prompt = None
            box.deleteLater()
            if self.closed or box.clickedButton() != approve:
                return
            if not remove:
                super(ReviewMarks, self).reject()
            elif not self.dirty and self.current():
                self.finish("remove_mark")

        box.finished.connect(answered)
        box.open()


def find_page(window, direction):
    page = target(window)
    if page is None or window.print_job:
        return
    index = page[-1]
    count = window.state["count"]
    missing = (
        "No later pages with comments." if direction > 0 else "No earlier pages with comments."
    )
    if not 0 <= index + direction < count:
        window.notify(missing)
        return

    def found(data):
        if target(window) != page or window.print_job:
            window.notify("The page changed. Search for comments again.")
            return
        dest = data.get("index", False)
        if dest is None:
            window.notify(missing)
            return
        if type(dest) is not int or not 0 <= dest < count or (dest - index) * direction <= 0:
            window.notify("Could not verify the page with comments.")
            return

        def drawn():
            if target(window) == (*page[:-1], dest) and not window.print_job:
                start(window)

        window.goto(dest, after_draw=drawn)

    window.job("find_marks", found, "Looking for comments", index=index, direction=direction)


def note_at(items, point):
    # MuPDF bounds are already clipped and rotated into displayed page points.
    x, y = point
    for row in reversed(range(len(items))):
        item = items[row]
        rect = item.get("rect")
        if item["kind"] == "Text" and coordinates(rect, 4):
            left, top, right, bottom = rect
            if left <= x < right and top <= y < bottom:
                return row
    return None


def start(window, *, point=None, selection=None):
    page = target(window)
    if page is None:
        return

    def received(data):
        if page != target(window):
            window.notify("The page changed. Open Page comments again.")
            return
        try:
            items = verified(data)
        except ValueError:
            window.notify("The page comments could not be verified.")
            return
        row = 0
        if selection is not None:
            row, kind, comment, offset = selection
            if (
                not window.navigation.active()
                or window.print_job
                or not 0 <= row < len(items)
                or items[row]["kind"] != kind
                or items[row]["comment"] != comment
            ):
                window.notify("The selected mark changed. Open All comments again.")
                return
        elif point is not None:
            row = note_at(items, point)
            if row is None:
                window.notify("No visible sticky note here.")
                return
        elif not items:
            window.notify(f"No visible marks or comments on page {window.index + 1:,}.")
            return
        window.notify("Use Save copy to keep changes to comments.")
        dialog = ReviewMarks(window, page, items, row)
        if selection is not None:
            dialog.part.setValue(1 + offset // PART_SIZE)
        dialog.open()

    window.job("marks", received, "Reading comments", index=window.index)
