"""Adapt links in the owner's guide to the layout of each private archive."""

import os
import re
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
DOC = re.compile(r"\[([^]\n]+)\]\(([A-Z0-9_]+\.md)(#[\w-]+)?\)")
SAMPLE = re.compile(r"\*\*([^*/\n]+\.(?:pdf|png|tiff?|jpg|webp))\*\*", re.IGNORECASE)
LOCAL = re.compile(r"\[([^]\n]+)\]\((?![\w+.-]+:|//)([^)\n]+)\)")


def _anchors(text):
    headings = re.findall(r"^#{1,6} (.+)$", text, re.MULTILINE)
    return {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}


def _notice(name, text, anchors):
    """Keep bundle links live and identify references available only in the project."""

    def rewrite(match):
        label, target = match.groups()
        file, _, fragment = target.partition("#")
        page = file or name
        if page not in anchors:
            path = target[3:] if target.startswith("../") else "docs/" + target
            return f"{label} (project file `{path}`)"
        if fragment and fragment not in anchors[page]:
            raise ValueError(f"Missing heading in {name} link to {target}")
        if file == "OWNER_TESTS.md":
            return f"[{label}](../START-HERE.md{target[len(file) :]})"
        return match[0]

    return LOCAL.sub(rewrite, text)


def stage_documents(notices):
    """Copy only the approved documentation into the application bundle."""
    names = (
        "LICENSING",
        "OCR",
        "BATCH",
        "LANGUAGES",
        "KNOWN_ISSUES",
        "RECOVERY",
        "WORKER_EXIT",
        "SAVE_COPY",
        "EXPORT_SAFETY",
        "PRINT_PREVIEW",
        "SECURITY",
        "SPLIT",
        "OUTLINE",
        "IMAGE_CHOICE",
        "TEXT_CHOICE",
        "REFLOW",
        "MARKS",
        "PAGE_NUMBERS",
        "COMPARE",
        "DESKEW",
        "COMPRESSION",
        "REPAIR",
        "ATTACHMENTS",
        "WEBP",
        "SVG",
        "POWERPOINT",
        "ODS",
        "ODT",
        "ODP",
        "EPUB",
        "HTML",
        "FORMS",
        "READ_ALOUD",
        "CREATE_CHOICE",
        "TIFF_CHOICE",
        "WORD",
        "TABLES",
        "FIND_PAGES",
        "TABS",
        "OCR_RANGE_RESULTS",
    )
    documents = [ROOT / "docs" / (name + ".md") for name in names]
    schema = ROOT / "docs/astra-words-v1.xsd"
    help_page = ROOT / "docs/HELP.html"
    for path in (
        notices / schema.name,
        notices.parent / help_page.name,
        notices.parent / "START-HERE.md",
        notices.parent / "files.sha256.json",
        *(notices / doc.name for doc in documents),
    ):
        if os.path.lexists(path):
            raise FileExistsError(path)
    sources = {doc.name: doc.read_text(encoding="utf8") for doc in documents}
    # Normalize checkout line endings so the two bundles have identical help bytes.
    html = help_page.read_text(encoding="utf8")
    if not html.strip():
        raise ValueError("Offline help is empty.")
    anchors = {name: _anchors(text) for name, text in sources.items()}
    anchors["OWNER_TESTS.md"] = _anchors((ROOT / "docs/OWNER_TESTS.md").read_text(encoding="utf8"))
    anchors[schema.name] = set()
    with (notices / schema.name).open("xb") as stream:
        stream.write(schema.read_bytes())
    staged = {name: _notice(name, text, anchors) for name, text in sources.items()}
    with (notices.parent / help_page.name).open("x", encoding="utf8", newline="\n") as target:
        target.write(html)
    for name, text in staged.items():
        with (notices / name).open("x", encoding="utf8", newline="\n") as target:
            target.write(text)


def guide(*, notices=None, samples=None):
    """The app has notices, while the separate sample archive only has examples."""
    if (notices is None) == (samples is None):
        raise ValueError("Choose one guide layout.")
    source = (ROOT / "docs/OWNER_TESTS.md").read_text(encoding="utf8")

    def document(match):
        label, name, anchor = match.groups()
        if notices is None:
            return f"{label} (see `notices/{name}` in the application folder)"
        if not (notices / name).is_file():
            raise FileNotFoundError(name)
        return f"[{label}](notices/{name}{anchor or ''})"

    def example(match):
        name = match[1]
        if not (samples / name).is_file():
            raise FileNotFoundError(name)
        return f"[{match[0]}](Samples/{quote(name, safe='')})"

    text = DOC.sub(document, source)
    return SAMPLE.sub(example, text) if samples is not None else text


if __name__ == "__main__":
    app = ROOT / "dist/XpeditePdf"
    stage_documents(app / "notices")
    with (app / "START-HERE.md").open("x", encoding="utf8", newline="\n") as output:
        output.write(guide(notices=app / "notices"))
