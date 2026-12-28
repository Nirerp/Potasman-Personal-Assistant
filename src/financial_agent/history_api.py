"""Authenticated history projections. Only POST bodies accept user searches."""

import time
from datetime import date, datetime, timedelta
from typing import Callable, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import access, history, identity
from .store import Store, now


class Selection(BaseModel, extra="forbid", str_max_length=160):
    member: str = Field("", pattern="^([a-f0-9]{32})?$")
    hours: int = Field(24, ge=1, le=2160)
    before: date | None = None
    outcome: str = ""
    model: str = ""
    tool: str = ""
    skill: str = ""
    text: str = ""
    minimum: int = Field(0, ge=0)
    trace: str = Field("", pattern="^([a-f0-9]{32})?$")
    conversation: str = Field("", pattern="^([a-f0-9]{32})?$")
    page: int = Field(0, ge=0, le=10000)


class Change(BaseModel, extra="forbid"):
    action: Literal["enable", "pause", "delete", "clear"]
    conversation: str = Field("", pattern="^([a-f0-9]{32})?$")
    confirm: bool = False


def results(db: Store, q: Selection) -> dict:
    if q.before and q.before.year > 9998:
        raise HTTPException(422)
    end = (
        datetime.combine(
            q.before + timedelta(days=1),
            datetime.min.time(),
            ZoneInfo("Asia/Jerusalem"),
        ).timestamp()
        if q.before
        else time.time()
    )
    selected = []
    positions = {}
    for i in history.visible(db):
        if q.conversation:
            if q.conversation == i["conversation"]:
                selected.append(i)
            continue
        position = positions.get(i["conversation"], 0)
        positions[i["conversation"]] = position + 1
        i["thread_page"] = position // 20
        if not end - q.hours * 3600 <= i["created"] <= end:
            continue
        if q.outcome and q.outcome != i["outcome"] or i["duration"] < q.minimum:
            continue
        if q.trace and q.trace not in (i["trace"], i["operation"]):
            continue
        if any(
            v and v not in i[k]
            for k, v in (("skills", q.skill), ("models", q.model), ("tools", q.tool))
        ):
            continue
        selected.append(i)
    offset = q.page * 20
    batch = selected[offset : offset + 20]
    partial = False
    rows = []
    for index in batch:
        item = {k: v for k, v in index.items() if k not in ("messages", "reply")}
        if q.conversation or q.text:
            try:
                turn = history.read(db, index)
            except Exception:
                partial = True
                if q.text:
                    continue
                turn = {"question": "", "answers": [], "steps": [], "partial": True}
            if (
                q.text
                and q.text.casefold()
                not in "\n".join([turn["question"], *turn["answers"]]).casefold()
            ):
                continue
            if q.conversation:
                item.update(
                    {
                        k: turn.get(k)
                        for k in (
                            "question",
                            "attachment",
                            "answers",
                            "steps",
                            "partial",
                            "truncated",
                        )
                    }
                )
                item["parent"] = next(
                    (x["id"] for x in selected if index["reply"] in x["messages"]), None
                )
        rows.append(item)
    return dict(items=rows, more=len(selected) > offset + 20, partial=partial)


class MembershipAction(BaseModel, extra="forbid"):
    action: Literal["approve", "reject", "suspend", "reactivate", "remove"]
    member: str = Field(pattern="^[a-f0-9]{32}$")
    epoch: int = Field(ge=1)


def roster(root: Store) -> dict:
    if not identity.enabled():
        return dict(enabled=False, people=[])
    users = identity.registry(root).get("members", {})
    usage = root.get("usage/" + str(now().date())[:7], {}).get("members", {})
    people = []
    for uid, user in users.items():
        stats = usage.get(uid, {})
        people.append(
            dict(
                id=uid,
                name=user["name"],
                status="cleaning" if user.get("purge") else user["status"],
                epoch=user["epoch"],
                active=identity.active(user),
                accepted=user.get("accepted"),
                language=user["language"],
                calls=stats.get("calls", 0),
                search=stats.get("search", 0),
                usd=stats.get("usd", 0),
            )
        )
    return dict(enabled=True, people=people)


def router(store: Callable[[], Store]) -> APIRouter:
    api = APIRouter(prefix="/conversations")

    @api.post("/list")
    def listing(q: Selection):
        root = store()
        if not q.member:
            return results(root, q)
        db = identity.member(root, q.member)
        if not db:
            raise HTTPException(404)
        response = results(db, q)
        if not identity.current(db):
            raise HTTPException(404)
        return response

    @api.get("/members")
    def members():
        return roster(store())

    @api.post("/members")
    def change_member(change: MembershipAction):
        import secrets

        from .api import submit

        access.require_running()
        root = store()
        db = identity.member(root, change.member, pending=True)
        if not db or db.context.epoch != change.epoch:
            raise HTTPException(409)
        command = f"/nx {change.action} {change.member}"
        if change.action in ("approve", "reject", "suspend", "reactivate", "remove"):
            command += f" {change.epoch}"
        submit(dict(type="control", id=secrets.token_hex(16), command=command), root)
        return {"queued": True}

    @api.get("/privacy")
    def privacy():
        db = store()
        items = history.visible(db)
        prefs = history.settings(db)
        return dict(
            enabled=prefs["enabled"],
            memory=prefs["memory"],
            days=90,
            turns=len(items),
            bytes=sum(i["size"] for i in items),
        )

    @api.post("/privacy")
    def update(change: Change):
        db = store()
        if change.action in ("pause", "enable"):
            db.put(
                "context/history",
                dict(db.get("context/history", {}), enabled=change.action == "enable"),
            )
        else:
            if not change.confirm or (change.action == "delete") != bool(
                change.conversation
            ):
                raise HTTPException(422, "Confirm deletion")
            history.erase(db, change.conversation or None)
        return privacy()

    return api
