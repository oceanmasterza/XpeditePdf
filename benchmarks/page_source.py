"""Paired Windows source cursor measurements on generated local manuals.

Run python -B -m benchmarks.page_source. One warm-up plus alternating pairs,
each observation in a fresh process without desktop or interprocess pixel copy.
With --review-first both modes start with the window. The path mode switches
back to the original file before opening bookmarks, as in 9407d1f.
With --rotated both modes use the window. Standard falls back to the
binding's rotation setter. Matrix uses the new upright device when safe.
With --edit measure the return to the path reader and first edit after search.
With --compare-edit use the buffered reader for both trials and vary only when
the original page tree is checked. restore_ms includes any buffered validation.
checkpoint_ms is the protected journal write within rotate_ms.
"""

import argparse
import itertools
import json
import os
import subprocess
import sys
import tempfile
from contextlib import ExitStack, closing
from hashlib import sha256
from math import ceil
from pathlib import Path
from statistics import median
from threading import Event
from time import perf_counter_ns, process_time_ns

import psutil


def trial(path, count, mode, processor, review_first=False, edit=False):
    p = psutil.Process()
    p.cpu_affinity([processor])
    p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    from core import engine, worker

    cancel = Event()

    def send(action, **options):
        return worker._view_result(s, source, action, options, cancel, lambda *_: None)

    def find(query):
        gaps = []
        offset = 0
        start = perf_counter_ns()
        while True:
            t = perf_counter_ns()
            hit, _ = send("find", index=0, query=query, direction=1, offset=offset, slice_ms=20)
            gaps.append((perf_counter_ns() - t) / 1e6)
            if "resume" not in hit:
                return hit, (perf_counter_ns() - start) / 1e6, gaps
            assert offset < hit["resume"] <= count
            offset = hit["resume"]

    handles = p.num_handles()
    p.memory_info()
    start = perf_counter_ns()
    with ExitStack() as stack:
        s = stack.enter_context(closing(engine.Session(path)))
        assert len(s.doc) == count
        source = None
        if review_first or mode != "path":
            from core.page_source import open_source

            source = open_source(s)
            assert source is not None
            stack.callback(source.close, restore=False)
            source.activate()
        header, pix = send("render", index=0, zoom=4 / 3, preview=True)
        page_ms = (perf_counter_ns() - start) / 1e6
        raster = sha256(pix.samples_mv).hexdigest()
        del pix
        if mode in ("matrix", "standard"):
            from core.search import PageIndex

            class Standard(PageIndex):
                def _unturned(self, source, page, angle):
                    return None

            variant = Standard if mode == "standard" else PageIndex
            s._index = variant(count, file_bytes=s.stamp[2])
        after_page = p.memory_info()
        review = {}
        if review_first:
            before = p.io_counters()
            start = perf_counter_ns()
            if mode == "path":
                source.close()
                source = None
            tree, _ = send("outline")
            outlined = perf_counter_ns()
            comments, _ = send("marks", index=count - 1)
            geometry, _ = send("note_info", index=count - 1, revision=0)
            end = perf_counter_ns()
            reads = p.io_counters().read_count - before.read_count
            assert tree["items"] == [[level - 1, name, i - 1] for level, name, i in toc(count)]
            assert not tree["warnings"] and comments["marks"][0]["comment"] == "Review this page"
            assert geometry["index"] == count - 1 and geometry["edge"] == 16
            review.update(
                outline_ms=(outlined - start) / 1e6,
                comments_ms=(end - outlined) / 1e6,
                review_reads=reads,
                review=[tree, comments, geometry],
            )
        io = p.io_counters()
        cpu = process_time_ns()
        first, first_ms, gaps = find(f"ID{count:06d}")
        cpu_ms = (process_time_ns() - cpu) / 1e6
        after = p.io_counters()
        mem = p.memory_info()
        again, repeat_ms, _ = find(f"id{count - 137:06d}")
        absent, absent_ms, _ = find("NO SUCH ENTRY")
        assert (
            first["index"] == count - 1 and again["index"] == count - 138 and absent == {"hits": []}
        )
        cache = s._index
        key = sha256()
        for part in (cache.spans, cache.data, cache.blocks, cache.membership):
            if part is not None:
                key.update(part)
        if edit:
            write = s.journal.write

            def checkpoint(*args, **kwargs):
                begin = perf_counter_ns()
                write(*args, **kwargs)
                review["checkpoint_ms"] = (perf_counter_ns() - begin) / 1e6

            s.journal.write = checkpoint
            stack.callback(delattr, s.journal, "write")
            start = perf_counter_ns()
            if source is not None:
                source.close(edit_cancel=None if mode == "reopen" else cancel)
                source = None
                assert s.pages_checked == (mode == "window")
            ready = perf_counter_ns()
            changed = s.edit("rotate", count - 1, cancel, lambda *_: None, angle=90)
            edited = perf_counter_ns()
            assert "checkpoint_ms" in review
            assert changed["dirty"] and s.doc[-1].rotation == 90
            restored = s.edit("undo", count - 1, cancel, lambda *_: None)
            assert not restored["dirty"] and s.doc[-1].rotation == 0
            header2, pix = send("render", index=0, zoom=4 / 3, preview=True)
            assert header2["rotation"] == header["rotation"]
            assert sha256(pix.samples_mv).hexdigest() == raster
            del pix
            s.journal.clear()
            review.update(
                restore_ms=(ready - start) / 1e6,
                rotate_ms=(edited - ready) / 1e6,
                first_edit_ms=(edited - start) / 1e6,
                edit_peak_rss=p.memory_info().peak_wset / 2**20,
            )
        s.unchanged()
    return dict(
        mode=mode,
        **review,
        count=count,
        pixels=raster,
        header=header,
        first=first,
        repeat=again,
        absent=absent,
        index=key.hexdigest(),
        page_ms=page_ms,
        first_ms=first_ms,
        repeat_ms=repeat_ms,
        absent_ms=absent_ms,
        cpu_ms=cpu_ms,
        max_slice_ms=max(gaps),
        p95_slice_ms=sorted(gaps)[ceil(len(gaps) * 0.95) - 1],
        slices=len(gaps),
        reads=after.read_count - io.read_count,
        read_bytes=after.read_bytes - io.read_bytes,
        writes=after.write_count - io.write_count,
        page_private=after_page.private / 2**20,
        private=mem.private / 2**20,
        rss=mem.rss / 2**20,
        peak_rss=mem.peak_wset / 2**20,
        handles=p.num_handles() - handles,
    )


def toc(count):
    return [[1, f"Chapter {i + 1}", 1 + i * (count - 1) // 127] for i in range(128)]


def measure(
    folder,
    count,
    processor,
    pairs,
    review_first=False,
    rotated=False,
    edit=False,
    compare_edit=False,
):
    from benchmarks.large import make_pdf

    path = folder / f"manual-{count}.pdf"
    make_pdf(path, count, rotated=rotated)
    if review_first:
        import pymupdf as pdf

        with pdf.open(path) as doc:
            doc.set_toc(toc(count))
            doc[-1].add_text_annot((115, 88), "Review this page")
            doc.saveIncr()
    source_digest = sha256(path.read_bytes()).hexdigest()
    modes = ("standard", "matrix") if rotated else ("path", "window")
    if compare_edit:
        modes = ("reopen", "window")
    records = []
    env = dict(os.environ, TEMP=str(folder), TMP=str(folder), LOCALAPPDATA=str(folder))
    for i, order in enumerate(itertools.islice(itertools.cycle((modes, modes[::-1])), pairs + 1)):
        for mode in order:
            args = [
                sys.executable,
                "-B",
                "-W",
                "error",
                "-m",
                "benchmarks.page_source",
                "--pages",
                str(count),
                "--processor",
                str(processor),
                "--trial",
                mode,
            ]
            if review_first:
                args.append("--review-first")
            if edit or compare_edit:
                args.append("--edit")
            output = subprocess.check_output(
                args, env=env, text=True, timeout=150, creationflags=subprocess.CREATE_NO_WINDOW
            )
            data = json.loads(output)
            assert not data["writes"]
            if records:
                assert data.get("review") == records[0].get("review")
                for field in ("pixels", "header", "index", "first", "repeat", "absent"):
                    assert data[field] == records[0][field], (i, mode, field)
            data.update(round=i, source=source_digest, processor=processor)
            records.append(data)
            with (folder / f"{count}-{i}-{mode}.json").open("x") as stream:
                json.dump(data, stream, indent=2)
            print(
                count,
                i,
                mode,
                round(data["first_ms"], 2),
                data["reads"],
                data["handles"],
                flush=True,
            )
    assert sha256(path.read_bytes()).hexdigest() == source_digest
    stats = {}
    for mode in modes:
        rows = [row for row in records if row["round"] and row["mode"] == mode]
        stats[mode] = {}
        for field, val in rows[0].items():
            if type(val) not in (float, int) or field in ("round", "count", "processor"):
                continue
            values = sorted(row[field] for row in rows)
            stats[mode][field] = [
                round(median(values), 3),
                round(values[ceil(0.95 * pairs) - 1], 3),
            ]
    with (folder / f"{count}-stats.json").open("x") as stream:
        json.dump(stats, stream, indent=2)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--pages", nargs="+", type=int, default=[10000, 100000])
    cli.add_argument("--processor", type=int, default=psutil.Process().cpu_affinity()[0])
    cli.add_argument("--pairs", type=int, default=6)
    cases = cli.add_mutually_exclusive_group()
    cases.add_argument("--review-first", action="store_true")
    cases.add_argument("--rotated", action="store_true")
    cases.add_argument("--edit", action="store_true")
    cases.add_argument("--compare-edit", action="store_true")
    cli.add_argument(
        "--trial",
        choices=["path", "window", "standard", "matrix", "reopen"],
        help=argparse.SUPPRESS,
    )
    args = cli.parse_args()
    if not __debug__ or os.name != "nt" or not 1 <= args.pairs <= 100:
        cli.error("Use a Windows debug-enabled interpreter and 1–100 pairs")
    if args.trial:
        folder = Path(os.environ["LOCALAPPDATA"]).resolve(strict=True)
        assert folder.parent == Path("build").resolve() and folder.name.startswith("cursor-run-")
        (count,) = args.pages
        print(
            json.dumps(
                trial(
                    folder / f"manual-{count}.pdf",
                    count,
                    args.trial,
                    args.processor,
                    args.review_first,
                    args.edit,
                )
            )
        )
        return
    Path("build").mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir="build", prefix="cursor-run-")).resolve()
    print(folder, flush=True)
    for count in args.pages:
        measure(
            folder,
            count,
            args.processor,
            args.pairs,
            args.review_first,
            args.rotated,
            args.edit,
            args.compare_edit,
        )


if __name__ == "__main__":
    main()
