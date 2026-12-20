#!/usr/bin/env bash
# Roll out Nightshift from a laptop to the server. Only committed code is rolled out, and only after green tests.
#
#   bash dev/deploy.sh [--skip-local-tests]
#
# 1. Here: a clean working folder, the main branch, the tests pass (some Linux tests are skipped on a Mac).
# 2. The server has no commits that are missing here (Nightshift tasks make them): otherwise git pull first.
# 3. git push to the server: the project's working folder there updates itself (receive.denyCurrentBranch=updateInstead).
# 4. On the server: the full test run on Linux, then bash deploy/self-update.sh: a check of the new version,
#    a copy of the old one in .previous/, a restart of the service; if it doesn't come up, systemd brings back the old one.
# 5. Waits until the service answers again and shows the version.
# The server comes from git config nightshift.ssh / nightshift.path (dev/setup.sh writes them).
set -euo pipefail
cd "$(dirname "$0")/.."

local_tests=1
for arg in "$@"; do
  case "$arg" in
    --skip-local-tests) local_tests=0 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $arg" >&2; exit 2 ;;
  esac
done

REMOTE=server
BRANCH=main
HOST="$(git config --get nightshift.ssh || true)"
RPATH="$(git config --get nightshift.path || true)"
if [ -z "$HOST" ] || [ -z "$RPATH" ] || ! git remote get-url "$REMOTE" >/dev/null 2>&1; then
  echo "The server is not set up: first run bash dev/setup.sh" >&2
  exit 1
fi
if [ "$(git symbolic-ref --quiet --short HEAD || true)" != "$BRANCH" ]; then
  echo "The $BRANCH branch is rolled out: switch to it (and merge your branch)." >&2
  exit 1
fi
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "There are uncommitted changes: commit them first." >&2
  exit 1
fi

git fetch --quiet "$REMOTE" "$BRANCH"
if ! git merge-base --is-ancestor "$REMOTE/$BRANCH" HEAD; then
  echo "$BRANCH on the server has commits that are missing here (Nightshift tasks made them):" >&2
  git log --oneline "HEAD..$REMOTE/$BRANCH" >&2
  echo "Merge them: git pull --rebase $REMOTE $BRANCH, then run the deploy again." >&2
  exit 1
fi

if [ "$local_tests" = 1 ]; then
  echo "== Tests here"
  .venv/bin/python -m pytest -q -x
fi

REV="$(git rev-parse HEAD)"
echo "== Pushing $(git rev-parse --short HEAD) to the server"
git push "$REMOTE" "HEAD:refs/heads/$BRANCH"

echo "== Tests and the deploy on the server (the tests take a few minutes)"
# shellcheck disable=SC2016 # the shell on the server expands the $ variables
ssh "$HOST" "set -e; cd '$RPATH'
if [ \"\$(git rev-parse HEAD)\" != '$REV' ]; then
  echo 'The working folder on the server did not update to the pushed commit (uncommitted edits there?):' >&2
  git status --short >&2; exit 1
fi
PY=.venv/bin/python; [ -x \"\$PY\" ] || PY=python3
\"\$PY\" -m pytest -q
bash deploy/self-update.sh"

VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' app/__init__.py)"
echo "== Waiting for the service to come up with version $VERSION"
ssh "$HOST" "for i in \$(seq 1 60); do
  v=\"\$(curl -s --max-time 3 http://127.0.0.1:8787/api/me 2>/dev/null || true)\"
  case \"\$v\" in *'\"version\":\"$VERSION\"'*) echo \"Service: \$(systemctl is-active nightshift 2>/dev/null || echo ?), \$v\"; exit 0 ;; esac
  sleep 2
done
echo 'The new version did not answer within 2 minutes. Look at systemctl status nightshift; roll back by hand with bash deploy/rollback.sh' >&2
exit 1"
