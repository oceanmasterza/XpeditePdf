"""Check single-controller behaviour without creating a desktop or window."""

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from tests import private_desktop as runner

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows desktop controller")


@pytest.fixture
def unique_name(monkeypatch):
    name = runner._RUNNER_NAME + ".Test." + uuid4().hex
    monkeypatch.setattr(runner, "_RUNNER_NAME", name)
    return name


def test_duplicate_stops_before_desktop_creation(monkeypatch, unique_name):
    monkeypatch.setattr(runner, "isolated", lambda: pytest.fail("Second desktop"))
    monkeypatch.setattr(sys, "argv", ["private_desktop"])
    with runner._single_runner(), pytest.raises(RuntimeError, match="Another private"):
        runner.main()
    with runner._single_runner():
        pass


def test_separate_controllers_and_unexpected_exit(unique_name):
    script = """
import os, sys
from tests import private_desktop as runner
runner._RUNNER_NAME = sys.argv[1]
try:
    with runner._single_runner():
        os._exit(23)
except RuntimeError as exc:
    if "Another private" not in str(exc):
        raise
    sys.exit(24)
"""

    def probe():
        return subprocess.run(
            [sys.executable, "-B", "-c", script, unique_name],
            cwd=Path(runner.__file__).resolve().parents[1],
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=15,
        ).returncode

    with runner._single_runner():
        assert probe() == 24
        assert probe() == 24
    assert probe() == 23
    with runner._single_runner():
        pass
