#!/usr/bin/env bash
# Prepare a clone of Nightshift on a laptop (macOS or Linux) for development. Run it once after git clone
# and again when requirements*.txt changes. Running it again breaks nothing.
#
#   bash dev/setup.sh [ssh host] [path on the server]
#
# The ssh host is a name from ~/.ssh/config that the laptop uses to reach the server as the nightshift user
# (nightshift by default); the path is the project folder on the server, relative to home (projects/nightshift).
# What it does:
#   1. a .venv with the dependencies of the service and the tests (requirements-dev.txt);
#   2. the git remote "server" → the repository on the server (if the clone was made from there, that is already
#      origin, and it is renamed);
#   3. remembers the ssh host and the path for dev/deploy.sh (git config nightshift.ssh / nightshift.path);
#   4. checks ssh to the server and allows a push to the current branch there (receive.denyCurrentBranch=updateInstead);
#   5. checks that Claude Code is installed.
set -euo pipefail
cd "$(dirname "$0")/.."

HOST="${1:-$(git config --get nightshift.ssh || echo nightshift)}"
RPATH="${2:-$(git config --get nightshift.path || echo projects/nightshift)}"

PYTHON="${PYTHON:-python3}"
if ! "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
  echo "Python 3.10+ is needed (now: $("$PYTHON" --version 2>&1 || echo none)). On a Mac: brew install python" >&2
  echo "or point to another one: PYTHON=/path/to/python3 bash dev/setup.sh" >&2
  exit 1
fi
if [ ! -x .venv/bin/python ]; then
  echo "Creating .venv…"
  "$PYTHON" -m venv .venv
fi
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements-dev.txt
echo "Dependencies installed: .venv ($(.venv/bin/python --version))"

git config nightshift.ssh "$HOST"
git config nightshift.path "$RPATH"
url="$HOST:$RPATH"
if git remote get-url server >/dev/null 2>&1; then
  :
elif [ "$(git remote get-url origin 2>/dev/null || true)" = "$url" ]; then
  git remote rename origin server
else
  git remote add server "$url"
fi
git config branch.main.remote server
git config branch.main.merge refs/heads/main
echo "Server: git remote server → $(git remote get-url server)"

# a push to the server's current branch: its working folder updates itself (if it has no uncommitted edits)
if ssh -o BatchMode=yes -o ConnectTimeout=10 "$HOST" \
  "test -d '$RPATH/.git' && git -C '$RPATH' config receive.denyCurrentBranch updateInstead" 2>/dev/null; then
  echo "ssh $HOST: ok, the repository on the server is in place and accepts a push."
else
  echo "Could not reach the server: ssh $HOST (or there is no $RPATH there). How to set it up: dev/README.md, step 1." >&2
fi
if ! command -v claude >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/claude" ]; then
  echo "Claude Code not found. Install it: curl -fsSL https://claude.ai/install.sh | bash" >&2
fi
echo
echo "Done. Tests: .venv/bin/python -m pytest -q · a local Nightshift: bash dev/run-local.sh · roll out: bash dev/deploy.sh"
