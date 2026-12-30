# XpeditePdf

**A free, open-source PDF reader and editor for Windows x64.** Search a long manual, mark a passage and switch to editing without reopening the document. Work stays on your computer.

[Project page](https://oceanmasterza.github.io/XpeditePdf/) · [User guide](https://oceanmasterza.github.io/XpeditePdf/HELP.html) · [Roadmap](docs/ROADMAP.md) · [Licence](LICENSE)

> **In development.** This repository is a source preview. Use trusted test documents and keep your originals. There is no supported public Windows installer yet.

## What you can try

| Reader | Editor |
| --- | --- |
| Tabs, continuous scrolling and full-text search | Replace supported text and images with a preview |
| Bookmarks, internal links and per-tab Back and Forward | Rotate, reorder, split and combine pages |
| Text selection, highlights and comments | Recognise scanned text locally and review OCR results |
| Find commands with Ctrl+K | Save a new copy, export selected content and undo edits |

Both applications share a document engine. Optional English–Spanish translation runs locally with a separate language pack. [Batch tools](docs/BATCH.md) support repeatable jobs. Review output for layout, reading order and recognition errors.

## What still needs work

Startup time and idle memory exceed the design targets. Complex text layouts, form support and conversion fidelity are still evolving. Do not rely on the preview for permanent redaction, signature trust or standards compliance. See [known issues](docs/KNOWN_ISSUES.md) and [security boundaries](docs/SECURITY.md).

## Build from PowerShell

Developed on Windows 11 x64 with CPython 3.13.6, Git and a current x64 Visual C++ runtime. Run in the repository root. Install Visual Studio 2022 with MSVC x64 14.44.35207 and Windows SDK 10.0.26100.0 to build the [PDF extraction component](docs/EXPORT_SAFETY.md). Both applications use the same DLL. The Python environment and downloaded development dependencies are project-local.

```powershell
py -3.13 -m venv .venv
.venv/Scripts/python -m pip install --only-binary=:all: -r requirements-dev.txt
.venv/Scripts/python tools/ocr/fetch.py
.venv/Scripts/python -m tools.build_stage
.venv/Scripts/python -m tools.build_speech
powershell -NoProfile -File tools/translation/Install.ps1 -Destination .deps/translation/v1
.venv/Scripts/python tools/examples.py
.venv/Scripts/python -m benchmarks.photos
.venv/Scripts/python -m tools.owner_samples dist/XpeditePdf-samples.zip
.venv/Scripts/python -m apps.reader.main "build/examples/Library report.pdf"
.venv/Scripts/python -m apps.editor.main
```

Translation setup is optional. Skip that step for a base build. Reuse an existing verified pack instead of running its installer again. The scripts use network access to fetch dependencies only. The desktop apps run locally. Model setup for **packaged** executables is separate and described in [the language guide](docs/LANGUAGES.md).


## Check your build

Run the following in the project root. The source test runner uses offscreen Qt. The last two steps build and check a portable Windows directory.

```powershell
.venv/Scripts/python -m tools.background_checks
.venv/Scripts/python packaging/portable.py
.venv/Scripts/python tools/verify_bundle.py
```

## Contribute

Contributions are welcome. Start with a small example from [the feature tracker](docs/PRODUCT_REQUIREMENTS.md) or [open an issue](https://github.com/oceanmasterza/XpeditePdf/issues). Include Windows version, display scale, reproduction steps and the expected result. Use synthetic PDFs. Keep personal files, access details and recovery data out of public reports. Include a regression test with changes to document handling.

## Licence

Original suite code is licensed under [AGPL-3.0-only](LICENSE). External libraries, tools, fonts and optional models have their own terms. Read [third-party obligations](docs/LICENSING.md) before assembling a distribution.
