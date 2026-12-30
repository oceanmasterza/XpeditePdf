"""Disk-backed image history for a serial Windows PDF worker.

Each block list belongs to one immutable, user-protected image. Its encrypted
bytes can be streamed into a self-contained recovery file without unpacking
the entire history. The private working store is deleted on handle close.
"""

import tempfile
from hashlib import sha256
from weakref import WeakValueDictionary, finalize

from . import recovery

LIMIT = 64 * 1024**2
THRESHOLD = 64 * 1024
BLOCK = 16 * 1024
MAGIC = b"AstraMedia\x02\n"
_BAD = "The protected edit history is incomplete or has changed."


class Image:
    def __init__(self, store, slots, size, digest, protected_digest):
        self.store = store
        self.slots = tuple(slots)
        self.size = size
        self.digest = digest
        self.protected_digest = protected_digest
        finalize(self, store.release, self.slots)

    def __deepcopy__(self, memo):
        return self

    def chunks(self, cancel=None):
        remaining = self.size
        checksum = sha256()
        for slot in self.slots:
            recovery._guard(cancel)
            handle = self.store.handle
            if handle is None:
                raise recovery.RecoveryError(_BAD)
            handle.seek(slot * BLOCK)
            size = min(remaining, BLOCK)
            chunk = handle.read(size)
            if len(chunk) != size:
                raise recovery.RecoveryError(_BAD)
            checksum.update(chunk)
            remaining -= size
            yield chunk
        if remaining or checksum.hexdigest() != self.protected_digest:
            raise recovery.RecoveryError(_BAD)

    def read(self, cancel=None):
        protected = b"".join(self.chunks(cancel))
        raw = recovery._dpapi(protected, decrypt=True)
        if not 0 < len(raw) <= LIMIT or sha256(raw).hexdigest() != self.digest:
            raise recovery.RecoveryError(_BAD)
        return raw


class Store:
    def __init__(self):
        self.handle = None
        self.available = set()
        self.closed = False
        self.next_slot = 0
        self.index = WeakValueDictionary()

    def release(self, slots):
        if self.handle is None:
            return
        self.available.update(slots)
        # A discarded branch should not keep its high-water allocation until
        # the tab is closed. Interior holes are reused on subsequent edits.
        end = self.next_slot
        while end - 1 in self.available:
            end -= 1
        if end != self.next_slot:
            try:
                self.handle.truncate(end * BLOCK)
            except OSError:
                # File cleanup is best-effort. The slots can still be reused.
                return
            self.available.difference_update(range(end, self.next_slot))
            self.next_slot = end

    def close(self):
        self.closed = True
        if self.handle is not None:
            self.handle.close()
            self.handle = None
        self.index.clear()
        self.available.clear()
        self.next_slot = 0

    def put(self, raw, cancel=None):
        if not 0 < len(raw) <= LIMIT:
            raise ValueError("Invalid history asset size.")
        recovery._guard(cancel)
        digest = sha256(raw).hexdigest()
        previous = self.index.get(digest)
        if previous is not None:
            return previous
        protected = recovery._dpapi(raw)
        return self._store(protected, digest, cancel)

    def _store(self, protected, digest, cancel):
        recovery._guard(cancel)
        if self.closed:
            raise recovery.RecoveryError(_BAD)
        if self.handle is None:
            directory = recovery.Journal._directory()
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.handle = tempfile.TemporaryFile(dir=directory, prefix=".history-", buffering=0)
        slots = []
        try:
            data = memoryview(protected)
            for offset in range(0, len(data), BLOCK):
                recovery._guard(cancel)
                if self.available:
                    slot = self.available.pop()
                else:
                    slot = self.next_slot
                    self.next_slot += 1
                slots.append(slot)
                self.handle.seek(slot * BLOCK)
                chunk = data[offset : offset + BLOCK]
                if self.handle.write(chunk) != len(chunk):
                    raise OSError("Incomplete write to temporary image history.")
            asset = Image(self, slots, len(data), digest, sha256(data).hexdigest())
        except BaseException:
            self.release(slots)
            raise
        self.index[digest] = asset
        return asset


def encode(manifest, images, cancel):
    """Write only sealed bytes to the atomic staging stream."""
    yield MAGIC
    yield len(manifest).to_bytes(4, "big")
    yield manifest
    for image in images:
        yield from image.chunks(cancel)


def load(stream, records, store, cancel):
    if not isinstance(records, list) or not records:
        raise ValueError(_BAD)
    images = []
    for size, digest, protected_digest in records:
        recovery._guard(cancel)
        if type(size) is not int or not 0 < size <= LIMIT + 65536:
            raise ValueError(_BAD)
        protected = stream.read(size)
        if len(protected) != size or sha256(protected).hexdigest() != protected_digest:
            raise ValueError(_BAD)
        raw = recovery._dpapi(protected, decrypt=True)
        if not 0 < len(raw) <= LIMIT or sha256(raw).hexdigest() != digest:
            raise ValueError(_BAD)
        if store is None:
            images.append(raw)
        else:
            images.append(store._store(protected, digest, cancel))
        del protected, raw
    if stream.read(1):
        raise ValueError(_BAD)
    return images
