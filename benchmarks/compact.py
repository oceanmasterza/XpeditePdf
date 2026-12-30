"""Local lossless Save Copy trials on generated PDFs only.

Run with python -m benchmarks.compact. The independent reference is intended
for these bounded samples only. It never uses MuPDF to inspect a saved file.
"""

from contextlib import closing
from hashlib import sha256
from io import BytesIO
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import pymupdf as pdf
import pypdfium2 as pdfium
import reportlab
from PIL import Image, ImageDraw
from pypdf import PdfReader
from pypdf.generic import (
    ArrayObject,
    ByteStringObject,
    DictionaryObject,
    FloatObject,
    IndirectObject,
    NumberObject,
    StreamObject,
    TextStringObject,
)
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 16 << 20
PAPER = (360, 480)
IDENTITY = "[<000102030405060708090A0B0C0D0E0F><0F0E0D0C0B0A09080706050403020100>]"
XMP = (
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    '<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'dc:format="application/pdf" dc:identifier="Harbour 06"/>'
    "</rdf:RDF></x:xmpmeta>"
)


def _illustration():
    """An original full-bleed 216 dpi print and its JPEG counterpart."""
    image = Image.new("RGB", (1080, 1440), "#edf4ee")
    draw = ImageDraw.Draw(image)
    draw.ellipse((644, 198, 920, 474), fill="#f7bc51")
    draw.polygon(
        [(0, 568), (226, 383), (469, 545), (836, 402), (1080, 501), (1080, 890), (0, 890)],
        fill="#9ccabe",
    )
    draw.polygon(
        [(0, 457), (504, 707), (1010, 559), (1080, 565), (1080, 850), (0, 850)], fill="#3e817e"
    )
    draw.rectangle((0, 746, 1080, 1440), fill="#164a59")
    for i in range(54):
        x, y = (i * 137) % 1080, 790 + (i * 67) % 506
        draw.line((x, y, x + 44 + i % 120, y), fill="#47928b", width=3)
    draw.polygon([(319, 724), (337, 421), (401, 421), (423, 724)], fill="#f9f7e6")
    draw.rectangle((328, 450, 411, 481), fill="#c25339")
    draw.rectangle((337, 383, 401, 424), fill="#164a59")
    draw.polygon([(318, 383), (370, 344), (422, 383)], fill="#c25339")
    draw.polygon(
        [(0, 812), (182, 716), (349, 655), (462, 693), (688, 810), (0, 985)], fill="#112f43"
    )
    return image


def _write(path, payload):
    if not 0 < len(payload) < LIMIT:
        raise ValueError("Unexpected compact fixture size.")
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("xb") as out:
        out.write(payload)
    return path


def _manual(folder):
    data = BytesIO()
    c = Canvas(data, pagesize=PAPER, invariant=True, pageCompression=0, pdfVersion=(1, 4))
    c.setTitle("Tide station inventory")
    c.setAuthor("Harbour survey team")
    for i in range(100):
        c.setFillColorRGB(0.06, 0.27, 0.33)
        c.setFont("Helvetica-Bold", 17)
        c.drawString(20, 441, f"Tide station  {i + 1:03}")
        c.setFont("Helvetica", 10)
        c.drawString(
            20, 414, "Sample             Hour              Height (m)            Water (C)"
        )
        for row in range(24):
            y = 400 - row * 15
            c.setStrokeColorRGB(0.74, 0.86, 0.86)
            c.line(20, y, 340, y)
            c.setFont("Courier", 9)
            c.drawString(
                20,
                y - 11,
                f"{100 * i + row:05}        {row:02}:00          "
                f"{((row + i) % 6) / 2:.2f}             {14 + row % 7:.1f}",
            )
        c.showPage()
    c.save()
    return _write(folder / "Station inventory.pdf", data.getvalue())


def _book(folder, name, pages):
    image = _illustration()
    jpeg = BytesIO()
    image.save(jpeg, "JPEG", quality=87)
    with pdf.open() as doc:
        doc.set_metadata(
            dict(
                title="North Pier · Survey",
                author="Studio Marée",
                subject="Harbour log",
                keywords="pier, tide, 06",
            )
        )
        doc.set_xml_metadata(XMP)
        doc.xref_set_key(-1, "ID", IDENTITY)
        images = {}
        for i, mode in enumerate(pages):
            page = doc.new_page(width=PAPER[0], height=PAPER[1])
            if mode in ("rgb", "jpeg"):
                if mode not in images:
                    if mode == "rgb":
                        samples = image.tobytes()
                        pixmap = pdf.Pixmap(pdf.csRGB, *image.size, samples, 0)
                        xref = page.insert_image(page.rect, pixmap=pixmap)
                        doc.update_object(
                            xref,
                            "<< /Type /XObject /Subtype /Image /Width 1080 /Height 1440 "
                            "/ColorSpace /DeviceRGB /BitsPerComponent 8 >>",
                        )
                        doc.update_stream(xref, samples, compress=False)
                    else:
                        xref = page.insert_image(page.rect, stream=jpeg.getvalue())
                    images[mode] = xref
                else:
                    page.insert_image(page.rect, xref=images[mode])
            face = "hebo"
            if mode == "font":
                face = "Vera"
                font = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"
                page.insert_font(fontname=face, fontfile=str(font))
            ink = (0.07, 0.20, 0.28)
            page.insert_text(
                (20, 37), "N O R T H    P I E R", fontsize=16, fontname=face, color=ink
            )
            page.insert_text(
                (20, 55), f"STATION LOG    /    SHEET {i + 1:02}", fontsize=9, color=ink
            )
            if mode == "font":
                for row in range(20):
                    page.insert_text(
                        (20, 96 + row * 17),
                        f"Station {row + 1:02}    Marée haute   ·   {row + 2}.5 m",
                        fontsize=11,
                        fontname=face,
                        color=ink,
                    )
            if len(pages) > 1:
                page.insert_text((20, 458), "Next sheet  >", fontsize=11, color=(1, 1, 1))
        if len(pages) > 1:
            doc.set_toc([[1, "North Pier", 1], [2, "Light station", 2], [1, "Return route", 4]])
            for i, page in enumerate(doc):
                page.insert_link(
                    {
                        "kind": pdf.LINK_GOTO,
                        "from": pdf.Rect(16, 440, 104, 465),
                        "page": (i + 1) % len(doc),
                        "to": pdf.Point(20, 40),
                    }
                )
            doc[2].set_rotation(90)
        payload = doc.tobytes(garbage=1, no_new_id=True, raise_on_repair=True)
    return _write(folder / name, payload)


def generate(folder):
    """Return a new four-page 1.7 sample for an isolated packaged UI check."""
    return _book(Path(folder), "North Pier.pdf", ("rgb", "jpeg", "rgb", "jpeg"))


def fixtures(folder):
    folder = Path(folder)
    return dict(
        mixed=generate(folder),
        manual=_manual(folder),
        rgb=_book(folder, "Plate.pdf", ["rgb"]),
        jpeg=_book(folder, "Photograph.pdf", ["jpeg"]),
        font=_book(folder, "Soundings.pdf", ["font"]),
    )


def _graph(reader):
    """Snapshot reachable objects before pypdf flattens the inherited page keys.

    Keep the exact indirect number, generation and dictionary structure. Only
    stream length and simple Flate wrapping can differ in these fixtures.
    """
    references = {}

    def freeze(value):
        if isinstance(value, IndirectObject):
            ref = value.idnum, value.generation
            if ref not in references:
                references[ref] = None  # Cyclic /Parent, destinations and outlines.
                references[ref] = freeze(value.get_object())
            return ref
        if isinstance(value, DictionaryObject):
            keys = set(value)
            stream = None
            if isinstance(value, StreamObject):
                keys.discard("/Length")
                if value.get("/Filter") == "/FlateDecode" and "/DecodeParms" not in value:
                    keys.remove("/Filter")
                    raw = value.get_data()
                else:
                    # DCTDecode is intentionally left encoded. Re-encoding a
                    # JPEG to indistinguishable pixels must still fail.
                    raw = value._data
                stream = len(raw), sha256(raw).digest()
            return stream, {key: freeze(value.raw_get(key)) for key in sorted(keys)}
        if isinstance(value, ArrayObject):
            return [freeze(item) for item in value]
        if isinstance(value, (TextStringObject, ByteStringObject)):
            return bytes(value.original_bytes)
        if isinstance(value, (NumberObject, FloatObject)):
            return float(value)
        return str(value)

    trailer = reader.trailer
    omit = {"/Size", "/Prev", "/XRefStm"}
    if trailer.get("/Type") == "/XRef":
        omit.update(("/Type", "/W", "/Length", "/Index", "/Filter", "/DecodeParms"))
    roots = {key: freeze(trailer.raw_get(key)) for key in sorted(set(trailer) - omit)}
    return roots, references


def _reference(path):
    path = Path(path)
    if not 0 < path.stat().st_size < LIMIT:
        raise ValueError("The compact reference is only for small generated PDFs.")
    with closing(PdfReader(path, strict=True)) as reader:
        roots, objects = _graph(reader)
        text = [page.extract_text() for page in reader.pages]
        version = reader.pdf_header
    pixels = []
    with closing(pdfium.PdfDocument(path)) as document:
        if len(document) != len(text):
            raise AssertionError("PDFium and pypdf disagree on the page count.")
        for index in range(len(document)):
            with (
                closing(document[index]) as page,
                closing(page.render(scale=1, draw_annots=True)) as bitmap,
            ):
                pixels.append((bitmap.width, bitmap.height, sha256(bitmap.buffer).digest()))
    return dict(version=version, trailer=roots, objects=objects, text=text, pixels=pixels)


def _check(before, after):
    for key, value in before.items():
        if value == after[key]:
            continue
        if key == "objects":
            for ref in sorted(value.keys() | after[key].keys()):
                if value.get(ref) != after[key].get(ref):
                    raise AssertionError(f"Different PDF object {ref[0]} {ref[1]} R.")
        if key in ("text", "pixels") and len(value) == len(after[key]):
            for page, (a, b) in enumerate(zip(value, after[key], strict=True), 1):
                if a != b:
                    raise AssertionError(f"Different {key} on page {page}.")
        raise AssertionError(f"Different PDF {key}.")


def compare(original_path, result_path):
    """Fail on changed reachable objects, page text or 72 dpi PDFium pixels."""
    _check(_reference(original_path), _reference(result_path))


def trial(folder):
    """Measure fresh writer calls separately. Verify each distinct binary once."""
    print(f"PyMuPDF {pdf.__version__}   Single warm observations in milliseconds")
    print("fixture images fonts objstms original output save_ms check")
    for label, path in fixtures(folder).items():
        original = path.read_bytes()
        reference = _reference(path)
        objstms = (0, 1) if reference["version"] == "%PDF-1.7" else (0,)
        seen = {}
        for images, fonts, objects in product((0, 1), (0, 1), objstms):
            target = path.with_name(f"{label}-{images}{fonts}{objects}.pdf")
            with pdf.open(path) as doc:
                start = perf_counter()
                doc.save(
                    target,
                    garbage=1,
                    deflate=1,
                    deflate_images=images,
                    deflate_fonts=fonts,
                    use_objstms=objects,
                    no_new_id=True,
                    raise_on_repair=True,
                )
                elapsed = (perf_counter() - start) * 1000
            digest = sha256(target.read_bytes()).digest()
            if digest not in seen:
                _check(reference, _reference(target))
                seen[digest] = f"{images}{fonts}{objects}"
                result = "pass"
            else:
                result = f"identical-{seen[digest]}"
            print(
                label,
                images,
                fonts,
                objects,
                len(original),
                target.stat().st_size,
                f"{elapsed:.2f}",
                result,
            )
        if path.read_bytes() != original:
            raise AssertionError("Source bytes changed.")


if __name__ == "__main__":
    home = ROOT / "build" / "b11-mkt"
    home.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=home, prefix="compact-") as folder:
        trial(folder)
