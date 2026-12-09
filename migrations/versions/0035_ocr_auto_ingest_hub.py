"""ocr_auto_ingest_hub

Revision ID: 0035_ocr_auto_ingest_hub
Revises: 0034_ocr_document_studio
Create Date: 2026-12-09

Task 130: Kênh nạp chứng từ tự động đa nguồn (Watch Folder Server · Web API · Web UI Queue).
- Tạo bảng RECON_OCR_INGEST_CHANNEL.
- Mở rộng RECON_OCR_BATCH thêm CHANNEL_ID, SOURCE_CHANNEL.
- Mở rộng RECON_OCR_DOC thêm EXTERNAL_REF_ID, SOURCE_ORIGINAL_PATH và index dedup.
Tương thích SQLite batch mode và Oracle.
"""

from __future__ import annotations

from typing import Literal, Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.db.metadata import JsonText

revision: str = "0035_ocr_auto_ingest_hub"
down_revision: Union[str, None] = "0034_ocr_document_studio"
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
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())
    recreate_mode: Literal["always", "auto"] = "always" if bind.dialect.name == "sqlite" else "auto"

    if "RECON_OCR_INGEST_CHANNEL" not in existing_tables:
        op.create_table(
            "RECON_OCR_INGEST_CHANNEL",
            _id_column(),
            sa.Column("CODE", sa.String(60), nullable=False),
            sa.Column("NAME", sa.String(200), nullable=False),
            sa.Column("DESCRIPTION", sa.String(500), nullable=True),
            sa.Column("CHANNEL_TYPE", sa.String(20), nullable=False, server_default="WATCH_FOLDER"),
            sa.Column("DOC_TYPE_CODE", sa.String(60), nullable=False, server_default="AUTO"),
            sa.Column(
                "PROVIDER_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_OCR_PROVIDER.ID", name="fk_recon_ocr_channel_provider"),
                nullable=True,
            ),
            sa.Column("WATCH_SUBPATH", sa.String(300), nullable=True),
            sa.Column("POLL_INTERVAL_SEC", sa.Integer(), nullable=False, server_default="30"),
            sa.Column("ALLOWED_EXTS_JSON", JsonText(), nullable=True),
            sa.Column("API_KEY_HASH", sa.String(128), nullable=True),
            sa.Column("API_KEY_ENC", sa.String(2000), nullable=True),
            sa.Column("MAX_FILE_MB", sa.Integer(), nullable=False, server_default="25"),
            sa.Column("DEDUP_MODE", sa.String(20), nullable=False, server_default="SHA256"),
            sa.Column("LAST_SCAN_AT", sa.DateTime(), nullable=True),
            sa.Column("LAST_SCAN_STATUS", sa.String(20), nullable=True),
            sa.Column("LAST_ERROR", sa.String(1000), nullable=True),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.UniqueConstraint("CODE", name="uq_recon_ocr_channel_code"),
            sa.CheckConstraint("CHANNEL_TYPE IN ('WATCH_FOLDER', 'HTTP_API')", name="ck_recon_ocr_channel_type"),
            sa.CheckConstraint("DEDUP_MODE IN ('SHA256', 'EXTERNAL_REF', 'NONE')", name="ck_recon_ocr_channel_dedup"),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_ocr_channel_active"),
        )
        op.create_index("ix_recon_ocr_channel_type_active", "RECON_OCR_INGEST_CHANNEL", ["CHANNEL_TYPE", "IS_ACTIVE"])

    if "RECON_OCR_BATCH" in existing_tables:
        batch_cols = {c["name"].upper() for c in insp.get_columns("RECON_OCR_BATCH")}
        batch_fks = {str(fk["name"]) for fk in insp.get_foreign_keys("RECON_OCR_BATCH") if fk.get("name")}
        batch_cks = {str(ck["name"]) for ck in insp.get_check_constraints("RECON_OCR_BATCH") if ck.get("name")}
        batch_idxs = {str(ix["name"]) for ix in insp.get_indexes("RECON_OCR_BATCH") if ix.get("name")}

        with op.batch_alter_table("RECON_OCR_BATCH", recreate=recreate_mode) as batch_op:
            if "CHANNEL_ID" not in batch_cols:
                batch_op.add_column(
                    sa.Column(
                        "CHANNEL_ID",
                        sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                        nullable=True,
                    )
                )
            if "SOURCE_CHANNEL" not in batch_cols:
                batch_op.add_column(
                    sa.Column("SOURCE_CHANNEL", sa.String(20), nullable=False, server_default="WEB_UI")
                )
            if "fk_recon_ocr_batch_channel" not in batch_fks:
                batch_op.create_foreign_key(
                    "fk_recon_ocr_batch_channel",
                    "RECON_OCR_INGEST_CHANNEL",
                    ["CHANNEL_ID"],
                    ["ID"],
                )
            if not any("ck_recon_ocr_batch_source_ch" in ck for ck in batch_cks):
                batch_op.create_check_constraint(
                    "ck_recon_ocr_batch_source_ch",
                    "SOURCE_CHANNEL IN ('WEB_UI', 'WATCH_FOLDER', 'HTTP_API')",
                )

        if "ix_recon_ocr_batch_channel" not in batch_idxs:
            op.create_index("ix_recon_ocr_batch_channel", "RECON_OCR_BATCH", ["CHANNEL_ID"])
        if "ix_recon_ocr_batch_source_channel" not in batch_idxs:
            op.create_index("ix_recon_ocr_batch_source_channel", "RECON_OCR_BATCH", ["SOURCE_CHANNEL"])

    if "RECON_OCR_DOC" in existing_tables:
        doc_cols = {c["name"].upper() for c in insp.get_columns("RECON_OCR_DOC")}
        doc_idxs = {str(ix["name"]) for ix in insp.get_indexes("RECON_OCR_DOC") if ix.get("name")}

        with op.batch_alter_table("RECON_OCR_DOC", recreate=recreate_mode) as batch_op:
            if "EXTERNAL_REF_ID" not in doc_cols:
                batch_op.add_column(sa.Column("EXTERNAL_REF_ID", sa.String(160), nullable=True))
            if "SOURCE_ORIGINAL_PATH" not in doc_cols:
                batch_op.add_column(sa.Column("SOURCE_ORIGINAL_PATH", sa.String(500), nullable=True))

        if "ix_recon_ocr_doc_sha256" not in doc_idxs:
            op.create_index("ix_recon_ocr_doc_sha256", "RECON_OCR_DOC", ["FILE_SHA256"])
        if "ix_recon_ocr_doc_ext_ref" not in doc_idxs:
            op.create_index("ix_recon_ocr_doc_ext_ref", "RECON_OCR_DOC", ["EXTERNAL_REF_ID"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())
    recreate_mode: Literal["always", "auto"] = "always" if bind.dialect.name == "sqlite" else "auto"

    if "RECON_OCR_DOC" in existing_tables:
        doc_cols = {c["name"].upper() for c in insp.get_columns("RECON_OCR_DOC")}
        doc_idxs = {str(ix["name"]) for ix in insp.get_indexes("RECON_OCR_DOC") if ix.get("name")}
        if "ix_recon_ocr_doc_ext_ref" in doc_idxs:
            op.drop_index("ix_recon_ocr_doc_ext_ref", table_name="RECON_OCR_DOC")
        if "ix_recon_ocr_doc_sha256" in doc_idxs:
            op.drop_index("ix_recon_ocr_doc_sha256", table_name="RECON_OCR_DOC")
        with op.batch_alter_table("RECON_OCR_DOC", recreate=recreate_mode) as batch_op:
            for col_name in ("SOURCE_ORIGINAL_PATH", "EXTERNAL_REF_ID"):
                if col_name in doc_cols:
                    batch_op.drop_column(col_name)

    if "RECON_OCR_BATCH" in existing_tables:
        batch_cols = {c["name"].upper() for c in insp.get_columns("RECON_OCR_BATCH")}
        batch_fks = {str(fk["name"]) for fk in insp.get_foreign_keys("RECON_OCR_BATCH") if fk.get("name")}
        batch_cks = {str(ck["name"]) for ck in insp.get_check_constraints("RECON_OCR_BATCH") if ck.get("name")}
        batch_idxs = {str(ix["name"]) for ix in insp.get_indexes("RECON_OCR_BATCH") if ix.get("name")}
        if "ix_recon_ocr_batch_source_channel" in batch_idxs:
            op.drop_index("ix_recon_ocr_batch_source_channel", table_name="RECON_OCR_BATCH")
        if "ix_recon_ocr_batch_channel" in batch_idxs:
            op.drop_index("ix_recon_ocr_batch_channel", table_name="RECON_OCR_BATCH")
        with op.batch_alter_table("RECON_OCR_BATCH", recreate=recreate_mode) as batch_op:
            if any("ck_recon_ocr_batch_source_ch" in ck for ck in batch_cks):
                batch_op.drop_constraint("ck_recon_ocr_batch_source_ch", type_="check")
            if any("fk_recon_ocr_batch_channel" in fk for fk in batch_fks):
                batch_op.drop_constraint("fk_recon_ocr_batch_channel", type_="foreignkey")
            for col_name in ("SOURCE_CHANNEL", "CHANNEL_ID"):
                if col_name in batch_cols:
                    batch_op.drop_column(col_name)

    if "RECON_OCR_INGEST_CHANNEL" in existing_tables:
        op.drop_table("RECON_OCR_INGEST_CHANNEL")
