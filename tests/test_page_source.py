"""Read-only source cursor lifecycle with the actual serial worker command loop."""

import json
import os
from contextlib import closing
from hashlib import sha256
from threading import Event
from types import SimpleNamespace

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest

from benchmarks.large import make_pdf
from core import engine, page_source, stage, storage, worker
from tests.test_cursor import adapter as adapter
from tests.test_cursor import injected as injected

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows file cursor")


@pytest.fixture(scope="module")
def manual(tmp_path_factory):
    root = tmp_path_factory.mktemp("compact")
    if not storage._protected_staging(root):
        pytest.skip("Local NTFS required")
    path = root / "Maintenance 25k.pdf"
    make_pdf(path, 25_000)
    original = sha256(path.read_bytes()).digest()
    yield path
    with path.open("r+b") as file:
        assert sha256(file.read()).digest() == original


class Script:
    """Capture messages and raster strips separately without a desktop process."""

    def __init__(self, path, *actions):
        self.commands = iter([dict(action="open", path=str(path)), *actions])
        self.replies = []
        self.strips = []
        self.closed = False
        self.ack = SimpleNamespace(value=0)

    def recv_bytes(self):
        command = next(self.commands, None)
        if command is None:
            raise EOFError
        if callable(command):
            command = command()
        return json.dumps(command).encode()

    def send_bytes(self, payload):
        if isinstance(payload, memoryview):
            self.strips.append(bytes(payload))
        else:
            item = json.loads(payload)
            if "progress" not in item:
                self.replies.append(item)

    def close(self):
        self.closed = True

    def run(self, cancel=None):
        worker.run(self, cancel or Event(), self.ack)
        assert self.closed
        return self.replies


@pytest.fixture
def opened(monkeypatch):
    original = page_source.open_source
    borrowed = []

    def remember(session):
        view = original(session)
        borrowed.append(view)
        return view

    monkeypatch.setattr(page_source, "open_source", remember)
    return borrowed


RENDER = dict(action="render", index=0, zoom=1)
FIND = dict(action="find", index=0, query="ID010000", direction=1)
STOP = dict(action="stop", discard=True)


def test_parked_render_cache_preserves_borrowed_cursor(manual, opened):
    def check_cursor():
        assert len(opened) == 1 and not opened[0].document.is_closed
        return RENDER

    job = Script(manual, RENDER, dict(action="release_render_cache"), check_cursor, STOP)
    _, before, trimmed, after = job.run()
    assert trimmed == {"data": {}, "pixels": False}
    assert before == after and before["pixels"]
    assert len(opened) == 1 and opened[0].document.is_closed


def test_links_before_and_after_borrowing_cursor(manual, opened):
    links = dict(action="page_links", index=24_999)
    job = Script(manual, links, RENDER, links, STOP)
    _, before, _, after = job.run()
    assert len(opened) == 1 and opened[0].document.is_closed
    assert before == after
    assert after["data"] == dict(index=24_999, count=25_000, revision=0, partial=False, items=[])


def test_worker_uses_one_view_then_detaches_before_edit_and_save(manual, opened, tmp_path):
    target = tmp_path / "Edited.pdf"
    with closing(engine.Session(manual)) as reference:
        frame, pixels = reference.render(0, 1)

    def verify_closed():
        assert len(opened) == 1
        assert opened[0].document.is_closed
        assert opened[0]._owner._display is None
        with pytest.raises(PermissionError):
            manual.open("r+b")
        return RENDER

    job = Script(
        manual,
        RENDER,
        dict(action="prefetch", index=3, zoom=0.5),
        dict(action="thumb", index=5, zoom=1),
        dict(action="tile", index=0, x=0, y=0, edge=128, zoom=4),
        FIND,
        dict(action="edit", kind="rotate", index=0, angle=90),
        verify_closed,
        dict(action="edit", kind="undo", index=0),
        dict(action="edit", kind="redo", index=0),
        dict(action="save", path=str(target)),
        STOP,
    )
    replies = job.run()
    assert job.ack.value == 1
    assert len(replies) == 11 and not any("error" in item for item in replies)
    assert replies[1]["data"] == json.loads(json.dumps(frame))
    assert job.strips[0] == pixels
    assert replies[5]["data"]["index"] == 9999
    assert replies[7]["data"]["rotation"] == 90
    assert not replies[-1]["data"]["dirty"]
    assert len(opened) == 1 and opened[0]._owner.lock.closed
    with closing(pdfium.PdfDocument(target)) as doc, closing(doc[0]) as first:
        assert len(doc) == 25_000 and first.get_rotation() == 90


def test_read_view_has_identical_search_filter_and_hit_geometry(manual):
    with closing(engine.Session(manual)) as reference, closing(engine.Session(manual)) as session:
        with closing(page_source.open_source(session)) as source:
            original = session.doc
            for query, direction in [("ID010000", 1), ("id000315", -1), ("No such line", 1)]:
                args = dict(
                    index=0,
                    query=query,
                    direction=direction,
                    cancel=Event(),
                    progress=lambda *_: None,
                )
                assert session.find(**args, _source=source) == reference.find(**args)
                source.check()
            for key in ("data", "spans", "blocks", "membership"):
                assert getattr(session._index, key) == getattr(reference._index, key)
            assert session.doc is original and not original.is_closed
        assert session.doc is original and session.state()["revision"] == 0


@pytest.mark.parametrize("action", ["render", "prefetch", "thumb", "find", "tile", "slide"])
def test_io_fault_before_header_is_terminal(manual, opened, injected, action):
    def trip():
        assert len(opened) == 1
        injected.configure(1, 0)
        if action == "find":
            return FIND
        if action == "slide":
            return dict(action=action, index=9999, width=100, height=200, revision=0)
        command = dict(RENDER, action=action, index=9999)
        if action == "tile":
            command.update(x=0, y=0, edge=64)
        return command

    job = Script(manual, RENDER, trip, STOP)
    replies = job.run()
    assert injected.counter(2) == 1
    assert len(replies) == 3 and replies[-1] == {"source_failed": True}
    assert len(job.strips) == 1
    assert not job.ack.value
    assert opened[0].document.is_closed and opened[0]._owner.lock.closed


def test_failed_activation_after_path_close_is_terminal(manual, opened, monkeypatch):
    def fail(self):
        self._owner.doc.close()
        raise MemoryError("Simulated error after path close")

    monkeypatch.setattr(page_source.PageSource, "activate", fail)
    job = Script(manual, RENDER, dict(RENDER, action="thumb"), dict(action="outline"), STOP)
    assert job.run()[1:] == [{"source_failed": True}]
    assert not job.ack.value and not job.strips
    assert opened[0].document.is_closed and opened[0]._owner.lock.closed


def test_failed_initialisation_keeps_path_usable(manual, opened, monkeypatch):
    def unavailable():
        raise RuntimeError("Unverified adapter")

    monkeypatch.setattr(stage, "_library", unavailable)
    job = Script(manual, RENDER, RENDER, STOP)
    replies = job.run()
    assert opened == [None]
    assert replies[1]["data"]["width"] == 612 and replies[2] == replies[1]
    assert job.strips[0] == job.strips[1]


def test_new_session_state_failure_preserves_old_open_document(manual, source, monkeypatch, opened):
    state = engine.Session.state

    def fail_on_new(self):
        if self.path == source:
            raise ValueError("Cannot describe new file")
        return state(self)

    monkeypatch.setattr(engine.Session, "state", fail_on_new)
    job = Script(
        manual,
        RENDER,
        dict(action="open", path=str(source), discard=True),
        dict(RENDER, index=9999),
        STOP,
    )
    replies = job.run()
    assert replies[2] == {"error": "Cannot describe new file"}
    assert replies[3]["data"]["index"] == 9999
    assert len(opened) == 1 and opened[0].document.is_closed
    with source.open("r+b"):
        pass


def test_close_failure_never_reaches_save_or_acknowledges_discard(manual, opened, tmp_path):
    target = tmp_path / "Unwritten.pdf"

    def trip():
        # Native seek error is held until the pre-dispatch close check.
        with pytest.raises(pdf.mupdf.FzErrorBase):
            opened[0]._stream.fz_seek(-1, os.SEEK_SET)
        return dict(action="save", path=str(target))

    job = Script(manual, RENDER, trip, STOP)
    replies = job.run()
    assert len(replies) == 3 and replies[-1] == {"source_failed": True}
    assert not target.exists() and not job.ack.value
    assert opened[0].document.is_closed and opened[0]._owner.lock.closed


def test_cancellation_without_io_error_keeps_session_usable(manual, opened):
    cancel = Event()
    cancel.set()

    def clear():
        cancel.clear()
        return RENDER

    job = Script(manual, FIND, clear, STOP)
    replies = job.run(cancel)
    assert replies[1] == {"error": "Cancelled"}
    assert replies[2]["pixels"] is True
    assert len(opened) == 1 and opened[0].document.is_closed
    assert job.ack.value == 1


def test_small_file_bypasses_source_optimisation(source, opened):
    job = Script(source, RENDER, STOP)
    assert job.run()[1]["pixels"] is True
    assert not opened


@pytest.mark.parametrize("action", ["render", "find", "prefetch", "slide"])
def test_cursor_failure_yields_one_terminal_event(action):
    from apps.bridge import Bridge, Receiver

    message = json.dumps({"source_failed": True}).encode()
    receiver = Receiver(SimpleNamespace(recv_bytes=lambda _: message))
    bridge = Bridge()
    bridge.active = action
    bridge.current = pytest.fail
    bridge.queue["pending"] = lambda: pytest.fail("Unexpected work")
    errors = []
    receiver.response.connect(bridge.receive)
    receiver.lost.connect(bridge.disconnected)
    bridge.fatal.connect(errors.append)
    bridge.paint_error.connect(pytest.fail)
    bridge.failed.connect(pytest.fail)
    receiver.run()
    bridge.disconnected()
    assert bridge.dead and not bridge.queue and not bridge.current
    assert len(errors) == 1 and "read reliably" in errors[0]


@pytest.mark.parametrize("problem", ["unreadable", "wrong-file", "identity"])
def test_reconnect_failure_stops_before_saving_anything(
    manual, source, tmp_path, opened, monkeypatch, problem
):
    target = tmp_path / "No copy.pdf"
    refs = []

    def switch():
        def reopen(path):
            assert opened[0].document.is_closed
            if problem == "unreadable":
                raise PermissionError("cannot reopen")
            refs.append(engine.open_pdf(source if problem == "wrong-file" else path))
            if problem == "identity":
                opened[0]._owner.stamp = (0, 0, 0, 0)
            return refs[-1]

        assert opened[0]._owner.doc.is_closed
        with pytest.raises(PermissionError):
            manual.open("r+b")
        monkeypatch.setattr(page_source, "open_pdf", reopen)
        return dict(action="save", path=str(target))

    job = Script(manual, RENDER, switch, STOP)
    assert job.run()[-1] == dict(source_failed=True)
    assert all(d.is_closed for d in refs)
    assert not target.exists() and not job.ack.value
    assert opened[0]._owner.lock.closed


def test_no_reopen_when_worker_ends(manual, opened, monkeypatch):
    monkeypatch.setattr(page_source, "open_pdf", lambda *_: pytest.fail("Reopening on close"))
    job = Script(manual, RENDER, STOP)
    assert job.run()[-1]["pixels"]
    assert opened[0]._owner.lock.closed and opened[0].document.is_closed and job.ack.value


def test_path_reader_for_shorter_manual(tmp_path, opened):
    path = tmp_path / "Quick reading.pdf"
    make_pdf(path, 10000)
    assert Script(path, RENDER, STOP).run()[-1]["pixels"]
    assert not opened


def test_recovery_branch_never_uses_the_second_cursor(manual, opened, monkeypatch):
    monkeypatch.setattr(engine.Journal, "scan", lambda self: [{"label": "recover me"}])
    job = Script(manual, RENDER, STOP)
    result = job.run()
    assert result[0]["data"]["checkpoints"] and result[-1]["pixels"] and not opened


@pytest.mark.parametrize(
    "reason",
    ["read-only", "non-local", "ineligible-bytes", "revision", "existing-index", "many-xrefs"],
)
def test_eligibility_precedes_native_load(manual, monkeypatch, reason):
    with closing(engine.Session(manual)) as session:
        if reason == "read-only":
            session.reason = "Read only"
        elif reason == "non-local":
            monkeypatch.setattr(storage, "_protected_staging", lambda *_: False)
        elif reason == "ineligible-bytes":
            session.stamp = (*session.stamp[:2], (24 << 20) + 1, session.stamp[3])
        elif reason == "revision":
            session.revision = 2
        elif reason == "existing-index":
            session._index = object()
        else:
            monkeypatch.setattr(session.doc, "xref_length", lambda: 500000)
        monkeypatch.setattr(stage, "_library", lambda: pytest.fail("Attempted native binding"))
        assert page_source.open_source(session) is None


def test_failed_switch_with_pending_edit_preserves_recovery(tmp_path, source, monkeypatch):
    other = tmp_path / "Other.pdf"
    make_pdf(other, 2)
    state = engine.Session.state

    def fail_on_new(self):
        if self.path == other:
            raise ValueError("Cannot describe new file")
        return state(self)

    monkeypatch.setattr(engine.Session, "state", fail_on_new)
    job = Script(
        source,
        dict(action="edit", kind="rotate", index=1, angle=90),
        dict(action="open", path=str(other), discard=True),
        dict(RENDER, index=1),
    )
    result = job.run()
    assert result[1]["data"]["dirty"] and result[2].get("error")
    assert result[3]["data"]["rotation"] == 90
    with closing(engine.Session(source)) as reopened:
        assert len(reopened.journal.scan()) == 1


def test_non_view_command_keeps_index_but_releases_native_objects(manual, opened):
    def later():
        view = opened[0]
        assert view.document.is_closed and not view._owner.doc.is_closed
        assert view._owner._index is not None
        return FIND

    job = Script(manual, FIND, dict(action="images", index=0), later, STOP)
    replies = job.run()
    assert len(opened) == 1
    assert replies[1]["data"] == replies[-1]["data"]
    assert "error" not in replies[2] and job.ack.value == 1


@pytest.fixture(scope="module")
def linked_manual(manual):
    target = manual.with_name("Navigation.pdf")
    target.write_bytes(manual.read_bytes())
    with pdf.open(target) as d:
        d.set_toc([[1, "Start", 1], [2, "Révision", 10000], [1, "Finish", len(d)]])
        page = d[9999]
        page.add_text_annot((115, 88), "Check platform")
        d.saveIncr()
    old = sha256(target.read_bytes()).digest()
    yield target
    with target.open("r+b") as stream:
        assert sha256(stream.read()).digest() == old


BOOKMARKS = dict(action="outline")
COMMENTS = dict(action="marks", index=9999)
NOTE_INFO = dict(action="note_info", index=9999, revision=0)


def test_navigation_keeps_the_active_source_until_mutation(linked_manual, opened):
    def current():
        (view,) = opened
        assert not view.document.is_closed and view._owner.doc.is_closed
        with pytest.raises(PermissionError):
            linked_manual.open("r+b")
        return FIND

    def changed():
        (view,) = opened
        assert view.document.is_closed and not view._owner.doc.is_closed
        return COMMENTS

    job = Script(
        linked_manual,
        dict(RENDER, index=9999),
        BOOKMARKS,
        COMMENTS,
        NOTE_INFO,
        current,
        dict(action="edit", kind="note", index=9999, point=[55, 65], comment="New"),
        changed,
        STOP,
    )
    results = job.run()
    assert job.ack.value == 1 and len(results) == 8
    assert results[2]["data"]["items"] == [
        [0, "Start", 0],
        [1, "Révision", 9999],
        [0, "Finish", 24999],
    ]
    (external,) = results[3]["data"]["marks"]
    assert results[1]["data"]["note_bounds"] == [external["rect"]]
    assert external["comment"] == "Check platform" and external["identifier"] is None
    assert results[4]["data"]["edge"] == 16
    assert results[5]["data"]["index"] == 9999
    assert results[6]["data"]["revision"] == 1
    original, added = results[7]["data"]["marks"]
    assert original == external and added["identifier"] and added["comment"] == "New"


@pytest.mark.parametrize("action", [BOOKMARKS, COMMENTS, NOTE_INFO])
def test_fault_during_navigation_has_no_result(linked_manual, opened, injected, action):
    def inject():
        injected.configure(1, 0)
        return action

    job = Script(linked_manual, RENDER, inject, STOP)
    result = job.run()
    assert injected.counter(2) == 1
    assert result[2:] == [{"source_failed": True}]
    assert not job.ack.value and len(job.strips) == 1
    assert opened[0].document.is_closed and opened[0]._owner.lock.closed


@pytest.mark.parametrize("scenario", ["clean", "dirty", "cancel", "fault", "identity", "invalid"])
def test_validation_during_first_edit(manual, opened, monkeypatch, scenario):
    cancel = Event()
    checks = []
    original = engine.check_page_objects
    rotate = dict(action="edit", kind="rotate", index=0, angle=90)

    def check(doc, signal):
        view = opened[0]
        assert not view._owner.pages_checked
        buffered = doc is view.document
        checks.append(buffered)
        if buffered and scenario == "cancel":
            cancel.set()
        if buffered and scenario == "fault":
            with pytest.raises(pdf.mupdf.FzErrorBase):
                view._stream.fz_seek(-1, os.SEEK_SET)
            cancel.set()
        if scenario == "invalid":
            raise ValueError("Nonunique page object")
        original(doc, signal)

    def switch():
        view = opened[0]
        assert view._owner._index is not None
        assert not view.document.is_dirty
        if scenario == "dirty":
            view.document[0].set_rotation(180)
            assert view.document.is_dirty
        if scenario == "identity":

            def fail(path):
                assert view.document.is_closed
                assert not view._owner.pages_checked
                raise PermissionError("Simulated reopen failure")

            monkeypatch.setattr(page_source, "open_pdf", fail)
        return rotate

    def retry():
        assert not opened[0]._owner.pages_checked
        cancel.clear()
        return rotate

    monkeypatch.setattr(engine, "check_page_objects", check)
    job = Script(
        manual,
        dict(FIND, query="ID000002"),
        switch,
        *([retry] if scenario == "cancel" else []),
        STOP,
    )
    replies = job.run(cancel)
    view = opened[0]
    assert view.document.is_closed and view._owner.lock.closed
    if scenario in ("identity", "fault"):
        assert replies[-1] == {"source_failed": True}
        assert checks == [True] and not job.ack.value and not view._owner.pages_checked
        return
    assert job.ack.value
    if scenario == "invalid":
        assert checks == [True, False] and replies[-1] == {"error": "Nonunique page object"}
        assert not view._owner.pages_checked
        return
    assert replies[-1]["data"]["dirty"] and view._owner.pages_checked
    if scenario == "cancel":
        assert replies[-2] == {"error": "Cancelled"}
        assert checks == [True, False, False]
    else:
        assert checks == [scenario == "clean"]


@pytest.mark.parametrize(
    ("before", "after", "message"),
    [
        (b"/Kids [254 0 R 256 0 R", b"/Kids [254 0 R 254 0 R", "unique page object"),
        (b"/Type /Pages /Parent 2 0 R", b"/Rotate 45   /Parent 2 0 R", "Invalid page rotation"),
        (b"/Type /Pages /Parent 2 0 R", b"/Rotate null /Parent 2 0 R", "null page property"),
    ],
)
def test_invalid_tree_cannot_pass_first_edit(manual, tmp_path, opened, before, after, message):
    path = tmp_path / "Invalid.pdf"
    data = manual.read_bytes()
    assert before in data and len(before) == len(after)
    original = data.replace(before, after, 1)
    path.write_bytes(original)
    job = Script(
        path,
        dict(FIND, query="ID000001"),
        dict(action="edit", kind="rotate", index=0, angle=90),
        STOP,
    )
    replies = job.run()
    assert len(opened) == 1 and opened[0] is not None
    assert message in replies[-1]["error"]
    assert not opened[0]._owner.pages_checked
    assert path.read_bytes() == original and job.ack.value
