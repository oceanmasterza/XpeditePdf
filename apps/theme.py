from functools import cache
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap, QPixmapCache
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QPushButton, QWidget
from shiboken6 import isValid


class FocusDialog(QDialog):
    """Return keyboard control to the owner only if this app is still active."""

    def done(self, result):
        host = self.parentWidget().window()
        active = self.isActiveWindow()
        super().done(result)
        # Some Qt backends leave focus on no window after a modal closes.
        if (
            active
            and isValid(host)
            and host.isVisible()
            and QApplication.applicationState() == Qt.ApplicationState.ApplicationActive
            and not QApplication.activeWindow()
            and not QApplication.activeModalWidget()
        ):
            host.activateWindow()


ICONS = Path(__file__).parent / "icons"


@cache
def _startup_icons():
    # One-byte key length, two-byte PNG length, ASCII key and PNG bytes.
    # Keep the empty window independent of JSON and SVG imports.
    try:
        with (ICONS / "startup.bin").open("rb") as stream:
            raw = stream.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024 or not raw.startswith(b"XPI1"):
            return {}
        entries = {}
        offset = 4
        while offset < len(raw):
            key_size = raw[offset]
            size = int.from_bytes(raw[offset + 1 : offset + 3], "big")
            start = offset + 3
            split = start + key_size
            offset = split + size
            if not key_size or size < 24 or offset > len(raw) or len(entries) >= 256:
                return {}
            key = raw[start:split].decode("ascii")
            if key in entries:
                return {}
            entries[key] = raw[split:offset]
        return entries
    except (OSError, UnicodeError):
        return {}


def _raster(name, color, size):
    raw = _startup_icons().get(f"{size}/{color}/{name}")
    if raw is not None:
        edge = (size * 3).to_bytes(4, "big")
        # Check PNG IHDR dimensions before asking Qt to allocate a pixel buffer.
        if raw.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + edge * 2):
            pix = QPixmap()
            if pix.loadFromData(raw, "PNG") and pix.size() == QSize(size * 3, size * 3):
                return pix
    return None


def _vector(name, color, size):
    from PySide6.QtSvg import QSvgRenderer

    source = (ICONS / (name + ".svg")).read_text(encoding="utf8").replace("currentColor", color)
    pix = QPixmap(size * 3, size * 3)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    QSvgRenderer(source.encode()).render(painter)
    painter.end()
    return pix


def icon(name, color="#33465a", size=20):
    # Qt owns and evicts cached pixmaps on the GUI thread.
    key = f"XpeditePdf/icon/{size}/{color}/{name}"
    pix = QPixmap()
    if QPixmapCache.find(key, pix):
        return QIcon(pix)
    pix = _raster(name, color, size) or _vector(name, color, size)
    pix.setDevicePixelRatio(3)
    QPixmapCache.insert(key, pix)
    return QIcon(pix)


def row(name, padding=12, spacing=5):
    widget = QWidget()
    widget.setObjectName(name)
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(padding, 7, padding, 7)
    layout.setSpacing(spacing)
    return widget, layout


class GlyphButton(QPushButton):
    """A hidden toolbar can wait until its first display to render icons."""

    ink = "#23364a"
    rendered = None

    def sync_icon(self):
        ink = "#ffffff" if self.objectName() in ("primary", "headerButton") else self.ink
        key = self.property("glyph"), ink
        if self.rendered != key:
            self.setIcon(icon(*key))
            self.rendered = key

    def showEvent(self, event):
        self.sync_icon()
        super().showEvent(event)


def button(glyph, label, callback, tip=None, kind="tool", *, checkable=False):
    b = GlyphButton(label)
    b.setProperty("glyph", glyph)
    b.setObjectName(kind)
    b.setIconSize(QSize(18, 18))
    b.setAccessibleName(tip or label)
    b.setToolTip(tip or label)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if checkable:
        # Qt accessibility Toggle can change the state without emitting clicked.
        b.setCheckable(True)
        b.toggled.connect(callback)
    else:
        b.clicked.connect(lambda checked=False: callback())
    return b


def style(window, dark):
    ink, base, surface, workspace, edge, hover, muted = (
        ("#e2e8ed", "#1d2731", "#212e3b", "#121920", "#394954", "#344453", "#afbeca")
        if dark
        else ("#23364a", "#ffffff", "#f6f8fa", "#dde3e9", "#d9e1e8", "#e9eff5", "#566c80")
    )
    for b in window.findChildren(GlyphButton):
        b.ink = ink
        if b.isVisible():
            b.sync_icon()
    css = """
    QWidget { background: BASE; color: INK; font: 10pt "Segoe UI"; }
    #top, #top QLabel { background: #182d40; color:#f5fbff; }
    #top #brand {font: 600 13pt "Segoe UI"; }
    #top #title {color:#cad8e6;}
    #tools, #editTools, #searchRow { border-bottom:1px solid EDGE; }
    #editTools, #editTools QLabel, #searchRow, #status, #status QLabel { background:SURFACE; }
    #status {border-top:1px solid EDGE;}
    #inkNotice {background:ALERTBG; color:ALERTFG; border-left:4px solid #d98b16; padding:6px 12px; font-weight:600;}
    #note, #count, #subtitle {color:MUTED;}
    #note {font-size:9pt;}
    #welcome {background:SURFACE;}
    #hero {font:600 23pt "Segoe UI";}
    #dialogHeading {font:600 14pt "Segoe UI";}
    #scanCrop {background:white;border:1px solid EDGE;border-radius:4px;}
    QTableView {border:1px solid EDGE;selection-background-color:#08796f;selection-color:white;}
    QTableView::item {padding:4px 6px;}
    QHeaderView::section {background:SURFACE;font-weight:600;border:none;border-bottom:1px solid EDGE;padding:6px;}
    #startCard {border:1px solid EDGE;border-radius:14px;}
    QPushButton {background:transparent; border:1px solid transparent; border-radius:5px; padding:6px 9px; font-weight:500;}
    #tools QPushButton {padding:6px 4px;}
    #tools QPushButton#percent {padding:6px 8px 6px 3px; border-color:EDGE;}
    #tools QPushButton#percent:focus {border-color:#18ac9d;}
    QPushButton:hover, QPushButton:pressed {background:HOVER;}
    QPushButton#tool:checked {background:HOVER; border:1px solid #18ac9d;}
    QPushButton:focus, QLineEdit:focus, QSpinBox:focus {border:1px solid #18ac9d;}
    QPushButton:disabled {color:#8795a2;}
    QPushButton#primary {background:#08796f; color:white; font-weight:600; padding:7px 14px;}
    QPushButton#primary:hover {background:#09665d;}
    QPushButton#primary:disabled {background:#668d8d;}
    QPushButton#languageChoice {background:SURFACE;border:1px solid EDGE;}
    QPushButton#languageChoice:checked {background:#08796f;color:white;border:1px solid #08796f;}
    QPushButton#languageChoice:focus, QPushButton#languageChoice:hover {border:1px solid #18ac9d;}
    QPushButton#headerButton {color:white;}
    QPushButton#headerButton:hover {background:#32495e;}
    QLineEdit,QSpinBox,QComboBox {background:BASE; border:1px solid EDGE; border-radius:5px;padding:5px;}
    QSpinBox QLineEdit {border:0; padding:0; margin:0;}
    QMenu {padding:6px; border:1px solid EDGE;}
    QMenu::item {padding:7px 26px 7px 12px;}
    QMenu::item:selected {background:HOVER;}
    QMenu::item:disabled {color:#8795a2;}
    QMenu::separator {background:EDGE; height:1px; margin:5px;}
    #paper, #paper > QWidget > QWidget, #scanPreview {background:WORKSPACE;}
    QListView {background:SURFACE; border:none; border-right:1px solid EDGE; padding:4px;}
    QListView::item {padding:5px; border:1px solid transparent;border-radius:5px;}
    QListView::item:hover {background:HOVER;}
    QListView::item:selected {background:HOVER; color:INK; border:1px solid #09a295;}
    QScrollBar:vertical {background:SURFACE; width:13px;}
    QScrollBar::handle:vertical {background:#93a4b4; border-radius:4px; min-height:28px; margin:2px;}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0px;}
    QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}
    QScrollBar:horizontal {background:SURFACE; height:13px;}
    QScrollBar::handle:horizontal {background:#93a4b4; border-radius:4px; min-width:28px; margin:2px;}
    QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal {width:0px;}
    QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal {background:transparent;}
    QToolTip {background:#182d40; color:white; padding:4px; border:0;}
    """
    alert_bg, alert_fg = ("#44351d", "#ffe1a3") if dark else ("#fff2d3", "#623c00")
    for key, value in zip(
        ("BASE", "INK", "SURFACE", "EDGE", "HOVER", "WORKSPACE", "MUTED", "ALERTBG", "ALERTFG"),
        (base, ink, surface, edge, hover, workspace, muted, alert_bg, alert_fg),
    ):
        css = css.replace(key, value)
    if window.styleSheet() != css:
        window.setStyleSheet(css)
