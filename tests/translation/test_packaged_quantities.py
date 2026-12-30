"""Check the packaged workflow's fixture and verifier without launching a window."""

from contextlib import closing
from threading import Event
from xml.etree import ElementTree

import pytest

from core.engine import Session
from core.export import execute
from core.translation import available
from tests.frozen_ocr import (
    QUANTITY_LINE,
    TRANSLATION_PAGES,
    translation_fixture,
    verify_translation,
)


def test_quantity_workflow_with_pinned_pack(tmp_path):
    if not available("en-es"):
        pytest.skip("Optional offline language pack missing")
    source = translation_fixture(tmp_path, stage=False, quantities=True)
    original = source.read_bytes()
    report = tmp_path / "Bilingual.html"
    with closing(Session(source)) as session:
        review = execute("translate", session, Event(), None, pair="en-es", text="", index=0)
        for key in ("source", "translation"):
            assert review[key].splitlines()[1:] == [QUANTITY_LINE]
        assert "biblioteca" in review["translation"].splitlines()[0].lower()
        assert any("quantity" in item.lower() for item in review["warnings"])
        execute(
            "bilingual",
            session,
            Event(),
            None,
            pair="en-es",
            first=0,
            last=3,
            illustrated=False,
            path=str(report),
        )
    assert source.read_bytes() == original
    verify_translation(report, quantities=True)


def test_quantity_verifier_rejects_corrupt_reports_without_pack(tmp_path):
    report = tmp_path / "Bilingual.html"
    body = ElementTree.Element("body")
    for number, (source, words) in enumerate(TRANSLATION_PAGES, 1):
        section = ElementTree.SubElement(body, "section")
        ElementTree.SubElement(section, "h2").text = f"Page {number}"
        for label in ("English", "Spanish"):
            ElementTree.SubElement(section, "b").text = label
        ElementTree.SubElement(section, "p", lang="en").text = source
        ElementTree.SubElement(section, "p", lang="es").text = " ".join((*words, source))
        if number == 1:
            for lang in ("en", "es"):
                ElementTree.SubElement(section, "p", lang=lang).text = QUANTITY_LINE
            ElementTree.SubElement(section, "aside").text = "Quantity changed. Original retained."
    html = ElementTree.tostring(body, encoding="unicode") + "</html>"
    report.write_text(html, encoding="utf8")
    verify_translation(report, quantities=True)
    page = body.find("section")
    for warning in page.findall(".//aside"):
        warning.text = "Review the translation."
    report.write_text(ElementTree.tostring(body, encoding="unicode") + "</html>", encoding="utf8")
    with pytest.raises(ValueError, match="quantity warning"):
        verify_translation(report, quantities=True)
    report.write_text(html.replace('lang="es">Use .25', 'lang="es">Use 25'), encoding="utf8")
    with pytest.raises(ValueError, match="leading decimal"):
        verify_translation(report, quantities=True)
