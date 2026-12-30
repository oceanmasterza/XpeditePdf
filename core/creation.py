"""Create a separate PDF without touching the window's current session."""

import os
import warnings
from contextlib import closing
from hashlib import sha256
from io import BytesIO
from math import isfinite
from pathlib import Path

import pymupdf as pdf
from PIL import Image, ImageOps

from .engine import guard
from .storage import identity, lock_source, publish

MAX_PAGES = 1000
MAX_BYTES = 64 * 1024**2
MAX_TOTAL = 512 * 1024**2
MAX_PIXELS = 50_000_000
MAX_POINTS = 14_400
PNG_END = b"\0\0\0\0IEND\xaeB\x60\x82"


def _dimensions(width, height, minimum):
    for value in (width, height):
        if type(value) not in (int, float) or not minimum <= value <= MAX_POINTS:
            raise ValueError(f"Page dimensions must be between {minimum} and {MAX_POINTS} pt.")
    return width, height


def _blank(spec):
    if not isinstance(spec, dict) or set(spec) != {"width", "height", "count"}:
        raise ValueError("Specify blank page width, height and count.")
    count = spec["count"]
    if type(count) is not int or not 1 <= count <= MAX_PAGES:
        raise ValueError("Choose between 1 and 1,000 pages.")
    return count, _dimensions(spec["width"], spec["height"], 10)


def _snapshot(images, cancel):
    if not isinstance(images, (list, tuple)) or not 1 <= len(images) <= MAX_PAGES:
        raise ValueError("Choose between 1 and 1,000 images.")
    total = 0
    sources = []
    for i, name in enumerate(tuple(images)):
        guard(cancel)
        if not isinstance(name, (str, Path)) or not name:
            raise ValueError(f"Invalid path for image {i + 1}.")
        path = Path(name).absolute()
        if not path.is_file():
            raise ValueError(f"Image {i + 1} is not a regular file.")
        stamp = identity(path)
        if not 0 < stamp[2] <= MAX_BYTES:
            raise ValueError(f"Image {i + 1} is empty or larger than 64 MiB.")
        total += stamp[2]
        if total > MAX_TOTAL:
            raise ValueError("Use at most 512 MiB of input images at a time.")
        sources.append((path, stamp))
    # Fingerprint each distinct path while it is read-locked. Size and mtime
    # alone cannot detect an in-place rewrite that restores the timestamps.
    digests = {}
    for path, stamp in sources:
        guard(cancel)
        if path not in digests:
            digests[path] = _digest(path, stamp, cancel)
    return [(path, stamp, digests[path]) for path, stamp in sources]


def _digest(path, stamp, cancel):
    fingerprint = sha256()
    with lock_source(path) as handle:
        _unchanged(path, stamp)
        while chunk := handle.read(1024 * 1024):
            guard(cancel)
            fingerprint.update(chunk)
        _unchanged(path, stamp)
    return fingerprint.digest()


def _unchanged(path, stamp):
    if identity(path) != stamp:
        raise ValueError("An input image changed. Check the files and try again.")


def _resolution(original):
    if original.format == "PNG":
        return original.info.get("dpi", (96, 96))
    # Pillow may report 72 dpi for an EXIF orientation tag alone, and
    # repeat XResolution for both axes. Only use an explicit physical unit.
    unit = original.info.get("jfif_unit")
    if unit in (1, 2):
        x, y = original.info["jfif_density"]
        factor = 2.54 if unit == 2 else 1
        return x * factor, y * factor
    exif = original.getexif()
    unit = exif.get(296, 2)
    if 282 in exif and 283 in exif and unit in (2, 3):
        factor = 2.54 if unit == 3 else 1
        return float(exif[282]) * factor, float(exif[283]) * factor
    return 96, 96


def _single_jpeg(data):
    # The full original JPEG is embedded. Skip length-prefixed metadata
    # (including nested EXIF thumbnails) and escaped entropy data so trailing
    # pictures cannot be silently attached after the outer end marker.
    if not data.startswith(b"\xff\xd8"):
        return False
    pos = 2
    scan = False
    while pos < len(data):
        if scan:
            pos = data.find(b"\xff", pos)
            if pos < 0:
                break
        elif data[pos] != 255:
            break
        while pos < len(data) and data[pos] == 255:
            pos += 1
        if pos == len(data):
            break
        marker = data[pos]
        pos += 1
        if scan and (marker == 0 or 0xD0 <= marker <= 0xD7):
            continue
        if marker == 0xD9:
            return not data[pos:].strip(b"\0\r\n\t ")
        if marker in (0, 0xD8) or pos + 2 > len(data):
            break
        length = int.from_bytes(data[pos : pos + 2], "big")
        if length < 2:
            break
        pos += length
        scan = marker == 0xDA
    return False


def _page_size(original, orientation):
    xdpi, ydpi = _resolution(original)
    if not all(isfinite(v) and v > 0 for v in (xdpi, ydpi)):
        raise ValueError("Invalid image resolution.")
    if original.format == "PNG":
        # PNG pHYs stores integer pixels per metre. Restore integer
        # DPI for values within the conversion's rounding interval.
        xdpi, ydpi = [round(v) if abs(v - round(v)) < 0.013 else v for v in (xdpi, ydpi)]
    width, height = original.width * 72 / xdpi, original.height * 72 / ydpi
    if orientation >= 5:
        width, height = height, width
    return _dimensions(width, height, 1)


def _decode(data, *, placement=False):
    """Image pages use DPI. An existing PDF placement supplies its own geometry."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        warnings.simplefilter("error", UserWarning)
        stream = BytesIO(data)
        with Image.open(stream, formats=["JPEG", "PNG"]) as probe:
            if (
                probe.format not in ("JPEG", "PNG")
                or getattr(probe, "n_frames", 1) != 1
                or getattr(probe, "is_animated", False)
            ):
                raise ValueError("Choose a single-frame PNG or JPEG image.")
            if probe.width * probe.height > MAX_PIXELS:
                raise ValueError("Use an image of at most 50 megapixels.")
            if probe.mode not in ("RGB", "RGBA", "L", "LA", "P", "1"):
                raise ValueError(
                    "Use RGB or greyscale input. CMYK and high bit depths are not supported."
                )
            if probe.format == "PNG":
                if not data.endswith(PNG_END) or data[24] > 8:
                    raise ValueError("Use a complete PNG with at most 8 bits per channel.")
            elif not _single_jpeg(data):
                raise ValueError("The JPEG is incomplete or contains trailing data.")
            # Image.verify consumes the PNG reader and checks chunk CRCs.
            probe.verify()
            if probe.format == "PNG" and stream.tell() != len(data) - 4:
                raise ValueError("Trailing content after the PNG end marker.")
        with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as original:
            original.load()
            orientation = original.getexif().get(274, 1)
            if type(orientation) is not int or not 1 <= orientation <= 8:
                raise ValueError("Invalid image orientation.")
            dimensions = None if placement else _page_size(original, orientation)
            plain_png = (
                original.format == "PNG"
                and original.mode in ("RGB", "L", "1", "P")
                and not {
                    "icc_profile",
                    "gamma",
                    "chromaticity",
                    "srgb",
                    "transparency",
                }.intersection(original.info)
            )
            plain_mode = original.mode if plain_png else None
            # The page importer honours JPEG orientation via the PDF matrix.
            # A replacement inherits an existing matrix, so turn its samples
            # upright instead and avoid another lossy JPEG encode.
            if (placement and orientation != 1) or (
                original.format == "PNG"
                and (
                    orientation != 1
                    or original.mode in ("P", "LA", "1")
                    or "transparency" in original.info
                )
            ):
                with ImageOps.exif_transpose(original) as upright:
                    normalized = BytesIO()
                    has_alpha = "A" in upright.getbands() or "transparency" in upright.info
                    mode = "RGBA" if has_alpha else "RGB"
                    if upright.mode in ("L", "1") and not has_alpha:
                        mode = "L"
                    if plain_png:
                        plain_mode = mode
                    with upright.convert(mode) as pixels:
                        profile = pixels.info.get("icc_profile")
                        if profile and upright.mode in ("L", "LA", "1") and mode != "L":
                            raise ValueError("Cannot preserve this greyscale image profile.")
                        pixels.info.clear()
                        pixels.save(normalized, format="PNG", icc_profile=profile)
                    data = normalized.getvalue()
    return dimensions, data, plain_mode


def _is_webp(data):
    return data.startswith(b"RIFF") and data[8:12] == b"WEBP"


def _validated_image(raw, *, placement=False):
    try:
        if _is_webp(raw):
            from .webp_import import normalize

            raw = normalize(raw, max_pixels=MAX_PIXELS, max_bytes=MAX_BYTES)
        return _decode(raw, placement=placement)
    except (
        OSError,
        SyntaxError,
        IndexError,
        OverflowError,
        TypeError,
        Warning,
        Image.DecompressionBombError,
    ) as exc:
        raise ValueError("Cannot read a complete single-frame PNG, JPEG or WebP.") from exc


def replacement_data(raw):
    """Store one fully decoded, orientation-corrected snapshot for reliable replay."""
    if not 0 < len(raw) <= MAX_BYTES:
        raise ValueError("Choose one nonempty PNG, JPEG or WebP of up to 64 MiB.")
    _, data, _ = _validated_image(raw, placement=True)
    if len(data) > MAX_BYTES:
        raise ValueError("The upright image exceeds 64 MiB. Choose a smaller image.")
    return data


def replacement(path, cancel):
    (source,) = _snapshot([path], cancel)
    data = _read_image(source)
    guard(cancel)
    return replacement_data(data), _is_webp(data)


def _read_image(source):
    path, stamp, fingerprint = source
    with lock_source(path) as handle:
        _unchanged(path, stamp)
        raw = handle.read(stamp[2] + 1)
        if len(raw) != stamp[2] or sha256(raw).digest() != fingerprint:
            raise ValueError("The input changed while being read.")
        _unchanged(path, stamp)
    return raw


def _plan(sources, cancel):
    """Check TIFF page counts and physical dimensions before decoding pixels."""
    from . import tiff_import

    plans = []
    known = {}
    count = pixels = 0
    for number, source in enumerate(sources, 1):
        guard(cancel)
        path, _, digest = source
        is_scan = path.suffix.lower() in (".tif", ".tiff")
        key = (digest, is_scan)
        if is_scan and key not in known:
            try:
                frames = tiff_import.inspect(
                    _read_image(source), cancel, max_pages=MAX_PAGES - count, max_pixels=MAX_PIXELS
                )
                for frame in frames:
                    _dimensions(*frame.points, 1)
                known[key] = frames
            except ValueError as exc:
                raise ValueError(f"Image {number}. {exc}") from exc
        frames = known.get(key, ())
        count += len(frames) or 1
        if count > MAX_PAGES:
            raise ValueError("Choose at most 1,000 pages, including TIFF frames.")
        pixels += sum(frame.storage_pixels for frame in frames)
        if pixels > tiff_import.MAX_TOTAL_PIXELS:
            raise ValueError(
                "Choose at most 600 megapixels of TIFF scans including tile padding per job."
            )
        plans.append((key, frames))
    return plans, count


def _pages(source, frames, cancel):
    raw = _read_image(source)
    guard(cancel)
    if frames:
        from .tiff_import import encode

        for frame, encoded in zip(frames, encode(raw, frames, cancel), strict=True):
            yield frame.points, encoded, None, frame.mode
        return
    dimensions, encoded, mode = _validated_image(raw)
    if _is_webp(raw):
        mode = "WebP"
    yield dimensions, encoded, source[2] if raw.startswith(b"\xff\xd8") else None, mode


def _append_sheet(document, dimensions, encoded, jpeg, cancel, scan_mode):
    guard(cancel)
    if scan_mode == "WebP":
        from .webp_sheet import insert

        with pdf.open() as sheet:
            insert(sheet, dimensions, encoded, cancel)
            proof = _signature(sheet[0])
            document.insert_pdf(sheet)
        return dimensions, proof, None
    with pdf.open(stream=encoded) as image:
        if image.is_pdf or len(image) != 1:
            raise ValueError("Unexpected image format.")
        converted = image.convert_to_pdf()
    guard(cancel)
    with pdf.open(stream=converted, filetype="pdf") as sheet:
        page = sheet[0]
        w, h = dimensions
        if scan_mode:
            # These are unprofiled scan samples. MuPDF's PNG converter
            # attaches a synthetic ICC profile which changes some colours
            # on display. Keep the input RGB or grey values in PDF space.
            [resource] = page.get_images()
            colorspace = "/DeviceRGB" if scan_mode == "RGB" else "/DeviceGray"
            sheet.xref_set_key(resource[0], "ColorSpace", colorspace)
        # MuPDF honours EXIF orientation in JPEG matrices, but uses a
        # single resolution for both axes of some PNGs. Scale the generated
        # page content in PDF space without resampling the image.
        # MuPDF substitutes a 1 x 1 display rectangle for a sub-point side.
        # Scale from the actual box written by the converter instead.
        native = page.this.pdf_page_from_fz_page().obj()
        box = pdf.Rect(pdf.mupdf.pdf_dict_get_rect(native, pdf.mupdf.pdf_new_name("MediaBox")))
        if box.is_empty or box.is_infinite or box.x0 or box.y0:
            raise ValueError("Cannot verify the converted image page size.")
        sx, sy = w / box.width, h / box.height
        if (
            abs(w - box.width) > 0.0001
            or abs(h - box.height) > 0.0001
            or min(box.width, box.height) < 1
        ):
            content = page.read_contents()
            header = f"q {sx:.10f} 0 0 {sy:.10f} 0 0 cm\n".encode("ascii")
            ref = sheet.get_new_xref()
            sheet.update_object(ref, "<<>>")
            sheet.update_stream(ref, header + content + b"\nQ")
            page.set_contents(ref)
            page.set_mediabox(pdf.Rect(0, 0, w, h))
        proof = _signature(sheet[0])
        document.insert_pdf(sheet)
    return dimensions, proof, jpeg


def _signature(page):
    # Detect order changes, missing image draws and transparency changes
    # after the generated page has been copied and serialised.
    scale = min(1, 128 / max(page.rect.width, page.rect.height))
    pixmap = page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=True)
    return sha256(pixmap.samples_mv).digest()


def _verify(staged, expected, images, cancel):
    with pdf.open(staged) as check:
        if not check.is_pdf or check.is_repaired or len(check) != len(expected):
            raise ValueError("The created PDF failed its page count check.")
        seen = set()
        verified = set()
        for page, ((w, h), proof, jpeg) in zip(check, expected, strict=True):
            if page.xref in seen:
                raise ValueError("The output contains a reused page dictionary.")
            seen.add(page.xref)
            guard(cancel)
            if max(abs(w - page.rect.width), abs(h - page.rect.height)) > 0.002:
                raise ValueError("The created PDF has an unexpected page size.")
            if check.xref_get_key(page.xref, "Annots")[0] != "null" or (
                not images and page.read_contents()
            ):
                raise ValueError("Unexpected content appeared in the created document.")
            refs = page.get_images()
            if len(refs) != int(images):
                raise ValueError("The created PDF failed its image count check.")
            if images and _signature(page) != proof:
                raise ValueError("An imported image changed during creation.")
            if jpeg and (refs[0][0], jpeg) not in verified:
                xref = refs[0][0]
                if sha256(check.xref_stream_raw(xref)).digest() != jpeg:
                    raise ValueError("The original JPEG stream could not be preserved.")
                verified.add((xref, jpeg))


def create(
    path,
    cancel,
    progress,
    *,
    images=None,
    blank=None,
    word_json=None,
    word_xml=None,
    plain_text=None,
    markdown=None,
    svg=None,
    pptx=None,
    odp=None,
    epub=None,
    html=None,
    odt=None,
    ods=None,
    table_csv=None,
    delimiter=None,
):
    """Write one new file. Count and dimensions are checked before publication."""
    guard(cancel)
    if (
        sum(
            x is not None
            for x in (
                images,
                blank,
                word_json,
                word_xml,
                odt,
                ods,
                table_csv,
                plain_text,
                markdown,
                svg,
                pptx,
                odp,
                epub,
                html,
            )
        )
        != 1
    ):
        raise ValueError("Choose one source for the new PDF.")
    if delimiter is not None and table_csv is None:
        raise ValueError("A delimiter requires a CSV file.")
    final = Path(path).absolute()
    if final.suffix.lower() != ".pdf" or (os.name == "nt" and os.path.isreserved(final.name)):
        raise ValueError("Choose a new PDF filename.")
    if html is not None:
        from .chapter_import import create_pdf
        from .static_html import parse

        return create_pdf(final, html, cancel, progress, parse, (".html", ".htm"), "HTML")
    if epub is not None:
        from .epub_import import create as from_epub

        return from_epub(final, epub, cancel, progress)
    if odt is not None:
        from .odt_import import create as from_writer

        return from_writer(final, odt, cancel, progress)
    if ods is not None:
        from .ods import create as from_ods

        return from_ods(final, ods, cancel, progress)
    if pptx is not None or odp is not None:
        from .slide_import import create as from_slides

        if odp is not None:
            return from_slides(final, odp, cancel, progress, odp=True)
        return from_slides(final, pptx, cancel, progress)
    if svg is not None:
        from .svg import create as from_svg

        return from_svg(final, svg, cancel, progress)
    if markdown is not None:
        from .markdown_import import create_markdown

        return create_markdown(final, markdown, cancel, progress)
    if plain_text is not None:
        from .plain_import import create_text

        return create_text(final, plain_text, cancel, progress)
    if table_csv is not None:
        from .csv_import import create_table

        return create_table(final, table_csv, delimiter, cancel, progress)
    if word_json is not None or word_xml is not None:
        from .word_import import create_transcript

        if word_xml is not None:
            return create_transcript(final, word_xml, cancel, progress, xml=True)
        return create_transcript(final, word_json, cancel, progress)
    if images is None:
        count, dimensions = _blank(blank)
        sources = []
    else:
        sources = _snapshot(images, cancel)
        plans, count = _plan(sources, cancel)
    with publish(final) as staged:
        progress(0, count)
        expected = []
        imported = {}
        with pdf.open() as document:
            if sources:
                for i, (source, (key, frames)) in enumerate(zip(sources, plans, strict=True), 1):
                    guard(cancel)
                    if key in imported:
                        # Copy page dictionaries, retaining order and sharing pixel data.
                        for index in imported[key]:
                            guard(cancel)
                            document.fullcopy_page(index)
                            expected.append(expected[index])
                            progress(len(expected), count)
                        continue
                    first = len(expected)
                    try:
                        with closing(_pages(source, frames, cancel)) as pages:
                            for dimensions, encoded, jpeg, mode in pages:
                                proof = _append_sheet(
                                    document, dimensions, encoded, jpeg, cancel, mode
                                )
                                expected.append(proof)
                                progress(len(expected), count)
                                guard(cancel)
                    except ValueError as exc:
                        raise ValueError(f"Image {i}. {exc}") from exc
                    imported[key] = range(first, len(expected))
            else:
                for i in range(count):
                    guard(cancel)
                    document.new_page(width=dimensions[0], height=dimensions[1])
                    expected.append((dimensions, None, None))
                    progress(i + 1, count)
            if len(expected) != count:
                raise ValueError("The image page count changed during conversion.")
            guard(cancel)
            document.save(staged, garbage=1, deflate=True)
        from .large_xref import finalize_path

        finalize_path(staged, cancel)
        _verify(staged, expected, bool(sources), cancel)
        for input_path, stamp, expected_hash in dict.fromkeys(sources):
            guard(cancel)
            if _digest(input_path, stamp, cancel) != expected_hash:
                raise ValueError("An input image changed before the output could be verified.")
        guard(cancel)
    return dict(path=str(final), count=count)
