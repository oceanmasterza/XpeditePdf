"""Run branching workflows and a bounded watch with disposable local fixtures."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks.batch_documents import read_pdf, snapshot
from benchmarks.compact import compare, generate
from core.batch_flow import load_flow, save_flow
from tests.ocr.targets import SAMPLES
from tests.ocr.test_overlay import scan_pdf


def exercise(command, cwd, root, structured=False, positions=False, xml=False):
    inbox, output, profile = root / "Inbox", root / "Results", root / "Profile"
    for folder in (inbox, output, profile):
        folder.mkdir()
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    for key in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "TEMP", "TMP"):
        env[key] = str(profile)
    for key in ("PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH", "PYMUPDF_MESSAGE", "PYMUPDF_LOG"):
        env.pop(key, None)
    recipe = root / "Rules.json"
    rules = [
        dict(prefix="North", min_bytes=1000, max_bytes=0, steps=["compress", "text"]),
        dict(prefix="Scan", min_bytes=1, max_bytes=0, steps=["ocr", "text"]),
    ]
    if structured:
        for rule in rules:
            rule["steps"].append("json")
            if positions:
                rule["steps"].append("words")
                if xml:
                    rule["steps"].append("xml")
    plan = dict(version=1, rules=rules, language="eng", pair="en-es")
    save_flow(recipe, plan)
    assert load_flow(recipe) == plan
    linked = generate(inbox)
    scan = inbox / "Scan 001.pdf"
    scan.write_bytes(scan_pdf(SAMPLES["eng"])[0])
    other = inbox / "Private.pdf"
    other.write_bytes(scan.read_bytes())
    nested = inbox / "Unwatched"
    nested.mkdir()
    (nested / "Scan 002.pdf").write_bytes(scan.read_bytes())
    (inbox / "Scan 003.pdf.part").write_bytes(b"still copying")
    originals = snapshot(inbox)

    def check(args, status):
        proc = subprocess.run(
            [*command, *args, "--workflow", recipe, "--output", output],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=100,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        assert proc.returncode == 0 and not proc.stderr, (
            proc.returncode,
            proc.stdout[-900:],
            proc.stderr[-400:],
        )
        assert all(p.name.encode() not in proc.stdout for p in (linked, scan, other))
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        assert events[-1] == dict(status="summary", counts={status: 2, "skipped": 1})
        assert snapshot(inbox) == originals
        rows = [e for e in events if e["status"] == status]
        assert len(rows) == 2 and {e["rule"] for e in rows} == {1, 2}
        for row in rows:
            assert all(step["status"] == status for step in row["steps"])
            assert [step["step"] for step in row["steps"]] == rules[row["rule"] - 1]["steps"]
        return rows

    rows = check(
        [
            "watch",
            "--inbox",
            inbox,
            "--cycles",
            "2",
            "--delay",
            "0.1",
            "--interval",
            "0.2",
            "--settle",
            "0.1",
        ],
        "completed",
    )
    assert [(r["cycle"], r["index"]) for r in rows] == [(1, 1), (1, 3)]
    compare(linked, output / rows[0]["steps"][0]["output"])
    recognized = " ".join(SAMPLES["eng"])
    assert read_pdf(output / rows[1]["steps"][0]["output"]) == [recognized]
    scan_text = output / rows[1]["steps"][1]["output"]
    assert " ".join(scan_text.read_text(encoding="utf8").split()) == recognized
    if structured:
        for row in rows:
            pages = json.loads((output / row["steps"][2]["output"]).read_bytes())
            text = (output / row["steps"][1]["output"]).read_text(encoding="utf8")
            assert len(pages) == row["steps"][0]["pages"]
            assert [p["page"] for p in pages] == list(range(1, len(pages) + 1))
            assert [p["text"] for p in pages] == text.split("\f")
        print("Verified structured page numbers and text in both workflows.", flush=True)
    if positions:
        for row in rows:
            data = json.loads((output / row["steps"][3]["output"]).read_bytes())
            assert data["schema"] == "astra.words" and data["version"] == 1
            assert len(data["pages"]) == row["steps"][0]["pages"]
            for i, page in enumerate(data["pages"], 1):
                assert page["page"] == i
                if row["rule"] == 1:
                    heading = [*list("NORTHPIER"), "STATION", "LOG", "/", "SHEET", f"{i:02}"]
                    assert [w["text"] for w in page["words"][: len(heading)]] == heading
                for word in page["words"]:
                    x0, y0, x1, y1 = word["box"]
                    assert 0 <= x0 < x1 <= page["width"] and 0 <= y0 < y1 <= page["height"]
            if xml:
                from threading import Event

                from core.word_import import _parse

                assert (
                    _parse((output / row["output"]).read_bytes(), Event(), xml=True)
                    == data["pages"]
                )
            if row["rule"] == 2:
                assert " ".join(w["text"] for w in data["pages"][0]["words"]) == recognized
        print("Verified displayed word positions and OCR sequence.", flush=True)
    prior = snapshot(output)
    assert len(prior) == 4 * len(rules[0]["steps"])
    check(["flow", scan, linked, other], "verified")
    assert prior == snapshot(output)
    assert not list(root.rglob(".pdf-work-*")) and not list(root.rglob("*.dpapi"))
    print(
        "Verified two routed PDFs, skipped and nested files, two polling cycles and reversed-order reuse."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", nargs="?", type=Path)
    parser.add_argument("--source", action="store_true")
    parser.add_argument("--structured", action="store_true")
    parser.add_argument("--positions", action="store_true")
    parser.add_argument("--xml", action="store_true")
    args = parser.parse_args()
    if args.xml:
        args.positions = True
        if args.bundle:
            schema = "astra-words-v1.xsd"
            assert (args.bundle / "notices" / schema).read_bytes() == (
                Path(__file__).resolve().parents[1] / "docs" / schema
            ).read_bytes()
    if not __debug__ or os.name != "nt" or args.source == bool(args.bundle):
        parser.error("Use Windows with assertions and either --source or a package folder.")
    with TemporaryDirectory(prefix="astra-flow-") as folder:
        root = Path(folder).resolve()
        command = (
            [sys.executable, "-B", "-m", "tools.batch"]
            if args.source
            else [(args.bundle / "Batch.exe").resolve(strict=True)]
        )
        exercise(
            command,
            Path(__file__).resolve().parents[1] if args.source else root,
            root,
            args.structured or args.positions,
            args.positions,
            args.xml,
        )


if __name__ == "__main__":
    main()
