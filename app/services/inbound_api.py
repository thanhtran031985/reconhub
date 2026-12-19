"""Service quản trị và thực thi Động cơ Inbound Data API Cấu hình hóa (Task 1015).

Chức năng chính:
- CRUD cấu hình `RECON_INBOUND_API` + `RECON_INBOUND_API_TARGET` (RBAC ADMIN / TEMPLATE_OWNER,
  khóa sửa/xóa khi `IS_ACTIVE='Y'` theo SEC-001, optimistic lock `ROW_VERSION`, mã hóa Fernet, `RECON_AUDIT_LOG`).
- Cấp phát token `OAUTH2_CLIENT_CREDENTIALS` (RFC 6749 `grant_type=client_credentials`, HS256 JWT kèm secret fingerprint).
- Thực thi ingest `SYNC` (200/422) & `ASYNC` (202 -> Worker `RelayWorker`), chống trùng `Idempotency-Key`,
  tràn payload > 256 KB ra `storage/inbound_api/`, validate payload động (0 `eval`), ghi đa bảng Cha–Con nguyên tử.
- Dry-run Simulator (preview `would_insert`/`would_update`/`would_delete`/`would_skip_stale` không ghi DB).
- Replay bản ghi lỗi và Purge log theo yêu cầu người dùng (`ADMIN`, ghi `RECON_AUDIT_LOG`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import urlparse

import httpx
import polars as pl
from sqlalchemy import Connection, Engine, case, delete, func, select, update
from sqlalchemy.exc import IntegrityError

from app.core.audit import write_audit_log
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.logging import get_logger
from app.core.time import to_iso, utc_now_naive
from app.db.engine import get_recon_engine
from app.db.helpers import chunked_ints, chunked_values, pk_from_insert
from app.db.metadata import (
    recon_dataset,
    recon_dataset_col,
    recon_inbound_api,
    recon_inbound_api_log,
    recon_inbound_api_target,
    recon_ingest_batch,
    recon_lookup_type,
)
from app.engine.dataset_ddl import ensure_dataset_lifecycle_columns
from app.engine.dataset_writer import (
    _atomic_tx,
    _StepKeyOutcomes,
    _write_dataframe_on_conn,
    compare_event_version,
    count_active_rows_for_keys,
    delete_rows_by_parent_keys,
    fetch_existing_key_states,
    fetch_rows_by_business_keys,
    normalize_canonical_key_tuple,
)
from app.engine.inbound_hooks import InboundHookContext, list_inbound_hooks, run_inbound_hook
from app.engine.inbound_mapping import (
    evaluate_target_mapping,
    is_json_path_present,
    normalize_field_mapping,
)
from app.engine.inbound_response import render_inbound_response, resolve_response_template
from app.engine.json_extract import (
    extract_json_path,
    extract_records,
    parse_json_safe,
    records_to_polars_df,
)
from app.engine.payload_validator import resolve_record_action, validate_payload
from app.engine.webhook_sig import (
    compute_outbox_backoff_seconds,
    issue_oauth2_access_token,
    redact_webhook_headers,
    sign_webhook_payload,
    verify_api_key,
    verify_bearer_token,
    verify_oauth2_access_token,
    verify_webhook_hmac,
)
from app.schemas.dataset import (
    DatasetColSpec,
    DedupPolicy,
    WriteMode,
    validate_dataset_table_name,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.inbound_api import (
    ActionModeConfig,
    AuthType,
    DeletePolicy,
    ExecutionMode,
    FieldMappingSpec,
    InboundApiCreate,
    InboundApiTargetIn,
    InboundApiUpdate,
    InboundDryRunResult,
    InboundLogStatus,
    MappingSourceType,
    PayloadValidationError,
    PostActionConfig,
    TargetDryRunPreview,
    WriteAction,
    WriteOnPolicy,
)
from app.services import service
from app.services.dataset import _col_row_to_spec
from app.services.perm import effective_menus, has_role, is_admin
from app.services.webhook_outbound import emit_outbound_event

logger = get_logger(__name__)

INLINE_PAYLOAD_MAX_BYTES = 256 * 1024  # 256 KB
_MAX_LOG_PREVIEW_BYTES = 200 * 1024  # 200 KB
_INBOUND_STORAGE_SUBDIR = "inbound_api"
_VALID_ROW_ACTIONS = frozenset({"INSERT", "UPDATE", "UPSERT", "DELETE"})


def _json_dumps(obj: Any) -> str:
    def _default(val: Any) -> Any:
        if isinstance(val, Decimal):
            return format(val, "f")
        if isinstance(val, datetime):
            return val.isoformat()
        raise TypeError(f"Cannot serialize {type(val).__name__}")

    return json.dumps(obj, ensure_ascii=False, default=_default)


def _json_loads_opt(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return raw
    txt = str(raw).strip()
    if not txt:
        return None
    return json.loads(txt)


def _require_api_editor(ctx: Ctx, engine: Engine) -> None:
    if not has_role(ctx, "ADMIN", "TEMPLATE_OWNER", engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên (ADMIN) hoặc Chủ mẫu (TEMPLATE_OWNER) mới được quản trị Inbound Data API.",
        )


def _require_api_operator(ctx: Ctx, engine: Engine) -> None:
    if not has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR", engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên (ADMIN), Chủ mẫu (TEMPLATE_OWNER) hoặc Vận hành (OPERATOR) mới được thực hiện thao tác này.",
        )


def _require_admin(ctx: Ctx, engine: Engine) -> None:
    if not has_role(ctx, "ADMIN", engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên (ADMIN) mới được thực hiện thao tác này.",
        )


def _require_inbound_menu(ctx: Ctx, engine: Engine) -> None:
    if is_admin(ctx, engine=engine):
        return
    if "inbound_apis" not in effective_menus(ctx, engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Bạn không có quyền truy cập chức năng API Dữ liệu vào.",
        )


def _storage_dir() -> Path:
    root = Path(get_settings().RECON_STORAGE_DIR).resolve() / _INBOUND_STORAGE_SUBDIR
    root.mkdir(parents=True, exist_ok=True)
    return root


def _persist_payload(raw_bytes: bytes) -> tuple[str | None, str | None, str, int]:
    """Lưu payload inline nếu <= 256 KB, ngược lại tràn an toàn ra storage/inbound_api/<sha256>.json."""
    sha = hashlib.sha256(raw_bytes).hexdigest()
    size = len(raw_bytes)
    if size <= INLINE_PAYLOAD_MAX_BYTES:
        return raw_bytes.decode("utf-8", errors="replace"), None, sha, size

    base_dir = _storage_dir()
    target_path = (base_dir / f"{sha}.json").resolve()
    if not target_path.is_relative_to(base_dir):
        raise ServiceError(ErrorCode.INTERNAL_ERROR, "Đường dẫn lưu trữ payload không hợp lệ.")
    if not target_path.exists():
        tmp_path = base_dir / f".tmp_{sha}_{secrets.token_hex(6)}"
        tmp_path.write_bytes(raw_bytes)
        try:
            os.replace(tmp_path, target_path)
        except PermissionError:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            if not target_path.exists():
                raise
    return None, str(target_path), sha, size


def _load_stored_payload_bytes(payload_text: Any, storage_path: Any) -> bytes:
    if payload_text is not None:
        return str(payload_text).encode("utf-8")
    if storage_path:
        base_dir = _storage_dir()
        resolved = Path(str(storage_path)).resolve()
        if not resolved.is_relative_to(base_dir):
            raise ServiceError(ErrorCode.FORBIDDEN, "Đường dẫn tệp payload nằm ngoài thư mục cho phép.")
        if not resolved.exists():
            raise ServiceError(ErrorCode.NOT_FOUND, "Tệp payload lịch sử đã bị xóa khỏi ổ đĩa.")
        return resolved.read_bytes()
    return b""


def _get_header_ci(headers: Mapping[str, str], name: str) -> str | None:
    target = name.lower()
    for k, v in headers.items():
        if str(k).lower() == target:
            return str(v)
    return None


def _generate_inbound_secret(prefix: str = "inbsec") -> str:
    return f"{prefix}_{secrets.token_urlsafe(32)}"


def _serialize_target_row(
    row: Mapping[Any, Any],
    ds_info: Mapping[int, Mapping[Any, Any]] | None = None,
) -> dict[str, Any]:
    ds_id = int(row["TARGET_DATASET_ID"])
    ds = ds_info.get(ds_id) if ds_info else None
    return {
        "id": int(row["ID"]),
        "api_id": int(row["API_ID"]),
        "step_order": int(row["STEP_ORDER"]),
        "target_name": str(row["TARGET_NAME"]),
        "target_dataset_id": ds_id,
        "dataset_code": str(ds["CODE"]) if ds else None,
        "table_name": str(ds["TABLE_NAME"]) if ds else None,
        "records_path": str(row["RECORDS_PATH"]),
        "parent_key_inherit": _json_loads_opt(row["PARENT_KEY_INHERIT_JSON"]) or {},
        "write_action_default": str(row["WRITE_ACTION_DEFAULT"]),
        "delete_policy_override": str(row["DELETE_POLICY_OVERRIDE"]) if row["DELETE_POLICY_OVERRIDE"] else None,
        "business_key_cols": _json_loads_opt(row["BUSINESS_KEY_COLS_JSON"]) or [],
        "parent_key_cols": _json_loads_opt(row["PARENT_KEY_COLS_JSON"]) or [],
        "field_mapping": _json_loads_opt(row["FIELD_MAPPING_JSON"]) or {},
        "event_version_source": str(row["EVENT_VERSION_SOURCE"]) if row["EVENT_VERSION_SOURCE"] else None,
        "dedup_policy": str(row["DEDUP_POLICY"]),
        "is_enabled": str(row["IS_ENABLED"]).upper() == "Y",
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
    }


def _serialize_api_row(
    row: Mapping[Any, Any],
    *,
    targets: list[dict[str, Any]] | None = None,
    target_count: int | None = None,
) -> dict[str, Any]:
    methods = [m.strip().upper() for m in str(row["ALLOWED_METHODS"] or "POST").split(",") if m.strip()]
    out: dict[str, Any] = {
        "id": int(row["ID"]),
        "code": str(row["CODE"]),
        "name": str(row["NAME"]),
        "description": str(row["DESCRIPTION"]) if row["DESCRIPTION"] is not None else None,
        "is_active": str(row["IS_ACTIVE"]).upper() == "Y",
        "execution_mode": str(row["EXECUTION_MODE"]),
        "allowed_methods": methods,
        "auth_type": str(row["AUTH_TYPE"]),
        "has_secret": bool(row["SECRET_ENC"]),
        "signature_header": str(row["SIGNATURE_HEADER"]),
        "timestamp_header": str(row["TIMESTAMP_HEADER"]),
        "api_key_header": str(row["API_KEY_HEADER"]),
        "oauth_client_id": str(row["OAUTH_CLIENT_ID"]) if row["OAUTH_CLIENT_ID"] else None,
        "oauth_token_ttl_sec": int(row["OAUTH_TOKEN_TTL_SEC"] or 3600),
        "oauth_scope": str(row["OAUTH_SCOPE"]) if row["OAUTH_SCOPE"] else None,
        "max_payload_bytes": int(row["MAX_PAYLOAD_BYTES"] or 5242880),
        "action_mode_config": _json_loads_opt(row["ACTION_MODE_CONFIG_JSON"]) or ActionModeConfig().model_dump(),
        "delete_policy": str(row["DELETE_POLICY"]),
        "event_version_col": str(row["EVENT_VERSION_COL"]) if row["EVENT_VERSION_COL"] else None,
        "validation_rules": _json_loads_opt(row["VALIDATION_RULES_JSON"]),
        "async_validate_on_ingest": str(row["ASYNC_VALIDATE_ON_INGEST"]).upper() == "Y",
        "post_action_config": _json_loads_opt(row["POST_ACTION_CONFIG_JSON"]),
        "max_retries": int(row["MAX_RETRIES"] or 0),
        "retention_warn_days": int(row["RETENTION_WARN_DAYS"] or 30),
        "row_version": int(row["ROW_VERSION"] or 1),
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]) if row["UPDATED_BY"] else None,
        "updated_at": to_iso(row["UPDATED_AT"]),
    }
    if targets is not None:
        out["targets"] = targets
        out["target_count"] = len(targets)
    elif target_count is not None:
        out["target_count"] = target_count
    return out


def _validate_targets_against_datasets(
    conn: Connection,
    targets: Sequence[InboundApiTargetIn],
) -> dict[int, Mapping[Any, Any]]:
    if not targets:
        return {}
    ds_ids = sorted({int(t.target_dataset_id) for t in targets})
    ds_map: dict[int, Mapping[Any, Any]] = {}
    for chunk in chunked_ints(ds_ids):
        rows = (
            conn.execute(select(recon_dataset).where(recon_dataset.c.ID.in_(chunk)))
            .mappings()
            .all()
        )
        for r in rows:
            ds_map[int(r["ID"])] = r

    col_map: dict[int, set[str]] = {did: set() for did in ds_map}
    for chunk in chunked_ints(list(ds_map.keys())):
        crows = conn.execute(
            select(recon_dataset_col.c.DATASET_ID, recon_dataset_col.c.COL_NAME).where(
                recon_dataset_col.c.DATASET_ID.in_(chunk)
            )
        ).all()
        for did, cname in crows:
            col_map[int(did)].add(str(cname).upper())

    for t in targets:
        ds = ds_map.get(int(t.target_dataset_id))
        if ds is None:
            raise ServiceError(
                ErrorCode.INGEST_API_INVALID_TARGET,
                f"Target '{t.target_name}' trỏ tới Dataset không tồn tại (id={t.target_dataset_id}).",
            )
        tbl_name = str(ds["TABLE_NAME"] or "")
        try:
            validate_dataset_table_name(tbl_name)
        except ValueError as exc:
            raise ServiceError(
                ErrorCode.INGEST_API_INVALID_TARGET,
                f"Target '{t.target_name}' chỉ được phép ghi vào bảng Dataset RECON_DS_* ({exc}).",
            ) from exc

        ds_cols = col_map.get(int(t.target_dataset_id), set())
        if ds_cols:
            for bk in t.business_key_cols:
                if bk.upper() not in ds_cols:
                    raise ServiceError(
                        ErrorCode.INGEST_API_INVALID_TARGET,
                        f"Cột khóa nghiệp vụ '{bk}' không tồn tại trong Dataset '{ds['CODE']}'.",
                    )
            for pk in t.parent_key_cols:
                if pk.upper() not in ds_cols:
                    raise ServiceError(
                        ErrorCode.INGEST_API_INVALID_TARGET,
                        f"Cột khóa cha '{pk}' không tồn tại trong Dataset '{ds['CODE']}'.",
                    )
    return ds_map


def _insert_targets(
    conn: Connection,
    api_id: int,
    targets: Sequence[InboundApiTargetIn],
    now: datetime,
) -> None:
    for t in sorted(targets, key=lambda x: x.step_order):
        conn.execute(
            recon_inbound_api_target.insert().values(
                API_ID=api_id,
                STEP_ORDER=t.step_order,
                TARGET_NAME=t.target_name,
                TARGET_DATASET_ID=t.target_dataset_id,
                RECORDS_PATH=t.records_path,
                PARENT_KEY_INHERIT_JSON=_json_dumps(t.parent_key_inherit) if t.parent_key_inherit else None,
                WRITE_ACTION_DEFAULT=t.write_action_default.value,
                DELETE_POLICY_OVERRIDE=t.delete_policy_override.value if t.delete_policy_override else None,
                BUSINESS_KEY_COLS_JSON=_json_dumps(t.business_key_cols) if t.business_key_cols else None,
                PARENT_KEY_COLS_JSON=_json_dumps(t.parent_key_cols) if t.parent_key_cols else None,
                FIELD_MAPPING_JSON=_json_dumps(t.field_mapping),
                EVENT_VERSION_SOURCE=t.event_version_source,
                DEDUP_POLICY=t.dedup_policy.value,
                IS_ENABLED="Y" if t.is_enabled else "N",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )


def _load_targets_with_datasets(conn: Connection, api_id: int) -> list[dict[str, Any]]:
    trows = (
        conn.execute(
            select(recon_inbound_api_target)
            .where(recon_inbound_api_target.c.API_ID == api_id)
            .order_by(recon_inbound_api_target.c.STEP_ORDER.asc())
        )
        .mappings()
        .all()
    )
    if not trows:
        return []
    ds_ids = sorted({int(r["TARGET_DATASET_ID"]) for r in trows})
    ds_map: dict[int, Mapping[Any, Any]] = {}
    for chunk in chunked_ints(ds_ids):
        for r in conn.execute(select(recon_dataset).where(recon_dataset.c.ID.in_(chunk))).mappings().all():
            ds_map[int(r["ID"])] = r
    return [_serialize_target_row(r, ds_map) for r in trows]


# ---------------------------------------------------------------------------
# CRUD & Governance Services
# ---------------------------------------------------------------------------


@service
def create_inbound_api(
    ctx: Ctx,
    dto: InboundApiCreate | Mapping[str, Any],
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_api_editor(ctx, eng)
    parsed = dto if isinstance(dto, InboundApiCreate) else InboundApiCreate.model_validate(dto)
    now = utc_now_naive()
    plain_secret = parsed.plain_secret or _generate_inbound_secret()
    secret_enc = encrypt_secret(plain_secret)

    with eng.begin() as conn:
        dup_code = conn.execute(
            select(recon_inbound_api.c.ID).where(recon_inbound_api.c.CODE == parsed.code)
        ).scalar_one_or_none()
        if dup_code is not None:
            raise ServiceError(
                ErrorCode.INGEST_API_CODE_EXISTS,
                f"Mã Inbound API '{parsed.code}' đã tồn tại.",
            )

        if parsed.auth_type == AuthType.OAUTH2_CLIENT_CREDENTIALS and parsed.oauth_client_id:
            dup_cid = conn.execute(
                select(recon_inbound_api.c.ID).where(
                    recon_inbound_api.c.OAUTH_CLIENT_ID == parsed.oauth_client_id
                )
            ).scalar_one_or_none()
            if dup_cid is not None:
                raise ServiceError(
                    ErrorCode.INGEST_API_CODE_EXISTS,
                    f"OAuth2 client_id '{parsed.oauth_client_id}' đã được sử dụng bởi API khác.",
                )

        _validate_targets_against_datasets(conn, parsed.targets)

        try:
            res = conn.execute(
                recon_inbound_api.insert().values(
                    CODE=parsed.code,
                    NAME=parsed.name,
                    DESCRIPTION=parsed.description,
                    IS_ACTIVE="N",
                    EXECUTION_MODE=parsed.execution_mode.value,
                    ALLOWED_METHODS=",".join(parsed.allowed_methods),
                    AUTH_TYPE=parsed.auth_type.value,
                    SECRET_ENC=secret_enc,
                    SIGNATURE_HEADER=parsed.signature_header,
                    TIMESTAMP_HEADER=parsed.timestamp_header,
                    API_KEY_HEADER=parsed.api_key_header,
                    OAUTH_CLIENT_ID=parsed.oauth_client_id,
                    OAUTH_TOKEN_TTL_SEC=parsed.oauth_token_ttl_sec,
                    OAUTH_SCOPE=parsed.oauth_scope,
                    MAX_PAYLOAD_BYTES=parsed.max_payload_bytes,
                    ACTION_MODE_CONFIG_JSON=_json_dumps(parsed.action_mode_config.model_dump()),
                    DELETE_POLICY=parsed.delete_policy.value,
                    EVENT_VERSION_COL=parsed.event_version_col,
                    VALIDATION_RULES_JSON=(
                        _json_dumps(parsed.validation_rules.model_dump())
                        if parsed.validation_rules is not None
                        else None
                    ),
                    ASYNC_VALIDATE_ON_INGEST="Y" if parsed.async_validate_on_ingest else "N",
                    POST_ACTION_CONFIG_JSON=(
                        _json_dumps(parsed.post_action_config.model_dump())
                        if parsed.post_action_config is not None
                        else None
                    ),
                    MAX_RETRIES=parsed.max_retries,
                    RETENTION_WARN_DAYS=parsed.retention_warn_days,
                    ROW_VERSION=1,
                    CREATED_BY=ctx.username,
                    CREATED_AT=now,
                    UPDATED_BY=ctx.username,
                    UPDATED_AT=now,
                )
            )
        except IntegrityError as exc:
            raise ServiceError(
                ErrorCode.INGEST_API_CODE_EXISTS,
                "Mã Inbound API hoặc OAuth2 client_id đã tồn tại.",
            ) from exc
        api_id = pk_from_insert(res)
        if parsed.targets:
            _insert_targets(conn, api_id, parsed.targets, now)

        row = (
            conn.execute(select(recon_inbound_api).where(recon_inbound_api.c.ID == api_id))
            .mappings()
            .one()
        )
        targets_out = _load_targets_with_datasets(conn, api_id)
        data = _serialize_api_row(row, targets=targets_out)

        write_audit_log(
            conn,
            "RECON_INBOUND_API",
            str(api_id),
            "CREATE",
            ctx.username,
            new_data={
                "code": parsed.code,
                "name": parsed.name,
                "auth_type": parsed.auth_type.value,
                "execution_mode": parsed.execution_mode.value,
                "target_count": len(targets_out),
            },
            now=now,
        )

    data["plain_secret"] = plain_secret
    return data


def _get_inbound_api_in_conn(conn: Connection, api_id: int) -> dict[str, Any]:
    row = (
        conn.execute(select(recon_inbound_api).where(recon_inbound_api.c.ID == int(api_id)))
        .mappings()
        .first()
    )
    if row is None:
        raise ServiceError(ErrorCode.INGEST_API_NOT_FOUND, f"Không tìm thấy Inbound API id={api_id}.")
    targets = _load_targets_with_datasets(conn, int(api_id))
    return _serialize_api_row(row, targets=targets)


def _list_inbound_apis_in_conn(conn: Connection, *, active_only: bool = False) -> list[dict[str, Any]]:
    stmt = select(recon_inbound_api).order_by(recon_inbound_api.c.ID.desc())
    if active_only:
        stmt = stmt.where(recon_inbound_api.c.IS_ACTIVE == "Y")
    rows = conn.execute(stmt).mappings().all()
    if not rows:
        return []
    api_ids = [int(r["ID"]) for r in rows]
    counts: dict[int, int] = {}
    for chunk in chunked_ints(api_ids):
        crows = conn.execute(
            select(recon_inbound_api_target.c.API_ID, func.count(recon_inbound_api_target.c.ID))
            .where(recon_inbound_api_target.c.API_ID.in_(chunk))
            .group_by(recon_inbound_api_target.c.API_ID)
        ).all()
        for aid, cnt in crows:
            counts[int(aid)] = int(cnt)
    return [_serialize_api_row(r, target_count=counts.get(int(r["ID"]), 0)) for r in rows]


@service
def get_inbound_api(
    ctx: Ctx,
    api_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_inbound_menu(ctx, eng)
    with eng.connect() as conn:
        return _get_inbound_api_in_conn(conn, int(api_id))


@service
def list_inbound_apis(
    ctx: Ctx,
    *,
    active_only: bool = False,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    eng = engine if engine is not None else get_recon_engine()
    _require_inbound_menu(ctx, eng)
    with eng.connect() as conn:
        return _list_inbound_apis_in_conn(conn, active_only=active_only)


@service
def update_inbound_api(
    ctx: Ctx,
    api_id: int,
    dto: InboundApiUpdate | Mapping[str, Any],
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_api_editor(ctx, eng)
    parsed = dto if isinstance(dto, InboundApiUpdate) else InboundApiUpdate.model_validate(dto)
    now = utc_now_naive()

    with eng.begin() as conn:
        existing = (
            conn.execute(select(recon_inbound_api).where(recon_inbound_api.c.ID == int(api_id)))
            .mappings()
            .first()
        )
        if existing is None:
            raise ServiceError(ErrorCode.INGEST_API_NOT_FOUND, f"Không tìm thấy Inbound API id={api_id}.")

        # SEC-001: Khóa sửa cấu hình đang bật
        if str(existing["IS_ACTIVE"]).upper() == "Y":
            raise ServiceError(
                ErrorCode.INGEST_API_ACTIVE_LOCKED,
                "Cấu hình Inbound API đang bật. Hãy tạm ngưng (tắt) trước khi chỉnh sửa.",
            )

        current_rv = int(existing["ROW_VERSION"] or 1)
        if parsed.expected_row_version is not None and parsed.expected_row_version != current_rv:
            raise ServiceError(
                ErrorCode.INGEST_API_CONFLICT,
                "Cấu hình đã được người khác thay đổi. Vui lòng tải lại trước khi lưu.",
            )

        effective_auth = parsed.auth_type.value if parsed.auth_type is not None else str(existing["AUTH_TYPE"])
        effective_cid = (
            parsed.oauth_client_id
            if parsed.oauth_client_id is not None
            else (str(existing["OAUTH_CLIENT_ID"]) if existing["OAUTH_CLIENT_ID"] else None)
        )
        if effective_auth == AuthType.OAUTH2_CLIENT_CREDENTIALS.value:
            if not effective_cid or not effective_cid.strip():
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    "OAUTH2_CLIENT_CREDENTIALS bắt buộc khai báo oauth_client_id.",
                )
            dup_cid = conn.execute(
                select(recon_inbound_api.c.ID).where(
                    recon_inbound_api.c.OAUTH_CLIENT_ID == effective_cid.strip(),
                    recon_inbound_api.c.ID != int(api_id),
                )
            ).scalar_one_or_none()
            if dup_cid is not None:
                raise ServiceError(
                    ErrorCode.INGEST_API_CODE_EXISTS,
                    f"OAuth2 client_id '{effective_cid}' đã được sử dụng bởi API khác.",
                )

        if parsed.targets is not None:
            _validate_targets_against_datasets(conn, parsed.targets)

        upd: dict[str, Any] = {
            "UPDATED_BY": ctx.username,
            "UPDATED_AT": now,
            "ROW_VERSION": current_rv + 1,
        }
        if parsed.name is not None:
            upd["NAME"] = parsed.name
        if parsed.description is not None:
            upd["DESCRIPTION"] = parsed.description.strip() or None
        if parsed.execution_mode is not None:
            upd["EXECUTION_MODE"] = parsed.execution_mode.value
        if parsed.allowed_methods is not None:
            upd["ALLOWED_METHODS"] = ",".join(parsed.allowed_methods)
        if parsed.auth_type is not None:
            upd["AUTH_TYPE"] = parsed.auth_type.value
        if parsed.signature_header is not None:
            upd["SIGNATURE_HEADER"] = parsed.signature_header
        if parsed.timestamp_header is not None:
            upd["TIMESTAMP_HEADER"] = parsed.timestamp_header
        if parsed.api_key_header is not None:
            upd["API_KEY_HEADER"] = parsed.api_key_header
        if parsed.oauth_client_id is not None:
            upd["OAUTH_CLIENT_ID"] = parsed.oauth_client_id.strip() or None
        if parsed.oauth_token_ttl_sec is not None:
            upd["OAUTH_TOKEN_TTL_SEC"] = parsed.oauth_token_ttl_sec
        if parsed.oauth_scope is not None:
            upd["OAUTH_SCOPE"] = parsed.oauth_scope.strip() or None
        if parsed.max_payload_bytes is not None:
            upd["MAX_PAYLOAD_BYTES"] = parsed.max_payload_bytes
        if parsed.action_mode_config is not None:
            upd["ACTION_MODE_CONFIG_JSON"] = _json_dumps(parsed.action_mode_config.model_dump())
        if parsed.delete_policy is not None:
            upd["DELETE_POLICY"] = parsed.delete_policy.value
        if parsed.event_version_col is not None:
            upd["EVENT_VERSION_COL"] = parsed.event_version_col.strip() or None
        if parsed.validation_rules is not None:
            upd["VALIDATION_RULES_JSON"] = _json_dumps(parsed.validation_rules.model_dump())
        if parsed.async_validate_on_ingest is not None:
            upd["ASYNC_VALIDATE_ON_INGEST"] = "Y" if parsed.async_validate_on_ingest else "N"
        if parsed.post_action_config is not None:
            upd["POST_ACTION_CONFIG_JSON"] = _json_dumps(parsed.post_action_config.model_dump())
        if parsed.max_retries is not None:
            upd["MAX_RETRIES"] = parsed.max_retries
        if parsed.retention_warn_days is not None:
            upd["RETENTION_WARN_DAYS"] = parsed.retention_warn_days

        try:
            res = conn.execute(
                update(recon_inbound_api)
                .where(
                    recon_inbound_api.c.ID == int(api_id),
                    recon_inbound_api.c.IS_ACTIVE == "N",
                    recon_inbound_api.c.ROW_VERSION == current_rv,
                )
                .values(**upd)
            )
        except IntegrityError as exc:
            raise ServiceError(
                ErrorCode.INGEST_API_CODE_EXISTS,
                "OAuth2 client_id đã được sử dụng bởi API khác.",
            ) from exc
        if int(res.rowcount or 0) == 0:
            raise ServiceError(
                ErrorCode.INGEST_API_CONFLICT,
                "Không thể cập nhật do xung đột phiên bản hoặc cấu hình vừa được bật.",
            )

        if parsed.targets is not None:
            conn.execute(
                delete(recon_inbound_api_target).where(recon_inbound_api_target.c.API_ID == int(api_id))
            )
            _insert_targets(conn, int(api_id), parsed.targets, now)

        row = (
            conn.execute(select(recon_inbound_api).where(recon_inbound_api.c.ID == int(api_id)))
            .mappings()
            .one()
        )
        targets_out = _load_targets_with_datasets(conn, int(api_id))
        write_audit_log(
            conn,
            "RECON_INBOUND_API",
            str(api_id),
            "UPDATE",
            ctx.username,
            old_data={"name": existing["NAME"], "row_version": current_rv},
            new_data={"name": row["NAME"], "row_version": int(row["ROW_VERSION"]), "target_count": len(targets_out)},
            now=now,
        )
        return _serialize_api_row(row, targets=targets_out)


@service
def toggle_inbound_api_active(
    ctx: Ctx,
    api_id: int,
    is_active: bool,
    *,
    expected_row_version: int | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_api_editor(ctx, eng)
    now = utc_now_naive()
    target_flag = "Y" if is_active else "N"

    with eng.begin() as conn:
        existing = (
            conn.execute(select(recon_inbound_api).where(recon_inbound_api.c.ID == int(api_id)))
            .mappings()
            .first()
        )
        if existing is None:
            raise ServiceError(ErrorCode.INGEST_API_NOT_FOUND, f"Không tìm thấy Inbound API id={api_id}.")

        current_rv = int(existing["ROW_VERSION"] or 1)
        if expected_row_version is not None and expected_row_version != current_rv:
            raise ServiceError(ErrorCode.INGEST_API_CONFLICT, "Phiên bản cấu hình không khớp, vui lòng tải lại.")

        if is_active:
            if not existing["SECRET_ENC"]:
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    "Không thể bật Inbound API khi chưa thiết lập khóa bí mật xác thực.",
                )
            if (
                str(existing["AUTH_TYPE"]) == AuthType.OAUTH2_CLIENT_CREDENTIALS.value
                and not existing["OAUTH_CLIENT_ID"]
            ):
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    "Không thể bật Inbound API OAuth2 khi chưa khai báo oauth_client_id.",
                )
            enabled_targets = conn.execute(
                select(func.count(recon_inbound_api_target.c.ID)).where(
                    recon_inbound_api_target.c.API_ID == int(api_id),
                    recon_inbound_api_target.c.IS_ENABLED == "Y",
                )
            ).scalar_one()
            if int(enabled_targets or 0) < 1:
                raise ServiceError(
                    ErrorCode.INGEST_API_INVALID_TARGET,
                    "Cần cấu hình ít nhất 1 bảng đích Dataset đang bật trước khi kích hoạt Inbound API.",
                )

        res = conn.execute(
            update(recon_inbound_api)
            .where(recon_inbound_api.c.ID == int(api_id), recon_inbound_api.c.ROW_VERSION == current_rv)
            .values(
                IS_ACTIVE=target_flag,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
                ROW_VERSION=current_rv + 1,
            )
        )
        if int(res.rowcount or 0) == 0:
            raise ServiceError(ErrorCode.INGEST_API_CONFLICT, "Xung đột cập nhật trạng thái cấu hình.")

        row = (
            conn.execute(select(recon_inbound_api).where(recon_inbound_api.c.ID == int(api_id)))
            .mappings()
            .one()
        )
        targets_out = _load_targets_with_datasets(conn, int(api_id))
        write_audit_log(
            conn,
            "RECON_INBOUND_API",
            str(api_id),
            "ACTIVATE" if is_active else "DEACTIVATE",
            ctx.username,
            old_data={"is_active": existing["IS_ACTIVE"]},
            new_data={"is_active": target_flag},
            now=now,
        )
        return _serialize_api_row(row, targets=targets_out)


@service
def rotate_inbound_api_secret(
    ctx: Ctx,
    api_id: int,
    *,
    new_secret: str | None = None,
    expected_row_version: int | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_api_editor(ctx, eng)
    now = utc_now_naive()

    if new_secret is not None:
        cleaned = new_secret.strip()
        if len(cleaned) < 8 or len(cleaned) > 512:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Khóa bí mật mới phải từ 8 đến 512 ký tự.")
        plain_secret = cleaned
    else:
        plain_secret = _generate_inbound_secret()
    secret_enc = encrypt_secret(plain_secret)

    with eng.begin() as conn:
        existing = (
            conn.execute(select(recon_inbound_api).where(recon_inbound_api.c.ID == int(api_id)))
            .mappings()
            .first()
        )
        if existing is None:
            raise ServiceError(ErrorCode.INGEST_API_NOT_FOUND, f"Không tìm thấy Inbound API id={api_id}.")

        current_rv = int(existing["ROW_VERSION"] or 1)
        if expected_row_version is not None and expected_row_version != current_rv:
            raise ServiceError(ErrorCode.INGEST_API_CONFLICT, "Phiên bản cấu hình không khớp.")

        res = conn.execute(
            update(recon_inbound_api)
            .where(recon_inbound_api.c.ID == int(api_id), recon_inbound_api.c.ROW_VERSION == current_rv)
            .values(
                SECRET_ENC=secret_enc,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
                ROW_VERSION=current_rv + 1,
            )
        )
        if int(res.rowcount or 0) == 0:
            raise ServiceError(ErrorCode.INGEST_API_CONFLICT, "Xung đột khi xoay khóa bí mật.")

        write_audit_log(
            conn,
            "RECON_INBOUND_API",
            str(api_id),
            "ROTATE_SECRET",
            ctx.username,
            new_data={"code": existing["CODE"], "row_version": current_rv + 1},
            now=now,
        )

    return {
        "api_id": int(api_id),
        "code": str(existing["CODE"]),
        "row_version": current_rv + 1,
        "plain_secret": plain_secret,
    }


@service
def delete_inbound_api(
    ctx: Ctx,
    api_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_api_editor(ctx, eng)
    now = utc_now_naive()

    with eng.begin() as conn:
        existing = (
            conn.execute(select(recon_inbound_api).where(recon_inbound_api.c.ID == int(api_id)))
            .mappings()
            .first()
        )
        if existing is None:
            raise ServiceError(ErrorCode.INGEST_API_NOT_FOUND, f"Không tìm thấy Inbound API id={api_id}.")

        # SEC-001: Khóa xóa cấu hình đang bật
        if str(existing["IS_ACTIVE"]).upper() == "Y":
            raise ServiceError(
                ErrorCode.INGEST_API_ACTIVE_LOCKED,
                "Cấu hình Inbound API đang bật. Hãy tạm ngưng trước khi xóa.",
            )

        res = conn.execute(
            delete(recon_inbound_api).where(
                recon_inbound_api.c.ID == int(api_id),
                recon_inbound_api.c.IS_ACTIVE == "N",
            )
        )
        if int(res.rowcount or 0) == 0:
            raise ServiceError(ErrorCode.INGEST_API_ACTIVE_LOCKED, "Không thể xóa cấu hình đang hoạt động.")

        write_audit_log(
            conn,
            "RECON_INBOUND_API",
            str(api_id),
            "DELETE",
            ctx.username,
            old_data={"code": existing["CODE"], "name": existing["NAME"]},
            now=now,
        )
    return {"deleted_id": int(api_id), "code": str(existing["CODE"])}


# ---------------------------------------------------------------------------
# OAuth2 Client Credentials Token Service (RFC 6749)
# ---------------------------------------------------------------------------


def issue_inbound_oauth2_token(
    eng: Engine,
    *,
    client_id: str,
    client_secret: str,
    requested_scope: str | None = None,
    api_code: str | None = None,
    now_ts: int | None = None,
) -> tuple[int, dict[str, Any]]:
    """Cấp phát access_token (JWT HS256) cho cơ chế OAUTH2_CLIENT_CREDENTIALS."""
    cid = (client_id or "").strip()
    csec = client_secret or ""
    if not cid or not csec:
        return (
            401,
            {
                "ok": False,
                "error": "invalid_client",
                "code": ErrorCode.INGEST_API_OAUTH_INVALID.value,
                "message": "Thiếu client_id hoặc client_secret.",
            },
        )

    with eng.connect() as conn:
        stmt = select(recon_inbound_api).where(
            recon_inbound_api.c.AUTH_TYPE == AuthType.OAUTH2_CLIENT_CREDENTIALS.value,
            recon_inbound_api.c.OAUTH_CLIENT_ID == cid,
        )
        if api_code:
            stmt = stmt.where(recon_inbound_api.c.CODE == api_code.strip().upper())
        row = conn.execute(stmt).mappings().first()

    if row is None or str(row["IS_ACTIVE"]).upper() != "Y" or not row["SECRET_ENC"]:
        return (
            401,
            {
                "ok": False,
                "error": "invalid_client",
                "code": ErrorCode.INGEST_API_OAUTH_INVALID.value,
                "message": "Thông tin xác thực OAuth2 client không hợp lệ hoặc API chưa kích hoạt.",
            },
        )

    expected_secret = decrypt_secret(str(row["SECRET_ENC"]))
    if not expected_secret or not hmac.compare_digest(expected_secret.encode("utf-8"), csec.encode("utf-8")):
        return (
            401,
            {
                "ok": False,
                "error": "invalid_client",
                "code": ErrorCode.INGEST_API_OAUTH_INVALID.value,
                "message": "Thông tin xác thực OAuth2 client không hợp lệ.",
            },
        )

    configured_scope = str(row["OAUTH_SCOPE"] or "").strip()
    effective_scope = configured_scope
    if requested_scope and requested_scope.strip():
        req_set = set(requested_scope.strip().split())
        if configured_scope:
            allowed_set = set(configured_scope.split())
            if not req_set.issubset(allowed_set):
                return (
                    400,
                    {
                        "ok": False,
                        "error": "invalid_scope",
                        "code": ErrorCode.INGEST_API_OAUTH_INVALID.value,
                        "message": "Scope yêu cầu vượt quá phạm vi được cấp phép của API.",
                    },
                )
        effective_scope = " ".join(sorted(req_set))

    signing_key = get_settings().RECON_SECRET_KEY
    ttl_sec = int(row["OAUTH_TOKEN_TTL_SEC"] or 3600)
    token, expires_in = issue_oauth2_access_token(
        signing_key=signing_key,
        api_code=str(row["CODE"]),
        client_id=cid,
        client_secret=expected_secret,
        ttl_seconds=ttl_sec,
        scope=effective_scope or None,
        now_ts=now_ts,
    )
    resp: dict[str, Any] = {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": expires_in,
        "api_code": str(row["CODE"]),
    }
    if effective_scope:
        resp["scope"] = effective_scope
    return 200, resp


# ---------------------------------------------------------------------------
# Auth Verification, Mapping & Parent–Child Extraction Helpers
# ---------------------------------------------------------------------------


def verify_inbound_api_auth(
    api_row: Mapping[Any, Any],
    raw_body: bytes,
    headers: Mapping[str, str],
    *,
    now_ts: int | None = None,
) -> tuple[bool, str | None]:
    auth_type = str(api_row["AUTH_TYPE"] or AuthType.HMAC_SHA256.value).upper()
    secret_enc = api_row.get("SECRET_ENC")
    if not secret_enc:
        return (False, "API chưa được cấu hình khóa bí mật xác thực.")
    secret = decrypt_secret(str(secret_enc))
    if not secret:
        return (False, "Không giải mã được khóa bí mật xác thực.")

    if auth_type == AuthType.HMAC_SHA256.value:
        sig_hdr = _get_header_ci(headers, str(api_row.get("SIGNATURE_HEADER") or "X-ReconHub-Signature"))
        ts_hdr = _get_header_ci(headers, str(api_row.get("TIMESTAMP_HEADER") or "X-ReconHub-Timestamp"))
        return verify_webhook_hmac(secret, raw_body, sig_hdr, ts_hdr, now_ts=now_ts)

    if auth_type == AuthType.BEARER_TOKEN.value:
        auth_hdr = _get_header_ci(headers, "Authorization")
        if verify_bearer_token(secret, auth_hdr):
            return (True, None)
        return (False, "Bearer token không hợp lệ.")

    if auth_type == AuthType.API_KEY.value:
        key_hdr_name = str(api_row.get("API_KEY_HEADER") or "X-API-Key")
        provided = _get_header_ci(headers, key_hdr_name)
        if verify_api_key(secret, provided):
            return (True, None)
        return (False, f"Header {key_hdr_name} không hợp lệ.")

    if auth_type == AuthType.OAUTH2_CLIENT_CREDENTIALS.value:
        auth_hdr = _get_header_ci(headers, "Authorization")
        ok, err, _claims = verify_oauth2_access_token(
            signing_key=get_settings().RECON_SECRET_KEY,
            auth_header=auth_hdr,
            expected_api_code=str(api_row["CODE"]),
            expected_client_id=str(api_row.get("OAUTH_CLIENT_ID") or ""),
            expected_client_secret=secret,
            required_scope=str(api_row.get("OAUTH_SCOPE") or "") or None,
            now_ts=now_ts,
        )
        return (ok, err)

    return (False, f"Cơ chế xác thực không được hỗ trợ: {auth_type}.")


_PARENT_REF_EXPR_RE = re.compile(r"\$parent\.([A-Za-z_][A-Za-z0-9_]*)")


def _parse_action_cfg(api_row: Mapping[Any, Any]) -> ActionModeConfig:
    raw = _json_loads_opt(api_row.get("ACTION_MODE_CONFIG_JSON"))
    if isinstance(raw, ActionModeConfig):
        return raw
    if isinstance(raw, Mapping):
        return ActionModeConfig.model_validate(raw)
    return ActionModeConfig()


def _parse_post_action_cfg(api_row: Mapping[Any, Any]) -> PostActionConfig:
    raw = _json_loads_opt(api_row.get("POST_ACTION_CONFIG_JSON"))
    if isinstance(raw, PostActionConfig):
        return raw
    if isinstance(raw, Mapping):
        return PostActionConfig.model_validate(raw)
    return PostActionConfig()


def _resolve_row_action(
    raw_record: Mapping[str, Any],
    *,
    action_cfg: ActionModeConfig,
    http_method: str,
    target_default: str,
) -> str:
    if target_default in ("INSERT", "UPDATE", "UPSERT", "DELETE"):
        if action_cfg.mode == "HTTP_METHOD":
            mapped = action_cfg.method_map.get(http_method.upper())
            if mapped:
                return mapped
        return target_default
    return resolve_record_action(raw_record, action_cfg=action_cfg, http_method=http_method)


def _extract_records_flex(payload: Any, path: str) -> list[dict[str, Any]]:
    """Trích xuất danh sách bản ghi từ JSONPath, chấp nhận cả 1 object đơn lẫn mảng object."""
    clean_path = (path or "$").strip() or "$"
    if clean_path.upper() in ("AUTO", "$AUTO"):
        return extract_records(payload, clean_path)
    raw = extract_json_path(payload, clean_path)
    if raw is None:
        return []
    if isinstance(raw, Mapping):
        return [dict(raw)]
    return extract_records(payload, clean_path)


def _load_target_meta(
    conn: Connection,
    api_row: Mapping[Any, Any],
    target_row: Mapping[Any, Any],
) -> dict[str, Any]:
    ds_id = int(target_row["TARGET_DATASET_ID"])
    ds = conn.execute(select(recon_dataset).where(recon_dataset.c.ID == ds_id)).mappings().first()
    if ds is None:
        raise ServiceError(
            ErrorCode.INGEST_API_INVALID_TARGET,
            f"Dataset đích id={ds_id} không tồn tại.",
        )
    table_name = validate_dataset_table_name(str(ds["TABLE_NAME"]))
    col_rows = (
        conn.execute(
            select(recon_dataset_col)
            .where(recon_dataset_col.c.DATASET_ID == ds_id)
            .order_by(recon_dataset_col.c.DISPLAY_ORDER.asc(), recon_dataset_col.c.ID.asc())
        )
        .mappings()
        .all()
    )
    col_specs: list[DatasetColSpec] = [_col_row_to_spec(r) for r in col_rows]

    parent_inherit_raw = target_row.get("PARENT_KEY_INHERIT_JSON")
    parent_inherit = (
        dict(parent_inherit_raw)
        if isinstance(parent_inherit_raw, Mapping)
        else (_json_loads_opt(parent_inherit_raw) or {})
    )
    bks_raw = target_row.get("BUSINESS_KEY_COLS_JSON")
    business_keys = [
        str(c).upper() for c in (bks_raw if isinstance(bks_raw, list) else (_json_loads_opt(bks_raw) or []))
    ]
    pks_raw = target_row.get("PARENT_KEY_COLS_JSON")
    parent_keys = [
        str(c).upper() for c in (pks_raw if isinstance(pks_raw, list) else (_json_loads_opt(pks_raw) or []))
    ]
    fm_raw = target_row.get("FIELD_MAPPING_JSON")
    field_mapping = dict(fm_raw) if isinstance(fm_raw, Mapping) else (_json_loads_opt(fm_raw) or {})
    field_specs = normalize_field_mapping(field_mapping)

    write_action_default = str(target_row.get("WRITE_ACTION_DEFAULT") or WriteAction.UPSERT.value).upper()
    delete_policy = cast(
        Literal["SOFT_DELETE", "HARD_DELETE"],
        str(
            target_row.get("DELETE_POLICY_OVERRIDE") or api_row.get("DELETE_POLICY") or DeletePolicy.SOFT_DELETE.value
        ).upper(),
    )
    api_ev_col = str(api_row.get("EVENT_VERSION_COL") or "").strip() or None
    ev_source = str(target_row.get("EVENT_VERSION_SOURCE") or "").strip() or api_ev_col

    return {
        "step_order": int(target_row["STEP_ORDER"]),
        "target_name": str(target_row["TARGET_NAME"]),
        "dataset_id": ds_id,
        "dataset_code": str(ds["CODE"]),
        "table_name": table_name,
        "col_specs": col_specs,
        "col_by_name": {c.col_name.upper(): c for c in col_specs},
        "records_path": str(target_row.get("RECORDS_PATH") or "$").strip() or "$",
        "parent_inherit": parent_inherit,
        "business_keys": business_keys,
        "parent_keys": parent_keys,
        "field_mapping": field_mapping,
        "field_specs": field_specs,
        "write_action_default": write_action_default,
        "delete_policy": delete_policy,
        "ev_source": ev_source,
        "dedup_policy": DedupPolicy(str(target_row.get("DEDUP_POLICY") or DedupPolicy.LAST_WINS.value)),
    }


def _collect_referenced_parent_cols(target_metas: Sequence[Mapping[str, Any]]) -> list[str]:
    """Thu thập danh sách cột bảng Master được các bước con tham chiếu qua $parent.* hoặc parent_key_inherit."""
    cols: list[str] = []
    seen: set[str] = {"__ID"}
    for tmeta in target_metas[1:]:
        fspecs: Mapping[str, FieldMappingSpec] = tmeta["field_specs"]
        for sp in fspecs.values():
            if sp.source == MappingSourceType.PARENT_REF and sp.parent_ref:
                suffix = sp.parent_ref[len("$parent.") :].upper()
                if suffix and suffix not in seen:
                    seen.add(suffix)
                    cols.append(suffix)
            elif sp.source == MappingSourceType.EXPR and sp.expr:
                for m in _PARENT_REF_EXPR_RE.finditer(sp.expr):
                    suffix = m.group(1).upper()
                    if suffix and suffix not in seen:
                        seen.add(suffix)
                        cols.append(suffix)
        for p_src in (tmeta.get("parent_inherit") or {}).values():
            s = str(p_src or "").strip()
            if s.startswith("$parent."):
                suffix = s[len("$parent.") :].upper()
            elif s.isidentifier() and not s.startswith("__"):
                suffix = s.upper()
            else:
                continue
            if suffix and suffix not in seen:
                seen.add(suffix)
                cols.append(suffix)
    # Luôn kèm toàn bộ AUTO_KEY / business key của Master (nếu có) để cập nhật tái sử dụng đúng khóa
    if target_metas:
        m_specs: Mapping[str, FieldMappingSpec] = target_metas[0]["field_specs"]
        for col_n, sp in m_specs.items():
            if sp.source == MappingSourceType.AUTO_KEY and col_n.upper() not in seen:
                seen.add(col_n.upper())
                cols.append(col_n.upper())
    return cols


def _is_child_target(t_idx: int, tmeta: Mapping[str, Any], root_path: str) -> bool:
    if t_idx == 0:
        return False
    if tmeta["parent_inherit"] or tmeta["parent_keys"]:
        return True
    fspecs: Mapping[str, FieldMappingSpec] = tmeta["field_specs"]
    if any(sp.source == MappingSourceType.PARENT_REF for sp in fspecs.values()):
        return True
    return str(tmeta["records_path"] or "$") != root_path


def _resolve_target_mode_and_actions(
    tmeta: Mapping[str, Any],
    *,
    action_cfg: ActionModeConfig,
    http_method: str,
    raw_records: Sequence[Mapping[str, Any]],
) -> tuple[WriteMode | str, list[str] | None]:
    wa = str(tmeta["write_action_default"])
    if wa == WriteAction.REPLACE_BY_PARENT_KEY.value:
        return WriteMode.REPLACE_BY_PARENT_KEY, None
    if wa == WriteAction.ACTION_DRIVEN.value:
        return WriteMode.ACTION_DRIVEN, [
            _resolve_row_action(
                r,
                action_cfg=action_cfg,
                http_method=http_method,
                target_default=WriteAction.ACTION_DRIVEN.value,
            )
            for r in raw_records
        ]
    if wa == WriteAction.INSERT.value:
        return WriteMode.APPEND, ["INSERT"] * len(raw_records)
    if wa == WriteAction.UPDATE.value:
        return WriteMode.ACTION_DRIVEN, ["UPDATE"] * len(raw_records)
    if wa == WriteAction.DELETE.value:
        return WriteMode.DELETE, ["DELETE"] * len(raw_records)

    # UPSERT default
    if action_cfg.mode == "HTTP_METHOD":
        method_act = action_cfg.method_map.get(http_method.upper(), action_cfg.default_action)
        if method_act == "DELETE":
            return WriteMode.DELETE, ["DELETE"] * len(raw_records)
        if method_act == "UPDATE":
            return WriteMode.ACTION_DRIVEN, ["UPDATE"] * len(raw_records)
        if method_act == "INSERT":
            return WriteMode.APPEND, ["INSERT"] * len(raw_records)
        return WriteMode.UPSERT, ["UPSERT"] * len(raw_records)
    return WriteMode.UPSERT, ["UPSERT"] * len(raw_records)


def _extract_event_versions(
    raw_records: Sequence[Mapping[str, Any]],
    mapped_records: Sequence[Mapping[str, Any]],
    *,
    ev_source: str | None,
    inherited_evs: Sequence[Any] | None = None,
) -> list[str | None] | None:
    if not ev_source:
        return None
    out: list[str | None] = []
    for idx, (raw_rec, mapped_rec) in enumerate(zip(raw_records, mapped_records, strict=True)):
        ev = extract_json_path(raw_rec, ev_source)
        if ev is None:
            ev = mapped_rec.get(ev_source.upper())
        if ev is None and inherited_evs is not None and idx < len(inherited_evs):
            ev = inherited_evs[idx]
        if ev is None:
            out.append(None)
        elif isinstance(ev, Decimal):
            out.append(format(ev, "f"))
        else:
            s = str(ev).strip()
            out.append(s if s else None)
    return out


def _resolve_parent_fk_for_child(
    tmeta: Mapping[str, Any],
    *,
    parent_ctx: Mapping[str, Any],
    parent_raw: Mapping[str, Any],
) -> tuple[dict[str, Any], tuple[Any, ...] | None]:
    """Tính giá trị kế thừa cho 1 bản ghi cha và bộ khóa ``parent_key_cols`` đã phân giải (hỗ trợ ``$parent.__ID``)."""
    inherited_vals: dict[str, Any] = {}
    fspecs: Mapping[str, FieldMappingSpec] = tmeta["field_specs"]
    for col_name, sp in fspecs.items():
        if sp.source == MappingSourceType.PARENT_REF and sp.parent_ref:
            suffix = sp.parent_ref[len("$parent.") :]
            val = parent_ctx.get(suffix) if suffix in parent_ctx else parent_ctx.get(suffix.upper())
            inherited_vals[col_name.upper()] = val

    for child_col, parent_src in (tmeta.get("parent_inherit") or {}).items():
        cu = str(child_col).upper()
        if cu in inherited_vals and inherited_vals[cu] is not None:
            continue
        src_s = str(parent_src or "").strip()
        if src_s.startswith("$parent."):
            suffix = src_s[len("$parent.") :]
            val = parent_ctx.get(suffix) if suffix in parent_ctx else parent_ctx.get(suffix.upper())
        elif src_s.upper() in parent_ctx and parent_ctx.get(src_s.upper()) is not None:
            val = parent_ctx.get(src_s.upper())
        else:
            val = extract_json_path(parent_raw, src_s)
        inherited_vals[cu] = val

    pkeys: list[str] = tmeta["parent_keys"]
    if not pkeys:
        return inherited_vals, None
    fk_vals: list[Any] = []
    for pk in pkeys:
        v = inherited_vals.get(pk)
        if v is None:
            v = parent_ctx.get(pk)
        if v is None or (isinstance(v, str) and not v.strip()):
            return inherited_vals, None
        fk_vals.append(v)
    return inherited_vals, tuple(fk_vals)


def _build_selected_df(
    tmeta: Mapping[str, Any],
    mapped_records: Sequence[Mapping[str, Any]],
    *,
    db_identity_cols: set[str],
    col_write_on: Mapping[str, WriteOnPolicy],
) -> pl.DataFrame:
    col_names = [c.col_name for c in tmeta["col_specs"]]
    mapped_cols = (
        {str(k).upper() for k in tmeta["field_mapping"]}
        | {str(k).upper() for k in tmeta["parent_inherit"]}
        | {str(k).upper() for k in tmeta["business_keys"]}
        | {str(k).upper() for k in tmeta["parent_keys"]}
    )
    for rec in mapped_records:
        for k in rec:
            mapped_cols.add(str(k).upper())
    selected = [
        c
        for c in col_names
        if c.upper() in mapped_cols
        and c.upper() not in db_identity_cols
        and col_write_on.get(c.upper(), WriteOnPolicy.ALWAYS) != WriteOnPolicy.IGNORE
    ]
    if not selected:
        selected = col_names
    return (
        records_to_polars_df(list(mapped_records), columns=selected)
        if mapped_records
        else pl.DataFrame(schema={c: pl.String for c in selected})
    )


def _apply_hooks_if_configured(
    mapped_records: list[dict[str, Any]],
    row_present_cols: list[set[str]],
    *,
    hook_codes: Sequence[str | None],
    api_code: str,
    step_order: int,
    target_name: str,
    http_method: str,
    raw_records: Sequence[Mapping[str, Any]],
    parent_contexts: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    cur = mapped_records
    for hc in hook_codes:
        if not hc:
            continue
        before = [dict(r) for r in cur]
        hctx = InboundHookContext(
            api_code=api_code,
            step_order=step_order,
            target_name=target_name,
            http_method=http_method,
            records=cur,
            raw_records=raw_records,
            parent_contexts=parent_contexts,
        )
        cur = run_inbound_hook(hc, hctx)
        for idx, row in enumerate(cur):
            if idx < len(row_present_cols):
                prev_row = before[idx] if idx < len(before) else {}
                for k, v in row.items():
                    if k not in prev_row or prev_row[k] != v:
                        row_present_cols[idx].add(str(k).upper())
    return cur


def _execute_targets_atomic(
    eng: Engine,
    api_row: Mapping[Any, Any],
    target_rows: Sequence[Mapping[Any, Any]],
    payload: Any,
    *,
    http_method: str,
    actor: str,
    source_ref: str,
    now: datetime,
    idempotency_key: str | None = None,
) -> tuple[int | None, dict[str, Any]]:
    """Thực thi Pipeline tuần tự Master -> Detail trong DUY NHẤT 1 giao dịch nguyên tử (_atomic_tx).

    - Không dùng ``lastrowid``: sau bước Master, truy vấn 1 lượt theo lô (<= 500) lấy ``{business_key -> {__ID, AUTO_KEY, cols}}``
      (và pre-lookup trước ``DELETE`` để Cascade Delete Detail hoạt động cả khi ``HARD_DELETE``).
    - Tương thích ngược 100% O2C/P2P cũ; hỗ trợ đủ 6 nguồn mapping, ``write_on``, ``missing_policy``,
      xung đột ``409`` khi ``INSERT``, giữ nguyên Detail khi ``UPDATE`` Master không gửi key mảng con.
    """
    ordered_rows = sorted(target_rows, key=lambda r: int(r["STEP_ORDER"]))
    if not ordered_rows:
        raise ServiceError(ErrorCode.INGEST_API_INVALID_TARGET, "API chưa có bảng đích Dataset nào đang bật.")

    with eng.connect() as conn:
        target_metas = [_load_target_meta(conn, api_row, trow) for trow in ordered_rows]

    # DB-002: chạy DDL ensure_dataset_lifecycle_columns TRƯỚC khi mở transaction (an toàn Oracle)
    seen_tables: set[str] = set()
    for tm in target_metas:
        tbl = str(tm["table_name"])
        if tbl not in seen_tables:
            seen_tables.add(tbl)
            ensure_dataset_lifecycle_columns(eng, tbl)

    val_cfg_raw = _json_loads_opt(api_row.get("VALIDATION_RULES_JSON"))
    fallback_root = str(target_metas[0]["records_path"] or "$")
    root_path = (
        str(val_cfg_raw["records_path"])
        if isinstance(val_cfg_raw, Mapping) and val_cfg_raw.get("records_path")
        else fallback_root
    )
    action_cfg = _parse_action_cfg(api_row)
    post_cfg = _parse_post_action_cfg(api_row)
    api_code = str(api_row.get("CODE") or "")
    api_ev_col = str(api_row.get("EVENT_VERSION_COL") or "").strip() or None
    needed_parent_cols = _collect_referenced_parent_cols(target_metas)

    # Tạo RECON_INGEST_BATCH cho từng target trước giao dịch dữ liệu
    batch_ids: list[int] = []
    with eng.begin() as conn:
        for tm in target_metas:
            batch_wm, _ = _resolve_target_mode_and_actions(
                tm,
                action_cfg=action_cfg,
                http_method=http_method,
                raw_records=[],
            )
            batch_wm_str = batch_wm.value if isinstance(batch_wm, WriteMode) else str(batch_wm)
            bres = conn.execute(
                recon_ingest_batch.insert().values(
                    DATASET_ID=int(tm["dataset_id"]),
                    SOURCE_TYPE="INBOUND_API",
                    SOURCE_REF=source_ref[:500],
                    WRITE_MODE=batch_wm_str,
                    STATUS="PROCESSING",
                    TOTAL_ROWS=0,
                    CREATED_BY=actor,
                    CREATED_AT=now,
                    STARTED_AT=now,
                )
            )
            batch_ids.append(pk_from_insert(bres))

    per_target_summaries: list[tuple[dict[str, Any], int, Any]] = []
    total_received = total_inserted = total_updated = total_deleted = total_skipped_stale = 0

    try:
        with _atomic_tx(eng) as conn:
            root_raw_records: list[dict[str, Any]] = []
            parent_ctx_by_idx: dict[int, dict[str, Any]] = {}
            parent_action_by_idx: dict[int, str] = {}
            parent_outcome_by_idx: dict[int, str] = {}

            for t_idx, (tm, bid) in enumerate(zip(target_metas, batch_ids, strict=True)):
                col_by_name: dict[str, DatasetColSpec] = tm["col_by_name"]
                bkeys: list[str] = tm["business_keys"]
                bkey_specs = [col_by_name[k] for k in bkeys if k in col_by_name]
                pkeys: list[str] = tm["parent_keys"]
                pkey_specs = [col_by_name[k] for k in pkeys if k in col_by_name]
                sys_ctx = {
                    "api_code": api_code,
                    "idempotency_key": idempotency_key,
                    "batch_id": bid,
                    "http_method": http_method,
                    "now_utc": now,
                }
                step_hook = post_cfg.target_hooks.get(str(tm["step_order"]))
                step_outcomes = _StepKeyOutcomes()

                if not _is_child_target(t_idx, tm, root_path):
                    raw_recs = _extract_records_flex(payload, str(tm["records_path"]))
                    if t_idx == 0:
                        root_raw_records = raw_recs

                    eff_mode, row_actions = _resolve_target_mode_and_actions(
                        tm,
                        action_cfg=action_cfg,
                        http_method=http_method,
                        raw_records=raw_recs,
                    )
                    eval_res = evaluate_target_mapping(
                        raw_recs,
                        tm["field_mapping"],
                        conn=conn,
                        system_context=sys_ctx,
                    )
                    if eval_res.errors:
                        raise ServiceError(
                            ErrorCode.INGEST_API_VALIDATION_FAILED,
                            f"Lỗi đánh giá công thức ánh xạ trên '{tm['target_name']}': {eval_res.errors[0]}",
                            details={"mapping_errors": eval_res.errors[:50]},
                        )

                    hooks_to_run = [post_cfg.pre_write_hook_code if t_idx == 0 else None, step_hook]
                    mapped_recs = _apply_hooks_if_configured(
                        eval_res.records,
                        eval_res.row_present_cols,
                        hook_codes=hooks_to_run,
                        api_code=api_code,
                        step_order=int(tm["step_order"]),
                        target_name=str(tm["target_name"]),
                        http_method=http_method,
                        raw_records=raw_recs,
                    )
                    ev_list = _extract_event_versions(raw_recs, mapped_recs, ev_source=tm["ev_source"])

                    # Pre-lookup Master rows trước DELETE (cần cho Cascade HARD_DELETE/SOFT_DELETE & Response Template $master.*)
                    has_resp_tpls = bool(post_cfg.response_templates)
                    master_lookup_cols = list(
                        dict.fromkeys(
                            list(needed_parent_cols)
                            + (
                                [str(c.col_name).upper() for c in tm["col_specs"]]
                                if has_resp_tpls
                                else []
                            )
                        )
                    )
                    pre_del_db_map: dict[tuple[Any, ...], dict[str, Any]] = {}
                    if t_idx == 0 and (len(target_metas) > 1 or has_resp_tpls) and bkey_specs and mapped_recs:
                        del_tuples: list[tuple[Any, ...]] = []
                        for r_idx, mr in enumerate(mapped_recs):
                            act_r = row_actions[r_idx] if row_actions is not None else str(eff_mode)
                            if act_r == "DELETE" or eff_mode == WriteMode.DELETE:
                                kt_raw = tuple(mr.get(k) for k in bkeys)
                                if all(v is not None and str(v).strip() != "" for v in kt_raw):
                                    del_tuples.append(kt_raw)
                        if del_tuples:
                            pre_del_db_map = fetch_rows_by_business_keys(
                                conn,
                                str(tm["table_name"]),
                                bkey_specs,
                                del_tuples,
                                select_cols=master_lookup_cols,
                                active_only=False,
                            )

                    df = _build_selected_df(
                        tm,
                        mapped_recs,
                        db_identity_cols=eval_res.db_identity_cols,
                        col_write_on=eval_res.col_write_on,
                    )
                    col_write_on_str = {k: v.value for k, v in eval_res.col_write_on.items()}
                    writer_row_actions = row_actions if eff_mode == WriteMode.ACTION_DRIVEN else None

                    summary = _write_dataframe_on_conn(
                        conn,
                        str(tm["table_name"]),
                        tm["col_specs"],
                        df,
                        batch_id=bid,
                        write_mode=eff_mode,
                        business_keys=bkeys,
                        dedup_policy=tm["dedup_policy"],
                        ingested_at=now,
                        chunk_size=500,
                        row_actions=writer_row_actions,
                        event_versions=ev_list,
                        delete_policy=tm["delete_policy"],
                        row_present_cols=eval_res.row_present_cols if mapped_recs else None,
                        col_write_on=col_write_on_str,
                        strict_insert_conflict=True,
                        _key_outcomes=step_outcomes,
                    )

                    # Post-lookup Master rows theo lô <= 500 (KHÔNG lastrowid) để lấy __ID & AUTO_KEY thực trong DB
                    if t_idx == 0:
                        need_post_lookup = (len(target_metas) > 1 or has_resp_tpls) and bool(bkey_specs) and bool(mapped_recs)
                        post_db_map: dict[tuple[Any, ...], dict[str, Any]] = {}
                        if need_post_lookup:
                            applied_tuples: list[tuple[Any, ...]] = []
                            for r_idx, mr in enumerate(mapped_recs):
                                act_r = row_actions[r_idx] if row_actions is not None else str(eff_mode)
                                if act_r == "DELETE" or eff_mode == WriteMode.DELETE:
                                    continue
                                kt_raw = tuple(mr.get(k) for k in bkeys)
                                if all(v is not None and str(v).strip() != "" for v in kt_raw):
                                    applied_tuples.append(kt_raw)
                            if applied_tuples:
                                post_db_map = fetch_rows_by_business_keys(
                                    conn,
                                    str(tm["table_name"]),
                                    bkey_specs,
                                    applied_tuples,
                                    select_cols=master_lookup_cols,
                                    active_only=True,
                                )

                        for r_idx, mr in enumerate(mapped_recs):
                            act_r = row_actions[r_idx] if row_actions is not None else "UPSERT"
                            parent_action_by_idx[r_idx] = act_r
                            merged_ctx = dict(mr)
                            outcome = "APPLIED"
                            if bkey_specs:
                                try:
                                    c_kt = normalize_canonical_key_tuple(mr, bkey_specs)
                                except (ValueError, InvalidOperation):
                                    c_kt = None
                                if c_kt is not None:
                                    if c_kt in step_outcomes.skipped_stale_keys:
                                        outcome = "SKIPPED_STALE"
                                    elif c_kt in step_outcomes.deleted_keys or act_r == "DELETE":
                                        outcome = "DELETED"
                                        if c_kt in pre_del_db_map:
                                            merged_ctx.update(pre_del_db_map[c_kt])
                                    elif act_r == "UPDATE" and c_kt not in step_outcomes.applied_keys:
                                        outcome = "NOT_FOUND"
                                    else:
                                        if c_kt in post_db_map:
                                            merged_ctx.update(post_db_map[c_kt])
                            elif act_r == "DELETE":
                                outcome = "DELETED"
                            parent_ctx_by_idx[r_idx] = merged_ctx
                            parent_outcome_by_idx[r_idx] = outcome
                else:
                    # Target con (Detail): bơm $parent.__ID / $parent.<COL> từ bước Master trong cùng transaction
                    child_raws: list[dict[str, Any]] = []
                    child_p_ctxs: list[dict[str, Any]] = []
                    child_inhs: list[dict[str, Any]] = []
                    child_p_evs: list[Any] = []
                    parent_key_tuples: list[tuple[Any, ...]] = []
                    seen_pk: set[tuple[Any, ...]] = set()
                    parent_delete_only_tuples: list[tuple[Any, ...]] = []
                    seen_del_pk: set[tuple[Any, ...]] = set()
                    stale_children_skipped = 0
                    is_replace_mode = tm["write_action_default"] == WriteAction.REPLACE_BY_PARENT_KEY.value

                    for p_idx, p_raw in enumerate(root_raw_records):
                        p_outcome = parent_outcome_by_idx.get(p_idx, "APPLIED")
                        p_ctx = parent_ctx_by_idx.get(p_idx, {})
                        p_act = parent_action_by_idx.get(p_idx, "UPSERT")
                        if p_outcome == "SKIPPED_STALE":
                            stale_children_skipped += len(_extract_records_flex(p_raw, str(tm["records_path"])))
                            continue
                        if p_outcome == "NOT_FOUND":
                            continue

                        inh_vals, fk_tuple = _resolve_parent_fk_for_child(
                            tm,
                            parent_ctx=p_ctx,
                            parent_raw=p_raw,
                        )
                        if p_outcome == "DELETED":
                            if fk_tuple is not None and fk_tuple not in seen_del_pk:
                                seen_del_pk.add(fk_tuple)
                                parent_delete_only_tuples.append(fk_tuple)
                            continue

                        # Partial UPDATE: nếu payload UPDATE không gửi key mảng con -> giữ nguyên dòng con
                        if is_replace_mode and p_act == "UPDATE" and not is_json_path_present(p_raw, str(tm["records_path"])):
                            continue

                        if is_replace_mode and fk_tuple is not None and fk_tuple not in seen_pk:
                            seen_pk.add(fk_tuple)
                            parent_key_tuples.append(fk_tuple)

                        p_ev = extract_json_path(p_raw, api_ev_col) if api_ev_col else None
                        children = _extract_records_flex(p_raw, str(tm["records_path"]))
                        for ch in children:
                            child_raws.append(ch)
                            child_p_ctxs.append(dict(p_ctx))
                            child_inhs.append(dict(inh_vals))
                            child_p_evs.append(p_ev)

                    eff_mode, row_actions = _resolve_target_mode_and_actions(
                        tm,
                        action_cfg=action_cfg,
                        http_method=http_method,
                        raw_records=child_raws,
                    )
                    eval_res = evaluate_target_mapping(
                        child_raws,
                        tm["field_mapping"],
                        conn=conn,
                        parent_contexts=child_p_ctxs,
                        inherited_extras=child_inhs,
                        system_context=sys_ctx,
                    )
                    if eval_res.errors:
                        raise ServiceError(
                            ErrorCode.INGEST_API_VALIDATION_FAILED,
                            f"Lỗi đánh giá công thức ánh xạ trên '{tm['target_name']}': {eval_res.errors[0]}",
                            details={"mapping_errors": eval_res.errors[:50]},
                        )

                    mapped_recs = _apply_hooks_if_configured(
                        eval_res.records,
                        eval_res.row_present_cols,
                        hook_codes=[step_hook],
                        api_code=api_code,
                        step_order=int(tm["step_order"]),
                        target_name=str(tm["target_name"]),
                        http_method=http_method,
                        raw_records=child_raws,
                        parent_contexts=child_p_ctxs,
                    )
                    ev_list = _extract_event_versions(
                        child_raws,
                        mapped_recs,
                        ev_source=tm["ev_source"],
                        inherited_evs=child_p_evs,
                    )
                    df = _build_selected_df(
                        tm,
                        mapped_recs,
                        db_identity_cols=eval_res.db_identity_cols,
                        col_write_on=eval_res.col_write_on,
                    )
                    col_write_on_str = {k: v.value for k, v in eval_res.col_write_on.items()}
                    writer_row_actions = row_actions if eff_mode == WriteMode.ACTION_DRIVEN else None

                    summary = _write_dataframe_on_conn(
                        conn,
                        str(tm["table_name"]),
                        tm["col_specs"],
                        df,
                        batch_id=bid,
                        write_mode=eff_mode,
                        business_keys=bkeys,
                        dedup_policy=tm["dedup_policy"],
                        ingested_at=now,
                        chunk_size=500,
                        parent_keys=pkeys,
                        parent_key_tuples=parent_key_tuples,
                        parent_delete_only_tuples=parent_delete_only_tuples,
                        row_actions=writer_row_actions,
                        event_versions=ev_list,
                        delete_policy=tm["delete_policy"],
                        row_present_cols=eval_res.row_present_cols if mapped_recs else None,
                        col_write_on=col_write_on_str,
                        strict_insert_conflict=True,
                        _key_outcomes=step_outcomes,
                    )

                    # Cascade DELETE cho Detail không dùng REPLACE_BY_PARENT_KEY (vd UPSERT / ACTION_DRIVEN có parent_key_cols)
                    if eff_mode != WriteMode.REPLACE_BY_PARENT_KEY and parent_delete_only_tuples and pkey_specs:
                        extra_del = delete_rows_by_parent_keys(
                            conn,
                            str(tm["table_name"]),
                            pkey_specs,
                            parent_delete_only_tuples,
                            batch_id=bid,
                            delete_policy=tm["delete_policy"],
                            deleted_at=now,
                            chunk_size=500,
                        )
                        summary = summary.model_copy(update={"deleted_rows": int(summary.deleted_rows) + extra_del})
                    if stale_children_skipped > 0:
                        summary = summary.model_copy(
                            update={
                                "total_rows": int(summary.total_rows) + stale_children_skipped,
                                "skipped_stale": int(summary.skipped_stale) + stale_children_skipped,
                            }
                        )

                per_target_summaries.append((tm, bid, summary))
                total_received += int(summary.total_rows)
                total_inserted += int(summary.inserted_rows)
                total_updated += int(summary.updated_rows)
                total_deleted += int(summary.deleted_rows)
                total_skipped_stale += int(summary.skipped_stale)
    except Exception as exc:
        fin = utc_now_naive()
        err_code_str = (
            exc.code.value
            if isinstance(exc, ServiceError) and isinstance(exc.code, ErrorCode)
            else (str(exc.code) if isinstance(exc, ServiceError) else "WRITE_FAILED")
        )
        with eng.begin() as conn:
            for bid in batch_ids:
                conn.execute(
                    update(recon_ingest_batch)
                    .where(recon_ingest_batch.c.ID == bid)
                    .values(
                        STATUS="FAILED",
                        ERROR_CODE=err_code_str[:64],
                        ERROR_MESSAGE=str(exc)[:1000],
                        FINISHED_AT=fin,
                    )
                )
        raise

    fin = utc_now_naive()
    target_summaries: list[dict[str, Any]] = []
    with eng.begin() as conn:
        for tm, bid, summ in per_target_summaries:
            conn.execute(
                update(recon_ingest_batch)
                .where(recon_ingest_batch.c.ID == bid)
                .values(
                    STATUS="DONE",
                    TOTAL_ROWS=summ.total_rows,
                    INSERTED_ROWS=summ.inserted_rows,
                    UPDATED_ROWS=summ.updated_rows,
                    DELETED_ROWS=summ.deleted_rows,
                    REJECTED_ROWS=summ.rejected_rows,
                    FINISHED_AT=fin,
                )
            )
            delta = int(summ.inserted_rows) - int(summ.deleted_rows)
            next_cnt_expr = func.coalesce(recon_dataset.c.ROW_COUNT_CACHED, 0) + delta
            conn.execute(
                update(recon_dataset)
                .where(recon_dataset.c.ID == int(tm["dataset_id"]))
                .values(
                    ROW_COUNT_CACHED=case((next_cnt_expr < 0, 0), else_=next_cnt_expr),
                    LAST_INGESTED_AT=fin,
                )
            )
            target_summaries.append(
                {
                    "step_order": int(tm["step_order"]),
                    "target_name": str(tm["target_name"]),
                    "dataset_code": str(tm["dataset_code"]),
                    "table_name": str(tm["table_name"]),
                    "batch_id": bid,
                    "received": summ.total_rows,
                    "inserted": summ.inserted_rows,
                    "updated": summ.updated_rows,
                    "deleted": summ.deleted_rows,
                    "skipped_stale": summ.skipped_stale,
                }
            )

    master_rows_out = [
        dict(parent_ctx_by_idx[i]) for i in sorted(parent_ctx_by_idx.keys())[:50]
    ]
    summary_payload = {
        "received": total_received,
        "inserted": total_inserted,
        "updated": total_updated,
        "deleted": total_deleted,
        "skipped_stale": total_skipped_stale,
        "targets": target_summaries,
        "master_rows": master_rows_out,
        "primary_dataset_id": int(target_metas[0]["dataset_id"]),
    }
    return batch_ids[0] if batch_ids else None, summary_payload


def _run_post_actions_after_commit(
    eng: Engine,
    api_row: Mapping[Any, Any],
    *,
    log_id: int,
    batch_id: int | None,
    summary: Mapping[str, Any],
    actor: str,
) -> None:
    """Thực thi Post-Action sau khi giao dịch ghi chính đã commit xong (DB-002)."""
    raw_pa = _json_loads_opt(api_row.get("POST_ACTION_CONFIG_JSON"))
    pa = PostActionConfig.model_validate(raw_pa) if isinstance(raw_pa, Mapping) else PostActionConfig()
    if pa.post_write_hook_code:
        try:
            run_inbound_hook(
                pa.post_write_hook_code,
                InboundHookContext(
                    api_code=str(api_row["CODE"]),
                    step_order=0,
                    target_name="POST_WRITE",
                    http_method="POST",
                    records=[dict(summary)],
                    raw_records=(),
                    extra={"log_id": int(log_id), "batch_id": batch_id, "actor": actor},
                ),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "inbound_api_post_write_hook_failed",
                api_code=api_row["CODE"],
                hook_code=pa.post_write_hook_code,
                error=str(exc),
            )
    if pa.emit_outbound_event:
        try:
            emit_outbound_event(
                pa.event_type or "INBOUND_API_APPLIED",
                f"inbound_api:{api_row['CODE']}:{log_id}",
                {
                    "api_id": int(api_row["ID"]),
                    "api_code": str(api_row["CODE"]),
                    "log_id": int(log_id),
                    "batch_id": batch_id,
                    "received": int(summary.get("received", 0)),
                    "inserted": int(summary.get("inserted", 0)),
                    "updated": int(summary.get("updated", 0)),
                    "deleted": int(summary.get("deleted", 0)),
                    "skipped_stale": int(summary.get("skipped_stale", 0)),
                    "targets": summary.get("targets", []),
                },
                dataset_id=int(summary["primary_dataset_id"]) if summary.get("primary_dataset_id") else None,
                actor=actor,
                engine=eng,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("inbound_api_emit_event_failed", api_code=api_row["CODE"], error=str(exc))


def _load_api_and_enabled_targets(
    conn: Connection,
    *,
    api_code: str | None = None,
    api_id: int | None = None,
) -> tuple[Mapping[Any, Any] | None, list[Mapping[Any, Any]]]:
    stmt = select(recon_inbound_api)
    if api_code is not None:
        stmt = stmt.where(recon_inbound_api.c.CODE == api_code.strip().upper())
    elif api_id is not None:
        stmt = stmt.where(recon_inbound_api.c.ID == int(api_id))
    else:
        return None, []
    api_row = conn.execute(stmt).mappings().first()
    if api_row is None:
        return None, []
    trows = (
        conn.execute(
            select(recon_inbound_api_target)
            .where(
                recon_inbound_api_target.c.API_ID == int(api_row["ID"]),
                recon_inbound_api_target.c.IS_ENABLED == "Y",
            )
            .order_by(recon_inbound_api_target.c.STEP_ORDER.asc())
        )
        .mappings()
        .all()
    )
    return api_row, list(trows)


def _build_response_context(
    *,
    api_code: str,
    http_method: str,
    result_dict: Mapping[str, Any],
    request_payload: Any = None,
    master_rows: list[dict[str, Any]] | None = None,
    targets: list[dict[str, Any]] | None = None,
    error_info: Mapping[str, Any] | None = None,
    idempotency_key: str | None = None,
    duration_ms: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    eff_now = now if now is not None else utc_now_naive()
    vn_dt = eff_now.replace(tzinfo=UTC).astimezone(timezone(timedelta(hours=7)))
    res_map = dict(result_dict)
    res_map.setdefault("api_code", api_code)
    res_map.setdefault("http_method", http_method)
    return {
        "$result": res_map,
        "$master": list(master_rows or []),
        "$targets": list(targets if targets is not None else res_map.get("targets") or []),
        "$request": request_payload if isinstance(request_payload, (dict, list)) else {},
        "$error": dict(error_info or {}),
        "$system": {
            "now_vn": vn_dt.isoformat(),
            "now_utc": eff_now.replace(tzinfo=UTC).isoformat(),
            "today_vn": vn_dt.strftime("%Y-%m-%d"),
            "api_code": api_code,
            "http_method": http_method,
            "idempotency_key": idempotency_key or "",
            "duration_ms": duration_ms if duration_ms is not None else 0,
        },
    }


def _resolve_custom_http_status(
    api_row: Mapping[Any, Any],
    *,
    http_method: str,
    outcome: str,
    default_status: int,
) -> int:
    raw_post = api_row.get("POST_ACTION_CONFIG_JSON")
    post_cfg = _json_loads_opt(raw_post) if isinstance(raw_post, str) else raw_post
    if not isinstance(post_cfg, Mapping) or not post_cfg.get("response_templates"):
        return default_status
    try:
        _, spec = resolve_response_template(post_cfg, http_method=http_method, outcome=outcome)
    except Exception as exc:  # noqa: BLE001
        logger.warning("inbound_response_template_invalid", api_code=api_row.get("CODE"), error=str(exc))
        return default_status
    if spec is not None and spec.http_status is not None:
        return int(spec.http_status)
    return default_status


def _apply_custom_response(
    api_row: Mapping[Any, Any],
    *,
    http_method: str,
    outcome: str,
    default_status: int,
    default_body: Any,
    request_payload: Any = None,
    master_rows: list[dict[str, Any]] | None = None,
    targets: list[dict[str, Any]] | None = None,
    error_info: Mapping[str, Any] | None = None,
    idempotency_key: str | None = None,
    duration_ms: int | None = None,
    now: datetime | None = None,
) -> tuple[int, Any, dict[str, str], str | None]:
    raw_post = api_row.get("POST_ACTION_CONFIG_JSON")
    post_cfg = _json_loads_opt(raw_post) if isinstance(raw_post, str) else raw_post
    if not isinstance(post_cfg, Mapping) or not post_cfg.get("response_templates"):
        return default_status, default_body, {}, None
    ctx = _build_response_context(
        api_code=str(api_row.get("CODE") or ""),
        http_method=http_method,
        result_dict=default_body if isinstance(default_body, Mapping) else {"ok": default_status < 400},
        request_payload=request_payload,
        master_rows=master_rows,
        targets=targets,
        error_info=error_info,
        idempotency_key=idempotency_key,
        duration_ms=duration_ms,
        now=now,
    )
    try:
        return render_inbound_response(
            post_cfg,
            http_method=http_method,
            outcome=outcome,
            default_status=default_status,
            default_body=default_body,
            context=ctx,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("inbound_response_render_failed", api_code=api_row.get("CODE"), outcome=outcome, error=str(exc))
        return default_status, default_body, {}, None


def _format_idempotent_response(
    existing_log: Mapping[Any, Any],
    api_code: str,
    *,
    api_row: Mapping[Any, Any] | None = None,
) -> tuple[int, Any, dict[str, str]]:
    status = str(existing_log["STATUS"])
    http_status = int(existing_log["HTTP_STATUS"] or (202 if status == "ACCEPTED" else 200))
    target_summary = _json_loads_opt(existing_log.get("TARGET_SUMMARY_JSON")) or []
    resp: dict[str, Any] = {
        "ok": status in ("ACCEPTED", "PROCESSING", "VALIDATED", "APPLIED"),
        "duplicate": True,
        "log_id": int(existing_log["ID"]),
        "api_code": api_code,
        "status": status,
        "execution_mode": str(existing_log["EXECUTION_MODE"]),
        "batch_id": int(existing_log["BATCH_ID"]) if existing_log["BATCH_ID"] is not None else None,
        "received": int(existing_log["ROWS_RECEIVED"] or 0),
        "inserted": int(existing_log["ROWS_INSERTED"] or 0),
        "updated": int(existing_log["ROWS_UPDATED"] or 0),
        "deleted": int(existing_log["ROWS_DELETED"] or 0),
        "skipped_stale": int(existing_log["ROWS_SKIPPED_STALE"] or 0),
        "targets": target_summary,
    }
    err_info: dict[str, Any] = {}
    if existing_log["VALIDATION_ERRORS_JSON"]:
        val_errs = _json_loads_opt(existing_log["VALIDATION_ERRORS_JSON"]) or []
        resp["code"] = ErrorCode.INGEST_API_VALIDATION_FAILED.value
        resp["errors"] = val_errs
        err_info = {
            "code": ErrorCode.INGEST_API_VALIDATION_FAILED.value,
            "message": str(existing_log.get("ERROR_MESSAGE") or ""),
            "errors": val_errs,
        }
    elif existing_log["ERROR_CODE"]:
        resp["code"] = str(existing_log["ERROR_CODE"])
        resp["message"] = str(existing_log["ERROR_MESSAGE"] or "")
        err_info = {"code": resp["code"], "message": resp["message"], "errors": []}

    default_status = 200 if http_status in (200, 201, 202) else http_status
    if api_row is not None:
        req_obj = _json_loads_opt(existing_log.get("PAYLOAD_TEXT")) if existing_log.get("PAYLOAD_TEXT") else None
        st, body, hdrs, matched = _apply_custom_response(
            api_row,
            http_method=str(existing_log.get("HTTP_METHOD") or "POST"),
            outcome="DUPLICATE",
            default_status=default_status,
            default_body=resp,
            request_payload=req_obj,
            targets=target_summary,
            error_info=err_info,
            idempotency_key=str(existing_log.get("IDEMPOTENCY_KEY") or ""),
            duration_ms=int(existing_log["DURATION_MS"]) if existing_log.get("DURATION_MS") is not None else 0,
        )
        if matched is not None:
            return st, body, hdrs
    return default_status, resp, {}


def _insert_inbound_log_or_duplicate(
    eng: Engine,
    *,
    api_id: int,
    api_code: str,
    idemp_key: str,
    values: dict[str, Any],
    api_row: Mapping[Any, Any] | None = None,
) -> tuple[int | None, tuple[int, Any, dict[str, str]] | None]:
    """Chèn bản ghi log mới hoặc trả về phản hồi idempotent nếu có tranh chấp khóa trùng đồng thời."""
    try:
        with eng.begin() as conn:
            lres = conn.execute(recon_inbound_api_log.insert().values(**values))
            return pk_from_insert(lres), None
    except IntegrityError:
        with eng.connect() as conn:
            dup_log = (
                conn.execute(
                    select(recon_inbound_api_log).where(
                        recon_inbound_api_log.c.API_ID == api_id,
                        recon_inbound_api_log.c.IDEMPOTENCY_KEY == idemp_key,
                    )
                )
                .mappings()
                .first()
            )
        if dup_log is not None:
            return None, _format_idempotent_response(dup_log, api_code, api_row=api_row)
        raise


def ingest_inbound_api_request(
    eng: Engine,
    api_code: str,
    http_method: str,
    raw_body: bytes,
    headers: Mapping[str, str],
    *,
    client_ip: str | None = None,
    now: datetime | None = None,
    now_ts: int | None = None,
) -> tuple[int, Any]:
    """Điểm tiếp nhận runtime cho `/api/v1/ingest/{api_code}` (trả `(status, body)` tương thích ngược)."""
    st, body, _hdrs = ingest_inbound_api_request_with_headers(
        eng,
        api_code,
        http_method,
        raw_body,
        headers,
        client_ip=client_ip,
        now=now,
        now_ts=now_ts,
    )
    return st, body


def ingest_inbound_api_request_with_headers(
    eng: Engine,
    api_code: str,
    http_method: str,
    raw_body: bytes,
    headers: Mapping[str, str],
    *,
    client_ip: str | None = None,
    now: datetime | None = None,
    now_ts: int | None = None,
) -> tuple[int, Any, dict[str, str]]:
    """Điểm tiếp nhận runtime cho `/api/v1/ingest/{api_code}` (SYNC & ASYNC, trả kèm custom response headers)."""
    t0 = time.monotonic()
    eff_now = now if now is not None else utc_now_naive()
    method_up = http_method.strip().upper()
    code_up = api_code.strip().upper()

    with eng.connect() as conn:
        api_row, target_rows = _load_api_and_enabled_targets(conn, api_code=code_up)

    if api_row is None:
        return (
            404,
            {
                "ok": False,
                "code": ErrorCode.INGEST_API_NOT_FOUND.value,
                "message": f"Không tìm thấy Inbound Data API '{code_up}'.",
            },
            {},
        )
    if str(api_row["IS_ACTIVE"]).upper() != "Y":
        return (
            403,
            {
                "ok": False,
                "code": ErrorCode.INGEST_API_INACTIVE.value,
                "message": f"Inbound Data API '{code_up}' đang tạm ngưng hoạt động.",
            },
            {},
        )

    allowed_methods = {m.strip().upper() for m in str(api_row["ALLOWED_METHODS"] or "POST").split(",") if m.strip()}
    if method_up not in allowed_methods:
        return (
            405,
            {
                "ok": False,
                "code": ErrorCode.INGEST_API_METHOD_NOT_ALLOWED.value,
                "message": f"Phương thức HTTP {method_up} không được bật cho API '{code_up}'.",
            },
            {},
        )

    auth_ok, auth_err = verify_inbound_api_auth(api_row, raw_body, headers, now_ts=now_ts)
    if not auth_ok:
        return (
            401,
            {
                "ok": False,
                "code": ErrorCode.INGEST_API_AUTH_INVALID.value,
                "message": auth_err or "Xác thực yêu cầu thất bại.",
            },
            {},
        )

    max_bytes = int(api_row["MAX_PAYLOAD_BYTES"] or 5242880)
    if len(raw_body) > max_bytes:
        return (
            413,
            {
                "ok": False,
                "code": ErrorCode.INGEST_API_PAYLOAD_TOO_LARGE.value,
                "message": f"Kích thước payload vượt quá giới hạn tối đa ({max_bytes} bytes).",
            },
            {},
        )

    api_id = int(api_row["ID"])
    exec_mode = str(api_row["EXECUTION_MODE"] or ExecutionMode.SYNC.value).upper()
    payload_sha = hashlib.sha256(raw_body).hexdigest()

    raw_idemp = (
        _get_header_ci(headers, "Idempotency-Key")
        or _get_header_ci(headers, "X-Idempotency-Key")
        or payload_sha[:32]
    ).strip()
    idemp_key = raw_idemp[:128] if raw_idemp else payload_sha[:32]

    # Pre-check idempotency trước khi ghi file overflow > 256 KB
    with eng.connect() as conn:
        existing_log = (
            conn.execute(
                select(recon_inbound_api_log).where(
                    recon_inbound_api_log.c.API_ID == api_id,
                    recon_inbound_api_log.c.IDEMPOTENCY_KEY == idemp_key,
                )
            )
            .mappings()
            .first()
        )
    if existing_log is not None:
        return _format_idempotent_response(existing_log, code_up, api_row=api_row)

    # Parse JSON an toàn (Decimal-safe) TRƯỚC khi tràn file > 256 KB (tránh rò file mồ côi khi JSON hỏng)
    try:
        payload_obj = parse_json_safe(raw_body)
    except ValueError as exc:
        err_item = PayloadValidationError(
            path="$",
            row_index=0,
            field="$",
            rule_code="INVALID_JSON",
            message=f"Payload JSON không hợp lệ: {exc}",
        )
        default_bad_json = {
            "ok": False,
            "code": ErrorCode.INGEST_API_VALIDATION_FAILED.value,
            "message": "Payload JSON không hợp lệ.",
            "errors": [err_item.model_dump()],
        }
        st_j, body_j, hdrs_j, _ = _apply_custom_response(
            api_row,
            http_method=method_up,
            outcome="VALIDATION_FAILED",
            default_status=422,
            default_body=default_bad_json,
            error_info={
                "code": ErrorCode.INGEST_API_VALIDATION_FAILED.value,
                "message": "Payload JSON không hợp lệ.",
                "errors": [err_item.model_dump()],
            },
            idempotency_key=idemp_key,
            duration_ms=int((time.monotonic() - t0) * 1000),
            now=eff_now,
        )
        return st_j, body_j, hdrs_j

    payload_text, storage_path, payload_sha, payload_bytes = _persist_payload(raw_body)
    redacted_headers = _json_dumps(redact_webhook_headers(headers))
    val_rules_raw = _json_loads_opt(api_row.get("VALIDATION_RULES_JSON"))
    should_validate_now = (exec_mode == ExecutionMode.SYNC.value) or (
        str(api_row.get("ASYNC_VALIDATE_ON_INGEST") or "Y").upper() == "Y"
    )
    base_log_values: dict[str, Any] = {
        "API_ID": api_id,
        "IDEMPOTENCY_KEY": idemp_key,
        "HTTP_METHOD": method_up,
        "EXECUTION_MODE": exec_mode,
        "CLIENT_IP": (client_ip or "")[:64] or None,
        "HEADERS_REDACTED_JSON": redacted_headers,
        "PAYLOAD_SHA256": payload_sha,
        "PAYLOAD_BYTES": payload_bytes,
        "PAYLOAD_TEXT": payload_text,
        "STORAGE_PATH": storage_path,
        "RECEIVED_AT": eff_now,
        "CREATED_BY": "inbound_api",
    }

    if should_validate_now and val_rules_raw:
        action_cfg_val = _parse_action_cfg(api_row)
        with eng.connect() as conn:
            val_errors = validate_payload(
                payload_obj,
                val_rules_raw,
                conn=conn,
                action_config=action_cfg_val,
                http_method=method_up,
            )
        if val_errors:
            err_dicts = [e.model_dump() for e in val_errors]
            dur_ms = int((time.monotonic() - t0) * 1000)
            default_val_body: dict[str, Any] = {
                "ok": False,
                "code": ErrorCode.INGEST_API_VALIDATION_FAILED.value,
                "message": f"Dữ liệu không hợp lệ ({len(err_dicts)} lỗi).",
                "errors": err_dicts,
            }
            st_v_pre = _resolve_custom_http_status(
                api_row,
                http_method=method_up,
                outcome="VALIDATION_FAILED",
                default_status=422,
            )
            log_id, dup_resp = _insert_inbound_log_or_duplicate(
                eng,
                api_id=api_id,
                api_code=code_up,
                idemp_key=idemp_key,
                api_row=api_row,
                values={
                    **base_log_values,
                    "STATUS": InboundLogStatus.VALIDATION_FAILED.value,
                    "HTTP_STATUS": st_v_pre,
                    "VALIDATION_ERRORS_JSON": _json_dumps(err_dicts),
                    "ERROR_CODE": ErrorCode.INGEST_API_VALIDATION_FAILED.value,
                    "ERROR_MESSAGE": f"Có {len(err_dicts)} lỗi kiểm tra hợp lệ dữ liệu.",
                    "DURATION_MS": dur_ms,
                    "PROCESSED_AT": eff_now,
                },
            )
            if dup_resp is not None:
                return dup_resp
            default_val_body["log_id"] = log_id
            st_v, body_v, hdrs_v, _ = _apply_custom_response(
                api_row,
                http_method=method_up,
                outcome="VALIDATION_FAILED",
                default_status=422,
                default_body=default_val_body,
                request_payload=payload_obj,
                error_info={
                    "code": ErrorCode.INGEST_API_VALIDATION_FAILED.value,
                    "message": default_val_body["message"],
                    "errors": err_dicts,
                },
                idempotency_key=idemp_key,
                duration_ms=dur_ms,
                now=eff_now,
            )
            return st_v, body_v, hdrs_v

    # ASYNC mode -> lưu hàng đợi ACCEPTED và trả 202 (hoặc mẫu ASYNC_ACCEPTED tùy biến) ngay
    if exec_mode == ExecutionMode.ASYNC.value:
        default_async_pre = {
            "ok": True,
            "duplicate": False,
            "api_code": code_up,
            "status": InboundLogStatus.ACCEPTED.value,
            "execution_mode": ExecutionMode.ASYNC.value,
        }
        st_a_pre = _resolve_custom_http_status(
            api_row,
            http_method=method_up,
            outcome="ASYNC_ACCEPTED",
            default_status=202,
        )
        log_id, dup_resp = _insert_inbound_log_or_duplicate(
            eng,
            api_id=api_id,
            api_code=code_up,
            idemp_key=idemp_key,
            api_row=api_row,
            values={
                **base_log_values,
                "STATUS": InboundLogStatus.ACCEPTED.value,
                "HTTP_STATUS": st_a_pre,
            },
        )
        if dup_resp is not None:
            return dup_resp
        default_async_body = {**default_async_pre, "log_id": log_id}
        st_a, body_a, hdrs_a, _ = _apply_custom_response(
            api_row,
            http_method=method_up,
            outcome="ASYNC_ACCEPTED",
            default_status=202,
            default_body=default_async_body,
            request_payload=payload_obj,
            idempotency_key=idemp_key,
            duration_ms=int((time.monotonic() - t0) * 1000),
            now=eff_now,
        )
        return st_a, body_a, hdrs_a

    # SYNC mode -> chèn log PROCESSING trước để khóa Idempotency-Key, rồi thực thi ghi nguyên tử
    log_id, dup_resp = _insert_inbound_log_or_duplicate(
        eng,
        api_id=api_id,
        api_code=code_up,
        idemp_key=idemp_key,
        api_row=api_row,
        values={
            **base_log_values,
            "STATUS": InboundLogStatus.PROCESSING.value,
        },
    )
    if dup_resp is not None:
        return dup_resp
    assert log_id is not None

    try:
        batch_id, summary = _execute_targets_atomic(
            eng,
            api_row,
            target_rows,
            payload_obj,
            http_method=method_up,
            actor=f"api:{code_up}",
            source_ref=f"/api/v1/ingest/{code_up}#{log_id}",
            now=eff_now,
            idempotency_key=idemp_key,
        )
    except (ValueError, ServiceError) as exc:
        dur_ms = int((time.monotonic() - t0) * 1000)
        err_code = (
            exc.code.value
            if isinstance(exc, ServiceError) and isinstance(exc.code, ErrorCode)
            else (str(exc.code) if isinstance(exc, ServiceError) else ErrorCode.INGEST_API_VALIDATION_FAILED.value)
        )
        err_msg = exc.message if isinstance(exc, ServiceError) else str(exc)
        http_status_err = 409 if err_code == ErrorCode.INGEST_API_CONFLICT.value else 422
        err_outcome = "CONFLICT" if http_status_err == 409 else "VALIDATION_FAILED"
        default_err_body = {
            "ok": False,
            "code": err_code,
            "message": err_msg,
            "log_id": log_id,
        }
        st_e, body_e, hdrs_e, _ = _apply_custom_response(
            api_row,
            http_method=method_up,
            outcome=err_outcome,
            default_status=http_status_err,
            default_body=default_err_body,
            request_payload=payload_obj,
            error_info={"code": err_code, "message": err_msg, "errors": []},
            idempotency_key=idemp_key,
            duration_ms=dur_ms,
            now=eff_now,
        )
        with eng.begin() as conn:
            conn.execute(
                update(recon_inbound_api_log)
                .where(recon_inbound_api_log.c.ID == log_id)
                .values(
                    STATUS=InboundLogStatus.FAILED.value,
                    HTTP_STATUS=st_e,
                    ERROR_CODE=err_code[:64],
                    ERROR_MESSAGE=err_msg[:1000],
                    DURATION_MS=dur_ms,
                    PROCESSED_AT=utc_now_naive(),
                )
            )
        return st_e, body_e, hdrs_e
    except Exception as exc:  # noqa: BLE001
        dur_ms = int((time.monotonic() - t0) * 1000)
        logger.exception("inbound_api_sync_failed", api_code=code_up, log_id=log_id, error=str(exc))
        with eng.begin() as conn:
            conn.execute(
                update(recon_inbound_api_log)
                .where(recon_inbound_api_log.c.ID == log_id)
                .values(
                    STATUS=InboundLogStatus.FAILED.value,
                    HTTP_STATUS=500,
                    ERROR_CODE=ErrorCode.INTERNAL_ERROR.value,
                    ERROR_MESSAGE=str(exc)[:1000],
                    DURATION_MS=dur_ms,
                    PROCESSED_AT=utc_now_naive(),
                )
            )
        return (
            500,
            {
                "ok": False,
                "code": ErrorCode.INTERNAL_ERROR.value,
                "message": "Lỗi hệ thống khi thực thi ghi dữ liệu Inbound API.",
                "log_id": log_id,
            },
            {},
        )

    dur_ms = int((time.monotonic() - t0) * 1000)
    default_ok_body: dict[str, Any] = {
        "ok": True,
        "duplicate": False,
        "log_id": log_id,
        "api_code": code_up,
        "batch_id": batch_id,
        "status": InboundLogStatus.APPLIED.value,
        "execution_mode": ExecutionMode.SYNC.value,
        "received": int(summary["received"]),
        "inserted": int(summary["inserted"]),
        "updated": int(summary["updated"]),
        "deleted": int(summary["deleted"]),
        "skipped_stale": int(summary["skipped_stale"]),
        "targets": summary["targets"],
    }
    st_ok, body_ok, hdrs_ok, _ = _apply_custom_response(
        api_row,
        http_method=method_up,
        outcome="SUCCESS",
        default_status=200,
        default_body=default_ok_body,
        request_payload=payload_obj,
        master_rows=list(summary.get("master_rows") or []),
        targets=list(summary.get("targets") or []),
        idempotency_key=idemp_key,
        duration_ms=dur_ms,
        now=eff_now,
    )
    with eng.begin() as conn:
        conn.execute(
            update(recon_inbound_api_log)
            .where(recon_inbound_api_log.c.ID == log_id)
            .values(
                STATUS=InboundLogStatus.APPLIED.value,
                HTTP_STATUS=st_ok,
                BATCH_ID=batch_id,
                ROWS_RECEIVED=int(summary["received"]),
                ROWS_INSERTED=int(summary["inserted"]),
                ROWS_UPDATED=int(summary["updated"]),
                ROWS_DELETED=int(summary["deleted"]),
                ROWS_SKIPPED_STALE=int(summary["skipped_stale"]),
                TARGET_SUMMARY_JSON=_json_dumps(summary["targets"]),
                DURATION_MS=dur_ms,
                PROCESSED_AT=utc_now_naive(),
            )
        )

    # DB-002: Chạy Post-Action / Outbound Event sau khi giao dịch ghi chính đã commit
    _run_post_actions_after_commit(
        eng,
        api_row,
        log_id=log_id,
        batch_id=batch_id,
        summary=summary,
        actor=f"api:{code_up}",
    )

    return st_ok, body_ok, hdrs_ok


# ---------------------------------------------------------------------------
# Async Worker Processor (gọi bởi RelayWorker)
# ---------------------------------------------------------------------------


def process_inbound_api_log(
    eng: Engine,
    log_id: int,
    *,
    worker_id: str = "relay-worker",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Xử lý 1 bản ghi hàng đợi ASYNC `RECON_INBOUND_API_LOG` đã được Worker claim."""
    t0 = time.monotonic()
    eff_now = now if now is not None else utc_now_naive()

    with eng.connect() as conn:
        log_row = (
            conn.execute(select(recon_inbound_api_log).where(recon_inbound_api_log.c.ID == int(log_id)))
            .mappings()
            .first()
        )
        if log_row is None:
            return {"log_id": int(log_id), "status": "MISSING"}
        api_row, target_rows = _load_api_and_enabled_targets(conn, api_id=int(log_row["API_ID"]))

    if api_row is None:
        with eng.begin() as conn:
            conn.execute(
                update(recon_inbound_api_log)
                .where(recon_inbound_api_log.c.ID == int(log_id))
                .values(
                    STATUS=InboundLogStatus.DLQ.value,
                    ERROR_CODE=ErrorCode.INGEST_API_NOT_FOUND.value,
                    ERROR_MESSAGE="Cấu hình Inbound API không còn tồn tại.",
                    LOCKED_BY=None,
                    LOCKED_AT=None,
                    PROCESSED_AT=eff_now,
                )
            )
        return {"log_id": int(log_id), "status": InboundLogStatus.DLQ.value}

    code_up = str(api_row["CODE"])
    try:
        raw_bytes = _load_stored_payload_bytes(log_row["PAYLOAD_TEXT"], log_row["STORAGE_PATH"])
        payload_obj = parse_json_safe(raw_bytes)
    except Exception as exc:  # noqa: BLE001
        with eng.begin() as conn:
            conn.execute(
                update(recon_inbound_api_log)
                .where(recon_inbound_api_log.c.ID == int(log_id))
                .values(
                    STATUS=InboundLogStatus.VALIDATION_FAILED.value,
                    ERROR_CODE=ErrorCode.INGEST_API_VALIDATION_FAILED.value,
                    ERROR_MESSAGE=str(exc)[:1000],
                    LOCKED_BY=None,
                    LOCKED_AT=None,
                    PROCESSED_AT=eff_now,
                )
            )
        return {"log_id": int(log_id), "status": InboundLogStatus.VALIDATION_FAILED.value}

    # Chạy validate đầy đủ trước khi ghi
    val_rules_raw = _json_loads_opt(api_row.get("VALIDATION_RULES_JSON"))
    if val_rules_raw:
        action_cfg_async = _parse_action_cfg(api_row)
        with eng.connect() as conn:
            val_errors = validate_payload(
                payload_obj,
                val_rules_raw,
                conn=conn,
                action_config=action_cfg_async,
                http_method=str(log_row["HTTP_METHOD"] or "POST"),
            )
        if val_errors:
            err_dicts = [e.model_dump() for e in val_errors]
            dur_ms = int((time.monotonic() - t0) * 1000)
            with eng.begin() as conn:
                conn.execute(
                    update(recon_inbound_api_log)
                    .where(recon_inbound_api_log.c.ID == int(log_id))
                    .values(
                        STATUS=InboundLogStatus.VALIDATION_FAILED.value,
                        HTTP_STATUS=422,
                        VALIDATION_ERRORS_JSON=_json_dumps(err_dicts),
                        ERROR_CODE=ErrorCode.INGEST_API_VALIDATION_FAILED.value,
                        ERROR_MESSAGE=f"Có {len(err_dicts)} lỗi kiểm tra hợp lệ dữ liệu.",
                        LOCKED_BY=None,
                        LOCKED_AT=None,
                        DURATION_MS=dur_ms,
                        PROCESSED_AT=eff_now,
                    )
                )
            emit_outbound_event(
                "INBOUND_API_FAILED",
                f"inbound_api_fail:{code_up}:{log_id}",
                {
                    "api_id": int(api_row["ID"]),
                    "api_code": code_up,
                    "log_id": int(log_id),
                    "status": InboundLogStatus.VALIDATION_FAILED.value,
                    "error_count": len(err_dicts),
                },
                actor=worker_id,
                engine=eng,
            )
            return {"log_id": int(log_id), "status": InboundLogStatus.VALIDATION_FAILED.value}

    try:
        batch_id, summary = _execute_targets_atomic(
            eng,
            api_row,
            target_rows,
            payload_obj,
            http_method=str(log_row["HTTP_METHOD"] or "POST"),
            actor=f"worker:{worker_id}",
            source_ref=f"/api/v1/ingest/{code_up}#{log_id}",
            now=eff_now,
            idempotency_key=str(log_row.get("IDEMPOTENCY_KEY") or "") or None,
        )
    except Exception as exc:  # noqa: BLE001
        dur_ms = int((time.monotonic() - t0) * 1000)
        retry_cnt = int(log_row["RETRY_COUNT"] or 0) + 1
        max_retries = int(api_row["MAX_RETRIES"] or 0)
        if retry_cnt <= max_retries:
            backoff = compute_outbox_backoff_seconds(retry_cnt)
            next_status = InboundLogStatus.ACCEPTED.value
            next_retry = eff_now + timedelta(seconds=backoff)
        else:
            next_status = InboundLogStatus.DLQ.value
            next_retry = None
        with eng.begin() as conn:
            conn.execute(
                update(recon_inbound_api_log)
                .where(recon_inbound_api_log.c.ID == int(log_id))
                .values(
                    STATUS=next_status,
                    RETRY_COUNT=retry_cnt,
                    NEXT_RETRY_AT=next_retry,
                    ERROR_CODE=ErrorCode.INTERNAL_ERROR.value,
                    ERROR_MESSAGE=str(exc)[:1000],
                    LOCKED_BY=None,
                    LOCKED_AT=None,
                    DURATION_MS=dur_ms,
                    PROCESSED_AT=eff_now if next_status == InboundLogStatus.DLQ.value else None,
                )
            )
        if next_status == InboundLogStatus.DLQ.value:
            emit_outbound_event(
                "INBOUND_API_FAILED",
                f"inbound_api_dlq:{code_up}:{log_id}",
                {
                    "api_id": int(api_row["ID"]),
                    "api_code": code_up,
                    "log_id": int(log_id),
                    "status": InboundLogStatus.DLQ.value,
                    "error": str(exc)[:500],
                },
                actor=worker_id,
                engine=eng,
            )
        return {"log_id": int(log_id), "status": next_status, "error": str(exc)}

    dur_ms = int((time.monotonic() - t0) * 1000)
    with eng.begin() as conn:
        conn.execute(
            update(recon_inbound_api_log)
            .where(recon_inbound_api_log.c.ID == int(log_id))
            .values(
                STATUS=InboundLogStatus.APPLIED.value,
                HTTP_STATUS=200,
                BATCH_ID=batch_id,
                ROWS_RECEIVED=int(summary["received"]),
                ROWS_INSERTED=int(summary["inserted"]),
                ROWS_UPDATED=int(summary["updated"]),
                ROWS_DELETED=int(summary["deleted"]),
                ROWS_SKIPPED_STALE=int(summary["skipped_stale"]),
                TARGET_SUMMARY_JSON=_json_dumps(summary["targets"]),
                ERROR_CODE=None,
                ERROR_MESSAGE=None,
                LOCKED_BY=None,
                LOCKED_AT=None,
                NEXT_RETRY_AT=None,
                DURATION_MS=dur_ms,
                PROCESSED_AT=utc_now_naive(),
            )
        )

    _run_post_actions_after_commit(
        eng,
        api_row,
        log_id=int(log_id),
        batch_id=batch_id,
        summary=summary,
        actor=f"worker:{worker_id}",
    )
    return {"log_id": int(log_id), "status": InboundLogStatus.APPLIED.value, "batch_id": batch_id}


# ---------------------------------------------------------------------------
# Dry-Run Simulator (read-only, ZERO commit DB)
# ---------------------------------------------------------------------------


def _simulate_targets_dry_run(
    conn: Connection,
    *,
    api_row: Mapping[Any, Any],
    target_rows: Sequence[Mapping[Any, Any]],
    parsed_payload: Any,
    http_method: str,
) -> dict[str, Any]:
    """Mô phỏng toàn bộ validate + 6 nguồn mapping + lan truyền $parent.__ID + dự báo CRUD/409 (ZERO commit DB)."""
    action_cfg = _parse_action_cfg(api_row)
    post_cfg = _parse_post_action_cfg(api_row)
    val_rules_raw = _json_loads_opt(api_row.get("VALIDATION_RULES_JSON"))
    val_errors = (
        validate_payload(
            parsed_payload,
            val_rules_raw,
            conn=conn,
            action_config=action_cfg,
            http_method=http_method,
        )
        if val_rules_raw
        else []
    )

    ordered_rows = sorted(target_rows, key=lambda r: int(r["STEP_ORDER"]))
    target_metas = [_load_target_meta(conn, api_row, trow) for trow in ordered_rows]
    needed_parent_cols = _collect_referenced_parent_cols(target_metas)
    fallback_root = str(target_metas[0]["records_path"] or "$") if target_metas else "$"
    root_path = (
        str(val_cfg_raw["records_path"])
        if isinstance(val_cfg_raw := val_rules_raw, Mapping) and val_cfg_raw.get("records_path")
        else fallback_root
    )
    api_code = str(api_row.get("CODE") or "PREVIEW")
    now_utc = utc_now_naive()

    previews: list[TargetDryRunPreview] = []
    tot_recv = tot_ins = tot_upd = tot_del = tot_stale = tot_conflict = 0

    root_raw_records: list[dict[str, Any]] = []
    parent_ctx_by_idx: dict[int, dict[str, Any]] = {}
    parent_action_by_idx: dict[int, str] = {}
    parent_outcome_by_idx: dict[int, str] = {}

    for t_idx, tm in enumerate(target_metas):
        col_by_name: dict[str, DatasetColSpec] = tm["col_by_name"]
        bkeys: list[str] = tm["business_keys"]
        bkey_specs = [col_by_name[k] for k in bkeys if k in col_by_name]
        pkeys: list[str] = tm["parent_keys"]
        pkey_specs = [col_by_name[k] for k in pkeys if k in col_by_name]
        sys_ctx = {
            "api_code": api_code,
            "idempotency_key": "DRY-RUN-PREVIEW",
            "batch_id": 0,
            "http_method": http_method,
            "now_utc": now_utc,
        }
        step_hook = post_cfg.target_hooks.get(str(tm["step_order"]))
        delete_policy = str(tm["delete_policy"])

        would_ins = would_upd = would_del = would_stale = would_conflict = 0
        conflicts_list: list[str] = []
        row_notes: list[dict[str, Any]] = []
        mapped_recs: list[dict[str, Any]] = []

        if not _is_child_target(t_idx, tm, root_path):
            raw_recs = _extract_records_flex(parsed_payload, str(tm["records_path"]))
            if t_idx == 0:
                root_raw_records = raw_recs
            eff_mode, row_actions = _resolve_target_mode_and_actions(
                tm,
                action_cfg=action_cfg,
                http_method=http_method,
                raw_records=raw_recs,
            )
            eval_res = evaluate_target_mapping(
                raw_recs,
                tm["field_mapping"],
                conn=conn,
                system_context=sys_ctx,
            )
            for m_err in eval_res.errors:
                val_errors.append(
                    PayloadValidationError(
                        path="$",
                        row_index=0,
                        field=str(tm["target_name"]),
                        rule_code="MAPPING_EXPR_ERROR",
                        message=m_err,
                    )
                )
            hooks_to_run = [post_cfg.pre_write_hook_code if t_idx == 0 else None, step_hook]
            try:
                mapped_recs = _apply_hooks_if_configured(
                    eval_res.records,
                    eval_res.row_present_cols,
                    hook_codes=hooks_to_run,
                    api_code=api_code,
                    step_order=int(tm["step_order"]),
                    target_name=str(tm["target_name"]),
                    http_method=http_method,
                    raw_records=raw_recs,
                )
            except ServiceError as exc:
                val_errors.append(
                    PayloadValidationError(
                        path="$",
                        row_index=0,
                        field="hook_code",
                        rule_code="HOOK_INVALID",
                        message=exc.message,
                    )
                )
                mapped_recs = eval_res.records
            ev_list = _extract_event_versions(raw_recs, mapped_recs, ev_source=tm["ev_source"])

            raw_key_tuples = [
                tuple(r.get(k) for k in bkeys)
                for r in mapped_recs
                if bkeys and all(r.get(k) is not None and str(r.get(k)).strip() != "" for k in bkeys)
            ]
            existing_states = (
                fetch_existing_key_states(conn, str(tm["table_name"]), bkey_specs, raw_key_tuples, active_only=False)
                if bkey_specs and raw_key_tuples
                else {}
            )
            existing_rows_full = (
                fetch_rows_by_business_keys(
                    conn,
                    str(tm["table_name"]),
                    bkey_specs,
                    raw_key_tuples,
                    select_cols=needed_parent_cols,
                    active_only=False,
                )
                if bkey_specs and raw_key_tuples
                else {}
            )

            wm_str = eff_mode.value if isinstance(eff_mode, WriteMode) else str(eff_mode)
            seen_ins_keys: set[tuple[Any, ...]] = set()
            for r_idx, rec in enumerate(mapped_recs):
                act = row_actions[r_idx] if row_actions is not None else wm_str
                try:
                    k_tuple = normalize_canonical_key_tuple(rec, bkey_specs) if bkey_specs else None
                except (ValueError, InvalidOperation):
                    k_tuple = None

                in_ev = ev_list[r_idx] if ev_list is not None else None
                ex_state = existing_states.get(k_tuple) if k_tuple is not None else None
                exists = ex_state is not None
                ex_ev = ex_state[0] if ex_state is not None else None
                ex_del = ex_state[1] if ex_state is not None else "N"
                db_full = existing_rows_full.get(k_tuple) if k_tuple is not None else None

                outcome = "APPLIED"
                eff_op = act
                if act == "INSERT" or wm_str == WriteMode.APPEND.value:
                    if k_tuple is not None and ((exists and ex_del != "Y") or k_tuple in seen_ins_keys):
                        would_conflict += 1
                        conflicts_list.append(f"Dòng {r_idx + 1}: trùng khóa {k_tuple}")
                        outcome = "CONFLICT"
                        eff_op = "CONFLICT"
                    else:
                        if k_tuple is not None:
                            seen_ins_keys.add(k_tuple)
                        would_ins += 1
                        eff_op = "INSERT"
                elif exists and in_ev is not None and ex_ev is not None and compare_event_version(in_ev, ex_ev) < 0:
                    would_stale += 1
                    outcome = "SKIPPED_STALE"
                    eff_op = "SKIPPED_STALE"
                elif act == "UPDATE":
                    if exists and ex_del != "Y":
                        would_upd += 1
                    else:
                        outcome = "NOT_FOUND"
                    eff_op = "UPDATE"
                elif act == "DELETE":
                    outcome = "DELETED"
                    if exists and (delete_policy == "HARD_DELETE" or ex_del != "Y"):
                        would_del += 1
                    eff_op = "DELETE"
                else:  # UPSERT
                    if exists:
                        would_upd += 1
                        eff_op = "UPDATE"
                    else:
                        would_ins += 1
                        eff_op = "INSERT"

                skipped_cols: list[str] = []
                p_set = eval_res.row_present_cols[r_idx] if r_idx < len(eval_res.row_present_cols) else set()
                if eff_op == "UPDATE":
                    for col_n, w_pol in eval_res.col_write_on.items():
                        if w_pol in (WriteOnPolicy.INSERT_ONLY, WriteOnPolicy.IGNORE):
                            skipped_cols.append(f"{col_n} ({w_pol.value})")
                        elif col_n not in p_set and col_n not in bkeys:
                            skipped_cols.append(f"{col_n} (KEEP_OLD)")
                row_notes.append({"row_index": r_idx, "action": eff_op, "skipped_cols": skipped_cols})

                if t_idx == 0:
                    if db_full is not None and (eff_op in ("UPDATE", "DELETE") or outcome == "DELETED"):
                        if outcome == "DELETED" or eff_op == "DELETE":
                            sim_ctx = dict(rec)
                            sim_ctx.update(db_full)
                        else:
                            # UPDATE: giữ __ID & cột INSERT_ONLY/untouched từ DB, giữ giá trị mới cho cột được cập nhật
                            sim_ctx = dict(db_full)
                            for col_k, col_v in rec.items():
                                cu = str(col_k).upper()
                                w_pol = eval_res.col_write_on.get(cu, WriteOnPolicy.ALWAYS)
                                if w_pol in (WriteOnPolicy.INSERT_ONLY, WriteOnPolicy.IGNORE):
                                    continue
                                if cu in p_set or cu in bkeys:
                                    sim_ctx[col_k] = col_v
                        rec["__ID"] = db_full.get("__ID")
                    else:
                        sim_ctx = dict(rec)
                        sim_id = f"[Tự sinh #{r_idx + 1}]"
                        sim_ctx["__ID"] = sim_id
                        rec["__ID"] = sim_id
                    parent_ctx_by_idx[r_idx] = sim_ctx
                    parent_action_by_idx[r_idx] = act
                    parent_outcome_by_idx[r_idx] = outcome
        else:
            child_raws: list[dict[str, Any]] = []
            child_p_ctxs: list[dict[str, Any]] = []
            child_inhs: list[dict[str, Any]] = []
            pt_tuples: list[tuple[Any, ...]] = []
            seen_pt: set[tuple[Any, ...]] = set()
            del_only_tuples: list[tuple[Any, ...]] = []
            is_replace_mode = tm["write_action_default"] == WriteAction.REPLACE_BY_PARENT_KEY.value

            for p_idx, p_raw in enumerate(root_raw_records):
                p_outcome = parent_outcome_by_idx.get(p_idx, "APPLIED")
                p_ctx = parent_ctx_by_idx.get(p_idx, {})
                p_act = parent_action_by_idx.get(p_idx, "UPSERT")
                if p_outcome in ("SKIPPED_STALE", "CONFLICT", "NOT_FOUND"):
                    continue
                inh_vals, fk_tuple = _resolve_parent_fk_for_child(tm, parent_ctx=p_ctx, parent_raw=p_raw)
                if p_outcome == "DELETED":
                    if fk_tuple is not None:
                        del_only_tuples.append(fk_tuple)
                    continue
                if is_replace_mode and p_act == "UPDATE" and not is_json_path_present(p_raw, str(tm["records_path"])):
                    row_notes.append(
                        {
                            "row_index": p_idx,
                            "action": "KEEP_DETAIL",
                            "skipped_cols": ["Giữ nguyên dòng con (không gửi mảng con khi UPDATE)"],
                        }
                    )
                    continue
                if is_replace_mode and fk_tuple is not None and fk_tuple not in seen_pt:
                    seen_pt.add(fk_tuple)
                    pt_tuples.append(fk_tuple)
                for ch in _extract_records_flex(p_raw, str(tm["records_path"])):
                    child_raws.append(ch)
                    child_p_ctxs.append(dict(p_ctx))
                    child_inhs.append(dict(inh_vals))

            eff_mode, row_actions = _resolve_target_mode_and_actions(
                tm,
                action_cfg=action_cfg,
                http_method=http_method,
                raw_records=child_raws,
            )
            eval_res = evaluate_target_mapping(
                child_raws,
                tm["field_mapping"],
                conn=conn,
                parent_contexts=child_p_ctxs,
                inherited_extras=child_inhs,
                system_context=sys_ctx,
            )
            for m_err in eval_res.errors:
                val_errors.append(
                    PayloadValidationError(
                        path=str(tm["records_path"]),
                        row_index=0,
                        field=str(tm["target_name"]),
                        rule_code="MAPPING_EXPR_ERROR",
                        message=m_err,
                    )
                )
            try:
                mapped_recs = _apply_hooks_if_configured(
                    eval_res.records,
                    eval_res.row_present_cols,
                    hook_codes=[step_hook],
                    api_code=api_code,
                    step_order=int(tm["step_order"]),
                    target_name=str(tm["target_name"]),
                    http_method=http_method,
                    raw_records=child_raws,
                    parent_contexts=child_p_ctxs,
                )
            except ServiceError as exc:
                val_errors.append(
                    PayloadValidationError(
                        path=str(tm["records_path"]),
                        row_index=0,
                        field=str(tm["target_name"]),
                        rule_code="HOOK_INVALID",
                        message=exc.message,
                    )
                )
                mapped_recs = eval_res.records
            wm_str = eff_mode.value if isinstance(eff_mode, WriteMode) else str(eff_mode)

            real_pt_tuples = [t for t in (pt_tuples + del_only_tuples) if not any(isinstance(x, str) and x.startswith("[Tự sinh") for x in t)]
            if is_replace_mode:
                would_del = (
                    count_active_rows_for_keys(conn, str(tm["table_name"]), pkey_specs, real_pt_tuples)
                    if pkey_specs and real_pt_tuples
                    else 0
                )
                would_ins = len(mapped_recs)
            else:
                if del_only_tuples and pkey_specs:
                    real_del_t = [t for t in del_only_tuples if not any(isinstance(x, str) and x.startswith("[Tự sinh") for x in t)]
                    if real_del_t:
                        would_del += count_active_rows_for_keys(conn, str(tm["table_name"]), pkey_specs, real_del_t)
                would_ins += len(mapped_recs)

        tot_recv += len(mapped_recs)
        tot_ins += would_ins
        tot_upd += would_upd
        tot_del += would_del
        tot_stale += would_stale
        tot_conflict += would_conflict

        previews.append(
            TargetDryRunPreview(
                step_order=int(tm["step_order"]),
                target_name=str(tm["target_name"]),
                table_name=str(tm["table_name"]),
                write_action=wm_str,
                rows_received=len(mapped_recs),
                would_insert=would_ins,
                would_update=would_upd,
                would_delete=would_del,
                would_skip_stale=would_stale,
                would_conflict=would_conflict,
                conflicts=conflicts_list,
                row_notes=row_notes,
                sample_rows=mapped_recs,
            )
        )

    sim_targets_summary = [
        {
            "step_order": p.step_order,
            "target_name": p.target_name,
            "table_name": p.table_name,
            "received": p.rows_received,
            "inserted": p.would_insert,
            "updated": p.would_update,
            "deleted": p.would_delete,
            "skipped_stale": p.would_skip_stale,
        }
        for p in previews
    ]
    sim_master_rows = [dict(parent_ctx_by_idx[i]) for i in sorted(parent_ctx_by_idx.keys())[:50]]
    is_valid_now = len(val_errors) == 0 and tot_conflict == 0
    if not is_valid_now and val_errors:
        sim_outcome = "VALIDATION_FAILED"
        sim_def_status = 422
        sim_err_dicts = [e.model_dump() for e in val_errors]
        sim_def_body: dict[str, Any] = {
            "ok": False,
            "code": ErrorCode.INGEST_API_VALIDATION_FAILED.value,
            "message": f"Dữ liệu không hợp lệ ({len(sim_err_dicts)} lỗi).",
            "log_id": 0,
            "errors": sim_err_dicts,
        }
        sim_err_info: dict[str, Any] = {
            "code": ErrorCode.INGEST_API_VALIDATION_FAILED.value,
            "message": sim_def_body["message"],
            "errors": sim_err_dicts,
        }
    elif not is_valid_now:
        sim_outcome = "CONFLICT"
        sim_def_status = 409
        first_conf = next((c for p in previews for c in p.conflicts), "Xung đột khóa nghiệp vụ.")
        sim_def_body = {
            "ok": False,
            "code": ErrorCode.INGEST_API_CONFLICT.value,
            "message": first_conf,
            "log_id": 0,
        }
        sim_err_info = {"code": ErrorCode.INGEST_API_CONFLICT.value, "message": first_conf, "errors": []}
    else:
        sim_outcome = "SUCCESS"
        sim_def_status = 200
        sim_def_body = {
            "ok": True,
            "duplicate": False,
            "log_id": 0,
            "api_code": api_code,
            "batch_id": 0,
            "status": InboundLogStatus.APPLIED.value,
            "execution_mode": str(api_row.get("EXECUTION_MODE") or ExecutionMode.SYNC.value),
            "received": tot_recv,
            "inserted": tot_ins,
            "updated": tot_upd,
            "deleted": tot_del,
            "skipped_stale": tot_stale,
            "targets": sim_targets_summary,
        }
        sim_err_info = {}

    sim_st, sim_body, sim_hdrs, sim_matched = _apply_custom_response(
        api_row,
        http_method=http_method.strip().upper(),
        outcome=sim_outcome,
        default_status=sim_def_status,
        default_body=sim_def_body,
        request_payload=parsed_payload,
        master_rows=sim_master_rows,
        targets=sim_targets_summary,
        error_info=sim_err_info,
        idempotency_key="preview-idem-key",
        duration_ms=0,
    )

    result = InboundDryRunResult(
        valid=is_valid_now,
        validation_errors=val_errors,
        targets=previews,
        total_received=tot_recv,
        total_would_insert=tot_ins,
        total_would_update=tot_upd,
        total_would_delete=tot_del,
        total_would_skip_stale=tot_stale,
        total_would_conflict=tot_conflict,
        simulated_response={
            "http_status": sim_st,
            "headers": sim_hdrs,
            "body": sim_body,
            "matched_key": sim_matched,
            "outcome": sim_outcome,
        },
    )
    return result.model_dump(mode="json")


@service
def dry_run_inbound_api(
    ctx: Ctx,
    api_id: int,
    payload: Any,
    *,
    http_method: str = "POST",
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Chạy thử validate + ánh xạ + dự báo INSERT/UPDATE/DELETE/SKIPPED_STALE/CONFLICT mà KHÔNG ghi DB (API-001)."""
    eng = engine if engine is not None else get_recon_engine()
    _require_api_operator(ctx, eng)

    try:
        parsed_payload = parse_json_safe(payload) if isinstance(payload, (str, bytes)) else payload
    except ValueError as exc:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Payload JSON không hợp lệ: {exc}",
        ) from exc

    with eng.connect() as conn:
        api_row, target_rows = _load_api_and_enabled_targets(conn, api_id=int(api_id))
        if api_row is None:
            raise ServiceError(ErrorCode.INGEST_API_NOT_FOUND, f"Không tìm thấy Inbound API id={api_id}.")
        return _simulate_targets_dry_run(
            conn,
            api_row=api_row,
            target_rows=target_rows,
            parsed_payload=parsed_payload,
            http_method=http_method,
        )


@service
def preview_inbound_visual_mapper(
    ctx: Ctx,
    *,
    payload: Any,
    validation_rules: Mapping[str, Any] | None = None,
    targets: Sequence[Mapping[str, Any]] = (),
    action_mode_config: Mapping[str, Any] | None = None,
    delete_policy: str = "SOFT_DELETE",
    event_version_col: str | None = None,
    post_action_config: Mapping[str, Any] | None = None,
    http_method: str = "POST",
    api_code: str = "PREVIEW",
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Xem trước trực tiếp (Live Preview) cho Trình thiết kế Mapping & Validate 3 cột (ZERO commit DB)."""
    eng = engine if engine is not None else get_recon_engine()
    _require_inbound_menu(ctx, eng)

    try:
        parsed_payload = parse_json_safe(payload) if isinstance(payload, (str, bytes)) else payload
    except ValueError as exc:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Payload JSON mẫu không hợp lệ: {exc}",
        ) from exc

    synth_api_row: dict[str, Any] = {
        "CODE": str(api_code or "PREVIEW").strip().upper() or "PREVIEW",
        "DELETE_POLICY": str(delete_policy or "SOFT_DELETE").upper(),
        "EVENT_VERSION_COL": event_version_col,
        "ACTION_MODE_CONFIG_JSON": dict(action_mode_config) if isinstance(action_mode_config, Mapping) else None,
        "VALIDATION_RULES_JSON": dict(validation_rules) if isinstance(validation_rules, Mapping) else None,
        "POST_ACTION_CONFIG_JSON": dict(post_action_config) if isinstance(post_action_config, Mapping) else None,
    }
    synth_targets: list[dict[str, Any]] = []
    for idx, t in enumerate(targets, start=1):
        if not isinstance(t, Mapping):
            continue
        if t.get("is_enabled") is False or not t.get("target_dataset_id"):
            continue
        synth_targets.append(
            {
                "STEP_ORDER": int(t.get("step_order") or idx),
                "TARGET_NAME": str(t.get("target_name") or f"Target {idx}"),
                "TARGET_DATASET_ID": int(t["target_dataset_id"]),
                "RECORDS_PATH": str(t.get("records_path") or "$"),
                "PARENT_KEY_INHERIT_JSON": t.get("parent_key_inherit") or {},
                "WRITE_ACTION_DEFAULT": str(t.get("write_action_default") or WriteAction.UPSERT.value),
                "DELETE_POLICY_OVERRIDE": t.get("delete_policy_override"),
                "BUSINESS_KEY_COLS_JSON": list(t.get("business_key_cols") or []),
                "PARENT_KEY_COLS_JSON": list(t.get("parent_key_cols") or []),
                "FIELD_MAPPING_JSON": dict(t.get("field_mapping") or {}),
                "EVENT_VERSION_SOURCE": t.get("event_version_source"),
                "DEDUP_POLICY": str(t.get("dedup_policy") or DedupPolicy.LAST_WINS.value),
            }
        )

    with eng.connect() as conn:
        return _simulate_targets_dry_run(
            conn,
            api_row=synth_api_row,
            target_rows=synth_targets,
            parsed_payload=parsed_payload,
            http_method=http_method,
        )


# ---------------------------------------------------------------------------
# Log Query, Replay & User-Requested Purge
# ---------------------------------------------------------------------------


def _to_naive_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def _load_inbound_studio_metadata_in_conn(conn: Connection) -> dict[str, Any]:
    ds_rows = (
        conn.execute(
            select(
                recon_dataset.c.ID,
                recon_dataset.c.CODE,
                recon_dataset.c.NAME,
                recon_dataset.c.TABLE_NAME,
                recon_dataset.c.BUSINESS_KEYS_JSON,
            )
            .where(recon_dataset.c.IS_ACTIVE == "Y")
            .order_by(recon_dataset.c.CODE.asc())
        )
        .mappings()
        .all()
    )
    ds_ids = [int(r["ID"]) for r in ds_rows]
    cols_by_ds: dict[int, list[dict[str, Any]]] = {did: [] for did in ds_ids}
    for chunk in chunked_ints(ds_ids):
        col_rows = (
            conn.execute(
                select(
                    recon_dataset_col.c.DATASET_ID,
                    recon_dataset_col.c.COL_NAME,
                    recon_dataset_col.c.LABEL,
                    recon_dataset_col.c.DATA_TYPE,
                    recon_dataset_col.c.IS_REQUIRED,
                    recon_dataset_col.c.IS_BUSINESS_KEY,
                )
                .where(recon_dataset_col.c.DATASET_ID.in_(chunk))
                .order_by(
                    recon_dataset_col.c.DATASET_ID.asc(),
                    recon_dataset_col.c.DISPLAY_ORDER.asc(),
                    recon_dataset_col.c.ID.asc(),
                )
            )
            .mappings()
            .all()
        )
        for c in col_rows:
            cols_by_ds[int(c["DATASET_ID"])].append(
                {
                    "col_name": str(c["COL_NAME"]),
                    "label": str(c["LABEL"]),
                    "data_type": str(c["DATA_TYPE"]),
                    "is_required": str(c["IS_REQUIRED"]).upper() == "Y",
                    "is_business_key": str(c["IS_BUSINESS_KEY"]).upper() == "Y",
                }
            )

    lt_rows = (
        conn.execute(
            select(
                recon_lookup_type.c.LOOKUP_TYPE,
                recon_lookup_type.c.TYPE_NAME,
            )
            .where(recon_lookup_type.c.IS_ACTIVE == "Y")
            .order_by(recon_lookup_type.c.LOOKUP_TYPE.asc())
        )
        .mappings()
        .all()
    )

    datasets_out: list[dict[str, Any]] = []
    for r in ds_rows:
        did = int(r["ID"])
        raw_bks = r["BUSINESS_KEYS_JSON"]
        bks = list(raw_bks) if isinstance(raw_bks, list) else (_json_loads_opt(raw_bks) or [])
        datasets_out.append(
            {
                "id": did,
                "code": str(r["CODE"]),
                "name": str(r["NAME"]),
                "table_name": str(r["TABLE_NAME"]),
                "business_keys": [str(k) for k in bks],
                "columns": cols_by_ds.get(did, []),
            }
        )

    lookup_types_out = [
        {
            "lookup_type": str(r["LOOKUP_TYPE"]),
            "type_name": str(r["TYPE_NAME"]),
        }
        for r in lt_rows
    ]
    return {
        "datasets": datasets_out,
        "lookup_types": lookup_types_out,
        "hooks": list_inbound_hooks(),
    }


@service
def list_inbound_studio_metadata(
    ctx: Ctx,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Nạp metadata Dataset (kèm danh sách cột) và Lookup Types đang hoạt động cho Studio (0 N+1)."""
    eng = engine if engine is not None else get_recon_engine()
    _require_inbound_menu(ctx, eng)
    with eng.connect() as conn:
        return _load_inbound_studio_metadata_in_conn(conn)


@service
def get_inbound_studio_bundle(
    ctx: Ctx,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Nạp trọn gói dữ liệu khởi tạo Tab 1 trong 1 kết nối DB duy nhất (giảm overhead NullPool SQLite)."""
    eng = engine if engine is not None else get_recon_engine()
    _require_inbound_menu(ctx, eng)
    with eng.connect() as conn:
        metadata = _load_inbound_studio_metadata_in_conn(conn)
        apis = _list_inbound_apis_in_conn(conn)
        initial_api: dict[str, Any] | None = None
        if apis:
            initial_api = _get_inbound_api_in_conn(conn, int(apis[0]["id"]))
    return {
        "metadata": metadata,
        "apis": apis,
        "initial_api": initial_api,
    }


@service
def list_inbound_logs(
    ctx: Ctx,
    *,
    api_id: int | None = None,
    status: str | None = None,
    from_dt: datetime | None = None,
    to_dt: datetime | None = None,
    limit: int = 50,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    eng = engine if engine is not None else get_recon_engine()
    _require_inbound_menu(ctx, eng)
    safe_limit = max(1, min(int(limit), 500))
    from_val = _to_naive_utc(from_dt)
    to_val = _to_naive_utc(to_dt)
    joined = recon_inbound_api_log.outerjoin(
        recon_inbound_api,
        recon_inbound_api_log.c.API_ID == recon_inbound_api.c.ID,
    )
    with eng.connect() as conn:
        stmt = (
            select(
                recon_inbound_api_log.c.ID,
                recon_inbound_api_log.c.API_ID,
                recon_inbound_api.c.CODE.label("API_CODE"),
                recon_inbound_api.c.NAME.label("API_NAME"),
                recon_inbound_api_log.c.IDEMPOTENCY_KEY,
                recon_inbound_api_log.c.HTTP_METHOD,
                recon_inbound_api_log.c.EXECUTION_MODE,
                recon_inbound_api_log.c.STATUS,
                recon_inbound_api_log.c.HTTP_STATUS,
                recon_inbound_api_log.c.PAYLOAD_BYTES,
                recon_inbound_api_log.c.BATCH_ID,
                recon_inbound_api_log.c.ROWS_RECEIVED,
                recon_inbound_api_log.c.ROWS_INSERTED,
                recon_inbound_api_log.c.ROWS_UPDATED,
                recon_inbound_api_log.c.ROWS_DELETED,
                recon_inbound_api_log.c.ROWS_SKIPPED_STALE,
                recon_inbound_api_log.c.ERROR_CODE,
                recon_inbound_api_log.c.ERROR_MESSAGE,
                recon_inbound_api_log.c.RETRY_COUNT,
                recon_inbound_api_log.c.DURATION_MS,
                recon_inbound_api_log.c.RECEIVED_AT,
                recon_inbound_api_log.c.PROCESSED_AT,
            )
            .select_from(joined)
            .order_by(recon_inbound_api_log.c.ID.desc())
            .limit(safe_limit)
        )
        if api_id is not None:
            stmt = stmt.where(recon_inbound_api_log.c.API_ID == int(api_id))
        if status:
            stmt = stmt.where(recon_inbound_api_log.c.STATUS == status.strip().upper())
        if from_val is not None:
            stmt = stmt.where(recon_inbound_api_log.c.RECEIVED_AT >= from_val)
        if to_val is not None:
            stmt = stmt.where(recon_inbound_api_log.c.RECEIVED_AT <= to_val)
        rows = conn.execute(stmt).mappings().all()
    return [
        {
            "id": int(r["ID"]),
            "api_id": int(r["API_ID"]),
            "api_code": str(r["API_CODE"]) if r["API_CODE"] else None,
            "api_name": str(r["API_NAME"]) if r["API_NAME"] else None,
            "idempotency_key": str(r["IDEMPOTENCY_KEY"]),
            "http_method": str(r["HTTP_METHOD"]),
            "execution_mode": str(r["EXECUTION_MODE"]),
            "status": str(r["STATUS"]),
            "http_status": int(r["HTTP_STATUS"]) if r["HTTP_STATUS"] is not None else None,
            "payload_bytes": int(r["PAYLOAD_BYTES"] or 0),
            "batch_id": int(r["BATCH_ID"]) if r["BATCH_ID"] is not None else None,
            "rows_received": int(r["ROWS_RECEIVED"] or 0),
            "rows_inserted": int(r["ROWS_INSERTED"] or 0),
            "rows_updated": int(r["ROWS_UPDATED"] or 0),
            "rows_deleted": int(r["ROWS_DELETED"] or 0),
            "rows_skipped_stale": int(r["ROWS_SKIPPED_STALE"] or 0),
            "error_code": str(r["ERROR_CODE"]) if r["ERROR_CODE"] else None,
            "error_message": str(r["ERROR_MESSAGE"]) if r["ERROR_MESSAGE"] else None,
            "retry_count": int(r["RETRY_COUNT"] or 0),
            "duration_ms": int(r["DURATION_MS"]) if r["DURATION_MS"] is not None else None,
            "received_at": to_iso(r["RECEIVED_AT"]),
            "processed_at": to_iso(r["PROCESSED_AT"]),
        }
        for r in rows
    ]


@service
def get_inbound_log_detail(
    ctx: Ctx,
    log_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Đọc chi tiết 1 dòng log Inbound API (tải lười payload/overflow + che lại header nhạy cảm)."""
    eng = engine if engine is not None else get_recon_engine()
    _require_inbound_menu(ctx, eng)
    joined = recon_inbound_api_log.outerjoin(
        recon_inbound_api,
        recon_inbound_api_log.c.API_ID == recon_inbound_api.c.ID,
    )
    with eng.connect() as conn:
        row = (
            conn.execute(
                select(
                    recon_inbound_api_log,
                    recon_inbound_api.c.CODE.label("API_CODE"),
                    recon_inbound_api.c.NAME.label("API_NAME"),
                )
                .select_from(joined)
                .where(recon_inbound_api_log.c.ID == int(log_id))
            )
            .mappings()
            .first()
        )
    if row is None:
        raise ServiceError(ErrorCode.INGEST_API_LOG_NOT_FOUND, f"Không tìm thấy log Inbound API id={log_id}.")

    payload_text = row["PAYLOAD_TEXT"]
    storage_path = row["STORAGE_PATH"]
    if payload_text is not None:
        raw_bytes = str(payload_text).encode("utf-8")
        payload_truncated = len(raw_bytes) > _MAX_LOG_PREVIEW_BYTES
        preview_bytes = raw_bytes[:_MAX_LOG_PREVIEW_BYTES] if payload_truncated else raw_bytes
        payload_preview = preview_bytes.decode("utf-8", errors="replace")
    elif storage_path:
        base_dir = _storage_dir().resolve()
        candidate = (base_dir / str(storage_path)).resolve()
        if not candidate.is_relative_to(base_dir):
            raise ServiceError(ErrorCode.FORBIDDEN, "Đường dẫn tệp payload nằm ngoài thư mục cho phép.")
        if not candidate.is_file():
            payload_preview = "[Tệp payload tràn trên đĩa không còn tồn tại hoặc đã được xóa]"
            payload_truncated = True
        else:
            try:
                with candidate.open("rb") as f:
                    chunk = f.read(_MAX_LOG_PREVIEW_BYTES + 1)
            except FileNotFoundError:
                payload_preview = "[Tệp payload tràn trên đĩa không còn tồn tại hoặc đã được xóa]"
                payload_truncated = True
            else:
                payload_truncated = len(chunk) > _MAX_LOG_PREVIEW_BYTES
                payload_preview = chunk[:_MAX_LOG_PREVIEW_BYTES].decode("utf-8", errors="replace")
    else:
        payload_preview = ""
        payload_truncated = False

    raw_headers = _json_loads_opt(row["HEADERS_REDACTED_JSON"]) or {}
    if isinstance(raw_headers, Mapping):
        safe_headers = redact_webhook_headers({str(k): str(v) for k, v in raw_headers.items()})
    else:
        safe_headers = {}

    validation_errors = _json_loads_opt(row["VALIDATION_ERRORS_JSON"]) or []
    target_summary = _json_loads_opt(row["TARGET_SUMMARY_JSON"]) or []
    status_str = str(row["STATUS"])

    response_body: dict[str, Any] = {
        "ok": status_str in ("ACCEPTED", "PROCESSING", "VALIDATED", "APPLIED"),
        "log_id": int(row["ID"]),
        "api_code": str(row["API_CODE"]) if row["API_CODE"] else None,
        "status": status_str,
        "http_status": int(row["HTTP_STATUS"]) if row["HTTP_STATUS"] is not None else None,
        "execution_mode": str(row["EXECUTION_MODE"]),
        "batch_id": int(row["BATCH_ID"]) if row["BATCH_ID"] is not None else None,
        "received": int(row["ROWS_RECEIVED"] or 0),
        "inserted": int(row["ROWS_INSERTED"] or 0),
        "updated": int(row["ROWS_UPDATED"] or 0),
        "deleted": int(row["ROWS_DELETED"] or 0),
        "skipped_stale": int(row["ROWS_SKIPPED_STALE"] or 0),
        "targets": target_summary,
    }
    if validation_errors:
        response_body["code"] = ErrorCode.INGEST_API_VALIDATION_FAILED.value
        response_body["errors"] = validation_errors
    elif row["ERROR_CODE"]:
        response_body["code"] = str(row["ERROR_CODE"])
        response_body["message"] = str(row["ERROR_MESSAGE"] or "")

    return {
        "id": int(row["ID"]),
        "api_id": int(row["API_ID"]),
        "api_code": str(row["API_CODE"]) if row["API_CODE"] else None,
        "api_name": str(row["API_NAME"]) if row["API_NAME"] else None,
        "idempotency_key": str(row["IDEMPOTENCY_KEY"]),
        "http_method": str(row["HTTP_METHOD"]),
        "execution_mode": str(row["EXECUTION_MODE"]),
        "status": status_str,
        "http_status": int(row["HTTP_STATUS"]) if row["HTTP_STATUS"] is not None else None,
        "client_ip": str(row["CLIENT_IP"]) if row["CLIENT_IP"] else None,
        "payload_sha256": str(row["PAYLOAD_SHA256"]),
        "payload_bytes": int(row["PAYLOAD_BYTES"] or 0),
        "batch_id": int(row["BATCH_ID"]) if row["BATCH_ID"] is not None else None,
        "rows_received": int(row["ROWS_RECEIVED"] or 0),
        "rows_inserted": int(row["ROWS_INSERTED"] or 0),
        "rows_updated": int(row["ROWS_UPDATED"] or 0),
        "rows_deleted": int(row["ROWS_DELETED"] or 0),
        "rows_skipped_stale": int(row["ROWS_SKIPPED_STALE"] or 0),
        "error_code": str(row["ERROR_CODE"]) if row["ERROR_CODE"] else None,
        "error_message": str(row["ERROR_MESSAGE"]) if row["ERROR_MESSAGE"] else None,
        "retry_count": int(row["RETRY_COUNT"] or 0),
        "duration_ms": int(row["DURATION_MS"]) if row["DURATION_MS"] is not None else None,
        "received_at": to_iso(row["RECEIVED_AT"]),
        "processed_at": to_iso(row["PROCESSED_AT"]),
        "request_headers": safe_headers,
        "payload_preview": payload_preview,
        "payload_truncated": payload_truncated,
        "validation_errors": validation_errors,
        "target_summary": target_summary,
        "response_body": response_body,
    }


def _resolve_loopback_base_url(base_url_override: str | None) -> tuple[str, int]:
    """Xác định URL loopback nội bộ tới FastAPI Inbound, chặn SSRF tuyệt đối."""
    if base_url_override is not None and base_url_override.strip():
        cleaned = base_url_override.strip().rstrip("/")
        if not (cleaned.startswith("http://127.0.0.1:") or cleaned.startswith("http://localhost:")):
            raise ServiceError(
                ErrorCode.SSRF_BLOCKED,
                "Chỉ cho phép gửi thử nội bộ tới địa chỉ loopback http://127.0.0.1:<port> hoặc http://localhost:<port>.",
            )
        parsed = urlparse(cleaned)
        try:
            port_val = parsed.port
        except ValueError as exc:
            raise ServiceError(
                ErrorCode.SSRF_BLOCKED,
                "Cổng kết nối FastAPI nội bộ không hợp lệ.",
            ) from exc
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost"}
            or port_val is None
            or port_val < 1
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or (parsed.path not in ("", "/"))
        ):
            raise ServiceError(
                ErrorCode.SSRF_BLOCKED,
                "Địa chỉ loopback FastAPI không hợp lệ.",
            )
        return f"http://{parsed.hostname}:{port_val}", int(port_val)

    settings = get_settings()
    raw_host = (settings.RECON_RELAY_API_HOST or "127.0.0.1").strip()
    host = "127.0.0.1" if raw_host in ("", "0.0.0.0", "::") or raw_host not in {"127.0.0.1", "localhost"} else raw_host
    port = int(settings.RECON_RELAY_API_PORT)
    return f"http://{host}:{port}", port


@service
def send_live_inbound_api_test(
    ctx: Ctx,
    api_id: int,
    payload: Any,
    *,
    http_method: str = "POST",
    idempotency_key: str | None = None,
    base_url_override: str | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Gửi thử trực tiếp vào FastAPI Inbound nội bộ (CHỈ ADMIN, ký/đổi OAuth2 ở server Python, zero secret leak)."""
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, eng)

    method_up = (http_method or "POST").strip().upper()
    with eng.connect() as conn:
        api_row = (
            conn.execute(select(recon_inbound_api).where(recon_inbound_api.c.ID == int(api_id)))
            .mappings()
            .first()
        )
    if api_row is None:
        raise ServiceError(ErrorCode.INGEST_API_NOT_FOUND, f"Không tìm thấy Inbound API id={api_id}.")

    api_code = str(api_row["CODE"])
    if str(api_row["IS_ACTIVE"]).upper() != "Y":
        raise ServiceError(
            ErrorCode.INGEST_API_INACTIVE,
            f"Inbound API '{api_code}' đang tạm ngưng. Hãy bật API trước khi gửi thử trực tiếp.",
        )

    allowed_methods = {m.strip().upper() for m in str(api_row["ALLOWED_METHODS"] or "POST").split(",") if m.strip()}
    if method_up not in allowed_methods:
        raise ServiceError(
            ErrorCode.INGEST_API_METHOD_NOT_ALLOWED,
            f"Phương thức HTTP {method_up} không được bật cho API '{api_code}'.",
        )

    if isinstance(payload, (str, bytes)):
        try:
            parsed_payload = parse_json_safe(payload)
        except ValueError as exc:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Payload JSON không hợp lệ: {exc}") from exc
    elif isinstance(payload, (Mapping, list)):
        parsed_payload = payload
    else:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Payload phải là chuỗi JSON, đối tượng hoặc danh sách hợp lệ.")

    try:
        raw_bytes = _json_dumps(parsed_payload).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Không thể tuần tự hóa payload JSON: {exc}") from exc

    secret_enc = api_row["SECRET_ENC"]
    if not secret_enc:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, f"API '{api_code}' chưa có khóa bí mật xác thực.")
    secret = decrypt_secret(str(secret_enc))
    if not secret:
        raise ServiceError(ErrorCode.INTERNAL_ERROR, "Không thể giải mã khóa bí mật xác thực của API.")

    base_url, port = _resolve_loopback_base_url(base_url_override)
    auth_type = str(api_row["AUTH_TYPE"] or AuthType.HMAC_SHA256.value).upper()
    eff_idemp = (idempotency_key or "").strip() or f"studio-{uuid.uuid4().hex[:12]}"
    req_headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Idempotency-Key": eff_idemp,
    }
    oauth_token_exchanged = False

    t0 = time.monotonic()
    try:
        with httpx.Client(timeout=15.0, follow_redirects=False, trust_env=False) as client:
            if auth_type == AuthType.HMAC_SHA256.value:
                ts_int = int(time.time())
                sig = sign_webhook_payload(secret, ts_int, raw_bytes)
                sig_hdr = str(api_row["SIGNATURE_HEADER"] or "X-ReconHub-Signature")
                ts_hdr = str(api_row["TIMESTAMP_HEADER"] or "X-ReconHub-Timestamp")
                req_headers[sig_hdr] = sig
                req_headers[ts_hdr] = str(ts_int)
            elif auth_type == AuthType.BEARER_TOKEN.value:
                req_headers["Authorization"] = f"Bearer {secret}"
            elif auth_type == AuthType.API_KEY.value:
                key_hdr = str(api_row["API_KEY_HEADER"] or "X-API-Key")
                req_headers[key_hdr] = secret
            elif auth_type == AuthType.OAUTH2_CLIENT_CREDENTIALS.value:
                client_id = str(api_row["OAUTH_CLIENT_ID"] or "").strip()
                if not client_id:
                    raise ServiceError(
                        ErrorCode.VALIDATION_ERROR,
                        f"API '{api_code}' dùng OAuth2 nhưng chưa khai báo oauth_client_id.",
                    )
                tok_body: dict[str, str] = {
                    "grant_type": "client_credentials",
                    "client_id": client_id,
                    "client_secret": secret,
                    "api_code": api_code,
                }
                oauth_scope = str(api_row["OAUTH_SCOPE"] or "").strip()
                if oauth_scope:
                    tok_body["scope"] = oauth_scope
                tok_resp = client.post(f"{base_url}/api/v1/ingest/oauth/token", json=tok_body)
                if tok_resp.status_code != 200:
                    raise ServiceError(
                        ErrorCode.INGEST_API_OAUTH_INVALID,
                        f"Đổi OAuth2 access_token thất bại tại cổng {port} (HTTP {tok_resp.status_code}).",
                    )
                try:
                    tok_data = tok_resp.json()
                except ValueError as exc:
                    raise ServiceError(
                        ErrorCode.INGEST_API_OAUTH_INVALID,
                        "Phản hồi OAuth2 token không phải JSON hợp lệ.",
                    ) from exc
                access_token = str(tok_data.get("access_token") or "").strip() if isinstance(tok_data, Mapping) else ""
                if not access_token:
                    raise ServiceError(
                        ErrorCode.INGEST_API_OAUTH_INVALID,
                        "Phản hồi OAuth2 không chứa access_token.",
                    )
                req_headers["Authorization"] = f"Bearer {access_token}"
                oauth_token_exchanged = True
            else:
                raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Cơ chế xác thực không hỗ trợ: {auth_type}.")

            resp = client.request(
                method_up,
                f"{base_url}/api/v1/ingest/{api_code}",
                content=raw_bytes,
                headers=req_headers,
            )
    except httpx.HTTPError as exc:
        raise ServiceError(
            ErrorCode.API_FETCH_FAILED,
            f"Không thể kết nối dịch vụ FastAPI Inbound trên cổng {port} ({type(exc).__name__}). Hãy kiểm tra dịch vụ FastAPI đang chạy.",
        ) from exc

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    try:
        response_body: Any = resp.json()
    except ValueError:
        response_body = {"raw_text": resp.text[:4000]}

    return {
        "http_status": int(resp.status_code),
        "api_code": api_code,
        "http_method": method_up,
        "idempotency_key": eff_idemp,
        "auth_type": auth_type,
        "oauth_token_exchanged": oauth_token_exchanged,
        "response_body": response_body,
        "elapsed_ms": elapsed_ms,
    }


@service
def replay_inbound_log(
    ctx: Ctx,
    log_id: int,
    *,
    process_now: bool = False,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_api_operator(ctx, eng)
    now = utc_now_naive()

    with eng.begin() as conn:
        existing = (
            conn.execute(select(recon_inbound_api_log).where(recon_inbound_api_log.c.ID == int(log_id)))
            .mappings()
            .first()
        )
        if existing is None:
            raise ServiceError(ErrorCode.INGEST_API_LOG_NOT_FOUND, f"Không tìm thấy log Inbound API id={log_id}.")

        cur_status = str(existing["STATUS"])
        if cur_status not in (
            InboundLogStatus.FAILED.value,
            InboundLogStatus.DLQ.value,
            InboundLogStatus.VALIDATION_FAILED.value,
        ):
            raise ServiceError(
                ErrorCode.INGEST_API_REPLAY_INVALID,
                f"Chỉ được Replay log đang ở trạng thái FAILED/DLQ/VALIDATION_FAILED (hiện tại: {cur_status}).",
            )

        target_status = InboundLogStatus.PROCESSING.value if process_now else InboundLogStatus.ACCEPTED.value
        locked_by = f"manual:{ctx.username}" if process_now else None
        locked_at = now if process_now else None

        res = conn.execute(
            update(recon_inbound_api_log)
            .where(
                recon_inbound_api_log.c.ID == int(log_id),
                recon_inbound_api_log.c.STATUS == cur_status,
            )
            .values(
                STATUS=target_status,
                RETRY_COUNT=int(existing["RETRY_COUNT"] or 0) + 1,
                NEXT_RETRY_AT=None,
                LOCKED_BY=locked_by,
                LOCKED_AT=locked_at,
                ERROR_CODE=None,
                ERROR_MESSAGE=None,
                VALIDATION_ERRORS_JSON=None,
                ROW_VERSION=int(existing["ROW_VERSION"] or 1) + 1,
            )
        )
        if int(res.rowcount or 0) == 0:
            raise ServiceError(ErrorCode.INGEST_API_CONFLICT, "Trạng thái log đã thay đổi trong lúc Replay.")

        write_audit_log(
            conn,
            "RECON_INBOUND_API_LOG",
            str(log_id),
            "REPLAY",
            ctx.username,
            old_data={"status": cur_status},
            new_data={"status": target_status, "process_now": process_now},
            now=now,
        )

    if process_now:
        proc = process_inbound_api_log(eng, int(log_id), worker_id=f"manual:{ctx.username}", now=now)
        return {"log_id": int(log_id), "replayed": True, "processed": proc}
    return {"log_id": int(log_id), "replayed": True, "status": InboundLogStatus.ACCEPTED.value}


@service
def purge_inbound_logs(
    ctx: Ctx,
    *,
    api_id: int | None = None,
    before_dt: datetime | None = None,
    log_ids: Sequence[int] | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Xóa lịch sử log Inbound Data API theo yêu cầu chủ động của Admin (ghi RECON_AUDIT_LOG)."""
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, eng)
    if api_id is None and before_dt is None and not log_ids:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "Phải truyền ít nhất một điều kiện lọc (api_id, before_dt hoặc log_ids) khi xóa lịch sử log.",
        )

    now = utc_now_naive()
    paths_to_remove: list[str] = []
    deleted_count = 0

    with eng.begin() as conn:
        stmt = select(recon_inbound_api_log.c.ID, recon_inbound_api_log.c.STORAGE_PATH)
        if api_id is not None:
            stmt = stmt.where(recon_inbound_api_log.c.API_ID == int(api_id))
        if before_dt is not None:
            stmt = stmt.where(recon_inbound_api_log.c.RECEIVED_AT < before_dt)
        if log_ids:
            target_ids: list[int] = []
            for chunk in chunked_ints(log_ids):
                rows = conn.execute(stmt.where(recon_inbound_api_log.c.ID.in_(chunk))).all()
                for rid, spath in rows:
                    target_ids.append(int(rid))
                    if spath:
                        paths_to_remove.append(str(spath))
        else:
            rows = conn.execute(stmt).all()
            target_ids = [int(rid) for rid, _ in rows]
            paths_to_remove = [str(spath) for _, spath in rows if spath]

        for chunk in chunked_ints(target_ids):
            res = conn.execute(delete(recon_inbound_api_log).where(recon_inbound_api_log.c.ID.in_(chunk)))
            deleted_count += int(res.rowcount or 0)

        write_audit_log(
            conn,
            "RECON_INBOUND_API_LOG",
            str(api_id or "BATCH"),
            "PURGE",
            ctx.username,
            new_data={
                "deleted_count": deleted_count,
                "api_id": api_id,
                "before_dt": to_iso(before_dt),
            },
            now=now,
        )

    # Xóa file overflow trên đĩa chỉ khi không còn bản ghi nào khác cùng trỏ vào file đó
    removed_files = 0
    if paths_to_remove:
        base_dir = _storage_dir()
        unique_paths = list(dict.fromkeys(paths_to_remove))
        with eng.connect() as conn:
            still_used: set[str] = set()
            for path_chunk in chunked_values(unique_paths, size=500):
                used_rows = conn.execute(
                    select(recon_inbound_api_log.c.STORAGE_PATH).where(
                        recon_inbound_api_log.c.STORAGE_PATH.in_(path_chunk)
                    )
                ).all()
                for (upath,) in used_rows:
                    if upath:
                        still_used.add(str(upath))
        for spath in unique_paths:
            if spath in still_used:
                continue
            resolved = Path(spath).resolve()
            if resolved.is_relative_to(base_dir) and resolved.exists():
                resolved.unlink(missing_ok=True)
                removed_files += 1

    return {"deleted_count": deleted_count, "removed_files": removed_files}
