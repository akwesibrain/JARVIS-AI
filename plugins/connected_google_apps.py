"""Show results from user-authorized Google apps without returning their contents to the model."""
from core import app_connections as apps
from plugins._workspace import run_workspace

PLUGIN = {
    "name": "connected_google_apps",
    "description": (
        "Read only. Use when the user asks to search their Gmail inbox, see Google Calendar "
        "events, or find Google Drive files by name. Display results on their desktop."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "app": {"type": "STRING", "enum": list(apps.APPS)},
            "query": {"type": "STRING", "description": "Optional filter. For Gmail, use Gmail search syntax."},
        },
        "required": ["app"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    params = parameters if isinstance(parameters, dict) else {}
    key = str(params.get("app") or "").lower()
    if key not in apps.APPS:
        return "Choose Gmail, Google Calendar, or Google Drive."
    if not apps.connected(key):
        return f"Connect {apps.APPS[key].name} from Apps in the JARVIS toolbar."
    if not callable(getattr(player, "show_content", None)):
        return "Open Apps on the JARVIS desktop to view your results."
    query = str(params.get("query") or "")

    def load():
        rows = apps.read_app(key, query)
        return (f"{len(rows)} results are on screen." if rows else "No matching results.",
                "\n\n".join(rows))

    return run_workspace(player, apps.APPS[key].name, f"I’ll check {apps.APPS[key].name}.", load,
                         area="app connection")
