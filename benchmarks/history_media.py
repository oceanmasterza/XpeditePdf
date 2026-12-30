"""Measure recovery storage and memory independently from native PDF decoding."""

import argparse
import os
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import psutil

from core.ocr.word_store import pack, unpack
from core.recovery import Journal
from core.storage import identity


def page_words(index):
    return [
        dict(
            text=f"Item-{index}-{n}",
            line=[1, 1, n // 8],
            confidence=92,
            rect=[25 + (n % 8) * 64, 30 + (n // 8) * 12, 82 + (n % 8) * 64, 40 + (n // 8) * 12],
        )
        for n in range(400)
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--disk", action="store_true")
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument(
        "--ocr", action="store_true", help="Measure pages of 400 words instead of MiB of images."
    )
    args = parser.parse_args()
    if not __debug__ or args.count < 1:
        raise SystemExit("Use positive counts and assertions.")
    with (
        TemporaryDirectory(prefix="astra-history-") as root,
        patch.dict(os.environ, LOCALAPPDATA=root),
    ):
        source = Path(root) / "Input.pdf"
        source.write_bytes(b"storage measurement")
        journal = Journal(source, identity(source))
        if args.disk:
            from core.history_media import Store

            store = Store()
        process = psutil.Process()
        base = process.memory_info().private
        start = perf_counter()
        label = f"OCR {args.count} pages" if args.ocr else f"Images {args.count} MiB"
        past = []
        if args.ocr:
            past.append(
                dict(kind="ocr_range", page=0, last=args.count - 1, language="eng", layers=[])
            )
        for i in range(args.count):
            if args.ocr:
                words = page_words(i)
                past[0]["layers"].append(
                    dict(page=i, words=pack(words, store, None) if args.disk else words)
                )
                del words
                continue
            raw = Random(i).randbytes(1024**2)
            asset = store.put(raw) if args.disk else raw
            past.append(dict(kind="image", page=0, xref=i + 1, image=asset))
            del raw, asset
        loaded = process.memory_info().private
        prepared = perf_counter()
        journal.write(past)
        written = perf_counter()
        (path,) = Path(root).rglob("*.dpapi")
        print(
            f"{label}, retained {(loaded - base) / 1024**2:.2f} MiB, peak working set {process.memory_info().peak_wset / 1024**2:.2f} MiB, checkpoint {path.stat().st_size} bytes, prepare {prepared - start:.3f} s, write {written - prepared:.3f} s.",
            flush=True,
        )
        journal.close()
        past.clear()
        if args.disk:
            store.close()
            store = Store()
        start = perf_counter()
        (entry,) = journal.scan()
        restored = journal.claim(entry["id"], **({"store": store} if args.disk else {}))
        elapsed = perf_counter() - start
        if args.ocr:
            assert len(restored) == 1 and len(restored[0]["layers"]) == args.count
            for i, layer in enumerate(restored[0]["layers"]):
                assert layer["page"] == i and unpack(layer["words"]) == page_words(i)
            restored.clear()
        else:
            assert len(restored) == args.count
        for i, op in enumerate(restored):
            raw = op["image"].read() if args.disk else op["image"]
            assert raw == Random(i).randbytes(1024**2)
        journal.clear()
        if args.disk:
            store.close()
        print(
            f"Verified all records. Claim {elapsed:.3f} s. Peak working set {process.memory_info().peak_wset / 1024**2:.2f} MiB."
        )


if __name__ == "__main__":
    main()
