# Straighten a scanned page

In Editor, choose **Pages → Straighten scan…** or type **deskew** in Ctrl+K. For a sideways page, use Check scan orientation first. Straighten the scan before adding highlights, sticky notes or a searchable text layer.

1. Compare the same page at left and right. Check printed words against the horizontal guides. Rules and stamps can suggest the wrong angle.
2. Change the angle with the minus and plus buttons or Up and Down in the angle box. Each step is 0.05°. Positive turns clockwise. Type up to two decimal places using a point or comma. The maximum turn in either direction is 5°.
3. Zoom from Fit page to 2×, 4× or 8×. Drag either panel or focus the preview and use the arrow keys. Both views move together. Clear Guides for an unobstructed view. Reset restores the suggested angle or zero.
4. **Keep original** is the default. Select **Apply angle** only after checking. Use Undo to return to the scan before trying a different angle. Choose Save copy for a separate PDF. OCR is a separate action.

The original paper size stays the same. The printed content gets smaller so all four corners stay visible. White space can appear around it. Greyscale is for review only. The edit preserves the embedded colour image and changes where it draws. **Measurements on the printed content must be recalibrated.** Do not use this to remove information.

## Which pages work

The first implementation handles one simple, opaque, full-page image in a single page program. It supports common JPEG and PNG scans in PDF, including pages turned by a multiple of 90°. A weak or contradictory result can leave the angle at zero. Enter a manual angle if appropriate. The detector looks for horizontal text lines. It cannot tell upright text from upside down.

Use plain PDFs through 1.7 without forms, signatures, tagging, navigation, layers or actions. Use a rectangular sheet from 12 to 14,400 points per side, with origin zero, ordinary units, no crop, print boxes, annotations, OCR or other overlaid text. The tool declines masks, partial or clipped images, inline images, multiple content streams, JPX, JBIG2 and unsupported colour spaces. Supported images are 1- or 8-bit DeviceGray or DeviceRGB and selected matching ICC profiles. Initial bounds are 12 million image pixels, 32 MiB of encoded streams, a 4 KiB drawing program and 4 MiB per profile. An earlier correction already wraps the page program and cannot be stacked. Reopen the original or undo that change.

This step does not flatten fields, remove noise, correct perspective or straighten several pages at once. Very sparse or repetitive text, diagrams, rotated captions and paper patterns need particular care. The detector can be wrong even when it offers an angle.

## How it works

The serial document worker reconstructs a disposable revision, verifies the image draw, then renders at up to 180 dpi, 2 million pixels and 2,800 pixels per edge. Pillow creates a one-bit mask. The worker verifies the bundled Leptonica 1.87.0 library and uses its native skew search at two resolutions. A ratio of scores is internal evidence, never a probability. Check text bands, edge alignment and conflicting regions before proposing an angle. Decline nonzero estimates with less than 3% improvement in edge concentration. Suggestions are never applied automatically.

A review belongs to one file, tab, page and revision. Dismissing or cancelling leaves history untouched. A change records an integer number of hundredths of a degree. Redo and recovery reuse the chosen value. The preview and PDF writer use the same centred rotation and uniform fit, reserving a quarter point along the limiting edges. The write operation places a graphics-state save, transformation and restore around the existing stream. It does not rewrite a shared image. The working copy must show one corrected image inside the page before it can replace the previous revision.

Before publication, follow changed pages through reorder, duplication and deletion. Compare final geometry, ordered drawing streams, decoding parameters, complete image and colour resources including referenced profile bytes. Read encoded streams in 256 KiB blocks with cancellation checks. A failed comparison blocks publication and retains recovery. These checks compare the working revision and staged copy. They cannot certify arbitrary PDFs, colour-managed output or the accuracy of the suggested angle.

## Reproduction

From a prepared Windows checkout, run the focused checks with the following commands.

```powershell
.venv/Scripts/python -B -W error -m pytest -q tests/test_skew.py tests/test_deskew.py tests/test_straighten.py tests/test_deskew_ocr.py tests/test_straighten_dialog.py
.venv/Scripts/python -B -W error -m tests.frozen_straighten --fixtures-only
```

Use the separate packaged test with `--bundle dist/<revision>/XpeditePdf` on a build containing the command. This launches an interactive Editor on a generated fixture with an isolated profile. Do not overlap native desktop tests.

The source checks on 29 December 2026 used generated documents only. A two-page scan shared an image between an upright page and a sideways one. PDFium measured the first baseline at −2.507° before the change and −0.034° afterwards. The 2.50° clockwise turn fit at 94.48%. All four corner marks remained. The second page's rendered pixels and shared image samples matched. See build/straighten-ui/run-bgs1xoy1/fixtures.json.

Four controlled invoices covered English, Spanish, German and French. Two used a suggested angle and two used a manual one. After OCR, PDFium placed 88 of 88 word centres inside the expected ink boxes. The checks cover exact text and amounts, duplicate OCR refusal and retained visible pixels. These clean Vera-font examples do not measure general scanner accuracy. A separate set of 15 ruler patterns and 12 mixed invoices produced no suggestions after a reviewer demonstrated false alignment to a ruling. No real customer documents were used.
## Review and testing record

29 December 2026. The initial duplicate test expected a three-stream array after fullcopy_page combined it into one equivalent stream. Verified all seven graphics operations and operands and corrected the assertion. Subsequent 73 passes in build/straightStageB.log. The independent review then changed a nested indirect Filter and Predictor while retaining the exact program bytes. Both faults could pass the earlier check. Shared stream verification now rejects both for crops and deskew. 149 tests passed in build/straightStageC.log.

The first desktop check timed out after a click on Undo while a page was still loading. Undo and Redo now require a ready page. An independent interaction review showed a spin box silently omitting invalid digits. The final field checks the complete entry on every change and rechecks on acceptance. Tab reaches Apply, and Enter in the angle box cannot apply. The dialog uses an additional control row on a small screen. Photographs, physical display scaling, assistive device operation and native packaged interaction are still open.

Seven Editor cases passed separately at QT_SCALE_FACTOR 1, 1.5 and 2 under offscreen Qt. See build/straightUIF, straightUIF150 and straightUIF200 and the matching .log files. Inspected the suggested angle at 200%, the dark zoom at 150% and manual input at 100%. A combined 509 cases passed with -W error in build/straightMix.log. As in earlier [virtual print checks](PRINT_PREVIEW.md), 36 handled 0x80040155 diagnostics appeared when constructing QPrinter. No physical output. After adding an end-to-end field-report search for all five “North pier” occurrences, 34 checks passed in build/straightReport.log (test_skew.py and test_deskew_ocr.py).

### Ruled forms and decimal input

29 December 2026, source after 4d1cfb4. The detector now checks repeated dash patterns, leading-edge spacing across the interior of candidate text bands and whether a small turn improves alignment within each band. These checks can withhold a suggested angle. The user retains manual control.

The generated grid in build/straighten-edges/angles.py combined nine text angles and nine ruling angles with two types of guide. All 144 conflicting cases withheld suggestions. Of 18 matching cases, 17 returned the expected angle within 0.08°. The +1° dashed sheet required manual review. Printout checks at 320 and 480 pixels also withheld suggestions. This small synthetic set does not establish accuracy for real forms. See angles.log and final-checks.log in the same directory. The offscreen OCR and correction suite passed 330 checks, including decimal-comma entry and cancellation. Independent review identified a repeated dash-dot-dot pattern and verified 16 patterned guides after correction.
