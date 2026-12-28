"""Jerusalem wall times and private, durable scheduled work."""

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx

from . import identity, observe
from .store import Store, key

ZONE = ZoneInfo("Asia/Jerusalem")
DAY = 86400
CLOCK = re.compile(
    r"(?<!\d)(?:\bat\s+|בשעה\s*|ב[-־]?\s*)?(\d{1,2})(?::(\d{2}))?\s*(am|pm|בבוקר|בערב|אחר הצהריים)?(?!\w)",
    re.I,
)
REL = re.compile(
    r"(?:\bin\s+|בעוד\s*|עוד\s+)(?:(\d+|one|two|three|five|ten|fifteen|thirty)\s*(hours?|minutes?|mins?|days?|שעות|דקות|ימים)|שעתיים|שעה|חצי שעה|דקה)\b",
    re.I,
)
PREFIX = re.compile(
    r"^(?:please\s+)?(?:remind me|set (?:a )?reminder|תזכיר(?:י)? לי|תזכורת|/remind\b)\s*",
    re.I,
)


def local(d: date, h: int, m: int) -> datetime:
    target = datetime.combine(d, time(h, m), ZONE)
    while datetime.fromtimestamp(target.timestamp(), ZONE) != target:
        target += timedelta(minutes=1)
    return target


NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
HE = ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"]
DAYS = {
    **{d.lower(): i for i, d in enumerate(NAMES)},
    **{d: i for i, d in enumerate(HE)},
}
WEEK = re.compile(
    r"(?:(every|next|on)\s+|(?:ב?כל\s+|ב)?(?:יום\s*)?)(" + "|".join(DAYS) + r")\b", re.I
)
REPEAT = re.compile(
    r"every weekday|every workday|weekdays|כל יום עבודה|בימי עבודה|כל ימי העבודה|every day|daily|כל יום|מדי יום",
    re.I,
)


def next_due(rule: str, clock: str, after: float) -> float:
    h, m = map(int, clock.split(":"))
    d = datetime.fromtimestamp(after, ZONE).date()
    for offset in range(8):
        day = d + timedelta(days=offset)
        if (
            rule == "daily"
            or (rule == "workdays" and day.weekday() not in (4, 5))
            or rule == str(day.weekday())
        ):
            due = local(day, h, m).timestamp()
            if due > after:
                return due
    raise ValueError("schedule")


def parse(q: str, t: datetime) -> tuple[str, float, str, str] | None:
    raw = PREFIX.sub("", q.strip()).strip()
    rule = ""
    clock = ""
    target = None
    weekday = WEEK.search(raw)
    repeat = REPEAT.search(raw)
    if weekday:
        target = DAYS[weekday[2].lower()]
        if "every" in weekday[0].lower() or "כל" in weekday[0]:
            rule = str(target)
        raw = re.sub(r"^\s*הבא\s+", "", WEEK.sub("", raw, count=1))
    elif repeat:
        rule = (
            "workdays" if re.search("work|weekday|עבוד", repeat[0], re.I) else "daily"
        )
        raw = REPEAT.sub("", raw, count=1)
    elif re.search(r"\bevery\b|כל יום", raw, re.I):
        return None
    raw = re.sub("remind me|תזכיר(?:י)? לי", "", raw, flags=re.I).strip()
    for i, w in enumerate(
        ["אחת", "שתיים", "שלוש", "ארבע", "חמש", "שש", "שבע", "שמונה", "תשע", "עשר"], 1
    ):
        raw = re.sub("ב" + w + "(?= בבוקר| בערב)", "בשעה " + str(i), raw)

    def result(match, due):
        text = (raw[: match.start()] + " " + raw[match.end() :]).strip(" ,.-")
        text = re.sub(r"^(?:to|for)\s+", "", text, flags=re.I)
        return " ".join(text.split()), due, rule, clock

    rel = REL.search(raw)
    if rel and (rule or target is not None):
        return None
    if rel:
        words = dict(one=1, two=2, three=3, five=5, ten=10, fifteen=15, thirty=30)
        n = (rel[1] or "").lower()
        unit = (rel[2] or "").lower()
        mins = (int(n) if n.isdecimal() else words.get(n, 1)) * (
            1440
            if unit.startswith(("day", "ימים"))
            else 60
            if unit.startswith(("hour", "שעות"))
            else 1
        )
        if not n:
            mins = (
                120
                if "שעתיים" in rel[0]
                else 30
                if "חצי" in rel[0]
                else 60
                if "שעה" in rel[0]
                else 1
            )
        if 0 < mins <= 5256000:
            return result(rel, t.timestamp() + mins * 60)
        return None
    day = re.search(
        r"\btomorrow\b|\btoday\b|מחר|היום|\d{4}-\d\d-\d\d|\d{1,2}/\d{1,2}/\d{4}",
        raw,
        re.I,
    )
    d = t.date()
    try:
        if day:
            token = day[0].lower()
            if token in ("מחר", "tomorrow"):
                d += timedelta(days=1)
            elif token[0].isdigit():
                d = datetime.strptime(
                    token, "%d/%m/%Y" if "/" in token else "%Y-%m-%d"
                ).date()
            raw = raw[: day.start()] + " " + raw[day.end() :]
        match = next(
            (
                x
                for x in CLOCK.finditer(raw)
                if x[2] or x[3] or x[0].strip() != x[1] or raw.strip() == x[1]
            ),
            None,
        )
        if not match:
            return None
        h = int(match[1])
        m = int(match[2] or 0)
        if match[3]:
            if not 1 <= h <= 12:
                return None
            h = h % 12 + (
                12 if match[3].lower() in ("pm", "בערב", "אחר הצהריים") else 0
            )
        clock = f"{h:02}:{m:02}"
        if rule or target is not None:
            return result(match, next_due(rule or str(target), clock, t.timestamp()))
        due = local(d, h, m)
        if due <= t:
            if day:
                return None
            due = local(d + timedelta(days=1), h, m)
        return result(match, due.timestamp())
    except (ValueError, OverflowError):
        return None


def active(db: Store, row: dict) -> bool:
    return row.get("epoch") == (
        db.context.epoch if db.context else 0
    ) and identity.current(db)


def enqueue(db: Store, row: dict, now: float) -> None:
    if not db.cloud or row["due"] > now + 28 * DAY or row.get("queued"):
        return
    from .api import dispatch

    dispatch(db, dict(id=row["id"], timer=row["version"], due=row["due"]))
    db.update_atomic(
        "timers/" + row["id"],
        lambda r: r.update(queued=True) if r.get("version") == row["version"] else None,
    )


def advance(db: Store, row: dict, now: float) -> None:
    if row.get("rule"):
        due = next_due(row["rule"], row["clock"], max(row["due"], now))
        version = key(row["version"], due)[:14]

        def roll(r):
            if r.get("version") == row["version"] and r.get("status") == row["status"]:
                r.update(
                    version=version,
                    due=due,
                    status="pending",
                    queued=False,
                    previous=row["version"] if row["status"] == "sending" else "",
                )
                return r

        if updated := db.update_atomic("timers/" + row["id"], roll):
            try:
                enqueue(db, updated, now)
            except Exception:
                # The next tick recovers this persisted pending occurrence.
                observe.emit("task.enqueue", "failed", code="INTERNAL_ERROR")
        return
    db.update_atomic(
        "timers/" + row["id"],
        lambda r: (
            r.update(status="sent", finished=now)
            if r.get("version") == row["version"]
            else None
        ),
    )


def fire(db: Store, now: float, ident: str = "", version: str = "") -> None:
    from . import reminders

    if ident:
        requested = db.get("timers/" + ident, {})
        if requested.get("version") != version or requested.get("status") != "pending":
            return
    late = []
    for row in db.all("timers"):
        if not row or not active(db, row):
            continue
        path = "timers/" + row["id"]
        if row.get("finished", now) < now - 7 * DAY:
            db.delete(path)
            continue
        if row["status"] != "pending":
            continue
        if row["due"] > now:
            if not ident:
                enqueue(db, row, now)
            continue
        if now - row["due"] >= 900:
            late.append(row)
        else:
            deliver(db, [row], now, reminders.send)
    for i in range(0, len(late), 3):
        deliver(db, late[i : i + 3], now, reminders.send)


def deliver(db: Store, rows: list, now: float, send) -> None:
    claimed = []

    def mark(row, status):
        def change(r):
            if r.get("version") == row["version"] and r.get("status") == (
                "pending" if status == "sending" else "sending"
            ):
                r.update(status=status)
                return True

        return db.update_atomic("timers/" + row["id"], change)

    # Prepare private content before claiming so decryption failures are retryable.
    from .reminders import content

    texts = {r["id"]: content(db, r) for r in rows}
    for row in rows:
        if active(db, row) and mark(row, "sending"):
            claimed.append(row)
    if not claimed:
        return
    try:
        with observe.stage(
            "reminder.delivery", queue_ms=int(1000 * (now - claimed[0]["due"]))
        ):
            send(db, claimed, texts)
    except Exception as exc:
        retry = retryable(exc)
        for row in claimed:
            mark(row, "pending" if retry else "review")
        if retry:
            raise
        observe.emit("reminder.delivery", "review", code="TELEGRAM_DELIVERY_FAILED")
        return
    for row in claimed:
        advance(db, dict(row, status="sending"), now)


def retryable(exc: Exception) -> bool:
    return isinstance(
        exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
    ) or (isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429)
