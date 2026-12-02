"""shared_lov

Revision ID: 0020_shared_lov
Revises: 0019_report_studio
Create Date: 2026-12-02

Task 111: Thư viện Shared LOV (kiểu APEX) và mở rộng RECON_RPT_PARAM_LOV
- Tạo RECON_RPT_SHARED_LOV
- Mở rộng RECON_RPT_PARAM_LOV thêm SHARED_LOV_ID + LOV_TYPE 'SHARED'
- Seed menu report_lov (/report-lovs) + cấp mặc định cho TEMPLATE_OWNER
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

from app.db.metadata import JsonText

revision: str = "0020_shared_lov"
down_revision: Union[str, None] = "0019_report_studio"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def upgrade() -> None:
    now = _now()
    bind = op.get_bind()

    op.create_table(
        "RECON_RPT_SHARED_LOV",
        sa.Column(
            "ID",
            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
            primary_key=True,
            autoincrement=True,
        ),
        sa.Column("CODE", sa.String(60), nullable=False),
        sa.Column("NAME", sa.String(200), nullable=False),
        sa.Column("DESCRIPTION", sa.String(1000), nullable=True),
        sa.Column("LOV_TYPE", sa.String(20), nullable=False, server_default="STATIC"),
        sa.Column(
            "DATA_SOURCE_ID",
            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
            sa.ForeignKey("RECON_DATA_SOURCE.ID", name="fk_recon_rpt_shared_lov_ds"),
            nullable=True,
        ),
        sa.Column("SQL_TEXT", sa.Text(), nullable=True),
        sa.Column("LOOKUP_TYPE", sa.String(60), nullable=True),
        sa.Column("STATIC_JSON", JsonText(), nullable=True),
        sa.Column("CACHE_SECONDS", sa.Integer(), nullable=False, server_default="300"),
        sa.Column("MAX_ROWS", sa.Integer(), nullable=False, server_default="5000"),
        sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="Y"),
        sa.Column("CREATED_BY", sa.String(60), nullable=False),
        sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
        sa.Column("UPDATED_BY", sa.String(60), nullable=False),
        sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
        sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
        sa.UniqueConstraint("CODE", name="uq_recon_rpt_shared_lov_code"),
        sa.CheckConstraint(
            "LOV_TYPE IN ('STATIC', 'SQL', 'LOOKUP')",
            name="ck_recon_rpt_shared_lov_type",
        ),
        sa.CheckConstraint("CACHE_SECONDS BETWEEN 0 AND 3600", name="ck_recon_rpt_shared_lov_cache"),
        sa.CheckConstraint("MAX_ROWS > 0", name="ck_recon_rpt_shared_lov_max_rows"),
        sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_rpt_shared_lov_active"),
    )

    recreate_mode = "always" if bind.dialect.name == "sqlite" else "auto"
    with op.batch_alter_table("RECON_RPT_PARAM_LOV", recreate=recreate_mode) as batch_op:
        batch_op.add_column(
            sa.Column(
                "SHARED_LOV_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_RPT_SHARED_LOV.ID", name="fk_recon_rpt_param_lov_shared"),
                nullable=True,
            )
        )
        batch_op.drop_constraint("ck_recon_rpt_param_lov_type", type_="check")
        batch_op.create_check_constraint(
            "ck_recon_rpt_param_lov_type",
            "LOV_TYPE IN ('NONE', 'STATIC', 'SQL', 'LOOKUP', 'SHARED')",
        )

    menu_exists = bind.execute(
        text("SELECT 1 FROM RECON_MENU WHERE CODE = :code"),
        {"code": "report_lov"},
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
                "code": "report_lov",
                "path": "/report-lovs",
                "icon": "lucide:list-filter",
                "label": "Thư viện LOV",
                "grp": "CAU_HINH",
                "ord": 48,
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
            {"rid": int(owner_role_id), "menu": "report_lov"},
        ).scalar_one_or_none()
        if granted is None:
            bind.execute(
                text(
                    "INSERT INTO RECON_ROLE_MENU (ROLE_ID, MENU_CODE, GRANTED_BY, GRANTED_AT) "
                    "VALUES (:rid, :menu, 'SEED', :now)"
                ),
                {"rid": int(owner_role_id), "menu": "report_lov", "now": now},
            )


def downgrade() -> None:
    bind = op.get_bind()
    shared_refs = (
        bind.execute(
            text(
                "SELECT COUNT(*) FROM RECON_RPT_PARAM_LOV "
                "WHERE SHARED_LOV_ID IS NOT NULL OR LOV_TYPE = 'SHARED'"
            )
        ).scalar()
        or 0
    )
    if shared_refs:
        raise RuntimeError(
            f"Không downgrade được: còn {shared_refs} tham số đang tham chiếu Shared LOV."
        )

    bind.execute(text("DELETE FROM RECON_ROLE_MENU WHERE MENU_CODE = 'report_lov' AND GRANTED_BY = 'SEED'"))
    bind.execute(text("DELETE FROM RECON_MENU WHERE CODE = 'report_lov'"))

    recreate_mode = "always" if bind.dialect.name == "sqlite" else "auto"
    with op.batch_alter_table("RECON_RPT_PARAM_LOV", recreate=recreate_mode) as batch_op:
        batch_op.drop_column("SHARED_LOV_ID")
        batch_op.drop_constraint("ck_recon_rpt_param_lov_type", type_="check")
        batch_op.create_check_constraint(
            "ck_recon_rpt_param_lov_type",
            "LOV_TYPE IN ('NONE', 'STATIC', 'SQL', 'LOOKUP')",
        )

    op.drop_table("RECON_RPT_SHARED_LOV")
