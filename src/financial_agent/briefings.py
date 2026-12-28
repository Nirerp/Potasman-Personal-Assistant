"""Owner-only, on-demand and scheduled reads of the primary calendar."""

import re
import secrets
from datetime import datetime, timedelta

from . import google_link as g
from . import identity, observe, reminders, runtime, workspace
from . import scheduling as s
from .calendar_engine import calendar_events, ignored, instant, transparent
from .household import button
from .store import Store, key

PATH = "context/briefing"
REQUEST = re.compile(
    r"^/briefing\b|\bmorning brief(?:ing)?\b|(?:סיכום|תדריך) ה?בוקר", re.I
)


TODAY = re.compile(
    r"/(?:briefing (?:now|today)|nx r_brief now)|"
    r"(?:please )?(?:(?:can|could|would) you )?"
    r"(?:(?:give|send|show|read|get)(?: me)? |i(?:'d like| want) )?"
    r"(?:(?:my|the|a|today's) ){0,2}morning brief(?:ing)?(?: for today| today| now)?(?: please)?|"
    r"(?:אפשר |תוכל )?(?:(?:תן|שלח|תשלח|תראה|תציג|הצג|לקבל)(?: לי)? )?(?:את )?ה?(?:סיכום|תדריך) ה?בוקר(?: שלי| להיום| היום| עכשיו)?",
    re.I,
)


def allowed(db: Store) -> bool:
    return not db.context and "calendar" in g.link(db).get("services", [])


def permit(name: str) -> None:
    if not runtime.authorize("briefing", runtime.ToolSpec(name, "private")):
        raise PermissionError


def controls(db: Store) -> list:
    if not allowed(db):
        return []
    he = identity.preferences(db)["language"] == "he"
    return [
        [today_button(he)],
        [button("הגדרות סיכום בוקר" if he else "Morning briefing settings", "r_brief")],
    ]


def today_button(he: bool) -> dict:
    return button("הצגת הסיכום להיום" if he else "Show today’s brief", "r_brief now")


def immediate(q: str) -> bool:
    return bool(TODAY.fullmatch(" ".join(q.replace("’", "'").split()).rstrip("?.!")))


def settings(db: Store, q: str, t: datetime, he: bool, version: str | None) -> None:
    if not allowed(db):
        return reminders.say(
            db,
            "נדרש חיבור יומן לבעל החשבון · Owner Calendar required. /connect calendar",
        )
    if immediate(q):
        grant = g.link(db)
        if version and version == grant.get("version"):
            text = compose(db, t, grant, he)
            if identity.current(db) and version == g.link(db).get("version"):
                return reminders.say(db, text)
        return reminders.say(db, "Connection changed. Ask again. · החיבור השתנה")
    permit("configure_briefing")
    if re.search(r"\b(off|stop|disable|cancel)\b|ביטול|הפסק|כיבוי", q, re.I):
        db.delete(PATH)
        return reminders.say(db, "סיכום הבוקר כבוי" if he else "Morning briefing off.")
    row = db.get(PATH, {})
    match = re.fullmatch(r"/nx r_brief (daily|workdays) (\d\d)(\d\d)", q)
    if match:
        return configure(db, match[1], match[2] + ":" + match[3], t)
    clock = row.get("clock", "08:00")
    if re.search(r"\d", q):
        parsed = s.parse(q, t)
        if not parsed or not parsed[3] or parsed[3] >= "12:00":
            return reminders.say(db, "בחרו שעה לפני הצהריים · Try /briefing 07:30")
        clock = parsed[3]
    state = (row.get("rule", "off"), row.get("clock", ""))
    labels = (
        {"off": "כבוי", "daily": "כל יום", "workdays": "ראשון עד חמישי"}
        if he
        else {"off": "Off", "daily": "Daily", "workdays": "Sun–Thu"}
    )
    text = (
        "לקרוא את יומן Google ולשלוח כאן פגישות, חפיפות ותזכורות? לשינוי שעה: ‎/briefing 07:30"
        if he
        else "Read Google Calendar each morning and send your agenda, conflicts and reminders here? Change time with /briefing 07:30."
    )
    rows = [
        [button(labels[k] + " " + clock, "r_brief " + k + " " + clock.replace(":", ""))]
        for k in ("daily", "workdays")
    ]
    rows.append([today_button(he)])
    if row:
        rows.append([button("כיבוי" if he else "Turn off", "r_brief off")])
    reminders.say(
        db,
        ("שליחה אוטומטית · " if he else "Automatic delivery · ")
        + labels[state[0]]
        + " "
        + state[1]
        + "\n"
        + text,
        rows,
    )


def schedule(db: Store, row: dict) -> None:
    if db.cloud:
        from .api import dispatch

        dispatch(db, dict(id="briefing", timer=row["version"], due=row["due"]))
        db.update_atomic(
            PATH,
            lambda d: (
                d.update(queued=True) if d.get("version") == row["version"] else None
            ),
        )


def configure(db: Store, rule: str, clock: str, t: datetime) -> None:
    if not allowed(db) or rule not in ("daily", "workdays") or clock >= "12:00":
        raise PermissionError
    row = dict(
        version=secrets.token_hex(12),
        rule=rule,
        clock=clock,
        due=s.next_due(rule, clock, t.timestamp()),
        subject=g.link(db)["subject"],
    )
    db.put(PATH, row)
    schedule(db, row)
    he = identity.preferences(db)["language"] == "he"
    reminders.say(
        db,
        ("סיכום הבוקר הבא" if he else "Next morning briefing")
        + " · "
        + reminders.label(dict(row, he=he)),
    )


def agenda(data: dict, he: bool) -> list[str]:
    permit("calendar_conflicts")
    lines = []
    timed = []
    events, partial = calendar_events(data)
    for event in events:
        try:
            if ignored(event):
                continue
            name = " ".join(str(event.get("summary") or "—").split())[:90]
            if event["start"].get("date"):
                lines.append(("כל היום" if he else "All day") + " · " + name)
            else:
                start, end = (
                    instant(event["start"], data.get("timeZone") or "Asia/Jerusalem"),
                    instant(event["end"], data.get("timeZone") or "Asia/Jerusalem"),
                )
                if end <= start:
                    raise ValueError
                timed.append((start, end, name, transparent(event)))
        except (KeyError, TypeError, AttributeError, ValueError):
            partial = True
    prior = None
    for start, end, name, free in sorted(timed):
        note = ""
        if prior and not free:
            minutes = int((start.timestamp() - prior.timestamp()) // 60)
            if minutes < 0:
                note = " ⚠ חפיפה" if he else " ⚠ Overlap"
            elif minutes < 15:
                note = f" ⚠ {minutes} דקות" if he else f" ⚠ {minutes} min gap"
        lines.append(f"{start:%H:%M}–{end:%H:%M} · {name}{note}")
        if not free:
            prior = max(prior, end) if prior else end
    if partial or len(lines) > 16:
        lines = ["⚠ יומן חלקי" if he else "⚠ Calendar partial", *lines[:16]]
    return lines or ["אין פגישות היום" if he else "No meetings today."]


def compose(db: Store, now: datetime, grant: dict, he: bool) -> str:
    permit("morning_briefing")
    day = now.date()
    lines = [("☀️ בוקר טוב" if he else "☀️ Good morning") + f" · {day:%d/%m/%Y}"]
    try:
        data = workspace.call(
            db,
            grant["version"],
            "list_events",
            dict(
                startTime=f"{day}T00:00:00",
                endTime=f"{day + timedelta(days=1)}T00:00:00",
                timeZone="Asia/Jerusalem",
                pageSize=50,
                orderBy="startTime",
            ),
        )
        lines += agenda(data, he)
    except Exception:
        observe.emit("briefing.delivery", "degraded", code="INTERNAL_ERROR")
        lines.append("היומן לא זמין" if he else "Calendar unavailable.")
    due = sorted(
        [
            r
            for r in db.all("timers")
            if r
            and r["status"] == "pending"
            and s.active(db, r)
            and datetime.fromtimestamp(r["due"], s.ZONE).date() == day
        ],
        key=lambda r: r["due"],
    )
    if due:
        lines.append("🔔 תזכורות" if he else "🔔 Reminders")
    for row in due[:6]:
        lines.append(
            datetime.fromtimestamp(row["due"], s.ZONE).strftime("%H:%M")
            + " · "
            + reminders.content(db, row)[:120]
        )
    if len(due) > 6:
        lines.append("… /reminders")
    return "\n".join(lines)[:3700]


def fire(db: Store, stamp: float, version: str = "") -> None:
    if db.context:
        return
    row = db.get(PATH, {})
    if not row or version and row["version"] != version:
        return
    grant = g.link(db)
    if not allowed(db) or grant.get("subject") != row["subject"]:
        db.delete(PATH)
        return
    if stamp < row["due"]:
        if not row.get("queued"):
            schedule(db, row)
        return
    now = datetime.fromtimestamp(stamp, s.ZONE)
    valid = (
        now.hour < 12
        and datetime.fromtimestamp(row["due"], s.ZONE).date() == now.date()
    )
    he = identity.preferences(db)["language"] == "he"
    text = compose(db, now, grant, he) if valid else ""

    def advance(d):
        if d.get("version") != row["version"]:
            return
        d.update(
            version=key(row["version"]),
            queued=False,
            due=s.next_due(row["rule"], row["clock"], stamp),
        )
        return d

    updated = db.update_atomic(PATH, advance)
    if not updated:
        return
    if (
        text
        and g.link(db).get("version") == grant["version"]
        and db.get(PATH, {}).get("version") == updated["version"]
    ):
        try:
            with observe.stage(
                "briefing.delivery", queue_ms=int((stamp - row["due"]) * 1000)
            ):
                reminders.say(
                    db,
                    text,
                    [
                        [
                            button("יומן" if he else "Calendar", "g_today"),
                            button("תזכורות" if he else "Reminders", "r_list"),
                        ],
                        *controls(db),
                    ],
                )
        except Exception as exc:
            if s.retryable(exc):

                def restore(d):
                    if d.get("version") == updated["version"]:
                        d.clear()
                        d.update(row)

                db.update_atomic(PATH, restore)
                raise
            observe.emit("briefing.delivery", "review", code="TELEGRAM_DELIVERY_FAILED")
    schedule(db, updated)
