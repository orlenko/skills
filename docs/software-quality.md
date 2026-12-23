# Quality setup

Who owns this setup, and what the test workflow does and does not show. The review
and test process is in [AGENTS](../AGENTS.md).

## Authority and ownership

The canonical repository is `orlenko/skills`. Tsymbaly owns this quality setup
across checkouts and laptops; another session must coordinate overlapping quality
edits through that owner. Normal plugin/product ownership remains unchanged.
Use a separate worktree, preserve concurrent work, and reconcile a moving base
before integration.

[README](../README.md) contains the plugin responsibilities, commands and
development instructions; [SECURITY](../SECURITY.md) owns the threat models and
privacy boundaries. Per-plugin skills remain authoritative for their operations.
This setup authorizes no release, plugin installation, monitor/app restart, global
registration, live provider call, credential access or private-data disclosure.

## Current project gates

The complete automatic integration gate remains
[`.github/workflows/test.yml`](../.github/workflows/test.yml): Ubuntu and macOS
with Python **3.10 and 3.13**, a five-minute job bound, Node present, all 26 named
JSON manifest validations, and the five complete plugin suites. Suites retain
`-W error::ResourceWarning` and run even when a different suite fails. A local
suite or cached/subset results do not stand in for that matrix. Keep the real
index and inspect the actual staged content and metadata for secrets/private
material before publishing; no private-input skip is a pass.

The tests may spawn subprocesses, open loopback listeners, inspect processes and
write fixture state. A worktree and a fresh HOME do not contain them.

README also lists skill/plugin validators whose locations depend on the local
harness installation. Preserve those checks when the corresponding content
changes; report unavailable prerequisites instead of inventing a pass. The
optional real Codex queue test remains separately opt-in; passing default CI
does not establish that integration. Missing Node must not silently turn the
required Podium regression into a successful skipped check.

Source integration, plugin release and observed runtime compatibility remain
separate gates.
