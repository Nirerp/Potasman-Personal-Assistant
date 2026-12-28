"""Resolve private follow-ups locally, without sending ledger context to chat."""

import re
import time
from datetime import timedelta

from . import runtime
from .ledger import CATS, category, money
from .store import Store, now


def remember(db: Store, kind: str, **fields) -> None:
    if db.get("context/settings", {}).get("enabled", True):
        db.put("context/last", dict(kind=kind, expires=time.time() + 86400, **fields))


def last(db: Store) -> dict:
    data = db.get("context/last", {})
    if (
        db.get("context/settings", {}).get("enabled", True)
        and data.get("expires", 0) > time.time()
    ):
        return data
    return {}


def resolve(db: Store, q: str) -> dict | None:
    if re.search(
        r"(?i)\b(what is|define|explain|definition|how to|tips for|how can i reduce)\b|מה זה|מהן|הסבר",
        q,
    ) and not re.search(r"\bmy\b|שלי|הוצאתי", q):
        return None
    ctx = last(db)
    cat = category(q)
    follow = ctx.get("kind") == "finance" and re.search(
        r"(?i)^(?:(?:what about|how about|and|ומה|מה לגבי) (?:last month|this month|החודש|חודש שעבר)|compare (?:that|it|to|with)|show (?:me )?(?:that|a graph|a chart)|graph it|plot (?:it|that)|make (?:that|it|a pdf of that)|turn (?:it|that)|last month|this month|השוו|השווה|תשווה|תראה לי גרף|תציג גרף|גרף|תרשים|לחודש|ובחודש|תכין מזה|שלח כ)",
        q,
    )
    if (
        ctx.get("kind") == "finance"
        and cat != "unknown"
        and re.match(r"^(?:and |what about|how about|ומה|מה לגבי)", q)
    ):
        follow = True
    if (
        re.search(
            r"(?i)shows|performances|concerts|weather|מופיע|הופעות|מזג אוויר|pdf about|על נושא",
            q,
        )
        and not runtime.finance(q)
        and cat == "unknown"
    ):
        follow = False
    if (
        not follow
        and not runtime.finance(q)
        and not re.search(
            r"(?i)my (?:fuel|grocery|clothing|expense) (?:bill|costs?)|כמה עלה לי|כמה הוצאנו|דוח חודשי",
            q,
        )
    ):
        return None
    if cat == "unknown":
        cat = ctx.get("category") if follow else None
    fields = {"category": cat}
    today = now().date()
    if re.search(r"\byesterday\b|אתמול", q):
        day = today - timedelta(days=1)
        return dict(fields, start=str(day), end=str(day))
    if re.search(r"\btoday\b|היום", q):
        return dict(fields, start=str(today), end=str(today))
    if re.search(r"\b(last|this) week\b|שבוע שעבר|השבוע", q):
        sunday = today - timedelta(days=(today.weekday() + 1) % 7)
        if re.search("last week|שבוע שעבר", q):
            return dict(
                fields,
                start=str(sunday - timedelta(days=7)),
                end=str(sunday - timedelta(days=1)),
            )
        return dict(fields, start=str(sunday), end=str(today))
    if re.search(
        r"\b(year|quarter|weeks|months|days)\b|שנת|שנים|רבעון|שבועות|חודשים|ימים", q
    ) and not re.search(r"20\d\d-\d\d-\d\d", q):
        return {"clarify": True}
    if follow and not re.search(
        r"last month|previous month|this month|today|החודש|חודש שעבר|חודש הקודם|היום|20\d\d-",
        q,
    ):
        fields.update(start=ctx["start"], end=ctx["end"])
    return fields


def respond(db: Store, e: dict, fields: dict) -> None:
    from .agent import deliver, report
    from .artifacts import ArtifactRequest, plot

    q = e["question"].lower()
    he = bool(re.search("[א-ת]", q))
    if fields.get("clarify"):
        deliver(
            db,
            e["id"],
            "מה טווח התאריכים? /report YYYY-MM-DD YYYY-MM-DD"
            if he
            else "Which dates? /report YYYY-MM-DD YYYY-MM-DD",
        )
        return
    try:
        s = report(db, dict(e, **fields, interactive=True))
    except ValueError:
        deliver(
            db,
            e["id"],
            "Check dates · יש לבדוק את התאריכים /report YYYY-MM-DD YYYY-MM-DD",
        )
        return
    if not s:
        return
    cat = s["category"]
    comparison = fields.get("variance", False) or bool(
        re.search(r"compare|versus|\bvs\b|השוו|תשוו|לעומת", q)
    )
    if re.search("graph|chart|plot|גרף|תרשים", q) and not runtime.finance(q):
        comparison = comparison or last(db).get("comparison", False)
    remember(
        db,
        "finance",
        category=cat,
        start=s["start"],
        end=s["end"],
        comparison=comparison,
        **{
            k: fields[k] for k in ("merchant_filter", "purchase_basis") if fields.get(k)
        },
    )
    if db.get("documents/" + e["id"]):
        return
    label = (
        (CATS[cat] if he else cat.title())
        if cat
        else ("הוצאות נטו" if he else "Net spending")
    )
    text = f"{label} · {money(s['total'])}\n{s['start']} – {s['end']}"
    if fields.get("merchant_filter"):
        text = fields["merchant_filter"] + " · " + text
    if s.get("purchase_basis"):
        text += (
            "\nלפי תאריך הקנייה · תכניות שלא נכללו "
            if he
            else "\nPurchase date · unverified plans excluded "
        ) + str(s["omitted"])
    if s.get("uncertain_plans"):
        text += (
            "\nתשלומים לא ודאיים לא נכללו ביתרה"
            if he
            else "\nAmbiguous plans excluded from remaining commitments"
        )
    if s["pending"]:
        text += ("\nעסקאות זמניות " if he else "\nProvisional transactions ") + str(
            s["pending"]
        )
    if not s["count"]:
        text += "\n" + ("אין תנועות תואמות" if he else "No matching transactions")
    if not s["complete"]:
        text += "\n" + ("נתונים חלקיים" if he else "Partial coverage")
    previous = s["previous"]
    if comparison:
        if previous is None:
            text += "\n" + (
                "אין נתונים להשוואה" if he else "No comparable prior entries"
            )
        else:
            text += (
                "\n"
                + ("תקופה קודמת" if he else "Prior period")
                + f" · {money(previous)}\n"
                + ("שינוי" if he else "Change")
                + " · "
                + money(s["total"] - previous)
            )
    elif not cat:
        gross = sum(s["gross"].values())
        for name, value in list(s["gross"].items())[:6]:
            text += (
                f"\n{CATS[name] if he else name} · {money(value)} · {value / gross:.1%}"
            )
        if gross:
            text += "\n" + ("לפני החזרים" if he else "Shares before refunds")
    if s["remaining"] and not cat:
        text += (
            "\n"
            + ("יתרת תשלומים" if he else "Remaining commitments")
            + " · "
            + money(s["remaining"])
        )
    for name, change in s.get("differences", []):
        text += f"\n{name} · {money(change)}"
    image = None
    if re.search("graph|chart|plot|גרף|תרשים", q):
        rows = [[CATS[k] if he else k, v / 100] for k, v in s["amounts"].items()]
        if (comparison or cat) and previous is not None:
            rows = [
                ["קודם" if he else "Prior", previous / 100],
                ["נוכחי" if he else "Current", s["total"] / 100],
            ]
        if rows:
            image = runtime.invoke(
                "data-visualization",
                runtime.render,
                plot,
                ArtifactRequest(label + " · ₪", rows=rows),
            )
    deliver(db, e["id"], text, image, ephemeral=True)
