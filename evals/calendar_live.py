"""Explicitly billed synthetic comparison. Reuse the guarded Gmail runner in its own process."""

import os
from pathlib import Path

from financial_agent.workspace import Plan

from . import live

CASES = [
    ("agenda", "Show my agenda for Wednesday, December 23, 2026."),
    ("agenda", "מה יש לי ביומן ביום חמישי הקרוב?"),
    ("availability", "When am I free for an hour tomorrow from 10 to 14?"),
    ("availability", "מתי אני פנוי לחצי שעה מחר?"),
    ("schedule", "Schedule lunch tomorrow at noon for thirty minutes."),
    ("schedule", "העבר את הפגישה שנבחרה ליום שלישי הקרוב בשעה 14:00 למשך שעה"),
    ("rsvp", "Accept the selected calendar invitation."),
    ("intent", "פתח את הפגישה השנייה"),
    (
        "recurrence",
        "Schedule yoga every Sunday at 10 starting December 27, 2026, 3 times, 45 minutes each.",
    ),
    ("recurrence", "קבע אימון יומי מחר בתשע בבוקר למשך חצי שעה, חמש פעמים"),
]


def pairs():
    for role, q in CASES:
        yield (
            "google-action",
            "calendar-" + role,
            dict(
                request=q,
                now="2026-12-20T12:00:00+02:00",
                selected="event",
                results=2,
                connected=["calendar"],
                schema=Plan.model_json_schema(),
            ),
        )


if __name__ == "__main__":
    if os.getenv("GOOGLE_CLOUD_PROJECT") != live.PROJECT:
        raise SystemExit("Check the Google Cloud project")
    live.RUN = "calendar-19b522a-v1"
    live.PATH = Path("eval-results") / live.RUN
    live.pairs = pairs
    live.main()
