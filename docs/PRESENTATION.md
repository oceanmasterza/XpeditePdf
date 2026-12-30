# Present a PDF

In Reader or Editor, open a disposable PDF and click **Present** in the footer. F5 or Ctrl+L also enters presentation mode. It starts on the page you are reading, including unsaved edits and visible annotations. Check the PDF before showing it to anyone. Page content, including the appearance of comments or form entries, may be visible.

| Action | Controls |
|---|---|
| Move forward or back | Click or right-click the slide. Use the arrow keys, Page Down, Page Up, or wheel. |
| Show a specific slide | Press F6 or Ctrl+G, type its number and press Enter. Home and End go to the first and last slides. |
| Hide the picture | Press B or period for black, W for white. Repeat that key, click the page or press Space to reveal it. While covered, the arrows can change the page privately. |
| Reveal controls | Move to the top edge or press Tab or F6. Move away and leave the keyboard focus outside the controls for four seconds to hide them. |
| Choose a display | On a multi-display desktop, open the monitor menu on the toolbar. Check the selected display and size. |
| Return | Press Esc, F5 or Ctrl+L, or click End. Check that the original page, selection, zoom, scroll position, tab and unsaved work are intact. |

There is one page at a time. Select a display before showing private material. Switching displays moves the presentation window away from the original document. Windows can reveal the underlying desktop or mirror it. Covering a slide is a temporary visual aid. It provides no access control. The toolbar can briefly cover the top of a page.

## Implementation and limits

The modal view uses the tab's existing serial worker. It keeps its own target page and one current RGB image. It requests the physical viewport size on entry, resize or scale change. The worker uniformly fits the visible CropBox with screen-intent annotations, up to 8,192 pixels per edge and 12 million pixels, using the existing bounded strip transport. A smaller raster can be enlarged to fit the display. Extremely thin, invalid or unsafe pages may be declined. A detected nonprinting ink blocks that slide. A failed frame leaves a message and a way to skip or exit. No text extraction or editing permission is required. No slide notes, filenames or raw engine errors are added to the frame.

The tab suspends speculative rendering. Only the latest queued slide survives. Replies check the target, epoch and revision. Leaving presentation mode dismisses the dialog immediately, drops queued presentation work and ignores late replies. A native page draw in progress must return before the worker can do other work. Fatal read errors end the session through the normal document error path. There is no automatic advancement, embedded script execution, link interaction or presenter console. End-to-end screen-reader, physical projector and hot-unplug checks remain open.

## Open-source references

Reviewed on 29 December 2026. [Okular presentation mode](https://docs.kde.org/stable_kf6/en/okular/okular/presentationMode.html) informed whole-page sizing, pointer navigation, monitor selection and the toolbar at the top edge. [SumatraPDF shortcuts](https://www.sumatrapdfreader.org/docs/Keyboard-shortcuts) informed presentation entry and temporary screen colours. [PDF.js presentation mode](https://github.com/mozilla/pdf.js/blob/master/web/pdf_presentation_mode.js) demonstrates accumulating small wheel movements and limiting repeated turns. Here one 120-unit wheel increment turns one page with a 180 ms cooldown. [Qt screen placement](https://doc.qt.io/qt-6/qwidget.html#setScreen) requires choosing the screen and moving the top-level window on a shared virtual desktop. These are interaction references. The implementation reuses Qt, MuPDF, the existing worker and [Lucide icons](LICENSING.md).

## Verification

Run `.venv/Scripts/python -B -W error -m pytest -q tests/test_presentation.py tests/test_slides.py tests/test_page_source.py`. Repeat the GUI suite with QT_SCALE_FACTOR=1.5. For the simulated mixed-density menu check, follow the separate process command in tests/test_slide_displays.py. To test the packaged Reader on the development desktop run `.venv/Scripts/python -B -m tests.frozen_slides --bundle <path-to-PDFSuite>`. This last test starts its own Reader on a synthetic three-page deck, inspects the dialog geometry and accessible ready labels, then checks source bytes and lock release. It does not measure the pixels on a physical monitor.
On Windows 11 Pro x64, 29 December 2026, 27 source renderer checks exercised four crop rotations against PDFium, hidden and print-only marks, an unopened sticky note, unsaved highlighting, rotation, cancellation, restrictions and the borrowed source. An independent keyboard review caught a double turn after Enter in the slide field, and Enter on a focused button could advance instead of activating the button. The corrected offscreen GUI tests passed 13 at 100% and 13 at 150% (build/sl9.log, build/sl7.log). Early runs exposed a one-level colour rounding difference from PDFium and required reactivating the offscreen test window before a second shortcut. The final centre samples allow an absolute error of one on each RGB channel. Images in build/slides-test2 show a highlighted portrait page, portrait and landscape title pages and the toolbar. The additional two-display check passed in build/sl8.log. The virtual 1280 × 768 landscape panel and 900 × 1440 portrait projector ran at 100% and 150% respectively. Frames on the portrait screen measured 900 × 1200 and 900 × 675. The Reader stayed on its first display and retained its geometry, worker, document, zoom and prior focus widget.
