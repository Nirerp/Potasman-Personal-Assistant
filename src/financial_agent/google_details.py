"""Plain-text projections of private Google results. Never dump provider payloads."""

from .calendar_engine import window
from .mail_preview import UNSAFE

FIELDS = {
    "subject": ("Subject", "נושא"),
    "summary": ("Event", "אירוע"),
    "sender": ("From", "מאת"),
    "date": ("Date", "תאריך"),
    "toRecipients": ("To", "אל"),
    "ccRecipients": ("Cc", "עותק"),
    "bccRecipients": ("Bcc", "עותק מוסתר"),
    "start": ("Start", "התחלה"),
    "end": ("End", "סיום"),
    "location": ("Location", "מיקום"),
    "organizer": ("Organizer", "מארגן"),
    "attendees": ("Guests", "משתתפים"),
    "responseStatus": ("Response", "תגובה"),
    "recurrence": ("Repeat", "חזרה"),
    "attachments": ("Attachments", "קבצים מצורפים"),
    "name": ("Name", "שם"),
}
CHANGES = {
    "summary": FIELDS["summary"],
    "startTime": FIELDS["start"],
    "endTime": FIELDS["end"],
    "timeZone": ("Time zone", "אזור זמן"),
    "location": FIELDS["location"],
    "attendeeEmails": FIELDS["attendees"],
    "addedAttendeeEmails": ("Add guests", "הוספת משתתפים"),
    "responseStatus": FIELDS["responseStatus"],
    "description": ("Description", "תיאור"),
}
ACTIONS = {
    "create_event": ("Create event", "יצירת אירוע"),
    "update_event": ("Update event", "עדכון אירוע"),
    "delete_event": ("Delete event", "מחיקת אירוע"),
    "respond_to_event": ("RSVP", "תגובה להזמנה"),
}


def value_text(value, *, strict=False) -> str:
    if isinstance(value, list):
        return ", ".join(value_text(v, strict=strict) for v in value)
    if isinstance(value, dict):
        stamp = value.get("dateTime") or value.get("date")
        if stamp:
            value = " ".join(filter(None, [stamp, value.get("timeZone")]))
        else:
            value = (
                value.get("email")
                or value.get("emailAddress")
                or value.get("filename")
                or value.get("fileName")
                or value.get("name")
            )
    if not isinstance(value, str) or not value.strip() or UNSAFE.search(value):
        if strict:
            raise ValueError("Ambiguous Google field")
        return "—"
    return value


def open_item(item: dict, he: bool) -> str:
    lines = [
        f"{label[he]} · {value_text(item[k])}"
        for k, label in FIELDS.items()
        if item.get(k)
    ]
    body = item.get("plaintextBody") or item.get("description") or item.get("snippet")
    if isinstance(body, str):
        lines.extend(["", body])
    text = "\n".join(lines).strip()
    if len(text) > 12000:
        return text[:11900] + (
            "\n… המשך ב־Google" if he else "\n… Open Google for the rest"
        )
    return text or ("אין פרטים להצגה" if he else "No details available")


def list_result(action: str, result: dict, he: bool) -> str:
    labels = action == "list_labels"
    if not labels and action != "suggest_time":
        raise ValueError("Unsupported Google list")
    rows = result.get("labels" if labels else "timeSlots")
    partial = result.get("nextPageToken") or result.get("omittedAttendees")
    failure = "לא ניתן לאמת את התוצאות" if he else "Could not verify these results."
    if not isinstance(rows, list) or (not labels and partial):
        return failure
    lines = [
        ("תוויות" if he else "Labels")
        if labels
        else ("זמנים מוצעים" if he else "Suggested times")
    ]
    for row in rows[:30]:
        if not isinstance(row, dict):
            return failure
        try:
            if labels:
                line = value_text(row.get("name"), strict=True)
            else:
                start, end = window(row)
                zone = "ירושלים" if he else "Jerusalem"
                line = f"{start:%d/%m/%Y %H:%M} – {end:%d/%m/%Y %H:%M} · {zone}"
        except (ValueError, KeyError, TypeError):
            return failure
        lines.append("• " + line)
    if partial or len(rows) > 30:
        lines.append("רשימה חלקית" if he else "Partial list")
    elif not rows:
        lines.append("לא נמצאו תוצאות" if he else "No results")
    return "\n".join(lines)


def calendar_preview(name: str, account: str, args: dict, old: dict, he: bool) -> str:
    if (
        name not in ACTIONS
        or args.keys() - CHANGES.keys() - {"eventId", "notificationLevel"}
        or args.get("notificationLevel") != "ALL"
    ):
        raise ValueError("Unsupported event change")
    lines = [f"📅 {ACTIONS[name][he]} · {value_text(account, strict=True)}"]
    if name != "create_event":
        if not (old.get("summary") and old.get("start") and old.get("end")):
            raise ValueError("Unidentified event")
        window(old)
        lines.append("אירוע קיים" if he else "Current event")
        for k in ("summary", "start", "end", "location", "organizer", "attendees"):
            if old.get(k):
                lines.append(f"{FIELDS[k][he]} · {value_text(old[k], strict=True)}")
    if args.keys() & CHANGES.keys():
        lines.append("פרטי השינוי" if he else "Proposed details")
    for k, label in CHANGES.items():
        if k not in args:
            continue
        value = args[k]
        if k == "description":
            if UNSAFE.search(value.replace("\n", "")):
                raise ValueError("Unsafe description")
            value = "\n" + "\n".join("│ " + line for line in value.split("\n"))
        else:
            value = value_text(value, strict=True)
        lines.append(f"{label[he]} · {value}")
    lines.append(
        "עדכון לכל המשתתפים · אישור תוך 5 דקות"
        if he
        else "Notify all guests · Confirm within 5 minutes"
    )
    text = "\n".join(lines)
    if len(text) > 3400:
        raise ValueError("Oversized approval")
    return text
