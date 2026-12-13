"""oauth tokens, real platform names, account status, and platform_url

Revision ID: d4e5f6a7b8c9
Revises: c44e2fc486b4
Create Date: 2026-11-27 20:05:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "c44e2fc486b4"
branch_labels: Union[Sequence[str], None] = None
depends_on: Union[Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "oauth_tokens",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("social_account_id", sa.Uuid(), nullable=False),
        sa.Column("key_id", sa.String(length=64), nullable=False),
        sa.Column("wrapped_dek", sa.LargeBinary(), nullable=False),
        sa.Column("access_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("refresh_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["social_account_id"],
            ["social_accounts.id"],
            name=op.f("fk_oauth_tokens_social_account_id_social_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_oauth_tokens")),
        sa.UniqueConstraint("social_account_id", name=op.f("uq_oauth_tokens_social_account_id")),
    )

    op.add_column(
        "social_accounts",
        sa.Column(
            "status",
            sa.Enum(
                "connected",
                "needs_reauth",
                name="account_status",
                native_enum=False,
                create_constraint=True,
                length=24,
            ),
            server_default="connected",
            nullable=False,
        ),
    )
    op.add_column(
        "social_accounts",
        sa.Column("instance_url", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "social_accounts",
        sa.Column("needs_reauth_reason", sa.Text(), nullable=True),
    )
    op.add_column(
        "post_targets",
        sa.Column("platform_url", sa.String(length=512), nullable=True),
    )

    op.drop_constraint(op.f("ck_social_accounts_platform"), "social_accounts", type_="check")
    op.create_check_constraint(
        op.f("ck_social_accounts_platform"),
        "social_accounts",
        "platform IN ('Facebook','Twitter','Instagram','LinkedIn','Mastodon','Bluesky')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM social_accounts WHERE platform IN ('Mastodon', 'Bluesky')")
    op.drop_constraint(op.f("ck_social_accounts_platform"), "social_accounts", type_="check")
    op.create_check_constraint(
        op.f("ck_social_accounts_platform"),
        "social_accounts",
        "platform IN ('Facebook','Twitter','Instagram','LinkedIn')",
    )
    op.drop_column("post_targets", "platform_url")
    op.drop_column("social_accounts", "needs_reauth_reason")
    op.drop_column("social_accounts", "instance_url")
    op.drop_column("social_accounts", "status")
    op.drop_table("oauth_tokens")
