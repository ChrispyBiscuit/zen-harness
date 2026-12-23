# The zazen command

Everything Zazen does from a terminal, on Linux and Windows. This page is made from the command's own help: `zazen help COMMAND` shows the same text.

- `zazen` alone starts a chat. `zazen run "task"` does one task and exits.
- Things that can be listed are plural: `zazen chats`, `zazen models`. Without an action they list themselves.
- `--json` gives output for scripts. `--yes` answers the question a command would ask.
- Where a command takes an id, its first few characters are enough.
- On Windows, run `zazen path on` once (`backend\zazen.cmd path on` in a checkout) so every terminal finds it.

## Work

### zazen chat

Chat in the terminal (what plain `zazen` does). Opens the full-screen view: the transcript with foldable steps and thinking, an input box for several lines, and cards that ask before commands run or files change. Enter sends, Alt+Enter or Ctrl+J starts a new line, Esc stops the task, Ctrl+O opens another chat, Ctrl+E shows every step, Ctrl+T shows the thinking, Ctrl+D leaves (a running task goes on). Type / for the commands: model, effort, permissions, files. In a very small or simple terminal, or with --plain, the chat is line by line.

```
zazen chat [CHAT] [--no-thinking] [--plain]
```

- `CHAT`: continue this chat
- `--no-thinking`: don't show the model's thinking, only its answers and actions
- `--plain`: line by line, without the full-screen view

Examples:

```
zazen
zazen chat 3f2a
zazen chat --plain
```

### zazen run

Do one task, then exit. Thinking and answer appear as they are written; with --quiet or --json only the result is printed. Without a terminal to ask in (scripts, cron), actions that need approval are refused unless you give --yes. If the command is ended early, the task is stopped too.

```
zazen run [TASK...] [--yes] [--chat CHAT] [--file FILE] [--mode agent|chat] [--no-thinking] [--quiet] [--json]
```

- `TASK`: what to do; - or nothing reads it from standard input
- `-y, --yes`: approve every action (commands, file changes) without asking
- `-c, --chat`: continue this chat
- `-f, --file`: attach a file (can be repeated)
- `-m, --mode`: chat: answer only, no tools (default: agent)
- `--no-thinking`: don't show the model's thinking, only its answers and actions
- `-q, --quiet`: print only the final answer
- `--json`: print {"chat", "answer", "ok"} at the end

Examples:

```
zazen run "why is nginx failing?"
git diff | zazen run -q - > review.md
zazen run --yes -f report.pdf "summarise this into summary.md"
```

### zazen chats

Saved chats. Alone: `zazen chats list`.

#### zazen chats list

Recent chats, newest first.

```
zazen chats list [--limit N] [--search TEXT] [--json]
```

- `-n, --limit`: how many (default: 20)
- `-s, --search`: only chats with this in the title or last line
- `--json`: print JSON instead of text

Examples:

```
zazen chats
zazen chats list -s nginx
```

#### zazen chats show

Print a chat.

```
zazen chats show CHAT [--json]
```

- `CHAT`: the chat's id, its first characters, or its exact title
- `--json`: print JSON instead of text

Examples:

```
zazen chats show 3f2a
```

#### zazen chats rename

Give a chat another title.

```
zazen chats rename CHAT TITLE
```

- `CHAT`: the chat's id, its first characters, or its exact title

Examples:

```
zazen chats rename 3f2a "Nginx fix"
```

#### zazen chats delete

Delete chats.

```
zazen chats delete [CHAT...] [--all] [--yes]
```

- `--all`: delete every chat (keeps a backup)
- `-y, --yes`: don't ask for confirmation

Examples:

```
zazen chats delete 3f2a
```

#### zazen chats export

Save chats to a zip file.

```
zazen chats export [CHAT...] [--output PATH]
```

- `CHAT`: only these (default: all)
- `-o, --output`: file or folder to write to (default: Downloads or the data folder)

Examples:

```
zazen chats export -o backup.zip
```

#### zazen chats undo

Take back the last file changes a chat made.

```
zazen chats undo CHAT [--yes]
```

- `CHAT`: the chat's id, its first characters, or its exact title
- `-y, --yes`: don't ask for confirmation

Examples:

```
zazen chats undo 3f2a
```

### zazen tasks

What is running now. Alone: `zazen tasks list`.

#### zazen tasks list

Running chats, sub-tasks and background processes.

```
zazen tasks list [--all] [--json]
```

- `-a, --all`: also finished ones
- `--json`: print JSON instead of text

Examples:

```
zazen tasks
```

#### zazen tasks stop

Stop one.

```
zazen tasks stop ID
```

Examples:

```
zazen tasks stop 3f2a
```

#### zazen tasks output

The output of a background process.

```
zazen tasks output ID [--lines N]
```

- `-n, --lines`: last N lines (default: 100)

#### zazen tasks approve

Allow, once, what a task is waiting to do.

```
zazen tasks approve ID [--yes]
```

- `-y, --yes`: don't ask for confirmation

Examples:

```
zazen tasks approve 3f2a
```

#### zazen tasks deny

Refuse what a task is waiting to do.

```
zazen tasks deny ID
```

### zazen schedule

Tasks that run by themselves. Alone: `zazen schedule list`.

#### zazen schedule list

Scheduled tasks and their next run.

```
zazen schedule list [--json]
```

- `--json`: print JSON instead of text

Examples:

```
zazen schedule
```

#### zazen schedule add

Run a task on a schedule. Nobody is asked during a scheduled run, so an action that needs approval waits: see zazen tasks approve.

```
zazen schedule add WHEN TASK [--name NAME]
```

- `WHEN`: for example: 'daily 08:00', 'weekdays 8:30am', 'every 2h', 'monthly 1 09:00', 'once 2027-01-15 14:00'
- `TASK`: what to do
- `--name`: a short name

Examples:

```
zazen schedule add "daily 07:00" "check disk space and the last backup"
```

#### zazen schedule run

Run one now.

```
zazen schedule run ID
```

#### zazen schedule pause

Stop running it until resumed.

```
zazen schedule pause ID
```

#### zazen schedule resume

Run it again on its schedule.

```
zazen schedule resume ID
```

#### zazen schedule delete

Delete a scheduled task.

```
zazen schedule delete ID [--yes]
```

- `-y, --yes`: don't ask for confirmation

### zazen memory

What Zazen remembers about you and your work. Alone: `zazen memory list`.

#### zazen memory list

Everything remembered, or a search.

```
zazen memory list [--search TEXT] [--json]
```

- `-s, --search`: search by meaning
- `--json`: print JSON instead of text

Examples:

```
zazen memory list -s printer
```

#### zazen memory add

Remember something.

```
zazen memory add TEXT
```

Examples:

```
zazen memory add "Backups are in /srv/backup"
```

#### zazen memory delete

Forget one item.

```
zazen memory delete ID [--yes]
```

- `-y, --yes`: don't ask for confirmation

### zazen playbooks

Built-in instructions for kinds of work. Alone: `zazen playbooks list`.

#### zazen playbooks list

All playbooks, and which are off.

```
zazen playbooks list [--json]
```

- `--json`: print JSON instead of text

#### zazen playbooks enable

Use a playbook.

```
zazen playbooks enable NAME
```

#### zazen playbooks disable

Don't use a playbook.

```
zazen playbooks disable NAME
```

## Models and settings

### zazen setup

Download the runtime and a model that suits this computer.

```
zazen setup [--wiki] [--backend cuda|hip|vulkan|sycl|cpu] [--yes]
```

- `--wiki`: also offline Wikipedia (large)
- `--backend`: use this instead of the detected one
- `-y, --yes`: don't ask for confirmation

Examples:

```
zazen setup
```

### zazen models

The models on this computer. Alone: `zazen models list`.

#### zazen models list

Models you can use; * marks the current one.

```
zazen models list [--json]
```

- `--json`: print JSON instead of text

Examples:

```
zazen models
```

#### zazen models use

Switch to a model.

```
zazen models use NAME
```

Examples:

```
zazen models use qwen3.5-4b
```

#### zazen models catalog

Models Zazen can download, and whether they fit.

```
zazen models catalog [--json]
```

- `--json`: print JSON instead of text

#### zazen models install

Download a model.

```
zazen models install MODEL [--keep-current] [--no-wait] [--yes]
```

- `MODEL`: an id from the catalog, or an https:// link to a .gguf file
- `--keep-current`: don't switch to it
- `--no-wait`: download in the background
- `-y, --yes`: don't ask for confirmation

Examples:

```
zazen models install qwen3.5-4b
```

#### zazen models downloads

Downloads in progress.

```
zazen models downloads [--cancel ID] [--json]
```

- `--cancel`: cancel this one
- `--json`: print JSON instead of text

#### zazen models remove

Remove a model's profile (its file stays).

```
zazen models remove NAME [--yes]
```

- `-y, --yes`: don't ask for confirmation

### zazen config

All settings. Alone: `zazen config list`.

#### zazen config list

Every setting and its value. Secrets are shown as (hidden).

```
zazen config list [--search TEXT] [--json]
```

- `-s, --search`: only names with this in them
- `--json`: print JSON instead of text

Examples:

```
zazen config list -s compact
```

#### zazen config get

One setting.

```
zazen config get KEY [--json]
```

- `--json`: print JSON instead of text

Examples:

```
zazen config get agent.temperature
```

#### zazen config set

Change a setting. The value must be of the setting's kind: a number, true or false, text, or JSON for a list. Most changes apply to the next task.

```
zazen config set KEY VALUE
```

Examples:

```
zazen config set agent.temperature 0.6
```

### zazen folders

Folders the agent may work in. Alone: `zazen folders list`.

#### zazen folders list

The allowed folders.

```
zazen folders list [--json]
```

- `--json`: print JSON instead of text

Examples:

```
zazen folders
```

#### zazen folders add

Allow a folder and everything in it.

```
zazen folders add DIR
```

Examples:

```
zazen folders add ~/projects
```

#### zazen folders remove

No longer allow a folder.

```
zazen folders remove DIR
```

## Machines

### zazen machines

Zazen on several machines: one parent, any number of children. Alone: `zazen machines list`.

#### zazen machines list

This machine's role, its paired machines, and others found on the network.

```
zazen machines list [--json]
```

- `--json`: print JSON instead of text

Examples:

```
zazen machines
```

#### zazen machines models

Every model on this machine and its children, with real speeds. Speeds are medians of the last real runs there; a model that hasn't run is not measured.

```
zazen machines models [MACHINE] [--json]
```

- `MACHINE`: only this one
- `--json`: print JSON instead of text

Examples:

```
zazen machines models alpha
```

#### zazen machines send

On the parent: give a child a task and follow it. The task runs on the child, with its model, files and rules, in a chat you also see here. Approvals are asked here. Ctrl+C stops it. If the connection breaks the child keeps working, and the parent catches up when it is back.

```
zazen machines send MACHINE [TASK...] [--model MODEL] [--prefer fast|large] [--file FILE] [--read-only] [--minutes N] [--detach] [--yes] [--no-thinking] [--quiet] [--json]
```

- `MACHINE`: a paired machine, or auto: Zazen takes a free one
- `TASK`: what to do; - or nothing reads it from standard input
- `--model`: one of its models (default: the one it uses now); see zazen machines models
- `--prefer`: with auto: the fastest measured model, or the largest
- `-f, --file`: send this file along (repeatable, 200 MB each)
- `--read-only`: it may look around, but not change anything
- `--minutes`: stop it after this long (default: 120)
- `--detach`: send it and return at once
- `-y, --yes`: approve every action without asking
- `--no-thinking`: don't show the model's thinking, only its answers and actions
- `-q, --quiet`: print only the final answer
- `--json`: print {"chat", "answer", "ok"} at the end

Examples:

```
zazen machines send alpha "is the disk healthy?"
zazen machines send alpha --model qwen4 --detach "test the build in ~/app"
zazen machines send auto --prefer fast -f report.pdf "summarize this"
```

#### zazen machines files

The files a job has on its machine. Its working folder there, what you sent with it, and files it changed elsewhere.

```
zazen machines files CHAT [--json]
```

- `CHAT`: the job's chat id here
- `--json`: print JSON instead of text

Examples:

```
zazen machines files 7065f789e066
```

#### zazen machines fetch

Copy a job's file to this computer. Only files that belong to the job can be copied.

```
zazen machines fetch CHAT FILE [TO] [--yes]
```

- `CHAT`: the job's chat id here
- `FILE`: its path there; relative to the job's folder
- `TO`: a folder or file name here (default: the current folder)
- `-y, --yes`: don't ask for confirmation

Examples:

```
zazen machines fetch 7065f789e066 report.csv ~/Desktop
```

#### zazen machines may

On a child: what its parent may do here. ask (default): the person at the parent approves commands and file changes. This machine's allowed folders and blocked commands always apply.

```
zazen machines may [ask|read-only|trust] [--yes]
```

- `ask|read-only|trust`: show it when left out
- `-y, --yes`: don't ask for confirmation

Examples:

```
zazen machines may read-only
```

#### zazen machines role

Make this machine a parent, a child, or neither. Off by default: nothing is announced and no port is open. A child listens on its port, encrypted, and only its paired parent gets an answer; a firewall must allow the port.

```
zazen machines role [off|parent|child] [--name NAME] [--port PORT]
```

- `off|parent|child`: show it when left out
- `--name`: what other machines call it (default: the computer's name)
- `--port`: a child's TCP port (default: 8767)

Examples:

```
zazen machines role parent
```

#### zazen machines code

On a child: show a code to pair it with. Makes this machine a child if it has no role yet.

```
zazen machines code [--json]
```

- `--json`: print JSON instead of text

Examples:

```
zazen machines code
```

#### zazen machines pair

On the parent: pair with a child. Makes this machine the parent if it has no role yet.

```
zazen machines pair MACHINE [CODE]
```

- `MACHINE`: the name of a found machine, or an address such as 192.168.1.20[:PORT]
- `CODE`: the code the child shows (asked for when left out)

Examples:

```
zazen machines pair alpha
```

#### zazen machines remove

On the parent: forget a child.

```
zazen machines remove MACHINE [--yes]
```

- `-y, --yes`: don't ask for confirmation

#### zazen machines leave

On a child: leave the parent.

```
zazen machines leave [--yes]
```

- `-y, --yes`: don't ask for confirmation

## The app

### zazen status

What is running. Exits with 3 when Zazen isn't running.

```
zazen status [--json]
```

- `--json`: print JSON instead of text

### zazen doctor

Check what works, what is missing, and how to fix it.

```
zazen doctor [--json]
```

- `--json`: print JSON instead of text

### zazen start

Start Zazen in the background.

```
zazen start
```

### zazen stop

Stop Zazen.

```
zazen stop [--force]
```

- `--force`: even while a task is running

### zazen restart

Restart Zazen.

```
zazen restart [--force]
```

- `--force`: even while a task is running

### zazen logs

The app's log.

```
zazen logs [--follow] [--lines N] [--journal]
```

- `-f, --follow`: keep printing new lines
- `-n, --lines`: last N lines (default: 100)
- `--journal`: Linux: systemd's log, for when Zazen doesn't start at all

Examples:

```
zazen logs -f
```

### zazen service

Start by itself: at boot (Linux) or at sign-in (Windows).

```
zazen service [on|off]
```

- `on|off`: show it when left out

Examples:

```
zazen service on
```

### zazen lan

Let other devices use the API and MCP server. Restarts Zazen. Other devices need the token, and the traffic isn't encrypted. The app itself never answers other devices.

```
zazen lan [on|off] [--force]
```

- `on|off`: show it when left out
- `--force`: restart even while a task is running

### zazen token

The API token other programs need.

```
zazen token [--new]
```

- `--new`: make a new one; the old one stops working

### zazen web

Where to open the full app in a browser.

```
zazen web
```

### zazen mcp

The MCP server over standard input and output, for MCP clients.

```
zazen mcp
```

### zazen serve

Run Zazen in this terminal.

```
zazen serve
```

### zazen update

Install the newest version (keeps your data).

```
zazen update [--check] [--rollback]
```

- `--check`: only look
- `--rollback`: go back to the version before

### zazen path

Windows: make `zazen` work in every terminal.

```
zazen path [on|off]
```

- `on|off`: show it when left out

## Help

### zazen help

Help for a command.

```
zazen help [COMMAND...] [--markdown]
```

- `--markdown`: the whole reference as Markdown

Examples:

```
zazen help
zazen help models install
```

### zazen docs

Read the documentation in the terminal.

```
zazen docs [PAGE]
```

Examples:

```
zazen docs
zazen docs troubleshooting
```

### zazen completion

Tab completion for your shell.

```
zazen completion bash|zsh|powershell
```

Examples:

```
echo 'eval "$(zazen completion bash)"' >> ~/.bashrc
zazen completion powershell | Out-String | Invoke-Expression
```

### zazen version

The installed version.

```
zazen version
```

## Exit codes

| Code | Meaning |
|---|---|
| 0 | done |
| 1 | it failed; one line on stderr says why |
| 2 | the command was typed wrong, or needs --yes |
| 3 | Zazen isn't running and couldn't be started |
| 4 | zazen run: an action needed approval and was refused, because nobody could answer |
| 130 | interrupted with Ctrl+C |

## Environment variables

| Name | Meaning |
|---|---|
| `ZAZEN_THINKING` | 0 hides the model's thinking in every chat and run |
| `LWS_PORT` | the port of the app (default: the one in Settings, or 8765) |
| `NO_COLOR` | set it to turn colours off |
| `ZAZEN_MOTION` | off stops the full-screen chat's moving parts |
