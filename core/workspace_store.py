"""Local project notes and source search backed by PostgreSQL."""
from base64 import b64encode
import json
import os
import re
import stat
import subprocess
from pathlib import Path
from threading import Lock

from core.paths import resource

_SCHEMA = """
CREATE SCHEMA IF NOT EXISTS jarvis_workspace;
CREATE TABLE IF NOT EXISTS jarvis_workspace.projects (
    project_key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    notes TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS jarvis_workspace.knowledge_folders (
    path TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS jarvis_workspace.knowledge (
    folder TEXT NOT NULL REFERENCES jarvis_workspace.knowledge_folders(path) ON DELETE CASCADE,
    path TEXT NOT NULL,
    body TEXT NOT NULL,
    search_terms TSVECTOR GENERATED ALWAYS AS (to_tsvector('simple', body)) STORED,
    PRIMARY KEY (folder, path)
);
CREATE INDEX IF NOT EXISTS knowledge_search_idx
    ON jarvis_workspace.knowledge USING GIN (search_terms);
"""
_EXTENSIONS = {".md", ".txt", ".rst"}
_IGNORED = {".git", ".venv", "node_modules", "__pycache__", "config", "secrets"}
_MAX_FILES = 500
_MAX_BYTES = 128_000


def _is_link(path):
    try:
        info = path.lstat()
    except OSError:
        return True
    return stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_reparse_tag", None) == stat.IO_REPARSE_TAG_MOUNT_POINT)


class WorkspaceStore:
    def __init__(self):
        self._initialized = False
        self._init_lock = Lock()

    @staticmethod
    def _psql(statement, value):
        # Pass input as a JSON value through psql's quoted-variable syntax.
        # Base64 preserves newlines and quotes as data even in a multiline script.
        payload = b64encode(json.dumps(value, ensure_ascii=False).encode("utf-8")).decode("ascii")
        command = [
            "docker", "compose", "-f", str(resource("compose.workspace.yml")),
            "exec", "-T", "-e", "PGCLIENTENCODING=UTF8", "postgres", "psql", "-XqAt", "-w",
            "-v", "ON_ERROR_STOP=1", "-U", "jarvis", "-d", "jarvis",
        ]
        script = r"\set payload " + payload + "\n" + statement
        try:
            result = subprocess.run(
                command, input=script.encode("utf-8"), capture_output=True,
                timeout=40, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except FileNotFoundError as error:
            raise RuntimeError("Docker is required for the JARVIS workspace.") from error
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("The JARVIS database did not respond within 40 seconds.") from error
        if result.returncode != 0:
            # Server diagnostics can include local paths or user-supplied text.
            raise RuntimeError("Workspace database command failed. Check the JARVIS Docker container.")
        return [json.loads(line) for line in result.stdout.decode("utf-8").split("\n") if line]

    def _execute(self, statement, value=None):
        with self._init_lock:
            if not self._initialized:
                self._psql("BEGIN; DO $$ BEGIN PERFORM pg_advisory_xact_lock(1363752276); END $$; "
                           + _SCHEMA + "COMMIT;", None)
                self._initialized = True
        return self._psql(
            """BEGIN;
            SET LOCAL statement_timeout = '30s';
            CREATE TEMP TABLE workspace_input ON COMMIT DROP AS
                SELECT convert_from(decode(:'payload', 'base64'), 'UTF8')::jsonb AS fields;
            """ + statement + "\nCOMMIT;", value)

    def save_project(self, name, notes, *, create_only=False):
        name, notes = name.strip(), notes.strip()
        if not name or not notes:
            raise ValueError("Enter a project name and notes.")
        if len(name) > 200 or len(notes) > 40_000:
            raise ValueError("Limit the project name to 200 characters and notes to 40,000.")
        on_conflict = "DO NOTHING" if create_only else (
            "DO UPDATE SET name=excluded.name, notes=excluded.notes, updated_at=CURRENT_TIMESTAMP"
        )
        rows = self._execute(f"""
            INSERT INTO jarvis_workspace.projects(project_key, name, notes)
            SELECT fields->>'key', fields->>'name', fields->>'notes' FROM workspace_input
            ON CONFLICT (project_key) {on_conflict}
            RETURNING true::text;
        """, {"key": name.casefold(), "name": name, "notes": notes})
        return bool(rows)

    def projects(self):
        return self._execute("""
            SELECT to_json(name) FROM jarvis_workspace.projects ORDER BY updated_at DESC, name;
        """)

    def project(self, name):
        rows = self._execute("""
            SELECT json_build_array(name, notes)
            FROM jarvis_workspace.projects, workspace_input WHERE project_key=fields->>'key';
        """, {"key": name.strip().casefold()})
        return rows[0] if rows else None

    def folders(self):
        return self._execute("""
            SELECT to_json(path) FROM jarvis_workspace.knowledge_folders ORDER BY path;
        """)

    def remove_folder(self, path):
        self._execute("""
            DELETE FROM jarvis_workspace.knowledge_folders USING workspace_input
            WHERE path=fields->>'folder';
        """, {"folder": path})

    def index_folder(self, path):
        folder = Path(path).resolve(strict=True)
        if not folder.is_dir():
            raise ValueError("Choose a folder to index.")
        rows = []
        candidates = 0
        for directory, subdirs, files in os.walk(folder):
            root = Path(directory)
            subdirs[:] = sorted(name for name in subdirs
                                if not name.startswith(".") and name.casefold() not in _IGNORED
                                and not _is_link(root / name))
            for name in sorted(files):
                file = root / name
                if name.startswith(".") or file.suffix.casefold() not in _EXTENSIONS or _is_link(file):
                    continue
                candidates += 1
                if candidates > _MAX_FILES:
                    break
                try:
                    with file.open("rb") as stream:
                        raw = stream.read(_MAX_BYTES + 1)
                    if len(raw) > _MAX_BYTES or b"\x00" in raw:
                        continue
                    body = raw.decode("utf-8-sig").strip()
                except (OSError, UnicodeError):
                    continue
                if body:
                    rows.append({"path": str(file), "body": body})
            if candidates > _MAX_FILES:
                break
        self._execute("""
            INSERT INTO jarvis_workspace.knowledge_folders(path)
            SELECT fields->>'folder' FROM workspace_input
            ON CONFLICT (path) DO UPDATE SET path=excluded.path;
            DELETE FROM jarvis_workspace.knowledge USING workspace_input
            WHERE folder=fields->>'folder';
            INSERT INTO jarvis_workspace.knowledge(folder, path, body)
            SELECT fields->>'folder', item->>'path', item->>'body'
            FROM workspace_input, jsonb_array_elements(fields->'documents') AS item;
        """, {"folder": str(folder), "documents": rows})
        return len(rows), candidates > _MAX_FILES

    def search(self, query):
        terms = re.findall(r"[^\W_]+", query[:400], flags=re.UNICODE)[:12]
        if not terms:
            return []
        return self._execute("""
            WITH phrase AS (SELECT plainto_tsquery('simple', fields->>'terms') AS q
                            FROM workspace_input)
            SELECT json_build_array(path, ts_headline('simple', body, q,
                       'StartSel="", StopSel="", MaxFragments=1, MaxWords=38, MinWords=10'))
            FROM jarvis_workspace.knowledge, phrase WHERE search_terms @@ q
            ORDER BY ts_rank(search_terms, q) DESC, path LIMIT 10;
        """, {"terms": " ".join(terms)})
