"""Explicit, reusable versions for one unchanged original, separate from autosave."""

import json
from contextlib import closing, contextmanager

from .engine import guard
from .recovery import Journal, RecoveryError, _atomic_write, _dpapi
from .revisions import _validate


def _name(label):
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80 or not label.isprintable():
        raise ValueError("Choose a version name with 1 to 80 printable characters.")
    return label.strip()


class _Version(Journal):
    """Bind the encrypted index entry to both the source and the journal body."""

    @staticmethod
    def _directory():
        folder = Journal._directory().with_name("Versions")
        if folder.is_symlink() or folder.is_junction():
            raise RecoveryError("The versions directory must not redirect to another location.")
        return folder

    def _binding(self, token):
        return dict(super()._binding(token), version_name=self.label, steps=self.steps)

    def _read_header(self, stream, token):
        size = int.from_bytes(stream.read(4), "big")
        if not 0 < size <= 65536:
            raise ValueError("Invalid version header.")
        header = json.loads(_dpapi(stream.read(size), decrypt=True))
        self.label = _name(header["version_name"])
        self.steps = header["steps"]
        if type(self.steps) is not int or self.steps <= 0 or header != self._binding(token):
            raise ValueError("Version does not belong to this original.")

    def _commit(self, token, protected, cancel):
        header = _dpapi(json.dumps(self._binding(token)).encode())
        if len(header) > 65536:
            raise ValueError("Version header too large.")

        def chunks():
            yield len(header).to_bytes(4, "big")
            yield header
            if isinstance(protected, bytes):
                yield protected
            else:
                yield from protected

        _atomic_write(self._file, chunks(), cancel)

    def entries(self, cancel):
        rows = []
        unavailable = 0
        for item in self.scan():
            guard(cancel)
            if item["changed"]:
                unavailable += 1
                continue
            token = item["id"]
            path = self._path(token)
            try:
                if path.is_symlink() or not path.is_file():
                    raise ValueError("Invalid version path.")
                with path.open("rb") as stream:
                    self._read_header(stream, token)
                rows.append(
                    dict(
                        id=token,
                        label=self.label,
                        steps=self.steps,
                        modified_ns=item["modified_ns"],
                        size=path.stat().st_size,
                    )
                )
            except (OSError, RecoveryError, ValueError, KeyError, TypeError, RecursionError):
                unavailable += 1
        return dict(rows=rows, unavailable=unavailable)


@contextmanager
def comparison_copy(session, reference, cancel, expected):
    """Replay a saved version into a disposable document without publishing it."""
    from .history_media import Store
    from .storage import lock_source
    from .workspace_stamp import stamp

    if set(reference) != {"version", "label"}:
        raise ValueError("Choose a saved version from this document.")
    token = reference["version"]
    with closing(_Version(session.path, session.stamp)) as version, closing(Store()) as scratch:
        path = version._path(token)
        if path.is_symlink() or not path.is_file():
            raise ValueError("This version is no longer available.")
        with lock_source(path) as handle:
            current = list(stamp(handle, path))
            if expected is not None and expected != current:
                raise ValueError("The saved version changed. Compare again.")
            history = version.claim(token, store=scratch, cancel=cancel)
            if version.label != reference["label"] or version.steps != len(history):
                raise ValueError("The selected version no longer matches.")
            guard(cancel)
            with session._candidate(history, cancel) as selected:

                def verify():
                    guard(cancel)
                    if list(stamp(handle, path)) != current:
                        raise ValueError("The saved version changed. Compare again.")

                verify()
                yield selected, current, verify


def manage(session, cancel, *, revision, command="list", label=None, token=None):
    _validate(session, revision)
    guard(cancel)
    with closing(_Version(session.path, session.stamp)) as version:
        if command == "list":
            return version.entries(cancel)
        if command == "keep":
            if not session.past:
                raise ValueError("Make an edit before keeping a version.")
            version.label = _name(label)
            version.steps = len(session.past)
            version.write(session.past, cancel)
            return dict(label=version.label)
        if command == "restore":
            if session.past or session.future:
                raise ValueError("Open the unchanged original in a fresh tab to restore a version.")
            return session._restore_history(version, token, cancel)
        if command == "remove":
            # Only a valid, unchanged, exclusively claimed version can be removed.
            from .history_media import Store

            with closing(Store()) as scratch:
                version.claim(token, store=scratch, cancel=cancel)
            if version.label != label:
                raise ValueError("The selected version changed. Reopen the list.")
            guard(cancel)
            version.clear()
            return dict(label=label)
        raise ValueError("Unknown version command.")
