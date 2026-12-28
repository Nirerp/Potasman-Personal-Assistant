"""Bounded, local spreadsheet analysis. No expression evaluation or model calls."""

import re
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from . import archive, artifacts, file_context, observe, statements
from .store import Store


class Clarify(ValueError):
    """Safe user-facing prompt."""


@dataclass
class Sheet:
    title: str
    headers: list[str]
    rows: list[tuple[str, ...]]


@observe.measured("spreadsheet.parse", "SPREADSHEET_PARSE_FAILED")
def read(data: bytes, ext: str) -> list[Sheet] | None:
    names = []
    sheets = []
    total = 0
    if ext == "pdf":
        return None
    for i, table in enumerate(statements.tables(data, ext, names)):
        if i >= 12:
            raise Clarify("Please select up to 12 sheets · עד 12 גיליונות")
        values = []
        for line, raw in enumerate(table):
            total += len(raw)
            if line >= 10001 or len(raw) > 100 or total > 200000:
                raise Clarify("Please export a smaller table · יש לייצא טבלה קטנה יותר")
            cells = tuple(str(c).strip() if c is not None else "" for c in raw)
            if not any(cells):
                continue
            headings = {statements.heading(c) for c in cells}
            merchants = headings.intersection(statements.MERCHANTS)
            amounts = headings.intersection(
                (*statements.AMOUNTS, "חובה", "זכות", "debit", "credit")
            )
            dates = headings.intersection(statements.DATES)
            if (
                (merchants and (dates or amounts))
                or (dates and amounts)
                or headings.intersection(
                    {
                        "תאריך עסקה",
                        "תאריך חיוב",
                        "שם בית העסק",
                        "merchant",
                        "חיוב",
                        "debit",
                        "credit",
                    }
                )
            ):
                return None
            values.append(cells)
        if not values:
            continue
        width = max(len(r) for r in values)
        headers = list(values[0])
        headers.extend([""] * (width - len(headers)))
        rows = [row + ("",) * (width - len(row)) for row in values[1:]]
        sheets.append(Sheet(names[i], headers, rows))
    if not sheets:
        raise Clarify("No data rows · לא נמצאו נתונים")
    return sheets


def number(value: str) -> Decimal | None:
    if not value or not re.fullmatch(
        r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d{1,15})(?:\.\d{1,10})?", value
    ):
        return None
    try:
        return Decimal(value.replace(",", ""))
    except InvalidOperation:
        return None


def fmt(v: Decimal) -> str:
    return f"{v:,.4f}".rstrip("0").rstrip(".")


def choose(sheets: list[Sheet], q: str) -> Sheet:
    if len(sheets) == 1:
        return sheets[0]
    index = re.search(r"(?:sheet|גיליון)\s+(\d+)", q)
    if index and 1 <= int(index[1]) <= len(sheets):
        return sheets[int(index[1]) - 1]
    if index:
        raise Clarify("Unknown worksheet · גיליון לא קיים")
    found = [
        s
        for s in sheets
        if re.search(r"(?<!\w)" + re.escape(s.title.lower()) + r"(?!\w)", q)
    ]
    if len(found) == 1:
        return found[0]
    raise Clarify(
        "Which sheet? · איזה גיליון?\n"
        + "\n".join(
            f"{i}. {s.title} ({len(s.rows)} × {len(s.headers)})"
            for i, s in enumerate(sheets, 1)
        )
    )


def analyse(sheet: Sheet, q: str, he: bool) -> artifacts.ArtifactRequest:
    h, rows = sheet.headers, sheet.rows

    def tr(en, heb):
        return heb if he else en

    if (
        not rows
        or not all(h)
        or len({name.lower() for name in h}) != len(h)
        or any(len(v) > 80 for v in h)
    ):
        raise Clarify(
            tr(
                "Provide unique headers and at least one data row.",
                "נדרשות כותרות ייחודיות ושורת נתונים אחת לפחות.",
            )
        )

    def named(name):
        return bool(re.search(r"(?<!\w)" + re.escape(name.lower()) + r"(?!\w)", q))

    predicate = re.search(
        r"(?:where|filter|כאשר|סנן)\s+([^=<>]+?)\s*(>=|<=|=|>|<)\s*([^?]+)", q
    )
    if re.search(r"\b(filter|where)\b|סנן", q):
        if not predicate or predicate[1] not in [c.lower() for c in h]:
            raise Clarify("Try filter Region = North · לדוגמה סנן אזור = צפון")
        col = [c.lower() for c in h].index(predicate[1])

        def matches(value):
            a, b = number(value), number(predicate[3])
            if predicate[2] == "=":
                return value.lower() == predicate[3] or (a is not None and a == b)
            if a is None or b is None:
                return False
            return {">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}[predicate[2]]

        rows = [row for row in rows if matches(row[col])]
        if not rows:
            raise Clarify("No matching rows · אין שורות מתאימות")
    missing = sum(not v for row in rows for v in row)
    lines = [
        f"{len(rows)} "
        + tr("rows", "שורות")
        + f" · {len(h)} "
        + tr("columns", "עמודות"),
        tr("Missing cells", "תאים חסרים")
        + f" {missing} · "
        + tr("Repeated rows (included)", "כפילויות (נכללו)")
        + f" {len(rows) - len(set(rows))}",
        ", ".join(h)[:550],
    ]
    numeric = {}
    for j, name in enumerate(h):
        if re.search(r"(?i)\b(id|year|zip|phone|code|sku)\b|מספר|שנה|טלפון|קוד", name):
            continue
        values = [number(row[j]) for row in rows if row[j]]
        if values and None not in values:
            numeric[j] = values
    selected = [i for i in numeric if named(h[i])]
    col = re.search(r"(?:column|עמודה)\s+([a-z])\b", q)
    if col:
        selected = [ord(col[1]) - 97]
        if selected[0] not in numeric:
            raise Clarify("Choose a numeric column · בחרו עמודה מספרית")
    targeted = bool(
        re.search(
            r"average|mean|median|\bsum\b|highest|lowest|largest|top \d|quarter|compare|ממוצע|סכום|גבוה|רבעון|חציון",
            q,
        )
    )
    if targeted and len(selected or numeric) != 1:
        raise Clarify(
            "Which numeric column? · איזו עמודה מספרית? "
            + ", ".join(h[i] for i in numeric)
        )
    measures = selected or list(numeric)
    for i in measures[:6]:
        v = numeric[i]
        stats = [min(v), max(v), statistics.mean(v), statistics.median(v)]
        labels = tr(
            ["min", "max", "mean", "median"], ["מינימום", "מקסימום", "ממוצע", "חציון"]
        )
        if not re.search(r"(?i)%|rate|percent|temperature|אחוז|טמפרטורה", h[i]):
            labels.append(tr("sum", "סכום"))
            stats.append(sum(v))
        lines.append(
            h[i] + " · " + " · ".join(f"{k} {fmt(x)}" for k, x in zip(labels, stats))
        )
    categories = [
        j for j in range(len(h)) if j not in numeric and any(row[j] for row in rows)
    ]
    dims = [
        j
        for j in categories
        if named(h[j].rstrip("s")) or named(h[j]) or named(h[j] + "s")
    ]
    if re.search(r"group by|לפי", q) and len(dims) != 1:
        raise Clarify("Choose a grouping column · בחרו עמודת קיבוץ")
    dim = next(iter(dims or categories), None)
    idx = measures[0] if measures else None
    title = sheet.title + " · " + (h[idx] if idx is not None else tr("Count", "כמות"))
    if dim is not None:
        counts = Counter(row[dim] for row in rows if row[dim])
        lines.append(
            h[dim]
            + " · "
            + ", ".join(f"{k[:32]} × {v}" for k, v in counts.most_common(4))
        )
    monthly = bool(re.search(r"\bmonths?\b|חודש", q))
    quarters = re.search("quarter|רבעון", q)
    if monthly:
        dim = next(
            (
                j
                for j, x in enumerate(h)
                if re.search("date|month|תאריך|חודש", x.lower())
            ),
            None,
        )
        if dim is None:
            raise Clarify(
                "Please identify a month or date column · יש לציין עמודת חודש או תאריך"
            )
    if quarters:
        dim = next(
            (
                j
                for j, x in enumerate(h)
                if re.search("date|month|quarter|תאריך|חודש|רבעון", x.lower())
            ),
            None,
        )
        if dim is None:
            raise Clarify(
                "Provide a date or quarter column · יש לבחור עמודת תאריך או רבעון"
            )
    groups = defaultdict(list)
    for n, row in enumerate(rows, 1):
        label = row[dim] if dim is not None else str(n)
        if monthly and re.search("date|תאריך", h[dim].lower()):
            try:
                label = statements.day(label)[:7]
            except ValueError:
                raise Clarify("Invalid date · תאריך לא תקין") from None
        if quarters:
            if re.fullmatch("(?i)q[1-4]", label):
                label = label.upper()
            else:
                try:
                    iso = statements.day(label)
                    label = iso[:4] + " Q" + str((int(iso[5:7]) - 1) // 3 + 1)
                except ValueError:
                    raise Clarify(
                        "Use dates or Q1–Q4 · נדרשים תאריכים או רבעונים"
                    ) from None
            if re.search("first two|ראשונים", q) and label[-1] not in "12":
                continue
        if idx is not None and not row[idx]:
            continue
        groups[label or tr("Missing", "חסר")].append(
            number(row[idx]) if idx is not None else Decimal(1)
        )
    mean = re.search(
        "average|mean|ממוצע|rate|percent|%|אחוז|temperature",
        q + " " + (h[idx].lower() if idx is not None else ""),
    )
    median = bool(re.search("median|חציון", q))
    aggregate = statistics.median if median else statistics.mean if mean else sum
    pairs = [[k, aggregate(v)] for k, v in groups.items()]
    top = re.search(r"top (\d+)", q)
    if top or re.search("highest|largest|lowest|גבוה|נמוך", q):
        pairs.sort(key=lambda v: v[1], reverse=not re.search("lowest|נמוך", q))
        pairs = pairs[: min(int(top[1]), 24) if top else 1]
    if (
        (quarters or monthly)
        and not top
        and not re.search("highest|largest|lowest|גבוה|נמוך", q)
    ):
        pairs.sort()
    if quarters and len(pairs) < 2:
        raise Clarify("Missing quarter data · חסרים נתונים לרבעון")
    if dim is not None:
        lines.append(
            tr("Chart groups", "קבוצות בתרשים")
            + " · "
            + h[dim]
            + " · "
            + (
                tr("median", "חציון")
                if median
                else tr("mean", "ממוצע")
                if mean
                else tr("sum", "סכום")
                if idx is not None
                else tr("count", "ספירה")
            )
        )
    if targeted and pairs:
        lines.extend(f"{k[:60]} · {fmt(v)}" for k, v in pairs[:24])
    if len(pairs) > 24:
        lines.append(
            tr(
                "Chart shows the first 24 groups.",
                "התרשים מציג את 24 הקבוצות הראשונות.",
            )
        )
    series = [[k[:34], float(v)] for k, v in pairs[:24]]
    if not series:
        raise Clarify("No data for this selection · אין נתונים לבחירה זו")
    kind = artifacts.chart_type(q, series)
    return artifacts.ArtifactRequest(title, "\n".join(lines), series, kind)


def respond(db: Store, e: dict, sheets: list[Sheet]) -> None:
    from .agent import deliver

    q = e["question"].lower()
    previous = db.get("context/last", {})
    if (
        previous.get("file_id") != e["file_id"]
        or previous.get("expires", 0) <= time.time()
    ):
        previous = {}
    file_context.select(db, e)
    selected = previous.get("sheet")
    if (
        selected
        and not re.search(r"sheet|גיליון", q)
        and not any(s.title.lower() in q for s in sheets)
    ):
        q = f"sheet {selected} " + q
    if previous.get("clarify"):
        q = previous["clarify"] + " " + q
    try:
        sheet = choose(sheets, q)
    except Clarify:
        request_choice(db, e, q)
        raise
    if e.get("output") in ("pdf", "chart") and re.search(
        r"\b(that|it|this)\b|את זה|מזה", q
    ):
        q = previous.get("operation", "") + " " + q
    try:
        req = analyse(sheet, q, e.get("language") == "he")
    except Clarify as exc:
        if str(exc).startswith("Which numeric"):
            request_choice(db, e, q)
        raise
    ctx = db.get("context/last", {})
    if ctx.get("file_id") == e["file_id"]:
        db.put(
            "context/last", dict(ctx, sheet=sheets.index(sheet) + 1, operation=q[:250])
        )
    try:
        image = artifacts.plot(req)
    except ValueError:
        raise Clarify("Try a bar chart · נסו תרשים עמודות") from None
    if e.get("output") == "pdf":
        doc = archive.save(db, e["id"], req.title, artifacts.pdf(req, image))
        archive.send(db, e["id"], doc)
    else:
        deliver(db, e["id"], req.title + "\n" + req.body, image, ephemeral=True)


def request_choice(db: Store, e: dict, q: str) -> None:
    ctx = db.get("context/last", {})
    if ctx.get("file_id") == e["file_id"]:
        db.put("context/last", dict(ctx, clarify=q[:250]))
