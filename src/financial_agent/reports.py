import base64
import html

from . import observe
from .ledger import CATS, money


def describe(s, en=False):
    def t(he, eng):
        return eng if en else he

    lines = [
        s["start"] + " – " + s["end"],
        t("הוצאות נטו", "Net spending") + "  " + money(s["total"]),
    ]
    gross = sum(s["gross"].values())
    if gross:
        lines.append(
            t("חיוב ממוצע", "Mean purchase")
            + "  "
            + money(round(gross / s["purchases"]))
        )
    if s["refunds"]:
        lines.append(t("החזרים", "Refunds") + "  " + money(s["refunds"]))
    if s.get("busiest"):
        day, amount = s["busiest"]
        lines.append(
            t("יום החיובים הגבוה ביותר", "Highest charge day")
            + f" · {day} · {money(amount)}"
        )
    if gross and s["gross"].get("unknown"):
        share = 100 * (1 - s["gross"]["unknown"] / gross)
        lines.append(
            t("שיעור הסכום שסווג", "Share of charges categorized") + f" · {share:.1f}%"
        )
    if s["previous"] is not None:
        lines.append(
            t(
                "לעומת התקופה הקודמת, ייתכנו הבדלים בכיסוי",
                "Change vs prior period, coverage may differ",
            )
            + "  "
            + money(s["total"] - s["previous"])
        )
    if gross:
        lines += ["", t("מתוך החיובים לפני החזרים", "Purchases before refunds")]
        for c, v in s["gross"].items():
            lines.append(
                f"{c if en else CATS[c]}  ·  {money(v)}  ·  {100 * v / gross:.1f}%"
            )
    if s["merchants"]:
        lines += [
            "",
            t("בתי עסק מובילים לפי הוצאה נטו", "Top merchants by net spending"),
        ]
        for m in s["merchants"][:3]:
            lines.append(f"{m['name'][:60]} · {money(m['amount'])} · ×{m['count']}")
        frequent = max(s["merchants"], key=lambda m: m["count"])
        if frequent["count"] >= 3:
            lines.append(
                t(
                    "מספר חיובים חוזרים אצל אותו עסק",
                    "Multiple purchases at one merchant",
                )
                + f" · {frequent['name'][:50]} ×{frequent['count']}"
            )
    if not s["category"]:
        for name, a in [
            (t("הכנסות שנקלטו", "Recorded income"), s["income"]),
            (t("יתרת תשלומים", "Remaining installments"), s["remaining"]),
        ]:
            if a:
                lines.append(name + "  " + money(a))
    if s.get("recurring"):
        lines.append(
            t("הוצאות חוזרות אפשריות", "Possible recurring expenses")
            + " · "
            + ", ".join(s["recurring"][:5])
        )
    if s["forecast"] is not None:
        lines.append(t("תחזית", "Projected") + "  " + money(s["forecast"]))
    lines += [
        "",
        t("דוח מותאם לדפי חשבון", "Reconciled")
        if s["complete"]
        else t(
            "דוח ראשוני · עסקאות שנקלטו בלבד",
            "Preliminary · recorded transactions only",
        ),
    ]
    if s["pending"] or s["flags"]:
        lines.append(
            t(
                f"ממתינות לאישור {s['pending']} · לא נכללו ונדרשת בדיקה {s['flags']}",
                f"Pending {s['pending']} · Excluded for review {s['flags']}",
            )
        )
    return "\n".join(lines)


@observe.measured("pdf.render", "PDF_RENDER_FAILED")
def render(s):
    from weasyprint import HTML

    from .charts import chart

    image = chart(s)
    rows = "".join(
        "<div>" + html.escape(line) + "</div>"
        for line in describe(s).splitlines()
        if line
    )
    doc = f"""<html lang="he" dir="rtl"><meta charset="utf-8">
<style>@page{{size:A4;margin:14mm}}body{{margin:0;font:14px 'DejaVu Sans';color:#102f3a}}
img{{display:block;margin:auto;max-width:100%;max-height:266mm}}
section{{break-before:page}}h1{{color:#086f66}}div{{padding:7px 14px}}div:nth-child(even){{background:#f2f6f6}}</style>
<img src="data:image/png;base64,{base64.b64encode(image).decode()}">
<section><h1>פירוט ההוצאות</h1>{rows}</section></html>"""
    return image, HTML(string=doc).write_pdf()
