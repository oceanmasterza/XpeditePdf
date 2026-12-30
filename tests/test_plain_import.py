"""Verify UTF-8 source semantics, current PDF characters and publication boundaries."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core import plain_import
from core.creation import create
from core.engine import Session
from core.export import execute
from tests.test_batch import cli


def make(folder, raw):
    source = folder / "Input.txt"
    source.write_bytes(raw)
    target = folder / "Result.pdf"
    updates = []
    result = create(target, Event(), lambda n, total: updates.append((n, total)), plain_text=source)
    total = result["count"] * 2
    assert updates == [(i, total) for i in range(total + 1)]
    assert source.read_bytes() == raw
    return target


def export(path, first=0, last=None):
    out = path.with_suffix(".txt")
    with closing(Session(path)) as session:
        execute(
            "export",
            session,
            Event(),
            lambda *_: None,
            fmt="txt",
            path=out,
            first=first,
            last=last or len(session.doc),
        )
    return out.read_bytes().decode("utf8")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "A",
        "A\n",
        "A\n\n",
        "\n\n",
        "\f\f",
        "A\fB\f",
        "\nA\n\n\n\n\nB  \n",
        " " * 128,
        "X" * 6100,
        "Data 123 " * 600 + "\nEnd.\n\f\n\nThird",
        "\u4e2d\u6587\n\u65e5\u672c\u8a9e\n\ud55c\uad6d\uc5b4\n",
        "a  b   c   \n  leading \n",
        " \n ",
    ],
)
def test_exact_normalized_round_trip(tmp_path, text):
    assert export(make(tmp_path, text.encode("utf8"))) == text


def test_multilingual_cli(tmp_path):
    original = "Cafe\u0301\t4\r\n\u03a9\r\u042f\f\f\u4e2d\u6587\n"
    path = make(tmp_path, original.encode("utf-8-sig"))
    before = path.read_bytes()
    code, events = cli(tmp_path, ["text", str(path)])
    assert code == 0, events
    output = tmp_path / events[-2]["output"]
    assert output.read_bytes() == "Caf\u00e9    4\n\u03a9\n\u042f\f\f\u4e2d\u6587\n".encode()
    assert path.read_bytes() == before


@pytest.mark.parametrize("edit", ["extra", "rotate", "reorder", "hint", "crop"])
def test_changed_page_uses_current_text(tmp_path, edit):
    target = make(tmp_path, b"Alpha\n\fBravo\n")
    edited = tmp_path / "Changed.pdf"
    with pdf.open(target) as d:
        page = d[0]
        if edit == "extra":
            page.insert_text((200, 160), "Extra")
        elif edit == "rotate":
            page.set_rotation(90)
        elif edit == "reorder":
            d.select([1, 0])
        elif edit == "hint":
            d.xref_set_key(page.xref, "AstraTextV1", "(bad)")
        else:
            page.set_cropbox(pdf.Rect(100, 100, 500, 700))
        d.save(edited)
    with pdf.open(edited) as doc:
        page = doc[0]
        assert plain_import.plain_text(page, page.get_textpage(), Event()) is None
    result = export(edited).split("\f")
    if edit == "extra":
        assert "Extra" in result[0] and "Alpha" in result[0]
    elif edit == "crop":
        assert result[0] == ""
    elif edit == "reorder":
        assert [v.strip() for v in result] == ["Bravo", "Alpha"]
    else:
        assert result[0].strip() == "Alpha"


def test_partial_range_does_not_add_unselected_characters(tmp_path):
    target = make(tmp_path, b"A" * 7500 + b"\fPrivate")
    with pdf.open(target) as doc:
        expected = "".join(doc[1].get_text().split())
    assert expected and export(target, 1, 2) == expected


@pytest.mark.parametrize(
    "raw",
    [
        b"\xff\xfe",
        b"a\x00b",
        b"a" * 100001,
        b"\f" * 1000,
        b"\n" * 50000,
        b"a" * (4 * 1024**2 + 1),
        ("\u0301" * 40).encode(),
        "\U0001f979".encode(),
    ],
)
def test_unsupported_inputs(tmp_path, raw):
    with pytest.raises(ValueError):
        make(tmp_path, raw)
    assert [p.name for p in tmp_path.iterdir()] == ["Input.txt"]


@pytest.mark.parametrize("when", ["before", "render", "verify", "collision", "race", "corrupt"])
def test_no_overwrite_and_cancellation(tmp_path, monkeypatch, when):
    source = tmp_path / "Example.txt"
    source.write_bytes(b"Beginning\fEnd")
    target = tmp_path / "Never.pdf"
    stop = Event()
    if when == "before":
        stop.set()
    if when == "collision":
        target.write_bytes(b"keep")
    if when == "corrupt":
        monkeypatch.setattr(plain_import, "_read_rows", lambda *_: ["incorrect"])

    def progress(i, total):
        if when == "render" and i == 1 or when == "verify" and i == total:
            stop.set()
        if when == "race" and i == total:
            target.write_bytes(b"keep")

    collision = when in ("race", "collision")
    error = FileExistsError if collision else ValueError if when == "corrupt" else InterruptedError
    with pytest.raises(error):
        create(target, stop, progress, plain_text=source)
    assert not list(tmp_path.glob(".pdf-work-*"))
    assert source.read_bytes() == b"Beginning\fEnd"
    if collision:
        assert target.read_bytes() == b"keep"
    else:
        assert not target.exists()
