"""Keep annotation drafts in their modal editor until the journalled edit succeeds."""

from html import escape

from PySide6.QtWidgets import QDialog


class DraftDialog(QDialog):
    pending = closed = False
    focus_point = None

    def submit(self, action, status, controls, **args):
        if self.pending or self.closed:
            return
        self.pending = True
        if not hasattr(self, "feedback"):
            self.feedback = status
            self.comment.textChanged.connect(self.clear_detail)
        self.clear_detail()
        self.frozen = [w for w in (self.go, *controls) if w.isEnabled()]
        for widget in self.frozen:
            widget.setEnabled(False)
        self.comment.setReadOnly(True)
        self.report("Applying change…")
        self.parentWidget().edit(action, draft=self, **args)

    def clear_detail(self):
        self.feedback.setToolTip("")

    def report(self, message):
        self.feedback.setText(message)
        self.feedback.show()
        self.comment.setAccessibleDescription(message)

    def applied(self):
        self.pending = False
        super().accept()

    def failed(self, message, fatal):
        self.pending = False
        if not fatal:
            for widget in self.frozen:
                widget.setEnabled(True)
            self.comment.setReadOnly(False)
            self.validate()
            # One long path can force Qt's word-wrapped layout past the
            # monitor edges. Preserve the worker detail outside the layout.
            if len(message) > 80 or any(len(w) > 24 for w in message.split()) or "\n" in message:
                self.report("Could not apply. Check the error here or copy your draft.")
                self.feedback.setToolTip("<p>" + escape(message[:1200]) + "</p>")
                self.comment.setAccessibleDescription(message[:1200])
            else:
                self.report(message)
            self.comment.setFocus()
        # Fatal errors also deliver the dialog's normal expiration signal.

    def reject(self):
        if self.pending:
            self.parentWidget().cancel_job()
            self.report("Cancelling…")
        else:
            super().reject()

    def done(self, result):
        if not self.pending:
            self.closed = True
            super().done(result)
