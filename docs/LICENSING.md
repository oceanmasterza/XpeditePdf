# Licence and distribution gates

Original XpeditePdf code is available under [GNU AGPL v3](../LICENSE). The following notes track dependencies and obligations for future binary distributions. This source preview does not include packaged applications or language models.

* [Artifex](https://artifex.com/licensing) and installed PyMuPDF 1.28.2 metadata offer AGPL v3. Use only the open build. Audit MuPDF bundled third-party fonts, codecs, notices and corresponding sources against the precise binary before release.
* [Qt LGPL obligations](https://www.qt.io/development/open-source-lgpl-obligations). PySide6 Essentials, Shiboken and Qt 6.11.3, dynamically loaded, preserve user replacement and reverse engineering for debugging changes. Supply notices and corresponding sources. Exclude GPL-only plugins unless separately cleared. Verify actual packaged plugin list.
* CPython under PSF terms. PyInstaller is a build tool with [bootloader exception](https://pyinstaller.org/en/stable/license.html). Retain licence files. Test-only ReportLab, pypdfium2, pytest and Poppler are outside the runtime. Check for accidental collection and include the MS runtime prerequisites in packaging review.
* From the large-output check after 78c3c3a, [pypdf 7.4.2](https://pypi.org/project/pypdf/7.4.2/) becomes a runtime dependency. On 29 December 2026 we inspected the installed BSD-3-Clause licence and metadata. The wheel declares no mandatory dependencies. Preserve its copyright, conditions and disclaimer in both source and binary distributions. No endorsement by contributors. The packaging task copies the installed notice into notices/pypdf and records pypdf in sbom.cdx.json. Verify inclusion in both builds. No optional pypdf extras are specified.
* [python-pptx 1.0.2](https://python-pptx.readthedocs.io/en/latest/) supplies OOXML objects and the default presentation template. XpeditePdf removes sample properties, thumbnail and printer preferences from exported packages. Review default theme and template redistribution and font embedding before distribution. Verified the following wheel SHA-256 values and compared 114, 177 and 4 files respectively in both project environments, excluding rewritten RECORD files.
  * python-pptx 1.0.2, 160838e0b8565a8b1f67947675886e9fea18aa5e795db7ae531606d68e785cba
  * lxml 6.2.1, 312dcab1b25318de631490c7ba849bf4fcaa93715a3f79ac1ef05c4f2835a368
  * typing_extensions 4.16.0, 481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8
* SVG import and export checks use [svg2pdf-py 1.1.0](https://pypi.org/project/svg2pdf-py/1.1.0/). The Windows x64 wheel SHA-256 matched the publisher digest 8c9052bd9d87a41f7ed2360e83a323b14219f08ef83dcf252f551f65da74e050. Both local environments matched the wheel except pip's rewritten RECORD. Its MIT notice and 101-component CycloneDX file are included in the packaging inputs. The inventory lists svg2pdf 0.13.0, usvg and resvg 0.45.1. Native dependency notices and system font embedding permissions require review before distribution.
* Markdown creation uses [Mistune 3.4.0](https://pypi.org/project/mistune/3.4.0/) with the table plugin. On 29 December the wheel SHA-256 matched the publisher digest d03cec4c8620f21517a996d82d14f3b59c30d79bda2cc6c56bd32b839f18ce6b. Compared both project installations with the wheel, excluding pip's rewritten RECORD. The build copies the installed licence to notices/mistune/LICENSE and records the component in the SBOM. Check both in packaged output.
* In source after 9838c2a, [XlsxWriter 3.3.7](https://pypi.org/project/xlsxwriter/3.3.7/) is a runtime dependency for reviewed spreadsheet export. The local Python wheel matched the publisher SHA-256 84de3a3305e003b4d5a8dfaa48af9b62dc0f3c8a216bda967d032e9e6ec738ae on 29 December 2026. Checked the installed [BSD two-clause licence](https://github.com/jmcnamara/XlsxWriter/blob/main/LICENSE.txt). Retain the copyright, conditions and disclaimer with source redistributions and accompanying binary materials. Packaging copies licenses/LICENSE.txt to notices/xlsxwriter and records the version in the SBOM. Check both artifacts in the next package. No other runtime dependency added for XLSX. openpyxl and python-calamine are in an isolated experiment only.
* Review recognition binaries, language data and translation model terms separately. No model or codec presumed redistributable solely from engine licensing. Local development artefacts only until notices, SBOM, source availability and transitive audit are complete.


## Current local inventory

* The installed PySide6 Essentials and Shiboken 6.11.3 wheel metadata offer LGPL-3.0-only, GPL-2.0-only or GPL-3.0-only. Use LGPL v3. The wheel dist-info licence directory only contained a commercial reference so the repo and engineering package also carry GNU GPL and LGPL v3 texts. Check module-specific third-party notices, Qt source correspondence and dynamic replacement before distribution.
* [Lucide](https://github.com/lucide-icons/lucide/tree/89204a69c8cfa63369fdf300cd89540144ec69be) SVGs from the pinned revision use ISC and include Feather-derived MIT icons. The complete notice lives in apps/icons/LICENSE and ships with the icons. The sticky-note, presentation, monitor, circle-off and contrast icons also come from this revision. Colours are applied in memory. Pillow 13.0.0 handles image decoding and TIFF encoding. Source after efe8fcc also uses libwebp 1.6.0 in that same wheel for static WebP import and export. Confirmed notices/Pillow/LICENSE line 1409 in efe8fcc and the native _webp extension in the private payload. The WebP version check joins the codec list in the build record. The pinned Windows wheel reports libtiff 4.7.2, zlib-ng 2.3.3 and libjpeg-turbo 3.2.0. The portable build records these versions in the SBOM. The wheel's combined licence under notices/Pillow/LICENSE includes the TIFF 4.7.2 copyright and terms. No separate codec package is added.
* See [OCR](OCR.md), [translation](LANGUAGES.md) and [installer](INSTALLER.md) for component provenance, exact packs and unresolved obligations. The optional translation install script downloads directly from publishers with pinned digests. Its dependencies and weights are excluded from the suite binary package.
* Local portable builds generate a partial CycloneDX 1.5 inventory, a full file SHA-256 manifest and separate OCR manifest. Verify codecs, Qt plugins, fonts, OpenSSL, C runtime and all transitive native dependencies individually before external release. Test-only and build dependencies are pinned in requirements-dev.txt.
## Windows native inputs for 75342d6

29 December 2026. [Audit tool](../tools/native_origins.py) added after the build. The first run read the trusted local PyInstaller COLLECT record and compared every portable executable, DLL and PYD against the recorded build inputs. Wheel members must also match the recorded SHA-256 in the installed wheel metadata. CPython files match the installed base runtime. Reader and Editor match their intermediate binaries. The three OCR binaries matched their own manifest and named archive members of the pinned NuGet package. A second build with a separate virtual environment produced identical origin records. The two reports are local at build/preview-75342d6/native-origins.json and build/repro-75342d6/native-origins.json. The packaged archive itself is unchanged.

| Provider of deployed bytes | Files | Bytes |
|---|---:|---:|
| PySide6 Essentials 6.11.3 | 39 | 69,958,536 |
| PyMuPDF 1.28.2 | 3 | 39,549,952 |
| CPython 3.13.6 distribution | 22 | 14,662,800 |
| Pillow 13.0.0 | 5 | 11,258,880 |
| PyInstaller 6.22.3 outputs | 2 | 11,041,521 |
| TesseractOCR 5.5.11 archive | 3 | 8,496,640 |
| Shiboken6 6.11.3 | 5 | 1,134,104 |

The provider identifies where a binary came from. It cannot determine all embedded components or evidence redistribution rights. For example, there are 20 Qt plugins and a 20,639,544-byte opengl32sw.dll. Check their actual use, source and notices. The Windows version resource identifies Microsoft runtime files 14.42.34438.0 at the top of _internal and 14.44.35211.0 under both PySide6 and shiboken6. The files with the same name at those locations have different digests. Check the loaded copies and redistribution terms before changing or removing them. The CPython files also include OpenSSL 3.0.16 as reported by the Windows version resources, and libffi-8.dll. These records cover portable native files only. They exclude the installer, system libraries, embedded static code and optional translation assets. Continue the component-by-component source and notice audit before distribution.

Run in a trusted build checkout. Use the matching interpreter from each build and the original cached NuGet package verified against tools/ocr/runtime.lock.json. The tool accepts a --ocr-package path for a different cache. Output files must be new. Use --compare to require matching evidence.

~~~powershell
.venv/Scripts/python -m tools.native_origins build/preview-75342d6 --out build/first.json
build/repro-d782637/.venv/Scripts/python -m tools.native_origins build/repro-75342d6 --out build/second.json --compare build/first.json
~~~

Seven [inventory checks](../tests/test_native_origins.py) passed locally. Windows CI now requests ZIP verification and the native-input report. No hosted run observed.
## Private PDF stream component

29 December 2026. The project-owned core/pdfstage.cpp follows the project's AGPL-3.0-only terms and links dynamically to the exact MuPDF runtime inside the pinned [PyMuPDF 1.28.2 wheel](https://pypi.org/project/pymupdf/1.28.2/#files). The Windows x64 wheel SHA-256 recorded from PyPI was ebd244918798502d7b4504c90410d1711a4d7675a32584ca30f1bab419ecbffe. The adapter reuses its installed header set, import library and DLL. A second engine is unnecessary. Retain the source, build recipe, pinned dependencies, required notices and corresponding source for covered components. The public distribution review remains outstanding.

The C++17 /MD build uses MSVC 14.44.35207 and Windows SDK 10.0.26100.0. The compiler and SDK are build requirements. The permitted adapter import set comprises mupdfcpp64.dll, kernel32, VCRUNTIME140, VCRUNTIME140_1 and the Universal CRT runtime and heap APIs. Include the additional project-built DLL in both the portable SBOM and the native audit. Check deployment of the C++ runtime, including MSVCP140, on clean hosts. Two initial compiles in separate roots and Python environments produced SHA-256 a13ae0109bcabe6ebe00a2c3f9c6f54f3a1cbd625674c3a2d15d051ae4df029b. Review and repeat the compiler, header, library, DLL digest, export and ABI checks at any upgrade.
## Table recognition

29 December 2026. The pinned PyMuPDF table module includes portions of [pdfplumber](https://github.com/jsvine/pdfplumber/blob/stable/LICENSE.txt). The [MIT notice](../packaging/pdfplumber.txt) is in pymupdf/table.py, outside the wheel's dist-info directory. Builds through 46f6017 lack this separate notice. Remain private. Future portable builds compare the notice with the installed module and include it under notices. The DOCX experiments used pdf2docx, python-docx and lxml only in disposable evaluation environments. Their dependencies and template assets are absent from the product.
## Windows speech adapter

29 December 2026. core/pdfspeech.cpp is project source. MSVC 14.44.35207 and Windows SDK 10.0.26100.0 build the pinned x64 ABI 2 adapter. SHA-256 5c906395734489d4e748536a212d525228db0f4b26944fead0bde580997a4fb2. The packaging script records it in the SBOM and the native origin audit checks source and binary. Only system APIs and existing MSVC and Universal CRT components are allowed at import. No SDK files, voices, language packs or speech data are included by this adapter. The owner supplies Windows. Review [Microsoft redistribution terms](https://learn.microsoft.com/en-us/visualstudio/releases/2022/redistribution) with the outstanding runtime audit before distribution. The volume-2 SVG comes from the existing pinned Lucide collection with its included notice.
After 5690693 the same project-owned Windows adapter adds stream_open_source and stream_status for [initial reading](SEARCH_DEVICE.md#initial-file-cursor). ABI 0x02011C02 remains pinned to MuPDF 1.28.2. Both independent builds in build/cursor-fc5re34z and build/cursor-a6v_pff5 matched SHA-256 4da75bf5fe54f96cc48688d867acc068b6732acb0928ad00740f48e7185aab86 using the existing toolchain, imports and header pins. No new redistribution dependency. Fault injection and counters remain test-only.

## EPUB validation tooling

30 December 2026. [EPUBCheck 5.4.0](https://github.com/w3c/epubcheck/releases/tag/v5.4.0) is used only on locally generated benchmark fixtures. The official release ZIP matched the release API SHA-256 `33350c61038e71dfb3d45a76aed04bf5481e6d5500cb780f6e98db8bbd15a28c`. The extracted distribution retains LICENSE.txt, THIRD-PARTY.txt and licenses. The tool, its supporting libraries and the local Java runtime are excluded from the suite. Reassess redistribution before any change to that boundary. No new application dependency.

## XpeditePdf native file inventory

In source after 8f0981a the CycloneDX file lists each bundled EXE, DLL and PYD with a relative path identifier and SHA-256. That includes the OpenSSL, libffi and Visual C++ runtime binaries when present. The build revision is specific to the three application entry points and the two project adapters. Cross-check the separate origins report for providers. Binary hashes do not identify every statically linked dependency or establish permission to redistribute. The optional translation kit has its own inventory. Keep both private pending review.

## Wheel notice reconciliation

Use the interpreter that built the bundle to run `python -B -m tools.notice_inventory dist/b1df7ab/XpeditePdf`. On 30 December 2026 both build environments generated matching evidence for all 12 PyPI entries. Ten wheels supplied 12 notice or inventory files with matching SHA-256 values from their installed RECORDs. Six standalone texts matched the local project or CPython installation. See build/notices-b1df7ab.json and build/notices-repro-b1df7ab.json. Later checkpoints compare notices.log from both trees.

PySide6_Essentials and shiboken6 listed only LicenseRef-Qt-Commercial.txt. The report lists those two exclusions explicitly. The bundled GPL and LGPL texts do not close the Qt review. Identify applicable open-source notices, corresponding sources and third-party plugin obligations for the exact payload before distribution. This check also leaves static libraries, the installer and optional language pack for separate review.
