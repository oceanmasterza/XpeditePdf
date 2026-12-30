"""Independent PDFium and strict pypdf checks for lossless compression."""

from contextlib import closing
from threading import Event

import pytest
from pypdf import PdfReader

from benchmarks.compact import compare, fixtures, generate
from core.compact import save
from core.engine import Session


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    return fixtures(tmp_path_factory.mktemp("compact"))


@pytest.mark.parametrize(
    "name,pages,version",
    [("manual", 100, "1.4"), ("rgb", 1, "1.7"), ("jpeg", 1, "1.7"), ("font", 1, "1.7")],
)
def test_different_writers_and_resources(samples, tmp_path, name, pages, version):
    source, target = samples[name], tmp_path / "Copy.pdf"
    original = source.read_bytes()
    with closing(Session(source)) as session:
        before = session.state()
        report = save(session, Event(), lambda *_: None, revision=0, path=target)
        assert session.state() == before and not session.past
    assert report == dict(original=len(original), written=target.stat().st_size)
    assert 0 < report["written"] < len(original)
    assert original == source.read_bytes()
    compare(source, target)
    with closing(PdfReader(target, strict=True)) as reader:
        assert reader.pdf_header == f"%PDF-{version}" and len(reader.pages) == pages
        if name == "manual":
            assert not reader.xref_objStm
            assert "Tide station  100" in reader.pages[-1].extract_text()
        elif name == "font":
            assert "Marée haute" in reader.pages[0].extract_text()


def test_reproducible_shared_resources_and_real_links(samples, tmp_path):
    source = samples["mixed"]
    assert source.read_bytes() == generate(tmp_path).read_bytes()
    with closing(PdfReader(source, strict=True)) as reader:
        assert len(reader.pages) == 4 and reader.pages[2].rotation == 90
        assert reader.metadata.author == "Studio Marée"
        assert reader.outline[0].title == "North Pier"
        assert reader.outline[1][0].title == "Light station"
        refs = []
        for i, page in enumerate(reader.pages):
            (link,) = page["/Annots"]
            dest = link.get_object()["/A"]["/D"]
            assert dest[0].idnum == reader.pages[(i + 1) % 4].indirect_reference.idnum
            (image,) = page["/Resources"]["/XObject"].values()
            refs.append(image.idnum)
            body = image.get_object()
            if i % 2:
                assert body["/Filter"] == "/DCTDecode" and body._data.startswith(b"\xff\xd8")
            else:
                assert "/Filter" not in body and len(body._data) == 1080 * 1440 * 3
        assert refs[:2] == refs[2:] and refs[0] != refs[1]


@pytest.mark.parametrize(
    "old,new",
    [
        (b"Harbour 06", b"Harbour 07"),
        (b"0001020304050607", b"0001020304050608"),
        # Change a JPEG density tag without altering the rendered page.
        (b"JFIF\0\x01\x01\x00\x00\x01\x00\x01", b"JFIF\0\x01\x01\x00\x00\x02\x00\x02"),
    ],
)
def test_oracle_detects_changes_even_without_visible_differences(samples, tmp_path, old, new):
    source, target = samples["jpeg"], tmp_path / "Changed.pdf"
    data = source.read_bytes()
    assert data.count(old) == 1 and len(old) == len(new)
    target.write_bytes(data.replace(old, new))
    with pytest.raises(AssertionError, match="Different PDF"):
        compare(source, target)


def test_embedded_file_and_output_intent(samples, tmp_path):
    import pymupdf as pdf
    from PIL import ImageCms

    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    attachment = b"Location,Depth\r\nNorth Pier,7.25\r\n" * 40
    source, target = tmp_path / "With assets.pdf", tmp_path / "With assets - smaller.pdf"
    with pdf.open(samples["mixed"]) as doc:
        doc.embfile_add("log.csv", attachment, filename="log.csv", desc="Measurements")
        ref = doc.get_new_xref()
        doc.update_object(ref, "<< /N 3 /Alternate /DeviceRGB >>")
        doc.update_stream(ref, profile, compress=False)
        doc.xref_set_key(
            doc.pdf_catalog(),
            "OutputIntents",
            f"[<< /Type /OutputIntent /S /GTS_PDFX /OutputConditionIdentifier (Test) /DestOutputProfile {ref} 0 R >>]",
        )
        doc.save(source, garbage=1)
    original = source.read_bytes()
    with closing(Session(source)) as session:
        result = save(session, Event(), lambda *_: None, revision=0, path=target)
        assert result["written"] > 0
    compare(source, target)
    assert source.read_bytes() == original
    with closing(PdfReader(target, strict=True)) as reader:
        assert reader.attachments["log.csv"] == [attachment]
        intent = reader.trailer["/Root"]["/OutputIntents"][0]
        assert intent["/DestOutputProfile"].get_data() == profile
