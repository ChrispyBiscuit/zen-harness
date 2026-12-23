#!/usr/bin/env bash
# Install Zazen on a headless Ubuntu server, for the current user. Run it again to update or repair.
#
#   bash <(curl -fsSL https://raw.githubusercontent.com/ChrispyBiscuit/zen-harness/main/packaging/linux/install.sh)
#   bash packaging/linux/install.sh [--no-service] [--no-browser] [--with-office] [--no-sudo] [--branch NAME] [--dir DIR]
#
# --no-sudo installs everything that needs no password and prints the one command left for you to run.
#
# What it does (sudo is used only for Ubuntu packages and the browser's system libraries):
#   1. apt: git, bash tools, the Vulkan loader, and Node.js 22 when there is none (to build the web page)
#   2. ~/.local/share/zazen/app       the program (a git clone; the app updates itself from it)
#      ~/.local/share/zazen/venv      its Python 3.13 and packages
#      ~/.local/share/zazen/data      settings, chats, models, logs, and the agent's own Python (data/pyenv)
#      ~/.config/zazen/env            folders and port, shared by the service and the `zazen` command
#      ~/.local/bin/zazen             the command
#   3. a systemd user service that starts at boot
# The model (6-7 GB) is downloaded afterwards by `zazen setup`, which asks first.
set -euo pipefail

SERVICE=1 BROWSER=1 OFFICE=0 ROOTLESS=0 BRANCH="" SRC=""
ROOT="${ZAZEN_HOME:-$HOME/.local/share/zazen}"
REPO="${ZAZEN_REPO:-https://github.com/ChrispyBiscuit/zen-harness.git}"
while [ $# -gt 0 ]; do
  case "$1" in
    --no-service) SERVICE=0 ;;
    --no-browser) BROWSER=0 ;;
    --with-office) OFFICE=1 ;;
    --no-sudo) ROOTLESS=1 ;;
    --branch) BRANCH="$2"; shift ;;
    --dir) ROOT="$2"; shift ;;
    --source) SRC="$2"; shift ;;      # install from this checkout's committed files instead of GitHub
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
die() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = Linux ] || die "This installer is for Linux."
[ "$(id -u)" != 0 ] || [ "${ZAZEN_ALLOW_ROOT:-0}" = 1 ] || die \
  "Run this as the user Zazen should work as, not as root: the agent gets that user's rights. (ZAZEN_ALLOW_ROOT=1 overrides.)"
# shellcheck disable=SC1091
. /etc/os-release
case "${ID:-} ${ID_LIKE:-}" in *ubuntu*|*debian*) ;; *) die "This installer needs Ubuntu or Debian (found ${PRETTY_NAME:-unknown}).";; esac
case "$(uname -m)" in x86_64|aarch64) ;; *) die "Unsupported processor: $(uname -m)";; esac
SUDO=""; [ "$(id -u)" = 0 ] || SUDO=sudo

case "$ROOT" in *[[:space:]\"\$\`\\]*) die "The install folder can't contain spaces or quotes: $ROOT";; /*) ;; *) die "--dir needs a full path";; esac
APP="$ROOT/app" VENV="$ROOT/venv" DATA="$ROOT/data" CONF="${XDG_CONFIG_HOME:-$HOME/.config}/zazen"

say "1/6  Ubuntu packages"
need=()
want() { dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q 'install ok installed' || need+=("$1"); }
for p in git curl ca-certificates python3 pciutils procps libgomp1 libvulkan1 mesa-vulkan-drivers xz-utils; do want "$p"; done
[ "$OFFICE" = 0 ] || want libreoffice-nogui
if [ ${#need[@]} -gt 0 ] && [ "$ROOTLESS" = 1 ]; then
  for c in git curl python3; do command -v "$c" >/dev/null || die "$c is needed first: sudo apt install $c"; done
  echo "Left for you (needs sudo): ${need[*]}"
elif [ ${#need[@]} -gt 0 ]; then
  echo "Installing: ${need[*]}"
  $SUDO apt-get update -qq
  $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "${need[@]}" >/dev/null
fi

say "2/6  The program"
mkdir -p "$ROOT" "$DATA" "$CONF" "$HOME/.local/bin"
chmod 700 "$DATA"                       # chats, the API token and any cloud keys: this user only
if [ -n "$SRC" ]; then
  REPO="$(cd "$SRC" && pwd)"; [ -n "$BRANCH" ] || BRANCH="$(git -C "$REPO" rev-parse --abbrev-ref HEAD)"
fi
BRANCH="${BRANCH:-main}"
if [ -d "$APP/.git" ]; then
  git -C "$APP" fetch --quiet "$REPO" "$BRANCH"
  if [ -n "$(git -C "$APP" status --porcelain --untracked-files=no)" ] && [ ! -f "$DATA/update/state.json" ]; then
    die "$APP has changes that didn't come from Zazen's updater. Commit or move them, then run this again."
  fi
  git -C "$APP" checkout --quiet --force --detach FETCH_HEAD
else
  git clone --quiet --branch "$BRANCH" "$REPO" "$APP"
fi
SHA="$(git -C "$APP" rev-parse HEAD)"
echo "Version $(cat "$APP/VERSION") (${SHA:0:7})"

say "3/6  Python 3.13 and the packages"
if [ ! -x "$VENV/bin/python" ]; then
  # uv fetches a standalone Python 3.13, the version Zazen is tested with (Ubuntu's own differs per release)
  if [ ! -x "$ROOT/uv/bin/uv" ]; then            # its wheel from PyPI, checked against PyPI's hash; needs no pip
    python3 -I - "$ROOT/uv" "$(uname -m)" <<'PY'
import hashlib, io, json, os, sys, urllib.request, zipfile
dest, arch = sys.argv[1:]
files = json.load(urllib.request.urlopen("https://pypi.org/pypi/uv/json", timeout=60))["urls"]
f = next(f for f in files if "manylinux" in f["filename"] and f["filename"].endswith(arch + ".whl"))
data = urllib.request.urlopen(f["url"], timeout=300).read()
if hashlib.sha256(data).hexdigest() != f["digests"]["sha256"]:
    sys.exit("the uv download did not match its checksum")
z = zipfile.ZipFile(io.BytesIO(data))
name = next(n for n in z.namelist() if n.endswith("/scripts/uv"))
os.makedirs(os.path.join(dest, "bin"), exist_ok=True)
out = os.path.join(dest, "bin", "uv")
with open(out + ".new", "wb") as o:
    o.write(z.read(name))
os.chmod(out + ".new", 0o755)
os.replace(out + ".new", out)
PY
  fi
  UV_PYTHON_INSTALL_DIR="$ROOT/python" "$ROOT/uv/bin/uv" venv --quiet --seed --python 3.13 --managed-python "$VENV"
fi
if [ -x "$ROOT/uv/bin/uv" ]; then
  "$ROOT/uv/bin/uv" pip install --quiet --python "$VENV/bin/python" -r "$APP/backend/requirements.txt"
else
  "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check -r "$APP/backend/requirements.txt"
fi
if [ ! -x "$DATA/pyenv/bin/python" ]; then      # what the agent's `python` and `pip install` use
  "$VENV/bin/python" -m venv "$DATA/pyenv"
fi
"$DATA/pyenv/bin/pip" install --quiet --disable-pip-version-check pytest requests ruff

say "4/6  The web page"
node_ok() { command -v node >/dev/null && command -v npm >/dev/null && [ "$(node -p 'process.versions.node.split(".")[0]')" -ge 22 ]; }
if ! node_ok; then
  # Ubuntu's Node is too old for the build: the official one, in Zazen's own folder, checked against its published hash
  if [ ! -x "$ROOT/node/bin/node" ]; then
    case "$(uname -m)" in x86_64) A=x64;; *) A=arm64;; esac
    T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
    curl -fsSL https://nodejs.org/dist/latest-v22.x/SHASUMS256.txt -o "$T/sums"
    F="$(awk '{print $2}' "$T/sums" | grep -E "^node-v22[0-9.]*-linux-$A\.tar\.xz$")"
    curl -fsSL "https://nodejs.org/dist/latest-v22.x/$F" -o "$T/$F"
    (cd "$T" && grep " $F\$" sums | sha256sum --check --quiet) || die "Node.js download did not match its checksum."
    mkdir -p "$ROOT/node"; tar -xJf "$T/$F" -C "$ROOT/node" --strip-components=1
  fi
  export PATH="$ROOT/node/bin:$PATH"
fi
if [ "$(cat "$APP/backend/web_dist/.built" 2>/dev/null || true)" != "$SHA" ]; then
  (cd "$APP/ui" && npm ci --no-audit --no-fund --loglevel=error && npm run build >/dev/null)
  echo "$SHA" > "$APP/backend/web_dist/.built"
fi

if [ "$BROWSER" = 1 ]; then
  say "5/6  The agent's browser (Chromium)"
  [ "$ROOTLESS" = 1 ] || $SUDO env DEBIAN_FRONTEND=noninteractive "$VENV/bin/python" -m playwright install-deps chromium >/dev/null
  "$VENV/bin/python" -m playwright install --no-shell chromium >/dev/null
else
  say "5/6  Browser skipped (--no-browser)"
fi

say "6/6  The command and the service"
set_env() { grep -q "^$1=" "$CONF/env" 2>/dev/null || printf '%s="%s"\n' "$1" "$2" >> "$CONF/env"; }   # yours win
set_env LWS_DATA_DIR "$DATA"
set_env LWS_MODELS_DIR "$DATA/models"
set_env LWS_KIWIX_DIR "$DATA/kiwix"
set_env PATH "$ROOT/node/bin:$HOME/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin:/usr/lib/wsl/lib"
chmod 600 "$CONF/env"
cat > "$HOME/.local/bin/zazen" <<WRAP
#!/usr/bin/env bash
# Zazen's command (written by packaging/linux/install.sh). The folders and port are in $CONF/env.
set -a; . "$CONF/env"; set +a
exec "$VENV/bin/python" "$APP/backend/zazen_cli.py" "\$@"
WRAP
chmod 755 "$HOME/.local/bin/zazen"
# a running Zazen would write its own copy of the settings over the change below when it restarts
if [ "$SERVICE" = 1 ] && XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}" systemctl --user is-active --quiet zazen 2>/dev/null; then
  "$HOME/.local/bin/zazen" stop
fi
# the updater compares against what is installed
(set -a; . "$CONF/env"; set +a; cd "$APP/backend" && "$VENV/bin/python" -c "
import json, os, sys, paths, updater
updater.record_install(sys.argv[1])
branch, p = sys.argv[2], paths.data('settings.json')
s = json.load(open(p, encoding='utf-8')) if os.path.exists(p) else {}
u = s.setdefault('update', {})
if u.get('channel', 'main') != branch:                   # updates follow the branch it was installed from
    u['channel'] = branch
    json.dump(s, open(p, 'w', encoding='utf-8'), indent=1)
" "$SHA" "$BRANCH")

if [ "$SERVICE" = 1 ]; then
  if systemctl --user show-environment >/dev/null 2>&1 || XDG_RUNTIME_DIR="/run/user/$(id -u)" systemctl --user show-environment >/dev/null 2>&1; then
    "$HOME/.local/bin/zazen" service on
    "$HOME/.local/bin/zazen" restart
  else
    echo "No systemd user session here, so no service was set up. Run the server with: zazen serve"
  fi
fi

say "Zazen is installed."
if [ "$ROOTLESS" = 1 ]; then
  echo "One step needs your password. Run it yourself, then: zazen restart"
  cmd=""; [ ${#need[@]} -eq 0 ] || cmd="sudo apt-get install -y --no-install-recommends ${need[*]}"
  [ "$BROWSER" = 0 ] || cmd="${cmd:+$cmd && }sudo $VENV/bin/python -m playwright install-deps chromium"
  echo "  ${cmd:-(nothing left)}"
fi
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "Sign in again (or run: source ~/.profile) so your shell finds the zazen command.";; esac
cat <<'DONE'
Next:
  zazen setup     download the runtime and model for this computer (asks first)
  zazen           chat in this terminal
  zazen web       open the full app from another computer
  zazen doctor    check that everything works
DONE
