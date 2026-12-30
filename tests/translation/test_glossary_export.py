"""Approved terms in offline selection translation and both bilingual report modes."""

import json
from contextlib import closing
from threading import Event
from xml.etree import ElementTree

import pymupdf as pdf
import pytest

from core.engine import Session
from core.export import execute
from core.translation import TranslationSession, available, glossary
from core.translation.glossary import read_file, validate, write_file
from tests.translation.test_illustrated import Review, read_png

english = pytest.mark.skipif(not available("en-es"), reason="Optional English-Spanish pack")
spanish = pytest.mark.skipif(not available("es-en"), reason="Optional Spanish-English pack")
APPROVED = 'Archívelo & anote "revisado".'


def term(source, target):
    return dict(source=source, target=target)


@pytest.mark.parametrize("pair,other", [("en-es", "es-en"), ("es-en", "en-es")])
def test_named_file_is_detached_directional_utf8_and_never_overwritten(tmp_path, pair, other):
    a, b = "File it.", "Archívelo."
    entries = [term(a, b) if pair == "en-es" else term(b, a), term("HELIO", "HELIO")]
    approved = validate(entries)
    assert approved == entries and approved is not entries
    entries[0]["source"] = "Changed"
    assert approved[0]["source"] != "Changed"
    path = tmp_path / "Glosario de revisión.json"
    write_file(path, pair, approved)
    raw = path.read_bytes()
    assert json.loads(raw.decode("utf-8")) == dict(version=1, pair=pair, entries=approved)
    assert read_file(path, pair) == approved
    with pytest.raises(ValueError):
        read_file(path, other)
    with pytest.raises(FileExistsError):
        write_file(path, other, [term("HELIO", "HELIO")])
    assert path.read_bytes() == raw and list(tmp_path.iterdir()) == [path]


def test_glossary_publication_loses_a_filename_race_safely(tmp_path, monkeypatch):
    path = tmp_path / "Terms.json"
    publish = glossary.publish_text

    def late_arrival(destination, verify):
        def compete():
            verify()
            with path.open("xb") as stream:
                stream.write(b"Another document")

        return publish(destination, compete)

    monkeypatch.setattr(glossary, "publish_text", late_arrival)
    with pytest.raises(FileExistsError):
        write_file(path, "en-es", [term("File it.", "Archívelo.")])
    assert path.read_bytes() == b"Another document" and list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    "entry",
    [
        b'{"source":"File","target":"Uno","target":"Dos"}',
        b'{"source":"File","target":"\xff"}',
        b'{"source":"Use 12 kg","target":"Use 12 g"}',
    ],
)
def test_import_refuses_ambiguous_or_corrupt_approved_text(tmp_path, entry):
    path = tmp_path / "Imported.json"
    raw = b'{"version":1,"pair":"en-es","entries":[' + entry + b"]}"
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        read_file(path, "en-es")
    assert path.read_bytes() == raw


@pytest.mark.parametrize(
    "entries",
    [
        [term("One", "Uno"), term("One", "Una")],
        [term("", "Vacío")],
        [term("File it.", "Archívelo. ")],
        [term("File  it.", "Archívelo.")],
        [term("A\tB", "C")],
        [term("A", "B\nC")],
        [term("A", 1)],
        [term("Order AZ-1203", "Pedido AB-1203")],
        [term("Use 12 kg", "Use 12 g")],
        [term("Use 12 kg", "Use 21 kg")],
    ],
)
def test_invalid_entries_never_published(tmp_path, entries):
    with pytest.raises(ValueError):
        validate(entries)
    with pytest.raises(ValueError):
        write_file(tmp_path / "Invalid.json", "en-es", entries)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("action", ["translate", "bilingual"])
def test_invalid_term_refused_before_inference(session, tmp_path, action, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Invalid glossary reached the model")

    monkeypatch.setattr(TranslationSession, "__init__", unexpected)
    before, state = set(tmp_path.iterdir()), session.state()
    options = (
        dict(text="Use 12 kg", index=0)
        if action == "translate"
        else dict(first=0, last=1, path=tmp_path / "Review.html", illustrated=True)
    )
    with pytest.raises(ValueError):
        execute(
            action,
            session,
            Event(),
            None,
            pair="en-es",
            glossary=[term("Use 12 kg", "Use 12 g")],
            **options,
        )
    assert session.state() == state and set(tmp_path.iterdir()) == before


def translate(session, text, pair, **options):
    result = execute("translate", session, Event(), None, text=text, index=0, pair=pair, **options)
    assert result["source"] == text
    return result["translation"]


@english
def test_exact_names_longest_phrase_and_preserved_identifiers(session):
    terms = [
        term("HELIO", "HELIO"),
        term("FIELD", "CAMPAÑA"),
        term("FIELD SERVICES", "SERVICIOS DE CAMPO"),
        term("File", "Carpeta"),
        term("File it.", "Archívelo."),
        term("SOLAR", "NÉBULA"),
        term("kg", "kilogramos"),
    ]
    source = (
        "HELIO    /  FIELD SERVICES\nFile it.\n"
        "SOLAR    /  SOLAR-27    /  SOLARIS    /  Solar\n"
        "12.75 kg    /  2026-07-14\nThe library has 125 books.\r\n"
        "HELIO\tFile it.\t\t12.75 kg\tSOLAR-27"
    )
    translated = translate(session, source, "en-es", glossary=terms)
    lines = translated.splitlines()
    assert lines[:2] == ["HELIO    /  SERVICIOS DE CAMPO", "Archívelo."]
    assert len(lines) == 6 and lines[2].count("NÉBULA") == 1 and "SOLAR-27" in lines[2]
    assert lines[3] == "12.75 kg    /  2026-07-14"
    assert "biblioteca" in lines[4].lower() and "125" in lines[4]
    assert translated.endswith("\r\nHELIO\tArchívelo.\t\t12.75 kg\tSOLAR-27")


@english
def test_units_and_addresses_survive_default_unmatched_and_matched_translation(session):
    protected = "3 kg/m\t3 kg / m\tHELIO@example.org\thttps://example.org/HELIO"
    text = (
        "HELIO\u0301 and HELIO’s reports by Helio.\n"
        "HELIO-27, AZ_222, 12.75 kg, 4 mg/L, 10 km/h, -4.2 m and 2026-07-14.\n" + protected
    )
    terms = [term("HELIO", "MARCASOLAR"), term("m", "metres")]
    terms.extend(term(word, "Otra") for word in ("AZ", "kg", "L", "km", "h"))

    def review(**extra):
        return execute(
            "translate", session, Event(), None, pair="en-es", index=0, text=text, **extra
        )

    native = review()
    assert native["translation"].endswith(protected)
    assert review(glossary=terms) == native
    for value in ("HELIO-27", "AZ_222", "12.75 kg", "4 mg/L", "10 km/h", "-4.2 m", "2026-07-14"):
        assert value in native["translation"]
    # A single approved change next to all four protected fields.
    mixed = translate(session, "HELIO\t" + protected, "en-es", glossary=terms)
    assert mixed == "MARCASOLAR\t" + protected


@spanish
def test_reverse_pair_in_selection(session, tmp_path):
    path = tmp_path / "Reverse.json"
    write_file(path, "es-en", [term("Archívelo.", "File it.")])
    source = "Archívelo.\nEl hombre lee un libro en la biblioteca."
    lines = translate(session, source, "es-en", glossary=read_file(path, "es-en")).splitlines()
    assert lines[0] == "File it."
    assert "book" in lines[1] and "library" in lines[1]


@english
@pytest.mark.parametrize("illustrated", [False, True])
def test_report_applies_only_requested_terms_and_preserves_printed_page(tmp_path, illustrated):
    path, out = tmp_path / "Review.pdf", tmp_path / "Review.html"
    texts = ["Outside range", "File it.", "The library has 125 books."]
    with pdf.open() as document:
        for index, text in enumerate(texts):
            page = document.new_page(width=300, height=120)
            page.insert_text((15, 36), text)
            page.draw_rect((20, 60, 45 + index * 30, 82), fill=(0, 0.5, 0.8))
        document.save(path)
    original = path.read_bytes()
    terms = [term("File it.", APPROVED), term("Outside range", "Unpublished entry")]
    progress = []

    def observe(done, total):
        progress.append((done, total))
        if done == 1:
            # An edit to the caller's list must not change an in-progress export.
            terms[1].update(term(texts[2], "Unpublished entry 125"))

    options = dict(illustrated=True) if illustrated else {}
    with closing(Session(path)) as session:
        state = session.state()
        result = execute(
            "bilingual",
            session,
            Event(),
            observe,
            pair="en-es",
            first=1,
            last=3,
            path=out,
            glossary=terms,
            **options,
        )
        assert result["pages"] == 2 and progress == [(1, 2), (2, 2)]
        assert state == session.state()
        # The approved target is scoped to one request, never a persistent override.
        if not illustrated:
            assert APPROVED not in translate(session, "File it.", "en-es")
    assert path.read_bytes() == original
    html = out.read_text(encoding="utf-8")
    assert "Outside range" not in html and "Unpublished entry" not in html
    body = ElementTree.fromstring(html[html.index("<body>") :].strip().removesuffix("</html>"))
    first, second = body.findall("section")
    assert [s.findtext("h2") for s in (first, second)] == ["Page 2", "Page 3"]
    assert "Archívelo &amp; anote &quot;revisado&quot;." in html
    paragraphs = first.findall(".//p")
    assert [p.get("lang") for p in paragraphs] == ["en", "es"]
    assert all(len(p) == 0 for p in paragraphs)
    assert [p.text for p in paragraphs] == [texts[1], APPROVED]
    english_text, spanish_text = [p.text for p in second.findall(".//p")]
    assert (
        english_text == texts[2] and "biblioteca" in spanish_text.lower() and "125" in spanish_text
    )
    sections = Review(out, illustrated=illustrated).sections
    if illustrated:
        with pdf.open(path) as reference:
            for n, section in enumerate(sections, 2):
                with read_png(section, n, (600, 240)) as image:
                    assert image.tobytes() == reference[n - 1].get_pixmap(dpi=144).samples
