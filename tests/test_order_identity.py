"""Equal page counts and object numbers need not identify the reviewed sheets."""

from contextlib import closing
from io import BytesIO
from threading import Event

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from core import engine, snapshot, storage

ORDER = (0, 2, 1, 3)


def fixture(order, fault=None, *, arrays=False):
    """Make valid nonzero generations in the objects, references and classic xref."""
    pages = (1, 7, 43 if fault == "page generation" else 42, 1025)
    streams = (9, 11, 24 if fault == "stream generation" else 23, 51)
    kids = " ".join(f"{4 + i} {pages[i]} R" for i in order)
    objects = [
        (0, "<</Type/Catalog/Pages 2 0 R>>"),
        (0, f"<</Type/Pages/Count 4/Kids[{kids}]>>"),
        (0, "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"),
    ]
    for i, generation in enumerate(pages):
        j = ORDER[i] if fault == "contents" else i
        content = f"{8 + j} {streams[j]} R"
        if arrays:
            # The visible change must be caught even after a shared first entry.
            content = f"[12 3 R {content}]"
        page = (
            "<</Type/Page/Parent 2 0 R/MediaBox[0 0 240 200]"
            f"/Resources<</Font<</F1 3 0 R>>>>/Contents {content}>>"
        )
        objects.append((generation, page))
    for i, generation in enumerate(streams):
        text = f"BT /F1 20 Tf 28 90 Td (Sheet {i}) Tj ET\n"
        objects.append((generation, f"<</Length {len(text)}>>\nstream\n{text}endstream"))
    if arrays:
        objects.append((3, "<</Length 4>>\nstream\nq Q\nendstream"))
    size = len(objects) + 1
    data = "%PDF-1.7\n"
    xref = f"xref\n0 {size}\n0000000000 65535 f \n"
    for i, (generation, obj) in enumerate(objects, 1):
        xref += f"{len(data):010d} {generation:05d} n \n"
        data += f"{i} {generation} obj\n{obj}\nendobj\n"
    trailer = f"trailer\n<</Size {size}/Root 1 0 R>>\nstartxref\n{len(data)}\n%%EOF\n"
    return (data + xref + trailer).encode("ascii")


def inspect(data):
    with closing(PdfReader(BytesIO(data), strict=True)) as reader:
        result = []
        for page in reader.pages:
            contents = page.raw_get("/Contents")
            refs = contents if isinstance(contents, list) else [contents]
            result.append(
                (
                    page.indirect_reference.idnum,
                    page.indirect_reference.generation,
                    [(ref.idnum, ref.generation) for ref in refs],
                    page.extract_text().strip(),
                )
            )
        return result


@pytest.mark.parametrize("large", [False, True], ids=["native", "pypdf"])
@pytest.mark.parametrize(
    "fault,arrays",
    [
        ("page generation", False),
        ("stream generation", False),
        ("contents", False),
        ("contents", True),
    ],
)
def test_same_numbers_do_not_hide_changed_identity(tmp_path, monkeypatch, fault, arrays, large):
    if large:
        if not storage._protected_staging(tmp_path):
            pytest.skip("Large-file inspection requires protected staging")
        monkeypatch.setattr(engine, "_MAPPING_LIMIT", 1)
    source, target = tmp_path / "Register.pdf", tmp_path / "Reversed.pdf"
    original = fixture(range(4), arrays=arrays)
    source.write_bytes(original)
    before = inspect(original)
    expected = [before[i] for i in ORDER]
    changed = fixture(ORDER, fault, arrays=arrays)
    wrong = inspect(changed)
    assert [row[0] for row in wrong] == [row[0] for row in expected]
    assert wrong != expected
    assert [row[3] for row in wrong] == [
        row[3] for row in (before if fault == "contents" else expected)
    ]
    write = snapshot.write

    def substitute(document, staged, cancel):
        assert [document.page_xref(i) for i in range(4)] == [row[0] for row in wrong]
        with pdf.open(stream=changed, filetype="pdf") as other:
            assert not other.is_repaired
            write(other, staged, cancel)

    with closing(engine.Session(source)) as session:
        session.edit("reverse", 0, Event(), None, first=1, last=2)
        state = session.state()
        (journal,) = tmp_path.rglob("*.dpapi")
        checkpoint = journal.read_bytes()
        with monkeypatch.context() as patch:
            patch.setattr(snapshot, "write", substitute)
            with pytest.raises(ValueError, match="page order"):
                session.save(target, Event())
        assert not target.exists() and not list(tmp_path.rglob(".pdf-work-*"))
        assert session.state() == state and journal.read_bytes() == checkpoint
        session.save(target, Event())
    assert inspect(target.read_bytes()) == expected
    assert source.read_bytes() == original and not journal.exists()
