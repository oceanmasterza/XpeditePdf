"""Keep numbers within their line and field even with verified older worker replies."""

from threading import Event

import pytest
from PySide6.QtTest import QTest

from apps import review_translation
from apps.theme import style
from core.translation import Translation, TranslationSession
from core.translation.glossary import Glossary
from core.translation.quantities import check
from tests.translation.test_review_translation import owner as owner


def field(source, target):
    return check(source, Translation(target, ("Other warning",)), None)


@pytest.mark.parametrize(
    "source,target",
    [
        ("Set - .04 V", "Ajustar .04 V"),
        ("Set −,5 kHz", "Ajustar ,5 kHz"),
        ("Advance 1e-3 mm", "Avanzar 1-3 mm"),
        ("Read .5E+6 Hz", "Leer .5+6 Hz"),
        ("Speed .75 km/h", "Velocidad .75 mm/h"),
        ("Height 3 ft", "Altura 3 m"),
        ("25 Pa and 25 mL", "25 mL y 25 Pa"),
        ("Budget .75 USD", "Presupuesto .75 EUR"),
        ("No data", "10"),
    ],
)
def test_changed_quantities_do_not_move_between_fields(source, target):
    result = field(f"Open\t{source}\u2028Next", f"Abrir\t{target}\u2028Siguiente")
    assert result.text == f"Abrir\t{source}\u2028Siguiente"
    assert result.warnings[0] == "Other warning"
    assert "quantity" in result.warnings[1]


def test_boundary_loss_preserves_entire_passage():
    result = field("Stop .5%\t3\nGo", "Alto .5% 3\nIr")
    assert result.text == "Stop .5%\t3\nGo"
    assert "boundaries" in result.warnings[1]


def test_warn_once_for_repeated_cells_and_keep_number_of_places():
    result = field(
        ".25, .7%, 0.05 USD\t.5 kg\t.25 kg\t,75 L", ",25, ,7%, 0,05 USD\t5 kg\t25 kg\t.75 L"
    )
    assert result.text == ".25, .7%, 0.05 USD\t.5 kg\t.25 kg\t,75 L"
    assert len(result.warnings) == 3


def test_preserve_markup_free_reviews_and_hidden_field_boundaries(owner):
    class Model(TranslationSession):
        def __init__(self):
            pass

        def _infer(self, text, *, cancel):
            # Even with synthetic tabs around references and glossary replacements
            # the application must validate the remaining fields individually.
            assert "https" not in text and "Code" not in text
            return Translation(text.replace("Open", "Abrir").replace(".25", "25"), ())

    source = "Open\nUse .25 kg of salt.\nCode https://example.org/42"
    result = Glossary([dict(source="Code", target="Código")]).translate(Model(), source)
    assert result.text == "Abrir\nUse .25 kg of salt.\nCódigo https://example.org/42"
    assert len(result.warnings) == 3
    style(owner, True)
    owner.show()
    data = dict(source=source, translation=result.text, warnings=result.warnings)
    dialog = review_translation.show(owner, data, "en-es", 0, False)
    QTest.qWait(40)
    try:
        assert (
            dialog.model.index(1, 1).data()
            == dialog.model.index(1, 0).data()
            == "Use .25 kg of salt."
        )
        assert dialog.warning.isVisible() and "quantity changed" in dialog.warning.toPlainText()
    finally:
        dialog.done_button.click()


def test_cancellation_still_wins_after_model_reply():
    stop = Event()
    stop.set()
    with pytest.raises(InterruptedError):
        check("1 V", Translation("1 V", ()), stop)
