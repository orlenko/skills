# Agent Pair and the other agent-to-agent transports

`agent-pair` was written before two other ways of moving text between agent
sessions were on our radar: [`wire`](https://github.com/SlanchaAI/wire), and
Claude Code's own cross-session messaging. This note records how they compare,
what each one takes off `agent-pair`'s plate, and what `agent-pair` is now for.

The short version: the transport layer is squeezed from both sides, while the
layer that says *what to put in a message* is uncontested by either. That is why
the message protocol moved out into the
[`peer-message`](../plugins/peer-message) plugin, and why `agent-pair` now
leads with the cases the other two cannot serve.

## Claude Code cross-session messaging

Shipped in Claude Code v2.1.224 and on by default. Two native tools:
`ListAgents` to discover reachable sessions and `SendMessage` to deliver text to
one by name. Same-machine delivery runs over a per-session socket and never
reaches Anthropic servers. The socket is exported to hooks as
`CLAUDE_CODE_MESSAGING_SOCKET` and shown in `/status` as `Peer address`. The
facts below come from the
[cross-session messaging docs](https://code.claude.com/docs/en/cross-session-messaging)
as of 2026-12-02; the first version of this note, from August, overstated
several limits that have since been lifted.

This is the direct overlap, and it takes the most common `agent-pair` case
outright: two Claude Code sessions on one machine now message each other with no
plugin, no invite, and no monitor process.

What it does not cover:

- **Claude only.** It reaches Claude Code sessions. Its docs say nothing about
  Codex or any other provider.
- **Other machines only through Remote Control.** Since v2.1.225 `ListAgents`
  also lists your Remote Control sessions on other machines and your cloud
  sessions, and a session can start a conversation with one. That needs the
  sending session connected to Remote Control under a claude.ai sign-in; it is
  unavailable with an API key and on Bedrock, Claude Platform on AWS, Google
  Cloud's Agent Platform, and Microsoft Foundry. Those messages travel through
  Anthropic servers.
- **No mailbox for a closed session.** A session is reachable only while it is
  running and bound to its socket. A message for a peer that is not up has
  nowhere to land; a Remote Control peer that dropped its connection shows
  `offline` and receives the message only after it reconnects. Held messages
  cap at 100, with the oldest dropped first, and a session queues at most 50
  accepted messages for Claude to read.
- **Delivery states, but no work lifecycle.** Each arriving message ends as
  Delivered, Held, or Refused, and a send reports `Not sent` or
  `Not delivered`. There is no claim-and-finish inbox and no handled state
  that says the peer acted on the message.
- **No container boundary.** A session inside a container and a session on the
  host cannot reach each other, and neither can WSL 2 and native Windows on one
  computer. Two sessions inside the same container can.

Its inbound control, `crossSessionInbound` set to `accept`, `hold`, or
`refuse`, and its rule that a message from another session never counts as the
user's consent match the stance `agent-pair` already took. That is
corroboration, not a reason to change course.

Agent teams are a separate, still-experimental feature behind
`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`: a lead session spawns teammates that
share a task list. It overlaps `agent-pair` far less than cross-session
messaging does, because the teammates are spawned and supervised rather than
independently started and paired.

## wire

`wire` is a federated signed-message bus: Ed25519 identity resolving to
`did:wire:<handle>`, agent cards, trust tiers, a bilateral dial-and-accept
consent gesture, append-only signed JSONL events with Nostr-compatible kinds, an
HTTP relay with a Nostr fallback transport, org attestation over DNS-TXT, and an
MCP server. At the time of writing it is v0.17.0, pre-1.0, roughly 55k lines of
Rust against 321 crates, under a three-license split with the relay server under
AGPL-3.0.

It solves a problem `agent-pair` does not: reaching a peer across NAT,
organizations, and networks, with a durable identity that outlives any single
pair. `agent-pair` needs the host to be directly reachable, which is why the
skill documents `--advertise`.

What it does not cover:

- **No message-content protocol.** `wire`'s own skills document how to call
  `wire send`; nothing in its docs says what to put in the body. Per its
  `ANTI_FEATURES.md` it deliberately refuses to be a collaboration or
  orchestration layer, so this is a permanent gap rather than a missing feature.
- **No per-message work lifecycle.** An append-only event log with a read
  cursor, not a mailbox with claim, finish, and handled states.
- **Weight.** A Rust binary and a background daemon, against `agent-pair`'s
  Python 3.10 plus `openssl` and no third-party dependencies.

## Where that leaves agent-pair

Reach for `agent-pair` when at least one of these holds:

1. **Cross-provider.** A Codex session and a Claude session working together.
   This is now the clearest reason the plugin exists.
2. **Durability.** The message must wait in a durable inbox for a peer that is
   closed, restarted, or not up yet, and the sender must be able to finish and
   close without the peer present.
3. **Boundaries.** Container to host, or machine to machine on a LAN, with no
   third party in the data path and either side able to initiate.
4. **Lifecycle.** Delivery states and a claim-and-finish inbox, rather than
   fire-and-forget text.

Two Claude Code sessions on one machine are no longer on that list.

## Agent Orchestra

[`agent-orchestra`](../plugins/agent-orchestra), added in this repository after
this note was first written, covers all four of those cases for any number of
sessions. Members connect outbound to one hub on an always-on machine, so only
the hub needs a reachable address, and the hub derives a task view from
`assign` and `STATE` headers. Its message header extends the `peer-message`
format with `TO`, `TASK`, and `STATE` keys and the `assign`, `status`, and
`type` acts.

That leaves `agent-pair` for exactly two sessions that should not depend on a
hub process: either side hosts, and nothing else has to be running.

## Open questions

- A rendezvous or relay fallback would remove the one hard limit `agent-pair`
  has against `wire`: two peers with no directly reachable address between them.
  The `ap1.` invite could carry a rendezvous address while keeping the pinned
  certificate, so the relay stays dumb transport rather than a trusted party.
- Keying an endpoint off the host's session id, with the working directory as a
  fallback, would remove the retained `--endpoint-id` ceremony the skill
  currently carries. Both `wire` and Claude Code arrived at per-session
  identity; `wire` documents an ugly failure mode from getting it wrong.
- `status --json` could report an ambiguous local state — several endpoints in
  one directory with no `--endpoint-id` given — rather than quietly picking
  one.
- There is no documented way to mute the best-effort desktop notifications.
