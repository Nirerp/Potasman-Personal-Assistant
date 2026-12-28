from datetime import date, datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ... import calendar_engine as e

DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


class Repeat(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    frequency: Literal["daily", "weekly", "biweekly", "monthly"]
    weekdays: list[Literal["SU", "MO", "TU", "WE", "TH", "FR", "SA"]] = Field(
        default_factory=list, max_length=7
    )
    count: int | None = Field(None, ge=1, le=999)
    until: str = ""
    ongoing: bool = False


def expand(r: Repeat, start: datetime, end: datetime) -> tuple[str, list[e.Window]]:
    if sum([bool(r.count), bool(r.until), r.ongoing]) != 1:
        raise ValueError("Choose one end")
    freq = r.frequency
    rule = "RRULE:FREQ=" + (
        "WEEKLY;INTERVAL=2;WKST=SU" if freq == "biweekly" else freq.upper()
    )
    if r.weekdays:
        if (
            freq not in ("weekly", "biweekly")
            or DAYS[start.weekday()] not in r.weekdays
        ):
            raise ValueError
        rule += ";BYDAY=" + ",".join(dict.fromkeys(r.weekdays))
    if r.count:
        rule += f";COUNT={r.count}"
    if r.until:
        last = date.fromisoformat(r.until)
        if last < start.date():
            raise ValueError
        until = datetime.combine(last, datetime.max.time(), tzinfo=e.ZONE).astimezone(
            timezone.utc
        )
        rule += until.strftime(";UNTIL=%Y%m%dT%H%M%SZ")
    windows = []
    for n in range(30):
        delta = timedelta(days=n)
        a, b = start + delta, end + delta
        if (r.count and len(windows) >= r.count) or (r.until and a.date() > last):
            break
        if freq == "monthly" and a.day != start.day:
            continue
        if freq in ("weekly", "biweekly"):
            if DAYS[a.weekday()] not in (r.weekdays or [DAYS[start.weekday()]]):
                continue
            if freq == "biweekly" and ((n + (start.weekday() + 1) % 7) // 7) % 2:
                continue
        windows.append((e.valid(a), e.valid(b)))
    return rule, windows
