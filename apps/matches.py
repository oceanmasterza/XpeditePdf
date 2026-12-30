"""Only whole words whose geometry agrees with the current search results."""

from collections import Counter
from itertools import groupby


def _extent(line):
    boxes = [word[:4] for word in line]
    return tuple(op(b[i] for b in boxes) for i, op in enumerate((min, min, max, max)))


def choices(words, hits, query):
    query = query.casefold()
    locations = {}
    for word in words:
        key = tuple(word[:4])
        locations[key] = word if key not in locations else None
    if " " not in query:
        return [
            [word]
            for hit in hits
            if (word := locations.get(tuple(hit))) and word[4].casefold() == query
        ]

    # Native search yields one or more highlight rectangles per phrase.
    # Do not infer a match from substrings, hyphenation or reading order alone.
    tokens = query.split(" ")
    if not all(tokens) or len(tokens) > len(words):
        return []
    rectangles = list(map(tuple, hits))
    index = {box: i for i, box in enumerate(rectangles)}
    counts = Counter(rectangles)
    result = []
    folded = [word[4].casefold() for word in words]
    start = 0
    while start + len(tokens) <= len(words):
        if folded[start] != tokens[0] or folded[start : start + len(tokens)] != tokens:
            start += 1
            continue
        group = words[start : start + len(tokens)]
        start += len(tokens)
        if any(len(w) < 8 or locations[tuple(w[:4])] is None for w in group):
            continue
        spans = [_extent(row) for _, row in groupby(group, key=lambda w: w[5:7])]
        first = index.get(spans[0])
        if (
            first is not None
            and all(counts[s] == 1 for s in spans)
            and rectangles[first : first + len(spans)] == spans
        ):
            result.append((first, group))
    return [group for _, group in sorted(result, key=lambda r: r[0])]
