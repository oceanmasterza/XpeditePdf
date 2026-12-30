"""Verify filtered marks independently of the JSON writer."""

import json
from contextlib import closing, contextmanager
from threading import Event

import pymupdf as pdf
import pytest

from core import comment_export, mark_review, storage
from core.engine import Session
from tests.test_document_marks import notes
from tests.test_page_source import STOP, Script


@pytest.fixture
def sample(tmp_path):
    note = '=SUM(A1:A2)\n"工程" café 🌉' + "é" * 8000
    path = notes(tmp_path / "Original.pdf", note, "Exclude", note)
    original = path.read_bytes()
    target = tmp_path / "Report.json"
    rows = [[0, "Text", note], [1, "Text", "Exclude"], [2, "Text", note]]
    args = dict(
        revision=0,
        indices=[0, 2],
        expected=comment_export.fingerprint(rows, [0, 2]),
        target=str(target),
    )
    yield path, target, args, note
    assert path.read_bytes() == original
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_filtered_worker_export(sample):
    path, target, args, note = sample
    action = dict(action="comment_export", **args)
    result = Script(path, action, action, STOP).run()
    assert result[-2]["data"] == {"rows": 2}
    assert result[-1]["data"] == {"occupied": True}
    assert json.loads(target.read_bytes()) == {
        "marks": [{"page": n, "type": "Text", "comment": note} for n in (1, 3)]
    }


@pytest.mark.parametrize(
    "change",
    [
        {"revision": 1},
        {"revision": False},
        {"expected": "0" * 64},
        {"indices": []},
        {"indices": [True]},
        {"indices": [-1]},
        {"indices": [3]},
        {"indices": [0, 0]},
        {"indices": [2, 0]},
        {"indices": [1, 2]},
        {"indices": [50000]},
    ],
)
def test_refuse_mismatch(sample, change):
    path, target, args, _ = sample
    with closing(Session(path)) as session, pytest.raises(ValueError):
        comment_export.save(session, Event(), None, **(args | change))
    assert not target.exists()


@pytest.mark.parametrize("fault", ["cancel", "replace", "change", "extra", "corrupt"])
def test_no_publication_after_late_failure(sample, monkeypatch, fault):
    path, target, args, _ = sample
    publish = storage.publish_export
    cancel = Event()

    @contextmanager
    def interrupt(filename, verify):
        with publish(filename, verify) as stream:
            if fault in ("extra", "corrupt"):
                write = stream.write

                def altered(data):
                    return write(data + b"!" if fault == "extra" else b"X" * len(data))

                monkeypatch.setattr(stream, "write", altered)
            yield stream
            if fault == "cancel":
                cancel.set()
            if fault == "replace":
                target.write_bytes(b"other")
            if fault == "change":
                session.revision += 1

    monkeypatch.setattr(storage, "publish_export", interrupt)
    with closing(Session(path)) as session, pytest.raises((ValueError, OSError)):
        comment_export.save(session, cancel, None, **args)
    if fault == "replace":
        assert target.read_bytes() == b"other"
    else:
        assert not target.exists()


def test_copy_restriction_rechecked(tmp_path):
    path, target = tmp_path / "Restricted.pdf", tmp_path / "Output.json"
    with pdf.open() as doc:
        doc.new_page().add_text_annot((50, 50), "Secret")
        doc.save(path, encryption=pdf.PDF_ENCRYPT_AES_256, owner_pw="owner", permissions=0)
    job = dict(action="comment_export", revision=0, indices=[0], expected="", target=str(target))
    assert "restricts copying" in Script(path, job, STOP).run()[-1]["error"]
    assert not target.exists()


def test_unsupported_extension_and_changed_comment(sample):
    path, target, args, _ = sample
    with closing(Session(path)) as session:
        with pytest.raises(ValueError, match="json"):
            comment_export.save(session, Event(), None, **(args | {"target": path}))
        page = session.doc[0]
        page.first_annot.set_info(content="Changed")
        assert mark_review.document_marks(session, Event(), None)["rows"][0][2] == "Changed"
        with pytest.raises(ValueError, match="changed"):
            comment_export.save(session, Event(), None, **args)
    assert not target.exists()
