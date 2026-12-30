"""Thumbnail replies should repaint the current document only."""

from unittest.mock import Mock

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from apps.view import Sidebar, Thumbnails
from tests.test_desktop import app as app


def test_thumbnail_reply_updates_viewport(app, monkeypatch):
    bridge = Mock()
    model = Thumbnails(bridge)
    side = Sidebar(model)
    update = Mock()
    monkeypatch.setattr(side.viewport(), "update", update)

    def request():
        model.refresh(1)
        assert model.data(model.index(0), Qt.ItemDataRole.DecorationRole) is None
        return bridge.submit.call_args.args[1]

    stale = request()
    current = request()
    update.reset_mock()
    image = QImage(24, 32, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.red)
    stale({"image": image})
    update.assert_not_called()
    assert not model.cache
    current({"image": image})
    update.assert_called_once_with()
    assert not model.cache[0].isNull()
    side.deleteLater()
