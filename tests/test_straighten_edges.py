"""Ruling must not dictate a turn. Typed degrees require an explicit approval."""

from pathlib import Path
from types import SimpleNamespace

import pytest
import reportlab
from PIL import Image, ImageChops, ImageDraw, ImageFont
from PySide6.QtCore import QEvent, QLocale, Qt
from PySide6.QtGui import QImage, QKeyEvent
from PySide6.QtTest import QTest

from apps import straighten
from tests.test_marks_dialog import offscreen_fonts as offscreen_fonts
from tests.test_skew import measure, tilt
from tests.test_skew import pytestmark as needs_leptonica
from tests.test_text_choice import Host, wait
from tests.test_text_choice import app as app


def ruled(kind, angle, text):
    """The printed grid and the later overprint have independent orientations."""
    stock = Image.new("L", (640, 480), 255)
    label = stock.copy()
    draw = ImageDraw.Draw(stock)
    for y in range(50, 455, 40):
        if kind == "ruler":
            draw.line((24, y, 610, y), fill=0, width=3)
            for i, x in enumerate(range(30, 606, 14)):
                draw.line((x, y, x, y + (7 if i % 5 else 16)), fill=0, width=2)
        else:
            for x in range(25, 596, 25):
                draw.rectangle((x, y, x + 12, y + 2), fill=0)
                draw.rectangle((x + 18, y, x + 20, y + 2), fill=0)
    if text is None:
        return tilt(stock, angle)
    font = ImageFont.truetype(str(Path(reportlab.__file__).parent / "fonts/Vera.ttf"), 18)
    draw = ImageDraw.Draw(label)
    for y in range(24, 264, 40):
        draw.text((34, y), f"Invoice reference HN-{y:03}   West quay 17", fill=12, font=font)
    return ImageChops.darker(tilt(stock, angle), tilt(label, text))


@needs_leptonica
@pytest.mark.parametrize(
    "kind,angle,text",
    [
        ("dashes", 2, None),
        ("dashes", 2, 0),
        ("ruler", 2, 0),
        ("ruler", 2, -1),
        ("ruler", -3, 3),
        ("ruler", 0.5, 0),
        ("ruler", -4, 0),
        ("ruler", 0.5, -4),
        ("dashes", 0, 2),
    ],
)
def test_ruling_is_not_evidence_of_text_angle(kind, angle, text):
    assert measure(ruled(kind, angle, text))["clockwise"] is None


@needs_leptonica
@pytest.mark.parametrize("pitch,parts", [(36, 3), (46, 4), (60, 5)])
def test_repeating_dash_and_dot_sequences_are_not_text(pitch, parts):
    stock = Image.new("L", (640, 480), 255)
    draw = ImageDraw.Draw(stock)
    pattern = [(0, 13), (18, 3), (25, 6), (35, 5), (46, 4)]
    for y in range(50, 455, 40):
        for x in range(25, 596, pitch):
            for offset, width in pattern[:parts]:
                left = x + offset
                draw.rectangle((left, y, left + width - 1, y + 6), fill=0)
    assert measure(tilt(stock, 2))["clockwise"] is None


@needs_leptonica
@pytest.mark.parametrize("kind", ["ruler", "dashes"])
def test_matching_print_and_overprint_can_still_be_straightened(kind):
    assert measure(ruled(kind, 2, 2))["clockwise"] == pytest.approx(200, abs=8)


@pytest.fixture
def review(app):
    owner = Host()
    owner.print_job = None
    owner.editor = True
    owner.navigation = SimpleNamespace(active=lambda: True)
    owner.show()
    try:
        straighten.start(owner)
        image = QImage(128, 96, QImage.Format.Format_RGB888)
        image.fill(Qt.GlobalColor.white)
        owner.answer(dict(image=image, paper=[256, 192], clockwise=198))
        wait(lambda: isinstance(app.activeModalWidget(), straighten.Review))
        dialog = app.activeModalWidget()
        dialog.angle.setFocus()
        wait(dialog.angle.hasFocus)
        yield owner, dialog
    finally:
        for dialog in owner.findChildren(straighten.Review):
            dialog.reject()
        owner.close()
        owner.deleteLater()
        QTest.qWait(10)


@pytest.mark.parametrize(
    "locale,typed,value",
    [
        ("de_DE", "-1,25", -125),
        ("fr_FR", "+2,50", 250),
        ("en_US", ",05", 5),
        ("nl_NL", "-5,00", -500),
    ],
)
def test_keyboard_comma_updates_the_preview_and_applies_exactly_once(review, locale, typed, value):
    owner, dialog = review
    dialog.setLocale(QLocale(locale))
    field = dialog.angle
    assert field.locale().name() == locale
    QTest.keyClick(field, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClicks(field, typed)
    assert field.text() == typed
    assert dialog.panels.angle == value and dialog.apply.isEnabled()
    direction = "clockwise" if value > 0 else "counterclockwise"
    assert f"{abs(value) / 100:.2f}° {direction}" in dialog.detail.text()
    QTest.keyClick(field, Qt.Key.Key_Return)
    assert dialog.isVisible() and not owner.edits
    dialog.apply.setFocus()
    wait(dialog.apply.hasFocus)
    QTest.keyClick(dialog.apply, Qt.Key.Key_Return)
    assert owner.edits == [("deskew", dict(clockwise=value))]


def test_decimal_keypad_comma_never_accepts_a_previous_valid_prefix(review, app):
    owner, dialog = review
    dialog.setLocale(QLocale("de_DE"))
    field = dialog.angle
    field.selectAll()
    QTest.keyClicks(field, "-1")
    # A decimal key may send a period key code but a localized comma in text().
    for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        app.sendEvent(
            field, QKeyEvent(kind, Qt.Key.Key_Period, Qt.KeyboardModifier.KeypadModifier, ",")
        )
    assert field.text() == "-1," and not dialog.apply.isEnabled()
    QTest.keyClicks(field, "25")
    assert dialog.panels.angle == -125 and dialog.apply.isEnabled()
    QTest.keyClicks(field, "6")
    assert field.text() == "-1,256" and not dialog.apply.isEnabled()
    QTest.keyClick(field, Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier)
    assert dialog.isVisible() and field.hasFocus() and not owner.edits
    QTest.keyClick(field, Qt.Key.Key_Backspace)
    QTest.keyClick(field, Qt.Key.Key_Up)
    assert dialog.panels.angle == -120
    QTest.keyClick(field, Qt.Key.Key_Escape)
    assert not owner.edits
