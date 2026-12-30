"""Compare incremental geometry with a small, explicit list of page rectangles."""

from math import inf, nan, nextafter
from random import Random

import pytest

from apps.flow_layout import FlowLayout


def pixels(size, scale):
    return tuple(max(1, round(value * scale)) for value in size)


def test_gap_and_half_open_boundaries():
    layout = FlowLayout(3, (10.5, 11.5), 1, gap=4)
    assert layout.size(0) == (10, 12)
    assert [layout.top(i) for i in range(3)] == [0, 16, 32]
    assert layout.total == 44
    assert [layout.locate(y) for y in (-1, 0, 12, 13.999, 14, 16, 28, 30, 44, 90)] == [
        0,
        0,
        0,
        0,
        1,
        1,
        1,
        2,
        2,
        2,
    ]
    assert list(layout.visible(12, 16)) == []
    assert list(layout.visible(11.999, 16.001)) == [0, 1]
    assert list(layout.visible(12, 28)) == [1]
    assert list(layout.visible(-20, 0)) == []
    assert list(layout.visible(-10, 16)) == [0]
    assert list(layout.visible(44, 100)) == []
    assert list(layout.visible(20, 20)) == []
    assert list(layout.visible(20, 2)) == []


def test_single_page_and_updates_that_cancel():
    tiny = FlowLayout(1, (0.1, 0.01), 0.25)
    assert tiny.total == 1 and tiny.size(0) == (1, 1)
    assert tiny.locate(-(10**20)) == tiny.locate(10**20) == 0
    assert list(tiny.visible(-1, 1)) == [0]
    layout = FlowLayout(8, (10, 10), 1, gap=0)
    assert layout.learn(1, [10, 14])
    assert layout.learn(0, [10, 6])
    assert layout.total == 80 and layout.top(1) == 6
    assert layout.locate(6) == 1
    assert list(layout.visible(6, 20)) == [1]
    assert layout.learn(1, (17, 14))
    assert not layout.learn(1, (17.01, 14.01))
    assert layout.size(1) == (17, 14)
    assert layout.learn(1, (10, 10))
    assert layout.learn(0, (10, 10))
    assert layout.top(1) == 10 and layout.total == 80


@pytest.mark.parametrize("count", [2, 31, 32, 33])
@pytest.mark.parametrize(
    "scale,gap",
    [(0.00001, 3), (1 / 3, 0), (0.5, 1), (4 / 3, 16), (nextafter(1.0, inf), 4), (6.667, 17)],
)
def test_random_mixed_pages_match_naive_rectangles(count, scale, gap):
    rng = Random(137)
    default = (612, 792)
    layout = FlowLayout(count, default, scale, gap)
    sizes = [pixels(default, scale)] * count
    for _ in range(50):
        index = rng.choice([0, count - 1, rng.randrange(count)])
        actual = rng.choice(
            [default, (792, 612), (0.01, 2_000_000), (1.5, 2.5), (83.2, rng.uniform(1, 1000))]
        )
        rounded = pixels(actual, scale)
        assert layout.learn(index, actual) == (rounded != sizes[index])
        sizes[index] = rounded

        rects = []
        y = 0
        for i, size in enumerate(sizes):
            assert layout.size(i) == size
            assert layout.top(i) == y
            rects.append((y, y + size[1]))
            y += size[1] + gap
        assert layout.total == rects[-1][1]

        top, bottom = rects[index]
        for pos in (top, top - 1, bottom, bottom + gap / 2, rng.uniform(-100, y + 100)):
            distances = [max(a - pos, pos - b, 0) for a, b in rects]
            # Later page wins a tie, including an edge shared without a gap.
            closest = min(distances)
            nearest = max(i for i, d in enumerate(distances) if d == closest)
            assert layout.locate(pos) == nearest
            end = pos + rng.choice([-1, 0, 0.1, gap, 500, y])
            visible = [i for i, (a, b) in enumerate(rects) if max(a, pos) < min(b, end)]
            assert list(layout.visible(pos, end)) == visible


def test_large_sparse_updates_exact_through_last_page():
    count, scale, gap = 100_000, 6.667, 17
    default = (612.5, 1_000_000)
    layout = FlowLayout(count, default, scale, gap)
    assert not layout._sizes and not layout._tree
    assert layout.total > 2**32
    assert layout.locate(layout.top(count - 1)) == count - 1
    assert next(layout.visible(0, layout.total)) == 0

    rng = Random(19)
    changed = [0, count - 1, *rng.sample(range(1, count - 1), 126)]
    for index in changed:
        layout.learn(index, (792, 612))
    assert len(layout._sizes) == len(changed)
    assert len(layout._tree) <= len(changed) * count.bit_length()

    small = set(changed)
    y = 0
    for i in range(count):
        height = round((612 if i in small else default[1]) * scale)
        assert layout.top(i) == y
        if i in small or i % 1024 == 0:
            assert layout.locate(y) == layout.locate(y + height - 1) == i
            assert list(layout.visible(y, y + height + gap)) == [i]
        y += height + gap
    assert layout.total == y - gap
    for index in reversed(changed):
        layout.learn(index, default)
    assert not layout._tree and not layout._sizes


def test_geometry_above_float_precision_and_scroll_anchor():
    layout = FlowLayout(10**12, (120, 100_000), 1.25, 0)
    anchor = layout.count - 2
    scroll = layout.top(anchor) + 19
    offset = scroll - layout.top(anchor)
    assert scroll > 2**53
    layout.learn(1, (120, 200_000))
    scroll = layout.top(anchor) + offset
    assert layout.locate(scroll) == anchor
    last = layout.top(anchor + 1)
    assert list(layout.visible(scroll, last)) == [anchor]
    assert list(layout.visible(last - 1, last + 1)) == [anchor, anchor + 1]
    assert layout.locate(last - 1) == anchor and layout.locate(last) == anchor + 1


@pytest.mark.parametrize("bad", [0, -1, nan, inf, True, "1"])
def test_bad_dimensions_do_not_mutate_geometry(bad):
    with pytest.raises(ValueError):
        FlowLayout(1, (10, 12), bad)
    with pytest.raises(ValueError):
        FlowLayout(1, (bad, 12), 1)
    layout = FlowLayout(2, (10, 12), 1)
    with pytest.raises(ValueError):
        layout.learn(0, (100, bad))
    assert layout.size(0) == (10, 12)
    assert layout.top(1) == 28
    assert layout.total == 40


def test_invalid_count_gap_indices_and_overflow():
    for count in (0, -1, 1.1, False):
        with pytest.raises(ValueError):
            FlowLayout(count, (10, 12), 1)
    for gap in (-1, 0.5, True):
        with pytest.raises(ValueError):
            FlowLayout(2, (10, 12), 1, gap)
    with pytest.raises(ValueError):
        FlowLayout(1, (1e308, 100), 3)
    layout = FlowLayout(2, (10, 12), 1)
    for index in (-1, 2, 1.1, True):
        with pytest.raises(IndexError):
            layout.top(index)
        with pytest.raises(IndexError):
            layout.size(index)
        with pytest.raises(IndexError):
            layout.learn(index, (1, 2))
