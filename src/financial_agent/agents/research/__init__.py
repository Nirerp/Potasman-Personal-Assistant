"""Public-only, owner-controlled search delegation."""

from typing import Literal

from ... import identity, observe
from ...store import Store
from ..contracts import Contract
from ..registry import REGISTRY


class Query(Contract):
    topic: str
    language: Literal["he", "en"]
    kind: Literal["search", "local", "compare"]
    city: str = ""
    when: str = ""
    criteria: str = ""

    def prompt(self):
        return " | ".join(
            filter(None, (self.topic, self.city, self.when, self.criteria))
        )


def mode(db: Store) -> str:
    try:
        config = db.registry_root.get("system/research_agent", {})
        audience = config.get("audience")
        value = config.get("mode")
        if audience not in ("owner", "household") or value not in ("single", "full"):
            return "legacy"
        if not identity.current(db) or (
            audience == "owner" and db.owner != identity.OWNER
        ):
            return "legacy"
        REGISTRY.resolve("research", "google")
        return value
    except Exception:
        observe.emit("supervisor.route", "fallback", rollout="legacy")
        return "legacy"
