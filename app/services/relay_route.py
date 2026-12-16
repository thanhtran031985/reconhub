"""Service quản trị Tuyến trung chuyển Message API bất đồng bộ (`RECON_RELAY_ROUTE`, task 1014)."""

from __future__ import annotations

import json
import secrets
from collections.abc import Mapping
from typing import Any, Literal

from sqlalchemy import Connection, Engine, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.core.audit import write_audit_log
from app.core.config import get_relay_public_base_url, get_settings
from app.core.context import Ctx
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.time import to_iso, utc_now_naive
from app.db.engine import get_recon_engine
from app.db.helpers import pk_from_insert
from app.db.metadata import recon_api_connector, recon_relay_route
from app.engine.ssrf_guard import ResolverFn, SSRFViolationError, validate_url
from app.engine.webhook_payload import validate_payload_template
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.relay import (
    DEFAULT_A_SIGNATURE_HEADER,
    DEFAULT_A_TIMESTAMP_HEADER,
    DEFAULT_MAX_PAYLOAD_BYTES,
    RelayRouteCreate,
    RelayRouteUpdate,
    validate_http_header_name,
)
from app.services import service
from app.services.api_connector import load_connector_or_404
from app.services.perm import has_role, requires_menu
from app.services.relay_heartbeat import is_mock_loopback_allowed

_DEFAULT_MOCK_ROUTE_CODE = "MOCK_DEMO_B"


def generate_relay_secret(prefix: str = "rlsec") -> str:
    """Sinh khóa bí mật ngẫu nhiên chuẩn mật mã cho tuyến trung chuyển Message API."""
    clean_prefix = str(prefix or "rlsec").strip() or "rlsec"
    return f"{clean_prefix}_{secrets.token_urlsafe(32)}"


def _require_route_editor(ctx: Ctx, engine: Engine) -> None:
    if not has_role(ctx, "ADMIN", "TEMPLATE_OWNER", engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên (ADMIN) hoặc Chủ mẫu (TEMPLATE_OWNER) mới được quản trị tuyến trung chuyển API.",
        )


def _require_mock_operator(ctx: Ctx, engine: Engine) -> None:
    if not has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR", engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên (ADMIN), Chủ mẫu (TEMPLATE_OWNER) hoặc Vận hành (OPERATOR) mới được kích hoạt tuyến Mock.",
        )


def _encrypt_json_dict(data: Mapping[str, Any] | None) -> str | None:
    if not data:
        return None
    return encrypt_secret(json.dumps(dict(data), ensure_ascii=False))


def decrypt_json_dict(enc: Any) -> dict[str, Any]:
    """Giải mã JSON dict đã mã hóa Fernet một cách an toàn (trả `{}` nếu rỗng hoặc lỗi giải mã)."""
    if not enc:
        return {}
    try:
        raw = decrypt_secret(str(enc))
        if not raw:
            return {}
        loaded = json.loads(raw)
        return dict(loaded) if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def parse_str_list(raw: Any) -> list[str]:
    """Phân tích danh sách chuỗi từ list, chuỗi JSON hoặc chuỗi ngăn cách dòng."""
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item or "").strip()]
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            loaded = json.loads(text)
            if isinstance(loaded, list):
                return [str(item).strip() for item in loaded if str(item or "").strip()]
        except Exception:
            return [line.strip() for line in text.splitlines() if line.strip()]
    return []


def _serialize_allowlist(items: list[str] | None) -> str | None:
    if not items:
        return None
    return json.dumps(list(items), ensure_ascii=False)


def _extract_safe_auth_meta(
    auth_type: str,
    auth_config_enc: str | None,
    *,
    connector_code: str | None = None,
) -> tuple[bool, dict[str, Any]]:
    """Trích xuất metadata KHÔNG nhạy cảm của cấu hình xác thực (tuyệt đối không lộ secret)."""
    t_up = str(auth_type or "NONE").upper()
    meta: dict[str, Any] = {}
    if t_up == "CONNECTOR":
        if connector_code:
            meta["connector_code"] = connector_code
        return True, meta
    if t_up == "NONE" or not auth_config_enc:
        return False, meta

    cfg = decrypt_json_dict(auth_config_enc)
    if t_up == "API_KEY":
        meta["header_name"] = str(cfg.get("header_name") or "X-API-Key")
        return bool(cfg.get("api_key")), meta
    if t_up == "BEARER":
        return bool(cfg.get("token")), meta
    if t_up == "BASIC":
        if cfg.get("username"):
            meta["username"] = str(cfg["username"])
        return bool(cfg.get("password")), meta
    return False, meta


def _extract_custom_header_names(custom_headers_enc: str | None) -> list[str]:
    if not custom_headers_enc:
        return []
    loaded = decrypt_json_dict(custom_headers_enc)
    return sorted(str(k) for k in loaded.keys())


def build_route_curl_samples(
    route_row: Mapping[Any, Any],
    *,
    public_base_url: str | None = None,
) -> dict[str, str]:
    """Sinh các lệnh cURL mẫu an toàn (chỉ dùng placeholder, KHÔNG bao giờ nhúng secret thật)."""
    base = (public_base_url or get_relay_public_base_url()).strip().rstrip("/")
    code = str(route_row["CODE"])
    a_auth_mode = str(route_row.get("A_AUTH_MODE") or "HMAC_SHA256").upper()
    sig_header = str(route_row.get("A_SIGNATURE_HEADER") or DEFAULT_A_SIGNATURE_HEADER)
    ts_header = str(route_row.get("A_TIMESTAMP_HEADER") or DEFAULT_A_TIMESTAMP_HEADER)
    embed_mode = str(route_row.get("B_CALLBACK_EMBED_MODE") or "JSON_BODY").upper()
    cb_auth_mode = str(route_row.get("B_CALLBACK_AUTH_MODE") or "TOKEN_ONLY").upper()

    if a_auth_mode == "BEARER_TOKEN":
        a_auth_lines = ['  -H "Authorization: Bearer <A_SECRET>" \\']
    else:
        a_auth_lines = [
            f'  -H "{ts_header}: <UNIX_TIMESTAMP>" \\',
            f'  -H "{sig_header}: sha256=<HMAC_SHA256_HEX>" \\',
        ]

    curl_a_send = "\n".join(
        [
            f'curl -X POST "{base}/api/v1/relay/{code}" \\',
            '  -H "Content-Type: application/json" \\',
            '  -H "Idempotency-Key: idem-001" \\',
            *a_auth_lines,
            '  -d \'{"order_id":"ORD-001","amount":150000}\'',
        ]
    )

    curl_a_pull_lines = [f'curl -X GET "{base}/api/v1/relay/messages/<CORRELATION_ID>" \\']
    for idx, line in enumerate(a_auth_lines):
        if idx == len(a_auth_lines) - 1:
            curl_a_pull_lines.append(line.rstrip(" \\"))
        else:
            curl_a_pull_lines.append(line)
    curl_a_pull = "\n".join(curl_a_pull_lines)

    cb_lines = [
        f'curl -X POST "{base}/api/v1/relay/callbacks/<CORRELATION_ID>" \\',
        '  -H "Content-Type: application/json" \\',
    ]
    if embed_mode == "HEADER":
        cb_lines.append('  -H "X-Callback-Token: <CALLBACK_TOKEN>" \\')
        cb_body = '{"status":"SUCCESS","result":{"processed":true}}'
    else:
        cb_body = '{"callback_token":"<CALLBACK_TOKEN>","status":"SUCCESS","result":{"processed":true}}'

    if cb_auth_mode == "TOKEN_AND_HMAC":
        cb_lines.append(f'  -H "{DEFAULT_A_TIMESTAMP_HEADER}: <UNIX_TIMESTAMP>" \\')
        cb_lines.append(f'  -H "{DEFAULT_A_SIGNATURE_HEADER}: sha256=<HMAC_SHA256_HEX>" \\')

    cb_lines.append(f"  -d '{cb_body}'")
    curl_b_callback = "\n".join(cb_lines)

    return {
        "curl_a_send": curl_a_send,
        "curl_a_pull": curl_a_pull,
        "curl_b_callback": curl_b_callback,
    }


def _serialize_route_summary(
    row: Mapping[Any, Any],
    *,
    connector_code: str | None = None,
) -> dict[str, Any]:
    """Chuyển bản ghi tuyến sang dict tóm tắt (tuyệt đối không xuất *_ENC hay secret giải mã)."""
    b_auth_type = str(row.get("B_AUTH_TYPE") or "NONE").upper()
    eff_conn_code = connector_code if connector_code is not None else row.get("_CONN_CODE")
    has_b_auth_secret, _ = _extract_safe_auth_meta(
        b_auth_type,
        row.get("B_AUTH_CONFIG_ENC"),
        connector_code=str(eff_conn_code) if eff_conn_code else None,
    )
    return {
        "id": int(row["ID"]),
        "code": str(row["CODE"]),
        "name": str(row["NAME"]),
        "description": row.get("DESCRIPTION"),
        "is_active": str(row.get("IS_ACTIVE") or "N").upper() == "Y",
        "is_mock_route": str(row.get("IS_MOCK_ROUTE") or "N").upper() == "Y",
        "a_auth_mode": str(row.get("A_AUTH_MODE") or "HMAC_SHA256").upper(),
        "b_target_url": str(row["B_TARGET_URL"]),
        "b_auth_type": b_auth_type,
        "b_callback_embed_mode": str(row.get("B_CALLBACK_EMBED_MODE") or "JSON_BODY").upper(),
        "b_wait_timeout_sec": int(row.get("B_WAIT_TIMEOUT_SEC") or 300),
        "a_push_enabled": str(row.get("A_PUSH_ENABLED") or "Y").upper() == "Y",
        "a_callback_url": row.get("A_CALLBACK_URL"),
        "has_a_secret": bool(row.get("A_SECRET_ENC")),
        "has_b_auth_secret": has_b_auth_secret,
        "has_b_callback_secret": bool(row.get("B_CALLBACK_SECRET_ENC")),
        "has_a_push_secret": bool(row.get("A_PUSH_SECRET_ENC")),
        "row_version": int(row.get("ROW_VERSION") or 1),
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]) if row.get("UPDATED_BY") is not None else None,
        "updated_at": to_iso(row.get("UPDATED_AT")),
    }


def _serialize_route_detail(
    row: Mapping[Any, Any],
    *,
    connector_code: str | None = None,
    plain_a_secret: str | None = None,
    plain_b_callback_secret: str | None = None,
    include_curl_samples: bool = False,
    public_base_url: str | None = None,
) -> dict[str, Any]:
    """Chuyển bản ghi tuyến sang dict chi tiết (chỉ trả plain secret 1 lần khi tạo mới)."""
    eff_conn_code = connector_code if connector_code is not None else row.get("_CONN_CODE")
    summary = _serialize_route_summary(row, connector_code=str(eff_conn_code) if eff_conn_code else None)
    b_auth_type = str(row.get("B_AUTH_TYPE") or "NONE").upper()
    _, b_auth_meta = _extract_safe_auth_meta(
        b_auth_type,
        row.get("B_AUTH_CONFIG_ENC"),
        connector_code=str(eff_conn_code) if eff_conn_code else None,
    )
    a_push_auth_type = str(row.get("A_PUSH_AUTH_TYPE") or "NONE").upper()
    _, a_push_auth_meta = _extract_safe_auth_meta(a_push_auth_type, row.get("A_PUSH_AUTH_CONFIG_ENC"))

    out: dict[str, Any] = {
        **summary,
        "a_signature_header": str(row.get("A_SIGNATURE_HEADER") or DEFAULT_A_SIGNATURE_HEADER),
        "a_timestamp_header": str(row.get("A_TIMESTAMP_HEADER") or DEFAULT_A_TIMESTAMP_HEADER),
        "max_payload_bytes": int(row.get("MAX_PAYLOAD_BYTES") or DEFAULT_MAX_PAYLOAD_BYTES),
        "b_connector_id": int(row["B_CONNECTOR_ID"]) if row.get("B_CONNECTOR_ID") is not None else None,
        "b_http_method": str(row.get("B_HTTP_METHOD") or "POST").upper(),
        "b_auth_meta": b_auth_meta,
        "b_custom_header_names": _extract_custom_header_names(row.get("B_CUSTOM_HEADERS_ENC")),
        "b_timeout_sec": int(row.get("B_TIMEOUT_SEC") or 15),
        "b_ack_ref_path": row.get("B_ACK_REF_PATH"),
        "b_callback_url_key": str(row.get("B_CALLBACK_URL_KEY") or "callback.url"),
        "b_callback_token_key": str(row.get("B_CALLBACK_TOKEN_KEY") or "callback.token"),
        "b_correlation_key": str(row.get("B_CORRELATION_KEY") or "callback.correlation_id"),
        "b_callback_auth_mode": str(row.get("B_CALLBACK_AUTH_MODE") or "TOKEN_ONLY").upper(),
        "b_late_callback_policy": str(row.get("B_LATE_CALLBACK_POLICY") or "ACCEPT_AND_DELIVER").upper(),
        "a_to_b_payload_mode": str(row.get("A_TO_B_PAYLOAD_MODE") or "PASSTHROUGH").upper(),
        "a_to_b_payload_tpl": row.get("A_TO_B_PAYLOAD_TPL"),
        "b_to_a_payload_mode": str(row.get("B_TO_A_PAYLOAD_MODE") or "PASSTHROUGH").upper(),
        "b_to_a_payload_tpl": row.get("B_TO_A_PAYLOAD_TPL"),
        "a_reply_url_allowlist": parse_str_list(row.get("A_REPLY_URL_ALLOWLIST")),
        "a_push_auth_type": a_push_auth_type,
        "a_push_auth_meta": a_push_auth_meta,
        "a_push_timeout_sec": int(row.get("A_PUSH_TIMEOUT_SEC") or 15),
        "allow_private_net": str(row.get("ALLOW_PRIVATE_NET") or "N").upper() == "Y",
        "max_retries": int(row["MAX_RETRIES"] if row.get("MAX_RETRIES") is not None else 5),
        "a_health_url": row.get("A_HEALTH_URL"),
        "b_health_url": row.get("B_HEALTH_URL"),
        "hb_interval_sec": int(row.get("HB_INTERVAL_SEC") or 60),
        "cb_fail_threshold": int(row.get("CB_FAIL_THRESHOLD") or 3),
        "cb_open_seconds": int(row.get("CB_OPEN_SECONDS") or 60),
        "retention_warn_days": int(row.get("RETENTION_WARN_DAYS") or 30),
    }
    if plain_a_secret is not None:
        out["plain_a_secret"] = plain_a_secret
    if plain_b_callback_secret is not None:
        out["plain_b_callback_secret"] = plain_b_callback_secret
    if include_curl_samples:
        out["curl_samples"] = build_route_curl_samples(row, public_base_url=public_base_url)
    return out


def _audit_route_snapshot(row: Mapping[Any, Any]) -> dict[str, Any]:
    """Bản chụp an toàn không chứa secret để ghi vào RECON_AUDIT_LOG."""
    return {
        "code": str(row["CODE"]),
        "name": str(row["NAME"]),
        "is_active": str(row.get("IS_ACTIVE") or "N").upper() == "Y",
        "is_mock_route": str(row.get("IS_MOCK_ROUTE") or "N").upper() == "Y",
        "a_auth_mode": str(row.get("A_AUTH_MODE") or "HMAC_SHA256").upper(),
        "b_target_url": str(row["B_TARGET_URL"]),
        "b_http_method": str(row.get("B_HTTP_METHOD") or "POST").upper(),
        "b_auth_type": str(row.get("B_AUTH_TYPE") or "NONE").upper(),
        "b_connector_id": int(row["B_CONNECTOR_ID"]) if row.get("B_CONNECTOR_ID") is not None else None,
        "b_callback_embed_mode": str(row.get("B_CALLBACK_EMBED_MODE") or "JSON_BODY").upper(),
        "b_callback_auth_mode": str(row.get("B_CALLBACK_AUTH_MODE") or "TOKEN_ONLY").upper(),
        "b_wait_timeout_sec": int(row.get("B_WAIT_TIMEOUT_SEC") or 300),
        "a_push_enabled": str(row.get("A_PUSH_ENABLED") or "Y").upper() == "Y",
        "a_callback_url": row.get("A_CALLBACK_URL"),
        "allow_private_net": str(row.get("ALLOW_PRIVATE_NET") or "N").upper() == "Y",
        "max_retries": int(row["MAX_RETRIES"] if row.get("MAX_RETRIES") is not None else 5),
        "a_health_url": row.get("A_HEALTH_URL"),
        "b_health_url": row.get("B_HEALTH_URL"),
        "row_version": int(row.get("ROW_VERSION") or 1),
    }


def _load_route_or_404(conn: Connection, route_id: int) -> Mapping[Any, Any]:
    row = (
        conn.execute(select(recon_relay_route).where(recon_relay_route.c.ID == int(route_id)))
        .mappings()
        .first()
    )
    if row is None:
        raise ServiceError(
            ErrorCode.RELAY_ROUTE_NOT_FOUND,
            f"Không tìm thấy tuyến trung chuyển API với id={route_id}.",
        )
    return row


def _load_connector_code(conn: Connection, connector_id: Any) -> str | None:
    if connector_id is None:
        return None
    val = conn.execute(
        select(recon_api_connector.c.CODE).where(recon_api_connector.c.ID == int(connector_id))
    ).scalar_one_or_none()
    return str(val) if val is not None else None


def _validate_route_url(
    url: str | None,
    *,
    allow_private_net: bool,
    is_mock_route: bool,
    resolver: ResolverFn | None = None,
) -> None:
    if not url:
        return
    allow_loopback = is_mock_loopback_allowed(url, is_mock_route=is_mock_route)
    try:
        validate_url(
            url,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=allow_loopback,
            resolver=resolver,
        )
    except SSRFViolationError as exc:
        raise ServiceError(
            ErrorCode.SSRF_BLOCKED,
            f"URL bị chặn bởi chính sách chống SSRF: {exc}",
        ) from exc


# ---------------------------------------------------------------------------
# Public @service CRUD & Lifecycle API
# ---------------------------------------------------------------------------


@service
@requires_menu("message_relay")
def list_relay_routes(
    ctx: Ctx,
    *,
    active_only: bool = False,
    search: str = "",
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    """Liệt kê danh sách tuyến trung chuyển Message API (0 N+1, không lộ secret)."""
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    stmt = (
        select(
            recon_relay_route,
            recon_api_connector.c.CODE.label("_CONN_CODE"),
        )
        .select_from(
            recon_relay_route.outerjoin(
                recon_api_connector,
                recon_api_connector.c.ID == recon_relay_route.c.B_CONNECTOR_ID,
            )
        )
        .order_by(recon_relay_route.c.CODE.asc(), recon_relay_route.c.ID.asc())
    )
    if active_only:
        stmt = stmt.where(recon_relay_route.c.IS_ACTIVE == "Y")
    q = str(search or "").strip().lower()
    if q:
        stmt = stmt.where(
            or_(
                func.lower(recon_relay_route.c.CODE).contains(q),
                func.lower(recon_relay_route.c.NAME).contains(q),
                func.lower(recon_relay_route.c.B_TARGET_URL).contains(q),
            )
        )
    with eng.connect() as conn:
        rows = conn.execute(stmt).mappings().all()
    return [_serialize_route_summary(r) for r in rows]


@service
@requires_menu("message_relay")
def get_relay_route(
    ctx: Ctx,
    route_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Lấy thông tin chi tiết một tuyến trung chuyển kèm mẫu lệnh cURL an toàn."""
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        row = _load_route_or_404(conn, route_id)
        conn_code = _load_connector_code(conn, row.get("B_CONNECTOR_ID"))
    return _serialize_route_detail(row, connector_code=conn_code, include_curl_samples=True)


@service
@requires_menu("message_relay")
def create_relay_route(
    ctx: Ctx,
    payload: RelayRouteCreate | dict[str, Any],
    *,
    engine: Engine | None = None,
    resolver: ResolverFn | None = None,
) -> dict[str, Any]:
    """Tạo mới tuyến trung chuyển Message API, kiểm tra SSRF, mã hóa Fernet secret và trả secret 1 lần."""
    eng = engine if engine is not None else get_recon_engine()
    _require_route_editor(ctx, eng)

    dto = payload if isinstance(payload, RelayRouteCreate) else RelayRouteCreate.model_validate(dict(payload))

    # Kiểm tra SSRF ngoài transaction DB
    for target_url in (dto.b_target_url, dto.a_callback_url, dto.a_health_url, dto.b_health_url):
        _validate_route_url(
            target_url,
            allow_private_net=dto.allow_private_net,
            is_mock_route=dto.is_mock_route,
            resolver=resolver,
        )

    plain_a_secret = dto.a_secret if dto.a_secret is not None else generate_relay_secret("rla")
    plain_b_cb_secret = dto.b_callback_secret if dto.b_callback_secret is not None else generate_relay_secret("rlcb")
    a_secret_enc = encrypt_secret(plain_a_secret)
    b_cb_secret_enc = encrypt_secret(plain_b_cb_secret)
    b_auth_cfg_enc = _encrypt_json_dict(dto.b_auth_config)
    b_custom_hdrs_enc = _encrypt_json_dict(dto.b_custom_headers)
    a_push_auth_cfg_enc = _encrypt_json_dict(dto.a_push_auth_config)
    a_push_secret_enc = encrypt_secret(dto.a_push_secret) if dto.a_push_secret else None
    now = utc_now_naive()

    try:
        with eng.begin() as conn:
            dup = conn.execute(
                select(recon_relay_route.c.ID).where(recon_relay_route.c.CODE == dto.code)
            ).first()
            if dup is not None:
                raise ServiceError(
                    ErrorCode.RELAY_ROUTE_CODE_EXISTS,
                    f"Mã tuyến trung chuyển '{dto.code}' đã tồn tại.",
                )

            conn_code: str | None = None
            if dto.b_auth_type == "CONNECTOR" and dto.b_connector_id is not None:
                conn_row = load_connector_or_404(conn, dto.b_connector_id)
                conn_code = str(conn_row["CODE"])

            ins_res = conn.execute(
                recon_relay_route.insert().values(
                    CODE=dto.code,
                    NAME=dto.name,
                    DESCRIPTION=dto.description,
                    IS_ACTIVE="Y" if dto.is_active else "N",
                    IS_MOCK_ROUTE="Y" if dto.is_mock_route else "N",
                    A_AUTH_MODE=dto.a_auth_mode,
                    A_SECRET_ENC=a_secret_enc,
                    A_SIGNATURE_HEADER=dto.a_signature_header,
                    A_TIMESTAMP_HEADER=dto.a_timestamp_header,
                    MAX_PAYLOAD_BYTES=dto.max_payload_bytes,
                    B_CONNECTOR_ID=dto.b_connector_id,
                    B_TARGET_URL=dto.b_target_url,
                    B_HTTP_METHOD=dto.b_http_method,
                    B_AUTH_TYPE=dto.b_auth_type,
                    B_AUTH_CONFIG_ENC=b_auth_cfg_enc,
                    B_CUSTOM_HEADERS_ENC=b_custom_hdrs_enc,
                    B_TIMEOUT_SEC=dto.b_timeout_sec,
                    B_ACK_REF_PATH=dto.b_ack_ref_path,
                    B_CALLBACK_EMBED_MODE=dto.b_callback_embed_mode,
                    B_CALLBACK_URL_KEY=dto.b_callback_url_key,
                    B_CALLBACK_TOKEN_KEY=dto.b_callback_token_key,
                    B_CORRELATION_KEY=dto.b_correlation_key,
                    B_CALLBACK_AUTH_MODE=dto.b_callback_auth_mode,
                    B_CALLBACK_SECRET_ENC=b_cb_secret_enc,
                    B_WAIT_TIMEOUT_SEC=dto.b_wait_timeout_sec,
                    B_LATE_CALLBACK_POLICY=dto.b_late_callback_policy,
                    A_TO_B_PAYLOAD_MODE=dto.a_to_b_payload_mode,
                    A_TO_B_PAYLOAD_TPL=dto.a_to_b_payload_tpl,
                    B_TO_A_PAYLOAD_MODE=dto.b_to_a_payload_mode,
                    B_TO_A_PAYLOAD_TPL=dto.b_to_a_payload_tpl,
                    A_PUSH_ENABLED="Y" if dto.a_push_enabled else "N",
                    A_CALLBACK_URL=dto.a_callback_url,
                    A_REPLY_URL_ALLOWLIST=_serialize_allowlist(dto.a_reply_url_allowlist),
                    A_PUSH_AUTH_TYPE=dto.a_push_auth_type,
                    A_PUSH_AUTH_CONFIG_ENC=a_push_auth_cfg_enc,
                    A_PUSH_SECRET_ENC=a_push_secret_enc,
                    A_PUSH_TIMEOUT_SEC=dto.a_push_timeout_sec,
                    ALLOW_PRIVATE_NET="Y" if dto.allow_private_net else "N",
                    MAX_RETRIES=dto.max_retries,
                    A_HEALTH_URL=dto.a_health_url,
                    B_HEALTH_URL=dto.b_health_url,
                    HB_INTERVAL_SEC=dto.hb_interval_sec,
                    CB_FAIL_THRESHOLD=dto.cb_fail_threshold,
                    CB_OPEN_SECONDS=dto.cb_open_seconds,
                    RETENTION_WARN_DAYS=dto.retention_warn_days,
                    ROW_VERSION=1,
                    CREATED_BY=ctx.username,
                    CREATED_AT=now,
                    UPDATED_BY=ctx.username,
                    UPDATED_AT=now,
                )
            )
            route_id = pk_from_insert(ins_res)
            created_row = _load_route_or_404(conn, route_id)
            write_audit_log(
                conn,
                "RECON_RELAY_ROUTE",
                route_id,
                "CREATE",
                ctx.username,
                new_data=_audit_route_snapshot(created_row),
                now=now,
            )
    except IntegrityError as exc:
        raise ServiceError(
            ErrorCode.RELAY_ROUTE_CODE_EXISTS,
            f"Mã tuyến trung chuyển '{dto.code}' đã tồn tại.",
        ) from exc

    return _serialize_route_detail(
        created_row,
        connector_code=conn_code,
        plain_a_secret=plain_a_secret,
        plain_b_callback_secret=plain_b_cb_secret,
        include_curl_samples=True,
    )


@service
@requires_menu("message_relay")
def update_relay_route(
    ctx: Ctx,
    route_id: int,
    payload: RelayRouteUpdate | dict[str, Any],
    *,
    engine: Engine | None = None,
    resolver: ResolverFn | None = None,
) -> dict[str, Any]:
    """Cập nhật cấu hình tuyến (bắt buộc khóa tuyến trước theo SEC-001 và kiểm tra khóa lạc quan ROW_VERSION)."""
    eng = engine if engine is not None else get_recon_engine()
    _require_route_editor(ctx, eng)

    dto = payload if isinstance(payload, RelayRouteUpdate) else RelayRouteUpdate.model_validate(dict(payload))
    fields_set = dto.model_fields_set

    with eng.connect() as conn:
        existing = dict(_load_route_or_404(conn, route_id))

    # SEC-001: Chặn sửa khi tuyến đang bật
    if str(existing.get("IS_ACTIVE") or "N").upper() == "Y":
        raise ServiceError(
            ErrorCode.RELAY_ROUTE_ACTIVE_LOCKED,
            "Tuyến đang bật, vui lòng khóa tuyến trước khi chỉnh sửa.",
        )

    curr_ver = int(existing.get("ROW_VERSION") or 1)
    if dto.expected_row_version is not None and dto.expected_row_version != curr_ver:
        raise ServiceError(
            ErrorCode.STALE_DATA,
            "Dữ liệu tuyến trung chuyển đã được thay đổi bởi phiên khác. Vui lòng tải lại trước khi lưu.",
        )

    # Kiểm tra tính nhất quán sau khi hợp nhất
    eff_allow_priv = (
        dto.allow_private_net
        if dto.allow_private_net is not None
        else str(existing.get("ALLOW_PRIVATE_NET") or "N").upper() == "Y"
    )
    eff_is_mock = (
        dto.is_mock_route
        if dto.is_mock_route is not None
        else str(existing.get("IS_MOCK_ROUTE") or "N").upper() == "Y"
    )
    eff_b_auth_type = dto.b_auth_type if dto.b_auth_type is not None else str(existing.get("B_AUTH_TYPE") or "NONE")
    eff_b_conn_id = (
        dto.b_connector_id
        if "b_connector_id" in fields_set
        else (int(existing["B_CONNECTOR_ID"]) if existing.get("B_CONNECTOR_ID") is not None else None)
    )
    if eff_b_auth_type == "CONNECTOR" and eff_b_conn_id is None:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "Chế độ xác thực B dạng CONNECTOR yêu cầu chọn Kết nối REST API (b_connector_id).",
        )

    eff_embed_mode = (
        dto.b_callback_embed_mode
        if dto.b_callback_embed_mode is not None
        else str(existing.get("B_CALLBACK_EMBED_MODE") or "JSON_BODY").upper()
    )
    if eff_embed_mode == "HEADER":
        eff_cb_url_key = (
            dto.b_callback_url_key
            if dto.b_callback_url_key is not None
            else str(existing.get("B_CALLBACK_URL_KEY") or "")
        )
        eff_cb_tok_key = (
            dto.b_callback_token_key
            if dto.b_callback_token_key is not None
            else str(existing.get("B_CALLBACK_TOKEN_KEY") or "")
        )
        eff_corr_key = (
            dto.b_correlation_key
            if dto.b_correlation_key is not None
            else str(existing.get("B_CORRELATION_KEY") or "")
        )
        try:
            validate_http_header_name(eff_cb_url_key)
            validate_http_header_name(eff_cb_tok_key)
            validate_http_header_name(eff_corr_key)
        except ValueError as exc:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc

    eff_a_to_b_mode = (
        dto.a_to_b_payload_mode
        if dto.a_to_b_payload_mode is not None
        else str(existing.get("A_TO_B_PAYLOAD_MODE") or "PASSTHROUGH")
    )
    eff_a_to_b_tpl = dto.a_to_b_payload_tpl if "a_to_b_payload_tpl" in fields_set else existing.get("A_TO_B_PAYLOAD_TPL")
    if eff_a_to_b_mode == "CUSTOM_JSON":
        try:
            eff_a_to_b_tpl = validate_payload_template(str(eff_a_to_b_tpl or ""))
        except ValueError as exc:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc
    elif dto.a_to_b_payload_mode == "PASSTHROUGH":
        eff_a_to_b_tpl = None

    eff_b_to_a_mode = (
        dto.b_to_a_payload_mode
        if dto.b_to_a_payload_mode is not None
        else str(existing.get("B_TO_A_PAYLOAD_MODE") or "PASSTHROUGH")
    )
    eff_b_to_a_tpl = dto.b_to_a_payload_tpl if "b_to_a_payload_tpl" in fields_set else existing.get("B_TO_A_PAYLOAD_TPL")
    if eff_b_to_a_mode == "CUSTOM_JSON":
        try:
            eff_b_to_a_tpl = validate_payload_template(str(eff_b_to_a_tpl or ""))
        except ValueError as exc:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc
    elif dto.b_to_a_payload_mode == "PASSTHROUGH":
        eff_b_to_a_tpl = None

    # Kiểm tra SSRF cho các URL thay đổi (hoặc toàn bộ URL nếu đổi chính sách mạng/mock)
    net_policy_changed = dto.allow_private_net is not None or dto.is_mock_route is not None
    eff_b_url = dto.b_target_url if dto.b_target_url is not None else str(existing["B_TARGET_URL"])
    eff_a_cb_url = dto.a_callback_url if "a_callback_url" in fields_set else existing.get("A_CALLBACK_URL")
    eff_a_hb_url = dto.a_health_url if "a_health_url" in fields_set else existing.get("A_HEALTH_URL")
    eff_b_hb_url = dto.b_health_url if "b_health_url" in fields_set else existing.get("B_HEALTH_URL")

    urls_to_check: list[str | None] = []
    if net_policy_changed or dto.b_target_url is not None:
        urls_to_check.append(eff_b_url)
    if net_policy_changed or "a_callback_url" in fields_set:
        urls_to_check.append(str(eff_a_cb_url) if eff_a_cb_url else None)
    if net_policy_changed or "a_health_url" in fields_set:
        urls_to_check.append(str(eff_a_hb_url) if eff_a_hb_url else None)
    if net_policy_changed or "b_health_url" in fields_set:
        urls_to_check.append(str(eff_b_hb_url) if eff_b_hb_url else None)

    for target_url in urls_to_check:
        _validate_route_url(
            target_url,
            allow_private_net=eff_allow_priv,
            is_mock_route=eff_is_mock,
            resolver=resolver,
        )

    now = utc_now_naive()
    new_ver = curr_ver + 1
    updates: dict[str, Any] = {
        "UPDATED_BY": ctx.username,
        "UPDATED_AT": now,
        "ROW_VERSION": new_ver,
    }

    if dto.name is not None:
        updates["NAME"] = dto.name
    if "description" in fields_set:
        updates["DESCRIPTION"] = dto.description
    if dto.is_active is not None:
        updates["IS_ACTIVE"] = "Y" if dto.is_active else "N"
    if dto.is_mock_route is not None:
        updates["IS_MOCK_ROUTE"] = "Y" if dto.is_mock_route else "N"

    if dto.a_auth_mode is not None:
        updates["A_AUTH_MODE"] = dto.a_auth_mode
    if dto.a_secret is not None:
        updates["A_SECRET_ENC"] = encrypt_secret(dto.a_secret)
    if dto.a_signature_header is not None:
        updates["A_SIGNATURE_HEADER"] = dto.a_signature_header
    if dto.a_timestamp_header is not None:
        updates["A_TIMESTAMP_HEADER"] = dto.a_timestamp_header
    if dto.max_payload_bytes is not None:
        updates["MAX_PAYLOAD_BYTES"] = dto.max_payload_bytes

    if dto.b_auth_type is not None:
        updates["B_AUTH_TYPE"] = dto.b_auth_type
        if dto.b_auth_type != "CONNECTOR":
            updates["B_CONNECTOR_ID"] = None
        if dto.b_auth_type == "NONE":
            updates["B_AUTH_CONFIG_ENC"] = None
    if "b_connector_id" in fields_set and eff_b_auth_type == "CONNECTOR":
        updates["B_CONNECTOR_ID"] = dto.b_connector_id
    if dto.b_target_url is not None:
        updates["B_TARGET_URL"] = dto.b_target_url
    if dto.b_http_method is not None:
        updates["B_HTTP_METHOD"] = dto.b_http_method
    if dto.b_auth_config is not None:
        updates["B_AUTH_CONFIG_ENC"] = _encrypt_json_dict(dto.b_auth_config)
    if dto.b_custom_headers is not None:
        updates["B_CUSTOM_HEADERS_ENC"] = _encrypt_json_dict(dto.b_custom_headers)
    if dto.b_timeout_sec is not None:
        updates["B_TIMEOUT_SEC"] = dto.b_timeout_sec
    if "b_ack_ref_path" in fields_set:
        updates["B_ACK_REF_PATH"] = dto.b_ack_ref_path

    if dto.b_callback_embed_mode is not None:
        updates["B_CALLBACK_EMBED_MODE"] = dto.b_callback_embed_mode
    if dto.b_callback_url_key is not None:
        updates["B_CALLBACK_URL_KEY"] = dto.b_callback_url_key
    if dto.b_callback_token_key is not None:
        updates["B_CALLBACK_TOKEN_KEY"] = dto.b_callback_token_key
    if dto.b_correlation_key is not None:
        updates["B_CORRELATION_KEY"] = dto.b_correlation_key
    if dto.b_callback_auth_mode is not None:
        updates["B_CALLBACK_AUTH_MODE"] = dto.b_callback_auth_mode
    if dto.b_callback_secret is not None:
        updates["B_CALLBACK_SECRET_ENC"] = encrypt_secret(dto.b_callback_secret)
    if dto.b_wait_timeout_sec is not None:
        updates["B_WAIT_TIMEOUT_SEC"] = dto.b_wait_timeout_sec
    if dto.b_late_callback_policy is not None:
        updates["B_LATE_CALLBACK_POLICY"] = dto.b_late_callback_policy

    if dto.a_to_b_payload_mode is not None:
        updates["A_TO_B_PAYLOAD_MODE"] = dto.a_to_b_payload_mode
        updates["A_TO_B_PAYLOAD_TPL"] = eff_a_to_b_tpl
    elif "a_to_b_payload_tpl" in fields_set:
        updates["A_TO_B_PAYLOAD_TPL"] = eff_a_to_b_tpl

    if dto.b_to_a_payload_mode is not None:
        updates["B_TO_A_PAYLOAD_MODE"] = dto.b_to_a_payload_mode
        updates["B_TO_A_PAYLOAD_TPL"] = eff_b_to_a_tpl
    elif "b_to_a_payload_tpl" in fields_set:
        updates["B_TO_A_PAYLOAD_TPL"] = eff_b_to_a_tpl

    if dto.a_push_enabled is not None:
        updates["A_PUSH_ENABLED"] = "Y" if dto.a_push_enabled else "N"
    if "a_callback_url" in fields_set:
        updates["A_CALLBACK_URL"] = dto.a_callback_url
    if "a_reply_url_allowlist" in fields_set:
        updates["A_REPLY_URL_ALLOWLIST"] = _serialize_allowlist(dto.a_reply_url_allowlist)
    if dto.a_push_auth_type is not None:
        updates["A_PUSH_AUTH_TYPE"] = dto.a_push_auth_type
        if dto.a_push_auth_type == "NONE":
            updates["A_PUSH_AUTH_CONFIG_ENC"] = None
    if dto.a_push_auth_config is not None:
        updates["A_PUSH_AUTH_CONFIG_ENC"] = _encrypt_json_dict(dto.a_push_auth_config)
    if dto.a_push_secret is not None:
        updates["A_PUSH_SECRET_ENC"] = encrypt_secret(dto.a_push_secret)
    if dto.a_push_timeout_sec is not None:
        updates["A_PUSH_TIMEOUT_SEC"] = dto.a_push_timeout_sec

    if dto.allow_private_net is not None:
        updates["ALLOW_PRIVATE_NET"] = "Y" if dto.allow_private_net else "N"
    if dto.max_retries is not None:
        updates["MAX_RETRIES"] = dto.max_retries
    if "a_health_url" in fields_set:
        updates["A_HEALTH_URL"] = dto.a_health_url
    if "b_health_url" in fields_set:
        updates["B_HEALTH_URL"] = dto.b_health_url
    if dto.hb_interval_sec is not None:
        updates["HB_INTERVAL_SEC"] = dto.hb_interval_sec
    if dto.cb_fail_threshold is not None:
        updates["CB_FAIL_THRESHOLD"] = dto.cb_fail_threshold
    if dto.cb_open_seconds is not None:
        updates["CB_OPEN_SECONDS"] = dto.cb_open_seconds
    if dto.retention_warn_days is not None:
        updates["RETENTION_WARN_DAYS"] = dto.retention_warn_days

    with eng.begin() as conn:
        conn_code: str | None = None
        if eff_b_auth_type == "CONNECTOR" and eff_b_conn_id is not None:
            conn_row = load_connector_or_404(conn, eff_b_conn_id)
            conn_code = str(conn_row["CODE"])

        upd_res = conn.execute(
            recon_relay_route.update()
            .where(
                recon_relay_route.c.ID == int(route_id),
                recon_relay_route.c.ROW_VERSION == curr_ver,
                recon_relay_route.c.IS_ACTIVE == "N",
            )
            .values(**updates)
        )
        if upd_res.rowcount != 1:
            latest = _load_route_or_404(conn, route_id)
            if str(latest.get("IS_ACTIVE") or "N").upper() == "Y":
                raise ServiceError(
                    ErrorCode.RELAY_ROUTE_ACTIVE_LOCKED,
                    "Tuyến đang bật, vui lòng khóa tuyến trước khi chỉnh sửa.",
                )
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu tuyến trung chuyển đã được thay đổi bởi phiên khác. Vui lòng tải lại trước khi lưu.",
            )

        updated_row = _load_route_or_404(conn, route_id)
        write_audit_log(
            conn,
            "RECON_RELAY_ROUTE",
            int(route_id),
            "UPDATE",
            ctx.username,
            old_data=_audit_route_snapshot(existing),
            new_data=_audit_route_snapshot(updated_row),
            now=now,
        )

    return _serialize_route_detail(updated_row, connector_code=conn_code, include_curl_samples=True)


@service
@requires_menu("message_relay")
def set_relay_route_active(
    ctx: Ctx,
    route_id: int,
    is_active: bool,
    *,
    expected_row_version: int | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Bật hoặc khóa (tạm ngưng) một tuyến trung chuyển Message API kèm kiểm tra khóa lạc quan và audit."""
    eng = engine if engine is not None else get_recon_engine()
    _require_route_editor(ctx, eng)
    now = utc_now_naive()
    target_flag = "Y" if is_active else "N"

    with eng.begin() as conn:
        existing = _load_route_or_404(conn, route_id)
        curr_ver = int(existing.get("ROW_VERSION") or 1)
        if expected_row_version is not None and expected_row_version != curr_ver:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu tuyến trung chuyển đã được thay đổi bởi phiên khác. Vui lòng tải lại trước khi thao tác.",
            )

        new_ver = curr_ver + 1
        upd_res = conn.execute(
            recon_relay_route.update()
            .where(
                recon_relay_route.c.ID == int(route_id),
                recon_relay_route.c.ROW_VERSION == curr_ver,
            )
            .values(
                IS_ACTIVE=target_flag,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
                ROW_VERSION=new_ver,
            )
        )
        if upd_res.rowcount != 1:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu tuyến trung chuyển đã được thay đổi bởi phiên khác. Vui lòng tải lại trước khi thao tác.",
            )

        updated_row = _load_route_or_404(conn, route_id)
        conn_code = _load_connector_code(conn, updated_row.get("B_CONNECTOR_ID"))
        write_audit_log(
            conn,
            "RECON_RELAY_ROUTE",
            int(route_id),
            "ACTIVATE" if is_active else "DEACTIVATE",
            ctx.username,
            old_data={"code": str(existing["CODE"]), "is_active": str(existing["IS_ACTIVE"]).upper() == "Y", "row_version": curr_ver},
            new_data={"code": str(updated_row["CODE"]), "is_active": is_active, "row_version": new_ver},
            now=now,
        )

    return _serialize_route_detail(updated_row, connector_code=conn_code, include_curl_samples=True)


@service
@requires_menu("message_relay")
def rotate_relay_route_secret(
    ctx: Ctx,
    route_id: int,
    target: Literal["A_IN", "B_CALLBACK", "A_PUSH"] = "A_IN",
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Xoay khóa bí mật (A_IN / B_CALLBACK / A_PUSH), ghi audit ẩn secret và trả khóa mới duy nhất 1 lần."""
    eng = engine if engine is not None else get_recon_engine()
    _require_route_editor(ctx, eng)

    target_norm = str(target or "").strip().upper()
    target_map: dict[str, tuple[str, str]] = {
        "A_IN": ("A_SECRET_ENC", "rla"),
        "B_CALLBACK": ("B_CALLBACK_SECRET_ENC", "rlcb"),
        "A_PUSH": ("A_PUSH_SECRET_ENC", "rlpa"),
    }
    if target_norm not in target_map:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "Loại khóa bí mật cần xoay không hợp lệ (chỉ hỗ trợ A_IN, B_CALLBACK hoặc A_PUSH).",
        )

    col_name, prefix = target_map[target_norm]
    plain_secret = generate_relay_secret(prefix)
    secret_enc = encrypt_secret(plain_secret)
    now = utc_now_naive()

    with eng.begin() as conn:
        existing = _load_route_or_404(conn, route_id)
        curr_ver = int(existing.get("ROW_VERSION") or 1)
        new_ver = curr_ver + 1
        upd_res = conn.execute(
            recon_relay_route.update()
            .where(
                recon_relay_route.c.ID == int(route_id),
                recon_relay_route.c.ROW_VERSION == curr_ver,
            )
            .values(
                **{
                    col_name: secret_enc,
                    "UPDATED_BY": ctx.username,
                    "UPDATED_AT": now,
                    "ROW_VERSION": new_ver,
                }
            )
        )
        if upd_res.rowcount != 1:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu tuyến trung chuyển đã được thay đổi đồng thời. Vui lòng thử lại.",
            )

        write_audit_log(
            conn,
            "RECON_RELAY_ROUTE",
            int(route_id),
            "ROTATE_SECRET",
            ctx.username,
            old_data={"code": str(existing["CODE"]), "target": target_norm, "row_version": curr_ver},
            new_data={"code": str(existing["CODE"]), "target": target_norm, "rotated": True, "row_version": new_ver},
            now=now,
        )

    return {
        "route_id": int(existing["ID"]),
        "code": str(existing["CODE"]),
        "target": target_norm,
        "plain_secret": plain_secret,
        "row_version": new_ver,
    }


@service
@requires_menu("message_relay")
def delete_relay_route(
    ctx: Ctx,
    route_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Xóa tuyến trung chuyển Message API (bắt buộc khóa tuyến trước theo SEC-001, ghi RECON_AUDIT_LOG)."""
    eng = engine if engine is not None else get_recon_engine()
    _require_route_editor(ctx, eng)
    now = utc_now_naive()

    with eng.begin() as conn:
        existing = _load_route_or_404(conn, route_id)
        if str(existing.get("IS_ACTIVE") or "N").upper() == "Y":
            raise ServiceError(
                ErrorCode.RELAY_ROUTE_ACTIVE_LOCKED,
                "Tuyến đang bật, vui lòng khóa tuyến trước khi xóa.",
            )

        del_res = conn.execute(
            recon_relay_route.delete().where(
                recon_relay_route.c.ID == int(route_id),
                recon_relay_route.c.IS_ACTIVE == "N",
            )
        )
        if del_res.rowcount != 1:
            raise ServiceError(
                ErrorCode.RELAY_ROUTE_ACTIVE_LOCKED,
                "Tuyến đang bật, vui lòng khóa tuyến trước khi xóa.",
            )

        write_audit_log(
            conn,
            "RECON_RELAY_ROUTE",
            int(route_id),
            "DELETE",
            ctx.username,
            old_data=_audit_route_snapshot(existing),
            new_data=None,
            now=now,
        )

    return {
        "deleted": True,
        "route_id": int(existing["ID"]),
        "code": str(existing["CODE"]),
    }


@service
@requires_menu("message_relay")
def ensure_default_mock_route(
    ctx: Ctx,
    *,
    public_base_url: str | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Đảm bảo tồn tại tuyến giả lập ``MOCK_DEMO_B`` đang hoạt động khi RECON_RELAY_ENABLE_MOCK_B=True."""
    eng = engine if engine is not None else get_recon_engine()
    _require_mock_operator(ctx, eng)

    if not bool(get_settings().RECON_RELAY_ENABLE_MOCK_B):
        raise ServiceError(
            ErrorCode.RELAY_MOCK_DISABLED,
            "Chế độ giả lập Mock System B đang tắt (RECON_RELAY_ENABLE_MOCK_B=false).",
        )

    base = (public_base_url or get_relay_public_base_url()).strip().rstrip("/")
    b_target_url = f"{base}/mock/system-b/receive"
    a_callback_url = f"{base}/mock/system-a/callback"
    b_health_url = f"{base}/mock/system-b/health"
    a_health_url = f"{base}/mock/system-a/health"
    now = utc_now_naive()

    with eng.begin() as conn:
        existing = (
            conn.execute(
                select(recon_relay_route).where(recon_relay_route.c.CODE == _DEFAULT_MOCK_ROUTE_CODE)
            )
            .mappings()
            .first()
        )
        if existing is not None:
            needs_update = (
                str(existing.get("IS_ACTIVE") or "N").upper() != "Y"
                or str(existing.get("IS_MOCK_ROUTE") or "N").upper() != "Y"
                or str(existing.get("B_TARGET_URL") or "") != b_target_url
                or str(existing.get("A_CALLBACK_URL") or "") != a_callback_url
                or str(existing.get("B_HEALTH_URL") or "") != b_health_url
                or str(existing.get("A_HEALTH_URL") or "") != a_health_url
            )
            if needs_update:
                curr_ver = int(existing.get("ROW_VERSION") or 1)
                new_ver = curr_ver + 1
                conn.execute(
                    recon_relay_route.update()
                    .where(recon_relay_route.c.ID == int(existing["ID"]))
                    .values(
                        IS_ACTIVE="Y",
                        IS_MOCK_ROUTE="Y",
                        A_AUTH_MODE="BEARER_TOKEN",
                        B_TARGET_URL=b_target_url,
                        B_CALLBACK_EMBED_MODE="JSON_BODY",
                        A_PUSH_ENABLED="Y",
                        A_CALLBACK_URL=a_callback_url,
                        A_HEALTH_URL=a_health_url,
                        B_HEALTH_URL=b_health_url,
                        UPDATED_BY=ctx.username,
                        UPDATED_AT=now,
                        ROW_VERSION=new_ver,
                    )
                )
                refreshed = _load_route_or_404(conn, int(existing["ID"]))
                write_audit_log(
                    conn,
                    "RECON_RELAY_ROUTE",
                    int(existing["ID"]),
                    "UPDATE",
                    ctx.username,
                    old_data=_audit_route_snapshot(existing),
                    new_data=_audit_route_snapshot(refreshed),
                    now=now,
                )
                row_out: Mapping[Any, Any] = refreshed
            else:
                row_out = existing

            detail = _serialize_route_detail(row_out, include_curl_samples=True, public_base_url=base)
            detail["created"] = False
            return detail

        plain_a_secret = generate_relay_secret("rla")
        plain_b_cb_secret = generate_relay_secret("rlcb")
        ins_res = conn.execute(
            recon_relay_route.insert().values(
                CODE=_DEFAULT_MOCK_ROUTE_CODE,
                NAME="Tuyến giả lập Mock System B (Demo)",
                DESCRIPTION="Tuyến demo End-to-End kết nối Mock System B và Mock System A cục bộ.",
                IS_ACTIVE="Y",
                IS_MOCK_ROUTE="Y",
                A_AUTH_MODE="BEARER_TOKEN",
                A_SECRET_ENC=encrypt_secret(plain_a_secret),
                A_SIGNATURE_HEADER=DEFAULT_A_SIGNATURE_HEADER,
                A_TIMESTAMP_HEADER=DEFAULT_A_TIMESTAMP_HEADER,
                MAX_PAYLOAD_BYTES=DEFAULT_MAX_PAYLOAD_BYTES,
                B_CONNECTOR_ID=None,
                B_TARGET_URL=b_target_url,
                B_HTTP_METHOD="POST",
                B_AUTH_TYPE="NONE",
                B_AUTH_CONFIG_ENC=None,
                B_CUSTOM_HEADERS_ENC=None,
                B_TIMEOUT_SEC=15,
                B_ACK_REF_PATH="ack_id",
                B_CALLBACK_EMBED_MODE="JSON_BODY",
                B_CALLBACK_URL_KEY="callback.url",
                B_CALLBACK_TOKEN_KEY="callback.token",
                B_CORRELATION_KEY="callback.correlation_id",
                B_CALLBACK_AUTH_MODE="TOKEN_ONLY",
                B_CALLBACK_SECRET_ENC=encrypt_secret(plain_b_cb_secret),
                B_WAIT_TIMEOUT_SEC=60,
                B_LATE_CALLBACK_POLICY="ACCEPT_AND_DELIVER",
                A_TO_B_PAYLOAD_MODE="PASSTHROUGH",
                A_TO_B_PAYLOAD_TPL=None,
                B_TO_A_PAYLOAD_MODE="PASSTHROUGH",
                B_TO_A_PAYLOAD_TPL=None,
                A_PUSH_ENABLED="Y",
                A_CALLBACK_URL=a_callback_url,
                A_REPLY_URL_ALLOWLIST=None,
                A_PUSH_AUTH_TYPE="NONE",
                A_PUSH_AUTH_CONFIG_ENC=None,
                A_PUSH_SECRET_ENC=None,
                A_PUSH_TIMEOUT_SEC=15,
                ALLOW_PRIVATE_NET="N",
                MAX_RETRIES=3,
                A_HEALTH_URL=a_health_url,
                B_HEALTH_URL=b_health_url,
                HB_INTERVAL_SEC=30,
                CB_FAIL_THRESHOLD=3,
                CB_OPEN_SECONDS=30,
                RETENTION_WARN_DAYS=30,
                ROW_VERSION=1,
                CREATED_BY=ctx.username,
                CREATED_AT=now,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
            )
        )
        new_id = pk_from_insert(ins_res)
        created_row = _load_route_or_404(conn, new_id)
        write_audit_log(
            conn,
            "RECON_RELAY_ROUTE",
            new_id,
            "CREATE",
            ctx.username,
            new_data=_audit_route_snapshot(created_row),
            now=now,
        )

    detail = _serialize_route_detail(
        created_row,
        plain_a_secret=plain_a_secret,
        plain_b_callback_secret=plain_b_cb_secret,
        include_curl_samples=True,
        public_base_url=base,
    )
    detail["created"] = True
    return detail
