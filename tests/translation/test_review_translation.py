"""Synthetic review data. No translation pack, network or system clipboard access."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from apps import review_translation as review
from apps.theme import style


@pytest.fixture
def owner():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    host = QWidget()
    host.path = Path("Survey & summary.pdf")
    host.dark = False
    yield host
    if app.activeModalWidget():
        app.activeModalWidget().reject()
    host.hide()
    host.deleteLater()
    QTest.qWait(10)


@pytest.mark.parametrize(
    "pair,source_name,target_name,dark,selection",
    [("en-es", "English", "Spanish", False, True), ("es-en", "Spanish", "English", True, False)],
)
def test_review_identity_direction_and_exact_copy(
    owner, monkeypatch, pair, source_name, target_name, dark, selection
):
    copies = []
    clipboard = SimpleNamespace(setText=copies.append)
    monkeypatch.setattr(review, "QApplication", SimpleNamespace(clipboard=lambda: clipboard))
    texts = {
        "English": "  A & B  \r\n\r\n<em>82 km</em>\t東京\n",
        "Spanish": "  A y B  \r\n\r\n<em>82 km</em>\t東京\n",
    }
    warnings = ["A number changed. The original passage was retained.", "<b>Review & compare</b>"]
    source, translation = texts[source_name], texts[target_name]
    data = dict(source=source, translation=translation, warnings=warnings)
    owner.dark = dark
    style(owner, dark)
    owner.show()
    dialog = review.show(owner, data, pair, 1200, selection)
    QTest.qWait(80)
    assert isinstance(dialog, review.TranslationReview)
    assert dialog.heading.text() == "Page 1,201 · " + (
        "Selected text" if selection else "Extracted page"
    )
    assert dialog.heading.textFormat() == Qt.TextFormat.PlainText
    assert dialog.source == source and dialog.translation == translation
    assert dialog.warnings == tuple(warnings)
    assert dialog.warning.isVisible() and dialog.warning.isReadOnly()
    assert dialog.warning.toPlainText() == "\n".join(warnings)
    model = dialog.model
    assert model.rowCount() == 3
    assert model.headerData(0, Qt.Orientation.Horizontal) == f"{source_name} · Original"
    assert model.headerData(1, Qt.Orientation.Horizontal) == f"{target_name} · Translation"
    for column, text in enumerate((source, translation)):
        for row, part in enumerate(text.splitlines()):
            cell = model.index(row, column)
            assert cell.data() == cell.data(Qt.ItemDataRole.AccessibleTextRole) == part
    dialog.copy_source.click()
    dialog.copy_translation.click()
    dialog.table.setFocus()
    dialog.table.setCurrentIndex(model.index(2, 1))
    QTest.keyClick(dialog.table, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert copies == [source, translation, "<em>82 km</em>\t東京"]
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert not QApplication.activeModalWidget()


@pytest.mark.parametrize("extra_side", [0, 1])
def test_unmatched_rows_and_narrow_word_wrap(owner, extra_side):
    long = "Ábcd" * 160
    texts = [long, "Corto"]
    texts[extra_side] += "\n\nFinal"
    data = dict(source=texts[0], translation=texts[1], warnings=[])
    style(owner, False)
    dialog = review.show(owner, data, "en-es", 0, False)
    dialog.resize(600, 410)
    QTest.qWait(100)
    assert dialog.table is None and dialog.warning.isVisible()
    assert "Line counts differ" in dialog.warning.toPlainText()
    assert [field.toPlainText() for field in dialog.fields] == texts
    assert all(field.isReadOnly() for field in dialog.fields)
    assert dialog.fields[0].verticalScrollBar().maximum() > 0
    assert not dialog.next.isVisible()
    dialog.done_button.click()


def test_sections_keep_exact_text_and_bound_work(owner, monkeypatch):
    source = "aa\r\n" * 100_000 + "M" * 35_000 + "\nEND"
    target = "BB\r\n" * 100_000 + "N" * 29_000 + "\nFIN"
    model = review.Pairs(source, target, "en-es")
    assert len(model.starts) == 2 and model.rowCount() == review.ROWS
    assert model.texts == (source, target)
    assert model.index(model.rowCount() - 1, 1).data() == "BB"
    with pytest.raises(ValueError):
        review.Pairs("x", "y", "en-de")
    # The translated fields grow independently. All section boundaries must
    # still occur between the same two tab-separated records in each column.
    source = "\t".join(f"😀 Box {i:03d}" for i in range(130)) + "\nEND"
    target = "\t".join(f"Caja {i:03d} " + "N" * 280 for i in range(130)) + "\nFIN"
    copies = []
    monkeypatch.setattr(
        review,
        "QApplication",
        SimpleNamespace(clipboard=lambda: SimpleNamespace(setText=copies.append)),
    )
    data = dict(source=source, translation=target, warnings=[])
    dialog = review.TranslationReview(owner, data, "en-es", 1, False)
    rows = []
    while True:
        section = dialog.model.rows
        assert len(section) <= review.ROWS
        assert sum(len(a) + len(b) for a, b in section) <= review.CHARS + 2 * review.PART
        assert max(len(x) for row in section for x in row) <= review.PART
        rows.extend(section)
        if not dialog.next.isEnabled():
            break
        dialog.next.click()
    assert rows[-1] == ("END", "FIN")
    assert len(rows) == 131
    assert all(f"{i:03d}" in a and f"{i:03d}" in b for i, (a, b) in enumerate(rows[:-1]))
    assert "".join(a for a, b in rows[:-1]) == source.splitlines()[0]
    assert "".join(b for a, b in rows[:-1]) == target.splitlines()[0]
    assert dialog.previous.isEnabled()
    dialog.copy_source.click()
    dialog.copy_translation.click()
    assert copies == [source, target]
    while dialog.previous.isEnabled():
        dialog.previous.click()
    assert dialog.model.section == 0 and dialog.model.rows[0] == rows[0]
    assert "Long lines" in dialog.warning.toPlainText()
    dialog.deleteLater()


@pytest.mark.parametrize("cluster", ["e\u0301", "👩🏽‍🔧", "🇪🇸", "\r\n", "ن\u064e"])
def test_unpaired_long_line_uses_grapheme_safe_sections(owner, monkeypatch, cluster):
    limit = review.CHARS // 2
    source = "😀" * (limit - 1) + cluster + "A" * 35000 + "\nEND"
    target = "N" * 29000 + "\nFIN"
    if cluster == "\r\n":
        target = "B\r\n" + target
    copies = []
    monkeypatch.setattr(
        review,
        "QApplication",
        SimpleNamespace(clipboard=lambda: SimpleNamespace(setText=copies.append)),
    )
    data = dict(source=source, translation=target)
    dlg = review.TranslationReview(owner, data, "en-es", 0, False)
    assert dlg.table is None and "Long lines" in dlg.warning.toPlainText()
    sections = []
    while True:
        parts = dlg.model.columns()
        assert max(map(len, parts)) <= limit
        sections.append(parts)
        if not dlg.next.isEnabled():
            break
        dlg.next.click()
    assert sections[0][0] == "😀" * (limit - 1)
    assert sections[1][0].startswith(cluster)
    assert ["".join(side) for side in zip(*sections, strict=True)] == [source, target]
    while dlg.previous.isEnabled():
        dlg.previous.click()
    assert dlg.model.columns() == sections[0]
    dlg.copy_source.click()
    dlg.copy_translation.click()
    assert copies == [source, target]
    dlg.deleteLater()


def test_giant_cluster_preview_has_an_explicit_bounded_fallback(owner, monkeypatch):
    source = "a" + "\u0301" * 12000 + "END"
    copies = []
    monkeypatch.setattr(
        review,
        "QApplication",
        SimpleNamespace(clipboard=lambda: SimpleNamespace(setText=copies.append)),
    )
    dlg = review.TranslationReview(owner, dict(source=source, translation="Fin"), "en-es", 0, False)
    assert "Unicode codes" in dlg.warning.toPlainText()
    decoded = []
    while True:
        part = dlg.model.columns()[0]
        assert 0 < len(part) <= review.CHARS // 2
        decoded.extend(chr(int(value[2:], 16)) for value in part.split())
        if not dlg.next.isEnabled():
            break
        dlg.next.click()
    assert "".join(decoded) == source
    dlg.copy_source.click()
    assert copies == [source]
    dlg.deleteLater()


@pytest.mark.parametrize("reverse", [False, True])
def test_expanding_records_share_tab_positions(owner, reverse):
    source = "\t".join(f"Box {i:03d} is wet." for i in range(1, 62))
    target = "\t".join(f"La casilla {i:03d} está húmeda." for i in range(1, 62))
    assert len(source) < review.PART < len(target)
    if reverse:
        source, target = target, source
    dlg = review.TranslationReview(
        owner, dict(source=source, translation=target), "es-en" if reverse else "en-es", 0, False
    )
    assert dlg.table and len(dlg.model.rows) == 61
    assert all(f"{i:03d}" in a and f"{i:03d}" in b for i, (a, b) in enumerate(dlg.model.rows, 1))
    assert ["".join(side) for side in zip(*dlg.model.rows, strict=True)] == [source, target]
    dlg.deleteLater()


def test_unmatched_tabs_and_oversized_field():
    check = review.review_warning
    assert "Tab fields" in check("12\tkg", "12 kg")
    assert "Long lines" in check("a" * review.PART + "\tb", "x\ty")
    assert "Blank tab" in check("x\t\ty" * 250, "z\tX\tw" * 250)
    assert not check("x" * review.PART, "Y")


@pytest.mark.parametrize("dark", [False, True])
def test_shared_view_scroll_and_resize(owner, dark):
    source = [
        "Cedar Junction Library",
        "Please return all books before your departure.",
        "The reference collection is available in the reading room on the second floor.",
        "October opening hours",
        "Monday to Thursday from 9 to 18.",
        "Friday from 9 to 17.",
        "On Saturday we offer a guided tour of the archive for visiting students and researchers.",
        "Meet your guide at the reception desk.",
    ]
    target = [
        "Biblioteca de Cedar Junction",
        "Devuelva todos los libros antes de salir.",
        "La colección de referencia está disponible en la sala de lectura de la segunda planta.",
        "Horario de octubre",
        "De lunes a jueves de 9 a 18 horas.",
        "Viernes de 9 a 17 horas.",
        "El sábado ofrecemos una visita guiada al archivo para estudiantes e investigadores visitantes.",
        "Reúnase con su guía en el mostrador de recepción.",
    ]
    data = dict(source="\n".join(source), translation="\n".join(target), warnings=[])
    owner.dark = dark
    style(owner, dark)
    owner.show()
    dialog = review.show(owner, data, "en-es", 1, False)
    # Start wider than the minimum even on the small offscreen Qt display.
    dialog.resize(1080, 550)
    QTest.qWait(150)
    view = dialog.table
    assert view.isVisible() and view.model().rowCount() == 8
    if os.environ.get("PDFSUITE_TRANSLATION_CAPTURE"):
        folder = Path("build/bilingual-trial")
        folder.mkdir(exist_ok=True, parents=True)
        name = "dark" if dark else "light"
        assert dialog.grab().save(
            str(folder / f"{name}-{round(view.devicePixelRatioF() * 100)}.png")
        )
    original = view.rowHeight(6)
    dialog.resize(550, 350)
    QTest.qWait(110)
    assert view.rowHeight(6) > original
    view.scrollToBottom()
    assert view.verticalScrollBar().value() > 0
    for n in range(view.model().rowCount()):
        a, b = (view.visualRect(view.model().index(n, i)) for i in (0, 1))
        assert a.y() == b.y() and a.height() == b.height()
        for i, rect in enumerate((a, b)):
            text = view.model().index(n, i).data()
            assert rect.height() + 1 >= review.Paragraph.layout(text, view.font(), rect.width())[1]
    dialog.done_button.click()


@pytest.mark.parametrize("omission", ["dropped", "blank", "oversized"])
def test_ambiguous_correspondence_warns_on_first_screen(owner, omission):
    source = [f"Report {n}" for n in range(205)]
    target = [f"Informe {n}" for n in range(205)]
    if omission == "dropped":
        del target[1]
    elif omission == "blank":
        target[1] = "  "
    else:
        source[0] = "Abcd " * 51000
    data = dict(source="\n".join(source), translation="\n".join(target))
    dlg = review.show(owner, data, "en-es", 0, False)
    QTest.qWait(40)
    assert dlg.warning.isVisible() and dlg.table is None
    assert "independently" in dlg.warning.toPlainText()
    assert dlg.model.section == 0
    pieces = []
    while True:
        pieces.append([field.toPlainText() for field in dlg.fields])
        if not dlg.next.isEnabled():
            break
        dlg.next.click()
    assert ["".join(col) for col in zip(*pieces, strict=True)] == [
        data["source"],
        data["translation"],
    ]
    dlg.done_button.click()
