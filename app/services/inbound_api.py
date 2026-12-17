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
import secrets
import time
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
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
from app.engine.dataset_writer import (
    MultiTargetWriteSpec,
    canonical_key_tuple,
    compare_event_version,
    count_active_rows_for_keys,
    execute_multi_target_write,
    fetch_existing_key_states,
)
from app.engine.json_extract import (
    apply_field_mapping,
    extract_json_path,
    extract_records,
    parse_json_safe,
    records_to_polars_df,
)
from app.engine.payload_validator import validate_payload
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
    InboundApiCreate,
    InboundApiTargetIn,
    InboundApiUpdate,
    InboundDryRunResult,
    InboundLogStatus,
    PayloadValidationError,
    PostActionConfig,
    TargetDryRunPreview,
    WriteAction,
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
        row = (
            conn.execute(select(recon_inbound_api).where(recon_inbound_api.c.ID == int(api_id)))
            .mappings()
            .first()
        )
        if row is None:
            raise ServiceError(ErrorCode.INGEST_API_NOT_FOUND, f"Không tìm thấy Inbound API id={api_id}.")
        targets = _load_targets_with_datasets(conn, int(api_id))
        return _serialize_api_row(row, targets=targets)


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


def _resolve_row_action(
    raw_record: Mapping[str, Any],
    *,
    action_cfg: ActionModeConfig,
    http_method: str,
    target_default: str,
) -> str:
    if target_default in ("INSERT", "UPDATE", "UPSERT", "DELETE"):
        # Nếu API ở chế độ HTTP_METHOD và target_default là UPSERT/ACTION_DRIVEN, cho phép HTTP method điều khiển DELETE/PUT
        if action_cfg.mode == "HTTP_METHOD":
            mapped = action_cfg.method_map.get(http_method.upper())
            if mapped:
                return mapped
        return target_default

    if action_cfg.mode == "HTTP_METHOD":
        return action_cfg.method_map.get(http_method.upper(), action_cfg.default_action)

    if action_cfg.mode == "FIXED":
        return action_cfg.default_action

    # PAYLOAD_FIELD
    raw_val = extract_json_path(raw_record, action_cfg.action_field)
    if raw_val is not None and str(raw_val).strip():
        key = str(raw_val).strip().upper()
        mapped_val = action_cfg.value_map.get(key)
        if mapped_val is not None:
            return mapped_val
        if key in _VALID_ROW_ACTIONS:
            return key
    return action_cfg.method_map.get(http_method.upper(), action_cfg.default_action)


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


def _extract_target_records_and_parent_keys(
    payload: Any,
    *,
    records_path: str,
    parent_key_inherit: Mapping[str, str],
    parent_key_cols: Sequence[str],
    root_records_path: str = "$",
    parent_event_version_col: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[tuple[Any, ...]], list[Any]]:
    """Trích xuất bản ghi cho 1 target, hỗ trợ kế thừa khóa cha & event_version xuống dòng con (Cha–Con).

    Trả về:
    - raw_records: danh sách bản ghi gốc (dùng để đọc action / event_version).
    - inherited_extras: danh sách dict giá trị khóa cha kế thừa theo từng bản ghi con.
    - parent_key_tuples: danh sách khóa cha duy nhất (kể cả khi mảng con rỗng) cho REPLACE_BY_PARENT_KEY.
    - inherited_event_versions: danh sách event_version kế thừa từ bản ghi cha (dùng khi dòng con không tự có).
    """
    path = (records_path or "$").strip() or "$"
    if not parent_key_inherit:
        recs = _extract_records_flex(payload, path)
        return recs, [{} for _ in recs], [], [None for _ in recs]

    # Có parent_key_inherit -> duyệt từng bản ghi cha để ghép khóa cha + event_version vào từng dòng con
    parent_records = _extract_records_flex(payload, root_records_path)
    out_raw: list[dict[str, Any]] = []
    out_inherit: list[dict[str, Any]] = []
    out_parent_ev: list[Any] = []
    parent_tuples: list[tuple[Any, ...]] = []
    seen_pt: set[tuple[Any, ...]] = set()

    for parent in parent_records:
        inherited_vals: dict[str, Any] = {}
        for child_col, parent_src in parent_key_inherit.items():
            inherited_vals[child_col] = extract_json_path(parent, parent_src)

        parent_ev = extract_json_path(parent, parent_event_version_col) if parent_event_version_col else None

        if parent_key_cols:
            pt = tuple(inherited_vals.get(col) for col in parent_key_cols)
            if all(v is not None and str(v).strip() != "" for v in pt) and pt not in seen_pt:
                seen_pt.add(pt)
                parent_tuples.append(pt)

        children = _extract_records_flex(parent, path)
        for ch in children:
            out_raw.append(ch)
            out_inherit.append(dict(inherited_vals))
            out_parent_ev.append(parent_ev)

    return out_raw, out_inherit, parent_tuples, out_parent_ev


def _prepare_target_plan(
    conn: Connection,
    api_row: Mapping[Any, Any],
    target_row: Mapping[Any, Any],
    payload: Any,
    *,
    http_method: str,
    fallback_root_path: str = "$",
) -> dict[str, Any]:
    ds_id = int(target_row["TARGET_DATASET_ID"])
    ds = (
        conn.execute(select(recon_dataset).where(recon_dataset.c.ID == ds_id))
        .mappings()
        .first()
    )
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
    col_names = [c.col_name for c in col_specs]

    val_cfg_raw = _json_loads_opt(api_row.get("VALIDATION_RULES_JSON"))
    if isinstance(val_cfg_raw, Mapping) and val_cfg_raw.get("records_path"):
        root_path = str(val_cfg_raw["records_path"])
    else:
        root_path = fallback_root_path or "$"

    parent_inherit = _json_loads_opt(target_row.get("PARENT_KEY_INHERIT_JSON")) or {}
    business_keys = [str(c).upper() for c in (_json_loads_opt(target_row.get("BUSINESS_KEY_COLS_JSON")) or [])]
    parent_keys = [str(c).upper() for c in (_json_loads_opt(target_row.get("PARENT_KEY_COLS_JSON")) or [])]
    field_mapping = _json_loads_opt(target_row.get("FIELD_MAPPING_JSON")) or {}

    api_ev_col = str(api_row.get("EVENT_VERSION_COL") or "").strip() or None
    raw_records, inherited_extras, parent_tuples, inherited_evs = _extract_target_records_and_parent_keys(
        payload,
        records_path=str(target_row["RECORDS_PATH"] or "$"),
        parent_key_inherit=parent_inherit,
        parent_key_cols=parent_keys,
        root_records_path=root_path,
        parent_event_version_col=api_ev_col,
    )

    mapped_records = apply_field_mapping(raw_records, field_mapping)
    for rec, inh in zip(mapped_records, inherited_extras, strict=True):
        for col_k, col_v in inh.items():
            if col_k not in rec or rec[col_k] is None:
                rec[col_k] = col_v

    action_cfg_raw = _json_loads_opt(api_row.get("ACTION_MODE_CONFIG_JSON"))
    action_cfg = ActionModeConfig.model_validate(action_cfg_raw) if isinstance(action_cfg_raw, Mapping) else ActionModeConfig()
    write_action_default = str(target_row["WRITE_ACTION_DEFAULT"] or WriteAction.UPSERT.value).upper()
    delete_policy = cast(
        Literal["SOFT_DELETE", "HARD_DELETE"],
        str(target_row.get("DELETE_POLICY_OVERRIDE") or api_row.get("DELETE_POLICY") or DeletePolicy.SOFT_DELETE.value).upper(),
    )

    ev_source = str(target_row.get("EVENT_VERSION_SOURCE") or "").strip() or api_ev_col
    event_versions: list[str | None] | None = None
    if ev_source:
        event_versions = []
        for raw_rec, mapped_rec, p_ev in zip(raw_records, mapped_records, inherited_evs, strict=True):
            ev = extract_json_path(raw_rec, ev_source)
            if ev is None:
                ev = mapped_rec.get(ev_source.upper())
            if ev is None:
                ev = p_ev
            if ev is None:
                event_versions.append(None)
            elif isinstance(ev, Decimal):
                event_versions.append(format(ev, "f"))
            else:
                s = str(ev).strip()
                event_versions.append(s if s else None)

    # Xác định write_mode thực tế & row_actions
    row_actions: list[str] | None = None
    effective_write_mode: WriteMode | str
    if write_action_default == WriteAction.REPLACE_BY_PARENT_KEY.value:
        effective_write_mode = WriteMode.REPLACE_BY_PARENT_KEY
        if not parent_tuples and parent_keys and mapped_records:
            seen_pt: set[tuple[Any, ...]] = set()
            for mr in mapped_records:
                pt = tuple(mr.get(pk) for pk in parent_keys)
                if all(v is not None and str(v).strip() != "" for v in pt) and pt not in seen_pt:
                    seen_pt.add(pt)
                    parent_tuples.append(pt)
    elif write_action_default == WriteAction.ACTION_DRIVEN.value:
        effective_write_mode = WriteMode.ACTION_DRIVEN
        row_actions = [
            _resolve_row_action(
                raw_rec,
                action_cfg=action_cfg,
                http_method=http_method,
                target_default=WriteAction.ACTION_DRIVEN.value,
            )
            for raw_rec in raw_records
        ]
    elif write_action_default == WriteAction.INSERT.value:
        effective_write_mode = WriteMode.APPEND
    elif write_action_default == WriteAction.UPDATE.value:
        effective_write_mode = WriteMode.ACTION_DRIVEN
        row_actions = ["UPDATE"] * len(mapped_records)
    elif write_action_default == WriteAction.DELETE.value:
        effective_write_mode = WriteMode.DELETE
    else:
        if action_cfg.mode == "HTTP_METHOD":
            method_act = action_cfg.method_map.get(http_method.upper(), action_cfg.default_action)
            if method_act == "DELETE":
                effective_write_mode = WriteMode.DELETE
            elif method_act == "UPDATE":
                effective_write_mode = WriteMode.ACTION_DRIVEN
                row_actions = ["UPDATE"] * len(mapped_records)
            elif method_act == "INSERT":
                effective_write_mode = WriteMode.APPEND
            else:
                effective_write_mode = WriteMode.UPSERT
        else:
            effective_write_mode = WriteMode.UPSERT

    # Chỉ đưa các cột thuộc field_mapping + parent_key_inherit (+ business/parent keys) vào DataFrame
    # để lệnh UPDATE bán phần (partial UPDATE) KHÔNG ghi đè NULL lên các cột không ánh xạ!
    mapped_target_cols = {str(k).upper() for k in field_mapping} | {str(k).upper() for k in parent_inherit}
    selected_col_names = [c for c in col_names if c.upper() in mapped_target_cols]
    if not selected_col_names:
        selected_col_names = col_names

    df = (
        records_to_polars_df(mapped_records, columns=selected_col_names)
        if mapped_records
        else pl.DataFrame(schema={c: pl.String for c in selected_col_names})
    )

    return {
        "step_order": int(target_row["STEP_ORDER"]),
        "target_name": str(target_row["TARGET_NAME"]),
        "dataset_id": ds_id,
        "dataset_code": str(ds["CODE"]),
        "table_name": table_name,
        "col_specs": col_specs,
        "df": df,
        "mapped_records": mapped_records,
        "write_mode": effective_write_mode,
        "business_keys": business_keys,
        "parent_keys": parent_keys,
        "parent_key_tuples": parent_tuples,
        "row_actions": row_actions,
        "event_versions": event_versions,
        "delete_policy": delete_policy,
        "dedup_policy": DedupPolicy(str(target_row.get("DEDUP_POLICY") or DedupPolicy.LAST_WINS.value)),
    }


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
) -> tuple[int | None, dict[str, Any]]:
    """Thực thi ghi toàn bộ Target (Cha–Con) trong 1 giao dịch nguyên tử duy nhất."""
    fallback_root = str(target_rows[0]["RECORDS_PATH"] or "$") if target_rows else "$"
    with eng.connect() as conn:
        plans = [
            _prepare_target_plan(
                conn,
                api_row,
                trow,
                payload,
                http_method=http_method,
                fallback_root_path=fallback_root,
            )
            for trow in target_rows
        ]

    if not plans:
        raise ServiceError(ErrorCode.INGEST_API_INVALID_TARGET, "API chưa có bảng đích Dataset nào đang bật.")

    # Tạo RECON_INGEST_BATCH cho từng target (lấy batch đầu làm đại diện log)
    batch_ids: list[int] = []
    with eng.begin() as conn:
        for p in plans:
            wm_str = p["write_mode"].value if isinstance(p["write_mode"], WriteMode) else str(p["write_mode"])
            bres = conn.execute(
                recon_ingest_batch.insert().values(
                    DATASET_ID=int(p["dataset_id"]),
                    SOURCE_TYPE="INBOUND_API",
                    SOURCE_REF=source_ref[:500],
                    WRITE_MODE=wm_str,
                    STATUS="PROCESSING",
                    TOTAL_ROWS=int(p["df"].height),
                    CREATED_BY=actor,
                    CREATED_AT=now,
                    STARTED_AT=now,
                )
            )
            batch_ids.append(pk_from_insert(bres))

    specs: list[MultiTargetWriteSpec] = []
    for p, bid in zip(plans, batch_ids, strict=True):
        specs.append(
            MultiTargetWriteSpec(
                step_order=int(p["step_order"]),
                target_name=str(p["target_name"]),
                table_name=str(p["table_name"]),
                columns=p["col_specs"],
                df=p["df"],
                batch_id=bid,
                write_mode=p["write_mode"],
                business_keys=p["business_keys"],
                parent_keys=p["parent_keys"],
                parent_key_tuples=p["parent_key_tuples"],
                row_actions=p["row_actions"],
                event_versions=p["event_versions"],
                delete_policy=p["delete_policy"],
                dedup_policy=p["dedup_policy"],
            )
        )

    try:
        write_res = execute_multi_target_write(eng, specs, ingested_at=now, chunk_size=500)
    except Exception as exc:
        fin = utc_now_naive()
        with eng.begin() as conn:
            for bid in batch_ids:
                conn.execute(
                    update(recon_ingest_batch)
                    .where(recon_ingest_batch.c.ID == bid)
                    .values(
                        STATUS="FAILED",
                        ERROR_CODE="WRITE_FAILED",
                        ERROR_MESSAGE=str(exc)[:1000],
                        FINISHED_AT=fin,
                    )
                )
        raise

    fin = utc_now_naive()
    target_summaries: list[dict[str, Any]] = []
    with eng.begin() as conn:
        for p, bid, (tname, summ) in zip(plans, batch_ids, write_res.per_target, strict=True):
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
            # Cập nhật ROW_COUNT_CACHED tăng/giảm theo delta (không full-table SELECT COUNT(*) mỗi request)
            delta = int(summ.inserted_rows) - int(summ.deleted_rows)
            next_cnt_expr = func.coalesce(recon_dataset.c.ROW_COUNT_CACHED, 0) + delta
            conn.execute(
                update(recon_dataset)
                .where(recon_dataset.c.ID == int(p["dataset_id"]))
                .values(
                    ROW_COUNT_CACHED=case((next_cnt_expr < 0, 0), else_=next_cnt_expr),
                    LAST_INGESTED_AT=fin,
                )
            )
            target_summaries.append(
                {
                    "step_order": int(p["step_order"]),
                    "target_name": tname,
                    "dataset_code": str(p["dataset_code"]),
                    "table_name": str(p["table_name"]),
                    "batch_id": bid,
                    "received": summ.total_rows,
                    "inserted": summ.inserted_rows,
                    "updated": summ.updated_rows,
                    "deleted": summ.deleted_rows,
                    "skipped_stale": summ.skipped_stale,
                }
            )

    summary_payload = {
        "received": write_res.total_received,
        "inserted": write_res.total_inserted,
        "updated": write_res.total_updated,
        "deleted": write_res.total_deleted,
        "skipped_stale": write_res.total_skipped_stale,
        "targets": target_summaries,
        "primary_dataset_id": int(plans[0]["dataset_id"]),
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


def _format_idempotent_response(existing_log: Mapping[Any, Any], api_code: str) -> tuple[int, dict[str, Any]]:
    status = str(existing_log["STATUS"])
    http_status = int(existing_log["HTTP_STATUS"] or (202 if status == "ACCEPTED" else 200))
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
    }
    if existing_log["VALIDATION_ERRORS_JSON"]:
        resp["code"] = ErrorCode.INGEST_API_VALIDATION_FAILED.value
        resp["errors"] = _json_loads_opt(existing_log["VALIDATION_ERRORS_JSON"]) or []
    elif existing_log["ERROR_CODE"]:
        resp["code"] = str(existing_log["ERROR_CODE"])
        resp["message"] = str(existing_log["ERROR_MESSAGE"] or "")
    return (200 if http_status in (200, 202) else http_status), resp


def _insert_inbound_log_or_duplicate(
    eng: Engine,
    *,
    api_id: int,
    api_code: str,
    idemp_key: str,
    values: dict[str, Any],
) -> tuple[int | None, tuple[int, dict[str, Any]] | None]:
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
            return None, _format_idempotent_response(dup_log, api_code)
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
) -> tuple[int, dict[str, Any]]:
    """Điểm tiếp nhận runtime cho `/api/v1/ingest/{api_code}` (SYNC & ASYNC)."""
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
        )
    if str(api_row["IS_ACTIVE"]).upper() != "Y":
        return (
            403,
            {
                "ok": False,
                "code": ErrorCode.INGEST_API_INACTIVE.value,
                "message": f"Inbound Data API '{code_up}' đang tạm ngưng hoạt động.",
            },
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
        return _format_idempotent_response(existing_log, code_up)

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
        return (
            422,
            {
                "ok": False,
                "code": ErrorCode.INGEST_API_VALIDATION_FAILED.value,
                "message": "Payload JSON không hợp lệ.",
                "errors": [err_item.model_dump()],
            },
        )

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
        with eng.connect() as conn:
            val_errors = validate_payload(payload_obj, val_rules_raw, conn=conn)
        if val_errors:
            err_dicts = [e.model_dump() for e in val_errors]
            dur_ms = int((time.monotonic() - t0) * 1000)
            log_id, dup_resp = _insert_inbound_log_or_duplicate(
                eng,
                api_id=api_id,
                api_code=code_up,
                idemp_key=idemp_key,
                values={
                    **base_log_values,
                    "STATUS": InboundLogStatus.VALIDATION_FAILED.value,
                    "HTTP_STATUS": 422,
                    "VALIDATION_ERRORS_JSON": _json_dumps(err_dicts),
                    "ERROR_CODE": ErrorCode.INGEST_API_VALIDATION_FAILED.value,
                    "ERROR_MESSAGE": f"Có {len(err_dicts)} lỗi kiểm tra hợp lệ dữ liệu.",
                    "DURATION_MS": dur_ms,
                    "PROCESSED_AT": eff_now,
                },
            )
            if dup_resp is not None:
                return dup_resp
            return (
                422,
                {
                    "ok": False,
                    "code": ErrorCode.INGEST_API_VALIDATION_FAILED.value,
                    "message": f"Dữ liệu không hợp lệ ({len(err_dicts)} lỗi).",
                    "log_id": log_id,
                    "errors": err_dicts,
                },
            )

    # ASYNC mode -> lưu hàng đợi ACCEPTED và trả 202 ngay
    if exec_mode == ExecutionMode.ASYNC.value:
        log_id, dup_resp = _insert_inbound_log_or_duplicate(
            eng,
            api_id=api_id,
            api_code=code_up,
            idemp_key=idemp_key,
            values={
                **base_log_values,
                "STATUS": InboundLogStatus.ACCEPTED.value,
                "HTTP_STATUS": 202,
            },
        )
        if dup_resp is not None:
            return dup_resp
        return (
            202,
            {
                "ok": True,
                "duplicate": False,
                "log_id": log_id,
                "api_code": code_up,
                "status": InboundLogStatus.ACCEPTED.value,
                "execution_mode": ExecutionMode.ASYNC.value,
            },
        )

    # SYNC mode -> chèn log PROCESSING trước để khóa Idempotency-Key, rồi thực thi ghi nguyên tử
    log_id, dup_resp = _insert_inbound_log_or_duplicate(
        eng,
        api_id=api_id,
        api_code=code_up,
        idemp_key=idemp_key,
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
        )
    except (ValueError, ServiceError) as exc:
        dur_ms = int((time.monotonic() - t0) * 1000)
        err_code = (
            exc.code.value
            if isinstance(exc, ServiceError) and isinstance(exc.code, ErrorCode)
            else (str(exc.code) if isinstance(exc, ServiceError) else ErrorCode.INGEST_API_VALIDATION_FAILED.value)
        )
        err_msg = exc.message if isinstance(exc, ServiceError) else str(exc)
        with eng.begin() as conn:
            conn.execute(
                update(recon_inbound_api_log)
                .where(recon_inbound_api_log.c.ID == log_id)
                .values(
                    STATUS=InboundLogStatus.FAILED.value,
                    HTTP_STATUS=422,
                    ERROR_CODE=err_code[:64],
                    ERROR_MESSAGE=err_msg[:1000],
                    DURATION_MS=dur_ms,
                    PROCESSED_AT=utc_now_naive(),
                )
            )
        return (
            422,
            {
                "ok": False,
                "code": err_code,
                "message": err_msg,
                "log_id": log_id,
            },
        )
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
        )

    dur_ms = int((time.monotonic() - t0) * 1000)
    with eng.begin() as conn:
        conn.execute(
            update(recon_inbound_api_log)
            .where(recon_inbound_api_log.c.ID == log_id)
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

    return (
        200,
        {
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
        },
    )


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
        with eng.connect() as conn:
            val_errors = validate_payload(payload_obj, val_rules_raw, conn=conn)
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


@service
def dry_run_inbound_api(
    ctx: Ctx,
    api_id: int,
    payload: Any,
    *,
    http_method: str = "POST",
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Chạy thử validate + ánh xạ + dự báo INSERT/UPDATE/DELETE/SKIPPED_STALE mà KHÔNG ghi DB (API-001)."""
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

        val_rules_raw = _json_loads_opt(api_row.get("VALIDATION_RULES_JSON"))
        val_errors = validate_payload(parsed_payload, val_rules_raw, conn=conn) if val_rules_raw else []

        previews: list[TargetDryRunPreview] = []
        tot_recv = tot_ins = tot_upd = tot_del = tot_stale = 0
        fallback_root = str(target_rows[0]["RECORDS_PATH"] or "$") if target_rows else "$"

        for trow in target_rows:
            plan = _prepare_target_plan(
                conn,
                api_row,
                trow,
                parsed_payload,
                http_method=http_method,
                fallback_root_path=fallback_root,
            )
            mapped_records: list[dict[str, Any]] = plan["mapped_records"]
            col_specs: list[DatasetColSpec] = plan["col_specs"]
            col_by_name = {c.col_name.upper(): c for c in col_specs}
            bkeys: list[str] = plan["business_keys"]
            pkeys: list[str] = plan["parent_keys"]
            pt_tuples: list[tuple[Any, ...]] = plan["parent_key_tuples"]
            wm = plan["write_mode"]
            wm_str = wm.value if isinstance(wm, WriteMode) else str(wm)
            row_actions: list[str] | None = plan["row_actions"]
            ev_list: list[str | None] | None = plan["event_versions"]
            delete_policy: str = str(plan["delete_policy"])

            would_ins = would_upd = would_del = would_stale = 0
            if wm_str == WriteMode.APPEND.value:
                would_ins = len(mapped_records)
            elif wm_str == WriteMode.REPLACE_BY_PARENT_KEY.value:
                pkey_specs = [col_by_name[k] for k in pkeys if k in col_by_name]
                would_del = count_active_rows_for_keys(
                    conn, str(plan["table_name"]), pkey_specs, pt_tuples
                )
                would_ins = len(mapped_records)
            else:
                bkey_specs = [col_by_name[k] for k in bkeys if k in col_by_name]
                raw_key_tuples = [
                    tuple(r.get(k) for k in bkeys)
                    for r in mapped_records
                    if bkeys and all(r.get(k) is not None and str(r.get(k)).strip() != "" for k in bkeys)
                ]
                existing_map = fetch_existing_key_states(
                    conn,
                    str(plan["table_name"]),
                    bkey_specs,
                    raw_key_tuples,
                    active_only=False,
                )
                for idx, rec in enumerate(mapped_records):
                    act = row_actions[idx] if row_actions is not None else wm_str
                    try:
                        k_tuple = canonical_key_tuple(rec, bkey_specs) if bkey_specs else ()
                    except (ValueError, InvalidOperation):
                        continue
                    in_ev = ev_list[idx] if ev_list is not None else None
                    ex_state = existing_map.get(k_tuple)
                    exists = ex_state is not None
                    ex_ev = ex_state[0] if ex_state is not None else None
                    ex_del = ex_state[1] if ex_state is not None else "N"
                    if exists and in_ev is not None and ex_ev is not None and compare_event_version(in_ev, ex_ev) < 0:
                        would_stale += 1
                        continue
                    if act == "INSERT":
                        would_ins += 1
                    elif act == "UPDATE":
                        if exists:
                            would_upd += 1
                    elif act == "DELETE":
                        if exists and (delete_policy == "HARD_DELETE" or ex_del != "Y"):
                            would_del += 1
                    else:  # UPSERT
                        if exists:
                            would_upd += 1
                        else:
                            would_ins += 1

            tot_recv += len(mapped_records)
            tot_ins += would_ins
            tot_upd += would_upd
            tot_del += would_del
            tot_stale += would_stale

            previews.append(
                TargetDryRunPreview(
                    step_order=int(plan["step_order"]),
                    target_name=str(plan["target_name"]),
                    table_name=str(plan["table_name"]),
                    write_action=wm_str,
                    rows_received=len(mapped_records),
                    would_insert=would_ins,
                    would_update=would_upd,
                    would_delete=would_del,
                    would_skip_stale=would_stale,
                    sample_rows=mapped_records,  # API-001: không cắt ngắn ngầm payload dry-run
                )
            )

    result = InboundDryRunResult(
        valid=len(val_errors) == 0,
        validation_errors=val_errors,
        targets=previews,
        total_received=tot_recv,
        total_would_insert=tot_ins,
        total_would_update=tot_upd,
        total_would_delete=tot_del,
        total_would_skip_stale=tot_stale,
    )
    return result.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Log Query, Replay & User-Requested Purge
# ---------------------------------------------------------------------------


def _to_naive_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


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
