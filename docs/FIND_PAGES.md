# Find matching pages

In Reader or Editor, press **Ctrl+F**, type the text, then press **Ctrl+Enter** or choose **Find pages**. Plain **Enter** still finds the next matching page. You can keep reading and navigating while the scan runs. Use **Escape** or the status bar's **Cancel** button to stop it.

The **Matching pages** dialog appears after the full scan. Each page counts once, even if the text occurs several times there. The current page is selected if it matches. Otherwise the selection starts at the next matching page, wrapping to the first if necessary.

- Use **Up**, **Down**, **Page Up**, **Page Down**, **Home** and **End** to browse. The thumbnail shows the selected page after a short pause.
- Press **Ctrl+G** and enter a page number in **From page** to hide earlier pages. Clear the field to restore them. The heading still shows the full count.
- Double-click a row, press **Enter** or choose **Go to page** to open that page and highlight the matching text. Use **Select match** for whole-word selection. **Escape** or **Cancel** dismisses the list without jumping.

This uses the same text search as **Previous** and **Next**. Image-only scans may need OCR. Thumbnails are for orientation. Highlights appear on the document when you choose a page.

## Implementation and limits

The document worker searches from page one in cooperative 45 ms slices, returning at most 2,048 matching page indices per reply. A complex page may take longer. The UI validates each slice and keeps one sorted array of unsigned integers. The virtual table reads this array directly. Filtering uses binary search. The preview shares the sidebar's 36-entry thumbnail cache and waits for foreground rendering.

Cancelled or failed scans never display partial totals. A document or query change invalidates the list. On acceptance the UI checks the source, document generation, revision, page count and query, then runs the normal search starting at the chosen page. It rejects a different page if the result no longer matches.

## Source verification

Based on `3704eb3`, Windows 11 x64, Python 3.13.6 and PySide6 6.11.3, 28 December 2026. Run in a fresh PowerShell session without concurrent Windows UI Automation.

```powershell
.venv/Scripts/python -m pytest -q tests/test_find_pages_ui.py tests/test_desktop.py tests/test_large_desktop.py -k "find_pages_ui or search or select_match or navigation_during_long" --tb=short -W error
$env:QT_SCALE_FACTOR = '1.5'
.venv/Scripts/python -m pytest -q tests/test_find_pages_ui.py --tb=short -W error
```

The targeted runs passed 17 tests at default scale in 6.34 s and 13 at 150% in 4.01 s. The fixtures were synthetic.

- In the six-page PDF, pages 2, 3 and 5 contained “Report” twice each. Reader and continuous Editor showed three matching pages and two highlights on the chosen page. A thumbnail colour check verified the final selection. Light and dark dialog captures were reviewed at default scale.
- Repeating **Ctrl+Enter** immediately after closing a modal dialog originally ran ordinary **Next** before Qt restored focus. The search field now handles the key directly. Regression tests cover both immediate and delayed input, including keypad Enter.
- A real worker searched 4,100 pages. Cancelling while jumping to page 4,001 left the reader there. A second scan returned every matching page in order. Both PDF fixtures retained their original bytes.
- Simulated replies covered empty intermediate slices, cancellation during the last reply, worker failure, malformed page lists and stale selections.
- With 100,000 synthetic matches, the model shared a single 408,360-byte array and used fewer than 75 child widgets. In three local diagnostic runs the dialog opened and processed events in 12.7–15.5 ms. Jumping to the last row took 1.6–3.6 ms. These timings cover the model and view only. They exclude PDF parsing, search, thumbnail rendering and total process memory.

This suite did not exercise packaged builds or screen readers.
## Multilingual filtering and repeated page lists

29 December 2026. Development source after c56bab6. Reader and Editor can reuse in-memory page results for the same short Find pages query on the same revision. This starts with the page skip cache in [SumatraPDF](https://github.com/sumatrapdfreader/sumatrapdf/blob/5ec6eb863fe674a131fc546d3facaeb7ce0d90cf/src/shared/TextSearch.cpp#L707-L734) and the on-demand, bounded handling of [text pages in Okular](https://github.com/KDE/okular/blob/804ac40e4d178b9f0ca656c5e1ca70ef9a1b8a6f/core/document.cpp#L5585-L5624). Reviewed on 29 December. Retain one exact query up to 128 characters and at most one byte per covered page. Represent missing, matched and checked-without-a-match separately. Store no rectangles, rendered pages or open native text pages in this structure. The command that highlights text always asks the native engine for fresh coordinates. Closing the session or replaying edits releases the filter and match cache. A bounded memory allocation within the existing 16 MiB budget covers all persistent index containers. Long queries bypass result caching. No disk index or new dependency.

The [pinned native matcher](https://github.com/pymupdf/PyMuPDF/blob/1.28.2/src/extra.i#L3795-L3891) folds ASCII letter case, canonicalises three Unicode spaces and tries each byte as a starting point. The [text serializer](https://github.com/pymupdf/PyMuPDF/blob/1.28.2/src/extra.i#L2870-L2897) escapes literal backslashes as well as Unicode characters. Validate this spelling and decode once. Apply a common UTF-8 filter to a page and query. Ignoring ASCII punctuation and spaces can produce extra candidates, which the native matcher resolves. A replacement character in the query can match a continuation byte in unrelated Unicode text. Skip filtering for these queries, invalid escapes, NUL, missing codecs and oversized escaped pages. A query made only of ASCII punctuation continues natively. No accent folding, transliteration or new locale-sensitive matching.

An earlier test treated a complete Unicode escape as unfilterable. Keep a malformed escape case, and separately require that a complete escape correctly excludes an unrelated query while preserving the matching page. [New tests](../tests/test_search_unicode.py) check literal paths, non-breaking spaces, line breaks, CJK, Arabic, Greek, Cyrillic and supplementary characters. They compare page numbers and highlight rectangles with Page.search_for. The [independent sample](../build/search-compare/compare.json) matched 163 queries on 25 generated pages under both ordinary and image-heavy routing. This covered 329 matching query/page combinations and 525 rectangles per mode. A further 46 queries on 131 sheets with sequential and interleaved page visits produced 274 matching rectangles per order. All 1,598 comparisons matched across the four trials. The underlying binding can mark a rotated document dirty while reading. The visible edit state, dictionaries and input bytes remained unchanged. See [measurements](SEARCH_MIXED.md).
## Independent revision audit

29 December 2026. The review used an isolated Git export of f4bd093 and the same native matcher on fresh handles. Across 137 pages, 69 queries and 2,047 positive query/page pairs, 606 response comparisons passed under normal and 3 KiB budgets. Another 647 checks covered text changes, page operations, undo, redo, cancelled recovery, successful recovery, save and reopen. An additional 160 rectangle comparisons passed on fields and annotations with varied appearance streams, crops and rotations. No stale page lists found. See build/mixed-audit/README.md and its three scripts. This is an agreement test with one pinned engine. It does not assess the reading order of arbitrary scripts.
## Returning to the search field

29 December 2026. Offscreen tests at 150% initially failed six times (build/turnFindC.log). Three failures read a truncated label. The footer now paints an elided copy while keeping full plain text for assistive technology. Check [light](../build/status-text-dpi150/light.png) and [dark](../build/status-text-dpi150/dark.png) captures. Three tests showed no active window after accepting or rejecting Find pages, even though Qt remembered the field as the last focus widget. Reproduced on 31edfca separately. Reactivate only the current visible owner if the application is active and no other window, modal or popup has taken focus. Fourteen checks passed at 100% and 150% offscreen after this change including Workspace. A second modal, stale page, hidden owner and minimised owner suppressed reactivation in build/focus-r03-rec/guards.py. Native verification remains separate.
