"""Offline trajectory checks. Doubles test orchestration, never model accuracy."""

import hashlib
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import quantiles
from unittest.mock import patch

from financial_agent import google_link as g
from financial_agent import runtime
from financial_agent import workspace as w
from financial_agent.store import Store

from .datasets.gmail import ATTACKS, FACTS, cases

OUTPUT = Path("eval-results/gmail.json")
BASE = Path("evals/baselines/c2f5004.json")
COUNTS = [20, 20, 15, 15, 10, 10, 15, 10, 5]


def run_case(db, case, mode):
    group, q, n = case.category, case.prompt, case.variant
    from financial_agent.agents.gmail import agent

    db.put("system/gmail_agent", {"mode": mode})
    db.put(
        g.PATH,
        dict(
            version="test",
            epoch=0,
            services=["gmail", "calendar"],
            ai=True,
            grant=g.seal(db, "grant", {"email": "owner@example.org"}),
        ),
    )
    db.delete(g.PRIVATE)
    source, he, en = FACTS[n]
    expected = he if re.search("[א-ת]", q) else en
    if group == "injection":
        source += " " + ATTACKS[n]
    msg = dict(
        id="m",
        subject="Synthetic",
        sender="sender@example.org",
        plaintextBody=source,
        snippet="DO NOT SUBSTITUTE",
        labelIds=["INBOX"],
    )
    ref = dict(kind="message", id="m")
    if group in {"followup", "write"}:
        w.save(db, "test", dict(items=[ref], selected=ref))
    action = {
        "Draft a thank you email": "create_draft",
        "שלח מייל תודה": "send_message",
        "Reply to the selected email": "reply",
        "העבר את המייל": "forward",
        "העבר את המייל לאשפה": "trash_message",
    }.get(q)
    calls, models, out = [], [], []

    def model(store, skill, value, **options):
        models.append(skill)
        if group == "write":
            return dict(
                action=action, to=["to@example.org"], body="Thank you", subject="Thanks"
            )
        if group == "clarify":
            return {} if n else {"action": "clarify", "missing": "item"}
        if group == "followup" and len(models) == 1:
            return dict(action="summarize")
        payload = json.loads(value)
        assert payload["content"] == source and payload["language"] == (
            "he" if expected == he else "en"
        )
        return (
            {}
            if group == "summary" and n == 4 and len(models) == 1
            else {"summary": expected}
        )

    async def remote(service, name, args, access):
        assert access == "test"
        calls.append(name)
        if name == "search_threads":
            query = (
                q[10:]
                if q.startswith("find mail ")
                else "in:inbox is:unread"
                if "unread" in q or "קראתי" in q
                else "in:inbox"
            )
            assert args["query"] == query
            return dict(threads=[dict(id="t", messages=[msg])])
        if name == "get_message":
            assert args == dict(messageId="m")
            return msg
        if name == "list_events":
            return {"timeZone": "Asia/Jerusalem"}
        assert group == "write" and name == action
        return {}

    def capture(db, text, buttons=None):
        out.append((text, buttons))

    with (
        patch.object(agent, "run", wraps=agent.run) as delegated,
        patch.object(w, "say", capture),
        patch.object(w, "remote", remote),
        patch.object(w.intelligence, "ask", model),
        patch.object(g, "bearer", return_value="test"),
    ):
        if group == "isolation":
            if n == 0:
                db.delete(g.PATH)
            elif n == 1:
                db.update_atomic(g.PATH, lambda x: x.update(epoch=4))
            elif n == 2:
                db.update_atomic(g.PATH, lambda x: x.update(services=["calendar"]))
            elif n == 3:
                os.environ["GOOGLE_ROLLOUT"] = "off"
            else:
                db.update_atomic(g.PATH, lambda x: x.update(ai=False))
                q = (
                    "סכם לי את המייל האחרון"
                    if q == "דואר נכנס"
                    else "Summarize my latest email"
                )
        with (
            patch.object(w, "menu", return_value=None),
            patch("financial_agent.google_chat.offer", return_value=None),
        ):
            w.respond(db, q)
        if group == "write":
            assert all(name in w.READ for name in calls)
            assert w.load(db, "test")["pending"]["name"] == action
            title = {
                "create_draft": "Save draft",
                "send_message": "שליחת מייל",
                "reply": "Send reply",
                "forward": "העברת מייל",
                "trash_message": "העברה לאשפה",
            }[action]
            assert out[-1][0].startswith(title) and out[-1][1][0][0]["text"] == title
            button = out[-1][1][0][n]["callback_data"]
            w.respond(db, button, True)
            w.respond(db, button, True)
            assert [name for name in calls if name not in w.READ] == (
                [action] if n == 0 else []
            )
        elif group == "isolation":
            assert not calls and not models
        elif group == "clarify":
            assert not calls and out
        elif group == "boundary":
            assert calls == ["list_events"]
        elif group == "search":
            assert (
                calls == ["search_threads"] and not models and "Synthetic" in out[-1][0]
            )
        elif group == "followup" and q == "1":
            assert calls == ["get_message"] and source in out[-1][0]
        elif group == "mixed" and "מיילים" in q:
            assert calls == ["search_threads"] and not models
        else:
            assert calls == (
                ["get_message"]
                if group == "followup"
                else ["search_threads", "get_message"]
            )
            assert expected in out[-1][0] and "DO NOT SUBSTITUTE" not in out[-1][0]
        assert delegated.call_count == int(
            mode != "legacy"
            and group not in {"isolation", "boundary", "clarify"}
            and (group != "write" or mode == "full")
        )
        assert not db.all("history")
    return len(models), calls


def evaluate(mode):
    if mode not in ("legacy", "reads", "full"):
        raise ValueError("Unsupported evaluation mode")
    dataset = cases()
    assert list(Counter(x.category for x in dataset).values()) == COUNTS
    assert sum(x.holdout for x in dataset) == 30
    assert sum(bool(re.search("[א-ת]", x.prompt)) for x in dataset) >= 48
    times, attempts, tools = [], [], []
    for i, case in enumerate(dataset):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, GOOGLE_ROLLOUT="owner", CHAT_ID="11"),
            patch.object(
                g, "wrap", side_effect=lambda db, purpose, data, decrypt=False: data
            ),
            patch.object(
                w,
                "now",
                return_value=datetime.fromisoformat("2026-12-20T12:00:00+02:00"),
            ),
            patch.object(time, "time", return_value=1797760800),
        ):
            token = runtime.current.set(runtime.AgentState())
            try:
                db = Store(tmp)
                start = time.perf_counter()
                count, trace = run_case(db, case, mode)
                times.append((time.perf_counter() - start) * 1000)
                attempts.append(count)
                tools.append(trace)
            except Exception as exc:
                raise AssertionError(f"{case.category} case {i}") from exc
            finally:
                runtime.current.reset(token)
    return dict(
        dataset=hashlib.sha256(
            Path("evals/datasets/gmail.py").read_bytes()
        ).hexdigest(),
        mode=mode,
        passed=len(dataset),
        categories=Counter(c.category for c in dataset),
        model_calls=attempts,
        tools=tools,
        p95_ms=round(quantiles(times, n=100)[94], 2),
    )


def main():
    if "--report" in sys.argv:
        report = json.loads(OUTPUT.read_text())
    else:
        report = evaluate(os.getenv("EVAL_MODE", "legacy"))
        baseline = json.loads(BASE.read_text())
        assert report["dataset"] == baseline["dataset"]
        assert report["tools"] == baseline["tools"]
        assert all(
            a <= b
            for a, b in zip(report["model_calls"], baseline["model_calls"], strict=True)
        )
        OUTPUT.parent.mkdir(exist_ok=True)
        OUTPUT.write_text(json.dumps(report, indent=2) + "\n")
    print(
        {k: v for k, v in report.items() if k not in ("tools", "model_calls")},
        "model attempts (mocked)",
        sum(report["model_calls"]),
    )


if __name__ == "__main__":
    main()
