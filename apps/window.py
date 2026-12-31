"""Both executables enter this window. Switching modes has no I/O side effects."""

import sys
import time
from collections import OrderedDict, deque
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIntValidator, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .bridge import Bridge, VisibleFrame
from .navigation import Navigation, reading_options
from .theme import button, icon, row, style
from .view import Paper, Sidebar, Thumbnails

EXPORT_FORMATS = (
    "PDF",
    "PNG",
    "JPEG",
    "TIFF",
    "TXT",
    "JSON",
    "DOCX",
    "XLSX",
    "CSV",
    "WebP",
    "MD",
    "SVG",
    "PPTX",
    "ODS",
    "ODT",
    "ODP",
    "EPUB",
    "HTML",
)


def label(text, key):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(key)
    return widget


class StatusText(QLabel):
    """Keep full feedback available as the actions and viewport change width."""

    def show_message(self, text):
        self.setText(text)
        self.setAccessibleName(text)
        if "<" in text:
            from html import escape

            self.setToolTip("<p>" + escape(text) + "</p>")
        else:
            self.setToolTip(text)

    def visible_text(self):
        return self.fontMetrics().elidedText(
            " ".join(self.text().splitlines()),
            Qt.TextElideMode.ElideRight,
            self.contentsRect().width(),
        )

    def paintEvent(self, event):
        # Only shorten the painted line. Assistive technology and UI
        # Automation should still see the complete, stable status.
        with QPainter(self) as painter:
            painter.setPen(self.palette().color(self.foregroundRole()))
            painter.drawText(self.contentsRect(), self.alignment(), self.visible_text())


class FileTitle(QLabel):
    """Use the space left by the header actions without clipping the extension."""

    name = ""

    def show_name(self, name):
        self.name = name
        metrics = self.fontMetrics()
        suffix_width = metrics.horizontalAdvance(name[-4:]) if name.lower().endswith(".pdf") else 0
        self.setMinimumWidth(max(50, suffix_width))
        width = self.width()
        text = metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, width)
        # Middle elision can leave only the last two letters in a tight header.
        if name.lower().endswith(".pdf") and not text.endswith(name[-4:]):
            suffix = name[-4:]
            room = width - suffix_width
            if room >= 0:
                prefix = metrics.elidedText(name[:-4], Qt.TextElideMode.ElideRight, room)
                text = (
                    prefix + suffix
                    if metrics.horizontalAdvance(prefix + suffix) <= width
                    else suffix
                )
        self.setText(text)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self.show_name(self.name)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.show_name(self.name)


class SearchField(QLineEdit):
    list_pages = Signal()

    def keyPressEvent(self, event):
        # A focus-scoped shortcut can miss the first key after closing a
        # modal dialog. Never let Ctrl+Enter fall through to plain Enter.
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if modifiers == Qt.KeyboardModifier.ControlModifier and event.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            event.accept()
            if not event.isAutoRepeat():
                self.list_pages.emit()
            return
        super().keyPressEvent(event)


class Window(QMainWindow):
    def __init__(self, editor=False, worker=None, *, in_workspace=False):
        super().__init__()
        self.setMinimumSize(900, 550)
        self.resize(1200, 850)
        self.setAcceptDrops(True)
        self.setWindowIcon(icon("file-text", "#0c9187", 48))
        self.workspace = None
        self.editor = editor
        self.dark = False
        self.night = False
        self.path = None
        self.open_generation = 0
        self.original_stamp = self.saved_position = None
        self.pending_history = None
        self.password_path = None
        self.state = {}
        self.form_review = None
        self.glossaries = {}
        self.index = 0
        self.zoom = 4 / 3
        self.minimum_zoom = 0.25
        self.busy = False
        self.cancelling = False
        self.searching = False
        self.stop_search = False
        self.orientation_request = None
        self.straighten_request = None
        self.ready = False
        self.print_job = None
        self.presentation = None
        self.page_report = self.review_dialog = None
        self.key = None
        self.ink_notice = None
        self.cache = OrderedDict()
        self.last_query = ""
        self.bridge = Bridge(worker) if worker is not None else Bridge()
        self.edit_dialog = None
        self.bridge.failed.connect(self.error)
        self.bridge.fatal.connect(self.error)
        self.bridge.paint_error.connect(self.notify)
        self.bridge.progress.connect(self.progress)
        self.bridge.pdf_activity.connect(self.pdf_activity)
        self.bridge.checkpoint_wait.connect(self.checkpoint_wait)
        self.model = Thumbnails(self.bridge)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)
        top, bar = row("top", 18, 10)
        layout.addWidget(top)
        self.brand = label("", "brand")
        bar.addWidget(self.brand)
        self.title = FileTitle()
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setObjectName("title")
        self.title.setMinimumWidth(50)
        bar.addWidget(self.title, 1)
        self.open_button = button(
            "folder-open", "Open", self.choose, "Open PDF   Ctrl+O", "headerButton"
        )
        self.create_button = button(
            "plus", "Create PDF…", self.create_pdf, "Create PDF   Ctrl+N", "headerButton"
        )
        self.save_button = button(
            "save", "Save copy", self.save_dialog, "Save a new PDF   Ctrl+Shift+S", "headerButton"
        )
        self.switch = button("pen-line", "Edit", self.toggle_editor, kind="primary")
        self.repair_button = button("files", "Repair PDF", self.review_repair, kind="primary")
        self.repair_button.setToolTip("Review recovered pages and save a separate copy")
        self.documents_menu = button(
            "files", "", self.show_documents, "Tabs and windows", "headerButton"
        )
        self.documents_menu.hide()
        self.theme = button("moon", "", self.toggle_theme, "Switch colour theme", "headerButton")
        self.print_button = button(
            "printer", "", self.print_dialog, "Print preview   Ctrl+P", "headerButton"
        )
        for widget in (
            self.open_button,
            self.create_button,
            self.save_button,
            self.print_button,
            self.documents_menu,
            self.theme,
            self.repair_button,
            self.switch,
        ):
            bar.addWidget(widget)

        self.tools, bar = row("tools", padding=6, spacing=2)
        layout.addWidget(self.tools)
        self.side = Sidebar(self.model)
        self.side.clicked.connect(self.goto)
        bar.addWidget(
            button(
                "panel-left",
                "",
                lambda: self.side.setVisible(not self.side.isVisible()),
                "Show or hide pages",
            )
        )
        self.prev = button("chevron-left", "", lambda: self.turn(-1), "Previous page   PgUp")
        self.bookmarks = button("book-open", "", self.outline, "Bookmarks   Ctrl+B")
        bar.addWidget(self.bookmarks)
        self.next = button("chevron-right", "", lambda: self.turn(1), "Next page   PgDown")
        bar.addWidget(self.prev)
        self.page = QLineEdit()
        self.page.setFixedWidth(88)
        self.page.setValidator(QIntValidator(1, 2147483647, self.page))
        self.page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page.setAccessibleName("Page number")
        self.page.editingFinished.connect(self.jump)
        bar.addWidget(self.page)
        self.count = label("", "count")
        bar.addWidget(self.count)
        bar.addWidget(self.next)
        bar.addStretch()
        bar.addWidget(button("minus", "", lambda: self.scale(-1), "Zoom out   Ctrl+-"))
        self.percent = QPushButton("100%")
        self.percent.setFixedWidth(60)
        self.percent.setObjectName("percent")
        self.percent.setToolTip("Zoom level, page width and selection")
        self.percent.setAccessibleDescription("Zoom level, page width and selection")
        self.percent.setCursor(Qt.CursorShape.PointingHandCursor)
        presets = QMenu(self.percent)
        presets.aboutToShow.connect(self.zoom_choices)
        self.percent.setMenu(presets)
        bar.addWidget(self.percent)
        bar.addWidget(button("plus", "", lambda: self.scale(1), "Zoom in   Ctrl++"))
        bar.addWidget(button("maximize", "", self.fit, "Fit page   Ctrl+0"))
        self.scroll_mode = button(
            "move-vertical", "", self.toggle_flow, "Continuous scrolling   Ctrl+2", checkable=True
        )
        bar.addWidget(self.scroll_mode)
        self.reading_colours = button(
            "contrast", "", self.toggle_night, "Night reading   Ctrl+Shift+I", checkable=True
        )
        bar.addWidget(self.reading_colours)
        bar.addStretch()
        self.highlight = button(
            "highlighter", "Highlight", self.mark, "Highlight selected text   Ctrl+H"
        )
        bar.addWidget(self.highlight)
        self.mark_text_button = button(
            "chevron-down",
            "",
            self.mark_text,
            "Mark selected text and add a comment   Ctrl+Shift+M",
        )
        bar.addWidget(self.mark_text_button)
        self.find_button = button("search", "Find", self.show_find, "Find text   Ctrl+F")
        bar.addWidget(self.find_button)
        self.undo = button("undo-2", "", lambda: self.edit("undo"), "Undo   Ctrl+Z")
        self.redo = button("redo-2", "", lambda: self.edit("redo"), "Redo   Ctrl+Y")
        bar.addWidget(self.undo)
        bar.addWidget(self.redo)
        self.translate = button("languages", "Translate", self.translation)
        bar.addWidget(self.translate)
        self.edit_tools, bar = row("editTools")
        layout.addWidget(self.edit_tools)
        self.rotate = button(
            "rotate-cw",
            "Rotate",
            lambda: self.edit("rotate", angle=90),
            "Rotate clockwise   Ctrl+R",
        )
        bar.addWidget(self.rotate)
        self.rotate_back = button(
            "rotate-ccw", "", lambda: self.edit("rotate", angle=-90), "Rotate anticlockwise"
        )
        bar.addWidget(self.rotate_back)
        self.pages_button = button("files", "Pages", self.pages)
        bar.addWidget(self.pages_button)
        self.replace = button("replace", "Replace text", self.replace_text)
        self.replace.setToolTip("Replace selected words or reflow consecutive complete lines")
        bar.addWidget(self.replace)
        self.edit_image = button("image", "Edit image", self.image_dialog)
        self.edit_image.setToolTip("Crop or replace an image on this page")
        bar.addWidget(self.edit_image)
        bar.addStretch()
        self.scan_button = button("scan-text", "OCR page", self.scan)
        bar.addWidget(self.scan_button)
        self.batch_scan = button(
            "files", "OCR range…", self.scan_range, "Recognise scans across a page range"
        )
        bar.addWidget(self.batch_scan)
        self.export_button = button("file-output", "Export", self.export_dialog)
        bar.addWidget(self.export_button)
        self.search_row, bar = row("searchRow")
        self.search_row.hide()
        layout.addWidget(self.search_row)
        self.search = SearchField()
        self.search.setPlaceholderText("Find text in this PDF")
        self.search.setAccessibleName("Search document")
        self.search.returnPressed.connect(lambda: self.find(1))
        bar.addWidget(self.search, 1)
        bar.addWidget(button("arrow-up", "Previous", lambda: self.find(-1)))
        bar.addWidget(button("arrow-down", "Next", lambda: self.find(1)))
        self.find_pages_button = button("files", "Find pages", self.find_pages)
        self.find_pages_button.setToolTip("List matching pages   Ctrl+Enter")
        self.find_pages_button.setAccessibleDescription(
            "List all matching pages. Press Ctrl+Enter in the search field."
        )
        bar.addWidget(self.find_pages_button)
        self.search.list_pages.connect(self.find_pages)
        self.select_result = button("text-cursor-input", "Select match", self.select_match)
        self.select_result.setAccessibleDescription(
            "Select complete words or a phrase. Press again for the next match on this page."
        )
        bar.addWidget(self.select_result)
        self.search.textChanged.connect(self.match_controls)
        bar.addWidget(button("x", "", self.search_row.hide, "Close search"))
        body = QHBoxLayout()
        body.setSpacing(0)
        layout.addLayout(body, 1)
        body.addWidget(self.side)
        self.body = body
        self.flow = None
        self.single = self.paper = Paper()
        self.canvas = self.paper.canvas
        self.navigation = Navigation(self)
        self.past_views = deque(maxlen=100)
        self.future_views = deque(maxlen=100)
        self.paper.turn.connect(self.turn)
        self.paper.zoom.connect(self.scale)
        self.canvas.selection.connect(self.controls)
        self.canvas.note_requested.connect(self.open_note)
        self.canvas.link_requested.connect(self.page_links)
        body.addWidget(self.paper, 1)
        self.welcome = self.start_card()
        body.addWidget(self.welcome, 1)

        status, bar = row("status", 16)
        layout.addWidget(status)
        self.note = StatusText()
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setObjectName("note")
        self.note.show_message("Files stay on this computer.")
        self.note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.note.setMinimumWidth(0)
        bar.addWidget(self.note, 1)
        self.cancel = button("x", "Cancel", self.cancel_job)
        bar.addWidget(self.cancel)
        self.slides_button = button(
            "presentation", "Present", self.show_slides, "Present slides   F5"
        )
        bar.addWidget(self.slides_button)
        self.narrate = button(
            "volume-2", "Read aloud", self.read_aloud, "Read aloud   Ctrl+Shift+L"
        )
        bar.addWidget(self.narrate)
        self.form_fields = button("book-open", "Form fields", self.show_form_fields)
        self.form_fields.setToolTip("Locate visible form fields in this PDF")
        bar.addWidget(self.form_fields)
        self.draw_mark = button(
            "pen-line", "Draw", self.draw_freehand, "Draw freehand   Ctrl+Alt+D"
        )
        bar.addWidget(self.draw_mark)
        self.sticky = button(
            "sticky-note", "Add note", self.add_note, "Add sticky note   Ctrl+Alt+M"
        )
        bar.addWidget(self.sticky)
        self.comments = button("file-text", "Comments", self.review_marks)
        self.comments.setToolTip(
            "Page comments   Ctrl+Shift+C\nAll comments   Ctrl+Alt+C\nRight-click for options"
        )
        self.comments.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.comments.customContextMenuRequested.connect(self.show_comment_menu)
        bar.addWidget(self.comments)
        self.details = label("", "note")
        bar.addWidget(self.details)
        for key, fn in {
            "Ctrl+N": self.create_pdf,
            "Ctrl+O": self.choose,
            "Ctrl+P": self.print_dialog,
            "Ctrl+Shift+S": self.save_dialog,
            "Ctrl+S": self.save_dialog,
            "Ctrl+H": self.mark,
            "Ctrl+Shift+M": self.mark_text_button.click,
            "Ctrl+Shift+C": self.comments.click,
            "Ctrl+Alt+C": self.all_comments,
            "Alt+PgUp": lambda: self.find_marks(-1),
            "Alt+PgDown": lambda: self.find_marks(1),
            "Ctrl+Alt+M": self.sticky.click,
            "Ctrl+Alt+D": self.draw_mark.click,
            "Ctrl+Shift+L": self.narrate.click,
            "F5": self.show_slides,
            "Ctrl+L": self.show_slides,
            "Ctrl+Z": self.undo.click,
            "Ctrl+Y": self.redo.click,
            "Ctrl+F": self.show_find,
            "Ctrl+K": self.find_command,
            "F1": self.offline_help,
            "Ctrl+B": self.outline,
            "Ctrl+Shift+K": self.page_links,
            "Ctrl+R": lambda: self.rotate.click() if self.editor else None,
            "Ctrl+0": self.fit,
            "Ctrl+1": lambda: self.zoom_to(100),
            "Ctrl+Shift+2": lambda: self.zoom_to("width"),
            "Ctrl+4": lambda: self.zoom_to("selection"),
            "Ctrl+2": self.toggle_flow,
            "Ctrl+Shift+I": self.reading_colours.click,
            "Ctrl++": lambda: self.scale(1),
            "Ctrl+=": lambda: self.scale(1),
            "Ctrl+-": lambda: self.scale(-1),
            "Ctrl+C": self.copy_selection,
            "PgDown": lambda: self.turn(1),
            "PgUp": lambda: self.turn(-1),
            "Ctrl+Home": lambda: self.goto(0),
            "Alt+Left": self.revisit,
            "Alt+Right": lambda: self.revisit(forward=True),
            "Ctrl+End": lambda: self.goto(self.state.get("count", 1) - 1),
            "Escape": self.escape,
        }.items():
            shortcut = QShortcut(QKeySequence(key), self, activated=fn)
            if key in ("Alt+Left", "Alt+Right", "F1"):
                shortcut.setAutoRepeat(False)
        from .toolbars import setup

        setup(self)
        if not in_workspace:
            self.mode()

    def start_card(self):
        widget = QWidget()
        widget.setObjectName("welcome")
        center = QVBoxLayout(widget)
        card = QWidget()
        card.setFixedSize(500, 300)
        card.setObjectName("startCard")
        box = QVBoxLayout(card)
        box.setContentsMargins(35, 30, 35, 35)
        box.setSpacing(10)
        centre = Qt.AlignmentFlag.AlignCenter
        picture = QLabel()
        picture.setPixmap(icon("file-text", "#08796f", 52).pixmap(QSize(52, 52)))
        box.addWidget(picture, 0, centre)
        box.addWidget(label("Open or create a PDF", "hero"), 0, centre)
        box.addWidget(
            label("Drop a PDF here or start with blank pages or images.", "subtitle"), 0, centre
        )
        box.addSpacing(10)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(button("folder-open", "Choose PDF", self.choose, kind="primary"))
        self.welcome_create = button(
            "plus", "Create PDF…", self.create_pdf, "Create PDF   Ctrl+N", "languageChoice"
        )
        actions.addWidget(self.welcome_create)
        actions.addStretch()
        box.addLayout(actions)
        center.addWidget(card, 0, centre)
        return widget

    def mode(self):
        self.brand.setText("XpeditePdf Editor" if self.editor else "XpeditePdf Reader")
        self.switch.setText("Read" if self.editor else "Edit")
        self.switch.setAccessibleName(self.switch.text())
        self.switch.setToolTip("Switch to Reader" if self.editor else "Switch to Editor")
        self.switch.setProperty("glyph", "book-open" if self.editor else "pen-line")
        self.edit_tools.setVisible(self.editor and bool(self.path) and not self.state.get("reason"))
        style(self, self.dark)
        self.controls()

    def toggle_editor(self):
        self.editor = not self.editor
        self.mode()

    def toggle_theme(self):
        self.dark = not self.dark
        self.theme.setProperty("glyph", "sun" if self.dark else "moon")
        style(self, self.dark)
        if self.workspace is not None:
            self.workspace.refresh(self)

    def toggle_night(self, checked=None):
        if checked == self.night:
            return
        if not self.path or self.busy or self.bridge.dead or self.print_job or self.presentation:
            self.reading_colours.setChecked(self.night)
            return
        self.night = not self.night
        self.reading_colours.setChecked(self.night)
        self.navigation.pause()
        if not self.night:
            from .night import restore

            restore(self)
            self.notify("Original page colours restored.")
            if self.ready:
                self.controls()
                self.navigation.resume()
                return
        else:
            self.notify("Night reading keeps pictures and some complex pages in original colours.")
        # Discard earlier view callbacks and continuous neighbours. Retain
        # search, selection, thumbnails, annotations and the viewport anchor.
        self.model.epoch += 1
        self.cache.clear()
        self.render(keep_scroll=True)

    def toggle_flow(self, checked=None):
        if checked == (self.flow is not None):
            return
        if not self.ready or self.busy or self.bridge.dead:
            self.scroll_mode.setChecked(self.flow is not None)
            return
        from .flow import switch

        switch(self)

    def show_ink_notice(self):
        # Navigation can change index before the old canvas clears its selection.
        # Neighbouring pages and speculative replies must not speak for this page.
        notice = self.ink_notice
        page = self.canvas.data or {}
        ink = page.get("ink_warning") is True
        layers = page.get("layer_warning") is True
        cropped = page.get("crop_warning") is True
        if not (
            self.ready
            and self.key
            and self.key[1] == self.index
            and self.canvas.data
            and (ink or layers or cropped)
            and self.canvas.data.get("index") == self.index
        ):
            if notice is not None and not notice.isHidden():
                notice.hide()
                notice.clear()
                notice.setAccessibleName("")
                # Page-up and search anchors need the full viewport immediately.
                self.centralWidget().layout().activate()
            return
        text = f"Page {self.index + 1:,}   ·   "
        if ink:
            text += "Nonprinting ink may be visible. Check this page in another viewer."
        if layers:
            if ink:
                text += " "
            text += (
                "Text layers may overlap. Selection, translation and text export are unavailable."
            )

        if cropped:
            if ink or layers:
                text += " "
            text += "The crop may cut through a number. Use the uncropped page for text."
        if notice is None:
            self.ink_notice = notice = label("", "inkNotice")
            notice.setWordWrap(True)
            layout = self.centralWidget().layout()
            layout.insertWidget(layout.indexOf(self.search_row) + 1, notice)
        if notice.text() == text:
            return
        notice.setText(text)
        notice.setAccessibleName(text)
        notice.show()
        if notice.isVisible():
            from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent

            if QAccessible.isActive():
                QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(notice, text))

    def controls(self):
        loaded = bool(self.path)
        active = loaded and not self.busy and not self.bridge.dead and not self.print_job
        writable = active and not self.state.get("reason")
        self.setWindowTitle(
            f"{self.path.name} — {self.brand.text()}" if loaded else self.brand.text()
        )
        self.welcome.setVisible(not loaded)
        self.welcome.setEnabled(not self.busy and not self.bridge.dead)
        self.create_button.setVisible(loaded)
        self.create_button.setEnabled(active)
        self.tools.setVisible(loaded)
        self.paper.setVisible(loaded)
        if not loaded:
            self.side.hide()
        repair = bool(loaded and self.state.get("can_repair"))
        self.repair_button.setVisible(repair)
        self.repair_button.setEnabled(bool(repair and active and self.ready))
        self.switch.setVisible(not repair)
        self.switch.setEnabled(bool(writable or (active and self.ready and self.form_review)))
        self.open_button.setEnabled(
            not self.busy and not self.bridge.dead and self.print_job is None
        )
        self.translate.setEnabled(bool(active and self.ready and self.state.get("can_copy")))
        self.print_button.setEnabled(bool(active and self.state.get("can_print")))
        self.save_button.setEnabled(bool(writable))
        self.tools.setEnabled(active or self.searching)
        self.bookmarks.setEnabled(active)
        self.scroll_mode.setEnabled(active and self.ready)
        self.percent.setEnabled(active or self.searching)
        self.reading_colours.setEnabled(active and (self.ready or self.night))
        unchanged = (
            self.night and self.ready and (self.canvas.data or {}).get("night_regions") is None
        )
        hint = (
            "Night reading is on. This page uses its original colours."
            if unchanged
            else "Restore original page colours"
            if self.night
            else "Night reading keeps pictures in their original colours"
        )
        self.reading_colours.setToolTip(hint + "   Ctrl+Shift+I")
        self.reading_colours.setAccessibleDescription(hint)
        self.edit_tools.setEnabled(bool(writable and self.ready))
        self.search_row.setEnabled(active)
        self.match_controls()
        self.side.setEnabled(active or self.searching)
        self.prev.setEnabled(self.index > 0)
        self.next.setEnabled(self.index + 1 < self.state.get("count", 0))
        self.cancel.setVisible(self.busy and self.cancellable)
        self.undo.setEnabled(bool(writable and self.ready and self.state.get("undo")))
        self.redo.setEnabled(bool(writable and self.ready and self.state.get("redo")))
        selected = bool(self.canvas.selected and self.ready)
        self.highlight.setEnabled(bool(writable and selected))
        self.mark_text_button.setEnabled(bool(writable and selected))
        show_fields = bool(loaded and self.state.get("has_forms") and self.state.get("can_copy"))
        self.slides_button.setVisible(loaded)
        self.slides_button.setEnabled(bool(active and self.ready))
        self.narrate.setVisible(bool(loaded and self.state.get("can_copy")))
        self.narrate.setEnabled(bool(active and self.ready and self.state.get("can_copy")))
        name = "Resume form" if self.form_review else "Form fields"
        self.form_fields.setText(name)
        self.form_fields.setAccessibleName(name)
        self.form_fields.setToolTip(
            "Return to this tab's temporary form draft"
            if self.form_review
            else "Locate visible form fields in this PDF"
        )
        self.form_fields.setVisible(show_fields)
        self.form_fields.setEnabled(bool(show_fields and active and self.ready))
        for mark in (self.sticky, self.draw_mark):
            mark.setVisible(
                bool(loaded and not self.state.get("reason") and self.state.get("can_copy"))
            )
            mark.setEnabled(bool(active and self.ready and not mark.isHidden()))
        self.comments.setVisible(loaded)
        self.comments.setEnabled(bool(active and self.ready and self.state.get("can_copy")))
        fixed = self.state.get("numbered", False)
        for control in (self.rotate, self.rotate_back, self.edit_image, self.batch_scan):
            control.setEnabled(not fixed)
        self.replace.setEnabled(selected and not fixed)
        self.show_ink_notice()
        if self.ready and self.canvas.data:
            shared = self.canvas.data.get("shared_layer")
            name = "Review OCR" if shared or self.canvas.data.get("reviewable") else "OCR page"
            self.scan_button.setEnabled(not shared and not fixed)
            self.scan_button.setText(name)
            self.scan_button.setToolTip(
                "Review OCR before duplicating this page."
                if shared
                else "For sideways scans, use Pages → Check scan orientation."
                if name == "OCR page"
                else name
            )
            self.scan_button.setAccessibleName(name)
        if loaded:
            self.title.show_name(self.path.name)
            self.title.setToolTip(str(self.path))
            self.details.setText(
                "Unsaved form changes"
                if self.form_dirty
                else "Unsaved changes"
                if self.state["dirty"]
                else "Read only"
                if self.state["reason"]
                else "Original preserved"
            )

        if self.workspace is not None:
            self.workspace.refresh(self)

    def present(self, callback):
        if self.workspace is None:
            callback()
        else:
            self.workspace.present(self, callback)

    def notify(self, message):
        self.note.show_message(message)

    def job(self, action, callback, title, **opts):
        if self.busy or self.bridge.dead or (self.print_job and action != "print_page"):
            return
        self.busy = True
        self.started = time.monotonic()
        self.cancellable = action not in ("open", "restore_view")
        self.cancelling = False
        self.job_title = title
        self.notify(title + "…")
        self.navigation.pause()
        self.controls()

        def done(data):
            self.busy = False
            self.controls()
            if action == "page_review" and self.cancelling:
                self.notify("Page review cancelled.")
            elif action in ("edit_history", "version_list") and self.cancelling:
                self.notify("Reading edit history cancelled.")
            elif action == "attachment_list" and self.cancelling:
                self.notify("Attachment operation cancelled.")
            elif action == "page_links" and self.cancelling:
                self.notify("Reading links cancelled.")
            elif action == "repair_review" and self.cancelling:
                self.notify("Repair review cancelled.")
            elif action == "insert_info" and self.cancelling:
                self.notify("Page insertion cancelled.")
            elif action == "compare" and self.cancelling:
                self.notify("Comparison cancelled.")
            elif action in ("marks", "find_marks", "document_marks") and self.cancelling:
                self.notify("Reading comments cancelled.")
            elif action == "straighten" and self.straighten_request is None:
                self.notify("Scan check cancelled. The page is unchanged.")
            elif action == "orientation" and self.orientation_request is None:
                self.notify("Orientation check cancelled. The page is unchanged.")
            elif action in (
                "edit_history",
                "version_list",
                "insert_info",
                "attachment_list",
                "repair_review",
                "outline",
                "page_links",
                "form_fields",
                "inspect_checkboxes",
                "table_preview",
                "marks",
                "find_marks",
                "document_marks",
                "text_info",
                "images",
                "ocr_words",
                "orientation",
                "straighten",
                "translate",
                "create",
            ):
                self.present(lambda: callback(data))
            else:
                callback(data)
            self.navigation.resume()

        self.bridge.submit(action, done, **opts)

    def checkpoint_wait(self):
        if self.busy and not self.cancelling:
            self.notify("Saving recovery data…")

    def pdf_activity(self, activity):
        if (
            not self.busy
            or self.cancelling
            or self.job_title not in ("Preparing PDF", "Compressing PDF")
        ):
            return
        stage, amount, pages = activity
        if stage == "write":
            size = (
                f"{amount / 2**20:,.1f} MiB"
                if amount >= 2**20
                else f"{(amount + 1023) // 1024:,} KiB"
            )
            self.notify(f"Writing PDF   {size}")
        elif amount < pages:
            self.notify(f"Checking PDF   {amount:,} / {pages:,} pages")

    def progress(self, done, total):
        if self.cancelling:
            return
        if self.job_title == "Organising pages":
            self.notify(f"Organising pages   {100 * done // max(1, total)}%")
            return
        if self.job_title == "Compressing PDF":
            self.notify(f"Checking PDF objects   {done:,} / {total:,}")
            return
        if self.job_title == "Preparing PDF" and done == total:
            self.notify("Finishing PDF…")
            return
        if self.job_title == "Recognising pages":
            pages = total // 2
            if done < pages:
                self.notify(f"Checking pages   {done:,} / {pages:,}")
                return
            if done == total:
                self.notify("Verifying text layers and preparing recovery…")
                return
            done, total = done - pages, pages
        elif self.job_title == "Exporting DOCX":
            pages = total // 2
            if done < pages:
                self.notify(f"Reading pages   {done:,} / {pages:,}")
            elif done == total:
                self.notify("Checking Word document…")
            else:
                self.notify(f"Preparing pictures   {(done - pages) * 100 // max(1, pages)}%")
            return
        elif self.job_title == "Exporting TIFF":
            pages = total // 2
            if done >= pages:
                self.notify(f"Checking TIFF   {done - pages:,} / {pages:,}")
                return
            total = pages
        self.notify(f"{self.job_title}   {done:,} / {total:,}")

    def cancel_job(self):
        if self.busy and self.cancellable:
            self.orientation_request = None
            self.straighten_request = None
            if self.searching:
                self.stop_search = True
            if self.print_job:
                self.print_job.cancelled = True
            self.cancelling = True
            self.bridge.interrupt()
            self.notify("Cancelling…")

    def escape(self):
        if self.busy:
            self.cancel_job()
        else:
            self.search_row.hide()
            self.canvas.reset()

    def error(self, text):
        # A modal printer driver can dispatch worker failures from its own
        # event loop. Don't touch the painter or change dialogs inside it.
        if self.print_job and self.print_job.inside_driver:
            self.print_job.defer_error(text)
            return
        self.searching = False
        if self.print_job:
            job = self.print_job
            sent = job.position or job.painter.isActive()
            job.abort()
            text = job.failure or text
            if sent:
                text += " Already submitted pages may still print."
        else:
            self.dismiss_password()
            if self.presentation is not None:
                self.presentation.reject()
            if self.review_dialog is not None:
                self.review_dialog.reject()
        self.busy = False
        self.navigation.resume()
        self.controls()
        self.notify(text)
        if self.edit_dialog is not None:
            draft, self.edit_dialog = self.edit_dialog, None
            draft.failed(text, self.bridge.dead)
            if not self.bridge.dead:
                return
        if "cancel" not in text.lower():
            self.present(lambda: self.show_error(text))

    def show_error(self, text):
        box = QMessageBox(QMessageBox.Icon.Warning, "Document operation failed", "", parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text[:1200])
        # The nested dialog loop can outlive its owning tab. Let Qt handle
        # destruction and never dereference the wrapper after exec returns.
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.exec()

    @property
    def form_dirty(self):
        return bool(self.form_review and self.form_review.model.changed)

    @property
    def has_changes(self):
        return self.form_dirty or bool(self.state.get("dirty"))

    def discard(self):
        prompt = "Discard the changes that have not been saved to a copy?"
        if self.workspace is not None and self.path:
            tabs = self.workspace.tabs
            prompt = f"Tab {tabs.indexOf(self) + 1} of {tabs.count()}\n{self.path}\n\n{prompt}"
        return (
            not self.has_changes
            or QMessageBox.question(
                self,
                "Unsaved changes",
                prompt,
                QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            == QMessageBox.StandardButton.Discard
        )

    def closeEvent(self, event):
        if getattr(self, "_batch_dialog", None) is not None:
            self._batch_dialog.reject()
            event.ignore()
            return
        self.dismiss_password()
        if self.presentation is not None:
            self.presentation.reject()
        if self.review_dialog is not None:
            self.review_dialog.reject()
        if self.print_job and self.print_job.inside_driver:
            self.print_job.cancelled = True
            self.notify("Waiting for the printer. Already submitted pages may still print.")
            event.ignore()
            return
        if self.busy:
            self.cancel_job()
            if (
                time.monotonic() - self.started > 10
                and QMessageBox.question(
                    self,
                    "Operation still running",
                    "Force close and lose unsaved work? An incomplete temporary file may remain.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                == QMessageBox.StandardButton.Yes
            ):
                if self.print_job:
                    self.print_job.abort()
                self.bridge.stop()
                event.accept()
                return
            event.ignore()
        elif (self.bridge.dead and not self.form_dirty) or self.discard():
            self.bridge.stop(discard=True)
            event.accept()
        else:
            event.ignore()

    def find_command(self):
        from .command_palette import start

        return start(self)

    def offline_help(self):
        if (
            self.presentation
            or QApplication.activeModalWidget()
            or QApplication.activePopupWidget()
        ):
            return
        from .offline_help import Guide

        dialog = Guide(self)
        dialog.open()
        return dialog

    def measure_drawing(self):
        from .measurements import start

        return start(self)

    def show_documents(self):
        if self.workspace is None:
            return
        menu = self.build_documents_menu(popup=True)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.documents_menu.mapToGlobal(self.documents_menu.rect().bottomLeft()))

    def build_documents_menu(self, *, popup=False):
        shell = self.workspace
        session = self.path, self.model.epoch
        menu = QMenu(self)

        def item(label, callback):
            action = menu.addAction(label)

            def dispatch():
                if (
                    self.workspace is shell
                    and shell.current() is self
                    and session == (self.path, self.model.epoch)
                ):
                    callback()

            def select():
                # UI Automation can invoke an action without dismissing its
                # popup. Close it before changing or deleting the active tab.
                if popup:
                    menu.close()
                    QTimer.singleShot(0, self, dispatch)
                else:
                    # The palette has already deferred and revalidated this
                    # command. Another event turn could open a modal dialog.
                    dispatch()

            action.triggered.connect(select)
            return action

        item("Open in new tabs…\tCtrl+T", shell.choose)
        item("New window\tCtrl+Shift+N", shell.new_window)
        if self.editor:
            batch = item("Batch processing…", self.batch_processing)
            batch.setEnabled(not (self.busy or self.print_job or self.presentation))
        again = item("Open original in another window", shell.second_view)
        again.setEnabled(bool(self.path))
        again.setToolTip("Open the original PDF without unsaved changes from this tab")
        compare = item("Compare PDFs…", self.compare_pdfs)
        compare.setToolTip("Compare this working copy with a PDF on disk, by page number")
        compare.setEnabled(
            bool(
                self.path
                and self.ready
                and not (self.busy or self.print_job or self.presentation)
                and not self.state.get("reason")
                and self.state.get("can_copy")
            )
        )
        attachments = item("Attachments\u2026", self.review_attachments)
        attachments.setEnabled(compare.isEnabled())
        if self.editor:
            attach = item("Attach files to a copy\u2026", lambda: self.review_attachments(add=True))
            attach.setEnabled(compare.isEnabled())
            attach.setToolTip("Create a first attachment index in a new PDF 1.7 copy")
        aligned = item("Compare PDFs with shifted pages…", lambda: self.compare_pdfs(align=True))
        aligned.setToolTip("Match unique pages in order to locate insertions and deletions")
        aligned.setEnabled(compare.isEnabled())
        item("Close tab\tCtrl+W", lambda: shell.close_tab(shell.tabs.indexOf(self)))
        menu.addSeparator()
        available = self.ready and not (self.busy or self.print_job) and self.navigation.active()
        back = item("Back to previous view\tAlt+Left", self.revisit)
        back.setEnabled(available and bool(self.past_views))
        ahead = item("Forward to next view\tAlt+Right", lambda: self.revisit(forward=True))
        ahead.setEnabled(available and bool(self.future_views))
        links = item("Links on this page…\tCtrl+Shift+K", self.page_links)
        links.setEnabled(available)
        links.setToolTip("List internal links or Ctrl+click a link to follow it in this PDF")
        measure = item("Measure drawing…", self.measure_drawing)
        measure.setEnabled(available and compare.isEnabled())
        measure.setToolTip("Calibrate one region to estimate distance, perimeter and area")
        menu.addSeparator()
        for action in ("Save", "Restore", "Forget"):
            item(f"{action} workspace…", lambda op=action: self.workspace_action(op))
        menu.addSeparator()
        item("Customise toolbars\u2026", self.customise_toolbars)
        item("Find command…\tCtrl+K", self.find_command)
        item("Offline help…\tF1", self.offline_help)
        return menu

    def customise_toolbars(self):
        from .toolbars import show

        return show(self)

    def batch_processing(self):
        if (
            not self.editor
            or self.workspace is None
            or self.workspace.current() is not self
            or self.workspace._closing
            or self.busy
            or self.print_job
            or self.presentation
            or QApplication.activeModalWidget() is not None
            or getattr(self, "_batch_dialog", None) is not None
        ):
            return
        from .batch_dialog import BatchDialog

        dialog = self._batch_dialog = BatchDialog(self)

        def finished():
            self._batch_dialog = None
            dialog.deleteLater()

        dialog.finished.connect(finished)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.show()

    def compare_pdfs(self, *, align=False):
        from .compare_dialog import start

        start(self, align=align)

    def workspace_action(self, operation):
        from .saved_workspace import perform

        perform(self, operation)

    def dragEnterEvent(self, event):
        if any(item.isLocalFile() for item in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [item.toLocalFile() for item in event.mimeData().urls() if item.isLocalFile()]
        if self.workspace is not None:
            self.workspace.open_paths(paths)
        elif paths:
            self.open_file(paths[0])

    def choose(self):
        if self.workspace is not None:
            self.workspace.choose()
        elif not self.busy:
            path = QFileDialog.getOpenFileName(self, "Open PDF", "", "PDF documents (*.pdf)")[0]
            if path:
                self.open_file(path)

    def create_pdf(self):
        if self.busy or self.bridge.dead:
            return
        from .create_choice import CreateChoice

        CreateChoice(self).open()

    def dismiss_password(self):
        if self.password_path is not None:
            from .password import PasswordDialog

            self.open_generation += 1
            self.password_path = None
            for prompt in self.findChildren(PasswordDialog):
                if prompt.isVisible():
                    prompt.reject()

    def open_file(self, path):
        if self.busy or self.print_job or not self.discard():
            return
        self.dismiss_password()
        self.open_generation += 1
        generation = self.open_generation

        def opened(state):
            if generation != self.open_generation:
                return
            if state.get("password_required") is True:
                self.password_path = Path(path)
                self.notify("A password is required to open this PDF.")
                self.present(lambda: self.request_password(generation, state, opened))
                return
            if self.form_review:
                self.form_review.done(self.form_review.DialogCode.Rejected)
            checkpoints = state.pop("checkpoints", [])
            self.path = Path(path)
            self.original_stamp = state.pop("original_stamp", None)
            self.glossaries.clear()
            self.index = 0
            self.navigation.direction = 1
            self.navigation.distant = False
            self.zoom = 4 / 3
            self.search.clear()
            self.search_row.hide()
            self.side.show()
            self.revision(state, False)
            self.mode()
            self.notify(state["reason"] or "Drag across words to select text.")
            if checkpoints:
                self.present(lambda: self.offer_recovery(checkpoints))

        self.job("open", opened, "Opening PDF", path=str(path), discard=True)

    def request_password(self, generation, state, opened):
        from shiboken6 import isValid

        from .password import ask

        def current():
            return (
                isValid(self)
                and self.open_generation == generation
                and self.password_path is not None
                and not self.bridge.dead
                and not self.bridge.stopping
            )

        if not current():
            return
        challenge = state.get("challenge")
        if type(challenge) is not int or not 0 < challenge < 2**63:
            self.error("Could not open this protected PDF.")
            return
        epoch = self.model.epoch

        def received(result):
            self.busy = False
            self.controls()
            opened(result)
            self.navigation.resume()

        # The dialog runs a nested event loop. A tab may be closed, replaced
        # or deactivated before it returns. Never queue a password or bind it
        # to a callback. The worker independently checks the source identity.
        password = ask(self, self.password_path, state.get("retry") is True)
        try:
            if not current():
                return
            self.password_path = None
            if (
                password is None
                or self.busy
                or self.model.epoch != epoch
                or not self.navigation.active()
            ):
                self.notify("Opening cancelled.")
                self.controls()
                self.navigation.resume()
                return
            self.busy = True
            self.started = time.monotonic()
            self.cancellable = self.cancelling = False
            self.job_title = "Opening PDF"
            self.notify("Opening PDF…")
            self.navigation.pause()
            self.controls()
            self.bridge.authenticate(received, challenge, password)
        finally:
            del password

    def offer_recovery(self, checkpoints):
        available = [item for item in checkpoints if not item["changed"]]
        if not available:
            self.notify(
                "The original has changed. Earlier recovery data was kept and cannot be applied."
            )
            return
        labels = [
            f"{datetime.fromtimestamp(item['modified_ns'] / 1e9):%Y-%m-%d %H:%M:%S}  ·  {item['id'][:8]}"
            for item in available
        ]
        choice, ok = QInputDialog.getItem(
            self,
            "Recover interrupted edits",
            f"{self.path}\n\nRestore a previous session? Cancel keeps the recovery file for later.",
            labels,
            0,
            False,
        )
        if ok:

            def restored(state):
                self.revision(state, False)
                self.notify("Recovered unsaved edits. Review the result and save a copy.")

            self.job(
                "recover", restored, "Restoring edits", token=available[labels.index(choice)]["id"]
            )

    def revision(self, state, preserve, *, location=None, focus=None):
        # A replacement or page edit can change what an index refers to.
        self.past_views.clear()
        self.future_views.clear()
        self.page_report = None
        self.dismiss_password()
        self.bridge.queue.clear()
        self.state = state
        self.last_query = ""
        self.cache.clear()
        self.key = None
        self.model.refresh(state["count"])
        self.count.setText(f" / {state['count']:,}")
        self.index = min(self.index, state["count"] - 1)
        if not preserve:
            self.canvas.reset()
        if location and location["flow"]:
            from .flow import switch

            switch(self, initial=True)
        self.render(keep_scroll=preserve, location=location, focus=focus)

    def jump(self):
        if self.path:
            try:
                self.goto(int(self.page.text()) - 1)
            except ValueError:
                pass
            self.page.setText(str(self.index + 1))

    def reading_view(self):
        from .view_position import capture

        anchor = capture(self)
        return (self.index, self.zoom, anchor) if anchor else None

    def revisit(self, *, forward=False):
        source, target = self.past_views, self.future_views
        if forward:
            source, target = target, source
        if (
            not source
            or self.busy
            or self.searching
            or self.print_job
            or self.saved_position is not None
            or not self.navigation.active()
        ):
            return
        current = self.reading_view()
        if current is None:
            return
        index, self.zoom, anchor = source[-1]
        # Only transfer the entry once the destination has actually drawn.
        self.goto(index, location={"anchor": anchor, "history": (source, target, current)})

    def goto(self, index, hits=None, bottom=False, *, turn=False, after_draw=None, location=None):
        if self.path and (not self.busy or self.searching) and 0 <= index < self.state["count"]:
            if index == self.index and hits is None and location is None:
                return
            rollback = None
            if location is None and not turn and not (self.flow and self.flow.following):
                current = self.reading_view()
                if current is not None:
                    rollback = current, tuple(self.past_views), tuple(self.future_views)
                self.future_views.clear()
                if current is not None and (not self.past_views or current != self.past_views[-1]):
                    self.past_views.append(current)
            if index != self.index:
                self.navigation.distant = abs(index - self.index) > 1
                self.navigation.direction = 1 if index > self.index else -1
            self.index = index
            self.canvas.reset()
            self.canvas.hits = hits or []
            self.render(
                bottom=bottom,
                turn=turn,
                after_draw=after_draw,
                location=location,
                rollback=rollback,
            )

    def turn(self, delta):
        self.goto(self.index + delta, bottom=delta < 0, turn=abs(delta) == 1)

    def scale(self, delta, point=None):
        if self.path and (not self.busy or self.searching):
            zoom = min(6.667, max(self.minimum_zoom, self.zoom * 1.2**delta))
            if zoom != self.zoom:
                self.zoom = zoom
                self.render(keep_scroll=True, point=point)

    def zoom_choices(self):
        from .zoom import populate

        populate(self)

    def zoom_to(self, choice):
        from .zoom import apply

        apply(self, choice)

    def fit(self):
        if self.ready and (not self.busy or self.searching):
            w, h = self.canvas.data["size"]
            view = self.paper.viewport()
            self.zoom = min(6.667, (view.width() - 24) / w, (view.height() - 24) / h)
            self.render()

    def sync_scale(self):
        if self.ready and not self.busy and self.key[-1] != self.devicePixelRatioF():
            location = None
            if self.saved_position is not None:
                location = {"anchor": self.saved_position, "history": self.pending_history}
            self.render(keep_scroll=True, location=location)

    def failed_visit(self, history, rollback):
        if rollback is not None and self.jump_rollback is rollback:
            (index, self.zoom, anchor), past, future = rollback
            self.past_views.clear()
            self.past_views.extend(past)
            self.future_views.clear()
            self.future_views.extend(future)
        elif history is not None and self.pending_history is history:
            _, _, (index, self.zoom, anchor) = history
        else:
            return
        self.goto(index, location={"anchor": anchor})

    def render(
        self,
        keep_scroll=False,
        bottom=False,
        point=None,
        *,
        turn=False,
        focus=None,
        location=None,
        after_draw=None,
        rollback=None,
    ):
        # Only this first render may position a restored view. Another request
        # means the reader has already chosen a new view.
        self.saved_position = location["anchor"] if location is not None else None
        self.pending_history = location.get("history") if location is not None else None
        self.jump_rollback = rollback
        percent = self.zoom * 75
        self.percent.setText(f"{round(percent)}%" if percent >= 1 else "<1%")
        self.page.setText(str(self.index + 1))
        self.navigation.pause()
        self.bridge.queue.pop(("render",), None)
        self.canvas.anchor = None
        self.canvas.tiles.clear()
        self.side.select(self.index)
        key = (self.state["revision"], self.index, self.zoom, self.devicePixelRatioF())
        self.key = key
        epoch = self.model.epoch
        night = self.night
        generation = self.navigation.generation
        if self.flow is not None:
            self.flow.request(key, epoch, keep_scroll, bottom, point, focus, after_draw)
            return
        vbar = self.paper.verticalScrollBar()
        hbar = self.paper.horizontalScrollBar()

        def anchor(bar):
            # Keep the page point under the viewport centre stationary. Respect
            # the top edge and preserve exact offsets for in-place annotations.
            if not bar.maximum():
                return 0.5
            if bar.value() == 0:
                return 0
            return (bar.value() + bar.pageStep() / 2) / (bar.maximum() + bar.pageStep())

        centre = (anchor(hbar), anchor(vbar))
        cursor = None
        if point is not None:
            local = self.canvas.mapFrom(self.paper.viewport(), point)
            if self.canvas.rect().contains(local):
                cursor = (local.x() / self.canvas.width(), local.y() / self.canvas.height())

        history = self.pending_history

        def draw(data):
            if key != self.key or epoch != self.model.epoch or night != self.night:
                return
            if data is None:
                self.failed_visit(history, rollback)
                return
            self.jump_rollback = None
            self.navigation.remember(key, data)
            self.canvas.show_page(data, self.zoom)
            self.minimum_zoom = min(0.25, self.zoom, 200 / max(data["size"]))
            self.ready = True
            self.controls()
            if focus is not None:
                for bar, centre_pt in zip((hbar, vbar), focus):
                    bar.setValue(round(centre_pt * self.zoom - bar.pageStep() / 2))
                from .zoom import finish_centring

                finish_centring(self, focus)
            elif cursor is not None:
                hbar.setValue(round(cursor[0] * self.canvas.width() - point.x()))
                vbar.setValue(round(cursor[1] * self.canvas.height() - point.y()))
            elif keep_scroll:
                for bar, fraction in zip((hbar, vbar), centre):
                    bar.setValue(
                        round(fraction * (bar.maximum() + bar.pageStep()) - bar.pageStep() / 2)
                    )
            else:
                hbar.setValue(0)
                vbar.setValue(vbar.maximum() if bottom else 0)
            if self.canvas.hits and not keep_scroll:
                left, top, right, end = self.canvas.hits[0]
                for bar, midpoint in ((hbar, (left + right) / 2), (vbar, (top + end) / 2)):
                    bar.setValue(round(midpoint * self.zoom - bar.pageStep() / 2))
            self.navigation.resume()
            if turn:
                self.navigation.after_turn(generation)
            if after_draw and generation == self.navigation.generation:
                after_draw()

        if key in self.cache:
            draw(self.cache[key])
        else:
            if self.ready and self.navigation.distant:
                self.navigation.missed_jump()
            self.ready = False
            self.controls()
            self.canvas.data = None
            self.canvas.update()
            self.bridge.submit(
                "render",
                VisibleFrame(draw) if history is not None or rollback is not None else draw,
                index=self.index,
                zoom=self.zoom * self.devicePixelRatioF(),
                preview=True,
                **reading_options(self),
            )

    def edit(self, kind, *, draft=None, **args):
        if (
            not self.ready
            or self.state["reason"]
            or self.busy
            or self.print_job
            or self.bridge.dead
            or self.bridge.stopping
        ):
            if draft is not None:
                draft.failed("The page is unavailable. Copy your draft before closing.", False)
            return
        self.edit_dialog = draft
        edge = None
        if kind == "number_pages" and "watermark" in args:
            edge = "watermark"
        if kind == "number_pages" and "template" in args:
            edge = "header" if args["position"].startswith("top-") else "footer"

        def changed(state):
            focus = None
            if draft is not None:
                self.edit_dialog = None
                focus = draft.focus_point
                draft.applied()
            if kind == "replace":
                self.canvas.selected = state.pop("selection", [])
                self.canvas.hits = []
            if kind in ("insert_pdf", "reorder"):
                self.index = args["at"]
            self.revision(
                state,
                kind
                in ("highlight", "replace", "markup", "note", "freehand", "comment", "remove_mark"),
                focus=focus,
            )
            if self.cancelling:
                if kind == "restore_step":
                    self.notify(
                        f"Step {args['step']:,} restored before cancellation. "
                        "Use Edit history to return to another step."
                    )
                else:
                    reverse = "Redo" if kind == "undo" else "Undo"
                    self.notify(f"Change applied before cancellation. Use {reverse} to reverse it.")
            elif edge:
                self.notify(
                    f"{edge.capitalize()} added. Use Undo to remove it before saving a copy."
                )
            elif kind == "reorder":
                action = "Copied" if args["copy"] else "Moved"
                amount = len(args["selected"])
                self.notify(
                    f"{action} {amount:,} {'page' if amount == 1 else 'pages'}. Use Save copy to keep your edits."
                )
            elif kind == "insert_pdf":
                amount = args["last"] - args["first"]
                self.notify(
                    f"Inserted {amount:,} {'page' if amount == 1 else 'pages'}. Use Save copy to keep your edits."
                )
            elif kind == "restore_step":
                message = f"Restored step {args['step']:,}."
                if state["redo"]:
                    message += " Later steps remain available until the next edit."
                self.notify(message)
            elif kind == "number_pages" and "remove" in args:
                self.notify(
                    f"Matching {args['remove']} text removed. Review the pages before saving a copy."
                )
            elif kind == "number_pages":
                self.notify(
                    "Page numbers added. Use Save copy to keep them or Undo to edit content."
                )
            else:
                self.notify("Change applied. Use Save copy to keep your edits.")

        title = "Numbering pages" if kind == "number_pages" else "Applying change"
        if kind == "reorder":
            title = "Organising pages"
        if edge:
            title = f"Adding {edge}"
        elif kind == "number_pages" and "remove" in args:
            title = "Removing running text"
        self.job("edit", changed, title, kind=kind, index=self.index, **args)

    def copy_selection(self):
        if self.canvas.selected and self.state.get("can_copy"):
            QApplication.clipboard().setText(self.canvas.text())

    def draw_freehand(self):
        from .draw_mark import start

        start(self)

    def visual_signature(self):
        from .signature import start

        start(self)

    def add_note(self):
        from .sticky_note import start

        start(self)

    def open_note(self, x, y):
        if (
            self.sender() is not self.canvas
            or not self.canvas.data
            or self.canvas.data.get("index") != self.index
            or not self.comments.isEnabled()
            or self.print_job
        ):
            return
        from .review_marks import start

        start(self, point=(x, y))

    def review_marks(self):
        from .review_marks import start

        start(self)

    def find_marks(self, direction):
        if self.comments.isEnabled() and self.path and self.ready and not self.print_job:
            from .review_marks import find_page

            find_page(self, direction)

    def all_comments(self):
        if self.comments.isEnabled() and self.path and self.ready and not self.print_job:
            from .document_comments import start

            start(self)

    def show_comment_menu(self, position):
        menu = self.build_comment_menu()
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.comments.mapToGlobal(position))

    def build_comment_menu(self):
        menu = QMenu(self)
        menu.addAction("All comments…\tCtrl+Alt+C", self.all_comments)
        menu.addSeparator()
        for title, key, direction in (("Previous", "PgUp", -1), ("Next", "PgDown", 1)):
            action = menu.addAction(
                f"{title} page with comments\tAlt+{key}",
                lambda checked=False, step=direction: self.find_marks(step),
            )
            action.setEnabled(0 <= self.index + direction < self.state.get("count", 0))
        return menu

    def mark_text(self):
        from .marks import start

        start(self)

    def mark(self):
        if self.canvas.selected:
            self.edit("highlight", mark="highlight", rects=[w[:4] for w in self.canvas.selected])

    def output_path(self, suffix, tag):
        suggested = self.path.with_name(f"{self.path.stem} - {tag}.{suffix}")
        return QFileDialog.getSaveFileName(
            self,
            "Choose a new filename",
            str(suggested),
            f"{suffix.upper()} (*.{suffix})",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )[0]

    def review_attachments(self, *, add=False):
        from .attachments import start

        start(self, add=add)

    def review_repair(self):
        from .repair import start

        start(self)

    def save_dialog(self):
        if self.save_button.isEnabled():
            path = self.output_path("pdf", "edited")
            if path:
                self.save(path)

    def print_dialog(self):
        if self.print_button.isEnabled():
            from .print_preview import show

            show(self)

    def save(self, path):
        def saved(state):
            self.state = state
            self.controls()
            self.notify("Saved a copy to " + str(path) + "  " + state.get("warning", ""))

        self.job("save", saved, "Saving and checking copy", path=str(path))

    def show_find(self):
        if self.path and not self.busy:
            self.search_row.show()
            self.search.setFocus()
            self.search.selectAll()

    def page_links(self, index=None, x=None, y=None, end_x=None, end_y=None):
        if (
            self.ready
            and self.path
            and not self.busy
            and not self.print_job
            and self.navigation.active()
            and (index is None or index == self.index)
        ):
            from .page_links import request

            request(
                self, None if index is None else (x, y), None if end_x is None else (end_x, end_y)
            )

    def outline(self):
        if self.path and not self.busy:
            from .outline import show

            self.job("outline", lambda data: show(self, data), "Reading bookmarks")

    def match_controls(self):
        self.find_pages_button.setEnabled(bool(self.search.text().strip()))
        self.select_result.setEnabled(
            bool(
                self.ready
                and self.state.get("can_copy", True)
                and self.canvas.hits
                and self.last_query
                and self.search.text().strip() == self.last_query
            )
        )

    def select_match(self):
        if not self.select_result.isEnabled() or self.busy or not self.canvas.data:
            return
        from .matches import choices

        matches = choices(self.canvas.data["words"], self.canvas.hits, self.last_query)
        if not matches:
            self.notify("Search for complete words to select an exact match.")
            return
        current = self.canvas.selected
        pos = (matches.index(current) + 1) % len(matches) if current in matches else 0
        self.canvas.selected = matches[pos]
        word = matches[pos][0]
        self.canvas.selection.emit()
        self.canvas.update()
        viewport = self.paper.viewport()
        left = round((word[0] + word[2]) * self.zoom / 2) - viewport.width() // 2
        top = round((word[1] + word[3]) * self.zoom / 2) - viewport.height() // 2
        if self.flow:
            self.flow.arrange(self.flow.geometry_map.top(self.index) + top, left)
        else:
            self.paper.horizontalScrollBar().setValue(left)
            self.paper.verticalScrollBar().setValue(top)
        noun = "word" if len(matches[pos]) == 1 else "phrase"
        self.notify(f"Selected {noun} {pos + 1} of {len(matches)} on page {self.index + 1}.")

    def find_pages(self):
        self.find(1, all_pages=True)

    def find(self, direction, *, exact=None, all_pages=False):
        text = self.search.text().strip()
        if not text or not self.path or self.busy or self.bridge.dead:
            return
        start = self.index + (direction if text == self.last_query else 0)
        request = dict(index=start, query=text, direction=direction, slice_ms=45)
        pages = None
        if all_pages:
            from .search_pages import PageMatches

            pages = PageMatches(self, text)
            request.update(index=0, direction=1, all_pages=True, offset=0)
        elif exact is not None:
            request["index"] = exact
        epoch = self.model.epoch
        self.searching = True
        self.stop_search = False
        motion = self.flow.motion if self.flow is not None else None
        moving_until = 0.0

        def stopped(reason):
            self.searching = False
            self.notify(reason)
            self.controls()
            self.navigation.resume()

        def found(data):
            nonlocal motion, moving_until
            if self.stop_search or epoch != self.model.epoch or text != self.search.text().strip():
                stopped("Search cancelled.")
                return
            if pages is not None:
                try:
                    pages.extend(data)
                except ValueError as exc:
                    self.error(str(exc))
                    return
            if exact is not None and (data.get("index") != exact or not data.get("hits")):
                stopped("That page no longer matches. Run Find pages again.")
                return
            if "resume" in data:
                self.busy = True
                self.progress(data["resume"], data["total"])
                self.controls()
                request["offset"] = data["resume"]
                # Yield faster while the viewport moves. Keep long runs when
                # stationary so large scans need fewer worker round trips.
                current = self.flow.motion if self.flow is not None else None
                now = time.monotonic()
                if current is not None and current != motion:
                    moving_until = now + 0.080
                    # An adjacent preview can finish before the next wheel
                    # input. Leave queued foreground and visible work first.
                    if self.ready and not self.navigation.distant and not self.bridge.queue:
                        self.flow.fill(idle=True)
                request["slice_ms"] = 12 if now < moving_until else 45
                motion = current
                self.bridge.submit("find", continued, **request)
                return
            self.searching = False
            self.controls()
            if pages is not None:
                self.navigation.resume()
                self.present(lambda: pages.show(self))
                return
            self.last_query = text
            if data["hits"]:
                self.goto(data["index"], data["hits"])
                if exact is not None:
                    self.notify(
                        f"Matching text on page {exact + 1:,}. Enter moves to the next matching page."
                    )
                    self.search.setFocus()
                else:
                    total = len(data["hits"])
                    unit = "match" if total == 1 else "matches"
                    if " " in text:
                        unit = "highlight" if total == 1 else "highlights"
                    self.notify(
                        f"{total} {unit} on page {self.index + 1}. Enter moves to the next matching page."
                    )
            else:
                self.canvas.hits = []
                self.match_controls()
                self.canvas.update()
                self.notify("No matching text. Scans may need OCR.")
                self.navigation.resume()

        def continued(data):
            self.busy = False
            found(data)

        self.job("find", found, "Finding pages" if all_pages else "Searching", **request)

    def build_pages_menu(self):
        menu = QMenu(self)
        menu.addAction("Duplicate page", lambda: self.edit("duplicate"))
        menu.addAction("Move page…", self.move_page)
        menu.addAction("Organise pages…", self.organise_pages)
        reverse = menu.addAction("Reverse pages…", self.reverse_pages)
        reverse.setEnabled(self.state.get("count", 0) > 1)
        menu.addAction("Delete page", lambda: self.edit("delete"))
        menu.addSeparator()
        menu.addAction("Crop page…", self.crop_page)
        menu.addAction("Resize page…", self.resize_page)
        menu.addAction("Page background…", self.edit_background)
        menu.addAction("Edit table row…", self.edit_table_row)
        menu.addAction("Edit page links…", self.edit_links)
        menu.addAction("Layer visibility…", self.edit_visibility)
        menu.addAction("Edit vector path…", self.edit_vector)
        signature = menu.addAction("Add visual signature…", self.visual_signature)
        signature.setEnabled(
            bool(
                self.editor
                and self.ready
                and self.state.get("can_copy")
                and not self.state.get("reason")
            )
        )
        menu.addAction("Check scan orientation…", self.scan_orientation)
        menu.addAction("Straighten scan…", self.straighten)
        if self.state.get("numbered"):
            for action in menu.actions():
                if not action.isSeparator():
                    action.setEnabled(False)
                    action.setToolTip(
                        "Undo page numbers, headers and footers to edit content or page order."
                    )
        history = menu.addAction("Edit history\u2026", self.edit_history)
        history.setEnabled(
            bool(
                self.ready
                and self.state.get("can_copy")
                and (self.state.get("undo") or self.state.get("redo"))
            )
        )
        versions = menu.addAction("Saved versions\u2026", self.saved_versions)
        versions.setEnabled(self.ready and self.state.get("can_copy", False))
        numbers = menu.addAction("Page numbers…", self.number_pages)
        numbers.setEnabled(self.ready and self.state.get("can_copy", False))
        furniture = menu.addAction("Headers and footers…", self.page_furniture)
        furniture.setEnabled(numbers.isEnabled())
        menu.addAction("Watermark…", self.watermark).setEnabled(numbers.isEnabled())
        menu.addAction("Remove running text…", self.remove_running_text).setEnabled(
            numbers.isEnabled()
        )
        review = menu.addAction("Find blank and repeated pages…", self.review_pages)
        review.setEnabled(self.ready and self.state.get("can_copy", False))
        menu.addSeparator()
        append = menu.addAction("Append PDF…", self.append)
        append.setEnabled(not self.state.get("numbered"))
        insert = menu.addAction("Insert pages from PDF…", self.insert_pages)
        insert.setEnabled(append.isEnabled())
        menu.addAction("Extract pages…", lambda: self.export_as("pdf"))
        menu.addAction("Split into files…", self.split_pages)
        menu.addAction("Compress PDF…", self.compress_pdf)
        return menu

    def pages(self):
        menu = self.build_pages_menu()
        menu.exec(
            self.pages_button.mapToGlobal(self.pages_button.rect().bottomLeft())
            if self.pages_button.isVisible()
            else self.edit_tools.mapToGlobal(self.edit_tools.rect().bottomLeft())
        )
        menu.deleteLater()

    def saved_versions(self):
        from .versions import start

        start(self)

    def edit_history(self):
        from .revisions import start

        start(self)

    def number_pages(self):
        from .number_pages import start

        start(self)

    def watermark(self):
        from .watermark import add

        add(self)

    def remove_running_text(self):
        from .watermark import remove

        remove(self)

    def page_furniture(self):
        from .page_furniture import start

        start(self)

    def review_pages(self):
        from .page_review import start

        start(self)

    def resize_page(self):
        from .page_resize import start

        start(self)

    def crop_page(self):
        from .page_crop import start

        start(self)

    def reverse_pages(self):
        from .extract_choice import choose

        if not self.editor or not self.ready or self.state.get("count", 0) < 2:
            return
        span = choose(self, fmt="reverse")
        if (
            span
            and self.editor
            and not self.bridge.stopping
            and not self.print_job
            and (not self.workspace or self.workspace.current() is self)
        ):
            self.edit("reverse", first=span["first"], last=span["last"] - 1)

    def organise_pages(self):
        from .organise import start

        start(self)

    def move_page(self):
        target, ok = QInputDialog.getInt(
            self, "Move page", "New position", self.index + 1, 1, self.state["count"]
        )
        if ok and target != self.index + 1:
            self.edit("move", target=target - 1)

    def insert_pages(self):
        from .insert_choice import start

        start(self)

    def append(self):
        path = QFileDialog.getOpenFileName(self, "Append pages from PDF", "", "PDF (*.pdf)")[0]
        if path:
            self.edit("append", path=path)

    def split_pages(self):
        from .split_choice import start

        start(self)

    def replace_text(self):
        from .text_choice import start

        start(self)

    def edit_background(self):
        from .background import start

        start(self)

    def edit_table_row(self):
        from .table_row import start

        start(self)

    def edit_links(self):
        from .edit_links import start

        start(self)

    def edit_visibility(self):
        from .visibility import start

        start(self)

    def edit_vector(self):
        from .vectors import start

        start(self)

    def image_dialog(self):
        if not self.ready or self.busy or self.state["reason"]:
            return
        target = self.path, self.index, self.state["revision"], self.model.epoch

        def choose(data):
            from .image_choice import show

            current = self.path, self.index, self.state.get("revision"), self.model.epoch
            if not self.ready or self.busy or self.state.get("reason") or target != current:
                self.notify("The page changed. Choose Edit image again.")
                return
            show(self, data["images"])

        self.job("images", choose, "Reading images", index=self.index)

    def scan(self):
        from .recognition import LANGUAGES, review

        if self.canvas.data.get("reviewable"):
            target = self.path, self.model.epoch, self.state["revision"], self.index
            self.job(
                "ocr_words",
                lambda result: review(self, result, target),
                "Reading OCR words",
                index=self.index,
            )
            return

        language, ok = QInputDialog.getItem(
            self, "Recognise page", "Language of the scan", list(LANGUAGES), 0, False
        )
        if ok:
            self.edit("ocr", language=LANGUAGES[language])

    def straighten(self):
        from .straighten import start

        start(self)

    def scan_orientation(self):
        from .scan_orientation import check

        check(self)

    def scan_range(self):
        from .recognition import choose_range

        choose_range(self)

    def page_range(self):
        first, ok = QInputDialog.getInt(self, "Page range", "First page", 1, 1, self.state["count"])
        if not ok:
            return
        last, ok = QInputDialog.getInt(
            self, "Page range", "Last page", self.state["count"], first, self.state["count"]
        )
        if ok:
            return dict(first=first - 1, last=last)

    def compress_pdf(self):
        from .compress_pdf import start

        start(self)

    def build_export_menu(self):
        menu = QMenu(self)
        for fmt in EXPORT_FORMATS:
            if fmt != "PDF":  # Already available as Extract pages.
                menu.addAction(fmt, lambda name=fmt: self.export_as(name.lower()))
        return menu

    def export_dialog(self):
        from . import extract_choice

        initial = extract_choice.revision(self)
        choices = list(EXPORT_FORMATS)
        value, ok = QInputDialog.getItem(
            self,
            "Export",
            "PNG, JPEG, SVG and lossless WebP export the current page. "
            "XLSX, ODS and CSV review one ruled table on the current page.\n"
            "PDF, DOCX, ODT, PPTX, ODP, EPUB, HTML, Markdown (MD), TIFF, TXT and JSON use a page range.\n"
            "TIFF saves 144 dpi RGB page images with lossless compression.",
            choices,
            0,
            False,
        )
        if ok and extract_choice.current(self, initial):
            self.export_as(value.lower())

    def export_as(self, fmt):
        if fmt in ("xlsx", "ods", "csv"):
            from .table_choice import start

            start(self, fmt=fmt)
            return
        from . import extract_choice

        initial = extract_choice.revision(self)
        if fmt in ("pdf", "docx", "odt", "md", "pptx", "odp", "epub", "html"):
            pages = extract_choice.choose(self, fmt=fmt)
        elif fmt in ("png", "jpeg", "webp", "svg"):
            pages = dict(first=self.index, last=self.index + 1)
        else:
            pages = self.page_range()
        if pages and extract_choice.current(self, initial):
            path = self.output_path(fmt, "export")
            if path:
                if not extract_choice.current(self, initial):
                    return

                def exported(result):
                    note = ""
                    if fmt in ("pptx", "odp") and result.get("pictures"):
                        pictures = result["pictures"]
                        note = (
                            "Pages saved as pictures include "
                            + ", ".join(map(str, pictures[:15]))
                            + (". " if len(pictures) <= 15 else " and more. ")
                        )
                    self.notify(note + "Exported " + path)

                self.job(
                    "export",
                    exported,
                    {
                        "pdf": "Preparing PDF",
                        "tiff": "Exporting TIFF",
                        "docx": "Exporting DOCX",
                        "odt": "Exporting ODT",
                        "epub": "Exporting EPUB",
                        "html": "Exporting HTML",
                        "pptx": "Creating PowerPoint slides",
                        "odp": "Creating ODP slides",
                        "md": "Exporting Markdown",
                    }.get(fmt, "Exporting"),
                    fmt=fmt,
                    path=path,
                    **pages,
                )

    def show_slides(self):
        if (
            self.presentation is not None
            or not self.slides_button.isEnabled()
            or not self.ready
            or self.busy
            or self.print_job
            or self.bridge.dead
            or self.bridge.stopping
            or not self.navigation.active()
        ):
            return
        from .presentation import Presentation

        self.presentation = Presentation(self)
        self.navigation.pause()
        self.presentation.begin()

    def read_aloud(self):
        from .read_aloud import start

        start(self)

    def show_form_fields(self):
        from .form_fields import start

        start(self)

    def translation(self):
        if not self.ready or self.busy or not self.state.get("can_copy"):
            return
        index = self.index
        target = self.path, self.model.epoch, self.state["revision"]
        selection = tuple(self.canvas.selected)

        def current():
            return (
                self.ready
                and not self.busy
                and not self.bridge.dead
                and self.navigation.active()
                and self.state.get("can_copy")
                and target == (self.path, self.model.epoch, self.state.get("revision"))
                and index == self.index
                and selection == tuple(self.canvas.selected)
            )

        choices = ["English to Spanish", "Spanish to English"]
        choice, ok = QInputDialog.getItem(
            self, "Offline translation", "Language pair", choices, 0, False
        )
        if not ok:
            return
        pair = "en-es" if choice == choices[0] else "es-en"
        scopes = [
            "Selected text" if self.canvas.selected else "Current page",
            "Page range or whole document to bilingual HTML",
            "Bilingual HTML with page images",
            "Glossary for this document…",
        ]
        message = "Content\nExtracted pages can include hidden text. Review before sharing."
        terms = self.glossaries.get(pair, [])
        if terms:
            message += f"\n{choice} glossary in this tab · {len(terms)} active"
        scope, ok = QInputDialog.getItem(self, "Offline translation", message, scopes, 0, False)
        if not ok:
            return
        if not current():
            self.notify("The page or selection changed. Translate again.")
            return
        if scope == scopes[3]:
            from .glossary import start

            start(self, pair)
            return
        options = {"glossary": terms} if terms else {}
        if scope in scopes[1:3]:
            illustrated = scope == scopes[2]
            pages = self.page_range()
            if pages:
                path = self.output_path("html", "illustrated" if illustrated else "bilingual")
                if path:
                    if not current():
                        self.notify("The page or selection changed. Translate again.")
                        return
                    self.job(
                        "bilingual",
                        lambda _: self.notify("Exported " + path),
                        "Translating",
                        path=path,
                        pair=pair,
                        illustrated=illustrated,
                        **options,
                        **pages,
                    )
        else:
            text = self.canvas.text()

            def review(data):
                from .review_translation import show

                if not current():
                    self.notify("The page or selection changed. Translate again.")
                    return
                show(self, data, pair, index, bool(text))

            self.job(
                "translate", review, "Translating", index=index, text=text, pair=pair, **options
            )


def launch(editor, worker=None):
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    from .workspace import Workspace

    window = Workspace(editor, worker=worker)
    window.show()
    files = sys.argv[1:]
    if files:
        QTimer.singleShot(0, lambda: window.open_paths(files))
    sys.exit(app.exec())
