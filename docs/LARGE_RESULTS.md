# Large PDF engine measurements

28 December 2026, source checkout based on `2b56f2b` with the engine and benchmark under development. The 100,000-page fixture took **233.285 ms** from starting a session to returning first-page RGB data, **1.235 ms** to jump from there to the last page and **3.013 s** to find the last identifier from the start. Peak working set reached **111.18 MiB**. These are warm, text-only engine results. Desktop launch, first visible paint, continuous scrolling, production scans, cold caches and competitor comparisons remain unverified here.

## Reproduce

From the project root in PowerShell, with the pinned virtual environment installed, run

```powershell
.venv/Scripts/python -m benchmarks.large --pages 1 100 1000 10000 100000 --sparse
```

Omit `--sparse` outside a local Windows NTFS volume. The default counts without `--pages` are 10,000 and 100,000. Use normal Python assertion settings. Each run prints an ignored `build/fixtures/large-*` folder containing generated PDFs and JSON with raw nanoseconds, memory measurements, diagnostics and SHA-256 hashes of the code used. The measured run used `build/fixtures/large-glo4gadm/`. The transient sparse PDF was removed immediately after testing. Keep sparse files out of archives and copy operations that might expand them.

## Measured results

Times in milliseconds, median / nearest-rank p95. **Open** includes opening, source lock, initial document checks and session construction. **First** includes Open plus page zero rasterisation and extraction of selectable word boxes. **Last** and **Random** measure a jump and render after the previous render. **Find** starts at page one and checks for exactly one hit on the last page.

| Pages | Logical bytes | Open | First | Last | Random | Find |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 692 | 0.623 / 0.694 | 2.194 / 2.888 | 1.136 / 1.285 | 1.125 / 1.389 | 0.175 / 0.267 |
| 100 | 20,411 | 0.567 / 0.632 | 2.341 / 2.558 | 1.137 / 1.194 | 1.152 / 1.335 | 3.298 / 3.357 |
| 1,000 | 204,536 | 0.618 / 0.736 | 4.331 / 4.598 | 1.148 / 1.222 | 1.151 / 1.240 | 29.277 / 30.155 |
| 10,000 | 2,087,249 | 1.337 / 1.411 | 24.648 / 25.243 | 1.199 / 1.302 | 1.183 / 1.265 | 292.568 / 316.723 |
| 100,000 | 21,362,462 | 6.883 / 8.141 | 233.285 / 242.230 | 1.235 / 1.334 | 1.228 / 1.335 | 3012.734 / 3082.545 |
| 100 sparse | 10,737,440,829 | 0.580 / 0.638 | 2.364 / 2.547 | 1.149 / 1.267 | 1.153 / 1.238 | 3.194 / 3.462 |

Process memory in MiB (1,048,576 bytes). Baseline is resident working set after imports. The two peak values are the Windows process high-water mark through the last rendering sample and through completion of search respectively. They include the Python runtime, PDF library and benchmark harness. Neither measures idle desktop memory.

| Pages | Baseline | Render peak | Overall peak |
|---:|---:|---:|---:|
| 1 | 47.83 | 54.90 | 54.91 |
| 100 | 47.86 | 55.05 | 55.05 |
| 1,000 | 47.89 | 55.49 | 55.68 |
| 10,000 | 47.68 | 58.89 | 58.90 |
| 100,000 | 47.59 | 94.34 | 111.18 |
| 100 sparse | 47.96 | 55.08 | 55.09 |

## Environment and method

- Windows 11 x64, OS build 22631, Intel Core i9-12900KF (16 cores, 24 logical processors), 64 GiB installed RAM, local NTFS. CPU rendering, no window or display presentation. Display refresh, UI freezes, idle intervals and frame times do not apply to this harness.
- CPython 3.13.6 x64, PyMuPDF 1.28.2 binary wheel, psutil 7.2.2. Separate local Python process for each fixture. File generation, process start, imports, interprocess transfer and GUI work excluded from timings. Other development work continued on the host.
- One untimed warm-up, then 20 sessions each rendering first, last and a pseudorandom page in sequence. The random generator uses seed 20261228. Each raster uses 96 dpi, 816 × 1056 RGB, no alpha. Checks include byte length, page identifier, expected count and absence of document repair. Warm-up also checks for non-white pixels. On one-page files each jump repeats the same page.
- Three more sessions per fixture, each rendering the first page before timing an unindexed full search for the final ID using `Session.find`. Progress goes to a no-op callback. Search p95 is the maximum of three runs and has low statistical confidence.
- Every ordinary test PDF contains unique synthetic text, one Helvetica line per 612 × 792 point page, in groups of up to 100 child pages per parent. All pages have distinct content streams. No private source inputs. PDFium via pypdfium2 5.16.1 independently checked page counts, exact first/middle/last identifiers and nonblank renders on all five ordinary fixtures in a separate follow-up run. The sparse fixture received engine validation only.
- The sparse file has ten inert 1 GiB zero-filled attachment streams expressed as holes. It uses a [PDF cross-reference stream](https://opensource.adobe.com/dc-acrobat-sdk-docs/pdfstandards/pdfreference1.5_v6.pdf#page=103) with eight-byte offsets. Its first page object starts at byte **10,737,421,128**. The NTFS allocation was **720,896 bytes**. The script checks volume support and [sparse marking](https://learn.microsoft.com/en-us/windows/win32/api/winioctl/ni-winioctl-fsctl_set_sparse), verifies a small hole and checks [allocated storage](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getcompressedfilesizew) after each seek. References accessed 28 December 2026.

The sparse result establishes that the engine can locate, render and search pages beyond 32-bit offsets in this layout. It provides no evidence of 10 GB sustained I/O, dense image processing, attachment extraction, saving such a document or adequate performance on another volume.

## Interpretation and next checks

At 100,000 pages, the interval between open and first render dominates the first-page measurement. A separate diagnostic timed six warm runs after one warm-up. Median first `session.doc[0]` lookup took 224.91 ms at 100,000 pages and 21.92 ms at 10,000. At 100,000 pages the median pixmap, word extraction, RGB copy and subsequent last-page lookup took 1.14, 0.17, 0.44 and 0.05 ms respectively. Inspect first-page lookup and page-tree mapping before optimising rasterisation.

Full search time and memory grow with page count. Measure cancellation latency during a final-page search through the actual desktop worker and compare indexed search against this baseline. Investigate working set before assuming the Reader's 50 MB idle target is achievable with the current process split. Keep P05 and P06 partial until the UI, responsiveness and recovery checks are recorded.

### Run identifiers

SHA-256 digests of the measured checkout's file bytes and the largest page-count inputs follow. These include the line endings in the working copy.

```text
c6f2014f85918f4eef3639ee551cb978081daf6598fd2d11b524770454d9eeaa  benchmarks/large.py
2da53a0b237118b5af9185e3be77bab78ee5720a01e7667d421279cc7949ec6a  core/engine.py
9c6c1d0b5dc3e4c3b866fccf5954b2013d0528ee190a58871af584398bb8a8c6  core/storage.py
5b93df43ce8cda78e2e679b09c3e3e42b97a371f5a13803610e5f100f4c59bdb  pages-10000.pdf
4c62ff57c7867b47b561552b56306ffc87d384bfe0925976613c3feaba092cc7  pages-100000.pdf
```
