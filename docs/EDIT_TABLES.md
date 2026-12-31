# Edit a table row

In Editor choose **Pages → Edit table row** on a page with a ruled text table. Select the table and row. The editor shows the original text beside the editable text. A label such as **2.1** means column 2, line 1. Double-click a value under **New value** to change it. Edit one cell or several cells in the same row.

Select a cell, fill its first line if blank and choose **Add line** to type another line below its last entry. **Remove last line** drops the final line of that cell. Move any text you want to keep before removing it. Each remaining line needs a value.

Choose **Preview** to review the page. Check the spelling, alignment and space between the text and the rules. Changing a value clears the previous preview. **Reset changes** restores the original row and unlocks the row and table selectors. **Apply** commits the row in a single undo step. Save a copy to retain the edit.

## Supported layout

The editor detects complete ruled grids with digital text. Each existing line must be a complete text run in its original font. Editing lines in place preserves their baselines. Changing the number of lines keeps the original grid, font size and color and centers the baselines around their previous midpoint. The first line sets the horizontal alignment for the new block. Nearly equal horizontal margins indicate centered text. Otherwise the closer edge anchors the new value. This is inferred from the page geometry and may differ from the author's intent.

Adding lines requires an independently positioned text run. When splitting one line, the baseline spacing is 1.3 times the font size. Existing multiline cells need regular baseline spacing, one font and color, and normal character spacing to change line count. The preview checks that all lines fit.

An empty cell accepts one or more lines. The editor uses the first populated cell to its right, or the nearest populated cell to its left if there is none to the right. The new text inherits the neighbor’s font, color and horizontal alignment. With a single-line neighbor, new lines are spaced at 1.3 times the font size around its baseline. With a multiline neighbor, the editor uses the spacing and midpoint of its baselines. For example, a single new line sits halfway between the baselines of a two-line neighbor. The neighbor must have consistent styling, alignment and spacing, with text that can be positioned independently. Each line must fit inside the original cell. Check the preview carefully when adjacent columns use different styles.

A value that would run into a rule is refused. Shorten the value or reset the draft. Empty rows, merged cells, scans, substituted fonts, complex kerning and cells overlapping links or annotations are outside this workflow. The editor does not insert or delete rows.

## Verification

The worker extracts the grid again after changing the PDF text instructions. It checks every cell value, page character order, neighboring glyph positions and changed run alignment. Save Copy checks character order and positions on surviving edited pages. The source tests compare left, centered and right-aligned changes with independently typeset pages in PDFium. They also check pypdf text order, repeated edits, recovery and preservation of an adjacent internal link.
