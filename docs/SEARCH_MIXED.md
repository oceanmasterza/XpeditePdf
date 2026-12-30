# R05 · Search across mixed project documents

On 28 December 2026 a 98-page mixed dossier returned the same pages and rotated rectangles with the archived a5483f1 engine, the new engine and direct PyMuPDF search. The first search took **36.30 ms** on the new engine against 36.97 ms previously. An identical repeat took **5.33 ms**. The small difference between engine versions is within the variation seen in the native controls. The first indexed search was still slower than direct native search. Subsequent ASCII queries benefited from the index. The CJK query ran at approximately native speed.

## Reproduce

Run each command from the current checkout using the same virtual environment. The source-root option selects the engine while retaining the current fixture and benchmark code. The archived source lacks the new all-pages API.

```powershell
.venv/Scripts/python -W error -m benchmarks.search_mixed --source-root build/repro-a5483f1 --samples 10
.venv/Scripts/python -W error -m benchmarks.search_mixed --samples 10
.venv/Scripts/python -W error -m benchmarks.search_mixed --all-pages --samples 10
.venv/Scripts/python -W error -m pytest -q -W error --tb=short tests/test_search_mixed.py
```

The default five samples take about three seconds per command on this host. Each invocation creates an isolated temporary profile and PDF under `build/fixtures`, verifies the file hash before and after search and removes its temporary directory. JSON output includes individual timings, source and result hashes, index allocation and process peak working set. The ten-sample outputs were captured locally as `build/search-mixed-a5483f1.json`, `build/search-mixed-current.json` and `build/search-mixed-all.json`.

The 291,268-byte dossier has SHA-256 `f379ebf824b304412c38cd4b64595200e388559945ecdd2869f3281779bc4e2d`. Each of twelve work packages contains the two Riverwalk brief pages, the two Thermal inspection pages, a cropped 54-row maintenance invoice, a raster-only copy of the opening page, a multilingual note and a service slip. The last four sheets cycle through all quarter turns. A Cedar Junction drawing and rotated delivery receipt close the file. The generated sheets range from zero to 4,389 extracted characters. Thirty-seven sheets include non-ASCII text.

## Method

Windows 11 x64 build 22631, i9-12900KF, 64 GiB RAM, Python 3.13.6, PyMuPDF 1.28.2. The source SHA-256 prefixes for `core/engine.py` and `core/search.py` were `e1411128` and `870114d1` in a5483f1, then `2cd83f87` and `f6919570` in the development checkout based on `3704eb3`.

Each trial opens separate sessions for direct native search and the public engine. Their order alternates. Both first render page one at 96 dpi. The timed portion starts with the search call. The first query has an empty search index and warm file access. Further queries reuse the session. Tables show median / nearest-rank p95 in milliseconds over ten trials. At this sample size p95 is the maximum. Native times shown below come from the same process as the new engine. Native first-hit medians across the two comparison runs were 33.18 and 34.25 ms.

## First matching page

| Query in execution order | Expected, one-based | Native | a5483f1 | Development |
| --- | --- | ---: | ---: | ---: |
| hx-2026/731 | 98 | 34.25 / 36.08 | 36.97 / 38.18 | 36.30 / 39.60 |
| hx-2026/731 again | 98 | 29.84 / 32.41 | 5.24 / 5.60 | 5.33 / 5.70 |
| cj-01-g10 | 97 | 29.86 / 32.04 | 11.34 / 15.92 | 11.43 / 12.45 |
| archive-404/missing | Absent | 29.60 / 31.28 | 5.23 / 5.51 | 5.26 / 5.49 |
| CJ01G10 | Absent despite same compact key | 29.74 / 31.20 | 11.45 / 15.89 | 11.41 / 11.95 |
| BLOCK | 97, all 70 rectangles | 30.65 / 32.59 | 12.27 / 16.89 | 12.19 / 12.99 |
| 東京 | 98 | 29.55 / 31.08 | 29.35 / 35.72 | 29.33 / 32.40 |
| Invoice / batch 0000, backwards from 98 | 5 | 28.69 / 30.26 | 5.46 / 6.00 | 5.65 / 6.44 |

Every timed result matched both the known target and the full native result, including rectangle order after rotation. The result SHA-256 prefix was `a433ca960d5b` for both engines.

## All matching pages

Each expected list is derived from the generated sheet order, then compared with every native page search. One page appears once even if it contains many matches. The result SHA-256 prefix was `d9713a27b042`.

| Query in execution order | Pages | Native | Development |
| --- | ---: | ---: | ---: |
| October | 24 | 34.10 / 36.72 | 37.25 / 38.93 |
| October again | 24 | 29.97 / 33.03 | 13.42 / 14.42 |
| Cartridge, 648 hits | 12 | 34.35 / 37.46 | 17.68 / 20.24 |
| 設備 | 12 | 29.28 / 30.99 | 29.11 / 32.33 |
| CJ01G10 | 0 | 29.14 / 30.63 | 11.29 / 12.22 |
| ++ | 12 | 29.28 / 32.48 | 30.24 / 31.45 |
| trans- former, across a line break | 12 | 29.58 / 31.76 | 6.14 / 6.38 |
| 35.2 °C | 24 | 29.77 / 31.58 | 29.88 / 31.43 |
| HX-2026/731 | 1 | 29.48 / 31.48 | 5.23 / 5.62 |

## Coverage and limits

The index containers used 49,776 bytes in a5483f1 and 49,868 bytes in development, including the new block table. The Python measurement sums `getsizeof` for data, spans and blocks when available. Peak process working sets were 69.77, 69.67 and 69.82 MiB respectively for the three commands. Those peaks include fixture generation and native controls. The 98-page corpus is smaller than a full 128-page filter block. Use the [large-document benchmarks](PERFORMANCE.md) for block skipping and index growth.

Eight targeted tests passed in 1.44 s with warnings treated as errors. A separate native PDF handle checked a four-package variation, including short continuations, reverse search past an image-only page, decimal and date punctuation, two-line matches, 54-hit cropped invoices and accented and Chinese text on all four rotations. The tests check each continuation interval and the concatenated ascending page list. Native extraction remains the reference. The raster-only pages intentionally lack OCR. These measurements cover the engine and exclude desktop interaction, packaging, cold storage, external applications and field documents.
## UTF-8 filtering and page-list reuse

29 December 2026. Same machine, Python, binding, fixture SHA-256 and method as above. Used 10 samples for each of --source-root build/repro-55b0756 and current checkout after c56bab6, with and without --all-pages. Order was previous first-hit, new first-hit, new list, previous list. Search source hashes begin dcd716b4 and 4a752d09. See build/unicode-{prev,new}-{hit,all}.json. Both revisions matched all native highlights or page sets with identical result hashes. See [algorithm and review](FIND_PAGES.md#multilingual-filtering-and-repeated-page-lists).

| Synthetic 98-page workload | Previous median / p95 ms | New median / p95 ms |
|---|---:|---:|
| First search to last page | 37.93 / 40.11 | 38.68 / 40.72 |
| Repeat to last page | 5.66 / 6.44 | 0.205 / 0.215 |
| Changed query, no match | 5.56 / 5.78 | 0.048 / 0.051 |
| Search 東京 after initial index | 31.12 / 32.67 | 0.208 / 0.254 |
| First page list, October | 38.73 / 42.30 | 38.41 / 41.72 |
| Repeat October | 14.59 / 16.21 | 0.057 / 0.066 |
| Page list for 設備 | 30.93 / 32.67 | 0.90 / 0.97 |
| Punctuation-only page list | 30.69 / 32.12 | 30.61 / 33.41 |
| Page list for 35.2 °C | 30.62 / 32.88 | 4.98 / 5.23 |

The measured index containers on the page-list trial grew from 49,868 to 60,600 bytes. Process peak working sets were 69.75 and 70.02 MiB. A separate six-pair prototype trial on 129 multilingual sheets had a first 東京 query regression from 6.52 to 7.25 ms and repeat improvement from 5.18 to 0.10 ms. See build/search-review/README.md and memo.json. The 512-page repeated list took 0.26 ms after 17.25 ms previously. No first-query speed claim.

The separate 100,000-page test used python -B -W error -m benchmarks.search "Samples/100000 pages.pdf" --samples 3, then repeated with --source-root build/repro-55b0756. Original verified against 4c62ff57c7867b47b561552b56306ffc87d384bfe0925976613c3feaba092cc7. New first median/p95 2,120.46/2,144.13 ms versus 2,113.95/2,167.38 ms previously. The next lookup took 0.803/0.831 ms versus 0.883/0.886 ms. Absence check took 0.458/0.465 ms versus 0.489/0.490 ms. Both index sets used 2.64 MiB. See build/100k-unicode-{new,prev}.json. Three samples cannot establish a small performance difference.
## First-pass compact lookup trial

29 December, 0ab7a9d. Returned each page's freshly extracted key from the compact index insertion to avoid reading it back. The two staged trees under build/search-tune-r05 passed 71 checks each, 6,144 interleaved decisions, cancellation and resume, identical multilingual results and byte-for-byte index checks. On the 100,000-page file, median wall times shifted from 2,437 to 2,237 ms in the first four pairs on logical CPU 0, then from 2,262 to 2,280 ms in four more pairs on CPU 4. Median process CPU time over all eight was 2,125 ms for each implementation. Mixed page-list gains were inconsistent. See evidence.json, repeat.json and README.md in the trial folder for scheduling and contention caveats. Retain the existing implementation. Profile native extraction separately before more changes to compact lookup.

