"""One invocation, one private scope. Exceptions never re-enter legacy dispatch."""

import re

from ... import google_intent, identity, observe
from ... import workspace as w
from ...store import Store
from ..context import ContextBuilder
from ..contracts import AgentRequest, AgentResult, ExecutionContext, Reference
from ..registry import GMAIL
from ..supervisor import route
from .context import Session, active
from .graph import graph


def mode(db: Store) -> str:
    if db.owner != identity.OWNER or db.context is not None:
        return "legacy"
    try:
        value = db.get("system/gmail_agent", {}).get("mode")
    except Exception:
        observe.emit("supervisor.route", "fallback", rollout="legacy")
        return "legacy"
    return value if value in ("reads", "full") else "legacy"


def planner(request: str, ctx: dict, rollout: str) -> str:
    if (
        rollout == "full"
        and ctx.get("edit", {}).get("action") in GMAIL.proposals
        and "calendar" not in google_intent.services(request)
    ):
        return (
            "gmail-compose"
            if ctx["edit"]["action"] in {"send_message", "create_draft", "update_draft"}
            else "gmail-intent"
        )
    if (
        rollout == "legacy"
        or google_intent.services(request) != ["gmail"]
        or ctx.get("edit")
        or ctx.get("clarifying")
    ):
        return "google-action"
    if rollout == "full" and re.search(
        r"(?i)\b(?:reply|response|respond)\b|תשובה|תגובה|השב", request
    ):
        return "gmail-intent"
    if rollout == "full" and re.search(
        r"(?i)^(?:please )?(?:draft|send|write|compose|create a draft|edit draft|שלח|כתוב|נסח|צור טיוטה)",
        request.strip(),
    ):
        return "gmail-compose"
    if rollout == "reads" and re.search(
        r"(?i)\b(?:draft|send|reply|forward|trash|label|delete|compose|write)\b|שלח|העבר|כתוב|השב|טיוט|אשפה|מחק|תווית",
        request,
    ):
        return "google-action"
    if re.search(r"(?i)\b(?:find|search|look up)\b|חפש|מצא", request):
        return "gmail-search"
    return "gmail-intent"


def handles(rollout: str, p: w.Plan, ctx: dict) -> bool:
    if rollout == "full" and p.action in GMAIL.proposals | {"draft_reply"}:
        return route(p.action, ctx, p.index) == "gmail"
    return (
        rollout in ("reads", "full")
        and p.action
        in {
            "open",
            "recent_mail",
            "summarize",
            "list_labels",
            "list_drafts",
            "search_threads",
        }
        and route(p.action, ctx, p.index) == "gmail"
    )


def run(
    db: Store, row: dict, ctx: dict, request: str, p: w.Plan, initial_session: int
) -> AgentResult:
    scope = ExecutionContext.capture(db, row["version"])
    if scope.session != initial_session:
        raise PermissionError("Session changed")
    with observe.stage("gmail.context", context_chars=len(request)):
        scoped = ContextBuilder.gmail(ctx)
    session = Session(db, scope, bool(row.get("ai")), scoped)
    he = (
        w.summary_hebrew(request)
        if p.action in {"recent_mail", "summarize"}
        else bool(re.search("[א-ת]", request))
    )
    task = AgentRequest(
        text=request,
        language="he" if he else "en",
        selected=Reference(**scoped["selected"]) if scoped.get("selected") else None,
        items=tuple(Reference(**r) for r in scoped.get("items", [])),
    )
    token = active.set(session)
    try:
        with observe.stage(
            "gmail.agent", agent=GMAIL.name, agent_version=GMAIL.version
        ) as meta:
            result = graph().invoke(
                {"request": task, "plan": p}, config={"recursion_limit": 6}
            )["result"]
            session.verify()
            meta.update(
                model_attempts=scope.budget.models, tool_calls=scope.budget.tools
            )
        return result
    finally:
        active.reset(token)
