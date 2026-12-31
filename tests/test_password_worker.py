"""Original-only, one-shot opening through the serial worker, with generated PDFs."""

import json
import os
from contextlib import closing
from secrets import token_hex
from threading import Event

import pymupdf as pdf
import pytest

from core import engine
from core.password_open import OPEN_ERROR, Challenge, valid
from core.worker import DocumentWorker
from tests.test_page_source import Script

VIEW = dict(action="render", index=0, zoom=1)
PROMPT = dict(password_required=True, challenge=1, retry=False)
FAILED = {"error": OPEN_ERROR}


def specimen(tmp_path, role="user"):
    path = tmp_path / "Résumé.pdf"
    user = token_hex(8) if role == "owner" else " é " + token_hex(8) + " ü "
    owner = user if role == "both" else token_hex(10)
    with pdf.open() as doc:
        for n in (1, 2):
            page = doc.new_page(width=200, height=160)
            page.insert_text((24, 42), f"Ledger page {n}")
            page.draw_rect((28, 60, 178, 120), fill=(0.2, 0.65, 0.85))
        doc.set_toc([[1, "See page two", 2]])
        pixels = doc[0].get_pixmap().samples
        doc.save(
            path,
            encryption=pdf.PDF_ENCRYPT_AES_128 if role == "owner" else pdf.PDF_ENCRYPT_AES_256,
            user_pw=user,
            owner_pw=owner,
            permissions=0,
        )
    return path, owner if role == "owner" else user, pixels


def submit(value, serial=1):
    return dict(action="authenticate", challenge=serial, password=value)


def check_private(value, messages):
    if value in json.dumps(messages, ensure_ascii=False):
        pytest.fail("A response repeated the supplied input.")


@pytest.mark.parametrize("role", ["user", "owner", "both"])
def test_only_screen_reading_after_authorised_open(tmp_path, role, monkeypatch):
    path, value, pixels = specimen(tmp_path, role)
    original = path.read_bytes()

    def unexpected_scan(*args):
        pytest.fail("An authenticated session must not scan recovery data.")

    monkeypatch.setattr(engine.Journal, "scan", unexpected_scan)
    job = Script(
        path,
        submit(value),
        VIEW,
        dict(VIEW, action="thumb"),
        dict(VIEW, action="prefetch", preview=True),
        dict(VIEW, action="tile", x=0, y=0, edge=100),
        dict(action="slide", index=0, revision=0, width=200, height=160),
        dict(action="find", index=0, query="Ledger", direction=1),
        dict(action="outline"),
        submit(value),
    )
    prompt, opened, view, thumb, prefetch, tile, slide, found, outline, replay = job.run()
    check_private(value, job.replies)
    assert prompt == {"data": PROMPT, "pixels": False}
    state = opened["data"]
    assert state["count"] == 2 and state["reason"] and state["checkpoints"] == []
    assert not any(state[k] for k in ("can_copy", "can_print", "undo", "redo", "dirty"))
    assert view["data"]["words"] == prefetch["data"]["words"] == []
    assert all(item["pixels"] for item in (view, thumb, prefetch, tile, slide))
    assert len(job.strips) == 5 and job.strips[0] == job.strips[2] == job.strips[4] == pixels
    assert found["data"]["index"] == 0 and found["data"]["hits"]
    assert outline["data"]["items"] == [[0, "See page two", 1]]
    assert replay == FAILED
    assert not list(tmp_path.rglob("*.dpapi"))
    with path.open("r+b") as source:
        assert source.read() == original


def test_parked_reader_keeps_authorised_view_only(tmp_path):
    path, password, pixels = specimen(tmp_path)
    job = Script(path, submit(password), VIEW, dict(action="release_render_cache"), VIEW)
    _, opened, before, trimmed, after = job.run()
    assert trimmed == {"data": {}, "pixels": False}
    assert not opened["data"]["can_copy"] and before == after
    assert b"".join(job.strips) == pixels * 2
    check_private(password, job.replies)


def test_authorised_internal_links_return_only_page_geometry(tmp_path):
    path = tmp_path / "Read only.pdf"
    password = token_hex(10)
    with pdf.open() as doc:
        doc.new_page()
        doc.new_page()
        doc[0].insert_text((45, 65), "Internal")
        doc[0].insert_link({"kind": pdf.LINK_GOTO, "page": 1, "from": pdf.Rect(40, 45, 95, 70)})
        doc.save(
            path,
            encryption=pdf.PDF_ENCRYPT_AES_256,
            user_pw=password,
            owner_pw=token_hex(10),
            permissions=0,
        )
    job = Script(path, submit(password), dict(action="page_links", index=0))
    _, opened, result = job.run()
    assert not opened["data"]["can_copy"]
    assert result["data"] == dict(
        index=0, count=2, revision=0, partial=False, items=[[40, 45, 95, 70, 1]]
    )
    check_private(password, job.replies)


def test_command_boundary_denies_outputs_and_secondary_tools(tmp_path):
    path, value, _ = specimen(tmp_path, "owner")
    target = tmp_path / "output.pdf"
    commands = [
        dict(action="save", path=str(target)),
        dict(action="edit", index=0, kind="rotate", angle=90),
        dict(action="print_page", index=0, zoom=1),
        dict(action="export", fmt="txt", path=str(target.with_suffix(".txt")), first=0, last=1),
    ]
    commands.extend(
        dict(action=action)
        for action in (
            "split",
            "bilingual",
            "translate",
            "read_aloud",
            "form_fields",
            "inspect_checkboxes",
            "save_checkboxes",
            "marks",
            "note_info",
            "ink_info",
            "page_review",
            "text_info",
            "text_preview",
            "images",
            "table_preview",
            "table_save",
            "orientation",
            "ocr_words",
            "recover",
            "restore_view",
            "future_command",
        )
    )
    job = Script(path, submit(value), *commands, VIEW)
    _, opened, *denied, final = job.run()
    assert opened["data"]["count"] == 2
    assert len(denied) == len(commands)
    assert all("reading only" in item["error"] for item in denied)
    assert final["data"]["rotation"] == 0 and final["data"]["words"] == []
    assert not any(tmp_path.glob("output*"))
    assert not list(tmp_path.rglob("*.dpapi"))


def test_rejection_is_a_new_explicit_attempt_and_stale_id_is_ignored(tmp_path, monkeypatch):
    path, value, _ = specimen(tmp_path)
    actual = engine._Document.authenticate
    calls = 0

    def reject_once(self, credential):
        nonlocal calls
        calls += 1
        return 0 if calls == 1 else actual(self, credential)

    monkeypatch.setattr(engine._Document, "authenticate", reject_once)
    job = Script(path, submit(value), submit(value), submit(value, True), submit(value, 2))
    first, retry, stale, boolean, opened = job.run()
    check_private(value, job.replies)
    assert first["data"] == PROMPT
    assert retry == {"data": dict(PROMPT, challenge=2, retry=True), "pixels": False}
    assert stale == boolean == FAILED
    assert opened["data"]["count"] == 2 and calls == 2


def test_replaced_file_and_superseded_open_never_submit(tmp_path, source, monkeypatch):
    path, value, _ = specimen(tmp_path)
    same_bytes = path.read_bytes()

    def replace():
        other = tmp_path / "fresh.pdf"
        other.write_bytes(same_bytes)
        os.replace(other, path)  # No candidate lock should survive a challenge.
        return submit(value)

    def unexpected(*args):
        pytest.fail("Stale input reached the native API.")

    monkeypatch.setattr(engine._Document, "authenticate", unexpected)
    job = Script(
        path,
        replace,
        submit(value),
        dict(action="open", path=str(path)),
        dict(action="open", path=str(source)),
        submit(value, 2),
        VIEW,
    )
    first, changed, stale, second, ordinary, superseded, rendered = job.run()
    assert first["data"] == PROMPT and second["data"] == dict(PROMPT, challenge=2)
    assert changed == stale == superseded == FAILED
    assert ordinary["data"]["count"] == 3 and rendered["data"]["words"]
    assert path.read_bytes() == same_bytes


def test_credential_failure_never_returns_exception_details(tmp_path, monkeypatch, capfd):
    path, value, _ = specimen(tmp_path)

    def native_error(self, credential):
        raise RuntimeError(credential)

    monkeypatch.setattr(engine._Document, "authenticate", native_error)
    job = Script(path, submit(value), submit(value))
    _, failed, replay = job.run()
    check_private(value, job.replies)
    assert failed == replay == FAILED
    with pytest.raises(Challenge) as prompt:
        engine.Session(path, probe=True)
    with pytest.raises(ValueError, match="protected PDF") as failure:
        engine.Session(path, probe=True, attempt=(prompt.value.stamp, value))
    assert failure.value.__context__ is None
    with pytest.raises(ValueError, match="password"):
        engine.open_pdf(path)
    with path.open("r+b"):
        pass
    check_private(value, capfd.readouterr())


@pytest.mark.parametrize("mode", ["cancel", "change", "success"])
@pytest.mark.skipif(os.name != "nt", reason="Windows recovery checkpoints")
def test_discard_only_at_successful_open(tmp_path, source, mode, monkeypatch):
    path, value, _ = specimen(tmp_path)
    cancel = Event()
    actual = engine._Document.authenticate
    saved = {}

    def checkpoint():
        return {p.name: p.read_bytes() for p in tmp_path.rglob("*.dpapi")}

    def check_before_prompt():
        saved.update(checkpoint())
        assert len(saved) == 1
        return dict(action="open", path=str(path), discard=True)

    def authenticate(self, credential):
        assert checkpoint() == saved
        status = actual(self, credential)
        if mode == "cancel":
            cancel.set()
        return status

    def final_view():
        cancel.clear()
        return VIEW

    monkeypatch.setattr(engine._Document, "authenticate", authenticate)
    rotate = dict(action="edit", index=0, kind="rotate", angle=90)
    job = Script(
        source,
        rotate,
        check_before_prompt,
        rotate if mode == "change" else VIEW,
        submit(value),
        final_view,
    )
    _, dirty, challenge, previous, submitted, final = job.run(cancel)
    assert dirty["data"]["dirty"] and challenge["data"] == PROMPT
    if mode == "success":
        assert previous["data"]["rotation"] == 90
        assert submitted["data"]["count"] == 2 and not checkpoint()
        assert final["data"]["rotation"] == 0
    else:
        assert submitted == FAILED
        assert final["data"]["rotation"] == (180 if mode == "change" else 90)
        assert checkpoint() and (mode == "change" or checkpoint() == saved)


def test_exact_validation_and_no_inline_password_or_path_override(tmp_path, monkeypatch):
    assert valid(" ") and valid("🙂" * 31 + "éA")
    for invalid in (None, 1, "", "a\0b", "\n", "\r", "\ud800", "a" * 128, "é" * 64):
        assert not valid(invalid)
    path, value, _ = specimen(tmp_path)

    def unexpected(*args):
        pytest.fail("An unbound input reached authentication.")

    monkeypatch.setattr(engine._Document, "authenticate", unexpected)
    job = Script(
        path,
        dict(submit(value), path=str(path)),
        submit(value),
        dict(action="open", path=str(path), password=value),
        dict(action="open", path=str(path), probe=True, attempt=[[], value]),
        dict(action="open", path=str(path), discard=1),
    )
    _, *denied = job.run()
    check_private(value, job.replies)
    assert all("error" in item for item in denied)


def test_spawned_worker_releases_source_after_read_only_open(tmp_path):
    path, value, _ = specimen(tmp_path)
    original = path.read_bytes()
    with closing(DocumentWorker()) as worker:

        def request(data):
            worker.pipe.send_bytes(json.dumps(data).encode())
            assert worker.pipe.poll(15)
            reply = json.loads(worker.pipe.recv_bytes())
            check_private(value, reply)
            return reply["data"]

        assert request(dict(action="open", path=str(path))) == PROMPT
        with path.open("r+b"):
            pass
        assert not request(submit(value))["can_copy"]
        if os.name == "nt":
            with pytest.raises(PermissionError):
                path.open("r+b")
    with path.open("r+b") as source:
        assert source.read() == original
