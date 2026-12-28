"""Manual synthetic Finance intent pairs. Never query a ledger."""

import os
from pathlib import Path

from . import live

CASES = [
    ("How much did I spend filling up the tank this month?", "fuel", "current"),
    ("כמה שילמתי בחודש שעבר על גן ילדים?", "education", "previous"),
    ("What did eating out cost me last month?", "restaurants", "previous"),
    ("כמה הוצאתי על קניות בסופר החודש?", "groceries", "current"),
    ("How much did I spend on monthly streaming services?", "subscriptions", "current"),
    ("כמה הוצאתי בחודש שעבר על טיפול לרכב?", "transport", "previous"),
    ("What was my total spending last month?", "unknown", "previous"),
    ("כמה שילמתי על ביטוח החודש?", "insurance", "current"),
    ("How much did I spend on shirts last month?", "clothing", "previous"),
    ("מה היו הוצאות החשמל שלי החודש?", "utilities", "current"),
]


def pairs():
    for request, _, _ in CASES:
        yield "financial-analysis", "finance-intent", dict(request=request)


if __name__ == "__main__":
    if os.getenv("GOOGLE_CLOUD_PROJECT") != live.PROJECT:
        raise SystemExit("Verify project")
    live.RUN = "finance-8381c67-v1"
    live.PATH = Path("eval-results") / live.RUN
    live.pairs = pairs
    live.main()
