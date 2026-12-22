"""The sender's half of a pull, and the file helpers both halves share.

The assistant's machine sends this file's own source over SSH and runs it there,
so it must stay self-contained, ASCII, standard library only, and Python 3.9.
"""
from __future__ import annotations

import base64
import contextlib
import fcntl
import json
import os
import pwd
import re
import sys
import tempfile
import time
from pathlib import Path

FORMAT = 1
MARK = "ASSISTANT-MAILBOX-1 "
ID = re.compile(r"[a-z0-9]{6,32}")
KEEP_SECONDS = 30 * 86400
BATCH_BYTES = 3 * 1024 * 1024
FINAL = ("done", "dropped", "withdrawn")


class MailboxError(Exception):
    pass


def home():
    # Not $HOME: aiq gives some agy accounts a home of their own, and mail saved
    # there would never be collected.
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def root():
    # XDG_STATE_HOME is ignored on purpose: an SSH command and an agent session on
    # one machine can disagree on it, and mail would sit where nobody looks.
    explicit = os.environ.get("ASSISTANT_MAILBOX_HOME")
    return Path(explicit) if explicit else home() / ".local" / "state" / "assistant-mailbox"


def private_dir(path):
    if not path.is_dir():
        private_dir(path.parent)  # mkdir(parents=True) would create these with the umask
        path.mkdir(exist_ok=True, mode=0o700)
    return path


def write_text(path, text):
    """Replace the file whole, or leave the old one. Never a partial file."""
    private_dir(path.parent)
    fd, temp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, str(path))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise


def write_json(path, value):
    write_text(path, json.dumps(dict(value, format=FORMAT), sort_keys=True) + "\n")


def read_json(path):
    """The record, or None when there is none. Anything unreadable raises."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise MailboxError("Cannot read %s: %s" % (path, exc))
    if not isinstance(value, dict) or not isinstance(value.get("format"), int):
        raise MailboxError("%s is not a mailbox record" % path)
    if value["format"] > FORMAT:
        raise MailboxError("%s was written by a newer assistant-mailbox; update this one" % path)
    return value


@contextlib.contextmanager
def locked(base, name="lock", wait=10.0):
    """An exclusive lock. Yields False if another process kept it for `wait` seconds."""
    private_dir(base)
    fd = os.open(str(base / name), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        deadline = time.monotonic() + wait
        got = False
        while not got:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = True
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.02)
        yield got
    finally:
        os.close(fd)


def _expired(item, receipt_path):
    """True once this version has been closed for 30 days by this machine's clock."""
    receipt = read_json(receipt_path)
    return bool(receipt and receipt.get("rev") == item.get("rev") and receipt.get("state") in FINAL
                and time.time() - receipt_path.stat().st_mtime > KEEP_SECONDS)


def exchange(base, request):
    """Store the assistant's receipts, then return the items it does not have."""
    answer = {"format": FORMAT, "store": None, "items": [], "more": False, "errors": []}
    outbox, receipts = base / "outbox", base / "receipts"
    if not outbox.is_dir():
        return answer
    with locked(base) as got:
        if not got:
            raise MailboxError("The outbox is busy")
        answer["store"] = (read_json(base / "store.json") or {}).get("id")
        known = {}
        # Receipts and revisions belong to one outbox. A reinstalled machine
        # behind the same host name must not be given its predecessor's.
        if answer["store"] and request.get("store") == answer["store"]:
            known = request.get("known") or {}
            for receipt in request.get("receipts") or []:
                name = str(receipt.get("id"))
                if ID.fullmatch(name) and (outbox / (name + ".json")).exists():
                    write_json(receipts / (name + ".json"), receipt)
        items = []
        for path in outbox.glob("*.json"):
            try:
                item = read_json(path)
                if item is None or not ID.fullmatch(path.stem) or item.get("id") != path.stem:
                    raise MailboxError("%s does not hold the item it is named for" % path.name)
                receipt_path = receipts / path.name
                if _expired(item, receipt_path):
                    path.unlink()
                    receipt_path.unlink()
                elif int(item["rev"]) > int(known.get(path.stem, 0)):
                    items.append((float(item.get("updated_at") or 0), path.stem, item))
            except (MailboxError, OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
                answer["errors"].append(str(exc)[:200])
    size = 0
    for _, _, item in sorted(items, key=lambda row: row[:2]):
        size += len(json.dumps(item))
        if answer["items"] and size > BATCH_BYTES:
            answer["more"] = True
            break
        answer["items"].append(item)
    answer["errors"] = answer["errors"][:20]
    return answer


def remote_main(payload):
    try:
        answer = exchange(root(), json.loads(base64.b64decode(payload)))
    except (MailboxError, OSError, ValueError) as exc:
        answer = {"format": FORMAT, "failed": str(exc)[:300]}
    # A login script may print first, so the answer is on a line of its own.
    sys.stdout.write("\n" + MARK + json.dumps(answer) + "\n")
