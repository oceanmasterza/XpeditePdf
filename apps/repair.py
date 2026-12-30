"""Review the limits of an index reconstruction before choosing a new name."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from .extract_choice import button, label
from .theme import FocusDialog


class Review(FocusDialog):
    def __init__(self, window, report):
        super().__init__(window)
        self.setWindowTitle("Repair PDF")
        self.resize(540, min(510, window.screen().availableGeometry().height() - 70))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        layout.addWidget(label("Review recovered pages", "dialogHeading"))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setAccessibleName("Repair findings")
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        panel = QWidget()
        content = QVBoxLayout(panel)
        content.setContentsMargins(0, 0, 6, 0)
        content.setSpacing(10)
        self.scroll.setWidget(panel)
        layout.addWidget(self.scroll, 1)

        def explain(text, key=""):
            item = label(text, key)
            item.setWordWrap(True)
            content.addWidget(item)

        count = report["count"]
        explain(
            f"The file index is damaged. XpeditePdf could read and render {'page 1' if count == 1 else f'pages 1 through {count:,}'} and found {report['objects']:,} referenced PDF objects."
        )
        found = report["kept"]
        explain(
            f"Image objects   {found['images']:,}     Links   {found['links']:,}     Other annotations   {found['annotations']:,}"
        )
        if report["restored_info"]:
            explain(
                "The last intact index identifies a document information record. The copy will restore it, including any author details."
            )
        if report["empty_count"]:
            pages = ", ".join(str(n) for n in report["empty"])
            if report["empty_count"] > len(report["empty"]):
                pages += "\u2026"
            explain(
                f"No drawing streams or annotations on page{'' if report['empty_count'] == 1 else 's'} {pages}. Check whether {'this page' if report['empty_count'] == 1 else 'these pages'} should be blank."
            )
        if report["detached"]:
            explain(
                f"The rebuilt file will omit {report['detached']:,} unreferenced {'object' if report['detached'] == 1 else 'objects'}. This can include remnants of previous revisions."
            )
            skipped = report["omitted"]
            if any(skipped.values()):
                losses = ", ".join(
                    f"{skipped[key]:,} {title}{'s' if skipped[key] != 1 else ''}"
                    for key, title in (
                        ("images", "image"),
                        ("metadata", "metadata record"),
                        ("streams", "other stream"),
                    )
                    if skipped[key]
                )
                explain(f"Possible losses include {losses}.")
        explain(
            "Missing pages, text, images or metadata that left no readable record cannot be identified. Check the copy against a trusted version."
        )
        explain(
            "XpeditePdf checks the rebuilt index, page order, text and rendered previews before saving. The damaged original stays open and unchanged.",
            "subtitle",
        )
        content.addStretch()
        controls = QHBoxLayout()
        controls.addStretch()
        cancel = button("Cancel", "tool")
        cancel.clicked.connect(self.reject)
        cancel.setAutoDefault(False)
        controls.addWidget(cancel)
        self.go = button("Save repaired copy\u2026", "primary")
        self.go.clicked.connect(self.accept)
        self.go.setDefault(True)
        controls.addWidget(self.go)
        layout.addLayout(controls)


def _source(window):
    if (
        not isValid(window)
        or not window.isVisible()
        or not window.ready
        or window.busy
        or window.print_job
        or not window.path
        or not window.state.get("can_repair")
        or window.bridge.dead
        or window.bridge.stopping
        or (window.workspace and window.workspace.current() is not window)
        or QApplication.activeModalWidget()
        or QApplication.activePopupWidget()
    ):
        return None
    return window.bridge, window.open_generation, window.path, window.state["revision"]


def start(window):
    source = _source(window)
    if source is None:
        return

    def reviewed(data):
        if _source(window) != source:
            return
        dialog = Review(window, data)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted or not isValid(dialog):
                if _source(window) == source:
                    window.notify("Repair cancelled. No copy saved.")
                return
        finally:
            if isValid(dialog):
                dialog.deleteLater()
        if _source(window) != source:
            return
        path = window.output_path("pdf", "repaired")
        if _source(window) != source:
            return
        if not path:
            window.notify("Repair cancelled. No copy saved.")
        else:
            window.job(
                "repair_save",
                lambda result: window.notify(f"Verified repaired copy saved to {result['path']}"),
                "Rebuilding and checking pages",
                revision=source[-1],
                review=data,
                path=path,
            )

    window.job("repair_review", reviewed, "Reviewing recovered pages", revision=source[-1])
