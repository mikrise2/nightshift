#!/usr/bin/env bash
# An example server deploy for nightshift-deploy@<name>.service. Copy it out of the repository, set the
# variables below for your project and install it as root (the installer makes a root-owned copy):
#
#   sudo bash /home/nightshift/nightshift/deploy/server/install-deploy-pipeline.sh myapp=/root/myapp-deploy.sh
#
# The project's deploy command in Nightshift then is
#   bash /home/nightshift/nightshift/deploy/helpers/run-deploy-unit.sh myapp
# and the "🚀 Deploy" button starts this script through systemd, as root, with its log shown as it goes.
#
#   example.sh deploy   fetch the branch, back up, install, restart, check the health URL
#   example.sh check    everything except the backup and the install: what would change
#
# Git runs as the Nightshift user in its working copy of the project; the archive is unpacked safely.
set -uo pipefail

MODE="${1:-deploy}"
NAME=myapp                                   # the name in nightshift-deploy@<name>.service
NS_USER=nightshift
REPO=/home/$NS_USER/projects/myapp           # Nightshift's working copy of the project
BRANCH=main                                  # what is rolled out: origin/$BRANCH
PROD=/opt/myapp/app                          # where the app runs
PREV=/opt/myapp/app.prev                     # the previous version, for a rollback by hand
SERVICE=myapp.service
HEALTH=http://127.0.0.1:8000/health          # must answer 2xx after the restart
BACKUP_CMD=""                                # for example /usr/local/bin/myapp-backup; empty: no backup
LOGDIR=/var/log/nightshift-deploy
LOG=$LOGDIR/$NAME.log                        # run-deploy-unit.sh shows this file while the deploy runs
STATUS=$LOGDIR/$NAME.json

install -d -m 750 -o root -g "$NS_USER" "$LOGDIR"
: >"$LOG"
chown root:"$NS_USER" "$LOG"
chmod 640 "$LOG"
exec >>"$LOG" 2>&1

WORK="$(mktemp -d "/root/$NAME-deploy.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
REV=""
step() { echo; echo "== $*"; }
status() {
  python3 - "$STATUS" "$1" "$MODE" "$REV" "${2:-}" <<'PY'
import datetime, json, sys
path, status, mode, rev, error = sys.argv[1:6]
json.dump({"status": status, "mode": mode, "rev": rev or None, "error": error or None,
           "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds")}, open(path, "w"))
PY
  chown root:"$NS_USER" "$STATUS"; chmod 640 "$STATUS"
}
fail() { echo; echo "ERROR: $*"; status failed "$*"; exit 1; }
as_ns() { runuser -u "$NS_USER" -- env HOME="/home/$NS_USER" "$@"; }
git_ns() { as_ns git -C "$REPO" "$@"; }
fetch() {  # the connection to GitHub sometimes hangs: a short connect timeout and three attempts
  local i
  for i in 1 2 3; do
    as_ns env GIT_SSH_COMMAND="ssh -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4" \
      git -C "$REPO" fetch --quiet origin "$BRANCH" && return 0
    echo "git fetch failed (attempt $i of 3)"
    sleep 5
  done
  return 1
}

echo "Deploy of $NAME ($MODE), $(date -Is)"
status running

step "Code: $BRANCH from GitHub"
fetch || fail "git fetch from GitHub failed"
REV="$(git_ns rev-parse "origin/$BRANCH")" || fail "no origin/$BRANCH"
echo "Rolling out $(git_ns log -1 --format='%h %s' "$REV")"
if [ -f "$PROD/.deployed-rev" ]; then
  was="$(cat "$PROD/.deployed-rev")"
  echo "In production now: $(git_ns log -1 --format='%h %s' "$was" 2>/dev/null || echo "$was")"
  echo "New commits: $(git_ns rev-list --count "$was..$REV" 2>/dev/null || echo '?')"
fi

step "Release"
git_ns archive --format=tar "$REV" >"$WORK/code.tar" || fail "git archive failed"
python3 - "$WORK" <<'PY' || fail "the archive did not unpack"
import pathlib, sys, tarfile
work = pathlib.Path(sys.argv[1])
(work / "release").mkdir()
with tarfile.open(work / "code.tar") as tar:
    tar.extractall(work / "release", filter="data")
PY
echo "Files that change: $(diff -rq "$PROD" "$WORK/release" -x .env -x .deployed-rev 2>/dev/null | wc -l)"

if [ "$MODE" = check ]; then
  status checked
  echo
  echo "Check finished: nothing was installed."
  exit 0
fi

if [ -n "$BACKUP_CMD" ]; then
  step "Backup"
  $BACKUP_CMD || fail "the backup failed"
fi

step "Saving the current version for a rollback ($PREV)"
rm -rf "$PREV"
if [ -d "$PROD" ]; then cp -a "$PROD" "$PREV" || fail "could not save the current version"; fi

step "Installing"
install -d "$PROD"
cp -a "$WORK/release/." "$PROD/" || fail "copying failed"
echo "$REV" >"$PROD/.deployed-rev"
# Add your project's steps here: dependencies, migrations, built assets, file owners…

step "Restart"
systemctl restart "$SERVICE" || fail "systemctl restart failed"
ok=0
for _ in $(seq 1 30); do
  if curl -fsS --max-time 5 "$HEALTH" >/dev/null 2>&1; then ok=1; break; fi
  sleep 2
done
[ "$ok" = 1 ] || fail "the service does not answer at $HEALTH (the previous version is in $PREV; journalctl -u $SERVICE)"

status ok
echo
echo "Done: in production $(git_ns log -1 --format='%h %s' "$REV")."
