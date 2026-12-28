"""Authorize a typed finance request. Callers keep the ledger and execute tools."""

from typing import Literal

from ... import identity, observe
from ...store import Store
from ..contracts import Contract, ExecutionContext
from ..registry import FINANCE, REGISTRY


class Query(Contract):
    action: Literal[
        "summary",
        "comparison",
        "installments",
        "merchant",
        "recurring",
        "pending",
        "budgets",
        "set_budget",
        "categorize",
        "remember",
    ]
    language: Literal["he", "en"] = "he"


def mode(db: Store) -> str:
    if db.owner != identity.OWNER or db.context is not None:
        return "legacy"
    try:
        configured = db.get("system/finance_agent", {}).get("mode")
    except Exception:
        observe.emit("supervisor.route", "fallback", rollout="legacy")
        return "legacy"
    return configured if configured in ("reads", "full") else "legacy"


def _decision(action: str, rollout: str) -> Literal["read", "preview"]:
    with observe.stage("finance.validate"):
        if rollout not in ("reads", "full"):
            raise PermissionError("Inactive finance agent")
        if action in FINANCE.proposals:
            if rollout != "full":
                raise PermissionError("Read only")
            return "preview"
        REGISTRY.resolve("finance", action)
        return "read"


def execute(db: Store, query: Query) -> Literal["read", "preview"]:
    """Resolve permissions only. Dispatchers invoke registered tools under the shared budget."""
    rollout = mode(db)
    observe.emit(
        "supervisor.route",
        agent="finance",
        agent_version=FINANCE.version,
        rollout=rollout,
        tool=query.action,
    )
    scope = ExecutionContext.capture(db, FINANCE.version)
    if scope.remaining[1] <= 0:
        raise PermissionError("Tool limit")
    with observe.stage(
        "finance.agent", agent="finance", agent_version=FINANCE.version, rollout=rollout
    ):
        decision = _decision(query.action, rollout)
        scope.verify(db, FINANCE.version)
        return decision
