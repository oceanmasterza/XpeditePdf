"""Known-angle scans and abstention cases for the pinned Windows OCR library."""

import ctypes
import json
import math
import sys
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
import reportlab
from PIL import Image, ImageChops, ImageDraw, ImageFont

from benchmarks.tilted import printout
from core.ocr import OcrCancelled, OcrError, skew

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8,
    reason="Requires the bundled Windows x64 Leptonica runtime",
)


def tilt(image, ccw):
    return image.rotate(ccw, Image.Resampling.BICUBIC, fillcolor=255)


def measure(image):
    image.info["icc_profile"] = b"Private profile"
    original = image.tobytes(), image.info.copy()
    result = skew.measure(image, Event())
    assert (image.tobytes(), image.info) == original
    assert result.keys() == {"clockwise", "confidence", "reason"}
    angle, score = result["clockwise"], result["confidence"]
    assert angle is None or type(angle) is int and abs(angle) <= 500
    assert type(score) is float and math.isfinite(score) and score >= 0
    assert isinstance(result["reason"], str) and 0 < len(result["reason"]) < 100
    assert "Private" not in json.dumps(result, allow_nan=False)
    return result


@pytest.mark.parametrize("ccw", [-4.75, -1.7, -0.3, 0, 0.08, 0.7, 1.5, 3.9, 4.9])
def test_correction_is_clockwise_in_hundredths(ccw):
    image = tilt(printout(), ccw)
    result = measure(image)
    assert result["confidence"] > 0
    correction = result["clockwise"]
    if abs(ccw) < 0.15:
        assert correction == 0
    else:
        assert correction == pytest.approx(ccw * 100, abs=8)
        # Pillow takes the opposite sign. Check that the corrected scan now
        # measures level without feeding the original angle back to the DLL.
        assert measure(tilt(image, -correction / 100))["clockwise"] == 0


def test_faded_text_and_short_headings():
    for page in (printout(ink=178), printout(rows=3)):
        assert measure(tilt(page, 1.7))["clockwise"] == pytest.approx(170, abs=8)


@pytest.mark.parametrize("angle", [-5.4, 5.5, 7, 13])
def test_does_not_clamp_out_of_range_to_an_allowed_angle(angle):
    assert measure(tilt(printout(), angle))["clockwise"] is None


@pytest.mark.parametrize("angle", [0, 1.7, 3.9])
def test_sideways_text_can_score_high_but_is_not_horizontal(angle):
    image = printout().transpose(Image.Transpose.ROTATE_90)
    assert measure(tilt(image, angle))["clockwise"] is None


def test_contradictory_angles_at_top_and_bottom():
    page = printout()
    upper, lower = tilt(page, 1.5), tilt(page, -1.5)
    upper.paste(lower.crop((0, 720, 1080, 1440)), (0, 720))
    assert measure(upper)["clockwise"] is None


def guides(kind):
    page = Image.new("L", (1100, 850), 255)
    pen = ImageDraw.Draw(page)
    for y in range(50, 825, 55):
        if kind == "ruler":
            pen.line((30, y, 1070, y), fill=0)
        for x in range(70, 1080, 22):
            if kind == "ruler":
                pen.line((x, y, x, y + 10), fill=0, width=2)
            elif kind == "dashes":
                pen.rectangle((x, y, x + 8, y + 5), fill=0)
            elif kind == "dots":
                pen.ellipse((x, y, x + 8, y + 8), fill=0)
            elif kind == "bars":
                pen.rectangle((x, y, x + (x // 8) % 9 + 1, y + 21), fill=0)
            else:
                pen.line((x, y, x + 8, y + 24), fill=0, width=2)
    return page


@pytest.mark.parametrize("kind", ["ruler", "dashes", "dots", "bars", "stripes"])
def test_repeating_guides_do_not_supply_evidence_of_text(kind):
    assert measure(tilt(guides(kind), -1.8))["clockwise"] is None


def test_tilted_ruling_must_not_turn_level_text():
    page = Image.new("L", (1100, 850), 255)
    pen = ImageDraw.Draw(page)
    font = ImageFont.truetype(str(Path(reportlab.__file__).parent / "fonts/Vera.ttf"), 26)
    for y in range(50, 825, 55):
        pen.text(
            (40, y), "Account number 100    25  July 2019    Receipt 10200  72.00 EUR", 0, font
        )
    for angle in (-1.8, 1.0):
        mixed = ImageChops.darker(page, tilt(guides("ruler"), angle))
        assert measure(mixed)["clockwise"] is None
    assert measure(tilt(page, -1.8))["clockwise"] == pytest.approx(-180, abs=8)


def test_lines_and_text_tilted_together_still_get_a_suggestion():
    page = printout()
    pen = ImageDraw.Draw(page)
    for y in range(114, 1340, 64):
        pen.line((84, y, 996, y), fill=85, width=3)
    assert measure(tilt(page, 1.7))["clockwise"] == pytest.approx(170, abs=8)


def test_noise_rules_frame_one_line_and_gradient_scene_abstain():
    blank = printout(rows=0)
    line, ruled, frame = blank.copy(), blank.copy(), blank.copy()
    ImageDraw.Draw(line).line((50, 270, 1040, 270), fill=0, width=3)
    for y in range(114, 1340, 64):
        ImageDraw.Draw(ruled).line((84, y, 996, y), fill=65, width=3)
    ImageDraw.Draw(frame).rectangle((75, 58, 1005, 1380), outline=0, width=5)
    scene = Image.linear_gradient("L").resize(blank.size)
    ImageDraw.Draw(scene).ellipse((710, 100, 990, 380), fill=249)
    from random import Random

    noise = Image.frombytes("L", (90, 120), Random(22).randbytes(90 * 120)).resize(blank.size)
    for page in (line, ruled, frame, printout(rows=1), scene, noise):
        assert measure(tilt(page, 1.7))["clockwise"] is None


def test_size_mode_and_contrast_before_native_work(monkeypatch):
    monkeypatch.setattr(skew, "_library", lambda: pytest.fail("Unexpected native call"))
    for mode, size in (("RGB", (500, 500)), ("L", (2801, 100)), ("L", (1000, 2001)), ("L", (0, 1))):
        with pytest.raises(ValueError):
            skew.measure(Image.new(mode, size), Event())
    for shade in (0, 127, 255):
        assert measure(Image.new("L", (1000, 2000), shade))["clockwise"] is None
    assert measure(Image.new("L", (2800, 32)))["clockwise"] is None
    cancel = Event()
    cancel.set()
    with pytest.raises(OcrCancelled):
        skew.measure(printout(), cancel)


def test_checksum_mismatch_never_attempts_to_load(tmp_path, monkeypatch):
    (tmp_path / skew._DLL).write_bytes(b"Not the pinned library")
    monkeypatch.setattr(skew, "_ROOT", tmp_path)
    monkeypatch.setattr(ctypes, "CDLL", lambda *a, **kw: pytest.fail("Loaded before verification"))
    with pytest.raises(OcrError, match="verify"):
        skew._library.__wrapped__()


def test_cancellation_frees_the_real_native_image(monkeypatch):
    cancel = Event()
    lib = skew._library()
    monitored = Mock(wraps=lib)

    def stop(*args):
        status = lib.pixFindSkew(*args)
        cancel.set()
        return status

    monitored.pixFindSkew.side_effect = stop
    monkeypatch.setattr(skew, "_library", lambda: monitored)
    with pytest.raises(OcrCancelled):
        skew.measure(printout(), cancel)
    monitored.pixFindSkewSweepAndSearch.assert_not_called()
    monitored.pixDestroy.assert_called_once()
