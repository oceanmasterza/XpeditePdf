# Compare two PDFs

In Reader or Editor choose **Tabs and windows → Compare PDFs** or press **Ctrl+K** and type **diff**. Choose a trusted PDF on a fixed local drive. The left side is the working document including unsaved changes. The right side is the selected file on disk. Choose the current file to check your work against its original. The tool does not use pending edits from a different tab.

**Compare PDFs** pairs pages by number. If someone added a cover, every later row may differ. Press Escape to cancel either comparison. Both documents and the recovery record stay intact.

## Compare a saved version

In Editor open **Pages > Saved versions**. Select an earlier version and choose **Compare**. The left side shows the working PDF with your current edits. The right side shows the saved version, identified by name and a short ID. **Disk** in the table and CSV refers to that version. Compare is available even when the tab has unsaved edits or a redo branch.

For sheets added or removed between versions, select **Match shifted pages when comparing** first. Check the suggested page numbers. Use **Pair pages** to correct them. **Save list** writes the findings to CSV without including the version name. Close the comparison to keep editing. To compare two saved versions, restore one in a fresh tab and compare it with the other.

XpeditePdf replays the selected version in a separate PDF document in memory for each scan, preview and export. A long edit history or large replacement images can slow navigation. The original and any appended PDFs must still be available and unchanged. If the version is removed or replaced during review, close the review and start again. The same limits on visible differences and hidden content apply as for file comparison.

## When pages have moved

In bfdeb8b, choose **Tabs and windows → Compare PDFs with shifted pages** or search for **shifted pages** with Ctrl+K. This takes an extra pass and supports up to 10,000 pages per file. Check the **Working** and **Disk** columns before relying on a pair. For example, after a cover is added to the disk file, working page 1 can match disk page 2.

The suggested pairs follow the order of visually identical pages that occur once in each file. In 15523c0 the remaining sheets pair by position. Repeated sheets, printed numbers and moved sections can make suggestions ambiguous. A moved page can appear twice as unpaired, once on each side. The CSV identifies suggested alignment and gives each file its own page numbers.

Build 44d8353 also checks the middle three quarters of each rendered page when a gap has more sheets on one side. At least two unique page bodies must support the same shift. Conflicts fall back to page order. This can help after a cover is inserted and every footer changes. Full-page comparison still checks the header and footer for differences. Separate scans with different noise, skew or scale may have no matching bodies. Check sheet IDs manually.

If the first sheet was edited and a cover was inserted, the first suggestion can still pair the edited sheet with the cover. The later matching pages cannot tell which of the first two sheets is new. Identical forms with printed numbers reused after an insertion can even look exactly alike while belonging to different records.

In source after 453af5f, **Check pairing** can also appear on a visually identical sheet near an inserted or removed form. For example, a supplier may have reused receipt numbers after inserting another receipt. Compare the records independently. A similar form nearby can trigger this warning even when the suggestion is correct. Sparse pages can escape detection.

Closing the comparison cancels a pending list export, including while a preview hands control back to the worker. Check the destination if export has already finished.

### Correct a suggested pair

Choose **Pair pages…** in the shifted-page comparison. Enter the page numbers from the two PDF viewers, counting the first page as 1. For instance, if the file on disk starts with a new cover and its next page is an edited version of the first working sheet, choose working page 1 and disk page 2.

Choose **Pair pages** to compare both documents again. The revised list opens on that pair and shows all rows, including visual matches. This changes only the comparison. It preserves document order on either side of the chosen pages. Both pages are still checked for differences. **Save list** exports all rows. With one manual pair its page numbers appear in the CSV header.

Through build f29a04a, one choice applies at a time. Newer source supports up to 32 pairs. Click the pair button again and select **Add a pair** or choose an existing pair to edit. Each page can occur once. Keep both files in ascending page order. If the selected numbers would cross a previous pair, the dialog explains the conflict and disables submission. The review opens on the pair you just chose. Look for **Manual pair** next to the page numbers. When several pairs are set, the CSV header gives the count and each of those rows is marked **Manual pair** before its original finding.

Use **Remove pair** to forget the selected choice, or **Use automatic pairing** to clear all choices. Closing the comparison forgets the choices. Reopen the comparison if either document has changed. For repeated forms, use an independent record to identify the sheet.

## Reviewing the results

* **Only findings** hides visually matching positions. Clear it to see all pairs. Home, End and the arrows move through the page list. Enter on a row or **Go to working page** closes the review and navigates to the left page. An extra page on the right has no jump target.
* **Outline changes** draws boxes around different pixels on both sides. Use **1:1** for one preview pixel per physical display pixel. Use **N** to visit each outlined region, **+** and **−** to zoom, drag or use arrows inside the preview to pan, and **0** to fit. The two sides share the same zoom and position. The boxes do not alter either PDF.
* **Save list** checks the files again and writes all page numbers and findings as a new CSV, including any hidden by the filter. It leaves a missing page number blank. It never writes document text, filenames, previews or protected history to the CSV. It does not produce a marked PDF. Keep the CSV with your test materials.
* The report is a snapshot. The worker rechecks the selected file when loading a pair or saving a list. If the comparison expires, close it and compare the two files again. Changes to the disk file are not watched continuously.

## Interpreting a finding

| Finding | Meaning |
|---|---|
| Looks alike | The two sampled screen renders match exactly at the checked resolution. |
| Check pairing | The pages look alike but the match is uncertain, often because a template repeats. Compare the surrounding sheets. These rows stay visible under **Only findings**. |
| Appearance | At least one RGB channel differs. Boxes may group separate changes. |
| Size or rotation | The displayed page dimensions or rotation differ. The two previews use one physical scale. |
| Working only or Disk only | This position exists in just one file. A page that cannot safely be drawn still counts. |
| Unpaired working or Unpaired disk | The suggested alignment has no partner for this page. Look elsewhere in the other file before concluding it was removed. |
| Not checked | No conclusion, for example when a page uses nonprinting ink or its geometry is unsupported. |

The longest side of the pair is at most 1,536 pixels. Small details can disappear. Hidden OCR, content outside a crop, metadata, attachments, links, tags and signatures can differ despite a match. Colour differences, anti-aliasing and annotations can cause a visible finding. Do not use the result as proof of file equality, redaction, accessibility or print fidelity. Protected, repaired and detected form or signature documents are outside this tool's scope.

## How often the suggested pages correspond

The [alignment audit](../benchmarks/compare_alignment.py) generates five-sheet PDFs with known identities. For each of three layouts it tries all six insertion points and all five deletions. Four more cases swap adjacent sheets. The counts below describe these small synthetic cases only. A missed pair may result in two unpaired rows.

| Layout | Shared sheets | Correct by number | Correct with alignment | Wrong pairs suggested |
|---|---:|---:|---:|---:|
| Distinct sheets, C also edited when present | 50 | 25 | 48 | 2 |
| Repeated templates | 50 | 25 | 38 | 12 |
| Printed page numbers updated | 50 | 25 | 25 | 25 |
| Adjacent swaps | 20 | 12 | 16 | 0 |

Eleven wrong pairs rendered identically. All eleven fell outside the unique matches and receive **Check pairing**. Other wrong pairs had visible differences. A replacement that happens to look exactly like a removed sheet can still produce an apparently unique match. For revised plans, verify sheet identifiers separately. The tool does not align artwork within a page.

Build 453af5f checks small greyscale previews as an additional aid for slightly displaced scans. This only applies inside gaps of different lengths. It requires a clear nearest match in both directions, with at least two pairs supporting the same shift. The shift can change again after another insertion. Large or ambiguous gaps can still fall back to page order. The final check uses full-colour page renders, including the margins.

The [nine-case scan audit](../benchmarks/scan_pair_audit.py) matched 39 of 45 sheet identities automatically, including all 30 distinct sheets. The six errors were in repeated or serial-only forms. Supplying working page 2 and disk page 3 from the known source recipe resolved those simulated cases. This assumes external knowledge about the forms. See [performance evidence](PERFORMANCE.md).

A separate two-insertion fixture in `python -m benchmarks.scan_pair_audit` has eight shared sheets and two added copies of a repeated form. Automatic alignment matched 4 of 8 identities. Providing working page 2 and disk page 3 from the source recipe matched 6. Adding working page 5 and disk page 7 matched all 8. PDFium checked the raster bytes. All four ambiguous form rows retained **Check pairing**. These results depend on the manual choices. See build/two-insert-audit/out.log.

Run `python -m benchmarks.compare_alignment` with assertions enabled. See build/align-audit2/out.log. The audit checks every page index and compares each pair's visual status with the artwork recipe. The [dialog tests](../tests/test_compare_dialog.py) check the warning, preview and exported text on repeated templates.

## Implementation and review

29 December 2026, source after 31edfca. [DiffPDF's appearance review](https://github.com/witwall/diffpdf/blob/master/help.html) and [diff-pdf's visual differences](https://github.com/vslavik/diff-pdf#usage) informed the paired view, navigation and markings. We use existing Qt widgets and the suite's pinned MuPDF, Pillow and Python CSV implementations. No third-party comparator executable, source, artwork or new runtime dependency was included.

The worker compares the active session with a separately locked, read-only open. It does not prompt for passwords, create a session for the other PDF or keep it locked between requests. The worker checks the revision and original identity and validates the selected file against the held Windows handle, including change time. Supplying a different file with matching size and last-write time invalidates the preview. The screen pass checks page boxes, rotation, scale and ink. Normal screen annotations participate and night colours do not. Only the selected pair crosses the worker boundary, as one RGB image. The desktop uses a block index over up to 4 MiB of one-byte page codes. A larger report fails explicitly.

A selected pair with the same geometry uses [Pillow ImageChops](https://pillow.readthedocs.io/en/stable/reference/ImageChops.html) in 64-pixel bands to locate changes. Nearby areas can merge. More than 64 distinct regions use one enclosing rectangle. The CSV worker rescans the same revisions, checks a digest of the statuses, parses each staged record and checks the file identities and cancellation before linking a new output. See [scan latency and memory](PERFORMANCE.md#comparing-56-pairs-of-pages).

## Evidence

* [Generated report comparisons](../tests/test_compare.py) use PDFium independently on all ten pairs. A word, font, image, sub-point line and two reordered sheets produced six appearance findings. A rotation and crop produced two geometry findings. A cover with only document metadata changes and a scan with different invisible text both looked alike. A spawned worker reproduced the sequence and both swatches. Tests cover locks, same-path unsaved edits, undo, protected opening, late cancellation, session state and journal preservation.
* The supplied Service review.pdf and Service review - expected.pdf produced two regions on page 1 and no pixel differences on page 2. See build/compare-owner-check.json for the two source hashes and exact bounds. In build/cmpCSV12, Microsoft.VisualBasic.FileIO.TextFieldParser independently checked the 33 expected fields from the ten-page dialog export.
* Independent review found a stale clean summary after file replacement, Enter jumping from Close, an unrelated modal losing focus, a preview lost during a display refresh and an unsupported extra page invalidating the whole review. The offscreen tests in [the dialog suite](../tests/test_compare_dialog.py) cover the corrections, including changes during a picker. See also [preview checks](../tests/test_compare_view.py) and [CSV fault tests](../tests/test_compare_csv.py).
* A test collection run in build/cmpCSV11.log failed on a relative import. Corrected the import. build/cmpCSV12.log passed 86, followed by 86 each in cmpDone1.25, cmpDone1.5 and cmpDone2. The later cmpEnd1, cmpEnd1.25, cmpEnd1.5 and cmpEnd2 logs passed 92 each. The simulated displays use Qt offscreen with scale factors 1, 1.25, 1.5 and 2. Inspect light and dark PNGs in each matching build directory. The package fixture passed in build/compare-ui/run-r6o5p8ii. Actual packaged interaction remains unverified.
* The final file chooser, active-window, pixel validation and retry changes passed 96 tests at each of the same four scales, in build/cmpReal1.log, cmpReal1.25.log, cmpReal1.5.log and cmpReal2.log. Run .venv/Scripts/python -B -X faulthandler -W error -m pytest -q --tb=short on tests/test_compare_csv.py, test_compare_dialog.py, test_compare.py, test_compare_worker.py, test_compare_pixels.py and test_compare_view.py with QT_QPA_PLATFORM=offscreen and the corresponding QT_SCALE_FACTOR. PDF_TEST_COMPARE points to an existing empty directory for PNG captures and the CSV.
Further integration with tests/test_owner_guide.py, test_command_palette.py, test_workspace.py and test_review_dialog.py passed 159 tests at 150% in 43.55 s (build/cmpBroader.log). The script tests.frozen_compare will need a native run with --bundle dist/<revision>/XpeditePdf.
