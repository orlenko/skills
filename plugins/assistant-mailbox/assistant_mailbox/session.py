"""Which live session is the assistant, and how it hears about mail.

The mailbox belongs to a directory. A session only borrows it: `holder.json` names
the agent process that hooks speak to, and any later agent in that directory, of
any kind, takes over once that process is gone.
"""
from __future__ import annotations

import calendar
import json
import os
import re
import selectors
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import inbox
from .exchange import MailboxError, locked, read_json, root, write_json
from .outbox import lock

AGENTS = ("claude", "codex", "agy")
ONE_SHOT = {"claude": {"-p", "--print"}, "codex": {"exec", "e", "review"}, "agy": {"-p", "--print", "--prompt"}}
CODEX_VALUES = {"-c", "--config", "-m", "--model", "-p", "--profile", "-C", "--cd", "-s", "--sandbox", "-a",
                "--ask-for-approval", "-i", "--image", "--enable", "--disable", "--add-dir", "--remote"}
PROMPTS = ("UserPromptSubmit", "PreInvocation")
UNSEEN_SECONDS = 1800
ASK_AGAIN_SECONDS = 600
POLL_SECONDS = 2.0
CODEX_NOTICE = "Assistant mailbox notice."


# Processes

def _argv(pid: int) -> list[str]:
    """The process's real arguments. `ps` joins them, so a prompt that mentions
    `-p` or `review` would look like a flag or a subcommand."""
    if sys.platform.startswith("linux"):
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        return [os.fsdecode(part) for part in raw.split(b"\0")[:-1]]
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    mib, size = (ctypes.c_int * 3)(1, 49, pid), ctypes.c_size_t(0)  # CTL_KERN, KERN_PROCARGS2
    if libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0):
        raise OSError(ctypes.get_errno(), "sysctl")
    buffer = ctypes.create_string_buffer(size.value)
    if libc.sysctl(mib, 3, buffer, ctypes.byref(size), None, 0):
        raise OSError(ctypes.get_errno(), "sysctl")
    # argc, the executable's path, NUL padding, then the arguments
    raw = buffer.raw[4:size.value]
    count = int.from_bytes(buffer.raw[:4], sys.byteorder)
    raw = raw[raw.index(b"\0"):].lstrip(b"\0")
    return [os.fsdecode(part) for part in raw.split(b"\0")[:count]]


def _ps(pid: int) -> tuple[int, float] | None:
    """(parent, start time) of a live process."""
    try:
        out = subprocess.run(["ps", "-ww", "-o", "ppid=,lstart=", "-p", str(pid)], timeout=5,
                             capture_output=True, text=True, env={**os.environ, "LC_ALL": "C", "TZ": "UTC"}).stdout
        words = out.split()
        start = calendar.timegm(time.strptime(" ".join(words[1:6]), "%a %b %d %H:%M:%S %Y"))
        return int(words[0]), float(start)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def _kind(argv: list[str]) -> str | None:
    for word in argv[:2]:  # npm's Codex runs as `node .../bin/codex.js`
        name = Path(word).name.lower()
        for suffix in (".js", ".cjs", ".mjs"):
            name = name.removesuffix(suffix)
        if name in AGENTS:
            return name
    return None


def _one_shot(kind: str, argv: list[str]) -> bool:
    words = iter(argv[1:])
    for word in words:
        if word == "--":
            return False
        if kind == "codex" and word in CODEX_VALUES:
            next(words, None)
        elif word.split("=", 1)[0] in ONE_SHOT[kind] or (kind == "claude" and re.fullmatch(r"-[a-z]*p", word)):
            return True  # the pattern is for joined flags, like `claude -cp`
    return False


def agent() -> dict | None:
    """The coding agent this command runs under, unless it is a one-shot run."""
    pid = os.getppid()
    for _ in range(12):
        row = _ps(pid)
        if row is None:
            return None
        parent, start = row
        try:
            argv = _argv(pid)
        except (OSError, ValueError):
            return None
        kind = _kind(argv)
        if kind:
            return None if _one_shot(kind, argv) else {"pid": pid, "start": start, "provider": kind}
        if parent <= 1:
            return None
        pid = parent
    return None


def _same(a: dict, b: dict) -> bool:
    return a.get("pid") == b.get("pid") and abs(a.get("start", 0) - b.get("start", 0)) <= 2


def alive(holder: dict) -> bool:
    row = _ps(holder["pid"]) if holder.get("pid") else None
    return bool(row and _same(holder, {"pid": holder["pid"], "start": row[1]}))


# The holder

def holder() -> dict:
    return read_json(root() / "holder.json") or {}


def _save(value: dict) -> dict:
    write_json(root() / "holder.json", value)
    return value


def _codex_binary() -> str | None:
    """The real Codex. aiq's shim would pick an account of its own."""
    override = os.environ.get("ASSISTANT_MAILBOX_CODEX_BIN")
    if override:
        return override
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        path = shutil.which("codex", path=directory or ".")
        try:
            if path and b"AIQ_SHIM" not in Path(path).open("rb").read(512):
                return path
        except OSError:
            continue
    return None


def _codex_subagent(payload: dict) -> bool:
    """Codex subagents run inside the parent's process and fire its hooks."""
    try:
        with open(payload["transcript_path"], encoding="utf-8") as stream:
            source = json.loads(stream.readline())["payload"].get("source")
        return isinstance(source, dict) and "subagent" in source
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def _new_holder(me: dict, session: str) -> dict:
    value = {**me, "session": session, "announced": [], "since": time.time()}
    if me["provider"] == "codex":
        # launchd starts the collector with a bare PATH, and npm's codex needs node.
        value["codex"] = {"thread": session, "binary": _codex_binary(), "path": os.environ.get("PATH", ""),
                          "home": os.environ.get("CODEX_HOME") or str(Path.home() / ".codex")}
    return _save(value)


def take(session: str, event: str, payload: dict) -> dict | None:
    """This session's holder record, taking the place of one that is gone."""
    me = agent()
    if me is None or (me["provider"] == "codex" and _codex_subagent(payload)):
        return None
    with lock():
        current = holder()
        if current and _same(current, me):
            if session in ("", current.get("session")):
                return current
            if current.get("session") and event not in ("SessionStart", *PROMPTS):
                return None
            return _new_holder(me, session)  # /clear, /new or resume in the same process
        if current and alive(current):
            return None
        return _new_holder(me, session)


def attach() -> dict:
    inbox.require_config()
    me = agent()
    if me is None:
        raise MailboxError("Run attach from inside an interactive Claude, Codex or agy session")
    session = {"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_THREAD_ID"}.get(me["provider"], "")
    with lock():
        value = _new_holder(me, os.environ.get(session, "") if session else "")
    return {"provider": value["provider"], "pid": value["pid"], "attached": True}


# What to say. Counts and a command only: never text that a sender wrote.

def command(*args: str) -> str:
    return shlex.join([str(Path(__file__).resolve().parents[1] / "bin" / "assistant-mailbox"), *args])


def attention() -> dict[str, dict]:
    """Everything the assistant should hear about, by a key that changes when it does."""
    found = {}
    for row in inbox.records():
        base = f"{inbox.key(row)}@{row['item']['rev']}"
        if row["state"] == "new":
            found[base] = row
        if inbox.is_due(row):
            found[f"{base}#due"] = row
        if row["state"] == "withdrawn" and row.get("was"):
            found[f"{base}#withdrawn"] = row
    return found


def _message(keys, *, claimed: int = 0) -> str:
    keys = list(keys)
    due = sum(k.endswith("#due") for k in keys)
    gone = sum(k.endswith("#withdrawn") for k in keys)
    new = len(keys) - due - gone
    parts = [text for count, text in (
        (new, f"{new} new item{'s' * (new != 1)}"), (due, f"{due} reminder{'s' * (due != 1)} due"),
        (gone, f"{gone} claimed item{'s' * (gone != 1)} withdrawn by the sender"),
        (claimed, f"{claimed} item{'s' * (claimed != 1)} claimed and not finished")) if count]
    return (f"Assistant mailbox: {', '.join(parts)}. List with: {command('inbox')} . Read and take new ones "
            f"with: {command('claim')} . {inbox.NOTICE}")


def _announce(mine: dict, *, everything: bool = False) -> str:
    """What this holder has not heard, now marked as heard. "" if it lost the role."""
    with lock():
        current = holder()
        if not _same(current, mine) or current.get("session") != mine.get("session"):
            return ""
        waiting = attention()
        fresh = [k for k in waiting if everything or k not in current["announced"]]
        # Whatever hook speaks to a new holder first also passes on what the last one
        # had claimed. It need not be SessionStart: that has already run before attach.
        claimed = 0
        if everything or not current.get("briefed"):
            claimed = sum(row["state"] == "claimed" for row in inbox.records())
        if fresh or not current.get("briefed"):
            _save({**current, "announced": sorted(waiting), "briefed": True})
        return _message(fresh, claimed=claimed) if fresh or claimed else ""


# Hooks

def _payload(raw: str, event: str) -> dict:
    """agy's camelCase payload under the names Claude and Codex use."""
    try:
        value = json.loads(raw) if raw.strip() else {}
    except ValueError:
        value = {}
    if not isinstance(value, dict):
        value = {}
    paths = value.get("workspacePaths")
    if isinstance(paths, list) and paths:
        value.setdefault("cwd", paths[0])
    if value.get("conversationId"):
        value.setdefault("session_id", value["conversationId"])
    value.setdefault("hook_event_name", event)
    return value


def _in_directory(cwd: str) -> bool:
    directory = inbox.config().get("dir")
    return bool(directory and cwd) and Path(cwd).resolve().is_relative_to(directory)


def _waiter_running() -> bool:
    with locked(root(), "waiter.lock", wait=0) as got:
        return not got


def _agy_wait_request(mine: dict) -> str:
    """agy's hooks cannot wait, so the session itself has to keep a waiter running."""
    if mine["provider"] != "agy" or _waiter_running() or time.time() - mine.get("asked", 0) < ASK_AGAIN_SECONDS:
        return ""
    with lock():
        _save({**holder(), "asked": time.time()})
    return f"To hear about new mail while idle, start this as a background command now: {command('wait')}"


def _wrap(provider: str, event: str, text: str) -> dict:
    if not text:
        return {}
    if provider == "agy":
        return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def hook_context(provider: str, payload: dict) -> dict:
    event = payload["hook_event_name"]
    if provider == "agy":
        if not _in_directory(str(payload.get("cwd") or "")):
            return {}
        if event == "PreInvocation" and int(payload.get("invocationNum") or 0) > 0:
            return {}  # it fires before every model call; only the first starts a turn
    mine = take(str(payload.get("session_id") or ""), event, payload)
    if mine is None:
        other = holder()
        me = agent() if event == "SessionStart" else None
        if me and other and not _same(other, me):
            return _wrap(provider, event, "Another live session is this directory's assistant and receives its "
                                          f"mailbox notices. To move them here, run: {command('attach')}")
        return {}
    lines = []
    if event == "SessionStart":
        lines.append(_announce(mine, everything=True))
        last = (read_json(root() / "collector.json") or {}).get("at", 0)
        if time.time() - last > 900:
            lines.append(f"The mailbox collector has not run for 15 minutes. Check: {command('status')}")
    else:
        lines.append(_announce(mine))
    lines.append(_agy_wait_request(mine))
    return _wrap(provider, event, "\n".join(filter(None, lines)))


def hook_stop(provider: str, payload: dict) -> dict:
    if provider == "agy" and not _in_directory(str(payload.get("cwd") or "")):
        return {}
    mine = take(str(payload.get("session_id") or ""), "Stop", payload)
    if mine is None:
        return {}
    # An item is announced once per holder, so this cannot keep a turn going.
    text = "\n".join(filter(None, [_announce(mine), _agy_wait_request(mine)]))
    return {"decision": "continue" if provider == "agy" else "block", "reason": text} if text else {}


def wait(mine: dict, timeout: float = 86000) -> str:
    """Block until there is something new for this holder. "" when it should give up."""
    deadline = time.monotonic() + timeout
    # A waiter left by a replaced session notices within one poll and lets go.
    with locked(root(), "waiter.lock", wait=POLL_SECONDS * 2 + 1) as got:
        if not got:
            return ""
        with lock():
            current = holder()
            if current.pop("asked", None):  # the request was answered; ask again next time
                _save(current)
        while time.monotonic() < deadline:
            current = holder()
            if (not _same(current, mine) or current.get("session") != mine.get("session")
                    or not alive(current)):
                return ""
            text = _announce(current)
            if text:
                return text
            time.sleep(POLL_SECONDS)
    return ""


def hook_wait(provider: str, payload: dict) -> str:
    mine = take(str(payload.get("session_id") or ""), payload["hook_event_name"], payload)
    return wait(mine) if mine else ""


# From the collector: wake Codex, and catch a wake that never happened

class _Codex:
    """A few bounded calls to `codex app-server`. Starts no model and resumes no thread."""

    def __init__(self, target: dict):
        env = {**os.environ, "PATH": target["path"], "CODEX_HOME": target["home"], "AIQ_BYPASS": "1"}
        self.thread, self.buffer, self.counter = target["thread"], b"", 0
        self.deadline = time.monotonic() + 8
        self.process = subprocess.Popen([target["binary"], "app-server", "--stdio"], env=env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.process.stdout, selectors.EVENT_READ)

    def __enter__(self):
        try:
            self.call("initialize", clientInfo={"name": "assistant_mailbox", "version": "1"},
                      capabilities={"experimentalApi": True})
            self._send({"method": "initialized", "params": {}})
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *exc):
        self.selector.close()
        self.process.kill()
        self.process.wait()
        for pipe in (self.process.stdin, self.process.stdout):
            try:
                pipe.close()
            except OSError:
                pass

    def _send(self, value: dict) -> None:
        self.process.stdin.write(json.dumps(value).encode() + b"\n")
        self.process.stdin.flush()

    def call(self, method: str, **params) -> dict:
        self.counter += 1
        self._send({"id": self.counter, "method": method, "params": params})
        while True:
            while b"\n" in self.buffer:
                line, self.buffer = self.buffer.split(b"\n", 1)
                answer = json.loads(line)
                if answer.get("id") == self.counter:
                    if "error" in answer:
                        raise MailboxError(str(answer["error"])[:300])
                    return answer.get("result") or {}
            left = self.deadline - time.monotonic()
            if left <= 0 or not self.selector.select(left):
                raise MailboxError("Codex did not answer in time")
            data = os.read(self.process.stdout.fileno(), 65536)
            if not data:
                raise MailboxError("Codex closed the connection")
            self.buffer += data

    def notice(self, text: str) -> None:
        cursor = None
        while True:
            page = self.call("thread/queue/list", threadId=self.thread, limit=100, cursor=cursor)
            for entry in page.get("data", []):
                parts = entry.get("input") or [{}]
                if str(parts[0].get("text", "")).startswith(CODEX_NOTICE):
                    return  # one is already waiting; it says to read the inbox
            cursor = page.get("nextCursor")
            if not cursor:
                break
        self.call("thread/queue/add", threadId=self.thread,
                  input=[{"type": "text", "text": f"{CODEX_NOTICE} {text}", "text_elements": []}])


def _wake_codex(mine: dict, fresh: list[str]) -> None:
    wake = mine.get("wake") or {}
    failures = wake.get("failures", 0)
    if failures and time.time() < wake["at"] + min(60 * 2 ** (failures - 1), 1800):
        return
    try:
        if not mine["codex"]["thread"] or not mine["codex"]["binary"]:
            raise MailboxError("No Codex thread or binary is recorded. Run attach from the session")
        with _Codex(mine["codex"]) as client:
            client.notice(_message(fresh))
        wake, heard = {"at": time.time(), "failures": 0, "error": None}, fresh
    except (MailboxError, OSError, ValueError, KeyError) as exc:
        wake, heard = {"at": time.time(), "failures": failures + 1, "error": str(exc)[:300]}, []
    with lock():
        current = holder()
        if _same(current, mine) and current.get("session") == mine.get("session"):
            _save({**current, "wake": wake, "announced": sorted({*current["announced"], *heard})})


def after_collect() -> str | None:
    """Runs at the end of each pass. Returns a notification error, if any."""
    mine = holder()
    if not mine or not alive(mine):
        return None
    fresh = {k: row for k, row in attention().items() if k not in mine["announced"]}
    if fresh and mine["provider"] == "codex":
        _wake_codex(mine, list(fresh))
        mine = holder()
    told = mine.get("told_user", [])
    late = [k for k, row in fresh.items() if k not in mine["announced"] and k not in told
            and not k.endswith("#due") and time.time() - row["collected_at"] > UNSEEN_SECONDS]
    if not late:
        return None
    error = inbox.notify("Assistant mailbox", f"{len(late)} item(s) waiting. The open assistant session "
                                              "has not seen them yet.")
    if not error:
        with lock():
            _save({**holder(), "told_user": sorted({*told, *late})})
    return error


def status() -> dict:
    mine = holder()
    row = {"provider": mine.get("provider"), "pid": mine.get("pid"), "alive": bool(mine) and alive(mine),
           "waiter_running": _waiter_running()}
    if mine.get("wake"):
        row["last_codex_wake"] = mine["wake"]
    if mine:
        row["not_announced"] = len([k for k in attention() if k not in mine["announced"]])
    return row
