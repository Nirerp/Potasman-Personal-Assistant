"""Bounded public research and private, per-purchase clarification."""

import os
import re
import time

from ... import identity, intelligence, ledger, observe, runtime
from ...store import Store, key, now

REASONS = {
    "no_match": (
        "I searched Google but couldn't identify this business.",
        "חיפשתי בגוגל ולא הצלחתי לזהות את העסק.",
    ),
    "ambiguous": (
        "I searched Google but couldn't find a reliable match.",
        "חיפשתי בגוגל ולא מצאתי התאמה אמינה.",
    ),
    "privacy_blocked": (
        "I couldn't identify this locally. I kept the name private.",
        "לא זיהיתי את העסק. שמרתי על פרטיות השם ולא שלחתי אותו לחיפוש.",
    ),
    "provider_error": ("Search is unavailable right now.", "החיפוש לא זמין כרגע."),
    "budget_exhausted": ("I reached the search limit.", "הגעתי למגבלת החיפושים."),
    "identified": ("Google suggests", "לפי החיפוש בגוגל, ייתכן שמדובר בקטגוריה"),
}


def public(name: str, approved: bool = False) -> bool:
    if not re.fullmatch("[a-zא-ת ]{3,60}", name) or re.search(
        r"\b(?:bit|paybox|ignore|system|prompt|instructions|transfer|payment|send|ביט|העברה|תשלום|התעלם|שלח)\b",
        name,
    ):
        return False
    known = {
        "פייסל",
        "פייסל הגדול",
        "שופרסל",
        "רמי לוי",
        "yellow",
        "super pharm",
        "ikea",
        "decathlon",
        "wolt",
    }
    known.update(ledger.norm(x) for x in os.getenv("PUBLIC_MERCHANTS", "").split(","))
    return (
        approved
        or name in known
        or bool(
            re.fullmatch(
                r"(?:[a-zא-ת ]+ )?(?:supermarket|pharmacy|bakery|restaurant|סופרמרקט|מאפיית|מסעדת|מוסך|מרכול) [a-zא-ת ]{2,32} (?:ltd|inc|llc|בע מ|בעמ)",
                name,
            )
        )
    )


def lookup(db: Store, row: dict, *, approved: bool = False) -> dict:
    name = ledger.norm(row["merchant"])
    if not public(name, approved) or not identity.current(db):
        return {"status": "privacy_blocked"}
    clock = now()
    stamp = clock.timestamp()
    ref = key(db.owner, name)
    path = "merchant_cache/" + ref
    saved = db.get(path, {})
    if saved.get("until", 0) > stamp:
        return dict(saved, cached=True)
    state = runtime.current.get()
    if state and (
        state.merchant_attempts >= 3
        or state.models >= runtime.MODEL_LIMIT
        or state.tools >= runtime.TOOL_LIMIT - 1
    ):
        return dict(status="budget_exhausted")
    month = clock.strftime("%Y-%m")

    def reserve(data):
        # Serialize same-name and monthly reservations, including across month boundaries.
        active = {k: v for k, v in data.get("attempts", {}).items() if v > stamp}
        if ref in active:
            return "provider_error"
        count = data.get("count", 0) if data.get("month") == month else 0
        if count >= 10:
            return "budget_exhausted"
        active[ref] = stamp + 30 * 86400
        data.update(month=month, count=count + 1, attempts=active)
        return ""

    blocked = db.registry_root.update_atomic("system/merchant_limits", reserve)
    if blocked:
        return dict(status=blocked)
    if state:
        state.merchant_attempts += 1
    with observe.stage("finance.merchant", skill="merchant-research"):
        info = intelligence.ask(db, "merchant-research", name)
    category = info.get("category")
    if info.get("failure") in ("MODEL_BUDGET_EXHAUSTED", "TOOL_LIMIT"):
        status = "budget_exhausted"
    elif not info.get("searched"):
        status = "provider_error"
    elif not info.get("sources"):
        status = "no_match"
    elif (
        not isinstance(category, str)
        or category not in ledger.CATS
        or category == "unknown"
    ):
        status = "ambiguous"
    else:
        status = "identified"
    result = dict(status=status, until=stamp + 30 * 86400)
    if status == "identified":
        result["category"] = category
    db.put(path, result)
    return dict(result, attempted=True)


def describe(row: dict, info: dict, he: bool) -> str:
    observe.emit(
        "finance.merchant",
        agent="finance",
        skill="merchant-clarification",
        lookup=info["status"],
    )
    reason = REASONS[info["status"]][int(he)]
    if info.get("category"):
        reason += " · " + (ledger.CATS[info["category"]] if he else info["category"])
    if info.get("cached"):
        reason = ("בדיקה קודמת · " if he else "Earlier check · ") + reason
    amount = (
        ledger.money(row["amount"])
        if row["currency"] == "ILS"
        else f"{row['amount'] / 100:.2f} {row['currency']}"
    )
    merchant = " ".join(row["merchant"].split())[:100]
    return f"{merchant} · {amount} · {row['date']}\n{reason}"


def remember(db: Store, row: dict, info: dict) -> str:
    code = row["id"][:10]
    db.put(
        "questions/" + code,
        dict(
            id=row["id"],
            open=True,
            expires=time.time() + 900,
            session=identity.session(db),
            lookup=info["status"],
            suggestion=info.get("category"),
        ),
    )
    return code


def ask(db: Store, row: dict) -> None:
    from ...agent import deliver

    code = row["id"][:10]
    if (
        db.get("messages/" + key("ask-" + code), {}).get("sent")
        or db.get("questions/" + code, {}).get("open") is False
    ):
        return
    he = identity.preferences(db)["language"] == "he"
    info = lookup(db, row)
    remember(db, row, info)
    text = describe(row, info, he) + (
        "\nמה קנית שם? אפשר לענות כאן עם שם העסק והקטגוריה, למשל סופר או דלק."
        if he
        else "\nWhat was this purchase? Reply with the business and category, such as groceries or fuel."
    )
    deliver(
        db,
        "ask-" + code,
        text,
        proactive=True,
        buttons=keyboard(code, he, suggestion=info.get("category")),
    )


def batch(db: Store, rows: list[dict], ident: str, *, proactive=True) -> None:
    from ...agent import deliver

    rows = [
        r
        for r in rows
        if r["state"] not in ("duplicate", "review")
        and r.get("kind", "expense") == "expense"
        and r["category"] == "unknown"
    ]
    if not rows:
        return
    he = identity.preferences(db)["language"] == "he"
    lines = []
    seen = {}
    attempted = 0
    for row in rows:
        name = row["name"]
        if name not in seen:
            seen[name] = (
                lookup(db, row)
                if proactive
                and (attempted < 3 or not public(ledger.norm(row["merchant"])))
                else {"status": "budget_exhausted"}
            )
            attempted += int(seen[name].get("attempted", False))
        info = seen[name]
        code = row["id"][:10]
        if not db.get("questions/" + code):
            remember(db, row, info)
        if len(lines) < 5 and not any(r[0] == name for r in lines):
            lines.append(
                (
                    name,
                    code,
                    describe(row, info, he)
                    if proactive
                    else f"{row['merchant'][:80]} · {row['date']}",
                )
            )
    title = (
        (
            "מה קנית כאן? לסיווג שלחו קוד וקטגוריה, למשל "
            if he
            else "What were these purchases? Reply with a code and category, for example "
        )
        + lines[0][1]
        + (" דלק" if he else " fuel")
    )
    text = (
        title
        + "\n\n"
        + "\n\n".join(f"{code} · {line}" for _, code, line in lines)
        + f"\n/pending · {len(rows)}"
    )
    deliver(db, ident, text, proactive=proactive)


def keyboard(code: str, he: bool, *, all_categories=False, suggestion=None) -> list:
    cats = (
        list(ledger.CATS)[:-1]
        if all_categories
        else ["groceries", "fuel", "restaurants", "clothing", "education", "other"]
    )
    if suggestion in ledger.CATS and suggestion != "unknown":
        cats = [suggestion] + [k for k in cats if k != suggestion]
    buttons = [
        dict(
            text=ledger.CATS[k] if he else k.title(),
            callback_data=f"/fin cat {code} {k}",
        )
        for k in cats
    ]
    if not all_categories:
        buttons.append(
            dict(
                text="עוד קטגוריות" if he else "More",
                callback_data=f"/fin cat {code} more",
            )
        )
    buttons.append(
        dict(text="אחר כך" if he else "Later", callback_data=f"/fin cat {code} later")
    )
    return [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
