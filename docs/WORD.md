# Editable Word export

Available in the [5ba5c7e engineering build](TEST_RESULTS.md). C01 covers both directions. The initial implementation supports PDF to DOCX only.

## Try it

Open **Editor** on a trusted text PDF. Choose **Export**, **DOCX**, then select a range of physical pages, including both ends. **Choose file** opens the native save dialog. Use a new filename on your own fixed NTFS drive. Check the text, tables, pictures, page breaks and reading order in an independent editor before sharing. Cancel during export to discard the pending result. An existing destination stays intact.

A useful first test is the first two sheets of Service review.pdf. Try a page move first, then export. The DOCX should follow the current order and the pending change should still be available to undo. For a table test use the generated two-page Harbour inspection fixture in tests/test_docx_reference.py. Exporting the second sheet alone should give a heading, an editable 3 by 3 table and follow-up text without the first page or its picture.

## One highlight

A single horizontal yellow highlight on opaque black text can follow the marked characters into Word. The exporter recognises the native shape, group blending, colour, corner points and final paint operation. The annotation metadata must agree with the painted geometry. The output uses a yellow Word text highlight. Other colours, multiple highlights, custom shapes, notes and non-black lettering are unsupported. A document with other markups can be refused or export without that markup. Always compare before sharing.

## What changes

* Pages reflow on Letter paper with an explicit page start at each source boundary. Text can wrap and extend onto more than one sheet. Landscape and rotated text can become upright. The exporter tries to read a clear two-column layout down one column at a time. Ambiguous arrangements, footnotes, vertical writing and mixed right-to-left runs need inspection.
* Local font families substitute for original faces. Bold, italic, size, colour, superscript and basic direction use the PDF spans. Light lettering gets a dark foreground. Larger bold lines can become heading styles and simple leading bullets can become real Word lists. Paragraphs and heading levels are inferred. Indentation, numbering, hyphenation and reading order may differ.
* Some fully ruled rectangular grids become editable tables. Ambiguous grids, merged cells, rotated pictures and complex rules can leave ordinary text. Grid borders and column widths can change.
* Pictures are inline RGB previews from the visible page, on white, bounded by 3 pixels per point, 8 million pixels and 8,000 pixels on either axis. They can move or include other painted content. Embedded files, original image metadata, links and PDF document properties are not transferred. Standalone vector art is omitted. Forms, annotation fidelity, active links, floating pictures and page design are unsupported.
* A selected range without editable text, a drawing with no usable content or a page with recognised invisible OCR, alternative text or ambiguous overlaps can be refused. Pick a different range. Some valid highlights and decorative rules can trigger these guards. Do not expect a scan to turn into editable text here. For scans, use the separate OCR and searchable PDF tools.
* **Hidden text can still become visible.** Drawing order, contrast, masks, tiny letters, blends, clipping and overlap are only checked heuristically. In particular, visible ink elsewhere in a text span can mask a covered word. Never use conversion to remove confidential information. Keep all outputs private until checked.

## Independent checks, 29 December 2026

Two generated reports, blank bookends, two columns painted right-to-left, five scripts, a 2 by 2 table, and quarter-turn pages produced seven files. Three additional files with invisible content were refused. A program using [python-docx 1.2.0](https://python-docx.readthedocs.io/en/latest/api/document.html) added a paragraph, saved and compared all prior text nodes. The [SDK test](../benchmarks/word_validation/Program.cs) independently validated both original and edited WordprocessingML for Office 2007 and 2021 with no reported schema errors. It removed the added paragraph and checked the measured structure and content again. An intentional invalid package failed validation. This does not establish Microsoft Word behaviour.

[LibreOffice Writer](https://help.libreoffice.org/latest/en-US/text/shared/guide/convertfilters.html) 26.8.4.1 opened the seven files headlessly with a private profile and wrote 12 PDF pages. PDFium measured the results.

| Measure | Observation |
|---|---|
| Generated tokens in expected order | 218 of 218 excluding bullet glyphs. Hebrew phrase and intended column order preserved. |
| Harbour review | 114 of 114 tokens, six separate prose paragraphs, four semantic headings, two native list items and all nine editable cells. |
| Bookends and rotation | Blank first and last sheets retained. One marker on each of the two rotated sheets. |
| Borders and bounds | Sampled all 22 table rules. Ink present within each of 1,084 non-space character boxes at 144 dpi. Minimum outside ink margin 59.5 pt. |
| Picture fidelity | Image placements retained 480 × 180 and 256 × 96 pt. Largest per-channel mean absolute error was 1.91 of 255 between rendered crops. |
| Layout change | Harbour picture moved up about 135 pt. The first paragraph wrapped later. A one-column flow replaced the source columns. |

Observed on synthetic data only. The reference token order came from the generated content. On the input PDFs the right column was painted first and raw PDFium Hebrew extraction did not match logical order. The output matched the intended phrases. The heading style, bullet and cell checks use XML as well as rendered text. No claims about tagged accessibility, OCR quality or fidelity for a new document.

Before guard corrections, a white cover, a thick stroke, text behind an image, an overlaid word and disjoint clips could reappear or duplicate text. The narrow stroke, equal-colour, clip and repeated-origin tests are in tests/test_docx_export.py. A wide clipped curve caused a false refusal on Riverwalk page 1. The adapter now restricts stroke bounds only when a single rectangular clip matches the native scissor. Nested restores and siblings are in tests/test_word_clip.py. The document's own coloured map is still vector artwork and will not appear in Word.

Local evidence includes build/word-probe/layout1, layout2 and layout3, build/word-validation/layout3.json, build/docx-review/export-5a2v4h2n/results.json and build/word-render/layout1/{run,measure}.json. The Writer render used layout1. The complete uncompressed part lists and bytes matched between layout1 and layout3 for all seven documents. The measured inputs are local and generated, with a documented reproduction fixture in the repository. Source comparison and component choices are in [technology research](TECHNOLOGY_RESEARCH.md#editable-word-conversion).
## Text on a matching background

29 December 2026. Release blocker for DOCX in ac5dca0 and earlier. In a generated test half a number was black on a black rectangle. Another test placed a narrow line under white letters on white paper. The visible page matched a reference without the concealed characters in PDFium at 144 and 288 dpi. In the first test the page showed 1234, but word/document.xml contained 12345678. In the second it contained SECRET. The initial failing tests are in build/docx-underlay1.log. One assertion incorrectly required the thin rule to be pixel-identical at 72 dpi too. At that scale antialiasing differed by a few units. The independent comparison at 144 and 288 dpi is exact. See build/narration-review/word.py. Controls in tests/test_docx_export.py must refuse such files.

Visible ink also cannot verify character meanings. A synthetic font map in build/narration-review/mapping.py exposed ZERO as the text layer for graphics that rendered as PAID. Compare critical wording, figures, reading order and symbols against the visible original. Never use conversion for sanitisation.
Subsequent development source checks earlier path geometry and background colours and compares each traced text operation with the background before exporting. A supported grid may consist of many ruled segments in one operation. The first version declined a valid three-column table because the bounding rectangle covered all its cells. The revised check separates supported axis-aligned rules. The synthetic grid, hidden suffix following italic text, two earlier failures and additional cases in build/word-visibility3.log passed as part of 106 tests in 2.98 seconds. Independent review refused eight hidden suffix variations, three matching-ink backgrounds and the partial digits and rule examples. Three contrasting samples on dark backgrounds were accepted. These are bounded checks. Invisible text in unusual documents, deceptive font mappings, clipping, semantic fidelity and sanitisation are not generally verified. Packaged correction and clean Windows trial are still pending.
29 December, packaged f189a1d. The hidden-digit fixture is pixel-identical to the approved four-digit control in PDFium at 72, 144 and 288 dpi. The application refused the DOCX and no exported file was found. Both immediate shutdown attempts raised a Qt lifetime exception after the warning closed. See [test record](TEST_RESULTS.md). A subsequent source change delegates message disposal to Qt. Require both refusal and a clean exit on new binaries.
The next build ea07b5b passed the refusal and clean shutdown test twice. See build/word-hidden-ui-gzzivm1x and build/word-hidden-ui-hc23lgfc. This confirms the supplied regression case only.
## Nonprinting spot colours

On 29 December 2026 a synthetic receipt exposed a cross-renderer difference. The PDF sets an eight-digit label with the last four digits using the special None colourant. [ISO 32000-1, section 8.6.6.4](https://udp.adobe.io/document-services/docs/assets/35e4369068f86065372c18787171a17e/PDF_ISO_32000-1.pdf#page=166) specifies no visible effect from this colourant. PDFium rasterised the same four-digit image with and without the extra digits at 72, 144 and 288 dpi. PyMuPDF 1.28.2 rendered and extracted all eight. A contrast check within the same renderer could miss this.

After 9838c2a, core/ink.py inspects resolved resources before using contrast to authorise editable text or narration. The check follows page inheritance, nested Form XObjects, normal annotation appearances and colour-space wrappers. It declines Separation, DeviceN, NChannel, unverified patterns, graphics-state soft masks and unsupported combinations. Even an unused resource may block a page. Limits include 4,096 entries, 16 levels of resource nesting and eight levels of colour-space nesting. Neither the content streams nor colour profiles are comprehensively validated.

The new check stops the ticket in Word and [spreadsheet export](TABLES.md) and prevents [Read aloud](READ_ALOUD.md) from sending a passage to a voice. It does not correct the underlying display, print, raster image or OCR in cases where renderers differ. Raw text and JSON still include extractable content. Check the source independently. tests/test_ink.py and tests/test_ink_workflows.py cover normal and nonmarking text. Test the built Editor with tests.frozen_word --reject-spot.
