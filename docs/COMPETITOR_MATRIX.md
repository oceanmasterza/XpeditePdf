# Workflow comparisons and test priorities

Research snapshot, 28 December 2026. All links were accessed on that date. The matrix records publisher claims. A separate [paired launch trial](#paired-launch-trial) measured the installed SumatraPDF 3.5.2. No new competitor software was installed. A release number identifies a reference point in the publisher's history. Rolling guides may cover different editions. Verify the actual build, licence tier, plug-ins, language packs and offline behaviour before running comparisons.

**Evidence key**. H means an official guide describes the operation. M means a product page, plan, release announcement or older guide describes it. Both refer only to what is documented. Blank coverage outside the selected workflows means unknown. No code or assets from comparison products are included.

## Workflow matrix

Every entry in the final column is an open gap in demonstrated parity. Use the linked [acceptance tracker](PRODUCT_REQUIREMENTS.md) for the current state of individual features. A local pass still requires a matched comparison before claiming a win.

| Workflow | Documented reference behaviour | What to measure or improve in Reader and Editor |
|---|---|---|
| Read, navigate and mark up | SumatraPDF exposes keyboard commands and multiple views. Okular offers multiple note and highlight tools. PDFgear combines search and range printing. | R01–R10. Count actions from Explorer to a highlighted search hit and into editing. Compare launch, legibility, latency during scrolling, memory and state loss on a long manual. |
| Edit existing content | Acrobat reflows text inside a resized box. Foxit and PDFgear offer text and image edits. Inkscape surfaces import choices for each font. Draw has printable layers. | A03–A12. Replace a phrase with a longer one beside a diagram. Replace one instance of a reused image. Inspect search results, clipped glyphs, page resources and changes outside edited areas. Show font substitutions before committing. |
| Rearrange and compare | PDF Arranger supports page selection by pattern, drag, copy, crop and resize. PDF-XChange Editor Plus summarises document changes. Acrobat allows ranges and different document types. | B01–B09. Reorder a mixed-size set by keyboard and pointer. Reopen to check destination pages, labels, fields and links. Count missed and false changes in a revised contract. |
| OCR scans and correct errors | FineReader links uncertain results to corrections. NAPS2 supports language selection and deskew. PDF-XChange offers an extra OCR engine in Plus. | D01–D08. Time recognition and correction separately. Check accuracy and geometry on a rotated bilingual invoice, including uncertain numbers and units. Prevent duplicate text on mixed scans. |
| Translate | UPDF documents a bilingual export and OCR step. PDFelement describes matching clauses across languages. Adobe routes translation to Express and warns that some scanned, large or complex files can be skipped. | E01–E08. Run disconnected. Report missing pages, text clipping and mismatched numbers independently from human quality scores. Link every translated region back to its source. |
| Convert and extract | Nitro handles page ranges and OCR during Office conversion. PDFelement exports form data to CSV. PDFgear offers Office batch conversion. | C01–C18, F03. Count editable paragraphs, correct cell types, retained figures, accessible structure and round-trip differences in independent office and image applications. |
| Forms, trust and disclosure | PDF-XChange Plus identifies fields. Foxit's guide includes accessibility fixes. Okular documents signature verification. Acrobat advertises redaction. | F01–F06, G01–G06. Compare field geometry and saved appearance with stored values. Test offline trust reporting. Block a redaction if independent verification cannot establish removal. |
| Drawings, accessibility and print | Revu handles regional scales and overlay alignment. Acrobat exposes colour controls, print preflight and object editing. | H01–H08. Measure two viewports with different scales. Introduce a displaced revision and a missing colour profile. Compare validation findings against known faults, print output and reading order. |
| Batch work | FineReader has Hot Folder. Nitro documents task sequences. Stirling PDF describes folder, manual and scheduled sources. | I01–I06. Kill a job at a file boundary, restart, test colliding names and nested output folders. Count duplicate, lost and misrouted files plus time to diagnose failures. |
| Optional assistance | Foxit describes local AI options. UPDF includes document questions. PDFelement links agreement concerns to source text. | J01–J05. Verify citations on contrived conflicting clauses. Reject document-embedded instructions, preserve the original and test ordinary tools with all models removed. |

## Evidence by product

| Product and version reference | Evidence and scope | Confidence |
|---|---|---|
| Adobe Acrobat Pro, [Continuous 26.003.22210](https://www.adobe.com/devnet-docs/acrobatetk/tools/ReleaseNotesDC/continuous/dccontinuousdec2026qfe.html) | [Pro feature list](https://www.adobe.com/acrobat/acrobat-pro.html), [text boxes](https://helpx.adobe.com/acrobat/desktop/edit-documents/edit-text-in-pdfs/adjust-text-boxes.html), [comparison settings](https://helpx.adobe.com/acrobat/desktop/share-and-review-documents/review-documents/compare-documents.html), [Express translation and exclusions](https://helpx.adobe.com/acrobat/desktop/edit-documents/enhance-pdfs-with-adobe-express/translate-pdf.html), [print tools](https://helpx.adobe.com/acrobat/using/print-production-tools-overview-acrobat.html) | H for guides, M for feature list |
| Foxit PDF Editor, [2026.2.2.39862](https://www.foxit.com/pdf-editor/version-history/) | [Plan comparison](https://www.foxit.com/pdf-editor/pricing/), [Windows accessibility workflow](https://www.foxit.com/resource-hub/user-guide/foxit-pdf-editor-for-windows/document/), [2026.2 announcement](https://www.foxit.com/company/press/12241/) | H for guide, M for plan and AI |
| PDF-XChange Editor and Plus, [11.1.2.0](https://www.pdf-xchange.com/product/pdf-xchange-editor/history) | [Editor Plus features](https://www.pdf-xchange.com/index.php/product/pdf-xchange-editor/features-group/90/features). The version history also identifies CMYK JPEG, vector print and booklet preview regression cases worth testing. | M |
| Nitro PDF Pro for Windows, [26.4.4.1](https://www.gonitro.com/documentation/release-notes) | [Word](https://www.gonitro.com/user-guide/pro/article/convert-pdf-to-microsoft-word), [Excel](https://www.gonitro.com/user-guide/pro/article/convert-pdf-to-microsoft-excel), [older batch guide](https://www.gonitro.com/user-guide-old/pro/article/batch-processing). The release log suggests testing Unicode profile paths and Windows contrast themes. | H for conversion, M for batch |
| ABBYY FineReader PDF 16 | [Hot Folder](https://help.abbyy.com/en-us/finereader/16/user_guide/hotfolder/), [OCR verification guide, pp. 223–224](https://pdf.abbyy.com/media/w52judlj/users_guide_en.pdf#page=224), [compare two file types](https://pdf.abbyy.com/how-to/compare-documents/) | H for documented operations, edition to verify |
| Wondershare PDFelement, [13.0.0](https://pdf.wondershare.com/whats-new.html) | [Windows guide](https://pdf.wondershare.com/guide/pdfelement-windows.html) covers objects, forms and batch tasks. Release notes describe bilingual review. | H for guide, M for bilingual review |
| Bluebeam Revu 21 | [Page scale and viewports](https://support.bluebeam.com/revu/how-to/set-the-page-scale-on-drawing.html), [compare and overlay](https://support.bluebeam.com/revu/features/compare-documents-vs-overlay-pages.html). Check plan restrictions on scale application. | H |
| UPDF, [3.0](https://updf.com/whats-new/) | [Translation guide](https://updf.com/knowledge/translate-pdf-files/) distinguishes a passage, a scan and bilingual output. | H for guide, M for release notes |
| PDFgear, Windows 10/11, unversioned guide | [Windows feature overview](https://www.pdfgear.com/pdfgear-for-windows/). Record executable version before comparison. | M |
| SumatraPDF, 3.7 documentation | [Tabs and windows](https://www.sumatrapdfreader.org/docs/Tabs-and-windows), [keyboard and command palette](https://www.sumatrapdfreader.org/docs/Keyboard-shortcuts). Some commands are version-specific. | H |
| Okular, 26.08 release reference | [KDE features and releases](https://okular.kde.org/) describe annotations and signature tools. Verify Windows backend availability. | M |
| PDF Arranger, 1.14.0 manual | [Selection, page operations and transfer across windows](https://github.com/pdfarranger/pdfarranger/wiki/User-Manual) | H |
| Stirling PDF, [3.6.3](https://github.com/Stirling-Tools/Stirling-PDF/releases) | [Processor pipelines](https://docs.stirlingpdf.com/Processor/Pipelines/), [server folder scanning](https://docs.stirlingpdf.com/Server/Storage/Folder-Scanning/). These are distinct deployment paths. [Repository licence](https://github.com/Stirling-Tools/Stirling-PDF/blob/main/LICENSE) identifies component exceptions. | H for guides, edition to verify |
| LibreOffice Draw, 26.2 | [Draw guide](https://books.libreoffice.org/en/GS262/GS26207-GettingStartedWithDraw.html) describes image editing, layer print settings and PDF export. Preservation of imported PDF objects needs a separate test. | H |
| Inkscape, 1.3 import redesign | [Font handling](https://wiki.inkscape.org/wiki/index.php/Release_notes/1.3), [multipage PDF import and export](https://wiki.inkscape.org/wiki/Multipage) | H for documented versions |
| NAPS2, [8.6.1](https://www.naps2.com/download) | [Multilingual OCR](https://www.naps2.com/doc/ocr), [deskew and scanning cleanup](https://www.naps2.com/doc/editing), [batch scan](https://www.naps2.com/doc/batch-scan) | H |

## Image import, 28 December 2026

Adopted ordered image selection and explicit movement controls informed by [PDF Arranger](https://github.com/pdfarranger/pdfarranger/wiki/User-Manual). The [converter trial](DECISIONS.md) compared MuPDF, Pillow with MuPDF and the default img2pdf library under one harness. The [saved-copy review](CREATION_REFERENCE.md) checked output order, DPI and orientation, including EXIF mirrors. These library measurements do not establish an application performance win. Run the same fixtures through desktop applications before comparing usability or throughput.

## How to close a comparison

1. Start with Acrobat Pro and SumatraPDF on the same Windows device as the suite. Use legally available builds. Record exact versions, settings, display, device, cache state, fixture hashes and sample counts. Use generated documents. Do not upload private files or enable cloud workflows without consent.
2. Alternate run order, match zoom and rendering scale, separate startup from opening, measure median and p95, peak process-tree memory, idle CPU and frame times. Store raw results alongside the performance report. Record visual errors and accessibility failures even if a faster run wins on time.
3. For each row record competitor and suite results, unit, lower or higher preference, variation, known limitations and a reproducible case. Mark outcomes ahead, behind, indistinguishable or unverified individually. Keep failed tests and inaccessible features visible. Only the single-document launch trial below has matched results.

## Importing a series of scans

The [NAPS2 command line](https://www.naps2.com/doc/command-line) documents ordered image import and conversion. The desktop [TIFF controls](TIFF_CHOICE.md) keep each file together, indicate one page per frame and preserve frame order. Confirmed order with a JPEG, a two-frame TIFF and a PNG in the same job. No application-to-application speed measurement. Compare visible results on real multi-feed scans, mixed resolutions and damaged final pages next.
## Paired launch trial

### Build 46f6017 on 29 December 2026

Repeated the alternating warm trial after checking the installed comparison executable's signature and exact SHA-256. Ten measured pairs after warm-up. See build/paired-startup/pair-k4t301va/results.json and build/paired-46f6017.log. Median / p95 and median within-pair differences are separate calculations.

| Measure | Reader | SumatraPDF 3.5.2 | Reader minus SumatraPDF |
|---|---:|---:|---:|
| Responsive window, ms | 195.39 / 208.74 | 65.23 / 74.85 | 129.47 |
| Verified colours, ms | 322.66 / 331.04 | 113.51 / 124.66 | 200.89 |
| Working set, MiB | 127.77 / 129.01 | 30.86 / 30.93 | 96.94 |
| Private committed, MiB | 89.03 / 90.48 | 11.82 / 11.88 | 77.20 |

SumatraPDF led on both latency measures and memory. Screen capture and colour detection are included in the second latency. The result differs from the five-repeat standalone trial. Investigate process startup, first page preparation and display timing separately. No measured comparison against Acrobat Pro.

### Build 55b0756 on 29 December 2026

Ten alternating warm pairs under the protocol below. Binary identity and signature checked before launch. See build/paired-startup/pair-n3eeb91u/results.json and build/paired-55b0756.log. Values are median / p95, followed by the median paired difference.

| Measure | Reader | SumatraPDF 3.5.2 | Reader minus SumatraPDF |
|---|---:|---:|---:|
| Responsive window, ms | 195.74 / 216.47 | 70.05 / 99.84 | 126.62 |
| Verified colours, ms | 276.22 / 326.08 | 120.03 / 170.78 | 154.35 |
| Working set, MiB | 127.68 / 128.12 | 30.74 / 30.82 | 96.91 |
| Private committed, MiB | 89.07 / 89.35 | 11.79 / 11.89 | 77.24 |

SumatraPDF showed the colour patches first in all ten measured pairs. Investigate Reader process startup and presentation latency separately. No equivalent Acrobat result.

### Build 75342d6 on 29 December 2026

Ten alternating warm pairs on the same PC using the same generated three-page file, verified colour patches and one idle second. The setup is below. See build/paired-startup/pair-_0fuwqlj/results.json and build/paired-75342d6.log. Each pair of figures is median / p95. The final column is the median of paired differences.

| Measure | Reader | SumatraPDF 3.5.2 | Reader minus SumatraPDF |
|---|---:|---:|---:|
| Responsive window, ms | 195.62 / 214.12 | 65.50 / 72.39 | 131.28 |
| Verified page frame, ms | 268.96 / 326.09 | 108.38 / 123.81 | 160.13 |
| Working set, MiB | 127.78 / 129.04 | 30.85 / 30.94 | 97.00 |
| Private memory, MiB | 89.06 / 90.18 | 11.84 / 11.95 | 77.26 |

The installed SumatraPDF version was faster and used less memory in all pairs. Neither app accumulated a measurable idle CPU increment during the short sample. These are warm developer-host observations. No matched Acrobat Pro trial or clean-machine measurement.

### Build 45d8fe1 on 29 December 2026

Repeated the three-page comparison on the same development PC with the setup below. Ten alternating warm pairs after warmup. Each app ran in its own profile. The three swatches were verified. See build/paired-startup/pair-tjo6b9yh/results.json and build/paired-45d8fe1.log. Each pair of numbers is median / p95. The last column is the median of paired differences.

| Measure | Reader | SumatraPDF 3.5.2 | Reader minus SumatraPDF |
|---|---:|---:|---:|
| Responsive window, ms | 197.07 / 215.66 | 67.50 / 72.15 | 127.82 |
| Verified page frame, ms | 278.41 / 336.17 | 113.69 / 127.33 | 159.39 |
| Working set, MiB | 127.78 / 129.16 | 30.82 / 30.93 | 96.91 |
| Private memory, MiB | 88.90 / 90.39 | 11.80 / 11.91 | 77.04 |

SumatraPDF still leads across the four measures. One second of idle sampling recorded zero CPU for both. Only this older installed build was measured. No matched Acrobat Pro result.

### Build ec8dc63 on 29 December 2026

Reader ec8dc63 and SumatraPDF 3.5.2, with the same settings, workload and method described below. Ten alternating warm pairs after warmup. See build/paired-startup/pair-_jyoewsr/results.json and build/paired-ec8dc63.log.

| Measure | Reader median / p95 | SumatraPDF median / p95 | Median paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 204.76 / 216.47 | 70.35 / 94.46 | +133.22 |
| Verified colours, ms | 335.81 / 359.61 | 114.83 / 170.60 | +224.94 |
| Summed working set, MiB | 135.50 / 135.86 | 30.77 / 30.86 | +104.72 |
| Private committed, MiB | 93.57 / 94.12 | 11.80 / 11.88 | +81.76 |

SumatraPDF again led on all four measures in each pair. The result is specific to this older version and the three-page file. No Acrobat Pro comparison.

### Build 78c3c3a on 29 December 2026

Reader 78c3c3a and SumatraPDF 3.5.2, with the same settings, workload and method described below. Ten alternating warm pairs after warmup. See build/paired-startup/pair-d2ihy27i/results.json and build/paired-78c3c3a.log.

| Measure | Reader median / p95 | SumatraPDF median / p95 | Median paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 203.73 / 243.04 | 65.49 / 87.96 | +139.24 |
| Verified colours, ms | 328.66 / 345.46 | 119.44 / 121.15 | +214.03 |
| Summed working set, MiB | 135.59 / 135.95 | 30.86 / 30.89 | +104.78 |
| Private committed, MiB | 93.71 / 94.60 | 11.85 / 11.89 | +81.85 |

SumatraPDF again led on all four measures in each pair. The result is specific to this older version and the three-page file. No Acrobat Pro comparison.

### Earlier measurement and method

28 December 2026. Reader 5b6df7b and the existing, signed SumatraPDF 3.5.2 x64 opened the same generated three-page US Letter PDF on Windows 11 Pro x64 22631, Core i9-12900KF, 64 GiB RAM, local NTFS, 96 dpi, 60 Hz. No Acrobat Pro result. SumatraPDF is an older version. An attempt to obtain the 3.6.1 portable ZIP from its publisher returned HTTP 403. The installed 3.5.2 test used [that release's command-line options](https://github.com/sumatrapdfreader/sumatrapdf/blob/3.5.2rel/src/Flags.cpp) and [restricted policy](https://github.com/sumatrapdfreader/sumatrapdf/blob/3.5.2rel/src/SumatraPDF.cpp#L191-L199). No history from an existing profile or private PDFs were used.

Use the post-build comparison harness in the repository. Check the local executable and its signature before supplying its path. Run separately from all other GUI jobs. No other SumatraPDF instance may run during the trial.

```powershell
$exe = Join-Path $env:LOCALAPPDATA 'SumatraPDF\SumatraPDF.exe'
Get-AuthenticodeSignature -LiteralPath $exe
.venv/Scripts/python -W error -m benchmarks.compare_reader $exe --samples 10 --idle 1
```

Warm filesystem. Exclude the first pair. Alternate order for ten further pairs, using a new process and test profile each time. Start the clock before creating the process. Poll for a responsive top-level client and send WM_NULL. Capture the process’s own client and check three large colour swatches. Use 100% zoom, single page. Default client dimensions differed, 1,200 × 850 for Reader and 874 × 1,144 for SumatraPDF. Each colour covered approximately 21,000–22,000 pixels on both viewers. All launches passed, returned normally and left the source unchanged.

| Measure | Reader median / p95 | SumatraPDF median / p95 | Median of paired differences, Reader minus SumatraPDF |
|---|---:|---:|---:|
| Responsive window, ms | 205.67 / 224.09 | 66.27 / 75.16 | +138.14 |
| Verified colours, ms | 353.72 / 359.19 | 112.09 / 120.35 | +239.07 |
| Summed working set, MiB | 137.22 / 137.62 | 31.00 / 31.14 | +106.20 |
| Private committed, MiB | 95.34 / 96.18 | 11.82 / 12.05 | +83.55 |

Reader was slower and used more memory on every measured pair. Reader’s median UI working set alone was 79.30 MiB. The separate PDF worker used 57.89 MiB. This points to both the UI runtime and document process as optimisation targets. Retain crash isolation. These observations do not establish general performance, text legibility or display presentation time. The colour timing includes PrintWindow (median 63.17 and 42.37 ms respectively), a roughly 2.6 ms pixel check and 10 ms polling intervals. At ten samples nearest-rank p95 is the maximum. Measurements include a 250 ms settle and one idle second before reading process-tree memory. Shared pages can be counted twice. Zero idle CPU ticks do not demonstrate the 0.5% budget. Window chrome and restriction settings differ, and no cold cache reset was attempted.

See build/paired-startup/pair-vwd3jc_u/results.json for raw per-process measurements including separate peak working sets, order and binary hashes. [Build hashes](TEST_RESULTS.md) identify Reader and Editor. Fixture SHA-256 a5f0559c03ce6f7d4ce0561c28410563d7a764f279310974690ea3b5f353d6c3. SumatraPDF.exe SHA-256 2be4a27b83830ea07c6671c3557673d509544e5f70fc6b2dc8cc4388b302c1f2. Its libmupdf.dll SHA-256 178784bd40ffc21a8e7112f68949880cfa53ad3a6de3b5ab6888bc8f569c6a4a.
## Build e27bad4 on 29 December 2026

Windows 11 development host. Repeated the [paired launch trial](#paired-launch-trial) with the signed SumatraPDF 3.5.2 installation and dist/e27bad4/PDFSuite/Reader.exe. Same colour page, one discarded warm-up each, ten alternating warm pairs. The table shows median / p95 and the median difference within each pair. Positive values favour SumatraPDF.

| Metric | Reader | SumatraPDF | Paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 194.56 / 205.49 | 69.83 / 75.79 | +126.93 |
| Confirmed colour patches, ms | 293.43 / 337.02 | 112.22 / 119.40 | +182.18 |
| Summed working set, MiB | 127.66 / 127.90 | 30.79 / 30.86 | +96.86 |
| Private committed, MiB | 88.98 / 89.50 | 11.81 / 11.91 | +77.12 |

See build/paired-startup/pair-47jbnil_/results.json and build/paired-e27bad4.log. Zero measured idle CPU ticks during the one-second intervals for both apps. Polling, window capture and colour checks are included in detection time. At ten pairs the p95 is the maximum. Reader remains slower and larger here. No claims about Acrobat, cold launch or actual text legibility.
## Paired launch on 5ba5c7e

29 December 2026. Repeated the [paired launch trial](#paired-launch-trial) on the same Windows 11 development PC with 5ba5c7e and verified SumatraPDF 3.5.2 binaries. One discarded pair and ten alternating pairs with warm filesystem caches. Median / p95, then median of Reader minus SumatraPDF within pairs.

| Metric | Reader | SumatraPDF | Paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 194.43 / 197.40 | 67.21 / 70.49 | +127.17 |
| Confirmed colour patches, ms | 266.31 / 338.31 | 110.74 / 133.79 | +155.57 |
| Summed working set, MiB | 127.68 / 127.88 | 30.81 / 30.94 | +96.80 |
| Private committed, MiB | 88.84 / 89.18 | 11.77 / 11.90 | +77.03 |

Zero measured idle CPU ticks for both programs during the one-second intervals. SumatraPDF launched faster and used less memory. The sample p95 is its maximum. Includes external colour detection overhead. No claim about cold launch, Acrobat, display latency or CPU outside that interval. See build/paired-startup/pair-2wj_yrb7/results.json and build/paired-5ba5c7e.log.
## Paired launch on 0ab7a9d

29 December 2026. Repeated the [paired launch trial](#paired-launch-trial) on the same Windows 11 development PC with 0ab7a9d and verified SumatraPDF 3.5.2 binaries. One discarded pair and ten alternating pairs with warm filesystem caches. Median / p95, then median of Reader minus SumatraPDF within pairs.

| Metric | Reader | SumatraPDF | Paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 194.00 / 207.08 | 68.47 / 79.76 | +126.76 |
| Confirmed colour patches, ms | 264.09 / 288.91 | 115.06 / 123.84 | +149.51 |
| Summed working set, MiB | 127.64 / 128.20 | 30.79 / 30.93 | +96.80 |
| Private committed, MiB | 88.92 / 89.42 | 11.81 / 11.97 | +77.11 |

Zero measured idle CPU ticks for both programs during the one-second intervals. SumatraPDF launched faster and used less memory. The sample p95 is its maximum. Includes external colour detection overhead. No claim about cold launch, Acrobat, display latency or CPU outside that interval. See build/paired-startup/pair-_pd1o1wb/results.json and build/paired-0ab7a9d.log.
## Paired launch on 162289e

29 December 2026. Repeated the [paired launch trial](#paired-launch-trial) on the same Windows 11 development PC with 162289e and verified SumatraPDF 3.5.2 binaries. One discarded pair and ten alternating pairs with warm filesystem caches. Median / p95, then median of Reader minus SumatraPDF within pairs.

| Metric | Reader | SumatraPDF | Paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 197.46 / 206.04 | 67.11 / 71.13 | +130.54 |
| Confirmed colour patches, ms | 265.59 / 280.67 | 122.19 / 128.99 | +145.07 |
| Summed working set, MiB | 127.73 / 128.43 | 30.78 / 30.89 | +96.95 |
| Private committed, MiB | 88.80 / 89.62 | 11.78 / 11.89 | +77.02 |

Zero measured idle CPU ticks for both programs during the one-second intervals. SumatraPDF launched faster and used less memory. The sample p95 is its maximum. Includes external colour detection overhead. No claim about cold launch, Acrobat, display latency or CPU outside that interval. See build/paired-startup/pair-vuxq_kfp/results.json and build/paired-162289e.log.
## Paired launch on ac5dca0

29 December 2026. Repeated the [paired launch trial](#paired-launch-trial) on the same Windows 11 development PC with ac5dca0 and verified SumatraPDF 3.5.2 binaries. One discarded pair and ten alternating pairs with warm filesystem caches. Median / p95, then median of Reader minus SumatraPDF within pairs.

| Metric | Reader | SumatraPDF | Paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 195.76 / 205.12 | 66.35 / 68.29 | +132.06 |
| Confirmed colour patches, ms | 260.84 / 279.78 | 112.20 / 124.23 | +144.70 |
| Summed working set, MiB | 127.84 / 128.30 | 30.86 / 30.95 | +96.96 |
| Private committed, MiB | 89.17 / 89.87 | 11.79 / 11.89 | +77.38 |

Zero measured idle CPU ticks for both programs during the one-second intervals. SumatraPDF launched faster and used less memory. The sample p95 is its maximum. Includes external colour detection overhead. No claim about cold launch, Acrobat, display latency or CPU outside that interval. See build/paired-startup/pair-r0pyu6f4/results.json and build/paired-ac5dca0.log.
## Ruled tables and review

29 December 2026. [Tabula](https://tabula.technology/) lets a person draw a region, inspect extracted cells and adjust the area. Adopt a comparison with the original before saving. Our [initial implementation](TABLES.md) lets a person choose among detected ruled grids and inspect full cell text. Manual boundary adjustment, unruled extraction, multiple sheets and measured comparisons with Tabula and Acrobat remain open. An experiment reused the same PyMuPDF table library already integrated in the Editor. The unguarded output included covered or invisible text and altered a rotated test page. See build/table-probe/README.md. The spreadsheet path uses visibility checks and works on a disposable reopen.
## Paired launch on ea07b5b

29 December 2026. Repeated the [paired launch trial](#paired-launch-trial) on the same Windows 11 development PC with ea07b5b and verified SumatraPDF 3.5.2 binaries. One discarded pair and ten alternating pairs with warm filesystem caches. Median / p95, then median of Reader minus SumatraPDF within pairs.

| Metric | Reader | SumatraPDF | Paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 194.09 / 203.06 | 64.69 / 73.84 | +129.80 |
| Confirmed colour patches, ms | 264.83 / 281.72 | 114.50 / 122.38 | +148.44 |
| Summed working set, MiB | 128.33 / 128.68 | 30.86 / 30.95 | +97.44 |
| Private committed, MiB | 89.38 / 89.78 | 11.82 / 11.89 | +77.54 |

Zero measured idle CPU ticks for both programs during the one-second intervals. SumatraPDF launched faster and used less memory. The sample p95 is its maximum. Includes external colour detection overhead. No claim about cold launch, Acrobat, display latency or CPU outside that interval. See build/paired-startup/pair-y0esvx3g/results.json and build/paired-ea07b5b.log.
## Presenting the current document

29 December 2026. Adopted the [Okular whole-page presentation controls](https://docs.kde.org/stable_kf6/en/okular/okular/presentationMode.html), familiar [SumatraPDF keyboard commands](https://www.sumatrapdfreader.org/docs/Keyboard-shortcuts) and a [PDF.js wheel navigation pattern](https://github.com/mozilla/pdf.js/blob/master/web/pdf_presentation_mode.js). The [local implementation](PRESENTATION.md) can show the active, unsaved document including screen annotations. It passed simulated display changes while retaining the reading view. Okular also supports drawing and automatic slide changes. No side-by-side latency or projector comparison yet.
## Paired launch on 5690693

29 December 2026. Repeated the [paired launch trial](#paired-launch-trial) on the same Windows 11 development PC with 5690693 and verified SumatraPDF 3.5.2 binaries. One discarded pair and ten alternating pairs with warm filesystem caches. Median / p95, then median of Reader minus SumatraPDF within pairs.

| Metric | Reader | SumatraPDF | Paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 199.73 / 215.85 | 64.43 / 73.08 | +132.22 |
| Confirmed colour patches, ms | 275.50 / 282.27 | 108.62 / 124.24 | +159.12 |
| Summed working set, MiB | 127.77 / 128.59 | 30.88 / 30.93 | +96.94 |
| Private committed, MiB | 88.89 / 89.79 | 11.86 / 11.91 | +77.11 |

Zero measured idle CPU ticks for both programs during the one-second intervals. SumatraPDF launched faster and used less memory. The sample p95 is its maximum. Includes external colour detection overhead. No claim about cold launch, Acrobat, display latency or CPU outside that interval. See build/paired-startup/pair-eby7_j_2/results.json and build/paired-5690693.log.

## Paired launch on 0c3ecf4

29 December 2026. Repeated the [paired launch trial](#paired-launch-trial) on the same Windows 11 development PC with 0c3ecf4 and verified SumatraPDF 3.5.2 binaries. One discarded pair and ten alternating pairs with warm filesystem caches. Median / p95, then median of Reader minus SumatraPDF within pairs.

| Metric | Reader | SumatraPDF | Paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 201.81 / 219.24 | 66.63 / 80.50 | +136.47 |
| Confirmed colour patches, ms | 266.27 / 280.57 | 109.63 / 123.40 | +154.61 |
| Summed working set, MiB | 128.12 / 128.99 | 30.78 / 30.87 | +97.34 |
| Private committed, MiB | 89.02 / 89.81 | 11.80 / 11.94 | +77.20 |

Zero measured idle CPU ticks for both programs during the one-second intervals. SumatraPDF launched faster and used less memory. The sample p95 is its maximum. Includes external colour detection overhead. No claim about cold launch, Acrobat, display latency or CPU outside that interval. See build/paired-startup/pair-nw80tdy4/results.json and build/paired-0c3ecf4.log.
## Open-source interaction patterns

29 December 2026. [SumatraPDF's command palette](https://www.sumatrapdfreader.org/docs/Command-Palette) and [KDE's action list](https://api.kde.org/kcommandbar.html) informed Ctrl+K. Reader and Editor search the active tab's actions on demand. File discovery, recent history and user-defined keys are outside this version. [Checked behaviour](TABS.md#find-a-command).

[PDF Arranger](https://github.com/pdfarranger/pdfarranger/blob/main/pdfarranger/pdfarranger.py#L2956-L2986) reverses a consecutive selection in a single history step. Editor applies that concept to a physical range. We still lack its free drag rearrangement and patterned page selection. The [engine comparison](SPLIT.md#reverse-a-page-range) measured preservation using generated documents.

[Tabula](https://tabula.technology/) lets a person draw a region, check the table and adjust the area before exporting. Editor uses detected grids, a source comparison and a CSV refusal for ambiguous initial characters. Manual region adjustment, borderless detection, multi-page tables and independent matched trials remain open. [CSV tests](TABLES.md#csv-export). These are design references without claims of equivalent feature coverage.
## Paired launch on 274d326

29 December 2026. Repeated the [paired launch trial](#paired-launch-trial) on the same Windows 11 development PC with 274d326 and verified SumatraPDF 3.5.2 binaries. One discarded pair and ten alternating pairs with warm filesystem caches. Median / p95, then median of Reader minus SumatraPDF within pairs.

| Metric | Reader | SumatraPDF | Paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 195.31 / 197.13 | 67.66 / 76.90 | +127.05 |
| Confirmed colour patches, ms | 277.92 / 280.48 | 113.19 / 135.81 | +157.03 |
| Summed working set, MiB | 128.24 / 128.99 | 30.86 / 30.94 | +97.36 |
| Private committed, MiB | 88.85 / 89.66 | 11.83 / 11.91 | +77.00 |

Zero measured idle CPU ticks for both programs during the one-second intervals. SumatraPDF launched faster and used less memory. The sample p95 is its maximum. Includes external colour detection overhead. No claim about cold launch, Acrobat, display latency or CPU outside that interval. See build/paired-startup/pair-vifcrndd/results.json and build/paired-274d326.log.
## Visual comparison by page number

29 December 2026. [DiffPDF](https://github.com/witwall/diffpdf/blob/master/help.html) offers textual and appearance modes with independent page ranges. [diff-pdf](https://github.com/vslavik/diff-pdf#usage) provides an interactive visual comparison and a marked PDF. The project now uses the paired review and highlighted-change workflows in [B09](COMPARE.md), including current unsaved changes against the original file. It can save a CSV of page findings. It still lacks visual PDF reports, automatic registration and shifted range pairing. These feature observations are based on published open-source documentation. No comparative detection or speed measurement was performed.
## Placing notes on scans

29 December 2026. [Okular annotations](https://docs.kde.org/stable_kf6/en/okular/okular/annotations.html) and [SumatraPDF annotation editing](https://www.sumatrapdfreader.org/docs/Editing-annotations) offer text notes at a page position. R08 borrows the point-placement and comment-review workflows and adds fine adjustment by keyboard. [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/classes/page/annotations.html) creates the native annotation. No OCR is needed to place it. Direct page activation, freehand ink, repositioning after creation and editing imported notes remain gaps. Based on the project documentation and local tests of our application. Competitor timing and fidelity remain unmeasured.
## Paired launch on 31edfca

29 December 2026. Repeated the [paired launch trial](#paired-launch-trial) on the same Windows 11 development PC with 31edfca and verified SumatraPDF 3.5.2 binaries. One discarded pair and ten alternating pairs with warm filesystem caches. Median / p95, then median of Reader minus SumatraPDF within pairs.

| Metric | Reader | SumatraPDF | Paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 201.69 / 216.44 | 64.09 / 78.27 | +133.53 |
| Confirmed colour patches, ms | 269.84 / 289.08 | 111.88 / 122.96 | +152.33 |
| Summed working set, MiB | 128.68 / 129.37 | 30.82 / 30.90 | +97.83 |
| Private committed, MiB | 89.39 / 90.15 | 11.84 / 11.94 | +77.59 |

Zero measured idle CPU ticks for both programs during the one-second intervals. SumatraPDF launched faster and used less memory. The sample p95 is its maximum. Includes external colour detection overhead. No claim about cold launch, Acrobat, display latency or CPU outside that interval. See build/paired-startup/pair-6ir_cptc/results.json and build/paired-31edfca.log.
## Straightening tilted scans

29 December 2026. [ScanTailor](https://www.scantailorocr.eu/manual/steps/deskew/) separates automatic estimation and manual adjustment. [Stirling PDF](https://docs.stirlingpdf.com/Functionality/OCR/) offers deskew with OCR. [OCRmyPDF](https://github.com/ocrmypdf/OCRmyPDF/blob/main/src/ocrmypdf/_pipeline.py#L801-L828) rotates the raster during preprocessing. These are observations of published workflows and source code, with no comparative speed or accuracy trial. We adopted the suggested and manual turn workflow and encourage review before OCR. [B07](DESKEW.md) instead changes the placement of the encoded image inside its original PDF. It is currently limited to a single supported sheet. Still missing are batch cleanup, perspective correction and handling damaged pages and mixed content.

## Reducing file size

29 December 2026. [pdfsqueeze](https://github.com/apastuszak/pdfsqueeze) offers presets with QPDF and Ghostscript stages. [QPDF](https://qpdf.readthedocs.io/en/stable/cli.html#optimizing-file-size) documents separate controls for compression, object streams and JPEG optimization. We adopted the separation of structural compression from image quality changes. [B11](COMPRESSION.md) currently provides lossless reduction only, with measured savings, withdrawal if no smaller and independent references on generated fixtures. We have no direct comparison of compression performance with those tools. Missing features include target sizes, review of lossy choices and batch compression.
## Paired launch on da49173

29 December 2026. Repeated the [paired launch trial](#paired-launch-trial) on the same Windows 11 development PC with da49173 and verified SumatraPDF 3.5.2 binaries. One discarded pair and ten alternating pairs with warm filesystem caches. Median / p95, then median of Reader minus SumatraPDF within pairs.

| Metric | Reader | SumatraPDF | Paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 200.76 / 205.81 | 66.45 / 69.64 | +133.51 |
| Confirmed colour patches, ms | 272.70 / 289.03 | 114.30 / 121.97 | +159.43 |
| Summed working set, MiB | 128.87 / 129.53 | 30.87 / 30.98 | +97.97 |
| Private committed, MiB | 89.53 / 90.38 | 11.80 / 11.89 | +77.70 |

Zero measured idle CPU ticks for both programs during the one-second intervals. SumatraPDF launched faster and used less memory. The sample p95 is its maximum. Includes external colour detection overhead. No claim about cold launch, Acrobat, display latency or CPU outside that interval. See build/paired-startup/pair-casw697g/results.json and build/paired-da49173.log.
## Reviewing freehand marks

29 December 2026. [Okular](https://docs.kde.org/stable_kf6/en/okular/okular/annotations.html) and the [Firefox viewer](https://support.mozilla.org/en-US/kb/view-pdf-files-firefox-or-choose-another-viewer) document dragging to annotate and adjusting pen appearance. Use these interaction patterns with undo per stroke, keyboard input, colour and width. Their opacity controls remain a gap. Our [review dialog](MARKS.md#freehand-drawings) edits an image of the current page and groups the draft as one standard Ink annotation. Continuous in-place drawing and pressure input are open. Documentation comparison only. No measured competitor trial or external application code bundled for this change.
## Paired launch on efe8fcc

29 December 2026. Repeated the [paired launch trial](#paired-launch-trial) on the same Windows 11 development PC with efe8fcc and verified SumatraPDF 3.5.2 binaries. One discarded pair and ten alternating pairs with warm filesystem caches. Median / p95, then median of Reader minus SumatraPDF within pairs.

| Metric | Reader | SumatraPDF | Paired difference |
|---|---:|---:|---:|
| Responsive window, ms | 277.69 / 284.42 | 85.30 / 88.82 | +193.75 |
| Confirmed colour patches, ms | 320.69 / 338.04 | 110.46 / 123.04 | +217.48 |
| Summed working set, MiB | 127.69 / 128.32 | 28.98 / 29.07 | +98.84 |
| Private committed, MiB | 90.43 / 90.82 | 12.11 / 12.20 | +78.41 |

Zero measured idle CPU ticks for both programs during the one-second intervals. SumatraPDF launched faster and used less memory. The sample p95 is its maximum. Includes external colour detection overhead. No claim about cold launch, Acrobat, display latency or CPU outside that interval. See build/paired-startup/pair-7rbaatmm/results.json and build/paired-efe8fcc.log. Both binaries took longer than in the previous paired run on da49173. There is insufficient evidence here to attribute a cross-run difference to the Reader code.
29 December 2026. [Stirling PDF's page operations guide](https://docs.stirlingpdf.com/Tools/Guides/Page-Operations/) describes position, selected pages, first value, zero padding and formatting with variables. [Acrobat Pro's guide](https://helpx.adobe.com/uk/acrobat/desktop/edit-documents/apply-bates-numbering/add-bates.html) describes ordering a set of documents and assigning identifiers across them. These are high-confidence descriptions of their published controls. Edition availability, handling of occupied margins, speed and cross-viewer fidelity remain untested. Reader and Editor use no code from those products for this feature. [A12](PAGE_NUMBERS.md) adopts the range and number-format controls, adds a check for existing ink and keeps changes undoable. Variables, alternative fonts, multi-document numbering and uniqueness checks are absent.
