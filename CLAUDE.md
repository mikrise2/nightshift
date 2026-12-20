# Nightshift: rules for working on the code

A task queue service for Claude Code: FastAPI + SQLite, the web UI is a single `static/app.js` with no build
step. How it works and all its features: README.md. Code, comments, commits and the interface are in English;
the interface also has a Russian translation.

## Interface language

- Every text a person sees (the web UI, the Telegram bot, error messages, the activity log, the texts Nightshift
  adds to Claude's prompts) goes through `tr()`: `app/i18n.py` in Python, `tr()` in `static/app.js`. The English
  text itself is the key: `tr("Task not found")`, `tr("{name}: deploy succeeded", name=...)`.
- Add the Russian translation with it: `app/i18n_ru.py` for Python, `static/ru.js` for the web UI.
  `tests/test_i18n.py` fails when a key has no translation or the placeholders differ.
- Logs and the command line (`python -m app …`) stay in English only.
- Texts stored in the database (wait reasons, task titles) may be in either language: code that looks for
  them matches both.

## Where this session runs

- **On the server** (the folder `/home/nightshift/projects/nightshift`, a task from Nightshift): the nightshift
  service runs next to it (its code in `~/nightshift`, its data in `data/` there). Roll out with
  `bash deploy/self-update.sh`.
- **On a laptop** (a clone, see dev/README.md): there is no service here. Roll out with `bash dev/deploy.sh`
  (a push to the server, the tests there, `deploy/self-update.sh` there). To look at the web UI:
  `bash dev/run-local.sh` (a separate instance on 127.0.0.1:8788, data in `.local/`, a fake Claude).
  Before work: `git pull`, since tasks on the server commit to main too.

## Rules

- Tests: `.venv/bin/python -m pytest -q` (on the server `python3 -m pytest -q` works in a task's environment).
  Tests that need Linux (/proc, cgroups, systemd, GNU coreutils) are skipped on a Mac (`LINUX_ONLY`); on the
  server dev/deploy.sh runs all of them before a rollout.
- Only committed code with green tests is rolled out. Commit message: `Nightshift X.Y.Z: what changed`; the
  version is in `app/__init__.py`.
- Don't stop or restart the service around the deploy scripts (systemctl, kill); don't touch `data/` and
  `.env` of the working service.
- What needs root (systemd unit files, packages, `deploy/server/`) is done by the owner: changes in
  `deploy/server/` take effect only when they run `install-deploy-pipeline.sh` again.
- The server is short of disk, memory and CPU: don't run heavy things there (builds, big dependencies).
- The repository is public: no personal data in it (real host names, domains, other projects' paths, tokens,
  passwords).
