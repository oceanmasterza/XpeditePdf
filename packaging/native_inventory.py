"""Record every native payload by relative path, including transitive runtime files."""

import hashlib
from pathlib import Path


def components(folder: Path, project_files: set[Path], revision: str):
    for item in sorted(folder.rglob("*"), key=lambda p: p.relative_to(folder).as_posix()):
        if item.suffix.lower() not in (".exe", ".dll", ".pyd") or not item.is_file():
            continue
        path = item.relative_to(folder).as_posix()
        with item.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        component = {
            "type": "file",
            "name": item.name,
            "bom-ref": "file:" + path,
            "hashes": [{"alg": "SHA-256", "content": digest}],
        }
        if item in project_files:
            component["version"] = revision
        yield component
