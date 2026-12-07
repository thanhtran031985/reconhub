"""outbound_webhook_dest_auth

Revision ID: 0032_outbound_webhook_dest_auth
Revises: 0031_flow_execution_trace
Create Date: 2026-12-07

Bổ sung cấu hình xác thực đích 2 lớp (External Destination Auth: NONE / API_KEY / BEARER / BASIC / CONNECTOR
+ Custom Headers mã hóa Fernet) trên bảng RECON_WEBHOOK_SUBSCRIPTION theo chuẩn Enterprise Event Router
(AWS EventBridge Connections + Standard Webhooks), tương thích SQLite batch mode & Oracle.
"""

from __future__ import annotations

from typing import Literal, Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0032_outbound_webhook_dest_auth"
down_revision: Union[str, None] = "0031_flow_execution_trace"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_DEST_AUTH_ALLOWED = "('NONE', 'API_KEY', 'BEARER', 'BASIC', 'CONNECTOR')"


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "RECON_WEBHOOK_SUBSCRIPTION" not in set(insp.get_table_names()):
        return

    existing_cols = {col["name"].upper() for col in insp.get_columns("RECON_WEBHOOK_SUBSCRIPTION")}
    existing_fks: set[str] = {
        str(fk["name"]) for fk in insp.get_foreign_keys("RECON_WEBHOOK_SUBSCRIPTION") if fk.get("name")
    }
    existing_cks: set[str] = {
        str(ck["name"]) for ck in insp.get_check_constraints("RECON_WEBHOOK_SUBSCRIPTION") if ck.get("name")
    }
    recreate_mode: Literal["always", "auto"] = "always" if bind.dialect.name == "sqlite" else "auto"

    with op.batch_alter_table("RECON_WEBHOOK_SUBSCRIPTION", recreate=recreate_mode) as batch_op:
        if "DEST_AUTH_TYPE" not in existing_cols:
            batch_op.add_column(sa.Column("DEST_AUTH_TYPE", sa.String(30), nullable=False, server_default="NONE"))
        if "API_CONNECTOR_ID" not in existing_cols:
            batch_op.add_column(
                sa.Column(
                    "API_CONNECTOR_ID",
                    sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                    nullable=True,
                )
            )
        if "DEST_AUTH_CONFIG_ENC" not in existing_cols:
            batch_op.add_column(sa.Column("DEST_AUTH_CONFIG_ENC", sa.Text(), nullable=True))
        if "CUSTOM_HEADERS_ENC" not in existing_cols:
            batch_op.add_column(sa.Column("CUSTOM_HEADERS_ENC", sa.Text(), nullable=True))
        if "fk_recon_wh_sub_conn" not in existing_fks:
            batch_op.create_foreign_key(
                "fk_recon_wh_sub_conn",
                "RECON_API_CONNECTOR",
                ["API_CONNECTOR_ID"],
                ["ID"],
                ondelete="SET NULL",
            )
        if not any("ck_recon_wh_sub_dest_auth" in ck for ck in existing_cks):
            batch_op.create_check_constraint(
                "ck_recon_wh_sub_dest_auth",
                f"DEST_AUTH_TYPE IN {_DEST_AUTH_ALLOWED}",
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "RECON_WEBHOOK_SUBSCRIPTION" not in set(insp.get_table_names()):
        return

    existing_cols = {col["name"].upper() for col in insp.get_columns("RECON_WEBHOOK_SUBSCRIPTION")}
    existing_fks: set[str] = {
        str(fk["name"]) for fk in insp.get_foreign_keys("RECON_WEBHOOK_SUBSCRIPTION") if fk.get("name")
    }
    existing_cks: set[str] = {
        str(ck["name"]) for ck in insp.get_check_constraints("RECON_WEBHOOK_SUBSCRIPTION") if ck.get("name")
    }
    recreate_mode: Literal["always", "auto"] = "always" if bind.dialect.name == "sqlite" else "auto"

    with op.batch_alter_table("RECON_WEBHOOK_SUBSCRIPTION", recreate=recreate_mode) as batch_op:
        if any("ck_recon_wh_sub_dest_auth" in ck for ck in existing_cks):
            batch_op.drop_constraint("ck_recon_wh_sub_dest_auth", type_="check")
        if any("fk_recon_wh_sub_conn" in fk for fk in existing_fks):
            batch_op.drop_constraint("fk_recon_wh_sub_conn", type_="foreignkey")
        for col_name in ("CUSTOM_HEADERS_ENC", "DEST_AUTH_CONFIG_ENC", "API_CONNECTOR_ID", "DEST_AUTH_TYPE"):
            if col_name in existing_cols:
                batch_op.drop_column(col_name)
