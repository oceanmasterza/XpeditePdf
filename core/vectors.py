"""Edit directly painted paths, keeping the graphics state and paint order."""

import re
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite

import pymupdf as pdf

from . import vector_paint
from .page_objects import page_resources
from .placements import content_copy
from .text_stream import _number, _tokens, guard

m = pdf.mupdf
_COUNTS = {b"m": 2, b"l": 2, b"c": 6, b"v": 4, b"y": 4, b"re": 4, b"h": 0}
_PAINT = b"S s F f f* B B* b b*".split()
_LIMIT = 8192
# A page-local editing hint immediately before the paint operator. PDF
# consumers ignore comments, so path geometry and stacking are unchanged.
_GROUP = re.compile(rb"\n%XpediteGroup1 ([0-9a-f]{32}) ([1-9][0-9]{0,3})\n\Z")


@dataclass
class Path:
    slot: int
    stream: int
    matrix: pdf.Matrix
    parts: list
    paint: bytes
    start: int
    end: int
    width: float = 0
    style: tuple = ()
    group: bytes = b""
    state: tuple = vector_paint.DEFAULT
    background: bool = False

    def commands(self):
        result = []
        for _, _, op, points in self.parts:
            result.append([op, *(v for pt in points for v in pt * self.matrix)])
        if self.paint in (b"s", b"b", b"b*"):
            result.append(["h"])
        return result

    def bounds(self):
        points = [pt * self.matrix for *_, row in self.parts for pt in row]
        x, y = zip(*points)
        return pdf.Rect(min(x), min(y), max(x), max(y))

    def public(self):
        return dict(
            group=self.group.decode("ascii").strip(),
            commands=self.commands(),
            box=list(self.bounds()),
            width=self.width,
            fill=self.paint not in (b"S", b"s"),
            even=self.paint.endswith(b"*"),
        )


def _points(op, values):
    if op == b"re":
        x, y, w, h = values
        values = [x, y, x + w, y, x + w, y + h, x, y + h]
    return [pdf.Point(*values[i : i + 2]) for i in range(0, len(values), 2)]


def inspect(page, cancel):
    guard(cancel)
    doc = page.parent
    if page.get_xobjects() or doc.xref_get_key(page.xref, "StructParents")[0] != "null":
        raise ValueError("Nested forms or tagged page content prevent isolating vector paths.")
    native = m.FzMatrix()
    m.pdf_page_transform(page._pdf_page(), m.FzRect(), native)
    matrix = pdf.Matrix(pdf.JM_py_from_matrix(native))
    _, resources = page_resources(page)
    state = vector_paint.DEFAULT
    stack, paths = [], []
    total = count = 0
    digest = sha256(repr((page.number, tuple(matrix), tuple(page.rect))).encode())
    streams = page.get_contents()
    if len(streams) > 2048:
        raise ValueError("Too many content streams for vector editing.")
    for slot, stream in enumerate(streams):
        if set(doc.xref_get_keys(stream)) - {"Filter", "DecodeParms", "Length"}:
            raise ValueError("Cannot edit a stream with additional metadata.")
        raw = doc.xref_stream(stream)
        total += len(raw)
        if total > 16 * 1024**2:
            raise ValueError("Page content is too large for vector editing.")
        digest.update(sha256(raw).digest())
        args, parts = [], []
        for kind, op, start, end in _tokens(raw, cancel):
            if kind != m.PDF_TOK_KEYWORD:
                if len(args) < 7:
                    args.append((op, start))
                continue
            if op in (b"BI", b"W", b"W*", b"BMC", b"BDC", b"sh", b"scn", b"SCN"):
                raise ValueError(
                    "Clipping, layers, inline images or special paint prevent safe path editing."
                )
            if op == b"Tr" and [v for v, _ in args] != [b"0"]:
                raise ValueError("Special text rendering prevents editing paths.")
            if op in (b"q", b"Q", b"cm", b"gs", b"BT", b"Do") and parts:
                raise ValueError("A graphics change interrupts a path.")
            if op == b"q":
                stack.append((matrix, state))
            elif op == b"gs":
                state = vector_paint.read(resources, args, state)
                digest.update(repr(state).encode())
            elif op == b"Q":
                if not stack:
                    raise ValueError("Unbalanced PDF graphics state.")
                matrix, state = stack.pop()
            elif op == b"cm" or op in _COUNTS:
                if len(args) != (6 if op == b"cm" else _COUNTS[op]):
                    raise ValueError("Invalid vector coordinates.")
                nums = [_number(v) for v, _ in args]
                if op == b"cm":
                    matrix = pdf.Matrix(*nums) * matrix
                else:
                    if not parts and op not in (b"m", b"re"):
                        raise ValueError("Path has no starting point.")
                    count += 1
                    if count > _LIMIT:
                        raise ValueError("Too many path segments for interactive editing.")
                    parts.append(
                        (args[0][1] if args else start, end, op.decode("ascii"), _points(op, nums))
                    )
            elif op in _PAINT or op == b"n":
                if parts and op != b"n":
                    if (
                        len(paths) >= 1024
                        or not all(isfinite(v) for v in matrix)
                        or not abs(matrix.a * matrix.d - matrix.b * matrix.c) > 1e-7
                    ):
                        raise ValueError("Too many shapes or an unsupported transformation.")
                    path = Path(slot, stream, matrix, parts, op, start, end, state=state)
                    path.background = raw.startswith(b"%XpeditePdf-Background-1 ")
                    marker = _GROUP.search(raw, max(parts[-1][1], start - 64), start)
                    if marker:
                        path.group = marker[0]
                    paths.append(path)
                parts = []
            args = []
        if parts or args:
            raise ValueError("Cannot isolate a path spanning content streams.")
    if stack:
        raise ValueError("Unbalanced PDF graphics state.")
    guard(cancel)
    counts = {}
    for path in paths:
        if path.group:
            counts[path.group] = counts.get(path.group, 0) + 1
    for path in paths:
        if path.group and (
            counts[path.group] < 2 or counts[path.group] != int(path.group.split()[-1])
        ):
            # A third-party editor may have removed or duplicated a member.
            path.group = b""
    drawings = page.get_drawings()
    if len(drawings) != len(paths):
        raise ValueError("Cannot match painted paths to their PDF instructions.")
    for path, drawing in zip(paths, drawings, strict=True):
        path.style = tuple(
            drawing.get(key)
            for key in (
                "type",
                "color",
                "fill",
                "even_odd",
                "width",
                "lineJoin",
                "lineCap",
                "dashes",
                "stroke_opacity",
                "fill_opacity",
            )
        )
        path.width = float(drawing.get("width") or 0) if "s" in drawing["type"] else 0
        if "s" in drawing["type"] and not path.width:
            path.width = 0.5
        if not all(isfinite(v) and abs(v) < 1e7 for v in path.bounds()):
            raise ValueError("Unsupported path bounds.")
    return digest.hexdigest(), paths


def validate(op):
    if (
        set(op) - {"node", "scale_y", "grouping", "order", "opacity", "blend"}
        != {"kind", "page", "token", "position", "dx", "dy", "scale", "angle", "remove"}
        or op["kind"] != "vector"
        or type(op["page"]) is not int
        or op["page"] < 0
        or not isinstance(op["token"], str)
        or len(op["token"]) != 64
        or type(op["remove"]) is not bool
        or any(
            type(op[k]) not in (int, float) or not -100000 <= op[k] <= 100000
            for k in ("dx", "dy", "angle", "scale")
        )
        or not 1 <= op["scale"] <= 1000
        or (
            "scale_y" in op
            and (type(op["scale_y"]) not in (int, float) or not 1 <= op["scale_y"] <= 1000)
        )
        or not -180 <= op["angle"] <= 180
    ):
        raise ValueError("Invalid vector edit.")
    indices = op["position"]
    if type(indices) is int:
        indices = [indices]
    if (
        not isinstance(indices, list)
        or not 1 <= len(indices) <= 1024
        or any(type(i) is not int or not 0 <= i < 1024 for i in indices)
        or indices != sorted(set(indices))
    ):
        raise ValueError("Select one or more distinct paths in paint order.")
    if "opacity" in op or "blend" in op:
        vector_paint.validate(op)
        return tuple(indices)
    if "order" in op:
        if (
            op["order"] not in ("front", "back", "forward", "backward")
            or "grouping" in op
            or "node" in op
            or op["remove"]
            or op.get("scale_y", 100) != 100
            or (op["dx"], op["dy"], op["angle"], op["scale"]) != (0, 0, 0, 100)
        ):
            raise ValueError("Change stacking separately from other edits.")
        return tuple(indices)
    if "grouping" in op:
        if (
            op["grouping"] not in ("group", "ungroup")
            or len(indices) < 2
            or "node" in op
            or op["remove"]
            or op.get("scale_y", 100) != 100
            or (op["dx"], op["dy"], op["angle"], op["scale"]) != (0, 0, 0, 100)
        ):
            raise ValueError("Group or ungroup paths separately from other changes.")
        return tuple(indices)
    if "node" in op and (
        type(op["node"]) is not int
        or op["node"] < 0
        or len(indices) != 1
        or op["remove"]
        or op["angle"]
        or op["scale"] != 100
        or op.get("scale_y", 100) != 100
    ):
        raise ValueError("Select one point to move on a single path.")
    if (
        not op["remove"]
        and op.get("scale_y", 100) == 100
        and (op["dx"], op["dy"], op["scale"], op["angle"]) == (0, 0, 100, 0)
    ):
        raise ValueError("Choose a move, scale, rotation or deletion.")
    return tuple(indices)


def _encode(name, points):
    def emit(key, row):
        return b" ".join(
            [*(f"{v:.6f}".rstrip("0").rstrip(".").encode() for pt in row for v in pt), key.encode()]
        )

    if name == "re":
        return b" ".join([emit("m", points[:1]), *(emit("l", [p]) for p in points[1:]), b"h"])
    return emit(name, points)


def _raster(page):
    scale = min(3, 1400 / max(page.rect.width, page.rect.height))
    return page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False)


def _rewrite_path(page, path, move, remove, links, raw, pieces, last, cancel, node):
    box = path.bounds()
    transform = path.matrix * move * ~path.matrix
    expected = [pt * path.matrix for *_, points in path.parts for pt in points]
    if node is None:
        expected = [pt * move for pt in expected]
    elif node >= len(expected):
        raise ValueError("Select a point on this path.")
    else:
        expected[node] = expected[node] * move
    if not remove:
        margin = path.width / 2
        visible = page.rect + (margin, margin, -margin, -margin)
        if any(
            not (visible.x0 <= pt.x <= visible.x1 and visible.y0 <= pt.y <= visible.y1)
            for pt in expected
        ):
            raise ValueError("Keep the complete path within the visible page.")
    # A moved or deleted icon must not leave a detached link rectangle.
    # Text and unrelated artwork remain in place and are visible in preview.
    margin = max(0.25, path.width / 2)
    areas = [box + (-margin, -margin, margin, margin)]
    if not remove:
        destination = box * move
        if node is not None:
            x, y = zip(*expected)
            destination = pdf.Rect(min(x), min(y), max(x), max(y))
        areas.append(destination + (-margin, -margin, margin, margin))
    if any(area.intersects(link["from"]) for link in links for area in areas):
        raise ValueError("This path or its destination overlaps a link.")
    cursor = 0
    for start, end, name, points in path.parts:
        guard(cancel)
        pieces.append(raw[last:start])
        if not remove:
            if node is not None and not cursor <= node < cursor + len(points):
                pieces.append(raw[start:end])
            else:
                changed = [
                    pt * transform if node is None or node == cursor + j else pt
                    for j, pt in enumerate(points)
                ]
                pieces.extend((b" ", _encode(name, changed), b" "))
            cursor += len(points)
        last = end
    pieces.append(raw[last : path.start - (len(path.group) if remove else 0)])
    pieces.append(b" " if remove else path.paint)
    return path.end, expected


def _paint_order(paths, indices, action):
    chosen = set(indices)
    remaining = [i for i in range(len(paths)) if i not in chosen]
    if action in ("front", "back"):
        order = remaining + list(indices) if action == "front" else list(indices) + remaining
    else:
        order = list(range(len(paths)))
        forward = action == "forward"
        for i in reversed(indices) if forward else indices:
            j = i + (1 if forward else -1)
            if 0 <= j < len(order) and order[j] not in chosen:
                order[i], order[j] = order[j], order[i]
    if order == list(range(len(paths))):
        raise ValueError("The selection is already at that end of the stack.")
    return order


def _paint_sources(page, paths, low, high, cancel):
    # Copy the actual device colour and line operators, including inherited
    # values. Leave their originals in place for subsequent text and shapes.
    state = {b"g": b"0 g", b"G": b"0 G", b"w": b"1 w", b"J": b"0 J", b"j": b"0 j", b"M": b"10 M"}
    stack = []
    sources = {}
    index = 0
    building = False
    text = False
    for stream in page.get_contents():
        raw = page.parent.xref_stream(stream)
        args = []
        for kind, op, start, end in _tokens(raw, cancel):
            if kind != m.PDF_TOK_KEYWORD:
                if len(args) < 7:
                    args.append(op)
                continue
            if op in _COUNTS:
                building = True
            elif op in _PAINT or op == b"n":
                if building and op != b"n":
                    if index >= low:
                        path = paths[index]
                        if text or path.start != start or path.stream != stream:
                            raise ValueError("Cannot isolate this paint operation.")
                        sources[index] = (
                            b" q "
                            + b" ".join(state.values())
                            + b" "
                            + raw[path.parts[0][0] : end]
                            + b" Q "
                        )
                        if index == high:
                            return sources
                    index += 1
                building = False
            elif building and low <= index <= high:
                raise ValueError("A graphics change interrupts the selected artwork.")
            elif op == b"q":
                if len(stack) >= 48:
                    raise ValueError("Too many nested graphics states to reorder.")
                stack.append(state.copy())
            elif op == b"Q":
                state = stack.pop()
            elif op in (b"g", b"G", b"rg", b"RG", b"k", b"K", b"w", b"J", b"j", b"M"):
                count = {b"rg": 3, b"RG": 3, b"k": 4, b"K": 4}.get(op, 1)
                if len(args) != count or any(
                    len(v) > 64 or not re.fullmatch(rb"[+-]?(?:[0-9]+[.]?[0-9]*|[.][0-9]+)", v)
                    for v in args
                ):
                    raise ValueError("Unsupported paint parameters.")
                key = {b"rg": b"g", b"k": b"g", b"RG": b"G", b"K": b"G"}.get(op, op)
                state[key] = b" ".join([*args, op])
            elif op in (b"gs", b"cs", b"CS", b"sc", b"SC", b"d", b"i", b"ri"):
                raise ValueError("Special colour or stroke settings prevent reordering.")
            elif op != b"cm":
                if low < index <= high:
                    raise ValueError("Cannot move artwork across text or other page content.")
                if op in (b"BT", b"ET"):
                    text = op == b"BT"
            args = []
    raise ValueError("Cannot locate the selected artwork.")


def _reorder(doc, page, paths, indices, action, cancel):
    order = _paint_order(paths, indices, action)
    changed = [i for i, j in enumerate(order) if i != j]
    low, high = changed[0], changed[-1]
    links = page.get_links()
    slots = {}
    for i in changed:
        path = paths[i]
        pad = max(0.25, path.width / 2)
        area = path.bounds() + (-pad, -pad, pad, pad)
        if any(area.intersects(link["from"]) for link in links):
            raise ValueError("This artwork overlaps a link.")
        slots.setdefault(path.slot, []).append(i)
    sources = _paint_sources(page, paths, low, high, cancel)
    native = pdf._as_pdf_document(doc)
    owner = m.pdf_lookup_page_obj(native, page.number)
    for members in slots.values():
        guard(cancel)
        first = paths[members[0]]
        raw = doc.xref_stream(first.stream)
        pieces = []
        last = 0
        for i in members:
            path = paths[i]
            source = paths[order[i]]
            paint = sources[order[i]]
            if tuple(path.matrix) != tuple(source.matrix):
                relative = source.matrix * ~path.matrix
                if not all(isfinite(v) and abs(v) < 1e7 for v in relative):
                    raise ValueError("Incompatible path coordinate systems.")
                paint = b" q " + _encode("cm", [relative]) + b" " + paint + b" Q "
            pieces.extend((raw[last : path.parts[0][0]], paint))
            last = path.end
        pieces.append(raw[last:])
        result = content_copy(native, owner, first, b"".join(pieces))
        m.pdf_dict_puts(owner, "Contents", result)
    _, after = inspect(doc.reload_page(page), cancel)
    if len(after) != len(paths):
        raise ValueError("Unexpected path count after reordering.")
    for path, i in zip(after, order, strict=True):
        old = paths[i]
        if path.public() != old.public() or path.style != old.style or path.paint != old.paint:
            raise ValueError("Reordering would change the artwork.")
    guard(cancel)


def apply(doc, page, op, cancel):
    indices = validate(op)
    token, paths = inspect(page, cancel)
    if token != op["token"] or indices[-1] >= len(paths):
        raise ValueError("The page changed. Select the paths again.")
    if any(paths[i].background for i in indices):
        raise ValueError("Use Page background to change this background.")
    selected = {paths[i].group for i in indices}
    grouping = op.get("grouping")
    if any(
        path.group and path.group in selected and i not in indices for i, path in enumerate(paths)
    ):
        raise ValueError("Select every member of the group.")
    if "opacity" in op or "blend" in op:
        return vector_paint.apply(doc, page, paths, indices, op, cancel)
    if "order" in op:
        return _reorder(doc, page, paths, indices, op["order"], cancel)
    if grouping == "group" and selected != {b""}:
        raise ValueError("Ungroup the selected paths first.")
    if grouping == "ungroup" and (len(selected) != 1 or b"" in selected):
        raise ValueError("Select one existing group.")
    marker = b""
    if grouping == "group":
        marker = f"\n%XpediteGroup1 {token[:32]} {len(indices)}\n".encode()
    slots = {}
    boxes = []
    for index in indices:
        path = paths[index]
        slots.setdefault(path.slot, []).append(index)
        boxes.append(path.bounds())
    # Rect union discards horizontal and vertical lines with zero area.
    center = pdf.Point(
        (min(b.x0 for b in boxes) + max(b.x1 for b in boxes)) / 2,
        (min(b.y0 for b in boxes) + max(b.y1 for b in boxes)) / 2,
    )
    # Scale along displayed axes before turning the selection. Preserve the
    # original multiplication order for uniform transforms in old journals.
    scale_x = op["scale"]
    scale_y = op.get("scale_y", scale_x)
    resize = pdf.Matrix(scale_x / 100, scale_y / 100)
    turn = pdf.Matrix(op["angle"])
    first, second = (turn, resize) if scale_x == scale_y else (resize, turn)
    move = (
        pdf.Matrix(1, 0, 0, 1, -center.x, -center.y)
        * first
        * second
        * pdf.Matrix(1, 0, 0, 1, center.x + op["dx"], center.y + op["dy"])
    )
    before = sha256(_raster(page).samples).digest()
    native = pdf._as_pdf_document(doc)
    owner = m.pdf_lookup_page_obj(native, page.number)
    links = page.get_links()
    targets = {}
    for members in slots.values():
        guard(cancel)
        first = paths[members[0]]
        raw = doc.xref_stream(first.stream)
        pieces = []
        last = 0
        for index in members:
            if grouping:
                guard(cancel)
                path = paths[index]
                pieces.extend((raw[last : path.start - len(path.group)], marker))
                last = path.start
                continue
            last, targets[index] = _rewrite_path(
                page,
                paths[index],
                move,
                op["remove"],
                links,
                raw,
                pieces,
                last,
                cancel,
                op.get("node"),
            )
        pieces.append(raw[last:])
        result = content_copy(native, owner, first, b"".join(pieces))
        m.pdf_dict_puts(owner, "Contents", result)
    page = doc.reload_page(page)
    _, after = inspect(page, cancel)
    if len(after) != len(paths) - (len(indices) if op["remove"] else 0):
        raise ValueError("Unexpected number of paths after editing.")
    removed = 0
    for i, old in enumerate(paths):
        if i in targets and op["remove"]:
            removed += 1
            continue
        current = after[i - removed]
        if current.state != old.state or current.style != old.style or current.paint != old.paint:
            raise ValueError("Unexpected change in path appearance.")
        if grouping and i in indices:
            if current.group != marker or current.commands() != old.commands():
                raise ValueError("Could not verify path grouping.")
        elif i in targets:
            if current.group != old.group:
                raise ValueError("Unexpected change in path grouping.")
            expected = targets[i]
            actual = [pt * current.matrix for *_, points in current.parts for pt in points]
            if len(actual) != len(expected) or any(
                abs(a - b) > 0.01 for a, b in zip(actual, expected, strict=True)
            ):
                raise ValueError("Could not verify the transformed coordinates.")
        elif old.public() != current.public():
            raise ValueError("A neighbouring path changed.")
    same = sha256(_raster(page).samples).digest() == before
    if grouping and not same:
        raise ValueError("Grouping changed the page appearance.")
    if not grouping and same:
        raise ValueError("This edit has no visible effect at preview resolution.")
    guard(cancel)


def review(session, index, cancel, change=None):
    if session.reason:
        raise ValueError(session.reason)
    session._check_source_pages(cancel)
    if change is None:
        page = session.doc[index]
        token, paths = inspect(page, cancel)
        if not paths:
            raise ValueError("No editable vector paths on this page.")
        data = dict(
            modes=list(vector_paint.MODES),
            token=token,
            paths=[path.public() for path in paths],
            size=list(page.rect.br),
        )
        raster = _raster(page)
    else:
        op = dict(kind="vector", page=index, **change)
        validate(op)
        with closing(session._candidate([*session.past, op], cancel)) as candidate:
            raster = _raster(candidate[index])
            data = dict(token=op["token"])
    guard(cancel)
    return dict(data, width=raster.width, height=raster.height), raster
