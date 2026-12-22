# Assistant Mailbox design

One-way drop box. Any Claude, Codex or Antigravity (`agy`) session on any of the
owner's machines leaves to-dos, reminders and drafts for one assistant session.
Requirements date from 2026-12-21. The owner added three the same day: all three agents, survive an aiq rollover to another kind of
agent, and several machines.

## Shape

```text
sender machine (any)                       assistant machine (one)
  send / replace / withdraw                  launchd, every 60 s: collect
    -> outbox/ID.json      <--- ssh pull ---   -> inbox/STORE/ID.json 
  receipt ID                                   -> macOS notification when due
    <- receipts/ID.json    ---- same ssh --->  inbox / claim / done / drop
                                             hooks tell the open session
```

- The assistant machine only dials out. It may be a laptop that
  accepts no connections, so there is no hub, port or invite. The durable copy
  is the sender's own outbox, so nothing is lost while the laptop sleeps.
- State is `~/.local/state/assistant-mailbox` (0700, files 0600), on every
  machine. It deliberately ignores `XDG_STATE_HOME`: an SSH command and an agent
  session can disagree on it. `ASSISTANT_MAILBOX_HOME` overrides it, for tests.
- Each file has one writer. The sender's machine owns `outbox/`; the assistant's
  machine owns `inbox/` and the contents of `receipts/`. Every record has
  `format: 1`; a reader refuses a newer format by name.

## Item

`id`, `rev`, `kind` (todo, reminder, draft, fyi), `title` (one line, 200
characters), `body` (exact text, 256 KiB), `due` (ISO 8601 with an offset, plus
its epoch), `links`, `sender`, `provider`, `machine`, `cwd`, `created_at`,
`updated_at`, `user_asked`, `withdrawn`.

`user_asked` is the sender's claim that the owner asked for the item. It is
displayed as a claim and never as approval.

## Rules

1. **Replace returns the item to `new`.** A new `rev` resets any earlier state,
   including `claimed` and `done`. `done` and `drop` need a current claim, so the
   assistant cannot finish a version it has not read.
2. **Withdraw** removes the body and closes the item. A session that had claimed
   it is told.
3. **Collect is idempotent.** Each outbox has a random store id. A record is keyed
   by (store, id) and changes only on a higher `rev`. Pulls from one machine run one
   at a time, so an older receipt cannot replace a newer one, and a renamed host or two SSH
   aliases for one machine cannot duplicate anything. The displayed source is the
   name the assistant machine configured, never what the item says about itself.
4. **A reminder survives being recorded.** `claim` leaves it armed. `done` before
   the due time is refused unless `--early` is given, because it would cancel the
   notification.
5. **Notify, then mark.** A crash between the two repeats a notification; it never
   loses one. After sleep the next one-minute pass shows what came due. Reminders
   fire before any SSH, and a pass has a deadline under a minute, so a dead host
   cannot delay them. Editing a reminder re-arms it only when `due` changed. A due
   reminder stays in the hook counts until it is finished, in case the banner was
   hidden.
6. **The receipt carries the `rev` it is about.** An older one reads as "your
   update has not been collected yet".

## Pull

`ssh HOST python3 -I -` receives `exchange.py` on stdin with a payload of
receipts and known revisions, and returns changed items on one marked line. The
assistant's version of the code runs on both ends, so a machine needs only
Python 3.9 and the state directory. The script writes receipts for items that
exist, reads the outbox, drops items closed for 30 days, and does nothing else. A
machine is sent only its own receipts, and only once its store id matches. Items
come whole, oldest first, up to a size cap with a `more` flag. SSH runs with
`BatchMode`, no agent or port forwarding and a deadline, whatever the user's
config says. Every field is validated again on arrival. A failing source is
retried every five minutes and shown in `status`.

## Telling the assistant

The mailbox belongs to a directory (`setup --dir`), never to a session. Items and
claims are on disk, so whichever agent runs there next sees the same mail.

`holder.json` names the one live session that hooks speak to, so `claude -p`
children, subagents and second terminals stay silent. It records the agent's
process id, process start time and session id. Every hook event tries to take it,
and succeeds when the recorded process is gone, which is what an aiq rollover
leaves behind for any provider. `/clear` rebinds the same process. `attach` moves
it on purpose. One-shot runs never take it; that is read from the process's real
arguments, because a prompt can mention `-p` or `review`. The set of announced items belongs to
the holder, so a successor is told about everything still open, including what its
predecessor claimed. aiq restarts in the git top level, so `setup` warns when the
directory is below one.

| | busy | idle |
| --- | --- | --- |
| Claude | Stop hook | parked `asyncRewake` hook exits 2 |
| Codex | Stop hook | collector adds a notice to the thread's native queue |
| agy | Stop hook | a background `wait` command that exits on mail |

A waiter checks that its session is still the holder, and alive, before it marks
anything announced. If a live holder has not been told about an item after 30
minutes, the collector shows one macOS notification. That covers a wake that failed
for any reason, and `status` shows the last wake error.

Hook text holds counts and a command. It never holds a title, body or sender
name, so another machine cannot write into the assistant's prompt. Item text is
seen only when the assistant runs `inbox`, `show` or `claim`.

Hooks fire in every session on the machine. The launcher compares the directory
in shell and exits before starting Python elsewhere (agy runs hooks in the plugin's
directory, so its payload is read instead).

## Limits on trust

- An item can ask the assistant to record or remind. It never counts as approval
  to send, merge, deploy, change production or grant access. The skill and every
  command that prints items say so. Bodies print as JSON strings, so text inside one
  cannot pass for the end of an item. `show ID --body` writes the exact bytes.
- `send` refuses text that matches a known credential shape.
- Titles are the only item text in a notification. They are passed to `osascript`
  as an argument and never spliced into a script.
- Closed items lose their body after 30 days, on both sides.

## Left out

A hub, replies beyond the receipt note, several assistants, attachments, snooze,
recurring reminders, reminders shown on machines other than the assistant's.

## Critique

One pass on 2026-12-21, before code. All 11 findings were taken: store ids, agy's
hook directory, a saved PATH for Codex under launchd, orphaned waiters, holder
identity, StopFailure and the 30-minute fallback, hidden banners, a bounded pass,
receipts per machine, the `more` flag, and re-arming. The `AIQ_TERMINAL` generation
rule was dropped as unnecessary.
