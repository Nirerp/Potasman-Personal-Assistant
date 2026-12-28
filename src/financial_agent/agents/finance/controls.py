"""Owner-local previews and single-use compare-and-commit controls."""

import re
import time
from decimal import Decimal

from ... import archive, identity, ledger, observe, runtime
from ...store import Store, key
from . import Query, execute, mode

STALE = "This preview is no longer valid. · האישור אינו בתוקף"
BUTTONS = (("Confirm", "אישור"), ("Edit", "עריכה"), ("Cancel", "ביטול"))


def send(db, e, text, buttons=None):
    from ...agent import deliver

    deliver(db, e["id"], text, buttons=buttons)


def prepare(
    db: Store,
    e: dict,
    action: str,
    changes: dict,
    text: str,
    *,
    code="",
    he=False,
    originals=None,
) -> None:
    if execute(db, Query(action=action)) != "preview":
        raise PermissionError("Preview only")
    skill = "finance-budget" if action == "set_budget" else "finance-categorization"
    if not runtime.authorize(skill, runtime.ledger):
        return send(db, e, STALE)
    token = key(db.owner, e["id"], action)
    path = "finance_approvals/" + token
    session = db.get("context/session")
    snapshot = {k: key(originals[k] if originals else db.get(k)) for k in changes}
    snapshot["context/session"] = key(session)
    record = dict(
        owner=db.owner,
        action=action,
        status="pending",
        until=time.time() + 300,
        changes=changes,
        checks=snapshot,
        code=code,
        he=he,
    )
    if not db.put(path, record, create=True):
        prior = db.get(path)
        if (
            prior["status"] != "pending"
            or prior["changes"] != changes
            or prior["until"] <= time.time()
        ):
            return send(db, e, STALE)
    buttons = [
        [
            dict(text=pair[int(he)], callback_data=f"/fin {op} {token}")
            for op, pair in zip(("ok", "edit", "no"), BUTTONS, strict=True)
        ]
    ]
    observe.emit("finance.approval", approval="preview", agent="finance")
    send(
        db,
        e,
        text + ("\nהאישור תקף ל־5 דקות" if he else "\nConfirm within 5 minutes"),
        buttons,
    )


def selected(db, question):
    return next(
        (
            r
            for r in ledger.active(db)
            if question["id"] in (r["id"], r.get("matched"))
            and r["state"] != "review"
            and r.get("kind", "expense") == "expense"
        ),
        None,
    )


def category(db, e, code, text):
    from .merchants import keyboard

    question = db.get("questions/" + code)
    if not question or not question.get("open") or not (row := selected(db, question)):
        return send(db, e, STALE)
    he = bool(re.search("[א-ת]", text)) or identity.preferences(db)["language"] == "he"
    if re.fullmatch("later|אחר כך|skip|דלג", text):
        return send(
            db, e, "/pending · נשאר לסיווג" if he else "Saved for later · /pending"
        )
    if re.search("garage|מוסך|טיפול לרכב", text):
        cat = "transport"
    elif re.search(r"סופר|supermarket", text):
        cat = "groceries"
    else:
        cat = ledger.category(text)
    if cat == "unknown":
        return send(
            db,
            e,
            "איזו קטגוריה?" if he else "Which category?",
            keyboard(code, he, all_categories=True),
        )
    label = ledger.CATS[cat] if he else cat
    merchant = row["merchant"]
    amount = (
        ledger.money(row["amount"])
        if row["currency"] == "ILS"
        else f"{row['amount'] / 100:.2f} {row['currency']}"
    )
    updated = dict(row, category=cat)
    alias = re.search(
        r"(?:call it|name it|זה עסק בשם|שם העסק) ([a-zא-ת ]{2,50})(?:,|$)", text
    )
    if alias:
        updated["display_name"] = alias[1].strip()
        merchant += f" ({updated['display_name']})"
    changes = {
        "transactions/" + row["id"]: updated,
        "questions/" + code: dict(question, open=False),
    }
    prepare(
        db,
        e,
        "categorize",
        changes,
        f"{merchant} · {amount} · {row['date']}\n"
        + ("רק העסקה הזו" if he else "This purchase only")
        + f" → {label}",
        he=he,
        code=code,
        originals={"transactions/" + row["id"]: row, "questions/" + code: question},
    )


def decision(db, e, op, token):

    path = "finance_approvals/" + token
    record = db.get(path, {})
    if (
        record.get("event") == e["id"]
        and record.get("status") == op
        and identity.current(db)
    ):
        return receipt(db, e, record)

    if (
        record.get("owner") != db.owner
        or record.get("status") != "pending"
        or record.get("until", 0) <= time.time()
        or not identity.current(db)
    ):
        return send(db, e, STALE)
    he = record["he"]
    code = record["code"]
    changes = record["changes"]
    action = record["action"]
    if op == "ok" and action == "categorize":
        row = selected(db, db.get("questions/" + code, {}))
        if not row or "transactions/" + row["id"] not in changes:
            return send(db, e, STALE)
    docs = dict(changes) if op == "ok" else {}
    docs[path] = dict(status=op, action=action, event=e["id"], he=he, code=code)
    if op == "edit" and action == "set_budget":
        goal = next(iter(changes.values()))
        docs[path]["goal"] = goal
        docs["context/budget_edit"] = dict(
            category=goal["category"],
            he=he,
            session=identity.session(db),
            expires=time.time() + 300,
        )
    if op == "ok" and action == "categorize":
        saved = changes["transactions/" + row["id"]]
        docs[path]["offer"] = {
            k: saved[k]
            for k in ("name", "category", "display_name", "merchant")
            if k in saved
        }

    if not db.commit_checked({**record["checks"], path: key(record)}, docs):
        return send(db, e, STALE)
    observe.emit(
        "finance.approval",
        approval={"ok": "approve", "edit": "edit", "no": "cancel"}[op],
        agent="finance",
    )
    return receipt(db, e, docs[path])


def receipt(db, e, record):
    from ...agent import goals

    he, code, op, action = (record[k] for k in ("he", "code", "status", "action"))
    if op == "no":
        return send(db, e, "בוטל" if he else "Cancelled")
    if op == "edit":
        if code:
            from .merchants import keyboard

            return send(
                db,
                e,
                "בחירת קטגוריה" if he else "Choose a category",
                keyboard(code, he, all_categories=True),
            )
        if action == "set_budget" and record.get("goal"):
            goal = record["goal"]
            cat = goal["category"]
            amount = ledger.money(goal["limit"])
            text = (
                f"הסכום שהוצע לקטגוריית {ledger.CATS[cat]} הוא {amount}. מה הסכום החודשי החדש?"
                if he
                else f"The proposed {cat} budget was {amount}. What monthly amount should I use?"
            )
            return send(db, e, text)
        return send(db, e, "Reply to the original preview · השיבו לתצוגה המקורית")
    if action == "categorize":
        goals(db)
        if mode(db) == "full":
            row = record["offer"]
            rule = {"category": row["category"]}
            if row.get("display_name"):
                rule["display_name"] = row["display_name"]
            label = ledger.CATS[row["category"]] if he else row["category"]
            return prepare(
                db,
                e,
                "remember",
                {"rules/" + key(row["name"]): rule},
                (
                    "נשמר. לזכור לרכישות הבאות?"
                    if he
                    else "Saved. Remember for future purchases?"
                )
                + f"\n{row['merchant']} → {label}",
                he=he,
            )
    return send(db, e, "נשמר" if he else "Saved")


def handle(db: Store, e: dict, q: str, original: str | None) -> bool:
    if db.owner != identity.OWNER or db.context is not None:
        return False
    if q.startswith("/fin "):
        if e.get("callback"):
            archive.acknowledge(e["callback"])
        elif db.cloud:
            send(db, e, STALE)
            return True
        if match := re.fullmatch(r"/fin (ok|edit|no) ([a-f0-9]{32})", q):
            decision(db, e, *match.groups())
        elif (match := re.fullmatch(r"/fin cat ([a-f0-9]{10}) ([a-z]+)", q)) and mode(
            db
        ) == "full":
            category(db, e, *match.groups())
        else:
            send(db, e, STALE)
        return True
    if mode(db) != "full":
        return False
    if original and original.startswith("ask-") and not q.endswith("/search"):
        category(db, e, original[4:], q)
        return True
    if (match := re.fullmatch(r"([a-f0-9]{10}) (.+)", q, re.S)) and not q.endswith(
        "/search"
    ):
        category(db, e, *match.groups())
        return True
    if not e.get("reply") and (
        re.match(r"^(?:it was |that was |זה היה |זו הייתה |זה המוסך)", q)
        or q in set(ledger.CATS) | set(ledger.CATS.values())
    ):
        current = identity.session(db)
        recent = [
            x
            for x in db.all("questions")
            if x.get("open")
            and x.get("session") == current
            and x.get("expires", 0) > time.time()
        ]
        if len(recent) == 1:
            category(db, e, recent[0]["id"][:10], q)
            return True
        if recent:
            send(
                db, e, "Please reply to the purchase · נא להשיב להודעת הרכישה /pending"
            )
            return True
    edit = {}
    if not e.get("reply") and re.fullmatch(
        r"(?:make it |change it to |במקום זה |ל[־-]?)?₪?\s*\d[\d,.]*\s*(?:ש[״\"]?ח|שקלים|ils)?",
        q,
    ):
        pending = db.get("context/budget_edit", {})
        if pending.get("expires", 0) > time.time() and pending.get(
            "session"
        ) == identity.session(db):
            edit = pending
    if edit or re.search(
        r"^/budget |^תקציב |\b(?:set|change|update|make|create)\b.*\bbudget\b|(?:קבע|עדכן|הגדר).*תקציב",
        q,
    ):
        he = edit.get("he", bool(re.search("[א-ת]", q)))
        q = re.sub(r"(?<!\w)ל[-־](?=₪?\d)", "", q)
        # Strip Hebrew articles only on complete known category labels.
        normalized = re.sub(
            r"(?<!\w)(?:ל|ה|לַ|לה)("
            + "|".join(map(re.escape, ledger.CATS.values()))
            + r")(?!\w)",
            r"\1",
            q,
        )
        cat = edit.get("category") or ledger.category(normalized)
        numbers = re.findall(r"\d[\d,.]*", q)
        if (
            cat == "unknown"
            or len(numbers) != 1
            or not re.fullmatch(
                r"(?:\d{1,8}|\d{1,3}(?:,\d{3}){1,2})(?:\.\d{1,2})?", numbers[0]
            )
            or "-" in q
        ):
            send(
                db,
                e,
                "איזו קטגוריה ומה הסכום החודשי בשקלים? למשל, תקציב דלק 400"
                if he
                else "Which category and monthly amount in ILS? For example, set a fuel budget of 400.",
            )
            return True
        amount = int(Decimal(numbers[0].replace(",", "")) * 100)
        if amount <= 0:
            send(
                db,
                e,
                "איזו קטגוריה ומה הסכום החודשי בשקלים? למשל, תקציב דלק 400"
                if he
                else "Which category and monthly amount in ILS? For example, set a fuel budget of 400.",
            )
            return True
        label = ledger.CATS[cat] if he else cat
        prepare(
            db,
            e,
            "set_budget",
            {"goals/" + cat: dict(category=cat, limit=amount)},
            ("תקציב חודשי" if he else "Monthly budget")
            + f" · {label} · {ledger.money(amount)}",
            he=he,
        )
        db.put("context/budget_edit", {})
        return True
    return False


def legacy_write(db: Store) -> bool:
    if db.owner != identity.OWNER or db.context is not None:
        return True
    try:
        return db.get("system/finance_agent", {}).get("mode", "legacy") in (
            "legacy",
            "reads",
        )
    except Exception:
        return False
