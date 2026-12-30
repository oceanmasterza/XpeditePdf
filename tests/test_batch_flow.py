"""Route synthetic, local PDFs and verify every chained output."""

import json
import os
from pathlib import Path
from threading import Event

import pytest

from benchmarks.compact import compare, generate
from benchmarks.mixed_scan_audit import generate as mixed
from core import batch_flow as flow
from tests.test_batch import cli

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows-only local processing")


def rule(*steps, prefix="", low=0, high=0):
    return dict(steps=list(steps), prefix=prefix, min_bytes=low, max_bytes=high)


def plan(*rules):
    return dict(version=1, language="eng", pair="en-es", rules=list(rules))


@pytest.mark.parametrize(
    "bad",
    [
        plan(),
        plan(rule()),
        plan(rule("text"), rule("ocr")),
        plan(rule("compress", "ocr")),
        plan(rule("text", "text")),
        plan(rule("translate", "compress")),
        plan(rule("execute")),
        plan(rule("words", "json")),
        plan(rule("text", low=True)),
        plan(rule("text", low=4, high=3)),
        plan(rule("text", prefix="../")),
        dict(plan(rule("text")), version=True),
        dict(plan(rule("text")), language="eng+eng"),
        dict(plan(rule("text")), path="bad"),
    ],
)
def test_refuse_invalid_workflow(bad):
    with pytest.raises(ValueError):
        flow.validate_flow(bad)


def test_rules_round_trip_and_refuse_clobber(tmp_path):
    recipe = plan(rule("ocr", "translate", "text", prefix="État"), rule("compress"))
    path = tmp_path / "rules.json"
    flow.save_flow(path, recipe)
    assert flow.load_flow(path) == recipe
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        flow.save_flow(path, plan(rule("text")))
    assert before == path.read_bytes()
    for raw in (
        before.replace(b'"version": 1', b'"version": 2, "version": 1'),
        b" " * 65536 + before,
    ):
        path.write_bytes(raw)
        with pytest.raises(ValueError):
            flow.load_flow(path)


def test_page_json_preserves_unicode_blank_pages_and_order(tmp_path):
    from reportlab.pdfgen.canvas import Canvas

    src = tmp_path / "PRIVATE.pdf"
    canvas = Canvas(str(src), invariant=True)
    texts = ["Étage 14", "", "Düsseldorf 303"]
    for text in texts:
        if text:
            canvas.drawString(72, 700, text)
        canvas.showPage()
    canvas.save()
    source = src.read_bytes()
    expected = [dict(page=i, text=t) for i, t in enumerate(texts, 1)]
    for status in ("completed", "verified"):
        code, events = cli(tmp_path, ["json", str(src), "--resume"])
        assert code == 0 and events[-2]["status"] == status
        assert events[-2]["pages"] == 3 and "303" not in str(events)
        records = json.loads((tmp_path / events[-2]["output"]).read_text(encoding="utf8"))
        assert [dict(page=r["page"], text=r["text"].strip()) for r in records] == expected
    [row] = flow.run_flow([src], tmp_path, plan(rule("text", "json")))
    assert [s["status"] for s in row["steps"]] == ["completed"] * 2
    assert json.loads((tmp_path / row["output"]).read_bytes()) == records
    assert src.read_bytes() == source


def test_word_positions_in_display_points(tmp_path):
    import pymupdf as pdf

    src = tmp_path / "PRIVATE.pdf"
    with pdf.open() as doc:
        for rotation in range(0, 360, 90):
            page = doc.new_page(width=320, height=200)
            page.insert_text((70, 80), "Caf\u00e9 44", fontsize=12)
            page.insert_text((70, 40), "Edge", fontsize=12)
            page.insert_text((70, 195), "CROPPED")
            page.set_cropbox(pdf.Rect(20, 30, 280, 170))
            page.set_rotation(rotation)
            doc.xref_set_key(page.xref, "UserUnit", "2")
        doc.new_page(width=100, height=200)
        doc.save(src)
    original = src.read_bytes()
    for status in ("completed", "verified"):
        code, events = cli(tmp_path, ["words", str(src), "--resume"])
        row = events[-2]
        assert code == 0 and row["status"] == status, events
        assert "Caf" not in str(events)
        data = json.loads((tmp_path / row["output"]).read_bytes())
        assert (data["schema"], data["version"], data["unit"]) == ("astra.words", 1, "pt")
        pages = data["pages"]
        assert [p["page"] for p in pages] == [1, 2, 3, 4, 5]
        assert pages[-1] == dict(page=5, width=100, height=200, words=[])
        # Known interior points near the C and the last digit after crop and scale.
        samples = [(108, 10), (108, 92), (182, 92)]
        for i, record in enumerate(pages[:-1]):
            w, h = (280, 520) if i % 2 else (520, 280)
            assert (record["width"], record["height"]) == (w, h)
            assert [word["text"] for word in record["words"]] == ["Edge", "Caf\u00e9", "44"]
            edge = record["words"][0]["box"]
            assert edge[(1 + i) % 4] == (0, w, h, 0)[i]
            for (x, y), word in zip(samples, record["words"], strict=True):
                left, top, right, bottom = word["box"]
                assert 0 <= left < x < right <= w and 0 <= top < y < bottom <= h
            samples = [(h - y, x) for x, y in samples]
    [result] = flow.run_flow([src], tmp_path, plan(rule("json", "words")))
    assert result["status"] == "completed"
    assert json.loads((tmp_path / result["output"]).read_bytes()) == data
    assert src.read_bytes() == original


def test_route_first_match_then_replay(tmp_path):
    src = generate(tmp_path)
    before = src.read_bytes()
    recipe = plan(
        rule("compress", "text", prefix="north", low=len(before), high=len(before)), rule("ocr")
    )
    [row] = flow.run_flow([src], tmp_path, recipe)
    assert row["rule"] == 1 and row["status"] == "completed", row
    first, second = row["steps"]
    compare(src, tmp_path / first["output"])
    assert second["step"] == "text" and (tmp_path / second["output"]).stat().st_size
    [replay] = flow.run_flow([src], tmp_path, recipe)
    assert replay["status"] == "verified"
    assert [s["status"] for s in replay["steps"]] == ["verified"] * 2
    assert src.read_bytes() == before
    assert src.name not in json.dumps(row)


def test_partial_scan_stops_chain(tmp_path):
    src = tmp_path / "mixed.pdf"
    mixed(src)
    [row] = flow.run_flow([src], tmp_path, plan(rule("ocr", "text")))
    assert row["status"] == "review" and row["steps"][0]["mixed"] == [3, 4, 5]
    assert len(row["steps"]) == 1 and not list(tmp_path.rglob("*-text.txt"))


def test_changed_intermediate_must_not_feed_next_step(tmp_path, monkeypatch):
    src = generate(tmp_path)
    execute = flow._execute

    def substitute(inputs, root, step, **kwargs):
        assert step == "compress"
        result = execute(inputs, root, step, **kwargs)
        (root / result[0]["output"]).write_bytes(src.read_bytes())
        return result

    monkeypatch.setattr(flow, "_execute", substitute)
    [row] = flow.run_flow([src], tmp_path, plan(rule("compress", "text")))
    assert row["status"] == "review" and not list(tmp_path.rglob("*-text.txt"))


def test_frozen_queue_and_pause(source, tmp_path):
    second = tmp_path / "second.pdf"
    second.write_bytes(source.read_bytes())
    pause = Event()
    pause.set()

    def observe(event):
        if event["status"] == "paused":
            second.write_bytes(b"changed")
            pause.clear()

    rows = flow.run_flow(
        [source, second, source], tmp_path, plan(rule("text")), pause=pause, progress=observe
    )
    assert [r["code"] for r in rows] == ["ok", "changed", "input"]


def test_pause_before_next_input_leaves_it_unlocked(source, tmp_path):
    other = tmp_path / "other.pdf"
    other.write_bytes(source.read_bytes())
    pause = Event()

    def control(event):
        if event["status"] == "completed":
            pause.set()
        if event["status"] == "paused":
            assert event["index"] == 2 and len(list(tmp_path.glob("job-*"))) == 1
            other.write_bytes(b"Changed while paused")
            pause.clear()

    rows = flow.run_flow(
        [source, other], tmp_path, plan(rule("text")), pause=pause, progress=control
    )
    assert [r["code"] for r in rows] == ["ok", "changed"]


def test_unchanged_does_not_conceal_earlier_output(source, tmp_path, monkeypatch):
    execute = flow._execute

    def no_gain(inputs, root, step, **kwargs):
        if step == "compress":
            return [dict(index=1, status="unchanged", code="not_smaller", output=None)]
        return execute(inputs, root, step, **kwargs)

    monkeypatch.setattr(flow, "_execute", no_gain)
    for expected in ("completed", "verified"):
        [row] = flow.run_flow([source], tmp_path, plan(rule("ocr", "compress")))
        assert row["status"] == expected and row["step"] == "ocr"
        assert (tmp_path / row["output"]).is_file()
        assert row["steps"][-1]["status"] == "unchanged"


def test_cli_workflow_and_watch(source, tmp_path):
    inbox = tmp_path / "inbox"
    out = tmp_path / "results"
    inbox.mkdir()
    out.mkdir()
    path = tmp_path / "rules.json"
    flow.save_flow(path, plan(rule("text", prefix="Job")))
    src = inbox / "job-a.pdf"
    src.write_bytes(source.read_bytes())
    other = inbox / "ignore.pdf"
    other.write_bytes(source.read_bytes())
    code, events = cli(out, ["flow", str(src), str(other), "--workflow", str(path)])
    assert code == 0 and events[-1]["counts"] == {"completed": 1, "skipped": 1}
    target = out / Path(next(e["output"] for e in events if e["status"] == "completed"))
    before = target.read_bytes()
    code, events = cli(
        out,
        [
            "watch",
            "--workflow",
            str(path),
            "--inbox",
            str(inbox),
            "--settle",
            "0.05",
            "--interval",
            "0.05",
            "--cycles",
            "2",
        ],
    )
    assert code == 0 and events[-1]["counts"] == {"verified": 1, "skipped": 1}, events
    assert src.name not in str(events) and target.read_bytes() == before
