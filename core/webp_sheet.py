"""Supply RGB and opacity separately to MuPDF to avoid premultiplication round trips."""

from io import BytesIO

import pymupdf as pdf
from PIL import Image

from .engine import guard


def _png(image):
    with BytesIO() as data:
        image.info.clear()
        image.save(data, "PNG", compress_level=1)
        return data.getvalue()


def _split(encoded, cancel):
    # Only the upright, checked PNG snapshot from the import worker is allowed here.
    with Image.open(BytesIO(encoded), formats=["PNG"]) as image:
        if image.mode == "RGB":
            return encoded, None
        if image.mode != "RGBA":
            raise ValueError("Cannot verify the WebP colour channels.")
        with image.getchannel("A") as alpha:
            mask = _png(alpha)
        guard(cancel)
        with image.convert("RGB") as rgb:
            return _png(rgb), mask


def insert(sheet, dimensions, encoded, cancel):
    guard(cancel)
    stream, mask = _split(encoded, cancel)
    guard(cancel)
    width, height = dimensions
    page = sheet.new_page(width=width, height=height)
    ref = page.insert_image(page.rect, stream=stream, mask=mask, keep_proportion=False)
    # WebP with an embedded ICC profile is refused before normalization.
    # Do not attach a synthetic profile derived from the intermediate PNG.
    sheet.xref_set_key(ref, "ColorSpace", "/DeviceRGB")
    if mask is not None:
        kind, value = sheet.xref_get_key(ref, "SMask")
        if kind != "xref":
            raise ValueError("Cannot verify the WebP opacity mask.")
        mask_ref = int(value.split()[0])
        sheet.xref_set_key(mask_ref, "ColorSpace", "/DeviceGray")
    guard(cancel)
    return ref


def replacement_ref(document, encoded, cancel):
    # Graft only the image and its mask. Registering a temporary drawing on
    # the actual page would affect other resources and placement indices.
    m = pdf.mupdf
    with pdf.open() as scratch:
        xref = insert(scratch, (72, 72), encoded, cancel)
        image = m.pdf_new_indirect(pdf._as_pdf_document(scratch), xref, 0)
        result = m.pdf_graft_object(pdf._as_pdf_document(document), image)
        guard(cancel)
        return result
