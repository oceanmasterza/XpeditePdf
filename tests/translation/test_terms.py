"""Literal glossary matching and model boundaries without needing the offline pack."""

import json
import random
from threading import Event
from xml.etree import ElementTree

import pytest

from core.translation.client import Translation
from core.translation.glossary import Glossary, keep_fields, read_file
from core.translation.report import TranslatedPage, export_html


def phrases(*items):
    return Glossary([dict(source=key, target=value) for key, value in items])


class Model:
    def __init__(self, transform=str):
        self.requests = []
        self.transform = transform

    def translate(self, text, *, cancel):
        self.requests.append(text)
        return Translation(self.transform(text), ("Model warning",))


def test_single_inference_request_preserves_tabs_breaks_and_no_recursion():
    glossary = phrases(("Read", "Leer"), ("Read it.", "Léalo."), ("Leer", "Archivo"))
    model = Model(str.upper)
    text = "Read it.\r\n\t\tRead this,\tLeer! Read it.\fRead"
    result = glossary.translate(model, text)
    assert model.requests == ["\t\r\n\t\t\t this,\t\t! \t\f\t"]
    assert result.text == "Léalo.\r\n\t\tLeer THIS,\tArchivo! Léalo.\fLeer"
    assert result.warnings[0] == "Model warning"
    assert "5 glossary matches" in result.warnings[1]


@pytest.mark.parametrize(
    "source, target",
    [
        ("Limit ≥ 10 kg", "Límite ≤ 10 kg"),
        ("Read 45°", "Leer 45"),
        ("Margin 2 ± 1", "Margen 2 + 1"),
        ("Budget $25", "Presupuesto €25"),
        ("30 Hz", "30 kHz"),
        ("Dose 2 µg", "Dosis 2 pg"),
        ("10 kg / m²", "10 kg / m³"),
        ("https://example.org/AB", "https://ejemplo.org/AB"),
    ],
)
def test_reject_changed_measurements_or_symbols(source, target):
    with pytest.raises(ValueError):
        phrases((source, target))


def test_reserved_measurements_stop_at_field_boundaries():
    glossary = phrases(("L", "litro"), ("Hello", "Hola"), ("m", "metro"), ("Hz", "hercio"))
    text = "12\nL\t12\tL    30 L    12 kg / Hello 3 kg/m 4 m, m. 30 Hz"
    assert glossary.translate(Model(), text).text == (
        "12\nlitro\t12\tlitro    30 L    12 kg / Hola 3 kg/m 4 m, metro. 30 Hz"
    )


def test_address_handling_overlaps_numbers_without_splitting_or_reordering():
    model = Model(str.upper)
    text = "visit https://example.org/3kg/m?q=r or www.Name.org/Hi\temail you@example.com 3 kg / m."
    result = keep_fields(model.translate, text, Event())
    assert model.requests == ["visit \t or \t\temail \t \t."]
    assert (
        result.text
        == "VISIT https://example.org/3kg/m?q=r OR www.Name.org/Hi\tEMAIL you@example.com 3 kg / m."
    )
    assert "unchanged" in result.warnings[-1]


def test_ancestor_after_unrelated_predecessor_and_longer_nonword_match():
    glossary = phrases(
        ("The", "El"),
        ("The red", "El rojo"),
        ("The red cap", "La gorra"),
        ("The red car", "El coche"),
        ("The red car lot", "El solar"),
        ("The red cat", "El gato"),
        ("The red cape", "La capa"),
    )
    original = "The red car lot. The red cars. The red fig. The sun. The red car lotter."
    assert glossary.translate(Model(), original).text == (
        "El solar. El rojo cars. El rojo fig. El sun. El coche lotter."
    )


def test_index_matches_exhaustive_longest_prefix():
    rng = random.Random(6)
    options = ["The", "A", "á", "field", "of", "oil", "a", "apple", "deck", "book"]

    def phrase():
        return " ".join(["The", *rng.choices(options, k=rng.randrange(7))])

    keys = {phrase() for _ in range(1500)}
    glossary = phrases(*((key, key) for key in keys))
    for _ in range(200):
        text = phrase()
        found = next(glossary._matches(text, None))
        expected = max((x for x in keys if (text + " ").startswith(x + " ")), key=len)
        assert found == (0, len(expected), expected)


def test_cancellation_before_batch_and_on_reply():
    stop = Event()
    glossary = phrases(("Line", "Línea"))

    def cancel(text):
        stop.set()
        return text

    model = Model(cancel)
    for _ in range(2):
        with pytest.raises(InterruptedError):
            glossary.translate(model, "Line one", cancel=stop)
    assert len(model.requests) == 1


@pytest.mark.parametrize("after", ["9\t", "2", "2\n", "2\t\t", "2 $ \t"])
def test_assembly_rejects_boundary_or_number_changes(after):
    with pytest.raises(ValueError):
        phrases(("red", "rojo")).translate(Model(lambda _: after), "2 red")


def test_plain_markup_in_approved_phrase_is_escaped_in_review(tmp_path):
    source = "<i>West</i>"
    target = "<b>Oeste</b>"
    result = phrases((source, target)).translate(Model(), source)
    path = tmp_path / "Review.html"
    export_html(path, [TranslatedPage(1, source, result.text, result.warnings)])
    html = path.read_text(encoding="utf-8")
    assert "<b>Oeste" not in html and "&lt;b&gt;Oeste&lt;/b&gt;" in html
    body = ElementTree.fromstring(html[html.index("<body>") : html.index("</html>")])
    assert [p.text for p in body.findall(".//section//p")] == [source, target]


@pytest.mark.parametrize("version", [True, 1.0, "1", [], None])
def test_schema_version_is_exactly_an_integer(tmp_path, version):
    path = tmp_path / "Glossary.json"
    path.write_text(json.dumps(dict(version=version, pair="en-es", entries=[])), encoding="utf-8")
    with pytest.raises(ValueError):
        read_file(path, "en-es")
