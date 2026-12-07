"""Desktop entry points for project notes and local knowledge search."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from core.workspace_store import WorkspaceStore
from gui.style import px_font
from gui.theme import C


class WorkspaceDialog(QDialog):
    def __init__(self, parent, tab=0):
        super().__init__(parent)
        self._store = WorkspaceStore()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jarvis-workspace")
        self._operation = None
        self._timer = QTimer(self)
        self._timer.setInterval(75)
        self._timer.timeout.connect(self._finish)
        self.setWindowTitle("JARVIS Workspace")
        self.resize(690, 475)
        self.setFont(px_font(13))
        self.setStyleSheet(f"""
            QDialog, QWidget#workspacePage {{ background: {C.PANEL}; color: {C.WHITE}; }}
            QLabel {{ color: {C.WHITE}; }}
            QComboBox, QLineEdit, QTextEdit, QPushButton, QTabBar::tab {{
                color: {C.WHITE}; background: {C.BG}; border: 1px solid {C.BORDER_B};
                border-radius: 6px; padding: 6px; }}
            QPushButton:focus, QPushButton:hover, QLineEdit:focus, QTabBar::tab:selected {{
                border-color: {C.PRI}; background: {C.PRI_GHO}; }}
        """)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._project_tab(), "Project Memory")
        self.tabs.addTab(self._knowledge_tab(), "Knowledge Folders")
        self.tabs.setCurrentIndex(tab)
        layout.addWidget(self.tabs)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self._submit(self._load_lists, self._show_lists, "Connecting to your workspace…")

    def _project_tab(self):
        page = QWidget()
        page.setObjectName("workspacePage")
        layout = QVBoxLayout(page)
        tools = QHBoxLayout()
        self.project_list = QComboBox()
        self.project_list.setAccessibleName("Saved projects")
        tools.addWidget(self.project_list, 1)
        load = QPushButton("Open project")
        load.clicked.connect(self._open_project)
        tools.addWidget(load)
        layout.addLayout(tools)
        self.project_name = QLineEdit()
        self.project_name.setAccessibleName("Project name")
        self.project_name.setPlaceholderText("Project name")
        self.project_name.setMaxLength(200)
        layout.addWidget(self.project_name)
        self.project_notes = QTextEdit()
        self.project_notes.setAcceptRichText(False)
        self.project_notes.setAccessibleName("Project notes")
        self.project_notes.setPlaceholderText("Decisions, relevant files, and what to do next")
        layout.addWidget(self.project_notes, 1)
        save = QPushButton("Save project notes")
        save.clicked.connect(self._save_project)
        layout.addWidget(save)
        return page

    def _knowledge_tab(self):
        page = QWidget()
        page.setObjectName("workspacePage")
        layout = QVBoxLayout(page)
        library = QHBoxLayout()
        self.folder_list = QComboBox()
        self.folder_list.setAccessibleName("Indexed folders")
        self.folder_list.setMinimumContentsLength(13)
        self.folder_list.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        library.addWidget(self.folder_list, 1)
        for label, callback in (
            ("Add folder", self._pick_folder),
            ("Reindex", self._reindex),
            ("Remove from index", self._remove_folder),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            library.addWidget(button)
        layout.addLayout(library)
        self.query = QLineEdit()
        self.query.setAccessibleName("Search your indexed documents")
        self.query.setPlaceholderText("Search text and Markdown files")
        self.query.returnPressed.connect(self._search)
        layout.addWidget(self.query)
        find = QPushButton("Search")
        find.clicked.connect(self._search)
        layout.addWidget(find)
        self.matches = QTextEdit()
        self.matches.setReadOnly(True)
        self.matches.setAccessibleName("Search results and source paths")
        layout.addWidget(self.matches, 1)
        return page

    def _submit(self, work, done, status):
        if self._operation is not None:
            return
        self.status.setText(status)
        self.tabs.setEnabled(False)
        self._operation = (self._worker.submit(work), done)
        self._timer.start()

    def _finish(self):
        job, done = self._operation
        if not job.done():
            return
        self._timer.stop()
        self._operation = None
        self.tabs.setEnabled(True)
        try:
            result = job.result()
        except (ValueError, RuntimeError) as error:
            self.status.setText(str(error))
        except Exception as error:
            self.status.setText(f"Workspace operation failed ({type(error).__name__}). "
                                "Check that the PostgreSQL database is running.")
        else:
            done(result)

    def _load_lists(self):
        return self._store.projects(), self._store.folders()

    def _show_lists(self, lists):
        projects, folders = lists
        self._set_items(self.project_list, projects)
        self._set_items(self.folder_list, folders)
        self.status.setText("Workspace ready.")

    @staticmethod
    def _set_items(combo, items):
        current = combo.currentText()
        combo.clear()
        combo.addItems(items)
        if current in items:
            combo.setCurrentText(current)

    def _open_project(self):
        name = self.project_list.currentText()
        if name:
            self._submit(partial(self._store.project, name), self._show_project, "Loading project…")

    def _show_project(self, project):
        if project:
            name, notes = project
            self.project_name.setText(name)
            self.project_notes.setPlainText(notes)
        self.status.setText("Project opened." if project else "Project could not be found.")

    def _save_project(self):
        name, notes = self.project_name.text(), self.project_notes.toPlainText()

        def save():
            self._store.save_project(name, notes)
            return self._store.projects()

        def saved(projects):
            self._set_items(self.project_list, projects)
            self.project_list.setCurrentText(name.strip())
            self.status.setText("Project notes saved.")

        self._submit(save, saved, "Saving project…")

    def _pick_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Choose a folder to index in PostgreSQL")
        if path:
            self._index(path)

    def _reindex(self):
        if path := self.folder_list.currentText():
            self._index(path)

    def _index(self, path):
        def index():
            return self._store.index_folder(path), self._store.folders()

        def indexed(result):
            (count, capped), folders = result
            self._set_items(self.folder_list, folders)
            suffix = " Only the first 500 eligible files were checked." if capped else ""
            self.status.setText(f"Indexed {count} documents.{suffix}")

        self._submit(index, indexed, "Indexing text and Markdown files…")

    def _remove_folder(self):
        if not (path := self.folder_list.currentText()):
            return

        def remove():
            self._store.remove_folder(path)
            return self._store.folders()

        def removed(folders):
            self._set_items(self.folder_list, folders)
            self.matches.clear()
            self.status.setText("Folder removed from the search index.")

        self._submit(remove, removed, "Removing folder from the index…")

    def _search(self):
        query = self.query.text().strip()
        if query:
            self._submit(partial(self._store.search, query), self._show_matches, "Searching…")

    def _show_matches(self, results):
        self.matches.setPlainText("\n\n".join(f"{path}\n{excerpt}" for path, excerpt in results))
        self.status.setText(f"{len(results)} matching documents." if results else "No matching documents.")

    def done(self, result):
        self._timer.stop()
        self._worker.shutdown(wait=False, cancel_futures=True)
        super().done(result)
