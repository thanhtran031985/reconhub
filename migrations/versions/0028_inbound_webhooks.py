"""inbound_webhooks

Revision ID: 0028_inbound_webhooks
Revises: 0027_integration_flows
Create Date: 2026-12-05

Task 122 (DATA-HUB-01): Inbound Webhook Endpoint & Inbox Queue
- Tạo RECON_WEBHOOK_ENDPOINT, RECON_WEBHOOK_INBOX (tương thích SQLite & Oracle)
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.db.metadata import JsonText

revision: str = "0028_inbound_webhooks"
down_revision: Union[str, None] = "0027_integration_flows"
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

    if "RECON_WEBHOOK_ENDPOINT" not in existing:
        op.create_table(
            "RECON_WEBHOOK_ENDPOINT",
            _id_column(),
            sa.Column("CODE", sa.String(60), nullable=False),
            sa.Column("NAME", sa.String(200), nullable=False),
            sa.Column("DESCRIPTION", sa.String(500), nullable=True),
            sa.Column(
                "FLOW_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_INTEGRATION_FLOW.ID", name="fk_recon_wh_ep_flow"),
                nullable=False,
            ),
            sa.Column("AUTH_MODE", sa.String(20), nullable=False, server_default="HMAC_SHA256"),
            sa.Column("SECRET_ENC", sa.String(1000), nullable=True),
            sa.Column("SIGNATURE_HEADER", sa.String(100), nullable=False, server_default="X-Webhook-Signature"),
            sa.Column("TIMESTAMP_HEADER", sa.String(100), nullable=False, server_default="X-Webhook-Timestamp"),
            sa.Column("MAX_PAYLOAD_BYTES", sa.Integer(), nullable=False, server_default="5242880"),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("EXT_ATTRS", sa.Text(), nullable=True),
            sa.UniqueConstraint("CODE", name="uq_recon_wh_ep_code"),
            sa.CheckConstraint("AUTH_MODE IN ('HMAC_SHA256', 'BEARER_TOKEN')", name="ck_recon_wh_ep_auth"),
            sa.CheckConstraint("MAX_PAYLOAD_BYTES > 0", name="ck_recon_wh_ep_max_bytes"),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_wh_ep_active"),
        )
        op.create_index("ix_recon_wh_ep_flow", "RECON_WEBHOOK_ENDPOINT", ["FLOW_ID"])

    if "RECON_WEBHOOK_INBOX" not in existing:
        op.create_table(
            "RECON_WEBHOOK_INBOX",
            _id_column(),
            sa.Column(
                "ENDPOINT_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_WEBHOOK_ENDPOINT.ID", name="fk_recon_wh_inbox_ep"),
                nullable=False,
            ),
            sa.Column("EVENT_UID", sa.String(128), nullable=True),
            sa.Column("HEADERS_REDACTED_JSON", JsonText(), nullable=True),
            sa.Column("PAYLOAD_TEXT", sa.Text(), nullable=True),
            sa.Column("STORAGE_PATH", sa.String(500), nullable=True),
            sa.Column("SOURCE_IP", sa.String(64), nullable=True),
            sa.Column("STATUS", sa.String(20), nullable=False, server_default="PENDING"),
            sa.Column(
                "BATCH_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_INGEST_BATCH.ID", name="fk_recon_wh_inbox_batch"),
                nullable=True,
            ),
            sa.Column("ERROR_MESSAGE", sa.String(1000), nullable=True),
            sa.Column("RECEIVED_AT", sa.DateTime(), nullable=False),
            sa.Column("PROCESSED_AT", sa.DateTime(), nullable=True),
            sa.Column("RETRY_COUNT", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("LOCKED_BY", sa.String(100), nullable=True),
            sa.Column("LOCKED_AT", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("ENDPOINT_ID", "EVENT_UID", name="uq_recon_wh_inbox_ep_uid"),
            sa.CheckConstraint(
                "STATUS IN ('PENDING', 'PROCESSING', 'PROCESSED', 'FAILED', 'DUPLICATE')",
                name="ck_recon_wh_inbox_status",
            ),
        )
        op.create_index("ix_recon_wh_inbox_status_rcv", "RECON_WEBHOOK_INBOX", ["STATUS", "RECEIVED_AT"])


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())

    if "RECON_WEBHOOK_INBOX" in existing:
        op.drop_index("ix_recon_wh_inbox_status_rcv", table_name="RECON_WEBHOOK_INBOX")
        op.drop_table("RECON_WEBHOOK_INBOX")
    if "RECON_WEBHOOK_ENDPOINT" in existing:
        op.drop_index("ix_recon_wh_ep_flow", table_name="RECON_WEBHOOK_ENDPOINT")
        op.drop_table("RECON_WEBHOOK_ENDPOINT")
