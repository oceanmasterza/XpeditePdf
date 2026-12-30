"""Raster output with one selected page at a time. No printer is opened for preview."""

from math import isfinite

from PySide6.QtCore import QRectF
from PySide6.QtGui import QPageLayout, QPainter
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo
from PySide6.QtWidgets import QDialog


def placement(source, area, mode):
    """Map a rotated CropBox to a printable rectangle in physical points."""
    width, height = source
    if (
        mode not in {"fit", "shrink"}
        or not area.isValid()
        or not all(isfinite(n) and n > 0 for n in (width, height, area.width(), area.height()))
    ):
        raise ValueError("Invalid print geometry.")
    ratio = min(area.width() / width, area.height() / height)
    if mode == "shrink":
        ratio = min(ratio, 1.0)
    box = QRectF(0, 0, width * ratio, height * ratio)
    box.moveCenter(area.center())
    return box


def booklet_side(indices, side):
    """Left-bound, short-edge duplex. None denotes a blank half of the side."""
    count = len(indices)
    padded = count + (-count) % 4
    if not 0 <= side < padded // 2:
        raise ValueError("Invalid booklet side.")

    def page(i):
        return indices[i] if i < count else None

    pair = (page(padded - 1 - side), page(side))
    return pair[::-1] if side % 2 else pair


def booklet_page(indices, position):
    """Skip blank outer slots, retaining the side and slot for each real page."""
    blanks = (-len(indices)) % 4
    if position < blanks:
        side = position
        slot = 1 - side % 2
    else:
        side, slot = divmod(position + blanks, 2)
    return booklet_side(indices, side)[slot], side, slot


def booklet_problem(printer, indices):
    if len(indices) < 2 or not isinstance(indices, range) or indices.step != 1:
        return "Choose at least two pages in forward order for a booklet."
    area = printer.pageLayout().paintRect(QPageLayout.Unit.Point)
    paper = printer.pageLayout().fullRect(QPageLayout.Unit.Point)
    if paper.width() <= paper.height() or area.width() <= area.height():
        return "Choose landscape paper in printer settings for a booklet."
    if abs(paper.center().x() - area.center().x()) > 0.5:
        return "Choose matching left and right margins for the centre fold."
    if printer.duplex() != QPrinter.DuplexMode.DuplexShortSide:
        return "Set two-sided printing on the short edge in printer settings."
    if printer.copyCount() != 1:
        return "Choose one booklet copy at a time."
    return ""


def cell(area, per_sheet, slot):
    """Use the long edge for two-up. Lay four cells out in reading order."""
    if per_sheet not in (1, 2, 4) or not 0 <= slot < per_sheet:
        raise ValueError("Invalid sheet position.")
    if per_sheet == 1:
        return area
    columns = 2 if per_sheet == 4 or area.width() > area.height() else 1
    rows = per_sheet // columns
    width = (area.width() - 9 * (columns - 1)) / columns
    height = (area.height() - 9 * (rows - 1)) / rows
    if min(width, height) <= 0:
        raise ValueError("The printable area is too small for this layout.")
    return QRectF(
        area.x() + slot % columns * (width + 9),
        area.y() + slot // columns * (height + 9),
        width,
        height,
    )


def poster_problem(printer, indices):
    if len(indices) != 1:
        return "Choose just one source page for the poster."
    if printer.duplex() != QPrinter.DuplexMode.DuplexNone:
        return "Choose single-sided printing for poster panels."
    if printer.copyCount() != 1:
        return "Choose one poster copy at a time."
    area = printer.pageLayout().paintRect(QPageLayout.Unit.Point)
    if min(area.width(), area.height()) <= 18:
        return "Choose a larger printable area for the poster."
    return ""


def poster_area(area, panel):
    """The four printable panels repeat a quarter-inch strip at each seam."""
    if panel not in range(4) or min(area.width(), area.height()) <= 18:
        raise ValueError("Invalid poster panel.")
    return QRectF(
        area.x() - (panel % 2) * (area.width() - 18),
        area.y() - (panel // 2) * (area.height() - 18),
        2 * area.width() - 18,
        2 * area.height() - 18,
    )


def draw_page(painter, data, layout, mode, *, full_sheet, per_sheet=1, slot=0, panel=None):
    """Draw in a paper viewport or the printable viewport of a standard printer."""
    unit = QPageLayout.Unit.Point
    area = layout.paintRect(unit)
    region = cell(area, per_sheet, slot) if panel is None else poster_area(area, panel)
    box = placement(data["size"], region, mode)
    frame = layout.fullRect(unit) if full_sheet else area
    target = QRectF(painter.viewport())
    if not frame.isValid() or not target.isValid():
        raise ValueError("The printer has no usable page area.")
    x, y = target.width() / frame.width(), target.height() / frame.height()
    result = QRectF(
        target.x() + (box.left() - frame.left()) * x,
        target.y() + (box.top() - frame.top()) * y,
        box.width() * x,
        box.height() * y,
    )
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    if panel is None:
        painter.drawImage(result, data["image"])
    else:
        clip = QRectF(
            target.x() + (area.x() - frame.x()) * x,
            target.y() + (area.y() - frame.y()) * y,
            area.width() * x,
            area.height() * y,
        )
        painter.save()
        try:
            painter.setClipRect(clip)
            painter.drawImage(result, data["image"])
        finally:
            painter.restore()


def _native(printer):
    return (
        printer.outputFormat() == QPrinter.OutputFormat.NativeFormat
        and printer.isValid()
        and bool(printer.printerName())
        and not printer.outputFileName()
    )


def _printer():
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    if not _native(printer):
        queues = QPrinterInfo.availablePrinterNames()
        if queues:
            printer.setPrinterName(queues[0])
    return printer


def choose(window, *, parent=None, layout=None, bounds=None):
    """Ask Windows for the device and range. This alone never submits output."""
    printer = _printer()
    if not _native(printer):
        window.notify("No Windows printer available. Add a printer to send these pages.")
        return
    if layout is not None:
        if not printer.setPageLayout(layout):
            # A requested margin may be smaller than this device's hard limit.
            # Preserve the paper preference where supported and review the
            # actual returned extent before ever starting the painter.
            printer.setPageOrientation(layout.orientation())
            printer.setPageSize(layout.pageSize())
    count = window.state["count"]
    dialog = QPrintDialog(printer, parent or window)
    dialog.setMinMax(1, count)
    dialog.setOption(QPrintDialog.PrintDialogOption.PrintToFile, False)
    dialog.setOption(QPrintDialog.PrintDialogOption.PrintPageRange, True)
    dialog.setFromTo(*(bounds or (window.index + 1, window.index + 1)))
    dialog.setPrintRange(QPrintDialog.PrintRange.PageRange)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if not _native(printer) or printer.fullPage():
            window.notify("Choose a Windows printer with a printable area. Use Export for files.")
            return
        dx, dy = printer.physicalDpiX(), printer.physicalDpiY()
        if dx <= 0 or dx != dy or printer.resolution() <= 0:
            window.notify("Choose a printer with matching horizontal and vertical resolution.")
            return
        selection = dialog.printRange()
        if selection == QPrintDialog.PrintRange.AllPages:
            indices = range(count)
        elif selection == QPrintDialog.PrintRange.CurrentPage:
            indices = range(window.index, window.index + 1)
        elif selection == QPrintDialog.PrintRange.PageRange:
            if len(printer.pageRanges().toRangeList()) > 1:
                window.notify("Choose one continuous range of pages.")
                return
            indices = range(dialog.fromPage() - 1, dialog.toPage())
        else:
            window.notify("Choose a contiguous page range.")
            return
        if not indices or indices.start < 0 or indices.stop > count:
            window.notify("The printer returned an invalid page range.")
            return
        if printer.pageOrder() == QPrinter.PageOrder.LastPageFirst:
            indices = indices[::-1]
        return printer, indices
    finally:
        dialog.deleteLater()


def identity(window):
    return window.path, window.model.epoch, window.state.get("revision"), window.state["count"]


def current(window, token):
    return (
        not window.bridge.dead
        and not window.bridge.stopping
        and window.state.get("can_print")
        and identity(window) == token
        and (window.workspace is None or window.workspace.current() is window)
    )


class PrintJob:
    """Only an explicit final print action can start a job."""

    def __init__(
        self, window, printer, indices, mode="fit", per_sheet=1, booklet=False, poster=False
    ):
        self.poster = poster
        self.booklet = booklet
        self.per_sheet = per_sheet
        self.window = window
        self.printer = printer
        self.indices = indices if isinstance(indices, range) else tuple(indices)
        self.mode = mode
        self.position = 0
        self.painter = QPainter()
        self.cancelled = False
        self.failure = None
        self.inside_driver = False
        self.token = identity(window)

    def start(self):
        if self.window.busy or self.window.print_job or not current(self.window, self.token):
            return
        if (
            not self.indices
            or not all(
                type(i) is int and 0 <= i < self.window.state["count"]
                for i in (
                    (self.indices[0], self.indices[-1])
                    if isinstance(self.indices, range)
                    else self.indices
                )
            )
            or self.mode not in ("fit", "shrink")
            or self.per_sheet not in (1, 2, 4)
        ):
            raise ValueError("Invalid print range or scaling")
        if (
            not self.printer.isValid()
            or not self.printer.pageLayout().paintRect(QPageLayout.Unit.Point).isValid()
        ):
            self.window.notify("The printer has no usable page area.")
            return
        if self.poster:
            if self.per_sheet != 1 or self.booklet or self.mode != "fit":
                raise ValueError("Invalid poster settings.")
            if problem := poster_problem(self.printer, self.indices):
                self.window.notify(problem)
                return
        if self.booklet:
            if self.per_sheet != 2:
                raise ValueError("A booklet requires two pages per side.")
            if problem := booklet_problem(self.printer, self.indices):
                self.window.notify(problem)
                return
        cell(self.printer.pageLayout().paintRect(QPageLayout.Unit.Point), self.per_sheet, 0)
        self.window.print_job = self
        self.request()

    def entry(self, position):
        if self.booklet:
            return booklet_page(self.indices, position)
        side, slot = divmod(position, self.per_sheet)
        return self.indices[position], side, slot

    def request(self):
        area = self.printer.pageLayout().paintRect(QPageLayout.Unit.Point)
        index, _, slot = self.entry(self.position)
        area = poster_area(area, 0) if self.poster else cell(area, self.per_sheet, slot)
        options = {}
        if self.position == 0 and isinstance(self.indices, range) and len(self.indices) > 1:
            # Windows accepts a contiguous range, in normal or reverse order.
            # Scan its resources before the first call to QPainter.begin.
            options["print_through"] = (
                self.indices[-1] if index == self.indices[0] else self.indices[0]
            )
        self.window.job(
            "print_page",
            self.consume,
            f"Preparing print page {self.position + 1} of {len(self.indices)}",
            index=index,
            zoom=min(300, self.printer.resolution()) / 72,
            fit_points=[area.width(), area.height()] if self.mode == "fit" else None,
            **options,
        )

    def abort(self):
        self.cancelled = True
        if self.inside_driver:
            return
        self.inside_driver = True
        try:
            if self.painter.isActive():
                self.printer.abort()
                if self.painter.isActive():
                    self.painter.end()
        finally:
            self.inside_driver = False
            self.window.print_job = None

    def defer_error(self, text):
        # Virtual printers can pump native messages while a QPainter call
        # is still on the stack. Ending that painter here is unsafe.
        self.failure = self.failure or text
        self.cancelled = True

    def consume(self, data):
        if self.cancelled:
            self.window.error("Print cancelled.")
            return
        if (
            not self.window.state.get("can_print")
            or self.window.bridge.dead
            or self.window.bridge.stopping
            or self.token != identity(self.window)
            or data["index"] != self.entry(self.position)[0]
        ):
            self.window.error("The document changed before printing finished.")
            return
        self.inside_driver = True
        try:
            self._paint(data)
        except (ValueError, RuntimeError) as error:
            self.defer_error(str(error))
        finally:
            self.inside_driver = False
        if self.cancelled:
            self.window.error(self.failure or "Print cancelled.")
        elif self.position < len(self.indices):
            self.request()
        else:
            self.window.print_job = None
            self.window.notify(
                "Submitted four poster panels. Check the Windows print queue."
                if self.poster
                else f"Submitted {self.position} {'page' if self.position == 1 else 'pages'}. Check the Windows print queue."
            )
            self.window.controls()

    def _paint(self, data):
        if self.position == 0:
            if not self.painter.begin(self.printer):
                raise RuntimeError("Unable to start this print job.")
        elif (
            self.entry(self.position)[1] != self.entry(self.position - 1)[1]
            and not self.printer.newPage()
        ):
            raise RuntimeError("The printer stopped accepting pages.")
        if self.cancelled:
            return
        for panel in range(4) if self.poster else (None,):
            if panel and not self.printer.newPage():
                raise RuntimeError("The printer stopped accepting poster panels.")
            if self.cancelled:
                return
            draw_page(
                self.painter,
                data,
                self.printer.pageLayout(),
                self.mode,
                full_sheet=False,
                per_sheet=self.per_sheet,
                slot=self.entry(self.position)[2],
                panel=panel,
            )
            if self.cancelled:
                return
        self.position += 1
        if not self.cancelled and self.position == len(self.indices) and not self.painter.end():
            raise RuntimeError("Print completion could not be confirmed.")
