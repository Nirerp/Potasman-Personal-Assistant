"""Bilingual help is local and cannot invoke the actions it describes."""

import os
import re
from dataclasses import dataclass

from . import allowance
from .agents import research
from .identity import memory_enabled
from .runtime import SKILLS
from .store import Store, now


@dataclass(frozen=True)
class Capability:
    topic: str
    en: str
    he: str
    needs_ai: bool = False


CATALOG = {
    "financial-analysis": Capability(
        "spend|financ|budget|הוצאות|תקציב",
        "Compare spending and track budgets. Try “How much did I spend on fuel?”",
        "ניתוח הוצאות ותקציבים. למשל ״כמה הוצאתי על דלק?״",
    ),
    "spreadsheet-analysis": Capability(
        "excel|xlsx?|csv|spreadsheet|אקסל|גיליון",
        "Summarize Excel or CSV tables. Reply “please analyze this”, then ask for an average or chart.",
        "ניתוח טבלאות Excel או CSV. השיבו ״נתח את זה״ ואז בקשו ממוצע או גרף.",
    ),
    "data-interpretation": Capability(
        "excel|xlsx?|csv|spreadsheet|statement|file|אקסל|קובץ|גיליון",
        "Preview financial statements in Excel, CSV or text PDFs up to 10 MB. Reply to a file with /analyze.",
        "ניתוח דפי חשבון באקסל, CSV או PDF טקסטואלי עד 10 MB. אפשר להשיב לקובץ עם /analyze.",
    ),
    "data-visualization": Capability(
        "graph|chart|plot|גרף|גרפים|תרשים",
        "Make bar, line, scatter and donut charts. Try “Line chart” followed by labeled rows.",
        "יצירת גרפים מסוג קו, עמודות, פיזור וטבעת. שלחו ״גרף קווי״ ואחריו שורות נתונים.",
    ),
    "pdf-generation": Capability(
        "pdf|מסמכ|מסמך",
        "Create PDFs from your text and reports. Start with PDF and paste text below it.",
        "יצירת מסמכי PDF מטקסט ומדוחות. כתבו PDF והדביקו טקסט בשורות הבאות.",
    ),
    "document-archive": Capability(
        "archive|documents|ארכיון",
        "Retrieve or remove archived PDFs with /documents.",
        "איתור ומחיקת מסמכים מהארכיון בעזרת /documents.",
    ),
    "web-research": Capability(
        "weather|search|google|web|events|forecast|מזג|חיפוש|לחפש|הופעות",
        "Search Google for events and weather. Try “Weather in Kfar Saba today?”",
        "חיפוש בגוגל של הופעות ומזג אוויר. למשל ״מה מזג האוויר בכפר סבא היום?״",
        True,
    ),
    "import-confirmation": Capability(
        "save|import|ledger|ייבוא|לשמור",
        "Import a statement after you check the preview. Try “Save these transactions, Isracard March 2025”.",
        "ייבוא דפי חשבון אחרי אישור. למשל ״שמור את התנועות, ישראכרט מרץ 2025״.",
    ),
    "personal-memory": Capability(
        "remember|memory|זיכרון|לזכור",
        "Remember preferences. Inspect or clear them with /memory and /forget.",
        "שמירת העדפות. אפשר לעיין בהן או למחוק אותן עם /memory ו־/forget.",
    ),
    "conversation": Capability(
        "chat|conversation|לדבר|שיחה",
        "Chat in English or Hebrew, brainstorm and explain topics. Try “Explain solar energy”.",
        "שיחה בעברית ובאנגלית, חשיבה משותפת והסברים. למשל ״איך עובדת אנרגיית השמש?״",
        True,
    ),
}
ABILITY = r"^(?:(?:hey|hi|hello)[, !]+)?(?:can you|are you able to|do you support|do you have|האם (?:אתה|את)|אתה יכול|את יכולה|תוכל)\s+"


def specific(q: str) -> bool:
    return bool(
        re.match(ABILITY, q)
        and re.search(
            "weather|forecast|files|import|graph|charts?|excel|xlsx|spreadsheets?|pdf|emails?|bank|book flights|whatsapp|google|search|memory|budget|מזג|אקסל|בנק|מייל|גרף|גרפים|לחפש|תקציב",
            q,
        )
        and not re.search(
            r"\b(this|these|that|my expenses|it|in|today|tomorrow|for me|now|about)\b|הזה|את זה|עכשיו|היום|מחר|בשבילי|בכפר",
            q,
        )
        and len(q) < 110
    )


def help_text(db: Store, q: str, lang: str) -> str:
    en = lang == "en"
    if re.search(r"access.*bank|connect.*bank|bank login|להתחבר.*בנק|גישה.*בנק", q):
        return (
            "I can analyze exported statements. I have no direct bank login."
            if en
            else "אין לי גישה ישירה לבנק. אפשר לשלוח דף חשבון לניתוח."
        )
    from .google_link import allowed

    if allowed(db) and re.search("email|gmail|calendar|מייל|יומן", q):
        return "Use /google for Gmail and Calendar. Confirm every change. · לגישה לדואר וליומן, כל שינוי דורש אישור"
    if re.search("email|e-mail|send mail|whatsapp|מייל|דואר|וואטסאפ", q):
        return (
            "I can draft text here. I cannot send email or WhatsApp messages."
            if en
            else "אפשר לנסח הודעה כאן. אין לי אפשרות לשלוח מייל או וואטסאפ."
        )
    usage = db.registry_root.get("usage/" + str(now().date())[:7], {})
    ai = os.getenv("AI_ENABLED") == "1" and allowance.available(usage, False)
    lines = []
    for name, c in CATALOG.items():
        if name not in SKILLS or (specific(q) and not re.search(c.topic, q)):
            continue
        unavailable = c.needs_ai and (
            not ai
            or (
                name == "web-research"
                and not allowance.available(
                    usage, True, public=research.mode(db) != "legacy"
                )
            )
        )
        prefix = (
            ("Currently unavailable · " if en else "לא זמין כרגע · ")
            if unavailable
            else ""
        )
        if name == "personal-memory" and not memory_enabled(db):
            prefix = (
                "Memory off · /memory on · " if en else "הזיכרון כבוי · /memory on · "
            )
        lines.append("• " + prefix + (c.en if en else c.he))
    if not lines:
        return (
            "I don't have that capability listed. Try /help."
            if en
            else "היכולת הזו לא מופיעה ברשימה שלי. אפשר לנסות /help."
        )
    if len(lines) == 1:
        return lines[0][2:]
    intro = (
        "Hi! Here are a few things you can ask me."
        if en
        else "היי! הנה כמה דברים שאפשר לבקש ממני."
    )
    return intro + "\n\n" + "\n\n".join(lines)
