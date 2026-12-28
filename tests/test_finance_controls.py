import itertools

import pytest

from financial_agent import agent, identity
from financial_agent.store import Store, key


@pytest.fixture
def chat(tmp_path, monkeypatch):
    db = Store(tmp_path)
    db.put("system/finance_agent", {"mode": "full"})
    ids = itertools.count()
    out = []
    monkeypatch.setattr(
        agent,
        "deliver",
        lambda db, i, text, **kw: out.append((text, kw.get("buttons"))),
    )

    def send(q):
        agent.run(db, dict(id=str(next(ids)), question=q, type="chat"))
        return out[-1]

    return db, send


def button(message, i=0):
    return message[1][0][i]["callback_data"]


def test_budget(chat):
    db, send = chat
    p = send("set a ₪1,500 grocery budget")
    assert not db.all("goals") and "1,500" in p[0]
    send(button(p, 1))
    send(button(p))
    assert not db.all("goals")
    p = send("/budget fuel 400")
    send(button(p, 2))
    send(button(p))
    assert not db.all("goals")
    p = send("תקציב דלק 400")
    db.put("system/finance_agent", {"mode": "legacy"})
    send(button(p))
    assert db.get("goals/fuel")["limit"] == 40000
    db.put("goals/fuel", {"limit": 50000})
    send(button(p))
    assert db.get("goals/fuel")["limit"] == 50000


@pytest.mark.parametrize("change", ["time", "session", "target"])
def test_stale(chat, change, monkeypatch):
    db, send = chat
    p = send("/budget fuel 400")
    if change == "time":
        import time

        future = time.time() + 301
        monkeypatch.setattr(time, "time", lambda: future)
    if change == "session":
        identity.reset(db, "reset")
    if change == "target":
        db.put("goals/fuel", dict(limit=60000))
    send(button(p))
    assert db.get("goals/fuel", {}).get("limit") != 40000


def test_purchase_then_rule(chat):
    db, send = chat
    ident = key("car")
    path = "transactions/" + ident
    db.put(
        path,
        dict(
            id=ident,
            category="unknown",
            merchant="Acme",
            name="acme",
            amount=12500,
            state="confirmed",
            billing="2026-12-02",
            date="2026-12-02",
            currency="ILS",
        ),
    )
    db.put("questions/" + ident[:10], dict(id=ident, open=True))
    preview = send(ident[:10] + " זה המוסך שלי")
    assert "Acme" in preview[0] and db.get(path)["category"] == "unknown"
    offer = send(button(preview))
    assert db.get(path)["category"] == "transport" and not db.all("rules")
    send(button(offer))
    assert db.get("rules/" + key("acme"))["category"] == "transport"


def test_multiline_never_writes(chat):
    db, send = chat
    ident = key("fuel")
    path = "transactions/" + ident
    db.put(
        path,
        dict(
            id=ident,
            category="unknown",
            merchant="Demo",
            name="demo",
            amount=100,
            state="confirmed",
            billing="2026-12-02",
            date="2026-12-02",
            currency="ILS",
        ),
    )
    db.put("questions/" + ident[:10], dict(id=ident, open=True))
    send(ident[:10] + " fuel\nalways")
    assert not db.all("rules") and db.get(path)["category"] == "unknown"


def test_repeat_delivery(chat, monkeypatch):
    db, send = chat
    command = button(send("/budget fuel 500"))
    replies = []
    monkeypatch.setattr(
        agent, "deliver", lambda db, i, text, **kw: replies.append(text)
    )
    for _ in range(2):
        agent.run(db, dict(type="chat", question=command, id="same"))
    assert replies == ["Saved", "Saved"]


def test_recent_private_answer(chat):
    from financial_agent.agents.finance import merchants

    db, send = chat
    ident = key("store")
    row = dict(
        id=ident,
        category="unknown",
        merchant="Shop",
        name="shop",
        amount=1200,
        state="confirmed",
        billing="2026-12-02",
        date="2026-12-02",
        currency="ILS",
    )
    db.put("transactions/" + ident, row)
    merchants.remember(db, row, dict(status="no_match"))
    text, buttons = send("it was for fuel")
    assert "Shop" in text and buttons
    assert db.get("transactions/" + ident)["category"] == "unknown"


def test_hebrew_budget_edit(chat):
    db, send = chat
    first = send("עדכן את תקציב הדלק ל־438 ש״ח")
    assert "₪438.00" in first[0]
    prompt = send(button(first, 1))
    assert "דלק" in prompt[0] and "438" in prompt[0]
    second = send("439.50")
    assert "דלק" in second[0] and "₪439.50" in second[0]
    send(button(second, 2))
    send(button(first))
    assert not db.all("goals")


def test_budget_edit_stays_scoped(chat):
    db, send = chat
    prompt = send(button(send("change my clothing budget to 150"), 1))
    assert "clothing" in prompt[0] and "150" in prompt[0]
    identity.reset(db, "new")
    assert not send("225")[1]
    assert not db.all("goals")
