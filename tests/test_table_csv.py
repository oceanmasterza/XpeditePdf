"""Literal text, framing and refusal tests using generated tables only."""

import csv
from codecs import BOM_UTF8
from io import BytesIO, StringIO
from threading import Event

import pytest

from benchmarks.ledger import CREWS, DISPATCH
from core import table_csv

TABLE = (
    ("Ticket", "Name", "Notes", "Amount"),
    ("000023", "Café, west", 'He said "yes"', "$1,003.00"),
    ("01/08/26", "日本語", "One\nTwo\n", ""),
    ("7.0E+12", "e\u0301", "  preserve\t spaces  ", "٠١٢٣"),
    ("", "🚲", "O'Neil & Sons", "   "),
)
EXPECTED = BOM_UTF8 + (
    '"Ticket","Name","Notes","Amount"\r\n'
    '"000023","Café, west","He said ""yes""","$1,003.00"\r\n'
    '"01/08/26","日本語","One\nTwo\n",""\r\n'
    '"7.0E+12","e\u0301","  preserve\t spaces  ","٠١٢٣"\r\n'
    '"","🚲","O\'Neil & Sons","   "\r\n'
).encode("utf-8")


def encode(rows):
    stream = BytesIO()
    table_csv.write(stream, rows, Event())
    assert not stream.closed
    return stream.getvalue()


def test_exact_bytes_preserve_untyped_text_blanks_quotes_and_lf():
    assert not table_csv.issue(TABLE)
    data = encode(TABLE)
    assert data == EXPECTED
    with StringIO(data.decode("utf-8-sig"), newline="") as stream:
        rows = list(csv.reader(stream, strict=True))
    assert rows == [list(row) for row in TABLE]
    table_csv.verify(data, rows, Event())


def test_first_issue_is_in_sheet_order_and_never_quotes_the_cell():
    assert not table_csv.issue(CREWS)
    assert table_csv.issue(DISPATCH) == "C2"
    with pytest.raises(ValueError, match=r"^Cell C2\b.*XLSX") as error:
        encode(DISPATCH)
    assert "=1+2" not in str(error.value)


@pytest.mark.parametrize(
    "value",
    [
        "=1+2",
        "+037.00",
        "-3",
        "@desk",
        "   +1",
        "  -0.01",
        "\tTitle",
        "\nTitle",
        " \t=1",
        "\u00a0+1",
        "\u200b@desk",
        "\u2060-12",
        "\ufeff=1",
        "\u200e\u200f ＝1",
        "\u3000＠desk",
        "\u202f－12",
        "\u034f＋3",
        "\u2800-1",
        "\u3164@desk",
        "\uffa0=2",
        "﹢123",
        "﹣4",
        "﹦5",
        "﹫desk",
        "−4",
        "'=1",
        '"=1"',
        "{=1+2}",
    ],
)
def test_reject_ambiguous_prefix_without_rewriting_or_publishing(value):
    rows = [[""] * 128 for _ in range(2)]
    rows[-1][-1] = value
    assert table_csv.issue(rows) == "DX2"
    output = BytesIO()
    with pytest.raises(ValueError, match=r"^Cell DX2\b"):
        table_csv.write(output, rows, Event())
    assert not output.getvalue() and rows[-1][-1] == value
    with pytest.raises(ValueError, match=r"^Cell DX2\b"):
        table_csv.verify(EXPECTED, rows, Event())


@pytest.mark.parametrize(
    "rows",
    [
        [["one", "row"]],
        [["a", "b"], ["c"]],
        [["a"] * 129] * 2,
        [["a", "b"]] * 257,
        [["a"] * 30] * 31,
        [["a", "b"], ["c", None]],
        [["a", "b"], ["c", "\x00"]],
        [["a", "b"], ["c", "\r\n"]],
        [["a", "b"], ["c", "_x000D_"]],
        [["a", "b"], ["c", "a" * 32768]],
    ],
)
def test_same_limits_as_excel(rows):
    with pytest.raises(ValueError):
        table_csv.issue(rows)
    with pytest.raises(ValueError):
        encode(rows)
    with pytest.raises(ValueError):
        table_csv.verify(EXPECTED, rows, Event())


def test_full_quote_expansion_at_the_exact_text_budget():
    rows = [['"' * 32767] * 3, ['"' * 32767, '"' * 4, ""]]
    data = encode(rows)
    assert len(data) == len(BOM_UTF8) + (128 * 1024 * 2) + 6 * 3 + 2
    rows[-1][-1] = "x"
    with pytest.raises(ValueError, match="C2.*128 KiB"):
        encode(rows)


@pytest.mark.parametrize(
    "data",
    [
        None,
        bytearray(EXPECTED),
        EXPECTED.decode(),
        b"",
        EXPECTED[3:],
        BOM_UTF8 + EXPECTED,
        EXPECTED.replace(b'"Ticket"', b"Ticket"),
        EXPECTED.replace(b'","', b'";"', 1),
        EXPECTED.replace(b'""yes""', b'"yes"'),
        EXPECTED.replace(b"\r\n", b"\n", 1),
        EXPECTED.replace(b"\r\n", b"\r", 1),
        EXPECTED.replace(b"One\nTwo", b"One\r\nTwo"),
        EXPECTED.replace(b"000023", b"23"),
        EXPECTED.replace(b"000023", b"=1+2"),
        EXPECTED.replace(b"000023", b"\xff"),
        EXPECTED.replace(b"000023", b"\0"),
        EXPECTED.replace(b'","Name"', b""),
        EXPECTED[:-2],
        EXPECTED[:-3],
        EXPECTED + b"\r\n",
        EXPECTED + b'"a","b","c","d"\r\n',
        EXPECTED + b"x" * 300_000,
    ],
    ids=[
        "none",
        "mutable",
        "str",
        "empty",
        "no-bom",
        "extra-bom",
        "unquoted",
        "semicolon",
        "quote",
        "lf",
        "cr",
        "internal-crlf",
        "leading-zero",
        "formula",
        "invalid-utf8",
        "nul",
        "missing-field",
        "unterminated-row",
        "unterminated-quote",
        "blank-row",
        "extra-row",
        "oversize",
    ],
)
def test_refuse_damaged_or_noncanonical_staging(data):
    with pytest.raises(ValueError, match="verification"):
        table_csv.verify(data, TABLE, Event())


def test_missing_quotes_from_writer_are_caught_before_output(monkeypatch):
    writer = csv.writer
    monkeypatch.setattr(
        csv, "writer", lambda stream, **_: writer(stream, quoting=csv.QUOTE_MINIMAL)
    )
    stream = BytesIO()
    with pytest.raises(ValueError, match="verification"):
        table_csv.write(stream, TABLE, Event())
    assert not stream.getvalue()


def test_cancel_before_output_after_successful_readback(monkeypatch):
    verify = table_csv.verify

    def stop_after_check(data, rows, cancel):
        verify(data, rows, cancel)
        cancel.set()

    monkeypatch.setattr(table_csv, "verify", stop_after_check)
    stream = BytesIO()
    with pytest.raises(InterruptedError):
        table_csv.write(stream, TABLE, Event())
    assert not stream.getvalue()


def test_cancel_during_rows_and_short_write():
    class Stop:
        checks = 0

        def is_set(self):
            self.checks += 1
            return self.checks >= 4

    class ShortWrite:
        def write(self, data):
            return len(data) - 1

    stream = BytesIO()
    with pytest.raises(InterruptedError):
        table_csv.write(stream, TABLE, Stop())
    assert not stream.getvalue()
    with pytest.raises(InterruptedError):
        table_csv.verify(EXPECTED, TABLE, Stop())
    with pytest.raises(OSError):
        table_csv.write(ShortWrite(), TABLE, Event())
