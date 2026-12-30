# 10.55 GiB image PDF

28 December 2026, Windows 11 Pro x64 build 22631, Intel Core i9-12900KF, 64 GiB RAM, local NTFS, 60 Hz, scale 100%, CPython 3.13.6 and PyMuPDF 1.28.2. This checks large offsets, independent page content, input under load and a known last-page hit. It complements the [100,000-page document](PERFORMANCE.md) and the earlier [sparse file](LARGE_RESULTS.md).

## Reproduce

Use a local test volume with room for 11.33 GB plus at least 2 GiB spare. Run from the project root. Close unrelated workloads before collecting timings. A three-page control runs by default. The second command writes the full fixture once, exercises the engine and five visible Reader sessions, compares the entire source hash and removes the temporary PDF. JSON and log locations are printed. The file is synthetic. It contains no third-party documents.

```powershell
.venv/Scripts/python -W error -m benchmarks.dense_run
.venv/Scripts/python -W error -m benchmarks.dense_run --full --desktop 5
.venv/Scripts/python -m pytest -q -W error tests/test_dense.py tests/test_search_images.py tests/test_search_mcid.py
```

The measured session used the individual steps below on the same file. To reuse the fixture for a packaged check, create a fresh temporary directory under build/fixtures, use `benchmarks.dense.make_pdf(path)` and retain the returned SHA-256. Use `python -m benchmarks.dense_verify FILE`, `python -W error -m benchmarks.dense_run --measure FILE --full`, `python -W error -m benchmarks.dense_desktop FILE` and `python -m tests.frozen_ocr dist/PDFSuite --dense FILE`. Compare the entire hash afterwards and remove only the file you generated. The generator requires a new file name. Cancelled generation discards incomplete output.

## Data and independent checks

* Seed 20261228. There are 1,280 individually generated survey sheets. Each embeds a 1,536 × 1,920 RGB image at 192 dpi with an intensity map, transects and a distinct page colour, plus searchable text from Field report ID000001 to ID001280. Total length 11,325,223,166 bytes. FileStandardInfo allocation on NTFS 11,325,227,008 bytes. Generation including SHA-256 and flush took 25.86 s. SHA-256 `f810d982b72f946e5e5124dbe4af61271f2d6feec1880586ebf6d88fdb1d7a63`.
* Independent pypdf 7.4.2 strict parsing used a bounded file stream. It verified 3,844 offsets including the final xref at byte 11,325,180,741. Checked every page reference, operator sequence, label, image boundary and centre pixel. The first image offsets beyond 2, 4, 8 and 10 GiB were on sheets 244, 487, 972 and 1,215. All 1,280 markers were distinct. Controls included deliberate damage to labels and pixels.
* Poppler 26.11.0 rendered sheets 1, 244, 485, 486, 487, 641, 972, 1,215 and 1,280 with `pdftoppm -f N -l N -singlefile -r 72 -png FILE PREFIX`. All nine centre colours were one level below expected on each channel. An initial exact comparison failed. Reviewed sheet 1,215 visually and confirmed its ID, blue marker and graph. The local tool warned about missing Symbol and ArialUnicode display fonts. This document uses Helvetica-Bold. Poppler is an external test tool only.
* The pypdfium2 5.16.1 path-based reader counted 1,280 pages, returned exact labels and pixels on the first four samples and failed to load the other five, starting with page 487. Do not use it as the only independent reader for this case. No inference about other PDFium versions or complete desktop products.
* Source Reader exposed 1,280 matching pages in Windows UI Automation. Filtered to page 1,215, chose the result and confirmed the active page. The source hash was unchanged, no recovery record remained and Reader exited normally. See build/p05-source-reader.log.

## Engine results

Warm filesystem. One discarded session, then 20 open and raster sessions and three searches in fresh sessions per version. Baseline application 58b0557 and guarded image search in the subsequent source. Each measurement is median / nearest-rank p95. The engine runs were collected during other test work. Repeat in isolation before drawing machine-wide conclusions.

| Measurement | 58b0557 | Guarded image search |
|---|---:|---:|
| Open, ms | 0.98 / 1.17 | 0.97 / 1.21 |
| Open through first raster and words, ms | 25.16 / 25.59 | 24.50 / 25.60 |
| Last-page render, ms | 17.14 / 17.47 | 16.56 / 17.42 |
| Random-page render, ms | 17.07 / 17.44 | 16.88 / 17.72 |
| Find ID001280, ms | 8370.05 / 8520.92 | 82.14 / 86.96 |
| Peak working set through rendering, MiB | 116.59 | 117.75 |
| Peak including search, MiB | 324.11 | 117.75 |

Rendering checks include the exact centre colour at 96 dpi and the page identifier. Text search verifies one matching rectangle on the last page. This workload has one short line per page. It is particularly favourable to skipping image decoding. It does not predict performance on scans with thousands of OCR boxes or nested graphics.

## Reader desktop results

A single source run before the change and five separate source processes after, in isolated local profiles. From a visible window, measure to the start of a ready paint for the requested page. Check its page number, text and centre colour. Each run turns the wheel over eight page boundaries, navigates during a background search, cancels, returns to page one, searches for the last ID and returns to page one again. The final query benefits from the partial index left by cancellation. The new path had already scanned a median of 657 sheets before the navigation request, against nine before the change. The fresh-session engine measurement above avoids this difference.

| Measurement | 58b0557, single run | Guarded median / p95 |
|---|---:|---:|
| Open through first ready paint, ms | 318.53 | 280.61 / 331.05 |
| Jump to last, ms | 61.97 | 51.30 / 59.48 |
| Wheel page change, ms, 8 vs 40 samples | 49.11 / 61.70 | 56.52 / 102.86 |
| Jump to 641 during search, ms | 64.89 | 53.38 / 71.99 |
| Cancel, ms | 14.01 | 11.12 / 27.84 |
| Restart through visible last result, ms | 10087.43 | 98.71 / 217.16 |
| Return to first, ms | 0.99 | 1.05 / 1.07 |
| Peak sampled process tree, MiB | 407.56 | 367.02 / 367.18 |

The highest 10 ms heartbeat gap across the five later runs was 24.99 ms. No gap exceeded 100 ms. Wheel response exceeded 100 ms at p95 in this polling harness. The later [event-loop diagnostic](NAVIGATION.md) found a substantial polling effect. A responsive event loop does not prove 60 fps. Sampled combined working set sums the app and its children at 100 ms intervals. It can omit short peaks and double count shared pages. The worker also caches decoded images for page rendering. No cold-machine, sustained scrolling or competitor speed claim.

Raw logs in build/fixtures/dense-cp_oz4nw, build/dense-alternates.log and build/p05-desktop under run-nwxzfako, run-ry856e1m, run-8gwabqaf, run-yo690x9o, run-4zkp5hm2 and run-8an5_jii. No large PDF is stored in source or the sample ZIP.
## Packaged verification for ea83014

Windows UI Automation controlled the Reader executable in the portable folder and then in a temporary unregistered installation. Both found 1,280 matching pages, filtered the list to 1,215, jumped to that page, reported success, left the full file digest unchanged and exited cleanly. This verifies the large-byte requirement P05 for this fixture. It does not establish frame rate or support for editing 11 GB documents. See [release checks and hashes](TEST_RESULTS.md).
