# Edit a single picture

In Editor select **Edit image**. Click a box on the preview, or use the arrow keys in the placement list. Each number identifies a position on the displayed page. The list shows source image pixels, the top-left position and the displayed box size in PDF points. The preview follows page rotation. On pages with more than 64 positions only the selected box has a number.

**Only this placement** is the default when available. Changing rows clears a previous document-wide choice. When a placement cannot be isolated, the dialog explains why and starts with neither option selected. **Choose replacement…** stays disabled until a valid scope is chosen.

**Every use of this image in the PDF** affects the same shared image object, including uses on other pages or outside the preview. Images that look alike can be separate objects. The global operation requires a second confirmation after picking a PNG or JPEG. Enter on the default warning button and Escape both cancel. The picker sends a placement identifier for single edits, omitting it only after explicit global confirmation. The worker performs final safety checks and can refuse a change.

The replacement fills the original bounds and can stretch. Review the result, use Undo if needed and choose Save copy to keep changes. This tool does not remove all underlying data or provide redaction.

## Opacity and blend mode

Select **Only this placement** and choose **Opacity and blend…**. Enter 1–100% opacity, choose a blend mode, or set both. **Keep existing** preserves that attribute. Try **Multiply** to darken overlapping colors or **Screen** to lighten them. Select **Preview** and check the whole page before choosing **Apply**. Changes to either field require a fresh preview.

Transparency can reveal artwork or text behind the image. It cannot redact content. The image samples stay intact. The new settings apply only while drawing this placement. Repeated changes add graphics instructions. Undo or save a copy and reopen it to review the result.

The worker checks a directly named image and its placement before applying the change. It refuses ambiguous, masked, linked or unsupported placements and edits with no visible difference at review resolution. For faint images omitted from normal text extraction, the worker checks the drawing geometry against the page instructions. A previous clip stays in place.

## Crop one placement

Versions through 55b0756 use the older **Replace image** command. New source adds cropping in **Edit image**. Select one placement, keep **Only this placement** selected, then choose **Crop image…**. Drag one of the eight handles or enter percentages for the left, top, right and bottom edges as they appear on screen. Positive values trim inward. Enter at most one decimal place. Each pair must leave a positive area. Arrow keys change an edge by 0.1 percentage point. Page Up and Page Down change it by one. **Reset** clears all four fields. Escape cancels.

Choose **Crop image** to apply the change. Pixels retain their original position and scale. Compare the result to the original and choose Undo if needed. The preview uses a snapshot of the displayed page. Other drawings may appear inside it. **Cropping can reveal artwork underneath. Every original image pixel remains recoverable.** Never crop to redact.

Only fully visible, axis-aligned, directly named placements with a verifiable stream are supported. Already clipped content, unfinished paths, the same position occupied by several images and unsafe text or label associations can prevent a crop. Undo a previous crop before adjusting those edges again. A crop too small to change the review render may be refused. Other placements of the same image remain editable where supported.

### Implementation and checks

29 December 2026. The [LibreOffice keep-scale controls](https://help.libreoffice.org/latest/en-US/text/shared/01/05030800.html), [Draw handles](https://help.libreoffice.org/latest/en-GB/text/shared/02/24100000.html) and [GIMP crop tool](https://docs.gimp.org/3.0/en/gimp-tool-crop.html) informed the four numeric edges, eight handles and shaded discarded area. The implementation reuses the project's Qt placement selector, MuPDF lexer, image matrices and content stream copying. No new runtime dependency. A local graphics-state pair clips one image draw, leaving the sample data, scale and shared streams intact.

The [worker checks](../tests/test_crop.py) include 32 combinations of signed image transforms and page rotations. Independent PDFium renders at twice normal size matched every expected pixel. pypdf checked the other placements, stream slots, text and image samples. Replay used actual DPAPI recovery. The [desktop checks](../tests/test_image_choice.py) used the real Editor and worker to cancel, crop the second placement, undo, redo, save and compare both pages. See build/crop-desktop.log and build/crop-geometry.log. The independent overlap review verified eight cases against a ReportLab clipping path with mirrored images, transparency, other drawings, custom scale, shifted crop and recovery. See build/crop-review/overlap.log. The [field and preview checks](../tests/test_crop_choice.py) cover validation, dragging, keyboard, stale documents and coordinates. Inspected dark and compact light 150% Qt captures in build/crop-ui/integrated-*.png.

## Image and accessibility checks after 55b0756

Use a complete single-frame PNG or JPEG, up to 50 megapixels and 64 MiB, RGB or greyscale up to 8 bits per channel. Preview the result closely. Editor checks the file under a read lock before committing the edit and stores the prepared pixels or original encoded bytes for recovery. A phone photo with an EXIF transform is turned upright using Pillow. The transformed image is saved internally as PNG to avoid another lossy encode. The same byte limit applies after that conversion. Dots per inch do not resize an existing box. An older journal that cannot be interpreted without changing the image is kept and restoration stops.

If an image is masked, conditional or part of a tagged PDF, both choices are disabled. Accessible descriptions can come from a parent figure or an object reference outside the visible text. A page that reports a possible description through MuPDF is likewise blocked. The guard can refuse an image unrelated to a label. A global change can affect an image used by a pattern, mask, nested drawing, thumbnail or annotation on a different page. The worker refuses the edit if it finds such a reference. A direct placement can sometimes still be isolated. Shared images with invisible or overlapping text remain restricted.

The checks cover file boundaries, frame counts, PNG checksums, decoding errors and orientation. Decoders can still accept internal damage in a JPEG with an intact end marker or an incomplete compressed PNG stream inside a valid chunk. A photo can also contain location or camera metadata. Keep the original, inspect the saved result and use only trusted files.

### Verification on Windows 11 build 22631

The [direct label](../tests/test_image_labels.py), [tag tree](../tests/test_image_tagged.py) and [shared drawing](../tests/test_image_uses.py) tests verify refusal without replacing protected recovery records or changing the live edit history. The [photo tests](../tests/test_replacement_input.py) check orientation against independently specified colour quadrants after a PDFium reopen, both scopes, malformed files and recovery after deleting the external photo. The [picker tests](../tests/test_image_choice.py) exercise selection, scope and the disabled file prompt.

Before the decoder change, 16 of 22 input and orientation tests failed. Separate review reproduced 10 global changes behind stale text, five problematic recovery cases and tagged figures missed by a native metatext-only test. After the changes, 201 combined checks passed in 10.24 s. See build/image-extended.log. Independent verification passed 32 combinations of EXIF orientations, file types and scopes after recovery with the external image removed. See build/image-uses/README.md, orientation.json, tagged.json and legacy.json. Inspected Windows Qt captures of the restricted state in light and dark themes at 850 × 515 and 700 × 464, saved under build/image-uses/windows-blocked-*.png. The generic offscreen plugin showed missing glyphs. The Windows platform plugin rendered both notices legibly.

## Source verification

Windows 11 x64 on 28 December 2026, source based on `c23197d`, Python 3.13.6, Qt 6.11.3. Run from the project root, separately from UI Automation tests.

```powershell
.venv/Scripts/python -m pytest -q tests/test_image_choice.py tests/test_desktop.py -k image -W error --tb=short
```

16 passed at default scale and at `QT_SCALE_FACTOR=1.5`. The tests include keyboard and mouse targeting, unsupported selections, cancellation, changed revisions, invalid identifiers and warning defaults. Two real Editor runs used a generated PDF with two uses of one image on a 90° rotated page and a third use on another page. After undo, redo and Save copy, PDFium confirmed either only the selected instance or all three changed from green to blue. The original bytes were unchanged.

Light and dark previews were checked in memory at 850 × 515 and 700 × 420 logical pixels. A synthetic 4,096-box diagnostic reduced three selection repaints from 126–136 ms to about 17 ms each after batching outlines. This is a short local diagnostic. Screen readers, dense production scans and packaged-build accessibility remain unverified here.
