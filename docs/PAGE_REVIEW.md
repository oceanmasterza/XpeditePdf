# Review blank and repeated pages

Editor → Pages → Find blank and repeated pages checks the working document, including unsaved edits. Use the arrows to select a row. **Enter** opens its page. For a possible repeat, compare both previews or choose **Go to earlier page**. The previews use original page colours. Reopen the tool to return to the last row. Escape closes the list or requests cancellation during a scan.

Nothing is removed automatically. Page numbers refer to the order in the current working copy. Verify both pages and consider hidden OCR, links, comments and tags before using the separate Delete page command. Equal previews alone cannot establish that all content is interchangeable.

## How to interpret the report

| Finding | Evidence | Common omissions |
|---|---|---|
| No page content | Absent contents, or a short, balanced sequence of nonpainting operators such as font setup | Pages painted white or made blank by clipping |
| White scan | One supported image draw, two white screen renders and every decoded source channel white | Noisy scans, tiled images, masks, faint marks |
| Possible repeat | Matching page instructions, page geometry, a 1,536 px or smaller render and matching supported font mapping and direct image evidence | Re-encoded images, differently compressed font maps, equivalent drawing instructions with different spacing |
| Skipped | The engine could not assess a candidate or page safely within its checks | Includes annotations, links, layer resources, complex forms, unsupported ink or large image sets |

The scan requires permission to copy and an unrestricted, editable document. Results stay in the tab's memory and expire on a change of revision. No fingerprints, words or thumbnails are stored in a history file. A separate screen render supplies each preview. Preview failure does not imply the sheet is white.

## Implementation and limits

The document worker walks the pages once. Digital pages with unique decoded instructions need no raster confirmation. Illustrated pages start with a 256 px screen comparison. Matching groups receive a larger confirmation. The first member is reloaded once for confirmation. Distinct confirmations within one small-preview group retain separate earlier page numbers. The result list contains only page numbers and categories. Changing rows invalidates older preview requests, and changing tabs closes an open review. Pending results belong to their originating revision.

One pass retains up to 150,000 lookup keys. Further unmatched keys count as skipped. In 274d326 the desktop shows the first 20,000 candidates. Newer source shows up to 1,000,000, eight bytes per row. The summary reports any further matches. Each window keeps up to 16 MiB of row data including results waiting in other tabs. It keeps the open review and favours recently viewed or received reports. The next visit to an evicted result offers a rescan. This budget excludes incoming data, temporary copies, previews and the PDF worker. The direct engine helper used in tests still returns the first 20,000. Per-page checks bound accepted stream sizes (32 MiB encoded, 16 MiB decoded instructions), direct image pixels (12 million total) and supported font mappings (4 MiB). The lexical check for blank or single-image programs uses at most 4 KiB and 96 tokens. These checks do not bound every native decoder allocation. Cancellation can wait for the current native operation. Automatic deletion, approximate matching and page-by-page access to omitted rows remain out of scope for this version.

## Research and evidence

On 29 December 2026 we compared [NAPS2 blank-page thresholds](https://www.naps2.com/doc/profile-settings) and [Komga’s duplicate-page review](https://komga.org/docs/guides/duplicate-pages/). We adopted grouped review with full-page inspection. A single faint sample was lost at both render sizes in our pilot, so white scans must also pass the decoded-image test. The detector uses existing MuPDF operators, image decoding and rendering. No external service, additional binary or copied application code.

On the generated 44-page mixed set, a pixel-only two-scale pass still included six misleading repeat suggestions and seven misleading all-white views. The integrated check took 163 ms in one warm run. It returned two empty pages, three white scans, six correct repeats, no incorrect suggestions on that set, and eight skips. A harmless whitespace change prevented one intended repeat. The test includes a 0.04 pt character, a changed digit, an off-crop footer, hidden OCR and a single grey sample of value 254 on a white scan. See build/repeat-review-rec and build/production-review-results.json. Results are specific to these synthetic fixtures.

Independent review exposed a missed ReportLab blank page and a misleading repeat between pages showing the same text but carrying different hidden numbers. The final check recognises nonpainting text setup and compares font mappings. PDFium read 1, 9, 9, 1 in the hidden layer. The detector associated page 3 with 2 and 4 with 1. It also found all seven no-paint samples. See tests/test_page_review.py and tests/test_review_dialog.py for generated regressions. Other invisible differences may remain.

For the large text-only benchmark, run `.venv/Scripts/python -B -W error -m benchmarks.page_review`. The generator, session and temporary directory use synthetic data only. See [measured timings](PERFORMANCE.md#page-review).
Run `.venv/Scripts/python -B -W error -m benchmarks.review_table` for the 100,000-page offscreen Editor trial. It checks all row values, the final page after End and Enter, PDFium sample renders, absence of recovery files and the original hash. See [measurements](PERFORMANCE.md#packed-page-reviews).

## One million results

On 29 December 2026 the packaged d0aee2d Editor checked 1,000,001 synthetic blank pages. It reported 1,000,001 candidates, zero skipped pages and one omitted result. The grid held 1,000,000 rows. End followed by Enter opened page 1,000,000. The limit applies to visible results, so review any later pages separately. The check does not remove pages.

Run `.venv/Scripts/python -B -W error -m tests.frozen_review --bundle dist/d0aee2d/PDFSuite --million` with the test harness from the follow-up commit. The 168,629,140-byte generated PDF uses individual blank streams. PDFium independently checked the page count and rendered samples including the last retained and omitted pages. The test checks all three columns of rows 1, 500,001 and 1,000,000 in the application. It confirms unchanged file identity, SHA-256, no recovery state and clean exit, then removes the verified generated file. See build/review-ui/run-mzijehes. From menu invocation to confirmation of the summary took 98.798 s including automation waits during a concurrent regression. The earlier run in run-3rs7lysm took 97.330 s and checked only the final row number. Its generic five-page completion message did not reflect the million-page route and was corrected. Neither run measures classification accuracy on varied scans.
