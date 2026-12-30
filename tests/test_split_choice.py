"""Review an exact partition, then check each published page independently."""

import os
from contextlib import closing
from pathlib import Path
from threading import Event

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from apps.split_choice import SplitChoice
from benchmarks.large import make_pdf
from core.export import execute
from core.split_plan import parse
from tests.test_desktop import wait
from tests.test_ink_notice import reader as reader
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_split import _pixels
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


@pytest.mark.parametrize("mode,values", [("ranges", "1-2, 3, 4-7"), ("after", "2,3")])
def test_uneven_split_real_worker(shell, tmp_path, monkeypatch, mode, values):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    source = tmp_path / "Seven.pdf"
    make_pdf(source, 7)
    before = source.read_bytes()
    (doc,) = shell.open_paths(source)
    ready(doc)
    doc.switch.click()
    doc.goto(2)
    ready(doc)
    doc.rotate.click()
    ready(doc)
    revision = doc.state["revision"]
    assert doc.state["dirty"]
    result = tmp_path / "By chapter"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
    preview = []

    def choose():
        dlg = QApplication.activeModalWidget()
        dlg.mode.setCurrentIndex(dlg.mode.findData(mode))
        dlg.values.setText(values)
        dlg.folder.setText(result.name)
        preview.extend(dlg.model.index(i, 0).data() for i in range(dlg.model.rowCount()))
        dlg.go.click()

    QTimer.singleShot(0, choose)
    doc.split_pages()
    wait(lambda: not doc.busy)
    assert preview == ["Pages-001-002.pdf", "Pages-003.pdf", "Pages-004-007.pdf"]
    assert sorted(p.name for p in result.iterdir()) == preview
    assert doc.state["revision"] == revision and doc.index == 2 and doc.state["dirty"]
    page = 0
    with pdfium.PdfDocument(source) as original:
        for filename in preview:
            path = result / filename
            with PdfReader(path, strict=True) as opened, pdfium.PdfDocument(path) as rendered:
                assert len(opened.pages) == len(rendered)
                for i, item in enumerate(opened.pages):
                    assert f"Field report ID{page + 1:06d}" in item.extract_text()
                    assert item.rotation == (90 if page == 2 else 0)
                    if page == 2:
                        with (
                            closing(original[page]) as src,
                            closing(
                                src.render(scale=1.25, rotation=90, draw_annots=True)
                            ) as rotated,
                        ):
                            image = rotated.to_pil().convert("RGB")
                            assert (image.size, image.tobytes()) == _pixels(rendered, i)
                    else:
                        assert _pixels(original, page) == _pixels(rendered, i)
                    page += 1
    assert page == 7 and source.read_bytes() == before
    assert not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize(
    "ends",
    [
        [],
        [1, 2],
        [0, 3],
        [3, 3],
        [2, 1, 3],
        [1, 4],
        [True, 3],
        ["1", 3],
        [1.0, 3],
        "1,3",
        {},
        [None, 3],
    ],
)
def test_invalid_partition_refused_before_creation(session, tmp_path, ends):
    dest = tmp_path / "Bad"
    with pytest.raises(ValueError):
        execute("split", session, Event(), pytest.fail, path=str(dest), ends=ends)
    assert not dest.exists() and not list(tmp_path.glob(".pdf-work-*"))


@pytest.mark.parametrize(
    "mode,values",
    [
        ("fixed", "0"),
        ("fixed", "01.0"),
        ("after", "1,1"),
        ("after", "2,1"),
        ("after", "7"),
        ("after", "1,,4"),
        ("after", "1;2"),
        ("after", "1,9"),
        ("ranges", "1,3-7"),
        ("ranges", "1-3,3-7"),
        ("ranges", "1-6"),
        ("ranges", "2-7"),
        ("ranges", "1-2,3-1,4-7"),
        ("ranges", "1-7,"),
        ("ranges", "1-7,8"),
        ("ranges", ""),
        ("unknown", "1"),
        ("after", "1" * 32768),
    ],
)
def test_reject_bad_input(mode, values):
    with pytest.raises(ValueError):
        parse(7, mode, values)


@pytest.mark.parametrize("dark,count", [(False, 5), (True, 100000)])
def test_preview_and_keyboard(reader, app, dark, count):
    _, win, _ = reader
    if dark:
        win.toggle_theme()
    win.state["count"] = count
    dlg = SplitChoice(win)
    dlg.open()
    try:
        QTest.qWait(30)
        assert dlg.model.rowCount() == count
        assert (
            dlg.model.plan.ends is None
            and dlg.model.index(count - 1, 0).data() == f"Pages-{count:03d}.pdf"
        )
        dlg.mode.setCurrentIndex(1)
        assert not dlg.go.isEnabled()
        dlg.values.setText("1, 3")
        assert dlg.go.isEnabled()
        dlg.mode.setCurrentIndex(2)
        assert not dlg.go.isEnabled()
        dlg.values.setText(f"1,2-3,4-{count}")
        assert dlg.model.rowCount() == 3 and dlg.go.isEnabled()
        assert dlg.model.index(2, 2).data() == f"{count - 3:,}"
        if folder := os.getenv("ASTRA_SPLIT_CAPTURE"):
            QTest.qWait(40)
            assert dlg.grab().save(str(Path(folder) / f"split-{count}.png"))
        dlg.mode.setCurrentIndex(1)
        assert dlg.values.text() == "1, 3"
        for invalid in ("", "..", "CON", "one/two", "parts.", "a:b"):
            dlg.folder.setText(invalid)
            assert not dlg.go.isEnabled()
        QTest.keyClick(dlg, Qt.Key.Key_Escape)
        assert not dlg.isVisible()
    finally:
        dlg.deleteLater()


@pytest.mark.parametrize("stage", ["cancel", "revision", "page", "reader"])
def test_stale_document_after_picker(shell, source, tmp_path, monkeypatch, stage):
    (doc,) = shell.open_paths(source)
    ready(doc)
    doc.switch.click()
    called = []

    def picker(*args):
        called.append(True)
        if stage == "cancel":
            return ""
        if stage == "revision":
            doc.state["revision"] += 1
        elif stage == "page":
            doc.index += 1
        else:
            doc.switch.click()
        return str(tmp_path)

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", picker)
    monkeypatch.setattr(doc, "job", lambda *_args, **_kwargs: pytest.fail("Unexpected publication"))
    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().go.click())
    doc.split_pages()
    assert called == [True] and not (tmp_path / (source.stem + " - split")).exists()


@pytest.mark.parametrize("mode,text", [("after", "1"), ("ranges", "1, 2-3")])
@pytest.mark.parametrize("collision", [False, True])
def test_no_partial_output_after_boundary(session, tmp_path, mode, text, collision):
    destination = tmp_path / "Parts"
    cancel = Event()

    def progress(done, total):
        if done == total:
            if collision:
                destination.mkdir()
                (destination / "Pages-001.pdf").write_bytes(b"unrelated")
            else:
                cancel.set()

    with pytest.raises(FileExistsError if collision else InterruptedError):
        execute(
            "split", session, cancel, progress, path=destination, **parse(3, mode, text).arguments()
        )
    if collision:
        assert list(destination.iterdir()) == [destination / "Pages-001.pdf"]
        assert (destination / "Pages-001.pdf").read_bytes() == b"unrelated"
    else:
        assert not destination.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_every_partition_through_twelve_pages():
    for count in range(1, 13):
        for mask in range(1 << (count - 1)):
            cuts = [n for n in range(1, count) if mask & (1 << (n - 1))]
            spans = list(zip([1] + [n + 1 for n in cuts], cuts + [count], strict=True))
            ranges = ",".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)
            plan = parse(count, "ranges", ranges)
            if cuts:
                assert (
                    plan.arguments() == parse(count, "after", ",".join(map(str, cuts))).arguments()
                )
            assert plan.files == len(spans)
            for i, (a, b) in enumerate(spans):
                name = f"Pages-{a:03d}.pdf" if a == b else f"Pages-{a:03d}-{b:03d}.pdf"
                assert plan.part(i) == (a - 1, b, name)
