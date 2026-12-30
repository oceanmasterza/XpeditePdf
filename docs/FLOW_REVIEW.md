# Continuous scrolling review

This independent review targets the opt-in continuous page view in the working tree after `3a60f21`. The host is Windows 11 Pro x64 build 22631 with Python 3.13.6 and PySide6 6.11.3. The tests use native Qt events in a window with `WA_DontShowOnScreen`, the actual document worker and an isolated temporary profile. They require the local English OCR model.

Eight checks passed in each of three separate processes with warnings treated as errors. The 100%, 150% and 200% runs took 7.82 s, 8.99 s and 8.76 s respectively. These are source runs on one Windows machine. They do not establish physical monitor refresh performance, full application memory budgets, packaged behaviour or independent clean-machine acceptance.

## Reproduce

Run from the project root in a fresh PowerShell.

```powershell
foreach ($scale in ('1','1.5','2')) {
    $env:QT_SCALE_FACTOR=$scale
    .venv/Scripts/python -m pytest -q tests/test_flow_review.py -W error --tb=short
    if ($LASTEXITCODE -ne 0) { break }
}
```

## Generated inputs

* The six-page inspection packet combines two short sheets, a rotated raster invoice, a conventional report, a wide engineering sheet with a far-edge label and a tall final page. Every page has an inset crop box. Each text sheet has a unique token. The scan comes from the locally drawn English test target.
* A 1,000-page PDF from `benchmarks.large.make_pdf` contains one numbered field report per page. Identifiers travel with their content through page changes.
* The three-page report from `tests/conftest.py` exercises multiple zoom levels on the same page.
* Twenty-four shelf labels at 360 × 24 points allow more than eight sheets in one viewport.
* A tall document has 301 sheets of 60 × 9,600 PDF units with a unit scale of 128. Its cumulative logical height at 500% exceeds the native signed 32-bit scrollbar range.

All files are created locally inside temporary test directories. The tests do not open owner documents.

## Review findings

| Reproduction | Observed result after correction |
|---|---|
| Switch to continuous mode and request page three and then page one in a single event turn. A cancelled render had left the third page blank indefinitely. | The visible invoice appears even after the reversed jump. |
| Click the third sheet near the bottom and shrink the window to 920 × 550. The active sheet previously began at y = 581 in a 426-pixel viewport. | The active canvas intersects the resized viewport. The page field and thumbnail selection agree. |
| Click VALVE202, then find START101 on a different visible page. Both canvases had painted the same orange hit rectangle. | Only the sheet containing START101 retains a hit. A native Qt capture at 150% in dark mode confirmed the corrected overlay. |
| Drag the scrollbar to the bottom before the taller last page's size is known. The initial 1200 × 850 probe showed only 272 of its 1,280 pixels, with the bar at 873 of 1,881. | A single drag reaches the bottom of the last page and makes FINISH606 selectable. The rotated remote label then fits inside the viewport after search. |

## Edit and data integrity

The test clicks first on one short sheet, then another. A Reader highlight belongs only to the second, rotated sheet. The initial probe showed its screen origin fixed at (188, 288) across highlighting and handoff. Learning the first page's actual height changed the estimated scroll value by five pixels without moving the selected sheet. The regression checks the visible position and compares exact scrollbar values after the preceding sheet has loaded. Selection, zoom and dirty state survived the switch to Editor.

Rotation, undo and redo updated sheet dimensions. Strict pypdf reopened the saved copy with a single highlight and a 180° rotation on page two. PDFium found the expected VALVE202 text and changed pixel hash there. All five other pages retained their original text and pixel hashes, and source bytes were identical. Light-mode Qt captures showed the marked word on the correct sheet before and after rotation.

OCR exposed the raster invoice's number and review controls. Search after navigating away returned to the scan with identical image bytes. Undo cleared text and hit state. The thousand-page case checked rapid jumps, duplicate, delete, undo and redo against numbered content and revision keys. Repeated zoom changes retained the active image under eviction pressure. Sampled page-cache, visible-canvas and detail-tile image storage stayed within 48 MiB after deduplicating shared Qt images. The count excludes thumbnail icons, in-flight data, native caches and other process allocations.

At a virtual document height over 2.4 billion logical pixels, dragging to the end, midpoint and beginning displayed pages 301, 151 and 1. A three-pixel trackpad event moved the canvas by exactly three logical pixels despite scrollbar compression.

## Short pages and the image cache

The first implementation displayed only eight of 16 intersecting shelf labels in a 1200 × 850 window at 100%. The page cache entry limit had also restricted the rendered sheet count. A second Qt capture after the fix showed 15 complete labels and the start of the sixteenth sheet. All 16 sheets were rendered, with eight entries in the page cache.

The regression computes the visible row count from actual widget geometry in a 1120 × 840 window. At both document ends every intersecting sheet carried the correct label. A mouse click selected a still-visible label that had left the page cache. The combined image budget continued to hold. Dense, unusually large pages that exceed this shared image budget still require separate testing.
## Rapid zoom and failed neighbouring sheets

29 December 2026, after 3c054da. Two immediate Ctrl-wheel steps over an engineering plan moved the point under the cursor by up to 473.47 pt, because the first request discarded the only rendered geometry. Keep the previous canvas disabled, transparent to mouse events and outside the list of selectable pages until the replacement arrives. Only retain it during a same-document, same-revision, same-page zoom. Another page, epoch, explicit focus, failed draw or worker loss clears the preview. Night reading can remove its mask in place. Cache ownership stays on the old image until the frame changes.

A failed prefetch used to stop the visible page queue. The active request now carries its own visible-frame callback. On failure, skip that sheet until it leaves the viewport, continue loading later neighbours and show a notice. Direct navigation still retries it with foreground error reporting. Speculative failure stays silent and promotion replaces the stale callback.

Independent offscreen reproduction and recheck under build/flow-r03-rec, baseline.json, final-1.json, final-1.5.json and tests/test_flow_bursts.py. Six regressions passed at each scale, including day, night, original colours after night, changing page and changing colours with requests pending. The three separate zoom sequences of one, two and three steps at each scale showed no empty paint starts. Maximum observed drift 0.25 pt. With a 2.4-million-point-wide sheet between five small labels, pages 1 and 3 through 6 displayed. Sheet 2 returned a foreground error. Uncached distant jumps still showed two and four empty paint starts at 100% and 150%. This preserves a visible view while zooming, without promising physical display frame rates.
