#!/usr/bin/env bash
# Run without Docker on Linux and macOS: creates .venv, installs the dependencies and starts the service.
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
if [ ! -x .venv/bin/python ]; then
  "$PYTHON" -m venv .venv
fi
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example: set NIGHTSHIFT_PASSWORD in it and start again." >&2
fi

if ! command -v claude >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/claude" ]; then
  echo "Claude Code not found. Install it: curl -fsSL https://claude.ai/install.sh | bash" >&2
fi

exec .venv/bin/python -m app
