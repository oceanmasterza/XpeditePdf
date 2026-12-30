"""Check a single scan locally and require review before changing its rotation."""

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QPainter, QTransform
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QInputDialog,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from .recognition import LANGUAGES, heading, hint

TURNS = {90: "90° clockwise", 180: "180°", 270: "90° counterclockwise"}


class Preview(QWidget):
    def __init__(self, raster, title):
        super().__init__()
        self.image = raster
        self.setObjectName("scanPreview")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAccessibleName(title)
        self.setMinimumSize(175, 115)

    def sizeHint(self):
        return QSize(360, 310)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        area = self.rect().adjusted(10, 10, -10, -10)
        frame = QRect(self.image.rect())
        frame.setSize(frame.size().scaled(area.size(), Qt.AspectRatioMode.KeepAspectRatio))
        frame.moveCenter(area.center())
        painter.drawImage(frame, self.image)
        painter.setPen(self.palette().mid().color())
        painter.drawRect(frame.adjusted(-1, -1, 0, 0))
        painter.end()


class Review(QDialog):
    def __init__(self, window, data, index):
        super().__init__(window)
        self.setWindowTitle(f"Scan orientation · Page {index + 1:,}")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(12)
        image = data["image"]
        angle = data["clockwise"]
        self.angle = None
        self.apply = None
        columns = [("Current page", image)]
        message = {
            "upright": "The scan appears upright",
            "blank": "The scan appears blank",
            "uncertain": "No reliable rotation found",
        }.get(data["state"], "Check this page manually")
        detail = {
            "weak": "There was too little readable text to tell which way is up.",
            "conflict": "Different parts of the scan suggest different directions.",
            "contrast": "The scan has too little contrast to determine its orientation.",
        }.get(data.get("reason"), "The page is unchanged.")
        if data["state"] == "review" and type(angle) is int and angle in TURNS:
            self.angle = angle
            message = f"Rotate this page {TURNS[angle]}?"
            detail = (
                "Compare the scans before rotating. Use OCR page afterwards to add searchable text."
            )
            columns.append(("Proposed rotation", image.transformed(QTransform().rotate(angle))))
        title = heading(message)
        title.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(hint(detail))
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setRowStretch(1, 1)
        for position, (name, pixels) in enumerate(columns):
            grid.addWidget(QLabel(name), 0, position)
            grid.addWidget(Preview(pixels, name), 1, position)
            grid.setColumnStretch(position, 1)
        layout.addLayout(grid, 1)
        layout.addWidget(hint("Greyscale preview. Annotations are hidden during review."))
        buttons = QDialogButtonBox()
        if self.angle is not None:
            self.apply = buttons.addButton("Rotate page", QDialogButtonBox.ButtonRole.AcceptRole)
            self.apply.setObjectName("primary")
            self.apply.setAutoDefault(False)
            buttons.accepted.connect(self.accept)
        self.close_button = buttons.addButton(
            "Keep original" if self.angle else "Close", QDialogButtonBox.ButtonRole.RejectRole
        )
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.close_button.setDefault(True)
        self.close_button.setFocus()
        size = QSize(866 if self.angle else 540, 570)
        self.resize(size.boundedTo(self.screen().availableGeometry().size() * 0.90))


def target(window):
    return window.path, window.model.epoch, window.state.get("revision"), window.index


def current(window, expected):
    return (
        window.editor
        and window.ready
        and not window.busy
        and not window.print_job
        and not window.state.get("reason")
        and window.navigation.active()
        and target(window) == expected
    )


def check(window):
    expected = target(window)
    if not current(window, expected):
        return
    language, accepted = QInputDialog.getItem(
        window, "Check scan orientation", "Language of the scanned text", list(LANGUAGES), 0, False
    )
    if not accepted or not current(window, expected):
        return
    request = window.orientation_request = object()

    def show(result):
        if window.orientation_request is not request:
            return
        window.orientation_request = None
        if not current(window, expected):
            window.notify("The page changed. Check its orientation again.")
            return
        window.notify("Orientation checked. The page is unchanged.")
        dialog = Review(window, result, expected[-1])

        def rotate():
            if dialog.angle is None or not current(window, expected):
                window.notify("The page changed. Check its orientation again.")
                return
            window.edit("rotate", angle=dialog.angle)

        dialog.accepted.connect(rotate)
        dialog.open()

    window.job(
        "orientation",
        show,
        "Checking scan orientation",
        index=window.index,
        language=LANGUAGES[language],
    )
