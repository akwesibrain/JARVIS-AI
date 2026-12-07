"""Keyboard-first launcher for the desktop actions JARVIS already exposes."""
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import QDialog, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from gui.style import px_font
from gui.theme import C


class CommandPalette(QDialog):
    def __init__(self, parent, commands):
        super().__init__(parent)
        self._commands = commands
        self._selected = None
        self.setWindowTitle("JARVIS commands")
        self.setModal(True)
        self.resize(460, 370)
        self.setStyleSheet(f"""
            QDialog {{ background: {C.PANEL}; }}
            QLineEdit, QListWidget {{ color: {C.WHITE}; background: {C.BG};
                                      border: 1px solid {C.BORDER_B}; border-radius: 8px; }}
            QLineEdit {{ padding: 8px; }}
            QLineEdit:focus {{ border-color: {C.PRI}; }}
            QListWidget::item {{ padding: 8px; }}
            QListWidget::item:selected {{ background: {C.PRI_GHO}; color: {C.WHITE}; }}
        """)
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setFont(px_font(14))
        self.search.setPlaceholderText("Search desktop commands")
        self.search.setAccessibleName("Search desktop commands")
        self.search.installEventFilter(self)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._accept_selection)
        layout.addWidget(self.search)
        self.results = QListWidget()
        self.results.setFont(px_font(13))
        self.results.setAccessibleName("Matching commands")
        self.results.itemActivated.connect(self._accept_selection)
        layout.addWidget(self.results)
        self._filter("")
        self.search.setFocus()

    def _filter(self, text):
        terms = text.casefold().split()
        self.results.clear()
        for index, (label, keywords, _) in enumerate(self._commands):
            haystack = f"{label} {keywords}".casefold()
            if all(term in haystack for term in terms):
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, index)
                self.results.addItem(item)
        if self.results.count():
            self.results.setCurrentRow(0)
        else:
            item = QListWidgetItem("No matching commands")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.results.addItem(item)

    def eventFilter(self, watched, event):
        if watched is self.search and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self.results.currentRow() >= 0:
                direction = -1 if key == Qt.Key.Key_Up else 1
                self.results.setCurrentRow((self.results.currentRow() + direction) % self.results.count())
                return True
        return super().eventFilter(watched, event)

    def _accept_selection(self, item=None):
        item = item or self.results.currentItem()
        if item is not None and item.data(Qt.ItemDataRole.UserRole) is not None:
            self._selected = item.data(Qt.ItemDataRole.UserRole)
            self.accept()

    def run(self):
        if self.exec() == QDialog.DialogCode.Accepted and self._selected is not None:
            self._commands[self._selected][2]()
