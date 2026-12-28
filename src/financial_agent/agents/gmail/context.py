"""Invocation-local capabilities stay outside LangGraph state."""

from contextvars import ContextVar
from dataclasses import dataclass

from ... import google_link as g
from ... import identity
from ...store import Store
from ..contracts import ExecutionContext


@dataclass(repr=False)
class Session:
    db: Store
    scope: ExecutionContext
    ai: bool
    context: dict

    def verify(self) -> None:
        row = g.link(self.db)
        self.scope.verify(self.db, row.get("version", ""))
        if (
            self.db.owner != identity.OWNER
            or "gmail" not in row.get("services", [])
            or (self.ai and not row.get("ai"))
        ):
            raise PermissionError("Gmail access changed")


active: ContextVar[Session] = ContextVar("gmail_session")
