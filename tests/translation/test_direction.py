"""A warning must not reverse the requested pair or change reviewed terminology."""

import pytest

from benchmarks.language_direction import audit
from core.translation import available, export_html, translate_checked, translate_pages
from core.translation.direction import detect, direction_notes
from core.translation.glossary import Glossary
from core.translation.report import SourcePage

EN = "Please check the number on the report before you sign."
ES = "Por favor, revise el número del informe antes de firmar."


def test_synthetic_direction_regressions():
    results = audit(detect)
    assert results["errors"] == 0
    assert results["outcomes"]["correct_prediction"] >= 24


@pytest.mark.parametrize(
    "text", ["", "THE " * 10000, "1 bar 3.14 m", "una data", "x" * 200000 + EN]
)
def test_uncertain_source_yields_no_direction_warning(text):
    assert detect(text) is None
    assert not direction_notes(text, "es-en")


@pytest.mark.parametrize("pair,source,target", [("en-es", EN, ES), ("es-en", ES, EN)])
def test_review_hints_are_advisory(pair, source, target):
    assert not direction_notes(source.upper(), pair)
    assert "direction" in direction_notes(target, pair)[0]
    assert "both" in direction_notes(source + "\n" + target, pair)[0]


@pytest.mark.skipif(not available("en-es"), reason="Optional translation pack")
def test_checked_and_page_export_use_original_before_glossary(tmp_path):
    terms = Glossary([dict(source=ES, target=ES)])
    result = translate_checked(ES, "en-es", glossary=terms)
    assert result.text == ES
    note = direction_notes(ES, "en-es")[0]
    assert note in result.warnings
    pages = [SourcePage(1, ES, ("Check source",)), (2, EN), (3, EN + "\n" + ES)]
    results = list(translate_pages(pages, "en-es", glossary=terms))
    assert results[0].warnings[:2] == ("Check source", note)
    assert note not in results[1].warnings
    assert any("both" in w for w in results[2].warnings)
    output = tmp_path / "Review.html"
    assert export_html(output, results, "en-es") == 3
    assert output.read_text(encoding="utf8").count(note) == 1


@pytest.mark.skipif(not available("en-es"), reason="Optional translation pack")
def test_pdf_direction_fixture_review_and_all_exported_pages(tmp_path):
    from contextlib import closing
    from threading import Event

    from core.engine import Session
    from core.export import execute
    from tests.frozen_ocr import checksum, translation_fixture, verify_translation

    source = translation_fixture(tmp_path, stage=False, direction=True)
    before = checksum(source)
    target = tmp_path / "review.html"
    with closing(Session(source)) as session:
        state = session.state()
        result = execute(
            "translate", session, Event(), lambda *_: None, pair="en-es", index=0, text=None
        )
        assert "translation direction" in " ".join(result["warnings"])
        result = execute(
            "bilingual",
            session,
            Event(),
            lambda *_: None,
            pair="en-es",
            path=str(target),
            first=0,
            last=3,
            illustrated=False,
        )
        assert result["pages"] == 3
        verify_translation(target, direction=True)
        assert session.state() == state and not session.past
    assert checksum(source) == before


def test_shared_portuguese_vocabulary_is_not_spanish_evidence():
    assert detect("Para verificar o número da página, consulte o relatório.") is None
