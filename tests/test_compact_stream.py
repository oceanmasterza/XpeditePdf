"""Lossless payload checks on MuPDF's real writes and isolated corruption cases."""

import zlib
from contextlib import closing, contextmanager
from io import BytesIO
from pathlib import Path
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
import reportlab
from PIL import Image, ImageCms
from pypdf import PdfReader

from core import compact
from core.compact_stream import same_payload
from core.engine import Session

_FLATE = "/Filter /FlateDecode"
_PLAIN = b"q 1 0 0 1 0 0 cm Q\n" * 270
_ENCODED = zlib.compress(_PLAIN)


def _ref(doc, xref):
    return pdf.mupdf.pdf_new_indirect(pdf._as_pdf_document(doc), xref, 0)


def _stream(doc, data, settings=""):
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, data, compress=False)
    doc.update_object(xref, f"<< /Length {len(data)} {settings} >>")
    return _ref(doc, xref)


@pytest.mark.parametrize("disk", [False, True])
def test_native_write_real_rgb_profile_font_and_page(tmp_path, disk):
    font = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((22, 55), "Invoice 42", fontname="Vera", fontfile=str(font))
        pix = pdf.Pixmap(pdf.csRGB, 48, 16, b"\xaa\x44\x55" * 48 * 16, 0)
        image = page.insert_image(pdf.Rect(20, 70, 68, 86), pixmap=pix)
        icc = doc.get_new_xref()
        doc.update_object(icc, "<< /N 3 >>")
        doc.update_stream(icc, profile, compress=True)
        doc.xref_set_key(image, "ColorSpace", f"[/ICCBased {icc} 0 R]")
        original = doc.tobytes(no_new_id=True)

    if disk:
        path = tmp_path / "original.pdf"
        path.write_bytes(original)
        source = pdf.open(path)
    else:
        source = pdf.open(stream=original, filetype="pdf")
    options = dict(garbage=1, deflate=1, no_new_id=True)
    with source:
        if disk:
            output = tmp_path / "compact.pdf"
            source.save(output, **options)
            staged = pdf.open(output)
        else:
            staged = pdf.open(stream=source.tobytes(**options), filetype="pdf")
        with staged:
            streams = [i for i in range(1, staged.xref_length()) if staged.xref_is_stream(i)]
            assert {image, icc, *source[0].get_contents()} <= set(streams)
            assert any(source.xref_stream(i) == font.read_bytes() for i in streams)
            assert source.xref_get_key(icc, "Filter") == ("name", "/FlateDecode")
            assert source.xref_get_key(image, "Filter")[0] == "null"
            assert staged.xref_get_key(image, "Filter") == ("name", "/FlateDecode")
            assert staged.xref_stream_raw(icc) == source.xref_stream_raw(icc)
            buffer = bytearray(1019)
            for i in streams:
                assert same_payload(_ref(source, i), _ref(staged, i), buffer, Event()) is None


@pytest.mark.parametrize("data", [b"", b"q Q", b"0" * 65536, b"0" * 200000])
def test_flate_boundaries_on_resident_streams(data):
    with pdf.open() as left, pdf.open() as right:
        before = _stream(left, data)
        after = _stream(right, zlib.compress(data), _FLATE)
        assert same_payload(before, after, bytearray(257), Event()) is None


def test_single_filter_normalized_by_writer():
    with pdf.open() as source:
        page = source.new_page()
        ref = _stream(source, _ENCODED, "/Filter [/FlateDecode] /DecodeParms [<</Predictor 1>>]")
        number = pdf.mupdf.pdf_to_num(ref)
        page.set_contents(number)
        with pdf.open(stream=source.tobytes(garbage=1, deflate=1, no_new_id=True)) as staged:
            assert staged.xref_get_key(number, "Filter") == ("name", "/FlateDecode")
            assert same_payload(ref, _ref(staged, number), bytearray(4096), Event()) is None


@pytest.mark.parametrize(
    "changed",
    [
        _ENCODED[:-1],
        _ENCODED[:-1] + bytes([_ENCODED[-1] ^ 1]),
        _ENCODED + b"\0",
        _ENCODED + zlib.compress(b""),
        zlib.compress(_PLAIN[:-1]),
        zlib.compress(_PLAIN + b" "),
        zlib.compress(b"Q" + _PLAIN[1:]),
        b"",
    ],
)
def test_rejects_damaged_new_flate(changed):
    with pdf.open() as left, pdf.open() as right:
        before = _stream(left, _PLAIN)
        after = _stream(right, changed, _FLATE)
        with pytest.raises(ValueError):
            same_payload(before, after, bytearray(len(_ENCODED)), Event())


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("", _FLATE + " /DecodeParms << /Predictor 12 >>"),
        ("", _FLATE + " /DP << /Predictor 12 >>"),
        ("", "/Filter [/FlateDecode /FlateDecode]"),
        ("", "/Filter /DCTDecode"),
        ("/F (external.bin)", _FLATE),
        (_FLATE, ""),
        (_FLATE, _FLATE + " /DecodeParms << /Predictor 2 >>"),
        ("/Filter [/ASCII85Decode /FlateDecode]", "/Filter [/FlateDecode /ASCII85Decode]"),
        ("/Filter /DCTDecode", "/Filter /JPXDecode"),
    ],
)
def test_rejects_changed_filters_or_active_parameters(old, new):
    with pdf.open() as left, pdf.open() as right:
        before = _stream(left, _ENCODED if old.startswith("/Filter") else _PLAIN, old)
        after = _stream(right, _ENCODED, new)
        with pytest.raises(ValueError):
            same_payload(before, after, bytearray(64), Event())


@pytest.mark.parametrize("columns", [51, 53, 52 + (1 << 32), 52 - (1 << 32), "52.0"])
def test_checks_nested_indirect_parameters_even_with_same_raw_bytes(columns):
    def fixture(doc, columns):
        ref = doc.get_new_xref()
        doc.update_object(ref, f"<< /Predictor 12 /Columns {columns} >>")
        keys = f"/Filter [/ASCII85Decode /FlateDecode] /DecodeParms [null {ref} 0 R]"
        return _stream(doc, b"~>", keys)

    with pdf.open() as left, pdf.open() as right:
        before = fixture(left, 52)
        after = fixture(right, columns)
        with pytest.raises(ValueError):
            same_payload(before, after, bytearray(64), Event())


@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("delta", [-1, 1, 1 << 32])
def test_mismatched_physical_length_on_either_side(staged, delta):
    with pdf.open() as left, pdf.open() as right:
        before = _stream(left, _PLAIN)
        after = _stream(right, _ENCODED, _FLATE)
        doc, ref, data = (right, after, _ENCODED) if staged else (left, before, _PLAIN)
        doc.xref_set_key(pdf.mupdf.pdf_to_num(ref), "Length", str(len(data) + delta))
        with pytest.raises(ValueError):
            same_payload(before, after, bytearray(256), Event())


def test_unchanged_filter_chain_still_checks_each_encoded_byte():
    keys = "/Filter [/ASCII85Decode /FlateDecode] /DecodeParms [null null]"
    with pdf.open() as left, pdf.open() as right:
        before = _stream(left, b"9jqo^~>", keys)
        after = _stream(right, b"9jqo^~>", keys)
        assert same_payload(before, after, bytearray(3), Event()) is None
        changed = _stream(right, b"9jpo^~>", keys)
        with pytest.raises(ValueError):
            same_payload(before, changed, bytearray(3), Event())


def test_rejects_reencoded_stream_even_with_the_same_decoded_bytes():
    with pdf.open() as left, pdf.open() as right:
        before = _stream(left, _ENCODED, _FLATE)
        other = zlib.compress(_PLAIN, level=0)
        assert other != _ENCODED
        after = _stream(right, other, _FLATE)
        with pytest.raises(ValueError):
            same_payload(before, after, bytearray(128), Event())


@pytest.mark.parametrize("interrupt", [True, False])
def test_expansion_bounded_and_cancellable_within_one_compressed_chunk(monkeypatch, interrupt):
    cancel = Event()
    sizes = []
    real = zlib.decompressobj()

    class Meter:
        def __getattr__(self, name):
            return getattr(real, name)

        def decompress(self, chunk, limit):
            assert 0 < limit <= 65536
            data = real.decompress(chunk, limit)
            sizes.append(len(data))
            if interrupt:
                cancel.set()
            return data

    with pdf.open() as left, pdf.open() as right:
        before = _stream(left, b"a" * 71000)
        after = _stream(right, zlib.compress(b"a" * 500000), _FLATE)
        monkeypatch.setattr(zlib, "decompressobj", Meter)
        with pytest.raises(InterruptedError if interrupt else ValueError):
            same_payload(before, after, bytearray(65536), cancel)
        assert sum(sizes) == (65536 if interrupt else 71001)


def _scan(width=248, height=80, mask=False, pad=0):
    """One-bit stripes and a distinct right edge, with explicit raw scanlines."""
    last = (0xAA & ~((1 << (-width % 8)) - 1)) | pad
    data = b"".join(
        bytes([0 if row // 10 % 4 == 0 else 255]) * ((width - 1) // 8) + bytes([last])
        for row in range(height)
    )
    mode = "/ImageMask true" if mask else "/ColorSpace /DeviceGray /BitsPerComponent 1"
    settings = f"/Type /XObject /Subtype /Image /Width {width} /Height {height} {mode}"
    with pdf.open() as doc:
        page = doc.new_page(width=width, height=height)
        image = pdf.mupdf.pdf_to_num(_stream(doc, data, settings))
        doc.xref_set_key(page.xref, "Resources", f"<< /XObject << /Scan {image} 0 R >> >>")
        program = f"q 1 0 0 rg {width} 0 0 {height} 0 0 cm /Scan Do Q".encode()
        page.set_contents(pdf.mupdf.pdf_to_num(_stream(doc, program)))
        return doc.tobytes(no_new_id=True), image, data


@contextmanager
def _fax_pair(**kwargs):
    original, number, _ = _scan(**kwargs)
    with pdf.open(stream=original) as left:
        encoded = left.tobytes(garbage=1, deflate=1, no_new_id=True)
        with pdf.open(stream=encoded) as right:
            assert right.xref_get_key(number, "Filter") == ("name", "/CCITTFaxDecode")
            yield _ref(left, number), right, number


@pytest.mark.parametrize("mask", [False, True])
def test_operational_fax_export_verified_by_pypdf_tiff_and_pdfium(tmp_path, mask):
    original, _, samples = _scan(mask=mask)
    src, dst = tmp_path / "Scan.pdf", tmp_path / "Smaller.pdf"
    src.write_bytes(original)
    with closing(Session(src)) as session:
        result = compact.save(
            session, Event(), lambda *_: None, path=dst, revision=session.revision
        )
    assert result == dict(original=len(original), written=dst.stat().st_size)
    assert 0 < result["written"] < len(original)
    assert src.read_bytes() == original
    parsed = PdfReader(dst, strict=True)
    image = parsed.pages[0]["/Resources"]["/XObject"]["/Scan"]
    assert image["/Filter"] == "/CCITTFaxDecode"
    assert image["/DecodeParms"] == {"/K": -1, "/Columns": 248}
    assert bool(image.get("/ImageMask", False)) == mask
    with Image.open(BytesIO(image.get_data()), formats=["TIFF"]) as decoded:
        assert decoded.mode == "1" and decoded.size == (248, 80)
        assert decoded.tobytes() == samples
    with pdfium.PdfDocument(src) as left, pdfium.PdfDocument(dst) as right:
        before = left[0].render(scale=1).to_pil().convert("RGB")
        after = right[0].render(scale=1).to_pil().convert("RGB")
        assert before.getpixel((1, 3)) == ((255, 0, 0) if mask else (0, 0, 0))
        assert before.getpixel((1, 12)) == (255, 255, 255)
        assert before.tobytes() == after.tobytes()


@pytest.mark.parametrize("pad", [0, 7])
def test_fax_declines_partial_bytes_even_when_visible_bits_match(pad):
    with _fax_pair(width=245, pad=pad) as (before, doc, number):
        with pytest.raises(ValueError):
            same_payload(before, _ref(doc, number), bytearray(128), Event())


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("DecodeParms", "<< /K -1 /Columns 248 /BlackIs1 true >>"),
        ("DecodeParms", "<< /K -1 /Columns 248 /BlackIs1 false >>"),
        ("DecodeParms", "<< /K -1 /Columns 248 /Unknown null >>"),
        ("DecodeParms", "<< /K -1 /Columns 248 /Rows 80 >>"),
        ("DecodeParms", "<< /K -1 /Columns 247 >>"),
        ("DecodeParms", "<< /K -1 /Columns 4294967544 >>"),
        ("DecodeParms", "<< /K 0 /Columns 248 >>"),
        ("DecodeParms", "<< /K -1 /Columns 248.0 >>"),
        ("Filter", "[/CCITTFaxDecode]"),
        ("BitsPerComponent", "8"),
        ("ColorSpace", "/DeviceRGB"),
        ("ImageMask", "true"),
        ("Height", "79"),
        ("Width", "65544"),
        ("Subtype", "/Form"),
    ],
)
def test_fax_requires_writer_parameters_and_bilevel_shape(key, value):
    with _fax_pair() as (before, doc, number):
        doc.xref_set_key(number, key, value)
        with pytest.raises(ValueError):
            same_payload(before, _ref(doc, number), bytearray(128), Event())


@pytest.mark.parametrize("damage", ["truncated", "joined", "trailing", "padding", "pixels"])
def test_fax_rejects_missing_termination_extra_and_different_pixels(damage):
    with _fax_pair() as (before, doc, number):
        encoded = doc.xref_stream_raw(number)
        if damage == "pixels":
            changed = bytearray(doc.xref_stream(number))
            changed[47] ^= 1
            doc.update_stream(number, changed, compress=False)
            with pdf.open(stream=doc.tobytes(deflate=1)) as other:
                encoded = other.xref_stream_raw(number)
        else:
            encoded = {
                "truncated": encoded[:-1],
                "joined": encoded + encoded,
                "trailing": encoded + b"\0",
                "padding": encoded[:-1] + bytes([encoded[-1] | 1]),
            }[damage]
        doc.update_stream(number, encoded, compress=False)
        doc.xref_set_key(number, "Filter", "/CCITTFaxDecode")
        doc.xref_set_key(number, "DecodeParms", "<< /K -1 /Columns 248 >>")
        with pytest.raises(ValueError):
            same_payload(before, _ref(doc, number), bytearray(47), Event())


@pytest.mark.parametrize("height", [79, 81])
def test_fax_requires_exact_decoded_row_count(height):
    original, number, _ = _scan()
    with pdf.open(stream=original) as source, _fax_pair(height=height) as (_, doc, image):
        # Both dictionaries say 80 rows, but the valid G4 payload has fewer or more.
        doc.xref_set_key(image, "Height", "80")
        with pytest.raises(ValueError):
            same_payload(_ref(source, number), _ref(doc, image), bytearray(65536), Event())


def test_fax_split_bit_marker_and_cancel_during_native_decode(monkeypatch):
    with _fax_pair() as (before, doc, number):
        after = _ref(doc, number)
        assert same_payload(before, after, bytearray(1), Event()) is None
        cancel = Event()
        real = pdf.mupdf.pdf_open_stream
        reads = []

        class Reader:
            def __init__(self, ref):
                self.stream = real(ref)

            def fz_read(self, buf, size):
                reads.append(size)
                cancel.set()
                return self.stream.fz_read(buf, size)

        monkeypatch.setattr(pdf.mupdf, "pdf_open_stream", Reader)
        with pytest.raises(InterruptedError):
            same_payload(before, after, bytearray(71), cancel)
        assert reads == [71]
