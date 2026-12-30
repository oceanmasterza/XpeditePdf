"""Prevent a missing row or broken evidence link from hiding an open gate."""

import pytest

from tools import acceptance


def test_product_tracker():
    result = acceptance.audit()
    assert result["requirements"] == sum(result["counts"].values())
    assert len(result["delivery"]) >= 10


@pytest.fixture
def tracker(tmp_path, monkeypatch):
    monkeypatch.setattr(acceptance, "GROUPS", {"R": 1})
    (tmp_path / "Evidence.md").write_text("# First paint\n", encoding="utf8")
    path = tmp_path / "Tracker.md"

    def check(*states):
        path.write_text(
            "".join(f"| {key} | Open | Launch | {state} |\n" for key, state in states),
            encoding="utf8",
        )
        return acceptance.audit(path)

    return check


def test_subchecks_do_not_inflate_requirement_count(tracker):
    result = tracker(("R01", "[P](Evidence.md#first-paint)"), ("R01.a", "[V](Evidence.md)"))
    assert result["counts"] == {"P": 1} and result["subchecks"] == 1


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [("R01", "V")],
        [("R01", "U"), ("R01", "U")],
        [("R01", "[P](Missing.md)")],
        [("R01", "[F](Evidence.md#missing)")],
        [("R01", "[V](Evidence.md)"), ("R01.a", "U")],
    ],
)
def test_invalid_tracker(tracker, rows):
    with pytest.raises(ValueError):
        tracker(*rows)
