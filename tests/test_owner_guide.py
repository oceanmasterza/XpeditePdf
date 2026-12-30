"""Every packaged quick start link should work from its own archive."""

import re
from urllib.parse import unquote
from zipfile import ZipFile

import pytest

from tools.owner_guide import guide, stage_documents
from tools.owner_samples import create


def links(text):
    return re.findall(r"\]\(([^)\n]+)\)", text)


def anchors(text):
    return {t.lower().replace(" ", "-") for t in re.findall(r"^#+ (.+)$", text, re.MULTILINE)}


def test_application_guide_links_into_notices(tmp_path):
    docs = tmp_path / "notices"
    docs.mkdir()
    stage_documents(docs)
    text = guide(notices=docs)
    targets = links(text)
    assert "notices/PAGE_NUMBERS.md" in targets
    assert "notices/LANGUAGES.md#leading-decimals" in targets
    assert "notices/FORMS.md#single-line-text" in targets
    assert "notices/MARKS.md#find-a-comment-anywhere-in-the-pdf" in targets
    assert "notices/COMPARE.md#when-pages-have-moved" in targets
    assert "notices/TIFF_CHOICE.md#combine-files-into-a-pdf" in targets
    for target in targets:
        file, _, fragment = target.partition("#")
        page = text
        if file:
            assert file.startswith("notices/")
            page = (docs / file.removeprefix("notices/")).read_text(encoding="utf8")
        if fragment:
            assert fragment in anchors(page), target


@pytest.mark.parametrize("occupied", ["START-HERE.md", "files.sha256.json", "notices/TABS.md"])
def test_existing_bundle_stays_unchanged(tmp_path, occupied):
    notices = tmp_path / "notices"
    notices.mkdir()
    existing = tmp_path / occupied
    existing.write_bytes(b"preserve")
    with pytest.raises(FileExistsError):
        stage_documents(notices)
    assert existing.read_bytes() == b"preserve"
    assert {p for p in tmp_path.rglob("*") if p.is_file()} == {existing}


def test_sample_guide_links_into_real_kit(tmp_path):
    path = tmp_path / "Samples.zip"
    create(path)
    with ZipFile(path) as kit:
        assert len(kit.namelist()) == len(set(kit.namelist())) == 26
        text = kit.read("START-HERE.md").decode("utf8")
        assert "notices/FORMS.md" in text
        targets = links(text)
        assert "Samples/Library%20report.pdf" in targets
        assert "Samples/100000%20pages.pdf" in targets
        assert "Samples/Service%20review.pdf" in targets
        assert "Samples/Harbour%20ledger.pdf" in targets
        assert "Samples/Bridge%20notes.pdf" in targets
        assert "Samples/Bridge%20notes%20-%20revised.pdf" in targets
        assert "Samples/Bridge%20scans.tif" in targets
        for target in targets:
            if target.startswith("#"):
                assert target[1:] in anchors(text)
            else:
                assert target.startswith("Samples/")
                assert unquote(target) in kit.namelist()
    with pytest.raises(FileExistsError):
        create(path)


@pytest.mark.parametrize("layout", ["notices", "samples"])
def test_missing_link_target_blocks_packaging(tmp_path, layout):
    with pytest.raises(FileNotFoundError):
        guide(**{layout: tmp_path})
