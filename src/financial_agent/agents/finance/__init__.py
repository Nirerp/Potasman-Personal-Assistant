"""Only typed task metadata enters the graph. Keep the ledger in the worker."""

from functools import lru_cache
from typing import Literal, TypedDict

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


class State(TypedDict):
    query: Query
    rollout: str

    decision: Literal["read", "preview"]


def validate(state: State) -> dict:
    with observe.stage("finance.validate"):
        action = state["query"].action
        if state["rollout"] == "legacy":
            raise PermissionError("Inactive finance agent")
        if action in FINANCE.proposals:
            if state["rollout"] != "full":
                raise PermissionError("Read only")
        else:
            REGISTRY.resolve("finance", action)
    return {"query": state["query"]}


@lru_cache(maxsize=1)
def graph():
    from langgraph.graph import END, START, StateGraph

    builder = StateGraph(State)
    builder.add_node("validate", validate)
    builder.add_edge(START, "validate")
    for node in ("read", "preview"):
        builder.add_node(node, lambda state, decision=node: {"decision": decision})
        builder.add_edge(node, END)
    builder.add_conditional_edges(
        "validate",
        lambda s: "preview" if s["query"].action in FINANCE.proposals else "read",
        ["read", "preview"],
    )
    return builder.compile(checkpointer=False)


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
        result = graph().invoke({"query": query, "rollout": rollout})
        scope.verify(db, FINANCE.version)
        return result["decision"]
