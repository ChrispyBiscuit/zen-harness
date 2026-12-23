# Several machines

Install Zazen on more than one computer and link them: one **parent**, any number of **children**. They find each other on
your network, you pair each child once with a code, and from then on only that parent gets an answer from it.

This is off until you turn it on. While it is off, Zazen announces nothing and opens no port.

## Link two machines

1. **On the child**, open **Settings → Machines**, choose **Child**, then **Show pairing code**. Without a screen:

   ```
   zazen machines code
   ```

2. **On the parent**, open **Settings → Machines**, choose **Parent**, pick the machine and type the code. Or:

   ```
   zazen machines pair NAME
   ```

The code works once, for 10 minutes, and is used up after five wrong tries. `zazen machines` lists what is paired and found.

## Give a child work

Under **Settings → Machines** click **Send a task** next to the child, or in a terminal:

```
zazen machines send alpha "is the disk healthy?"
```

The task runs on the child, with its model, files and rules. Here it is a normal chat, marked with the machine's name: you see
it work, answer its approvals, stop it, and write again to continue there. You can choose one of its models, a time limit
(2 hours unless you say otherwise) and **Read-only**. A child does one task at a time; more wait in line.

Your agent can do the same: ask it to hand part of a job to a machine and it uses `delegate_task` with that machine. It can
send files along and copy the results back.

**Helpers are the default.** You don't have to ask. When a child is free, Zazen gives it a part of your request at the start,
while your agent works on the rest. You see the handover in the chat, and the child's report goes into the answer. If your
agent is ready first, its draft stays on screen while it waits, for up to 3 minutes. A later report is added afterwards.

- Your agent works alone on quick requests, on work that is only about this computer, and when the child is busy or off.
- When the work needs files from this computer, your agent chooses which files to send and starts the helper itself.
- The child gets the text of your request and its part of the work, not the rest of the chat.
- If you approve actions yourself, you are asked before a helper starts. A child set to **Ask first** also waits for your yes
  before commands and file changes.

Turn this off with **Settings → Agent → Use helper agents**.

**Let Zazen choose.** With two or more children there is **Send a task to any of them**; in a terminal the machine is `auto`.
It takes a machine that is free, or else the one with the shortest line, and the model running there now. You can ask for the
fastest measured or the largest model instead (`--prefer fast`, `--prefer large`). If you send pictures, only a model that
reads images is chosen.

## Files

- **To the child:** attach files as in any chat, or `zazen machines send alpha -f report.pdf "summarize this"`. Up to 20 at a
  time, 200 MB each. The child keeps its own copy.
- **From the child:** click a file in the chat. Zazen copies it to this computer and opens the copy; changing the copy doesn't
  change the original. In a terminal: `zazen machines files CHAT` lists them, `zazen machines fetch CHAT FILE` copies one.

A parent can copy only what belongs to its own jobs: the job's folder, the files sent with it, and files the job made or changed
elsewhere. It can't browse the child. Programs and scripts that come from a child are shown in their folder, not started.

- **If the connection breaks**, or you close Zazen here, the child keeps working. Zazen catches up when it is back, and never
  starts the task twice.
- **If the child restarts** during a task, that task ends and says so. Send it again if you still want it.

## What a parent may do

Set this on the child, under **Settings → Machines** or with `zazen machines may`:

| | |
|---|---|
| **Ask first** (`ask`, default) | commands and file changes wait for a yes from the person at the parent |
| **Read only** (`read-only`) | it may look around, also with commands that only read, but not change anything |
| **Everything** (`trust`) | nothing is asked |

The child's own allowed folders, blocked commands and "always allow" rules apply in every case; the parent's do not.

## Which model is where, and how fast

A child tells its parent every model it has: size, quantization, context length, whether it reads images, and its output
speed in tokens per second. See it under **Settings → Machines**, or with `zazen machines models`. The parent's agent has
the same list (its `list_machines` tool), so you can ask it which machine or model suits a job.

Speeds are the median of the last 20 real runs on that machine. A model that hasn't run there yet says "not measured".

## If a machine isn't found

- Some networks keep devices from finding each other (guest Wi-Fi, separate subnets, VPNs). Pair by address instead:
  `zazen machines pair 192.168.1.20`.
- A firewall on the child must allow **TCP 8767**. Finding uses **UDP 8768** on both machines. On Ubuntu with ufw:
  `sudo ufw allow 8767/tcp` and `sudo ufw allow 8768/udp`. Windows asks the first time.
- Between places, use a VPN such as WireGuard or Tailscale and pair by address. Don't open the port to the internet.

## What pairing means

A child is there to do what its parent asks, so pair it only with your own parent. The link is encrypted, and both machines
remember each other's certificate, so another device can't take the place of either one, even at the same address. The app
itself, its chats and its API stay closed to the network as before.

Undo it from either side: **Leave** on the child (`zazen machines leave`), or remove the child on the parent
(`zazen machines remove NAME`).
