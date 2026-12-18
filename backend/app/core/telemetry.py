"""OpenTelemetry tracing and W3C trace-context propagation across Kafka headers."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.propagate import extract, inject
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
)

_configured = False


def configure_telemetry(
    service_name: str = "smms",
    *,
    console: bool = False,
    exporter: SpanExporter | None = None,
) -> TracerProvider:
    """Initialise the process-wide OpenTelemetry TracerProvider."""
    global _configured
    current = trace.get_tracer_provider()
    if isinstance(current, TracerProvider) and _configured:
        if exporter is not None:
            current.add_span_processor(SimpleSpanProcessor(exporter))
        return current

    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    if console:
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    _configured = True
    return provider


def get_tracer(name: str = "smms") -> trace.Tracer:
    return trace.get_tracer(name)


def current_trace_ids() -> tuple[str | None, str | None]:
    """Return `(trace_id_hex, span_id_hex)` for the active span, or `(None, None)`."""
    span = trace.get_current_span()
    ctx = span.get_span_context()
    if not ctx or not ctx.is_valid:
        return None, None
    return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"


def inject_kafka_headers() -> list[tuple[str, bytes]]:
    """Serialize the current trace context into Kafka header pairs."""
    carrier: dict[str, str] = {}
    inject(carrier)
    return [(k, v.encode("utf-8")) for k, v in carrier.items()]


def extract_kafka_context(headers: Sequence[tuple[str, bytes | None]] | None) -> Any:
    """Rebuild an OpenTelemetry Context from a Kafka message's headers."""
    carrier: dict[str, str] = {}
    for k, v in headers or ():
        if v is not None:
            carrier[k] = v.decode("utf-8", errors="replace")
    return extract(carrier)


def attach_context(ctx: Any) -> object:
    return otel_context.attach(ctx)


def detach_context(token: object) -> None:
    otel_context.detach(token)  # type: ignore[arg-type]
