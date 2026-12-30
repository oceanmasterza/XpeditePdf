"""Read back exported positions and inspect transcript PDFs with independent engines."""

import json
from contextlib import closing
from threading import Event

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core.creation import create
from core.word_import import _parse
from tests.test_batch import cli


def sample():
    words = [
        dict(text="Caf\u00e9", box=[35, 50, 70, 66]),
        dict(text="\u03a9", box=[88, 50, 101, 66]),
        dict(text="\u042f", box=[116, 50, 130, 66]),
    ]
    pages = [
        dict(page=1, width=240, height=300, words=words),
        dict(page=2, width=330, height=250, words=[]),
    ]
    return dict(schema="astra.words", version=1, unit="pt", pages=pages)


def test_transcript_round_trip(tmp_path):
    source = tmp_path / "test.json"
    data = sample()
    raw = json.dumps(data, ensure_ascii=False).encode()
    source.write_bytes(raw)
    target = tmp_path / "transcript.pdf"
    progress = []
    result = create(target, Event(), lambda i, n: progress.append((i, n)), word_json=source)
    assert source.read_bytes() == raw
    assert result == dict(path=str(target), count=2)
    assert progress == [(0, 2), (1, 2), (2, 2)]
    reader = PdfReader(target, strict=True)
    assert len(reader.pages) == 2
    assert "".join(reader.pages[0].extract_text().split()) == "Caf\u00e9\u03a9\u042f"
    with closing(pdfium.PdfDocument(target)) as doc:
        for i, record in enumerate(data["pages"]):
            with closing(doc[i]) as page, closing(page.get_textpage()) as text:
                assert page.get_size() == (record["width"], record["height"])
                assert text.get_text_bounded().split() == [w["text"] for w in record["words"]]
                with closing(page.render()) as bitmap:
                    pixels = bitmap.to_pil().convert("L")
                    if i == 1:
                        assert pixels.getextrema() == (255, 255)
                    for word in record["words"]:
                        assert pixels.crop(tuple(word["box"])).getextrema()[0] < 128
    code, events = cli(tmp_path, ["words", str(target)])
    assert code == 0, events
    exported = json.loads((tmp_path / events[-2]["output"]).read_bytes())
    for actual, expected in zip(exported["pages"], data["pages"], strict=True):
        for a, b in zip(actual.pop("words"), expected.pop("words"), strict=True):
            assert a["text"] == b["text"]
            assert a["box"] == pytest.approx(b["box"], abs=0.25)
        assert actual == expected
    assert exported == data


@pytest.mark.parametrize(
    "key,value",
    [
        ("version", True),
        ("version", 2),
        ("unit", "px"),
        ("schema", "unknown"),
        ("page", 2),
        ("page", 0),
        ("width", float("nan")),
        ("height", True),
        ("box", [1, 2, 300, 400]),
        ("box", [1, 2, 1, 4]),
        ("box", [False, 1, 2, 3]),
        ("box", [1, 2, float("inf"), 5]),
        ("text", ""),
        ("text", "a b"),
        ("text", "\ud800"),
    ],
)
def test_bad_input(key, value):
    data = sample()
    page = data["pages"][0]
    field = data if key in data else page if key in page else page["words"][0]
    field[key] = value
    with pytest.raises(ValueError):
        _parse(json.dumps(data).encode(), Event())


@pytest.mark.parametrize("case", ["cancel", "duplicate", "unsupported", "existing", "race"])
def test_no_publication_on_failure(tmp_path, case):
    source = tmp_path / "test.json"
    target = tmp_path / "result.pdf"
    data = sample()
    if case == "unsupported":
        data["pages"][0]["words"][0]["text"] = "\U0001f979"
    raw = json.dumps(data)
    if case == "duplicate":
        raw = raw.replace('"unit":', '"unit":"pt","unit":')
    source.write_text(raw)
    if case == "existing":
        target.write_bytes(b"keep")
    stop = Event()

    def progress(i, n):
        if i == 1:
            if case == "cancel":
                stop.set()
            elif case == "race":
                target.write_bytes(b"keep")

    error = (
        InterruptedError
        if case == "cancel"
        else FileExistsError
        if case in ("race", "existing")
        else ValueError
    )
    with pytest.raises(error):
        create(target, stop, progress, word_json=source)
    if case in ("race", "existing"):
        assert target.read_bytes() == b"keep"
    else:
        assert not target.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))


def test_export_and_import_worker(tmp_path):
    from benchmarks.compact import generate
    from tests.test_creation_edge import DocumentWorker, request

    original = generate(tmp_path)
    before = original.read_bytes()
    code, events = cli(tmp_path, ["words", str(original)])
    assert code == 0
    source = tmp_path / events[-2]["output"]
    target = tmp_path / "from-words.pdf"
    with closing(DocumentWorker()) as worker:
        reply, updates = request(worker, "create", path=str(target), word_json=str(source))
        assert reply.get("data") == dict(path=str(target), count=4), reply
        assert updates[0] == [0, 4] and updates[-1] == [4, 4]
    with closing(pdfium.PdfDocument(target)) as doc:
        assert len(doc) == 4
        for i in range(4):
            with closing(doc[i]) as page, closing(page.get_textpage()) as text:
                assert f"STATIONLOG/SHEET{i + 1:02}" in "".join(text.get_text_bounded().split())
    assert original.read_bytes() == before


@pytest.mark.parametrize("left", [35, 70])
def test_touching_and_overprinted_numbers(tmp_path, left):
    source = tmp_path / "numbers.json"
    data = sample()
    data["pages"][0]["words"] = [
        dict(text="10", box=[35, 50, 70, 66]),
        dict(text="kg" if left == 70 else "20", box=[left, 50, left + 35, 66]),
    ]
    source.write_text(json.dumps(data))
    output = tmp_path / "numbers.pdf"
    if left == 35:
        with pytest.raises(ValueError, match="overlap"):
            create(output, Event(), lambda *_: None, word_json=source)
        assert not output.exists()
    else:
        create(output, Event(), lambda *_: None, word_json=source)
        with (
            closing(pdfium.PdfDocument(output)) as doc,
            closing(doc[0]) as page,
            closing(page.get_textpage()) as text,
        ):
            assert "".join(text.get_text_bounded().split()) == "10kg"
        code, events = cli(tmp_path, ["words", str(output)])
        assert code == 0
        words = json.loads((tmp_path / events[-2]["output"]).read_bytes())["pages"][0]["words"]
        assert [w["text"] for w in words] == ["10", "kg"]
