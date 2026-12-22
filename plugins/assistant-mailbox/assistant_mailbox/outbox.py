"""What a sender does: leave an item, change it, take it back, look at its receipt."""
from __future__ import annotations

import os
import re
import secrets
import socket
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .exchange import ID, MailboxError, locked, read_json, root, write_json

KINDS = ("todo", "reminder", "draft", "fyi")
BODY_BYTES = 256 * 1024
_BIDI = set("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_SECRETS = {
    "a private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY"),
    "a GitHub token": re.compile(r"\b(gh[opusr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    "a Slack token": re.compile(r"\bxox[abeoprs]-[A-Za-z0-9-]{10,}"),
    "an AWS key": re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"),
    "an API key": re.compile(r"\bsk-[A-Za-z0-9_-]{24,}"),
    "a mailbox invite": re.compile(r"\b(ap1|or1)\.[A-Za-z0-9_-]{40,}"),
}


def one_line(value, name: str, limit: int, *, required: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise MailboxError(f"{name} must be text of at most {limit} characters")
    if any(unicodedata.category(ch) in ("Cc", "Cs", "Zl", "Zp") or ch in _BIDI for ch in value):
        raise MailboxError(f"{name} must be one line without control characters")
    if required and not value.strip():
        raise MailboxError(f"{name} is empty")
    return value


def parse_due(text: str, zone: str | None = None) -> dict:
    """An absolute instant. A bare local time is refused: machines differ in zone."""
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
        if moment.tzinfo is None:
            if not zone:
                raise MailboxError(f"{text!r} has no timezone. Add an offset, like "
                                   "2026-12-22T09:00+00:00, or pass --tz with an IANA name")
            moment = moment.replace(tzinfo=ZoneInfo(zone))
        return {"at": moment.isoformat(), "epoch": moment.timestamp()}
    except (ValueError, KeyError, OSError, OverflowError) as exc:
        raise MailboxError(f"Cannot read {text!r} as an ISO 8601 date and time ({exc})") from exc


def _number(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 1e11:
        raise MailboxError(f"{name} is not a valid number")
    return value


def clean(raw: dict) -> dict:
    """Rebuild an item from known fields. Used on send, and again on arrival."""
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not ID.fullmatch(raw["id"]):
        raise MailboxError("The item has no valid id")
    rev = raw.get("rev")
    if isinstance(rev, bool) or not isinstance(rev, int) or not 1 <= rev < 10**9:
        raise MailboxError("rev is not valid")
    if raw.get("kind") not in KINDS:
        raise MailboxError(f"kind must be one of {', '.join(KINDS)}")
    body = raw.get("body")
    if not isinstance(body, str):
        raise MailboxError("body must be text")
    try:
        size = len(body.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise MailboxError("body is not valid UTF-8") from exc
    if size > BODY_BYTES:
        raise MailboxError(f"body is {size} bytes; the limit is {BODY_BYTES}")
    links = raw.get("links")
    if not isinstance(links, list) or len(links) > 20:
        raise MailboxError("links must be a list of at most 20")
    due = raw.get("due")
    if due is not None:
        if not isinstance(due, dict) or not isinstance(due.get("at"), str):
            raise MailboxError("due is not valid")
        try:
            due = parse_due(due["at"])
            _number(due["epoch"], "due")
        except MailboxError:
            raise MailboxError("due is not valid") from None  # without quoting it back
    if raw["kind"] == "reminder" and due is None:
        raise MailboxError("A reminder needs --due")
    item = {
        "id": raw["id"], "rev": rev, "kind": raw["kind"], "body": body, "due": due,
        "title": one_line(raw.get("title"), "title", 200, required=True),
        "links": [one_line(link, "link", 2000, required=True) for link in links],
        "created_at": _number(raw.get("created_at"), "created_at"),
        "updated_at": _number(raw.get("updated_at"), "updated_at"),
        "user_asked": raw.get("user_asked") is True, "withdrawn": raw.get("withdrawn") is True,
    }
    for name, limit in (("sender", 100), ("provider", 20), ("machine", 255), ("cwd", 4096)):
        item[name] = one_line(raw.get(name, ""), name, limit)
    return item


def _refuse_secrets(item: dict) -> None:
    text = "\n".join([item["title"], item["body"], *item["links"]])
    for name, pattern in _SECRETS.items():
        if pattern.search(text):
            raise MailboxError(f"This looks like it contains {name}. Nothing was saved. "
                               "Say where the credential lives instead of including it")


def _provider() -> str:
    if os.environ.get("CODEX_THREAD_ID"):
        return "codex"
    if os.environ.get("CLAUDECODE"):
        return "claude"
    return os.environ.get("AIQ_PROVIDER", "")[:20]


def _future(due: dict | None) -> None:
    if due and due["epoch"] < time.time() - 60:
        raise MailboxError(f"{due['at']} is in the past")


def _save(item: dict) -> dict:
    item = clean(item)
    write_json(root() / "outbox" / f"{item['id']}.json", item)
    return item


class _Lock:
    def __enter__(self):
        self.lock = locked(root())
        if not self.lock.__enter__():
            self.lock.__exit__(None, None, None)
            raise MailboxError("The mailbox is busy. Nothing was changed; try again")

    def __exit__(self, *exc):
        self.lock.__exit__(None, None, None)


def lock() -> _Lock:
    return _Lock()


def send(*, kind: str, title: str, body: str = "", due: dict | None = None, links=(),
         sender: str = "", user_asked: bool = False) -> dict:
    now, cwd = time.time(), os.getcwd()
    item = clean({
        "id": secrets.token_hex(5), "rev": 1, "kind": kind, "title": title, "body": body, "due": due,
        "links": list(links), "sender": sender or Path(cwd).name, "provider": _provider(),
        "machine": socket.gethostname(), "cwd": cwd, "created_at": now, "updated_at": now,
        "user_asked": user_asked, "withdrawn": False,
    })
    _refuse_secrets(item)
    _future(item["due"])
    with lock():
        if read_json(root() / "store.json") is None:
            write_json(root() / "store.json", {"id": secrets.token_hex(8)})
        return _save(item)


def load(item_id: str) -> dict:
    item = read_json(root() / "outbox" / f"{item_id}.json") if ID.fullmatch(item_id) else None
    if item is None:
        raise MailboxError(f"No item {item_id!r} was sent from this machine")
    return item


def replace(item_id: str, changes: dict) -> dict:
    with lock():
        item = load(item_id)
        if item["withdrawn"]:
            raise MailboxError(f"{item_id} was withdrawn. Send a new item")
        item = clean({**item, **changes, "rev": item["rev"] + 1, "updated_at": time.time()})
        _refuse_secrets(item)
        if "due" in changes:
            _future(item["due"])
        return _save(item)


def withdraw(item_id: str) -> dict:
    with lock():
        item = load(item_id)
        if item["withdrawn"]:
            return item
        return _save({**item, "body": "", "links": [], "withdrawn": True,
                      "rev": item["rev"] + 1, "updated_at": time.time()})


def receipt(item_id: str) -> dict:
    item = load(item_id)
    found = read_json(root() / "receipts" / f"{item_id}.json")
    row = {"id": item_id, "kind": item["kind"], "title": item["title"], "rev": item["rev"],
           "status": "waiting", "note": ""}
    if found:
        row.update(status=found.get("state"), note=found.get("note", ""), at=found.get("at"))
        if found.get("rev") != item["rev"]:
            row.update(status="update-waiting", earlier_version=found.get("state"))
    elif item["withdrawn"]:
        row["status"] = "withdrawn"
    return row


def receipts(cwd: str | None, limit: int = 20) -> list[dict]:
    items = [read_json(path) for path in (root() / "outbox").glob("*.json")]
    rows = [item for item in items if item and (cwd is None or item["cwd"] == cwd)]
    rows.sort(key=lambda item: item["updated_at"], reverse=True)
    return [receipt(item["id"]) for item in rows[:limit]]
