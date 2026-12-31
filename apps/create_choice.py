"""Create a separate PDF. The user decides whether to open it afterwards."""

import os
import re
from pathlib import Path

from PySide6.QtCore import QEvent, QRectF, QSize, QStandardPaths, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .theme import icon

MAX_PAGES = 1000
SIZES = {"A4": ("210", "297"), "Letter": ("215.9", "279.4")}


def label(text, key=""):
    item = QLabel()
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setText(text)
    item.setObjectName(key)
    item.setWordWrap(True)
    return item


def action(title, kind="tool"):
    button = QPushButton(title)
    button.setObjectName(kind)
    return button


class Sheet(QWidget):
    """A scale cue for the chosen trim dimensions, independent of PDF rendering."""

    ratio = None

    def paintEvent(self, event):
        if not self.ratio:
            return
        w = min(self.width() - 16, (self.height() - 16) * self.ratio)
        h = w / self.ratio
        rect = QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.fillRect(rect.translated(3, 4), QColor(70, 95, 115, 36))
            painter.setBrush(Qt.GlobalColor.white)
            painter.setPen(QColor("#98aebe"))
            painter.drawRect(rect)


class BlankPages(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.paper = QComboBox()
        self.paper.addItems([*SIZES, "Custom"])
        self.orientation = QComboBox()
        self.orientation.addItems(["Portrait", "Landscape"])
        self.page_width = QLineEdit()
        self.page_height = QLineEdit()
        self.count = QLineEdit("1")
        self.sheet = Sheet()
        self.sheet.setMinimumSize(130, 152)
        self.custom = ("210", "297")
        form = QGridLayout(self)
        form.setContentsMargins(0, 4, 0, 4)
        form.setColumnStretch(1, 1)
        form.setColumnStretch(2, 1)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(3)
        for row, (title, control) in enumerate(
            (
                ("Paper size", self.paper),
                ("Orientation", self.orientation),
                ("Width (mm)", self.page_width),
                ("Height (mm)", self.page_height),
                ("Pages (1–1,000)", self.count),
            )
        ):
            control.setAccessibleName(title)
            form.addWidget(label(title), row, 0)
            form.addWidget(control, row, 1)
        form.addWidget(self.sheet, 0, 2, 5, 1)
        self.note = label("", "subtitle")
        form.addWidget(self.note, 5, 0, 1, 3)
        self.paper.currentTextChanged.connect(self.preset)
        self.orientation.currentIndexChanged.connect(self.orient)
        self.page_width.textChanged.connect(self.sync)
        self.page_height.textChanged.connect(self.sync)
        self.count.textChanged.connect(lambda: self.changed.emit())
        self.preset(self.paper.currentText())

    def preset(self, name):
        self.note.setText(
            "Choose Custom to enter paper dimensions in millimetres."
            if name in SIZES
            else "Enter dimensions in millimetres. Changing orientation swaps width and height."
        )
        for field in (self.page_width, self.page_height):
            field.setReadOnly(name in SIZES)
        self.set_dimensions(*SIZES.get(name, self.custom))
        self.orient(self.orientation.currentIndex())

    def set_dimensions(self, width, height):
        for field, value in ((self.page_width, width), (self.page_height, height)):
            field.blockSignals(True)
            field.setText(value)
            field.blockSignals(False)

    def dimensions(self):
        values = []
        for field in (self.page_width, self.page_height):
            text = field.text().strip().replace(",", ".")
            if not re.fullmatch(r"[0-9]+(?:\.[0-9]*)?", text):
                return None
            points = float(text) * 72 / 25.4
            if not 10 <= points <= 14400:
                return None
            values.append(points)
        return values

    def orient(self, index):
        size = self.dimensions()
        if size and (size[0] > size[1]) != bool(index):
            self.set_dimensions(self.page_height.text(), self.page_width.text())
        self.sync()

    def sync(self):
        if not self.page_width.isReadOnly():
            self.custom = self.page_width.text(), self.page_height.text()
        size = self.dimensions()
        if size and size[0] != size[1]:
            self.orientation.blockSignals(True)
            self.orientation.setCurrentIndex(int(size[0] > size[1]))
            self.orientation.blockSignals(False)
        self.sheet.ratio = size[0] / size[1] if size else None
        self.sheet.update()
        self.changed.emit()

    def options(self):
        size = self.dimensions()
        if not size:
            raise ValueError("Enter dimensions from 3.528 to 5,080 mm.")
        text = self.count.text().strip()
        if not re.fullmatch(r"[0-9]{1,4}", text) or not 1 <= int(text) <= MAX_PAGES:
            raise ValueError("Enter a page count from 1 to 1,000.")
        return dict(blank=dict(width=size[0], height=size[1], count=int(text)))


class ImageList(QListWidget):
    def sizeHint(self):
        # Reserve room for the list when measuring the wrapped notices below it.
        return QSize(super().sizeHint().width(), self.minimumHeight())


class ImagePages(QScrollArea):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        self.add = action("Add images…", "languageChoice")
        self.up = action("Move up")
        self.down = action("Move down")
        self.remove = action("Remove")
        tools = QHBoxLayout()
        tools.addWidget(self.add)
        tools.addStretch()
        for button in (self.up, self.down, self.remove):
            tools.addWidget(button)
        layout.addLayout(tools)
        layout.addWidget(
            label("Files appear from top to bottom. Moving a TIFF moves all its frames together.")
        )
        self.files = ImageList()
        self.files.setAccessibleName("Image order")
        self.files.setUniformItemSizes(True)
        self.files.setMinimumHeight(84)
        layout.addWidget(self.files, 1)
        layout.addWidget(
            label(
                "Use single-frame JPEG, PNG or WebP, or a TIFF. Choose RGB or grayscale "
                "up to 8 bits per channel. PNG and WebP support transparency. "
                "JPEGs retain metadata, including location if present. "
                "Page size uses embedded resolution or 96 dpi.",
                "subtitle",
            )
        )
        layout.addWidget(
            label(
                "Up to 1,000 pages including TIFF frames. 50 MP per frame, 64 MiB per file and 512 MiB total.",
                "subtitle",
            )
        )
        self.add.clicked.connect(self.choose)
        self.up.clicked.connect(lambda: self.shift(-1))
        self.down.clicked.connect(lambda: self.shift(1))
        self.remove.clicked.connect(self.drop)
        self.files.itemSelectionChanged.connect(self.controls)
        self.order_keys = {
            (Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier): ("Alt+Up", self.up),
            (Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier): ("Alt+Down", self.down),
            (Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier): ("Delete", self.remove),
        }
        for shortcut, button in self.order_keys.values():
            button.setToolTip(f"{button.text()}   {shortcut}")
        self.files.installEventFilter(self)
        self.setWidget(content)
        self.controls()

    def eventFilter(self, watched, event):
        # Handle the list's own keys synchronously. A dialog-wide shortcut
        # could remove a file even while focus was on Add images.
        if watched is self.files and event.type() in (
            QEvent.Type.ShortcutOverride,
            QEvent.Type.KeyPress,
        ):
            modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
            binding = self.order_keys.get((event.key(), modifiers))
            if binding is not None:
                event.accept()
                if event.type() == QEvent.Type.KeyPress:
                    binding[1].click()
                return True
        return super().eventFilter(watched, event)

    def selected_row(self):
        # Accessibility selection can change independently of the keyboard cursor.
        items = self.files.selectedItems()
        return self.files.row(items[0]) if len(items) == 1 else -1

    def controls(self):
        count, row = self.files.count(), self.selected_row()
        self.add.setEnabled(count < MAX_PAGES)
        self.up.setEnabled(row > 0)
        self.down.setEnabled(0 <= row < count - 1)
        self.remove.setEnabled(row >= 0)

    def number(self, start, end):
        for i in range(start, end):
            item = self.files.item(i)
            path = Path(item.data(Qt.ItemDataRole.UserRole))
            item.setText(f"{i + 1:>3}    {path.name}    ·    {path.parent.name}")
        self.controls()
        self.changed.emit()

    def choose(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Add images in page order",
            "",
            "JPEG, PNG, WebP and TIFF (*.jpg *.jpeg *.png *.webp *.tif *.tiff)",
        )
        start = self.files.count()
        if not paths:
            return
        if start + len(paths) > MAX_PAGES:
            QMessageBox.warning(
                self, "Too many images", f"Add up to {MAX_PAGES - start:,} more images."
            )
            return
        for path in paths:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, path)
            self.files.addItem(item)
        self.files.setCurrentRow(start)
        self.number(start, self.files.count())
        self.files.setFocus()

    def shift(self, delta):
        row = self.selected_row()
        destination = row + delta
        if row >= 0 and 0 <= destination < self.files.count():
            self.files.insertItem(destination, self.files.takeItem(row))
            self.files.setCurrentRow(destination)
            self.number(min(row, destination), max(row, destination) + 1)
            self.files.setFocus()

    def drop(self):
        row = self.selected_row()
        if row >= 0:
            self.files.takeItem(row)
            self.number(row, self.files.count())
            (self.files if self.files.count() else self.add).setFocus()

    def options(self):
        if not self.files.count():
            raise ValueError("Add JPEG, PNG, WebP or TIFF files to begin.")
        return dict(
            images=[
                self.files.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.files.count())
            ]
        )


class _FilePages(QWidget):
    """Choose one local data file. Content checks belong to the document worker."""

    changed = Signal()

    def __init__(self, kind, title, explanation, description, hint):
        super().__init__()
        self.kind = kind
        self.suffixes = (".csv", ".tsv") if kind == "CSV" else (f".{kind.lower()}",)
        self.description = description
        self.picker_title = f"Choose {title}"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(7)
        layout.addWidget(label(title, "title"))
        layout.addWidget(label(explanation))
        source = QHBoxLayout()
        self.browse = action(f"Choose {kind}…", "languageChoice")
        self.browse.setAccessibleName(f"{self.picker_title} file")
        self.browse.clicked.connect(self.choose)
        source.addWidget(self.browse)
        self.path = QLineEdit()
        self.path.setReadOnly(True)
        self.path.setAccessibleName(f"Selected {description} file")
        self.path.setPlaceholderText("No file selected")
        source.addWidget(self.path, 1)
        layout.addLayout(source)
        self.settings = QHBoxLayout()
        layout.addLayout(self.settings)
        layout.addWidget(label(hint, "subtitle"))
        layout.addStretch()

    def choose(self):
        patterns = " ".join("*" + suffix for suffix in self.suffixes)
        file_type = {"CSV": "Table", "TXT": "Text", "PPTX": "Slide", "MD": "Document"}.get(
            self.kind, self.kind
        )
        filename, _ = QFileDialog.getOpenFileName(
            self, self.picker_title, "", f"{file_type} files ({patterns})"
        )
        if filename:
            self.path.setText(str(Path(filename).absolute()))
            self.path.end(False)
        self.changed.emit()

    def source(self):
        from core.workspace_store import read_local

        source = Path(self.path.text())
        if source.suffix.lower() in self.suffixes:
            try:
                with read_local(source):
                    return str(source)
            except (OSError, ValueError):
                pass
        raise ValueError(f"Choose one existing local {self.description} file.")


class WordPages(_FilePages):
    def __init__(self, kind="JSON"):
        super().__init__(
            kind,
            f"XpeditePdf word positions {kind} v1",
            "Create a searchable, text-only PDF transcript. Each word is placed horizontally "
            "and fitted to its box. Original images and styling are omitted.",
            f"word positions {kind}",
            "Use the word positions export from XpeditePdf. External references are not supported."
            if kind == "XML"
            else "Use the word positions export from XpeditePdf. Plain text JSON and other JSON "
            "formats are unsupported.",
        )

    def options(self):
        return {f"word_{self.kind.lower()}": self.source()}


class TablePages(_FilePages):
    def __init__(self):
        super().__init__(
            "CSV",
            "UTF-8 CSV or ODS",
            "Create a PDF table. The first row repeats as the header on each new page.",
            "CSV or ODS",
            "CSV uses literal text. ODS imports visible sheets without formulas.",
        )
        self.suffixes = (".csv", ".tsv", ".ods")
        self.browse.setText("Choose CSV or ODS\u2026")
        caption = label("Delimiter")
        self.delimiter = QComboBox()
        self.delimiter.setAccessibleName("CSV field delimiter")
        for name, character in (("Comma (,)", ","), ("Semicolon (;)", ";"), ("Tab", "\t")):
            self.delimiter.addItem(name, character)
        self.delimiter.currentIndexChanged.connect(lambda: self.changed.emit())
        caption.setBuddy(self.delimiter)
        self.settings.addWidget(caption)
        self.settings.addWidget(self.delimiter)
        self.settings.addStretch()
        self.path.textChanged.connect(self._select_delimiter)

    def _select_delimiter(self, path):
        self.delimiter.setEnabled(not path.lower().endswith(".ods"))
        if path.lower().endswith(".tsv"):
            self.delimiter.setCurrentIndex(self.delimiter.findData("\t"))
        elif self.delimiter.currentData() == "\t":
            self.delimiter.setCurrentIndex(0)

    def options(self):
        if self.path.text().lower().endswith(".ods"):
            return dict(ods=self.source())
        delimiter = self.delimiter.currentData()
        if delimiter not in (",", ";", "\t"):
            raise ValueError("Choose a CSV delimiter.")
        return dict(table_csv=self.source(), delimiter=delimiter)


class TextPages(_FilePages):
    def __init__(self):
        super().__init__(
            "TXT",
            "UTF-8 plain text or ODT",
            "Long lines wrap to fit the page. ODT reflows text, tables and pictures. Check layout.",
            "plain text or ODT",
            "Tabs expand to the next tab stop every 4 columns. Form feeds start new pages.",
        )

        self.suffixes = (".txt", ".odt")
        self.browse.setText("Choose TXT or ODT\u2026")

    def options(self):
        source = self.source()
        if Path(source).suffix.lower() == ".odt":
            return dict(odt=source)
        return dict(plain_text=source)


class MarkdownPages(_FilePages):
    def __init__(self):
        super().__init__(
            "MD",
            "Markdown, EPUB or HTML",
            "UTF-8 Markdown accepts headings, lists, emphasis, tables, code and HTTP(S) links. "
            "Images and raw HTML are unsupported in Markdown.",
            "Markdown, EPUB or HTML",
            "Static EPUB 3 imports text and embedded pictures in chapter order. "
            "Layout and styles may change.\n"
            "UTF-8 HTML supports basic tags and embedded PNG or JPEG images. "
            "No scripts, custom styles or external content.",
        )
        self.suffixes = (".md", ".epub", ".html", ".htm")
        self.layout().setSpacing(4)
        self.browse.setText("Choose MD, EPUB or HTML…")

    def options(self):
        source = self.source()
        suffix = Path(source).suffix.lower()
        if suffix in (".html", ".htm"):
            return dict(html=source)
        if suffix == ".epub":
            return dict(epub=source)
        return dict(markdown=source)


class SvgPages(_FilePages):
    def __init__(self):
        super().__init__(
            "SVG",
            "Static SVG",
            "Create a one-page PDF with vector paths, gradients and text. Local fonts may substitute for missing fonts.",
            "SVG (.svg)",
            "Use a self-contained SVG up to 8 MiB. Scripts and external references are unsupported.",
        )

    def options(self):
        return dict(svg=self.source())


class Slides(_FilePages):
    def __init__(self):
        super().__init__(
            "PPTX",
            "PPTX or ODP slides",
            "Create one page per slide from text, rectangles, lines and pictures. PPTX also supports tables.",
            "PPTX or ODP",
            "Check fonts and layout. Master artwork, transitions and speaker notes are omitted.",
        )
        self.suffixes = (".pptx", ".odp")
        self.browse.setText("Choose PPTX or ODP…")

    def options(self):
        source = self.source()
        return {Path(source).suffix.lower()[1:]: source}


class CreateChoice(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Create PDF")
        self.resize(616, 436)
        muted = "#253442" if window.dark else "#f4f7fa"
        self.setStyleSheet(
            "QComboBox:focus, QListWidget:focus {border:1px solid #18ac9d;}"
            f"QLineEdit[readOnly=true] {{background-color:{muted};}}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 8)
        layout.setSpacing(5)
        self.stack = QStackedWidget()
        self.blank = BlankPages()
        self.images = ImagePages()
        self.words = WordPages()
        self.csv = TablePages()
        self.xml = WordPages("XML")
        self.text = TextPages()
        self.markdown = MarkdownPages()
        self.svg = SvgPages()
        self.pptx = Slides()
        tabs = QGridLayout()
        tabs.setSpacing(4)
        self.sources = QButtonGroup(self)
        for index, (name, glyph, page) in enumerate(
            (
                ("Blank pages", "file-text", self.blank),
                ("From images", "image", self.images),
                ("From JSON", "scan-text", self.words),
                ("CSV or ODS", "panel-left", self.csv),
                ("From XML", "text-cursor-input", self.xml),
                ("TXT or ODT", "book-open", self.text),
                ("MD, EPUB, HTML", "pen-line", self.markdown),
                ("From SVG", "image", self.svg),
                ("PPTX or ODP", "files", self.pptx),
            )
        ):
            button = action(name, "languageChoice")
            button.setStyleSheet("QPushButton {padding: 4px 5px;}")
            button.setIconSize(QSize(16, 16))
            button.setAccessibleName(name)
            button.setCheckable(True)
            self.sources.addButton(button, index)
            button.setChecked(index == 0)
            tabs.addWidget(button, index // 3, index % 3)
            self.stack.addWidget(page)
            page.changed.connect(self.refresh)
            button.setProperty("symbol", glyph)
        layout.addLayout(tabs)
        layout.addWidget(self.stack, 1)
        controls = QHBoxLayout()
        self.status = label("", "subtitle")
        self.go = action("Create PDF…", "primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self.accept)
        cancel = action("Cancel")
        cancel.clicked.connect(self.reject)
        controls.addWidget(self.status, 1)
        controls.addWidget(self.go)
        controls.addWidget(cancel)
        layout.addLayout(controls)
        self.sources.idToggled.connect(self.select_source)
        self.select_source(0)
        self.blank.paper.setFocus()

    def select_source(self, index, checked=True):
        if not checked:
            return
        self.stack.setCurrentIndex(index)
        for button in self.sources.buttons():
            ink = (
                "#ffffff"
                if button.isChecked()
                else "#e2e8ed"
                if self.parentWidget().dark
                else "#23364a"
            )
            button.setIcon(icon(button.property("symbol"), ink, 18))
        self.refresh()

    def _options(self):
        try:
            return self.stack.currentWidget().options()
        except ValueError as error:
            self.go.setEnabled(False)
            self.status.setText(str(error))
            return None

    def refresh(self):
        options = self._options()
        if options is None:
            return
        self.go.setEnabled(True)
        if isinstance(self.stack.currentWidget(), _FilePages):
            kind = self.stack.currentWidget().kind
            for fmt in ("ods", "odt", "odp", "epub", "html"):
                if fmt in options:
                    kind = fmt.upper()
                    break
            self.status.setText(f"One {kind} file   ·   Choose a new PDF filename.")
            return
        count = options["blank"]["count"] if "blank" in options else len(options["images"])
        # Determine only the file type here. The document worker counts
        # frames and enforces the combined page limit during creation.
        if any(path.lower().endswith((".tif", ".tiff")) for path in options.get("images", ())):
            self.status.setText(
                f"{count:,} {'file' if count == 1 else 'files'}   ·   One page per TIFF frame."
            )
            return
        self.status.setText(
            f"{count:,} {'page' if count == 1 else 'pages'}   ·   Choose a new PDF filename."
        )

    def accept(self):
        window = self.parentWidget()
        if not self.go.isEnabled() or window.busy or window.bridge.dead:
            return
        options = self._options()
        if options is None:
            return
        source_page = self.stack.currentWidget()
        if "images" in options:
            suggestion = Path(options["images"][0]).with_name("Images.pdf")
        elif "word_json" in options or "word_xml" in options:
            source = Path(options.get("word_json") or options["word_xml"])
            suggestion = source.with_name(f"{source.stem} - text.pdf")
        elif "table_csv" in options:
            source = Path(options["table_csv"])
            suggestion = source.with_name(f"{source.stem} - table.pdf")
        elif isinstance(source_page, _FilePages):
            suggestion = Path(source_page.path.text()).with_suffix(".pdf")
        elif window.path:
            suggestion = window.path.with_name("Blank.pdf")
        else:
            documents = QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.DocumentsLocation
            )
            suggestion = Path(documents or Path.home()) / "Blank.pdf"
        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Create a new PDF",
            str(suggestion),
            "PDF documents (*.pdf)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not filename:
            return
        if isinstance(source_page, _FilePages) and self._options() != options:
            return
        output = Path(filename).absolute()
        if not output.name or (os.name == "nt" and os.path.isreserved(output.name)):
            self.status.setText("Choose a valid new PDF filename.")
            return
        if not output.suffix:
            output = output.with_suffix(".pdf")
        if output.suffix.lower() != ".pdf":
            self.status.setText("Choose a filename ending in .pdf.")
            return
        if output == window.path or os.path.lexists(output):
            self.status.setText("That name is in use. Choose a new filename.")
            return
        super().accept()
        window.job(
            "create",
            lambda data: offer_open(window, output, data),
            "Creating PDF",
            path=str(output),
            **options,
        )


def offer_open(window, output, data):
    count = data.get("count") if isinstance(data, dict) else None
    if (
        type(count) is not int
        or not 1 <= count <= MAX_PAGES
        or not isinstance(data.get("path"), str)
        or Path(data["path"]) != output
    ):
        window.notify("Could not confirm the new PDF. Check the destination.")
        return
    window.notify(f"Created {output}   ·   {count:,} {'page' if count == 1 else 'pages'}")
    box = QMessageBox(window)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.setWindowTitle("PDF created")
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(f"Open {output.name} in the current window?")
    box.setStandardButtons(QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Close)
    box.setDefaultButton(QMessageBox.StandardButton.Close)
    box.setEscapeButton(QMessageBox.StandardButton.Close)

    def chosen(result):
        if result == QMessageBox.StandardButton.Open:
            if getattr(window, "workspace", None) is not None:
                window.workspace.open_paths([output])
            else:
                window.open_file(output)

    box.finished.connect(chosen)
    box.open()
