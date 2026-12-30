"""Keep the packaged review trial bounded and retire only our unchanged PDF."""

import os

import pytest

from benchmarks.large import make_pdf
from tests import frozen_review as trial


@pytest.mark.parametrize(
    "count,options",
    [(1_000_002, {"blank": True}), (100_001, {}), (100_001, {"blank": True, "sparse": True})],
)
def test_oversized_trial_rejected_before_creation(tmp_path, count, options):
    path = tmp_path / "Oversized.pdf"
    with pytest.raises(ValueError):
        make_pdf(path, count, **options)
    assert not path.exists()


@pytest.mark.parametrize("state", ["unchanged", "modified", "linked", "different", "small"])
def test_fixture_retirement(tmp_path, monkeypatch, state):
    monkeypatch.setattr(trial, "BASE", tmp_path.resolve())
    folder = trial.BASE / "run-12345678"
    source = folder / "profile" / trial.SOURCE
    source.parent.mkdir(parents=True)
    make_pdf(source, 5, blank=True)
    report = dict(
        million=state != "small",
        source_identity=trial.identity(source),
        source_sha256=trial.digest(source),
    )
    if state == "unchanged":
        trial.retire_fixture(folder, report)
        assert report["fixture_removed"] and not source.exists()
        return
    if state == "small":
        trial.retire_fixture(folder, report)
    else:
        if state == "modified":
            source.write_bytes(b"changed")
        elif state == "linked":
            os.link(source, folder / "copy.pdf")
        else:
            monkeypatch.setattr(trial, "BASE", tmp_path / "another")
        with pytest.raises(
            RuntimeError, match="Changed fixture|Unexpected fixture link|Redirected fixture"
        ):
            trial.retire_fixture(folder, report)
    assert source.exists() and "fixture_removed" not in report
