"""Private household registry. Only the configured chat is ever the owner."""

import os
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Callable, TypeVar

from .store import Store, key

# Personalization can be disabled while an explicit action is pending.
TOPICS = ("import", "last", "topic", "research", "series", "finance", "selection")
PERSONALIZATION = TOPICS + ("turns", "uploads")
PENDING = ("confirm", "pending")
DRAFTS = ("budget_edit", "reminder")
# Upload and turn records have independent retention formats.
EXPIRING = TOPICS + PENDING + DRAFTS
SESSION_KEYS = PERSONALIZATION + PENDING + DRAFTS + ("thread",)

REGISTRY = "system/household"
OWNER = "personal"
CONSENT = 1
T = TypeVar("T")


@dataclass(frozen=True)
class UserContext:
    uid: str
    chat: str = field(repr=False)
    epoch: int = 0
    session: int = 0

    @property
    def admin(self) -> bool:
        return self.uid == OWNER


def enabled() -> bool:
    return os.getenv("MULTI_USER_ENABLED") == "1"


def registry(root: Store) -> dict:
    if root.owner != OWNER:
        raise PermissionError("owner registry required")
    return root.get(REGISTRY, {})


def edit(root: Store, fn: Callable[[dict], T]) -> T:
    if root.owner != OWNER or not enabled():
        raise PermissionError("household unavailable")
    return root.update_atomic(REGISTRY, fn)


def active(user: dict) -> bool:
    return user.get("status") == "active" and user.get("consent") == CONSENT


def resolve(root: Store, chat: str, *, pending: bool = False) -> UserContext | None:
    if not re.fullmatch(r"[1-9][0-9]{0,19}", chat):
        return None
    if chat == os.getenv("CHAT_ID"):
        return UserContext(
            OWNER, chat, session=root.get("context/session", {}).get("number", 0)
        )
    if not enabled():
        return None
    data = registry(root)
    uid = data.get("bindings", {}).get(chat)
    u = data.get("members", {}).get(uid)
    if not u or u["chat"] != chat or not (pending or active(u)):
        return None
    return UserContext(uid, chat, u["epoch"], u["session"])


def invite(root: Store) -> str:
    token = secrets.token_urlsafe(24)
    now = time.time()

    def issue(data):
        invitations = data.setdefault("invites", {})
        for ident, expires in list(invitations.items()):
            if expires <= now:
                del invitations[ident]
        if len(invitations) >= 20:
            return False
        invitations[key(token)] = now + 86400
        return True

    return token if edit(root, issue) else ""


def claim(root: Store, chat: str, token: str, name: str) -> bool:
    if (
        not re.fullmatch(r"[1-9][0-9]{0,19}", chat)
        or chat == os.getenv("CHAT_ID")
        or not re.fullmatch(r"[A-Za-z0-9_-]{32}", token)
    ):
        return False
    uid = secrets.token_hex(16)
    now = time.time()

    def consume(data):
        invitations = data.get("invites", {})
        members = data.setdefault("members", {})
        bindings = data.setdefault("bindings", {})
        old = members.get(bindings.get(chat), {})
        if (
            invitations.get(key(token), 0) > now
            and invitations[key(token)] - 86400 > old.get("changed", 0)
            and old.get("status") == "removed"
            and not old.get("purge")
        ):
            del invitations[key(token)]
            old.update(status="language", epoch=old["epoch"] + 1, returning=True)
            return True
        if (
            invitations.get(key(token), 0) <= now
            or chat in bindings
            or len(members) >= 50
        ):
            return False
        del invitations[key(token)]
        bindings[chat] = uid
        members[uid] = dict(
            chat=chat,
            name=" ".join(name.split())[:48] or "Member",
            status="language",
            created=now,
            epoch=1,
            session=0,
            providers=[],
            notify=True,
            monthly=True,
            language="en",
        )
        return True

    return edit(root, consume)


def member(root: Store, uid: str, *, pending: bool = False) -> Store | None:
    if not enabled() or uid == OWNER:
        return None
    data = registry(root)
    u = data.get("members", {}).get(uid)
    if (
        not u
        or (not pending and not active(u))
        or u["chat"] == os.getenv("CHAT_ID")
        or data["bindings"].get(u["chat"]) != uid
    ):
        return None
    return root.scoped(UserContext(uid, u["chat"], u["epoch"], u["session"]))


def session(db: Store) -> int:
    return db.get("context/session", {}).get("number", 0)


def reset(db: Store, event_id: str) -> None:
    """Start a new turn boundary without erasing preferences or delivered history."""
    old = db.get("context/session", {})
    if old.get("event") == event_id:
        return
    number = old.get("number", 0) + 1
    if db.context:

        def advance(data):
            user = data["members"][db.owner]
            if user["epoch"] != db.context.epoch or not active(user):
                raise PermissionError("inactive")
            user["session"] = number

        edit(db.registry_root, advance)
    docs = {"context/" + name: {} for name in SESSION_KEYS}
    docs.update(
        {
            "google/resume": {},
            "google/session": {},
            "google/mode": {},
            "google/check": {},
        }
    )
    docs["context/session"] = dict(number=number, event=event_id, started=time.time())
    db.commit(docs)


def current(db: Store, *, pending: bool = False) -> bool:
    if db.context is None:
        return db.owner == OWNER
    return db.context == resolve(db.registry_root, db.context.chat, pending=pending)


def recipient(db: Store) -> str:
    if not current(db):
        raise PermissionError("inactive recipient")
    return db.context.chat if db.context else os.environ["CHAT_ID"]


def authorized_event(db: Store, event: dict) -> bool:
    """Legacy unscoped events can only address the original owner."""
    if event.get("uid", OWNER) != db.owner:
        return False
    if db.context and event.get("epoch") != db.context.epoch:
        return False
    if event.get("type") in ("chat", "attachment", "google", "reminder"):
        if event.get("session", 0) != session(db):
            return False
    return current(db, pending=event.get("type") == "control")


def preferences(db: Store) -> dict:
    if db.context:
        return registry(db.registry_root)["members"][db.owner]
    defaults = dict(
        name="Potasman",
        language="en",
        providers=["isracard", "leumi"],
        monthly=True,
        notify=True,
    )
    return {**defaults, **db.get("context/profile", {})}


def memory_enabled(db: Store) -> bool:
    return db.get("context/settings", {}).get("enabled", True)
