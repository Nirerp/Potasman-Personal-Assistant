from .contracts import Reference
from .registry import GMAIL

MAIL_KINDS = {"thread", "message", "draft"}


def mail_ref(value: dict) -> bool:
    return value.get("kind") in MAIL_KINDS and bool(value.get("id"))


def reference(value: dict) -> dict:
    return Reference(kind=value["kind"], id=value["id"]).model_dump()


class ContextBuilder:
    @staticmethod
    def gmail(session: dict) -> dict:
        """Project known mail fields. Never renumber a mixed-domain result list."""
        scoped = {}
        items = session.get("items", [])
        if items and all(map(mail_ref, items)):
            scoped["items"] = [reference(v) for v in items[:10]]
        if mail_ref(session.get("selected", {})):
            scoped["selected"] = reference(session["selected"])
        last = session.get("last_read", {})
        if last.get("action") in {"search_threads", "list_drafts", "recent_mail"}:
            scoped["last_read"] = {
                k: last[k] for k in ("action", "query", "count") if k in last
            }
        edit = session.get("edit", {})
        if edit.get("action") in GMAIL.proposals:
            scoped["edit"] = {
                k: edit[k]
                for k in ("action", "subject", "body", "to", "label")
                if k in edit
            }
        if session.get("clarifying_domain") == "gmail" and session.get("clarifying"):
            scoped.update(clarifying_domain="gmail", clarifying=session["clarifying"])
        return scoped
