"""One verified yellow Multiply highlight can follow text into Word."""

from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf as pdf
import pytest

from tests.test_docx_export import convert
from tests.test_docx_reference import W


def _pdf(path, angle, *, shade=(1, 0.83, 0.09), variant=None):
    with pdf.open() as doc:
        page = doc.new_page(width=360, height=280)
        ink = (0.8, 0, 0) if variant == "red" else (0, 0, 0)
        page.insert_text((40, 66), "The Orchid report.", color=ink, fontsize=16)
        (area,) = page.search_for("Orchid")
        if variant == "opaque":
            page.draw_rect(area, color=None, fill=shade)
        if variant != "drawing":
            annot = page.add_highlight_annot(area)
            annot.set_colors(stroke=shade)
            annot.update()
            if variant == "deceptive":
                # Keep the yellow annotation attributes but change the appearance.
                ref = int(doc.xref_get_key(annot.xref, "AP/N")[1].split()[0])
                data = doc.xref_stream(ref)
                assert b" rg" in data
                doc.update_stream(ref, data.replace(b" rg", b" rg 1 1 1 rg"))
        else:
            page.draw_rect(area, color=None, fill=(1, 1, 0))
        page.set_rotation(angle)
        doc.save(path)


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("shade", [(1, 0.83, 0.09), (1, 1, 0)])
def test_word_highlight_only_over_selected_characters(tmp_path, angle, shade):
    src = tmp_path / "Marked.pdf"
    out = tmp_path / "Output.docx"
    _pdf(src, angle, shade=shade)
    convert((src, out))
    with ZipFile(out) as z:
        root = ET.fromstring(z.read("word/document.xml"))
        runs = list(root.iter(W + "r"))
        assert [r.find(W + "t").text for r in runs] == ["The ", "Orchid", " report."]
        assert [
            (n, m.get(W + "val")) for n, r in enumerate(runs) for m in r.iter(W + "highlight")
        ] == [(1, "yellow")]


@pytest.mark.parametrize("variant", ["opaque", "drawing", "deceptive", "red", "dark"])
def test_normal_covers_and_unverified_markers_still_fail(tmp_path, variant):
    src = tmp_path / "Marked.pdf"
    out = tmp_path / "Output.docx"
    _pdf(src, 90, variant=variant, shade=(0, 0, 0) if variant == "dark" else (1, 0.83, 0.09))
    with pytest.raises(ValueError, match="cover|black text"):
        convert((src, out))
    assert not out.exists()


def test_two_highlights_release_source_without_garbage_collection(tmp_path):
    source = tmp_path / "Two.pdf"
    out = tmp_path / "Two.docx"
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 60), "Check both markers")
        for word in ("Check", "markers"):
            page.add_highlight_annot(page.search_for(word))
        doc.save(source)

    def attempt():
        try:
            convert((source, out))
        except ValueError as exc:
            assert "cover" in str(exc)
        else:
            pytest.fail("Two highlights require explicit support")

    attempt()
    assert not out.exists()
    source.rename(tmp_path / "Released.pdf")
