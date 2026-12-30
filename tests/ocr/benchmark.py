"""Run with python -m tests.ocr.benchmark. Reports on synthetic data only."""

from math import ceil
from statistics import median
from time import perf_counter

from core.ocr import recognize

from .targets import SAMPLES, scan
from .test_recognition import overlap


def distance(ref, hyp):
    row = list(range(len(hyp) + 1))
    for i, a in enumerate(ref, 1):
        prev, row = row, [i]
        for j, b in enumerate(hyp, 1):
            row.append(min(prev[j] + 1, row[-1] + 1, prev[j - 1] + (a != b)))
    return row[-1]


def run(language, lines, repeats=10):
    reference = " ".join(lines)
    png, boxes = scan(lines)
    timings = []
    for _ in range(repeats):
        started = perf_counter()
        words = recognize(png, language)
        timings.append(1000 * (perf_counter() - started))
    timings.sort()
    result = " ".join(w.text for w in words)
    cer = distance(reference, result) / len(reference)
    wer = distance(reference.split(), result.split()) / len(reference.split())
    ious = [overlap(b, w) for b, w in zip(boxes, words)] if result == reference else []
    print(
        language,
        f"chars={len(reference)} tokens={len(reference.split())}",
        f"CER={cer:.1%} WER={wer:.1%}",
        f"min IoU={min(ious, default=0):.3f} median score={median(w.confidence for w in words):.1f}",
        f"median={median(timings):.1f}ms p95={timings[ceil(0.95 * repeats) - 1]:.1f}ms",
    )


if __name__ == "__main__":
    for code, target in SAMPLES.items():
        run(code, target)
