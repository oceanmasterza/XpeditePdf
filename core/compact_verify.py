"""Compare the reachable PDF graph without decoding pages or keeping a copy of it."""

from array import array
from math import isfinite

import pymupdf as pdf

from .engine import guard

m = pdf.mupdf
_FAILED = "Could not verify the compact PDF against the original. No copy was saved."
_PAYLOAD = {"Length", "Filter", "DecodeParms"}
_TRAILER = {"Size", "Prev", "XRefStm"}
_XREF = _TRAILER | _PAYLOAD | {"Type", "W", "Index"}


def _trailer(native):
    item = m.pdf_trailer(native)
    if not m.pdf_is_dict(item) or m.pdf_dict_gets(item, "Encrypt").m_internal:
        raise ValueError(_FAILED)
    root = m.pdf_dict_gets(item, "Root")
    if not m.pdf_is_indirect(root) or not m.pdf_is_dict(root):
        raise ValueError(_FAILED)
    # The index can change from a table to an xref stream or vice versa. ID,
    # Info and application-specific trailer keys still have to be preserved.
    xref = (
        not native.m_internal.last_xref_was_old_style
        and m.pdf_to_name(m.pdf_dict_gets(item, "Type")) == "XRef"
    )
    return item, _XREF if xref else _TRAILER


def _members(left, right, omit_left, omit_right, cancel):
    size, other = m.ll_pdf_dict_len(left), m.ll_pdf_dict_len(right)
    count = other
    if omit_right:
        for i in range(other):
            if i % 256 == 0:
                guard(cancel)
            if m.ll_pdf_to_name(m.ll_pdf_dict_get_key(right, i)) in omit_right:
                count -= 1
    nulls = None
    for i in range(size):
        key = m.ll_pdf_dict_get_key(left, i)
        if omit_left or omit_right:
            name = m.ll_pdf_to_name(key)
            if name in omit_left:
                continue
            if name in omit_right:
                raise ValueError(_FAILED)
        value = m.ll_pdf_dict_get(right, key)
        if not value and (i >= other or m.ll_pdf_objcmp(key, m.ll_pdf_dict_get_key(right, i))):
            # Dict lookup cannot distinguish an absent key from explicit null.
            # Only unusual reordered nulls need a name set, never an array of
            # child objects for every dictionary on the active traversal path.
            if nulls is None:
                nulls = set()
                for j in range(other):
                    if j % 256 == 0:
                        guard(cancel)
                    if not m.ll_pdf_dict_get_val(right, j):
                        if len(nulls) >= 4096:
                            raise ValueError(_FAILED)
                        nulls.add(m.ll_pdf_to_name(m.ll_pdf_dict_get_key(right, j)))
            if m.ll_pdf_to_name(key) not in nulls:
                raise ValueError(_FAILED)
        count -= 1
        yield m.ll_pdf_dict_get_val(left, i), value
    if count:
        raise ValueError(_FAILED)


def _items(left, right):
    size = m.ll_pdf_array_len(left)
    if size != m.ll_pdf_array_len(right):
        raise ValueError(_FAILED)
    for i in range(size):
        yield m.ll_pdf_array_get(left, i), m.ll_pdf_array_get(right, i)


def _same_scalar(a, b):
    # pdf_objcmp narrows an integer difference to 32 bits. Do not let
    # 4294967296 compare equal to 0. A real 1.0 can be written back as 1.
    if m.ll_pdf_is_int(a):
        return m.ll_pdf_is_int(b) and m.ll_pdf_to_int64(a) == m.ll_pdf_to_int64(b)
    if m.ll_pdf_is_real(a):
        x = m.ll_pdf_to_real(a)
        if m.ll_pdf_is_int(b):
            return x == m.ll_pdf_to_int64(b)
        return m.ll_pdf_is_real(b) and isfinite(x) and x == m.ll_pdf_to_real(b)
    return (
        m.ll_pdf_is_null(a) or m.ll_pdf_is_bool(a) or m.ll_pdf_is_string(a) or m.ll_pdf_is_name(a)
    ) and not m.ll_pdf_objcmp(a, b)


def _generation(native, number):
    entry = m.ll_pdf_get_xref_entry_no_change(native.m_internal, number)
    if entry and entry.type == "n":
        return entry.gen
    if entry and entry.type == "o":
        # Compressed entries use the generation slot as an object-stream index.
        return 0
    raise ValueError(_FAILED)


def _walk(left, right, omit_a, omit_b, cancel):
    """Visit direct containers iteratively. Defer all indirect objects to the worklist."""
    # left and right retain both PdfObj owners while this generator
    # borrows direct descendants. Only numbers and generations escape.
    stack = [iter(((left.m_internal, right.m_internal),))]
    steps = 0
    while stack:
        pair = next(stack[-1], None)
        if pair is None:
            stack.pop()
            continue
        if steps % 256 == 0:
            guard(cancel)
        steps += 1
        a, b = pair
        if m.ll_pdf_is_indirect(a) or m.ll_pdf_is_indirect(b):
            number, gen = m.ll_pdf_to_num(a), m.ll_pdf_to_gen(a)
            if not number or number != m.ll_pdf_to_num(b) or gen != m.ll_pdf_to_gen(b):
                raise ValueError(_FAILED)
            yield number, gen
        elif m.ll_pdf_is_dict(a):
            if not m.ll_pdf_is_dict(b):
                raise ValueError(_FAILED)
            stack.append(_members(a, b, omit_a, omit_b, cancel))
        elif m.ll_pdf_is_array(a):
            if not m.ll_pdf_is_array(b):
                raise ValueError(_FAILED)
            stack.append(_items(a, b))
        elif not _same_scalar(a, b):
            raise ValueError(_FAILED)
        # Exemptions apply only to the outermost trailer or stream dictionary.
        omit_a = omit_b = ()


def verify(source, saved, cancel, progress):
    """Verify fresh, independent documents from a non-renumbering compact save."""
    _compare(source, saved, cancel, progress, reconstructed=False)


def _compare(source, saved, cancel, progress, *, reconstructed):
    """Repair compares the reconstructed source graph to a clean staged file."""
    from .compact_stream import same_payload

    guard(cancel)
    try:
        before, after = pdf._as_pdf_document(source), pdf._as_pdf_document(saved)
        if (
            bool(source.is_repaired) != reconstructed
            or saved.is_repaired
            or m.pdf_version(before) != m.pdf_version(after)
            or len(source) != len(saved)
        ):
            raise ValueError(_FAILED)
        total = source.xref_length() - 1
        last = min(total, saved.xref_length() - 1)
        if last < 1:
            raise ValueError(_FAILED)
        progress(0, total)
        for index in range(len(source)):
            if index % 128 == 0:
                guard(cancel)
            a = m.ll_pdf_lookup_page_obj(before.m_internal, index)
            b = m.ll_pdf_lookup_page_obj(after.m_internal, index)
            if (
                not m.ll_pdf_to_num(a)
                or m.ll_pdf_to_num(a) != m.ll_pdf_to_num(b)
                or m.ll_pdf_to_gen(a) != m.ll_pdf_to_gen(b)
            ):
                raise ValueError(_FAILED)

        seen = bytearray(total + 1)
        pending = array("I")
        buffer = bytearray(64 * 1024)
        done = 0
        left, omit_left = _trailer(before)
        right, omit_right = _trailer(after)
        while True:
            for number, gen in _walk(left, right, omit_left, omit_right, cancel):
                if not 0 < number <= last:
                    raise ValueError(_FAILED)
                if gen != _generation(before, number) or gen != _generation(after, number):
                    raise ValueError(_FAILED)
                if not seen[number]:
                    seen[number] = 1
                    pending.append(number)
            if done and done % 128 == 0 and done < total:
                progress(done, total)
            guard(cancel)
            if not pending:
                break
            number = pending.pop()
            done += 1
            left = m.pdf_load_object(before, number)
            right = m.pdf_load_object(after, number)
            if m.pdf_is_indirect(left) or m.pdf_is_indirect(right):
                raise ValueError(_FAILED)
            stream = m.pdf_obj_num_is_stream(before, number)
            if stream != m.pdf_obj_num_is_stream(after, number):
                raise ValueError(_FAILED)
            omit_left = omit_right = ()
            if stream:
                gen = _generation(before, number)
                same_payload(
                    m.pdf_new_indirect(before, number, gen),
                    m.pdf_new_indirect(after, number, gen),
                    buffer,
                    cancel,
                )
                omit_left = omit_right = _PAYLOAD
        if bool(source.is_repaired) != reconstructed or saved.is_repaired:
            raise ValueError(_FAILED)
    except (ValueError, ArithmeticError, LookupError, TypeError, m.FzErrorBase) as exc:
        raise ValueError(_FAILED) from exc
    progress(total, total)
    guard(cancel)
