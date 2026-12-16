"""HTTP SSRF-safe helper, Heartbeat Prober & Circuit Breaker cho Trung chuyển Message API (task 1014)."""

from __future__ import annotations

import json
import posixpath
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, cast
from urllib.parse import unquote, urljoin, urlparse, urlsplit

import httpx
from sqlalchemy import Connection, Engine, case, func, or_, select

from app.core.config import get_relay_public_base_url, get_settings
from app.core.context import Ctx
from app.core.time import normalize_utc_naive, to_iso, utc_now_naive
from app.db.engine import get_recon_engine
from app.db.helpers import chunked_ints, pk_from_insert
from app.db.metadata import (
    recon_relay_health_log,
    recon_relay_message,
    recon_relay_route,
)
from app.engine.ssrf_guard import ResolverFn, SSRFViolationError, validate_url
from app.schemas.errors import ErrorCode, ServiceError
from app.services import service
from app.services.perm import has_role, requires_menu
from app.services.worker_health import get_relay_worker_heartbeat

_REDIRECT_STATUS_CODES: frozenset[int] = frozenset({301, 302, 303, 307, 308})
_SENSITIVE_REDIRECT_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "cookie",
        "x-api-key",
        "x-callback-token",
        "x-reconhub-signature",
    }
)
_MOCK_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
_MOCK_ALLOWED_PATH_PREFIXES: tuple[str, ...] = ("/mock/", "/api/v1/relay/")
_DEGRADED_LATENCY_MS = 2000
_MAX_ERROR_MSG_CHARS = 500
_RECENT_HEALTH_LOGS_LIMIT = 50


@dataclass(frozen=True)
class RelayHttpResponse:
    """Kết quả chuẩn hóa của một lời gọi HTTP đi ra đã qua kiểm tra SSRF từng redirect hop."""

    status_code: int
    headers: dict[str, str]
    body_bytes: bytes
    body_text: str
    latency_ms: int
    final_url: str
    error_code: str | None = None
    error_message: str | None = None
    is_ssrf: bool = False


def normalize_safe_mock_path(raw_path: str) -> str | None:
    """Giải mã URL (chống double-encode), chặn segment '..' và chuẩn hóa đường dẫn bằng posixpath."""
    current = raw_path or ""
    for _ in range(3):
        decoded = unquote(current)
        if decoded == current:
            break
        current = decoded
    if "%2e" in current.lower():
        return None
    normalized_slashes = current.replace("\\", "/")
    if any(seg == ".." for seg in normalized_slashes.split("/")):
        return None
    had_trailing_slash = normalized_slashes.endswith("/")
    norm_path = posixpath.normpath(normalized_slashes) if normalized_slashes else ""
    if had_trailing_slash and norm_path and not norm_path.endswith("/"):
        norm_path = f"{norm_path}/"
    return norm_path


def is_mock_loopback_allowed(url: str, *, is_mock_route: bool) -> bool:
    """Chỉ cho phép loopback tới endpoint mock cục bộ khi cờ RECON_RELAY_ENABLE_MOCK_B=True và tuyến là Mock."""
    if not is_mock_route:
        return False
    if not bool(get_settings().RECON_RELAY_ENABLE_MOCK_B):
        return False
    cleaned = str(url or "").strip()
    if not cleaned:
        return False
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    hostname = (parsed.hostname or "").lower()
    if hostname not in _MOCK_LOOPBACK_HOSTS:
        return False
    norm_path = normalize_safe_mock_path(parsed.path or "")
    if norm_path is None:
        return False
    return norm_path.startswith(_MOCK_ALLOWED_PATH_PREFIXES)


def _url_origin(raw_url: str) -> tuple[str, str, int]:
    sp = urlsplit(raw_url)
    scheme = sp.scheme.lower()
    host = (sp.hostname or "").lower()
    port = sp.port if sp.port is not None else (443 if scheme == "https" else 80)
    return (scheme, host, port)


def _strip_headers_ci(headers: dict[str, str], blocked_lower: frozenset[str]) -> dict[str, str]:
    return {k: v for k, v in headers.items() if k.lower() not in blocked_lower}


def _read_bounded_stream(resp: httpx.Response, max_bytes: int) -> bytes:
    if max_bytes <= 0:
        return b""
    chunks: list[bytes] = []
    remaining = max_bytes
    for chunk in resp.iter_bytes():
        if not chunk:
            continue
        if len(chunk) >= remaining:
            chunks.append(chunk[:remaining])
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def send_safe_http_request(
    *,
    method: str,
    url: str,
    headers: Mapping[str, str] | None = None,
    content: bytes | None = None,
    timeout_sec: float = 15.0,
    allow_private_net: bool = False,
    allow_loopback_for_test: bool = False,
    max_redirects: int = 3,
    max_response_bytes: int = 4096,
    client: httpx.Client | None = None,
    resolver: ResolverFn | None = None,
) -> RelayHttpResponse:
    """Thực thi HTTP qua ``httpx`` với kiểm tra SSRF trước MỌI hop chuyển hướng và giới hạn dung lượng đọc."""
    start_mono = time.monotonic()

    def _elapsed_ms() -> int:
        return int(max(0, round((time.monotonic() - start_mono) * 1000)))

    eff_timeout = max(0.5, float(timeout_sec))
    eff_max_redirects = max(0, int(max_redirects))
    eff_max_bytes = max(0, int(max_response_bytes))

    def _run_with_client(active_client: httpx.Client) -> RelayHttpResponse:
        current_url = str(url or "").strip()
        current_method = str(method or "GET").strip().upper()
        current_content = content
        current_headers: dict[str, str] = {str(k): str(v) for k, v in (headers or {}).items()}
        redirects_followed = 0

        while True:
            try:
                validate_url(
                    current_url,
                    allow_private_net=allow_private_net,
                    allow_loopback_for_test=allow_loopback_for_test,
                    resolver=resolver,
                )
            except SSRFViolationError as exc:
                return RelayHttpResponse(
                    status_code=0,
                    headers={},
                    body_bytes=b"",
                    body_text="",
                    latency_ms=_elapsed_ms(),
                    final_url=current_url,
                    error_code=ErrorCode.SSRF_BLOCKED.value,
                    error_message=str(exc),
                    is_ssrf=True,
                )

            try:
                with active_client.stream(
                    current_method,
                    current_url,
                    headers=current_headers,
                    content=current_content,
                    follow_redirects=False,
                    timeout=eff_timeout,
                ) as resp:
                    status_code = int(resp.status_code)
                    resp_headers = {str(k): str(v) for k, v in resp.headers.items()}
                    location = resp.headers.get("location")
                    if status_code in _REDIRECT_STATUS_CODES and location:
                        if redirects_followed >= eff_max_redirects:
                            return RelayHttpResponse(
                                status_code=status_code,
                                headers=resp_headers,
                                body_bytes=b"",
                                body_text="",
                                latency_ms=_elapsed_ms(),
                                final_url=current_url,
                                error_code="TOO_MANY_REDIRECTS",
                                error_message=f"Vượt quá số lần chuyển hướng tối đa ({eff_max_redirects}).",
                                is_ssrf=False,
                            )

                        next_url = urljoin(current_url, location.strip())
                        if _url_origin(current_url) != _url_origin(next_url):
                            current_headers = _strip_headers_ci(current_headers, _SENSITIVE_REDIRECT_HEADERS)

                        if status_code == 303 or (status_code in (301, 302) and current_method == "POST"):
                            current_method = "GET"
                            current_content = None
                            current_headers = _strip_headers_ci(
                                current_headers,
                                frozenset({"content-length", "content-type"}),
                            )

                        current_url = next_url
                        redirects_followed += 1
                        continue

                    body_bytes = _read_bounded_stream(resp, eff_max_bytes)
                    body_text = body_bytes.decode("utf-8", errors="replace")
                    final_url = str(resp.url) if getattr(resp, "url", None) else current_url
                    return RelayHttpResponse(
                        status_code=status_code,
                        headers=resp_headers,
                        body_bytes=body_bytes,
                        body_text=body_text,
                        latency_ms=_elapsed_ms(),
                        final_url=final_url,
                    )
            except SSRFViolationError as exc:
                return RelayHttpResponse(
                    status_code=0,
                    headers={},
                    body_bytes=b"",
                    body_text="",
                    latency_ms=_elapsed_ms(),
                    final_url=current_url,
                    error_code=ErrorCode.SSRF_BLOCKED.value,
                    error_message=str(exc),
                    is_ssrf=True,
                )
            except httpx.TimeoutException as exc:
                return RelayHttpResponse(
                    status_code=0,
                    headers={},
                    body_bytes=b"",
                    body_text="",
                    latency_ms=_elapsed_ms(),
                    final_url=current_url,
                    error_code="HTTP_TIMEOUT",
                    error_message=f"Quá thời gian chờ phản hồi HTTP ({eff_timeout:.1f}s): {exc}",
                    is_ssrf=False,
                )
            except httpx.HTTPError as exc:
                return RelayHttpResponse(
                    status_code=0,
                    headers={},
                    body_bytes=b"",
                    body_text="",
                    latency_ms=_elapsed_ms(),
                    final_url=current_url,
                    error_code="HTTP_ERROR",
                    error_message=f"Lỗi kết nối HTTP: {exc}",
                    is_ssrf=False,
                )

    if client is not None:
        return _run_with_client(client)

    with httpx.Client(follow_redirects=False, timeout=eff_timeout) as owned_client:
        return _run_with_client(owned_client)


def _load_latest_health_logs_batch(
    conn: Connection,
    *,
    target_side: Literal["A", "B"] | None = None,
    route_ids: Sequence[int] | None = None,
    active_routes_only: bool = False,
) -> dict[tuple[int, str], dict[str, Any]]:
    """Tải bản ghi sức khỏe mới nhất cho từng cặp (ROUTE_ID, TARGET_SIDE) qua MAX(ID) tránh full scan."""
    hl = recon_relay_health_log

    def _query_chunk(chunk: list[int] | None) -> list[dict[str, Any]]:
        max_stmt = select(func.max(hl.c.ID).label("MAX_ID"))
        if active_routes_only:
            max_stmt = max_stmt.select_from(
                hl.join(recon_relay_route, recon_relay_route.c.ID == hl.c.ROUTE_ID)
            ).where(recon_relay_route.c.IS_ACTIVE == "Y")
        if target_side is not None:
            max_stmt = max_stmt.where(hl.c.TARGET_SIDE == target_side)
        if chunk is not None:
            max_stmt = max_stmt.where(hl.c.ROUTE_ID.in_(chunk))
        max_subq = max_stmt.group_by(hl.c.ROUTE_ID, hl.c.TARGET_SIDE).subquery("relay_hl_latest_ids")
        rows = conn.execute(select(hl).join(max_subq, hl.c.ID == max_subq.c.MAX_ID)).mappings().all()
        return [dict(r) for r in rows]

    out: dict[tuple[int, str], dict[str, Any]] = {}
    if route_ids is None:
        for row in _query_chunk(None):
            out[(int(row["ROUTE_ID"]), str(row["TARGET_SIDE"]))] = row
    else:
        for chunk in chunked_ints(route_ids):
            for row in _query_chunk(chunk):
                out[(int(row["ROUTE_ID"]), str(row["TARGET_SIDE"]))] = row
    return out


def _serialize_health_log(row: Mapping[Any, Any], *, route_code: str | None = None) -> dict[str, Any]:
    eff_code = route_code if route_code is not None else row.get("ROUTE_CODE")
    return {
        "id": int(row["ID"]),
        "route_id": int(row["ROUTE_ID"]),
        "route_code": str(eff_code) if eff_code is not None else None,
        "target_side": str(row["TARGET_SIDE"]),
        "health_status": str(row["HEALTH_STATUS"]),
        "cb_state": str(row["CB_STATE"]),
        "http_status": int(row["HTTP_STATUS"]) if row.get("HTTP_STATUS") is not None else None,
        "latency_ms": int(row["LATENCY_MS"]) if row.get("LATENCY_MS") is not None else None,
        "consecutive_fails": int(row.get("CONSECUTIVE_FAILS") or 0),
        "cb_open_until": to_iso(row.get("CB_OPEN_UNTIL")),
        "error_message": row.get("ERROR_MESSAGE"),
        "checked_at": to_iso(row.get("CHECKED_AT")),
    }


def _normalize_side(target_side: str) -> Literal["A", "B"]:
    norm = str(target_side or "").strip().upper()
    if norm == "A":
        return "A"
    if norm == "B":
        return "B"
    raise ValueError(f"target_side không hợp lệ: {target_side!r} (chỉ chấp nhận 'A' hoặc 'B').")


def probe_route_endpoint(
    engine: Engine,
    route_row: Mapping[Any, Any],
    target_side: Literal["A", "B"],
    *,
    now: datetime | None = None,
    client: httpx.Client | None = None,
    resolver: ResolverFn | None = None,
    allow_loopback_for_test: bool | None = None,
) -> dict[str, Any]:
    """Kiểm tra Heartbeat 1 đầu (A hoặc B) của tuyến, cập nhật máy trạng thái Circuit Breaker & lưu DB."""
    side = _normalize_side(target_side)
    route_id = int(route_row["ID"])
    route_code = str(route_row.get("CODE") or "")
    health_col = "A_HEALTH_URL" if side == "A" else "B_HEALTH_URL"
    health_url = str(route_row.get(health_col) or "").strip()

    if not health_url:
        return {
            "skipped": True,
            "route_id": route_id,
            "route_code": route_code,
            "target_side": side,
            "health_status": "UNKNOWN",
            "cb_state": "CLOSED",
        }

    # 1. Đọc ngắn bản ghi gần nhất trước khi gọi HTTP (không giữ transaction DB khi thực thi mạng)
    with engine.connect() as conn:
        prev_row = (
            conn.execute(
                select(recon_relay_health_log)
                .where(
                    recon_relay_health_log.c.ROUTE_ID == route_id,
                    recon_relay_health_log.c.TARGET_SIDE == side,
                )
                .order_by(
                    recon_relay_health_log.c.CHECKED_AT.desc(),
                    recon_relay_health_log.c.ID.desc(),
                )
                .limit(1)
            )
            .mappings()
            .first()
        )

    eff_now = normalize_utc_naive(now)
    allow_private_net = str(route_row.get("ALLOW_PRIVATE_NET") or "N").upper() == "Y"
    is_mock_route = str(route_row.get("IS_MOCK_ROUTE") or "N").upper() == "Y"
    eff_allow_loopback = (
        allow_loopback_for_test
        if allow_loopback_for_test is not None
        else is_mock_loopback_allowed(health_url, is_mock_route=is_mock_route)
    )
    timeout_col = "A_PUSH_TIMEOUT_SEC" if side == "A" else "B_TIMEOUT_SEC"
    raw_timeout = int(route_row.get(timeout_col) or 5)
    probe_timeout = float(max(1, min(raw_timeout, 5)))

    # 2. Thực thi HTTP GET ngoài transaction DB
    resp = send_safe_http_request(
        method="GET",
        url=health_url,
        headers={"User-Agent": "ReconHub-Relay-Heartbeat/1.0"},
        timeout_sec=probe_timeout,
        allow_private_net=allow_private_net,
        allow_loopback_for_test=eff_allow_loopback,
        client=client,
        resolver=resolver,
    )

    # 3. Phân loại sức khỏe & cập nhật Circuit Breaker
    if 200 <= resp.status_code <= 299 and resp.error_code is None:
        health_status: Literal["UP", "DEGRADED", "DOWN"] = (
            "UP" if resp.latency_ms < _DEGRADED_LATENCY_MS else "DEGRADED"
        )
        error_message: str | None = None
    else:
        health_status = "DOWN"
        raw_err = resp.error_message or (f"HTTP {resp.status_code}" if resp.status_code else "Không nhận được phản hồi")
        error_message = str(raw_err)[:_MAX_ERROR_MSG_CHARS]

    prev_fails = int(prev_row["CONSECUTIVE_FAILS"] or 0) if prev_row is not None else 0
    prev_cb_state = str(prev_row["CB_STATE"] or "CLOSED").upper() if prev_row is not None else "CLOSED"
    prev_open_until = prev_row.get("CB_OPEN_UNTIL") if prev_row is not None else None

    if health_status in ("UP", "DEGRADED"):
        consecutive_fails = 0
        cb_state: Literal["CLOSED", "OPEN", "HALF_OPEN"] = "CLOSED"
        cb_open_until: datetime | None = None
    else:
        consecutive_fails = prev_fails + 1
        cb_fail_threshold = max(1, int(route_row.get("CB_FAIL_THRESHOLD") or 3))
        cb_open_seconds = max(5, int(route_row.get("CB_OPEN_SECONDS") or 60))
        was_half_open = prev_cb_state == "HALF_OPEN" or (
            prev_cb_state == "OPEN" and prev_open_until is not None and prev_open_until <= eff_now
        )
        if consecutive_fails >= cb_fail_threshold or was_half_open:
            cb_state = "OPEN"
            cb_open_until = eff_now + timedelta(seconds=cb_open_seconds)
        else:
            cb_state = "CLOSED"
            cb_open_until = None

    http_status_val: int | None = resp.status_code if resp.status_code > 0 else None

    # 4. Ghi ngắn bản ghi lịch sử Heartbeat vào RECON_RELAY_HEALTH_LOG
    with engine.begin() as conn:
        ins_res = conn.execute(
            recon_relay_health_log.insert().values(
                ROUTE_ID=route_id,
                TARGET_SIDE=side,
                HEALTH_STATUS=health_status,
                CB_STATE=cb_state,
                HTTP_STATUS=http_status_val,
                LATENCY_MS=int(resp.latency_ms),
                CONSECUTIVE_FAILS=consecutive_fails,
                CB_OPEN_UNTIL=cb_open_until,
                ERROR_MESSAGE=error_message,
                CHECKED_AT=eff_now,
            )
        )
        log_id = pk_from_insert(ins_res)

    return {
        "skipped": False,
        "id": log_id,
        "route_id": route_id,
        "route_code": route_code,
        "target_side": side,
        "health_status": health_status,
        "cb_state": cb_state,
        "http_status": http_status_val,
        "latency_ms": int(resp.latency_ms),
        "consecutive_fails": consecutive_fails,
        "cb_open_until": to_iso(cb_open_until),
        "error_message": error_message,
        "checked_at": to_iso(eff_now),
    }


def get_open_circuit_route_ids(
    engine: Engine,
    target_side: Literal["A", "B"] = "B",
    *,
    now: datetime | None = None,
) -> set[int]:
    """Trả về tập ID các tuyến đang bật có Circuit Breaker ở trạng thái OPEN còn hiệu lực (1 câu truy vấn)."""
    side = _normalize_side(target_side)
    eff_now = normalize_utc_naive(now)
    with engine.connect() as conn:
        latest_map = _load_latest_health_logs_batch(conn, target_side=side, active_routes_only=True)

    open_ids: set[int] = set()
    for (route_id, _row_side), row in latest_map.items():
        if str(row.get("CB_STATE") or "").upper() != "OPEN":
            continue
        open_until = row.get("CB_OPEN_UNTIL")
        if open_until is None or open_until > eff_now:
            open_ids.add(route_id)
    return open_ids


def get_open_circuit_route_ids_both(
    engine: Engine,
    *,
    now: datetime | None = None,
) -> tuple[set[int], set[int]]:
    """Trả về cặp tập ID tuyến đang bật mở Circuit Breaker cho cả 2 đầu `(open_a, open_b)` trong 1 truy vấn."""
    eff_now = normalize_utc_naive(now)
    with engine.connect() as conn:
        latest_map = _load_latest_health_logs_batch(conn, active_routes_only=True)

    open_a: set[int] = set()
    open_b: set[int] = set()
    for (route_id, row_side), row in latest_map.items():
        if str(row.get("CB_STATE") or "").upper() != "OPEN":
            continue
        open_until = row.get("CB_OPEN_UNTIL")
        if open_until is None or open_until > eff_now:
            if row_side == "A":
                open_a.add(route_id)
            elif row_side == "B":
                open_b.add(route_id)
    return open_a, open_b


def probe_due_routes(
    engine: Engine,
    *,
    now: datetime | None = None,
    client: httpx.Client | None = None,
    resolver: ResolverFn | None = None,
) -> dict[str, int]:
    """Quét mọi tuyến đang bật và thực hiện Heartbeat song song cho các đầu (A/B) đã đến chu kỳ HB_INTERVAL_SEC."""
    eff_now = normalize_utc_naive(now)
    with engine.connect() as conn:
        route_rows = [
            dict(r)
            for r in conn.execute(
                select(recon_relay_route)
                .where(recon_relay_route.c.IS_ACTIVE == "Y")
                .order_by(recon_relay_route.c.ID.asc())
            )
            .mappings()
            .all()
        ]
        if not route_rows:
            return {"probed": 0, "up": 0, "degraded": 0, "down": 0}
        route_ids = [int(r["ID"]) for r in route_rows]
        latest_map = _load_latest_health_logs_batch(conn, route_ids=route_ids)

    counts = {"probed": 0, "up": 0, "degraded": 0, "down": 0}
    sides: tuple[Literal["A", "B"], ...] = ("A", "B")
    due_tasks: list[tuple[dict[str, Any], Literal["A", "B"]]] = []

    for route_row in route_rows:
        route_id = int(route_row["ID"])
        interval_sec = max(10, int(route_row.get("HB_INTERVAL_SEC") or 60))
        for side in sides:
            health_col = "A_HEALTH_URL" if side == "A" else "B_HEALTH_URL"
            if not str(route_row.get(health_col) or "").strip():
                continue
            prev = latest_map.get((route_id, side))
            if prev is not None and prev.get("CHECKED_AT") is not None:
                elapsed = (eff_now - prev["CHECKED_AT"]).total_seconds()
                if elapsed < interval_sec:
                    continue
            due_tasks.append((route_row, side))

    if not due_tasks:
        return counts

    def _tally(res: dict[str, Any]) -> None:
        if res.get("skipped"):
            return
        counts["probed"] += 1
        st = str(res.get("health_status") or "").upper()
        if st == "UP":
            counts["up"] += 1
        elif st == "DEGRADED":
            counts["degraded"] += 1
        else:
            counts["down"] += 1

    if len(due_tasks) == 1:
        r_row, r_side = due_tasks[0]
        _tally(
            probe_route_endpoint(
                engine,
                r_row,
                r_side,
                now=eff_now,
                client=client,
                resolver=resolver,
            )
        )
        return counts

    with ThreadPoolExecutor(max_workers=min(4, len(due_tasks)), thread_name_prefix="relay-hb") as pool:
        futures = [
            pool.submit(
                probe_route_endpoint,
                engine,
                r_row,
                r_side,
                now=eff_now,
                client=client,
                resolver=resolver,
            )
            for r_row, r_side in due_tasks
        ]
        for fut in as_completed(futures):
            _tally(fut.result())

    return counts


def _serialize_endpoint_side(
    latest_row: Mapping[Any, Any] | None,
    health_url: str | None,
    eff_now: datetime,
) -> dict[str, Any]:
    if latest_row is None:
        return {
            "health_url": health_url,
            "configured": bool(str(health_url or "").strip()),
            "health_status": "UNKNOWN",
            "cb_state": "CLOSED",
            "circuit_open": False,
            "http_status": None,
            "latency_ms": None,
            "consecutive_fails": 0,
            "cb_open_until": None,
            "error_message": None,
            "checked_at": None,
        }
    raw_cb = str(latest_row.get("CB_STATE") or "CLOSED").upper()
    open_until = latest_row.get("CB_OPEN_UNTIL")
    is_open_now = raw_cb == "OPEN" and (open_until is None or open_until > eff_now)
    effective_cb = "HALF_OPEN" if (raw_cb == "OPEN" and not is_open_now) else raw_cb
    return {
        "health_url": health_url,
        "configured": bool(str(health_url or "").strip()),
        "health_status": str(latest_row["HEALTH_STATUS"]),
        "cb_state": effective_cb,
        "circuit_open": is_open_now,
        "http_status": int(latest_row["HTTP_STATUS"]) if latest_row.get("HTTP_STATUS") is not None else None,
        "latency_ms": int(latest_row["LATENCY_MS"]) if latest_row.get("LATENCY_MS") is not None else None,
        "consecutive_fails": int(latest_row.get("CONSECUTIVE_FAILS") or 0),
        "cb_open_until": to_iso(open_until),
        "error_message": latest_row.get("ERROR_MESSAGE"),
        "checked_at": to_iso(latest_row.get("CHECKED_AT")),
    }


@service
@requires_menu("message_relay")
def get_relay_health_overview(ctx: Ctx, *, engine: Engine | None = None) -> dict[str, Any]:
    """Tổng quan sức khỏe Worker Relay, KPI hàng đợi/Circuit Breaker, trạng thái A/B và 50 log Heartbeat gần nhất."""
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    eff_now = utc_now_naive()
    worker_hb = get_relay_worker_heartbeat(eng, now=eff_now)

    with eng.connect() as conn:
        routes = (
            conn.execute(select(recon_relay_route).order_by(recon_relay_route.c.CODE.asc(), recon_relay_route.c.ID.asc()))
            .mappings()
            .all()
        )
        latest_map = _load_latest_health_logs_batch(conn)

        msg_agg = (
            conn.execute(
                select(
                    func.sum(case((recon_relay_message.c.OVERALL_STATUS == "WAITING_B_RESULT", 1), else_=0)).label(
                        "WAITING_B"
                    ),
                    func.sum(case((recon_relay_message.c.OVERALL_STATUS == "DLQ", 1), else_=0)).label("DLQ_CNT"),
                )
            )
            .mappings()
            .first()
        )

        recent_rows = (
            conn.execute(
                select(
                    recon_relay_health_log,
                    recon_relay_route.c.CODE.label("ROUTE_CODE"),
                )
                .select_from(
                    recon_relay_health_log.join(
                        recon_relay_route,
                        recon_relay_route.c.ID == recon_relay_health_log.c.ROUTE_ID,
                    )
                )
                .order_by(
                    recon_relay_health_log.c.CHECKED_AT.desc(),
                    recon_relay_health_log.c.ID.desc(),
                )
                .limit(_RECENT_HEALTH_LOGS_LIMIT)
            )
            .mappings()
            .all()
        )

    endpoints_up = 0
    endpoints_degraded = 0
    endpoints_down = 0
    circuits_open = 0
    endpoints: list[dict[str, Any]] = []

    for r in routes:
        rid = int(r["ID"])
        side_a = _serialize_endpoint_side(latest_map.get((rid, "A")), r.get("A_HEALTH_URL"), eff_now)
        side_b = _serialize_endpoint_side(latest_map.get((rid, "B")), r.get("B_HEALTH_URL"), eff_now)
        for s_obj in (side_a, side_b):
            st = s_obj["health_status"]
            if st == "UP":
                endpoints_up += 1
            elif st == "DEGRADED":
                endpoints_degraded += 1
            elif st == "DOWN":
                endpoints_down += 1
            if s_obj["circuit_open"]:
                circuits_open += 1

        endpoints.append(
            {
                "route_id": rid,
                "route_code": str(r["CODE"]),
                "route_name": str(r["NAME"]),
                "is_active": str(r["IS_ACTIVE"]).upper() == "Y",
                "is_mock_route": str(r["IS_MOCK_ROUTE"]).upper() == "Y",
                "hb_interval_sec": int(r.get("HB_INTERVAL_SEC") or 60),
                "a_health_url": r.get("A_HEALTH_URL"),
                "b_health_url": r.get("B_HEALTH_URL"),
                "side_a": side_a,
                "side_b": side_b,
            }
        )

    waiting_b = int(msg_agg["WAITING_B"] or 0) if msg_agg is not None else 0
    dlq_count = int(msg_agg["DLQ_CNT"] or 0) if msg_agg is not None else 0
    kpi = {
        "routes_total": len(routes),
        "routes_active": sum(1 for r in routes if str(r["IS_ACTIVE"]).upper() == "Y"),
        "endpoints_up": endpoints_up,
        "endpoints_degraded": endpoints_degraded,
        "endpoints_down": endpoints_down,
        "circuits_open": circuits_open,
        "waiting_b": waiting_b,
        "dlq_count": dlq_count,
        "mock_b_enabled": bool(get_settings().RECON_RELAY_ENABLE_MOCK_B),
    }

    recent_logs = [_serialize_health_log(row) for row in recent_rows]
    return {
        "worker_heartbeat": worker_hb,
        "kpi": kpi,
        "endpoints": endpoints,
        "recent_logs": recent_logs,
    }


@service
@requires_menu("message_relay")
def ping_relay_route_now(
    ctx: Ctx,
    route_id: int,
    target_side: Literal["A", "B"] = "B",
    *,
    client: httpx.Client | None = None,
    resolver: ResolverFn | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Chủ động gửi yêu cầu Heartbeat kiểm tra ngay 1 đầu (A hoặc B) của tuyến trung chuyển."""
    eng = engine if engine is not None else get_recon_engine()
    if not has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR", engine=eng):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên (ADMIN), Chủ mẫu (TEMPLATE_OWNER) hoặc Vận hành (OPERATOR) mới được kiểm tra Heartbeat.",
        )

    try:
        side = _normalize_side(target_side)
    except ValueError as exc:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc

    with eng.connect() as conn:
        route_row = (
            conn.execute(select(recon_relay_route).where(recon_relay_route.c.ID == int(route_id)))
            .mappings()
            .first()
        )
    if route_row is None:
        raise ServiceError(
            ErrorCode.RELAY_ROUTE_NOT_FOUND,
            f"Không tìm thấy tuyến trung chuyển API với id={route_id}.",
        )

    return probe_route_endpoint(
        eng,
        dict(route_row),
        side,
        client=client,
        resolver=resolver,
    )


@service
@requires_menu("message_relay")
def ping_all_relay_routes_now(
    ctx: Ctx,
    *,
    client: httpx.Client | None = None,
    resolver: ResolverFn | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Chủ động kiểm tra Heartbeat song song cho toàn bộ đầu cuối (A/B) đã khai báo URL sức khỏe."""
    eng = engine if engine is not None else get_recon_engine()
    if not has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR", engine=eng):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên (ADMIN), Chủ mẫu (TEMPLATE_OWNER) hoặc Vận hành (OPERATOR) mới được kiểm tra Heartbeat.",
        )

    with eng.connect() as conn:
        route_rows = [
            dict(r)
            for r in conn.execute(
                select(recon_relay_route)
                .where(
                    or_(
                        recon_relay_route.c.A_HEALTH_URL.is_not(None),
                        recon_relay_route.c.B_HEALTH_URL.is_not(None),
                    )
                )
                .order_by(recon_relay_route.c.CODE.asc(), recon_relay_route.c.ID.asc())
            )
            .mappings()
            .all()
        ]

    tasks: list[tuple[dict[str, Any], Literal["A", "B"]]] = []
    sides: tuple[Literal["A", "B"], ...] = ("B", "A")
    for route_row in route_rows:
        for side in sides:
            health_col = "A_HEALTH_URL" if side == "A" else "B_HEALTH_URL"
            if str(route_row.get(health_col) or "").strip():
                tasks.append((route_row, side))

    if not tasks:
        return {"probed": 0, "up": 0, "degraded": 0, "down": 0, "results": []}

    def _run_tasks(active_client: httpx.Client) -> list[dict[str, Any]]:
        if len(tasks) == 1:
            r_row, r_side = tasks[0]
            return [
                probe_route_endpoint(
                    eng,
                    r_row,
                    r_side,
                    client=active_client,
                    resolver=resolver,
                )
            ]
        out_results: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=min(4, len(tasks)), thread_name_prefix="relay-ping-all") as pool:
            futures = [
                pool.submit(
                    probe_route_endpoint,
                    eng,
                    r_row,
                    r_side,
                    client=active_client,
                    resolver=resolver,
                )
                for r_row, r_side in tasks
            ]
            for fut in as_completed(futures):
                out_results.append(fut.result())
        return out_results

    if client is not None:
        raw_results = _run_tasks(client)
    else:
        with httpx.Client(follow_redirects=False) as owned_client:
            raw_results = _run_tasks(owned_client)

    results = [r for r in raw_results if not r.get("skipped")]
    up_cnt = sum(1 for r in results if str(r.get("health_status") or "").upper() == "UP")
    degraded_cnt = sum(1 for r in results if str(r.get("health_status") or "").upper() == "DEGRADED")
    down_cnt = sum(1 for r in results if str(r.get("health_status") or "").upper() not in ("UP", "DEGRADED"))
    return {
        "probed": len(results),
        "up": up_cnt,
        "degraded": degraded_cnt,
        "down": down_cnt,
        "results": results,
    }


@service
@requires_menu("message_relay")
def set_mock_b_health_mode_service(
    ctx: Ctx,
    mode: Literal["UP", "DEGRADED", "DOWN"],
    *,
    engine: Engine | None = None,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Chuyển trạng thái giả lập sức khỏe của Mock System B (UP/DEGRADED/DOWN) có kiểm quyền server-side."""
    eng = engine if engine is not None else get_recon_engine()
    if not has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR", engine=eng):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên (ADMIN), Chủ mẫu (TEMPLATE_OWNER) hoặc Vận hành (OPERATOR) mới được điều khiển Mock System B.",
        )
    if not bool(get_settings().RECON_RELAY_ENABLE_MOCK_B):
        raise ServiceError(
            ErrorCode.RELAY_MOCK_DISABLED,
            "Chế độ giả lập Mock System B đang tắt (RECON_RELAY_ENABLE_MOCK_B=false).",
        )

    norm_mode = str(mode or "").strip().upper()
    if norm_mode not in ("UP", "DEGRADED", "DOWN"):
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Chế độ sức khỏe Mock System B không hợp lệ: {mode!r} (chỉ chấp nhận UP, DEGRADED, DOWN).",
        )
    typed_mode = cast(Literal["UP", "DEGRADED", "DOWN"], norm_mode)

    from relay_api.mock_b import set_mock_b_health_mode

    set_mock_b_health_mode(typed_mode)

    relay_base = get_relay_public_base_url().strip().rstrip("/")
    health_mode_url = f"{relay_base}/mock/system-b/health-mode"
    if is_mock_loopback_allowed(health_mode_url, is_mock_route=True):
        send_safe_http_request(
            method="POST",
            url=health_mode_url,
            headers={"Content-Type": "application/json; charset=utf-8"},
            content=json.dumps({"mode": typed_mode}).encode("utf-8"),
            timeout_sec=3.0,
            allow_private_net=False,
            allow_loopback_for_test=True,
            client=client,
        )

    return {"mode": typed_mode, "ok": True}
