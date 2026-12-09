"""ocr_document_studio

Revision ID: 0034_ocr_document_studio
Revises: 0033_outbound_webhook_payload_template
Create Date: 2026-12-09

Task 128 (OCR-STUDIO-01): OCR Document Studio đa chứng từ (6 bảng + seed 4 loại chuẩn INVOICE/PO/SO/DO).
Tương thích SQLite batch mode và Oracle.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.db.metadata import DecimalText, JsonText
from app.schemas.ocr import DEFAULT_OCR_DOC_TYPES

revision: str = "0034_ocr_document_studio"
down_revision: Union[str, None] = "0033_outbound_webhook_payload_template"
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

    if "RECON_OCR_DOC_TYPE" not in existing:
        op.create_table(
            "RECON_OCR_DOC_TYPE",
            _id_column(),
            sa.Column("CODE", sa.String(60), nullable=False),
            sa.Column("NAME", sa.String(200), nullable=False),
            sa.Column("DESCRIPTION", sa.String(500), nullable=True),
            sa.Column("HEADER_SCHEMA_JSON", JsonText(), nullable=False),
            sa.Column("LINE_SCHEMA_JSON", JsonText(), nullable=False),
            sa.Column("VALIDATION_RULES_JSON", JsonText(), nullable=False),
            sa.Column("PROMPT_ADDENDUM", sa.Text(), nullable=True),
            sa.Column("OLLAMA_EXTENSION_JSON", JsonText(), nullable=True),
            sa.Column(
                "TARGET_DATASET_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_DATASET.ID", name="fk_recon_ocr_doctype_ds"),
                nullable=True,
            ),
            sa.Column("IS_SYSTEM", sa.String(1), nullable=False, server_default="N"),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.UniqueConstraint("CODE", name="uq_recon_ocr_doctype_code"),
            sa.CheckConstraint("IS_SYSTEM IN ('Y', 'N')", name="ck_recon_ocr_doctype_sys"),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_ocr_doctype_active"),
        )

    if "RECON_OCR_PROVIDER" not in existing:
        op.create_table(
            "RECON_OCR_PROVIDER",
            _id_column(),
            sa.Column("CODE", sa.String(60), nullable=False),
            sa.Column("NAME", sa.String(200), nullable=False),
            sa.Column("PROVIDER_TYPE", sa.String(30), nullable=False),
            sa.Column("BASE_URL", sa.String(1000), nullable=True),
            sa.Column("MODEL_NAME", sa.String(120), nullable=True),
            sa.Column("EXEC_MODE", sa.String(20), nullable=False, server_default="TEXT_ONLY"),
            sa.Column("API_KEY_ENC", sa.String(2000), nullable=True),
            sa.Column("HEADERS_ENC", sa.Text(), nullable=True),
            sa.Column("TIMEOUT_SEC", sa.Integer(), nullable=False, server_default="60"),
            sa.Column("PRIORITY", sa.Integer(), nullable=False, server_default="10"),
            sa.Column(
                "FALLBACK_PROVIDER_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_OCR_PROVIDER.ID", name="fk_recon_ocr_provider_fb"),
                nullable=True,
            ),
            sa.Column("ALLOW_PRIVATE_NET", sa.String(1), nullable=False, server_default="N"),
            sa.Column("EXTRA_CONFIG_JSON", JsonText(), nullable=True),
            sa.Column("IS_DEFAULT", sa.String(1), nullable=False, server_default="N"),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.UniqueConstraint("CODE", name="uq_recon_ocr_provider_code"),
            sa.CheckConstraint(
                "PROVIDER_TYPE IN ('OFFLINE_RULE', 'OPENAI_COMPATIBLE', 'GEMINI', 'ANTHROPIC', 'OLLAMA_LOCAL')",
                name="ck_recon_ocr_provider_type",
            ),
            sa.CheckConstraint("EXEC_MODE IN ('TEXT_ONLY', 'VISION')", name="ck_recon_ocr_provider_mode"),
            sa.CheckConstraint("ALLOW_PRIVATE_NET IN ('Y', 'N')", name="ck_recon_ocr_provider_privnet"),
            sa.CheckConstraint("IS_DEFAULT IN ('Y', 'N')", name="ck_recon_ocr_provider_default"),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_ocr_provider_active"),
        )

    if "RECON_OCR_PARTNER_HINT" not in existing:
        op.create_table(
            "RECON_OCR_PARTNER_HINT",
            _id_column(),
            sa.Column(
                "DOC_TYPE_CODE",
                sa.String(60),
                sa.ForeignKey("RECON_OCR_DOC_TYPE.CODE", name="fk_recon_ocr_hint_doctype"),
                nullable=False,
            ),
            sa.Column("PARTNER_KEY", sa.String(120), nullable=False),
            sa.Column("PARTNER_NAME", sa.String(200), nullable=True),
            sa.Column("HINT_TEXT", sa.Text(), nullable=False),
            sa.Column("FEW_SHOT_JSON", JsonText(), nullable=True),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("DOC_TYPE_CODE", "PARTNER_KEY", name="uq_recon_ocr_hint_type_partner"),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_ocr_hint_active"),
        )
        op.create_index("ix_recon_ocr_hint_doctype", "RECON_OCR_PARTNER_HINT", ["DOC_TYPE_CODE"])

    if "RECON_OCR_BATCH" not in existing:
        op.create_table(
            "RECON_OCR_BATCH",
            _id_column(),
            sa.Column("BATCH_NO", sa.String(60), nullable=False),
            sa.Column("DOC_TYPE_CODE", sa.String(60), nullable=False, server_default="AUTO"),
            sa.Column(
                "PROVIDER_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_OCR_PROVIDER.ID", name="fk_recon_ocr_batch_provider"),
                nullable=True,
            ),
            sa.Column("STATUS", sa.String(20), nullable=False, server_default="QUEUED"),
            sa.Column("TOTAL_FILES", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("DONE_FILES", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("FAILED_FILES", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("FINISHED_AT", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("BATCH_NO", name="uq_recon_ocr_batch_no"),
            sa.CheckConstraint(
                "STATUS IN ('QUEUED', 'PROCESSING', 'DONE', 'PARTIAL', 'FAILED')",
                name="ck_recon_ocr_batch_status",
            ),
        )
        op.create_index("ix_recon_ocr_batch_created", "RECON_OCR_BATCH", ["CREATED_AT"])

    if "RECON_OCR_DOC" not in existing:
        op.create_table(
            "RECON_OCR_DOC",
            _id_column(),
            sa.Column(
                "BATCH_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_OCR_BATCH.ID", ondelete="CASCADE", name="fk_recon_ocr_doc_batch"),
                nullable=False,
            ),
            sa.Column("FILE_NAME", sa.String(260), nullable=False),
            sa.Column("FILE_EXT", sa.String(20), nullable=False),
            sa.Column("FILE_SIZE_BYTES", sa.BigInteger().with_variant(sa.Integer, "sqlite"), nullable=False, server_default="0"),
            sa.Column("FILE_SHA256", sa.String(64), nullable=True),
            sa.Column("STORAGE_PATH", sa.String(500), nullable=True),
            sa.Column("SOURCE_KIND", sa.String(20), nullable=False),
            sa.Column("DOC_TYPE_CODE", sa.String(60), nullable=False),
            sa.Column("EXTRACTION_METHOD", sa.String(40), nullable=False, server_default="OFFLINE_RULE"),
            sa.Column("HEADER_JSON", JsonText(), nullable=True),
            sa.Column("RAW_OCR_JSON", JsonText(), nullable=True),
            sa.Column("VALIDATION_JSON", JsonText(), nullable=True),
            sa.Column("CONFIDENCE_SCORE", DecimalText(), nullable=True),
            sa.Column("REVIEW_STATUS", sa.String(20), nullable=False, server_default="PENDING"),
            sa.Column("REVIEW_NOTE", sa.String(1000), nullable=True),
            sa.Column("ERROR_MESSAGE", sa.String(1000), nullable=True),
            sa.Column(
                "EXPORTED_DATASET_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_DATASET.ID", name="fk_recon_ocr_doc_dataset"),
                nullable=True,
            ),
            sa.Column("LOCKED_BY", sa.String(100), nullable=True),
            sa.Column("LOCKED_AT", sa.DateTime(), nullable=True),
            sa.Column("PURGED_AT", sa.DateTime(), nullable=True),
            sa.Column("PURGED_BY", sa.String(60), nullable=True),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.CheckConstraint(
                "SOURCE_KIND IN ('XML', 'PDF_TEXT', 'PDF_SCAN', 'IMAGE', 'EXCEL', 'DOCX')",
                name="ck_recon_ocr_doc_source_kind",
            ),
            sa.CheckConstraint(
                "REVIEW_STATUS IN ('PENDING', 'AUTO_OK', 'NEEDS_REVIEW', 'APPROVED', 'REJECTED', 'FAILED')",
                name="ck_recon_ocr_doc_review_status",
            ),
        )
        op.create_index("ix_recon_ocr_doc_batch", "RECON_OCR_DOC", ["BATCH_ID"])
        op.create_index("ix_recon_ocr_doc_status_created", "RECON_OCR_DOC", ["REVIEW_STATUS", "CREATED_AT"])
        op.create_index("ix_recon_ocr_doc_type", "RECON_OCR_DOC", ["DOC_TYPE_CODE"])

    if "RECON_OCR_LINE" not in existing:
        op.create_table(
            "RECON_OCR_LINE",
            _id_column(),
            sa.Column(
                "DOC_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_OCR_DOC.ID", ondelete="CASCADE", name="fk_recon_ocr_line_doc"),
                nullable=False,
            ),
            sa.Column("LINE_NO", sa.Integer(), nullable=False),
            sa.Column("ITEM_CODE", sa.String(120), nullable=True),
            sa.Column("ITEM_NAME", sa.String(500), nullable=True),
            sa.Column("UNIT", sa.String(60), nullable=True),
            sa.Column("QTY_DEC", DecimalText(), nullable=True),
            sa.Column("UNIT_PRICE_DEC", DecimalText(), nullable=True),
            sa.Column("DISCOUNT_DEC", DecimalText(), nullable=True),
            sa.Column("TAX_RATE_DEC", DecimalText(), nullable=True),
            sa.Column("LINE_AMOUNT_DEC", DecimalText(), nullable=True),
            sa.Column("EXTRA_JSON", JsonText(), nullable=True),
            sa.Column("CONFIDENCE_SCORE", DecimalText(), nullable=True),
            sa.Column("NEEDS_REVIEW_YN", sa.String(1), nullable=False, server_default="N"),
            sa.CheckConstraint("NEEDS_REVIEW_YN IN ('Y', 'N')", name="ck_recon_ocr_line_review_yn"),
        )
        op.create_index("ix_recon_ocr_line_doc_no", "RECON_OCR_LINE", ["DOC_ID", "LINE_NO"])

    # Seed sẵn 4 loại chứng từ mặc định (idempotent)
    doc_type_tbl = sa.table(
        "RECON_OCR_DOC_TYPE",
        sa.column("CODE", sa.String(60)),
        sa.column("NAME", sa.String(200)),
        sa.column("DESCRIPTION", sa.String(500)),
        sa.column("HEADER_SCHEMA_JSON", JsonText()),
        sa.column("LINE_SCHEMA_JSON", JsonText()),
        sa.column("VALIDATION_RULES_JSON", JsonText()),
        sa.column("PROMPT_ADDENDUM", sa.Text()),
        sa.column("OLLAMA_EXTENSION_JSON", JsonText()),
        sa.column("IS_SYSTEM", sa.String(1)),
        sa.column("IS_ACTIVE", sa.String(1)),
        sa.column("CREATED_BY", sa.String(60)),
        sa.column("CREATED_AT", sa.DateTime()),
        sa.column("UPDATED_BY", sa.String(60)),
        sa.column("UPDATED_AT", sa.DateTime()),
        sa.column("ROW_VERSION", sa.Integer()),
    )
    existing_codes = {
        str(r[0]) for r in bind.execute(sa.select(doc_type_tbl.c.CODE)).fetchall()
    }
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for item in DEFAULT_OCR_DOC_TYPES:
        if item["code"] in existing_codes:
            continue
        bind.execute(
            doc_type_tbl.insert().values(
                CODE=item["code"],
                NAME=item["name"],
                DESCRIPTION=item["description"],
                HEADER_SCHEMA_JSON=item["header_schema"],
                LINE_SCHEMA_JSON=item["line_schema"],
                VALIDATION_RULES_JSON=item["validation_rules"],
                PROMPT_ADDENDUM=item["prompt_addendum"],
                OLLAMA_EXTENSION_JSON=item["ollama_extension"],
                IS_SYSTEM=item["is_system"],
                IS_ACTIVE="Y",
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_BY="system",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    if "RECON_OCR_LINE" in existing:
        op.drop_index("ix_recon_ocr_line_doc_no", table_name="RECON_OCR_LINE")
        op.drop_table("RECON_OCR_LINE")
    if "RECON_OCR_DOC" in existing:
        op.drop_index("ix_recon_ocr_doc_type", table_name="RECON_OCR_DOC")
        op.drop_index("ix_recon_ocr_doc_status_created", table_name="RECON_OCR_DOC")
        op.drop_index("ix_recon_ocr_doc_batch", table_name="RECON_OCR_DOC")
        op.drop_table("RECON_OCR_DOC")
    if "RECON_OCR_BATCH" in existing:
        op.drop_index("ix_recon_ocr_batch_created", table_name="RECON_OCR_BATCH")
        op.drop_table("RECON_OCR_BATCH")
    if "RECON_OCR_PARTNER_HINT" in existing:
        op.drop_index("ix_recon_ocr_hint_doctype", table_name="RECON_OCR_PARTNER_HINT")
        op.drop_table("RECON_OCR_PARTNER_HINT")
    if "RECON_OCR_PROVIDER" in existing:
        op.drop_table("RECON_OCR_PROVIDER")
    if "RECON_OCR_DOC_TYPE" in existing:
        op.drop_table("RECON_OCR_DOC_TYPE")
