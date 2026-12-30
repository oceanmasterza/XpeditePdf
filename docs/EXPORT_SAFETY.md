# Export interruption and verification

29 December 2026, source after 6e4bd32. For untrusted documents or shared destinations, see [security restrictions](SECURITY.md). This change is **absent from 45d8fe1**.

## Behaviour

On a fixed local NTFS volume with hard-link support, TXT, JSON, bilingual HTML, PNG, JPEG and TIFF now share the [Save Copy staging path](SAVE_COPY.md). An output stream stays open through serialization and verification. The temporary file is removed on last handle close. The program checks cancellation and source identity again after flushing to disk. It checks that the temporary filename still names the held file and links the verified file into place. A competing file wins. There is no retry that can replace it. A blank single page can legitimately produce an empty TXT.

The text writer borrows the binary descriptor so closing the UTF-8 encoder cannot release the publication handle. The translation producer must finish and close successfully before committing. Image export uses the existing checked MuPDF writer with a synchronous, short-lived memory view. PNG and JPEG require exactly one page. Pillow encodes, rewinds and verifies all TIFF frames on the same handle.

### Limits

* A process can die after the link is created and before it reports success. Check the chosen filename before retrying. A cancellation can race the last operation. Empty temporary directories may remain after interruption.
* Plaintext is staged. Other compatible open handles can defer removal. There is no claim of secure erasure, protection from a malicious process with the same permissions, or power-loss durability.
* Other filesystems retain the existing staging path. Forced fallback on NTFS exercises this code, without testing a network share or removable volume. PDF range extraction still uses a path, with an extra check after the final flush. PDF creation and split folders use separate writers. Choose a private location.
* The PNG and JPEG callback is private to the pinned binding. Recheck output, exception handling, memory-view lifetime and file descriptors on upgrades. Cancellation while native code runs can wait for the next callback. PyMuPDF can print callback errors to standard error.

## Tests

The isolated comparison under build/export-safety/run-jicz85ym stopped generated jobs after fsync. Previously a terminated job left a readable 39-byte copy.txt. All six formats could publish despite cancellation during the flush. The trial left no file in the terminated TXT case, reported interruption on all six cancellations and matched the complete baseline outputs by SHA-256.

Run the following on Windows x64 from the project root.

~~~powershell
.venv/Scripts/python -B -W error -m pytest -q --tb=short tests/test_publish_crash.py tests/test_operations.py tests/test_snapshot.py tests/test_large_xref.py tests/test_export_crash.py tests/test_tiff_export.py tests/translation/test_local.py tests/translation/test_boundaries.py
~~~

All 230 passed in 17.03 seconds, build/export-safe2.log. Thirteen process kills tested partial write, pre-link and post-link states. Checks include cancellation, short writes, final flush errors, changed sources, existing destinations, a competing writer, link refusal, TIFF interference, legitimate empty output and direct encoder parity. Independent review caught both the multi-page image reporting error and late HTML close failure. [Regression tests](../tests/test_export_crash.py) and both independent follow-ups passed. Afterwards a callback failure message was generalised to cover images.

### Memory

Independent single-run probes in fresh processes with a seeded 4,000 × 5,000 RGB noise raster. Raw results under build/independent-exports/peaks.jsonl. Matched hash-only PNG sinks peaked at 280.18 MiB when copying and 223.31 MiB with the borrowed view. Digests matched. The protected PNG writer peaked at 223.68 MiB. The largest PNG write was 60,023,311 bytes. JPEG peaked at 222.91 MiB and the largest callback was 16,384 bytes. One verified TIFF frame peaked at 245.07 MiB. This excludes PDF decoding, UI and cache costs. All twelve callback fault injections passed. Forty-one repeated failures per format showed constant private bytes in this test.

## Prior work

Reviewed 29 December 2026. [Krita's export manager](https://github.com/KDE/krita/blob/master/libs/ui/KisImportExportManager.cpp#L758-L787) and [GIMP's XCF writer](https://github.com/GNOME/gimp/blob/master/app/xcf/xcf.c#L317-L336) informed the separation between writing, failure handling and committing a finished file. [Qt's QSaveFile implementation](https://github.com/qt/qtbase/blob/6.11/src/corelib/io/qsavefile.cpp#L274-L310) can replace an existing destination. The application requires a new filename even in a race. Reused the existing publication helper and installed encoders. No new dependencies or third-party code copied.

[Windows handle lifetime](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew), [hard links](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-createhardlinkw) and [CPython temporary-file sharing](https://docs.python.org/3.13/library/tempfile.html#tempfile.NamedTemporaryFile) informed the local test matrix.
## PDF range extraction on Windows

29 December 2026, source after 75342d6. Single-range PDF output uses the same private NTFS delete-on-close handle as Save Copy. Split batches still publish a whole directory. Other filesystems still use staged paths. See [retained material and privacy limits](SPLIT.md#excluded-page-references).

Why another input method is necessary. PyMuPDF's path open cannot share deletion on the Windows temporary file. The memory reader in the pinned [MuPDF 1.28.2 stream code](https://github.com/ArtifexSoftware/mupdf/blob/1.28.2/source/fitz/stream-open.c) narrows a seek delta. Reopening a very large memory-backed PDF had already failed in the [Save Copy investigation](SAVE_COPY.md). A separate structural parser cannot reproduce the existing MuPDF page comparison.

The [small x64 adapter](../core/pdfstage.cpp) uses [MuPDF's existing stream interface](https://github.com/ArtifexSoftware/mupdf/blob/1.28.2/include/mupdf/fitz/stream.h) and the wheel's own MuPDF runtime. [ReOpenFile](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-reopenfile) creates an independently positioned read cursor on the held file. [ReadFile](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-readfile) fills at most 64 KiB at a time. [SetFilePointerEx](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-setfilepointerex) handles signed 64-bit seeks. References consulted 29 December 2026. The original file handle stays with the publisher. Check cancellation and the source identity after the final flush. Never fall back to a named temporary file on a protected volume when the helper fails.

The [Python binding](../core/stage.py) is lazy. It checks the loaded runtime paths, exact engine and binding versions and hashes, the adapter hash and ABI, and the type, ownership and empty state of a newly allocated SWIG stream holder. No document supplies addresses, handles or DLL locations. Retain callback code through final object destruction. Explicitly detach the Windows cursor in a finally block. Waiting for Python references to expire was insufficient when an exception held an alias. Early EOF, changed length, seek failure and failed reads invalidate the result even if later calls succeed. This addresses observed compatibility and I/O errors. It does not protect against a hostile process with the user's account.

### Evidence and reproducibility

From a trusted checkout use .venv/Scripts/python -B -W error -m tools.build_stage then .venv/Scripts/python -B -W error -X faulthandler -m pytest -q tests/test_held_pdf.py tests/test_export_crash.py tests/test_extracted_pages.py tests/test_split.py. Windows 11 developer PC, Python 3.13.6, NTFS. All 18 stream checks passed including real file locks, invalid seeks, length changes, cancellation, abandoned native references and version mismatches. The 300-case intermediate group in build/held-cross.log also covered competing targets, process kills, page references and save regressions.

Independent fault trial in build/range-stream/INTEGRATED.md and integrated.log. Using a separately compiled test adapter, injected one error at each of 190 read and 212 seek positions on a 491,405-byte PDF. Both the direct and export paths rejected all 402 faults each. Of these, 285 per path otherwise matched every page comparison with no reported repair. This motivated the retained error code. Killing a child during active verification left one empty folder and zero staged bytes. The production DLL omits the test exports. These measurements used the first integration, before the final privacy and file-lock refinements.

In build/range-stream/qa/dense-range-eirsyt20 the source worker extracted pages 1,011 through 1,280 of the 11.33 GB survey under a 4 GiB commit ceiling. The generated 2,388,919,488 bytes took 6.99 seconds to export, plus 4.57 seconds to verify. All 270 images, page commands, markers and 813 active cross-references checked independently. 82 offsets exceeded 2 GiB. The original hash stayed unchanged. Peak process private memory reached 2,344.51 MiB due to page copying. A large extraction can exhaust memory. This is a single graft baseline with the new I/O adapter. Do not infer packaged performance, bounded memory or verified operation on another Windows PC.
## Protected PDF extraction status

Source after 4e816b1. Preparation reports page counts. The worker then reports cumulative bytes accepted by the native writer, followed by the number of pages checked. Output size can change during finalisation. Only successful publication triggers the final Exported message. Limited updates every 100 ms between phase boundaries avoid queuing a message per native callback. Large native operations can still delay events. A separate checked message carries byte counts up to signed 64-bit range. Existing 32-bit page counters remain unchanged. Cancellation suppresses stale progress during shutdown.

Run .venv/Scripts/python -B -X faulthandler -W error -m benchmarks.pdf_cancel on local NTFS. The offscreen Qt trial used a real child and the Cancel button on a four-sheet 35,391,658-byte PDF, with a pending rotation and encrypted recovery record. On this PC one click with 8,847,991 bytes staged reached the cancellation message in 36.9 ms. Checking-phase cancellation and cancellation with messages still queued also passed. Text controls exercised cancellation behind a thumbnail, success confirmed by pypdf, and a pre-existing destination. All six retained the source, revision, undo and journal, with no temporary directory remaining. Inspect build/status-qa.log and the independent build/range-stream/qa/pdf_cancel_final.log. The binding can print a callback traceback to stderr during intentional cancellation. The desktop displays the cancellation message. This is one host and one timing sample per interruption.

The separate [message and storage tests](../tests/test_pdf_progress.py) cover invalid event counters, large totals, rate limits, cancellation during writes and verification, callback failure and a last-moment cancellation. The [desktop checks](../tests/test_desktop.py) run a generated extraction and simulate late status during cancellation. Passed offscreen. Full integrated desktop runs still needed.
