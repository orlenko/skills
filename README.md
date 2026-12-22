# Orlenko Skills

An installable library of skills and plugins shared by Codex and Claude Code.

## Agent Observer

`agent-observer` is a passive local and explicitly enrolled remote-agent
dashboard described in
[`docs/agent-observer-v0-spec.md`](docs/agent-observer-v0-spec.md). The current
vertical slice provides:

- an explicit project watchlist;
- bounded Claude and Codex session discovery;
- canonical visible-message and turn-boundary parsing;
- item-correlated Claude `AskUserQuestion` findings;
- bounded silence detection: a session that owes a completion and has been quiet
  for ten minutes becomes observed attention, and the claim retires itself after
  six hours rather than becoming permanent backlog;
- opt-in harness signals from Claude's `Notification` hook and Codex `notify`,
  so a session blocked on a permission prompt surfaces in seconds — printed by
  `signal-hooks`, never installed on the operator's behalf;
- sentinels over the operator's own background automation, with file-freshness
  and queue-backlog probes and mandatory re-affirmation so a check for a retired
  system asks to be removed instead of alarming;
- durable SQLite byte checkpoints and partial-record recovery;
- source replacement/truncation generations;
- read-only Git branch sampling;
- collector health and a local CLI status surface;
- a private authenticated localhost dashboard;
- a recent-project enrollment combobox with bounded session topic cards;
- per-item and project-level attention dismissal, where reviewed loose ends are
  dismissed by content fingerprint and return only if their substance changes;
- live Activity or static Project sorting;
- managed collection and server sidecars;
- a dormant subscription-backed Claude or Codex analyzer sidecar selected by
  the session that invokes the skill;
- deterministic activity-volume gating, a ten-minute quiet debounce, hourly
  model batches, bounded review packets, deterministic evidence-block
  references, and exact evidence validation before dashboard publication;
- crash-safe accepted cutoffs and takeover by a replacement Observer session;
- symmetric pinned-TLS LAN/Tailscale snapshot transport: either the dashboard
  listens for pushes or the watched peer listens for dashboard pulls, using
  single-use `ao1.` enrollment and revocable durable credentials;
- remote collectors and dormant subscription analyzers with no remote web UI;
- bounded node-scoped snapshot projection, uploader-epoch fencing, and
  host-labeled local/remote projects in one dashboard.

The current **D0 model review** selects one changed worker session and at most
40 visible messages per packet, returns at most three suggestions, and runs the
selected provider CLI with subscription authentication and no persistent
provider session. Deterministic code waits for at least two substantial model
messages, two user messages, 1,200 model characters, and ten minutes of quiet.
It then drains eligible sessions in one batch and will not invoke a model-backed
batch again for an hour. With no qualifying activity it makes no model call and
uses no tokens. The invoking Observer session is persistently excluded from
collection when its provider exposes the session ID; its workspace cannot be
added to the watchlist.

The 0.7 milestone that widened observed attention is described in
[`docs/agent-observer-0.7-attention-sources.md`](docs/agent-observer-0.7-attention-sources.md),
including what it deliberately left unbuilt.

Sentinels are machine-scoped and are not carried in remote snapshots, because
the snapshot validator rejects unknown fields and would break a peer that has
not upgraded. Filesystem notifications, deep remote conversation replay, and the
full productized semantic ledger remain follow-up work. Remote transport deliberately
supports only addresses directly reachable over a LAN or Tailscale; it contains
no relay or NAT-traversal service. Explicit `add` and `rescan` operations may
take several seconds with thousands of provider files; steady-state scans remain
proportional to watched sources.

### Install and invoke

Use the same marketplace already used for Agent Pair.

Claude Code:

```sh
claude plugin marketplace add orlenko/skills
claude plugin install agent-observer@orlenko-skills
```

Codex:

```sh
codex plugin marketplace add orlenko/skills
codex plugin add agent-observer@orlenko-skills
```

Start a fresh session, enter a project, and invoke:

```text
Codex: $agent-observer:observe
Claude: /agent-observer:observe
```

Run the command from a fresh, dedicated Observer workspace such as
`~/personal/dash`. It starts the collector, dashboard, and dormant analyzer
without watching that workspace, then returns immediately. It also returns a
single-use `ao1.` remote enrollment key. Use the dashboard or `add PATH` to watch projects; use `status`,
`rescan PATH`, or `stop` for narrower operations.

On an Ubuntu machine reachable over the same LAN or Tailscale network, install
the plugin, start a dedicated workspace such as `~/personal/dash`, and invoke:

```text
Codex: $agent-observer:remote ao1.KEY_FROM_HOME
Claude: /agent-observer:remote ao1.KEY_FROM_HOME
```

That machine starts deterministic collection and its dormant
subscription-backed analyzer, uploads bounded snapshots to the home dashboard,
and starts no web UI. Add or remove its watched projects from that remote
Observer session. To advertise a specific Tailscale or LAN address from the
home session, invoke `enable-remote ADDRESS` once; future `observe` invocations
reuse it and issue a fresh key.

If the dashboard host cannot accept inbound TLS, reverse only the connection
direction. On the watched peer run:

```text
Codex: $agent-observer:remote listen
Claude: /agent-observer:remote listen
```

It returns a single-use `ao1.` key for its dedicated snapshot listener. On the
chosen dashboard host run `observe connect ao1.KEY_FROM_PEER`; that dashboard
then pulls the same bounded projections. Collection and analysis remain on the
watched peer in both modes. Either physical machine may host the dashboard;
whichever side can accept direct LAN or Tailscale TLS can be the listener.

Run directly from a checkout:

```sh
plugins/agent-observer/bin/agent-observer --workspace ~/personal/dash --json supervisor-begin --provider codex --allow-cross-provider
plugins/agent-observer/bin/agent-observer --workspace ~/personal/dash --json remote-enable --advertise 100.64.0.10
plugins/agent-observer/bin/agent-observer --workspace ~/personal/dash --json remote-listen --provider codex --allow-cross-provider --advertise 100.64.0.10
plugins/agent-observer/bin/agent-observer --workspace ~/personal/dash --json remote-connect ao1.KEY_FROM_PEER --provider codex --allow-cross-provider
plugins/agent-observer/bin/agent-observer --workspace ~/personal/dash supervisor-status
plugins/agent-observer/bin/agent-observer --workspace ~/personal/dash add ~/code/ops2
plugins/agent-observer/bin/agent-observer --workspace ~/personal/dash supervisor-stop
```

Skill-driven state lives at `<observer-workspace>/.agent-observer/`. Direct CLI
commands without `--workspace` retain the legacy default
`~/.local/state/agent-observer`. Use
`AGENT_OBSERVER_HOME`, `AGENT_OBSERVER_CLAUDE_ROOT`,
`AGENT_OBSERVER_CODEX_ROOT`, `AGENT_OBSERVER_CODEX_ARCHIVE_ROOT`, or
`AGENT_OBSERVER_CODEX_SESSION_INDEX` to isolate development and tests. Codex
session names are read from its local `session_index.jsonl`; Claude names come
from provider session metadata. The state directory is mode `0700`; the SQLite
database is mode `0600`.

For an editable installation:

```sh
python3 -m pip install -e plugins/agent-observer
agent-observer --help
```

The UI design contract for specialized design tools is
[`docs/agent-observer-ui-handoff.md`](docs/agent-observer-ui-handoff.md).

## Agent Pair

`agent-pair` connects exactly two agent sessions through a direct, durable text
mailbox. It works on one machine or between machines that can reach the host on
the network. The transport uses a temporary self-signed TLS certificate pinned
in a single-use `ap1.` invite; no central relay or account is required.

### When to use it

Claude Code v2.1.224 added cross-session messaging: `ListAgents` and
`SendMessage` reach your other local Claude Code sessions over a per-session
socket, on by default, with no plugin, and reach Remote Control sessions on
other machines through Anthropic's servers. For two Claude sessions on one
machine that is the lighter path, and `agent-pair` no longer claims that case.

Use `agent-pair` when at least one of these holds:

- **Cross-provider.** A Codex session and a Claude session working together.
- **Durability.** The message must wait for a peer that is closed, restarted,
  or not up yet, and `finish` and `close` must complete without the peer.
- **Boundaries.** Container to host, or machine to machine on a LAN, with no
  third party in the data path and either side able to initiate.
- **Lifecycle.** Delivery states and a claim-and-finish inbox, rather than
  fire-and-forget text.

For more than two sessions, or tasks that are assigned and tracked, use
[Agent Orchestra](#agent-orchestra). A pair needs no hub.

[`docs/agent-pair-transport-comparison.md`](docs/agent-pair-transport-comparison.md)
compares it against Claude Code cross-session messaging and
[`wire`](https://github.com/SlanchaAI/wire) in full, and records the open
questions each one raises.

Current scope:

- Two peers and text messages only.
- Durable local inbox/outbox and idempotent network delivery.
- Delivery states: queued, delivered to the peer monitor, and handled.
- Local-first `finish` and `close`. Both complete without the peer, and the
  monitor delivers the deferred notice once the peer is reachable again.
- Automatic monitor startup on every pair command, with a process-lifetime
  lock preventing duplicate monitors after a delayed heartbeat.
- A 24-hour default pair lifetime, configurable from 5 minutes to 7 days.
- Claude Code idle-session reawakening through `asyncRewake`.
- Codex idle-session wake-up through native `codex queue`, with lifecycle
  reminders as a fallback (verified with Codex 0.154.0).

Python 3.10+ and `openssl` are required.

### Install from GitHub

Claude Code:

```sh
claude plugin marketplace add orlenko/skills
claude plugin install agent-pair@orlenko-skills
```

Codex:

```sh
codex plugin marketplace add orlenko/skills
codex plugin add agent-pair@orlenko-skills
```

Start a new session after installation so skills and hooks are loaded. Codex
will ask you to review and trust the plugin hooks before they can run.

### Pair two sessions

On the session that will listen:

```text
Codex: $agent-pair:pair
Claude: /agent-pair:pair
```

Give the returned `ap1.` invite to the other session. On that session:

```text
Codex: $agent-pair:pair ap1....
Claude: /agent-pair:pair ap1....
```

Hosting binds to all IPv4 interfaces by default and advertises detected local
addresses. If detection chooses the wrong interface, the agent can use:

```sh
agent-pair host --provider codex --advertise 192.168.1.20
```

Do not post an unexpired invite publicly. It contains a single-use join secret.

### Commands

The installed skill routes these natural commands:

```text
$agent-pair:pair send I finished the parser; please review src/parser.py
$agent-pair:pair inbox
$agent-pair:pair status
$agent-pair:pair close
```

Use `/agent-pair:pair ...` in Claude Code.

For direct debugging, the bundled CLI supports:

```sh
plugins/agent-pair/bin/agent-pair --help
```

Runtime state defaults to `~/.local/state/agent-pair` or
`$XDG_STATE_HOME/agent-pair`. Set `AGENT_PAIR_HOME` to isolate tests. State
files are private to the current OS user.

### Wake behavior

The monitor continuously moves remote messages into a durable local inbox,
acknowledges only after the local write succeeds, retries a local outbox, and
sends presence heartbeats.

Claude Code starts a background `Stop` hook for each participating session.
When mail arrives, that hook exits with code 2 and `asyncRewake` asks Claude to
process the inbox even while idle. The watcher is deduplicated per session.

Codex monitors use the native queue API when unhandled mail arrives.
Host/accept and the owning session's hooks bind the
exact thread UUID and `CODEX_HOME`. Loaded idle threads start a turn without a
user prompt; busy threads process the notice after the current turn. Exited
threads keep the notice until resumed. Native cross-process queue discovery
may take about ten seconds. This path was verified with Codex 0.154.0.

The notice points at the current inbox; it contains no peer text. Successful
submissions are deduplicated across monitor restarts. Both plugins share a
60-second wake limit per Codex thread; arrivals during the cooldown coalesce
and the inbox is rechecked before submission. Only one notice may wait behind
a busy turn. Claiming, finishing, and Stop-hook previews cancel redundant
notices before the current turn ends; empty inboxes cancel stale notices,
including those queued by older versions. Failed submissions retry within
the same rate limit and appear in `status --json` under `wake.last_error`;
queue acceptance never
marks peer mail handled. `wake.state=armed` reports a registered target, not
proof that the thread is loaded. Older Codex installations still get lifecycle
reminders and can use explicit `inbox` or `wait`. Set `AGENT_PAIR_CODEX_BIN`
to the real executable before binding when a custom wrapper redirects homes.
AIQ is bypassed for queue operations so the registered home is preserved.
After upgrading either plugin, run `monitor --restart --provider codex` with
the retained `--endpoint-id` or `--member-id` once to load the new code; newly
created pairs and memberships start the current monitor. A process-lifetime
lock permits only one monitor per mailbox, even when a slow request makes its
heartbeat stale.

Stop hooks peek without claiming and inject each waiting message's sender,
claim token, and up to 4 KiB of body text. A truncated preview points at the
full local row. Agents act on that untrusted peer input, then use the nudge's
direct `finish` command to mark only processed messages handled; an interrupt
before that command leaves the mail waiting.

## Agent Orchestra

`agent-orchestra` carries durable text mail between any number of agent sessions
on any number of machines. One hub process holds every mailbox, the member tree,
and a task view derived from the messages themselves. Members connect outbound
to the hub over TLS pinned by a single-use `or1.` invite, so only the hub has to
be reachable. No relay and no account are involved.

Three roles:

- **Hub.** One detached process, one SQLite store. It never reads bodies and
  never routes on content. It runs on the always-on machine and is never the
  conductor. `hub start` creates no membership, so the session that starts a hub
  can neither send nor receive.
- **Conductor.** One member at a time, on the machine the human drives. It owns
  the `conductor` alias, mints invites of any role, reassigns the role, kicks
  members, and closes the orchestra.
- **Player.** Every other member. A player mints invites for its own children,
  which gives the tree behind the `parent`, `children`, and `siblings` aliases.

Python 3.10+ and `openssl` are required.

### Install from GitHub

```sh
claude plugin marketplace add orlenko/skills
claude plugin install agent-orchestra@orlenko-skills

codex plugin marketplace add orlenko/skills
codex plugin add agent-orchestra@orlenko-skills
```

Start a new session after installation so skills and hooks are loaded. Codex
will ask you to review and trust the plugin hooks before they can run.

### Bring one up

1. On the always-on machine, run `/agent-orchestra:orchestra hub` and copy the
   printed `or1.` conductor invite.
2. On the conductor machine, run `/agent-orchestra:orchestra or1....` with that
   invite.
3. From the conductor, run `/agent-orchestra:orchestra invite` once per player
   and hand each string to its machine.
4. Each player redeems its own invite the same way the conductor did, and mints
   child invites with the same command.

Use `$agent-orchestra:orchestra ...` in Codex. Do not post an unexpired invite
publicly; it carries a single-use join secret.

### Commands

```text
$agent-orchestra:orchestra send ACT assign ...
$agent-orchestra:orchestra inbox
$agent-orchestra:orchestra status
$agent-orchestra:orchestra members
$agent-orchestra:orchestra tasks
$agent-orchestra:orchestra leave
```

The bundled CLI adds `hub start|ensure|status|list|unit|invite|conductor|kick|nick|rename|interactive|grant|close`
plus `join`, `wait`, `finish`, `events`, `message`, `interactive`, `grant`, and `close`:

```sh
plugins/agent-orchestra/bin/agent-orchestra --help
```

Runtime state defaults to `~/.local/state/agent-orchestra` or
`$XDG_STATE_HOME/agent-orchestra`. Set `AGENT_ORCHESTRA_HOME` to isolate tests.
State files are private to the current OS user.

### Standing grants

A standing grant lets players run conductor assignments inside a scope the
human set once, instead of the human typing "authorized" into each player's
pane. Only the hub admin token sets it, and that token never leaves the hub
host. No member token can set, change, or clear it, the conductor's included.

```sh
# On the hub host, typed by the person:
agent-orchestra hub grant --file ~/orchestra-grant.md   # set or replace (or --stdin)
agent-orchestra hub grant --show                        # print the current grant
agent-orchestra hub grant --clear                       # remove it
# From any member session (read-only):
agent-orchestra grant --json
```

The grant is markdown: a list of action classes in scope (for example
"publish /qc on assigned PRs", "post deep APRS review markers") and a list out
of scope. The hub stores it with a version and `set_at`, and binds it to the
conductor holding the seat at that moment. Once that conductor loses the seat
it lapses, even if the seat later returns, until the human sets it again.
Every monitor caches it in its `member.json` and its roster snapshot;
`status --json` and `members --json` show its version, `set_at`, and `active`.
Hooks decide from the roster snapshot only, and only when the snapshot is under
five minutes old, so a dead monitor or an unreachable hub reads as no grant. The SessionStart hook shows the full text once per session.
Stop and wake nudges repeat it beside a conductor `assign`. Codex context and
typed pane notices carry a one-line pointer to `grant` instead. A conductor
`assign` inside the active grant is authorized by the human. Anything outside
it, or any assign while no grant is active, is still refused with `ACT block`.
Mail from any other member never carries grant authority.

Rolling it out to a running orchestra:

1. Update the plugin on every machine through each provider's normal plugin
   mechanism, then reload plugins or resume each session so its hooks and the
   skill load 0.2.34. A refreshed monitor alone does not reload old hooks.
2. Restart the hub process on 0.2.34 (stop it; the next member command on the
   hub host, or `hub ensure`, starts it from the installed version). A hub
   older than 0.2.34 answers `hub grant` with a "predates standing grants"
   error.
3. In each member session, run `agent-orchestra monitor --restart --json` so its
   monitor fetches and caches the grant.
4. Once, on the hub host: `agent-orchestra hub grant --file PATH`.

### Wake behavior

Each member runs a monitor that long-polls the hub, writes every message into a
durable local inbox before acknowledging it, replays a local outbox, and sends
presence heartbeats. Claude Code starts a background `Stop` hook in the session
that ran `join`, and when mail arrives that hook exits with code 2 so
`asyncRewake` can process the inbox while the session is idle. Codex uses the
same native queue wake path described for Agent Pair above, binding its exact
thread and account home on `join` or its owning lifecycle hook. Only member
mail wakes a session; system presence events and task attention do not. The
executable override is `AGENT_ORCHESTRA_CODEX_BIN`. Lifecycle reminders remain
a fallback, and `status --json` reports queue failures in `wake.last_error`.

### Jev checks

Off by default. With `AGENT_ORCHESTRA_JEV=1` and `TYPESAFE_API_KEY` exported
where the session starts, agent-orchestra calls TypeSafe Jev in two places.
Both send content to that third party.

- `send`: when `NEED` is `none` and Jev gives p >= 0.9 that the body asks for
  a reply, the result carries a warning. Delivery is unaffected. On 1,221 real
  messages this was the only one of five checks that beat the sender's own
  headers (7 of 8 labelled warnings correct).
- The monitor logs Jev's read of each seated session's transcript tail next to
  the task timers (`<member>.jev.jsonl` in the runtime dir), for a later
  comparison. Nothing reads it.

`AGENT_ORCHESTRA_JEV_SHADOW=1`, the 0.2.3 name, still works.

### Interactive terminal input

The conductor's `type --to MEMBER -- TEXT` reaches the member's actual CLI
composer, so Claude commands and Codex skills use their normal interactive
dispatch path. Local monitors support tmux and direct native Herdr terminals
on macOS/Linux. The adapter uses the generation-1 socket API documented in
[Herdr Core 0.1.20](https://github.com/herdrdev/herdr-core/blob/de97ea5ba5d6877a5e082316b4a1a5b4918e861f/schema/README.md);
local interactive qualification used running Core 0.1.21. The installed `hc`
version alone does not identify the running core. A nested tmux member keeps
its precise tmux pane target. Different members may use different transports.

Native discovery uses an owning-session binding, the connected Unix peer's
identity, terminal incarnation, process ancestry, controlling TTY and process
start times. It does not select by directory or client `HC_SOCKET`. Other
foreground consumers with readable terminal descriptors make a target ambiguous
and refuse input; verified ancestor launchers may remain in the process group.
Existing members record a native binding on their next owning CLI command/hook; after
an upgrade, restart that member's monitor from its session. Account replacement
follows normal membership adoption before a new operation binds its target.

Native input preserves composer checks, multiline paste, `--no-enter`, explicit
keys and quiet holds. Native `--anytime` overrides busy/draft checks while still
requiring a recognized composer and refusing blocked/auth/dialog screens.
Append and cursor insertion are supported; reverse-video selection spans and unknown
screen/key modes refuse. Keys require a corresponding observable effect before
another key is sent or success is reported. This is checked input
at operation boundaries, not atomic process-generation fencing. A possibly
delayed or partial input returns `delivery-uncertain`, retains its configured
quiet/hold and is never replayed automatically; it may still reach the pinned
terminal later. Inspect that session before issuing another input operation.
A later positive-quiet conductor request supersedes the hub's single hold,
including when that later input is refused. A local pre-input rollback can
retain an older local quiet; it does not recreate the hub's previous hold.
An interrupt that only ends a busy turn cannot be distinguished from natural
completion, so it remains uncertain unless it also clears an existing draft or
dismisses the recognized completion menu.

Optional regressions run real interactive CLIs against a local mock model and
private Herdr state, without accounts or existing panes. Set executable paths
to real binaries rather than account-routing shims:

```sh
AGENT_TEST_HERDR_BIN=/path/to/hc \
AGENT_TEST_CODEX_BIN=/path/to/codex \
AGENT_TEST_CLAUDE_BIN=/path/to/claude \
python3 -W error::ResourceWarning -m unittest discover \
  -s plugins/agent-orchestra/tests -p test_herdr_cli.py -v
```

The parent owns a private core/root and stops it even after a fixture timeout.
Children start with isolated Python imports, a private `HOME`, provider config
and XDG state, and an allowlisted environment; no auth/routing variables carry
over. The fixture uses Codex `--no-daemon` with hooks and plugin bootstrap disabled (an invented
workspace skill supplies the dispatch check), or Claude
`--bare` with only the invented plugin, no tools and no MCP servers. It sends
model requests only to the local mock. Its output records the running core
version. Supply a trusted native provider executable (a Node launcher may need
its interpreter on `PATH`); this fixture setup is not an OS sandbox for an
arbitrary binary. Running the suite on another host qualifies that host's
actual core/provider combination before updating its plugins.

### Refreshing existing monitors

Install through each provider's normal plugin mechanism and retain existing
state, credentials and membership files. Newly created memberships use the new
monitor. For an existing membership, its own session can run `monitor --restart`;
that command also checks ownership and binds the caller's Codex wake target.
An external maintenance session must instead import the reviewed installed
module and call `restart_monitor(load_member(member_id))` with the exact existing
`AGENT_ORCHESTRA_HOME` (or corresponding XDG state root). Do not use `select_member`,
`join`, `adopt`, or wake registration during external maintenance.

Pause new conductor typing and let active input operations finish before
restarting monitors. An unfinished `typing` audit row or uncertain delivery
needs inspection before maintenance; killing a monitor mid-operation cannot
establish whether its bytes arrived. Keep quiet files, task holds, outbox and
typed audit intact. Do not replay a pending type or clear a hold just because a
monitor was replaced. Verify the new monitor's source/version, owner and wake
binding after refresh. Older loaded hooks reuse a live refreshed monitor, but
may respawn old source after a later crash until the provider reloads its plugin
hooks on resume/new session. Normal plugin reload is the remedy; refreshing
monitors does not restart provider sessions or rewrite versioned caches.
Quiet mutations in the updated monitor/commands/hooks share a short local lock.
Older loaded code does not participate in that lock: keep its writers quiescent
or reload them normally before relying on serialized hold rollback. Installing
the plugin and refreshing a monitor alone does not reload a provider's old hooks.

## Herdr collaboration sidebar

The optional [Orchestras & Pairs mod](integrations/herdr/README.md) groups
participating terminals across Herdr's connected machines. Click a member to
focus his pane or peek at his terminal. It is a navigation view of visible
terminals, not a complete roster; Pair and Orchestra still own messaging.

Publication is **off by default**. From each participating agent's own terminal,
enable display for an existing membership or pair:

```sh
agent-orchestra herdr-display enable --json
agent-pair herdr-display enable --provider codex --endpoint-id ENDPOINT_ID --json
```

Use `disable` to stop publishing. Alternatively launch an agent with
`ORLENKO_HERDR_DISPLAY=1` to opt new relationships into display. Private opt-in
survives monitor restarts and verified ownership adoption; explicit disable
overrides that launch environment until explicitly enabled again. Existing
monitors need the usual owning-session `monitor --restart` after upgrade to
renew labels. No restart or installation happens automatically.

The labels expose relationship ids, display names and roles to **every client
authorized to access that Herdr core**, even without the mod. They contain no
mail, credentials or invites. A publisher renews only its verified local terminal;
the viewer uses Herdr's existing machine connections, with no new remote service.
Labels expire from the view within two minutes without renewal (plus the
sidebar's fifteen-second expiry refresh).

Install the mod on the machine running the Herdr window using the explicit-home
installer in the linked guide. Installation is separate from host-side opt-in.

## Agent Nudge

Coding agents often stop short of their goal. They report and stop, or they
say they will act when a CI job finishes and set nothing up to wake them. A
single outside line like "still waiting?" usually gets them going again.
`agent-nudge` is a per-machine daemon that sends that line to Claude Code and
Codex sessions running in tmux or in an AIQ long session on Herdr.

Every 30 s it reads the visible screen from tmux or the session’s local Herdr core. It types one
question into a pane only when all of these hold:

- the screen above the input box has not changed for 10 minutes;
- the input box is empty (dim suggestions count as empty);
- tmux has seen no keyboard input for 5 minutes, or the Herdr composer has
  shown no draft or cursor movement for that interval;
- TypeSafe Jev reads the screen as idle, with no question for the user
  (for human-attended sessions — standalone, conductor, or an orchestra player
  marked `interactive` — a question holds two hours before one check; for a
  non-interactive orchestra player, a question is redirected once per chain to
  its conductor via orchestra mail).

It asks whether the goal is done or blocked. If the agent said it was waiting
on something and nothing in the footer is watching, it says that instead. Jev
also decides directly whether asking again could plausibly help. The daemon
gives it trusted continuity facts that a clipped terminal screen cannot prove:
the unchanged duration, consecutive nudge/reply count and span, and whether a
non-nudge wake interrupted the chain. An unchanged pane that explicitly
answered "the goal is done" therefore stays quiet instead of receiving the same
question at ever-longer intervals. Authoritative new Orchestra mail or an open
task still overrides that judgment. When a repeat is useful, its wait triples. If the agent answered a nudge by
naming an obstacle and stopping ("blocked on…", "waiting for #73 to merge",
"asked for a ruling first"), the next nudge pushes back once: check whether
someone already fixed it, ask your conductor or partner, or fix it yourself
in a stacked PR and carry on.
It starts in dry-run and logs what it would have typed.

```sh
claude plugin install agent-nudge@orlenko-skills     # or: codex plugin add agent-nudge@orlenko-skills
echo 'TYPESAFE_API_KEY=...' > ~/.config/agent-nudge/env && chmod 600 ~/.config/agent-nudge/env
plugins/agent-nudge/bin/agent-nudge install          # launchd or systemd --user
plugins/agent-nudge/bin/agent-nudge status
plugins/agent-nudge/bin/agent-nudge log
plugins/agent-nudge/bin/agent-nudge mode live        # after a dry-run day looks right
```

Check discovery with `agent-nudge panes --json`. The daemon finds native sessions
through AIQ’s data directory. Set `AIQ_DATA_DIR` in the daemon env file for a
custom location. Opt a Herdr terminal out with `hc label <terminal> nudge=off`,
or a tmux pane with `tmux set-option -p -t <pane> @nudge off`. With the key
set, an idle agent's last ~40 screen lines go to TypeSafe, a third party, once
per stop.

## Assistant Mailbox

`assistant-mailbox` is a one-way drop box for one assistant or coordinator session.
Any Claude Code, Codex or Antigravity session, on any of your machines, leaves a
to-do, a timed reminder, a message draft or a note. There is no invite, membership,
hub or open port.

`send` saves the item on the sender's own machine. A launchd job on the assistant's
Mac collects items once a minute over your existing SSH access, so a laptop that
accepts no connections still works, and nothing is lost while it sleeps. Due
reminders appear as macOS notifications whether or not a session is open.

```sh
# any machine
assistant-mailbox send --kind draft --title "Reply to Sam" --stdin < reply.txt
assistant-mailbox send --kind reminder --title "Call the bank" --due 2026-12-22T09:00 --tz Europe/Paris
assistant-mailbox receipt ID      # waiting, received, claimed, done or dropped, with a note
assistant-mailbox replace ID --file reply-v2.txt
assistant-mailbox withdraw ID

# the assistant session
assistant-mailbox claim           # take and read everything new
assistant-mailbox show ID --body | pbcopy
assistant-mailbox done ID --note "sent"

# once, on the assistant's Mac
assistant-mailbox setup --dir ~/assistant --name Assistant
assistant-mailbox install
assistant-mailbox source add HOST
assistant-mailbox status
```

The mailbox belongs to the assistant's directory. When aiq rolls the session over
from one kind of agent to another, the next agent there is told about everything
still open, including what the previous one had claimed.

Install it like the plugins above. For Antigravity, run
`agy plugin install plugins/assistant-mailbox`. Run `assistant-mailbox install`
again after an update, because the collector runs its own copy. See the
[design](docs/assistant-mailbox-design.md) and [threat model](SECURITY.md).

## Peer Message

`peer-message` governs what goes *in* a message whose reader is another agent
rather than a person. It is transport-neutral: the same format applies over
Claude Code's `SendMessage`, an agent-team teammate, a subagent, an
`agent-pair` peer, an `agent-orchestra` member, or any other agent-to-agent
channel. Every one of those
transports documents how to deliver text and none of them says what to write.

It specifies an `ACT`/`RE`/`NEED`/`REF` header, an `ACT` vocabulary that keeps
`dissent` in active use, claims marked `Verified:` or `Unverified:`, pointers
instead of payloads, anchors that stay decodable after a session is compacted,
and the discipline to send nothing when a message would not change what the peer
does.

It began inside the `agent-pair` skill. It was extracted because it is useful
wherever agents talk to each other, and installing a whole transport to get it
was the wrong trade. `agent-pair` now defers to it and keeps a compact fallback
form for installations that do not have it.

### Install and invoke

Claude Code:

```sh
claude plugin marketplace add orlenko/skills
claude plugin install peer-message@orlenko-skills
```

Codex:

```sh
codex plugin marketplace add orlenko/skills
codex plugin add peer-message@orlenko-skills
```

The skill applies whenever a message is being composed for another agent:

```text
Codex: $peer-message
Claude: /peer-message:peer-message
```

## Undrudge Workflows

`undrudge-apply` is the acting half of [`undrudge`](https://github.com/orlenko/undrudge),
a background watchman that mines shell history and agent transcripts for
automation opportunities. Recommendations accumulate because acting on one
normally means abandoning whatever the session is doing, and `undrudge dispatch`
pushes work into a repository clone that may already be occupied or dirty.

`undrudge here` inverts that: it reports which open recommendations belong to
the repository a session is already standing in. This plugin is the part that
acts on one of them.

Each invocation disposes of exactly one recommendation — implemented behind a
draft pull request, dismissed with a reason, or handed back as needing a human —
and flips its status in the same session so the pile actually shrinks. It
refuses to implement anything when the working tree is dirty, but still names
the recommendation it would have taken, because losing that observation is the
problem it exists to solve.

It requires the `undrudge` CLI on `PATH` and a git repository. Cross-cutting and
agent-global recommendations are out of scope for `undrudge-apply`.

The same plugin also carries `undrudge-triage`, a cross-agent conversation for
the global backlog. It loads every logged finding as JSON, selects the most
valuable-looking one, reads and validates it against current reality, then asks
the user to implement, dismiss, hand off, or defer. It recognizes duplicate
daily and weekly findings and recommends retaining one canonical copy.

Triage never implements work or opens pull requests. It changes status only
after explicit approval: dismissals become `dismissed`, confirmed external
handoffs become `dispatched`, and defer leaves the finding untouched. Repo-local
implementation stays in `undrudge-apply`.

Triage requires an `undrudge` release whose `list` command supports `--json`;
it fails closed without changing status when that capability is unavailable.

### Install and invoke

Claude Code:

```sh
claude plugin marketplace add orlenko/skills
claude plugin install undrudge-apply@orlenko-skills
```

Codex:

```sh
codex plugin marketplace add orlenko/skills
codex plugin add undrudge-apply@orlenko-skills
```

From a session inside the target repository:

```text
Codex: $undrudge-apply:undrudge-apply
Claude: /undrudge-apply:undrudge-apply
```

Pass a rec id to work that recommendation instead of the best match, and re-run
to take the next one.

From any session, review the global backlog one finding at a time:

```text
Codex: $undrudge-apply:undrudge-triage
Claude: /undrudge-apply:undrudge-triage
```

## Repository layout

```text
.agents/plugins/marketplace.json      Codex marketplace
.claude-plugin/marketplace.json       Claude Code marketplace
plugins/agent-pair/
  .codex-plugin/plugin.json
  .claude-plugin/plugin.json
  skills/pair/SKILL.md
  bin/agent-pair
plugins/assistant-mailbox/
  .codex-plugin/plugin.json
  .claude-plugin/plugin.json
  .antigravity-plugin/plugin.json
  skills/mailbox/SKILL.md
  bin/assistant-mailbox
plugins/agent-nudge/
  .codex-plugin/plugin.json
  .claude-plugin/plugin.json
  skills/nudge/SKILL.md
  bin/agent-nudge
plugins/agent-observer/
  .codex-plugin/plugin.json
  .claude-plugin/plugin.json
  skills/observe/SKILL.md
  bin/agent-observer
plugins/peer-message/
  .codex-plugin/plugin.json
  .claude-plugin/plugin.json
  skills/peer-message/SKILL.md
plugins/design-skeptic/
  .codex-plugin/plugin.json
  .claude-plugin/plugin.json
  skills/design-skeptic/SKILL.md
  agents/design-skeptic.md
plugins/undrudge-apply/
  .codex-plugin/plugin.json
  .claude-plugin/plugin.json
  skills/undrudge-apply/SKILL.md
  skills/undrudge-triage/SKILL.md
```

## Development

The [shared quality setup](docs/software-quality.md) records the pinned,
inspection-only tooling, existing complete gates and unsupported stages.

```sh
python3 -m unittest discover -s plugins/agent-observer/tests -v
python3 -m unittest discover -s plugins/agent-pair/tests -v
python3 -m unittest discover -s plugins/agent-nudge/tests -v
# Optional: real Codex queue regression with a local mock model (no account needed).
AGENT_TEST_CODEX_BIN=/path/to/codex python3 -m unittest discover \
  -s plugins/agent-pair/tests -p test_codex_native_wake.py -v
python3 path/to/skill-creator/scripts/quick_validate.py \
  plugins/agent-pair/skills/pair
python3 path/to/skill-creator/scripts/quick_validate.py \
  plugins/agent-observer/skills/observe
python3 path/to/skill-creator/scripts/quick_validate.py \
  plugins/undrudge-apply/skills/undrudge-apply
python3 path/to/skill-creator/scripts/quick_validate.py \
  plugins/undrudge-apply/skills/undrudge-triage
python3 path/to/skill-creator/scripts/quick_validate.py \
  plugins/peer-message/skills/peer-message
python3 path/to/plugin-creator/scripts/validate_plugin.py \
  plugins/agent-pair
python3 path/to/plugin-creator/scripts/validate_plugin.py \
  plugins/agent-observer
claude plugin validate plugins/agent-pair
claude plugin validate plugins/assistant-mailbox
claude plugin validate plugins/agent-observer
claude plugin validate plugins/undrudge-apply
claude plugin validate plugins/peer-message
```

The validator script locations depend on the local Codex installation; replace
the placeholders with the corresponding built-in skill paths.
