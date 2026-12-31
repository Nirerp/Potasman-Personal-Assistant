from financial_agent import dialogue as d
from financial_agent.agent import chat
from financial_agent.store import Store, key


def test_memory(tmp_path, monkeypatch):
    db = Store(tmp_path)
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    calls = []

    def ask(db, role, value):
        calls.append(value)
        return {"answer": "Hello", "summary": "User likes biking"}

    monkeypatch.setattr(d.intelligence, "ask", ask)

    def say(q):
        return d.converse(db, dict(id=q, question=q))

    assert "Saved" in say("Remember that I like bikes")
    assert "Only" in say("/remember bank number")
    assert "Only" in say("/remember my expenses")
    assert "Only" in say("/remember code 123")
    for i in range(10):
        assert say("Tell me about bikes " + str(i)) == "Hello"
    assert "I like bikes" in calls[0]
    assert "likes biking" in say("/memory")
    assert len(d.recent(db)) == 2
    assert "private" in say("my password")
    assert "private" in say("a 5\nb 6")
    assert len(calls) == 11
    mid = db.all("memories")[0]["id"]
    assert "Cleared" in say("/forget " + mid)
    assert not d.recent(db)
    assert mid not in say("/memory")
    say("/memory off")
    assert say("/remember cats") == "/memory off"
    say("Hello there")
    assert not d.recent(db)
    say("/memory on")
    db.put("events/old", dict(id="old", created=1, type="chat", question="hello"))
    assert "Confirm" in say("/forget all")
    assert "Cleared" in say("/forget confirm")
    assert not db.all("memories")
    assert "question" not in db.get("events/old")
    assert "Cleared" not in say("/forget confirm")
    chat(db, dict(id="hello", question="שלום"))
    assert db.get("messages/" + key("hello"))["sent"]
    assert not db.all("reports")
    db.put("context/turns", dict(items=[dict(at=1)]))
    db.put("context/topic", dict(expires=1))
    d.clean(db)
    assert not db.get("context/topic") and not d.recent(db)


def test_forget_all_clears_only_unfinished_work(tmp_path):
    db = Store(tmp_path)
    drafts = ("context/reminder", "context/budget_edit")
    saved = (
        "reminders/scheduled",
        "transactions/paid",
        "goals/setup",
        "documents/saved",
        "google/link",
    )
    for path in drafts + saved:
        db.put(path, {"kept": True})
    d.control(db, "/memory off")
    d.control(db, "שכח הכל")
    assert all(db.get(path) for path in drafts)
    d.control(db, "/forget confirm")
    assert not any(db.get(path) for path in drafts)
    assert all(db.get(path) for path in saved)


def test_expired_drafts_are_swept(tmp_path):
    db = Store(tmp_path)
    db.put("context/budget_edit", {"expires": 1})
    db.put("context/reminder", {"expires": 1e12})
    d.clean(db)
    assert not db.get("context/budget_edit")
    assert db.get("context/reminder")
