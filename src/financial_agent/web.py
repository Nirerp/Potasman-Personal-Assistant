"""Public research. Never feed prior answers or user memory into grounding."""

import html
import os
import re
import time

from . import intelligence, observe
from .identity import memory_enabled
from .language import is_hebrew
from .store import Store, now

CURRENT = r"(?i)^(?:/search |search |google |חפש )|\b(upcoming|latest|today|tomorrow|current(?:ly)?|tonight|weather|coming up|this week|this weekend|next week|shows|kids show|children.s show|plays|tickets|performances|concerts|news|right now)\b|מופיע|הופעות|מופעי|מופעים|מופע לילדים|הצגות|הצג[הת] ילדים|הצגה לילדים|אירועים|פעילויות לילדים|כרטיסים ל|מזג אוויר|השבוע|היום|מחר|חדשות|כרגע|עדכני|בסוף השבוע"
FOLLOW = r"(?i)^(what about|how about|and |ומה לגבי|מה לגבי|ומחר|ובשבוע)"
UNVERIFIED = "I couldn't verify this right now. · אין כרגע תשובה מאומתת"


def evidence(
    records: list, answer: str, *, diagnostic: bool = False, finish: str = "other"
) -> dict:
    def fail(code: str) -> dict:
        return {"failure": code} if diagnostic else {}

    if finish == "length":
        return fail("SEARCH_TRUNCATED")
    if finish == "blocked":
        return fail("MODEL_INVALID_RESPONSE")
    if not isinstance(answer, str) or not answer.strip():
        return fail("SEARCH_EMPTY_RESPONSE")
    if not records:
        return fail("SEARCH_MISSING_METADATA")
    urls = []
    suggestions = ""
    for rec in records:
        chunks = rec.get("groundingChunks") or []
        if not isinstance(chunks, list):
            continue
        for support in rec.get("groundingSupports") or []:
            if not isinstance(support, dict):
                continue
            for index in support.get("groundingChunkIndices") or []:
                if (
                    type(index) is int
                    and 0 <= index < len(chunks)
                    and isinstance(chunks[index], dict)
                ):
                    url = (chunks[index].get("web") or {}).get("uri", "")
                    if (
                        isinstance(url, str)
                        and re.fullmatch(r'https://[^\s<>"]+', url)
                        and url not in urls
                    ):
                        urls.append(url)
        suggestions = (rec.get("searchEntryPoint") or {}).get(
            "renderedContent"
        ) or suggestions
    if not urls:
        return fail("SEARCH_NO_SOURCES")
    if any(u.rstrip(".,)") not in urls for u in re.findall(r"https?://[^\s]+", answer)):
        return fail("SEARCH_INVALID_CITATIONS")
    return dict(answer=answer, sources=urls, suggestions=suggestions)


def research(db: Store, event: dict, q: str, force: bool = False) -> str | None:
    from .agents.research import mode

    rollout = mode(db)
    observe.emit(
        "supervisor.route", agent="research", agent_version="v1", rollout=rollout
    )
    if rollout == "legacy":
        return legacy(db, event, q, force)
    from .agents.research.graph import UNAVAILABLE, handle

    try:
        return handle(db, event, q, force, rollout)
    except Exception:
        observe.emit("research.agent", "failed", code="INTERNAL_ERROR")
        return UNAVAILABLE


def legacy(db: Store, event: dict, q: str, force: bool = False) -> str | None:
    from . import spending
    from .dialogue import eligible

    enabled = memory_enabled(db)
    topic = db.get("context/topic", {}) if enabled else {}
    if (
        spending.last(db).get("kind") == "web"
        and re.match(FOLLOW, q)
        and topic.get("expires", 0) > time.time()
    ):
        q = topic["query"] + " / " + q
    elif not force and not re.search(CURRENT, q):
        return None
    from . import history

    if (turn := history.active.get()) is not None:
        turn["research"] = True
    if (
        not eligible(q)
        or len(q) > 250
        or re.search(
            r"(?i)\b(my|mine|private|personal|address|phone|email|merchant)\b|שלי|כתובת|טלפון|סוחר|בית עסק|[\d]{5}|[<>@]",
            q,
        )
    ):
        return "Please use a public topic only · נושא ציבורי בלבד"
    prompt = f"Asia/Jerusalem {now().date()} | {q}"
    hebrew = is_hebrew(q)
    for attempt in (1, 2):
        result = intelligence.ask(
            db, "web-research", prompt, **({"retry": True} if attempt == 2 else {})
        )
        code = result.get(
            "failure", "" if result.get("sources") else "SEARCH_NO_SOURCES"
        )
        observe.emit(
            "search.grounding",
            "ok" if not code else "fallback",
            sources=len(result.get("sources", [])),
            code=code,
            attempt=attempt,
            finish=result.get("finish"),
        )
        if not code:
            if attempt == 2:
                observe.mark("recovered")
            break
        observe.mark("degraded")
        if code in ("MODEL_BUDGET_EXHAUSTED", "TOOL_LIMIT"):
            return "מגבלת החיפוש הושגה." if hebrew else "Search limit reached."
        if code.startswith("MODEL_"):
            return (
                "שירות החיפוש אינו זמין כרגע."
                if hebrew
                else "Search is currently unavailable."
            )
    else:
        observe.emit("search.grounding", "fallback", code="SEARCH_RETRY_EXHAUSTED")
        return (
            "לא הצלחתי לאמת תוצאות ממקורות מהימנים גם אחרי ניסיון נוסף."
            if hebrew
            else "I couldn't verify results from reliable sources after two attempts."
        )
    spending.remember(db, "web")
    if enabled:
        db.put("context/topic", dict(query=q, expires=time.time() + 30 * 86400))
    return display(db, event, result)


def display(db, event, result):
    text = result["answer"] + "\n\n" + "\n".join(result["sources"])
    require = os.getenv("SEARCH_SUGGESTIONS_REQUIRED") == "1"
    if require or len(text) > 3800:
        portal = None if db.context else os.getenv("PORTAL_URL")
        if not portal or (require and not result.get("suggestions")):
            observe.emit(
                "search.grounding", "fallback", code="SEARCH_DISPLAY_UNAVAILABLE"
            )
            observe.mark("degraded")
            return UNVERIFIED
        db.put(
            "views/" + event["id"],
            dict(
                id=event["id"],
                text=text,
                suggestions=result["suggestions"] if require else "",
                expires=time.time() + 86400,
            ),
        )
        event["buttons"] = [
            [dict(text="Results · תוצאות", url=portal + "/v1/search/" + event["id"])]
        ]
        return "Open the private results page · צפייה בתוצאות"
    return text


def page(view: dict) -> str:
    body, *urls = view["text"].rsplit("\n\n", 1)
    links = "".join(
        f'<p><a href="{html.escape(u)}" rel="noreferrer">{html.escape(u)}</a></p>'
        for u in urls[0].splitlines()
        if u.startswith("https://")
    )
    return (
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width"><article dir="auto" style="white-space:pre-wrap;overflow-wrap:anywhere">'
        + html.escape(body)
        + "</article>"
        + view["suggestions"]
        + links
    )
