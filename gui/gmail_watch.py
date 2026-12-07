"""Schedule Gmail polling without blocking the desktop interface."""
from concurrent.futures import ThreadPoolExecutor

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from core import gmail_replies
from core.app_connections import ConnectionError


class GmailWatch(QObject):
    arrived = pyqtSignal(int, int)
    failed = pyqtSignal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gmail-watch")
        self._future = None
        self._last_error = ""
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(30_000)
        self._poll_timer.timeout.connect(self._start)
        self._poll_timer.start()
        self._result_timer = QTimer(self)
        self._result_timer.setInterval(150)
        self._result_timer.timeout.connect(self._finish)
        QTimer.singleShot(3000, self._start)

    def _start(self):
        if self._future is None and gmail_replies.monitoring_enabled():
            self._future = self._worker.submit(gmail_replies.poll)
            self._result_timer.start()

    def _finish(self):
        if not self._future.done():
            return
        future, self._future = self._future, None
        self._result_timer.stop()
        try:
            count, drafted = future.result()
        except ConnectionError as error:
            self._error(str(error))
        except Exception:
            self._error("Could not check Gmail. JARVIS will retry.")
        else:
            self._last_error = ""
            if count and gmail_replies.monitoring_enabled():
                self.arrived.emit(count, drafted)

    def _error(self, message):
        if message != self._last_error:
            self._last_error = message
            self.failed.emit(message)
