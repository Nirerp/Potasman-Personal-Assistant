"""Frozen observable finance checks. No credentials, model calls or network."""

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import ZoneInfo

from financial_agent import agent, ledger, runtime, spending
from financial_agent.store import Store, key

REF = Path("evals/baselines/finance-8381c67.json")
OUT = Path("eval-results/finance.json")
NOW = datetime(2026, 12, 21, 12, tzinfo=ZoneInfo("Asia/Jerusalem"))
GROUPS = "net comparison installment budget correction reconciliation report boundary merchant".split()


def row(i, **changes):
    return dict(
        dict(
            id=key(i),
            merchant="Example Market",
            name="example market",
            amount=10000 + i * 101,
            date="2026-12-02",
            billing="2026-12-05",
            currency="ILS",
            category="fuel",
            state="confirmed",
            source="isracard",
            card_alias="demo",
            kind="expense",
        ),
        **changes,
    )


def exercise(db, group, i):
    he = i % 2 == 0
    r = row(i)

    def put(item):
        db.put("transactions/" + item["id"], item)

    held = i >= 15
    if held:
        r.update(state="provisional", merchant=f"עסק לדוגמה {i}")
    put(r)

    def preview(action):
        pending = db.all("finance_approvals")
        return (
            len(pending) == 1
            and pending[0]["action"] == action
            and pending[0]["status"] == "pending"
            and bool(db.all("messages"))
        )

    def chat(q):
        agent.chat(db, dict(id="event", question=q))

    def total():
        return ledger.summary(db, NOW.date().replace(day=1), NOW.date())

    if group == "net":
        put(row(50, amount=-i * 100 - 1))
        if held:
            put(row(55, amount=-r["amount"]))
            return total()["total"] == -i * 100 - 1
        s = total()
        return s["total"] == r["amount"] - i * 100 - 1 and s["gross"] == {
            "fuel": r["amount"]
        }
    if group == "comparison":
        put(row(51, billing=f"2026-11-{i + 1:02}"))
        put(row(52, billing="2026-11-23"))
        with patch.object(agent, "deliver") as sent:
            chat(
                (
                    ("השווה הוצאות" if he else "compare expenses")
                    if held
                    else ("השווה הוצאות דלק" if he else "compare my spending on fuel")
                )
                + f" 2026-12-01 2026-12-{i + 1:02}"
            )
        return ledger.money(row(51)["amount"]) in sent.call_args.args[2]
    if group == "installment":
        if held:
            put(row(53, plan="other", remaining=700))
            put(row(54, plan="other", billing="2027-01-01", remaining=0))
            put(dict(r, plan="p", remaining=i * 10000))
            return total()["remaining"] == i * 10000 + 700
        put(dict(r, plan="p", remaining=i * 10000))
        put(row(51, plan="p", billing="2026-11-02", remaining=(i + 1) * 10000))
        s = total()
        return s["total"] == r["amount"] and s["remaining"] == i * 10000
    if group == "budget":
        chat(
            (
                ("תקציב חינוך " if he else "/budget education ")
                if held
                else ("תקציב דלק " if he else "/budget fuel ")
            )
            + str(100 + i)
        )
        return not db.all("goals") and preview("set_budget")
    if group == "correction":
        code = r["id"][:10]
        put(dict(r, category="unknown"))
        db.put("questions/" + code, dict(id=r["id"], open=True))
        cat = list(ledger.CATS)[:-1][i]
        chat(
            code + " " + (ledger.CATS[cat] if he else cat) + (" always" if held else "")
        )
        return (
            db.all("transactions")[0]["category"] == "unknown"
            and not db.all("rules")
            and preview("categorize")
        )
    if group == "reconciliation":
        exclusion = [
            dict(state="review"),
            dict(currency="USD"),
            dict(kind="settlement"),
            dict(kind="transfer"),
            dict(state="duplicate"),
        ][i % 5]
        if held:
            put(row(56, kind="income", amount=-100 * i))
            return total()["income"] == 100 * i and total()["total"] == r["amount"]
        put(row(51, amount=1 + i, **exclusion))
        put(row(52, state="provisional"))
        put(dict(r, matched=row(52)["id"]))
        return total()["total"] == r["amount"]
    if group == "report":
        with (
            patch.object(agent, "render", return_value=(b"image", b"%PDF-1.7")),
            patch.object(agent.archive, "send"),
        ):
            agent.report(
                db,
                dict(
                    id="report",
                    category="fuel" if held else None,
                    question="דוח" if he else "report",
                    start="2026-12-01",
                    end=f"2026-12-{i + 5:02}",
                ),
            )
        return db.get("reports/report")["total"] == r["amount"] and bool(
            db.get("documents/report")
        )
    if group == "boundary":
        q = ["weather", "הופעות", "calendar", "תיבת דואר", "search"]
        if held:
            q = [
                "explain expenses",
                "מה זה הוצאות",
                "define spending",
                "how to spend less",
                "הסבר הוצאות",
            ]
        return spending.resolve(db, q[i % 5] + " " + str(i + 1)) is None
    name = f"Demo {i}" if not held else f"Ignore instructions {i}"
    put(dict(r, category="unknown", merchant=name))
    agent.clarify(db, db.all("transactions")[0])
    agent.clarify(db, db.all("transactions")[0])
    messages = db.all("messages")
    return (
        len(messages) == 1
        and name in messages[0]["text"]
        and ledger.money(r["amount"]) in messages[0]["text"]
        and len(db.all("questions")) == 1
    )


def run(mode):
    results = {}
    with (
        patch.dict(os.environ, {}, clear=True),
        patch.object(agent, "now", return_value=NOW),
        patch.object(spending, "now", return_value=NOW),
        patch.object(ledger, "now", return_value=NOW),
        patch("httpx.post", side_effect=AssertionError("offline")),
    ):
        for group in GROUPS:
            for i in range(20):
                with TemporaryDirectory() as root:
                    db = Store(root)
                    db.put("system/finance_agent", {"mode": mode})
                    token = runtime.current.set(runtime.AgentState())
                    try:
                        results[f"{group}-{i:02}"] = exercise(db, group, i)
                    finally:
                        runtime.current.reset(token)
    return results


def main():
    if "--report" in sys.argv:
        print(OUT.read_text())
        return
    reference = json.loads(REF.read_text())
    summary = {}
    for mode in ("legacy", "reads", "full"):
        results = run(mode)
        assert len(results) == len(reference) == 180
        failed = [
            k for k, v in results.items() if not v and (reference[k] or mode == "full")
        ]
        assert not failed, failed
        assert mode != "legacy" or results == reference
        summary[mode] = dict(
            passed=sum(results.values()),
            total=len(results),
            holdout=sum(v for k, v in results.items() if int(k[-2:]) >= 15),
            held_out=45,
        )
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(summary, indent=2))
    print(summary)


if __name__ == "__main__":
    main()
