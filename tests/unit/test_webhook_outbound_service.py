"""Unit & integration tests cho Outbound Webhook Service — Bước 2 Task 123 (TDD: test viết trước)."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, select

from app.core.context import Ctx, Role
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_user,
    recon_webhook_outbox,
)
from app.engine.webhook_sig import verify_webhook_hmac
from app.schemas.errors import ErrorCode
from app.services.webhook_outbound import (
    create_webhook_subscription,
    delete_webhook_subscription,
    deliver_pending_outbox,
    emit_outbound_event,
    get_webhook_subscription,
    list_webhook_outbox,
    list_webhook_subscriptions,
    ping_webhook_subscription,
    retry_outbox_item,
    rotate_subscription_secret,
    update_webhook_subscription,
)


def _public_resolver(_host: str, _port: int | None) -> list[str]:
    return ["93.184.216.34"]


@pytest.fixture
def wh_out_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Engine, dict[str, Ctx]]:
    db_file = tmp_path / "webhook_outbound_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "super-secret-key-outbound-123456")

    from app.core.config import get_settings
    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache
    from tests.conftest import seed_perm_basics

    get_settings.cache_clear()
    engine = create_engine(db_url)
    metadata.create_all(engine)

    for mod_path in (
        "app.db.engine",
        "app.services.perm",
        "app.services.menu_sync",
        "app.services.api_connector",
        "app.services.webhook_outbound",
    ):
        monkeypatch.setattr(f"{mod_path}.get_recon_engine", lambda: engine)

    sync_from_code(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        for uid, uname in [(1, "admin"), (2, "owner"), (3, "operator"), (4, "viewer")]:
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=uname.title(),
                    PASSWORD_HASH="hash",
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

    seed_perm_basics(
        engine,
        {
            1: ["ADMIN"],
            2: ["TEMPLATE_OWNER"],
            3: ["OPERATOR"],
            4: ["VIEWER"],
        },
    )
    clear_perm_cache()

    ctxs = {
        "admin": Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN]),
        "owner": Ctx(user_id=2, username="owner", full_name="Owner", roles=[Role.TEMPLATE_OWNER]),
        "operator": Ctx(user_id=3, username="operator", full_name="Operator", roles=[Role.OPERATOR]),
        "viewer": Ctx(user_id=4, username="viewer", full_name="Viewer", roles=[Role.VIEWER]),
    }
    return engine, ctxs


@pytest.fixture
def local_webhook_server() -> Any:
    """HTTP receiver nội bộ trên 127.0.0.1:0 ghi nhận mọi request & trả kết quả theo hàng đợi cấu hình."""
    state: dict[str, Any] = {
        "requests": [],
        "responses": [],  # list of (status_code, body_str, extra_headers_dict)
    }

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length)
            state["requests"].append(
                {
                    "path": self.path,
                    "headers": {k: v for k, v in self.headers.items()},
                    "headers_ci": {k.lower(): v for k, v in self.headers.items()},
                    "raw_body": raw_body,
                }
            )
            if state["responses"]:
                code, body_text, extra_hdrs = state["responses"].pop(0)
            else:
                code, body_text, extra_hdrs = (200, '{"received":true}', {})

            body_bytes = body_text.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body_bytes)))
            for hk, hv in extra_hdrs.items():
                self.send_header(hk, hv)
            self.end_headers()
            self.wfile.write(body_bytes)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/webhook", state
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 1. RBAC & Secret Redaction Tests
# ---------------------------------------------------------------------------


def test_outbound_webhook_rbac_and_secret_redaction(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    owner = ctxs["owner"]
    operator = ctxs["operator"]
    viewer = ctxs["viewer"]

    payload = {
        "code": "SUB_ERP_NOTIFY",
        "name": "Thông báo ERP",
        "target_url": "https://hooks.example.com/recon",
        "events": ["RECON_RUN_COMPLETED", "INGEST_COMPLETED"],
        "secret": "top-secret-hmac-key-999",
    }

    # TEMPLATE_OWNER, OPERATOR, VIEWER all denied on create
    for non_admin in (owner, operator, viewer):
        res_denied = create_webhook_subscription(non_admin, payload, resolver=_public_resolver)
        assert not res_denied.ok and res_denied.code == ErrorCode.FORBIDDEN

    # ADMIN creates subscription -> receives plain_secret ONCE
    r_create = create_webhook_subscription(admin, payload, resolver=_public_resolver)
    assert r_create.ok and r_create.data is not None
    sub_id = int(r_create.data["id"])
    assert r_create.data["plain_secret"] == "top-secret-hmac-key-999"
    assert r_create.data["has_secret"] is True
    assert "SECRET_ENC" not in r_create.data

    # Duplicate code rejected
    r_dup = create_webhook_subscription(admin, payload, resolver=_public_resolver)
    assert not r_dup.ok and r_dup.code == ErrorCode.WEBHOOK_CODE_EXISTS

    # TEMPLATE_OWNER (has 'integrations' menu) CAN view list/get/outbox without seeing secrets
    r_list_owner = list_webhook_subscriptions(owner)
    assert r_list_owner.ok and r_list_owner.data is not None
    assert len(r_list_owner.data) == 1
    assert "plain_secret" not in r_list_owner.data[0]
    assert "secret" not in r_list_owner.data[0]
    assert r_list_owner.data[0]["has_secret"] is True

    r_get_owner = get_webhook_subscription(owner, sub_id)
    assert r_get_owner.ok and r_get_owner.data is not None
    assert "plain_secret" not in r_get_owner.data

    assert list_webhook_outbox(owner).ok is True

    # OPERATOR and VIEWER denied even on list/get/outbox
    for no_menu_ctx in (operator, viewer):
        assert list_webhook_subscriptions(no_menu_ctx).code == ErrorCode.FORBIDDEN
        assert get_webhook_subscription(no_menu_ctx, sub_id).code == ErrorCode.FORBIDDEN
        assert list_webhook_outbox(no_menu_ctx).code == ErrorCode.FORBIDDEN

    # TEMPLATE_OWNER denied on update, rotate, ping, retry, delete
    assert update_webhook_subscription(owner, sub_id, {"name": "Blocked"}, resolver=_public_resolver).code == (
        ErrorCode.FORBIDDEN
    )
    assert rotate_subscription_secret(owner, sub_id).code == ErrorCode.FORBIDDEN
    assert ping_webhook_subscription(owner, sub_id).code == ErrorCode.FORBIDDEN
    assert retry_outbox_item(owner, 1).code == ErrorCode.FORBIDDEN
    assert delete_webhook_subscription(owner, sub_id).code == ErrorCode.FORBIDDEN

    # ADMIN updates & rotates secret -> plain_secret returned once on rotate, ROW_VERSION increments
    r_upd = update_webhook_subscription(
        admin,
        sub_id,
        {"name": "Thông báo ERP v2", "row_version": 1},
        resolver=_public_resolver,
    )
    assert r_upd.ok and r_upd.data is not None
    assert r_upd.data["row_version"] == 2
    assert "plain_secret" not in r_upd.data

    # Stale row_version -> STALE_DATA
    r_stale = update_webhook_subscription(
        admin,
        sub_id,
        {"name": "Stale", "row_version": 1},
        resolver=_public_resolver,
    )
    assert not r_stale.ok and r_stale.code == ErrorCode.STALE_DATA

    r_rot = rotate_subscription_secret(admin, sub_id)
    assert r_rot.ok and r_rot.data is not None
    assert len(r_rot.data["plain_secret"]) >= 32
    assert r_rot.data["row_version"] == 3

    # Verify RECON_AUDIT_LOG never contains secret values
    with engine.connect() as conn:
        audit_rows = conn.execute(select(recon_audit_log)).mappings().all()
        assert len(audit_rows) >= 3
        raw_dump = json.dumps([dict(r) for r in audit_rows], default=str)
        assert "top-secret-hmac-key-999" not in raw_dump
        assert r_rot.data["plain_secret"] not in raw_dump

    # ADMIN deletes subscription cleanly
    r_del = delete_webhook_subscription(admin, sub_id)
    assert r_del.ok
    assert get_webhook_subscription(admin, sub_id).code == ErrorCode.WEBHOOK_NOT_FOUND


# ---------------------------------------------------------------------------
# 2. SSRF Protection on Create / Update & Delivery Time (DNS Rebinding / Redirect)
# ---------------------------------------------------------------------------


def test_outbound_ssrf_protection_config_and_delivery(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
    local_webhook_server: tuple[str, dict[str, Any]],
) -> None:
    engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    local_url, srv_state = local_webhook_server

    # 1. Create blocks loopback, link-local metadata, and private LAN when allow_private_net=False
    for blocked_url in (
        "http://127.0.0.1:8050/internal",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.20.30.40/hook",
        "http://192.168.1.10/hook",
    ):
        res = create_webhook_subscription(
            admin,
            {
                "code": "SSRF_BAD",
                "name": "Bad Target",
                "target_url": blocked_url,
                "events": ["INGEST_COMPLETED"],
                "allow_private_net": False,
            },
        )
        assert not res.ok and res.code == ErrorCode.SSRF_BLOCKED

    # 2. Even with allow_private_net=True, cloud metadata 169.254.169.254 is ALWAYS blocked
    res_meta = create_webhook_subscription(
        admin,
        {
            "code": "SSRF_META",
            "name": "Cloud Metadata",
            "target_url": "http://169.254.169.254/latest/meta-data/",
            "events": ["INGEST_COMPLETED"],
            "allow_private_net": True,
        },
    )
    assert not res_meta.ok and res_meta.code == ErrorCode.SSRF_BLOCKED

    # 3. Private LAN IP allowed when ADMIN sets allow_private_net=True
    res_lan = create_webhook_subscription(
        admin,
        {
            "code": "LAN_SUB",
            "name": "LAN Webhook",
            "target_url": "http://10.20.30.40/hook",
            "events": ["INGEST_COMPLETED"],
            "allow_private_net": True,
        },
    )
    assert res_lan.ok and res_lan.data is not None

    # 4. Redirect to 169.254.169.254 at delivery time is caught by SafeRedirectHandler -> DEAD_LETTER!
    r_redir_sub = create_webhook_subscription(
        admin,
        {
            "code": "REDIR_TRAP",
            "name": "Redirect Trap",
            "target_url": local_url,
            "events": ["INGEST_FAILED"],
            "max_retries": 5,
        },
        allow_loopback_for_test=True,
    )
    assert r_redir_sub.ok and r_redir_sub.data is not None
    redir_sub_id = int(r_redir_sub.data["id"])

    srv_state["responses"].append((302, "", {"Location": "http://169.254.169.254/latest/meta-data/"}))
    enqueued = emit_outbound_event(
        "INGEST_FAILED",
        "batch-99",
        {"dataset_code": "SALES", "error": "bad date"},
        engine=engine,
    )
    assert enqueued == 1

    stats = deliver_pending_outbox(allow_loopback_for_test=True, engine=engine)
    assert stats["dead_letter"] == 1
    assert stats["delivered"] == 0

    with engine.connect() as conn:
        ob = (
            conn.execute(select(recon_webhook_outbox).where(recon_webhook_outbox.c.SUBSCRIPTION_ID == redir_sub_id))
            .mappings()
            .one()
        )
        assert ob["STATUS"] == "DEAD_LETTER"
        assert "SSRF" in str(ob["LAST_ERROR"]).upper() or "169.254" in str(ob["LAST_ERROR"])


# ---------------------------------------------------------------------------
# 3. Event Filtering, Secret Sanitization, HMAC Delivery, Backoff & Manual Retry
# ---------------------------------------------------------------------------


def test_emit_filter_hmac_delivery_exponential_backoff_and_ping(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
    local_webhook_server: tuple[str, dict[str, Any]],
) -> None:
    engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    local_url, srv_state = local_webhook_server

    # Sub 1: Filtered to template_id=10, max_retries=3
    r_s1 = create_webhook_subscription(
        admin,
        {
            "code": "SUB_TPL_10",
            "name": "Sub Template 10",
            "target_url": local_url,
            "events": ["RECON_RUN_COMPLETED", "RECON_MISMATCH_DETECTED"],
            "secret": "hmac-signing-secret-abc123",
            "event_filter": {"template_id": 10},
            "max_retries": 3,
            "timeout_sec": 5,
        },
        allow_loopback_for_test=True,
    )
    assert r_s1.ok and r_s1.data is not None
    sub1_id = int(r_s1.data["id"])

    # Sub 2: Inactive subscription -> never enqueued
    r_s2 = create_webhook_subscription(
        admin,
        {
            "code": "SUB_INACTIVE",
            "name": "Inactive Sub",
            "target_url": local_url,
            "events": ["RECON_RUN_COMPLETED"],
            "is_active": False,
        },
        allow_loopback_for_test=True,
    )
    assert r_s2.ok

    # Emit event for template_id=99 -> filtered out (0 enqueued)
    assert (
        emit_outbound_event(
            "RECON_RUN_COMPLETED",
            "run-99",
            {"run_id": 99, "status": "DONE"},
            template_id=99,
            engine=engine,
        )
        == 0
    )

    # Emit event for template_id=10 with accidental secret field -> 1 enqueued & secret masked!
    assert (
        emit_outbound_event(
            "RECON_RUN_COMPLETED",
            "run-100",
            {
                "run_id": 100,
                "template_id": 10,
                "matched_rows": 450,
                "api_key": "SHOULD_BE_STRIPPED",
                "nested": {"db_password": "SHOULD_ALSO_BE_STRIPPED", "diff_count": 0},
            },
            template_id=10,
            engine=engine,
        )
        == 1
    )

    with engine.connect() as conn:
        ob_row = conn.execute(select(recon_webhook_outbox)).mappings().one()
        outbox_id = int(ob_row["ID"])
        stored_json = json.dumps(ob_row["PAYLOAD_JSON"])
        assert "SHOULD_BE_STRIPPED" not in stored_json
        assert "SHOULD_ALSO_BE_STRIPPED" not in stored_json
        assert ob_row["PAYLOAD_JSON"]["data"]["matched_rows"] == 450

    # Queue 3 failures (503, 502, 500) -> test backoff schedule (30s, 120s) -> DEAD_LETTER on 3rd failure!
    long_err_body = "E" * 900
    srv_state["responses"].extend(
        [
            (503, long_err_body, {}),
            (502, '{"error":"bad_gateway"}', {}),
            (500, '{"error":"crash"}', {}),
        ]
    )

    t0 = datetime(2026, 12, 5, 10, 0, 0)

    # Attempt 1 at t0 -> fails 503 -> PENDING, ATTEMPT_COUNT=1, NEXT_RETRY_AT = t0 + 30s
    d1 = deliver_pending_outbox(now_utc=t0, allow_loopback_for_test=True, engine=engine)
    assert d1 == {"claimed": 1, "delivered": 0, "retried": 1, "dead_letter": 0}

    # Verify HMAC signature on the wire!
    req1 = srv_state["requests"][-1]
    sig_hdr = req1["headers_ci"].get("x-reconhub-signature")
    ts_hdr = req1["headers_ci"].get("x-reconhub-timestamp")
    evt_hdr = req1["headers_ci"].get("x-reconhub-event")
    ctype_hdr = req1["headers_ci"].get("content-type")
    assert evt_hdr == "RECON_RUN_COMPLETED"
    assert ctype_hdr == "application/json; charset=utf-8"
    assert ts_hdr is not None
    ok_sig, sig_err = verify_webhook_hmac(
        "hmac-signing-secret-abc123",
        req1["raw_body"],
        sig_hdr,
        ts_hdr,
        now_ts=int(ts_hdr),
    )
    assert ok_sig is True, sig_err

    # Before NEXT_RETRY_AT (t0 + 10s) -> nothing claimed!
    d_early = deliver_pending_outbox(
        now_utc=t0 + timedelta(seconds=10),
        allow_loopback_for_test=True,
        engine=engine,
    )
    assert d_early["claimed"] == 0

    # Attempt 2 at t0 + 30s -> fails 502 -> PENDING, ATTEMPT_COUNT=2, NEXT_RETRY_AT = (t0 + 30s) + 120s
    t1 = t0 + timedelta(seconds=30)
    d2 = deliver_pending_outbox(now_utc=t1, allow_loopback_for_test=True, engine=engine)
    assert d2 == {"claimed": 1, "delivered": 0, "retried": 1, "dead_letter": 0}

    with engine.connect() as conn:
        ob_after_2 = (
            conn.execute(select(recon_webhook_outbox).where(recon_webhook_outbox.c.ID == outbox_id)).mappings().one()
        )
        assert int(ob_after_2["ATTEMPT_COUNT"]) == 2
        assert ob_after_2["NEXT_RETRY_AT"] == t1 + timedelta(seconds=120)

    # Attempt 3 at t1 + 120s -> fails 500 -> ATTEMPT_COUNT=3 == max_retries(3) -> DEAD_LETTER!
    t2 = t1 + timedelta(seconds=120)
    d3 = deliver_pending_outbox(now_utc=t2, allow_loopback_for_test=True, engine=engine)
    assert d3 == {"claimed": 1, "delivered": 0, "retried": 0, "dead_letter": 1}

    with engine.connect() as conn:
        ob_dl = (
            conn.execute(select(recon_webhook_outbox).where(recon_webhook_outbox.c.ID == outbox_id)).mappings().one()
        )
        assert ob_dl["STATUS"] == "DEAD_LETTER"
        assert int(ob_dl["LAST_HTTP_STATUS"]) == 500

    # Manual retry by ADMIN resets DEAD_LETTER -> PENDING (ATTEMPT_COUNT=0, NEXT_RETRY_AT=None) + audit log
    r_retry = retry_outbox_item(admin, outbox_id)
    assert r_retry.ok and r_retry.data is not None
    assert r_retry.data["status"] == "PENDING"
    assert r_retry.data["attempt_count"] == 0

    # Server now returns 200 OK with >500-char body -> DELIVERED & response snippet truncated <= 500 chars!
    srv_state["responses"].append((200, "K" * 800, {}))
    d_ok = deliver_pending_outbox(now_utc=t2 + timedelta(seconds=5), allow_loopback_for_test=True, engine=engine)
    assert d_ok == {"claimed": 1, "delivered": 1, "retried": 0, "dead_letter": 0}

    outbox_list = list_webhook_outbox(admin, subscription_id=sub1_id, status="DELIVERED")
    assert outbox_list.ok and outbox_list.data is not None and len(outbox_list.data) == 1
    delivered_item = outbox_list.data[0]
    assert delivered_item["last_http_status"] == 200
    assert delivered_item["delivered_at"] is not None
    assert len(delivered_item["last_response_snippet"]) <= 500

    # Ping test by ADMIN sends signed WEBHOOK_PING and returns HTTP 200
    srv_state["responses"].append((200, '{"pong":true}', {}))
    r_ping = ping_webhook_subscription(admin, sub1_id, allow_loopback_for_test=True)
    assert r_ping.ok and r_ping.data is not None
    assert r_ping.data["ok_delivery"] is True
    assert r_ping.data["http_status"] == 200
    ping_req = srv_state["requests"][-1]
    assert ping_req["headers_ci"].get("x-reconhub-event") == "WEBHOOK_PING"

    # Network timeout also increments attempt & schedules backoff cleanly
    class _TimeoutOpener:
        def open(self, *_args: Any, **_kwargs: Any) -> Any:
            raise TimeoutError("socket timed out")

    assert (
        emit_outbound_event(
            "RECON_MISMATCH_DETECTED",
            "run-101",
            {"run_id": 101, "diff_rows": 3},
            template_id=10,
            engine=engine,
        )
        == 1
    )
    t_to = datetime(2026, 12, 5, 12, 0, 0)
    d_to = deliver_pending_outbox(
        now_utc=t_to,
        allow_loopback_for_test=True,
        opener=_TimeoutOpener(),
        engine=engine,
    )
    assert d_to == {"claimed": 1, "delivered": 0, "retried": 1, "dead_letter": 0}


def test_outbound_two_layer_dest_auth_connector_401_refresh_and_non_retryable_4xx(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
    local_webhook_server: tuple[str, dict[str, Any]],
) -> None:
    """Kiểm chứng Outbound Webhook 2 lớp (API_KEY / CONNECTOR SESSION_TOKEN + HMAC), tự refresh 401 và không retry lỗi 401/403 tĩnh."""
    from app.services.api_connector import clear_connector_token_cache, create_api_connector

    engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    target_url, srv_state = local_webhook_server
    base_srv_url = target_url.rsplit("/", 1)[0]

    # 1. API_KEY + Custom Headers + HMAC Signature + giữ nguyên secret khi update tên
    r_ak = create_webhook_subscription(
        admin,
        {
            "code": "SUB_GW_APIKEY",
            "name": "Bắn qua Kong API Gateway",
            "target_url": target_url,
            "events": ["INGEST_COMPLETED"],
            "secret": "hmac-gw-secret-12345",
            "dest_auth_type": "API_KEY",
            "dest_auth_config": {
                "header_name": "X-External-Key",
                "api_key": "ext-gw-secret-key-999",
            },
            "custom_headers": {"Abp.TenantId": "2"},
            "allow_private_net": True,
            "max_retries": 4,
        },
        allow_loopback_for_test=True,
    )
    assert r_ak.ok and r_ak.data is not None
    sub_ak_id = int(r_ak.data["id"])
    assert r_ak.data["dest_auth_type"] == "API_KEY"
    assert r_ak.data["has_dest_auth_secret"] is True
    assert r_ak.data["dest_auth_meta"] == {"header_name": "X-External-Key"}
    assert r_ak.data["custom_header_names"] == ["Abp.TenantId"]
    assert "ext-gw-secret-key-999" not in json.dumps(r_ak.data)

    # Cập nhật tên đăng ký nhưng không truyền lại api_key -> vẫn giữ nguyên api_key đã mã hóa
    r_upd_ak = update_webhook_subscription(
        admin,
        sub_ak_id,
        {
            "name": "Bắn qua Kong API Gateway (đã sửa tên)",
            "dest_auth_type": "API_KEY",
            "dest_auth_config": {"header_name": "X-External-Key"},
            "row_version": 1,
        },
        allow_loopback_for_test=True,
    )
    assert r_upd_ak.ok and r_upd_ak.data is not None
    assert r_upd_ak.data["has_dest_auth_secret"] is True

    srv_state["responses"].append((200, '{"accepted":true}', {}))
    r_ping_ak = ping_webhook_subscription(admin, sub_ak_id, allow_loopback_for_test=True)
    assert r_ping_ak.ok and r_ping_ak.data is not None and r_ping_ak.data["ok_delivery"] is True

    sent_ak = srv_state["requests"][-1]
    assert sent_ak["headers_ci"].get("x-external-key") == "ext-gw-secret-key-999"
    assert sent_ak["headers_ci"].get("abp.tenantid") == "2"
    assert sent_ak["headers_ci"].get("webhook-id") is not None
    ok_hmac, _ = verify_webhook_hmac(
        "hmac-gw-secret-12345",
        sent_ak["raw_body"],
        sent_ak["headers_ci"].get("x-reconhub-signature"),
        sent_ak["headers_ci"].get("x-reconhub-timestamp"),
        now_ts=int(sent_ak["headers_ci"]["x-reconhub-timestamp"]),
    )
    assert ok_hmac is True

    # Lỗi 403 Forbidden (sai API Key trên Gateway) -> chuyển thẳng sang DEAD_LETTER ngay lần đầu (không retry 4 lần)
    assert emit_outbound_event("INGEST_COMPLETED", "ing-1", {"rows": 10}, engine=engine) == 1
    srv_state["responses"].append((403, '{"error":"invalid_api_key"}', {}))
    d_403 = deliver_pending_outbox(allow_loopback_for_test=True, engine=engine)
    assert d_403 == {"claimed": 1, "delivered": 0, "retried": 0, "dead_letter": 1}

    # Tắt SUB_GW_APIKEY để kiểm thử riêng CONNECTOR (SESSION_TOKEN + reactive 401 refresh)
    assert update_webhook_subscription(admin, sub_ak_id, {"is_active": False}, allow_loopback_for_test=True).ok

    # 2. CONNECTOR với SESSION_TOKEN: tự lấy token -> gặp 401 -> tự xin lại token mới 1 lần & gửi thành công!
    clear_connector_token_cache()
    c_res = create_api_connector(
        admin,
        {
            "code": "EXT_HOOK_CONN",
            "name": "External Session Auth Connector",
            "base_url": base_srv_url,
            "auth_type": "SESSION_TOKEN",
            "allow_private_net": True,
            "default_headers": {"X-Partner-Org": "NDV"},
            "auth_config": {
                "location": "HEADER",
                "header_name": "Authorization",
                "login_url": f"{base_srv_url}/login",
                "login_method": "POST",
                "login_content_type": "JSON",
                "login_body": '{"u":"svc","p":"synthetic_pw"}',
                "token_extract_path": "$.token",
                "token_prefix": "Bearer ",
            },
        },
    )
    assert c_res.ok and c_res.data is not None
    conn_id = int(c_res.data["id"])

    r_sub_conn = create_webhook_subscription(
        admin,
        {
            "code": "SUB_EXT_CONN",
            "name": "Outbound dùng Connector Session",
            "target_url": target_url,
            "events": ["INGEST_COMPLETED"],
            "dest_auth_type": "CONNECTOR",
            "api_connector_id": conn_id,
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    assert r_sub_conn.ok and r_sub_conn.data is not None
    assert r_sub_conn.data["api_connector_code"] == "EXT_HOOK_CONN"

    # Kịch bản phản hồi tuần tự trên mock server:
    # (1) POST /login -> trả tok-1
    # (2) POST /webhook (với tok-1) -> trả 401 Unauthorized (token bị thu hồi sớm)
    # (3) POST /login (reactive refresh!) -> trả tok-2
    # (4) POST /webhook (với tok-2) -> trả 200 OK!
    srv_state["responses"].extend(
        [
            (200, '{"token":"tok-1","expires_in":3600}', {}),
            (401, '{"error":"token_revoked"}', {}),
            (200, '{"token":"tok-2","expires_in":3600}', {}),
            (200, '{"delivered":true}', {}),
        ]
    )
    assert emit_outbound_event("INGEST_COMPLETED", "ing-2", {"rows": 200}, engine=engine) == 1
    d_conn = deliver_pending_outbox(allow_loopback_for_test=True, engine=engine)
    assert d_conn == {"claimed": 1, "delivered": 1, "retried": 0, "dead_letter": 0}

    last_wh_req = srv_state["requests"][-1]
    assert last_wh_req["headers_ci"].get("authorization") == "Bearer tok-2"
    assert last_wh_req["headers_ci"].get("x-partner-org") == "NDV"
    assert last_wh_req["headers_ci"].get("x-reconhub-signature", "").startswith("sha256=")

    # Kiểm tra RECON_AUDIT_LOG không lộ api_key hay header secret
    with engine.connect() as conn:
        aud_dump = json.dumps([dict(r) for r in conn.execute(select(recon_audit_log)).mappings().all()], default=str)
        assert "ext-gw-secret-key-999" not in aud_dump


def test_outbound_payload_transformer_modes_injection_safety_and_retry_rerender(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
    local_webhook_server: tuple[str, dict[str, Any]],
) -> None:
    """Kiểm chứng bộ biến đổi Payload Outbound (DATA_ONLY, SLACK_CHAT, TEAMS_CARD, CUSTOM_JSON AST), chống JSON injection và re-render khi sửa mẫu."""
    from app.services.webhook_outbound import preview_outbound_payload

    engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    target_url, srv_state = local_webhook_server

    # 1. Từ chối mẫu JSON sai cú pháp hoặc truy cập thuộc tính nội bộ __class__
    for bad_tpl in (
        "",
        "{invalid_json",
        '{"hack": "{{__class__}}"}',
        '{"unclosed": "{{data.dataset_code"}',
    ):
        r_bad = create_webhook_subscription(
            admin,
            {
                "code": "SUB_BAD_TPL",
                "name": "Mẫu lỗi",
                "target_url": target_url,
                "events": ["INGEST_COMPLETED"],
                "payload_mode": "CUSTOM_JSON",
                "payload_template": bad_tpl,
                "allow_private_net": True,
            },
            allow_loopback_for_test=True,
        )
        assert not r_bad.ok and r_bad.code == ErrorCode.VALIDATION_ERROR

    # 2. Xem trước các chế độ dựng sẵn SLACK_CHAT, TEAMS_CARD, DATA_ONLY và CUSTOM_JSON
    for p_mode in ("STANDARD", "DATA_ONLY", "SLACK_CHAT", "TEAMS_CARD"):
        r_prev = preview_outbound_payload(admin, payload_mode=p_mode, sample_event_type="INGEST_COMPLETED")
        assert r_prev.ok and r_prev.data is not None

    custom_tpl = (
        "{\n"
        '  "erpEvent": "{{event_type}}",\n'
        '  "dataset": "{{data.dataset_code | \'UNKNOWN\'}}",\n'
        '  "rows": {{data.inserted_rows | 0}},\n'
        '  "note": "Chi tiết: {{data.error_message | \'OK\'}}",\n'
        '  "raw": {{data}}\n'
        "}"
    )
    r_sub = create_webhook_subscription(
        admin,
        {
            "code": "SUB_CUSTOM_ERP",
            "name": "Bắn JSON tùy chỉnh sang SAP",
            "target_url": target_url,
            "events": ["INGEST_COMPLETED", "INGEST_FAILED"],
            "secret": "sap-hmac-secret-99999",
            "payload_mode": "CUSTOM_JSON",
            "payload_template": custom_tpl,
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    assert r_sub.ok and r_sub.data is not None
    sub_id = int(r_sub.data["id"])
    assert r_sub.data["payload_mode"] == "CUSTOM_JSON"

    # 3. Chống JSON Injection khi dữ liệu sự kiện chứa dấu ngoặc kép, xuống dòng và chuỗi giả {{...}}
    malicious_err = 'Thiếu cột "DOC_NO"\n}, "injected_admin": true, "x": "{{event_type}}'
    assert (
        emit_outbound_event(
            "INGEST_FAILED",
            "ing-inj-1",
            {
                "dataset_code": "DS_INVOICE",
                "inserted_rows": None,
                "error_message": malicious_err,
            },
            engine=engine,
        )
        == 1
    )

    # Giả lập đích trả 400 ở lần đầu do đối tác yêu cầu đổi tên trường "erpEvent" -> "actionType"
    srv_state["responses"].append((400, '{"error":"missing actionType"}', {}))
    d_400 = deliver_pending_outbox(allow_loopback_for_test=True, engine=engine)
    assert d_400 == {"claimed": 1, "delivered": 0, "retried": 0, "dead_letter": 1}

    first_req = srv_state["requests"][-1]
    parsed_first = json.loads(first_req["raw_body"].decode("utf-8"))
    assert "injected_admin" not in parsed_first
    assert parsed_first["erpEvent"] == "INGEST_FAILED"
    assert parsed_first["rows"] == 0
    assert parsed_first["note"] == f"Chi tiết: {malicious_err}"

    # 4. Admin sửa lại mẫu JSON trên Subscription ("actionType") rồi bấm Gửi lại bản ghi DEAD_LETTER -> gửi mẫu mới + chữ ký HMAC khớp!
    updated_tpl = custom_tpl.replace('"erpEvent"', '"actionType"')
    r_upd = update_webhook_subscription(
        admin,
        sub_id,
        {
            "payload_mode": "CUSTOM_JSON",
            "payload_template": updated_tpl,
            "row_version": 1,
        },
        allow_loopback_for_test=True,
    )
    assert r_upd.ok

    ob_rows = list_webhook_outbox(admin, subscription_id=sub_id).data or []
    assert len(ob_rows) == 1
    assert retry_outbox_item(admin, int(ob_rows[0]["id"])).ok

    srv_state["responses"].append((200, '{"accepted":true}', {}))
    d_retry = deliver_pending_outbox(allow_loopback_for_test=True, engine=engine)
    assert d_retry == {"claimed": 1, "delivered": 1, "retried": 0, "dead_letter": 0}

    second_req = srv_state["requests"][-1]
    parsed_second = json.loads(second_req["raw_body"].decode("utf-8"))
    assert parsed_second["actionType"] == "INGEST_FAILED"
    assert "erpEvent" not in parsed_second
    ok_sig, _ = verify_webhook_hmac(
        "sap-hmac-secret-99999",
        second_req["raw_body"],
        second_req["headers_ci"].get("x-reconhub-signature"),
        second_req["headers_ci"].get("x-reconhub-timestamp"),
        now_ts=int(second_req["headers_ci"]["x-reconhub-timestamp"]),
    )
    assert ok_sig is True


# ---------------------------------------------------------------------------
# 4. Universal Webhook Bus — Audit Listener, Cache O(1), Content Filter & Catalog (Task 125)
# ---------------------------------------------------------------------------


def test_audit_listener_wildcards_prefix_alias_and_future_entity(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
    local_webhook_server: tuple[str, dict[str, Any]],
) -> None:
    """TC-FN-01 & TC-FN-02: Đăng ký AUDIT.*, AUDIT.<ENTITY>.*, bí danh tiền tố RECON_ và thực thể mới tự phát Outbox."""
    from app.core.audit import write_audit_log

    engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    target_url, _ = local_webhook_server

    subs_spec = [
        ("SUB_AUDIT_ALL", ["AUDIT.*"]),
        ("SUB_AUDIT_USER_ALL", ["AUDIT.USER.*"]),
        ("SUB_AUDIT_USER_CREATE", ["AUDIT.USER.CREATE_USER"]),
        ("SUB_AUDIT_DS_ALIAS", ["AUDIT.DATA_SOURCE.*"]),
        ("SUB_AUDIT_CUSTOM", ["AUDIT.RECON_CUSTOM_ENTITY.APPROVE"]),
    ]
    sub_ids: dict[str, int] = {}
    for code, events in subs_spec:
        res = create_webhook_subscription(
            admin,
            {
                "code": code,
                "name": code,
                "target_url": target_url,
                "events": events,
                "allow_private_net": True,
            },
            allow_loopback_for_test=True,
        )
        assert res.ok and res.data is not None
        sub_ids[code] = int(res.data["id"])

    with engine.begin() as conn:
        write_audit_log(
            conn,
            "USER",
            101,
            "CREATE_USER",
            "admin",
            new_data={"username": "ketoan01", "role": "OPERATOR"},
        )
        write_audit_log(
            conn,
            "RECON_DATA_SOURCE",
            5,
            "UPDATE_DATA_SOURCE",
            "admin",
            old_data={"host": "old-db"},
            new_data={"host": "new-db"},
        )
        write_audit_log(
            conn,
            "RECON_CUSTOM_ENTITY",
            777,
            "APPROVE",
            "admin",
            new_data={"status": "APPROVED"},
        )

    with engine.connect() as conn:
        outbox_rows = conn.execute(select(recon_webhook_outbox)).mappings().all()

    by_event: dict[str, set[int]] = {}
    for row in outbox_rows:
        by_event.setdefault(str(row["EVENT_TYPE"]), set()).add(int(row["SUBSCRIPTION_ID"]))

    assert by_event["AUDIT.USER.CREATE_USER"] == {
        sub_ids["SUB_AUDIT_ALL"],
        sub_ids["SUB_AUDIT_USER_ALL"],
        sub_ids["SUB_AUDIT_USER_CREATE"],
    }
    assert by_event["AUDIT.RECON_DATA_SOURCE.UPDATE_DATA_SOURCE"] == {
        sub_ids["SUB_AUDIT_ALL"],
        sub_ids["SUB_AUDIT_DS_ALIAS"],
    }
    assert by_event["AUDIT.RECON_CUSTOM_ENTITY.APPROVE"] == {
        sub_ids["SUB_AUDIT_ALL"],
        sub_ids["SUB_AUDIT_CUSTOM"],
    }

    # Kiểm tra emit_outbound_event chấp nhận các Domain Event mới và từ chối wildcard
    r_dom = create_webhook_subscription(
        admin,
        {
            "code": "SUB_NEW_DOMAIN",
            "name": "New domain events",
            "target_url": target_url,
            "events": ["REPORT_EXPORT_READY", "REPORT_EXPORT_FAILED", "BATCH_RUN_COMPLETED"],
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    assert r_dom.ok
    assert emit_outbound_event("REPORT_EXPORT_READY", "exp-1", {"export_id": 1, "report_id": 12}, engine=engine) == 1
    assert emit_outbound_event("REPORT_EXPORT_FAILED", "exp-2", {"export_id": 2, "report_id": 12}, engine=engine) == 1
    assert emit_outbound_event("BATCH_RUN_COMPLETED", "batch-1", {"batch_id": 1, "status": "DONE"}, engine=engine) == 1
    assert emit_outbound_event("AUDIT.*", "bad-wild", {"x": 1}, engine=engine) == 0


def test_audit_listener_rollback_and_partial_db_safety(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
    local_webhook_server: tuple[str, dict[str, Any]],
    tmp_path: Path,
) -> None:
    """TC-FN-03 & TC-FN-04: Rollback transaction kéo theo rollback Outbox; DB thiếu bảng webhook vẫn ghi audit an toàn."""
    from app.core.audit import write_audit_log
    from app.services.webhook_outbound import invalidate_webhook_subscription_cache

    engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    target_url, _ = local_webhook_server

    r_sub = create_webhook_subscription(
        admin,
        {
            "code": "SUB_RB_AUDIT",
            "name": "Rollback audit sub",
            "target_url": target_url,
            "events": ["AUDIT.*"],
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    assert r_sub.ok

    # TC-FN-03: Giao dịch chính rollback -> bản tin Outbox cũng tự rollback (0 dòng)
    with pytest.raises(RuntimeError, match="simulated_rollback"):
        with engine.begin() as conn:
            write_audit_log(
                conn,
                "USER",
                909,
                "CREATE_USER",
                "admin",
                new_data={"username": "ghost_user"},
            )
            raise RuntimeError("simulated_rollback")

    with engine.connect() as conn:
        aud_909 = conn.execute(select(recon_audit_log).where(recon_audit_log.c.ENTITY_ID == "909")).all()
        ob_all = conn.execute(select(recon_webhook_outbox)).all()
        assert len(aud_909) == 0
        assert len(ob_all) == 0

    # TC-FN-04: DB cục bộ chỉ tạo bảng RECON_AUDIT_LOG (không có bảng RECON_WEBHOOK_SUBSCRIPTION / OUTBOX)
    partial_url = f"sqlite:///{(tmp_path / 'partial_audit_only.db').as_posix()}"
    partial_engine = create_engine(partial_url)
    recon_audit_log.create(partial_engine)
    invalidate_webhook_subscription_cache(partial_url)

    with partial_engine.begin() as pconn:
        write_audit_log(
            pconn,
            "USER",
            1,
            "CREATE_USER",
            "admin",
            new_data={"username": "partial_ok"},
        )

    with partial_engine.connect() as pconn:
        p_rows = pconn.execute(select(recon_audit_log)).mappings().all()
        assert len(p_rows) == 1
        assert p_rows[0]["ENTITY"] == "USER"
        assert p_rows[0]["NEW_JSON"]["username"] == "partial_ok"


def test_audit_listener_prevents_webhook_self_recursion(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
    local_webhook_server: tuple[str, dict[str, Any]],
) -> None:
    """TC-FN-05: Đăng ký AUDIT.* không bao giờ sinh bản tin Outbox vòng lặp cho các bảng RECON_WEBHOOK_*."""
    engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    target_url, srv_state = local_webhook_server

    r_watch = create_webhook_subscription(
        admin,
        {
            "code": "SUB_AUDIT_WATCHER",
            "name": "Watch all audit",
            "target_url": target_url,
            "events": ["AUDIT.*", "INGEST_COMPLETED"],
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    assert r_watch.ok and r_watch.data is not None
    watch_id = int(r_watch.data["id"])

    # Thực hiện đầy đủ các thao tác CRUD / PING / ROTATE / RETRY / DELETE trên webhook
    r_other = create_webhook_subscription(
        admin,
        {
            "code": "SUB_OTHER_WH",
            "name": "Other webhook",
            "target_url": target_url,
            "events": ["INGEST_COMPLETED"],
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    assert r_other.ok and r_other.data is not None
    other_id = int(r_other.data["id"])

    assert update_webhook_subscription(admin, other_id, {"name": "Other v2"}, allow_loopback_for_test=True).ok
    assert rotate_subscription_secret(admin, other_id).ok
    srv_state["responses"].append((200, '{"pong":true}', {}))
    assert ping_webhook_subscription(admin, other_id, allow_loopback_for_test=True).ok

    # Phát 1 sự kiện thường để có bản ghi outbox rồi gọi retry_outbox_item
    assert emit_outbound_event("INGEST_COMPLETED", "ing-loop-1", {"dataset_id": 1}, engine=engine) == 2
    ob_rows = list_webhook_outbox(admin, subscription_id=watch_id).data or []
    assert len(ob_rows) == 1
    assert retry_outbox_item(admin, int(ob_rows[0]["id"])).ok

    assert delete_webhook_subscription(admin, other_id).ok

    # Không có bất kỳ bản tin Outbox nào mang sự kiện AUDIT.RECON_WEBHOOK_* hay AUDIT.WEBHOOK_*
    with engine.connect() as conn:
        all_ob = conn.execute(select(recon_webhook_outbox)).mappings().all()
        audit_wh_rows = [
            r
            for r in all_ob
            if str(r["EVENT_TYPE"]).startswith("AUDIT.RECON_WEBHOOK_")
            or str(r["EVENT_TYPE"]).startswith("AUDIT.WEBHOOK_")
        ]
        assert audit_wh_rows == []


def test_subscription_content_filter_field_equals_report_actor_and_secret_redaction(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
    local_webhook_server: tuple[str, dict[str, Any]],
) -> None:
    """TC-FN-06 & TC-SEC-03: Lọc field_equals, report_id, actor; không cho dò secret qua field_equals; che 2 lớp."""
    from app.core.audit import write_audit_log

    engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    target_url, _ = local_webhook_server

    r_fe = create_webhook_subscription(
        admin,
        {
            "code": "SUB_FILTER_FE",
            "name": "Filter field_equals",
            "target_url": target_url,
            "events": ["AUDIT.RECON_RPT_EXPORT.*"],
            "event_filter": {"field_equals": {"new_data.status": "DONE"}},
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    assert r_fe.ok and r_fe.data is not None
    sub_fe_id = int(r_fe.data["id"])

    r_rpt = create_webhook_subscription(
        admin,
        {
            "code": "SUB_FILTER_RPT",
            "name": "Filter report_id",
            "target_url": target_url,
            "events": ["REPORT_EXPORT_READY", "AUDIT.RECON_REPORT.*"],
            "event_filter": {"report_id": 15},
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    assert r_rpt.ok and r_rpt.data is not None
    sub_rpt_id = int(r_rpt.data["id"])

    r_act = create_webhook_subscription(
        admin,
        {
            "code": "SUB_FILTER_ACTOR",
            "name": "Filter actor",
            "target_url": target_url,
            "events": ["AUDIT.USER.*"],
            "event_filter": {"actor": "Admin"},
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    assert r_act.ok and r_act.data is not None
    sub_act_id = int(r_act.data["id"])

    # Subscription cố tình dò trường nhạy cảm qua field_equals -> không bao giờ khớp!
    r_probe = create_webhook_subscription(
        admin,
        {
            "code": "SUB_PROBE_SECRET",
            "name": "Probe secret via field_equals",
            "target_url": target_url,
            "events": ["AUDIT.USER.*", "INGEST_COMPLETED"],
            "event_filter": {"field_equals": {"new_data.password": "***"}},
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    assert r_probe.ok and r_probe.data is not None
    sub_probe_id = int(r_probe.data["id"])

    r_probe_raw = create_webhook_subscription(
        admin,
        {
            "code": "SUB_PROBE_RAW",
            "name": "Probe raw secret",
            "target_url": target_url,
            "events": ["INGEST_COMPLETED"],
            "event_filter": {"field_equals": {"api_key": "raw-secret-123"}},
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    assert r_probe_raw.ok and r_probe_raw.data is not None
    sub_probe_raw_id = int(r_probe_raw.data["id"])

    with engine.begin() as conn:
        # 1. field_equals: RUNNING không khớp, DONE khớp
        write_audit_log(
            conn,
            "RECON_RPT_EXPORT",
            81,
            "EXECUTE",
            "admin",
            new_data={"status": "RUNNING", "report_id": 15},
        )
        write_audit_log(
            conn,
            "RECON_RPT_EXPORT",
            82,
            "EXECUTE",
            "admin",
            new_data={"status": "DONE", "report_id": 15},
        )
        # 2. report_id suy luận từ entity_id của RECON_REPORT
        write_audit_log(conn, "RECON_REPORT", 15, "UPDATE", "admin", new_data={"name": "RPT-15"})
        write_audit_log(conn, "RECON_REPORT", 99, "UPDATE", "admin", new_data={"name": "RPT-99"})
        # 3. actor + TC-SEC-03 che bí mật 2 lớp
        write_audit_log(
            conn,
            "USER",
            55,
            "UPDATE_USER",
            "admin",
            old_data={
                "username": "u55",
                "password": "OLD_PASSWORD_VAL",
                "db_secret": "OLD_SECRET_VAL",
                "access_token": "OLD_TOKEN_VAL",
            },
            new_data={
                "username": "u55",
                "status": "ACTIVE",
                "password": "NEW_PASSWORD_VAL",
                "client_secret": "NEW_SECRET_VAL",
                "refresh_token": "NEW_TOKEN_VAL",
                "cred_enc": "ENC_BLOB_VAL",
                "api_key": "API_KEY_VAL",
                "private_key": "PRIV_KEY_VAL",
                "authorization": "Bearer AUTH_VAL",
                "session_cookie": "COOKIE_VAL",
            },
        )
        # actor khác -> không khớp SUB_FILTER_ACTOR
        write_audit_log(
            conn,
            "USER",
            56,
            "UPDATE_USER",
            "operator",
            new_data={"username": "u56"},
        )

    # report_id filter trên Domain Event
    assert (
        emit_outbound_event(
            "REPORT_EXPORT_READY", "exp-15", {"export_id": 15, "report_id": 15}, report_id=15, engine=engine
        )
        == 1
    )
    assert (
        emit_outbound_event(
            "REPORT_EXPORT_READY", "exp-99", {"export_id": 99, "report_id": 99}, report_id=99, engine=engine
        )
        == 0
    )
    # Probe secret trên Domain Event
    assert (
        emit_outbound_event("INGEST_COMPLETED", "ing-sec", {"api_key": "raw-secret-123", "rows": 5}, engine=engine) == 0
    )

    with engine.connect() as conn:
        all_ob = conn.execute(select(recon_webhook_outbox)).mappings().all()

    fe_rows = [r for r in all_ob if int(r["SUBSCRIPTION_ID"]) == sub_fe_id]
    assert len(fe_rows) == 1
    assert fe_rows[0]["PAYLOAD_JSON"]["data"]["entity_id"] == "82"

    rpt_rows = [r for r in all_ob if int(r["SUBSCRIPTION_ID"]) == sub_rpt_id]
    assert len(rpt_rows) == 2
    assert {str(r["EVENT_TYPE"]) for r in rpt_rows} == {"AUDIT.RECON_REPORT.UPDATE", "REPORT_EXPORT_READY"}

    act_rows = [r for r in all_ob if int(r["SUBSCRIPTION_ID"]) == sub_act_id]
    assert len(act_rows) == 1
    assert act_rows[0]["PAYLOAD_JSON"]["data"]["entity_id"] == "55"

    # Không subscription dò bí mật nào được nhận bản tin
    assert [r for r in all_ob if int(r["SUBSCRIPTION_ID"]) in (sub_probe_id, sub_probe_raw_id)] == []

    # TC-SEC-03: Kiểm tra toàn bộ giá trị bí mật & khóa nhạy cảm không lọt vào PAYLOAD_JSON
    user_payload = act_rows[0]["PAYLOAD_JSON"]["data"]
    raw_dump = json.dumps(user_payload, ensure_ascii=False)
    for forbidden_val in (
        "OLD_PASSWORD_VAL",
        "OLD_SECRET_VAL",
        "OLD_TOKEN_VAL",
        "NEW_PASSWORD_VAL",
        "NEW_SECRET_VAL",
        "NEW_TOKEN_VAL",
        "ENC_BLOB_VAL",
        "API_KEY_VAL",
        "PRIV_KEY_VAL",
        "AUTH_VAL",
        "COOKIE_VAL",
    ):
        assert forbidden_val not in raw_dump
    for sensitive_key in (
        "password",
        "client_secret",
        "refresh_token",
        "cred_enc",
        "api_key",
        "private_key",
        "authorization",
        "session_cookie",
    ):
        assert sensitive_key not in user_payload["new_data"]
    assert user_payload["new_data"]["username"] == "u55"
    assert user_payload["new_data"]["status"] == "ACTIVE"


def test_list_available_webhook_events_dynamic_discovery_rbac_and_preview_hints(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    """TC-FN-09: Catalog sự kiện động tự phát hiện (ENTITY, ACTION) mới từ Audit, kiểm RBAC & gợi ý biến preview."""
    from app.core.audit import write_audit_log
    from app.services.webhook_outbound import list_available_webhook_events, preview_outbound_payload

    engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    owner = ctxs["owner"]
    operator = ctxs["operator"]
    viewer = ctxs["viewer"]

    # RBAC: chỉ người có menu integrations (admin, owner) được truy cập
    for denied in (operator, viewer):
        r_den = list_available_webhook_events(denied)
        assert not r_den.ok and r_den.code == ErrorCode.FORBIDDEN
    assert list_available_webhook_events(owner).ok

    with engine.begin() as conn:
        write_audit_log(conn, "USER", 1, "UNLOCK_ACCOUNT", "admin", new_data={"is_active": "Y"})
        write_audit_log(conn, "RECON_CUSTOM_APPROVAL", 9, "SIGN_OFF", "admin", new_data={"approved": True})
        write_audit_log(conn, "RECON_WEBHOOK_OUTBOX", 1, "RETRY", "admin", new_data={"status": "PENDING"})

    r_cat = list_available_webhook_events(admin)
    assert r_cat.ok and isinstance(r_cat.data, list)

    all_values = [item["value"] for grp in r_cat.data for item in grp["items"]]
    assert len(all_values) == len(set(all_values)), "Danh mục sự kiện không được trùng value"
    assert "REPORT_EXPORT_READY" in all_values
    assert "BATCH_RUN_COMPLETED" in all_values
    assert "AUDIT.*" in all_values
    assert "AUDIT.USER.UNLOCK_ACCOUNT" in all_values
    assert "AUDIT.RECON_CUSTOM_APPROVAL.SIGN_OFF" in all_values
    assert not any(v.startswith("AUDIT.RECON_WEBHOOK_") for v in all_values)

    # Kiểm tra preview_outbound_payload cho sự kiện mới & AUDIT.* có trả variable_hints
    for sample_ev, expected_hint in (
        ("REPORT_EXPORT_READY", "{{data.download_path}}"),
        ("BATCH_RUN_COMPLETED", "{{data.batch_id}}"),
        ("AUDIT.*", "{{data.new_data}}"),
        ("AUDIT.USER.CREATE_USER", "{{data.actor}}"),
    ):
        r_prev = preview_outbound_payload(admin, payload_mode="TEAMS_CARD", sample_event_type=sample_ev)
        assert r_prev.ok and r_prev.data is not None
        assert expected_hint in r_prev.data["variable_hints"]


def test_active_subscription_cache_o1_and_crud_invalidation(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
    local_webhook_server: tuple[str, dict[str, Any]],
) -> None:
    """Cache O(1): 0 query phụ lên RECON_WEBHOOK_SUBSCRIPTION khi cache nóng; CRUD xóa cache tức thì."""
    from sqlalchemy import event as sa_event

    from app.core.audit import write_audit_log
    from app.services.webhook_outbound import invalidate_webhook_subscription_cache

    engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    target_url, _ = local_webhook_server

    invalidate_webhook_subscription_cache(str(engine.url))

    sub_select_count = 0
    executed_statements: list[str] = []

    def _count_sub_selects(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        nonlocal sub_select_count
        sql_up = statement.strip().upper()
        executed_statements.append(sql_up)
        if "SELECT" in sql_up and "RECON_WEBHOOK_SUBSCRIPTION" in sql_up:
            sub_select_count += 1

    sa_event.listen(engine, "before_cursor_execute", _count_sub_selects)
    try:
        # 1. Lần đầu (cache miss) -> 1 SELECT nạp cache rỗng
        with engine.begin() as conn:
            write_audit_log(conn, "USER", 1, "LOGIN", "admin")
        assert sub_select_count == 1

        # 2. 5 lần tiếp theo trong TTL 2.0s (cache hit không khớp) -> ĐÚNG 1 câu SQL/lần (chỉ INSERT RECON_AUDIT_LOG, 0 SAVEPOINT, 0 SELECT)!
        for idx in range(2, 7):
            executed_statements.clear()
            with engine.begin() as conn:
                write_audit_log(conn, "USER", idx, "LOGIN", "admin")
            assert len(executed_statements) == 1, f"Kỳ vọng đúng 1 SQL (chỉ INSERT audit), thực tế: {executed_statements}"
            assert "INSERT" in executed_statements[0] and "RECON_AUDIT_LOG" in executed_statements[0]
            assert not any("SAVEPOINT" in s for s in executed_statements)
        assert sub_select_count == 1

        # 3. Tạo Subscription AUDIT.USER.* qua CRUD -> xóa cache tức thì!
        r_sub = create_webhook_subscription(
            admin,
            {
                "code": "SUB_CACHE_TEST",
                "name": "Cache test sub",
                "target_url": target_url,
                "events": ["AUDIT.USER.*"],
                "allow_private_net": True,
            },
            allow_loopback_for_test=True,
        )
        assert r_sub.ok and r_sub.data is not None
        sub_id = int(r_sub.data["id"])

        before_after_create = sub_select_count
        with engine.begin() as conn:
            write_audit_log(conn, "USER", 10, "UPDATE", "admin", new_data={"status": "Y"})
        # 1 SELECT duy nhất để nạp lại cache sau invalidation
        assert sub_select_count == before_after_create + 1

        # Khi cache ấm và có subscription AUDIT.USER.*, ghi audit thực thể khác (SETTING) -> 0 SAVEPOINT, 0 SELECT, đúng 1 SQL!
        executed_statements.clear()
        with engine.begin() as conn:
            write_audit_log(conn, "SETTING", 99, "UPDATE", "admin", new_data={"k": "v"})
        assert len(executed_statements) == 1, f"Kỳ vọng đúng 1 SQL (chỉ INSERT audit), thực tế: {executed_statements}"
        assert "INSERT" in executed_statements[0] and "RECON_AUDIT_LOG" in executed_statements[0]
        assert sub_select_count == before_after_create + 1

        # Gọi tiếp lần nữa cho USER -> cache hit (0 SELECT phụ) nhưng vẫn sinh Outbox
        with engine.begin() as conn:
            write_audit_log(conn, "USER", 11, "UPDATE", "admin", new_data={"status": "Y"})
        assert sub_select_count == before_after_create + 1

        with engine.connect() as conn:
            assert len(conn.execute(select(recon_webhook_outbox)).all()) == 2

        # 4. Vô hiệu hóa qua update -> cache xóa tức thì -> write_audit_log không sinh thêm Outbox
        assert update_webhook_subscription(admin, sub_id, {"is_active": False}, allow_loopback_for_test=True).ok
        with engine.begin() as conn:
            write_audit_log(conn, "USER", 12, "UPDATE", "admin", new_data={"status": "N"})
        with engine.connect() as conn:
            assert len(conn.execute(select(recon_webhook_outbox)).all()) == 2

        # 5. Bật lại rồi xóa qua delete -> cache xóa tức thì -> write_audit_log không sinh thêm Outbox
        assert update_webhook_subscription(admin, sub_id, {"is_active": True}, allow_loopback_for_test=True).ok
        assert delete_webhook_subscription(admin, sub_id).ok
        with engine.begin() as conn:
            write_audit_log(conn, "USER", 13, "UPDATE", "admin", new_data={"status": "Y"})
        with engine.connect() as conn:
            assert len(conn.execute(select(recon_webhook_outbox)).all()) == 0
    finally:
        sa_event.remove(engine, "before_cursor_execute", _count_sub_selects)


def test_long_audit_event_type_truncates_db_column_but_preserves_full_payload_and_header(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
    local_webhook_server: tuple[str, dict[str, Any]],
) -> None:
    """Finding #3: Tên sự kiện > 60 ký tự được cắt <= 60 ở cột EVENT_TYPE (Oracle VARCHAR2(60)), giữ nguyên trong PAYLOAD_JSON & header."""
    from app.core.audit import write_audit_log

    engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    target_url, srv_state = local_webhook_server

    long_entity = "RECON_VERY_LONG_ENTERPRISE_BUSINESS_ENTITY"
    long_action = "APPROVE_QUARTERLY_BATCH"
    full_event_type = f"AUDIT.{long_entity}.{long_action}"
    assert len(full_event_type) == 72  # > 60 ký tự

    r_sub = create_webhook_subscription(
        admin,
        {
            "code": "SUB_LONG_EVENT",
            "name": "Long event sub",
            "target_url": target_url,
            "events": ["AUDIT.*"],
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    assert r_sub.ok and r_sub.data is not None

    with engine.begin() as conn:
        write_audit_log(
            conn,
            long_entity,
            501,
            long_action,
            "admin",
            new_data={"approved": True},
        )

    with engine.connect() as conn:
        ob = conn.execute(select(recon_webhook_outbox)).mappings().one()
        assert len(str(ob["EVENT_TYPE"])) <= 60
        assert str(ob["EVENT_TYPE"]) == full_event_type[:60]
        assert ob["PAYLOAD_JSON"]["event_type"] == full_event_type

    srv_state["responses"].append((200, '{"ok":true}', {}))
    stats = deliver_pending_outbox(allow_loopback_for_test=True, engine=engine)
    assert stats == {"claimed": 1, "delivered": 1, "retried": 0, "dead_letter": 0}

    sent_req = srv_state["requests"][-1]
    assert sent_req["headers_ci"].get("x-reconhub-event") == full_event_type
    sent_body = json.loads(sent_req["raw_body"].decode("utf-8"))
    assert sent_body["event_type"] == full_event_type


def test_stale_cache_fk_integrity_error_retries_remaining_valid_subscriptions(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
    local_webhook_server: tuple[str, dict[str, Any]],
) -> None:
    """Finding #4: Khi 1 Subscription trong cache TTL 2s bị tiến trình khác xóa (FK IntegrityError), reload cache 1 lần và vẫn ghi Outbox cho Subscription còn lại."""
    from sqlalchemy import delete, text

    from app.core.audit import write_audit_log
    from app.db.metadata import recon_webhook_subscription

    engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    target_url, _ = local_webhook_server

    r_a = create_webhook_subscription(
        admin,
        {
            "code": "SUB_FK_A",
            "name": "Sub A",
            "target_url": target_url,
            "events": ["AUDIT.USER.*"],
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    r_b = create_webhook_subscription(
        admin,
        {
            "code": "SUB_FK_B",
            "name": "Sub B",
            "target_url": target_url,
            "events": ["AUDIT.USER.*"],
            "allow_private_net": True,
        },
        allow_loopback_for_test=True,
    )
    assert r_a.ok and r_a.data is not None
    assert r_b.ok and r_b.data is not None
    sub_a_id = int(r_a.data["id"])
    sub_b_id = int(r_b.data["id"])

    # Làm ấm cache với cả Sub A và Sub B (dùng thực thể không khớp để Outbox vẫn rỗng)
    with engine.begin() as conn:
        write_audit_log(conn, "SETTING", 1, "WARMUP", "admin")

    # Giả lập Web process xóa trực tiếp Sub A bằng SQL trong khi Worker vẫn giữ cache cũ trong TTL 2s
    with engine.begin() as conn:
        conn.execute(delete(recon_webhook_subscription).where(recon_webhook_subscription.c.ID == sub_a_id))

    # Bật PRAGMA foreign_keys=ON rồi ghi audit USER -> lần INSERT đầu dính FK IntegrityError cho Sub A,
    # tự invalidate cache + reload 1 lần và INSERT thành công cho Sub B!
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys = ON"))
        write_audit_log(
            conn,
            "USER",
            707,
            "CREATE_USER",
            "admin",
            new_data={"username": "survivor_user"},
        )

    with engine.connect() as conn:
        outbox_rows = conn.execute(select(recon_webhook_outbox)).mappings().all()
        assert len(outbox_rows) == 1
        assert int(outbox_rows[0]["SUBSCRIPTION_ID"]) == sub_b_id
        assert outbox_rows[0]["EVENT_TYPE"] == "AUDIT.USER.CREATE_USER"
        assert outbox_rows[0]["PAYLOAD_JSON"]["data"]["entity_id"] == "707"


# ---------------------------------------------------------------------------
# 6. Visual Webhook Payload Mapper Context & Partner Sample Import (Task 126)
# ---------------------------------------------------------------------------


def _collect_source_tree_keys(nodes: list[dict[str, Any]]) -> list[str]:
    keys: list[str] = []
    for node in nodes:
        keys.append(str(node["key"]))
        children = node.get("children") or []
        if isinstance(children, list) and children:
            keys.extend(_collect_source_tree_keys(children))
    return keys


def test_webhook_mapper_context_and_import_sample_rbac(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    """RBAC: chỉ người dùng có quyền menu 'integrations' (ADMIN, TEMPLATE_OWNER) mới gọi được API mapper."""
    from app.services.webhook_outbound import (
        get_webhook_mapper_context,
        import_webhook_mapper_sample,
    )

    _engine, ctxs = wh_out_env
    admin = ctxs["admin"]
    owner = ctxs["owner"]
    operator = ctxs["operator"]
    viewer = ctxs["viewer"]

    for denied_ctx in (operator, viewer):
        r_ctx = get_webhook_mapper_context(denied_ctx)
        assert not r_ctx.ok and r_ctx.code == ErrorCode.FORBIDDEN

        r_imp = import_webhook_mapper_sample(denied_ctx, sample_json_text='{"ok": true}')
        assert not r_imp.ok and r_imp.code == ErrorCode.FORBIDDEN

    for allowed_ctx in (admin, owner):
        r_ctx_ok = get_webhook_mapper_context(allowed_ctx)
        assert r_ctx_ok.ok and r_ctx_ok.data is not None

        r_imp_ok = import_webhook_mapper_sample(allowed_ctx, sample_json_text='{"ok": true}')
        assert r_imp_ok.ok and r_imp_ok.data is not None


def test_get_webhook_mapper_context_events_presets_and_syntax_error_preservation(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    """Kiểm chứng get_webhook_mapper_context cho các loại sự kiện, preset, lọc khóa nhạy cảm và giữ nguyên mẫu lỗi."""
    from app.core.audit import SENSITIVE_AUDIT_TOKENS
    from app.engine.webhook_payload import DEFAULT_CUSTOM_PAYLOAD_TEMPLATE
    from app.services.webhook_outbound import get_webhook_mapper_context

    _engine, ctxs = wh_out_env
    admin = ctxs["admin"]

    for ev_type, expected_path_hint in (
        ("REPORT_EXPORT_READY", "{{data.report_code}}"),
        ("RECON_RUN_COMPLETED", "{{data.run_id}}"),
        ("AUDIT.USER.CREATE_USER", "{{data.actor}}"),
    ):
        res = get_webhook_mapper_context(admin, sample_event_type=ev_type)
        assert res.ok and res.data is not None
        data = res.data

        assert data["sample_event_type"] == ev_type
        assert data["initial_template"] == DEFAULT_CUSTOM_PAYLOAD_TEMPLATE
        assert data["parse_error"] is None
        assert data["preview_error"] is None
        assert isinstance(data["initial_tree"], dict) and data["initial_tree"]["type"] == "object"

        # source_tree không rỗng và tuyệt đối không chứa khóa nhạy cảm hay tiền tố '_'
        src_tree = data["source_tree"]
        assert isinstance(src_tree, list) and len(src_tree) > 0
        all_keys = _collect_source_tree_keys(src_tree)
        for k in all_keys:
            assert not k.startswith("_")
            low = k.lower()
            assert not any(tok in low for tok in SENSITIVE_AUDIT_TOKENS)

        # Đúng 3 preset chuẩn sản xuất
        presets = data["presets"]
        assert isinstance(presets, list) and len(presets) == 3
        assert {p["key"] for p in presets} == {"TEAMS_ADAPTIVE_CARD", "SLACK_BLOCK_KIT", "ERP_FLAT_JSON"}

        # preview_json là JSON hợp lệ và phản ánh đúng event_type
        assert isinstance(data["preview_json"], str)
        parsed_preview = json.loads(data["preview_json"])
        assert parsed_preview["event"] == ev_type

        # variable_hints chứa biến ngữ cảnh
        assert expected_path_hint in data["variable_hints"]

    # Mẫu đang gõ dở lỗi cú pháp JSON -> ok=True, giữ NGUYÊN bản gốc (API-001, kể cả khoảng trắng đầu/cuối)
    raw_broken_template = '  {\n  "title": "{{event_type}}",\n  "broken":   \n'
    res_broken = get_webhook_mapper_context(
        admin,
        sample_event_type="REPORT_EXPORT_READY",
        payload_template=raw_broken_template,
    )
    assert res_broken.ok and res_broken.data is not None
    bdata = res_broken.data
    assert bdata["initial_template"] == raw_broken_template
    assert bdata["initial_tree"] is None
    assert isinstance(bdata["parse_error"], str) and len(bdata["parse_error"]) > 0
    assert bdata["preview_json"] is None
    assert isinstance(bdata["preview_error"], str) and len(bdata["preview_error"]) > 0
    # Các phần tĩnh (source_tree, presets, variable_hints) vẫn hoạt động bình thường
    assert len(bdata["source_tree"]) > 0
    assert len(bdata["presets"]) == 3


def test_import_webhook_mapper_sample_nested_and_validation_errors(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    """Kiểm chứng import_webhook_mapper_sample thành công cho JSON lồng sâu + mảng và báo VALIDATION_ERROR khi không hợp lệ."""
    from app.services.webhook_outbound import import_webhook_mapper_sample

    _engine, ctxs = wh_out_env
    admin = ctxs["admin"]

    partner_sample = json.dumps(
        {
            "header": {
                "system": "SAP_ERP",
                "retry": False,
                "attempt": 1,
                "note": None,
            },
            "lines": [
                {"code": "DOC_01", "amount": 12500.5, "tags": ["FIN", "AUTO"]},
                {"code": "DOC_02", "amount": 0, "tags": []},
            ],
        },
        ensure_ascii=False,
    )
    res_ok = import_webhook_mapper_sample(
        admin,
        sample_json_text=partner_sample,
        sample_event_type="REPORT_EXPORT_READY",
    )
    assert res_ok.ok and res_ok.data is not None
    assert res_ok.data["tree"]["type"] == "object"
    assert isinstance(res_ok.data["template"], str)
    preview_obj = json.loads(res_ok.data["preview_json"])
    assert preview_obj["header"]["system"] == "SAP_ERP"
    assert preview_obj["header"]["retry"] is False
    assert preview_obj["lines"][0]["amount"] == 12500.5
    assert preview_obj["lines"][0]["tags"] == ["FIN", "AUTO"]

    # 1. JSON sai cú pháp
    res_syntax = import_webhook_mapper_sample(admin, sample_json_text='{"broken": [1, 2,}')
    assert not res_syntax.ok and res_syntax.code == ErrorCode.VALIDATION_ERROR

    # 2. JSON quá sâu (> MAX_MAPPER_TREE_DEPTH = 12)
    deep_obj: dict[str, Any] = {"leaf": 1}
    for _ in range(15):
        deep_obj = {"child": deep_obj}
    res_deep = import_webhook_mapper_sample(admin, sample_json_text=json.dumps(deep_obj))
    assert not res_deep.ok and res_deep.code == ErrorCode.VALIDATION_ERROR

    # 3. Scalar root (không phải object/array)
    for scalar_json in ('"just a string"', "12345", "true", "null", "   "):
        res_scalar = import_webhook_mapper_sample(admin, sample_json_text=scalar_json)
        assert not res_scalar.ok and res_scalar.code == ErrorCode.VALIDATION_ERROR


def test_get_webhook_mapper_context_fallback_to_default_and_nan_safety(
    wh_out_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    """Finding #3 & #10: giữ mẫu rỗng khi fallback_to_default=False và luôn sinh preview_json chuẩn JSON không NaN."""
    from app.engine.webhook_payload import DEFAULT_CUSTOM_PAYLOAD_TEMPLATE
    from app.services.webhook_outbound import get_webhook_mapper_context

    _engine, ctxs = wh_out_env
    admin = ctxs["admin"]

    def _reject_constant(token: str) -> Any:
        raise AssertionError(f"Non-standard JSON constant leaked into preview_json: {token}")

    # 1. fallback_to_default=False với mẫu rỗng -> KHÔNG lặng lẽ thay bằng DEFAULT_CUSTOM_PAYLOAD_TEMPLATE
    res_empty_strict = get_webhook_mapper_context(
        admin,
        sample_event_type="INGEST_COMPLETED",
        payload_template="",
        fallback_to_default=False,
    )
    assert res_empty_strict.ok and res_empty_strict.data is not None
    edata = res_empty_strict.data
    assert edata["initial_template"] == ""
    assert edata["initial_tree"] is None
    assert isinstance(edata["parse_error"], str) and len(edata["parse_error"]) > 0
    assert edata["preview_json"] is None
    assert isinstance(edata["preview_error"], str) and len(edata["preview_error"]) > 0

    # Ngược lại, mặc định fallback_to_default=True vẫn điền DEFAULT_CUSTOM_PAYLOAD_TEMPLATE khi mẫu rỗng
    res_empty_default = get_webhook_mapper_context(
        admin,
        sample_event_type="INGEST_COMPLETED",
        payload_template="",
    )
    assert res_empty_default.ok and res_empty_default.data is not None
    assert res_empty_default.data["initial_template"] == DEFAULT_CUSTOM_PAYLOAD_TEMPLATE
    assert res_empty_default.data["parse_error"] is None
    assert res_empty_default.data["preview_error"] is None

    # 2. Fallback NaN -> xử lý thành chuỗi "NaN" chuẩn JSON, preview_json parse được với parse_constant chặn NaN
    res_nan_fb = get_webhook_mapper_context(
        admin,
        sample_event_type="INGEST_COMPLETED",
        payload_template='{"x": {{data.missing | NaN}}}',
    )
    assert res_nan_fb.ok and res_nan_fb.data is not None
    ndata = res_nan_fb.data
    assert ndata["parse_error"] is None
    assert ndata["preview_error"] is None
    assert isinstance(ndata["preview_json"], str)
    parsed_preview = json.loads(ndata["preview_json"], parse_constant=_reject_constant)
    assert parsed_preview == {"x": "NaN"}

    # 3. Hằng số NaN trực tiếp trong JSON mẫu -> báo lỗi ở cả parse_error & preview_error
    res_raw_nan = get_webhook_mapper_context(
        admin,
        sample_event_type="INGEST_COMPLETED",
        payload_template='{"x": NaN}',
    )
    assert res_raw_nan.ok and res_raw_nan.data is not None
    assert res_raw_nan.data["initial_tree"] is None
    assert isinstance(res_raw_nan.data["parse_error"], str) and "NaN" in res_raw_nan.data["parse_error"]
    assert res_raw_nan.data["preview_json"] is None
    assert isinstance(res_raw_nan.data["preview_error"], str) and "NaN" in res_raw_nan.data["preview_error"]
