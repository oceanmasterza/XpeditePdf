"""Check lossless compaction without decoding pre-existing image or font filters."""

import zlib
from hashlib import sha256

import pymupdf as pdf

from .engine import guard
from .stream_check import check_tree, raw

m = pdf.mupdf
_ERROR = "Could not verify a stream in the compacted PDF."
_CHUNK = 64 * 1024


def _singleton(obj):
    return not m.pdf_is_indirect(obj) and m.pdf_is_array(obj) and m.pdf_array_len(obj) == 1


def _empty(obj):
    # MuPDF's uncompressed RGB XObjects often have /DecodeParms << >>.
    return not obj.m_internal or (
        not m.pdf_is_indirect(obj) and m.pdf_is_dict(obj) and not m.pdf_dict_len(obj)
    )


def _encoded(ref):
    length = m.pdf_dict_gets(ref, "Length")
    if not m.pdf_is_stream(ref) or not m.pdf_is_int(length):
        raise ValueError(_ERROR)
    size = m.pdf_to_int64(length)
    # Like stream_check.raw, use the retained buffer for unsaved objects only.
    # Loading an on-disk stream into a MuPDF buffer would defeat the memory bound.
    entry = m.ll_pdf_get_xref_entry_no_change(
        m.ll_pdf_get_bound_document(ref.m_internal), m.pdf_to_num(ref)
    )
    if entry and entry.stm_buf:
        stream = m.fz_open_buffer(m.pdf_load_raw_stream(ref))
    else:
        stream = m.pdf_open_raw_stream(ref)
    return stream, size


def _inflated(ref, buffer, cancel, expected):
    stream, size = _encoded(ref)
    decoder = zlib.decompressobj()
    digest = sha256()
    read = written = 0
    with memoryview(buffer) as view:
        while True:
            guard(cancel)
            n = stream.fz_read(m.python_buffer_data(buffer), min(len(buffer), _CHUNK))
            if not n:
                break
            read += n
            if read > size or decoder.eof:
                raise ValueError(_ERROR)
            chunk = view[:n]
            while chunk:
                guard(cancel)
                # Never use flush() or max_length=0. Both can expand without a limit.
                try:
                    data = decoder.decompress(chunk, min(_CHUNK, expected - written + 1))
                except zlib.error:
                    raise ValueError(_ERROR) from None
                written += len(data)
                if written > expected or decoder.unused_data:
                    raise ValueError(_ERROR)
                digest.update(data)
                chunk = decoder.unconsumed_tail
    if stream.m_internal.error or read != size or not decoder.eof or written != expected:
        raise ValueError(_ERROR)
    return digest.digest()


def _integer(obj, key):
    item = m.pdf_dict_gets(obj, key)
    if m.pdf_is_indirect(item) or not m.pdf_is_int(item):
        raise ValueError(_ERROR)
    return m.pdf_to_int64(item)


def _bitmap(ref):
    width, height = _integer(ref, "Width"), _integer(ref, "Height")
    mask = m.pdf_dict_gets(ref, "ImageMask")
    space = m.pdf_dict_gets(ref, "ColorSpace")
    bits = m.pdf_dict_gets(ref, "BitsPerComponent")
    # Bound the fax decoder's two row buffers. On partial bytes MuPDF fills
    # unused bits with ones and libtiff with zeroes. Require full bytes.
    if (
        m.pdf_to_name(m.pdf_dict_gets(ref, "Subtype")) != "Image"
        or not 0 < width <= 65536
        or width % 8
        or not 0 < height < 1 << 31
        or (mask.m_internal and not m.pdf_is_bool(mask))
    ):
        raise ValueError(_ERROR)
    stencil = bool(m.pdf_to_bool(mask))
    if stencil:
        if space.m_internal or (bits.m_internal and _integer(ref, "BitsPerComponent") != 1):
            raise ValueError(_ERROR)
    elif m.pdf_to_name(space) != "DeviceGray" or _integer(ref, "BitsPerComponent") != 1:
        raise ValueError(_ERROR)
    return width, height, stencil


def _fax_end(ref, buffer, cancel):
    # MuPDF can return a complete last row even with a missing end marker
    # or unconsumed bytes. Check the writer's two consecutive G4 EOL codes,
    # which may straddle any bit boundary. Only zero fill to a byte may follow.
    stream, size = _encoded(ref)
    end = "000000000001" * 2
    tail = ""
    found = False
    read = 0
    with memoryview(buffer) as view:
        while True:
            guard(cancel)
            n = stream.fz_read(m.python_buffer_data(buffer), min(len(buffer), 4096))
            if not n:
                break
            read += n
            if found or read > size:
                raise ValueError(_ERROR)
            bits = tail + f"{int.from_bytes(view[:n]):0{8 * n}b}"
            start = bits.find(end)
            if start >= 0:
                padding = bits[start + len(end) :]
                if len(padding) > 7 or "1" in padding:
                    raise ValueError(_ERROR)
                found = True
            tail = bits[-(len(end) - 1) :]
    if stream.m_internal.error or read != size or not found:
        raise ValueError(_ERROR)


def _fax(before, after, params, buffer, cancel):
    width, height, stencil = _bitmap(before)
    if (
        _bitmap(after) != (width, height, stencil)
        or m.pdf_is_indirect(params)
        or not m.pdf_is_dict(params)
        or m.pdf_dict_len(params) != 2
        or _integer(params, "K") != -1
        or _integer(params, "Columns") != width
    ):
        raise ValueError(_ERROR)
    size, expected = raw(before, buffer, cancel)
    if size != width // 8 * height:
        raise ValueError(_ERROR)
    _fax_end(after, buffer, cancel)
    stream = m.pdf_open_stream(after)
    digest = sha256()
    count = 0
    with memoryview(buffer) as view:
        while True:
            guard(cancel)
            limit = min(len(buffer), _CHUNK, size - count + 1)
            n = stream.fz_read(m.python_buffer_data(buffer), limit)
            if not n:
                break
            count += n
            if count > size:
                raise ValueError(_ERROR)
            digest.update(view[:n])
    if stream.m_internal.error or count != size or digest.digest() != expected:
        raise ValueError(_ERROR)


def same_payload(before, after, buffer, cancel):
    """Require identical bytes or a verified lossless Flate or bilevel G4 encoding."""
    guard(cancel)
    if not buffer or any(
        m.pdf_dict_gets(ref, key).m_internal for ref in (before, after) for key in ("F", "DP")
    ):
        raise ValueError(_ERROR)
    old = m.pdf_dict_gets(before, "Filter")
    new = m.pdf_dict_gets(after, "Filter")
    params = m.pdf_dict_gets(before, "DecodeParms")
    saved = m.pdf_dict_gets(after, "DecodeParms")

    if not old.m_internal and new.m_internal:
        if not _empty(params):
            raise ValueError(_ERROR)
        if not m.pdf_is_indirect(new) and m.pdf_to_name(new) == "CCITTFaxDecode":
            return _fax(before, after, saved, buffer, cancel)
        if _singleton(new):
            new = m.pdf_array_get(new, 0)
            if _singleton(saved):
                saved = m.pdf_array_get(saved, 0)
        if (
            m.pdf_is_indirect(new)
            or not m.pdf_is_name(new)
            or m.pdf_to_name(new) != "FlateDecode"
            or not _empty(saved)
        ):
            raise ValueError(_ERROR)
        size, digest = raw(before, buffer, cancel)
        if digest != _inflated(after, buffer, cancel, size):
            raise ValueError(_ERROR)
        return

    # MuPDF writes a lone filter as a name and its parameter as a dictionary,
    # even when given one-element arrays. Never reorder or unwrap longer chains.
    if _singleton(old) and m.pdf_is_name(new):
        old = m.pdf_array_get(old, 0)
        if _singleton(params):
            params = m.pdf_array_get(params, 0)
    check_tree(old, new, buffer, set(), cancel)
    check_tree(params, saved, buffer, set(), cancel)
    if raw(before, buffer, cancel) != raw(after, buffer, cancel):
        raise ValueError(_ERROR)
