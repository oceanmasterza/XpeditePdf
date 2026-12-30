"""End-to-end import, reviewed export, cancellation and staged table checks."""

import csv
from contextlib import closing
from threading import Event

import pytest

from benchmarks.ledger import DISPATCH
from core import csv_import, table_csv
from core.creation import create
from core.engine import Session
from tests.test_table_export import choose, look, read_grid


def build(target, source, **kwargs):
    return create(target, Event(), lambda *_: None, table_csv=source, **kwargs)


def test_astra_csv_round_trip_exact(tmp_path):
    source = tmp_path / "source.csv"
    target = tmp_path / "Table.pdf"
    output = tmp_path / "Export.csv"
    rows = [
        ["Name", "ID", "Destination"],
        ['A "quoted" name', "00102", "Caf\u00e9, west\nRoom 4"],
        ["  space  ", "  ", ""],
    ]
    with source.open("xb") as f:
        table_csv.write(f, rows, Event())
    before = source.read_bytes()
    assert build(target, source) == dict(count=1, path=str(target))
    with closing(Session(target)) as session:
        [table] = look(session, fmt="csv")[0]["tables"]
        assert table["rows"] == rows
        choose(session, output, table["token"], fmt="csv")
    assert output.read_bytes() == source.read_bytes() == before


def test_literal_signed_and_formula_cells_export_as_text_only(tmp_path):
    source = tmp_path / "ledger.csv"
    target = tmp_path / "Ledger.pdf"
    with source.open("w", encoding="utf8", newline="") as f:
        csv.writer(f).writerows(DISPATCH)
    build(target, source)
    with closing(Session(target)) as session:
        [table] = look(session, fmt="csv")[0]["tables"]
        assert table["rows"] == DISPATCH and table["csv_issue"] == "C2"
        with pytest.raises(ValueError, match="C2"):
            choose(session, tmp_path / "blocked.csv", table["token"], fmt="csv")
        [table] = look(session)[0]["tables"]
        choose(session, tmp_path / "literal.xlsx", table["token"])
    assert not (tmp_path / "blocked.csv").exists()
    assert read_grid(tmp_path / "literal.xlsx") == DISPATCH


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\xff",
        b"one\n1",
        b"a,b",
        b",\n1,2",
        b"A,B\nonly",
        b"A,B\n1,2,3",
        b'a,b\nx,"unclosed',
        b'a,b\nx,foo"bar',
        b'a,b\n"foo"x,y',
        b"a,b\n1,\x00",
        "a,b\n1,\U0001f979".encode("utf8"),
        b"a,b\n1,\t",
        b"a,b\n1," + b"W" * 520,
        b'a,b\n1,"a\n\nb"',
        b"a,b\n1,\xff",
        b"a,b\n1,2\n\n3,4",
        b"," * 129,
        b"a,b\n" + b"x,y\n" * 10000,
        b"a,b\n" + b"x" * 2**21,
    ],
)
def test_invalid_inputs_are_not_published(tmp_path, data):
    source = tmp_path / "Input.csv"
    source.write_bytes(data)
    with pytest.raises(ValueError):
        build(tmp_path / "fail.pdf", source)
    assert list(tmp_path.iterdir()) == [source]
    assert source.read_bytes() == data


@pytest.mark.parametrize("case", ["early", "late", "during", "collision", "race", "mismatch"])
def test_verify_and_cancel_before_publish(tmp_path, case, monkeypatch):
    source = tmp_path / "Input.csv"
    source.write_bytes(b"Name,Room\n" + b"A,1\n" * 45)
    out = tmp_path / "Report.pdf"
    stop = Event()
    original = csv_import.extract
    if case == "early":
        stop.set()
    if case == "collision":
        out.write_bytes(b"unchanged")

    def inspect(page, cancel):
        result = original(page, cancel)
        if case == "mismatch":
            result[0]["rows"][1][1] = "03"
        return result

    monkeypatch.setattr(csv_import, "extract", inspect)

    def progress(n, count):
        assert count == 4
        if (case == "during" and n == 1) or (case == "late" and n == count):
            stop.set()
        if case == "race" and n == count:
            out.write_bytes(b"unchanged")

    collision = case in ("collision", "race")
    error = FileExistsError if collision else ValueError if case == "mismatch" else InterruptedError
    with pytest.raises(error):
        create(out, stop, progress, table_csv=source)
    assert not list(tmp_path.glob(".pdf-work-*"))
    if collision:
        assert out.read_bytes() == b"unchanged"
    else:
        assert not out.exists()


def test_delimiter_and_source_selection(tmp_path):
    source = tmp_path / "source.csv"
    source.write_bytes(b"A,B\n1,2")
    out = tmp_path / "unused.pdf"
    for options in (
        dict(delimiter=":"),
        dict(delimiter=True),
        dict(word_json=source),
        dict(blank={}),
    ):
        with pytest.raises(ValueError):
            build(out, source, **options)
    with pytest.raises(ValueError):
        create(
            out, Event(), lambda *_: None, blank=dict(width=400, height=500, count=1), delimiter=","
        )
    assert not out.exists()


def test_tsv_default_and_progress(tmp_path):
    source = tmp_path / "Data.TSV"
    source.write_bytes(b"ID\tName\n003\tJones, Mia\n")
    target = tmp_path / "data.pdf"
    updates = []
    create(target, Event(), lambda i, n: updates.append((i, n)), table_csv=source)
    assert updates == [(0, 2), (1, 2), (2, 2)]
    with closing(Session(target)) as session:
        [table] = look(session, fmt="csv")[0]["tables"]
        assert table["rows"] == [["ID", "Name"], ["003", "Jones, Mia"]]


def test_limit_expanded_header_work_before_drawing(tmp_path, monkeypatch):
    source = tmp_path / "wide.csv"
    with source.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["\n".join(["A"] * 32)] * 49)
        writer.writerows([["1"] * 49] * 1000)
    monkeypatch.setattr(csv_import, "_draw", lambda *_: pytest.fail("Unexpected rendering"))
    with pytest.raises(ValueError, match="repeated headers"):
        build(tmp_path / "result.pdf", source)
    assert list(tmp_path.iterdir()) == [source]
