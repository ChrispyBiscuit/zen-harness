"""The `zazen` command's grammar, help and reference page, all built from one table.

table(z, m) lists every command: its path, function, one-line help, arguments, details and examples. parser() turns it into
argparse (so `--help` works everywhere), reference() into docs/cli.md, completion() into shell completion.
After changing a command: python zazen_cli.py help --markdown > ../docs/cli.md   (a test compares them)

Rules for commands: things are plural nouns (`zazen chats`, `zazen models`) and list themselves when no action is given;
actions are verbs (list, show, add, delete); --json on everything that lists; --yes on everything that asks.
"""
import argparse
import textwrap

EXIT_CODES = [(0, "done"), (1, "it failed; one line on stderr says why"), (2, "the command was typed wrong, or needs --yes"),
              (3, "Zazen isn't running and couldn't be started"),
              (4, "zazen run: an action needed approval and was refused, because nobody could answer"),
              (130, "interrupted with Ctrl+C")]
ENV = [("ZAZEN_THINKING", "0 hides the model's thinking in every chat and run"),
       ("LWS_PORT", "the port of the app (default: the one in Settings, or 8765)"), ("NO_COLOR", "set it to turn colours off"),
       ("ZAZEN_MOTION", "off stops the full-screen chat's moving parts")]


def A(*names, **kw):
    return names, kw


JSON = A("--json", action="store_true", help="print JSON instead of text")
NOTHINK = A("--no-thinking", action="store_true", help="don't show the model's thinking, only its answers and actions")
YES = A("-y", "--yes", action="store_true", help="don't ask for confirmation")
CHAT = A("chat", metavar="CHAT", help="the chat's id, its first characters, or its exact title")


def table(z, m):
    """-> [(group title, [(path, function, help, [arguments], details, [examples]), …]), …]. A command whose function is
    None has actions; its details name the one that runs when none is given."""
    return [
        ("Work", [
            ("chat", z.cmd_chat, "chat in the terminal (what plain `zazen` does)",
             [A("chat", nargs="?", metavar="CHAT", help="continue this chat"), NOTHINK,
              A("--plain", action="store_true", help="line by line, without the full-screen view")],
             "Opens the full-screen view: the transcript with foldable steps and thinking, an input box for several lines, and cards that ask before commands run or files change. "
             "Enter sends, Alt+Enter or Ctrl+J starts a new line, Esc stops the task, Ctrl+O opens another chat, Ctrl+E shows every step, Ctrl+T shows the thinking, Ctrl+D leaves "
             "(a running task goes on). Type / for the commands: model, effort, permissions, files. In a very small or simple terminal, or with --plain, the chat is line by line.",
             ["zazen", "zazen chat 3f2a", "zazen chat --plain"]),
            ("run", z.cmd_run, "do one task, then exit",
             [A("task", nargs="*", metavar="TASK", help="what to do; - or nothing reads it from standard input"),
              A("-y", "--yes", action="store_true", help="approve every action (commands, file changes) without asking"),
              A("-c", "--chat", metavar="CHAT", help="continue this chat"),
              A("-f", "--file", action="append", default=[], metavar="FILE", help="attach a file (can be repeated)"),
              A("-m", "--mode", choices=["agent", "chat"], default="agent", help="chat: answer only, no tools (default: agent)"),
              NOTHINK,
              A("-q", "--quiet", action="store_true", help="print only the final answer"),
              A("--json", action="store_true", help='print {"chat", "answer", "ok"} at the end')],
             "Thinking and answer appear as they are written; with --quiet or --json only the result is printed. "
             "Without a terminal to ask in (scripts, cron), actions that need approval are refused unless you give --yes. "
             "If the command is ended early, the task is stopped too.",
             ['zazen run "why is nginx failing?"', "git diff | zazen run -q - > review.md",
              'zazen run --yes -f report.pdf "summarise this into summary.md"']),
            ("chats", None, "saved chats", [], "list", []),
            ("chats list", m.chats_list, "recent chats, newest first",
             [A("-n", "--limit", type=int, default=20, metavar="N", help="how many (default: 20)"),
              A("-s", "--search", metavar="TEXT", help="only chats with this in the title or last line"), JSON], "",
             ["zazen chats", "zazen chats list -s nginx"]),
            ("chats show", m.chats_show, "print a chat", [CHAT, JSON], "", ["zazen chats show 3f2a"]),
            ("chats rename", m.chats_rename, "give a chat another title", [CHAT, A("title", metavar="TITLE")], "",
             ['zazen chats rename 3f2a "Nginx fix"']),
            ("chats delete", m.chats_delete, "delete chats",
             [A("chat", nargs="*", metavar="CHAT"), A("--all", action="store_true", help="delete every chat (keeps a backup)"),
              YES], "", ["zazen chats delete 3f2a"]),
            ("chats export", m.chats_export, "save chats to a zip file",
             [A("chat", nargs="*", metavar="CHAT", help="only these (default: all)"),
              A("-o", "--output", metavar="PATH", help="file or folder to write to (default: Downloads or the data folder)")],
             "", ["zazen chats export -o backup.zip"]),
            ("chats undo", m.chats_undo, "take back the last file changes a chat made", [CHAT, YES], "",
             ["zazen chats undo 3f2a"]),
            ("tasks", None, "what is running now", [], "list", []),
            ("tasks list", m.tasks_list, "running chats, sub-tasks and background processes",
             [A("-a", "--all", action="store_true", help="also finished ones"), JSON], "", ["zazen tasks"]),
            ("tasks stop", m.tasks_stop, "stop one", [A("id", metavar="ID")], "", ["zazen tasks stop 3f2a"]),
            ("tasks output", m.tasks_output, "the output of a background process",
             [A("id", metavar="ID"), A("-n", "--lines", type=int, default=100, metavar="N", help="last N lines (default: 100)")],
             "", []),
            ("tasks approve", m.tasks_approve, "allow, once, what a task is waiting to do", [A("id", metavar="ID"), YES], "",
             ["zazen tasks approve 3f2a"]),
            ("tasks deny", m.tasks_deny, "refuse what a task is waiting to do", [A("id", metavar="ID")], "", []),
            ("schedule", None, "tasks that run by themselves", [], "list", []),
            ("schedule list", m.schedule_list, "scheduled tasks and their next run", [JSON], "", ["zazen schedule"]),
            ("schedule add", m.schedule_add, "run a task on a schedule",
             [A("when", metavar="WHEN", help="for example: 'daily 08:00', 'weekdays 8:30am', 'every 2h', 'monthly 1 09:00', "
                "'once 2027-01-15 14:00'"), A("task", metavar="TASK", help="what to do"),
              A("--name", metavar="NAME", help="a short name")],
             "Nobody is asked during a scheduled run, so an action that needs approval waits: see zazen tasks approve.",
             ['zazen schedule add "daily 07:00" "check disk space and the last backup"']),
            ("schedule run", m.schedule_run, "run one now", [A("id", metavar="ID")], "", []),
            ("schedule pause", m.schedule_pause, "stop running it until resumed", [A("id", metavar="ID")], "", []),
            ("schedule resume", m.schedule_resume, "run it again on its schedule", [A("id", metavar="ID")], "", []),
            ("schedule delete", m.schedule_delete, "delete a scheduled task", [A("id", metavar="ID"), YES], "", []),
            ("memory", None, "what Zazen remembers about you and your work", [], "list", []),
            ("memory list", m.memory_list, "everything remembered, or a search",
             [A("-s", "--search", metavar="TEXT", help="search by meaning"), JSON], "", ["zazen memory list -s printer"]),
            ("memory add", m.memory_add, "remember something", [A("text", metavar="TEXT")], "",
             ['zazen memory add "Backups are in /srv/backup"']),
            ("memory delete", m.memory_delete, "forget one item", [A("id", type=int, metavar="ID"), YES], "", []),
            ("playbooks", None, "built-in instructions for kinds of work", [], "list", []),
            ("playbooks list", m.playbooks_list, "all playbooks, and which are off", [JSON], "", []),
            ("playbooks enable", m.playbooks_enable, "use a playbook", [A("name", metavar="NAME")], "", []),
            ("playbooks disable", m.playbooks_disable, "don't use a playbook", [A("name", metavar="NAME")], "", []),
        ]),
        ("Models and settings", [
            ("setup", z.cmd_setup, "download the runtime and a model that suits this computer",
             [A("--wiki", action="store_true", help="also offline Wikipedia (large)"),
              A("--backend", choices=["cuda", "hip", "vulkan", "sycl", "cpu"], help="use this instead of the detected one"),
              YES], "", ["zazen setup"]),
            ("models", None, "the models on this computer", [], "list", []),
            ("models list", m.models_list, "models you can use; * marks the current one", [JSON], "", ["zazen models"]),
            ("models use", m.models_use, "switch to a model", [A("name", metavar="NAME")], "", ["zazen models use qwen3.5-4b"]),
            ("models catalog", m.models_catalog, "models Zazen can download, and whether they fit", [JSON], "", []),
            ("models install", m.models_install, "download a model",
             [A("model", metavar="MODEL", help="an id from the catalog, or an https:// link to a .gguf file"),
              A("--keep-current", action="store_true", help="don't switch to it"),
              A("--no-wait", action="store_true", help="download in the background"), YES], "",
             ["zazen models install qwen3.5-4b"]),
            ("models downloads", m.models_downloads, "downloads in progress",
             [A("--cancel", metavar="ID", help="cancel this one"), JSON], "", []),
            ("models remove", m.models_remove, "remove a model's profile (its file stays)", [A("name", metavar="NAME"), YES],
             "", []),
            ("config", None, "all settings", [], "list", []),
            ("config list", m.config_list, "every setting and its value",
             [A("-s", "--search", metavar="TEXT", help="only names with this in them"), JSON], "Secrets are shown as (hidden).",
             ["zazen config list -s compact"]),
            ("config get", m.config_get, "one setting", [A("key", metavar="KEY"), JSON], "",
             ["zazen config get agent.temperature"]),
            ("config set", m.config_set, "change a setting", [A("key", metavar="KEY"), A("value", metavar="VALUE")],
             "The value must be of the setting's kind: a number, true or false, text, or JSON for a list. Most changes apply to "
             "the next task.", ["zazen config set agent.temperature 0.6"]),
            ("folders", None, "folders the agent may work in", [], "list", []),
            ("folders list", m.folders_list, "the allowed folders", [JSON], "", ["zazen folders"]),
            ("folders add", m.folders_add, "allow a folder and everything in it", [A("dir", metavar="DIR")], "",
             ["zazen folders add ~/projects"]),
            ("folders remove", m.folders_remove, "no longer allow a folder", [A("dir", metavar="DIR")], "", []),
        ]),
        ("Machines", [
            ("machines", None, "Zazen on several machines: one parent, any number of children", [], "list", []),
            ("machines list", m.machines_list, "this machine's role, its paired machines, and others found on the network",
             [JSON], "", ["zazen machines"]),
            ("machines models", m.machines_models, "every model on this machine and its children, with real speeds",
             [A("machine", nargs="?", metavar="MACHINE", help="only this one"), JSON],
             "Speeds are medians of the last real runs there; a model that hasn't run is not measured.",
             ["zazen machines models alpha"]),
            ("machines send", m.machines_send, "on the parent: give a child a task and follow it",
             [A("machine", metavar="MACHINE", help="a paired machine, or auto: Zazen takes a free one"),
              A("task", nargs="*", metavar="TASK", help="what to do; - or nothing reads it from standard input"),
              A("--model", metavar="MODEL", help="one of its models (default: the one it uses now); see zazen machines models"),
              A("--prefer", choices=["fast", "large"], help="with auto: the fastest measured model, or the largest"),
              A("-f", "--file", action="append", metavar="FILE", help="send this file along (repeatable, 200 MB each)"),
              A("--read-only", action="store_true", help="it may look around, but not change anything"),
              A("--minutes", type=int, metavar="N", help="stop it after this long (default: 120)"),
              A("--detach", action="store_true", help="send it and return at once"),
              A("-y", "--yes", action="store_true", help="approve every action without asking"),
              NOTHINK,
              A("-q", "--quiet", action="store_true", help="print only the final answer"),
              A("--json", action="store_true", help='print {"chat", "answer", "ok"} at the end')],
             "The task runs on the child, with its model, files and rules, in a chat you also see here. Approvals are asked here. "
             "Ctrl+C stops it. If the connection breaks the child keeps working, and the parent catches up when it is back.",
             ['zazen machines send alpha "is the disk healthy?"', 'zazen machines send alpha --model qwen4 --detach "test the build in ~/app"',
              'zazen machines send auto --prefer fast -f report.pdf "summarize this"']),
            ("machines files", m.machines_files, "the files a job has on its machine",
             [A("chat", metavar="CHAT", help="the job's chat id here"), JSON],
             "Its working folder there, what you sent with it, and files it changed elsewhere.", ["zazen machines files 7065f789e066"]),
            ("machines fetch", m.machines_fetch, "copy a job's file to this computer",
             [A("chat", metavar="CHAT", help="the job's chat id here"), A("path", metavar="FILE", help="its path there; relative to the job's folder"),
              A("to", nargs="?", metavar="TO", help="a folder or file name here (default: the current folder)"), YES],
             "Only files that belong to the job can be copied.", ["zazen machines fetch 7065f789e066 report.csv ~/Desktop"]),
            ("machines may", m.machines_may, "on a child: what its parent may do here",
             [A("what", nargs="?", choices=["ask", "read-only", "trust"], help="show it when left out"), YES],
             "ask (default): the person at the parent approves commands and file changes. This machine's allowed folders and blocked "
             "commands always apply.", ["zazen machines may read-only"]),
            ("machines role", m.machines_role, "make this machine a parent, a child, or neither",
             [A("role", nargs="?", choices=["off", "parent", "child"], help="show it when left out"),
              A("--name", metavar="NAME", help="what other machines call it (default: the computer's name)"),
              A("--port", type=int, metavar="PORT", help="a child's TCP port (default: 8767)")],
             "Off by default: nothing is announced and no port is open. A child listens on its port, encrypted, and only its "
             "paired parent gets an answer; a firewall must allow the port.", ["zazen machines role parent"]),
            ("machines code", m.machines_code, "on a child: show a code to pair it with",
             [A("--json", action="store_true", help="print JSON instead of text")],
             "Makes this machine a child if it has no role yet.", ["zazen machines code"]),
            ("machines pair", m.machines_pair, "on the parent: pair with a child",
             [A("machine", metavar="MACHINE", help="the name of a found machine, or an address such as 192.168.1.20[:PORT]"),
              A("code", nargs="?", metavar="CODE", help="the code the child shows (asked for when left out)")],
             "Makes this machine the parent if it has no role yet.", ["zazen machines pair alpha"]),
            ("machines remove", m.machines_remove, "on the parent: forget a child", [A("machine", metavar="MACHINE"), YES], "", []),
            ("machines leave", m.machines_leave, "on a child: leave the parent", [YES], "", []),
        ]),
        ("The app", [
            ("status", z.cmd_status, "what is running", [JSON], "Exits with 3 when Zazen isn't running.", []),
            ("doctor", z.cmd_doctor, "check what works, what is missing, and how to fix it", [JSON], "", []),
            ("start", z.cmd_start, "start Zazen in the background", [], "", []),
            ("stop", z.cmd_stop, "stop Zazen", [A("--force", action="store_true", help="even while a task is running")], "", []),
            ("restart", z.cmd_restart, "restart Zazen",
             [A("--force", action="store_true", help="even while a task is running")], "", []),
            ("logs", z.cmd_logs, "the app's log",
             [A("-f", "--follow", action="store_true", help="keep printing new lines"),
              A("-n", "--lines", type=int, default=100, metavar="N", help="last N lines (default: 100)"),
              A("--journal", action="store_true", help="Linux: systemd's log, for when Zazen doesn't start at all")], "",
             ["zazen logs -f"]),
            ("service", z.cmd_service, "start by itself: at boot (Linux) or at sign-in (Windows)",
             [A("what", nargs="?", choices=["on", "off"], help="show it when left out")], "", ["zazen service on"]),
            ("lan", z.cmd_lan, "let other devices use the API and MCP server",
             [A("what", nargs="?", choices=["on", "off"], help="show it when left out"),
              A("--force", action="store_true", help="restart even while a task is running")],
             "Restarts Zazen. Other devices need the token, and the traffic isn't encrypted. The app itself never answers other "
             "devices.", []),
            ("token", z.cmd_token, "the API token other programs need",
             [A("--new", action="store_true", help="make a new one; the old one stops working")], "", []),
            ("web", z.cmd_web, "where to open the full app in a browser", [], "", []),
            ("mcp", z.cmd_mcp, "the MCP server over standard input and output, for MCP clients", [], "", []),
            ("serve", z.cmd_serve, "run Zazen in this terminal", [], "", []),
            ("update", z.cmd_update, "install the newest version (keeps your data)",
             [A("--check", action="store_true", help="only look"),
              A("--rollback", action="store_true", help="go back to the version before")], "", []),
            ("path", z.cmd_path, "Windows: make `zazen` work in every terminal",
             [A("what", nargs="?", choices=["on", "off"], help="show it when left out")], "", []),
        ]),
        ("Help", [
            ("help", z.cmd_help, "help for a command", [A("command", nargs="*", metavar="COMMAND"),
             A("--markdown", action="store_true", help="the whole reference as Markdown")], "",
             ["zazen help", "zazen help models install"]),
            ("docs", m.docs, "read the documentation in the terminal", [A("page", nargs="?", metavar="PAGE")], "",
             ["zazen docs", "zazen docs troubleshooting"]),
            ("completion", z.cmd_completion, "tab completion for your shell",
             [A("shell", choices=["bash", "zsh", "powershell"])], "",
             ['echo \'eval "$(zazen completion bash)"\' >> ~/.bashrc',
              "zazen completion powershell | Out-String | Invoke-Expression"]),
            ("version", z.cmd_version, "the installed version", [], "", []),
        ]),
    ]


def rows(groups):
    return [c for _title, cmds in groups for c in cmds]


def overview(groups):
    out = ["Zazen: an AI agent that runs on your own computer.", "", "  zazen                 chat in the terminal",
           '  zazen run "task"      do one task, then exit']
    for title, cmds in groups:
        out += ["", title + ":"]
        for path, _fn, text, _args, _d, _ex in cmds:
            if " " not in path:
                acts = [p.split()[1] for p, *_ in cmds if p.startswith(path + " ")]
                out.append(f"  {path:<12} {text}" + (f"  [{', '.join(acts)}]" if acts else ""))
    return "\n".join(out + ["", "zazen help COMMAND explains one command. zazen docs opens the manual."])


def _epilog(path, details, examples, actions=()):
    out = []
    if actions:
        out += ["actions:"] + [f"  {p.split()[1]:<10} {t}" for p, t in actions] + \
               ["", f"`zazen {path}` alone means `zazen {path} {details}`."]
    elif details:
        out += textwrap.wrap(details, 96)
    if examples:
        out += ([""] if out else []) + ["examples:"] + ["  " + e for e in examples]
    return "\n".join(out)


def parser(groups):
    fmt = argparse.RawDescriptionHelpFormatter
    top = argparse.ArgumentParser(prog="zazen", usage="zazen [COMMAND] [options]", description=overview(groups),
                                  formatter_class=fmt, add_help=False)
    top.add_argument("-h", "--help", action="help", help=argparse.SUPPRESS)
    top.add_argument("-V", "--version", action="store_true", help=argparse.SUPPRESS)
    subs = {"": top.add_subparsers(dest="cmd", metavar="", help=argparse.SUPPRESS)}
    allrows = rows(groups)
    for path, fn, text, args, details, examples in allrows:
        head, _, name = path.rpartition(" ")
        acts = [(p, t) for p, _f, t, *_ in allrows if p.startswith(path + " ")]
        p = subs[head].add_parser(name, prog=f"zazen {path}", description=text[0].upper() + text[1:] + ".",
                                  epilog=_epilog(path, details, examples, acts), formatter_class=fmt)
        if acts:
            subs[path] = p.add_subparsers(dest="action", metavar="ACTION", help=argparse.SUPPRESS)
        for names, kw in args:
            p.add_argument(*names, **kw)
        p.set_defaults(fn=fn)
    return top


def normalize(argv, groups):
    """Fill in what may be left out: `zazen` = chat, `zazen models` = models list, `zazen chats -n 5` too. Also accepts the
    names some commands had first."""
    argv = list(argv)
    if not argv:
        return ["chat"]
    old = {"roots": "folders", "model": "models"}
    if argv[0] in old:
        argv[0] = old[argv[0]]
        if argv[0] == "models" and len(argv) == 2 and not argv[1].startswith("-"):
            argv.insert(1, "use")
    default = {p: d for p, fn, _t, _a, d, _e in rows(groups) if fn is None}
    if argv[0] in default and (len(argv) == 1 or (argv[1].startswith("-") and argv[1] not in ("-h", "--help"))):
        argv.insert(1, default[argv[0]])
    return argv


def _usage(path, args):
    out = [f"zazen {path}"]
    for names, kw in args:
        flag, n = names[0].startswith("-"), kw.get("nargs")
        val = kw.get("metavar") or ("|".join(kw["choices"]) if kw.get("choices") else names[0].upper())
        if flag:
            opt = names[-1] if kw.get("action") == "store_true" else f"{names[-1]} {val}"
            out.append(f"[{opt}]")
        else:
            out.append(f"[{val}...]" if n == "*" else f"[{val}]" if n == "?" else val)
    return " ".join(out)


def reference(groups):
    """docs/cli.md"""
    out = ["# The zazen command", "",
           "Everything Zazen does from a terminal, on Linux and Windows. This page is made from the command's own help: "
           "`zazen help COMMAND` shows the same text.", "",
           "- `zazen` alone starts a chat. `zazen run \"task\"` does one task and exits.",
           "- Things that can be listed are plural: `zazen chats`, `zazen models`. Without an action they list themselves.",
           "- `--json` gives output for scripts. `--yes` answers the question a command would ask.",
           "- Where a command takes an id, its first few characters are enough.",
           "- On Windows, run `zazen path on` once (`backend\\zazen.cmd path on` in a checkout) so every terminal finds it.", ""]
    for title, cmds in groups:
        out += [f"## {title}", ""]
        for path, fn, text, args, details, examples in cmds:
            if fn is None:
                out += [f"### zazen {path}", "", f"{text[0].upper() + text[1:]}. Alone: `zazen {path} {details}`.", ""]
                continue
            out += [f"{'####' if ' ' in path else '###'} zazen {path}", "", f"{text[0].upper() + text[1:]}."
                    + (f" {details}" if details else ""), "", "```", _usage(path, args), "```", ""]
            opts = [(names, kw) for names, kw in args if kw.get("help")]
            if opts:
                out += [f"- `{', '.join(names) if names[0].startswith('-') else kw.get('metavar') or '|'.join(kw['choices'])}`: "
                        f"{kw['help']}" for names, kw in opts] + [""]
            if examples:
                out += ["Examples:", "", "```", *examples, "```", ""]
    out += ["## Exit codes", "", "| Code | Meaning |", "|---|---|"] + [f"| {c} | {t} |" for c, t in EXIT_CODES]
    out += ["", "## Environment variables", "", "| Name | Meaning |", "|---|---|"] + [f"| `{n}` | {t} |" for n, t in ENV]
    return "\n".join(out) + "\n"


def completion(shell, groups):
    top = [p for p, *_ in rows(groups) if " " not in p]
    acts = {p: [q.split()[1] for q, *_ in rows(groups) if q.startswith(p + " ")] for p in top}
    acts = {p: a for p, a in acts.items() if a}
    if shell == "powershell":
        table_ = "; ".join(f"'{p}' = '{' '.join(a)}'" for p, a in acts.items())
        return f"""Register-ArgumentCompleter -Native -CommandName zazen -ScriptBlock {{
  param($word, $ast, $pos)
  $acts = @{{ {table_} }}
  $w = @($ast.CommandElements | ForEach-Object {{ "$_" }})
  $n = if ($word) {{ $w.Count - 1 }} else {{ $w.Count }}
  $list = if ($n -le 1) {{ '{' '.join(top)}' }} elseif ($n -eq 2) {{ $acts[$w[1]] }} else {{ '' }}
  "$list".Split(' ') | Where-Object {{ $_ -and $_ -like "$word*" }} | ForEach-Object {{
    [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_) }}
}}"""
    cases = "\n".join(f"      {p}) list='{' '.join(a)}';;" for p, a in acts.items())
    pre = "autoload -U +X bashcompinit && bashcompinit\n" if shell == "zsh" else ""
    return f"""{pre}_zazen() {{
  local list='' cur="${{COMP_WORDS[COMP_CWORD]}}"
  if [ "$COMP_CWORD" = 1 ]; then list='{' '.join(top)}'
  elif [ "$COMP_CWORD" = 2 ]; then
    case "${{COMP_WORDS[1]}}" in
{cases}
    esac
  fi
  COMPREPLY=( $(compgen -W "$list" -- "$cur") )
}}
complete -o default -F _zazen zazen"""
