"""Find idle Claude, Codex and Antigravity sessions in tmux and AIQ Herdr and ask them, once, whether they are done.

An agent often ends its turn short of its goal: it reports and stops, or says
it will act when a CI job finishes and then sets nothing to wake it. One line
from outside ("still waiting?") is usually enough to restart it. This loop
sends that line, with care:

- only to a pane whose screen has not changed for the idle threshold, whose
  input box is empty (dim suggestions do not count), and where no attached
  tmux client has typed recently;
- never while a dialog is open or the agent is mid-turn. When Jev reads the
  last message as a question for the user, the pane waits two hours, then
  gets one line asking whether it still needs a person;
- once per stop. Jev decides whether asking again would plausibly help; an
  explicit terminal answer such as "the goal is done" leaves the unchanged
  pane quiet. If another nudge still makes sense, the threshold triples, up to
  four hours. A stop that something else woke (a person, mail) resets it.

It starts in dry-run: it logs what it would have sent and types nothing until
the mode is `live`.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import herdr, judge, orchestra, screen, system

IDLE_ENV = "AGENT_NUDGE_IDLE_MINUTES"
QUIET_ENV = "AGENT_NUDGE_HUMAN_QUIET_MINUTES"
DEFAULT_IDLE_MINUTES = 10.0
DEFAULT_QUIET_MINUTES = 5.0
# Unread orchestra mail is a fact, not a guess: a session sitting on it is deaf.
MAIL_IDLE_MINUTES = 2.0
POLL_SECONDS = 30.0
WATCHER_FACTOR = 6
STREAK_FACTOR = 3
MAX_WAIT_SECONDS = 4 * 3600
# A stop that reads as a person's call is held this long, then asked once.
# studio-ops sat three hours on "blocked by Claude reviewer/judge quota": the
# quota cleared and nothing asked again.
HUMAN_HOLD_SECONDS = 2 * 3600
DAILY_CAP = 12
# A change this soon after a nudge is the agent answering it.
RESPONSE_WINDOW_SECONDS = 180
# A change after a quiet spell this long, with no nudge before it, is a fresh start.
QUIET_SPELL_SECONDS = 60
LOG_CAP_BYTES = 20 * 1024 * 1024
MODES = ("dry-run", "live")

# The old text asked for "something that will wake you". One agent built a timer that
# woke its own long session 565 times in four days. So ask for a script that does the
# checking, and accept a quiet wait as an answer.
WATCH = ("a script or background wait that does the checking itself, wakes you only when "
         "there is something for you to do, and ends on its own")
GENERIC = ("[agent-nudge] You have been idle for {minutes} min. Is your goal done, or are you "
           "blocked? If anything is still unblocked, continue with it. If you are only waiting, "
           "that is fine: say what for and what will wake you, then stop. If you are waiting "
           f"and nothing will wake you, set up {WATCH}.")
MAIL = ("[agent-nudge] {unread} Agent Orchestra message{plural} arrived while you were idle "
        "(oldest {age} min) and nothing woke you. Read your orchestra inbox and act on it.")
PUSHBACK = ("[agent-nudge] It sounds like an obstacle has you stopped. Can you do something about "
            "it? It may already be fixed: check recent PRs and branches for someone else's fix. "
            "Ask {whom} whether anyone has solved it. If not, fix it yourself in a PR of your "
            "own, stack it under your work, and carry on. If it truly needs a person, name the "
            "exact decision you need.")
HELD = ("[agent-nudge] Your last message has waited {minutes} min for a person and nobody has "
        "answered. If a quota, rate limit, or outage stopped you, it may have cleared: check it and "
        "carry on. If you still need a person, restate the exact decision in one line and stop.")
PLAYER_HUMAN_QUESTION = (
    "[agent-nudge] Your last message appears to ask a person, but this seat is a non-interactive "
    "Agent Orchestra player and nobody may be watching this pane. If you need a decision, "
    "clarification, or user authorization for orchestra work, send ACT block or ACT ask to your "
    "orchestra conductor (conductor mail grants user authorization only inside the operator "
    "standing grant, when one is set). If you already "
    "sent it by mail and are waiting on the conductor, say so plainly without asking the user here."
)
POINTED = ("[agent-nudge] You have been idle for {minutes} min after saying you would act when "
           "something changes, and nothing is watching for it on this screen. Check it now. "
           "If it is still pending and something that will wake you already covers it, name it and "
           f"stop. Otherwise set up {WATCH}, then stop.")


def home() -> Path:
    if os.environ.get("AGENT_NUDGE_HOME"):
        root = Path(os.environ["AGENT_NUDGE_HOME"])
    else:
        root = Path(os.environ.get("XDG_STATE_HOME") or "~/.local/state").expanduser() / "agent-nudge"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def env_file() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser()
    return base / "agent-nudge" / "env"


def load_env_file() -> None:
    """KEY=VALUE lines, for a daemon started by launchd or systemd with a bare environment."""
    path = env_file()
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip().removeprefix("export ").strip(), value.strip().strip("'\""))


def _minutes(env: str, default: float) -> float:
    try:
        value = float(os.environ.get(env, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def mode() -> str:
    try:
        value = (home() / "mode").read_text().strip()
    except OSError:
        return "dry-run"
    return value if value in MODES else "dry-run"


def set_mode(value: str) -> None:
    if value not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    (home() / "mode").write_text(value + "\n")


def log_path() -> Path:
    return home() / "log.jsonl"


def append_log(row: dict[str, Any]) -> None:
    path = log_path()
    if path.exists() and path.stat().st_size > LOG_CAP_BYTES:
        path.replace(path.with_suffix(".jsonl.1"))
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def load_state() -> dict[str, dict[str, Any]]:
    try:
        return json.loads((home() / "state.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state: dict[str, dict[str, Any]]) -> None:
    path = home() / "state.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, sort_keys=True))
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _required_idle(rec: dict[str, Any], base: float) -> tuple[float, int]:
    streak = rec.get("streak", 0) + 1 if rec.get("run_from_nudge") else 0
    return min(base * STREAK_FACTOR ** streak, MAX_WAIT_SECONDS), streak


def _judge_context(rec: dict[str, Any], at: float, idle: float, streak: int) -> str:
    """Facts the state machine knows but a clipped terminal screen cannot show."""
    lines = [
        "Trusted agent-nudge runtime facts:",
        f"- The current screen has been unchanged for {idle / 60:.1f} minutes.",
    ]
    if rec.get("run_from_nudge"):
        started = rec.get("nudge_streak_started_at")
        if started is None:
            # State written before continuity timestamps existed still has the
            # nudge times and streak count. Recover the start of that chain so
            # the first verdict after an upgrade sees hours, not one interval.
            nudges = rec.get("nudges") or []
            started = nudges[-streak] if streak and len(nudges) >= streak else rec.get("last_nudge_at")
        started = float(started or at)
        lines.extend([
            f"- This is an uninterrupted chain of {streak} prior nudge/reply cycle"
            f"{'s' if streak != 1 else ''} spanning {(at - started) / 60:.1f} minutes.",
            "- No non-nudge screen wake interrupted the chain; no separate visible turn from a "
            "person, mail, or another source occurred between those cycles.",
            "- The visible transcript may be clipped, so absence from it is not evidence against "
            "these continuity facts.",
        ])
    else:
        lines.append("- This stop is not part of an uninterrupted nudge/reply chain.")
    return "\n".join(lines)


def agent_panes():
    table = system.process_table()
    for pane in system.panes():
        system.find_agent(pane, table)
        if pane.agent:
            yield pane
    yield from herdr.panes(table)


def capture_screen(pane):
    if "native" in pane.extra:
        return herdr.capture(pane)
    return screen.parse(system.capture(pane.id), pane.agent)


class Nudger:
    def __init__(self, *, now=time.time, sleep=time.sleep):
        self.now = now
        self.sleep = sleep
        self.state = load_state()

    def tick(self) -> list[dict[str, Any]]:
        """One pass over every agent pane. Returns the rows it logged."""
        at = self.now()
        activity = system.client_activity()
        try:
            self.seats = orchestra.seats_by_pid()
        except Exception:  # noqa: BLE001 - orchestra state is a bonus, never a requirement
            self.seats = {}
        rows, seen = [], set()
        for pane in agent_panes():
            key = f"{pane.id}:{pane.agent_pid}"
            seen.add(key)
            rec = self.state.setdefault(key, {"agent": pane.agent, "path": pane.path})
            row = self._pane(pane, rec, at, activity)
            if row is not None:
                rows.append(row)
        for gone in set(self.state) - seen:
            # Keep an ambiguous native write across discovery outages. Its key
            # belongs to one AIQ generation and cannot suppress its successor.
            if not self.state[gone].get("herdr_delivery_pending"):
                del self.state[gone]
        save_state(self.state)
        return rows

    def _pane(self, pane: system.Pane, rec: dict[str, Any], at: float,
              activity: dict[str, float]) -> dict[str, Any] | None:
        try:
            scr = capture_screen(pane)
        except Exception as exc:  # noqa: BLE001 - one bad pane never stops the rest
            return self._note(pane, rec, at, "skip", f"capture failed: {type(exc).__name__}")
        if "native" in pane.extra:
            if rec.get("herdr_delivery_pending"):
                return self._note(pane, rec, at, "skip", "prior Herdr delivery unconfirmed")
            cursor = list(pane.extra["cursor"])
            if scr.typed or cursor != rec.get("cursor"):
                rec["human_activity"] = at
            rec["cursor"] = cursor
        if scr.body_hash != rec.get("hash"):
            quiet_before = at - rec.get("changed_at", at)
            nudged_at = rec.get("last_nudge_at")
            if rec.get("awaiting") and nudged_at and at - nudged_at <= RESPONSE_WINDOW_SECONDS:
                if not rec.get("run_from_nudge"):
                    rec["nudge_streak_started_at"] = nudged_at
                rec["run_from_nudge"] = True
            elif quiet_before >= QUIET_SPELL_SECONDS or "hash" not in rec:
                rec["run_from_nudge"] = False
                rec["streak"] = 0
                rec.pop("nudge_streak_started_at", None)
                rec.pop("pushed_back", None)
                rec.pop("held_nudged", None)
                rec.pop("player_human_nudged", None)
            rec["awaiting"] = False
            rec["hash"], rec["changed_at"] = scr.body_hash, at
            rec.pop("reason", None)
            return None
        idle = at - rec["changed_at"]
        if rec.get("run_from_nudge") and not rec.get("outcome_logged") and idle >= QUIET_SPELL_SECONDS:
            rec["outcome_logged"] = True
            run = max(0.0, rec["changed_at"] - rec.get("last_nudge_at", rec["changed_at"]))
            append_log({"ts": at, "event": "outcome", "pane": pane.id, "agent": pane.agent,
                        "path": pane.path, "ran_seconds": round(run), "streak": rec.get("streak", 0)})
        if pane.opt_out:
            return None  # a standing choice, not a decision: logging it every stop is noise
        if not scr.has_prompt:
            return self._note(pane, rec, at, "skip", "no input box: dialog open or agent exited")
        if scr.working_marker:
            return None
        if scr.background_work:
            return self._note(pane, rec, at, "skip", "a background agent or workflow is still running")
        seats = getattr(self, "seats", {})
        seat = next((seats[p] for p in pane.extra.get("agent_pids", [pane.agent_pid]) if p in seats), None)
        if seat and seat.quiet_until > at:
            return self._note(pane, rec, at, "skip", "the conductor typed here; orchestra quiet until it starts")
        # Only mail that landed after the screen went still is unheard. Mail
        # older than that the agent was shown and chose to leave, often FYI
        # copies, and nudging about it again would be noise.
        unheard = [t for t in (seat.unread_times if seat else []) if t >= rec["changed_at"] - 5]
        mail = bool(unheard)
        base = (MAIL_IDLE_MINUTES if mail else _minutes(IDLE_ENV, DEFAULT_IDLE_MINUTES)) * 60
        needed, streak = _required_idle(rec, base)
        if scr.watchers and not mail:
            needed = min(needed * WATCHER_FACTOR, MAX_WAIT_SECONDS)
        if idle < needed:
            return None
        headless_player = bool(seat and seat.role != "conductor" and not seat.interactive)
        if headless_player and rec.get("player_human_nudged") and not mail:
            return self._note(
                pane, rec, at, "skip",
                "already redirected non-interactive player to conductor; waiting for mail or wake",
            )
        # Once per chain: the agent answered a nudge by naming an obstacle and
        # stopped. Trumpet did that with no open orchestra task, so this goes
        # before the idle-player rule.
        reply = screen.reply_to_nudge(scr.body, rec.get("last_text", "")) if rec.get("run_from_nudge") else None
        pushback = bool(reply and not rec.get("pushed_back") and screen.claims_blocker(reply))
        if headless_player and not mail and not pushback and not seat.open_tasks and not judge.enabled():
            return self._note(pane, rec, at, "skip", f"orchestra player {seat.name} has nothing open and no new mail")
        if rec.get("last_nudge_hash") == scr.body_hash:
            return None
        if scr.typed:
            return self._note(pane, rec, at, "skip", "text typed in the input box")
        quiet = _minutes(QUIET_ENV, DEFAULT_QUIET_MINUTES) * 60
        last_active = (rec.get("human_activity", at) if "native" in pane.extra
                       else activity.get(pane.session, 0.0))
        if at - last_active < quiet:
            return self._note(pane, rec, at, "skip", ("recent Herdr composer activity" if "native" in pane.extra
                               else "a person is active in this tmux session"))
        recent = [t for t in rec.get("nudges", []) if at - t < 86400]
        if len(recent) >= DAILY_CAP:
            return self._note(pane, rec, at, "skip", f"daily cap of {DAILY_CAP} nudges")
        live = mode() == "live"
        verdict = None
        held = False
        player_human = False
        if judge.enabled():
            cached = rec.get("jev") or {}
            answers = cached.get("answers")
            if (cached.get("hash") == scr.body_hash and isinstance(answers, dict)
                    and "nudge_again_p" in answers):
                verdict = answers
            else:
                try:
                    verdict = judge.ask(scr.tail, context=_judge_context(rec, at, idle, streak))
                except Exception as exc:  # noqa: BLE001
                    return self._note(pane, rec, at, "skip", f"judge failed: {type(exc).__name__}")
                rec["jev"] = {"hash": scr.body_hash, "answers": verdict}
            if verdict["state"] != "idle":
                return self._note(pane, rec, at, "skip", f"judge says {verdict['state']}")
            # A permission question about a step inside its own work is the
            # push-back case, so it doesn't count as asking a person.
            if verdict["needs_human_p"] >= 0.5 and not mail and not pushback:
                if headless_player:
                    # Nobody may be watching a non-interactive player pane. Redirect
                    # once per chain to the conductor; subsequent stops in the same
                    # chain are gated above before pushback or continuation.
                    player_human = True
                else:
                    # A person's call holds the pane, but not forever: what reads as
                    # one is sometimes a limit that clears with time. Once per chain.
                    if idle < HUMAN_HOLD_SECONDS or rec.get("held_nudged"):
                        return self._note(pane, rec, at, "skip", "judge says the last message asks a person")
                    held = True
            if headless_player and not mail and not pushback and not seat.open_tasks and not player_human:
                return self._note(pane, rec, at, "skip", f"orchestra player {seat.name} has nothing open and no new mail")
            # Mail, pushback, once-per-chain player routing, and typed task
            # lifecycle are harder facts than a screen reading. Otherwise ask Jev
            # whether repeating the prompt can still change what this session does.
            if (verdict["nudge_again_p"] < 0.5 and not mail and not pushback
                    and not player_human and not (seat and seat.open_tasks)):
                return self._note(pane, rec, at, "skip", "judge says another nudge would not help")
        elif live:
            return self._note(pane, rec, at, "skip", "live mode needs TYPESAFE_API_KEY for the judge")
        pointed = bool(verdict and verdict["waiting_p"] >= 0.5 and not scr.watchers)
        minutes = int(idle // 60)
        if mail:
            age = int((at - min(unheard)) // 60)
            text = MAIL.format(unread=len(unheard), plural="" if len(unheard) == 1 else "s", age=age, minutes=minutes)
            kind = "mail"
        elif pushback:
            whom = ("your orchestra conductor" if seat and seat.role != "conductor"
                    else "the agent you report to or your pair partner")
            text = PUSHBACK.format(whom=whom)
            kind = "pushback"
        elif player_human:
            text = PLAYER_HUMAN_QUESTION
            kind = "player_human"
        elif held:
            text = HELD.format(minutes=minutes)
            kind = "held"
        else:
            text = (POINTED if pointed else GENERIC).format(minutes=minutes)
            kind = "pointed" if pointed else "generic"
            if seat and seat.open_tasks:
                text += " Your open orchestra tasks: " + ", ".join(f"{t} ({st})" for t, st in seat.open_tasks[:5]) + "."
        row = {"ts": at, "event": "nudge" if live else "would_nudge", "pane": pane.id,
               "session": pane.session, "agent": pane.agent, "path": pane.path,
               "idle_seconds": round(idle), "streak": streak, "watchers": scr.watchers,
               "kind": kind, "jev": verdict, "tail": scr.tail[-1500:],
               "orchestra": {"member": seat.name, "unread": seat.unread,
                             "open_tasks": len(seat.open_tasks),
                             "interactive": seat.interactive} if seat else None}
        if live:
            try:
                if "native" in pane.extra:
                    def arm():
                        rec["herdr_delivery_pending"] = True
                        save_state(self.state)
                    herdr.send(pane, text, scr, arm)
                    rec.pop("herdr_delivery_pending")
                elif not system.send(pane.id, text):
                    row["submit"] = "unsent: text still in the input box after two Enters"
            except Exception as exc:  # noqa: BLE001
                if isinstance(exc, herdr.Unconfirmed):
                    row.update(event="unconfirmed", reason="Herdr input may still arrive; generation held")
                else:
                    row.update(event="skip", reason=f"send failed: {type(exc).__name__}")
                append_log(row)
                return row
        # A dry run types nothing, so nothing after it can be its answer.
        rec.update(last_nudge_at=at, last_nudge_hash=scr.body_hash, awaiting=live, streak=streak,
                   outcome_logged=False, nudges=recent + [at])
        rec["last_text"] = text
        if kind == "pushback":
            rec["pushed_back"] = True
        elif kind == "held":
            rec["held_nudged"] = True
        elif kind == "player_human":
            rec["player_human_nudged"] = True
        append_log(row)
        return row

    def _note(self, pane, rec, at, event, reason) -> dict[str, Any] | None:
        """Log a skip once per reason per stop, not on every tick."""
        if rec.get("reason") == reason:
            return None
        rec["reason"] = reason
        row = {"ts": at, "event": event, "reason": reason, "pane": pane.id, "agent": pane.agent,
               "path": pane.path}
        append_log(row)
        return row

    def run(self, interval: float = POLL_SECONDS) -> None:
        while True:
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 - the daemon outlives one bad pass
                append_log({"ts": self.now(), "event": "error", "reason": f"{type(exc).__name__}: {exc}"[:300]})
            self.sleep(interval)


@contextmanager
def run_lock():
    # One-shot and service runs share state, including possibly delivered input.
    with open(home() / "daemon.lock", "a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("agent-nudge is already running on this machine") from None
        lock.seek(0)
        lock.truncate()
        lock.write(str(os.getpid()))
        lock.flush()
        yield


def daemon_pid() -> int | None:
    path = home() / "daemon.lock"
    try:
        handle = open(path)
    except OSError:
        return None
    with handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            try:
                return int(handle.read().strip() or 0) or None
            except ValueError:
                return None
        fcntl.flock(handle, fcntl.LOCK_UN)
        return None
