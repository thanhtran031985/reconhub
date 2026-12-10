"""internal_chat_core

Revision ID: 0036_internal_chat_core
Revises: 0035_ocr_auto_ingest_hub
Create Date: 2026-12-10

Task 131: Chat nội bộ GĐ1 (Phương án C) — 4 bảng:
- RECON_CHAT_ROOM
- RECON_CHAT_MEMBER
- RECON_CHAT_MESSAGE
- RECON_CHAT_ATTACHMENT
Tương thích SQLite batch mode và Oracle.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.db.metadata import JsonText

revision: str = "0036_internal_chat_core"
down_revision: Union[str, None] = "0035_ocr_auto_ingest_hub"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _id_column() -> sa.Column[int]:
    return sa.Column(
        "ID",
        sa.BigInteger().with_variant(sa.Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())

    if "RECON_CHAT_ROOM" not in existing:
        op.create_table(
            "RECON_CHAT_ROOM",
            _id_column(),
            sa.Column("ROOM_TYPE", sa.String(20), nullable=False, server_default="DIRECT"),
            sa.Column("DIRECT_KEY", sa.String(60), nullable=True),
            sa.Column("NAME", sa.String(200), nullable=True),
            sa.Column("DESCRIPTION", sa.String(500), nullable=True),
            sa.Column("CONTEXT_ENTITY", sa.String(40), nullable=True),
            sa.Column("CONTEXT_ID", sa.String(80), nullable=True),
            sa.Column("LAST_MESSAGE_ID", sa.BigInteger().with_variant(sa.Integer, "sqlite"), nullable=True),
            sa.Column("LAST_MESSAGE_AT", sa.DateTime(), nullable=True),
            sa.Column("IS_ARCHIVED", sa.String(1), nullable=False, server_default="N"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.UniqueConstraint("DIRECT_KEY", name="uq_recon_chat_room_direct_key"),
            sa.CheckConstraint("ROOM_TYPE IN ('DIRECT', 'GROUP', 'CONTEXT')", name="ck_recon_chat_room_type"),
            sa.CheckConstraint("IS_ARCHIVED IN ('Y', 'N')", name="ck_recon_chat_room_archived"),
        )
        op.create_index("ix_recon_chat_room_last_msg", "RECON_CHAT_ROOM", ["IS_ARCHIVED", "LAST_MESSAGE_AT"])
        op.create_index("ix_recon_chat_room_context", "RECON_CHAT_ROOM", ["CONTEXT_ENTITY", "CONTEXT_ID"])

    if "RECON_CHAT_MEMBER" not in existing:
        op.create_table(
            "RECON_CHAT_MEMBER",
            _id_column(),
            sa.Column(
                "ROOM_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_CHAT_ROOM.ID", ondelete="CASCADE", name="fk_recon_chat_member_room"),
                nullable=False,
            ),
            sa.Column(
                "USER_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_USER.ID", name="fk_recon_chat_member_user"),
                nullable=False,
            ),
            sa.Column("MEMBER_ROLE", sa.String(20), nullable=False, server_default="MEMBER"),
            sa.Column("LAST_READ_MSG_ID", sa.BigInteger().with_variant(sa.Integer, "sqlite"), nullable=True),
            sa.Column("MUTED_YN", sa.String(1), nullable=False, server_default="N"),
            sa.Column("JOINED_AT", sa.DateTime(), nullable=False),
            sa.Column("LEFT_AT", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("ROOM_ID", "USER_ID", name="uq_recon_chat_member_room_user"),
            sa.CheckConstraint("MEMBER_ROLE IN ('OWNER', 'MEMBER')", name="ck_recon_chat_member_role"),
            sa.CheckConstraint("MUTED_YN IN ('Y', 'N')", name="ck_recon_chat_member_muted"),
        )
        op.create_index("ix_recon_chat_member_user_active", "RECON_CHAT_MEMBER", ["USER_ID", "LEFT_AT"])

    if "RECON_CHAT_MESSAGE" not in existing:
        op.create_table(
            "RECON_CHAT_MESSAGE",
            _id_column(),
            sa.Column(
                "ROOM_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_CHAT_ROOM.ID", ondelete="CASCADE", name="fk_recon_chat_msg_room"),
                nullable=False,
            ),
            sa.Column(
                "SENDER_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_USER.ID", name="fk_recon_chat_msg_sender"),
                nullable=False,
            ),
            sa.Column("BODY_TEXT", sa.Text(), nullable=False),
            sa.Column(
                "REPLY_TO_MSG_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_CHAT_MESSAGE.ID", name="fk_recon_chat_msg_reply"),
                nullable=True,
            ),
            sa.Column("MENTIONS_JSON", JsonText(), nullable=True),
            sa.Column("CONTEXT_REFS_JSON", JsonText(), nullable=True),
            sa.Column("EDITED_AT", sa.DateTime(), nullable=True),
            sa.Column("DELETED_AT", sa.DateTime(), nullable=True),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_recon_chat_msg_room_id", "RECON_CHAT_MESSAGE", ["ROOM_ID", "ID"])

    if "RECON_CHAT_ATTACHMENT" not in existing:
        op.create_table(
            "RECON_CHAT_ATTACHMENT",
            _id_column(),
            sa.Column(
                "MESSAGE_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_CHAT_MESSAGE.ID", ondelete="CASCADE", name="fk_recon_chat_att_msg"),
                nullable=False,
            ),
            sa.Column(
                "ROOM_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_CHAT_ROOM.ID", ondelete="CASCADE", name="fk_recon_chat_att_room"),
                nullable=False,
            ),
            sa.Column("FILE_NAME", sa.String(260), nullable=False),
            sa.Column("FILE_EXT", sa.String(20), nullable=False),
            sa.Column("FILE_SIZE_BYTES", sa.BigInteger().with_variant(sa.Integer, "sqlite"), nullable=False, server_default="0"),
            sa.Column("FILE_SHA256", sa.String(64), nullable=True),
            sa.Column("STORAGE_PATH", sa.String(500), nullable=True),
            sa.Column("PURGED_AT", sa.DateTime(), nullable=True),
            sa.Column("PURGED_BY", sa.String(60), nullable=True),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_recon_chat_att_msg", "RECON_CHAT_ATTACHMENT", ["MESSAGE_ID"])
        op.create_index("ix_recon_chat_att_room", "RECON_CHAT_ATTACHMENT", ["ROOM_ID"])


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    for tbl in ("RECON_CHAT_ATTACHMENT", "RECON_CHAT_MESSAGE", "RECON_CHAT_MEMBER", "RECON_CHAT_ROOM"):
        if tbl in existing:
            op.drop_table(tbl)
