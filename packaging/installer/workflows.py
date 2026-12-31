"""Run Windows owner workflows, including on the isolated test desktop."""

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from smoke import DIST, ROOT, WORK, digest, inventory, silent, smoke, uninstall


def workflows(
    bundle,
    label,
    dense,
    translate,
    *,
    samples=None,
    reference=None,
    review_only=False,
    comment_review=False,
    page_links=False,
    offline_help=False,
    batch_review=False,
    resume_review=False,
    flow_review=False,
    structured=False,
    positions=False,
    csv_import=False,
    xml=False,
    plain_import=False,
    markdown=False,
    running_text=False,
    edit_history=False,
    saved_versions=False,
    compare_version=False,
    form_handoff=False,
    toolbar_layout=False,
    assembly=False,
    organise=False,
    svg=False,
    pptx=False,
    odp=False,
    opendocument=False,
    books=False,
):
    cases = [
        ("tabs", "--tabs"),
        ("blank", "--create"),
        ("postcards", "--postcards"),
        ("scans", "--scans"),
        ("text", "--text"),
        ("images", "--images"),
        ("ocr",),
        ("find-pages", "--find-pages"),
        ("bookmarks", "--bookmarks"),
        ("print preview", "--preview"),
    ]
    if dense:
        cases.insert(0, ("dense", "--dense", str(dense)))
    if flow_review:
        cases.insert(0, ("batch workflows", "--batch-flow", "--cli-reuse"))
    if positions:
        cases.insert(0, ("word transcript", "--transcript"))
    if csv_import:
        cases.insert(0, ("CSV creation", "--csv-import"))
    if xml:
        cases.insert(0, ("XML transcript", "--xml-transcript"))
    if plain_import:
        cases.insert(0, ("plain text creation", "--plain-import"))
    if markdown:
        cases.insert(0, ("Markdown creation and export", "--markdown"))
    if svg:
        cases.insert(0, ("SVG creation and export", "--svg"))
    if pptx:
        cases.insert(0, ("PowerPoint creation and export", "--pptx"))
    if odp:
        cases.insert(0, ("OpenDocument slides creation and export", "--odp"))
    if opendocument:
        cases.insert(0, ("OpenDocument text creation and export", "--odt"))
        cases.insert(0, ("OpenDocument sheet creation and export", "--ods"))
    if books:
        cases.insert(0, ("EPUB creation and export", "--epub"))
        cases.insert(0, ("Static HTML creation and export", "--html"))
    if translate:
        cases.append(("translate", "--translate", "--quantities"))
    if review_only:
        cases.clear()
    if samples:
        cases.append(("tiled scans", "--tiled-scans", "--samples", str(samples)))
    total = len(cases)
    if offline_help:
        print(f"Testing {label} / offline help", flush=True)
        args = ["--bundle", str(bundle)]
        if reference:
            args.extend(["--installed-reference", str(reference)])
        subprocess.run(
            [sys.executable, "-m", "tests.frozen_help", *args],
            check=True,
            timeout=120,
            cwd=ROOT,
        )
        total += 2
    if page_links:
        print(f"Testing {label} / internal links and reading history", flush=True)
        subprocess.run(
            [
                sys.executable,
                "-m",
                "tests.frozen_commands",
                "--bundle",
                str(bundle),
                "--page-links",
                *(["--installed-reference", str(reference)] if reference else []),
            ],
            cwd=ROOT,
            check=True,
            timeout=250,
        )
        total += 1
    if organise and not review_only:
        print(f"Testing {label} / organise and resize", flush=True)
        subprocess.run(
            [
                sys.executable,
                "-m",
                "tests.frozen_assembly",
                "--organise",
                "--bundle",
                str(bundle),
                *(["--installed-reference", str(reference)] if reference else []),
            ],
            cwd=ROOT,
            check=True,
            timeout=150,
        )
        total += 1
    if assembly and not review_only:
        print(f"Testing {label} / selected insertion and split", flush=True)
        subprocess.run(
            [
                sys.executable,
                "-m",
                "tests.frozen_assembly",
                "--bundle",
                str(bundle),
                *(["--installed-reference", str(reference)] if reference else []),
            ],
            cwd=ROOT,
            check=True,
            timeout=250,
        )
        total += 1
    if form_handoff and not review_only:
        print(f"Testing {label} / form draft handoff", flush=True)
        subprocess.run(
            [
                sys.executable,
                "-m",
                "tests.frozen_checkboxes",
                "--bundle",
                str(bundle),
                "--radio",
                "--dropdown",
                "--text",
                "--handoff",
            ],
            cwd=ROOT,
            check=True,
            timeout=185 if toolbar_layout else 145,
            env=dict(
                os.environ,
                ASTRA_TOOLBAR_LAYOUT="1" if toolbar_layout else "0",
                ASTRA_FORM_REFERENCE=str(reference) if reference else "",
            ),
        )
        total += 1
    if running_text and not review_only:
        print(f"Testing {label} / running text", flush=True)
        subprocess.run(
            [sys.executable, "-m", "tests.frozen_number_pages", "--bundle", str(bundle)],
            cwd=ROOT,
            check=True,
            timeout=235 if saved_versions else 150,
            env=dict(
                os.environ,
                ASTRA_RUNNING_TEXT="1",
                ASTRA_COMPARE_VERSION="1" if compare_version else "0",
                ASTRA_SAVED_VERSIONS="1" if saved_versions else "0",
                ASTRA_EDIT_HISTORY="1" if edit_history else "0",
                ASTRA_NUMBERING_REFERENCE=str(reference) if reference else "",
            ),
        )
        total += 1
    for name, *options in cases:
        print(f"Testing {label} / {name}", flush=True)
        subprocess.run(
            [sys.executable, "-m", "tests.frozen_ocr", str(bundle), *options],
            check=True,
            timeout=180 if name == "dense" else 110,
            cwd=ROOT,
        )
    if batch_review or (not review_only and (bundle / "Batch.exe").is_file()):
        print(f"Testing {label} / batch exports", flush=True)
        options = ["--mixed"] if batch_review else []
        if resume_review:
            options.extend(["--compress", "--resume"])
        subprocess.run(
            [sys.executable, "-m", "tests.frozen_batch", str(bundle), *options],
            check=True,
            timeout=180,
            cwd=ROOT,
        )
        total += 1
        checks = [("frozen_pause", [])] if batch_review else []
        if resume_review:
            checks.append(("frozen_resume", ["--ocr"]))
        if flow_review:
            flags = ["--positions"] if positions else ["--structured"] if structured else []
            checks.append(("frozen_flow", ["--xml"] if xml else flags))
        for module, extra in checks:
            print(f"Testing {label} / {module}", flush=True)
            subprocess.run(
                [sys.executable, "-m", f"tests.{module}", str(bundle), *extra],
                check=True,
                timeout=200,
                cwd=ROOT,
            )
            total += 1
    if samples:
        for app in ("Reader", "Editor"):
            print(f"Testing {label} / {app} bridge review", flush=True)
            args = ["--bundle", str(bundle), "--samples", str(samples)]
            if comment_review:
                args.append("--comments-json")
            if reference:
                args.extend(["--installed-reference", str(reference)])
            if app == "Editor":
                args.append("--editor")
            subprocess.run(
                [sys.executable, "-m", "tests.frozen_bridge", *args],
                check=True,
                timeout=150,
                cwd=ROOT,
            )
            total += 1
    print(f"Verified {total} workflows on {label}.", flush=True)


def main():
    if not __debug__:
        raise RuntimeError("Enable Python assertions before running release checks.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", help="Test dist/REVISION including all bridge workflows")
    parser.add_argument(
        "--structured", action="store_true", help="Require page JSON in workflow checks."
    )
    parser.add_argument(
        "--flow-review",
        action="store_true",
        help="Check Editor rules and CLI reuse on an isolated desktop",
    )
    parser.add_argument(
        "--resume-review", action="store_true", help="Include compression and restart trials"
    )
    parser.add_argument(
        "--batch-review", action="store_true", help="Require mixed OCR review and pause controls"
    )
    parser.add_argument(
        "--page-links",
        action="store_true",
        help="Exercise page links, Back and Forward before command palette editing.",
    )
    parser.add_argument(
        "--comment-review",
        action="store_true",
        help="Check filtered JSON in both apps",
    )
    parser.add_argument(
        "--review-only", action="store_true", help="Limit workflows to bridge samples"
    )
    parser.add_argument("--dense", type=Path, help="Also check the 10.55 GiB synthetic dossier.")
    parser.add_argument(
        "--translate", action="store_true", help="Also check HTML export with the optional pack."
    )
    parser.add_argument(
        "--positions",
        action="store_true",
        help="Include JSON transcript creation and word geometry checks.",
    )
    parser.add_argument(
        "--csv-import", action="store_true", help="Include CSV source creation and grid checks."
    )
    parser.add_argument(
        "--xml", action="store_true", help="Include XML import, export and geometry checks."
    )
    parser.add_argument(
        "--plain-import", action="store_true", help="Include UTF-8 creation and re-export."
    )
    parser.add_argument(
        "--markdown", action="store_true", help="Include Markdown creation and export in Editor."
    )
    parser.add_argument(
        "--running-text", action="store_true", help="Check removable headers and watermarks."
    )
    parser.add_argument(
        "--edit-history", action="store_true", help="Restore the original and latest history steps."
    )
    parser.add_argument(
        "--saved-versions",
        action="store_true",
        help="Keep and restore edits in a second Editor process.",
    )
    parser.add_argument(
        "--compare-version",
        action="store_true",
        help="Compare the original against a saved version before restoring.",
    )
    parser.add_argument(
        "--form-handoff",
        action="store_true",
        help="Check four temporary choices across Reader and Editor before saving.",
    )
    parser.add_argument(
        "--toolbar-layout",
        action="store_true",
        help="Move a shared toolbar command with an unsaved draft and verify the stored layout.",
    )
    parser.add_argument(
        "--assembly",
        action="store_true",
        help="Insert a selected page, split at two boundaries and compare all outputs.",
    )
    parser.add_argument("--organise", action="store_true", help="Move and resize a page in Editor.")
    parser.add_argument(
        "--odp", action="store_true", help="Verify OpenDocument slides in packaged Editor."
    )
    parser.add_argument("--pptx", action="store_true", help="Verify PowerPoint in packaged Editor.")
    parser.add_argument("--svg", action="store_true", help="Verify SVG in packaged Editor.")
    parser.add_argument(
        "--opendocument", action="store_true", help="Exercise ODS, ODT and ODP in packaged Editor."
    )
    parser.add_argument(
        "--books", action="store_true", help="Add EPUB and HTML round trips to --opendocument."
    )
    parser.add_argument("--offline-help", action="store_true", help="Check F1 in both apps.")
    args = parser.parse_args()
    if args.offline_help and (not args.checkpoint or args.review_only):
        parser.error("--offline-help requires a full checkpoint run")
    if args.books:
        args.opendocument = True
    if args.opendocument:
        args.odp = True
    if args.odp:
        args.pptx = True
    if args.pptx:
        args.svg = True
    if args.svg:
        args.organise = True
    if args.organise:
        args.assembly = True
    if args.assembly:
        args.toolbar_layout = True
    if args.toolbar_layout:
        args.form_handoff = True
    if args.form_handoff:
        args.compare_version = True
    if args.compare_version:
        args.saved_versions = True
    if args.saved_versions:
        args.edit_history = True
    if args.edit_history:
        args.running_text = True
    if args.running_text:
        args.markdown = True
    if args.markdown:
        args.plain_import = True
    if args.plain_import:
        args.xml = True
    if args.xml:
        args.csv_import = True
    if args.csv_import:
        args.positions = True
    if args.positions:
        args.structured = True
    if args.structured:
        args.flow_review = True
    if args.flow_review:
        if not os.getenv("ASTRA_CHECK_DESKTOP"):
            parser.error("Use tests.private_desktop --workflows with --flow-review.")
        sys.path.insert(0, str(ROOT))
        from tests.private_desktop import verify_runner

        verify_runner()
        args.resume_review = True
    if args.resume_review:
        args.batch_review = True
    if args.batch_review and (not args.checkpoint or args.review_only):
        parser.error("--batch-review requires --checkpoint and excludes --review-only")
    if args.page_links and not args.checkpoint:
        parser.error("--page-links requires --checkpoint")
    if args.comment_review and not args.checkpoint:
        parser.error("--comment-review requires --checkpoint")
    dense = args.dense.resolve(strict=True) if args.dense else None
    if args.review_only and (not args.checkpoint or args.dense or args.translate):
        parser.error("--review-only requires --checkpoint and excludes --dense and --translate")
    release = DIST
    options = {}
    if args.checkpoint:
        if not re.fullmatch("[0-9a-f]{7,40}", args.checkpoint):
            parser.error("Expected a checkpoint revision")
        sys.path.insert(0, str(ROOT))
        from tools.local_kit import _release

        release = DIST / args.checkpoint
        portable, samples = _release(release, args.checkpoint)
        options = dict(
            samples=samples,
            review_only=args.review_only,
            comment_review=args.comment_review,
            page_links=args.page_links,
            offline_help=args.offline_help,
            batch_review=args.batch_review,
            resume_review=args.resume_review,
            flow_review=args.flow_review,
            structured=args.structured,
            positions=args.positions,
            csv_import=args.csv_import,
            xml=args.xml,
            plain_import=args.plain_import,
            markdown=args.markdown,
            running_text=args.running_text,
            edit_history=args.edit_history,
            saved_versions=args.saved_versions,
            compare_version=args.compare_version,
            form_handoff=args.form_handoff,
            toolbar_layout=args.toolbar_layout,
            assembly=args.assembly,
            organise=args.organise,
            svg=args.svg,
            pptx=args.pptx,
            odp=args.odp,
            opendocument=args.opendocument,
            books=args.books,
        )
    else:
        portable = release / "XpeditePdf"
    installer = release / f"{portable.name}-Setup.exe"
    expected = inventory(portable)[0]
    WORK.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        root = Path(tmp)
        smoke(root, installer, expected, launch=True)
        workflows(portable, "portable", dense, args.translate, **options)
        target = root / "Test installé"
        assert silent(installer, target) == 0
        try:
            assert b"Registered=0" in (target / f".{portable.name.lower()}.ini").read_bytes()
            for name, sha in expected.items():
                assert digest(target / name) == sha, name
            workflows(target, "installed", dense, args.translate, reference=portable, **options)
        finally:
            uninstall(target)
            assert not target.exists()
    print("Verified clean removal of the test installation.", flush=True)


if __name__ == "__main__":
    main()
