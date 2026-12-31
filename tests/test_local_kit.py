"""Assemble synthetic private kits without launching any executable."""

import json
import os
from pathlib import Path
from zipfile import ZipFile

import pytest

from tools import local_kit as kit

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows checkpoint")
REV = "1a2b3c4"


def checkpoint(root, *, broken_link=False, product="XpeditePdf"):
    (root / "build").mkdir()
    dist = root / "dist" / REV
    suite = dist / product
    suite.mkdir(parents=True)
    for name in ("Reader.exe", "Editor.exe", "Batch.exe"):
        (suite / name).write_bytes(name.encode())
    (suite / "START-HERE.md").write_text("# Demo\n[Read](#demo)", encoding="utf8")
    (suite / kit.MANIFEST).write_text(json.dumps(kit._inventory(suite)), encoding="ascii")
    (dist / f"{product}-Setup.exe").write_bytes(b"test only")
    (dist / f"{product}-source-{REV}.zip").write_bytes(b"sample source")
    with ZipFile(dist / f"{product}-portable.zip", "x") as archive:
        for path in suite.iterdir():
            archive.write(path, path.relative_to(dist))
    with ZipFile(dist / f"{product}-samples-{REV}.zip", "x") as archive:
        archive.writestr("START-HERE.md", f"[Try](Samples/{99 if broken_link else 1}.pdf)")
        for i in range(25):
            archive.writestr(f"Samples/{i}.pdf", b"sample file")
    files = [p for p in dist.iterdir() if p.is_file()] + list(suite.glob("*.exe"))
    (dist / "SHA256SUMS.txt").write_text(
        "".join(f"{kit.digest(p)}  {p.relative_to(dist).as_posix()}\n" for p in files),
        encoding="ascii",
    )
    return dist


@pytest.mark.parametrize("product", ["XpeditePdf", "PDFSuite"])
def test_publish_and_preserve_existing_kit(tmp_path, product):
    checkpoint(tmp_path, product=product)
    kit.assemble(tmp_path, REV)
    kit.verify(tmp_path, REV)
    target = tmp_path / "build" / f"owner-local-{REV}"
    files = kit._inventory(target)
    files.pop("local-checksums.json")
    assert files == json.loads((target / "local-checksums.json").read_bytes())
    assert len(files) == 31
    assert (target / product / "Batch.exe").read_bytes() == b"Batch.exe"
    (target / "My copy.pdf").write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        kit.assemble(tmp_path, REV)
    assert (target / "My copy.pdf").read_bytes() == b"keep"


def test_ambiguous_layout_is_refused(tmp_path):
    dist = checkpoint(tmp_path)
    (dist / "PDFSuite").mkdir()
    with pytest.raises(ValueError, match="unambiguous"):
        kit.assemble(tmp_path, REV)
    assert not list((tmp_path / "build").iterdir())


@pytest.mark.parametrize("fault", ["link", "digest", "manifest", "pack"])
def test_failed_assembly_does_not_publish(tmp_path, fault):
    dist = checkpoint(tmp_path, broken_link=fault == "link")
    pack = None
    if fault == "digest":
        (dist / "XpeditePdf-Setup.exe").write_bytes(b"changed")
    elif fault == "manifest":
        (dist / "XpeditePdf/START-HERE.md").write_bytes(b"changed")
    elif fault == "pack":
        pack = Path(tmp_path / "pack")
        pack.mkdir()
    from core.translation.client import TranslationError

    with pytest.raises((ValueError, TranslationError)):
        kit.assemble(tmp_path, REV, pack)
    assert not list((tmp_path / "build").iterdir())


@pytest.mark.parametrize("name", ["worker.py", "manifest.json", "NOTICES.md"])
@pytest.mark.parametrize("missing", [False, True])
def test_pack_must_match_checkpoint(tmp_path, monkeypatch, name, missing):
    pack = tmp_path / "pack"
    reference = tmp_path / "tools/translation"
    reference.mkdir(parents=True)
    (pack / "en-es").mkdir(parents=True)
    model = pack / "en-es/model"
    model.write_bytes(b"sample")
    manifest = json.dumps([{"name": "en-es/model", "sha256": kit.digest(model)}])
    for filename, data in (("worker.py", ""), ("manifest.json", manifest), ("NOTICES.md", "v1")):
        (pack / filename).write_text(data, encoding="utf8")
        (reference / filename).write_text(data, encoding="utf8")
    monkeypatch.setattr(kit, "_verify_pack", lambda path: path / "worker.py")
    assert kit._translation_files(pack, tmp_path) == kit._inventory(pack)
    if missing:
        (pack / name).unlink()
    else:
        (pack / name).write_bytes(b"changed")
    with pytest.raises(ValueError, match="differs from checkpoint"):
        kit._translation_files(pack, tmp_path)


@pytest.mark.parametrize("change", ["registered", "manifest", "extra", "app", "uninstaller"])
@pytest.mark.parametrize("product", ["XpeditePdf", "PDFSuite"])
def test_installed_bridge_requires_exact_unregistered_copy(tmp_path, change, product):
    import shutil

    from tests.frozen_bridge import installed_files

    suite = checkpoint(tmp_path, product=product) / product
    installed = tmp_path / "Test installé"
    shutil.copytree(suite, installed)
    uninstaller = installed / "Uninstall.exe"
    uninstaller.write_bytes(b"uninstaller")
    marker = installed / f".{product.lower()}.ini"
    text = (
        f"[Build]\nManifest={kit.digest(suite / kit.MANIFEST)}\n"
        f"Registered=0\nUninstaller={kit.digest(uninstaller)}\n"
    )
    marker.write_text(text, encoding="ascii")
    assert installed_files(installed, suite) == kit.check_folder(suite)
    if change == "registered":
        marker.write_text(text.replace("Registered=0", "Registered=1"), encoding="ascii")
    elif change == "manifest":
        marker.write_text(text.replace("Manifest=", "Manifest=0"), encoding="ascii")
    else:
        name = {"extra": "other", "app": "Reader.exe", "uninstaller": "Uninstall.exe"}[change]
        (installed / name).write_bytes(b"changed")
    with pytest.raises(RuntimeError):
        installed_files(installed, suite)


@pytest.mark.parametrize("change", ["sample", "launcher", "extra", "checksums"])
def test_verify_existing_kit_rejects_changed_files_without_repair(tmp_path, change):
    checkpoint(tmp_path)
    kit.assemble(tmp_path, REV)
    folder = tmp_path / "build" / f"owner-local-{REV}"
    index = folder / "local-checksums.json"
    if change == "checksums":
        index.write_text("{}")
    else:
        path = {"sample": "Samples/1.pdf", "launcher": "XpeditePdf/Reader.exe", "extra": "x"}
        (folder / path[change]).write_bytes(b"unexpected")
        inventory = kit._inventory(folder)
        inventory.pop(index.name)
        index.write_text(json.dumps(inventory))
    before = kit._inventory(folder)
    with pytest.raises(ValueError, match="Owner kit"):
        kit.verify(tmp_path, REV)
    assert kit._inventory(folder) == before
