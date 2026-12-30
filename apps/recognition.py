"""Editor dialogs for searchable scans. The desktop never imports an OCR engine."""

from bisect import bisect_left

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, Qt
from PySide6.QtGui import QIntValidator, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from .table_selection import RowTable, selected_index

LANGUAGES = {"English": "eng", "French": "fra", "German": "deu", "Spanish": "spa"}


def heading(text):
    label = QLabel(text)
    label.setObjectName("dialogHeading")
    return label


def hint(text):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setObjectName("subtitle")
    return label


class OcrRange(QDialog):
    def __init__(self, parent, count):
        super().__init__(parent)
        self.setWindowTitle("OCR range")
        self.setMinimumWidth(430)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)
        layout.addWidget(heading("Make scans searchable"))
        layout.addWidget(
            hint(
                "Choose upright scans. Pages with existing text or blank scans are skipped. "
                "If any other page fails, the entire range stays unchanged."
            )
        )
        bounds = QHBoxLayout()
        layout.addLayout(bounds)
        self.first = QLineEdit()
        self.last = QLineEdit()
        self.count = count
        for field, title, value in [(self.first, "First page", 1), (self.last, "Last page", count)]:
            field.setValidator(QIntValidator(1, count, field))
            field.setText(str(value))
            field.setAccessibleName(title)
            bounds.addWidget(QLabel(title))
            bounds.addWidget(field, 1)
        layout.addWidget(QLabel("Languages on these pages"))
        packs = QHBoxLayout()
        self.checks = {}
        for name, code in LANGUAGES.items():
            box = QPushButton(name)
            box.setObjectName("languageChoice")
            box.setCheckable(True)
            box.setAutoDefault(False)
            box.setChecked(code == "eng")
            self.checks[code] = box
            packs.addWidget(box)
            box.toggled.connect(self.validate)
        layout.addLayout(packs)
        self.info = hint("")
        layout.addWidget(self.info)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.go = buttons.addButton("Run OCR", QDialogButtonBox.ButtonRole.AcceptRole)
        self.go.setObjectName("primary")
        self.go.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.first.textChanged.connect(self.validate)
        self.last.textChanged.connect(self.validate)
        self.validate()

    def language(self):
        return "+".join(code for code, box in self.checks.items() if box.isChecked())

    def validate(self):
        self.go.setEnabled(False)
        try:
            first, last = int(self.first.text()), int(self.last.text())
        except ValueError:
            first = last = 0
        if not (1 <= first <= self.count and 1 <= last <= self.count):
            self.info.setText(f"Enter page numbers from 1 to {self.count}.")
            return
        length = last - first + 1
        if length <= 0:
            self.info.setText("The last page must follow or equal the first.")
        elif not self.language():
            self.info.setText("Select at least one language.")
        else:
            self.go.setEnabled(True)
            pages = "1 page" if length == 1 else f"{length:,} pages"
            self.info.setText(f"{pages}  ·  Offline recognition  ·  One undo step")


class Results(QAbstractTableModel):
    """Look up visible cells in the worker's sorted page lists without copying all rows."""

    titles = ("Page", "Result", "Median score")

    def __init__(self, first, report, parent):
        super().__init__(parent)
        self.first = first
        self.report = report
        self.count = sum(len(report[key]) for key in ("recognized", "blank", "existing"))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.count

    def columnCount(self, parent=QModelIndex()):
        return len(self.titles)

    def headerData(self, section, orientation, role):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.titles[section]

    def data(self, index, role):
        if role != Qt.ItemDataRole.DisplayRole or not index.isValid():
            return
        number = self.first + index.row()
        if index.column() == 0:
            return str(number)
        for key, description in (
            ("recognized", "Searchable text added"),
            ("existing", "Skipped · Existing text"),
            ("blank", "Skipped · Blank"),
        ):
            pages = self.report[key]
            position = bisect_left(pages, number)
            if position < len(pages) and pages[position] == number:
                if index.column() == 1:
                    if key == "existing":
                        for field, text in (
                            ("mixed", "Skipped · Text + image"),
                            ("unclassified", "Skipped · Check page"),
                        ):
                            subset = self.report.get(field, ())
                            pos = bisect_left(subset, number)
                            if pos < len(subset) and subset[pos] == number:
                                return text
                    return description
                return (
                    f"{self.report['scores'][position]:.1f} / 100" if key == "recognized" else "—"
                )


class OcrResults(QDialog):
    def __init__(self, parent, first, report):
        super().__init__(parent)
        self.first = first
        self.setWindowTitle("OCR results")
        self.resize(490, 400)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        scanned = len(report["recognized"])
        skipped = len(report["existing"]) + len(report["blank"])
        self.summary = f"OCR added to {scanned:,} {'page' if scanned == 1 else 'pages'}  ·  {skipped:,} skipped"
        layout.addWidget(heading(self.summary))
        if report.get("mixed") or report.get("unclassified"):
            layout.addWidget(
                hint(
                    "A page number can cause OCR to skip a whole scan. On flagged pages, "
                    "check whether you can search for words in the image."
                )
            )
        layout.addWidget(
            hint(
                "Scores summarise word confidence. Check names and amounts against the scan before saving a copy."
                if scanned
                else "The document is unchanged. Review the skipped pages below."
            )
        )
        self.table = RowTable()
        self.table.setAccessibleName("OCR results by page")
        self.table.setModel(Results(first, report, self.table))
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 76)
        self.table.setColumnWidth(2, 122)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.doubleClicked.connect(self.accept)
        initial = report["recognized"][0] if scanned else first
        self.table.selectRow(initial - first)
        layout.addWidget(self.table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.inspect = buttons.addButton("View page", QDialogButtonBox.ButtonRole.AcceptRole)
        self.inspect.setObjectName("primary")
        self.inspect.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.table.selectionModel().selectionChanged.connect(self.selection_changed)
        self.selection_changed()

    def selection_changed(self):
        self.inspect.setEnabled(self.page_index() is not None)

    def page_index(self):
        index = selected_index(self.table)
        return self.first - 1 + index.row() if index.isValid() else None

    def accept(self):
        if self.page_index() is not None:
            super().accept()


def choose_range(window):
    dialog = OcrRange(window, window.state["count"])

    def start():
        first = int(dialog.first.text())

        def completed(state):
            report = state.pop("ocr_report")
            if report["recognized"]:
                window.revision(state, True)
            window.present(lambda: show_report(report))

        def show_report(report):
            results = OcrResults(window, first, report)
            window.notify(results.summary)
            results.accepted.connect(lambda: window.goto(results.page_index()))
            results.finished.connect(results.deleteLater)
            results.open()

        window.job(
            "edit",
            completed,
            "Recognising pages",
            kind="ocr_range",
            index=first - 1,
            last=int(dialog.last.text()) - 1,
            language=dialog.language(),
        )

    dialog.accepted.connect(start)
    dialog.finished.connect(dialog.deleteLater)
    dialog.open()


class WordTable(QAbstractTableModel):
    titles = ("Word", "Search text", "OCR score", "Status")

    def __init__(self, words, parent):
        super().__init__(parent)
        self.words = words
        self.edits = {}
        self.invalid = set()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.words)

    def columnCount(self, parent=QModelIndex()):
        return len(self.titles)

    def headerData(self, section, orientation, role):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.titles[section]

    def data(self, index, role):
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return
        row = index.row()
        word = self.words[row]
        status = "Corrected" if word["corrected"] else "Recognised"
        if row in self.edits:
            status = "Check text" if row in self.invalid else "Edited"
        return (
            str(row + 1),
            self.edits.get(row, word["text"]),
            f"{word['confidence']:.1f}",
            status,
        )[index.column()]

    def update_word(self, row, text):
        self.invalid.discard(row)
        if text == self.words[row]["text"]:
            self.edits.pop(row, None)
        else:
            self.edits[row] = text
            try:
                text.encode("cp1252")
                if not text or not text.isprintable() or any(c.isspace() for c in text):
                    self.invalid.add(row)
            except UnicodeEncodeError:
                self.invalid.add(row)
        self.dataChanged.emit(self.index(row, 1), self.index(row, 3))


class WordReview(QDialog):
    """Compare a selected OCR word with the original rendered scan."""

    def __init__(self, window, data):
        super().__init__(window)
        self.preview = data
        words = data["words"]
        self.setWindowTitle(f"Review OCR · Page {window.index + 1}")
        self.resize(520, 540)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 16, 22, 16)
        layout.setSpacing(10)
        layout.addWidget(heading("Check the searchable text"))
        layout.addWidget(
            hint(
                "Compare each word with the scan. Corrections change search and copy only. "
                "Scores from 0 to 100 refer to the original recognition."
            )
        )
        self.lowest = min(range(len(words)), key=lambda i: words[i]["confidence"])
        self.table = RowTable()
        self.table.setAccessibleName("OCR words and original confidence")
        self.model = WordTable(words, self.table)
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 65)
        self.table.setColumnWidth(2, 94)
        self.table.setColumnWidth(3, 109)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        layout.addWidget(self.table, 1)
        self.crop = QLabel()
        self.crop.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.crop.setFixedHeight(72)
        self.crop.setAccessibleName("Image of selected word")
        self.crop.setObjectName("scanCrop")
        layout.addWidget(self.crop)
        edit_row = QHBoxLayout()
        edit_row.addWidget(QLabel("Search text"))
        self.value = QLineEdit()
        self.value.setAccessibleName("Correct the selected word")
        edit_row.addWidget(self.value, 1)
        layout.addLayout(edit_row)
        self.status = hint("")
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.apply = buttons.addButton("Apply corrections", QDialogButtonBox.ButtonRole.AcceptRole)
        self.apply.setObjectName("primary")
        self.apply.setDefault(True)
        self.apply.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.value.textEdited.connect(self.update_word)
        self.table.selectionModel().selectionChanged.connect(self.select_word)
        self.table.selectRow(self.lowest)
        self.status.setText("The lowest score is selected first.")

    def select_word(self):
        current = selected_index(self.table)
        self.word_row = current.row()
        self.value.setEnabled(current.isValid())
        if not current.isValid():
            self.value.clear()
            self.crop.clear()
            return
        row = current.row()
        self.value.setText(self.model.index(row, 1).data())
        self.value.selectAll()
        data = self.preview
        raster = data["image"]
        sx = raster.width() / data["size"][0]
        sy = raster.height() / data["size"][1]
        x, y, right, bottom = self.model.words[row]["rect"]
        rect = QRectF(x * sx, y * sy, (right - x) * sx, (bottom - y) * sy)
        clip = rect.adjusted(-3, -4, 3, 4).toAlignedRect().intersected(raster.rect())
        if clip.isEmpty():
            self.crop.setText("Preview unavailable")
            return
        crop = raster.copy(clip).scaled(
            430, 66, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        self.crop.setPixmap(QPixmap.fromImage(crop))

    def update_word(self, text):
        row = selected_index(self.table).row()
        if row < 0 or row != self.word_row:
            return
        self.model.update_word(row, text)
        self.apply.setEnabled(bool(self.model.edits) and not self.model.invalid)
        self.status.setText(
            "Enter one printable Western European word per row, without spaces."
            if self.model.invalid
            else f"Edited words   {len(self.model.edits):,}"
        )


def review(window, data, target):
    def current():
        if (
            window.ready
            and not window.busy
            and window.navigation.active()
            and target
            == (window.path, window.model.epoch, window.state.get("revision"), window.index)
        ):
            return True
        window.notify("The page changed. Review OCR again.")
        return False

    if not current():
        return
    dialog = WordReview(window, data)

    def submit():
        if not current():
            return
        changes = [dict(word=row, text=text) for row, text in sorted(dialog.model.edits.items())]
        window.edit("correct_ocr", changes=changes)

    dialog.accepted.connect(submit)
    dialog.finished.connect(dialog.deleteLater)
    dialog.open()
