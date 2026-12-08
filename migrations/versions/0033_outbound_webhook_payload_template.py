"""outbound_webhook_payload_template

Revision ID: 0033_outbound_webhook_payload_template
Revises: 0032_outbound_webhook_dest_auth
Create Date: 2026-12-07

Bổ sung PAYLOAD_MODE ('STANDARD' | 'DATA_ONLY' | 'SLACK_CHAT' | 'TEAMS_CARD' | 'CUSTOM_JSON')
và PAYLOAD_TEMPLATE (JSON AST Input Transformer chuẩn AWS EventBridge / Grafana) trên bảng
RECON_WEBHOOK_SUBSCRIPTION, tương thích SQLite batch mode & Oracle.
"""

from __future__ import annotations

from typing import Literal, Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0033_outbound_webhook_payload_template"
down_revision: Union[str, None] = "0032_outbound_webhook_dest_auth"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PAYLOAD_MODE_ALLOWED = "('STANDARD', 'DATA_ONLY', 'SLACK_CHAT', 'TEAMS_CARD', 'CUSTOM_JSON')"


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "RECON_WEBHOOK_SUBSCRIPTION" not in set(insp.get_table_names()):
        return

    existing_cols = {col["name"].upper() for col in insp.get_columns("RECON_WEBHOOK_SUBSCRIPTION")}
    existing_cks: set[str] = {
        str(ck["name"]) for ck in insp.get_check_constraints("RECON_WEBHOOK_SUBSCRIPTION") if ck.get("name")
    }
    recreate_mode: Literal["always", "auto"] = "always" if bind.dialect.name == "sqlite" else "auto"

    with op.batch_alter_table("RECON_WEBHOOK_SUBSCRIPTION", recreate=recreate_mode) as batch_op:
        if "PAYLOAD_MODE" not in existing_cols:
            batch_op.add_column(sa.Column("PAYLOAD_MODE", sa.String(30), nullable=False, server_default="STANDARD"))
        if "PAYLOAD_TEMPLATE" not in existing_cols:
            batch_op.add_column(sa.Column("PAYLOAD_TEMPLATE", sa.Text(), nullable=True))
        if not any("ck_recon_wh_sub_payload_mode" in ck for ck in existing_cks):
            batch_op.create_check_constraint(
                "ck_recon_wh_sub_payload_mode",
                f"PAYLOAD_MODE IN {_PAYLOAD_MODE_ALLOWED}",
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "RECON_WEBHOOK_SUBSCRIPTION" not in set(insp.get_table_names()):
        return

    existing_cols = {col["name"].upper() for col in insp.get_columns("RECON_WEBHOOK_SUBSCRIPTION")}
    existing_cks: set[str] = {
        str(ck["name"]) for ck in insp.get_check_constraints("RECON_WEBHOOK_SUBSCRIPTION") if ck.get("name")
    }
    recreate_mode: Literal["always", "auto"] = "always" if bind.dialect.name == "sqlite" else "auto"

    with op.batch_alter_table("RECON_WEBHOOK_SUBSCRIPTION", recreate=recreate_mode) as batch_op:
        if any("ck_recon_wh_sub_payload_mode" in ck for ck in existing_cks):
            batch_op.drop_constraint("ck_recon_wh_sub_payload_mode", type_="check")
        for col_name in ("PAYLOAD_TEMPLATE", "PAYLOAD_MODE"):
            if col_name in existing_cols:
                batch_op.drop_column(col_name)
