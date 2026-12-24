---
name: nudge
description: "Run agent-nudge on this machine: a daemon that finds Claude Code and Codex sessions in tmux and AIQ Herdr that sit idle after their turn, and types one polite question into each: is your goal done, or are you blocked? Use when the user wants to install, start, stop, check, or switch the nudger between dry-run and live, see what it nudged, or opt a terminal out."
---

# Agent Nudge

Use the bundled `bin/agent-nudge` executable. Resolve its absolute path from
this skill: the plugin root is two directories above this skill directory.

Agents often stop short of their goal. They report and stop, or they say they
will act when a CI job finishes and set nothing up to wake them. One outside
line ("still waiting?") usually restarts them. The nudger sends that line to
tmux panes and native AIQ long sessions in Herdr, one daemon per machine.

## What it does, and when it holds back

Every 30 s it reads each agent pane's screen. It types into a pane only when
all of these hold:

- The screen above the input box has not changed for 10 minutes
  (`AGENT_NUDGE_IDLE_MINUTES`). A monitor or background task in the footer
  stretches that to 60.
- The input box is empty. Dim autosuggestions count as empty; anything a person
  has typed does not.
- No attached tmux client in that session has had keyboard activity in the last
  5 minutes (`AGENT_NUDGE_HUMAN_QUIET_MINUTES`). Herdr exposes no last-key
  timestamp. There the daemon waits this long after an observed draft or cursor movement.
- There is no spinner and no dialog.
- TypeSafe Jev reads the screen as idle, and the last message is not a question
  for the user. A quota or outage in a tool the agent calls doesn't count as a
  question. A question that sits unanswered for two hours gets one line asking
  whether it still needs a person, once per chain.

It nudges once per stop. Before a repeat, Jev reads the visible conversation
and receives trusted continuity facts from the daemon: the unchanged duration,
the number and elapsed span of consecutive nudge/reply cycles, and whether any
non-nudge wake interrupted them. It decides whether asking again could
plausibly cause useful work or a useful blocker report. An explicit terminal
answer such as "the goal is done; nothing is pending" leaves that unchanged
pane quiet. When another nudge still makes sense, the next wait triples, up to
4 hours. Anything else that wakes the agent, a person or mail, resets the wait.
There is a cap of 12 nudges per pane per day.

When Jev reads the last message as waiting on something outside the agent,
and nothing in the footer is watching for it, the nudge says so and asks the
agent to check now or to set up a watch. Every other nudge asks whether the
goal is done or blocked. Both accept a quiet wait as an answer, and both ask
for a script that does the checking and wakes the agent only when there is
something for it to do. Nudges start with `[agent-nudge]`, so an agent never
takes one for its user.

When an agent answers a nudge by naming an obstacle and stopping ("blocked on
the engine defect", "waiting for #73 to merge", "asked the conductor for a
ruling; if you'd rather I just go, say so"), the next nudge in that chain
pushes back once: can you do something about it? Check recent PRs for
someone else's fix, ask your conductor, manager agent or pair partner, or fix
it yourself in a PR stacked under your work. If it truly needs a person, name
the decision. This goes out even when the reply was a permission question or
the player has no open task. A wait that names what will wake the agent
("waiting for #73; watch.sh wakes me") doesn't count, unless the reply suggests
that the wake-up has ended or is only hoped for. A wait on the user ("waiting on your recording")
doesn't count, and neither does a denial ("nothing is blocked"). It's a phrase
match on the reply, because Jev couldn't separate these cases on real screens.

## Agent Orchestra players

When a pane's agent holds an Agent Orchestra seat, the nudger reads that
member's files. The seat's `owner_pid` is the agent process in the pane.
- Mail that reached the member's local inbox after the pane went still means
  the session didn't hear its wake-up. The nudge then comes after 2 idle minutes
  instead of 10, even if the last message asks the user something, and says how
  many messages arrived. Mail older than the stop was already shown to the agent
  and doesn't count.
- **Interactive players** (`interactive: true`, toggled explicitly by the
  conductor via `agent-orchestra interactive MEMBER --on/--off`) and the
  **conductor** are treated as human-attended sessions: they are nudged normally
  even without open orchestra tasks, and a question for the user holds for two
  hours before a single `HELD` check.
- **Non-interactive players** (the default for players) have no human watching
  their pane. If Jev reads the last message on an idle non-interactive player as
  asking a person (`needs_human_p >= 0.5`), the nudger does **not** hold for two
  hours and does not wait for an open `assign` task: after the normal idle
  threshold it sends one redirect per chain telling the player to route
  questions, blockers, or authorization requests to its orchestra conductor via
  `ACT block` or `ACT ask` (or state plainly if it already mailed the conductor).
  Once that redirect has been sent in a chain, it does not fall through to
  generic continuation.
- A non-interactive player with no open task, no new mail, and no question for a
  person is idle by design and is not nudged. The conductor assigns work.
- A nudge to a player with open tasks names them.

## Commands

- `status [--json]`: mode, daemon and judge state, and the last 24 hours.
  For recorded outcomes, the two screen-change counts group the elapsed time
  from the nudge to the last observed screen-body change, below or at least
  120 seconds. A quick fix can fall in the shorter group and redraws can fall
  in the longer one. JSON retains the older aliases `replied_only` (shorter)
  and `resumed_work_after_nudge` (longer).
- `panes [--json]`: the agent panes it sees and what each screen shows.
- `log [-n 30] [--hours 24] [--json]`: recent decisions.
- `mode [dry-run|live]`: show or set the mode. It starts as `dry-run`, which
  logs what it would send and types nothing.
- `install` / `uninstall`: the launchd (macOS) or systemd `--user` (Linux)
  service. Run `install` again after a plugin update, because the service
  points at the plugin copy that installed it.
- `run --once`: one pass in the foreground, printing what it logged.

## Setup

1. The judge needs `TYPESAFE_API_KEY`. A service starts with a bare
   environment, so put `TYPESAFE_API_KEY=...` in `~/.config/agent-nudge/env`
   (mode 600). Never copy a key into a repository. Live mode refuses to type
   without the judge. Dry-run works without it.
2. Run `install`, then `status`.
3. After a day or so in dry-run, read `log`. If its choices look right and the
   user agrees, run `mode live`. Switching to live is the user's decision: ask,
   do not assume.

Native discovery reads AIQ’s private running descriptors under
`$AIQ_DATA_DIR/herdr` (default `$XDG_DATA_HOME/aiq/herdr` or
`~/.local/share/aiq/herdr`). If AIQ uses a custom data directory, set
`AIQ_DATA_DIR` in the daemon env file. Check `panes --json` for Herdr
terminals. A provider rollover starts a new idle interval. If a write may
have landed but cannot be confirmed, the log reports `unconfirmed` and
automatic delivery stops for that generation.

To opt out in Herdr, run `hc label <terminal> nudge=off` on the terminal’s
own core. Use `nudge=on` to opt back in. For tmux: `tmux set-option -p -t <pane> @nudge off`.

## Privacy

With the key set, the last ~40 lines of an idle agent's screen go to TypeSafe,
a third party, once per stop. The log in `~/.local/state/agent-nudge/`
(mode 600) keeps the screen tail of every nudge so the choices can be
reviewed.
