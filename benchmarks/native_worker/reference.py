"""Minimal serial PyMuPDF child for comparison. No Qt or Reader imports."""

import sys


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in (
        "colour",
        "angles",
        "long",
        "bad",
        "huge",
        "overflow",
    ):
        return 2
    sys.path.insert(0, sys.argv[2])
    name = sys.argv[1] + ".pdf"
    doc = None
    output = sys.stdout.buffer
    for k in range(25):
        line = sys.stdin.buffer.readline(64)
        if not line:
            if doc:
                doc.close()
            return 0
        if not line.endswith(b"\n") or k == 24:
            return 2
        if not line[:-1].isdigit() or len(line) > 7:
            output.write(b"E input\n")
        else:
            if doc is None:
                import pymupdf

                try:
                    doc = pymupdf.open(name)
                except pymupdf.FileDataError:
                    pass
            index = int(line)
            if doc is None or doc.needs_pass or doc.is_repaired or not 1 <= len(doc) <= 100000:
                output.write(b"E pdf\n")
            elif index >= len(doc):
                output.write(b"E page\n")
            else:
                page = doc[index]
                matrix = pymupdf.Matrix(4 / 3, 4 / 3)
                area = (page.rect * matrix).irect
                w, h = area.width, area.height
                if not (0 < w <= 2048 and 0 < h <= 2048 and w * h <= 2_000_000):
                    output.write(b"E render\n")
                else:
                    pix = page.get_pixmap(matrix=matrix, alpha=False)
                    text = page.get_text("text", flags=pymupdf.TEXTFLAGS_TEXT).encode("utf-8")
                    if len(text) > 16384 or (pix.width, pix.height, pix.stride) != (w, h, 3 * w):
                        del pix, text, page
                        output.write(b"E render\n")
                        output.flush()
                        continue
                    output.write(f"P {len(doc)} {index} {w} {h} {len(text)}\n".encode("ascii"))
                    output.write(text)
                    output.write(pix.samples_mv)
                    del pix, text
                del page
        output.flush()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
