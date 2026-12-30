"""Check wheel notice accounting without relying on a particular site-packages."""

import base64
import hashlib
from importlib.metadata import FileHash, PackagePath
from types import SimpleNamespace

import pytest

from tools.notice_inventory import wheel_notices

SHA = hashlib.sha256(b"sample notice").digest()


def sample(*names):
    files = []
    for name in names:
        item = PackagePath("demo.dist-info/" + name)
        item.hash = FileHash("sha256=" + base64.urlsafe_b64encode(SHA).decode().rstrip("="))
        files.append(item)
    return SimpleNamespace(version="1.2", files=files)


def test_nested_notice_matches_record_and_retains_component_identity():
    files = {"notices/demo/LICENSE": SHA.hex()}
    report = wheel_notices("demo", sample("licenses/LICENSE", "METADATA"), files)
    assert report == dict(version="1.2", notices=files, excluded=[])


@pytest.mark.parametrize("files", [{}, {"notices/demo/LICENSE": "0" * 64}])
def test_missing_or_different_wheel_notice(files):
    with pytest.raises(ValueError, match="Missing or changed"):
        wheel_notices("demo", sample("LICENSE"), files)


def test_no_silent_overwrite_of_same_basename():
    with pytest.raises(ValueError, match="Overlapping"):
        wheel_notices("demo", sample("a/LICENSE", "b/LICENSE"), {"notices/demo/LICENSE": SHA.hex()})


def test_only_qt_commercial_text_is_excluded_and_recorded():
    name = "LicenseRef-Qt-Commercial.txt"
    dist = sample(name)
    for qt in ("PySide6_Essentials", "shiboken6"):
        assert wheel_notices(qt, dist, {})["excluded"] == [name]
    with pytest.raises(ValueError, match="Missing or changed"):
        wheel_notices("other", dist, {})


def test_unrecorded_notice_and_empty_distribution_fail():
    dist = sample("COPYING")
    dist.files[0].hash = None
    with pytest.raises(ValueError, match="Missing SHA-256"):
        wheel_notices("demo", dist, {})
    with pytest.raises(ValueError, match="No notices"):
        wheel_notices("demo", sample("METADATA"), {})
