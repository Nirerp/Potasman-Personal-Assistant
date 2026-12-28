"""Revocation is immediate. Cleanup can be repeated by the recovery job."""

import secrets
import shutil
import time

from . import history
from . import identity as ids
from .store import Store, key


def transition(root: Store, uid: str, action: str, epoch: int) -> Store | None:
    def update(data):
        u = data.get("members", {}).get(uid)
        if not u or u["epoch"] != epoch or u.get("purge"):
            return False
        if action == "reactivate" and u["status"] == "suspended":
            u.update(status="consent")
        elif (
            action.startswith("remove ")
            and u.get("removal") == key(action[7:])
            and u.get("until", 0) > time.time()
        ):
            u.update(status="removed", purge=True)
        elif action == "suspend" and u["status"] in ("active", "consent"):
            u.update(status="suspended", purge=True)
        elif (
            action.startswith("delete ")
            and u.get("expires", 0) > time.time()
            and u.get("challenge") == key(action[7:])
        ):
            u.update(status="deleting", purge=True)
        else:
            return False
        for k in ("removal", "until", "challenge", "expires", "accepted", "consent"):
            u.pop(k, None)
        u.update(epoch=epoch + 1, changed=time.time())
        return True

    if ids.edit(root, update):
        return ids.member(root, uid, pending=True)
    return None


def challenge(db: Store) -> str:
    token = secrets.token_hex(12)
    if not db.context or not ids.current(db, pending=True):
        raise PermissionError("member only")
    ids.edit(
        db.registry_root,
        lambda d: d["members"][db.owner].update(
            challenge=key(token), expires=time.time() + 300
        ),
    )
    return token


def remove_files(db: Store, group: str) -> None:
    if db.cloud:
        prefix = db.object_key(group + "/probe").removesuffix("probe")
        for blob in db.bucket.list_blobs(prefix=prefix):
            blob.delete()
    elif (db.root / group).exists():
        shutil.rmtree(db.root / group)


def cleanup(root: Store, uid: str) -> None:
    db = ids.member(root, uid, pending=True)
    if not db:
        return
    u = ids.preferences(db)
    if not u.get("purge") or u["status"] not in ("suspended", "removed", "deleting"):
        return
    from . import google_link

    google_link.disconnect(db)
    for path in db.keys("google"):
        db.delete(path)
    deleting = u["status"] == "deleting"
    if deleting:
        for group in ("raw", "documents", "reports", "conversations"):
            remove_files(db, group)
        if db.cloud:
            root.client.recursive_delete(db.db)
        else:
            shutil.rmtree(db.root)
        for month in root.keys("usage"):
            root.update_atomic(month, lambda d: d.get("members", {}).pop(uid, None))
    else:
        history.erase(db)
        remove_files(db, "conversations")
        for group in (
            "messages",
            "events",
            "views",
            "links",
            "timers",
            "reminder_replies",
        ):
            for path in db.keys(group):
                db.delete(path)
        for path in db.keys("context"):
            if path not in {"context/settings", "context/history", "context/session"}:
                db.delete(path)
        for item in db.all("memories"):
            if item.get("kind") != "preference":
                db.delete("memories/" + item["id"])

    def finish(data):
        row = data["members"][uid]
        if row["epoch"] != u["epoch"]:
            raise PermissionError("membership changed")
        if deleting:
            del data["bindings"][row["chat"]]
            del data["members"][uid]
        else:
            row.pop("purge", None)

    ids.edit(root, finish)


def removal(root: Store, uid: str, epoch: int) -> str:
    token = secrets.token_hex(12)

    def issue(data):
        u = data.get("members", {}).get(uid)
        if (
            not u
            or u["epoch"] != epoch
            or u.get("purge")
            or u["status"] not in ("active", "suspended", "consent")
        ):
            return ""
        u.update(removal=key(token), until=time.time() + 300)
        return token

    return ids.edit(root, issue)
