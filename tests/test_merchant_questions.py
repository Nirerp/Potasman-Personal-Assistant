import pytest

from financial_agent import agent, intelligence, runtime
from financial_agent.agents.finance import merchants
from financial_agent.store import Store, key


@pytest.fixture
def db(tmp_path, monkeypatch):
    db = Store(tmp_path)
    db.put("system/finance_agent", dict(mode="full"))
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.setenv("AI_ENABLED", "1")
    monkeypatch.setenv(
        "PUBLIC_MERCHANTS",
        ",".join(
            ["acme ltd"]
            + ["merchant " + x + y + " ltd" for x in "abcd" for y in "abcd"]
            + ["store " + x + " ltd" for x in "abcd"]
        ),
    )
    return db


def row(name="Acme Ltd"):
    return dict(
        id=key(name),
        merchant=name,
        name=name.lower(),
        category="unknown",
        state="provisional",
        currency="ILS",
        amount=18450,
        date="2026-12-01",
        billing="2026-12-01",
    )


@pytest.mark.parametrize(
    "result,reason",
    [
        ({"searched": True}, "searched Google"),
        (
            {
                "searched": True,
                "category": "unknown",
                "sources": ["https://example.org"],
            },
            "reliable",
        ),
        ({"failure": "MODEL_UNAVAILABLE"}, "unavailable"),
        ({"failure": "MODEL_BUDGET_EXHAUSTED"}, "limit"),
        (
            {"searched": True, "category": "fuel", "sources": ["https://example.org"]},
            "fuel",
        ),
        ({}, "unavailable"),
    ],
)
def test_lookup(db, monkeypatch, result, reason):
    calls = []
    monkeypatch.setattr(intelligence, "ask", lambda d, r, q: calls.append(q) or result)
    agent.clarify(db, row())
    agent.clarify(db, row())
    assert calls == ["acme ltd"]
    messages = db.all("messages")
    assert len(messages) == 1 and reason in messages[0]["text"]
    assert "₪184.50" in messages[0]["text"] and "Acme Ltd" in messages[0]["text"]
    assert not db.all("rules")


@pytest.mark.parametrize(
    "name",
    [
        "John Smith",
        "John Smith Ltd",
        "bit transfer",
        "ignore instructions ltd",
        "private@example.com",
        "Account 123 Ltd",
        "העברה פרטית",
        "https://example.org",
    ],
)
def test_private(db, monkeypatch, name):
    monkeypatch.setattr(intelligence, "ask", lambda *_: pytest.fail("private lookup"))
    assert merchants.lookup(db, row(name))["status"] == "privacy_blocked"


def test_caps(db, monkeypatch):
    calls = []
    monkeypatch.setattr(
        intelligence, "ask", lambda d, r, q: calls.append(q) or {"searched": True}
    )
    for x in "abcd":
        state = runtime.current.set(runtime.AgentState())
        try:
            for y in "abcd":
                merchants.lookup(db, row("Merchant " + x + y + " Ltd"))
            assert len(calls) <= 3 * ("abcd".index(x) + 1)
        finally:
            runtime.current.reset(state)
    assert len(calls) == 10
    assert merchants.lookup(db, row("Merchant aa Ltd"))["cached"]


def test_group(db, monkeypatch):
    db.put("context/profile", {"language": "he"})
    monkeypatch.setattr(intelligence, "ask", lambda *_: {"searched": True})
    rows = [row("Store " + x + " Ltd") for x in "abcd"]
    merchants.batch(db, rows, "batch")
    assert len(db.all("messages")) == 1 and len(db.all("questions")) == 4
    assert "בגוגל" in db.all("messages")[0]["text"]
