"""Owner-only billing views. Text filters are accepted only in request bodies."""

from datetime import date
from typing import Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import ledger
from .store import Store, now


class Filters(BaseModel, str_max_length=200):
    month: str
    search: str = ""
    source: str = ""
    state: str = ""
    category: str = ""
    merchant: str = ""
    page: int = Field(0, ge=0, le=10000)


def period(month: str) -> tuple[date, date]:
    try:
        start = date.fromisoformat(month + "-01")
        if start.year < 2000 or start > now().date():
            raise ValueError
    except ValueError as exc:
        raise HTTPException(422, "Invalid billing month") from exc
    import calendar

    return start, min(
        now().date(), start.replace(day=calendar.monthrange(start.year, start.month)[1])
    )


def history(db: Store, filters: Filters) -> dict:
    start, end = map(str, period(filters.month))
    rows = []
    for row in ledger.active(db):
        if not start <= row["billing"] <= end:
            continue
        if any(
            getattr(filters, k) and row[k].casefold() != getattr(filters, k).casefold()
            for k in ("category", "source", "state")
        ):
            continue
        if filters.merchant and ledger.norm(filters.merchant) != row["name"]:
            continue
        if (
            filters.search.strip().casefold()
            not in (row["merchant"] + " " + row["category"]).casefold()
        ):
            continue
        item = {
            k: row[k]
            for k in (
                "date",
                "billing",
                "amount",
                "currency",
                "merchant",
                "source",
                "category",
                "state",
            )
        }
        rows.append(
            dict(
                item, remaining=row.get("remaining", 0), kind=row.get("kind", "expense")
            )
        )
    rows.sort(key=lambda r: (r["billing"], r["date"]), reverse=True)
    offset = filters.page * 25
    return dict(transactions=rows[offset : offset + 25], more=len(rows) > offset + 25)


def router(store: Callable[[], Store], status: Callable[[], dict]) -> APIRouter:
    api = APIRouter()

    @api.get("/finance")
    def finance(month: str):
        start, end = period(month)
        summary = ledger.summary(store(), start, end, dashboard=True)
        return dict(**status(), trend=summary.pop("trend"), summary=summary)

    @api.post("/transactions")
    def transactions(filters: Filters):
        return {**status(), **history(store(), filters)}

    return api
