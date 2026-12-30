"""Generate scanner-sized tiled pages with an independent, test-only TIFF writer.

Use tifffile 2025.6.11 and numpy 2.3.2 on PYTHONPATH. Neither ships with the apps.
"""

import json
import tempfile
from hashlib import sha256
from pathlib import Path
from statistics import median
from threading import Event
from time import perf_counter

import numpy as np
import psutil
import pypdfium2 as pdfium
import tifffile
from pypdf import PdfReader

from core.creation import create


def generate(path):
    hashes = []
    rng = np.random.default_rng(814)
    with tifffile.TiffWriter(path, byteorder=">") as writer:
        for rgb, codec in ((False, "deflate"), (True, None)):
            # Synthetic form lines and low-level background variation across tile edges.
            pixels = rng.integers(242, 256, (3508, 2480), dtype=np.uint8)
            pixels[130:-80:47, 83:-91] = 17
            pixels[122:-60, 83:-91:320] = 39
            if rgb:
                pixels = np.repeat(pixels[:, :, None], 3, axis=2)
                pixels[73:350, 180:673] = [22, 64, 128]
                pixels[-9:, -9:] = [81, 0, 4]
            writer.write(
                pixels,
                tile=(256, 256),
                compression=codec,
                resolution=(300, 300),
                photometric="rgb" if rgb else "minisblack",
                metadata=None,
            )
            hashes.append(sha256(pixels).hexdigest())
    return hashes


def run(folder):
    path = folder / "Forms.tif"
    expected = generate(path)
    digest = sha256(path.read_bytes()).hexdigest()
    timing = []
    for i in range(4):
        output = folder / f"Scan-{i}.pdf"
        start = perf_counter()
        result = create(str(output), Event(), lambda *_: None, images=[str(path)])
        timing.append(round((perf_counter() - start) * 1000, 2))
        assert result["count"] == 2
        with output.open("rb") as stream, pdfium.PdfDocument(output) as doc:
            parsed = PdfReader(stream, strict=True)
            assert len(parsed.pages) == len(doc) == 2
            for index, page in enumerate(parsed.pages):
                assert len(page.images) == 1
                image = page.images[0].image
                assert image.size == (2480, 3508)
                assert sha256(image.tobytes()).hexdigest() == expected[index]
                assert np.allclose(doc[index].get_size(), (595.2, 841.92), atol=0.001, rtol=0)
        assert sha256(path.read_bytes()).hexdigest() == digest
    return dict(
        bytes=path.stat().st_size,
        source=digest,
        samples=expected,
        warmup_ms=timing[0],
        times_ms=timing[1:],
        median_ms=median(timing[1:]),
        peak_working_set_mib=psutil.Process().memory_info().peak_wset / 2**20,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions.")
    Path("build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir="build") as directory:
        print(json.dumps(run(Path(directory).resolve()), indent=2))
