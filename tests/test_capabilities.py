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


@pytest.mark.parametrize(
    "usage",
    [
        dict(queries=295, unknown_query_count=1, inflight_queries=2),
        dict(queries=299),
        dict(usd=3.945),
        dict(calls=400),
    ],
)
def test_help_matches_public_search_reservation(tmp_path, monkeypatch, usage):
    from financial_agent import allowance, capabilities
    from financial_agent.store import now

    db = Store(tmp_path)
    monkeypatch.setenv("AI_ENABLED", "1")
    path = "usage/" + str(now().date())[:7]
    db.put("system/research_agent", dict(mode="full", audience="owner"))
    db.put(path, usage)
    assert allowance.reserve(db, path, True, public=True) is None
    assert "Currently unavailable · Search Google" in capabilities.help_text(
        db, "/help", "en"
    )


def test_help_uses_actual_search_rollout(tmp_path, monkeypatch):
    from financial_agent import allowance, capabilities, identity
    from financial_agent.store import now

    root = Store(tmp_path)
    monkeypatch.setenv("AI_ENABLED", "1")
    path = "usage/" + str(now().date())[:7]
    root.put(path, dict(queries=296, inflight_queries=3))
    unavailable = "Currently unavailable · Search Google"
    assert unavailable not in capabilities.help_text(root, "/help", "en")
    root.put("system/research_agent", dict(mode="full", audience="owner"))
    assert unavailable in capabilities.help_text(root, "/help", "en")
    member = root.scoped(identity.UserContext("a" * 32, "22"))
    assert unavailable not in capabilities.help_text(member, "/help", "en")
    assert allowance.reserve(root, path, True)["inflight_queries"] == 3
