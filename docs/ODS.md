# OpenDocument spreadsheets

## Make a PDF

Choose **Create PDF > CSV or ODS**, select a trusted local .ods file and choose an unused PDF filename. ODS needs no delimiter. Each worksheet starts on a fresh page with a bookmark named after the sheet. XpeditePdf repeats its first row at each page break and verifies the saved cell text. Check dates, leading zeros, multiline cells and page breaks.

Use visible, rectangular data with a header and at least one data row and two columns per sheet. Save a copy with formulas replaced by their displayed values. XpeditePdf uses displayed text when supplied and otherwise takes the saved scalar value. It does not calculate formulas, load links or use installed spreadsheet software. Links become text. Original colours, fonts, number formatting rules and print ranges are not recreated. Check the entire workbook for sensitive content before sharing.

Horizontal and vertical merges are supported within a page. Keep the first row separate from the data. Split any merge that crosses a page break. Hidden sheets, hidden rows and columns, formulas, embedded objects and hidden content in merged regions can stop conversion. Use a simplified copy when needed.

Import limits include 16 MiB per workbook, 64 sheets, 128 columns, 10,000 rows per sheet, 50,000 cells and 1,000 PDF pages overall. Wide tables, unavailable glyphs and unsupported spacing can fail verification.

## Save a spreadsheet

Open an unrestricted, unedited PDF. Choose **Export > ODS**. Select one complete ruled table on the current page, compare its preview with the source and choose **Save ODS**. XpeditePdf checks the selection again before saving. Only the selected table is included. Values are stored as text, including dates, leading zeros and formula-like labels. The first row is marked as a repeating header. Check wrapping and print preview in Calc.

The existing table detector requires a regular grid without merged cells. It accepts at most 900 cells in up to 256 rows and 128 columns. Scans, annotations, forms, protected documents and irregular grids can prevent export. Keep your original until you have reviewed the new file.
