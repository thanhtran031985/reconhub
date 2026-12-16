"""Integration tests End-to-End cho FastAPI Relay API + Mock System B + RelayWorker (Task 1014)."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update

from app.core.config import get_settings
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.engine import get_sqlite_engine
from app.db.metadata import (
    metadata,
    recon_menu,
    recon_relay_health_log,
    recon_relay_hop_log,
    recon_relay_message,
    recon_relay_route,
    recon_role,
    recon_role_menu,
    recon_user,
)
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache
from app.services.relay_heartbeat import get_open_circuit_route_ids
from app.services.relay_message import replay_relay_message, scan_b_timeouts
from app.services.relay_route import ensure_default_mock_route
from relay_api.main import create_relay_app
from relay_api.mock_b import get_last_mock_b_callback_info, reset_mock_state
from tests.conftest import seed_perm_basics
from worker.relay_runner import RelayWorker


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _seed_isolated_relay_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, enable_mock_b: bool) -> tuple[Engine, Ctx]:
    """Khởi tạo SQLite RECON_APP cô lập (WAL + busy_timeout) kèm quyền ADMIN & menu message_relay."""
    db_file = tmp_path / "relay_e2e.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)

    engine = get_sqlite_engine(f"sqlite:///{db_file.as_posix()}")
    metadata.create_all(engine)

    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.db.engine.get_db_engine", lambda db_url=None: engine)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.relay_route.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.relay_heartbeat.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.relay_message.get_recon_engine", lambda: engine)

    settings = get_settings()
    monkeypatch.setattr(settings, "RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setattr(settings, "RECON_RELAY_ENABLE_MOCK_B", enable_mock_b)

    clear_perm_cache()
    sync_from_code(engine)

    now = utc_now_naive()
    with engine.begin() as conn:
        conn.execute(
            recon_user.insert().values(
                ID=1,
                USERNAME="admin_relay_e2e",
                FULL_NAME="Admin Relay E2E",
                PASSWORD_HASH="argon2id$test",
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                FAILED_COUNT=0,
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

    seed_perm_basics(engine, {1: ["ADMIN"]})

    with engine.begin() as conn:
        existing_menu = conn.execute(
            select(recon_menu.c.CODE).where(recon_menu.c.CODE == "message_relay")
        ).scalar_one_or_none()
        if existing_menu is None:
            conn.execute(
                recon_menu.insert().values(
                    CODE="message_relay",
                    PATH="/message-relay",
                    ICON="lucide:arrow-left-right",
                    SOURCE_LABEL="Trung chuyển API",
                    SOURCE_GROUP="CAU_HINH",
                    SOURCE_ORDER=95,
                    IS_HIDEABLE="Y",
                    IS_HIDDEN="N",
                    IS_NEW="N",
                    IS_REMOVED="N",
                    SYNCED_AT=now,
                    UPDATED_BY="system",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        admin_role_id = conn.execute(
            select(recon_role.c.ID).where(recon_role.c.CODE == "ADMIN")
        ).scalar_one()
        existing_rm = conn.execute(
            select(recon_role_menu.c.ROLE_ID).where(
                recon_role_menu.c.ROLE_ID == int(admin_role_id),
                recon_role_menu.c.MENU_CODE == "message_relay",
            )
        ).scalar_one_or_none()
        if existing_rm is None:
            conn.execute(
                recon_role_menu.insert().values(
                    ROLE_ID=int(admin_role_id),
                    MENU_CODE="message_relay",
                    GRANTED_BY="system",
                    GRANTED_AT=now,
                )
            )

    clear_perm_cache()
    admin_ctx = Ctx(user_id=1, username="admin_relay_e2e", full_name="Admin Relay E2E", roles=["ADMIN"])
    return engine, admin_ctx


def _wait_until(
    predicate: Callable[[], Any],
    *,
    timeout_sec: float = 10.0,
    interval_sec: float = 0.05,
    desc: str = "condition",
) -> Any:
    deadline = time.monotonic() + timeout_sec
    last_val: Any = None
    while time.monotonic() < deadline:
        last_val = predicate()
        if last_val:
            return last_val
        time.sleep(interval_sec)
    raise AssertionError(f"Quá thời gian chờ ({timeout_sec}s) cho điều kiện: {desc} (last={last_val!r})")


def _load_msg_by_corr(engine: Engine, correlation_id: str) -> dict[str, Any]:
    with engine.connect() as conn:
        row = (
            conn.execute(
                select(recon_relay_message).where(recon_relay_message.c.CORRELATION_ID == correlation_id)
            )
            .mappings()
            .one()
        )
        return dict(row)


def _load_hops(engine: Engine, message_id: int) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = (
            conn.execute(
                select(recon_relay_hop_log)
                .where(recon_relay_hop_log.c.MESSAGE_ID == int(message_id))
                .order_by(recon_relay_hop_log.c.CREATED_AT.asc(), recon_relay_hop_log.c.ID.asc())
            )
            .mappings()
            .all()
        )
        return [dict(r) for r in rows]


@dataclass
class LiveRelayEnv:
    engine: Engine
    admin_ctx: Ctx
    base_url: str
    route_id: int
    route_code: str
    a_secret: str
    client: httpx.Client


@pytest.fixture()
def live_relay_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[LiveRelayEnv]:
    """Khởi chạy FastAPI thật (uvicorn cổng động) + Mock System B/A + RelayWorker nền trên SQLite cô lập."""
    reset_mock_state()
    engine, admin_ctx = _seed_isolated_relay_db(tmp_path, monkeypatch, enable_mock_b=True)
    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"

    settings = get_settings()
    monkeypatch.setattr(settings, "RECON_RELAY_PUBLIC_BASE_URL", base_url)

    route_res = ensure_default_mock_route(admin_ctx, public_base_url=base_url, engine=engine)
    assert route_res.ok and route_res.data is not None, f"Không tạo được tuyến MOCK_DEMO_B: {route_res}"
    route_data = route_res.data
    a_secret = str(route_data["plain_a_secret"])
    route_id = int(route_data["id"])
    route_code = str(route_data["code"])

    relay_app = create_relay_app(engine=engine, enable_mock_b=True)
    uv_config = uvicorn.Config(
        relay_app,
        host="127.0.0.1",
        port=port,
        log_level="error",
        access_log=False,
    )
    server = uvicorn.Server(uv_config)
    server_thread = threading.Thread(target=server.run, name="relay-uvicorn-test", daemon=True)
    server_thread.start()

    client = httpx.Client(base_url=base_url, timeout=10.0)
    try:
        _wait_until(
            lambda: _is_server_ready(client),
            timeout_sec=10.0,
            interval_sec=0.05,
            desc="uvicorn relay server ready",
        )

        stop_event = threading.Event()
        worker = RelayWorker(
            poll_interval=0.1,
            engine=engine,
            max_workers=4,
            worker_id="relay-e2e-worker",
            enable_heartbeat_probe=False,
        )
        worker_thread = threading.Thread(
            target=worker.run,
            args=(stop_event,),
            name="relay-worker-test",
            daemon=True,
        )
        worker_thread.start()

        try:
            yield LiveRelayEnv(
                engine=engine,
                admin_ctx=admin_ctx,
                base_url=base_url,
                route_id=route_id,
                route_code=route_code,
                a_secret=a_secret,
                client=client,
            )
        finally:
            stop_event.set()
            worker_thread.join(timeout=5.0)
    finally:
        client.close()
        server.should_exit = True
        server_thread.join(timeout=5.0)
        reset_mock_state()
        engine.dispose()


def _is_server_ready(client: httpx.Client) -> bool:
    try:
        r = client.get("/api/v1/relay/health")
        return r.status_code == 200
    except httpx.HTTPError:
        return False


# ---------------------------------------------------------------------------
# 1. Mock Router Toggle, OpenAPI Docs & Health Endpoint
# ---------------------------------------------------------------------------


def test_mock_router_disabled_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Khi enable_mock_b=False, mọi endpoint /mock/* phải trả 404 và /health báo mock_b_enabled=False."""
    engine, _ = _seed_isolated_relay_db(tmp_path, monkeypatch, enable_mock_b=False)
    try:
        app = create_relay_app(engine=engine, enable_mock_b=False)
        with TestClient(app) as tc:
            resp_mock = tc.post("/mock/system-b/receive", json={"order_id": "X-1"})
            assert resp_mock.status_code == 404

            resp_health = tc.get("/api/v1/relay/health")
            assert resp_health.status_code == 200
            body = resp_health.json()
            assert body["status"] == "ok"
            assert body["mock_b_enabled"] is False
    finally:
        engine.dispose()


def test_openapi_docs_and_health_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Swagger /docs hoạt động, OpenAPI đủ 4 đường dẫn Relay và /health phản ánh nhịp tim RelayWorker."""
    engine, _ = _seed_isolated_relay_db(tmp_path, monkeypatch, enable_mock_b=False)
    try:
        app = create_relay_app(engine=engine, enable_mock_b=False)
        worker = RelayWorker(
            engine=engine,
            worker_id="relay-health-check-worker",
            enable_heartbeat_probe=False,
        )
        stats = worker.run_once()
        assert stats["sent_b"] == 0
        assert stats["pushed_a"] == 0

        with TestClient(app) as tc:
            docs_resp = tc.get("/docs")
            assert docs_resp.status_code == 200

            openapi_resp = tc.get("/openapi.json")
            assert openapi_resp.status_code == 200
            paths = openapi_resp.json().get("paths", {})
            assert "/api/v1/relay/{route_code}" in paths
            assert "/api/v1/relay/callbacks/{correlation_id}" in paths
            assert "/api/v1/relay/messages/{correlation_id}" in paths
            assert "/api/v1/relay/health" in paths

            health_resp = tc.get("/api/v1/relay/health")
            assert health_resp.status_code == 200
            health_body = health_resp.json()
            assert health_body["status"] == "ok"
            assert health_body["database"] == "ok"
            assert health_body["worker"]["alive"] is True
            assert health_body["worker"]["worker_id"] == "relay-health-check-worker"
        worker.close()
    finally:
        engine.dispose()


def test_fastapi_streaming_413_content_length_and_chunked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finding #16: FastAPI chặn payload vượt giới hạn cho cả Content-Length và chunked stream."""
    from relay_api import main as relay_main

    engine, _ = _seed_isolated_relay_db(tmp_path, monkeypatch, enable_mock_b=False)
    monkeypatch.setattr(relay_main, "_TRANSPORT_MAX_BODY_BYTES", 1024)
    try:
        app = create_relay_app(engine=engine, enable_mock_b=False)
        with TestClient(app) as tc:
            # 1. Vượt giới hạn qua Content-Length
            r_cl = tc.post(
                "/api/v1/relay/ANY_ROUTE",
                content=b"x" * 2048,
                headers={"Content-Type": "application/json"},
            )
            assert r_cl.status_code == 413
            assert r_cl.json()["code"] == "RELAY_PAYLOAD_TOO_LARGE"

            # 2. Vượt giới hạn qua chunked stream (không khai báo Content-Length)
            def _chunk_gen() -> Iterator[bytes]:
                for _ in range(5):
                    yield b"y" * 300

            r_chunked = tc.post(
                "/api/v1/relay/ANY_ROUTE",
                content=_chunk_gen(),
                headers={"Content-Type": "application/json"},
            )
            assert r_chunked.status_code == 413
            assert r_chunked.json()["code"] == "RELAY_PAYLOAD_TOO_LARGE"
    finally:
        engine.dispose()


def test_mock_b_ssrf_callback_url_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Finding #9: Mock System B từ chối callback_url trỏ ngoài loopback hoặc ngoài /api/v1/relay/callbacks/."""
    engine, _ = _seed_isolated_relay_db(tmp_path, monkeypatch, enable_mock_b=True)
    try:
        app = create_relay_app(engine=engine, enable_mock_b=True)
        with TestClient(app) as tc:
            for unsafe_cb in (
                "http://169.254.169.254/latest/meta-data/",
                "https://evil.example.com/api/v1/relay/callbacks/corr-1",
                "http://127.0.0.1:8060/admin/secret",
                "http://127.0.0.1:8050/api/v1/relay/callbacks/../../../../secret",
                "http://127.0.0.1:8050/api/v1/relay/callbacks/%2e%2e/%2e%2e/secret",
                "http://127.0.0.1:8050/api/v1/relay/callbacks/%252e%252e/secret",
            ):
                resp = tc.post(
                    "/mock/system-b/receive",
                    json={
                        "order_id": "SSRF-1",
                        "callback": {
                            "url": unsafe_cb,
                            "token": "tok-1",
                            "correlation_id": "corr-ssrf",
                        },
                    },
                )
                assert resp.status_code == 400
                body = resp.json()
                assert body["ok"] is False
                assert body["code"] == "SSRF_BLOCKED"
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# 2. End-to-End 5 Kịch bản Mock System B + Circuit Breaker
# ---------------------------------------------------------------------------


def test_e2e_scenario_1_success_push_and_pull(live_relay_env: LiveRelayEnv) -> None:
    """Kịch bản 1 (SUCCESS): A -> 202 (<1s) -> B ACK -> B Callback -> Push A DELIVERED & Pull A đủ 5 bước."""
    env = live_relay_env
    auth_hdrs = {
        "Authorization": f"Bearer {env.a_secret}",
        "Idempotency-Key": "idem-e2e-success-1",
        "X-External-Ref": "INV-2026-001",
    }

    t0 = time.monotonic()
    resp = env.client.post(
        f"/api/v1/relay/{env.route_code}",
        headers=auth_hdrs,
        json={"order_id": "ORD-E2E-1", "amount": 250000, "scenario": "SUCCESS", "delay_ms": 100},
    )
    elapsed = time.monotonic() - t0

    assert resp.status_code == 202
    assert elapsed < 1.0
    accepted = resp.json()
    corr = str(accepted["correlation_id"])
    assert accepted["ok"] is True
    assert accepted["overall_status"] == "ACCEPTED"

    # Chờ hoàn tất cả Push về Mock A
    msg = _wait_until(
        lambda: (
            m
            if (m := _load_msg_by_corr(env.engine, corr))["OVERALL_STATUS"] == "COMPLETED"
            and m["A_PUSH_STATUS"] == "DELIVERED"
            else None
        ),
        timeout_sec=10.0,
        desc="Scenario 1 COMPLETED + DELIVERED",
    )
    assert msg["B_STATUS"] == "CALLBACK_RECEIVED"
    assert str(msg["B_ACK_REF"] or "").startswith("B-ACK-")

    # Kiểm tra Mock A đã nhận Push đúng correlation_id
    rec_resp = env.client.get("/mock/system-a/received")
    assert rec_resp.status_code == 200
    received_corrs = [item["correlation_id"] for item in rec_resp.json()["items"]]
    assert corr in received_corrs

    # Kiểm tra A chủ động Pull trạng thái & kết quả
    pull_resp = env.client.get(
        f"/api/v1/relay/messages/{corr}",
        headers={"Authorization": f"Bearer {env.a_secret}"},
    )
    assert pull_resp.status_code == 200
    pull_data = pull_resp.json()
    assert pull_data["overall_status"] == "COMPLETED"
    assert pull_data["result_available"] is True
    assert pull_data["result_payload"]["status"] == "SUCCESS"
    assert pull_data["result_payload"]["result"]["processed_by"] == "mock-system-b"
    assert pull_data["a_pull_count"] >= 1
    assert len(pull_data["steps"]) == 5
    step_keys = [s["step_key"] for s in pull_data["steps"]]
    assert step_keys == ["A_IN", "B_ACK", "B_CALLBACK", "PUSH_A", "PULL_A"]
    assert all(s["status"] == "DONE" for s in pull_data["steps"])


def test_e2e_scenario_2_slow_success_pull_retry_after_then_complete(live_relay_env: LiveRelayEnv) -> None:
    """Kịch bản 2 (SLOW_SUCCESS, delay 1200ms): Pull ngay sau ACK thấy WAITING_B_RESULT + Retry-After, sau đó COMPLETED."""
    env = live_relay_env
    resp = env.client.post(
        f"/api/v1/relay/{env.route_code}",
        headers={
            "Authorization": f"Bearer {env.a_secret}",
            "Idempotency-Key": "idem-e2e-slow-2",
        },
        json={"order_id": "ORD-SLOW-2", "scenario": "SLOW_SUCCESS", "delay_ms": 1200},
    )
    assert resp.status_code == 202
    corr = str(resp.json()["correlation_id"])

    # Chờ ngay khi Worker nhận ACK từ B và chuyển sang WAITING_B_RESULT
    _wait_until(
        lambda: _load_msg_by_corr(env.engine, corr)["B_STATUS"] == "WAITING_B_RESULT",
        timeout_sec=5.0,
        interval_sec=0.03,
        desc="Scenario 2 WAITING_B_RESULT",
    )

    # Pull ngay trong lúc B đang xử lý chậm -> phải có Retry-After và result_available=False
    pull_waiting = env.client.get(
        f"/api/v1/relay/messages/{corr}",
        headers={"Authorization": f"Bearer {env.a_secret}"},
    )
    assert pull_waiting.status_code == 200
    assert "retry-after" in {k.lower() for k in pull_waiting.headers.keys()}
    waiting_body = pull_waiting.json()
    assert waiting_body["overall_status"] == "WAITING_B_RESULT"
    assert waiting_body["b_status"] == "WAITING_B_RESULT"
    assert waiting_body["result_available"] is False

    # Chờ callback sau 1200ms hoàn tất
    _wait_until(
        lambda: _load_msg_by_corr(env.engine, corr)["OVERALL_STATUS"] == "COMPLETED",
        timeout_sec=10.0,
        desc="Scenario 2 COMPLETED",
    )

    pull_done = env.client.get(
        f"/api/v1/relay/messages/{corr}",
        headers={"Authorization": f"Bearer {env.a_secret}"},
    )
    assert pull_done.status_code == 200
    assert "retry-after" not in {k.lower() for k in pull_done.headers.keys()}
    done_body = pull_done.json()
    assert done_body["overall_status"] == "COMPLETED"
    assert done_body["result_available"] is True
    assert done_body["a_pull_count"] >= 2


def test_e2e_scenario_3_reject_ack_500(live_relay_env: LiveRelayEnv) -> None:
    """Kịch bản 3 (REJECT_ACK_500): Mock B trả HTTP 500 -> chuyển SEND_B_FAILED và ghi Hop Log lỗi."""
    env = live_relay_env
    resp = env.client.post(
        f"/api/v1/relay/{env.route_code}",
        headers={
            "Authorization": f"Bearer {env.a_secret}",
            "Idempotency-Key": "idem-e2e-ack500-3",
        },
        json={"order_id": "ORD-ERR-3", "scenario": "REJECT_ACK_500"},
    )
    assert resp.status_code == 202
    corr = str(resp.json()["correlation_id"])

    msg = _wait_until(
        lambda: (
            m
            if (m := _load_msg_by_corr(env.engine, corr))["OVERALL_STATUS"] == "SEND_B_FAILED"
            and int(m["B_ATTEMPT_COUNT"]) >= 1
            else None
        ),
        timeout_sec=10.0,
        desc="Scenario 3 SEND_B_FAILED",
    )
    assert msg["LAST_ERROR_CODE"] == "HTTP_500"

    hops = _load_hops(env.engine, int(msg["ID"]))
    send_b_errors = [h for h in hops if h["HOP_TYPE"] == "SEND_TO_B" and h["HOP_STATUS"] == "ERROR"]
    assert len(send_b_errors) >= 1
    assert send_b_errors[0]["HTTP_STATUS"] == 500


def test_e2e_scenario_4_timeout_no_callback_then_late_callback(live_relay_env: LiveRelayEnv) -> None:
    """Kịch bản 4 (TIMEOUT_NO_CALLBACK + LATE_CALLBACK): quá hạn chờ B -> TIMEOUT_WAITING_B -> gọi bù Late Callback vẫn giao về A."""
    env = live_relay_env

    # Cấu hình tuyến có b_wait_timeout_sec=1 (ngắn) theo yêu cầu kịch bản
    with env.engine.begin() as conn:
        conn.execute(
            update(recon_relay_route)
            .where(recon_relay_route.c.ID == env.route_id)
            .values(B_WAIT_TIMEOUT_SEC=1, B_LATE_CALLBACK_POLICY="ACCEPT_AND_DELIVER")
        )

    resp = env.client.post(
        f"/api/v1/relay/{env.route_code}",
        headers={
            "Authorization": f"Bearer {env.a_secret}",
            "Idempotency-Key": "idem-e2e-timeout-4",
        },
        json={"order_id": "ORD-TIMEOUT-4", "scenario": "TIMEOUT_NO_CALLBACK"},
    )
    assert resp.status_code == 202
    corr = str(resp.json()["correlation_id"])

    # Chờ Mock B ACK 202 nhưng không gửi callback
    msg_waiting = _wait_until(
        lambda: (
            m
            if (m := _load_msg_by_corr(env.engine, corr))["B_STATUS"] == "WAITING_B_RESULT"
            else None
        ),
        timeout_sec=10.0,
        desc="Scenario 4 WAITING_B_RESULT",
    )
    cb_info = get_last_mock_b_callback_info(corr)
    assert cb_info is not None
    assert cb_info["callback_url"].endswith(f"/api/v1/relay/callbacks/{corr}")
    assert cb_info["callback_token"]

    # Quét quá hạn SLA chờ B (mốc tương lai > B_DEADLINE_AT)
    timed_out = scan_b_timeouts(env.engine, now=utc_now_naive() + timedelta(seconds=15))
    assert timed_out >= 1

    msg_timeout = _load_msg_by_corr(env.engine, corr)
    assert msg_timeout["B_STATUS"] == "TIMEOUT_WAITING_B"
    assert msg_timeout["OVERALL_STATUS"] == "TIMEOUT_WAITING_B"

    # Kích hoạt Late Callback thủ công từ thông tin Mock B đã nhận ở Pha 1
    late_resp = env.client.post(
        cb_info["callback_url"],
        headers={"X-Callback-Token": cb_info["callback_token"]},
        json={
            "status": "SUCCESS",
            "correlation_id": corr,
            "b_ack_ref": cb_info["b_ack_ref"],
            "result": {"late_recovered": True},
        },
    )
    assert late_resp.status_code == 200
    late_body = late_resp.json()
    assert late_body["ok"] is True
    assert late_body["late_callback"] is True
    assert late_body["b_status"] == "CALLBACK_RECEIVED"

    # Worker tự động đẩy kết quả Late Callback về Mock A
    msg_final = _wait_until(
        lambda: (
            m
            if (m := _load_msg_by_corr(env.engine, corr))["OVERALL_STATUS"] == "COMPLETED"
            and m["A_PUSH_STATUS"] == "DELIVERED"
            else None
        ),
        timeout_sec=10.0,
        desc="Scenario 4 LATE_CALLBACK delivered",
    )
    assert msg_final["B_STATUS"] == "CALLBACK_RECEIVED"

    hops = _load_hops(env.engine, int(msg_waiting["ID"]))
    hop_types = [h["HOP_TYPE"] for h in hops]
    assert "TIMEOUT" in hop_types
    assert "LATE_CALLBACK" in hop_types
    assert "PUSH_TO_A" in hop_types

    rec_items = env.client.get("/mock/system-a/received").json()["items"]
    assert any(item["correlation_id"] == corr for item in rec_items)


def test_e2e_scenario_5_callback_business_error_push_fail_pull_ok_replay_to_a(
    live_relay_env: LiveRelayEnv,
) -> None:
    """Kịch bản 5: B trả lỗi nghiệp vụ + Push A lỗi -> Pull A vẫn đọc được lỗi từ B -> Replay TO_A không gọi lại B."""
    env = live_relay_env

    # 1. Bật chế độ Mock A trả 500 khi nhận Push
    fail_on = env.client.post("/mock/system-a/fail-mode", json={"fail_push": True})
    assert fail_on.status_code == 200
    assert fail_on.json()["fail_push"] is True

    # 2. A gửi thông điệp với kịch bản CALLBACK_BUSINESS_ERROR
    resp = env.client.post(
        f"/api/v1/relay/{env.route_code}",
        headers={
            "Authorization": f"Bearer {env.a_secret}",
            "Idempotency-Key": "idem-e2e-bizerr-5",
        },
        json={"order_id": "ORD-BIZERR-5", "scenario": "CALLBACK_BUSINESS_ERROR", "delay_ms": 100},
    )
    assert resp.status_code == 202
    corr = str(resp.json()["correlation_id"])

    # 3. Chờ B callback lỗi nghiệp vụ và Push A thất bại (PUSH_A_FAILED hoặc DLQ)
    msg_failed = _wait_until(
        lambda: (
            m
            if (m := _load_msg_by_corr(env.engine, corr))["B_STATUS"] == "CALLBACK_ERROR"
            and m["OVERALL_STATUS"] in ("PUSH_A_FAILED", "DLQ")
            and int(m["A_PUSH_ATTEMPT_COUNT"]) >= 1
            else None
        ),
        timeout_sec=10.0,
        desc="Scenario 5 CALLBACK_ERROR + PUSH_A_FAILED",
    )
    msg_id = int(msg_failed["ID"])
    b_attempts_before = int(msg_failed["B_ATTEMPT_COUNT"])
    assert b_attempts_before == 1

    # 4. Dù Push A đang lỗi, A Pull VẪN nhận 200 + result_available=True + thông tin lỗi từ B
    pull_resp = env.client.get(
        f"/api/v1/relay/messages/{corr}",
        headers={"Authorization": f"Bearer {env.a_secret}"},
    )
    assert pull_resp.status_code == 200
    pull_body = pull_resp.json()
    assert pull_body["result_available"] is True
    assert pull_body["b_status"] == "CALLBACK_ERROR"
    assert pull_body["result_payload"]["status"] == "ERROR"
    assert pull_body["result_payload"]["error_code"] == "B_BUSINESS_RULE_FAILED"

    # 5. Tắt chế độ lỗi Push A và gọi replay_relay_message(..., "TO_A")
    fail_off = env.client.post("/mock/system-a/fail-mode", json={"fail_push": False})
    assert fail_off.status_code == 200
    assert fail_off.json()["fail_push"] is False

    replay_res = replay_relay_message(env.admin_ctx, msg_id, "TO_A", engine=env.engine)
    assert replay_res.ok is True

    # 6. Chờ Worker đẩy thành công về A mà KHÔNG gọi lại Hệ thống B
    msg_delivered = _wait_until(
        lambda: (
            m
            if (m := _load_msg_by_corr(env.engine, corr))["A_PUSH_STATUS"] == "DELIVERED"
            else None
        ),
        timeout_sec=10.0,
        desc="Scenario 5 Replay TO_A DELIVERED",
    )
    assert msg_delivered["OVERALL_STATUS"] == "B_ERROR"
    assert int(msg_delivered["B_ATTEMPT_COUNT"]) == b_attempts_before

    rec_items = env.client.get("/mock/system-a/received").json()["items"]
    assert any(item["correlation_id"] == corr for item in rec_items)

    hops = _load_hops(env.engine, msg_id)
    assert any(h["HOP_TYPE"] == "REPLAY" for h in hops)
    assert sum(1 for h in hops if h["HOP_TYPE"] == "SEND_TO_B") == 1


def test_e2e_mock_b_health_toggle_and_circuit_breaker(live_relay_env: LiveRelayEnv) -> None:
    """Bật Mock B health DOWN -> 3 lần probe mở Circuit Breaker (OPEN); bật lại UP -> probe đóng mạch (CLOSED)."""
    env = live_relay_env

    # 1. Chuyển Mock B sang chế độ DOWN (trả HTTP 503)
    down_resp = env.client.post("/mock/system-b/health-mode", json={"mode": "DOWN"})
    assert down_resp.status_code == 200
    assert down_resp.json()["mode"] == "DOWN"
    assert env.client.get("/mock/system-b/health").status_code == 503

    probe_worker = RelayWorker(
        engine=env.engine,
        worker_id="relay-cb-probe-worker",
        enable_heartbeat_probe=True,
    )

    # 2. Chạy 3 chu kỳ Heartbeat probe cách nhau quá HB_INTERVAL_SEC (30s) để vượt ngưỡng CB_FAIL_THRESHOLD=3
    base_now = utc_now_naive()
    for i in range(3):
        probe_time = base_now + timedelta(seconds=i * 35)
        stats = probe_worker.run_once(now=probe_time)
        assert stats["probed"] >= 1

    open_check_time = base_now + timedelta(seconds=2 * 35 + 1)
    open_b_ids = get_open_circuit_route_ids(env.engine, target_side="B", now=open_check_time)
    assert env.route_id in open_b_ids

    with env.engine.connect() as conn:
        latest_down = (
            conn.execute(
                select(recon_relay_health_log)
                .where(
                    recon_relay_health_log.c.ROUTE_ID == env.route_id,
                    recon_relay_health_log.c.TARGET_SIDE == "B",
                )
                .order_by(recon_relay_health_log.c.CHECKED_AT.desc(), recon_relay_health_log.c.ID.desc())
                .limit(1)
            )
            .mappings()
            .one()
        )
    assert latest_down["HEALTH_STATUS"] == "DOWN"
    assert latest_down["CB_STATE"] == "OPEN"

    # 3. Chuyển Mock B về UP (trả HTTP 200) và probe lại sau khi hết khoảng HB_INTERVAL_SEC
    up_resp = env.client.post("/mock/system-b/health-mode", json={"mode": "UP"})
    assert up_resp.status_code == 200
    assert up_resp.json()["mode"] == "UP"
    assert env.client.get("/mock/system-b/health").status_code == 200

    recover_time = base_now + timedelta(seconds=3 * 35)
    stats_up = probe_worker.run_once(now=recover_time)
    assert stats_up["probed"] >= 1

    open_b_after = get_open_circuit_route_ids(env.engine, target_side="B", now=recover_time + timedelta(seconds=1))
    assert env.route_id not in open_b_after

    with env.engine.connect() as conn:
        latest_up = (
            conn.execute(
                select(recon_relay_health_log)
                .where(
                    recon_relay_health_log.c.ROUTE_ID == env.route_id,
                    recon_relay_health_log.c.TARGET_SIDE == "B",
                )
                .order_by(recon_relay_health_log.c.CHECKED_AT.desc(), recon_relay_health_log.c.ID.desc())
                .limit(1)
            )
            .mappings()
            .one()
        )
    probe_worker.close()
    assert latest_up["HEALTH_STATUS"] == "UP"
    assert latest_up["CB_STATE"] == "CLOSED"
