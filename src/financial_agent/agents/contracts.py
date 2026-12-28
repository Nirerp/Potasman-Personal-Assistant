"""Private per-invocation input and public result types. No OAuth material in state."""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .. import identity, observe, runtime
from ..store import Store


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Reference(Contract):
    kind: Literal["message", "thread", "draft"]
    id: str = Field(min_length=1, max_length=256, repr=False)


class AgentRequest(Contract):
    text: str = Field(min_length=1, max_length=4096, repr=False)
    language: Literal["en", "he"]
    selected: Reference | None = None
    items: tuple[Reference, ...] = Field(default=(), max_length=10)


class AgentResult(Contract):
    status: Literal["answer", "clarify", "proposal", "failure"]
    action: str
    text: str = Field(default="", repr=False)


class AgentSpec(Contract):
    name: str
    version: str
    tools: frozenset[str]
    proposals: frozenset[str]
    skills: frozenset[str]


@dataclass(frozen=True, repr=False)
class ExecutionContext:
    """Internal only. The graph never accepts these fields from an LLM."""

    owner: str
    version: str
    session: int
    operation: str
    budget: runtime.AgentState

    @classmethod
    def capture(cls, db: Store, version: str) -> "ExecutionContext":
        budget = runtime.current.get()
        if budget is None or not identity.current(db) or not version:
            raise PermissionError("Missing request scope")
        return cls(
            db.owner, version, identity.session(db), observe.operation.get(), budget
        )

    def verify(self, db: Store, version: str) -> None:
        if (
            self.owner != db.owner
            or self.version != version
            or self.budget is not runtime.current.get()
            or self.session != identity.session(db)
            or not identity.current(db)
        ):
            raise PermissionError("Stale request scope")

    @property
    def remaining(self) -> tuple[int, int]:
        return max(0, runtime.MODEL_LIMIT - self.budget.models), max(
            0, runtime.TOOL_LIMIT - self.budget.tools
        )
