"""Service quản trị REST API Connector, mã hóa Fernet, chống SSRF & thu thập phân trang (Task 121 Bước 3)."""

from __future__ import annotations

import base64
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import Connection, Engine, select
from sqlalchemy.exc import IntegrityError

from app.core.audit import write_audit_log
from app.core.context import Ctx
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.time import to_iso, utc_now_naive
from app.db.engine import get_recon_engine
from app.db.helpers import pk_from_insert
from app.db.metadata import recon_api_connector
from app.engine.json_extract import (
    PageFetchEnvelope,
    PaginationResult,
    _append_capped_trace,
    collect_paginated_records,
    discover_session_token,
    extract_json_path,
    mask_secrets_in_json_preview,
    parse_json_safe,
)
from app.engine.ssrf_guard import (
    ResolverFn,
    SafeRedirectHandler,
    SSRFViolationError,
    validate_url,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.integration import (
    ApiAuthSecretConfig,
    ApiAuthType,
    ApiConnectorCreateDTO,
    ApiConnectorUpdateDTO,
    PaginationMode,
    RestApiSourceConfigDTO,
)
from app.services import service
from app.services.perm import has_role, is_admin, requires_menu

_MAX_API_RESPONSE_BYTES = 50 * 1024 * 1024
_TEMPLATE_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")
_RETRYABLE_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})
_DEFAULT_TOKEN_TTL_FALLBACK_SEC = 300.0
_SENSITIVE_QUERY_SUBSTRINGS = ("token", "secret", "password", "api_key", "apikey", "client_secret")
_SENSITIVE_QUERY_EXACT = frozenset({"auth", "key", "access_token", "sig", "signature"})


@dataclass(frozen=True)
class _CachedConnectorToken:
    auth_headers: dict[str, str]
    auth_query: dict[str, str]
    expires_mono: float
    resolved_token_path: str | None = None


_TOKEN_CACHE_LOCK = threading.Lock()
_TOKEN_CACHE: dict[tuple[str, int, int], _CachedConnectorToken] = {}


def clear_connector_token_cache(connector_id: int | None = None) -> None:
    """Xóa bộ nhớ đệm Token của một Connector cụ thể (hoặc toàn bộ nếu ``connector_id=None``)."""
    with _TOKEN_CACHE_LOCK:
        if connector_id is None:
            _TOKEN_CACHE.clear()
            return
        cid = int(connector_id)
        for k in [key for key in _TOKEN_CACHE if key[1] == cid]:
            _TOKEN_CACHE.pop(k, None)


def _coerce_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float, Decimal)):
        f = float(val)
        return f if f == f else None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            f = float(s)
            return f if f == f else None
        except ValueError:
            return None
    return None


def _parse_timestamp_to_ttl(raw_val: Any, now_epoch: float) -> float | None:
    num = _coerce_float(raw_val)
    if num is not None:
        if num > 1_000_000_000_000:
            return (num / 1000.0) - now_epoch
        if num > 1_000_000_000:
            return num - now_epoch
        return num
    if isinstance(raw_val, str):
        s = raw_val.strip()
        if not s:
            return None
        try:
            iso_s = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
            dt = datetime.fromisoformat(iso_s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp() - now_epoch
        except ValueError:
            return None
    return None


def _decode_jwt_exp_ttl(token_str: str | None, now_epoch: float) -> float | None:
    if not token_str:
        return None
    parts = token_str.strip().split(".")
    if len(parts) != 3 or not all(parts):
        return None
    b64_payload = parts[1]
    padded = b64_payload + ("=" * (-len(b64_payload) % 4))
    try:
        raw_bytes = base64.urlsafe_b64decode(padded.encode("ascii"))
        claims = json.loads(raw_bytes.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(claims, Mapping) or "exp" not in claims:
        return None
    exp_num = _coerce_float(claims.get("exp"))
    if exp_num is None:
        return None
    if exp_num > 1_000_000_000_000:
        exp_num = exp_num / 1000.0
    return exp_num - now_epoch


def _extract_token_ttl_seconds(
    payload: Any,
    extracted_token: str | None,
    auth_cfg: ApiAuthSecretConfig | None = None,
    *,
    now_epoch: float | None = None,
) -> tuple[float, bool]:
    """Trích xuất thời gian sống TTL (giây) của Token theo thứ tự ưu tiên chuẩn.

    Returns:
        ``(ttl_seconds, explicit_zero_disable)``
    """
    ref_epoch = now_epoch if now_epoch is not None else time.time()

    # 0. Cấu hình cứng token_ttl_sec của người dùng (nếu có)
    if auth_cfg is not None and auth_cfg.token_ttl_sec is not None:
        if auth_cfg.token_ttl_sec <= 0:
            return 0.0, True
        return float(auth_cfg.token_ttl_sec), False

    # 0b. Đường dẫn JSONPath hạn token tùy biến token_expires_path (nếu có)
    if auth_cfg is not None and auth_cfg.token_expires_path:
        try:
            custom_val = extract_json_path(payload, auth_cfg.token_expires_path)
        except ValueError:
            custom_val = None
        if custom_val is not None:
            parsed_custom = _parse_timestamp_to_ttl(custom_val, ref_epoch)
            if parsed_custom is not None:
                return parsed_custom, False

    if isinstance(payload, Mapping):
        sources: list[Mapping[str, Any]] = [payload]
        for wk in ("result", "data", "response", "payload", "Result", "Data"):
            sub = payload.get(wk)
            if isinstance(sub, Mapping):
                sources.append(sub)

        # 1. Trường số thời lượng sống (expires_in, expireInSeconds, expiresIn)
        for src in sources:
            for dur_key in ("expires_in", "expireInSeconds", "expiresIn"):
                if dur_key in src:
                    dur_val = _coerce_float(src.get(dur_key))
                    if dur_val is not None:
                        return dur_val, False

        # 2. Trường mốc hết hạn (expires_at, expiresAt, exp) trong JSON
        for src in sources:
            for ts_key in ("expires_at", "expiresAt", "exp"):
                if ts_key in src:
                    ts_ttl = _parse_timestamp_to_ttl(src.get(ts_key), ref_epoch)
                    if ts_ttl is not None:
                        return ts_ttl, False

    # 3. Giải mã Base64URL payload của JWT để đọc trường exp
    jwt_ttl = _decode_jwt_exp_ttl(extracted_token, ref_epoch)
    if jwt_ttl is not None:
        return jwt_ttl, False

    # 4. Mặc định dự phòng 300s (5 phút) cho Opaque Token không trả hạn
    return _DEFAULT_TOKEN_TTL_FALLBACK_SEC, False


def _compute_effective_cache_ttl(ttl_sec: float, *, explicit_zero: bool = False) -> float:
    if explicit_zero or ttl_sec <= 0:
        return 0.0
    if ttl_sec > 90.0:
        return ttl_sec - 60.0
    return max(0.0, ttl_sec - 5.0)


def _require_integration_editor(ctx: Ctx, engine: Engine) -> None:
    if not has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "AD", "TO", engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên (ADMIN) hoặc Chủ mẫu (TEMPLATE_OWNER) mới được cấu hình kết nối tích hợp.",
        )


def _require_admin_for_private_net(ctx: Ctx, engine: Engine) -> None:
    if not is_admin(ctx, engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên (ADMIN) mới được phép cấu hình kết nối mạng nội bộ (ALLOW_PRIVATE_NET).",
        )


def load_connector_or_404(conn: Connection, connector_id: int) -> Any:
    row = (
        conn.execute(select(recon_api_connector).where(recon_api_connector.c.ID == int(connector_id)))
        .mappings()
        .first()
    )
    if row is None:
        raise ServiceError(
            ErrorCode.API_CONNECTOR_NOT_FOUND,
            f"Không tìm thấy kết nối REST API với id={connector_id}.",
        )
    return row


def _extract_public_auth_meta(enc: str | None) -> dict[str, Any]:
    """Trích xuất siêu dữ liệu xác thực KHÔNG nhạy cảm để nạp lại lên biểu mẫu UI (tuyệt đối bỏ mọi khóa/mật khẩu)."""
    try:
        cfg = _decrypt_auth_config(enc)
    except Exception:
        return {}
    if cfg is None:
        return {}
    meta: dict[str, Any] = {
        "location": cfg.location,
        "client_auth_method": cfg.client_auth_method,
        "login_method": cfg.login_method,
        "login_content_type": cfg.login_content_type,
        "token_extract_path": cfg.token_extract_path,
        "token_prefix": cfg.token_prefix,
        "has_login_body": bool(cfg.login_body),
    }
    if cfg.key_name:
        meta["key_name"] = cfg.key_name
    if cfg.username:
        meta["username"] = cfg.username
    if cfg.token_url:
        meta["token_url"] = cfg.token_url
    if cfg.client_id:
        meta["client_id"] = cfg.client_id
    if cfg.scope:
        meta["scope"] = cfg.scope
    if cfg.login_url:
        meta["login_url"] = cfg.login_url
    if cfg.token_expires_path:
        meta["token_expires_path"] = cfg.token_expires_path
    if cfg.token_ttl_sec is not None:
        meta["token_ttl_sec"] = cfg.token_ttl_sec
    return meta


def _merge_partial_auth_config(
    existing_cfg: ApiAuthSecretConfig | None,
    incoming: ApiAuthSecretConfig,
) -> ApiAuthSecretConfig:
    """Trộn cấu hình xác thực cập nhật với bản ghi đang lưu để giữ nguyên secret cũ khi người dùng để trống."""
    base_data = existing_cfg.model_dump() if existing_cfg is not None else {}
    inc_data = incoming.model_dump()
    for field_name, val in inc_data.items():
        if field_name in ("api_key", "token", "password", "client_secret", "login_body"):
            if val is not None and str(val).strip():
                base_data[field_name] = val
        elif val is not None:
            base_data[field_name] = val
    return ApiAuthSecretConfig.model_validate(base_data)


def _serialize_connector_row(row: Any) -> dict[str, Any]:
    """Chuẩn hóa bản ghi RECON_API_CONNECTOR trả về UI (tuyệt đối không lộ AUTH_CONFIG_ENC hay secret)."""
    raw_headers = row["DEFAULT_HEADERS_JSON"]
    headers_dict = dict(raw_headers) if isinstance(raw_headers, Mapping) else {}
    return {
        "id": int(row["ID"]),
        "code": str(row["CODE"]),
        "name": str(row["NAME"]),
        "description": row.get("DESCRIPTION") if hasattr(row, "get") else row["DESCRIPTION"],
        "base_url": str(row["BASE_URL"]),
        "auth_type": str(row["AUTH_TYPE"]),
        "has_auth_secret": bool(row["AUTH_CONFIG_ENC"]),
        "auth_meta": _extract_public_auth_meta(row["AUTH_CONFIG_ENC"]),
        "default_headers": headers_dict,
        "timeout_sec": int(row["TIMEOUT_SEC"] or 30),
        "verify_ssl": str(row["VERIFY_SSL"]).upper() == "Y",
        "allow_private_net": str(row["ALLOW_PRIVATE_NET"]).upper() == "Y",
        "is_active": str(row["IS_ACTIVE"]).upper() == "Y",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
        "row_version": int(row["ROW_VERSION"] or 1),
    }


def _encrypt_auth_config(cfg: ApiAuthSecretConfig | None) -> str | None:
    if cfg is None:
        return None
    dumped = cfg.model_dump(exclude_none=True)
    if not dumped:
        return None
    return encrypt_secret(json.dumps(dumped, ensure_ascii=False))


def _decrypt_auth_config(enc: str | None) -> ApiAuthSecretConfig | None:
    if not enc:
        return None
    plain = decrypt_secret(enc)
    if not plain:
        return None
    raw_dict = json.loads(plain)
    return ApiAuthSecretConfig.model_validate(raw_dict)


def render_template_vars(value: Any, variables: Mapping[str, str]) -> Any:
    """Thay thế biến mẫu ``{{from_date}}``, ``{{to_date}}``, ... trong chuỗi/dict/list cấu hình nguồn."""
    if value is None or not variables:
        return value
    if isinstance(value, str):
        return _TEMPLATE_VAR_RE.sub(lambda m: str(variables.get(m.group(1), m.group(0))), value)
    if isinstance(value, Mapping):
        return {str(k): render_template_vars(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [render_template_vars(item, variables) for item in value]
    return value


def _build_default_opener(
    *,
    verify_ssl: bool,
    allow_private_net: bool,
    allow_loopback_for_test: bool,
    resolver: ResolverFn | None = None,
) -> urllib.request.OpenerDirector:
    ssl_ctx = ssl.create_default_context()
    if not verify_ssl:
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE
    redirect_handler = SafeRedirectHandler(
        allow_private_net=allow_private_net,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
    )
    https_handler = urllib.request.HTTPSHandler(context=ssl_ctx)
    return urllib.request.build_opener(redirect_handler, https_handler)


def _join_url_and_query(base_url: str, endpoint_path: str, query_params: Mapping[str, Any]) -> str:
    clean_base = base_url.rstrip("/")
    clean_ep = endpoint_path if endpoint_path.startswith("/") else f"/{endpoint_path}"
    parsed_ep = urllib.parse.urlsplit(clean_ep)
    full_base_path = f"{clean_base}{parsed_ep.path}"

    merged_pairs: list[tuple[str, str]] = []
    if parsed_ep.query:
        merged_pairs.extend(urllib.parse.parse_qsl(parsed_ep.query, keep_blank_values=True))
    for k, v in query_params.items():
        if v is not None:
            merged_pairs.append((str(k), str(v)))

    if merged_pairs:
        return f"{full_base_path}?{urllib.parse.urlencode(merged_pairs)}"
    return full_base_path


def _is_sensitive_query_key(key: str, auth_query_keys_lower: set[str]) -> bool:
    low = key.strip().lower()
    if low in auth_query_keys_lower or low in _SENSITIVE_QUERY_EXACT:
        return True
    return any(sub in low for sub in _SENSITIVE_QUERY_SUBSTRINGS)


def _build_redacted_relative_url(
    endpoint_path: str,
    base_query: Mapping[str, Any] | None,
    page_query: Mapping[str, Any] | None,
    auth_query: Mapping[str, Any] | None,
) -> str:
    """Sinh đường dẫn tương đối + query không nhạy cảm (che mọi tham số xác thực) tối đa 1000 ký tự."""
    clean_ep = endpoint_path if endpoint_path.startswith("/") else f"/{endpoint_path}"
    parsed_ep = urllib.parse.urlsplit(clean_ep)
    rel_path = parsed_ep.path or "/"
    auth_keys_low = {str(k).strip().lower() for k in (auth_query or {})}

    safe_pairs: list[tuple[str, str]] = []
    if parsed_ep.query:
        for qk, qv in urllib.parse.parse_qsl(parsed_ep.query, keep_blank_values=True):
            safe_pairs.append((qk, "***" if _is_sensitive_query_key(qk, auth_keys_low) else qv))

    for src_q in (base_query, page_query):
        if isinstance(src_q, Mapping):
            for k, v in src_q.items():
                if v is not None:
                    ks = str(k)
                    safe_pairs.append((ks, "***" if _is_sensitive_query_key(ks, auth_keys_low) else str(v)))

    if auth_query:
        for ak in auth_query:
            safe_pairs.append((str(ak), "***"))

    if safe_pairs:
        return f"{rel_path}?{urllib.parse.urlencode(safe_pairs)}"[:1000]
    return rel_path[:1000]


def _build_redacted_body_text(body_bytes: bytes | None) -> str | None:
    """Chuẩn hóa JSON body gửi đi ở mỗi trang (che secret nếu có, cắt an toàn <= 2000 ký tự)."""
    if body_bytes is None:
        return None
    raw_txt = body_bytes.decode("utf-8", errors="replace").strip()
    if not raw_txt:
        return None
    try:
        parsed_obj = json.loads(raw_txt)
        masked_obj = mask_secrets_in_json_preview(parsed_obj)
        safe_txt = json.dumps(masked_obj, ensure_ascii=False, default=str)
    except ValueError:
        safe_txt = raw_txt
    if len(safe_txt) > 2000:
        return safe_txt[:1997] + "..."
    return safe_txt


def _execute_http_json_once(
    opener: urllib.request.OpenerDirector,
    *,
    url: str,
    method: str,
    headers: Mapping[str, str],
    body_bytes: bytes | None,
    timeout_sec: int,
    allow_private_net: bool,
    allow_loopback_for_test: bool,
    resolver: ResolverFn | None = None,
) -> tuple[int, dict[str, str], Any]:
    """Thực thi đúng 1 lần gọi HTTP có kiểm tra chống SSRF."""
    try:
        validate_url(
            url,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=allow_loopback_for_test,
            resolver=resolver,
        )
    except SSRFViolationError as exc:
        raise ServiceError(ErrorCode.SSRF_BLOCKED, str(exc)) from exc

    req = urllib.request.Request(url=url, data=body_bytes, method=method.upper())
    for hk, hv in headers.items():
        req.add_header(hk, hv)

    try:
        with opener.open(req, timeout=timeout_sec) as resp:
            status_code = int(getattr(resp, "status", None) or resp.getcode() or 200)
            resp_hdrs = {str(k): str(v) for k, v in resp.headers.items()} if getattr(resp, "headers", None) else {}
            raw = resp.read(_MAX_API_RESPONSE_BYTES + 1)
    except SSRFViolationError as exc:
        raise ServiceError(ErrorCode.SSRF_BLOCKED, str(exc)) from exc
    except urllib.error.HTTPError as exc:
        snippet = ""
        try:
            snippet = exc.read(512).decode("utf-8", errors="replace").strip()
        except Exception:
            snippet = ""
        loc_hint = ""
        if exc.code in (301, 302, 303, 307, 308) and exc.headers is not None:
            raw_loc = exc.headers.get("Location") or ""
            if raw_loc:
                clean_loc = urllib.parse.urlsplit(raw_loc)
                safe_loc = urllib.parse.urlunsplit((clean_loc.scheme, clean_loc.netloc, clean_loc.path, "", ""))
                loc_hint = f" -> chuyển hướng tới {safe_loc[:150]}"
        detail_msg = f" (phản hồi: {snippet[:200]})" if snippet and not loc_hint else loc_hint
        raise ServiceError(
            ErrorCode.API_FETCH_FAILED,
            f"Nguồn REST API trả mã lỗi HTTP {exc.code}{detail_msg}.",
            details={"http_status": int(exc.code)},
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, SSRFViolationError):
            raise ServiceError(ErrorCode.SSRF_BLOCKED, str(exc.reason)) from exc
        raise ServiceError(
            ErrorCode.API_FETCH_FAILED,
            f"Không thể kết nối tới nguồn REST API: {exc}",
            details={"network_error": type(exc).__name__},
        ) from exc

    if len(raw) > _MAX_API_RESPONSE_BYTES:
        raise ServiceError(
            ErrorCode.API_FETCH_FAILED,
            "Phản hồi từ nguồn REST API vượt quá giới hạn an toàn 50 MB.",
        )

    if not raw.strip():
        return status_code, resp_hdrs, []

    try:
        return status_code, resp_hdrs, parse_json_safe(raw)
    except ValueError as exc:
        raise ServiceError(
            ErrorCode.API_FETCH_FAILED,
            f"Phản hồi từ nguồn REST API không phải JSON hợp lệ: {exc}",
        ) from exc


def _is_retryable_service_error(exc: ServiceError) -> tuple[bool, str]:
    if exc.code == ErrorCode.SSRF_BLOCKED:
        return False, ""
    details = exc.details if isinstance(exc.details, Mapping) else {}
    http_st = details.get("http_status")
    if isinstance(http_st, int) and http_st in _RETRYABLE_HTTP_STATUSES:
        return True, f"HTTP {http_st}"
    net_err = details.get("network_error")
    if net_err:
        return True, str(net_err)
    return False, ""


def _execute_http_json_with_retry(
    opener: urllib.request.OpenerDirector,
    *,
    url: str,
    method: str,
    headers: Mapping[str, str],
    body_bytes: bytes | None,
    timeout_sec: int,
    allow_private_net: bool,
    allow_loopback_for_test: bool,
    resolver: ResolverFn | None = None,
    max_retries: int = 0,
    retry_backoff_base: float = 0.3,
    on_retry: Callable[[int, int, str, int | None], None] | None = None,
) -> tuple[int, dict[str, str], Any, int, str | None]:
    """Thực thi HTTP request kèm retry tự động khi lỗi mạng hoặc HTTP 429/500/502/503/504.

    Returns:
        ``(status_code, resp_headers, parsed_json, attempt_count, retry_note)``
    """
    eff_retries = max(0, int(max_retries))
    attempt_idx = 0
    last_err_label = ""

    while True:
        attempt_idx += 1
        try:
            st, r_hdrs, parsed = _execute_http_json_once(
                opener,
                url=url,
                method=method,
                headers=headers,
                body_bytes=body_bytes,
                timeout_sec=timeout_sec,
                allow_private_net=allow_private_net,
                allow_loopback_for_test=allow_loopback_for_test,
                resolver=resolver,
            )
            retry_note = (
                f"Thử lại {attempt_idx - 1}/{eff_retries} thành công (lỗi trước: {last_err_label})"
                if attempt_idx > 1
                else None
            )
            return st, r_hdrs, parsed, attempt_idx, retry_note
        except ServiceError as exc:
            can_retry, err_label = _is_retryable_service_error(exc)
            if not can_retry or (attempt_idx - 1) >= eff_retries:
                err_details = dict(exc.details) if isinstance(exc.details, Mapping) else {}
                err_details["attempt_count"] = attempt_idx
                exc.details = err_details
                raise
            last_err_label = err_label
            retry_no = attempt_idx
            http_st = exc.details.get("http_status") if isinstance(exc.details, Mapping) else None
            if on_retry is not None:
                on_retry(retry_no, eff_retries, err_label, int(http_st) if isinstance(http_st, int) else None)
            delay = min(max(0.0, float(retry_backoff_base)) * (2 ** (retry_no - 1)), 3.0)
            if delay > 0:
                time.sleep(delay)


def _execute_http_json_full(
    opener: urllib.request.OpenerDirector,
    *,
    url: str,
    method: str,
    headers: Mapping[str, str],
    body_bytes: bytes | None,
    timeout_sec: int,
    allow_private_net: bool,
    allow_loopback_for_test: bool,
    resolver: ResolverFn | None = None,
    max_retries: int = 0,
    retry_backoff_base: float = 0.3,
) -> tuple[int, dict[str, str], Any]:
    """Kiểm tra chống SSRF, thực thi HTTP request và trả ``(status_code, resp_headers, parsed_json)``."""
    st, r_hdrs, parsed, _, _ = _execute_http_json_with_retry(
        opener,
        url=url,
        method=method,
        headers=headers,
        body_bytes=body_bytes,
        timeout_sec=timeout_sec,
        allow_private_net=allow_private_net,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
        max_retries=max_retries,
        retry_backoff_base=retry_backoff_base,
    )
    return st, r_hdrs, parsed


def _execute_http_json(
    opener: urllib.request.OpenerDirector,
    *,
    url: str,
    method: str,
    headers: Mapping[str, str],
    body_bytes: bytes | None,
    timeout_sec: int,
    allow_private_net: bool,
    allow_loopback_for_test: bool,
    resolver: ResolverFn | None = None,
) -> tuple[int, Any]:
    status_code, _, parsed = _execute_http_json_full(
        opener,
        url=url,
        method=method,
        headers=headers,
        body_bytes=body_bytes,
        timeout_sec=timeout_sec,
        allow_private_net=allow_private_net,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
    )
    return status_code, parsed


def _resolve_connector_auth_detailed(
    auth_type: ApiAuthType,
    auth_cfg: ApiAuthSecretConfig | None,
    *,
    default_headers: Mapping[str, str] | None = None,
    opener: urllib.request.OpenerDirector,
    timeout_sec: int,
    allow_private_net: bool,
    allow_loopback_for_test: bool,
    resolver: ResolverFn | None = None,
) -> tuple[dict[str, str], dict[str, str], dict[str, Any] | None]:
    """Sinh ``(auth_headers, auth_query_params, auth_exchange_meta)`` cho phiên gọi API."""
    if auth_type == ApiAuthType.NONE or auth_cfg is None:
        return {}, {}, None

    auth_cfg.validate_for_auth_type(auth_type)
    base_hdrs = dict(default_headers or {})

    if auth_type == ApiAuthType.API_KEY:
        assert auth_cfg.key_name is not None and auth_cfg.api_key is not None
        if auth_cfg.location == "QUERY":
            return {}, {auth_cfg.key_name: auth_cfg.api_key}, None
        return {auth_cfg.key_name: auth_cfg.api_key}, {}, None

    if auth_type == ApiAuthType.BEARER:
        assert auth_cfg.token is not None
        return {"Authorization": f"Bearer {auth_cfg.token}"}, {}, None

    if auth_type == ApiAuthType.BASIC:
        assert auth_cfg.username is not None and auth_cfg.password is not None
        raw_pair = f"{auth_cfg.username}:{auth_cfg.password}".encode("utf-8")
        encoded = base64.b64encode(raw_pair).decode("ascii")
        return {"Authorization": f"Basic {encoded}"}, {}, None

    if auth_type == ApiAuthType.OAUTH2_CLIENT_CREDENTIALS:
        assert auth_cfg.token_url is not None and auth_cfg.client_id is not None and auth_cfg.client_secret is not None
        token_url = auth_cfg.token_url
        client_id = auth_cfg.client_id
        client_secret = auth_cfg.client_secret
        method_pref = getattr(auth_cfg, "client_auth_method", "AUTO") or "AUTO"

        def _exchange_oauth_token(*, use_basic: bool) -> tuple[int, dict[str, str], Any]:
            form_data: dict[str, str] = {"grant_type": "client_credentials"}
            hdrs: dict[str, str] = {
                **base_hdrs,
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            }
            if use_basic:
                raw_pair = f"{client_id}:{client_secret}".encode("utf-8")
                hdrs["Authorization"] = f"Basic {base64.b64encode(raw_pair).decode('ascii')}"
            else:
                form_data["client_id"] = client_id
                form_data["client_secret"] = client_secret
            if auth_cfg.scope:
                form_data["scope"] = auth_cfg.scope
            return _execute_http_json_full(
                opener,
                url=token_url,
                method="POST",
                headers=hdrs,
                body_bytes=urllib.parse.urlencode(form_data).encode("utf-8"),
                timeout_sec=timeout_sec,
                allow_private_net=allow_private_net,
                allow_loopback_for_test=allow_loopback_for_test,
                resolver=resolver,
            )

        if method_pref == "BASIC":
            st_code, r_hdrs, token_payload = _exchange_oauth_token(use_basic=True)
        elif method_pref == "POST":
            st_code, r_hdrs, token_payload = _exchange_oauth_token(use_basic=False)
        else:
            try:
                st_code, r_hdrs, token_payload = _exchange_oauth_token(use_basic=True)
            except ServiceError as first_err:
                http_st = first_err.details.get("http_status") if isinstance(first_err.details, Mapping) else None
                if first_err.code == ErrorCode.API_FETCH_FAILED and http_st in (400, 401):
                    st_code, r_hdrs, token_payload = _exchange_oauth_token(use_basic=False)
                else:
                    raise

        try:
            resolved_path, tok_val, candidates = discover_session_token(token_payload, r_hdrs, "AUTO")
        except ValueError as exc:
            raise ServiceError(
                ErrorCode.API_FETCH_FAILED,
                "Máy chủ OAuth2 không trả về trường access_token hợp lệ.",
            ) from exc

        meta = {
            "auth_url": token_url,
            "status_code": st_code,
            "raw_payload": token_payload,
            "extracted_token": tok_val,
            "resolved_token_path": resolved_path,
            "token_candidates": candidates,
        }
        return {"Authorization": f"Bearer {tok_val}"}, {}, meta

    if auth_type == ApiAuthType.SESSION_TOKEN:
        assert auth_cfg.login_url is not None
        login_url = auth_cfg.login_url
        login_method = auth_cfg.login_method.upper()
        ct_hdr = (
            "application/x-www-form-urlencoded"
            if auth_cfg.login_content_type == "FORM"
            else "application/json; charset=utf-8"
        )
        login_hdrs: dict[str, str] = {"Accept": "application/json", **base_hdrs}
        login_bytes: bytes | None = None
        if login_method == "POST" and auth_cfg.login_body:
            login_bytes = auth_cfg.login_body.encode("utf-8")
            login_hdrs["Content-Type"] = ct_hdr

        st_code, r_hdrs, login_payload = _execute_http_json_full(
            opener,
            url=login_url,
            method=login_method,
            headers=login_hdrs,
            body_bytes=login_bytes,
            timeout_sec=timeout_sec,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=allow_loopback_for_test,
            resolver=resolver,
        )
        try:
            resolved_path, tok_val, candidates = discover_session_token(
                login_payload,
                r_hdrs,
                auth_cfg.token_extract_path,
            )
        except ValueError as exc:
            raise ServiceError(ErrorCode.API_FETCH_FAILED, str(exc)) from exc

        target_key = auth_cfg.key_name or ("Authorization" if auth_cfg.location == "HEADER" else "token")
        prefix = auth_cfg.token_prefix if auth_cfg.token_prefix is not None else ""
        injected_val = f"{prefix}{tok_val}" if auth_cfg.location == "HEADER" else tok_val
        meta = {
            "auth_url": login_url,
            "status_code": st_code,
            "raw_payload": login_payload,
            "extracted_token": tok_val,
            "resolved_token_path": resolved_path,
            "token_candidates": candidates,
        }
        if auth_cfg.location == "QUERY":
            return {}, {target_key: injected_val}, meta
        return {target_key: injected_val}, {}, meta

    return {}, {}, None


def _resolve_connector_auth(
    auth_type: ApiAuthType,
    auth_cfg: ApiAuthSecretConfig | None,
    *,
    default_headers: Mapping[str, str] | None = None,
    opener: urllib.request.OpenerDirector,
    timeout_sec: int,
    allow_private_net: bool,
    allow_loopback_for_test: bool,
    resolver: ResolverFn | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    hdrs, qry, _ = _resolve_connector_auth_detailed(
        auth_type,
        auth_cfg,
        default_headers=default_headers,
        opener=opener,
        timeout_sec=timeout_sec,
        allow_private_net=allow_private_net,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
    )
    return hdrs, qry


def _resolve_connector_auth_cached(
    *,
    db_url_key: str,
    connector_id: int,
    row_version: int,
    auth_type: ApiAuthType,
    auth_cfg: ApiAuthSecretConfig | None,
    default_headers: Mapping[str, str] | None = None,
    opener: urllib.request.OpenerDirector,
    timeout_sec: int,
    allow_private_net: bool,
    allow_loopback_for_test: bool,
    resolver: ResolverFn | None = None,
    force_refresh: bool = False,
) -> tuple[dict[str, str], dict[str, str]]:
    """Lấy thông tin xác thực của Connector có ưu tiên đọc từ ``_TOKEN_CACHE`` theo TTL an toàn."""
    is_cacheable = auth_type in (ApiAuthType.OAUTH2_CLIENT_CREDENTIALS, ApiAuthType.SESSION_TOKEN)
    cache_key = (db_url_key, int(connector_id), int(row_version))

    if is_cacheable and not force_refresh:
        now_mono = time.monotonic()
        with _TOKEN_CACHE_LOCK:
            cached = _TOKEN_CACHE.get(cache_key)
            if cached is not None:
                if now_mono < cached.expires_mono:
                    return dict(cached.auth_headers), dict(cached.auth_query)
                _TOKEN_CACHE.pop(cache_key, None)

    hdrs, qry, meta = _resolve_connector_auth_detailed(
        auth_type,
        auth_cfg,
        default_headers=default_headers,
        opener=opener,
        timeout_sec=timeout_sec,
        allow_private_net=allow_private_net,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
    )

    if is_cacheable and isinstance(meta, Mapping):
        raw_payload = meta.get("raw_payload")
        tok_val = str(meta.get("extracted_token") or "") or None
        raw_ttl, explicit_zero = _extract_token_ttl_seconds(raw_payload, tok_val, auth_cfg)
        ttl_eff = _compute_effective_cache_ttl(raw_ttl, explicit_zero=explicit_zero)
        with _TOKEN_CACHE_LOCK:
            if ttl_eff > 0:
                _TOKEN_CACHE[cache_key] = _CachedConnectorToken(
                    auth_headers=dict(hdrs),
                    auth_query=dict(qry),
                    expires_mono=time.monotonic() + ttl_eff,
                    resolved_token_path=(
                        str(meta["resolved_token_path"]) if meta.get("resolved_token_path") is not None else None
                    ),
                )
            else:
                _TOKEN_CACHE.pop(cache_key, None)

    return hdrs, qry


def resolve_connector_outbound_headers(
    conn_row: Mapping[str, Any],
    *,
    db_url_key: str,
    opener: urllib.request.OpenerDirector,
    timeout_sec: int,
    allow_private_net: bool,
    allow_loopback_for_test: bool = False,
    resolver: ResolverFn | None = None,
    force_refresh: bool = False,
) -> tuple[dict[str, str], dict[str, str], bool]:
    """Tái sử dụng xác thực của REST API Connector (gồm DEFAULT_HEADERS, Token Cache & 401 Refresh) cho Outbound Webhook."""
    if str(conn_row.get("IS_ACTIVE") or "N").upper() != "Y":
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Kết nối xác thực đích '{conn_row.get('CODE')}' đang bị vô hiệu hóa.",
        )
    auth_type = ApiAuthType(str(conn_row["AUTH_TYPE"]))
    auth_cfg = _decrypt_auth_config(conn_row.get("AUTH_CONFIG_ENC"))
    raw_dh = conn_row.get("DEFAULT_HEADERS_JSON")
    default_headers = {str(k): str(v) for k, v in raw_dh.items()} if isinstance(raw_dh, Mapping) else {}
    conn_id = int(conn_row["ID"])
    row_ver = int(conn_row.get("ROW_VERSION") or 1)
    eff_priv = bool(allow_private_net or str(conn_row.get("ALLOW_PRIVATE_NET") or "N").upper() == "Y")
    if force_refresh:
        clear_connector_token_cache(conn_id)
    auth_hdrs, auth_qry = _resolve_connector_auth_cached(
        db_url_key=db_url_key,
        connector_id=conn_id,
        row_version=row_ver,
        auth_type=auth_type,
        auth_cfg=auth_cfg,
        default_headers=default_headers,
        opener=opener,
        timeout_sec=max(1, int(timeout_sec)),
        allow_private_net=eff_priv,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
        force_refresh=force_refresh,
    )
    is_refreshable = auth_type in (ApiAuthType.OAUTH2_CLIENT_CREDENTIALS, ApiAuthType.SESSION_TOKEN)
    return {**default_headers, **auth_hdrs}, auth_qry, is_refreshable


_SIZE_PARAM_CANDIDATES: tuple[str, ...] = (
    "page_size",
    "pageSize",
    "per_page",
    "perPage",
    "limit",
    "maxResultCount",
    "size",
)


def extract_explicit_payload_page_size(
    raw_container: Any,
    preferred_key: str = "page_size",
) -> tuple[str | None, int | None]:
    """Trích xuất cỡ trang số nguyên tường minh (1..5000) từ body JSON hoặc query_params nếu không dùng placeholder."""
    parsed_dict: Mapping[str, Any] | None = None
    if isinstance(raw_container, Mapping):
        parsed_dict = raw_container
    elif isinstance(raw_container, str) and raw_container.strip().startswith("{"):
        try:
            loaded = json.loads(raw_container.strip())
            if isinstance(loaded, dict):
                parsed_dict = loaded
        except ValueError:
            parsed_dict = None

    if not parsed_dict:
        return None, None

    candidates = [preferred_key, *[k for k in _SIZE_PARAM_CANDIDATES if k != preferred_key]]
    lower_map = {str(k).lower(): str(k) for k in parsed_dict}
    checked: set[str] = set()
    for cand in candidates:
        actual_key = str(cand) if cand in parsed_dict else lower_map.get(str(cand).lower())
        if not actual_key or actual_key in checked:
            continue
        checked.add(actual_key)
        raw_v = parsed_dict.get(actual_key)
        if isinstance(raw_v, int) and not isinstance(raw_v, bool) and 1 <= raw_v <= 5000:
            return actual_key, raw_v
        if isinstance(raw_v, str) and "{{" not in raw_v and raw_v.strip().isdigit():
            iv = int(raw_v.strip())
            if 1 <= iv <= 5000:
                return actual_key, iv
    return None, None


def fetch_connector_records(
    connector_id: int,
    source_config: RestApiSourceConfigDTO | Mapping[str, Any],
    *,
    template_vars: Mapping[str, str] | None = None,
    max_pages_override: int | None = None,
    max_rows_override: int | None = None,
    max_retries_override: int | None = None,
    concurrency_override: int | None = None,
    retry_backoff_base: float | None = None,
    allow_loopback_for_test: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
    resolver: ResolverFn | None = None,
    engine: Engine | None = None,
    on_page_progress: Callable[..., None] | None = None,
    on_page_event: Callable[[dict[str, Any]], None] | None = None,
    on_request_attempt: Callable[[dict[str, Any]], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> PaginationResult:
    """Thu thập danh sách bản ghi từ REST API Connector (hỗ trợ Token Cache, Retry, 401 Refresh, tải song song & chống SSRF)."""
    eng = engine if engine is not None else get_recon_engine()
    src_dto = (
        source_config
        if isinstance(source_config, RestApiSourceConfigDTO)
        else RestApiSourceConfigDTO.model_validate(dict(source_config))
    )

    with eng.connect() as conn:
        conn_row = load_connector_or_404(conn, connector_id)

    if str(conn_row["IS_ACTIVE"]).upper() != "Y":
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Kết nối REST API '{conn_row['CODE']}' đang bị vô hiệu hóa.",
        )

    base_url = str(conn_row["BASE_URL"])
    auth_type = ApiAuthType(str(conn_row["AUTH_TYPE"]))
    auth_cfg = _decrypt_auth_config(conn_row["AUTH_CONFIG_ENC"])
    raw_default_headers = conn_row["DEFAULT_HEADERS_JSON"]
    default_headers = (
        {str(k): str(v) for k, v in raw_default_headers.items()} if isinstance(raw_default_headers, Mapping) else {}
    )
    timeout_sec = int(conn_row["TIMEOUT_SEC"] or 30)
    verify_ssl = str(conn_row["VERIFY_SSL"]).upper() == "Y"
    allow_private_net = str(conn_row["ALLOW_PRIVATE_NET"]).upper() == "Y"
    row_version = int(conn_row["ROW_VERSION"] or 1)
    db_url_key = str(eng.url)

    tls_opener = threading.local()

    def _get_worker_opener() -> urllib.request.OpenerDirector:
        if opener is not None:
            return opener
        local_inst = getattr(tls_opener, "opener", None)
        if local_inst is None:
            local_inst = _build_default_opener(
                verify_ssl=verify_ssl,
                allow_private_net=allow_private_net,
                allow_loopback_for_test=allow_loopback_for_test,
                resolver=resolver,
            )
            tls_opener.opener = local_inst
        return local_inst

    cur_auth_headers, cur_auth_query = _resolve_connector_auth_cached(
        db_url_key=db_url_key,
        connector_id=int(connector_id),
        row_version=row_version,
        auth_type=auth_type,
        auth_cfg=auth_cfg,
        default_headers=default_headers,
        opener=_get_worker_opener(),
        timeout_sec=timeout_sec,
        allow_private_net=allow_private_net,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
    )
    reauth_lock = threading.Lock()
    cur_token_gen = 0
    is_refreshable_auth = auth_type in (ApiAuthType.OAUTH2_CLIENT_CREDENTIALS, ApiAuthType.SESSION_TOKEN)

    vars_map = dict(template_vars or {})
    rendered_ep = str(render_template_vars(src_dto.endpoint_path, vars_map))
    rendered_base_query = render_template_vars(src_dto.query_params, vars_map)

    raw_body_tpl = src_dto.body_template
    raw_body_text = (
        json.dumps(raw_body_tpl, ensure_ascii=False)
        if isinstance(raw_body_tpl, (Mapping, list))
        else str(raw_body_tpl or "")
    )
    page_var_names = {
        "page",
        "page_size",
        "offset",
        "limit",
        "cursor",
        src_dto.page_param,
        src_dto.size_param,
        src_dto.offset_param,
        src_dto.cursor_param,
    }
    has_page_placeholder = any(m.group(1) in page_var_names for m in _TEMPLATE_VAR_RE.finditer(raw_body_text))

    initial_rendered_body = render_template_vars(raw_body_tpl, vars_map)
    initial_body_dict: dict[str, Any] | None = None
    if src_dto.method == "POST" and initial_rendered_body is not None:
        if isinstance(initial_rendered_body, Mapping):
            initial_body_dict = dict(initial_rendered_body)
        elif isinstance(initial_rendered_body, str) and initial_rendered_body.strip().startswith("{"):
            try:
                parsed_init = json.loads(initial_rendered_body.strip())
                if isinstance(parsed_init, dict):
                    initial_body_dict = parsed_init
            except ValueError:
                initial_body_dict = None

    if src_dto.method != "POST" or src_dto.pagination_location == "QUERY":
        effective_pag_loc: Literal["QUERY", "BODY"] = "QUERY"
    elif src_dto.pagination_location == "BODY":
        effective_pag_loc = "BODY"
    else:
        effective_pag_loc = "BODY" if (initial_body_dict is not None or has_page_placeholder) else "QUERY"

    start_page = 1
    if (
        src_dto.pagination_mode == PaginationMode.PAGE
        and effective_pag_loc == "BODY"
        and initial_body_dict is not None
        and src_dto.page_param in initial_body_dict
    ):
        raw_sp = initial_body_dict.get(src_dto.page_param)
        if isinstance(raw_sp, int) and not isinstance(raw_sp, bool) and raw_sp >= 1:
            start_page = raw_sp
        elif isinstance(raw_sp, str) and raw_sp.strip().isdigit() and int(raw_sp.strip()) >= 1:
            start_page = int(raw_sp.strip())

    # Giữ nguyên vẹn 100% payload / query người dùng cấu hình (không tự chèn hay ghi đè page_size/limit).
    # Chỉ truyền size_param khi người dùng chủ động dùng placeholder {{page_size}}/{{limit}} hoặc gọi QUERY thuần chưa khai báo size.
    eff_size_param_name: str = src_dto.size_param
    eff_page_size: int = src_dto.page_size
    eff_page_size_param: str | None = src_dto.size_param
    eff_limit_param: str | None = src_dto.size_param
    if effective_pag_loc == "BODY":
        _, explicit_b_size = extract_explicit_payload_page_size(raw_body_tpl, src_dto.size_param)
        if explicit_b_size is not None:
            eff_page_size = explicit_b_size
        if initial_body_dict is not None and "{{page_size}}" not in raw_body_text and "{{limit}}" not in raw_body_text:
            eff_page_size_param = None
            eff_limit_param = None
    else:
        raw_qp_text = json.dumps(src_dto.query_params, ensure_ascii=False)
        qp_lower_keys = {str(k).lower() for k in src_dto.query_params}
        has_user_query_size = any(
            str(c).lower() in qp_lower_keys for c in (src_dto.size_param, *_SIZE_PARAM_CANDIDATES)
        )
        _, explicit_q_size = extract_explicit_payload_page_size(src_dto.query_params, src_dto.size_param)
        if explicit_q_size is not None:
            eff_page_size = explicit_q_size
        if has_user_query_size and "{{page_size}}" not in raw_qp_text and "{{limit}}" not in raw_qp_text:
            eff_page_size_param = None
            eff_limit_param = None

    needs_json_ct = src_dto.method == "POST" and (raw_body_tpl is not None or effective_pag_loc == "BODY")

    def _build_page_body_bytes(page_params: dict[str, Any]) -> bytes | None:
        if src_dto.method != "POST":
            return None
        page_vars = dict(vars_map)
        for pk, pv in page_params.items():
            if pv is not None:
                page_vars[str(pk)] = str(pv)
        if src_dto.page_param in page_params:
            page_vars["page"] = str(page_params[src_dto.page_param])
        if eff_size_param_name in page_params:
            page_vars["page_size"] = str(page_params[eff_size_param_name])
            page_vars["limit"] = str(page_params[eff_size_param_name])
        if src_dto.offset_param in page_params:
            page_vars["offset"] = str(page_params[src_dto.offset_param])
        if src_dto.cursor_param in page_params and page_params[src_dto.cursor_param] is not None:
            page_vars["cursor"] = str(page_params[src_dto.cursor_param])

        rendered_page_body = render_template_vars(raw_body_tpl, page_vars)
        if effective_pag_loc == "BODY" and page_params and not has_page_placeholder:
            base_dict: dict[str, Any] = {}
            if isinstance(rendered_page_body, Mapping):
                base_dict = dict(rendered_page_body)
            elif isinstance(rendered_page_body, str) and rendered_page_body.strip().startswith("{"):
                try:
                    parsed_b = json.loads(rendered_page_body.strip())
                    if isinstance(parsed_b, dict):
                        base_dict = parsed_b
                except ValueError:
                    base_dict = {}
            for pk, pv in page_params.items():
                if (
                    pk == eff_size_param_name
                    and initial_body_dict is not None
                    and eff_size_param_name not in initial_body_dict
                ):
                    continue
                base_dict[pk] = pv
            return json.dumps(base_dict, ensure_ascii=False).encode("utf-8")

        if rendered_page_body is None:
            return None
        if isinstance(rendered_page_body, str):
            return rendered_page_body.encode("utf-8")
        return json.dumps(rendered_page_body, ensure_ascii=False).encode("utf-8")

    eff_max_pages = max_pages_override if max_pages_override is not None else src_dto.max_pages
    eff_max_rows = max_rows_override if max_rows_override is not None else src_dto.max_rows
    eff_max_retries = max_retries_override if max_retries_override is not None else src_dto.max_retries
    eff_backoff = float(retry_backoff_base) if retry_backoff_base is not None else (0.02 if opener is not None else 0.3)
    if eff_max_pages <= 1:
        eff_concurrency = 1
    elif concurrency_override is not None:
        eff_concurrency = max(1, min(int(concurrency_override), 20))
    else:
        eff_concurrency = src_dto.concurrency

    cursor_seq_lock = threading.Lock()
    cursor_seq_counter = 0

    def _estimate_seq_and_label(page_params: dict[str, Any]) -> tuple[int, str]:
        nonlocal cursor_seq_counter
        mode_val = str(src_dto.pagination_mode)
        if mode_val == PaginationMode.PAGE:
            pno = int(page_params.get(src_dto.page_param, start_page))
            return max(1, pno - start_page + 1), f"Trang {pno}"
        if mode_val == PaginationMode.OFFSET:
            off = int(page_params.get(src_dto.offset_param, 0))
            return max(1, (off // max(1, eff_page_size)) + 1), f"Offset {off}"
        if mode_val == PaginationMode.CURSOR:
            with cursor_seq_lock:
                cursor_seq_counter += 1
                s_no = cursor_seq_counter
            return s_no, f"Cursor #{s_no}"
        return 1, "Trang 1"

    def _refresh_auth_after_401(seen_gen: int) -> None:
        nonlocal cur_auth_headers, cur_auth_query, cur_token_gen
        with reauth_lock:
            if cur_token_gen != seen_gen:
                return
            clear_connector_token_cache(int(connector_id))
            new_hdrs, new_qry = _resolve_connector_auth_cached(
                db_url_key=db_url_key,
                connector_id=int(connector_id),
                row_version=row_version,
                auth_type=auth_type,
                auth_cfg=auth_cfg,
                default_headers=default_headers,
                opener=_get_worker_opener(),
                timeout_sec=timeout_sec,
                allow_private_net=allow_private_net,
                allow_loopback_for_test=allow_loopback_for_test,
                resolver=resolver,
                force_refresh=True,
            )
            cur_auth_headers = new_hdrs
            cur_auth_query = new_qry
            cur_token_gen += 1

    def _fetch_one_page(page_params: dict[str, Any]) -> PageFetchEnvelope:
        if cancel_check is not None and cancel_check():
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Tiến trình đã được người dùng chủ động dừng.",
                details={"user_cancelled": True},
            )
        seq_est, prov_label = _estimate_seq_and_label(page_params)
        query_page_part = page_params if effective_pag_loc == "QUERY" else {}
        base_q_map = rendered_base_query if isinstance(rendered_base_query, Mapping) else {}
        page_body_bytes = _build_page_body_bytes(page_params)
        safe_body_json = _build_redacted_body_text(page_body_bytes)
        safe_req_url = _build_redacted_relative_url(rendered_ep, base_q_map, query_page_part, cur_auth_query)
        created_ts = utc_now_naive()
        t_start = time.perf_counter()

        if on_request_attempt is not None:
            on_request_attempt(
                {
                    "seq_no": seq_est,
                    "page_label": prov_label,
                    "http_method": src_dto.method,
                    "request_url": safe_req_url,
                    "request_body_json": safe_body_json,
                    "http_status": None,
                    "attempt_count": 1,
                    "rows_returned": 0,
                    "elapsed_ms": 0,
                    "stop_reason": "Đang gọi API...",
                    "error_message": None,
                    "status": "CALLING",
                    "created_at": created_ts,
                }
            )

        total_attempts_acc = 0
        refreshed_401 = False

        while True:
            with reauth_lock:
                active_hdrs = dict(cur_auth_headers)
                active_qry = dict(cur_auth_query)
                used_gen = cur_token_gen

            merged_query: dict[str, Any] = {
                **base_q_map,
                **query_page_part,
                **active_qry,
            }
            full_url = _join_url_and_query(base_url, rendered_ep, merged_query)
            req_headers: dict[str, str] = {"Accept": "application/json", **default_headers, **active_hdrs}
            if needs_json_ct:
                req_headers.setdefault("Content-Type", "application/json; charset=utf-8")

            def _notify_retry(
                retry_no: int,
                max_ret: int,
                err_lbl: str,
                last_st: int | None,
                base_attempts: int = total_attempts_acc,
            ) -> None:
                if cancel_check is not None and cancel_check():
                    raise ServiceError(
                        ErrorCode.VALIDATION_ERROR,
                        "Tiến trình đã được người dùng chủ động dừng.",
                        details={"user_cancelled": True},
                    )
                if on_request_attempt is not None:
                    on_request_attempt(
                        {
                            "seq_no": seq_est,
                            "page_label": prov_label,
                            "http_method": src_dto.method,
                            "request_url": safe_req_url,
                            "request_body_json": safe_body_json,
                            "http_status": last_st,
                            "attempt_count": base_attempts + retry_no + 1,
                            "rows_returned": 0,
                            "elapsed_ms": int((time.perf_counter() - t_start) * 1000),
                            "stop_reason": f"Đang thử lại {retry_no}/{max_ret}...",
                            "error_message": f"Đang thử lại lần {retry_no}/{max_ret} (lỗi trước: {err_lbl})",
                            "status": "RETRYING",
                            "created_at": created_ts,
                        }
                    )

            try:
                status_code, _, parsed_json, sub_attempts, retry_note = _execute_http_json_with_retry(
                    _get_worker_opener(),
                    url=full_url,
                    method=src_dto.method,
                    headers=req_headers,
                    body_bytes=page_body_bytes,
                    timeout_sec=timeout_sec,
                    allow_private_net=allow_private_net,
                    allow_loopback_for_test=allow_loopback_for_test,
                    resolver=resolver,
                    max_retries=eff_max_retries,
                    retry_backoff_base=eff_backoff,
                    on_retry=_notify_retry,
                )
                total_attempts_acc += sub_attempts
                elapsed_ms = int((time.perf_counter() - t_start) * 1000)
                notes: list[str] = []
                if refreshed_401:
                    notes.append("Làm mới token tự động sau HTTP 401 thành công")
                if retry_note:
                    notes.append(retry_note)
                return PageFetchEnvelope(
                    payload=parsed_json,
                    meta={
                        "http_method": src_dto.method,
                        "request_url": safe_req_url,
                        "request_body_json": safe_body_json,
                        "http_status": status_code,
                        "attempt_count": total_attempts_acc,
                        "elapsed_ms": elapsed_ms,
                        "error_message": "; ".join(notes) if notes else None,
                        "status": "DONE",
                        "created_at": created_ts,
                    },
                )
            except ServiceError as exc:
                sub_att = int(exc.details.get("attempt_count", 1)) if isinstance(exc.details, Mapping) else 1
                total_attempts_acc += sub_att
                http_st = exc.details.get("http_status") if isinstance(exc.details, Mapping) else None

                # Reactive 401 Token Refresh (tối đa 1 lần cho mỗi trang)
                if is_refreshable_auth and not refreshed_401 and http_st == 401:
                    refreshed_401 = True
                    if on_request_attempt is not None:
                        on_request_attempt(
                            {
                                "seq_no": seq_est,
                                "page_label": prov_label,
                                "http_method": src_dto.method,
                                "request_url": safe_req_url,
                                "request_body_json": safe_body_json,
                                "http_status": 401,
                                "attempt_count": total_attempts_acc + 1,
                                "rows_returned": 0,
                                "elapsed_ms": int((time.perf_counter() - t_start) * 1000),
                                "stop_reason": "Token hết hạn (HTTP 401), đang xin lại token...",
                                "error_message": "Nhận HTTP 401, đang tự động xin lại token mới và thử lại",
                                "status": "RETRYING",
                                "created_at": created_ts,
                            }
                        )
                    _refresh_auth_after_401(used_gen)
                    continue

                elapsed_ms = int((time.perf_counter() - t_start) * 1000)
                failed_trace: dict[str, Any] = {
                    "seq_no": seq_est,
                    "page_label": prov_label,
                    "http_method": src_dto.method,
                    "request_url": safe_req_url,
                    "request_body_json": safe_body_json,
                    "http_status": int(http_st) if isinstance(http_st, int) else None,
                    "attempt_count": total_attempts_acc,
                    "rows_returned": 0,
                    "elapsed_ms": elapsed_ms,
                    "stop_reason": (
                        f"Lỗi sau {total_attempts_acc} lần gọi (dừng)"
                        if total_attempts_acc > 1
                        else "Lỗi gọi API (dừng)"
                    ),
                    "error_message": exc.message[:1000],
                    "status": "FAILED",
                    "created_at": created_ts,
                }
                err_details = dict(exc.details) if isinstance(exc.details, Mapping) else {}
                err_details["failed_trace"] = failed_trace
                exc.details = err_details
                raise

    collected_ordered_traces: list[dict[str, Any]] = []
    last_known_tp: int | None = None
    last_known_tr: int | None = None

    def _handle_ordered_page_event(trace_item: dict[str, Any]) -> None:
        nonlocal last_known_tp, last_known_tr
        if trace_item.get("total_pages_hint") is not None:
            last_known_tp = int(trace_item["total_pages_hint"])
        if trace_item.get("total_records_hint") is not None:
            last_known_tr = int(trace_item["total_records_hint"])
        _append_capped_trace(collected_ordered_traces, trace_item)
        if on_page_event is not None:
            on_page_event(trace_item)

    try:
        return collect_paginated_records(
            _fetch_one_page,
            mode=str(src_dto.pagination_mode),  # type: ignore[arg-type]
            records_json_path=src_dto.records_json_path,
            page_param=src_dto.page_param,
            page_size_param=eff_page_size_param,
            offset_param=src_dto.offset_param,
            limit_param=eff_limit_param,
            cursor_param=src_dto.cursor_param,
            next_cursor_json_path=src_dto.next_cursor_json_path,
            page_size=eff_page_size,
            start_page=start_page,
            max_pages=eff_max_pages,
            max_rows=eff_max_rows,
            concurrency=eff_concurrency,
            on_page_progress=on_page_progress,
            on_page_event=_handle_ordered_page_event,
        )
    except ServiceError as exc:
        err_det = dict(exc.details) if isinstance(exc.details, Mapping) else {}
        failed_tr = err_det.pop("failed_trace", None)
        if isinstance(failed_tr, Mapping):
            ordered_fail = dict(failed_tr)
            next_seq = int(collected_ordered_traces[-1]["seq_no"]) + 1 if collected_ordered_traces else 1
            ordered_fail["seq_no"] = next_seq
            if (
                last_known_tp
                and ordered_fail.get("page_label", "").startswith("Trang ")
                and "/" not in str(ordered_fail.get("page_label"))
            ):
                ordered_fail["page_label"] = f"{ordered_fail['page_label']} / {last_known_tp}"
            ordered_fail["total_pages_hint"] = last_known_tp
            ordered_fail["total_records_hint"] = last_known_tr
            _append_capped_trace(collected_ordered_traces, ordered_fail)
            if on_page_event is not None:
                on_page_event(ordered_fail)
        err_det["page_traces"] = list(collected_ordered_traces)
        err_det["pages_fetched"] = int(collected_ordered_traces[-1]["seq_no"]) if collected_ordered_traces else 0
        err_det["total_pages_hint"] = last_known_tp
        err_det["total_records_hint"] = last_known_tr
        exc.details = err_det
        raise
    except ValueError as exc:
        raise ServiceError(
            ErrorCode.API_FETCH_FAILED,
            str(exc),
            details={
                "page_traces": list(collected_ordered_traces),
                "pages_fetched": (int(collected_ordered_traces[-1]["seq_no"]) if collected_ordered_traces else 0),
                "total_pages_hint": last_known_tp,
                "total_records_hint": last_known_tr,
            },
        ) from exc


# ---------------------------------------------------------------------------
# Public @service API
# ---------------------------------------------------------------------------


@service
@requires_menu("integrations")
def list_api_connectors(
    ctx: Ctx,
    *,
    q: str | None = None,
    include_inactive: bool = True,
) -> list[dict[str, Any]]:
    """Liệt kê danh sách REST API Connector (đã che hoàn toàn secret)."""
    _ = ctx
    engine = get_recon_engine()
    with engine.connect() as conn:
        stmt = select(recon_api_connector).order_by(recon_api_connector.c.CODE.asc())
        if not include_inactive:
            stmt = stmt.where(recon_api_connector.c.IS_ACTIVE == "Y")
        rows = conn.execute(stmt).mappings().all()

    items = [_serialize_connector_row(r) for r in rows]
    if q and q.strip():
        kw = q.strip().lower()
        items = [
            it for it in items if kw in it["code"].lower() or kw in it["name"].lower() or kw in it["base_url"].lower()
        ]
    return items


@service
@requires_menu("integrations")
def get_api_connector(ctx: Ctx, connector_id: int) -> dict[str, Any]:
    """Lấy thông tin chi tiết một REST API Connector (không trả secret gốc/mã hóa)."""
    _ = ctx
    engine = get_recon_engine()
    with engine.connect() as conn:
        row = load_connector_or_404(conn, connector_id)
        return _serialize_connector_row(row)


@service
@requires_menu("integrations")
def create_api_connector(
    ctx: Ctx,
    payload: ApiConnectorCreateDTO | Mapping[str, Any],
) -> dict[str, Any]:
    """Tạo mới REST API Connector, mã hóa Fernet cho AUTH_CONFIG_ENC và ghi RECON_AUDIT_LOG."""
    engine = get_recon_engine()
    _require_integration_editor(ctx, engine)
    dto = payload if isinstance(payload, ApiConnectorCreateDTO) else ApiConnectorCreateDTO.model_validate(dict(payload))

    if dto.allow_private_net:
        _require_admin_for_private_net(ctx, engine)

    enc_auth = _encrypt_auth_config(dto.auth_config)
    now = utc_now_naive()

    try:
        with engine.begin() as conn:
            dup = conn.execute(select(recon_api_connector.c.ID).where(recon_api_connector.c.CODE == dto.code)).first()
            if dup is not None:
                raise ServiceError(
                    ErrorCode.API_CONNECTOR_CODE_EXISTS,
                    f"Mã kết nối API '{dto.code}' đã tồn tại.",
                )

            res = conn.execute(
                recon_api_connector.insert().values(
                    CODE=dto.code,
                    NAME=dto.name,
                    BASE_URL=dto.base_url,
                    AUTH_TYPE=str(dto.auth_type),
                    AUTH_CONFIG_ENC=enc_auth,
                    DEFAULT_HEADERS_JSON=dto.default_headers or None,
                    TIMEOUT_SEC=dto.timeout_sec,
                    VERIFY_SSL="Y" if dto.verify_ssl else "N",
                    ALLOW_PRIVATE_NET="Y" if dto.allow_private_net else "N",
                    IS_ACTIVE="Y" if dto.is_active else "N",
                    CREATED_BY=ctx.username,
                    CREATED_AT=now,
                    UPDATED_BY=ctx.username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            conn_id = pk_from_insert(res)
            created_row = load_connector_or_404(conn, conn_id)
            serialized = _serialize_connector_row(created_row)

            write_audit_log(
                conn,
                "RECON_API_CONNECTOR",
                conn_id,
                "CREATE",
                ctx.username,
                new_data=serialized,
                now=now,
            )
            return serialized
    except IntegrityError as exc:
        err_low = str(exc).lower()
        if "uq_recon_api_conn_code" in err_low or "unique" in err_low or "recon_api_connector.code" in err_low:
            raise ServiceError(
                ErrorCode.API_CONNECTOR_CODE_EXISTS,
                f"Mã kết nối API '{dto.code}' đã tồn tại.",
            ) from exc
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Ràng buộc dữ liệu kết nối API không hợp lệ: {exc}",
        ) from exc


@service
@requires_menu("integrations")
def update_api_connector(
    ctx: Ctx,
    connector_id: int,
    payload: ApiConnectorUpdateDTO | Mapping[str, Any],
) -> dict[str, Any]:
    """Cập nhật REST API Connector kèm kiểm soát ROW_VERSION, quyền ALLOW_PRIVATE_NET & audit log."""
    engine = get_recon_engine()
    _require_integration_editor(ctx, engine)
    dto = payload if isinstance(payload, ApiConnectorUpdateDTO) else ApiConnectorUpdateDTO.model_validate(dict(payload))
    now = utc_now_naive()

    with engine.begin() as conn:
        existing = load_connector_or_404(conn, connector_id)
        old_serialized = _serialize_connector_row(existing)
        current_ver = int(existing["ROW_VERSION"] or 1)
        if dto.expected_row_version is not None and dto.expected_row_version != current_ver:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu kết nối API đã được người khác cập nhật, vui lòng tải lại trước khi lưu.",
            )

        existing_priv = str(existing["ALLOW_PRIVATE_NET"]).upper() == "Y"
        next_priv = dto.allow_private_net if dto.allow_private_net is not None else existing_priv

        # Mọi thao tác cập nhật trên kết nối có ALLOW_PRIVATE_NET='Y' (hiện tại hoặc mới bật) đều yêu cầu ADMIN
        if next_priv or existing_priv:
            _require_admin_for_private_net(ctx, engine)

        eff_auth_type = (
            ApiAuthType(str(dto.auth_type)) if dto.auth_type is not None else ApiAuthType(str(existing["AUTH_TYPE"]))
        )

        if eff_auth_type == ApiAuthType.NONE:
            next_auth_enc: str | None = None
        elif dto.auth_config is not None:
            existing_cfg = _decrypt_auth_config(existing["AUTH_CONFIG_ENC"])
            merged_cfg = _merge_partial_auth_config(existing_cfg, dto.auth_config)
            try:
                merged_cfg.validate_for_auth_type(eff_auth_type)
            except ValueError as exc:
                raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc
            next_auth_enc = _encrypt_auth_config(merged_cfg)
        else:
            existing_cfg = _decrypt_auth_config(existing["AUTH_CONFIG_ENC"])
            if existing_cfg is None:
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    f"Phương thức xác thực '{eff_auth_type}' yêu cầu nhập thông tin bí mật xác thực.",
                )
            try:
                existing_cfg.validate_for_auth_type(eff_auth_type)
            except ValueError as exc:
                raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc
            next_auth_enc = existing["AUTH_CONFIG_ENC"]

        upd_values: dict[str, Any] = {
            "NAME": dto.name if dto.name is not None else existing["NAME"],
            "BASE_URL": dto.base_url if dto.base_url is not None else existing["BASE_URL"],
            "AUTH_TYPE": str(eff_auth_type),
            "AUTH_CONFIG_ENC": next_auth_enc,
            "DEFAULT_HEADERS_JSON": (
                (dto.default_headers or None) if dto.default_headers is not None else existing["DEFAULT_HEADERS_JSON"]
            ),
            "TIMEOUT_SEC": (dto.timeout_sec if dto.timeout_sec is not None else int(existing["TIMEOUT_SEC"])),
            "VERIFY_SSL": (("Y" if dto.verify_ssl else "N") if dto.verify_ssl is not None else existing["VERIFY_SSL"]),
            "ALLOW_PRIVATE_NET": "Y" if next_priv else "N",
            "IS_ACTIVE": (("Y" if dto.is_active else "N") if dto.is_active is not None else existing["IS_ACTIVE"]),
            "UPDATED_BY": ctx.username,
            "UPDATED_AT": now,
            "ROW_VERSION": current_ver + 1,
        }

        res_upd = conn.execute(
            recon_api_connector.update()
            .where(
                recon_api_connector.c.ID == int(connector_id),
                recon_api_connector.c.ROW_VERSION == current_ver,
            )
            .values(**upd_values)
        )
        if res_upd.rowcount != 1:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu kết nối API đã thay đổi đồng thời, vui lòng tải lại.",
            )

        updated_row = load_connector_or_404(conn, connector_id)
        new_serialized = _serialize_connector_row(updated_row)

        write_audit_log(
            conn,
            "RECON_API_CONNECTOR",
            int(connector_id),
            "UPDATE",
            ctx.username,
            old_data=old_serialized,
            new_data=new_serialized,
            now=now,
        )
    clear_connector_token_cache(int(connector_id))
    return new_serialized


@service
@requires_menu("integrations")
def test_api_connector(
    ctx: Ctx,
    connector_id: int,
    *,
    endpoint_path: str = "/",
    method: Literal["GET", "POST"] = "GET",
    allow_loopback_for_test: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
    resolver: ResolverFn | None = None,
) -> dict[str, Any]:
    """Kiểm tra kết nối trực tiếp tới REST API Connector (có kiểm soát SSRF & xác thực)."""
    engine = get_recon_engine()
    _require_integration_editor(ctx, engine)

    with engine.connect() as conn:
        conn_row = load_connector_or_404(conn, connector_id)

    base_url = str(conn_row["BASE_URL"])
    auth_type = ApiAuthType(str(conn_row["AUTH_TYPE"]))
    auth_cfg = _decrypt_auth_config(conn_row["AUTH_CONFIG_ENC"])
    raw_default_headers = conn_row["DEFAULT_HEADERS_JSON"]
    default_headers = (
        {str(k): str(v) for k, v in raw_default_headers.items()} if isinstance(raw_default_headers, Mapping) else {}
    )
    timeout_sec = min(int(conn_row["TIMEOUT_SEC"] or 30), 30)
    verify_ssl = str(conn_row["VERIFY_SSL"]).upper() == "Y"
    allow_private_net = str(conn_row["ALLOW_PRIVATE_NET"]).upper() == "Y"

    src_probe = RestApiSourceConfigDTO(endpoint_path=endpoint_path, method=method)
    eff_opener = opener or _build_default_opener(
        verify_ssl=verify_ssl,
        allow_private_net=allow_private_net,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
    )

    t0 = time.perf_counter()
    try:
        validate_url(
            base_url,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=allow_loopback_for_test,
            resolver=resolver,
        )
    except SSRFViolationError as exc:
        raise ServiceError(ErrorCode.SSRF_BLOCKED, str(exc)) from exc

    auth_headers, auth_query, auth_meta = _resolve_connector_auth_detailed(
        auth_type,
        auth_cfg,
        default_headers=default_headers,
        opener=eff_opener,
        timeout_sec=timeout_sec,
        allow_private_net=allow_private_net,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
    )

    is_token_exchange_auth = auth_type in (ApiAuthType.OAUTH2_CLIENT_CREDENTIALS, ApiAuthType.SESSION_TOKEN)
    auth_endpoint_url = (
        auth_cfg.token_url
        if (auth_type == ApiAuthType.OAUTH2_CLIENT_CREDENTIALS and auth_cfg)
        else (auth_cfg.login_url if (auth_type == ApiAuthType.SESSION_TOKEN and auth_cfg) else None)
    )
    resolved_tok_path = auth_meta.get("resolved_token_path") if isinstance(auth_meta, Mapping) else None

    is_root_probe = src_probe.endpoint_path == "/"
    if is_root_probe and is_token_exchange_auth and auth_endpoint_url:
        base_sp = urllib.parse.urlsplit(base_url)
        tok_sp = urllib.parse.urlsplit(auth_endpoint_url)
        if (base_sp.scheme.lower(), base_sp.netloc.lower()) == (tok_sp.scheme.lower(), tok_sp.netloc.lower()):
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            return {
                "connector_id": int(connector_id),
                "status_code": 200,
                "elapsed_ms": elapsed_ms,
                "oauth_token_verified": True,
                "resolved_token_path": resolved_tok_path,
            }

    target_url = _join_url_and_query(base_url, src_probe.endpoint_path, auth_query)
    try:
        status_code, _ = _execute_http_json(
            eff_opener,
            url=target_url,
            method=src_probe.method,
            headers={"Accept": "application/json", **default_headers, **auth_headers},
            body_bytes=None,
            timeout_sec=timeout_sec,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=allow_loopback_for_test,
            resolver=resolver,
        )
    except ServiceError as exc:
        http_st = exc.details.get("http_status") if isinstance(exc.details, Mapping) else None
        is_non_json_root = is_root_probe and "không phải JSON hợp lệ" in exc.message
        is_harmless_root_status = http_st in (301, 302, 303, 307, 308, 404, 405)
        if (
            is_root_probe
            and is_token_exchange_auth
            and exc.code == ErrorCode.API_FETCH_FAILED
            and (is_harmless_root_status or is_non_json_root)
        ):
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            return {
                "connector_id": int(connector_id),
                "status_code": 200,
                "elapsed_ms": elapsed_ms,
                "oauth_token_verified": True,
                "resolved_token_path": resolved_tok_path,
            }
        if is_root_probe and exc.code == ErrorCode.API_FETCH_FAILED and (is_harmless_root_status or is_non_json_root):
            raise ServiceError(
                ErrorCode.API_FETCH_FAILED,
                f"{exc.message} Gợi ý: đường dẫn gốc '/' thường chuyển hướng sang trang web (302) hoặc không trả JSON; "
                "hãy nhập đường dẫn GET trả về JSON vào ô 'Đường dẫn thử kết nối' hoặc sang tab 'Luồng tích hợp' bấm 'Khám phá & Tự tạo Dataset'.",
                details=dict(exc.details) if isinstance(exc.details, Mapping) else None,
            ) from exc
        raise
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    return {
        "connector_id": int(connector_id),
        "status_code": status_code,
        "elapsed_ms": elapsed_ms,
        "resolved_token_path": resolved_tok_path,
    }


test_api_connector.__test__ = False  # type: ignore[attr-defined]


def fetch_connector_single_raw_page(
    connector_id: int,
    source_config: RestApiSourceConfigDTO | Mapping[str, Any],
    *,
    template_vars: Mapping[str, str] | None = None,
    allow_loopback_for_test: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
    resolver: ResolverFn | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Gọi 1 trang dữ liệu từ Connector và trả nguyên bản JSON kết quả (phục vụ Modal Xem JSON gốc)."""
    eng = engine if engine is not None else get_recon_engine()
    src_dto = (
        source_config
        if isinstance(source_config, RestApiSourceConfigDTO)
        else RestApiSourceConfigDTO.model_validate(dict(source_config))
    )
    with eng.connect() as conn:
        conn_row = load_connector_or_404(conn, connector_id)

    base_url = str(conn_row["BASE_URL"])
    auth_type = ApiAuthType(str(conn_row["AUTH_TYPE"]))
    auth_cfg = _decrypt_auth_config(conn_row["AUTH_CONFIG_ENC"])
    raw_default_headers = conn_row["DEFAULT_HEADERS_JSON"]
    default_headers = (
        {str(k): str(v) for k, v in raw_default_headers.items()} if isinstance(raw_default_headers, Mapping) else {}
    )
    timeout_sec = min(int(conn_row["TIMEOUT_SEC"] or 30), 30)
    verify_ssl = str(conn_row["VERIFY_SSL"]).upper() == "Y"
    allow_private_net = str(conn_row["ALLOW_PRIVATE_NET"]).upper() == "Y"

    eff_opener = opener or _build_default_opener(
        verify_ssl=verify_ssl,
        allow_private_net=allow_private_net,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
    )

    t0 = time.perf_counter()
    row_version = int(conn_row["ROW_VERSION"] or 1)
    db_url_key = str(eng.url)
    auth_headers, auth_query = _resolve_connector_auth_cached(
        db_url_key=db_url_key,
        connector_id=int(connector_id),
        row_version=row_version,
        auth_type=auth_type,
        auth_cfg=auth_cfg,
        default_headers=default_headers,
        opener=eff_opener,
        timeout_sec=timeout_sec,
        allow_private_net=allow_private_net,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
    )

    _, explicit_preview_ps = extract_explicit_payload_page_size(
        src_dto.body_template if src_dto.method == "POST" else src_dto.query_params,
        src_dto.size_param,
    )
    eff_preview_ps = explicit_preview_ps if explicit_preview_ps is not None else src_dto.page_size
    vars_map = dict(template_vars or {})
    vars_map.setdefault("page", "1")
    vars_map.setdefault("page_size", str(eff_preview_ps))
    vars_map.setdefault("limit", str(eff_preview_ps))
    vars_map.setdefault("offset", "0")

    rendered_ep = str(render_template_vars(src_dto.endpoint_path, vars_map))
    rendered_query = render_template_vars(src_dto.query_params, vars_map)
    rendered_body = render_template_vars(src_dto.body_template, vars_map)

    body_bytes: bytes | None = None
    if src_dto.method == "POST" and rendered_body is not None:
        body_bytes = (
            rendered_body.encode("utf-8")
            if isinstance(rendered_body, str)
            else json.dumps(rendered_body, ensure_ascii=False).encode("utf-8")
        )

    def _call_single(hdrs_auth: Mapping[str, str], qry_auth: Mapping[str, str]) -> tuple[str, int, Any]:
        r_hdrs: dict[str, str] = {"Accept": "application/json", **default_headers, **hdrs_auth}
        if src_dto.method == "POST" and rendered_body is not None:
            r_hdrs.setdefault("Content-Type", "application/json; charset=utf-8")
        m_query = {
            **(rendered_query if isinstance(rendered_query, Mapping) else {}),
            **qry_auth,
        }
        f_url = _join_url_and_query(base_url, rendered_ep, m_query)
        st, parsed_j = _execute_http_json(
            eff_opener,
            url=f_url,
            method=src_dto.method,
            headers=r_hdrs,
            body_bytes=body_bytes,
            timeout_sec=timeout_sec,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=allow_loopback_for_test,
            resolver=resolver,
        )
        return f_url, st, parsed_j

    try:
        full_url, status_code, raw_json = _call_single(auth_headers, auth_query)
    except ServiceError as exc:
        http_st = exc.details.get("http_status") if isinstance(exc.details, Mapping) else None
        if auth_type in (ApiAuthType.OAUTH2_CLIENT_CREDENTIALS, ApiAuthType.SESSION_TOKEN) and http_st == 401:
            clear_connector_token_cache(int(connector_id))
            auth_headers, auth_query = _resolve_connector_auth_cached(
                db_url_key=db_url_key,
                connector_id=int(connector_id),
                row_version=row_version,
                auth_type=auth_type,
                auth_cfg=auth_cfg,
                default_headers=default_headers,
                opener=eff_opener,
                timeout_sec=timeout_sec,
                allow_private_net=allow_private_net,
                allow_loopback_for_test=allow_loopback_for_test,
                resolver=resolver,
                force_refresh=True,
            )
            full_url, status_code, raw_json = _call_single(auth_headers, auth_query)
        else:
            raise
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return {
        "target_url": full_url,
        "method": src_dto.method,
        "status_code": status_code,
        "elapsed_ms": elapsed_ms,
        "payload": raw_json,
    }


@service
@requires_menu("integrations")
def inspect_api_connector_json(
    ctx: Ctx,
    *,
    connector_id: int | None = None,
    draft_payload: Mapping[str, Any] | None = None,
    endpoint_path: str = "/",
    allow_loopback_for_test: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
    resolver: ResolverFn | None = None,
) -> dict[str, Any]:
    """Gọi thử Connector (đã lưu hoặc nháp trên màn hình) và trả cấu trúc JSON phản hồi đã che secret + danh sách đường dẫn Token ứng viên."""
    engine = get_recon_engine()
    _require_integration_editor(ctx, engine)

    existing_row: Any = None
    if connector_id is not None:
        with engine.connect() as conn:
            existing_row = load_connector_or_404(conn, int(connector_id))

    if draft_payload is not None:
        raw_d = dict(draft_payload)
        base_url = str(raw_d.get("base_url") or (existing_row["BASE_URL"] if existing_row else "")).strip()
        auth_type = ApiAuthType(str(raw_d.get("auth_type") or (existing_row["AUTH_TYPE"] if existing_row else "NONE")))
        raw_hdrs = raw_d.get("default_headers")
        if isinstance(raw_hdrs, Mapping):
            from app.schemas.integration import _validate_default_headers

            default_headers = _validate_default_headers({str(k): str(v) for k, v in raw_hdrs.items()})
        elif existing_row is not None and isinstance(existing_row["DEFAULT_HEADERS_JSON"], Mapping):
            default_headers = {str(k): str(v) for k, v in existing_row["DEFAULT_HEADERS_JSON"].items()}
        else:
            default_headers = {}

        timeout_sec = min(
            int(raw_d.get("timeout_sec") or (existing_row["TIMEOUT_SEC"] if existing_row else 30) or 30), 30
        )
        verify_ssl = bool(
            raw_d["verify_ssl"]
            if "verify_ssl" in raw_d and raw_d["verify_ssl"] is not None
            else (str(existing_row["VERIFY_SSL"]).upper() == "Y" if existing_row else True)
        )
        allow_private_net = bool(
            raw_d["allow_private_net"]
            if "allow_private_net" in raw_d and raw_d["allow_private_net"] is not None
            else (str(existing_row["ALLOW_PRIVATE_NET"]).upper() == "Y" if existing_row else False)
        )
        existing_cfg = _decrypt_auth_config(existing_row["AUTH_CONFIG_ENC"]) if existing_row else None
        inc_auth = raw_d.get("auth_config")
        if auth_type == ApiAuthType.NONE:
            auth_cfg = None
        elif isinstance(inc_auth, Mapping):
            inc_model = ApiAuthSecretConfig.model_validate(dict(inc_auth))
            auth_cfg = _merge_partial_auth_config(existing_cfg, inc_model) if existing_cfg else inc_model
        else:
            auth_cfg = existing_cfg
    elif existing_row is not None:
        base_url = str(existing_row["BASE_URL"])
        auth_type = ApiAuthType(str(existing_row["AUTH_TYPE"]))
        auth_cfg = _decrypt_auth_config(existing_row["AUTH_CONFIG_ENC"])
        raw_default_headers = existing_row["DEFAULT_HEADERS_JSON"]
        default_headers = (
            {str(k): str(v) for k, v in raw_default_headers.items()} if isinstance(raw_default_headers, Mapping) else {}
        )
        timeout_sec = min(int(existing_row["TIMEOUT_SEC"] or 30), 30)
        verify_ssl = str(existing_row["VERIFY_SSL"]).upper() == "Y"
        allow_private_net = str(existing_row["ALLOW_PRIVATE_NET"]).upper() == "Y"
    else:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Vui lòng nhập cấu hình hoặc chọn kết nối API để gọi thử.")

    if allow_private_net or (existing_row is not None and str(existing_row["ALLOW_PRIVATE_NET"]).upper() == "Y"):
        _require_admin_for_private_net(ctx, engine)

    if not base_url:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Vui lòng nhập Địa chỉ gốc (BASE_URL).")

    src_probe = RestApiSourceConfigDTO(endpoint_path=endpoint_path or "/", method="GET")
    eff_opener = opener or _build_default_opener(
        verify_ssl=verify_ssl,
        allow_private_net=allow_private_net,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
    )

    t0 = time.perf_counter()
    try:
        validate_url(
            base_url,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=allow_loopback_for_test,
            resolver=resolver,
        )
    except SSRFViolationError as exc:
        raise ServiceError(ErrorCode.SSRF_BLOCKED, str(exc)) from exc

    try:
        auth_headers, auth_query, auth_meta = _resolve_connector_auth_detailed(
            auth_type,
            auth_cfg,
            default_headers=default_headers,
            opener=eff_opener,
            timeout_sec=timeout_sec,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=allow_loopback_for_test,
            resolver=resolver,
        )
    except ValueError as exc:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc

    # Nếu đang ở đường dẫn gốc '/' của kết nối OAuth2 / SESSION_TOKEN: trả ngay JSON kết quả của chính API lấy Token!
    if src_probe.endpoint_path == "/" and auth_meta is not None:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        masked_obj = mask_secrets_in_json_preview(
            auth_meta.get("raw_payload"),
            extracted_token=str(auth_meta.get("extracted_token") or ""),
        )
        formatted = json.dumps(masked_obj, ensure_ascii=False, indent=2, default=str)
        return {
            "target_url": str(auth_meta.get("auth_url") or base_url),
            "status_code": int(auth_meta.get("status_code") or 200),
            "elapsed_ms": elapsed_ms,
            "auth_type": str(auth_type),
            "resolved_token_path": auth_meta.get("resolved_token_path"),
            "token_candidates": auth_meta.get("token_candidates") or [],
            "json_text": formatted[:65536],
        }

    target_url = _join_url_and_query(base_url, src_probe.endpoint_path, auth_query)
    status_code, resp_payload = _execute_http_json(
        eff_opener,
        url=target_url,
        method="GET",
        headers={"Accept": "application/json", **default_headers, **auth_headers},
        body_bytes=None,
        timeout_sec=timeout_sec,
        allow_private_net=allow_private_net,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
    )
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    masked_resp = mask_secrets_in_json_preview(resp_payload)
    formatted_resp = json.dumps(masked_resp, ensure_ascii=False, indent=2, default=str)
    return {
        "target_url": target_url,
        "status_code": status_code,
        "elapsed_ms": elapsed_ms,
        "auth_type": str(auth_type),
        "resolved_token_path": auth_meta.get("resolved_token_path") if isinstance(auth_meta, Mapping) else None,
        "token_candidates": (auth_meta.get("token_candidates") or []) if isinstance(auth_meta, Mapping) else [],
        "json_text": formatted_resp[:65536],
    }
