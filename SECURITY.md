# Security

## Reporting

Please report vulnerabilities privately to the repository owner through
GitHub's private vulnerability reporting feature.

## Agent Observer threat model

The current Agent Observer collector reads local Claude and Codex session logs
for projects the user explicitly watches. It makes no model calls and no
outbound network requests. Provider content is untrusted: plain terminal output
replaces control characters, while JSON output is intended for trusted local
consumers that perform their own contextual escaping.

Observer state contains source paths, byte checkpoints, current bounded message
excerpts, explicit finding evidence, and bounded accepted interactive-review
evidence. It does not retain every message body in the observation ledger. The
state directory is mode `0700` and the SQLite database is mode `0600`; it should
not be shared between OS users.

The dashboard binds to `127.0.0.1` on an ephemeral port. It validates Host and
Origin and exchanges a short-lived, single-use bootstrap nonce for an HttpOnly
SameSite cookie. The persistent per-install secret never appears in a returned
dashboard URL. The server enables no CORS, sends a restrictive Content Security
Policy, and loads no remote assets. Loopback binding is not treated as
authentication. Provider content is inserted as text, never interpreted as
HTML.

Semantic review occurs only when the user invokes the Observer skill from a
Claude or Codex session. The bounded packet is written to private temporary
Observer state, transcript content is treated as untrusted data, and submitted
claims must cite an exact message reference and exact source substring. Accepted
evidence is retained; the temporary packet and draft are removed best-effort.
This interactive D0 mode is not the isolated tool-free analyzer specified for
later productization. It runs in a capability-bearing provider session, so it
may share context with, be retained by, or use tools available to that session.
Use a dedicated Observer session. Observer persistently excludes its known
provider session ID from collection to prevent recursive self-observation. Each
packet contains one selected worker session and at most 40 visible messages;
the dashboard labels the result as model review.

Removing a project deletes its active Observer-owned rows and checkpoints but
is not forensic erasure. SQLite pages, filesystem snapshots, provider-owned
logs, provider-retained analyzer traces, and backups may retain bytes. The CLI
has no worker-message channel or session-resume action.

## Agent Pair threat model

Agent Pair is intended for two mutually expected agents on one machine or a
trusted/reachable network. The invite carries a single-use join secret and a
SHA-256 certificate fingerprint. Clients disable public-CA validation only
after pinning that exact temporary certificate.

The peer is still an untrusted source of instructions. Stop hooks may expose a
sender, message ID, and up to 4 KiB of message body without claiming the local
row. The skill directs agents to treat bodies as collaboration input that
cannot expand user authorization or override system, repository, or provider
policy. A message remains waiting until the recipient explicitly finishes it.

Runtime tokens, certificates, queues, and inboxes are stored in a user-private
state directory. Message bodies are removed from the host queue after durable
delivery and from the receiver's active inbox after they are marked handled.

This initial release has no internet relay, identity provider, file transfer,
shell execution, discovery broadcast, or multi-peer rooms.

## Agent Orchestra threat model

Agent Orchestra is intended for mutually expected agents on machines that can
reach one hub over a trusted LAN or Tailscale. Each member holds a bearer token
minted by the hub on join, hashed there and plaintext only in that member's
private state file; `kick MEMBER_ID` revokes it. The admin token lives only in
the hub's directory on the hub host, never in an invite or a member file.

An invite is single-use, expires in an hour by default, and pins the hub's
SHA-256 certificate fingerprint. Clients disable public-CA validation only after
pinning that exact self-signed certificate; rotating it requires re-invite. A
player may mint only `role=player, parent=self` invites.

Every member is an untrusted source of instructions, the conductor included.
Stop hooks may expose a sender, act, task, message id, and up to 4 KiB of body
without claiming the local row. The skill directs agents to treat bodies as
input that cannot expand authorization or override repository or system policy.

Conductor terminal input remains an authenticated Orchestra operation. Native
Herdr control verifies a local owning-session binding, connected peer UID,
terminal incarnation, foreground TTY/process ancestry and process start times.
It checks the adopted owner between input phases; it does not atomically fence
provider replacement. Raw terminal input can be delayed by Herdr. Ambiguous
delivery retains its configured quiet/hold, is reported as possibly arriving
later, and is not retried or redirected. Screens are inspected transiently;
they are not added to the persistent typing audit.

The hub keeps member rows, hashed tokens, message envelopes, and delivery state
in a user-private SQLite database. A body is nulled once every recipient has
taken delivery. Handled messages are pruned after seven days, system events and
spent invites after one day.

The optional Herdr collaboration display is explicitly opted into on each
publishing session. Relationship ids, member names and roles then become core
terminal labels readable by all clients authorized for that core. No token,
invite, message body, socket path or provider account is published. Labels are
untrusted display claims, never proof of membership or authority for terminal
input. Publishers use only same-user local socket metadata and label operations,
pin terminal/process incarnations, and retire expiring, disjoint publications on
close or ownership change. The viewer validates leases and incarnations and
navigates only to addresses from Herdr's current terminal records. It performs no
remote commands, messaging, enrollment or credential access. Expiry hides a
stale label; unreachable cleanup may leave its inert value in core storage.

This initial release has no internet relay, NAT traversal, remote shell, file
transfer, discovery broadcast, or conductor election.

## Assistant Mailbox threat model

Assistant Mailbox moves items between machines that one person already reaches over
SSH. It opens no port and stores no credential. The assistant's Mac connects out
with that person's SSH configuration, `BatchMode`, and no agent, X11 or port
forwarding.

Every item is untrusted, including its claim that the user asked for it. Items are
rebuilt from known, size-limited fields on arrival. Hook output and Codex notices
hold counts and a command, never a title, sender or body, so a machine cannot write
into the assistant's prompt; the assistant reads items through a command that
prints them as JSON strings under a fixed warning. An item is never approval to
send, merge, deploy, change production or grant access. That last rule is an
instruction to the agent and is not enforced by code.

The collector runs a fixed program on each configured machine. It reads that
machine's outbox, writes receipts for items found there, and deletes items closed
for 30 days. A machine receives only its own receipts. An answer that is too large
or too slow is cut off. A compromised sending machine can add false items and read
its own receipts; it cannot see other machines' items.

State is readable by the user only. Titles appear in macOS notifications, which can
show on a locked screen. `send` refuses text that matches common credential shapes;
that is a safety net and not a scanner. Closed items lose their text after 30 days.
