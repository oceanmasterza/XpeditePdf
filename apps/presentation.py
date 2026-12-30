"""One transient full-page view. The tab retains its complete editing and reading state."""

from time import monotonic

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QImage, QIntValidator, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QToolTip,
)
from shiboken6 import isValid

from .theme import icon

_STYLE = """
QDialog { background:black; }
QFrame#controls { background:#182d40; border:1px solid #506378; border-radius:10px; }
QLabel, QPushButton { background:transparent; color:white; }
QPushButton { border:2px solid transparent; border-radius:6px; padding:4px 6px; }
QPushButton:hover, QPushButton:pressed { background:#365069; }
QPushButton:focus, QLineEdit:focus { border:2px solid #66e3cf; }
QPushButton#end { background:#08796f; padding:4px 10px; }
QPushButton#end:hover { background:#09665d; }
QLineEdit { background:#0e2031; color:white; border:2px solid #526a7d; padding:3px; }
QMenu { background:#182d40; color:white; }
QMenu::item:selected { background:#08796f; }
"""
Key = Qt.Key
BLACK, WHITE = Qt.GlobalColor.black, Qt.GlobalColor.white


class Presentation(QDialog):
    def __init__(self, owner):
        super().__init__(owner, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle("Presentation")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setStyleSheet(_STYLE)
        self.owner = owner
        self.prior = owner.window().focusWidget()
        self.index = owner.index
        self.count = owner.state["count"]
        self.revision = owner.state["revision"]
        self.epoch = owner.model.epoch
        self.image = self.blank = self.target = None
        self.message = ""
        self.closed = False
        self.wheel = self.last_turn = 0
        self.bar = QFrame(self)
        self.bar.setObjectName("controls")
        layout = QHBoxLayout(self.bar)
        layout.setContentsMargins(8, 7, 8, 7)
        layout.setSpacing(6)

        def control(glyph, name, tip, action, text=""):
            item = QPushButton(icon(glyph, "#ffffff"), text)
            item.setIconSize(QSize(18, 18))
            item.setAccessibleName(name)
            item.setToolTip(tip)
            item.setAutoDefault(False)
            # Keyboard focus pins the controls. Pointer clicks should not.
            item.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            item.setCursor(Qt.CursorShape.PointingHandCursor)
            item.setFixedHeight(32)
            item.installEventFilter(self)
            item.clicked.connect(action)
            layout.addWidget(item)
            return item

        self.previous = control(
            "chevron-left", "Previous slide", "Previous slide   ←", lambda: self.go(self.index - 1)
        )
        self.number = QLineEdit()
        self.number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.number.setValidator(QIntValidator(1, self.count, self.number))
        self.number.setFixedWidth(
            max(46, self.fontMetrics().horizontalAdvance(str(self.count)) + 25)
        )
        self.number.setAccessibleName("Slide number")
        self.number.setToolTip("Go to slide   F6")
        self.number.installEventFilter(self)
        self.number.editingFinished.connect(self.reset_number)
        layout.addWidget(self.number)
        self.status = QLabel(f"of {self.count}")
        layout.addWidget(self.status)
        self.next = control(
            "chevron-right", "Next slide", "Next slide   →", lambda: self.go(self.index + 1)
        )
        layout.addSpacing(6)
        self.mask = control(
            "circle-off", "Blank screen", "Black screen   B     White screen   W", self.toggle_black
        )
        self.display = control("monitor", "Choose display", "Choose display", self.choose_display)
        self.end = control("x", "End presentation", "End presentation   Esc", self.reject, "End")
        self.end.setObjectName("end")
        self.fade = QTimer(self, singleShot=True, interval=4000)
        self.fade.timeout.connect(self.hide_controls)
        self.refresh = QTimer(self, singleShot=True, interval=0)
        self.refresh.timeout.connect(self.request)
        self.finished.connect(self.finish)
        app = QApplication.instance()
        app.screenAdded.connect(self.arrange)
        app.screenRemoved.connect(self.arrange)

    def begin(self):
        self.setScreen(self.owner.screen())
        self.move(self.owner.screen().geometry().topLeft())
        self.showFullScreen()
        self.setFocus()
        self.arrange()
        self.reveal()
        self.request()

    def finish(self):
        if self.closed:
            return
        self.closed = True
        self.fade.stop()
        self.refresh.stop()
        self.image = None
        owner = self.owner
        owner.bridge.queue.pop(("slide",), None)
        owner.presentation = None
        owner.navigation.resume()
        if self.prior is not None and isValid(self.prior) and self.prior.isVisible():
            self.prior.setFocus()
        self.deleteLater()

    def hideEvent(self, event):
        super().hideEvent(event)
        # Moving between displays can hide and show a window in the same turn.
        if not self.closed:
            QTimer.singleShot(0, self, self.check_hidden)

    def check_hidden(self):
        if self.isHidden() and not self.closed:
            self.reject()

    def arrange(self):
        self.display.setVisible(len(QApplication.screens()) > 1)
        self.bar.adjustSize()
        self.bar.move(max(0, (self.width() - self.bar.width()) // 2), 16)
        self.refresh.start()

    def choose_display(self):
        menu = QMenu(self)
        for i, screen in enumerate(QApplication.screens(), 1):
            size = screen.geometry().size() * screen.devicePixelRatio()
            action = menu.addAction(f"Display {i}    {size.width()} × {size.height()}")
            action.setCheckable(True)
            action.setChecked(screen == self.screen())
            action.triggered.connect(lambda checked, s=screen: self.move_to(s))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.display.mapToGlobal(QPoint(0, self.display.height())))

    def move_to(self, screen):
        if self.closed or screen not in QApplication.screens() or screen == self.screen():
            return
        self.setScreen(screen)
        self.move(screen.geometry().topLeft())
        self.showFullScreen()
        self.setFocus()
        self.arrange()

    def event(self, event):
        if event.type() == QEvent.Type.DevicePixelRatioChange and hasattr(self, "refresh"):
            self.refresh.start()
        return super().event(event)

    def eventFilter(self, item, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in (Key.Key_Return, Key.Key_Enter):
            # QLineEdit can emit returnPressed and then propagate the same key.
            # Do not let it, or an incomplete number, advance an extra page.
            event.accept()
            if not event.isAutoRepeat():
                if item is self.number:
                    self.jump()
                elif isinstance(item, QPushButton):
                    item.click()
            return True
        if event.type() == QEvent.Type.FocusOut and item is self.number:
            self.reset_number()
        return super().eventFilter(item, event)

    def focusNextPrevChild(self, forward):
        if self.bar.isHidden():
            self.reveal()
        return super().focusNextPrevChild(forward)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def reset_number(self):
        self.number.setText(str(self.index + 1))

    def jump(self):
        text = self.number.text()
        if text.isascii() and text.isdigit() and len(text) <= 10:
            self.go(int(text) - 1)
        self.reset_number()
        self.setFocus()

    def go(self, index):
        if self.closed or not 0 <= index < self.count:
            return
        self.index = index
        self.reset_number()
        self.request()

    def request(self):
        if self.closed:
            return
        size = self.size() * self.devicePixelRatioF()
        key = (self.index, size.width(), size.height())
        if key == self.target or size.isEmpty():
            return
        self.target = key
        self.image = None
        self.previous.setEnabled(self.index > 0)
        self.next.setEnabled(self.index < self.count - 1)
        self.reset_number()
        self.message = f"Loading slide {self.index + 1}"
        self.status.setAccessibleName(self.message)
        self.update()
        self.owner.bridge.submit(
            "slide",
            lambda data: self.received(key, data),
            index=self.index,
            revision=self.revision,
            width=size.width(),
            height=size.height(),
        )

    def received(self, key, data):
        if self.closed or not isValid(self) or key != self.target:
            return
        if (
            self.owner.model.epoch != self.epoch
            or self.owner.state.get("revision") != self.revision
        ):
            self.reject()
            return
        image = data.get("image")
        if (
            data.get("index") == self.index
            and data.get("revision") == self.revision
            and isinstance(image, QImage)
            and not image.isNull()
            and image.width() <= key[1]
            and image.height() <= key[2]
        ):
            self.image = image
            self.message = ""
            self.status.setAccessibleName(f"Slide {self.index + 1} of {self.count}")
        else:
            self.message = f"Cannot show slide {self.index + 1}. Skip it or press Esc to exit."
            self.status.setAccessibleName(self.message)
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as paint:
            paint.fillRect(self.rect(), self.blank or BLACK)
            if self.blank:
                return
            if self.image is not None:
                size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
                box = QRect(QPoint(), size)
                box.moveCenter(self.rect().center())
                paint.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                paint.drawImage(box, self.image)
            else:
                paint.setPen(WHITE)
                paint.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)

    def reveal(self):
        self.unsetCursor()
        self.bar.show()
        self.fade.start()

    def hide_controls(self):
        focus = self.focusWidget()
        if (
            self.bar.underMouse()
            or (focus is not None and self.bar.isAncestorOf(focus))
            or QApplication.activePopupWidget()
        ):
            self.fade.start()
            return
        self.setFocus()
        self.bar.hide()
        self.setCursor(Qt.CursorShape.BlankCursor)

    def toggle_black(self):
        self.cover(BLACK)

    def cover(self, colour):
        self.blank = None if self.blank == colour else colour
        self.setFocus()
        self.bar.hide()
        QToolTip.hideText()
        self.setCursor(Qt.CursorShape.BlankCursor)
        self.update()

    def mouseMoveEvent(self, event):
        self.unsetCursor()
        if event.position().y() <= 12:
            self.reveal()
        self.fade.start()

    def mousePressEvent(self, event):
        if self.bar.isVisible() and self.bar.geometry().contains(event.position().toPoint()):
            return
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self.setFocus()
            if self.blank:
                self.cover(self.blank)
            else:
                self.go(self.index + (1 if event.button() == Qt.MouseButton.LeftButton else -1))

    def wheelEvent(self, event):
        event.accept()
        delta = event.angleDelta().y() or event.pixelDelta().y()
        now = monotonic()
        if self.blank or not delta or now - self.last_turn < 0.18:
            return
        if delta * self.wheel < 0:
            self.wheel = 0
        self.wheel += delta
        if abs(self.wheel) >= 120:
            self.go(self.index - (1 if self.wheel > 0 else -1))
            self.wheel = 0
            self.last_turn = now

    def keyPressEvent(self, event):
        k = event.key()
        mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        ctrl = mods == Qt.KeyboardModifier.ControlModifier
        if k in (Key.Key_Escape, Key.Key_F5) or (ctrl and k == Key.Key_L):
            if not event.isAutoRepeat():
                self.reject()
        elif k == Key.Key_F6 or (ctrl and k == Key.Key_G):
            self.reveal()
            self.number.setFocus()
            self.number.selectAll()
        elif mods:
            super().keyPressEvent(event)
        elif k in (Key.Key_B, Key.Key_Period, Key.Key_W):
            if not event.isAutoRepeat():
                self.cover(WHITE if k == Key.Key_W else BLACK)
        elif k in (Key.Key_Space, Key.Key_Return, Key.Key_Enter) and self.blank:
            self.cover(self.blank)
        elif k in (Key.Key_Home, Key.Key_End):
            self.go(0 if k == Key.Key_Home else self.count - 1)
        elif k in (Key.Key_Left, Key.Key_Up, Key.Key_PageUp, Key.Key_Backspace):
            self.go(self.index - 1)
        elif k in (
            Key.Key_Right,
            Key.Key_Down,
            Key.Key_PageDown,
            Key.Key_Space,
            Key.Key_Return,
            Key.Key_Enter,
        ):
            self.go(self.index + 1)
        else:
            super().keyPressEvent(event)
