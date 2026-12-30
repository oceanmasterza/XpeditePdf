"""Cost of replaying a reversal on the generated multi-branch ID book."""

import argparse
import hashlib
import json
import os
import tempfile
from contextlib import closing
from pathlib import Path
from threading import Event
from time import perf_counter

import psutil
import pypdfium2 as pdfium

from benchmarks.large import make_pdf
from core.engine import Session


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect_page(doc, index):
    with closing(doc[index]) as page:
        with closing(page.get_textpage()) as words:
            text = words.get_text_bounded()
        with closing(page.render(scale=1)) as bitmap:
            return text, hashlib.sha256(bitmap.buffer).hexdigest()


def check(source, output, count, mapping):
    sample = {0, count // 2, count - 1}
    sample.update(
        i for i in (1, 99, 100, 101, count - 101, count - 100, count - 2) if 0 <= i < count
    )
    with pdfium.PdfDocument(source) as before, pdfium.PdfDocument(output) as after:
        assert len(before) == len(after) == count
        for i in sorted(sample):
            expected = mapping[i]
            actual = inspect_page(after, i)
            assert actual[0] == f"Field report ID{expected + 1:06d}"
            assert actual == inspect_page(before, expected)
    return sorted(i + 1 for i in sample)


def trial(folder, count, selection=False):
    source, output = folder / "Original.pdf", folder / "Reverse.pdf"
    make_pdf(source, count)
    before = digest(source)
    metrics = dict(pages=count, source_bytes=source.stat().st_size, sha256=before)
    process = psutil.Process()
    cancel = Event()
    with closing(Session(source)) as session:

        def refs():
            return [session.doc.page_xref(i) for i in range(count)]

        initial = refs()
        if selection:
            operation = "reorder"
            even = list(range(0, count, 2))
            mapping = [*range(1, count, 2), *even]
            settings = dict(base_count=count, selected=even, copy=False, at=count - len(even))
        else:
            operation = "reverse"
            mapping = range(count - 1, -1, -1)
            settings = dict(first=0, last=count - 1)
        expected = [initial[i] for i in mapping]
        for command in (operation, "undo", "redo", "save"):
            options = settings if command == operation else {}
            start = perf_counter()
            if command == "save":
                session.save(output, cancel)
            else:
                session.edit(command, 0, cancel, None, **options)
            elapsed = perf_counter() - start
            metrics[command + "_ms"] = round(1000 * elapsed, 2)
            metrics[command + "_peak_mib"] = round(process.memory_info().peak_wset / 2**20, 2)
            assert refs() == (initial if command == "undo" else expected)
    assert not list(folder.rglob("*.dpapi"))
    metrics["pdfium_checked"] = check(source, output, count, mapping)
    metrics["output_bytes"] = output.stat().st_size
    assert digest(source) == before
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=int, default=100_000)
    parser.add_argument(
        "--selection", action="store_true", help="Move odd-numbered pages behind the even pages."
    )
    args = parser.parse_args()
    count = args.pages
    if not 2 <= count <= 100_000:
        parser.error("Choose 2 through 100,000 pages.")
    Path("build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir="build") as name:
        folder = Path(name).resolve()
        os.environ["LOCALAPPDATA"] = str(folder)
        print(json.dumps(trial(folder, count, args.selection), indent=2))


if __name__ == "__main__":
    main()
