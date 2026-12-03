"""visual_field_alignment

Revision ID: 0021_visual_field_alignment
Revises: 0020_shared_lov
Create Date: 2026-12-03

Task 113 Bước 5: Thêm cột ALIGNMENT (nullable: LEFT/CENTER/RIGHT) vào
RECON_RPT_VISUAL_FIELD để cấu hình canh lề theo từng trường/measure trong Studio.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0021_visual_field_alignment"
down_revision: Union[str, None] = "0020_shared_lov"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    recreate_mode = "always" if bind.dialect.name == "sqlite" else "auto"
    with op.batch_alter_table("RECON_RPT_VISUAL_FIELD", recreate=recreate_mode) as batch_op:
        batch_op.add_column(sa.Column("ALIGNMENT", sa.String(10), nullable=True))
        batch_op.create_check_constraint(
            "ck_recon_rpt_visual_field_align",
            "ALIGNMENT IS NULL OR ALIGNMENT IN ('LEFT', 'CENTER', 'RIGHT')",
        )


def downgrade() -> None:
    bind = op.get_bind()
    recreate_mode = "always" if bind.dialect.name == "sqlite" else "auto"
    with op.batch_alter_table("RECON_RPT_VISUAL_FIELD", recreate=recreate_mode) as batch_op:
        batch_op.drop_constraint("ck_recon_rpt_visual_field_align", type_="check")
        batch_op.drop_column("ALIGNMENT")
