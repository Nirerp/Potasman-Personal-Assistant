"""Closed operational vocabulary. Never serialize requests or exception text."""

import hashlib
import json
import logging
import os
import secrets
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import Callable, Iterator

from . import tracing

operation: ContextVar[str] = ContextVar("operation", default="")
result: ContextVar[dict | None] = ContextVar("result", default=None)


def mark(outcome: str) -> None:
    state = result.get()
    if state is not None and outcome in {"degraded", "recovered", "pending"}:
        state["outcome"] = outcome


logger = logging.getLogger("financial.operations")
logger.propagate = False
STAGES = set(
    """supervisor.route research.agent research.context research.grounding research.intent research.search research.validate research.recovery finance.agent finance.validate finance.approval finance.merchant calendar.agent calendar.validate calendar.conflicts calendar.approval calendar.recurrence calendar.context calendar.intent calendar.availability calendar.agenda gmail.agent gmail.context gmail.intent gmail.search gmail.read gmail.summary gmail.validate gmail.propose gmail.approval briefing.delivery reminder.delivery google.connect google.gmail google.calendar request event.submit task.enqueue worker.process scheduler.tick telemetry.export
chat attachment purchase statement report model.setup model.call model.usage model.budget search.grounding
intent.resolve skill.invoke context.file attachment.download spreadsheet.parse spreadsheet.analyse statement.parse
statement.reconcile finance.summary chart.render pdf.render telegram.message telegram.photo telegram.document
storage.file storage.remove store.get store.put store.commit store.all""".split()
)
OUTCOMES = set(
    "started ok degraded recovered failed rejected duplicate pending review retry skipped stalled fallback".split()
)
CODES = set(
    "INTERNAL_ERROR TASK_RETRY_EXHAUSTED TASK_STALLED INTENT_AMBIGUOUS FILE_CONTEXT_EXPIRED ATTACHMENT_DOWNLOAD_FAILED SPREADSHEET_PARSE_FAILED STATEMENT_RECONCILIATION_FAILED MODEL_TIMEOUT MODEL_INVALID_RESPONSE MODEL_BUDGET_EXHAUSTED MODEL_UNAVAILABLE SEARCH_NO_GROUNDING SEARCH_EMPTY_RESPONSE SEARCH_TRUNCATED SEARCH_MISSING_METADATA SEARCH_NO_SOURCES SEARCH_INVALID_CITATIONS SEARCH_RETRY_EXHAUSTED SEARCH_DISPLAY_UNAVAILABLE PDF_RENDER_FAILED TELEGRAM_RATE_LIMITED TELEGRAM_DELIVERY_FAILED CHART_RENDER_FAILED MODEL_DISABLED TOOL_LIMIT".split()
)
COUNTS = set(
    "context_chars model_attempts tool_calls duration_ms status attempt queue_ms count rows rejected_rows unknown_rows sheets bytes prompt_tokens completion_tokens cost_microusd budget_percent sources".split()
)


LABELS = {
    "agent": {"gmail", "shared", "calendar", "finance", "research"},
    "agent_version": {"v1"},
    "rollout": {"legacy", "reads", "full", "single"},
    "lookup": set(
        "no_match ambiguous identified privacy_blocked provider_error budget_exhausted".split()
    ),
    "approval": {
        "preview",
        "approve",
        "cancel",
        "edit",
        "expired",
        "done",
        "uncertain",
    },
    "tool": set(
        "summary comparison installments merchant recurring pending budgets set_budget categorize remember search_threads get_thread get_message get_draft list_drafts list_labels create_draft update_draft send_message reply forward label_message unlabel_message trash_message list_events get_event create_event update_event respond_to_event delete_event suggest_time".split()
    ),
    "finish": {"stop", "length", "blocked", "other"},
    "format": {"xls", "xlsx", "csv", "pdf"},
    "intent": set(
        "describe_capabilities analyze_attachment prepare_import clarify chat financial_summary web_research generate_pdf generate_chart".split()
    ),
    "provider": {"vertex_ai", "openai", "anthropic", "gemini"},
    "model": {"gemini-3.5-flash-lite", "other"},
}


def configure() -> None:
    level = os.getenv("LOG_LEVEL", "INFO")
    logger.setLevel(level if level in {"DEBUG", "INFO", "WARNING", "ERROR"} else "INFO")
    logger.handlers[:] = [logging.StreamHandler(sys.stdout)]
    # Dependencies can interpolate bot tokens, document URLs and model inputs.
    logging.getLogger().handlers[:] = [logging.NullHandler()]
    silence_dependencies()
    logging.captureWarnings(True)
    logging.raiseExceptions = False


def silence_dependencies() -> None:
    for name in (
        "uvicorn",
        "uvicorn.error",
        "httpx",
        "httpcore",
        "LiteLLM",
        "LiteLLM Router",
        "LiteLLM Proxy",
        "opentelemetry",
    ):
        target = logging.getLogger(name)
        target.handlers[:] = [logging.NullHandler()]
        target.propagate = False


def fault(exc: Exception) -> dict:
    tb = exc.__traceback__
    frame = ""
    while tb:
        code = tb.tb_frame.f_code
        if tb.tb_frame.f_globals.get("__name__", "").startswith("financial_agent."):
            frame = (
                f"{os.path.basename(code.co_filename)}:{code.co_name}:{tb.tb_lineno}"
            )
        tb = tb.tb_next
    kind = type(exc).__name__
    return {
        "location": frame,
        "exception": kind
        if kind
        in {
            "ValueError",
            "TypeError",
            "AttributeError",
            "KeyError",
            "RuntimeError",
            "HTTPStatusError",
            "ReadTimeout",
            "ConnectTimeout",
            "TimeoutError",
            "JSONDecodeError",
            "StatementError",
            "PermissionDenied",
            "NotFound",
        }
        else "Other",
        "fingerprint": hashlib.sha256((kind + frame).encode()).hexdigest()[:16],
    }


def emit(
    stage: str,
    outcome: str = "ok",
    *,
    code: str = "",
    exc: Exception | None = None,
    **fields: object,
) -> None:
    if stage not in STAGES or outcome not in OUTCOMES:
        return
    severity = (
        "ERROR"
        if outcome in {"failed", "review", "stalled"}
        else "WARNING"
        if outcome in {"retry", "rejected", "fallback"}
        else "INFO"
    )
    entry = dict(
        schema="financial.v1",
        severity=severity,
        stage=stage,
        outcome=outcome,
        event=f"{stage}.{outcome}",
        operation_id=operation.get(),
        service=os.getenv("ROLE", "local"),
        revision=os.getenv("K_REVISION", "local"),
    )
    if fields.get("route") in (
        "buy",
        "telegram",
        "work",
        "tick",
        "home",
        "results",
        "status",
        "upload",
        "report",
        "fetch",
    ):
        entry["route"] = fields["route"]
    for key, choices in LABELS.items():
        if isinstance(fields.get(key), str) and fields[key] in choices:
            entry[key] = fields[key]
    if "skill" in fields:
        from .runtime import SKILLS

        if fields["skill"] in SKILLS:
            entry["skill"] = fields["skill"]
    if code in CODES:
        entry["error_code"] = code
    if exc is not None:
        entry.update(fault(exc))
    entry.update(
        {
            k: v
            for k, v in fields.items()
            if k in COUNTS and type(v) is int and 0 <= v <= 2**53
        }
    )
    try:
        from .history import operational

        operational(entry)
        entry.update(tracing.correlation())
        tracing.annotate(entry)
        logger.log(getattr(logging, severity), json.dumps(entry))
    except Exception:
        # Logging must not alter delivery/retry semantics.
        return


@contextmanager
def scope(ident: str = "") -> Iterator[None]:
    token = operation.set(
        ident
        if len(ident) == 32 and all(c in "0123456789abcdef" for c in ident)
        else secrets.token_hex(16)
    )
    try:
        yield
    finally:
        operation.reset(token)


@contextmanager
def stage(name: str, code: str = "INTERNAL_ERROR", **fields: object) -> Iterator[dict]:
    parent = fields.pop("parent", "")
    with tracing.span(name if name in STAGES else "unknown", parent):
        with _timed(name, code, **fields) as result:
            yield result


@contextmanager
def _timed(name, code, **fields):
    start = time.monotonic()
    result = dict(fields)
    try:
        yield result
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if name.startswith("telegram.") and status == 429:
            code = "TELEGRAM_RATE_LIMITED"
        if name == "model.call":
            code = (
                "MODEL_TIMEOUT"
                if "timeout" in type(exc).__name__.lower()
                else "MODEL_UNAVAILABLE"
            )
        emit(
            name,
            "failed",
            code=code,
            status=status,
            exc=exc,
            duration_ms=int((time.monotonic() - start) * 1000),
            **fields,
        )
        raise
    else:
        emit(
            name,
            result.pop("outcome", "ok"),
            duration_ms=int((time.monotonic() - start) * 1000),
            **result,
        )


def measured(name: str, code: str = "INTERNAL_ERROR") -> Callable:
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            if name.startswith("store.") and not args[0].cloud:
                return fn(*args, **kwargs)
            with stage(name, code) as meta:
                result = fn(*args, **kwargs)
                if isinstance(result, bytes):
                    meta["bytes"] = len(result)
                elif name == "pdf.render" and isinstance(result, tuple):
                    meta["bytes"] = len(result[-1])
                elif name == "spreadsheet.parse" and isinstance(result, list):
                    meta.update(
                        sheets=len(result),
                        rows=sum(len(sheet.rows) for sheet in result),
                    )
                elif name == "statement.parse":
                    meta["rows"] = len(result)
                return result

        return wrapped

    return decorate


class Requests:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope_, receive, send):
        if (
            scope_["type"] != "http"
            or scope_["path"] == "/health"
            or scope_["path"].startswith(("/v1/dashboard/", "/nexus-assets/"))
        ):
            return await self.app(scope_, receive, send)
        spans = []
        token = tracing.batch.set(spans if tracing.enabled() else None)
        parent = ""
        if os.getenv("ROLE") == "worker" and scope_["path"] == "/work":
            parent = (
                dict(scope_["headers"])
                .get(b"traceparent", b"")
                .decode("ascii", "ignore")
            )
        status = 500
        last = None

        async def capture(message):
            nonlocal status, last
            if message["type"] == "http.response.start":
                status = message["status"]
                info.update(
                    status=status,
                    outcome="failed"
                    if status >= 500
                    else "rejected"
                    if status >= 400
                    else "ok",
                )
            if message["type"] == "http.response.body" and not message.get("more_body"):
                last = message
                return
            await send(message)

        with scope():
            try:
                with stage("request", parent=parent) as info:
                    await self.app(scope_, receive, capture)
                    route = scope_.get("route")
                    if route:
                        info["route"] = route.name
            finally:
                tracing.batch.reset(token)
                if status < 400 or status >= 500:
                    await tracing.flush(spans)
            if last is not None:
                await send(last)
