"""Sparse vertical geometry for one document revision at one logical scale."""

from math import inf


def _positive(value):
    return type(value) in (int, float) and 0 < value < inf


class FlowLayout:
    """Zero-based pages with an estimated size until their dimensions arrive.

    Every row has a default stride. A sparse Fenwick tree holds only corrections
    to that stride. All positions and sums use Python integers, even when the
    document is much taller than a native scrollbar can represent.
    """

    def __init__(self, count, default_size, scale, gap=16):
        if type(count) is not int or count < 1:
            raise ValueError("Expected a positive page count")
        if type(gap) is not int or gap < 0 or not _positive(scale):
            raise ValueError("Expected a nonnegative integer gap and positive finite scale")
        self.count = count
        self.scale = scale
        self.gap = gap
        self._default = self._pixels(default_size)
        self._stride = self._default[1] + gap
        self._total = count * self._stride - gap
        self._sizes = {}
        self._tree = {}

    def _pixels(self, size):
        width, height = size
        if not _positive(width) or not _positive(height):
            raise ValueError("Invalid page dimensions")
        try:
            return max(1, round(width * self.scale)), max(1, round(height * self.scale))
        except OverflowError as error:
            raise ValueError("Scaled page dimensions overflow") from error

    def _check(self, index):
        if type(index) is not int or not 0 <= index < self.count:
            raise IndexError(index)

    @property
    def total(self):
        """Document height with gaps only between pages."""
        return self._total

    def size(self, index):
        """Return rounded logical pixel dimensions, matching Canvas.show_page."""
        self._check(index)
        return self._sizes.get(index, self._default)

    def learn(self, index, size):
        """Update a page from its rotated point size. Return whether geometry changed."""
        old = self.size(index)
        new = self._pixels(size)
        if old == new:
            return False
        if new == self._default:
            self._sizes.pop(index)
        else:
            self._sizes[index] = new
        delta = new[1] - old[1]
        if delta:
            self._total += delta
            node = index + 1
            while node <= self.count:
                correction = self._tree.get(node, 0) + delta
                if correction:
                    self._tree[node] = correction
                else:
                    del self._tree[node]
                node += node & -node
        return True

    def top(self, index):
        """Return the page's top edge, with the first page starting at zero."""
        self._check(index)
        y = index * self._stride
        if not self._tree:
            return y
        while index:
            y += self._tree.get(index, 0)
            index &= index - 1
        return y

    def _row(self, y):
        """Find the last page top <= y within the document, including trailing gap."""
        if not self._tree and isinstance(y, int):
            index = y // self._stride
            return index, index * self._stride
        index = top = 0
        step = 1 << (self.count.bit_length() - 1)
        while step:
            # The candidate node spans the next 'step' rows. Their combined
            # height stays positive even when individual corrections are negative.
            node = index + step
            if node <= self.count:
                edge = top + step * self._stride + self._tree.get(node, 0)
                if edge <= y:
                    index, top = node, edge
            step >>= 1
        return index, top

    def locate(self, y):
        """Nearest page, clamped at both ends. A gap midpoint selects the next page."""
        if y <= 0:
            return 0
        if y >= self._total:
            return self.count - 1
        index, top = self._row(y)
        bottom = top + self._sizes.get(index, self._default)[1]
        return index + 1 if 2 * y >= 2 * bottom + self.gap else index

    def visible(self, start, end):
        """Yield ascending page indices whose bodies intersect [start, end)."""
        if end <= start or end <= 0 or start >= self._total:
            return
        index, top = self._row(max(0, start))
        while index < self.count and top < end:
            bottom = top + self._sizes.get(index, self._default)[1]
            if bottom > start:
                yield index
            top = bottom + self.gap
            index += 1
