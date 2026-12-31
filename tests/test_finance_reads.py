from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from financial_agent import agent, ledger, spending
from financial_agent.store import Store


@pytest.fixture
def book(tmp_path, monkeypatch):
    from financial_agent.agents.finance import reads

    db = Store(tmp_path)
    db.put("system/finance_agent", {"mode": "reads"})
    for module in (reads, agent, ledger, spending):
        monkeypatch.setattr(
            module,
            "now",
            lambda: datetime(2026, 12, 21, 12, tzinfo=ZoneInfo("Asia/Jerusalem")),
        )
    out = []
    monkeypatch.setattr(
        agent, "deliver", lambda db, i, text, *a, **kw: out.append(text)
    )
    for i, (name, amount, day) in enumerate(
        [("Market", 12000, "12"), ("Other", 24000, "12"), ("Market", 2000, "11")]
    ):
        db.put(
            f"transactions/{i}",
            dict(
                id=str(i),
                name=name.lower(),
                merchant=name,
                date=f"2026-{day}-02",
                billing=f"2026-{day}-02",
                state="confirmed",
                currency="ILS",
                amount=amount,
                category="fuel",
            ),
        )

    def ask(q):
        agent.run(db, dict(id=str(len(out)), type="chat", question=q))
        return out[-1]

    return db, ask


def test_scoped_filters(book):
    db, ask = book
    assert "₪120.00" in ask("How much did I spend at Market?")
    assert "₪20.00" in ask("ומה לגבי חודש שעבר?")
    assert "₪" not in ask("How much did I spend at Nowhere?")
    assert "₪" not in ask("how much did I spend on spaceships?")
    assert "₪360.00" in ask("my spending on fuel")
    assert "₪20.00" in ask("ומה לגבי חודש שעבר?")


def test_commitments(book):
    db, ask = book
    for i in ("0", "2"):
        path = "transactions/" + i
        db.put(
            path,
            dict(
                db.get(path),
                plan="p",
                date="2026-11-02",
                installment_count=12,
                installment_index=3 if i == "0" else 2,
                remaining=90000,
                amount=10000,
            ),
        )
    text = ask("show my installments")
    assert "3/12" in text and "₪900.00" in text and "≈₪1,200.00" in text
    assert "₪0.00" in ask("my spending by purchase date last month")
    db.put("transactions/0", dict(db.get("transactions/0"), original=120000))
    assert "₪1,200.00" in ask("my spending by purchase date last month")
    assert "₪340.00" in ask("my expenses this month")


def test_variance(book):
    db, ask = book
    text = ask("why did my spending increase?")
    assert "Other" in text and "₪240.00" in text and "₪340.00" in text


def test_combined_filter_and_safe_topic_switch(book):
    from financial_agent.agents.finance import reads

    db, ask = book
    db.put(
        "transactions/1",
        dict(db.get("transactions/1"), name="market", category="other"),
    )
    assert "₪120.00" in ask("how much did I spend on fuel at Market?")
    assert "₪120.00" in ask("compare it")
    assert not reads.handle(db, {"id": "x"}, "what about the weather?")


def test_unequal_installments():
    from financial_agent.ledger import purchases

    common = dict(
        date="2026-11-01",
        name="demo",
        card_alias="card",
        original=10000,
        installment_count=3,
    )
    rows = [
        dict(common, plan=str(i), installment_index=i, amount=amount)
        for i, amount in enumerate([3334, 3333, 3333], 1)
    ]
    assert [r["amount"] for r in purchases(rows)[0]] == [10000]
    assert purchases(rows + rows[:1]) == ([], 1)


def test_sanitized_intent(book, monkeypatch):
    from financial_agent import intelligence

    db, ask = book
    seen = []

    def interpret(db, role, value):
        seen.append((role, value))
        return dict(category="fuel", period="current")

    monkeypatch.setattr(intelligence, "ask", interpret)
    assert "₪360.00" in ask("how much did I spend on refueling?")
    assert seen == [("finance-intent", "spending on refueling")]
    assert "₪" not in ask("how much did I spend on secret_123?")
    assert len(seen) == 1


@pytest.mark.parametrize(
    "invalid",
    [
        [],
        [{}, {}],
        {"category": "fuel", "period": "next"},
        {"category": "fuel", "period": "current", "owner": "x"},
        {"category": [], "period": "current"},
    ],
)
def test_intent_format(invalid):
    from financial_agent.intelligence import finance_intent

    valid = dict(category="fuel", period="current")
    assert finance_intent(valid) == finance_intent([valid]) == valid
    assert finance_intent(invalid) == {}


@pytest.mark.parametrize(
    "question",
    [
        "my spending",
        "my expenses",
        "כמה הוצאתי החודש",
        "כמה שילמתי החודש",
        "my spending on fuel",
        "כמה הוצאתי על דלק",
        "compare my spending",
        "השווה הוצאות",
        "my spending this month",
        "מה ההוצאות שלי",
        "my expenses on fuel",
        "my transactions",
        "my spending at Market",
        "כמה הוצאתי ב-Market",
        "my spending at Other",
        "my expenses last month",
        "כמה הוצאתי בחודש שעבר",
        "my spending by purchase date",
        "show my installments",
        "יתרת תשלומים",
        "my subscriptions",
        "תשלומים קבועים",
    ],
)
def test_routing_and_tool(book, question, monkeypatch):
    from financial_agent import runtime
    from financial_agent.agents.finance import reads

    db, ask = book
    expected = (
        "installments"
        if question in ("show my installments", "יתרת תשלומים")
        else "recurring"
        if question in ("my subscriptions", "תשלומים קבועים")
        else "merchant"
        if " at " in question or "ב-" in question
        else "comparison"
        if question.startswith(("compare", "השווה"))
        else "summary"
    )
    actions = []
    tools = []
    execute = reads.execute
    invoke = runtime.invoke
    monkeypatch.setattr(
        reads,
        "execute",
        lambda db, query: actions.append(query.action) or execute(db, query),
    )
    monkeypatch.setattr(
        runtime,
        "invoke",
        lambda skill, tool, *args, **kw: (
            tools.append(tool.name) or invoke(skill, tool, *args, **kw)
        ),
    )
    ask(question)
    assert actions == [expected] and tools == ["summary"]


def test_mixed_legacy_installments(book):
    from datetime import date

    from financial_agent.ledger import purchases

    db, ask = book
    rows = []
    for ident, amount, remaining in (("2", 3334, 6668), ("0", 3333, 3333)):
        row = dict(
            db.get("transactions/" + ident),
            date="2026-11-02",
            original=10000,
            amount=amount,
            remaining=remaining,
            plan="plan-" + ident,
        )
        if ident == "0":
            row.update(installment_index=2, installment_count=3)
        rows.append(row)
        db.put("transactions/" + ident, row)
    assert [r["amount"] for r in purchases(rows)[0]] == [10000]
    assert (
        ledger.summary(db, date(2026, 12, 1), date(2026, 12, 21))["remaining"] == 3333
    )
    assert ask("show my installments").count("Market") == 1
    assert purchases(rows + [dict(rows[0], plan="ambiguous")]) == ([], 1)


def test_electrical_goods_are_not_utility_bills():
    from financial_agent.categories import classify

    assert classify("חשמל") == "utilities"
    for merchant in ("מחסני חשמל", "מוצרי חשמל"):
        assert classify(merchant) == "electronics"
