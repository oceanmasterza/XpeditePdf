"""Synthetic E05 probe. Run as python -B -m tests.translation.layout_probe on Windows."""

import html
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[2] / "build/review-e05"
if __name__ != "__main__" or not __debug__ or sys.platform != "win32":
    raise SystemExit("Invoke as a separate Windows process with assertions enabled.")
HERE.mkdir(parents=True, exist_ok=True)
os.environ.update(
    QT_QPA_PLATFORM="offscreen", LOCALAPPDATA=str(HERE), TEMP=str(HERE), TMP=str(HERE)
)
from PIL import Image  # noqa: E402
from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase, QImage, QPainter  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from apps.review_translation import Paragraph, TranslationReview  # noqa: E402
from apps.theme import style  # noqa: E402
from core.translation.client import TranslationSession  # noqa: E402
from core.translation.report import TranslatedPage, alignment_warning, export_html  # noqa: E402

SAMPLES = {
    "en-es": [
        "Arabic\u2028Wait here.\u2029The boxes are wet.",
        "The key is \u2067RTL\u2069.",
        "Count one, two, and three! 🧪",
        "Help 👩🏽‍🔧 now.",
        "Use 12 N·m and 10 mg/L at 23.5 °C.",
        "Use 2 × 50 mg each day.",
        "A price of €1,235.99 USD was quoted.",
        "Ask the 東京 office to review 15 mL.",
        "הזמנה TX-401: 12.75 kg — Invoice.\nطلب ٢١: 12.75 kg (ID-12).\n東京駅、厦门、臺灣。 24 mL",
        "\t".join(f"Box {i:03d} is wet." for i in range(1, 62)) + "\nDone.",
    ],
    "es-en": [
        "La caja está mojada.\u2028Esta es la segunda línea.\u2029La puerta está abierta.",
        "La clave es \u2067RTL\u2069.",
        "La clave es 🧪.",
        "Tome 12 mg por día.",
        "El precio es 5 € y el impuesto es $1.",
        "Envíe la factura a 北京 y luego a مدريد.",
        "\t".join(f"Conserve el recibo {i:03d}." for i in range(1, 62)) + "\nFin.",
    ],
}


def generate(pair):
    with TranslationSession(pair) as worker:
        for n, text in enumerate(SAMPLES[pair], 1):
            out = worker.translate(text)
            yield TranslatedPage(n, text, out.text, out.warnings)
    if pair == "en-es":
        # Isolate renderer behavior from MT. Spoil a grapheme at the 1024 boundary.
        text = "a" * 1023 + "e\u0301nd."
        yield TranslatedPage(80, text, text, ())
        text = "بداية " + "ملاحظة 123 (kg) " * 100 + " النهاية"
        yield TranslatedPage(81, text, text, ())
        text = "東京駅、厦门、臺灣、한국어、𠀀。\n👩🏽‍🔧\nاللغة العربية 12.95 kg (W)\nשלום"
        yield TranslatedPage(82, text, text, ())
        yield TranslatedPage(83, "start\n\nCost < €40\nend", "inicio\nCoste < 40 €\nfin", ())
        text = "A123" * 610 + "Z999"
        yield TranslatedPage(84, text, text, ())


def metrics(text, font, width, height):
    # The app clips the delegate at the cell edge. Record the actual ink on
    # a larger transparent image without clipping to detect lost pixels.
    layout, required = Paragraph.layout(text, font, width)
    canvas = QImage(width + 128, height + 128, QImage.Format.Format_ARGB32)
    canvas.fill(Qt.GlobalColor.transparent)
    with QPainter(canvas) as painter:
        painter.setPen(Qt.GlobalColor.black)
        layout.draw(painter, QPointF(64 + 11, 64 + 8))
    bounds = Image.fromqimage(canvas).getchannel("A").getbbox()
    clipped = bool(
        bounds
        and (bounds[0] < 64 or bounds[1] < 64 or bounds[2] > 64 + width or bounds[3] > 64 + height)
    )
    length = sum(layout.lineAt(i).textLength() for i in range(layout.lineCount()))
    runs = layout.glyphRuns()
    return dict(
        clipped=clipped,
        incomplete=length * 2 != len(text.encode("utf-16-le")),
        measured_height=required,
        glyph0=sum(list(run.glyphIndexes()).count(0) for run in runs),
        rtl_runs=sum(run.isRightToLeft() for run in runs),
    )


def qt_check(owner, page, pair, out):
    dialog = TranslationReview(
        owner,
        dict(source=page.source, translation=page.text, warnings=page.warnings),
        pair,
        page.number - 1,
        False,
    )
    dialog.resize(620, 475)
    dialog.show()
    QTest.qWait(70)
    model = dialog.model
    info = dict(
        number=page.number,
        alignment=dialog.alignment,
        source=page.source,
        translation=page.text,
        warnings=page.warnings,
        actual_width=dialog.width(),
    )
    if dialog.table is None:
        info["column_chars"] = [len(field.toPlainText()) for field in dialog.fields]
    else:
        rows = []
        table = dialog.table
        for i, row in enumerate(model.rows):
            cells = []
            for j, text in enumerate(row):
                cell = model.index(i, j)
                assert text == cell.data(Qt.ItemDataRole.AccessibleTextRole)
                rect = table.visualRect(cell)
                m = metrics(text, table.font(), rect.width(), rect.height())
                cells.append(
                    dict(
                        chars=len(text),
                        start=text[:16],
                        end=text[-16:],
                        ids=re.findall(r"\d{3}", text),
                        width=rect.width(),
                        height=rect.height(),
                        **m,
                    )
                )
            rows.append(cells)
        info.update(rows=rows, continued=model.continued)
        if page.number in (9, 82):
            dialog.grab().save(str(out / f"review-{pair}-{page.number}.png"))
    dialog.reject()
    return info


def html_check(out, destination, pages):
    # Place the actual HTML verbatim into local srcdoc frames. The original
    # report CSP and scripts policy are unchanged. Only the wrapper has JS.
    browser = Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"
    if not browser.exists():
        browser = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft/Edge/Application/msedge.exe"
    data = html.escape(destination.read_text(encoding="utf-8"), quote=True)
    wrapper = out / "frames.html"
    frames = "".join(
        f'<iframe width="{w}" height="700" srcdoc="{data}"></iframe>' for w in (320, 720, 1280)
    )
    wrapper.write_text(
        "<!doctype html><meta charset=utf-8>"
        + frames
        + """
<pre id="probe"></pre><script>
window.onload=()=>{
 const checks=[...document.querySelectorAll('iframe')].map(f=>{
   const doc=f.contentDocument, html=doc.documentElement, width=html.clientWidth;
   const cells=[], issues=[];
   let bottom=-1;
   for(const row of doc.querySelectorAll('.pair')){
     const {top,bottom:end}=row.getBoundingClientRect();
     if (top+0.5<bottom) issues.push('rows overlap');
     bottom=end;
     const ps=[...row.querySelectorAll('p')];
     if (ps.length===2) {
       const [a,b]=ps.map(p=>p.getBoundingClientRect());
       if (Math.min(a.right,b.right)>Math.max(a.left,b.left)+1 &&
           Math.min(a.bottom,b.bottom)>Math.max(a.top,b.top)+1) issues.push('cells overlap');
       for (const p of ps) {
         const rect=p.getBoundingClientRect();
         if(p.scrollWidth>p.clientWidth+1 || p.scrollHeight>p.clientHeight+1 ||
            rect.left<0 || rect.right>width+1) issues.push('overflow '+p.textContent.slice(0,30));
         cells.push([p.textContent,p.lang,f.contentWindow.getComputedStyle(p).direction]);
       }
     }
   }
   return {width,scrollWidth:html.scrollWidth,cells,issues};
 });
 document.getElementById("probe").textContent=JSON.stringify(checks);
};
</script>""",
        encoding="utf-8",
    )
    with tempfile.TemporaryDirectory(dir=out) as user:
        result = subprocess.run(
            [
                str(browser),
                "--headless",
                "--disable-gpu",
                "--disable-background-networking",
                "--disable-component-update",
                "--disable-sync",
                "--no-first-run",
                "--no-default-browser-check",
                "--no-proxy-server",
                "--host-resolver-rules=MAP * ~NOTFOUND",
                f"--user-data-dir={user}",
                "--dump-dom",
                wrapper.as_uri(),
            ],
            capture_output=True,
            timeout=45,
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    match = re.search(r'<pre id="probe">(.*?)</pre>', result.stdout.decode("utf-8"), re.S)
    observations = json.loads(html.unescape(match[1]))
    expected = []
    for page in pages:
        if alignment_warning(page.source, page.text):
            expected.extend((page.source, page.text))
        else:
            expected.extend(
                x
                for pair in zip(page.source.splitlines(), page.text.splitlines(), strict=True)
                for x in pair
            )
    for check in observations:
        chars = check.pop("cells")
        check.update(
            matches=[c[0] for c in chars] == expected,
            cells=len(chars),
            rtl_cells=sum(c[2] == "rtl" for c in chars),
        )
    return observations


def main():
    out = Path(tempfile.mkdtemp(dir=HERE, prefix="stress-"))
    print(out, flush=True)
    app = QApplication([])
    # Windows offscreen Qt has no fonts by default. Add application-local
    # handles only, never install/copy fonts.
    fonts = Path(os.environ["WINDIR"]) / "Fonts"
    for name in (
        "segoeui.ttf",
        "segoeuib.ttf",
        "seguiemj.ttf",
        "seguisym.ttf",
        "arial.ttf",
        "msyh.ttc",
        "msjh.ttc",
        "msgothic.ttc",
        "malgun.ttf",
        "simsunb.ttf",
    ):
        if (fonts / name).exists():
            assert QFontDatabase.addApplicationFont(str(fonts / name)) >= 0
    assert "Segoe UI" in QFontDatabase.families()
    app.setFont(QFont("Segoe UI", 10))
    app.setStyle("Fusion")
    owner = QWidget()
    owner.path, owner.dark = Path("Generated E05.pdf"), False
    style(owner, False)
    for pair in SAMPLES:
        pages = list(generate(pair))
        data = [qt_check(owner, p, pair, out) for p in pages]
        report = out / f"{pair}.html"
        export_html(report, pages, pair)
        html_metrics = html_check(out, report, pages)
        values = dict(pair=pair, qt=data, html=html_metrics)
        (out / f"{pair}.json").write_text(
            json.dumps(values, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        print(pair, html_metrics)
        assert len(html_metrics) == 3
        assert all(
            check["matches"] and not check["issues"] and check["cells"] > 0
            for check in html_metrics
        )
        for item in data:
            rows = item.get("rows", [])
            misses = [
                (r, c, x["glyph0"])
                for r, row in enumerate(rows)
                for c, x in enumerate(row)
                if x["glyph0"]
            ]
            cut = [
                (r, c)
                for r, row in enumerate(rows)
                for c, x in enumerate(row)
                if x["clipped"] or x["incomplete"]
            ]
            print(
                item["number"],
                item["alignment"],
                "glyph-miss",
                misses,
                "cut",
                cut,
                "rows",
                len(rows),
                "continues",
                item.get("continued"),
                item["warnings"],
            )
            assert not misses and not cut
            if item["number"] == len(SAMPLES[pair]):
                assert [left["ids"] for left, _ in rows if left["ids"]] == [
                    [f"{i:03d}"] for i in range(1, 62)
                ]
                assert all(left["ids"] == right["ids"] for left, right in rows)


if __name__ == "__main__":
    main()
