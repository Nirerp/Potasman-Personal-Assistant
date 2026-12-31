"""Internal portal queries. No caller-supplied cloud filters or project names."""

import math
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from time import monotonic
from typing import Callable

from fastapi import APIRouter, HTTPException, Query, Request, Response

from . import access, telemetry
from .store import Store, now


def stamp() -> str:
    return now().isoformat()


def private(response: Response) -> None:
    response.headers.update(
        {
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        }
    )


@lru_cache(maxsize=12)
def logs(hours: float, bucket: int) -> tuple[list, bool, str]:
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)
    if not os.getenv("PROJECT_ID"):
        return [], False, stamp()
    with access.session() as client:
        rows, partial = telemetry.query(
            client,
            f'timestamp>="{start.isoformat()}" AND timestamp<="{end.isoformat()}"',
            os.environ["PROJECT_ID"],
        )
    return rows, partial, end.isoformat()


def read(client, url: str) -> dict:
    r = client.get(url, timeout=4)
    r.raise_for_status()
    return r.json()


def queue_depth(client) -> str:
    end = datetime.now(timezone.utc)
    try:
        r = client.get(
            f"https://monitoring.googleapis.com/v3/projects/{os.environ['PROJECT_ID']}/timeSeries",
            params={
                "filter": 'resource.type="cloud_tasks_queue" AND resource.labels.queue_id="financial" AND metric.type="cloudtasks.googleapis.com/queue/depth"',
                "interval.startTime": (end - timedelta(minutes=10)).isoformat(),
                "interval.endTime": end.isoformat(),
                "pageSize": 1,
            },
            timeout=4,
        )
        r.raise_for_status()
        return (
            str(int(r.json()["timeSeries"][0]["points"][0]["value"]["int64Value"]))
            + " queued"
        )
    except Exception:
        return "Depth unavailable"


@lru_cache(maxsize=2)
def services(bucket: int) -> list[dict]:
    if not os.getenv("PROJECT_ID"):
        return [dict(name="Portal", state="healthy", detail="Local")]
    location = access.location()
    items = []
    with access.session() as client:
        for key in ("api", "worker", "portal", "queue", "scheduler"):
            name = {"api": "API", "queue": "Cloud Tasks"}.get(key, key.title())
            try:
                if key == "queue":
                    info = access.queue(client)
                    state = {"RUNNING": "healthy", "PAUSED": "paused"}.get(
                        info.get("state"), "unknown"
                    )
                    detail = queue_depth(client)
                elif key == "scheduler":
                    info = read(
                        client,
                        f"https://cloudscheduler.googleapis.com/v1/{location}/jobs/agent-tick",
                    )
                    state = {"ENABLED": "healthy", "PAUSED": "paused"}.get(
                        info.get("state"), "unknown"
                    )
                    if state == "healthy" and info.get("status", {}).get("code", 0):
                        state = "failed"
                    detail = info.get("schedule", "")
                else:
                    info = read(
                        client,
                        f"https://run.googleapis.com/v2/{location}/services/financial-{key}",
                    )
                    scale = info.get("scaling", {})
                    state = (
                        "paused"
                        if scale.get("scalingMode") == "MANUAL"
                        and not int(scale.get("manualInstanceCount", 0))
                        else "healthy"
                        if info.get("terminalCondition", {}).get("state")
                        == "CONDITION_SUCCEEDED"
                        else "unknown"
                    )
                    detail = (
                        info.get("latestReadyRevision", "")
                        .split("/")[-1]
                        .removeprefix("financial-" + key + "-")
                        or "No revision"
                    )
            except Exception:
                state, detail = "unknown", "Status unavailable"
            items.append(dict(name=name, state=state, detail=detail))
    return items


def status() -> dict:
    items = services(int(monotonic() / 60))
    return {
        "services": items,
        "paused": any(i["state"] == "paused" for i in items),
        "partial": any(i["state"] == "unknown" for i in items),
        "timestamp": stamp(),
    }


def overview(rows: list[dict], hours: float, end: str) -> dict:
    latest = {}
    volume = [0] * 24
    failures = [0] * 24
    finish = datetime.fromisoformat(end)
    for e in rows:
        if e.get("stage") == "worker.process" and e.get("outcome") in {
            "ok",
            "review",
            "degraded",
            "recovered",
            "pending",
            "retry",
            "failed",
        }:
            latest.setdefault(e.get("operation_id") or e["time"], e)
    successful = sum(row["outcome"] in ("ok", "recovered") for row in latest.values())
    for row in latest.values():
        age = (finish - datetime.fromisoformat(row["time"])).total_seconds()
        index = max(0, min(23, 23 - int(age * 24 / (hours * 3600))))
        volume[index] += 1
        failures[index] += int(row["outcome"] in ("review", "failed", "degraded"))
    durations = sorted(
        x["duration_ms"]
        for x in rows
        if x.get("stage") == "worker.process" and "duration_ms" in x
    )
    n = len(latest)
    return dict(
        volume=volume,
        failures=failures,
        operations=n,
        success=round(100 * successful / n, 2) if n else None,
        p95=durations[math.ceil(0.95 * len(durations)) - 1] if durations else None,
        cost=sum(x.get("cost_microusd", 0) for x in rows) / 1000000,
    )


def usage(rows: list[dict], db: Store) -> dict:
    from . import runtime
    from .intelligence import budget

    current = db.get("usage/" + stamp()[:7], {"calls": 0, "usd": 0, "search": 0})
    completed = [r for r in rows if r.get("outcome") != "started"]
    calls = [
        r for r in completed if r.get("stage") == "model.call" and "duration_ms" in r
    ]
    return dict(
        calls=len(calls),
        tokens=sum(
            r.get("prompt_tokens", 0) + r.get("completion_tokens", 0) for r in completed
        ),
        searches=sum(
            runtime.search in spec.tools
            for r in calls
            if (spec := runtime.SKILLS.get(r.get("skill")))
        ),
        budget=budget(current),
        fallbacks=sum(r.get("outcome") == "fallback" for r in completed),
        skills=Counter(
            r["skill"]
            for r in completed
            if r.get("stage") == "skill.invoke" and "skill" in r
        ),
        intents=Counter(
            r["intent"]
            for r in completed
            if r.get("stage") == "intent.resolve" and "intent" in r
        ),
        models=Counter(r["model"] for r in calls if "model" in r),
    )


def events(view: str, rows: list[dict]) -> list[dict]:
    if view == "overview":
        return [
            r
            for r in rows
            if r.get("stage") not in ("request", "scheduler.tick")
            and not r.get("stage", "").startswith("store.")
            and r.get("outcome") != "started"
        ]
    if view == "traces":
        unique = {}
        for r in rows:
            if r.get("trace"):
                unique.setdefault(r["trace"], r)
        return list(unique.values())
    if view != "incidents":
        return rows
    groups = {}
    for r in rows:
        if r.get("outcome") not in ("review", "failed", "retry", "stalled", "degraded"):
            continue
        k = (r.get("stage"), r.get("fingerprint"), r.get("error_code"), r.get("status"))
        item = groups.setdefault(k, dict(r, count=0))
        item["count"] += 1
        item["first_seen"] = r["time"]
    return list(groups.values())


def router(store: Callable[[], Store]) -> APIRouter:
    from fastapi import Depends

    api = APIRouter(prefix="/v1/dashboard", dependencies=[Depends(private)])

    @api.get("/services")
    def infrastructure():
        return status()

    @api.get("/traces/{ident}")
    def waterfall(ident: str):
        project = os.getenv("PROJECT_ID")
        if not project or not re.fullmatch(telemetry.HEX, ident):
            raise HTTPException(404)
        try:
            with access.session() as client:
                rows, _ = telemetry.query(
                    client, f'trace="projects/{project}/traces/{ident}"', project
                )
                if not any(row.get("trace") == ident for row in rows):
                    raise HTTPException(404)
                return [
                    dict(s, span=str(s["span"]), parent=str(s["parent"]))
                    for s in telemetry.spans(client, ident, project)
                ]
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, "Trace unavailable") from exc

    @api.get("/ai")
    @api.get("/incidents")
    @api.get("/traces")
    @api.get("/overview")
    @api.get("/logs")
    def operations(
        request: Request,
        hours: float = 24,
        page: int = Query(0, ge=0, le=120),
        stage: str = "",
        service: str = "",
        outcome: str = "",
        severity: str = "",
        skill: str = "",
        id: str = "",
    ):
        if hours not in (0.25, 1, 6, 24, 168, 720):
            raise HTTPException(422)
        try:
            rows, partial, end = logs(hours, int(monotonic() / 30))
        except Exception as exc:
            raise HTTPException(503, "Telemetry unavailable") from exc
        meta = status()
        meta.update(timestamp=end, partial=partial or meta["partial"])
        selected = [
            row
            for row in rows
            if (not stage or row.get("stage") == stage)
            and (
                not service
                or row.get("revision", "").startswith("financial-" + service + "-")
            )
            and (not outcome or row.get("outcome") == outcome)
            and (not severity or row.get("severity") == severity)
            and (not skill or row.get("skill") == skill)
            and (not id or id in (row.get("operation_id"), row.get("trace")))
        ]
        view = request.url.path.split("/")[-1]
        selected = events(view, selected)
        if view == "ai":
            meta.update(usage(rows, store()))
        return {
            **meta,
            **overview(rows, hours, end),
            "events": selected[page * 25 : page * 25 + 25],
            "more": len(selected) > (page + 1) * 25,
        }

    from . import finance_ui, history_api

    api.include_router(history_api.router(store))

    api.include_router(finance_ui.router(store, status))
    return api
