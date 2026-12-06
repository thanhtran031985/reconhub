"""integration_flows

Revision ID: 0027_integration_flows
Revises: 0026_dataset_core
Create Date: 2026-12-05

Task 121 (DATA-HUB-01): REST API Connector & Luồng tích hợp (Integration Flow)
- Tạo RECON_API_CONNECTOR, RECON_INTEGRATION_FLOW (tương thích SQLite & Oracle)
- Seed menu integrations (/integrations, nhóm CAU_HINH, order 37) và cấp cho TEMPLATE_OWNER
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

from app.db.metadata import JsonText

revision: str = "0027_integration_flows"
down_revision: Union[str, None] = "0026_dataset_core"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _id_column() -> sa.Column[int]:
    return sa.Column(
        "ID",
        sa.BigInteger().with_variant(sa.Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )


def upgrade() -> None:
    now = _now()
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())

    if "RECON_API_CONNECTOR" not in existing:
        op.create_table(
            "RECON_API_CONNECTOR",
            _id_column(),
            sa.Column("CODE", sa.String(60), nullable=False),
            sa.Column("NAME", sa.String(200), nullable=False),
            sa.Column("DESCRIPTION", sa.String(500), nullable=True),
            sa.Column("BASE_URL", sa.String(1000), nullable=False),
            sa.Column("AUTH_TYPE", sa.String(30), nullable=False, server_default="NONE"),
            sa.Column("AUTH_CONFIG_ENC", sa.Text(), nullable=True),
            sa.Column("DEFAULT_HEADERS_JSON", JsonText(), nullable=True),
            sa.Column("TIMEOUT_SEC", sa.Integer(), nullable=False, server_default="30"),
            sa.Column("VERIFY_SSL", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("ALLOW_PRIVATE_NET", sa.String(1), nullable=False, server_default="N"),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("EXT_ATTRS", sa.Text(), nullable=True),
            sa.UniqueConstraint("CODE", name="uq_recon_api_conn_code"),
            sa.CheckConstraint(
                "AUTH_TYPE IN ('NONE', 'API_KEY', 'BEARER', 'BASIC', 'OAUTH2_CLIENT_CREDENTIALS')",
                name="ck_recon_api_conn_auth",
            ),
            sa.CheckConstraint("TIMEOUT_SEC BETWEEN 1 AND 120", name="ck_recon_api_conn_timeout"),
            sa.CheckConstraint("VERIFY_SSL IN ('Y', 'N')", name="ck_recon_api_conn_ssl"),
            sa.CheckConstraint("ALLOW_PRIVATE_NET IN ('Y', 'N')", name="ck_recon_api_conn_privnet"),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_api_conn_active"),
        )

    if "RECON_INTEGRATION_FLOW" not in existing:
        op.create_table(
            "RECON_INTEGRATION_FLOW",
            _id_column(),
            sa.Column("CODE", sa.String(60), nullable=False),
            sa.Column("NAME", sa.String(200), nullable=False),
            sa.Column("DESCRIPTION", sa.String(500), nullable=True),
            sa.Column("SOURCE_TYPE", sa.String(20), nullable=False),
            sa.Column(
                "API_CONNECTOR_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_API_CONNECTOR.ID", name="fk_recon_int_flow_conn"),
                nullable=True,
            ),
            sa.Column("SOURCE_CONFIG_JSON", JsonText(), nullable=True),
            sa.Column(
                "TARGET_DATASET_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_DATASET.ID", name="fk_recon_int_flow_ds"),
                nullable=False,
            ),
            sa.Column("WRITE_MODE", sa.String(20), nullable=False, server_default="APPEND"),
            sa.Column("DEDUP_POLICY", sa.String(20), nullable=False, server_default="LAST_WINS"),
            sa.Column("RANGE_MODE", sa.String(20), nullable=False, server_default="PAYLOAD_MIN_MAX"),
            sa.Column("FIELD_MAPPING_JSON", JsonText(), nullable=True),
            sa.Column("SCHEDULE_ENABLED", sa.String(1), nullable=False, server_default="N"),
            sa.Column("CRON_EXPR", sa.String(100), nullable=True),
            sa.Column("NEXT_RUN_AT", sa.DateTime(), nullable=True),
            sa.Column("LAST_RUN_AT", sa.DateTime(), nullable=True),
            sa.Column("LOCKED_BY", sa.String(100), nullable=True),
            sa.Column("LOCKED_AT", sa.DateTime(), nullable=True),
            sa.Column("POST_ACTION_TYPE", sa.String(30), nullable=False, server_default="NONE"),
            sa.Column("POST_ACTION_CONFIG_JSON", JsonText(), nullable=True),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("EXT_ATTRS", sa.Text(), nullable=True),
            sa.UniqueConstraint("CODE", name="uq_recon_int_flow_code"),
            sa.CheckConstraint(
                "SOURCE_TYPE IN ('REST_API', 'FILE_DROP', 'WEBHOOK')",
                name="ck_recon_int_flow_src",
            ),
            sa.CheckConstraint(
                "WRITE_MODE IN ('APPEND', 'UPSERT', 'REPLACE_RANGE', 'TRUNCATE_LOAD')",
                name="ck_recon_int_flow_wmode",
            ),
            sa.CheckConstraint(
                "DEDUP_POLICY IN ('LAST_WINS', 'REJECT_DUPLICATE')",
                name="ck_recon_int_flow_dedup",
            ),
            sa.CheckConstraint(
                "RANGE_MODE IN ('PAYLOAD_MIN_MAX', 'FLOW_WINDOW')",
                name="ck_recon_int_flow_rmode",
            ),
            sa.CheckConstraint("SCHEDULE_ENABLED IN ('Y', 'N')", name="ck_recon_int_flow_sched"),
            sa.CheckConstraint(
                "POST_ACTION_TYPE IN ('NONE', 'TRIGGER_TEMPLATE_RUN', 'TRIGGER_BATCH_RUN')",
                name="ck_recon_int_flow_pact",
            ),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_int_flow_active"),
        )
        op.create_index("ix_recon_int_flow_ds", "RECON_INTEGRATION_FLOW", ["TARGET_DATASET_ID"])
        op.create_index(
            "ix_recon_int_flow_sched_next",
            "RECON_INTEGRATION_FLOW",
            ["SCHEDULE_ENABLED", "IS_ACTIVE", "NEXT_RUN_AT"],
        )

    menu_exists = bind.execute(
        text("SELECT 1 FROM RECON_MENU WHERE CODE = :code"),
        {"code": "integrations"},
    ).scalar_one_or_none()
    if menu_exists is None:
        bind.execute(
            text(
                "INSERT INTO RECON_MENU (CODE, PATH, ICON, SOURCE_LABEL, "
                "SOURCE_GROUP, SOURCE_ORDER, DISPLAY_LABEL, DISPLAY_GROUP, "
                "DISPLAY_ORDER, IS_HIDEABLE, IS_HIDDEN, HIDDEN_REASON, "
                "HIDDEN_BY, HIDDEN_AT, IS_NEW, IS_REMOVED, SYNCED_AT, "
                "UPDATED_BY, UPDATED_AT, ROW_VERSION) VALUES (:code, :path, "
                ":icon, :label, :grp, :ord, NULL, NULL, NULL, :hideable, "
                "'N', NULL, NULL, NULL, 'Y', 'N', :now, 'SEED', :now, 1)"
            ),
            {
                "code": "integrations",
                "path": "/integrations",
                "icon": "lucide:workflow",
                "label": "Luồng tích hợp",
                "grp": "CAU_HINH",
                "ord": 37,
                "hideable": "Y",
                "now": now,
            },
        )

    owner_role_id = bind.execute(
        text("SELECT ID FROM RECON_ROLE WHERE CODE = :code"),
        {"code": "TEMPLATE_OWNER"},
    ).scalar_one_or_none()
    if owner_role_id is not None:
        granted = bind.execute(
            text("SELECT 1 FROM RECON_ROLE_MENU WHERE ROLE_ID = :rid AND MENU_CODE = :menu"),
            {"rid": int(owner_role_id), "menu": "integrations"},
        ).scalar_one_or_none()
        if granted is None:
            bind.execute(
                text(
                    "INSERT INTO RECON_ROLE_MENU (ROLE_ID, MENU_CODE, GRANTED_BY, GRANTED_AT) "
                    "VALUES (:rid, :menu, 'SEED', :now)"
                ),
                {"rid": int(owner_role_id), "menu": "integrations", "now": now},
            )


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())

    if "RECON_ROLE_MENU" in existing:
        bind.execute(text("DELETE FROM RECON_ROLE_MENU WHERE MENU_CODE = 'integrations'"))
    if "RECON_MENU" in existing:
        bind.execute(text("DELETE FROM RECON_MENU WHERE CODE = 'integrations'"))

    if "RECON_INTEGRATION_FLOW" in existing:
        op.drop_index("ix_recon_int_flow_sched_next", table_name="RECON_INTEGRATION_FLOW")
        op.drop_index("ix_recon_int_flow_ds", table_name="RECON_INTEGRATION_FLOW")
        op.drop_table("RECON_INTEGRATION_FLOW")
    if "RECON_API_CONNECTOR" in existing:
        op.drop_table("RECON_API_CONNECTOR")
