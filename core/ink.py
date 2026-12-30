"""Preflight colour resources before relying on rendered text contrast.

MuPDF can paint a nonmarking /Separation /None using its alternate colour.
In that case its text trace and raster agree, but other readers show no ink.
Inspect resolved PDF objects without decoding content or image streams.
"""

from pymupdf import mupdf as m

from .engine import guard
from .page_objects import page_resources

_DEVICE = {"DeviceGray", "DeviceRGB", "DeviceCMYK"}
_UNCERTAIN = "Cannot verify visible text with this PDF's colour spaces or ink settings."
_COMPLEX = "This page has too many nested resources to verify visible text."
_SPOT = "Spot or multichannel ink may hide text. Choose a page with standard colours."


def _space(obj, depth=0):
    """Check colour-space families, including indexed bases and ICC fallbacks."""
    if depth > 8:
        raise ValueError(_COMPLEX)
    array = m.pdf_is_array(obj)
    name = m.pdf_to_name(m.pdf_array_get(obj, 0) if array else obj)
    if name in ("Separation", "DeviceN", "NChannel"):
        raise ValueError(_SPOT)
    count = m.pdf_array_len(obj) if array else 1
    if name in _DEVICE and count == 1:
        return
    if name in ("CalGray", "CalRGB", "Lab") and count == 2:
        if m.pdf_is_dict(m.pdf_array_get(obj, 1)):
            return
    if name == "Indexed" and count == 4:
        return _space(m.pdf_array_get(obj, 1), depth + 1)
    if name == "ICCBased" and count == 2:
        profile = m.pdf_array_get(obj, 1)
        if m.pdf_is_stream(profile):
            alternate = m.pdf_dict_gets(profile, "Alternate")
            if alternate.m_internal:
                _space(alternate, depth + 1)
            return
    raise ValueError(_UNCERTAIN)


def _group(obj):
    group = m.pdf_dict_gets(obj, "Group")
    if group.m_internal:
        if not m.pdf_is_dict(group):
            raise ValueError(_UNCERTAIN)
        space = m.pdf_dict_gets(group, "CS")
        if space.m_internal:
            _space(space)


def _check_opaque(obj, role):
    """Extra resource checks only for display-colour changes.

    A Type 3 glyph can paint photographs while the drawing log records
    only text. Masks and transparency can combine paint across boundaries.
    """
    if not m.pdf_is_dict(obj):
        raise ValueError(_UNCERTAIN)
    if role == "Font":
        if m.pdf_to_name(m.pdf_dict_gets(obj, "Subtype")) not in (
            "Type0",
            "Type1",
            "MMType1",
            "TrueType",
        ):
            raise ValueError(_UNCERTAIN)
        return
    if role == "XObject":
        subtype = m.pdf_to_name(m.pdf_dict_gets(obj, "Subtype"))
        if not m.pdf_is_stream(obj) or subtype not in ("Image", "Form"):
            raise ValueError(_UNCERTAIN)
        for key in ("Mask", "SMask", "SMaskInData", "Alternates", "ImageMask", "Ref"):
            if m.pdf_dict_gets(obj, key).m_internal:
                raise ValueError(_UNCERTAIN)
    if role == "ExtGState" and m.pdf_dict_gets(obj, "Font").m_internal:
        # An inline font selection can bypass the resource font dictionary.
        raise ValueError(_UNCERTAIN)
    if role == "Annot":
        flags = m.pdf_dict_gets(obj, "F")
        if flags.m_internal and (
            not m.pdf_is_int(flags)
            or m.pdf_to_int(flags) & (m.PDF_ANNOT_IS_NO_ROTATE | m.PDF_ANNOT_IS_NO_ZOOM)
        ):
            raise ValueError(_UNCERTAIN)
    if m.pdf_dict_gets(obj, "Group").m_internal:
        raise ValueError(_UNCERTAIN)
    blend = m.pdf_dict_gets(obj, "BM")
    if blend.m_internal and m.pdf_to_name(blend) != "Normal":
        raise ValueError(_UNCERTAIN)
    for key in ("CA", "ca"):
        opacity = m.pdf_dict_gets(obj, key)
        if opacity.m_internal and (not m.pdf_is_number(opacity) or m.pdf_to_real(opacity) != 1):
            raise ValueError(_UNCERTAIN)


def _inspect(page, cancel, protect_images):
    owner, resources = page_resources(page)
    if protect_images:
        _check_opaque(owner, "Page")
    _group(owner)
    remaining = 4096
    seen = set()
    pending = [(resources, 0)]

    def entries(table, *, array=False):
        nonlocal remaining
        if not table.m_internal:
            return
        if not (m.pdf_is_array(table) if array else m.pdf_is_dict(table)):
            raise ValueError(_UNCERTAIN)
        count = m.pdf_array_len(table) if array else m.pdf_dict_len(table)
        remaining -= count
        if remaining < 0:
            raise ValueError(_COMPLEX)
        for i in range(count):
            if not i % 64:
                guard(cancel)
            yield m.pdf_array_get(table, i) if array else m.pdf_dict_get_val(table, i)

    # Only the normal appearance can contribute to the current page rendering.
    for annot in entries(m.pdf_dict_gets(owner, "Annots"), array=True):
        if protect_images:
            _check_opaque(annot, "Annot")
        normal = m.pdf_dict_gets(m.pdf_dict_gets(annot, "AP"), "N")
        for form in [normal] if m.pdf_is_stream(normal) else entries(normal):
            if not m.pdf_is_stream(form):
                raise ValueError(_UNCERTAIN)
            if protect_images:
                _check_opaque(form, "XObject")
            _group(form)
            pending.append((m.pdf_dict_gets(form, "Resources"), 1))

    while pending:
        guard(cancel)
        current, depth = pending.pop()
        if not current.m_internal:
            continue
        if depth > 16:
            raise ValueError(_COMPLEX)
        if not m.pdf_is_dict(current):
            raise ValueError(_UNCERTAIN)
        ref = m.pdf_to_num(current)
        if ref:
            if ref in seen:
                continue
            seen.add(ref)
        for space in entries(m.pdf_dict_gets(current, "ColorSpace")):
            _space(space)
        # Include unused resources. The page interpreter can switch to a
        # nested Form's own dictionary, or inherit its caller's resources.
        for key in ("XObject", "Font", "Shading", "ExtGState", "Pattern"):
            for obj in entries(m.pdf_dict_gets(current, key)):
                if key == "Pattern" or not m.pdf_is_dict(obj):
                    raise ValueError(_UNCERTAIN)
                if protect_images:
                    _check_opaque(obj, key)
                if key == "ExtGState":
                    mask = m.pdf_dict_gets(obj, "SMask")
                    if mask.m_internal and m.pdf_to_name(mask) != "None":
                        raise ValueError(_UNCERTAIN)
                space = m.pdf_dict_gets(obj, "ColorSpace")
                if space.m_internal:
                    _space(space)
                _group(obj)
                nested = m.pdf_dict_gets(obj, "Resources")
                if nested.m_internal:
                    pending.append((nested, depth + 1))


def check_ink(page, cancel, *, protect_images=False):
    """Decline unverifiable ink, including spot inks in inherited or nested resources."""
    guard(cancel)
    try:
        _inspect(page, cancel, protect_images)
    except (m.FzErrorBase, RuntimeError, LookupError, TypeError, ArithmeticError) as exc:
        raise ValueError(_UNCERTAIN) from exc
    guard(cancel)


# Reader and print warning only. Unlike the export preflight above, this
# reports confirmed nonprinting colourant declarations, including unused ones.
_LINKS = {
    "resources": (
        ("ColorSpace", "spaces"),
        ("XObject", "objects"),
        ("ExtGState", "objects"),
        ("Pattern", "objects"),
        ("Shading", "objects"),
        ("Font", "fonts"),
    ),
    "object": (
        ("ColorSpace", "space"),
        ("Resources", "resources"),
        ("Group", "group"),
        ("SMask", "object"),
        ("Mask", "object"),
        ("G", "object"),  # Transparency group of a soft mask.
        ("Shading", "object"),
        ("ExtGState", "object"),
        ("Alternates", "alternates"),
    ),
    "attributes": (("Colorants", "spaces"), ("Process", "object")),
    "group": (("CS", "space"),),
    "font": (("Resources", "resources"),),  # Type 3 glyph streams.
}
_MEMBERS = {"spaces": "space", "objects": "object", "fonts": "font"}


def _ink_children(role, obj):
    """Follow drawing resources, never arbitrary metadata, page parents or stream bytes."""
    get = m.ll_pdf_dict_gets
    at = m.ll_pdf_array_get
    if role == "space":
        if not m.ll_pdf_is_array(obj):
            return
        family = m.ll_pdf_to_name(at(obj, 0))
        if family == "Separation":
            yield "colourant", at(obj, 1)
            yield "space", at(obj, 2)
        elif family in ("DeviceN", "NChannel"):
            yield "names", at(obj, 1)
            yield "space", at(obj, 2)
            yield "attributes", at(obj, 4)
        elif family in ("Indexed", "Pattern"):
            yield "space", at(obj, 1)
        elif family == "ICCBased":
            yield "space", get(at(obj, 1), "Alternate")
    elif role in ("names", "annots", "alternates"):
        for i in range(m.ll_pdf_array_len(obj)):
            item = at(obj, i)
            if role == "names":
                yield "colourant", item
            elif role == "alternates":
                yield "object", get(item, "Image")
            else:
                normal = get(get(item, "AP"), "N")
                yield ("object" if m.ll_pdf_is_stream(normal) else "objects"), normal
    elif role in _MEMBERS:
        for i in range(m.ll_pdf_dict_len(obj)):
            yield _MEMBERS[role], m.ll_pdf_dict_get_val(obj, i)
    elif m.ll_pdf_is_dict(obj):
        for key, child in _LINKS[role]:
            value = get(obj, key)
            if value:
                yield child, value


def nonprinting_ink(page):
    """Does this page declare a /None colourant? False is not proof of visible ink."""
    try:
        # Borrow only while this page and the underlying PDF remain live and
        # unmodified. A render must not scan other pages or decode image data.
        owner = page.this.pdf_page_from_fz_page().obj()
        node = owner.m_internal
        roots = (
            ("resources", m.ll_pdf_dict_gets_inheritable(node, "Resources")),
            ("group", m.ll_pdf_dict_gets(node, "Group")),
            ("annots", m.ll_pdf_dict_gets(node, "Annots")),
        )
        seen = set()
        stack = [iter(roots)]
        remaining = 4096
        while stack and remaining:
            item = next(stack[-1], None)
            if item is None:
                stack.pop()
                continue
            remaining -= 1
            role, obj = item
            if not obj:
                continue
            if role == "colourant":
                if m.ll_pdf_to_name(obj) == "None":
                    return True
                continue
            ref = m.ll_pdf_to_num(obj)
            if ref:
                if (role, ref) in seen:
                    continue
                seen.add((role, ref))
            stack.append(_ink_children(role, obj))
    except (
        m.FzErrorBase,
        RuntimeError,
        LookupError,
        ValueError,
        TypeError,
        ArithmeticError,
        AttributeError,
    ):
        # An advisory inspection must not turn a readable page into a failed render.
        return False
    return False


def require_raster(page):
    """Never burn a detected nonmarking colour into a print or exported image."""
    if nonprinting_ink(page):
        raise ValueError(
            f"Page {page.number + 1} uses nonprinting ink that could become visible. "
            "Choose a different page or range."
        )


def preflight_print(doc, index, through, cancel, progress):
    """Check a contiguous driver range in order before preparing the first sheet."""
    end = index if through is None else through
    if type(end) is not int or not 0 <= end < len(doc):
        raise ValueError("Invalid final print page.")
    step = 1 if end >= index else -1
    indices = range(index, end + step, step)
    for i, number in enumerate(indices):
        if cancel is not None:
            guard(cancel)
        require_raster(doc[number])
        if progress is not None and len(indices) > 32 and i % 32 == 0:
            progress(i + 1, len(indices))
    if cancel is not None:
        guard(cancel)
