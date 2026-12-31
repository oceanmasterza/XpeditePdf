"""Render the shipped guide on demand without a browser or document worker."""

import sys
from html import escape
from html.parser import HTMLParser
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from .theme import FocusDialog


def guide_path():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "HELP.html"
    return Path(__file__).resolve().parents[1] / "docs" / "HELP.html"


class Sections(HTMLParser):
    """Keep text and basic formatting only. Never pass file URLs or styles to Qt."""

    tags = {"p", "h2", "strong", "li", "ol", "ul", "code", "table", "tr", "th", "td"}

    def __init__(self):
        super().__init__()
        self.active = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "section":
            self.active = True
        elif self.active and tag == "table":
            self.parts.append('<table cellspacing="6">')
        elif self.active and tag in self.tags:
            self.parts.append(f"<{tag}>")

    def handle_endtag(self, tag):
        if tag == "section":
            self.active = False
        elif self.active and tag in self.tags:
            self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        if self.active:
            # Qt can append inter-block whitespace to the heading before a table.
            if self.parts and self.parts[-1] == "</h2>" and not data.strip():
                return
            self.parts.append(escape(data))


def content():
    parser = Sections()
    with guide_path().open("rb") as stream:
        data = stream.read(512 * 1024 + 1)
    if len(data) > 512 * 1024:
        raise ValueError
    parser.feed(data.decode("utf8"))
    parser.close()
    if parser.active or "<h2>" not in parser.parts:
        raise ValueError
    return "".join(parser.parts)


class Guide(FocusDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("XpeditePdf offline help")
        self.resize(720, 520)
        layout = QVBoxLayout(self)
        tools = QHBoxLayout()
        layout.addLayout(tools)
        topics = self.topics = QComboBox()
        topics.setAccessibleName("Help topics")
        topics.addItem("Jump to topic")
        tools.addWidget(topics)
        query = self.query = QLineEdit()
        query.setAccessibleName("Search offline help")
        query.setPlaceholderText("Find in help (Ctrl+F)")
        tools.addWidget(query, 1)
        next_match = QPushButton("Find next")
        next_match.setAutoDefault(False)
        next_match.setEnabled(False)
        tools.addWidget(next_match)
        body = self.body = QTextEdit()
        body.setReadOnly(True)
        body.setAccessibleName("Reader and Editor instructions")
        layout.addWidget(body, 1)
        self.status = QLabel()
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setAutoDefault(False)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        try:
            body.setHtml(content())
        except (OSError, ValueError):
            body.setPlainText("Cannot read HELP.html. Restore the guide from the same package.")
            query.setEnabled(False)
            topics.setEnabled(False)
            return
        block = body.document().begin()
        while block.isValid():
            if block.blockFormat().headingLevel() == 2:
                topics.addItem(block.text(), block.position())
            block = block.next()
        topics.activated.connect(self.jump)
        query.textChanged.connect(lambda value: next_match.setEnabled(bool(value.strip())))
        query.textChanged.connect(self.status.clear)
        query.returnPressed.connect(self.find_next)
        next_match.clicked.connect(self.find_next)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.focus_query)
        self.focus_query()

    def focus_query(self):
        self.query.setFocus()
        self.query.selectAll()

    def jump(self, index):
        if index:
            cursor = self.body.textCursor()
            cursor.setPosition(self.topics.itemData(index))
            self.reveal(cursor)
            self.body.setFocus()
            self.status.clear()
            self.topics.setCurrentIndex(0)

    def reveal(self, cursor):
        # Leave the instructions below the heading visible after a long jump.
        self.body.setTextCursor(cursor)
        bar = self.body.verticalScrollBar()
        bar.setValue(bar.value() + self.body.cursorRect().top() - 12)

    def find_next(self):
        text = self.query.text().strip()
        if not text:
            return
        result = self.body.document().find(text, self.body.textCursor())
        if result.isNull():
            result = self.body.document().find(text)
        if result.isNull():
            self.status.setText("No match in offline help.")
            return
        self.reveal(result)
        self.status.clear()
