"""Standalone console probe of the offline pack in a frozen Python process."""

from core.translation import TranslationSession


def exercise(pair, first, second, keyword):
    with TranslationSession(pair) as reader:
        sample = first + "\u2028" + second + "\u2029" + first
        result = reader.translate(sample).text
        left = reader.translate(first).text
        right = reader.translate(second).text
        if keyword not in left.casefold() or not right or right == second:
            raise RuntimeError("Unexpected model output.")
        if result != left + "\u2028" + right + "\u2029" + left:
            raise RuntimeError("Unicode separators lost text.")
        controlled = first + " \u2067RTL\u2069."
        warning = reader.translate(controlled)
        if warning.text != left + " \u2067RTL\u2069." or not warning.warnings:
            raise RuntimeError("Missing warning about formatting controls.")


if __name__ == "__main__":
    exercise("en-es", "Hello world.", "Wait here.", "mundo")
    exercise("es-en", "Hola mundo.", "La puerta está abierta.", "world")
    print("Frozen client checked both directions, line boundaries and formatting controls.")
