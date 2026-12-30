# Thermal inspection image replacement

## Owner walkthrough

Generate the inspection packet from the repository root. The [generator](../benchmarks/placements.py) draws synthetic thermal sensor images in memory and uses a single shared RGB image object in a two-page ReportLab PDF. All readings and company details are fictional. No external documents or images are needed. An optional folder argument changes the output directory. Re-running the generator preserves existing files and refuses to overwrite changed contents.

```powershell
.venv/Scripts/python -m benchmarks.placements
.venv/Scripts/python -m apps.reader.main "build/examples/Thermal inspection.pdf"
```

1. On page 1, both **A** and **B** show the same yellow hot spot. Page 2 has an archive image **C**. Return to page 1 and choose **Edit**, then **Edit image**.
2. Select the right-hand scan marked **B**. This is row 2 at (316, 204) in PDF points. Keep **Only this placement** selected.
3. Click **Choose replacement…** and select `build/examples/After service.png`. B should become teal. A and C should keep their original yellow hot spot.
4. Undo and redo. Use **Save copy** with a new filename. Reopen the copy and check both pages. The table, headings, bookmarks and visit log should be unchanged.
5. Open the original again. To try the broader operation, use **Every use of this image in the PDF** and confirm. All three scans should turn teal. Cancel at the confirmation instead to leave all three unchanged.

See [the image picker](IMAGE_CHOICE.md) and [edge-case review](PLACEMENT_EDGE.md) for scope and unsupported content. Replacement can leave old image data in the PDF. It cannot serve as redaction.

## Independent engine checks

Windows 11 x64 build 22631, 28 December 2026. Source working tree after `71d0921`, CPython 3.13.6, PyMuPDF 1.28.2, ReportLab 5.2.0, Pillow 13.0.0, pypdfium2 5.16.1 and pypdf 7.4.2. The following tests use an isolated temporary Windows profile and actual session edits. The seven thermal report tests passed in 2.29 s. The combined 49-test run passed in 3.83 s. Formatting and lint checks passed.

```powershell
.venv/Scripts/python -m pytest -q -W error --tb=short tests/test_placement_review.py
.venv/Scripts/python -m pytest -q -W error --tb=short tests/test_placement_review.py tests/test_placement_edge.py tests/test_engine.py tests/test_recovery.py
```

Keep GUI testing separate from concurrent Windows UI Automation. An earlier 64-test run that included the picker exited successfully but printed a native `0x8001010d` trace during a rotated-page UI wait. Both isolated picker cases passed on rerun without the trace. Neither engine-only run above emitted it.

The [review tests](../tests/test_placement_review.py) independently reopen saved bytes with PDFium and strict pypdf. At 144 dpi each 248 × 155 point placement maps to exactly 496 × 310 pixels. All three crops must match the expected decoded PNGs. The pixel difference outside the selected rectangle must be zero across both complete pages. The tests resolve the image resource for every executed `Do` operator, compare decoded RGB streams, preserve original stored bytes on untouched images and compare all other page operators. They also check extracted text, fonts, media and crop boxes, rotation, document information, bookmark titles and destinations, reciprocal internal links and unchanged input bytes.

* After replacing only B, the actual object numbers went from (4, 4, 4) to (4, 17, 4). Exactly 153,260 pixels changed within the half-open page-1 bounds [632, 408, 1128, 718). The 500 remaining pixels in that region are identical between scans. Page 2 had zero changed pixels. The revised PDF was also inspected visually.
* Separate edits targeted A alone, C alone and all three. Undo and redo worked after moving the PNG away. A rotated page correctly exposed the rotated position. Rotating back and recovering an unsaved journal restored just B without reopening the PNG.
* A cancellation injected after the candidate document changed left the active revision and its redo branch intact. The saved copy after cancellation was visually identical to the input. A later redo still changed only B.
* The first implementation left an unused image name on page 2 after C was detached. A later change to A and B incorrectly reported an OCR conflict on page 2. The corrected check counts actual image draws when their identity can be determined. A regression now replaces C with teal, changes A and B to orange together and verifies all three independently.

| Local file | Bytes | SHA-256 for this run |
|---|---:|---|
| `build/examples/Thermal inspection.pdf` | 104,542 | `43f91577cefcf6a568edee2946086c478703d28330b14d1ed6a4a41e42bdda43` |
| `build/examples/After service.png` | 43,970 | `6bd5031c4a70bf972024c6e6354cb0b16037eb6ed0d5761528f43996f1087ef8` |
| `build/placements-review/comparison-vf_wx8h_/slot-B-0.pdf` | 163,247 | `514be3e310cd96f2d2b57559478ad5565baed91cfb060da7da8f2d0f69a04b31` |

## Targeted image compression

The original 99,032-byte encoded image stream remained byte-identical on A and C. The replacement contained 461,280 raw RGB bytes. The new lossless Flate stream occupied 53,416 bytes. The whole saved copy shrank by **71.4%** compared with keeping the new stream uncompressed. The production path limits this optimization to newly allocated, unfiltered streams between 4 KiB and 16 MiB.

Measured on an i9-12900KF with 64 GiB RAM and a warm filesystem. Each variant opened a fresh session per sample, resolved B through `images(session.doc[0])[0]["placements"][1]["occurrence"]`, then measured `Session.edit` and `Session.save` separately. Edit includes preparing and replaying the image operation and writing the recovery record. Save includes the normal native reopen and checked copy publication. External PDFium and pypdf checks followed outside both timers. Each group had one warmup and 20 measured trials, reporting median / nearest-rank p95 milliseconds. All 42 copies across both groups passed the same independent visual and structural comparisons.

| Mode | Edit ms | Save ms | Combined ms | Copy bytes |
|---|---:|---:|---:|---:|
| Uncompressed control | 29.70 / 31.35 | 8.78 / 10.07 | 38.59 / 40.28 | 571,093 |
| Targeted native compression | 45.79 / 50.21 | 8.61 / 10.01 | 54.43 / 61.01 | 163,247 |

The control bypassed only the single `update_stream` compression call on the new image in an isolated Python process. It asserted the call count, image subtype and raw length. Both variants used the same editing source, SHA-256 prefix `baf7de17`. Local samples, source hashes and copies are under `build/placements-review/comparison-jfv2vks6` for the control and `comparison-vf_wx8h_` for production. This sample added roughly 16 ms to the median edit. The cost may recur during history replay.

Experimental zlib levels 1, 3 and 6 on the same replacement produced 200,375, 183,716 and 164,625-byte copies at median combined times of 42.33, 42.07 and 48.07 ms. Each used a process-local alternative writer with 20 timed samples and one warmup. The resulting copies passed the same checks. The local evidence is in `comparison-4flv5zjr`, `comparison-gc4z5hm1` and `comparison-ed795ih1`. These diagnostic alternatives did not change production code. Large photographs, already compressed sources, long histories and packaged UI times require separate measurements.
