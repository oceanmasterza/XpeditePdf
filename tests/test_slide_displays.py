r"""Opt-in Qt virtual displays. Run in a fresh PowerShell from the project root.

    $env:QT_QPA_PLATFORM = 'offscreen:configfile=tests/slide_displays.json'
    $env:QT_SCALE_FACTOR = '1'
    .venv\Scripts\python.exe -B -m pytest -q tests/test_slide_displays.py

This exercises the menu and worker with simulated displays, without testing hardware.
"""

import os

import pytest
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

from tests.frozen_slides import PAGES, fixture
from tests.test_desktop import wait
from tests.test_presentation import frame
from tests.test_workspace import shell as shell

pytestmark = pytest.mark.skipif(
    os.environ.get("QT_QPA_PLATFORM") != "offscreen:configfile=tests/slide_displays.json",
    reason="Run explicitly with the offscreen presentation display profile",
)


def _choose(dialog, destination, *, keyboard=False):
    assert dialog.display.isVisible() and dialog.display.isEnabled()
    if keyboard:
        dialog.display.setFocus()
        QTest.keyClick(dialog.display, Qt.Key.Key_Return)
    else:
        QTest.mouseClick(dialog.display, Qt.MouseButton.LeftButton)
    wait(lambda: isinstance(QApplication.activePopupWidget(), QMenu), timeout=2)
    menu = QApplication.activePopupWidget()
    actions = menu.actions()
    screens = QApplication.screens()
    dimensions = {"Reader": "1280 × 768", "Projector": "900 × 1440"}
    for i, (action, screen) in enumerate(zip(actions, screens, strict=True), 1):
        assert action.text() == f"Display {i}    {dimensions[screen.name()]}"
        assert action.isChecked() == (dialog.screen() == screen)
    menu.setActiveAction(actions[screens.index(destination)])
    QTest.keyClick(menu, Qt.Key.Key_Return)
    wait(lambda: QApplication.activePopupWidget() is None)


def _check(dialog, screen, number, pixels):
    wait(
        lambda: (
            dialog.screen() == screen
            and dialog.geometry() == screen.geometry()
            and dialog.image is not None
            and dialog.image.size() == QSize(*pixels)
        )
    )
    assert dialog.isFullScreen() and dialog.devicePixelRatioF() == screen.devicePixelRatio()
    assert dialog.rect().contains(dialog.bar.geometry())
    assert frame(dialog, number) == pytest.approx(PAGES[number - 1][-1], abs=1)


def test_move_slides_between_landscape_and_hidpi_portrait(shell, tmp_path):
    assert QApplication.platformName() == "offscreen"
    # The offscreen plugin can enumerate the same two displays in either order.
    screens = {screen.name(): screen for screen in QApplication.screens()}
    assert set(screens) == {"Reader", "Projector"}
    reader, projector = screens["Reader"], screens["Projector"]
    assert (reader.name(), reader.geometry(), reader.devicePixelRatio()) == (
        "Reader",
        QRect(0, 0, 1280, 768),
        1.0,
    )
    assert (projector.name(), projector.geometry(), projector.devicePixelRatio()) == (
        "Projector",
        QRect(1280, -200, 600, 960),
        1.5,
    )
    shell.setScreen(reader)
    shell.setGeometry(20, 20, 1150, 700)
    wait(lambda: shell.screen() == reader)
    path = tmp_path / "Slides.pdf"
    raw = fixture()
    path.write_bytes(raw)
    doc = shell.open_paths([path])[0]
    wait(lambda: doc.ready and not doc.busy)
    assert shell.screen() == reader
    worker = doc.bridge.worker
    geometry = shell.geometry()
    before = doc.index, doc.zoom, doc.model.epoch, doc.state.copy()
    doc.canvas.setFocus()
    prior = shell.focusWidget()
    QTest.keyClick(doc, Qt.Key.Key_F5)
    wait(lambda: doc.presentation is not None)
    dialog = doc.presentation
    try:
        _check(dialog, reader, 1, (576, 768))
        _choose(dialog, projector)
        _check(dialog, projector, 1, (900, 1200))
        QTest.keyClick(dialog, Qt.Key.Key_Right)
        _check(dialog, projector, 2, (900, 675))
        _choose(dialog, reader, keyboard=True)
        _check(dialog, reader, 2, (1024, 768))
        _choose(dialog, projector)
        _check(dialog, projector, 2, (900, 675))
        QTest.keyClick(dialog, Qt.Key.Key_Right)
        _check(dialog, projector, 3, (900, 1200))
        assert shell.screen() == reader and shell.geometry() == geometry
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        wait(lambda: doc.presentation is None)
    finally:
        if doc.presentation is not None:
            doc.presentation.reject()
    assert shell.screen() == reader and shell.geometry() == geometry
    assert shell.focusWidget() is prior and doc.navigation.active()
    assert doc.bridge.worker is worker and not doc.bridge.dead
    assert (doc.index, doc.zoom, doc.model.epoch, doc.state) == before
    assert path.read_bytes() == raw and not list(tmp_path.rglob("*.dpapi"))
