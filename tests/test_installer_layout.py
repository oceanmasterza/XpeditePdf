"""Verify installer inputs and reserved paths without invoking a build or Windows Setup."""

import json
import os
import shutil
from pathlib import Path
from runpy import run_path

import pytest

from tests.test_local_kit import checkpoint
from tools import verify_bundle

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "packaging/installer"
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows checkpoint")


def test_portable_and_setup_layout(tmp_path, monkeypatch):
    release = checkpoint(tmp_path)
    portable = run_path(str(ROOT / "packaging/portable.py"))
    assert portable["OUTPUT"] == ROOT / "dist/XpeditePdf"
    monkeypatch.setattr("sys.argv", ["verify_bundle.py"])
    monkeypatch.setattr(verify_bundle, "ROOT", tmp_path)
    shutil.copytree(release / "XpeditePdf", release.parent / "XpeditePdf")
    shutil.copyfile(release / "XpeditePdf-portable.zip", release.parent / "XpeditePdf-portable.zip")
    verify_bundle.main()
    script = (INSTALLER / "setup.nsi").read_text(encoding="utf8")
    assert 'OutFile "XpeditePdf-Setup.exe"' in script
    assert r'InstallDir "$LOCALAPPDATA\Programs\XpeditePdf"' in script
    assert '!define MARKER ".xpeditepdf.ini"' in script
    assert script.count("!insertmacro InstallShortcut ") == 2
    assert script.count("!insertmacro RemoveShortcut ") == 2
    for app in ("Reader", "Editor"):
        assert f'!insertmacro InstallShortcut "{app}"' in script
        assert f'!insertmacro RemoveShortcut "{app}"' in script


def test_help_is_opt_in_on_interactive_finish_page():
    script = (INSTALLER / "setup.nsi").read_text(encoding="utf8")
    settings = script.split("!insertmacro MUI_PAGE_FINISH")[0].splitlines()
    assert r'!define MUI_FINISHPAGE_SHOWREADME "$INSTDIR\HELP.html"' in settings
    assert "!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED" in settings
    assert any(
        line.startswith("!define MUI_FINISHPAGE_TEXT ") and "HELP.html" in line for line in settings
    )
    assert "ExecShell" not in script and "MUI_FINISHPAGE_RUN" not in script


@pytest.mark.parametrize("filename", [".XpeditePdf.ini", ".pdfsuite.ini", "Uninstall.exe"])
def test_installation_metadata_cannot_be_payload(tmp_path, filename):
    build = run_path(str(INSTALLER / "build.py"))
    suite = checkpoint(tmp_path) / "XpeditePdf"
    (suite / "LICENSE").write_bytes(b"fixture")
    manifest = suite / build["MANIFEST"]
    files = json.loads(manifest.read_bytes())
    files["LICENSE"] = build["digest"](suite / "LICENSE")
    manifest.write_text(json.dumps(files), encoding="utf8")
    assert set(build["inventory"](suite)[0]) == set(files) | {manifest.name}
    (suite / filename).write_bytes(b"reserved")
    with pytest.raises(ValueError, match="reserved"):
        build["inventory"](suite)


@pytest.mark.parametrize("revision", ["1a2b3c4", "1a2b3c4-dirty", "source-tree"])
def test_version_resources_round_trip_on_windows(tmp_path, revision):
    """Only edit private copies of PyInstaller's stock bootloaders. Never launch them."""
    import PyInstaller
    from PyInstaller.utils.win32 import versioninfo

    module = run_path(str(ROOT / "packaging/windows_version.py"))
    resource, verify = module["resource"], module["verify"]
    portable = run_path(str(ROOT / "packaging/portable.py"))
    assert portable["tool_environment"]("0", revision)["XPEDITEPDF_BUILD_REVISION"] == revision
    loaders = Path(PyInstaller.__file__).parent / "bootloader" / PyInstaller.PLATFORM
    for name in ("Reader", "Editor", "Batch"):
        path = tmp_path / f"{name}.exe"
        shutil.copyfile(loaders / ("run.exe" if name == "Batch" else "runw.exe"), path)
        if name == "Reader":
            with pytest.raises(ValueError, match="Reader.exe"):
                verify(tmp_path, revision)
        info = resource(name, revision)
        assert info.toRaw() == resource(name, revision).toRaw()
        versioninfo.write_version_info_to_executable(str(path), info)
        saved = versioninfo.read_version_info_from_executable(str(path))
        assert saved.ffi.fileFlags == 0x08
        assert saved.ffi.fileVersionMS == saved.ffi.fileVersionLS == 0
        assert saved.ffi.productVersionMS == saved.ffi.productVersionLS == 0
        assert saved.kids[1].kids[0].kids == [0x0409, 1200]
        strings = {item.name: item.val for item in saved.kids[0].kids[0].kids}
        assert strings["ProductName"] == "XpeditePdf"
        assert strings["FileDescription"] == f"XpeditePdf {name}"
        assert strings["FileVersion"] == revision
        assert strings["OriginalFilename"] == path.name
    verify(tmp_path, revision)
    with pytest.raises(ValueError, match="FileVersion"):
        verify(tmp_path, "abcdef0")
    shutil.copyfile(tmp_path / "Reader.exe", tmp_path / "Batch.exe")
    with pytest.raises(ValueError, match="FileDescription in Batch.exe"):
        verify(tmp_path, revision)
