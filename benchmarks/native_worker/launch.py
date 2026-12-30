"""Compare two freshly started headless subprocesses. No input paths accepted."""

import argparse
import hashlib
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import psutil

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / "build/native_worker"
sys.path.insert(0, str(ROOT))
from benchmarks.large import make_pdf  # noqa: E402
from core.windows_job import WorkerJob  # noqa: E402
from tests.frozen_smoke import MARKERS, fixture  # noqa: E402

SITE = ROOT / ".venv/Lib/site-packages"
WORKER = OUT / "bin/worker.exe"
DLL = WORKER.with_name("mupdfcpp64.dll")
CASES = {
    "colour": (3, (0, 1, 2)),
    "angles": (4, (0, 1, 2, 3)),
    "long": (100_000, (0, 99999, 50000, 99, 100)),
}
KINDS = ("native", "python")


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare(folder):
    import pymupdf as pdf

    require(pdf.VersionBind == "1.28.2", "Expected PyMuPDF 1.28.2")
    fixture(folder / "colour.pdf")
    with pdf.open() as doc:
        for i, angle in enumerate((0, 90, 180, 270)):
            page = doc.new_page(width=504, height=336)
            page.draw_rect(page.rect, color=None, fill=(1, 0.8, 0.4))
            page.draw_rect(pdf.Rect(40, 40, 180, 90), color=None, fill=(0.2, 0.6, 0.3))
            page.insert_text((62, 175), f"Rotated café {angle} / page {i + 1}", fontsize=23)
            page.insert_text((36, 319), "Outside crop")
            page.set_cropbox(pdf.Rect(27, 15, 465, 267))
            page.set_rotation(angle)
        (folder / "angles.pdf").write_bytes(doc.tobytes(no_new_id=True))
    with pdf.open() as doc:
        doc.new_page(width=6000, height=6000)
        (folder / "huge.pdf").write_bytes(doc.tobytes(no_new_id=True))
    with pdf.open() as doc:
        page = doc.new_page(width=612, height=792)
        page.insert_text((12, 12), ("A" * 180 + "\n") * 99, fontsize=3.8, lineheight=1.1)
        require(len(page.get_text().encode("utf-8")) > 16384, "Overflow fixture too short")
        doc.new_page(width=612, height=792).insert_text((20, 40), "Safe second page")
        (folder / "overflow.pdf").write_bytes(doc.tobytes(no_new_id=True))
    (folder / "bad.pdf").write_bytes(b"%PDF-1.7\n1 0 obj\n<<\n")
    make_pdf(folder / "long.pdf", 100_000)


@contextmanager
def child(folder, kind, name, expected_exit=0):
    command = (
        [str(WORKER), name]
        if kind == "native"
        else [sys._base_executable, "-I", "-S", "-B", str(HERE / "reference.py"), name, str(SITE)]
    )
    env = dict(os.environ)
    for key in ("TEMP", "TMP", "LOCALAPPDATA", "APPDATA"):
        env[key] = str(folder)
    env["PATH"] = str(Path(env["SYSTEMROOT"]) / "System32")
    env = {k: v for k, v in env.items() if not k.startswith(("PYMUPDF_", "MUPDF_"))}
    with (folder / "error.log").open("wb") as errors:
        start = time.perf_counter_ns()
        proc = subprocess.Popen(
            command,
            cwd=folder,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        job = None
        watchdog = threading.Timer(20, proc.kill)
        try:
            # CPython's Popen owns the original process handle. No reopening a PID.
            job = WorkerJob(
                SimpleNamespace(sentinel=int(proc._handle), is_alive=lambda: proc.poll() is None)
            )
            require(job.restriction is None, f"Cannot attach job: {job.restriction}")
            watchdog.start()
            yield proc, start
            proc.stdin.close()
            require(proc.wait(timeout=3) == expected_exit, f"{kind} exit {proc.returncode}")
            require(not proc.stdout.read(1), "Unconsumed reply")
        finally:
            watchdog.cancel()
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=3)
            if job is not None:
                job.close()
            proc.stdin.close()
            proc.stdout.close()


def send(proc, command):
    proc.stdin.write(command)
    proc.stdin.flush()
    line = proc.stdout.readline(65)
    require(line.endswith(b"\n") and len(line) <= 64, f"Bad header {line!r}")
    return line


def inspect_errors(folder, kind):
    with child(folder, kind, "colour") as (proc, _):
        for command in (b"-1\n", b"1234567\n", b"\n", b"0\x00\n", b"0 1\n"):
            require(send(proc, command) == b"E input\n", "Malformed index accepted")
        for command in (b"3\n", b"100000\n"):
            require(send(proc, command) == b"E page\n", "Out-of-range index accepted")
        read(proc, "colour", 2)
    for name, code in (("bad", b"E pdf\n"), ("huge", b"E render\n")):
        with child(folder, kind, name) as (proc, _):
            require(send(proc, b"0\n") == code, f"{kind} accepted {name}")
    with child(folder, kind, "overflow") as (proc, _):
        require(send(proc, b"0\n") == b"E render\n", "Oversize text must be rejected")
        read(proc, "overflow", 1)
    for command in (b"9" * 64, b"1"):
        with child(folder, kind, "colour", expected_exit=2) as (proc, _):
            proc.stdin.write(command)
            proc.stdin.flush()
    with child(folder, kind, "colour", expected_exit=2) as (proc, _):
        for _ in range(24):
            require(send(proc, b"-1\n") == b"E input\n", "Early session limit")
        proc.stdin.write(b"0\n")
        proc.stdin.flush()


def read(proc, name, index):
    fields = send(proc, f"{index}\n".encode("ascii")).split()
    require(len(fields) == 6 and fields[0] == b"P" and all(v.isdigit() for v in fields[1:]), fields)
    count, page, w, h, n = map(int, fields[1:])
    expected_count = 2 if name == "overflow" else CASES[name][0]
    require((count, page) == (expected_count, index), "Wrong document count or page")
    require(0 < w <= 2048 and 0 < h <= 2048 and w * h <= 2_000_000 and n <= 16384, "Bounds")
    text = proc.stdout.read(n)
    rgb = proc.stdout.read(w * h * 3)
    stop = time.perf_counter_ns()
    require(len(text) == n and len(rgb) == w * h * 3, "Truncated frame")
    actual = text.decode("utf-8")

    def pixel(x, y, colour):
        offset = (w * y + x) * 3
        require(0 <= x < w and 0 <= y < h, "Marker outside image")
        got = rgb[offset : offset + 3]
        require(
            max(abs(a - b) for a, b in zip(got, colour, strict=True)) <= 2,
            (x, y, tuple(got), colour),
        )

    if name == "colour" and index == 0:
        for i, colour in enumerate(MARKERS):
            pixel(round((144 + 160 * i) * 4 / 3), 256, colour)
    if name == "overflow":
        require((w, h) == (816, 1056), "Unexpected recovery geometry")
        marker = "Safe second page"
    elif name == "angles":
        # Known point within the green block at (110,65) before rotation.
        x, y = round((110 - 27) * 4 / 3), round((65 - 15) * 4 / 3)
        px, py = [(x, y), (w - y, x), (w - x, h - y), (y, h - x)][index]
        pixel(px, py, (51, 153, 76))
        pixel(w // 2, h // 2, (255, 204, 102))
        expected = (584, 336) if index % 2 == 0 else (336, 584)
        require((w, h) == expected and "Outside" not in actual, ("Wrong crop", w, h, actual))
        marker = f"Rotated café {index * 90} / page {index + 1}"
    else:
        require((w, h) == (816, 1056), (w, h))
        marker = (
            f"Colour reference {index + 1}"
            if name == "colour"
            else f"Field report ID{index + 1:06}"
        )
    require(marker in actual, (marker, actual))
    return {
        "index": index,
        "w": w,
        "h": h,
        "text": actual,
        "rgb_sha256": hashlib.sha256(rgb).hexdigest(),
    }, stop


def memory(proc):
    info = psutil.Process(proc.pid).memory_info()
    return {
        key: round(value / (1024**2), 3)
        for key, value in (
            ("rss", info.rss),
            ("private", info.private),
            ("peak_rss", info.peak_wset),
        )
    }


def run(folder, name, kind, idle):
    with child(folder, kind, name) as (proc, start):
        pages = CASES[name][1]
        first, end = read(proc, name, pages[0])
        ready = round((end - start) / 1e6, 3)
        time.sleep(idle)
        initial = memory(proc)
        results = [first]
        for index in pages[1:]:
            results.append(read(proc, name, index)[0])
        final = memory(proc)
    return {"ready_ms": ready, **initial, "after": final, "pages": results}


def summary(values):
    return [round(statistics.median(values), 3), sorted(values)[math.ceil(0.95 * len(values)) - 1]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=0, help="0 = quick correctness only")
    parser.add_argument("--idle", type=float, default=1.25)
    args = parser.parse_args()
    require(0 <= args.samples <= 30 and 0.1 <= args.idle <= 3, "Unexpected budget")
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(HERE / "build.ps1")],
        check=True,
        cwd=ROOT,
        timeout=120,
    )
    require(digest(DLL) == digest(SITE / "pymupdf/mupdfcpp64.dll"), "Rebuild the diagnostic")
    evidence = {
        "os": platform.platform(),
        "python": sys.version,
        "build": {
            p.name: digest(p)
            for p in [
                WORKER,
                DLL,
                HERE / "worker.c",
                HERE / "reference.py",
                HERE / "build.ps1",
                Path(__file__),
            ]
        },
        "idle": args.idle if args.samples else 0.1,
        "measured_pairs": args.samples,
        "runs": {},
    }
    with tempfile.TemporaryDirectory(dir=OUT, prefix="synthetic-") as temp:
        folder = Path(temp)
        prepare(folder)
        paths = sorted(folder.glob("*.pdf"))
        evidence["fixtures"] = {p.name: digest(p) for p in paths}
        for kind in KINDS:
            inspect_errors(folder, kind)
        for name in CASES:
            trials = []
            for i in range(args.samples + 1):
                pair = {
                    kind: run(folder, name, kind, evidence["idle"])
                    for kind in (KINDS if i % 2 == 0 else KINDS[::-1])
                }
                actual, reference = pair["native"]["pages"], pair["python"]["pages"]
                require(actual == reference, f"{name}: native {actual}, Python {reference}")
                if trials:
                    require(actual == trials[0]["native"]["pages"], "Nondeterministic result")
                trials.append(pair)
            evidence["runs"][name] = trials
            for kind in KINDS:
                data = [pair[kind] for pair in (trials[1:] if args.samples else trials)]
                print(
                    name,
                    kind,
                    {
                        key: summary([d[key] for d in data])
                        for key in ("ready_ms", "rss", "private", "peak_rss")
                    },
                    flush=True,
                )
        require(evidence["fixtures"] == {p.name: digest(p) for p in paths}, "Source modified")
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        suffix=".json",
        dir=OUT,
        prefix="timed-" if args.samples else "quick-",
        delete=False,
    ) as output:
        json.dump(evidence, output, indent=2)
        print("PASS", output.name)


if __name__ == "__main__":
    main()
