"""The independent handoff oracle must also reject deliberately damaged copies."""

import os
from contextlib import closing
from threading import Event

import pytest

from core.engine import Session
from tests import frozen_handoff as proof


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI and journal leases")
def test_handoff_history_and_verifier(tmp_path):
    source = proof.generate(tmp_path)
    output = tmp_path / "Marked.pdf"
    original = source.read_bytes()
    reference = proof.snapshot(source, edited=False)
    event = Event()

    def progress(*args):
        pass

    with proof.lock_source(source), closing(Session(source)) as session:
        match = session.find(1, "Orchid", 1, event, progress)
        rects = match["hits"]
        assert match["index"] == 1 and len(rects) == 1 and proof.near(rects[0], proof.SELECTION)
        words = session.render(1, 1.6)[0]["words"]
        assert [w[4] for w in words if w[:4] == rects[0]] == ["Orchid"]
        assert session.text_info(1, rects, event)["text"] == "Orchid"
        session.edit("highlight", 1, event, progress, rects=rects)
        initial = proof.checkpoint(source, False)
        with pytest.raises(ValueError) as error:
            session.text_info(1, rects, event)
        assert str(error.value) == proof.COVERED
        assert initial == proof.checkpoint(source, False)
        result = {}
        for action, direction in (("rotate", 90), ("undo", 0), ("redo", 90)):
            session.edit(
                action, 1, event, progress, **({"angle": 90} if action == "rotate" else {})
            )
            assert session.doc[1].rotation == direction
            result[action] = proof.checkpoint(source, bool(direction))
        assert result["undo"]["history_sha256"] == initial["history_sha256"]
        assert result["redo"]["history_sha256"] == result["rotate"]["history_sha256"]
        assert not session.save(output, event)["dirty"]
    assert not list((tmp_path / "PDFToRuleThemAll/Recovery").iterdir())
    proof.verify_copy(output, reference)
    with closing(Session(output)) as reopened:
        match = reopened.find(1, "Orchid", 1, event, progress)
        assert match["index"] == 1 and len(match["hits"]) == 1
        assert reopened.doc[1].rotation == 90
        assert [
            w[4] for w in reopened.render(1, 4 / 3)[0]["words"] if w[:4] == match["hits"][0]
        ] == ["Orchid"]
    expected = {
        "rotation": "Page geometry or rotation",
        "missing": "Unexpected annotation count",
        "misplaced": "Wrong word, parent or highlight appearance",
        "invisible": "Highlight is invisible",
        "unrelated": "Underlying artwork or glyphs changed",
    }
    for defect in expected:
        bad = tmp_path / (defect + ".pdf")
        with proof.pdf.open(output) as doc:
            page = doc[1]
            mark = page.first_annot
            if defect == "rotation":
                page.set_rotation(270)
            elif defect == "missing":
                page.delete_annot(mark)
            elif defect == "misplaced":
                doc.xref_set_key(mark.xref, "QuadPoints", "[35 100 85 100 35 90 85 90]")
            elif defect == "invisible":
                mark.set_flags(proof.pdf.PDF_ANNOT_IS_HIDDEN)
            else:
                doc[2].draw_rect((54, 65, 86, 81), fill=(1, 0, 0))
            doc.save(bad)
        with pytest.raises(RuntimeError, match=expected[defect]):
            proof.verify_copy(bad, reference)
    assert source.read_bytes() == original
