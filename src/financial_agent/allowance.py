"""One monthly household allowance. A crashed reservation remains charged."""

from .identity import OWNER, current
from .store import Store

CALL_LIMIT = 400
USD_LIMIT = 3.95
QUERY_LIMIT = 300
ESTIMATE = 0.01
# Hold three queries per public attempt until metadata arrives. An estimate,
# not a provider-side maximum. Assume paid queries if free usage is unknown.
QUERY_PRICE = 0.014
QUERY_HOLD = 3
PUBLIC_HOLD = round(ESTIMATE + QUERY_PRICE * QUERY_HOLD, 8)
FIELDS = ("calls", "search", "usd", "queries", "unknown_query_count")


def search_usage(usage: dict) -> int:
    return max(
        usage.get("search", 0),
        usage.get("queries", 0)
        + usage.get("unknown_query_count", 0) * QUERY_HOLD
        + usage.get("inflight_queries", 0),
    )


def available(usage: dict, research: bool, *, public: bool = False) -> bool:
    hold = PUBLIC_HOLD if public else ESTIMATE
    return (
        usage.get("calls", 0) < CALL_LIMIT
        and round(usage.get("usd", 0) + hold, 8) <= USD_LIMIT
        and (
            not research
            or search_usage(usage) + (QUERY_HOLD if public else 1) <= QUERY_LIMIT
        )
    )


def reserve(
    db: Store, path: str, research: bool, *, public: bool = False
) -> dict | None:
    hold = PUBLIC_HOLD if public else ESTIMATE
    if not current(db):
        return None

    def debit(total):
        for field in FIELDS:
            total.setdefault(field, 0)
        if not available(total, research, public=public):
            return None
        counters = total.setdefault("members", {OWNER: {k: total[k] for k in FIELDS}})
        personal = counters.setdefault(db.owner, dict.fromkeys(FIELDS, 0))
        previous = {k: total[k] for k in FIELDS}
        previous["inflight_queries"] = total.get("inflight_queries", 0)
        for stats in (total, personal):
            stats["calls"] += 1
            stats["search"] += int(research)
            stats["usd"] = round(stats["usd"] + hold, 8)
            if public:
                stats["inflight_queries"] = (
                    stats.get("inflight_queries", 0) + QUERY_HOLD
                )
        return previous

    return db.registry_root.update_atomic(path, debit)


def settle(
    db: Store, path: str, cost: float, queries: int | None, *, public: bool = False
) -> dict:
    hold = PUBLIC_HOLD if public else ESTIMATE
    if public and not queries:
        cost = max(cost, ESTIMATE)
        queries = 0

    def adjust(total):
        for stats in (total, total["members"].get(db.owner)):
            if stats is not None:
                stats["usd"] = round(stats["usd"] + cost - hold, 8)
                if public:
                    stats["inflight_queries"] -= QUERY_HOLD
                    stats["usd"] = round(
                        stats["usd"] + QUERY_PRICE * (queries or QUERY_HOLD), 8
                    )
                if queries is not None:
                    stats["queries"] += queries
                    stats["unknown_query_count"] += int(not queries)
        return total

    return db.registry_root.update_atomic(path, adjust)
