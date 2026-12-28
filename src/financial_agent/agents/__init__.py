"""Shared rollout policy for the three owner-only specialists."""

from typing import Literal

from .. import identity, observe
from ..store import Store


def owner_mode(db: Store, domain: Literal["gmail", "calendar", "finance"]) -> str:
    if db.owner != identity.OWNER or db.context is not None:
        return "legacy"
    try:
        value = db.get(f"system/{domain}_agent", {}).get("mode")
    except Exception:
        observe.emit("supervisor.route", "fallback", rollout="legacy")
        return "legacy"
    return value if value in ("reads", "full") else "legacy"
