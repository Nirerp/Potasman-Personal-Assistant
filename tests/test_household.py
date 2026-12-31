import pytest
from fastapi.testclient import TestClient

from financial_agent import api, household
from financial_agent import identity as ids


@pytest.fixture
def bot(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    api.store.cache_clear()
    monkeypatch.delenv("PROJECT_ID", raising=False)
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.setenv("TELEGRAM_SECRET", "test")
    monkeypatch.setenv("CHAT_ID", "11")
    monkeypatch.setenv("MULTI_USER_ENABLED", "1")
    messages = []

    def fake(method, **body):
        if method == "getMe":
            return {"username": "sample_bot"}
        if method == "sendMessage":
            messages.append(body)
        return {}

    monkeypatch.setattr(household, "telegram", fake)
    c = TestClient(api.app)
    seq = iter(range(200))

    def send(who, text, callback=False, file=False):
        mid = next(seq)
        sender = {"id": who, "first_name": "Demo"}
        m = dict(chat={"type": "private", "id": who}, text=text, message_id=mid)
        m["from"] = sender
        if file:
            m.update(
                document=dict(file_name="shared.csv", file_id="sample", file_size=64),
                caption=m.pop("text"),
            )
        body = {"update_id": mid}
        if callback:
            body["callback_query"] = {
                "id": "cb",
                "message": m,
                "from": sender,
                "data": text,
            }
        else:
            body["message"] = m
        return c.post(
            "/v1/webhooks/telegram",
            json=body,
            headers={"x-telegram-bot-api-secret-token": "test"},
        )

    yield api.store(), send, messages
    api.store.cache_clear()


def enroll(bot, chat=22):
    root, send, out = bot
    send(11, "/invite")
    token = out[-1]["text"].split("?start=")[1]
    send(chat, "/start " + token)
    assert token not in str(root.all("events"))
    send(chat, "/nx he", True)
    uid = ids.resolve(root, str(chat), pending=True).uid
    approve = "/nx approve " + uid
    send(chat, approve, True)
    assert not ids.resolve(root, str(chat))
    send(11, approve, True)
    assert "90" in out[-2]["text"]
    assert not ids.resolve(root, str(chat))
    send(chat, "/nx accept 1", True)
    return ids.member(root, uid)


def test_claim_and_consent(bot):
    root, send, out = bot
    send(44, "/help")
    assert not out
    db = enroll(bot)
    assert db.context.chat == "22"
    assert not db.all("history")
    send(22, "/invite")
    assert "?start=" not in out[-1]["text"]
    send(11, "/members")
    assert "active" in out[-1]["text"]
    send(11, "/invite")
    token = out[-1]["text"].split("?start=")[1]
    send(11, "/revoke_invite")
    send(33, "/start " + token)
    assert not ids.resolve(root, "33", pending=True)


def test_session_and_settings(bot):
    from financial_agent import history

    root, send, out = bot
    db = enroll(bot)
    assert "שלום" in out[-1]["text"]
    send(22, "/settings")
    assert "ILS" in out[-1]["text"]
    send(22, "/nx english", True)
    send(22, "/nx leumi", True)
    send(22, "/name Dana")
    prefs = ids.preferences(db)
    assert prefs["providers"] == ["leumi"] and prefs["name"] == "Dana"
    assert ids.preferences(root)["name"] != "Dana"
    send(22, "/memory off")
    assert history.permitted(db, 10**10)
    db.put("context/last", {"kind": "finance"})
    db.put("memories/saved", {"text": "hello"})
    send(22, "/new")
    assert db.get("context/last") == {}
    assert db.get("memories/saved")
    assert "New chat" in out[-1]["text"]
    assert not ids.current(db)
    assert not history.permitted(db, 10**10)


def test_household_schedule(bot, monkeypatch):
    from datetime import datetime

    from financial_agent import agent

    root, send, _ = bot
    a = enroll(bot)
    b = enroll(bot, 33)
    send(22, "/nx leumi")
    send(33, "/nx isracard")
    send(33, "/nx monthly")
    send(33, "/nx notify")
    jobs = []
    notices = {}
    monkeypatch.setattr(api, "submit", lambda e, db: jobs.append((db.owner, e["end"])))
    monkeypatch.setattr(
        agent, "deliver", lambda db, k, text, **kw: notices.update({db.owner: text})
    )
    api.scheduled(root, datetime(2026, 3, 1, 8))
    assert set(jobs) == {(uid, "2026-02-28") for uid in (root.owner, a.owner)}
    api.scheduled(root, datetime(2026, 3, 3, 9))
    assert b.owner not in notices
    assert "leumi" in notices[a.owner] and "isracard" not in notices[a.owner]
    assert "isracard" in notices[root.owner]


def test_withdraw_reactivate_delete(bot):
    from financial_agent import membership

    root, send, out = bot
    db = enroll(bot)
    sibling = enroll(bot, 33)
    for other in [db, sibling, root]:
        other.put("transactions/demo", {"total": 400})
        other.file("documents/test.pdf", b"pdf")
    db.file("conversations/test.json", b"private")
    db.put("context/turns", {"content": "private"})
    send(22, "/privacy withdraw")
    assert not ids.current(db)
    assert not db.get("context/turns") and not db.size("conversations/test.json")
    assert db.file("documents/test.pdf") == b"pdf"
    send(11, "/nx reactivate " + db.owner + " 2", True)
    send(22, "/nx accept 1", True)
    assert not ids.resolve(root, "22")
    send(22, "/nx accept 3", True)
    assert ids.resolve(root, "22")
    send(11, "/nx suspend " + db.owner + " 1", True)
    assert ids.resolve(root, "22")
    send(22, "/delete_account")
    confirm = out[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    send(33, confirm, True)
    assert ids.current(sibling)
    send(22, confirm, True)
    assert not ids.resolve(root, "22")
    membership.cleanup(root, db.owner)
    assert not ids.resolve(root, "22", pending=True)
    assert not db.root.exists()
    for other in [sibling, root]:
        assert other.file("documents/test.pdf") == b"pdf"


def test_history_access(bot, monkeypatch):
    from financial_agent import history

    root, send, _ = bot
    db = enroll(bot)
    with history.capture(db, dict(type="chat", id="first", question="private")):
        history.delivered("answer")
    url = "/v1/dashboard/conversations/"
    monkeypatch.setenv("LOCAL_PASSWORD", "local")
    c = TestClient(api.app)
    assert c.get(url + "members").status_code == 401
    c.auth = ("owner", "local")
    user = c.get(url + "members").json()["people"][0]
    assert "chat" not in user and user["active"]
    payload = dict(member=db.owner, epoch=1, action="suspend")
    assert c.post(url + "members", json=payload).status_code == 403
    c.headers.update({"x-finance": "1"})
    assert not c.post(url + "list", json={}).json()["items"]
    data = dict(member=db.owner, conversation=history.visible(db)[0]["conversation"])
    assert c.post(url + "list", json=data).json()["items"][0]["question"] == "private"
    assert c.post(url + "members", json=payload).status_code == 200
    assert c.post(url + "list", json=data).status_code == 404
    assert c.post(url + "members", json=payload).status_code == 409


def test_private_import_report_and_reset(bot, monkeypatch):
    from financial_agent import agent, attachments

    root, send, _ = bot
    monkeypatch.setenv("PORTAL_URL", "https://example.invalid")
    monkeypatch.delenv("AI_ENABLED", raising=False)
    monkeypatch.setattr(
        attachments, "download", lambda f: b"date,merchant,amount\n2026-01-01,Fuel,42\n"
    )
    a, b = enroll(bot), enroll(bot, 33)
    outputs = []
    monkeypatch.setattr(
        agent,
        "deliver",
        lambda db, i, text, *args, **kwargs: outputs.append((db.owner, text)),
    )
    for who in (22, 33):
        send(who, "save file Isracard 2026-01", file=True)
    confirm = "/confirm_import " + a.get("context/import")["code"]
    send(33, confirm, True)
    assert not b.all("transactions")
    send(22, confirm, True)
    assert len(a.all("transactions")) == 1
    stale = "/confirm_import " + b.get("context/import")["code"]
    send(33, "/new")
    send(33, stale, True)
    send(22, "/report 2026-01-01 2026-01-31")
    assert outputs[-1][0] == a.owner and "portal" not in outputs[-1][1]
    assert a.all("documents")
    for other in (b, root):
        assert not other.all("transactions") and not other.all("documents")


def test_remove_and_restore(bot):
    root, send, out = bot
    db = enroll(bot)
    db.put("transactions/demo", {"total": 22})
    db.file("documents/test.pdf", b"pdf")

    def tap(index=0, who=11):
        cmd = out[-1]["reply_markup"]["inline_keyboard"][0][index]["callback_data"]
        send(who, cmd, True)
        return cmd

    send(11, "/remove")
    old_invite = ids.invite(root)
    pick = tap()
    tap(1)
    assert ids.current(db)
    send(11, pick, True)
    confirm = tap(who=22)
    assert ids.current(db)
    send(11, confirm, True)
    assert not ids.current(db)
    send(11, "/nx reactivate " + db.owner + " 2")
    assert ids.preferences(db)["status"] == "removed"
    assert not ids.claim(root, "22", old_invite, "Demo")
    send(11, "/invite")
    send(22, "/start " + out[-1]["text"].split("?start=")[1])
    send(22, "/nx en")
    send(11, "/nx approve " + db.owner + " 3")
    send(22, "/nx accept 3")
    send(11, confirm, True)
    assert ids.resolve(root, "22").uid == db.owner
    assert db.file("documents/test.pdf") == b"pdf" and db.all("transactions")


def test_research_household_delivery(bot, monkeypatch):
    from types import SimpleNamespace

    from financial_agent import agent, history, intelligence

    root, send, _ = bot
    db = enroll(bot)
    other = enroll(bot, 33)
    root.put("system/research_agent", dict(mode="full", audience="household"))
    sent = []
    calls = []

    def post(url, **kw):
        if url.endswith("sendMessage"):
            sent.append(kw["json"])
        return SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {"result": {"message_id": 123}},
        )

    def ask(db, role, value, **kw):
        calls.append((role, value))
        return dict(answer="SUPPORTED_SAMPLE", sources=["https://example.org/source"])

    monkeypatch.setenv("TELEGRAM_TOKEN", "synthetic")
    monkeypatch.setattr(agent.httpx, "post", post)
    monkeypatch.setattr(intelligence, "ask", ask)
    assert send(22, "Any kids shows this weekend?").status_code == 200
    assert "city" in sent[-1]["text"] and not calls
    assert send(22, "Kfar Saba").status_code == 200
    assert sent[-1]["chat_id"] == "22" and "SUPPORTED_SAMPLE" in sent[-1]["text"]
    command = sent[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    send(33, command, True)
    assert not other.get("preferences/research")
    send(22, command, True)
    assert db.get("preferences/research") == dict(city="Kfar Saba")
    send(22, "ומה לגבי רעננה?")
    assert "רעננה" in calls[-1][1] and "Kfar Saba" not in calls[-1][1]
    send(33, "weather today")
    assert "city" in sent[-1]["text"]
    assert not root.get("preferences/research")
    for item in history.visible(db):
        raw = str(history.read(db, item))
        assert "SUPPORTED_SAMPLE" not in raw and "example.org/source" not in raw
        assert command not in raw and "Kfar Saba" not in raw
    root.put("system/research_agent", dict(mode="legacy", audience="owner"))
    send(22, "news today")
    assert calls[-1][0] == "web-research"
    assert db.get("preferences/research") == dict(city="Kfar Saba")


@pytest.mark.parametrize("request_text", ["שכח הכל", "forget everything"])
def test_forget_prompt_precedes_reminder_draft(bot, request_text):
    root, send, out = bot
    root.put("context/reminder", {"expires": 1e12, "text": "demo"})
    send(11, request_text)
    assert root.get("context/confirm", {}).get("expires")
    assert root.get("context/reminder")
    send(11, "/forget confirm")
    assert not root.get("context/reminder")
