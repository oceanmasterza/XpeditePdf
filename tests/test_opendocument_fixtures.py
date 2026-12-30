"""Exercise the same documents and assertions used on the private Windows desktop."""

from contextlib import closing
from threading import Event

import pytest

from core import creation, export, table_export
from core.engine import Session
from tests.frozen_ocr import make_document, verify_document


@pytest.mark.parametrize("fmt", ["odt", "ods"])
def test_open_document_package_fixture(tmp_path, fmt):
    source = tmp_path / f"Document.{fmt}"
    make_document(source)
    before = source.read_bytes()
    created = tmp_path / "Document.pdf"
    target = tmp_path / f"Roundtrip.{fmt}"
    cancel = Event()

    def progress(*_):
        pass

    creation.create(created, cancel, progress, **{fmt: source})
    with closing(Session(created)) as session:
        if fmt == "ods":
            options = dict(index=0, revision=0, fmt=fmt)
            meta, _ = table_export.inspect(session, cancel, progress, **options)
            table_export.save(
                session, cancel, progress, path=target, token=meta["tables"][0]["token"], **options
            )
        else:
            export.execute(
                "export", session, cancel, progress, fmt=fmt, first=0, last=2, path=str(target)
            )
    assert source.read_bytes() == before
    verify_document(tmp_path, fmt)
