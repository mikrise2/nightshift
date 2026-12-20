#!/usr/bin/env bash
# Run Nightshift from this clone on a laptop: look at the web UI and check changes by hand.
# A separate instance: its own data and projects in .local/, port 8788 (8787 is usually taken by an SSH tunnel to
# the server), no password (it listens on 127.0.0.1 only). The working service on the server, its database and its
# Telegram bot are not touched.
#
#   bash dev/run-local.sh          # with a fake Claude (tests/fake_claude.py): no subscription use
#   bash dev/run-local.sh --real   # with the laptop's real Claude Code: tasks use your subscription
#
# The fake understands words in the task text: TURNS:5 SLOW:1 WRITE:file FAIL REJECT BIGWEEK (see tests/fake_claude.py).
# Another port: NIGHTSHIFT_PORT=8790 bash dev/run-local.sh. To wipe everything local: rm -rf .local
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"

mode=fake
for arg in "$@"; do
  case "$arg" in
    --real) mode=real ;;
    --fake) mode=fake ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $arg (there are --real and --fake)" >&2; exit 2 ;;
  esac
done
if [ ! -x .venv/bin/python ]; then
  echo "No .venv: first run bash dev/setup.sh" >&2
  exit 1
fi

LOCAL="$ROOT/.local"
mkdir -p "$LOCAL/data" "$LOCAL/projects"
# The .env in the clone's root is not read: it may hold the server's tokens (a second bot on the same token would get in the way)
touch "$LOCAL/env"
export NIGHTSHIFT_ENV_FILE="$LOCAL/env"
export NIGHTSHIFT_DATA_DIR="$LOCAL/data"
export NIGHTSHIFT_PROJECTS_ROOT="$LOCAL/projects"
export NIGHTSHIFT_HOST=127.0.0.1
export NIGHTSHIFT_PORT="${NIGHTSHIFT_PORT:-8788}"
export NIGHTSHIFT_AUTH="${NIGHTSHIFT_AUTH:-0}"
export NIGHTSHIFT_CGROUPS=0
unset NIGHTSHIFT_TELEGRAM_TOKEN NIGHTSHIFT_TELEGRAM_CHAT_ID NIGHTSHIFT_WEBHOOK_URL NIGHTSHIFT_PUBLIC_URL

if [ "$mode" = fake ]; then
  mkdir -p "$LOCAL/fake/claude-home"
  export NIGHTSHIFT_CLAUDE_BIN="$ROOT/tests/fake_claude.py"
  export FAKE_CLAUDE_STATE="$LOCAL/fake/state.json"
  export FAKE_CLAUDE_SESSIONS="$LOCAL/fake/sessions"
  export CLAUDE_CONFIG_DIR="$LOCAL/fake/claude-home"  # "Sessions" shows only fake ones, not your real ones
  chmod +x "$NIGHTSHIFT_CLAUDE_BIN"
  echo "Mode: a fake Claude (no subscription use). The real Claude: the --real flag."
else
  echo "Mode: the real Claude Code of this computer: tasks from the queue use your subscription."
fi
echo "Nightshift (development): http://127.0.0.1:$NIGHTSHIFT_PORT · data: .local/ · stop: Ctrl+C"
exec .venv/bin/python -m app
