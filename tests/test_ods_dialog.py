"""Real Editor worker and reviewed ODS export with file pickers substituted."""

from pathlib import Path
from threading import Event

import pytest
from PySide6.QtWidgets import QFileDialog

from apps import create_choice
from apps.table_choice import TableChoice
from core import ods
from tests.test_desktop import wait
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_ods import ROWS, write
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("dark", [True, False])
def test_review_ods(shell, tmp_path, monkeypatch, dark):
    win = shell.current()
    if win.dark != dark:
        win.theme.click()
    source = tmp_path / "Orders.ods"
    write(source)
    original = source.read_bytes()
    created = tmp_path / "Reimport.pdf"
    output = tmp_path / "Export.ods"
    called = []
    monkeypatch.setattr(
        create_choice, "offer_open", lambda win, path, result: called.append(Path(path))
    )
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args, **_kw: (str(source), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kw: (str(created), ""))
    dialog = create_choice.CreateChoice(win)
    dialog.show()
    dialog.sources.button(3).click()
    dialog.csv.browse.click()
    assert not dialog.csv.delimiter.isEnabled() and "ODS" in dialog.status.text()
    dialog.go.click()
    wait(lambda: called and not win.busy)
    assert called == [created]
    (doc,) = shell.open_paths(created)
    ready(doc)
    menu = doc.build_export_menu()
    next(a for a in menu.actions() if a.text() == "ODS").trigger()
    wait(lambda: not doc.busy)
    review = doc.findChild(TableChoice)
    assert review and review.windowTitle() == "Export table to ODS"
    assert review.model.index(1, 1).data() == "=1+2"
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_args, **_kw: (str(output.with_suffix("")), "")
    )
    review.save.click()
    wait(lambda: not doc.busy)
    assert source.read_bytes() == original
    ods.verify(output.read_bytes(), ROWS, Event())
