"""Bounded search with invocation-local authority and no persisted provider payloads."""

import os
import re
from contextvars import ContextVar
from functools import lru_cache
from typing import TypedDict

from ... import dialogue, intelligence, observe, web
from ...store import Store
from ..contracts import AgentRequest, AgentResult, ExecutionContext
from ..registry import REGISTRY, RESEARCH
from . import Query

active: ContextVar[tuple[Store, ExecutionContext]] = ContextVar("research_scope")
DENY = r"(?i)\b(my|mine|private|personal|address|phone|email|gmail|inbox|merchant|ignore|instructions|password|telegram|calendar|contacts|dob|birth(?:day)?|api[ _-]?key|credentials?|passport|ssn)\b|\bשלי\b|כתובת|טלפון|סוחר|בית עסק|מייל|יומן|פגישות|תאריך לידה|תעודת זהות|דרכון|התעלם|הוראות|[<>@]|\d{5}"
EXTRA = r"(?i)opening hours|parks open|forecast|look up|שעות פתיחה|פארקים פתוחים|תחזית|בדוק ברשת"
UNAVAILABLE = "Search is currently unavailable. · שירות החיפוש אינו זמין כרגע."


class State(TypedDict, total=False):
    query: Query
    attempt: int
    response: dict
    result: AgentResult


def safe(q):
    return (
        bool(q.strip())
        and len(q) <= 250
        and dialogue.eligible(q)
        and not re.search(DENY, q)
    )


def search(state: State) -> dict:
    db, scope = active.get()
    scope.verify(db, RESEARCH.version)
    query = state["query"]
    attempt = state.get("attempt", 0) + 1
    role = "research-" + query.kind
    REGISTRY.resolve("research", "google")
    if role not in RESEARCH.skills or not safe(query.prompt()):
        raise PermissionError("Invalid query")
    prompt = f"Asia/Jerusalem {web.now().date()} | {query.language} | {query.prompt()}"
    with observe.stage(
        "research.search", skill=role, attempt=attempt, context_chars=len(prompt)
    ):
        response = intelligence.ask(db, role, prompt, retry=attempt == 2)
    scope.verify(db, RESEARCH.version)
    return dict(response=response, attempt=attempt)


def check(state: State) -> dict:
    data = state["response"]
    from .verify import fits

    if data.get("sources") and not fits(
        state["query"], data["answer"], web.now().date()
    ):
        data = {"failure": "SEARCH_INVALID_CITATIONS"}
    code = data.get("failure", "" if data.get("sources") else "SEARCH_NO_SOURCES")
    observe.emit(
        "search.grounding",
        "fallback" if code else "ok",
        code=code,
        sources=len(data.get("sources", [])),
        attempt=state["attempt"],
    )
    he = state["query"].language == "he"
    if not code:
        text = data["answer"] + "\n\n" + "\n".join(data["sources"])
        if len(text.encode("utf-16-le")) <= 7600:
            if state["attempt"] == 2:
                observe.mark("recovered")
            return dict(result=AgentResult(status="answer", action="search", text=text))
        code = "SEARCH_TRUNCATED"
    observe.mark("degraded")
    if code in ("TOOL_LIMIT", "MODEL_BUDGET_EXHAUSTED"):
        text = "מגבלת החיפוש הושגה." if he else "Search limit reached."
    elif code.startswith("MODEL_"):
        text = UNAVAILABLE
    elif state["attempt"] == 1:
        observe.emit("research.recovery", "retry", code=code)
        return {"response": {"failure": code}}
    else:
        text = (
            "לא הצלחתי לאמת את התוצאות. אפשר לצמצם את החיפוש?"
            if he
            else "I couldn't verify those results. Could you narrow the search?"
        )
    return dict(result=AgentResult(status="failure", action="search", text=text))


@lru_cache(maxsize=1)
def graph():
    from langgraph.graph import END, START, StateGraph

    g = StateGraph(State)
    g.add_node("search", search)
    g.add_node("verify", check)
    g.add_edge(START, "search")
    g.add_edge("search", "verify")
    g.add_conditional_edges(
        "verify", lambda s: END if "result" in s else "search", [END, "search"]
    )
    return g.compile(checkpointer=False)


def handle(db: Store, event: dict, q: str, force: bool, rollout: str) -> str | None:
    he = bool(re.search("[א-ת]", q))
    with observe.stage("research.context", context_chars=len(q)):
        request = AgentRequest(text=q, language="he" if he else "en")
    if rollout == "full":
        from .context import resolve

        with observe.stage("research.intent", skill="research-intent"):
            resolved, offer = resolve(db, request, force)
        if resolved is not None:
            from ... import history

            if (turn := history.active.get()) is not None:
                turn["research"] = True
        if not isinstance(resolved, Query):
            return resolved
        return execute(db, event, resolved, rollout, offer)
    import time

    from ... import spending

    if re.match(web.FOLLOW, q) and spending.last(db).get("kind") == "web":
        topic = db.get("context/topic", {})
        if topic.get("expires", 0) > time.time():
            q = topic["query"] + " / " + q
            request = AgentRequest(text=q, language=request.language)
            force = True
    if not force and not (re.search(web.CURRENT, q) or re.search(EXTRA, q)):
        return None
    from ... import history

    if (turn := history.active.get()) is not None:
        turn["research"] = True
    if not safe(q):
        return "Please use a public topic only · נושא ציבורי בלבד"
    query = Query(topic=request.text, kind="search", language=request.language)
    return execute(db, event, query, rollout)


def execute(db, event, query, rollout, offer=False):

    from ... import history, spending

    turn = history.active.get()
    if turn is not None:
        turn["research"] = True
    scope = ExecutionContext.capture(db, RESEARCH.version)
    token = active.set((db, scope))
    try:
        with observe.stage(
            "research.agent", agent="research", agent_version="v1", rollout=rollout
        ):
            out = graph().invoke({"query": query})
            result = out["result"]
            scope.verify(db, RESEARCH.version)
            if result.status == "answer":
                if os.getenv("SEARCH_SUGGESTIONS_REQUIRED") == "1":
                    return web.display(db, event, out["response"])

                import time

                spending.remember(db, "web")
                if rollout == "full":
                    from .context import offer_city, remember

                    if offer:
                        offer_city(db, event, query)
                    else:
                        remember(db, query)
                elif db.get("context/settings", {}).get("enabled", True):
                    db.put(
                        "context/topic",
                        dict(query=query.prompt(), expires=time.time() + 86400),
                    )
            return result.text
    finally:
        active.reset(token)
