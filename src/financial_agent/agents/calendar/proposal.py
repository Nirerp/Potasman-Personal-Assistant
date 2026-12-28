"""Calendar proposals have no write capability. All mutation goes through workspace.decide."""

import secrets
import time
from datetime import datetime, timedelta

from ... import calendar_engine as e
from ... import identity, observe
from ... import workspace as w
from ...store import key
from .agent import HOURS, CalendarPlan, Session, local_now
from .repeat import expand


def arguments(p, ref, old):
    if p.action in ("delete_event", "respond_to_event") and any(
        (p.start, p.end, p.subject, p.body, p.location, p.to)
    ):
        raise ValueError
    if p.response and p.action != "respond_to_event":
        raise ValueError
    if p.action != "create_event":
        if (
            not ref
            or old.get("id") != ref["id"]
            or old.get("recurrence")
            or old.get("attendeesOmitted")
        ):
            raise ValueError
        if old.get("recurringEventId") or old.get("originalStartTime"):
            parent = old.get("recurringEventId")
            original = old.get("originalStartTime") or {}
            if (
                not parent
                or ref["id"] == parent
                or not original.get("dateTime")
                or p.action not in ("update_event", "delete_event")
            ):
                raise ValueError
            e.instant(original)
    if p.repeat and p.action != "create_event":
        raise ValueError
    args = w.arguments(
        p, ref, {k: v for k, v in old.items() if k != "recurringEventId"}
    )
    if p.repeat:
        with observe.stage("calendar.recurrence"):
            args["recurrenceData"] = [
                expand(
                    p.repeat,
                    datetime.fromisoformat(p.start),
                    datetime.fromisoformat(p.end),
                )[0]
            ]
    return args


def check(db, version, p, ref):
    if p.action not in ("create_event", "update_event") or not p.start:
        return "", []
    a, b = map(datetime.fromisoformat, (p.start, p.end))
    if b - a > timedelta(days=1):
        raise ValueError
    windows = expand(p.repeat, a, b)[1] if p.repeat else [(a, b)]
    last = windows[-1][1]
    end = max(last + timedelta(hours=8), a + timedelta(days=1))
    with observe.stage("calendar.conflicts"):
        data = w.call(
            db,
            version,
            "list_events",
            dict(
                startTime=a.isoformat(),
                endTime=end.isoformat(),
                timeZone=p.zone,
                pageSize=100,
                orderBy="startTime",
            ),
        )
        blocked = e.busy(data, ref.get("id", "") if p.action == "update_event" else "")
        conflicts = [
            (x, y)
            for x, y in blocked
            if any(e.overlaps(left, r, [(x, y)]) for left, r in windows)
        ]
        if not conflicts:
            return "", []
        minutes = int((b - a).total_seconds() / 60)
        choices = []
        if 5 <= minutes <= 480 and b - a == timedelta(minutes=minutes):
            hours = db.get(HOURS, {}).get("hours")
            # Alternatives move the whole pattern by a fixed time on the same day.
            stop = min(
                datetime.combine(a.date() + timedelta(days=1), datetime.min.time()),
                a + timedelta(hours=8),
            )
            for dt in e.slots(a, stop, minutes, blocked, hours):
                if dt > local_now() and all(
                    not e.overlaps(left + (dt - a), r + (dt - a), blocked)
                    for left, r in windows
                ):
                    choices.append(dt.isoformat())
        return key(conflicts), choices


def render(p, old, account, he, conflict):
    title = {
        "create_event": ("Create event", "יצירת אירוע"),
        "update_event": ("Update event", "עדכון אירוע"),
        "delete_event": ("Delete event", "מחיקת אירוע"),
        "respond_to_event": ("RSVP", "תגובה להזמנה"),
    }[p.action][he]
    lines = ["📅 " + title + " · " + account]
    if old.get("recurringEventId"):
        lines.append("מופע זה בלבד" if he else "This occurrence only")

    def stamp(a, b):
        return (
            f"{a:%d/%m/%Y %H:%M} – {b:%d/%m/%Y %H:%M} · ירושלים"
            if he
            else f"{a:%d %b %Y %H:%M} – {b:%d %b %Y %H:%M} · Jerusalem"
        )

    if old:
        lines.extend([str(old.get("summary", "—")), stamp(*e.window(old))])
    if p.subject:
        lines.append(p.subject)
    if p.start:
        lines.append(
            stamp(datetime.fromisoformat(p.start), datetime.fromisoformat(p.end))
        )
    if p.location:
        lines.append("📍 " + p.location)
    if p.body:
        lines.append(p.body)
    if p.response:
        lines.append(
            {
                "accepted": ("Accept", "אישור"),
                "tentative": ("Maybe", "אולי"),
                "declined": ("Decline", "דחייה"),
            }[p.response][he]
        )
    if p.repeat:
        r = p.repeat
        freq = {
            "daily": ("Daily", "כל יום"),
            "weekly": ("Weekly", "כל שבוע"),
            "biweekly": ("Every two weeks", "כל שבועיים"),
            "monthly": (
                "Monthly by date, skipping shorter months without that date",
                "כל חודש בתאריך זה, בדילוג על חודשים ללא התאריך",
            ),
        }[r.frequency][he]
        ending = (
            f"× {r.count}"
            if r.count
            else ("עד " if he else "until ") + r.until
            if r.until
            else ("ללא סוף" if he else "ongoing")
        )
        lines.append("🔁 " + freq + " " + ", ".join(r.weekdays) + " " + ending)
        lines.append(
            "נבדקו 30 הימים הראשונים בלבד"
            if he
            else "Conflict coverage limited to the first 30 days"
        )
    if conflict:
        lines.append("⚠ חפיפה" if he else "⚠ Overlap")
    guests = [x["email"] for x in old.get("attendees", []) if not x.get("self")] + p.to
    if old.get("organizer", {}).get("email") and not old["organizer"].get("self"):
        guests.append(old["organizer"]["email"])
    lines.append(
        ("עדכון לכל המשתתפים · " if he else "Notify all · ")
        + ", ".join(dict.fromkeys(guests))
        if guests
        else ("ללא אורחים" if he else "No guests")
    )
    lines.append("אישור תוך 5 דקות" if he else "Confirm within 5 minutes")
    text = "\n".join(lines)
    if len(text) > 3400 or any(c in text for c in "\u202e\u202d\u202a\u202b"):
        raise ValueError
    return text


def propose(s: Session, p: CalendarPlan, keep=""):
    ref = s.ctx.get("selected", {}) if p.action != "create_event" else {}
    target = s.ctx.get("calendar_target")
    if target and (target["action"] != p.action or (target["ref"] or {}) != ref):
        return w.say(s.db, w.EXPIRED)
    old = s.read("get_event", dict(eventId=ref["id"])) if ref else {}
    if target and key(old) != target["digest"]:
        return w.say(s.db, w.EXPIRED)
    try:
        args = arguments(p, ref, old)
    except (ValueError, KeyError):
        return w.say(
            s.db,
            "Check the event and recurrence end. Use Google Calendar for series changes. · בדקו את האירוע ומועד הסיום. לשינוי סדרה השתמשו ביומן גוגל",
        )
    conflict, choices = check(s.db, s.scope.version, p, ref)
    s.verify()
    if conflict and keep != conflict:
        nonce = secrets.token_hex(10)
        s.ctx["choice"] = dict(
            plan=p.model_dump(),
            nonce=nonce,
            until=time.time() + 300,
            slots=choices,
            digest=conflict,
            he=s.he,
        )
        w.save(s.db, s.scope.version, s.ctx, session=s.scope.session)
        rows = (
            [[w.button(dt[11:16], f"slot {nonce} {i}") for i, dt in enumerate(choices)]]
            if choices
            else []
        )
        rows.append(
            [
                w.button(
                    "לשמור על השעה" if s.he else "Keep requested time",
                    f"slot {nonce} keep",
                ),
                w.button("ביטול" if s.he else "Cancel", f"slot {nonce} cancel"),
            ]
        )
        return w.say(
            s.db,
            ("⚠ יש חפיפה · " if s.he else "⚠ Calendar conflict · ")
            + p.start.replace("T", " "),
            rows,
        )
    row = w.g.link(s.db)
    return w.preview(
        s.db, row, s.ctx, p, ref, s.scope.session, s.he, calendar=(old, args, conflict)
    )


def choose(db, row, ctx, q, initial):
    from .agent import mode, run

    choice = ctx.pop("choice", {})
    _, nonce, option = q.split()
    if (
        mode(db) != "full"
        or choice.get("nonce") != nonce
        or choice["until"] <= time.time()
    ):
        return w.say(db, w.EXPIRED)
    w.save(db, row["version"], ctx, session=initial)
    if option == "cancel":
        return w.say(db, "Cancelled · בוטל")
    p = CalendarPlan.model_validate(choice["plan"])
    if option != "keep":
        if option not in ("0", "1", "2") or int(option) >= len(choice["slots"]):
            return w.say(db, w.EXPIRED)
        duration = datetime.fromisoformat(p.end) - datetime.fromisoformat(p.start)
        p.start = choice["slots"][int(option)]
        p.end = (datetime.fromisoformat(p.start) + duration).isoformat()
    return run(
        db,
        row,
        ctx,
        p,
        initial,
        choice["he"],
        choice["digest"] if option == "keep" else "",
    )


def current(db, v, pending):
    try:
        p = CalendarPlan.model_validate(pending["plan"])
        digest, _ = check(db, v, p, pending.get("ref") or {})
        return (
            digest == pending["calendar_check"]
            and identity.current(db)
            and identity.session(db) == pending["session"]
            and w.g.link(db).get("version") == v
            and pending["until"] > time.time()
        )
    except (ValueError, KeyError):
        return False
