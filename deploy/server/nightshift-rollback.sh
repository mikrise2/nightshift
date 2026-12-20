#!/usr/bin/env bash
# A rollback of Nightshift when a new version fails. systemd starts it (OnFailure= of nightshift.service) on every
# failure of the service: systemd 255 calls OnFailure= even when it restarts the service itself (Restart=always).
# A planned restart (`python -m app reload`) does not count as a failure. install-deploy-pipeline.sh puts it into
# /usr/local/lib/nightshift-deploy/, owned by root.
#
# If there was a deploy just now (.deploy-pending exists: the service removes it after 2 minutes of work) and the
# previous version is saved (.previous/), it brings that back, leaves data/rollback.json (the service reports the
# rollback at start) and starts the service again. Without a fresh deploy systemd restarts the service itself; if
# the service is stuck in the failed state (systemd no longer restarts it), it starts it, at most once in 15 minutes.
#
# Nightshift's files are changed as the service user; only systemctl runs as root.
set -uo pipefail

NS_USER="${NS_USER:-nightshift}"
APP="${NIGHTSHIFT_APP_DIR:-/home/$NS_USER/nightshift}"
SYSTEMCTL="${SYSTEMCTL:-systemctl}"
STAMP="${NS_RESTART_STAMP:-/run/nightshift-autorestart}"

log() { echo "$(date -Is) nightshift-rollback: $*"; }
as_ns() {
  if [ "$(id -u)" = 0 ] && [ "$(id -un)" != "$NS_USER" ]; then
    runuser -u "$NS_USER" -- "$@"
  else
    "$@"
  fi
}

if as_ns test -f "$APP/.deploy-pending" && as_ns test -d "$APP/.previous/app"; then
  from="$(as_ns cat "$APP/.deployed-rev" 2>/dev/null || echo "?")"
  to="$(as_ns cat "$APP/.previous/REV" 2>/dev/null || echo "?")"
  log "version $from does not start after the deploy: bringing back $to"
  if ! as_ns bash -c '
      set -e
      cd "$1"
      rm -rf app static
      cp -a .previous/app .
      if [ -d .previous/static ]; then cp -a .previous/static .; fi
      if [ -f .previous/requirements.txt ]; then cp -a .previous/requirements.txt .; fi
      echo "$3" > .deployed-rev
      rm -f .deploy-pending
      mkdir -p data
      printf "{\"from\": \"%s\", \"to\": \"%s\", \"at\": \"%s\"}\n" "$2" "$3" "$(date -Is)" > data/rollback.json
    ' _ "$APP" "$from" "$to"; then
    log "could not bring back the previous version: the owner is needed"
    exit 1
  fi
  "$SYSTEMCTL" reset-failed nightshift.service
  "$SYSTEMCTL" start nightshift.service
  log "the previous version $to is started"
  exit 0
fi

if ! "$SYSTEMCTL" is-failed --quiet nightshift.service; then
  log "the service failed without a fresh deploy: systemd restarts it itself"
  exit 0
fi
now="$(date +%s)"
if [ -f "$STAMP" ] && [ $((now - $(stat -c %Y "$STAMP"))) -lt 900 ]; then
  log "the service did not come up again and there was no fresh deploy: waiting for the owner (journalctl -u nightshift)"
  exit 1
fi
touch "$STAMP"
log "the service failed without a fresh deploy and systemd does not restart it: starting it once more"
"$SYSTEMCTL" reset-failed nightshift.service
"$SYSTEMCTL" start nightshift.service
