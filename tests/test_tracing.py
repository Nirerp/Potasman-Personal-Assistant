import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from financial_agent import observe, tracing
from financial_agent.api import app


def test_span_chain(monkeypatch):
    spans = []
    token = tracing.batch.set(spans)
    try:
        with observe.scope(), observe.stage("request"):
            with observe.stage("task.enqueue"):
                carrier = tracing.headers()
        with (
            pytest.raises(ValueError),
            observe.stage("worker.process", parent=carrier["traceparent"]),
        ):
            raise ValueError("synthetic-private-content")
    finally:
        tracing.batch.reset(token)
    enqueue, root, worker = spans
    assert worker.context.trace_id == root.context.trace_id
    assert worker.parent.span_id == enqueue.context.span_id
    assert worker.status.status_code.name == "ERROR"
    assert not worker.events
    assert "synthetic-private-content" not in str(
        tracing.convert(worker, "projects/test")
    )


def test_requests(monkeypatch):
    monkeypatch.setenv("TRACING_ENABLED", "1")
    batches = []
    monkeypatch.setattr(tracing, "export", lambda spans, t: batches.extend(spans))
    monkeypatch.setenv("LOCAL_PASSWORD", "demo")
    client = TestClient(app)
    client.get("/health")
    client.get("/")
    assert not batches
    client.get(
        "/",
        auth=("owner", "demo"),
        headers={"traceparent": "00-" + "1" * 32 + "-" + "2" * 16 + "-01"},
    )
    assert batches and batches[-1].parent is None


def test_export_failure(monkeypatch):
    def fail(*a):
        raise RuntimeError("secret")

    monkeypatch.setattr(tracing, "export", fail)
    entries = []
    monkeypatch.setattr(
        observe.logger, "log", lambda _, v: entries.append(json.loads(v))
    )
    asyncio.run(tracing.flush([1]))
    assert entries[-1]["stage"] == "telemetry.export" and "secret" not in str(entries)


def test_cloud_warmup_and_flush_budget(monkeypatch):
    monkeypatch.setenv("K_SERVICE", "synthetic")
    monkeypatch.delenv("TRACING_ENABLED", raising=False)
    monkeypatch.delenv("TRACE_TIMEOUT_SECONDS", raising=False)
    monkeypatch.setattr(
        tracing, "client", lambda: pytest.fail("no startup network client")
    )
    assert tracing.enabled()
    tracing.warmup()
    deadlines = []
    monkeypatch.setattr(
        tracing, "export", lambda spans, timeout: deadlines.append(timeout)
    )
    asyncio.run(tracing.flush([1]))
    monkeypatch.setenv("TRACE_TIMEOUT_SECONDS", "45")
    asyncio.run(tracing.flush([1]))
    assert deadlines == [2, 3]


def test_unsupported_method_never_exports(monkeypatch):
    monkeypatch.setenv("TRACING_ENABLED", "1")
    monkeypatch.setattr(tracing, "export", lambda *_: pytest.fail("method probe"))
    assert TestClient(app).get("/v1/webhooks/telegram").status_code == 405
