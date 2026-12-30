# WebP images

Available in source after efe8fcc. Requires the corresponding Reader and Editor build.

## Import and replacement

Use **Create PDF → From images** in either application. Combine static WebP, PNG, JPEG and supported TIFF files in page order. WebP may be lossy or lossless. Each file contributes one upright sheet. For a replacement use **Edit image** in Editor. Check the placement and scope carefully. Restrictions on replacing existing images with masks, labels, overlapping text or complex placement still apply.

The importer uses the bundled Pillow 13.0.0 and libwebp 1.6.0. It checks the RIFF container and frame dimensions before decoding, then writes a fresh PNG snapshot with the image upright. The worker separates colour and opacity and supplies both to MuPDF. The resulting PDF uses DeviceRGB and an optional DeviceGray soft mask. It preserves decoded samples, including colours under completely transparent pixels. This is not a way to remove hidden information. For lossy input the source encoder has already discarded detail.

A complete EXIF resolution pair in inches or centimetres controls page dimensions. Quarter turns swap those axes. The intermediate PNG stores integer pixels per metre. Without a physical resolution the importer uses 96 dpi. Replacements keep the existing PDF placement. It discards WebP metadata, so do not expect EXIF, tags or comments to travel with the picture.

Use files up to 64 MiB and 50 megapixels each. The upright PNG must also fit 64 MiB. The normal creation limits still apply. Unsupported inputs include animated containers, even those with one frame, embedded ICC profiles, XMP, extra chunks, ambiguous orientation or density and oversized EXIF. The decoder may ignore unused bytes inside a declared compressed payload. Conversion preserves the decoded samples, with no promise to validate every byte inside the codec.

## Export

Choose **Export → WebP** or search for WebP with Ctrl+K. This writes the current edited sheet as one opaque lossless RGB image, including visible annotations, against white. It uses the same rendering as PNG, up to 144 dpi with size and pixel limits. WebP output has no physical resolution tag. Reimporting the image can change its physical page size. Use PDF for searchable text, scalable graphics or editable content. Use TIFF for a range of page images.

Before publication the worker checks for one lossless frame, dimensions, padding and absence of extra metadata. It compares every RGB sample to the original render, in bands. The encoder and decoder still require a full page in memory. A native codec call must finish before cancellation can be acknowledged. Some readers including Qt 6.11.3 reject very short WebP encodings of tiny uniform images. Pillow can reopen these files.

## Checks

Run from the prepared Windows checkout.

```powershell
.venv/Scripts/python -B -X faulthandler -W error -m pytest -q tests/test_webp_import.py tests/test_webp_export.py tests/test_webp_workflow.py tests/test_image_choice.py tests/test_export_crash.py
```

The synthetic WebP suite uses Qt as an independent reader interface, pypdf to inspect the image objects and PDFium for visual comparisons. Qt may also use libwebp. This does not demonstrate interoperability with a separate WebP decoder implementation. The independent PDF tests cover all eight EXIF orientations with lossy and lossless inputs, repeated and unequal DPI, transparency, single and shared placements, undo, redo, recovery without the replacement file and rendered output after a page rotation.
29 December 2026. The first integration run (build/webpTry1.log) found a two-level error in a translucent lossy input. Separating colour and opacity fixed the sample differences but the native writer attached a synthetic ICC profile to the mask (build/webpTry2.log, 403 passed and two failed). Explicit DeviceGray and DeviceRGB in the generated resource fixed both. Seven checks passed in build/webpTry4.log. Then 439 passed in 34.76 s in build/webpFull1.log, with earlier image editing, placement, import, export, cancellation, interruption, Word and command-palette coverage. Creation tests verified existing files were intact. Four recovery tests removed the replacement file during the session, then compared all the stored RGB and opacity bytes after replay, with both one placement and all uses. The 22-example kit with an additional transparent postcard was generated and validated in build/samples-webp.zip. Packaged tests pending.
