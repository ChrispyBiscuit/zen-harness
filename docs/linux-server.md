# Zazen on a Linux server

Zazen also runs on an Ubuntu machine with no screen: as a background service you use from a terminal, from a browser on
another computer, or from other programs. It is the same agent as on Windows, with the same tools, except that it
works in **bash** instead of PowerShell and has no screen, mouse and keyboard control.

## What you need

| | |
|---|---|
| System | Ubuntu 22.04, 24.04 or 26.04, 64-bit (x86-64). ARM: Vulkan and CPU runtimes only. |
| Graphics card | 8 GB or more, with its driver installed. NVIDIA: driver 550 or newer (`nvidia-smi` must work). AMD and Intel: the Vulkan driver, which the installer adds. |
| Memory and disk | 16 GB RAM, about 12 GB free disk |

Without a card it runs on the processor, very slowly.

## Install

As the user Zazen should work as (not root; the agent gets exactly that user's rights):

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/ChrispyBiscuit/zen-harness/main/packaging/linux/install.sh)
```

It asks for your password once, for Ubuntu packages. Options: `--no-browser` (skip Chromium), `--with-office`
(LibreOffice, for old Office files), `--no-service`. Then:

```bash
zazen setup     # download the runtime and model for this computer; asks first
zazen doctor    # check everything
zazen           # chat
```

Run the installer again any time to update or repair the installation. Your data is kept. No sudo at hand? `--no-sudo`
installs everything that needs no password and prints the one command left for an administrator.

## Use it

**From the terminal**

```bash
zazen                                   # full-screen chat; asks before running commands or changing files
zazen run "why is nginx failing?"       # one task, then exit
git diff | zazen run -                  # the task from a pipe
zazen run --yes "update the changelog"  # approve everything: only for tasks you trust
```

When nobody can answer (a script, cron), `zazen run` refuses actions that need approval unless you pass `--yes`.

**The full app, from another computer.** The app has no password, so it answers only the server itself. Open a tunnel
over SSH, with the same port on both sides, then open <http://127.0.0.1:8765>:

```bash
ssh -N -L 8765:127.0.0.1:8765 you@server
```

**From other programs.** The [REST API and MCP server](connect-apps.md) work as on Windows. `zazen token` prints the
token. `zazen lan on` lets other devices use them (not the app itself). For an MCP client on the server, the command is
`zazen mcp`; from another computer, `ssh you@server .local/bin/zazen mcp`.

## Manage it

| | |
|---|---|
| `zazen status` | what is running |
| `zazen start`, `stop`, `restart` | the service |
| `zazen logs -f` | follow the log |
| `zazen service on` / `off` | start at boot, or not |
| `zazen folders add DIR` | let the agent work in a folder (default: `~/zazen`) |
| `zazen models use NAME` | switch models |
| `zazen update`, `zazen update --rollback` | install the newest version, or go back one |

All commands: [the zazen command](cli.md), or `zazen help`.

The service is a systemd user service, `zazen.service`. A version that fails to start four times is swapped back for the
previous one.

## Where things are

| What | Where |
|---|---|
| Settings, chats, memory, logs, models | `~/.local/share/zazen/data/` |
| The program | `~/.local/share/zazen/app/` and `venv/` |
| Folders and port for the service | `~/.config/zazen/env` (restart after a change; port: `LWS_PORT`) |
| Files the agent makes | `~/zazen/`, or where you asked |

## Remove it

```bash
bash ~/.local/share/zazen/app/packaging/linux/uninstall.sh          # keeps your data
bash ~/.local/share/zazen/app/packaging/linux/uninstall.sh --data   # deletes it too, after asking
```

## Good to know

- **Other accounts on the server** can't open the app: it answers only your account and root.
- **It stops when you sign out**: run `sudo loginctl enable-linger $USER` (`zazen doctor` tells you if this is needed).
- **sudo**: the agent can't type your password. It can use sudo only if you allowed it without one.
- **AMD's faster HIP runtime** needs ROCm 7 installed; without it Zazen uses Vulkan.
- **Some websites refuse** a browser without a screen, so a few pages that open on Windows may not open here.
