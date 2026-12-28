"""Temporary Telegram references only. No workbook content in conversation memory."""

import re
import time
from dataclasses import asdict

from . import capabilities, intent, observe, spending
from .intent import ConversationContext, FileReference, Intent
from .store import Store, now

WINDOW = 900
PROMPT = "Reply to the file and ask “please analyze this” or use /analyze.\nהשיבו לקובץ עם ״נתח את זה״ או /analyze."
CHOOSE = "Which file? Reply directly to it or upload it again.\nלאיזה קובץ התכוונת? השיבו ישירות לקובץ או העלו אותו שוב."


def enabled(db: Store) -> bool:
    return db.get("context/settings", {}).get("enabled", True)


def references(db: Store) -> list[dict]:
    items = db.get("context/uploads", {}).get("items", [])
    valid = [r for r in items if r["expires"] > time.time()] if enabled(db) else []
    if valid != items:
        db.put("context/uploads", {"items": valid})
    return valid


def remember_upload(db: Store, e: dict) -> FileReference:
    ref = FileReference(
        e["file_id"],
        e["ext"],
        e.get("message_id", 0),
        e.get("created", time.time()) + WINDOW,
    )
    if (
        enabled(db)
        and ref.expires > time.time()
        and e.get("created", time.time())
        >= db.get("context/erase", {}).get("before", 0)
    ):
        old = [r for r in references(db) if r["file_id"] != ref.file_id]
        db.put("context/uploads", {"items": (old + [asdict(ref)])[-10:]})
        db.put("context/last", {})
    return ref


def direct(db: Store, e: dict):
    from .agent import deliver
    from .attachments import attachment

    if "notice" in e:
        return attachment(db, e)
    db.put("context/import", {})
    ref = remember_upload(db, e)
    if e.get("action"):
        return attachment(db, dict(e, expires=ref.expires))
    q = e.get("question", "").strip()
    if not q:
        return deliver(db, e["id"], PROMPT)
    if capabilities.specific(q.lower()) and not re.search(
        r"this|that|please|הזה|הזו", q.lower()
    ):
        return deliver(
            db,
            e["id"],
            capabilities.help_text(
                db, q.lower(), "he" if re.search("[א-ת]", q) else "en"
            ),
            ephemeral=True,
        )
    result = intent.classify(db, q, ConversationContext(ref, direct=True))
    if result.intent == Intent.HELP:
        return deliver(
            db,
            e["id"],
            capabilities.help_text(db, q.lower(), result.language),
            ephemeral=True,
        )
    return execute(db, e, result)


def follow(db: Store, e: dict, q: str) -> bool:
    from .agent import deliver

    if q.startswith("/") or "\n" in q:
        return False
    refs = references(db)
    last = spending.last(db)
    selected = last.get("kind") == "file"
    if selected and re.search(
        r"weather|shows|concerts|מזג אוויר|הופעות|exchange rate|שער הדולר", q
    ):
        return False
    if selected:
        refs = [r for r in refs if r["file_id"] == last["file_id"]]
    if not selected and not (
        re.search(intent.FILE, q) or re.search(intent.ANALYZE, q) and not last
    ):
        return False
    if re.search(
        r"\b(my expenses|my spending|my budget|my transactions|monthly report)\b|ההוצאות שלי|דוח חודשי",
        q,
    ) and not re.search(intent.FILE, q):
        return False
    if selected and re.search(
        r"\b(?:pdf|chart|graph|plot)\b.*\b(?:about|on the topic)\b|מסמך על", q
    ):
        return False
    ref = FileReference(**refs[0]) if len(refs) == 1 else None
    result = intent.classify(db, q, ConversationContext(ref, ambiguous=len(refs) > 1))
    if (
        ref
        and last.get("clarify")
        and result.intent == Intent.CHAT
        and len(q) < 80
        and not re.search(r"\?|cancel|stop|hello|thanks|תודה|שלום|בטל", q)
    ):
        result = intent.IntentResult(Intent.ANALYZE, result.language, target=ref)
    if result.intent not in (Intent.ANALYZE, Intent.CLARIFY, Intent.IMPORT):
        return False
    if not ref:
        observe.emit(
            "context.file",
            "fallback",
            code="INTENT_AMBIGUOUS" if refs else "FILE_CONTEXT_EXPIRED",
        )
        deliver(db, e["id"], CHOOSE, ephemeral=True)
        return True
    execute(db, e, result)
    return True


def execute(db: Store, e: dict, result: intent.IntentResult):
    from .agent import deliver
    from .attachments import HELP, attachment

    ref = result.target
    if ref and result.intent == Intent.IMPORT:
        from .imports import prepare

        return prepare(db, e, ref)
    if not ref or result.intent != Intent.ANALYZE:
        return deliver(
            db,
            e["id"],
            HELP if result.intent == Intent.IMPORT else PROMPT,
            ephemeral=True,
        )
    q = e["question"].lower()
    provider = re.search(r"\b(isracard|leumi|לאומי|ישראכרט)\b", q)
    period = re.search(r"\b20\d\d-(?:0[1-9]|1[0-2])\b", q)
    if period and period[0] > str(now().date())[:7]:
        return deliver(db, e["id"], HELP)
    source = provider[1] if provider and period else "preview"
    source = {"לאומי": "leumi", "ישראכרט": "isracard"}.get(source, source)
    return attachment(
        db,
        dict(
            e,
            **asdict(ref),
            action="analyze",
            period=period[0] if period and provider else None,
            provider=source,
            language=result.language,
            output=result.output,
            alias="personal-mastercard",
        ),
    )


def select(db: Store, e: dict) -> None:
    if enabled(db) and e.get("expires", 0) > time.time():
        db.put(
            "context/last",
            dict(kind="file", file_id=e["file_id"], expires=e["expires"]),
        )
