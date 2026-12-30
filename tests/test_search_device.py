"""Compare public search with a separately opened, unindexed PDF document."""

from contextlib import closing
from functools import partial
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pytest
from PIL import Image

from core.engine import Session


def compare(session, reference, term, start=0, direction=1, *, sliced=False):
    expected = {"hits": []}
    for step in range(len(reference)):
        index = (start + direction * step) % len(reference)
        page = reference[index]
        hits = [list(rect * page.rotation_matrix) for rect in page.search_for(term)]
        if hits:
            expected = {"index": index, "hits": hits}
            break
    offset = 0
    while True:
        actual = session.find(
            start,
            term,
            direction,
            Event(),
            lambda *_: None,
            offset=offset,
            slice_ms=0.0001 if sliced else None,
        )
        if "resume" not in actual:
            assert actual == expected, (term, start, direction, expected, actual)
            return actual
        assert offset < actual["resume"] <= actual["total"] == len(reference)
        offset = actual["resume"]


def annotations(path, *, widgets):
    with pdf.open() as doc:
        for angle in (0, 90, 180, 270):
            page = doc.new_page(width=420, height=280)
            page.insert_text((64, 106), "AnchorLabel")
            page.insert_link(
                {
                    "kind": pdf.LINK_URI,
                    "from": pdf.Rect(63, 91, 168, 109),
                    "uri": "https://example.invalid/MetadataOnly",
                }
            )
            for n, (x, y) in enumerate([(26, 25), (260, 25), (26, 221), (260, 221), (192, 169)]):
                bounds = pdf.Rect(x, y, x + 125, y + 31)
                if widgets:
                    field = pdf.Widget()
                    field.field_type = pdf.PDF_WIDGET_TYPE_TEXT
                    field.field_name = f"FieldName{angle}_{n}"
                    field.field_value = f"Field{n}Secret"
                    field.text_fontsize = 12
                    field.rect = bounds
                    annot = page.add_widget(field)
                    doc.xref_set_key(annot.xref, "F", str(pdf.PDF_ANNOT_IS_NO_ROTATE))
                else:
                    annot = page.add_freetext_annot(bounds, f"Comment{n}Secret", fontsize=12)
                    annot.set_flags(pdf.PDF_ANNOT_IS_NO_ROTATE)
                    annot.update()
            page.set_cropbox(pdf.Rect(25, 24, 388, 254))
            page.set_rotation(angle)
        doc.save(path)


@pytest.mark.parametrize("kind", ["Comment", "Field"])
@pytest.mark.parametrize("start", [0, 1, 2, 3])
def test_fixed_orientation_appearances_match_on_rotated_cropped_pages(tmp_path, kind, start):
    path = tmp_path / "appearances.pdf"
    annotations(path, widgets=kind == "Field")
    before = path.read_bytes()
    with closing(Session(path)) as session, pdf.open(path) as reference:
        # Ask first for the appearance at the top-left of the crop. A later
        # page with the same label must not conceal a missed first occurrence.
        assert compare(session, reference, kind + "0Secret", start)["index"] == start
        assert not compare(session, reference, "AbsentPage99", start, -1, sliced=True)["hits"]
        for i in range(5):
            assert compare(session, reference, f"{kind}{i}Secret", start, -1)["index"] == start
        assert len(compare(session, reference, "Secret", start)["hits"]) == 5
        assert compare(session, reference, "AnchorLabel", start)["index"] == start
        assert not compare(session, reference, "MetadataOnly", start)["hits"]
        assert not compare(session, reference, "FieldName", start)["hits"]
        assert not session.state()["dirty"]
    assert path.read_bytes() == before


def cropped_body(path, width):
    with pdf.open() as doc:
        for angle in (0, 90, 180, 270):
            page = doc.new_page(width=width, height=280)
            # Only the final fraction of the Q extends inside the crop.
            page.insert_text((22.45, 85), "Q400XYZ", fontname="cour", fontsize=10)
            page.insert_text((105, 147), "FullyVisible")
            page.insert_text((20, 10), "AboveCrop", fontsize=8)
            page.set_cropbox(pdf.Rect(28, 50, width - 10, 260))
            page.set_rotation(angle)
        doc.save(path)


@pytest.mark.parametrize("width", [420, 13000])
def test_body_only_crop_threshold_survives_rotation(tmp_path, width):
    path = tmp_path / "unannotated.pdf"
    cropped_body(path, width)
    with closing(Session(path)) as session, pdf.open(path) as reference:
        for start in (2, 3, 0, 1):
            assert compare(session, reference, "Q400XYZ", start)["index"] == start
        assert not compare(session, reference, "AboveCrop", 3, -1, sliced=True)["hits"]
        for start in range(4):
            for query in ("Q400XYZ", "400XYZ", "FullyVisible"):
                assert compare(session, reference, query, start, -1)["index"] == start


def scans(path):
    data = BytesIO()
    with Image.new("RGB", (260, 220), "white") as sheet:
        sheet.paste("black", (20, 30, 145, 42))
        sheet.save(data, format="PNG")
    with pdf.open() as doc:
        for angle in (0, 90, 180, 270):
            page = doc.new_page(width=360, height=300)
            page.insert_text((62, 95), "UnderScan")
            page.insert_image(pdf.Rect(40, 34, 300, 254), stream=data.getvalue())
            page.insert_text((62, 74), "ScanRef ScanRef", render_mode=3)
            page.insert_text((62, 134), "TransparentRun", fill_opacity=0)
            page.insert_text((62, 169), "ClippedAway")
            ref = page.get_contents()[-1]
            doc.update_stream(ref, b"q 0 0 2 2 re W n\n" + doc.xref_stream(ref) + b"\nQ\n")
            page.insert_text((264, 217), "MarginID", rotate=90)
            page.set_cropbox(pdf.Rect(17, 24, 333, 278))
            page.set_rotation(angle)
        doc.save(path)


def test_searchable_scan_hidden_layers_and_clip_paths(tmp_path):
    path = tmp_path / "layers.pdf"
    scans(path)
    with closing(Session(path)) as session, pdf.open(path) as reference:
        for start in (3, 2, 1, 0):
            assert len(compare(session, reference, "scanref", start)["hits"]) == 2
            assert compare(session, reference, "MarginID", start)["index"] == start
            assert compare(session, reference, "UnderScan", start)["index"] == start
            assert compare(session, reference, "TransparentRun", start)["index"] == start
        assert not compare(session, reference, "ClippedAway", 3, -1, sliced=True)["hits"]
        for start in range(4):
            result = compare(session, reference, "ScanRef", start, -1)
            assert result["index"] == start and len(result["hits"]) == 2


def multilingual(path, angle=270):
    with pdf.open() as doc:
        doc.new_page().insert_text((15, 30), "Plain page")
        page = doc.new_page(width=550, height=460)
        for i, line in enumerate(
            [
                "LatinQ12 İstanbul Киев Σύνολο",
                "שלום 4567",
                "اللغة Q17",
                "भारत",
                "東京 提案",
                "é e\u0301 ﬁle",
            ]
        ):
            space, _ = page.insert_htmlbox(
                pdf.Rect(30, 30 + 50 * i, 450, 75 + 50 * i),
                f"<p>{line}</p>",
                css="p {font-size: 14pt; margin: 2pt}",
            )
            assert space >= 0
        page.set_rotation(angle)
        doc.new_page().insert_text((15, 30), r"Literal \u0130 path C:\folder\Q17")
        doc.save(path, deflate=True)


@pytest.mark.parametrize("angle", [0, 270])
def test_escaped_script_text_and_bidirectional_rectangles(tmp_path, angle):
    path = tmp_path / "scripts.pdf"
    multilingual(path, angle)
    with closing(Session(path)) as session, pdf.open(path) as reference:
        assert not compare(session, reference, "Undocumented445", sliced=True)["hits"]
        for query in (
            "LatinQ12",
            "İstanbul",
            "Киев",
            "Σύνολο",
            "שלום",
            "4567",
            "Q17",
            "भारत",
            "東京",
            "提案",
            "é",
            "e\u0301",
            "ﬁle",
        ):
            assert compare(session, reference, query, 2, 1)["index"] == (2 if query == "Q17" else 1)
            assert compare(session, reference, query, 0, 1, sliced=True)["index"] == 1
        # Presentation forms and normalisation follow the native matcher.
        for query in ("اللغة", "file", "Istanbul", r"\u0130", r"C:\folder\Q17"):
            compare(session, reference, query, 0, -1)


def layer_visibility(path):
    with pdf.open() as doc:
        visible = doc.add_ocg("VisibleLayerName", on=True)
        hidden = doc.add_ocg("HiddenLayerName", on=False)
        for i, unit in enumerate((1, 3.5, 7.25)):
            page = doc.new_page(width=400, height=220)
            page.insert_text((42, 42), f"VisibleLayer{i}", oc=visible)
            page.insert_text((42, 72), f"HiddenLayer{i}", oc=hidden)
            page.insert_text((42, 102), f"PrintedGlyphs{i}")
            xref = page.get_contents()[-1]
            prefix = f"/Span << /ActualText (SpokenLabel{i}) >> BDC\n".encode()
            doc.update_stream(xref, prefix + doc.xref_stream(xref) + b"\nEMC\n")
            note = page.add_freetext_annot((25, 120, 178, 159), f"NoteValue{i}", fontsize=10)
            note.set_flags((0, pdf.PDF_ANNOT_IS_HIDDEN, pdf.PDF_ANNOT_IS_NO_VIEW)[i])
            note.update()
            page.set_cropbox(pdf.Rect(25, 24, 366, 187))
            doc.xref_set_key(page.xref, "UserUnit", str(unit))
        doc.save(path)


def test_unrotated_optional_content_and_actual_text(tmp_path):
    path = tmp_path / "visibility.pdf"
    layer_visibility(path)
    with closing(Session(path)) as session, pdf.open(path) as reference:
        for start in (1, 0, 2):
            assert compare(session, reference, "SpokenLabel", start)["index"] == start
            assert compare(session, reference, f"VisibleLayer{start}", start)["index"] == start
        assert compare(session, reference, "NoteValue", 1, -1)["index"] == 0
        for query in (
            "PrintedGlyphs",
            "HiddenLayer",
            "VisibleLayerName",
            "NoteValue1",
            "NoteValue2",
        ):
            assert not compare(session, reference, query, 1, 1, sliced=True)["hits"]


def block_edges(path):
    """Two complete blocks and one trailing page, with deliberately sparse text."""
    with pdf.open() as doc:
        for n in range(257):
            width = (420, 595, 2048, 13000)[n % 4]
            page = doc.new_page(width=width, height=300)
            if n % 7:
                for line in range(6):
                    j = n + 257 * line
                    x = 22.45 + (j % 11 - 5) * 0.0005
                    page.insert_text(
                        (x, 85 + line * 24), f"Q{j:04}XYZ", fontsize=10, fontname="cour"
                    )
            if not n % 3:
                page.insert_text((150, 200), "MarginText", fontsize=12, rotate=90)
            # Some documents require the renderer to synthesise the appearance.
            if not n % 23:
                note = page.add_freetext_annot(
                    (160, 118, 320, 151), f"Comment{n}Secret", fontsize=12
                )
                if n % 46:
                    doc.xref_set_key(note.xref, "AP", "null")
            if not n % 19:
                field = pdf.Widget()
                field.field_type = pdf.PDF_WIDGET_TYPE_TEXT
                field.field_name = f"FieldName{n}"
                field.field_value = f"Field{n}Secret"
                field.text_fontsize = 12
                field.rect = pdf.Rect(160, 170, 320, 195)
                widget = page.add_widget(field)
                if n % 38:
                    doc.xref_set_key(widget.xref, "AP", "null")
            page.set_cropbox(pdf.Rect(28, 50, width - 10, 270))
            doc.xref_set_key(page.xref, "UserUnit", str((1, 1.001, 3.5, 7.25, 9.125)[n % 5]))
        doc.save(path)


@pytest.mark.parametrize(
    "make_pdf, terms",
    [
        (partial(annotations, widgets=False), ("Comment0Secret", "Secret", "MetadataOnly")),
        (partial(annotations, widgets=True), ("Field0Secret", "Field3Secret", "FieldName")),
        (partial(cropped_body, width=13000), ("Q400XYZ", "400XYZ", "AboveCrop")),
        (scans, ("ScanRef", "UnderScan", "MarginID", "TransparentRun", "ClippedAway")),
        (partial(multilingual, angle=0), ("LatinQ12", "Q17", "4567", "שלום", "भारत", "東京")),
        (layer_visibility, ("SpokenLabel", "VisibleLayer1", "NoteValue", "HiddenLayer")),
        (
            block_edges,
            (
                "Q",
                "XYZ",
                "Q0001XYZ",
                "Q0127XYZ",
                "Q0128XYZ",
                "Q0255XYZ",
                "Q0256XYZ",
                "Q0999XYZ",
                "Secret",
                "Comment",
                "Field",
                "MarginText",
                "AbsentXY",
                "XYZ",
                "Field",
            ),
        ),
    ],
    ids=["comments", "widgets", "crop", "layers", "scripts", "visibility", "blocks"],
)
def test_all_pages_matches_native_cold_then_resumed(tmp_path, make_pdf, terms):
    path = tmp_path / "all-pages.pdf"
    make_pdf(path)
    original = path.read_bytes()
    with closing(Session(path)) as session, pdf.open(path) as reference:
        count = len(reference)
        for query in (*terms, terms[0]):
            expected = [p.number for p in reference if p.search_for(query)]
            offset = 0
            while offset < count:
                result = session.find(
                    count - 1,
                    query,
                    -1,
                    Event(),
                    lambda *_: None,
                    offset=offset,
                    slice_ms=0.0001,
                    all_pages=True,
                )
                assert result["total"] == count
                end = result.get("resume", count)
                assert offset < end <= count
                assert result["pages"] == [i for i in expected if offset <= i < end]
                offset = end
            # The user can jump to any listed page and get its exact visible coordinates.
            for index in expected:
                assert compare(session, reference, query, index)["index"] == index
        assert not session.state()["dirty"]
    assert path.read_bytes() == original
