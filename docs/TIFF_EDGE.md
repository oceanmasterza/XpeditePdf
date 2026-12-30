# C13 TIFF import integrity review

## Tiled scans

29 December 2026, Windows x64, source after 85362fd. [Reference tests](../tests/test_tiled_import.py) compare PDFium output and embedded samples against the source artwork before TIFF encoding. The 120 orientation and codec cases span odd partial edges, byte orders, white-is-zero, horizontal prediction, monochrome Group 4, raw, LZW, PackBits and Deflate. Additional cases exercise exact tiles, a single padded tile, unequal resolutions, mixed inputs and repeated multi-frame files. The [offscreen creation test](../tests/test_tiff_choice.py) orders JPEG, tiled TIFF and PNG through the Editor worker with a simulated file picker.

[Failure tests](../tests/test_tiled_edge.py) cover incomplete second directories, missing edge bytes, mixed strip and tile tags, unsupported layouts, oversized descriptor arrays, compressed byte reuse and cancellation. A valid 16-row Group 4 stream declared as 32 rows produced a PDF with silent fill in build/tiles-edge2. The importer now checks Group 4 and LZW expanded lengths through MuPDF before Pillow decodes the image. It checks raw byte counts, PackBits run lengths and bounded Deflate output separately. Exact lengths cannot detect arbitrary changes to compressed content.

The first mixed-file tests found that a synthetic colour profile changed two rendered channels of a PNG cover by one level. Some one-pixel-wide or tall scans also displayed incorrectly because the intermediate PDF substituted a 1 × 1 display box. Preserve unprofiled opaque samples, retain compatible PNG ICC data on rotation and use the converter's raw MediaBox for scaling. These tests cover selected profiles only. See [scanner-sized reference](PERFORMANCE.md#tiled-tiff-import).

## Earlier strip review

The revised source passed **48 edge cases in 1.85 s**. A separate run with the TIFF reference pages and earlier creation tests passed **138 cases in 4.30 s**. Ruff formatting and lint checks passed. This review covers import into a new PDF. TIFF export, desktop controls and packaged builds have separate acceptance checks.

## Reproduction

Run from the repository root in PowerShell.

```powershell
.venv/Scripts/python -m pytest -q tests/test_tiff_edge.py -W error --tb=short
.venv/Scripts/python -m pytest -q tests/test_tiff_edge.py tests/test_tiff_import.py tests/test_creation_edge.py tests/test_creation_reference.py -W error --tb=short
```

The [edge tests](../tests/test_tiff_edge.py) generate images, controlled malformed copies and a private Windows recovery profile in pytest temporary directories. The worker check runs in its own process. The host ran Windows 11 x64 build 22631, Python 3.13.6, Pillow 13.0.0, PyMuPDF 1.28.2, pypdf 7.4.2 and pypdfium2 5.16.1.

At `2de7134`, all 48 previous creation edge tests passed. The [three-frame experiment](../benchmarks/tiff_import.py) reproduced 9 of 18 correct native frames and 18 of 18 with explicit frame iteration. The public API refused all six TIFF files. Nine of the initial 24 edge tests failed. The other 15 passed through blanket refusal of TIFF input, so they provided no evidence of selective validation.

## Findings and fixes

| Risk | Observation and retest |
|---|---|
| Lost scan content | A 144 × 123 bilevel page with twelve white bars decoded with missing content when the declared Group 4 strip length was halved from 82 to 41 bytes. The initial importer accepted it. The revised engine checks the end code and refuses that input. Shortened final Deflate, LZW and PackBits strips also fail even when their directory links are intact. |
| Missing last page | Missing or incomplete directories, a repeated directory link, truncated raw pixels, an invalid strip offset and an understated raw byte count all cause rejection. A preceding valid picture never appears as a partial PDF. |
| Ambiguous metadata | The importer rejects invalid orientation, reduced images, masks, unsupported prediction, incomplete or zero resolution, non-square pixels with no physical unit and a generated embedded sRGB profile. It also rejects CMYK, colour with alpha and 16-bit grayscale or RGB in the last frame. Pillow reported the 16-bit RGB fixture as ordinary RGB, which made the original bit-depth tags important. |
| Rendered colours | High-entropy RGB samples initially differed from the source by one channel level in PDFium. After the switch to explicit device colour spaces for unprofiled TIFF, both strict pypdf image extraction and PDFium rendering matched every generated reference pixel. The change initially broke JPEG recognition. The mixed-input test caught this and the combined suite passed after correction. |
| Order and repeated files | A PNG, two-frame TIFF, JPEG, byte-identical TIFF copy and the original TIFF again produced eight distinct page objects in order. Callback counts covered zero through eight. A copy of the TIFF renamed with a JPEG suffix was rejected in either order. |
| Cancellation and state | Cancellation before frame one, after frame one, during a repeated file and after the final page left no destination or temporary work directory. Rewriting the last scan while preserving length and timestamp was detected. A failed scan and a successful retry in the worker preserved the earlier dirty document's encrypted checkpoint byte for byte. Saving still produced the intended page rotation. |

## Geometry and limits

The rotation checks use seed 891, 128 × 101 sample arrays and strips of 29 rows. The last strip contains only 14 rows. Each of raw, Group 4, LZW, Deflate and PackBits produced a 101 × 128 upright image after the quarter turn. Separate WhiteIsZero fixtures use an odd 143-pixel width, bilevel row padding and horizontal prediction on 8-bit grayscale. PDFium matched each full reference exactly.

The repeated two-page file reached 1,000 pages. An additional input or a single file containing 1,001 pages was refused. The tests also cover a 50,005,000-pixel frame header, 601 million requested TIFF pixels across 1,000 pages, a file larger than 64 MiB and more than 512 MiB in compressed inputs. The cumulative pixel check ran before the first progress callback.

The evidence is specific to the generated scans and pinned decoders. End markers and strip sizes cannot prove every interior compressed bit is intact. The tests do not establish support for tiled TIFF, BigTIFF, embedded profiles, arbitrary colour transforms, all scanner metadata or physical scanner workflows. No claim of parity with other PDF suites follows from these results.
