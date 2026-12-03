"""report_studio_extended_charts

Revision ID: 0022_report_studio_extended_charts
Revises: 0021_visual_field_alignment
Create Date: 2026-12-03

Task 114 Bước 1: Mở rộng check constraint ck_recon_rpt_visual_type trên
RECON_RPT_VISUAL để hỗ trợ PIE, DONUT, TREEMAP, AREA, COMBO.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0022_report_studio_extended_charts"
down_revision: Union[str, None] = "0021_visual_field_alignment"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_V1_TYPES = "('TABLE', 'MATRIX', 'KPI', 'BAR', 'LINE')"
_V2_TYPES = "('TABLE', 'MATRIX', 'KPI', 'BAR', 'LINE', 'PIE', 'DONUT', 'TREEMAP', 'AREA', 'COMBO')"


def _update_visual_type_constraint(allowed_sql: str) -> None:
    bind = op.get_bind()
    recreate_mode = "always" if bind.dialect.name == "sqlite" else "auto"
    with op.batch_alter_table("RECON_RPT_VISUAL", recreate=recreate_mode) as batch_op:
        batch_op.drop_constraint("ck_recon_rpt_visual_type", type_="check")
        batch_op.create_check_constraint(
            "ck_recon_rpt_visual_type",
            f"VISUAL_TYPE IN {allowed_sql}",
        )


def upgrade() -> None:
    _update_visual_type_constraint(_V2_TYPES)


def downgrade() -> None:
    _update_visual_type_constraint(_V1_TYPES)
