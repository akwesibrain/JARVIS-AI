"""Poll Gmail and keep reply candidates local until the desktop approves one."""
from base64 import urlsafe_b64encode
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import getaddresses
import json
import re
from urllib.parse import quote

import requests

from core import app_connections as apps
from core import secretstore

_NAMESPACE = apps._namespace("gmail")
_STATE_KEY = _NAMESPACE + ".replies"
_PENDING_LIMIT = 30
_MESSAGE_IDS = re.compile(r"<[^<>\s]+@[^<>\s]+>")


def _state():
    stored = apps.get_plugin_setting(_NAMESPACE, "reply_state", "")
    if not secretstore.is_protected(stored):
        return {}
    return json.loads(secretstore.reveal(stored, _STATE_KEY, cache=False) or "{}")


def _protected(state):
    stored = secretstore.protect(json.dumps(state), _STATE_KEY)
    if not secretstore.is_protected(stored):
        raise apps.ConnectionError("The secure Gmail draft store is unavailable.")
    return stored


def _save_state(state):
    apps.save_plugin_config(_NAMESPACE, {"reply_state": _protected(state)})


def connection_state(profile):
    account, cursor = profile.get("emailAddress"), profile.get("historyId")
    if not account or not cursor:
        raise apps.ConnectionError("Gmail did not return the mailbox profile.")
    old = _state()
    if old.get("account") == account:
        return {"reply_state": _protected(old)}
    return {"reply_state": _protected({
        "account": account, "cursor": str(cursor), "drafts": [], "seen": [],
    })}


def pending():
    return _state().get("drafts", [])


def monitoring_enabled():
    return apps.connected("gmail") and bool(_state().get("cursor"))


def account():
    return _state().get("account", "")


def _prepare(message, owner):
    headers = {header["name"].casefold(): header["value"]
               for header in (message.get("payload") or {}).get("headers", [])}
    if headers.get("auto-submitted", "no").strip().lower() != "no" or "list-id" in headers:
        return None
    addrs = getaddresses([headers.get("reply-to") or headers.get("from") or ""])
    if len(addrs) != 1:
        return None
    name, to = addrs[0]
    if not re.fullmatch(r"[^\s@<>,;:]+@[^\s@<>,;:]+", to) or to.casefold() == owner.casefold():
        return None
    local = to.split("@", 1)[0].casefold()
    if local in {"noreply", "no-reply", "donotreply", "do-not-reply", "mailer-daemon"}:
        return None
    message_id = _MESSAGE_IDS.fullmatch(headers.get("message-id", "").strip())
    if not message_id or not message.get("threadId"):
        return None
    subject = " ".join(headers.get("subject", "").split())[:240]
    first = re.sub(r"[^\w.'’-]", "", name.split()[0])[:36] if name.strip() else ""
    greeting = f"Hi {first}," if first else "Hello,"
    snippet = (message.get("snippet") or "")[:800]
    body = f"{greeting}\n\nThanks for your message. I’ve received it.\n\nBest,"
    return {
        "id": message["id"], "thread": message["threadId"], "to": to, "subject": subject,
        "message_id": message_id.group(), "snippet": snippet, "body": body,
        "references": _MESSAGE_IDS.findall(headers.get("references", ""))[-10:],
        "state": "pending",
    }


def poll():
    """Return the numbers of newly observed inbox messages and prepared replies."""
    with apps._locks["gmail"]:
        account_state = _state()
        if not account_state.get("cursor") or not apps.connected("gmail"):
            return 0, 0
        original_cursor = account_state["cursor"]
        drafts = account_state["drafts"]
        if len(drafts) >= _PENDING_LIMIT:
            return 0, 0
        credentials = apps._ready_credentials("gmail")
        try:
            page = apps._request(credentials, apps._GMAIL + "/history", {
                "startHistoryId": account_state["cursor"], "historyTypes": "messageAdded",
                "labelId": "INBOX", "maxResults": 12,
            })
        except apps.ConnectionError as error:
            if error.status != 404:
                raise
            profile = apps._request(credentials, apps._GMAIL + "/profile", {})
            account_state["cursor"] = profile["historyId"]
            _save_state(account_state)
            raise apps.ConnectionError(
                "Gmail history expired. New mail tracking resumed from the current inbox.") from None

        seen = list(account_state.get("seen", []))
        known = set(seen) | {item["id"] for item in drafts}
        count = prepared = calls = 0
        complete = True
        for record in page.get("history", []):
            for entry in record.get("messagesAdded", []):
                mid = entry.get("message", {}).get("id")
                if not mid or mid in known:
                    continue
                if calls >= 5 or len(drafts) >= _PENDING_LIMIT:
                    complete = False
                    break
                calls += 1
                try:
                    message = apps._request(credentials, apps._GMAIL + f"/messages/{quote(mid, safe='')}", {
                        "format": "full",
                        "fields": "id,threadId,labelIds,snippet,payload(headers(name,value))",
                    })
                except apps.ConnectionError as error:
                    if error.status != 404:
                        raise
                    message = {}
                seen.append(mid)
                known.add(mid)
                if "INBOX" not in message.get("labelIds", ()):
                    continue
                count += 1
                draft = _prepare(message, account_state["account"])
                if draft:
                    drafts.append(draft)
                    prepared += 1
            if not complete:
                break
            account_state["cursor"] = record["id"]
        if complete and not page.get("nextPageToken"):
            account_state["cursor"] = page.get("historyId", account_state["cursor"])
        if seen != account_state.get("seen") or account_state["cursor"] != original_cursor:
            account_state["seen"] = seen[-300:]
            _save_state(account_state)
        return count, prepared


def discard(message_id, owner):
    with apps._locks["gmail"]:
        state = _state()
        if state.get("account") != owner:
            raise apps.ConnectionError("This Gmail account has changed. Reopen the draft list.")
        state["drafts"] = [d for d in state["drafts"] if d["id"] != message_id]
        _save_state(state)


def send_approved(message_id, owner, body):
    """Called exclusively after the user confirms the displayed desktop reply."""
    body = body.strip()
    if not body or len(body) > 20_000:
        raise apps.ConnectionError("Enter a reply between 1 and 20,000 characters.")
    with apps._locks["gmail"]:
        state = _state()
        if state.get("account") != owner:
            raise apps.ConnectionError("This Gmail account has changed. Reopen the draft list.")
        draft = next((d for d in state["drafts"] if d["id"] == message_id), None)
        if draft is None or draft["state"] != "pending":
            raise apps.ConnectionError("This draft is unavailable or delivery is already pending.")
        credentials = apps._ready_credentials("gmail")
        if apps.GMAIL_SEND_SCOPE not in credentials.scopes:
            raise apps.ConnectionError("Reconnect Gmail and approve the send permission.")
        reply = EmailMessage(policy=SMTP)
        reply["From"] = owner
        reply["To"] = draft["to"]
        reply["Subject"] = draft["subject"] if draft["subject"].lower().startswith("re:") else f"Re: {draft['subject']}"
        reply["In-Reply-To"] = draft["message_id"]
        reply["References"] = " ".join([*draft["references"], draft["message_id"]])
        reply.set_content(body)
        raw = urlsafe_b64encode(reply.as_bytes()).decode("ascii")
        draft["state"] = "sending"
        draft["body"] = body
        _save_state(state)
        try:
            result = requests.post(
                apps._GMAIL + "/messages/send",
                json={"raw": raw, "threadId": draft["thread"]},
                headers={"Authorization": f"Bearer {credentials.token}"},
                timeout=apps._TIMEOUT, allow_redirects=False,
            )
            if result.status_code == 200 and result.json().get("id"):
                state["drafts"].remove(draft)
                _save_state(state)
                return
            if 400 <= result.status_code < 500 and result.status_code != 408:
                draft["state"] = "pending"
                _save_state(state)
                raise apps.ConnectionError(f"Gmail rejected the reply (HTTP {result.status_code}).")
        except (requests.RequestException, ValueError):
            pass
        raise apps.ConnectionError("Delivery could not be confirmed. Check Gmail Sent before retrying.")
