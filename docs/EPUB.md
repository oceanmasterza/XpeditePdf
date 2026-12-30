# Reflowable EPUB books

## Export from PDF

Choose **Export > EPUB** in Editor and select a page range. Each source page becomes a chapter. A detected heading supplies the chapter name, otherwise the contents list uses the original page number. The first chapter label supplies the book title. The export uses a new identifier and leaves language undetermined. It does not copy source file properties.

Try changing font size in a reading app. Check the order of paragraphs, columns, list items, regular ruled tables and figures. Bold, italic and monospace text can carry over. Figures are cropped pictures with generic page labels. Add meaningful descriptions before publishing an accessible book. Exact typography, links, interactive elements and standalone vector artwork are omitted. Some overlaps, invisible text layers, empty pages and image-only ranges stop export. Check the contents before sharing. Never use this as a redaction tool.

## Create a PDF from a book

Choose **Create PDF > MD, EPUB, HTML > Choose MD, EPUB or HTML**. Select a trusted local EPUB 3 file and an unused PDF filename. The reading order comes from the book’s spine. Each chapter starts on a new A4 page and its navigation label becomes a PDF bookmark. Pagination will change.

Use simple, self-contained XHTML with one contents link per chapter. Basic text, emphasis, lists, rectangular tables with up to 12 columns, and standalone PNG and JPEG pictures are supported. Embedded styles, CSS files, fixed layouts, embedded fonts, scripts, protected books, remote resources and links within chapter text are unsupported. Many published books will not import. No files are fetched.

Both directions allow up to 64 MiB, 2,048 archive entries and 16 MiB of XHTML. Export accepts up to 1,000 source pages. Import allows up to 1,000 PDF pages, two million characters, 200,000 body elements, 2,000 picture placements, 16 megapixels per picture and 80 megapixels overall. Large exported books can exceed the import limits.

## Independent checks

With a local Java runtime and EPUBCheck installed separately, run `python -m benchmarks.epub .deps/epubcheck-5.4.0/epubcheck.jar`. The benchmark creates synthetic examples and checks the package, navigation destinations, figure location, table order and reflow at two font sizes. The desktop applications require neither Java nor EPUBCheck.
