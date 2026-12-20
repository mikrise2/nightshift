# Deploys from the server: Nightshift rolls out projects and itself

The owner installs this once, as root (running it again updates the files):

```bash
sudo bash /home/nightshift/nightshift/deploy/server/install-deploy-pipeline.sh
```

## Nightshift itself

- The deploy command of the Nightshift project: `bash deploy/self-update.sh`. Claude tasks roll it out the
  same way.
- The new version is checked separately first: the code compiles and imports, the web UI scripts parse
  (`python -m app.jscheck static/app.js`). The working version is saved in `~/nightshift/.previous/`, then
  the service restarts. Running tasks pause and then go on by themselves.
- If the new version fails within 2 minutes after the deploy, systemd starts `nightshift-rollback.service`
  (OnFailure= fires on every failure; a planned restart doesn't count as one). It brings back `.previous/`
  and starts the service, and Nightshift reports the rollback in the activity log and as a notification.
  Without a fresh deploy, systemd restarts a failed service itself, as before.
- Roll back by hand: `bash deploy/rollback.sh` (as nightshift).
- Only the owner changes the unit file of Nightshift itself.

## Other projects

A project gets a deploy script of its own that runs as root: copy `projects/example.sh`, set its variables
(the working copy, the branch, where the app lives, the service, the health URL, an optional backup command)
and add your steps (dependencies, migrations, built assets). Then install it under a name:

```bash
sudo bash /home/nightshift/nightshift/deploy/server/install-deploy-pipeline.sh myapp=/root/myapp-deploy.sh
```

and set the project's deploy command in Nightshift (the Settings tab of the project):

```bash
bash /home/nightshift/nightshift/deploy/helpers/run-deploy-unit.sh myapp
```

- The "🚀 Deploy" button starts `nightshift-deploy@myapp.service`; the script's log
  (`/var/log/nightshift-deploy/myapp.log`) shows up in Nightshift as the deploy goes, the result is in
  `myapp.json` next to it.
- A check without installing anything: `systemctl start nightshift-deploy@myapp-check.service` (the script
  gets `check` instead of `deploy`).
- The installer copies the script to `/usr/local/lib/nightshift-deploy/projects/myapp.sh`, owned by root:
  edits to your copy take effect when you run the installer again. Scripts installed earlier stay when it
  runs without them.

Projects that GitHub Actions publishes after a push need no rights on the server: their deploy command
can be `bash /home/nightshift/nightshift/deploy/helpers/push-and-wait.sh <branch> <page URL>`. It pushes
the branch and waits until the new build shows up on the site.

A project that only needs its own service restarted can get that right with
`sudo bash deploy/grant-deploy-rights.sh --unit myapp --dir /opt/myapp`. That rule has no caller check:
Claude tasks may restart those units too.

## Who can start a deploy

polkit (`50-nightshift-deploy.rules`) lets the nightshift user only `start` the units
`nightshift-deploy@*.service`, and only if `caller-check` lets the process through:
- the "🚀 Deploy" button: Nightshift runs the deploy command in the `deploy/` cgroup of its service;
- the owner from their console (`sudo -u nightshift systemctl start …`, or as root directly).

It refuses Claude tasks (the `runs/` cgroup) and everything Nightshift runs in `app/`: health checks, git
with the projects' hooks, remote control sessions. A process that moved itself into `deploy/` won't pass
either: its chain of parents must lead to the main process of the service and must not contain Claude Code.
A Claude task or session doesn't change project settings (deploy and check commands): it only proposes them
(`project-config --propose`), and `--apply` refuses them.

This guards against an accidental production deploy from a task; it is not a sandbox: tasks run as the same
user as Nightshift and could get around it on purpose (for example, by changing the code of Nightshift
itself). The scripts that root runs are copied to `/usr/local/lib/nightshift-deploy/` at install time:
changes in the repository take effect only when the owner runs the installer again.
