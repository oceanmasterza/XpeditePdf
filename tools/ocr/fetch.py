"""Stage the pinned native Windows x64 OCR runtime. Run at build time only."""

import json
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1] / ".deps" / "ocr"
LOCK = HERE / "runtime.lock.json"
NATIVE = ("leptonica-1.87.0.dll", "tesseract55.dll", "tesseract.exe")
LICENSES = ("leptonica.txt", "tesseract.txt")


def fetch(entry):
    name, spec = entry
    cached = ROOT / "cache" / name
    if cached.is_file() and sha256(cached.read_bytes()).hexdigest() == spec["sha256"]:
        return name, cached
    with urlopen(spec["url"], timeout=90) as response:
        data = response.read(80 * 1024 * 1024)
    if sha256(data).hexdigest() != spec["sha256"]:
        raise ValueError(f"OCR dependency checksum mismatch for {name}")
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(data)
    return name, cached


def main():
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    with ThreadPoolExecutor(max_workers=5) as pool:
        sources = dict(pool.map(fetch, lock.items()))
    target = ROOT / "runtime"
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        stage = Path(tmp) / "runtime"
        with ZipFile(sources.pop("tesseractocr.5.5.11.nupkg")) as package:
            (stage / "licenses").mkdir(parents=True)
            for filename in NATIVE:
                data = package.read("runtimes/win-x64/native/" + filename)
                (stage / filename).write_bytes(data)
            for filename in LICENSES:
                data = package.read("native-licenses/" + filename)
                (stage / "licenses" / filename).write_bytes(data)
        for name, path in sources.items():
            (stage / name).parent.mkdir(exist_ok=True)
            shutil.copyfile(path, stage / name)
        shutil.copyfile(HERE / "NOTICE.txt", stage / "licenses" / "NOTICE.txt")
        shutil.copyfile(LOCK, stage / "licenses" / "runtime.lock.json")
        files = {
            p.relative_to(stage).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in sorted(stage.rglob("*"))
            if p.is_file()
        }
        (stage / "manifest.json").write_text(
            json.dumps(files, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        old = Path(tmp) / "old"
        if target.exists():
            target.rename(old)
        try:
            stage.rename(target)
        except OSError:
            if old.exists():
                old.rename(target)
            raise
    print(f"Prepared {len(files)} verified OCR files at {target}")


if __name__ == "__main__":
    main()
