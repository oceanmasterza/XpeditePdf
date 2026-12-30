# Fixed page numbers

In Editor, open **Pages → Page numbers**. You can also search for **footer** with Ctrl+K. Choose the physical page range, the starting number, minimum digits, optional text on either side and one of six positions. The preview shows the first and last labels. **Add numbers** applies one undoable change. Review the result and use **Save copy** with a new filename.

For example, number sheets 2 through 4. Enter 99 for the start, 4 for minimum digits, `REV-` for the prefix and `/A` for the suffix. The printed values will be `REV-0099/A`, `REV-0100/A` and `REV-0101/A`. Pages outside the range retain their appearance. A number longer than the chosen minimum expands. No digits are dropped.

## Headers and footers

In Editor, open **Pages > Headers and footers**. Enter fixed text or include the physical page number with `{page}` and the full document count with `{pages}`. Use up to 56 printable ASCII characters. Braces are reserved for these two fields.

For example, set pages 2 through 5 of a 12-page file to **Top left** and enter `Site review`. Check the preview, choose **Add text**, then repeat with **Bottom right** and `Sheet {page} of {pages}`. The second page will show `Sheet 2 of 12`. The first and last preview examples use the physical order after any page moves. Each edge has left, centre and right positions.

You can apply one header and one footer per page in this session. A regular page number occupies its selected edge. Two regular page-number ranges still cannot overlap. A clear white margin is required. Undo removes the most recent operation across its full range. Save a separate copy after reviewing the result. The text stays fixed when you move pages. Use **Remove running text** to take out labels created with the new removal markers, then add the updated text.

## Watermarks

Choose **Pages > Watermark** in Editor. Enter up to 40 printable ASCII characters, choose a page range and select 0, 30 or 45 degrees. The preview illustrates the tilt and opacity. Try **DRAFT** at 20% and 30 degrees first. The available opacity range is 5% to 60%. The gray text is centred and scaled separately on each displayed page, including cropped and rotated sheets. The actual size depends on the available space. Check the result before saving. Braces are literal in watermarks.

The watermark is selectable PDF text above existing page content. It may appear in search, text export and accessibility tools. It can affect later text or table detection. An annotation may cover it. It does not protect confidential information.

## Remove running text

Use **Pages > Remove running text** to choose a watermark, header or footer and an inclusive page range. Pages without the selected category are skipped. If there is no match anywhere in the range, no change is applied. Use Undo to reverse the removal or save to a separate file. Keep the original.

This works after reopening a saved copy when the individual XpeditePdf drawing programs and markers survive. Ordinary page numbers, older unmarked labels, third-party watermarks and flattened images are outside its scope. Another editor may rewrite the page streams and make removal unavailable. If a marked program fails verification the entire operation is discarded. The marker checks the drawing instructions and does not authenticate their author. Review all affected pages. This is not redaction. The new file can retain unused font and opacity resources.

## Before you start

* Finish OCR, text and image changes and page organisation first. Positioning follows each displayed page, including crop and quarter-turn rotation.
* Leave a clear white margin. The numbers are black, selectable 11 pt Helvetica with a baseline 32 pt from the indicated edge. Left and right positions start or finish 24 pt from the side. The centre position uses the width of each label. Reader search and text export can find the added text.
* Check the whole range. If the worker finds an occupied margin, an unsupported page or a verification problem, Editor discards the candidate. Try another position or a shorter range. The small diagram shows the selected position. Review the actual pages before saving.
* Page numbers are fixed page content. Add marks or number another disjoint range in the current session. To change the layout, undo numbering first. You can also save and reopen a copy. Reopened numbers stay on their pages when you rearrange them and can be hidden by further cropping.
* This does not change navigation labels, remove existing numbers, renumber automatically or check uniqueness across separate operations or files. Multi-file Bates numbering is still open.

## Current scope

Use decimal values from 0 through 999,999,999 and minimum widths from 1 through 9. The final value must also fit. Prefix and suffix may each contain up to 24 printable ASCII characters. Spaces count. Text is literal, including braces. The built-in PDF Helvetica font is not embedded. Expect some differences in letter shapes between readers. This workflow does not verify archival, accessibility or print conformance.

Numbering requires an editable document with copying and modification allowed. Unsupported cases include protected files, signatures or interactive forms, tagged or layered documents, inline images, ambiguous drawing scopes, oversized content programs and complex resources. The margin check samples the visible result in MuPDF at 144 dpi, checks extracted text and tests annotation rectangles. It cannot guarantee that all other viewers, zoom factors, printers or malformed documents will behave identically. Later marks can obscure numbers. Never use this to conceal information.

## Technical checks

Editor builds a disposable revision from the original and its journal. It inspects existing command scopes with MuPDF's native lexer, saves and restores the graphics state around the original ordered streams and appends a separate text program. It copies page resources and font mappings locally so shared neighbours retain their definitions. The chosen font key avoids existing top-level names. All pages must have visible and selectable numbers before the new history is recorded. Undo, redo and recovery repeat the same checks.

Before publication, check the page geometry, reference order, encoded stream bytes, decoding parameters and resource graph against the working copy. Keep the existing document and recovery record if the check fails. These checks do not attempt a whole-document equivalence proof. The replay cost grows with numbered pages and prior edits.
## Development evidence

29 December 2026. Source after 4d1cfb4 on the Windows 11 x64 development host. The combined command used .venv/Scripts/python -B -X faulthandler -W error -m pytest -q --tb=short with QT_QPA_PLATFORM=offscreen. The five tests/test_number*.py files ran with crop, review, reverse, deskew, command, recovery and compression checks. All 513 passed in build/numberRelated1.log. The dialog and live command subset passed 42 tests at 200% in build/numberLiveTwo.log. Separate runs of the 41 dialog tests passed at 100%, 125%, 150% and 200%. Inspected the light and dark previews including 356 logical pixels wide. The live worker check used a generated file and the real command palette.

Independent tests used pypdf for the page objects and PDFium for pixels and letter positions across 24 rotation, scale and placement combinations. The initial hidden-text checks missed clipped and empty ActualText glyphs. The second extraction now checks the physical text independently of those effects. A resource using 12.0 instead of 12 also reproduced a Save copy refusal in build/numberReg1.log. After checking exact integral normalization, all 50 cases in build/numberReg2.log passed, including mismatched values, cancellation, corrupted output, retry, undo, redo, crop, rotation and encrypted recovery. No silent numeric tolerance is applied to integers.

On a private copy of the supplied Library report (SHA-256 33d0ced1b89173ddd284bc658d2547b8035d4c0e45abd46dae1aa1b097fc25d3), checked REV-0099/A to REV-0101/A with undo, redo, Save copy, unchanged source bytes and independent text extraction in both readers. On all three pages the PDFium pixel changes at 144 dpi were confined to the box (551, 1503) through (674, 1521). Inspected the three footers in build/num-owner1. Run .venv/Scripts/python -B -W error -m tests.frozen_number_pages --fixtures-only for the separate five-sheet rotation and crop case. A headless run passed in build/numbering-ui/run-4vbbdfbk. Native packaged test pending.

The worker declines a page above 8 MiB of decoded page commands, 4,096 input content streams or 256 local font or resource keys. Verification also limits depth and total work per resource tree. The physical page must be at least 64 pt tall and fit the number with the specified margins. Neither dimension may exceed 2,000,000 pt.
