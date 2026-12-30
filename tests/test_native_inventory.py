"""The release inventory must distinguish native files with the same basename."""

import hashlib
import runpy
from pathlib import Path


def test_native_components(tmp_path):
    components = runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "packaging/native_inventory.py")
    )["components"]
    paths = ["Reader.exe", "_internal/a/lib.DLL", "_internal/a/lib.pyd", "_internal/b/lib.DLL"]
    for name in paths + ["notes.md", "example.exe.txt"]:
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(name.encode())
    items = list(components(tmp_path, {tmp_path / paths[0]}, "123abcd"))
    assert [item["bom-ref"] for item in items] == ["file:" + name for name in paths]
    for name, item in zip(paths, items, strict=True):
        assert item["name"] == Path(name).name and item["type"] == "file"
        assert item.get("version") == ("123abcd" if name == "Reader.exe" else None)
        assert item["hashes"] == [
            {"alg": "SHA-256", "content": hashlib.sha256(name.encode()).hexdigest()}
        ]
