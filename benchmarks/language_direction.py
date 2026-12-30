"""Synthetic offline direction checks. Run python -m benchmarks.language_direction.

These examples exercise warning behavior, not translation accuracy. The expected
label is an editorial judgment about whether a warning would be justified from
this excerpt alone. None means withhold judgment, including unsupported languages.
The corpus is deliberately small and balanced by scenario, not by real usage.
"""

import json
from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class Sample:
    case: str
    expected: str | None
    text: str


CASES = (
    Sample(
        "library_en",
        "en",
        "The library will remain open while we repair the windows upstairs. "
        "If you need a quiet desk, ask a member of staff for the key to the reading room.",
    ),
    Sample(
        "library_es",
        "es",
        "La sala infantil abre los sábados por la mañana. Los niños que quieran llevarse "
        "un libro a casa deben presentar el carné de la biblioteca en el mostrador.",
    ),
    Sample(
        "letter_en",
        "en",
        "Thank you for sending us the photographs of the west wall. We have included "
        "two of them in the draft and would welcome your comments before Friday.",
    ),
    Sample(
        "letter_es",
        "es",
        "Hemos recibido las fotografías del patio. Le escribimos para pedirle permiso "
        "para publicar una de ellas en el boletín que saldrá a finales de junio.",
    ),
    Sample(
        "report_en",
        "en",
        "Water levels rose during the night but fell again before noon. The crew found "
        "no damage to the pier and moved the small boats back to their usual berths.",
    ),
    Sample(
        "report_es",
        "es",
        "Las lluvias de abril retrasaron la cosecha. Aunque parte de la fruta se perdió, "
        "los agricultores de la zona lograron entregar todos los pedidos del mercado.",
    ),
    Sample("instruction_en", "en", "Leave the spare key under the mat."),
    Sample("instruction_es", "es", "Guarde una copia de este documento."),
    Sample("button_en", "en", "Save changes"),
    Sample("button_es", "es", "Cerrar ventana"),
    Sample("question_en", "en", "Where should I sign?"),
    Sample("question_es", "es", "¿Cuándo sale el próximo tren?"),
    Sample("heading_en", "en", "RECORD OF CHANGES TO THE APPROVED PLAN"),
    Sample("heading_es", "es", "HORARIO DE ATENCIÓN AL PÚBLICO"),
    Sample(
        "technical_en",
        "en",
        "The inlet pressure was 14.2 kPa at 20 °C. A second probe recorded "
        "the same value after the pump had been idle for ten minutes.",
    ),
    Sample(
        "technical_es",
        "es",
        "La tubería de PVC tiene un diámetro de 80 mm. Un sensor registra la presión "
        "del agua cada 30 s y guarda las lecturas en una tarjeta SD.",
    ),
    Sample(
        "software_en",
        "en",
        "Choose a local folder for the PDF files. The app writes one CSV file per "
        "batch and records the page count in the last column.",
    ),
    Sample(
        "software_es",
        "es",
        "Para enviar el informe en PDF, pulse el botón de la derecha. El sistema "
        "mostrará una vista previa antes de abrir la ventana del correo.",
    ),
    Sample(
        "table_en",
        "en",
        "Item | Units on hand | Next delivery\nBlue paint | 18 | 03 June\n"
        "Window frames | 4 | 11 June\nWood screws | 400 | 12 July",
    ),
    Sample(
        "table_es",
        "es",
        "Producto | Cantidad recibida | Fecha de entrega\nHarina de trigo | 30 kg | 12 de mayo\n"
        "Aceite de oliva | 15 l | 15 de mayo\nLeche | 40 l | 18 de mayo",
    ),
    Sample(
        "ocr_en",
        "en",
        "The origina1 receipt shouId be kept with the order f0rm. "
        "Please check that the totaI amount agrees with the invoice.",
    ),
    Sample(
        "ocr_es",
        "es",
        "E1 recibo debe guardarse con la h0ja de pedido. "
        "Compruebe que el importe totaI coincide con el de la factura.",
    ),
    Sample(
        "broken_lines_en",
        "en",
        "To request a replace-\nment, return the damaged part to the ware-\nhouse "
        "and include a copy of your order.",
    ),
    Sample(
        "unaccented_es",
        "es",
        "El camion llego despues de las seis. El encargado del almacen reviso "
        "la mercancia y firmo el recibo en la entrada.",
    ),
    Sample(
        "names_en",
        "en",
        "María Núñez and José Peña will meet the new students at the entrance "
        "to the Museo de Arte in Málaga.",
    ),
    Sample(
        "names_es",
        "es",
        "John Baker y Mary White nos acompañarán en el recorrido por las calles "
        "del barrio de South Kensington en Londres.",
    ),
    Sample(
        "quoted_label_en",
        "en",
        "The Spanish edition uses the label «Ver más» for the button below the map. "
        "Keep the label on one line when you change the font.",
    ),
    Sample(
        "quoted_label_es",
        "es",
        "La opción «Save as» aparece en la parte inferior del menú. "
        "Elija una carpeta y escriba el nombre del nuevo archivo.",
    ),
    Sample(
        "parallel_notice",
        "mixed",
        "Please leave your ticket on the desk before entering the hall.\n"
        "Deje su entrada en la mesa antes de entrar en la sala.",
    ),
    Sample(
        "parallel_schedule",
        "mixed",
        "La última visita del día comienza a las cinco y termina a las seis.\n"
        "The final tour of the day starts at five and ends at six.",
    ),
    Sample(
        "parallel_columns",
        "mixed",
        "Date of arrival | Fecha de llegada\nName of the visitor | Nombre del visitante\n"
        "Reason for the visit | Motivo de la visita\nSignature | Firma",
    ),
    Sample(
        "parallel_instructions",
        "mixed",
        "Read the instructions before you start. Guarde el recibo de compra. "
        "Keep the box for the return trip. Escriba su nombre en la tapa.",
    ),
    Sample(
        "different_paragraphs",
        "mixed",
        "El taller de cerámica se celebra en el patio de la escuela. "
        "Los alumnos deben traer su propio delantal.\n\n"
        "The music room is on the second floor. Please bring a pencil and a copy of the score.",
    ),
    Sample("short_parallel", "mixed", "Keep the door closed / Mantenga la puerta cerrada"),
    Sample(
        "french_notice",
        None,
        "La porte de la salle de lecture reste ouverte pendant les travaux. "
        "Les visiteurs sont invités à utiliser le passage de droite.",
    ),
    Sample(
        "french_technical",
        None,
        "Le rapport de contrôle indique que la pression de la pompe est stable. "
        "La température de la pièce est de vingt degrés.",
    ),
    Sample("french_label", None, "Date de la demande et signature du responsable"),
    Sample(
        "portuguese_notice",
        None,
        "A biblioteca abre todos os dias de segunda a sexta. Para consultar o catálogo, "
        "basta escrever o nome do autor na caixa de pesquisa.",
    ),
    Sample(
        "portuguese_report",
        None,
        "O técnico confirmou que a entrada de água estava limpa. "
        "Para terminar o serviço, a equipa vai substituir a tampa da caixa.",
    ),
    Sample("portuguese_label", None, "Nome e endereço do responsável pela entrega"),
    Sample(
        "italian_notice",
        None,
        "Per la visita al museo è necessario prenotare un posto. "
        "I biglietti sono disponibili presso la sede del comune.",
    ),
    Sample(
        "italian_report",
        None,
        "Il personale della scuola ha ricevuto una copia del documento. "
        "La data di apertura della nuova sala non è ancora stata decisa.",
    ),
    Sample("italian_label", None, "Data di consegna e firma del cliente"),
    Sample("shared_terms", None, "Hospital · Central · Integral · Control · Local"),
    Sample("shared_nouns", None, "Radio / Hotel / Bar / Taxi / Animal / Color / Metal"),
    Sample("shared_single", None, "Final"),
    Sample("abbreviations", None, "PDF OCR CSV ISO 9001 USB-C LED 24 V"),
    Sample("numbers", None, "2026-08-28   10:35   0357   14.0   86%   11,600"),
    Sample("table_codes", None, "A1 | 43 | mm\nA2 | 17 | kg\nA3 | 0.26 | kPa"),
    Sample("address", None, "C. Mayor 42, 2º B · 28013 Madrid"),
    Sample("names", None, "Marta Díaz • Álex Ruiz • Taylor Cruz"),
    Sample("catalog", None, "NOVA-XL 522 · A4 · 30 × 22 cm · SKU 44519"),
    Sample("broken_ocr", None, "l1ll O0O0 ... rn rn a / / 8q % === ñ ?"),
    Sample("blank", None, " \t\n"),
)


def audit(detect):
    """Group abstentions and explicit misclassifications separately."""
    rows = []
    totals = Counter(
        correct_prediction=0,
        correct_abstention=0,
        abstained_on_labeled=0,
        false_positive=0,
        mixed_error=0,
        opposite_language=0,
    )
    for sample in CASES:
        prediction = detect(sample.text)
        if prediction not in ("en", "es", "mixed", None):
            raise ValueError(f"Unexpected detector output for {sample.case}")
        if prediction == sample.expected:
            outcome = "correct_abstention" if prediction is None else "correct_prediction"
        elif prediction is None:
            outcome = "abstained_on_labeled"
        elif sample.expected is None:
            outcome = "false_positive"
        elif prediction == "mixed" or sample.expected == "mixed":
            outcome = "mixed_error"
        else:
            outcome = "opposite_language"
        totals[outcome] += 1
        rows.append(
            dict(case=sample.case, expected=sample.expected, prediction=prediction, outcome=outcome)
        )
    return dict(
        scope="Synthetic excerpts only. Counts do not estimate accuracy on real documents.",
        samples=len(rows),
        abstentions=totals["correct_abstention"] + totals["abstained_on_labeled"],
        errors=totals["false_positive"] + totals["mixed_error"] + totals["opposite_language"],
        outcomes=dict(totals),
        cases=rows,
    )


if __name__ == "__main__":
    from core.translation.direction import detect

    print(json.dumps(audit(detect), indent=2))
