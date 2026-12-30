from contextlib import closing
from hashlib import sha256
from threading import Event

import pymupdf as pdf
import pytest
from PySide6.QtCore import QTimer

from apps.attachments import Attachments
from core import attachments as a
from core.engine import Session
from tests.test_desktop import wait
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_text_choice import app as app
from tests.test_workspace import ready
from tests.test_workspace import shell as shell


def generate(path, mode="nested"):
    with pdf.open() as d:
        d.new_page()
        root = d.pdf_catalog()
        d.xref_set_key(root, "Collection", "<</Type/Collection>>")
        kids = []
        for i, payload in enumerate((b"one", b"two" * 200000)):
            ref = d.get_new_xref()
            d.update_object(ref, "<</Type/EmbeddedFile>>")
            d.update_stream(ref, payload)
            d.xref_set_key(ref, "Params", f"<</Size {len(payload) if mode != 'size' else 2}>>")
            kid = d.get_new_xref()
            d.update_object(
                kid,
                f"<</Names [(folder{i}/a.exe) <</Type/Filespec/F(../a.exe)/EF<</F {ref} 0 R>>>>]>>",
            )
            kids.append(f"{kid} 0 R")
        if mode == "cycle":
            d.update_object(kid, f"<</Kids [{kid} 0 R]>>")
        d.xref_set_key(root, "Names", f"<</EmbeddedFiles<</Kids [{' '.join(kids)}]>>>>")
        d.save(path)


@pytest.mark.parametrize(
    "mode",
    [
        "nested",
        "cycle",
        "size",
        "cancel",
        "occupied",
        "stale",
        "blocked",
        "extension",
        "limit",
        "changed",
        "index",
    ],
)
def test_export(tmp_path, mode, monkeypatch):
    path = tmp_path / "portfolio.pdf"
    generate(path, mode)
    before = path.read_bytes()
    out = tmp_path / ("copy.txt" if mode == "extension" else "copy.bin")
    with closing(Session(path)) as s:
        cancel = Event()
        args = (s, cancel, lambda *_: None)
        if mode == "cycle":
            with pytest.raises(ValueError):
                a.inspect(*args, revision=s.revision)
            return
        report = a.inspect(*args, revision=s.revision)
        assert report["portfolio"]
        assert [i["name"] for i in report["items"]] == ["../a.exe"] * 2
        row = report["items"][1]
        options = dict(path=str(out), index=1, entry=row, revision=s.revision)
        if mode == "nested":
            result = a.save(*args, **options)
            assert out.read_bytes() == b"two" * 200000
            assert result["sha256"] == sha256(out.read_bytes()).hexdigest()
        else:
            if mode == "cancel":
                cancel.set()
            if mode == "occupied":
                out.write_bytes(b"keep")
            if mode == "stale":
                options["revision"] += 1
            if mode == "changed":
                row["ref"] += 1
            if mode == "blocked":
                s.reason = "Protected"
            if mode == "index":
                options["index"] = -1
            if mode == "limit":
                monkeypatch.setattr(a, "MAX_BYTES", 300)
            with pytest.raises((ValueError, InterruptedError, FileExistsError)):
                a.save(*args, **options)
            if mode == "occupied":
                assert out.read_bytes() == b"keep"
            else:
                assert not out.exists()
    assert path.read_bytes() == before
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_worker(shell, tmp_path, monkeypatch):
    path = tmp_path / "packet.pdf"
    generate(path)
    (doc,) = shell.open_paths(path)
    ready(doc)
    original = Attachments.exec
    seen = []

    def review(dialog):
        def choose():
            seen.append(dialog.tree.topLevelItem(1).text(1))
            dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
            dialog.go.click()

        QTimer.singleShot(40, dialog, choose)
        return original(dialog)

    monkeypatch.setattr(Attachments, "exec", review)
    out = tmp_path / "copy.bin"

    def choose(suffix, tag):
        seen.append((suffix, tag))
        return str(out)

    monkeypatch.setattr(doc, "output_path", choose)
    doc.review_attachments()
    wait(lambda: seen and not doc.busy)
    assert seen == ["folder1/a.exe", ("bin", "attachment 2")]
    assert out.read_bytes() == b"two" * 200000


@pytest.mark.parametrize("mode", ["page", "associated", "empty", "none"])
def test_locations(tmp_path, mode):
    path = tmp_path / "locations.pdf"
    payload = b"" if mode == "empty" else b"sample data"
    with pdf.open() as doc:
        doc.new_page()
        page = doc.new_page()
        if mode == "page":
            page.add_file_annot((50, 50), payload, "Report.txt")
        elif mode != "none":
            ref = doc.get_new_xref()
            doc.update_object(ref, "<</Type/EmbeddedFile>>")
            doc.update_stream(ref, payload)
            doc.xref_set_key(doc.pdf_catalog(), "AF", f"[<</F(Report.txt)/EF<</F {ref} 0 R>>>>]")
        doc.save(path)
    with closing(Session(path)) as session:
        args = (session, Event(), lambda *_: None)
        rows = a.inspect(*args, revision=session.revision)["items"]
        if mode == "none":
            assert not rows
            return
        assert len(rows) == 1 and rows[0]["name"] == "Report.txt"
        assert rows[0]["key"].startswith("Page 2," if mode == "page" else "Document file")
        out = tmp_path / "copy.bin"
        a.save(*args, revision=session.revision, path=str(out), index=0, entry=rows[0])
        assert out.read_bytes() == payload


def test_portfolio_round_trip(tmp_path):
    from pypdf import PdfReader

    path = tmp_path / "portfolio.pdf"
    generate(path)
    out = tmp_path / "saved.pdf"
    with closing(Session(path)) as session:
        session.save(out, Event())
    with PdfReader(out, strict=True) as reader:
        assert reader.root_object["/Collection"]["/Type"] == "/Collection"
        kids = reader.root_object["/Names"]["/EmbeddedFiles"]["/Kids"]
        assert len(kids) == 2
        for i, kid in enumerate(kids):
            key, spec = kid.get_object()["/Names"]
            assert key == f"folder{i}/a.exe"
            assert spec["/F"] == "../a.exe"
            assert spec["/EF"]["/F"].get_data() == (b"one", b"two" * 200000)[i]


def test_cancel_during_write(tmp_path, monkeypatch):
    path = tmp_path / "portfolio.pdf"
    generate(path)
    out = tmp_path / "copy.bin"
    with closing(Session(path)) as session:
        cancel = Event()
        args = (session, cancel, lambda *_: None)
        row = a.inspect(*args, revision=session.revision)["items"][1]
        original = a.guard

        def interrupt(token):
            if any(tmp_path.glob(".pdf-work-*")):
                token.set()
            original(token)

        monkeypatch.setattr(a, "guard", interrupt)
        with pytest.raises(InterruptedError):
            a.save(*args, revision=session.revision, index=1, entry=row, path=str(out))
    assert not out.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))
