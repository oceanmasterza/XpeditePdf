"""Run selected Qt tests only on the owner's left display, with no system changes.

Use python -m tests.left_display <pytest node IDs>. Use only in-process widget
checks. External apps, native pickers, projection and screen changes are out of scope.
"""

import os
import sys


def main():
    import pytest
    from PySide6.QtCore import QEvent, QObject, QPoint, Qt
    from PySide6.QtWidgets import QApplication, QWidget

    if not sys.argv[1:] or any(
        not node.startswith("tests/") or "::" not in node for node in sys.argv[1:]
    ):
        raise SystemExit("Choose individual in-process tests with explicit pytest node IDs.")
    if os.name != "nt" or os.getenv("QT_QPA_PLATFORM", "windows") != "windows":
        raise SystemExit("A native Windows desktop is required.")
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
    app = QApplication(["Astra left display checks"])
    screens = sorted(app.screens(), key=lambda screen: screen.geometry().left())
    target = screens[0]
    if (
        len(screens) != 3
        or target.geometry().getRect() != (-1920, 0, 1920, 1080)
        or target.geometry().right() >= min(s.geometry().left() for s in screens[1:])
        or target is app.primaryScreen()
    ):
        raise SystemExit("Cannot verify the owner's left monitor. Keep tests offscreen.")
    area = target.availableGeometry()
    safe = area.adjusted(32, 48, -32, -32)
    print("Left only", target.name(), area, flush=True)

    class Placement(QObject):
        moving = False
        shows = 0
        checks = 0

        def eventFilter(self, widget, event):
            kind = event.type()
            if self.moving or kind not in (
                QEvent.Type.Show,
                QEvent.Type.Move,
                QEvent.Type.Resize,
                QEvent.Type.Paint,
            ):
                return False
            if not isinstance(widget, QWidget) or not widget.isWindow():
                return False
            first = kind == QEvent.Type.Show
            if not first and not widget.isVisible():
                return False
            if first:
                self.shows += 1
            self.moving = True
            try:
                frame = widget.frameGeometry()
                if not area.contains(frame):
                    if kind != QEvent.Type.Paint:
                        widget.resize(widget.size().boundedTo(safe.size()))
                        widget.move(
                            safe.center() - QPoint(widget.width() // 2, widget.height() // 2)
                        )
                    if not area.contains(widget.frameGeometry()):
                        print(
                            "Refusing out-of-bounds test window", type(widget).__name__, flush=True
                        )
                        os._exit(3)
                if first:
                    print(type(widget).__name__, widget.frameGeometry(), flush=True)
                if kind == QEvent.Type.Paint:
                    self.checks += 1
            finally:
                self.moving = False
            return False

    placement = Placement(app)
    app.installEventFilter(placement)
    code = pytest.main(["-q", "-s", "--tb=short", "-p", "no:cacheprovider", *sys.argv[1:]])
    app.removeEventFilter(placement)
    print("Window shows", placement.shows, "paint checks", placement.checks)
    return code or (0 if placement.shows and placement.checks else 4)


if __name__ == "__main__":
    sys.exit(main())
