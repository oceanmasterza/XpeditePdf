# Save a smaller PDF

Open a trusted original in **Editor**. Choose **Pages → Compress PDF…** or press Ctrl+K and type **smaller**. Choose a new filename. The status bar reports the sizes and savings. If the candidate would be the same size or larger, the Editor removes the temporary file and reports that no smaller file was made.

Use an unedited document. To include recent changes, save a copy and open it first. A full rewrite keeps the current document. Earlier revisions, deleted objects, linearization and unused storage can be lost. The source stays open and unchanged. Cancel stops at the next check. Previous undo and recovery entries are untouched.

This is lossless compression with no image downsampling or JPEG quality setting. It preserves the PDF's current reachable data including embedded files. It does **not** remove confidential information, certify print or archival compliance, validate signatures or repair damage. Use a private fixed NTFS drive. Keep the original.

## What to expect

A PDF containing raw pictures or uncompressed page descriptions can shrink significantly. Existing JPEG pictures, compressed scans and already optimized documents often save little. The North Pier sample has large areas of flat colour chosen to show the difference. It is unusually compressible.

Early size checks on generated PDFs, 29 December 2026, PyMuPDF 1.28.2. The two sizes are bytes on disk. The manual uses PDF 1.4. The other examples use 1.7 with compressed object streams.

| Example | Original | Smaller copy |
|---|---:|---:|
| 100-page inventory | 399,060 | 90,908 |
| Four linked pages sharing images | 4,728,160 | 74,239 |
| One uncompressed RGB illustration | 4,667,650 | 15,612 |
| One JPEG illustration | 58,347 | 57,858 |
| Embedded Vera typeface | 76,512 | 47,519 |

Recompressing the linked sample would have made it seven bytes larger. No second copy was published. A sample containing an embedded CSV and RGB output profile also retained both assets byte for byte.

## Scope and checks

- Accept PDF 1.2 through 1.7 with ordinary copy and assembly rights. Decline repaired, encrypted and read-only documents, including detected form and signature information. The command can also decline unsupported filters, changed metadata or ambiguous page references.
- The writer can hold a complete encoded stream and its compressed result simultaneously. For input files above 128 MiB, check individual stream lengths first. Decline a stream above 128 MiB in this initial build. This is not a limit on total file size. The native writer cannot be interrupted within a single compression call. Large files still need workspace and RAM for the page tree and cross-reference caches.
- Open the locked original separately for the writer. Discard unreachable objects without renumbering retained references. Use Flate compression and preserve metadata and trailer IDs. Use object streams for PDF 1.5 and newer inputs below 2 GiB. Larger inputs use the existing large-offset writer.
- Verify against another fresh read of the original. Reopen the staged copy before exposing it. Check page count, position and generation, trailer, document catalog, metadata, arrays, nested dictionaries, references and stream properties. Read already compressed payloads as encoded bytes. For newly deflated payloads, compare a bounded incremental decompression to the original size and SHA-256. For a newly Group 4 encoded, one-bit monochrome scan or stencil, verify dimensions, exact decoding options, ending markers, decoded byte count and hash. These rows must contain full bytes, with width at most 65,536 pixels. MuPDF and libtiff disagree on unused padding bits in some other rows. A changed image, font, program or metadata field stops publication.
- Compare normalized values as parsed by the pinned engine. Storage details such as object streams, cross-reference indexes, single-filter notation and the spelling of integral real numbers can change. Existing unreachable data and revision history are outside this check. A matching comparison does not prove all renderers will print the same colours.

## Reproduce

Run from the prepared Windows development checkout.

```powershell
.venv/Scripts/python -B -W error -m benchmarks.compact
.venv/Scripts/python -B -W error -m benchmarks.compact_export --runs 5 --pages 1000
.venv/Scripts/python -B -W error -m tests.frozen_compact --fixtures-only
.venv/Scripts/python -B -W error -m pytest -q tests/test_compact.py tests/test_compact_stream.py tests/test_compact_verify.py tests/test_compact_reference.py tests/test_compress_pdf.py
```

The writer comparison tries 36 configurations across five synthetic fixtures, checking each distinct binary once. The independent test oracle reads references and text through strict pypdf and compares every 72 dpi PDFium page render including annotations. It checks retained JPEG bytes even if a replacement could look identical. The separate export benchmark measures writing, verification and publication after opening, with one warm-up per fixture. Its additional many-page file checks three sample pages through PDFium. The reported process high-water mark includes fixture preparation and the native libraries.

The packaged interaction test uses `-m tests.frozen_compact --bundle dist/<revision>/XpeditePdf` on the Windows desktop. Use a build that contains this command. Its temporary folder and UI automation are restricted to the generated North Pier sample and verified Editor process.
## Source evidence

29 December 2026. The first form-refusal test used the wrong Python rectangle type. After correcting the test, the writer, stream verification and cancellation checks passed 62 cases, including PDF version boundaries. A separate run passed 24 Editor and command checks. An expanded run passed 393 cases (build/compactMix.log) with the previously documented 36 Windows 0x80040155 diagnostics in the offscreen virtual printer. These results predate the final status wording, memory guard and Group 4 checks.

After those changes, 370 tests passed in build/compactEnd.log with warnings as errors. This combined run included the five focused files above, snapshot, deskew, deskew OCR, scan review, crop, command search and both scan dialogs. Independent review reproduced a native comparison treating integers differing by 4,294,967,296 as equal. Explicit 64-bit comparisons now cover stream parameters and other reachable PDF integers. An early check also accepted a truncated Group 4 terminator when comparing decoded pixels alone. Both terminator and content are now required. Verification also rejected changed IDs, image bytes, decode parameters, trailer fields, page order and references in controlled tests. Physical printer output and real-world colour management are unverified.
## Traversal after efe8fcc

A 1,000-page profile on the development PC attributed about a third of the measured export to traversing PDF objects. The direct-array and dictionary walk now uses the lower-level MuPDF binding. During traversal each original PdfObj remains live. No borrowed object leaves the loop or survives a document change. Indirect references leave as integer pairs. Comparison of every reachable value, explicit nulls and 64-bit integers remains enabled. The separate fast path for classifying common streams was excluded because end-to-end results were inconsistent.

The first six alternating trial pairs on this small fixture used one core at reduced process priority. Median verification and publication went from 226.81 to 202.89 ms. See build/compact-profile/README.md and results.json. [Larger trials on 4d1cfb4](PERFORMANCE.md#lossless-compression-on-4d1cfb4) showed lower times at 10,000 and 100,000 pages. The two runs occurred at different times and include host variation. The integrated run in build/compactBorrow1.log covered 138 checks including paused generator collection and interruption inside a 2,048-element array. After replacing a same-document check with reopening the comparison on two separate objects, tests/test_compact_verify.py passed 35 cases.
