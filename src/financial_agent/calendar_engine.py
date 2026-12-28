"""Jerusalem civil intervals. Incomplete event pages cannot prove availability."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Jerusalem")
Window = tuple[datetime, datetime]


def valid(dt: datetime) -> datetime:
    if (
        dt.tzinfo
        or dt.replace(tzinfo=ZONE, fold=0).utcoffset()
        != dt.replace(tzinfo=ZONE, fold=1).utcoffset()
    ):
        raise ValueError("Ambiguous or nonexistent wall time")
    return dt


def instant(obj: dict, zone: str = "Asia/Jerusalem") -> datetime:
    value = datetime.fromisoformat(obj["dateTime"])
    if value.tzinfo is None:
        tz = ZoneInfo(obj.get("timeZone") or zone)
        if (
            value.replace(tzinfo=tz, fold=0).utcoffset()
            != value.replace(tzinfo=tz, fold=1).utcoffset()
        ):
            raise ValueError("Unsafe local time")
        value = value.replace(tzinfo=tz)
    return value.astimezone(ZONE)


def calendar_events(data: dict) -> tuple[list, bool]:
    zone = data.get("timeZone")
    events = data.get("events", [] if isinstance(zone, str) and zone.strip() else None)
    if not isinstance(events, list):
        return [], True
    return events, bool(data.get("nextPageToken"))


def ignored(event: dict) -> bool:
    return (
        str(event.get("status", "")).lower() in {"cancelled", "canceled"}
        or str(event.get("responseStatus", "")).lower() == "declined"
        or any(
            a.get("self") is True and a.get("responseStatus") == "declined"
            for a in event.get("attendees", [])
        )
    )


def transparent(event: dict) -> bool:
    return (
        event.get("transparency") == "transparent"
        or event.get("availability") == "AVAILABILITY_FREE"
    )


def window(event: dict, zone: str = "Asia/Jerusalem") -> Window:
    def local(obj):
        return valid(
            datetime.fromisoformat(obj["date"])
            if obj.get("date")
            else instant(obj, zone).replace(tzinfo=None)
        )

    try:
        start, end = local(event["start"]), local(event["end"])
        if end <= start:
            raise ValueError("Invalid range")
        return start, end
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Malformed event") from exc


def busy(data: dict, exclude: str = "") -> list[Window]:
    events, partial = calendar_events(data)
    if partial:
        raise ValueError("Incomplete calendar")
    result = []
    for event in events:
        if not isinstance(event, dict) or event.get("recurrence"):
            raise ValueError("Unexpanded event")
        if (
            (exclude and event.get("id") == exclude)
            or ignored(event)
            or transparent(event)
        ):
            continue
        result.append(window(event, data.get("timeZone") or "Asia/Jerusalem"))
    return sorted(result)


def overlaps(start: datetime, end: datetime, blocked: list[Window]) -> bool:
    return any(start < b and a < end for a, b in blocked)


def slots(
    start: datetime,
    end: datetime,
    minutes: int,
    blocked: list[Window],
    hours: tuple[str, str] | None,
    guests: list[Window] | None = None,
) -> list[datetime]:
    if end <= start or end - start > timedelta(days=31) or not 5 <= minutes <= 480:
        raise ValueError("Invalid search")
    step = timedelta(minutes=minutes)
    found = []
    while start + step <= end and len(found) < 3:
        finish = start + step
        if hours:
            lo, hi = map(time.fromisoformat, hours)
            if (
                start.weekday() in (4, 5)
                or finish.date() != start.date()
                or finish.time() > hi
            ):
                start = datetime.combine(start.date() + timedelta(days=1), lo)
                continue
            if start.time() < lo:
                start = datetime.combine(start.date(), lo)
                continue
        if not overlaps(start, finish, blocked) and (
            guests is None or any(a <= start and finish <= b for a, b in guests)
        ):
            valid(start)
            valid(finish)
            if (
                start.replace(tzinfo=ZONE).utcoffset()
                == finish.replace(tzinfo=ZONE).utcoffset()
            ):
                found.append(start)
                start = finish
                continue
        start += timedelta(minutes=5)
    return found
