"""Conversation context never includes ledger or search results."""

import json
import re
import time
from dataclasses import asdict, dataclass

from . import intelligence, runtime, spending, web
from .store import Store, key


@dataclass(frozen=True)
class MemoryEntry:
    id: str
    text: str
    kind: str


PRIVATE = r"(?i)₪|\$|€|\b(card|account|iban|debit|credit|bank|password|secret|token|budget|salary|payment|purchase|transaction|merchant|fuel|ils|pin|otp)\b|[0-9]{5}|@|https?://|בנק|חשבון|סיסמ|תשלום|אשראי|עסק[אה]|משכורת|קוד|תקציב"


def eligible(q: str) -> bool:
    return not (
        runtime.finance(q)
        or re.search(PRIVATE, q)
        or "\n" in q
        or re.search(r"\d[\s.,:+-]+\d", q)
    )


def recent(db: Store) -> list:
    turns = db.get("context/turns", {}).get("items", [])
    valid = [t for t in turns if t["at"] > time.time() - 86400]
    if valid != turns:
        db.put("context/turns", {"items": valid})
    return valid


def clean(db: Store) -> None:
    from .file_context import references

    references(db)
    recent(db)
    for view in db.all("views"):
        if view["expires"] <= time.time():
            db.delete("views/" + view["id"])
    for name in (
        "import",
        "last",
        "topic",
        "research",
        "series",
        "finance",
        "selection",
        "confirm",
        "pending",
    ):
        data = db.get("context/" + name)
        if data and data["expires"] <= time.time():
            db.put("context/" + name, {})


def save(db: Store, text: str, kind: str) -> str:
    if not text or not eligible(text) or re.search(r"\d", text):
        return "Only general preferences without sensitive details · העדפות כלליות בלבד"
    entry = MemoryEntry(key(text)[:12], text[:300], kind)
    db.put("memories/" + entry.id, asdict(entry))
    return "Saved · נשמר " + entry.id


def forget(db: Store, target: str) -> str:
    stamp = time.time()
    if target == "all":
        from . import history

        history.erase(db)
        db.delete("preferences/research")
    for view in db.all("views"):
        db.delete("views/" + view["id"])
    for entry in db.all("memories"):
        if target in ("all", entry["id"]):
            db.delete("memories/" + entry["id"])
    for name in (
        "import",
        "last",
        "uploads",
        "turns",
        "topic",
        "research",
        "series",
        "finance",
        "selection",
        "confirm",
        "pending",
    ):
        db.put("context/" + name, {})
    db.put("context/erase", {"before": stamp})
    for e in db.all("events"):
        if (
            e["type"] == "chat"
            and e.get("created", stamp) < stamp
            and e.get("question")
        ):
            db.put("events/" + e["id"], dict(id=e["id"], type="chat", status="done"))
    return "Cleared · נמחק"


def control(db: Store, q: str) -> str:
    enabled = db.get("context/settings", {}).get("enabled", True)
    low = q.lower()
    if low in ("what do you remember about me?", "מה אתה זוכר עליי?") or re.fullmatch(
        r"/memory(?: [1-9]\d{0,5})?", low
    ):
        page = int(low.split()[1]) if low.startswith("/memory ") else 1
        start = (page - 1) * 10
        items = sorted(db.all("memories"), key=lambda m: m["id"])
        lines = ["ON" if enabled else "OFF"]
        if city := db.get("preferences/research", {}).get("city"):
            lines.append("Search city · עיר לחיפוש " + city)
        lines.extend(m["id"] + " · " + m["text"] for m in items[start : start + 10])
        if len(items) > start + 10:
            lines.append(f"/memory {page + 1}")
        return "\n".join(lines)
    if low in ("/memory off", "/memory on"):
        db.put("context/settings", {"enabled": low.endswith("on")})
        if low.endswith("off"):
            for name in (
                "uploads",
                "import",
                "last",
                "turns",
                "topic",
                "research",
                "series",
                "finance",
                "selection",
            ):
                db.put("context/" + name, {})
        return low
    match = re.fullmatch(r"(?i)(?:/remember|remember(?: that)?|תזכור|זכור) (.+)", q)
    if match:
        return save(db, match[1], "preference") if enabled else "/memory off"
    if low in ("/forget all", "forget everything", "שכח הכל"):
        db.put("context/confirm", {"expires": time.time() + 300})
        return "Confirm · לאישור /forget confirm"
    if (
        low == "/forget confirm"
        and db.get("context/confirm", {}).get("expires", 0) > time.time()
    ):
        return forget(db, "all")
    if re.fullmatch(r"/forget [a-f0-9]{12}", low):
        target = low.split()[1]
        if not db.get("memories/" + target):
            return "Unknown ID · /memory"
        return forget(db, target)
    return "/memory · /remember … · /forget <id>"


def converse(db: Store, event: dict) -> str:
    q = event["question"].strip()
    if re.match(
        r"(?i)^(?:/memory|/remember|/forget|remember |forget everything|תזכור |זכור |שכח הכל|what do you remember about me|מה אתה זוכר עליי)",
        q,
    ):
        return runtime.invoke("personal-memory", runtime.memory, control, db, q)
    educational = bool(
        not re.search(PRIVATE, q)
        and re.match(r"(?i)^(what is|define|explain|מה זה|הסבר)", q)
        and not re.search(r"(?i)my |שלי|\d|\n|@|https?:|סיסמ|token|password", q)
    )
    if (not eligible(q) and not educational) or len(q) > 500:
        return "Please remove private details or use /report · נא להסיר פרטים אישיים או להשתמש בפקודת הדוח"
    enabled = db.get("context/settings", {}).get("enabled", True)
    if (answer := web.research(db, event, q)) is not None:
        return answer
    turns = recent(db) if enabled else []
    words = set(q.lower().split())
    memories = (
        sorted(
            db.all("memories"),
            key=lambda m: (
                len(words.intersection(m["text"].lower().split())),
                m["kind"] == "preference",
            ),
            reverse=True,
        )
        if enabled
        else []
    )
    value = json.dumps(
        dict(
            question=intelligence.safe(q),
            history=[[t["q"], t["a"]] for t in turns[-4:]],
            notes=[
                m["text"]
                for m in memories
                if m["kind"] == "preference"
                or words.intersection(m["text"].lower().split())
            ][:4],
        ),
        ensure_ascii=False,
    )
    result = intelligence.ask(db, "conversation", value)
    if result.get("needs_search") is True:
        return web.research(db, event, q, force=True)
    answer = result.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        from . import observe

        observe.mark("degraded")
        return (
            "שלום! איך אפשר לעזור?"
            if q in ("שלום", "היי")
            else "Hello! How can I help?"
            if q.lower() in ("hi", "hello")
            else "Chat unavailable · השיחה אינה זמינה כרגע"
        )
    if enabled and eligible(q) and not any(t["id"] == event["id"] for t in turns):
        turns.append(
            dict(
                id=event["id"],
                at=time.time(),
                q=intelligence.safe(q),
                a=intelligence.safe(answer) if eligible(answer) else "",
            )
        )
        if len(turns) >= 10:
            note = intelligence.ask(
                db,
                "personal-memory",
                json.dumps([t["q"] for t in turns], ensure_ascii=False),
            ).get("summary")
            if isinstance(note, str):
                save(db, note, "summary")
            turns = turns[-2:]
        db.put("context/turns", {"items": turns})
    spending.remember(
        db,
        "conversation",
        answer=answer[:3800] if eligible(q) and not re.search(PRIVATE, answer) else "",
    )
    return answer[:3800]
