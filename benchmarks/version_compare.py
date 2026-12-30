"""Compare a local version with its independent saved PDF on generated sheets."""

import os
from contextlib import closing
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter
from unittest.mock import patch

import psutil
import pymupdf as pdf
import pypdfium2 as pdfium

from core import compare
from core.engine import Session
from core.versions import manage


def main():
    if not __debug__:
        raise SystemExit("Enable assertions.")
    cancel = Event()
    with (
        TemporaryDirectory(prefix="astra-version-") as folder,
        patch.dict(os.environ, LOCALAPPDATA=folder),
    ):
        source = Path(folder) / "Survey.pdf"
        saved = Path(folder) / "Previous.pdf"
        count = 32
        with pdf.open() as doc:
            for index in range(count):
                page = doc.new_page(width=300, height=400)
                page.insert_text((50, 100), f"Survey {index + 1}", fontsize=25)
                page.draw_rect((40, 150, 240, 170 + index * 5), fill=(index / 32, 0.5, 0.4))
            doc.save(source)
        original = source.read_bytes()
        with closing(Session(source)) as doc:
            for index in range(count):
                doc.edit("rotate", index, cancel, None, angle=90)
            manage(doc, cancel, revision=doc.revision, command="keep", label="Survey review")
            (entry,) = manage(doc, cancel, revision=doc.revision)["rows"]
            ref = dict(version=entry["id"], label=entry["label"])
            doc.save(saved, cancel)
        with pdfium.PdfDocument(saved) as disk:
            assert len(disk) == count
            for i in range(count):
                with closing(disk[i]) as page:
                    assert page.get_rotation() == 90
        with closing(Session(source)) as doc:
            for index in range(0, count, 2):
                doc.edit("rotate", index, cancel, None, angle=90)
            state = doc.state()
            files = {p: p.read_bytes() for p in Path(folder).rglob("*.dpapi")}
            assert len(files) == 2
            for kind, path in (("PDF", saved), ("Version", ref)):
                opts = dict(path=path, revision=doc.revision)
                start = perf_counter()
                report = compare.scan(doc, cancel, None, **opts)
                elapsed = perf_counter() - start
                assert report["codes"] == "=G" * (count // 2), report["codes"]
                timings = []
                for i in (1, 2, 15, 16, 31):
                    start = perf_counter()
                    meta, pix = compare.preview(
                        doc, cancel, stamp=report["stamp"], index=i, code=report["codes"][i], **opts
                    )
                    timings.append(perf_counter() - start)
                    assert pix and meta["code"] == report["codes"][i]
                assert doc.state() == state and files == {
                    p: p.read_bytes() for p in Path(folder).rglob("*.dpapi")
                }
                print(
                    f"{kind} 32 pages, scan {elapsed:.3f}s, median preview {median(timings):.3f}s, peak working set {psutil.Process().memory_info().peak_wset / 1024**2:.2f} MiB"
                )
        assert source.read_bytes() == original


if __name__ == "__main__":
    main()
