"""A top-level window of independent PDF controllers and document workers."""

from collections import Counter, deque
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMainWindow,
    QMessageBox,
    QTabBar,
    QTabWidget,
    QToolButton,
)

from .theme import icon
from .window import Window


class Workspace(QMainWindow):
    # Top-level siblings have no Qt parent. Keep them alive after the menu
    # callback returns, including when the launching window closes first.
    _shown = {}  # Keep the order in which windows were first shown.

    def __init__(self, editor=False, worker=None):
        super().__init__()
        self._closing = False
        self._active = None
        self._opening = {}
        self._pending = {}
        self._saved_views = {}
        self._dialogs = {}
        self._presenting = False
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.timeout.connect(self._drain)
        self.tabs = tabs = QTabWidget()
        self.setCentralWidget(tabs)
        tabs.setDocumentMode(True)
        tabs.setTabBarAutoHide(True)
        tabs.setMovable(True)
        tabs.setElideMode(Qt.TextElideMode.ElideMiddle)
        tabs.setUsesScrollButtons(True)
        tabs.tabBar().setExpanding(False)
        tabs.tabBar().setAccessibleName("Open documents")
        tabs.tabBar().setAccessibleDescription("Ctrl+Tab switches documents. Ctrl+W closes a tab.")
        tabs.tabBar().setStyleSheet("""
            QTabBar {background:#0f2030; color:#dce7ef; font:10pt "Segoe UI";}
            QTabBar::tab {background:#0f2030; color:#bdcbd7; border-top:3px solid transparent;
                padding:5px 9px 7px 14px; max-width:245px;}
            QTabBar::tab:hover {background:#233b50; color:white;}
            QTabBar::tab:selected {background:#182d40; color:white; border-top-color:#17ae9c;}
            QTabBar:focus::tab:selected {border-top-color:#68e5d5;}
            QToolButton#tabClose {border:1px solid transparent; border-radius:4px;}
            QToolButton#tabClose:hover {background:#3b546a;}
            QToolButton#tabClose:focus {border-color:#68e5d5;}
        """)
        tabs.currentChanged.connect(self._activate)
        tabs.tabBar().tabMoved.connect(self._accessible_names)
        first = self._add(editor, worker)
        self.resize(1200, 850)
        self.setWindowIcon(first.windowIcon())
        for key, action in {
            "Ctrl+Tab": lambda: self._step(1),
            "Ctrl+Shift+Tab": lambda: self._step(-1),
            "Ctrl+PgDown": lambda: self._step(1),
            "Ctrl+PgUp": lambda: self._step(-1),
            "Ctrl+W": lambda: self.close_tab(self.tabs.currentIndex()),
            "Ctrl+T": self.choose,
            "Ctrl+Shift+N": self.new_window,
        }.items():
            QShortcut(QKeySequence(key), self, action, autoRepeat=False)

    def showEvent(self, event):
        self._shown.setdefault(self, None)
        super().showEvent(event)

    def documents(self):
        return tuple(self.tabs.widget(i) for i in range(self.tabs.count()))

    def current(self):
        return self.tabs.currentWidget()

    def _step(self, direction):
        if not self._closing and self.tabs.count() > 1:
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + direction) % self.tabs.count())

    @staticmethod
    def _shortcuts(doc, enabled):
        for key in doc.findChildren(QShortcut, options=Qt.FindChildOption.FindDirectChildrenOnly):
            key.setEnabled(enabled)

    def _activate(self):
        if self._active is not None:
            if self._presenting and self._active.password_path is not None:
                self._active.dismiss_password()
                self._active.notify("Opening cancelled.")
                self.refresh(self._active)
            if self._active.presentation is not None:
                self._active.presentation.reject()
            if self._active.review_dialog is not None:
                self._active.review_dialog.reject()
            self._shortcuts(self._active, False)
            self._active.navigation.park()
        self._active = doc = self.current()
        if doc is not None:
            doc.navigation.unpark()
            self._shortcuts(doc, True)
            if not self._closing:
                self._resume(doc)
            self.refresh(doc)

    def _resume(self, doc):
        self._load_pending(doc)
        doc.navigation.resume()
        if doc in self._dialogs:
            self._retry.start(0)

    def present(self, doc, callback):
        """An asynchronous result may only open a dialog over its own tab."""
        if self.tabs.indexOf(doc) < 0:
            return
        queue = self._dialogs.setdefault(doc, deque())
        queue.append((doc.model.epoch, doc.state.get("revision"), callback))
        self.refresh(doc)
        if doc is self.current():
            self._drain()

    def _drain(self):
        doc = self.current()
        queue = self._dialogs.get(doc)
        if not queue or self._closing or self._presenting:
            return
        if QApplication.activeModalWidget() or QApplication.activePopupWidget() or doc.busy:
            self._retry.start(100)
            return
        epoch, revision, callback = queue.popleft()
        if not queue:
            del self._dialogs[doc]
        self.refresh(doc)
        self._presenting = True
        try:
            if epoch == doc.model.epoch and revision == doc.state.get("revision"):
                callback()
        finally:
            self._presenting = False
            if self.current() in self._dialogs:
                self._retry.start(0)

    def _load_pending(self, doc):
        path = self._pending.pop(doc, None)
        if path is not None:
            self._opening[doc] = path
            view = self._saved_views.pop(doc, None)
            if view is None:
                doc.open_file(path)
            else:
                from .saved_workspace import open_tab

                open_tab(doc, view)

    def _add(self, editor, worker=None):
        doc = Window(editor, worker=worker, in_workspace=True)
        doc.setParent(self.tabs, Qt.WindowType.Widget)
        doc.workspace = self
        doc.documents_menu.show()
        self._shortcuts(doc, False)
        index = self.tabs.addTab(doc, "")
        doc.mode()
        close = QToolButton(self.tabs.tabBar())
        close.setObjectName("tabClose")
        close.setIcon(icon("x", "#dce7ef", 16))
        close.setIconSize(QSize(15, 15))
        close.setFixedSize(24, 24)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setToolTip("Close tab   Ctrl+W")
        close.clicked.connect(lambda: self.close_tab(self.tabs.indexOf(doc)))
        self.tabs.tabBar().setTabButton(index, QTabBar.ButtonPosition.RightSide, close)
        self.refresh(doc)
        close.setAccessibleName(f"Close tab {self.tabs.tabBar().accessibleTabName(index)}")
        return doc

    def refresh(self, doc):
        index = self.tabs.indexOf(doc)
        if index < 0:
            return
        if not doc.busy:
            self._opening.pop(doc, None)
        path = doc.path or doc.password_path or self._pending.get(doc) or self._opening.get(doc)
        name = path.name if path else "Welcome"
        dirty = doc.has_changes
        prefix = "* " if dirty else ""
        if doc in self._dialogs:
            prefix += "• "
        text = prefix + name.replace("&", "&&")
        if self.tabs.tabText(index) != text:
            self.tabs.setTabText(index, text)
        suffix = " · Unsaved changes" if dirty else ""
        if doc in self._dialogs:
            suffix += " · Result waiting"
        hint = str(path) if path else "Open or create a PDF"
        if self.tabs.tabToolTip(index) != hint + suffix:
            self.tabs.setTabToolTip(index, hint + suffix)
            self.tabs.tabBar().setTabData(index, (name, hint, suffix))
            self._accessible_names()
        if doc is not self.current():
            return
        self.setWindowTitle(prefix + doc.windowTitle())

    def _accessible_names(self):
        """Disambiguate duplicate filenames, including two views of one file."""
        bar = self.tabs.tabBar()
        items = [bar.tabData(i) for i in range(bar.count())]
        counts = Counter(item[0].casefold() for item in items if item)
        for index, item in enumerate(items):
            if item is None:
                continue
            name, hint, suffix = item
            if counts[name.casefold()] > 1:
                name = f"{index + 1} · {hint}"
            bar.setAccessibleTabName(index, name + suffix)
            close = bar.tabButton(index, QTabBar.ButtonPosition.RightSide)
            if close is not None:
                close.setAccessibleName(f"Close tab {name}")

    def choose(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Open PDF", "", "PDF documents (*.pdf)")
        return self.open_paths(paths)

    def open_paths(self, paths):
        """Reuse the active welcome tab once. A batch selects its first path."""
        if self._closing or self.current() is None:
            return ()
        if isinstance(paths, (str, Path)):
            paths = [paths]
        first = self.current()
        opened = []
        for path in paths:
            if not path:
                continue
            if (
                not opened
                and first not in self._pending
                and first not in self._saved_views
                and first not in self._opening
                and first.path is None
                and first.password_path is None
                and not first.busy
                and not first.has_changes
                and not first.bridge.dead
            ):
                doc = first
            else:
                doc = self._add(first.editor)
                if first.dark:
                    doc.toggle_theme()
            # A batch can contain hundreds of files. Only the selected tab
            # needs a PDF worker, file lock and possible recovery prompt.
            self._pending[doc] = Path(path).absolute()
            self.refresh(doc)
            if not opened:
                self.tabs.setCurrentWidget(doc)
                self._load_pending(doc)
            opened.append(doc)
        return tuple(opened)

    def new_window(self):
        doc = self.current()
        sibling = Workspace(doc.editor)
        if doc.dark:
            sibling.current().toggle_theme()
        sibling.show()
        return sibling

    def second_view(self):
        # Only the path crosses this boundary. Each worker owns its own locks,
        # undo stack and journal. In-memory edits remain in the original tab.
        path = self.current().path
        if path:
            sibling = self.new_window()
            sibling.open_paths([path])
            return sibling

    def close_tab(self, index):
        if self._closing or not 0 <= index < self.tabs.count():
            return False
        if self.tabs.count() == 1:
            return self.close()
        return self._close((self.tabs.widget(index),))

    def closeEvent(self, event):
        if self._closing or not self._close(self.documents()):
            event.ignore()
            return
        self._shown.pop(self, None)
        event.accept()

    def _close(self, documents):
        for doc in documents:
            if getattr(doc, "_batch_dialog", None) is not None:
                doc._batch_dialog.reject()
                return False
        self._closing = True
        try:
            busy = next((doc for doc in documents if doc.busy or doc.print_job), None)
            if busy is not None:
                self.tabs.setCurrentWidget(busy)
                if len(documents) > 1:
                    busy.notify("A task is running. Wait, cancel it or use Ctrl+W on this tab.")
                    return False
                # Keep the existing single-tab cancellation and 10 s forced
                # exit prompt. Its accepted close already stopped the bridge.
                if not busy.close():
                    return False
            else:
                # Modal prompts run nested Qt event loops. Check the exact
                # sessions again before discarding any journal or stopping a worker.
                def snapshot():
                    return tuple(
                        (
                            d.path,
                            d.model.epoch,
                            d.state.get("revision"),
                            d.has_changes,
                            d.form_review,
                            d.busy,
                        )
                        for d in documents
                    )

                original = snapshot()
                for doc in documents:
                    if doc.has_changes:
                        self.tabs.setCurrentWidget(doc)
                        if not doc.discard():
                            return False
                if snapshot() != original:
                    return False
                retained = []
                for doc in documents:
                    doc.dismiss_password()
                    cleared = doc.bridge.stop(discard=True)
                    if doc.state.get("dirty") and not cleared:
                        retained.append(f"Tab {self.tabs.indexOf(doc) + 1}  {doc.path}")
                if retained:
                    QMessageBox.warning(
                        self,
                        "Recovery data may remain",
                        "Could not confirm removal of recovery data for the following tabs. "
                        "You may be offered the edits again when you reopen the file.\n\n"
                        + "\n".join(retained),
                    )
            for doc in documents:
                self._opening.pop(doc, None)
                self._pending.pop(doc, None)
                self._saved_views.pop(doc, None)
                self._dialogs.pop(doc, None)
                index = self.tabs.indexOf(doc)
                close = self.tabs.tabBar().tabButton(index, QTabBar.ButtonPosition.RightSide)
                self.tabs.removeTab(index)
                if close is not None:
                    close.deleteLater()
                doc.workspace = None
                doc.deleteLater()
            self._accessible_names()
            return True
        finally:
            self._closing = False
            if self.current() is not None:
                self._resume(self.current())
