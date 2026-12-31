"""Exercise real Windows DPAPI and process locks in disposable local profiles."""

import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from threading import Event

import pypdfium2 as pdfium
import pytest
from PIL import Image
from pypdf import PdfReader

from core import recovery
from core.engine import Session
from core.recovery import Journal, RecoveryError
from core.storage import identity

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Needs Windows DPAPI and file sharing")

ROTATE = [{"kind": "rotate", "page": 1, "angle": 90}]
EXTRA = [*ROTATE, {"kind": "duplicate", "page": 0}]


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    monkeypatch.setenv("LOCALAPPDATA", str(profile))
    return profile / "PDFToRuleThemAll" / "Recovery"


def journal(source):
    return Journal(source, identity(source))


@pytest.mark.parametrize("streamed", [False, True])
def test_cancel_during_large_checkpoint_preserves_previous_file(tmp_path, monkeypatch, streamed):
    target = tmp_path / "checkpoint"
    target.write_bytes(b"previous")
    signal = Event()
    original = recovery.tempfile.NamedTemporaryFile
    writes = []

    def interrupting_file(**kwargs):
        staged = original(**kwargs)
        write = staged.write

        def interrupt(block):
            size = write(block)
            writes.append(size)
            signal.set()
            return size

        staged.write = interrupt
        return staged

    monkeypatch.setattr(recovery.tempfile, "NamedTemporaryFile", interrupting_file)
    data = bytes(3 * 1024 * 1024 + 17)
    with pytest.raises(InterruptedError):
        recovery._atomic_write(target, iter([data]) if streamed else data, signal)
    assert writes == [1024 * 1024]
    assert target.read_bytes() == b"previous"
    assert not list(tmp_path.glob(".checkpoint-*"))


@pytest.mark.parametrize("decode", [True, False])
def test_cancel_during_history_validation(decode):
    signal = Event()

    class History(list):
        def __iter__(self):
            for index, op in enumerate(super().__iter__()):
                if index == 100:
                    signal.set()
                assert index <= 256
                yield op

    with pytest.raises(InterruptedError):
        recovery._ops(History(ROTATE * 600), decode=decode, cancel=signal)


def test_checkpoint_digest_matches_legacy_json_and_can_be_cancelled():
    import hashlib

    records = [
        {"page": i, "kind": "note", "value": "Café 日本語", "xy": [1.25, -0.0]} for i in range(600)
    ]
    digest = hashlib.sha256()
    for record in records:
        digest.update(
            json.dumps(record, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
        )
        digest.update(b"\n")
    assert recovery._history_digest(records) == digest.hexdigest()
    signal = Event()

    def interrupted():
        for index, record in enumerate(records):
            if index == 128:
                signal.set()
            assert index <= 256
            yield record

    with pytest.raises(InterruptedError):
        recovery._history_digest(interrupted(), signal)


def test_write_benchmark_uses_private_profile(tmp_path, profile):
    from benchmarks.recovery_write import run

    original = os.environ["LOCALAPPDATA"]
    results = run(tmp_path, 2)
    assert os.environ["LOCALAPPDATA"] == original and not profile.exists()
    assert not list((tmp_path / "PDFToRuleThemAll" / "Recovery").iterdir())
    for mode in ("create", "replace"):
        assert len(results[mode]) == 2
        for row in results[mode]:
            assert 0 <= row["fsync"] <= row["total"]
            assert 0 <= row["_dpapi"] <= row["total"]
            assert ("_lease" in row) == (mode == "create")


def test_private_roundtrip_and_windows_interoperability(source, profile):
    before = source.read_bytes()
    history = [
        *EXTRA,
        {"kind": "append", "page": 1, "path": str(source), "stamp": identity(source)},
        {"kind": "image", "page": 1, "xref": 7, "image": bytes(range(256)) * 4096},
        {"kind": "replace", "page": 1, "value": "INVOICE-MARKER-197 café"},
        {"kind": "highlight", "page": 1, "rects": [[1.25, 2, 3, 4]]},
        {"kind": "ocr", "page": 1, "words": [{"text": "APRÈS", "line": [1, 2, 3]}]},
    ]
    writer, reader = journal(source), journal(source)
    try:
        assert reader.scan() == [] and not profile.exists()
        writer.write(history)
        writer.close()
        (path,) = profile.glob("*.dpapi")
        assert source.stem not in path.name
        encrypted = path.read_bytes()
        assert b"INVOICE-MARKER" not in encrypted and b"sample" not in encrypted
        assert bytes(range(256)) not in encrypted
        # Confirm independently that .NET can read the current-user DPAPI
        # payload as JSON. Never print or log the plaintext history.
        env = dict(os.environ, SYNTHETIC_JOURNAL=str(path))
        command = """
        $ErrorActionPreference = 'Stop'
        Add-Type -AssemblyName System.Security
        $blob = [IO.File]::ReadAllBytes($env:SYNTHETIC_JOURNAL)
        $data = [Security.Cryptography.ProtectedData]::Unprotect(
            $blob, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
        $doc = [Text.Encoding]::UTF8.GetString($data) | ConvertFrom-Json
        if ($doc.format -ne 1 -or $doc.past[4].value -notlike 'INVOICE-MARKER-*') { exit 2 }
        """
        subprocess.run(
            [
                os.path.join(
                    os.environ["SystemRoot"],
                    "System32",
                    "WindowsPowerShell",
                    "v1.0",
                    "powershell.exe",
                ),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                command,
            ],
            env=env,
            check=True,
            timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        (item,) = reader.scan()
        assert not item["changed"] and item["modified_ns"] > 0
        assert reader.claim(item["id"]) == history
        reader.clear()
        assert not list(profile.iterdir())
        assert source.read_bytes() == before
    finally:
        writer.close()
        reader.close()


def test_two_windows_dismissal_and_exclusive_claim(source, profile):
    a, b, c = (journal(source) for _ in range(3))
    try:
        a.write(ROTATE)
        b.write(EXTRA)
        assert not c.scan()
        a.close()
        (candidate,) = c.scan()
        c.close()  # dismissal must not delete the abandoned work
        assert a.claim(candidate["id"]) == ROTATE
        with pytest.raises(RecoveryError, match="Another window"):
            c.claim(candidate["id"])
        a.close()
        b.close()
        choices = c.scan()
        assert len(choices) == 2
        assert choices[0]["modified_ns"] >= choices[1]["modified_ns"]
        assert c.claim(candidate["id"]) == ROTATE
        c.write([])
        (remaining,) = a.scan()
        assert remaining["id"] != candidate["id"] and a.claim(remaining["id"]) == EXTRA
        a.clear()
        assert not list(profile.iterdir())
    finally:
        for item in a, b, c:
            item.close()


def test_abrupt_process_exit_releases_lease(source, profile):
    before = source.read_bytes()
    script = """
import os, sys
from core.recovery import Journal
from core.storage import identity
source = sys.argv[1]
writer = Journal(source, identity(source))
writer.write([dict(kind='rotate', page=1, angle=90)])
os._exit(7)
"""
    process = subprocess.run(
        [sys.executable, "-c", script, str(source)],
        cwd=Path(__file__).resolve().parents[1],
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=30,
    )
    assert process.returncode == 7
    assert not list(profile.glob("*.lock"))
    reader = journal(source)
    try:
        (item,) = reader.scan()
        assert reader.claim(item["id"]) == ROTATE
        reader.write(EXTRA)
        reader.close()
        assert reader.claim(item["id"]) == EXTRA
        reader.clear()
        assert source.read_bytes() == before
    finally:
        reader.close()


def test_process_exit_after_flush_before_rename_keeps_previous_revision(source, profile):
    script = """
import os, sys
from core.recovery import Journal
from core.storage import identity
source = sys.argv[1]
writer = Journal(source, identity(source))
prior = [dict(kind='rotate', page=1, angle=90)]
writer.write(prior)
os.replace = lambda *_: os._exit(9)
writer.write(prior + [dict(kind='replace', page=1, value="STAGED-TEXT")])
"""
    process = subprocess.run(
        [sys.executable, "-c", script, str(source)],
        cwd=Path(__file__).resolve().parents[1],
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=30,
    )
    assert process.returncode == 9
    # A hard exit can leave an encrypted staging file. It is never advertised as
    # an acknowledged edit. The earlier revision remains independently readable.
    (staged,) = profile.glob("*.tmp")
    assert b"STAGED-TEXT" not in staged.read_bytes()
    with closing(journal(source)) as reader:
        (item,) = reader.scan()
        assert reader.claim(item["id"]) == ROTATE
        reader.clear()


@pytest.mark.parametrize("failure", ["dpapi", "flush", "replace"])
def test_failed_checkpoint_preserves_previous(source, profile, monkeypatch, failure):
    owner = journal(source)
    try:
        owner.write(ROTATE)
        (path,) = profile.glob("*.dpapi")
        before = path.read_bytes()

        def fail(*args, **kwargs):
            raise OSError("injected checkpoint failure")

        with monkeypatch.context() as patch:
            if failure == "dpapi":
                patch.setattr(recovery, "_dpapi", fail)
            else:
                patch.setattr(recovery.os, "fsync" if failure == "flush" else "replace", fail)
            with pytest.raises(RecoveryError, match="protect"):
                owner.write(EXTRA)
        assert path.read_bytes() == before
        assert not list(profile.glob("*.tmp"))
        owner.close()
        assert owner.claim(owner.scan()[0]["id"]) == ROTATE
        owner.clear()
    finally:
        owner.close()


def test_locked_checkpoint_cannot_be_deleted_or_replaced(source, profile):
    owner = journal(source)
    try:
        owner.write(ROTATE)
        (path,) = profile.glob("*.dpapi")
        before = path.read_bytes()
        with path.open("rb"):
            with pytest.raises(RecoveryError):
                owner.write(EXTRA)
            with pytest.raises(RecoveryError):
                owner.clear()
            assert not journal(source).scan()
        assert path.read_bytes() == before
        owner.clear()
    finally:
        owner.close()


def test_cancel_after_flush_keeps_last_checkpoint(source, profile, monkeypatch):
    cancel = Event()
    owner = journal(source)
    try:
        owner.write(ROTATE)
        (path,) = profile.glob("*.dpapi")
        before = path.read_bytes()
        flush = recovery.os.fsync

        def cancel_after_flush(fd):
            flush(fd)
            cancel.set()

        monkeypatch.setattr(recovery.os, "fsync", cancel_after_flush)
        with pytest.raises(InterruptedError):
            owner.write(EXTRA, cancel=cancel)
        assert path.read_bytes() == before
        assert not list(profile.glob("*.tmp"))
    finally:
        owner.close()


def test_source_replaced_and_stale_reference(source, profile):
    old = journal(source)
    old.write(ROTATE)
    old.close()
    (item,) = old.scan()
    source.write_bytes(source.read_bytes() + b"\n% changed")
    other = journal(source)
    (stale,) = other.scan()
    assert stale["changed"] and stale["id"] == item["id"]
    with pytest.raises(RecoveryError, match="changed"):
        old.claim(item["id"])
    with pytest.raises(RecoveryError):
        other.claim(item["id"])
    assert len(list(profile.glob("*.dpapi"))) == 1


@pytest.mark.parametrize(
    "damage", ["truncated", "wrong_binding", "wrong_digest", "unknown_kind", "bad_image"]
)
def test_invalid_journal_is_preserved(source, profile, damage):
    owner = journal(source)
    owner.write(ROTATE)
    owner.close()
    (path,) = profile.glob("*.dpapi")
    token = owner.scan()[0]["id"]
    if damage == "truncated":
        data = path.read_bytes()[:12]
    else:
        payload = json.loads(recovery._dpapi(path.read_bytes(), decrypt=True))
        if damage == "wrong_binding":
            payload["id"] = "0" * 32
        elif damage == "wrong_digest":
            payload["past"][0]["angle"] = 180
        elif damage == "unknown_kind":
            payload["past"][0]["kind"] = "unknown"
        else:
            payload["past"] = [dict(kind="image", page=0, image="%not-base64")]
        if damage != "wrong_digest":
            payload["history_sha256"] = recovery._history_digest(payload["past"])
        data = recovery._dpapi(json.dumps(payload).encode())
    path.write_bytes(data)
    with pytest.raises(RecoveryError):
        owner.claim(token)
    assert path.read_bytes() == data
    assert owner.scan()[0]["id"] == token
    assert not list(profile.glob("*.lock"))


def test_invalid_identifiers_and_nonlocal_profile_rejected(source, profile, monkeypatch):
    owner = journal(source)
    for token in ("", "../invalid", "0" * 33, None):
        with pytest.raises(RecoveryError):
            owner.claim(token)
    monkeypatch.setenv("LOCALAPPDATA", "relative")
    with pytest.raises(RecoveryError):
        owner.write(ROTATE)
    assert not profile.exists()


def _edit(session, kind, **opts):
    return session.edit(kind, 1, Event(), lambda *_: None, **opts)


def test_engine_restore_replay_undo_save_and_independent_reopen(source, profile, tmp_path):
    before = source.read_bytes()
    image = tmp_path / "replacement.png"
    Image.new("RGB", (100, 80), "blue").save(image)
    with closing(Session(source)) as first:
        words = first.render(1, 1)[0]["words"]
        library = next(w[:4] for w in words if w[4] == "library")
        invoice = next(w[:4] for w in words if w[4] == "invoice")
        _edit(first, "replace", value="school", rects=[library])
        _edit(first, "highlight", rects=[invoice])
        _edit(first, "image", xref=first.doc[1].get_images()[0][0], path=str(image))
        image.unlink()
        _edit(first, "rotate", angle=90)
        assert not journal(source).scan()
    with closing(Session(source)) as resumed:
        (item,) = resumed.journal.scan()
        assert resumed.recover(item["id"], Event())["dirty"]
        assert resumed.doc[1].rotation == 90
        _edit(resumed, "undo")
        assert resumed.doc[1].rotation == 0
        _edit(resumed, "redo")
        with pytest.raises(FileExistsError):
            resumed.save(source, Event())
        assert len(list(profile.glob("*.dpapi"))) == 1
        path = tmp_path / "restored.pdf"
        assert not resumed.save(path, Event())["dirty"]
        assert not list(profile.iterdir())
    with pdfium.PdfDocument(path) as reopened:
        pixels = reopened[1].render().to_pil().convert("RGB")
        assert pixels.getpixel((470, 130)) == (0, 0, 255)
    inspected = PdfReader(path, strict=True).pages[1]
    assert inspected.rotation == 90
    assert "school" in inspected.extract_text() and "library" not in inspected.extract_text()
    assert inspected["/Annots"][0].get_object()["/Subtype"] == "/Highlight"
    assert source.read_bytes() == before


def test_engine_cancelled_and_stale_append_replay_preserved(source, profile, tmp_path):
    added = tmp_path / "added.pdf"
    added.write_bytes(source.read_bytes())
    with closing(Session(source)) as first:
        _edit(first, "append", path=str(added))
    (snapshot,) = profile.glob("*.dpapi")
    before = snapshot.read_bytes()
    with closing(Session(source)) as resumed:
        (item,) = resumed.journal.scan()
        cancel = Event()
        cancel.set()
        with pytest.raises(InterruptedError):
            resumed.recover(item["id"], cancel)
        assert resumed.journal.scan() == [item]
        added.write_bytes(b"changed")
        with pytest.raises(ValueError, match="changed"):
            resumed.recover(item["id"], Event())
        assert snapshot.read_bytes() == before
        assert not resumed.state()["dirty"] and len(resumed.doc) == 3
        assert resumed.journal.scan() == [item]


def test_engine_checkpoint_failure_does_not_commit_edit(source, profile, monkeypatch):
    with closing(Session(source)) as draft:
        initial = _edit(draft, "rotate", angle=90)
        (path,) = profile.glob("*.dpapi")
        before = path.read_bytes()

        def fail(*_):
            raise OSError("injected write failure")

        monkeypatch.setattr(recovery, "_atomic_write", fail)
        with pytest.raises(RecoveryError):
            _edit(draft, "rotate", angle=90)
        assert draft.state() == initial
        assert draft.doc[1].rotation == 90
        assert path.read_bytes() == before


def test_verified_output_survives_journal_cleanup_failure(source, profile, tmp_path):
    output = tmp_path / "safe copy.pdf"
    with closing(Session(source)) as draft:
        _edit(draft, "rotate", angle=90)
        (snapshot,) = profile.glob("*.dpapi")
        with snapshot.open("rb"):
            state = draft.save(output, Event())
        assert state["warning"] and not state["dirty"]
        assert PdfReader(output, strict=True).pages[1].rotation == 90
        assert snapshot.exists()
        draft.journal.clear()


@pytest.mark.parametrize("stage", ["stream", "flush", "published"])
def test_worker_exit_during_protected_write(source, profile, stage):
    if not recovery._protected_staging(source.parent):
        pytest.skip("Requires fixed NTFS")
    original = source.read_bytes()
    script = """
import os,sys
from core.history_media import Store,Image
from core.recovery import Journal
from core.storage import identity
path,stage=sys.argv[1:]
writer=Journal(path,identity(path))
prior=[dict(kind="rotate",page=1,angle=90)]
writer.write(prior)
asset=Store().put(b"synthetic"*160000)
if stage=="stream":
    chunks=Image.chunks
    def stop(self,cancel):
        yield next(chunks(self,cancel))
        os._exit(71)
    Image.chunks=stop
elif stage=="flush":
    fsync=os.fsync
    def stop(fd):
        fsync(fd)
        os._exit(72)
    os.fsync=stop
else:
    replace=os.replace
    def stop(*args):
        replace(*args)
        os._exit(73)
    os.replace=stop
writer.write(prior+[dict(kind="image",page=1,xref=1,image=asset)])
"""
    process = subprocess.run(
        [sys.executable, "-B", "-c", script, str(source), stage],
        cwd=Path(__file__).resolve().parents[1],
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=30,
    )
    assert process.returncode == {"stream": 71, "flush": 72, "published": 73}[stage]
    (journal_file,) = profile.iterdir()
    assert journal_file.suffix == ".dpapi" and journal_file.stat().st_nlink == 1
    with closing(journal(source)) as reader:
        (item,) = reader.scan()
        history = reader.claim(item["id"])
        if stage == "published":
            assert history == [
                *ROTATE,
                dict(kind="image", page=1, xref=1, image=b"synthetic" * 160000),
            ]
        else:
            assert history == ROTATE
        reader.clear()
    assert source.read_bytes() == original and not list(profile.iterdir())


def test_link_failure_preserves_last_version(source, profile, monkeypatch):
    if not recovery._protected_staging(source.parent):
        pytest.skip("Requires fixed NTFS")
    with closing(journal(source)) as writer:
        writer.write(ROTATE)
        (path,) = profile.glob("*.dpapi")
        previous = path.read_bytes()

        def conflict(old, new):
            Path(new).write_bytes(b"unrelated")
            raise FileExistsError()

        monkeypatch.setattr(recovery.os, "link", conflict)
        with pytest.raises(RecoveryError):
            writer.write(EXTRA)
        (other,) = profile.glob("*.tmp")
        assert other.read_bytes() == b"unrelated" and path.read_bytes() == previous


def test_fallback_replaces_closed_file(source, profile, monkeypatch):
    monkeypatch.setattr(recovery, "_protected_staging", lambda *_: False)
    with closing(journal(source)) as owner:
        owner.write(ROTATE)
        owner.write(EXTRA)
    with closing(journal(source)) as reader:
        (item,) = reader.scan()
        assert reader.claim(item["id"]) == EXTRA
        reader.clear()
    assert not list(profile.iterdir())


def test_manifest_legacy_envelope_and_digest():
    import hashlib

    records = [
        {"word": 'a"b\\c', "page": i, "values": [True, None, -0.0, {"z": "水", "a": "é"}]}
        for i in range(601)
    ]
    metadata = {"format": 3, "source": "a}b", "images": [[100, "a", "b"]]}
    expected = hashlib.sha256()
    for record in records:
        expected.update(
            json.dumps(record, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
            + b"\n"
        )
    raw = recovery._manifest(metadata, records, Event())
    assert json.loads(raw) == dict(metadata, past=records, history_sha256=expected.hexdigest())
    assert json.loads(recovery._manifest({}, [], None))["past"] == []
    with pytest.raises(ValueError):
        recovery._manifest(metadata, [{"n": float("nan")}], None)


def test_manifest_cancellation_between_records():
    signal = Event()

    def records():
        for i in range(5000):
            assert i <= 256
            if i == 32:
                signal.set()
            yield {"page": i}

    with pytest.raises(InterruptedError):
        recovery._manifest({"format": 1}, records(), signal)


@pytest.mark.parametrize("length", [123, 3 * 1024 * 1024])
def test_cancel_before_manifest_decryption(monkeypatch, length):
    from io import BytesIO

    signal = Event()

    class SlowRead(BytesIO):
        def read(self, n):
            assert n <= 1024 * 1024
            signal.set()
            return super().read(n)

    stream = SlowRead(bytes(length))
    monkeypatch.setattr(recovery, "_dpapi", lambda *a, **kw: pytest.fail("Unexpected decryption"))
    with pytest.raises(InterruptedError):
        recovery._read_manifest(stream, length, signal)
    assert stream.tell() == min(length, 1024 * 1024)
    with pytest.raises(ValueError, match="Incomplete"):
        recovery._read_manifest(BytesIO(b"x"), 2, None)


def test_cancel_after_buffer_flush_skips_disk_sync(tmp_path, monkeypatch):
    target = tmp_path / "previous"
    target.write_bytes(b"good")
    signal = Event()
    original = recovery.tempfile.NamedTemporaryFile

    def hold(**kwargs):
        staged = original(**kwargs)
        flush = staged.flush

        def interrupt():
            flush()
            signal.set()

        staged.flush = interrupt
        return staged

    monkeypatch.setattr(recovery.tempfile, "NamedTemporaryFile", hold)
    monkeypatch.setattr(recovery.os, "fsync", lambda fd: pytest.fail("Unexpected disk sync"))
    with pytest.raises(InterruptedError):
        recovery._atomic_write(target, b"next", signal)
    assert target.read_bytes() == b"good" and not list(tmp_path.glob(".checkpoint-*"))
