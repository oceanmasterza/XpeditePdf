"""Centred PDF placement for scan correction, shared by preview and writer."""

from math import cos, radians, sin

_ANGLE = "Choose a nonzero correction of up to five degrees."


def _angle(clockwise):
    if type(clockwise) is not int or not 0 < abs(clockwise) <= 500:
        raise ValueError(_ANGLE)


def _size(width, height):
    if not all(type(x) in (int, float) and 12 <= x <= 14_400 for x in (width, height)):
        raise ValueError("This page is outside the supported range of 12 to 14,400 points.")


def geometry(width, height, clockwise):
    """Return a PDF cm matrix. Positive hundredths turn clockwise in the viewer."""
    _size(width, height)
    _angle(clockwise)
    theta = radians(clockwise / 100)
    cosine, sine = cos(theta), sin(theta)
    # Leave a quarter point at the tightest edges for native binary32 rounding.
    scale = min(
        (width - 0.5) / (width * cosine + height * abs(sine)),
        (height - 0.5) / (height * cosine + width * abs(sine)),
    )
    # PDF default user space has y upwards. Rotate about the paper centre.
    a, b = scale * cosine, -scale * sine
    e = (width - a * width + b * height) / 2
    f = (height - b * width - a * height) / 2
    return a, b, -b, a, e, f
