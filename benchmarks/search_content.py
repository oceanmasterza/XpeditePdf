"""Pair native search paths on fresh sessions of a generated 100,000-page PDF."""

import hashlib
import json
import os
import sys
from contextlib import closing
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter_ns
from unittest.mock import patch

import psutil

from benchmarks.large import make_pdf
from core import search
from core.engine import Session


class DeviceIndex(search.PageIndex):
    _extract = search.PageIndex._device


def sample(path, index):
    with patch.object(search, "PageIndex", index), closing(Session(path)) as session:
        session.render(0, 4 / 3)
        times, hits = [], []
        cancel = Event()
        for query, page in (("ID100000", 99999), ("id098765", 98764), ("Absent_2026_Sheet", None)):
            start = perf_counter_ns()
            result = session.find(0, query, 1, cancel, lambda *_: None)
            times.append(round((perf_counter_ns() - start) / 1e6, 4))
            if result.get("index") != page:
                raise RuntimeError("Unexpected search result")
            hits.append(result)
        cache = session._index
        arrays = [cache.data, cache.spans, cache.blocks]
        return dict(
            milliseconds=times,
            hits=hits,
            index_bytes=sum(sys.getsizeof(item) for item in arrays),
            hashes=[hashlib.sha256(item).hexdigest() for item in arrays],
            working_set=psutil.Process().memory_info().rss,
        )


def main():
    root = Path(__file__).resolve().parents[1] / "build"
    root.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="find-", dir=root) as folder:
        with patch.dict(os.environ, LOCALAPPDATA=folder):
            path = Path(folder) / "Generated.pdf"
            make_pdf(path, 100_000)
            with path.open("rb") as stream:
                sha = hashlib.file_digest(stream, "sha256").hexdigest()
            results = {"device": [], "guarded": []}
            variants = {"device": DeviceIndex, "guarded": search.PageIndex}
            reference = None
            for pair in range(6):
                for name in variants if pair % 2 == 0 else reversed(variants):
                    data = sample(path, variants[name])
                    signature = data["hits"], data["index_bytes"], data["hashes"]
                    if reference is None:
                        reference = signature
                    if signature != reference:
                        raise RuntimeError(
                            f"Different search results or cache in {name} pair {pair}"
                        )
                    results[name].append(data)
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                    raise RuntimeError("Source changed")
    medians = {
        name: [median(column) for column in zip(*(r["milliseconds"] for r in rows))]
        for name, rows in results.items()
    }
    print(json.dumps(dict(sha256=sha, samples=results, medians_ms=medians), indent=2))


if __name__ == "__main__":
    main()
