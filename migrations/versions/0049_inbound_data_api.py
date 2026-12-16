"""inbound_data_api

Revision ID: 0049_inbound_data_api
Revises: 0048_async_message_relay
Create Date: 2026-12-16

Task 1015: Bổ sung 3 bảng Động cơ Inbound Data API Cấu hình hóa
(RECON_INBOUND_API, RECON_INBOUND_API_TARGET, RECON_INBOUND_API_LOG)
và mở rộng check constraint RECON_INGEST_BATCH cho SOURCE_TYPE='INBOUND_API'
cùng các WRITE_MODE mới (DELETE, ACTION_DRIVEN, REPLACE_BY_PARENT_KEY).
Tương thích SQLite batch mode và Oracle (DB-002).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0049_inbound_data_api"
down_revision: str | None = "0048_async_message_relay"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _has_index(insp: sa.Inspector, table_name: str, index_name: str) -> bool:
    existing = {str(ix.get("name") or "").upper() for ix in insp.get_indexes(table_name)}
    return index_name.upper() in existing


def _find_check_names(insp: sa.Inspector, table_name: str, suffix: str) -> list[str]:
    suffix_up = suffix.upper()
    found: list[str] = []
    for ck in insp.get_check_constraints(table_name):
        name = str(ck.get("name") or "")
        if name and (name.upper() == suffix_up or name.upper().endswith(suffix_up)):
            found.append(name)
    return found


def _replace_ingest_batch_checks(insp: sa.Inspector, *, extended: bool) -> None:
    if extended:
        src_expr = "SOURCE_TYPE IN ('FILE_UPLOAD', 'REST_API', 'WEBHOOK', 'INBOUND_API')"
        wmode_expr = (
            "WRITE_MODE IN ('APPEND', 'UPSERT', 'REPLACE_RANGE', 'TRUNCATE_LOAD', "
            "'DELETE', 'ACTION_DRIVEN', 'REPLACE_BY_PARENT_KEY')"
        )
    else:
        src_expr = "SOURCE_TYPE IN ('FILE_UPLOAD', 'REST_API', 'WEBHOOK')"
        wmode_expr = "WRITE_MODE IN ('APPEND', 'UPSERT', 'REPLACE_RANGE', 'TRUNCATE_LOAD')"

    src_names = _find_check_names(insp, "RECON_INGEST_BATCH", "ck_recon_ingest_batch_src")
    wmode_names = _find_check_names(insp, "RECON_INGEST_BATCH", "ck_recon_ingest_batch_wmode")

    with op.batch_alter_table("RECON_INGEST_BATCH", schema=None) as batch_op:
        for nm in src_names:
            batch_op.drop_constraint(op.f(nm), type_="check")
        for nm in wmode_names:
            batch_op.drop_constraint(op.f(nm), type_="check")
        batch_op.create_check_constraint("ck_recon_ingest_batch_src", src_expr)
        batch_op.create_check_constraint("ck_recon_ingest_batch_wmode", wmode_expr)


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = {str(t).upper() for t in insp.get_table_names()}

    if "RECON_INGEST_BATCH" in tables:
        _replace_ingest_batch_checks(insp, extended=True)

    if "RECON_INBOUND_API" not in tables:
        op.create_table(
            "RECON_INBOUND_API",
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
            sa.Column("EXECUTION_MODE", sa.String(16), nullable=False, server_default="SYNC"),
            sa.Column(
                "ALLOWED_METHODS",
                sa.String(40),
                nullable=False,
                server_default="POST,PUT,DELETE",
            ),
            sa.Column(
                "AUTH_TYPE",
                sa.String(32),
                nullable=False,
                server_default="HMAC_SHA256",
            ),
            sa.Column("SECRET_ENC", sa.Text(), nullable=True),
            sa.Column(
                "SIGNATURE_HEADER",
                sa.String(80),
                nullable=False,
                server_default="X-ReconHub-Signature",
            ),
            sa.Column(
                "TIMESTAMP_HEADER",
                sa.String(80),
                nullable=False,
                server_default="X-ReconHub-Timestamp",
            ),
            sa.Column(
                "API_KEY_HEADER",
                sa.String(80),
                nullable=False,
                server_default="X-API-Key",
            ),
            sa.Column("OAUTH_CLIENT_ID", sa.String(120), nullable=True),
            sa.Column("OAUTH_TOKEN_TTL_SEC", sa.Integer(), nullable=False, server_default="3600"),
            sa.Column("OAUTH_SCOPE", sa.String(200), nullable=True),
            sa.Column("MAX_PAYLOAD_BYTES", sa.Integer(), nullable=False, server_default="5242880"),
            sa.Column("ACTION_MODE_CONFIG_JSON", sa.Text(), nullable=True),
            sa.Column(
                "DELETE_POLICY",
                sa.String(16),
                nullable=False,
                server_default="SOFT_DELETE",
            ),
            sa.Column("EVENT_VERSION_COL", sa.String(64), nullable=True),
            sa.Column("VALIDATION_RULES_JSON", sa.Text(), nullable=True),
            sa.Column(
                "ASYNC_VALIDATE_ON_INGEST",
                sa.String(1),
                nullable=False,
                server_default="Y",
            ),
            sa.Column("POST_ACTION_CONFIG_JSON", sa.Text(), nullable=True),
            sa.Column("MAX_RETRIES", sa.Integer(), nullable=False, server_default="3"),
            sa.Column("RETENTION_WARN_DAYS", sa.Integer(), nullable=False, server_default="30"),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("CREATED_BY", sa.String(80), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(80), nullable=True),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("CODE", name="uq_inb_api_code"),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_inb_api_active"),
            sa.CheckConstraint("EXECUTION_MODE IN ('SYNC', 'ASYNC')", name="ck_inb_api_exec"),
            sa.CheckConstraint(
                "AUTH_TYPE IN ('HMAC_SHA256', 'BEARER_TOKEN', 'API_KEY', 'OAUTH2_CLIENT_CREDENTIALS')",
                name="ck_inb_api_auth",
            ),
            sa.CheckConstraint(
                "DELETE_POLICY IN ('SOFT_DELETE', 'HARD_DELETE')",
                name="ck_inb_api_delpol",
            ),
            sa.CheckConstraint("ASYNC_VALIDATE_ON_INGEST IN ('Y', 'N')", name="ck_inb_api_aval"),
        )
        op.create_index("ix_inb_api_active", "RECON_INBOUND_API", ["IS_ACTIVE"])
        op.create_index("ix_inb_api_oauth_cid", "RECON_INBOUND_API", ["OAUTH_CLIENT_ID"], unique=True)
    else:
        if not _has_index(insp, "RECON_INBOUND_API", "ix_inb_api_active"):
            op.create_index("ix_inb_api_active", "RECON_INBOUND_API", ["IS_ACTIVE"])
        if not _has_index(insp, "RECON_INBOUND_API", "ix_inb_api_oauth_cid"):
            op.create_index("ix_inb_api_oauth_cid", "RECON_INBOUND_API", ["OAUTH_CLIENT_ID"], unique=True)

    if "RECON_INBOUND_API_TARGET" not in tables:
        op.create_table(
            "RECON_INBOUND_API_TARGET",
            sa.Column(
                "ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                primary_key=True,
                autoincrement=True,
            ),
            sa.Column(
                "API_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_INBOUND_API.ID", ondelete="CASCADE", name="fk_inb_tgt_api"),
                nullable=False,
            ),
            sa.Column("STEP_ORDER", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("TARGET_NAME", sa.String(120), nullable=False),
            sa.Column(
                "TARGET_DATASET_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_DATASET.ID", name="fk_inb_tgt_ds"),
                nullable=False,
            ),
            sa.Column("RECORDS_PATH", sa.String(200), nullable=False, server_default="$"),
            sa.Column("PARENT_KEY_INHERIT_JSON", sa.Text(), nullable=True),
            sa.Column(
                "WRITE_ACTION_DEFAULT",
                sa.String(24),
                nullable=False,
                server_default="UPSERT",
            ),
            sa.Column("DELETE_POLICY_OVERRIDE", sa.String(16), nullable=True),
            sa.Column("BUSINESS_KEY_COLS_JSON", sa.Text(), nullable=True),
            sa.Column("PARENT_KEY_COLS_JSON", sa.Text(), nullable=True),
            sa.Column("FIELD_MAPPING_JSON", sa.Text(), nullable=False),
            sa.Column("EVENT_VERSION_SOURCE", sa.String(120), nullable=True),
            sa.Column("DEDUP_POLICY", sa.String(20), nullable=False, server_default="LAST_WINS"),
            sa.Column("IS_ENABLED", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("API_ID", "STEP_ORDER", name="uq_inb_tgt_order"),
            sa.CheckConstraint(
                "WRITE_ACTION_DEFAULT IN ('INSERT', 'UPDATE', 'UPSERT', 'DELETE', 'ACTION_DRIVEN', 'REPLACE_BY_PARENT_KEY')",
                name="ck_inb_tgt_action",
            ),
            sa.CheckConstraint(
                "DELETE_POLICY_OVERRIDE IS NULL OR DELETE_POLICY_OVERRIDE IN ('SOFT_DELETE', 'HARD_DELETE')",
                name="ck_inb_tgt_delpol",
            ),
            sa.CheckConstraint(
                "DEDUP_POLICY IN ('LAST_WINS', 'REJECT_DUPLICATE')",
                name="ck_inb_tgt_dedup",
            ),
            sa.CheckConstraint("IS_ENABLED IN ('Y', 'N')", name="ck_inb_tgt_en"),
        )
        op.create_index("ix_inb_tgt_api", "RECON_INBOUND_API_TARGET", ["API_ID", "STEP_ORDER"])
        op.create_index("ix_inb_tgt_ds", "RECON_INBOUND_API_TARGET", ["TARGET_DATASET_ID"])
    else:
        if not _has_index(insp, "RECON_INBOUND_API_TARGET", "ix_inb_tgt_api"):
            op.create_index("ix_inb_tgt_api", "RECON_INBOUND_API_TARGET", ["API_ID", "STEP_ORDER"])
        if not _has_index(insp, "RECON_INBOUND_API_TARGET", "ix_inb_tgt_ds"):
            op.create_index("ix_inb_tgt_ds", "RECON_INBOUND_API_TARGET", ["TARGET_DATASET_ID"])

    if "RECON_INBOUND_API_LOG" not in tables:
        op.create_table(
            "RECON_INBOUND_API_LOG",
            sa.Column(
                "ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                primary_key=True,
                autoincrement=True,
            ),
            sa.Column(
                "API_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_INBOUND_API.ID", ondelete="CASCADE", name="fk_inb_log_api"),
                nullable=False,
            ),
            sa.Column("IDEMPOTENCY_KEY", sa.String(128), nullable=False),
            sa.Column("HTTP_METHOD", sa.String(10), nullable=False),
            sa.Column("EXECUTION_MODE", sa.String(16), nullable=False),
            sa.Column("STATUS", sa.String(24), nullable=False),
            sa.Column("HTTP_STATUS", sa.Integer(), nullable=True),
            sa.Column("CLIENT_IP", sa.String(64), nullable=True),
            sa.Column("HEADERS_REDACTED_JSON", sa.Text(), nullable=True),
            sa.Column("PAYLOAD_SHA256", sa.String(64), nullable=False),
            sa.Column("PAYLOAD_BYTES", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("PAYLOAD_TEXT", sa.Text(), nullable=True),
            sa.Column("STORAGE_PATH", sa.String(500), nullable=True),
            sa.Column(
                "BATCH_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_INGEST_BATCH.ID", ondelete="SET NULL", name="fk_inb_log_batch"),
                nullable=True,
            ),
            sa.Column("ROWS_RECEIVED", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("ROWS_INSERTED", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("ROWS_UPDATED", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("ROWS_DELETED", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("ROWS_SKIPPED_STALE", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("TARGET_SUMMARY_JSON", sa.Text(), nullable=True),
            sa.Column("VALIDATION_ERRORS_JSON", sa.Text(), nullable=True),
            sa.Column("ERROR_CODE", sa.String(64), nullable=True),
            sa.Column("ERROR_MESSAGE", sa.String(1000), nullable=True),
            sa.Column("RETRY_COUNT", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("NEXT_RETRY_AT", sa.DateTime(), nullable=True),
            sa.Column("LOCKED_BY", sa.String(80), nullable=True),
            sa.Column("LOCKED_AT", sa.DateTime(), nullable=True),
            sa.Column("DURATION_MS", sa.Integer(), nullable=True),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("RECEIVED_AT", sa.DateTime(), nullable=False),
            sa.Column("PROCESSED_AT", sa.DateTime(), nullable=True),
            sa.Column("CREATED_BY", sa.String(80), nullable=True),
            sa.UniqueConstraint("API_ID", "IDEMPOTENCY_KEY", name="uq_inb_log_idemp"),
            sa.CheckConstraint(
                "STATUS IN ('ACCEPTED', 'PROCESSING', 'VALIDATED', 'APPLIED', 'VALIDATION_FAILED', 'FAILED', 'DLQ')",
                name="ck_inb_log_status",
            ),
        )
        op.create_index("ix_inb_log_api_recv", "RECON_INBOUND_API_LOG", ["API_ID", "RECEIVED_AT"])
        op.create_index("ix_inb_log_queue", "RECON_INBOUND_API_LOG", ["STATUS", "NEXT_RETRY_AT"])
        op.create_index("ix_inb_log_status", "RECON_INBOUND_API_LOG", ["STATUS", "RECEIVED_AT"])
    else:
        if not _has_index(insp, "RECON_INBOUND_API_LOG", "ix_inb_log_api_recv"):
            op.create_index("ix_inb_log_api_recv", "RECON_INBOUND_API_LOG", ["API_ID", "RECEIVED_AT"])
        if not _has_index(insp, "RECON_INBOUND_API_LOG", "ix_inb_log_queue"):
            op.create_index("ix_inb_log_queue", "RECON_INBOUND_API_LOG", ["STATUS", "NEXT_RETRY_AT"])
        if not _has_index(insp, "RECON_INBOUND_API_LOG", "ix_inb_log_status"):
            op.create_index("ix_inb_log_status", "RECON_INBOUND_API_LOG", ["STATUS", "RECEIVED_AT"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = {str(t).upper() for t in insp.get_table_names()}

    if "RECON_INBOUND_API_LOG" in tables:
        for ix in ("ix_inb_log_status", "ix_inb_log_queue", "ix_inb_log_api_recv"):
            if _has_index(insp, "RECON_INBOUND_API_LOG", ix):
                op.drop_index(ix, table_name="RECON_INBOUND_API_LOG")
        op.drop_table("RECON_INBOUND_API_LOG")

    if "RECON_INBOUND_API_TARGET" in tables:
        for ix in ("ix_inb_tgt_ds", "ix_inb_tgt_api"):
            if _has_index(insp, "RECON_INBOUND_API_TARGET", ix):
                op.drop_index(ix, table_name="RECON_INBOUND_API_TARGET")
        op.drop_table("RECON_INBOUND_API_TARGET")

    if "RECON_INBOUND_API" in tables:
        for ix in ("ix_inb_api_oauth_cid", "ix_inb_api_active"):
            if _has_index(insp, "RECON_INBOUND_API", ix):
                op.drop_index(ix, table_name="RECON_INBOUND_API")
        op.drop_table("RECON_INBOUND_API")

    if "RECON_INGEST_BATCH" in tables:
        _replace_ingest_batch_checks(insp, extended=False)
