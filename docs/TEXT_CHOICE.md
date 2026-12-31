# Reviewing a text change in Editor

1. Select whole words on one line and choose **Replace text**. Check the page number, selected text, source font, point size and ink swatch. The adjacent hexadecimal value gives the screen RGB colour.
2. Type the replacement or leave the words intact for a spacing-only edit. Omit leading and trailing spaces. Check any message about which characters an embedded font can display.
3. Tab to **Character spacing (pt)** to adjust the spacing between characters. Positive values widen the gaps and negative values tighten them. Enter an absolute value in points using a decimal point or comma. **Reset** restores the PDF value. To keep the existing spacing, leave the field unchanged.
4. If the worker proposes another font, review the warning and explicitly choose **Use the substitute font for this change**. Tab moves between controls and Space toggles the checkbox.
5. Select **Preview** or press Enter. The document process renders the proposed change on a temporary copy. The dialog shows a magnified upright detail with a little context. Neighbouring words may extend past the edges. Review the fitted point size and any spacing change above the crop.
6. Use **Apply** or press Enter again on the focused button. Escape cancels, including during rendering. Changing the text, spacing or consent clears the preview. Use **Undo** to reverse an applied change and **Save copy** to write a separate PDF.

The allowed spacing is within ±6% of the fitted font size. At 18 pt this is ±1.08 pt. A wider replacement may need a smaller font and therefore a smaller spacing value. If the preview reports a fit error, move the spacing closer to zero or shorten the replacement. Original spacing displays up to six decimal places. Unchanged or reset values keep the original PDF precision.

Typing never requests a render. An invalid fit or unavailable character keeps Apply disabled. Shorten the replacement or select a wider range in the document. The dialog checks that the file, page, revision and selected words still match before editing. Closing the dialog discards consent for that attempt.

This workflow edits horizontal text. It cannot edit scan pixels or securely redact content. For selections on several lines see [paragraph replacement](REFLOW.md). The PDF worker can reject unsupported font resources, ambiguous selections and content it cannot safely isolate.

## Pair kerning

Editor can adjust several individual gaps on a single line.

1. Select **October** in the Riverwalk brief and choose **Replace text**. Finish any wording changes first. Changing the wording clears pair settings.
2. Place the cursor between **O** and **c**, or select those two letters. Check the pair shown beside **Kerning (pt)**. Enter `-0.5` to tighten that gap by half a point.
3. Place the cursor between **o** and **b** in the same word. Enter `0.5`. The two adjustments balance. The characters between the two gaps should shift left, and the remaining letters should keep their positions.
4. Preview the change. Check the size, pair count and nearby year. Apply, undo, redo and save a separate copy. Reopen it and select October again to inspect each gap. Set a pair to zero to remove just that adjustment or choose **Clear** to remove all pair settings. **Reset** affects uniform spacing.

Pair adjustments are additional to uniform spacing. Each adjustment and the resulting spacing must stay within ±6% of both original and fitted font sizes. Widening a gap may reduce the fitted size to keep subsequent text in place. Reopening a fitted word uses its saved size and width. Undo before saving to restore the earlier size exactly.

The editor can read simple numeric gaps between single-byte strings in one PDF text array. Gaps across spaces, complex positioning, changes that disappear at preview resolution and unsupported font encodings may be refused. Paragraph replacement still requires an uninterrupted string per row.

## Source verification

Source based on `7f1292a`, Windows 11 x64, Python 3.13.6, PySide6 6.11.3 and PyMuPDF 1.28.2 on 28 December 2026. Run from the repository root in a separate PowerShell session, without concurrent Windows UI Automation.

```powershell
.venv/Scripts/python -m pytest -q tests/test_text_choice.py tests/test_desktop.py::test_editor_text_and_image_commands -W error --tb=short
$env:QT_SCALE_FACTOR = '1.5'
.venv/Scripts/python -m pytest -q tests/test_text_choice.py tests/test_desktop.py::test_editor_text_and_image_commands -W error --tb=short
```

Both isolated runs passed 17 tests, taking 13.39 s and 10.59 s respectively. One earlier passing run before the spacing change emitted a Windows `0x8001010d` diagnostic while waiting for Qt events. It did not recur in these two runs. The cause is unresolved.

The rotated ReportLab fixture `spacing.pdf` used a single 18 pt Times-Bold run with +0.25 pt character spacing. Preview rejected +1.08 pt after fitting. After Reset, the keyboard workflow changed only “Green” to −0.125 pt spacing, followed by Undo, Redo and Save copy. PDFium measured a −0.375 pt difference per gap through the word and unchanged neighbouring character positions within 0.001 pt. Strict pypdf extraction retained the text and 90° rotation. The source remained byte-identical.

The 15-page ReportLab fixture `ink.pdf` exercises all 12 standard Latin faces and Times-Bold at all four page rotations. Changing “Green” to “Indigo” produced sizes matching ReportLab’s independent width estimates. The four Times-Bold previews were pixel-identical upright 648 × 330 crops, with the original 18 pt reduced to 17.27 pt. Strict pypdf reopen confirmed every replacement, the neighbouring words and all page rotations. The source remained byte-identical.

The generated `alias.pdf` page uses an unembedded WinAnsi Type 1 font named ArialMT. The dialog required consent to preview Helvetica, and cancelling then reopening cleared the checkbox. After Apply and Save copy, pypdf reported Helvetica for “Blue” and the original ArialMT for both neighbouring words. The source bytes were unchanged.

The local captures `build/text-choice/spacing-light.png` and `build/text-choice/spacing-dark.png` show the real Times-Bold crop, fitted at 16.73 pt with +0.25 pt spacing and 17.54 pt with −0.125 pt spacing respectively. Tests also cover a held Enter key, stale and delayed replies, changed selections, cancellation and worker errors. The synthetic inputs and output copies are generated under pytest temporary directories. Screen readers and packaged builds of this spacing control remain unverified here.
