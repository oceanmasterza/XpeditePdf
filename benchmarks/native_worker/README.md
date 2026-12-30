# Isolated native MuPDF measurement

29 December 2026. Engineering benchmark with generated PDFs only. Neither desktop program uses this helper. MSVC 14.44 x64 from Visual Studio 2022 and the installed PyMuPDF 1.28.2 wheel supplied the compiler, headers, import library and DLL. See [licensing review](../../docs/LICENSING.md) before any redistribution.

From the checkout on Windows x64, run the following for the full comparison. Omit both options for a shorter correctness run. The launcher invokes build.ps1 each time to avoid timing stale binaries. Compiler output and runtime copies stay under build/native_worker. This experiment takes no input paths.

~~~powershell
.venv/Scripts/python -I -u -B -W error benchmarks/native_worker/launch.py --samples 10 --idle 1.25
~~~

After one discarded warmup, ten fresh alternating pairs per PDF. Clock starts before process creation and stops when the last byte of the first page reaches the parent. Includes the job attachment, import or process loading, PDF open, parse, rendering, UTF-8 extraction and pipe transit. Idle working set is sampled 1.25 s later along with private commit and peak working set so far. Each pair below is median / nearest-rank p95, which is the maximum here. Evidence in build/native-bench-final.log and build/native_worker/timed-ifjjezdu.json includes all warmup and measured data, hashes and exact extracted strings.

| Input and worker | First response ms | Working set MiB | Peak MiB | Private commit MiB |
|---|---:|---:|---:|---:|
| Colour, native | 18.71 / 37.09 | 7.38 / 7.39 | 9.89 / 9.93 | 15.08 / 15.10 |
| Colour, Python | 131.03 / 135.17 | 43.25 / 43.38 | 45.71 / 45.83 | 43.12 / 43.14 |
| Rotated crop, native | 20.84 / 23.91 | 8.08 / 8.09 | 8.08 / 8.09 | 15.67 / 15.68 |
| Rotated crop, Python | 131.10 / 150.28 | 43.25 / 43.38 | 43.91 / 44.06 | 42.98 / 43.02 |
| 100,000 pages, native | 246.02 / 257.28 | 46.70 / 46.85 | 49.16 / 49.31 | 55.44 / 55.62 |
| 100,000 pages, Python | 349.80 / 379.88 | 82.40 / 82.45 | 84.86 / 84.91 | 83.24 / 83.37 |

Twelve page positions covered all pages of the three-page colour check, four offset crops rotated through right angles, and pages 1, 100000, 50001, 100 and 101 of the generated large report. Both paths used the same DLL and matched the full packed RGB digest, dimensions, count, page identity and extracted text. Also checked colour patches and their rotated positions against generated values. The reference is a minimal Python process. These timings cannot be subtracted from Reader launch, which already overlaps work with UI setup. This is a binding comparison. Both implementations use the same rendering engine.

An earlier text pass with flags zero exposed cropped text. The current native code uses the binding's text options including clipping. A second review found that excessive text caused a Python exit and a recoverable native rejection. Both now reject an overlong first page and handle the second. The driver also checks malformed and overlong commands, a partial final command, 24 accepted requests and refusal of a 25th, invalid page numbers, a malformed PDF, a 6,000 point square and unchanged input SHA-256. The native display list is released before the text pass to match the binding's lifetime.

Both children wait for a command after job attachment. The harness reaps its own processes and fails on a 20 s timeout. Returned frames are bounded to 2 million pixels, 2,048 on either axis, and 16 KiB of text. Internal parser allocations can exceed these bounds. The job object controls lifetime only. The C fixture guard also limits files to 24 MiB, independent of the product. There is no production document protocol, password handling, editing, permission model, selection geometry, journal or sandbox. Do not run this on user documents.

The experiment warrants further work on an isolated native reader with the same identity and permission checks and a tested handover. Keep a single editing authority. Retain the existing implementation until data integrity, cancellation, independent fidelity, access control and integration tests pass.
