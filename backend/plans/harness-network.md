# Harness network: one parent, many children

Status: phase 1 (find and trust) built 2026-12-22: machines.py, machines_api.py, `zazen machines`, Settings → Machines,
tests/scripts/machines_e2e.py. Phase 2 (send and manage) built 2026-12-22: machine_jobs.py, `zazen machines send`,
tests/scripts/machine_jobs_e2e.py. Phase 3 (the agent uses it) built 2026-12-22: machine_files.py, `auto`, files both ways.
Left: phase 4. Builds on the headless API (headless-harness-prd.md) and the Linux server.

## Goal

Install Zazen on several machines. They find each other on the local network. One is set as the parent, the others as
children. The parent, by hand or through its agent, sends any task to a child, watches it, answers its approvals, stops
it, and gets the result and files back.

## What exists and is reused

| Need | Today |
|---|---|
| Run a task on another machine | `POST /v1/runs`, one at a time, queued; event stream; cancel (`harness_api.py`) |
| A sub-task that reports back to its chat | `Host.delegate` + `TaskBook`: `delegate_task`, `wait_task`, `task_status` |
| Approval cards | `Host._ask` / `resolve`; API runs deny by default |
| What a machine can do | `/api/hardware`, model, busy state (local only) |

Missing: discovery, trust between machines, encryption (LAN traffic is plain HTTP with one shared token), roles, files.

## Design

**Identity.** Each install makes a key pair and a self-signed certificate once, kept in its data folder. Its fingerprint
is the machine's identity; the name (default: host name) is only a label.

**Discovery.** A small UDP multicast announcement every 10 s while networking is on: name, id, role, port, version. It
carries nothing secret and grants nothing. Networks that block multicast, or other subnets and VPNs: add by address.

**Pairing (once per child).** Seeing a machine is not trusting it. The child shows a one-time code (Settings → Machines,
or `zazen machines code`), valid for 10 minutes and one successful use. It is typed on the parent. Both sides prove they know the
code over the two certificate fingerprints, so nobody in between can swap keys, then pin each other's certificate. The
code is 10 characters (50 bits) stretched with scrypt: six digits could be guessed offline from a recorded exchange.
For many machines: `install.sh --join CODE@parent` pairs during installation, with a code made on the parent.

**Transport.** A separate listener (port 8767) that speaks only TLS, requires a pinned client certificate, and serves only
the routes below. The app UI, `/api/*` and `/v1` do not move and stay as closed as now. Connections are opened by the
parent; a child behind a firewall needs one open port.

**Roles.** `off` (default), `child`, `parent`. A child has exactly one parent and can leave at any time from its own side.
A parent can't also be a child: no chains, no loops. A child's agent can't send work back up or sideways.

**Commands a parent can give a child**

    GET  /node/status            busy, queue, model, tok/s, GPU, RAM, disk, OS, tools, version
    POST /node/runs              task text, context, folder, read-only, time limit   -> run id
    GET  /node/runs/{id}/stream  live events, resumable by sequence number
    POST /node/runs/{id}/cancel
    POST /node/approvals/{id}    once | deny
    PUT  /node/files, GET /node/files   only inside the run's own folder on the child
    POST /node/control           pause, resume, switch model, update Zazen

**Lost connections.** A child keeps working and keeps its events; the parent reattaches and continues from the last event.
Each submission has an id chosen by the parent, so a retry never starts the task twice.

## Permissions

A paired parent can have a child run commands: that is the point, and it means a compromised parent reaches every child.
Limits that hold on the child whatever the parent says:

- its allowed folders, blocked commands and own "always allowed" rules; the parent's rules are not copied over
- anything that needs approval is shown **on the parent**, marked with the machine's name (never silently approved)
- per child, set on the child: *ask the parent* (default), *read-only*, or *don't ask* for a machine you trust with it
- every parent request is written to the child's log; the child shows who its parent is and has a Leave button

## For the user and the agent

- **Machines panel:** found / paired machines, live status, the running task (click: its full transcript), send, stop,
  pause, update. CLI: `zazen machines`, `zazen machines code`, `zazen machines pair`; phase 2: `zazen machines send alpha "…"`.
- **Agent:** `delegate_task` gets an optional `machine` (a name, or `auto`). The remote run appears as a normal
  delegated task, so `wait_task` and `task_status` work unchanged. Offered only when a child is paired and online.
- **`auto`** is plain code: online, not busy, has the needed tools and OS, then the fastest measured model.
- Different machines run different models, so a child's report says which model wrote it.

## Phases

1. **Find and trust:** identity, discovery, pairing, TLS listener, roles, status. *Done when* two installs find each
   other, pair with a code, and an unpaired or wrong-certificate client is refused on every route.
2. **Send and manage:** runs, live transcript, approvals on the parent, cancel, reconnect. *Done when* killing the link in
   the middle of a task loses nothing and starts nothing twice.
3. **The agent uses it:** `delegate_task(machine=…)`, `auto`, files both ways.
4. **Looking after many:** model switch, updates, `--join`, groups.

## Notes from phase 1

- The pairing connection itself is not trusted: the proofs cover both certificates, and later connections accept only those.
- Roles, name and pins are in `<data>/network`, not in settings.json, so a settings change can never touch them.
- Asked for 2026-12-22 and built: `/node/status` lists every model with its traits and measured output tok/s
  (model_report.py), shown in Settings, `zazen machines models` and the parent agent's `list_machines` tool, so that agent can
  weigh speed against capability. Phase 2's send and phase 3's `auto` choose from the same list; a job names a model.
- Between Windows 11 and Ubuntu 26.04 on one Wi-Fi: found within seconds, paired, status in under a second.

## Notes from phase 2

- A job is a normal chat on both sides. The child's engine events are written by the parent's own ConvWriter, so transcript,
  approvals, Stop and the CLI needed no second version. Only listed event kinds are accepted, and ids are prefixed per job.
- At most once: the job id is saved on the parent before sending and on the child before starting. An unknown job that is
  cancelled leaves a tombstone, so a late submission can't start it.
- A job keeps every word: unread text events are merged, so a long offline stretch stays small.
- A child that has unpaired drops the parent's certificate, which looks like a dead link. The parent then asks without its
  certificate (the child's pinned one vouches for the answer) and reports "no longer paired" instead of retrying for ever.
- Approvals wait as long as the job may run. The parent can answer once or for that chat; "always" stays with the child's owner.
- Live, this PC to alpha (Qwen4-35B, Wi-Fi): job with two approvals, follow-up, parent killed mid-answer, stop: all right.

## Notes from phase 3

- Files go before the job, one PUT each, checked by size and SHA-256, so a broken link resends only what is missing. The job then
  names them; it can't start without them. Unclaimed files are deleted after a day, at most 2 GB wait.
- The parent reads files by the job's chat, never by path alone: links are resolved first, then the file must be in the chat's
  folder, its attachments, or the child's own list of changed files. "Not there" and "not yours" get the same answer.
- A copy from a child is untrusted here: safe names on both systems, HTML in a sandbox, programs and scripts never opened.
- Reverting stays with the child: a parent has no Revert button for files that are elsewhere.
- `auto` is plain code (machine_files.choose): reachable, has the model, reads images if needed; then free, shortest line, and
  measured speed or size. By default only models already loaded, since loading another can take minutes.

## Not included

Splitting one model across machines (llama.cpp RPC): a different problem, slow over ordinary networks. Access over the
internet: use a VPN such as WireGuard or Tailscale and add the machine by address.

## Risks to test first

- Windows Firewall asks when the listener opens; without the answer discovery works one way only.
- Multicast is often blocked between Wi-Fi and wired networks: adding by address must be equally good.
- `cryptography` (certificates) is a new dependency for both the Windows installer and Linux.
