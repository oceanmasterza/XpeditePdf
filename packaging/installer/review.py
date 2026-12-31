"""Verify typography, drawing and form features in a disposable unregistered installation."""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from smoke import DIST, ROOT, WORK, silent, uninstall


def main():
    if (
        len(sys.argv) < 2
        or sys.argv[2:]
        not in (
            [],
            ["--dimensions"],
            ["--typography"],
            ["--vectors"],
            ["--stacking"],
            ["--layout"],
            ["--signature"],
        )
        or not re.fullmatch("[0-9a-f]{7,40}", sys.argv[1])
    ):
        raise ValueError("Choose one local checkpoint")
    revision = sys.argv[1]
    sys.path.insert(0, str(ROOT))
    from tests.frozen_bridge import installed_files
    from tests.private_desktop import verify_runner
    from tools.local_kit import _release

    if not os.getenv("ASTRA_CHECK_DESKTOP"):
        raise RuntimeError("Private desktop required")
    verify_runner()
    release = DIST / revision
    portable, _ = _release(release, revision)
    with tempfile.TemporaryDirectory(dir=WORK, prefix="review-") as temp:
        target = Path(temp) / "Test installé"
        if silent(release / "XpeditePdf-Setup.exe", target) != 0:
            raise RuntimeError("Silent test install failed")
        installed_files(target, portable)
        try:
            if sys.argv[2:] in (
                ["--typography"],
                ["--vectors"],
                ["--stacking"],
                ["--signature"],
                ["--layout"],
            ):
                subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-m",
                        "tests.frozen_reflow",
                        "--bundle",
                        str(target),
                        sys.argv[2],
                        "--portable",
                        str(portable),
                    ],
                    cwd=ROOT,
                    check=True,
                    timeout=480,
                )
            else:
                subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-m",
                        "tests.frozen_measurements",
                        revision,
                        *sys.argv[2:],
                    ],
                    cwd=ROOT,
                    check=True,
                    timeout=420 if sys.argv[2:] else 180,
                    env=dict(os.environ, ASTRA_MEASURE_INSTALL=str(target)),
                )
                for launch in (["--editor"], []):
                    subprocess.run(
                        [
                            sys.executable,
                            "-B",
                            "-m",
                            "tests.frozen_checkboxes",
                            "--bundle",
                            str(target),
                            "--radio",
                            "--dropdown",
                            "--text",
                            "--handoff",
                            "--exchange",
                            *launch,
                        ],
                        cwd=ROOT,
                        check=True,
                        timeout=280,
                        env=dict(os.environ, ASTRA_FORM_REFERENCE=str(portable)),
                    )
            installed_files(target, portable)
        finally:
            uninstall(target)
            if target.exists():
                raise RuntimeError("Test install still present")
        print("Verified installed review and clean removal.")


if __name__ == "__main__":
    main()
