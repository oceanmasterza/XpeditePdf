"""Conservative text-only decoding on plain image sheets in large PDFs.

MuPDF needs image geometry to place replacement text from accessibility
markup. Ask the same native interpreter to report any metatext, including
indirect properties and structure-tree lookups, before skipping images.
"""

from pymupdf import mupdf as m


class _Markup(m.FzDevice2):
    def __init__(self):
        super().__init__()
        self.seen = False
        self.use_virtual_begin_metatext()

    def begin_metatext(self, ctx, kind, text):
        self.seen = True


def _plain_images(page):
    """Exclude appearance streams, nested forms, patterns and soft masks."""
    if page.pdf_first_annot() or m.pdf_first_widget(page):
        return False
    resources = page.pdf_page_resources()
    images = resources.pdf_dict_gets("XObject")
    if not 1 <= images.pdf_dict_len() <= 32:
        return False
    if resources.pdf_dict_len() > 4:
        return False
    for i in range(resources.pdf_dict_len()):
        key = resources.pdf_dict_get_key(i).pdf_to_name()
        if key not in ("Font", "XObject", "ColorSpace", "ProcSet"):
            return False
    fonts = resources.pdf_dict_gets("Font")
    if fonts.pdf_dict_len() > 32:
        return False
    for i in range(fonts.pdf_dict_len()):
        subtype = fonts.pdf_dict_get_val(i).pdf_dict_gets("Subtype").pdf_to_name()
        if subtype not in ("Type0", "Type1", "TrueType", "MMType1"):
            return False
    for i in range(images.pdf_dict_len()):
        obj = images.pdf_dict_get_val(i)
        if (
            not obj.pdf_is_stream()
            or obj.pdf_dict_gets("Subtype").pdf_to_name() != "Image"
            or not obj.pdf_dict_gets("SMask").pdf_is_null()
            or not obj.pdf_dict_gets("Mask").pdf_is_null()
        ):
            return False
    return True


def _run(source, device):
    cookie = m.FzCookie()
    m.fz_enable_device_hints(device, m.FZ_DONT_DECODE_IMAGES)
    m.fz_run_page(source, device, m.FzMatrix(1, 0, 0, 1, 0, 0), cookie)
    m.fz_close_device(device)
    return not cookie.errors() and not cookie.incomplete()


def has_labels(source):
    """Treat incomplete interpretation as a possible accessible label."""
    detector = _Markup()
    return not _run(source, detector) or detector.seen


def text_only(source, page, flags):
    """Return a native text page or defer to the standard search device."""
    if not _plain_images(page):
        return None
    if has_labels(source):
        return None
    text = m.FzStextPage(m.fz_bound_page(source))
    if _run(source, m.fz_new_stext_device(text, m.FzStextOptions(flags))):
        return text
    return None
