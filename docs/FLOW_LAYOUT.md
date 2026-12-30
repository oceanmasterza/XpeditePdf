# Virtual page geometry

[`FlowLayout`](../apps/flow_layout.py) owns vertical coordinates for one document revision at one logical zoom. It has no Qt or PDF dependencies. Create a fresh layout when page order, revision or zoom changes. Feed it the rotated page dimensions in PDF points. Use original point sizes when changing zoom to avoid cumulative rounding.

| API | Contract |
|---|---|
| `FlowLayout(count, default_size, scale, gap=16)` | Positive integer page count, positive finite width and height in points, positive logical pixels per point and a nonnegative integer gap in logical pixels. Page indices are zero-based. |
| `learn(index, size)` | Replace one estimate. Returns true if either rounded dimension changed. |
| `size(index)` | Integer logical width and height using the same `max(1, round(value * scale))` as the canvas. |
| `top(index)`, `total` | Top edge and full document height. Page zero starts at zero and gaps occur only between pages. |
| `locate(y)` | Nearest index, clamped at the ends. A coordinate exactly halfway across a gap selects the following page. |
| `visible(start, end)` | Ascending iterator of page bodies intersecting the half-open interval. Empty, reversed and gap-only intervals yield nothing. Finish iterating before changing geometry. |

An estimate changing above the viewport can move the active page. Preserve the viewport's offset relative to an identified page. Use `offset = scroll_y - layout.top(index)` before updates and `scroll_y = layout.top(index) + offset` afterwards, clamped to the new scrollable range. Handle changes to the anchor's own scale in page coordinates. Keep absolute positions as Python integers. Native scrollbar ranges may require conversion because total height can exceed a signed 32-bit value.

## Cost and limits

The initial layout has two empty dictionaries. One stores rounded size exceptions. The other is a sparse Fenwick tree of signed height corrections to the default stride. Each row remains positive, so a single descent can find the page containing a coordinate or the gap following it. Opposite corrections can cancel in a parent node while child nodes retain the local differences.

Construction, `size` and `total` take constant time. Height updates, page tops and coordinate lookups take at most a logarithmic number of dictionary operations. A viewport spanning k pages takes O(log n + k) time. With m exceptions, live tree entries are bounded by both n and m times the bit length of n. Returning to the default size removes an exception. Python dictionaries may retain capacity after deletion.

## Checks and timings

Run `.venv/Scripts/python -m pytest -q -W error --tb=short tests/test_flow_layout.py`. On 28 December 2026 all 35 tests passed in 0.25 s on the Windows 11 x64 development host. Seeded tests compare incremental updates to explicit rectangles, including re-learning, non-integer scales, half-pixel ties and gap boundaries. A 100,000-page case checks each top edge after 128 scattered size changes. A separate arithmetic test places the anchor above 2⁵³ using a synthetic page count. No PDF or widgets are created for either test.

The following measurements use Python 3.13.6 on the i9-12900KF host, 100,000 estimated pages, 612 × 792 points, 4/3 scale and 16-pixel gaps. Memory is retained / peak Python bytes traced while building the geometry. Timings are median / nearest-rank p95 microseconds per call across 20 batches of 1,000 probes after one warmup. Tracing is disabled for timing. Each change probe updates and restores a size and divides by two. Viewport queries materialise the intersecting indices for 1,080 logical pixels.

| Exceptions | Traced bytes | Top µs | Locate µs | Visible µs | Learn µs |
|---:|---:|---:|---:|---:|---:|
| 0 | 456 / 536 | 0.081 / 0.085 | 0.179 / 0.180 | 0.477 / 0.539 | 1.645 / 1.685 |
| 128 | 91,688 / 107,512 | 0.687 / 0.733 | 2.316 / 2.359 | 2.602 / 2.744 | 1.630 / 1.700 |
| 100,000 | 31,111,888 / 31,444,280 | 0.634 / 0.658 | 1.978 / 2.094 | 2.271 / 2.315 | 1.685 / 1.746 |

The sparse case used 724 tree entries. When every page was an exception the layout retained 29.67 MiB. Geometry is additional to the display raster cache. End-to-end process memory, visible page latency and sustained scroll frame rates require separate desktop checks.

Reproduce from the repository root in PowerShell.

```powershell
@'
import tracemalloc
from statistics import median
from time import perf_counter_ns
from apps.flow_layout import FlowLayout

def bench(op, probes, weight=1):
    samples = []
    for _ in range(21):
        start = perf_counter_ns()
        for value in probes:
            op(value)
        samples.append((perf_counter_ns() - start) / (1000 * len(probes) * weight))
    warm = sorted(samples[1:])
    return round(median(warm), 3), round(warm[18], 3)

N = 100_000
base = (612,792)
def points(i):
    return (500 + i % 200, 500 + i % 500)

for learned in (0,128,N):
    tracemalloc.start()
    layout = FlowLayout(N, base, 4/3)
    for j in range(learned):
        i = j * 7919 % N
        layout.learn(i, points(i))
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    indices = [j * 7919 % N for j in range(1000)]
    ys = [layout.top(i) + 17 for i in indices]
    sizes = [points(i) if j < learned else base for j, i in enumerate(indices)]
    def change(j):
        i = indices[j]
        layout.learn(i, (600, 1221))
        layout.learn(i, sizes[j])
    print("learned", learned, "bytes", current, peak, "entries", len(layout._sizes), len(layout._tree))
    print("top", bench(layout.top, indices), "locate", bench(layout.locate, ys))
    print("visible", bench(lambda y: tuple(layout.visible(y,y+1080)), ys),
          "learn", bench(change, range(1000), 2))
    assert ys == [layout.top(i) + 17 for i in indices]
'@ | .venv/Scripts/python -
```
