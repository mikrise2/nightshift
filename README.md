# Nightshift: a task queue for Claude Code on your own server

Nightshift is a small self-hosted service with a web interface. It keeps a queue of tasks for
**Claude Code** and runs them on your server by itself whenever the subscription limits allow.
Your laptop doesn't need to stay open for that.

- **Projects** are folders or git repositories on the server. Each project has:
  - a checklist of tasks marked done / not done;
  - artifacts: what each task created or changed, with a preview;
  - versions: git tags, the history and a draft of release notes;
  - status: checks of your services, git, statistics.
- **Queue.** Tasks run with the official CLI (`claude -p`). When a limit runs out, the queue
  waits for the reset and goes on by itself.
- **Sessions.** All Claude Code sessions on the server (from `~/.claude/projects`): started in Nightshift,
  over SSH or through Remote Control. You see the conversation, can continue or branch off any session,
  and can start a new one right from the web interface.
- **Questions.** Ask Claude about one session or about a whole project: it only reads (code, git history,
  the project's tasks and sessions) and answers, changing nothing, even while a task works in the project.
- **Claude cloud.** New cloud sessions (claude.ai/code) start through the API trigger of a routine
  (scheduled task). You can write to cloud sessions that are already running with `claude -p --cloud`.
- **Remote Control.** A project shows up as a computer in the Claude app: its sessions are visible
  on all devices, and new ones can be started from your phone.
- **Devices.** Your laptop or desktop can run tasks too: connect it with a token and one command, choose
  on which device a task runs, and follow it on the site as usual. The project's `.env`, the Claude
  sessions and the material from claude.ai stay on the server, so another computer needs no setup. You can
  also see a device's screen and control it from the site, and let Claude take screenshots and use the mouse
  and the keyboard there.
- **Weekly limit protection.** By default the queue doesn't push weekly usage above **90%**.
  If the threshold is reached during a task, the task pauses and after the reset it goes on
  in the same session, from the same place.
- **Paid extra usage** is never used unless you allow it yourself.
- **English or Russian interface** (Settings → Interface).
- **Runs on Linux, macOS and Windows**: in Docker or simply with Python 3.10+.

> Chats, Projects and the list of cloud sessions from claude.ai itself are not pulled in by themselves:
> they have no public API, and the terms of use forbid automating the web interface. Nightshift works
> only through official interfaces: the Claude Code CLI, Remote Control and the API triggers of
> routines. A cloud session from the app can be added by its link so that you can write to it from here.
>
> History comes over with the official data export (claude.ai → Settings → Privacy → Export data):
> `python -m app import-claude-export <folder with the zips> --plan plan.json`. It takes chats, knowledge
> files and project instructions, Claude Code projects (timeline, threads, memory, sessions), chosen memory
> files and links to artifacts. In the newer export format a chat doesn't name its project, so the plan
> (JSON) says which chat comes from which project and where to put it. If the interface password appears
> in the text, the import replaces it with "••••••".

---

## How the limits are kept

Claude Code with `--output-format stream-json` reports the load of the subscription windows itself
(`rate_limit_event`: the 5-hour window, the week, sometimes a separate week per model) and the reset time.
Nightshift reads only this data. It doesn't touch or store your tokens and sign-ins.

| Situation | What the queue does |
|---|---|
| Week ≥ 90% − 2% (threshold − reserve) | Starts no new tasks until the week resets |
| The week reached 90% during a task | Stops it softly (SIGINT) and pauses it until the reset. After the reset it continues the session with `--resume` |
| 5-hour window ≥ 95% | New tasks wait for the window to reset |
| The CLI reported "limit reached" | A pause until the reset time it gave, then it goes on |
| The CLI reported that paid extra usage started | Stops at once |
| No limit data, or it is older than 20 minutes | Before a start it makes a tiny request through the CLI (Haiku, no tools) to learn the current percentages |
| "Allowed hours" are set | Starts tasks only at those hours, at night for example |

**Run despite the thresholds.** The **⚡ Run now** button is on tasks (the project list, the queue,
the task page), on waiting sessions and on unsent cloud messages. Such a run goes first and ignores the
weekly and 5-hour thresholds, even pacing, the allowed hours, the queue pause and "not before"; it doesn't
stop at the weekly threshold. On a running task the same button is called "⚡ Don't stop at the threshold".
Still in force: the real Anthropic limit (then the run waits for the reset), the ban on paid extra usage,
the API credit budget, dependencies, the memory protection, the number of tasks at once and the
"one task per project" rule. The mark is removed when the work is finished, stopped or taken out of the queue.

All thresholds are changed in **Settings**. There is also an even pacing mode: by day d of the
week, no more than d/7 of the threshold. It helps if you don't want to eat the whole week in one night.

**If you have Max or Ultra.** These plans include monthly API credits ($100 / $200). They can be spent
with a key from the Console organization linked to the plan. Set `NIGHTSHIFT_API_KEY`, and in
Settings → Billing choose "API credits first, then the subscription". The queue then spends the credits
first, and the subscription limits stay with you for your usual work.

---

## Installation

You need a server with Linux (macOS or Windows work too), git and internet access.

### Option A. Without Docker (recommended)

Claude works with your tools on the server: Flutter, Node, Python, Docker and so on.

```bash
# 1. Claude Code (the official installer)
curl -fsSL https://claude.ai/install.sh | bash

# 2. Nightshift
git clone https://github.com/mikrise2/nightshift.git ~/nightshift && cd ~/nightshift
cp .env.example .env && nano .env  # set NIGHTSHIFT_PASSWORD and NIGHTSHIFT_PROJECTS_ROOT
./run.sh                            # the first start in a terminal, to see that everything comes up
```

To keep the service running and have it survive a reboot, make it a systemd user service:

```bash
mkdir -p ~/.config/systemd/user
cp deploy/nightshift.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now nightshift
sudo loginctl enable-linger $USER     # so that it runs without an open SSH session
journalctl --user -u nightshift -f    # logs
```

On Windows run `run.ps1`. For autostart, the Task Scheduler with an "At startup" trigger works.

### Option A2. A server where other services already run

The script `deploy/install-server.sh` (run it as root) installs Nightshift carefully:
- a separate user `nightshift` with no sudo and no access to the files and `.env` of other services;
- its own Claude Code for this user only;
- the service `nightshift.service` with limits: little CPU and disk, a memory ceiling of 850 MB, and when
  memory runs short the kernel stops Nightshift first, not its neighbours;
- the web interface on `127.0.0.1` only.

```bash
ssh -t -p <port> root@<server> 'git clone https://github.com/mikrise2/nightshift.git /root/nightshift && bash /root/nightshift/deploy/install-server.sh'
```

The script asks you to sign in to Claude and at the end shows:
- the interface password;
- the SSH tunnel command;
- an SSH key for GitHub: add it to the repository's Deploy keys with write access so that tasks can clone and push.

Running it again updates the code and keeps `.env`, the data and the sign-in. The memory ceiling is set with
the `NS_MEMORY_HIGH` and `NS_MEMORY_MAX` variables.

### Option B. Docker

Isolation: Claude sees only the mounted projects. If tasks need their own tools (the Flutter SDK, Node
and so on), add them to the `Dockerfile`.

```bash
cp .env.example .env && nano .env    # NIGHTSHIFT_PASSWORD, UID/GID (id -u / id -g), PROJECTS_DIR
docker compose up -d --build
docker compose logs -f
```

## Signing in to Claude

Choose one way.

1. **The usual sign-in (recommended).** Over SSH on the server, as the service user, run
   `claude auth login --claudeai` (in Docker: `docker compose exec -it nightshift claude auth login`),
   open the link on your laptop and paste the code. Only this sign-in works for cloud sessions
   and Remote Control.
2. **A long-lived token.** On any computer run `claude setup-token` and put the token into `.env` as
   `CLAUDE_CODE_OAUTH_TOKEN=...` (whole, on one line). Enough for tasks and sessions on the server, but not
   for the cloud and Remote Control. Nightshift doesn't read the token: it only goes into the environment
   of the `claude` process.

Nightshift's own secrets (`NIGHTSHIFT_PASSWORD`, `NIGHTSHIFT_API_KEY`, `NIGHTSHIFT_TELEGRAM_TOKEN`,
`NIGHTSHIFT_WEBHOOK_URL`) get neither into the environment of `claude` and its commands, nor into git (with
its hooks), nor into project checks and deploy commands. But tasks run as the same user as the service and
could read the `.env` file itself if they wanted to.

If the sign-in breaks (it expired, or the token got cut when copying), Nightshift notices the 401 answer,
shows a red banner and holds the queue until the sign-in works again.

On the Overview tab, the Server card shows the Claude Code version and whether it is signed in.

## Access to the web interface

By default the service listens on `127.0.0.1:8787` only, because it can run Claude on your server.
Ways in:

- **An SSH tunnel:** `ssh -L 8787:localhost:8787 user@server`, then http://localhost:8787
- **A reverse proxy with HTTPS.** An example for Caddy:
  ```
  nightshift.example.com {
      reverse_proxy 127.0.0.1:8787
  }
  ```
  Set `NIGHTSHIFT_COOKIE_SECURE=1` in `.env`. The interface is password-protected, but don't expose it
  without HTTPS.

Nightshift is a personal service: it asks search engines not to index it (`robots.txt`, `X-Robots-Tag`,
a robots meta tag), and it accepts connections only from localhost and the proxies in
`NIGHTSHIFT_TRUSTED_PROXIES`. Keep its address to yourself; it is not stored anywhere in the repository.

The interface works on a phone too, so you can check the queue from your mobile.

### Interface language

English by default. **Settings → Interface → Interface language** switches to Russian: the web interface,
the Telegram bot, error messages, the activity log and the texts Nightshift adds to Claude's prompts.
Logs and the command line stay in English.

---

## How to use it

1. **Projects → New project.** Give a name and a folder on the server. If the folder is empty,
   it can be cloned from git right away. The git box is needed for versions and auto-commits.
   A private repository needs an SSH key of the server in its Deploy keys. GitHub gives a deploy key to one
   repository only, so each one gets its own key and a Host alias in `~/.ssh/config` (`Host github-<name>`,
   `HostName github.com`, `IdentityFile ~/.ssh/<name>_ed25519`). The **Create access key** button in the form
   does it for you: give the repository address (`git@github.com:user/repo.git`, an HTTPS link or just
   `user/repo`), and it makes `~/.ssh/<repo>_ed25519`, adds `Host github-<repo>` to `~/.ssh/config`, shows the
   public key with a link to the repository's Settings → Deploy keys and puts `github-<repo>:user/repo.git`
   into the clone field; add the key there (with write access, so that tasks can push) and press
   "Add project". An existing key and alias are reused. Any address works then: nobody can type a
   login, so an HTTPS address is retried over SSH, and a refused SSH address through every alias of its host
   and then over HTTPS (a laptop's credential helper, such as the macOS keychain, may have the login).
   A device gets the server's origin with the alias replaced by the real host (`git@github.com:…`).
2. **Tasks.** Describe what to do the way you would write to Claude in a chat. Options:
   - "Queue right away": the task starts as soon as the limits allow;
   - the **"By hand"** type: a plain checklist item for yourself;
   - under "More options" you can set the model, the effort, a "not before" time
     and a dependency "after task #N";
   - the **🔍 Check what is already done** button (in the project header) is for when a lot was done
     by hand. Claude looks through the project and the server, changing nothing (code, git, services, cron),
     and checks all unfinished tasks, the ones it proposed itself included. What is certainly done is marked
     done; the rest get a note in the list, "partly done / not done / couldn't check", with what it found.
     A done mark can be removed with its checkbox as usual.
3. **Queue.** The order can be changed with the arrows. Every task shows why it waits: a limit, a busy
   project, a dependency or the time. Within one project one task runs at a time.
4. **Task.** Here you see:
   - the live log: Claude's turns, commands, results;
   - the final report and the changed files;
   - the cost at API prices (the CLI estimate) and how many percent of the week the run took.
   The **"Follow up or continue"** field sends the next request into the same session, with the full context.
5. **Artifacts.** Pictures and diagrams first:
   - designs from Claude with canvas snapshots;
   - pictures created by tasks;
   - diagrams, screenshots and illustrations from the repository, by folder. Platform icons, builds
     and service folders are not shown.
   A click opens a picture full screen; the arrows page through them. Next to it, "Documents":
   documents and notes from claude.ai. Code is in "Project files": changes by task, a diff and a browser
   for the whole project. HTML is shown in an isolated sandbox; its scripts can't reach the interface.
6. **Versions.** The draft of release notes is made from the tasks done since the last release.
   The "Create a release" button makes an annotated git tag and, if you want, pushes it to origin.
7. **Status.** In the project settings, set:
   - systemd services;
   - URLs (`https://app.example.com/health`);
   - or a check command.
   Nightshift checks them and tells you if something goes down. Also there:
   - the "Server" card with links and notes;
   - Git with how far it is behind origin;
   - the **"Branches"** card: commits that are not on GitHub, and branches not merged into the main one
     (Claude cloud sessions' too). Each has "Push" and "Merge into main" buttons.
   A merge doesn't touch the project folder if another branch is checked out there. On a conflict the merge
   is aborted, and the "Give it to Claude" button creates a task to resolve it. Branches that are already
   merged (squash included) are not shown. The same, with buttons, is in the "Awaiting a decision" block
   on the Overview.
8. **Project settings → "Set up from a description".** Describe in words where and how the project
   runs on the server. Claude only looks, changes nothing and proposes settings, and you apply them with
   one button. Claude can't change permissions, tools or prompts this way. From the command line:
   `python -m app project-config NAME` (show), `--apply file.json` (write; a Claude task or session can't
   do that, only `--propose`).
9. **Proposed tasks.** At the end of every run (a task or a message in a session) Claude notes new tasks
   it found but didn't do. They appear in the project marked "Proposed by Claude", each with buttons:
   - "Queue";
   - "Accept";
   - "Reject".
   Duplicates of open tasks are filtered out. The request text is in Settings ("New tasks at the end of
   the work"); an empty field turns the feature off.
10. **Deploy.** In the project settings, in the "Deploy" block, set the command that rolls out a new version
    (for example `make deploy` or `bash deploy/self-update.sh`). A **🚀 Deploy** button appears in the project
    header and on the Status tab. The command runs in the project folder as the Nightshift user, without the
    interface password and the service tokens in its environment. The Status tab shows its output and the
    result; success and failure come as notifications. Limits:
    - one deploy of a project at a time;
    - while a task works in the project, the deploy doesn't start, and while a deploy runs, the queue starts
      no tasks in that project;
    - by default the deploy doesn't start while there are uncommitted changes (this can be turned off);
    - if the command runs longer than the time limit (30 minutes by default), it is stopped.
    If the command restarts Nightshift itself (`self-update.sh`), the deploy counts as finished with the
    status "Nightshift restarted".

    **Deploys of other projects that need root.** The service runs as the `nightshift` user with
    `NoNewPrivileges=true`, so it has no `sudo`, and Claude tasks shouldn't get root. A project gets a
    deploy script of its own that runs as root through systemd when you press the button, and Claude tasks
    can't start it: see [deploy/server/README.md](deploy/server/README.md). A project that only needs to
    restart its own service can get exactly that right with one command as root:

    ```bash
    sudo bash deploy/grant-deploy-rights.sh --unit myapp --dir /opt/myapp
    ```

    The script gives the folders to the `nightshift` user and adds a polkit rule by which
    `systemctl start/stop/restart <unit>` works without sudo (polkit goes through D-Bus, and
    `NoNewPrivileges` doesn't get in its way). Installing and editing unit files, `enable` and `daemon-reload`
    stay with the owner: the project's deploy command should only copy files and restart the unit.
    The current rule: `bash deploy/grant-deploy-rights.sh --list`; remove it: `--revoke`.

### Sessions, the cloud and Remote Control

- **Sessions → New session → "On the server".** The session starts outside the queue: it doesn't wait for
  the allowed hours and the queue pause, but checks the limits (the weekly threshold) unless you press
  "⚡ Run now". How many such sessions may run next to the queue is set by "Sessions next to the queue".
  Write the next message at the bottom of the page and Claude continues the same session. The "Branch off"
  box starts a new session with the same context.
- **Questions.** "❓ Ask about this session" under a session: Claude answers in a branch-off, with the whole
  conversation in its context; the session itself stays as it was. "❓ Ask about the project" (the project page,
  or "❓ Ask" in its sessions): a new session in the project folder, where Claude sees the code, the git history,
  the list of the project's Nightshift tasks, its Claude Code sessions (their transcripts are readable) and the
  material from claude.ai. A question is read-only, like "Check what is already done": Claude may read files and
  run `git log/show/diff`, but not edit, run commands, install or go online; there is no auto-commit and no
  proposed tasks, and it doesn't wait for the task running in the project. Its answer is a session: the next
  messages there stay read-only. In Telegram: `/ask` (a question about a project) and "❓ Ask about it" on a session.
- **Sessions started outside Nightshift** (over SSH, through Remote Control) appear in the list by themselves.
  If their folder is not a project yet, it becomes one with the first message.
- **Cloud.** In the project settings, "Claude cloud" block: create a routine on claude.ai/code/routines with
  the project's repository, the prompt from the hint and an API trigger, then paste the Fire URL and the
  token. After that "New session → In the Claude cloud" starts a cloud session; it is visible in
  claude.ai/code and in the app. Messages are sent only when the limits allow.
- **Remote Control.** Turn on Remote Control in the project settings. Once, Claude Code asks for permission
  in a terminal: run `runuser -l nightshift -c 'cd ~/projects && claude remote-control'` on the server,
  answer "y" and press Ctrl+C. When the week reaches the threshold, Nightshift turns Remote Control off until
  the limit resets.

### Devices: tasks on your own computer

A big project (a Godot game, a mobile app with its SDKs) doesn't fit on a small server, but it is still
handy to queue its tasks and watch them on the site. A **device** is a computer with the Nightshift agent:
it asks the server for work, runs `claude -p` in the project's folder on that computer and sends the log
back, so the task, its log, its cost and its result are in Nightshift as for a task on the server.

**Connecting** (once per computer): **Settings → Devices → Add a device**. The page shows the token and a
command to paste into a terminal of the computer, for example on macOS or Linux:

```bash
mkdir -p ~/.nightshift && curl -fsSL -H "Authorization: Bearer nsd_…" https://nightshift.example.com/api/agent/download \
  -o ~/.nightshift/nightshift-agent.pyz && python3 ~/.nightshift/nightshift-agent.pyz connect \
  --server https://nightshift.example.com --token nsd_… --dir ~/nightshift --service
```

- The computer needs Python 3.9+, git and Claude Code signed in there (`claude auth login`, the same account).
- `--dir` is the folder for the projects on this computer; each project goes into its own subfolder.
- `--service` starts the agent with the computer (launchd on macOS, a systemd user service on Linux);
  without it the agent runs in the terminal until Ctrl+C. On Windows the command for PowerShell is next to it.
- The agent only makes outgoing HTTPS requests: nothing has to be opened on the computer. The server has to be
  reachable from it (the HTTPS address of a reverse proxy; an SSH tunnel to the laptop alone won't do).
- The agent updates itself from the server between tasks. A new token (or removing the device) cuts it off.
- Python from python.org on macOS comes without certificates (`CERTIFICATE_VERIFY_FAILED`); the agent then
  takes the trusted roots from the macOS keychain itself (or `certifi`, if installed).

**Where a task runs.** The "Where" field of a new task, the "Where to run" field on the task page (while it
doesn't run) and the default for the project (project settings → "Devices"). A new session can start on a
device too. A task for a device that is offline waits in the queue ("waits for the device … to come online").
The queue's rules hold for devices as well: the limits (it is the same subscription), the pause, the allowed
hours and one task per project at a time. A device runs one task at a time and doesn't take the server's
slots or memory.

**Pausing one machine.** In Settings → Devices every device, and the server itself, has a "❚❚ Pause" button
(the top bar then shows "⏸ Paused: …"). While a machine is paused nothing starts on it — queued tasks, "run
now", session messages — and their reason in the queue says so; a task running there at that moment is stopped
softly and goes back to the queue, and after "▶ Resume" it goes on in the same session. The other machines go on
working. The queue's pause (the button in the top bar) is different: it holds new queued tasks everywhere and
leaves what runs alone.

**What the server keeps, so that changing computers needs no setup:**
- *the code*: the project's git address (origin of the server folder, or the one set in the project
  settings). A device that has no copy yet clones it. After a successful task the device makes the
  auto-commit and pushes it (can be turned off), so the next task can run on another device or on the server;
- *the environment*: project settings → "Environment for devices". It is written to `.env` (or the file
  set there) before every task on a device and added to `.git/info/exclude`, so it never gets into a commit.
  If the file on the device was different, the old one is saved in `<dir>/.nightshift/env-backups/`;
- *the Claude sessions*: after every run the agent uploads the session to the server. A follow-up goes on in
  the same session on any device, and the session is visible on the Sessions page in its project, with the device
  it ran on (the folder inside it is the device's own);
- *the material from claude.ai and the files attached to messages*: they come with each task.

**The project's files on the Artifacts tab.** After a device pushes its commit, the server's own copy of the
project is brought up to it (a fast-forward, only when that copy is clean; a folder the server doesn't have is
never cloned, so big assets stay on the devices). For a project that lives only on a device (the server folder
is empty or missing) the tab reads the files from the device itself: the agent answers with a folder's listing,
a preview, a diff or the pictures, and a file's bytes (up to 15 MB) only when you open it; nothing is stored on
the server. With a device in the project, the tab has a switch "Files from: server / device"; the device has to
be online for it.

If Nightshift restarts (a deploy) while a task runs on a device, the task goes on there and the new process
picks it up. If the device itself goes away (shut down, no network) for more than a couple of minutes, the
task goes back to the queue and continues in the same session when the device is back.

The token gives access only to the agent's side (work for this device, its runs and their sessions), not to the
web interface. Claude on the device works with the rights of the user who started the agent, as on the server.

**The device's screen.** In Settings → Devices each device has the switch "Screen" (off by default). When it is on:
- the "🖥 Screen" button shows the device's screen, refreshed about once a second while the page is open. Click,
  double-click, right-click, drag and scroll right on the picture; click it once and the keys you press go to
  the device (shortcuts like Ctrl+C too). Below are buttons for Esc, Tab, Enter, the arrows, a field for text and
  one for a shortcut such as `cmd+tab` (handy on a phone);
- Claude in a task on that device gets the tools `screenshot`, `click`, `move_mouse`, `drag`, `scroll`,
  `type_text`, `key` and `wait` (an MCP server inside the agent), and its system prompt says when to use them:
  to run and check the app or the game it builds, to look at how something is drawn. Read-only runs (questions,
  checks) never get them.

What the computer needs:
- **macOS**: nothing to install, but the permissions "Screen Recording" and "Accessibility" (System Settings →
  Privacy & Security) for the Python that runs the agent. Run `python3 ~/.nightshift/nightshift-agent.pyz screen-test`
  once in Terminal: it takes a screenshot, moves the mouse to the middle of the screen and prints the path of
  that Python; macOS asks for the permissions on the first try. For the agent started with `--service`, add
  that Python in both lists with the "+" button (Cmd+Shift+G to type the path), then restart the agent:
  `launchctl kickstart -k gui/$(id -u)/com.nightshift.agent`. Text is typed through the clipboard (any
  language and keyboard layout); what the clipboard had is put back.
- **Linux**: an X11 session with `xdotool` and ImageMagick (`sudo apt install xdotool imagemagick`); `scrot`,
  `ffmpeg`, `gnome-screenshot`, `spectacle` or `grim` take the picture as well. Under Wayland xdotool reaches
  only X11 windows: choose an Xorg session at login.
- **Windows**: nothing (PowerShell does it).

Only the main screen is shown. Nothing is recorded or stored on the server: each picture goes straight to the
open page or to Claude.

**Attachments.** Messages in sessions and task follow-ups can carry files up to 25 MB, up to 10 of them:
photos, PDF, Word, Excel, PowerPoint and text. The 📎 button, pasting from the clipboard and drag and drop
all work. Big photos are scaled down in the browser. Text is taken out of office files so that Claude can
read it. Files don't go to cloud sessions.

**Memory and tasks in parallel.** Under systemd with `Delegate=yes` (as `install-server.sh` sets it up) tasks
run in a separate cgroup with a hard memory limit. The limit is "Memory for tasks" in Settings; by default
it is the service limit minus 160 MB, and the rest stays with Nightshift itself.
- When a task runs short of memory, the kernel ends its heaviest process at once: usually tests or a build,
  not Claude itself. Claude sees that the command was killed and can work more frugally.
- The interface, the queue and the rest of the server keep working. The project log notes how many
  processes were ended.
- Processes a task left behind (test databases, servers) are stopped by its cgroup.

Besides that, Nightshift watches the memory:
- The limit comes from `MemoryHigh`/`MemoryMax` in systemd, otherwise it is all the memory of the machine.
- On macOS and Windows (no `/proc` and cgroups) the memory of the machine and the processes of a task
  come from psutil. These systems give no memory pressure numbers, so the stall check below works
  only on Linux.
- A second task starts only while less than "A second task only if less memory is used than, %" is used
  (60% by default).
- If several tasks keep the memory above "Pause when memory runs short" (92%) for longer than ~45 seconds,
  the newest one pauses. It goes on by itself in the same session when memory frees up.
- Without this, two heavy tasks (a build and tests with a database) hit the limit and stand still for hours.
- Sometimes even one task holds the service so that everything waits for memory for more than a minute.
  Then Nightshift ends its heavy processes (tests, databases) at once and stops it with an explanation, so
  that the whole server doesn't hang. You can go on with the "Continue" button when there is more memory,
  or ask Claude to work more frugally.
- When a queue task ends, the processes it left behind are stopped: test databases, servers, helper scripts.

**Auto-commit.** After a successful task Nightshift commits its changes: the task title plus the trailer
`Co-Authored-By: Claude`. The commit is made only if the repository had no uncommitted edits of yours before
the task started, so that they don't get mixed in. Work interrupted by a limit is committed together with its
continuation.

### Permission modes

Tasks run without a person, so by default they use `--permission-mode auto` and
`--permission-prompts none`. That is what the Claude Code documentation suggests for unattended work.
A classifier lets ordinary work in the project folder through and blocks risky things: `curl | bash`,
force push, deploys and mass deletion. Everything that needs approval is denied, so a task doesn't hang.

- Stricter: `acceptEdits` or `dontAsk` plus an allow list in the project's "Allowed tools", for example
  `Bash(npm test)`.
- Turn on `bypassPermissions` only in a Docker container.

### Notifications

Connect the Telegram bot (below) or set `NIGHTSHIFT_WEBHOOK_URL` in `.env`. By default only errors and
Claude's questions come; finished tasks, pauses and waiting for limits can be turned on in "Settings →
Notifications and checks". A conversation started from Telegram always comes there. The texts of Claude's
answers go only to Telegram, never to the webhook. If a task needs an action by hand, Claude writes a
step-by-step guide with the commands: in the report, in a question or in a proposed "by hand" task.

### Telegram bot

To connect: **Settings → Telegram bot**.
1. Create a bot with [@BotFather](https://t.me/BotFather) using `/newbot` and paste its token.
2. Press "Open the bot" and then Start: a one-time link links your chat.

No ports need to be opened: the bot polls Telegram itself. It listens only to the linked person and only in
a private chat. The token and the chat can also be set in `.env` (`NIGHTSHIFT_TELEGRAM_TOKEN`,
`NIGHTSHIFT_TELEGRAM_CHAT_ID`). Nightshift needs a bot of its own: if another program gets the messages of
the same bot, Telegram gives them to only one of them.

What it can do:
- **Errors and results.** Sends an error or Claude's answer with "Continue" and "Answer" buttons.
- **Questions.** If it can't go on without your decision, Claude ends its turn with a question, often with
  options on buttons. A queue task doesn't count as done then: it waits, and so do the tasks that depend on
  it. The answer goes into the same session. The same question is shown in the web interface. If you send the
  task back to the queue without an answer, Claude decides itself. When exactly to ask is set by "When to
  ask questions"; while the bot is not connected, Claude asks no questions.
- **Conversation.** Reply to a bot message about a task and the text goes into its session. For an ordinary
  message the bot asks where to send it.
- **Photos and documents.** Up to 20 MB each (Telegram doesn't give bots bigger files). The caption becomes
  the text of the message, an album becomes one message. A caption can be a command: `/task lay it out from
  the mockup`.
- **Commands.** `/new` a new session, `/task` a task for the queue, `/tasks` and `/sessions` lists with
  buttons (stop, run now, take out of the queue, write), `/status` the queue, the limits and the machines on pause, `/pause` and
  `/resume` pause the queue, `/pausedevice` and `/resumedevice` pause or resume one machine (the server or a
  device, picked with buttons). The text can come right away: `/new fix the sign-in`.
- **Quiet hours.** In "Settings → Notifications and checks → Quiet hours in Telegram" set a time, for example
  `23:00-08:00`: notifications at that time arrive silently (the time zone is from "Schedule").

The bot doesn't transcribe voice messages: a model that understands speech decently needs about 1 GB of
memory, and on a small server it would take that away from the tasks. Dictate with the microphone on your
phone keyboard. The bot takes video and audio only as a file. The conversation with the bot is stored on
Telegram's servers; to keep Claude's answers off them, turn off "Send the text of Claude's answers to
Telegram".

---

## Good to know

- **For personal use only.** Nightshift runs the unmodified official CLI under your own subscription.
  Don't open one instance to other people: by Anthropic's rules every user must work with their own account.
- The limit percentages come from what the CLI reports. If the CLI didn't send them (an old version or a
  sign-in with an API key), the queue waits by default. This can be changed in Settings.
- Usage is still shared with your usual work in Claude. If you work in the app a lot during the day, the
  queue sees it and hits the threshold sooner.
- A limit check is a real request, if a minimal one. It is made only before a task starts, if the data is
  stale, and not more than once in 3 minutes.

## Updating Nightshift (deploy)

The steps:
1. Commit the changes in the Nightshift project folder on the server.
2. Run `bash deploy/self-update.sh` as the `nightshift` user.

The script:
- copies the committed code into the working folder of the service;
- updates the dependencies if needed;
- asks the service to restart (`python -m app reload`).

The **🚀 Deploy** button does the same if the Nightshift project has a deploy command, for example
`.venv/bin/python -m pytest -q && bash deploy/self-update.sh`: the tests run first, and the rollout happens
only if they pass.

Running tasks pause and go on by themselves after the start, in the same sessions. The unit file needs
`Restart=always`: the service exits by itself and systemd starts it again.

Insurance against a bad rollout:
- Before the switch the new version is checked separately: the code compiles and imports, and the web
  interface scripts (`static/*.js`) parse: `node --check`, and without Node (servers often have none) a check
  that brackets, strings and comments are closed. If that fails, the working version is not touched.
- The working version is saved in `~/nightshift/.previous/`.
- If the new version fails within 2 minutes after the deploy, systemd starts `nightshift-rollback.service`.
  It brings back the previous version and starts the service, and Nightshift reports the rollback in the
  activity log and as a notification.
- Roll back by hand: `bash deploy/rollback.sh`.

The rollback, and button deploys of other projects that need root (a backup, an install, migrations), are
installed by the owner once: `sudo bash deploy/server/install-deploy-pipeline.sh`. Details are in
[deploy/server/README.md](deploy/server/README.md).

## Troubleshooting

| Symptom | What to check |
|---|---|
| "Claude Code: not found" | `which claude`; set `NIGHTSHIFT_CLAUDE_BIN` in `.env` |
| "Sign-in: not signed in" | the section "Signing in to Claude" |
| The queue says "No limit data" | update Claude Code (`claude update`) and press "Refresh" in the limits card |
| A task fails with "No conversation found" when continuing | Claude's sessions are kept in `~/.claude`; in Docker that is the `claude-home` volume, don't delete it |
| Forgot the password | set `NIGHTSHIFT_PASSWORD` in `.env` and restart |
| Tasks "hang" for hours, the log doesn't move | the service memory is at its limit (`systemctl status nightshift`, the Memory line). Check the memory settings, lower "Tasks at once" or raise `MemoryHigh` |

The data lives in `data/`: the database `nightshift.db` and the run logs `logs/run-*.ndjson`.
This folder is enough for a backup.

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest -q              # the tests use a CLI emulator, tests/fake_claude.py
```

The structure: FastAPI + SQLite. The interface is a single `static/app.js` with no build step.
The scheduler is `app/scheduler.py`, the limit logic `app/usage.py`, the CLI calls `app/claude_cli.py`.
Interface texts go through `tr()`; the Russian translations are in `app/i18n_ru.py` and `static/ru.js`
(see CLAUDE.md).

**On your laptop** (when the server lacks space or resources for Claude sessions): a clone from the server,
a local instance with a fake Claude and a rollout with one command: tests here, a push, tests on the server,
`deploy/self-update.sh` there. Step by step: [dev/README.md](dev/README.md).

## License

[MIT](LICENSE)
