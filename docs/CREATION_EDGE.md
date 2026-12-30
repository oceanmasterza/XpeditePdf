# PDF creation integrity review

This review covers blank documents and PDFs assembled from ordered PNG and JPEG files. The baseline was `2ce4117`, where nine existing operation tests passed before creation was added. The [edge tests](../tests/test_creation_edge.py) use generated images, temporary directories, a private Windows recovery profile and a separate document worker. They use no owner files or interactive windows.

**48 edge cases passed in 1.07 s** after the final blank-content and annotation checks. A separate combined run with the image reference, operations and existing content tests passed 105 cases in 3.21 s. Ruff lint and formatting checks passed.

Run from the repository root in PowerShell.

```powershell
.venv/Scripts/python -m pytest -q tests/test_creation_edge.py -W error --tb=short
.venv/Scripts/python -m pytest -q tests/test_creation_edge.py tests/test_creation_reference.py tests/test_operations.py tests/test_content_review.py -W error --tb=short
```

The host ran Windows 11 x64 build 22631, Python 3.13.6, PyMuPDF 1.28.2, Pillow 13.0.0, pypdfium2 5.16.1 and pypdf 7.4.2.

## Findings

| Case | Evidence |
|---|---|
| File changed while building the PDF | Rewriting a 157-byte red PNG in place with a 157-byte blue PNG and restoring its timestamp previously produced a red page and a blue page from one repeated path. The revised engine checks identity, file attributes and a content digest. Substitutions at zero, one and two completed pages are detected. A separate test replaces the file object while preserving its size and timestamp. |
| Trailing pictures | Concatenating two complete JPEGs produced one visible picture while retaining both in the 1,378-byte image stream. Concatenated PNGs also silently showed only the first picture. Both inputs are now refused. A progressive JPEG with marker bytes inside a length-prefixed comment remains readable. |
| Truncation and bit depth | Pillow accepted a PNG with missing final checksum bytes during both loading and verification. The new checks reject truncated end markers, bad image chunk checksums, missing JPEG end markers and 16-bit PNGs, including truecolour data that Pillow can expose as ordinary RGB. |
| Unsupported inputs | A bad second item discards the entire result. Coverage includes CMYK JPEG, APNG, MPO, multipage TIFF, disguised BMP, empty files and EXIF orientation 0 or 9. A PNG named .jpg and an extensionless JPEG were accepted by content. |
| Limits | The tests exercise a 50,005,000-pixel header without a large bitmap, a file one byte over 64 MiB and nine repeated 64 MiB entries over the 512 MiB aggregate limit. The aggregate check runs before image decoding. Invalid blank dimensions, types, mode combinations and counts leave no result. PDFium independently opened 1,000 blank pages at 10 by 14,400 pt. |
| Cancellation and failures | Both modes stop before work, at initial progress, after one page and after final progress. Cancellation injected just after the staging write also stops publication. A simulated failed disk flush, wrong page count and altered page dimensions leave no new file or staging directory. |
| Unexpected staged content | Reversing the two images in a valid staged document previously passed the page-count, size and image-count checks. The revised bounded render comparison rejects the reversal. Unexpected text and a note injected into otherwise valid blank documents are also rejected. These checks do not establish full pixel equivalence for arbitrary pages. |
| Output collisions | The test preserves an existing hard link to an input and a competing destination created on the last progress callback. Changing the caller's list during conversion leaves the original requested page order intact. |
| Worker integrity | Creation works with no document, a clean document and a dirty document with a redo branch. Cancellation, invalid input and successful creation leave the encrypted checkpoint byte-identical. Redo and saving still produce the expected rotations on the original three-page working document. The source bytes remain unchanged. |

## Repeated image cost

A local comparison repeated one generated 72 × 48 grayscale JPEG 1,000 times. The image was 371 bytes. Three fresh Python processes timed the complete create call, including internal verification, then independently reopened the output in PDFium. The page count was 1,000 on every run. Pages 1, 500 and 1,000 each returned RGB (127, 127, 127) at pixel (5, 5). The two versions were development snapshots after the input fingerprint checks and after the subsequent repeated-page optimisation. Both preceded the next release build.

| Measurement | Separate imports | Reused image with distinct pages |
|---|---:|---:|
| Create times in seconds | 1.129, 1.134, 1.106 | 0.236, 0.239, 0.240 |
| Median seconds | 1.129 | 0.239 |
| File bytes | 3,286,171 | 284,175 |
| Median sampled working-set increase | 11.8 MiB | 6.8 MiB |

This particular repeated-image workload ran 4.72 times as fast and wrote 91.35% fewer bytes. Memory was sampled every 50 pages from a baseline immediately before creation. It is a sampled increase, and transient allocations between callbacks can exceed it. Results for unique high-resolution scans require separate measurements. A separate three-copy test verifies distinct page objects and isolated image replacement and rotation. PDFium showed red, blue, red pages after editing the middle copy.

To repeat the current measurement in fresh processes, run the following from PowerShell.

```powershell
$probe = @'
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import psutil
import pypdfium2 as pdfium
from tests.test_creation_edge import encoded, produce

with TemporaryDirectory() as temp:
    source, out = Path(temp) / "gray.jpg", Path(temp) / "gray.pdf"
    source.write_bytes(encoded("JPEG", "L", 127))
    process = psutil.Process()
    samples = []
    baseline = process.memory_info().rss
    def progress(done, total):
        if done % 50 == 0:
            samples.append(process.memory_info().rss - baseline)
    start = perf_counter()
    result = produce(out, progress, images=[str(source)] * 1000)
    elapsed = perf_counter() - start
    print(result["count"], elapsed, out.stat().st_size, max(samples) / 1024**2)
    with pdfium.PdfDocument(out) as doc:
        assert len(doc) == 1000
        for i in (0, 499, 999):
            rgb = doc[i].render().to_pil().convert("RGB")
            assert rgb.getpixel((5, 5)) == (127, 127, 127)
'@
foreach ($iteration in 1..3) {
    $probe | .venv/Scripts/python -
}
```

## Limits

Original JPEG bytes may carry metadata such as camera details, orientation, location or thumbnails. Creation offers no metadata sanitisation guarantee. Validation checks supported containers and decoded content. It does not establish complete stream conformance. In a separate diagnostic, a PNG with intact rows and recalculated chunk checksums still decoded when the final four-byte checksum inside the compressed data was absent. PDFium rendered the same red pixels as the control. No malformed file was retained.

The race tests cover controlled local file changes and output collisions. They do not establish protection against every possible concurrent filesystem change. The tests inject recoverable write failures. Power interruption, network filesystems, clean-machine use and installer behaviour need separate review.
