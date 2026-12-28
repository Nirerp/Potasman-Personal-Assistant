"""Manual, one-time synthetic Vertex comparison. Never fetch mailbox content."""

import json
import os
import secrets
import sys
import time
from pathlib import Path

from financial_agent import allowance, runtime
from financial_agent.agents.gmail.schemas import GmailPlan
from financial_agent.store import Store, now
from financial_agent.workspace import Plan

from .datasets.gmail import FACTS

PROJECT = os.getenv("PROJECT_ID", "")
MODEL = "vertex_ai/gemini-3.5-flash-lite"
RUN = "gmail-c2f5004-v1"
LIMIT = 0.24
PATH = Path("eval-results") / RUN
TASKS = [
    ("gmail-search", "Which emails came from sender@example.org last week?"),
    ("gmail-search", "חפש הודעות שלא נקראו עם קובץ מצורף"),
    (
        "gmail-compose",
        "Draft an email to test@example.org titled Lunch asking if Friday works.",
    ),
    ("gmail-intent", "העבר את ההודעה שנבחרה לאשפה"),
    ("gmail-intent", "Open the second result"),
]


def reserve(total):
    if (
        total.get("calls", 0) > 380
        or total.get("usd", 0) + LIMIT > 3.95
        or RUN in total.get("evals", {})
    ):
        raise ValueError("Evaluation already reserved or allowance insufficient")
    personal = total.setdefault("members", {}).setdefault(
        "personal", {k: total.get(k, 0) for k in allowance.FIELDS}
    )
    for item in (total, personal):
        for key in allowance.FIELDS:
            item.setdefault(key, 0)
        item["calls"] += 20
        item["usd"] = round(item["usd"] + LIMIT, 8)
    total.setdefault("evals", {})[RUN] = LIMIT


def settle(total, cost):
    if total["evals"][RUN] != LIMIT or not 0 <= cost < LIMIT:
        raise ValueError("Invalid settlement")
    for item in (total, total["members"]["personal"]):
        item["usd"] = round(item["usd"] - LIMIT + cost, 8)
    total["evals"][RUN] = cost


def pairs():
    for i, (body, _, _) in enumerate(FACTS):
        yield (
            "google-summary",
            "gmail-summary",
            dict(task="summary", language="he" if i % 2 == 0 else "en", content=body),
        )
    for role, q in TASKS:
        yield (
            "google-action",
            role,
            dict(
                request=q,
                now="2026-12-20T12:00:00+02:00",
                selected="message",
                results=2,
                connected=["gmail"],
                schema=Plan.model_json_schema(),
            ),
        )


def main():
    if (
        sys.argv[1:] != ["--confirm-billed"]
        or os.getenv("CI")
        or os.getenv("FIRESTORE_EMULATOR_HOST")
        or not PROJECT
        or os.getenv("PROJECT_ID") != PROJECT
        or not os.getenv("BUCKET")
    ):
        raise SystemExit(
            "Manual only. Set PROJECT_ID and BUCKET in the trusted checkout."
        )
    if any(name not in runtime.SKILLS for a, b, _ in pairs() for name in (a, b)):
        raise SystemExit("Install both benchmark prompt versions before reserving")
    import litellm

    litellm.suppress_debug_info = True
    litellm.turn_off_message_logging = True
    jobs = []
    for i, (base, new, data) in enumerate(pairs()):
        order = [base, new]
        secrets.SystemRandom().shuffle(order)
        for label, role in zip("AB", order, strict=True):
            payload = dict(data)
            if role.startswith("gmail-") and "schema" in payload:
                payload["schema"] = GmailPlan.model_json_schema()
            if role.startswith("calendar-"):
                from financial_agent.agents.calendar.agent import CalendarPlan

                payload["schema"] = CalendarPlan.model_json_schema()
            instructions = runtime.SKILLS[role].instructions()
            synthetic_search = RUN.startswith("research-")
            if synthetic_search:
                if role.startswith("research-"):
                    instructions += (
                        "\n" + runtime.SKILLS["research-verify"].instructions()
                    )
                else:
                    instructions += " Use Google Search. Return up to three concise verified results in the question language. Use grounding citations without writing URLs."
                instructions += " This is an offline simulation. The supplied synthetic evidence replaces all search results. Use only these facts and reply in the question language. No tools."
            content = json.dumps(payload, ensure_ascii=False)
            if role in ("finance-intent", "financial-analysis"):
                from financial_agent.ledger import CATS

                instructions += " Allowed categories " + ",".join(CATS)
                content = payload["request"]
            messages = [
                dict(role="system", content=instructions),
                dict(role="user", content=content),
            ]
            # Global text at $0.30/M input, $2.50/M output including reasoning.
            # 16k UTF-8 bytes plus framing and up to 2048 output tokens < $0.012.
            if len(json.dumps(messages, ensure_ascii=False).encode()) > 16000:
                raise SystemExit("Prompt exceeds bound")
            jobs.append((str(i) + label, role, messages))
    if len(jobs) != 20 or now().date().isoformat() > "2026-12-31":
        raise SystemExit("Revalidate pricing and count before running")
    PATH.mkdir(parents=True, exist_ok=False, mode=0o700)
    db = Store()
    month = "usage/" + str(now().date())[:7]
    db.update_atomic(month, reserve)
    total = 0
    with (
        (PATH / "blind.jsonl").open("x") as answers,
        (PATH / "key.jsonl").open("x") as key,
    ):
        for case, role, messages in jobs:
            if month != "usage/" + str(now().date())[:7]:
                raise SystemExit("Month changed")
            start = time.monotonic()
            res = litellm.completion(
                model=MODEL,
                vertex_project=PROJECT,
                vertex_location="global",
                reasoning_effort="medium" if synthetic_search else "low",
                messages=messages,
                **(
                    {}
                    if synthetic_search
                    else {"response_format": {"type": "json_object"}}
                ),
                max_tokens=2048 if synthetic_search else 600,
                num_retries=0,
                timeout=30,
            )
            inp, out = res.usage.prompt_tokens, res.usage.completion_tokens
            cost = (inp * 0.30 + out * 2.5) / 1e6
            if not 0 <= cost <= LIMIT / 20:
                raise SystemExit("Pricing bound violated")
            total += cost
            print(
                json.dumps(
                    dict(case=case, answer=res.choices[0].message.content),
                    ensure_ascii=False,
                ),
                file=answers,
                flush=True,
            )
            print(
                json.dumps(
                    dict(
                        case=case,
                        role=role,
                        seconds=round(time.monotonic() - start, 3),
                        inputs=inp,
                        outputs=out,
                        usd=cost,
                    )
                ),
                file=key,
                flush=True,
            )
    db.update_atomic(month, lambda usage: settle(usage, total))
    print("20 attempts, estimated USD", round(total, 6), "Blind results:", PATH)


if __name__ == "__main__":
    main()
