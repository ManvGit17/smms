"""Prometheus metrics for the API, publishing pipeline, and Kafka consumers."""

from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

HTTP_REQUESTS = Counter(
    "smms_http_requests_total",
    "Total HTTP requests served by the API",
    labelnames=("method", "path", "status"),
)

HTTP_DURATION = Histogram(
    "smms_http_request_duration_seconds",
    "HTTP request duration in seconds",
    labelnames=("method", "path"),
)

PUBLISH_ATTEMPTS = Counter(
    "smms_publish_attempts_total",
    "Total publish attempts by platform and outcome",
    labelnames=("platform", "outcome"),
)

PUBLISH_LATENCY = Histogram(
    "smms_publish_latency_seconds",
    "Latency from scheduled/queued time to publish completion",
    labelnames=("platform",),
    buckets=(0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0, 300.0),
)

PUBLISH_RETRIES = Counter(
    "smms_publish_retries_total",
    "Publish retries scheduled due to transient failures or deferrals",
    labelnames=("platform", "reason"),
)

PUBLISH_DLQ = Counter(
    "smms_publish_dlq_total",
    "Messages sent to the dead-letter topic",
    labelnames=("reason",),
)

OUTBOX_RELAYED = Counter(
    "smms_outbox_relayed_total",
    "Outbox messages published to Kafka",
    labelnames=("topic",),
)

KAFKA_CONSUMER_LAG = Gauge(
    "smms_kafka_consumer_lag",
    "Estimated consumer lag per topic/partition",
    labelnames=("topic", "group", "partition"),
)


def metrics_bytes() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
