"""Bounded in-memory page filter for successive native text searches.

Keep a conservative UTF-8 filter. Fold only ASCII case and drop whitespace
equivalents from both inputs, following the pinned native scanner. Native search is
authoritative on every candidate. Only complete blocks can be skipped.
"""

import re
import string
from array import array
from sys import getsizeof

import pymupdf as pdf

from .page_objects import page_search, page_textpage

# Match Page.search_for in pinned PyMuPDF. TEXTFLAGS_SEARCH does not have
# the same preserve-ligatures and clipping behaviour in this release.
FLAGS = (
    pdf.TEXT_DEHYPHENATE
    | pdf.TEXT_PRESERVE_WHITESPACE
    | pdf.TEXT_PRESERVE_LIGATURES
    | pdf.TEXT_MEDIABOX_CLIP
)
BLOCK = 128
IMAGE_PAGE_BYTES = 64 * 1024
MAX_MATCHING_PAGES = 2048
BUDGET = 16 * 1024**2
_KEEP = (string.ascii_letters + string.digits).encode("ascii")
_DROP = bytes(n for n in range(128) if n not in _KEEP)
_UPPER = bytes(range(256)).upper()
_INVALID_ESCAPE = re.compile(rb"\\(?!u[0-9a-f]{4}|U[0-9a-f]{8})")


def token(query):
    if "\x00" in query:
        return b""
    if query.isascii():
        return query.encode("ascii").translate(_UPPER, _DROP)
    # PyMuPDF 1.28.2 extra.i::find_string can begin on a UTF-8 continuation
    # byte. A literal replacement-character query can match that invalid rune.
    if "\ufffd" in query:
        return b""
    compact = query.replace("\xa0", "").replace("\u2028", "").replace("\u2029", "")
    try:
        return compact.encode("utf8").translate(_UPPER, _DROP)
    except UnicodeError:
        return b""


def _escaped_key(raw):
    # JM_append_rune encodes literal backslashes as u005c escapes.
    # Decode the binding's spelling exactly once, never interpret the result.
    if _INVALID_ESCAPE.search(raw):
        return b""
    try:
        return token(raw.decode("raw_unicode_escape"))
    except (LookupError, UnicodeError):
        return b""


class PageIndex:
    def __init__(self, count, budget=BUDGET, *, file_bytes=0):
        self.image_heavy = file_bytes >= IMAGE_PAGE_BYTES * count
        # Pairs of byte offsets. Zero means unvisited or unindexable. Reserve
        # space for bytearray growth. Larger documents fall back to native scans.
        self.pages = min(count, budget // 16)
        self.spans = array("I", [0]) * (2 * self.pages)
        # Three words per block track the indexed page count and the byte
        # interval containing its keys. Interleaved blocks use per-page
        # checks so no query scans the full byte buffer once per block.
        self.blocks = array("I", [0]) * (3 * ((self.pages + BLOCK - 1) // BLOCK))
        self.data = bytearray(1)
        self.matrix = pdf.Matrix(1, 1)
        self.options = None
        self.last_query = None
        self.membership = None
        self.limit = max(
            0,
            (budget - getsizeof(self.spans) - getsizeof(self.blocks) - self.pages - 1024) * 4 // 5,
        )

    def excludes(self, index, key):
        if not key or not 0 <= index < self.pages:
            return False
        begin = self.spans[index * 2]
        return bool(begin) and self.data.find(key, begin, self.spans[index * 2 + 1]) < 0

    def matching_pages(self, start, end, query):
        """Replay only a fully resolved interval for the exact page-list query."""
        known = self.membership
        if known is None or query != self.last_query or not 0 <= start < end <= self.pages:
            return None
        if known.find(0, start, end) >= 0:
            return None
        if known.find(1, start, end) < 0:
            return range(start, end)
        return [i for i in range(start, end) if known[i] == 2]

    def excludes_block(self, start, key):
        """Call only at a block boundary and only for a full block."""
        if not key or start < 0 or start + BLOCK > self.pages or start % BLOCK:
            return False
        pos = 3 * (start // BLOCK)
        return (
            self.blocks[pos] == BLOCK
            and self.data.find(key, self.blocks[pos + 1], self.blocks[pos + 2]) < 0
        )

    def _record(self, index, raw):
        slot = index * 2
        if self.spans[slot + 1]:
            return
        # The binding escapes Unicode as backslash-u sequences. An end
        # without a beginning records an unfilterable page.
        self.spans[slot + 1] = 1
        if not raw.isascii() or b"\0" in raw:
            return
        if b"\\" in raw:
            # A page with huge escaped text can expand into a much larger
            # Unicode string. Bypass filtering and use the native matcher.
            if len(raw) > min(self.limit, 2 * 1024**2):
                return
            compact = _escaped_key(raw)
            if not compact:
                return
        else:
            compact = raw.translate(_UPPER, _DROP)
        start = len(self.data)
        if start + len(compact) > self.limit:
            return
        self.data.extend(compact)
        self.spans[slot] = start
        self.spans[slot + 1] = len(self.data)
        pos = 3 * (index // BLOCK)
        if not self.blocks[pos]:
            self.blocks[pos + 1] = start
        elif self.blocks[pos + 2] != start:
            self.blocks[pos] = BLOCK + 1
            return
        self.blocks[pos + 2] = len(self.data)
        self.blocks[pos] += 1

    def _content(self, doc, index):
        if self.options is None:
            self.options = pdf.mupdf.FzStextOptions(FLAGS)
        return pdf.mupdf.FzStextPage(doc.this, index, self.options)

    def _extract(self, doc, index):
        if not self.image_heavy:
            # MuPDF's page-number constructor runs page contents only. Check
            # the actual PDF dictionary before omitting annotation appearances.
            # Never use borrowed objects across a page load or mutation.
            m = pdf.mupdf
            owner = m.ll_pdf_specifics(doc.this.m_internal)
            node = m.ll_pdf_lookup_page_obj(owner, index)
            if node and not m.ll_pdf_dict_get(node, m.PDF_ENUM_NAME_Annots.m_internal):
                rotation = m.ll_pdf_dict_gets_inheritable(node, "Rotate")
                if not rotation or (m.ll_pdf_is_int(rotation) and m.ll_pdf_to_int64(rotation) == 0):
                    return self._content(doc, index)
        return self._device(doc, index)

    def _unturned(self, source, page, angle):
        # Give the device upright bounds and undo the native rotation
        # before it draws. A NoRotate appearance is transformed separately.
        m = pdf.mupdf
        node = page.obj()
        if m.pdf_dict_gets(node, "Annots").m_internal:
            return None
        box, transform = m.FzRect(), m.FzMatrix()
        m.pdf_page_obj_transform(node, box, transform)
        w, h = box.x1 - box.x0, box.y1 - box.y0
        if angle == 90:
            rotate = (0, -1, 1, 0, 0, h)
        elif angle == 180:
            rotate = (-1, 0, 0, -1, w, h)
        elif angle == 270:
            rotate = (0, 1, -1, 0, w, 0)
        else:
            return None
        # Only use the fast path if the native float transform agrees
        # exactly with a zero-rotation, unscaled PDF page.
        upright = m.fz_concat(transform, m.FzMatrix(*rotate))
        if (upright.a, upright.b, upright.c, upright.d, upright.e, upright.f) != (
            1,
            0,
            0,
            -1,
            -box.x0,
            box.y1,
        ):
            return None
        native = pdf.extra.page_get_textpage(source, (0, 0, w, h), FLAGS, rotate)
        return m.FzStextPage(native)

    def _device(self, doc, index):
        # Use the same page device as Page.get_textpage in PyMuPDF 1.28.2.
        # The simpler page-number buffer omits comments and widget text.
        source = doc.this.fz_load_page(index)
        page = source.pdf_page_from_fz_page()
        if angle := pdf.JM_page_rotation(page):
            return self._unturned(source, page, angle)
        if self.image_heavy:
            from .search_images import text_only

            text = text_only(source, page, FLAGS)
            if text is not None:
                return text
        native = pdf.extra.page_get_textpage(source, None, FLAGS, self.matrix)
        return pdf.mupdf.FzStextPage(native)

    def _remember(self, index, text):
        buffer = pdf.mupdf.fz_new_buffer(256)
        pdf.JM_print_stext_page_as_text(buffer, text)
        self._record(index, pdf.mupdf.fz_buffer_extract(buffer))

    def lookup(self, doc, index, query, key, pages_only):
        # Reserve one byte per covered sheet for one exact Find pages query.
        # Unknown, miss and match are distinct. A highlighted hit always
        # needs current native geometry, even after a positive page search.
        if pages_only and 0 <= index < self.pages and self.limit and len(query) <= 128:
            if query != self.last_query:
                self.membership = bytearray(self.pages)
                self.last_query = query
            if not self.membership[index]:
                self.membership[index] = 2 if self._lookup(doc, index, query, key, True) else 1
            return self.membership[index] == 2
        return self._lookup(doc, index, query, key, pages_only)

    def _lookup(self, doc, index, query, key, pages_only):
        """Use native results for every possible hit, reusing a fresh text page."""
        record = (
            index < self.pages and not self.spans[2 * index + 1] and len(self.data) < self.limit
        )
        # Indexed candidates also need a fresh native text page. Use the
        # same device for repeat hits so a second search does not fall back
        # to the binding's rotation setter merely because a key was cached.
        indexed = index < self.pages and bool(self.spans[index * 2])
        if record or indexed or self.image_heavy or not key:
            try:
                text = self._device(doc, index) if indexed else self._extract(doc, index)
                if text is None:
                    return self.search(doc[index], index, query)
                if record:
                    self._remember(index, text)
            except (AttributeError, ImportError, RuntimeError, TypeError, ValueError):
                # If an optional low-level binding is unavailable or refuses
                # a page, leave all searching to the standard high-level API.
                if record:
                    self.spans[index * 2 + 1] = 1
            else:
                if self.excludes(index, key):
                    return []
                if pages_only:
                    return pdf.JM_search_stext_page(text, query)
                return pdf.TextPage(text).search(query, quads=False)
        page = doc[index]
        if pages_only:
            return pdf.JM_search_stext_page(page_textpage(page, flags=FLAGS).this, query)
        return page_search(page, query)

    def search(self, page, index, query):
        """Index from an existing page, including the native rotation fallback."""
        if not 0 <= index < self.pages or self.spans[index * 2 + 1] or len(self.data) >= self.limit:
            return page_search(page, query)
        text = page_textpage(page, flags=FLAGS)
        hits = text.search(query, quads=False)
        self._remember(index, text.this)
        return hits
