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
        (["--books", "--page-links", "--offline-help"], 2840),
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


@pytest.mark.parametrize(
    "mode,flag",
    [
        ("--tab-memory", "--memory"),
        ("--tab-scan", "--scan-memory"),
        ("--tab-portfolio", "--portfolio"),
        ("--tab-ocr-only", "--compare-environment"),
    ],
)
def test_tab_probes_only_accept_a_packaged_revision(mode, flag):
    from tests.private_desktop import workflow

    command, timeout = workflow([mode, "abc1234"])
    assert command == ["-m", "tests.frozen_tab_ocr", "--bundle", "dist/abc1234/XpeditePdf", flag]
    assert timeout >= 240
    for args in ([], ["../abc1234"], ["abc1234", "--bundle", "unknown"]):
        with pytest.raises(ValueError):
            workflow([mode, *args])


def test_measure_probe_only_accepts_a_packaged_revision():
    from tests.private_desktop import workflow

    command, timeout = workflow(["--measure-only", "abc1234"])
    assert command == ["-m", "tests.frozen_measurements", "abc1234"]
    assert timeout == 180
    assert workflow(["--dimensions-only", "abc1234"]) == (
        ["-m", "tests.frozen_measurements", "abc1234", "--dimensions"],
        420,
    )
    assert workflow(["--installed-dimensions", "abc1234"]) == (
        ["packaging/installer/review.py", "abc1234", "--dimensions"],
        1350,
    )
    assert workflow(["--installed-review", "abc1234"]) == (
        ["packaging/installer/review.py", "abc1234"],
        1100,
    )
    for args in ([], ["../abc1234"], ["abc1234", "--bundle", "unknown"]):
        with pytest.raises(ValueError):
            workflow(["--measure-only", *args])
        with pytest.raises(ValueError):
            workflow(["--installed-review", *args])
        for option in ("--dimensions-only", "--installed-dimensions"):
            with pytest.raises(ValueError):
                workflow([option, *args])


def test_help_probe_only_accepts_a_packaged_revision():
    from tests.private_desktop import workflow

    command, timeout = workflow(["--help-only", "abc1234"])
    assert command == ["-m", "tests.frozen_help", "--bundle", "dist/abc1234/XpeditePdf"]
    assert timeout == 120
    for args in ([], ["../abc1234"], ["abc1234", "--bundle", "unknown"]):
        with pytest.raises(ValueError):
            workflow(["--help-only", *args])


def test_link_probe_only_accepts_a_packaged_revision():
    from tests.private_desktop import workflow

    command, timeout = workflow(["--page-links-only", "abc1234"])
    assert command == [
        "-m",
        "tests.frozen_commands",
        "--bundle",
        "dist/abc1234/XpeditePdf",
        "--page-links",
    ]
    assert timeout == 250
    for args in ([], ["../abc1234"], ["abc1234", "--bundle", "unknown"]):
        with pytest.raises(ValueError):
            workflow(["--page-links-only", *args])


def test_form_probe_only_accepts_a_packaged_revision():
    from tests.private_desktop import workflow

    command, timeout = workflow(["--form-handoff-only", "abc1234"])
    assert command == [
        "-m",
        "tests.frozen_checkboxes",
        "--bundle",
        "dist/abc1234/XpeditePdf",
        "--radio",
        "--dropdown",
        "--text",
        "--handoff",
    ]
    assert timeout == 200
    assert workflow(["--editor-json-only", "abc1234"]) == (
        [*command, "--exchange", "--editor"],
        300,
    )
    assert workflow(["--form-json-only", "abc1234"]) == ([*command, "--exchange"], 300)
    for args in ([], ["../abc1234"], ["abc1234", "--bundle", "unknown"]):
        with pytest.raises(ValueError):
            workflow(["--form-handoff-only", *args])
        with pytest.raises(ValueError):
            workflow(["--form-json-only", *args])
        with pytest.raises(ValueError):
            workflow(["--editor-json-only", *args])


def test_typography_probe_requires_packaged_revision():
    from tests.private_desktop import workflow

    assert workflow(["--typography-only", "abc1234"]) == (
        ["-m", "tests.frozen_reflow", "--bundle", "dist/abc1234/XpeditePdf", "--typography"],
        480,
    )
    assert workflow(["--installed-typography", "abc1234"]) == (
        ["packaging/installer/review.py", "abc1234", "--typography"],
        650,
    )
    for option in ("--typography-only", "--installed-typography"):
        for args in ([], ["../abc1234"], ["abc1234", "--bundle", "other"]):
            with pytest.raises(ValueError):
                workflow([option, *args])
