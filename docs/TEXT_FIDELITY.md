# Direct text replacement in a project brief

## Try the Riverwalk sample

The [generator](../benchmarks/typeproof.py) draws a fictional two-page design brief with a vector map, a landscape schedule, two outline entries and links between the pages. No external artwork or fonts are required. Run from the repository root in PowerShell.

```powershell
.venv/Scripts/python -m benchmarks.typeproof
.venv/Scripts/python -m apps.reader.main "build/examples/Riverwalk brief.pdf"
```

1. Choose **Edit**. On page 1, use **Find**, enter **October**, choose **Next**, then **Select match** once. Only the teal **October** under **Target opening** should be selected. Leave the adjacent year unselected.
2. Choose **Replace text**. Check for Times-BoldItalic at 25 pt. Enter **August** and choose **Preview**. Check the colour, size and alignment with **2026**, then choose **Apply**.
3. Undo and redo. Use **Save copy** with a fresh filename. Reopen that file. The year should stay in position and the map should look unchanged.
4. Search the copy for **October**. Three instances should remain, one in the planting notes and two on page 2. Check both bookmark destinations. Use a PDF viewer with internal link support to check the two footer links. Reopen the original and check that all four instances remain.

The optional folder argument changes where the generator writes the file. It reuses identical output and refuses to overwrite a changed file. The sample in this run was 12,852 bytes with SHA-256 `3a4cdb0ed908dcb24c12b9eded2fa5eea9882ef6c296a80875913797f9568000`.

## Editor controls on Windows

The [UI Automation check](../tests/frozen_ocr.py) opened its own private sample in the source Editor. It found two October matches on page 1, selected the first and verified the dialog text, Times-BoldItalic at 25 pt and ink #006060. After **Preview**, the crop control and retained size appeared. **Apply** marked the document dirty and searching found August once on page 1. **Undo** restored both October matches and enabled redo. The application exited normally with unchanged original bytes and an empty recovery folder. The source run passed in 2.68 s.

```powershell
.venv/Scripts/python -m tests.frozen_ocr --source --text
```

Run this separately from Qt tests. Omit `--source` to check the packaged Editor, optionally passing its directory. The harness addresses only controls belonging to its own process using Windows automation patterns. It sends no simulated mouse or keyboard input. See [the dialog review](TEXT_CHOICE.md) for preview rendering and font substitution tests.

## Independent checks

Run the [engine tests](../tests/test_text_fidelity.py) and benchmark with the project virtual environment. Each test and benchmark run uses a private Windows recovery profile.

```powershell
.venv/Scripts/python -m pytest -q -W error --tb=short tests/test_text_fidelity.py
.venv/Scripts/python -m benchmarks.typeproof --samples 20
```

The tests select a word from the engine's rendered page, edit it through `Session.edit`, save a new file and compare the untouched source bytes. ReportLab typesets a separate expected PDF. PDFium renders both *saved* and expected pages in RGB at 144 dpi, and every pixel must match. Both PDFium and strict pypdf compare the extracted words in sequence, ignoring whitespace differences. pypdf also checks the font name and point size of each non-space character, page boxes, rotation, document information, outline titles and destinations, and internal links with their rectangles.

On 28 December 2026, the original 51 cases against `499130a` produced 50 failures. The expanded suite had 81 failures out of 82 against the same engine from the archived `7c05f2d` build. Only cancellation passed. In the unrotated permit cases, all twelve faces together differed from the independent references at 16,434 pixels. pypdf returned the year after the suffix as `Permit  filed2026`. The revised implementation returned `Permit 2026 filed` with zero differing pixels across all twelve. The local diagnostic reports are under `build/typeproof/permit-mad406t0` and `build/typeproof/permit-vcw8eow8`.

The expanded suite passed **82 tests in 3.48 s** on the revised source. Ruff formatting and lint checks passed. The tests cover four variants each of Helvetica, Times and Courier, including bold and italic or oblique combinations.

| Check | Cases | What must survive |
|---|---:|---|
| Change 2025 to 2026 in one run at 18 pt on a tinted panel | 48 | Both neighbours, the coloured text and the rule, across 12 faces and page rotations 0°, 90°, 180° and 270° |
| Replace October between two words over a striped RGB image | 24 | August keeps its size. September fits within the available width. The image, vector rule and both neighbours match a reference drawn at three fixed origins using ReportLab font metrics. |
| Replace October in a PDF `TJ` text array | 6 | Both replacement lengths preserve spacing adjustments in the middle or at the beginning of the array. An isolated word also works. Reopen the saved copy, edit the new word and undo. |
| Change café to côté | 1 | Correct accents and adjacent words in Courier-BoldOblique |
| Replace four digits with seven | 1 | Excessive shrink is refused, preserving state and leaving no recovery entry |
| Recover the Riverwalk edit after closing without saving | 1 | Reopen the original, load the Windows journal, save, undo, save, redo and save. Every copy must match the corresponding two-page reference. |
| Cancel after the candidate changed | 1 | No active revision or recovery change. A subsequent saved copy matches the original. |

The array tests caught a cross-viewer bug. In an early revision a font change after `[(Case )90 <>] TJ` left an empty string after the positioning adjustment. MuPDF reported the expected glyph origins while PDFium drew the replacement and the following word 1.62 pt too far right. In Helvetica at 18 pt, the first visible stroke of the following word started at 155.288 pt instead of 153.668 pt. Omitting the empty string restored the exact pixels. An additional local probe on all 12 faces with both replacement lengths confirmed the fix. The before and after files are in `build/typeproof/array-bwscwzls` and `build/typeproof/array-gxqjje7k`.

## Measured cost

Windows 11 x64 build 22631, Core i9-12900KF, 64 GiB RAM, CPython 3.13.6, PyMuPDF 1.28.2, pypdfium2 5.16.1, pypdf 7.4.2, ReportLab 5.2.0 and Pillow 13.0.0. Source runs on a warm local filesystem during concurrent development. The prior engine came from the preserved `7c05f2d` build tree. The following commit `499130a` changed documentation and a benchmark only. The final measured run used `typography.py`, `text_stream.py` and `engine.py` with SHA-256 prefixes `505c0595`, `0e7e0bc0` and `721d8499`.

One warmup precedes 20 measured, independently opened sessions per version. Each edit starts after opening the unchanged brief, rendering and selecting the first October. The edit timer includes validation, candidate replay and writing the recovery record. Save includes normal copy publication and verification. The combined interval ends when save returns. Source bytes, pixels and word order are checked outside those intervals. Values are median / nearest-rank p95 milliseconds.

| Engine | Edit | Save | Combined | Copy bytes | Exact pixels and words on both pages |
|---|---:|---:|---:|---:|---:|
| Prior | 19.327 / 20.062 | 8.712 / 12.272 | 28.398 / 32.120 | 28,305 | 0/20 |
| First implementation | 47.560 / 50.377 | 8.536 / 10.031 | 56.400 / 62.510 | 10,918 | 20/20 |
| After validation, kerning fix and removal of duplicate parsing | 40.472 / 41.653 | 8.239 / 12.997 | 48.791 / 53.464 | 10,918 | 20/20 |

The prior implementation placed August after the footer in both parsers. The first page differed from the expected PDF at 3,631 pixels within the half-open box [92, 876, 252, 923). Page 2 matched. Both new versions matched the 1,224 × 1,584 and 1,584 × 1,224 pixel pages in every trial.

Profiling four edits in the first implementation placed 45% of cumulative edit time in eight calls to `text_stream.locate` across preparation and replay. The final measured version resolves the operator and font metrics on the candidate document, retaining the check against the selected text. The median edit and save took 7.609 ms less than the first implementation and 20.393 ms more than the prior engine.

The benchmark writes `report.json`, the source, an independently generated `expected.pdf` and the saved copies into a new directory under `build/typeproof`. Local evidence in table order is in `proof-lcdgsu64`, `proof-xxs8ktcd` and `proof-en23oe1d`. Each report includes environment versions, source hashes, individual timings, per-page pixel differences and extraction checks. The command exits unsuccessfully if either parser's word sequence or any rendered pixel differs.

This evidence covers selected horizontal text on generated pages, including rotated sheets. It does not establish general paragraph reflow, arbitrary text transformations, all fonts or scripts, clean-machine behaviour, packaged UI timings or secure redaction. Use a separate redaction workflow for confidential content.
