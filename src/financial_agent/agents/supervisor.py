"""Pure dispatch after the private gateway. No model or external calls."""

from typing import Literal

from .context import mail_ref
from .registry import GMAIL


def route(action: str, ctx: dict, index: int = 0) -> Literal["gmail", "shared"]:
    if action == "from_mail":
        return "shared"
    ref = ctx.get("selected", {})
    if index:
        items = ctx.get("items", [])
        if not 1 <= index <= len(items) or not all(map(mail_ref, items)):
            return "shared"
        ref = items[index - 1]
    if action in ("open", "summarize", "draft_reply"):
        return "gmail" if mail_ref(ref) else "shared"
    return (
        "gmail"
        if action in GMAIL.tools | GMAIL.proposals | {"recent_mail"}
        else "shared"
    )
