from financial_agent import agent, dialogue, spending
from financial_agent.ledger import previous
from financial_agent.store import Store, key, now


def test_spending(tmp_path, monkeypatch):
    db = Store(tmp_path)
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.delenv("AI_ENABLED", raising=False)
    messages = []
    monkeypatch.setattr(
        agent,
        "deliver",
        lambda db, ident, text, image=None, **kwargs: messages.append((text, image)),
    )
    today = now().date()
    for i, (day, amount, cat) in enumerate(
        [
            (today, 2100, "fuel"),
            (today, 10000, "clothing"),
            (previous(today), 1900, "fuel"),
        ]
    ):
        db.put(
            "transactions/" + str(i),
            dict(
                id=str(i),
                state="provisional",
                category=cat,
                merchant="Secret",
                name="secret",
                date=str(day),
                billing=str(day),
                currency="ILS",
                amount=amount,
                source="apple-pay",
            ),
        )

    def say(q):
        agent.chat(db, dict(id=key(q), question=q))
        return messages[-1]

    assert "21.00" in say("How much have I spent on fuel?")[0]
    assert not db.all("documents")
    assert "19.00" in say("compare that with last month")[0]
    assert say("Show me a graph")[1].startswith(b"\x89PNG")
    assert "21.00" in say("כמה הוצאתי על דלק?")[0]
    assert "121.00" in say("my expenses")[0]
    assert "Secret" not in messages[-1][0]
    assert "121.00" in say("make that a PDF")[0]
    assert len(db.all("documents")) == 1
    assert "dates" in say("/report 2025-02-30")[0]
    assert not spending.resolve(db, "what is spending?")
    dialogue.control(db, "/memory off")
    assert not spending.resolve(db, "compare that")


def test_near_misses(tmp_path, monkeypatch):
    from financial_agent import artifacts, intelligence

    db = Store(tmp_path)
    spending.remember(
        db, "finance", category="fuel", start="2026-01-01", end="2026-01-31"
    )
    assert spending.resolve(db, "what about groceries?")["category"] == "groceries"
    assert not spending.resolve(db, "what about shows in kfar saba?")
    assert not spending.resolve(db, "make a PDF about whales")
    assert not artifacts.requested("what is a graph database?")
    assert not artifacts.requested("What is the PDF format?")
    monkeypatch.setattr(intelligence, "ask", lambda *args: {"answer": "Definition"})
    assert (
        dialogue.converse(db, dict(question="What is spending?", id="q"))
        == "Definition"
    )
    assert not dialogue.recent(db)
    spending.remember(db, "web")
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    agent.chat(db, dict(id="x", question="make that a PDF"))
    assert not db.all("documents")


def test_billing_windows(tmp_path):
    from datetime import date, timedelta

    db = Store(tmp_path)
    today = now().date()
    assert spending.resolve(db, "כמה הוצאתי אתמול")["start"] == str(
        today - timedelta(days=1)
    )
    assert spending.resolve(db, "how much did I spend today")["start"] == str(today)
    week = spending.resolve(db, "my expenses last week")
    assert date.fromisoformat(week["start"]).weekday() == 6
    assert date.fromisoformat(week["end"]) - date.fromisoformat(
        week["start"]
    ) == timedelta(days=6)
    assert spending.resolve(db, "my spending this week")["end"] == str(today)
    assert spending.resolve(db, "my expenses last quarter")["clarify"]


def test_signed_totals_without_dataframe(tmp_path, monkeypatch):
    import sys

    from financial_agent import ledger

    db = Store(tmp_path)
    day = now().date()
    assert ledger.summary(db, day, day)["amounts"] == {}
    for i, (cat, n) in enumerate(
        [("fuel", 10), ("food", 50), ("fuel", -30), ("other", 5), ("other", -5)]
    ):
        db.put(
            f"transactions/{i}",
            dict(
                id=str(i),
                state="confirmed",
                date=str(day),
                billing=str(day),
                category=cat,
                name=cat,
                merchant=cat,
                currency="ILS",
                amount=n,
                source="test",
            ),
        )
    monkeypatch.setitem(sys.modules, "polars", None)
    result = ledger.summary(db, day, day)
    assert list(result["amounts"].items()) == [
        ("food", 50),
        ("other", 0),
        ("fuel", -20),
    ]
    assert result["total"] == 30
