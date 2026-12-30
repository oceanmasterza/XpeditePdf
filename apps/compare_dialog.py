"""An on-demand, read-only comparison of two PDFs by number or aligned appearance."""

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
)
from shiboken6 import isValid

from core.compare_pin import MAX_PAIRS, digest, pins

from .compare_report import ALIGN_LIMIT, Comparison, checked_image, matches_pair
from .compare_view import PairView
from .page_review import _identity
from .search_pages import PageList, label
from .window import FileTitle


def _allowed(win, *, reviewing=False):
    return (
        isValid(win)
        and win.path
        and (reviewing or win.ready)
        and not (win.busy or win.print_job or win.presentation)
        and not (win.bridge.stopping or win.bridge.dead)
        and not win.state.get("reason")
        and win.state.get("can_copy") is True
        and (not win.workspace or win.workspace.current() is win)
    )


def start(win, *, align=False):
    """Select the on-disk side. Never take over another tab's pending changes."""
    if not _allowed(win) or win.review_dialog is not None:
        return
    if align and win.state["count"] > ALIGN_LIMIT:
        win.notify("Shifted-page comparison supports up to 10,000 pages per PDF.")
        return
    identity = _identity(win)
    path = QFileDialog.getOpenFileName(
        win, "Compare with PDF on disk", "", "PDF documents (*.pdf)"
    )[0]
    _run(win, identity, path, align)


def saved_version(win, token, label, align=False):
    if _allowed(win) and win.review_dialog is None:
        identity = _identity(win)
        # Return control to the document window after the modal version picker.
        QTimer.singleShot(
            0, win, lambda: _run(win, identity, dict(version=token, label=label), align)
        )


def _run(win, identity, path, align, stamp=None, pin=None, focus=None):
    def ready():
        return (
            _allowed(win)
            and win.review_dialog is None
            and identity == _identity(win)
            and not QApplication.activeModalWidget()
            and not QApplication.activePopupWidget()
            and QApplication.activeWindow() in (None, win.window())
        )

    if not path or not ready():
        if stamp is not None and isValid(win) and win.path and identity == _identity(win):
            win.notify("Comparison closed. Run Compare PDFs again in this tab.")
        return

    def received(data):
        # Don't queue a position-sensitive review indefinitely for a hidden tab.
        if not ready():
            if isValid(win) and win.path and identity == _identity(win):
                win.notify("Comparison closed. Run Compare PDFs again in this tab.")
            return
        try:
            report = Comparison(data, *identity[-2:], align=align)
            if stamp is not None and report.stamp != stamp:
                raise ValueError
            initial = 0
            if pin is not None:
                requested = pins(pin)
                remaining = set(requested)
                selected = focus or requested[0]
                initial = None
                for n in range(len(report.codes)):
                    pair = report.pair(n)
                    remaining.discard(pair)
                    if pair == selected:
                        initial = n
                    if not remaining:
                        break
                if remaining or initial is None:
                    raise ValueError
                report.set_filtered(False, initial)
        except ValueError:
            win.notify("Incomplete comparison. Please try again.")
            return
        win.navigation.pause()
        win.review_dialog = CompareDialog(win, identity, path, report, pin=pin, initial=initial)
        win.notify(win.review_dialog.summary.text())
        win.review_dialog.open()

    opts = dict(revision=identity[-1], path=path)
    if align:
        opts["align"] = True
    if stamp is not None:
        opts["stamp"] = stamp
    if pin is not None:
        opts["pin"] = pin
    win.job("compare", received, "Comparing pages", **opts)


def _summary(report):
    if report.align and report.changed:
        total = report.changed + report.skipped
        result = "1 finding" if total == 1 else f"{total:,} findings"
    elif report.changed:
        result = "1 page differs" if report.changed == 1 else f"{report.changed:,} pages differ"
    elif report.skipped:
        result = "Comparison incomplete"
    else:
        result = "No visible differences at this resolution"
    return result + (f"   ·   {report.skipped:,} unchecked" if report.skipped else "")


class _PageNumber(QSpinBox):
    def keyPressEvent(self, event):
        # Qt restores the previous number on Return even after clearing the field.
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not self.hasAcceptableInput():
            event.accept()
            return
        super().keyPressEvent(event)


class PairPages(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.setWindowTitle("Pair pages")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.addWidget(label("Pair pages", "dialogHeading"))
        hint = label(
            "Choose two corresponding pages. The other pages will be compared again in order."
            if owner.pin is None
            else f"Keep both files in page order. You can choose up to {MAX_PAIRS} pairs."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.rows = pins(owner.pin)
        self.pin = self.focus_pair = None
        self.mode = QComboBox(self)
        self.mode.setAccessibleName("Manual pairing")
        self.mode.addItem("Add a pair")
        for x, y in self.rows:
            self.mode.addItem(f"Edit working page {x + 1:,} and disk page {y + 1:,}")
        self.remove = QPushButton("Remove pair", self)
        self.remove.setAutoDefault(False)
        self.remove.clicked.connect(self._remove)
        controls = QHBoxLayout()
        for widget in (self.mode, self.remove):
            controls.addWidget(widget)
            widget.setVisible(bool(self.rows))
        layout.addLayout(controls)
        form = QGridLayout()
        form.setVerticalSpacing(8)
        form.setColumnStretch(1, 1)
        self.working = _PageNumber()
        self.disk = _PageNumber()
        a, b = owner.report.pair(owner.page)
        self.defaults = (a if a is not None else b, b if b is not None else a)
        for box, title, count, index in (
            (self.working, "Working page", owner.report.working, a if a is not None else b),
            (self.disk, "File on disk page", owner.report.selected, b if b is not None else a),
        ):
            box.setMinimumHeight(max(32, box.fontMetrics().height() + 14))
            box.setRange(1, count)
            box.setValue(index + 1)
            box.setAccessibleName(title)
            row = 0 if box is self.working else 1
            form.addWidget(label(f"{title} (1–{count:,})"), row, 0)
            form.addWidget(box, row, 1)
        layout.addLayout(form)
        self.problem = label("")
        self.problem.setWordWrap(True)
        layout.addWidget(self.problem)
        actions = QHBoxLayout()
        self.reset = QPushButton("Use automatic pairing")
        self.reset.setEnabled(owner.pin is not None)
        self.reset.setAutoDefault(False)
        self.reset.clicked.connect(lambda: self.done(2))
        actions.addWidget(self.reset)
        actions.addStretch()
        self.apply = QPushButton("Pair pages")
        self.apply.setObjectName("primary")
        self.apply.setDefault(True)
        self.apply.clicked.connect(self.accept)
        actions.addWidget(self.apply)
        self.cancel = close = QPushButton("Cancel")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        layout.addLayout(actions)
        self.mode.currentIndexChanged.connect(self._select)
        for box in (self.working, self.disk):
            box.lineEdit().textChanged.connect(self._validate)
            box.valueChanged.connect(self._validate)
        if (a, b) in self.rows:
            self.mode.setCurrentIndex(self.rows.index((a, b)) + 1)
        else:
            self._select(0)
        self.setMinimumWidth(405)
        self.setMinimumHeight(layout.sizeHint().height() + self.fontMetrics().height() * 2)
        self.working.setFocus()
        self.working.selectAll()

    def _select(self, index):
        a, b = self.rows[index - 1] if index else self.defaults
        self.working.setValue(a + 1)
        self.disk.setValue(b + 1)
        self.remove.setEnabled(bool(index))
        self._validate()

    def _others(self):
        index = self.mode.currentIndex() - 1
        return [row for n, row in enumerate(self.rows) if n != index]

    def _validate(self):
        self.focus_pair = (self.working.value() - 1, self.disk.value() - 1)
        rows = sorted([*self._others(), self.focus_pair])
        issue = ""
        if not all(box.hasAcceptableInput() for box in (self.working, self.disk)):
            issue = "Enter a valid page number for each file."
        elif len(rows) > MAX_PAIRS:
            issue = "Remove or edit an existing pair before adding another."
        elif any(a >= x or b >= y for (a, b), (x, y) in zip(rows, rows[1:])):
            issue = "Use each page once and keep the pairs in the same order in both files."
        self.problem.setText(issue)
        self.problem.setVisible(bool(issue))
        self.apply.setEnabled(not issue)
        self.pin = self._encode(rows) if not issue else None

    @staticmethod
    def _encode(rows):
        if not rows:
            return None
        return list(rows[0]) if len(rows) == 1 else [list(row) for row in rows]

    def _remove(self):
        rows = self._others()
        self.pin = self._encode(rows)
        self.focus_pair = rows[min(self.mode.currentIndex() - 1, len(rows) - 1)] if rows else None
        self.done(1)

    def accept(self):
        self._validate()
        if self.apply.isEnabled():
            super().accept()

    def keyPressEvent(self, event):
        control = self.focusWidget()
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and isinstance(
            control, QPushButton
        ):
            control.click()
            return
        super().keyPressEvent(event)


class CompareDialog(QDialog):
    def __init__(self, win, identity, path, report, *, pin=None, initial=0):
        super().__init__(win)
        self.setWindowTitle("Compare PDFs with shifted pages" if report.align else "Compare PDFs")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.owner, self.identity, self.path = win, identity, path
        self.report = report
        self.pin = pin
        self.choice = None
        report.setParent(self)
        self.serial = 0
        self.expired = False
        self.pending = self.picking = False
        self.page = None
        self.pause = QTimer(self)
        self.pause.setSingleShot(True)
        self.pause.timeout.connect(self.preview)
        screen = win.screen().availableGeometry()
        self.resize(min(1100, screen.width() - 32), min(724, screen.height() - 52))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        self.summary = label(_summary(report), "dialogHeading")
        self.summary.setWordWrap(True)
        header.addWidget(self.summary, 1)
        manual = pins(pin)
        caption = "Pair pages…"
        if len(manual) == 1:
            caption = f"Pair {pin[0] + 1} ↔ {pin[1] + 1}…"
        elif manual:
            caption = f"{len(manual)} pairs…"
        self.pair_button = QPushButton(caption, self)
        self.pair_button.setAccessibleName("Pair pages")
        self.pair_button.setToolTip("Manage manual pairs or restore automatic pairing")
        if manual:
            self.pair_button.setAccessibleDescription(
                ", ".join(
                    f"Working page {x + 1} paired manually with disk page {y + 1}"
                    for x, y in manual
                )
            )
        self.pair_button.setAutoDefault(False)
        self.pair_button.clicked.connect(self.pair_pages)
        self.pair_button.setVisible(report.align)
        header.addWidget(self.pair_button)
        self.findings = QCheckBox("Only findings")
        self.findings.setToolTip("Show differences, unmatched pages and pages not checked")
        self.findings.setChecked(report.filter)
        self.findings.setEnabled(0 < report.ends[-1] < len(report.codes))
        header.addWidget(self.findings)
        layout.addLayout(header)
        hint = label(
            "Suggested pairs by appearance. Check page numbers. Fine details and hidden changes may be missed."
            if report.align
            else "Paired by page number at up to 1,536 px. Fine details, hidden text and file data may differ."
        )
        hint.setWordWrap(True)
        if pin is not None:
            count = "One manual pair" if len(manual) == 1 else f"{len(manual)} manual pairs"
            hint.setText(
                f"{count}. Check other suggestions and page numbers. Hidden changes may be missed."
            )
        layout.addWidget(hint)

        body = QHBoxLayout()
        body.setSpacing(12)
        self.table = table = PageList()
        table.setAccessibleName("Page comparison")
        table.setAccessibleDescription(
            "Use the arrows to review pairs. Enter opens the working page when available."
        )
        table.setTabKeyNavigation(False)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setShowGrid(False)
        table.setStyleSheet("QTableView:focus {border:1px solid #18ac9d;}")
        table.setModel(report)
        table.verticalHeader().hide()
        table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        table.verticalHeader().setDefaultSectionSize(32)
        columns = table.horizontalHeader()
        columns.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        columns.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        columns.setSectionResizeMode(report.columnCount() - 1, QHeaderView.ResizeMode.Stretch)
        table.ensurePolished()
        metrics = table.fontMetrics()
        width = max(58, metrics.horizontalAdvance(f"{len(report.codes):,}") + 24)
        if report.align:
            working_width = max(width, metrics.horizontalAdvance("Working") + 20)
            columns.resizeSection(0, working_width)
            columns.resizeSection(1, width)
            width += working_width
        else:
            columns.resizeSection(0, width)
        table.setFixedWidth(
            width + max(metrics.horizontalAdvance(s) for s in report.labels.values()) + 52
        )
        body.addWidget(table)

        area = QVBoxLayout()
        names = QHBoxLayout()
        for name, file, count in (
            ("Working PDF", win.path, report.working),
            (
                "Saved version on disk" if isinstance(path, dict) else "File on disk",
                path,
                report.selected,
            ),
        ):
            section = QVBoxLayout()
            section.setSpacing(1)
            title = label(f"{name} · {count:,} " + ("page" if count == 1 else "pages"), "title")
            title.setWordWrap(True)
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            section.addWidget(title)
            filename = FileTitle()
            filename.setTextFormat(Qt.TextFormat.PlainText)
            filename.setObjectName("subtitle")
            filename.setAlignment(Qt.AlignmentFlag.AlignCenter)
            filename.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            if isinstance(file, dict):
                from html import escape

                shown = f"{file['label']}  ({file['version'][:8]})"
                filename.setToolTip("<p>" + escape(shown) + "</p>")
                filename.setAccessibleName(f"{name}   {shown}")
                filename.show_name(shown)
            else:
                filename.setToolTip(str(Path(file)))
                filename.setAccessibleName(f"{name}   {Path(file)}")
                filename.show_name(Path(file).name)
            section.addWidget(filename)
            names.addLayout(section, 1)
        area.addLayout(names)
        self.view = PairView(self)
        area.addWidget(self.view, 1)
        body.addLayout(area, 1)
        layout.addLayout(body, 1)

        actions = QHBoxLayout()
        self.position = label("")
        self.position.setWordWrap(True)
        actions.addWidget(self.position, 1)
        self.export = QPushButton("Save list…")
        self.export.setToolTip("Recheck both files and save all page numbers and findings to CSV")
        self.export.setAccessibleName("Save comparison list as CSV")
        self.export.setAutoDefault(False)
        self.export.clicked.connect(self.save_list)
        actions.addWidget(self.export)
        self.go = QPushButton("Go to working page")
        self.go.setObjectName("primary")
        self.go.setAutoDefault(False)
        self.go.clicked.connect(self.accept)
        actions.addWidget(self.go)
        self.dismiss = close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        layout.addLayout(actions)
        win.model.modelReset.connect(self.reject)
        win.bridge.progress.connect(self.progress)
        self.findings.toggled.connect(self.filter_changed)
        table.selectionModel().currentRowChanged.connect(self.choose)
        table.doubleClicked.connect(self.accept)
        table.setCurrentIndex(report.index(initial, 0))
        table.setFocus()

    def pair_pages(self):
        if self.picking or not self.current() or not self.report.align or self.page is None:
            return
        self.picking = True
        self.choice = choice = PairPages(self)

        def finished(result):
            if not isValid(self):
                return
            self.choice = None
            self.picking = False
            if result not in (1, 2) or not self.current():
                return
            pin = choice.pin if result == 1 else None
            focus = choice.focus_pair if pin is not None else None
            win, identity, path, stamp = self.owner, self.identity, self.path, self.report.stamp
            self.reject()
            # Wait for both modal windows to release focus before rechecking
            # the same tab and starting a new scan of the same two revisions.
            QTimer.singleShot(0, lambda: _run(win, identity, path, True, stamp, pin, focus))

        choice.finished.connect(finished)
        choice.open()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            control = self.focusWidget()
            if control is self.table:
                self.accept()
            elif isinstance(control, (QPushButton, QCheckBox)):
                control.click()
            return
        super().keyPressEvent(event)

    def filter_changed(self, enabled):
        if self.page is None:
            return
        row = self.report.set_filtered(enabled, self.page)
        self.table.setCurrentIndex(self.report.index(row, 0))

    def choose(self, index):
        self.serial += 1
        self.pause.stop()
        self.owner.bridge.queue.pop(("compare_preview",), None)
        self.page = None
        self.go.setEnabled(False)
        if self.expired or not index.isValid():
            self.view.clear("")
            return
        self.page = self.report.page(index.row())
        code = self.report.codes[self.page]
        working, disk = self.report.pair(self.page)
        self.go.setEnabled(working is not None)
        position = f"Page {self.page + 1:,}"
        if self.report.align:
            left = "—" if working is None else f"{working + 1:,}"
            right = "—" if disk is None else f"{disk + 1:,}"
            position = f"Working {left}   ·   Disk {right}"
        if (working, disk) in pins(self.pin):
            position = f"Manual pair   ·   {position}"
        self.position.setText(
            f"{position}   ·   {self.report.labels[code]}   ·   "
            f"{index.row() + 1:,} of {self.report.rowCount():,}"
        )
        if code == "X":
            self.view.clear("Could not check this page safely.")
            return
        self.view.clear("Loading pages…")
        self.pause.start(90)

    def current(self):
        win = self.owner
        return (
            not self.expired
            and not self.pending
            and self.isVisible()
            and _allowed(win, reviewing=True)
            and win.review_dialog is self
            and self.identity == _identity(win)
        )

    def preview(self):
        index, serial = self.page, self.serial
        if index is None or not self.current():
            return
        code, revision = self.report.codes[index], self.report.revision
        pair = list(self.report.pair(index)) if self.report.align else None
        opts = {"pair": pair} if pair is not None else {}

        def display(data):
            if not isValid(self) or self.serial != serial or not self.current():
                return
            if (
                code in ("W", "S")
                and matches_pair(data, pair)
                and type(data.get("index")) is int
                and type(data.get("revision")) is int
                and data.get("unavailable") is True
                and data
                == dict(revision=revision, index=index, code=code, unavailable=True, **opts)
            ):
                self.view.clear(
                    "Cannot safely preview this unpaired page."
                    if self.report.align
                    else "Cannot safely preview this extra page."
                )
                return
            image = checked_image(data, index, code, revision, pair=pair)
            if image is None:
                # No subsequent preview may imply that these findings still
                # describe the selected file. Clear both the table and status.
                self.expired = True
                if self.choice is not None:
                    self.choice.reject()
                self.table.hide()
                self.page = None
                self.findings.hide()
                self.go.setEnabled(False)
                self.export.setEnabled(False)
                self.pair_button.setEnabled(False)
                self.position.clear()
                self.summary.setText("Comparison expired")
                self.owner.notify("Comparison expired. Run Compare PDFs again.")
                self.view.clear("Preview unavailable. Compare the PDFs again.")
                self.dismiss.setFocus()
            else:
                self.view.show_pair(image, data)

        self.owner.bridge.submit(
            "compare_preview",
            display,
            path=self.path,
            revision=revision,
            stamp=self.report.stamp,
            index=index,
            code=code,
            **opts,
        )

    def save_list(self):
        if self.picking or not self.current():
            return
        win = self.owner
        suggested = win.path.with_name(f"{win.path.stem} - comparison.csv")
        self.picking = True
        try:
            target = QFileDialog.getSaveFileName(
                self,
                "Save all comparison rows",
                str(suggested),
                "CSV (*.csv)",
                options=QFileDialog.Option.DontConfirmOverwrite,
            )[0]
        finally:
            self.picking = False
        if not target or not isValid(self) or not self.current():
            return
        if not Path(target).suffix:
            target += ".csv"
        if Path(target).suffix.lower() != ".csv":
            self.position.setText("Choose a new file ending in .csv.")
            return
        opts = dict(
            revision=self.report.revision,
            stamp=self.report.stamp,
            path=self.path,
            expected=digest(self.report.codes, self.pin),
            target=target,
        )
        count = len(self.report.codes)
        if self.report.align:
            opts["align"] = True
        if self.pin is not None:
            opts["pin"] = self.pin
        self.pending = True
        self.pause.stop()
        self.serial += 1
        win.bridge.queue.pop(("compare_preview",), None)
        self.position.setText("Rechecking pages…")
        self.dismiss.setText("Cancel")
        self.dismiss.setFocus()
        for control in (self.findings, self.table, self.go, self.export, self.pair_button):
            control.setEnabled(False)

        def saved(reply):
            if not isValid(self) or win.review_dialog is not self:
                win.notify("Export ended after dismissal. Check the destination before retrying.")
                return
            self.pending = False
            if (
                isinstance(reply, dict)
                and reply.keys() == {"occupied"}
                and reply["occupied"] is True
            ):
                self.dismiss.setText("Close")
                self.position.setText("Name already in use. Choose another.")
                self.findings.setEnabled(0 < self.report.ends[-1] < count)
                self.table.setEnabled(True)
                self.go.setEnabled(
                    self.page is not None and self.report.pair(self.page)[0] is not None
                )
                self.export.setEnabled(True)
                self.pair_button.setEnabled(True)
                self.export.setFocus()
                win.notify("Name already in use. Choose another.")
                if self.page is not None and self.report.codes[self.page] != "X":
                    self.pause.start(90)
                return
            if (
                isinstance(reply, dict)
                and type(reply.get("rows")) is int
                and reply == {"rows": count}
            ):
                win.notify(f"Saved {count:,} comparison rows to {target}")
            else:
                win.notify("Could not confirm the CSV. Check the destination before retrying.")
            self.reject()

        win.job("compare_csv", saved, "Rechecking comparison", **opts)

    def progress(self, done, total):
        if self.pending:
            self.position.setText(
                "Checking CSV…" if done == total else f"Rechecking pages   {done:,} / {total:,}"
            )

    def accept(self):
        page, win = self.page, self.owner
        if not self.current() or page is None:
            return
        working, _ = self.report.pair(page)
        if working is None:
            return
        identity = self.identity
        super().accept()
        if _allowed(win, reviewing=True) and identity == _identity(win):
            win.goto(working)

    def hideEvent(self, event):
        super().hideEvent(event)
        if not event.spontaneous() and self.owner.review_dialog is self:
            self.reject()

    def done(self, result):
        win = self.owner
        if win.review_dialog is not self:
            return
        win.review_dialog = None
        if self.choice is not None:
            self.choice.reject()
        # A completed preview releases the worker one event turn before
        # the queued export starts. Cancel the export in that gap too.
        if (
            self.pending
            and win.busy
            and (("compare_csv",) in win.bridge.queue or win.bridge.current is not None)
        ):
            win.cancel_job()
        self.pause.stop()
        self.serial += 1
        win.bridge.queue.pop(("compare_preview",), None)
        win.model.modelReset.disconnect(self.reject)
        win.bridge.progress.disconnect(self.progress)
        super().done(result)
        if isValid(win) and win.key is not None:
            win.navigation.resume()
