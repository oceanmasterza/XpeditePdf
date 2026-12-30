# Range OCR measurements and independent review

28 December 2026 on Windows 11 Pro 10.0.22631 x64, Intel Core i9-12900KF, 64 GiB, CPython 3.13.6, PyMuPDF 1.28.2, Tesseract 5.5.5-17-gfe4a1 and the English model in [OCR](OCR.md). Local development run against 7d42e70 plus the in-progress range changes. The post-fix benchmark used the range and overlay implementation before word correction was integrated. The benchmark source and generated fixture identify the workload independently of later builds.

## Reproduce

Run from the project root in the prepared development environment. The benchmark creates a temporary profile, generates all input, prints JSON measurements and removes its fixtures. No user files are accepted.

```powershell
.venv/Scripts/python -m pytest -q tests/ocr/test_range.py tests/ocr/test_range_review.py -W error
.venv/Scripts/python -m benchmarks.ocr_range --runs 5
.venv/Scripts/python -m benchmarks.ocr_range --probe-cache
```

The ReportLab fixture has nine Letter pages, 207,905 bytes on this host, SHA-256 `9589fb0624c43de124943110df778e92a1132596fd208bf2c91007a11f5806dd`. It uses locally rasterised Arial, with 150 dpi monochrome lettering on white. Pages 1, 3, 5 and 9 show fourteen lines of equipment and invoice text each, upright under 0°, 90°, 180° and 270° page rotations. Pages 2 and 8 have ordinary text. Page 6 has invisible searchable text. Pages 4 and 7 are empty and white-image controls. System fonts and renderer updates may change the fixture digest.

All four target pages were recognised. All five controls were skipped in the correct categories. The four resulting texts matched 2,004 characters and 320 words exactly in reading order, case-sensitive after whitespace normalisation. Both PDFium and pypdf strict extraction agreed. All four invoice phrases were searchable. Median word scores by page were 96.3, 96.2, 96.4 and 96.3 out of 100. All nine PDFium render hashes at 96 dpi matched the originals and source bytes were unchanged. Results were identical across both measurement sets. These simple synthetic pages cannot establish accuracy on real scans.

## Time and working set

One unreported warm-up followed by five successful edits and five paired cancellations per variant, same process, new Session for each trial, warm filesystem. p95 uses nearest rank and therefore equals the maximum with five samples.

| Measurement | Earlier median / p95 | After fixes median / p95 |
|---|---:|---:|
| Range edit, ms | 11,129.32 / 11,227.89 | 1,704.56 / 1,730.74 |
| Save a new copy, ms | 17.35 / 17.98 | 17.83 / 20.45 |
| Final progress update to edit return, ms | 64.58 / 68.50 | 66.90 / 72.59 |
| Cancel request to abort, ms | 49.99 / 64.87 | 49.62 / 61.68 |
| Start working set, MiB | 118.92 / 144.52 | 80.28 / 80.58 |
| Peak sampled process-tree working set, MiB | 190.05 / 215.71 | 149.21 / 149.70 |

Edit timing includes preflight, rasterisation, Tesseract startup, verification, replay and a real Windows DPAPI checkpoint. Save is timed separately. The monitor samples process working set via psutil, sums live descendants, and waits 5 ms between polls. There were 93–95 samples per improved edit. Shared pages may count twice, short peaks may be missed and process scheduling can delay sampling. Figures include the Python benchmark harness. They exclude Qt, launch and post-save verification by independent readers. UI responsiveness needs separate measurement. The cancellation trial sets the event when the monitor first observes the second Tesseract process. It checks that neither an applied layer nor a checkpoint survives, the Session state is unchanged and no observed Tesseract child remains. Slowest observed cancellation was 64.87 ms. This tests one cancellation point.

| Post-fix trial | Edit ms | Save ms | Cancel ms | Start MiB | Peak MiB |
|---|---:|---:|---:|---:|---:|
| 1 | 1,711.80 | 19.28 | 48.86 | 80.58 | 148.73 |
| 2 | 1,702.59 | 20.45 | 46.31 | 79.30 | 148.42 |
| 3 | 1,704.56 | 16.99 | 61.68 | 80.28 | 149.36 |
| 4 | 1,699.14 | 17.83 | 49.81 | 80.36 | 149.70 |
| 5 | 1,730.74 | 16.67 | 49.62 | 79.62 | 149.21 |

The change reduced median edit time by 84.7% on this workload. PyMuPDF's earlier uniform-colour check called Python for every pixel. A single 300 dpi white Letter page took 3.51 seconds in isolation. Checking exact gray bytes in bounded chunks removed that loop and added cancellation checks. A regression test exercises the last sample of a partial chunk. Closing the memoryview manually caused a PyMuPDF destructor exception. The current code leaves its lifetime with the Pixmap.

The first implementation retained decoded pages across sessions. In the separate cache probe, four independent PDFium control passes held steady at 75.16 MiB. Six consecutive native render passes increased working set from 85.09 to 127.25 MiB. Emptying the MuPDF store returned the process to 76.02 MiB. Six more passes with eviction held at 76.57–76.58 MiB. The worker now shrinks the store after four scans, at range exit and on Session close. Start working set across successive paired benchmark trials previously rose from 92.71 to 144.52 MiB and now ranges from 79.30 to 80.58 MiB. This short experiment does not prove long-term stability. OCR words and history still grow with the number of recognised pages.

## Review findings

22 range checks passed with warnings treated as errors. The independent cases test reordered and cropped pages, unrelated pages outside a partial interval, cancellation after the first candidate overlay, late verification and checkpoint failure, redo preservation, non-white artwork yielding no words, duplicate page references and invisible text. Specific findings led to corrections.

* An image replacement could leave a superseded invoice number searchable. PDFium extracted 7821 while OCR on the changed scan showed 1234. Regressions cover a second page sharing the same image, zero-opacity text and ordinary text hidden beneath an opaque scan.
* Repeated page dictionaries could change an unselected page. These documents now fail the edit preflight. Four normal pages sharing one ReportLab font dictionary previously exhausted the three available aliases. Page-local resources now allow all four to receive independent text.
* Native Qt captures of the range and result dialogs used the current theme in light at 100% and dark at 150%. The initial buttonless spin boxes compressed the page text to a single pixel. The replacement line edits display both values. Reversed intervals and empty language selections disable submission. A synthetic result model of 100,000 rows correctly mapped first and last indices.

Known limitations include mixed pages. Existing text spans, including whitespace-only text and some annotation appearances, can cause an otherwise unsearchable scan to be skipped. A page with non-white content and no recognised words fails the whole operation. Additional work is needed on noisy scans, automatic orientation, real-world confidence calibration, very large journals and pause/resume. No competitor comparison was run.

## Word correction review

The development build with D05 passed all five independent tests in `tests/ocr/test_correction_review.py`. The OCR suite at this point passed 69 tests with warnings treated as errors. Run the checks with the prepared English model and Windows profile.

```powershell
.venv/Scripts/python -m pytest -q tests/ocr -W error
.venv/Scripts/python -m benchmarks.ocr_range --runs 1
```

* PDFium character bounds after correcting a number matched the review rectangle on a cropped, reordered scan through all four quarter turns. Every character was contained within one point of the rectangle and the group occupied over 35% of each dimension.
* An OCR layer shared by two pages refused edits. After deleting one copy, the surviving layer accepted a correction. A real Windows DPAPI checkpoint restored corrections on both pages. Undo and redo preserved word identity and grouping. A later duplicate retained the corrected search text. No recognition ran again during this sequence.
* Strict pypdf and PDFium extraction matched the expected text including the literal tokens `[<41>]` and `€23.78`. PDFium pixel hashes at 144 dpi matched all three source page appearances and the original bytes were unchanged. The reopened copy refused edits to text outside the new session's history.
* Invalid later words in a multi-word edit and a simulated checkpoint failure preserved the previous revision, recovery bytes and redo branch. Another test mixed single-page and range OCR on different scans successively occupying page one. Repeated corrections stayed attached to the right scan.

Two review findings were fixed. Mutating the input list after a successful edit could change the history while the document showed the prior value. The engine now detaches correction inputs. Both copies of a duplicated OCR page had also signalled that review was available despite sharing a layer. Render metadata now distinguishes these copies, and the surviving copy becomes reviewable when the other is deleted.

Native Qt captures with the generated invoice in light at 100% and dark at 150% showed the lowest-score row selected and a legible crop of 7821. Keyboard edits persisted across row changes. A second edit containing a space disabled submission and marked its row for review. This exercised the dialog with an in-memory scan preview. It did not exercise a packaged app.

The single follow-up range run after warm-up took 1,671.79 ms with a 148.69 MiB sampled peak and a 49.43 ms cancellation. It matched the same fixture digest, scores and extraction results. This checks for a gross integration regression. Correction performance itself has not been benchmarked.

## Packaged cancellation and retry

Run `.venv/Scripts/python -B -W error -m tests.frozen_ocr dist/d0aee2d/PDFSuite --cancel-ocr` with the updated harness. Both Windows trials observed recognition at 1/9 before pressing Cancel. Editor acknowledged cancellation, returned to Original preserved, had Undo and Redo disabled and left no recovery files. Cancellation through those checks took 200 and 204 ms including UI Automation waits. The retry added four fresh layers on 1, 3, 5 and 9, skipped existing text on 2, 6 and 8 and blank pages on 4 and 7. The test checked every result row before opening review, undoing the edit and checking the source digest, journal and process exit. See build/cancel-ocr-d0aee2d and build/cancel-ocr2-d0aee2d. The trial starts with an unedited document. It does not test rollback over a pending change or cancellation after publication.

## Synthetic mixed scan audit

Run `python -B -m benchmarks.mixed_scan_audit`. The development build after 858692f took 890.69 ms for the six-page edit in build/mixed-scan-2/out.log. Each recognised ledger has 501 normalised characters and 80 tokens. The clean page had zero errors. The degraded page had one character and one word error (0.20% CER and 1.25% WER). These are individual synthetic samples.

Independent reopens identified missing body text on pages 3 and 4, skipped for a footer and a hidden fragment. Both were flagged, as was page 5 with a complete index. The digital page 6 was skipped without a warning. The warning adds no text. Use `python -B -m tests.frozen_ocr --source --mixed` to check all six rows, word review and undo.

## Cancelling over an unsaved edit

Run `python -B -m tests.frozen_ocr dist/f29a04a/PDFSuite --cancel-ocr --pending` from the updated checkout with the desktop free. The harness rotates existing-text page 2 and returns to page 1. Rotating scan 1 instead triggered the expected sideways-text guard before any progress. The test compares exact paths and bytes of encrypted recovery records in the temporary profile, excluding the application's open lock. It checks Unsaved changes, Undo available and Redo disabled. One undo must return to Original preserved with no journal files. Retry then verifies all nine rows and the usual review and undo checks.

Trials on f29a04a observed progress at 1 of 9. Cancellation through checking the pending state took 230 and 220 ms, with the clean case at 193 ms. See build/ocr-pending-5, build/ocr-pending-6 and build/cancel-ocr-f29a04a. This covers one prior rotation. It does not demonstrate crash recovery or interruption after publication.

## Whole-phrase search after reopening

The follow-up audit in benchmarks.mixed_scan_audit reopened the six-page copy in a fresh Session and tried seven distinct phrases per page. Clean scan, fully indexed scan and digital text returned 7/7 each. The noisy scan returned 6/7. OCR read the first character of "Item 22 contained 122" as a lower-case L. The footer-only and hidden-fragment layers caused both pages to skip OCR, with 0/7 on each. Overall 27/42 matched, with no hits on the wrong page. Four tests in tests/ocr/test_mixed_scan_audit.py passed, including checks for misplaced and extra matches. This measures the synthetic ledger only.

## Interrupted OCR across five inputs

On Windows x64, run `python -B -m tests.frozen_resume dist/3dbe932/PDFSuite --ocr` from the updated checkout. Four synthetic one-page English invoices with 0, 90, 180 and 270 degree rotations shared a filename across separate directories. Item three was a malformed PDF. The CLI completed item one, paused before item two and stopped with four pending. On retry it verified item one, isolated the failure at item three and saved the other three results. Four PDFs and four receipts remained. Source hashes and the first result and receipt were preserved. PDFium verified identical rendered pixels at 300 dpi and word placement against each token's ink rectangle. PDFium and pypdf agreed with all four expected invoice texts. No work directories or recovery files remained. Logs in build/retry-ocr-source and build/frozen-retry-3dbe932. This covers synthetic English scans only.
