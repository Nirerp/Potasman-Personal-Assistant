"""Owner-only history. Content never enters the operational event dictionary."""

import json
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import Callable, Iterator, ParamSpec

from . import observe, tracing
from .identity import memory_enabled
from .store import Store, key

TTL = 90 * 86400
LIMIT = 65536
active: ContextVar[dict | None] = ContextVar("conversation", default=None)
SECRET = re.compile(
    r"(?i)(?:\b(?:api[_ -]?key|secret|token|password|passwd|authorization|bearer|cookie|pin|otp|cvv|iban|account(?: number)?|acct|bank account|passcode|access[_ -]?token|client[_ -]?secret|auth[_ -]?code|routing number|private key)\b|סיסמ|קוד אימות|חשבון.{0,10}\d|מספר חשבון|חשבון מס|קוד סודי|sk-[\w-]{10}|\d{6,}:[\w-]{16,})"
)
PRIVATE = re.compile(
    r"https?://\S+|[^\s@]{1,256}@\S+|(?:\d[ .-]?){7,}|[a-zA-Z0-9_=-]{32,}", re.I
)


def clean(value: str) -> str:
    if SECRET.search(value):
        return "[sensitive text withheld]"
    if sum(sum(line.count(c) for c in ",\t|") >= 2 for line in value.splitlines()) >= 2:
        return "[table withheld]"
    return PRIVATE.sub("[redacted]", value)


def bounded(payload: dict) -> dict:
    raw = json.dumps(payload, ensure_ascii=False).encode()
    if len(raw) > LIMIT:
        return {"truncated": True, "bytes": len(raw)}
    return payload


def note(
    stage: str,
    *,
    inputs: dict | None = None,
    output: dict | None = None,
    meta: dict | None = None,
) -> None:
    """Only call with explicitly projected fields. Never pass provider objects."""
    turn = active.get()
    if turn is None:
        return
    try:
        steps = turn["steps"]
        if len(steps) >= 200:
            turn["truncated"] = True
            return
        fields = meta or {}
        elapsed = fields.get("duration_ms", 0)
        corr = tracing.correlation()
        parent = getattr(tracing.trace.get_current_span(), "parent", None)
        steps.append(
            dict(
                stage=stage,
                offset=max(0, int((time.monotonic() - turn["start"]) * 1000) - elapsed),
                duration=elapsed,
                attempt=turn["attempt"],
                parent=f"{parent.span_id:016x}" if parent else "",
                span=corr.get("logging.googleapis.com/spanId", ""),
                input=bounded(inputs or {}),
                output=bounded(output or {}),
                meta=fields,
            )
        )
    except Exception:
        turn["partial"] = True


def operational(entry: dict) -> None:
    turn = active.get()
    if turn is not None and entry["stage"] == "worker.process":
        turn["outcome"] = {"review": "failed", "retry": "pending"}.get(
            entry["outcome"], entry["outcome"]
        )
    if turn is not None and entry["stage"] == "search.grounding":
        # A Google-hosted tool can return evidence counts but no raw result envelope.
        for step in reversed(turn["steps"]):
            if step["stage"] == "google.search":
                step["output"].update(
                    {
                        k: v
                        for k, v in entry.items()
                        if k
                        in ("finish", "sources", "error_code", "outcome", "attempt")
                    }
                )
                break
    if active.get() is None or entry["stage"].startswith(
        ("store.", "storage.", "telemetry.")
    ):
        return
    fields = {
        k: v
        for k, v in entry.items()
        if k in observe.COUNTS
        or k in observe.LABELS
        or k in ("skill", "outcome", "error_code")
    }
    note(
        entry["stage"],
        meta=fields,
        output={
            k: v
            for k, v in fields.items()
            if k
            in (
                "sources",
                "intent",
                "status",
                "rows",
                "bytes",
                "count",
                "finish",
                "error_code",
            )
        },
    )


def completed() -> None:
    turn = active.get()
    if turn is not None:
        turn["outcome"] = "ok"


P = ParamSpec("P")


def optional(fn: Callable[P, None]) -> Callable[P, None]:
    """A private projection must never change processing or delivery."""

    @wraps(fn)
    def guarded(*args: P.args, **kwargs: P.kwargs) -> None:
        if active.get() is None:
            return
        try:
            fn(*args, **kwargs)
        except Exception:
            active.get()["partial"] = True

    return guarded


@optional
def delivered(text: str, telegram: int | None = None) -> None:
    turn = active.get()
    if turn is not None:
        answer = (
            "[Public search result withheld]"
            if turn.get("research")
            else clean(text[:4000])
        )
        turn["answers"].append(answer)
        note("telegram.output", output={"text": answer})
        if telegram:
            turn["messages"].append(key("message", telegram))


def settings(db: Store) -> dict:
    config = db.get("context/history", {})
    return dict(
        enabled=config.get("enabled", True),
        memory=memory_enabled(db),
        after=config.get("after", 0),
    )


def permitted(db: Store, created: float) -> bool:
    prefs = settings(db)
    if db.context:
        from .identity import current

        return current(db) and created > max(prefs["after"], time.time() - TTL)
    return (
        prefs["enabled"]
        and prefs["memory"]
        and created > max(prefs["after"], time.time() - TTL)
    )


def blob(ident: str) -> str:
    if not re.fullmatch("[a-f0-9]{32}", ident):
        raise ValueError("invalid history key")
    return "conversations/" + ident + ".json"


def read(db: Store, item: dict) -> dict:
    return json.loads(db.file(blob(item["id"])))


def visible(db: Store) -> list[dict]:
    if db.context:
        from .identity import current

        if not current(db):
            return []
    cutoff = max(time.time() - TTL, settings(db)["after"])
    return sorted(
        (
            i
            for i in db.all("history")
            if i["created"] > cutoff and not i.get("deleted")
        ),
        key=lambda i: i["created"],
        reverse=True,
    )


def remove(db: Store, item: dict) -> None:
    db.put("history/" + item["id"], dict(item, deleted=True))
    db.remove(blob(item["id"]))
    for message in item["messages"]:
        db.delete("links/" + message)
    db.delete("history/" + item["id"])


def erase(db: Store, conversation: str | None = None) -> None:
    if conversation is None:
        db.put(
            "context/history", dict(db.get("context/history", {}), after=time.time())
        )
    else:
        db.put(
            "erased/" + conversation, dict(id=conversation, expires=time.time() + TTL)
        )
    db.put("context/thread", {})
    for item in db.all("history"):
        if not conversation or item["conversation"] == conversation:
            if conversation and item["outcome"] == "pending":
                db.put(
                    "discarded/" + item["id"],
                    dict(id=item["id"], expires=item["created"] + TTL),
                )
            remove(db, item)


def expire(db: Store) -> None:
    cutoff = max(time.time() - TTL, settings(db)["after"])
    for item in db.all("history"):
        if item["created"] <= cutoff or item.get("deleted"):
            remove(db, item)
    for table in ("erased", "discarded"):
        for item in db.all(table):
            if item["expires"] <= time.time():
                db.delete(table + "/" + item["id"])


def begin(db: Store, event: dict) -> dict | None:
    created = event.get("created", time.time())
    question = event.get("question") or event.get("caption") or ""
    if db.get("discarded/" + key("turn", event["id"])):
        return None
    if not permitted(db, created) or re.match(
        r"(?i)^\s*(?:/memory|/forget|/remember|remember |forget everything|שכח הכל|תזכור |זכור )",
        question,
    ):
        return None
    ident = key("turn", event["id"])
    previous = db.get("history/" + ident)
    if previous and previous.get("deleted"):
        return None
    session = db.get("context/session", {}).get("number", 0)
    last = db.get("context/thread", {})
    reply = event.get("reply")
    if reply:
        ref = db.get("links/" + key("message", reply), {})
        if ref.get("expires", 0) > time.time() and ref.get("session", 0) == session:
            last = ref
    cid = (
        previous["conversation"]
        if previous
        else last["conversation"]
        if last.get("explicit") or abs(created - last.get("created", 0)) < 1800
        else ident
    )
    if db.get("erased/" + cid):
        if previous or cid == ident:
            return None
        cid = ident
    trace = tracing.correlation().get("logging.googleapis.com/trace", "").split("/")[-1]
    message = event.get("incoming")
    return dict(
        id=ident,
        conversation=cid,
        session=session,
        created=created,
        kind=event["type"],
        question=clean(question),
        answers=[],
        steps=[],
        start=time.monotonic(),
        messages=[key("message", message)] if message else [],
        operation=observe.operation.get(),
        trace=trace,
        reply=key("message", reply) if reply else "",
        attachment=event.get("ext", "") if event["type"] == "attachment" else "",
        attempt=event.get("attempts", 1),
    )


def save(db: Store, turn: dict) -> None:
    if (
        not turn["question"]
        and not turn["answers"]
        and turn["kind"] not in ("attachment", "chat")
    ):
        return
    ident = turn["id"]
    cid = turn["conversation"]
    created = turn["created"]
    if not permitted(db, created) or db.get("erased/" + cid):
        return
    duration = int((time.monotonic() - turn.pop("start")) * 1000)
    prior = db.get("history/" + ident)
    if prior:
        if prior.get("deleted") or prior["attempt"] >= turn["attempt"]:
            return
        old = read(db, prior)
        if old.get("research"):
            turn["research"] = True
        if old["attempt"] < turn["attempt"]:
            for step in turn["steps"]:
                step["offset"] += prior["duration"]
            duration += prior["duration"]
            turn["steps"] = old["steps"] + turn["steps"]
            turn["answers"] = old["answers"] + turn["answers"]
            turn["messages"] = old["messages"] + turn["messages"]
    if turn.get("research") or turn.get("question", "").startswith("/city "):
        turn["question"] = "[Public research]"
        turn["answers"] = ["[Research reply withheld]"] if turn["answers"] else []
        for step in turn["steps"]:
            step["input"] = {}
            step["output"] = {}
    turn["steps"].sort(key=lambda x: x["offset"])
    body = json.dumps(turn, ensure_ascii=False).encode()
    index = {
        k: turn[k]
        for k in (
            "id",
            "conversation",
            "created",
            "kind",
            "operation",
            "trace",
            "outcome",
            "attempt",
            "messages",
            "reply",
        )
    }
    index.update(
        session=turn.get("session", 0),
        duration=duration,
        size=len(body),
        skills=sorted(
            {s["meta"]["skill"] for s in turn["steps"] if s["meta"].get("skill")}
        ),
        models=sorted(
            {s["meta"]["model"] for s in turn["steps"] if s["meta"].get("model")}
        ),
        tools=sorted({s["stage"] for s in turn["steps"]}),
    )
    ref = dict(conversation=cid, created=created, session=turn.get("session", 0))
    docs = {"history/" + ident: index, "context/thread": ref}
    for message in turn["messages"]:
        docs["links/" + message] = dict(ref, explicit=True, expires=created + TTL)
    db.file(blob(ident), body)
    try:
        db.commit(docs)
    except Exception:
        db.remove(blob(ident))
        raise
    if not permitted(db, created) or db.get("erased/" + cid):
        remove(db, index)


@contextmanager
def capture(db: Store, event: dict) -> Iterator[None]:
    turn = None
    try:
        turn = begin(db, event)
    except Exception:
        observe.emit("telemetry.export", "skipped")
    token = active.set(turn)
    try:
        if turn is not None:
            note(
                "telegram.input"
                if event["type"] in ("chat", "attachment")
                else event["type"],
                inputs={"text": turn["question"], "attachment": turn["attachment"]},
            )
        yield
    finally:
        active.reset(token)
        if turn is not None:
            try:
                turn.setdefault("outcome", "failed")
                save(db, turn)
            except Exception:
                observe.emit("telemetry.export", "skipped")


@optional
def model_request(skill: str, value: str, limit: int, retry: bool) -> None:
    if active.get() is None:
        return
    prompt = "[private context withheld]"
    if skill in (
        "web-research",
        "merchant-research",
        "intent-recognition",
        "financial-insights",
    ):
        prompt = clean(value)
    elif skill == "conversation":
        try:
            prompt = clean(str(json.loads(value)["question"]))
        except (KeyError, ValueError, TypeError):
            prompt = "[question withheld]"
    note(
        "google.search" if skill == "web-research" else "model.input",
        inputs={"query": prompt, "max_tokens": limit, "retry": retry},
        meta={"skill": skill},
    )


@optional
def model_response(skill: str, answer: str | None, finish: str) -> None:
    if active.get() is None:
        return
    output = {"finish": finish, "has_text": bool(answer)}
    if skill in ("conversation", "intent-recognition") and isinstance(answer, str):
        try:
            obj = json.loads(answer)
            if isinstance(obj, dict):
                output.update(
                    {
                        k: clean(v)
                        for k, v in obj.items()
                        if k in ("answer", "intent") and isinstance(v, str)
                    }
                )
        except ValueError:
            output["invalid_json"] = True
    note("model.response", output=output, meta={"skill": skill})


@optional
def tool_result(
    skill: str, name: str, scope: str, start: float, result: object
) -> None:
    output = {"returned": result is not None}
    if isinstance(result, bytes):
        output["bytes"] = len(result)
    elif isinstance(result, (tuple, list)):
        output["items"] = len(result)
    elif isinstance(result, dict):
        output.update(
            {
                k: v
                for k, v in result.items()
                if k
                in (
                    "count",
                    "pending",
                    "income",
                    "total",
                    "remaining",
                    "refunds",
                    "flags",
                    "complete",
                    "rows",
                )
                and type(v) in (int, bool)
            }
        )
    note(
        "tool." + name,
        inputs={"scope": scope},
        output=output,
        meta={"skill": skill, "duration_ms": int((time.monotonic() - start) * 1000)},
    )
