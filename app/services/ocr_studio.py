"""Service nghiệp vụ OCR Document Studio đa chứng từ (Task 128).

Điều phối:
- Quản trị Loại chứng từ (``RECON_OCR_DOC_TYPE``), Multi-LLM Provider (``RECON_OCR_PROVIDER`` —
  mã hóa Fernet ``API_KEY_ENC``/``HEADERS_ENC``), Partner Hint (``RECON_OCR_PARTNER_HINT``).
- Xem trước Prompt đa chứng từ & khối mở rộng Ollama Local (Task 129).
- Upload lô chứng từ vào ``storage/ocr/`` (KHÔNG tự xóa — chỉ xóa khi user yêu cầu).
- Pipeline quét Hybrid: Direct Parser (XML/Excel/DOCX/PDF text) + RapidOCR ONNX CPU
  (PDF scan/ảnh) + Rule Extractor / Multi-LLM Self-Correction + Hậu kiểm ``Decimal``.
- Duyệt Side-by-Side (optimistic locking ``ROW_VERSION``), xuất Excel (XlsxWriter),
  đẩy sang Dataset nội bộ (``ingest_records_or_df_to_dataset``) và xóa file tạm chủ động
  kèm ``RECON_AUDIT_LOG``.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import xlsxwriter
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError

from app.core.audit import write_audit_log
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.logging import get_logger
from app.core.time import utc_now_naive
from app.db.engine import get_recon_engine
from app.engine.ocr_llm import (
    LlmProviderConfig,
    OcrLlmError,
    build_llm_provider,
    extract_with_self_correction,
)
from app.engine.ocr_parsers import extract_direct_content
from app.engine.ocr_prompt import build_ocr_prompt
from app.engine.ocr_router import detect_source_kind, validate_file_extension
from app.engine.ocr_rule_extractor import extract_by_rules
from app.engine.ocr_validator import validate_ocr_extraction
from app.engine.ocr_vision import run_vision_ocr
from app.repo import ocr as ocr_repo
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.ocr import (
    OcrDocReviewUpdateDTO,
    OcrDocTypeCreateDTO,
    OcrDocTypeUpdateDTO,
    OcrExtractionResult,
    OcrLineDTO,
    OcrPartnerHintDTO,
    OcrProviderCreateDTO,
    OcrProviderUpdateDTO,
    parse_decimal_opt,
)
from app.services import service
from app.services.dataset import ingest_records_or_df_to_dataset
from app.services.perm import has_role, requires_menu

logger = get_logger(__name__)

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_MAX_OCR_FILE_MB = 30
_MAX_FILES_PER_BATCH = 50


def _require_admin(ctx: Ctx, engine: Engine) -> None:
    if not has_role(ctx, "ADMIN", "AD", engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên (ADMIN) mới được thay đổi cấu hình Loại chứng từ, Provider hoặc Quy tắc đối tác.",
        )


def _get_ocr_storage_root() -> Path:
    settings = get_settings()
    root = settings.storage_dir / "ocr"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _sanitize_filename(raw_name: str, index: int) -> str:
    base = Path(raw_name).name.strip() or f"document_{index}"
    safe = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not safe:
        safe = f"document_{index}"
    return f"{index:02d}_{safe[:160]}"


def _decrypt_provider_secrets(raw_provider: dict[str, Any]) -> tuple[str | None, dict[str, str]]:
    api_key: str | None = None
    headers: dict[str, str] = {}
    if raw_provider.get("API_KEY_ENC"):
        api_key = decrypt_secret(str(raw_provider["API_KEY_ENC"]))
    if raw_provider.get("HEADERS_ENC"):
        raw_h = decrypt_secret(str(raw_provider["HEADERS_ENC"]))
        try:
            parsed = json.loads(raw_h)
            if isinstance(parsed, dict):
                headers = {str(k): str(v) for k, v in parsed.items()}
        except Exception:
            headers = {}
    return api_key, headers


def _build_provider_config(raw_provider: dict[str, Any]) -> LlmProviderConfig:
    api_key, headers = _decrypt_provider_secrets(raw_provider)
    return LlmProviderConfig(
        code=str(raw_provider["CODE"]),
        name=str(raw_provider["NAME"]),
        provider_type=raw_provider["PROVIDER_TYPE"],
        base_url=str(raw_provider.get("BASE_URL") or ""),
        model_name=str(raw_provider.get("MODEL_NAME") or ""),
        exec_mode=raw_provider.get("EXEC_MODE") or "TEXT_ONLY",
        api_key=api_key,
        headers=headers,
        timeout_sec=int(raw_provider.get("TIMEOUT_SEC") or 60),
        allow_private_net=str(raw_provider.get("ALLOW_PRIVATE_NET") or "N").upper() == "Y",
        extra_config=raw_provider.get("EXTRA_CONFIG_JSON") or {},
    )


def _line_dto_to_repo_dict(line: OcrLineDTO, idx: int, *, flagged_line_nos: set[int]) -> dict[str, Any]:
    line_no = int(line.line_no or idx)
    return {
        "line_no": line_no,
        "item_code": line.item_code,
        "item_name": line.item_name,
        "unit": line.unit,
        "qty": line.qty,
        "unit_price": line.unit_price,
        "discount": line.discount,
        "tax_rate": line.tax_rate,
        "line_amount": line.line_amount,
        "extra": line.extra,
        "confidence_score": line.confidence_score,
        "needs_review": bool(line.needs_review or (line_no in flagged_line_nos)),
    }


def _header_json_safe(header: dict[str, Any]) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    for k, v in header.items():
        if isinstance(v, Decimal):
            safe[k] = format(v, "f")
        else:
            safe[k] = v
    return safe


# ---------------------------------------------------------------------------
# 1. Loại chứng từ (RECON_OCR_DOC_TYPE)
# ---------------------------------------------------------------------------


@service
@requires_menu("ocr_documents")
def list_ocr_doc_types(
    ctx: Ctx,
    *,
    only_active: bool = False,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    with eng.begin() as conn:
        ocr_repo.seed_default_doc_types_if_empty(conn)
        return ocr_repo.list_doc_types(conn, only_active=only_active)


@service
@requires_menu("ocr_documents")
def create_ocr_doc_type(
    ctx: Ctx,
    dto: OcrDocTypeCreateDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, eng)
    now = utc_now_naive()
    with eng.begin() as conn:
        if ocr_repo.get_doc_type_by_code(conn, dto.code) is not None:
            raise ServiceError(
                ErrorCode.OCR_DOC_TYPE_CODE_EXISTS,
                f"Mã loại chứng từ '{dto.code}' đã tồn tại.",
            )
        new_id = ocr_repo.create_doc_type(
            conn,
            {
                "CODE": dto.code,
                "NAME": dto.name.strip(),
                "DESCRIPTION": (dto.description or "").strip() or None,
                "HEADER_SCHEMA_JSON": [f.model_dump(mode="json") for f in dto.header_schema],
                "LINE_SCHEMA_JSON": [f.model_dump(mode="json") for f in dto.line_schema],
                "VALIDATION_RULES_JSON": dto.validation_rules.model_dump(mode="json"),
                "PROMPT_ADDENDUM": (dto.prompt_addendum or "").strip() or None,
                "OLLAMA_EXTENSION_JSON": dto.ollama_extension.model_dump(mode="json"),
                "TARGET_DATASET_ID": dto.target_dataset_id,
                "IS_SYSTEM": "N",
                "IS_ACTIVE": "Y" if dto.is_active else "N",
                "CREATED_BY": ctx.username,
                "CREATED_AT": now,
                "UPDATED_BY": ctx.username,
                "UPDATED_AT": now,
                "ROW_VERSION": 1,
            },
        )
        created = ocr_repo.get_doc_type_by_id(conn, new_id)
        assert created is not None
        write_audit_log(
            conn,
            "RECON_OCR_DOC_TYPE",
            new_id,
            "CREATE",
            ctx.username,
            new_data={"code": dto.code, "name": dto.name},
            now=now,
        )
        return created


@service
@requires_menu("ocr_documents")
def update_ocr_doc_type(
    ctx: Ctx,
    doc_type_id: int,
    dto: OcrDocTypeUpdateDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, eng)
    now = utc_now_naive()
    with eng.begin() as conn:
        existing = ocr_repo.get_doc_type_by_id(conn, doc_type_id)
        if existing is None:
            raise ServiceError(ErrorCode.OCR_DOC_TYPE_NOT_FOUND, f"Không tìm thấy loại chứng từ id={doc_type_id}.")
        values: dict[str, Any] = {"UPDATED_BY": ctx.username, "UPDATED_AT": now}
        if dto.name is not None:
            values["NAME"] = dto.name.strip()
        if dto.description is not None:
            values["DESCRIPTION"] = dto.description.strip() or None
        if dto.header_schema is not None:
            values["HEADER_SCHEMA_JSON"] = [f.model_dump(mode="json") for f in dto.header_schema]
        if dto.line_schema is not None:
            values["LINE_SCHEMA_JSON"] = [f.model_dump(mode="json") for f in dto.line_schema]
        if dto.validation_rules is not None:
            values["VALIDATION_RULES_JSON"] = dto.validation_rules.model_dump(mode="json")
        if dto.prompt_addendum is not None:
            values["PROMPT_ADDENDUM"] = dto.prompt_addendum.strip() or None
        if dto.ollama_extension is not None:
            values["OLLAMA_EXTENSION_JSON"] = dto.ollama_extension.model_dump(mode="json")
        if dto.target_dataset_id is not None:
            values["TARGET_DATASET_ID"] = dto.target_dataset_id
        if dto.is_active is not None:
            values["IS_ACTIVE"] = "Y" if dto.is_active else "N"

        updated_rows = ocr_repo.update_doc_type(
            conn,
            doc_type_id,
            values,
            expected_row_version=dto.row_version,
        )
        if updated_rows == 0:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Loại chứng từ đã bị người khác thay đổi, vui lòng tải lại trước khi lưu.",
            )
        updated = ocr_repo.get_doc_type_by_id(conn, doc_type_id)
        assert updated is not None
        write_audit_log(
            conn,
            "RECON_OCR_DOC_TYPE",
            doc_type_id,
            "UPDATE",
            ctx.username,
            old_data={"code": existing["code"], "name": existing["name"]},
            new_data={"code": updated["code"], "name": updated["name"]},
            now=now,
        )
        return updated


@service
@requires_menu("ocr_documents")
def delete_ocr_doc_type(
    ctx: Ctx,
    doc_type_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, eng)
    now = utc_now_naive()
    with eng.begin() as conn:
        existing = ocr_repo.get_doc_type_by_id(conn, doc_type_id)
        if existing is None:
            raise ServiceError(ErrorCode.OCR_DOC_TYPE_NOT_FOUND, f"Không tìm thấy loại chứng từ id={doc_type_id}.")
        if existing["is_system"]:
            raise ServiceError(
                ErrorCode.OCR_DOC_TYPE_SYSTEM_LOCKED,
                f"Loại chứng từ hệ thống '{existing['code']}' không được phép xóa.",
            )
        ocr_repo.delete_doc_type(conn, doc_type_id)
        write_audit_log(
            conn,
            "RECON_OCR_DOC_TYPE",
            doc_type_id,
            "DELETE",
            ctx.username,
            old_data={"code": existing["code"], "name": existing["name"]},
            now=now,
        )
        return {"deleted_id": doc_type_id, "code": existing["code"]}


# ---------------------------------------------------------------------------
# 2. Multi-LLM Provider (RECON_OCR_PROVIDER)
# ---------------------------------------------------------------------------


@service
@requires_menu("ocr_documents")
def list_ocr_providers(
    ctx: Ctx,
    *,
    only_active: bool = False,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        return ocr_repo.list_providers(conn, only_active=only_active)


@service
@requires_menu("ocr_documents")
def create_ocr_provider(
    ctx: Ctx,
    dto: OcrProviderCreateDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, eng)
    now = utc_now_naive()
    with eng.begin() as conn:
        if ocr_repo.get_provider_by_code(conn, dto.code) is not None:
            raise ServiceError(
                ErrorCode.OCR_PROVIDER_CODE_EXISTS,
                f"Mã Provider '{dto.code}' đã tồn tại.",
            )
        if dto.is_default:
            ocr_repo.clear_other_default_providers(conn)
        api_key_enc = encrypt_secret(dto.api_key.strip()) if dto.api_key and dto.api_key.strip() else None
        headers_enc = (
            encrypt_secret(json.dumps(dto.headers, ensure_ascii=False))
            if dto.headers
            else None
        )
        new_id = ocr_repo.create_provider(
            conn,
            {
                "CODE": dto.code,
                "NAME": dto.name.strip(),
                "PROVIDER_TYPE": dto.provider_type,
                "BASE_URL": (dto.base_url or "").strip() or None,
                "MODEL_NAME": (dto.model_name or "").strip() or None,
                "EXEC_MODE": dto.exec_mode,
                "API_KEY_ENC": api_key_enc,
                "HEADERS_ENC": headers_enc,
                "TIMEOUT_SEC": dto.timeout_sec,
                "PRIORITY": dto.priority,
                "FALLBACK_PROVIDER_ID": dto.fallback_provider_id,
                "ALLOW_PRIVATE_NET": "Y" if dto.allow_private_net else "N",
                "EXTRA_CONFIG_JSON": dto.extra_config or None,
                "IS_DEFAULT": "Y" if dto.is_default else "N",
                "IS_ACTIVE": "Y" if dto.is_active else "N",
                "CREATED_BY": ctx.username,
                "CREATED_AT": now,
                "UPDATED_BY": ctx.username,
                "UPDATED_AT": now,
                "ROW_VERSION": 1,
            },
        )
        created = ocr_repo.get_provider_by_id(conn, new_id)
        assert created is not None
        write_audit_log(
            conn,
            "RECON_OCR_PROVIDER",
            new_id,
            "CREATE",
            ctx.username,
            new_data={"code": dto.code, "provider_type": dto.provider_type, "model_name": dto.model_name},
            now=now,
        )
        return created


@service
@requires_menu("ocr_documents")
def update_ocr_provider(
    ctx: Ctx,
    provider_id: int,
    dto: OcrProviderUpdateDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, eng)
    now = utc_now_naive()
    with eng.begin() as conn:
        existing = ocr_repo.get_provider_by_id(conn, provider_id)
        if existing is None:
            raise ServiceError(ErrorCode.OCR_PROVIDER_NOT_FOUND, f"Không tìm thấy Provider id={provider_id}.")
        values: dict[str, Any] = {"UPDATED_BY": ctx.username, "UPDATED_AT": now}
        if dto.name is not None:
            values["NAME"] = dto.name.strip()
        if dto.provider_type is not None:
            values["PROVIDER_TYPE"] = dto.provider_type
        if dto.base_url is not None:
            values["BASE_URL"] = dto.base_url.strip() or None
        if dto.model_name is not None:
            values["MODEL_NAME"] = dto.model_name.strip() or None
        if dto.exec_mode is not None:
            values["EXEC_MODE"] = dto.exec_mode
        if dto.api_key is not None and dto.api_key.strip():
            values["API_KEY_ENC"] = encrypt_secret(dto.api_key.strip())
        if dto.headers is not None:
            values["HEADERS_ENC"] = (
                encrypt_secret(json.dumps(dto.headers, ensure_ascii=False)) if dto.headers else None
            )
        if dto.timeout_sec is not None:
            values["TIMEOUT_SEC"] = dto.timeout_sec
        if dto.priority is not None:
            values["PRIORITY"] = dto.priority
        if dto.fallback_provider_id is not None:
            values["FALLBACK_PROVIDER_ID"] = dto.fallback_provider_id
        if dto.allow_private_net is not None:
            values["ALLOW_PRIVATE_NET"] = "Y" if dto.allow_private_net else "N"
        if dto.extra_config is not None:
            values["EXTRA_CONFIG_JSON"] = dto.extra_config
        if dto.is_default is not None:
            if dto.is_default:
                ocr_repo.clear_other_default_providers(conn, exclude_id=provider_id)
            values["IS_DEFAULT"] = "Y" if dto.is_default else "N"
        if dto.is_active is not None:
            values["IS_ACTIVE"] = "Y" if dto.is_active else "N"

        updated_rows = ocr_repo.update_provider(
            conn,
            provider_id,
            values,
            expected_row_version=dto.row_version,
        )
        if updated_rows == 0:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Cấu hình Provider đã bị người khác thay đổi, vui lòng tải lại trước khi lưu.",
            )
        updated = ocr_repo.get_provider_by_id(conn, provider_id)
        assert updated is not None
        write_audit_log(
            conn,
            "RECON_OCR_PROVIDER",
            provider_id,
            "UPDATE",
            ctx.username,
            old_data={"code": existing["code"], "provider_type": existing["provider_type"]},
            new_data={"code": updated["code"], "provider_type": updated["provider_type"], "is_default": updated["is_default"]},
            now=now,
        )
        return updated


@service
@requires_menu("ocr_documents")
def delete_ocr_provider(
    ctx: Ctx,
    provider_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, eng)
    now = utc_now_naive()
    with eng.begin() as conn:
        existing = ocr_repo.get_provider_by_id(conn, provider_id)
        if existing is None:
            raise ServiceError(ErrorCode.OCR_PROVIDER_NOT_FOUND, f"Không tìm thấy Provider id={provider_id}.")
        ocr_repo.delete_provider(conn, provider_id)
        write_audit_log(
            conn,
            "RECON_OCR_PROVIDER",
            provider_id,
            "DELETE",
            ctx.username,
            old_data={"code": existing["code"], "provider_type": existing["provider_type"]},
            now=now,
        )
        return {"deleted_id": provider_id, "code": existing["code"]}


@service
@requires_menu("ocr_documents")
def ping_ocr_provider(
    ctx: Ctx,
    provider_id: int,
    *,
    transport: Any | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, eng)
    with eng.connect() as conn:
        raw = ocr_repo.get_provider_raw_by_id(conn, provider_id)
    if raw is None:
        raise ServiceError(ErrorCode.OCR_PROVIDER_NOT_FOUND, f"Không tìm thấy Provider id={provider_id}.")

    if str(raw["PROVIDER_TYPE"]).upper() == "OFFLINE_RULE":
        return {
            "ok": True,
            "latency_ms": 1,
            "message": "Chế độ Offline Rule + RapidOCR ONNX sẵn sàng hoạt động cục bộ.",
            "model_name": "rapidocr-onnxruntime",
            "status_code": 200,
        }

    cfg = _build_provider_config(raw)
    provider = build_llm_provider(cfg, transport=transport)
    try:
        res = provider.ping()
        return {
            "ok": res.ok,
            "latency_ms": res.latency_ms,
            "message": res.message,
            "model_name": res.model_name,
            "status_code": res.status_code,
        }
    except OcrLlmError as exc:
        code = ErrorCode.OCR_OLLAMA_NOT_ENABLED if exc.code == "OCR_OLLAMA_NOT_ENABLED" else ErrorCode.OCR_PROVIDER_CALL_FAILED
        raise ServiceError(code, exc.message, details=exc.details) from exc


# ---------------------------------------------------------------------------
# 3. Partner Hints (RECON_OCR_PARTNER_HINT) & Prompt Preview
# ---------------------------------------------------------------------------


@service
@requires_menu("ocr_documents")
def list_ocr_partner_hints(
    ctx: Ctx,
    *,
    doc_type_code: str | None = None,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        return ocr_repo.list_partner_hints(conn, doc_type_code=doc_type_code)


@service
@requires_menu("ocr_documents")
def create_ocr_partner_hint(
    ctx: Ctx,
    dto: OcrPartnerHintDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, eng)
    now = utc_now_naive()
    try:
        with eng.begin() as conn:
            if ocr_repo.get_doc_type_by_code(conn, dto.doc_type_code) is None:
                raise ServiceError(
                    ErrorCode.OCR_DOC_TYPE_NOT_FOUND,
                    f"Không tìm thấy loại chứng từ '{dto.doc_type_code}'.",
                )
            new_id = ocr_repo.create_partner_hint(
                conn,
                {
                    "DOC_TYPE_CODE": dto.doc_type_code,
                    "PARTNER_KEY": dto.partner_key,
                    "PARTNER_NAME": (dto.partner_name or "").strip() or None,
                    "HINT_TEXT": dto.hint_text.strip(),
                    "FEW_SHOT_JSON": dto.few_shot_json,
                    "IS_ACTIVE": "Y" if dto.is_active else "N",
                    "CREATED_BY": ctx.username,
                    "CREATED_AT": now,
                    "UPDATED_BY": ctx.username,
                    "UPDATED_AT": now,
                },
            )
            created = ocr_repo.get_partner_hint_by_id(conn, new_id)
            assert created is not None
            write_audit_log(
                conn,
                "RECON_OCR_PARTNER_HINT",
                new_id,
                "CREATE",
                ctx.username,
                new_data={"doc_type_code": dto.doc_type_code, "partner_key": dto.partner_key},
                now=now,
            )
            return created
    except IntegrityError as exc:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Quy tắc cho đối tác '{dto.partner_key}' ở loại chứng từ '{dto.doc_type_code}' đã tồn tại.",
        ) from exc


@service
@requires_menu("ocr_documents")
def update_ocr_partner_hint(
    ctx: Ctx,
    hint_id: int,
    dto: OcrPartnerHintDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, eng)
    now = utc_now_naive()
    with eng.begin() as conn:
        existing = ocr_repo.get_partner_hint_by_id(conn, hint_id)
        if existing is None:
            raise ServiceError(ErrorCode.OCR_HINT_NOT_FOUND, f"Không tìm thấy quy tắc đối tác id={hint_id}.")
        ocr_repo.update_partner_hint(
            conn,
            hint_id,
            {
                "DOC_TYPE_CODE": dto.doc_type_code,
                "PARTNER_KEY": dto.partner_key,
                "PARTNER_NAME": (dto.partner_name or "").strip() or None,
                "HINT_TEXT": dto.hint_text.strip(),
                "FEW_SHOT_JSON": dto.few_shot_json,
                "IS_ACTIVE": "Y" if dto.is_active else "N",
                "UPDATED_BY": ctx.username,
                "UPDATED_AT": now,
            },
        )
        updated = ocr_repo.get_partner_hint_by_id(conn, hint_id)
        assert updated is not None
        write_audit_log(
            conn,
            "RECON_OCR_PARTNER_HINT",
            hint_id,
            "UPDATE",
            ctx.username,
            old_data={"partner_key": existing["partner_key"]},
            new_data={"partner_key": updated["partner_key"]},
            now=now,
        )
        return updated


@service
@requires_menu("ocr_documents")
def delete_ocr_partner_hint(
    ctx: Ctx,
    hint_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, eng)
    now = utc_now_naive()
    with eng.begin() as conn:
        existing = ocr_repo.get_partner_hint_by_id(conn, hint_id)
        if existing is None:
            raise ServiceError(ErrorCode.OCR_HINT_NOT_FOUND, f"Không tìm thấy quy tắc đối tác id={hint_id}.")
        ocr_repo.delete_partner_hint(conn, hint_id)
        write_audit_log(
            conn,
            "RECON_OCR_PARTNER_HINT",
            hint_id,
            "DELETE",
            ctx.username,
            old_data={"doc_type_code": existing["doc_type_code"], "partner_key": existing["partner_key"]},
            now=now,
        )
        return {"deleted_id": hint_id}


@service
@requires_menu("ocr_documents")
def preview_ocr_prompt(
    ctx: Ctx,
    *,
    doc_type_code: str,
    exec_mode: str = "TEXT_ONLY",
    sample_text: str | None = None,
    partner_key: str | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    with eng.begin() as conn:
        ocr_repo.seed_default_doc_types_if_empty(conn)
        doc_type = ocr_repo.get_doc_type_by_code(conn, doc_type_code)
        if doc_type is None:
            raise ServiceError(
                ErrorCode.OCR_DOC_TYPE_NOT_FOUND,
                f"Không tìm thấy loại chứng từ '{doc_type_code}'.",
            )
        hints = ocr_repo.list_partner_hints(conn, doc_type_code=doc_type["code"], only_active=True)
        if partner_key and partner_key.strip():
            pk_low = partner_key.strip().lower()
            hints = [h for h in hints if pk_low in str(h["partner_key"]).lower()]

    built = build_ocr_prompt(
        doc_type_code=doc_type["code"],
        doc_type_name=doc_type["name"],
        header_schema=doc_type["header_schema"],
        line_schema=doc_type["line_schema"],
        prompt_addendum=doc_type["prompt_addendum"],
        partner_hints=hints,
        raw_text=sample_text,
        exec_mode=exec_mode,
        ollama_extension=doc_type["ollama_extension"],
    )
    return {
        "doc_type_code": built.doc_type_code,
        "doc_type_name": built.doc_type_name,
        "exec_mode": built.exec_mode,
        "system_prompt": built.system_prompt,
        "user_prompt": built.user_prompt,
        "json_schema": built.json_schema,
        "partner_hints_block": built.partner_hints_block,
        "ollama_extension": built.ollama_extension,
        "ollama_request_options": built.ollama_request_options,
    }


# ---------------------------------------------------------------------------
# 4. Upload lô chứng từ & Pipeline quét OCR / Multi-LLM
# ---------------------------------------------------------------------------


def _run_doc_extraction_pipeline(
    eng: Engine,
    doc_id: int,
    *,
    actor: str,
    provider_id: int | None = None,
    override_doc_type_code: str | None = None,
    transport: Any | None = None,
) -> dict[str, Any]:
    """Chạy toàn bộ pipeline trích xuất cho 1 chứng từ và lưu kết quả xuống DB."""
    now = utc_now_naive()
    with eng.begin() as conn:
        ocr_repo.seed_default_doc_types_if_empty(conn)
        doc = ocr_repo.get_doc_by_id(conn, doc_id)
        if doc is None:
            raise ServiceError(ErrorCode.OCR_DOC_NOT_FOUND, f"Không tìm thấy chứng từ id={doc_id}.")
        if doc["is_purged"]:
            raise ServiceError(
                ErrorCode.OCR_FILE_PURGED,
                f"File gốc của chứng từ #{doc_id} đã được xóa lúc {doc['purged_at']}, không thể quét lại.",
            )
        batch = ocr_repo.get_batch_by_id(conn, doc["batch_id"])
        doc_types_list = ocr_repo.list_doc_types(conn, only_active=True)
        doc_types_by_code = {dt["code"]: dt for dt in doc_types_list}

        eff_provider_id = provider_id if provider_id is not None else (batch["provider_id"] if batch else None)
        raw_provider: dict[str, Any] | None = None
        if eff_provider_id is not None:
            raw_provider = ocr_repo.get_provider_raw_by_id(conn, eff_provider_id)

    storage_path = Path(doc["storage_path"])
    if not storage_path.exists():
        with eng.begin() as conn:
            ocr_repo.update_doc_extraction(
                conn,
                doc_id,
                {
                    "REVIEW_STATUS": "FAILED",
                    "ERROR_MESSAGE": "Không tìm thấy file gốc trên máy chủ.",
                    "LOCKED_BY": None,
                    "LOCKED_AT": None,
                    "UPDATED_BY": actor,
                    "UPDATED_AT": now,
                },
            )
            ocr_repo.refresh_batch_counters(conn, doc["batch_id"], now=now)
        raise ServiceError(ErrorCode.OCR_FILE_PURGED, "Không tìm thấy file gốc trên máy chủ.")

    target_type = (override_doc_type_code or doc["doc_type_code"] or "AUTO").strip().upper()
    warnings: list[str] = []
    raw_text = ""
    page_count = 1
    page_images_b64: list[str] = []
    source_confidence = Decimal("1.0000")
    structured_result: OcrExtractionResult | None = None

    try:
        source_kind = detect_source_kind(storage_path)
        want_images = bool(
            raw_provider is not None and str(raw_provider.get("EXEC_MODE") or "").upper() == "VISION"
        )
        if source_kind in ("PDF_SCAN", "IMAGE"):
            vis = run_vision_ocr(storage_path, source_kind, include_images_b64=want_images)
            raw_text = vis.raw_text
            page_count = vis.page_count
            page_images_b64 = vis.page_images_b64
            if vis.avg_confidence > Decimal("0"):
                source_confidence = vis.avg_confidence
            warnings.extend(vis.warnings)
        else:
            direct = extract_direct_content(
                storage_path,
                source_kind,
                doc_type_code=None if target_type == "AUTO" else target_type,
            )
            raw_text = direct.raw_text
            page_count = direct.page_count
            structured_result = direct.structured_result
            warnings.extend(direct.warnings)

        # Ưu tiên kết quả XML trực tiếp (độ chính xác 100%, không cần tốn token LLM)
        if structured_result is not None and source_kind == "XML":
            result = structured_result
        elif raw_provider is not None and str(raw_provider["PROVIDER_TYPE"]).upper() != "OFFLINE_RULE":
            # Chọn loại chứng từ cho Prompt Engine
            rule_preview = extract_by_rules(
                raw_text,
                doc_type_code=None if target_type == "AUTO" else target_type,
                doc_type_specs=doc_types_by_code,
            )
            resolved_type = rule_preview.doc_type_code if target_type == "AUTO" else target_type
            dt_spec = doc_types_by_code.get(resolved_type) or next(iter(doc_types_by_code.values()))
            with eng.connect() as conn:
                hints = ocr_repo.list_partner_hints(conn, doc_type_code=dt_spec["code"], only_active=True)
            built_prompt = build_ocr_prompt(
                doc_type_code=dt_spec["code"],
                doc_type_name=dt_spec["name"],
                header_schema=dt_spec["header_schema"],
                line_schema=dt_spec["line_schema"],
                prompt_addendum=dt_spec["prompt_addendum"],
                partner_hints=hints,
                raw_text=raw_text,
                exec_mode=str(raw_provider.get("EXEC_MODE") or "TEXT_ONLY"),
                ollama_extension=dt_spec["ollama_extension"],
            )
            cfg = _build_provider_config(raw_provider)
            llm_provider = build_llm_provider(cfg, transport=transport)
            try:
                result, llm_errs = extract_with_self_correction(
                    llm_provider,
                    built_prompt,
                    validation_rules=dt_spec["validation_rules"],
                    images_b64=page_images_b64 if cfg.exec_mode == "VISION" else None,
                    max_retries=1,
                )
                warnings.extend(llm_errs)
            except OcrLlmError as llm_exc:
                # Fallback an toàn sang Offline Rule kèm cảnh báo rõ ràng (đặc biệt với OLLAMA_LOCAL stub)
                warnings.append(f"[{llm_exc.code}] {llm_exc.message} — Đã tự chuyển sang chế độ Offline Rule.")
                result = rule_preview
        else:
            if structured_result is not None:
                result = structured_result
            else:
                result = extract_by_rules(
                    raw_text,
                    doc_type_code=None if target_type == "AUTO" else target_type,
                    doc_type_specs=doc_types_by_code,
                )

        # Hậu kiểm Decimal theo quy tắc của loại chứng từ
        final_type_code = result.doc_type_code.upper()
        dt_for_val = doc_types_by_code.get(final_type_code)
        val_rules = dt_for_val["validation_rules"] if dt_for_val else None
        report = validate_ocr_extraction(result, val_rules)

        # Tính điểm tin cậy tổng hợp động: độ tin cậy nguồn đọc × tỷ lệ phủ trích xuất - phạt lỗi hậu kiểm
        raw_composite = source_confidence * result.confidence_score - Decimal("0.10") * Decimal(len(report.errors))
        composite_confidence = min(Decimal("1.0000"), max(Decimal("0.1000"), raw_composite)).quantize(Decimal("0.0001"))

        all_warnings = list(dict.fromkeys([*warnings, *result.warnings, *report.warnings]))
        validation_payload = {
            "is_valid": report.is_valid,
            "errors": report.errors,
            "warnings": all_warnings,
            "flagged_line_nos": sorted(report.flagged_line_nos),
        }
        raw_ocr_payload = {
            "page_count": page_count,
            "raw_text": raw_text[:60000],
            "source_confidence": format(source_confidence, "f"),
        }
        line_dicts = [
            _line_dto_to_repo_dict(ln, idx, flagged_line_nos=report.flagged_line_nos)
            for idx, ln in enumerate(result.lines, start=1)
        ]

        with eng.begin() as conn:
            ocr_repo.update_doc_extraction(
                conn,
                doc_id,
                {
                    "SOURCE_KIND": source_kind,
                    "DOC_TYPE_CODE": final_type_code,
                    "EXTRACTION_METHOD": result.extraction_method[:40],
                    "HEADER_JSON": _header_json_safe(result.header),
                    "RAW_OCR_JSON": raw_ocr_payload,
                    "VALIDATION_JSON": validation_payload,
                    "CONFIDENCE_SCORE": composite_confidence,
                    "REVIEW_STATUS": report.review_status,
                    "ERROR_MESSAGE": None,
                    "LOCKED_BY": None,
                    "LOCKED_AT": None,
                    "UPDATED_BY": actor,
                    "UPDATED_AT": utc_now_naive(),
                },
            )
            ocr_repo.replace_doc_lines(conn, doc_id, line_dicts)
            ocr_repo.refresh_batch_counters(conn, doc["batch_id"])
            updated_doc = ocr_repo.get_doc_by_id(conn, doc_id)
            assert updated_doc is not None
            updated_doc["lines"] = ocr_repo.get_doc_lines(conn, doc_id)
            return updated_doc

    except Exception as exc:  # noqa: BLE001
        err_msg = str(exc)
        logger.warn("Lỗi quét chứng từ OCR", doc_id=doc_id, error=err_msg[:300])
        with eng.begin() as conn:
            ocr_repo.update_doc_extraction(
                conn,
                doc_id,
                {
                    "REVIEW_STATUS": "FAILED",
                    "ERROR_MESSAGE": err_msg[:950],
                    "LOCKED_BY": None,
                    "LOCKED_AT": None,
                    "UPDATED_BY": actor,
                    "UPDATED_AT": utc_now_naive(),
                },
            )
            ocr_repo.refresh_batch_counters(conn, doc["batch_id"])
            failed_doc = ocr_repo.get_doc_by_id(conn, doc_id)
            assert failed_doc is not None
            failed_doc["lines"] = []
            return failed_doc


@service
@requires_menu("ocr_documents")
def create_ocr_upload_batch(
    ctx: Ctx,
    *,
    files: list[tuple[str, bytes]],
    doc_type_code: str = "AUTO",
    provider_id: int | None = None,
    process_immediately: bool = True,
    transport: Any | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Upload 1 hoặc nhiều chứng từ vào ``storage/ocr/`` và tùy chọn quét ngay."""
    if not files:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Vui lòng chọn ít nhất 1 tệp chứng từ để tải lên.")
    if len(files) > _MAX_FILES_PER_BATCH:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Mỗi đợt tải lên tối đa {_MAX_FILES_PER_BATCH} tệp.",
        )

    eng = engine if engine is not None else get_recon_engine()
    max_bytes = _MAX_OCR_FILE_MB * 1024 * 1024
    validated_files: list[tuple[str, str, bytes]] = []
    for fname, content in files:
        if not content:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Tệp '{fname}' đang rỗng.")
        if len(content) > max_bytes:
            raise ServiceError(
                ErrorCode.FILE_TOO_LARGE,
                f"Tệp '{fname}' vượt quá giới hạn {_MAX_OCR_FILE_MB} MB.",
            )
        try:
            ext = validate_file_extension(fname)
        except ValueError as exc:
            raise ServiceError(ErrorCode.OCR_FILE_UNSUPPORTED, str(exc)) from exc
        validated_files.append((fname, ext, content))

    now = utc_now_naive()
    batch_no = f"OCR-{now.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
    eff_doc_type = (doc_type_code or "AUTO").strip().upper()

    storage_root = _get_ocr_storage_root()
    created_doc_ids: list[int] = []

    with eng.begin() as conn:
        ocr_repo.seed_default_doc_types_if_empty(conn)
        batch_id = ocr_repo.create_batch(
            conn,
            {
                "BATCH_NO": batch_no,
                "DOC_TYPE_CODE": eff_doc_type,
                "PROVIDER_ID": provider_id,
                "STATUS": "QUEUED",
                "TOTAL_FILES": len(validated_files),
                "DONE_FILES": 0,
                "FAILED_FILES": 0,
                "CREATED_BY": ctx.username,
                "CREATED_AT": now,
                "FINISHED_AT": None,
            },
        )
        batch_dir = storage_root / f"batch_{batch_id}"
        batch_dir.mkdir(parents=True, exist_ok=True)

        for idx, (orig_name, ext, content) in enumerate(validated_files, start=1):
            safe_name = _sanitize_filename(orig_name, idx)
            file_path = batch_dir / safe_name
            file_path.write_bytes(content)
            sha256 = hashlib.sha256(content).hexdigest()
            try:
                source_kind = detect_source_kind(file_path)
            except ValueError:
                source_kind = "IMAGE"
            doc_id = ocr_repo.create_doc(
                conn,
                {
                    "BATCH_ID": batch_id,
                    "FILE_NAME": Path(orig_name).name[:260],
                    "FILE_EXT": ext,
                    "FILE_SIZE_BYTES": len(content),
                    "FILE_SHA256": sha256,
                    "STORAGE_PATH": str(file_path),
                    "SOURCE_KIND": source_kind,
                    "DOC_TYPE_CODE": eff_doc_type if eff_doc_type != "AUTO" else "INVOICE",
                    "EXTRACTION_METHOD": "OFFLINE_RULE",
                    "REVIEW_STATUS": "PENDING",
                    "CREATED_BY": ctx.username,
                    "CREATED_AT": now,
                    "UPDATED_BY": ctx.username,
                    "UPDATED_AT": now,
                    "ROW_VERSION": 1,
                },
            )
            created_doc_ids.append(doc_id)

    processed_docs: list[dict[str, Any]] = []
    if process_immediately:
        for d_id in created_doc_ids:
            processed_docs.append(
                _run_doc_extraction_pipeline(
                    eng,
                    d_id,
                    actor=ctx.username,
                    provider_id=provider_id,
                    override_doc_type_code=eff_doc_type,
                    transport=transport,
                )
            )

    with eng.connect() as conn:
        batch_out = ocr_repo.get_batch_by_id(conn, batch_id)
        if not processed_docs:
            processed_docs = ocr_repo.list_docs(conn, batch_id=batch_id)

    return {
        "batch": batch_out,
        "docs": processed_docs,
    }


def process_pending_ocr_docs(
    worker_id: str,
    *,
    engine: Engine | None = None,
    limit: int = 10,
) -> int:
    """Hàm cho Background Worker lấy và xử lý các chứng từ OCR đang ở trạng thái PENDING."""
    eng = engine if engine is not None else get_recon_engine()
    with eng.begin() as conn:
        doc_ids = ocr_repo.claim_pending_doc_ids(conn, worker_id=worker_id, limit=limit)
    processed = 0
    for d_id in doc_ids:
        _run_doc_extraction_pipeline(eng, d_id, actor=f"worker:{worker_id}")
        processed += 1
    return processed


# ---------------------------------------------------------------------------
# 5. Tra cứu, Duyệt Side-by-Side, Quét lại, Export Excel, Đẩy Dataset, Xóa tạm
# ---------------------------------------------------------------------------


@service
@requires_menu("ocr_documents")
def list_ocr_batches(
    ctx: Ctx,
    *,
    limit: int = 50,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        return ocr_repo.list_batches(conn, limit=limit)


@service
@requires_menu("ocr_documents")
def list_ocr_docs(
    ctx: Ctx,
    *,
    batch_id: int | None = None,
    doc_type_code: str | None = None,
    review_status: str | None = None,
    search: str | None = None,
    limit: int = 200,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        return ocr_repo.list_docs(
            conn,
            batch_id=batch_id,
            doc_type_code=doc_type_code,
            review_status=review_status,
            search=search,
            limit=limit,
        )


@service
@requires_menu("ocr_documents")
def get_ocr_doc_detail(
    ctx: Ctx,
    doc_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        doc = ocr_repo.get_doc_by_id(conn, doc_id)
        if doc is None:
            raise ServiceError(ErrorCode.OCR_DOC_NOT_FOUND, f"Không tìm thấy chứng từ id={doc_id}.")
        lines = ocr_repo.get_doc_lines(conn, doc_id)
        doc_type = ocr_repo.get_doc_type_by_code(conn, doc["doc_type_code"])
    doc["lines"] = lines
    doc["doc_type_schema"] = doc_type
    return doc


@service
@requires_menu("ocr_documents")
def update_ocr_doc_review(
    ctx: Ctx,
    doc_id: int,
    dto: OcrDocReviewUpdateDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Lưu chỉnh sửa Header + Lines trên màn Side-by-Side (optimistic locking ROW_VERSION)."""
    eng = engine if engine is not None else get_recon_engine()
    now = utc_now_naive()
    with eng.begin() as conn:
        existing = ocr_repo.get_doc_by_id(conn, doc_id)
        if existing is None:
            raise ServiceError(ErrorCode.OCR_DOC_NOT_FOUND, f"Không tìm thấy chứng từ id={doc_id}.")
        target_type = (dto.doc_type_code or existing["doc_type_code"]).strip().upper()
        doc_type = ocr_repo.get_doc_type_by_code(conn, target_type)
        val_rules = doc_type["validation_rules"] if doc_type else None

        extraction_for_val = OcrExtractionResult(
            doc_type_code=target_type,
            header=dto.header,
            lines=dto.lines,
            confidence_score=parse_decimal_opt(existing.get("confidence_score")) or Decimal("0.90"),
            extraction_method=existing["extraction_method"],
        )
        report = validate_ocr_extraction(extraction_for_val, val_rules)
        eff_status = dto.review_status or report.review_status

        validation_payload = {
            "is_valid": report.is_valid,
            "errors": report.errors,
            "warnings": report.warnings,
            "flagged_line_nos": sorted(report.flagged_line_nos),
        }
        updated_rows = ocr_repo.update_doc_review(
            conn,
            doc_id,
            {
                "DOC_TYPE_CODE": target_type,
                "HEADER_JSON": _header_json_safe(dto.header),
                "VALIDATION_JSON": validation_payload,
                "REVIEW_STATUS": eff_status,
                "REVIEW_NOTE": (dto.review_note or "").strip() or None,
                "UPDATED_BY": ctx.username,
                "UPDATED_AT": now,
            },
            expected_row_version=dto.row_version,
        )
        if updated_rows == 0:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Chứng từ đã được người khác cập nhật, vui lòng tải lại trước khi lưu.",
            )

        line_dicts = [
            _line_dto_to_repo_dict(ln, idx, flagged_line_nos=report.flagged_line_nos)
            for idx, ln in enumerate(dto.lines, start=1)
        ]
        ocr_repo.replace_doc_lines(conn, doc_id, line_dicts)
        ocr_repo.refresh_batch_counters(conn, existing["batch_id"], now=now)

        if eff_status in ("APPROVED", "REJECTED") or eff_status != existing["review_status"]:
            write_audit_log(
                conn,
                "RECON_OCR_DOC",
                doc_id,
                eff_status if eff_status in ("APPROVED", "REJECTED") else "UPDATE",
                ctx.username,
                old_data={"review_status": existing["review_status"]},
                new_data={"review_status": eff_status, "doc_type_code": target_type, "line_count": len(line_dicts)},
                now=now,
            )

        updated = ocr_repo.get_doc_by_id(conn, doc_id)
        assert updated is not None
        updated["lines"] = ocr_repo.get_doc_lines(conn, doc_id)
        return updated


@service
@requires_menu("ocr_documents")
def reprocess_ocr_doc(
    ctx: Ctx,
    doc_id: int,
    *,
    doc_type_code: str | None = None,
    provider_id: int | None = None,
    transport: Any | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    return _run_doc_extraction_pipeline(
        eng,
        doc_id,
        actor=ctx.username,
        provider_id=provider_id,
        override_doc_type_code=doc_type_code,
        transport=transport,
    )


@service
@requires_menu("ocr_documents")
def export_ocr_doc_excel(
    ctx: Ctx,
    doc_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Xuất chứng từ đã trích xuất ra file Excel 2 sheet bằng XlsxWriter."""
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        doc = ocr_repo.get_doc_by_id(conn, doc_id)
        if doc is None:
            raise ServiceError(ErrorCode.OCR_DOC_NOT_FOUND, f"Không tìm thấy chứng từ id={doc_id}.")
        lines = ocr_repo.get_doc_lines(conn, doc_id)

    exports_dir = _get_ocr_storage_root() / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    file_name = f"OCR_{doc['doc_type_code']}_{doc_id}.xlsx"
    export_path = exports_dir / file_name

    wb = xlsxwriter.Workbook(str(export_path))
    try:
        bold = wb.add_format({"bold": True, "bg_color": "#E8EEF5", "border": 1})
        cell = wb.add_format({"border": 1})

        ws_hdr = wb.add_worksheet("Thong_tin_chung")
        ws_hdr.write(0, 0, "Trường thông tin", bold)
        ws_hdr.write(0, 1, "Giá trị", bold)
        meta_rows = [
            ("ID chứng từ", str(doc["id"])),
            ("Tên tệp gốc", doc["file_name"]),
            ("Loại chứng từ", doc["doc_type_code"]),
            ("Nguồn định dạng", doc["source_kind"]),
            ("Phương thức bóc tách", doc["extraction_method"]),
            ("Trạng thái duyệt", doc["review_status"]),
            ("Độ tin cậy", str(doc["confidence_score"] or "")),
        ]
        for k, v in (doc.get("header") or {}).items():
            meta_rows.append((str(k), "" if v is None else str(v)))
        for r_idx, (k, v) in enumerate(meta_rows, start=1):
            ws_hdr.write(r_idx, 0, k, cell)
            ws_hdr.write(r_idx, 1, v, cell)
        ws_hdr.set_column(0, 0, 28)
        ws_hdr.set_column(1, 1, 52)

        ws_lines = wb.add_worksheet("Chi_tiet_dong")
        headers = [
            "STT",
            "Mã hàng",
            "Tên hàng hóa / dịch vụ",
            "ĐVT",
            "Số lượng",
            "Đơn giá",
            "Chiết khấu",
            "Thuế suất (%)",
            "Thành tiền",
            "Cần rà soát",
        ]
        for c_idx, h in enumerate(headers):
            ws_lines.write(0, c_idx, h, bold)
        for r_idx, ln in enumerate(lines, start=1):
            ws_lines.write(r_idx, 0, ln["line_no"], cell)
            ws_lines.write(r_idx, 1, ln["item_code"], cell)
            ws_lines.write(r_idx, 2, ln["item_name"], cell)
            ws_lines.write(r_idx, 3, ln["unit"], cell)
            ws_lines.write(r_idx, 4, ln["qty"] or "", cell)
            ws_lines.write(r_idx, 5, ln["unit_price"] or "", cell)
            ws_lines.write(r_idx, 6, ln["discount"] or "", cell)
            ws_lines.write(r_idx, 7, ln["tax_rate"] or "", cell)
            ws_lines.write(r_idx, 8, ln["line_amount"] or "", cell)
            ws_lines.write(r_idx, 9, "Cần kiểm tra" if ln["needs_review"] else "Hợp lệ", cell)
        ws_lines.set_column(0, 0, 8)
        ws_lines.set_column(1, 1, 18)
        ws_lines.set_column(2, 2, 42)
        ws_lines.set_column(3, 9, 15)
    finally:
        wb.close()

    return {
        "doc_id": doc_id,
        "file_name": file_name,
        "export_path": str(export_path),
        "download_url": f"/download/ocr-export/{doc_id}",
    }


@service
@requires_menu("ocr_documents")
def push_ocr_doc_to_dataset(
    ctx: Ctx,
    doc_id: int,
    dataset_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Đẩy dữ liệu chứng từ OCR (Header + Lines phẳng) sang Dataset nội bộ qua ``ingest_records_or_df_to_dataset``."""
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        doc = ocr_repo.get_doc_by_id(conn, doc_id)
        if doc is None:
            raise ServiceError(ErrorCode.OCR_DOC_NOT_FOUND, f"Không tìm thấy chứng từ id={doc_id}.")
        lines = ocr_repo.get_doc_lines(conn, doc_id)

    header = doc.get("header") or {}
    base_record = {
        "OCR_DOC_ID": str(doc["id"]),
        "DOC_TYPE_CODE": str(doc["doc_type_code"]),
        "FILE_NAME": str(doc["file_name"]),
        **{str(k).upper(): ("" if v is None else str(v)) for k, v in header.items()},
    }

    records: list[dict[str, Any]] = []
    if lines:
        for ln in lines:
            rec = dict(base_record)
            rec.update(
                {
                    "LINE_NO": str(ln["line_no"]),
                    "ITEM_CODE": str(ln["item_code"] or ""),
                    "ITEM_NAME": str(ln["item_name"] or ""),
                    "UNIT": str(ln["unit"] or ""),
                    "QTY": str(ln["qty"] or ""),
                    "UNIT_PRICE": str(ln["unit_price"] or ""),
                    "DISCOUNT": str(ln["discount"] or ""),
                    "TAX_RATE": str(ln["tax_rate"] or ""),
                    "LINE_AMOUNT": str(ln["line_amount"] or ""),
                }
            )
            records.append(rec)
    else:
        records.append(base_record)

    ingest_res = ingest_records_or_df_to_dataset(
        dataset_id,
        records,
        actor=ctx.username,
        source_type="FILE_UPLOAD",
        source_ref=f"ocr-doc-{doc_id}:{doc['file_name']}",
        reject_on_row_errors=False,
        engine=eng,
    )

    now = utc_now_naive()
    with eng.begin() as conn:
        ocr_repo.update_doc_extraction(
            conn,
            doc_id,
            {
                "EXPORTED_DATASET_ID": int(dataset_id),
                "UPDATED_BY": ctx.username,
                "UPDATED_AT": now,
            },
        )
        write_audit_log(
            conn,
            "RECON_OCR_DOC",
            doc_id,
            "PUSH_DATASET",
            ctx.username,
            new_data={
                "dataset_id": int(dataset_id),
                "row_count": len(records),
                "batch_id": ingest_res.get("batch", {}).get("id"),
            },
            now=now,
        )

    return {
        "doc_id": doc_id,
        "dataset_id": int(dataset_id),
        "pushed_rows": len(records),
        "ingest_result": ingest_res,
    }


@service
@requires_menu("ocr_documents")
def purge_ocr_doc_file(
    ctx: Ctx,
    doc_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Xóa file gốc tạm trên đĩa khi người dùng chủ động yêu cầu + ghi RECON_AUDIT_LOG."""
    eng = engine if engine is not None else get_recon_engine()
    now = utc_now_naive()
    with eng.begin() as conn:
        doc = ocr_repo.get_doc_by_id(conn, doc_id)
        if doc is None:
            raise ServiceError(ErrorCode.OCR_DOC_NOT_FOUND, f"Không tìm thấy chứng từ id={doc_id}.")
        if doc["is_purged"]:
            return {
                "doc_id": doc_id,
                "already_purged": True,
                "purged_at": doc["purged_at"],
                "purged_by": doc["purged_by"],
            }

        storage_root = _get_ocr_storage_root().resolve()
        removed_physical = False
        if doc["storage_path"]:
            candidate = Path(doc["storage_path"]).resolve()
            if candidate.is_relative_to(storage_root) and candidate.exists():
                candidate.unlink()
                removed_physical = True

        ocr_repo.mark_doc_purged(conn, doc_id, purged_by=ctx.username, now=now)
        write_audit_log(
            conn,
            "RECON_OCR_DOC",
            doc_id,
            "PURGE_TEMP",
            ctx.username,
            old_data={"file_name": doc["file_name"], "file_size_bytes": doc["file_size_bytes"]},
            new_data={"purged": True, "removed_physical": removed_physical},
            now=now,
        )
        updated = ocr_repo.get_doc_by_id(conn, doc_id)
        assert updated is not None
        return {
            "doc_id": doc_id,
            "already_purged": False,
            "removed_physical": removed_physical,
            "purged_at": updated["purged_at"],
            "purged_by": updated["purged_by"],
        }
