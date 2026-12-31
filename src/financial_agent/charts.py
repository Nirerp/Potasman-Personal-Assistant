"""Native bidirectional typography. All source strings stay in reading order."""

import io
import re
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from . import observe
from .language import is_hebrew
from .ledger import CATS, money

INK = "#102F3A"
MUTED = "#506E79"
TEAL = "#086F66"
PALETTE = ["#0D8879", "#4868B4", "#BB663C", "#8059A8", "#327998", "#91823A"]
GREY = "#82939C"


@lru_cache(maxsize=40)
def font(size, bold):
    return ImageFont.truetype("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", size)


@observe.measured("chart.render", "CHART_RENDER_FAILED")
def chart(s):
    gross = s["gross"]
    charges = sum(gross.values())
    ranked = [
        (CATS[c], v, PALETTE[i % 6])
        for i, (c, v) in enumerate(gross.items())
        if c != "unknown"
    ]
    if len(ranked) > 6:
        ranked = ranked[:5] + [
            ("יתר הקטגוריות", sum(v for _, v, _ in ranked[5:]), PALETTE[5])
        ]
    if gross.get("unknown"):
        ranked.append(("דורש סיווג", gross["unknown"], GREY))
    vendors = s["merchants"]
    height = 505 + len(ranked) * 88 + (130 + len(vendors) * 70 if vendors else 0)
    img = Image.new("RGB", (1080, height), "#F2F6F6")
    draw = ImageDraw.Draw(img)

    def label(x, y, value, size, color=INK, bold=False, align="r", width=960):
        value = re.sub(r"[\x00-\x1f\u202a-\u202e\u2066-\u2069]", " ", str(value))
        face = font(size, bold)
        direction = "rtl" if is_hebrew(value) else "ltr"
        if draw.textlength(value, font=face, direction=direction) > width:
            while (
                value
                and draw.textlength(value + "…", font=face, direction=direction) > width
            ):
                value = value[:-1]
            value += "…"
        draw.text(
            (x, y),
            value,
            fill=color,
            font=face,
            anchor=align + "m",
            direction=direction,
        )

    draw.rectangle((0, 0, 1080, 251), fill=INK)
    label(1020, 54, "הוצאות נטו", 38, "#9DE8D8", True)
    label(60, 54, s["start"] + "  –  " + s["end"], 30, "#D6E8EA", align="l")
    total = money(s["total"])
    size = 78
    while size > 36 and draw.textlength(total, font=font(size, True)) > 575:
        size -= 2
    label(1020, 141, total, size, "white", True)
    label(1020, 216, f"{s['purchases']} חיובים", 30, "#D6E8EA")
    label(60, 143, "החזרים", 28, "#9DE8D8", align="l")
    label(60, 202, money(s["refunds"]), 36, "white", True, "l", 400)
    y = 284
    end = y + 145 + len(ranked) * 88
    draw.rounded_rectangle((26, y, 1054, end), radius=28, fill="white")
    label(1004, y + 50, "חלוקת החיובים", 40, INK, True)
    label(76, y + 50, "לפני החזרים", 28, MUTED, align="l")
    if not ranked:
        label(1004, y + 106, "אין חיובים בתקופה זו", 28, MUTED)
    peak = max((v for _, v, _ in ranked), default=1)
    for i, (name, v, color) in enumerate(ranked):
        cy = y + 127 + 88 * i
        label(1004, cy, name, 32, INK, True, width=325)
        label(76, cy, money(v), 31, INK, True, "l", 260)
        label(430, cy, f"{100 * v / charges:.1f}%", 29, MUTED)
        draw.rounded_rectangle((460, cy - 10, 656, cy + 10), 10, fill="#E6EEEF")
        length = max(4, round(196 * v / peak))
        draw.rounded_rectangle(
            (656 - length, cy - 10, 656, cy + 10), min(10, length // 2), fill=color
        )
    if vendors:
        y = end + 24
        end = y + 106 + len(vendors) * 70
        draw.rounded_rectangle((26, y, 1054, end), radius=28, fill="white")
        label(1004, y + 49, "בתי עסק מובילים", 38, INK, True)
        label(76, y + 49, "הוצאה נטו", 28, MUTED, align="l")
        for i, m in enumerate(vendors):
            cy = y + 120 + i * 70
            label(1004, cy, m["name"], 31, width=505)
            label(470, cy, "× " + str(m["count"]), 27, MUTED)
            label(76, cy, money(m["amount"]), 31, TEAL, True, "l", 305)
    label(
        1010, end + 40, "דוח מותאם" if s["complete"] else "דוח ראשוני", 26, MUTED, True
    )
    label(70, end + 40, "סכומים בשקלים", 26, MUTED, align="l")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
