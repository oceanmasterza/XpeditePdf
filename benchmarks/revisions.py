"""Compare single-replay navigation with repeated undo and redo in one session."""

from contextlib import closing
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter

import pymupdf as pdf
from pypdf import PdfReader

from core.engine import Session
from core.revisions import describe


def main():
    if not __debug__:
        raise SystemExit("Enable assertions.")
    with TemporaryDirectory(prefix="astra-history-") as folder:
        src = Path(folder) / "Base.pdf"
        with pdf.open() as doc:
            for i in range(6):
                page = doc.new_page()
                page.insert_text((100, 150), f"Sheet {i + 1}")
            doc.save(src)
        before = src.read_bytes()
        cancelled = Event()
        with closing(Session(src)) as live:

            def edit(kind, **options):
                return live.edit(kind, 0, cancelled, None, **options)

            def jump(step):
                return edit("restore_step", step=step, revision=live.revision)

            def state():
                return [(page.get_text().strip(), page.rotation) for page in live.doc]

            original = state()
            for _ in range(21):
                edit("rotate", angle=90)
                edit("duplicate")
                edit("reverse", first=0, last=6)
                edit("delete")
                edit("reverse", first=0, last=5)
            latest = state()
            assert latest != original
            data = describe(live, cancelled, revision=live.revision)
            count = data["latest"]
            assert count == 105 and data["current"] == count
            samples = {True: [], False: []}
            for single in (True, False, False, True, True, False):
                start = perf_counter()
                if single:
                    jump(0)
                else:
                    for _ in range(count):
                        edit("undo")
                back = perf_counter() - start
                assert original == state() and not live.state()["dirty"]
                start = perf_counter()
                if single:
                    jump(count)
                else:
                    for _ in range(count):
                        edit("redo")
                elapsed = back + perf_counter() - start
                assert latest == state() and live.state()["dirty"]
                samples[single].append(elapsed)
            out = src.with_name("Final.pdf")
            live.save(out, cancelled)
        with PdfReader(out, strict=True) as final:
            assert latest == [(page.extract_text().strip(), page.rotation) for page in final.pages]
        assert before == src.read_bytes()
        for single, times in samples.items():
            print(f"{count} edits, jump={single}, seconds {times}, median {median(times):.4f}")


if __name__ == "__main__":
    main()
