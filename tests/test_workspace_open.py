"""Restore never discards, substitutes or replays a document."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core import workspace_open
from core.engine import Session
from core.workspace_stamp import stamp_at
from tests.test_page_source import Script
from tests.test_password_worker import specimen


def record(path):
    return dict(
        path=str(path),
        stamp=list(stamp_at(path)),
        count=3,
        index=2,
        zoom=2,
        flow=False,
        anchor=[[0, 0], [1, 1]],
    )


def start(view, *commands, cancel=None):
    job = Script(None)
    job.commands = iter([dict(action="restore_view", view=view), *commands])
    return job.run(cancel=cancel)


def test_source_stamp_and_fresh_worker(source):
    view = record(source)
    original = source.read_bytes()
    opened, refused = Script(source, dict(action="restore_view", view=view)).run()
    assert opened["data"]["original_stamp"] == view["stamp"][:4] and "empty tab" in refused["error"]
    opened, page = start(view, dict(action="render", index=2, zoom=1))
    assert opened["data"]["original_stamp"] == view["stamp"][:4]
    assert page["pixels"] and page["data"]["index"] == 2
    assert source.read_bytes() == original


@pytest.mark.parametrize("change", ["replace", "missing", "stamp", "index", "extra", "cancel"])
def test_refuse_before_parsing(source, monkeypatch, change):
    view = record(source)
    event = Event()
    if change == "replace":
        source.rename(source.with_suffix(".old"))
        source.write_bytes(b"Another file")
    elif change == "missing":
        source.rename(source.with_suffix(".moved"))
    elif change == "stamp":
        view["stamp"][3] += 1
    elif change == "index":
        view["index"] = True
    elif change == "extra":
        view.update(discard=True)
    elif change == "cancel":
        event.set()
    monkeypatch.setattr(
        workspace_open, "Session", lambda *_: pytest.fail("Unexpected parser access")
    )
    assert start(view, cancel=event) == [dict(data={"skipped": True}, pixels=False)]


def test_refuse_unrecovered_work(source, tmp_path):
    view = record(source)
    with closing(Session(source)) as doc:
        doc.edit("rotate", 0, Event(), None, angle=90)
    checkpoints = {p: p.read_bytes() for p in tmp_path.rglob("*.dpapi")}
    assert checkpoints and start(view) == [dict(data={"skipped": True}, pixels=False)]
    assert checkpoints == {p: p.read_bytes() for p in tmp_path.rglob("*.dpapi")}
    (opened,) = Script(source).run()
    assert "original_stamp" not in opened["data"] and len(opened["data"]["checkpoints"]) == 1


def test_refuse_protected_page_without_prompt(tmp_path):
    path, _, _ = specimen(tmp_path)
    assert start(dict(record(path), count=2, index=1)) == [
        dict(data={"skipped": True}, pixels=False)
    ]
    with path.open("r+b") as stream:
        assert stream.read(5) == b"%PDF-"


def test_refuse_forms_and_incorrect_count(tmp_path, source):
    assert start(dict(record(source), count=9)) == [dict(data={"skipped": True}, pixels=False)]
    path = tmp_path / "Check.pdf"
    with pdf.open(source) as doc:
        field = pdf.Widget()
        field.field_type = pdf.PDF_WIDGET_TYPE_CHECKBOX
        field.rect = pdf.Rect(100, 100, 140, 140)
        field.field_name = "Agreed"
        doc[0].add_widget(field)
        doc.save(path)
    (opened,) = Script(path).run()
    assert opened["data"]["has_forms"] and "original_stamp" not in opened["data"]
    assert start(record(path)) == [dict(data={"skipped": True}, pixels=False)]


def test_same_length_rewrite_with_previous_mtime_is_skipped(source, monkeypatch):
    import os
    from time import sleep

    from core.storage import identity

    record_before = record(source)
    stat = source.stat()
    before = source.read_bytes()
    sleep(0.025)
    source.write_bytes(before.replace(b"ReportLab", b"ReportXYZ"))
    assert source.read_bytes() != before
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert list(identity(source)) == record_before["stamp"][:4]
    monkeypatch.setattr(
        workspace_open, "Session", lambda *_: pytest.fail("Changed file reached parser")
    )
    assert start(record_before) == [dict(data={"skipped": True}, pixels=False)]
