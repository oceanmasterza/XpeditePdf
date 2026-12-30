"""User-protected image storage across undo, restart, corruption and failed writes."""

from contextlib import closing
from random import Random
from threading import Event

import pypdfium2 as pdfium
import pytest
from PIL import Image

from core import recovery
from core.engine import Session
from core.history_media import MAGIC, Store
from core.history_media import Image as StoredImage
from core.storage import identity
from tests.test_replacement_input import OLD, _replace
from tests.test_replacement_input import original as original


def make_photo(path):
    photo = Image.frombytes("RGB", (384, 512), Random(1234).randbytes(384 * 512 * 3))
    photo.paste((212, 46, 58), (0, 0, 200, 220))
    photo.save(path)
    return path.read_bytes()


@pytest.mark.parametrize("single", [False, True])
def test_real_replacement_survives_replay_save_and_recovery(original, tmp_path, single):
    source, ref = original
    initial = source.read_bytes()
    path = tmp_path / "photo.png"
    raw = make_photo(path)
    target = tmp_path / "final.pdf"
    with closing(Session(source)) as doc:
        _replace(doc, ref, path, single)
        asset = doc.past[0]["image"]
        assert isinstance(asset, StoredImage) and asset.read() == raw
        assert raw[10000:10100] not in b"".join(asset.chunks())
        path.unlink()
        doc.edit("undo", 0, Event(), None)
        assert doc.doc[0].get_pixmap().pixel(30, 40) == OLD
        assert not list(tmp_path.rglob("*.dpapi"))
        doc.edit("redo", 0, Event(), None)
        (checkpoint,) = tmp_path.rglob("*.dpapi")
        assert checkpoint.read_bytes().startswith(MAGIC)
        assert raw[10000:10100] not in checkpoint.read_bytes()
    assert not list(tmp_path.rglob(".history-*"))
    with closing(Session(source)) as recovered:
        (entry,) = recovered.journal.scan()
        recovered.recover(entry["id"], Event())
        assert isinstance(recovered.past[0]["image"], StoredImage)
        recovered.save(target, Event())
        assert not checkpoint.exists()
        recovered.edit("undo", 0, Event(), None)
        assert not recovered.edit("redo", 0, Event(), None)["dirty"]
    with (
        pdfium.PdfDocument(target) as result,
        closing(result[0]) as page,
        closing(page.render()) as bitmap,
    ):
        pixels = bitmap.to_pil().convert("RGB")
        assert pixels.getpixel((30, 40)) == (212, 46, 58)
        assert pixels.getpixel((190, 40)) == (OLD if single else (212, 46, 58))
    assert not list(tmp_path.rglob(".history-*"))
    assert source.read_bytes() == initial


def test_reuse_blocks_and_deduplicate(original, tmp_path):
    source, ref = original
    raw = make_photo(tmp_path / "example.png")
    with closing(Store()) as store:
        first = store.put(raw)
        assert first is store.put(raw)
        count = store.next_slot
        assert count > 1
        with closing(recovery.Journal(source, identity(source))) as journal:
            op = dict(kind="image", page=0, xref=ref, image=first)
            journal.write([op, op])
            (checkpoint,) = tmp_path.rglob("*.dpapi")
            assert checkpoint.stat().st_size < 2 * len(raw)
            journal.close()
            (item,) = journal.scan()
            restored = journal.claim(item["id"])
            assert restored[0]["image"] == restored[1]["image"] == raw
            journal.clear()
            del op
        del first
        assert store.next_slot == 0 and store.handle.seek(0, 2) == 0
        second = store.put(raw[::-1])
        assert second.read() == raw[::-1] and store.next_slot == count


@pytest.mark.parametrize("mode", ["truncate", "extra", "swap", "damage", "header"])
def test_bad_protected_file_is_preserved(original, tmp_path, mode):
    source, ref = original
    raw = make_photo(tmp_path / "example.png")
    with closing(Store()) as store, closing(recovery.Journal(source, identity(source))) as journal:
        journal.write(
            [dict(kind="image", page=0, xref=ref, image=store.put(x)) for x in (raw, raw[::-1])]
        )
        journal.close()
        (path,) = tmp_path.rglob("*.dpapi")
        data = path.read_bytes()
        end = len(MAGIC) + 4
        split = end + int.from_bytes(data[len(MAGIC) : end], "big")
        if mode == "truncate":
            data = data[:-1]
        elif mode == "extra":
            data += b"x"
        elif mode == "swap":
            middle = (split + len(data)) // 2
            data = data[:split] + data[middle:] + data[split:middle]
        elif mode == "header":
            data = MAGIC + b"\xff" * 4 + data[end:]
        else:
            data = data[:-1] + bytes([data[-1] ^ 1])
        path.write_bytes(data)
        (entry,) = journal.scan()
        with pytest.raises(recovery.RecoveryError):
            journal.claim(entry["id"], store=store)
        assert path.read_bytes() == data and journal.scan() == [entry]


def test_cancel_during_checkpoint_preserves_previous(original, tmp_path, monkeypatch):
    source, ref = original
    raw = make_photo(tmp_path / "example.png")
    with closing(Store()) as store, closing(recovery.Journal(source, identity(source))) as journal:
        record = dict(kind="image", page=0, xref=ref, image=store.put(raw))
        journal.write([record])
        (path,) = tmp_path.rglob("*.dpapi")
        protected = path.read_bytes()
        cancel = Event()
        stream = StoredImage.chunks

        def interrupted(self, event):
            for data in stream(self, event):
                yield data
                cancel.set()

        monkeypatch.setattr(StoredImage, "chunks", interrupted)
        with pytest.raises(InterruptedError):
            journal.write([record, record], cancel=cancel)
        assert path.read_bytes() == protected and not list(tmp_path.rglob(".checkpoint-*"))
        journal.clear()


def test_legacy_image_migrates_on_next_change(original, tmp_path):
    source, ref = original
    raw = make_photo(tmp_path / "old.png")
    with closing(recovery.Journal(source, identity(source))) as previous:
        previous.write([dict(kind="image", page=0, xref=ref, image=raw)])
    (path,) = tmp_path.rglob("*.dpapi")
    old = path.read_bytes()
    assert not old.startswith(MAGIC)
    with closing(Session(source)) as current:
        (item,) = current.journal.scan()
        current.recover(item["id"], Event())
        assert current.past[0]["image"].read() == raw
        assert path.read_bytes() == old
        current.edit("rotate", 0, Event(), None, angle=90)
        assert path.read_bytes().startswith(MAGIC)
    with closing(Session(source)) as recovered:
        (item,) = recovered.journal.scan()
        recovered.recover(item["id"], Event())
        assert recovered.doc[0].rotation == 90 and recovered.past[0]["image"].read() == raw


def test_broken_storage_cannot_replace_recovery(original, tmp_path):
    source, ref = original
    raw = make_photo(tmp_path / "example.png")
    with closing(Store()) as store, closing(recovery.Journal(source, identity(source))) as journal:
        record = dict(kind="image", page=0, xref=ref, image=store.put(raw))
        journal.write([record])
        (path,) = tmp_path.rglob("*.dpapi")
        before = path.read_bytes()
        store.handle.truncate(17)
        with pytest.raises(recovery.RecoveryError):
            journal.write([record, record])
        assert path.read_bytes() == before and not list(tmp_path.rglob(".checkpoint-*"))
        journal.close()
        (item,) = journal.scan()
        assert journal.claim(item["id"])[0]["image"] == raw


def test_cancel_while_reading_releases_claim(original, tmp_path, monkeypatch):
    source, ref = original
    raw = make_photo(tmp_path / "example.png")
    with closing(Store()) as store, closing(recovery.Journal(source, identity(source))) as journal:
        journal.write(
            [
                dict(kind="image", page=0, xref=ref, image=store.put(data))
                for data in (raw, raw[::-1])
            ]
        )
        journal.close()
        (item,) = journal.scan()
        cancelled = Event()
        put = store._store

        def stop(*args):
            result = put(*args)
            cancelled.set()
            return result

        monkeypatch.setattr(store, "_store", stop)
        with pytest.raises(InterruptedError):
            journal.claim(item["id"], store=store, cancel=cancelled)
        assert journal.scan() == [item]
        assert len(journal.claim(item["id"])) == 2


def test_process_exit_cleans_working_store_and_keeps_checkpoint(original, tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    source, ref = original
    path = tmp_path / "Replacement.png"
    make_photo(path)
    program = """
import os,sys
from core.engine import Session
from threading import Event
from core.history_media import Image
doc=Session(sys.argv[1])
doc.edit("image",0,Event(),None,xref=int(sys.argv[2]),path=sys.argv[3])
assert isinstance(doc.past[0]["image"],Image)
os._exit(37)
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", program, str(source), str(ref), str(path)],
        cwd=Path(__file__).resolve().parents[1],
        env=dict(os.environ, LOCALAPPDATA=str(tmp_path)),
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=30,
    )
    assert result.returncode == 37
    assert not list(tmp_path.rglob(".history-*"))
    path.unlink()
    with closing(Session(source)) as recovered:
        (entry,) = recovered.journal.scan()
        recovered.recover(entry["id"], Event())
        assert recovered.doc[0].get_pixmap().pixel(30, 40) == (212, 46, 58)
