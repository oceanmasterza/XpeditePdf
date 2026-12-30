"""Depth and validity of inherited PDF page properties before editable operations."""

from threading import Event

import pymupdf as pdf
import pytest

from core.engine import check_page_objects


def case(depth=2, extra=0, change=None):
    with pdf.open() as d:
        for _ in range(2):
            d.new_page()
        a, b = [d.page_xref(i) for i in range(2)]
        root = int(d.xref_get_key(d.pdf_catalog(), "Pages")[1].split()[0])
        base = [root] + [d.get_new_xref() for _ in range(depth - 2)]
        tail = [d.get_new_xref() for _ in range(extra)]
        # Count includes the leaf. Page 1 ends at depth, page 2 at depth+extra.
        for i, n in enumerate(base):
            attrs = (
                "/MediaBox [0 0 420 780] /Resources <<>> /Rotate 0"
                if i == 0
                else "/Parent %d 0 R" % base[i - 1]
            )
            kids = (
                ("%d 0 R" % base[i + 1])
                if i < len(base) - 1
                else "%d 0 R %d 0 R" % (a, tail[0] if extra else b)
            )
            d.update_object(n, f"<</Type/Pages/Count 2/Kids[{kids}]{attrs}>>")
        for i, n in enumerate(tail):
            par = tail[i - 1] if i else base[-1]
            kid = tail[i + 1] if i < len(tail) - 1 else b
            d.update_object(n, f"<</Type/Pages/Count 1/Kids[{kid} 0 R]/Parent {par} 0 R>>")
        d.update_object(a, f"<</Type/Page/Parent {base[-1]} 0 R>>")
        d.update_object(b, f"<</Type/Page/Parent {tail[-1] if extra else base[-1]} 0 R>>")
        if change:
            change(d, base, a, b)
        return d.tobytes()


def verify(data):
    with pdf.open(stream=data, filetype="pdf") as doc:
        check_page_objects(doc, Event())


@pytest.mark.parametrize(
    ("depth", "extra"), [(2, 0), (127, 0), (128, 0), (129, 0), (127, 1), (127, 2), (128, 1)]
)
def test_cached_parent_depth_never_skips_limit(depth, extra):
    tree = case(depth, extra)
    if depth + extra <= 128:
        verify(tree)
    else:
        with pytest.raises(ValueError, match="inheritance"):
            verify(tree)


@pytest.mark.parametrize("kind", ["cycle", "self", "sibling", "valid"])
def test_broken_ancestors_and_sibling_page_size(kind):
    def change(d, base, a, b):
        if kind == "cycle":
            d.xref_set_key(base[0], "Parent", f"{base[-1]} 0 R")
        elif kind == "self":
            d.xref_set_key(b, "Parent", f"{b} 0 R")
        else:
            d.update_object(base[0], f"<</Type/Pages/Count 2/Kids[{base[1]} 0 R]>>")
            d.xref_set_key(a, "MediaBox", "[0 0 100 300]")
            if kind == "valid":
                d.xref_set_key(b, "MediaBox", "[0 0 200 200]")

    tree = case(4, change=change)
    if kind == "valid":
        verify(tree)
    else:
        with pytest.raises(ValueError, match="inheritance|MediaBox"):
            verify(tree)
