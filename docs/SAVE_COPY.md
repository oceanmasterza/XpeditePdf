# Save Copy under interruption and at large offsets

29 December 2026. Source after 5011d41. Original files remain read-only. Choose a new path for every save. These tests use generated documents in a developer Windows 11 Pro x64 environment. Earlier packages through 78c3c3a should be used only for reading at 10 GB and above.

## Local storage and process loss

On fixed local NTFS with hard-link support the writer opens a temporary file beside the chosen destination, in a new private folder. Windows removes the temporary name when the last handle closes. Writing to a pathname would let MuPDF replace that file. Instead a 128 KiB MuPDF output buffer feeds the open handle. Large streams can bypass this buffer. The callback borrows a read-only view only for the duration of a synchronous write. Callback errors, short writes and cancellation abort the save. The buffered output borrows state from the PyMuPDF adapter until the wrapper is destroyed. Pinned to PyMuPDF 1.28.2. Recheck callback ownership, options and output fidelity on upgrades.

The worker reopens the staged data for structural checks. Below 2 GiB it uses a read-only memory map and MuPDF. At or above 2 GiB it passes the open file to [pypdf 7.4.2 in strict mode](https://pypdf.readthedocs.io/en/stable/modules/PdfReader.html). Different text engines can choose different line breaks. Compare the sequence of OCR words exactly across parsers and the full extracted string within the same parser. Keep case, numbers and punctuation. Reject mismatches. No automatic repair.

After verification and fsync, the writer rechecks source identity, cancellation and the staging file identity. A [new hard link](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-createhardlinkw) on the same volume publishes the checked bytes without replacing an existing file. See [volume support](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-getvolumeinformationbyhandlew) and [temporary file behaviour](https://docs.python.org/3.13/library/tempfile.html#tempfile.NamedTemporaryFile). Only an empty private staging directory is removed on this path. No retry on a failed link. The original, undo history and encrypted checkpoint remain available until publication. An interrupted worker may leave an empty staging folder. Another open handle can delay deletion. A protected name is not secure erasure or a defence against another malicious process running as the same user.

Other filesystems use same-volume staging with no-replace publication. A crash can leave temporary bytes on that path. Creation, extraction and ordinary exports still use separate cleanup. Hard links and deletion can behave differently on network drives, synchronised folders and third-party filesystems. No power-loss guarantee. Check the chosen output before repeating a save after any crash.

| Forced exit in a synthetic worker | Published output | Encrypted edit checkpoint |
|---|---|---|
| Mid-write | Absent | Recovered and saved successfully |
| Just before publication | Absent | Recovered and saved successfully |
| Immediately after publication | Valid | Recovered and saved successfully |
| After clearing the journal | Valid | Absent |

The previous path stranded a readable 3,414-byte PDF before publication. All four new cases left no staged PDF. Strict independent checks covered three pages, text, rotation, highlights, an image, original bytes and locks. Additional tests reject changes during the last flush, an existing destination, disk errors, header shifts and short writes. An unrecognised neighbouring file survives cleanup. Separate tests compare PDF 1.6 and 1.7 attachments, metadata, existing marks, new highlights, IDs, media and rotation, independent rendered pixels and the entire saved byte sequence outside the trailer ID. See tests/test_publish_crash.py, test_guard_reference.py and test_snapshot.py.

## Correct large offsets

The [PDF reference, sections 3.4.3 and 3.4.7](https://opensource.adobe.com/dc-acrobat-sdk-docs/pdfstandards/pdfreference1.5_v6.pdf#page=92) specifies fixed-width classic rows and the cross-reference stream alternative. The default writer emitted 447 rows of 21 bytes instead of 20 for a real 11.33 GB uncommitted trial. A separate simulated offset test of the object-stream option showed only four offset bytes. Do not enable that alternative without repeating the high-offset checks.

`core.large_xref` is restricted to a staged full save emitted by the pinned writer. When a table starts at 10,000,000,000 bytes or later, validate object order, generation, free links, header addresses and the generated trailer. Accept one full section only, preserving the original document body and recognised Root, Info and ID entries. Emit a PDF 1.5 or later cross-reference stream with one type byte, eight offset bytes and two generation bytes, including its own record. The table spills to a temporary file above 4 MiB. Abort on unsupported versions, unfamiliar structures, interrupted writes or a bad reference. The writer never rewrites an input file. Creation, extraction and splitting invoke the same tail check before their own verification.

Reopening an 11.33 GB memory-backed PDF with MuPDF 1.28.2 produced a native access violation. Both the initial and traced worker exited before publication. The OS removed both staging files. The error reproduced with the original bytes opened via an isolated memory stream. Ordinary path-based reading worked. This is why the large protected path uses a separate parser.

### Real document trial

The generated survey from DENSE_RESULTS.md contains 1,280 separate uncompressed RGB sheets. The source had 11,325,223,166 bytes and SHA-256 f810d982b72f946e5e5124dbe4af61271f2d6feec1880586ebf6d88fdb1d7a63. Rotated only the last page clockwise and called Session.save with the protected writer. In one run before the additional all-object header precheck, saving took 11.80 s. Process peak working set was 65.34 MiB. The 11,325,189,983-byte result had SHA-256 ee8412c68838fd460d7e19a43e7281dd55037b003bd5ce9c4da22812453cbbff. The original retained its identity and digest.

MuPDF reopened the output by path without repair, with page 1,280 at 90 degrees and ID001280 intact. The verification harness separately decoded the stream and checked all 3,844 live object offsets, including 448 at or above ten billion bytes. Strict pypdf checked references, all page geometry, all content commands and rotation. The SHA-256 of each of the 1,280 full RGB images matched the corresponding original. No large-file PDFium, Acrobat or general fidelity claim. See build/guard-11gb.log, build/guard-11gb-trace.log, build/guard-11gb-output2.log, build/guard-11gb-all.json and build/guard-11gb-bytes.log.

~~~powershell
.venv/Scripts/python -m benchmarks.verify_dense_copy ORIGINAL_SURVEY.pdf ROTATED_LAST.pdf --all-images
.venv/Scripts/python -W error -m pytest -q tests/test_large_xref.py tests/test_publish_crash.py tests/test_snapshot.py tests/test_guard_reference.py
~~~

## Save performance

Warm filesystem on the same development PC, local NTFS, 64 GiB RAM and Intel Core i9-12900KF. Five paired measurements per document with alternating order after an excluded pair. Each arm launches a fresh worker. Times cover Session.save on an unchanged revision, including verification and publication. Process startup, opening and independent validation are outside the timer. Peak working set spans process start through save. At five samples p95 is the maximum.

| Fixture | Path writer median / p95 ms | Protected writer median / p95 ms | Median peak MiB, path / protected |
|---|---:|---:|---:|
| Library report, three pages | 9.25 / 9.41 | 4.84 / 5.10 | 49.86 / 49.94 |
| 12 uncompressed image pages | 101.23 / 104.30 | 63.98 / 64.87 | 53.69 / 53.78 |
| 100,000 text pages | 1,266.84 / 1,329.34 | 1,124.46 / 1,125.37 | 157.04 / 178.91 |

All input hashes, output page counts and exact PDFium RGB values for first, middle and last pages matched. The 100,000-page protected case used about 22 MiB more peak memory. Median save CPU was 703.125 and 625 ms respectively on the large text input. Small saves can show zero ticks. The first unbuffered stream trial took about 4.26 s for 100,000 pages. See build/guard-perf.log, build/guard-native.log and build/save-perf/run-463w1oua/results.json. The paired run preceded the large-offset checks and independent parser route. None of these three fixtures reaches those thresholds.

~~~powershell
.venv/Scripts/python -W error -m benchmarks.save_copies --samples build/owner-78c3c3a/Samples --pairs 5
~~~
## Packaged Editor, ec8dc63

On 29 December 2026 the portable Editor opened survey.pdf, found ID001280, rotated page 1,280, chose a new destination in the native file picker and saved with the protected staging filename visible. UI Automation verified the clean title and current page before closing the application. The first PowerShell check incorrectly treated the absent process exit code as failure. The updated test waits on the original Python process handle for the authoritative result. PowerShell again observed a blank exit field. The second run recorded exit code 0, an empty recovery profile and no staging folder. No app code changed between those runs.

Both output files were independently checked page by page against the original, including all RGB bytes and all object offsets. The original hash was unchanged. All output bytes matched between the two runs after excluding the trailer ID array. File SHA-256 differed because new identifiers were generated. The second result was 0fff2433e0e3c3ab39f9b37d62ca93049372bf3850d203c29e575f5175af7618. See build/editor-dense{,2}-ec8dc63.log, build/equal-ec8dc63.log and build/save-trial/run-rwvz5zrk and run-3lyl2m40. Only the proof data is retained. Use the repository harness after the archive revision and an unlocked desktop.

~~~powershell
.venv/Scripts/python -B -u -W error -m tests.frozen_dense_save build/fixtures/dense-odjfgdha/survey.pdf --bundle dist/XpeditePdf
~~~
## Packaged Editor 45d8fe1

On 29 December 2026, run .venv/Scripts/python -B -u -W error -m tests.frozen_dense_save build/fixtures/dense-gvhi1pwq/survey.pdf --bundle dist/45d8fe1/PDFSuite. The generated 11,325,223,166-byte document retained SHA-256 f810d982b72f946e5e5124dbe4af61271f2d6feec1880586ebf6d88fdb1d7a63. Packaged Editor saved an 11,325,189,983-byte PDF with only page 1,280 rotated 90 degrees clockwise. The independently checked copy had SHA-256 2009a70e7fcd3ad4a8b13f03859e812adf951331952ba0b994b57e9c62887825. All 1,280 RGB payloads matched, with 3,844 active objects and 448 offsets at or beyond byte 10,000,000,000 in each document. Exit code zero. No discarded edit, recovery journal or staging folder. See build/editor-dense-45d8fe1.log and build/save-trial/run-3xmxcqd4/verified.json.
## Packaged Editor 75342d6

29 December 2026. Repeated the preceding command with --bundle dist/75342d6/PDFSuite. The original 11,325,223,166 bytes still hashed to f810d982b72f946e5e5124dbe4af61271f2d6feec1880586ebf6d88fdb1d7a63. The 11,325,189,983-byte copy had SHA-256 63a47b63addd68eacc2dd72063dc6eae56a413adbfdbc8007805e00f0efaca6b. Only the final page rotated 90° clockwise. All 1,280 full image payloads, content commands and offsets passed independent checks. Each file contained 3,844 active objects, including 448 at or beyond byte 10,000,000,000. Exit code zero, clean temporary storage and recovery profile. The large generated copy was removed after rechecking the full digest, file ID, path and single link. See build/editor-dense-75342d6.log, build/save-trial/run-1ihye30m/verified.json and build/retire-75342d6.log.
