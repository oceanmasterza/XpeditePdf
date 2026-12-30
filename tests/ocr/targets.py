"""Generated scanner targets. No font files or document samples are distributed."""

import io

from PIL import Image, ImageDraw, ImageFont

SAMPLES = {
    "eng": ("Invoice number 7821", "The final amount is 250 dollars"),
    "spa": ("Factura número 7821", "El importe final es de 250 euros"),
    "deu": ("Rechnung Nummer 7821", "Der Betrag ist 250 Euro"),
    "fra": ("Facture numéro 7821", "Le montant final est de 250 euros"),
}


def scan(lines, width=1700, height=480):
    """Draw words individually, saving the exact non-white ink bounds."""
    page = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(page)
    font = ImageFont.truetype("arial.ttf", 72)
    boxes = []
    for i, line in enumerate(lines):
        x = 80
        y = 70 + i * 120
        for word in line.split():
            draw.text((x, y), word, font=font, fill=0)
            ink = font.getmask(word).getbbox()
            left, top, *_ = draw.textbbox((x, y), word, font=font)
            boxes.append((left + ink[0], top + ink[1], left + ink[2], top + ink[3]))
            x += round(font.getlength(word + " "))
        assert x < width
    output = io.BytesIO()
    page.save(output, format="PNG", dpi=(300, 300))
    return output.getvalue(), boxes
