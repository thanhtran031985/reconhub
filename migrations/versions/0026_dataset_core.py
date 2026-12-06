"""dataset_core

Revision ID: 0026_dataset_core
Revises: 0025_cau_hinh_ext_attrs
Create Date: 2026-12-05

Task 120 (DATA-HUB-01): Dataset Core & Lịch sử nạp trên RECON_APP
- Tạo RECON_DATASET, RECON_DATASET_COL, RECON_INGEST_BATCH (tương thích SQLite & Oracle)
- Seed menu datasets (/datasets, nhóm CAU_HINH, order 35) và cấp cho TEMPLATE_OWNER, OPERATOR
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

from app.db.metadata import JsonText

revision: str = "0026_dataset_core"
down_revision: Union[str, None] = "0025_cau_hinh_ext_attrs"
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

    if "RECON_DATASET" not in existing:
        op.create_table(
            "RECON_DATASET",
            _id_column(),
            sa.Column("CODE", sa.String(60), nullable=False),
            sa.Column("NAME", sa.String(200), nullable=False),
            sa.Column("DESCRIPTION", sa.String(500), nullable=True),
            sa.Column("TABLE_NAME", sa.String(60), nullable=False),
            sa.Column("BUSINESS_KEYS_JSON", JsonText(), nullable=True),
            sa.Column("PARTITION_COL", sa.String(60), nullable=True),
            sa.Column("ORG_COL", sa.String(60), nullable=True),
            sa.Column("DEFAULT_WRITE_MODE", sa.String(20), nullable=False, server_default="APPEND"),
            sa.Column(
                "ROW_COUNT_CACHED",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                nullable=False,
                server_default="0",
            ),
            sa.Column("LAST_INGESTED_AT", sa.DateTime(), nullable=True),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("EXT_ATTRS", sa.Text(), nullable=True),
            sa.UniqueConstraint("CODE", name="uq_recon_dataset_code"),
            sa.UniqueConstraint("TABLE_NAME", name="uq_recon_dataset_tbl"),
            sa.CheckConstraint(
                "DEFAULT_WRITE_MODE IN ('APPEND', 'UPSERT', 'REPLACE_RANGE', 'TRUNCATE_LOAD')",
                name="ck_recon_dataset_write_mode",
            ),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_dataset_active"),
        )

    if "RECON_DATASET_COL" not in existing:
        op.create_table(
            "RECON_DATASET_COL",
            _id_column(),
            sa.Column(
                "DATASET_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_DATASET.ID", name="fk_recon_dataset_col_ds"),
                nullable=False,
            ),
            sa.Column("COL_NAME", sa.String(60), nullable=False),
            sa.Column("LABEL", sa.String(200), nullable=False),
            sa.Column("DATA_TYPE", sa.String(20), nullable=False),
            sa.Column("MAX_LENGTH", sa.Integer(), nullable=True),
            sa.Column("PRECISION", sa.Integer(), nullable=True),
            sa.Column("SCALE", sa.Integer(), nullable=True),
            sa.Column("IS_REQUIRED", sa.String(1), nullable=False, server_default="N"),
            sa.Column("IS_BUSINESS_KEY", sa.String(1), nullable=False, server_default="N"),
            sa.Column("FORMAT_HINT", sa.String(60), nullable=True),
            sa.Column("NORM_RULES_JSON", JsonText(), nullable=True),
            sa.Column("DISPLAY_ORDER", sa.Integer(), nullable=False, server_default="10"),
            sa.UniqueConstraint("DATASET_ID", "COL_NAME", name="uq_recon_dataset_col_name"),
            sa.CheckConstraint(
                "DATA_TYPE IN ('STRING', 'NUMBER', 'DATE', 'DATETIME')",
                name="ck_recon_dataset_col_dtype",
            ),
            sa.CheckConstraint("IS_REQUIRED IN ('Y', 'N')", name="ck_recon_dataset_col_req"),
            sa.CheckConstraint("IS_BUSINESS_KEY IN ('Y', 'N')", name="ck_recon_dataset_col_bkey"),
        )
        op.create_index("ix_recon_dataset_col_ds", "RECON_DATASET_COL", ["DATASET_ID"])

    if "RECON_INGEST_BATCH" not in existing:
        op.create_table(
            "RECON_INGEST_BATCH",
            _id_column(),
            sa.Column(
                "DATASET_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_DATASET.ID", name="fk_recon_ingest_batch_ds"),
                nullable=False,
            ),
            sa.Column("FLOW_ID", sa.BigInteger().with_variant(sa.Integer, "sqlite"), nullable=True),
            sa.Column("SOURCE_TYPE", sa.String(20), nullable=False),
            sa.Column("SOURCE_REF", sa.String(200), nullable=True),
            sa.Column("STORAGE_PATH", sa.String(500), nullable=True),
            sa.Column("WRITE_MODE", sa.String(20), nullable=False),
            sa.Column("RANGE_FROM", sa.String(60), nullable=True),
            sa.Column("RANGE_TO", sa.String(60), nullable=True),
            sa.Column("STATUS", sa.String(20), nullable=False, server_default="QUEUED"),
            sa.Column("TOTAL_ROWS", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("INSERTED_ROWS", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("UPDATED_ROWS", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("DELETED_ROWS", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("REJECTED_ROWS", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("ERROR_CODE", sa.String(60), nullable=True),
            sa.Column("ERROR_MESSAGE", sa.String(1000), nullable=True),
            sa.Column("ERROR_SAMPLE_JSON", JsonText(), nullable=True),
            sa.Column("STARTED_AT", sa.DateTime(), nullable=True),
            sa.Column("FINISHED_AT", sa.DateTime(), nullable=True),
            sa.Column("ROLLED_BACK_AT", sa.DateTime(), nullable=True),
            sa.Column("ROLLED_BACK_BY", sa.String(60), nullable=True),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.CheckConstraint(
                "SOURCE_TYPE IN ('FILE_UPLOAD', 'REST_API', 'WEBHOOK')",
                name="ck_recon_ingest_batch_src",
            ),
            sa.CheckConstraint(
                "WRITE_MODE IN ('APPEND', 'UPSERT', 'REPLACE_RANGE', 'TRUNCATE_LOAD')",
                name="ck_recon_ingest_batch_wmode",
            ),
            sa.CheckConstraint(
                "STATUS IN ('QUEUED', 'PROCESSING', 'DONE', 'FAILED', 'ROLLED_BACK')",
                name="ck_recon_ingest_batch_status",
            ),
        )
        op.create_index("ix_recon_ingest_batch_ds_created", "RECON_INGEST_BATCH", ["DATASET_ID", "CREATED_AT"])

    menu_exists = bind.execute(
        text("SELECT 1 FROM RECON_MENU WHERE CODE = :code"),
        {"code": "datasets"},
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
                "code": "datasets",
                "path": "/datasets",
                "icon": "lucide:table-properties",
                "label": "Kho dữ liệu",
                "grp": "CAU_HINH",
                "ord": 35,
                "hideable": "Y",
                "now": now,
            },
        )

    for role_code in ("TEMPLATE_OWNER", "OPERATOR"):
        role_id = bind.execute(
            text("SELECT ID FROM RECON_ROLE WHERE CODE = :code"),
            {"code": role_code},
        ).scalar_one_or_none()
        if role_id is not None:
            granted = bind.execute(
                text("SELECT 1 FROM RECON_ROLE_MENU WHERE ROLE_ID = :rid AND MENU_CODE = :menu"),
                {"rid": int(role_id), "menu": "datasets"},
            ).scalar_one_or_none()
            if granted is None:
                bind.execute(
                    text(
                        "INSERT INTO RECON_ROLE_MENU (ROLE_ID, MENU_CODE, GRANTED_BY, GRANTED_AT) "
                        "VALUES (:rid, :menu, 'SEED', :now)"
                    ),
                    {"rid": int(role_id), "menu": "datasets", "now": now},
                )


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())

    if "RECON_ROLE_MENU" in existing:
        bind.execute(text("DELETE FROM RECON_ROLE_MENU WHERE MENU_CODE = 'datasets'"))
    if "RECON_MENU" in existing:
        bind.execute(text("DELETE FROM RECON_MENU WHERE CODE = 'datasets'"))

    if "RECON_INGEST_BATCH" in existing:
        op.drop_index("ix_recon_ingest_batch_ds_created", table_name="RECON_INGEST_BATCH")
        op.drop_table("RECON_INGEST_BATCH")
    if "RECON_DATASET_COL" in existing:
        op.drop_index("ix_recon_dataset_col_ds", table_name="RECON_DATASET_COL")
        op.drop_table("RECON_DATASET_COL")
    if "RECON_DATASET" in existing:
        op.drop_table("RECON_DATASET")
