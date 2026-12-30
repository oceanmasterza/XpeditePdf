# PyInstaller evaluates this file from the repository root.
from pathlib import Path
from runpy import run_path
import os
import sys

root = Path(SPECPATH).parent.resolve()
order = run_path(str(root / "packaging/hook_order.py"))["scripts"]
version_resource = run_path(str(root / "packaging/windows_version.py"))["resource"]
revision = os.environ["XPEDITEPDF_BUILD_REVISION"]
from importlib.metadata import distribution
datas = [(str(root / "apps/icons"), "apps/icons"),
         (str(distribution("python-pptx").locate_file("pptx/templates/default.pptx")), "pptx/templates")]

def build(name):
    hooks = [str(root / "packaging/worker_bootstrap.py")]
    if name == "Reader":
        hooks.append(str(root / "packaging/worker_prime.py"))
    analysis = Analysis(
        [str(root / "apps" / name.lower() / "main.py")],
        pathex=[str(root)], datas=datas,
        # Mistune's module-level defaults load both plugins by name on import.
        hiddenimports=["core.batch_cli", "mistune.plugins.formatting", "mistune.plugins.footnotes"],
        runtime_hooks=hooks,
        excludes=["pytest", "reportlab", "pypdfium2", "psutil", "tkinter", "PySide6.QtTest"],
    )
    # System APIs are resolved by Windows. A foreign package manager or tool
    # on PATH must never donate a binary to an engineering package.
    roots = [Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve()]
    for target, source, kind in analysis.binaries:
        if not any(Path(source).resolve().is_relative_to(home) for home in roots):
            raise RuntimeError(f"Review unexpected native dependency {target} from {source}")
    archive = PYZ(analysis.pure)
    scripts = order(root, name, analysis.scripts)
    binary = EXE(archive, scripts, [], exclude_binaries=True,
                 name=name, version=version_resource(name, revision), console=False, upx=False, strip=False)
    return binary, analysis, archive

reader, shared, _ = build("Reader")
editor, other, modules = build("Editor")
# Reuse the checked Editor dependency archive. The console has its own
# checked entry point and never launches a GUI or the Reader prime hook.
batch_entries = [*other.scripts[:-1], ("main", str(root / "apps/batch/main.py"), "PYSOURCE")]
batch = EXE(modules, order(root, "Batch", batch_entries), [], exclude_binaries=True,
            name="Batch", version=version_resource("Batch", revision), console=True, upx=False, strip=False)
bundle=COLLECT(reader,editor,batch,shared.binaries,shared.datas,other.binaries,other.datas,
               strip=False,upx=False,name="XpeditePdf")

