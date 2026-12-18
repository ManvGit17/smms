"""add post_metrics (partitioned by month) and post_metrics_daily

Revision ID: a1b2c3d4e5f6
Revises: c44e2fc486b4
Create Date: 2026-11-27 15:50:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, None] = "c44e2fc486b4"
branch_labels: Union[Sequence[str], None] = None
depends_on: Union[Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "post_metrics",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("collected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("platform_post_id", sa.String(length=255), nullable=False),
        sa.Column("likes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("comments", sa.Integer(), server_default="0", nullable=False),
        sa.Column("shares", sa.Integer(), server_default="0", nullable=False),
        sa.Column("reach", sa.Integer(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("id", "collected_at", name=op.f("pk_post_metrics")),
        sa.UniqueConstraint("platform_post_id", "collected_at", name="uq_post_metrics_ppid_at"),
        postgresql_partition_by="RANGE (collected_at)",
    )
    op.create_index("ix_post_metrics_ppid_at", "post_metrics", ["platform_post_id", "collected_at"])
    op.create_index(
        op.f("ix_post_metrics_platform_post_id"),
        "post_metrics",
        ["platform_post_id"],
        unique=False,
    )

    # Child partitions live in `partitions` so `public` keeps only mapped tables.
    op.execute("CREATE SCHEMA IF NOT EXISTS partitions")
    for year, month, next_year, next_month in (
        (2026, 10, 2026, 11),
        (2026, 11, 2026, 12),
        (2026, 12, 2027, 1),
        (2027, 1, 2027, 2),
        (2027, 2, 2027, 3),
        (2027, 3, 2027, 4),
    ):
        op.execute(
            f"CREATE TABLE partitions.post_metrics_{year}_{month:02d} "
            f"PARTITION OF public.post_metrics "
            f"FOR VALUES FROM ('{year}-{month:02d}-01T00:00:00Z') "
            f"TO ('{next_year}-{next_month:02d}-01T00:00:00Z')"
        )
    op.execute(
        "CREATE TABLE partitions.post_metrics_default PARTITION OF public.post_metrics DEFAULT"
    )

    op.create_table(
        "post_metrics_daily",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("platform_post_id", sa.String(length=255), nullable=False),
        sa.Column("metric_date", sa.Date(), nullable=False),
        sa.Column("likes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("comments", sa.Integer(), server_default="0", nullable=False),
        sa.Column("shares", sa.Integer(), server_default="0", nullable=False),
        sa.Column("reach", sa.Integer(), server_default="0", nullable=False),
        sa.Column("snapshot_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_metrics_daily")),
        sa.UniqueConstraint(
            "platform_post_id", "metric_date", name="uq_post_metrics_daily_ppid_date"
        ),
    )
    op.create_index(
        "ix_post_metrics_daily_ppid_date",
        "post_metrics_daily",
        ["platform_post_id", "metric_date"],
    )
    op.create_index(
        op.f("ix_post_metrics_daily_platform_post_id"),
        "post_metrics_daily",
        ["platform_post_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_post_metrics_daily_platform_post_id"), table_name="post_metrics_daily")
    op.drop_index("ix_post_metrics_daily_ppid_date", table_name="post_metrics_daily")
    op.drop_table("post_metrics_daily")
    op.drop_index(op.f("ix_post_metrics_platform_post_id"), table_name="post_metrics")
    op.drop_index("ix_post_metrics_ppid_at", table_name="post_metrics")
    op.drop_table("post_metrics")
    op.execute("DROP SCHEMA IF EXISTS partitions CASCADE")
