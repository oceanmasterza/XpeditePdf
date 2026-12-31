# Layers and page backgrounds

In Editor, choose **Pages → Layer visibility**. Check the layers that should appear when the file opens. Preview the active page, then choose **Apply to document**. Inspect the other pages and save a copy. Changing the selection clears the preview. Undo and redo apply to the entire document.

**Hiding a layer does not redact it.** Content can still be extracted or printed. The tool changes the default ON and OFF lists. It preserves the existing print usage settings. Viewers and printers can interpret these settings differently.

## Initial A09 coverage

The editor accepts up to 256 independent View groups with unique printable names, direct optional content and default dictionaries, and simple reference arrays. It checks the native view against the PDF defaults and matches by name because native enumeration can differ from catalog order. Alternate configurations, automatic states, View usage overrides, locked groups, radio groups and contradictory lists are outside this implementation.

The source checks in tests/test_visibility.py cover offscreen Editor interaction, replay, recovery, two-page MuPDF and PDFium rendering and inspection of a retained PrintState flag with pypdf. Editor also supports [opacity and blend modes for existing vector paths](VECTORS.md#opacity-and-blending). The [image editor](IMAGE_CHOICE.md#opacity-and-blend-mode) supports the same modes for individual image placements. Physical printing and transparency on other object types remain open.

## Page background

In Editor, choose **Pages → Page background**. Type a six-digit RGB color such as `#FFF0C2`, choose 1–100% opacity and set a range that includes the current page. The range starts as the current page alone. Select **Preview** to see that page, then **Apply**. Check other pages before saving a copy. Opaque images and white rectangles can hide the color.

To change a background, apply another color. To remove one, select **Remove background** and preview again. Removal requires an intact XpeditePdf background at the start of every selected page. A failed range edit leaves the document unchanged. A different editor may merge or reorder streams, making removal unavailable.

The command places a separate rectangle behind the page content using the visible crop box and normal fill alpha. It copies resource dictionaries locally. Removal retains graphics state entries that other content might reference. In tests/test_background.py, MuPDF and PDFium check the color under translucent artwork, rotation, crop and the untouched page outside the range. Removal also restores the full original PDFium raster on the three-page fixture. These checks do not establish print fidelity.
