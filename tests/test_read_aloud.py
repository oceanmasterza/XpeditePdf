"""Small generated fixtures. No speech, document scripts, GUI or external inputs."""

import json
from contextlib import closing, contextmanager
from hashlib import sha256
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
import pytest

from core.engine import Session
from core.read_aloud import _chunks, read


@contextmanager
def saved(doc, tmp_path, **options):
    path = tmp_path / "Generated.pdf"
    doc.save(path, **options)
    doc.close()
    digest = sha256(path.read_bytes()).digest()
    session = Session(path)
    try:
        yield session
    finally:
        session.close()
        assert sha256(path.read_bytes()).digest() == digest


def sample(session, page=0, selection=None):
    args = dict(index=page, revision=session.revision, selection=selection)
    reply = read(session, Event(), **json.loads(json.dumps(args)))
    assert set(reply) == {"index", "revision", "chunks"}
    assert reply["index"] == page and reply["revision"] == session.revision
    assert all(
        isinstance(v, str) and 0 < len(v.encode("utf-16-le")) <= 512 for v in reply["chunks"]
    )
    return reply["chunks"]


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_plain_text_order_selection_and_inherited_rotation(tmp_path, angle):
    doc = pdf.open()
    page = doc.new_page(width=320, height=445)
    page.insert_text((48, 142), "A lower line.")
    page.insert_text((48, 75), "First row\nSecond row")
    page.set_cropbox(pdf.Rect(20, 30, 302, 413))
    doc.xref_set_key(page.xref, "UserUnit", "2")
    owner = int(doc.xref_get_key(page.xref, "Parent")[1].split()[0])
    native = pdf.mupdf.pdf_lookup_page_obj(pdf._as_pdf_document(doc), 0)
    pdf.mupdf.pdf_dict_dels(native, "Rotate")
    doc.xref_set_key(owner, "Rotate", str(angle))
    doc.new_page()
    doc.new_page().insert_text((20, 55), "Final page")
    with saved(doc, tmp_path, garbage=3) as s:
        p = s.doc[0]
        assert p.rotation == angle
        before = s.doc.xref_object(p.xref)
        assert sample(s) == ["First row\nSecond row\nA lower line."]
        words = s.render(0, 0.5)[0]["words"]
        assert sample(s, selection=[word[:5] for word in words[1:3]]) == ["row\nSecond"]
        assert sample(s, 1) == []
        assert sample(s, 2) == ["Final page"]
        assert s.doc.xref_object(p.xref) == before and not s.state()["dirty"]


def test_columns_and_exact_selection_rejection(tmp_path):
    doc = pdf.open()
    p = doc.new_page(width=440, height=250)
    for i in range(3):
        p.insert_text((250, 40 + 30 * i), f"Right {i}")
        p.insert_text((40, 40 + 30 * i), f"Left {i}")
    with saved(doc, tmp_path) as s:
        assert sample(s) == ["Left 0\nLeft 1\nLeft 2\nRight 0\nRight 1\nRight 2"]
        words = [word[:5] for word in s.render(0, 0.5)[0]["words"]]
        assert sample(s, selection=words[:2]) == ["Left 0"]
        for bad in [
            [],
            "Left",
            [words[0], words[2]],
            words[1::-1],
            [[*words[0][:4], "replacement"]],
            [[False, *words[0][1:]]],
        ]:
            with pytest.raises(ValueError, match="Select consecutive"):
                sample(s, selection=bad)
        for page in [-1, True, 1, 0.1]:
            with pytest.raises(ValueError, match="Invalid page"):
                sample(s, page)
        with pytest.raises(ValueError, match="document changed"):
            read(s, Event(), index=0, revision=7)


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_rotated_glyph_baselines_are_not_read_in_a_scrambled_order(tmp_path, angle):
    doc = pdf.open()
    page = doc.new_page()
    for i, value in enumerate(("First report", "Second report", "Third report")):
        point = {90: (50 + i * 36, 500), 180: (460, 500 - i * 36), 270: (510 - i * 36, 50)}[angle]
        page.insert_text(point, value, rotate=angle)
    page.set_rotation(angle)
    with saved(doc, tmp_path) as session:
        choices = [w[:5] for w in session.render(0, 0.5)[0]["words"]]
        assert len(choices) == 6
        for selection in (None, choices):
            with pytest.raises(ValueError, match="rotated or vertical"):
                sample(session, selection=selection)


def test_chunks_keep_every_token_and_no_interactive_payload(tmp_path):
    doc = pdf.open()
    p = doc.new_page()
    lines = [f"Report {i:02} accepted. Check A & B." for i in range(30)]
    p.insert_text((24, 45), "\n".join(lines))
    with saved(doc, tmp_path) as s:
        result = sample(s)
        assert len(result) >= 3 and "\n".join(result) == "\n".join(lines)


def test_exact_utf16_limit_preserves_graphemes_and_words():
    token = "a" * 252 + "e\u0301" + "🎵"
    assert _chunks([token + " hello", "world"]) == [token, "hello\nworld"]
    assert _chunks(["🎵" * 128, "🎵"]) == ["🎵" * 128, "🎵"]
    assert _chunks(["🎵" * 127, "x"]) == ["🎵" * 127 + "\nx"]
    with pytest.raises(ValueError, match="256 UTF-16"):
        _chunks([token + "z"])


def test_hidden_adjacent_to_visible_ink(tmp_path):
    doc = pdf.open()
    page = doc.new_page(width=380, height=250)
    page.insert_text((16, 38), "Visible sentence.")
    page.insert_text((98, 38), " Invisible words", color=(1, 1, 1))
    with saved(doc, tmp_path) as s:
        with pytest.raises(ValueError, match="contrast"):
            sample(s)


@pytest.mark.parametrize("kind", ["partial", "rule", "italic", "inverse"])
def test_hidden_ink_with_neighbouring_contrast_never_reaches_voice(tmp_path, kind):
    """The rendered page is identical without the misleading suffix or word."""

    def create(include_hidden):
        doc = pdf.open()
        page = doc.new_page(width=390, height=180)
        page.insert_text((20, 31), "Approved report")
        x, y, size = 44, 78, 24
        if kind == "partial":
            cut = x + pdf.get_text_length("1234", fontsize=size)
            page.draw_rect((cut, 47, 250, 87), color=None, fill=(0, 0, 0))
            page.insert_text((x, y), "12345678" if include_hidden else "1234", fontsize=size)
        elif kind == "rule":
            cut = x + pdf.get_text_length("SEC", fontsize=size)
            page.draw_line((cut, 35), (cut, 110), width=0.5)
            if include_hidden:
                page.insert_text((x, y), "SECRET", fontsize=size, color=(1, 1, 1))
        else:
            black, white = (0, 0, 0), (1, 1, 1)
            ink, background = black, white
            if kind == "inverse":
                ink, background = white, black
                page.draw_rect((10, 40, 280, 130), color=None, fill=background)
            page.insert_text((x, y), "Invoice 7", fontname="heit", fontsize=21, color=ink)
            if include_hidden:
                end = x + pdf.get_text_length("Invoice 7", fontname="heit", fontsize=21)
                page.insert_text((end, y), "1", fontsize=21, color=background)
        return doc

    def render(doc):
        with (
            closing(pdfium.PdfDocument(doc.tobytes())) as independent,
            closing(independent[0]) as page,
            closing(page.render(scale=2)) as image,
        ):
            return image.to_pil().tobytes()

    doc = create(True)
    with create(False) as visible:
        assert render(doc) == render(visible)
    with saved(doc, tmp_path) as session:
        choice = [session.render(0, 0.5)[0]["words"][-1][:5]]
        for selection in (None, choice):
            with pytest.raises(ValueError, match="visibility|contrast"):
                sample(session, selection=selection)


def test_plain_dark_header_and_separate_rules_are_supported(tmp_path):
    doc = pdf.open()
    page = doc.new_page(width=390, height=220)
    page.draw_rect((16, 12, 354, 66), fill=(0.08, 0.19, 0.28), color=None)
    page.insert_text((24, 45), "Station summary", fontsize=18, color=(1, 1, 1))
    grid = page.new_shape()
    for x in (16, 166, 354):
        grid.draw_line((x, 90), (x, 166))
    for y in (90, 166):
        grid.draw_line((16, y), (354, y))
    grid.finish(color=(0, 0, 0), width=1, closePath=False)
    grid.commit()
    page.insert_text((24, 122), "Site")
    page.insert_text((190, 122), "Reading")
    with saved(doc, tmp_path) as session:
        assert sample(session) == ["Station summary\nSite\nReading"]
        choice = [w[:5] for w in session.render(0, 0.5)[0]["words"][:2]]
        assert sample(session, selection=choice) == ["Station summary"]


def test_annotation_whitelist(tmp_path):
    doc = pdf.open()
    p = doc.new_page()
    p.insert_text((45, 62), "The answer")
    p.add_highlight_annot(p.search_for("answer"))
    with saved(doc, tmp_path) as s:
        assert sample(s) == ["The answer"]


@pytest.mark.parametrize(
    "kind",
    [
        "ignore",
        "alpha",
        "white",
        "same-ink",
        "occluded",
        "clip",
        "crop",
        "redaction",
        "labels",
        "overlap",
        "long",
        "annotation",
    ],
)
def test_never_output_hidden_or_partly_clipped_passages(tmp_path, kind):
    doc = pdf.open()
    page = doc.new_page(width=260, height=190)
    page.insert_text((16, 30), "Visible text.")
    args = dict(
        ignore=dict(render_mode=3),
        alpha=dict(fill_opacity=0),
        white=dict(color=(1, 1, 1)),
        **{"same-ink": dict(color=(1, 0, 0))},
    ).get(kind, {})
    if kind == "same-ink":
        page.draw_rect(pdf.Rect(5, 40, 180, 90), color=None, fill=(1, 0, 0))
    x = 211 if kind == "crop" else 16
    page.insert_text((x, 68), "Sensitive tail", **args)
    ref = page.get_contents()[-1]
    src = doc.xref_stream(ref)
    if kind == "clip":
        doc.update_stream(ref, b"q 0 0 65 190 re W n " + src + b" Q")
    if kind == "occluded":
        page.draw_rect(pdf.Rect(55, 50, 95, 74), color=None, fill=(1, 1, 1))
    if kind == "redaction":
        page.add_redact_annot(pdf.Rect(45, 50, 100, 74))
    if kind == "labels":
        doc.update_stream(ref, b"/Span <</ActualText (Different text)>> BDC " + src + b" EMC")
    if kind == "overlap":
        page.insert_text((19, 69), "Another line")
    if kind == "annotation":
        page.add_text_annot((10, 150), "Comment text.")
    if kind == "long":
        page.set_mediabox(pdf.Rect(0, 0, 6000, 190))
        page.insert_text((24, 115), "M" * 401)
    with saved(doc, tmp_path) as s:
        with pytest.raises(ValueError):
            sample(s)
        if kind != "long":
            frame = s.render(0, 0.5)[0]
            if kind == "alpha":
                # Even a caller supplying coordinates directly must be refused.
                assert frame["layer_warning"] and not frame["words"]
                first = s.doc[0].get_text("words")[0]
                assert first[4] == "Visible"
            else:
                first = frame["words"][0]
            with pytest.raises(ValueError):
                sample(s, selection=[first[:5]])


def test_off_page_and_inactive_layer_omitted(tmp_path):
    doc = pdf.open()
    p = doc.new_page(width=260, height=190)
    p.insert_text((20, 30), "Ordinary text.")
    p.insert_text((20, 68), "Inactive layer", oc=doc.add_ocg("Optional", on=False))
    p.insert_text((350, 128), "Outside")
    with saved(doc, tmp_path) as s:
        assert sample(s) == ["Ordinary text."]


def test_permissions_even_for_selection(tmp_path):
    doc = pdf.open()
    doc.new_page().insert_text((21, 46), "Text")
    with saved(
        doc,
        tmp_path,
        encryption=pdf.PDF_ENCRYPT_AES_128,
        owner_pw="OwnerGenerated",
        permissions=pdf.PDF_PERM_PRINT,
    ) as s:
        assert not s.state()["can_copy"]
        for choice in (None, [[1, 2, 3, 4, "Text"]]):
            with pytest.raises(ValueError, match="Copying is restricted"):
                sample(s, selection=choice)


def test_cancel_and_source_change_at_end(tmp_path):
    doc = pdf.open()
    doc.new_page().insert_text((21, 46), "Text")
    with saved(doc, tmp_path) as s:
        cancel = Event()
        cancel.set()
        with pytest.raises(InterruptedError):
            read(s, cancel, index=0, revision=0)
        unchanged = s.unchanged

        def check():
            unchanged()
            s.stamp = None

        s.unchanged = check
        with pytest.raises(RuntimeError, match="source changed"):
            sample(s)
