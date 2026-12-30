"""Exercise the production threshold and the strict large range verifier on six sheets."""

import hashlib
from contextlib import closing
from threading import Event
from unittest.mock import patch

import pypdfium2 as pdfium
import pytest

from benchmarks import dense
from benchmarks.verify_dense_range import verify_dense_range
from core import retained, storage
from core.engine import Session
from core.export import execute


def test_native_range_and_verifier(tmp_path):
    if not storage._protected_staging(tmp_path):
        pytest.skip("Requires the Windows fixed NTFS staging path")
    path, output = tmp_path / "Survey.pdf", tmp_path / "Last four.pdf"
    info = dense.make_pdf(path, count=6)
    with closing(Session(path)) as session:
        assert not retained.use_selection(session, 3, 6, Event())
        assert retained.use_selection(session, 2, 6, Event())
        with patch.object(retained, "selected", wraps=retained.selected) as keep:
            result = execute(
                "export",
                session,
                Event(),
                lambda *_: None,
                path=output,
                fmt="pdf",
                first=2,
                last=6,
            )
            assert result == {"pages": 4} and keep.call_count == 1
            assert len(session.doc) == 6 and not session.doc.is_dirty
    with path.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == info["sha256"]
    with closing(pdfium.PdfDocument(output)) as probe:
        assert len(probe) == 4
        for i in range(len(probe)):
            with closing(probe[i]) as page, closing(page.get_textpage()) as text:
                assert text.get_text_bounded() == f"Field report ID{i + 3:06d}"
                with closing(page.render()) as bitmap:
                    assert bitmap.to_pil().getpixel((288, 360)) == dense.marker(i + 2)
    evidence = verify_dense_range(path, output, 2, 6, count=6)
    assert evidence["output"]["in_use"] == 15
    assert set(evidence["raw_images"]) == {3, 4, 5, 6}
    # Change one byte far from the centre identity patch in one exported image.
    with output.open("r+b") as f:
        offset = evidence["raw_images"][5]["output"] + 510
        f.seek(offset)
        (old,) = f.read(1)
        f.seek(offset)
        f.write(bytes([old ^ 1]))
    with pytest.raises(ValueError, match="Changed image payload on 5"):
        verify_dense_range(path, output, 2, 6, count=6)
