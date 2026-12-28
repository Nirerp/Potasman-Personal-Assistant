"""Per-request OpenTelemetry batches. No global instrumentation or baggage."""

import asyncio
import os
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from functools import lru_cache
from typing import Iterator

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

batch: ContextVar[list | None] = ContextVar("trace_batch", default=None)
propagation = TraceContextTextMapPropagator()


class Collector(SpanProcessor):
    def on_end(self, span):
        spans = batch.get()
        if spans is not None and len(spans) < 200:
            spans.append(span)


@lru_cache
def tracer():
    rate = float(os.getenv("TRACE_SAMPLE_RATE", "1"))
    provider = TracerProvider(sampler=ParentBased(TraceIdRatioBased(rate)))
    provider.add_span_processor(Collector())
    return provider.get_tracer("financial-agent")


def headers() -> dict:
    carrier = {}
    if batch.get() is not None:
        propagation.inject(carrier)
    return carrier


def correlation() -> dict:
    ctx = trace.get_current_span().get_span_context()
    if batch.get() is None or not ctx.is_valid:
        return {}
    return {
        "logging.googleapis.com/trace": f"projects/{os.getenv('PROJECT_ID', 'local')}/traces/{ctx.trace_id:032x}",
        "logging.googleapis.com/spanId": f"{ctx.span_id:016x}",
        "logging.googleapis.com/trace_sampled": ctx.trace_flags.sampled,
    }


@contextmanager
def span(name: str, parent: str = "") -> Iterator:
    manager = nullcontext()
    if batch.get() is not None:
        try:
            context = (
                propagation.extract({"traceparent": parent}, context=Context())
                if parent
                else None
            )
            manager = tracer().start_as_current_span(
                name,
                context=context,
                record_exception=False,
                set_status_on_exception=False,
            )
        except Exception:
            from .observe import emit

            emit("telemetry.export", "skipped")
    with manager as active:
        yield active


def annotate(entry: dict) -> None:
    if batch.get() is None:
        return
    active = trace.get_current_span()
    if not active.is_recording():
        return
    active.set_attributes(
        {k: v for k, v in entry.items() if not k.startswith("logging.")}
    )
    if entry["severity"] == "ERROR":
        active.set_status(trace.StatusCode.ERROR)


def convert(span, project: str):
    from google.cloud.trace_v2 import Span
    from google.protobuf.timestamp_pb2 import Timestamp

    def stamp(n):
        return Timestamp(seconds=n // 10**9, nanos=n % 10**9)

    ctx = span.context
    sid = f"{ctx.span_id:016x}"
    attrs = {
        k: ({"int_value": v} if type(v) is int else {"string_value": {"value": str(v)}})
        for k, v in span.attributes.items()
    }
    return Span(
        name=f"{project}/traces/{ctx.trace_id:032x}/spans/{sid}",
        span_id=sid,
        parent_span_id=f"{span.parent.span_id:016x}" if span.parent else "",
        display_name={"value": span.name},
        start_time=stamp(span.start_time),
        end_time=stamp(span.end_time),
        attributes={"attribute_map": attrs},
        status={"code": 2 if span.status.status_code == trace.StatusCode.ERROR else 0},
    )


@lru_cache
def client():
    from google.cloud.trace_v2 import TraceServiceClient

    return TraceServiceClient()


def enabled() -> bool:
    return os.getenv("TRACING_ENABLED", "1" if os.getenv("K_SERVICE") else "0") == "1"


def warmup() -> None:
    """Load gRPC and the trace SDK before the first request's flush deadline."""
    if enabled():
        try:
            from google.cloud import trace_v2

            # Resolve the lazy client class without requesting credentials or opening a channel.
            getattr(trace_v2, "TraceServiceClient")
        except Exception as exc:
            from .observe import emit

            emit("telemetry.export", "skipped", exc=exc)


def export(spans: list, timeout: float) -> None:
    project = "projects/" + os.environ["PROJECT_ID"]
    client().batch_write_spans(
        name=project,
        spans=[convert(s, project) for s in spans],
        timeout=timeout,
        retry=None,
    )


async def flush(spans: list) -> None:
    if not spans:
        return
    try:
        timeout = max(0.1, min(float(os.getenv("TRACE_TIMEOUT_SECONDS", "2")), 3))
        await asyncio.wait_for(asyncio.to_thread(export, spans, timeout), timeout)
    except Exception as exc:
        from .observe import emit

        emit("telemetry.export", "failed", exc=exc)
