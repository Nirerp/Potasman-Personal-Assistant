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


def test_every_finance_action_has_one_permission_path(tmp_path):
    from typing import get_args

    from financial_agent.agents.registry import FINANCE

    db = Store(tmp_path)
    actions = set(get_args(Query.model_fields["action"].annotation))
    assert actions == FINANCE.tools | FINANCE.proposals
    assert FINANCE.tools.isdisjoint(FINANCE.proposals)
    token = runtime.current.set(runtime.AgentState())
    try:
        for rollout in ("legacy", "reads", "full"):
            db.put("system/finance_agent", {"mode": rollout})
            for action in actions:
                query = Query(action=action)
                if rollout == "legacy" or (
                    rollout == "reads" and action in FINANCE.proposals
                ):
                    with pytest.raises(PermissionError):
                        execute(db, query)
                else:
                    assert execute(db, query) == (
                        "preview" if action in FINANCE.proposals else "read"
                    )
        runtime.current.get().tools = runtime.TOOL_LIMIT
        with pytest.raises(PermissionError, match="Tool limit"):
            execute(db, Query(action="summary"))
    finally:
        runtime.current.reset(token)
