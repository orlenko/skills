from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__, codex_wake
from .core import APIError, OrchestraError, normalize_provider
from .protocol import DEFAULT_TYPE_QUIET_SECONDS, TypeOptions


_TASK_WAIT_POLL_SECONDS = 5.0


def _provider_default() -> str:
    """The flag, then `$AGENT_ORCHESTRA_PROVIDER`, then the agent this runs under."""
    from .core import agent_provider

    return os.environ.get("AGENT_ORCHESTRA_PROVIDER") or agent_provider() or "cli"


def _utc_epoch(value: str) -> float:
    for pattern in ("%Y-%m-%d", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(value, pattern).replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
    raise OrchestraError(f"--before {value!r}: use 2026-09-23 or 2026-09-23T12:00 (UTC)")


def _common(parser: argparse.ArgumentParser, *, member: bool = True) -> None:
    parser.add_argument("--provider")
    parser.add_argument("--cwd", default=os.getcwd())
    if member:
        parser.add_argument("--member-id")
    parser.add_argument("--json", action="store_true", dest="as_json")


def _mail_filters(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--from", action="append", default=[], dest="senders", metavar="NAME",
                        help="Only mail from this member name or id; repeatable")
    parser.add_argument("--act", action="append", default=[], dest="acts", metavar="ACT",
                        help="Only this act (ask, tell, assign, ...); repeatable")
    parser.add_argument("--since", metavar="AGE", help="Only mail sent within this age: 90s, 30m, 2h, 1d")
    parser.add_argument("--limit", type=int, metavar="N", help="Only the newest N, after the filters")
    parser.add_argument("--brief", action="store_true",
                        help="One line per message: time, id, sender, act, task, need, body start")


def _hub_common(parser: argparse.ArgumentParser, *, orchestra: bool = True) -> None:
    if orchestra:
        parser.add_argument("--orchestra-id")
    parser.add_argument("--json", action="store_true", dest="as_json")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-orchestra",
        description="Durable many-agent messaging with a hub, a conductor, and players",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    # argparse renders `help=SUPPRESS` on a subparser as the literal
    # "==SUPPRESS==", so the internal commands are hidden by omitting `help`
    # and keeping them out of the choices metavar instead.
    commands = parser.add_subparsers(
        dest="command",
        required=True,
        metavar="{hub,join,invite,send,inbox,show,wait,finish,status,members,tasks,"
        "events,message,conductor,kick,nick,rename,interactive,grant,leave,close,monitor,podium,herdr-display}",
    )

    hub = commands.add_parser("hub", help="Run and administer the hub on the always-on machine")
    hub_commands = hub.add_subparsers(dest="hub_command", required=True)

    hub_start = hub_commands.add_parser("start", help="Create a hub and print the conductor invite")
    _hub_common(hub_start, orchestra=False)
    hub_start.add_argument("--name", default=socket.gethostname())
    hub_start.add_argument("--bind", default="0.0.0.0")
    hub_start.add_argument("--port", type=int, default=0)
    hub_start.add_argument("--advertise", action="append", default=[])
    hub_start.add_argument("--invite-ttl", type=int, default=3600)

    hub_ensure = hub_commands.add_parser("ensure", help="Restart the hub process if it died")
    _hub_common(hub_ensure)

    hub_status = hub_commands.add_parser("status", help="Show hub process and orchestra state")
    _hub_common(hub_status)

    hub_list = hub_commands.add_parser("list", help="List unclosed hubs on this machine")
    _hub_common(hub_list, orchestra=False)

    hub_unit_parser = hub_commands.add_parser("unit", help="Print a launchd or systemd unit")
    _hub_common(hub_unit_parser)

    hub_invite = hub_commands.add_parser("invite", help="Mint an invite with the admin token")
    _hub_common(hub_invite)
    hub_invite.add_argument("--role", default="player", choices=("player", "conductor"))
    hub_invite.add_argument("--parent", default=None, metavar="MEMBER_ID")
    hub_invite.add_argument("--name", default=None)
    hub_invite.add_argument("--ttl", type=int, default=3600)

    hub_conductor = hub_commands.add_parser("conductor", help="Move the conductor role")
    _hub_common(hub_conductor)
    hub_conductor.add_argument("target", metavar="MEMBER", help="Member id, name, or nickname")

    hub_kick = hub_commands.add_parser("kick", help="Revoke a membership")
    _hub_common(hub_kick)
    hub_kick.add_argument("target", metavar="MEMBER", help="Member id, name, or nickname")
    hub_kick.add_argument("--reason", default=None)

    hub_nick = hub_commands.add_parser("nick", help="Add or remove a member's nicknames")
    _hub_common(hub_nick)
    _nick_arguments(hub_nick)

    hub_rename = hub_commands.add_parser("rename", help="Rename a member in place")
    _hub_common(hub_rename)
    _rename_arguments(hub_rename)

    hub_interactive = hub_commands.add_parser(
        "interactive", help="Mark a player temporarily human-interactive, or return it to normal"
    )
    _hub_common(hub_interactive)
    _interactive_arguments(hub_interactive)

    hub_grant = hub_commands.add_parser(
        "grant",
        help="Set, show, or clear the operator standing grant: the scope in which players run "
             "conductor assigns without asking the human",
    )
    _hub_common(hub_grant)
    grant_source = hub_grant.add_mutually_exclusive_group(required=True)
    grant_source.add_argument("--file", metavar="PATH", help="Read the grant text (markdown) from PATH")
    grant_source.add_argument("--stdin", action="store_true", help="Read the grant text from stdin")
    grant_source.add_argument("--show", action="store_true", help="Print the current grant")
    grant_source.add_argument("--clear", action="store_true", help="Remove the grant")

    hub_close = hub_commands.add_parser("close", help="Close the orchestra for every member")
    _hub_common(hub_close)

    join = commands.add_parser("join", help="Join an orchestra with an or1. invite")
    _common(join, member=False)
    join.add_argument("invite", nargs="?")
    join.add_argument("--name", default=socket.gethostname())
    join.add_argument("--no-monitor", action="store_true")

    invite = commands.add_parser("invite", help="Mint an invite for a new member")
    _common(invite)
    invite.add_argument("--role", default="player", choices=("player", "conductor"))
    invite.add_argument("--parent", default="self", metavar="self|MEMBER_ID")
    invite.add_argument("--name", default=None)
    invite.add_argument("--ttl", type=int, default=3600)

    send = commands.add_parser("send", help="Send a message to members or aliases")
    _common(send)
    send.add_argument("text", nargs="*")
    send.add_argument("--to", action="append", default=[], metavar="TOKEN")
    send.add_argument("--stdin", action="store_true")
    send.add_argument("--act", help="Write the header from flags: the act (ask, tell, done, ...)")
    send.add_argument("--task", metavar="TASK", help="TASK header; needs --act")
    send.add_argument("--re", metavar="MESSAGE_ID", help="RE header; needs --act")
    send.add_argument("--need", help="NEED header; needs --act")
    send.add_argument("--ref", action="append", default=[], metavar="REF",
                      help="REF entry; repeatable; needs --act")
    send.add_argument("--state", help="STATE header; needs --act and --task")

    typing = commands.add_parser(
        "type", help="Conductor: type text into a member's session as if its user typed it"
    )
    _common(typing)
    typing.add_argument("text", nargs="*")
    typing.add_argument("--to", required=True, metavar="MEMBER", help="Member id, name, or nickname")
    typing.add_argument("--stdin", action="store_true", help="Read the text from stdin")
    typing.add_argument("--no-enter", action="store_true", help="Type without submitting")
    typing.add_argument("--anytime", action="store_true",
                        help="Type even when the session is busy or its input box holds text")
    typing.add_argument("--quiet", type=int, default=DEFAULT_TYPE_QUIET_SECONDS, metavar="SECONDS",
                        help="Keep the orchestra silent in that session this long, or until it "
                             "reports STATE started (default %(default)s; 0 for none)")
    typing.add_argument("--task", help="Tie the quiet to this task")
    typing.add_argument("--quiet-until", choices=("started", "done"), default="started",
                        help="End the quiet on the member's STATE started (default), or only "
                             "on its done or block: for a /qc that launches several PRs")
    typing.add_argument("--key", action="append", default=[], metavar="NAME",
                        help="Press this tmux key after the text, instead of Enter; repeatable. "
                             "Alone, `--key Enter` submits what the input box already holds")
    typing.add_argument("--wait", type=float, default=45, metavar="SECONDS",
                        help="Wait this long for the result (default %(default)s; 0 to not wait)")

    quiet = commands.add_parser(
        "quiet",
        help="Conductor: hold a member's mail at the hub and keep the orchestra silent in its "
             "session, without typing anything",
    )
    _common(quiet)
    quiet.add_argument("--to", required=True, metavar="MEMBER", help="Member id, name, or nickname")
    quiet.add_argument("--for", dest="seconds", type=int, default=3600, metavar="SECONDS",
                       help="How long (default %(default)s)")
    quiet.add_argument("--task", help="Only this task's reports end it")
    quiet.add_argument("--until", choices=("started", "done"), default="done",
                       help="What report ends it early (default %(default)s: done or block)")
    quiet.add_argument("--off", action="store_true", help="Lift the hold now")
    quiet.add_argument("--wait", type=float, default=45, metavar="SECONDS")

    close_tasks = commands.add_parser(
        "close-tasks",
        help="Conductor: cancel open tasks at the hub without mailing their owners",
    )
    _common(close_tasks)
    close_tasks.add_argument("--task", action="append", default=[], metavar="TASK")
    close_tasks.add_argument("--before", metavar="DATE",
                             help="Tasks created before this UTC date or time (2026-09-23 or "
                                  "2026-09-23T12:00)")
    close_tasks.add_argument("--owner", action="append", default=[], metavar="MEMBER_ID",
                             help="Cancel only these owners' shares")
    close_tasks.add_argument("--reason", required=True)
    close_tasks.add_argument("--dry-run", action="store_true",
                             help="List what would close and change nothing")

    adopt = commands.add_parser(
        "adopt", help="Move a seat to the agent running this command (Claude <-> Codex)"
    )
    _common(adopt)

    inbox = commands.add_parser("inbox", help="List or claim locally delivered messages")
    _common(inbox)
    inbox.add_argument("--claim", action="store_true")
    _mail_filters(inbox)

    wait = commands.add_parser("wait", help="Wait for locally delivered messages")
    _common(wait)
    wait.add_argument("--timeout", type=float, default=55)
    wait.add_argument("--claim", action="store_true")
    _mail_filters(wait)

    finish = commands.add_parser("finish", help="Mark claimed messages handled")
    _common(finish)
    finish.add_argument("message_ids", nargs="+", metavar="MESSAGE_ID")

    status = commands.add_parser("status", help="Show membership, hub, monitor, and inbox state")
    _common(status)

    display = commands.add_parser("herdr-display", help="Opt this terminal into the Herdr collaboration sidebar")
    _common(display)
    display.add_argument("action", choices=("enable", "disable"))

    members = commands.add_parser("members", help="List every member and its presence")
    _common(members)

    tasks = commands.add_parser(
        "tasks", help="List assigned tasks, each owner's lifecycle, and what needs attention"
    )
    _common(tasks)
    tasks.add_argument(
        "--response-within",
        type=float,
        default=None,
        metavar="SECONDS",
        help="How long an owner has to answer an assignment (default 900)",
    )
    tasks.add_argument(
        "--stale-after",
        type=float,
        default=None,
        metavar="SECONDS",
        help="How long an accepted or started task may go without a report (default 3600)",
    )
    tasks.add_argument("--task", action="append", default=[], metavar="TASK",
                       help="Only this task id; repeatable")
    tasks.add_argument("--match", metavar="REGEX", help="Only task ids this regex finds")
    tasks.add_argument("--brief", action="store_true", help="One line per task and attention item")
    tasks.add_argument("--wait", type=float, default=0, metavar="SECONDS",
                       help="Block until a listed task's state, owners, or latest message "
                            "changes, or this long passes")

    events = commands.add_parser("events", help="List recent system events")
    _common(events)
    events.add_argument("--limit", type=int, default=20)

    show = commands.add_parser(
        "show", help="Print received messages by id without claiming them"
    )
    _common(show)
    show.add_argument("message_ids", nargs="+", metavar="MESSAGE_ID")

    message = commands.add_parser("message", help="Show delivery state of one sent message")
    _common(message)
    message.add_argument("message_id", metavar="MESSAGE_ID")

    conductor = commands.add_parser("conductor", help="Move the conductor role")
    _common(conductor)
    conductor.add_argument("target", metavar="MEMBER", help="Member id, name, or nickname")

    kick = commands.add_parser("kick", help="Revoke another membership")
    _common(kick)
    kick.add_argument("target", metavar="MEMBER", help="Member id, name, or nickname")
    kick.add_argument("--reason", default=None)

    nick = commands.add_parser(
        "nick", help="Conductor: add or remove a member's nicknames, which every member can address"
    )
    _common(nick)
    _nick_arguments(nick)

    rename = commands.add_parser(
        "rename", help="Conductor: rename a member in place; its tasks, mail and seat stay"
    )
    _common(rename)
    _rename_arguments(rename)

    interactive = commands.add_parser(
        "interactive",
        help="Conductor: mark a player temporarily human-interactive, or return it to normal",
    )
    _common(interactive)
    _interactive_arguments(interactive)

    grant = commands.add_parser(
        "grant", help="Print the operator standing grant this member holds (read-only)"
    )
    _common(grant)

    leave = commands.add_parser("leave", help="Leave the orchestra")
    _common(leave)

    close = commands.add_parser("close", help="Close the orchestra for every member")
    _common(close)

    monitor = commands.add_parser("monitor", help="Ensure the inbox monitor is running")
    _common(monitor)
    monitor.add_argument("--restart", action="store_true", help="Reload the monitor after an upgrade")

    podium = commands.add_parser("podium", help="Publish and serve the conductor's work-queue page")
    podium_commands = podium.add_subparsers(dest="podium_command", required=True)
    for name, text in (("check", "Validate a work plan without publishing it"),
                       ("publish", "Validate a work plan and write work-status.json atomically")):
        sub = podium_commands.add_parser(name, help=text)
        sub.add_argument("plan", type=Path, nargs="?",
                         help="The conductor's work-plan JSON (default: the plan the running "
                              "Podium watches)")
        sub.add_argument("--dir", type=Path, help="Data directory (default: state dir /podium)")
        sub.add_argument("--json", action="store_true", dest="as_json")
    bind_help = ("Listen on this address or hostname instead of 127.0.0.1, e.g. a tailnet IP. "
                 "The page has no auth: anyone who reaches it reads the roster, tasks, and plan")
    podium_serve = podium_commands.add_parser("serve", help="Serve the page in the foreground")
    podium_serve.add_argument("--dir", type=Path, help="Data directory (default: state dir /podium)")
    podium_serve.add_argument("--port", type=int, default=None)
    podium_serve.add_argument("--bind", default=None, help=bind_help)
    podium_serve.add_argument("--member-id", help="Show this membership's roster and tasks (read from its monitor)")
    podium_serve.add_argument("--plan", type=Path, help="Republish this work plan whenever it changes")
    podium_start = podium_commands.add_parser(
        "start", help="Serve the page in the background for this membership and print its URL"
    )
    _common(podium_start)
    podium_start.add_argument("--dir", type=Path, help="Data directory (default: state dir /podium)")
    podium_start.add_argument("--port", type=int, default=None)
    podium_start.add_argument("--bind", default=None,
                              help=bind_help + " (default: the last server's, else 127.0.0.1)")
    podium_start.add_argument("--restart", action="store_true", help="Replace a running server, e.g. after an upgrade")
    podium_start.add_argument("--plan", type=Path,
                              help="Republish this work plan whenever it changes; no publish calls")
    for name, text in (("stop", "Stop this membership's background Podium"),
                       ("status", "Show whether this membership's Podium is running, and where")):
        _common(podium_commands.add_parser(name, help=text))

    internal_serve = commands.add_parser("serve")
    internal_serve.add_argument("--orchestra-id", required=True)

    internal_monitor = commands.add_parser("monitor-run")
    internal_monitor.add_argument("--member-id", required=True)

    for hook_name in ("hook-context", "hook-stop", "hook-wait"):
        hook = commands.add_parser(hook_name)
        hook.add_argument("--provider", required=True, choices=("codex", "claude", "agy"))
        # Antigravity names no event in its payload; its hooks.json says it here.
        hook.add_argument("--event", default="")

    return parser


def _bind(value: str | None) -> str | None:
    """A --bind value as the socket takes it: `[::1]` is `::1`, blank is refused."""
    if value is None:
        return None
    bound = value.strip().removeprefix("[").removesuffix("]")
    if not bound:
        raise OrchestraError("--bind needs an address or a hostname")
    return bound


def _rename_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("target", metavar="MEMBER", help="Member id, name, or nickname")
    parser.add_argument("name", metavar="NAME", help="The member's new name")
    parser.add_argument("--drop-old", action="store_true",
                        help="Do not keep the old name as a nickname")


def _interactive_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("target", metavar="MEMBER", help="Member id, name, or nickname")
    toggle = parser.add_mutually_exclusive_group(required=True)
    toggle.add_argument("--on", action="store_true", help="Mark this player human-interactive")
    toggle.add_argument("--off", action="store_true", help="Return this player to normal mode")
    parser.add_argument("--note", default=None, help="Short note describing the interactive task (with --on)")


def _nick_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("target", metavar="MEMBER", help="Member id, name, or nickname")
    parser.add_argument("--add", action="append", default=[], metavar="NICK",
                        help="A nickname to add; repeatable")
    parser.add_argument("--remove", action="append", default=[], metavar="NICK",
                        help="A nickname to remove; repeatable")


def _member_label(row: dict[str, Any]) -> str:
    """`aiq (Harp)`: the joined name, then its nicknames."""
    nicks = row.get("nicks") or []
    return f"{row.get('name')} ({', '.join(nicks)})" if nicks else str(row.get("name"))


def _print(value: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(value, indent=2, sort_keys=True))
        return
    if isinstance(value, dict):
        for key, item in value.items():
            print(f"{key}: {_human(item)}")
    elif isinstance(value, list):
        for item in value:
            print(_human(item))
    else:
        print(value)


def _human(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    if isinstance(value, float) and value > 1_000_000_000:
        return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
    return str(value)


def _parse_age(value: str) -> float:
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    text = value.strip().lower()
    try:
        if text and text[-1] in units:
            return float(text[:-1]) * units[text[-1]]
        return float(text)
    except ValueError:
        raise OrchestraError(f"--since {value!r}: use 90s, 30m, 2h, or 1d") from None


def _sender_matches(row: dict[str, Any], wanted: set[str]) -> bool:
    sender = row.get("from") if isinstance(row.get("from"), dict) else {}
    return bool({str(sender.get("name") or "").lower(), str(sender.get("id") or "").lower()} & wanted)


def _mail_select(args: argparse.Namespace) -> Any:
    """The rows `--from`, `--act`, `--since` and `--limit` keep, or None for all.

    Sessions rebuilt these as jq pipelines over `inbox --json`, and one of
    them failed on a file that was not the JSON it expected.
    """
    if not (args.senders or args.acts or args.since or args.limit):
        return None
    if args.limit is not None and args.limit < 1:
        raise OrchestraError("--limit must be at least 1")
    senders = {name.lower() for name in args.senders}
    acts = {act.lower() for act in args.acts}
    cutoff = datetime.now(timezone.utc).timestamp() - _parse_age(args.since) if args.since else None

    def select(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        kept = [
            row for row in rows
            if (not senders or _sender_matches(row, senders))
            and (not acts or str(row.get("act") or "tell").lower() in acts)
            and (cutoff is None or float(row.get("sent_at") or 0) >= cutoff)
        ]
        if args.limit:
            newest = sorted(kept, key=lambda row: float(row.get("sent_at") or 0))[-args.limit:]
            ids = {str(row["id"]) for row in newest}
            kept = [row for row in kept if str(row["id"]) in ids]
        return kept

    return select


def _clock(moment: Any) -> str:
    try:
        return datetime.fromtimestamp(float(moment)).strftime("%H:%M:%S")
    except (TypeError, ValueError, OverflowError, OSError):
        return "--:--:--"


def _flat(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text[: limit - 1] + "…" if len(text) > limit else text


def _print_brief(rows: list[dict[str, Any]]) -> None:
    for row in rows:
        sender = row.get("from") if isinstance(row.get("from"), dict) else {}
        text = str(row.get("text", ""))
        body = text.split("\n\n", 1)[1] if "\n\n" in text else text
        fields = [
            _clock(row.get("sent_at")),
            str(row["id"]),
            str(sender.get("name") or sender.get("id") or "member"),
            str(row.get("act") or "tell"),
        ]
        if row.get("task"):
            fields.append(f"task={row['task']}")
        if row.get("need") and row.get("need") != "none":
            fields.append(f"need={_flat(row['need'], 40)}")
        if row.get("local_state") == "pending":
            fields.append("(pending)")
        print("  ".join(fields) + "  | " + _flat(body, 100))


def _print_messages(rows: list[dict[str, Any]], as_json: bool, *, brief: bool = False) -> None:
    if as_json:
        _print({"messages": rows, "count": len(rows)}, True)
        return
    if not rows:
        print("No waiting messages.")
        return
    if brief:
        _print_brief(rows)
        return
    for row in rows:
        sender = row.get("from") or {}
        if not isinstance(sender, dict):
            sender = {}
        header = [
            f"[{row['id']}] from {sender.get('name', 'member')}",
            f"act={row.get('act') or 'tell'}",
            f"task={row.get('task') or 'none'}",
            f"need={row.get('need') or 'none'}",
            f"({row.get('local_state', 'pending')})",
        ]
        print(" ".join(header))
        print(str(row.get("text", "")))
        print()


def _print_finish_reminder(member: dict[str, Any], provider: str, rows: list[dict[str, Any]]) -> None:
    """Claiming moves mail out of the way; it does not answer it.

    Two players independently read "claimed" as done and left the senders
    waiting, and the hook kept re-surfacing the same messages because nothing
    had finished them.
    """
    if not rows:
        return
    executable = Path(__file__).resolve().parent.parent / "bin" / "agent-orchestra"
    command = " ".join(
        shlex.quote(part)
        for part in (
            str(executable),
            "finish",
            "--json",
            "--provider",
            normalize_provider(provider),
            "--member-id",
            str(member["member_id"]),
            *[str(row["id"]) for row in rows],
        )
    )
    print(f"Claimed, not handled. When each one is done, run:\n{command}")


def _hub_report(hub_api: Any, record: dict[str, Any]) -> dict[str, Any]:
    from .core import api_request, hub_dir, read_json

    orchestra_id = str(record["orchestra_id"])
    running = hub_api.hub_alive(orchestra_id)
    result: dict[str, Any] = {
        "orchestra_id": orchestra_id,
        "name": record.get("name"),
        "endpoints": record.get("endpoints"),
        "fingerprint": record.get("fingerprint"),
        "port": record.get("port"),
        "closed_at": record.get("closed_at"),
        "running": running,
        "hub_pid": None,
        "remote": None,
        "error": None,
    }
    try:
        result["hub_pid"] = int(read_json(hub_dir(orchestra_id) / "ready.json").get("pid", 0)) or None
    except (OrchestraError, TypeError, ValueError):
        pass
    if running:
        try:
            result["remote"] = api_request(
                hub_api.admin_connection(orchestra_id), "GET", "/v1/status"
            )
        except OrchestraError as exc:
            result["error"] = str(exc)
    return result


def _run_hub(args: argparse.Namespace) -> int:
    from . import hub as hub_api
    from .core import api_request

    if args.hub_command == "start":
        result = hub_api.create_hub(
            name=args.name,
            bind=args.bind,
            port=args.port,
            advertise=args.advertise or None,
            invite_ttl=args.invite_ttl,
        )
        if args.as_json:
            _print(result, True)
            return 0
        print("Agent Orchestra hub is running. This session is not a member of it.")
        print(f"Orchestra: {result['orchestra_id']}")
        for endpoint in result.get("endpoints") or []:
            print(f"Endpoint: {endpoint}")
        print(f"Fingerprint: {result['fingerprint']}")
        print(f"Hub PID: {result['hub_pid']}")
        print(f"Invite expires: {_human(result['invite_expires_at'])}")
        print("Conductor invite, for the conductor machine:")
        print(result["conductor_invite"])
        return 0

    if args.hub_command == "list":
        _print(hub_api.local_hubs(), args.as_json)
        return 0

    record = hub_api.select_hub(args.orchestra_id)
    orchestra_id = str(record["orchestra_id"])

    if args.hub_command == "unit":
        unit = hub_api.hub_unit(orchestra_id)
        if args.as_json:
            _print({"orchestra_id": orchestra_id, "unit": unit}, True)
        else:
            print(unit)
        return 0
    if args.hub_command == "ensure":
        _print({"orchestra_id": orchestra_id, "hub_pid": hub_api.ensure_hub(orchestra_id)}, args.as_json)
        return 0
    if args.hub_command == "status":
        _print(_hub_report(hub_api, record), args.as_json)
        return 0

    hub_api.ensure_hub(orchestra_id)
    connection = hub_api.admin_connection(orchestra_id)
    if args.hub_command == "invite":
        _print(
            api_request(
                connection,
                "POST",
                "/v1/invite",
                {"role": args.role, "parent": args.parent, "name": args.name, "ttl": args.ttl},
            ),
            args.as_json,
        )
        return 0
    if args.hub_command == "conductor":
        _print(api_request(connection, "POST", "/v1/conductor", {"member_id": args.target}), args.as_json)
        return 0
    if args.hub_command == "kick":
        _print(
            api_request(connection, "POST", "/v1/kick", {"member_id": args.target, "reason": args.reason}),
            args.as_json,
        )
        return 0
    if args.hub_command == "nick":
        _print(api_request(connection, "POST", "/v1/nicks", {
            "member": args.target, "add": args.add, "remove": args.remove,
        }), args.as_json)
        return 0
    if args.hub_command == "rename":
        try:
            result = api_request(connection, "POST", "/v1/rename", {
                "member": args.target, "name": args.name, "keep_old": not args.drop_old,
            })
        except APIError as exc:
            if exc.status != 404:
                raise
            raise OrchestraError("This hub predates rename (agent-orchestra 0.2.31). Restart it on 0.2.31 or later") from exc
        _print(result, args.as_json)
        return 0
    if args.hub_command == "interactive":
        if args.off and args.note is not None:
            raise OrchestraError("--note only applies with --on")
        payload: dict[str, Any] = {"member": args.target, "interactive": bool(args.on)}
        if args.note is not None:
            payload["note"] = args.note
        try:
            result = api_request(connection, "POST", "/v1/interactive", payload)
        except APIError as exc:
            if exc.status != 404:
                raise
            raise OrchestraError(
                "This hub predates interactive mode (agent-orchestra 0.2.33). Restart it on 0.2.33 or later"
            ) from exc
        _print(result, args.as_json)
        return 0
    if args.hub_command == "grant":
        if args.show:
            path, payload = "GET", None
        elif args.clear:
            path, payload = "POST", {"clear": True}
        else:
            if args.stdin:
                text = sys.stdin.read()
            else:
                try:
                    text = Path(args.file).expanduser().read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    raise OrchestraError(f"Cannot read the grant file {args.file}: {exc}") from exc
            path, payload = "POST", {"text": text}
        try:
            result = api_request(connection, path, "/v1/grant", payload)
        except APIError as exc:
            if exc.status != 404:
                raise
            raise OrchestraError(
                "This hub predates standing grants (agent-orchestra 0.2.34). Restart it on 0.2.34 or later"
            ) from exc
        if args.as_json:
            _print(result, True)
        else:
            _print_grant(result.get("grant"), cleared=result.get("cleared"))
        return 0
    if args.hub_command == "close":
        _print(api_request(connection, "POST", "/v1/close", {}), args.as_json)
        return 0
    raise OrchestraError(f"Unsupported hub command: {args.hub_command}")


def _print_grant(grant: Any, *, cleared: Any = None) -> None:
    if not isinstance(grant, dict):
        print("Standing grant cleared." if cleared else "No standing grant is set.")
        return
    state = "active" if grant.get("active") else "inactive: the conductor changed since it was set"
    print(f"Standing grant v{grant.get('version')}, set {_human(grant.get('set_at'))}, "
          f"bound to conductor {grant.get('conductor_name')} ({grant.get('conductor_id')}), {state}")
    print()
    print(grant.get("text") or "")


def _select_tasks(result: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    if not (args.task or args.match):
        return result
    try:
        pattern = re.compile(args.match) if args.match else None
    except re.error as exc:
        raise OrchestraError(f"--match {args.match!r}: {exc}") from None
    wanted = set(args.task)

    def keep(task_id: Any) -> bool:
        task_id = str(task_id or "")
        return task_id in wanted or bool(pattern and pattern.search(task_id))

    result = dict(result)
    result["tasks"] = [row for row in result.get("tasks") or [] if keep(row.get("task"))]
    result["attention"] = [item for item in result.get("attention") or [] if keep(item.get("task"))]
    return result


def _task_signature(result: dict[str, Any]) -> list[Any]:
    return [
        (
            row.get("task"),
            row.get("state"),
            [(owner.get("id"), owner.get("state"), owner.get("delivery"))
             for owner in row.get("owners") or []],
            (row.get("latest") or {}).get("id"),
        )
        for row in result.get("tasks") or []
    ]


def _tasks_view(member_api: Any, member: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    """`tasks` narrowed to `--task`/`--match`, and with `--wait`, blocked until it moves.

    One session polled a single task 40 times through `tasks --json | jq select`.
    """
    def read() -> dict[str, Any]:
        return _select_tasks(
            member_api.tasks(
                member, response_within=args.response_within, stale_after=args.stale_after
            ),
            args,
        )

    result = read()
    if args.wait <= 0:
        return result
    before = _task_signature(result)
    deadline = time.monotonic() + args.wait
    while time.monotonic() < deadline:
        time.sleep(min(_TASK_WAIT_POLL_SECONDS, max(0.0, deadline - time.monotonic())))
        result = read()
        if _task_signature(result) != before:
            result["changed"] = True
            return result
    result["changed"] = False
    return result


def _print_tasks_brief(result: dict[str, Any]) -> None:
    from .lifecycle import one_line

    rows = result.get("tasks") or []
    if not rows:
        print("No tasks.")
    for row in rows:
        owners = " ".join(
            f"{owner.get('id')}={owner.get('state')}/{owner.get('delivery')}"
            for owner in row.get("owners") or []
        )
        latest = row.get("latest") or {}
        tail = f"  latest {latest.get('act')} {_clock(latest.get('sent_at'))}" if latest else ""
        print(f"{row.get('task')}  {row.get('state')}  {owners}{tail}")
    attention = result.get("attention") or []
    if attention:
        print("attention:")
        for item in attention:
            print(f"  {one_line(item)}")
    if "changed" in result:
        print(f"changed: {'yes' if result['changed'] else 'no'}")


def run(args: argparse.Namespace) -> int:
    if "provider" in args and args.provider is None:
        # Resolved after parsing, so commands that pass the flag, the hooks
        # among them, never walk the process tree for it.
        args.provider = _provider_default()
    if args.command == "serve":
        from .hub import serve

        serve(args.orchestra_id)
        return 0
    if args.command == "monitor-run":
        from .member import monitor_loop

        monitor_loop(args.member_id)
        return 0
    if args.command.startswith("hook-"):
        from .hooks import hook_context, hook_input, hook_stop, hook_wait

        payload = hook_input(args.event)
        try:
            if args.command == "hook-context":
                result = hook_context(args.provider, payload)
                if result:
                    print(json.dumps(result, separators=(",", ":")))
                return 0
            if args.command == "hook-stop":
                print(json.dumps(hook_stop(args.provider, payload), separators=(",", ":")))
                return 0
            return hook_wait(args.provider, payload)
        except Exception:  # noqa: BLE001 - a hook never fails the turn it runs in
            # Every hook is best-effort. A traceback here reaches the user as a
            # hook error on every turn of every session, which is worse than
            # the mail this one could not surface.
            if args.command == "hook-stop":
                print("{}")
            return 0
    if args.command == "hub":
        return _run_hub(args)
    if args.command == "podium":
        from . import podium

        if args.podium_command in {"start", "stop", "status"}:
            from . import member as member_api

            member = member_api.select_member(provider=args.provider, cwd=args.cwd, member_id=args.member_id)
            member_id = str(member["member_id"])
            if args.podium_command == "start":
                directory = (args.dir or podium.default_dir()).expanduser().resolve()
                port = podium.DEFAULT_PORT if args.port is None else args.port
                plan = args.plan.expanduser().resolve() if args.plan else None
                if plan is not None:
                    podium.publish(plan, directory, check=True)
                _print(podium.start(member, directory, port, restart=args.restart, plan=plan,
                                    bind=_bind(args.bind)), args.as_json)
            elif args.podium_command == "stop":
                _print(podium.stop(member_id), args.as_json)
            else:
                _print(podium.status(member_id), args.as_json)
            return 0
        directory = (args.dir or podium.default_dir()).expanduser()
        if args.podium_command == "serve":
            port = podium.DEFAULT_PORT if args.port is None else args.port
            plan = args.plan.expanduser().resolve() if args.plan else None
            podium.serve(directory, port, args.member_id, plan, _bind(args.bind) or podium.DEFAULT_BIND)
            return 0
        plan = args.plan
        if plan is None:
            plan, watched_dir = podium.watched_plan()
            directory = (args.dir or watched_dir).expanduser()
        result = podium.publish(plan, directory, check=args.podium_command == "check")
        if args.as_json:
            _print(result, True)
        else:
            verb = "Validated" if result["published"] is None else f"Published to {result['published']}:"
            print(f"{verb} {result['items']} explicit work items across {result['members']} members")
        return 0

    from . import member as member_api

    if args.command == "join":
        invite = args.invite or sys.stdin.read().strip()
        if not invite:
            raise OrchestraError("Pass the or1. invite as an argument or on stdin")
        result = member_api.join(
            invite,
            provider=args.provider,
            cwd=args.cwd,
            name=args.name,
            start_background_monitor=not args.no_monitor,
        )
        _print(result, args.as_json)
        return 0

    if args.command == "adopt":
        if not args.member_id:
            raise OrchestraError("adopt needs --member-id: the seat to move to this session")
        _print(member_api.adopt(args.member_id, provider=args.provider, cwd=args.cwd), args.as_json)
        return 0

    member = member_api.select_member(
        provider=args.provider, cwd=args.cwd, member_id=args.member_id
    )

    if args.command == "herdr-display":
        _print(member_api.set_herdr_display(member, args.action == "enable"), args.as_json)
        return 0

    if args.command == "invite":
        _print(
            member_api.invite(
                member, role=args.role, parent=args.parent, name=args.name, ttl=args.ttl
            ),
            args.as_json,
        )
        return 0
    if args.command == "send":
        text = sys.stdin.read() if args.stdin else " ".join(args.text)
        if args.act:
            from .protocol import compose_message

            text = compose_message(text, act=args.act, task=args.task, reply_to=args.re,
                                   need=args.need, refs=args.ref, state=args.state)
        elif args.task or args.re or args.need or args.ref or args.state:
            raise OrchestraError("--task, --re, --need, --ref and --state build the header; add --act")
        result = member_api.send(member, text, to=args.to or None)
        _print(result, args.as_json)
        if not args.as_json and result.get("state") == "closed":
            reason = result.get("reason") or "closed"
            print(
                f"This membership is closed ({reason}); the message was not sent "
                "and this session is no longer in the orchestra."
            )
        return 0
    if args.command == "type":
        text = sys.stdin.read() if args.stdin else " ".join(args.text)
        result = member_api.type_into(
            member, args.to, text.rstrip("\n"),
            options=TypeOptions(submit=not args.no_enter, anytime=args.anytime, quiet=args.quiet,
                                keys=tuple(args.key), until=args.quiet_until),
            task=args.task, wait=args.wait,
        )
        _print(result, args.as_json)
        return 0
    if args.command == "inbox":
        rows = member_api.local_messages(member, claim=args.claim, select=_mail_select(args))
        _print_messages(rows, args.as_json, brief=args.brief)
        if args.claim and not args.as_json:
            _print_finish_reminder(member, args.provider, rows)
        return 0
    if args.command == "show":
        result = member_api.show_messages(member, args.message_ids)
        if args.as_json:
            _print(result, True)
        elif result["messages"]:
            _print_messages(result["messages"], False)
        if not result["messages"]:
            raise OrchestraError(f"No such message here: {' '.join(result['missing'])}")
        if result["missing"] and not args.as_json:
            print(f"Not found: {' '.join(result['missing'])}")
        return 0
    if args.command == "wait":
        rows = member_api.wait_for_messages(
            member, args.timeout, claim=args.claim, select=_mail_select(args)
        )
        _print_messages(rows, args.as_json, brief=args.brief)
        if args.claim and not args.as_json:
            _print_finish_reminder(member, args.provider, rows)
        return 0
    if args.command == "finish":
        _print({"messages": member_api.finish_messages(member, args.message_ids)}, args.as_json)
        return 0
    if args.command == "status":
        _print(member_api.status(member), args.as_json)
        return 0
    if args.command == "members":
        result = member_api.members(member)
        if args.as_json:
            _print(result, True)
        else:
            for row in result["members"]:
                parts = [_member_label(row), row.get("id"), row.get("role"), row.get("presence")]
                if row.get("interactive"):
                    note = row.get("interactive_note")
                    parts.append(f"interactive ({note})" if note else "interactive")
                print("  ".join(str(part) for part in parts))
            grant = result.get("grant")
            if isinstance(grant, dict):
                state = "active" if grant.get("active") else "inactive"
                print(f"standing grant v{grant.get('version')}, set {_human(grant.get('set_at'))}, {state}")
        return 0
    if args.command == "quiet":
        _print(member_api.type_into(
            member, args.to, "",
            options=TypeOptions(quiet=0 if args.off else args.seconds, until=args.until,
                                hold_only=True),
            task=args.task, wait=args.wait,
        ), args.as_json)
        return 0
    if args.command == "close-tasks":
        _print(member_api.close_tasks(
            member, reason=args.reason, tasks=args.task, owners=args.owner,
            before=_utc_epoch(args.before) if args.before else None, dry_run=args.dry_run,
        ), args.as_json)
        return 0
    if args.command == "tasks":
        result = _tasks_view(member_api, member, args)
        if args.brief and not args.as_json:
            _print_tasks_brief(result)
        else:
            _print(result, args.as_json)
        return 0
    if args.command == "events":
        _print({"events": member_api.recent_events(member, limit=args.limit)}, args.as_json)
        return 0
    if args.command == "message":
        _print(member_api.message_status(member, args.message_id), args.as_json)
        return 0
    if args.command == "conductor":
        _print(member_api.set_conductor(member, args.target), args.as_json)
        return 0
    if args.command == "kick":
        _print(member_api.kick(member, args.target, args.reason), args.as_json)
        return 0
    if args.command == "nick":
        _print(member_api.set_nicks(member, args.target, args.add, args.remove), args.as_json)
        return 0
    if args.command == "rename":
        _print(member_api.rename(member, args.target, args.name, keep_old=not args.drop_old), args.as_json)
        return 0
    if args.command == "interactive":
        if args.off and args.note is not None:
            raise OrchestraError("--note only applies with --on")
        _print(
            member_api.set_interactive(member, args.target, bool(args.on), note=args.note),
            args.as_json,
        )
        return 0
    if args.command == "grant":
        result = member_api.read_grant(member)
        if args.as_json:
            _print(result, True)
        else:
            if result.get("hub_error"):
                print(f"Hub unreachable ({result['hub_error']}); showing the monitor's last copy.")
            grant = result.get("grant")
            if isinstance(grant, dict):
                grant = {**grant, "active": result.get("active")}
            _print_grant(grant)
        return 0
    if args.command == "leave":
        _print(member_api.leave(member), args.as_json)
        return 0
    if args.command == "close":
        _print(member_api.close(member), args.as_json)
        return 0
    if args.command == "monitor":
        if args.provider == "codex" and args.restart:
            codex_wake.register(str(member["member_id"]), prefix="AGENT_ORCHESTRA")
        start = member_api.restart_monitor if args.restart else member_api.start_monitor
        _print({"monitor_pid": start(member)}, args.as_json)
        return 0
    raise OrchestraError(f"Unsupported command: {args.command}")


def main() -> None:
    try:
        code = run(build_parser().parse_args())
    except (OrchestraError, KeyboardInterrupt) as exc:
        if isinstance(exc, KeyboardInterrupt):
            print("Interrupted.", file=sys.stderr)
        else:
            print(f"agent-orchestra: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    raise SystemExit(code)
