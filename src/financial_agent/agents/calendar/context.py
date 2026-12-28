from typing import Literal

from pydantic import Field

from ..contracts import Contract
from ..registry import CALENDAR


class EventRef(Contract):
    kind: Literal["event"] = "event"
    id: str = Field(min_length=1, max_length=1024, repr=False)


def project(ctx: dict) -> dict:
    result = {}
    refs = ctx.get("items", [])
    if refs and all(r.get("kind") == "event" for r in refs):
        result["items"] = [EventRef(id=r["id"]).model_dump() for r in refs[:10]]
    ref = ctx.get("selected", {})
    if ref.get("kind") == "event":
        result["selected"] = EventRef(id=ref["id"]).model_dump()
    edit = ctx.get("edit", {})
    if edit.get("action") in CALENDAR.proposals:
        result["edit"] = {
            k: edit[k]
            for k in (
                "action",
                "subject",
                "start",
                "end",
                "location",
                "to",
                "body",
                "repeat",
                "response",
                "index",
            )
            if k in edit
        }
    last = ctx.get("last_read", {})
    if last.get("action") in CALENDAR.tools:
        result["last_read"] = {
            k: last[k]
            for k in ("action", "start", "end", "query", "minutes")
            if k in last
        }
    if ctx.get("clarifying_domain") == "calendar":
        result["clarifying"] = ctx.get("clarifying", "")
    if "calendar_target" in ctx and "edit" in result:
        result["calendar_target"] = ctx["calendar_target"]
    return result
