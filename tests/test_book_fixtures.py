"""Run the two packaged book fixture checks without launching the Windows desktop."""

from contextlib import closing
from threading import Event

import pytest

from core import creation, export
from core.engine import Session
from tests.frozen_ocr import make_document, verify_document


@pytest.mark.parametrize("fmt", ["epub", "html"])
def test_packaged_book_fixture(tmp_path, fmt):
    source = tmp_path / f"Document.{fmt}"
    created = tmp_path / "Document.pdf"
    target = tmp_path / f"Roundtrip.{fmt}"
    make_document(source)
    original = source.read_bytes()

    def progress(*_):
        pass

    creation.create(created, Event(), progress, **{fmt: source})
    before = created.read_bytes()
    with closing(Session(created)) as session:
        export.execute("export", session, Event(), progress, fmt=fmt, first=0, last=2, path=target)
    assert source.read_bytes() == original and created.read_bytes() == before
    verify_document(tmp_path, fmt)


@pytest.mark.parametrize(
    ("flags", "seconds"),
    [
        (["--pptx"], 1500),
        (["--odp"], 1620),
        (["--opendocument"], 1860),
        (["--books"], 2100),
        (["--books", "--opendocument"], 2100),
        (["--books", "--page-links"], 2600),
    ],
)
def test_extended_package_time_budget(flags, seconds):
    from tests.private_desktop import workflow

    args = ["--checkpoint", "a85c1cb", *flags]
    assert workflow(["--workflows", *args]) == (
        ["packaging/installer/workflows.py", *args],
        seconds,
    )
    with pytest.raises(ValueError, match="checkpoint"):
        workflow(["--workflows", *flags])


def test_reader_timing_only_accepts_a_revision():
    from tests.private_desktop import workflow

    command, timeout = workflow(["--reader-startup", "8f0981a"])
    assert command[:4] == ["-m", "benchmarks.startup", "--private-build", "8f0981a"]
    assert timeout > 30
    for args in ([], ["../8f0981a"], ["8f0981a", "--bundle", "unknown"]):
        with pytest.raises(ValueError):
            workflow(["--reader-startup", *args])
