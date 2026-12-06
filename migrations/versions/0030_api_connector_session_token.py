"""api_connector_session_token

Revision ID: 0030_api_connector_session_token
Revises: 0029_outbound_webhooks
Create Date: 2026-12-06

Mở rộng check constraint ck_recon_api_conn_auth trên RECON_API_CONNECTOR
để hỗ trợ SESSION_TOKEN (Custom Login Endpoint & JSON/Header Token Extractor).
"""

from __future__ import annotations

from typing import Literal, Sequence, Union

from alembic import op

revision: str = "0030_api_connector_session_token"
down_revision: Union[str, None] = "0029_outbound_webhooks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_V1_AUTH_TYPES = "('NONE', 'API_KEY', 'BEARER', 'BASIC', 'OAUTH2_CLIENT_CREDENTIALS')"
_V2_AUTH_TYPES = "('NONE', 'API_KEY', 'BEARER', 'BASIC', 'OAUTH2_CLIENT_CREDENTIALS', 'SESSION_TOKEN')"


def _update_auth_type_constraint(allowed_sql: str) -> None:
    bind = op.get_bind()
    recreate_mode: Literal["always", "auto"] = "always" if bind.dialect.name == "sqlite" else "auto"
    with op.batch_alter_table("RECON_API_CONNECTOR", recreate=recreate_mode) as batch_op:
        batch_op.drop_constraint("ck_recon_api_conn_auth", type_="check")
        batch_op.create_check_constraint(
            "ck_recon_api_conn_auth",
            f"AUTH_TYPE IN {allowed_sql}",
        )


def upgrade() -> None:
    _update_auth_type_constraint(_V2_AUTH_TYPES)


def downgrade() -> None:
    _update_auth_type_constraint(_V1_AUTH_TYPES)
