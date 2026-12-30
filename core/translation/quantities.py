"""Check quantities after inference, including replies from existing verified packs."""

import re
from itertools import zip_longest

from .client import Translation

# Restrict spaces to one physical field. Spreadsheets and extracted pages
# can start a new row with a unit-shaped word such as L or a.
_SPACE = r"[ \xa0\u2009\u202f]*"
_MEASURE = (
    r"(?:%|°[CF]|USD|EUR|GBP|N·m|lb|ft|mph|min|h|dB|Pa|bar|rpm|psi|"
    r"[pnuµμmcdkMGT]?(?:g|m|s|l|L|A|V|W|Wh|J|N|Hz|Pa|Ω|F|K))[²³]?"
)
UNIT = re.compile(rf"{_SPACE}({_MEASURE}(?:{_SPACE}/{_SPACE}{_MEASURE})*)(?!\w)")
BREAKS = re.compile(r"[\r\n\v\f\x1c-\x1e\x85\u2028\u2029\t]")
# Match .25 and ,25 from the separator, not from the first digit. Capture
# signs, exponent and grouping literally. Never compare through floats.
NUMBER = re.compile(rf"(?:[-+−]{_SPACE})?(?:\d+(?:[.,:/-]\d+)*|[.,]\d+)(?:[eE][+−-]?\d+)?")
_DIGIT = re.compile(r"\d")
_CHANGED = "A quantity changed. The original line or table cell was retained."
_RESTORED = "Numeric punctuation was restored to the source format."


def _guard(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError("Translation cancelled.")


def _fields(text):
    start = 0
    for stop in BREAKS.finditer(text):
        yield text[start : stop.start()], stop.group()
        start = stop.end()
    yield text[start:], ""


def _unit(text, end):
    match = UNIT.match(text, end)
    return match[1] if match else None


def _field(source, target, cancel):
    if source == target:
        return source, None
    start = 0
    parts = []
    for before, after in zip_longest(NUMBER.finditer(source), NUMBER.finditer(target)):
        _guard(cancel)
        if (
            before is None
            or after is None
            or _unit(source, before.end()) != _unit(target, after.end())
        ):
            return source, _CHANGED
        original, translated = before.group(), after.group()
        if original != translated:
            # Only equivalence of decimal/group marks *at the same positions*
            # permits restoring source punctuation. A dropped mark is unsafe.
            if original.replace(",", ".") != translated.replace(",", "."):
                return source, _CHANGED
            parts.extend((target[start : after.start()], original))
            start = after.end()
    if not parts:
        return target, None
    parts.append(target[start:])
    return "".join(parts), _RESTORED


def check(source, result, cancel):
    """Keep line and tab boundaries, with a local fallback on quantity changes."""
    _guard(cancel)
    if source == result.text or not (_DIGIT.search(source) or _DIGIT.search(result.text)):
        return result
    warnings = dict.fromkeys(result.warnings)
    output = []
    for left, right in zip_longest(_fields(source), _fields(result.text)):
        _guard(cancel)
        if left is None or right is None or left[1] != right[1]:
            warnings["Quantity boundaries changed. The original passage was retained."] = None
            return Translation(source, tuple(warnings))
        value, note = _field(left[0], right[0], cancel)
        if note:
            warnings[note] = None
        output.extend((value, left[1]))
    _guard(cancel)
    return Translation("".join(output), tuple(warnings))
