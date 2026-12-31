"""Exercise measurement on known drawing geometry in both Windows launchers."""

import os
import re
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from math import dist
from pathlib import Path

from PIL import Image, ImageChops
from reportlab.pdfgen.canvas import Canvas

from tests.frozen_recovery import ROOT, digest, editor, isolated_environment, require
from tests.frozen_smoke import USER, capture, responsive, w, windows
from tests.private_desktop import confirm_window, current
from tools.verify_bundle import check_folder


def drawing(path, rotated):
    pdf = Canvas(str(path), pagesize=(400, 400), invariant=True)
    pdf.setPageRotation(90 if rotated else 0)
    pdf.drawString(100, 370, "Survey reference   /   10 m")
    pdf.line(100, 350, 300, 350)
    pdf.rect(100, 70, 200, 200)
    for x, y in [(100, 350), (300, 350), (100, 270), (300, 270), (100, 70), (300, 70)]:
        pdf.setFillColorRGB(1, 0, 1)
        pdf.rect(x - 6, y - 6, 12, 12, stroke=0, fill=1)
    pdf.showPage()
    pdf.save()


def targets(image, *, below=0):
    red, green, blue = image.split()
    mask = ImageChops.subtract(ImageChops.darker(red, blue), green).point(
        lambda v: 255 if v > 170 else 0
    )

    def centres(values):
        runs = list(re.finditer("1+", "".join(str(int(v)) for v in values)))
        return [(r.start() + r.end() - 1) // 2 for r in runs if r.end() - r.start() >= 5]

    if below:
        mask.paste(0, (0, 0, image.width, below))
    xs, ys = map(centres, mask.getprojection())
    require(
        len(xs) == 2 and len(ys) == (2 if below else 3), f"Unexpected survey targets {xs}, {ys}"
    )
    require(all(mask.getpixel((x, y)) for x in xs for y in ys), "Missing target")
    return [(x, y) for y in ys for x in xs]


def verify_dimension(source, copy, rotated):
    import pypdfium2 as pdfium
    from pypdf import PdfReader

    require(copy.is_file() and not copy.is_symlink() and copy.stat().st_nlink == 1, "Missing copy")
    with closing(PdfReader(copy, strict=True)) as reader:
        (page,) = reader.pages
        require(page.rotation == (90 if rotated else 0), "Page rotation changed")
        (ref,) = page["/Annots"]
        ink = ref.get_object()
        require(ink["/Subtype"] == "/Ink" and ink["/F"] == 4, "Missing printable Ink")
        strokes = ink["/InkList"]
        require(len(strokes) >= 7, "Missing ticks or label")
        x, y, a, b = map(float, strokes[0])
        require(max(abs(x - 100), abs(a - 300), abs(y - 270), abs(b - 270)) < 3, "Wrong endpoints")
        length = dist((x, y), (a, b)) * 0.0254 * 50 / 72
        comment = ink["/Contents"]
        match = re.fullmatch(
            r"Distance ([0-9.]+) m\nDrawing scale 1:50 at the original page size\. Static estimate\.",
            comment,
        )
        require(match and abs(float(match[1]) - length) < 0.0001, "Wrong physical length or scale")

    def pixels(path, annotations):
        with closing(pdfium.PdfDocument(path)) as doc, closing(doc[0]) as page:
            with closing(
                page.render(scale=3, draw_annots=annotations, optimize_mode="print")
            ) as bitmap:
                return bitmap.to_pil().convert("RGB")

    original = pixels(source, False)
    require(original.tobytes() == pixels(copy, False).tobytes(), "Page content changed")
    marked = pixels(copy, True)
    diff = ImageChops.difference(marked, original)
    if rotated:
        diff = diff.transpose(Image.Transpose.ROTATE_90)
    bounds = diff.getbbox()
    require(
        bounds and bounds[0] >= 280 and bounds[2] <= 920 and bounds[1] >= 320 and bounds[3] <= 420,
        "Unexpected ink bounds",
    )
    require(diff.crop((350, 325, 850, 375)).getbbox(), "No printed label")
    marked.save(copy.with_suffix(".png"))
    print("Verified PDFium print rendering and", comment.splitlines()[0], flush=True)


def run(app, folder, desktop, rotated, dimensions):
    profile = folder / app.stem
    profile.mkdir()
    source = profile / "Survey.pdf"
    drawing(source, rotated)
    before = digest(source)
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    with editor(app, source, {}, app.stem) as (proc, gui, worker):
        deadline = time.monotonic() + 15
        while not windows(gui.pid) and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.08)
        confirm_window(desktop, gui)

        def automate(phase):
            require(current() == desktop and proc.poll() is None, "Lost desktop or process")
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
                check=True,
                timeout=60,
            )

        automate("open")

        def owned(title):
            matches = [h for h, t in windows(gui.pid).items() if t == title]
            require(len(matches) == 1 and responsive(matches[0], gui.pid), f"Missing {title}")
            return matches[0]

        title = "Measure drawing · Page 1"
        hwnd = owned(title)

        def post(handle, msg, flag=0, pos=0):
            require(
                current() == desktop and proc.poll() is None and responsive(handle, gui.pid),
                "Lost owner",
            )
            require(USER.PostMessageW(w.HWND(handle), msg, flag, w.LPARAM(pos)), "Message failed")

        def click(point):
            x, y = point
            if rotated:
                x, y = image.width - 1 - y, x
            require(owned(title) == hwnd, "Changed dialog")
            post(hwnd, 0x201, 1, x | y << 16)
            post(hwnd, 0x202, 0, x | y << 16)
            time.sleep(0.1)

        time.sleep(0.25)
        image = capture(hwnd, gui.pid)
        image.save(profile / "drawing.png")

        def locate(frame, below=0):
            if rotated:
                frame = frame.transpose(Image.Transpose.ROTATE_90)
            return targets(frame, below=below)

        points = locate(image)
        for point in points[:2]:
            click(point)
        automate("scale")
        time.sleep(0.2)
        # The orange reference handles now cover the first two targets.
        boundary = (points[0][1] + points[2][1]) // 2
        require(
            locate(capture(hwnd, gui.pid), below=boundary) == points[2:],
            "Drawing moved during calibration",
        )
        for index in (2, 3, 5, 4):
            click(points[index])
            if index == 3:
                automate("distance")
        capture(hwnd, gui.pid).save(profile / "measure.png")
        automate("area")
        if dimensions:
            automate("ratio")
            time.sleep(0.25)
            corners = locate(capture(hwnd, gui.pid))
            click(corners[2])
            click(corners[3])
            automate("preview")
            capture(hwnd, gui.pid).save(profile / "preview.png")
            automate("save")
        else:
            post(hwnd, 0x10)
        deadline = time.monotonic() + 5
        while title in windows(gui.pid).values() and time.monotonic() < deadline:
            time.sleep(0.05)
        require(title not in windows(gui.pid).values(), "Dialog did not close")
        post(owned(f"Survey.pdf — XpeditePdf {app.stem}"), 0x10)
        require(proc.wait(timeout=10) == 0, "Unexpected exit")
    require(digest(source) == before, "Source changed")
    if dimensions:
        verify_dimension(source, profile / "Dimension.pdf", rotated)
    print(
        f"Verified {app.stem} calibration, distance, perimeter, area and unchanged input",
        flush=True,
    )


if __name__ == "__main__":
    desktop = os.getenv("ASTRA_CHECK_DESKTOP", "")
    require(desktop.startswith("AstraCheck") and current() == desktop, "Private desktop required")
    require(
        len(sys.argv) >= 2
        and sys.argv[2:] in ([], ["--dimensions"])
        and re.fullmatch("[0-9a-f]{7,40}", sys.argv[1]),
        "Expected revision",
    )
    reference = ROOT / "dist" / sys.argv[1] / "XpeditePdf"
    if installed := os.environ.get("ASTRA_MEASURE_INSTALL"):
        from tests.frozen_bridge import installed_files

        bundle = Path(installed).resolve(strict=True)
        require(bundle.is_relative_to((ROOT / ".deps/installer").resolve()), "Unexpected location")
        files = installed_files(bundle, reference)
    else:
        bundle = reference
        files = check_folder(bundle)
    dimensions = sys.argv[2:] == ["--dimensions"]
    if dimensions:
        require(
            b"Preview dimension" in (bundle / "HELP.html").read_bytes(),
            "Missing dimension guidance",
        )
    folder = Path(tempfile.mkdtemp(prefix="measure-ui-", dir=ROOT / "build"))
    print(folder, flush=True)
    for rotated in (True, False):
        case = folder / ("rotated" if rotated else "upright")
        case.mkdir()
        print(case.name, flush=True)
        for name in ("Reader.exe", "Editor.exe"):
            require(name in files, "Missing executable")
            run(bundle / name, case, desktop, rotated, dimensions)
