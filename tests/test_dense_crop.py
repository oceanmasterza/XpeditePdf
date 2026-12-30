"""Short version of the optional large-sheet trial."""

import os
from functools import partial

import pytest

from benchmarks.dense import make_pdf
from benchmarks.dense_crop import run
from benchmarks.verify_dense_copy import verify_dense_copy
from core import engine, large_xref


@pytest.mark.skipif(os.name != "nt", reason="Windows P05 trial")
def test_plain_rotation_oracle_rejects_a_crop(tmp_path, monkeypatch):
    # Use the large-file index and staged read on this small input too.
    monkeypatch.setattr(large_xref, "finalize", partial(large_xref.finalize, threshold=1))
    monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
    source = tmp_path / "Small survey.pdf"
    make_pdf(source, count=2)
    proof = run(source, tmp_path, count=2)
    assert len(proof["image_samples"]) == 2
    assert proof["last_crop_box"] == [72, 72, 432, 576]
    assert proof["source_stamp"][:2] != proof["copy_stamp"][:2]
    with pytest.raises(ValueError, match="Unexpected geometry"):
        verify_dense_copy(source, tmp_path / "Cropped.pdf", count=2)
