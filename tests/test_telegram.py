"""The Telegram bot against a local stand-in for the Bot API."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

import pytest
from conftest import argv_calls, make_repo, wait_for

from app import questions, telegram
from app.claude_cli import child_env
from app.telegram import TelegramBot

TOKEN = "123456789:" + "A" * 35
OWNER = 777


class FakeTelegram:
    def __init__(self):
        self.updates, self.calls, self.next_id, self.fail = [], [], 100, {}
        self.files, self.broken = {}, set()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                prefix = f"/file/bot{TOKEN}/"
                data = fake.files.get(unquote(self.path.removeprefix(prefix))) if self.path.startswith(prefix) else None
                self.send_response(200 if data is not None else 404)
                self.send_header("Content-Length", str(len(data or b"") + (10 if self.path in fake.broken else 0)))
                self.end_headers()
                self.wfile.write(data or b"")

            def do_POST(self):
                _, bot, method = self.path.split("/")
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                code, answer = fake.handle(bot[3:], method, body)
                data = json.dumps(answer).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def handle(self, token, method, body):
        if token != TOKEN:
            return 401, {"ok": False, "error_code": 401, "description": "Unauthorized"}
        if method == "getUpdates":
            deadline = time.time() + 0.3
            while time.time() < deadline:
                found = [u for u in self.updates if u["update_id"] >= body["offset"]]
                if found:
                    return 200, {"ok": True, "result": found}
                time.sleep(0.02)
            return 200, {"ok": True, "result": []}
        if self.fail.get(method):
            code = self.fail[method].pop(0)
            return code, {"ok": False, "error_code": code, "description": "fail"}
        if method == "getMe":
            return 200, {"ok": True, "result": {"id": 1, "username": "night_bot"}}
        if method == "getFile":
            return 200, {"ok": True, "result": {"file_id": body["file_id"], "file_path": body["file_id"]}}
        self.next_id += 1
        self.calls.append((method, {**body, "message_id": body.get("message_id", self.next_id)}))
        return 200, {"ok": True, "result": {"message_id": self.next_id}}

    def _update(self, **kw):
        self.updates.append({"update_id": len(self.updates) + 1, **kw})

    def send(self, reply=None, sender=OWNER, **content):
        """A message that is not plain text: photo=, document=, voice=, caption=, media_group_id=…"""
        message = {"message_id": 1, "date": int(time.time()), "from": {"id": sender},
                   "chat": {"id": sender, "type": "private"}, **content}
        if reply:
            message["reply_to_message"] = {"message_id": reply}
        self._update(message=message)

    def photo(self, data):
        """The same picture in two sizes, as Telegram sends it."""
        name = f"photos/file_{len(self.files)}.jpg"
        self.files[name], self.files["small-" + name] = data, b"small"
        return {"photo": [{"file_id": "small-" + name, "width": 90, "height": 60, "file_size": 5},
                          {"file_id": name, "width": 1280, "height": 853, "file_size": len(data)}]}

    def document(self, name, data):
        self.files[f"documents/{name}"] = data
        return {"document": {"file_id": f"documents/{name}", "file_name": name, "file_size": len(data)}}

    def write(self, text, sender=OWNER, chat=None, reply=None):
        chat = chat or sender
        message = {"message_id": 1, "date": int(time.time()), "text": text, "from": {"id": sender},
                   "chat": {"id": chat, "type": "private" if chat == sender else "group"}}
        if reply:
            message["reply_to_message"] = {"message_id": reply}
        self._update(message=message)

    def press(self, message, label, sender=OWNER):
        data = next(b["callback_data"] for row in message["reply_markup"]["inline_keyboard"] for b in row
                    if label in b["text"])
        self._update(callback_query={"id": "1", "data": data, "from": {"id": sender}, "message": {
            "message_id": message["message_id"], "chat": {"id": sender, "type": "private"}}})

    def wait(self, text, method="sendMessage", timeout=25):
        """The first message with this text that no earlier wait() has returned."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            for i, (name, body) in enumerate(self.calls):
                if name == method and text in body.get("text", ""):
                    del self.calls[i]
                    return body
            time.sleep(0.05)
        raise AssertionError(f"no “{text}” in {json.dumps(self.calls, ensure_ascii=False)[:3000]}")


@pytest.fixture
def tg(monkeypatch):
    fake = FakeTelegram()
    monkeypatch.setattr(TelegramBot, "API", fake.url)
    yield fake
    fake.server.shutdown()


@pytest.fixture
def linked(client, tg):
    r = client.put("/api/telegram", json={"token": TOKEN})
    assert r.status_code == 200, r.text
    tg.write(f"/start {r.json()['pair_code']}")
    tg.wait("Nightshift is connected")
    return tg


def project(client, env, name="demo"):
    path = make_repo(env["projects"] / name)
    return client.post("/api/projects", json={"name": name, "path": str(path)}).json()["id"]


def system_prompts(env, marker):
    return [c["argv"][c["argv"].index("--append-system-prompt") + 1] for c in argv_calls(env)
            if "--append-system-prompt" in c["argv"] and marker in c["argv"][c["argv"].index("-p") + 1]]


def test_text_helpers():
    assert telegram.split("short") == ["short"]
    parts = telegram.split("a line 😀\n" * 3000)
    assert len(parts) == 3 and all(telegram.units(p) <= 4096 for p in parts) and "the rest" in parts[-1]
    assert telegram.units(telegram.clip("😀" * 5000, 3900)) <= 3900
    assert questions.parse('x\n```nightshift-question\n{"question": "Yes?", "options": ["a", "a", 1]}\n```') == {
        "question": "Yes?", "options": ["a", "1"]}
    assert questions.parse("```nightshift-question\njust text\n```")["question"] == "just text"
    assert questions.parse("no") is None and questions.parse("```nightshift-question\n{}\n```") is None
    assert "NIGHTSHIFT_TELEGRAM_TOKEN" not in child_env({"NIGHTSHIFT_TELEGRAM_TOKEN": "x"}, "subscription", None)


def test_linking(client, tg):
    assert client.put("/api/telegram", json={"token": "not a token"}).status_code == 400
    assert client.put("/api/telegram", json={"token": "123456789:" + "B" * 35}).status_code == 400
    data = client.put("/api/telegram", json={"token": TOKEN}).json()
    assert data["pair_url"] == f"https://t.me/night_bot?start={data['pair_code']}" and not data["chat_linked"]
    assert TOKEN not in json.dumps(data)
    tg.write("/start wrong", sender=5)
    tg.wait("personal bot")
    tg.write(f"/start {data['pair_code']}", sender=5, chat=-100)   # a group can't be linked
    tg.write(f"/start {data['pair_code']}")
    assert tg.wait("Nightshift is connected")["chat_id"] == str(OWNER)
    data = client.get("/api/telegram").json()
    assert data["chat_linked"] and data["connected"] and data["pair_code"] is None
    assert client.get("/api/settings").json()["notify_channels"] == ["telegram"]
    tg.write(f"/start {data['pair_code']}", sender=5)              # the code works once
    tg.write("/status", sender=5)
    tg.write("/pause", sender=5)
    tg.write("/pause", sender=OWNER, chat=-100)                    # the owner, but in a group
    client.post("/api/telegram/test")
    tg.wait("Nightshift is in touch")
    time.sleep(0.5)
    assert not [c for c in tg.calls if c[0] == "sendMessage"]
    assert client.get("/api/settings").json()["settings"]["scheduler_paused"] is False
    assert not client.delete("/api/telegram").json()["token_set"]


def test_new_session_and_conversation(client, env, linked):
    project(client, env, "one")
    project(client, env, "two")
    client.patch("/api/settings", json={"notify_events": []})      # answers come to whoever asked from Telegram
    linked.write("/new do it once")
    pick = linked.wait("Which project")
    linked.press(pick, "two")
    linked.press(pick, "two")                                      # a double tap doesn't start two sessions
    linked.wait("two: the session is created")
    linked.wait("already been sent")
    answer = linked.wait("is done")
    assert "Done: everything in the task" in answer["text"]
    tasks = client.app_ref.state.db.all("SELECT * FROM tasks")
    assert len(tasks) == 1 and tasks[0]["origin"] == "session" and tasks[0]["prompt"] == "do it once"
    linked.write("now two", reply=answer["message_id"])
    linked.wait("Sent:")
    linked.wait("is done")
    assert [c for c in argv_calls(env) if "--resume" in c["argv"] and "now two" in c["argv"]]
    linked.write("/sessions")
    linked.press(linked.wait("Recent sessions"), "1")
    card = linked.wait("Last answer")
    linked.press(card, "Write")
    linked.wait("Write a message")
    linked.write("and three")                                          # no reply needed after the button
    linked.wait("Sent:")
    linked.wait("is done")
    linked.write("just a thought")
    linked.press(linked.wait("Where should this message go"), "To the session")
    linked.wait("Sent:")
    linked.wait("is done")


def test_question_from_a_queued_task(client, env, linked):
    pid = project(client, env)
    task_id = client.post(f"/api/projects/{pid}/tasks", json={"prompt": "ASKME do it", "queue": True}).json()["id"]
    after = client.post(f"/api/projects/{pid}/tasks",
                        json={"prompt": "later", "queue": True, "depends_on": task_id}).json()["id"]
    message = linked.wait("Which database to use?")
    assert "nightshift-question" not in message["text"] and "1. SQLite" in message["text"]
    assert "nightshift-question" in system_prompts(env, "ASKME")[0]
    task = wait_for(client, task_id, {"todo"})["task"]
    assert task["wait_reason"] == questions.WAIT_REASON and json.loads(task["question"])["options"] == ["SQLite", "Postgres"]
    assert client.get(f"/api/tasks/{after}").json()["task"]["status"] == "queued"   # still waits for it
    client.post(f"/api/projects/{pid}/queue-all")
    assert client.get(f"/api/tasks/{task_id}").json()["task"]["status"] == "todo"
    linked.press(message, "Postgres")
    linked.wait("Sent:")
    linked.press(message, "SQLite")                                # too late
    linked.wait("already has an answer")
    assert wait_for(client, task_id, {"done"})["task"]["question"] is None
    assert [c for c in argv_calls(env) if "--resume" in c["argv"] and "Postgres" in c["argv"]]
    wait_for(client, after, {"done"})


def test_question_queued_without_an_answer(client, env):
    """Without the bot nobody is told to ask, but a question is still kept; “to the queue” goes on in the session."""
    pid = project(client, env)
    task_id = client.post(f"/api/projects/{pid}/tasks", json={"prompt": "ASKME do it", "queue": True}).json()["id"]
    wait_for(client, task_id, {"todo"})
    assert "nightshift-question" not in system_prompts(env, "ASKME")[0]
    client.post(f"/api/tasks/{task_id}/queue", json={})
    wait_for(client, task_id, {"done"})
    assert [c for c in argv_calls(env) if "--resume" in c["argv"] and questions.NO_ANSWER_PROMPT in c["argv"]]


def test_errors_and_controls(client, env, linked):
    pid = project(client, env)
    linked.fail["sendMessage"] = [500, 500]                        # Telegram is down for a moment: nothing is lost
    task_id = client.post(f"/api/projects/{pid}/tasks", json={"prompt": "FAIL do it", "queue": True}).json()["id"]
    message = linked.wait("tests are red")
    linked.press(message, "Task")
    card = linked.wait("❌ failed")
    linked.press(card, "Mark as done")
    linked.wait("✅ done", method="editMessageText")
    assert client.get(f"/api/tasks/{task_id}").json()["task"]["status"] == "done"
    linked.write("/task SLOW:20 long")                            # one project: no question which
    linked.wait("is in the queue")
    slow = client.app_ref.state.db.scalar("SELECT MAX(id) FROM tasks")
    wait_for(client, slow, {"running"})
    linked.write("/tasks")
    linked.press(linked.wait("In progress"), f"#{slow}")
    card = linked.wait("▶️ running")
    linked.press(card, "Stop")
    wait_for(client, slow, {"todo"})
    linked.write("/pause")
    linked.wait("The queue is paused")
    linked.write("/status")
    linked.wait("The queue is paused")
    linked.write("/nope")
    linked.wait("I don't know this command")


def test_text_for_a_task_that_waits_is_not_lost(client, env, linked):
    pid = project(client, env)
    client.post("/api/scheduler/pause")
    linked.write("/task first")
    sent = linked.wait("is in the queue")
    linked.write("second", reply=sent["message_id"])
    linked.wait("Added to the text of the task")
    task = client.get(f"/api/projects/{pid}/tasks").json()["tasks"][0]
    assert task["prompt"] == "first\n\nsecond"
    client.post("/api/scheduler/resume")
    wait_for(client, task["id"], {"done"})
    client.post("/api/scheduler/pause")
    for text in ("third", "fourth"):
        linked.write(text, reply=sent["message_id"])
        linked.wait("Sent:")
    assert client.get(f"/api/tasks/{task['id']}").json()["task"]["next_prompt"] == "third\n\nfourth"


def test_long_text_cut_by_the_app_is_joined():
    def part(i, text, **kw):
        return {"update_id": i, "message": {"text": text, "date": 10, "from": {"id": 1}, **kw}}
    joined = TelegramBot._join_parts([part(1, "a" * 4096), part(2, "b"), part(3, "c")])
    assert [u["update_id"] for u in joined] == [2, 3] and joined[0]["message"]["text"].endswith("a\nb")
    assert len(TelegramBot._join_parts([part(1, "a" * 4096), part(2, "/stop")])) == 2


def stored(env):
    """What lies in uploads/: {path under uploads: content}."""
    root = env["cfg"].data_dir / "uploads"
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file() and p.name != ".meta.json"}


def last_task(client):
    return client.app_ref.state.db.one("SELECT * FROM tasks ORDER BY id DESC LIMIT 1")


def test_photo_and_document_reach_the_session(client, env, linked):
    project(client, env)
    linked.send(**linked.photo(b"big picture"), caption="/new lay it out from the mockup")
    linked.wait("the session is created")
    answer = linked.wait("is done")
    task = last_task(client)
    assert task["title"] == "lay it out from the mockup" and task["prompt"].startswith("lay it out from the mockup\n\n[Attachments")
    assert stored(env) == {f"task-{task['id']}/1/photo.jpg": b"big picture"}
    call = next(c for c in argv_calls(env) if any("lay it out" in a for a in c["argv"]))
    assert any("task-" in a and "photo.jpg" in a for a in call["argv"])
    linked.send(**linked.document("Spec 1.txt", "the text".encode()), caption="and by the spec", reply=answer["message_id"])
    linked.wait("Sent:")
    linked.wait("is done")
    assert stored(env)[f"task-{task['id']}/2/Spec 1.txt"] == "the text".encode()
    assert [c for c in argv_calls(env) if "--resume" in c["argv"] and any("and by the spec" in a and "Spec 1.txt" in a for a in c["argv"])]


def test_album_is_one_message(client, env, linked):
    project(client, env)
    first, second = linked.photo(b"one"), linked.photo(b"two")
    linked.send(**first, media_group_id="g", caption="compare")
    time.sleep(0.5)                                                # the rest comes in another batch
    linked.send(**second, media_group_id="g")
    ask = linked.wait("Where should this message go")
    linked.press(ask, "Task for the queue")
    linked.wait("is in the queue")
    task = last_task(client)
    wait_for(client, task["id"], {"done"})
    assert task["title"] == "compare" and "photo.jpg" in task["prompt"] and "photo (1).jpg" in task["prompt"]
    assert sorted(stored(env).values()) == [b"one", b"two"]
    assert not [c for c in linked.calls if "Where should this message go" in c[1].get("text", "")]


def test_files_wait_for_a_choice_and_survive_a_refusal(client, env, linked):
    project(client, env)
    linked.send(**linked.document("a.txt", b"a"))                  # no caption
    linked.press(linked.wait("Where should this message go"), "Cancel")
    linked.wait("", method="answerCallbackQuery")
    assert stored(env) == {}
    client.post("/api/scheduler/pause")
    linked.write("/task first")
    sent = linked.wait("is in the queue")
    task_id = last_task(client)["id"]
    scheduler = client.app_ref.state.scheduler
    scheduler.starting = task_id
    linked.send(**linked.document("b.txt", b"b"), reply=sent["message_id"])
    refusal = linked.wait("is just starting")
    assert [k.split("/")[0] for k in stored(env)] == ["pending"]
    scheduler.starting = None
    linked.press(refusal, "Send again")
    linked.wait("Added to the text of the task")
    prompt = last_task(client)["prompt"]
    assert prompt.startswith("first\n\nAttachment: b.txt\n\n[Attachments")
    assert stored(env) == {f"task-{task_id}/1/b.txt": b"b"}


def test_files_the_bot_does_not_take(client, env, linked):
    project(client, env)
    linked.send(voice={"file_id": "v"})
    linked.wait("I don't transcribe voice messages yet")
    linked.send(video={"file_id": "v"})
    linked.wait("only as a file")
    linked.send(sticker={"file_id": "s"})
    linked.wait("not this kind of message")
    linked.send(document={"file_id": "x", "file_name": "big.zip", "file_size": 21 * 1024 * 1024})
    linked.wait("is bigger than 20 MB")
    linked.send(**linked.document("x.txt", b"x"), caption="/status")
    linked.wait("Only the /new and /task commands")
    linked.send(**linked.document("empty.txt", b""))
    linked.wait("Empty file")
    linked.fail["getFile"] = [500]
    linked.send(**linked.document("y.txt", b"y"))
    linked.wait("Could not download")
    good, cut = linked.document("good.txt", b"good"), linked.document("cut.txt", b"half")
    linked.broken.add(f"/file/bot{TOKEN}/documents/cut.txt")
    linked.send(**good, media_group_id="h")
    linked.send(**cut, media_group_id="h")
    assert TOKEN not in linked.wait("Could not download “cut.txt”")["text"]
    linked.send(**linked.document("z.txt", b"z"), sender=5)        # a stranger's file is not even downloaded
    time.sleep(0.5)
    assert stored(env) == {} and last_task(client) is None


def test_drafts_of_the_previous_version_still_work(client, env, linked):
    project(client, env)
    client.app_ref.state.telegram._save({"last_draft": 1, "drafts": {"1": "an old draft"}})
    linked._update(callback_query={"id": "1", "data": "d:1:s", "from": {"id": OWNER},
                                   "message": {"message_id": 1, "chat": {"id": OWNER, "type": "private"}}})
    linked.wait("the session is created")
    assert last_task(client)["prompt"] == "an old draft"


def test_quiet_hours(client, linked):
    from app.schedule import inside_now

    noon = 1766232000.0                                             # 2025-12-20 12:00 UTC
    assert inside_now("11:00-13:00", "UTC", noon) and inside_now("22:00-13:00", "UTC", noon)
    assert not inside_now("23:00-08:00", "UTC", noon) and not inside_now("", "UTC", noon)
    r = client.patch("/api/settings", json={"telegram_quiet_hours": "at night"})
    assert r.status_code == 400 and "telegram_quiet_hours" in r.text
    client.post("/api/telegram/test")
    assert "disable_notification" not in linked.wait("Nightshift is in touch")
    assert client.patch("/api/settings", json={"telegram_quiet_hours": "00:00-24:00"}).status_code == 200
    client.post("/api/telegram/test")
    assert linked.wait("Nightshift is in touch")["disable_notification"] is True


def test_pause_and_resume_a_machine(client, env, linked):
    device = client.post("/api/devices", json={"name": "MacBook"}).json()
    device_id = device.get("id") or device["device"]["id"]
    linked.write("/resumedevice")
    linked.wait("No machine is paused")
    linked.write("/pausedevice")
    menu = linked.wait("Which machine should be paused?")
    assert [b["text"] for row in menu["reply_markup"]["inline_keyboard"] for b in row] == ["🖥 Server", "💻 MacBook"]
    linked.press(menu, "MacBook")
    done = linked.wait("“MacBook” is paused")
    assert client.app_ref.state.devices.paused(device_id)
    linked.write("/pausedevice")
    linked.press(linked.wait("Which machine should be paused?"), "Server")
    linked.wait("“Server” is paused")
    assert client.get("/api/settings").json()["settings"]["server_paused"]
    linked.write("/status")
    linked.wait("Machines on pause: Server, MacBook")
    linked.write("/pausedevice")
    linked.wait("Every machine is already paused")
    linked.press(done, "Resume")                                   # the button under the notice
    linked.wait("“MacBook” works again")
    assert not client.app_ref.state.devices.paused(device_id)
    linked.write("/resumedevice")
    menu = linked.wait("Which machine should be resumed?")
    assert [b["text"] for row in menu["reply_markup"]["inline_keyboard"] for b in row] == ["🖥 Server"]
    linked.press(menu, "Server")
    linked.wait("“Server” works again")
    assert not client.get("/api/settings").json()["settings"]["server_paused"]
    linked.write("/status")
    assert "Machines on pause" not in linked.wait("Queue:")["text"]
