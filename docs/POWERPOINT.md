# PowerPoint exchange in development source

Use trusted local copies. Neither direction launches Office. This is partial support for static slides. Check a copy before relying on the result.

## Export from PDF

Choose **Export > PPTX**, select an inclusive page range and choose a new destination. The presentation follows the current page order, including pending edits. All slides use one canvas sized to fit the largest selected width and height within PowerPoint limits. Each page is centred and scaled proportionally.

Simple horizontal text runs become positioned text boxes. Solid rectangles, straight lines and isolated pictures can be moved separately. Pictures use visible RGB pixels. Complex pages, including pages with annotations or form widgets, can become a single picture. The completion message identifies the first 15 such page numbers in the source. A picture has no searchable text.

Check fonts, spacing, order and alignment. An editable object can reveal covered content when moved. This export is unsuitable for redaction. Use a sanitised source before sharing.

## Create PDF from slides

Choose **Create PDF > PPTX or ODP**, select a self-contained .pptx and save to a new PDF. Check slide size, text selection, placement, pictures and colour. Simple text, tables, rectangles, ellipses, straight lines and uncropped PNG and JPEG pictures are supported. Text uses explicit paragraph lines and approximate spacing. It can overflow a box. Theme colours, fonts, alignment, bullets, effects and wrapping can differ. Tables retain grid positions, merged cells and explicit solid fill colours. Table borders use a uniform grey stroke. A table can have up to 2,000 cells. Master artwork, speaker notes and transitions are omitted. Hidden slides, external relationships, charts, groups and many other complex objects stop conversion. Simplify a copy or use the originating program for these files.

## Limits and evidence

Up to 250 slides and 96 MiB per presentation. Slide sides range from 1 to 56 inches. Import limits include 5,000 package parts, 32 MiB per part, 192 MiB expanded, 2,000 objects and 8 MiB of intermediate SVG per slide. Some high-resolution pictures exported to PowerPoint may exceed the import limits. Saving checks the staged output before publication. Import checks dimensions and character counts, which cannot guarantee reading order.

## Independent slide comparison

Run `python -m benchmarks.powerpoint` with the project environment for the XpeditePdf round trip. To measure independent rendering, pass the absolute path to an x64 LibreOffice soffice.com to `python -m benchmarks.impress`. The benchmark generates its own 24 pages, uses a temporary LibreOffice profile, converts without a desktop window and checks the saved slide XML and PDFium output. No Office application is required for normal XpeditePdf operation.

On 30 December 2026 the fixture retained 20 editable headings, 240 rectangles and four picture slides across four orientations. PDFium recovered every expected heading. At 144 dpi the table reports the largest mean absolute channel difference per page on a 0 to 255 scale. Heading displacement measures the largest movement of any edge of the dark text area.

| Rendering path | Average | Worst | Maximum heading displacement |
|---|---:|---:|---:|
| XpeditePdf to PPTX and back | 0.170 | 0.798 | See baseline tests |
| LibreOffice Impress 26.8.4.1 rendering XpeditePdf PPTX | 0.311 | 0.791 | 1.5 pt |
| XpeditePdf importing the Impress resave | 0.094 | 0.328 | 1.5 pt |

These are synthetic cases. Fonts, Microsoft PowerPoint rendering, complex templates and clean Windows installations need broader validation. This source includes fixes after 640945b for fragmented text boxes, baselines and static tables.
