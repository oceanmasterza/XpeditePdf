# Try XpeditePdf Reader and Editor on Windows x64

**Engineering preview.** Use the supplied samples or trusted disposable files on a private local NTFS drive. Keep your originals. The apps are unsigned. Check BUILD.txt and notices/KNOWN_ISSUES.md in the application folder. Clean Windows 10 and 11 installations remain unverified.

## First five minutes

1. Run XpeditePdf-Setup.exe into a new folder or unpack the portable ZIP. Keep all application files together. Extract the matching sample ZIP to a separate folder. If you already have an owner-local folder, open XpeditePdf and find the examples in Samples alongside it.
2. Start **Reader.exe** and open **Library report.pdf**. Go to page 2, zoom in and select **invoice number**. Choose **Highlight**, then **Edit**. Look for the same words, zoom and scroll position.
3. Rotate the page, undo and redo. Choose **Save copy** with a new filename. Reopen it and look for the highlight on the rotated page. Open the original beside it. The original should still be upright and unmarked.
4. Try **100000 pages.pdf**. Go to the last page, then back to the first. Search for **ID100000**. Try cancelling a new search for a phrase that is absent.
5. Open **Editor.exe** and try the [text and image comparison](#compare-a-text-and-image-edit) with **Service review.pdf**. The kit includes a separate expected result.

To keep two branches of an edit, try [saved versions](#keep-a-version-across-sessions). For OCR, translation, conversion and print preview, follow the [walkthrough](#walkthrough). English–Spanish translation needs the separate pack described below. No pack is needed for English OCR.

**Keep outputs private.** Check scan word order, numbers and names against the original. Hidden text, images, reset values and metadata may survive edits, exports or page selection. None of these actions is redaction. Avoid malformed rotations. After any interruption, check the destination before retrying. See [older build warnings](#earlier-builds) if comparing versions.

## Review a bridge report

1. In Reader open **Bridge notes.pdf**. Press Ctrl+Alt+C to see all three notes. Type **drainage** and choose **Open mark**. Page 3 should open with the matching read-only note selected. Use Alt+Page Up to return to the earlier marked sheet on page 1. Close Page comments and double-click the note icon to reopen it. See [All comments](MARKS.md#find-a-comment-anywhere-in-the-pdf).
2. With the original open, choose **Tabs and windows → Compare PDFs with shifted pages** and select **Bridge notes - revised.pdf**. The new cover should appear as an unpaired disk page. Working page 2 should match disk page 3 except for the Midspan visit moving from 12 May to 19 May. Clear **Only findings** to see all four rows. Save the list to a new CSV. The first working page number should be blank. See [suggested pairs](COMPARE.md#when-pages-have-moved).
3. In either app press Ctrl+N. Choose **From images**, then **Add images** and select **Bridge scans.tif**. Create a PDF with a new name. Expect two upright letter-size pages, with no repeated or clipped edges. These are images of the first two original sheets without the notes. See [TIFF import](TIFF_CHOICE.md#combine-files-into-a-pdf).

## Read protected files and change reading colours

Source after 013a47b. These controls are absent from 0c3ecf4 and earlier builds.

* On a text page, press **Ctrl+Shift+I**. Compare the dark paper and light letters with the original. Photos, coloured labels and some complex pages keep their colours. Press the shortcut again to restore original colours. The moon button changes the interface independently. Check preview, presentation and exported images in original colours.
* If you have a disposable password-protected test PDF, select **Open**, verify the filename and folder and cancel the prompt once. Reopen with its correct password and try a search. Selection, print, editing and saving should be unavailable. Do not enter a personal or reused password in an engineering build.

## Review blank and repeated pages

Open a fresh **Library report.pdf** in Editor. On the first page choose **Pages → Duplicate page**. Then choose **Pages → Find blank and repeated pages**. Compare the new page 2 with page 1. Try **Go to earlier page**, reopen the list and press Enter on the repeat. Undo the duplication and check that the repeat is gone. Try the same check on the three blank sheets from the creation exercise.

Review leaves the file intact. A matching picture can hide different text or other details. Some pages may be skipped and noisy scans can be missed. Inspect before deleting anything.

## Present and crop

Open **Library report.pdf** in Reader. On page 2, select a word and add a highlight. Press F5. Check the highlight, press Right and then Left, and use B to hide and reveal the picture. F6 opens the slide number field. Press Esc. Check that the same page, selection, zoom, scroll position and unsaved highlight are still there.

In Editor, reopen a clean copy of **Library report.pdf** on page 1. Choose **Pages → Crop page**. Click **Trim 5% on each side** and check for 550.8 × 712.8 pt. Try moving a handle. Apply the crop, undo, redo and save to a new file. Check the margins on page 1 and compare pages 2 and 3 with the original. Anyone can recover cropped content. Check every number near an edge. The app can refuse a crop that hides a link target or a mark.

## Getting started

Setup installs XpeditePdf Reader and XpeditePdf Editor for the current user. It does not change your default PDF application. Existing builds cannot be upgraded in place. Always keep documents outside the install folder. Windows 11 build 22631 was used for development. Clean Windows 10 and 11 validation remains open. An x64 Microsoft Visual C++ runtime may be required.

The installer and portable ZIP keep it separate. Use an existing verified v1 language pack where available. If missing, install it once. From the folder containing Reader.exe, run the following in Windows PowerShell.

```powershell
powershell -NoProfile -File .\tools\translation\Install.ps1
```

The script downloads about 215 MB and verifies its inputs. It installs a local CPU worker under the current user. No PDF needs to be open during setup. Subsequent translation runs locally. If PowerShell blocks the script, follow your organisation's policy. The development checkout already has a private test pack under .deps for source runs. No user-wide model installation was performed by the development tests.

## Walkthrough

If you have the sample ZIP, extract it to a folder outside the installation. Start with **Samples/Library report.pdf**. The other files include a 100,000-page search test, three plan sheets, a repeated-image test, a two-page design brief, two postcard images, a two-frame TIFF and nine mixed pages for OCR. For the nine-page document use OCR range on all pages with English selected. Expect four pages recognised, three skipped for existing text and two blanks.

From source, run `.venv/Scripts/python tools/examples.py` to generate the three-page Library report and a replacement chart under build/examples. Keep an unedited copy.

1. Open the report in Reader. Jump to page 2 with the page field, zoom in, scroll and select **invoice number**. Click **Highlight**, then **Edit**. Check page, selection, scroll and unsaved status. Rotate, undo and redo. Save a copy, close and reopen it. Confirm page 2 is rotated and marked. Check that the input remains upright.
2. Reopen the original in Editor. Select **library** on page 1, choose **Replace text**, type **school**, choose **Preview** and check the proposed size and colour. Choose **Apply**. The new word should be selected. The tool refuses linked or overlapping text and very long substitutions. Select **Edit image** and choose the chart, then Replacement.png. Keep **Only this placement** selected. Undo and redo, save a new copy, and inspect it with a second viewer.
3. In Editor choose **OCR range** and keep pages 1–3 and English selected. The first two pages should be skipped for existing text, and the last page should become searchable. Use **View page**, find **Invoice number 7821** and try **Review OCR**. Select a word and compare the crop and its score to the search text. You can correct a misread word before saving. This changes only the hidden text. Try Undo and Redo. Review is available in the current editing session and its recovered history. For a single scan you can also use **OCR page**. Rotate sideways scans upright first.
4. Select the opening sentence and choose **Translate**. Check the page number and compare the two columns as you scroll. Use the arrow keys to select a cell and Ctrl+C to copy it. The copy buttons include all sections. Check warnings if a page needs independent columns. Try exporting all three pages to bilingual HTML after OCR. The HTML includes extracted text, which can include words hidden in the PDF. Review before sharing. Mixed-language input, layout fidelity and accuracy require review.
5. Under **Pages**, try **Split into files**. Enter 2, choose a parent folder and a fresh folder name. Expect Pages-001-002.pdf and Pages-003.pdf. Check the last file for the searchable invoice. The unsaved edits in the original window stay available. Existing folders, bookmarks, links and some other structures are refused. Try appending another plain PDF. Choose **Pages → Extract pages** to preview the range. Try **Current page**, **All pages** or enter both endpoints. Check the selected count, then choose a new file. Hidden content and metadata can remain. Choose **Export** for text, JSON, an extracted PDF or a single-page PNG or JPEG. Press Ctrl+P to preview ranges and scaling. Close the preview without sending anything to a printer. Physical output is unverified.
6. Open **100000 pages.pdf** or a high page-count fixture from build/fixtures, go to its final page, return to page 1 and search for ID100000. Try cancelling a search for an absent phrase on a fresh open. Repeat queries on this sample can finish very quickly. A normal close offers to discard unsaved edits. An interrupted editing process should offer recovery on reopening the same unchanged source. Use the automated crash regression on synthetic data.
7. Press **Ctrl+K** or use **Tabs and windows → Find command**. Type **night**, press Enter and repeat to return to the original colours. Try **merge** in Reader and check the reason it is unavailable. Press Escape. In Editor try **Word** and cancel the export.
8. Open the original three-page Library report in Editor. Go to page 2 and select **Pages → Reverse pages → From here**. Check that two pages are selected. Reverse them and verify that the invoice moved to page 2. Undo and check page 2, then redo and save a new copy.
9. Open **Harbour ledger.pdf** in Editor. Use **Export → CSV**. Verify the first table, switch to the second and confirm that C2 blocks Save CSV. Return to the first and save to a fresh name. Import the CSV as UTF-8, comma-separated, with double quotes, all columns as text, no trimming and formulas off. Check 05:00 and 06:30. [See CSV limitations](TABLES.md#csv-export).
10. Try the moon button, Ctrl+F, Ctrl+0, Page Up and Page Down. Check narrow windows, long names and high DPI. Report reproduction steps, OS, display scale, build identifier from BUILD.txt, approximate size and page count. Avoid supplying confidential PDFs.

In builds that include [Read aloud](READ_ALOUD.md), press Ctrl+Shift+L in the library report. Check the scope, voice and speed. Use a private listening environment for any explicit playback. Physical speaker output remains unverified.

For builds after 55b0756, Editor can refuse to replace an image if a shared resource, a mask, an accessibility label or OCR could become inconsistent. Phone photos are oriented before insertion. Check the new picture at high zoom. Unknown image damage and embedded metadata are still possible.

## Add page numbers

In builds after 4d1cfb4, open a fresh **Library report.pdf** in Editor. Select **Pages → Page numbers**. Choose all three pages, start at 99 with four minimum digits, enter `REV-` and `/A` for the prefix and suffix, and keep Bottom center. Check the first and last label previews. Apply, undo, redo and save a new copy. Reopen it and look for **REV-0099/A**, **REV-0100/A** and **REV-0101/A** on successive sheets. Check that the original remains unnumbered. See [limits](PAGE_NUMBERS.md).

## Save a smaller PDF

Open **North Pier.pdf** in Editor. Choose **Pages → Compress PDF…** and a new name on a private local drive. The status bar reports both sizes and the space saved. This synthetic PDF has an unusually compressible illustration. Expect about 4.51 MiB to 72.5 KiB. Reopen the new file. Check the four sheets, rotated third page, bookmarks, Next sheet links and the details of the two images. Run compression again on the smaller copy. If the result would be the same size or larger, no new file should appear. See [compression limits](COMPRESSION.md).

## Check a sideways scan

In Editor, open a fresh copy of **Mixed maintenance scans.pdf**. Stay on page one and rotate it clockwise once. Choose **Pages → Check scan orientation…** and English. The left-hand preview shows the sideways page. The right-hand preview should show an upright maintenance report. **Keep original** leaves the page sideways. Repeat the check and choose **Rotate page**. Try Undo and Redo. Use **OCR page** to add searchable text, then search for **Maintenance report 7101**. The orientation check alone leaves the page as an image. It can decline a page with insufficient or conflicting evidence. This menu item is absent in 45d8fe1 and earlier builds.

## Straighten a tilted report

In builds with **Tilted field report.pdf**, open page 1 in Editor and choose **Pages → Straighten scan…**. Check the words against the guides at 2×. Expect about 2.50° clockwise and an image scale around 94.5%. Choose **Keep original** and check the page is still tilted. Repeat and select **Apply angle**. Try Undo and Redo. Save a copy and reopen it. The words should be level, the four blue corner marks intact and page 2 still sideways. Page 1 remains an image until you use **OCR page** in English. After OCR try searching for **North pier**. For other files check the [scan limits](DESKEW.md#which-pages-work).

## Compare a text and image edit

Open **Service review.pdf** in Editor. On page 1 search for October and use **Select match** on the first occurrence. Replace it with **August** and set character spacing to **0.5** point. Preview and apply. Open Replace text again to check the new selection, then cancel that dialog.

Choose **Edit image**. Choose the first placement under SERVICE and keep **Only this placement** selected. Use **New service scan.png**. Undo twice, then redo once. The heading should be August and both images still have their bright centre. Save a new copy, then redo the image edit and save a different copy.

Open **Service review - expected.pdf** alongside the final result. The first image should be teal. The INTAKE and ARCHIVE images on pages 1 and 2 should still have the bright centre. Check that the October sentence, second page, links and bookmarks survived. The expected file was generated independently from the editing engine.

## Draw on a scan

Requires a build after efe8fcc. Open **Mixed maintenance scans.pdf** in Reader. Choose **Draw** and trace two short lines. Change the pen to green and 4 pt. Undo and redo the last line. Type a comment, choose **Add drawing**, then click **Edit**. Open **Comments** and change the text. Save a new copy and reopen it. Check both strokes and the comment. Try the [keyboard controls](MARKS.md#freehand-drawings) too.

## Place a sticky note

In Reader open **Library report.pdf**. Click **Add note** or press Ctrl+Alt+M. Click beside a line on the page preview and use the arrow keys for a small adjustment. Tab to the comment, type a note and press Tab then Enter. Choose **Edit**, rotate the page and check the icon stays upright. Open **Comments**, change the note, then try removing it and undoing the removal. Save a copy and reopen it. The note should still be there and read-only. Try another note on a scanned page without running OCR. See [note placement](MARKS.md#sticky-notes).

## Compare two PDFs

In Reader open **Service review.pdf**. Choose **Tabs and windows → Compare PDFs** and select **Service review - expected.pdf**. Expect one differing page. The heading and one image have outlines. Use **1:1** and **N** to inspect them in turn. Clear **Only findings** to see the matching second page. Choose **Save list** and a new CSV filename. Check both rows. The report includes all pages regardless of the filter. It excludes filenames and document text.

For a second test, rotate page 2 in Editor and compare it with the original on disk. Look for **Size or rotation**. Check any changes before saving. The tool pairs pages by number at up to 1,536 pixels per edge. A matching view can miss hidden text and fine print. See [comparison controls](COMPARE.md).

## Remember where you stopped

Use **Tabs and windows → Save workspace** after visiting two local test PDFs. Remember which tab is active and where you are on each page. Check the count before you confirm. Use **Restore workspace**. Look in the new Reader window, switch tabs and check the zoom and scroll positions. Check that the original windows and any edits are still open.

Only unchanged, loaded and unrestricted originals are included. Saving is optional and replaces the one shared workspace for this Windows account. Local filenames and reading positions persist after uninstall. Choose **Forget workspace** before uninstalling to remove them. Try restoring once more and check the notice that no workspace is saved.

## Work with two documents

Choose **Open**, select both **Library report.pdf** and **Cedar Junction.pdf** and open them together. Go to page two of the first PDF, then use **Ctrl+Tab**. The second tab should start at page one. Change zoom and switch back. The first document should still be on page two.

Use **Edit** to rotate a page. Look for an asterisk on that tab. Use the overlapping sheets beside the print icon to open **Tabs and windows** and choose **Open original in another window**. Go to the same page there and check its original orientation. Close that second window. Try closing the edited tab with **Ctrl+W**, then cancel. Verify the rotation is still present. Use **Save copy** to keep it under a new name. See TABS.md under notices.

## Search a large document

Open **Samples/100000 pages.pdf** in Reader. Press **Ctrl+F**, type `ID09999` and choose **Find pages** or press **Ctrl+Enter**. Expect ten pages. Type `99995` in **From page**. The first visible result should be **Page 99,995**, number 6 of 10. Check its preview and choose **Go to page**. The matching text should be highlighted. Press Enter in the search field to move to the next matching page.

Try **Find pages** for `report`. Press Escape during the search to cancel. Run it again and check that all 100,000 pages are listed. Each page appears only once. The list counts matching pages, even if a word appears several times on a page. Try the same controls in Editor. See FIND_PAGES.md under notices.

## Create blank sheets or combine images

Choose **Create PDF…** in Reader or Editor, or press **Ctrl+N**. Under **Blank pages**, choose A4, Landscape and 3 pages. Choose a new filename, open the result and check all three sheets.

For the image test, select **From images** and **Add images…**. Put **01 Mistral Bay.jpg** before **02 Ember Peak.png** using **Move up** or **Move down**. Check the order before creating the file. Expect an upright 6 × 4 inch landscape lighthouse followed by a 5 × 7.5 inch portrait mountain postcard. Inspect the rounded edges and shadow. Repeat with the order reversed. The source pictures should stay unchanged. You can run OCR on an imported scan separately.

Use single-frame RGB or greyscale PNG and JPEG files. Images without physical resolution default to 96 dpi. **JPEGs retain their original metadata, which can include location, camera and thumbnail information.** Check it before sharing. The original document and pending work stay open unless you explicitly open the new file and confirm any discard prompt. See CREATE_CHOICE.md in the application notices.

## Try WebP transparency and export

Requires a build after efe8fcc. Create a two-page PDF with **02 Ember Peak.png** followed by **03 Ember Peak.webp**. Expect the same postcard, rounded edges and shadow. The second page is larger because this WebP has no resolution tag and defaults to 96 dpi. Rotate it and choose **Export → WebP**. Open the saved picture in another viewer. It should show only the rotated page with a white background. See [WebP limits](WEBP.md).

## Replace one occurrence and check its appearance

Open **Riverwalk brief.pdf** in Editor. Press Ctrl+F, search for **October** and press Enter. Choose **Select match** once. The teal month under **Target opening** should be selected. Repeating the button cycles through complete-word matches on the current page. Substring matches need a manual selection.

Choose **Replace text**. Expect Times-BoldItalic at 25 pt and ink #006060. Type **August** and choose **Preview**. Check the upright close-up, fitted size and alignment with 2026. Choose **Apply**. Undo and redo, then save a copy. Open the copy in a second viewer. Check the map, two bookmarks, the year, one remaining October on page 1 and two more on the rotated schedule. Reopen the original and check all four occurrences.

For a second test, enter **August** and set **Character spacing (pt)** to **0.5**. Check the preview and apply. Open Replace text again with the new month selected. Expect 0.5 pt. Cancel and undo. You can also keep the text and change only its spacing. **Reset** restores the starting value. The allowed spacing in either direction is 6% of the original and fitted size. A longer word may require less spacing or a shorter replacement.

On rotated sheets another viewer can copy the words in a different order. Some embedded fonts have inconsistent widths across viewers. An edit that risks moving later text is declined, including recovery of an affected older edit. Keep the original and its recovery data.

Other files can require an explicit font choice or a shorter replacement. Review each preview and cancel if the appearance is wrong. Unavailable glyphs and complex layouts can prevent an edit. Text editing cannot remove confidential data securely. See TEXT_CHOICE.md in the application notices folder.

## Convert a scan in both directions

In **Create PDF** choose **From images** and add **Library scans.tif**. Create a new PDF and open it. The first sheet should show an upright colour visitor report. The second should show a black and white invoice numbered 7821. Both are Letter size. The pages are images. Run English OCR on page two to search for the invoice number.

In Editor choose **Export** → **TIFF**, enter 1 and 2, and pick a fresh file. Reimport it under **From images**. Compare order, orientation and text legibility. The export rasterises both sheets at 144 dpi. Searchable text does not survive this conversion. See TIFF_CHOICE.md under notices for supported formats and limits.

## Crop a shared picture

Start with **Service review.pdf**. In Editor choose **Edit image**, then select the first picture below SERVICE. Keep **Only this placement** selected and click **Crop image…**. Set **Left** to 25 and **Top** to 20. The preview should keep 75% of the width and 80% of the height. Click **Crop image**. The other two pictures should remain unchanged. Try undo and redo, then save a new PDF and reopen both pages. The visible part of SERVICE should keep its original size and position. The clipped data remains inside the PDF. Underlying content can become visible. Cropping cannot redact a document.

## Change one copy of a repeated image

Run `python -m benchmarks.placements` from the project environment or use the supplied Thermal inspection.pdf and After service.png. Open the PDF in Editor and choose **Edit image**. Click box **2** on the right, leave **Only this placement** selected, choose **Choose replacement…** and open the PNG. The right image B should turn cool blue-green. A beside it and C on page 2 should stay warm. Undo, redo, save a new copy and check both pages independently.

For a second test, start from the original. Choose **Every use of this image in the PDF** and pick the PNG. Cancel the confirmation first and check that nothing changed. Repeat and confirm to change all three uses. Never use image replacement for confidential redaction. See IMAGE_CHOICE.md under notices.

## Scroll through several pages

Single-page mode is the default. With a PDF open, press **Ctrl+2** or the vertical double arrow beside **Fit page**. Scroll across a page boundary. Click a word on the next sheet and check the page number before highlighting it. Switch to Editor, rotate, then undo. Try **Ctrl+End**, **Ctrl+Home**, bookmarks and search. Press **Ctrl+2** again to return to single-page mode. Selection is limited to one sheet at a time.

Select a few words near the bottom of a page, then press **Ctrl+4**. Check that the words remain selected and visible. Press **Ctrl+1** for 100%, **Ctrl+Shift+2** to fit this page’s width and **Ctrl+0** to fit the page. Try the same actions from the percentage menu. These are one-time fits. The current scale carries over when you turn the page.

## Inspect a wide plan

Generate a three-sheet plan with `python -m benchmarks.plans` from source, or use the supplied Cedar Junction.pdf sample. Open it in Reader and press **Ctrl+B**. Search the titles and jump to the second sheet. **Ctrl+0** fits the whole page. Use **Ctrl+F** to locate **CJ-02-F08**. Zoom in with Ctrl and the mouse wheel, then drag with the middle mouse button to inspect fine lines near the edges. Check that the first preview sharpens as you move and that the hit stays on its label. Try the same in Editor. See OUTLINE.md under notices for the bookmark controls.

In newer sample packs with the underlined sheet names at the top, press **Ctrl+Shift+K** on sheet 2 and choose **Service corridors**. Press **Alt+Left** to return to the detail you were inspecting. Press **Alt+Right** to revisit sheet 3. Fit the page and **Ctrl+click** the underlined **Site layout** to reach sheet 1. Check that all three jumps leave the original untouched. Older packs through b1df7ab and the plain benchmark fixture omit these links.

Review the known issues and security notes before wider testing. Do not rely on this build for permanent redaction, signature verification, regulated production or untrusted documents.
## Export editable text to Word

After build 46f6017 choose **Editor → Export → DOCX**. Select a range containing visible text and choose a new destination. In Service review.pdf check headings, paragraph order and picture previews. The output reflows. Compare it with the original, especially for numbers, columns and any covered text. Files with hidden OCR or overlapping text may be refused. See [Word export](WORD.md).
## Replace a paragraph beside a drawing

Open **Pier inspection.pdf** in Editor. Select the three instruction lines by dragging or use **Find** and enter `Check the pier. Record the tide levels. File it.` with the punctuation. Choose **Next** then **Select match**. The three highlighted lines should form one selection.

1. Choose **Replace text**. Enter `Inspect the west pier before next high tide, then log all readings.` as one paragraph.
2. Add ` Record another set of readings.` and press **Preview**. Check for the overflow warning. Remove the extra sentence and preview again.
3. Confirm that all three lines fit at 14 pt in Helvetica. **Apply**, **Undo**, **Redo**, then **Save copy** under a new name.
4. Compare with **Pier inspection - expected.pdf** in the same kit. Check the drawing, title and footer, search for `readings.` and confirm that the original still contains `levels.`. See [supported layouts](REFLOW.md).
## Review text marks

Available after 5ba5c7e. In Reader, open Service review.pdf. Find October and choose Select match. Open the arrow beside Highlight, choose Underline, add a short comment and apply. Select a second word and press Ctrl+H.

Press Ctrl+Shift+C. Use the arrow keys to select each mark and check its location in the page preview. Change the underline comment and apply. Open Comments again, remove the highlight and undo. Click Edit, rotate the page and save a new copy. Reopen in Reader and verify both marks on the right words. The saved comments should be read-only. The original should remain unchanged. See MARKS.md in notices for supported annotations.
## Keep a name and review a drawing

Available in source from b9141d8. Use the optional English–Spanish pack.

1. In **Thermal inspection.pdf**, choose **Translate**, **English to Spanish**, then **Glossary for this document…**. Enter HELIO, check **Keep original** and select **Add**. Use **New term** to add FIELD SERVICES with SERVICIOS DE CAMPO. Save JSON in a new private file and choose **Apply**.
2. Choose the same direction again. Check for two active entries. Choose **Bilingual HTML with page images** and export both pages to a new file. Open the local report in a browser. On each sheet, compare the two scan images, chart labels, units, names and temperature values with the PDF. Confirm both glossary results. Resize the browser. At narrow widths the image moves above the text.
3. In a new tab with **Pier inspection.pdf**, check that there is no active glossary. Add File it. with Archívelo. including the periods and apply. Translate the current page, then compare the entire instruction. The original PDF and its modification state must stay the same.
4. Close and reopen the tab. Load your JSON from step 1 into the same translation direction. Review and apply it. Check that the other direction stays empty. Save JSON must refuse an occupied name. Cancel an illustrated export on a longer sample and check for an unchanged original and no partial report. Keep the exported glossary and HTML private.
## Locate form fields

If the kit includes Equipment loan.pdf, open it in Reader. Check that ordinary editing and saving remain disabled. Choose **Form fields**. Look for **HW-0018**, which should have no match because values are omitted. Search for **returned** and press Enter. Check the marked location on page 2. Press Escape to clear it. Repeat in Editor. A field marked Signature does not prove a signature exists or is valid.
## Save checkbox changes

If the kit includes Return checklist.pdf, open it in Reader. Choose **Form fields**, then **Review checkboxes**. Press Space on the first row to clear the case and change the last row to mark the equipment returned. Confirm two changes. Use **Save checked copy** with a fresh filename. The original must stay open and unchanged. Open the saved file and verify the case is clear on page 1 and the return is checked on page 2. Compare the remaining form artwork. On a second try, choose an existing filename and check that you can retry without losing the choices. These choices are temporary until saved. No submission, validation or crash recovery of a form draft.
## Review a radio group

In development source, try switching modes with a draft on Equipment loan.pdf. Change a checkbox, choose **Edit in Editor** and scroll to page 2. The original should look unchanged. Cancel a tab close and choose **Resume form**. Verify the choice, switch back with **Read in Reader**, resume and save a new copy. Check that the unsaved star disappears and only the new file contains the change.

In Equipment loan.pdf choose **Form fields** then **Review form choices**. Clear the first checkbox and select **Return desk**. Use **Choice in new copy** to change West landing to Main workshop. Check the two changes. Choose **Save form copy**. In the saved file verify that page 1 shows the cleared checkbox, and that Main workshop alone is marked on page 2. The original must still show the checked case and West landing. Use the names printed on the PDF to check the options. Only simple preselected groups are supported.
## Include dropdowns

With a build offering this option, open Equipment loan.pdf. In Form fields, enable **Include dropdowns** and choose **Review form choices**. Clear the case, change the return desk to Main workshop and set Equipment type to Range pole. Confirm three changes and choose Save form copy with a fresh filename. Verify both pages independently. Confirm the original still shows the old values. Ordinary page text is unchanged. See [limits](FORMS.md#dropdown-review).

## Fill in a name

In builds offering **Include text fields**, open **Equipment loan.pdf** and choose **Form fields**. Enable both text and dropdowns. Choose **Review form fields**. Select Borrower name, press Space and type **Morgan Lee**. Leave the required field blank temporarily and check that Save is disabled. Restore the new name. Clear the carrying case, choose Main workshop and set Equipment type to Range pole. Check for four changes. Cancel the file picker and confirm the draft remains available. Use **Save form copy** with a fresh filename.

Reopen both pages and compare them with the original. The new name should appear on page 1 and HW-0018 should stay read-only. The old name remains in the reset value. Drafts are temporary until you save the copy. Only simple fields with verified artwork are eligible. See [text field limits](FORMS.md#single-line-text).

## Export a table to Excel

For builds that include **Harbour ledger.pdf**, open the original in Editor. Choose **Export → XLSX**. This reads one ruled table on the current page. Compare the first preview with Morning crews. Choose the second table and compare the entries under Dispatch log. Use the arrow keys to check individual cells. Choose **Save XLSX** with a fresh filename.

Open the workbook in a spreadsheet application. Check for five rows and four columns including the title row. The crew list and footer should be absent. A2 should be 00123. C2 should display =1+2 as text, D2 should keep +037.00 and D4 should be empty. Check the accent in Café, west. The app preserves text without inferring dates, numbers, formulas or links. Check long values in the formula bar. Keep outputs private and compare all entries with the original before relying on them. See [table requirements](TABLES.md).

## Earlier builds

Through 5690693, hidden OCR digits at the same position as a visible amount could be joined to it when copied, translated or exported. A visible 741 became 951741 in Spanish. Newer checks decline some overlapping, adjacent, transparent and clipped text. Always verify figures against the original.

Use earlier builds only with disposable samples. Builds through 78c3c3a should be used for reading only on PDFs of 10 GB or more.

**Verify quantities against the original.** Builds through 4d1cfb4 can translate .25 kg as 25 kg without a warning. On later builds, try translating a selection containing .25 kg. Check that the decimal is preserved or that the original text appears with a review warning. Repeat in a bilingual export. See [quantity checks and limits](LANGUAGES.md#leading-decimals).

**Check the order of words and numbers on rotated scans.** Through ac5dca0, correctly recognised words can be reordered during selection, translation or text export. On a four-line sample the page rendered correctly but the invoice date, station identifiers and quantities were mixed together. Verify each line against the original. See [scope and remaining mixed-page limitations](LANGUAGES.md#reading-order-on-scanned-pages).

**Keep DOCX exports from ac5dca0 and earlier private.** A matching background can hide part of a printed number, or a rule can cross otherwise invisible text. The Word export can make that text readable. Use trusted synthetic fixtures. Never use conversion to remove private content. See [the visibility checks](WORD.md#text-on-a-matching-background).

**Text replacement through e27bad4.** Use the disposable test set. Editing text can remove metadata attached to the edited content stream. Italic letters can be cut off by the crop or a neighbouring object. Originals are retained. See [source fixes and scope](REFLOW.md#implementation-and-review).

**Earlier engineering builds** including ec8dc63 and fb3a472 can reveal hidden layers in an appended PDF and omit sentences during translation. Use those builds only on disposable samples. A file with an ambiguous crop can reveal more information even after an unedited Save Copy. A move can change the visible area and a duplicate can lose an annotation. Compare all translated text with the original.

**Image replacement warning for 55b0756 and earlier.** A changed picture can still have the old searchable description. A shared picture inside a nested drawing, pattern or mask can change behind stale OCR text on another page. Limit image replacement to the supplied test samples and compare every affected page. Keep the original. See [image checks](IMAGE_CHOICE.md).

**Privacy warning for 75342d6 and earlier.** Extract and Split can copy an excluded page through an indirect reference. Even a PDF with the right visible pages can retain other content. Keep these outputs private. Never use page selection to remove sensitive information. See [extraction limits](SPLIT.md).

## Optional batch checks

If the application folder contains Batch.exe, see [Process a list of PDFs](BATCH.md) to try text, OCR and translation with trusted copies in separate empty output directories.

In builds with [Batch processing](BATCH.md#reusable-workflows), make a rule for scans and a fallback for digital PDFs. Save the plan and reload it. Check that a retry on the same list verifies the previous results and that an intentionally changed copy remains untouched.

## Keep a version across sessions

1. Open **Library report.pdf** in Editor. Rotate the first page. Choose **Pages > Saved versions**, enter *First rotation* and choose **Keep version**. Unsaved changes should still be indicated.
2. Rotate again. In **Saved versions**, select *First rotation* and choose **Compare**. Page 1 should show a rotation difference. Close comparison and check the second rotation is still present. Open **Pages > Edit history**, select the first rotation and choose **Restore step**. Redo should bring back the second rotation.
3. Save a copy with a new filename, then close the tab and reopen the original. Choose **Pages > Saved versions** and restore *First rotation*. Check that only the first rotation is present. Undo should reveal the upright page. Redo should rotate it again.
4. In **Saved versions**, select the test version and choose **Remove version**. Cancel once and check it remains. Remove only that test version when finished. Current edits and both PDF files should remain intact.

See [where versions are stored and what they require](RECOVERY.md#saved-versions). For a file that works away from this PC, use **Save copy**.

### Customise the toolbars in development source

Open two copies of a generated PDF in separate tabs. Rotate a page in Editor in the first tab. Press Ctrl+K and enter **customize**. Hide Undo and move Translate ahead of Find. Save the layout. Check the page is still rotated and marked unsaved. Tab from Translate to Find. Press Ctrl+Z and confirm that only the first tab rolls back. Open another window and verify the layout. Check a hidden command through Ctrl+K. Restart and check that the layout persists. Restore defaults, cancel, verify the custom layout remains and finally restore defaults and save.

### Uneven splits in development source

In Editor open a supported seven-page PDF, rotate page 3 and leave it unsaved. Under **Pages → Split into files**, choose **Split after pages** and enter **2, 3**. Check the preview lists Pages-001-002.pdf, Pages-003.pdf and Pages-004-007.pdf. Choose **Page ranges** and enter **1-2, 3, 4-7** for the same result. Try omitting page 3 and confirm the dialog refuses to continue. Restore the valid ranges and publish to a new folder. Reopen all three files, check the rotation and page order, and confirm the original tab still offers Undo. Repeating with the same destination should leave all three files intact.

### Insert selected pages in development source

In Editor open a three-page PDF. Choose **Pages → Insert pages from PDF** and select a different two-page PDF without links or form fields. Set the source range to 2 through 2. Choose **After page** and enter 2. Check the preview shows page 3 of four. Insert, undo and redo. Save a copy and reopen it. The second page of the other file should now sit between original pages 2 and 3. Confirm both inputs remain unchanged.

### Organise pages in development source

Open a disposable three-page PDF with different content on every page. From the first page open **Pages → Organise pages**. Ctrl+click page 3 and drag the selection below page 3. The new order should read 2, 1, 3. Cancel and confirm that nothing changed. Repeat and apply, then Undo. Try Copy pages with pages 1 and 3 at the end. Verify 1, 2, 3, 1, 3 after saving and reopening the copy. Repeat using Shift+Down from the first page to select the first two and choose At end with the keyboard.

### Resize a page in development source

Open a portrait document in Editor. Rotate page 1 clockwise. Choose **Pages → Resize page** and select A4. Swap width and height. Check that the preview fits the rotated content inside a landscape sheet. Switch units to inches and back. Apply, undo, redo and save a separate copy. Reopen the result and check that the first page is 297 by 210 mm and the other pages have their original dimensions. Check Print preview without sending anything to a printer.

### Repair in development source

Open a disposable damaged-index sample in Reader. Choose **Repair PDF** and inspect the reported pages, blank candidates and missing content warning. Cancel and confirm no output. Review again and save under a new name. Reopen in Editor, compare with a trusted intact version and inspect properties, bookmarks and highlights. Confirm the original is unchanged and an ordinary PDF has no Repair button. See [scope](REPAIR.md).

### Attachment review in development source

Open a trusted portfolio sample with two distinct files sharing a name. Select each location under **Tabs and windows > Attachments** and save to different new .bin files. Compare their bytes with the expected originals. Try an occupied destination and check it remains unchanged. Save a PDF copy and check both entries after reopening. See [coverage and limits](ATTACHMENTS.md).

For a PDF 1.7 without existing attachments, use **Attach files to a copy** in Editor. Choose a small text file and a picture. Reopen the new copy, extract both entries and compare bytes. Verify that the original did not acquire attachments.

### Print more than one page per side

Open a mixed-size PDF with at least five pages. Choose the first five pages in Print preview. With two pages per side check the third side has only page 5. Change to landscape and check the two pages on the first side appear left to right. Choose four pages per side and confirm the second side has one occupied cell. Close without printing. See [layouts](PRINT_PREVIEW.md#two-or-four-pages-per-side).

### Booklet preview in development source

Select five pages and choose **Booklet (left binding)**. Check four printed sides, from blank/1 to 4/5. Confirm the first page sits on the right and that the last spread has both pages. Close without sending anything. See [booklet layout](PRINT_PREVIEW.md#left-bound-booklet).

### Poster preview in development source

Choose **Poster (2 by 2)** in Print preview. Inspect all four panels of a page with a continuous line through the centre. Check for repeated artwork on both sides of each seam, then close without printing. See [poster limits](PRINT_PREVIEW.md#poster-panels).

### SVG in development source

Choose **Create PDF > From SVG** and select a trusted static illustration. Check the page dimensions, gradient edges and selectable text. Export the current page as SVG and create a PDF from that SVG. Compare at high zoom. Text in the exported drawing becomes paths. Check that an existing destination is preserved. See [supported static SVG](SVG.md).

### PowerPoint in development source

Export a two-page range to PPTX. Include a simple heading and rectangle on one page and curved artwork on the other. Check the picture warning. Move the rectangle, edit the heading and save a copy. Choose **Create PDF > PPTX or ODP** to convert the copy. Check text selection, the new positions and the page picture. See [PowerPoint limits](POWERPOINT.md).

### OpenDocument spreadsheet in development source

Use **CSV or ODS** in Create PDF. Convert two sheets and check the bookmarks, repeated first row and a merged header. From a regular grid choose **Export > ODS**, review the cells and save a new file. Open it in Calc and check that 0012 and =1+2 remain literal. See [spreadsheet limits](ODS.md).

### OpenDocument text in development source

Export a two-page range with headings and images to ODT. Edit a heading in Writer and save as a new .odt file. In XpeditePdf choose **Create PDF > TXT or ODT** and select that copy. Check text, images, section order and bookmarks. See [ODT support](ODT.md).

### OpenDocument slides in development source

Choose **Export > ODP** for a range with a heading, a chart made of rectangles and a page with curved artwork. Check the picture notice. In Impress change the heading, move a rectangle and save a copy. Choose **Create PDF > PPTX or ODP** and open that copy. Check text selection, the moved object and the picture against the copy. See [ODP limits](ODP.md).

### EPUB in development source

Choose **Export > EPUB** for two pages with a heading, short paragraphs and a picture. Change the font size in a reading app. Check the contents links, placement of the picture and the order of the text. Choose **Create PDF > MD, EPUB, HTML**, reopen that book and check both chapter bookmarks in the PDF. See [EPUB limits](EPUB.md).

### Standalone HTML in development source

Export a range containing headings, pictures and a simple table to HTML. Check the page breaks in browser print preview without sending anything to a printer. Choose **Create PDF > MD, EPUB, HTML** and convert the saved HTML. Check section bookmarks, searchable table cells and the picture. See [HTML limits](HTML.md).

