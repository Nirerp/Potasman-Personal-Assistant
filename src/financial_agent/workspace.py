"""Bounded Google MCP calls. A model proposes typed fields, never a tool invocation."""

import asyncio
import json
import re
import secrets
import time
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import google_details, identity, intelligence, observe, runtime
from . import google_link as g
from .google_chat import button, menu, say
from .language import is_hebrew
from .store import Store, key, now

MAIL = {
    "search_threads",
    "get_thread",
    "get_message",
    "get_draft",
    "list_drafts",
    "list_labels",
    "create_draft",
    "update_draft",
    "send_message",
    "reply",
    "forward",
    "label_message",
    "unlabel_message",
    "trash_message",
}
CAL = {
    "list_events",
    "get_event",
    "create_event",
    "update_event",
    "respond_to_event",
    "delete_event",
    "suggest_time",
}
READ = {
    "search_threads",
    "get_thread",
    "get_message",
    "get_draft",
    "list_drafts",
    "list_labels",
    "list_events",
    "get_event",
    "suggest_time",
}
EXPIRED = "Expired, changed or already handled. Check Google before retrying. · הפעולה פגה או השתנתה, בדקו בגוגל"
ASK = "Which item and details? Select a result first or specify an exact address and time. · בחרו פריט או ציינו כתובת ושעה מדויקות"
EMAIL = re.compile(r"[^\s@,<>;]+@[^\s@,<>;]+\.[^\s@,<>;]+")


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", str_max_length=3500)
    action: str
    query: str = ""
    missing: Literal["", "date", "item", "recipient", "time", "details"] = ""
    count: int = Field(1, ge=1, le=10)
    index: int = Field(0, ge=0, le=10)
    to: list[str] = Field(default_factory=list, max_length=10)
    subject: str = ""
    body: str = ""
    start: str = ""
    end: str = ""
    zone: str = "Asia/Jerusalem"
    location: str = ""
    response: Literal["", "accepted", "declined", "tentative"] = ""
    label: str = ""
    minutes: int = Field(30, ge=5, le=480)


async def remote(service: str, name: str, args: dict, access: str) -> dict:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    url = f"https://{service}mcp.googleapis.com/mcp/v1"
    async with (
        asyncio.timeout(35),
        httpx.AsyncClient(
            headers={"Authorization": "Bearer " + access},
            timeout=28,
            follow_redirects=False,
            trust_env=False,
        ) as client,
    ):
        async with (
            streamable_http_client(url, http_client=client) as (rx, tx, _),
            ClientSession(rx, tx) as session,
        ):
            await session.initialize()
            result = await session.call_tool(name, args)
            if result.isError:
                raise ValueError("Google rejected action")
            data = result.structuredContent
            if data is None:
                data = json.loads(result.content[0].text)
            if not isinstance(data, dict):
                raise ValueError("unexpected result")
            return data


def call(db: Store, version: str, name: str, args: dict) -> dict:
    from .agents.gmail.tools import guard

    guard(db, version, name)
    if name not in MAIL | CAL:
        raise PermissionError
    service = "gmail" if name in MAIL else "calendar"
    skill = "google-" + service
    if not runtime.authorize(skill, runtime.workspace):
        raise PermissionError
    with observe.stage("google." + service, skill=skill, tool=name):
        access = g.bearer(db, service, version)
        return asyncio.run(remote(service, name, args, access))


def load(db: Store, version: str) -> dict:
    row = db.get(g.PRIVATE, {})
    if (
        row.get("expires", 0) <= time.time()
        or row.get("version") != version
        or row.get("session") != identity.session(db)
    ):
        return {}
    return g.unseal(db, "session", row)


def save(db: Store, version: str, ctx: dict, *, session: int | None = None) -> None:
    from .agents.gmail.context import active

    if invocation := active.get(None):
        if db is not invocation.db or version != invocation.scope.version:
            raise PermissionError("Stale session")
        session = invocation.scope.session
    db.put(
        g.PRIVATE,
        dict(
            g.seal(db, "session", ctx),
            expires=time.time() + 900,
            session=identity.session(db) if session is None else session,
            version=version,
        ),
    )


def recent_count(request: str) -> int:
    text = " ".join(request.lower().replace("’", "'").split()).rstrip("?!. ")
    text = re.sub(r" (?:in (?:hebrew|english)|בעברית|באנגלית)$", "", text)
    match = re.fullmatch(
        r"(?:please )?(?:(?:can|could|would) you )?"
        r"(?:(?:what(?:'s| is| was| are| were)|show(?: me)?|read(?: me)?|summari[sz]e|check|get(?: me)?) )?"
        r"(?:(?:my|the) )?(?:latest|last|most recent|recent|newest) "
        r"(?:(10|[1-9]) )?(e-?mails?|mail)(?: (?:i (?:got|received)|in my inbox))?",
        text,
    )
    if match:
        return int(match[1] or (5 if match[2].endswith("s") else 1))
    match = re.fullmatch(
        r"(?:(?:מה|מהו|מה היה|מה היו|תראה|הראה|הצג|תציג|סכם|תסכם|קרא|תקרא) (?:לי )?(?:את )?)?"
        r"(?:(10|[1-9]) )?ה?(?:אי)?מייל(ים)? ה?אחרו(?:ן|נים)(?: שלי| שקיבלתי)?",
        text,
    )
    return int(match[1] or (5 if match[2] else 1)) if match else 0


def summary_hebrew(request: str) -> bool:
    if re.search(r"\bin (?:english|hebrew)\b|באנגלית|בעברית", request, re.I):
        return bool(re.search(r"\bin hebrew\b|בעברית", request, re.I))
    return is_hebrew(request)


def private_summary(
    db: Store, content: str, snippet: str, he: bool, *, role="google-summary"
) -> str:
    payload = dict(
        task="summary", language="he" if he else "en", content=content.strip()[:6000]
    )

    def normalize(text: str) -> str:
        return re.sub(r"[\W_]+", "", text.casefold())

    source = normalize(payload["content"])
    for attempt in range(2 if source else 0):
        if attempt:
            payload["guidance"] = (
                "Rewrite the main point in one short sentence in the requested language. Return JSON with only the summary key."
            )
        with observe.stage(
            "gmail.summary"
            if role == "gmail-summary"
            else "calendar.intent"
            if role.startswith("calendar-")
            else "skill.invoke",
            skill=role,
        ):
            result = intelligence.ask(
                db,
                role,
                json.dumps(payload, ensure_ascii=False),
                **({"retry": True} if attempt else {}),
            )
        value = result.get("summary")
        summary = value.strip() if isinstance(value, str) else ""
        clean = normalize(summary)
        target_letters = len(re.findall("[א-ת]" if he else "[a-zA-Z]", summary))
        letters = len(re.findall("[a-zA-Zא-ת]", summary))
        if (
            3 <= len(clean)
            and len(summary) <= 360
            and target_letters >= max(2, letters / 3)
            and (len(clean) < 45 or clean not in source)
            and clean != normalize(snippet)
            and clean != source
            and (len(source) < 100 or len(clean) < len(source) * 0.8)
        ):
            if role == "gmail-summary":
                observe.emit("gmail.validate", attempt=attempt + 1)
            if attempt:
                observe.mark("recovered")
            return summary
        if role == "gmail-summary":
            observe.emit(
                "gmail.validate",
                "fallback",
                attempt=attempt + 1,
                code="MODEL_INVALID_RESPONSE",
            )
        observe.emit(
            "model.call",
            "fallback",
            skill=role,
            code="MODEL_INVALID_RESPONSE",
            attempt=attempt + 1,
        )
    observe.mark("degraded")
    return (
        "לא הצלחתי לסכם את ההודעה כרגע. אפשר לנסות שוב."
        if he
        else "I couldn't summarize this message right now. Please try again."
    )


def recent_text(
    db: Store, version: str, count: int, ai: bool, he: bool, *, role="google-summary"
) -> str:
    result = call(db, version, "search_threads", dict(query="in:inbox", pageSize=count))
    messages = [
        msg
        for thread in result.get("threads", [])
        for msg in reversed(thread.get("messages", []))
        if msg.get("id")
        and "INBOX" in msg.get("labelIds", [])
        and not {"DRAFT", "TRASH", "SPAM"}.intersection(msg.get("labelIds", []))
    ]

    # Minimal thread results supply RFC 3339 dates, sometimes without internalDate.
    def received(msg: dict) -> float:
        try:
            if msg.get("internalDate"):
                return int(msg["internalDate"]) / 1000
            return datetime.fromisoformat(msg["date"]).timestamp()
        except (KeyError, TypeError, ValueError, OverflowError):
            return 0

    messages.sort(key=received, reverse=True)
    messages = messages[:count]
    refs = [dict(kind="message", id=m["id"]) for m in messages]
    ctx = {"items": refs, "last_read": {"action": "recent_mail", "count": count}}
    if len(refs) == 1:
        ctx["selected"] = refs[0]
    if g.link(db).get("version") != version:
        return EXPIRED
    save(db, version, ctx)
    if not messages:
        if result.get("threads"):
            return (
                "לא ניתן לזהות הודעה אחרונה."
                if he
                else "Couldn't verify the latest inbox message."
            )
        return (
            "לא נמצאו הודעות בתיבת הדואר הנכנס." if he else "No inbox messages found."
        )
    lines = []
    for i, msg in enumerate(messages, 1):
        preview = msg.get("snippet") or ""
        if ai and count == 1:
            item = fetch(db, version, refs[0])
            preview = private_summary(
                db, item.get("plaintextBody") or "", preview, he, role=role
            )
        sender = msg.get("sender") or ""
        subject = msg.get("subject") or ("ללא נושא" if he else "(no subject)")
        prefix = f"{i}. " if len(messages) > 1 else ""
        lines.append(
            f"{prefix}{sender[:100]} · {subject[:150]}\n{preview[: 1200 if count == 1 else 240]}".strip()
        )
    current = g.link(db)
    if (
        identity.current(db)
        and current.get("version") == version
        and (not ai or current.get("ai"))
    ):
        return "\n\n".join(lines)
    return ""


def basic_read(low: str, ctx: dict) -> Plan | None:
    """Small offline subset for users without model consent and for common reads."""
    text = " ".join(low.replace("’", "'").split()).rstrip("?.!")
    if re.fullmatch(
        r"(?:(?:do i have|are there|show me|check|list)(?: any)? |have i got )?(?:my )?unread(?: e-?mails?| mail| messages?)?"
        r"|(?:יש לי |הצג |תראה לי )?(?:אי)?מיילים שלא (?:קראתי|נקראו)",
        text,
    ):
        return Plan(action="search_threads", query="in:inbox is:unread")
    day_match = re.fullmatch(
        r"(?:(?:what(?:'s| is) on |show(?: me)? )?(?:my )?(?:calendar|schedule|agenda)(?: for)? (today|tomorrow)"
        r"|(?:מה (?:יש לי )?)?(?:ביומן (היום|מחר)|(היום|מחר) ביומן))",
        text,
    )
    previous = ctx.get("last_read", {})
    followup = previous.get("action") == "list_events" and re.fullmatch(
        r"(?:(?:and |what about |how about )?(?:today|tomorrow)|ו?(?:מה לגבי )?(?:היום|מחר))",
        text,
    )
    if day_match or followup:
        day = now().date() + timedelta(days=int("tomorrow" in text or "מחר" in text))
        return Plan(
            action="list_events",
            query=previous.get("query", "") if followup else "",
            start=f"{day}T00:00:00",
            end=f"{day + timedelta(days=1)}T00:00:00",
        )
    return None


def interpret(db: Store, q: str, ctx: dict, ai: bool, *, role="google-action") -> Plan:
    if q.startswith("{"):
        return Plan.model_validate_json(q)
    low = q.lower().strip()
    clarifying = ai and bool(ctx.get("clarifying"))
    if not clarifying and low.isdecimal() and len(low) <= 2:
        return Plan(action="open", index=int(low))
    if low.startswith("find mail "):
        return Plan(action="search_threads", query=q[10:])
    if low in ("inbox", "gmail inbox", "show my inbox", "דואר נכנס"):
        return Plan(action="search_threads", query="in:inbox")
    if not clarifying and (basic := basic_read(low, ctx)):
        return basic
    if ai:
        model = Plan
        if role.startswith("gmail-"):
            from .agents.context import ContextBuilder
            from .agents.gmail.schemas import GmailPlan

            ctx = ContextBuilder.gmail(ctx)
            model = GmailPlan
        if role.startswith("calendar-"):
            from .agents.calendar.agent import CalendarPlan
            from .agents.calendar.context import project

            ctx = project(ctx)
            model = CalendarPlan
        hints = dict(
            request=q,
            now=now().isoformat(),
            last_read=ctx.get("last_read"),
            clarifying=ctx.get("clarifying"),
            connected=["calendar" if role.startswith("calendar-") else "gmail"]
            if model is not Plan
            else g.link(db).get("services", []),
            selected=ctx.get("selected", {}).get("kind"),
            results=len(ctx.get("items", [])),
            previous=ctx.get("edit"),
            schema=model.model_json_schema(),
        )
        with observe.stage(
            "gmail.intent"
            if role.startswith("gmail-")
            else "calendar.intent"
            if role.startswith("calendar-")
            else "skill.invoke",
            skill=role,
        ):
            proposal = intelligence.ask(db, role, json.dumps(hints, ensure_ascii=False))
        if not proposal:
            return Plan(action="unavailable")
        if role.startswith("calendar-"):
            return model.model_validate(proposal)
        return Plan.model_validate(model.model_validate(proposal).model_dump())
    return Plan(action="help")


def summary_payload(item: dict) -> str:
    return json.dumps(
        {
            k: v
            for k, v in item.items()
            if k
            in {
                "subject",
                "summary",
                "sender",
                "toRecipients",
                "ccRecipients",
                "bccRecipients",
                "location",
                "start",
                "end",
                "attendees",
                "date",
                "plaintextBody",
                "attachments",
                "description",
                "recurrence",
                "name",
                "snippet",
                "responseStatus",
            }
        },
        ensure_ascii=False,
        indent=1,
    )


def fetch(db: Store, version: str, ref: dict) -> dict:
    kind = ref["kind"]
    return call(db, version, "get_" + kind, {kind + "Id": ref["id"]})


def select(db: Store, v: str, ctx: dict, index: int) -> dict:
    items = ctx.get("items", [])
    if not 1 <= index <= len(items):
        return {}
    ref = items[index - 1]
    item = fetch(db, v, ref)
    if ref["kind"] == "thread":
        item = item["messages"][-1]
        ref = dict(kind="message", id=item["id"])
    ctx.update(selected=ref)
    save(db, v, ctx)
    return item


def interval(plan: Plan) -> dict:
    zone = ZoneInfo(plan.zone)
    start, end = (datetime.fromisoformat(x) for x in (plan.start, plan.end))
    if start.tzinfo or end.tzinfo or end <= start:
        raise ValueError("invalid interval")
    for dt in (start, end):
        if (
            dt.replace(tzinfo=zone, fold=0).utcoffset()
            != dt.replace(tzinfo=zone, fold=1).utcoffset()
        ):
            raise ValueError("ambiguous time")
    return dict(
        startTime=start.isoformat(), endTime=end.isoformat(), timeZone=plan.zone
    )


def arguments(p: Plan, ref: dict, old: dict) -> dict:
    name = p.action
    if any(not EMAIL.fullmatch(x) or len(x) > 254 for x in p.to):
        raise ValueError
    if name in ("list_events", "suggest_time"):
        filters = interval(p)
        if name == "suggest_time":
            return dict(
                filters, attendeeEmails=p.to, durationMinutes=p.minutes, pageSize=5
            )
        return dict(filters, pageSize=10, **({"fullText": p.query} if p.query else {}))
    if name in ("search_threads", "list_drafts"):
        return dict(query=p.query, pageSize=10)
    if name == "list_labels":
        return {}
    if name in CAL:
        data = {}
        if name != "create_event":
            if (
                ref.get("kind") != "event"
                or old.get("recurrence")
                or old.get("recurringEventId")
            ):
                raise ValueError
            data["eventId"] = ref["id"]
        if name == "delete_event":
            return dict(data, notificationLevel="ALL")
        if name == "respond_to_event" and p.response:
            return dict(data, responseStatus=p.response, notificationLevel="ALL")
        if name not in ("create_event", "update_event"):
            raise ValueError
        if name == "create_event" and not p.subject:
            raise ValueError
        if name == "create_event" or p.start or p.end:
            data.update(interval(p))
        for k, val in (
            ("summary", p.subject),
            ("location", p.location),
            ("description", p.body),
            (
                "attendeeEmails" if name == "create_event" else "addedAttendeeEmails",
                p.to,
            ),
        ):
            if val:
                data[k] = val
        if not (data.keys() - {"eventId"}):
            raise ValueError
        return dict(data, notificationLevel="ALL")
    if name in ("create_draft", "send_message", "update_draft"):
        if not p.to or not p.subject or not p.body:
            raise ValueError
        data = dict(to=p.to, subject=p.subject, body=p.body)
        if name == "update_draft":
            if (
                ref.get("kind") != "draft"
                or old.get("attachments")
                or old.get("ccRecipients")
                or old.get("bccRecipients")
            ):
                raise ValueError
            data["draftId"] = ref["id"]
        return data
    if ref.get("kind") != "message":
        raise ValueError
    data = {"messageId": ref["id"]}
    if name == "reply" and p.body and EMAIL.fullmatch(old.get("sender", "")):
        return dict(data, to=[old["sender"]], body=p.body, replyAll=False)
    if (
        name == "forward"
        and p.to
        and not old.get("attachments")
        and not old.get("attachmentIds")
    ):
        return dict(data, to=p.to, forwardText=p.body)
    if name == "trash_message":
        return data
    if name in ("label_message", "unlabel_message") and p.label:
        return dict(data, labelIds=[p.label])
    raise ValueError


def list_text(db: Store, v: str, plan: Plan, args: dict, he: bool = False) -> str:
    result = call(db, v, plan.action, args)
    kind = {
        "list_events": "event",
        "list_drafts": "draft",
        "search_threads": "thread",
    }.get(plan.action)
    if not kind:
        return google_details.list_result(plan.action, result, he)
    items = []
    lines = []
    rows = result.get(kind + "s", [])
    partial = bool(result.get("nextPageToken"))
    if kind == "event":
        from .briefings import calendar_events

        rows, partial = calendar_events(result)
    for row in rows[:10]:
        if not isinstance(row, dict) or not row.get("id"):
            partial = True
            continue
        sample = (row.get("messages") or [row])[-1]
        items.append(dict(kind=kind, id=row["id"]))
        when = sample.get("start", {}).get("dateTime", sample.get("date", ""))
        lines.append(
            f"{len(items)}. {when} {sample.get('sender', '')} {sample.get('subject') or sample.get('summary') or sample.get('snippet', '')}"[
                :300
            ]
        )
    if g.link(db).get("version") != v or not identity.current(db):
        return EXPIRED
    context = {
        "items": items,
        "last_read": plan.model_dump(
            include={"action", "query", "start", "end", "zone"}, exclude_defaults=True
        ),
    }
    save(db, v, context)
    if lines:
        lines.append("בחרו מספר" if he else "Select by number")
    elif not partial:
        if kind == "event":
            lines.append(
                "אין פגישות בטווח הזה." if he else "No meetings in this time range."
            )
        elif plan.query == "in:inbox is:unread":
            lines.append(
                "אין מיילים שלא נקראו בתיבה."
                if he
                else "No unread emails in your inbox."
            )
        else:
            lines.append("אין תוצאות" if he else "No results")
    if partial:
        lines.append("מוצגות תוצאות חלקיות" if he else "Results may be incomplete.")
    return "\n".join(lines)


def decide(db: Store, v: str, ctx: dict, q: str) -> None:
    pending = ctx.pop("pending", {})
    cmd, _, nonce = q.partition(" ")
    if pending.get("nonce") != nonce or pending["until"] <= time.time():
        return say(db, EXPIRED)
    if pending["name"] in MAIL:
        observe.emit("gmail.approval", approval=cmd)
    elif "calendar_check" in pending:
        observe.emit("calendar.approval", approval=cmd)
    if cmd == "edit":
        ctx["edit"] = pending["plan"]
        if "calendar_check" in pending:
            ctx["calendar_target"] = {
                "action": pending["name"],
                "ref": pending["ref"],
                "digest": pending["digest"],
            }
    save(db, v, ctx)
    if cmd != "approve":
        return say(
            db, "Specify changes · מה לשנות?" if cmd == "edit" else "Cancelled · בוטל"
        )
    ref = pending.get("ref")
    if ref and key(fetch(db, v, ref)) != pending["digest"]:
        return say(db, EXPIRED)
    if "calendar_check" in pending:
        from .agents.calendar.proposal import current

        if not current(db, v, pending):
            return say(db, EXPIRED)
    if not db.put(
        "google_actions/" + key(nonce),
        dict(status="uncertain", created=time.time()),
        create=True,
    ):
        return say(db, EXPIRED)
    with observe.stage(
        "gmail.approval"
        if pending["name"] in MAIL
        else "calendar.approval"
        if "calendar_check" in pending
        else "google.calendar",
        approval="uncertain",
    ) as meta:
        call(db, v, pending["name"], pending["args"])
        meta.update(approval="done")
    db.put("google_actions/" + key(nonce), dict(status="done", created=time.time()))
    say(db, "Completed · בוצע")


def respond(db: Store, q: str, callback: bool = False) -> None:
    with observe.stage("supervisor.route") as meta:
        return dispatch(db, q, callback, meta)


def dispatch(db: Store, q: str, callback: bool, meta: dict) -> None:
    row = g.link(db)
    if not row:
        return menu(db)
    initial_session = identity.session(db)
    version = row["version"]
    ctx = load(db, version)
    if q.startswith(("/nx g_approve ", "/nx g_cancel ", "/nx g_edit ")):
        return decide(db, version, ctx, q[6:]) if callback else say(db, EXPIRED)
    if q.startswith("/nx g_slot "):
        from .agents.calendar.proposal import choose

        return (
            choose(db, row, ctx, q[6:], initial_session)
            if callback and len(q.split()) == 4
            else say(db, EXPIRED)
        )
    if ctx.pop("choice", None) or ctx.pop("pending", None):
        save(db, version, ctx, session=initial_session)
    from .agents.gmail import agent

    rollout = (
        agent.mode(db)
        if db.owner == identity.OWNER and "gmail" in row["services"]
        else "legacy"
    )
    from .agents.calendar import agent as cal

    cm = cal.mode(db) if "calendar" in row["services"] else "legacy"
    meta.update(rollout=rollout, agent="shared")
    request = q.removeprefix("/google ")
    he = is_hebrew(request)
    try:
        role = agent.planner(request, ctx, rollout)
        # An earlier agenda must not override a pending mail edit.
        if cm != "legacy" and role == "google-action":
            role = cal.planner(request, ctx, cm) or role
        hours = cal.hours_reply(db, ctx, request) if cm != "legacy" else None
        count = recent_count(request)
        p = hours or (
            Plan(action="recent_mail", count=count)
            if count
            else interpret(db, request, ctx, row.get("ai", False), role=role)
        )
    except ValidationError:
        return say(db, ASK)
    if identity.session(db) != initial_session:
        return say(db, EXPIRED)
    name = p.action
    if (
        name in CAL
        or role.startswith("calendar-")
        or (
            name in {"open", "summarize"}
            and ("items" if p.index else "selected") in cal.project(ctx)
        )
    ):
        meta.update(rollout=cm)
    if name == "recent_mail":
        if "gmail" not in row["services"]:
            from .google_chat import offer

            return offer(db, "gmail", q)
        if (
            p.count == 1
            and not row.get("ai")
            and re.search(r"summari[sz]e|סכם", request, re.I)
        ):
            return say(
                db,
                "כדי לסכם מיילים צריך לאפשר שימוש ב־Vertex AI."
                if he
                else "Enable Vertex AI to summarize emails.",
                [[button("אפשרויות AI" if he else "Review AI options", "info")]],
            )
        if rollout == "legacy":
            text = recent_text(
                db, version, p.count, row.get("ai", False), summary_hebrew(request)
            )
            return say(db, text) if text else None
    if name == "unavailable":
        return say(
            db,
            "לא הצלחתי לפרש את הבקשה כרגע. נסו שוב."
            if he
            else "I couldn't interpret that right now. Please try again.",
        )
    if name == "help":
        return say(
            db,
            "אפשר להפעיל את Vertex AI כדי להבין בקשות חופשיות. אפשר גם לבקש מיילים שלא נקראו או את היומן להיום."
            if he
            else "I can check unread mail or today's calendar directly. For more flexible requests, you can enable Vertex AI.",
            [[button("פרטיות AI" if he else "Review AI options", "info")]],
        )
    if name == "clarify":
        questions = {
            "date": ("Which date should I check?", "איזה תאריך לבדוק?"),
            "time": ("What time should I use?", "באיזו שעה?"),
            "item": ("Which result do you mean?", "לאיזו תוצאה התכוונת?"),
            "recipient": ("Who should receive it?", "למי לשלוח?"),
        }
        if row.get("ai") and not request.startswith("{"):
            ctx["clarifying_domain"] = (
                "gmail"
                if role.startswith("gmail-")
                else "calendar"
                if role.startswith("calendar-")
                else "shared"
            )
            ctx["clarifying"] = request[:1500]
            save(db, version, ctx, session=initial_session)
        return say(
            db,
            questions.get(
                p.missing,
                (
                    "Which email or meeting do you mean?",
                    "לאיזו הודעה או פגישה התכוונת?",
                ),
            )[int(he)],
        )
    if ctx.pop("clarifying", None):
        save(db, version, ctx, session=initial_session)
    if role.startswith("calendar-"):
        ctx = cal.project(ctx)
    if cm != "legacy" and p.action == "suggest_time" and not hours:
        if p.to or getattr(p, "check_guests", False):
            addresses = set(re.findall(r"[\w.+-]+@[\w.-]+\.\w+", request.lower()))
            if (
                not getattr(p, "check_guests", False)
                or not p.to
                or not all(x.lower() in addresses for x in p.to)
            ):
                return say(db, ASK)
    if (
        cm == "full"
        and p.action == "create_event"
        and (role == "calendar-recurrence" or getattr(p, "repeat", None))
    ):
        repeat = getattr(p, "repeat", None)
        if not repeat or not (repeat.count or repeat.until or repeat.ongoing):
            ctx.update(clarifying_domain="calendar", clarifying=request[:1500])
            save(db, version, ctx, session=initial_session)
            return say(
                db,
                "כמה פעמים, עד מתי, או ללא תאריך סיום?"
                if he
                else "How many times, until which date, or ongoing?",
            )
    if cal.handles(cm, p, ctx):
        try:
            p = cal.validate_target(p, request, ctx)
        except (ValueError, OverflowError):
            return say(db, ASK)
    if cm == "full" and p.action in cal.CALENDAR.proposals:
        if re.search(
            r"(?i)whole series|entire series|all (?:future )?(?:instances|occurrences)|כל הסדרה|כל המופעים",
            request,
        ):
            return say(
                db,
                "Use Google Calendar to edit a series · לשינוי סדרה יש להשתמש ביומן גוגל",
            )
        if p.to and any(
            x.lower() not in set(re.findall(r"[\w.+-]+@[\w.-]+\.\w+", request.lower()))
            and x not in ctx.get("edit", {}).get("to", [])
            for x in p.to
        ):
            return say(db, ASK)
    if cm == "reads" and getattr(p, "repeat", None):
        return say(db, ASK)
    if cal.handles(cm, p, ctx):
        meta.update(rollout=cm, agent="calendar", agent_version="v1")
        return cal.run(db, row, ctx, p, initial_session, he)
    if agent.handles(rollout, p, ctx):
        meta.update(agent="gmail", agent_version="v1")
        result = agent.run(db, row, ctx, request, p, initial_session)
        from .agents.gmail.schemas import Proposal

        if isinstance(result, Proposal):
            if result.selected:
                ctx["selected"] = result.selected.model_dump()
            proposed = Plan.model_validate(result.plan.model_dump())
            return preview(
                db,
                row,
                ctx,
                proposed,
                result.selected.model_dump() if result.selected else {},
                initial_session,
                he,
            )
        return say(db, result.text) if result.text else None
    if role.startswith("gmail-"):
        from .agents.context import ContextBuilder

        ctx = ContextBuilder.gmail(ctx)
    if name == "open" or p.index:
        item = select(db, version, ctx, p.index)
        if not item:
            return say(db, ASK)
        if name == "open":
            return say(db, google_details.open_item(item, he))
    ref = ctx.get("selected", {})
    if (
        name in ("from_mail", "draft_reply")
        and ref.get("kind") == "message"
        and row.get("ai")
    ):
        message = fetch(db, version, ref)
        fields = intelligence.ask(
            db,
            "google-summary",
            json.dumps(
                dict(
                    task=name,
                    request=request,
                    now=now().isoformat(),
                    content=message.get("plaintextBody", "")[:6000],
                ),
                ensure_ascii=False,
            ),
        )
        if name == "from_mail":
            p = Plan(
                action="create_event",
                **{
                    k: fields[k]
                    for k in ("start", "end", "zone", "subject", "location")
                    if k in fields
                },
            )
        else:
            p = Plan(action="reply", body=fields.get("body", ""))
        name = p.action
        if name == "create_event" and cm == "full":
            meta.update(rollout=cm, agent="calendar", agent_version="v1")
            return cal.run(db, row, {}, p, initial_session, he)
    if name == "summarize" and ref and row.get("ai"):
        item = fetch(db, version, ref)
        content = (
            summary_payload(item)
            if ref["kind"] == "event"
            else item.get("plaintextBody") or ""
        )
        summary = private_summary(
            db, content, item.get("snippet") or "", summary_hebrew(request)
        )
        if (
            identity.current(db)
            and g.link(db).get("version") == version
            and g.link(db).get("ai")
        ):
            return say(db, summary)
        return say(db, EXPIRED)
    if name not in MAIL | CAL or name.startswith("get_"):
        return say(db, ASK)
    service = "gmail" if name in MAIL else "calendar"
    if service not in row["services"]:
        from .google_chat import offer

        return offer(db, service, q)
    if name in READ:
        try:
            args = arguments(p, ref, {})
        except (ValueError, KeyError):
            return say(db, ASK)
        return say(db, list_text(db, version, p, args, he))
    return preview(db, row, ctx, p, ref, initial_session, he)


def preview(
    db: Store,
    row: dict,
    ctx: dict,
    p: Plan,
    ref: dict,
    initial_session: int,
    he: bool,
    *,
    calendar=None,
) -> None:
    name, version = p.action, row["version"]
    needs = name not in {"create_draft", "create_event", "send_message"}
    if calendar is not None:
        old, args, conflict = calendar
    else:
        old = fetch(db, version, ref) if needs and ref else {}
        try:
            args = arguments(p, ref, old)
        except (ValueError, KeyError):
            return say(db, ASK)

    def current() -> bool:
        link = g.link(db)
        return (
            identity.current(db)
            and identity.session(db) == initial_session
            and link.get("version") == version
            and (not row.get("ai") or bool(link.get("ai")))
            and ("gmail" if name in MAIL else "calendar") in link.get("services", [])
        )

    if not current():
        return say(db, EXPIRED)
    account = g.unseal(db, "grant", row["grant"])["email"]
    confirm, edit, cancel = "Confirm · אישור", "Edit · עריכה", "Cancel · ביטול"
    if name in MAIL:
        from .mail_preview import render

        try:
            confirm, preview = render(name, account, args, old, he)
        except ValueError:
            return say(
                db,
                "Cannot preview safely. Use Gmail directly. · לא ניתן להציג בבטחה, יש להשתמש בג׳ימייל",
            )
        edit, cancel = ("עריכה", "ביטול") if he else ("Edit", "Cancel")
    elif calendar is not None:
        from .agents.calendar.proposal import render

        preview = render(p, old, account, he, conflict)
        confirm, edit, cancel = (
            ("אישור", "עריכה", "ביטול") if he else ("Confirm", "Edit", "Cancel")
        )
    else:
        try:
            preview = google_details.calendar_preview(name, account, args, old, he)
        except ValueError:
            return say(
                db,
                "Cannot preview safely. Use Calendar directly. · לא ניתן להציג בבטחה, יש להשתמש ביומן",
            )
        confirm, edit, cancel = (
            ("אישור", "עריכה", "ביטול") if he else ("Confirm", "Edit", "Cancel")
        )
    if len(preview) > 6400:
        return say(
            db, "Too long to preview safely. Use Google directly. · התצוגה ארוכה מדי"
        )
    if name in MAIL:
        observe.emit("gmail.approval", approval="preview")
    nonce = secrets.token_hex(12)
    ctx.pop("edit", None)
    ctx.pop("calendar_target", None)
    ctx["pending"] = dict(
        nonce=nonce,
        until=time.time() + 300,
        name=name,
        args=args,
        ref=ref if needs else None,
        digest=key(old),
        plan=p.model_dump(),
    )
    if calendar is not None:
        ctx["pending"].update(calendar_check=conflict, session=initial_session)
        observe.emit("calendar.approval", approval="preview")
    save(db, version, ctx, session=initial_session)
    if not current():
        return say(db, EXPIRED)
    say(
        db,
        preview,
        [
            [
                button(confirm, "approve " + nonce),
                button(edit, "edit " + nonce),
                button(cancel, "cancel " + nonce),
            ]
        ],
    )
