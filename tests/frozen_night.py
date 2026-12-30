"""Opt-in Reader night-colour check. --fixtures-only never launches the desktop."""

import argparse
import ctypes as c
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import closing
from ctypes import wintypes as w
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageChops
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from core.storage import identity, lock_source
from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tools.verify_bundle import check_folder

BASE = ROOT / "build/night-ui"
SOURCE = "Harbour colours.pdf"
MARKERS = (((214, 31, 138), (75, 47, 200)), ((9, 175, 115), (220, 81, 33)))
PAPER, INK = (22, 28, 34), (233, 227, 221)


def fixture():
    """Two different RGB plates. The black H is PDF text outside the protected picture."""
    output = BytesIO()
    page = Canvas(output, pagesize=(336, 198), invariant=True)
    for i, (left, right) in enumerate(MARKERS):
        plate = Image.new("RGB", (288, 72), "white")
        plate.paste(left, (0, 0, 42, 72))
        plate.paste("black", (42, 0, 84, 72))
        plate.paste(right, (246, 0, 288, 72))
        for x in range(120):
            t = 119 - x if i else x
            plate.paste((34 + t, 92 + t, 225 - t), (84 + x, 0, 85 + x, 72))
        page.drawImage(ImageReader(plate), 24, 24, width=288, height=72)
        page.setFont("Helvetica-Bold", 84)
        page.drawString(24, 116, "H")
        page.setFont("Helvetica-Bold", 26)
        page.drawString(106, 145, ("Beacon", "Breakwater")[i])
        page.setFont("Helvetica", 12)
        page.drawString(107, 121, f"Harbour studies     /     0{i + 1}")
        page.showPage()
    page.save()
    return output.getvalue()


def mask(image, colour):
    lut = [255 if abs(x - v) <= 3 else 0 for v in colour for x in range(256)]
    r, g, b = image.point(lut).split()
    return ImageChops.multiply(ImageChops.multiply(r, g), b)


def fraction(image, colour):
    return mask(image, colour).histogram()[255] / (image.width * image.height)


def measure(image, index, night):
    """Use both full-size markers to locate the generated page inside the Reader client."""
    left, right = (mask(image, colour).getbbox() for colour in MARKERS[index])
    require(left and right, "Page markers missing")
    x, y = left[:2]
    scale = (right[2] - x) / 288
    require(
        0.9 <= scale <= 8
        and abs(right[1] - y) <= 2
        and all(
            abs(r - x0 - 42 * scale) <= 4 and abs(b - y0 - 72 * scale) <= 4
            for x0, y0, r, b in (left, right)
        ),
        "Unexpected colour plate geometry",
    )

    def region(a, b, r, d):
        box = round(x + scale * a), round(y + scale * b), round(x + scale * r), round(y + scale * d)
        require(
            0 <= box[0] < box[2] <= image.width and 0 <= box[1] < box[3] <= image.height,
            "Generated page is not fully visible",
        )
        return image.crop(box)

    # White and black inside the picture must stay original in both modes.
    require(fraction(region(50, 8, 76, 64), (0, 0, 0)) > 0.99, "Black photo patch changed")
    require(fraction(region(212, 8, 238, 64), (255, 255, 255)) > 0.99, "White photo patch changed")
    gradient = region(92, 8, 196, 64)
    require(gradient.getcolors(48) is None, "Missing colour gradient")
    paper = fraction(region(245, -75, 280, -16), PAPER if night else (255, 255, 255))
    ink = fraction(region(0, -86, 67, -7), INK if night else (0, 0, 0))
    require(paper > 0.98 and ink > 0.17, "Expected page and text colours missing")
    return dict(
        scale=round(scale, 4),
        ink=round(ink, 4),
        paper=round(paper, 4),
        picture=hashlib.sha256(region(4, 4, 284, 68).tobytes()).hexdigest(),
        page=hashlib.sha256(region(-10, -92, 298, 82).tobytes()).hexdigest(),
    )


def check_phases(before, night, restored):
    require(before["picture"] == night["picture"], "Night mode changed the picture")
    require(before["page"] != night["page"], "Night mode did not change the page")
    require(before == restored, "Original page pixels were not restored")


def check_fixture(raw):
    """Check a PDFium raster and synthetic colour oracle independently of Qt and Reader."""
    evidence = []
    with closing(pdfium.PdfDocument(raw)) as doc:
        require(len(doc) == 2, "Expected two pages")
        for i in range(2):
            with closing(doc[i]) as page, closing(page.render(scale=2)) as raster:
                with closing(page.get_textpage()) as text:
                    require(text.get_text_range().count("Beacon") == 1 - i, "Bad search fixture")
                day = raster.to_pil().convert("RGB")
                require(day.size == (672, 396), "Wrong fixture page dimensions")
                lut = [round(k + v - 2 * k * v / 255) for k in INK for v in range(256)]
                night = day.point(lut)
                plate = (48, 204, 624, 348)
                night.paste(day.crop(plate), plate)
                before = measure(day, i, False)
                after = measure(night, i, True)
                check_phases(before, after, measure(day.copy(), i, False))
                evidence.append(dict(pdfium=before, simulated=after))
    return evidence


def automate(app, gui, profile, phase):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    log = profile.parent / f"{phase}.log"
    require(gui.is_running(), "Reader stopped before inspection")
    with log.open("xb") as stream:
        subprocess.run(
            [
                shell,
                "-NoProfile",
                "-NonInteractive",
                "-File",
                Path(__file__).with_suffix(".ps1"),
                "-TestProcessId",
                str(gui.pid),
                "-StartMillis",
                str(round(gui.create_time() * 1000)),
                "-Executable",
                app,
                "-Phase",
                phase,
            ],
            cwd=profile,
            env=isolated_environment(profile),
            stdout=stream,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=50,
        )
    matched = re.search(rb"Confirmed " + phase.encode() + rb" handle=(\d+)", log.read_bytes())
    require(matched, "Incomplete UI Automation phase")
    return int(matched[1])


def inspect(app, gui, source, hwnd, index, night):
    # Import Win32 bindings only for an explicit packaged run. PrintWindow asks
    # the verified Reader to draw its own client. Never sample a desktop DC.
    from tests.frozen_smoke import USER, capture, owns, responsive

    def bounds():
        require(
            gui.is_running()
            and os.path.samefile(gui.exe(), app)
            and gui.cmdline()[1:] == [str(source)]
            and hwnd > 0
            and owns(hwnd, gui.pid),
            "Reader identity changed",
        )
        rect, title = w.RECT(), c.create_unicode_buffer(256)
        handle = w.HWND(hwnd)
        require(
            USER.IsWindowVisible(handle)
            and not USER.IsIconic(handle)
            and USER.GetWindowTextW(handle, title, len(title))
            and title.value == f"{SOURCE} — XpeditePdf Reader"
            and USER.GetClientRect(handle, c.byref(rect))
            and rect.left == rect.top == 0
            and 700 <= rect.right <= 8192
            and 400 <= rect.bottom <= 8192
            and rect.right * rect.bottom <= 16_000_000,
            "Unexpected Reader window or client bounds",
        )
        return rect.right, rect.bottom

    deadline = time.monotonic() + 6
    while True:
        size = bounds()
        require(responsive(hwnd, gui.pid), "Reader did not respond")
        with capture(hwnd, gui.pid) as frame:
            require(frame.size == bounds() == size, "Reader changed during inspection")
            # Ignore the thumbnail rail. Keep hashes of the generated sheet only.
            with frame.crop((frame.width // 4, 0, *size)) as page:
                try:
                    return measure(page, index, night)
                except RuntimeError:
                    if time.monotonic() >= deadline:
                        raise
        time.sleep(0.12)


def run(bundle, folder, report):
    profile = folder / "profile"
    profile.mkdir()
    source = profile / SOURCE
    original = fixture()
    with source.open("xb") as stream:
        stream.write(original)
    report.update(source_sha256=digest(source), oracle=check_fixture(original))
    if bundle is None:
        return
    from tests.frozen_smoke import USER

    files = check_folder(bundle)
    app = bundle / "Reader.exe"
    report.update(reader_sha256=files[app.name], files_verified=len(files), phases={})
    # Request physical pixels in this standalone harness process only.
    USER.SetProcessDpiAwarenessContext(c.c_void_p(-4))
    with lock_source(source):
        stamp = identity(source)
        with editor(app, source, report, "reader") as (process, gui, _):
            handle = None
            for i in range(2):
                results = []
                for mode in ("day", "night", "restore"):
                    phase = report["phase"] = f"{mode}{i + 1}"
                    window = automate(app, gui, profile, phase)
                    require(handle is None or window == handle, "Reader window replaced")
                    handle = window
                    require(
                        identity(source) == stamp and source.read_bytes() == original,
                        "Source changed",
                    )
                    result = inspect(app, gui, source, handle, i, mode == "night")
                    report["phases"][phase] = result
                    results.append(result)
                check_phases(*results)
            require(automate(app, gui, profile, "close") == handle, "Wrong Reader closed")
            require(process.wait(timeout=10) == 0, "Unexpected Reader exit")
        require(identity(source) == stamp and source.read_bytes() == original, "Original changed")
    with source.open("r+b") as unlocked:
        require(
            identity(source) == stamp and unlocked.read() == original, "Source changed on close"
        )
    require(
        {p for p in profile.iterdir() if p.is_file()} == {source}
        and set(profile.rglob("*.pdf")) == {source}
        and not any(profile.rglob("*.dpapi"))
        and not any(profile.rglob(".pdf-work-*"))
        and not any((profile / "PDFToRuleThemAll/Recovery").glob("*")),
        "Unexpected output, recovery or staging data",
    )
    report.update(phase="verified", original_after=digest(source))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", type=Path, default=ROOT / "dist/XpeditePdf")
    cli.add_argument("--fixtures-only", action="store_true")
    args = cli.parse_args()
    BASE.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=BASE, prefix="run-"))
    print(folder, flush=True)
    report = {"fixtures_only": args.fixtures_only}
    try:
        run(None if args.fixtures_only else args.bundle.resolve(strict=True), folder, report)
    except BaseException as error:
        report.update(error=type(error).__name__, detail=str(error))
        (folder / "failed.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        raise
    name = "fixtures.json" if args.fixtures_only else "verified.json"
    (folder / name).write_text(json.dumps(report, indent=2), encoding="utf8")
    print(
        "Verified PDFium fixture and colour oracle."
        if args.fixtures_only
        else "Verified Reader night colours and restoration."
    )


if __name__ == "__main__":
    main()
