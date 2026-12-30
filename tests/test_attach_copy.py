from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader
from PySide6.QtWidgets import QFileDialog

from core import attach_copy as add
from core import attachments
from core.engine import Session
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


def inputs(tmp_path, mode="normal"):
    original = tmp_path / "document.pdf"
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 75), "Original")
        if mode == "names":
            doc.xref_set_key(doc.pdf_catalog(), "Names", "<</Dests<</Names []>>>>")
        if mode == "existing":
            doc.embfile_add("test", b"keep")
        if mode == "portfolio":
            doc.xref_set_key(doc.pdf_catalog(), "Collection", "<</Type/Collection>>")
        doc.save(original)
    files = []
    for i in range(2):
        folder = tmp_path / f"private-{i}"
        folder.mkdir()
        p = folder / "r\u00e9sum\u00e9 (1).txt"
        p.write_bytes(b"attached" * i)
        files.append(str(p))
    return original, files, tmp_path / "output.pdf"


@pytest.mark.parametrize(
    "mode",
    [
        "normal",
        "names",
        "existing",
        "portfolio",
        "cancel",
        "limit",
        "changed",
        "collision",
        "blocked",
        "wrong",
        "tamper",
    ],
)
def test_add(tmp_path, mode, monkeypatch):
    path, files, out = inputs(tmp_path, mode)
    before = path.read_bytes()
    with closing(Session(path)) as session:
        cancel = Event()
        if mode == "cancel":
            cancel.set()
        if mode == "limit":
            monkeypatch.setattr(add, "MAX_TOTAL", 4)
        if mode == "changed":
            files.pop()
            files.append(str(tmp_path / "deleted.txt"))
        if mode == "collision":
            out.write_bytes(b"original")
        if mode == "blocked":
            session.reason = "Protected"
        if mode == "tamper":
            old = add._add

            def wrong(doc, inputs, cancel):
                expected = old(doc, inputs, cancel)
                doc[0].insert_text((40, 125), "Changed")
                return expected

            monkeypatch.setattr(add, "_add", wrong)
        opts = dict(path=str(out), files=files, revision=session.revision + (mode == "wrong"))
        args = (session, cancel, lambda *_: None)
        if mode in ("normal", "names"):
            assert add.save(*args, **opts)["count"] == 2
            assert not attachments.inspect(*args, revision=session.revision)["items"]
            with PdfReader(out, strict=True) as reader:
                assert reader.pages[0].extract_text().strip() == "Original"
                names = reader.root_object["/Names"]
                if mode == "names":
                    assert "/Dests" in names
                pairs = names["/EmbeddedFiles"]["/Names"]
                for i in range(2):
                    assert pairs[i * 2 + 1]["/UF"] == "r\u00e9sum\u00e9 (1).txt"
                    assert pairs[i * 2 + 1]["/EF"]["/F"].get_data() == b"attached" * i
            with closing(Session(out)) as opened:
                rows = attachments.inspect(
                    opened, cancel, lambda *_: None, revision=opened.revision
                )["items"]
                assert len(rows) == 2 and rows[0]["name"] == rows[1]["name"]
        else:
            with pytest.raises((ValueError, InterruptedError, FileExistsError)):
                add.save(*args, **opts)
            if mode == "collision":
                assert out.read_bytes() == b"original"
            else:
                assert not out.exists()
    assert path.read_bytes() == before
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_dialog(shell, tmp_path, monkeypatch):
    path, files, out = inputs(tmp_path)
    (doc,) = shell.open_paths(path)
    ready(doc)
    if not doc.editor:
        doc.toggle_editor()
    ready(doc)
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_args: (files, ""))
    monkeypatch.setattr(doc, "output_path", lambda *_args: str(out))
    doc.review_attachments(add=True)
    ready(doc)
    assert doc.path == path and out.is_file()
