"""Offline translation via a separately installed, on-demand CPU worker.

Use one TranslationSession per job. Call translate on the job thread and
cancel from any thread. No PDF path or document content goes on the command line.
"""

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from hashlib import file_digest, sha256
from pathlib import Path
from threading import Event, Thread
from time import monotonic

PAIRS = ("en-es", "es-en")

# Pin the extracted contents of the CPython runtime and wheels as well as
# the two versioned files in the optional installer. Check before launching
# anything from the per-user pack directory. See docs/LANGUAGES.md for updates.
_RUNTIME_DIGEST = "f25c882548ef955872da296650382e1885047724419cfafb2aee55318d159924"
_TEXT_DIGESTS = {
    "worker.py": "0e2832573206be0f9cccba2f4de020512c1813b1f72145c16125edbbc446d6cf",
    "manifest.json": "bbb8b899f69ec6e13d13bb09b00c06905e7fd42e112cc7e4ce34e887bfefbe3d",
}


# Older v1 installations have the same verified models and runtime. Do
# not execute the obsolete worker, even when installed files are unchanged.
_LEGACY_WORKER = "410ce1fadb15612cbc19a603176224370ba7ab019ece9d4f9fa404c909a90abf"


class TranslationError(RuntimeError):
    """The translation job could not produce a usable result."""


@dataclass(frozen=True)
class Translation:
    text: str
    warnings: tuple[str, ...]


def _runtime_digest(pack: Path) -> str:
    digest = sha256()
    for path in sorted((pack / "runtime").rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(pack).as_posix().encode() + b"\0")
            with path.open("rb") as incoming:
                digest.update(file_digest(incoming, "sha256").digest())
    return digest.hexdigest()


def _application_worker() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "tools/translation/worker.py"
    return Path(__file__).resolve().parents[2] / "tools/translation/worker.py"


def _verify_pack(pack: Path) -> Path:
    failure = "The offline translation pack has changed. Reinstall it from trusted sources."
    try:
        script = pack / "worker.py"
        for name, expected in _TEXT_DIGESTS.items():
            data = (pack / name).read_bytes().replace(b"\r\n", b"\n")
            if name == "worker.py" and sha256(data).hexdigest() == _LEGACY_WORKER:
                script = _application_worker()
                data = script.read_bytes().replace(b"\r\n", b"\n")
            if sha256(data).hexdigest() != expected:
                raise TranslationError(failure)
        if _runtime_digest(pack) != _RUNTIME_DIGEST:
            raise TranslationError(failure)
        return script
    except OSError as exc:
        raise TranslationError(failure) from exc


def _pack(pair: str) -> Path | None:
    if pair not in PAIRS:
        return None
    if getattr(sys, "frozen", False):
        roots = [Path(sys._MEIPASS) / "translation"]
    else:
        roots = [Path(__file__).resolve().parents[2] / ".deps" / "translation"]
    local = os.environ.get("LOCALAPPDATA", "")
    if Path(local).is_absolute():
        roots.append(Path(local) / "PDFToRuleThemAll" / "translation")
    files = ["runtime/python.exe", "worker.py", "manifest.json"]
    files.extend(
        f"{pair}/{name}"
        for name in (
            "model.bin",
            "source.spm",
            "target.spm",
            "config.json",
            "shared_vocabulary.json",
        )
    )
    for root in roots:
        pack = root / "v1"
        if all((pack / f).is_file() for f in files):
            return pack
    return None


def available(pair: str = "en-es") -> bool:
    """Return whether all required pack files appear to be installed."""
    return _pack(pair) is not None


class TranslationSession:
    """One reusable worker for a single direction of translation."""

    def __init__(self, pair: str = "en-es"):
        if pair not in PAIRS:
            raise ValueError("Choose en-es or es-en.")
        pack = _pack(pair)
        if not pack:
            raise TranslationError(
                "Install the offline English–Spanish pack using tools/translation/Install.ps1."
            )
        script = _verify_pack(pack)
        # Avoid inheriting the document directory, Python paths or GPU library
        # search paths. The embedded interpreter also uses an explicit ._pth.
        env = {k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP") if k in os.environ}
        env["PATH"] = str(Path(env["SystemRoot"]) / "System32")
        self._cancelled = Event()
        try:
            self._proc = subprocess.Popen(
                [pack / "runtime/python.exe", "-I", "-B", script, pair, pack],
                cwd=pack,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError as exc:
            raise TranslationError("Could not start the offline translation worker.") from exc

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def cancel(self):
        """Interrupt inference immediately. The session cannot be reused."""
        self._cancelled.set()
        self._proc.kill()

    def close(self):
        """Release the worker and pipes after the job thread finishes."""
        self._proc.kill()
        self._proc.wait()
        self._proc.stdin.close()
        self._proc.stdout.close()

    def translate(self, text: str, *, cancel=None) -> Translation:
        """Translate a selection or page. Results are plain text for review."""
        if "@" in text or "/" in text or "www." in text.lower():
            from .glossary import keep_fields

            return keep_fields(self._checked, text, cancel)
        return self._checked(text, cancel=cancel)

    def _checked(self, text, *, cancel):
        from .quantities import check

        return check(text, self._infer(text, cancel=cancel), cancel)

    def _infer(self, text, *, cancel):
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Translation cancelled.")
        if self._cancelled.is_set():
            raise TranslationError("Translation cancelled.")
        if self._proc.poll() is not None:
            raise TranslationError("The translation worker has stopped.")
        if not text.strip():
            return Translation(text, ())
        # A stalled native call must not trap the UI or keep private data alive.
        done = Event()

        def monitor():
            deadline = monotonic() + 120
            while not done.wait(0.05):
                if cancel is not None and cancel.is_set():
                    self.cancel()
                    return
                if monotonic() >= deadline:
                    self._proc.kill()
                    return

        watchdog = Thread(target=monitor, daemon=True)
        watchdog.start()
        try:
            self._proc.stdin.write(json.dumps(text).encode("ascii") + b"\n")
            self._proc.stdin.flush()
            reply = json.loads(self._proc.stdout.readline())
            result = Translation(reply["text"], tuple(reply["warnings"]))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if cancel is not None and cancel.is_set():
                raise InterruptedError("Translation cancelled.") from exc
            if self._cancelled.is_set():
                raise TranslationError("Translation cancelled.") from exc
            raise TranslationError(
                "Offline translation failed or timed out. Check the pack or try a shorter selection."
            ) from exc
        finally:
            done.set()
            watchdog.join()
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Translation cancelled.")
        if self._cancelled.is_set():
            raise TranslationError("Translation cancelled.")
        return result


def translate_checked(text: str, pair: str = "en-es", *, cancel=None, glossary=None) -> Translation:
    """Translate once. For several pages reuse a TranslationSession instead."""
    from .direction import direction_notes

    with TranslationSession(pair) as session:
        if glossary is not None:
            result = glossary.translate(session, text, cancel=cancel)
        else:
            result = session.translate(text, cancel=cancel)
    return Translation(result.text, direction_notes(text, pair) + result.warnings)


def translate(text: str, pair: str = "en-es") -> str:
    """One-shot convenience API. Prefer translate_checked to surface warnings."""
    return translate_checked(text, pair).text
