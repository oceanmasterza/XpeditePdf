# Reader navigation measurements

## Links inside a PDF

In Reader or Editor, **Ctrl+click** a link or press **Ctrl+Shift+K** for **Links on this page**. The command also appears in **Tabs and windows** and the command palette. Choose a row with the arrow keys and press Enter. Escape closes the list. Ordinary clicks and drags still select words. Use Alt+Left to return.

Rows show the destination page first. The following label comes from selectable words inside the source rectangle, when copying is allowed. The list falls back to the rectangle's position on the page for images, protected text or pages requiring more than 100,000 word and link comparisons. Overlapping supported destinations open a chooser. A failed render requests the previous position once, keeping its history. This applies to other deliberate jumps too.

The worker reads links only on request, using the same current page tree as bookmarks. It accepts a direct local destination or one GoTo action, including supported named destinations. It checks the view parameters but opens the destination page at the reader's zoom. A link elsewhere on the current page reports that page without scrolling. External URLs, other documents, scripts, chained actions, conditional visibility, complex quadrilaterals and ambiguous or malformed destinations are unsupported. No action objects or URLs are passed to the interface. Results contain numeric rectangles and page numbers. Only existing on-screen words can supply labels.

At most 4,096 annotations are inspected and 512 usable destinations returned per page. When cut short, the interface requires confirmation even for one match. A skipped unsupported link sets the partial-results notice. No permanent link index is created.

### Internal link verification

On 30 December 2026, Windows 11 x64 and project Python 3.13.6, the combined offscreen rerun in build/history-links-f passed 318 cases in 142.67 seconds. Use a new isolated LOCALAPPDATA folder and QT_QPA_PLATFORM=offscreen with the pinned Python interpreter.

```powershell
.venv/Scripts/python.exe -B -X faulthandler -W error -m pytest -q --tb=short -x tests/test_page_links_ui.py tests/test_page_links.py tests/test_outline.py tests/test_reverse_navigation.py tests/test_page_source.py tests/test_password_worker.py tests/test_workspace.py tests/test_saved_workspace.py tests/test_command_palette.py tests/test_flow.py tests/test_flow_bursts.py tests/test_navigation_review.py tests/test_mark_navigation.py tests/test_zoom_choices.py tests/test_large_desktop.py tests/test_search_review.py tests/test_desktop.py tests/test_book_fixtures.py
```

Subsequent focused checks overlap. After adding an accessibility selection case, build/history-links-g passed 68 link, UI and book fixture tests in 10.84 seconds. After adding the optional three-sheet owner sample, build/history-links-h passed 20 link UI and flow cases in 16.71 seconds. All six Cedar Junction destination references were checked with pypdf. The offscreen Reader followed the page list and Ctrl+click, retraced a jump in both directions and preserved the exact input. The default plan benchmark remains unchanged. The full owner sample generator verified the archive at build/history-sample-a/samples.zip. The PDFium rendering of the second header showed three unobstructed sheet names and underlines on the two links. PowerShell parsed the new automation and Ruff checked the changed Python files.

Source work after b1df7ab on Windows 11 x64. Independent review identified duplicate name lookups, overlapping destinations beyond the result limit and pages too large to render. The fixes have regression cases. The original broad run in build/history-links-d passed 307 tests and failed one old expectation of an empty viewport after a render failure. The updated test requires the original sheet, position and navigation history, the diagnostic, no frame for the failed page and subsequent successful navigation. All 18 flow burst and link UI checks then passed in 13.47 seconds in build/history-links-e.

Visually inspected the generated list in both themes with Segoe UI in build/link-menu-a. The generated three-page link fixture passed independent pypdf and PDFium checks and a temporary rotation and undo in build/commands-ui/run-5k39v88b with `python -B -W error -m tests.frozen_commands --fixtures-only --page-links`. No packaged result is implied. For the next compatible builds, add `--page-links` to the isolated desktop workflow command after checking build/validation-queue.md. The test selects a link through the command palette, checks Back and Forward and verifies an Editor rotation and undo against the original file and recovery state.

## Back and Forward

After jumping to a bookmark, thumbnail, page number, first or last page, or search result, press **Alt+Left** to go back and **Alt+Right** to go forward. The same commands are under **Tabs and windows** and in **Find command** (Ctrl+K). They restore the page, zoom and scroll position in the current layout. The visible point may shift near an edge or when the viewport changes size. Ordinary page turns and continuous scrolling leave the list alone. A new jump after Back replaces the forward path.

Each tab keeps up to 100 positions per direction in memory. Switching from Reader to Editor keeps them. Replacing the document or refreshing its revision, including undo or redo, clears them because a page number can now refer to different content. Closing a tab discards its history. A saved workspace retains only its own current position. Back and Forward do not restore selected text, search highlights or editing state.

The shortcuts follow [SumatraPDF's documented navigation](https://www.sumatrapdfreader.org/docs/Keyboard-shortcuts) (unversioned, checked 30 December 2026). We leave Backspace available for editing. Reuse the same page and viewport fractions as saved workspaces. Commit a visit only after the destination draws in the active tab. If its worker reports a render error, request the previous view once and leave the history entry available for retry. This cannot recover a disconnected worker.

### Source verification on 30 December 2026

Source changes on 06f23f1, Windows 11 x64, project Python 3.13.6 with isolated LOCALAPPDATA under build/history-* and QT_QPA_PLATFORM=offscreen. Run the pinned interpreter with `-B -X faulthandler -W error -m pytest -q --tb=short` followed by the following paths.

* build/history-e passed 184 cases in 130.29 s across tests/test_workspace.py tests/test_saved_workspace.py tests/test_command_palette.py tests/test_flow.py tests/test_flow_bursts.py tests/test_navigation_review.py tests/test_mark_navigation.py tests/test_outline.py tests/test_zoom_choices.py tests/test_large_desktop.py tests/test_search_review.py tests/test_desktop.py.
* After adding assertions, build/history-g passed the bookmark and command palette cases in 1.84 s. An earlier shortcut timed out while the offscreen window lacked focus after the bookmark dialog. The test now waits for activation. Manually inspected the menu in build/history-menu-c with Windows Segoe UI under light and dark themes. The default offscreen font produced squares and was unsuitable for visual assessment.
* build/history-h passed tests/test_large_desktop.py in 8.57 s including a new 100,000-page continuous view test. Twelve jumps up to the last page evicted the initial view. Twelve Back and twelve Forward commands restored the requested pages. Page one regained its two-axis anchor. The page cache stayed within eight entries on replay and the source SHA-256 was unchanged. The second case covers cancellation during a search on 10,000 pages. Suite times include setup and fixture generation.
* Independent source review raised pending display-scale changes, failed draws and horizontal panning during replay. All three now have regression cases. The focused set passed 11 cases in 16.13 s under build/history-d. Runs overlap. Repeat on the next packaged builds including real monitor changes. The b1df7ab package predates these changes.

## Matched navigation after internal links

On 30 December 2026 the Windows 11 x64 source harness compared b1df7ab with 0790bdd in both orders. Each pair matched all 105 requested page indices, RGB fingerprints and word fingerprints. The input hash remained unchanged. This exercises ordinary page jumps and cache replacement. The link and history acceptance tests above cover the new commands directly.

Use `git archive` to extract apps, core and benchmarks for each revision into separate fresh trees. Run the pinned Python 3.13.6 interpreter with `-B -X faulthandler -W error -m benchmarks.navigation build/fixtures/large-glo4gadm/pages-100000.pdf --source-root TREE --samples 12` and add `--compare FIRST_REPORT` on the second pass. Use a fresh LOCALAPPDATA folder and QT_QPA_PLATFORM=offscreen each time. PySide6 6.11.3, DPR 1, simulated 60 Hz, no polling, 120 ms idle intervals. The native package campaign was running concurrently. Measurements show variability, with no reliable ranking.

| Run in order | First page ms | Fast random median / p95 ms | Forward after idle median / p95 ms | Peak process tree MiB | Longest heartbeat gap ms |
|---|---:|---:|---:|---:|---:|
| b1df7ab, z190juxl | 532.75 | 3.924 / 5.396 | 1.485 / 4.260 | 187.43 | 38.27 |
| 0790bdd, ib4q9u9n | 486.72 | 3.859 / 12.401 | 1.474 / 5.900 | 189.46 | 30.87 |
| 0790bdd, h1_uttzb | 502.95 | 4.376 / 13.532 | 1.513 / 9.575 | 187.45 | 30.57 |
| b1df7ab, 9fl0cbjq | 478.21 | 4.523 / 13.725 | 1.496 / 13.662 | 187.95 | 30.06 |

The peak page cache was 19.72 MiB in all four trials. Each p95 is the slowest of 12 samples. The first page includes opening the synthetic document and starting the worker in an existing window. See build/navigation/run-ID/report.json and build/navigation-0790bdd/c-*.log and d-*.log. Excluded the earlier a and b timings because the existing b1df7ab build tree contained Python bytecode caches while the other tree was freshly extracted. Python -B prevents writes but can still read existing caches.

## Reproduction

Use the same Windows x64 project venv for both source trees. Supply the 100,000-page synthetic text PDF from [the generator](LARGE_RESULTS.md). The local file is `build/fixtures/large-glo4gadm/pages-100000.pdf`, 21,362,462 bytes with SHA-256 `4c62ff57c7867b47b561552b56306ffc87d384bfe0925976613c3feaba092cc7`. Pass a different generated path as the positional argument. The local reference checkout is the extracted 119abd2 source archive. The harness runs from the current repository and selects the requested app and worker source before importing them.

```powershell
$reference = .venv/Scripts/python -m benchmarks.navigation --source-root build/repro-119abd2 --samples 20
if ($LASTEXITCODE -ne 0) { throw "Reference failed" }
.venv/Scripts/python -m benchmarks.navigation --samples 20 --compare ($reference[0])
```

For quick iteration, omit `--samples` for 12 requests per phase or try `--samples 4 --dwell-ms 90`. Match both settings across compared runs. Each report includes source checksums, per-request measurements, image and word evidence, dispatch timestamps, working set samples and heartbeat statistics. Reports stay local in `build/navigation/run-*/report.json`.

## Workload and instrumentation

* Windows 11 build 22631, i9-12900KF, 64 GiB RAM, remote display reporting 32 Hz at 100%, Python 3.13.6, PySide6 6.11.3 and MuPDF 1.28.2. Warm filesystem, fresh visible source Reader per run, default zoom, sidebar visible. The worker imports no benchmark GUI code. The harness also checks its loaded modules for Qt 6 at the end.
* Wait 150 ms with an empty window. Record open to page 1 separately, including child startup. Before each workload, visit a distinct starting page and allow 200 ms to settle. Use disjoint ranges for forward and reverse so that reverse measures new pages. Use seed 137 and sampling without replacement for long jumps. Fast navigation issues the next request after the previous paint and content checks. The paced run adds 120 ms between pages. At each phase end, count dispatches during an additional 200 ms rest.
* Each burst calls `goto` four times in one GUI turn and waits for the fourth requested page. Report latency from the last request, retaining elapsed time from the first in `burst_ms`. The bounce phase alternates between two adjacent pages to exercise hot cache hits.
* Time starts immediately before `goto`. The canvas event filter records the first Qt paint event after the page is ready. It checks the index, sidebar, page field, zoom, image dimensions and unique text marker. After that paint the harness hashes the RGB image and records the complete word list, including positions. The comparison checks all measured pages, anchors and page 1. Only the final target of a coalesced burst should paint. Input SHA-256 is checked again after closing. This measures paint start. Compositor presentation, sustained frame rate and physical display latency remain unmeasured.
* A hit means the requested page is ready when `goto` returns. For misses, queue time runs from bridge submission to actual pipe dispatch. Service runs from dispatch through native work, IPC, Qt image assembly and GUI response delivery. For an already running prefetch, count only its remaining time. Report response to paint separately. Total elapsed also includes preparation in the GUI. The independently calculated percentiles need not add up. Submitted counts include duplicates and superseded work. Dispatch counts include only jobs actually sent.
* A 10 ms timer measures GUI heartbeat gaps. Any gap over 100 ms fails the run. Sample summed process-tree RSS every 100 ms. Sampling can miss peaks and count shared memory twice. Check the eight-entry and 48 MiB display image budgets, including viewport tiles, and the 36-entry thumbnail bound after responses and at measured paints. Text metadata and Qt object overhead are outside the image budget.

## Measurement control

Historical [existing-window figures](STARTUP.md) used repeated `QTest.qWait(3)` polling to wait for paints. This method affects measured latency. The new default runs the Qt event loop until paint. An optional `--poll` switch recreates the former wait for diagnosis. On unchanged 119abd2, 12 requests per phase, these two modes produced identical pixels and word data at all 105 checked frames.

| Fast workload | Poll median ms | Event loop median ms | Poll service median ms | Event loop service median ms |
|---|---:|---:|---:|---:|
| Forward | 30.54 | 4.47 | 23.29 | 2.93 |
| Reverse | 26.43 | 3.98 | 24.96 | 2.87 |
| Random | 44.16 | 4.20 | 41.82 | 2.90 |

The largest difference was between dispatch and delivery to the GUI. Its cause within that interval remains unresolved. This difference cannot be credited to the application. The controls are in `run-i69cloc4` and `run-5t5x6ok9`. Use the same wait strategy on both sides of any comparison.

## Matched navigation results, 28 December 2026

Three fresh launches per source tree with 20 requests per phase, event-loop mode and 120 ms dwell. Pool the 60 individual observations for each phase and calculate median / nearest-rank p95. The candidate is a development snapshot of c865189 plus the navigation, tile and bookmark work. All three retained candidate reports have the same SHA-256 prefixes across the measured modules.

| Source | Local run directories |
|---|---|
| 119abd2 archive | `run-yb9_11y3`, `run-bo5zgoc2`, `run-ak94fvxa` |
| Candidate | `run-a1f56rp6`, `run-g6n9pnx6`, `run-avw16t6u` |

Candidate source prefixes are `d03040` for window, `bedb75` for view, `7ca08b` for bridge, `c26031` for navigation, `5ee44f` for worker and `57b896` for engine. The run order was reference, candidate, candidate, reference, reference, candidate. Three source files changed during the first candidate run (`run-l9bxi2bm`), so it was excluded and a fresh run appended. Other development activity on the machine makes small timing differences uncertain. Repeat after integration on the exact release build.

| Workload | Reference ms | Candidate ms | Reference hits | Candidate hits |
|---|---:|---:|---:|---:|
| Fast forward | 4.342 / 5.574 | 3.396 / 4.737 | 0 | 0 |
| Fast reverse | 3.962 / 5.430 | 3.432 / 5.286 | 0 | 0 |
| Fast random | 3.955 / 6.511 | 3.549 / 5.775 | 0 | 0 |
| Paced forward | 4.307 / 6.155 | 1.318 / 1.627 | 0 | 57 |
| Paced reverse | 4.513 / 5.719 | 1.345 / 3.330 | 0 | 57 |
| Paced random | 4.309 / 6.808 | 4.470 / 8.051 | 0 | 0 |
| Four-request burst | 3.758 / 9.175 | 3.428 / 4.972 | 0 | 0 |
| Two-page bounce | 0.915 / 1.539 | 0.860 / 1.068 | 57 | 57 |

The candidate served 95% of paced sequential requests immediately. Median paint latency fell by about 69% forward and 70% in reverse. Fast navigation usually reached the next page before the neighbour timer fired. It gained time mainly by avoiding queued thumbnail work. **Paced random navigation regressed** by 0.161 ms at the median and 1.243 ms at p95. The largest increase was in response service. No consistent improvement for this workload has been established. Actual long-document photography, scans and architectural drawings will require separate measurements.

### Miss timing and actual work

Values are medians in milliseconds for misses only. The paced forward and reverse candidate service medians and both bounce service medians have just three observations each. Dispatch counts are totals across three runs, in the order foreground / prefetch / thumbnail. The default 816 × 1056 image required no detail tiles.

| Workload | Queue before → after | Service before → after | Dispatches before | Dispatches after |
|---|---:|---:|---:|---:|
| Fast forward | 0.782 → 0.049 | 2.821 → 2.753 | 60 / 0 / 60 | 60 / 3 / 18 |
| Fast reverse | 0.577 → 0.051 | 2.733 → 2.748 | 60 / 0 / 48 | 60 / 3 / 18 |
| Fast random | 0.557 → 0.057 | 2.662 → 2.830 | 60 / 0 / 171 | 60 / 0 / 18 |
| Paced forward | 0.056 → 0.083 | 3.265 → 4.272 | 60 / 0 / 60 | 3 / 60 / 60 |
| Paced reverse | 0.053 → 0.085 | 3.423 → 3.204 | 60 / 0 / 48 | 3 / 60 / 48 |
| Paced random | 0.051 → 0.080 | 3.279 → 3.537 | 60 / 0 / 660 | 60 / 3 / 360 |
| Burst | 0.548 → 0.057 | 2.553 → 2.750 | 63 / 0 / 171 | 60 / 3 / 18 |
| Bounce | 0.056 → 0.080 | 2.954 → 2.850 | 3 / 0 / 3 | 3 / 3 / 3 |

An early candidate (`run-b_8amgr5`) sent 24 foreground renders for 12 burst targets and recorded a 5.829 ms median. Coalescing idle renders for one event-loop turn brought this down to 12 renders and 3.283 ms in the next quick trial (`run-3zio6gzy`). The larger matched run dispatched one render per final target from 240 calls. Timing from the first call of each burst fell from 4.077 / 9.497 to 3.707 / 5.323 ms. Delaying prefetch after a distant jump eliminated the repeated unused requests during paced random navigation. The three remaining speculative renders followed the final pause in each run.

### Resource use and correctness

| Metric | Reference | Candidate |
|---|---:|---:|
| Open to ready paint, median / p95 ms | 412.11 / 412.26 | 431.14 / 436.05 |
| Sampled peak tree RSS, median / p95 MiB | 204.15 / 204.27 | 201.40 / 202.41 |
| Largest observed display image cache, MiB | 19.72 | 19.72 |
| Largest 10 ms timer gap, ms | 24.44 | 25.30 |
| Timer gaps over 100 ms | 0 | 0 |

Open and RSS have three observations per side, so p95 is the maximum. Open was 19.03 ms slower at the median and stayed within the one-second large-page target on this fixture. All 507 candidate paint records matched the reference order, RGB hashes and complete word lists. Input checksums were unchanged. No measured worker loaded Qt 6. This run covers default zoom and the simple text fixture only. Cold starts, high zoom tile fidelity, large byte counts, sustained scrolling and competitor comparisons need separate evidence.

## Follow-up on display scaling

A subsequent implementation intercepted every main-window event in Python to observe display scale changes. Fast forward, reverse and random medians climbed to about 4.8 ms in two additional 20-request trials (`run-ne4imcnu`, `run-_6te_u6d`). The delay appeared between dispatch and GUI receipt, despite no relevant change to normal page rendering.

To isolate the effect, two process-local diagnostic runs restored the inherited QMainWindow event handler around an unchanged control. Another installed an event filter that observed the scale event and let Qt handle events normally. Each used 12 requests per phase. These probes used 15 ms in their paced phases and are excluded from the 120 ms comparisons.

| Probe | Fast forward median ms | Fast reverse median ms | Fast random median ms |
|---|---:|---:|---:|
| Inherited handler, `run-43_q9eju` | 3.54 | 3.64 | 3.82 |
| Python handler, `run-uyiue17m` | 4.15 | 4.80 | 4.88 |
| Inherited handler, `run-ch6jui5x` | 3.50 | 3.45 | 3.70 |
| Event filter, `run-z7_529c0` | 3.46 | 3.47 | 3.52 |

The implementation now uses the event filter. The following verification includes the scale change, active-request deduplication and worker metadata limit. It uses 20 requests per phase and the default 120 ms dwell. Compare the additional archive run `run-5z01_07k` against the pooled event-filter runs `run-t_399_s6` and `run-7ph6k1xc`. Both updated runs had identical source checksums including `ce58c5` for window and `581b7f` for navigation. A preliminary run during edits, `run-2hpz9kz_`, was excluded.

| Workload | Archive median / p95 ms | Event filter median / p95 ms |
|---|---:|---:|
| Fast forward | 4.330 / 5.523 | 3.481 / 5.539 |
| Fast reverse | 4.150 / 5.350 | 3.544 / 6.121 |
| Fast random | 3.998 / 5.579 | 3.585 / 5.326 |
| Paced forward | 4.385 / 5.898 | 1.395 / 1.669 |
| Paced reverse | 4.360 / 10.595 | 1.397 / 2.363 |
| Paced random | 4.847 / 5.508 | 4.183 / 5.483 |
| Burst | 3.637 / 7.536 | 3.544 / 4.957 |
| Bounce | 0.987 / 1.344 | 0.867 / 1.184 |

All 338 candidate records matched the reference pixels and words. Paced sequential hits were 38 of 40 in each direction. Fast reverse p95 increased. Paced random performance varied across the two comparison series. Open took 425.25 and 419.28 ms versus 412.70 ms on the archive. Both candidates peaked at 201.43 MiB sampled tree RSS and 19.72 MiB image cache. The maximum heartbeat gap was 24.09 ms. Physical transitions between monitors at different scale factors remain unverified.
## 11.33 GB Reader wheel probe after ea83014

On the [survey fixture](DENSE_RESULTS.md), test repeated reverse turns both immediately and after 54 ms. The extra probe runs Qt's event loop until the selected page starts a ready paint and checks its marker, extracted title and navigation fields. Dispatch, worker response header, RGB read completion, signal delivery, callback and paint use one clock in the UI process. Each trial launches a new Reader. The experiment changes the prefetch timing for that process only.

```powershell
.venv/Scripts/python -W error -m benchmarks.dense_wheel FILE --turns 16 --dwell-ms 54
.venv/Scripts/python -W error -m benchmarks.dense_wheel FILE --turns 16 --dwell-ms 54 --eager
```

Repeat in reverse order with --idle-first. Add --reverse to the first pair for four-turn reversals. Median / nearest-rank p95 ms for input to paint start, Windows 11 22631, 60 Hz, 100%, warm filesystem. Both timed conditions begin with a long jump. The first wheel turn is unpredicted.

| Input | Samples per version | ea83014 | Eager experiment |
|---|---:|---:|---:|
| Immediate, same direction | 32 | 19.41 / 19.78 | 18.13 / 19.91 |
| 54 ms pause, same direction | 32 | 6.08 / 20.68 | 1.34 / 20.62 |
| Immediate, reversing | 16 | 0.86 / 18.95 | 0.89 / 18.99 |
| 54 ms pause, reversing | 16 | 0.96 / 20.66 | 1.32 / 20.63 |

In the baseline immediate run, median time to the reply header was 17.12 ms, RGB transfer took 1.23 ms and callback to first paint took 0.73 ms. At the 54 ms pace, 30 of 32 experimental page turns used cached frames against one in the baseline. Eager prediction slightly slowed repeated reversals. It merits a limited trial on adjacent turns with stale and off-direction work cancelled. Do not change thumbnail timing, open timing, high zoom or long jumps based on this probe.

Earlier QTest polling affected service time. Two runs of twelve immediate turns with 3 ms polling took median 63.92 and 64.52 ms, including 16.89 to 23.74 ms median RGB transfer. The event-loop version is closer to ordinary dispatch. Keep [the original observations](DENSE_RESULTS.md) for reproducibility and use the event loop for new comparisons. Neither measures completed display frames. See build/p05-wheel/trace-{1,2}.log, result-*.log and the corresponding trace.json files.

Queue design references include [SumatraPDF](https://github.com/sumatrapdfreader/sumatrapdf/blob/master/src/shared/RenderCache.cpp#L999-L1030), [PDF.js](https://github.com/mozilla/pdf.js/blob/master/web/pdf_rendering_queue.js#L96-L151) and [Okular](https://github.com/KDE/okular/blob/master/part/pageview.cpp#L4941-L4966). The experiment uses our existing one-page prediction with a different start time. A separate trial reused the native display list for both raster and word extraction. On the first 32 dense sheets twice, medians were 16.60 ms normally and 16.26 ms with reuse. Exact word lists and raster digests matched. Leave this path unchanged pending broader evidence.

## R03 consecutive page turns in the tabbed Reader

Windows 11 Pro 22631, 100%, 60 Hz, i9-12900KF, 64 GiB RAM, local NTFS, CPython 3.13.6. Warm filesystem. [Survey fixture](DENSE_RESULTS.md) regenerated with the same SHA-256 and 11,325,223,166 bytes. This is the source trial after 9217c55. The 5b6df7b binaries still use the previous scheduler.

A first trial predicted immediately after every wheel turn. At a 54 ms pause, 23 of 24 sheets were cached, but 27 thumbnail requests started. An unrelated jump 8 ms after a turn took 27.56 ms median against 20.71 ms. Waiting 18 ms moved the penalty to the 24 ms jump, now 30.29 ms versus 19.99 ms. See build/p05-wheel/adjacent-{idle,now,turn}.log.

The second trial requires two completed adjacent turns in the same direction with no other render or pause between them. A zero-delay Qt timer lets another input in the current event cycle supersede the request. Recheck tab, page key, revision, generation, device scale, search, work and display mode before dispatch. After the second turn, delay thumbnails until 96 ms of quiet. Preserve the 42 ms settle after a single step and the 210 ms additional hold after a distant jump. No extra worker or bitmap allowance. A matching foreground request can take over a running prediction. The scheduler cannot interrupt a native page already rendering.

```powershell
$pdf = 'build/fixtures/dense-odjfgdha/survey.pdf'
.venv/Scripts/python -m benchmarks.dense_wheel $pdf --turns 32 --dwell-ms 54 --turn-delay -1
.venv/Scripts/python -m benchmarks.dense_wheel $pdf --turns 32 --dwell-ms 54 --turn-delay 0
```

Use --idle-first to swap the two anchor sequences. Alternate pair order. Each invocation launches a new Workspace, reads the first page and jumps twice. The first turn after each jump counts. Check every target index, visible title, RGB centre, sidebar, page field and sampled cache. End the stopwatch at entry to a ready paint. The next input waits until this and the assertion checks finish, plus the specified pause. These are latency samples. Continuous motion, independent-rate input and actual display FPS require separate tests.

| Input after paint | Samples per condition | Idle only, median / p95 ms | Two consecutive, median / p95 ms |
|---|---:|---:|---:|
| Immediate | 128 | 19.22 / 20.41 | 18.10 / 19.36 |
| 54 ms | 128 | 6.09 / 7.82 | 1.30 / 7.10 |
| 8 ms | 24 | 19.30 / 19.74 | 10.26 / 19.52 |
| 16 ms | 24 | 19.36 / 20.12 | 3.23 / 20.83 |
| 32 ms | 24 | 19.60 / 21.09 | 1.15 / 19.45 |
| 110 ms | 24 | 1.23 / 1.58 | 1.27 / 1.99 |
| Reverse every 12, 54 ms | 24 | 3.68 / 9.79 | 1.37 / 6.46 |

In the 54 ms comparison, the change increased cache hits from 4 to 120 of 128 and reduced thumbnail requests from 8 to 2. From turn three onward the p95 fell from 7.56 to 3.78 ms. The immediate workload promoted 120 unfinished requests. Sampled page-cache high water was 16.88 MiB. The two processes individually peaked near 100 MiB and 314–315 MiB. The eight runs shared identical module hashes. See build/p05-wheel/adjacent-l1 through l8 logs and linked traces in order, with the new policy on l1, l4, l6 and l7. For the shorter series use 24 turns, adjust dwell and set --reverse --reverse-after 12 for the reversal. The 16, 32 and reversal controls used the earlier idle-only experiment with early prediction disabled.

Add `--jump-ms 8 16 24 32` to inject a distant uncached jump after a wheel input at each pause. Compare --jump-after 1 and --jump-after 2. After one turn, median 24 ms pause results were 19.49 and 19.82 ms. After two turns an unrelated jump at 8 ms still regressed from 19.31 to 27.10 ms, with median queue wait rising from 0.05 to 8.13 ms. At 16 ms it rose from 19.65 to 20.66 ms, and at 24 ms it changed from 19.67 to 19.54 ms. See adjacent-{bothidle,both,idlechain,chain2}.log. The scheduler trades a possible delay on a sudden change of destination for quicker sustained page turns. Retain the change in source. Native cancellation and a larger range of documents merit follow-up. Do not use the foreground edit cancellation flag to interrupt a display request.

All 17 turn checks passed including superseding jumps, disabled prediction in inactive tabs, same-event reversal, delayed timers after an edit or new scale and a prediction held beyond the thumbnail timer then promoted and superseded. A benign initial command-line error split a single PowerShell flag into characters. Reran the entire l1–l8 series with an argument array.
## Independent review and disjoint jumps

The prior jump trial inherited a previous turn streak on the first jump and reused some nearby pages after reversing. The 128-turn table is unaffected. Independent analysis of trace.json confirmed those medians, p95 values, hits and promotions. The final scheduler also expires a turn streak after 250 ms. An extra test verifies that reading a page and turning again still uses ordinary timing. A delayed prefetch test now intercepts the early timer before idle, switches tabs and rejects the late reply. All 18 cases passed in build/turn-focused.log.

Rechecked each jump with 24 turns per duration, a separate anchor, 11-page stride and every destination outside the hot cache. Use the prior command with --turns 24 --jump-ms 8 16 24 32 and --jump-after 1 or 2. Start the two-turn trials with --idle-first. See build/p05-wheel/adjacent-fresh1 through fresh4 logs. Each log points to the corresponding trace.

| Pause before unrelated jump | One turn, idle / new median ms | Two turns, idle / new median ms |
|---|---:|---:|
| 8 ms | 19.95 / 19.65 | 19.83 / 28.98 |
| 16 ms | 19.75 / 19.50 | 19.92 / 21.81 |
| 24 ms | 19.46 / 19.73 | 19.30 / 19.25 |
| 32 ms | 20.16 / 19.56 | 19.91 / 19.30 |

After one turn none of the 96 jumps found a running prediction. After two turns all 24 jumps at 8 ms encountered one. The new p95 was 30.83 ms at 8 ms against 20.80 ms. At 24 ms the p95 was 19.74 ms against 19.79 ms. During regular 54 ms turns, the new medians were 1.50 and 1.24 ms against 6.48 and 5.78 ms. All RGB, title and page checks passed. Treat the 8 ms reversal penalty as an open issue.
## Repeated jumps and resumed reading

29 December on the same Windows 11 development PC and 11,325,223,166-byte generated P05 survey. Compared source trees from 0ab7a9d under build/rapid-jumps-r03. Each test uses real window and worker processes with synthetic wheel events and distant jumps. Each run checks sampled RGB, page number, title and state. The timings below describe input through observed paint. They include software and observer latency. They are not physical display timings. Worker peak working sets remained near 315 MiB. High water for the page cache was 17,694,720 bytes.

After a jump collides with an active guess, a first variant immediately withheld the next second-turn prediction. Repeated 8 ms jump medians fell from 28.51 and 28.47 ms to 20.20 and 20.50 ms. However, with alternate short and longer reading runs at 54 ms intervals, the third turn lost all 24 cache hits. Its median rose from 1.6 to 20.5 ms. This variant was rejected. See desktop1.log and desktop2.log.

The revised strategy waits for two consecutive missed predictions at the same turn count. Skip only the corresponding prediction in the next uninterrupted run. Retry when idle, resume normal prediction on the next turn and expire history when an idle period intervenes. Only an uncached jump interrupting an in-flight guess or following a skipped guess provides evidence. Document epochs and render generations prevent carrying an old decision into unrelated work. The first two interruptions still wait. If the user changes pattern immediately after two such runs, a useful prediction can still be lost.

Run .venv/Scripts/python -B -m benchmarks.dense_wheel <P05 survey> --turns 24 --dwell-ms 54 --turn-delay 0 --jump-after 2 --jump-ms 8 16 24 32. The revised version ran first and last around two baseline runs. One setup observation precedes 23 additional jumps per duration. Median / p95 of those additional jumps in ms. See desktop3.log and the four trace.json files it identifies.

| Pause | Previous 1 | Previous 2 | Revised 1 | Revised 2 |
|---|---:|---:|---:|---:|
| 8 ms | 28.49 / 30.61 | 28.63 / 29.57 | 20.60 / 26.01 | 20.47 / 30.53 |
| 16 ms | 22.80 / 24.22 | 22.88 / 26.06 | 20.68 / 22.56 | 19.88 / 23.27 |
| 24 ms | 20.17 / 20.96 | 21.15 / 21.86 | 20.31 / 20.86 | 19.62 / 20.44 |
| 32 ms | 19.63 / 20.59 | 20.32 / 21.79 | 20.27 / 21.20 | 20.89 / 27.71 |

At 8 ms the count of interrupted preloads changed from 24/24 to 2/24 in each comparison. Median worker queue times fell from 8.80 and 8.86 ms to 0.07 and 0.07 ms across all jumps. The worst revised 8 ms sample took 38.49 ms. Tail latency remains inconsistent and 32 ms performance did not improve. Immediate sequential medians were 18.42 and 18.05 ms previously, now 17.98 and 17.92 ms. At 54 ms they were 1.69 and 1.65 ms previously, now 1.70 and 1.67 ms.

Replace --jump-ms 8 16 24 32 with --continue-ms 8 24 54 for the alternating test. Before every other jump, take four more turns at that cadence. All jumps follow the last turn by 8 ms. See desktop4.log from the staged variant and the three continuing-turn cohorts. Previous / revised median for turn three was 10.1 / 10.2 ms at 8 ms with all 24 in-flight promotions in each arm. At 24 and 54 ms, all 24 hits remained in each arm with medians 1.4 / 1.6 and 1.6 / 1.7 ms respectively. The 54 ms p95 rose from 3.5 to 7.8 ms. Keep monitoring tails on other systems and documents.
### Continuing after two matching jumps

An independent reviewer pointed out that alternating two and six turns never teaches the scheduler to defer. Use --jump-after 2 --short-runs 2 --continue-ms 8 24 54 to run two short sequences followed by one longer one. See desktop5.log under build/rapid-jumps-r03. Each variant ran twice, in opposite order with 24 jumps per cadence per run and 16 third-turn samples in total per cadence. Median / nearest rank p95 in ms for the third turn, across both runs. With 16 samples p95 equals the maximum.

| Pause | Previous policy | Withhold until idle | Retry at 22 ms |
|---|---:|---:|---:|
| 8 ms | 9.8 / 11.4 | 20.3 / 26.6 | 20.6 / 26.7 |
| 24 ms | 1.4 / 1.7 | 20.5 / 21.2 | 16.2 / 18.2 |
| 54 ms | 1.7 / 5.7 | 20.1 / 31.4 | 1.7 / 2.1 |

Use the 22 ms retry on the existing timer. It yielded 16/16 cache hits when reading resumed at 54 ms, 16/16 promoted pending requests at 24 ms, and no hits or promotions at 8 ms. It helps repeated short jumps and retains a fast third turn at 54 ms. The transition at 8 or 24 ms remains slower than the old strategy. No claim of a general latency win. A generation check also prevents a stale guess for another page from training a new pattern. Future tuning should target long tails and validate the behaviour in a broader mix of real workflows.
### Retry comparison on the same survey

The final trial compared the policy with a 22 ms retry and a generation-specific prediction check against the 0ab7a9d baseline. See desktop6.log. Same setup and subsequent observations as desktop3.

| Pause | Previous 1 | Previous 2 | Retry 1 | Retry 2 |
|---|---:|---:|---:|---:|
| 8 ms | 29.16 / 34.77 | 28.59 / 31.09 | 19.48 / 27.49 | 19.51 / 24.34 |
| 16 ms | 22.81 / 24.48 | 20.88 / 22.45 | 19.62 / 20.89 | 19.47 / 20.85 |
| 24 ms | 20.41 / 21.72 | 19.96 / 23.24 | 20.18 / 20.96 | 19.41 / 21.25 |
| 32 ms | 20.13 / 24.66 | 19.75 / 21.60 | 20.27 / 21.62 | 20.52 / 25.41 |

The 8 ms queue medians were 8.803 and 8.335 ms previously against 0.053 and 0.051 ms. Both 8 ms runs saw 24/24 interrupted predictions previously against 2/24 now. Immediate sequential medians were 18.14 and 18.61 ms compared with 18.44 and 18.20 ms. Idle-turn medians were 1.70 and 1.41 ms compared with 1.26 and 1.61 ms. No improvement claimed on ordinary turns.
On the integrated source, .venv/Scripts/python -B -W error -m pytest -q tests/test_rapid_jumps.py tests/test_turn_prediction.py tests/test_navigation_review.py tests/translation/ --tb=short passed all 222 tests in 41.53 s on the Windows desktop. See build/rapid-jumps-r03/integrated-22ms.log. The ordinary survey trial in build/p05-wheel/run-sievapps matched the checks and reached 20.00 / 27.74 ms on subsequent jumps at 8 ms with 2/24 interrupted predictions. The mixed --short-runs 2 trial in run-wdpbcgf_ passed with third-turn medians across all eight resumptions of 20.56, 16.11 and 1.58 ms at the three delays. Peak working sets measured across both runs were 103.39 MiB for the GUI and 314.74 MiB for the worker, and the page cache peaked at 16.875 MiB.
## Zoom controls

29 December 2026. In Reader or Editor, click the current percentage or focus it and press Space. Choose 25% through 500%, **Fit page** (Ctrl+0), **Fit width** (Ctrl+Shift+2) or **Zoom to selection** (Ctrl+4). Ctrl+1 returns to 100% (96 logical pixels per inch, before Windows scaling). These are one-time fits to the current sheet. Changing pages retains the scale. Width reserves space for the scrollbar. A selection must contain words on one page and copying must be permitted. Zoom is limited to 500%, and near a sheet edge the viewport can constrain centring.

We adopted the actual-size and selection shortcuts from [SumatraPDF’s Zoom menu](https://www.sumatrapdfreader.org/docs/Keyboard-shortcuts) (checked 29 December, selection documented for 3.7+). Our existing Ctrl+2 switches between single and continuous layouts. Fit commands wait for page geometry. Numeric presets stay keyboard accessible during rendering. Selection bounds use the rotated page coordinates common to both layouts. A deferred adjustment after scrollbar layout rechecks the page, generation, viewport and scroll position to avoid moving a reader who already scrolled.
