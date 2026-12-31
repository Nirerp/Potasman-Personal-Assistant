"""Private Telegram reminders. No calendar grant or model required."""

import re
import time
from datetime import datetime

from . import archive, household, identity, runtime
from . import google_link as crypto
from . import scheduling as s
from .language import is_hebrew
from .store import Store, key

DRAFT = "context/reminder"
TRIGGER = re.compile(
    r"\bremind(?:er[s]?)?\b|תזכיר|תזכורת|תזכורות|^/remind|^/nx r_", re.I
)


def private(db: Store, q: str, reply: dict) -> bool:
    from .briefings import REQUEST

    if q.strip().lower() in ("forget everything", "שכח הכל"):
        return False
    return bool(
        REQUEST.search(q)
        or (
            TRIGGER.search(q)
            and not re.match(
                r"(?i)^(?:search|find|show|check|חפש|בדוק).*(?:gmail|inbox|mail|מייל|דואר)",
                q,
            )
        )
        or (
            not q.startswith("/")
            and (
                db.get(DRAFT, {}).get("expires", 0) > time.time()
                or (
                    reply.get("message_id")
                    and db.get("reminder_replies/" + key(reply["message_id"]))
                )
            )
        )
    )


def event(db: Store, q: str, update: int, stamp: float, callback: str | None) -> dict:
    from .briefings import immediate

    payload = dict(q=q, stamp=stamp, callback=callback)
    if immediate(q):
        payload["grant_version"] = crypto.link(db).get("version")
    ident = key("telegram", update)
    return dict(
        id=ident,
        type="reminder",
        ref=ident,
        body=crypto.seal(db, "reminder:" + ident, payload),
    )


def say(db: Store, text: str, rows: list | None = None) -> None:
    fields = dict(
        chat_id=identity.recipient(db),
        text=text,
        link_preview_options={"is_disabled": True},
    )
    if rows:
        fields["reply_markup"] = {"inline_keyboard": rows}
    result = household.telegram("sendMessage", **fields)
    if result.get("message_id"):
        db.put("reminder_replies/" + key(result["message_id"]), {"private": True})


def content(db: Store, row: dict) -> str:
    return crypto.unseal(db, "timer:" + row["id"], row["body"])["text"]


def label(row: dict) -> str:
    stamp = datetime.fromtimestamp(row["due"], s.ZONE).strftime("%d/%m/%Y %H:%M")
    rule = row.get("rule")
    if not rule:
        return stamp
    he = row["he"]
    labels = {
        "daily": "כל יום" if he else "Daily",
        "workdays": "ראשון עד חמישי" if he else "Sunday–Thursday",
    }
    return (
        stamp
        + " · "
        + (
            labels[rule]
            if rule in labels
            else ("כל יום " + s.HE[int(rule)] if he else "Every " + s.NAMES[int(rule)])
        )
    )


def buttons(row: dict, delivered=False) -> list:
    he = row["he"]

    def b(en, heb, cmd):
        return household.button(
            heb if he else en, "r_" + cmd + " " + row["id"] + " " + row["version"]
        )

    if delivered:
        return [
            [
                b("Done", "בוצע", "done"),
                b("+10 min", "+10 דקות", "ten"),
                b("+1 hour", "+שעה", "hour"),
            ]
        ]
    if row.get("rule"):
        return [
            [
                b("Edit", "עריכה", "edit"),
                b("Skip next", "דילוג", "skip"),
                b("Cancel series", "ביטול הסדרה", "cancel"),
            ]
        ]
    return [[b("Edit", "עריכה", "edit"), b("Cancel", "ביטול", "cancel")]]


def send(db: Store, rows: list, texts: dict) -> None:
    first = rows[0]
    if len(rows) == 1:
        return say(
            db, "🔔 " + texts[first["id"]] + "\n" + label(first), buttons(first, True)
        )
    title = "תזכורות שהוחמצו" if first["he"] else "Missed reminders"
    lines = [label(r) + " · " + texts[r["id"]] for r in rows]
    say(db, f"🔔 {title} ({len(rows)})\n" + "\n".join(lines) + "\n/reminders")


def save(
    db: Store,
    ident: str,
    version: str,
    text: str,
    due: float,
    he: bool,
    old: dict,
    rule: str = "",
    clock: str = "",
) -> None:
    row = dict(
        id=ident,
        version=version,
        body=crypto.seal(db, "timer:" + ident, {"text": text}),
        due=due,
        rule=rule,
        clock=clock,
        he=he,
        status="pending",
        epoch=crypto.generation(db),
    )

    def change(data):
        if (
            data.get("version") == version
            and data.get("status") == "pending"
            and not data.get("queued")
        ):
            return True
        if data and (
            not old
            or data.get("version") != old["version"]
            or data["status"] != old["status"]
        ):
            return False
        if not data and old:
            return False
        data.clear()
        data.update(row)
        return True

    if not db.update_atomic("timers/" + ident, change):
        return
    s.enqueue(db, row, time.time())
    say(
        db,
        ("🔔 אזכיר לך" if he else "🔔 Reminder set") + " · " + label(row) + "\n" + text,
        buttons(row),
    )


def handle(db: Store, e: dict) -> None:
    data = crypto.unseal(db, "reminder:" + e["ref"], e["body"])
    q = data["q"].strip()
    t = datetime.fromtimestamp(data["stamp"], s.ZONE)
    he = is_hebrew(q) or (
        q.startswith("/") and identity.preferences(db)["language"] == "he"
    )
    from . import briefings

    if (
        briefings.REQUEST.search(q)
        and not s.PREFIX.match(q)
        and not q.startswith("/nx")
    ) or (data["callback"] and q.startswith("/nx r_brief")):
        if data["callback"]:
            archive.acknowledge(data["callback"])
        return briefings.settings(db, q, t, he, data.get("grant_version"))
    version = key(e["id"], "version")[:14]
    ident = key(e["id"], "timer")[:16]
    old = {}
    draft = db.get(DRAFT, {})
    if draft.get("expires", 0) <= time.time():
        draft = {}
    if q == "/nx r_list" and data["callback"]:
        archive.acknowledge(data["callback"])
        q = "/reminders"
    offset = 0
    if data["callback"] and re.fullmatch(r"/nx r_page [0-9]{1,5}", q):
        archive.acknowledge(data["callback"])
        offset = int(q.split()[-1])
        q = "/reminders"
    if q.startswith("/nx r_"):
        if not data["callback"]:
            return
        archive.acknowledge(data["callback"])
        match = re.fullmatch(
            r"/nx r_(edit|cancel|skip|ten|hour|done) ([a-f0-9]{16}) ([a-f0-9]{14})", q
        )
        if not match:
            return
        action, ident, token = match.groups()
        path = "timers/" + ident
        old = db.get(path, {})
        if (
            s.active(db, old)
            and old.get("previous") == token
            and action in ("done", "ten", "hour")
        ):

            def consume(r):
                if r.get("previous") == token:
                    r.pop("previous")
                    return True

            if not db.update_atomic(path, consume):
                return
            if action == "done":
                return say(db, "✅")
            runtime.require("reminders", "snooze_reminder")
            return save(
                db,
                key(ident, token)[:16],
                version,
                content(db, old),
                t.timestamp() + (600 if action == "ten" else 3600),
                old["he"],
                {},
            )
        if (
            not s.active(db, old)
            or old.get("version") != token
            or old["status"]
            != ("pending" if action in ("edit", "cancel", "skip") else "sent")
        ):
            return say(db, "Expired · פג תוקף")
        he = old["he"]
        if action == "skip" and old.get("rule"):
            runtime.require("reminders", "update_reminder")
            s.advance(db, old, t.timestamp())
            return say(db, label(db.get(path)))
        if action in ("cancel", "done"):
            runtime.require("reminders", "cancel_reminder")
            db.update_atomic(
                path,
                lambda r: (
                    r.clear()
                    if r.get("version") == token and r.get("status") == old["status"]
                    else None
                ),
            )
            return say(db, "✅")
        if action == "edit":
            db.put(DRAFT, dict(edit=ident, version=token, expires=time.time() + 900))
            return say(
                db,
                "מתי להזכיר? אפשר גם לשנות את הטקסט."
                if he
                else "When should I remind you? Include new text to replace it.",
            )
        runtime.require("reminders", "snooze_reminder")
        return save(
            db,
            ident,
            version,
            content(db, old),
            t.timestamp() + (600 if action == "ten" else 3600),
            he,
            old,
        )
    manage = re.match(
        r"(?i)^(cancel|move|edit|בטל|הזז)\s+(?:my )?(.*?)(?:reminder|תזכורת)(.*)$", q
    )
    if manage:
        needle = (manage[2] + " " + manage[3]).strip(" .").lower()
        matches = [
            x
            for x in db.all("timers")
            if x
            and x["status"] == "pending"
            and s.active(db, x)
            and needle in content(db, x).lower()
        ]
        if len(matches) == 1:
            row = matches[0]
            return say(db, label(row) + "\n" + content(db, row), buttons(row))
        q = "/reminders"
    if q == "/reminders" or re.search(
        r"my reminders|list reminders|התזכורות שלי", q, re.I
    ):
        runtime.require("reminders", "list_reminders")
        rows = sorted(
            [
                r
                for r in db.all("timers")
                if r and s.active(db, r) and r["status"] == "pending"
            ],
            key=lambda r: r["due"],
        )
        if not rows:
            return say(db, "אין תזכורות" if he else "No upcoming reminders.")
        for row in rows[offset : offset + 5]:
            say(db, label(row) + "\n" + content(db, row), buttons(row))
        if len(rows) > offset + 5:
            say(
                db,
                f"{offset + 5}/{len(rows)}",
                [[household.button("עוד" if he else "More", f"r_page {offset + 5}")]],
            )
        return
    if q.lower() in ("cancel", "ביטול"):
        db.delete(DRAFT)
        return say(db, "✅")
    if s.PREFIX.match(q):
        draft = {}
    if not draft and not re.search(
        r"remind me|set (?:a )?reminder|תזכיר(?:י)? לי|^תזכורת|^/remind", q, re.I
    ):
        return say(db, "/reminders")
    if draft.get("edit"):
        ident = draft["edit"]
        old = db.get("timers/" + ident, {})
        if old.get("version") != draft["version"] or old["status"] != "pending":
            return say(db, "Expired · פג תוקף")
    parsed = s.parse(q, t)
    text, due, rule, clock = parsed or ("", 0, "", "")
    if old.get("rule") and due and not rule and clock:
        rule = old["rule"]
        due = s.next_due(rule, clock, t.timestamp())
    if old and not text:
        text = content(db, old)
    if draft.get("body") and not s.PREFIX.match(q):
        prior = crypto.unseal(db, "draft", draft["body"])["text"]
        if prior and not draft.get("due") and (combined := s.parse(prior + " " + q, t)):
            text, due, rule, clock = combined
        if not text:
            text = prior
        if not due and draft.get("due"):
            due = draft["due"]
            rule, clock = draft.get("rule", ""), draft.get("clock", "")
            text = q
    if not text or not due or len(text) > 600:
        if not old:
            pending = "" if parsed else s.PREFIX.sub("", q)[:600]
            db.put(
                DRAFT,
                dict(
                    expires=time.time() + 900,
                    due=due,
                    rule=rule,
                    clock=clock,
                    body=crypto.seal(db, "draft", {"text": pending}),
                ),
            )
        return say(
            db,
            "מה להזכיר ומתי? למשל: תזכיר לי להתקשר מחר בשעה 09:00"
            if he
            else "What and when? Try ‘remind me to call tomorrow at 09:00’.",
        )
    runtime.require("reminders", "update_reminder" if old else "create_reminder")
    db.delete(DRAFT)
    save(db, ident, version, text, due, he, old, rule, clock)
