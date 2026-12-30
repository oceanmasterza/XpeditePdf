"""Preserve line boundaries and flag unrepresentable input in both pack directions."""

from hashlib import sha256
from pathlib import Path

import pytest

from core.translation import TranslationSession, available, client
from core.translation.report import alignment_warning
from tools.translation.worker import checked, fragments

BREAKS = ("\r\n", "\r", "\n", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029", "\t")
SAMPLE = {
    "en-es": ("Arabic", "Wait here.", "The boxes are wet."),
    "es-en": ("La caja está mojada.", "Esta es la segunda línea.", "La puerta está abierta."),
}


class Tokens:
    @staticmethod
    def encode(text, out_type):
        assert out_type is int
        return [0 if c == "🧪" else ord(c) for c in text]

    @staticmethod
    def id_to_piece(ids):
        return [chr(i) for i in ids]

    @staticmethod
    def unk_id():
        return 0


@pytest.mark.parametrize("boundary", BREAKS)
def test_no_token_spans_a_separator(boundary):
    source = f"Hello{boundary}World"
    warnings = set()
    spans = list(fragments(source, Tokens(), warnings))
    assert [s for s, _ in spans] == ["Hello", boundary, "World"]
    assert spans[1][1] is None and not warnings


@pytest.mark.parametrize(
    "value", ["Do this 🧪.", "abc\u2067abc\u2069", "go\u200dnow", "Push \u202eleft."]
)
def test_retain_unknowns_and_control_sequences(value):
    warnings = set()
    assert list(fragments(value, Tokens(), warnings)) == [(value, None)]
    assert warnings


@pytest.mark.parametrize(
    ("source", "changed"),
    [
        ("Check it", "Mire \u2047"),
        ("Test", "Uno\u2029Dos"),
        ("Key", "La clave \u2067"),
        ("10 mg/L", "10 mg/l"),
        ("2 × 5", "2 x 5"),
        ("$100", "100"),
    ],
)
def test_unsafe_candidates_do_not_replace_input(source, changed):
    warnings = set()
    assert checked(source, changed, warnings) == source and warnings


@pytest.mark.parametrize("pair", SAMPLE)
def test_offline_line_equivalence_and_warnings(pair):
    if not available(pair):
        pytest.skip("Install the optional language pack")
    first, second, last = SAMPLE[pair]
    with TranslationSession(pair) as worker:
        a, b, c = [worker.translate(s).text for s in (first, second, last)]
        assert all(t and t != s for t, s in zip((a, b, c), SAMPLE[pair], strict=True))
        original = first + "\u2028" + second + "\u2029" + last
        actual = worker.translate(original)
        assert actual.text == a + "\u2028" + b + "\u2029" + c
        assert not alignment_warning(original, actual.text)
        joined = "".join(first + separator for separator in BREAKS) + last
        assert worker.translate(joined).text == "".join(a + separator for separator in BREAKS) + c
        for bad in (
            "The key is \u2067RTL\u2069.",
            "Hola 🧪.",
            "Use 12 N·m and 10 mg/L at 23.5 °C.",
        ):
            result = worker.translate(first + "\n" + bad + "\n" + last)
            assert result.text == a + "\n" + bad + "\n" + c
            assert result.warnings
        assert worker.translate(second).text == b


def test_verified_pack_uses_only_current_code(monkeypatch, tmp_path):
    root = Path(__file__).resolve().parents[2] / "tools/translation"
    for entry in ("worker.py", "manifest.json"):
        (tmp_path / entry).write_bytes((root / entry).read_bytes())
    monkeypatch.setattr(client, "_runtime_digest", lambda pack: client._RUNTIME_DIGEST)
    assert client._verify_pack(tmp_path) == tmp_path / "worker.py"
    legacy = b"fake v1"
    monkeypatch.setattr(client, "_LEGACY_WORKER", sha256(legacy).hexdigest())
    (tmp_path / "worker.py").write_bytes(legacy)
    assert client._verify_pack(tmp_path) == root / "worker.py"
    with monkeypatch.context() as patch:
        patch.setattr(client, "_application_worker", lambda: tmp_path / "worker.py")
        with pytest.raises(client.TranslationError):
            client._verify_pack(tmp_path)
    (tmp_path / "worker.py").write_bytes(legacy + b"!")
    with pytest.raises(client.TranslationError):
        client._verify_pack(tmp_path)


@pytest.mark.parametrize(
    "separator",
    [" ", "  ", "\u00a0", "\u2003", "\u205f", "\u202f", "\u3000", "\u00a0\u00a0", "\u2003\u2003"],
)
def test_sentence_spans_split_but_titles_and_decimals_stay_together(separator):
    from tools.translation.worker import segments

    left = "Dr. Jones measured 12.5 mm."
    right = "Wait here."
    assert [s for s in segments(left + separator + right) if s] == [left, separator, right]
    assert list(segments("La Sra. Cruz llegó.")) == ["La Sra. Cruz llegó."]
    assert list(segments("One, e.g. a pen.")) == ["One, e.g. a pen."]


def test_unit_remains_with_its_original_number():
    warnings = set()
    original = "Vial 1 contains 2 mg/L."
    assert checked(original, "El vial 1 mg/L contiene 2.", warnings) == original
    assert warnings


def test_short_sentences_are_not_silently_lost():
    if not available():
        pytest.skip("Install the optional language pack")
    with TranslationSession() as worker:
        first = "The library is open today."
        second = "Wait here."
        a, b = [worker.translate(s).text for s in (first, second)]
        assert "biblioteca" in a.casefold() and "espera" in b.casefold()
        for separator in (
            " ",
            "  ",
            "\u00a0",
            "\u2003",
            "\u2009",
            "\u205f",
            "\u202f",
            "\u3000",
            "\u00a0\u00a0",
            "\u2003\u2003",
        ):
            assert worker.translate(first + separator + second).text == a + separator + b
        marker = "Test 🧪."
        result = worker.translate((first + " ") * 31 + marker)
        assert result.text == (a + " ") * 31 + marker and result.warnings
