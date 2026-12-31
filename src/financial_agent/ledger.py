import calendar
import re
from collections import Counter, defaultdict
from datetime import date, timedelta

from . import observe
from .categories import classify
from .store import key, now

CATS = {
    "groceries": "מזון וקניות",
    "fuel": "דלק",
    "clothing": "ביגוד",
    "education": "חינוך",
    "housing": "דיור",
    "restaurants": "מסעדות",
    "subscriptions": "מנויים",
    "health": "בריאות",
    "transport": "תחבורה",
    "cash": "מזומן",
    "insurance": "ביטוח",
    "utilities": "חשבונות וארנונה",
    "telecom": "תקשורת",
    "travel": "תיירות וטיסות",
    "leisure": "פנאי וספורט",
    "home": "ציוד לבית",
    "electronics": "אלקטרוניקה",
    "shopping": "קניות ברשת",
    "fees": "עמלות",
    "other": "אחר",
    "unknown": "ללא סיווג",
}


def norm(s):
    return re.sub(r"[\W_]+", " ", s.casefold()).strip()


def category(s):
    for k, v in CATS.items():
        if re.search(r"\b(" + k + "|" + v + r")\b", s.lower()):
            return k
    for pattern, k in [
        ("פייסל|שופרסל|grocer|grocery|אוכל", "groceries"),
        ("kindergarten|גן ילדים", "education"),
        ("netflix|spotify", "subscriptions"),
        ("בנזין|gasoline", "fuel"),
    ]:
        if re.search(pattern, s.lower()):
            return k
    return classify(norm(s))


def month(d):
    return str(d)[:7]


def previous(d):
    p = d.replace(day=1) - timedelta(days=1)
    return p.replace(day=min(d.day, p.day))


def money(n: int, currency: str = "ILS") -> str:
    if currency != "ILS":
        return f"{n / 100:.2f} {currency}"
    return f"₪{n / 100:,.2f}"


def ingest(db, row, pool=None):
    path = "transactions/" + row["id"]
    if pool is None and db.get(path):
        return db.get(path)
    name = norm(row["merchant"])
    row["name"] = name
    rule = db.get("rules/" + key(name), {})
    if rule.get("display_name"):
        row["display_name"] = rule["display_name"]
    inferred = classify(name, norm(row.get("sector", "")))
    row["category"] = rule.get(
        "category", inferred if inferred != "unknown" else category(name)
    )
    row["state"] = "confirmed" if row.get("statement") else "provisional"
    candidates = []
    for old in active(db) if pool is None else pool:
        if (
            old["state"] != "provisional"
            or old["card_alias"] != row["card_alias"]
            or (old["source"] == row["source"] and not row.get("statement"))
            or row["source"] == "leumi"
        ):
            continue
        if (
            old["date"] != row["date"]
            or old["currency"] != row["currency"]
            or old["merchant"] == ""
            or old["name"] != name
        ):
            continue
        if old["amount"] not in (row["amount"], row.get("original")):
            continue
        if not row.get("statement") and abs(old["time"] - row["time"]) > 120:
            continue
        candidates.append(old)
    if len(candidates) == 1:
        old = candidates[0]
        if old["category"] != "unknown":
            row["category"] = old["category"]
        row["matched"] = old["id"]
        if not row.get("statement"):
            row["state"] = "duplicate"
    elif candidates:
        row["state"] = "review"
    if pool is None:
        db.put(path, row)
    elif len(candidates) == 1:
        pool.remove(candidates[0])
    return row


def active(db):
    rows = db.all("transactions")
    covered = {r.get("matched") for r in rows if r["state"] == "confirmed"}
    return [r for r in rows if r["id"] not in covered and r["state"] != "duplicate"]


def payment_plans(rows: list[dict]):
    """Join pre-upgrade evidence without changing statement IDs or billed amounts."""
    buckets = defaultdict(list)
    for r in rows:
        if r.get("plan"):
            buckets[
                (r.get("card_alias"), r["date"], r["name"], r.get("currency"))
            ].append(r)
    for items in buckets.values():
        if not any(r.get("installment_count") or r.get("original") for r in items):
            legacy = defaultdict(list)
            for r in items:
                legacy[r["plan"]].append(r)
            for group in legacy.values():
                yield group, False
            continue
        counts = {r["installment_count"] for r in items if r.get("installment_count")}
        originals = {r["original"] for r in items if r.get("original")}
        indices = [r["installment_index"] for r in items if r.get("installment_index")]
        months = [r["billing"][:7] for r in items if r.get("billing")]
        ambiguous = (
            len(counts) > 1
            or len(originals) > 1
            or len(indices) != len(set(indices))
            or len(months) != len(set(months))
        )
        if len(indices) < len(items) and len({r["plan"] for r in items}) > 1:
            amounts = [r["amount"] for r in items]
            ambiguous |= max(amounts) - min(amounts) > 1 or not originals
        yield items, ambiguous


def purchases(rows: list[dict]) -> tuple[list[dict], int]:
    """Project a single verified original per unambiguous plan."""
    output = [dict(row, billing=row["date"]) for row in rows if not row.get("plan")]
    omitted = 0
    for items, ambiguous in payment_plans(rows):
        amounts = {r["original"] for r in items if r.get("original", 0) > 0}
        if ambiguous or len(amounts) != 1:
            omitted += 1
            continue
        output.append(dict(items[0], billing=items[0]["date"], amount=amounts.pop()))
    return output, omitted


def summary(
    db,
    start,
    end,
    cat=None,
    *,
    dashboard=False,
    merchant_filter=None,
    purchase_basis=False,
    variance=False,
    exclude_plans=False,
):
    rows = active(db)

    if merchant_filter:
        rows = [r for r in rows if r["name"] == merchant_filter]
    if exclude_plans:
        rows = [r for r in rows if not r.get("plan")]
    omitted = 0
    if purchase_basis:
        rows, omitted = purchases(
            [r for r in rows if r["state"] != "review" and r["currency"] == "ILS"]
        )

    def select(a, b):
        return [
            r
            for r in rows
            if str(a) <= r["billing"] <= str(b)
            and r["state"] != "review"
            and r["currency"] == "ILS"
            and r.get("kind", "expense") == "expense"
            and (not cat or r["category"] == cat)
        ]

    period = select(start, end)
    observe.emit(
        "finance.summary",
        rows=len(period),
        unknown_rows=sum(r["category"] == "unknown" for r in period),
    )
    by_category = Counter()
    for row in period:
        by_category[row["category"]] += row["amount"]
    amounts = dict(by_category.most_common())
    total = sum(amounts.values())
    from . import history as recorder

    recorder.note(
        "ledger.summary",
        inputs={"start": str(start), "end": str(end)},
        output={"net_agorot": total, "rows": len(period), "by_category": amounts},
    )
    daily = [0] * ((end - start).days + 1) if dashboard else []
    vendors = Counter()
    by_day = Counter()
    frequency = Counter()
    unresolved = Counter()
    gross = Counter()
    labels = {}
    for r in period:
        k = r["name"]
        labels[k] = r["merchant"]
        vendors[k] += r["amount"]
        if dashboard:
            daily[(date.fromisoformat(r["billing"]) - start).days] += r["amount"]
        if r["amount"] > 0:
            by_day[r["billing"]] += r["amount"]
            frequency[k] += 1
            gross[r["category"]] += r["amount"]
        if r["category"] == "unknown":
            unresolved[k] += r["amount"]
    top = [
        dict(name=labels[k], amount=v, count=frequency[k])
        for k, v in vendors.most_common(None if dashboard else 5)
        if dashboard or v > 0
    ]
    prev = (
        select(
            previous(start),
            start - timedelta(days=1)
            if (end + timedelta(days=1)).day == 1
            else previous(end),
        )
        if start.day == 1 and month(start) == month(end)
        else select(
            start - (end - start) - timedelta(days=1), start - timedelta(days=1)
        )
    )
    differences = Counter(vendors)
    if variance:
        for r in prev:
            labels[r["name"]] = r["merchant"]
            differences[r["name"]] -= r["amount"]
    history = {}
    plan_rows = []
    for r in sorted(rows, key=lambda r: r["billing"]):
        if r["billing"] > str(end) or r["state"] == "review":
            continue
        if r["currency"] != "ILS":
            continue
        if r.get("plan") and not purchase_basis and (not cat or cat == r["category"]):
            plan_rows.append(r)
        if r.get("kind", "expense") == "expense":
            history.setdefault(r["name"], set()).add(r["billing"][:7])
    remaining = uncertain = 0
    for group, ambiguous in payment_plans(plan_rows):
        if ambiguous:
            uncertain += 1
        else:
            remaining += group[-1]["remaining"]
    in_range = [r for r in rows if str(start) <= r["billing"] <= str(end)]
    sources = {
        s["provider"]
        for s in db.all("statements")
        if s["period"] == month(end) and s.get("verified")
    }
    flags = sum(r["state"] == "review" or r["currency"] != "ILS" for r in in_range)
    flags += uncertain
    pending = sum(r["state"] == "provisional" for r in in_range)
    complete = (
        month(start) == month(end) and len(sources) == 2 and not flags and not pending
    )
    return dict(
        start=str(start),
        end=str(end),
        total=total,
        amounts=amounts,
        gross=dict(gross.most_common()),
        merchants=top,
        **({"trend": daily} if dashboard else {}),
        unresolved=[
            dict(name=labels[k], amount=v)
            for k, v in unresolved.most_common(4)
            if v > 0
        ],
        purchases=sum(frequency.values()),
        busiest=by_day.most_common(1)[0] if len(by_day) > 1 else None,
        refunds=sum(gross.values()) - total,
        category=cat,
        previous=sum(r["amount"] for r in prev) if prev else None,
        income=sum(
            -r["amount"]
            for r in in_range
            if r.get("kind") == "income" and r["currency"] == "ILS"
        ),
        pending=pending,
        flags=flags,
        complete=complete and not purchase_basis,
        **({"omitted": omitted, "purchase_basis": True} if purchase_basis else {}),
        **(
            {
                "differences": [
                    (labels[k], v)
                    for k, v in sorted(
                        differences.items(), key=lambda item: -abs(item[1])
                    )[:5]
                    if v
                ]
            }
            if variance and prev
            else {}
        ),
        count=len(period),
        remaining=remaining,
        **({"uncertain_plans": uncertain} if uncertain else {}),
        recurring=sorted(
            k
            for k, v in history.items()
            if len(v) >= 3 and any(r["name"] == k for r in period)
        ),
        forecast=round(total * calendar.monthrange(end.year, end.month)[1] / end.day)
        if complete and start.day == 1 and end == now().date() and end.day >= 7
        else None,
    )
