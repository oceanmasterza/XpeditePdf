"""Exercise public creation, publication and Markdown round trips."""

from contextlib import closing
from threading import Event

import pymupdf as pdf
import pytest

from core import markdown_import
from core.creation import create
from core.engine import Session
from core.export import execute


def _make(tmp_path, text):
    source = tmp_path / "Report.md"
    source.write_text(text, encoding="utf8")
    target = source.with_suffix(".pdf")
    create(target, Event(), lambda *_: None, markdown=source)
    return target


def test_structured_roundtrip(tmp_path):
    source = """# Review

This is **bold**, *italics* and a [resource](https://example.org).

- First
- Second

| Col A | Col B |
|---|---|
| A1 | B1 |
| A2 | B2 |

~~~python
print(123)
    code
~~~

Literal \\*word\\* and \\[brackets\\]
"""
    target = _make(tmp_path, source)
    out = target.with_name("Again.md")
    with closing(Session(target)) as session:
        execute("export", session, Event(), lambda *_: None, fmt="md", path=out, first=0, last=1)
        expected = session.doc[0].get_text()
    markup = out.read_text(encoding="utf8")
    for part in (
        "# Review",
        "**bold**",
        "*italics*",
        "<https://example.org>",
        "- First\n- Second",
        "| A1 | B1 |",
        "print(123)\n    code",
        r"\*word\*",
        r"\[brackets\]",
    ):
        assert part in markup
    copy = out.with_suffix(".pdf")
    create(copy, Event(), lambda *_: None, markdown=out)
    with pdf.open(copy) as doc:
        assert doc[0].get_text() == expected
        assert [link["uri"] for link in doc[0].get_links()] == ["https://example.org"]


def test_unicode_and_literal_entities(tmp_path):
    target = _make(tmp_path, "\ufeff## Cafe\u0301\r\n\r\n\u4e2d\u6587 &amp; &copycat  \nFinal")
    with pdf.open(target) as doc:
        assert doc[0].get_text().splitlines() == ["Caf\xe9", "\u4e2d\u6587 & &copycat", "Final"]


@pytest.mark.parametrize(
    "text",
    [
        "",
        " \n",
        "\0",
        "x" * 8193,
        "\u0301" * 33,
        "[x](relative.md)",
        "[x](https://u:p@example.org)",
        "\n".join(["word " * 120] * 900),
        "\U0001f979",
        "| a | b |\n|---|---|\n|" + ("X" * 5000) + "|Y|",
    ],
)
def test_unsupported(tmp_path, text):
    with pytest.raises(ValueError):
        _make(tmp_path, text)
    assert [p.name for p in tmp_path.iterdir()] == ["Report.md"]


@pytest.mark.parametrize("when", ["before", "save", "verify", "collision", "race", "corrupt"])
def test_atomic_publish(tmp_path, monkeypatch, when):
    source = tmp_path / "local.md"
    source.write_bytes(b"# Local\n\nNever replace")
    target = tmp_path / "result.pdf"
    stop = Event()
    if when == "before":
        stop.set()
    if when == "collision":
        target.write_bytes(b"old")
    if when == "corrupt":

        def damaged(page, expected):
            raise ValueError("Verification failed")

        monkeypatch.setattr(markdown_import, "_verify", damaged)

    def progress(i, total):
        if when == "save" and not i or when == "verify" and i == total:
            stop.set()
        if when == "race" and i == total:
            target.write_bytes(b"old")

    exists = when in ("collision", "race")
    error = FileExistsError if exists else ValueError if when == "corrupt" else InterruptedError
    with pytest.raises(error):
        create(target, stop, progress, markdown=source)
    assert source.read_bytes() == b"# Local\n\nNever replace"
    assert not list(tmp_path.glob(".pdf-work-*"))
    assert target.exists() == exists
    if exists:
        assert target.read_bytes() == b"old"


def test_adjacent_links_and_terminated_entities(tmp_path):
    target = _make(tmp_path, "[A](https://a.invalid/aa)[B](https://b.invalid/bb)")
    with pdf.open(target) as doc:
        assert doc[0].get_text().strip() == "A https://a.invalid/aa B https://b.invalid/bb"
        assert [x["uri"] for x in doc[0].get_links()] == [
            "https://a.invalid/aa",
            "https://b.invalid/bb",
        ]
    target.unlink()
    target = _make(tmp_path, "&copycat; &notreal; &copy; &#x41;")
    with pdf.open(target) as doc:
        assert doc[0].get_text().strip() == "&copycat; &notreal; \xa9 A"


@pytest.mark.parametrize(
    "text",
    [
        "[x](https://a.invalid:65536/)",
        "[x](https://a.invalid/?filter=1&copycat;=2)",
        "&#1;",
        "&#x110000;",
    ],
)
def test_refuse_changed_destinations_and_invalid_references(tmp_path, text):
    with pytest.raises(ValueError):
        _make(tmp_path, text)
    assert [p.name for p in tmp_path.iterdir()] == ["Report.md"]


def test_continuous_borders_on_full_page(tmp_path):
    rows = [f"| Row{i} | Item{i} | {i} |" for i in range(38)]
    target = _make(tmp_path, "| ID | Name | Count |\n|---|---|---|\n" + "\n".join(rows))
    out = target.with_name("Grid.md")
    with closing(Session(target)) as session:
        assert len(session.doc) == 2
        execute("export", session, Event(), lambda *_: None, fmt="md", path=out, first=0, last=2)
    assert [line for line in out.read_text().splitlines() if line.startswith("| Row")] == rows
