from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import oracledb
from sqlalchemy import Connection, func, select

from app.core.crypto import decrypt_secret
from app.db.engine import get_recon_engine
from app.db.metadata import recon_data_source
from app.schemas.errors import ErrorCode, ServiceError


def _ds_candidate_rank(
    cand: Mapping[Any, Any],
    *,
    pref_schema: str,
    pref_user: str,
) -> tuple[int, int, float, int]:
    """Xếp hạng nguồn thay thế active: ưu tiên trùng schema, trùng user, mới cập nhật nhất, ID nhỏ nhất."""
    c_schema = str(cand.get("DEFAULT_SCHEMA") or cand.get("USERNAME") or "").strip().upper()
    c_user = str(cand.get("USERNAME") or "").strip().upper()
    schema_match = 0 if (pref_schema and c_schema == pref_schema) else 1
    user_match = 0 if (pref_user and c_user == pref_user) else 1
    upd = cand.get("UPDATED_AT")
    upd_ts = float(upd.timestamp()) if upd is not None and hasattr(upd, "timestamp") else 0.0
    return (schema_match, user_match, -upd_ts, int(cand["ID"]))


def resolve_active_data_source(conn: Connection, preferred_ds_id: int) -> tuple[dict[str, Any], bool]:
    """Phân giải bản ghi RECON_DATA_SOURCE đang hoạt động lúc runtime.

    Quy tắc:
    1. Nếu `preferred_ds_id` tồn tại và `IS_ACTIVE == 'Y'` -> trả về `(row, False)`.
    2. Nếu `preferred_ds_id` bị vô hiệu hóa (`IS_ACTIVE != 'Y'`), tìm nguồn đang `IS_ACTIVE == 'Y'`
       cùng `DB_TYPE` và `PURPOSE` (loại trừ `METADATA`), ưu tiên cùng `DEFAULT_SCHEMA`/`USERNAME`,
       sắp theo `UPDATED_AT DESC, ID ASC` -> trả về `(fallback_row, True)`.
    3. Không tìm thấy nguồn hợp lệ -> ném `ServiceError(ErrorCode.NOT_FOUND, ...)`.
    """
    row = (
        conn.execute(select(recon_data_source).where(recon_data_source.c.ID == int(preferred_ds_id)))
        .mappings()
        .first()
    )
    if row is None:
        raise ServiceError(
            ErrorCode.NOT_FOUND,
            f"Nguồn dữ liệu ID={preferred_ds_id} không tồn tại.",
        )

    if str(row["IS_ACTIVE"] or "").upper() == "Y":
        return dict(row), False

    target_db_type = str(row["DB_TYPE"] or "").strip().upper()
    target_purpose = str(row["PURPOSE"] or "").strip().upper()
    if target_purpose == "METADATA":
        raise ServiceError(
            ErrorCode.NOT_FOUND,
            f"Nguồn dữ liệu metadata ID={preferred_ds_id} đã bị vô hiệu hóa.",
        )

    active_rows = (
        conn.execute(
            select(recon_data_source).where(
                recon_data_source.c.IS_ACTIVE == "Y",
                func.upper(recon_data_source.c.DB_TYPE) == target_db_type,
                func.upper(recon_data_source.c.PURPOSE) == target_purpose,
            )
        )
        .mappings()
        .all()
    )
    if not active_rows:
        raise ServiceError(
            ErrorCode.NOT_FOUND,
            f"Nguồn dữ liệu '{row['NAME']}' (ID={preferred_ds_id}) đã bị vô hiệu hóa "
            f"và không có nguồn thay thế ({target_db_type}/{target_purpose}) nào đang hoạt động.",
        )

    pref_schema = str(row.get("DEFAULT_SCHEMA") or row.get("USERNAME") or "").strip().upper()
    pref_user = str(row.get("USERNAME") or "").strip().upper()
    best = min(
        active_rows,
        key=lambda cand: _ds_candidate_rank(cand, pref_schema=pref_schema, pref_user=pref_user),
    )
    return dict(best), True


def resolve_active_data_source_id(preferred_ds_id: int) -> tuple[int, bool]:
    """Phân giải ID Data Source đang hoạt động lúc runtime. Trả `(effective_ds_id, is_fallback)`."""
    engine = get_recon_engine()
    with engine.connect() as conn:
        ds_row, is_fallback = resolve_active_data_source(conn, preferred_ds_id)
        return int(ds_row["ID"]), is_fallback


def open_source_connection(ds_id: int) -> oracledb.Connection:
    """Mở kết nối tới nguồn Oracle ở chế độ Thin mode có áp dụng call_timeout.

    Ném ServiceError SOURCE_CONNECTION_LOST nếu kết nối thất bại hoặc bị ngắt.
    """
    engine = get_recon_engine()
    with engine.connect() as conn:
        row = conn.execute(select(recon_data_source).where(recon_data_source.c.ID == ds_id)).mappings().first()

    if row is None or row["IS_ACTIVE"] != "Y":
        raise ServiceError(
            ErrorCode.NOT_FOUND,
            f"Nguồn dữ liệu ID={ds_id} không tồn tại hoặc đã bị vô hiệu hóa",
        )

    if str(row["DB_TYPE"]).upper() != "ORACLE":
        raise ServiceError(
            ErrorCode.DS_CONNECT_FAILED,
            f"Chỉ hỗ trợ mở kết nối nguồn cho loại cơ sở dữ liệu ORACLE (hiện tại: {row['DB_TYPE']})",
        )

    host = row["HOST"]
    port = int(row["PORT"] or 1521)
    service_name = row["SERVICE_NAME"]
    username = row["USERNAME"]
    plain_password = decrypt_secret(row["PASSWORD_ENC"]) if row["PASSWORD_ENC"] else ""
    call_timeout_s = int(row["CALL_TIMEOUT_S"] or 600)

    dsn = f"{host}:{port}/{service_name}"

    try:
        ora_conn = oracledb.connect(
            user=username,
            password=plain_password,
            dsn=dsn,
            tcp_connect_timeout=5.0,
        )
        ora_conn.call_timeout = call_timeout_s * 1000
        # Thiết lập NLS_DATE_FORMAT và NLS_TIMESTAMP_FORMAT chuẩn ISO để tránh ORA-01861
        try:
            cur = ora_conn.cursor()
            cur.execute("ALTER SESSION SET NLS_DATE_FORMAT = 'YYYY-MM-DD HH24:MI:SS'")
            cur.execute("ALTER SESSION SET NLS_TIMESTAMP_FORMAT = 'YYYY-MM-DD HH24:MI:SS.FF'")
            cur.close()
        except Exception:
            pass
        return ora_conn
    except Exception as exc:
        raise ServiceError(
            ErrorCode.SOURCE_CONNECTION_LOST,
            f"Không thể kết nối đến nguồn dữ liệu Oracle ({host}:{port}/{service_name}): {exc}",
        ) from exc
