# R05 search extraction review

The page device is suitable for the tested unrotated pages. Keep the rotation check for every rotated page, including pages with no annotations.

I ran the checks on Windows 11 x64 build 22631 with CPython 3.13.6 and PyMuPDF / MuPDF 1.28.2. The fixtures use generated PDFs, temporary profiles and the fonts bundled with PyMuPDF.

## What the experiment missed

The small annotation probe in `benchmarks/search_paths.py` found all 12 native terms through the page device. The page-number buffer found only four. I extended the probe with fixed-orientation appearances and tightly cropped text. For each known positive page and label I checked whether the compact device key contained its query key. A missing key would incorrectly exclude that page.

| Fixture in `tests/test_search_device.py` | Native positive page and label pairs | Pairs excluded by the unguarded device |
| --- | ---: | ---: |
| Five FreeText values per page | 20 | 15 |
| Five text field values per page | 20 | 8 |
| Cropped body text on 420 pt sheets | 4 | 2 |
| Cropped body text on 13,000 pt sheets | 4 | 2 |
| Hidden scan text, covered text, vertical text and transparent text | 16 | 0 |
| Total | 64 | 27 |

Every omitted term was on a rotated page. The deliberately difficult sample cannot establish how often this happens in user files.

* The notes and widgets set the NoRotate flag. A 90° page with a cropped upper-left corner lost both kinds of appearance text. The visible link label remained searchable. URI metadata and widget names did not produce hits.
* A 10 pt Courier label Q400XYZ starts at x = 22.45 pt and the crop starts at x = 28 pt. At 180° and 270° the device returned 400XYZ. The public native search found Q400XYZ even on this unannotated sheet.
* Even if the key survives, reusing rotated device text can rotate the highlight twice. On the 90° scan the first hidden ScanRef hit started at (166.82, 200.71) instead of the native (200.71, 45.00) pt.

PyMuPDF temporarily clears page rotation during high-level text extraction. The integrated implementation uses that path on rotated pages. A process-local control run that bypassed this check and reused the raw device text failed 12 of the 21 new tests. No product files changed for the control.

## Reproduction and results

Run from the repository root with the pinned environment.

~~~powershell
.venv/Scripts/python -m pytest -q tests/test_search_device.py -W error
.venv/Scripts/python -m pytest -q tests/test_search_device.py tests/test_search_review.py tests/test_search_index.py tests/test_find_pages.py tests/test_search_mixed.py -W error
~~~

Each test compares public `Session.find` output to `Page.search_for` on a separate open document. Directional checks compare the page and every rectangle in order after applying the reference page rotation once. Document-wide checks compare each resumed interval to the ascending native page list and then jump to each listed page to verify the highlight geometry. The tests also check the source bytes and clean session state.

* The engine and search modules from `a5483f1` passed all 14 directional cases. These modules were loaded into a separate process from Git. That revision predates document-wide results.
* The integrated working tree based on `3704eb3` passed all 21 cases in 2.36 s. The combined search suite passed 51 tests in 5.80 s.
* The 257-page unrotated fixture spans two full blocks and one extra page. Sixteen queries, including repeats, yielded 4,112 page comparisons and 1,034 positive page visits with exact rectangle agreement. Coverage includes varying crop thresholds, four page widths, five UserUnit scales, blank pages and appearances with and without saved streams.

The remaining fixtures cover optional content visibility, ActualText, hidden and NoView notes, a clipping path, literal backslashes, non-Latin scripts and combining characters. Native text search can match invisible text, split a word into several rectangles and miss an Arabic query for shaped glyphs. These checks establish parity with the pinned native engine. OCR accuracy, broader language support, packaged execution and desktop interaction need separate evidence.
## Queries without an ASCII filter key

29 December 2026. Keep the same [PyMuPDF search flags](https://pymupdf.readthedocs.io/en/latest/classes/page/text.html#Page.search_for) for Unicode and punctuation. The previous direct search decoded all the scan pixels. A zero-budget PageIndex now reuses the existing text device when safe, keeping the persistent ASCII index untouched. No additional normalization. As in [Okular](https://github.com/KDE/okular/blob/master/core/document.cpp) and [SumatraPDF](https://github.com/sumatrapdfreader/sumatrapdf/blob/master/src/TextSearch.cpp), retain page-level cancellation. [PDF.js](https://github.com/mozilla/pdf.js/blob/master/web/pdf_find_controller.js) tracks normalized text positions. A complete normalization and offset map still needs a memory budget and language validation.

The initial independent study in build/search-pilot compared 48 fixture and query combinations and 491 native rectangles. Eight alternating fresh-session pairs gave first-hit medians of 3.85 to 1.88 ms for 東京 on eight generated raw scans and 5.35 to 4.69 ms for 80 text pages. A repeated 80-page run measured 5.65 to 5.12 ms. English control numbers varied in both directions. The integrated search group including [the new regressions](../tests/test_search_unkeyed.py) passed 76 cases in 6.21 seconds. See build/search-lead.log.

Run .venv/Scripts/python -B -W error -m benchmarks.dense_unicode build/fixtures/dense-gvhi1pwq/survey.pdf with the generated P05 file. Four alternating pairs of separate Windows processes measured a full unsuccessful search for 不存在 on all 1,280 sheets. Local disk cached by source verification. The direct Page.search_for traversal had a median of 8,199.38 ms and maximum of 8,257.25 ms. The integrated traversal took 85.00 ms and 85.83 ms respectively. Peak process working sets were 315.60 and 53.72 MiB. This excludes launching, opening, UI and highlighting. The input contains English labels only. No successful multilingual match or compressed-image timing on this file. See build/dense-unicode.log.
## Guarded content-only extraction

29 December 2026, source after 75342d6. A simple page with no annotations and missing or exactly zero integer rotation, outside image-heavy documents, can use [MuPDF's native page-number constructor](https://github.com/ArtifexSoftware/mupdf/blob/1.28.2/source/fitz/util.c#L282-L328). Read and resolve the PDF dictionary first. This device skips annotation appearance streams, so using it unconditionally would lose search results. Retain the existing flags and use a single structured text page for the index and first hit. Keep the current rotation, form, annotation, large-image and high-level fallback routes. This preserves the page-level progress and interruption used by [SumatraPDF](https://github.com/sumatrapdfreader/sumatrapdf/blob/master/src/TextSearch.cpp). [PDF.js](https://github.com/mozilla/pdf.js/blob/master/web/pdf_find_controller.js#L825-L872) also sequences page text extraction. No new third-party dependency, persistent index or document copy.

The source suite now checks the accelerated path on marked images, inherited rotation, explicit zero overriding a parent, widgets, forms, and cancellation. [Additional coverage](../tests/test_search_clipping.py) compares exact rectangles and matching page numbers against uncached searches for seven terms on 144 seeded pages. Includes non-integer crops, displaced media boxes, user units, vertical text, hidden optional content, Asian text, indirect empty annotation arrays and annotations with text. All 79 tests passed in 7.48 s. Run .venv/Scripts/python -B -m pytest -W error -q with tests/test_search*.py expanded and tests/test_find_pages.py. See build/search-guarded-final.log.

Run .venv/Scripts/python -B -W error -m benchmarks.search_content on the developer host. SHA-256 of the generated 100,000-page file was 4c62ff57c7867b47b561552b56306ffc87d384bfe0925976613c3feaba092cc7. Six alternating pairs, fresh sessions, warm filesystem, untimed render of page one, excluding app launch. Other desktop verification was active. Exact hits and SHA-256 of all three index arrays agreed in every run. The measured arrays occupied 2,768,433 bytes. Results in build/guarded-speed.json.

| Measure | Previous page device | Guarded extraction |
|---|---:|---:|
| First ID100000 query median / nearest-rank p95, ms | 2,479.01 / 2,582.22 | 2,149.97 / 2,177.93 |
| Next id098765 query median, ms | 0.827 | 0.812 |
| Absent query median, ms | 0.590 | 0.586 |
| Process working set after queries, MiB | 121.41–121.88 | 121.56–121.95 |

The earlier one-core pilot with four alternating pairs had a first-query median of 2,588.42 ms against 2,234.85 ms. On a mixed 34-page report the first-hit medians differed by 0.03 ms. See build/find-investigation/README.md. Expect gains principally on short text pages. No repeat-query improvement claimed. The fast path depends on private bindings in PyMuPDF 1.28.2. Require parity checks after upgrades.
## Initial file cursor

After 5690693, a fresh serial worker can use a bounded read-only stream for render, thumbnail, prefetch, tile and find until the first other operation. Restrict the production choice to compact local Windows PDFs between 25,000 and 120,000 pages, at most 24 MiB, 2,048 bytes per page on average and 250,000 cross-reference entries. Exclude read-only, repaired, form-bearing and non-copyable sessions, previous recovery entries, sparse files, recall and offline attributes. Use only a matching held source identity and local fixed NTFS. The probe accepts 10,000 pages for the benchmark. Smaller files and other commands use the usual path.

[ReOpenFile](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-reopenfile) gives the source a separate kernel cursor with read sharing only. The source mode uses 4 KiB of a single buffer and reuses in-window absolute seeks. [MuPDF 1.28.2](https://github.com/ArtifexSoftware/mupdf/blob/1.28.2/source/fitz/stream-read.c#L160-L178) normalises relative positions and maintains the end-of-buffer file position. Successful and failed input read handling is separate from the 64 KiB staged export verifier. [Read errors can be caught as EOF](https://github.com/ArtifexSoftware/mupdf/blob/1.28.2/include/mupdf/fitz/stream.h#L376-L465). Preserve the first Windows error and invalidate the complete read window. Check at search progress boundaries after native work and before any final data or pixel header, including cancellation. On an active fault stop the worker, emit one terminal failure, preserve recovery and never acknowledge discard.

Confirm catalog, count, xref length, permissions and restrictions before borrowing. Initial setup failure leaves the path-based session available. Activation releases the extra path document and preserves the original lock. A non-view operation first releases the display list and native document, finishes the source stream, then reopens the standard path with unchanged identity and the same structural checks. A failed transition never reaches editing, export or save. Closing the worker requires no reopen. No PDF handle, native address or cursor option comes from a document command. A failed switch to a new document prepares its response before discarding the former document.

Regression checks in tests/test_cursor.py, test_held_pdf.py and test_page_source.py include real Windows byte locks, injected faults, alias lifetime, failed reopen, old journal retention, cancellation, one notification during prefetch, independent PDFium reopen of a rotated 25,000-page file and the input hash. A combined run with the search matrix and field transport passed 165 checks in 12.07 seconds under build/cursorT3.log. See [results](PERFORMANCE.md#initial-windows-source-reader).
### Independent compressed manual and interrupted activation

The 29 December independent review used 25,000 pages, 25,262 compressed references, a bookmark tree and three cropped sheets rotated 180°, 90° and 270° with highlights and upright FreeText. On this 3,655,978-byte file the real worker suspended the path document, denied 10 write opens and preserved search geometry in both directions, all-page results, thumbnail, prefetch, render and tile bytes. Opening the outline restored the ordinary document and retained all four index digests. After rotate, undo and Save Copy, PDFium matched visible pixels including annotations on all three sheets. The original digest remained `7a980a45dedfddd291d3c45a2dc5163d17631e0674af0e1d2eb6455da1ece0de`. The writer lock released only after close. See local evidence `build/cursor-review-mkt/mixed-js8saabz/verified.json`.

A simulated allocation failure just after closing the ordinary document in 0b2d5f9 allowed a subsequent thumbnail before an outline error. The serial worker now treats any exception during activation as terminal. A failure to prepare the candidate *before* that transition still leaves the original document available. The regression in `tests/test_page_source.py` requires a single terminal response, no pixels, no discard acknowledgement and both handles released.
## Keeping the cursor for bookmarks and comment inspection

Source after 9407d1f. The frozen Reader and Editor still switch to an ordinary document for mutation. Inspecting bookmarks, reading comments and asking for the note size no longer cause that switch in the newer source. The first two can prompt MuPDF to build an expensive page lookup table on a newly reopened file. A navigation request can reuse the current table. The protected-file command list remains independent. Neither comment command is permitted on a password-opened file.

The worker creates a temporary read context from its active document, fixed revision, reason, authentication flag, empty journal history and unchanged-source check. The context supplies no save method. It checks active status at creation. The worker checks stream status on bookmark progress, failed commands and before sending the final response. Bookmarks requested before display use the ordinary document without forcing a second open. A first edit, including Add note, releases the temporary document and revalidates the original before mutation.

The initial four failing tests in build/bookmarkTrialA.log were followed by five passes in build/bookmarkTrialB.log. The integrated cursor, navigation, outline, comment and restricted PDF suite passed 170 tests in 25.03 s at 150% offscreen (build/bookmarkIntegrated.log). Includes injected Windows read failures for each new command, no partial result or discard acknowledgement, and a 25,000-page document that keeps its original lock through review and search then restores the ordinary document for editing. Independent source review noted that benchmark teardown was reopening the document after timing. The current measurement closes it as a normal stop would.
## Upright search on rotated text pages

29 December 2026. [PyMuPDF 1.28.2 text extraction](https://github.com/pymupdf/PyMuPDF/blob/1.28.2/src/__init__.py#L11497-L11510) temporarily resets a page's rotation. On a large manual this adds considerable overhead. Its [native text device](https://github.com/pymupdf/PyMuPDF/blob/1.28.2/src/extra.i#L3360-L3389) also accepts a clipping rectangle and matrix. [MuPDF composes the supplied transform after the page transform](https://github.com/ArtifexSoftware/mupdf/blob/1.28.2/source/pdf/pdf-run.c#L119-L128). This lets ordinary rotated pages reach the same unrotated device by supplying the inverse turn and the original upright bounds.

Use the new path only if there are no annotations and MuPDF's own concatenated float matrix exactly equals the expected upright scale, reflection and crop translation. An appearance with NoRotate can be wrong under an inverse transform. Keep annotated, scaled and ambiguous pages on the original extraction path. The tests include direct, inherited and indirect rotations and an injected failure. The PDF page dictionary remains untouched by the new device.

A separate exploratory implementation in build/initial-find-lang temporarily replaced direct integer rotations and restored them in a finally block. It matched the generated examples, but changing a page dictionary during a read creates an extra restoration risk. The inverse matrix avoids this. On the same 500-page pilot the median fell from 136.59 ms through 73.10 ms for the temporary change to 58.26 ms using the matrix. This pilot overlapped other local work. See build/rotate-matrix-pilot.log.

Independent probes in build/initial-find-lang covered 288 generated sheets including CJK, vertical lettering, hidden content, edges within 0.00001 pt, forms with oblique transforms and very large crop displacements. The new path handled 226. The other 62 used the original path. No rectangle or index digest mismatch against the original PyMuPDF wrapper. See UNTURNED.md, upright.log, nested.log and edges.log. The two comparison paths share MuPDF. This does not establish cross-engine text accuracy.
The first 12 new nonmutation checks failed on the earlier implementation, followed by 21 passes with the device. Three new repeat checks then reproduced the native document becoming dirty after a second positive search although the session remained unchanged. The first correction repeated the content-only lookup and failed the inherited-rotation cancellation check. Repeat candidates now use the ordinary native page device with the same transform guard, preserving the established index. The adjusted prototype passed 117 tests. The integrated run at 150% offscreen passed 346 cases in 34.48 seconds after the [Find pages fixes](FIND_PAGES.md#returning-to-the-search-field). See build/turnFindA.log, turnFindB.log, turnRepeatA.log, repeatPrototype.log, repeatPrototype2.log, turnFindC.log and turnFindD.log. The simulated slide display check is separate. [Rotated manual results](PERFORMANCE.md#first-search-on-rotated-manuals).

## First edit after a search

The worker can check page dictionary uniqueness and inheritance on the clean buffered document before closing it. Only use the result with a search index, no revisions or history, an unchanged locked original and a successful reopen with a matching document signature. Cancellation, dirty native state or inconclusive page validation leaves the ordinary edit check in charge. A source fault or changed identity ends the worker session. Editing still builds a separate candidate from the file and writes a protected checkpoint before committing. Saving and exporting alone do not trigger this optimization. [Paired results](PERFORMANCE.md#first-edit-after-searching-a-compact-manual).
