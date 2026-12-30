# OpenDocument presentations

Use trusted local files. Both conversions run offline without launching Impress.

## Export from PDF

Choose **Export > ODP** in Editor. Select a page range and a new destination. Each page fits proportionally on a common canvas. The presentation uses the current page order and pending edits. Simple text runs, solid rectangles, straight lines and isolated pictures can be edited separately. Complex pages, including annotations and forms, may become single pictures without searchable text. The completion notice lists up to 15 affected page numbers.

Review the layout, fonts and objects before sharing. Moving an editable object can reveal covered text. Never rely on this export for redaction.

## Create PDF

Choose **Create PDF > PPTX or ODP**, select a self-contained .odp file and choose a new PDF name. Check text selection, positions, colours and pictures. Supported content includes basic title slides, static paragraphs, straight lines, rectangles and uncropped embedded PNG or JPEG pictures. Speaker notes are omitted. Text spacing is approximate and long lines can overflow. Font substitution, formatting and reading order can change. Hidden slides, linked images, visible master artwork, lists, tables, transformed groups, transitions and animations can prevent import. Simplify a copy first.

Simple nested groups can contain supported objects in slide coordinates. Import draws each group together in its stacking position. A fixed-size rectangular text box saved by Impress from PowerPoint can import if it matches the standard ooxml-rect geometry. XpeditePdf does not evaluate shape formulas. Auto-sizing on these boxes, rounded corners, group transformations, shadows and other custom shapes can prevent import. Use at most 16 levels of groups. Groups and their contents count towards both the 2,000 object slide limit and 21,000 object document limit.

Use up to 250 slides and 96 MiB per file. Import requires slides of one size with sides from 1 to 56 inches. Limits include 5,000 package parts, 32 MiB per part, 192 MiB expanded, two million characters, 2,000 objects per slide, 12 megapixels per image and 80 megapixels overall. The intermediate SVG is limited to 8 MiB per slide. An exported file with many pictures or fine detail can exceed these import limits. Try smaller ranges.

## Independent comparison

Run `python -m benchmarks.odp .deps/office-26.8.4/local/program/soffice.com` with the project environment. The benchmark generates its own documents and uses a temporary headless LibreOffice profile. It compares direct import, Impress rendering and import after an Impress resave. A second fixture checks title and subtitle placement on an Impress-generated slide. A grouped variant checks drawing order and the positions of objects after an Impress resave.
