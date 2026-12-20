#!/usr/bin/env bash
# A deploy command for the "🚀 Deploy" button: start the server deploy nightshift-deploy@<name>.service
# (the owner installs it: deploy/server/install-deploy-pipeline.sh <name>=<script>) and show its log as it goes.
#
#   bash /home/nightshift/nightshift/deploy/helpers/run-deploy-unit.sh myapp
#
# The exit code is the success or failure of the deploy itself.
set -uo pipefail

NAME="${1:?give what to roll out (for example, myapp)}"
UNIT="nightshift-deploy@$NAME.service"
BASE="${NAME%-check}"
LOG="${2:-/var/log/nightshift-deploy/$BASE.log}"

if ! systemctl cat "$UNIT" >/dev/null 2>&1; then
  echo "The server has no $UNIT: the owner must install the pipeline once:" >&2
  echo "  sudo bash /home/nightshift/nightshift/deploy/server/install-deploy-pipeline.sh $BASE=/path/to/deploy-script.sh" >&2
  exit 1
fi

started() { systemctl show -p InactiveExitTimestampMonotonic --value "$UNIT" 2>/dev/null; }
before="$(started)"
systemctl start "$UNIT" &
starter=$!
while kill -0 "$starter" 2>/dev/null && [ "$(started)" = "$before" ]; do sleep 0.5; done
if [ "$(started)" != "$before" ]; then
  tail -n +1 -F --pid="$starter" "$LOG" 2>/dev/null  # the unit's own log, until systemctl returns
else
  echo "$UNIT did not start: not showing the log below, it is from the previous deploy."
fi
wait "$starter"
code=$?
if [ "$code" != 0 ]; then
  echo
  echo "The deploy failed (systemctl start $UNIT → code $code). Details are in the log above and in journalctl -u $UNIT."
fi
exit "$code"
