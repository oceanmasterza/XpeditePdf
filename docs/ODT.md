# OpenDocument text

## Export from PDF

Choose **Export > ODT**. Select a range with visible text and choose a new name. XpeditePdf uses the same page analysis as its DOCX exporter for editable paragraphs, heading levels, basic emphasis, bullet lists and regular ruled tables. Pictures are cropped page previews. Standalone vector drawings are omitted. A page boundary asks Writer to start a new page. Reflow may create more pages.

Check for covered text, unintended picture content and reading order before sharing. Export is unsuitable for redaction. Complex overlapping graphics and invisible OCR layers can prevent export.

## Create a PDF

Choose **Create PDF > TXT or ODT**, open a self-contained .odt file and select an unused PDF filename. XpeditePdf lays out searchable text on A4, uses headings for bookmarks, and checks the saved text, page count, bookmark list and number of pictures. Review the result against the original. ODT conversion does not launch Writer.

Simple paragraphs, headings, basic bold and italic text, lists, explicit page breaks, rectangular tables up to 12 columns and separate embedded PNG or JPEG pictures are supported. Tables must have unmerged cells. Links become text. Fonts, spacing, colours, numbering, page layout and picture wrapping can differ. Headers and footers are omitted. Fields, macros, tracked edits, linked pictures and unsupported scripts may stop import. Use a trusted local file up to 64 MiB. Import allows up to 1,000 pages and two million characters.

## Independent check

Run `python -m benchmarks.writer .deps/office-26.8.4/local/program/soffice.com` from the project environment, substituting a local LibreOffice executable as needed. The comparison creates its own sample, uses a temporary profile and runs without a desktop window. See [test results](TEST_RESULTS.md) for measured coverage.
