"""Private Telegram statement previews and explicit ledger imports."""

import os
import re
from datetime import date, timedelta
from tempfile import TemporaryDirectory

import httpx

from . import observe
from .statements import DEFAULT_ALIAS, PROVIDERS
from .store import Store, key, now

LIMIT = 10_000_000
HELP = (
    "לתצוגה מקדימה של התנועות בקובץ, השיבו ישירות לקובץ עם /analyze\n"
    "כדי לנתח את הקובץ בלי לשמור תנועות, בחרו ״השב״ על הקובץ ושלחו לפי מקור וחודש החיוב. לדוגמה\n"
    "/analyze isracard 2026-11\n/analyze leumi 2026-11\n"
    "החליפו את החודש בחודש המתאים. לשמירה בספר ההוצאות החליפו את הפקודה ב־ /import"
)


def attachment_event(ident, doc, question, message_id=0):
    event = {"id": ident, "type": "attachment"}
    ext = doc.get("file_name", "").lower().rpartition(".")[2]
    if not doc:
        return dict(event, notice=HELP)
    if (
        ext not in {"csv", "xls", "xlsx", "pdf"}
        or not 0 < doc.get("file_size", 0) <= LIMIT
    ):
        return dict(
            event, notice="קובץ לא נתמך. יש לשלוח CSV, XLS, XLSX או PDF עד 10 MB."
        )
    event["message_id"] = message_id
    if not question.strip().startswith("/") or question.strip().lower() in (
        "/help",
        "/capabilities",
    ):
        return dict(event, file_id=doc["file_id"], ext=ext, question=question)
    if re.fullmatch(r"/analyze(?:@\w+)?", question.strip(), re.I):
        return dict(
            event,
            action="analyze",
            provider="preview",
            period=None,
            file_id=doc["file_id"],
            ext=ext,
            alias=DEFAULT_ALIAS,
        )
    match = re.fullmatch(
        r"/(analyze|import)\s+(isracard|leumi|ישראכרט|לאומי)\s+(20\d\d-(?:0[1-9]|1[0-2]))",
        question.strip().lower(),
    )
    if not match or match[3] > str(now().date())[:7]:
        return dict(event, notice=HELP)
    action, provider, period = match.groups()
    return dict(
        event,
        action=action,
        provider=PROVIDERS.get(provider, provider),
        period=period,
        file_id=doc["file_id"],
        ext=ext,
        alias=DEFAULT_ALIAS,
    )


@observe.measured("attachment.download", "ATTACHMENT_DOWNLOAD_FAILED")
def download(file_id):
    token = os.environ["TELEGRAM_TOKEN"]
    with httpx.Client(timeout=25, trust_env=False) as client:
        result = client.post(
            f"https://api.telegram.org/bot{token}/getFile", json={"file_id": file_id}
        )
        result.raise_for_status()
        path = result.json()["result"]["file_path"]
        if not re.fullmatch(r"documents/[a-zA-Z0-9_.-]+", path) or ".." in path:
            raise ValueError
        with client.stream(
            "GET", f"https://api.telegram.org/file/bot{token}/{path}"
        ) as response:
            response.raise_for_status()
            data = bytearray()
            for piece in response.iter_bytes(chunk_size=65536):
                if len(data) + len(piece) > LIMIT:
                    raise ValueError
                data.extend(piece)
            return bytes(data)


@observe.measured("attachment")
def attachment(db, e):
    from .agent import deliver, statement_result
    from .charts import chart as draw_chart
    from .ledger import summary
    from .reports import describe
    from .statements import StatementError, parse, reconcile

    ident = e["id"]
    en = e.get("language") == "en"
    if "notice" in e:
        return deliver(db, ident, e["notice"])
    observe.emit("attachment", "started", format=e.get("ext"))
    preview = e["action"] == "analyze"
    deliver(
        db,
        ident + "-received",
        "Preview only. No transactions will be saved."
        if en and preview
        else "הקובץ התקבל לבדיקה בלבד."
        if preview
        else "הקובץ התקבל לייבוא.",
    )
    try:
        data = download(e["file_id"])
    except (httpx.HTTPError, ValueError, KeyError):
        return deliver(
            db, ident, "הורדת הקובץ נכשלה. יש לשלוח שוב את הקובץ עם הפקודה בכיתוב."
        )
    args = e["provider"], e["period"], e["alias"]
    from . import sheets

    issues = []
    try:
        if preview and e["provider"] == "preview":
            workbook = sheets.read(data, e["ext"])
            if workbook is not None:
                return sheets.respond(db, e, workbook)
        rows = parse(data, e["ext"], *args, issues=issues if preview else None)
    except sheets.Clarify as exc:
        observe.emit("spreadsheet.analyse", "fallback", code="INTENT_AMBIGUOUS")
        return deliver(db, ident, str(exc), ephemeral=True)
    except httpx.HTTPError:
        raise
    except StatementError as exc:
        return deliver(
            db,
            ident,
            f"לא הצלחתי לנתח את קובץ {e['ext'].upper()}. {exc} לא נשמרו תנועות.",
        )
    except Exception as exc:
        observe.emit(
            "spreadsheet.analyse", "failed", code="SPREADSHEET_PARSE_FAILED", exc=exc
        )
        return deliver(
            db,
            ident,
            f"לא הצלחתי לעבד את קובץ {e['ext'].upper()}. בדקו שהקובץ נפתח ושהגיליון מכיל טבלת תנועות. לא נשמרו תנועות.",
        )
    if not preview:
        try:
            n = reconcile(db, rows, *args)
        except ValueError:
            return deliver(
                db, ident, "כבר נקלט דף אחר לאותו חודש ומקור. הדף הקיים נשאר ללא שינוי."
            )
        return statement_result(db, e, n)
    warning = ""
    if issues:
        included = sum(ok for ok, _ in issues)
        skipped = len(issues) - included
        observe.emit(
            "statement.parse", "fallback", rejected_rows=skipped, count=included
        )
        warning = f"\nלבדיקה · שורות שלא נכללו בסכומים ובתרשים: {skipped} · נכללו לפי תאריך חיוב חלופי: {included}"
        for ok, reason in issues[:6]:
            warning += "\n" + ("נכללה · " if ok else "לא נכללה · ") + reason
        if len(issues) > 6:
            warning += f"\nועוד {len(issues) - 6} שורות לבדיקה."
    if not rows:
        return deliver(
            db, ident, "לא נמצאו תנועות תקינות לחישוב. לא נשמרו תנועות." + warning
        )
    with TemporaryDirectory() as root:
        temp = Store(root)
        # Only copy user-defined merchant hashes and categories into the preview.
        temp.commit(db.merchant_rules())
        reconcile(temp, rows, *args)
        if e["period"] is None:
            dates = [date.fromisoformat(row["billing"]) for row in rows]
            start, end = min(dates), max(dates)
        else:
            start = date.fromisoformat(e["period"] + "-01")
            end = (start.replace(day=28) + timedelta(days=4)).replace(
                day=1
            ) - timedelta(days=1)
        from .ledger import category

        question = e.get("question", "").lower()
        cat = (
            category(question)
            if re.search("how much|spend|spent|כמה|הוצאות", question)
            else "unknown"
        )
        s = summary(temp, start, end, None if cat == "unknown" else cat)
        from .file_context import select

        select(db, e)
        if e.get("output") == "pdf":
            from . import archive, reports

            doc = db.get("documents/" + ident)
            if not doc:
                if issues:
                    return deliver(
                        db,
                        ident,
                        "Please resolve row warnings before PDF export · נא לתקן את השורות לפני יצוא"
                        + warning,
                    )
                _, data = reports.render(s)
                doc = archive.save(
                    db, ident, f"Preview · {start} – {end}", data, str(start)[:7]
                )
            archive.send(db, ident, doc)
            return
        chart = draw_chart(s)
        text = (
            (
                f"Preview · {len(rows)} rows · No ledger changes\n"
                if en
                else f"תצוגה מקדימה בלבד · {len(rows)} שורות · ללא שמירה בספר ההוצאות\n"
            )
            + warning
            + "\n"
            + describe(s, en)
        )
        if e["period"] is None and en:
            text += "\nUsing the billing date when present, otherwise the transaction date. Positive single-column amounts are expenses."
        elif e["period"] is None:
            text += "\nלפי תאריך החיוב בקובץ או תאריך העסקה אם חסר. בעמודת סכום יחידה, סכום חיובי נחשב להוצאה."
        if s["unresolved"]:
            from .ledger import money, norm

            text += "\n\nבתי עסק שעדיין דורשים סיווג"
            hashes = []
            for i, m in enumerate(s["unresolved"], 1):
                hashes.append(key(norm(m["name"])))
                text += f"\n{i}. {m['name'][:50]} · {money(m['amount'])}"
            db.put(
                "preview_labels/" + ident,
                {"hashes": hashes, "names": [m["name"][:60] for m in s["unresolved"]]},
            )
            text += (
                "\nלשמירת כלל קבוע, השיבו להודעה זו עם המספר והקטגוריה. לדוגמה\n1 דלק"
            )
        return deliver(db, ident, text, chart)
