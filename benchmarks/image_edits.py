"""Exercise real replacement, storage, recovery, history navigation and PDFium."""

import os
from contextlib import closing
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter
from unittest.mock import patch

import psutil
import pymupdf as pdf
import pypdfium2 as pdfium
from PIL import Image

from core.engine import Session
from core.history_media import Image as StoredImage


def main():
    if not __debug__:
        raise SystemExit("Enable assertions.")
    count = 12
    with (
        TemporaryDirectory(prefix="astra-edit-trial-") as folder,
        patch.dict(os.environ, LOCALAPPDATA=folder),
    ):
        src = Path(folder) / "Sheets.pdf"
        photo = src.with_suffix(".png")
        target = src.with_name("Review.pdf")
        with pdf.open() as doc:
            refs = []
            for i in range(count):
                page = doc.new_page(width=256, height=256)
                pix = pdf.Pixmap(pdf.csRGB, 16, 16, bytes((70 + i, 70, 70)) * 256, False)
                refs.append(page.insert_image(page.rect, pixmap=pix))
            doc.save(src)
        original = src.read_bytes()
        colors = [(12 + i * 16, 40, 96) for i in range(count)]
        total = 0
        seconds = []
        stop = Event()
        with closing(Session(src)) as live:
            for i, ref in enumerate(refs):
                image = Image.frombytes("RGB", (512, 512), Random(i).randbytes(512 * 512 * 3))
                image.paste(colors[i], (0, 0, 96, 96))
                image.save(photo)
                total += photo.stat().st_size
                start = perf_counter()
                live.edit("image", i, stop, None, xref=ref, path=str(photo))
                seconds.append(perf_counter() - start)
                assert isinstance(live.past[-1]["image"], StoredImage)
            photo.unlink()
            (journal,) = Path(folder).rglob("*.dpapi")
            size = journal.stat().st_size
        assert not list(Path(folder).rglob(".history-*"))
        with closing(Session(src)) as restored:
            (entry,) = restored.journal.scan()
            start = perf_counter()
            restored.recover(entry["id"], stop)
            recovered = perf_counter()
            for step in (0, count):
                restored.edit("restore_step", 0, stop, None, revision=restored.revision, step=step)
            jumped = perf_counter()
            restored.save(target, stop)
        with pdfium.PdfDocument(target) as final:
            assert len(final) == count
            for i, color in enumerate(colors):
                with closing(final[i]) as page, closing(page.render(scale=1)) as bitmap:
                    assert bitmap.to_pil().convert("RGB").getpixel((20, 20)) == color
        assert src.read_bytes() == original and not list(Path(folder).rglob("*.dpapi"))
        assert not list(Path(folder).rglob(".history-*"))
        peak = psutil.Process().memory_info().peak_wset / 1024**2
        print(
            f"Verified {count} image replacements, {total} input bytes, {size} checkpoint bytes. Edits {sum(seconds):.3f} s, first {seconds[0]:.3f} s, last {seconds[-1]:.3f} s, recovery {recovered - start:.3f} s, two jumps {jumped - recovered:.3f} s, peak working set {peak:.2f} MiB."
        )


if __name__ == "__main__":
    main()
