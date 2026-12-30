"""Direction-specific reviewed wording. Entries and files are plain data."""

import json
import re
import unicodedata
from heapq import merge
from pathlib import Path

from ..storage import lock_source, publish_text
from .client import PAIRS, Translation
from .quantities import BREAKS, NUMBER, UNIT

# Leave room in the worker protocol for the request and escaped Unicode.
_FILE_LIMIT = 4 * 1024**2
_FIELD = re.compile(r"\S+")
_CODE = re.compile(r"\b[A-Za-z]{1,12}[-_]\d+\b")


def _references(text):
    for match in _FIELD.finditer(text):
        value = match.group()
        if "@" in value or "://" in value or value.lower().startswith("www."):
            yield match


def _protected(text):
    numbers = []
    for match in NUMBER.finditer(text):
        unit = UNIT.match(text, match.end())
        numbers.append((match.group(), unit[1] if unit else None))
    symbols = [char for char in text if unicodedata.category(char) in {"Sc", "Sk", "Sm", "So"}]
    return numbers, _CODE.findall(text), [item.group() for item in _references(text)], symbols


def _encode(pair, entries):
    if pair not in PAIRS:
        raise ValueError("Choose a supported glossary language pair.")
    doc = dict(version=1, pair=pair, entries=entries)
    result = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    if len(result.encode("utf8")) > _FILE_LIMIT:
        raise ValueError("This glossary exceeds the 4 MiB local import limit.")
    return result


def validate(entries):
    if not isinstance(entries, list):
        raise ValueError("Expected a list of glossary entries.")
    seen, result = set(), []
    for item in entries:
        if not isinstance(item, dict) or set(item) != {"source", "target"}:
            raise ValueError("Each entry needs an original and a translation.")
        source, target = item["source"], item["target"]
        for value in (source, target):
            if not isinstance(value, str) or not value:
                raise ValueError("Enter both the original and reviewed wording.")
            if not value.isprintable() or " ".join(value.split()) != value:
                raise ValueError("Use one line with single spaces and no outer whitespace.")
        if source in seen:
            raise ValueError("This original already has a glossary entry.")
        if _protected(source) != _protected(target):
            raise ValueError("Keep numbers, units, symbols, identifiers and addresses unchanged.")
        seen.add(source)
        result.append(dict(source=source, target=target))
    _encode("en-es", result)
    return result


def _unique(items):
    values = dict(items)
    if len(values) != len(items):
        raise ValueError("Repeated property in glossary file.")
    return values


def read_file(path, pair):
    path = Path(path)
    if path.suffix.lower() != ".json" or not path.is_file():
        raise ValueError("Choose a glossary JSON file.")
    with lock_source(path) as stream:
        data = stream.read(_FILE_LIMIT + 1)
    if len(data) > _FILE_LIMIT:
        raise ValueError("This glossary exceeds the 4 MiB local import limit.")
    try:
        doc = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Choose a valid UTF-8 glossary JSON file.") from exc
    if (
        not isinstance(doc, dict)
        or set(doc) != {"version", "pair", "entries"}
        or type(doc["version"]) is not int
        or doc["version"] != 1
    ):
        raise ValueError("Unsupported glossary format.")
    if pair not in PAIRS or pair != doc["pair"]:
        raise ValueError("This glossary uses a different translation direction.")
    return validate(doc["entries"])


def write_file(path, pair, entries):
    if Path(path).suffix.lower() != ".json":
        raise ValueError("Use a new .json file for this glossary.")
    payload = _encode(pair, validate(entries))
    with publish_text(path, lambda: None) as stream:
        stream.write(payload)


_TOKEN = re.compile(r"\w+|[^\s\w]")


def _inside_word(text, end):
    def word(i):
        char = text[i]
        return char.isalnum() or char == "_" or unicodedata.category(char).startswith("M")

    def joiner(i):
        return text[i] in "-'’‐‑"

    if end == 0 or end == len(text):
        return False
    if word(end - 1):
        return word(end) or (joiner(end) and end + 1 < len(text) and word(end + 1))
    return joiner(end - 1) and end >= 2 and word(end - 2) and word(end)


def _guard(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError("Translation cancelled.")


def _reserved(text, cancel):
    """Mark boundaries that would split a known identifier or measurement."""
    mask = bytearray(len(text) + 1)
    for pattern in (NUMBER, _CODE):
        for match in pattern.finditer(text):
            _guard(cancel)
            end = match.end()
            if pattern is NUMBER and (unit := UNIT.match(text, end)):
                end = unit.end()
            start = match.start() + 1
            mask[start:end] = b"\x01" * (end - start)
    for match in _references(text):
        _guard(cancel)
        start = match.start() + 1
        mask[start : match.end()] = b"\x01" * (match.end() - start)
    return mask


class Glossary:
    """Snapshot of literal, case-sensitive phrases, longest first at a given position."""

    def __init__(self, entries):
        self.terms = {}
        # Index each phrase with a link to its longest shorter prefix. The
        # lexical predecessor and its ancestors contain every possible match.
        # This avoids scanning a whole dictionary of entries starting with The.
        for item in sorted(validate(entries), key=lambda item: item["source"]):
            source = item["source"]
            group = self.terms.setdefault(_TOKEN.match(source).group(), [])
            parent = len(group) - 1
            while parent >= 0 and not source.startswith(group[parent][0]):
                parent = group[parent][2]
            group.append((source, item["target"], parent))

    @staticmethod
    def _candidates(group, text, start):
        if not group:
            return
        lo, hi = 0, len(group)
        while lo < hi:
            mid = (lo + hi) // 2
            phrase = group[mid][0]
            if phrase <= text[start : start + len(phrase)]:
                lo = mid + 1
            else:
                hi = mid
        index = lo - 1
        while index >= 0:
            source, target, index = group[index]
            if text.startswith(source, start):
                yield source, target

    def _matches(self, text, cancel):
        reserved = _reserved(text, cancel)
        consumed = 0
        for match in _TOKEN.finditer(text):
            _guard(cancel)
            start = match.start()
            if start < consumed or reserved[start] or _inside_word(text, start):
                continue
            group = self.terms.get(match.group())
            for source, target in self._candidates(group, text, start):
                _guard(cancel)
                end = start + len(source)
                if reserved[end] or _inside_word(text, end):
                    continue
                yield start, end, target
                consumed = end
                break

    def translate(self, session, text, *, cancel=None):
        return _translate_around(session.translate, text, self._matches(text, cancel), cancel)


def _compound_units(text, cancel):
    if "/" in text:
        for number in NUMBER.finditer(text):
            _guard(cancel)
            unit = UNIT.match(text, number.end())
            if unit and "/" in unit[1] and not BREAKS.search(unit.group()):
                yield number.start(), unit.end(), text[number.start() : unit.end()]


def _fixed_fields(text, cancel):
    spans = ((m.start(), m.end(), m.group()) for m in _references(text))
    first = end = 0
    for start, stop, _ in merge(spans, _compound_units(text, cancel)):
        _guard(cancel)
        if start >= end:
            if end:
                yield first, end, text[first:end]
            first = start
        end = max(stop, end)
    if end:
        yield first, end, text[first:end]


def keep_fields(infer, text, cancel):
    """Withhold web addresses, email and supported compound units from inference."""
    return _translate_around(infer, text, _fixed_fields(text, cancel), cancel, fixed=True)


def _translate_around(infer, text, matches, cancel, *, fixed=False):
    _guard(cancel)
    fragments, replacements = [], []
    taken = size = 0
    for start, end, target in matches:
        size += len(target)
        if size > len(text) + _FILE_LIMIT:
            raise ValueError("Glossary expands this page too far. Review the entries.")
        fragments.append(text[taken:start])
        replacements.append(target)
        taken = end
    if not replacements:
        return infer(text, cancel=cancel)
    fragments.append(text[taken:])
    # The offline worker preserves tabs and never translates across one.
    # Count existing tabs so even adjacent entries and table cells round-trip.
    request = "\t".join(fragments)
    result = infer(request, cancel=cancel)
    _guard(cancel)
    if BREAKS.findall(result.text) != BREAKS.findall(request):
        raise ValueError("Translation changed protected text boundaries. Check the source.")
    cells = iter(result.text.split("\t"))
    assembled = []
    for index, fragment in enumerate(fragments):
        _guard(cancel)
        if index:
            assembled.append(replacements[index - 1])
        assembled.append("\t".join(next(cells) for _ in range(fragment.count("\t") + 1)))
    output = "".join(assembled)
    if _protected(text) != _protected(output):
        raise ValueError("Translation changed a number, unit, symbol, address or identifier.")
    if fixed:
        note = "Kept addresses or compound measurements unchanged. Check against the original."
    else:
        count = len(replacements)
        noun = "match" if count == 1 else "matches"
        note = f"Applied {count} glossary {noun}. Check the surrounding grammar."
    return Translation(output, (*result.warnings, note))
