"""Read-only Google account connections for the desktop app."""
from collections.abc import Callable
from dataclasses import dataclass
import json
from threading import Lock
from urllib.parse import quote

import requests

from core import secretstore
from memory.config_manager import get_plugin_setting, save_plugin_config

_AUTH = "https://accounts.google.com/o/oauth2/auth"
_TOKEN = "https://oauth2.googleapis.com/token"
_GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
_CALENDAR = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
_DRIVE = "https://www.googleapis.com/drive/v3/files"
_TIMEOUT = (4, 6)
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"


class ConnectionError(RuntimeError):
    """A connection error whose text is safe to show in the HUD."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class App:
    name: str
    scope: str
    description: str
    test_url: str
    test_params: dict
    read: Callable


def _gmail(get, query):
    rows = get(_GMAIL + "/messages", {"q": query or "in:inbox is:unread", "maxResults": 4})
    out = []
    for item in (rows.get("messages") or [])[:4]:
        mid = quote(item["id"], safe="")
        message = get(f"{_GMAIL}/messages/{mid}", [
            ("format", "metadata"), ("metadataHeaders", "From"),
            ("metadataHeaders", "Subject"), ("metadataHeaders", "Date"),
        ])
        headers = {h["name"].lower(): h["value"]
                   for h in message.get("payload", {}).get("headers", [])}
        out.append(
            f"{headers.get('subject', '(No subject)')}\n"
            f"{headers.get('from', 'Unknown sender')}\n"
            f"{headers.get('date', '')}"
        )
    return out


def _calendar(get, query):
    from datetime import datetime, timezone

    params = {
        "timeMin": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "singleEvents": "true", "orderBy": "startTime", "maxResults": 5,
    }
    if query:
        params["q"] = query
    return [
        f"{event.get('summary') or 'Untitled event'}\n"
        f"{event.get('start', {}).get('dateTime') or event.get('start', {}).get('date', '')}"
        for event in (get(_CALENDAR, params).get("items") or [])[:5]
    ]


def _drive(get, query):
    condition = "trashed = false"
    if query:
        safe = query.replace("\\", "\\\\").replace("'", "\\'")
        condition += f" and name contains '{safe}'"
    fields = "files(name,modifiedTime,webViewLink)"
    files = get(_DRIVE, {"q": condition, "fields": fields, "pageSize": 5,
                         "orderBy": "modifiedTime desc"})
    return [
        f"{file.get('name', 'Untitled file')}\n{file.get('modifiedTime', '')}\n{file.get('webViewLink', '')}"
        for file in (files.get("files") or [])[:5]
    ]


APPS = {
    "gmail": App("Gmail", "gmail.readonly", "Search messages and see unread inbox headers.",
                 _GMAIL + "/profile", {}, _gmail),
    "calendar": App("Google Calendar", "calendar.events.readonly", "View upcoming events.",
                    _CALENDAR, {"maxResults": 1}, _calendar),
    "drive": App("Google Drive", "drive.metadata.readonly", "Find files by name and view metadata.",
                 _DRIVE, {"pageSize": 1, "fields": "files(id)"}, _drive),
}
_locks = {key: Lock() for key in APPS}


def _scope(key):
    return "https://www.googleapis.com/auth/" + APPS[key].scope


def _namespace(key):
    return f"app_connection.{key}"


def connected(key):
    return secretstore.is_protected(get_plugin_setting(_namespace(key), "grant", ""))


def _load(key):
    from google.oauth2.credentials import Credentials

    if not connected(key):
        raise ConnectionError(f"Connect {APPS[key].name} from Apps in the JARVIS toolbar.")
    value = get_plugin_setting(_namespace(key), "grant", "")
    token = secretstore.reveal(value, _namespace(key), cache=False)
    if not token:
        raise ConnectionError(f"Reconnect {APPS[key].name} from Apps.")
    record = json.loads(token)
    record["token_uri"] = _TOKEN
    return Credentials.from_authorized_user_info(record, scopes=record.get("scopes") or [_scope(key)])


def _save(key, credentials, **settings):
    encrypted = secretstore.protect(credentials.to_json(), _namespace(key))
    if not secretstore.is_protected(encrypted):
        raise ConnectionError("The secure credential store is unavailable.")
    save_plugin_config(_namespace(key), {"grant": encrypted, **settings})


def _request(credentials, url, params):
    try:
        response = requests.get(url, params=params,
                                headers={"Authorization": f"Bearer {credentials.token}"},
                                timeout=_TIMEOUT, allow_redirects=False)
    except requests.RequestException:
        raise ConnectionError("Google could not be reached. Try again.") from None
    if response.status_code == 401:
        raise ConnectionError("Google rejected this connection. Reconnect the app in JARVIS.")
    if response.status_code == 403:
        raise ConnectionError("Google denied access. Check the enabled API and account permissions.")
    if response.status_code != 200:
        raise ConnectionError(f"Google returned HTTP {response.status_code}. Try again.", response.status_code)
    return response.json()


def _client_values(identifier, secret):
    identifier, secret = identifier.strip(), secret.strip()
    if not identifier.endswith(".apps.googleusercontent.com") or not secret:
        raise ConnectionError("Enter the Client ID and Client secret for a Google Desktop OAuth app.")
    return identifier, secret


def save_oauth_client(identifier, secret):
    identifier, secret = _client_values(identifier, secret)
    namespace = "app_connection.google_client"
    encrypted = secretstore.protect(json.dumps([identifier, secret]), namespace)
    if not secretstore.is_protected(encrypted):
        raise ConnectionError("The secure credential store is unavailable.")
    save_plugin_config(namespace, {"client": encrypted})


def oauth_client():
    namespace = "app_connection.google_client"
    stored = get_plugin_setting(namespace, "client", "")
    if secretstore.is_protected(stored):
        value = secretstore.reveal(stored, namespace, cache=False)
        if value:
            return tuple(json.loads(value))
    # An existing Google connection already has the desktop client details.
    for key in APPS:
        if connected(key):
            credentials = _load(key)
            return credentials.client_id, credentials.client_secret
    return None


def connect(key):
    from google_auth_oauthlib.flow import InstalledAppFlow
    from oauthlib.oauth2 import OAuth2Error

    class DesktopFlow(InstalledAppFlow):
        def fetch_token(self, **kwargs):
            kwargs.setdefault("timeout", _TIMEOUT)
            return super().fetch_token(**kwargs)

    if not secretstore.available():
        raise ConnectionError("The secure credential store is unavailable.")
    client = oauth_client()
    if not client:
        raise ConnectionError("Set up the Google Desktop OAuth client in Apps first.")
    identifier, secret = client
    scopes = [_scope(key)]
    if key == "gmail":
        scopes.append(GMAIL_SEND_SCOPE)

    flow = DesktopFlow.from_client_config(
        {"installed": {"client_id": identifier, "client_secret": secret,
                       "auth_uri": _AUTH, "token_uri": _TOKEN}},
        scopes=scopes, autogenerate_code_verifier=True,
    )
    try:
        credentials = flow.run_local_server(
            host="127.0.0.1", port=0, timeout_seconds=120, prompt="consent select_account",
            authorization_prompt_message="",
            success_message="Return to JARVIS to see the connection status.",
        )
    except (OSError, OAuth2Error, requests.RequestException, Warning):
        raise ConnectionError("Google sign-in didn’t complete. Check the OAuth client and try again.") from None
    if not credentials.refresh_token:
        raise ConnectionError("Google did not grant offline access. Reconnect and approve access.")
    if not set(scopes).issubset(credentials.granted_scopes or credentials.scopes or ()):
        raise ConnectionError("Approve the requested Google permissions to connect this app.")
    app = APPS[key]
    profile = _request(credentials, app.test_url, app.test_params)
    with _locks[key]:
        if key == "gmail":
            from core.gmail_replies import connection_state

            _save(key, credentials, **connection_state(profile))
        else:
            _save(key, credentials)


def disconnect(key):
    with _locks[key]:
        save_plugin_config(_namespace(key), {"grant": "", "reply_state": ""} if key == "gmail" else {"grant": ""})


def _ready_credentials(key):
    from google.auth.exceptions import GoogleAuthError
    from google.auth.transport.requests import Request

    credentials = _load(key)
    if not credentials.valid:
        request = Request()
        try:
            credentials.refresh(lambda *args, **kwargs:
                                request(*args, **{**kwargs, "timeout": 8}))
        except GoogleAuthError:
            raise ConnectionError("Google could not refresh access. Reconnect the app in JARVIS.") from None
        _save(key, credentials)
    return credentials


def read_app(key, query=""):
    with _locks[key]:
        credentials = _ready_credentials(key)
        return APPS[key].read(lambda url, params: _request(credentials, url, params),
                              query.strip()[:300])
