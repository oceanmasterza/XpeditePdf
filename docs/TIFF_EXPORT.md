# C13 · Export a PDF range to one TIFF

Source verification on 28 December 2026. In Editor, choose **Export → TIFF**, select an inclusive page range and choose a fresh filename. See [TIFF scans in Create PDF and Export](TIFF_CHOICE.md) for controls and import limits. A small owner check uses pages 1–2 of **Riverwalk brief.pdf**. The result should show a portrait page followed by a landscape page. Reimport through **Create PDF → From images** to inspect the two pages.

## Output and limits

The document worker renders the current pages at 144 dpi, including the effective crop, rotation and visible annotations. Each frame is 8-bit per channel RGB on an opaque background. Deflate preserves those rendered samples. The conversion flattens text, form appearances, vectors, links and annotations. Keep the editable PDF. Fractional page bounds round out to raster pixels, so reimport can change physical dimensions by a fraction of a point.

The public export command accepts `.tif` or `.tiff` case-insensitively and uses a zero-based, end-exclusive range internally. Preflight checks the entire range before rendering. Limits are 1,000 frames, 12,000 pixels on either side, 20 million pixels per frame and 600 million pixels total. The classic TIFF must stay below 2 GiB. Create PDF separately limits each input file to 64 MiB. Large exports can require splitting the range for reimport.

## Implementation and review

- [PyMuPDF Page rendering](https://pymupdf.readthedocs.io/en/latest/classes/page/index.html) supplies RGB samples. The worker hashes a native sample view, transfers one raster to Pillow and releases the pixmap before compression.
- [Pillow TIFF options](https://pillow.readthedocs.io/en/stable/handbook/image-file-formats.html#tiff) and the [TIFF plugin source](https://pillow.readthedocs.io/en/stable/_modules/PIL/TiffImagePlugin.html) were checked against the installed Pillow 13.0.0 on 28 December 2026. Its bulk save collects the appended images eagerly. The worker uses the plugin's append writer on a private file handle. Each successful frame is finalised individually. Closing the inherited in-memory buffer before closing the file prevents a second finalisation on garbage collection. Recheck this behaviour when upgrading Pillow. The plugin rescans directory offsets while appending, making very long runs of tiny pages less efficient.
- Only dimensions and 32-byte SHA-256 digests accumulate per page in worker bookkeeping. The verifier reopens the staged TIFF, checks the directory chain, dimensions, RGB tags, orientation, compression and both resolution tags. It compares every decoded raster against the source digest in bands of about 1 MiB. A final size and file identity check detects ordinary changes during verification.
- The first half of progress covers encoding and the second covers verification. Cancellation checks run between pages, around rendering and compression, and between verification bands. An active native codec call can delay cancellation. Publication uses the existing same-volume, no-overwrite path after source and cancellation checks. Ordinary failures discard staging.

## Targeted verification

Run from the checkout in PowerShell.

```powershell
.venv/Scripts/python -W error -m pytest -q -W error tests/test_tiff_export.py
```

The three initial format and range cases failed against archived source `4d2c345`. The integrated source passed **30 tests** in 0.82 s with warnings treated as errors. Ruff check and format check passed on the two Python files.

- All four quarter turns and cropped, differently sized sheets matched PDFium's 144 dpi renders pixel for pixel on solid geometry. Pillow and MuPDF separately decoded the TIFF. A second fixture checked incompressible multi-strip frames with offsets above 65,535. Fractional blank bounds and live highlight plus unsaved rotation were checked against MuPDF. Source bytes, edit state and recovery data stayed unchanged.
- Four-page and one-page reimports through the public creator retained order and page dimensions. Each decoded image stream read by pypdf and each PDFium render matched the original PDFium RGB samples exactly. These references caught a one-level red shift on pure green after reimport with an implicit colour profile. Explicit DeviceRGB for unprofiled TIFFs resolved it. Exact cross-renderer agreement here applies to the test graphics.
- Faults included a partial write, bad pixels, wrong resolution, exceeded budgets, invalid ranges, a competing destination and staged file mutation. Tests also cover six cancellation positions, temporary directory cleanup and release of each encoded image before the next one.

## Short source timings

Windows 11 x64 build 22631, i9-12900KF, 64 GiB RAM, Python 3.13.6, PyMuPDF 1.28.2, Pillow 13.0.0 and libtiff 4.7.2. Worker source SHA-256 begins `d72a437e8590`. Timed the public export call from an open session to a new local path with a private profile. The progress callback recorded the first, midpoint and final ticks. Total includes preflight and publication. A separate untimed check reopened every frame of the last output per fixture with Pillow and MuPDF and matched each rendered source page byte for byte.

| Fixture | Encode ms | Verify ms | Total ms | Bytes |
| --- | ---: | ---: | ---: | ---: |
| Riverwalk, 2 pages | 32.33 | 22.55 | 58.07 | 255,808 |
| Riverwalk repeated 50 times, 100 pages | 1,899.79 | 899.64 | 2,810.35 | 12,790,400 |
| 100 numbered miniature sheets | 31.00 | 22.32 | 58.59 | 48,784 |
| 1,000 numbered miniature sheets | 743.43 | 446.46 | 1,218.91 | 618,080 |

Riverwalk used 1,224 × 1,584 and 1,584 × 1,224 frames. The two-page row reports medians of ten exports following a warmup, with nearest-rank p95 total 60.29 ms. Other rows are single observations. Miniatures are 24 × 18 pt pages containing the zero-based page number at (1, 11) in 6 pt Helvetica. Process working set began at 69.1 MiB and peaked at 151.8 MiB across the run, including imports, fixture generation, PDF caches and independent checks. These are source measurements on local synthetic content. Packaged UI, real scans near the limits, forced termination, network shares and cold storage require separate evidence.
