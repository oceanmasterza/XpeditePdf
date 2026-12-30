# TIFF scans in Create PDF and Export

## Combine files into a PDF

In Reader or Editor, press **Ctrl+N**, choose **From images** and select **Add images…**. Use `.tif` or `.tiff` for a TIFF scan. You can combine these with single-frame JPEG and PNG files.

Rows show the file order. Select a row and use **Move up**, **Move down** or **Remove**. With focus in the file list, use **Alt+Up**, **Alt+Down** or **Delete**. In source after d0aee2d these shortcuts act only inside the list, including the keypad equivalents with Num Lock off. Moving a TIFF moves all its frames together. Each frame becomes one page in its original order. The physical size follows the frame resolution, defaulting to 96 dpi when physical resolution is absent.

When the list includes TIFF, the dialog shows the number of files. It leaves frame inspection to the document process. Choose **Create PDF…** and a fresh filename. The status bar reports the actual page count after creation. **Open** uses the normal unsaved-work prompt.

- Use classic TIFF with bilevel, 8-bit grayscale or 8-bit RGB pixels. Build bfdeb8b accepts [tiled scans](TIFF_EDGE.md#tiled-scans) as well as strips. The 85362fd package accepts only strips. Tile width and height must be multiples of 16 pixels. Edge tiles need full padding. The PDF shows only the original image area.
- Supported compression options include raw, Group 4 for bilevel scans, Deflate, LZW and PackBits. Separate colour planes, subimages, embedded TIFF colour profiles, reversed bit order, alpha channels, JPEG-compressed tiles and BigTIFF remain unsupported.
- Each job allows up to 1,000 pages including all frames, 50 megapixels per frame, 64 MiB per input file, 512 MiB of input files and 600 megapixels across TIFF frames. Pixel limits include tile padding and repeated files. Scans that repeatedly reference the same compressed data may exceed the file's byte budget.
- Use PNG for transparency. Embedded JPEG files retain metadata, potentially including location.

## Export a PDF range to one TIFF

In Editor choose **Export** → **TIFF**. Enter the first and last page numbers, both inclusive, and choose a new `.tiff` filename. **PNG** and **JPEG** export only the current page.

Each selected page becomes an RGB image at 144 dpi with lossless Deflate compression. The rendered image reflects current edits. Text, links, vectors and annotations do not remain individually editable or searchable in the TIFF. Keep the PDF for those features.

The range can contain up to 1,000 pages, with at most 12,000 pixels per side, 20 megapixels per page, 600 megapixels total and a file size below 2 GiB. Use a shorter range if the total is too large. The status bar counts pages separately during **Exporting TIFF** and **Checking TIFF**. Use **Cancel** or **Escape** to stop.

## Source verification

Based on `2de7134`, Windows 11 x64, Python 3.13.6, Qt 6.11.3, 28 December 2026. Run in a separate PowerShell session without concurrent Windows UI Automation.

```powershell
.venv/Scripts/python -m pytest -q tests/test_tiff_choice.py tests/test_create_choice.py --tb=short -W error
$env:QT_SCALE_FACTOR = '1.5'
.venv/Scripts/python -m pytest -q tests/test_tiff_choice.py tests/test_create_choice.py --tb=short -W error
```

Both runs passed 13 tests, in 3.64 s and 4.03 s respectively. Test files were generated in pytest temporary directories. The file pickers used deterministic filenames.

- Synthetic JPEG, two-frame TIFF and PNG inputs were reordered by keyboard. PDFium reopened `mixed.pdf` with four pages in the expected order, dimensions and colours. All input bytes matched.
- The real Qt export and range dialogs selected pages 2–3 of `panels.pdf` while page 1 was current. Pillow reopened `range.tiff` with the expected green and blue RGB frames at 144 dpi. The unsaved rotation on page 2 produced an 80 × 160 pixel frame, followed by a 240 × 120 pixel frame. The PDF bytes and unsaved state were preserved.
- Light and dark dialog captures were checked in memory. Native TIFF file picking, screen readers and packaged builds remain unverified by this suite.
