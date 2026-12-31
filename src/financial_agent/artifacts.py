"""Local rendering only. Untrusted data is never treated as code or markup."""

import base64
import html
import io
import json
import re
import time
from dataclasses import dataclass
from typing import Literal

from . import dialogue, intelligence, observe, runtime, spending
from .charts import INK, PALETTE
from .identity import memory_enabled
from .language import is_hebrew
from .store import Store, now


@dataclass
class ArtifactRequest:
    title: str
    body: str = ""
    rows: list[list] | None = None
    kind: Literal["line", "bar", "grouped", "stacked", "scatter", "donut"] = "bar"
    dark: bool = False


def parse_rows(text: str) -> list[list]:
    rows = []
    for line in re.split(r"[;\n]|,(?=\s*[^\d\s-])", text.strip()):
        if not line.strip():
            continue
        if len(line) > 160:
            raise ValueError("long row")
        line = re.sub(r"[ \t]+", " ", line.strip())
        match = re.fullmatch(
            r"\s*([^:,\t]{1,40}?)\s*[:,\t ]\s*(-?\d{1,9}(?:\.\d{1,4})?(?:\s*[, \t]\s*-?\d{1,9}(?:\.\d{1,4})?){0,3})\s*",
            line,
        )
        if not match:
            raise ValueError("row")
        label = match[1].strip()
        if not label or len(rows) >= 24 or any(row[0] == label for row in rows):
            raise ValueError("label")
        row = [label, *map(float, re.split(r"[\s,]+", match[2]))]
        if rows and len(rows[0]) != len(row):
            raise ValueError("columns")
        rows.append(row)
    if len(rows) < 2:
        raise ValueError("missing data")
    return rows


def chart_type(q: str, rows: list) -> str:
    for kind, pattern in (
        ("donut", r"\b(?:pies?|donuts?)\b|עוגה"),
        ("scatter", "scatter|פיזור"),
        ("stacked", "stacked|מוערם"),
        ("grouped", "grouped|מקובץ"),
        ("line", r"\bline\b|trend|קווי|מגמה"),
        ("bar", r"\bbar\b|עמודות"),
    ):
        if re.search(pattern, q, re.I):
            return kind
    if len(rows[0]) > 2:
        return "grouped"
    return "line" if re.match(r"(?i)\d{4}|jan|sun|ינואר|ראשון", rows[0][0]) else "bar"


@observe.measured("chart.render", "CHART_RENDER_FAILED")
def plot(req: ArtifactRequest) -> bytes:

    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    rows = req.rows or []
    labels = [r[0] for r in rows]
    series = list(zip(*(r[1:] for r in rows), strict=True))
    n = len(labels)
    kind = req.kind
    if (
        not series
        or (kind in ("donut", "bar") and len(series) > 1)
        or (kind == "scatter" and len(series) > 2)
    ):
        raise ValueError("incompatible chart")
    bg, fg = ("#122733", "#F3FAF9") if req.dark else ("#F7FAFA", INK)
    fig = Figure(
        figsize=(10, max(5, 2 + n * 0.38) if kind == "bar" else 6),
        dpi=135,
        layout="constrained",
        facecolor=bg,
    )
    canvas = FigureCanvasAgg(fig)
    ax = fig.subplots()
    ax.set_facecolor(bg)
    ax.set_title(req.title[:55], color=fg, pad=22, fontsize=17, weight="bold")
    ax.tick_params(colors=fg, length=0, pad=8)
    ax.spines[:].set_visible(False)
    ax.set_axisbelow(True)
    ax.grid(axis="x" if kind == "bar" else "y", color=fg, alpha=0.12)
    x = range(n)
    if kind == "donut":
        if min(series[0]) < 0 or sum(series[0]) <= 0 or n > 7:
            raise ValueError("parts")
        ax.pie(
            series[0],
            labels=labels,
            colors=PALETTE,
            autopct="%.1f%%",
            pctdistance=0.79,
            wedgeprops=dict(width=0.4),
            textprops=dict(color=fg),
        )
    elif kind == "bar":
        bars = ax.barh(list(x), series[0], color=PALETTE[0], height=0.56)
        ax.bar_label(bars, fmt="{:,.2f}", padding=5, color=fg)
        ax.set_yticks(list(x), labels)
        ax.margins(x=0.17)
        ax.invert_yaxis()
    elif kind == "scatter":
        ax.scatter(
            series[0] if len(series) == 2 else list(x),
            series[-1],
            color=PALETTE[1],
            s=75,
        )
        for i, label in enumerate(labels):
            ax.annotate(
                label,
                (series[0][i] if len(series) == 2 else i, series[-1][i]),
                xytext=(4, 5),
                textcoords="offset points",
                color=fg,
            )
        ax.margins(0.2)
    else:
        bottom = [0.0] * n
        for i, values in enumerate(series):
            style = dict(color=PALETTE[i], label=str(i + 1))
            if kind == "line":
                ax.plot(list(x), values, "o-", linewidth=2.5, **style)
            elif kind == "stacked":
                if min(values) < 0:
                    raise ValueError("negative stack")
                ax.bar(list(x), values, bottom=bottom, **style)
                bottom = [a + b for a, b in zip(bottom, values)]
            else:
                width = 0.75 / len(series)
                ax.bar(
                    [j + (i - (len(series) - 1) / 2) * width for j in x],
                    values,
                    width=width,
                    **style,
                )
        ax.set_xticks(
            list(x), labels, rotation=45 if n > 6 or max(map(len, labels)) > 9 else 0
        )
        if len(series) > 1:
            ax.legend(frameon=False, labelcolor=fg, ncols=len(series))
    buf = io.BytesIO()
    canvas.print_png(buf)
    return buf.getvalue()


@observe.measured("pdf.render", "PDF_RENDER_FAILED")
def pdf(req: ArtifactRequest, image: bytes | None = None) -> bytes:
    from weasyprint import HTML

    def direction(value: str) -> str:
        return "rtl" if is_hebrew(value) else "ltr"

    esc = html.escape
    doc = """<meta charset=utf-8><style>
    @page {size:A4;margin:20mm;@bottom-center{content: counter(page);color:#506E79}}
    body{font:12pt/1.6 "DejaVu Sans";color:#102F3A;overflow-wrap:anywhere}
    h1{font-size:22pt;border-bottom:3px solid #086F66;padding-bottom:12pt}
    p{white-space:pre-wrap}img,table{width:100%}table{border-collapse:collapse}
    td{padding:6pt;border-bottom:1px solid #ccdddd}tr:nth-child(odd){background:#edf6f5}
    </style>"""
    doc += f'<small>{now().date()}</small><h1 dir="{direction(req.title)}">{esc(req.title)}</h1>'
    doc += "".join(
        f'<p dir="{direction(s)}">{esc(s)}</p>' for s in req.body.split("\n\n")
    )
    if image:
        doc += (
            '<img src="data:image/png;base64,' + base64.b64encode(image).decode() + '">'
        )
    if req.rows:
        doc += (
            "<table>"
            + "".join(
                "<tr>"
                + "".join(
                    f'<td dir="{direction(str(cell))}">{esc(str(cell))}</td>'
                    for cell in row
                )
                + "</tr>"
                for row in req.rows
            )
            + "</table>"
        )
    return HTML(string=doc).write_pdf()


def build(db: Store, q: str) -> tuple[ArtifactRequest, bytes | None, bytes | None]:
    """The first line is the request. Everything after it stays local."""
    head, _, body = q.strip().partition("\n")
    wants_pdf = bool(re.search("pdf|מסמך", head, re.I))
    graph = bool(re.search("chart|graph|plot|גרף|תרשים", head, re.I))
    enabled = memory_enabled(db)
    he = is_hebrew(head)
    title = "נתונים" if he else "Data"
    previous = (
        db.get("context/series", {})
        if not body and enabled and spending.last(db).get("kind") == "series"
        else {}
    )
    if body and graph:
        rows = runtime.invoke("data-interpretation", runtime.parse, parse_rows, body)
    elif (
        not body
        and previous.get("expires", 0) > time.time()
        and re.search(
            r"(?i)\b(this|that|it|change|these|same)\b|אותו|הזה|את זה|שנה", head
        )
    ):
        rows = json.loads(previous["rows"])
        if not graph:
            head += " " + previous["kind"]
    elif graph:
        _, sep, data = head.partition(":")
        if not sep:
            raise ValueError("provide rows")
        rows = runtime.invoke("data-interpretation", runtime.parse, parse_rows, data)
    else:
        rows = None
    img = None
    if rows:
        dark = enabled and any(
            re.search("dark charts|תרשימים כהים", m["text"], re.I)
            for m in db.all("memories")
        )
        req = ArtifactRequest(title, rows=rows, kind=chart_type(head, rows), dark=dark)
        img = runtime.invoke("data-visualization", runtime.render, plot, req)
        if enabled:
            db.put(
                "context/series",
                dict(rows=json.dumps(rows), kind=req.kind, expires=time.time() + 86400),
            )
            spending.remember(db, "series")
    elif body:
        req = ArtifactRequest(head[:80], body)
    elif (
        wants_pdf
        and dialogue.eligible(head)
        and ":" not in head
        and not re.search(r"\d", head)
    ):
        if re.search(r"(?i)\b(that|this|it|those)\b|את זה", head):
            turns = dialogue.recent(db) if enabled else []
            if (
                not turns
                or not spending.last(db).get("answer")
                or spending.last(db).get("kind") != "conversation"
            ):
                raise ValueError("missing content")
            req = ArtifactRequest(turns[-1]["q"], spending.last(db)["answer"])
        else:
            result = intelligence.ask(db, "pdf-generation", intelligence.safe(head))
            if not all(
                isinstance(result.get(k), str) and result[k].strip()
                for k in ("title", "body")
            ):
                raise ValueError("missing content")
            req = ArtifactRequest(result["title"][:100], result["body"][:8000])
    else:
        raise ValueError("missing content")
    data = (
        runtime.invoke("pdf-generation", runtime.render, pdf, req, img)
        if wants_pdf
        else None
    )
    return req, img, data


def requested(q: str) -> bool:
    if (
        re.match(r"(?i)^(what (?:is|are)|how do|explain|מה זה|איך|הסבר)", q)
        and "\n" not in q
    ):
        return False
    return bool(
        re.search(
            r"(?i)\b(pdf|charts?|graph|plot)\b|גרף|תרשים|מסמך",
            q.splitlines()[0] if q else "",
        )
    )


def respond(db: Store, event: dict) -> None:
    from . import agent, archive

    rid = event["id"]
    prior = db.get("documents/" + rid)
    if prior:
        archive.send(db, rid, prior)
        return
    try:
        req, image, data = build(db, event["question"])
    except (ValueError, ArithmeticError):
        agent.deliver(
            db,
            rid,
            "Send a topic for a PDF or labeled rows for a chart · נא לשלוח נושא למסמך או נתונים לתרשים\nChart\nA: 12\nB: 15",
            ephemeral=True,
        )
        return
    if data:
        doc = runtime.invoke(
            "document-archive", runtime.archive, archive.save, db, rid, req.title, data
        )
        archive.send(db, rid, doc)
    if image:
        agent.deliver(db, rid, req.title, image, ephemeral=True)
