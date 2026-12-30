"""Check running text across the edit journal and recovery split."""

from contextlib import closing
from threading import Event

import pytest

from core.engine import Session
from core.number_options import check_history, label, validate
from core.recovery import _ops
from tests.test_append import edit
from tests.test_number_history import RECORD

TITLE = dict(
    kind="number_pages",
    page=0,
    first=1,
    last=3,
    template="Site {page} / {pages}",
    position="top-left",
)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        " ",
        "\n",
        "A" * 57,
        "A\x7f",
        "Caf\xe9",
        "{pa{page}ges}",
        "{x}",
        "{{page}}",
        "{pages",
        "}",
        None,
        4,
    ],
)
def test_refuse_bad_templates(bad):
    op = dict(TITLE, template=bad)
    with pytest.raises(ValueError):
        _ops([op], decode=True)
    with pytest.raises(ValueError):
        _ops([op], decode=False)


def test_range_templates_do_not_change_number_semantics():
    assert label(TITLE, 1, 12) == "Site 2 / 12"
    assert label(dict(TITLE, template="{pages} {page} {page}"), 2, 12) == "12 3 3"
    with pytest.raises(ValueError):
        label(TITLE, 1, 2)
    with pytest.raises(ValueError):
        validate(dict(TITLE, start=0))
    with pytest.raises(ValueError):
        validate(dict(RECORD, template="Title"))
    assert check_history([{"kind": "rotate"}, TITLE, RECORD]) == 5
    assert check_history([dict(TITLE, first=0, last=1), TITLE]) == 3
    with pytest.raises(ValueError):
        check_history([TITLE, dict(TITLE, position="top-right")])
    with pytest.raises(ValueError):
        check_history([RECORD, dict(RECORD, position="top-left")])
    with pytest.raises(ValueError):
        check_history([TITLE, {"kind": "reverse"}])


def test_recover_header_number_and_redo(source, tmp_path):
    before = source.read_bytes()
    with closing(Session(source)) as live:
        edit(live, "reverse", first=0, last=2)
        for row in (TITLE, RECORD):
            edit(
                live, "number_pages", **{k: v for k, v in row.items() if k not in {"kind", "page"}}
            )

    with closing(Session(source)) as fresh:
        (entry,) = fresh.journal.scan()
        fresh.recover(entry["id"], Event())
        assert not fresh.state()["redo"]
        assert "P-99" in fresh.doc[1].get_text()
        edit(fresh, "undo")
        assert "Site 2 / 3" in fresh.doc[1].get_text() and "P-99" not in fresh.doc[1].get_text()
        edit(fresh, "redo")
        assert "P-99" in fresh.doc[1].get_text()
        assert "Site" not in fresh.doc[0].get_text()
        fresh.save(tmp_path / "With margins.pdf", Event())
    assert source.read_bytes() == before


def test_cancel_second_edge_preserves_journal(session, tmp_path):
    edit(session, "number_pages", first=0, last=3, template="Review", position="top-left")
    current = session.state()
    (journal,) = tmp_path.rglob("*.dpapi")
    before = journal.read_bytes()
    cancel = Event()

    def stop(done, total):
        assert total == 6
        if done == total:
            cancel.set()

    with pytest.raises(InterruptedError):
        session.edit(
            "number_pages",
            0,
            cancel,
            stop,
            first=0,
            last=3,
            template="Footer",
            position="bottom-right",
        )
    assert session.state() == current
    assert journal.read_bytes() == before
    for page in session.doc:
        assert "Review" in page.get_text() and "Footer" not in page.get_text()
