#!/usr/bin/env bash
# Install Nightshift on a Linux server with systemd (Debian/Ubuntu) where other services already run,
# for example a small VPS next to your own apps. Run it as root from the unpacked folder:
#
#   bash deploy/install-server.sh
#
# What it does:
#   * creates a separate user nightshift (no sudo, no access to other services and their .env files);
#   * installs Claude Code for it with the official installer, and Nightshift into /home/nightshift/nightshift;
#   * sets up nightshift.service with limits: Nightshift gets little CPU/IO, has its own memory ceiling,
#     and when memory runs short the kernel stops it first, not its neighbours;
#   * the web UI listens on 127.0.0.1 only: reach it through an SSH tunnel.
# Running it again updates the code and keeps .env, the data and the Claude sign-in.
#
# Parameters as environment variables: NS_USER, NS_HOST, NS_PORT, NS_PUBLIC_URL, NS_TRUSTED_PROXIES,
# NS_MEMORY_HIGH, NS_MEMORY_MAX, NS_TZ, NS_SET_PASSWORD=1 (change the password on a repeated install).
set -euo pipefail

NS_USER="${NS_USER:-nightshift}"
NS_HOST="${NS_HOST:-127.0.0.1}"          # "::" listens on IPv6 too (for a proxy that connects over IPv6)
NS_PORT="${NS_PORT:-8787}"
NS_PUBLIC_URL="${NS_PUBLIC_URL:-}"       # https://… the public address (turns on the secure cookie)
NS_TRUSTED_PROXIES="${NS_TRUSTED_PROXIES:-}"  # proxy networks that may connect (besides localhost)
NS_MEMORY_HIGH="${NS_MEMORY_HIGH:-650M}"
NS_MEMORY_MAX="${NS_MEMORY_MAX:-850M}"
NS_TZ="${NS_TZ:-$(cat /etc/timezone 2>/dev/null || echo UTC)}"
NS_UNIT_DIR="${NS_UNIT_DIR:-/etc/systemd/system}"
NS_SKIP_SYSTEMD="${NS_SKIP_SYSTEMD:-0}"   # for tests of the installer only
NS_CLAUDE_INSTALL="${NS_CLAUDE_INSTALL:-curl -fsSL https://claude.ai/install.sh | bash}"

SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"
NS_HOME="/home/$NS_USER"
APP_DIR="$NS_HOME/nightshift"

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33m[!] %s\033[0m\n' "$*"; }
as_user() { runuser -l "$NS_USER" -c "$1"; }

[ "$(id -u)" -eq 0 ] || { echo "Run it as root."; exit 1; }
[ -f "$SRC_DIR/app/main.py" ] || { echo "No Nightshift code next to the script ($SRC_DIR)."; exit 1; }
if [ "$NS_SKIP_SYSTEMD" != "1" ] && ! command -v systemctl >/dev/null; then
  echo "systemd is needed."; exit 1
fi

say "Server resources now"
free -m 2>/dev/null || true
df -h / 2>/dev/null | tail -1 || true
avail_mb=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 0)
if [ "${avail_mb:-0}" -gt 0 ] && [ "$avail_mb" -lt 700 ]; then
  warn "Only ${avail_mb} MB free. Nightshift is limited to ${NS_MEMORY_MAX}, but long tasks may hit the ceiling."
fi

say "Packages"
missing=()
command -v git >/dev/null || missing+=(git)
command -v curl >/dev/null || missing+=(curl)
command -v ssh-keygen >/dev/null || missing+=(openssh-client)
python3 -c 'import venv, ensurepip' 2>/dev/null || missing+=(python3-venv)
if [ ${#missing[@]} -gt 0 ]; then
  echo "Installing: ${missing[*]}"
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${missing[@]}"
else
  echo "Everything needed is there."
fi
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || { echo "Python 3.10+ is needed."; exit 1; }

say "User $NS_USER"
if id "$NS_USER" >/dev/null 2>&1; then
  echo "Already exists."
else
  useradd --create-home --shell /bin/bash "$NS_USER"
  echo "Created. It has no sudo and no access to the files of other services."
fi
install -d -o "$NS_USER" -g "$NS_USER" -m 755 "$NS_HOME/projects"
install -d -o "$NS_USER" -g "$NS_USER" -m 700 "$APP_DIR"

say "Nightshift code → $APP_DIR"
tar -C "$SRC_DIR" --exclude=./.env --exclude=./data --exclude=./.venv --exclude=./projects \
    --exclude='*/__pycache__' --exclude=./.pytest_cache -cf - . | tar -C "$APP_DIR" -xf -
chown -R "$NS_USER:$NS_USER" "$APP_DIR"
chmod 700 "$APP_DIR"   # the database and the task logs are hidden from other users of the server

say "Python environment"
as_user "cd '$APP_DIR' && python3 -m venv .venv && .venv/bin/pip install -q --upgrade pip && .venv/bin/pip install -q -r requirements.txt"

say "Claude Code for $NS_USER"
if [ -x "$NS_HOME/.local/bin/claude" ]; then
  echo "Already installed (it updates itself)."
else
  as_user "$NS_CLAUDE_INSTALL"
fi
as_user "'$NS_HOME/.local/bin/claude' -v" || warn "claude did not start: check the installation."

say "Settings"
envfile="$APP_DIR/.env"
[ -f "$envfile" ] || touch "$envfile"
chown "$NS_USER:$NS_USER" "$envfile"
chmod 600 "$envfile"
# Values go through the environment, not arguments: that way they don't show in the process list.
set_env() {
  NS_KEY="$1" NS_VALUE="$2" python3 - "$envfile" <<'PY'
import os, sys
path, key, value = sys.argv[1], os.environ["NS_KEY"], os.environ["NS_VALUE"]
lines = open(path, encoding="utf-8").read().splitlines()
out, done = [], False
for line in lines:
    if line.split("=", 1)[0].strip() == key:
        if not done:
            out.append(f"{key}={value}")
            done = True
        continue
    out.append(line)
if not done:
    out.append(f"{key}={value}")
open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")
PY
}
set_env NIGHTSHIFT_HOST "$NS_HOST"
set_env NIGHTSHIFT_PORT "$NS_PORT"
set_env NIGHTSHIFT_PROJECTS_ROOT "$NS_HOME/projects"
set_env NIGHTSHIFT_CLAUDE_BIN "$NS_HOME/.local/bin/claude"
set_env TZ "$NS_TZ"
[ -n "$NS_PUBLIC_URL" ] && set_env NIGHTSHIFT_PUBLIC_URL "$NS_PUBLIC_URL"
case "$NS_PUBLIC_URL" in https://*) set_env NIGHTSHIFT_COOKIE_SECURE 1 ;; esac
[ -n "$NS_TRUSTED_PROXIES" ] && set_env NIGHTSHIFT_TRUSTED_PROXIES "$NS_TRUSTED_PROXIES"

new_password=""
if ! grep -q '^NIGHTSHIFT_PASSWORD=' "$envfile" || [ "${NS_SET_PASSWORD:-0}" = "1" ]; then
  password=""
  if [ -t 0 ]; then
    while :; do
      echo
      echo "Password for the web UI (input is hidden; Enter generates a random one):"
      read -r -s p1 || p1=""
      echo
      [ -z "$p1" ] && break
      if [ ${#p1} -lt 10 ]; then echo "At least 10 characters are needed."; continue; fi
      echo "Repeat the password:"
      read -r -s p2 || p2=""
      echo
      if [ "$p1" = "$p2" ]; then password="$p1"; break; fi
      echo "The passwords didn't match, once more."
    done
  fi
  if [ -z "$password" ]; then
    password="$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
    new_password="$password"
  fi
  set_env NIGHTSHIFT_PASSWORD "$password"
  echo "The password is saved in $envfile (mode 600)."
  unset password p1 p2
fi

# Signing in to Claude: a full "claude auth login" (needed for cloud sessions and Remote Control too).
# A token from "claude setup-token" in .env works as well, but only for tasks and sessions on the server.
logged_in() {
  as_user "env -u CLAUDE_CODE_OAUTH_TOKEN $NS_HOME/.local/bin/claude auth status" 2>/dev/null \
    | python3 -c 'import sys, json; sys.exit(0 if json.load(sys.stdin).get("loggedIn") else 1)' 2>/dev/null
}
if ! grep -q '^CLAUDE_CODE_OAUTH_TOKEN=' "$envfile" && ! logged_in; then
  if [ -t 0 ]; then
    echo
    echo "Claude sign-in for the user $NS_USER: open the link, sign in, paste the code (Enter without a code skips it)."
    as_user "cd ~ && $NS_HOME/.local/bin/claude auth login --claudeai" || warn "The sign-in is not finished: repeat it later (see the summary)."
  else
    warn "Claude on the server is not signed in: run the script with \"ssh -t\" or sign in later (see the summary)."
  fi
fi
chown "$NS_USER:$NS_USER" "$envfile"
chmod 600 "$envfile"

say "SSH key for GitHub (so that tasks can clone and push your repositories)"
if [ ! -f "$NS_HOME/.ssh/id_ed25519" ]; then
  as_user "install -d -m 700 ~/.ssh && ssh-keygen -q -t ed25519 -N '' -C 'nightshift@$(hostname)' -f ~/.ssh/id_ed25519"
fi
as_user "touch ~/.ssh/known_hosts && (grep -q '^github.com' ~/.ssh/known_hosts || ssh-keyscan -t ed25519 github.com >> ~/.ssh/known_hosts 2>/dev/null) || true"
as_user "git config --global user.name >/dev/null || git config --global user.name 'Nightshift'; git config --global user.email >/dev/null || git config --global user.email 'nightshift@$(hostname)'"

if [ "$NS_SKIP_SYSTEMD" = "1" ]; then
  unit_path="$NS_UNIT_DIR/nightshift.service"
else
  unit_path="/etc/systemd/system/nightshift.service"
fi
say "systemd service ($unit_path)"
mkdir -p "$(dirname "$unit_path")"
cat > "$unit_path" <<EOF
[Unit]
Description=Nightshift, a task queue for Claude Code
After=network-online.target
Wants=network-online.target

[Service]
User=$NS_USER
Group=$NS_USER
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/python -m app
Environment=PATH=$NS_HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
Environment=PYTHONUNBUFFERED=1
Restart=always
RestartSec=10
# A running task gets a signal for a soft stop and goes on after the restart
KillMode=mixed
TimeoutStopSec=90
# Claude tasks run in their own cgroup with a separate memory limit (Nightshift sets it up itself)
Delegate=yes
# The neighbouring services matter more: Nightshift and every command it starts get little CPU and disk
# and their own memory ceiling, and when memory runs short the kernel stops them first.
Nice=10
CPUWeight=20
IOWeight=20
MemoryHigh=$NS_MEMORY_HIGH
MemoryMax=$NS_MEMORY_MAX
MemorySwapMax=0
OOMScoreAdjust=900
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
EOF

if [ "$NS_SKIP_SYSTEMD" != "1" ]; then
  systemctl daemon-reload
  systemctl enable nightshift >/dev/null 2>&1
  systemctl restart nightshift
  sleep 4
  if systemctl is-active --quiet nightshift && curl -fsS "http://127.0.0.1:$NS_PORT/api/me" >/dev/null; then
    echo "The service is running (port $NS_PORT, address $NS_HOST)."
  else
    warn "The service did not answer. Logs: journalctl -u nightshift -n 50"
  fi
  if [ -r /sys/fs/cgroup/cgroup.controllers ] && ! grep -qw memory /sys/fs/cgroup/cgroup.controllers; then
    warn "The cgroup memory controller is not available: the memory ceiling doesn't apply, but the priority when memory runs short (OOMScoreAdjust) works."
  fi
fi

say "Done"
if [ -n "$new_password" ]; then
  echo "Password for the web UI (saved in $APP_DIR/.env):"
  echo "    $new_password"
fi
if [ -n "$NS_PUBLIC_URL" ]; then
  echo
  echo "Address: $NS_PUBLIC_URL"
fi
cat <<EOF

Through an SSH tunnel: on your computer
    ssh -p <SSH port> -N -L $NS_PORT:127.0.0.1:$NS_PORT root@<server address>
and in the browser http://localhost:$NS_PORT

If the Claude sign-in is not done: "runuser -l $NS_USER -c 'claude auth login --claudeai'"
and then "systemctl restart nightshift".

GitHub access for tasks: add this key to the repository (Settings → Deploy keys,
"Allow write access" ticked) or to your GitHub account:
EOF
cat "$NS_HOME/.ssh/id_ed25519.pub"
cat <<EOF

Logs: journalctl -u nightshift -f
Remove completely: systemctl disable --now nightshift && rm $unit_path && userdel -r $NS_USER
EOF
