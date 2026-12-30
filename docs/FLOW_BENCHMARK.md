# Continuous scrolling on 100,000 pages

**Partial M3 evidence, 28 December 2026.** The default trial showed the active page at a Qt paint callback for 360 of 360 wheel inputs. There were **no fully empty wheel viewport paints**. Some visible sheets were still loading at 58 of 532 viewport paint starts, mostly during fast reverse scrolling. All nine jumps went through an empty viewport paint before the requested page appeared. The 32 Hz remote display cannot establish 60 or 120 FPS presentation.

## Reproduce

Windows 11 x64 build 22631, Intel Core i9-12900KF, 64 GiB RAM, CPython 3.13.6, PySide6 6.11.3 and PyMuPDF 1.28.2. Source worktree after `3a60f21`. Fresh visible Reader per trial, Fusion, sidebar open, 1200 × 850 window, warm filesystem and default initial zoom. Use the generated 21,362,462-byte [letter-size text fixture](LARGE_RESULTS.md) with SHA-256 `4c62ff57c7867b47b561552b56306ffc87d384bfe0925976613c3feaba092cc7`.

```powershell
.venv/Scripts/python -m benchmarks.flow build/fixtures/large-glo4gadm/pages-100000.pdf
```

If absent, run `.venv/Scripts/python -m benchmarks.large --pages 100000` and use the generated path. With no path the harness selects the first matching local fixture and verifies its hash. Use `--interval-ms 8` for the faster event cadence. To test 150% scaling, run in a fresh PowerShell with `$env:QT_SCALE_FACTOR='1.5'`. Each trial writes source hashes, timings, image evidence, counters and memory samples to ignored `build/flow/run-*/report.json`.

## Integrated scheduling comparison

After testing [short labels](FLOW_REVIEW.md), count all intersecting sheets towards the image budget and retain only eight previews in the LRU. The subsequent trial used the same 100k fixture and event stream. With a 42 ms idle delay, fast reverse movement reached another page in about 32 ms. That left the speculative request waiting longer than the page was active. Use a 10 ms delay for nearby continuous scrolling and permit one neighbour at high zoom. Distant jumps and single-page mode retain the longer delay. Keep all figures separate from physical screen refresh.

| Local run | Cadence | Paints with active sheet per input | Partial viewport starts | Empty viewport starts | Jump median / p95 ms |
|---|---:|---:|---:|---:|---:|
| run-9heww781, 42 ms | 16 ms | 360 / 360 | 54 / 519 | 0 | 5.015 / 5.560 |
| run-ozaklgs6, 10 ms | 16 ms | 360 / 360 | 3 / 520 | 0 | 5.027 / 5.794 |
| run-3779lrti, 10 ms | 16 ms | 360 / 360 | 4 / 519 | 0 | 4.869 / 6.148 |
| run-ahykd7lh, 10 ms | 8 ms | 359 / 360 | 21 / 433 | 1 | 5.031 / 6.843 |

Each 10 ms delay trial used navigation source prefix `1b6a4230` and peaked at 50,227,236 bytes of managed images. All 78 page and zoom combinations passed the marker test in the last standard run. The longest 10 ms heartbeat gap in the two standard trials was 24.28 ms. The 8 ms cadence exposed a missing high-zoom paint. These counts cover scrolling only. Uncached jumps may start with a blank viewport. The preliminary trials below document the earlier development sequence.

## Earlier default results

`run-7m4tr_7v`, flow source SHA-256 prefix `8f6173f9275a`, display scale 1×. Four sets of 90 synthetic Qt wheel events, 16 ms requested interval. Timings in ms are median / nearest-rank p95. Each normal wheel moves 165 logical pixels. Fast reverse and detail move 495 pixels. Detail uses seven zoom increments, about 358% in Reader.

| Movement | Pages | Wheel handler | To active page | Paint interval | Partial viewport starts |
|---|---|---:|---:|---:|---:|
| Forward | 1,201–1,215 | 0.13 / 0.41 | 0.72 / 1.63 | 16.02 / 17.01 | 1 / 104 |
| Reverse | 1,215–1,201 | 0.12 / 0.38 | 0.73 / 1.51 | 15.96 / 17.01 | 0 / 103 |
| Fast reverse | 98,801–98,759 | 0.20 / 0.50 | 0.95 / 4.58 | 16.26 / 17.56 | 40 / 132 |
| Detail forward | 98,759–98,771 | 0.12 / 0.40 | 1.13 / 1.68 | 16.09 / 17.40 | 17 / 193 |

* Nine distant jumps including the last page took 4.71 / 14.64 ms from `goto` to a paint event on the requested canvas. With nine samples, p95 is the maximum. Each click on the ID after the jump selected the correct word. The zoom change also had one empty viewport paint before scrolling resumed.
* The 10 ms heartbeat measured 10.00 / 10.85 ms, maximum 14.15 ms, with zero gaps exceeding the 100 ms freeze threshold.
* Peak observed managed image storage was 50,227,236 bytes (47.90 MiB), within 48 MiB. At most eight cache entries, two visible canvases, four detail tiles and 36 thumbnails were observed. Peak Windows working sets were 142.25 MiB GUI and 96.34 MiB native PDF worker. The largest sampled sum was 233.88 MiB.

## Preloading and stress trials

On an earlier worktree, idle preloading reduced normal forward partial starts from 14/104 to 1/104 and reverse from 7/103 to 0/103. Fast reverse still showed 40/133 partial starts, compared with 42/132 before. The starting run was `run-393_h9nw` (flow `54a3ad84bff8`). The matched post-change trials below used flow `29f2b1bbae98`. One intervening run, `run-wr3j9az9`, was discarded because sources changed during measurement.

| Run | Scale | Interval | Active observations / inputs | Fully empty / viewport starts | Partial starts | Peak GUI + worker sampled MiB |
|---|---:|---:|---:|---:|---:|---:|
| `run-mwcb23mq` | 1× | 16 ms | 360 / 360 | 0 / 533 | 55 | 229.61 |
| `run-4nixjn35` | 1× | 8 ms | 358 / 360 | 2 / 443 | 60 | 232.60 |
| `run-v23g3d02` | 1.5× | 16 ms | 360 / 360 | 0 / 533 | 57 | 229.50 |
| `run-5jbwxuy6` | 1.5× | 8 ms | 357 / 360 | 3 / 443 | 74 | 241.79 |

All empty wheel observations at 8 ms occurred during detail scrolling. The 1.5× trials reached 50,300,028 managed image bytes including up to six tiles, only 31,620 bytes below the cap. The longest heartbeat gap across these four runs was 19.34 ms. Improve the transition to new high-zoom pages and repeat on dense scans before claiming smooth high-refresh scrolling.

## Interpretation

The harness sends wheel events through the real viewport. It records the first paint start with any page present and the first with the active page ready, until superseded by another input. The last input has a 120 ms settling window. Paint intervals use the first observations with any sheet present. The event filter and timers add work. These observations exclude compositor and physical input latency.

At viewport paints the harness independently infers which uniform sheets should intersect the viewport from the scrollbar, 792 pt height, zoom and 16 px gap. Empty means no loaded sheet intersects. Partial means one or more expected sheets are absent while another is visible. This counts paint starts, including follow-up refreshes. It cannot show whether an intermediate blank reached the display.

Each valid trial checked all 78 distinct page and scale pairs. The harness checked visible IDs, geometry, zoom, tile ownership, hit testing and settled navigation. It compared title-band RGB hashes with a fresh native render after closing the measured Reader, then verified the original file hash. This covers synthetic page identity. Full-page visual fidelity and mixed page sizes need [separate tests](FLOW_REVIEW.md).

At paint events and heartbeat samples, image accounting deduplicates Qt image backing stores across the page cache, live flow canvases and detail tiles. Thumbnail count is checked separately. Text, GUI overhead, temporary buffers and native caches are outside that byte budget. Working-set samples roughly 50 ms apart can miss brief peaks and double-count shared memory. Per-process Windows peaks occur at different times.

## Scroll while searching

30 December 2026. On the 100,000-page fixture from this page, each fresh Reader first scrolled from page 1,201 without search. It then jumped to page 2,401 and searched forward for the unique word ID100000. The moving trial injected wheel events into the continuous viewport after starting the search. The reference let the same search finish without further input. Every moving trial checked that the search overlapped every timed input. Each trial verified a single hit on the last sheet, page identities, title band renders, the cache budget and unchanged source bytes. These Windows trials used the Qt offscreen backend with a real PDF worker and warm files under concurrent test load.

~~~powershell
$env:QT_QPA_PLATFORM = 'offscreen'
.venv/Scripts/python -B -m benchmarks.flow build/fixtures/large-glo4gadm/pages-100000.pdf --events 60 --interval-ms 16 --search-reference
.venv/Scripts/python -B -m benchmarks.flow build/fixtures/large-glo4gadm/pages-100000.pdf --events 60 --interval-ms 16 --search-load
.venv/Scripts/python -B -m benchmarks.flow build/fixtures/large-glo4gadm/pages-100000.pdf --events 100 --interval-ms 8 --search-load
~~~

Three trials per row at 16 ms. The active column counts inputs followed by an observed paint with the active page loaded. Partial and empty counts are viewport paint starts, including refreshes. The latency column is the median of three within-run 95th percentiles over inputs with an observed active paint. Unpainted inputs are reported separately through the active count.

| Search scheduling | Active / inputs | Empty | Partial | Active paint p95 (ms) | Median search (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original 45 ms slices | 146 / 180 | 10 | 102 | 11.250 | 1807.811 |
| Serve visible neighbour first | 178 / 180 | 0 | 56 | 1.637 | 1838.727 |
| Also shorten a slice on movement | 176 / 180 | 0 | 47 | 1.519 | 1827.427 |
| Maintain short slices for 80 ms after movement | 180 / 180 | 0 | 27 | 1.542 | 1836.152 |

Reader now allows a visible neighbour between search slices. A requested jump still takes precedence and speculative thumbnails stay behind search. For 80 ms following observed movement, the worker gets a 12 ms search budget per request. It returns to 45 ms when stationary. The budget is cooperative and a slow page can exceed it. A cancelled search waiting behind a visible render still receives cancellation on its next worker request.

The final three moving runs had 27 partial starts in 209 viewport paints. Their three no-search controls had three partial starts in total. Each control covered all 60 inputs. Peak sampled GUI plus worker working set reached 201.43 MiB. The largest measured timer gap was 25.554 ms. Median stationary reference search was 1785.293 ms. At an 8 ms timer interval one stress trial observed 100/100 active inputs with zero empty and 25 partial starts in 116 viewport paints. Search completed in 1869.143 ms. Timer intervals are requested event cadence. Qt paints do not measure presented frames. P03 still requires suitable displays and presentation timing.

Local evidence lives under build/flow, with report.json in each run folder. Original runs are run-sn7cvzdb, run-72e7sei3, run-_8iazaa4. Visible neighbour runs are run-564fbr_k, run-n4rynoxd, run-jr8151q6. Single-slice runs are run-pkbd7zwo, run-35jk2b8r, run-fnkyo8cp. Final runs are run-61noa7jm, run-xzaic741, run-au8lj9t0. Stationary references are run-zt8nnlh1, run-m5xpw93f, run-7gex2gnb. Stress run is run-akfgr743.
