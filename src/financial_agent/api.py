import base64
import hashlib
import json
import os
import re
import secrets
import time
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import AwareDatetime, BaseModel, Field

from . import access, history, identity, observe, tracing
from .statements import DEFAULT_ALIAS
from .store import Store, key, now

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(observe.Requests)
role = os.getenv("ROLE", "local")


@lru_cache
def store():
    return Store()


def check(value, name):
    secret = os.getenv(name)
    if not secret or not secrets.compare_digest(value.encode(), secret.encode()):
        raise HTTPException(403)


def auth(request: Request):
    if role == "portal" and os.getenv("IAM_ONLY") == "1" and os.getenv("PROJECT_ID"):
        # Cloud Run invoker IAM protects the entire service when IAP is unavailable.
        pass
    elif role == "portal" and os.getenv("PROJECT_ID"):
        access.verify(request.headers.get("x-goog-iap-jwt-assertion", ""))
    else:
        if (
            not os.getenv("LOCAL_PASSWORD")
            or request.headers.get("authorization")
            != "Basic "
            + base64.b64encode(
                ("owner:" + os.environ["LOCAL_PASSWORD"]).encode()
            ).decode()
        ):
            raise HTTPException(401, headers={"WWW-Authenticate": "Basic"})
    if request.method == "POST" and request.headers.get("x-finance") != "1":
        raise HTTPException(403)


def process(db, e):
    if not e:
        return
    path = "events/" + e["id"]
    current = db.get(path)
    if not current or not identity.authorized_event(db, current):
        if current and current.get("status") == "pending":
            db.put(path, dict(id=e["id"], type=current["type"], status="discarded"))
        return
    with observe.scope(current.get("operation_id", "")):
        if current["status"] != "pending":
            return _process(db, current, path)
        if current["type"] in ("control", "google", "reminder"):
            return _process(db, current, path)
        with history.capture(
            db, dict(current, attempts=current.get("attempts", 0) + 1)
        ):
            _process(db, current, path)


def _process(db, current, path):
    if current["status"] != "pending":
        observe.emit("worker.process", "duplicate")
        return
    from .agent import run

    if current["type"] == "chat" and current.get("created", time.time()) < db.get(
        "context/erase", {}
    ).get("before", 0):
        db.put(path, dict(id=current["id"], type="chat", status="done"))
        return
    current["attempts"] = current.get("attempts", 0) + 1
    db.put(path, current)
    try:
        with observe.stage(
            "worker.process",
            attempt=current["attempts"],
            queue_ms=int(1000 * (time.time() - current.get("created", time.time()))),
        ) as info:
            if current["attempts"] > 1:
                info["outcome"] = "recovered"
            token = observe.result.set(info)
            try:
                if current["type"] == "reminder":
                    from . import reminders

                    reminders.handle(db, current)
                elif current["type"] == "google":
                    from . import google_chat

                    google_chat.handle(db, current)
                elif current["type"] == "control":
                    from . import household

                    household.handle(db, current)
                else:
                    if (
                        not current.get("scheduled")
                        or identity.preferences(db)["monthly"]
                    ):
                        run(db, current)
                        if current["type"] == "chat" and identity.enabled():
                            from . import google_chat

                            google_chat.welcome(db)
            finally:
                observe.result.reset(token)
    except Exception as exc:
        failed = current["attempts"] >= 5 or isinstance(
            exc, (ValueError, ArithmeticError)
        )
        if failed and current["type"] in ("google", "reminder"):
            current.pop("body", None)
        if failed and current["type"] in ("chat", "attachment"):
            current.pop("file_id", None)
            current.pop("question", None)
            current.pop("caption", None)
        db.put(
            path,
            dict(
                current,
                status="review" if failed else "pending",
                error=type(exc).__name__,
            ),
        )
        observe.emit(
            "worker.process",
            "review" if failed else "retry",
            code="TASK_RETRY_EXHAUSTED"
            if current["attempts"] >= 5
            else "INTERNAL_ERROR",
            attempt=current["attempts"],
            exc=exc,
        )
        if not failed:
            raise HTTPException(503)
        return
    db.put(path, dict(id=current["id"], status="done", type=current["type"]))


def dispatch(db, e):
    if not db.cloud:
        process(db, e)
        return
    from google.api_core.exceptions import AlreadyExists
    from google.cloud import tasks_v2

    client = tasks_v2.CloudTasksClient()
    url = os.environ["WORKER_URL"]
    parent = client.queue_path(
        os.environ["PROJECT_ID"], os.getenv("GCP_REGION", "europe-west1"), "financial"
    )
    with (
        observe.scope(e.get("operation_id", "")),
        observe.stage("task.enqueue", parent=e.get("traceparent", "")),
    ):
        payload = dict(id=e["id"], uid=db.owner)
        task = {
            "http_request": {
                "url": url + "/work",
                "http_method": tasks_v2.HttpMethod.POST,
                "headers": {
                    "Content-Type": "application/json",
                    **tracing.headers(),
                },
                "body": json.dumps(payload).encode(),
                "oidc_token": {
                    "service_account_email": os.environ["TASK_SA"],
                    "audience": url,
                },
            }
        }
        if e.get("timer"):
            payload["timer"] = e["timer"]
            task["http_request"]["body"] = json.dumps(payload).encode()
            task["schedule_time"] = datetime.fromtimestamp(e["due"], UTC)
            task["name"] = parent + "/tasks/" + key(db.owner, e["id"], e["timer"])
        try:
            client.create_task(parent=parent, task=task)
        except AlreadyExists:
            if not e.get("timer"):
                raise


def submit(e, db: Store | None = None):
    db = db or store()
    if db.context:
        e["id"] = key(db.owner, e["id"])
    e.update(uid=db.owner, epoch=db.context.epoch if db.context else 0)
    if e["type"] in ("chat", "attachment", "google", "reminder"):
        e["session"] = identity.session(db)
    path = "events/" + e["id"]
    e.update(
        status="pending",
        created=time.time(),
        operation_id=observe.operation.get(),
        **tracing.headers(),
    )
    if db.put(path, e, create=True):
        observe.emit("event.submit", "pending")
        dispatch(db, e)
    else:
        observe.emit("event.submit", "duplicate")
    return {"id": e["id"], "status": db.get(path)["status"]}


class Purchase(BaseModel, extra="forbid"):
    event_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,80}$")
    merchant: str = Field(min_length=1, max_length=160)
    currency: str = Field(pattern="^[A-Z]{3}$")
    amount_minor: int = Field(gt=0, le=1000000000, strict=True)
    occurred_at: AwareDatetime
    card_alias: str = Field(pattern="^[a-zA-Z0-9_-]{1,50}$")


class Period(BaseModel):
    start: date | None = None
    end: date | None = None


@app.get("/health")
def health():
    return {"ok": True}


if role in ("api", "local"):

    @app.post("/v1/events/{source}", status_code=202)
    def buy(source: Literal["apple-pay", "isracard"], body: Purchase, request: Request):
        check(request.headers.get("authorization", ""), "DEVICE_AUTH")
        t = body.occurred_at.astimezone(now().tzinfo)
        if t > now() + timedelta(minutes=10) or not body.merchant.strip():
            raise HTTPException(422)
        eid = key(source, body.event_id)
        row = dict(
            id=eid,
            source=source,
            merchant=body.merchant,
            currency=body.currency,
            card_alias=body.card_alias,
            amount=body.amount_minor,
            date=str(t.date()),
            billing=str(t.date()),
            time=t.timestamp(),
        )
        return submit(dict(id=eid, type="purchase", row=row))

    @app.post("/v1/webhooks/telegram")
    def telegram(request: Request, body: dict):
        check(
            request.headers.get("x-telegram-bot-api-secret-token", ""),
            "TELEGRAM_SECRET",
        )
        callback = body.get("callback_query")
        if callback:
            command = callback.get("data", "")
            if not (
                identity.enabled() and re.fullmatch(r"/nx [a-z0-9_ ]{1,60}", command)
            ) and not re.fullmatch(
                r"/(?:city|fin|documents|document|delete_document|confirm_delete|confirm_import|cancel_import) [a-z0-9 ]{1,42}",
                command,
            ):
                raise HTTPException(403)
            m = {
                "from": callback["from"],
                "chat": callback.get("message", {}).get("chat", {}),
                "text": command,
            }
            if not m["chat"]:
                raise HTTPException(403)
        else:
            m = body.get("message", {})
        if not (m.get("text") or m.get("document")):
            return {"ok": True}
        if m["chat"]["type"] != "private" or m["from"]["id"] != m["chat"]["id"]:
            raise HTTPException(403)
        question = (m.get("text") or m.get("caption") or "")[:4096]
        root = store()
        chat = str(m["chat"]["id"])
        if identity.enabled():
            from . import household

            # Reserve the return prefix before invite handling and transcript capture.
            if question.startswith("/start gp_"):
                if m.get("document") or not re.fullmatch(
                    r"/start gp_[a-f0-9]{32}", question
                ):
                    return {"ok": True}
                question = "/google pair " + question[10:]
            shortcut = question
            if not m.get("document") and question in household.SHORTCUTS:
                question = household.SHORTCUTS[question]
                m = dict(m, text=question)
            resolved = household.route(root, chat, m, question, body["update_id"])
            if not resolved:
                return {"ok": True}
            db, control = resolved
            if (
                not m.get("document")
                and shortcut in ("/expenses", "/nx expenses")
                and identity.preferences(db)["language"] == "he"
            ):
                question = "כמה הוצאתי החודש?"
                m = dict(m, text=question)
            from . import google_chat, reminders

            if (
                identity.current(db)
                and not m.get("document")
                and (not control or question.startswith("/nx r_"))
                and reminders.private(db, question, m.get("reply_to_message", {}))
            ):
                if db.cloud and not os.getenv("GOOGLE_KEY"):
                    raise HTTPException(503)
                return submit(
                    reminders.event(
                        db,
                        question,
                        body["update_id"],
                        m.get("date", time.time()),
                        callback["id"] if callback else None,
                    ),
                    db,
                )

            if (
                identity.current(db)
                and (not control or question.startswith("/nx g_"))
                and not question.startswith("/fin ")
                and google_chat.private(db, question, m.get("reply_to_message", {}))
            ):
                return submit(
                    google_chat.event(
                        db,
                        question,
                        body["update_id"],
                        callback["id"] if callback else None,
                    ),
                    db,
                )
            if control:
                control["callback"] = callback["id"] if callback else None
                return submit(control, db)
        else:
            if not identity.resolve(root, chat):
                raise HTTPException(403)
            db = root
        parent = m.get("reply_to_message", {})
        document = m.get("document") or (
            parent.get("document") if not parent.get("from", {}).get("is_bot") else None
        )
        if document or question.lower().startswith(("/analyze", "/import")):
            from .attachments import attachment_event

            return submit(
                dict(
                    attachment_event(
                        key("telegram", body["update_id"]),
                        document or {},
                        question,
                        (m if m.get("document") else parent).get("message_id", 0),
                    ),
                    incoming=m.get("message_id"),
                    reply=parent.get("message_id"),
                    caption=question,
                ),
                db,
            )
        return submit(
            dict(
                incoming=m.get("message_id"),
                id=key("telegram", body["update_id"]),
                type="chat",
                question=m["text"][:4096],
                callback=callback["id"] if callback else None,
                reply=m.get("reply_to_message", {}).get("message_id"),
            ),
            db,
        )


def scheduled(root: Store, t) -> None:
    members = identity.registry(root).get("members", {}) if identity.enabled() else {}
    failures = 0
    for uid in [identity.OWNER, *members]:
        try:
            if members.get(uid, {}).get("purge"):
                from .membership import cleanup

                cleanup(root, uid)
                continue
            db = root if uid == identity.OWNER else identity.member(root, uid)
            if db:
                maintain(db, t)
        except Exception:
            failures += 1
            observe.emit("scheduler.tick", "failed", code="INTERNAL_ERROR")
    if failures:
        raise HTTPException(503)


def maintain(db: Store, t) -> None:
    from .agent import deliver
    from .dialogue import clean

    clean(db)
    from . import briefings, scheduling

    try:
        briefings.fire(db, t.timestamp())
    except Exception:
        observe.emit("briefing.delivery", "failed", code="INTERNAL_ERROR")
    try:
        scheduling.fire(db, t.timestamp())
    except Exception:
        observe.emit("reminder.delivery", "failed", code="INTERNAL_ERROR")
    from . import google_link

    if os.getenv("GOOGLE_ROLLOUT") or db.get("google/link"):
        try:
            google_link.clean(db)
        except Exception:
            observe.emit("google.connect", "failed", code="INTERNAL_ERROR")
    try:
        if db.get("context/history_cleanup", {}).get("next", 0) <= time.time():
            history.expire(db)
            db.put("context/history_cleanup", {"next": time.time() + 86400})
    except Exception:
        observe.emit("telemetry.export", "skipped")
    prefs = (
        identity.preferences(db)
        if identity.enabled()
        else dict(notify=True, monthly=True, providers=["leumi", "isracard"])
    )
    for e in db.all("events"):
        if e["status"] == "pending" and e["created"] < time.time() - 600:
            age = int(time.time() - e["created"])
            if age >= 900:
                with observe.scope(e.get("operation_id", "")):
                    observe.emit(
                        "scheduler.tick",
                        "stalled",
                        code="TASK_STALLED",
                        queue_ms=age * 1000,
                    )
            dispatch(db, e)
    if prefs["notify"] and 8 <= t.hour < 22 and os.getenv("TELEGRAM_TOKEN"):
        for m in db.all("messages"):
            if not m["sent"] and (not db.context or m.get("epoch") == db.context.epoch):
                with history.capture(
                    db, dict(id=key("proactive", m["id"]), type="proactive")
                ):
                    deliver(
                        db,
                        m["id"],
                        m["text"],
                        **({"buttons": m["buttons"]} if m.get("buttons") else {}),
                    )
                    history.completed()
    if prefs["notify"] and t.day == 3 and t.hour == 9:
        period = str(t.date().replace(day=1) - timedelta(days=1))[:7]
        missing = set(prefs["providers"]) - {
            s["provider"] for s in db.all("statements") if s["period"] == period
        }
        if missing:
            deliver(
                db,
                "missing-" + period,
                (
                    "Missing statements · "
                    if db.context and prefs["language"] == "en"
                    else "חסרים דפי חשבון · "
                )
                + period
                + " · "
                + ", ".join(sorted(missing)),
                proactive=True,
            )
    if prefs["monthly"] and prefs["providers"] and t.day == 1 and t.hour == 8:
        end = t.date() - timedelta(days=1)
        submit(
            dict(
                type="report",
                id=key("monthly", end),
                start=str(end.replace(day=1)),
                end=str(end),
                scheduled=True,
            ),
            db,
        )


if role == "worker":

    @app.post("/work")
    def work(body: dict):
        root = store()
        uid = body.get("uid", identity.OWNER)
        db = root if uid == identity.OWNER else identity.member(root, uid, pending=True)
        if db:
            if body.get("timer"):
                from . import scheduling

                if body["id"] == "briefing":
                    from . import briefings

                    briefings.fire(db, time.time(), body["timer"])
                else:
                    scheduling.fire(db, time.time(), body["id"], body["timer"])
            else:
                process(db, db.get("events/" + body["id"]))
        return {"ok": True}

    @app.post("/tick")
    @observe.measured("scheduler.tick")
    def tick():
        scheduled(store(), now())
        return {"ok": True}


if role in ("portal", "local"):
    from . import dashboard

    app.include_router(dashboard.router(store), dependencies=[Depends(auth)])

    nexus = Path(__file__).with_name("nexus")
    headers = {
        "Cache-Control": "private, no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
    }

    @app.get("/", dependencies=[Depends(auth)])
    def home():
        if (nexus / "index.html").is_file():
            shell = (nexus / "index.html").read_text(encoding="utf-8")
            runtime = role
            if role == "local" and not (
                os.getenv("TELEGRAM_TOKEN") or os.getenv("PROJECT_ID")
            ):
                runtime = "sandbox"
            return HTMLResponse(
                shell.replace('data-runtime="unknown"', f'data-runtime="{runtime}"', 1),
                headers=headers,
            )
        return legacy()

    @app.get("/nexus-assets/{name}", dependencies=[Depends(auth)])
    def asset(name: str):
        if not re.fullmatch(
            r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*\.(js|css|woff2|svg|webmanifest)", name
        ):
            raise HTTPException(404)
        path = nexus / "nexus-assets" / name
        if not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, headers=headers)

    @app.get("/legacy", dependencies=[Depends(auth)])
    def legacy():
        return HTMLResponse(Path(__file__).with_name("portal.html").read_text())

    @app.get("/v1/search/{ident}", dependencies=[Depends(auth)])
    def results(ident: str):
        from .web import page

        if not re.fullmatch("[a-f0-9]{32}", ident):
            raise HTTPException(404)
        view = store().get("views/" + ident, {})
        if view.get("expires", 0) <= time.time():
            raise HTTPException(404)
        return HTMLResponse(
            page(view),
            headers={
                "Cache-Control": "private, no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "sandbox allow-popups allow-popups-to-escape-sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data: https://www.gstatic.com; base-uri 'none'; frame-ancestors 'none'",
            },
        )

    @app.get("/v1/sync-status", dependencies=[Depends(auth)])
    def status():
        from . import archive

        db = store()
        return {
            "statements": db.all("statements"),
            "archive": archive.stats(db),
            "failed": [e["id"] for e in db.all("events") if e["status"] == "review"],
            "reports": sorted(
                [
                    r["id"]
                    for r in db.all("events")
                    if r["type"] in ("report", "statement", "chat", "attachment")
                    and r["status"] == "done"
                    and db.get("reports/" + r["id"])
                ]
            ),
        }

    @app.post("/v1/statements", dependencies=[Depends(auth)])
    def upload(
        file: UploadFile,
        provider: Literal["leumi", "isracard"] = Form(),
        period: str = Form(),
        alias: str = Form(DEFAULT_ALIAS),
        total: int | None = Form(None),
    ):
        access.require_running()
        data = file.file.read(10_000_001)
        ext = file.filename.lower().split(".")[-1]
        if (
            len(data) > 10000000
            or ext not in ("csv", "xls", "xlsx", "pdf")
            or not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", period)
            or period > str(now())[:7]
        ):
            raise HTTPException(422)
        eid = key(provider, period, alias, total, hashlib.sha256(data).hexdigest())
        if not store().get("events/" + eid):
            store().file("raw/" + eid, data)
        return submit(
            dict(
                type="statement",
                id=eid,
                provider=provider,
                period=period,
                ext=ext,
                alias=alias,
                total=total,
            )
        )

    from . import dashboard_files

    app.include_router(
        dashboard_files.router(store, upload), dependencies=[Depends(auth)]
    )

    @app.post("/v1/reports", dependencies=[Depends(auth)])
    def report(p: Period):
        access.require_running()
        if p.start and p.start > (p.end or now().date()):
            raise HTTPException(422)
        return submit(
            dict(
                type="report",
                id=secrets.token_hex(16),
                **p.model_dump(mode="json", exclude_none=True),
            )
        )

    @app.get("/v1/reports/{rid}", dependencies=[Depends(auth)])
    def fetch(rid: str, format: Literal["pdf", "png", "json"] = "pdf"):
        if not re.fullmatch("[a-f0-9]{32}", rid) or not (
            s := store().get("reports/" + rid)
        ):
            raise HTTPException(404)
        if format == "json":
            return s
        return Response(
            store().file(f"reports/{rid}.{format}"),
            media_type="application/pdf" if format == "pdf" else "image/png",
            headers={"Cache-Control": "no-store"},
        )


if role == "oauth":
    from . import google_link

    app.include_router(google_link.router(store))
