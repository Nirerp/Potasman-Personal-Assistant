"""Deterministic English and Hebrew routing before any model or history."""

import re
from dataclasses import dataclass

from .google_link import SCOPES


@dataclass(frozen=True)
class Service:
    label: str
    pattern: re.Pattern
    scopes: frozenset[str]
    actions: str


SERVICES = {
    "gmail": Service(
        "Gmail",
        re.compile(
            r"\b(?:g-?mail|e-?mails?|mail|inbox|mailbox|drafts?|unread)\b|מייל|אימייל|דוא[״\x22]?ל|דואר|טיוטה|ג[׳']?ימייל",
            re.I,
        ),
        frozenset(SCOPES["gmail"]),
        "Read, draft and send mail · קריאה, כתיבה ושליחה",
    ),
    "calendar": Service(
        "Google Calendar",
        re.compile(
            r"\b(?:find (?:me )?(?:some )?time (?:for|to)|(?:accept|decline) [^?]{0,45}invitation|calendar|agenda|meetings?|appointments?|schedule)\b|\b(?:am i (?:free|available|busy)|how (?:busy|booked) am i|my availability|my next (?:call|event)|do i have (?:time|anything (?:on|scheduled)))\b|מתי יש לי .*פנוי|קבע(?:י)? (?:לי )?(?:אימון|תור|אירוע)|(?:אשר|דחה) את ההזמנה|אני פנוי|אני זמינ|אני זמין|אני עסוק|מה מחכה לי (?:מחר|היום)|יומן|פגיש|תור שלי|לוח שנ|לו[״\x22]?ז|קלנדר",
            re.I,
        ),
        frozenset(SCOPES["calendar"]),
        "Read and edit events · צפייה ועריכה של אירועים",
    ),
}
LINK = re.compile(
    r"\b(?:connect|reconnect|link|sign ?in|authorize|enable)\b|תחבר|לחבר|חיבור|קשר את|להתחבר|כניסה ל",
    re.I,
)
STATUS = re.compile(
    r"\b(?:connected|linked|connections|access|services|integrations)\b|מחובר|שירותי|חיבורים|\b(?:ה|ל)?גישה\b",
    re.I,
)
REMOVE = re.compile(r"\b(?:disconnect|unlink|revoke)\b|נתק|ניתוק", re.I)
GOOGLE = re.compile(r"\bgoogle\b|גוגל", re.I)
OTHER = re.compile(r"google (drive|photos|docs|sheets)|דרייב|גוגל (דוקס|תמונות)", re.I)
PUBLIC = re.compile(
    r"^(?:how does (?:google )?(?:gmail|calendar) work|what is (?:google )?(?:gmail|calendar)|איך (?:עובד|פועל) (?:gmail|ג[׳']?ימייל|גוגל קלנדר))\??$",
    re.I,
)


def services(q: str) -> list[str]:
    return [k for k, v in SERVICES.items() if v.pattern.search(q)]


ACCOUNTS = re.compile(
    r"(?:which|what) accounts (?:are )?(?:linked|connected)|אילו חשבונות מחוברים|איזה חשבונות מחוברים",
    re.I,
)
EXTRA = re.compile(r"\b(?:my drive|google workspace|reply to)\b", re.I)


def private(q: str) -> bool:
    if services(q) or OTHER.search(q) or EXTRA.search(q) or ACCOUNTS.search(q):
        return True
    return bool(
        GOOGLE.search(q) and (LINK.search(q) or STATUS.search(q) or REMOVE.search(q))
    )
