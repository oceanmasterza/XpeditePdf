# Static SVG and PDF

## Create a PDF

Choose **Create PDF > From SVG**. Select a local UTF-8 .svg file and choose a new PDF filename. XpeditePdf uses the SVG viewport at 96 CSS pixels per inch. A 96 by 48 pixel drawing becomes a 72 by 36 point PDF. Dimensions declared in inches or points keep their physical size. Check the page and text before sharing. Fonts come from the local system and substitution can affect spacing or glyphs.

Supported artwork includes paths, ordinary shapes, groups, clips, basic linear and radial gradients, text, simple inline presentation styles and embedded PNG or JPEG data. Files must be self-contained. External references, scripts, animation, stylesheets, DTDs, processing instructions, filters, comments and unsupported elements or properties are rejected. A reference can reuse a local shape. General symbol libraries are unsupported. Development source also compares normalized character counts, ignoring whitespace, and refuses missing glyphs. That check can reject deliberately hidden or off-page labels. It does not verify reading order or certify every glyph or effect.

The input limit is 8 MiB, 50,000 elements, 50,000 non-space text characters and 48 levels. An embedded image can contain up to 12 million pixels with a combined budget of 24 million. PDF sides must measure 1 to 14,400 points.

## Export the current page

Choose **Export > SVG**. Text becomes outlines. There is no selectable text layer. The SVG can still contain hidden artwork, clipped geometry and embedded images. Do not use this as a redaction tool. Gradients and some other effects can become raster images. Complex masks and unsupported references can stop export.

XpeditePdf uses MuPDF to generate paths, validates the static markup and converts it back through a separate renderer. It compares the page dimensions and rendered previews before publishing to a new file. The comparison is sampled at up to 1,024 pixels on the long edge and at most three pixels per point. It cannot guarantee detailed print fidelity. Inspect the result at the intended size.

## Engineering notes

The [svg2pdf-py binding](https://pypi.org/project/svg2pdf-py/1.1.0/) wraps [Typst svg2pdf](https://github.com/typst/svg2pdf). A synthetic clipped gradient rendered as black without clipping through MuPDF's SVG reader. Qt SVG preserved the gradient but painted outside the clip. The Rust converter retained both and produced a vector PDF. Tests independently sample the result through PDFium. See [test results](TEST_RESULTS.md).

## Round-trip measurement

Run python -m benchmarks.svg from the project environment. The fixture has 200 labelled groups, 2,400 bars and a clipped colour band. PDFium read every label in order from the first PDF. The exported SVG had 2,415 paths and one raster image. Reimport retained the outlines and had no searchable labels. At one and four pixels per point, worst mean channel differences between the PDFs were 2.663 and 0.637 out of 255 respectively. This measures one synthetic drawing on the development PC.
