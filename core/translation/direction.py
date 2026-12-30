"""Conservative direction hints for the two installed language directions.

Only inspect a bounded prefix. Count each cue once, even in a repeated heading.
No text or prediction is retained between calls.
"""

import re

_WORD = re.compile(r"[^\W\d_]+")
_EN = frozenset(
    """
the and with from this that these those when which where what who why how
for are been has have had was will would should can could must may shall were
into before after between through under without about until above below during
there here than then out any some each other they them their your you our we
please check use make keep open close read send save enter select return sign
page file report number date time all only first next last more new
""".split()
)
_ES = frozenset(
    """
el los las del al por para con sin que desde entre hasta antes después bajo
sobre cuando donde como cómo qué quién hay son está están estaba ha han sido
tiene tienen puede pueden debe deben sea será fueron este estos estas esa ese
una unos unas sus su esta cada otro otra más también todos todas solo aquí
usted nuestro nuestra favor revise compruebe abra cierre guarde seleccione
envíe firme página archivo informe número fecha hora primero primera último
""".split()
)
# Shared function words can support, but never determine, a prediction.
_EN_SUPPORT = frozenset("of in a an is it to on at by as not do if or but".split())
_ES_SUPPORT = frozenset("de la y en o un no se si es lo le les a e".split())


# Several common Spanish words also occur in Portuguese, Italian and French.
# Require an additional cue before labelling a passage as Spanish.
_ES_DISTINCT = frozenset(
    """
el los las desde hasta cuando después donde cómo qué quién hay están tienen
puede pueden debe deben será fueron estos esas unos unas otro otra más también
aquí usted nuestro nuestra revise compruebe abra cierre guarde envíe firme
archivo fecha antes su ellos porque aunque
""".split()
)
_VOCABULARY = _EN | _EN_SUPPORT | _ES | _ES_SUPPORT | _ES_DISTINCT


def detect(text):
    """Return en, es, mixed or None. Do not infer an unsupported language."""
    tokens = set()
    for match in _WORD.finditer(text, 0, 32768):
        if match.end() - match.start() <= 16:
            word = match.group().casefold()
            if word in _VOCABULARY:
                tokens.add(word)
    en, es = len(tokens & _EN), len(tokens & _ES)
    strong_en = en >= 2 and en + len(tokens & _EN_SUPPORT) >= 4
    strong_es = es >= 2 and es + len(tokens & _ES_SUPPORT) >= 4 and bool(tokens & _ES_DISTINCT)
    if strong_en and strong_es:
        return "mixed"
    if strong_en and en >= 2 * es:
        return "en"
    if strong_es and es >= 2 * en:
        return "es"
    return None


def direction_notes(text, pair):
    detected = detect(text)
    if detected == "mixed":
        return ("This passage may contain both English and Spanish. Check each section.",)
    if detected and detected != pair[:2]:
        language = "English" if detected == "en" else "Spanish"
        return (f"The original may already be in {language}. Check the translation direction.",)
    return ()
