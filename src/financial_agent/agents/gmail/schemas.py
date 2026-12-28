from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..contracts import AgentResult, Reference


class GmailPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", str_max_length=3500)
    action: Literal[
        "recent_mail",
        "search_threads",
        "list_labels",
        "list_drafts",
        "open",
        "summarize",
        "clarify",
        "create_draft",
        "update_draft",
        "send_message",
        "draft_reply",
        "reply",
        "forward",
        "label_message",
        "unlabel_message",
        "trash_message",
    ]
    query: str = ""
    index: int = Field(0, ge=0, le=10)
    count: int = Field(1, ge=1, le=10)
    missing: Literal["", "date", "time", "recipient", "item", "details"] = ""
    to: list[str] = Field(default_factory=list, max_length=10)
    body: str = ""
    subject: str = ""
    label: str = ""


class Proposal(AgentResult):
    status: Literal["proposal"] = "proposal"
    plan: GmailPlan = Field(repr=False)
    selected: Reference | None = None


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    body: str = Field(min_length=1, max_length=3500)
