"""Profile real recovery writes in a disposable Windows profile. Run as a module."""

import argparse
import json
import os
import tempfile
from contextlib import ExitStack, closing
from math import ceil
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch

from benchmarks.large import make_pdf
from core import recovery
from core.storage import identity


def timed(record, name, operation):
    def invoke(*args, **kwargs):
        start = perf_counter_ns()
        result = operation(*args, **kwargs)
        record[name] = record.get(name, 0) + (perf_counter_ns() - start) / 1e6
        return result

    return invoke


def measure(journal, history):
    record = {}
    with ExitStack() as stack:
        for module, names in (
            (recovery, ("_dpapi", "_lease", "_protected_staging")),
            (tempfile, ("NamedTemporaryFile",)),
            (os, ("fsync", "link", "replace")),
        ):
            for name in names:
                stack.enter_context(
                    patch.object(module, name, timed(record, name, getattr(module, name)))
                )
        timed(record, "total", journal.write)(history)
    assert {"_dpapi", "fsync", "replace"} <= record.keys()
    return record


def run(folder, pairs):
    path = folder / "synthetic.pdf"
    make_pdf(path, 2)
    before = path.read_bytes()
    stamp = identity(path)
    first = [dict(kind="rotate", page=1, angle=90)]
    second = [*first, dict(kind="duplicate", page=0)]
    results = {"create": [], "replace": []}
    with patch.dict(os.environ, LOCALAPPDATA=str(folder)):
        for i in range(pairs + 1):
            with closing(recovery.Journal(path, stamp)) as writer:
                create = measure(writer, first)
                replace = measure(writer, second)
            with closing(recovery.Journal(path, stamp)) as reader:
                (item,) = reader.scan()
                assert not item["changed"] and reader.claim(item["id"]) == second
                reader.clear()
                assert not reader.scan()
            if i:
                results["create"].append(create)
                results["replace"].append(replace)
    assert path.read_bytes() == before
    return results


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--pairs", type=int, default=100)
    args = cli.parse_args()
    if not __debug__ or os.name != "nt" or not 1 <= args.pairs <= 1000:
        cli.error("Use Windows with assertions enabled and 1 to 1,000 pairs.")
    Path("build").mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir="build", prefix="recovery-time-")).resolve()
    print(folder, flush=True)
    data = run(folder, args.pairs)
    (folder / "times.json").write_text(json.dumps(data, indent=2), encoding="utf8")
    for label, rows in data.items():
        print(label, "median / p95 / max ms")
        for name in sorted(set().union(*rows)):
            values = sorted(row.get(name, 0) for row in rows)
            print(
                name,
                *(
                    round(n, 3)
                    for n in (median(values), values[ceil(len(rows) * 0.95) - 1], values[-1])
                ),
            )


if __name__ == "__main__":
    main()
