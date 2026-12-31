"""On-demand command search. No document content or recent-file lookup."""

from dataclasses import dataclass

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)
from shiboken6 import isValid

from .table_selection import RowTable, selected_index
from .theme import FocusDialog

# Discovery terms only. The actual command always comes from the active tab.
ALIASES = {
    "Pages": "organise organize",
    "Export": "convert",
    "Move page": "reorder",
    "Organise pages": "organize drag drop move copy selection reorder",
    "Edit history": "undo redo earlier version restore change steps",
    "Watermark": "draft opacity angle text",
    "Remove running text": "remove watermark header footer",
    "Headers and footers": "header footer running text margin page total template",
    "Page numbers": "numbering header footer prefix suffix pad pages",
    "Reverse pages": "reorder backwards",
    "Resize page": "paper dimensions scale fit sheet letter A4",
    "Append PDF": "merge combine",
    "Insert pages from PDF": "import range before after",
    "Extract pages": "export pdf",
    "Find blank and repeated pages": "duplicate pages empty",
    "Open original in another window": "second view",
    "Draw freehand": "pen pencil ink sketch scribble annotate",
    "Add sticky note": "popup comment pin annotate",
    "Next page with comments": "next annotation mark note",
    "All comments": "document search filter annotations notes drawings highlights",
    "Previous page with comments": "previous annotation mark note",
    "Compress PDF": "optimise optimize reduce file size smaller lossless",
    "Batch processing": "workflow multiple documents automate queue",
    "Compare PDFs": "compare versions differences diff revisions",
    "Compare PDFs with shifted pages": "align inserted deleted pages diff revisions",
    "DOCX": "word",
    "MD": "markdown",
    "EPUB": "ebook electronic book chapters",
    "HTML": "web page webpage static document",
    "PPTX": "powerpoint slides presentation",
    "ODP": "opendocument impress slides presentation",
    "ODT": "opendocument writer text",
    "ODS": "opendocument calc spreadsheet table",
    "XLSX": "excel spreadsheet table",
    "CSV": "comma separated values table",
    "TXT": "plain text",
    "JPEG": "jpg picture",
    "WebP": "web picture lossless",
    "TIFF": "tif",
    "Straighten scan": "deskew tilt correct angle",
    "OCR page": "scan recognise recognize",
    "OCR range": "scan recognise recognize",
    "Save a new PDF": "ctrl+s",
    "Page background": "paper color tint opacity remove backdrop",
    "Edit table row": "cell grid text column values",
    "Edit page links": "add remove internal hyperlink rectangle destination",
    "Layer visibility": "show hide optional content groups OCG",
    "Edit vector path": "move rotate scale delete shape line curve drawing object opacity blend transparency",
    "Add visual signature": "sign electronic ink handwritten autograph initials",
    "Edit image": "crop replace picture photo opacity blend transparency",
    "Bookmarks": "outline table of contents",
    "Find text": "search document",
    "Customise toolbars": "customize settings buttons layout reorder hide show",
    "Form fields": "fill checkbox radio dropdown",
    "Mark selected text and add a comment": "strikeout strikethrough underline annotate",
    "Replace text": "change type reflow paragraph font spacing",
    "Read aloud": "speak voice",
    "Show or hide pages": "sidebar thumbnails",
    "Translate": "bilingual glossary language",
    "Switch colour theme": "light dark color",
    "Night reading": "invert dark contrast",
    "Continuous scrolling": "flow layout",
    "Present slides": "presentation fullscreen ctrl+l",
    "Rotate anticlockwise": "counterclockwise left",
    "Rotate clockwise": "right",
}


def live(win):
    return (
        isValid(win)
        and win.isVisible()
        and win.navigation.active()
        and not (win.busy or win.print_job or win.bridge.stopping or win.bridge.dead)
        and (not win.path or win.ready)
    )


def context(win):
    return (
        win.workspace,
        win.open_generation,
        win.model.epoch,
        win.navigation.generation,
        win.key,
        win.index,
        win.canvas,
        win.editor,
        id(win.canvas.selected),
        id(win.canvas.hits),
    )


@dataclass
class Command:
    group: str
    name: str
    key: str
    button: QPushButton
    action: QAction | None = None

    def reason(self, win):
        button = self.button
        if not isValid(button) or self.action is not None and not isValid(self.action):
            return "Unavailable"
        if self.group == "Find":
            if not win.path:
                return "Open a PDF"
            if not win.search_row.isVisibleTo(win):
                return "Open Find"
            if self.name != "Close search" and not win.search.text().strip():
                return "Enter a search"
        available = button.isVisibleTo(win) or (
            button.property("toolbarHidden") and button.parentWidget().isVisibleTo(win)
        )
        if available and button.isEnabled():
            if self.action is None or self.action.isVisible() and self.action.isEnabled():
                return ""
        if not win.path:
            return "Open a PDF"
        if button is win.print_button and not win.state.get("can_print"):
            return "Printing restricted"
        if (
            button in (win.select_result, win.translate, win.form_fields, win.comments, win.narrate)
            or self.name == "Zoom to selection"
        ) and not win.state.get("can_copy"):
            return "Copying restricted"
        if self.group in ("Editor", "Pages", "Export"):
            if win.state.get("reason"):
                return "Read-only PDF"
            if not win.editor:
                return "Switch to Editor"
            if self.name == "Reverse pages…" and win.state["count"] < 2:
                return "Need two pages"
            if button is win.scan_button and (win.canvas.data or {}).get("shared_layer"):
                return "Shared OCR layer"
        if self.group == "Find":
            return "Find a match"
        if button is win.prev and not win.index:
            return "First page"
        if button is win.next:
            return "Last page"
        if button is win.form_fields:
            return "No form fields"
        if button is win.comments and self.action is not None:
            return "First page" if self.name.startswith("Previous") else "Last page"
        if win.state.get("reason") and self.name != "Zoom to selection":
            return "Read-only PDF"
        if button is win.undo or button is win.redo:
            return "Nothing to " + self.name.lower()
        if button in (win.highlight, win.mark_text_button, win.replace) or self.name.startswith(
            "Zoom to selection"
        ):
            return "Select words"
        return "Unavailable"

    def match(self, query):
        name = self.name.rstrip("…")
        title = name.casefold()
        caption = self.button.text().rstrip("…").casefold() if self.action is None else ""
        aliases = ALIASES.get(name, "")
        tokens = f"{title} {self.key} {self.group} {aliases} {caption}".casefold()
        if not all(term in tokens for term in query.split()):
            return None
        # The Find bar's "Next" and "Previous" buttons mean matches.
        # Their short captions should not outrank page turns while hidden.
        if query and (
            query in (title, self.key.casefold()) or query == caption and self.group != "Find"
        ):
            return 0
        if title.startswith(query):
            return 1
        if query in aliases.split():
            return 2
        return 3 if query in title else 4


def subcommands(menu, group, button):
    for action in menu.actions():
        title, _, key = action.text().partition("\t")
        if not title or title.rstrip("…") in ("Fit page", "Find command"):
            continue
        if group == "Zoom" and "%" in title:
            title = "Zoom " + title
        yield Command(group, title, key, button, action)


def commands(win, menus):
    builders = {
        "Pages": ("Pages", win.build_pages_menu),
        "Export": ("Export", win.build_export_menu),
        "Tabs and windows": ("Tabs", win.build_documents_menu),
        "Comments": ("Review", win.build_comment_menu),
    }
    rows = (
        ("File", win.open_button.parentWidget()),
        ("Reader", win.tools),
        ("Editor", win.edit_tools),
        ("Find", win.search_row),
        ("Review", win.comments.parentWidget()),
    )
    for group, row in rows:
        for i in range(row.layout().count()):
            b = row.layout().itemAt(i).widget()
            if not isinstance(b, QPushButton) or b in (win.cancel, win.percent):
                continue
            if b is win.repair_button and not win.state.get("can_repair"):
                continue
            if b is win.create_button and not win.path:
                b = win.welcome_create
            if b is win.documents_menu and not win.workspace:
                continue
            title, _, key = b.accessibleName().partition("   ")
            if b is win.switch:
                title = b.toolTip()
            elif b is win.batch_scan:
                title = b.text()
            elif group == "Find" and title in ("Next", "Previous"):
                title += " match"
            if not key:
                key = b.toolTip().partition("   ")[2].partition("\n")[0]
            yield Command(group, title, key, b)
            if title in builders:
                area, build = builders[title]
                menu = build()
                menus.append(menu)
                yield from subcommands(menu, area, b)
    if win.path and win.percent.isEnabled():
        win.zoom_choices()
        yield from subcommands(win.percent.menu(), "Zoom", win.percent)


class Results(QAbstractTableModel):
    def __init__(self, dialog, win):
        super().__init__(dialog)
        self.win, self.rows = win, []
        self.all = list(commands(win, dialog.menus))

    def filter(self, text):
        query = text.strip().casefold()
        query = query.removesuffix("…").removesuffix("...") or query
        hits = []
        if not self.win.path:
            first = ("Open PDF", "Create PDF", "Tabs and windows")
        elif self.win.canvas.selected:
            first = ("Replace text", "Mark selected text and add a comment", "Translate")
        elif self.win.search_row.isVisible():
            first = ("Select match", "Find pages", "Find text")
        elif self.win.editor:
            first = ("Pages", "Edit image", "Export")
        else:
            first = ("Find text", "Bookmarks", "Fit width")
        for c in self.all:
            score = c.match(query)
            if score is not None:
                # Direct names outrank aliases, even when currently unavailable.
                rank = first.index(c.name) if c.name in first else len(first)
                hits.append(((score, bool(c.reason(self.win)), rank), c))
        self.beginResetModel()
        self.rows = [c for _, c in sorted(hits, key=lambda pair: pair[0])]
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 3

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return ("Area", "Command", "Shortcut or requirement")[section]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.AccessibleTextRole,
            Qt.ItemDataRole.ToolTipRole,
        ):
            c = self.rows[index.row()]
            reason = c.reason(self.win)
            check = c.action if c.action is not None else c.button
            suffix = (
                "  ·  On" if isValid(check) and check.isCheckable() and check.isChecked() else ""
            )
            return (c.group, c.name + suffix, reason or c.key)[index.column()]


class Palette(FocusDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.expected = context(win)
        self.menus = []
        self.setWindowTitle("Command palette")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        screen = win.screen().availableGeometry()
        self.resize(min(650, screen.width() - 24), min(442, screen.height() - 56))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        self.query = QLineEdit()
        self.query.setAccessibleName("Find a command")
        self.query.setPlaceholderText("Find a command or shortcut")
        self.query.setClearButtonEnabled(True)
        self.query.setMaxLength(128)
        layout.addWidget(self.query)
        self.table = RowTable()
        self.table.setAccessibleName("Commands")
        self.table.setAccessibleDescription(
            "Choose with arrows. Enter runs the selected command. Escape closes."
        )
        self.model = Results(self, win)
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(33)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTabKeyNavigation(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.resizeSection(0, 70)
        header.resizeSection(2, 170)
        layout.addWidget(self.table)
        actions = QHBoxLayout()
        self.note = QLabel()
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setObjectName("note")
        actions.addWidget(self.note, 1)
        self.run = QPushButton("Run command")
        self.run.setObjectName("primary")
        self.run.clicked.connect(self.accept)
        close = QPushButton("Cancel")
        close.clicked.connect(self.reject)
        for button in (self.run, close):
            button.setAutoDefault(False)
            button.installEventFilter(self)
            actions.addWidget(button)
        layout.addLayout(actions)
        self.table.doubleClicked.connect(self.accept)
        self.table.selectionModel().selectionChanged.connect(self.description)
        self.query.textChanged.connect(self.filter)
        self.query.installEventFilter(self)
        self.table.installEventFilter(self)
        win.model.modelReset.connect(self.invalidate)
        win.bridge.fatal.connect(self.invalidate)
        win.canvas.selection.connect(self.invalidate)
        win.search.textChanged.connect(self.invalidate)
        if win.workspace:
            win.workspace.tabs.currentChanged.connect(self.invalidate)
        self.query.setFocus()
        self.filter("")

    def current(self):
        row = selected_index(self.table).row()
        return self.model.rows[row] if 0 <= row < len(self.model.rows) else None

    def invalidate(self):
        # A signal can arrive after acceptance but before the queued click.
        # Do not snapshot selected words or the text in the Find field.
        self.expected = None
        if self.isVisible():
            self.reject()

    def filter(self, text):
        self.model.filter(text)
        self.table.setCurrentIndex(self.model.index(0, 1))
        self.table.scrollToTop()
        self.description()

    def description(self):
        command = self.current()
        reason = (
            command.reason(self.win)
            if command
            else ("Select a command" if self.model.rows else "No matching commands")
        )
        self.run.setEnabled(not reason)
        count = len(self.model.rows)
        self.note.setText(
            reason
            or f"{count} command{'s' if count != 1 else ''}  ·  Arrows to choose, Enter to run"
        )

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if not event.isAutoRepeat():
                    if isinstance(obj, QPushButton):
                        obj.click()
                    else:
                        self.accept()
                return True
            if obj is self.query:
                row = selected_index(self.table).row()
                last = len(self.model.rows) - 1
                moves = {
                    Qt.Key.Key_Up: row - 1,
                    Qt.Key.Key_Down: row + 1,
                    Qt.Key.Key_PageUp: row - 8,
                    Qt.Key.Key_PageDown: row + 8,
                }
                if event.modifiers() == Qt.KeyboardModifier.ControlModifier:
                    moves.update({Qt.Key.Key_Home: 0, Qt.Key.Key_End: last})
                if key in moves and last >= 0:
                    self.table.setCurrentIndex(self.model.index(max(0, min(last, moves[key])), 1))
                    return True
        return super().eventFilter(obj, event)

    def accept(self):
        command = self.current()
        win, expected = self.win, self.expected
        if not self.isVisible() or not live(win) or context(win) != expected:
            self.reject()
            return
        if not command or command.reason(win):
            self.description()
            return

        # The ephemeral menus own their QActions. Keep them alive across
        # closing the dialog, then use the same handlers as the real menus.
        menus, self.menus = self.menus, []

        def invoke():
            try:
                if (
                    self.expected is expected
                    and live(win)
                    and context(win) == expected
                    and not command.reason(win)
                    and not QApplication.activePopupWidget()
                    and not QApplication.activeModalWidget()
                    and QApplication.applicationState() == Qt.ApplicationState.ApplicationActive
                    and QApplication.activeWindow() in (None, win.window())
                ):
                    if command.action is not None:
                        command.action.trigger()
                    else:
                        command.button.click()
            finally:
                release(menus)

        super().accept()
        if isValid(win):
            QTimer.singleShot(0, win, invoke)

    def done(self, result):
        release(self.menus)
        super().done(result)


def release(menus):
    for menu in menus:
        if isValid(menu):
            menu.deleteLater()
    menus.clear()


def start(win):
    if not live(win) or QApplication.activeModalWidget() or QApplication.activePopupWidget():
        return
    if win.page.hasFocus() and win.page.isModified():
        win.page.clearFocus()
        if not live(win):
            return
    palette = Palette(win)
    palette.open()
    return palette
