"""A missing leading decimal silently changes the magnitude without changing any digits."""

from contextlib import closing
from threading import Event
from xml.etree import ElementTree

import pymupdf as pdf
import pytest

from core.engine import Session
from core.export import execute
from core.translation import Translation, TranslationSession, available
from core.translation.glossary import validate


def simulated(monkeypatch, pair, source, target):
    """Stub only the pack transport. Exercise the normal client checks."""

    def reply(self, text, *, cancel):
        assert text == source
        return Translation(target, ("Pack warning",))

    monkeypatch.setattr(TranslationSession, "__init__", lambda self, pair: None)
    monkeypatch.setattr(TranslationSession, "_infer", reply)
    monkeypatch.setattr(TranslationSession, "close", lambda self: None)
    with TranslationSession(pair) as session:
        result = session.translate(source)
    assert "Pack warning" in result.warnings
    return result


def quantity_warning(warnings):
    assert any("quantity" in w.lower() and "original" in w.lower() for w in warnings)


@pytest.mark.parametrize(
    "pair,source,target",
    [
        ("en-es", "Use .25 kg of salt.", "Utilizar 25 kg de sal."),
        ("es-en", "Aumentar un ,7%.", "Increase by 7%."),
        ("en-es", "Set -.05 V.", "Fijar .05 V."),
        ("es-en", "Límite de 25 kg.", "Limit of .25 kg."),
        ("en-es", "From .5 to 5 kg.", "De 5 a .5 kg."),
    ],
)
def test_changed_magnitude_keeps_affected_line_only(monkeypatch, pair, source, target):
    before, after = ("Open", "Abrir") if pair == "en-es" else ("Abrir", "Open")
    result = simulated(
        monkeypatch,
        pair,
        f"{before}\r\n{source}\n{before}",
        f"{after}\r\n{target}\n{after}",
    )
    assert result.text == f"{after}\r\n{source}\n{after}"
    quantity_warning(result.warnings)


@pytest.mark.parametrize(
    "pair,source,target,expected",
    [
        ("en-es", "Use .25 kg of salt.", "Utilizar ,25 kg de sal.", "Utilizar .25 kg de sal."),
        ("es-en", "El total es ,05 USD.", "The total is .05 USD.", "The total is ,05 USD."),
    ],
)
def test_source_separator_restored_without_discarding_translation(
    monkeypatch, pair, source, target, expected
):
    result = simulated(monkeypatch, pair, source, target)
    assert result.text == expected
    assert any("punctuation" in w.lower() for w in result.warnings)
    unchanged = simulated(monkeypatch, pair, source, expected)
    assert unchanged == Translation(expected, ("Pack warning",))


@pytest.mark.parametrize(
    "source,target",
    [
        ("Use .25 kg", "Usar 25 kg"),
        ("Use .25 kg", "Usar ,25 kg"),
        ("Aumentar un ,7%", "Increase by 7%"),
        ("Set -.05 V", "Fijar .05 V"),
    ],
)
def test_glossary_must_keep_leading_decimals_exact(source, target):
    with pytest.raises(ValueError):
        validate([dict(source=source, target=target)])
    assert validate([dict(source=source, target=source)])


@pytest.mark.parametrize(
    "pair,control,danger,translated",
    [
        ("en-es", "The library is open today.", "Use .25 kg of salt.", "biblioteca"),
        ("es-en", "La casa está cerrada.", "El precio subió un ,7%.", "house"),
    ],
)
def test_installed_pack_pdf_review_matches_export(tmp_path, pair, control, danger, translated):
    if not available(pair):
        pytest.skip("Optional offline language pack missing")
    path, report = tmp_path / "Quantities.pdf", tmp_path / "Review.html"
    with pdf.open() as doc:
        page = doc.new_page(width=300, height=240)
        page.insert_text((24, 50), f"{control}\n{danger}", fontsize=12)
        doc.save(path)
    original = path.read_bytes()
    with closing(Session(path)) as session:
        state = session.state()
        selected = execute("translate", session, Event(), None, pair=pair, text=danger, index=0)
        assert selected["source"] == selected["translation"] == danger
        quantity_warning(selected["warnings"])
        review = execute("translate", session, Event(), None, pair=pair, text="", index=0)
        assert review["source"].splitlines() == [control, danger]
        first, second = review["translation"].splitlines()
        assert translated in first.lower() and second == danger
        quantity_warning(review["warnings"])
        result = execute(
            "bilingual",
            session,
            Event(),
            None,
            pair=pair,
            first=0,
            last=1,
            illustrated=pair == "en-es",
            path=str(report),
        )
        assert result["pages"] == 1 and session.state() == state
    assert path.read_bytes() == original
    html = report.read_text(encoding="utf-8")
    body = ElementTree.fromstring(html[html.index("<body>") : html.index("</html>")])
    (page,) = body.findall("section")
    assert [p.text for p in page.findall(".//p")] == [control, first, danger, second]
    assert [p.get("lang") for p in page.findall(".//p")] == pair.split("-") * 2
    assert tuple(a.text for a in page.findall(".//aside")) == review["warnings"]
