"""Observe text paint colours without building a second per-glyph text trace."""

from math import isfinite

from pymupdf import mupdf as m

MAX_PAINTS = 4096
_UNSUPPORTED = "Cannot verify the page's text colours."


class _Paint(m.FzDevice2):
    """Mirror the paint operations counted by PyMuPDF 1.28.2 get_bboxlog.

    A single paint operation can cover many spans with the same colour.
    Only keep its log index and RGB, never glyphs or borrowed pointers.
    """

    def __init__(self, log):
        super().__init__()
        self.log = log
        self.index = 0
        self.failed = False
        self.colours = []
        self.rgb = m.FzColorspace(m.FzColorspace.Fixed_RGB)
        self.defaults = m.FzColorParams()
        self.use_virtual_fill_text()
        self.use_virtual_stroke_text()
        self.use_virtual_ignore_text()
        self.use_virtual_fill_path()
        self.use_virtual_stroke_path()
        self.use_virtual_fill_image()
        self.use_virtual_fill_image_mask()
        self.use_virtual_fill_shade()

    def _observe(self, kind, args):
        if self.failed:
            return
        # Keep exceptions inside the Python callback, then decline the page
        # once MuPDF has finished and closed this device.
        try:
            index = self.index
            if self.log[index][0] != kind:
                self.failed = True
                return
            self.index += 1
            if kind == "ignore-text":
                return
            params = args[-1]
            if params.op or params.opm:
                self.failed = True
                return
            if kind not in ("fill-text", "stroke-text"):
                return
            space, values, opacity = args[-4:-1]
            default = self.defaults.internal()
            if (
                space is None
                or values is None
                or opacity != 1
                or params.ri != default.ri
                or params.bp != default.bp
                or not m.ll_fz_colorspace_is_device(space)
                or m.ll_fz_colorspace_n(space) not in (1, 3, 4)
            ):
                self.failed = True
                return
            rgb = m.ll_fz_convert_color(space, values, self.rgb.m_internal, None, default)[:3]
            if len(rgb) != 3 or not all(isfinite(v) and 0 <= v <= 1 for v in rgb):
                self.failed = True
                return
            self.colours.append((index, rgb))
        except Exception:
            self.failed = True

    def fill_text(self, *args):
        self._observe("fill-text", args)

    def stroke_text(self, *args):
        self._observe("stroke-text", args)

    def ignore_text(self, *args):
        self._observe("ignore-text", args)

    def fill_path(self, *args):
        self._observe("fill-path", args)

    def stroke_path(self, *args):
        self._observe("stroke-path", args)

    def fill_image(self, *args):
        self._observe("fill-image", args)

    def fill_image_mask(self, *args):
        self._observe("fill-imgmask", args)

    def fill_shade(self, *args):
        self._observe("fill-shade", args)


def paint_colours(page, log):
    """Check every operation against the existing unrotated bounding-box log.

    The observer uses no coordinates and never changes Rotate. A difference
    in the operations or their order invalidates the entire colour mask.
    """
    if len(log) > MAX_PAINTS:
        raise ValueError(_UNSUPPORTED)
    cookie = m.FzCookie()
    device = _Paint(log)
    try:
        m.fz_run_page(page.this, device, m.FzMatrix(), cookie)
    finally:
        m.fz_close_device(device)
    if device.failed or device.index != len(log) or cookie.errors() or cookie.incomplete():
        raise ValueError(_UNSUPPORTED)
    return device.colours
