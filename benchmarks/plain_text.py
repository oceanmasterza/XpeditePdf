"""Measure text creation, independent page order and exact UTF-8 export."""

import os
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter

from benchmarks.batch_documents import read_pdf
from core.creation import create
from core.engine import Session
from core.export import execute


def main():
    if not __debug__ or os.name != "nt":
        raise SystemExit("Use Windows with assertions enabled.")
    with TemporaryDirectory(prefix="astra-text-") as folder:
        source = Path(folder) / "Records.txt"
        target = source.with_suffix(".pdf")
        copy = source.with_name("Export.txt")
        rows = [
            f"{i:06}   Caf\u00e9  \u03a9  \u042f   Survey benchmark   {i % 23:02}:00   {i % 17}.72 m  "
            for i in range(4600)
        ]
        raw = ("\n".join(rows) + "\n").encode("utf8")
        source.write_bytes(raw)
        start = perf_counter()
        result = create(target, Event(), lambda *_: None, plain_text=source)
        created = perf_counter() - start
        pages = read_pdf(target)
        assert result["count"] == len(pages)
        assert " ".join(pages).split() == " ".join(rows).split()
        before = target.read_bytes()
        start = perf_counter()
        with closing(Session(target)) as session:
            execute(
                "export",
                session,
                Event(),
                lambda *_: None,
                fmt="txt",
                path=copy,
                first=0,
                last=len(pages),
            )
        exported = perf_counter() - start
        assert source.read_bytes() == raw == copy.read_bytes()
        assert target.read_bytes() == before
        print(
            f"Verified {len(rows)} records, {len(pages)} pages, {len(raw)} UTF-8 bytes and {len(before)} PDF bytes. Creation {created:.3f} s, export {exported:.3f} s."
        )


if __name__ == "__main__":
    main()
