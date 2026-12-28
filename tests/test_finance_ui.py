from datetime import date

import pytest
from fastapi import HTTPException

from financial_agent import finance_ui as ui
from financial_agent import ledger
from financial_agent.store import Store


def test_finance_refunds_and_filters(tmp_path):
    db = Store(tmp_path)
    for i, (kind, n) in enumerate(
        [("expense", 100), ("expense", -20), ("income", -200), ("settlement", 80)]
    ):
        db.put(
            "transactions/" + str(i),
            dict(
                id=str(i),
                merchant="Fuel",
                name=ledger.norm("Fuel"),
                date="2026-01-01",
                billing="2026-01-02",
                currency="ILS",
                source="isracard",
                amount=n,
                kind=kind,
                state="confirmed",
                category="fuel",
            ),
        )
    start, end = ui.period("2026-01")
    assert end == date(2026, 1, 31)
    s = ledger.summary(db, start, end, dashboard=True)
    assert sum(s["trend"]) == s["trend"][1] == s["total"] == 80
    assert s["income"] == 200 and s["refunds"] == 20
    args = ui.Filters(month="2026-01", search="Fu", state="confirmed")
    results = ui.history(db, args)
    assert len(results["transactions"]) == 4 and not results["more"]
    assert "id" not in results["transactions"][0]
    args.state = "provisional"
    assert not ui.history(db, args)["transactions"]
    with pytest.raises(HTTPException):
        ui.period("2026-13")
