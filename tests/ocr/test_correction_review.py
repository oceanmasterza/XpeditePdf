"""Independent checks against generated scans, PDFium, pypdf and recovery."""

from contextlib import closing
from threading import Event

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from core.engine import Session
from core.ocr import OcrError, overlay
from core.recovery import RecoveryError

from .targets import SAMPLES
from .test_range_review import ALTERNATE, audit, batch, edit, pair


def correct(session, index, *items):
    return edit(session, "correct_ocr", index, changes=[dict(word=n, text=t) for n, t in items])


def check_position(path, page_index, word):
    """Map extracted character bounds to the same rotated display as the UI."""
    with pdfium.PdfDocument(path) as doc:
        page = doc[page_index]
        bitmap = page.render(scale=2)
        converter = bitmap.get_posconv(page)
        textpage = page.get_textpage()
        token = word["text"]
        start = textpage.get_text_range().index(token)
        corners = []
        for pos in range(start, start + len(token)):
            left, bottom, right, top = textpage.get_charbox(pos)
            corners.extend([converter.to_bitmap(left, bottom), converter.to_bitmap(right, top)])
        x, y = zip(*corners)
        for lo, hi, samples in zip(word["rect"][:2], word["rect"][2:], [x, y]):
            assert lo - 1 <= min(samples) / 2 < max(samples) / 2 <= hi + 1
            assert (max(samples) - min(samples)) / 2 > (hi - lo) * 0.35


def test_correction_rect_matches_independent_rotated_cropped_display(tmp_path, monkeypatch):
    path = pair(tmp_path)
    with closing(Session(path)) as session:
        batch(session)
        monkeypatch.setattr(overlay, "recognize", lambda *_a, **_kw: pytest.fail("repeated OCR"))
        edit(session, "move", 0, target=1)
        uncorrected = session.ocr_words(1)["words"][2]
        correct(session, 1, (2, "8034"))
        assert session.ocr_words(1)["words"][2] == dict(uncorrected, text="8034", corrected=True)
        for angle in range(0, 360, 90):
            if angle:
                edit(session, "rotate", 1, angle=90)
            out = tmp_path / f"turn-{angle}.pdf"
            review, raster = session.ocr_preview(1, Event())
            assert review["words"] == session.ocr_words(1)["words"]
            assert (review["width"], review["height"]) == (raster.width, raster.height)
            session.save(out, Event())
            check_position(out, 1, review["words"][2])
            assert audit(out)[0][1] == " ".join(ALTERNATE)


def test_duplicate_delete_recover_and_correct_surviving_layer(tmp_path, monkeypatch):
    path = pair(tmp_path)
    source = path.read_bytes()
    first, second = audit(path)
    output = tmp_path / "survivors.pdf"
    with closing(Session(path)) as session:
        batch(session)
        monkeypatch.setattr(overlay, "recognize", lambda *_a, **_kw: pytest.fail("repeated OCR"))
        edit(session, "duplicate", 0)
        before = session.state()
        for index in (0, 1):
            rendered, _ = session.render(index, zoom=0.5)
            assert not rendered["reviewable"] and rendered["shared_layer"]
            with pytest.raises(ValueError):
                session.ocr_words(index)
            with pytest.raises(ValueError):
                correct(session, index, (2, "0000"))
        assert session.state() == before
        edit(session, "move", 1, target=2)
        edit(session, "delete", 0)
        rendered, _ = session.render(1, zoom=0.5)
        assert rendered["reviewable"] and not rendered["shared_layer"]
        assert session.ocr_words(1)["words"][2]["text"] == "7821"
        correct(session, 1, (2, "[<41>]"), (7, "€23.78"))
        correct(session, 0, (2, "9900"))
    with closing(Session(path)) as session:
        (record,) = session.journal.scan()
        session.recover(record["id"], Event())
        assert session.ocr_words(0)["words"][2]["text"] == "9900"
        edit(session, "undo", 0)
        assert session.ocr_words(0)["words"][2]["text"] == "1234"
        assert session.ocr_words(1)["words"][2]["text"] == "[<41>]"
        edit(session, "undo", 1)
        original = session.ocr_words(1)["words"]
        assert (original[2]["text"], original[7]["text"]) == ("7821", "250")
        assert not any(w["corrected"] for w in original)
        edit(session, "redo", 1)
        edit(session, "redo", 0)
        edit(session, "duplicate", 1)
        session.save(output, Event())
    a = " ".join(SAMPLES["eng"]).replace("7821", "[<41>]").replace("250", "€23.78")
    b = " ".join(ALTERNATE).replace("1234", "9900")
    assert audit(output) == [(second[0], b), (first[0], a), (first[0], a)]
    strict = PdfReader(output, strict=True)
    assert [" ".join(p.extract_text().split()) for p in strict.pages] == [b, a, a]
    assert path.read_bytes() == source and not list(tmp_path.rglob("*.dpapi"))
    with closing(Session(output)) as reopened:
        for index in range(3):
            with pytest.raises(ValueError):
                correct(reopened, index, (2, "1234"))
        assert not reopened.state()["dirty"]


def test_api_changes_and_review_snapshots_are_detached(tmp_path):
    with closing(Session(pair(tmp_path))) as session:
        edit(session, "ocr", 0, language="eng")
        submitted = [dict(word=2, text="0234")]
        edit(session, "correct_ocr", 0, changes=submitted)
        expected = session.ocr_words(0)
        snapshot = session.ocr_words(0)
        submitted[0]["text"] = "other"
        submitted.clear()
        snapshot["words"][2]["rect"][0] = -1000
        snapshot["words"][2]["text"] = "tampered"
        snapshot["words"].clear()
        assert session.ocr_words(0) == expected
        edit(session, "undo", 0)
        edit(session, "redo", 0)
        assert session.ocr_words(0) == expected
        assert session.doc[0].search_for("0234")


def test_invalid_late_correction_keeps_checkpoint_and_redo(tmp_path, monkeypatch):
    with closing(Session(pair(tmp_path))) as session:
        batch(session)
        correct(session, 1, (7, "900"))
        edit(session, "undo", 1)
        before = session.state()
        words = session.ocr_words(1)
        (journal,) = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        for change in [
            None,
            {"word": 2, "text": "new", "extra": True},
            {"word": 7, "text": "duplicate"},
            {"word": True, "text": "wrong"},
            {"word": -1, "text": "last"},
            {"word": len(words["words"]), "text": "overflow"},
            {"word": 2, "text": 1234},
            *[{"word": 2, "text": value} for value in ["1234", "", "a b", "a\nb", "№", "\u00ad"]],
        ]:
            with pytest.raises((ValueError, OcrError)):
                edit(session, "correct_ocr", 1, changes=[{"word": 7, "text": "888"}, change])
            assert session.state() == before and session.ocr_words(1) == words
            assert journal.read_bytes() == checkpoint

        def fail(*args, **kwargs):
            raise RecoveryError("Write failed")

        with monkeypatch.context() as patches:
            patches.setattr(session.journal, "write", fail)
            with pytest.raises(RecoveryError, match="Write failed"):
                correct(session, 1, (7, "888"))
        assert journal.read_bytes() == checkpoint and session.state() == before
        assert session.ocr_words(1) == words and session.doc[1].search_for("850")
        edit(session, "redo", 1)
        assert session.ocr_words(1)["words"][7]["text"] == "900"


def test_layer_identity_survives_reusing_the_same_page_index(tmp_path):
    path = pair(tmp_path)
    output = tmp_path / "independent.pdf"
    before = audit(path)
    with closing(Session(path)) as session:
        edit(session, "ocr", 0, language="eng")
        correct(session, 0, (2, "1345"))
        edit(session, "move", 0, target=1)
        assert batch(session, 0, 1)["ocr_report"]["recognized"] == [1]
        correct(session, 0, (2, "1345"))
        correct(session, 1, (2, "4513"))
        session.save(output, Event())
    assert audit(output) == [
        (before[1][0], " ".join(ALTERNATE).replace("1234", "1345")),
        (before[0][0], " ".join(SAMPLES["eng"]).replace("7821", "4513")),
    ]
