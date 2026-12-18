"""Analytics router: real metrics collected via Kafka."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, Response, status

from backend.app.api.deps import SessionDep, require
from backend.app.core.pagination import MAX_LIMIT
from backend.app.core.permissions import Permission
from backend.app.core.principal import Principal
from backend.app.schemas.analytics import (
    AnalyticsPlatform,
    AnalyticsPost,
    AnalyticsPostDetails,
    AnalyticsSummary,
    DailyMetricPoint,
    ExportJobOut,
    ExportRequest,
    PostMetrics,
    TrendingPost,
)
from backend.app.schemas.common import Page, Platform, error_responses
from backend.app.services import analytics_service

router = APIRouter(prefix="/analytics", tags=["analytics"])

Analyst = Annotated[Principal, require(Permission.VIEW_ANALYTICS)]
PlatformFilter = Annotated[Platform | None, Query(description="Filter by platform")]
DateFilter = Annotated[dt.date | None, Query(description="ISO date (UTC), inclusive")]


@router.get(
    "/platforms",
    response_model=Page[AnalyticsPlatform],
    summary="Platforms with analytics",
    responses=error_responses(401, 403),
)
async def list_platforms(_: Analyst) -> Page[AnalyticsPlatform]:
    items = [AnalyticsPlatform(**p) for p in analytics_service.platforms()]
    return Page[AnalyticsPlatform](items=items, next_cursor=None)


@router.get(
    "/summary",
    response_model=AnalyticsSummary,
    summary="Totals for published posts",
    responses=error_responses(401, 403, 422),
)
async def get_summary(
    principal: Analyst,
    session: SessionDep,
    platform: PlatformFilter = None,
    since: DateFilter = None,
    until: DateFilter = None,
) -> AnalyticsSummary:
    row = await analytics_service.summary(session, principal.workspace_id, platform, since, until)
    return AnalyticsSummary(
        source="real",
        total_likes=row.total_likes,
        total_comments=row.total_comments,
        total_shares=row.total_shares,
        total_reach=row.total_reach,
        total_posts=row.total_posts,
    )


@router.get(
    "/posts",
    response_model=Page[AnalyticsPost],
    summary="Per-post metrics",
    responses=error_responses(401, 403, 422),
)
async def list_post_metrics(
    principal: Analyst,
    session: SessionDep,
    platform: PlatformFilter = None,
    since: DateFilter = None,
    until: DateFilter = None,
) -> Page[AnalyticsPost]:
    rows = await analytics_service.posts(session, principal.workspace_id, platform, since, until)
    items = [
        AnalyticsPost(
            post_identifier=r.platform_post_id,
            post_id=r.post_id,
            post_date=r.published_at,
            platform_name=r.platform,
            likes_count=r.likes,
            comments_count=r.comments,
            shares_count=r.shares,
            reach=r.reach,
            engagement_rate=analytics_service.engagement_rate(r),
            content_summary=r.content_summary,
        )
        for r in rows
    ]
    return Page[AnalyticsPost](items=items, next_cursor=None)


@router.get(
    "/posts/{post_identifier}",
    response_model=AnalyticsPostDetails,
    summary="One post's metrics and daily history",
    responses=error_responses(401, 403, 404),
)
async def get_post_metrics(
    post_identifier: str, principal: Analyst, session: SessionDep
) -> AnalyticsPostDetails:
    row, history = await analytics_service.post_details(
        session, principal.workspace_id, post_identifier
    )
    return AnalyticsPostDetails(
        source="real",
        post_identifier=row.platform_post_id,
        platform=row.platform,
        summary=row.content_summary,
        date=row.published_at,
        metrics=PostMetrics(
            likes=row.likes,
            comments=row.comments,
            shares=row.shares,
            reach=row.reach,
            engagement_rate=analytics_service.engagement_rate(row),
        ),
        history=[
            DailyMetricPoint(
                metric_date=h.metric_date,
                likes=h.likes,
                comments=h.comments,
                shares=h.shares,
                reach=h.reach,
            )
            for h in history
        ],
    )


@router.get(
    "/trending",
    response_model=Page[TrendingPost],
    summary="Highest engagement in the last N days",
    responses=error_responses(401, 403, 422),
)
async def get_trending(
    principal: Analyst,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 5,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
    platform: PlatformFilter = None,
) -> Page[TrendingPost]:
    rows = await analytics_service.trending(
        session, principal.workspace_id, days=days, limit=limit, platform=platform
    )
    items = [
        TrendingPost(
            post_identifier=r.platform_post_id,
            platform=r.platform,
            likes=r.likes,
            comments=r.comments,
            reach=r.reach,
            engagement_rate=analytics_service.engagement_rate(r),
            content_summary=r.content_summary,
        )
        for r in rows
    ]
    return Page[TrendingPost](items=items, next_cursor=None)


@router.get(
    "/export.csv",
    summary="Download per-post metrics as CSV",
    response_class=Response,
    responses={
        200: {"content": {"text/csv": {}}, "description": "CSV file"},
        **error_responses(401, 403, 422),
    },
)
async def export_csv(
    principal: Analyst,
    session: SessionDep,
    platform: PlatformFilter = None,
    since: DateFilter = None,
    until: DateFilter = None,
) -> Response:
    data = await analytics_service.export_csv(
        session, principal.workspace_id, platform, since, until
    )
    return Response(
        data,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=analytics.csv"},
    )


@router.get(
    "/export.pdf",
    summary="Download per-post metrics as PDF",
    response_class=Response,
    responses={
        200: {"content": {"application/pdf": {}}, "description": "PDF file"},
        **error_responses(401, 403, 422),
    },
)
async def export_pdf(
    principal: Analyst,
    session: SessionDep,
    platform: PlatformFilter = None,
    since: DateFilter = None,
    until: DateFilter = None,
) -> Response:
    data = await analytics_service.export_pdf(
        session, principal.workspace_id, platform, since, until
    )
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=analytics.pdf"},
    )


@router.post(
    "/exports",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ExportJobOut,
    summary="Start a background analytics export (for large date ranges)",
    responses=error_responses(401, 403, 422),
)
async def start_export(
    body: ExportRequest,
    background: BackgroundTasks,
    principal: Analyst,
) -> ExportJobOut:
    job_id = await analytics_service.create_export_job(principal.workspace_id, body.format)
    background.add_task(
        analytics_service.run_export_job,
        principal.workspace_id,
        job_id,
        body.format,
        body.platform,
        body.since,
        body.until,
    )
    return ExportJobOut(job_id=job_id, status="pending", format=body.format)


@router.get(
    "/exports/{job_id}",
    response_model=ExportJobOut,
    summary="Check status of a background analytics export",
    responses=error_responses(401, 403, 404),
)
async def get_export_status(job_id: uuid.UUID, principal: Analyst) -> ExportJobOut:
    job = await analytics_service.get_export_job(principal.workspace_id, job_id)
    fmt = "pdf" if job["format"] == "pdf" else "csv"
    st = job["status"]
    status_val = "ready" if st == "ready" else ("failed" if st == "failed" else "pending")
    return ExportJobOut(
        job_id=job_id,
        status=status_val,
        format=fmt,
        download_url=(
            f"/api/v1/analytics/exports/{job_id}/download" if status_val == "ready" else None
        ),
        error=job.get("error"),
    )


@router.get(
    "/exports/{job_id}/download",
    summary="Download a completed background analytics export",
    response_class=Response,
    responses={
        200: {"content": {"text/csv": {}, "application/pdf": {}}, "description": "Export file"},
        **error_responses(401, 403, 404),
    },
)
async def download_export(job_id: uuid.UUID, principal: Analyst) -> Response:
    fmt, data = await analytics_service.get_export_bytes(principal.workspace_id, job_id)
    media_type = "application/pdf" if fmt == "pdf" else "text/csv"
    return Response(
        data,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename=analytics.{fmt}"},
    )
