"""Bounded graph. Only validated plans enter the read node."""

import json
from functools import lru_cache
from typing import TypedDict

from pydantic import ValidationError

from ... import observe
from ... import workspace as w
from ..contracts import AgentRequest, AgentResult, Reference
from ..registry import GMAIL
from ..supervisor import route
from .context import active
from .schemas import GmailPlan, Proposal, Reply


class State(TypedDict, total=False):
    request: AgentRequest
    plan: w.Plan
    result: AgentResult


def resolve(state: State) -> dict:
    session = active.get()
    plan = state["plan"]
    if route(plan.action, session.context, plan.index) != "gmail":
        raise PermissionError("Not a mail reference")
    return {"plan": plan}


def read(state: State) -> dict:
    name = (
        "gmail.search"
        if state["plan"].action
        in {"recent_mail", "search_threads", "list_drafts", "list_labels"}
        else "gmail.read"
    )
    with observe.stage(name):
        return read_result(state)


def read_result(state: State) -> dict:
    session = active.get()
    db, ctx, v = session.db, session.context, session.scope.version
    p = state["plan"]
    request = state["request"]
    he = request.language == "he"
    if p.index or p.action == "open":
        item = (
            w.select(db, v, ctx, p.index)
            if p.index
            else w.fetch(db, v, ctx["selected"])
        )
        if not item:
            return {
                "result": AgentResult(status="clarify", action=p.action, text=w.ASK)
            }
        if p.action == "open":
            return {
                "result": AgentResult(
                    status="answer",
                    action="open",
                    text=w.google_details.open_item(item, he),
                )
            }
    if p.action == "recent_mail":
        text = w.recent_text(db, v, p.count, session.ai, he, role="gmail-summary")
    elif p.action == "summarize":
        if not session.ai:
            return {
                "result": AgentResult(status="clarify", action=p.action, text=w.ASK)
            }
        item = w.fetch(db, v, ctx["selected"])
        text = w.private_summary(
            db,
            item.get("plaintextBody") or "",
            item.get("snippet") or "",
            he,
            role="gmail-summary",
        )
    elif p.action in {"list_labels", "list_drafts", "search_threads"}:
        text = w.list_text(db, v, p, w.arguments(p, {}, {}), he)
    else:
        raise PermissionError("Unexpected Gmail read")
    return {"result": AgentResult(status="answer", action=p.action, text=text)}


def next_step(state: State) -> str:
    return (
        "propose"
        if state["plan"].action in GMAIL.proposals | {"draft_reply"}
        else "read"
    )


@observe.measured("gmail.propose")
def propose(state: State) -> dict:
    session = active.get()
    db, ctx, v = session.db, session.context, session.scope.version
    plan = state["plan"]
    unclear = {"result": AgentResult(status="clarify", action=plan.action, text=w.ASK)}
    if plan.index and not w.select(db, v, ctx, plan.index):
        return unclear
    ref = ctx.get("selected", {})
    if plan.action == "draft_reply":
        if ref.get("kind") != "message" or not session.ai:
            return unclear
        message = w.fetch(db, v, ref)
        content = (message.get("plaintextBody") or "")[:6000]
        if not content:
            return unclear
        fields = w.intelligence.ask(
            db,
            "gmail-reply",
            json.dumps(
                dict(request=state["request"].text, content=content), ensure_ascii=False
            ),
        )
        try:
            reply = Reply.model_validate(fields)
        except ValidationError:
            return unclear
        plan = w.Plan(action="reply", body=reply.body)
    if plan.action not in GMAIL.proposals:
        raise PermissionError("Unexpected proposal")
    bounded = GmailPlan.model_validate(
        plan.model_dump(include=set(GmailPlan.model_fields))
    )
    return {
        "result": Proposal(
            action=plan.action, plan=bounded, selected=Reference(**ref) if ref else None
        )
    }


@lru_cache(maxsize=1)
def graph():
    from langgraph.graph import END, START, StateGraph

    builder = StateGraph(State)
    builder.add_node("resolve", resolve)
    builder.add_node("read", read)
    builder.add_edge(START, "resolve")
    builder.add_node("propose", propose)
    builder.add_conditional_edges("resolve", next_step, ["read", "propose"])
    builder.add_edge("propose", END)
    builder.add_edge("read", END)
    return builder.compile(checkpointer=False)
