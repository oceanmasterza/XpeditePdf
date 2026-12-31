# Product acceptance tracker

Each row is an independently reportable requirement. The default state **U** means unverified. Update the state only against the current build. Use **P** for partial, **I** for implemented but untested, **F** for a failed check and **V** for verified. Link evidence in the state cell, including outstanding review or budget misses. Split rows into suffixes such as R03.a when parts differ. A passing subcase leaves the parent partial. Critical data loss, silent corruption, unverifiable redaction, deceptive signature status and unrecoverable saves block release of the affected workflow.

Verification requires a reachable documented UI or API, representative fixtures, automated regression coverage, error handling and independent review when available. Record the precise command, build, environment, inputs, measured results and limitations in the test or performance report. For every operation on an existing PDF, compare original bytes, independently reopen the output, compare visual appearance and preserved logical structure, and account for every change. Include cancellation and failure wherever a task writes or runs in the background.

Run `python -B -m tools.acceptance` for the current counts, failed targets and delivery gates. Subchecks are counted separately. The tool checks local Markdown references and cannot establish whether the evidence is sufficient.

## Reader and handoff · M2–M4

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| R01 | Open in tabs and multiple windows | Start with two paths, open a second view of one file, switch and close views. Verify independent navigation, correct document identity and no lost work. | [V](TABS.md) |
| R02 | Navigate and zoom | Jump to first, middle and last pages, invalid numbers and bookmarked targets. Check [Back and Forward](NAVIGATION.md#back-and-forward) per tab, zoom anchor, fit modes and scroll continuity across different page sizes and rotations. | [P](FLOW_REVIEW.md) |
| R03 | Scroll, preload and evict | Scrub a long document, reverse rapidly and jump to the end. Trace queued pages, stale cancellations and bounded cache bytes. Only current views may paint. | [P](FLOW_BENCHMARK.md) |
| R04 | Accelerated and CPU render paths | Repeat representative pages with and without graphics acceleration. Compare output, latency and fallback after device loss. | U |
| R05 | Full-text search and indexing | Find phrases and Unicode across pages, move both directions, verify hit geometry and result counts. Cancel indexing and invalidate changed pages on edit and reopen. | [P](FIND_PAGES.md) · [Source cursor](SEARCH_DEVICE.md#initial-file-cursor) |
| R06 | Thumbnails and bookmarks | Select nested destinations and off-screen thumbnails. Rotate and reorder pages, then verify targets and refreshed previews. | [P](OUTLINE.md) |
| R07 | Select and highlight | Select a phrase across lines, zoom and rotate. Independently inspect highlight subtype, quadrilaterals, colour and text alignment after save. | [P](TEST_RESULTS.md) |
| R08 | Other annotations | Add, edit and remove a note, underline and freehand mark. Check appearance, contents and location in an independent viewer. Retry after storage errors. On bfdeb8b both packaged apps passed document-wide filtering and navigation between marked pages. Reader passed note, underline and drawing workflows. In 15523c0 both apps opened the intended note by double-click. Filtered JSON export and direct note activation passed on 44d8353. Both d0aee2d apps verified the author filter and JSON without author labels. Malformed label fallback passed in source tests. | [P](MARKS.md) |
| R09 | Forms and signature inspection | Fill fields without entering Editor. Save and validate as in F02–F06. Keep integrity and trust messages distinct on signed samples. | [P](TEST_RESULTS.md) |
| R10 | Large-document reading | Pass P03, P05 and P06. Search a known phrase near the end while scrolling. Compare hit count and input latency under load. [100,000-page concurrent search](FLOW_BENCHMARK.md#scroll-while-searching) passed the hit and page checks. Presentation timing remains open. | [P](TEST_RESULTS.md) |
| R11 | Dark mode and intelligent inversion | Test a mixed photo, logo, vector and text page. Invert reading colours while retaining intelligible photos. Export and print with original colours. | [P](READING_COLOURS.md) |
| R12 | Read aloud | Read a selected passage and multiple pages offline. Verify order, pause, resume, stop and handling of a missing voice. | [P](READ_ALOUD.md) |
| R13 | Translate in Reader | Translate selected text locally as in E01. Keep document position and pending marks through cancellation and return. | [P](LANGUAGES.md#conflicting-text-layers) |
| R14 | Print | Preview selected ranges, orientation and scaling. Check generated print output independently. Record physical printer results separately. | [P](PRINT_PREVIEW.md) |
| R15 | Presentation | Enter, move through mixed orientations, change display and exit. Restore previous reading view without losing focus. | [P](PRESENTATION.md) |
| R16 | Restore session | Reopen multiple windows to the remembered location. Handle missing or changed files and let users clear history. | [P](SAVED_WORKSPACE.md) |
| R17 | Windows Explorer integration | Use Open With on multiple Unicode paths and test quoted command lines. Check that uninstall removes registrations without changing unrelated defaults. | [P](TEST_RESULTS.md) |
| R18 | One-click Edit | With visible Edit, preserve document identity, page, zoom, scroll offsets, selection, unsaved highlights and form changes. Verify Reader refresh, ownership and dirty state after save. | [P](TEST_RESULTS.md) |
| R19 | Handoff failures | Cancel entry, simulate launch failure and crash, and modify a read-only source externally. Verify work remains recoverable and no stale write wins. | [P](TEST_RESULTS.md) |
| R20 | Shared engine and lazy modules | Compare identical renders and edits in both applications. Trace Reader startup with and without optional editing, OCR, translation and AI assets. No heavy module should be required for launch. | [P](TEST_RESULTS.md) |

## A · Creation and editing · M4–M5

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| A01 | Blank and imported files | Create blank pages of specified dimensions and import each supported file type. Reopen and confirm page boxes, order and expected text. | [P](CREATION_REFERENCE.md) |
| A02 | Scans, images and clipboard | Create PDFs from scanner, rotated image and clipboard text or image. Check resolution, aspect, orientation, Unicode and cancelled capture. | [P](CREATE_CHOICE.md) |
| A03 | Direct text replacement | Change repeated text in one place. Re-extract the page, check only the active old occurrence disappeared and selection follows the new text. Inspect the actual content change. | [P](TEXT_FIDELITY.md) |
| A04 | Paragraph reflow | Lengthen and shorten a paragraph near figures. Confirm line breaks, absence of clipped or overlapping text and a warning for overflow. | [P](REFLOW.md) |
| A05 | Font identification and matching | Inspect embedded, subset and unavailable fonts. Type missing glyphs, review any substitution before saving and verify resulting glyphs and text extraction. | [P](TEXT_EDGE.md) |
| A06 | Text styling | Change spacing, kerning, line height and alignment separately. Verify baselines and advance widths against known coordinates. | [P](TRACKING_REFERENCE.md) |
| A07 | Replace, crop and edit images | Modify a single use of a reused image. Check clipping, resolution, orientation, mask and untouched instances in independent renders. | [P](IMAGE_CHOICE.md#crop-one-placement) |
| A08 | Object and vector operations | Select, move, transform and delete shapes and paths. Check geometry, stacking, hit tests and undo across rotation and cropping. | [P](VECTORS.md) |
| A09 | Layers, transparency and backgrounds | Change layer visibility, opacity and background. Reopen and check optional content, blends and screen versus print flags. | [P](LAYERS.md) |
| A10 | Tables and links | Change a cell, row and hyperlink. Verify cell alignment, text order and link rectangles or destinations after reflow. | [P](EDIT_LINKS.md) |
| A11 | Watermarks, headers and footers | Apply to a page range. Verify handling of cropped and rotated pages, removal and non-target pages. Source supports removable headers, footers and text watermarks, including after reopening. Native package checks remain open. | [P](PAGE_NUMBERS.md#headers-and-footers) |
| A12 | Page and Bates numbering | Apply prefix, padding, start and ranges to multiple files. Check unique values, order, gaps and undo. Fixed disjoint intervals on a single document only. | [P](PAGE_NUMBERS.md) |
| A13 | Selection, guides and snapping | Multi-select across overlaps and snap to guides at different zoom levels. Check final page coordinates and snapping toggle. | [P](VECTORS.md#select-several-paths-and-snap-to-guides) |
| A14 | Preserve structure and appearance | Inspect text, vectors, layers, form appearances, metadata and links outside edits. Block silent rasterisation. Preview unavoidable layout or font changes before export. | [P](TEST_RESULTS.md) |
| A15 | Storage-backed undo and redo | Run a long mixed edit series beyond memory capacity. Undo to baseline, redo to final, branch after undo and verify dirty markers and bounded memory. [Edit history](RECOVERY.md#edit-history) supports single-replay jumps. Large replacement images and [OCR pages](RECOVERY.md#ocr-history-storage) use [protected disk storage](RECOVERY.md#replacement-image-storage). Mixed edits beyond memory capacity remain open. | [P](TEST_RESULTS.md) |
| A16 | Autosave, versions and recovery | Terminate during an edit, journal update and save. Restore last consistent work, compare versions and test discard, changed sources and cleanup. [Named versions](RECOVERY.md#saved-versions) preserve selected steps across sessions. [Edit history](RECOVERY.md#edit-history) retains the active branch. [Version comparison](COMPARE.md#compare-a-saved-version) checks visible differences. [Delayed checkpoints](RECOVERY.md) have cancellation and restart coverage. Power-loss tests remain open. | [P](TEST_RESULTS.md) |

## B · Page operations · M6

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| B01 | Merge, insert and extract | Combine selections from multiple sources, insert and extract ranges. Check order, boxes, links, conflicting field names and outlines. | [P](SPLIT.md#insert-selected-pages) |
| B02 | Split | Split by ranges and at page boundaries. Independently verify complete page coverage, expected file names and collision safety. | [P](SPLIT.md#custom-ranges-and-page-boundaries) |
| B03 | Delete and duplicate | Duplicate, modify only the new page and delete its neighbour. Validate linked objects, annotations and last-page behaviour. | [P](TEST_RESULTS.md) |
| B04 | Rotate | Apply quarter turns to mixed orientations, undo and redo. Reopen and check effective rotation, crop and annotation geometry. | [P](TEST_RESULTS.md) |
| B05 | Reorder and reverse | Drag, copy and keyboard-move non-contiguous selections. Reverse twice. Verify logical targets and exact sequence. | [P](SPLIT.md#organise-selected-pages) |
| B06 | Crop and resize | Set margins and page dimensions on rotated sheets. Verify print bounds, link targets and explicit notice that cropping does not remove hidden content. | [P](PAGE_CROP.md) |
| B07 | Deskew and flatten | Straighten tilted scans. Flatten selected fields or marks explicitly, then verify retained appearance, text and untouched objects. | [P](DESKEW.md) |
| B08 | Detect blank and duplicate pages | Test empty, faint, near-identical and repeated pages. Report false positives and negatives. Review candidates before deletion. The d0aee2d Editor showed the one-million-row cap and correct omission count. | [P](PAGE_REVIEW.md) |
| B09 | Document comparison | Change one word, style, image and page order. Measure false alarms and omissions, verify jumps to evidence and exported differences. 453af5f passed manual override, reset and subsequent CSV export on both apps. Source matched 39/45 synthetic scan identities automatically. Repeated forms remain ambiguous. | [P](COMPARE.md) |
| B10 | Repair | Open damaged and unusual valid files. Write a separate repaired copy, list recovered and missing content and fail visibly on unsupported damage. | [P](REPAIR.md) |
| B11 | Optimise and compress | Measure bytes, time and visual differences for text and photo files. Distinguish lossy settings and verify text, print assets and attachments. | [P](COMPRESSION.md) |
| B12 | Attachments and portfolios | Add, list and extract nested and same-name attachments safely. Round-trip a portfolio, preserving paths as data and avoiding automatic execution. | [P](ATTACHMENTS.md) |
| B13 | Batch management | Process mixed valid, locked and malformed PDFs through selected B operations. Verify I01–I06 and per-file outcomes. | [P](TEST_RESULTS.md#workflow-evidence) |
| B14 | Booklets, posters and N-up printing | Check odd page padding, duplex order, panel overlap and margins on mixed paper sizes. Compare preview, spool and printed pages. | [P](PRINT_PREVIEW.md#two-or-four-pages-per-side) |

## C · Conversion · M6

Directions below are proposed acceptance work. **Both** means PDF to format and format to PDF, tested independently. **Out** means export from PDF. **In** means PDF creation. Record unsupported directions, supported variants and fidelity limits explicitly. For every direction compare layout, tables, images, formatting, reading order, editability and structure separately against a known reference. Mark an inapplicable dimension with a reason. Reopen in an independent application and test round trips for both-way conversions.

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| C01 | Word DOCX · both | Check paragraph editing, lists, page breaks, heading hierarchy and floating images. | [P](WORD.md) |
| C02 | Excel XLSX · both | Check sheet and range order, merged cells, dates, numeric values, table boundaries and pagination. | [P](TABLES.md) |
| C03 | PowerPoint PPTX · both | Check slide sizes, page order, editable text, positioning and vector graphics. | [P](POWERPOINT.md) |
| C04 | OpenDocument ODT, ODS and ODP · both | Test each type in LibreOffice against its equivalent word, spreadsheet or slide checks. [ODS](ODS.md) has a Calc round trip. [ODT](ODT.md) has a Writer round trip. [ODP](ODP.md) has an Impress round trip, nested group checks and an independent title slide import. Complex layouts remain open. | [P](ODP.md) |
| C05 | HTML · both | Verify relative links, local images, tables, Unicode and print layout offline with active content disabled. [Static HTML](HTML.md) preserves relative link labels and embedded pictures. Both portable and installed a85c1cb passed a synthetic round trip. Navigation targets and adjacent image files are unsupported. | [P](TEST_RESULTS.md) |
| C06 | Markdown · both | Inspect headings, lists, emphasis, links, tables, escaped punctuation and code blocks. [Source conversion](CREATE_CHOICE.md#from-markdown) works in both directions for a subset. Portable and installed Editor round trips passed on the development PC. Complex layouts and other dialects remain open. | [P](TEST_RESULTS.md) |
| C07 | Plain text · both | Round-trip Unicode and line breaks. Check page separators, reading order and no invented text on scans. Source supports [UTF-8 text creation](CREATE_CHOICE.md#from-text), normalized re-export and explicit blank pages. Packaged creation passed on the development host. Broader writing systems remain open. | [P](TEST_RESULTS.md) |
| C08 | CSV · both for tables | Check quotes, embedded newlines, leading zeroes, delimiters, cell boundaries and spreadsheet formula safety. [Import](TABLES.md#csv-import) and reviewed export passed source round trips. Packaged creation passed on the development host. Broader independent spreadsheet checks remain open. | [P](TABLES.md#csv-export) |
| C09 | XML · out, in for documented schema | Parse against a versioned schema. Verify structure, escaping, page coordinates and safe handling of external references. Source supports [word positions XML](BATCH.md#word-positions-xml) and transcript creation. Packaged workflows passed on the development host. Broader layout review remains open. | [P](TEST_RESULTS.md) |
| C10 | JSON · out, in for documented schema | Validate schema, Unicode, page ordering, coordinates and structured values. Reject incompatible versions. Source supports [word positions](BATCH.md#word-positions-format) and [text-only transcript import](CREATE_CHOICE.md#from-json). c92bf85 passed portable and installed four-sheet heading checks. Broader script coverage remains open. | [P](TEST_RESULTS.md) |
| C11 | PNG · both | Check per-page dimensions, alpha, DPI and lossless sample images. | [P](CREATION_REFERENCE.md) |
| C12 | JPEG · both | Check orientation, CMYK and RGB colour, compression artefacts and chosen resolution. | [P](CREATION_REFERENCE.md) |
| C13 | TIFF · both | Check multi-frame order, bilevel scans, page DPI and unsupported codecs. | [P](TIFF_CHOICE.md) |
| C14 | WebP · both | Check alpha, lossless and lossy images, dimensions and unsupported animation handling. Static import and single-page lossless output in source after efe8fcc. | [P](WEBP.md) |
| C15 | SVG · both | Compare vectors, clipping, gradients, fonts and scaling. Prevent external retrieval and script execution. | [P](SVG.md) |
| C16 | EPUB · both | Check chapter navigation, linked figures and reading order at multiple font sizes. Static [EPUB 3 exchange](EPUB.md) has synthetic coverage. Portable and installed a85c1cb passed chapter and picture round trips. Styled books, fixed layouts and other reading systems remain open. | [P](EPUB.md) |
| C17 | Searchable PDF · out | Reopen scan output and search known phrases. Verify D04 and D05 without duplicate or displaced text. | [P](TEST_RESULTS.md) |
| C18 | PDF/A · out | Declare each supported part and conformance level. Pass H05 on generated files and report unsupported conversion losses. | U |

## D · Recognition · M7

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| D01 | Offline multilingual OCR | Disconnect networking and recognise single and mixed scripts. Identify language packs, versions and errors for missing packs. | [P](OCR.md) |
| D02 | Language and handwriting detection | Label mixed and unknown texts and handwritten regions. Measure detection accuracy and keep unsupported writing explicit. | U |
| D03 | Layout, tables and forms | Compare regions, columns, cells, field boundaries and reading order to annotated pages. | U |
| D04 | Searchable text layers | Overlay a scan and a mixed text/image page. Extract known phrases once and compare search bounding boxes with ground truth before and after rotation. | [P](OCR.md) |
| D05 | Confidence and correction | Report word confidence, find uncertain regions, correct a value and search it after save. Measure alignment error and correction time. | [P](OCR.md) |
| D06 | Cleanup and restoration | Test noise removal, automatic rotation, deskew, perspective correction and faded-page restoration separately. Inspect lost strokes and compare accuracy before and after. | [P](DESKEW.md) |
| D07 | Batch recognition | Process a scan set with cancellation, resume and one corrupt file. Check output count and document order. | [P](OCR_RANGE_RESULTS.md) |
| D08 | OCR benchmarks | Compare traditional and open-model engines on the same labelled set. Record character and word edit rates, reading order, bounding-box overlap, time and memory per language. Test CPU first and GPU separately. | [P](OCR.md) |

## E · Translation · M8

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| E01 | Offline selection, range and document | Translate one selection, selected pages and a full file with networking disabled. Compare source coverage and verify original bytes. | [P](LANGUAGES.md) |
| E02 | Language detection and quality | Evaluate each language pair on named entities, numbers, units and mixed scripts. Include human review samples and separate quality scores from layout. | [P](LANGUAGES.md#leading-decimals) |
| E03 | Bilingual view and export | Synchronise source and translation navigation. Verify page and paragraph correspondence and searchable output after export. | [P](LANGUAGES.md) |
| E04 | Scans, tables and diagrams | OCR a scan before translation. Check table cell mapping, captions, image and diagram preservation and source-region links. | [P](LANGUAGES.md#reading-order-on-scanned-pages) |
| E05 | Layout, fonts and direction | Stress long translations, substituted fonts, RTL, CJK and mixed directions. Inspect reading order, minimum size, clipping and overlaps. Flag uncertain or missing text. | [P](LANGUAGES.md) |
| E06 | Glossary and translation memory | Reapply reviewed terms on repeated text. Check consistency, privacy, export and removal of stored terms. | [P](LANGUAGES.md#illustrated-review-and-glossary-in-development) |
| E07 | Batch translation | Run multiple language jobs and cancel mid-document. Verify I04–I06 and identify failed pages and unavailable pairs. | [P](TEST_RESULTS.md#batch-evidence) |
| E08 | Provider controls | Compare local engines and optional Ollama or compatible local endpoints. Test missing models and offline failure. Any external provider must require explicit opt-in. Verify no silent network fallback. | [P](LANGUAGES.md) |

## F · Forms and signatures · M9

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| F01 | Create and detect fields | Identify fields on a scan and create named widgets. Measure detection errors, tab sequence and labels. | [P](FORMS.md) |
| F02 | Interactive form filling | Test text boxes, checkboxes, exclusive radio choices and dropdowns. Compare stored values, widget states and printed appearances after independent reopen. | [P](FORMS.md#single-line-text) |
| F03 | Calculation, validation and interchange | Check safe totals, invalid input, data import and export with Unicode, duplicate names and malformed records. | [P](FORMS.md#reuse-form-values) |
| F04 | Electronic signature | Place and resize a visual signature. Verify saved appearance and clear distinction from certificate authentication. | [P](VISUAL_SIGNATURE.md) |
| F05 | Certificate signing | Use a maintained standards library and test credentials. Verify single and multiple signatures, timestamp availability and signed byte ranges in an independent validator. | U |
| F06 | Integrity and trust reports | Exercise valid, modified, untrusted, expired and unavailable verification cases. Distinguish integrity, trust and missing information. Warn before changing signed content and allow cancellation. | U |

## G · Security and privacy · M9 and every release

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| G01 | Encryption, passwords and permissions | Create and reopen protected files with valid credentials. Check restricted actions, wrong input, cancellation, safe output policy and no credentials in logs. | [P](PASSWORDS.md) |
| G02 | Sensitive data detection | Seed synthetic identifiers in multiple layers. Measure misses and false positives. Require review before any change. | U |
| G03 | Permanent redaction | Use a clean rewrite. Verify selected markers are absent in visible content, OCR text, images, annotations, metadata, hidden and orphaned objects and prior revisions by independent extraction, object inspection, render and OCR. Fail closed if any verification fails or cannot run. | U |
| G04 | Sanitisation and hidden content | Inspect metadata, hidden layers, embedded files and actions. Preview and remove chosen content. Reopen and check all retained and removed items. | U |
| G05 | Worker isolation and scripts | Open documents with synthetic active actions, broken objects and excessive resource demands. Verify process restrictions, no unsolicited network or launch, bounded failure and responsive recovery. | [P](TEST_RESULTS.md) |
| G06 | Private temporary data | Inspect access controls and logs. Cancel, terminate and restart operations. Verify temporary cleanup, secure recovery retention and deliberate removal of private records. | [P](EXPORT_SAFETY.md) |

## H · Professional tools · M10

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| H01 | Calibration and measurements | Calibrate from a known segment. Test distance, area and perimeter with multiple drawing scales, viewports, unit conversion, rotation and zoom. | [P](MEASUREMENTS.md) |
| H02 | Engineering markup | Place scaled symbols and dimensions, reopen and verify scale, coordinates, labels and print appearance. | [P](MEASUREMENTS.md#add-a-dimension) |
| H03 | Overlays and revisions | Register shifted plans, compare changes with known revisions and measure missed changes and alignment error. | U |
| H04 | Colour, preflight and print production | Use known colour profiles, CMYK images, transparency and missing fonts. Verify proof output, separations and reported preflight errors. | [P](PRINT_PREVIEW.md#preventing-nonprinting-ink-from-becoming-permanent) |
| H05 | PDF/A validation | List supported versions and levels. Compare known conforming and nonconforming cases against an independent validator. Report unavailable checks. | U |
| H06 | PDF/X and PDF/UA | Document supported profiles independently. Test expected violations and positive samples with independent validators and manual checks before any claim. | U |
| H07 | Accessibility inspection and editing | Repair tag hierarchy, missing descriptions and reading order. Check independent accessibility reports and screen reader output. | U |
| H08 | Advanced extraction | Evaluate merged and multipage tables, invoices and financial statements. Compare cell structure, currencies, signs, totals, field accuracy and source references. | U |

## I · Automation · M11

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| I01 | Batch volume and safety | Run thousands of files with duplicate names and overlapping input/output directories. Verify no recursive processing, unintended replacement or lost files. | [P](TEST_RESULTS.md#batch-evidence) |
| I02 | Reusable visual workflows | Compose, save, reload and rerun a branching workflow. Compare steps, settings and outputs. Handle invalid or missing steps clearly. | [P](TEST_RESULTS.md#workflow-evidence) |
| I03 | CLI and local API | Run equivalent jobs through each interface. Check documented arguments, access restrictions, exit codes, structured errors and output equivalence. | [P](TEST_RESULTS.md#batch-evidence) |
| I04 | Watched folders, schedules and conditions | Test partially written files, repeated events, schedule triggers and filters. Admit each eligible input once. | [P](TEST_RESULTS.md#workflow-evidence) |
| I05 | Job controls and recovery | Observe progress, pause, resume, cancel and restart after failure at multiple stages. Check per-file logs, idempotent retry and cleanup. | [P](TEST_RESULTS.md#batch-evidence) |
| I06 | Classify, name and process | Route files by type, apply safe naming and run OCR, translation, compression and structured extraction. Verify per-step provenance and isolated failures. | [P](TEST_RESULTS.md#batch-evidence) |

## J · Optional local AI · M11

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| J01 | Model management | Install, identify, verify, switch and remove optional models. Check provenance, licence and resource requirements. Reopen core tools without models. | U |
| J02 | Grounded reading | Evaluate summaries, answers, semantic search and natural-language navigation against known pages. Verify citations, visible source text and handling of absent evidence. | U |
| J03 | Classification and analysis | Score classification, invoice and table extraction and contract comparisons. Inspect references for every changed clause or amount. | U |
| J04 | Reviewable generation | Preview bookmarks, file names, restructuring and translation. Reject, accept and undo each suggestion. Confirm no edits occur without review. | U |
| J05 | Untrusted text and compute | Embed misleading instructions in generated documents. Confirm no execution, exfiltration or independent approval of edits. Measure consumer CPU performance first and RTX 3090 separately if available. | U |

## Interface · M3 onward

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| U01 | Visual hierarchy | Inspect vector icons, typography, spacing, contextual tools, empty states and long labels in both themes. Record paths and actions to common and advanced commands. Remove inactive controls and placeholders from release builds. | [P](TEST_RESULTS.md) |
| U02 | Customisation and keyboard | Customise toolbars, use shortcuts and command palette, navigate by keyboard only and check persisted choices, focus order and visible focus. | [P](TABS.md#customise-toolbars) |
| U03 | Displays and scaling | Move between monitors at different DPI and resolutions. Inspect screenshots at normal and high scaling for clipping, hit areas, tiny text and contrast. Include a Windows contrast theme. | [P](TEST_RESULTS.md) |
| U04 | Pointer, touch and stylus | Drop files and pages, select text by touch, zoom, annotate by stylus and test pointer capture loss. Compare geometry. | [P](TEST_RESULTS.md) |
| U05 | Accessibility | Run screen reader and keyboard-only workflows for open, find, Edit, save and errors. Verify names, roles, values, live progress and correct focus return. | [P](TEST_RESULTS.md) |
| U06 | Responsiveness | Invoke long operations, track meaningful progress and issue cancellation from the UI. Verify input and rendering remain responsive and no partial export appears successful. | [P](TEST_RESULTS.md) |

## Measurement gates · M12

Use the performance report for fixture IDs, OS, CPU, GPU, display refresh, build type, run counts, cache control, idle interval, memory definition and freeze threshold. Report median and p95 latencies, frame times and peak memory. Keep small, large-byte and high-page-count tests separate.

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| P01 | Launch | Measure process start to usable window. Reader targets under 100 ms warm and under 500 ms cold. | [F](PERFORMANCE.md) |
| P02 | Open | Measure open request to legible first page. Target under 200 ms for small files and under 1 s for large files where feasible. Document misses. | [P](PERFORMANCE.md) |
| P03 | Scrolling | Measure sustained frame delivery and frame times during actual scroll. Target at least 60 FPS normally and 120 FPS on supporting displays. [Offscreen update coverage](PERFORMANCE.md#completed-reader-scroll-updates) measures Qt painting. Physical presentation and dense scroll checks remain open. | [P](PERFORMANCE.md#completed-reader-scroll-updates) |
| P04 | Idle resources | Measure idle memory below 50 MB for Reader and 150 MB for Editor. Check idle CPU below 0.5%. Include worker and shared-memory accounting. | [F](PERFORMANCE.md) |
| P05 | Large bytes | Open a valid PDF at least 10 GB in size. Read content past 32-bit offsets, navigate near end and exercise search, scroll and cancellation. | [V](DENSE_RESULTS.md) |
| P06 | Page count | Open a separate PDF with at least 100,000 pages. Jump, search, scroll and return to page one. Verify final-page content and bounded memory. | [V](PERFORMANCE.md) |
| P07 | Stability | Detect zero freezes during processing and zero unexplained data loss. Run repeated open, edit, save and close cycles with leak monitoring. | [P](PERFORMANCE.md) |

## Delivery and owner gates · M1–M15

| ID | Scope | Acceptance check | State |
|---|---|---|---|
| Q01 | Platform and distribution | Check Windows 10 and 11 x64 fresh, non-admin environments. Confirm exactly two primary desktop apps. Exercise normal workflows offline on CPU without accounts, telemetry, ads, cloud dependencies, artificial limits or payments. | [P](TEST_RESULTS.md) |
| Q02 | Provenance and licensing | Track pinned dependencies, transitive libraries, fonts, models, codecs, OCR packs and licence obligations in the SBOM. Verify commercial reuse, redistribution, notices and source availability. Check naming conflicts including Xpdf before public branding. Compare [wheel notices](LICENSING.md#wheel-notice-reconciliation) in both build environments. | [P](LICENSING.md) |
| Q03 | Reproducibility and architecture | Build from a fresh checkout with recorded toolchain. Run formatting, static analysis, automated Windows CI, tests and packaging. Review public APIs, portable engine boundaries, dependency choices and benchmark evidence. | [P](TEST_RESULTS.md) |
| Q04 | Corpus | Regenerate fixtures with recorded provenance and ground truth. Include 1, 100, 1,000, 10,000 and 100,000 pages, large bytes, scanned books, plans, manuals, photos, invoices, reports, contracts, multilingual scripts, varied fonts, forms, signed and protected PDFs, damage and unusual structures. Keep private material out of source and logs. | [P](TEST_RESULTS.md) |
| Q05 | First regression | Automate real Reader open, navigate, zoom, select, highlight, click Edit, assert preserved state, rotate, undo, redo, save copy, close and reopen. Independently verify highlight placement, rotation and unchanged source bytes. | [V](TEST_RESULTS.md) |
| Q06 | Failure safety | Inject low space, interruption, locks, source replacement, output collisions, cancellation and failed exports. Verify recoverable edits, intact originals and no success report for incomplete output. | [P](TEST_RESULTS.md) |
| Q07 | Owner preview | Require stable R10, R18, A03, A07, A15, A16, C conversion samples, D04, E01–E05, B01, B02, R14 and U06 workflows. Supply acceptance steps, visual differences and test evidence. Identify physical printing separately. | [P](TEST_RESULTS.md) |
| Q08 | Packaging | Check installer, portable package, both executables, source and build identifiers. Install, launch, upgrade, uninstall and repeat on clean Windows. Verify preservation of user files and correct shell cleanup. | [P](TEST_RESULTS.md) |
| Q09 | Release assessment | Run full regression, integrity, stability and accessibility suites. Document independent assessment, supported features, limitations, commands, evidence, matched competitor results and remaining roadmap. Resolve release blockers before release-candidate status. | [P](TEST_RESULTS.md) |
| Q10 | Continuity | Check status, decisions, tasks, benchmark reports, known issues, handover and revision history. Reproduce the latest build and resume the exact next command without relying on chat history. | [P](TEST_RESULTS.md) |
