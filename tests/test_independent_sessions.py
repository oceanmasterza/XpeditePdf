"""Two live paths, histories and worker processes on a real Windows profile."""

import json
import os
from contextlib import closing, contextmanager
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import ImageChops
from pypdf import PdfReader

from core.engine import Session
from core.recovery import RecoveryError
from core.worker import DocumentWorker

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Requires Windows DPAPI and file leases")


def make_source(path):
    path.parent.mkdir()
    with pdf.open() as doc:
        for i in range(3):
            doc.new_page().insert_text((72, 72), f"Sheet {i + 1} {path.parent.name}")
        doc.save(path)


@pytest.fixture(params=["same path", "same basename"])
def pair(request, monkeypatch, tmp_path):
    profile = tmp_path / "profile"
    monkeypatch.setenv("LOCALAPPDATA", str(profile))
    first = tmp_path / "north" / "report.pdf"
    second = first if request.param == "same path" else tmp_path / "south" / first.name
    for path in {first, second}:
        make_source(path)
    originals = {path: path.read_bytes() for path in (first, second)}
    yield first, second, profile / "PDFToRuleThemAll" / "Recovery"
    assert {path: path.read_bytes() for path in originals} == originals


def snapshot(folder):
    return {path.name: path.read_bytes() for path in folder.glob("*.dpapi")}


def check_copy(path, source, index, angle):
    with path.open("rb") as stream:
        pages = PdfReader(stream, strict=True).pages
        assert len(pages) == 3
        for i, page in enumerate(pages):
            assert page.extract_text().strip() == f"Sheet {i + 1} {source.parent.name}"
            assert page.rotation == (angle if i == index else 0)
            annotations = [obj.get_object() for obj in page.get("/Annots", [])]
            assert len(annotations) == int(i == index)
            if annotations:
                assert annotations[0]["/Subtype"] == "/Highlight"
                assert len(annotations[0]["/QuadPoints"]) == 8

    # Match every base pixel to an independently rotated source page,
    # then isolate the new highlight with annotations enabled.
    with pdfium.PdfDocument(source) as original, pdfium.PdfDocument(path) as saved:
        for n in range(3):
            rotation = angle if n == index else 0
            with closing(original[n]) as old, closing(saved[n]) as new:
                reference = old.render(rotation=rotation, draw_annots=False).to_pil().convert("RGB")
                clean = new.render(draw_annots=False).to_pil().convert("RGB")
                annotated = new.render(draw_annots=True).to_pil().convert("RGB")
                assert reference.size == clean.size == annotated.size
                assert reference.tobytes() == clean.tobytes()
                diff = ImageChops.difference(clean, annotated)
                if n != index:
                    assert diff.getbbox() is None
                    continue
                if rotation:
                    diff = diff.rotate(rotation, expand=True)
                x0, y0, x1, y1 = diff.getbbox()
                assert 60 <= x0 < 75 and 92 < x1 <= 115
                assert 53 <= y0 < 70 and 71 < y1 <= 82


def edit(session, action, index=0, **args):
    return session.edit(action, index, Event(), lambda *_: None, **args)


def highlight(session, index):
    rects = [list(rect) for rect in session.doc[index].search_for("Sheet")]
    assert len(rects) == 1
    assert edit(session, "highlight", index, rects=rects)["dirty"]


def test_interleaved_history_and_conflicting_copy_names(pair, tmp_path):
    first, second, folder = pair
    with closing(Session(first)) as a, closing(Session(second)) as b:
        highlight(a, 0)
        highlight(b, 2)
        edit(a, "rotate", 0, angle=90)
        b_state = edit(b, "rotate", 2, angle=270)
        assert len(snapshot(folder)) == 2
        assert a.journal.scan() == b.journal.scan() == []
        assert edit(a, "undo")["redo"]
        assert not edit(a, "undo")["dirty"]
        remaining = snapshot(folder)
        assert len(remaining) == 1
        assert b.state() == b_state and b.doc[2].rotation == 270
        assert edit(a, "redo")["redo"]
        assert not edit(a, "redo")["redo"]
        shared = tmp_path / "result.pdf"
        assert not a.save(shared, Event())["dirty"]
        assert snapshot(folder) == remaining
        saved = shared.read_bytes()
        with pytest.raises(FileExistsError):
            b.save(shared, Event())
        assert shared.read_bytes() == saved
        assert b.state() == b_state
        assert snapshot(folder) == remaining
        check_copy(shared, first, 0, 90)
        other = tmp_path / "other.pdf"
        assert not b.save(other, Event())["dirty"]
        check_copy(other, second, 2, 270)
        assert not snapshot(folder)


def test_releasing_and_discarding_only_the_selected_owner(pair, tmp_path):
    first, second, folder = pair
    with closing(Session(second)) as live, closing(Session(first)) as restore:
        highlight(live, 2)
        surviving = snapshot(folder)
        with closing(Session(first)) as dropped:
            highlight(dropped, 0)
            edit(dropped, "rotate", 0, angle=90)
            assert not restore.journal.scan()
        assert len(snapshot(folder)) == 2
        (choice,) = restore.journal.scan()
        assert not choice["changed"]
        assert restore.recover(choice["id"], Event())["dirty"]
        with closing(Session(first)) as observer:
            assert not observer.journal.scan()
            with pytest.raises(RecoveryError):
                observer.recover(choice["id"], Event())
        assert restore.doc[0].rotation == 90 and live.doc[0].rotation == 0
        restore.journal.clear()
        assert snapshot(folder) == surviving
        assert not live.journal.scan()
        copy = tmp_path / "survivor.pdf"
        live.save(copy, Event())
        check_copy(copy, second, 2, 0)
    assert not snapshot(folder)


def send(worker, action, **args):
    worker.pipe.send_bytes(json.dumps(dict(action=action, **args)).encode())


def reply(worker):
    assert worker.pipe.poll(15)
    return json.loads(worker.pipe.recv_bytes())


def receive(worker):
    response = reply(worker)
    assert "data" in response, response
    return response["data"]


@contextmanager
def active_workers(pair):
    first, second, folder = pair
    with closing(DocumentWorker()) as a, closing(DocumentWorker()) as b:
        for worker, path in [(a, first), (b, second)]:
            send(worker, "open", path=str(path))
        for worker in (a, b):
            assert receive(worker)["checkpoints"] == []
        for worker, index in [(a, 0), (b, 2)]:
            send(worker, "edit", kind="highlight", index=index, rects=[[72, 60, 102, 75]])
        for worker in (a, b):
            assert receive(worker)["dirty"]
        for worker, index, angle in [(a, 0, 90), (b, 2, 270)]:
            send(worker, "edit", kind="rotate", index=index, angle=angle)
        for worker in (a, b):
            assert receive(worker)["revision"] == 2
        assert len(snapshot(folder)) == 2
        yield a, b


def test_crashed_child_reacquired_while_peer_remains_live(pair, tmp_path):
    first, second, folder = pair
    with active_workers(pair) as (a, b):
        with closing(Session(first)) as replacement:
            assert not replacement.journal.scan()
            # Kill only the disposable child created by this test, after its edit reply.
            a.proc.terminate()
            a.proc.join(10)
            assert not a.proc.is_alive()
            (item,) = replacement.journal.scan()
            if first != second:
                with closing(Session(second)) as unrelated:
                    assert unrelated.journal.scan() == []
                    with pytest.raises(RecoveryError):
                        unrelated.recover(item["id"], Event())
            assert replacement.recover(item["id"], Event())["undo"]
            first_copy = tmp_path / "restored.pdf"
            replacement.save(first_copy, Event())
            check_copy(first_copy, first, 0, 90)
        assert len(snapshot(folder)) == 1
        send(b, "edit", kind="undo", index=2)
        assert receive(b)["redo"]
        send(b, "edit", kind="redo", index=2)
        assert receive(b)["dirty"]
        second_copy = tmp_path / "running.pdf"
        send(b, "save", path=str(second_copy))
        assert not receive(b)["dirty"]
        check_copy(second_copy, second, 2, 270)
    assert not snapshot(folder)


def test_concurrent_publication_and_discard_preserve_loser(pair, tmp_path):
    first, second, folder = pair
    candidates = [(first, 0, 90), (second, 2, 270)]
    destination = tmp_path / "result.pdf"
    with active_workers(pair) as workers:
        for worker in workers:
            send(worker, "save", path=str(destination))
        results = [reply(worker) for worker in workers]
        (winner,) = [i for i, result in enumerate(results) if "data" in result]
        loser = 1 - winner
        assert not results[winner]["data"]["dirty"] and results[loser]["error"]
        check_copy(destination, *candidates[winner])
        published = destination.read_bytes()
        pending = snapshot(folder)
        assert len(pending) == 1
        # Discard further work in the successful tab while its sibling still owns edits.
        send(workers[winner], "edit", kind="rotate", index=1, angle=90)
        assert receive(workers[winner])["dirty"]
        assert len(snapshot(folder)) == 2
        assert workers[winner].close(discard=True)
        assert snapshot(folder) == pending
        with closing(Session(candidates[loser][0])) as observer:
            assert observer.journal.scan() == []
    # Closing without confirmed discard must leave only the unpublished revision.
    assert snapshot(folder) == pending
    with closing(Session(candidates[loser][0])) as observer:
        (choice,) = observer.journal.scan()
        assert observer.recover(choice["id"], Event())["dirty"]
        separate = tmp_path / "recovered-result.pdf"
        observer.save(separate, Event())
        check_copy(separate, *candidates[loser])
    assert destination.read_bytes() == published
    assert not snapshot(folder)
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_competing_recovery_prompts_have_one_owner(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile"))
    source = tmp_path / "shared" / "report.pdf"
    make_source(source)
    before = source.read_bytes()
    with closing(Session(source)) as dropped:
        highlight(dropped, 1)
        edit(dropped, "rotate", 1, angle=90)
    with closing(DocumentWorker()) as a, closing(DocumentWorker()) as b:
        workers = (a, b)
        choices = []
        # Both clients saw the checkpoint before either pressed Restore.
        for worker in workers:
            send(worker, "open", path=str(source))
            (choice,) = receive(worker)["checkpoints"]
            choices.append(choice["id"])
        assert choices[0] == choices[1]
        for worker in workers:
            send(worker, "recover", token=choices[0])
        results = [reply(worker) for worker in workers]
        (owner,) = [i for i, result in enumerate(results) if "data" in result]
        assert results[owner]["data"]["dirty"]
        assert "error" in results[1 - owner]
        workers[1 - owner].close(discard=True)
        with closing(Session(source)) as watcher:
            assert not watcher.journal.scan()
        copy = tmp_path / "selected.pdf"
        send(workers[owner], "save", path=str(copy))
        assert not receive(workers[owner])["dirty"]
        check_copy(copy, source, 1, 90)
    with closing(Session(source)) as watcher:
        assert not watcher.journal.scan()
    assert source.read_bytes() == before


def test_broken_worker_cannot_acknowledge_discard(pair):
    _, _, folder = pair
    with active_workers(pair) as (a, b):
        before = snapshot(folder)
        a.proc.terminate()
        a.proc.join(10)
        assert not a.close(discard=True)
        assert snapshot(folder) == before
        assert b.close(discard=True)
        assert len(snapshot(folder)) == 1
