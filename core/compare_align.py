"""Suggest ordered page pairs. Only compare_pixels.assess decides equality."""

from bisect import bisect_left
from collections import Counter
from hashlib import sha256
from time import monotonic

import pymupdf as pdf

from .compare import _UNASSESSABLE
from .compare_pin import pins
from .compare_pixels import _EDGE, _geometry, _render
from .engine import guard
from .slides import _fit

MAX_PAGES = 10_000
_MAX_DISTANCES = 250_000
_LEVELS = tuple(
    [255 * (value < cutoff) for value in range(256)] for cutoff in (244, 224, 192, 128, 64)
)
# Middle 16 rows of the lightest ink mask. A shared letterhead alone is
# weak evidence of a repeated form, even if only its small title changed.
_INTERIOR = ((1 << 512) - 1) << (1024 * (len(_LEVELS) - 1) + 256)


def _sketch(pix):
    """Small, slightly blurred ink masks for suggestions only. Consumes the pixmap."""
    from PIL import Image

    if min(pix.width, pix.height) < 256:
        return None
    pix.shrink(4)
    w, h = pix.width, pix.height
    with Image.frombytes("RGB", (w, h), pix.samples) as raw, raw.convert("L") as gray:
        with gray.resize((32, 32), Image.Resampling.BILINEAR, box=(0, h / 8, w, 7 * h / 8)) as body:
            low, high = body.getextrema()
            if high - low < 24:
                return None
            masks = [body.point(table, "1").tobytes() for table in _LEVELS]
    # Different dark forms can have the same mean and no structure in any
    # threshold mask. Uniform darkness contributes no evidence of identity.
    counts = (int.from_bytes(mask).bit_count() for mask in masks)
    if sum(min(count, 1024 - count) for count in counts) < 64:
        return None
    return int.from_bytes(b"".join(masks))


def _fingerprint(page, cancel):
    # Use the comparison resolution even for very small differences and include
    # rotation and physical size, since scaled blank sheets look identical.
    geometry = _geometry(page, cancel)
    matrix, _ = _fit(page.rect, _EDGE, _EDGE)
    pix = _render(page, matrix, cancel)
    # Hash every pixel once. The centre can also suggest a displacement if
    # a printer renumbered the top or bottom eighth of several sheets.
    margin = (pix.height // 8) * pix.stride
    # The high-level samples_mv property caches a view even after shrink()
    # has released it. Borrow the native buffer only for the hash operations.
    with pdf.mupdf.fz_pixmap_samples_memoryview(pix.this) as pixels:
        end = len(pixels) - margin
        body = sha256(pixels[margin:end]).digest()
        edges = sha256(pixels[:margin])
        edges.update(pixels[end:])
    return (geometry, body, edges.digest()), (geometry, body), _sketch(pix)


def _positions(left, right, cancel, progress):
    """Keep one index per distinct fingerprint, disqualifying repeats on either side."""
    total = len(left) + len(right)
    done = 0
    if progress:
        progress(0, total)
        guard(cancel)
    deadline = monotonic() + 1 / 30
    working, selected = ({}, {}, {}, {}), ({}, {}, {}, {})
    try:
        for doc, positions in ((left, working), (right, selected)):
            for index in range(len(doc)):
                guard(cancel)
                try:
                    full, body, sketch = _fingerprint(doc[index], cancel)
                except _UNASSESSABLE:
                    # Leave this page in a positional gap. Never match two errors.
                    pass
                else:
                    for mapping, key in zip(positions[:2], (full, body), strict=True):
                        mapping[key] = None if key in mapping else index
                    if sketch is not None:
                        positions[2][index] = full[0], sketch
                    positions[3][index] = body
                guard(cancel)
                done += 1
                if not done % 16:
                    pdf.TOOLS.store_shrink(100)
                if progress and (done == total or monotonic() >= deadline):
                    progress(done, total)
                    guard(cancel)
                    deadline = monotonic() + 1 / 30
    finally:
        pdf.TOOLS.store_shrink(100)
    return working, selected


def _same_form(positions, a, b):
    # A renumbered footer can leave the entire body unchanged. Small printed
    # fields inside a form can instead change a few cells of its ink mask.
    masks, bodies = positions[2:]
    # A cover with only a title can share an empty body with a blank insert.
    # Require a structured page before comparing even exact body hashes.
    if a not in masks or b not in masks or masks[a][0] != masks[b][0]:
        return False
    if bodies[a] == bodies[b]:
        return True
    x, y = masks[a][1], masks[b][1]
    if (x & y & _INTERIOR).bit_count() < 64:
        return False
    return (x ^ y).bit_count() <= min(24, (x | y).bit_count() // 20)


def _confident(anchors, working, selected, a, b, cancel, manual):
    """Keep the ordering chain, but flag runs of forms beside a similar surplus sheet."""
    confident = set(anchors)
    # A new record can inherit an old printed number. Check both ends of
    # each unequal gap, visiting its pages at most twice. Compare against a
    # fixed example so a sequence of gradual edits cannot spread the warning.
    for step, chain, x, y in ((1, anchors, -1, -1), (-1, reversed(anchors), a, b)):
        example = None
        for i, j in chain:
            guard(cancel)
            width, height = (i - x) * step, (j - y) * step
            if (i, j) in manual:
                example = None
            elif width != height:
                positions, start, end = (working, x, i) if width > height else (selected, y, j)
                example = None
                for k in range(start + step, end, step):
                    guard(cancel)
                    if _same_form(positions, end, k):
                        example = i
                        break
            elif width != 1 or example is None or not _same_form(working, example, i):
                example = None
            if example is not None:
                confident.discard((i, j))
            x, y = i, j
    return confident


def _anchors(working, selected, cancel, manual=()):
    # In working-page insertion order, find a longest increasing subsequence
    # of selected-page indices. Store predecessors, not entire candidate paths.
    tails, ends, nodes = [], [], []
    boundary = 0
    for key, i in working.items():
        guard(cancel)
        j = selected.get(key)
        if i is None or j is None:
            continue
        # Unique working pages arrive in order. An exact match must be the
        # chosen pair itself or lie strictly between the same two choices.
        while boundary < len(manual) and manual[boundary][0] < i:
            boundary += 1
        if boundary and j <= manual[boundary - 1][1]:
            continue
        if boundary < len(manual):
            x, y = manual[boundary]
            if (i, j) != (x, y) and (i == x or j >= y):
                continue
        slot = bisect_left(tails, j)
        previous = ends[slot - 1] if slot else None
        if slot == len(tails):
            tails.append(j)
            ends.append(len(nodes))
        else:
            tails[slot] = j
            ends[slot] = len(nodes)
        nodes.append((i, j, previous))
    anchors = []
    node = ends[-1] if ends else None
    while node is not None:
        guard(cancel)
        i, j, node = nodes[node]
        anchors.append((i, j))
    anchors.reverse()
    return anchors


def _rank(best, index, partner, distance):
    first, second, _ = best.get(index, (9999, 9999, None))
    if distance < first:
        best[index] = distance, first, partner
    elif distance < second:
        best[index] = first, distance, best[index][2]


def _similar(left, right, x, y, i, j, cancel):
    """Require reciprocal, well separated nearest neighbours of equal geometry."""
    forward, reverse = {}, {}
    for a in range(x, i):
        guard(cancel)
        if a not in left:
            continue
        geometry, bits = left[a]
        for b in range(y, j):
            if not b % 256:
                guard(cancel)
            if b not in right or right[b][0] != geometry:
                continue
            distance = (bits ^ right[b][1]).bit_count()
            _rank(forward, a, b, distance)
            _rank(reverse, b, a, distance)
    for a, (distance, other, b) in forward.items():
        _, rival, back = reverse[b]
        if a != back or min(other, rival) < max(distance * 3, distance + 48):
            continue
        ink = (left[a][1] | right[b][1]).bit_count()
        if ink >= 64 and distance <= min(128, ink // 10):
            yield a, b


def _supported(candidates, x, y, i, j):
    """Every change in offset must account for pages on the longer side only."""
    direction = 1 if j - y > i - x else -1
    previous = 0
    counts = Counter()
    last_a, last_b = x - 1, y - 1
    for a, b in candidates:
        shift = direction * ((b - y) - (a - x))
        if a <= last_a or b <= last_b or not previous <= shift <= abs((j - y) - (i - x)):
            return
        previous = shift
        counts[b - a] += 1
        last_a, last_b = a, b
    # A single similar page cannot justify moving a whole group of sheets.
    for a, b in candidates:
        if counts[b - a] >= 2:
            yield a, b


def _with_bodies(exact, working, selected, cancel, left, right):
    """Use corroborated body matches only inside unequal gaps between exact anchors."""
    matches = iter(working.items())
    current = next(matches, None)
    x = y = 0
    remaining = _MAX_DISTANCES
    for i, j in exact:
        candidates = []
        while current is not None:
            guard(cancel)
            key, a = current
            if a is not None and a >= i:
                break
            current = next(matches, None)
            b = selected.get(key)
            if a is not None and a >= x and b is not None and y <= b < j:
                candidates.append((a, b))
        # No single changed margin or repeated form should displace a whole
        # run. Reject conflicts, crossing pairs and unnecessary extra gaps.
        width, height = i - x, j - y
        if (
            width != height
            and min(width, height) >= 2
            and len(candidates) < 2
            and width * height <= remaining
            and left
            and right
        ):
            remaining -= width * height
            candidates = sorted(set(candidates).union(_similar(left, right, x, y, i, j, cancel)))
        if width != height and len(candidates) >= 2:
            yield from _supported(candidates, x, y, i, j)
        yield i, j
        x, y = i + 1, j + 1


def _manual_pairs(pin, a, b):
    try:
        manual = pins(pin)
    except ValueError:
        raise ValueError("Choose one page in each PDF.") from None
    if any(i >= a or j >= b for i, j in manual):
        raise ValueError("Choose one page in each PDF.")
    return manual


def pairs(left, right, cancel, progress, *, anchors_out=None, pin=None):
    """Yield every page once in order, using None for an absent counterpart.

    Progress covers fingerprinting only. A unique visual match can align the
    pages after an insertion or deletion. Pair intervening pages by position.
    """
    guard(cancel)
    a, b = len(left), len(right)
    if max(a, b) > MAX_PAGES:
        raise ValueError("Page alignment supports up to 10,000 pages per PDF.")
    manual = _manual_pairs(pin, a, b)
    working, selected = _positions(left, right, cancel, progress)
    anchors = _anchors(working[0], selected[0], cancel, manual)
    # A manual pair splits gaps even when it cannot establish visual identity.
    chosen = set(manual)
    manual_only = chosen.difference(anchors)
    if manual_only:
        anchors.extend(manual_only)
        anchors.sort()
    if anchors_out is not None:
        confident = _confident(anchors, working, selected, a, b, cancel, chosen)
        confident.difference_update(manual_only)
        anchors_out.update(confident)
    anchors.append((a, b))
    x = y = 0
    for i, j in _with_bodies(anchors, working[1], selected[1], cancel, working[2], selected[2]):
        for offset in range(max(i - x, j - y)):
            guard(cancel)
            yield x + offset if x + offset < i else None, y + offset if y + offset < j else None
        if i < a:
            guard(cancel)
            yield i, j
            x, y = i + 1, j + 1
    guard(cancel)
