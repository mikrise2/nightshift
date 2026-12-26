# Developing Nightshift on a laptop

Claude Code sessions on the Nightshift code can run on your own computer (macOS or Linux) instead of the
server: the server keeps only the project's git repository and the working service. The scheme:

```
laptop: clone ── git push ──▶ server: ~/projects/nightshift (the working folder updates itself)
                                   └─ tests → deploy/self-update.sh → the service in ~/nightshift
```

The repository on the server is the one deploys go through ("server" in the clone). Nightshift tasks on the
server commit to it too, so pull their commits before you start: `git pull` (the main branch already tracks
server). If you publish your copy on GitHub, keep it as `origin` next to `server`.

## 1. ssh access as the nightshift user (once)

The laptop's key goes into the `authorized_keys` of the nightshift user through root (your usual way in):

```bash
ls ~/.ssh/id_ed25519.pub || ssh-keygen -t ed25519          # if the key exists, nothing is created
cat ~/.ssh/id_ed25519.pub | ssh -p <port> root@<server> \
  'install -d -m 700 -o nightshift -g nightshift /home/nightshift/.ssh &&
   cat >> /home/nightshift/.ssh/authorized_keys &&
   chown nightshift:nightshift /home/nightshift/.ssh/authorized_keys &&
   chmod 600 /home/nightshift/.ssh/authorized_keys'
```

And a short name in the laptop's `~/.ssh/config`:

```
Host nightshift
  HostName <server>
  Port <port>
  User nightshift
  ServerAliveInterval 30
```

Check: `ssh nightshift 'git -C projects/nightshift log -1 --oneline'`.

Why nightshift and not root: pushes and deploys must come from the owner of the project files and the
service, otherwise root-owned files appear in the repository and `self-update.sh` can't restart the service.

## 2. Clone and environment

You need git, Python 3.10+ (`brew install python`) and Claude Code (`curl -fsSL https://claude.ai/install.sh | bash`).

```bash
git clone nightshift:projects/nightshift ~/projects/nightshift
cd ~/projects/nightshift
bash dev/setup.sh          # .venv with dependencies and tests, the "server" remote, ssh and push to the server
```

If the ssh name or the path on the server differ: `bash dev/setup.sh <ssh host> <path from the home folder>`.

## 3. Work

```bash
claude                                  # a Claude Code session in the clone's folder; the rules are in CLAUDE.md
.venv/bin/python -m pytest -q           # tests (what needs Linux, cgroups and systemd, is skipped on a Mac)
bash dev/run-local.sh                   # your own Nightshift on http://127.0.0.1:8788 with a fake Claude
bash dev/run-local.sh --real            # the same with the laptop's real Claude Code (uses the subscription)
```

The local instance lives in `.local/` (database, projects, fake sessions), doesn't read the clone's `.env`,
asks for no password (it listens on 127.0.0.1 only) and starts no Telegram bot, so it doesn't get in the way
of the working service. Wipe it: `rm -rf .local`.

## 4. Roll out to the server

```bash
git commit -am "Nightshift X.Y.Z: …"    # only what is committed is rolled out
bash dev/deploy.sh                      # --skip-local-tests if the tests already ran here
```

`dev/deploy.sh` step by step:
1. the main branch, no uncommitted edits, no new commits on the server (otherwise `git pull --rebase`);
2. the tests here;
3. `git push server main`: the server has `receive.denyCurrentBranch=updateInstead`, so the project's
   working folder updates itself; if it has uncommitted edits (a task is running), the push is refused;
4. on the server: the full test run on Linux and `bash deploy/self-update.sh` (a check of the new version,
   a copy of the old one in `.previous/`, a restart; if it doesn't come up within 2 minutes, systemd brings
   back the old one);
5. waits until the service answers with the new version (`/api/me`) and prints `systemctl is-active`.

Roll back by hand: `ssh nightshift 'cd projects/nightshift && bash deploy/rollback.sh'`.

If the repository on the server was recreated, run `bash dev/setup.sh` again: it turns on
`receive.denyCurrentBranch=updateInstead` there (without it a push to the server's current branch is refused).

## Tasks of this project on the laptop (a device)

Besides sessions in the clone, Nightshift itself can hand tasks to the laptop: connect it as a device
(Settings → Devices, see "Devices" in the main README) and in the settings of the Nightshift project set
"Git address for devices" to the server repository as the laptop reaches it (`nightshift:projects/nightshift`
with the ssh name from step 1; the server folder has no origin to take it from). A task chosen to run on the
laptop works in `<--dir>/<folder>`, commits and pushes to the server like `git push server main`, so the
same rule holds: the push is refused while the server's working folder has uncommitted edits.
