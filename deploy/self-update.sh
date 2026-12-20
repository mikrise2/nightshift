#!/usr/bin/env bash
# Roll out Nightshift from this folder (a git clone of the project) into the running service on the same server.
# Run it as the user Nightshift runs as (on a server: nightshift): from a Claude task in the Nightshift
# project or with the "🚀 Deploy" button (the project's deploy command: bash deploy/self-update.sh).
#
# 1. The code must be committed: exactly what is in the commit is rolled out.
# 2. The new version is checked separately first (it compiles and imports); the working one is not touched.
# 3. The working version is saved in .previous/ for a rollback.
# 4. The code is copied into the service folder ($NIGHTSHIFT_APP_DIR, ~/nightshift by default); .env and data stay.
# 5. The service restarts: running tasks (including the one that started the deploy) pause and go on by
#    themselves after the start, in the same session.
# 6. If the new version doesn't last a couple of minutes (the service fails at start), systemd starts
#    nightshift-rollback.service: it brings back .previous/ and starts the service again (deploy/server/).
#    Roll back by hand: bash deploy/rollback.sh
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP="${NIGHTSHIFT_APP_DIR:-$HOME/nightshift}"
PY="$APP/.venv/bin/python"

if [ "$SRC" = "$(cd "$APP" 2>/dev/null && pwd)" ]; then
  echo "This is the folder of the running service itself: run the script from a clone of the project." >&2
  exit 1
fi
if [ ! -x "$PY" ]; then
  echo "No service found in $APP (no .venv). Set the folder in NIGHTSHIFT_APP_DIR." >&2
  exit 1
fi
cd "$SRC"
if ! git diff --quiet || ! git diff --cached --quiet; then
  echo "There are uncommitted changes: commit them first." >&2
  exit 1
fi
REV="$(git rev-parse --short HEAD)"
STAGE="$APP/.deploy-stage"
rm -rf "$STAGE"
mkdir -p "$STAGE"
trap 'rm -rf "$STAGE"' EXIT
git archive --format=tar HEAD | tar -C "$STAGE" -xf -

# dependencies before the switch: the new version needs them at once, and extra ones don't bother the old one
old_req="$(sha256sum "$APP/requirements.txt" 2>/dev/null | cut -d' ' -f1 || true)"
new_req="$(sha256sum "$STAGE/requirements.txt" | cut -d' ' -f1)"
if [ "$old_req" != "$new_req" ]; then
  echo "requirements.txt changed: installing dependencies…"
  "$APP/.venv/bin/pip" install -q -r "$STAGE/requirements.txt"
fi

echo "Checking the new version $REV…"
if ! "$PY" - "$STAGE" <<'EOF'
import compileall
import sys

stage = sys.argv[1]
if not compileall.compile_dir(f"{stage}/app", quiet=1):
    sys.exit("the code does not compile")
sys.path.insert(0, stage)
import app.main  # noqa: E402,F401 — everything the service imports at start

try:
    from app import jscheck  # noqa: E402 — the version being rolled out checks its own web UI scripts
except ImportError:
    jscheck = None
if jscheck is not None:
    import pathlib

    for script in sorted(pathlib.Path(stage, "static").glob("*.js")):
        try:
            jscheck.check(script)
        except jscheck.JSError as exc:
            sys.exit(f"static/{script.name} does not parse, the web UI would be blank: {exc}")
EOF
then
  echo "The new version failed the check: the working one is untouched, the deploy is cancelled." >&2
  exit 1
fi

# the working version goes to .previous/ (one, the latest)
PREV="$APP/.previous"
rm -rf "$PREV.new"
mkdir "$PREV.new"
for item in app static requirements.txt; do
  if [ -e "$APP/$item" ]; then cp -a "$APP/$item" "$PREV.new/"; fi
done
cat "$APP/.deployed-rev" >"$PREV.new/REV" 2>/dev/null || echo "?" >"$PREV.new/REV"
rm -rf "$PREV"
mv "$PREV.new" "$PREV"

# the switch: app and static as a whole (no leftovers of deleted files), the rest on top
rm -rf "$APP/app" "$APP/static"
(cd "$STAGE" && tar -cf - .) | tar -C "$APP" -xf -
echo "$REV" >"$APP/.deployed-rev"
date +%s >"$APP/.deploy-pending"  # the service removes the mark after a couple of minutes without failures

rm -rf "$STAGE"
trap - EXIT
echo "Code $REV copied to $APP (the previous version is in .previous/). Restarting Nightshift…"
cd "$APP"
exec "$PY" -m app reload "deploy $REV"
