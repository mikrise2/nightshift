#!/usr/bin/env bash
# Give Nightshift exactly the rights a simple deploy of another project on this server needs.
# The server OWNER runs it as root (the nightshift service runs with NoNewPrivileges=true and has no sudo,
# and that is right: Claude tasks must not get root).
#
#   sudo bash deploy/grant-deploy-rights.sh --unit myapp-web --unit myapp-worker --dir /opt/myapp
#
# What it does:
#   --unit NAME   a polkit rule: the service user may start/stop/restart/reload this unit with systemctl
#                 (polkit works over D-Bus, so NoNewPrivileges doesn't get in its way). enable/disable,
#                 daemon-reload and edits of unit files in /etc/systemd/system stay with root.
#   --dir PATH    a folder the deploy puts files into is given to the service user (chown -R).
#   --user NAME   the service user (nightshift by default).
#   --list        show the current rule and exit.
#   --revoke      remove the polkit rule (folder ownership is not given back: chown them yourself).
#
# The list of units is given in full every time: the rule is rewritten with what is passed now.
# Unlike deploy/server/ (nightshift-deploy@.service), this rule has no caller check: Claude tasks may
# restart these units too.
set -euo pipefail

RULES=/etc/polkit-1/rules.d/49-nightshift-deploy.rules
USER_NAME=nightshift
UNITS=()
DIRS=()
MODE=grant

while [ $# -gt 0 ]; do
  case "$1" in
    --unit) UNITS+=("$2"); shift 2 ;;
    --dir) DIRS+=("$2"); shift 2 ;;
    --user) USER_NAME="$2"; shift 2 ;;
    --list) MODE=list; shift ;;
    --revoke) MODE=revoke; shift ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $1 (see --help)" >&2; exit 2 ;;
  esac
done

if [ "$MODE" = list ]; then
  cat "$RULES" 2>/dev/null || echo "No rule ($RULES)."
  exit 0
fi
if [ "$(id -u)" != 0 ]; then
  echo "Root is needed: sudo bash $0 ..." >&2
  exit 1
fi
if [ "$MODE" = revoke ]; then
  rm -f "$RULES"
  echo "The rule $RULES is removed."
  exit 0
fi
id "$USER_NAME" >/dev/null 2>&1 || { echo "No user $USER_NAME" >&2; exit 1; }
[ ${#UNITS[@]} -gt 0 ] || [ ${#DIRS[@]} -gt 0 ] || { echo "Give at least one --unit or --dir (see --help)" >&2; exit 2; }

if [ ${#UNITS[@]} -gt 0 ]; then
  command -v pkaction >/dev/null || { echo "polkit is not installed (apt install polkitd)" >&2; exit 1; }
  js_units=""
  for u in "${UNITS[@]}"; do
    case "$u" in *.service|*.socket|*.timer|*.target|*.path) ;; *) u="$u.service" ;; esac
    if ! [[ "$u" =~ ^[A-Za-z0-9@._:-]+$ ]]; then echo "Odd unit name: $u" >&2; exit 2; fi
    [ "$u" = nightshift.service ] && { echo "nightshift.service doesn't belong here: Nightshift rolls itself out with self-update.sh" >&2; exit 2; }
    js_units="$js_units\"$u\", "
  done
  install -d -m 755 /etc/polkit-1/rules.d
  tmp="$(mktemp)"
  cat >"$tmp" <<EOF
// Made by nightshift/deploy/grant-deploy-rights.sh: Nightshift may restart these units for a deploy.
polkit.addRule(function(action, subject) {
  if (subject.user !== "$USER_NAME" || action.id !== "org.freedesktop.systemd1.manage-units") return;
  var units = [${js_units%, }];
  var verbs = ["start", "stop", "restart", "try-restart", "reload", "reload-or-restart", "reload-or-try-restart"];
  if (units.indexOf(action.lookup("unit")) >= 0 && verbs.indexOf(action.lookup("verb")) >= 0)
    return polkit.Result.YES;
});
EOF
  install -m 644 "$tmp" "$RULES"
  rm -f "$tmp"
  # polkitd rereads rules.d by itself; older versions need a restart
  systemctl try-reload-or-restart polkit.service 2>/dev/null || true
  echo "polkit rule: $USER_NAME may restart ${UNITS[*]} ($RULES)."
fi

for d in "${DIRS[@]}"; do
  case "$d" in /|/etc*|/usr*|/bin*|/sbin*|/lib*|/var|/home|/root*|/boot*) echo "Refusing to give away $d" >&2; exit 2 ;; esac
  mkdir -p "$d"
  chown -R "$USER_NAME:$USER_NAME" "$d"
  chmod -R go+rX,go-w "$d"
  echo "The folder $d now belongs to $USER_NAME."
done

if [ ${#UNITS[@]} -gt 0 ]; then
  u="${UNITS[0]}"; case "$u" in *.*) ;; *) u="$u.service" ;; esac
  echo "Check (restarts $u):  sudo -u $USER_NAME systemctl restart $u && systemctl is-active $u"
fi
