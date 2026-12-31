"""Explicit, expiring Telegram import confirmations. Only the serialized worker writes."""

import calendar
import hashlib
import re
import secrets
import time
from dataclasses import asdict

import httpx

from . import archive, attachments, statements
from .identity import memory_enabled
from .intent import FileReference
from .ledger import money
from .statements import DEFAULT_ALIAS as ALIAS
from .statements import PROVIDERS
from .store import Store, key, now

PATH = "context/import"

ASK = "Reply with the provider and billing month, e.g. Isracard 2026-01 · יש לציין מקור וחודש חיוב, למשל לאומי 2026-01"
EXPIRED = "Expired or unavailable. Reply to the original file. · האישור לא תקף, השיבו לקובץ המקורי."
BLOCKED = "No import. Check the file, billing month and row warnings. · הייבוא לא בוצע. בדקו את הקובץ, החודש והשורות."


def details(q: str) -> tuple[str, str] | None:
    providers = set(re.findall(r"\b(?:isracard|leumi|ישראכרט|לאומי)\b", q.lower()))
    periods = set(re.findall(r"(?<![\d-])20\d\d-(?:0[1-9]|1[0-2])(?![\d-])", q))
    hebrew = "ינואר פברואר מרץ אפריל מאי יוני יולי אוגוסט ספטמבר אוקטובר נובמבר דצמבר".split()
    for month, name in enumerate(hebrew, 1):
        pattern = rf"(?i)\b(?:{calendar.month_name[month]}|{calendar.month_abbr[month]}|[בלמ]?{name})\s+(20\d\d)\b"
        for year in re.findall(pattern, q):
            periods.add(f"{year}-{month:02d}")
    if len(providers) != 1 or len(periods) != 1:
        return None
    provider = providers.pop()
    return PROVIDERS.get(provider, provider), periods.pop()


def strict(data: bytes, ref: FileReference, provider: str, period: str) -> list:
    try:
        rows = statements.parse(data, ref.ext, provider, period, ALIAS)
    except Exception as exc:
        raise ValueError("unreadable statement") from exc
    if not rows or any(r["currency"] != "ILS" for r in rows):
        raise ValueError("currency")
    return rows


def prepare(db: Store, e: dict, ref: FileReference) -> None:
    from .agent import deliver

    db.put(PATH, {})
    if ref.expires <= time.time():
        return deliver(db, e["id"], EXPIRED, ephemeral=True)
    selected = details(e["question"])
    pending = dict(ref=asdict(ref), expires=ref.expires)
    if not selected:
        if memory_enabled(db):
            db.put(PATH, pending)
        prompt = (
            ASK
            if db.get(PATH)
            else "Reply directly to your file with “save Isracard 2026-01” using the correct provider and month · השיבו לקובץ עם מקור וחודש"
        )
        return deliver(db, e["id"], prompt, ephemeral=True)
    provider, period = selected
    if period > str(now().date())[:7]:
        return deliver(db, e["id"], BLOCKED, ephemeral=True)
    try:
        data = attachments.download(ref.file_id)
        rows = strict(data, ref, provider, period)
    except (ValueError, KeyError, httpx.HTTPError):
        return deliver(db, e["id"], BLOCKED, ephemeral=True)
    if db.get("statements/" + key(provider, period, ALIAS)):
        return deliver(
            db,
            e["id"],
            "A statement already exists for this month and provider · כבר נקלט דף ממקור זה לחודש הנבחר",
            ephemeral=True,
        )
    code = key(
        db.owner,
        e["id"],
        ref.file_id,
        provider,
        period,
        hashlib.sha256(data).hexdigest(),
        rows,
    )[:20]
    pending.update(
        code=code,
        provider=provider,
        period=period,
        digest=hashlib.sha256(data).hexdigest(),
        rows=key(rows),
        expires=min(ref.expires, time.time() + 300),
    )
    db.put(PATH, pending)
    label = ref.message_id or key(ref.file_id)[:8]
    total = money(sum(r["amount"] for r in rows))
    text = f"Preview · תצוגה מקדימה\n{provider.title()} · {period} · {ref.ext.upper()} #{label}\n{len(rows)} rows · שורות\nSigned statement total · סך תנועות נטו {total}\nNo verified control total · ללא סכום בקרה מאומת\nSave to ledger? · לשמור בספר ההוצאות?"
    buttons = [
        [
            archive.button("Confirm · אישור", "/confirm_import " + code),
            archive.button("Cancel · ביטול", "/cancel_import " + code),
        ]
    ]
    deliver(db, e["id"], text, buttons=buttons, ephemeral=True)


def handle(db: Store, e: dict, q: str) -> bool:
    from .agent import deliver, statement_result

    pending = db.get(PATH, {})
    match = re.fullmatch(r"/(confirm|cancel)_import ([a-f0-9]{20})", q)
    if not match:
        if (
            pending
            and not pending.get("code")
            and details(q)
            and not q.startswith("/")
            and not re.search(r"don't|cancel|stop|ביטול|לא |אל ", q)
        ):
            prepare(db, e, FileReference(**pending["ref"]))
            return True
        if pending and q in ("cancel", "ביטול", "בטל"):
            db.put(PATH, {})
            deliver(db, e["id"], "Cancelled · בוטל", ephemeral=True)
            return True
        return False
    if e.get("callback"):
        archive.acknowledge(e["callback"])

    def stop(text):
        deliver(db, e["id"], text, ephemeral=True)
        return True

    receipt = db.get("imports/" + e["id"])
    if receipt:
        statement_result(db, dict(id=e["id"], **receipt["args"]), receipt["count"])
        return True
    if pending.get("expires", 0) <= time.time() or not secrets.compare_digest(
        pending.get("code", ""), match[2]
    ):
        return stop(EXPIRED)
    if match[1] == "cancel":
        db.put(PATH, {})
        return stop("Cancelled · בוטל")
    ref = FileReference(**pending["ref"])
    args = dict(provider=pending["provider"], period=pending["period"], alias=ALIAS)
    try:
        data = attachments.download(ref.file_id)
        if hashlib.sha256(data).hexdigest() != pending["digest"]:
            raise ValueError("changed")
        rows = strict(data, ref, args["provider"], args["period"])
        if key(rows) != pending["rows"] or pending["expires"] <= time.time():
            raise ValueError("changed")
        count = statements.reconcile(db, rows, **args)
    except (ValueError, KeyError, httpx.HTTPError):
        db.put(PATH, {})
        return stop(BLOCKED)
    db.commit({"imports/" + e["id"]: dict(args=args, count=count), PATH: {}})
    statement_result(db, dict(id=e["id"], **args), count)
    return True
