# Standalone HTML

## Export from PDF

In Editor choose **Export > HTML**. Select a page range and a new .html filename. Each source page becomes a section. Open the file offline and check heading order, emphasis, lists, tables and picture placement. A fixed print stylesheet asks the browser to start each section on a new A4 page. Long sections can span several pages.

Pictures are embedded PNG previews. The file has no external dependencies. It omits standalone vector art and interactive objects. Complex columns and formatting can change. Check for covered text and unintended picture content before sharing. Never use this export for redaction.

## Create PDF

Choose **Create PDF > MD, EPUB, HTML** and select a UTF-8 .html or .htm file. Use trusted copies with explicitly closed tags. XpeditePdf places searchable text on A4 pages. A simple document gets a bookmark from its first heading or title. Sections from XpeditePdf exports start new pages with their own bookmarks. Always check the layout.

The importer accepts basic headings, paragraphs, emphasis, lists, rectangular tables up to 12 columns and standalone PNG or JPEG pictures embedded as base64 data URLs. Relative and fragment links retain only the visible label. The importer never opens link targets or adjacent pictures. It refuses scripts, forms, comments, custom stylesheets, remote content and many other HTML features. It recognises its own print stylesheet. Use a local copy up to 64 MiB. Import limits include two million text characters, 200,000 elements, 2,000 picture placements, 16 megapixels per image, 80 megapixels overall and 1,000 PDF pages.

## Verification

Run `python -m benchmarks.html_exchange` with the project environment. This writes a synthetic HTML document and uses an isolated headless browser profile to create a comparison PDF. No printer is involved. It checks A4 page size, section breaks, table text and picture placement. PDFium can report extra line breaks inside words on the browser-generated table page. Check text selection before using a browser PDF for extraction.
