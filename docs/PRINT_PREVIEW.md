# Print preview and output checks

29 December 2026. Source and [print trial fb3a472](TEST_RESULTS.md#packaged-print-trial-fb3a472). The ec8dc63 binaries still use their earlier print dialog. Do not run the new preview test against older binaries.

## Try it without sending a job

1. Open a trusted multi-page PDF. Press Ctrl+P in Reader or Editor. The current page appears by itself. No printer is needed.
2. Set the first and last page or choose All pages. Use the arrows under the paper or type the original document number. The main view stays on its original page.
3. Choose A4, Letter, Legal or A3. Change orientation. Fit enlarges small pages and reduces large ones. Shrink only reduces oversized pages. Check the scale under the preview and the margins on the paper. These margins are estimates until a device is chosen.
4. Press Escape or Close to leave the preview. No output should be created.

Printer settings opens Windows. Accepting Windows settings returns to a second review of the actual reported paper, printer, copies and range. **Send to printer** starts the job. Review the order, especially on a printer with reverse order enabled. Change settings reopens the preview controls. A single contiguous range is supported. Changing printer-specific settings can affect output beyond what the driver reports to the application.

## Two or four pages per side

Select a page range, then choose **2 pages per side** or **4 pages per side**. The counter below the preview now navigates printed sides. Check the listed source pages. Portrait two-up stacks pages vertically. Landscape two-up places them side by side. Four-up fills rows from left to right. A 9 point gap separates adjacent cells. Each page fits or shrinks independently. The last side leaves unused cells blank.

In the Windows driver keep its own layout at one page per side. Applying both layout settings can shrink the result twice. XpeditePdf groups pages in the order returned by the driver, including reverse order. Review the grouped preview again before sending. The driver controls duplex and copies. Physical output has not been checked.

## Left-bound booklet

Choose at least two pages in forward order and select **Booklet (left binding)**. The preview switches to landscape and shows the left and right page numbers for each printed side. Odd sides show fronts, even sides show backs. Blank halves fill the next multiple of four. For a five-page range the sides are blank/1, 2/blank, blank/3 and 4/5.

Use one copy, landscape paper, matching left and right margins, short-edge duplex and a single page per side in the Windows driver. Keep its own booklet mode off. Review the returned settings. Driver support, actual front/back alignment and physical folding still need validation. Keep the output sides in pairs and nest the first sheet around the later sheets.

## Poster panels

Select **Poster (2 by 2)** and choose a single page with the first-page control. Use the panel arrows to inspect top left, top right, bottom left and bottom right. XpeditePdf fits the page across four printable areas, repeating 18 points (6.35 mm) of the image at the horizontal and vertical seams. Match paper orientation to the artwork to avoid large empty areas. Check the final printer margins.

Choose one copy and single-sided output. Disable extra driver scaling or imposition. Trim the unprinted paper margins along the seams and align the overlapping artwork. One raster is shared across all four panels and limited to 12 million pixels for the whole poster. Very fine detail may soften. Registration, real print margins and paper feed have not been physically checked.

## Implementation and prior art

Reviewed on 29 December 2026. [SumatraPDF's shared print drawing code](https://github.com/sumatrapdfreader/sumatrapdf/blob/6e4aca72dabe09b192eef05bbc1e349200331e11/src/shared/PrintWin11.cpp#L694-L887) and its [scaling modes](https://github.com/sumatrapdfreader/sumatrapdf/blob/6e4aca72dabe09b192eef05bbc1e349200331e11/src/shared/Print.cpp#L741-L887) inform the original page numbers, shared layout and fit/shrink controls. [Okular's Poppler print path](https://github.com/KDE/okular/blob/804ac40e4d178b9f0ca656c5e1ca70ef9a1b8a6f/generators/poppler/generator_pdf.cpp#L1570-L1645) is a reference for explicit raster output. No application source, assets or new dependencies added from these projects.

* The preview holds one sheet, requests one render at a time and keeps the latest destination. The worker applies MuPDF Print intent on the rotated CropBox. Preview uses about 3 million pixels at most, 4,096 on the longest axis. Output requests up to 300 dpi, limited to about 12 million pixels and 8,192 per axis. The source PDF stays unchanged. This is raster output. Vector print, colour proofing and production-scale fidelity remain open.
* Both paths calculate placement in physical points with [QPageLayout](https://doc.qt.io/qt-6.11/qpagelayout.html#paintRect). The preview maps to the entire paper and the printer maps to the printable area. A driver may reject the initial margins. Request orientation and paper separately in that case. Recompute the sheet using the returned device settings. Reject a missing native queue, file redirection, unequal physical DPI or invalid range. The [Windows Qt backend](https://github.com/qt/qtbase/blob/v6.11.3/src/printsupport/platform/windows/qprintengine_win.cpp#L933-L965) can use the vertical resolution for both axes. Real devices with asymmetric resolution need independent verification.
* Preview checks the tab, session, path, revision, permission and page count before accepting new work. A worker failure while the driver handles events defers cleanup until the painter returns. [Qt's Windows print engine](https://github.com/qt/qtbase/blob/v6.11.3/src/printsupport/platform/windows/qprintengine_win.cpp#L147-L246) can return failure for abort. Already submitted pages can still print. Check the Windows queue. Driver calls can block. The application cannot confirm physical delivery.
* [MuPDF's annotation filter](https://github.com/ArtifexSoftware/mupdf/blob/1.28.2/source/pdf/pdf-interpret.c#L1764-L1805) and [PDFium's filter](https://github.com/chromium/pdfium/blob/main/core/fpdfdoc/cpdf_annotlist.cpp#L234-L248) differ on recognised squares carrying Invisible. MuPDF suppresses them. [Layer visibility](https://github.com/ArtifexSoftware/mupdf/blob/1.28.2/source/pdf/pdf-layer.c#L704-L735) is incomplete. In a controlled PDF an initially hidden layer with an explicit PrintState ON stayed hidden in MuPDF. PDFium showed the page graphic. A narrow experimental fix depended on internal object ordering. The application warns on layered PDFs and leaves the layer state alone. **Check for missing or unexpected marks on every sheet.**

## Checks

Windows 11 build 22631, Qt 6.11.3, PyMuPDF 1.28.2. No physical job or real printer settings test. The device tests explicitly use the Qt PDF format and temporary synthetic inputs. Simulated dialog and driver tests cover the other paths.

~~~powershell
.venv/Scripts/python -m tests.frozen_ocr --source --preview
.venv/Scripts/python -W error -m pytest -q --tb=short -s tests/test_print_preview.py tests/test_print_driver_reentry.py tests/test_print_annotations.py tests/test_print_pixels.py tests/test_content_review.py tests/test_navigation_review.py::test_cancel_queued_print_then_search_and_print_again tests/test_desktop.py::test_print_range_through_qt_pdf_device
~~~

The first integrated run passed 48 checks in 13.32 s in build/print-source-final.log. The staged build passed 48 at 150% scaling in 11.94 s. The preview controls were inspected in both themes at 100% and 150%. The first style hid the page numbers by shrinking the edit area to one pixel. Corrected the style and added a minimum usable width assertion. See build/print-trial/visible-*.png and device-*.png. The returned printer was simulated.

| Independent visual comparison | Sheets | Largest edge error | Worst mean RGB difference per sheet, out of 255 |
|---|---:|---:|---:|
| Preview widget | 16 | 0 pixels | 1.921 |
| PDF printer output at 144 dpi | 18 | 1 pixel | 1.809 |

The fixture in tests/print_reference.py includes four rotations, asymmetric crop boxes, nonprinting and print-only marks. PDFium renders reference pages and independently reopens every device PDF. Checks cover landmarks, order, paper geometry, placement and the downsampled image within the printed area. White paper is excluded from the mean. The test cannot establish driver accuracy. Eight additional worker cases cover 16 annotation flag combinations and omitted flags, using pypdf to check metadata.

Independent review reproduced nested painter cleanup in five paths. All five now pass. Windows automation selected all four pages, moved to sheet two, closed the dialog, checked the original page, source bytes and journal, then closed the target Reader. The first two attempts could not close Reader. A third returned zero with a Python exception during dialog disposal. Switched to asynchronous dialog lifetime, required the closed status, addressed the Reader directly through UI Automation and rejected available Python traceback diagnostics. The next two runs passed. See build/print-native-preview{,2,3,4}.log and build/print-native-final.log. Offscreen Qt tests also logged a handled Windows 0x80040155 at QPrinter construction. The visible desktop run had no such report.
## Preventing nonprinting ink from becoming permanent

After 5690693 the viewer shows a page-specific alert on detected nonprinting ink. A PDF can declare a special None colourant that disappears in a printer or another application. [The Word tests](WORD.md#nonprinting-spot-colours) demonstrate the differing digits. An independent test of 42 MuPDF configurations, including an explicit separation disabled for None, still changed colour pixels on an otherwise identical background. See build/ink-pilot-mkt/README.md, matrix.json and resources.json.

The selected contiguous print range is checked in print order before returning the first frame to Qt. Each subsequent sheet is checked again. Affected pages also stop PNG, JPEG, TIFF and illustrated translation output. This does not establish that arbitrary pages print correctly. Inline colour declarations, malformed resources and resource trees beyond 4,096 links can escape detection. An unused declaration can raise the warning. Existing raster and physical device limitations apply.

29 December 2026. An invalid repeated-page test generator and a narrow six-digit field caused two failures in build/inkM1.log. Rebuilt the cancellation case with 35 distinct pages and sized print fields using the selected font. Offscreen Qt then passed 151 tests in 14.64 seconds (build/inkM2.log) and 47 checks at 150% in 10.86 seconds (build/inkM3.log). The former and the 9838c2a independent baseline (build/qtPrinterBaseline.log, nine passes) each logged 36 Windows exception diagnostics 0x80040155 from Qt printer initialisation. Both processes continued and exited successfully. Cause and physical printer behaviour remain unverified. These checks use a PDF-only Qt device.
