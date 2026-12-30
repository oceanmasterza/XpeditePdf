"""Conservative colour-space checks on synthetic pages, never a printer or speech API."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest
from reportlab.lib.colors import CMYKColorSep
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session
from core.ink import check_ink, nonprinting_ink
from core.read_aloud import read
from core.table_export import inspect
from core.word_layout import layout
from tests.test_word_grid import _objects


def _ticket(spot):
    out = BytesIO()
    c = Canvas(out, pagesize=(260, 130), invariant=True)
    c.setLineWidth(0.6)
    c.grid([20, 130, 240], [110, 70, 30])
    c.setFont("Helvetica", 12)
    c.drawString(35, 84, "Ticket")
    c.drawString(145, 84, "Quantity")
    c.drawString(145, 42, "42")
    c.drawString(35, 42, "1234")
    if spot:
        c.setFillColor(CMYKColorSep(0, 0, 0, 1, spotName="None"))
        c.drawString(62, 42, "5678")
    c.showPage()
    c.save()
    return out.getvalue()


def _pixels(data, scale):
    with closing(pdfium.PdfDocument(data)) as doc, closing(doc[0]) as page:
        with closing(page.render(scale=scale)) as bitmap:
            return bitmap.to_pil().tobytes()


def _wrapper(data):
    # show_pdf_page places the content inside two nested Form XObjects.
    with pdf.open(stream=data) as source, pdf.open() as target:
        page = target.new_page(width=260, height=130)
        page.show_pdf_page(page.rect, source)
        return target.tobytes()


@pytest.mark.parametrize("nested", [False, True])
def test_nonmarking_digits_are_identical_to_visible_prefix_in_pdfium(nested):
    normal, extra = _ticket(False), _ticket(True)
    if nested:
        normal, extra = _wrapper(normal), _wrapper(extra)
    for scale in (1, 2, 4):
        assert _pixels(extra, scale) == _pixels(normal, scale)
    with pdf.open(stream=normal) as doc:
        assert not nonprinting_ink(doc[0])
        assert check_ink(doc[0], Event()) is None
    with pdf.open(stream=extra) as doc:
        before = _objects(doc)
        assert nonprinting_ink(doc[0])
        assert "5678" in doc[0].get_text()
        with pytest.raises(ValueError, match="Spot"):
            check_ink(doc[0], Event())
        assert not doc.is_dirty and _objects(doc) == before


@pytest.mark.parametrize("spot", [False, True])
def test_same_decision_for_table_word_and_read_aloud(tmp_path, monkeypatch, spot):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    data = _ticket(spot)
    src = tmp_path / "Ticket.pdf"
    src.write_bytes(data)
    cancel = Event()
    with closing(Session(src)) as session:
        target = dict(index=0, revision=session.revision)
        if spot:
            with pytest.raises(ValueError, match="visible"):
                inspect(session, cancel, lambda *_: None, **target)
            with pytest.raises(ValueError, match="Spot"):
                layout(session.doc[0], cancel)
            with pytest.raises(ValueError, match="visibility"):
                read(session, cancel, **target)
        else:
            preview, _ = inspect(session, cancel, lambda *_: None, **target)
            assert preview["tables"][0]["rows"][1] == ["1234", "42"]
            assert layout(session.doc[0], cancel)[1]
            assert "1234" in " ".join(read(session, cancel, **target)["chunks"])
    assert src.read_bytes() == data


def _ref(doc, value, *, stream=False):
    ref = doc.get_new_xref()
    doc.update_object(ref, value)
    if stream:
        doc.update_stream(ref, b"q Q")
    return f"{ref} 0 R"


def _nested(count, space, *, inherit=False):
    with pdf.open() as doc:
        page = doc.new_page()
        # Names in the file can be escaped. Resource names are arbitrary.
        colors = _ref(doc, f"<< /Registration {_ref(doc, space)} >>")
        current = _ref(doc, f"<< /ColorSpace {colors} >>")
        for _ in range(count):
            form = _ref(
                doc,
                f"<< /Subtype /Form /BBox [0 0 10 10] /Resources {current} >>",
                stream=True,
            )
            current = _ref(doc, f"<< /XObject << /A {form} /Alias {form} >> >>")
        owner = page.xref
        if inherit:
            owner = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
            obj = pdf.mupdf.pdf_lookup_page_obj(pdf._as_pdf_document(doc), 0)
            pdf.mupdf.pdf_dict_dels(obj, "Resources")
        doc.xref_set_key(owner, "Resources", current)
        return doc.tobytes()


@pytest.mark.parametrize("inherit", [False, True])
@pytest.mark.parametrize("depth", [0, 3])
def test_resolved_inherited_and_nested_forms(inherit, depth):
    for space in ("[/Separa#74ion /N#6Fne /DeviceRGB <<>>]", "/DeviceRGB"):
        with pdf.open(stream=_nested(depth, space, inherit=inherit)) as doc:
            before = _objects(doc)
            assert nonprinting_ink(doc[0]) == space.startswith("[")
            if space.startswith("["):
                with pytest.raises(ValueError, match="Spot"):
                    check_ink(doc[0], Event())
            else:
                assert check_ink(doc[0], Event()) is None
            assert not doc.is_dirty and _objects(doc) == before


@pytest.mark.parametrize(
    "space",
    [
        "[/DeviceN [/Black /None] /DeviceCMYK <<>>]",
        "[/Indexed [/Separation /None /DeviceRGB <<>>] 1 <0001>]",
        "[/Pattern /DeviceCMYK]",
        "[/Unknown]",
        "[]",
        "(DeviceRGB)",
    ],
)
def test_decline_unverified_families(space):
    with pdf.open(stream=_nested(1, space)) as doc, pytest.raises(ValueError):
        check_ink(doc[0], Event())


def test_icc_profile_alternate_and_unrelated_names():
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((20, 35), "/Separation /None /DeviceN")
        resources = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
        for alternate in ("/DeviceRGB", "[/Separation /None /DeviceRGB <<>>]"):
            ref = _ref(doc, f"<< /N 3 /Alternate {alternate} >>", stream=True)
            doc.xref_set_key(resources, "ColorSpace", f"<< /DeviceN [/ICCBased {ref}] >>")
            assert nonprinting_ink(page) == alternate.startswith("[")
            if alternate.startswith("["):
                with pytest.raises(ValueError, match="Spot"):
                    check_ink(page, Event())
            else:
                assert check_ink(page, Event()) is None


@pytest.mark.parametrize("where", ["type3", "appearance", "shading", "group", "mask", "pattern"])
def test_related_drawing_resources(where):
    with pdf.open() as doc:
        page = doc.new_page()
        spot = "[/Separation /None /DeviceCMYK <<>>]"
        nested = f"<< /ColorSpace << /Ink {spot} >> >>"
        if where == "group":
            doc.xref_set_key(page.xref, "Group", f"<< /S /Transparency /CS {spot} >>")
        elif where == "appearance":
            form = _ref(doc, f"<< /Subtype /Form /Resources {nested} >>", stream=True)
            doc.xref_set_key(page.xref, "Annots", f"[<< /AP << /N << /On {form} >> >> >>]")
        else:
            value = {
                "type3": f"/Font << /F1 << /Subtype /Type3 /Resources {nested} >> >>",
                "shading": f"/Shading << /S << /ColorSpace {spot} >> >>",
                "mask": "/ExtGState << /G << /SMask << /S /Luminosity >> >> >>",
                "pattern": f"/Pattern << /P << /Resources {nested} >> >>",
            }[where]
            doc.xref_set_key(page.xref, "Resources", f"<< {value} >>")
        with pytest.raises(ValueError):
            check_ink(page, Event())


def test_resource_depth_count_and_cancellation():
    with pdf.open(stream=_nested(17, "/DeviceGray")) as doc:
        with pytest.raises(ValueError, match="too many"):
            check_ink(doc[0], Event())
    with pdf.open() as doc:
        page = doc.new_page()
        spaces = " ".join(f"/C{i} /DeviceRGB" for i in range(4097))
        doc.xref_set_key(page.xref, "Resources", f"<< /ColorSpace << {spaces} >> >>")
        with pytest.raises(ValueError, match="too many"):
            check_ink(page, Event())
    with pdf.open(stream=_nested(3, "/DeviceRGB")) as doc:
        cancel = Event()
        cancel.set()
        with pytest.raises(InterruptedError):
            check_ink(doc[0], cancel)


@pytest.mark.parametrize(
    "space,warning",
    [
        ("[/DeviceN [/Black /N#6Fne] /DeviceCMYK <<>>]", True),
        ("[/Indexed [/Separation /None /DeviceRGB <<>>] 1 <0001>]", True),
        ("[/Pattern [/Separation /None /DeviceGray <<>>]]", True),
        (
            "[/DeviceN [/Ink] /DeviceCMYK <<>> << /Subtype /NChannel "
            "/Colorants << /Ink [/Separation /None /DeviceCMYK <<>>] >> >>]",
            True,
        ),
        ("[/Separation /Registration /DeviceCMYK <<>>]", False),
        ("[/Separation /All /DeviceCMYK <<>>]", False),
        ("[/Separation /NoneSuch /DeviceGray <<>>]", False),
        ("[/Separation /none /DeviceGray <<>>]", False),
        ("[/Separation (None) /DeviceGray <<>>]", False),
        ("[/DeviceN [/Black /Yellow] /DeviceCMYK <<>>]", False),
        ("[/Pattern /DeviceCMYK]", False),
    ],
)
def test_reader_detects_only_the_nonprinting_name_in_colour_position(space, warning):
    with pdf.open(stream=_nested(0, space)) as doc:
        assert nonprinting_ink(doc[0]) is warning
        # A narrow Reader warning never relaxes export preflight.
        with pytest.raises(ValueError):
            check_ink(doc[0], Event())


@pytest.mark.parametrize("device_n", [True, False])
def test_indirect_colourant_array_and_inheritance_override(device_n):
    with pdf.open() as doc:
        page = doc.new_page()
        node = pdf.mupdf.pdf_lookup_page_obj(pdf._as_pdf_document(doc), 0)
        parent = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
        family = _ref(doc, "/DeviceN" if device_n else "/Separation")
        ink = _ref(doc, "/N#6fne")
        names = _ref(doc, f"[/Black {ink}]") if device_n else ink
        inkspace = _ref(doc, f"[{family} {names} /DeviceCMYK <<>>]")
        doc.xref_set_key(parent, "Resources", f"<< /ColorSpace << /Spot {inkspace} >> >>")
        doc.xref_set_key(page.xref, "Resources", "<< /ColorSpace << /None /DeviceRGB >> >>")
        assert not nonprinting_ink(page)
        pdf.mupdf.pdf_dict_dels(node, "Resources")
        data = doc.tobytes()
    with pdf.open(stream=data) as reopened:
        before = _objects(reopened)
        assert nonprinting_ink(reopened[0])
        assert not reopened.is_dirty and _objects(reopened) == before


@pytest.mark.parametrize(
    "route",
    [
        "normal",
        "states",
        "rollover",
        "font",
        "group",
        "pattern",
        "shading",
        "mask",
        "soft",
        "image",
        "alternate",
    ],
)
def test_reader_checks_drawing_resources_and_normal_appearances(route):
    with pdf.open() as doc:
        page = doc.new_page()
        spot = _ref(doc, "[/Separation /None /DeviceCMYK <<>>]")
        nested = _ref(doc, f"<< /ColorSpace << /Ink {spot} >> >>")
        form = _ref(doc, f"<< /Subtype /Form /BBox [0 0 15 15] /Resources {nested} >>", stream=True)
        image = _ref(doc, f"<< /Subtype /Image /ColorSpace {spot} >>", stream=True)
        if route in ("normal", "states", "rollover"):
            ap = {
                "normal": f"/N {form}",
                "states": f"/N << /Yes {form} >>",
                "rollover": f"/R {form}",
            }[route]
            doc.xref_set_key(page.xref, "Annots", f"[<< /Subtype /Link >> << /AP << {ap} >> >>]")
        elif route == "group":
            doc.xref_set_key(page.xref, "Group", f"<< /S /Transparency /CS {spot} >>")
        else:
            spec = {
                "font": f"/Font << /A << /Subtype /Type3 /Resources {nested} >> >>",
                "pattern": f"/Pattern << /P << /PatternType 1 /Resources {nested} >> >>",
                "shading": f"/Pattern << /P << /PatternType 2 /Shading << /ColorSpace {spot} >> >> >>",
                "mask": f"/ExtGState << /GS << /SMask << /S /Alpha /G {form} >> >> >>",
                "soft": f"/XObject << /Photo << /Subtype /Image /SMask {image} >> >>",
                "image": f"/XObject << /Photo << /Subtype /Image /Mask {image} >> >>",
                "alternate": f"/XObject << /Photo << /Alternates [<< /Image {image} >>] >> >>",
            }[route]
            doc.xref_set_key(page.xref, "Resources", f"<< {spec} >>")
        data = doc.tobytes()
    with pdf.open(stream=data) as reopened:
        assert nonprinting_ink(reopened[0]) is (route != "rollover")


def test_reader_checks_scan_resources_without_decoding_or_searching_payloads(monkeypatch):
    with pdf.open() as doc:
        page = doc.new_page()
        scan = pdf.Pixmap(pdf.csRGB, pdf.IRect(0, 0, 48, 32), False)
        scan.clear_with(180)
        page.insert_image(page.rect, pixmap=scan)
        page.insert_text((30, 40), "/None /Separation /DeviceN")
        r = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
        doc.xref_set_key(r, "ExtGState", "<< /None << /SMask /None >> >>")
        data = doc.tobytes()

    def unexpected(*args, **kwargs):
        pytest.fail("The Reader warning tried to decode page content")

    with pdf.open(stream=data) as doc:
        for cls, method in (
            (pdf.Page, "read_contents"),
            (pdf.Page, "get_pixmap"),
            (pdf.Page, "get_text"),
            (pdf.Document, "xref_stream"),
            (pdf.Document, "xref_stream_raw"),
        ):
            monkeypatch.setattr(cls, method, unexpected)
        assert not nonprinting_ink(doc[0])


def test_reader_handles_repeated_forms_cycles_and_unreadable_resources(monkeypatch):
    with pdf.open() as doc:
        page = doc.new_page()
        resources = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
        form = _ref(doc, f"<< /Subtype /Form /Resources {resources} 0 R >>", stream=True)
        doc.xref_set_key(resources, "XObject", f"<< /A {form} /B {form} >>")
        assert not nonprinting_ink(page)
        doc.xref_set_key(
            resources, "Shading", "<< /S << /ColorSpace [/Separation /None /DeviceGray <<>>] >> >>"
        )
        assert nonprinting_ink(page)

        def invalid(*args):
            raise RuntimeError("Damaged resources")

        monkeypatch.setattr(pdf.mupdf, "ll_pdf_dict_gets_inheritable", invalid)
        assert not nonprinting_ink(page)


def test_warning_budget_caps_colourant_array_reads(monkeypatch):
    # This deliberately oversized declaration exceeds the advisory inspection
    # budget. No content stream is rendered and no claim of visible ink follows.
    space = "[/DeviceN [" + "/Spot " * 5000 + "] /DeviceCMYK <<>>]"
    with pdf.open(stream=_nested(0, space)) as doc:
        read = pdf.mupdf.ll_pdf_array_get
        calls = 0

        def bounded(array, index):
            nonlocal calls
            calls += 1
            return read(array, index)

        monkeypatch.setattr(pdf.mupdf, "ll_pdf_array_get", bounded)
        assert not nonprinting_ink(doc[0])
        assert 0 < calls <= 4096
