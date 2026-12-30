"""Compare conversion of a four-colour raster against its EXIF orientation and DPI."""

from io import BytesIO

import pymupdf as pdf
import pypdfium2 as pdfium
from PIL import Image, ImageOps


def sample(kind, orientation):
    im = Image.new("RGB", (320, 180), "white")
    for x, y, col in ((0, 0, "red"), (160, 0, "blue"), (0, 90, "green"), (160, 90, "yellow")):
        im.paste(col, (x, y, x + 160, y + 90))
    src = BytesIO()
    exif = Image.Exif()
    exif[274] = orientation
    if kind == "alpha":
        im = im.convert("RGBA")
        im.putalpha(140)
    if kind == "cmyk":
        im = im.convert("CMYK")
    fmt = "JPEG" if kind in ("cmyk", "jpeg") else "PNG"
    im.save(src, format=fmt, dpi=(300, 300), exif=exif, quality=95)
    raw = src.getvalue()
    with Image.open(BytesIO(raw)) as decoded:
        upright = ImageOps.exif_transpose(decoded).convert("RGBA")
    white = Image.new("RGBA", upright.size, "white")
    white.alpha_composite(upright)
    return raw, white.convert("RGB")


def native(raw):
    with pdf.open(stream=raw) as document:
        return document.convert_to_pdf()


def verdict(output, raw, original):
    with pdf.open(stream=output, filetype="pdf") as document:
        ref = document[0].get_images()[0][0]
        direct = document.xref_stream_raw(ref) == raw
    with pdfium.PdfDocument(output) as doc:
        page = doc[0]
        rendered = page.render(scale=300 / 72).to_pil().convert("RGB")
        size_ok = all(
            abs(a - b * 72 / 300) < 0.05
            for a, b in zip(page.get_size(), original.size, strict=True)
        )

    def colors(im):
        return [
            im.getpixel((int(im.width * x), int(im.height * y)))
            for x in (0.25, 0.75)
            for y in (0.25, 0.75)
        ]

    error = max(
        abs(i - j)
        for a, b in zip(colors(rendered), colors(original), strict=True)
        for i, j in zip(a, b, strict=True)
    )
    return size_ok, error, direct


def normalized(raw):
    # Preserve JPEG compressed bytes. Normalise PNG orientation with Pillow.
    with Image.open(BytesIO(raw), formats=["JPEG", "PNG"]) as decoded:
        if decoded.mode == "CMYK":
            raise ValueError("CMYK import requires a separate colour workflow.")
        if decoded.format == "PNG" and decoded.getexif().get(274, 1) != 1:
            target = BytesIO()
            upright = ImageOps.exif_transpose(decoded)
            upright.save(target, format="PNG", dpi=decoded.info.get("dpi", (96, 96)))
            raw = target.getvalue()
    return native(raw)


def compare(research=False):
    import json
    from collections import Counter

    engines = [("MuPDF", native), ("Pillow+MuPDF", normalized)]
    if research:
        import img2pdf

        engines.append(("img2pdf", img2pdf.convert))
    counts = {engine: Counter() for engine, _ in engines}
    for kind in ("jpeg", "png", "alpha", "cmyk"):
        for orientation in range(1, 9) if kind != "cmyk" else (1, 6):
            raw, im = sample(kind, orientation)
            for label, fn in engines:
                try:
                    size, delta, direct = verdict(fn(raw), raw, im)
                    if not size or delta > 1 or (kind == "jpeg" and not direct):
                        result = "mismatch"
                    else:
                        result = "match"
                except Exception as exc:
                    result = type(exc).__name__
                counts[label][f"{kind} {result}"] += 1
    print(json.dumps(counts, indent=2))
    return counts


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--img2pdf",
        action="store_true",
        help="Also run the optional comparison from the isolated research environment.",
    )
    args = parser.parse_args()
    compare(args.img2pdf)
