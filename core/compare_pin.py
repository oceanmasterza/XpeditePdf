"""Comparison report identity shared by the desktop and PDF worker."""

from hashlib import sha256

MAX_PAIRS = 32


def pins(pin):
    """Decode the compact single pair or an ordered list sent to the worker."""
    if pin is None:
        return ()
    if type(pin) is not list or not 2 <= len(pin) <= MAX_PAIRS:
        raise ValueError("Invalid manual pairs.")
    rows = [pin] if type(pin[0]) is int else pin
    result = []
    a = b = -1
    for row in rows:
        if type(row) is not list or len(row) != 2 or any(type(v) is not int for v in row):
            raise ValueError("Invalid manual pair.")
        if row[0] <= a or row[1] <= b:
            raise ValueError("Manual pairs must be in page order.")
        a, b = row
        result.append((a, b))
    return tuple(result)


def digest(codes, pin=None):
    """Bind the manual choice even when another choice gives identical rows."""
    result = sha256(codes.encode("ascii"))
    for working, disk in pins(pin):
        result.update(f"\0pin:{working}:{disk}".encode("ascii"))
    return result.hexdigest()
