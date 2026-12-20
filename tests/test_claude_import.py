"""Material from claude.ai: bundle import (artifacts, docs, tasks) and the official data export."""
import json
import subprocess
import sys
import zipfile
from pathlib import Path

from conftest import make_repo


def create_project(client, env, name):
    path = make_repo(env["projects"] / name.lower())
    r = client.post("/api/projects", json={"name": name, "path": str(path)})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def run_cli(env, *args, extra_env=None):
    proc = subprocess.run([sys.executable, "-m", "app", *args], cwd=str(env["root"]), capture_output=True, text=True,
                          env={**env["os_env"], "NIGHTSHIFT_DATA_DIR": str(env["cfg"].data_dir), **(extra_env or {})})
    assert proc.returncode == 0, proc.stderr + proc.stdout
    return json.loads(proc.stdout)


def test_bundle_import(client, env, tmp_path):
    pid = create_project(client, env, "Alpha")
    bundle = tmp_path / "bundle"
    (bundle / "files").mkdir(parents=True)
    (bundle / "files/doc.md").write_text("# Checklist\n\n- [ ] **First.** Do it\n- [x] Second", encoding="utf-8")
    (bundle / "files/canvas.json").write_text(json.dumps({"boards": {"Main.dc.html": {"title": "Main"}}}))
    (bundle / "files/Main.dc.html").write_text("<x-dc><div>UI</div></x-dc>")
    manifest = {
        "items": [
            {"kind": "doc", "source_id": "artifact:doc1", "title": "Checklist", "url": "https://claude.ai/artifact/X",
             "project": "Alpha", "files": {"doc.md": "files/doc.md"}, "meta": {"file": "doc.md"}},
            {"kind": "design", "source_id": "artifact:design1", "title": "New UI", "project": "Alpha",
             "files": {"canvas.json": "files/canvas.json", "source/Main.dc.html": "files/Main.dc.html"},
             "meta": {"boards": [{"file": "Main.dc.html", "title": "Main"}]}},
        ],
        "tasks": [
            {"project": "Alpha", "source_id": "artifact:doc1:1", "title": "First", "prompt": "Do it", "status": "todo"},
            {"project": "Alpha", "source_id": "artifact:doc1:2", "title": "Second", "prompt": "", "status": "done"},
            {"project": "No such project", "source_id": "x:1", "title": "?", "prompt": ""},
        ],
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False))
    stats = run_cli(env, "import-claude-bundle", str(bundle))
    assert stats == {"items": 2, "tasks": 2, "tasks_updated": 0, "tasks_closed": 0, "skipped": 1}

    items = client.get(f"/api/claude?project_id={pid}").json()["items"]
    assert {i["kind"] for i in items} == {"doc", "design"}
    doc = next(i for i in items if i["kind"] == "doc")
    detail = client.get(f"/api/claude/{doc['id']}").json()
    assert detail["text"].startswith("# Checklist") and detail["url"] == "https://claude.ai/artifact/X"
    design = client.get(f"/api/claude/{next(i['id'] for i in items if i['kind'] == 'design')}").json()
    assert design["canvas"]["boards"]["Main.dc.html"]["title"] == "Main"
    assert client.get(f"/api/claude/{design['id']}/file", params={"path": "source/Main.dc.html"}).json()["text"].startswith("<x-dc>")
    assert client.get(f"/api/claude/{design['id']}/file", params={"path": "../../etc/passwd"}).status_code == 404

    tasks = client.get(f"/api/projects/{pid}/tasks").json()["tasks"]
    assert sorted((t["title"], t["status"], t["kind"]) for t in tasks) == [("First", "todo", "manual"), ("Second", "done", "manual")]
    # re-import: no duplicates, and a status changed in Nightshift stays
    first = next(t for t in tasks if t["title"] == "First")
    client.post(f"/api/tasks/{first['id']}/done", json={"done": True})
    run_cli(env, "import-claude-bundle", str(bundle))
    tasks = client.get(f"/api/projects/{pid}/tasks").json()["tasks"]
    assert len(tasks) == 2 and all(t["status"] == "done" for t in tasks)
    assert len(client.get(f"/api/claude?project_id={pid}").json()["items"]) == 2

    # a later check closes a task that is still open, with the evidence in its text
    manifest["tasks"].append({"project": "Alpha", "source_id": "artifact:doc1:3", "title": "Third", "prompt": "",
                              "priority": 5})
    (bundle / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False))
    run_cli(env, "import-claude-bundle", str(bundle))
    third = next(t for t in client.get(f"/api/projects/{pid}/tasks").json()["tasks"] if t["title"] == "Third")
    assert third["status"] == "todo" and third["priority"] == 1
    manifest["tasks"][-1].update(status="done", verified=True, prompt="Done: commit abc", done_at="2026-11-14T10:00:00Z")
    manifest["tasks"][0].update(status="todo", verified=True)  # never reopens
    (bundle / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False))
    stats = run_cli(env, "import-claude-bundle", str(bundle))
    assert stats["tasks_closed"] == 1 and stats["tasks_updated"] == 2
    tasks = {t["title"]: t for t in client.get(f"/api/projects/{pid}/tasks").json()["tasks"]}
    assert tasks["Third"]["status"] == "done" and tasks["Third"]["prompt"] == "Done: commit abc"
    assert tasks["First"]["status"] == "done"


def test_export_import(client, env, tmp_path):
    zid = create_project(client, env, "Alpha")
    eid = create_project(client, env, "Beta")
    projects = [
        {"uuid": "p-alpha", "name": "Alpha app", "prompt_template": "Answer briefly.", "created_at": "2026-10-01T00:00:00Z",
         "docs": [{"uuid": "d1", "filename": "architecture.md", "content": "# Architecture", "created_at": "2026-10-02T00:00:00Z"}]},
        {"uuid": "p-el", "name": "Beta", "docs": []},
        {"uuid": "p-other", "name": "Work", "docs": []},
    ]
    conversations = [
        {"uuid": "c1", "name": "SM-2 cards", "project_uuid": "p-alpha", "created_at": "2026-11-01T10:00:00Z",
         "updated_at": "2026-11-01T11:00:00Z", "chat_messages": [
             {"sender": "human", "text": "Make a plan", "created_at": "2026-11-01T10:00:00Z",
              "attachments": [{"file_name": "notes.txt", "extracted_content": "..."}]},
             {"sender": "assistant", "created_at": "2026-11-01T10:01:00Z", "content": [
                 {"type": "text", "text": "Here is the plan:"},
                 {"type": "tool_use", "name": "artifacts", "input": {"command": "create", "id": "plan", "type": "text/markdown",
                                                                     "title": "SM-2 plan", "content": "# Plan\nstep 1"}},
             ]},
             {"sender": "assistant", "created_at": "2026-11-01T10:02:00Z", "content": [
                 {"type": "tool_use", "name": "artifacts", "input": {"command": "update", "id": "plan", "old_str": "step 1",
                                                                     "new_str": "step 1\nstep 2"}},
                 {"type": "text", "text": "Added a step."},
             ]},
         ]},
        {"uuid": "c2", "name": "3D cards", "project": {"uuid": "p-el"}, "chat_messages": [
            {"sender": "human", "text": "Hi"}, {"sender": "assistant", "text": "Hi!"}]},
        {"uuid": "c3", "name": "Holiday", "chat_messages": [{"sender": "human", "text": "Where to go?"}]},
        {"uuid": "c4", "name": "Alpha: icon", "chat_messages": [{"sender": "human", "text": "Draw an icon"}]},
        {"uuid": "c5", "name": "Report", "project_uuid": "p-other", "chat_messages": [{"sender": "human", "text": "..."}]},
    ]
    export = tmp_path / "data-2026-12-15.zip"
    with zipfile.ZipFile(export, "w") as zf:
        zf.writestr("conversations.json", json.dumps(conversations, ensure_ascii=False))
        zf.writestr("projects.json", json.dumps(projects, ensure_ascii=False))
        zf.writestr("users.json", "[]")

    stats = run_cli(env, "import-claude-export", str(export), "--map", "Alpha app=Alpha", "--match", "Alpha=alpha|a-app")
    assert stats["chats"] == 4 and stats["artifacts"] == 1 and stats["knowledge"] == 2
    assert stats["skipped"] == 1 and stats["unmapped_projects"] == ["Work"]

    zitems = client.get(f"/api/claude?project_id={zid}").json()["items"]
    assert sorted(i["kind"] for i in zitems) == ["artifact", "chat", "chat", "instructions", "knowledge"]
    chat = next(i for i in zitems if i["title"] == "SM-2 cards")
    detail = client.get(f"/api/claude/{chat['id']}").json()
    roles = [m["role"] for m in detail["messages"]]
    assert roles == ["user", "assistant", "assistant"] and detail["messages"][0]["attachments"] == ["notes.txt"]
    art_ref = detail["messages"][1]["artifacts"][0]
    art = client.get(f"/api/claude/{art_ref['id']}").json()
    assert art["title"] == "SM-2 plan" and art["text"] == "# Plan\nstep 1\nstep 2" and art["meta"]["versions"] == 2
    assert client.get(f"/api/claude?project_id={eid}").json()["items"][0]["title"] == "3D cards"
    unassigned = client.get("/api/claude?unassigned=true").json()["items"]
    assert [i["title"] for i in unassigned] == ["Report"]  # its claude.ai project has no Nightshift twin

    # moving an item by hand survives a re-import
    client.patch(f"/api/claude/{unassigned[0]['id']}", json={"project_id": eid})
    run_cli(env, "import-claude-export", str(export), "--map", "Alpha app=Alpha")
    assert client.get(f"/api/claude/{unassigned[0]['id']}").json()["project_id"] == eid
    # html artifacts are served sandboxed
    raw = client.get(art["raw_base"] + art["main_file"])
    assert raw.status_code == 200 and "sandbox" in raw.headers["content-security-policy"]
    assert client.get(art["raw_base"].replace(str(art["id"]), str(chat["id"])) + "chat.json").status_code == 404


def test_new_export_format(client, env, tmp_path):
    """A newer export: several zips, projects one per file, Claude Code projects, memory, artifact list."""
    zid = create_project(client, env, "Alpha")
    eid = create_project(client, env, "Beta")
    export = tmp_path / "export"
    export.mkdir()

    def zipped(name, files):
        with zipfile.ZipFile(export / name, "w") as zf:
            for path, data in files.items():
                zf.writestr(path, json.dumps(data, ensure_ascii=False))

    zipped("conversations-000.zip", {"conversations.json": [
        {"uuid": "c-alpha", "name": "AI exercises", "created_at": "2026-11-08T10:00:00Z", "updated_at": "2026-11-08T11:00:00Z",
         "chat_messages": [{"sender": "human", "text": "Shall we make exercises?"}, {"sender": "assistant", "text": "Yes."}]},
        {"uuid": "c-ns", "name": "Claude projects management app",
         "chat_messages": [{"sender": "human", "text": "A queue (ask for a password - Secret12345)"}]},
        {"uuid": "c-list", "name": "Shopping list", "chat_messages": [{"sender": "human", "text": "Milk"}]},
    ]})
    zipped("projects-000.zip", {
        "projects/p-alpha.json": {"uuid": "p-alpha", "name": "Alpha app", "prompt_template": "",
                                   "docs": [{"uuid": "d1", "filename": "claude/architecture.md", "content": "# Architecture"}]},
        "projects/p-starter.json": {"uuid": "p-starter", "name": "How to use Claude", "is_starter_project": True,
                                    "docs": [{"uuid": "d2", "filename": "guide.md", "content": "..."}]},
    })
    zipped("frames-000.zip", {"artifacts/artifacts.json": {"artifacts": [
        {"id": "a-sorts", "title": "Six sorts", "type": "code", "link": "https://claude.ai/artifact/x",
         "created_at": "2026-12-06T14:19:00Z", "updated_at": "2026-12-06T14:56:00Z"}]}})
    zipped("memories-000.zip", {"memories/acc.json": {"memory_files": [
        {"path": "/areas/alpha-app.md", "content": "- [stated] Alpha", "updated_at": "2026-12-15T00:00:00Z"},
        {"path": "/areas/hobby.md", "content": "- [stated] private", "updated_at": "2026-12-14T00:00:00Z"}]}})
    el, lc = "chan_EL", "chan_LC"

    def msg(mid, ts, text=None, user=False, root=None, timeline=True, notice=None, attachments=()):
        return {"message_id": mid, "channel_id": el, "thread_root_message_id": root or mid, "in_timeline": timeline,
                "author_account_uuid": "acc" if user else None, "author_agent_id": None if user else "agent",
                "text": text, "notice": {"text": notice} if notice else None, "created_at": ts,
                "attachments": [{"name": a} for a in attachments]}

    def use(sid, ts, tid, name, data):
        return {"session_id": sid, "created_at": ts, "role": "assistant", "part": 1, "parts": 1, "content": [
            {"type": "tool_use", "tool_use_id": tid, "name": name, "input": json.dumps(data, ensure_ascii=False)}]}

    def result(sid, ts, tid, text):
        return {"session_id": sid, "created_at": ts, "role": "user", "part": 1, "parts": 1, "content": [
            {"type": "tool_result", "tool_use_id": tid, "content": [text], "is_error": False}]}

    zipped("claude_code_cloud-000.zip", {
        "claude_code_cloud/channels/channels.json": {"claude_code_cloud": [
            {"channel_id": lc, "created_at": "2026-12-06T14:10:00Z", "content": {"name": "Leetcode"}},
            {"channel_id": el, "created_at": "2026-12-11T19:21:00Z",
             "content": {"name": "Beta project", "topic": "A detective game"}}]},
        "claude_code_cloud/channels/messages.json": {"claude_code_cloud": [
            msg("m1", "2026-12-11T19:27:00Z", "Making a game", user=True),
            msg("m2", "2026-12-11T19:28:00Z", notice="Created a thread."),
            msg("t1", "2026-12-11T19:23:00Z", "Help me work out a plan", timeline=False),
            msg("t2", "2026-12-11T19:24:00Z", "A plan in 4 steps", root="t1", timeline=False, attachments=["a-sorts"]),
            msg("t3", "2026-12-11T19:25:00Z", "ok", user=True, root="t1", timeline=False),
        ]},
        "claude_code_cloud/channel_memory_files.json": {"claude_code_cloud": [
            {"channel": "Beta project", "path": "/game-design.md", "content": "# Design", "updated_at": "2026-12-14T20:41:00Z"}]},
        "claude_code_cloud/channel_session_transcripts.json": {"claude_code_cloud": [
            use("cse_el", "2026-12-11T19:23:10Z", "u1", "post_message", {"text": "Let's make a plan."}),
            use("cse_el", "2026-12-11T19:23:20Z", "u2", "Bash", {"command": "ls", "description": "List uploads"}),
            result("cse_el", "2026-12-11T19:23:21Z", "u2", "a.pdf"),
            use("cse_el", "2026-12-11T19:23:30Z", "u3", "update_progress_checklist", {"text": "Plan\n✓ step 1"}),
            use("cse_el", "2026-12-11T19:23:40Z", "u4", "no_reply_needed", {"reason": "x"}),
            use("cse_lc", "2026-12-06T14:15:00Z", "u5", "Read", {"file_path": "sorts/index.html"}),
        ]},
    })
    plan = {"map": {"Alpha app": "Alpha"}, "chat_projects": {"c-alpha": "Alpha app"}, "redact": ["Secret12345"],
            "chat_targets": {"c-ns": "Alpha"}, "channels": {el: {"project": "Beta"}},
            "memory": {"/areas/alpha-app.md": {"project": "Alpha", "title": "Claude's memory about Alpha"}},
            "artifacts": {"a-sorts": {"claude_project": "Leetcode"}},
            "links": [{"source_id": "cowork:x", "title": "Alpha learning app", "url": "https://claude.ai/chat/y",
                       "project": "Alpha", "claude_project": "Alpha app", "note": "A Cowork session"}]}
    (tmp_path / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    stats = run_cli(env, "import-claude-export", str(export), "--plan", str(tmp_path / "plan.json"))
    assert stats["chats"] == 3 and stats["knowledge"] == 1 and stats["skipped"] == 1
    assert stats["threads"] == 1 and stats["sessions"] == 2 and stats["notes"] == 2 and stats["links"] == 2

    zitems = {i["title"]: i for i in client.get(f"/api/claude?project_id={zid}").json()["items"]}
    assert set(zitems) == {"AI exercises", "Claude projects management app", "claude/architecture.md",
                           "Claude's memory about Alpha", "Alpha learning app"}
    assert zitems["AI exercises"]["claude_project"] == "Alpha app"
    ns_chat = client.get(f"/api/claude/{zitems['Claude projects management app']['id']}").json()
    assert ns_chat["messages"][0]["text"] == "A queue (ask for a password - ••••••)"
    eitems = {i["title"]: i for i in client.get(f"/api/claude?project_id={eid}").json()["items"]}
    assert set(eitems) == {"Beta project: project timeline", "Beta project: thread “Help me work out a plan”",
                           "Beta project: project memory",
                           "Beta project: session 2026-12-11 — Let's make a plan."}
    thread = client.get(f"/api/claude/{eitems['Beta project: thread “Help me work out a plan”']['id']}").json()
    assert [m["role"] for m in thread["messages"]] == ["assistant", "assistant", "user"]
    assert thread["messages"][1]["attachments"] == ["Six sorts"]
    timeline = client.get(f"/api/claude/{eitems['Beta project: project timeline']['id']}").json()
    assert [(m["role"], m["text"]) for m in timeline["messages"]] == [("user", "Making a game"), ("info", "Created a thread.")]
    session = client.get(f"/api/claude/{eitems['Beta project: session 2026-12-11 — Let\'s make a plan.']['id']}").json()
    assert [m["role"] for m in session["messages"]] == ["assistant", "tool", "info"]
    tool = session["messages"][1]
    assert tool["name"] == "Bash" and tool["text"] == "List uploads" and "a.pdf" in tool["result"]
    unassigned = {i["title"]: i for i in client.get("/api/claude?unassigned=true").json()["items"]}
    assert set(unassigned) == {"Six sorts", "Leetcode: session 2026-12-06 — Read: sorts/index.html"}
    assert unassigned["Six sorts"]["claude_project"] == "Leetcode"
    # a re-import replaces, never duplicates; the interface password is blanked without being named
    plan.pop("redact")
    (tmp_path / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    again = run_cli(env, "import-claude-export", str(export), "--plan", str(tmp_path / "plan.json"),
                    extra_env={"NIGHTSHIFT_PASSWORD": "Secret12345"})
    assert again["chats"] == 3
    ns_chat = client.get(f"/api/claude/{zitems['Claude projects management app']['id']}").json()
    assert ns_chat["messages"][0]["text"] == "A queue (ask for a password - ••••••)"
    assert len(client.get(f"/api/claude?project_id={eid}").json()["items"]) == 4


def test_claude_material_reaches_runs(client, env, tmp_path):
    from conftest import argv_calls, wait_for

    pid = create_project(client, env, "Alpha")
    bundle = tmp_path / "bundle"
    (bundle / "f").mkdir(parents=True)
    (bundle / "f/notes.md").write_text("# Notes\nAlpha is a project.", encoding="utf-8")
    (bundle / "manifest.json").write_text(json.dumps({"items": [
        {"kind": "notes", "source_id": "memory:x", "title": "What Claude knows", "project": "Alpha",
         "files": {"notes.md": "f/notes.md"}, "meta": {"file": "notes.md"}}]}, ensure_ascii=False))
    run_cli(env, "import-claude-bundle", str(bundle))
    t = client.post(f"/api/projects/{pid}/tasks", json={"prompt": "TURNS:1", "queue": True}).json()["id"]
    assert wait_for(client, t, {"done", "failed"})["task"]["status"] == "done"
    argv = [c["argv"] for c in argv_calls(env) if "argv" in c and "-p" in c["argv"] and "TURNS:1" in json.dumps(c)][-1]
    context = argv[argv.index("--add-dir") + 1]
    assert context.endswith("/claude-context/%d" % pid)
    readme = (Path(context) / "README.md").read_text(encoding="utf-8")
    assert "What Claude knows" in readme
    assert any(Path(context, "docs").rglob("notes.md"))
    append = argv[argv.index("--append-system-prompt") + 1]
    assert context in append
