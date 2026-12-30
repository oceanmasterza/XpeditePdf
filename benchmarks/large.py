"""Generate synthetic PDFs and measure core.engine.Session on Windows.

Run from the repository root with python -m benchmarks.large [--sparse].
The optional 10 GiB fixture is transient. Never copy it or read it in full.
"""

import argparse
import ctypes
import hashlib
import json
import math
import os
import platform
import random
import stat
import struct
import subprocess
import sys
import tempfile
from collections import defaultdict
from contextlib import closing
from ctypes import wintypes
from pathlib import Path
from statistics import median
from threading import Event
from time import perf_counter_ns

import psutil

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024**2
BLOCK = 100
ZOOM = 4 / 3
SAMPLES = 20
SEARCH_RUNS = 3


def allocated(path):
    """Actual storage, distinct from logical size on sparse NTFS files."""
    if os.name != "nt":
        return path.stat().st_blocks * 512
    size = ctypes.WinDLL("kernel32", use_last_error=True).GetCompressedFileSizeW
    size.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD))
    size.restype = wintypes.DWORD
    high = wintypes.DWORD()
    low = size(str(path), ctypes.byref(high))
    if low == 0xFFFFFFFF and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())
    return high.value << 32 | low


def enable_sparse(stream):
    """Only allow positive sparse confirmation on a local fixed NTFS volume."""
    import msvcrt

    path = Path(stream.name)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    volume = ctypes.create_unicode_buffer(32)
    flags = wintypes.DWORD()
    if kernel.GetDriveTypeW(path.anchor) != 3:
        raise OSError("The sparse fixture requires a fixed local drive.")
    if not kernel.GetVolumeInformationW(
        path.anchor, None, 0, None, None, ctypes.byref(flags), volume, len(volume)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    if volume.value != "NTFS" or not flags.value & 0x40:
        raise OSError("NTFS sparse support could not be confirmed.")
    handle = wintypes.HANDLE(msvcrt.get_osfhandle(stream.fileno()))
    returned = wintypes.DWORD()
    # FSCTL_SET_SPARSE. Only seek over holes. Never issue a large zero write.
    if not kernel.DeviceIoControl(handle, 0x900C4, None, 0, None, 0, ctypes.byref(returned), None):
        raise ctypes.WinError(ctypes.get_last_error())
    if not path.stat().st_file_attributes & stat.FILE_ATTRIBUTE_SPARSE_FILE:
        raise OSError("The filesystem did not set the sparse attribute.")
    stream.seek(8 * MIB)
    stream.write(b"\0")
    stream.flush()
    if allocated(path) > MIB:
        raise OSError("The filesystem did not preserve a small test hole.")
    stream.seek(0)
    stream.truncate()


def make_pdf(path, count, sparse=False, *, blank=False, rotated=False):
    """Stream a bounded page tree with unique labels, or unpainted pages for review."""
    maximum = 1_000_001 if blank and not sparse else 100_000
    if not 1 <= count <= maximum:
        raise ValueError(f"This generator supports 1 to {maximum:,} pages.")
    if sparse and os.name != "nt":
        raise OSError("The optional sparse fixture is Windows-only.")
    with path.open("xb") as stream:
        if sparse:
            enable_sparse(stream)
        offsets = [0]

        def write(value):
            stream.write(value.encode("ascii"))

        def begin():
            offsets.append(stream.tell())
            write(f"{len(offsets) - 1} 0 obj\n")

        def obj(value):
            begin()
            write(value + "\nendobj\n")

        def refs(first, total, step=1):
            return " ".join(f"{first + i * step} 0 R" for i in range(total))

        stream.write(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
        blocks = math.ceil(count / BLOCK)
        first_group = 24 if sparse else 4
        first_page = first_group + blocks
        names = ""
        if sparse:
            pairs = " ".join(f"(payload{i}.bin) {4 + 2 * i} 0 R" for i in range(10))
            names = f"/Names << /EmbeddedFiles << /Names [{pairs}] >> >>"
        obj(f"<< /Type /Catalog /Pages 2 0 R {names} >>")
        obj(
            f"<< /Type /Pages /Count {count} /Kids [{refs(first_group, blocks)}] "
            "/MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> >>"
        )
        obj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
        if sparse:
            # Ten 1 GiB attachments keep each individual stream length below 2 GiB.
            for i in range(10):
                obj(f"<< /Type /Filespec /F (payload{i}.bin) /EF << /F {5 + 2 * i} 0 R >> >>")
                begin()
                write("<< /Type /EmbeddedFile /Length 1073741824 >>\nstream\n")
                stream.seek(1024 * MIB, os.SEEK_CUR)
                write("\nendstream\nendobj\n")
                stream.flush()
                if allocated(path) > 4 * MIB:
                    raise OSError("Unexpected allocation in sparse fixture.")
        for group in range(blocks):
            start = group * BLOCK
            size = min(count - start, BLOCK)
            obj(
                f"<< /Type /Pages /Parent 2 0 R /Count {size} "
                f"/Kids [{refs(first_page + 2 * start, size, 2)}] >>"
            )
        for i in range(count):
            rotation = f"/Rotate {90 * (i % 3 + 1)} " if rotated else ""
            obj(
                f"<< /Type /Page /Parent {first_group + i // BLOCK} 0 R {rotation}"
                f"/Contents {first_page + 2 * i + 1} 0 R >>"
            )
            text = f"BT /F1 18 Tf 72 720 Td (Field report ID{i + 1:06d}) Tj ET"
            if blank:
                text = "q Q"
            obj(f"<< /Length {len(text)} >>\nstream\n{text}\nendstream")
        # An xref stream permits offsets beyond the classic ten-digit limit.
        begin()
        write(
            f"<< /Type /XRef /Root 1 0 R /Size {len(offsets)} /W [1 8 2] "
            f"/Length {len(offsets) * 11} >>\nstream\n"
        )
        stream.write(struct.pack(">BQH", 0, 0, 65535))
        for offset in offsets[1:]:
            stream.write(struct.pack(">BQH", 1, offset, 0))
        write(f"\nendstream\nendobj\nstartxref\n{offsets[-1]}\n%%EOF\n")
    return offsets[first_page]


def measure(path, count, *, check_raster=None):
    """Use one fresh Python process per fixture, with imports outside the timer."""
    import pymupdf

    from core.engine import Session

    proc = psutil.Process()
    baseline = proc.memory_info().rss
    samples = defaultdict(list)
    rng = random.Random(20261228)

    def draw(session, page, inspect=False):
        data, pixels = session.render(page, ZOOM)
        assert len(pixels) == data["width"] * data["height"] * 3
        assert data["words"][-1][4] == f"ID{page + 1:06d}"
        if check_raster:
            check_raster(page, data, pixels)
        if inspect:
            assert pixels.count(255) < len(pixels)

    for sample in range(SAMPLES + 1):
        t0 = perf_counter_ns()
        with closing(Session(path)) as session:
            opened = perf_counter_ns()
            assert len(session.doc) == count and not session.doc.is_repaired
            draw(session, 0, not sample)
            first = perf_counter_ns()
            draw(session, count - 1, not sample)
            last = perf_counter_ns()
            draw(session, rng.randrange(count), not sample)
            jumped = perf_counter_ns()
            if sample:
                samples["open"].append(opened - t0)
                samples["open_first"].append(first - t0)
                samples["last"].append(last - first)
                samples["random"].append(jumped - last)
    peak_render = getattr(proc.memory_info(), "peak_wset", None)
    for _ in range(SEARCH_RUNS):
        with closing(Session(path)) as session:
            draw(session, 0)
            t0 = perf_counter_ns()
            result = session.find(0, f"ID{count:06d}", 1, Event(), lambda *_: None)
            samples["find"].append(perf_counter_ns() - t0)
            assert result["index"] == count - 1 and len(result["hits"]) == 1
    peak = getattr(proc.memory_info(), "peak_wset", None)
    summary = {}
    for key, timings in samples.items():
        p95 = sorted(timings)[math.ceil(0.95 * len(timings)) - 1]
        summary[key] = [round(n / 1e6, 3) for n in (median(timings), p95)]
    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "pymupdf": pymupdf.version[0],
        "baseline_bytes": baseline,
        "peak_render_bytes": peak_render,
        "peak_including_search_bytes": peak,
        "median_p95_ms": summary,
        "raw_ns": samples,
    }


def run_case(folder, count, sparse):
    name = "sparse-10GiB" if sparse else f"pages-{count}"
    path = folder / (name + ".pdf")
    first_offset = make_pdf(path, count, sparse)
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "benchmarks.large",
                "--measure",
                str(path),
                str(count),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
            cwd=ROOT,
        )
        if result.returncode:
            raise RuntimeError(f"Benchmark failed on {name}: {result.stderr[-1200:]}")
        report = json.loads(result.stdout)
        report.update(
            pages=count,
            bytes=path.stat().st_size,
            allocated=allocated(path),
            first_page_offset=first_offset,
            stderr=result.stderr[:2000],
            code_sha256={
                f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest()
                for f in ("benchmarks/large.py", "core/engine.py", "core/storage.py")
            },
        )
        (folder / (name + ".json")).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(name, {k: v for k, v in report.items() if k != "raw_ns"}, flush=True)
    finally:
        if sparse:
            path.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sparse", action="store_true", help="Also test temporary sparse 10 GiB file"
    )
    parser.add_argument("--pages", nargs="+", type=int, default=[10_000, 100_000])
    parser.add_argument("--measure", nargs=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.measure:
        print(json.dumps(measure(Path(args.measure[0]), int(args.measure[1]))))
        return
    base = ROOT / "build" / "fixtures"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base, prefix="large-"))
    print(folder, flush=True)
    for count in args.pages:
        run_case(folder, count, False)
    if args.sparse:
        # TemporaryDirectory also cleans up a partially generated fixture.
        with tempfile.TemporaryDirectory(dir=folder) as temporary:
            case = Path(temporary)
            run_case(case, 100, True)
            report = case / "sparse-10GiB.json"
            report.rename(folder / report.name)


if __name__ == "__main__":
    main()
