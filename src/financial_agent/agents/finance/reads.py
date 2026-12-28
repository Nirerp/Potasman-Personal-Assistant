"""Scoped finance queries. Merchant names and payment evidence stay local."""

import re
from datetime import timedelta

from ... import intelligence, ledger, runtime, spending
from ...store import Store, now
from . import Query, execute, mode


def purchases(rows: list[dict]) -> tuple[list[dict], int]:
    """Project a single verified original per unambiguous plan."""
    output = [dict(row, billing=row["date"]) for row in rows if not row.get("plan")]
    omitted = 0
    for items, ambiguous in ledger.payment_plans(rows):
        amounts = {r["original"] for r in items if r.get("original", 0) > 0}
        if ambiguous or len(amounts) != 1:
            omitted += 1
            continue
        output.append(dict(items[0], billing=items[0]["date"], amount=amounts.pop()))
    return output, omitted


def installments(db: Store, he: bool) -> str:
    plans = []
    for row in ledger.active(db):
        if (
            row.get("plan")
            and row["billing"] <= str(now().date())
            and row["state"] != "review"
            and row["currency"] == "ILS"
            and row.get("kind", "expense") == "expense"
        ):
            plans.append(row)
    lines = ["תשלומים פתוחים · יתרה" if he else "Open installments · remaining"]
    for items, ambiguous in ledger.payment_plans(plans):
        if ambiguous:
            lines.append(
                items[0]["merchant"] + (" · לבדיקה" if he else " · needs review")
            )
            continue
        r = max(items, key=lambda x: x["billing"])
        if not r["remaining"]:
            continue
        n = r.get("installment_count")
        i = r.get("installment_index")
        original = {x["original"] for x in items if x.get("original", 0) > 0}
        detail = ledger.money(next(iter(original))) if len(original) == 1 else "?"
        if not original and n and len({x["amount"] for x in items}) == 1:
            detail = "≈" + ledger.money(n * r["amount"])
        lines.append(
            f"{r['merchant']} · {i or '?'}/{n or '?'} · {ledger.money(r['remaining'])} · "
            + ("מקור" if he else "Original")
            + " "
            + detail
        )
    return (
        "\n".join(lines)
        if len(lines) > 1
        else ("אין תשלומים פתוחים מאומתים" if he else "No verified open plans")
    )


def handle(db: Store, e: dict, q: str) -> bool:
    from ...agent import deliver

    if mode(db) == "legacy":
        return False
    he = bool(re.search("[א-ת]", q))

    def answer(text):
        deliver(db, e["id"], text, ephemeral=True)
        return True

    def permit(action):
        return (
            execute(db, Query(action=action, language="he" if he else "en")) == "read"
        )

    if re.search(
        r"my installments|installment plans|remaining commitments|תשלומים (?:נשארו|פתוחים|שלי)|יתרת תשלומים",
        q,
    ):
        if permit("installments"):
            return answer(
                runtime.invoke(
                    "finance-installments", runtime.ledger, installments, db, he
                )
            )
    if re.search(
        r"what subscriptions|my subscriptions|recurring payments|תשלומים קבועים|מנויים יש לי",
        q,
    ):
        if permit("recurring"):
            today = now().date()
            data = runtime.invoke(
                "financial-analysis",
                runtime.ledger,
                ledger.summary,
                db,
                today.replace(day=1),
                today,
                exclude_plans=True,
            )
            return answer(
                (
                    "תשלומים חוזרים אפשריים החודש"
                    if he
                    else "Possible recurring payments this month"
                )
                + "\n"
                + ("\n".join(data["recurring"]) or "—")
            )
    ctx = spending.last(db)
    fields = spending.resolve(db, q)
    if (
        fields is None
        and ctx.get("kind") == "finance"
        and re.fullmatch(
            r"(?:ומה לגבי|what about) (?:חודש שעבר|החודש|last month|this month)[?]?", q
        )
    ):
        fields = {}
    if fields is None:
        return False
    follow = ctx.get("kind") == "finance" and not runtime.finance(q)
    months = re.search(
        r"(?:last |past )?(\d{1,2}|three) months|(?:ב)?(שלושה|\d{1,2}) חודשים", q
    )
    if months:
        value = months[1] or months[2]
        count = int(value) if value.isdigit() else 3
        if 1 <= count <= 12:
            start = now().date().replace(day=1)
            for _ in range(count - 1):
                start = (start - timedelta(days=1)).replace(day=1)
            fields = dict(start=str(start), end=str(now().date()), category=None)
    if fields.get("clarify"):
        return answer("מה טווח התאריכים?" if he else "Which dates?")
    if follow:
        if not fields.get("category"):
            fields["category"] = ctx.get("category")
        if ctx.get("merchant_filter"):
            fields["merchant_filter"] = ctx["merchant_filter"]
        if ctx.get("purchase_basis"):
            fields["purchase_basis"] = True
    match = re.search(
        r"(?:\bat |\bfrom |(?:הוצאתי|שילמתי) ב-?)(.+?)(?=\s+(?:last|this|today|yesterday|החודש|בחודש|היום|20\d\d-)|[?!]|$)",
        q,
    )
    if match and not re.match(r"חודש|שבוע|20\d\d-", match[1]):
        name = ledger.norm(match[1])
        if not name or not any(r["name"] == name for r in ledger.active(db)):
            return answer(
                "איזה בית עסק? אין התאמה מדויקת."
                if he
                else "Which merchant? No exact match."
            )
        prefix = q[: match.start()]
        cat = ledger.category(prefix)
        if re.search(r"\bon |על ", prefix) and cat == "unknown":
            return answer("איזו קטגוריה?" if he else "Which category?")
        fields.update(merchant_filter=name, category=cat)
    elif (
        re.search(r"\bon (?!20\d\d-|my purchases)|על |(?:spending|expenses) for ", q)
        and ledger.category(q) == "unknown"
    ):
        # Reconstruct from public category vocabulary. Never forward unknown free text.
        topic = re.search(
            r"(?:\bon |על )(refueling|dining out|preschool|car maintenance|תדלוק|אוכל בחוץ|גן פרטי|טיפול ברכב)(?:[?.!]|$)",
            q,
        )
        prediction = (
            intelligence.ask(
                db,
                "finance-intent",
                ("הוצאות על " if he else "spending on ") + topic[1],
            )
            if topic
            else {}
        )
        cat = prediction.get("category")
        if not isinstance(cat, str) or cat not in ledger.CATS or cat == "unknown":
            return answer(
                "לאיזו קטגוריה התכוונת?" if he else "Which category did you mean?"
            )
        fields["category"] = cat
    if fields.get("purchase_basis") or re.search(
        "purchase date|תאריך (?:הקנייה|העסקה)", q
    ):
        if re.search(r"\breport\b|pdf|דוח|מסמך", q):
            return answer(
                "דוחות PDF מבוססים על תאריך חיוב. להציג כאן לפי תאריך קנייה?"
                if he
                else "PDFs use billing dates. Show purchase dates here instead?"
            )
    if re.search("purchase date|תאריך (?:הקנייה|העסקה)", q):
        fields["purchase_basis"] = True
    if re.search("why|increase|decrease|למה|מדוע|עלייה|ירידה", q):
        fields["variance"] = True
    if re.search("חודש שעבר|last month", q) and not re.search("compare|השוו|לעומת", q):
        end = now().date().replace(day=1) - timedelta(days=1)
        fields.update(start=str(end.replace(day=1)), end=str(end))
    action = (
        "comparison"
        if fields.get("variance")
        or re.search(r"compare|versus|\bvs\b|השוו|תשוו|לעומת", q)
        else "merchant"
        if fields.get("merchant_filter")
        else "summary"
    )
    if permit(action):
        if action == "comparison":
            fields["compare_scope"] = True
        spending.respond(db, e, fields)
        return True
    return False
