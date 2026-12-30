"""Add one fixed header or footer to an inclusive range of physical pages."""

from PySide6.QtWidgets import QComboBox, QLineEdit

from .extract_choice import label
from .number_pages import _choose, _FixedLabels


class PageFurniture(_FixedLabels):
    title = "Headers and footers"
    action = "Add text"
    diagram_name = "Header or footer position diagram"
    initial_position = "top-left"
    preferred_height = 442
    instructions = (
        "Use a clear white margin. Each page can have one header and one footer, including "
        "page numbers. Use Undo before saving or Remove running text after reopening."
    )

    def _controls(self, interval):
        self.template = QLineEdit("Page {page} of {pages}")
        self.first, self.last = QLineEdit("1"), QLineEdit(str(self.count))
        self.position = QComboBox()
        self.numeric_fields = self.first, self.last
        self.initial_field = self.template
        help_text = (
            "Use up to 56 printable ASCII characters. Optionally insert {page} for the physical "
            "page number and {pages} for the document total."
        )
        self.hint = label(help_text, "subtitle")
        self.hint.setWordWrap(True)
        self.body.addWidget(self.hint)
        return (
            ("Header or footer &text", self.template, help_text),
            ("&First page", self.first, interval),
            ("&Last page", self.last, interval),
            ("P&osition", self.position, "Top adds a header. Bottom adds a footer."),
        )

    def _cell(self, i, narrow):
        if i == 0:
            return 0, 0, 12
        if narrow:
            return (2, 0, 12) if i == 3 else (1, (i - 1) * 6, 6)
        return 1, (i - 1) * 4, 4

    def _content(self):
        return dict(template=self.template.text(), position=self.position.currentData())

    def _cursor(self, text, options):
        return 0


def start(window):
    _choose(window, PageFurniture)
