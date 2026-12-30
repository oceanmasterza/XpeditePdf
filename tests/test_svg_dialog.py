from pathlib import Path

import pytest
from PySide6.QtWidgets import QFileDialog, QLabel

from apps import create_choice
from tests.test_desktop import wait
from tests.test_extract_choice import ensure_visible
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_svg import GRADIENT
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("dark", [True, False])
def test_svg_worker(shell, tmp_path, monkeypatch, dark):
    window = shell.current()
    if window.dark != dark:
        window.theme.click()
    dialog = create_choice.CreateChoice(window)
    dialog.show()
    source = tmp_path / "source.svg"
    source.write_text(GRADIENT)
    output = tmp_path / "source.pdf"
    target = tmp_path / "copy.svg"
    called = []
    monkeypatch.setattr(
        create_choice, "offer_open", lambda win, path, result: called.append((path, result))
    )
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args, **_kw: (str(source), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kw: (str(output), ""))
    tab = dialog.sources.button(7)
    assert tab.accessibleName() == "From SVG"
    tab.click()
    dialog.svg.browse.click()
    wait(lambda: dialog.go.isEnabled())
    for widget in dialog.svg.findChildren(QLabel):
        if widget.isVisible():
            ensure_visible(widget)
    dialog.go.click()
    wait(lambda: called and not window.busy)
    assert Path(called[0][0]) == output and called[0][1]["count"] == 1
    (doc,) = shell.open_paths(output)
    ready(doc)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kw: (str(target), ""))
    menu = doc.build_export_menu()
    next(a for a in menu.actions() if a.text() == "SVG").trigger()
    wait(lambda: not doc.busy)
    assert "<svg" in target.read_text(encoding="utf8")
