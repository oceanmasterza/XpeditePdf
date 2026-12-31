# Replacing a paragraph

Use the [owner exercise](OWNER_TESTS.md#replace-a-paragraph-beside-a-drawing) with the matching test kit. Available in [5ba5c7e](TEST_RESULTS.md). Retain the original. A direct text edit can leave old content in the saved copy. It is unsuitable for hiding sensitive information.

## Selection and layout

Drag from the first to last word, or find the complete phrase including punctuation and press **Select match**. Search can expose a separate highlight for each line in one phrase. The selector requires both the word sequence and exact highlight geometry. Substrings, merged search rectangles and ambiguous repeats may be unavailable through search selection.

Select at least two complete lines in a single horizontal paragraph. The Editor checks the unrotated coordinates and requires the selected lines to be consecutive in the PDF paint order. A paragraph needs a common left margin, consistent baselines, the same supported standard PDF font, size and colour, normal tracking and an unobstructed area. Each row must be one complete text string. Capitalisation and punctuation are preserved. Enter a single paragraph with ordinary spaces. Preview is mandatory. Use a shorter replacement if the text does not fit.

The widest original line defines the available width. The engine packs whole words at the existing size on the existing baselines. Empty trailing rows lose their text. Unselected text, the position of other objects and the page size stay fixed. No new rows, page breaks, hyphenation, embedded font reflow, font substitution, mixed styling, RTL layout, tagged text editing, superscripts or column reconstruction. Ordinary one-line replacement is a separate operation and may adjust type size with a preview.

Selection and replacement remain deliberately conservative. Some simple-looking PDFs have complex text runs, overly broad drawing bounds or unusual glyph maps. The Editor can decline them. A refusal cannot certify the document. Check every output in a second viewer.

## Implementation and review

The [layout engine](../core/reflow.py) shares the word editor's native text trace, PDF lexer, font resolver, glyph widths, page isolation and rendered checks. Multi-line edits use version 3 of the replacement operation. A fresh candidate is generated for preview, application, recovery, undo and redo. It changes only the selected string operands. It copies shared stream containers and binds each record to the original lines, font, size, colour, coordinates and applied line breaks. Each before-and-after comparison includes a blank rendering to check the visibility of the original and replacement. Central strips test for ink and taller crops distinguish edits above the cap height. The word editor now also rejects unsupported stream properties and checks for standard-font glyph overhangs.

The independent tests use [ReportLab and PDFium](../tests/test_reflow_reference.py) plus strict pypdf. They compare saved pages with separate reference typesetting, including text order, glyph positions, exact RGB pixels, fixtures at four quarter turns, undo, redo and recovery. [Shared streams](../tests/test_reflow_streams.py) cover text arrays, multiple lines in a single text object and page siblings. [Geometry cases](../tests/test_reflow_edge.py) include crop edges, unusual metadata, labels, accents and descender collisions. [Dialog checks](../tests/test_reflow_dialog.py) cover late replies, inline errors, stale selections, keyboard input and applying the preview through a document worker.

Reported before accepting the change, an italic f lost 92 dark pixels at a crop or covering badge in a 4× PDFium image. A nearby superscript label intercepted 26 pixels. A separate preceding f crossed into the new text by 20 pixels. At 25.5 pt leading, a descender met an accent across 60 pixels. The unobstructed 31 pt control remained editable. A stream-specific XML attribution was lost on rewrite. These independent probes in build/reflow-qa-rec now give the expected refusals. Overhangs required checks beyond the nominal advances. Exact uniform colour of new lettering and all possible interactions with surrounding ink remain unproven.

## Local reproduction

Run with the environment in [the build instructions](../README.md). Run GUI checks separately from any other Windows automation.

```powershell
.venv/Scripts/python -B -W error -m pytest -q tests/test_reflow_reference.py tests/test_reflow_streams.py tests/test_reflow_edge.py tests/test_phrase_selection.py
.venv/Scripts/python -B -W error -m pytest -q tests/test_reflow_dialog.py tests/test_text_choice.py
```
## Evidence in development

29 December 2026. The four engine/selection modules above passed 60 tests in 2.34 seconds in build/reflow-engine1.log. On a new single-line edit and paragraph test, the original crop, artwork and metadata failures reproduced in build/reflow-edge1.log. The first guard also refused 12 valid replacements on earlier-painted backgrounds and clipped strokes. Shared clip checks and bounds limited to protruding glyphs restored those cases. All 99 targeted checks passed in build/reflow-edge3.log. Separate edge4 and edge5 logs reproduced collisions from nearby ink and between adjacent lines. Both now pass as refusals.

During an overlapping UI Automation run, build/reflow-source2.log recorded a handled Windows 0x8001010d during Qt event processing. Offscreen build/reflow-source3.log passed 289 checks but logged the previously seen [0x80040155 printer construction diagnostic](PRINT_PREVIEW.md). These diagnostics are not clean desktop runs. Dark and light inspection with synthetic test values in build/reflow-ui-review-tatl16xj confirmed the line count, real PDF preview, legible warning and disabled Apply on overflow. See [local engine measurements](PERFORMANCE.md#paragraph-beside-vector-artwork).
29 December 2026. An isolated native rerun passed 325 checks with no Windows diagnostics. Packaged 5ba5c7e passed the pier inspection exercise including independent rendering and text positions. See [package evidence](TEST_RESULTS.md).

### Several internal links

In Editor, select the entire paragraph and choose Replace. Review the destination beside each linked word or phrase. Keep each passage exactly once. They can change order or exchange lines. Preview keeps each phrase on one line and moves all clickable areas together. Use Tab to reach long instructions and Ctrl+End to read the last destinations.

Editor checks the final positions together, so a link may take another link’s former place. If the final margins overlap, if a link covers unrelated words or if the same phrase occurs twice, change the wording or adjust the original rectangles in Edit page links. External actions and links spanning more than one line remain unsupported.
