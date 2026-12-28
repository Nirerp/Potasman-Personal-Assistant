"""Owner-gated Calendar dispatch. No credentials or Store in graph state."""

import re
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Literal, TypedDict

from ... import calendar_engine as e
from ... import google_intent, identity, observe
from ... import google_link as g
from ... import workspace as w
from ...store import Store
from ..contracts import AgentResult, ExecutionContext
from ..registry import CALENDAR, REGISTRY
from .context import project
from .repeat import Repeat

HOURS = "context/calendar_hours"
PARTIAL = "I couldn't verify availability. Try a shorter window. · לא ניתן לוודא זמינות, נסו טווח קצר יותר"


class CalendarPlan(w.Plan):
    action: Literal[
        "open",
        "list_events",
        "suggest_time",
        "clarify",
        "create_event",
        "update_event",
        "respond_to_event",
        "delete_event",
    ]
    zone: Literal["Asia/Jerusalem"] = "Asia/Jerusalem"
    explicit_hours: bool = False
    check_guests: bool = False
    repeat: Repeat | None = None


def mode(db: Store) -> str:
    if db.owner != identity.OWNER or db.context is not None:
        return "legacy"
    try:
        value = db.get("system/calendar_agent", {}).get("mode")
    except Exception:
        observe.emit("supervisor.route", "fallback", rollout="legacy")
        return "legacy"
    return value if value in ("reads", "full") else "legacy"


def planner(q: str, ctx: dict, rollout: str) -> str:
    services = google_intent.services(q)
    if rollout == "legacy" or "gmail" in services or q.startswith("{"):
        return ""
    projection = project(ctx)
    if not services and not projection:
        return ""
    if rollout == "reads" and re.search(
        r"(?i)schedule a|book|delete|move|cancel|create|בטל|העבר|קבע|פגישה כל", q
    ):
        return ""
    if re.search(
        r"(?i)\b(free|available|availability|find time|slot)\b|פנוי|זמינ|זמין", q
    ):
        return "calendar-availability"
    if rollout == "full":
        if re.search(
            r"(?i)weekly|every|monthly|daily|repeat|recurr|כל |חוזר|שבועי|יומי|חודשי",
            q + " " + projection.get("clarifying", ""),
        ):
            return "calendar-recurrence"
        if re.search(r"(?i)accept|decline|rsvp|invitation|הזמנה", q):
            return "calendar-rsvp"
        if projection.get("edit") or re.search(
            r"(?i)book|schedule|move|cancel|create|change|update|delete|קבע|בטל|העבר|קביעת|צור",
            q,
        ):
            return "calendar-schedule"
    if re.search(r"(?i)agenda|what is on|what.s on|ביומן|show my calendar", q):
        return "calendar-agenda"
    return "calendar-intent"


@dataclass(repr=False)
class Session:
    db: Store
    scope: ExecutionContext
    ctx: dict
    ai: bool
    he: bool

    def verify(self):
        link = g.link(self.db)
        self.scope.verify(self.db, link.get("version", ""))
        if (
            self.db.owner != identity.OWNER
            or "calendar" not in link.get("services", [])
            or (self.ai and not link.get("ai"))
        ):
            raise PermissionError

    def read(self, name: str, args: dict) -> dict:
        REGISTRY.resolve("calendar", name)
        self.verify()
        data = w.call(self.db, self.scope.version, name, args)
        self.verify()
        return data


active: ContextVar[Session] = ContextVar("calendar_scope")


def local_now():
    return w.now().astimezone(e.ZONE).replace(tzinfo=None)


def page(s: Session, a: datetime, b: datetime) -> list[e.Window]:
    return e.busy(
        s.read(
            "list_events",
            dict(
                startTime=a.isoformat(),
                endTime=b.isoformat(),
                timeZone="Asia/Jerusalem",
                pageSize=100,
                orderBy="startTime",
            ),
        )
    )


def availability(s: Session, p: CalendarPlan) -> str:
    args = w.interval(p)
    start, end = map(datetime.fromisoformat, (p.start, p.end))
    hours = None if p.explicit_hours else s.db.get(HOURS, {}).get("hours")
    if not p.explicit_hours and not hours:
        s.ctx["await_hours"] = p.model_dump()
        return (
            "באילו שעות לחפש בימים א׳–ה׳? למשל 09:00-17:00"
            if s.he
            else "What hours should I use Sunday–Thursday? Reply 09:00-17:00, for example."
        )
    blocked = page(s, start, end)
    guests = None
    if p.check_guests:
        if not p.to or any(not w.EMAIL.fullmatch(x) for x in p.to):
            return w.ASK
        data = s.read(
            "suggest_time", dict(args, attendeeEmails=p.to, durationMinutes=p.minutes)
        )
        if data.get("omittedAttendees") or not isinstance(data.get("timeSlots"), list):
            return "Guest availability unknown · זמינות האורחים אינה ידועה"
        guests = [e.window(x) for x in data["timeSlots"]]
    now = local_now()
    start = max(start, now.replace(second=0, microsecond=0) + timedelta(minutes=1))
    found = e.slots(start, end, p.minutes, blocked, hours, guests)
    s.ctx["last_read"] = p.model_dump(include={"action", "start", "end", "minutes"})
    if not found:
        return "לא נמצאו זמנים מתאימים" if s.he else "No matching slots found."
    return (
        ("זמנים פנויים · ירושלים" if s.he else "Available · Jerusalem")
        + "\n"
        + "\n".join(
            f"{a:%d/%m/%Y %H:%M}–{a + timedelta(minutes=p.minutes):%H:%M}"
            for a in found
        )
    )


class State(TypedDict, total=False):
    plan: CalendarPlan
    result: AgentResult


def resolve(state: State) -> dict:
    s = active.get()
    s.verify()
    p = state["plan"]
    if p.index:
        refs = s.ctx.get("items", [])
        if p.index > len(refs):
            raise ValueError
        s.ctx["selected"] = refs[p.index - 1]
    return {"plan": p}


def read(state: State) -> dict:
    s = active.get()
    p = state["plan"]
    if p.action == "suggest_time":
        with observe.stage("calendar.availability"):
            text = availability(s, p)
    elif p.action == "open":
        ref = s.ctx.get("selected", {})
        text = (
            w.describe(s.read("get_event", dict(eventId=ref["id"]))) if ref else w.ASK
        )
    elif p.action == "list_events":
        with observe.stage("calendar.agenda"):
            data = s.read("list_events", w.arguments(p, {}, {}))
            rows, partial = e.calendar_events(data)
            items = []
            lines = []
            for item in rows[:10]:
                try:
                    if e.ignored(item):
                        continue
                    dt = item["start"]
                    when = dt.get("date") or e.instant(
                        dt, data.get("timeZone") or "Asia/Jerusalem"
                    ).strftime("%d/%m/%Y %H:%M")
                    items.append(dict(kind="event", id=item["id"]))
                    lines.append(
                        f"{len(items)}. {when} · {str(item.get('summary') or '—')[:160]}"
                    )
                except (KeyError, TypeError, ValueError, AttributeError):
                    partial = True
            s.ctx.clear()
            s.ctx.update(
                items=items,
                last_read=p.model_dump(include={"action", "start", "end", "query"}),
            )
            if partial or len(rows) > 10:
                lines.append("⚠ יומן חלקי" if s.he else "⚠ Calendar partial")
            text = "\n".join(lines) or (
                "אין פגישות בטווח הזה." if s.he else "No meetings in this time range."
            )
    else:
        raise PermissionError
    return {"result": AgentResult(action=p.action, status="answer", text=text)}


def proposal(state: State) -> dict:
    p = state["plan"]
    if p.action not in CALENDAR.proposals:
        raise PermissionError
    return {"result": AgentResult(action=p.action, status="proposal")}


@lru_cache(maxsize=1)
def graph():
    from langgraph.graph import END, START, StateGraph

    builder = StateGraph(State)
    builder.add_node("resolve", resolve)
    builder.add_node("read", read)
    builder.add_edge(START, "resolve")
    builder.add_node("proposal", proposal)
    builder.add_conditional_edges(
        "resolve",
        lambda state: (
            "proposal" if state["plan"].action in CALENDAR.proposals else "read"
        ),
        ["read", "proposal"],
    )
    builder.add_edge("proposal", END)
    builder.add_edge("read", END)
    return builder.compile(checkpointer=False)


def hours_reply(db, ctx, q):
    if "await_hours" not in ctx:
        return None
    match = re.fullmatch(
        r"([01]\d|2[0-3]):([0-5]\d)\s*[-–]\s*([01]\d|2[0-3]):([0-5]\d)", q.strip()
    )
    if not match:
        return None
    lo, hi = match.expand(r"\1:\2"), match.expand(r"\3:\4")
    if lo >= hi:
        return w.Plan(action="clarify", missing="time")
    p = CalendarPlan.model_validate(ctx.pop("await_hours"))
    db.put(HOURS, dict(hours=[lo, hi]))
    return p


def handles(mode, p, ctx):
    if mode == "full" and p.action in CALENDAR.proposals:
        return True
    return mode != "legacy" and (
        p.action in {"list_events", "suggest_time"}
        or (p.action == "open" and ("items" if p.index else "selected") in project(ctx))
    )


def run(db, row, ctx, p, initial, he, keep=""):
    scope = ExecutionContext.capture(db, row["version"])
    if scope.session != initial:
        raise PermissionError
    with observe.stage("calendar.context"):
        s = Session(db, scope, project(ctx), bool(row.get("ai")), he)
    token = active.set(s)
    try:
        with observe.stage(
            "calendar.agent", agent="calendar", agent_version="v1"
        ) as meta:
            with observe.stage("calendar.validate"):
                plan = CalendarPlan.model_validate(p.model_dump())
            result = graph().invoke(
                {"plan": plan},
                config={"recursion_limit": 6},
            )["result"]
            s.verify()
            meta.update(
                model_attempts=scope.budget.models, tool_calls=scope.budget.tools
            )
            if result.status == "proposal":
                from .proposal import propose

                try:
                    return propose(s, plan, keep)
                finally:
                    meta.update(tool_calls=scope.budget.tools)
            w.save(db, scope.version, s.ctx, session=initial)
            return w.say(db, result.text)
    except (ValueError, KeyError):
        return w.say(db, PARTIAL)
    finally:
        active.reset(token)


def validate_target(p: w.Plan, request: str, ctx: dict) -> w.Plan:
    """Never allow an inferred list position to replace an explicit selection."""
    changes = {}
    if p.action in CALENDAR.proposals and p.index:
        if re.search(r"(?i)\bselected\b|שנבחר|הנבחר", request):
            if ctx.get("selected", {}).get("kind") != "event":
                raise ValueError
            changes["index"] = 0
        elif not re.search(
            rf"(?i)(?:#|(?:meeting|invitation|event|result|item|פגישה|הזמנה|אירוע|תוצאה)\s+(?:number |מספר )?){p.index}\b",
            request,
        ):
            raise ValueError
    if (
        p.action in {"list_events", "suggest_time"}
        and p.end.endswith("T23:59:59")
        and p.start.endswith(("T00:00:00", "T00:00"))
    ):
        changes["end"] = (
            datetime.fromisoformat(p.end) + timedelta(seconds=1)
        ).isoformat()
    if p.action == "create_event":
        if p.query and not p.subject and p.query.casefold() in request.casefold():
            changes["subject"] = p.query
        if p.start and not p.end:
            changes["end"] = (
                datetime.fromisoformat(p.start) + timedelta(minutes=p.minutes)
            ).isoformat()
    return p.model_copy(update=changes)
