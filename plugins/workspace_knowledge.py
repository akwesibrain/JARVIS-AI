"""Search the text and Markdown folders already indexed by the user."""
from core.workspace_store import WorkspaceStore
from plugins._workspace import run_workspace


PLUGIN = {
    "name": "workspace_knowledge",
    "description": (
        "Search the user's indexed local Knowledge Folders when they ask to find information "
        "in their notes, saved documents, or local knowledge base. Show matching excerpts "
        "and source paths on the JARVIS desktop."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "query": {"type": "STRING", "description": "A short phrase or keywords to find in local files."},
        },
        "required": ["query"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    params = parameters if isinstance(parameters, dict) else {}
    query = str(params.get("query") or "").strip()
    if not query:
        return "What should I look for in your knowledge folders?"

    def operation():
        rows = WorkspaceStore().search(query)
        if not rows:
            return "I didn't find any matching documents in your indexed folders.", ""
        result = "\n\n".join(f"{path}\n{excerpt}" for path, excerpt in rows)
        return f"I found {len(rows)} matching documents.", result

    return run_workspace(player, "Knowledge folders", "I’ll search your indexed folders.", operation)
