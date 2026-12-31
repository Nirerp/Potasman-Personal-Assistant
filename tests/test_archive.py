import pytest

from financial_agent import agent
from financial_agent import archive as a
from financial_agent.store import Store, key


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.delenv("PROJECT_ID", raising=False)
    monkeypatch.setenv("TELEGRAM_TOKEN", "synthetic")
    monkeypatch.setenv("CHAT_ID", "42")
    monkeypatch.delenv("AI_ENABLED", raising=False)
    calls = []

    class Result:
        def raise_for_status(self):
            pass

        def json(self):
            return {"result": {"message_id": 123}}

    def post(url, **kw):
        calls.append((url.split("/")[-1], kw))
        return Result()

    monkeypatch.setattr(a.httpx, "post", post)
    return Store(tmp_path), calls


def test_archive(box):
    db, calls = box
    rid = key("pdf")
    doc = a.save(db, rid, "שלום", b"%PDFexample")
    assert a.save(db, rid, "ignored", b"") == doc
    assert a.stats(db) == {"bytes": 11, "count": 1}
    for _ in range(2):
        a.send(db, "send", doc)
    assert len(calls) == 1 and calls[0][0] == "sendDocument"
    e = dict(id="x")
    assert "1 PDFs" in a.handle(db, e, "/documents general")
    assert len(e["buttons"]) == 1
    assert "0 PDFs" in a.handle(db, e, "/documents financial")
    assert a.command(db, "show my documents", e) == "/documents"
    assert a.command(db, "send my November report again", e).endswith("-11")
    assert a.command(db, "send my 2026-03 report again", e) == "/document 2026-03"
    assert a.command(db, "delete that PDF".lower(), e) == "/delete_document that"
    assert "Choose" in a.handle(db, e, "/document invalid")
    assert "Expired" in a.handle(db, e, "/confirm_delete " + rid)
    assert "Delete" in a.handle(db, e, "/delete_document that")
    assert "Deleted" in a.handle(db, e, e["buttons"][0][0]["callback_data"])
    assert not db.all("documents")
    assert not db.size(doc["path"])


def test_legacy(box):
    db, calls = box
    rid = key("previous")
    db.put("events/" + rid, dict(id=rid, status="done"))
    db.put("reports/" + rid, dict(start="2026-01-01", end="2026-01-31"))
    db.file("reports/" + rid + ".pdf", b"%PDF")
    assert a.index(db)[0]["size"] == 4
    assert not a.handle(db, dict(id="a"), "/document 2026-01")
    assert calls[0][0] == "sendDocument"
    a.purge(db, a.index(db)[0])
    assert not db.all("reports")
    assert not a.index(db)


def test_telegram_artifacts(box):
    db, calls = box

    def say(q, **kw):
        agent.chat(db, dict(id=key(q), question=q, **kw))

    say("PDF\nHello world")
    say("PDF\nHello world")
    assert [m for m, _ in calls] == ["sendDocument"]
    say("/documents", callback="1")
    assert calls[-2][0] == "answerCallbackQuery"
    assert calls[-1][1]["json"]["reply_markup"]
    say("show a graph")
    assert "Chart" in calls[-1][1]["json"]["text"]
    say("line chart\nא: 1\nב: 2")
    assert calls[-2][0] == "sendPhoto"
    say("/report")
    assert {d["kind"] for d in db.all("documents")} == {"financial", "general"}
    assert [m for m, _ in calls].count("sendDocument") == 2


def test_callback(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from financial_agent.api import app, store

    monkeypatch.chdir(tmp_path)
    for k in ("TELEGRAM_TOKEN", "AI_ENABLED", "PROJECT_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("TELEGRAM_SECRET", "synthetic")
    monkeypatch.setenv("CHAT_ID", "42")
    store.cache_clear()
    c = TestClient(app)

    def callback(user, command):
        return c.post(
            "/v1/webhooks/telegram",
            headers={"x-telegram-bot-api-secret-token": "synthetic"},
            json={
                "update_id": 1,
                "callback_query": {
                    "id": "1",
                    "from": {"id": user},
                    "message": {"chat": {"id": 42, "type": "private"}},
                    "data": command,
                },
            },
        )

    assert callback(42, "/budget fuel 15").status_code == 403
    assert callback(43, "/documents all 0").status_code == 403
    assert callback(42, "/documents all 0").json()["status"] == "done"
    store.cache_clear()


def test_month_boundaries(box):
    db = box[0]
    assert a.command(db, "send the report again, maybe as pdf", {}) == "/documents"
    for text in ("send May 2025 report again", "שלח שוב דוח למאי 2025"):
        assert a.command(db, text, {}) == "/document 2025-05"
