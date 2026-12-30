# Packaged application smoke tests

## Reproduce on a Windows desktop

The test starts Reader and Editor in succession. Use the project environment with the development dependencies installed. Each pass creates a unique directory under `build/frozen/` for the source PDF, client-area PNGs and per-application JSON measurements. Run from the repository root.

```powershell
.venv/Scripts/python tests/frozen_smoke.py --samples 3 --idle 1
.venv/Scripts/python tests/frozen_smoke.py dist/XpeditePdf --empty --samples 3 --idle 1
.venv/Scripts/python -m tests.frozen_ocr dist/XpeditePdf
.venv/Scripts/python -m tests.frozen_ocr dist/XpeditePdf --create
.venv/Scripts/python -m tests.frozen_ocr dist/XpeditePdf --postcards
.venv/Scripts/python -m tests.frozen_ocr dist/XpeditePdf --scans
.venv/Scripts/python -m tests.frozen_ocr dist/XpeditePdf --find-pages
.venv/Scripts/python -m tests.frozen_ocr dist/XpeditePdf --tabs
```

The separate OCR check uses Windows UI Automation on one process ID under a temporary test profile. The generated nine-page mixed document has four scans. The test invokes the actual range, result, review and Undo controls through their accessible names. It checks for the word table, selected word preview, restored clean state, enabled Redo, byte-identical original, journal removal and normal exit. This path exercises the packaged Qt accessibility provider and recognition runtime. Independent saved text and image checks are in the source tests. Run with `--source` to exercise the Python launcher.

Use `--scans` for a rotated colour report and bilevel invoice in one TIFF. It opens the new PDF and compares the two pages with PDFium at their original 144 and 216 dpi. The post-a5483f1 version also exports both pages by keyboard to a TIFF and compares both complete 144 dpi RGB frames. The helper sends Down to the test process's visible Export dialog and checks each value before accepting the format. Selecting only the popup list item through UI Automation left the combo value at PDF on this host. Use `--create` to generate three A4 sheets, check all page sizes, verify the blank pixels and reopen the new document. The separate `--postcards` test adds the two synthetic image files in order through the native Windows picker. It checks the JPEG stream, both rendered pages against Pillow, source bytes, recovery state and process exit. Windows UI Automation on this host omits the filename field in the picker. The test addresses only the expected modal window in the launched process, with the expected initial filename or empty file input (control ID 1148). Different Windows shells may need a separate accessibility check.

To test installed binaries, provide the directory containing both executables as the first positional argument instead of `dist/PDFSuite`. Run in a logged-in session with a working window manager. Avoid rebuilding or replacing binaries during measurement. Keep desktop tests and UI Automation runs sequential.

The generated document is a three-page ReportLab fixture with a Unicode filename and three distinct coloured rectangles on the first page only. The test launches each binary from outside the source directory. It locates a visible top-level window by the launched PID and expected title, sends a bounded [WM_NULL responsiveness probe](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendmessagetimeoutw) and checks the main page using [PrintWindow](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-printwindow) into a [DIB section](https://learn.microsoft.com/en-us/windows/win32/api/wingdi/nf-wingdi-createdibsection). Win32 references accessed 28 December 2026.

All three swatches must appear outside the thumbnail area on the initial and settled frames. The document process must be present. The test rechecks responsiveness, closes its own window, requires normal process-tree exit and compares the source bytes. The empty-window case checks responsiveness and capture without a document. The harness does not use global clicks, input injection, a full-screen capture or a process-name kill.

## First portable build, 28 December 2026

Both executables passed launch, display and shutdown checks from `dist/PDFSuite` on the development host. This was an interim PyInstaller build labelled `2b56f2b` including uncommitted application code. The exact binary hashes below distinguish it from later builds. No clean-machine installation, update or Windows 10 claim follows from this run.

Windows 11 x64 build 22631, Intel Core i9-12900KF, 64 GiB RAM. The captured client was 1200 × 850. Each mode used one warm-up and three measured launches. All figures are median / nearest-rank p95. Here p95 is simply the worst of three warm samples. Other development activity continued on the machine.

| Case | Process start to responsive window, ms | Process start to captured frame, ms | Settled WM_NULL, ms | Main RSS, MiB | Tree RSS, MiB |
|---|---:|---:|---:|---:|---:|
| Reader empty | 237.16 / 253.69 | 290.82 / 294.67 | 0.06 / 0.07 | 67.24 / 67.25 | 67.24 / 67.25 |
| Editor empty | 236.90 / 254.39 | 299.91 / 308.37 | 0.06 / 0.10 | 67.27 / 67.49 | 67.27 / 67.49 |
| Reader with PDF | 238.19 / 253.99 | 466.99 / 495.34 | 0.07 / 0.08 | 71.74 / 71.74 | 128.40 / 128.42 |
| Editor with PDF | 239.46 / 239.78 | 468.51 / 478.99 | 0.08 / 0.14 | 72.11 / 72.47 | 128.88 / 129.14 |

The clock starts immediately before process creation. The first probe is an approximation of window readiness. Capture includes polling, image transfer and marker verification. These measurements combine launch and document processing, so they cannot establish open-request-to-legible-page latency. Physical display timing and refresh rate were not measured. One second after saving the first capture, the harness sampled working set using psutil. Tree RSS sums all processes and can double-count shared pages. The loaded cases each used two processes. These short samples do not establish long-term idle CPU, a cold start or peak memory.

Reader missed the 100 ms warm launch and 50 MB memory targets in this sample, even with no PDF. Manual inspection of the settled images found a blank page number and clipped thumbnails in the interim build. The main document text and colour blocks were visible in both modes. The automated marker test alone cannot detect toolbar or sidebar problems.

Local evidence is in `build/frozen/smoke-nd8qlwfc/` for the 2,763-byte document and `build/frozen/smoke-dxn7_n5f/` for the empty window. For example, inspect `Reader-1-settled.png`, `Editor-1-settled.png` and the corresponding application JSON files. The evidence folders are ignored by Git.

```text
15da31b8b34038f42e2888826abd749e5b4e04be602f85e18cd1e6db48d64ce7  Reader.exe
7cbf834735d42b06dd5d6f9486458f8723fae17137f38c485803d68bda417876  Editor.exe
322fc88a4286fdfdf72c904118cb50b0486ecf4ab19269f47a356d7f78e8b01e  files.sha256.json
```

## d782637 follow-up

Rebuilt after correcting the page field and viewport-only thumbnails. Inspected build/frozen/smoke-0hrc985v/Editor-1-settled.png. The page number, three previews and the three colour markers appeared correctly. Both executables also passed the installed launch case from a Unicode directory, see [test report](TEST_RESULTS.md) and [updated measurements](PERFORMANCE.md).

## Matching pages

Run `--find-pages` in an isolated test profile with Windows accessibility enabled. Reader opens a synthetic 100,000-page fixture. The test invokes Find, searches for ID09999, checks the count of ten, filters from 99995, checks the sixth match and activates Go to page. It requires the matching text status on page 99,995. On exit it checks the source bytes and empty recovery state. Use `--source --find-pages` for the development tree. Run separately from Qt desktop pytest sessions.
Run `--dense PATH` only on the full fixture from [DENSE_RESULTS.md](DENSE_RESULTS.md). The harness independently checks its structure, hashes the entire document before and after and expects all 1,280 results. It filters to page 1,215 where the image begins beyond 10 GiB. This optional check needs the generated file outside the application and does not ship it in the sample kit.
## Repeat the packaged desktop checks

From the repository root on an interactive Windows desktop, with the complete dist folder in place, run

```powershell
.venv/Scripts/python -u packaging/installer/workflows.py
```

This combines the individual checks above plus installer launch, integrity, occupied-folder refusal and removal. It runs each workflow on the portable build, then on a temporary installation with registration disabled. To add the large-file workflow, supply `--dense PATH` with a previously generated large image dossier. The suite opens visible application windows and native dialogs. Run separately from GUI pytest and timing probes. The combined runner was added after the ea83014 ZIP. The underlying test and installer scripts are in that ZIP.

## Two startup paths

Use `--tabs` in tests.frozen_ocr to pass two distinct PDFs to Reader. Verify navigation to page two, select the second document through Windows UI Automation, search October and check both matches. Return through Tabs and windows > Close tab and check page two in the first document. The test compares both input hashes and expects clean process exit. The per-tab cross was unavailable in the UI Automation tree on the development host. The menu displays its shortcut as part of the accessible name. Explicitly dismiss its popup before closing the document. A first trial with a blocking popup timed out on exit.
## Local translation pack

Run `python -m tests.frozen_ocr dist/XpeditePdf --translate` after staging the optional language pack in .deps/translation/v1. Allow 306 MB of extra temporary disk space. The test makes a project-local copy of that pack under an isolated LOCALAPPDATA folder. It opens a generated three-page bulletin, chooses English to Spanish and checks the current-page dialog through the Windows accessibility grid. Check one source and translation pair including the figure 125, close review and choose bilingual HTML for the default page range. It checks the PDF digest before and after, the ordering, labels, exact English source lines, expected Spanish words and numbers per section, journal cleanup and process exit.

The additional translation QA follows archive 5b6df7b. For the original 5b6df7b binaries use the export-only test from commit 9217c55. The subsequent test expects the updated content prompt and two-column grid. Use `python -u packaging/installer/workflows.py --translate` to include it in both sets of desktop checks. The optional pack itself is excluded from downloads of the application. This test does not disable networking at OS level or evaluate translation fluency.
