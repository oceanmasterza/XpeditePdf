"""Draw a pair of fictional travel postcards for the image importer."""

import argparse
from functools import cache
from io import BytesIO
from pathlib import Path
from random import Random

import reportlab
from PIL import Image, ImageDraw, ImageFont

INK, PAPER = "#102e3b", "#fff5d9"
FONTS = Path(reportlab.__file__).parent / "fonts"


class Print:
    """Draw in postcard coordinates, then antialias at twice the design size."""

    def __init__(self, width, height, sky):
        self.width, self.height = width, height
        self.image = Image.new("RGB", (width * 4, height * 4), sky)
        self.draw = ImageDraw.Draw(self.image)

    def shape(self, color, *points):
        self.draw.polygon(tuple(n * 4 for n in points), fill=color)

    def line(self, color, width, *points):
        self.draw.line(tuple(n * 4 for n in points), fill=color, width=round(4 * width))

    def box(self, color, x, y, w, h):
        self.draw.rectangle((4 * x, 4 * y, 4 * (x + w), 4 * (y + h)), fill=color)

    def sun(self, color, x, y, r):
        self.draw.ellipse((4 * (x - r), 4 * (y - r), 4 * (x + r), 4 * (y + r)), fill=color)

    def text(self, x, y, value, size, color=PAPER):
        font = ImageFont.truetype(FONTS / "VeraBd.ttf", size * 4)
        self.draw.text((x * 4, y * 4), value, font=font, fill=color, anchor="ls")

    def title(self, number, place, route, color):
        x, y = 32, self.height - (20 if number == 1 else 26)
        self.box(INK, 0, self.height - 84, self.width, 84)
        self.text(x, y - 21, place, 32)
        self.text(x + 2, y - 3, route, 9, color)
        self.line(PAPER, 0.6, self.width - 74, y - 47, self.width - 74, y - 3)
        self.text(self.width - 62, y - 33, "POST", 8, color)
        self.text(self.width - 64, y - 7, f"0{number}", 21)

    def finish(self):
        return self.image.resize((self.width * 2, self.height * 2), Image.Resampling.LANCZOS)


def coast():
    p = Print(540, 360, "#ffbd82")
    p.sun(PAPER, 367, 105, 47)
    for x, y, w in ((34, 42, 93), (63, 49, 85), (387, 88, 110), (449, 96, 118)):
        p.box("#ffe6ae", x, y, w, 2)
    for x, y in ((194, 61), (169, 81), (221, 73)):
        p.line(INK, 1.5, x - 9, y, x - 4, y + 1, x, y + 5, x + 5, y, x + 9, y - 1)
    p.shape("#e77556", 0, 113, 175, 151, 242, 186, 347, 154, 540, 103, 540, 201, 0, 201)
    p.shape("#bb5660", 540, 105, 503, 112, 478, 147, 426, 153, 371, 188, 540, 205)
    p.shape("#25576b", 540, 141, 486, 165, 467, 164, 447, 181, 403, 191, 540, 193)
    p.box("#239399", 0, 192, 540, 90)
    p.box("#147887", 0, 226, 540, 55)
    p.line("#cbebcc", 1.4, 0, 192, 540, 192)
    rng = Random(301)
    for _ in range(53):
        x, y = rng.randrange(172, 534), rng.randrange(196, 275)
        p.line("#57b5ad", 0.8, x, y, x + rng.randrange(6, 40), y)
    for y in range(195, 238, 4):
        d = rng.randrange(6, 25)
        p.box("#ffdf9e", 367 - d, y, d * 2, 1)

    # Cutter and its reflection.
    p.shape(PAPER, 292, 158, 292, 232, 254, 232)
    p.shape("#f0784d", 297, 168, 326, 232, 297, 232)
    p.line(INK, 1, 295, 156, 295, 237)
    p.shape(INK, 251, 236, 329, 236, 318, 244, 261, 244)
    p.line(PAPER, 1.3, 255, 245, 327, 245)
    for y, w in ((248, 38), (252, 27), (256, 17)):
        p.box("#0c6072", 290 - w, y, w * 2, 1)

    # Headland and striped lantern tower.
    p.shape("#164e60", 0, 141, 55, 161, 131, 151, 170, 190, 198, 196, 222, 226, 0, 226)
    p.shape("#328076", 0, 187, 64, 155, 140, 154, 162, 173, 114, 168, 87, 198, 0, 220)
    p.shape(PAPER, 92, 83, 110, 83, 119, 155, 83, 155)
    p.shape("#d9543d", 90, 98, 112, 98, 114, 113, 88, 113)
    p.shape("#d9543d", 86, 128, 116, 128, 118, 143, 84, 143)
    p.box(INK, 91, 65, 20, 17)
    p.box("#ffcf69", 94, 67, 14, 11)
    p.line(INK, 1.5, 101, 51, 101, 78)
    p.box(INK, 86, 80, 30, 4)
    p.shape(INK, 88, 65, 101, 55, 114, 65)
    p.box(PAPER, 118, 136, 28, 21)
    p.shape("#b94539", 112, 137, 122, 126, 142, 126, 152, 137)
    p.box(INK, 127, 142, 7, 15)
    p.shape(INK, 0, 182, 82, 217, 128, 219, 166, 263, 246, 278, 540, 248, 540, 280, 0, 280)
    p.title(1, "Mistral Bay", "LIGHTHOUSE WALK     /     SOUTH SHORE", "#ffb387")
    return p.finish()


def summit():
    p = Print(360, 540, "#364369")
    for y, color in ((148, "#685682"), (188, "#be6377"), (222, "#f29067"), (246, "#fec273")):
        p.box(color, 0, y, 360, 160)
    rng = Random(641)
    for _ in range(88):
        x, y = rng.randrange(16, 345), rng.randrange(16, 146)
        r = rng.choice((0.3, 0.5, 0.8))
        if (x - 264) ** 2 + (y - 79) ** 2 > 31**2:
            p.sun("#ffe7bd", x, y, r)
    for x, y in ((59, 120), (109, 65), (229, 124)):
        p.shape(
            PAPER,
            x,
            y - 6,
            x + 1,
            y - 1,
            x + 4,
            y,
            x + 1,
            y + 1,
            x,
            y + 6,
            x - 1,
            y + 1,
            x - 4,
            y,
            x - 1,
            y - 1,
        )
    p.sun("#ffdf9f", 264, 79, 25)
    p.sun("#364369", 254, 71, 23)
    p.shape("#9d5872", 0, 241, 62, 190, 151, 258, 238, 251, 334, 199, 360, 225, 360, 350, 0, 350)
    p.shape(
        "#4b4167",
        0,
        336,
        99,
        234,
        129,
        226,
        185,
        139,
        218,
        205,
        252,
        225,
        273,
        270,
        360,
        321,
        360,
        372,
        0,
        372,
    )
    p.shape(
        "#f08a6e",
        0,
        336,
        99,
        234,
        129,
        226,
        185,
        139,
        170,
        214,
        150,
        232,
        167,
        245,
        115,
        260,
        76,
        308,
    )
    p.shape(PAPER, 129, 226, 185, 139, 218, 205, 204, 196, 197, 205, 183, 170, 161, 218, 158, 201)
    p.shape("#afa3b9", 183, 170, 185, 139, 218, 205, 204, 196, 197, 205)
    p.shape("#253c58", 0, 237, 79, 301, 108, 298, 208, 357, 304, 277, 360, 258, 360, 420, 0, 420)

    def spruce(x, y, h, color):
        p.box(color, x - h / 60, y - h * 0.6, h / 30, h * 0.6)
        for step in range(4):
            top, span = y - h + h * 0.16 * step, h * (0.07 + 0.035 * step)
            p.shape(color, x, top, x + span, top + h * 0.4, x - span, top + h * 0.4)

    for x in range(0, 372, 9):
        spruce(x, 362 + min(x, 360 - x) / 4, rng.randrange(23, 80), "#1b3349")
    p.shape("#1b3349", 0, 349, 180, 389, 360, 349, 360, 470, 0, 470)
    p.shape("#9e6476", 0, 456, 0, 391, 130, 382, 240, 401, 360, 379, 360, 456)
    p.box("#7b3c43", 136, 364, 76, 34)
    p.box("#cd634d", 136, 364, 35, 34)
    p.box(INK, 186, 325, 7, 19)
    p.box(INK, 185, 325, 9, 3)
    p.shape(INK, 126, 367, 153, 339, 196, 339, 221, 367)
    p.shape("#cd634d", 136, 367, 153, 347, 171, 367)
    p.line(PAPER, 2, 126, 367, 153, 339, 196, 339)
    for x in (147, 177, 194):
        p.box("#ffc660", x, 374, 11, 11)
        p.line("#783844", 1, x + 5, 374, x + 5, 385)
    p.shape(INK, 0, 383, 270, 442, 360, 395, 360, 460, 0, 460)
    for x, h in ((32, 172), (71, 108), (99, 55), (286, 112), (322, 194)):
        spruce(x, 437, h, INK)
    p.title(2, "Ember Peak", "NIGHT TRAIL     /     HIGH COUNTRY", "#ffb387")

    # A transparent cut edge and translucent shadow exercise the PDF soft mask.
    card = p.finish()
    mask = Image.new("L", card.size)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((20, 29, 699, 1069), radius=34, fill=80)
    draw.rounded_rectangle((20, 20, 699, 1060), radius=34, fill=255)
    card.putalpha(mask)
    return card


@cache
def encoded():
    first, second = BytesIO(), BytesIO()
    exif = Image.Exif()
    exif[274] = 6
    coast().transpose(Image.Transpose.ROTATE_90).save(
        first, format="JPEG", quality=95, subsampling=0, dpi=(180, 180), exif=exif
    )
    summit().save(second, format="PNG", dpi=(144, 144))
    return first.getvalue(), second.getvalue()


def generate(folder) -> tuple[Path, Path]:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    paths = folder / "01 Mistral Bay.jpg", folder / "02 Ember Peak.png"
    for path, data in zip(paths, encoded(), strict=True):
        if path.exists() and path.stat().st_size == len(data) and path.read_bytes() == data:
            continue
        with path.open("xb") as output:
            output.write(data)
    return paths


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=Path("build/examples"))
    for path in generate(parser.parse_args().folder):
        print(path.resolve())
