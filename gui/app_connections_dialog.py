"""Desktop interface to connect accounts and browse read-only results."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton,
    QTextEdit, QVBoxLayout,
)

from core import app_connections as apps
from core import gmail_replies
from gui.style import px_font
from gui.theme import C


class AppConnectionsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="app-connection")
        self._job = None
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._finish)
        self.setWindowTitle("JARVIS App Connections")
        self.resize(660, 470)
        self.setFont(px_font(13))
        self.setStyleSheet(f"""
            QDialog {{ background: {C.PANEL}; }}
            QLabel {{ color: {C.WHITE}; }}
            QComboBox, QLineEdit, QTextEdit, QPushButton {{
                color: {C.WHITE}; background: {C.BG}; border: 1px solid {C.BORDER_B};
                border-radius: 7px; padding: 7px; }}
            QPushButton:hover, QPushButton:focus, QLineEdit:focus {{
                background: {C.PRI_GHO}; border-color: {C.PRI}; }}
            QPushButton:disabled, QLineEdit:disabled {{ color: {C.TEXT_DIM}; }}
        """)
        layout = QVBoxLayout(self)
        actions = QHBoxLayout()
        self.selector = QComboBox()
        self.selector.setAccessibleName("Connected app")
        for key, app in apps.APPS.items():
            self.selector.addItem(app.name, key)
        self.selector.currentIndexChanged.connect(self._refresh)
        actions.addWidget(self.selector, 1)
        self.connect_button = QPushButton("Connect")
        self.connect_button.clicked.connect(self._connect)
        actions.addWidget(self.connect_button)
        self.disconnect_button = QPushButton("Disconnect")
        self.disconnect_button.setToolTip("Remove this connection from JARVIS.")
        self.disconnect_button.clicked.connect(self._disconnect)
        actions.addWidget(self.disconnect_button)
        layout.addLayout(actions)
        gmail_actions = QHBoxLayout()
        self.replies_button = QPushButton("Review Gmail replies")
        self.replies_button.clicked.connect(self._review)
        gmail_actions.addWidget(self.replies_button)
        setup = QPushButton("Google OAuth settings")
        setup.clicked.connect(self._setup_client)
        gmail_actions.addWidget(setup)
        layout.addLayout(gmail_actions)
        self.description = QLabel()
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        search = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setAccessibleName("Search the selected app")
        self.query.returnPressed.connect(self._search)
        search.addWidget(self.query, 1)
        self.search_button = QPushButton("Search")
        self.search_button.clicked.connect(self._search)
        search.addWidget(self.search_button)
        layout.addLayout(search)
        self.results = QTextEdit()
        self.results.setReadOnly(True)
        self.results.setAccessibleName("Read-only results")
        layout.addWidget(self.results, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        help_link = QLabel(f'<a style="color:{C.PRI}" href="https://myaccount.google.com/connections">'
                           'Manage Google permissions</a>')
        help_link.setOpenExternalLinks(True)
        layout.addWidget(help_link)
        self._refresh()

    def _refresh(self):
        self.results.clear()
        self.query.clear()
        self._update_controls()
        key = self.selector.currentData()
        if not apps.connected(key):
            self.status.setText("Choose Connect to sign in with Google.")
        elif key == "gmail" and not gmail_replies.monitoring_enabled():
            self.status.setText("Gmail search is connected. Reconnect to enable new-mail alerts and reply approvals.")
        else:
            self.status.setText("Connected.")

    def _update_controls(self):
        key = self.selector.currentData()
        app = apps.APPS[key]
        ready = apps.connected(key)
        busy = self._job is not None
        description = (f"{app.description} New inbox mail can create local starter replies for approval."
                       if key == "gmail" else f"Read-only access. {app.description}")
        self.description.setText(description)
        self.replies_button.setVisible(key == "gmail")
        self.replies_button.setEnabled(not busy and ready and bool(gmail_replies.account()))
        self.query.setPlaceholderText({
            "gmail": "Search Gmail, or leave blank for unread inbox",
            "calendar": "Filter upcoming events, or leave blank",
            "drive": "Find a file by name, or leave blank for recent files",
        }[key])
        self.selector.setEnabled(not busy)
        self.connect_button.setEnabled(not busy)
        self.connect_button.setText("Reconnect" if ready else "Connect")
        self.disconnect_button.setEnabled(not busy and ready)
        self.query.setEnabled(not busy and ready)
        self.search_button.setEnabled(not busy and ready)

    def _submit(self, action, done, status):
        if self._job is not None:
            return
        self._job = self._worker.submit(action), done
        self.status.setText(status)
        self._update_controls()
        self._timer.start()

    def _finish(self):
        job, done = self._job
        if not job.done():
            return
        self._timer.stop()
        self._job = None
        try:
            result = job.result()
        except apps.ConnectionError as error:
            self.status.setText(str(error))
        except Exception:
            self.status.setText("This app request failed. Try again or reconnect the account.")
        else:
            done(result)
        self._update_controls()

    def _setup_client(self):
        identifier, ok = QInputDialog.getText(
            self, "Google Desktop OAuth", "Client ID from Google Cloud → Google Auth Platform → Clients:")
        if not ok:
            return False
        secret, ok = QInputDialog.getText(
            self, "Google Desktop OAuth", "Client secret:", QLineEdit.EchoMode.Password)
        if not ok:
            return False
        try:
            apps.save_oauth_client(identifier, secret)
        except apps.ConnectionError as error:
            self.status.setText(str(error))
            return False
        self.status.setText("OAuth client saved. Choose Connect to sign in in your browser.")
        return True

    def _connect(self):
        try:
            client = apps.oauth_client()
        except apps.ConnectionError:
            client = None
        if not client and not self._setup_client():
            return
        self._submit(partial(apps.connect, self.selector.currentData()),
                     lambda _: self._refresh(), "Complete Google sign-in in your browser.")

    def _review(self):
        owner = gmail_replies.account()
        drafts = gmail_replies.pending()
        if not drafts:
            self.status.setText("There are no Gmail replies awaiting review.")
            return
        dialog = GmailReplyReview(self, drafts)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.choice:
                return
            action, draft_id, body = dialog.choice
        finally:
            dialog.deleteLater()
        if action == "send":
            self._submit(partial(gmail_replies.send_approved, draft_id, owner, body),
                         lambda _: self.status.setText("Gmail confirmed the reply was sent."),
                         "Sending your approved reply…")
        else:
            self._submit(partial(gmail_replies.discard, draft_id, owner),
                         lambda _: self.status.setText("Draft dismissed."),
                         "Dismissing this draft…")

    def _disconnect(self):
        key = self.selector.currentData()

        def disconnected(_):
            self._refresh()
            self.status.setText("Disconnected from JARVIS. Use Manage Google permissions to revoke Google's grant.")

        self._submit(partial(apps.disconnect, key), disconnected, "Removing saved credentials…")

    def _search(self):
        self.results.clear()
        self._submit(partial(apps.read_app, self.selector.currentData(), self.query.text()),
                     self._show_results, "Reading the selected app…")

    def _show_results(self, rows):
        self.results.setPlainText("\n\n".join(rows))
        self.status.setText(f"{len(rows)} result(s)." if rows else "No matching results.")

    def done(self, result):
        self._timer.stop()
        self._worker.shutdown(wait=False, cancel_futures=True)
        super().done(result)


class GmailReplyReview(QDialog):
    def __init__(self, parent, drafts):
        super().__init__(parent)
        self.setWindowTitle("Review Gmail reply")
        self.resize(650, 480)
        self.choice = None
        layout = QVBoxLayout(self)
        self.selector = QComboBox()
        self.selector.setAccessibleName("Reply draft")
        for draft in drafts:
            self.selector.addItem(draft["subject"] or "(No subject)", draft)
        layout.addWidget(self.selector)
        self.original = QTextEdit()
        self.original.setReadOnly(True)
        self.original.setMaximumHeight(115)
        self.original.setAccessibleName("Reply recipient and original email excerpt")
        layout.addWidget(self.original)
        self.body = QTextEdit()
        self.body.setAcceptRichText(False)
        self.body.setAccessibleName("Editable reply body")
        layout.addWidget(self.body, 1)
        row = QHBoxLayout()
        dismiss = QPushButton("Dismiss")
        dismiss.clicked.connect(self._dismiss)
        row.addWidget(dismiss)
        row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        cancel.setDefault(True)
        row.addWidget(cancel)
        self.approve = QPushButton("Approve and send")
        self.approve.setAutoDefault(False)
        self.approve.clicked.connect(self._approve)
        row.addWidget(self.approve)
        layout.addLayout(row)
        self.selector.currentIndexChanged.connect(self._display)
        self._display()

    def _display(self):
        draft = self.selector.currentData()
        pending = draft["state"] == "pending"
        warning = "" if pending else "\nDelivery was not confirmed. Check Gmail Sent before sending again.\n"
        self.original.setPlainText(f"To: {draft['to']}\nSubject: {draft['subject']}{warning}"
                                   f"\n\nOriginal message excerpt:\n{draft['snippet']}")
        self.body.setPlainText(draft["body"])
        self.body.setReadOnly(not pending)
        self.approve.setEnabled(pending)

    def _dismiss(self):
        self.choice = ("dismiss", self.selector.currentData()["id"], "")
        self.accept()

    def _approve(self):
        draft = self.selector.currentData()
        body = self.body.toPlainText().strip()
        if not body or len(body) > 20_000:
            QMessageBox.information(self, "Review reply", "Enter a reply up to 20,000 characters.")
            return
        button = QMessageBox.question(
            self, "Send this reply?", f"Send the displayed reply to {draft['to']}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if button == QMessageBox.StandardButton.Yes:
            self.choice = ("send", draft["id"], body)
            self.accept()
