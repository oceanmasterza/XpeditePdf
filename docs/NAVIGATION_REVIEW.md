# Desktop navigation review

Independent review of the changes in the working tree based on `c865189`, 28 December 2026. The development machine runs Windows 11 Pro x64 build 22631 on a Core i9-12900KF with 64 GiB of RAM. Source runs used Python 3.13.6, PySide6 6.11.3, PyMuPDF 1.28.2, pypdfium2 5.16.1, pypdf 7.4.2 and ReportLab 5.2.0.

**All 15 review tests passed separately at 100%, 150% and 200% with warnings treated as errors.** The initial baseline of `tests/test_large_desktop.py` and `tests/test_startup.py` passed 20 tests. The device scale event hook moved during the review sweep. A follow-up on the revised hook passed all 35 tests together at 100% and repeated the scale-change, 4K and far-edge tests at 150% and 200% successfully. These are source checks on an evolving development build.

## Reproduce

From a fresh PowerShell in the prepared working tree, with the English OCR model available, run the independent checks and generate the screenshots.

```powershell
$env:PDFSUITE_NAV_CAPTURES='1'
foreach ($scale in ('1','1.5','2')) {
    $env:QT_SCALE_FACTOR=$scale
    .venv/Scripts/python -m pytest -q tests/test_navigation_review.py -W error --tb=short
    if ($LASTEXITCODE -ne 0) { break }
}
```

The tests use local generated PDFs, an isolated temporary profile and Qt's Fusion style. The native Qt window processes paint events with `WA_DontShowOnScreen`. Display scaling is forced in separate processes on this host. A further test changes the reported scale during a pending render. Moving a live window between physical monitors remains unverified.

## Findings and regression checks

| Earlier behaviour | Verification after changes |
|---|---|
| On a 14,400 × 1,200 point pipe layout, Zoom Out enlarged a fitted page from 993 to 3,600 logical pixels. | The fitted width no longer increases on Zoom Out. |
| Zoom In drifted horizontally from 7,199 to 5,999 points on the first step. | Both axes remain within two page points of centre during individual and rapid changes. |
| Search revealed the leading corner of a far-edge label. The opposite corner was at (1285, 800) in a 1017 × 712 viewport. | At 500% both corners are visible and mouse selection returns LIMIT. Twenty alternating two-point colour bands resolve in the painted viewport before and after clockwise rotation. |
| Releasing a selection during a pending zoom accessed missing page data. | A native mouse press, uncached zoom and immediate release preserve the selected word and end the drag. |
| Promoting a pending neighbour could leave an unrelated jump queued ahead of search. | A controlled pipe dispatches the original prefetch once and then the search. Only the current page's callback receives the image. A background failure is silent and a promoted foreground failure signals the viewer. |
| A fixed 768-pixel grid left two visible edge cells without detail at a 4K window size. | The dynamic grid covers all required cells through window resizing. The test derives the required region from the actual viewport and scroll offset. |

The review also holds neighbour callbacks across another file at identical page, zoom and revision, page reversal, zoom, search and rotation. Real worker tile replies are delayed across scrolling, zooming, page changes, rotation, undo and a new file. Each stale reply leaves the active content untouched. A separate burst traverses a 600-page numbered PDF before searching for ID000593 and opening a three-page file.

## Cache pressure and limits

The budget checks sum Qt image storage across the page and tile caches, including row padding. They require the current page to remain resident, at most eight page entries and at most 48 MiB in combined images. They exclude Python metadata, native display lists, thumbnail icons, in-flight images and worker memory. A 20-page numbered document is rendered at 2.4 device pixels per point, where eight full raster previews exceed the budget. The tests then zoom, pan and shrink the viewport.

An additional probe at 200% scale used Letter geometry from `benchmarks.large.make_pdf`, zoom 6.667 and both scroll positions set to 367 logical pixels. The first row corresponds to a 3840 × 2160 physical window. Each sample waited for the scheduler's requested tiles.

| Window in logical pixels | Physical viewport | Detailed cells / visible | Retained images |
|---|---|---:|---:|
| 1920 × 1080 | 3474 × 1886 | 60 / 60 | 43.03 MiB |
| 2110 × 1230 | 3854 × 2186 | 77 / 77 | 41.76 MiB |
| 2560 × 1440 | 4754 × 2606 | 89 / 112 | 46.93 MiB |

The original 768-pixel policy supplied 22 of 24 visible cells in the first case. Smaller 384-pixel cells reduce off-screen storage. The largest viewport still shows a coarser preview near its edges to keep the image budget. The test for a 4K window makes no claim about larger displays.

## Edit, print and independent reopen

The mixed fixture is the reproducible [OCR maintenance ledger](OCR_RANGE_RESULTS.md). Page three starts as a rotated image. OCR preserved its preview pixels and exposed the invoice phrase for search. A Reader highlight on 8203 survived switching to Editor. Rotating, visiting another scan, undoing there, revisiting and redoing yielded the expected image hashes. The saved copy reopened with the same rotated appearance. An external OCR layer was no longer eligible for in-session word correction.

PDFium compared all nine pages. The eight untouched pages matched both pixel hashes and extracted text. Page three changed appearance and matched the generated target text. Strict pypdf confirmed its 180° rotation, highlight annotation and extracted words. Original bytes were unchanged. A separate queued print was cancelled before starting the painter. A subsequent search succeeded and a two-page reverse-order print through Qt's PDF device was checked in PDFium using a green image marker. No physical printer was used.

Optional captures are under `build/navigation-review`. Look for `fit`, `selected`, `rotated` and `highlight` with the scale suffix. These are local, generated development artefacts. See [navigation measurements](NAVIGATION.md) for latency and process memory. This review does not establish physical refresh performance, packaged application behaviour or a competitor comparison.
