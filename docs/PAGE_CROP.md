# Crop the current page

**Cropping leaves the original page data in the file. Anyone can recover the hidden margins.** Use only test documents. Cropping cannot remove confidential information.

1. In Editor open **Library report.pdf** on page 1. Choose **Pages → Crop page**. Drag any edge or corner, or enter a percentage to remove along each displayed edge. Up and Down change a tenth of a percent. Hold Shift for a whole percent. Enter up to one decimal place, using a dot or comma.
2. Choose **Trim 5% on each side**. Expect a 550.8 × 712.8 pt page. The shaded portions will be hidden. Review the boundaries and check numbers. Click **Apply crop**.
3. Undo and redo, then **Save copy** to a new path. Check that only page 1 changed, both other pages remain full size and the original is intact. Try again after rotating the original to check that the left margin follows the visible left edge.

Reset margins clears this draft. Undo reverses an applied crop during this editing session. A second crop starts from the new visible area. Restoring hidden margins in an existing PDF and cropping several pages together remain open. See [Resize page](#resize-page) for changing sheet size and artwork scale.

## Page coordinates and replay

A crop operation holds the page index and four integer tenths of a percent in left, top, right, bottom order. Each opposing pair must sum to less than 1,000. The remaining width and height must each be at least 12 physical PDF points with the document's UserUnit applied. The retained area is stored as a new local CropBox on that leaf of a disposable revision. Rotation maps the displayed sides onto the original PDF rectangle. No translation of artwork or annotations is needed. MediaBox, TrimBox, ArtBox, BleedBox and shared arrays stay untouched. The full rewrite can change cross-reference offsets, the second file identifier and the file encoding.

Incoming destination checks inspect page dictionaries throughout the PDF, with cancellation. Initial support includes simple web links, Fit and explicit in-bounds XYZ destinations. The operation declines unsupported navigation, actions, outlines, ambiguous source geometry, clipped link or annotation bounds, and certain rotated notes. An active OCR correction layer stores coordinates relative to the old page bounds. Apply crop before OCR, or save and reopen a searchable copy first. The same restriction applies on recovery after page reorder or duplication.

The stage verifier follows cropped pages through reordering, duplication, deletion and recropping. It checks page geometry and annotation bounds in the saved output before publication. Edits are replayed through the same protected local journal and candidate workflow as rotation.

## Reading after a crop

The preview warns if an edge intersects a word the current view can locate. This cannot identify all words in scans, pictures, unusual scripts or drawings. In an independent test trimming 40.5% from a page changed the extracted amount 9375.35 to 375.35. Source now checks for partially retained numeric words on cropped pages. It reads the full word bounds locally, without copying that wider text into selection or output. On detection it retains the visual page, suppresses selection, and declines automatic translation, TXT, JSON, Word, spreadsheet export and narration for that page. This can also refuse some legitimate content close to the edge. Search, copied PDFs, images and other applications may still show partial values. Always inspect the original.

## References and evidence

Reviewed on 29 December 2026. [PDF Arranger](https://github.com/pdfarranger/pdfarranger/blob/main/pdfarranger/exporter.py#L110-L135) maps the requested edges through the page rotation. [pdfCropMargins](https://github.com/abarker/pdfCropMargins) supports choosing the boxes to change. [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/page.html#Page.set_mediabox) describes how changing the media box affects other boxes. [pypdf](https://pypdf.readthedocs.io/en/stable/user/cropping-and-transforming.html) explains why cropping cannot redact data. We reused the existing native document engine and the displayed-edge interaction pattern. No new runtime component or third-party source file was added.

* On the development PC, all 48 generated combinations of four quarter turns, three page origins and four initial crop layouts passed independent pypdf and PDFium comparisons. The visible RGB matched exactly, the other page stayed unchanged, and the cropped text remained extractable via pypdf. See build/crop-eval-recog/production-sc8nl3yw. Fourteen additional rotations including negative and over-360° values matched the independent reviewer’s reference crops.
* A separate owner sample check under build/crop-demo-5flvo0yw showed a three-page PDF with a 612 × 792 pt first MediaBox and CropBox [30.6, 39.6, 581.4, 752.4]. The original digest stayed identical.
* Run `.venv/Scripts/python -B -W error -m pytest -q tests/test_page_crop.py tests/test_page_crop_dialog.py tests/test_crop_amounts.py`. Repeat the GUI tests with QT_SCALE_FACTOR=1.5. The offscreen tests exercise drag, percentages, keyboard, small screens, live worker, Undo, Redo, Save Copy, rotated independent reopen, unchanged originals, active and recovered OCR histories and staged mutations. The opt-in packaged check is `.venv/Scripts/python -B -m tests.frozen_crop_page --bundle <path-to-PDFSuite>`.
### Staged page contents

An independent fault injection kept the correct geometry while removing or replacing page content. The initial check accepted those damaged copies. The verifier now follows the ordered Contents references for each surviving crop, checks stream lengths and filter settings, and compares SHA-256 over the encoded stream bytes in 256 KiB blocks. The large-file route uses one additional held-handle cursor to avoid loading entire streams in the independent reader. It declines publication if the required adapter is unavailable. It does not check every referenced image, font, appearance or rendered pixel.

The production engine suite passed 87 tests. All six earlier injected omission, swap and blank cases were rejected on retry. Tests also cover changed bytes at the same length, reordering, filter parameters, direct and indirect arrays, new OCR, text replacement and markup after a crop. Small inputs forced the large-file verifier in these regression tests. The following trial uses the full document.
## Full 11.33 GB trial

29 December 2026, Windows 11 x64 development PC, source after 503139c. Ran `.venv/Scripts/python -u -B -W error -m benchmarks.dense_crop build/fixtures/dense-gvhi1pwq/survey.pdf --run`. This opt-in trial requires space for a full copy plus 2 GiB, and the external Poppler pdftoppm program. The serial document engine turned page 1,280 by 90° and removed 10%, 12.5%, 20% and 25% from its displayed edges. The visible area became 504 × 360 pt with an unrotated crop [72, 72, 432, 576]. The result was 11,325,190,006 bytes with its final index at 11,325,147,505. Strict pypdf checked 3,844 live objects and every sheet. All 1,280 full RGB streams, page operators and labels matched the source. Both files had 448 object offsets beyond 10 billion bytes. Original SHA-256 f810d982b72f946e5e5124dbe4af61271f2d6feec1880586ebf6d88fdb1d7a63 was retained.

The initial visual check failed when PDFium could not load the last page of the original. This matches the [known large-offset limit](DENSE_RESULTS.md). Comparing a rotated, already rendered Poppler image with the directly rendered crop also differed, with channel mean absolute errors of 9.44, 6.44 and 5.75 at 72 dpi. We changed the visual controls and reran verification on the same saved copy. No crop or writer code changed.

* Strict pypdf isolated the last sheet of each file. PDFium rendered the independently rotated source. Its exact expected subrectangle and the isolated saved sheet were byte-identical at 504 × 360 pixels.
* Poppler 26.11.0 rendered page 1,280 directly from the large saved file, respecting CropBox. All RGB bytes matched the rendering of a separate reference PDF built by applying the expected rotation and numeric bounds to the last source sheet via pypdf. Both runs reported missing Symbol and ArialUnicode display fonts. This fixture uses Helvetica-Bold.

The checks compare each renderer against its own reference. They do not establish that different renderers choose identical pixels. The first failed attempt has no final timings. See build/first-dense-crop.log, build/proofCropDemo.log and build/dense-crop-vpla52g1/verified.json. The full result SHA-256 was fe1a6922d6584df1b898803651f8dd76217515db976528a8139817cb3cdef733.

## Resize page

Development source after 173b8f1. Open **Pages → Resize page** in Editor. Choose A3, A4, A5, Letter, Legal or custom dimensions in millimetres, inches or points. Swap width and height for landscape paper. Each displayed edge must be between 12 and 14,400 points. Values are recorded to the nearest hundredth of a point. Review the centred preview, scale and resulting sheet dimensions. Apply, then Save copy. Undo removes the whole change.

This operation fits the current visible page proportionally. The extra space becomes blank margin. It keeps rotation, normalises UserUnit into the artwork scale, and sets both MediaBox and CropBox to the new dimensions in the underlying orientation. Trim, art and bleed rectangles must fit the original visible area. The worker wraps the existing drawing streams with a transform and clipping rectangle after checking the drawing commands. **Hidden material remains recoverable. Resizing cannot redact a page.**

Simple link rectangles, explicit incoming XYZ destinations, Fit links and supported standalone shape and text markup move with the artwork. Existing bookmarks, some actions, linked annotations, unsupported appearance types, unsafe drawing programs and a cropped numeric word can prevent resizing. Save and reopen before resizing an active OCR layer or recently imported links. The save verifier compares geometry, drawing streams, annotation rectangles, points and link destinations before publishing. It does not compare all fonts, resources or rendered pixels. Review the copy in another viewer before relying on it.
