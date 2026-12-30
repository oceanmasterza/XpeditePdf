"""Score ordered suggestions against known sheet identities in generated PDFs.

Run python -m benchmarks.compare_alignment. Identity lives only in the fixture
recipe. Repeated sheets can have indistinguishable artwork despite distinct IDs.
"""

import json
from collections import Counter
from threading import Event

import pymupdf as pdf

from core.compare_align import pairs
from core.compare_pixels import assess


def cases():
    original = "ABCDE"
    for style in ("unique", "repeat", "renumber"):
        for i in range(6):
            yield style, original, original[:i] + "F" + original[i:]
        for i in range(5):
            yield style, original, original[:i] + original[i + 1 :]
    for i in range(4):
        yield "swap", original, original[:i] + original[i + 1] + original[i] + original[i + 2 :]


def artwork(style, ids, revised):
    for n, sheet in enumerate(ids, 1):
        if style == "repeat" and sheet in "BCDF":
            yield "Blank template"
        elif style == "renumber":
            yield f"{sheet}   Page {n}"
        elif revised and sheet == "C" and style == "unique":
            yield "C   Revised amount"
        else:
            yield sheet


def draw(doc, labels):
    for label in labels:
        doc.new_page(width=320, height=100).insert_text((24, 60), label, fontsize=20)


def score(style, before, after):
    left = list(artwork(style, before, False))
    right = list(artwork(style, after, True))
    truth = {(before.index(k), after.index(k)) for k in set(before) & set(after)}
    cancel = Event()
    with pdf.open() as a, pdf.open() as b:
        draw(a, left)
        draw(b, right)
        anchors = set()
        rows = list(pairs(a, b, cancel, None, anchors_out=anchors))
        assert [i for i, _ in rows if i is not None] == list(range(len(a)))
        assert [j for _, j in rows if j is not None] == list(range(len(b)))
        proposed = {(i, j) for i, j in rows if i is not None and j is not None}
        equal = set()
        for i, j in proposed:
            code = assess(a[i], b[j], cancel)
            assert code == ("=" if left[i] == right[j] else "D")
            if code == "=":
                equal.add((i, j))
    return Counter(
        cases=1,
        shared=len(truth),
        correct=len(truth & proposed),
        missed=len(truth - proposed),
        wrong=len(proposed - truth),
        visually_equal_wrong=len(equal - truth),
        unflagged_wrong=len((equal - truth) & anchors),
        positional_correct=sum(i == j for i, j in truth),
    )


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions to check page coverage and displayed differences.")
    results = {}
    for style, before, after in cases():
        results.setdefault(style, Counter()).update(score(style, before, after))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
