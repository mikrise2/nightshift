#!/usr/bin/env bash
# A deploy command for projects that GitHub Actions publishes after a push: push the branch to GitHub
# and wait until the new build shows up on the site.
#
#   bash /home/nightshift/nightshift/deploy/helpers/push-and-wait.sh <branch> <page URL> [minutes] [mark]
#
# "mark" is a regular expression that shows the build version on the page (index.js?v=… by default:
# let your publishing script add a version to the script URL). Runs in the project folder.
set -uo pipefail

BRANCH="${1:?give the branch}"
URL="${2:?give the page URL}"
WAIT_MIN="${3:-20}"
MARK="${4:-index\.js\?v=[0-9A-Za-z]+}"
POLL_SEC="${POLL_SEC:-30}"

mark() { curl -fsS --max-time 20 -H 'Cache-Control: no-cache' "$URL" 2>/dev/null | grep -oE "$MARK" | awk 'NR == 1'; }
# the connection to GitHub from a server sometimes hangs: a short connect timeout and three attempts
if [ -z "${GIT_SSH_COMMAND:-}" ] && [ -z "$(git config --get core.sshCommand)" ]; then
  export GIT_SSH_COMMAND="ssh -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
fi
retry() {
  local i
  for i in 1 2 3; do
    "$@" && return 0
    [ "$i" = 3 ] || { echo "failed, trying again: $*" >&2; sleep "${RETRY_SEC:-5}"; }
  done
  return 1
}

current="$(git symbolic-ref --quiet --short HEAD || true)"
if [ "$current" != "$BRANCH" ]; then
  echo "The project folder is on ${current:+the branch $current}${current:-no branch (detached HEAD)}, but $BRANCH is being published: switch to it first." >&2
  exit 1
fi
retry git fetch --quiet origin "$BRANCH" || { echo "git fetch origin $BRANCH failed" >&2; exit 1; }
behind="$(git rev-list --count "HEAD..origin/$BRANCH")"
if [ "$behind" != 0 ]; then
  echo "$BRANCH on GitHub has $behind commit(s) that are not here: merge them first (git pull), then deploy." >&2
  exit 1
fi
ahead="$(git rev-list --count "origin/$BRANCH..HEAD")"
before="$(mark)"
echo "On the site now: ${before:-no build mark}"
if [ "$ahead" = 0 ]; then
  echo "Everything is on GitHub already: no new commits. If the site didn't update, rerun the publishing in GitHub Actions."
  exit 0
fi
echo "Pushing commits to $BRANCH: $ahead"
git log --oneline "origin/$BRANCH..HEAD"
retry git push origin "HEAD:refs/heads/$BRANCH" || { echo "git push failed" >&2; exit 1; }

echo "Waiting for GitHub Actions to build and publish (up to $WAIT_MIN min)…"
deadline=$(($(date +%s) + WAIT_MIN * 60))
while [ "$(date +%s)" -lt "$deadline" ]; do
  sleep "$POLL_SEC"
  now="$(mark)"
  if [ -n "$now" ] && [ "$now" != "$before" ]; then
    echo "Done: a new build is on the site ($now)."
    exit 0
  fi
done
echo "No new build showed up on the site in $WAIT_MIN min: check GitHub Actions." >&2
exit 1
