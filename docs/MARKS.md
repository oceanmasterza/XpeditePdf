# Text marks and sticky notes

Text review is available since 0ab7a9d. Standalone notes and draft retry require a build after 31edfca. R08 remains partial. Use a disposable PDF with ordinary, selectable words for this first exercise.

## Try it in Reader or Editor

1. Select a few words. Use **Highlight** or Ctrl+H for a gold highlight. Use the arrow beside Highlight or Ctrl+Shift+M to choose blue underline, gold highlight or red strikethrough and optionally enter a comment. Enter starts a new line. Tab to **Apply**.
2. Open **Comments** at the bottom of the window or press Ctrl+Shift+C. Use the arrow keys to review marks on this page. Check the preview outline beside the list. Choose an editable mark and write a comment. **Revert** restores the current note. **Apply comment** keeps your edit. Clearing the field leaves the mark in place.
3. **Remove mark** asks for confirmation. Undo or redo the change. Try moving the page or using Edit in Reader.
4. Choose **Save copy** with an unused filename. Close and reopen that copy. Check the visible mark and plain text in Comments. The original file should be unchanged. A saved copy opens with existing marks read-only. Never use this feature to redact information.

## Find a comment anywhere in the PDF

In Reader or Editor press **Ctrl+Alt+C**, right-click **Comments** and choose **All comments**, or search for **All comments** with Ctrl+K. Available in bfdeb8b. Use Ctrl+Shift+C for just the current page.

1. Filter by words in a comment or select a type of mark. Search ignores case. Use **With comments only** to hide marks without text. Ctrl+F returns to the search box.
2. Press Enter in the search box to move to the table. Use the arrows to preview a result, then press Enter or choose **Open mark**. The dialog closes and **Page comments** opens with that mark selected. An existing mark from disk stays read-only. You can still edit a mark you added in this session.
3. A long match shows a 4,096-character preview around the start of the match. In Page comments use **Part** to read the rest of a long imported comment. The list searches the full text.

Escape cancels a scan or closes the list. This on-demand list includes unsaved marks. It follows page order and skips replies, hidden marks and marks on conditional layers. It requires permission to copy. Text markup needs at least one usable marked region inside the crop and mark rectangle. A custom appearance can paint different pixels. This list cannot establish that all annotations are present or visible.

The list supports 50,000 marks and two million total comment characters per request. For larger documents or unreadable comments, use page navigation below. A failed scan leaves no partial list.

### Filter by author

In build d0aee2d, press **Alt+A** in **All comments** and type part of a name. Combine it with a comment search, a mark type or **With comments only**. Matching ignores case. Press Enter to move into the list. A selected row shows the author separately from the comment. The label comes from the PDF annotation title. Anyone who can edit the PDF can change that label, so it does not prove identity.

The author field appears only when at least one visible mark has a usable name. Missing names do not match a name search. Clear the field to include unnamed marks. If the names are malformed, exceed 512 characters each or take the combined comment and name text above two million characters, the list retries with comments alone and displays a notice. The usual comment limits still apply.

**Save list** exports only the matching marks. Author labels stay out of the JSON. Names typed into a comment itself remain in the exported text.

### Save the matching comments

In 44d8353, choose **Save list…** in All comments and select a new JSON file. This exports every matching row in page order, including unsaved marks and the full text of long notes. Clear the search, type and comment filters first for the whole list. Check the count in the file picker. The export contains readable text, so keep the file private.

For example, search Bridge notes.pdf for **drainage**. The JSON contains a single item in `marks` with page 3, type `Text` and the drainage note. Pages start at 1 and types use the PDF annotation subtype. Identical notes stay separate. An empty comment exports as an empty string. The file omits authors, filenames, positions and drawing strokes. It cannot recreate annotations. This export is subject to the same visibility and copying restrictions as the list.

The app rechecks the current revision and selected rows before publishing the file. If the name is taken, choose another. Cancel stops a pending scan. If saving has already completed, the new file remains.

## Move between pages with comments

In bfdeb8b, press **Alt+Page Down** for the next page with a visible mark, or **Alt+Page Up** for the previous one. You can also right-click **Comments**, search for **next annotation** with Ctrl+K, or use the arrows in the Page comments heading. Apply or revert a draft before leaving its page.

The search starts beyond the current sheet and stops at the first page with a supported mark, including highlights and drawings without a written comment. It skips hidden marks, conditional layers and replies. It does not wrap. A match opens Page comments at the new page. If no match exists, the dialog closes and you stay on the current page. Cancel during the search to keep your place. To read marks on the current page use Ctrl+Shift+C.

## Freehand drawings

Requires a build after efe8fcc. Choose **Draw** on the bottom bar, press Ctrl+Alt+D or search for **ink** with Ctrl+K. Reader and Editor can mark a scan without OCR. Drag to draw, or move the crosshair with the arrow keys and use Space to start or finish a stroke. Shift with arrows moves ten points. Escape discards the active stroke. Wheel or use + and − to zoom, 0 to fit and right-drag to pan the snapshot. Releasing outside or losing focus can cancel a stroke. Check the stroke count before applying.

Choose blue, red, green or charcoal and a width of 1, 2 or 4 points. The selected pen applies to all strokes in this drawing. Undo or redo strokes in the preview. Add an optional comment, then choose **Add drawing**. Use **Comments** to change its text or remove the drawing in the same session. Use **Save copy** and reopen to inspect the drawing. Existing PDF drawings are read-only. A drawing does not certify the author, authenticate a signature or erase anything under it.

Each group is one opaque PDF Ink annotation, with at most 128 strokes and 16,384 points to bound each worker request and replay. Add another group for a different pen or more points. Drafts are local to the dialog until the worker accepts the change and checkpoints it. The preview magnifies the current image. Review final colours in the saved PDF. Crop first when drawing near an edge as a later crop must also preserve the padded appearance rectangle. Pressure sensitivity, stroke-level editing after acceptance and opacity adjustment are pending.

## Sticky notes

Choose **Add note** on the bottom bar of Reader or Editor, press Ctrl+Alt+M or search for **sticky** with Ctrl+K. No text selection or OCR is necessary. The preview starts at the centre of the visible area of the current sheet. Click to set the icon's top left, then use arrows to move one displayed point or Shift and arrows to move ten. Wheel or use + and − to magnify this preview up to 16×. Press 0 to fit it again. This enlarges the current page image, so it cannot reveal finer detail. The yellow square shows the approximate icon area.

Tab to **Comment**, enter plain text and press Tab then Enter on **Add note**. Empty notes are refused. The main view brings distant notes into view. Use **Comments** to read, revise or remove the note. A sticky note always needs text. A text highlight can be left without a comment. Edits to both kinds of comment wait for the protected recovery write. If it fails, keep the dialog open to retry or copy your draft. A rejected or cancelled edit leaves the previous revision intact. An unsubmitted draft exists only in this open dialog.

The icon stays upright when the sheet turns. Its anchor stops one icon width from each edge. The displayed edge is 16 times the page's unit scale in points. Very small sheets may have no safe position. Crops that take away this margin and rotations that change clipping of existing notes are refused. A saved note is an ordinary PDF Text annotation without a linked pop-up. Other viewers may display their own icon or pop-up.

In bfdeb8b, double-click a visible sticky note in Reader or Editor to open **Page comments** at that note. This works in single-page and continuous scrolling views. If notes overlap, the last matching note in review order opens. Use the arrow keys to check the others. Reopened comments stay read-only. The shortcut checks the first 128 annotations on a page to bound rendering work. For later annotations or keyboard access, use **Comments** or Ctrl+Shift+C.

## Scope and preservation

Text-selection marks reference complete words. Their geometry accounts for page rotation, crop offset, scaled page units and text parallel to a page edge. The word check refuses overlapping words with identical bounds, diagonal text or a selection that no longer matches the page. No author or copied passage is inserted. Apply cannot accept whitespace alone or control characters other than a line feed.

Both lists include highlights, underlines, strikethroughs, wavy underlines, drawings and text notes whose annotation rectangles intersect the page. Text markup requires positive overlap with a valid convex marked area from QuadPoints. Drawings require at least one InkList vertex on the sheet and inside the mark rectangle. This can omit crossing strokes with both endpoints off the sheet. It does not prove that an imported appearance actually paints those coordinates. It omits hidden marks, replies and conditional layers. It displays plain text only, without executing embedded actions. This is a reading aid and cannot establish that a file is free of comments. Imported marks, older highlights without a journal identity and marks shared across duplicate pages are read-only. Edit a shared mark before duplication or keep only one copy of that page. Threaded discussions, rich text and arbitrary colours remain open.

Each new mark has an opaque PDF annotation name. An entry in this session's edit history identifies its page through moves, duplication, deletion and undo. An appended file can use the very same name without gaining edit rights. Revising a comment changes the original creation during replay, retaining the earlier text in undo history. Removing a mark omits its creation. A separate record on the page lets the staged save check require its absence. Recovery uses the same replay with the existing protected journal.

The save check compares each live session mark with its staged copy. It checks identity, type, content, quadrilaterals, bounding box, colour, flags, appearance bounds and transform and a digest of the decompressed drawing stream. It compares active marks with the expected comments and checks removed IDs on the appropriate pages. The large-file path uses pypdf. This is separate from independent test verification with PDFium.

## Verification

29 December 2026 on the Windows 11 x64 development PC. Run from the project root with a private test profile. The tests create only synthetic inputs.

```powershell
.venv/Scripts/python -B -W error -m pytest -q tests/test_text_marks.py tests/test_mark_review.py tests/test_shared_markup.py tests/test_mark_save.py tests/test_highlight_user_unit.py
.venv/Scripts/python -B -W error -m pytest -q tests/test_marks_dialog.py tests/test_review_marks_dialog.py
```

The first implementation drew an underline across a narrow sideways word. Using the native direction to order quad vertices fixed it. PDFium confirms exact pixel extents for each intrinsic quarter turn. Another check found that PyMuPDF's annotation rectangle used an unscaled translation on rotated custom-unit pages. Use MuPDF's already rotated display bounds in review. The final check covers four rotations at 0.5, 1, 2 and 3 units.

The first staged tests altered the comment, coordinates, drawing, subtype or name in a valid synthetic PDF before publication. All 15 cases refused and a clean retry worked with the same document, including mapped, large-file and path staging. Review then identified that the final deletion on a page was unchecked. Two tests substitute a stale, still annotated PDF and check that the same name is accepted on another intentionally imported page. All 42 save and review cases passed in 2.24 seconds. See build/marks5.log, marks6.log and marks7.log. Independent reopening compares original bytes, pypdf structure, native PDFium pixels and appearance outside target text. The packaged Reader in 0ab7a9d passed tests.frozen_marks, including the saved comment on reopening. See [package evidence](TEST_RESULTS.md).
An offscreen run with 14 cases at each of 100% and 150% exercised the page review list, cached position preview, editable and read-only state, drafts and an integrated highlight, comment, deletion, undo, save and reopen. Reviewed [light](../build/marks-preview/review-light-150.png) and [dark](../build/marks-preview/review-dark-150.png) captures at 150%. The first screenshot run created one generated test checkpoint outside the isolated profile. Its exact identity, fixture binding and history were verified before removing it and confirming lock cleanup. Further runs used private profiles.
Independent review detected two untested failure modes. In a synthetic output, changing only the parent page reference or setting opacity zero outside the drawing still passed verification. There was no observed spontaneous corruption. Require a correct page backlink and check the known annotation and appearance properties including the Multiply blend in both dictionaries. All 51 save cases then passed including each alteration in three staging modes with unchanged drawing bytes. Separate checks in build/mark-qa-rec exercised old and new highlights, page operations, replay cancellation, recovery and 28 Unicode round trips with both independent parsers. The selected integration suite in build/marks9.log passed 215 checks in 20.32 s, including startup, OCR correction and continuous scrolling.
The combined native run in build/marks10.log passed 236 cases in 33.29 seconds on this Windows 11 development PC. Used .venv/Scripts/python -B -W error -m pytest -q with the modules above and test_mark_replay, ocr/test_correction_review, test_reader_prime, test_hook_order, test_startup, test_navigation_review, test_recovery and test_flow_review. See the [replay measurements](PERFORMANCE.md#text-marks-during-replay) and checks for text changes, rotation, cancellation and cache scope.
## Standalone note checks

29 December 2026, Windows 11 Pro on the development PC. New source after 71d67c9. Run with an isolated LOCALAPPDATA, QT_QPA_PLATFORM=offscreen, QT_SCALE_FACTOR=1, then 1.5.

```powershell
.venv/Scripts/python -B -X faulthandler -W error -m pytest -q tests/test_sticky_cases.py tests/test_sticky_dialog.py tests/test_marks_dialog.py tests/test_mark_review.py tests/test_note_copy.py tests/test_sticky_integration.py tests/test_sticky_save.py tests/test_page_crop.py
```

* Independent PDFium and MuPDF rendering checked 24 placements on cropped pages and 24 subsequent clockwise turns. Six page scales from 0.5 to 4 include 1.3. Native float rounding initially rejected legal placements. The replay checks now tolerate 0.0005 pt of error in the margin while input validation remains exact. The boundary tests include 48 accepted and 48 rejected points.
* Independent review reproduced a note lost from view after cropping a page and rotating it. Seven previously failing cases now check the crop and the visible part of imported notes after a turn, with and without explicit NoRotate. A second review found a 64-unit appearance which PDFium cropped to 18 × 50 units after rotation. A native 16-unit icon check alone could miss it. The new check also reads the stored rectangle and raw NoRotate flag.
* The three dialogs originally closed before the worker could protect the edit. Independent tests blocked the Recovery directory, cancelled a job, then confirmed an exact draft was present for retry in each editor. The integrated test locks an existing checkpoint during comment replacement and verifies its original bytes. An attempted directory rename failed because a live edit already held a lease. The current test uses the locked checkpoint instead. Dummy profiles and generated PDFs only. See build/note-lang and build/review-drafts-rec for additional checks. A stale text selection now keeps a nonempty comment available for copying.
* The combined offscreen tests in build/stickFixed1.log and build/stickFixed1.5.log passed 615 cases each in 86.14 and 92.74 seconds before the larger appearance and stale selection checks. Both include the known handled [Qt printer diagnostic](PRINT_PREVIEW.md). Additional guide and UI checks at 125% passed 183 cases in 33.88 s. At 200% all 184 passed including stale selection. See build/noteCheck1.25.log and build/noteCheck2.log. The standalone packaged script passed its fixture check in build/sticky-ui/run-xfebjhni. See [build results](TEST_RESULTS.md) for desktop test status.
After the larger icon, stale selection and long error changes, the focused command above passed 275 cases in 15.36 s at 100% and 16.48 s at 150%. See build/iconAreaFix1.log and build/iconAreaFix1.5.log. The preceding two oversized icon failures are recorded in build/iconAreaA.log.
## Freehand test evidence

29 December. The first 192 integrated cases uncovered four imported-comment failures in build/inkFirst.log. All rotations exposed a comment when only the unpainted border extended into the crop. Requiring a vertex in the visible part of the mark corrected all four. Small screenshots in build/ink-rec showed clipped controls at 594 × 315. The more compact controls and help line fit at 594 × 306, checked in both themes. Earlier focus tests sent Tab without first focusing the comment field. Fixed that test. The 485-case offscreen run passed in 43.61 s at 100% in build/inkRecheck1.log. A subset of 192 passed at 150% in 18.97 s and 200% in 20.10 s. See build/inkRecheck1.5.log and build/inkRecheck2.log.

The subset covers tests/test_drawing_dialog.py, test_drawing_session.py, test_ink_canvas.py, test_ink_verify.py, test_freehand.py, test_sticky_dialog.py, test_sticky_integration.py and test_password_worker.py. Includes journal retry, worker interruption, removed marks, comment changes, recovery, page rotation, cropped origins, duplicates, export and UserUnit 500 derived rounding. PDFium checks visible pixels and pypdf checks path coordinates and styles. The packaged test fixture ran headlessly with tests.frozen_sticky --drawing --fixtures-only (build/sticky-ui/run-k96vyx3e). Packaged Reader in 4d1cfb4 passed tests.frozen_sticky --drawing --bundle dist/4d1cfb4/PDFSuite, including stroke undo and redo. See build/sticky-ui/run-9ms23bp8. Two light and dark archive tests for drawing preview failed and need investigation. Physical stylus input is pending.

### Direct note checks, 29 December 2026

Source after 85362fd. The first broad run mixed an earlier UI with a changed worker response and failed twice on the obsolete annotated key. A consistent run passed 380 checks (build/note-direct5/out.log). Independent review identified a permission lookup on the suspended original PDF. A test on page 10,000 of a 25,000-page manual reproduced a missing render reply. Using the active cursor fixed it. The subsequent run passed 147 checks covering source cursors, marks, notes and ink notices (build/note-buffer3/out.log). Checked the second note, rotated and zoomed sheets, a partly visible neighbouring page, cancellation, hidden notes, overlapping bounds and reopening a copy. Inspected build/note-direct.png. Native packaging remains pending.

The isolated bounds probe in build/note-bounds.py timed 200 warm calls per generated page on the Windows development PC. Median / p95 milliseconds for zero notes 0.0016 / 0.0020, one note 0.0234 / 0.0248, 128 notes 1.9506 / 2.4944, 500 notes 1.9280 / 2.3835, 128 highlights 0.1468 / 0.1694. Both dense note fixtures returned 128 rectangles. See build/note-cost1/out.log. These timings exclude PDF rendering and transport.

### Comments across pages, source after 85362fd

On Windows 11 with offscreen Qt, build/comment-nav-mix2/out.log passed 497 checks including the Reader, Editor, real worker, page source, palette, tab switching and marks. The earlier combined run passed 491 and failed the assumption that command search owned exactly three menus. It now tests the fourth menu, command dispatch and disposal. A separate worker run passed 333 overlapping checks. A generated page with 2,048 notes exercises cancellation after 200, early termination at the first visible note, and linear review. The 25,000-page fixture checks both directions using the active buffered source. Inspected build/comments1/comments-True.png at 434 × 398. No native GUI or installer validation for this change.
