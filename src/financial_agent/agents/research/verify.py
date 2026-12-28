import re
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

from ... import web
from . import Query


def valid_source(uri):
    try:
        url = urlsplit(uri)
        return (
            url.scheme == "https"
            and bool(url.hostname)
            and not url.username
            and not url.password
            and not re.search(r'[\s<>"\\]', uri)
        )
    except (ValueError, TypeError):
        return False


def validate(records: list, answer: str, finish: str, today: date, topic: str) -> dict:
    bad = {"failure": "SEARCH_INVALID_CITATIONS"}
    if not isinstance(answer, str) or not answer.strip() or finish != "stop":
        return {
            "failure": "SEARCH_TRUNCATED"
            if finish == "length"
            else "SEARCH_EMPTY_RESPONSE"
            if finish == "stop"
            else "MODEL_INVALID_RESPONSE"
        }
    if re.search(r"(?i)\b(?:[a-z]+://|www\.)", answer):
        return bad
    raw = answer.encode()
    covered = bytearray(len(raw))
    try:
        for record in records:
            chunks = record.get("groundingChunks", [])
            if not isinstance(chunks, list):
                return bad
            for support in record.get("groundingSupports", []):
                segment = support["segment"]
                start, end = segment.get("startIndex", 0), segment["endIndex"]
                if (
                    type(start) is not int
                    or type(end) is not int
                    or not 0 <= start < end <= len(raw)
                ):
                    return bad
                if raw[start:end].decode() != segment["text"]:
                    return bad
                indices = support["groundingChunkIndices"]
                if not isinstance(indices, list) or not indices:
                    return bad
                for index in indices:
                    if (
                        type(index) is not int
                        or not 0 <= index < len(chunks)
                        or not valid_source(chunks[index]["web"]["uri"])
                    ):
                        return bad
                covered[start:end] = b"1" * (end - start)
        result = web.evidence(records, answer, diagnostic=True, finish=finish)
    except (KeyError, TypeError, AttributeError, ValueError, IndexError):
        return bad
    if "sources" not in result:
        return result
    for match in re.finditer(rb"\x00+", covered):
        gap = raw[match.start() : match.end()].decode()
        if not re.fullmatch(r"[\s.,:*#•!?()]*", gap) and not re.fullmatch(
            r"(?i)[\s*#-]*(?:sources|מקורות|results|תוצאות|I (?:could not|couldn't) verify (?:more|other) results|לא הצלחתי לאמת תוצאות נוספות)[\s.:*-]*",
            gap,
        ):
            return bad
    if re.search(r"(?i)shows|events|concerts|performances|הופעות|הצגות|אירועים", topic):
        for stamp in re.findall(r"\b\d{4}-\d\d-\d\d\b", answer):
            try:
                if date.fromisoformat(stamp) < today:
                    return bad
            except ValueError:
                return bad
    return result


def fits(query: Query, answer: str, today: date) -> bool:
    """Check explicit event dates and reject positively conflicting place names."""
    from .context import CITIES

    if query.kind != "local":
        return True
    cities = re.findall(CITIES, answer)
    pairs = (
        "כפר סבא|kfar saba",
        "חיפה|haifa",
        "תל אביב|tel aviv",
        "ירושלים|jerusalem",
        "רעננה|raanana|ra'anana",
        "פריז|paris",
        "לונדון|london",
        "ניו יורק|new york",
        "ברלין|berlin",
        "טוקיו|tokyo",
    )

    def canonical(city):
        return next(
            (k for k in pairs if city.casefold() in k.split("|")), city.casefold()
        )

    if (
        cities
        and query.city
        and not any(canonical(c) == canonical(query.city) for c in cities)
    ):
        return False
    when = query.when.casefold()
    weekday = today.weekday()
    friday = today + timedelta(days=4 - weekday if weekday <= 5 else 5)
    sunday = today - timedelta(days=(weekday + 1) % 7)
    week = {sunday + timedelta(days=i) for i in range(7)}
    allowed = {
        "this week": week,
        "השבוע": week,
        "next week": {day + timedelta(days=7) for day in week},
        "today": {today},
        "tonight": {today},
        "היום": {today},
        "tomorrow": {today + timedelta(days=1)},
        "מחר": {today + timedelta(days=1)},
        "this weekend": {friday, friday + timedelta(days=1)},
        "בסוף השבוע": {friday, friday + timedelta(days=1)},
        "בשבת": {friday + timedelta(days=1)},
        "saturday": {friday + timedelta(days=1)},
        "בשישי": {today + timedelta(days=(4 - weekday) % 7)},
        "friday": {today + timedelta(days=(4 - weekday) % 7)},
    }.get(when)
    for value in re.findall(
        r"\b(?:\d{4}-\d\d-\d\d|\d{1,2}[./]\d{1,2}[./]\d{4})\b", answer
    ):
        try:
            stamp = (
                date.fromisoformat(value)
                if "-" in value
                else datetime.strptime(value.replace(".", "/"), "%d/%m/%Y").date()
            )
        except ValueError:
            return False
        if stamp < today or (allowed and stamp not in allowed):
            return False
    return True
