"""Observability tests: OpenTelemetry trace propagation, JSON logs, Prometheus metrics, worker health."""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.request

from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from backend.app.core.logging import JsonFormatter, post_id_var, request_id_var
from backend.app.core.telemetry import (
    attach_context,
    configure_telemetry,
    detach_context,
    extract_kafka_context,
    get_tracer,
)
from backend.app.pipeline.queueing import add_outbox
from backend.app.pipeline.relay import relay_once
from backend.app.services import account_service, post_service
from backend.app.workers.health_server import start_worker_health_server
from tests.conftest import API


class _CapturingProducer:
    def __init__(self) -> None:
        self.messages: list[tuple[str, bytes, bytes, list[tuple[str, bytes]]]] = []

    async def send_and_wait(
        self,
        topic: str,
        value: bytes,
        key: bytes,
        headers: list[tuple[str, bytes]] | None = None,
    ) -> None:
        self.messages.append((topic, value, key, headers or []))


async def test_metrics_endpoint_exposes_prometheus_text(client, make_user, login_as) -> None:
    await login_as(await make_user())
    await client.get(f"{API}/posts")
    resp = await client.get("/metrics")
    assert resp.status_code == 200
    assert "smms_http_requests_total" in resp.text


def test_structured_json_formatter_includes_request_post_and_trace_ids() -> None:
    exporter = InMemorySpanExporter()
    configure_telemetry("smms-test", exporter=exporter)
    tracer = get_tracer("test")

    req_tok = request_id_var.set("req-123")
    post_tok = post_id_var.set("post-456")
    try:
        with tracer.start_as_current_span("json-log-test"):
            rec = logging.LogRecord("smms.test", logging.INFO, __file__, 1, "hello", (), None)
            rec.request_id = request_id_var.get()
            rec.post_id = post_id_var.get()
            rec.trace_id = "0" * 32
            rec.span_id = "0" * 16
            parsed = json.loads(JsonFormatter().format(rec))
            assert parsed["request_id"] == "req-123"
            assert parsed["post_id"] == "post-456"
            assert parsed["trace_id"] == "0" * 32
            assert parsed["message"] == "hello"
    finally:
        post_id_var.reset(post_tok)
        request_id_var.reset(req_tok)


async def test_single_trace_crosses_outbox_relay_and_kafka_headers(db_session, make_user) -> None:
    exporter = InMemorySpanExporter()
    configure_telemetry("smms-test", exporter=exporter)
    exporter.clear()
    tracer = get_tracer("test.e2e")

    owner = await make_user()
    acc = await account_service.connect_account(
        db_session, owner.workspace_id, owner.user_id, "Facebook", "otel-fb", "OTel FB"
    )
    post = await post_service.create_draft(
        db_session, owner.workspace_id, owner.user_id, "OTel", "traced", [acc.id]
    )

    with tracer.start_as_current_span("http.publish") as root_span:
        root_trace_id = root_span.get_span_context().trace_id
        add_outbox(
            db_session,
            "smms.publish.requested",
            str(acc.id),
            {"post_id": str(post.id)},
        )
        await db_session.flush()

    producer = _CapturingProducer()
    sent = await relay_once(db_session, producer)
    assert sent >= 1
    _, _, _, kafka_headers = producer.messages[-1]
    assert any(k == "traceparent" for k, _ in kafka_headers)

    ctx = extract_kafka_context(kafka_headers)
    token = attach_context(ctx)
    try:
        with tracer.start_as_current_span("publisher.handle"):
            with tracer.start_as_current_span("results.apply"):
                pass
    finally:
        detach_context(token)

    spans = exporter.get_finished_spans()
    names = {s.name for s in spans}
    assert {"http.publish", "outbox.relay", "publisher.handle", "results.apply"} <= names
    assert all(s.context.trace_id == root_trace_id for s in spans)


async def test_worker_health_and_metrics_server() -> None:
    srv = await start_worker_health_server(0)
    assert srv is None

    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    srv = await start_worker_health_server(port)
    assert srv is not None
    try:

        def _fetch(path: str) -> tuple[int, bytes]:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as r:
                return r.status, r.read()

        code, body = await asyncio.to_thread(_fetch, "/health")
        assert code == 200 and b"ok" in body
        code_m, body_m = await asyncio.to_thread(_fetch, "/metrics")
        assert code_m == 200 and b"smms_http_requests_total" in body_m
    finally:
        srv.close()
        await srv.wait_closed()
