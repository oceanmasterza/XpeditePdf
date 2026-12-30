"""Local E04 layout and print probe. Run as python -B -m tests.translation.illustrated_probe.

Uses only generated pages, the local en-es pack and an isolated headless browser.
The print check writes directly to a PDF without using a Windows printer.
"""

import html
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from threading import Event

import pypdfium2 as pdfium
from PIL import ImageChops
from reportlab.pdfgen.canvas import Canvas

from core.engine import Session
from core.export import execute

# Normal portrait, width-constrained landscape, area-constrained square.
SHEETS = [(612, 792, (225, 25, 25)), (1600, 450, (25, 160, 25)), (1000, 1000, (25, 25, 225))]
WIDTHS = (320, 720, 1366)
LINE = "The library is open today."
TOKEN = "0184927356" * 7


def generate(folder):
    original = folder / "Cases.pdf"
    pdf = Canvas(str(original), invariant=True)
    for width, height, color in SHEETS:
        pdf.setPageSize((width, height))
        pdf.setFillColorRGB(*(c / 255 for c in color))
        for x in (0.02, 0.91):
            for y in (0.02, 0.91):
                pdf.rect(x * width, y * height, 0.07 * width, 0.07 * height, fill=1, stroke=0)
        pdf.setFillColorRGB(0, 0, 0)
        pdf.setFont("Helvetica", 14)
        pdf.drawString(65, height * 0.7, LINE)
        pdf.setFont("Helvetica", 9)
        pdf.drawString(65, height * 0.5, TOKEN)
        pdf.showPage()
    pdf.save()
    before = original.read_bytes()
    report = folder / "Review.html"
    with closing(Session(original)) as session:
        result = execute(
            "bilingual",
            session,
            Event(),
            lambda *_: None,
            path=str(report),
            first=0,
            last=len(SHEETS),
            pair="en-es",
            illustrated=True,
        )
    assert result["pages"] == len(SHEETS) and original.read_bytes() == before
    return report


def browser(folder, target, *args):
    locations = [
        ("ProgramFiles", "Google/Chrome/Application/chrome.exe"),
        ("ProgramFiles(x86)", "Microsoft/Edge/Application/msedge.exe"),
    ]
    candidates = [Path(os.environ[root]) / name for root, name in locations if root in os.environ]
    executable = next((p for p in candidates if p.is_absolute() and p.is_file()), None)
    if executable is None:
        raise RuntimeError("This local probe requires installed Chrome or Edge.")
    with tempfile.TemporaryDirectory(dir=folder, prefix="profile-") as profile:
        result = subprocess.run(
            [
                str(executable),
                "--headless",
                "--disable-gpu",
                "--disable-background-networking",
                "--disable-component-update",
                "--disable-sync",
                "--no-first-run",
                "--no-default-browser-check",
                "--no-proxy-server",
                "--host-resolver-rules=MAP * ~NOTFOUND",
                f"--user-data-dir={profile}",
                *args,
                target.as_uri(),
            ],
            capture_output=True,
            check=True,
            timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    return result.stdout


# The report has no scripts. Read DOM geometry only in the outer synthetic harness.
# Force lazy offscreen images to decode before measuring. Record that intervention.
SCRIPT = """
<pre id="observations"></pre><script>
function inspect(frame) {
 const doc=frame.contentDocument, root=doc.documentElement, width=root.clientWidth;
 const issues=[], pages=[], get=e=>e.getBoundingClientRect();
 const overlap=(a,b)=>Math.min(a.right,b.right)>Math.max(a.left,b.left)+1 &&
                      Math.min(a.bottom,b.bottom)>Math.max(a.top,b.top)+1;
 if (root.scrollWidth>width+1) issues.push("document width");
 let bottom=0;
 for (const section of doc.querySelectorAll("section")) {
   const fig=section.querySelector("figure"), image=fig.querySelector("img");
   const reading=section.querySelector(".reading"), area=get(section);
   if (area.top<bottom-1) issues.push("sections overlap");
   bottom=area.bottom;
   if (overlap(get(fig),get(reading))) issues.push("image overlaps reading");
   const wide=frame.contentWindow.matchMedia("(min-width:68rem)").matches;
   if (wide ? get(fig).right>get(reading).left+1 : get(fig).bottom>get(reading).top+1)
     issues.push("unexpected figure position");
   for (const element of section.querySelectorAll("h2,figure,img,figcaption,.reading,.pair,p,b")) {
     const r=get(element);
     if (r.left<area.left-1 || r.right>area.right+1 || r.top<area.top-1 ||
         r.bottom>area.bottom+1 || element.scrollWidth>element.clientWidth+1 ||
         element.scrollHeight>element.clientHeight+1) issues.push("overflow "+element.tagName);
   }
   const size=get(image), style=frame.contentWindow.getComputedStyle(image);
   if (!image.complete || size.width<100 || size.height<40 ||
       style.visibility!=="visible" || style.objectFit!=="contain")
     issues.push("invisible or distorted figure");
   let rowEnd=0;
   const cells=[];
   for (const row of reading.querySelectorAll(".pair")) {
     const pair=[...row.children], box=get(row);
     if (box.top<rowEnd-1) issues.push("rows overlap");
     rowEnd=box.bottom;
     if (pair.length!==2 || overlap(get(pair[0]),get(pair[1]))) issues.push("pair overlap");
     if (pair[0].tagName==="P") {
       if (pair[0].lang!=="en" || pair[1].lang!=="es") issues.push("column languages");
       if (width<600 ? get(pair[0]).bottom>get(pair[1]).top+1 :
                       get(pair[0]).right>get(pair[1]).left+1) issues.push("column order");
       cells.push(pair.map(p=>p.textContent));
     }
   }
   pages.push({heading:section.querySelector("h2").textContent,alt:image.alt,
     natural:[image.naturalWidth,image.naturalHeight],box:[size.width,size.height],cells});
 }
 return {requested:Number(frame.width),width,pages,issues};
}
window.onload=async()=>{
 const out=document.querySelector("#observations");
 try {
   const frames=[...document.querySelectorAll("iframe")];
   const images=frames.flatMap(f=>[...f.contentDocument.images]);
   const pending=images.filter(i=>!i.complete);
   // Offscreen decode() may still be pending when headless virtual time
   // advances to the dump. Await actual load events and check intrinsic sizes.
   await Promise.all(pending.map(i=>new Promise((resolve,reject)=>{
     i.onload=resolve;
     i.onerror=()=>reject(new Error("Image failed to load"));
     i.loading="eager";
   })));
   if (images.some(i=>!i.complete || !i.naturalWidth)) throw new Error("No loaded image");
   out.textContent=JSON.stringify({forced:pending.length,frames:frames.map(inspect)});
 } catch(e) { out.textContent=JSON.stringify({error:String(e)}); }
};
</script>"""


def screen_check(folder, report):
    data = html.escape(report.read_text(encoding="utf8"), quote=True)
    wrapper = folder / "Layout.html"
    frames = "".join(
        f'<iframe sandbox="allow-same-origin" width="{w}" height="720" srcdoc="{data}"></iframe>'
        for w in WIDTHS
    )
    wrapper.write_text("<!doctype html><meta charset=utf-8>" + frames + SCRIPT, encoding="utf8")
    dump = browser(folder, wrapper, "--virtual-time-budget=5000", "--dump-dom").decode("utf8")
    match = re.search(r'<pre id="observations">(.+?)</pre>', dump, re.S)
    assert match, "No DOM result. Check frame loading and decode."
    observations = json.loads(html.unescape(match[1]))
    (folder / "screen.json").write_text(json.dumps(observations, indent=2), encoding="utf8")
    assert "error" not in observations, observations
    frames = observations["frames"]
    assert [f["requested"] for f in frames] == list(WIDTHS)
    for frame in frames:
        assert not frame["issues"], frame
        for index, (page, sheet) in enumerate(zip(frame["pages"], SHEETS, strict=True), 1):
            assert page["heading"] == f"Page {index}" and f"Page {index}" in page["alt"]
            width, height, _ = sheet
            scale = min(2, 2400 / max(width, height), math.sqrt(3_000_000 / (width * height)))
            for px, points in zip(page["natural"], (width, height), strict=True):
                assert 0 < px <= 2400 and abs(px - points * scale) <= 1
            original = " ".join(a for a, _ in page["cells"])
            translated = " ".join(b for _, b in page["cells"])
            assert LINE in original and TOKEN in original and "biblioteca" in translated.casefold()
            assert page["cells"] == frames[0]["pages"][index - 1]["cells"]
    print("Widths", WIDTHS, "lazy images forced for measurement", observations["forced"])


def markers(image, color):
    # Full-colour corner markers are distinct from text, rules and the figure border.
    bands = [
        band.point(lambda x: 255 if abs(x - target) < 18 else 0)
        for band, target in zip(image.split(), color, strict=True)
    ]
    mask = ImageChops.darker(ImageChops.darker(bands[0], bands[1]), bands[2])
    bounds = mask.getbbox()
    if bounds:
        left, top, right, bottom = bounds
        x, y = (left + right) // 2, (top + bottom) // 2
        for a, b in [(left, x), (x, right)]:
            for c, d in [(top, y), (y, bottom)]:
                assert mask.crop((a, c, b, d)).getbbox(), "Missing printed corner"
    return bounds


def print_check(folder, report):
    # Print the original, unmodified report. No iframe, script or eager-loading override.
    target = folder / "Printed.pdf"
    browser(folder, report, "--no-pdf-header-footer", f"--print-to-pdf={target}")
    printed, source, target_text = [], [], []
    with closing(pdfium.PdfDocument(target)) as doc:
        for number in range(len(doc)):
            with closing(doc[number]) as page, closing(page.get_textpage()) as text:
                # Read columns separately to avoid interleaving wrapped numeric lines.
                middle = page.get_width() / 2
                source.append(text.get_text_bounded(right=middle))
                target_text.append(text.get_text_bounded(left=middle))
                with closing(page.render(scale=1)) as bitmap:
                    image = bitmap.to_pil().convert("RGB")
                for i, (width, height, color) in enumerate(SHEETS, 1):
                    bounds = markers(image, color)
                    if bounds:
                        left, top, right, bottom = bounds
                        assert 0 < left < right < image.width and 0 < top < bottom < image.height
                        ratio = (right - left) / (bottom - top)
                        assert math.isclose(ratio, width / height, rel_tol=0.05)
                        printed.append(dict(source=i, printed=number + 1, bounds=bounds))
    english = " ".join(" ".join(source).split())
    spanish = " ".join(" ".join(target_text).split())
    result = dict(sheets=len(source), corners=printed, english=english, spanish=spanish)
    (folder / "print.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    assert [x["source"] for x in printed] == list(range(1, len(SHEETS) + 1)), result
    assert english.count(LINE) == spanish.casefold().count("biblioteca") == len(SHEETS), result
    assert english.replace(" ", "").count(TOKEN) == len(SHEETS), result
    print("Printed pages", len(source), "complete figures", len(printed))


def main():
    if sys.platform != "win32" or not __debug__:
        raise SystemExit("Run on Windows with assertions enabled.")
    root = Path(__file__).resolve().parents[2] / "build/review-e04"
    root.mkdir(exist_ok=True, parents=True)
    folder = Path(tempfile.mkdtemp(dir=root, prefix="illustrated-"))
    print(folder, flush=True)
    os.environ.update(LOCALAPPDATA=str(folder), TEMP=str(folder), TMP=str(folder))
    report = generate(folder)
    screen_check(folder, report)
    print_check(folder, report)


if __name__ == "__main__":
    main()
