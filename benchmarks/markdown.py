"""Check multi-page Markdown table structure, sequence and independent PDF reading."""

import re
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
    if not __debug__:
        raise SystemExit("Enable assertions.")
    with TemporaryDirectory(prefix="astra-markdown-") as folder:
        source = Path(folder) / "Inventory.md"
        target = source.with_suffix(".pdf")
        copy = source.with_name("Export.md")
        rows = [f"| R{i:04} | Pier {i % 16:02} | {i % 37:02}.85 |" for i in range(600)]
        raw = (
            "# Soundings\n\n**Survey** at *low tide*.\n\n| Reference | Location | Depth |\n|---|---|---|\n"
            + "\n".join(rows)
        ).encode()
        source.write_bytes(raw)
        start = perf_counter()
        result = create(target, Event(), lambda *_: None, markdown=source)
        created = perf_counter() - start
        pages = read_pdf(target)
        assert result["count"] == len(pages)
        assert re.findall(r"R\d{4}", " ".join(pages)) == [f"R{i:04}" for i in range(len(rows))]
        before = target.read_bytes()
        start = perf_counter()
        with closing(Session(target)) as session:
            execute(
                "export",
                session,
                Event(),
                lambda *_: None,
                fmt="md",
                path=copy,
                first=0,
                last=len(pages),
            )
        exported = perf_counter() - start
        markup = copy.read_text(encoding="utf8")
        assert target.read_bytes() == before and source.read_bytes() == raw
        assert markup.startswith("# Soundings\n\n**Survey** at *low tide*.")
        assert [line for line in markup.splitlines() if line.startswith("| R")] == rows
        assert markup.count("| --- | --- | --- |") == len(pages)
        print(
            f"Verified {len(rows)} rows on {len(pages)} pages, {len(before)} PDF bytes. Creation {created:.3f} s, export {exported:.3f} s."
        )


if __name__ == "__main__":
    main()
