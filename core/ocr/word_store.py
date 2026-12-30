"""Protect long OCR ranges one page at a time without retaining decoded words."""

import json
import zlib
from dataclasses import dataclass

from ..history_media import LIMIT, Image


@dataclass(frozen=True)
class Words:
    asset: Image


def retain(words, count, store, cancel):
    if store and isinstance(words, list) and (count >= 8 or len(words) >= 128):
        return pack(words, store, cancel)
    return words


def pack(words, store, cancel):
    data = json.dumps(words, allow_nan=False, separators=(",", ":")).encode()
    if not 0 < len(data) <= LIMIT:
        raise ValueError("OCR data exceeds the limit for one page.")
    return Words(store.put(zlib.compress(data, 1), cancel))


def _decode(data):
    try:
        stream = zlib.decompressobj()
        raw = stream.decompress(data, LIMIT + 1)
        if stream.eof and not stream.unused_data and len(raw) <= LIMIT:
            words = json.loads(raw)
            if isinstance(words, list) and words and all(isinstance(w, dict) for w in words):
                return words
    except zlib.error as exc:
        raise ValueError("Damaged OCR layer.") from exc
    raise ValueError("Invalid stored OCR words.")


def unpack(value, cancel=None):
    if isinstance(value, Words):
        return _decode(value.asset.read(cancel))
    return value


def convert(layers, media, decode):
    """Resolve manifest indices without mutating the working edit or its layers."""
    if not isinstance(layers, list):
        raise ValueError("Invalid OCR layers.")
    result = []
    for layer in layers:
        if not isinstance(layer, dict):
            raise ValueError("Invalid OCR layer.")
        words = layer["words"]
        if decode and type(words) is int:
            if media is None or not 0 <= words < len(media):
                raise ValueError("Invalid OCR reference.")
            asset = media[words]
            words = Words(asset) if isinstance(asset, Image) else _decode(asset)
        elif not decode and isinstance(words, Words):
            words = (
                media.setdefault(words.asset, len(media)) if media is not None else unpack(words)
            )
        result.append(dict(layer, words=words))
    return result
