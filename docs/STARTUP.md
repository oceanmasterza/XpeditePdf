# Reader startup and page transport

For a branded Windows build, use `python -B -m tests.private_desktop --reader-startup REV` with its Git revision. Run alone after other native jobs have exited. The benchmark checks the release hashes, uses a disposable application profile and measures ten fresh launches per case after warmup on a hidden desktop. It does not measure physical display or cold boot latency.


Measured on 28 December 2026. Source builds on Windows 11 x64 build 22631, i9-12900KF, 64 GiB RAM, CPython 3.13, PySide6 6.11.3 and MuPDF 1.28.2. The remote display reported 32 Hz and 100% scaling. These are warm filesystem measurements during concurrent development on the 7d42e70 working tree. The launch probe stores hashes of the relevant source files. Other UI and engine changes were in progress. Repeat on a quiet machine and the exact packaged revision before release.

## Process launch

Run `.venv/Scripts/python -m benchmarks.startup`. Optional flags include `--source-root PATH` for another checkout, `--bundle dist/XpeditePdf` for a built bundle and `--app Editor`. The probe launches a fresh process per sample, discards one warmup, tests five times and reports median / nearest-rank p95, which is the maximum at this sample size. It observes the app from another process. The document case passes the three-page colour fixture on the command line. It checks ownership, responsiveness, all three marker colours in a PrintWindow capture of the document area, original bytes and normal process-tree shutdown. Poll and capture latency are included. This measures a captured window, without measuring display presentation.

| Source Reader | Before | After |
|---|---:|---:|
| Empty window responsive, ms | 282.07 / 313.53 | 266.90 / 307.84 |
| Empty window working set, MiB | 66.62 / 66.97 | 64.91 / 65.25 |
| With PDF, responsive, ms | 309.08 / 314.41 | 303.91 / 317.59 |
| With PDF, first verified frame, ms | 540.67 / 545.76 | 428.49 / 450.44 |
| With PDF, tree working set, MiB | 121.65 / 122.14 | 120.49 / 120.67 |
| With PDF, cumulative tree CPU, ms | 156.25 / 359.38 | 187.50 / 265.62 |

An explicit file launch now starts the single isolated document process while the GUI imports Qt. The worker waits for the original open message. The launcher closes it even on UI startup failure. Empty windows still create no child. Median time through verified document pixels fell 112.18 ms, or 20.7%. A run with this overlap alone recorded 431.71 / 445.78 ms. CPU time varies and the measured median increased. The 100 ms warm launch and 50 MB memory budgets remain open.

The working set is summed RSS at 750 ms after verification, excluding the venv redirector. Shared pages may count twice. An extra `--case document --idle 30 --samples 1` run recorded 120.28 MiB and zero CPU growth at counter resolution over 30 seconds after a 250 ms settle. Raw JSON and first measured captures are local under `build/startup/`, in `run-vw57nwnu`, `run-pre8jxhj`, `run-vgq6at4y` and `run-0q5dtxc9`.

One instrumented source run started at 16.4 MiB with psutil. QtCore and Shiboken took about 79 ms and reached 26.9 MiB. QtGui and QtWidgets raised this to 31.7 MiB. The window module reached 35.6 MiB, QApplication 44.1 MiB, constructing the window 56.6 MiB, showing it 62.5 MiB and processing initial events 66.8 MiB. Showing the native window took another 70 ms. Further work needs measurements of the actual Qt controls, fonts and backing store.

## Raster transfer

Run `.venv/Scripts/python -m benchmarks.transport`. This exercises the actual spawned worker, serial pipe, receiver thread and Qt event loop. Each zoom has one warmup and 20 uncached render requests on page 1 of the generated 100-page text fixture. Times include native page rendering, text and IPC through the image callback. Each sample checks the page ID and hashes the RGB rows outside the timed section. Pixel dimensions and SHA-256 values matched across the two runs. Process peaks are cumulative Windows working set high-water marks through each case. The two peaks need not coincide.

| RGB pixels | Before median / p95 ms | After median / p95 ms | Receiver peak before → after MiB | Worker peak before → after MiB |
|---|---:|---:|---:|---:|
| 816 × 1056 | 3.103 / 3.294 | 2.740 / 2.923 | 47.09 → 43.65 | 53.33 → 50.71 |
| 1836 × 2376 | 13.939 / 15.831 | 10.139 / 11.074 | 77.15 → 53.64 | 73.38 → 60.75 |
| 3046 × 3941 | 37.966 / 53.359 | 32.177 / 43.987 | 142.75 → 77.05 | 117.10 → 82.61 |

The worker retains the native pixmap while synchronously sending complete RGB rows in messages of at most 2 MiB. The receiver validates dimensions, the 40 MiB total bound and each exact strip length, then fills one Qt-owned image, zeroing scan-line padding. Truncated frames disconnect. Screen, thumbnail and print share this path. Local samples are in `build/startup/ipc-u5mk0rw3` and `build/startup/ipc-qcv_am7i`. See [Pixmap buffer lifetime](https://pymupdf.readthedocs.io/en/latest/classes/pixmap.html), [Qt image storage](https://doc.qt.io/qt-6/qimage.html), [Python multiprocessing connections and spawn](https://docs.python.org/3.13/library/multiprocessing.html) and [PyInstaller multiprocessing startup](https://pyinstaller.org/en/stable/common-issues-and-pitfalls.html).

## Existing-window workload

Use `.venv/Scripts/python -m benchmarks.desktop build/fixtures/large-glo4gadm/pages-100000.pdf` with the local output path from [the large-file generator](LARGE_RESULTS.md). On Windows, spawning reimports the main module. The old benchmark accidentally loaded Qt, QtTest and psutil in its child. Instrumentation now loads in the GUI only. The reduction from historical figures around 230 MiB to around 207 MiB is mainly a measurement correction. It cannot be credited as an application improvement.

Five paired trials alternated order against the archived 21c270d source using the same absolute 21,362,462-byte PDF. To prevent the legacy harness reimport, the reference ran via `python -c "from benchmarks.desktop import main;main()" PATH` from that checkout. The GUI is already open. This path includes starting the child on demand and ends each navigation at ready paint start. RSS samples are spaced 100 ms apart. See `build/startup/desktop-wlb77umv/`.

| Metric | Reference median / p95 | Working tree median / p95 |
|---|---:|---:|
| First paint start, ms | 474.44 / 575.91 | 504.43 / 518.83 |
| Jump to final page, ms | 43.42 / 87.68 | 59.25 / 74.91 |
| Find ID100000, ms | 4321.82 / 4445.52 | 4260.55 / 4662.66 |
| Sampled peak tree working set, MiB | 206.48 / 208.18 | 207.11 / 209.07 |

First paint and jump medians regressed in these runs. The longest previous-page request rose from 115.14 to 171.12 ms. Timer gaps peaked at 27.97 and 26.66 ms respectively, with none above 100 ms. The launch overlap helps an explicit file launch only. This workload still needs profiling on varied documents and local displays.

## Rejected page tree optimisation

`.venv/Scripts/python -m benchmarks.page_tree` runs an isolated diagnostic with newly generated fixtures. Normal app lookup remains unchanged. Each row below is a single engine pass including 20 seeded jumps, native RGB rendering at 4/3 scale and one search through the final page. File opening is separate. Each mode uses a fresh session, validates the page IDs and verifies the input checksum. “First” disables the page map for page 1 only. “Browse” leaves it off until search. Local output is in `build/fixtures/tree-gasfesix`.

| Pages | Mode | First ms | Last ms | Random median / p95 ms | Search ms |
|---:|---|---:|---:|---:|---:|
| 100 | Default | 4.00 | 0.79 | 0.71 / 0.76 | 3.13 |
| 100 | First | 3.00 | 1.06 | 0.69 / 0.73 | 3.36 |
| 100 | Browse | 2.95 | 0.91 | 0.69 / 0.73 | 3.46 |
| 10,000 | Default | 24.77 | 0.76 | 0.70 / 0.77 | 299.35 |
| 10,000 | First | 3.04 | 22.29 | 0.69 / 0.77 | 291.26 |
| 10,000 | Browse | 3.15 | 2.08 | 0.81 / 0.97 | 310.72 |
| 100,000 | Default | 218.97 | 0.83 | 0.70 / 0.84 | 2877.27 |
| 100,000 | First | 3.19 | 227.62 | 0.73 / 0.86 | 2868.35 |
| 100,000 | Browse | 3.27 | 13.08 | 0.89 / 0.98 | 3111.67 |

Deferring map construction to the first jump transfers most of the wait to that jump. Deferring it through browsing risks a more serious correctness issue. The [MuPDF page lookup implementation](https://github.com/ArtifexSoftware/mupdf/blob/1.28.0/source/pdf/pdf-page.c) can skip a subtree using its declared count while the full map visits the leaves. In the diagnostic, a child that declares 99 pages and contains 100 passes the initial repair flag check. Page 100 resolved to object 304 without the map and object 302 after restoring it. A viewer changing modes before editing could target a different page. Keep one consistent mode for display, printing and document operations.
## Delayed toolbar icons and Qt pixmap reuse

Source trial after 9217c55 on the local 60 Hz Windows 11 desktop. Reader uses Qt's bounded QPixmapCache keyed by icon, size and colour. Hidden buttons wait until their first display before rendering their SVG. Theme changes reset visible icons and record ink for hidden controls. Avoid applying an identical stylesheet when switching modes. The 3× icon rasters remain available to their QIcon after cache eviction. An independent review found all 30 distinct toolbar glyphs in the bundle.

Run `python -m benchmarks.startup --app Reader --samples 5 --idle 0.25`. Use --source-root build/repro-5b6df7b for the comparison. Sequence old, new, new, old. Each sequence discards its first empty and document run. Ten observations per cell, warm filesystem. The source candidate includes the new navigation timer, with no prior page turns. The results include interpreter and virtual environment launch overhead. See build/icons-{old,new,new2,old2}.log and build/startup/run-{zs_uwfi3,ym68ehpa,ou8nruxc,f3g5w4ts}.

| Source | Response ms median / p95 | Captured frame ms median / p95 | Working set MiB median / p95 |
|---|---:|---:|---:|
| Empty before | 230.22 / 256.26 | 296.63 / 332.97 | 68.53 / 68.76 |
| Empty after | 222.76 / 237.78 | 284.83 / 297.17 | 67.63 / 67.93 |
| Three pages before | 265.70 / 275.98 | 324.32 / 344.50 | 127.77 / 128.10 |
| Three pages after | 258.00 / 279.64 | 319.07 / 349.37 | 126.12 / 126.28 |

Pillow found no changed pixels comparing both new 1,200 × 850 screenshots per state to the first baseline. Median response and memory improved modestly. Document p95 rose slightly. Both Reader budgets remain open. Launch timings include polling and scheduling. These measurements do not prove an equal improvement in the packaged applications.
## Avoiding unnecessary GUI work

29 December 2026, Windows 11 Pro 22631 on the same development host. Investigated the loaded and empty Reader after fb3a472. The cases below used warm files, one discarded warmup, six timed launches per treatment, 250 ms to settle and 650 ms idle. Each entry is median / nearest-rank p95, which is the maximum for six samples. These are engineering trials with ordinary scheduler noise. Separate source and packaged comparisons. Verify again on the next complete build.

### Where memory goes

Use `python -m benchmarks.startup --bundle dist/XpeditePdf --samples 5 --idle 1 --working-set`. The observer checks the process tree for the synthetic launch and attributes resident pages after timing. [QueryWorkingSet](https://learn.microsoft.com/en-us/windows/win32/api/psapi/nf-psapi-queryworkingset) flags and [VirtualQueryEx](https://learn.microsoft.com/en-us/windows/win32/api/memoryapi/nf-memoryapi-virtualqueryex) give a snapshot. Regions can change. Shareable pages are not necessarily shared. Keep summed RSS as the budget metric. The observer does not reduce the working set.

One empty ec8dc63 observation had 69.57 MiB of resident pages. Private allocations contributed 26.89 MiB, mapped regions 8.89 MiB and executable images 33.79 MiB. Qt and Qt Python bindings contributed 15.34 MiB of these images. The three-page UI used 77.64 MiB and the worker 57.72 MiB. See build/start-investigation/paired-16a_ip1c and the integrated observer check in build/startup/run-2ww38q73.

### Packaged worker dispatch

[PyInstaller runtime hooks](https://pyinstaller.org/en/stable/when-things-go-wrong.html#changing-runtime-behavior) run before the application entry point. Its [Qt hook](https://github.com/pyinstaller/pyinstaller/blob/v6.22.3/PyInstaller/hooks/rthooks/pyi_rth_pyside6.py) creates a Qt configuration even in the worker. Previously the worker reached multiprocessing after the Qt import. The new [Windows hook](../packaging/worker_bootstrap.py) uses the standard library [frozen spawn entry](https://github.com/python/cpython/blob/v3.13.6/Lib/multiprocessing/spawn.py#L57-L123) on the Windows child argument. Both app entry points retain [PyInstaller freeze support](https://pyinstaller.org/en/stable/common-issues-and-pitfalls.html#multi-processing). No extra interpreter or persistent background process.

| Three-page Reader | Window responsive, ms | Verified pixels, ms | Working set, MiB |
|---|---:|---:|---:|
| fb3a472 | 207.05 / 216.41 | 336.89 / 351.71 | 135.67 / 136.23 |
| Early worker dispatch | 211.36 / 214.66 | 265.97 / 277.98 | 127.91 / 128.25 |

Alternating pairs in build/start-investigation/paired-e_4793ed. The captured example hashes matched. All six baseline workers had Qt images resident and all six experimental workers had none attributed to Qt. The median worker alone fell from 57.90 to 50.17 MiB. The window response median worsened 4.31 ms while document frame time fell 70.92 ms. These metrics include external polling and capture. They do not isolate document-open time. P01 and P04 remain misses.

The new hook runs before PyInstaller's inspect, pkgutil, PySide6 and multiprocessing overrides. The parent still runs all of them. No document dependency currently needs PYZ module enumeration, Qt, or the source path inspection patch in the worker. Recheck after package or Python changes. The frozen smoke check requires the pinned MuPDF DLL and rejects Qt in the worker.

### Native windows running Python source

Style the window once after adding the tab. This avoids applying the full style before two reparentings. A separate experiment dispatched the first single-document open before showing the window. No timers or placeholder controls were added. Compared in alternating forward/reverse order. See build/start-investigation/paired-gy9raimy and source-group.log.

| Source treatment | Empty responsive, ms | Empty frame, ms | Document responsive, ms | Document frame, ms |
|---|---:|---:|---:|---:|
| Original | 221.31 / 229.11 | 288.67 / 290.64 | 260.61 / 274.56 | 328.58 / 345.56 |
| Style after tab insertion | 216.31 / 221.57 | 273.54 / 287.15 | 257.57 / 274.96 | 316.65 / 332.48 |
| Early file open | 220.62 / 250.19 | 288.96 / 311.96 | 262.31 / 285.43 | 331.50 / 346.34 |
| Both | 215.06 / 230.93 | 278.10 / 286.92 | 254.22 / 265.41 | 325.80 / 334.61 |

Kept only the styling change in the UI. It improved the median document frame by 11.93 ms and changed empty memory from 67.54 to 67.75 MiB. Empty frame SHA-256 values all matched. The example document frames differed only in asynchronous thumbnail content in the left sidebar. The offscreen trial under build/start-investigation/languages/late matched all 24 captures across light, dark, tab and close states at 100% and 150%. The actual desktop regression checks included controls before show and the first theme switch in both apps. All 51 targeted cases passed in 21.91 s in build/new-startup-tests.log.
## Frozen Reader pre-GUI exit experiment

29 December 2026. [First paint and capture results](PERFORMANCE.md#earlier-document-worker-experiment) on e27bad4 justify testing earlier worker creation. Before promoting a hook change, preserve normal PyInstaller analysis of its imports, verify startup on a pinned hook list and inspect the environment inherited by OCR on the first and later tabs. The current trial spawns the first worker before PySide6 package initialisation, so the PATH received by the first worker can differ from later tabs. A lifecycle check alone cannot settle that issue.

A separate diagnostic build deliberately stopped before any window or document open. Staged under build/reader-ideas/lifecycle-r4piy0hx following lifecycle.md. The package verifier matched the expected bootstrap order, inputs and compiled application modules. Ran lifecycle.py --run lifecycle-r4piy0hx --allow-owned-abort from that test directory using .venv/Scripts/python -B. The harness held the exact process handles it created. In one launch the GUI process exited with SystemExit(73), the atexit callback observed a released worker slot, pipe and job. In the second the harness ended its own parent process abruptly with code 74. The hook did not report normal cleanup. Both child handles signalled exit with code zero. In each case exclusive file opens before and after succeeded, no recovery records appeared, and the source hash was unchanged. See build/reader-ideas/lifecycle-results-t2rravst and lifecycle-e27bad4.log. This only covers successful process creation with a private job on this host. Tests of missing job containment, plugin failure, OCR environment and recovery after real edits remain necessary.
## Analysed worker hook in development

29 December 2026. Source 2912732 adds the Reader hook to PyInstaller Analysis and checks build versions and every resolved script origin before ordering the Reader bootstrap, inspect, pkgutil, multiprocessing, primer, Qt and main scripts. The Editor keeps the stock order after its own bootstrap. The build checks both final CArchive lists. A private build in build/reader-ideas/review-jb8cdljz passed both checks. See build/trial-hook1.log. No startup optimisation is included in 5ba5c7e.

On Windows a frozen Reader file launch calls the patched freeze_support first. Reproduce the three environment values from PyInstaller 6.22.3 and PySide6 Essentials 6.11.3 while starting the child, then restore them even if startup fails. This includes the resolved PySide6 prefix, in addition to the extraction root. Transfer a waiting worker only at normal application launch. No PDF access occurs in the primer. If the child is already dead or private job containment was denied, close it without a discard request. Let the bridge create the normal worker on demand. An unclaimed worker has an exit handler. GUI startup owns the final cleanup after taking it. Empty windows, helpers, source and standalone Editor use the ordinary path. See [PyInstaller custom and automatic hooks](https://pyinstaller.org/en/stable/when-things-go-wrong.html#changing-runtime-behavior), [multiprocessing guidance](https://pyinstaller.org/en/stable/common-issues-and-pitfalls.html#multi-processing) and [exit-handler limitations](https://docs.python.org/3.13/library/atexit.html). Checked against installed package sources.

Tests test_reader_prime.py and test_hook_order.py cover 26 isolated worker cases plus four build cases. An independent test harness, tests.frozen_tab_ocr --bundle <checked bundle> --compare-environment, will exercise two generated ledger scans, both opening routes and OCR. Compare only the three relevant variables of the test's held child processes without storing their values. A successful OCR result with an unavailable comparison still leaves environment parity unverified. Checkpoint packaging, measured latency and deployment evidence remain necessary.
29 December. Packaged 0ab7a9d passed the two-tab test including equality of all three variables at the worker boundary. See build/tab-ocr-0ab7a9d.log and [test results](TEST_RESULTS.md). No system PATH or other environment values were recorded. OCR output was checked in each tab. This comparison does not inspect child Tesseract process environments.
## Lifecycle check with the 0ab7a9d hook

29 December. Built an isolated instrumented Reader with the archived source and verified both application archives and both hook orders. The private script retains the primer and observes it at its final call site before Qt. Ran .venv/Scripts/python.exe -B build/reader-ideas/lifecycle_current.py with --freeze lifecycle-bn8lknu3 then --verify lifecycle-bn8lknu3 and --run lifecycle-bn8lknu3 --allow-owned-abort. See build/reader-ideas/lifecycle-current-results-ptexwt0p. The two harness-owned Reader processes exited with 73 and 74. Only the normal shutdown ran the cleanup handler. Both identified workers exited with 0 within the four-second watchdog. The synthetic document allowed exclusive access before and after the test and its digest matched. No recovery directory appeared. These snapshots cannot exclude transient native reads, establish why the child exited, or exercise startup in a restricted parent job. The diagnostic was kept out of distribution and performance trials.
The final 0ab7a9d paired measurement was 194.00 ms for response and 264.09 ms for the first detected page. The previous 5ba5c7e was 194.43 and 266.31 ms in a separate trial. The apparent 2.22 ms frame difference is small compared with run-to-run variability. The larger gain seen with the private trial build has not been demonstrated on the production path. Before investing further, compare 0ab7a9d with its own delayed-worker variant in alternating order with the identical launch harness. [Paired results](COMPETITOR_MATRIX.md#paired-launch-on-0ab7a9d).
## Otherwise identical Reader builds

29 December, 0ab7a9d. The enablement comparison under build/startup-ab used the production Reader as A. B retained the worker hook and all imports in the analysis but omitted its final call. B SHA-256 70067a5ffc9073e5c00d1acad18d4b4d821d4d6da9a890dc7ebed9376c2e9515. Checked support files, bootloader except checksum, application modules, Editor, script order and every other CArchive member. Seven Python bytecode sidecars appeared during freezing and halted the first inventory check. Matched every byte against compilation of the archived inputs and checked the exact inventory again before launching.

From the repository root, run .venv/Scripts/python.exe -I -B build/startup-ab/reader_ab.py --verify stage-6vxeeoc0 then the same script with --run stage-6vxeeoc0 --desktop --case document --samples 10 --idle 1 and separately --case empty. Fresh private profiles on the same Windows 11 desktop. One discarded warm-up pair. Ten alternating pairs, one-second idle check, first-in-pair splits of five pairs each. A negative difference favours the release. Observers used the archived document comparison or empty startup harness. Precision is limited by capture and polling.

* Document, run-hptku7v2. Verified 22 launch records. Median / p95 first frame in ms for A was 273.84 / 288.36, for B 278.65 / 329.28. Median paired difference −12.83 ms. Seven of ten pairs favoured A. Medians of the differences with A first and B first were −15.45 and −6.23 ms. Response medians 200.99 and 200.76 ms, with five pairs favouring each. Idle working set medians 127.77 and 127.92 MiB.
* Empty window, run-8f9b37uc. Verified 22 launch records. First frame 248.24 / 262.54 and 249.57 / 265.16 ms. Median paired difference −1.82 ms, six of ten favouring A. The order-specific differences were +0.77 and −5.86 ms. Response medians 189.67 and 189.54 ms.

The production primer showed a modest first-page benefit in this trial. A few runs can shift the sign, particularly for response times. No proof of faster response, lower memory, consistent cold starts or successful early priming in every process. Keep the fallback and continue measuring on other hardware.
## Measuring the toolbar glyphs

29 December 2026. Following [SumatraPDF's toolbar](https://github.com/sumatrapdfreader/sumatrapdf/blob/3.5.2rel/src/Toolbar.cpp#L760-L789) and [icon handling](https://github.com/sumatrapdfreader/sumatrapdf/blob/3.5.2rel/src/SvgIcons.cpp#L286-L299), measured a pre-rendered set of our 26 initial Lucide icons against the current Qt SVG path. Independent offscreen trial in build/startup-review/icon_trial.py and result.json. Two warm-up pairs followed by 16 alternating pairs. Qt pixmap cache entries checked absent before each timed set. Median / p95 5.33 / 5.71 ms versus 1.17 / 1.38 ms, a median paired reduction of 4.17 ms. All 26 matched at 100%, 150%, 200% and 300% via QIcon. The PNGs use 25,011 bytes before packing. Loading a pack, importing modules and end-to-end timing were excluded. Keep the vector source and current implementation pending evidence from packaged startup. This isolated saving cannot close the launch gap.

### Thumbnail updates on an empty Reader

29 December 2026. The source probe build/startup-4d1cfb4/sidebar-resume.py compared 4f2cd5f with a zero-argument Qt slot forwarding thumbnail updates to the viewport. PySide exposed 41 QtWidgets names beginning with Q in the empty window versus 95 with the direct overloaded connection. Both reached 95 after loading document controls. Frame hashes matched at 100% and 150% across Reader, Editor, themes and thumbnail updates. The probe counted a real repaint before grabbing the updated thumbnail. One offscreen pair per scale, recorded in sidebar-resume.json. This demonstrates deferred type loading only. Packaged startup and steady memory impact remain unverified.
