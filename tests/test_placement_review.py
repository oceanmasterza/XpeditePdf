"""Independent pixel and PDF structure checks on the thermal report."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageChops
from pypdf import PdfReader

from benchmarks.placements import HEIGHT, SLOTS, WIDTH, generate, scan
from core.editing import images
from core.engine import Session


@pytest.fixture
def packet(tmp_path):
    source, replacement = generate(tmp_path)
    original = source.read_bytes()
    assert replacement.read_bytes() == scan(True)
    yield source, replacement, original
    assert source.read_bytes() == original


def draw_refs(reader):
    """Resolve actual Do operands via pypdf, independently of the production lexer."""
    refs = []
    for number, page in enumerate(reader.pages):
        objects = page["/Resources"]["/XObject"]
        calls = [args[0] for args, op in page.get_contents().operations if op == b"Do"]
        assert len(calls) == (2, 1)[number]
        refs.extend(objects.raw_get(name) for name in calls)
    return refs


def structure(reader):
    """Normalise only the resource names on actual image invocations."""
    assert len(reader.pages) == 2
    assert [(item.title, reader.get_destination_page_number(item)) for item in reader.outline] == [
        ("Thermal inspection", 0),
        ("Service record", 1),
    ]
    pages = []
    for i, page in enumerate(reader.pages):
        assert list(page.mediabox) == list(page.cropbox) == [0, 0, WIDTH, HEIGHT]
        assert page.rotation == 0
        (link,) = [entry.get_object() for entry in page["/Annots"]]
        assert link["/Subtype"] == "/Link" and link["/Rect"] == [64, 104, 224, 120]
        target, fit = link["/Dest"]
        assert target.idnum == reader.pages[1 - i].indirect_reference.idnum and fit == "/Fit"
        fonts = {key: dict(font.get_object()) for key, font in page["/Resources"]["/Font"].items()}
        operators = [
            (op, None if op == b"Do" else args) for args, op in page.get_contents().operations
        ]
        pages.append((page.extract_text(), fonts, operators))
    return dict(reader.metadata), pages


def verify(original, saved, expected_scans):
    """At 144 dpi each placed pixel corresponds to one original PNG pixel."""
    before = PdfReader(BytesIO(original), strict=True)
    after = PdfReader(BytesIO(saved), strict=True)
    assert structure(before) == structure(after)
    originals = draw_refs(before)
    assert len({ref.idnum for ref in originals}) == 1
    original_image = originals[0].get_object()
    refs = draw_refs(after)
    assert len({ref.idnum for ref in refs}) == len(set(expected_scans))
    with pdfium.PdfDocument(original) as a, pdfium.PdfDocument(saved) as b:
        assert len(a) == len(b) == 2
        for i in range(2):
            first = a[i].render(scale=2).to_pil().convert("RGB")
            second = b[i].render(scale=2).to_pil().convert("RGB")
            assert first.size == second.size == (WIDTH * 2, HEIGHT * 2)
            difference = ImageChops.difference(first, second)
            for slot, (number, *rect) in enumerate(SLOTS):
                if number != i:
                    continue
                bounds = tuple(value * 2 for value in rect)
                with Image.open(BytesIO(scan(False))) as intake:
                    assert first.crop(bounds).tobytes() == intake.tobytes()
                with Image.open(BytesIO(expected_scans[slot])) as expected:
                    assert expected.mode == "RGB" and expected.size == (496, 310)
                    assert second.crop(bounds).tobytes() == expected.tobytes()
                    obj = refs[slot].get_object()
                    assert obj["/Subtype"] == "/Image" and obj["/BitsPerComponent"] == 8
                    assert (obj["/Width"], obj["/Height"]) == expected.size
                    assert obj.get_data() == expected.tobytes()
                if expected_scans[slot] != scan(False):
                    assert difference.crop(bounds).getbbox() == (0, 0, 496, 310)
                    difference.paste((0, 0, 0), bounds)
                else:
                    # In pinned pypdf, _data retains the stored bytes before decoding.
                    assert obj["/Filter"] == original_image["/Filter"]
                    assert obj._data == original_image._data
            assert difference.getbbox() is None, "A pixel outside the selected images changed"


def edit(session, kind, page=0, cancel=None, **options):
    return session.edit(kind, page, cancel or Event(), lambda *_: None, **options)


def replace(session, replacement, slot, cancel=None):
    page = SLOTS[slot][0]
    (item,) = images(session.doc[page])
    entries = item["placements"]
    expected = [list(rect) for number, *rect in SLOTS if number == page]
    assert [entry["rect"] for entry in entries] == expected
    ids = [entry["occurrence"] for entry in entries]
    assert all(type(i) is int for i in ids) and len(set(ids)) == len(ids)
    return edit(
        session,
        "image",
        page,
        cancel,
        xref=item["xref"],
        path=str(replacement),
        occurrence=ids[1 if slot == 1 else 0],
    )


def save_and_verify(session, original, output, changed):
    saved = session.save(output, Event())
    assert not saved["dirty"] and "warning" not in saved
    verify(original, output.read_bytes(), [scan(i in changed) for i in range(3)])


def test_only_follow_up_changes_and_undo_redo_survive_missing_png(packet, tmp_path):
    source, replacement, original = packet
    with closing(Session(source)) as session:
        state = replace(session, replacement, 1)
        assert state["dirty"] and state["undo"] and not state["redo"]
        replacement.rename(tmp_path / "offline.png")
        follow_up = tmp_path / "follow-up.pdf"
        save_and_verify(session, original, follow_up, {1})
        refs = draw_refs(PdfReader(BytesIO(follow_up.read_bytes()), strict=True))
        updated = refs[1].get_object()
        assert updated["/Filter"] == "/FlateDecode"
        assert len(updated._data) < len(updated.get_data())
        assert edit(session, "undo")["redo"]
        save_and_verify(session, original, tmp_path / "undone.pdf", set())
        assert not edit(session, "redo")["redo"]
        save_and_verify(session, original, tmp_path / "redone.pdf", {1})


@pytest.mark.parametrize("slot", [0, 2])
def test_other_occurrences_can_be_targeted_individually(packet, tmp_path, slot):
    source, replacement, original = packet
    with closing(Session(source)) as session:
        replace(session, replacement, slot)
        save_and_verify(session, original, tmp_path / "local.pdf", {slot})


def test_omitting_occurrence_still_updates_all_uses(packet, tmp_path):
    source, replacement, original = packet
    with closing(Session(source)) as session:
        (item,) = images(session.doc[0])
        edit(session, "image", xref=item["xref"], path=str(replacement))
        save_and_verify(session, original, tmp_path / "global.pdf", {0, 1, 2})


def test_detaching_last_use_on_one_sheet_does_not_block_other_sheet(packet, tmp_path):
    """A no-longer-painted image in the page resources is not an OCR overlay."""
    source, replacement, original = packet
    orange = tmp_path / "recalibrated.png"
    Image.new("RGB", (496, 310), "#ed812d").save(orange)
    output = tmp_path / "chain.pdf"
    with closing(Session(source)) as session:
        replace(session, replacement, 2)
        (original_item,) = images(session.doc[0])
        edit(session, "image", xref=original_item["xref"], path=str(orange))
        session.save(output, Event())
    verify(original, output.read_bytes(), [orange.read_bytes(), orange.read_bytes(), scan(True)])


def test_rotated_coordinates_and_recovery_keep_selected_occurrence(packet, tmp_path):
    source, replacement, original = packet
    with closing(Session(source)) as session:
        edit(session, "rotate", angle=90)
        (item,) = images(session.doc[0])
        right = item["placements"][1]
        _, x0, y0, x1, y1 = SLOTS[1]
        assert right["rect"] == [HEIGHT - y1, x0, HEIGHT - y0, x1]
        edit(
            session,
            "image",
            xref=item["xref"],
            occurrence=right["occurrence"],
            path=str(replacement),
        )
        edit(session, "rotate", angle=270)
    replacement.rename(tmp_path / "unavailable.png")
    with closing(Session(source)) as recovered:
        (record,) = recovered.journal.scan()
        assert recovered.recover(record["id"], Event())["dirty"]
        save_and_verify(recovered, original, tmp_path / "recovered.pdf", {1})
        assert not recovered.journal.scan()


def test_cancel_after_candidate_mutation_retains_previous_redo(packet, tmp_path, monkeypatch):
    source, replacement, original = packet
    with closing(Session(source)) as session:
        replace(session, replacement, 1)
        state = edit(session, "undo")
        assert state["redo"] and not state["dirty"]
        apply = session._apply
        cancel = Event()

        def stop_after_mutation(doc, op, signal):
            apply(doc, op, signal)
            assert len(images(doc[0])) == 2
            signal.set()

        with monkeypatch.context() as patch:
            patch.setattr(session, "_apply", stop_after_mutation)
            with pytest.raises(InterruptedError):
                replace(session, replacement, 0, cancel)
        assert cancel.is_set() and session.state() == state
        assert not session.journal.scan()
        save_and_verify(session, original, tmp_path / "cancelled.pdf", set())
        edit(session, "redo")
        save_and_verify(session, original, tmp_path / "later.pdf", {1})
