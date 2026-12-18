"""Request and response schemas for analytics."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Literal

from backend.app.schemas.common import Platform, Schema

Source = Literal["real"]


class AnalyticsPlatform(Schema):
    platform_id: int
    platform_name: str


class AnalyticsSummary(Schema):
    source: Source = "real"
    total_likes: int
    total_comments: int
    total_shares: int
    total_reach: int
    total_posts: int


class AnalyticsPost(Schema):
    post_identifier: str
    post_id: uuid.UUID
    post_date: dt.datetime
    platform_name: str
    likes_count: int
    comments_count: int
    shares_count: int
    reach: int
    engagement_rate: float
    content_summary: str


class TrendingPost(Schema):
    post_identifier: str
    platform: str
    likes: int
    comments: int
    reach: int
    engagement_rate: float
    content_summary: str


class PostMetrics(Schema):
    likes: int
    comments: int
    shares: int
    reach: int
    engagement_rate: float


class DailyMetricPoint(Schema):
    metric_date: dt.date
    likes: int
    comments: int
    shares: int
    reach: int


class AnalyticsPostDetails(Schema):
    source: Source = "real"
    post_identifier: str
    platform: str
    summary: str
    date: dt.datetime
    metrics: PostMetrics
    history: list[DailyMetricPoint] = []


class ExportRequest(Schema):
    format: Literal["csv", "pdf"] = "csv"
    platform: Platform | None = None
    since: dt.date | None = None
    until: dt.date | None = None


class ExportJobOut(Schema):
    job_id: uuid.UUID
    status: Literal["pending", "ready", "failed"]
    format: Literal["csv", "pdf"]
    download_url: str | None = None
    error: str | None = None
