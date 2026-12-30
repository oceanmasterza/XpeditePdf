import os
from pathlib import Path

import pytest
from pypdf import PdfReader
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog, QLabel

from apps.repair import Review
from tests.test_desktop import wait
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_repair import damage
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("accept", [False, True])
def test_repair_worker(shell, tmp_path, monkeypatch, accept):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "damaged.pdf"
    damage(path)
    before = path.read_bytes()
    (doc,) = shell.open_paths(path)
    ready(doc)
    assert doc.repair_button.isVisible() and not doc.save_button.isEnabled()
    out = tmp_path / "recovered.pdf"
    original = Review.exec
    seen = []

    def review(dialog):
        def choose():
            seen.extend(label.text() for label in dialog.findChildren(QLabel))
            if folder := os.getenv("ASTRA_REPAIR_CAPTURE"):
                dialog.grab().save(str(Path(folder) / "review.png"))
            if accept:
                dialog.go.click()
            else:
                dialog.reject()

        QTimer.singleShot(40, dialog, choose)
        return original(dialog)

    monkeypatch.setattr(Review, "exec", review)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(out), ""))
    messages = []
    monkeypatch.setattr(doc, "notify", messages.append)
    doc.repair_button.click()
    wait(lambda: seen and not doc.busy)
    ready(doc)
    assert any("page 2" in msg for msg in seen)
    assert path.read_bytes() == before and doc.path == path and doc.state["can_repair"]
    assert out.exists() == accept
    if not accept:
        assert messages[-1] == "Repair cancelled. No copy saved."
    if accept:
        with PdfReader(out, strict=True) as saved:
            assert len(saved.pages) == 3
        (other,) = shell.open_paths(out)
        ready(other)
        assert other.repair_button.isHidden() and other.save_button.isEnabled()


def test_short_review_readable(app):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QWidget

    owner = QWidget()
    data = dict(
        count=2000,
        objects=21032,
        kept=dict(images=304, links=1300, annotations=100),
        restored_info=True,
        empty_count=40,
        empty=list(range(1000, 1030)),
        detached=21,
        omitted=dict(images=3, metadata=1, streams=17),
    )
    dialog = Review(owner, data)
    try:
        dialog.resize(440, 290)
        dialog.show()
        assert QTest.qWaitForWindowExposed(dialog)
        QTest.qWait(40)
        assert dialog.scroll.verticalScrollBar().maximum() > 0
        for item in dialog.scroll.widget().findChildren(QLabel):
            assert item.height() >= item.heightForWidth(item.width())
        assert dialog.go.height() >= dialog.go.sizeHint().height()
        assert dialog.rect().contains(dialog.go.geometry())
    finally:
        dialog.close()
        owner.deleteLater()
