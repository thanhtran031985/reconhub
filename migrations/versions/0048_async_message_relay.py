"""async_message_relay

Revision ID: 0048_async_message_relay
Revises: 0047_ai_analyst_verified_queries
Create Date: 2026-12-16

Task 1014: Bổ sung 4 bảng Async Message Relay (RECON_RELAY_ROUTE,
RECON_RELAY_MESSAGE, RECON_RELAY_HOP_LOG, RECON_RELAY_HEALTH_LOG).
Tương thích SQLite batch mode và Oracle (DB-002).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0048_async_message_relay"
down_revision: str | None = "0047_ai_analyst_verified_queries"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _has_index(insp: sa.Inspector, table_name: str, index_name: str) -> bool:
    existing = {str(ix.get("name") or "").upper() for ix in insp.get_indexes(table_name)}
    return index_name.upper() in existing


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = {str(t).upper() for t in insp.get_table_names()}

    if "RECON_RELAY_ROUTE" not in tables:
        op.create_table(
            "RECON_RELAY_ROUTE",
            sa.Column(
                "ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                primary_key=True,
                autoincrement=True,
            ),
            sa.Column("CODE", sa.String(64), nullable=False),
            sa.Column("NAME", sa.String(200), nullable=False),
            sa.Column("DESCRIPTION", sa.Text(), nullable=True),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="N"),
            sa.Column("IS_MOCK_ROUTE", sa.String(1), nullable=False, server_default="N"),
            sa.Column("A_AUTH_MODE", sa.String(24), nullable=False, server_default="HMAC_SHA256"),
            sa.Column("A_SECRET_ENC", sa.Text(), nullable=True),
            sa.Column("A_SIGNATURE_HEADER", sa.String(80), nullable=False, server_default="X-ReconHub-Signature"),
            sa.Column("A_TIMESTAMP_HEADER", sa.String(80), nullable=False, server_default="X-ReconHub-Timestamp"),
            sa.Column("MAX_PAYLOAD_BYTES", sa.Integer(), nullable=False, server_default="5242880"),
            sa.Column(
                "B_CONNECTOR_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_API_CONNECTOR.ID", ondelete="SET NULL", name="fk_relay_rt_b_conn"),
                nullable=True,
            ),
            sa.Column("B_TARGET_URL", sa.String(500), nullable=False),
            sa.Column("B_HTTP_METHOD", sa.String(10), nullable=False, server_default="POST"),
            sa.Column("B_AUTH_TYPE", sa.String(24), nullable=False, server_default="NONE"),
            sa.Column("B_AUTH_CONFIG_ENC", sa.Text(), nullable=True),
            sa.Column("B_CUSTOM_HEADERS_ENC", sa.Text(), nullable=True),
            sa.Column("B_TIMEOUT_SEC", sa.Integer(), nullable=False, server_default="15"),
            sa.Column("B_ACK_REF_PATH", sa.String(120), nullable=True),
            sa.Column("B_CALLBACK_EMBED_MODE", sa.String(16), nullable=False, server_default="JSON_BODY"),
            sa.Column("B_CALLBACK_URL_KEY", sa.String(120), nullable=False, server_default="callback.url"),
            sa.Column("B_CALLBACK_TOKEN_KEY", sa.String(120), nullable=False, server_default="callback.token"),
            sa.Column("B_CORRELATION_KEY", sa.String(120), nullable=False, server_default="callback.correlation_id"),
            sa.Column("B_CALLBACK_AUTH_MODE", sa.String(24), nullable=False, server_default="TOKEN_ONLY"),
            sa.Column("B_CALLBACK_SECRET_ENC", sa.Text(), nullable=True),
            sa.Column("B_WAIT_TIMEOUT_SEC", sa.Integer(), nullable=False, server_default="300"),
            sa.Column("B_LATE_CALLBACK_POLICY", sa.String(24), nullable=False, server_default="ACCEPT_AND_DELIVER"),
            sa.Column("A_TO_B_PAYLOAD_MODE", sa.String(24), nullable=False, server_default="PASSTHROUGH"),
            sa.Column("A_TO_B_PAYLOAD_TPL", sa.Text(), nullable=True),
            sa.Column("B_TO_A_PAYLOAD_MODE", sa.String(24), nullable=False, server_default="PASSTHROUGH"),
            sa.Column("B_TO_A_PAYLOAD_TPL", sa.Text(), nullable=True),
            sa.Column("A_PUSH_ENABLED", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("A_CALLBACK_URL", sa.String(500), nullable=True),
            sa.Column("A_REPLY_URL_ALLOWLIST", sa.Text(), nullable=True),
            sa.Column("A_PUSH_AUTH_TYPE", sa.String(24), nullable=False, server_default="NONE"),
            sa.Column("A_PUSH_AUTH_CONFIG_ENC", sa.Text(), nullable=True),
            sa.Column("A_PUSH_SECRET_ENC", sa.Text(), nullable=True),
            sa.Column("A_PUSH_TIMEOUT_SEC", sa.Integer(), nullable=False, server_default="15"),
            sa.Column("ALLOW_PRIVATE_NET", sa.String(1), nullable=False, server_default="N"),
            sa.Column("MAX_RETRIES", sa.Integer(), nullable=False, server_default="5"),
            sa.Column("A_HEALTH_URL", sa.String(500), nullable=True),
            sa.Column("B_HEALTH_URL", sa.String(500), nullable=True),
            sa.Column("HB_INTERVAL_SEC", sa.Integer(), nullable=False, server_default="60"),
            sa.Column("CB_FAIL_THRESHOLD", sa.Integer(), nullable=False, server_default="3"),
            sa.Column("CB_OPEN_SECONDS", sa.Integer(), nullable=False, server_default="60"),
            sa.Column("RETENTION_WARN_DAYS", sa.Integer(), nullable=False, server_default="30"),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("CREATED_BY", sa.String(80), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(80), nullable=True),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("CODE", name="uq_relay_route_code"),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_relay_rt_active"),
            sa.CheckConstraint("IS_MOCK_ROUTE IN ('Y', 'N')", name="ck_relay_rt_mock"),
            sa.CheckConstraint("A_PUSH_ENABLED IN ('Y', 'N')", name="ck_relay_rt_push"),
            sa.CheckConstraint("ALLOW_PRIVATE_NET IN ('Y', 'N')", name="ck_relay_rt_priv"),
        )
        op.create_index("ix_relay_rt_active", "RECON_RELAY_ROUTE", ["IS_ACTIVE"])
    elif not _has_index(insp, "RECON_RELAY_ROUTE", "ix_relay_rt_active"):
        op.create_index("ix_relay_rt_active", "RECON_RELAY_ROUTE", ["IS_ACTIVE"])

    if "RECON_RELAY_MESSAGE" not in tables:
        op.create_table(
            "RECON_RELAY_MESSAGE",
            sa.Column(
                "ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                primary_key=True,
                autoincrement=True,
            ),
            sa.Column(
                "ROUTE_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_RELAY_ROUTE.ID", ondelete="CASCADE", name="fk_relay_msg_route"),
                nullable=False,
            ),
            sa.Column("CORRELATION_ID", sa.String(64), nullable=False),
            sa.Column("IDEMPOTENCY_KEY", sa.String(128), nullable=False),
            sa.Column("EXTERNAL_REF", sa.String(128), nullable=True),
            sa.Column("OVERALL_STATUS", sa.String(32), nullable=False, server_default="ACCEPTED"),
            sa.Column("B_STATUS", sa.String(32), nullable=False, server_default="PENDING_SEND"),
            sa.Column("A_PUSH_STATUS", sa.String(32), nullable=False, server_default="NOT_READY"),
            sa.Column("CALLBACK_TOKEN_HASH", sa.String(64), nullable=True),
            sa.Column("CALLBACK_TOKEN_USED_AT", sa.DateTime(), nullable=True),
            sa.Column("CALLBACK_TOKEN_EXP_AT", sa.DateTime(), nullable=True),
            sa.Column("B_ACK_REF", sa.String(128), nullable=True),
            sa.Column("B_ACK_AT", sa.DateTime(), nullable=True),
            sa.Column("B_DEADLINE_AT", sa.DateTime(), nullable=True),
            sa.Column("B_CALLBACK_AT", sa.DateTime(), nullable=True),
            sa.Column("REPLY_TO_URL", sa.String(500), nullable=True),
            sa.Column("REQ_PAYLOAD_TEXT", sa.Text(), nullable=True),
            sa.Column("REQ_STORAGE_PATH", sa.String(500), nullable=True),
            sa.Column("REQ_PAYLOAD_SHA256", sa.String(64), nullable=True),
            sa.Column("REQ_PAYLOAD_BYTES", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("REQ_HEADERS_JSON", sa.Text(), nullable=True),
            sa.Column("RES_PAYLOAD_TEXT", sa.Text(), nullable=True),
            sa.Column("RES_STORAGE_PATH", sa.String(500), nullable=True),
            sa.Column("RES_PAYLOAD_SHA256", sa.String(64), nullable=True),
            sa.Column("RES_PAYLOAD_BYTES", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("PAYLOAD_PURGED_AT", sa.DateTime(), nullable=True),
            sa.Column("PAYLOAD_PURGED_BY", sa.String(80), nullable=True),
            sa.Column("B_ATTEMPT_COUNT", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("A_PUSH_ATTEMPT_COUNT", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("A_PULL_COUNT", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("A_LAST_PULL_AT", sa.DateTime(), nullable=True),
            sa.Column("NEXT_RETRY_AT", sa.DateTime(), nullable=True),
            sa.Column("LOCKED_BY", sa.String(80), nullable=True),
            sa.Column("LOCKED_AT", sa.DateTime(), nullable=True),
            sa.Column("LAST_ERROR_CODE", sa.String(64), nullable=True),
            sa.Column("LAST_ERROR_MSG", sa.String(1000), nullable=True),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.Column("COMPLETED_AT", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("CORRELATION_ID", name="uq_relay_msg_corr"),
            sa.UniqueConstraint("ROUTE_ID", "IDEMPOTENCY_KEY", name="uq_relay_msg_idem"),
        )
        op.create_index("ix_relay_msg_rt_created", "RECON_RELAY_MESSAGE", ["ROUTE_ID", "CREATED_AT"])
        op.create_index("ix_relay_msg_b_queue", "RECON_RELAY_MESSAGE", ["B_STATUS", "NEXT_RETRY_AT"])
        op.create_index("ix_relay_msg_a_queue", "RECON_RELAY_MESSAGE", ["A_PUSH_STATUS", "NEXT_RETRY_AT"])
        op.create_index("ix_relay_msg_deadline", "RECON_RELAY_MESSAGE", ["B_STATUS", "B_DEADLINE_AT"])
        op.create_index("ix_relay_msg_overall", "RECON_RELAY_MESSAGE", ["OVERALL_STATUS", "CREATED_AT"])
    else:
        for ix_name, cols in (
            ("ix_relay_msg_rt_created", ["ROUTE_ID", "CREATED_AT"]),
            ("ix_relay_msg_b_queue", ["B_STATUS", "NEXT_RETRY_AT"]),
            ("ix_relay_msg_a_queue", ["A_PUSH_STATUS", "NEXT_RETRY_AT"]),
            ("ix_relay_msg_deadline", ["B_STATUS", "B_DEADLINE_AT"]),
            ("ix_relay_msg_overall", ["OVERALL_STATUS", "CREATED_AT"]),
        ):
            if not _has_index(insp, "RECON_RELAY_MESSAGE", ix_name):
                op.create_index(ix_name, "RECON_RELAY_MESSAGE", cols)

    if "RECON_RELAY_HOP_LOG" not in tables:
        op.create_table(
            "RECON_RELAY_HOP_LOG",
            sa.Column(
                "ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                primary_key=True,
                autoincrement=True,
            ),
            sa.Column(
                "MESSAGE_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_RELAY_MESSAGE.ID", ondelete="CASCADE", name="fk_relay_hop_msg"),
                nullable=False,
            ),
            sa.Column("HOP_TYPE", sa.String(24), nullable=False),
            sa.Column("HOP_STATUS", sa.String(24), nullable=False),
            sa.Column("HTTP_STATUS", sa.Integer(), nullable=True),
            sa.Column("LATENCY_MS", sa.Integer(), nullable=True),
            sa.Column("TARGET_URL", sa.String(500), nullable=True),
            sa.Column("REQ_HEADERS_JSON", sa.Text(), nullable=True),
            sa.Column("REQ_SNIPPET", sa.Text(), nullable=True),
            sa.Column("RES_HEADERS_JSON", sa.Text(), nullable=True),
            sa.Column("RES_SNIPPET", sa.Text(), nullable=True),
            sa.Column("ERROR_CODE", sa.String(64), nullable=True),
            sa.Column("ERROR_MESSAGE", sa.String(1000), nullable=True),
            sa.Column("ACTOR", sa.String(80), nullable=True),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_relay_hop_msg_time", "RECON_RELAY_HOP_LOG", ["MESSAGE_ID", "CREATED_AT"])
    elif not _has_index(insp, "RECON_RELAY_HOP_LOG", "ix_relay_hop_msg_time"):
        op.create_index("ix_relay_hop_msg_time", "RECON_RELAY_HOP_LOG", ["MESSAGE_ID", "CREATED_AT"])

    if "RECON_RELAY_HEALTH_LOG" not in tables:
        op.create_table(
            "RECON_RELAY_HEALTH_LOG",
            sa.Column(
                "ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                primary_key=True,
                autoincrement=True,
            ),
            sa.Column(
                "ROUTE_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_RELAY_ROUTE.ID", ondelete="CASCADE", name="fk_relay_hlth_rt"),
                nullable=False,
            ),
            sa.Column("TARGET_SIDE", sa.String(8), nullable=False),
            sa.Column("HEALTH_STATUS", sa.String(16), nullable=False),
            sa.Column("CB_STATE", sa.String(16), nullable=False, server_default="CLOSED"),
            sa.Column("HTTP_STATUS", sa.Integer(), nullable=True),
            sa.Column("LATENCY_MS", sa.Integer(), nullable=True),
            sa.Column("CONSECUTIVE_FAILS", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("CB_OPEN_UNTIL", sa.DateTime(), nullable=True),
            sa.Column("ERROR_MESSAGE", sa.String(500), nullable=True),
            sa.Column("CHECKED_AT", sa.DateTime(), nullable=False),
            sa.CheckConstraint("TARGET_SIDE IN ('A', 'B')", name="ck_relay_hlth_side"),
        )
        op.create_index(
            "ix_relay_hlth_rt_side_ts",
            "RECON_RELAY_HEALTH_LOG",
            ["ROUTE_ID", "TARGET_SIDE", "CHECKED_AT"],
        )
    elif not _has_index(insp, "RECON_RELAY_HEALTH_LOG", "ix_relay_hlth_rt_side_ts"):
        op.create_index(
            "ix_relay_hlth_rt_side_ts",
            "RECON_RELAY_HEALTH_LOG",
            ["ROUTE_ID", "TARGET_SIDE", "CHECKED_AT"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = {str(t).upper() for t in insp.get_table_names()}

    if "RECON_RELAY_HEALTH_LOG" in tables:
        if _has_index(insp, "RECON_RELAY_HEALTH_LOG", "ix_relay_hlth_rt_side_ts"):
            op.drop_index("ix_relay_hlth_rt_side_ts", table_name="RECON_RELAY_HEALTH_LOG")
        op.drop_table("RECON_RELAY_HEALTH_LOG")

    if "RECON_RELAY_HOP_LOG" in tables:
        if _has_index(insp, "RECON_RELAY_HOP_LOG", "ix_relay_hop_msg_time"):
            op.drop_index("ix_relay_hop_msg_time", table_name="RECON_RELAY_HOP_LOG")
        op.drop_table("RECON_RELAY_HOP_LOG")

    if "RECON_RELAY_MESSAGE" in tables:
        for ix_name in (
            "ix_relay_msg_overall",
            "ix_relay_msg_deadline",
            "ix_relay_msg_a_queue",
            "ix_relay_msg_b_queue",
            "ix_relay_msg_rt_created",
        ):
            if _has_index(insp, "RECON_RELAY_MESSAGE", ix_name):
                op.drop_index(ix_name, table_name="RECON_RELAY_MESSAGE")
        op.drop_table("RECON_RELAY_MESSAGE")

    if "RECON_RELAY_ROUTE" in tables:
        if _has_index(insp, "RECON_RELAY_ROUTE", "ix_relay_rt_active"):
            op.drop_index("ix_relay_rt_active", table_name="RECON_RELAY_ROUTE")
        op.drop_table("RECON_RELAY_ROUTE")
