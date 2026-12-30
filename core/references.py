"""Iterative, read-only PDF object walks without decoding stream payloads."""

import pymupdf as pdf

from .engine import guard

m = pdf.mupdf


def properties(node, omit=()):
    for pos in range(m.pdf_dict_len(node)):
        if not omit or m.pdf_to_name(m.pdf_dict_get_key(node, pos)) not in omit:
            yield m.pdf_dict_get_val(node, pos)


def reachable(roots, cancel, *, seen=None):
    """Visit each indirect number once. Native roots must remain alive during iteration."""
    if seen is None:
        seen = set()
    stack = [roots]
    steps = 0
    while stack:
        if not steps % 256:
            guard(cancel)
        steps += 1
        item = next(stack[-1], None)
        if item is None:
            stack.pop()
            continue
        ref = m.pdf_to_num(item)
        if ref:
            if ref in seen:
                continue
            seen.add(ref)
            yield ref
        if m.pdf_is_dict(item):
            stack.append(properties(item))
        elif m.pdf_is_array(item):
            stack.append(_elements(item))
    guard(cancel)


def _elements(array):
    for pos in range(m.pdf_array_len(array)):
        yield m.pdf_array_get(array, pos)
