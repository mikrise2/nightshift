#!/usr/bin/env bash
# Bring back the previous version of Nightshift (the one self-update.sh saved in .previous/) and restart the service.
# Run it as the service user (on a server: nightshift): bash deploy/rollback.sh
set -euo pipefail

APP="${NIGHTSHIFT_APP_DIR:-$HOME/nightshift}"
PREV="$APP/.previous"
if [ ! -d "$PREV/app" ]; then
  echo "There is no previous version ($PREV): nothing to roll back to." >&2
  exit 1
fi
from="$(cat "$APP/.deployed-rev" 2>/dev/null || echo "?")"
to="$(cat "$PREV/REV" 2>/dev/null || echo "?")"
rm -rf "$APP/app" "$APP/static"
cp -a "$PREV/app" "$APP/"
if [ -d "$PREV/static" ]; then cp -a "$PREV/static" "$APP/"; fi
if [ -f "$PREV/requirements.txt" ]; then cp -a "$PREV/requirements.txt" "$APP/"; fi
echo "$to" >"$APP/.deployed-rev"
rm -f "$APP/.deploy-pending"
echo "Brought back $to instead of $from. Restarting Nightshift…"
cd "$APP"
exec "$APP/.venv/bin/python" -m app reload "rollback $from → $to"
