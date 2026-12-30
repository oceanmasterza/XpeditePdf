"""Compare multi-frame scan import through native conversion and Pillow."""

import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

import pymupdf as pdf
import pypdfium2 as pdfium
from PIL import Image, TiffImagePlugin

from core.creation import create


def patterns(mode):
    pages = []
    for i, size in enumerate(((320, 200), (192, 288), (384, 160))):
        width, height = size
        im = Image.new(mode, size, "white")
        for j in range(i + 1):
            im.paste(
                "black" if mode == "1" else ("red", "green", "blue")[j],
                (
                    j % 2 * width // 2,
                    j // 2 * height // 2,
                    (j % 2 + 1) * width // 2,
                    (j // 2 + 1) * height // 2,
                ),
            )
        pages.append(im)
    return pages


def tiff(pages, codec, orientation):
    data = BytesIO()
    tags = TiffImagePlugin.ImageFileDirectory_v2()
    tags[274] = orientation
    pages[0].save(
        data,
        format="TIFF",
        dpi=(144, 144),
        compression=codec,
        tiffinfo=tags,
        save_all=True,
        append_images=pages[1:],
    )
    return data.getvalue()


def marks(im):
    rgb = im.convert("RGB")
    return [
        rgb.getpixel((int(rgb.width * x), int(rgb.height * y)))
        for x in (0.25, 0.75)
        for y in (0.25, 0.75)
    ]


def inspect_pdf(data):
    with pdfium.PdfDocument(data) as doc:
        result = []
        for page in doc:
            try:
                pix = page.render(scale=2)
                rendered = pix.to_pil()
                result.append((rendered.size, marks(rendered)))
                pix.close()
            finally:
                page.close()
        return result


def measure(source, target, pages, codec, orientation):
    raw = tiff(pages, codec, orientation)
    source.write_bytes(raw)
    # For this generated corpus the desired rotation and resolution are
    # known independently of the TIFF decoder and both PDF engines.
    reference = (
        pages if orientation == 1 else [p.transpose(Image.Transpose.ROTATE_270) for p in pages]
    )
    expected = [(p.size, marks(p)) for p in reference]
    with Image.open(source) as decoded, pdf.open() as scratch:
        decode_results = []
        for i in range(decoded.n_frames):
            decoded.seek(i)
            decoded.load()
            decode_results.append((decoded.size, marks(decoded)))
            packet = BytesIO()
            frame = decoded.copy()
            frame.info.clear()
            frame.save(packet, format="PNG", dpi=(144, 144))
            with pdf.open(stream=packet.getvalue(), filetype="png") as single:
                with pdf.open(stream=single.convert_to_pdf(), filetype="pdf") as page:
                    scratch.insert_pdf(page)
        prototype = inspect_pdf(scratch.tobytes())
    assert decode_results == expected
    assert len(expected) == len(pages) and len(set(m[0] for m in expected)) == len(pages)
    with pdf.open(stream=raw, filetype="tiff") as scan:
        converted = scan.convert_to_pdf()
    native = inspect_pdf(converted)
    try:
        create(target, Event(), lambda *_: None, images=[source])
    except ValueError as error:
        assert not target.exists()
        public = str(error)
    else:
        public = "match" if inspect_pdf(target) == expected else "mismatch"
    assert source.read_bytes() == raw
    return dict(
        codec=codec,
        orientation=orientation,
        bytes=len(raw),
        frames=len(expected),
        native_matches=sum(a == b for a, b in zip(native, expected, strict=True)),
        prototype_matches=sum(a == b for a, b in zip(prototype, expected, strict=True)),
        application=public,
    )


def main():
    result = []
    base = Path("build")
    base.mkdir(exist_ok=True)
    for mode, codec in [("1", "group4"), ("RGB", "tiff_deflate"), ("RGB", "raw")]:
        for orientation in (1, 6):
            with TemporaryDirectory(dir=base) as td:
                folder = Path(td)
                result.append(
                    measure(
                        folder / "scans.tif",
                        folder / "result.pdf",
                        patterns(mode),
                        codec,
                        orientation,
                    )
                )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
