"""Synthetic offline tests. Install the optional pack to run inference cases."""

import sys
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from threading import Event, Timer

import pytest

from core.translation import (
    PAIRS,
    TranslatedPage,
    TranslationError,
    TranslationSession,
    available,
    export_html,
    translate,
    translate_checked,
    translate_pages,
)
from core.translation.client import _TEXT_DIGESTS, _verify_pack
from tools.translation.worker import checked

requires_pack = pytest.mark.skipif(
    not all(available(pair) for pair in PAIRS),
    reason="Optional en-es and es-en pack missing",
)


def test_tampered_worker_rejected_before_execution(tmp_path):
    (tmp_path / "worker.py").write_text('print("unexpected")')
    with pytest.raises(TranslationError, match="changed"):
        _verify_pack(tmp_path)


def test_installer_matches_client_integrity_pins():
    setup = Path(__file__).resolve().parents[2] / "tools" / "translation"
    for name, expected in _TEXT_DIGESTS.items():
        contents = (setup / name).read_bytes().replace(b"\r\n", b"\n")
        assert sha256(contents).hexdigest() == expected, name


def test_missing_pack_and_unsupported_pair(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert not available()
    assert not available("../invalid")
    with pytest.raises(TranslationError, match="Install"):
        translate("Hello")
    with pytest.raises(ValueError, match="en-es"):
        translate("Hello", "../invalid")


@pytest.mark.parametrize(
    ("source", "candidate"),
    [
        ("Item A-12", "Artículo B-12"),
        ("12 kg of flour", "12 g de harina"),
        ("The balance is -45.30.", "El saldo es 45,30."),
        ("We bought 21 bags.", "Compramos 12 bolsas."),
        ("Check boxes 12 and 47", "Marcar las casillas 47 y 12"),
        ("Hello", "Hola <unk>"),
        ("Hello", ""),
    ],
)
def test_retains_original_on_unsafe_output(source, candidate):
    warnings = set()
    assert checked(source, candidate, warnings) == source
    assert warnings


def test_restores_group_and_decimal_marks():
    warnings = set()
    result = checked("Cost 1,290.45 USD", "Costo 1.290,45 USD", warnings)
    assert result == "Costo 1,290.45 USD"
    assert warnings


class ReadBack(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.content = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)

    def handle_data(self, data):
        self.content.append(data)


def test_report_escapes_untrusted_content_and_refuses_overwrite(tmp_path):
    destination = tmp_path / "review.html"
    page = TranslatedPage(
        7, '<img src="//example.org/">', "Hola <script>alert(1)</script>", ("<&>",)
    )
    assert export_html(destination, [page]) == 1
    parser = ReadBack()
    parser.feed(destination.read_text(encoding="utf-8"))
    assert "img" not in parser.tags and "script" not in parser.tags
    assert {page.source, page.text, page.warnings[0]} <= set(parser.content)
    before = destination.read_bytes()
    with pytest.raises(FileExistsError):
        export_html(destination, [])
    assert destination.read_bytes() == before
    with pytest.raises(ValueError, match="HTML"):
        export_html(destination.with_suffix(".pdf"), [page])


def test_report_cleanup_on_interruption(tmp_path):
    destination = tmp_path / "incomplete.html"
    event = Event()

    def interrupt():
        yield TranslatedPage(1, "Hello", "Hola", ())
        event.set()

    with pytest.raises(InterruptedError):
        export_html(destination, interrupt(), cancel=event)
    assert not list(tmp_path.iterdir())
    with pytest.raises(ValueError, match="one page"):
        export_html(destination, [])
    assert not list(tmp_path.iterdir())


@requires_pack
def test_translate_numbers_mixed_scripts_and_reuse():
    with TranslationSession() as worker:
        source = (
            "  We received 12.75 kg of flour on 2026-07-14.\r\n"
            "The invoice number is AZ-1203. The total is 1,275.60 dollars.\n"
            "日本語\t42%"
        )
        reply = worker.translate(source)
        assert reply.text.startswith("  ")
        assert "harina" in reply.text and "factura" in reply.text
        assert "12.75 kg" in reply.text and "2026-07-14" in reply.text
        assert "AZ-1203" in reply.text and "1,275.60" in reply.text
        assert "\r\n" in reply.text and "\n日本語\t42%" in reply.text
        assert any("script" in item for item in reply.warnings)
        assert "mundo" in worker.translate("Hello world.").text.casefold()
        assert worker.translate(" \n\t").text == " \n\t"
        worker.cancel()
        with pytest.raises(TranslationError, match="cancelled"):
            worker.translate("Already cancelled.")


@requires_pack
def test_es_en_and_working_directory_isolation(tmp_path, monkeypatch):
    marker = "raise RuntimeError('unexpected current directory import')"
    (tmp_path / "ctranslate2.py").write_text(marker)
    (tmp_path / "sentencepiece.py").write_text(marker)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    result = translate_checked("El hombre lee un libro en la biblioteca.", "es-en")
    assert "book" in result.text and "library" in result.text


@requires_pack
def test_multipage_pdf_range_whole_and_original(session, source, tmp_path):
    before = source.read_bytes()
    signals = []

    def extract(numbers):
        for number in numbers:
            yield number, session.doc[number - 1].get_text()

    subset = list(translate_pages(extract([2, 3])))
    assert [page.number for page in subset] == [2, 3]
    assert all("biblioteca" in page.text.lower() for page in subset)
    pages = translate_pages(
        extract(range(1, 4)),
        total=3,
        progress=lambda *signal: signals.append(signal),
    )
    destination = tmp_path / "bilingual.html"
    assert export_html(destination, pages) == 3
    parser = ReadBack()
    parser.feed(destination.read_text(encoding="utf-8"))
    assert parser.tags.count("section") == 3
    assert parser.content.count("The library is open today.") == 3
    assert sum("biblioteca" in item.lower() for item in parser.content) == 3
    assert signals == [(1, 3), (2, 3), (3, 3)]
    assert source.read_bytes() == before


@requires_pack
def test_empty_scan_and_cancel_inference(tmp_path):
    blank = list(translate_pages([(1, "")]))
    assert blank[0].text == "" and "OCR" in blank[0].warnings[0]
    cancel = Event()
    trigger = Timer(0.1, cancel.set)
    trigger.start()
    try:
        pages = translate_pages([(1, "Open the window.\n" * 200)], cancel=cancel)
        with pytest.raises(InterruptedError):
            export_html(tmp_path / "cancelled.html", pages, cancel=cancel)
    finally:
        trigger.cancel()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("text", ["Uno\nTres", "Uno\n  \nTres"])
def test_uncertain_html_line_pairs_show_whole_text_and_warning(tmp_path, text):
    original = "One\nTwo\nThree"
    out = tmp_path / "Review.html"
    export_html(out, [TranslatedPage(1, original, text, ())])
    markup = out.read_text(encoding="utf8")
    assert "Review each column independently." in markup
    assert markup.count('<p lang="en"') == markup.count('<p lang="es"') == 1
    assert original in markup and text in markup


@pytest.mark.parametrize("action", ["translate", "bilingual"])
def test_copy_restriction_precedes_opening_model_or_export(action, tmp_path):
    from types import SimpleNamespace

    from core.export import execute

    path = tmp_path / "Denied.html"
    session = SimpleNamespace(unchanged=lambda: None, doc=SimpleNamespace(permissions=0))
    with pytest.raises(ValueError, match="Copying is restricted"):
        execute(action, session, Event(), lambda *args: None, path=path, pair="en-es")
    assert not path.exists() and not list(tmp_path.iterdir())


@pytest.mark.parametrize("blank", ["", "   ", "\t"])
def test_bilingual_report_keeps_paragraph_separators(tmp_path, blank):
    from xml.etree import ElementTree

    path = tmp_path / "paragraphs.html"
    original, translated = f"One\n{blank}\nThree", f"Uno\n{blank}\nTres"
    export_html(path, [TranslatedPage(1, original, translated, ())])
    html = path.read_text(encoding="utf8")
    section = ElementTree.fromstring(html[html.index("<section>") : html.index("</section>") + 10])
    pairs = [row.findall("p") for row in section.findall("div")][1:]
    assert [tuple(p.text or "" for p in row) for row in pairs] == [
        ("One", "Uno"),
        (blank, blank),
        ("Three", "Tres"),
    ]
