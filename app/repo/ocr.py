"""Repository SQLAlchemy Core cho OCR Document Studio (Task 128).

Hỗ trợ song song SQLite và Oracle (tránh cú pháp đặc thù engine, dùng ``pk_from_insert``,
``utc_now_naive()`` và batch query chống N+1).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, case, delete, func, or_, select

from app.core.time import to_iso, utc_now_naive
from app.db.helpers import chunked_ints, pk_from_insert
from app.db.metadata import (
    recon_ocr_batch,
    recon_ocr_doc,
    recon_ocr_doc_type,
    recon_ocr_ingest_channel,
    recon_ocr_line,
    recon_ocr_partner_hint,
    recon_ocr_provider,
)
from app.schemas.ocr import DEFAULT_OCR_DOC_TYPES, normalize_fallback_models, normalize_thinking_level


def _dec_str(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, Decimal):
        return format(val, "f")
    return str(val)


def serialize_doc_type(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["ID"]),
        "code": str(row["CODE"]),
        "name": str(row["NAME"]),
        "description": row["DESCRIPTION"] or "",
        "header_schema": row["HEADER_SCHEMA_JSON"] or [],
        "line_schema": row["LINE_SCHEMA_JSON"] or [],
        "validation_rules": row["VALIDATION_RULES_JSON"] or {},
        "prompt_addendum": row["PROMPT_ADDENDUM"] or "",
        "ollama_extension": row["OLLAMA_EXTENSION_JSON"] or {},
        "target_dataset_id": int(row["TARGET_DATASET_ID"]) if row["TARGET_DATASET_ID"] is not None else None,
        "is_system": str(row["IS_SYSTEM"]).upper() == "Y",
        "is_active": str(row["IS_ACTIVE"]).upper() == "Y",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
        "row_version": int(row["ROW_VERSION"]),
    }


def serialize_provider(row: Any) -> dict[str, Any]:
    """Serialize Provider an toàn — TUYỆT ĐỐI không lộ API_KEY_ENC hay HEADERS_ENC."""
    extra_cfg = row["EXTRA_CONFIG_JSON"] if isinstance(row["EXTRA_CONFIG_JSON"], dict) else {}
    return {
        "id": int(row["ID"]),
        "code": str(row["CODE"]),
        "name": str(row["NAME"]),
        "provider_type": str(row["PROVIDER_TYPE"]),
        "base_url": row["BASE_URL"] or "",
        "model_name": row["MODEL_NAME"] or "",
        "exec_mode": str(row["EXEC_MODE"]),
        "has_api_key": bool(row["API_KEY_ENC"]),
        "has_headers": bool(row["HEADERS_ENC"]),
        "timeout_sec": int(row["TIMEOUT_SEC"]),
        "priority": int(row["PRIORITY"]),
        "fallback_provider_id": int(row["FALLBACK_PROVIDER_ID"]) if row["FALLBACK_PROVIDER_ID"] is not None else None,
        "allow_private_net": str(row["ALLOW_PRIVATE_NET"]).upper() == "Y",
        "thinking_level": normalize_thinking_level(extra_cfg.get("thinking_level"), default="auto"),
        "enable_sql_reviewer": bool(extra_cfg.get("enable_sql_reviewer", False)),
        "fallback_models": normalize_fallback_models(
            extra_cfg.get("fallback_models"),
            primary_model=row["MODEL_NAME"] or "",
        ),
        "extra_config": extra_cfg,
        "is_default": str(row["IS_DEFAULT"]).upper() == "Y",
        "is_active": str(row["IS_ACTIVE"]).upper() == "Y",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
        "row_version": int(row["ROW_VERSION"]),
    }


def serialize_partner_hint(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["ID"]),
        "doc_type_code": str(row["DOC_TYPE_CODE"]),
        "partner_key": str(row["PARTNER_KEY"]),
        "partner_name": row["PARTNER_NAME"] or "",
        "hint_text": str(row["HINT_TEXT"]),
        "few_shot_json": row["FEW_SHOT_JSON"],
        "is_active": str(row["IS_ACTIVE"]).upper() == "Y",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
    }


def serialize_ingest_channel(row: Any) -> dict[str, Any]:
    """Serialize kênh nạp tự động — TUYỆT ĐỐI không lộ API_KEY_ENC hay API_KEY_HASH."""
    code = str(row["CODE"])
    exts_raw = row["ALLOWED_EXTS_JSON"]
    return {
        "id": int(row["ID"]),
        "code": code,
        "name": str(row["NAME"]),
        "description": row["DESCRIPTION"] or "",
        "channel_type": str(row["CHANNEL_TYPE"]),
        "doc_type_code": str(row["DOC_TYPE_CODE"]),
        "provider_id": int(row["PROVIDER_ID"]) if row["PROVIDER_ID"] is not None else None,
        "watch_subpath": row["WATCH_SUBPATH"] or "",
        "poll_interval_sec": int(row["POLL_INTERVAL_SEC"] or 30),
        "allowed_exts": list(exts_raw) if isinstance(exts_raw, list) else [],
        "has_api_key": bool(row["API_KEY_ENC"] or row["API_KEY_HASH"]),
        "api_ingest_path": f"/api/v1/ocr/ingest/{code}",
        "max_file_mb": int(row["MAX_FILE_MB"] or 25),
        "dedup_mode": str(row["DEDUP_MODE"] or "SHA256"),
        "last_scan_at": to_iso(row["LAST_SCAN_AT"]),
        "last_scan_status": row["LAST_SCAN_STATUS"] or "",
        "last_error": row["LAST_ERROR"] or "",
        "is_active": str(row["IS_ACTIVE"]).upper() == "Y",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
        "row_version": int(row["ROW_VERSION"]),
    }


def serialize_batch(row: Any) -> dict[str, Any]:
    row_get = row.get if hasattr(row, "get") else lambda k, d=None: row[k] if k in row else d
    raw_ch_id = row_get("CHANNEL_ID")
    return {
        "id": int(row["ID"]),
        "batch_no": str(row["BATCH_NO"]),
        "doc_type_code": str(row["DOC_TYPE_CODE"]),
        "provider_id": int(row["PROVIDER_ID"]) if row["PROVIDER_ID"] is not None else None,
        "channel_id": int(raw_ch_id) if raw_ch_id is not None else None,
        "source_channel": str(row_get("SOURCE_CHANNEL") or "WEB_UI"),
        "status": str(row["STATUS"]),
        "total_files": int(row["TOTAL_FILES"] or 0),
        "done_files": int(row["DONE_FILES"] or 0),
        "failed_files": int(row["FAILED_FILES"] or 0),
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "finished_at": to_iso(row["FINISHED_AT"]),
    }


def serialize_line(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["ID"]),
        "doc_id": int(row["DOC_ID"]),
        "line_no": int(row["LINE_NO"]),
        "item_code": row["ITEM_CODE"] or "",
        "item_name": row["ITEM_NAME"] or "",
        "unit": row["UNIT"] or "",
        "qty": _dec_str(row["QTY_DEC"]),
        "unit_price": _dec_str(row["UNIT_PRICE_DEC"]),
        "discount": _dec_str(row["DISCOUNT_DEC"]),
        "tax_rate": _dec_str(row["TAX_RATE_DEC"]),
        "line_amount": _dec_str(row["LINE_AMOUNT_DEC"]),
        "extra": row["EXTRA_JSON"] or {},
        "confidence_score": _dec_str(row["CONFIDENCE_SCORE"]),
        "needs_review": str(row["NEEDS_REVIEW_YN"]).upper() == "Y",
    }


def serialize_doc(row: Any, *, line_count: int | None = None) -> dict[str, Any]:
    row_get = row.get if hasattr(row, "get") else lambda k, d=None: row[k] if k in row else d
    header = row["HEADER_JSON"] if isinstance(row["HEADER_JSON"], dict) else {}
    validation = row["VALIDATION_JSON"] if isinstance(row["VALIDATION_JSON"], dict) else {}
    raw_ocr = row["RAW_OCR_JSON"] if isinstance(row["RAW_OCR_JSON"], dict) else {}
    raw_ch_id = row_get("_CHANNEL_ID")
    out: dict[str, Any] = {
        "id": int(row["ID"]),
        "batch_id": int(row["BATCH_ID"]),
        "file_name": str(row["FILE_NAME"]),
        "file_ext": str(row["FILE_EXT"]),
        "file_size_bytes": int(row["FILE_SIZE_BYTES"] or 0),
        "file_sha256": row["FILE_SHA256"] or "",
        "storage_path": row["STORAGE_PATH"] or "",
        "source_kind": str(row["SOURCE_KIND"]),
        "source_channel": str(row_get("_SOURCE_CHANNEL") or "WEB_UI"),
        "channel_id": int(raw_ch_id) if raw_ch_id is not None else None,
        "channel_code": str(row_get("_CHANNEL_CODE") or ""),
        "channel_name": str(row_get("_CHANNEL_NAME") or ""),
        "external_ref_id": str(row_get("EXTERNAL_REF_ID") or ""),
        "source_original_path": str(row_get("SOURCE_ORIGINAL_PATH") or ""),
        "doc_type_code": str(row["DOC_TYPE_CODE"]),
        "extraction_method": str(row["EXTRACTION_METHOD"]),
        "header": header,
        "raw_ocr": raw_ocr,
        "validation": validation,
        "confidence_score": _dec_str(row["CONFIDENCE_SCORE"]),
        "review_status": str(row["REVIEW_STATUS"]),
        "review_note": row["REVIEW_NOTE"] or "",
        "error_message": row["ERROR_MESSAGE"] or "",
        "exported_dataset_id": int(row["EXPORTED_DATASET_ID"]) if row["EXPORTED_DATASET_ID"] is not None else None,
        "approval_instance_id": (
            int(row_get("APPROVAL_INSTANCE_ID")) if row_get("APPROVAL_INSTANCE_ID") is not None else None
        ),
        "approval_state": str(row_get("APPROVAL_STATE") or "NONE"),
        "locked_by": row["LOCKED_BY"] or "",
        "locked_at": to_iso(row["LOCKED_AT"]),
        "is_processing": str(row["REVIEW_STATUS"]).upper() == "PENDING" and bool(row["LOCKED_BY"]),
        "purged_at": to_iso(row["PURGED_AT"]),
        "purged_by": row["PURGED_BY"] or "",
        "is_purged": row["PURGED_AT"] is not None,
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
        "row_version": int(row["ROW_VERSION"]),
        # Các trường phẳng tiện hiển thị trên bảng danh sách Tabulator
        "doc_no": str(header.get("doc_no") or ""),
        "doc_date": str(header.get("doc_date") or ""),
        "partner_label": str(
            header.get("seller_name")
            or header.get("vendor_name")
            or header.get("customer_name")
            or header.get("partner_name")
            or ""
        ),
        "total_amount": str(header.get("total_amount") or header.get("total_qty") or ""),
    }
    if line_count is not None:
        out["line_count"] = int(line_count)
    return out


# ---------------------------------------------------------------------------
# RECON_OCR_DOC_TYPE
# ---------------------------------------------------------------------------


def seed_default_doc_types_if_empty(conn: Connection, actor: str = "system") -> int:
    """Đảm bảo 4 loại chứng từ mặc định (INVOICE, PO, SO, DO) tồn tại trong DB."""
    existing = {
        str(r[0]).upper()
        for r in conn.execute(select(recon_ocr_doc_type.c.CODE)).fetchall()
    }
    now = utc_now_naive()
    inserted = 0
    for item in DEFAULT_OCR_DOC_TYPES:
        code = str(item["code"]).upper()
        if code in existing:
            continue
        conn.execute(
            recon_ocr_doc_type.insert().values(
                CODE=code,
                NAME=item["name"],
                DESCRIPTION=item["description"],
                HEADER_SCHEMA_JSON=item["header_schema"],
                LINE_SCHEMA_JSON=item["line_schema"],
                VALIDATION_RULES_JSON=item["validation_rules"],
                PROMPT_ADDENDUM=item["prompt_addendum"],
                OLLAMA_EXTENSION_JSON=item["ollama_extension"],
                TARGET_DATASET_ID=None,
                IS_SYSTEM=item.get("is_system", "Y"),
                IS_ACTIVE="Y",
                CREATED_BY=actor,
                CREATED_AT=now,
                UPDATED_BY=actor,
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        inserted += 1
    return inserted


def list_doc_types(conn: Connection, *, only_active: bool = False) -> list[dict[str, Any]]:
    stmt = select(recon_ocr_doc_type).order_by(recon_ocr_doc_type.c.IS_SYSTEM.desc(), recon_ocr_doc_type.c.CODE.asc())
    if only_active:
        stmt = stmt.where(recon_ocr_doc_type.c.IS_ACTIVE == "Y")
    return [serialize_doc_type(r) for r in conn.execute(stmt).mappings().fetchall()]


def get_doc_type_by_id(conn: Connection, doc_type_id: int) -> dict[str, Any] | None:
    row = conn.execute(select(recon_ocr_doc_type).where(recon_ocr_doc_type.c.ID == doc_type_id)).mappings().first()
    return serialize_doc_type(row) if row is not None else None


def get_doc_type_by_code(conn: Connection, code: str) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_ocr_doc_type).where(recon_ocr_doc_type.c.CODE == code.strip().upper()))
        .mappings()
        .first()
    )
    return serialize_doc_type(row) if row is not None else None


def create_doc_type(conn: Connection, values: dict[str, Any]) -> int:
    res = conn.execute(recon_ocr_doc_type.insert().values(**values))
    return pk_from_insert(res)


def update_doc_type(
    conn: Connection,
    doc_type_id: int,
    values: dict[str, Any],
    *,
    expected_row_version: int | None = None,
) -> int:
    stmt = recon_ocr_doc_type.update().where(recon_ocr_doc_type.c.ID == doc_type_id)
    if expected_row_version is not None:
        stmt = stmt.where(recon_ocr_doc_type.c.ROW_VERSION == expected_row_version)
    res = conn.execute(stmt.values(**values, ROW_VERSION=recon_ocr_doc_type.c.ROW_VERSION + 1))
    return int(res.rowcount or 0)


def delete_doc_type(conn: Connection, doc_type_id: int) -> int:
    res = conn.execute(delete(recon_ocr_doc_type).where(recon_ocr_doc_type.c.ID == doc_type_id))
    return int(res.rowcount or 0)


# ---------------------------------------------------------------------------
# RECON_OCR_PROVIDER
# ---------------------------------------------------------------------------


def list_providers(conn: Connection, *, only_active: bool = False) -> list[dict[str, Any]]:
    stmt = select(recon_ocr_provider).order_by(
        recon_ocr_provider.c.IS_DEFAULT.desc(),
        recon_ocr_provider.c.PRIORITY.asc(),
        recon_ocr_provider.c.CODE.asc(),
    )
    if only_active:
        stmt = stmt.where(recon_ocr_provider.c.IS_ACTIVE == "Y")
    return [serialize_provider(r) for r in conn.execute(stmt).mappings().fetchall()]


def get_provider_raw_by_id(conn: Connection, provider_id: int) -> dict[str, Any] | None:
    """Trả dict nguyên bản (gồm cả *_ENC) CHỈ dùng nội bộ trong Service khi gọi LLM."""
    row = conn.execute(select(recon_ocr_provider).where(recon_ocr_provider.c.ID == provider_id)).mappings().first()
    return dict(row) if row is not None else None


def get_provider_by_id(conn: Connection, provider_id: int) -> dict[str, Any] | None:
    row = conn.execute(select(recon_ocr_provider).where(recon_ocr_provider.c.ID == provider_id)).mappings().first()
    return serialize_provider(row) if row is not None else None


def get_provider_by_code(conn: Connection, code: str) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_ocr_provider).where(recon_ocr_provider.c.CODE == code.strip().upper()))
        .mappings()
        .first()
    )
    return serialize_provider(row) if row is not None else None


def get_default_provider_raw(conn: Connection) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(recon_ocr_provider)
            .where(recon_ocr_provider.c.IS_ACTIVE == "Y", recon_ocr_provider.c.IS_DEFAULT == "Y")
            .order_by(recon_ocr_provider.c.PRIORITY.asc())
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def clear_other_default_providers(conn: Connection, *, exclude_id: int | None = None) -> None:
    stmt = recon_ocr_provider.update().where(recon_ocr_provider.c.IS_DEFAULT == "Y")
    if exclude_id is not None:
        stmt = stmt.where(recon_ocr_provider.c.ID != exclude_id)
    conn.execute(stmt.values(IS_DEFAULT="N"))


def create_provider(conn: Connection, values: dict[str, Any]) -> int:
    res = conn.execute(recon_ocr_provider.insert().values(**values))
    return pk_from_insert(res)


def update_provider(
    conn: Connection,
    provider_id: int,
    values: dict[str, Any],
    *,
    expected_row_version: int | None = None,
) -> int:
    stmt = recon_ocr_provider.update().where(recon_ocr_provider.c.ID == provider_id)
    if expected_row_version is not None:
        stmt = stmt.where(recon_ocr_provider.c.ROW_VERSION == expected_row_version)
    res = conn.execute(stmt.values(**values, ROW_VERSION=recon_ocr_provider.c.ROW_VERSION + 1))
    return int(res.rowcount or 0)


def delete_provider(conn: Connection, provider_id: int) -> int:
    # Gỡ liên kết FK ở batch lịch sử, kênh nạp tự động và fallback provider trước khi xóa
    conn.execute(
        recon_ocr_batch.update()
        .where(recon_ocr_batch.c.PROVIDER_ID == provider_id)
        .values(PROVIDER_ID=None)
    )
    conn.execute(
        recon_ocr_ingest_channel.update()
        .where(recon_ocr_ingest_channel.c.PROVIDER_ID == provider_id)
        .values(PROVIDER_ID=None)
    )
    conn.execute(
        recon_ocr_provider.update()
        .where(recon_ocr_provider.c.FALLBACK_PROVIDER_ID == provider_id)
        .values(FALLBACK_PROVIDER_ID=None)
    )
    res = conn.execute(delete(recon_ocr_provider).where(recon_ocr_provider.c.ID == provider_id))
    return int(res.rowcount or 0)


# ---------------------------------------------------------------------------
# RECON_OCR_INGEST_CHANNEL (Task 130)
# ---------------------------------------------------------------------------


def list_ingest_channels(
    conn: Connection,
    *,
    channel_type: str | None = None,
    only_active: bool = False,
) -> list[dict[str, Any]]:
    stmt = select(recon_ocr_ingest_channel).order_by(
        recon_ocr_ingest_channel.c.IS_ACTIVE.desc(),
        recon_ocr_ingest_channel.c.CHANNEL_TYPE.asc(),
        recon_ocr_ingest_channel.c.CODE.asc(),
    )
    if channel_type and channel_type.strip().upper() != "ALL":
        stmt = stmt.where(recon_ocr_ingest_channel.c.CHANNEL_TYPE == channel_type.strip().upper())
    if only_active:
        stmt = stmt.where(recon_ocr_ingest_channel.c.IS_ACTIVE == "Y")
    return [serialize_ingest_channel(r) for r in conn.execute(stmt).mappings().fetchall()]


def list_active_watch_channels_raw(conn: Connection) -> list[dict[str, Any]]:
    stmt = (
        select(recon_ocr_ingest_channel)
        .where(
            recon_ocr_ingest_channel.c.CHANNEL_TYPE == "WATCH_FOLDER",
            recon_ocr_ingest_channel.c.IS_ACTIVE == "Y",
        )
        .order_by(recon_ocr_ingest_channel.c.ID.asc())
    )
    return [dict(r) for r in conn.execute(stmt).mappings().fetchall()]


def get_ingest_channel_by_id(conn: Connection, channel_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_ocr_ingest_channel).where(recon_ocr_ingest_channel.c.ID == int(channel_id)))
        .mappings()
        .first()
    )
    return serialize_ingest_channel(row) if row is not None else None


def get_ingest_channel_raw_by_id(conn: Connection, channel_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_ocr_ingest_channel).where(recon_ocr_ingest_channel.c.ID == int(channel_id)))
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def get_ingest_channel_by_code(conn: Connection, code: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(recon_ocr_ingest_channel).where(recon_ocr_ingest_channel.c.CODE == code.strip().upper())
        )
        .mappings()
        .first()
    )
    return serialize_ingest_channel(row) if row is not None else None


def get_ingest_channel_raw_by_code(conn: Connection, code: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(recon_ocr_ingest_channel).where(recon_ocr_ingest_channel.c.CODE == code.strip().upper())
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def create_ingest_channel(conn: Connection, values: dict[str, Any]) -> int:
    res = conn.execute(recon_ocr_ingest_channel.insert().values(**values))
    return pk_from_insert(res)


def update_ingest_channel(
    conn: Connection,
    channel_id: int,
    values: dict[str, Any],
    *,
    expected_row_version: int | None = None,
) -> int:
    stmt = recon_ocr_ingest_channel.update().where(recon_ocr_ingest_channel.c.ID == int(channel_id))
    if expected_row_version is not None:
        stmt = stmt.where(recon_ocr_ingest_channel.c.ROW_VERSION == expected_row_version)
    res = conn.execute(stmt.values(**values, ROW_VERSION=recon_ocr_ingest_channel.c.ROW_VERSION + 1))
    return int(res.rowcount or 0)


def update_ingest_channel_scan_state(
    conn: Connection,
    channel_id: int,
    *,
    last_scan_at: datetime,
    last_scan_status: str,
    last_error: str | None = None,
) -> int:
    res = conn.execute(
        recon_ocr_ingest_channel.update()
        .where(recon_ocr_ingest_channel.c.ID == int(channel_id))
        .values(
            LAST_SCAN_AT=last_scan_at,
            LAST_SCAN_STATUS=last_scan_status[:20],
            LAST_ERROR=last_error[:980] if last_error else None,
        )
    )
    return int(res.rowcount or 0)


def delete_ingest_channel(conn: Connection, channel_id: int) -> int:
    # Gỡ liên kết FK ở batch lịch sử trước khi xóa kênh (bảo toàn lịch sử chứng từ)
    conn.execute(
        recon_ocr_batch.update()
        .where(recon_ocr_batch.c.CHANNEL_ID == int(channel_id))
        .values(CHANNEL_ID=None)
    )
    res = conn.execute(delete(recon_ocr_ingest_channel).where(recon_ocr_ingest_channel.c.ID == int(channel_id)))
    return int(res.rowcount or 0)


# ---------------------------------------------------------------------------
# RECON_OCR_PARTNER_HINT
# ---------------------------------------------------------------------------


def list_partner_hints(
    conn: Connection,
    *,
    doc_type_code: str | None = None,
    only_active: bool = False,
) -> list[dict[str, Any]]:
    stmt = select(recon_ocr_partner_hint).order_by(
        recon_ocr_partner_hint.c.DOC_TYPE_CODE.asc(),
        recon_ocr_partner_hint.c.PARTNER_KEY.asc(),
    )
    if doc_type_code:
        stmt = stmt.where(recon_ocr_partner_hint.c.DOC_TYPE_CODE == doc_type_code.strip().upper())
    if only_active:
        stmt = stmt.where(recon_ocr_partner_hint.c.IS_ACTIVE == "Y")
    return [serialize_partner_hint(r) for r in conn.execute(stmt).mappings().fetchall()]


def get_partner_hint_by_id(conn: Connection, hint_id: int) -> dict[str, Any] | None:
    row = conn.execute(select(recon_ocr_partner_hint).where(recon_ocr_partner_hint.c.ID == hint_id)).mappings().first()
    return serialize_partner_hint(row) if row is not None else None


def create_partner_hint(conn: Connection, values: dict[str, Any]) -> int:
    res = conn.execute(recon_ocr_partner_hint.insert().values(**values))
    return pk_from_insert(res)


def update_partner_hint(conn: Connection, hint_id: int, values: dict[str, Any]) -> int:
    res = conn.execute(recon_ocr_partner_hint.update().where(recon_ocr_partner_hint.c.ID == hint_id).values(**values))
    return int(res.rowcount or 0)


def delete_partner_hint(conn: Connection, hint_id: int) -> int:
    res = conn.execute(delete(recon_ocr_partner_hint).where(recon_ocr_partner_hint.c.ID == hint_id))
    return int(res.rowcount or 0)


# ---------------------------------------------------------------------------
# RECON_OCR_BATCH & RECON_OCR_DOC & RECON_OCR_LINE
# ---------------------------------------------------------------------------


def create_batch(conn: Connection, values: dict[str, Any]) -> int:
    res = conn.execute(recon_ocr_batch.insert().values(**values))
    return pk_from_insert(res)


def list_batches(conn: Connection, *, limit: int = 50) -> list[dict[str, Any]]:
    stmt = select(recon_ocr_batch).order_by(recon_ocr_batch.c.ID.desc()).limit(max(1, min(int(limit), 200)))
    return [serialize_batch(r) for r in conn.execute(stmt).mappings().fetchall()]


def get_batch_by_id(conn: Connection, batch_id: int) -> dict[str, Any] | None:
    row = conn.execute(select(recon_ocr_batch).where(recon_ocr_batch.c.ID == batch_id)).mappings().first()
    return serialize_batch(row) if row is not None else None


def refresh_batch_counters(conn: Connection, batch_id: int, *, now: datetime | None = None) -> dict[str, Any] | None:
    """Tính lại số lượng file DONE/FAILED và trạng thái batch bằng 1 query GROUP BY."""
    counts_rows = conn.execute(
        select(recon_ocr_doc.c.REVIEW_STATUS, func.count(recon_ocr_doc.c.ID))
        .where(recon_ocr_doc.c.BATCH_ID == batch_id)
        .group_by(recon_ocr_doc.c.REVIEW_STATUS)
    ).fetchall()
    total = 0
    done = 0
    failed = 0
    pending = 0
    for status, cnt in counts_rows:
        c = int(cnt or 0)
        total += c
        st = str(status).upper()
        if st == "FAILED":
            failed += c
        elif st == "PENDING":
            pending += c
        else:
            done += c

    if total == 0:
        batch_status = "DONE"
    elif pending > 0:
        batch_status = "PROCESSING" if (done > 0 or failed > 0) else "QUEUED"
    elif failed == total:
        batch_status = "FAILED"
    elif failed > 0:
        batch_status = "PARTIAL"
    else:
        batch_status = "DONE"

    finished_at = (now or utc_now_naive()) if pending == 0 else None
    conn.execute(
        recon_ocr_batch.update()
        .where(recon_ocr_batch.c.ID == batch_id)
        .values(
            STATUS=batch_status,
            TOTAL_FILES=total,
            DONE_FILES=done,
            FAILED_FILES=failed,
            FINISHED_AT=finished_at,
        )
    )
    return get_batch_by_id(conn, batch_id)


def create_doc(conn: Connection, values: dict[str, Any]) -> int:
    res = conn.execute(recon_ocr_doc.insert().values(**values))
    return pk_from_insert(res)


def _doc_select_with_channel() -> Any:
    return (
        select(
            recon_ocr_doc,
            recon_ocr_batch.c.SOURCE_CHANNEL.label("_SOURCE_CHANNEL"),
            recon_ocr_batch.c.CHANNEL_ID.label("_CHANNEL_ID"),
            recon_ocr_ingest_channel.c.CODE.label("_CHANNEL_CODE"),
            recon_ocr_ingest_channel.c.NAME.label("_CHANNEL_NAME"),
        )
        .join(recon_ocr_batch, recon_ocr_batch.c.ID == recon_ocr_doc.c.BATCH_ID)
        .outerjoin(
            recon_ocr_ingest_channel,
            recon_ocr_ingest_channel.c.ID == recon_ocr_batch.c.CHANNEL_ID,
        )
    )


def get_doc_by_id(conn: Connection, doc_id: int) -> dict[str, Any] | None:
    row = conn.execute(_doc_select_with_channel().where(recon_ocr_doc.c.ID == doc_id)).mappings().first()
    if row is None:
        return None
    cnt = int(
        conn.execute(select(func.count(recon_ocr_line.c.ID)).where(recon_ocr_line.c.DOC_ID == doc_id)).scalar_one()
        or 0
    )
    return serialize_doc(row, line_count=cnt)


def find_existing_doc_by_sha256(
    conn: Connection,
    file_sha256: str,
    *,
    channel_id: int | None = None,
) -> int | None:
    """Tìm chứng từ đã tồn tại theo SHA-256 (bỏ qua bản FAILED để cho phép nạp lại)."""
    stmt = (
        select(recon_ocr_doc.c.ID)
        .join(recon_ocr_batch, recon_ocr_batch.c.ID == recon_ocr_doc.c.BATCH_ID)
        .where(
            recon_ocr_doc.c.FILE_SHA256 == file_sha256,
            recon_ocr_doc.c.REVIEW_STATUS != "FAILED",
        )
        .order_by(recon_ocr_doc.c.ID.desc())
        .limit(1)
    )
    if channel_id is not None:
        stmt = stmt.where(recon_ocr_batch.c.CHANNEL_ID == int(channel_id))
    row = conn.execute(stmt).first()
    return int(row[0]) if row is not None else None


def find_existing_doc_by_external_ref(
    conn: Connection,
    external_ref_id: str,
    *,
    channel_id: int | None = None,
) -> int | None:
    """Tìm chứng từ đã tồn tại theo EXTERNAL_REF_ID (bỏ qua bản FAILED)."""
    ref = external_ref_id.strip()
    if not ref:
        return None
    stmt = (
        select(recon_ocr_doc.c.ID)
        .join(recon_ocr_batch, recon_ocr_batch.c.ID == recon_ocr_doc.c.BATCH_ID)
        .where(
            recon_ocr_doc.c.EXTERNAL_REF_ID == ref,
            recon_ocr_doc.c.REVIEW_STATUS != "FAILED",
        )
        .order_by(recon_ocr_doc.c.ID.desc())
        .limit(1)
    )
    if channel_id is not None:
        stmt = stmt.where(recon_ocr_batch.c.CHANNEL_ID == int(channel_id))
    row = conn.execute(stmt).first()
    return int(row[0]) if row is not None else None


def get_doc_lines(conn: Connection, doc_id: int) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            select(recon_ocr_line)
            .where(recon_ocr_line.c.DOC_ID == doc_id)
            .order_by(recon_ocr_line.c.LINE_NO.asc(), recon_ocr_line.c.ID.asc())
        )
        .mappings()
        .fetchall()
    )
    return [serialize_line(r) for r in rows]


def get_ocr_queue_stats(conn: Connection) -> dict[str, int]:
    """Đếm số chứng từ theo từng trạng thái hàng đợi OCR trong 1 query duy nhất (0 N+1)."""
    is_locked = recon_ocr_doc.c.LOCKED_BY.is_not(None)
    stmt = select(
        func.sum(case((recon_ocr_doc.c.REVIEW_STATUS == "PENDING", case((is_locked, 1), else_=0)), else_=0)).label("processing"),
        func.sum(case((recon_ocr_doc.c.REVIEW_STATUS == "PENDING", case((is_locked, 0), else_=1)), else_=0)).label("pending"),
        func.sum(case((recon_ocr_doc.c.REVIEW_STATUS == "AUTO_OK", 1), else_=0)).label("auto_ok"),
        func.sum(case((recon_ocr_doc.c.REVIEW_STATUS == "NEEDS_REVIEW", 1), else_=0)).label("needs_review"),
        func.sum(case((recon_ocr_doc.c.REVIEW_STATUS == "APPROVED", 1), else_=0)).label("approved"),
        func.sum(case((recon_ocr_doc.c.REVIEW_STATUS == "REJECTED", 1), else_=0)).label("rejected"),
        func.sum(case((recon_ocr_doc.c.REVIEW_STATUS == "FAILED", 1), else_=0)).label("failed"),
    )
    row = conn.execute(stmt).mappings().first()
    if row is None:
        return {"processing": 0, "pending": 0, "auto_ok": 0, "needs_review": 0, "approved": 0, "rejected": 0, "failed": 0}
    return {
        "processing": int(row["processing"] or 0),
        "pending": int(row["pending"] or 0),
        "auto_ok": int(row["auto_ok"] or 0),
        "needs_review": int(row["needs_review"] or 0),
        "approved": int(row["approved"] or 0),
        "rejected": int(row["rejected"] or 0),
        "failed": int(row["failed"] or 0),
    }


def list_docs(
    conn: Connection,
    *,
    batch_id: int | None = None,
    doc_type_code: str | None = None,
    review_status: str | None = None,
    approval_state: str | None = None,
    doc_ids_filter: list[int] | None = None,
    created_by_owner: str | None = None,
    accessible_approval_instance_ids: Sequence[int] | None = None,
    source_channel: str | None = None,
    channel_id: int | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    search: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Liệt kê chứng từ OCR kèm kênh nguồn và line_count bằng 2 query (chống N+1)."""
    if doc_ids_filter is not None and len(doc_ids_filter) == 0:
        return []
    stmt = _doc_select_with_channel().order_by(recon_ocr_doc.c.ID.desc())
    if created_by_owner is not None:
        inst_chunks = list(chunked_ints(accessible_approval_instance_ids or ()))
        if not inst_chunks:
            stmt = stmt.where(recon_ocr_doc.c.CREATED_BY == created_by_owner)
        else:
            owner_clauses = [recon_ocr_doc.c.CREATED_BY == created_by_owner]
            owner_clauses.extend(recon_ocr_doc.c.APPROVAL_INSTANCE_ID.in_(chunk) for chunk in inst_chunks)
            stmt = stmt.where(or_(*owner_clauses))
    if batch_id is not None:
        stmt = stmt.where(recon_ocr_doc.c.BATCH_ID == int(batch_id))
    if doc_type_code and doc_type_code.upper() not in {"ALL", "AUTO"}:
        stmt = stmt.where(recon_ocr_doc.c.DOC_TYPE_CODE == doc_type_code.strip().upper())
    if review_status and review_status.upper() != "ALL":
        stmt = stmt.where(recon_ocr_doc.c.REVIEW_STATUS == review_status.strip().upper())
    if approval_state and approval_state.upper() != "ALL":
        stmt = stmt.where(recon_ocr_doc.c.APPROVAL_STATE == approval_state.strip().upper())
    if doc_ids_filter is not None:
        id_chunks = list(chunked_ints(doc_ids_filter))
        if not id_chunks:
            return []
        if len(id_chunks) == 1:
            stmt = stmt.where(recon_ocr_doc.c.ID.in_(id_chunks[0]))
        else:
            stmt = stmt.where(or_(*[recon_ocr_doc.c.ID.in_(chunk) for chunk in id_chunks]))
    if source_channel and source_channel.upper() != "ALL":
        stmt = stmt.where(recon_ocr_batch.c.SOURCE_CHANNEL == source_channel.strip().upper())
    if channel_id is not None:
        stmt = stmt.where(recon_ocr_batch.c.CHANNEL_ID == int(channel_id))
    if created_from is not None:
        stmt = stmt.where(recon_ocr_doc.c.CREATED_AT >= created_from)
    if created_to is not None:
        stmt = stmt.where(recon_ocr_doc.c.CREATED_AT <= created_to)
    if search and search.strip():
        pat = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(recon_ocr_doc.c.FILE_NAME).like(pat),
                func.lower(recon_ocr_doc.c.DOC_TYPE_CODE).like(pat),
                func.lower(func.coalesce(recon_ocr_doc.c.EXTERNAL_REF_ID, "")).like(pat),
                func.lower(func.coalesce(recon_ocr_ingest_channel.c.CODE, "")).like(pat),
            )
        )
    stmt = stmt.limit(max(1, min(int(limit), 500)))
    rows = conn.execute(stmt).mappings().fetchall()
    if not rows:
        return []

    doc_ids = [int(r["ID"]) for r in rows]
    line_counts = {
        int(doc_id): int(cnt or 0)
        for doc_id, cnt in conn.execute(
            select(recon_ocr_line.c.DOC_ID, func.count(recon_ocr_line.c.ID))
            .where(recon_ocr_line.c.DOC_ID.in_(doc_ids))
            .group_by(recon_ocr_line.c.DOC_ID)
        ).fetchall()
    }
    return [serialize_doc(r, line_count=line_counts.get(int(r["ID"]), 0)) for r in rows]


def replace_doc_lines(conn: Connection, doc_id: int, lines: list[dict[str, Any]]) -> int:
    """Thay thế toàn bộ dòng hàng hóa của chứng từ (INSERT/UPDATE/DELETE đồng bộ)."""
    conn.execute(delete(recon_ocr_line).where(recon_ocr_line.c.DOC_ID == doc_id))
    if not lines:
        return 0
    payloads: list[dict[str, Any]] = []
    for idx, line in enumerate(lines, start=1):
        payloads.append(
            {
                "DOC_ID": doc_id,
                "LINE_NO": int(line.get("line_no") or idx),
                "ITEM_CODE": (str(line["item_code"])[:120] if line.get("item_code") not in (None, "") else None),
                "ITEM_NAME": (str(line["item_name"])[:500] if line.get("item_name") not in (None, "") else None),
                "UNIT": (str(line["unit"])[:60] if line.get("unit") not in (None, "") else None),
                "QTY_DEC": line.get("qty"),
                "UNIT_PRICE_DEC": line.get("unit_price"),
                "DISCOUNT_DEC": line.get("discount"),
                "TAX_RATE_DEC": line.get("tax_rate"),
                "LINE_AMOUNT_DEC": line.get("line_amount"),
                "EXTRA_JSON": line.get("extra") or None,
                "CONFIDENCE_SCORE": line.get("confidence_score"),
                "NEEDS_REVIEW_YN": "Y" if line.get("needs_review") else "N",
            }
        )
    conn.execute(recon_ocr_line.insert(), payloads)
    return len(payloads)


def update_doc_extraction(
    conn: Connection,
    doc_id: int,
    values: dict[str, Any],
) -> int:
    res = conn.execute(
        recon_ocr_doc.update()
        .where(recon_ocr_doc.c.ID == doc_id)
        .values(**values, ROW_VERSION=recon_ocr_doc.c.ROW_VERSION + 1)
    )
    return int(res.rowcount or 0)


def update_doc_review(
    conn: Connection,
    doc_id: int,
    values: dict[str, Any],
    *,
    expected_row_version: int,
) -> int:
    res = conn.execute(
        recon_ocr_doc.update()
        .where(recon_ocr_doc.c.ID == doc_id, recon_ocr_doc.c.ROW_VERSION == expected_row_version)
        .values(**values, ROW_VERSION=recon_ocr_doc.c.ROW_VERSION + 1)
    )
    return int(res.rowcount or 0)


def mark_doc_purged(conn: Connection, doc_id: int, *, purged_by: str, now: datetime) -> int:
    res = conn.execute(
        recon_ocr_doc.update()
        .where(recon_ocr_doc.c.ID == doc_id)
        .values(
            PURGED_AT=now,
            PURGED_BY=purged_by,
            UPDATED_BY=purged_by,
            UPDATED_AT=now,
            ROW_VERSION=recon_ocr_doc.c.ROW_VERSION + 1,
        )
    )
    return int(res.rowcount or 0)


def claim_pending_doc_ids(conn: Connection, *, worker_id: str, limit: int = 10) -> list[int]:
    """Lấy tối đa ``limit`` chứng từ đang ở trạng thái PENDING chưa bị lock để worker xử lý."""
    rows = conn.execute(
        select(recon_ocr_doc.c.ID)
        .where(recon_ocr_doc.c.REVIEW_STATUS == "PENDING", recon_ocr_doc.c.LOCKED_BY.is_(None))
        .order_by(recon_ocr_doc.c.ID.asc())
        .limit(max(1, min(int(limit), 50)))
    ).fetchall()
    doc_ids = [int(r[0]) for r in rows]
    if not doc_ids:
        return []
    now = utc_now_naive()
    conn.execute(
        recon_ocr_doc.update()
        .where(recon_ocr_doc.c.ID.in_(doc_ids), recon_ocr_doc.c.LOCKED_BY.is_(None))
        .values(LOCKED_BY=worker_id, LOCKED_AT=now)
    )
    return doc_ids
