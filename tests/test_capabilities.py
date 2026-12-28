import pytest

from financial_agent import agent, intelligence
from financial_agent.store import Store


@pytest.mark.parametrize(
    "q,expected",
    [
        ("Hey, what can you help me out with today?", "Google"),
        ("מה אתה יכול לעשות היום?", "הוצאות"),
        ("/help", "/documents"),
        ("/capabilities", "PDF"),
        ("Can you check the weather?", "Kfar Saba"),
        ("Can you send emails?", "cannot send"),
        ("Can you access my bank directly?", "no direct"),
        ("Can you analyze Excel files?", "Excel"),
        ("can you book flights?", "/help"),
    ],
)
def test_help_without_model(tmp_path, monkeypatch, q, expected):
    db = Store(tmp_path)
    replies = []
    monkeypatch.setattr(intelligence, "ask", lambda *_: pytest.fail("model call"))
    monkeypatch.setattr(
        agent, "deliver", lambda db, i, text, **kw: replies.append(text)
    )
    agent.chat(db, dict(id="x", question=q))
    assert expected in replies[0]
    assert not db.all("reports")


def test_budget_and_context(tmp_path, monkeypatch):
    from financial_agent import capabilities
    from financial_agent.store import now

    db = Store(tmp_path)
    monkeypatch.setenv("AI_ENABLED", "1")
    db.put("usage/" + str(now().date())[:7], dict(queries=300))
    db.put("context/settings", dict(enabled=False))
    result = capabilities.help_text(db, "/help", "en")
    assert "Currently unavailable · Search Google" in result
    assert "Memory off" in result
    assert "Currently unavailable · Chat" not in result
    assert not capabilities.specific("can you check the weather in kfar saba today?")
    assert all(name in capabilities.SKILLS for name in capabilities.CATALOG)
