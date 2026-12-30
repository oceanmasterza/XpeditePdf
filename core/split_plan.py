"""An ordered partition of the current pages, shared by preview and worker."""

import re


class SplitPlan:
    def __init__(self, count, chunk_size, ends=None):
        if type(count) is not int or count < 1:
            raise ValueError("A document must contain at least one page.")
        self.count = count
        if ends is None:
            if type(chunk_size) is not int or chunk_size < 1:
                raise ValueError("Choose a positive whole number of pages per file.")
            self.size = chunk_size
            self.files = (count - 1) // chunk_size + 1
            self.ends = None
        else:
            if chunk_size is not None or type(ends) is not list or not 1 <= len(ends) <= count:
                raise ValueError("Choose one valid split method.")
            previous = 0
            for end in ends:
                if type(end) is not int or not previous < end <= count:
                    raise ValueError("Page boundaries must increase and stay within the document.")
                previous = end
            if previous != count:
                raise ValueError(f"Include the final page ({count:,}).")
            self.size = None
            self.ends = tuple(ends)
            self.files = len(ends)
        self.width = max(3, len(str(count)))

    def part(self, index):
        if not 0 <= index < self.files:
            raise IndexError(index)
        if self.ends is None:
            first = index * self.size
            last = min(first + self.size, self.count)
        else:
            first = self.ends[index - 1] if index else 0
            last = self.ends[index]
        name = f"Pages-{first + 1:0{self.width}d}"
        if last > first + 1:
            name += f"-{last:0{self.width}d}"
        return first, last, name + ".pdf"

    def arguments(self):
        if self.ends is None:
            return {"chunk_size": self.size}
        return {"ends": list(self.ends)}


def parse(count, mode, text):
    """Accept one-based inclusive ranges. No omitted or duplicated pages."""
    if len(text) > 32767:
        raise ValueError("Enter at most 32,767 characters.")

    def number(token):
        token = token.strip()
        if not re.fullmatch(r"[0-9]{1,10}", token) or not 1 <= int(token) <= count:
            raise ValueError(
                f"Enter whole numbers from 1 to {count:,} without thousands separators."
            )
        return int(token)

    if mode == "fixed":
        return SplitPlan(count, number(text))
    if mode not in ("after", "ranges"):
        raise ValueError("Choose a split method.")
    ends = []
    for token in text.split(","):
        if mode == "ranges":
            start, sep, end = token.partition("-")
            first = number(start)
            last = number(end) if sep else first
            expected = ends[-1] + 1 if ends else 1
            if first != expected or last < first:
                raise ValueError(
                    f"Start part {len(ends) + 1} at page {expected} and keep pages in order."
                )
        else:
            last = number(token)
            if last == count:
                raise ValueError(
                    "Split before the last page. The final part is included automatically."
                )
        ends.append(last)
    if mode == "after":
        ends.append(count)
    return SplitPlan(count, None, ends)
