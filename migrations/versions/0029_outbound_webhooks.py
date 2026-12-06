"""outbound_webhooks

Revision ID: 0029_outbound_webhooks
Revises: 0028_inbound_webhooks
Create Date: 2026-12-05

Task 123 (DATA-HUB-01): Outbound Webhook Subscription & Outbox Queue
- Tạo RECON_WEBHOOK_SUBSCRIPTION, RECON_WEBHOOK_OUTBOX (tương thích SQLite & Oracle)
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.db.metadata import JsonText

revision: str = "0029_outbound_webhooks"
down_revision: Union[str, None] = "0028_inbound_webhooks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _id_column() -> sa.Column[int]:
    return sa.Column(
        "ID",
        sa.BigInteger().with_variant(sa.Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())

    if "RECON_WEBHOOK_SUBSCRIPTION" not in existing:
        op.create_table(
            "RECON_WEBHOOK_SUBSCRIPTION",
            _id_column(),
            sa.Column("CODE", sa.String(60), nullable=False),
            sa.Column("NAME", sa.String(200), nullable=False),
            sa.Column("DESCRIPTION", sa.String(500), nullable=True),
            sa.Column("TARGET_URL", sa.String(1000), nullable=False),
            sa.Column("SECRET_ENC", sa.String(1000), nullable=True),
            sa.Column("EVENTS_JSON", JsonText(), nullable=False),
            sa.Column("FILTER_JSON", JsonText(), nullable=True),
            sa.Column("TIMEOUT_SEC", sa.Integer(), nullable=False, server_default="10"),
            sa.Column("MAX_RETRIES", sa.Integer(), nullable=False, server_default="5"),
            sa.Column("ALLOW_PRIVATE_NET", sa.String(1), nullable=False, server_default="N"),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("EXT_ATTRS", sa.Text(), nullable=True),
            sa.UniqueConstraint("CODE", name="uq_recon_wh_sub_code"),
            sa.CheckConstraint("TIMEOUT_SEC BETWEEN 1 AND 120", name="ck_recon_wh_sub_timeout"),
            sa.CheckConstraint("MAX_RETRIES BETWEEN 0 AND 10", name="ck_recon_wh_sub_retries"),
            sa.CheckConstraint("ALLOW_PRIVATE_NET IN ('Y', 'N')", name="ck_recon_wh_sub_privnet"),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_wh_sub_active"),
        )

    if "RECON_WEBHOOK_OUTBOX" not in existing:
        op.create_table(
            "RECON_WEBHOOK_OUTBOX",
            _id_column(),
            sa.Column(
                "SUBSCRIPTION_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_WEBHOOK_SUBSCRIPTION.ID", name="fk_recon_wh_outbox_sub"),
                nullable=False,
            ),
            sa.Column("EVENT_TYPE", sa.String(60), nullable=False),
            sa.Column("EVENT_KEY", sa.String(120), nullable=True),
            sa.Column("PAYLOAD_JSON", JsonText(), nullable=False),
            sa.Column("STATUS", sa.String(20), nullable=False, server_default="PENDING"),
            sa.Column("ATTEMPT_COUNT", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("NEXT_RETRY_AT", sa.DateTime(), nullable=True),
            sa.Column("LAST_HTTP_STATUS", sa.Integer(), nullable=True),
            sa.Column("LAST_RESPONSE_SNIPPET", sa.String(1000), nullable=True),
            sa.Column("LAST_ERROR", sa.String(1000), nullable=True),
            sa.Column("LOCKED_BY", sa.String(100), nullable=True),
            sa.Column("LOCKED_AT", sa.DateTime(), nullable=True),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("DELIVERED_AT", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "STATUS IN ('PENDING', 'SENDING', 'DELIVERED', 'DEAD_LETTER')",
                name="ck_recon_wh_outbox_status",
            ),
        )
        op.create_index("ix_recon_wh_outbox_status_next", "RECON_WEBHOOK_OUTBOX", ["STATUS", "NEXT_RETRY_AT"])
        op.create_index("ix_recon_wh_outbox_sub_created", "RECON_WEBHOOK_OUTBOX", ["SUBSCRIPTION_ID", "CREATED_AT"])


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())

    if "RECON_WEBHOOK_OUTBOX" in existing:
        op.drop_index("ix_recon_wh_outbox_sub_created", table_name="RECON_WEBHOOK_OUTBOX")
        op.drop_index("ix_recon_wh_outbox_status_next", table_name="RECON_WEBHOOK_OUTBOX")
        op.drop_table("RECON_WEBHOOK_OUTBOX")
    if "RECON_WEBHOOK_SUBSCRIPTION" in existing:
        op.drop_table("RECON_WEBHOOK_SUBSCRIPTION")
