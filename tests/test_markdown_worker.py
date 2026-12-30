"""Drive both Markdown operations through the actual application worker."""

from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox

from apps.create_choice import CreateChoice
from apps.extract_choice import ExtractChoice
from tests.test_create_choice import active, destination, wait
from tests.test_create_choice import app as app
from tests.test_create_choice import win as win
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts


def test_markdown_worker(win, tmp_path, monkeypatch):
    source = tmp_path / "Report.md"
    original = b"# Findings\n\nReview **each** item."
    source.write_bytes(original)
    target = source.with_suffix(".pdf")
    out = tmp_path / "Export.md"
    win.welcome_create.click()
    d = active(CreateChoice)
    d.sources.button(6).click()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(source), ""))
    d.markdown.browse.click()
    destination(monkeypatch, target)
    d.go.click()
    prompt = active(QMessageBox)
    assert target.exists() and not win.path
    prompt.button(QMessageBox.StandardButton.Open).click()
    wait(lambda: win.ready and win.path == target)
    assert [word[4] for word in win.canvas.data["words"]] == ["Findings", "Review", "each", "item."]
    before = target.read_bytes()

    def select(dialog):
        dialog.set_pages(1, 1)
        dialog.accept()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ExtractChoice, "exec", select)
    destination(monkeypatch, out)
    win.export_as("md")
    wait(lambda: not win.busy and out.exists())
    assert out.read_bytes() == original + b"\n"
    assert target.read_bytes() == before and source.read_bytes() == original


def test_export_in_independent_markdown_reader(app, tmp_path):
    from contextlib import closing
    from threading import Event

    from PySide6.QtGui import QTextDocument, QTextFormat, QTextTable

    from core.creation import create
    from core.engine import Session
    from core.export import execute
    from tests.frozen_ocr import MARKDOWN, verify_markdown

    source = tmp_path / "Harbor.md"
    source.write_bytes(MARKDOWN.encode("utf8"))
    target = source.with_suffix(".pdf")
    out = tmp_path / "Roundtrip.md"
    create(target, Event(), lambda *_: None, markdown=source)
    with closing(Session(target)) as session:
        execute("export", session, Event(), lambda *_: None, fmt="md", path=out, first=0, last=1)
    verify_markdown(tmp_path)
    reader = QTextDocument()
    reader.setMarkdown(
        out.read_text(encoding="utf8"),
        QTextDocument.MarkdownFeature.MarkdownDialectGitHub
        | QTextDocument.MarkdownFeature.MarkdownNoHTML,
    )
    assert reader.firstBlock().blockFormat().headingLevel() == 1
    assert reader.find("north").charFormat().fontWeight() >= 700
    assert reader.find("south").charFormat().fontItalic()
    assert reader.find("Gate A").currentList() is not None
    assert (
        reader.find("https://example.invalid/chart").charFormat().anchorHref()
        == "https://example.invalid/chart"
    )
    (grid,) = [frame for frame in reader.rootFrame().childFrames() if isinstance(frame, QTextTable)]
    assert (grid.rows(), grid.columns()) == (2, 2)
    assert grid.cellAt(1, 1).firstCursorPosition().block().text() == "2.75"
    assert reader.find("depth = 17").blockFormat().hasProperty(QTextFormat.Property.BlockCodeFence)
