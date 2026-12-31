"""Owner-scoped archive and explicit Telegram delivery."""

import calendar
import os
import re
import time
from dataclasses import asdict, dataclass
from typing import Literal

import httpx

from . import identity, observe
from .identity import memory_enabled
from .language import is_hebrew
from .store import Store, key, now


@dataclass(frozen=True)
class ArchivedDocument:
    id: str
    title: str
    kind: Literal["financial", "general"]
    created: str
    path: str
    size: int
    language: str
    period: str = ""


def index(db: Store) -> list[dict]:
    docs = {d["id"]: d for d in db.all("documents")}
    for rid in db.report_ids():
        if rid in docs or not re.fullmatch("[a-f0-9]{32}", rid):
            continue
        s = db.get("reports/" + rid)
        if s:
            path = f"reports/{rid}.pdf"
            size = db.size(path)
            if not size:
                continue
            doc = ArchivedDocument(
                rid,
                s["start"] + " – " + s["end"],
                "financial",
                s["end"],
                path,
                size,
                "he",
                s["start"][:7],
            )
            db.put("documents/" + rid, asdict(doc))
            docs[rid] = asdict(doc)
    return sorted(docs.values(), key=lambda d: d["created"], reverse=True)


def save(db: Store, rid: str, title: str, data: bytes, period: str = "") -> dict:
    existing = db.get("documents/" + rid)
    if existing:
        return existing
    kind = "financial" if period else "general"
    path = (
        f"reports/{rid}.pdf" if period else f"documents/general/{now():%Y/%m}/{rid}.pdf"
    )
    if not data.startswith(b"%PDF"):
        raise ValueError("invalid PDF")
    db.file(path, data)
    doc = ArchivedDocument(
        rid,
        title[:90],
        kind,
        now().isoformat(),
        path,
        len(data),
        "he" if is_hebrew(title) or period else "en",
        period,
    )
    db.put("documents/" + rid, asdict(doc))
    return asdict(doc)


def send(db: Store, event_id: str, doc: dict) -> None:
    k = "receipts/" + key(event_id, "pdf")
    if db.get(k):
        return
    token = os.getenv("TELEGRAM_TOKEN")
    if not token:
        if db.cloud:
            raise RuntimeError("Telegram unavailable")
        return
    with observe.stage("telegram.document", "TELEGRAM_DELIVERY_FAILED") as send_info:
        res = httpx.post(
            "https://api.telegram.org/bot" + token + "/sendDocument",
            data={
                "chat_id": identity.recipient(db),
                "caption": doc["title"] + " · " + doc["id"][:12],
            },
            files={
                "document": (
                    doc["kind"] + "-" + doc["id"][:12] + ".pdf",
                    db.file(doc["path"]),
                    "application/pdf",
                )
            },
            timeout=30,
        )
        send_info["status"] = getattr(res, "status_code", None)
        res.raise_for_status()
    from . import history

    history.delivered("[PDF] " + doc["title"], res.json()["result"]["message_id"])
    db.put(k, dict(id=doc["id"], telegram=res.json()["result"]["message_id"]))
    if memory_enabled(db):
        db.put("context/selection", dict(id=doc["id"], expires=time.time() + 86400))


def purge(db: Store, doc: dict) -> None:
    rid = doc["id"]
    db.remove(doc["path"])
    if doc["kind"] == "financial":
        db.remove(f"reports/{rid}.png")
        db.delete("reports/" + rid)
    db.delete("documents/" + rid)
    db.put("context/selection", {})
    db.put("context/pending", {})


def button(label: str, command: str) -> dict:
    return dict(text=label, callback_data=command)


def handle(db: Store, e: dict, q: str) -> str:
    docs = index(db)
    if q.startswith("/documents"):
        parts = q.split()
        subset = [d for d in docs if len(parts) < 2 or parts[1] in ("all", d["kind"])]
        offset = (
            int(parts[2])
            if len(parts) == 3 and re.fullmatch(r"\d{1,6}", parts[2])
            else 0
        )
        buttons = []
        lines = [
            f"{len(subset)} PDFs · {sum(d['size'] for d in subset) / 1048576:.2f} MiB"
        ]
        for d in subset[offset : offset + 6]:
            code = d["id"][:12]
            lines.append(code + " · " + d["created"][:10] + " · " + d["title"])
            buttons.append(
                [
                    button("PDF " + code, "/document " + code),
                    button("Delete · מחיקה", "/delete_document " + code),
                ]
            )
        if len(subset) > offset + 6:
            buttons.append(
                [
                    button(
                        "Next · הבא",
                        f"/documents {parts[1] if len(parts) > 1 else 'all'} {offset + 6}",
                    )
                ]
            )
        e["buttons"] = buttons
        return "\n".join(lines)
    target = q.split()[-1]
    if target in ("that", "this", "זה", "pdf", "אותו", "הזה"):
        selection = db.get("context/selection", {})
        target = (
            selection.get("id", "") if selection.get("expires", 0) > time.time() else ""
        )
    matches = [
        d
        for d in docs
        if re.fullmatch("[0-9a-f]{12,32}", target) and d["id"].startswith(target)
    ]
    date = re.search(r"20\d\d-\d\d", q)
    if date and q.startswith("/document "):
        matches = [d for d in docs if d["period"] == date[0]]
    if len(matches) != 1:
        return "Choose a document · בחירת מסמך /documents"
    doc = matches[0]
    if q.startswith("/delete_document "):
        db.put("context/pending", dict(id=doc["id"], expires=time.time() + 300))
        command = "/confirm_delete " + doc["id"][:12]
        e["buttons"] = [[button("Confirm · אישור", command)]]
        return (
            "Delete archived copy? · למחוק מהארכיון? " + doc["title"] + "\n" + command
        )
    if q.startswith("/confirm_delete "):
        pending = db.get("context/pending", {})
        if pending.get("id") != doc["id"] or pending["expires"] <= time.time():
            return "Expired · פג תוקף"
        purge(db, doc)
        return "Deleted from archive · נמחק מהארכיון"
    send(db, e["id"], doc)
    return ""


def stats(db: Store) -> dict:
    docs = db.all("documents")
    return dict(count=len(docs), bytes=sum(d["size"] for d in docs))


def acknowledge(callback: str) -> None:
    token = os.getenv("TELEGRAM_TOKEN")
    if token:
        try:
            httpx.post(
                "https://api.telegram.org/bot" + token + "/answerCallbackQuery",
                json={"callback_query_id": callback},
                timeout=3,
            )
        except httpx.HTTPError:
            # An expired spinner must not block an authenticated document request.
            return


def command(db: Store, q: str, e: dict) -> str | None:
    q = q.lower()
    if q.split(" ")[0] in (
        "/documents",
        "/document",
        "/delete_document",
        "/confirm_delete",
    ):
        return q
    if re.fullmatch(
        r"(?:show |list )?(?:my )?(?:documents|pdfs|archive)|המסמכים שלי|ארכיון", q
    ):
        return "/documents"
    if re.match(r"^(delete|remove|מחק|תמחק) ", q) and re.search(
        "pdf|document|report|מסמך|דוח", q
    ):
        ref = next(
            (
                r["id"]
                for r in db.all("receipts")
                if e.get("reply") and r.get("telegram") == e["reply"]
            ),
            None,
        )
        code = re.search(r"\b[a-f0-9]{12}\b", q)
        if (
            not ref
            and not code
            and not re.fullmatch(
                r"(delete|remove) (this|that) (pdf|document|report)|(?:תמחק|מחק) את (?:המסמך|הדוח) הזה",
                q,
            )
        ):
            return "/documents"
        return "/delete_document " + (ref or (code[0] if code else "that"))
    if re.search("again|resend|שוב|שלח מחדש", q) and re.search(
        "report|pdf|document|דוח|מסמך", q
    ):
        date = re.search(r"20\d\d-\d\d", q)
        if date:
            return "/document " + date[0]
        hebrew = [
            "",
            "ינואר",
            "פברואר",
            "מרץ",
            "אפריל",
            "מאי",
            "יוני",
            "יולי",
            "אוגוסט",
            "ספטמבר",
            "אוקטובר",
            "נובמבר",
            "דצמבר",
        ]
        for i, name in enumerate(calendar.month_name):
            if i and (re.search(rf"\b{name}\b", q, re.I) or hebrew[i] in q):
                year = re.search(r"20\d\d", q)
                return f"/document {int(year[0]) if year else now().year - int(i > now().month)}-{i:02d}"
        return "/document that" if re.search("that|this|הזה", q) else "/documents"
    return None
