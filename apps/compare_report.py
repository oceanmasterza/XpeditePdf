"""Validate comparison replies and index changed page numbers without a row per page."""

from bisect import bisect_left, bisect_right

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QImage

DISPLAY = Qt.ItemDataRole.DisplayRole
LABELS = {
    "=": "Looks alike",
    "D": "Appearance",
    "G": "Size or rotation",
    "W": "Working only",
    "S": "Disk only",
    "X": "Not checked",
}
_ALIGNED_LABELS = LABELS | {"W": "Unpaired working", "S": "Unpaired disk", "R": "Check pairing"}
_BLOCK = 1024
ALIGN_LIMIT = 10_000


class Comparison(QAbstractTableModel):
    """Keep positional reports compact. For alignment, index only unmatched rows."""

    def __init__(self, data, count, revision, parent=None, *, align=False):
        super().__init__(parent)
        if (
            type(data) is not dict
            or type(align) is not bool
            or data.get("align", False) is not align
            or type(data.get("working")) is not int
            or data["working"] != count
            or type(data.get("revision")) is not int
            or data["revision"] != revision
            or type(data.get("selected")) is not int
            or not 0 < data["selected"] <= 4 << 20
            or type(data.get("stamp")) is not list
            or len(data["stamp"]) != 5
            or not all(type(n) is int for n in data["stamp"])
            or type(data.get("codes")) is not str
        ):
            raise ValueError
        self.stamp = data["stamp"].copy()
        self.align = align
        self.labels = _ALIGNED_LABELS if align else LABELS
        self.revision = revision
        self.working, self.selected = count, data["selected"]
        codes = self.codes = data["codes"]
        tail = "W" if count > self.selected else "S"
        shared = min(count, self.selected)
        if align:
            if (
                not 0 < count <= ALIGN_LIMIT
                or self.selected > ALIGN_LIMIT
                or not max(count, self.selected) <= len(codes) <= count + self.selected
                or codes.strip("DG=XWSR")
                or len(codes) - codes.count("S") != count
                or len(codes) - codes.count("W") != self.selected
            ):
                raise ValueError
            self._working_only = [i for i, c in enumerate(codes) if c == "W"]
            self._disk_only = [i for i, c in enumerate(codes) if c == "S"]
        elif (
            not 0 < count <= 4 << 20
            or len(codes) != max(count, self.selected)
            or codes[:shared].strip("DG=X")
            or codes.count(tail, shared) != len(codes) - shared
        ):
            raise ValueError
        # Index only block ends. Most rendered rows share a single block.
        self.ends = []
        total = 0
        for p in range(0, len(codes), _BLOCK):
            part = codes[p : p + _BLOCK]
            total += len(part) - part.count("=")
            self.ends.append(total)
        self._block = None
        self.skipped = codes.count("X")
        self.changed = total - self.skipped
        self.filter = bool(total)

    def pair(self, page):
        """Translate an unfiltered report offset to zero-based PDF page indices."""
        code = self.codes[page]
        if not self.align:
            return None if code == "S" else page, None if code == "W" else page
        return (
            None if code == "S" else page - bisect_left(self._disk_only, page),
            None if code == "W" else page - bisect_left(self._working_only, page),
        )

    def page(self, row):
        if not 0 <= row < self.rowCount():
            raise IndexError
        if not self.filter:
            return row
        block = bisect_right(self.ends, row)
        if block != self._block:
            pos = block * _BLOCK
            self._numbers = [
                pos + offset for offset, c in enumerate(self.codes[pos : pos + _BLOCK]) if c != "="
            ]
            self._block = block
        return self._numbers[row - (self.ends[block - 1] if block else 0)]

    def set_filtered(self, enabled, page):
        """Keep the same sheet or move to the next finding, bounded by the last."""
        if self.filter != enabled:
            self.beginResetModel()
            self.filter = enabled
            self.endResetModel()
        if not enabled:
            return page
        block = page // _BLOCK
        preceding = self.ends[block - 1] if block else 0
        part = self.codes[block * _BLOCK : page]
        return min(preceding + len(part) - part.count("="), self.rowCount() - 1)

    def rowCount(self, parent=QModelIndex()):
        if parent.isValid() or not hasattr(self, "filter"):
            return 0
        return self.ends[-1] if self.filter else len(self.codes)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else (3 if self.align else 2)

    def headerData(self, section, orientation, role=DISPLAY):
        if role == DISPLAY and orientation == Qt.Orientation.Horizontal:
            names = ("Working", "Disk", "Finding") if self.align else ("Page", "Finding")
            if 0 <= section < len(names):
                return names[section]

    def data(self, index, role=DISPLAY):
        if (
            index.isValid()
            and index.row() < self.rowCount()
            and role in (DISPLAY, Qt.ItemDataRole.AccessibleTextRole)
        ):
            page = self.page(index.row())
            if index.column() == self.columnCount() - 1:
                return self.labels[self.codes[page]]
            if self.align:
                number = self.pair(page)[index.column()]
                return "—" if number is None else f"{number + 1:,}"
            return f"{page + 1:,}"


def _ints(value, length):
    return type(value) is list and len(value) == length and all(type(n) is int for n in value)


def matches_pair(data, pair):
    if type(data) is not dict:
        return False
    if pair is None:
        return "pair" not in data
    actual = data.get("pair")
    return (
        type(actual) is list
        and len(actual) == 2
        and all(n is None or type(n) is int for n in actual)
        and actual == pair
    )


def checked_image(data, index, code, revision, *, pair=None):
    """Only paint the requested pair, with rectangles confined to that image."""
    if not matches_pair(data, pair):
        return None
    image = data.get("image")
    width, height = data.get("width"), data.get("height")
    left, right = data.get("left"), data.get("right")
    boxes = data.get("boxes")
    if (
        type(data.get("revision")) is not int
        or data["revision"] != revision
        or type(data.get("index")) is not int
        or data["index"] != index
        or data.get("code") != code
        or type(width) is not int
        or type(height) is not int
        or not 0 < width <= 3072
        or width % 2
        or not 0 < height <= 1536
        or not isinstance(image, QImage)
        or image.format() != QImage.Format.Format_RGB888
        or image.width() != width
        or image.height() != height
        or type(boxes) is not list
        or len(boxes) > 576
        or bool(boxes) != (code == "D")
    ):
        return None
    for size, absent in ((left, "S"), (right, "W")):
        if not _ints(size, 2):
            return None
        if absent == code:
            if size != [0, 0]:
                return None
        elif not (0 < size[0] <= width // 2 and 0 < size[1] <= height):
            return None
    if 2 * max(left[0], right[0]) != width or max(left[1], right[1]) != height:
        return None
    if code in ("D", "=", "R") and left != right:
        return None
    for box in boxes:
        if not _ints(box, 4) or not (
            0 <= box[0] < box[2] <= left[0] and 0 <= box[1] < box[3] <= left[1]
        ):
            return None
    return image
