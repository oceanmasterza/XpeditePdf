# XpeditePdf private Windows installer

XpeditePdf has its own setup location, Start menu folder and uninstaller. Previous engineering installations use their own uninstallers. The application profile retains its previous location so that local preferences, versions and recovery records remain available. Close earlier versions before opening the same document.

Use a Windows x64 development environment and start in the repository root. Run these after the portable build succeeds.

```powershell
.venv/Scripts/python packaging/installer/smoke.py
.venv/Scripts/python packaging/installer/build.py
.venv/Scripts/python packaging/installer/smoke.py --suite --launch
```

The builder compares every file under `dist/XpeditePdf` with `files.sha256.json`, requires Reader.exe, Editor.exe and LICENSE and rejects unexpected payloads or links. The output is `dist/XpeditePdf-Setup.exe`. Check its printed SHA-256 against the exact local build before transfer. It is unsigned. Do not publish this engineering build. See [licensing](LICENSING.md) and [OCR runtime dependencies](OCR.md).

## Installation

Open the setup program and choose a new folder. The default is `%LOCALAPPDATA%\Programs\XpeditePdf`. Setup runs as the current user and refuses existing destinations. It stages files beside the destination, checks their SHA-256 values and renames the staged directory into place. Interactive setup is designed to create two Start menu shortcuts in **XpeditePdf (engineering)** and one uninstall entry for that user. It does not set the default PDF handler. Quit both applications before uninstalling through Windows Settings or the installed `Uninstall.exe`.

In-place upgrades are not supported. Uninstall the old version before replacing it. Uninstall checks the installation marker and its own digest, checks the known application directories for links and restricts removal to names compiled into the uninstaller. It checks file digests and preserves changed and unknown payload files. It only removes empty directories. If something remains, review the contents before deciding what to keep. A locked file can leave an incomplete uninstall. Close running applications and repeat uninstallation. Keep user documents outside the application folder.

The unattended test path uses `/S`, skips Start menu and registry setup and requires an explicit non-default destination. NSIS requires the absolute `/D=` argument last, **unquoted even with spaces**. Use the smoke script to construct this invocation. The first dummy fixture run revealed that normal argument quoting made NSIS ignore the destination and write the six fixture files to the default application folder. Their hashes and unregistered marker were verified, the dummy uninstaller removed them and the absence of the folder was checked. The silent installer now aborts if the override is ignored or missing. No user shortcuts or registration were created by this test.

## Reproduced on 28 December 2026

On the Windows 11 x64 development machine, the dummy installer passed byte comparison, Unicode folder and filename handling, zero-length file handling, refusal of an occupied destination, preservation of a modified licence file and unrelated user file on uninstall, and clean uninstall of a second installation. The smoke tests use temporary folders in `.deps/installer`.

The interim application build labelled 2b56f2b included working-tree changes. The 79,346,305 byte private installer had SHA-256 `ce78407ea2a888a9ebed1ad204afb751685ffbe7975a5c536cefb05ebd289ea7`. All 298 installed payload digests matched. Both executables launched, rendered the generated three-page PDF and exited successfully in the [packaged checks](FROZEN.md). The first install preserved changed and unknown files on removal. The second uninstalled cleanly. One warm-up and one measured launch per app are smoke checks, inadequate for comparative timing. Report and client captures are under `build/frozen/smoke-vgyk0qa7`. The settled Reader capture still showed the interim blank page entry and clipped thumbnails. Subsequent shortcut-preservation checks compiled and passed the isolated dummy test. Rebuild the suite and rerun all checks for each new version.

Interactive registration and Start menu behaviour, forced interruption, full disk, clean Windows 10 and 11 deployment without developer runtimes, locked-file recovery and upgrades remain unverified. The installer checks local integrity, without providing publisher authentication, a transaction across registry and filesystem writes or protection against a concurrent privileged actor. It requires a short enough directory for the longest bundled relative path. Tests intentionally skip modifying the current account's registration and shortcuts.

## Build tool and sources

The [NSIS 3.13 portable compiler](https://nsis.sourceforge.io/Download) is downloaded into the ignored `.deps/installer` folder, verified using the SHA-256 pinned in [build.py](../packaging/installer/build.py), and extracted into temporary build storage. The archive digest was reproduced from two SourceForge URLs and the version matched [Scoop metadata](https://github.com/ScoopInstaller/Extras/blob/master/bucket/nsis.json). NSIS scripts use the Unicode stub and zlib compression. [NSIS licensing](https://nsis.sourceforge.io/License) lists the zlib/libpng terms for the compiler and this compression module. Preserve upstream notices if redistributing NSIS sources. No compiler installation is required.

Implementation references accessed 28 December 2026 include the [NSIS command-line reference](https://nsis.sourceforge.io/Docs/Chapter3.html), [installer scripting and removal guidance](https://nsis.sourceforge.io/Docs/Chapter4.html), Windows [CryptHashCertificate2](https://learn.microsoft.com/en-us/windows/win32/api/wincrypt/nf-wincrypt-crypthashcertificate2) and [CryptBinaryToStringW](https://learn.microsoft.com/en-us/windows/win32/api/wincrypt/nf-wincrypt-cryptbinarytostringw). High confidence for the observed silent path. Interactive behaviour still needs a disposable clean-machine pass.

## Verified private build d782637

Rebuilt with shortcut ownership checks. The --suite --launch smoke test passed for the 307-file payload, including both processes inside the temporary Unicode installation directory. See [current results](TEST_RESULTS.md) for hashes and outstanding cases. Start menu and registry writes remain deliberately untested on the development account.

## Restricted native dependency build

Build 21c270d removed 45 DLLs that had been discovered through unrelated host paths. Silent --suite --launch passed on the 262-file payload. See [current build evidence](TEST_RESULTS.md) for the installer digest and remaining gates.
