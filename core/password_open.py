"""One explicit, source-bound password submission for a read-only original."""

OPEN_ERROR = "Could not open the protected PDF. Reopen it to try again."


class Challenge(Exception):
    def __init__(self, stamp):
        super().__init__("This PDF requires a password.")
        self.stamp = stamp


def valid(password):
    """Validate the exact input, without trimming, normalisation or truncation."""
    if (
        type(password) is not str
        or not 0 < len(password) <= 127
        or any(c in password for c in "\0\r\n")
    ):
        return False
    try:
        return len(password.encode("utf-8")) <= 127
    except UnicodeEncodeError:
        return False


def _open(path, stamp, attempt):
    from .engine import _Document

    if attempt is not None and (
        type(attempt) is not tuple
        or len(attempt) != 2
        or attempt[0] != stamp
        or not valid(attempt[1])
    ):
        raise ValueError(OPEN_ERROR)
    doc = _Document(str(path))
    try:
        if not doc.is_pdf:
            raise ValueError("Choose a PDF document.")
        if doc.needs_pass:
            if attempt is None:
                raise Challenge(stamp)
            status = doc.authenticate(attempt[1])
            del attempt
            if status == 0:
                raise Challenge(stamp)
            # needs_pass remains true after authentication. is_encrypted changes.
            if status not in (2, 4, 6) or doc.is_encrypted:
                raise ValueError(OPEN_ERROR)
        elif attempt is not None:
            raise ValueError(OPEN_ERROR)
        if not len(doc):
            raise ValueError("Choose a non-empty PDF.")
        return doc
    except Exception:
        doc.close()
        raise


def open_original(path, stamp, attempt):
    """Called only after Session has acquired the source lock and read its identity."""
    if attempt is None:
        return _open(path, stamp, None)
    try:
        return _open(path, stamp, attempt)
    except Challenge:
        raise
    except Exception:
        # Never forward native exception text, validation details or exception chains.
        pass
    finally:
        del attempt
    raise ValueError(OPEN_ERROR)


class OpenRequests:
    """A worker keeps just one pending file identity, never a password or open file."""

    def __init__(self, session):
        self.session = session
        self.serial = 0
        self.pending = None

    def candidate(self, action, request, cancel):
        if action == "open":
            path = request.get("path")
            discard = request.get("discard", False)
            if (
                request.keys() - {"path", "discard"}
                or type(path) is not str
                or not path
                or type(discard) is not bool
            ):
                raise ValueError("Invalid PDF open request.")
            attempt = None
        else:
            if (
                self.pending is None
                or type(request.get("challenge")) is not int
                or request["challenge"] != self.serial
            ):
                raise ValueError(OPEN_ERROR)
            path, discard, stamp = self.pending
            self.pending = None
            if request.keys() != {"challenge", "password"} or cancel.is_set():
                raise ValueError(OPEN_ERROR)
            attempt = stamp, request.pop("password")
        try:
            return self.session(path, probe=True, attempt=attempt), discard
        except Challenge as prompt:
            if cancel.is_set():
                raise ValueError(OPEN_ERROR) from None
            self.serial += 1
            self.pending = path, discard, prompt.stamp
            raise
        finally:
            del attempt
