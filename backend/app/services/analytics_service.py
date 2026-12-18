"""Analytics service: real metrics from the database, CSV/PDF export, and async jobs."""

from __future__ import annotations

import csv
import datetime as dt
import json
import uuid
from io import BytesIO, StringIO
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core import db
from backend.app.core.errors import NotFound
from backend.app.core.redis import get_redis
from backend.app.models import PLATFORMS, PostMetricDaily
from backend.app.repositories.analytics import AnalyticsRepository, MetricRow, SummaryRow

EXPORT_TTL_SECONDS = 3600


def engagement_rate(row: MetricRow) -> float:
    if not row.reach:
        return 0.0
    return round((row.likes + row.comments) / row.reach * 100, 2)


def platforms() -> list[dict[str, object]]:
    return [{"platform_id": i + 1, "platform_name": p} for i, p in enumerate(PLATFORMS)]


async def summary(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    platform: str | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
) -> SummaryRow:
    return await AnalyticsRepository(session, workspace_id).summary(platform, since, until)


async def posts(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    platform: str | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
) -> list[MetricRow]:
    return await AnalyticsRepository(session, workspace_id).posts(platform, since, until)


async def post_details(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    post_identifier: str,
) -> tuple[MetricRow, list[PostMetricDaily]]:
    repo = AnalyticsRepository(session, workspace_id)
    row = await repo.post_by_identifier(post_identifier)
    if row is None:
        raise NotFound("Analytics data not found for this post.")
    history = await repo.daily_history(post_identifier)
    return row, history


async def trending(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    days: int = 30,
    limit: int = 5,
    platform: str | None = None,
) -> list[MetricRow]:
    return await AnalyticsRepository(session, workspace_id).trending(
        days=days, limit=limit, platform=platform
    )


def render_csv(rows: list[MetricRow]) -> str:
    out = StringIO()
    writer = csv.writer(out)
    writer.writerow(["Post ID", "Platform", "Likes", "Comments", "Shares", "Reach", "Date"])
    for r in rows:
        writer.writerow(
            [
                r.platform_post_id,
                r.platform,
                r.likes,
                r.comments,
                r.shares,
                r.reach,
                r.published_at.date().isoformat(),
            ]
        )
    return out.getvalue()


def render_pdf(rows: list[MetricRow]) -> bytes:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter)
    pdf.setFont("Helvetica", 12)
    y = 750
    pdf.drawString(50, 770, "Analytics Report")
    if not rows:
        pdf.drawString(50, y, "No published posts found in this date range.")
    for r in rows:
        line = (
            f"{r.platform_post_id[:24]} | {r.platform} | "
            f"Likes={r.likes} | Comments={r.comments} | Reach={r.reach}"
        )
        pdf.drawString(50, y, line)
        y -= 18
        if y < 50:
            pdf.showPage()
            pdf.setFont("Helvetica", 12)
            y = 750
    pdf.save()
    return buffer.getvalue()


async def export_csv(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    platform: str | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
) -> str:
    rows = await posts(session, workspace_id, platform, since, until)
    return render_csv(rows)


async def export_pdf(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    platform: str | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
) -> bytes:
    rows = await posts(session, workspace_id, platform, since, until)
    return render_pdf(rows)


def _job_key(workspace_id: uuid.UUID, job_id: uuid.UUID) -> str:
    return f"smms:analytics:export:{workspace_id}:{job_id}"


def _payload_key(workspace_id: uuid.UUID, job_id: uuid.UUID) -> str:
    return f"smms:analytics:export_data:{workspace_id}:{job_id}"


async def create_export_job(
    workspace_id: uuid.UUID,
    fmt: Literal["csv", "pdf"],
) -> uuid.UUID:
    job_id = uuid.uuid4()
    meta = json.dumps({"status": "pending", "format": fmt, "error": None})
    await get_redis().set(_job_key(workspace_id, job_id), meta, ex=EXPORT_TTL_SECONDS)
    return job_id


async def run_export_job(
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    fmt: Literal["csv", "pdf"],
    platform: str | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
) -> None:
    """Background task: queries real metrics, builds CSV/PDF, stores result in Redis."""
    redis = get_redis()
    try:
        async with db.get_session_factory()() as session:
            rows = await posts(session, workspace_id, platform, since, until)
        if fmt == "csv":
            data = render_csv(rows).encode("utf-8")
        else:
            data = render_pdf(rows)
        await redis.set(
            _payload_key(workspace_id, job_id),
            data.hex(),
            ex=EXPORT_TTL_SECONDS,
        )
        await redis.set(
            _job_key(workspace_id, job_id),
            json.dumps({"status": "ready", "format": fmt, "error": None}),
            ex=EXPORT_TTL_SECONDS,
        )
    except Exception as e:
        await redis.set(
            _job_key(workspace_id, job_id),
            json.dumps({"status": "failed", "format": fmt, "error": str(e)}),
            ex=EXPORT_TTL_SECONDS,
        )


async def get_export_job(workspace_id: uuid.UUID, job_id: uuid.UUID) -> dict[str, str | None]:
    raw = await get_redis().get(_job_key(workspace_id, job_id))
    if raw is None:
        raise NotFound("Export job not found or expired.")
    return dict(json.loads(raw))


async def get_export_bytes(
    workspace_id: uuid.UUID, job_id: uuid.UUID
) -> tuple[Literal["csv", "pdf"], bytes]:
    job = await get_export_job(workspace_id, job_id)
    if job["status"] != "ready":
        raise NotFound("Export file is not ready yet.")
    raw_hex = await get_redis().get(_payload_key(workspace_id, job_id))
    if raw_hex is None:
        raise NotFound("Export file expired.")
    fmt: Literal["csv", "pdf"] = "pdf" if job["format"] == "pdf" else "csv"
    return fmt, bytes.fromhex(raw_hex)
