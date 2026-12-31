"""Check the links users see after unpacking a standalone application."""

import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

import pytest

from tools import owner_guide


def test_offline_help_navigation():
    targets = set()
    links = set()
    policies = []

    class Guide(HTMLParser):
        def handle_starttag(self, tag, attrs):
            fields = dict(attrs)
            if "id" in fields:
                target = fields["id"]
                assert target and target not in targets
                targets.add(target)
            if tag == "a":
                href = fields["href"]
                assert href.startswith("#"), href
                links.add(href[1:])
            if tag == "meta" and fields.get("http-equiv") == "Content-Security-Policy":
                policies.append(fields["content"])
            assert tag not in {"script", "iframe", "link", "object", "embed"}
            assert "src" not in fields and "srcset" not in fields

    parser = Guide()
    parser.feed((owner_guide.ROOT / "docs/HELP.html").read_text(encoding="utf8"))
    parser.close()
    assert policies == ["default-src 'none'; style-src 'unsafe-inline'"]
    assert {"top", "setup", "read", "edit", "scan", "pages", "recover", "keys"} <= links
    assert links <= targets


def test_standalone_notices(tmp_path):
    notices = tmp_path / "notices"
    notices.mkdir()
    owner_guide.stage_documents(notices)
    original_help = (owner_guide.ROOT / "docs/HELP.html").read_text(encoding="utf8")
    assert original_help.strip()
    assert (tmp_path / "HELP.html").read_bytes() == original_help.encode("utf8")
    start = tmp_path / "START-HERE.md"
    start.write_text(owner_guide.guide(notices=notices), encoding="utf8")
    for page in notices.glob("*.md"):
        staged = page.read_text(encoding="utf8")
        original = (owner_guide.ROOT / "docs" / page.name).read_text(encoding="utf8")
        for url in re.findall(r"\]\((https?://[^\n]+?)\)", original):
            assert url in staged
        for link in re.findall(r"\]\(([^)\n]+)\)", staged):
            target = urlsplit(link)
            if target.scheme or target.netloc:
                continue
            file = (notices / target.path).resolve() if target.path else page
            assert file.is_relative_to(tmp_path) and file.is_file(), (page, link)
            if target.fragment:
                body = file.read_text(encoding="utf8")
                titles = re.findall(r"^#+ (.+)$", body, re.MULTILINE)
                slugs = {t.lower().replace(",", "").replace(" ", "-") for t in titles}
                assert target.fragment in slugs, link
    forms = (notices / "FORMS.md").read_text(encoding="utf8")
    assert "(../START-HERE.md#fill-in-a-name)" in forms
    assert "`core/form_fields.py`" in forms
    assert "`docs/TIFF_EDGE.md#tiled-scans`" in (notices / "TIFF_CHOICE.md").read_text(
        encoding="utf8"
    )


@pytest.mark.parametrize("target", ["#missing", "B.md#missing", "OWNER_TESTS.md#missing"])
def test_missing_notice_heading_is_an_error(target):
    anchors = dict.fromkeys(("A.md", "B.md", "OWNER_TESTS.md"), {"present"})
    with pytest.raises(ValueError, match="Missing heading"):
        owner_guide._notice("A.md", f"[Missing]({target})", anchors)


def test_help_collision_leaves_bundle_untouched(tmp_path):
    notices = tmp_path / "notices"
    notices.mkdir()
    help_page = tmp_path / "HELP.html"
    help_page.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        owner_guide.stage_documents(notices)
    assert help_page.read_bytes() == b"existing"
    assert not list(notices.iterdir())


def test_tiff_extension_in_sample_guide(tmp_path, monkeypatch):
    monkeypatch.setattr(owner_guide, "ROOT", tmp_path)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "OWNER_TESTS.md").write_text("See **North Dock.TIFF**", encoding="utf8")
    (tmp_path / "North Dock.TIFF").touch()
    expected = "See [**North Dock.TIFF**](Samples/North%20Dock.TIFF)"
    assert owner_guide.guide(samples=tmp_path) == expected
