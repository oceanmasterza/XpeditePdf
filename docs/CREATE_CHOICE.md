# Creating a PDF

In Reader or Editor, select **Create PDF…** on the welcome screen or in the document header. **Ctrl+N** works in either place.

## Blank pages

Choose A4, Letter or Custom. Set the orientation and page count from 1 to 1,000. Custom width and height are in millimetres. Use a decimal point or comma without thousands separators. The sheet preview follows your dimensions. Changing orientation swaps width and height.

The supported range per side is 10 to 14,400 PDF points, approximately 3.528 to 5,080 mm. The A4 preset is 210 × 297 mm and Letter is 215.9 × 279.4 mm.

## From images

Choose **Add images…** to select JPEG, PNG or TIFF files. Check the numbered rows from top to bottom. Each TIFF frame becomes one page. See [scan options](TIFF_CHOICE.md). Hover over a row to see the full path. Select a row with the mouse or arrow keys. Use **Move up** or **Move down** to reorder it, or **Remove** to leave it out. With focus in the file list, use **Alt+Up**, **Alt+Down** or **Delete**. In source after d0aee2d these shortcuts act only inside the list, including the keypad equivalents with Num Lock off. Removing a row leaves the source file alone.

Use single-frame RGB or grayscale images up to 8 bits per channel. PNG transparency is supported. CMYK, animated images and multi-frame formats other than supported TIFF scans are unavailable. The image resolution determines the physical page size, with 96 dpi as the fallback. **JPEG metadata is retained**, potentially including GPS location. Review metadata before sharing a PDF.

The current limits are 1,000 pages, 50 megapixels per frame, 64 MiB per input file, 512 MiB of input files and 600 megapixels of TIFF scans in total. The PDF worker checks the files during creation.

## From Markdown

In Reader or Editor, choose **MD, EPUB, HTML**, then **Choose MD, EPUB or HTML**. Open a local UTF-8 .md document. Save to a new PDF and check the result before sharing it. To try a round trip, open it in Editor and choose **Export**, **MD**, a page range and a new .md filename.

The importer uses Mistune's parser with pipe tables. It lays out searchable A4 pages with headings, emphasis, lists, indented quotations, inline and fenced code, and ruled tables with repeated headers. It prints full HTTP and HTTPS addresses next to their labels. Only the displayed address links to the website. No page content is downloaded. Images, raw HTML, relative links and other link schemes are unsupported. Remove them first. Code is printed as text. Long tokens can wrap, including in code. Inspect indentation and line breaks before reusing code.

Use at most 512 KiB, 8,192 characters per source line, 12 columns per table and 1,000 pages. Each row with its header must fit on one page. Use left-to-right text in supported fonts. Some characters and combining sequences are rejected. The output does not retain a hidden copy of the source.

Export estimates structure from visible text and geometry. It can identify two heading levels, bold and italic runs, bullets, sequential numbers, plain fixed-pitch blocks, printed web addresses and simple ruled tables. Pictures become omission notices. It skips empty pages and separates populated pages with a horizontal rule. Complex layouts can change reading order. Formatting, list nesting, code language labels, page boundaries, links without printed addresses, column alignment and repeated headers may change. Check the editable text against the original. A textless range can be refused. This is not a redaction tool.

## From text

Choose **TXT or ODT**, select one local .txt file and save to a new PDF. Both Reader and Editor create searchable pages. Long lines wrap, preferably between words. A form feed starts a new page. Consecutive form feeds keep blank pages. Empty text creates a blank page. No text is invented for an empty page.

Use UTF-8 with or without a byte order mark. The importer normalizes CRLF and CR to LF, composes Unicode characters to NFC and expands tabs at four-character stops. It retains indentation, blank lines and final line endings after normalization. A fallback font covers some Chinese, Japanese and Korean characters. Check alignment on mixed-script lines because character widths can differ. Unsupported glyphs, controls, right-to-left text and remaining combining marks can prevent creation. The limits are 4 MiB, 100,000 characters per input line and 1,000 output pages.

**Exporting the text again**. A small PDF page entry records wrap and break flags, a random document group identifier and a checksum. The text itself is read from the current PDF glyphs. On unchanged pages XpeditePdf uses matching flags to join automatic line wraps and automatic page continuations in TXT. Explicit form feeds remain. Page JSON keeps a separate record per physical sheet. Other readers may interpret whitespace differently. Page edits, rotation, cropping, reordering or software that drops the page entry can cause ordinary extraction with different spacing or page breaks. Keep the original file.

## From CSV

Choose **CSV or ODS**, then **Choose CSV or ODS**. Choose a UTF-8 CSV or TSV file on a local drive. Set **Delimiter** to comma, semicolon or tab to match your file. Check this field before saving. A .tsv file selects tab automatically. The first row repeats as the header on each new page. The result is searchable. Cells remain literal text, including leading zeros, dates and formula expressions. No formulas are calculated.

Use one rectangular table with at least two columns and one record below the header. Quote fields containing delimiters or line breaks. Double a quotation mark inside a quoted field. Use explicit line breaks for tall cells. Each record must fit on one page with the header. Check the [table format limits](TABLES.md#csv-import) before creating large tables.

## From XML

In source after c53c6f8, select **From XML** and choose one [word positions XML export](BATCH.md#word-positions-xml). The PDF shows the extracted words as searchable horizontal text, including any hidden OCR text. The [JSON transcript limits](#from-json) also apply. The file must be UTF-8 XML 1.0 without namespaces, document type definitions, processing instructions or external references. Use decimal coordinates without exponent notation, up to 64 characters per number. Use positive page numbers up to 2,147,483,647, with at most ten digits. Check the [schema](astra-words-v1.xsd) and review each page after conversion.

## From JSON

In source after bc52a2c, choose **From JSON** and select one [XpeditePdf word positions export](BATCH.md#word-positions-format) from a fixed local drive. The result is a searchable, text-only PDF. All extracted words become visible, including previously hidden OCR text. Check it against the original before sharing. Each word is set horizontally and fitted to its displayed box. Sideways and vertical words may look stretched. Original fonts, images, shapes, forms and signatures are omitted. The plain page text JSON array is a separate export and cannot be used here.

Use version 1 with strictly increasing positive page numbers. Each record creates one page, including blank records. Gaps in numbering do not insert additional pages. Page dimensions must be 10 to 14,400 points. Use positive word boxes at least 0.1 point wide and high inside the page. The importer rejects boxes overlapping by at least half the smaller extent on both axes, unsupported characters, duplicate fields and files whose text and positions cannot be verified after writing.

The limits are 16 MiB, 1,000 pages, 4,096 words per page, 100,000 words in total and 512 printable non-whitespace characters per word. A large export can exceed these import limits. Use shorter page ranges. The embedded font supports a subset of Unicode. Check complex scripts and reading order independently.

## Saving and opening

Select **Create PDF…** and choose a new filename. Existing files are protected. Cancelling the filename picker keeps the dialog settings. While the document is being created, use **Cancel** in the status bar or press **Escape**.

After success, **Close** dismisses the prompt and keeps the current document. **Open** loads the new PDF in the same window. If you have unsaved work, choose **Cancel** at the discard prompt to keep it. The new PDF has already been saved.

## Source verification

Based on `2ce4117`, Windows 11 x64, Python 3.13.6, Qt 6.11.3, 28 December 2026. From a separate PowerShell session without concurrent UI Automation, run the following commands.

```powershell
.venv/Scripts/python -m pytest -q tests/test_create_choice.py tests/test_desktop.py::test_reader_to_editor tests/test_text_choice.py::test_editor_spacing_only_keyboard_rotated_undo_redo_and_pdfium --tb=short -W error
$env:QT_SCALE_FACTOR = '1.5'
.venv/Scripts/python -m pytest -q tests/test_create_choice.py tests/test_desktop.py::test_reader_to_editor tests/test_text_choice.py::test_editor_spacing_only_keyboard_rotated_undo_redo_and_pdfium --tb=short -W error
```

Nine tests passed at default scale in 6.50 s and at 150% in 7.56 s. The tests provide deterministic paths in place of native file pickers. Real worker output was reopened in pypdf and PDFium.

- Three custom landscape sheets measured 720 × 360 pt. A Letter landscape sheet measured 792 × 612 pt.
- A keyboard-reordered pair rendered in the chosen order. The blue, half-transparent PNG without DPI measured 60 × 120 pt and the red 144 dpi JPEG measured 80 × 40 pt. Source bytes were unchanged.
- Cancelling a 1,000-page job left the temporary destination directory empty. Existing-file and picker-cancel cases retained the form values.
- A pending −0.25 pt spacing edit and selected word survived creation followed by **Open** and **Cancel** at the discard prompt. The dialog reread −0.25 pt, Undo still worked and the original bytes matched.

Local review captures are in `build/create-choice/welcome.png`, `blank.png` and `images.png`. Light and dark dialogs and a long title at the minimum window width were visually checked. Screen readers and packaged installation remain separate checks.
