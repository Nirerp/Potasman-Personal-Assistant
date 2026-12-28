import pytest
from pydantic import ValidationError

from financial_agent import runtime
from financial_agent.agents.finance import Query, execute, mode
from financial_agent.agents.registry import REGISTRY
from financial_agent.store import Store


def test_owner_only(tmp_path, monkeypatch):
    db = Store(tmp_path)
    for configured in [None, "bad", "legacy", "full", "reads", {}]:
        db.put("system/finance_agent", {"mode": configured})
        assert mode(db) == (configured if configured in ("full", "reads") else "legacy")
    db.owner = "member"
    assert mode(db) == "legacy"
    db.owner = "personal"
    monkeypatch.setattr(db, "get", lambda *_: 1 / 0)
    assert mode(db) == "legacy"


def test_scope(tmp_path):
    db = Store(tmp_path)
    with pytest.raises(ValidationError):
        Query(action="summary", owner="member")
    with pytest.raises(PermissionError):
        REGISTRY.resolve("finance", "set_budget")
    with pytest.raises(PermissionError):
        execute(db, Query(action="summary"))
    db.put("system/finance_agent", {"mode": "reads"})
    token = runtime.current.set(runtime.AgentState())
    try:
        assert execute(db, Query(action="summary")) == "read"
        with pytest.raises(PermissionError):
            execute(db, Query(action="set_budget"))
        db.put("system/finance_agent", {"mode": "full"})
        assert execute(db, Query(action="set_budget")) == "preview"
    finally:
        runtime.current.reset(token)
