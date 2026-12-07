"""Voice and chat shortcuts for project notes in the local workspace."""
from core.workspace_store import WorkspaceStore
from plugins._workspace import run_workspace


PLUGIN = {
    "name": "workspace_projects",
    "description": (
        "Use for explicit requests to list saved workspace projects, display a project's saved "
        "notes, save new project notes, or explicitly replace existing project notes. "
        "This tool displays note text on the desktop."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "operation": {
                "type": "STRING",
                "enum": ["list", "open", "save", "replace"],
                "description": "Use replace only if the user explicitly wants to overwrite saved notes.",
            },
            "name": {"type": "STRING", "description": "Saved project name. Required except for list."},
            "notes": {"type": "STRING", "description": "Note text, required to save or replace."},
        },
        "required": ["operation"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    params = parameters if isinstance(parameters, dict) else {}
    mode = str(params.get("operation") or "").strip().lower()
    name = str(params.get("name") or "").strip()
    notes = str(params.get("notes") or "").strip()
    if mode not in {"list", "open", "save", "replace"}:
        return "Choose list, open, save, or replace for project notes."
    if mode != "list" and not name:
        return "Please give me the project name."
    if mode in {"save", "replace"} and not notes:
        return "Please give me the notes to save."

    def operation():
        store = WorkspaceStore()
        if mode == "list":
            projects = store.projects()
            if not projects:
                return "There are no saved projects.", ""
            return f"I found {len(projects)} saved projects.", "\n".join(projects)
        if mode == "save":
            if not store.save_project(name, notes, create_only=True):
                return "That project already has notes. Ask to replace them to overwrite them.", ""
            return "Project notes saved.", ""
        if mode == "replace":
            store.save_project(name, notes)
            return "Project notes saved.", ""
        project = store.project(name)
        if project is None:
            return "I couldn't find a project with that name.", ""
        if not callable(getattr(player, "show_content", None)):
            return "I found the project notes. Open Project Memory on your desktop to view them.", ""
        return "The project notes are on screen.", f"{project[0]}\n\n{project[1]}"

    return run_workspace(player, "Project memory", "I’ll check the project workspace.", operation)
