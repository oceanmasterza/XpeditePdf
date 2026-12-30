"""Local English/Spanish OPUS-MT worker. Its only document IO is JSON on pipes."""

import json
import re
import sys
import unicodedata
from hashlib import file_digest
from pathlib import Path

# Keep exactly the same line breaks used by str.splitlines() and the Qt review.
BOUNDARY = re.compile(
    r"([\r\n\v\f\x1c-\x1e\x85\u2028\u2029\t]+|[^\S\r\n\v\f\x1c-\x1e\x85\u2028\u2029\t]{2,})"
)
BREAKS = re.compile(r"[\r\n\v\f\x1c-\x1e\x85\u2028\u2029\t]")
NUMBER = re.compile(r"[-+−]?\d+(?:[.,:/-]\d+)*")
UNIT = re.compile(
    r"(?<=\d)\s*(%|°[CF]|USD|EUR|GBP|N·m|mg/L|mg/mL|g/L|km/h|m/s|mm|cm|km|m|kg|g|mg|kW|kWh|ml|mL|L|lb|ft|mph)(?!\w)"
)
IDENTIFIER = re.compile(r"\b[A-Za-z]{1,12}[-_]\d+\b")


# OPUS-MT can silently omit a short sentence within an otherwise good paragraph.
# Keep original whitespace outside inference. Avoid common titles, initials,
# abbreviations and decimal points. These rules are intentionally conservative.
GAP = re.compile(r"""(?<=[.!?…])["'’”»)\]}]*(\s+)""")
ABBREVIATION = re.compile(
    r"(?<!\w)(?:[a-z]|mr|mrs|ms|dr|drs|dra|sr|sra|srta|prof|no|fig|vol|pp|vs|etc|"
    r"e\.g|i\.e|p\.ej|ud|uds|núm|pág|tel|av|st|dept|inc|ltd)\.$",
    re.IGNORECASE,
)


def segments(text):
    for field in BOUNDARY.split(text):
        start = 0
        for match in GAP.finditer(field):
            cut = match.start(1)
            if match.end() == len(field) or ABBREVIATION.search(field[max(0, cut - 12) : cut]):
                continue
            yield field[start:cut]
            yield match.group(1)
            start = match.end()
        yield field[start:]


def checked(original, candidate, warnings):
    """Restore numeric formatting only if the underlying digits and order match."""
    if (
        not candidate
        or "<unk>" in candidate
        or "\ufffd" in candidate
        or "\u2047" in candidate
        or BREAKS.search(candidate)
        or any(unicodedata.category(c) == "Cf" for c in candidate)
    ):
        warnings.add("An incomplete translation was replaced with the original.")
        return original

    def symbols(value):
        return [c for c in value if unicodedata.category(c) in {"Sc", "Sk", "Sm", "So"}]

    if symbols(original) != symbols(candidate):
        warnings.add("A symbol changed. The original passage was retained.")
        return original
    expected = NUMBER.findall(original)
    translated = NUMBER.findall(candidate)
    if expected != translated:
        # Keep the grouping positions and signs. Only decimal/group punctuation
        # is allowed to change, e.g. 12.5 to 12,5 or 1,050.8 to 1.050,8.
        def normalize(numbers):
            return [n.replace(",", ".") for n in numbers]

        if normalize(expected) != normalize(translated):
            warnings.add("A number changed. The original passage was retained.")
            return original
        values = iter(expected)
        candidate = NUMBER.sub(lambda _: next(values), candidate)
        warnings.add("Numeric punctuation was restored to the source format.")

    def protected_values(text):
        return [
            (match.group(), unit[1] if (unit := UNIT.match(text, match.end())) else None)
            for match in NUMBER.finditer(text)
        ]

    if protected_values(original) != protected_values(candidate):
        warnings.add("A unit changed. The original passage was retained.")
        return original
    for pattern in (UNIT, IDENTIFIER):
        if pattern.findall(original) != pattern.findall(candidate):
            warnings.add("A unit or identifier changed. The original passage was retained.")
            return original
    if len(original) >= 25 and len(candidate) < len(original) / 2:
        warnings.add("The translation is unusually short. Check for omissions.")
    if len(candidate) > max(20, len(original) * 1.6):
        warnings.add("The translation expanded significantly. Check text fit.")
    if candidate == original:
        warnings.add("Some text was unchanged. Check the selected languages.")
    return candidate


def load(pair, root=None):
    import ctranslate2
    import sentencepiece

    if pair not in ("en-es", "es-en"):
        raise ValueError("Unsupported language pair")
    root = Path(root) if root is not None else Path(__file__).resolve().parent
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8-sig"))
    for entry in manifest:
        if entry["name"].startswith(pair + "/"):
            with (root / entry["name"]).open("rb") as incoming:
                if file_digest(incoming, "sha256").hexdigest() != entry["sha256"]:
                    raise ValueError("Damaged language pack")
    model = root / pair
    tokenizer = sentencepiece.SentencePieceProcessor(
        model_proto=(model / "source.spm").read_bytes()
    )
    decoder = sentencepiece.SentencePieceProcessor(model_proto=(model / "target.spm").read_bytes())
    translator = ctranslate2.Translator(
        str(model), device="cpu", compute_type="int8", inter_threads=1, intra_threads=3
    )
    return tokenizer, decoder, translator


def fragments(text, tokenizer, warnings):
    """Keep paragraph, table and indentation boundaries and avoid truncation."""
    for fragment in segments(text):
        if not fragment or fragment.isspace():
            yield fragment, None
            continue
        body = fragment.strip()
        if any(unicodedata.category(c) == "Cf" for c in body):
            warnings.add("Formatting controls detected. The original passage was retained.")
            yield fragment, None
            continue
        if not any(c.isalpha() for c in body):
            yield fragment, None
            continue
        if any(c.isalpha() and not unicodedata.name(c, "").startswith("LATIN ") for c in body):
            warnings.add("Text in an unsupported script was retained.")
            yield fragment, None
            continue
        ids = tokenizer.encode(body, out_type=int) if len(body) <= 1000 else []
        if len(ids) <= 160 and tokenizer.unk_id() in ids:
            warnings.add("Unrecognised symbols detected. The original passage was retained.")
            yield fragment, None
            continue
        pieces = tokenizer.id_to_piece(ids) if ids else []
        if not pieces or len(pieces) > 160:
            # Prefer a sentence boundary close to the middle, then a word break.
            centre = len(fragment) // 2
            split = None
            for pattern in (r"(?<=[.!?])\s+", r"\s+"):
                split = min(
                    (
                        m
                        for m in re.finditer(pattern, fragment)
                        if 0 < m.start() and m.end() < len(fragment)
                    ),
                    key=lambda m: abs(centre - m.start()),
                    default=None,
                )
                if split:
                    break
            if not split:
                warnings.add("An oversized token was retained.")
                yield fragment, None
                continue
            yield from fragments(fragment[: split.start()], tokenizer, warnings)
            yield split.group(), None
            yield from fragments(fragment[split.end() :], tokenizer, warnings)
            continue
        # Both pinned Marian conversions require an explicit source EOS.
        yield fragment, pieces + ["</s>"]


def translate(text, engines):
    tokenizer, decoder, translator = engines
    warnings = set()
    parts = []
    pending = []

    def flush():
        if not pending:
            return
        results = translator.translate_batch(
            [tokens for _, tokens in pending],
            max_input_length=0,
            max_decoding_length=320,
            beam_size=3,
            return_end_token=True,
        )
        for (index, _), result in zip(pending, results, strict=True):
            tokens = result.hypotheses[0]
            if not tokens or tokens[-1] != "</s>":
                warnings.add("A truncated translation was replaced with the original.")
                continue
            source = parts[index].strip()
            candidate = checked(source, decoder.decode(tokens[:-1]).strip(), warnings)
            parts[index] = parts[index].replace(source, candidate, 1)
        pending.clear()

    for fragment, tokens in fragments(text, tokenizer, warnings):
        parts.append(fragment)
        if tokens:
            pending.append((len(parts) - 1, tokens))
            if len(pending) == 8:
                flush()
    flush()
    translated = "".join(parts)
    if BREAKS.findall(text) != BREAKS.findall(translated):
        warnings.add("Line breaks changed. The original passage was retained.")
        translated = text
    return {"text": translated, "warnings": sorted(warnings)}


if __name__ == "__main__":
    engines = load(sys.argv[1], sys.argv[2] if len(sys.argv) == 3 else None)
    for line in sys.stdin.buffer:
        print(json.dumps(translate(json.loads(line), engines)), flush=True)
