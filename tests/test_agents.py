import pytest
from pydantic import ValidationError

from financial_agent import runtime
from financial_agent.agents.context import ContextBuilder
from financial_agent.agents.contracts import AgentRequest, ExecutionContext
from financial_agent.agents.registry import GMAIL, REGISTRY
from financial_agent.agents.supervisor import route
from financial_agent.store import Store


def test_agent_contract(tmp_path):
    with pytest.raises(ValidationError):
        AgentRequest(text="inbox", language="en", owner="another")
    assert REGISTRY.resolve("gmail", "search_threads") == GMAIL
    for bad in ("list_events", "shell", "send_message"):
        with pytest.raises(PermissionError):
            REGISTRY.resolve("gmail", bad)
    db = Store(tmp_path)
    budget = runtime.AgentState(models=2, tools=3)
    token = runtime.current.set(budget)
    try:
        execution = ExecutionContext.capture(db, "v")
        assert execution.budget is budget
        assert runtime.authorize("google-action", runtime.model)
        assert not runtime.authorize("google-action", runtime.model)
        assert runtime.authorize("google-gmail", runtime.workspace)
        assert not runtime.authorize("google-gmail", runtime.workspace)
        assert execution.remaining == (0, 0)
    finally:
        runtime.current.reset(token)


def test_context_boundaries():
    old = {
        "selected": {"id": "private", "kind": "event"},
        "items": [{"kind": "event", "id": "secret"}],
        "clarifying": "calendar title",
        "last_read": {"action": "list_events", "query": "secret"},
        "pending": {"args": "secret"},
        "edit": {"action": "update_event", "subject": "secret"},
    }
    assert ContextBuilder.gmail(old) == {}
    assert route("open", old, 1) == "shared"
    assert route("summarize", old, 0) == "shared"
    mail = {
        "items": [{"kind": "thread", "id": "a", "body": "secret"}],
        "selected": {"kind": "message", "id": "b"},
        "last_read": {
            "action": "search_threads",
            "query": "is:unread",
            "secret": "body",
        },
    }
    scoped = ContextBuilder.gmail(mail)
    assert "secret" not in str(scoped)
    assert route("open", mail, 1) == "gmail"
    assert route("summarize", mail, 0) == "gmail"
    assert route("from_mail", mail, 0) == "shared"
    assert route("open", mail, 2) == "shared"


def test_owner_rollouts_are_independent_and_never_read_for_members(
    tmp_path, monkeypatch
):
    from financial_agent.agents import finance
    from financial_agent.agents.calendar import agent as calendar
    from financial_agent.agents.gmail import agent as gmail

    db = Store(tmp_path)
    db.put("system/gmail_agent", {"mode": "full"})
    db.put("system/calendar_agent", {"mode": "reads"})
    db.put("system/finance_agent", {"mode": "unsupported"})
    agents = (gmail, calendar, finance)
    assert [agent.mode(db) for agent in agents] == ["full", "reads", "legacy"]
    db.owner = "member"
    monkeypatch.setattr(db, "get", lambda *_: pytest.fail("member read owner config"))
    assert all(agent.mode(db) == "legacy" for agent in agents)
