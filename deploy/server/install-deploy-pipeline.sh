#!/usr/bin/env bash
# Install what lets Nightshift roll out projects and itself. The owner runs it as root:
#
#   sudo bash /home/nightshift/nightshift/deploy/server/install-deploy-pipeline.sh [name=/path/to/deploy.sh ...]
#
# Running it again is safe (it updates the files). It installs root-owned copies that neither Nightshift
# nor Claude tasks can change:
#   /usr/local/lib/nightshift-deploy/            run, caller-check, nightshift-rollback.sh
#   /usr/local/lib/nightshift-deploy/projects/   one deploy script per project: name=script installs
#                                                <name>.sh (see projects/example.sh); installed ones stay
#   /etc/systemd/system/nightshift-deploy@.service            a project deploy (the "🚀 Deploy" button)
#   /etc/systemd/system/nightshift-rollback.service           a rollback of Nightshift if a new version won't start
#   /etc/systemd/system/nightshift.service.d/rollback.conf    when to run the rollback
#   /etc/polkit-1/rules.d/50-nightshift-deploy.rules          the nightshift user may start deploys,
#                                                             but not from Claude tasks
set -euo pipefail

if [ "$(id -u)" != 0 ]; then
  echo "Root is needed: sudo bash $0" >&2
  exit 1
fi
SRC="$(cd "$(dirname "$0")" && pwd)"
LIB=/usr/local/lib/nightshift-deploy

projects=()
for arg in "$@"; do
  name="${arg%%=*}"
  script="${arg#*=}"
  case "$arg" in *=*) ;; *) echo "Expected name=script, got: $arg" >&2; exit 2 ;; esac
  case "$name" in ''|-*|*[!a-z0-9-]*|*-check) echo "Invalid deploy name: $name (a-z, 0-9 and -; not ending in -check)" >&2; exit 2 ;; esac
  [ -f "$script" ] || { echo "No such script: $script" >&2; exit 2; }
  projects+=("$name=$script")
done

install -d -m 755 -o root -g root "$LIB" "$LIB/projects"
for f in run caller-check nightshift-rollback.sh; do
  install -m 755 -o root -g root "$SRC/$f" "$LIB/$f"
done
for item in ${projects[@]+"${projects[@]}"}; do
  install -m 755 -o root -g root "${item#*=}" "$LIB/projects/${item%%=*}.sh"
done
install -m 644 -o root -g root "$SRC/nightshift-deploy@.service" /etc/systemd/system/nightshift-deploy@.service
install -m 644 -o root -g root "$SRC/nightshift-rollback.service" /etc/systemd/system/nightshift-rollback.service
install -d -m 755 /etc/systemd/system/nightshift.service.d
install -m 644 -o root -g root "$SRC/nightshift-rollback.conf" /etc/systemd/system/nightshift.service.d/rollback.conf
install -d -m 755 /etc/polkit-1/rules.d
install -m 644 -o root -g root "$SRC/50-nightshift-deploy.rules" /etc/polkit-1/rules.d/50-nightshift-deploy.rules
install -d -m 750 -o root -g nightshift /var/log/nightshift-deploy
systemctl daemon-reload
systemctl try-reload-or-restart polkit.service 2>/dev/null || true
echo "Done:"
installed="$(cd "$LIB/projects" && ls -1 -- *.sh 2>/dev/null | sed 's/\.sh$//' | tr '\n' ' ')"
if [ -n "$installed" ]; then
  echo "  project deploys: $installed"
  echo "  start one: systemctl start nightshift-deploy@<name>.service (a check without installing: @<name>-check)"
  echo "  the project's deploy command in Nightshift: bash /home/nightshift/nightshift/deploy/helpers/run-deploy-unit.sh <name>"
else
  echo "  no project deploys yet: run again with name=/path/to/deploy.sh (see deploy/server/projects/example.sh)"
fi
echo "  Nightshift rollback: systemctl cat nightshift-rollback.service"
