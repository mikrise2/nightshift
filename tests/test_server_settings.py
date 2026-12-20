"""Server settings (services, links, notes, git sync), “settings by description”, attachments, restart pause."""
import io
import json
import subprocess
import time
import zipfile

import pytest
from conftest import argv_calls, make_repo, wait_for

from app import gitops, health
from app.db import SettingsError
from app.projects import clean_config, config_changes_from_answer, parse_links
from app.uploads import Uploads, docx_text, xlsx_text


def create_project(client, env, name="demo", **config):
    path = make_repo(env["projects"] / name)
    r = client.post("/api/projects", json={"name": name, "path": str(path), "config": config})
    assert r.status_code == 200, r.text
    return r.json()["id"], path


def claude_calls(env):
    return [c["argv"] for c in argv_calls(env)
            if "argv" in c and "-p" in c["argv"] and "connectivity probe" not in json.dumps(c)]


# ---------------------------------------------------------------- settings
def test_server_fields_are_checked():
    c = clean_config({"services": "myapp\n nightshift.service \n", "links": "Site | https://a.example\nhttps://b.example"})
    assert c["services"] == "myapp\nnightshift.service"
    assert parse_links(c["links"]) == [{"title": "Site", "url": "https://a.example"},
                                       {"title": "b.example", "url": "https://b.example"}]
    for bad in ("-Hroot@evil", "a;rm -rf /", "x y"):
        with pytest.raises(SettingsError):
            clean_config({"services": bad})
    with pytest.raises(SettingsError):
        clean_config({"links": "javascript:alert(1)"})


def test_service_check_without_systemd(monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    result = health.check_service("myapp")
    assert result["type"] == "service" and result["ok"] is False and "systemctl" in result["detail"]
    project = {"path": "/tmp"}
    checks = health.check_project(project, {"services": "a\nb", "health_url": "", "health_cmd": ""})
    assert [c["target"] for c in checks["checks"]] == ["a", "b"] and checks["configured"]


def test_answer_becomes_changes():
    project = {"name": "p", "path": "/p", "description": "", "config": json.dumps({"links": ""})}
    changes, note = config_changes_from_answer(
        'Here:\n```json\n{"services": ["a"], "max_turns": 9999, "description": "New"}\n```\nDone.', project)
    assert changes == {"services": "a", "description": "New"} and "Done" in note
    with pytest.raises(SettingsError):
        config_changes_from_answer("nothing", project)
    with pytest.raises(SettingsError):  # a proposal is checked like a manual edit
        config_changes_from_answer('```json\n{"services": "a b"}\n```', project)


# ---------------------------------------------------------------- git sync
def test_branch_line_and_fetch(client, env, tmp_path):
    assert gitops.parse_branch_line("## main...origin/main [ahead 1, behind 2]") == {
        "branch": "main", "upstream": "origin/main", "ahead": 1, "behind": 2, "gone": False}
    origin = make_repo(tmp_path / "origin")
    path = env["projects"] / "synced"
    subprocess.run(["git", "clone", "-q", str(origin), str(path)], check=True)
    r = client.post("/api/projects", json={"name": "synced", "path": str(path)})
    pid = r.json()["id"]
    (origin / "new.txt").write_text("x")
    subprocess.run(["git", "-C", str(origin), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(origin), "-c", "user.name=T", "-c", "user.email=t@t", "commit", "-qm", "more"], check=True)
    git = client.post(f"/api/projects/{pid}/git/fetch").json()["git"]
    assert git["behind"] == 1 and git["upstream"].startswith("origin/") and git["fetch"]["error"] is None
    assert git["last_fetch"] and git["has_remote"]
    # without a remote the button is not offered and nothing breaks
    lonely, _ = create_project(client, env, "lonely")
    info = client.get(f"/api/projects/{lonely}").json()["git"]
    assert info["has_remote"] is False


# ---------------------------------------------------------------- settings by description
def test_autoconfig_proposal_and_apply(client, env):
    pid, _ = create_project(client, env, "auto", permission_mode="acceptEdits", allowed_tools="Bash(*)")
    task_id = client.post(f"/api/projects/{pid}/autoconfig", json={"description": "add a service and a site"}).json()["task_id"]
    assert client.post(f"/api/projects/{pid}/autoconfig", json={"description": "once more"}).status_code in (200, 409)
    wait_for(client, task_id, {"done"})
    call = [c for c in claude_calls(env) if "You are setting up Nightshift" in json.dumps(c, ensure_ascii=False)][-1]
    assert call[call.index("--permission-mode") + 1] == "dontAsk"
    allowed = call[call.index("--allowedTools") + 1:]
    assert "Read" in " ".join(allowed) and "Bash(*)" not in allowed
    project = client.get(f"/api/projects/{pid}").json()
    proposal = project["config_proposal"]
    assert proposal["changes"] == {"services": "demo-app", "links": "Site | https://demo.example.com",
                                   "server_notes": "Production: /opt/demo, service demo-app."}
    assert proposal["before"]["services"] == "" and "permission_mode" not in proposal["changes"]
    assert client.post(f"/api/projects/{pid}/config-proposal/apply").status_code == 200
    project = client.get(f"/api/projects/{pid}").json()
    assert project["config"]["services"] == "demo-app" and project["config_proposal"] is None
    assert project["config"]["permission_mode"] == "acceptEdits"  # never touched by Claude
    assert project["links"] == [{"title": "Site", "url": "https://demo.example.com"}]


def test_autoconfig_without_json_fails(client, env):
    pid, _ = create_project(client, env, "nojson")
    task_id = client.post(f"/api/projects/{pid}/autoconfig", json={"description": "NOJSON"}).json()["task_id"]
    task = wait_for(client, task_id, {"failed"})["task"]
    assert "JSON" in task["last_error"]
    assert client.get(f"/api/projects/{pid}").json()["config_proposal"] is None


def test_cli_project_config(client, env, monkeypatch, capsys):
    """In-process: a task that runs the tests sits in runs/, where `--apply` refuses on purpose."""
    import io
    import os
    import sys

    import pytest

    from app import cli as cli_mod

    pid, _ = create_project(client, env, "cli")
    monkeypatch.setenv("NIGHTSHIFT_DATA_DIR", str(env["cfg"].data_dir))
    monkeypatch.setattr(cli_mod, "claude_in_service", lambda: False)

    def cli(*args, stdin=""):
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        capsys.readouterr()
        cli_mod.project_config(list(args))
        return capsys.readouterr().out

    shown = json.loads(cli("cli"))
    assert shown["id"] == pid and shown["services"] == ""
    cli("cli", "--apply", "-", stdin=json.dumps({"services": "x-app", "description": "Test"}))
    assert client.get(f"/api/projects/{pid}").json()["config"]["services"] == "x-app"
    out = cli("cli", "--propose", "-", stdin=json.dumps({"links": "https://x.example", "permission_mode": "bypassPermissions"}))
    assert "Skipped" in out
    proposal = client.get(f"/api/projects/{pid}").json()["config_proposal"]
    assert proposal["changes"] == {"links": "https://x.example"}
    with pytest.raises(SystemExit):
        cli("cli", "--apply", "-", stdin='{"nope": 1}')
    assert os.path.isdir(env["cfg"].data_dir)

    # from a task or a session of Claude inside Nightshift: only a proposal
    monkeypatch.setattr(cli_mod, "claude_in_service", lambda: True)
    with pytest.raises(SystemExit, match="--propose"):
        cli("cli", "--apply", "-", stdin=json.dumps({"health_cmd": "systemctl start nightshift-deploy@myapp.service"}))
    assert client.get(f"/api/projects/{pid}").json()["config"]["health_cmd"] == ""
    assert "Proposal saved" in cli("cli", "--propose", "-", stdin=json.dumps({"health_url": "https://x.example/h"}))


# ---------------------------------------------------------------- attachments
def make_docx(text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            f'<w:p><w:r><w:t>{text}</w:t></w:r></w:p><w:p><w:r><w:t>Second line</w:t></w:r></w:p></w:body></w:document>'))
    return buf.getvalue()


def make_xlsx():
    buf = io.BytesIO()
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/workbook.xml", f'<workbook {ns} {rns}><sheets><sheet name="Budget" sheetId="1" r:id="rId1"/></sheets></workbook>')
        zf.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        zf.writestr("xl/sharedStrings.xml", f'<sst {ns}><si><t>Rent</t></si></sst>')
        zf.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c>'
                    '<c r="C1"><v>1200</v></c></row></sheetData></worksheet>')
    return buf.getvalue()


def test_office_text(tmp_path):
    (tmp_path / "a.docx").write_bytes(make_docx("Hello, café"))
    assert docx_text(tmp_path / "a.docx") == "Hello, café\nSecond line"
    (tmp_path / "b.xlsx").write_bytes(make_xlsx())
    assert xlsx_text(tmp_path / "b.xlsx") == "## Budget\nRent,,1200"


def test_session_with_attachments(client, env):
    pid, _ = create_project(client, env, "files")
    photo = client.post("/api/uploads?name=naïve photo.jpg", content=b"\xff\xd8\xff" + b"0" * 100).json()
    doc = client.post("/api/uploads?name=../../Spécification v2.docx", content=make_docx("Make a sign-in screen")).json()
    assert photo["kind"] == "image" and doc["name"] == "Spécification v2.docx"
    assert client.post("/api/uploads?name=x.txt", content=b"").status_code == 400
    r = client.post("/api/sessions", json={"project_id": pid, "prompt": "Look at the mockup", "attachments": [photo["id"], doc["id"]]})
    assert r.status_code == 200, r.text
    task_id = r.json()["task_id"]
    task = wait_for(client, task_id, {"done"})["task"]
    assert "[Attachments" in task["prompt"] and "naïve photo.jpg" in task["prompt"] and "text:" in task["prompt"]
    folder = Uploads(env["cfg"].data_dir).task_dir(task_id)
    assert (folder / "1" / "Spécification v2.docx.txt").read_text(encoding="utf-8").startswith("Make a sign-in screen")
    call = claude_calls(env)[-1]
    assert str(folder) in call  # Claude may read the files (--add-dir)
    rel = f"task-{task_id}/1/naïve photo.jpg"
    served = client.get(f"/api/uploads/file/{rel}")
    assert served.status_code == 200 and served.headers["content-type"] == "image/jpeg"
    assert client.get("/api/uploads/file/..%2Fnightshift.db").status_code == 404
    assert client.get("/api/uploads/file/task-1/..%2F..%2Fnightshift.db").status_code == 404
    # a follow-up with a file lands in the next folder
    session_id = r.json()["session_id"]
    extra = client.post("/api/uploads?name=log.txt", content=b"error at line 3").json()
    assert client.post(f"/api/sessions/{session_id}/message", json={"text": "And here is the log", "attachments": [extra["id"]]}).status_code == 200
    wait_for(client, task_id, {"done"})
    assert (folder / "2" / "log.txt").is_file()
    # cloud sessions get no files
    cloud = client.post("/api/sessions", json={"project_id": pid, "prompt": "x", "where": "cloud", "attachments": [extra["id"]]})
    assert cloud.status_code == 400
    # an unknown upload is refused, nothing is queued
    bad = client.post("/api/sessions", json={"project_id": pid, "prompt": "x", "attachments": ["0123456789abcdef"]})
    assert bad.status_code == 400


# ---------------------------------------------------------------- restart pauses the running task
def test_restart_pauses_running_task(env):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.scheduler import RESTART_REASON

    app = create_app(env["cfg"])
    with TestClient(app) as c:
        c.headers.update({"X-Nightshift": "1"})
        c.post("/api/login", json={"password": "secret-pass"})
        pid, _ = create_project(c, env, "longrun")
        task_id = c.post(f"/api/projects/{pid}/tasks", json={"prompt": "TURNS:20 SLOW:1 work", "queue": True}).json()["id"]
        wait_for(c, task_id, {"running"})
        time.sleep(1.5)
    # the service stopped (a deploy): the task is paused, not lost, and goes on after the next start
    app2 = create_app(env["cfg"])
    with TestClient(app2) as c:
        c.headers.update({"X-Nightshift": "1"})
        c.post("/api/login", json={"password": "secret-pass"})
        task = c.get(f"/api/tasks/{task_id}").json()["task"]
        assert task["status"] == "paused" and task["wait_reason"] == RESTART_REASON, task
        assert task["next_kind"] == "resume" and task["resume_after"]
        activity = c.get(f"/api/activity?project_id={pid}&limit=50").json()["items"]
        assert any("is paused until Nightshift restarts" in a["message"] for a in activity), activity
        # it goes on by itself, in the same session
        app2.state.scheduler.db.update("tasks", task_id, resume_after="2000-01-01T00:00:00Z")
        app2.state.scheduler.wake()
        done = wait_for(c, task_id, {"done"}, timeout=60)
        runs = done["runs"]
        assert runs[0]["kind"] == "resume" and runs[0]["session_id"] == runs[-1]["session_id"]


# ---------------------------------------------------------------- “check what is already done”
def test_check_done_marks_tasks(client, env):
    from app import taskcheck

    pid, _ = create_project(client, env, "checked", allowed_tools="Bash(*)")
    other, _ = create_project(client, env, "other")

    def add(title, **kw):
        return client.post(f"/api/projects/{pid}/tasks", json={"title": title, **kw}).json()["id"]

    done_manual = add("Set up a backup DONE", kind="manual", prompt="cron on the server")
    partial = add("Docs PART")
    open_task = add("New feature")
    finished = add("Already ticked off DONE")
    client.post(f"/api/tasks/{finished}/done", json={"done": True})
    foreign = client.post(f"/api/projects/{other}/tasks", json={"title": "Someone else's DONE"}).json()["id"]

    r = client.post(f"/api/projects/{pid}/check-done")
    assert r.status_code == 200, r.text
    assert r.json()["count"] == 3
    check_id = r.json()["task_id"]
    assert client.post(f"/api/projects/{pid}/check-done").status_code in (200, 409)
    wait_for(client, check_id, {"done"})

    call = [c for c in claude_calls(env) if "Check which tasks" in json.dumps(c, ensure_ascii=False)][-1]
    assert call[call.index("--permission-mode") + 1] == "dontAsk"
    allowed = call[call.index("--allowedTools") + 1:]
    assert "Bash(*)" not in allowed and "Bash(crontab -l)" in allowed
    prompt = json.dumps(call, ensure_ascii=False)
    assert f"#{finished}" not in prompt and "cron on the server" in prompt and "nightshift-tasks" not in prompt

    def task(tid):
        return client.get(f"/api/tasks/{tid}").json()["task"]

    t = task(done_manual)
    assert t["status"] == "done" and json.loads(t["check_note"])["verdict"] == "done"
    assert json.loads(t["check_note"])["check_id"] == check_id
    t = task(partial)
    assert t["status"] == "todo" and json.loads(t["check_note"])["verdict"] == "partial"
    assert json.loads(task(open_task)["check_note"])["verdict"] == "not_done"
    assert task(finished)["check_note"] is None and task(foreign)["status"] == "todo"
    # no proposals from a check run, and the next real run clears the old verdict
    assert not [x for x in client.get(f"/api/projects/{pid}/tasks").json()["tasks"] if x["status"] == "proposed"]
    client.post(f"/api/tasks/{open_task}/queue", json={"mode": "auto"})
    assert task(open_task)["check_note"] is None
    assert taskcheck.parse("```nightshift-done\n[{\"id\": \"#5\", \"verdict\": \"Not done\"}, {\"id\": 6, \"verdict\": \"?\"}]\n```") == [
        {"id": 5, "verdict": "not_done", "evidence": ""}]


def test_check_done_without_block_fails(client, env):
    pid, _ = create_project(client, env, "noblock")
    client.post(f"/api/projects/{pid}/tasks", json={"title": "NODONEBLOCK"})
    check_id = client.post(f"/api/projects/{pid}/check-done").json()["task_id"]
    assert "nightshift-done" in wait_for(client, check_id, {"failed"})["task"]["last_error"]
    empty, _ = create_project(client, env, "empty")
    assert client.post(f"/api/projects/{empty}/check-done").status_code == 400
