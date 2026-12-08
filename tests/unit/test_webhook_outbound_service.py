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

