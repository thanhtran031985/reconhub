"""Unit tests toàn diện Bước 2 — Relay Route, Heartbeat/Circuit Breaker, Message Lifecycle & Security (Task 1014)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, create_engine, select

from app.core.config import get_settings
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.dialect import get_dialect
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_menu,
    recon_relay_hop_log,
    recon_relay_message,
    recon_role,
    recon_role_menu,
    recon_user,
)
from app.engine.webhook_sig import sign_webhook_payload
from app.schemas.errors import ErrorCode
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache
from app.services.relay_heartbeat import (
    get_open_circuit_route_ids,
    get_open_circuit_route_ids_both,
    get_relay_health_overview,
    ping_all_relay_routes_now,
    ping_relay_route_now,
    probe_due_routes,
    probe_route_endpoint,
    send_safe_http_request,
    set_mock_b_health_mode_service,
)
from app.services.relay_message import (
    accept_inbound_message,
    deliver_message_to_b,
    deliver_push_to_a,
    get_relay_message_detail,
    list_relay_messages,
    pull_message_status,
    pull_relay_message_as_a,
    purge_relay_payloads,
    receive_b_callback,
    replay_relay_message,
    scan_b_timeouts,
    submit_mock_relay_run,
)
from app.services.relay_route import (
    build_route_curl_samples,
    create_relay_route,
    delete_relay_route,
    ensure_default_mock_route,
    get_relay_route,
    list_relay_routes,
    rotate_relay_route_secret,
    set_relay_route_active,
    update_relay_route,
)
from app.services.worker_health import (
    get_relay_worker_heartbeat,
    get_worker_health,
    write_worker_heartbeat,
)
from tests.conftest import seed_perm_basics

PUBLIC_RESOLVER = lambda host, port: ["93.184.216.34"]  # noqa: E731


def _make_hmac_headers(secret: str, raw_body: bytes, *, now: datetime) -> dict[str, str]:
    ts = int(now.replace(tzinfo=timezone.utc).timestamp())
    sig = sign_webhook_payload(secret, ts, raw_body)
    return {
        "Content-Type": "application/json",
        "X-ReconHub-Timestamp": str(ts),
        "X-ReconHub-Signature": sig,
    }


@pytest.fixture()
def relay_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Khởi tạo SQLite RECON_APP độc lập với RBAC 4 vai trò và menu `message_relay`."""
    db_file = tmp_path / "relay_services_test.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)

    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        future=True,
        connect_args={"check_same_thread": False},
    )
    metadata.create_all(engine)

    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.relay_route.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.relay_heartbeat.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.relay_message.get_recon_engine", lambda: engine)

    settings = get_settings()
    monkeypatch.setattr(settings, "RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setattr(settings, "RECON_RELAY_ENABLE_MOCK_B", False)
    monkeypatch.setattr(settings, "RECON_RELAY_PUBLIC_BASE_URL", "http://127.0.0.1:8060")

    clear_perm_cache()
    sync_from_code(engine)

    now = utc_now_naive()
    users: dict[str, Ctx] = {}
    with engine.begin() as conn:
        for uid, u_name, r_code in (
            (1, "admin_u", "ADMIN"),
            (2, "owner_u", "TEMPLATE_OWNER"),
            (3, "operator_u", "OPERATOR"),
            (4, "viewer_u", "VIEWER"),
        ):
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=u_name,
                    FULL_NAME=u_name,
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
            users[r_code] = Ctx(user_id=uid, username=u_name, full_name=u_name, roles=[r_code])

    seed_perm_basics(
        engine,
        {
            1: ["ADMIN"],
            2: ["TEMPLATE_OWNER"],
            3: ["OPERATOR"],
            4: ["VIEWER"],
        },
    )

    # Đảm bảo menu `message_relay` tồn tại trong RECON_MENU và cấp cho cả 4 vai trò (trước Bước 4 UI)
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
        role_rows = conn.execute(select(recon_role.c.ID, recon_role.c.CODE)).all()
        for rid, _rcode in role_rows:
            has_grant = conn.execute(
                select(recon_role_menu.c.MENU_CODE).where(
                    recon_role_menu.c.ROLE_ID == int(rid),
                    recon_role_menu.c.MENU_CODE == "message_relay",
                )
            ).scalar_one_or_none()
            if has_grant is None:
                conn.execute(
                    recon_role_menu.insert().values(
                        ROLE_ID=int(rid),
                        MENU_CODE="message_relay",
                        GRANTED_BY="system",
                        GRANTED_AT=now,
                    )
                )

    clear_perm_cache()
    return {
        "engine": engine,
        "storage_dir": storage_dir,
        "users": users,
        "settings": settings,
    }


def _create_active_route(
    env: dict[str, Any],
    *,
    code: str = "ERP_TO_CORE",
    **overrides: Any,
) -> dict[str, Any]:
    admin = env["users"]["ADMIN"]
    payload: dict[str, Any] = {
        "code": code,
        "name": f"Tuyến {code}",
        "is_active": True,
        "a_auth_mode": "HMAC_SHA256",
        "b_target_url": "https://system-b.partner.example/api/jobs",
        "b_http_method": "POST",
        "b_ack_ref_path": "ack.ref_id",
        "b_callback_embed_mode": "JSON_BODY",
        "b_wait_timeout_sec": 300,
        "a_push_enabled": True,
        "a_callback_url": "https://system-a.partner.example/api/relay-result",
        "a_push_secret": "push_hmac_secret_12345",
        "a_health_url": "https://system-a.partner.example/health",
        "b_health_url": "https://system-b.partner.example/health",
        "max_retries": 3,
        "cb_fail_threshold": 3,
        "cb_open_seconds": 60,
    }
    payload.update(overrides)
    res = create_relay_route(admin, payload, engine=env["engine"], resolver=PUBLIC_RESOLVER)
    assert res.ok, f"create_relay_route failed: {res.code} {res.message} {res.details}"
    assert res.data is not None
    return dict(res.data)


# ---------------------------------------------------------------------------
# 1. Full Happy Path (JSON_BODY & HEADER embed modes)
# ---------------------------------------------------------------------------


def test_full_happy_path_json_body_and_header_embed(relay_env: dict[str, Any]) -> None:
    engine: Engine = relay_env["engine"]
    admin: Ctx = relay_env["users"]["ADMIN"]
    now = utc_now_naive()

    # --- A. Chế độ JSON_BODY mặc định ---
    route = _create_active_route(relay_env, code="ORDER_SYNC_JSON", b_callback_embed_mode="JSON_BODY")
    a_secret = route["plain_a_secret"]
    req_body = json.dumps({"order_no": "ORD-2026-001", "amount": 500000, "secret_note": "top-secret-val"}).encode(
        "utf-8"
    )
    a_headers = {**_make_hmac_headers(a_secret, req_body, now=now), "Idempotency-Key": "idem-happy-1"}

    st_in, body_in = accept_inbound_message(
        engine,
        "ORDER_SYNC_JSON",
        req_body,
        a_headers,
        external_ref="EXT-001",
        now=now,
    )
    assert st_in == 202
    assert body_in["duplicate"] is False
    assert body_in["overall_status"] == "ACCEPTED"
    corr_id = body_in["correlation_id"]
    msg_id = body_in["message_id"]

    captured_b: dict[str, Any] = {}
    captured_a: dict[str, Any] = {}

    def _transport_handler(request: httpx.Request) -> httpx.Response:
        if "system-b.partner.example" in str(request.url):
            captured_b["body"] = json.loads(request.content.decode("utf-8"))
            captured_b["headers"] = dict(request.headers)
            return httpx.Response(202, json={"accepted": True, "ack": {"ref_id": "B-JOB-7788"}})
        if "system-a.partner.example" in str(request.url):
            captured_a["body"] = json.loads(request.content.decode("utf-8"))
            captured_a["headers"] = dict(request.headers)
            return httpx.Response(200, json={"received": True})
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(_transport_handler)) as client:
        # Claim gửi B
        claimed_b = get_dialect(engine).claim_next_relay_send_b("worker-1", now=now)
        assert claimed_b == msg_id

        res_b = deliver_message_to_b(engine, msg_id, worker_id="worker-1", now=now, client=client, resolver=PUBLIC_RESOLVER)
        assert res_b["ok"] is True
        assert res_b["b_status"] == "WAITING_B_RESULT"
        assert res_b["b_ack_ref"] == "B-JOB-7788"

        # Kiểm tra nhúng JSON_BODY đúng khóa & token 1 lần KHÔNG lọt vào Hop Log
        cb_url = captured_b["body"]["callback"]["url"]
        cb_token = captured_b["body"]["callback"]["token"]
        assert cb_url.endswith(f"/api/v1/relay/callbacks/{corr_id}")
        assert captured_b["body"]["callback"]["correlation_id"] == corr_id
        assert captured_b["body"]["order_no"] == "ORD-2026-001"

        with engine.connect() as conn:
            hops_raw = conn.execute(
                select(recon_relay_hop_log).where(recon_relay_hop_log.c.MESSAGE_ID == msg_id)
            ).mappings().all()
        for h in hops_raw:
            assert cb_token not in str(h.get("REQ_SNIPPET") or "")
            assert cb_token not in str(h.get("REQ_HEADERS_JSON") or "")
            assert "top-secret-val" not in str(h.get("REQ_SNIPPET") or "")

        # Hệ thống B gọi Callback trả kết quả với 1-time token
        cb_payload = json.dumps({"status": "SUCCESS", "result": {"invoice_no": "INV-999", "approved": True}}).encode(
            "utf-8"
        )
        st_cb, body_cb = receive_b_callback(
            engine,
            corr_id,
            cb_payload,
            {"Content-Type": "application/json", "X-Callback-Token": cb_token},
            now=now + timedelta(seconds=5),
        )
        assert st_cb == 200
        assert body_cb["b_status"] == "CALLBACK_RECEIVED"
        assert body_cb["a_push_status"] == "PENDING_PUSH"

        # Claim đẩy Push A
        claimed_a = get_dialect(engine).claim_next_relay_push_a("worker-1", now=now + timedelta(seconds=6))
        assert claimed_a == msg_id
        res_a = deliver_push_to_a(
            engine,
            msg_id,
            worker_id="worker-1",
            now=now + timedelta(seconds=6),
            client=client,
            resolver=PUBLIC_RESOLVER,
        )
        assert res_a["ok"] is True
        assert res_a["a_push_status"] == "DELIVERED"
        assert res_a["overall_status"] == "COMPLETED"
        assert captured_a["body"]["result"]["invoice_no"] == "INV-999"
        assert "x-reconhub-signature" in {k.lower() for k in captured_a["headers"]}

    # Hệ thống A Pull trạng thái & kết quả
    pull_headers = _make_hmac_headers(a_secret, b"", now=now + timedelta(seconds=10))
    st_pull, body_pull = pull_message_status(engine, corr_id, pull_headers, now=now + timedelta(seconds=10))
    assert st_pull == 200
    assert body_pull["overall_status"] == "COMPLETED"
    assert body_pull["b_status"] == "CALLBACK_RECEIVED"
    assert body_pull["a_push_status"] == "DELIVERED"
    assert body_pull["a_pull_count"] == 1
    assert body_pull["result_available"] is True
    assert body_pull["result_payload"]["result"]["invoice_no"] == "INV-999"
    assert body_pull["retry_after_sec"] is None
    assert [s["step_key"] for s in body_pull["steps"]] == ["A_IN", "B_ACK", "B_CALLBACK", "PUSH_A", "PULL_A"]
    assert all(s["status"] == "DONE" for s in body_pull["steps"])

    # UI list & detail (0 N+1 + masked payload)
    list_res = list_relay_messages(admin, route_id=route["id"], search="EXT-001", engine=engine)
    assert list_res.ok and list_res.data is not None and len(list_res.data) == 1
    assert list_res.data[0]["route_code"] == "ORDER_SYNC_JSON"

    detail_res = get_relay_message_detail(admin, msg_id, engine=engine)
    assert detail_res.ok and detail_res.data is not None and detail_res.data["req_payload_preview"]["secret_note"] == "***"

    # --- B. Chế độ HEADER embed (giữ nguyên từng byte payload gốc — API-001) ---
    route_hdr = _create_active_route(
        relay_env,
        code="ORDER_SYNC_HDR",
        b_callback_embed_mode="HEADER",
        b_callback_url_key="X-My-Cb-Url",
        b_callback_token_key="X-My-Cb-Token",
        b_correlation_key="X-My-Corr-Id",
        a_push_enabled=False,
    )
    raw_passthrough = b'{"exact_key": "keep-verbatim", "items": [1, 2, 3]}'
    st_h, body_h = accept_inbound_message(
        engine,
        "ORDER_SYNC_HDR",
        raw_passthrough,
        _make_hmac_headers(route_hdr["plain_a_secret"], raw_passthrough, now=now),
        idempotency_key="idem-hdr-1",
        now=now,
    )
    assert st_h == 202
    hdr_msg_id = body_h["message_id"]
    hdr_corr_id = body_h["correlation_id"]
    captured_hdr_b: dict[str, Any] = {}

    def _hdr_b_handler(request: httpx.Request) -> httpx.Response:
        captured_hdr_b["raw"] = request.content
        captured_hdr_b["headers"] = {k.lower(): v for k, v in request.headers.items()}
        return httpx.Response(202, json={"ack_ref": "HDR-ACK-1"})

    with httpx.Client(transport=httpx.MockTransport(_hdr_b_handler)) as client:
        res_bh = deliver_message_to_b(engine, hdr_msg_id, now=now, client=client, resolver=PUBLIC_RESOLVER)
        assert res_bh["ok"] is True
        assert captured_hdr_b["raw"] == raw_passthrough
        assert captured_hdr_b["headers"]["x-my-corr-id"] == hdr_corr_id
        assert captured_hdr_b["headers"]["x-my-cb-url"].endswith(f"/api/v1/relay/callbacks/{hdr_corr_id}")
        hdr_tok = captured_hdr_b["headers"]["x-my-cb-token"]

    st_cb_h, body_cb_h = receive_b_callback(
        engine,
        hdr_corr_id,
        b'{"status":"SUCCESS","result":{"ok":true}}',
        {"X-My-Cb-Token": hdr_tok},
        now=now + timedelta(seconds=2),
    )
    assert st_cb_h == 200
    assert body_cb_h["a_push_status"] == "SKIPPED"
    assert body_cb_h["overall_status"] == "COMPLETED"


# ---------------------------------------------------------------------------
# 2. Idempotency
# ---------------------------------------------------------------------------


def test_idempotency_returns_200_with_same_correlation_id(relay_env: dict[str, Any]) -> None:
    engine: Engine = relay_env["engine"]
    now = utc_now_naive()
    route = _create_active_route(relay_env, code="IDEM_ROUTE", a_auth_mode="BEARER_TOKEN")
    headers = {"Authorization": f"Bearer {route['plain_a_secret']}", "Idempotency-Key": "order-idem-99"}
    raw = b'{"doc_id": 99}'

    st1, b1 = accept_inbound_message(engine, "IDEM_ROUTE", raw, headers, now=now)
    st2, b2 = accept_inbound_message(engine, "IDEM_ROUTE", raw, headers, now=now + timedelta(seconds=1))

    assert st1 == 202 and b1["duplicate"] is False
    assert st2 == 200 and b2["duplicate"] is True
    assert b2["correlation_id"] == b1["correlation_id"]


# ---------------------------------------------------------------------------
# 3. Security on Callback B (1-time token, reuse, expiry, TOKEN_AND_HMAC)
# ---------------------------------------------------------------------------


def test_callback_b_security_token_and_hmac(relay_env: dict[str, Any]) -> None:
    engine: Engine = relay_env["engine"]
    now = utc_now_naive()
    route = _create_active_route(
        relay_env,
        code="CB_SEC_ROUTE",
        a_auth_mode="BEARER_TOKEN",
        b_callback_auth_mode="TOKEN_AND_HMAC",
        a_push_enabled=False,
    )
    cb_secret = route["plain_b_callback_secret"]
    st_in, b_in = accept_inbound_message(
        engine,
        "CB_SEC_ROUTE",
        b'{"x":1}',
        {"Authorization": f"Bearer {route['plain_a_secret']}"},
        idempotency_key="sec-cb-1",
        now=now,
    )
    assert st_in == 202
    corr_id = b_in["correlation_id"]
    msg_id = b_in["message_id"]

    captured: dict[str, str] = {}

    def _b_ok(req: httpx.Request) -> httpx.Response:
        parsed = json.loads(req.content.decode("utf-8"))
        captured["token"] = parsed["callback"]["token"]
        return httpx.Response(202, json={"ack_ref": "ACK-SEC"})

    with httpx.Client(transport=httpx.MockTransport(_b_ok)) as client:
        deliver_message_to_b(engine, msg_id, now=now, client=client, resolver=PUBLIC_RESOLVER)

    token = captured["token"]
    cb_body = b'{"status":"SUCCESS","result":{"done":true}}'

    # Missing token -> 401
    st_miss, d_miss = receive_b_callback(engine, corr_id, cb_body, {}, now=now)
    assert st_miss == 401 and d_miss["code"] == ErrorCode.RELAY_CALLBACK_TOKEN_INVALID.value

    # Wrong token -> 401
    st_wrong, d_wrong = receive_b_callback(engine, corr_id, cb_body, {"X-Callback-Token": "wrong-tok"}, now=now)
    assert st_wrong == 401 and d_wrong["code"] == ErrorCode.RELAY_CALLBACK_TOKEN_INVALID.value

    # Expired token -> 401
    st_exp, d_exp = receive_b_callback(
        engine,
        corr_id,
        cb_body,
        {"X-Callback-Token": token},
        now=now + timedelta(days=5),
    )
    assert st_exp == 401 and d_exp["code"] == ErrorCode.RELAY_CALLBACK_TOKEN_EXPIRED.value

    # TOKEN_AND_HMAC with bad signature -> 401
    st_bad_sig, d_bad_sig = receive_b_callback(
        engine,
        corr_id,
        cb_body,
        {
            "X-Callback-Token": token,
            "X-ReconHub-Timestamp": str(int(now.replace(tzinfo=timezone.utc).timestamp())),
            "X-ReconHub-Signature": "sha256=" + "0" * 64,
        },
        now=now,
    )
    assert st_bad_sig == 401 and d_bad_sig["code"] == ErrorCode.RELAY_AUTH_INVALID.value

    # Valid token + valid HMAC -> 200
    valid_hdrs = {**_make_hmac_headers(cb_secret, cb_body, now=now), "X-Callback-Token": token}
    st_ok, d_ok = receive_b_callback(engine, corr_id, cb_body, valid_hdrs, now=now)
    assert st_ok == 200 and d_ok["b_status"] == "CALLBACK_RECEIVED"

    # Reused 1-time token -> 409
    st_reused, d_reused = receive_b_callback(engine, corr_id, cb_body, valid_hdrs, now=now + timedelta(seconds=1))
    assert st_reused == 409 and d_reused["code"] == ErrorCode.RELAY_CALLBACK_TOKEN_USED.value


# ---------------------------------------------------------------------------
# 4. Security on A Pull (Anti-IDOR cross-route)
# ---------------------------------------------------------------------------


def test_a_pull_anti_idor_cross_route_blocked(relay_env: dict[str, Any]) -> None:
    engine: Engine = relay_env["engine"]
    admin: Ctx = relay_env["users"]["ADMIN"]
    now = utc_now_naive()

    r1 = _create_active_route(relay_env, code="ROUTE_A1", a_auth_mode="BEARER_TOKEN")
    r2 = _create_active_route(relay_env, code="ROUTE_A2", a_auth_mode="BEARER_TOKEN")

    st_in, b_in = accept_inbound_message(
        engine,
        "ROUTE_A1",
        b'{"owner":"A1"}',
        {"Authorization": f"Bearer {r1['plain_a_secret']}"},
        idempotency_key="idor-1",
        now=now,
    )
    assert st_in == 202
    corr_id = b_in["correlation_id"]
    msg_id = b_in["message_id"]

    # Dùng secret của ROUTE_A2 để pull message của ROUTE_A1 -> 401
    st_cross, d_cross = pull_message_status(
        engine,
        corr_id,
        {"Authorization": f"Bearer {r2['plain_a_secret']}"},
        now=now,
    )
    assert st_cross == 401 and d_cross["code"] == ErrorCode.RELAY_AUTH_INVALID.value

    # Dùng đúng secret của ROUTE_A1 -> 200
    st_ok, d_ok = pull_message_status(
        engine,
        corr_id,
        {"Authorization": f"Bearer {r1['plain_a_secret']}"},
        now=now,
    )
    assert st_ok == 200 and d_ok["route_code"] == "ROUTE_A1" and d_ok["a_pull_count"] == 1

    # UI helper "Gọi thử Pull như A"
    ui_pull = pull_relay_message_as_a(admin, msg_id, engine=engine)
    assert ui_pull.ok and ui_pull.data is not None and ui_pull.data["a_pull_count"] == 2


# ---------------------------------------------------------------------------
# 5. Push A fails -> DLQ while Pull A still works + Replay TO_A doesn't recall B
# ---------------------------------------------------------------------------


def test_push_a_dlq_pull_still_works_and_replay_to_a_no_b_recall(relay_env: dict[str, Any]) -> None:
    engine: Engine = relay_env["engine"]
    operator: Ctx = relay_env["users"]["OPERATOR"]
    now = utc_now_naive()

    route = _create_active_route(relay_env, code="PUSH_FAIL_RT", a_auth_mode="BEARER_TOKEN", max_retries=2)
    st_in, b_in = accept_inbound_message(
        engine,
        "PUSH_FAIL_RT",
        b'{"txn":"T-500"}',
        {"Authorization": f"Bearer {route['plain_a_secret']}"},
        idempotency_key="push-fail-1",
        now=now,
    )
    assert st_in == 202
    msg_id = b_in["message_id"]
    corr_id = b_in["correlation_id"]

    # Trước khi B callback, replay TO_A phải bị chặn (RELAY_INVALID_STATE)
    early_replay = replay_relay_message(operator, msg_id, "TO_A", engine=engine)
    assert not early_replay.ok and early_replay.code == ErrorCode.RELAY_INVALID_STATE.value

    counters = {"b_calls": 0, "a_calls": 0, "a_should_succeed": False}
    cb_tok_holder: dict[str, str] = {}

    def _handler(req: httpx.Request) -> httpx.Response:
        if "system-b.partner.example" in str(req.url):
            counters["b_calls"] += 1
            cb_tok_holder["token"] = json.loads(req.content.decode("utf-8"))["callback"]["token"]
            return httpx.Response(202, json={"ack_ref": "ACK-ONCE"})
        if "system-a.partner.example" in str(req.url):
            counters["a_calls"] += 1
            if counters["a_should_succeed"]:
                return httpx.Response(200, json={"ok": True})
            return httpx.Response(500, text="System A down")
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        deliver_message_to_b(engine, msg_id, now=now, client=client, resolver=PUBLIC_RESOLVER)
        assert counters["b_calls"] == 1

        st_cb, _ = receive_b_callback(
            engine,
            corr_id,
            b'{"status":"SUCCESS","result":{"ledger_id":"LD-888"}}',
            {"X-Callback-Token": cb_tok_holder["token"]},
            now=now + timedelta(seconds=2),
        )
        assert st_cb == 200

        # Push A thất bại lần 1 -> backoff (PUSH_A_FAILED / PENDING_PUSH)
        p1 = deliver_push_to_a(engine, msg_id, now=now + timedelta(seconds=3), client=client, resolver=PUBLIC_RESOLVER)
        assert p1["ok"] is False
        assert p1["a_push_status"] == "PENDING_PUSH"
        assert p1["overall_status"] == "PUSH_A_FAILED"

        # Push A thất bại lần 2 (== max_retries=2) -> DLQ
        p2 = deliver_push_to_a(engine, msg_id, now=now + timedelta(seconds=60), client=client, resolver=PUBLIC_RESOLVER)
        assert p2["ok"] is False
        assert p2["a_push_status"] == "DLQ"
        assert p2["overall_status"] == "DLQ"

        # Mặc dù Push A vào DLQ, Hệ thống A Pull VẪN lấy được result_payload!
        st_pull, d_pull = pull_message_status(
            engine,
            corr_id,
            {"Authorization": f"Bearer {route['plain_a_secret']}"},
            now=now + timedelta(seconds=65),
        )
        assert st_pull == 200
        assert d_pull["b_status"] == "CALLBACK_RECEIVED"
        assert d_pull["a_push_status"] == "DLQ"
        assert d_pull["result_available"] is True
        assert d_pull["result_payload"]["result"]["ledger_id"] == "LD-888"

        # Replay TO_A: chỉ đẩy lại về A, KHÔNG gọi lại B!
        replay_res = replay_relay_message(operator, msg_id, "TO_A", engine=engine)
        assert replay_res.ok and replay_res.data is not None
        assert replay_res.data["a_push_status"] == "PENDING_PUSH"
        assert replay_res.data["b_status"] == "CALLBACK_RECEIVED"

        counters["a_should_succeed"] = True
        p3 = deliver_push_to_a(engine, msg_id, now=now + timedelta(seconds=70), client=client, resolver=PUBLIC_RESOLVER)
        assert p3["ok"] is True
        assert p3["a_push_status"] == "DELIVERED"
        assert p3["overall_status"] == "COMPLETED"
        assert counters["b_calls"] == 1
        assert counters["a_calls"] == 3


# ---------------------------------------------------------------------------
# 6. B Timeout & Late Callback (all 3 policies)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("policy", "expected_status", "expected_b_status", "expected_overall"),
    [
        ("ACCEPT_AND_DELIVER", 200, "CALLBACK_RECEIVED", "B_COMPLETED"),
        ("LOG_ONLY", 200, "TIMEOUT_WAITING_B", "TIMEOUT_WAITING_B"),
        ("REJECT", 409, "TIMEOUT_WAITING_B", "TIMEOUT_WAITING_B"),
    ],
)
def test_b_timeout_and_late_callback_policies(
    relay_env: dict[str, Any],
    policy: str,
    expected_status: int,
    expected_b_status: str,
    expected_overall: str,
) -> None:
    engine: Engine = relay_env["engine"]
    now = utc_now_naive()
    route = _create_active_route(
        relay_env,
        code=f"LATE_{policy}",
        a_auth_mode="BEARER_TOKEN",
        b_wait_timeout_sec=10,
        b_late_callback_policy=policy,
    )
    st_in, b_in = accept_inbound_message(
        engine,
        route["code"],
        b'{"job":"slow"}',
        {"Authorization": f"Bearer {route['plain_a_secret']}"},
        idempotency_key=f"late-{policy}",
        now=now,
    )
    assert st_in == 202
    msg_id = b_in["message_id"]
    corr_id = b_in["correlation_id"]
    tok_box: dict[str, str] = {}

    def _b_ack(req: httpx.Request) -> httpx.Response:
        tok_box["token"] = json.loads(req.content.decode("utf-8"))["callback"]["token"]
        return httpx.Response(202, json={"ack_ref": "SLOW-1"})

    with httpx.Client(transport=httpx.MockTransport(_b_ack)) as client:
        deliver_message_to_b(engine, msg_id, now=now, client=client, resolver=PUBLIC_RESOLVER)

    # Quét timeout sau 15 giây (> b_wait_timeout_sec=10)
    timed_out = scan_b_timeouts(engine, now=now + timedelta(seconds=15))
    assert timed_out == 1

    # B gửi Callback đến trễ
    st_cb, body_cb = receive_b_callback(
        engine,
        corr_id,
        b'{"status":"SUCCESS","result":{"late":true}}',
        {"X-Callback-Token": tok_box["token"]},
        now=now + timedelta(seconds=20),
    )
    assert st_cb == expected_status

    with engine.connect() as conn:
        msg_row = (
            conn.execute(select(recon_relay_message).where(recon_relay_message.c.ID == msg_id)).mappings().one()
        )
        hop_types = [
            str(r[0])
            for r in conn.execute(
                select(recon_relay_hop_log.c.HOP_TYPE).where(recon_relay_hop_log.c.MESSAGE_ID == msg_id)
            ).all()
        ]
    assert msg_row["B_STATUS"] == expected_b_status
    assert msg_row["OVERALL_STATUS"] == expected_overall
    assert "TIMEOUT" in hop_types
    assert "LATE_CALLBACK" in hop_types
    if policy == "REJECT":
        assert body_cb["code"] == ErrorCode.RELAY_CALLBACK_REJECTED.value


# ---------------------------------------------------------------------------
# 7. Large Payload Overflow (> 256 KB) & Manual Purge with Audit
# ---------------------------------------------------------------------------


def test_large_payload_overflow_and_manual_purge(relay_env: dict[str, Any]) -> None:
    engine: Engine = relay_env["engine"]
    admin: Ctx = relay_env["users"]["ADMIN"]
    storage_dir: Path = relay_env["storage_dir"]
    now = utc_now_naive()

    route = _create_active_route(
        relay_env,
        code="BIG_PAYLOAD_RT",
        a_auth_mode="BEARER_TOKEN",
        a_push_enabled=False,
        retention_warn_days=10,
    )
    large_text = "A" * (300 * 1024)
    raw_big = json.dumps({"blob": large_text}).encode("utf-8")
    assert len(raw_big) > 256 * 1024

    st_in, b_in = accept_inbound_message(
        engine,
        "BIG_PAYLOAD_RT",
        raw_big,
        {"Authorization": f"Bearer {route['plain_a_secret']}"},
        idempotency_key="big-1",
        now=now - timedelta(days=20),
    )
    assert st_in == 202
    msg_id = b_in["message_id"]
    corr_id = b_in["correlation_id"]

    with engine.connect() as conn:
        msg_row = conn.execute(select(recon_relay_message).where(recon_relay_message.c.ID == msg_id)).mappings().one()
    assert msg_row["REQ_PAYLOAD_TEXT"] is None
    assert msg_row["REQ_STORAGE_PATH"] is not None
    overflow_file = Path(str(msg_row["REQ_STORAGE_PATH"]))
    assert overflow_file.is_file()
    assert overflow_file.resolve().is_relative_to((storage_dir / "relay").resolve())

    # Đọc lại payload qua detail & kiểm tra cảnh báo retention_warning (20 ngày > 10 ngày)
    # Finding #12: JSON preview vượt 32 KB được rút gọn trên UI nhưng tệp gốc trên đĩa vẫn nguyên vẹn
    detail_before = get_relay_message_detail(admin, msg_id, engine=engine)
    assert detail_before.ok and detail_before.data is not None
    assert detail_before.data["retention_warning"] is True
    assert isinstance(detail_before.data["req_payload_preview"], str)
    assert "[đã rút gọn xem trước do vượt 32 KB]" in detail_before.data["req_payload_preview"]
    assert json.loads(overflow_file.read_text(encoding="utf-8"))["blob"] == large_text

    # Finding #15: thông điệp đang in-flight (PENDING_SEND) KHÔNG được xóa khi purge
    purge_inflight = purge_relay_payloads(admin, {"older_than_days": 15, "route_id": route["id"]}, engine=engine)
    assert purge_inflight.ok and purge_inflight.data is not None
    assert purge_inflight.data["purged_count"] == 0
    assert overflow_file.exists()

    # Chuyển thông điệp sang trạng thái kết thúc (COMPLETED / CALLBACK_RECEIVED) rồi mới purge
    with engine.begin() as conn:
        conn.execute(
            recon_relay_message.update()
            .where(recon_relay_message.c.ID == msg_id)
            .values(B_STATUS="CALLBACK_RECEIVED", OVERALL_STATUS="COMPLETED")
        )

    # Xóa chủ động payload quá 15 ngày
    purge_res = purge_relay_payloads(admin, {"older_than_days": 15, "route_id": route["id"]}, engine=engine)
    assert purge_res.ok and purge_res.data is not None
    assert purge_res.data["purged_count"] == 1
    assert purge_res.data["files_removed"] == 1
    assert not overflow_file.exists()

    # Kiểm tra audit log & thông báo đã xóa
    with engine.connect() as conn:
        audit_row = (
            conn.execute(
                select(recon_audit_log).where(
                    recon_audit_log.c.ENTITY == "RECON_RELAY_MESSAGE",
                    recon_audit_log.c.ACTION == "PURGE_PAYLOADS",
                )
            )
            .mappings()
            .first()
        )
    assert audit_row is not None
    assert audit_row["ACTOR"] == admin.username

    detail_after = get_relay_message_detail(admin, msg_id, engine=engine)
    assert detail_after.ok and detail_after.data is not None
    assert detail_after.data["payload_purged"] is True
    assert "Dữ liệu payload đã xóa lúc" in str(detail_after.data["payload_purged_message"])

    st_pull, d_pull = pull_message_status(
        engine,
        corr_id,
        {"Authorization": f"Bearer {route['plain_a_secret']}"},
        now=now,
    )
    assert st_pull == 200
    assert d_pull["result_available"] is False
    assert "Dữ liệu payload đã xóa lúc" in str(d_pull["payload_purged_message"])


# ---------------------------------------------------------------------------
# 8. SSRF Protection (private/metadata/loopback + 302 redirect + Mock flag)
# ---------------------------------------------------------------------------


def test_ssrf_protection_and_mock_loopback_flag(relay_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    engine: Engine = relay_env["engine"]
    admin: Ctx = relay_env["users"]["ADMIN"]
    settings = relay_env["settings"]

    # Chặn private / metadata / loopback khi tạo tuyến bình thường
    for bad_url in (
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://127.0.0.1:8060/mock/system-b/receive",
    ):
        r = create_relay_route(
            admin,
            {"code": "BAD_SSRF", "name": "Bad", "b_target_url": bad_url},
            engine=engine,
        )
        assert not r.ok and r.code == ErrorCode.SSRF_BLOCKED.value

    # Chặn 302 redirect từ URL công cộng sang AWS IMDS 169.254.169.254
    def _redirect_to_imds(req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})

    with httpx.Client(transport=httpx.MockTransport(_redirect_to_imds)) as client:
        resp = send_safe_http_request(
            method="POST",
            url="https://public.partner.example/start",
            content=b"{}",
            client=client,
            resolver=PUBLIC_RESOLVER,
        )
    assert resp.is_ssrf is True
    assert resp.error_code == ErrorCode.SSRF_BLOCKED.value

    # reply_to_url ghi đè không thuộc allowlist bị từ chối
    route = _create_active_route(relay_env, code="REPLY_ALLOW_RT", a_auth_mode="BEARER_TOKEN")
    st_bad_reply, d_bad_reply = accept_inbound_message(
        engine,
        "REPLY_ALLOW_RT",
        b"{}",
        {"Authorization": f"Bearer {route['plain_a_secret']}"},
        reply_to_url="https://evil.example.com/hook",
        resolver=PUBLIC_RESOLVER,
    )
    assert st_bad_reply == 400 and d_bad_reply["code"] == ErrorCode.RELAY_REPLY_URL_NOT_ALLOWED.value

    # Mock disabled -> ensure_default_mock_route trả RELAY_MOCK_DISABLED
    mock_off = ensure_default_mock_route(admin, engine=engine)
    assert not mock_off.ok and mock_off.code == ErrorCode.RELAY_MOCK_DISABLED.value

    # Bật RECON_RELAY_ENABLE_MOCK_B=True -> cho phép local mock URL
    monkeypatch.setattr(settings, "RECON_RELAY_ENABLE_MOCK_B", True)
    mock_on = ensure_default_mock_route(admin, engine=engine)
    assert mock_on.ok and mock_on.data is not None
    assert mock_on.data["code"] == "MOCK_DEMO_B" and mock_on.data["is_mock_route"] is True


# ---------------------------------------------------------------------------
# 9. SEC-001 Active Lock, RBAC & Zero Secret Leakage
# ---------------------------------------------------------------------------


def test_sec001_active_lock_rbac_and_no_secret_leak(relay_env: dict[str, Any]) -> None:
    engine: Engine = relay_env["engine"]
    admin: Ctx = relay_env["users"]["ADMIN"]
    viewer: Ctx = relay_env["users"]["VIEWER"]
    operator: Ctx = relay_env["users"]["OPERATOR"]

    route = _create_active_route(
        relay_env,
        code="SEC001_RT",
        a_secret="super_secret_a_value_999",
        b_callback_secret="super_secret_cb_value_888",
        a_push_secret="super_secret_push_777",
    )
    rid = route["id"]

    # Viewer không được tạo / sửa / xóa / xoay khóa / purge
    assert create_relay_route(viewer, {"code": "V_RT", "name": "V", "b_target_url": "https://b.partner.example/x"}, engine=engine, resolver=PUBLIC_RESOLVER).code == ErrorCode.FORBIDDEN.value
    assert update_relay_route(viewer, rid, {"name": "Hack"}, engine=engine).code == ErrorCode.FORBIDDEN.value
    assert delete_relay_route(viewer, rid, engine=engine).code == ErrorCode.FORBIDDEN.value
    assert rotate_relay_route_secret(viewer, rid, "A_IN", engine=engine).code == ErrorCode.FORBIDDEN.value
    assert purge_relay_payloads(viewer, {"older_than_days": 0}, engine=engine).code == ErrorCode.FORBIDDEN.value
    assert purge_relay_payloads(operator, {"older_than_days": 0}, engine=engine).code == ErrorCode.FORBIDDEN.value

    # SEC-001: Tuyến đang bật -> chặn sửa và xóa với RELAY_ROUTE_ACTIVE_LOCKED
    upd_locked = update_relay_route(admin, rid, {"name": "Changed"}, engine=engine)
    assert not upd_locked.ok and upd_locked.code == ErrorCode.RELAY_ROUTE_ACTIVE_LOCKED.value
    del_locked = delete_relay_route(admin, rid, engine=engine)
    assert not del_locked.ok and del_locked.code == ErrorCode.RELAY_ROUTE_ACTIVE_LOCKED.value

    # Kiểm tra secret KHÔNG rò rỉ trong list, get, curl_samples, audit log
    listed = list_relay_routes(viewer, engine=engine)
    got = get_relay_route(viewer, rid, engine=engine)
    assert listed.ok and got.ok
    dumped = json.dumps({"list": listed.data, "get": got.data}, ensure_ascii=False)
    for secret_val in ("super_secret_a_value_999", "super_secret_cb_value_888", "super_secret_push_777"):
        assert secret_val not in dumped

    with engine.connect() as conn:
        audits = conn.execute(select(recon_audit_log)).mappings().all()
    audits_dump = json.dumps([dict(a) for a in audits], default=str, ensure_ascii=False)
    for secret_val in ("super_secret_a_value_999", "super_secret_cb_value_888", "super_secret_push_777"):
        assert secret_val not in audits_dump

    # Xoay khóa thành công
    rot = rotate_relay_route_secret(admin, rid, "A_IN", engine=engine)
    assert rot.ok and rot.data is not None and rot.data["plain_secret"].startswith("rla_")

    # Tạm dừng tuyến -> cho phép sửa và xóa
    pause = set_relay_route_active(admin, rid, False, engine=engine)
    assert pause.ok and pause.data is not None and pause.data["is_active"] is False

    upd_ok = update_relay_route(admin, rid, {"name": "Đã cập nhật sau khóa"}, engine=engine)
    assert upd_ok.ok and upd_ok.data is not None and upd_ok.data["name"] == "Đã cập nhật sau khóa"

    del_ok = delete_relay_route(admin, rid, engine=engine)
    assert del_ok.ok and del_ok.data is not None and del_ok.data["deleted"] is True


# ---------------------------------------------------------------------------
# 10. Heartbeat, Circuit Breaker & Worker Health Backward Compatibility
# ---------------------------------------------------------------------------


def test_heartbeat_circuit_breaker_and_worker_health(relay_env: dict[str, Any]) -> None:
    engine: Engine = relay_env["engine"]
    admin: Ctx = relay_env["users"]["ADMIN"]
    operator: Ctx = relay_env["users"]["OPERATOR"]
    viewer: Ctx = relay_env["users"]["VIEWER"]
    now = utc_now_naive()

    route = _create_active_route(
        relay_env,
        code="HB_CB_RT",
        cb_fail_threshold=3,
        cb_open_seconds=60,
        hb_interval_sec=30,
    )
    rid = route["id"]
    with engine.connect() as conn:
        from app.db.metadata import recon_relay_route

        route_row = dict(conn.execute(select(recon_relay_route).where(recon_relay_route.c.ID == rid)).mappings().one())

    state = {"b_up": False}

    def _hb_handler(req: httpx.Request) -> httpx.Response:
        if "system-b.partner.example" in str(req.url):
            return httpx.Response(200, json={"ok": True}) if state["b_up"] else httpx.Response(503, text="down")
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(_hb_handler)) as client:
        # 3 lần lỗi liên tiếp mở Circuit Breaker (CLOSED -> CLOSED -> OPEN)
        r1 = probe_route_endpoint(engine, route_row, "B", now=now, client=client, resolver=PUBLIC_RESOLVER)
        assert r1["health_status"] == "DOWN" and r1["cb_state"] == "CLOSED" and r1["consecutive_fails"] == 1

        r2 = probe_route_endpoint(
            engine, route_row, "B", now=now + timedelta(seconds=10), client=client, resolver=PUBLIC_RESOLVER
        )
        assert r2["cb_state"] == "CLOSED" and r2["consecutive_fails"] == 2

        r3 = probe_route_endpoint(
            engine, route_row, "B", now=now + timedelta(seconds=20), client=client, resolver=PUBLIC_RESOLVER
        )
        assert r3["cb_state"] == "OPEN" and r3["consecutive_fails"] == 3
        assert rid in get_open_circuit_route_ids(engine, "B", now=now + timedelta(seconds=30))

        # Hệ thống B phục hồi -> probe đóng mạch (CLOSED)
        state["b_up"] = True
        r4 = probe_route_endpoint(
            engine, route_row, "B", now=now + timedelta(seconds=90), client=client, resolver=PUBLIC_RESOLVER
        )
        assert r4["health_status"] == "UP" and r4["cb_state"] == "CLOSED" and r4["consecutive_fails"] == 0
        assert rid not in get_open_circuit_route_ids(engine, "B", now=now + timedelta(seconds=95))

        # probe_due_routes & ping_relay_route_now
        due = probe_due_routes(engine, now=now + timedelta(seconds=200), client=client, resolver=PUBLIC_RESOLVER)
        assert due["probed"] >= 2 and due["up"] >= 2

        ping_ok = ping_relay_route_now(operator, rid, "B", client=client, resolver=PUBLIC_RESOLVER, engine=engine)
        assert ping_ok.ok and ping_ok.data is not None and ping_ok.data["health_status"] == "UP"
        ping_denied = ping_relay_route_now(viewer, rid, "B", client=client, resolver=PUBLIC_RESOLVER, engine=engine)
        assert not ping_denied.ok and ping_denied.code == ErrorCode.FORBIDDEN.value

        # ping_all_relay_routes_now: chạy song song cho Operator và chặn Viewer (FORBIDDEN)
        ping_all_ok = ping_all_relay_routes_now(operator, client=client, resolver=PUBLIC_RESOLVER, engine=engine)
        assert ping_all_ok.ok and ping_all_ok.data is not None
        assert ping_all_ok.data["probed"] == 2
        assert ping_all_ok.data["up"] == 2
        assert ping_all_ok.data["degraded"] == 0
        assert ping_all_ok.data["down"] == 0
        assert len(ping_all_ok.data["results"]) == 2
        ping_all_denied = ping_all_relay_routes_now(viewer, client=client, resolver=PUBLIC_RESOLVER, engine=engine)
        assert not ping_all_denied.ok and ping_all_denied.code == ErrorCode.FORBIDDEN.value

    # Worker health tương thích ngược (get_worker_health chỉ tính recon + export)
    write_worker_heartbeat(engine, "relay-w1", "relay", now=now)
    wh_only_relay = get_worker_health(engine, now=now)
    assert wh_only_relay["status"] == "down"
    assert set(wh_only_relay["workers"].keys()) == {"recon", "export"}

    relay_hb = get_relay_worker_heartbeat(engine, now=now)
    assert relay_hb["alive"] is True and relay_hb["worker_id"] == "relay-w1"

    write_worker_heartbeat(engine, "recon-w1", "recon", now=now)
    write_worker_heartbeat(engine, "export-w1", "export", now=now)
    assert get_worker_health(engine, now=now)["status"] == "running"

    overview = get_relay_health_overview(admin, engine=engine)
    assert overview.ok and overview.data is not None
    assert overview.data["kpi"]["routes_total"] == 1
    assert len(overview.data["recent_logs"]) >= 4


# ---------------------------------------------------------------------------
# 11. Review Regression Tests (#1, #3, #5, #6, #7, #8, #11, #15, #18, #20)
# ---------------------------------------------------------------------------


def test_build_route_curl_samples_urls_and_hmac_format(relay_env: dict[str, Any]) -> None:
    """Finding #5: cURL mẫu đúng endpoint thực tế, prefix sha256= và header chuẩn cho B callback."""
    route = _create_active_route(
        relay_env,
        code="CURL_CHECK_RT",
        a_auth_mode="HMAC_SHA256",
        a_signature_header="X-Custom-A-Sig",
        a_timestamp_header="X-Custom-A-Ts",
        b_callback_auth_mode="TOKEN_AND_HMAC",
    )
    samples = build_route_curl_samples(
        {
            "CODE": route["code"],
            "A_AUTH_MODE": "HMAC_SHA256",
            "A_SIGNATURE_HEADER": "X-Custom-A-Sig",
            "A_TIMESTAMP_HEADER": "X-Custom-A-Ts",
            "B_CALLBACK_EMBED_MODE": "JSON_BODY",
            "B_CALLBACK_AUTH_MODE": "TOKEN_AND_HMAC",
        },
        public_base_url="https://relay.example.local",
    )
    assert "https://relay.example.local/api/v1/relay/CURL_CHECK_RT\"" in samples["curl_a_send"]
    assert "/messages\"" not in samples["curl_a_send"]
    assert "https://relay.example.local/api/v1/relay/messages/<CORRELATION_ID>\"" in samples["curl_a_pull"]
    assert "/CURL_CHECK_RT/messages/" not in samples["curl_a_pull"]
    assert "sha256=<HMAC_SHA256_HEX>" in samples["curl_a_send"]
    assert "v1=" not in samples["curl_a_send"]
    assert "X-ReconHub-Timestamp: <UNIX_TIMESTAMP>" in samples["curl_b_callback"]
    assert "X-ReconHub-Signature: sha256=<HMAC_SHA256_HEX>" in samples["curl_b_callback"]
    assert "X-Custom-A-Sig" not in samples["curl_b_callback"]


def test_custom_json_transform_connector_and_api_key_redaction(
    relay_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finding #7 & #16: CUSTOM_JSON A->B / B->A + CONNECTOR query/header + API_KEY custom header redaction."""
    from app.db.metadata import recon_api_connector

    engine: Engine = relay_env["engine"]
    now = utc_now_naive()

    # 1. Tuyến API_KEY với tên header tùy chỉnh không chứa từ khóa 'key'/'token' (vd X-Partner-Auth-Code)
    route_api = _create_active_route(
        relay_env,
        code="CUSTOM_APIKEY_RT",
        a_auth_mode="BEARER_TOKEN",
        b_auth_type="API_KEY",
        b_auth_config={"header_name": "X-Partner-Gate", "api_key": "raw_b_secret_98765"},
        a_push_auth_type="API_KEY",
        a_push_auth_config={"header_name": "X-A-Gate", "api_key": "raw_a_push_secret_54321"},
        a_to_b_payload_mode="CUSTOM_JSON",
        a_to_b_payload_tpl='{"job_ref": "{{external_ref}}", "order_id": "{{data.order}}"}',
        b_to_a_payload_mode="CUSTOM_JSON",
        b_to_a_payload_tpl='{"corr": "{{correlation_id}}", "verdict": "{{data.result.code}}"}',
    )
    st_in, b_in = accept_inbound_message(
        engine,
        "CUSTOM_APIKEY_RT",
        b'{"order":"SO-777"}',
        {"Authorization": f"Bearer {route_api['plain_a_secret']}"},
        idempotency_key="custom-json-1",
        external_ref="EXT-777",
        now=now,
    )
    assert st_in == 202
    msg_id = b_in["message_id"]
    corr_id = b_in["correlation_id"]

    seen_b: dict[str, Any] = {}
    seen_a: dict[str, Any] = {}

    def _custom_handler(req: httpx.Request) -> httpx.Response:
        if "system-b.partner.example" in str(req.url):
            seen_b["body"] = json.loads(req.content.decode("utf-8"))
            seen_b["headers"] = dict(req.headers)
            return httpx.Response(202, json={"ack": {"ref_id": "ACK-C1"}})
        if "system-a.partner.example" in str(req.url):
            seen_a["body"] = json.loads(req.content.decode("utf-8"))
            seen_a["headers"] = dict(req.headers)
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(_custom_handler)) as client:
        res_b = deliver_message_to_b(engine, msg_id, now=now, client=client, resolver=PUBLIC_RESOLVER)
        assert res_b["ok"] is True
        assert seen_b["body"]["job_ref"] == "EXT-777"
        assert seen_b["body"]["order_id"] == "SO-777"
        assert seen_b["headers"]["x-partner-gate"] == "raw_b_secret_98765"

        cb_token = seen_b["body"]["callback"]["token"]
        st_cb, _ = receive_b_callback(
            engine,
            corr_id,
            b'{"status":"SUCCESS","result":{"code":"APPROVED_OK"}}',
            {"X-Callback-Token": cb_token},
            now=now + timedelta(seconds=2),
        )
        assert st_cb == 200

        res_a = deliver_push_to_a(engine, msg_id, now=now + timedelta(seconds=3), client=client, resolver=PUBLIC_RESOLVER)
        assert res_a["ok"] is True
        assert seen_a["body"] == {"corr": corr_id, "verdict": "APPROVED_OK"}
        assert seen_a["headers"]["x-a-gate"] == "raw_a_push_secret_54321"

    with engine.connect() as conn:
        hops = conn.execute(
            select(recon_relay_hop_log).where(recon_relay_hop_log.c.MESSAGE_ID == msg_id)
        ).mappings().all()
    hops_dump = json.dumps([dict(h) for h in hops], default=str, ensure_ascii=False)
    assert "raw_b_secret_98765" not in hops_dump
    assert "raw_a_push_secret_54321" not in hops_dump

    # 2. Tuyến B_AUTH_TYPE="CONNECTOR" kèm header và query param bí mật -> Hop Log che sạch cả header & TARGET_URL
    with engine.begin() as conn:
        conn.execute(
            recon_api_connector.insert().values(
                ID=91,
                CODE="CONN_B_RELAY",
                NAME="Connector B",
                BASE_URL="https://system-b.partner.example",
                AUTH_TYPE="API_KEY",
                IS_ACTIVE="Y",
                CREATED_BY="admin_u",
                CREATED_AT=now,
                UPDATED_BY="admin_u",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

    def _fake_connector_auth(*_args: Any, **_kwargs: Any) -> tuple[dict[str, str], dict[str, str], Any]:
        return ({"X-Conn-Custom": "conn_hdr_secret_111"}, {"client_sig": "conn_qry_secret_222"}, None)

    monkeypatch.setattr("app.services.relay_message.resolve_connector_outbound_headers", _fake_connector_auth)

    route_conn = _create_active_route(
        relay_env,
        code="CONN_AUTH_RT",
        a_auth_mode="BEARER_TOKEN",
        b_target_url="https://system-b.partner.example/api/jobs?mode=live",
        b_auth_type="CONNECTOR",
        b_connector_id=91,
        a_push_enabled=False,
    )
    st_c, b_c = accept_inbound_message(
        engine,
        "CONN_AUTH_RT",
        b'{"hello":"conn"}',
        {"Authorization": f"Bearer {route_conn['plain_a_secret']}"},
        idempotency_key="conn-1",
        now=now,
    )
    assert st_c == 202
    c_msg_id = b_c["message_id"]

    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(202, json={"ack_ref": "C-1"}))) as client:
        res_c = deliver_message_to_b(engine, c_msg_id, now=now, client=client, resolver=PUBLIC_RESOLVER)
        assert res_c["ok"] is True

    with engine.connect() as conn:
        c_hops = conn.execute(
            select(recon_relay_hop_log).where(
                recon_relay_hop_log.c.MESSAGE_ID == c_msg_id,
                recon_relay_hop_log.c.HOP_TYPE == "SEND_TO_B",
            )
        ).mappings().all()
    assert len(c_hops) == 1
    hop = c_hops[0]
    assert "conn_hdr_secret_111" not in str(hop["REQ_HEADERS_JSON"] or "")
    assert "conn_qry_secret_222" not in str(hop["TARGET_URL"] or "")
    assert "client_sig=***" in str(hop["TARGET_URL"] or "")
    assert "mode=live" in str(hop["TARGET_URL"] or "")


def test_deliver_to_b_backoff_4xx_dlq_and_fast_callback_timeout_race(relay_env: dict[str, Any]) -> None:
    """Finding #8 & #16: retry backoff (500), 4xx permanent DLQ (400), và fast callback trước khi HTTP timeout."""
    engine: Engine = relay_env["engine"]
    now = utc_now_naive()
    route = _create_active_route(relay_env, code="DELIVER_B_EDGE_RT", a_auth_mode="BEARER_TOKEN", max_retries=3)

    # 1. HTTP 500 -> backoff (PENDING_SEND / SEND_B_FAILED)
    _, m500 = accept_inbound_message(
        engine,
        route["code"],
        b'{"case":"500"}',
        {"Authorization": f"Bearer {route['plain_a_secret']}"},
        idempotency_key="b-edge-500",
        now=now,
    )
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(500, text="boom"))) as client:
        r500 = deliver_message_to_b(engine, m500["message_id"], now=now, client=client, resolver=PUBLIC_RESOLVER)
    assert r500["ok"] is False
    assert r500["b_status"] == "PENDING_SEND"
    assert r500["overall_status"] == "SEND_B_FAILED"

    # 2. HTTP 400 -> permanent DLQ ngay lần 1 (không retry)
    _, m400 = accept_inbound_message(
        engine,
        route["code"],
        b'{"case":"400"}',
        {"Authorization": f"Bearer {route['plain_a_secret']}"},
        idempotency_key="b-edge-400",
        now=now,
    )
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(400, text="bad payload"))) as client:
        r400 = deliver_message_to_b(engine, m400["message_id"], now=now, client=client, resolver=PUBLIC_RESOLVER)
    assert r400["ok"] is False
    assert r400["b_status"] == "DLQ"
    assert r400["overall_status"] == "DLQ"

    # 3. Finding #8: B gọi Callback xong TRƯỚC khi request gửi B bị httpx.ReadTimeout -> không ghi đè CALLBACK_RECEIVED
    _, mrace = accept_inbound_message(
        engine,
        route["code"],
        b'{"case":"race"}',
        {"Authorization": f"Bearer {route['plain_a_secret']}"},
        idempotency_key="b-edge-race",
        now=now,
    )
    race_msg_id = mrace["message_id"]
    race_corr_id = mrace["correlation_id"]

    def _callback_then_timeout(req: httpx.Request) -> httpx.Response:
        parsed = json.loads(req.content.decode("utf-8"))
        tok = parsed["callback"]["token"]
        st_cb, _ = receive_b_callback(
            engine,
            race_corr_id,
            b'{"status":"SUCCESS","result":{"fast":true}}',
            {"X-Callback-Token": tok},
            now=now + timedelta(seconds=1),
        )
        assert st_cb == 200
        raise httpx.ReadTimeout("simulated timeout after B already sent callback")

    with httpx.Client(transport=httpx.MockTransport(_callback_then_timeout)) as client:
        rrace = deliver_message_to_b(engine, race_msg_id, now=now, client=client, resolver=PUBLIC_RESOLVER)

    assert rrace["b_status"] == "CALLBACK_RECEIVED"
    assert rrace["overall_status"] == "B_COMPLETED"

    with engine.connect() as conn:
        row = conn.execute(select(recon_relay_message).where(recon_relay_message.c.ID == race_msg_id)).mappings().one()
        hops = conn.execute(
            select(recon_relay_hop_log).where(recon_relay_hop_log.c.MESSAGE_ID == race_msg_id)
        ).mappings().all()
    assert row["B_STATUS"] == "CALLBACK_RECEIVED"
    assert row["A_PUSH_STATUS"] == "PENDING_PUSH"
    assert row["LOCKED_BY"] is None
    assert row["LOCKED_AT"] is None
    assert any(h["HOP_TYPE"] == "SEND_TO_B" and h["HOP_STATUS"] == "ERROR" for h in hops)

    # 4. Nếu worker khác ("w2") đã nhận khóa PUSH_A trước khi HTTP Pha 1 của "w1" timeout -> phải bảo toàn khóa "w2"
    _, mrace2 = accept_inbound_message(
        engine,
        route["code"],
        b'{"case":"race-preserve-w2-lock"}',
        {"Authorization": f"Bearer {route['plain_a_secret']}"},
        idempotency_key="b-edge-race-w2-lock",
        now=now,
    )
    race2_msg_id = mrace2["message_id"]
    race2_corr_id = mrace2["correlation_id"]
    w2_locked_at = now + timedelta(seconds=2)

    def _callback_then_w2_claims_then_timeout(req: httpx.Request) -> httpx.Response:
        parsed = json.loads(req.content.decode("utf-8"))
        tok = parsed["callback"]["token"]
        st_cb, _ = receive_b_callback(
            engine,
            race2_corr_id,
            b'{"status":"SUCCESS","result":{"fast_w2":true}}',
            {"X-Callback-Token": tok},
            now=now + timedelta(seconds=1),
        )
        assert st_cb == 200
        with engine.begin() as conn:
            conn.execute(
                recon_relay_message.update()
                .where(recon_relay_message.c.ID == race2_msg_id)
                .values(A_PUSH_STATUS="SENDING", OVERALL_STATUS="DELIVERING_TO_A", LOCKED_BY="w2", LOCKED_AT=w2_locked_at)
            )
        raise httpx.ReadTimeout("simulated timeout after w2 claimed PUSH_A")

    with httpx.Client(transport=httpx.MockTransport(_callback_then_w2_claims_then_timeout)) as client:
        rrace2 = deliver_message_to_b(
            engine,
            race2_msg_id,
            worker_id="w1",
            now=now,
            client=client,
            resolver=PUBLIC_RESOLVER,
        )

    assert rrace2["b_status"] == "CALLBACK_RECEIVED"
    with engine.connect() as conn:
        row2 = conn.execute(select(recon_relay_message).where(recon_relay_message.c.ID == race2_msg_id)).mappings().one()
    assert row2["LOCKED_BY"] == "w2"
    assert row2["LOCKED_AT"] == w2_locked_at


def test_submit_mock_run_and_health_mode_rbac_and_guards(
    relay_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finding #1: submit_mock_relay_run & set_mock_b_health_mode_service kiểm quyền, cờ mock và loại tuyến."""
    engine: Engine = relay_env["engine"]
    admin: Ctx = relay_env["users"]["ADMIN"]
    operator: Ctx = relay_env["users"]["OPERATOR"]
    viewer: Ctx = relay_env["users"]["VIEWER"]
    settings = relay_env["settings"]

    normal_route = _create_active_route(relay_env, code="REAL_B_RT")

    # Mock disabled -> cả 2 service đều trả RELAY_MOCK_DISABLED
    r_off = submit_mock_relay_run(operator, {"route_id": normal_route["id"], "payload": {}}, engine=engine)
    assert not r_off.ok and r_off.code == ErrorCode.RELAY_MOCK_DISABLED.value
    hm_off = set_mock_b_health_mode_service(operator, "DOWN", engine=engine)
    assert not hm_off.ok and hm_off.code == ErrorCode.RELAY_MOCK_DISABLED.value

    # Bật Mock
    monkeypatch.setattr(settings, "RECON_RELAY_ENABLE_MOCK_B", True)
    mock_route_res = ensure_default_mock_route(admin, engine=engine)
    assert mock_route_res.ok and mock_route_res.data is not None
    mock_route_id = int(mock_route_res.data["id"])

    # Viewer bị chặn FORBIDDEN
    assert submit_mock_relay_run(viewer, {"route_id": mock_route_id, "payload": {}}, engine=engine).code == ErrorCode.FORBIDDEN.value
    assert set_mock_b_health_mode_service(viewer, "DOWN", engine=engine).code == ErrorCode.FORBIDDEN.value

    # Chặn chạy Mock trên tuyến thường (IS_MOCK_ROUTE='N')
    r_non_mock = submit_mock_relay_run(operator, {"route_id": normal_route["id"], "payload": {}}, engine=engine)
    assert not r_non_mock.ok and r_non_mock.code == ErrorCode.RELAY_INVALID_STATE.value

    # Chạy thành công trên tuyến Mock (không cần server FastAPI thực vì truyền MockTransport)
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True}))) as client:
        r_ok = submit_mock_relay_run(
            operator,
            {
                "route_id": mock_route_id,
                "payload": {"order_id": "MOCK-1"},
                "scenario": "SUCCESS",
                "delay_ms": 100,
                "external_ref": "MOCK-EXT-1",
                "fail_a_push": False,
            },
            engine=engine,
            client=client,
        )
        assert r_ok.ok and r_ok.data is not None
        assert r_ok.data["message_id"] > 0
        assert r_ok.data["overall_status"] == "ACCEPTED"

        hm_ok = set_mock_b_health_mode_service(operator, "DEGRADED", engine=engine, client=client)
        assert hm_ok.ok and hm_ok.data == {"mode": "DEGRADED", "ok": True}


def test_pull_as_a_rbac_and_secret_masking(relay_env: dict[str, Any]) -> None:
    """Finding #3: pull_relay_message_as_a chặn VIEWER và che khóa nhạy cảm trong result_payload."""
    engine: Engine = relay_env["engine"]
    operator: Ctx = relay_env["users"]["OPERATOR"]
    viewer: Ctx = relay_env["users"]["VIEWER"]
    now = utc_now_naive()

    route = _create_active_route(relay_env, code="PULL_MASK_RT", a_auth_mode="BEARER_TOKEN", a_push_enabled=False)
    _, b_in = accept_inbound_message(
        engine,
        route["code"],
        b'{"x":1}',
        {"Authorization": f"Bearer {route['plain_a_secret']}"},
        idempotency_key="pull-mask-1",
        now=now,
    )
    msg_id = b_in["message_id"]
    corr_id = b_in["correlation_id"]
    tok_box: dict[str, str] = {}

    def _b_ack(req: httpx.Request) -> httpx.Response:
        tok_box["token"] = json.loads(req.content.decode("utf-8"))["callback"]["token"]
        return httpx.Response(202, json={"ack_ref": "PM-1"})

    with httpx.Client(transport=httpx.MockTransport(_b_ack)) as client:
        deliver_message_to_b(engine, msg_id, now=now, client=client, resolver=PUBLIC_RESOLVER)

    receive_b_callback(
        engine,
        corr_id,
        json.dumps({"status": "SUCCESS", "result": {"api_key": "raw-secret-key", "invoice": "HD-1"}}).encode("utf-8"),
        {"X-Callback-Token": tok_box["token"]},
        now=now + timedelta(seconds=1),
    )

    # Viewer bị chặn FORBIDDEN
    v_res = pull_relay_message_as_a(viewer, msg_id, engine=engine)
    assert not v_res.ok and v_res.code == ErrorCode.FORBIDDEN.value

    # Operator pull được và trường nhạy cảm đã bị che
    op_res = pull_relay_message_as_a(operator, msg_id, engine=engine)
    assert op_res.ok and op_res.data is not None
    assert op_res.data["result_payload"]["result"]["api_key"] == "***"
    assert op_res.data["result_payload"]["result"]["invoice"] == "HD-1"


def test_replay_guards_and_to_b_state_reset(relay_env: dict[str, Any]) -> None:
    """Finding #6: replay chặn payload đã xóa / đang SENDING và reset sạch trạng thái push/callback khi TO_B."""
    engine: Engine = relay_env["engine"]
    admin: Ctx = relay_env["users"]["ADMIN"]
    operator: Ctx = relay_env["users"]["OPERATOR"]
    now = utc_now_naive()

    route = _create_active_route(relay_env, code="REPLAY_GUARD_RT", a_auth_mode="BEARER_TOKEN", a_push_enabled=True)
    _, b_in = accept_inbound_message(
        engine,
        route["code"],
        b'{"order":"R-1"}',
        {"Authorization": f"Bearer {route['plain_a_secret']}"},
        idempotency_key="replay-g-1",
        now=now - timedelta(days=5),
    )
    msg_id = b_in["message_id"]
    corr_id = b_in["correlation_id"]
    tok_box: dict[str, str] = {}

    def _b_ack(req: httpx.Request) -> httpx.Response:
        tok_box["token"] = json.loads(req.content.decode("utf-8"))["callback"]["token"]
        return httpx.Response(202, json={"ack": {"ref_id": "OLD-ACK-1"}})

    with httpx.Client(transport=httpx.MockTransport(_b_ack)) as client:
        deliver_message_to_b(engine, msg_id, now=now, client=client, resolver=PUBLIC_RESOLVER)

    receive_b_callback(
        engine,
        corr_id,
        b'{"status":"SUCCESS","result":{"done":true}}',
        {"X-Callback-Token": tok_box["token"]},
        now=now + timedelta(seconds=1),
    )

    # Giả lập đang SENDING ở chặng TO_A -> chặn cả replay TO_A lẫn replay TO_B
    with engine.begin() as conn:
        conn.execute(
            recon_relay_message.update()
            .where(recon_relay_message.c.ID == msg_id)
            .values(A_PUSH_STATUS="SENDING")
        )
    r_sending_a = replay_relay_message(operator, msg_id, "TO_A", engine=engine)
    assert not r_sending_a.ok and r_sending_a.code == ErrorCode.RELAY_INVALID_STATE.value
    r_sending_b_blocked = replay_relay_message(operator, msg_id, "TO_B", engine=engine)
    assert not r_sending_b_blocked.ok and r_sending_b_blocked.code == ErrorCode.RELAY_INVALID_STATE.value

    # Khi A_PUSH_STATUS đã kết thúc (DELIVERED), replay TO_B được phép và reset toàn bộ trạng thái push/callback/ACK cũ
    with engine.begin() as conn:
        conn.execute(
            recon_relay_message.update()
            .where(recon_relay_message.c.ID == msg_id)
            .values(A_PUSH_STATUS="DELIVERED")
        )
    r_to_b = replay_relay_message(operator, msg_id, "TO_B", engine=engine)
    assert r_to_b.ok and r_to_b.data is not None
    with engine.connect() as conn:
        row = conn.execute(select(recon_relay_message).where(recon_relay_message.c.ID == msg_id)).mappings().one()
    assert row["B_STATUS"] == "PENDING_SEND"
    assert row["A_PUSH_STATUS"] == "NOT_READY"
    assert row["A_PUSH_ATTEMPT_COUNT"] == 0
    assert row["CALLBACK_TOKEN_HASH"] is None
    assert row["CALLBACK_TOKEN_USED_AT"] is None
    assert row["CALLBACK_TOKEN_EXP_AT"] is None
    assert row["B_ACK_REF"] is None
    assert row["B_ACK_AT"] is None
    assert row["B_DEADLINE_AT"] is None
    assert row["B_CALLBACK_AT"] is None
    assert row["COMPLETED_AT"] is None

    # Giả lập đã purge -> chặn replay
    with engine.begin() as conn:
        conn.execute(
            recon_relay_message.update()
            .where(recon_relay_message.c.ID == msg_id)
            .values(B_STATUS="CALLBACK_RECEIVED", A_PUSH_STATUS="DELIVERED", OVERALL_STATUS="COMPLETED")
        )
    purge_res = purge_relay_payloads(admin, {"older_than_days": 1, "route_id": route["id"]}, engine=engine)
    assert purge_res.ok and purge_res.data is not None and purge_res.data["purged_count"] == 1

    r_purged = replay_relay_message(operator, msg_id, "TO_B", engine=engine)
    assert not r_purged.ok and r_purged.code == ErrorCode.RELAY_INVALID_STATE.value


def test_allowlist_path_traversal_and_header_update_validation(relay_env: dict[str, Any]) -> None:
    """Finding #18 & #20: chặn path traversal '..' trong allowlist reply_to_url và kiểm tra header key khi update."""
    engine: Engine = relay_env["engine"]
    admin: Ctx = relay_env["users"]["ADMIN"]

    route = _create_active_route(
        relay_env,
        code="TRAVERSAL_RT",
        a_auth_mode="BEARER_TOKEN",
        a_reply_url_allowlist=["https://system-a.partner.example/hooks"],
    )

    # Hợp lệ: dưới prefix /hooks
    st_ok, _ = accept_inbound_message(
        engine,
        route["code"],
        b'{"k":1}',
        {"Authorization": f"Bearer {route['plain_a_secret']}"},
        idempotency_key="trav-ok",
        reply_to_url="https://system-a.partner.example/hooks/orders",
        resolver=PUBLIC_RESOLVER,
    )
    assert st_ok == 202

    # Từ chối path traversal '..' và '%2e%2e'
    for bad_reply in (
        "https://system-a.partner.example/hooks/../admin/secret",
        "https://system-a.partner.example/hooks/%2e%2e/admin/secret",
    ):
        st_bad, body_bad = accept_inbound_message(
            engine,
            route["code"],
            b'{"k":2}',
            {"Authorization": f"Bearer {route['plain_a_secret']}"},
            idempotency_key=f"trav-bad-{bad_reply[-10:]}",
            reply_to_url=bad_reply,
            resolver=PUBLIC_RESOLVER,
        )
        assert st_bad == 400 and body_bad["code"] == ErrorCode.RELAY_REPLY_URL_NOT_ALLOWED.value

    # Finding #18: khóa tuyến rồi cập nhật sang HEADER với khóa header không hợp lệ -> VALIDATION_ERROR
    set_relay_route_active(admin, route["id"], False, engine=engine)
    upd_bad = update_relay_route(
        admin,
        route["id"],
        {"b_callback_embed_mode": "HEADER", "b_callback_url_key": "invalid header/name"},
        engine=engine,
    )
    assert not upd_bad.ok and upd_bad.code == ErrorCode.VALIDATION_ERROR.value

    # Finding #11: get_open_circuit_route_ids_both trả cặp (open_a, open_b)
    open_a, open_b = get_open_circuit_route_ids_both(engine)
    assert isinstance(open_a, set) and isinstance(open_b, set)
