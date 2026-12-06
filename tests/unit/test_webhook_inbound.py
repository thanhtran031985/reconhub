"""Unit & Flask route tests cho Inbound Webhooks (Task 122: Endpoint CRUD, HMAC/Bearer HTTP route, Idempotency & Worker Inbox)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, func, select

from app.core.context import Ctx
from app.core.crypto import decrypt_secret
from app.core.time import utc_now_naive
from app.db.helpers import pk_from_insert
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_data_source,
    recon_integration_flow,
    recon_run,
    recon_run_queue,
    recon_template,
    recon_template_version,
    recon_user,
    recon_webhook_endpoint,
    recon_webhook_inbox,
)
from app.engine.webhook_sig import sign_webhook_payload
from app.schemas.errors import ErrorCode
from app.services.dataset import create_dataset, query_dataset_sample
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache
from app.services.webhook_inbound import (
    create_webhook_endpoint,
    get_webhook_endpoint,
    list_webhook_endpoints,
    list_webhook_inbox,
    process_pending_webhook_inbox,
    receive_inbound_webhook,
    replay_webhook_inbox_item,
    rotate_webhook_secret,
    update_webhook_endpoint,
)
from tests.conftest import seed_perm_basics


@pytest.fixture()
def wh_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Khởi tạo SQLite RECON_APP độc lập kèm RBAC, Dataset đích và Integration Flow mẫu."""
    db_file = tmp_path / "webhook_inbound_test.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)

    engine = create_engine(f"sqlite:///{db_file.as_posix()}", future=True)
    metadata.create_all(engine)

    # Patch get_recon_engine / get_db_engine trên các module liên quan
    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.db.engine.get_db_engine", lambda: engine)
    monkeypatch.setattr("app.services.dataset.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.webhook_inbound.get_recon_engine", lambda: engine)

    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "RECON_STORAGE_DIR", storage_dir)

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
    clear_perm_cache()

    owner_ctx = users["TEMPLATE_OWNER"]
    ds_res = create_dataset(
        owner_ctx,
        {
            "code": "WH_ORDERS",
            "name": "Đơn hàng Webhook",
            "default_write_mode": "UPSERT",
            "business_keys": ["ORDER_NO"],
            "partition_col": "TXN_DATE",
            "columns": [
                {
                    "col_name": "ORDER_NO",
                    "label": "Số đơn",
                    "data_type": "STRING",
                    "is_required": True,
                    "is_business_key": True,
                },
                {"col_name": "AMOUNT", "label": "Số tiền", "data_type": "NUMBER", "is_required": True},
                {"col_name": "TXN_DATE", "label": "Ngày GD", "data_type": "DATE", "is_required": True},
            ],
        },
    )
    assert ds_res.ok and ds_res.data is not None
    dataset_id = int(ds_res.data["id"])

    with engine.begin() as conn:
        flow_res = conn.execute(
            recon_integration_flow.insert().values(
                CODE="FLOW_WH_ORDERS",
                NAME="Luồng Webhook Đơn hàng",
                SOURCE_TYPE="WEBHOOK",
                SOURCE_CONFIG_JSON={"records_json_path": "$.items"},
                TARGET_DATASET_ID=dataset_id,
                WRITE_MODE="UPSERT",
                DEDUP_POLICY="LAST_WINS",
                RANGE_MODE="PAYLOAD_MIN_MAX",
                FIELD_MAPPING_JSON=[
                    {"source": "order.no", "target": "ORDER_NO", "norm": ["trim", "upper"]},
                    {"source": "amount", "target": "AMOUNT"},
                    {"source": "txn_date", "target": "TXN_DATE"},
                ],
                SCHEDULE_ENABLED="N",
                POST_ACTION_TYPE="NONE",
                IS_ACTIVE="Y",
                CREATED_BY=owner_ctx.username,
                CREATED_AT=now,
                UPDATED_BY=owner_ctx.username,
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        flow_id = pk_from_insert(flow_res)

    return {
        "engine": engine,
        "users": users,
        "dataset_id": dataset_id,
        "flow_id": flow_id,
        "storage_dir": storage_dir,
    }


class TestWebhookEndpointCrudAndSecurity:
    def test_rbac_secret_encryption_rotation_and_audit_redaction(self, wh_env: dict[str, Any]) -> None:
        engine = wh_env["engine"]
        owner = wh_env["users"]["TEMPLATE_OWNER"]
        admin = wh_env["users"]["ADMIN"]
        operator = wh_env["users"]["OPERATOR"]
        viewer = wh_env["users"]["VIEWER"]
        flow_id = wh_env["flow_id"]

        # OPERATOR & VIEWER không có quyền menu integrations -> FORBIDDEN
        denied_op = list_webhook_endpoints(operator)
        assert not denied_op.ok and denied_op.code == ErrorCode.FORBIDDEN
        denied_vw = create_webhook_endpoint(viewer, {"code": "WH_DENY", "name": "Deny", "flow_id": flow_id})
        assert not denied_vw.ok and denied_vw.code == ErrorCode.FORBIDDEN

        # Tạo mới bởi TEMPLATE_OWNER: trả plain_secret đúng 1 lần, DB lưu Fernet SECRET_ENC
        created = create_webhook_endpoint(
            owner,
            {
                "code": "WH_DTP_INBOUND",
                "name": "Cổng nhận DTP",
                "flow_id": flow_id,
                "auth_mode": "HMAC_SHA256",
                "max_payload_bytes": 4096,
            },
        )
        assert created.ok and created.data is not None
        ep_id = int(created.data["id"])
        plain_secret_1 = str(created.data["plain_secret"])
        assert plain_secret_1.startswith("whsec_")
        assert len(plain_secret_1) >= 24
        assert created.data["has_secret"] is True
        assert created.data["webhook_path"] == "/api/v1/webhooks/WH_DTP_INBOUND"
        assert "secret_enc" not in created.data

        # Kiểm tra DB lưu bản mã hóa Fernet chứ không phải plaintext
        with engine.connect() as conn:
            db_row = (
                conn.execute(select(recon_webhook_endpoint).where(recon_webhook_endpoint.c.ID == ep_id))
                .mappings()
                .one()
            )
            assert db_row["SECRET_ENC"] != plain_secret_1
            assert decrypt_secret(str(db_row["SECRET_ENC"])) == plain_secret_1

        # get / list / update tuyệt đối KHÔNG trả lại plain_secret hoặc secret_enc
        got = get_webhook_endpoint(owner, ep_id)
        assert got.ok and got.data is not None
        assert "plain_secret" not in got.data
        assert "secret" not in got.data
        assert "secret_enc" not in got.data
        assert got.data["has_secret"] is True

        listed = list_webhook_endpoints(admin)
        assert listed.ok and listed.data is not None and len(listed.data) == 1
        assert "plain_secret" not in listed.data[0]
        assert "secret_enc" not in listed.data[0]

        # Trùng CODE & FLOW_ID không tồn tại
        dup = create_webhook_endpoint(owner, {"code": "WH_DTP_INBOUND", "name": "Trùng", "flow_id": flow_id})
        assert not dup.ok and dup.code == ErrorCode.WEBHOOK_CODE_EXISTS

        bad_flow = create_webhook_endpoint(owner, {"code": "WH_NO_FLOW", "name": "Không flow", "flow_id": 99999})
        assert not bad_flow.ok and bad_flow.code == ErrorCode.FLOW_NOT_FOUND

        # Update có kiểm tra ROW_VERSION (STALE_DATA) và giữ nguyên secret khi không truyền secret mới
        upd = update_webhook_endpoint(
            owner, ep_id, {"name": "Cổng nhận DTP v2", "max_payload_bytes": 8192, "row_version": 1}
        )
        assert upd.ok and upd.data is not None
        assert upd.data["name"] == "Cổng nhận DTP v2"
        assert upd.data["row_version"] == 2
        assert "plain_secret" not in upd.data

        stale = update_webhook_endpoint(owner, ep_id, {"name": "Stale", "row_version": 1})
        assert not stale.ok and stale.code == ErrorCode.STALE_DATA

        # Rotate secret trả khóa mới 1 lần và thay thế khóa cũ
        rotated = rotate_webhook_secret(admin, ep_id)
        assert rotated.ok and rotated.data is not None
        plain_secret_2 = str(rotated.data["plain_secret"])
        assert plain_secret_2 != plain_secret_1
        with engine.connect() as conn:
            db_row2 = (
                conn.execute(select(recon_webhook_endpoint).where(recon_webhook_endpoint.c.ID == ep_id))
                .mappings()
                .one()
            )
            assert decrypt_secret(str(db_row2["SECRET_ENC"])) == plain_secret_2

            # RECON_AUDIT_LOG không được rò rỉ plain_secret_1, plain_secret_2 hay SECRET_ENC
            audits = (
                conn.execute(select(recon_audit_log).where(recon_audit_log.c.ENTITY == "RECON_WEBHOOK_ENDPOINT"))
                .mappings()
                .all()
            )
            assert len(audits) >= 3
            raw_audit_dump = json.dumps([dict(a) for a in audits], default=str)
            assert plain_secret_1 not in raw_audit_dump
            assert plain_secret_2 not in raw_audit_dump
            assert str(db_row2["SECRET_ENC"]) not in raw_audit_dump


class TestWebhookFlaskRouteAndWorkerProcessing:
    def test_http_post_hmac_bearer_replay_size_idempotency_and_session_isolation(
        self, wh_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import app.ui.app as app_mod

        engine = wh_env["engine"]
        monkeypatch.setattr(app_mod, "get_recon_engine", lambda: engine)
        create_app = app_mod.create_app
        owner = wh_env["users"]["TEMPLATE_OWNER"]
        flow_id = wh_env["flow_id"]
        dataset_id = wh_env["dataset_id"]

        # 1. Tạo endpoint HMAC (max_payload_bytes = 2048) và endpoint BEARER_TOKEN
        ep_hmac_res = create_webhook_endpoint(
            owner,
            {
                "code": "EP_HMAC_ORDERS",
                "name": "HMAC Orders",
                "flow_id": flow_id,
                "auth_mode": "HMAC_SHA256",
                "max_payload_bytes": 2048,
            },
        )
        assert ep_hmac_res.ok and ep_hmac_res.data is not None
        hmac_ep_id = int(ep_hmac_res.data["id"])
        hmac_secret = str(ep_hmac_res.data["plain_secret"])

        ep_bearer_res = create_webhook_endpoint(
            owner,
            {
                "code": "EP_BEARER_ORDERS",
                "name": "Bearer Orders",
                "flow_id": flow_id,
                "auth_mode": "BEARER_TOKEN",
                "max_payload_bytes": 2048,
            },
        )
        assert ep_bearer_res.ok and ep_bearer_res.data is not None
        bearer_ep_id = int(ep_bearer_res.data["id"])
        bearer_token = str(ep_bearer_res.data["plain_secret"])

        dash_app = create_app()
        dash_app.server.config["TESTING"] = True
        client = dash_app.server.test_client()

        # Đảm bảo session guard của toàn bộ trang nội bộ và non-POST / sub-path vẫn giữ nguyên 302 -> /login
        for protected_path in (
            "/datasets",
            "/integrations",
            "/sso-flow",
            "/api/v1/webhooks/EP_HMAC_ORDERS",
            "/api/v1/webhooks/EP_HMAC_ORDERS/nested",
        ):
            r_nav = client.get(protected_path)
            assert r_nav.status_code == 302
            assert "/login" in r_nav.headers["Location"]

        # Endpoint không tồn tại -> 404
        r_404 = client.post("/api/v1/webhooks/UNKNOWN_CODE", data=b"{}")
        assert r_404.status_code == 404
        assert r_404.get_json()["code"] == ErrorCode.WEBHOOK_NOT_FOUND

        # Chữ ký HMAC sai -> 401 WEBHOOK_SIGNATURE_INVALID
        now_ts = int(time.time())
        payload_1 = json.dumps(
            {
                "items": [
                    {"order": {"no": "  ord-001 "}, "amount": "150000.25", "txn_date": "2026-03-01"},
                    {"order": {"no": "ord-002"}, "amount": "200000.00", "txn_date": "2026-03-01"},
                ]
            }
        ).encode("utf-8")

        r_bad_sig = client.post(
            "/api/v1/webhooks/EP_HMAC_ORDERS",
            data=payload_1,
            headers={
                "Content-Type": "application/json",
                "X-Webhook-Signature": "sha256=" + "0" * 64,
                "X-Webhook-Timestamp": str(now_ts),
            },
        )
        assert r_bad_sig.status_code == 401
        assert r_bad_sig.get_json()["code"] == ErrorCode.WEBHOOK_SIGNATURE_INVALID

        # Replay timestamp quá ±300s -> 401
        expired_ts = now_ts - 360
        expired_sig = sign_webhook_payload(hmac_secret, expired_ts, payload_1)
        r_replay = client.post(
            "/api/v1/webhooks/EP_HMAC_ORDERS",
            data=payload_1,
            headers={
                "Content-Type": "application/json",
                "X-Webhook-Signature": expired_sig,
                "X-Webhook-Timestamp": str(expired_ts),
            },
        )
        assert r_replay.status_code == 401
        assert r_replay.get_json()["code"] == ErrorCode.WEBHOOK_SIGNATURE_INVALID

        # Payload vượt quá MAX_PAYLOAD_BYTES (2048 bytes) -> 413 WEBHOOK_PAYLOAD_TOO_LARGE
        big_body = b'{"items":[' + (b'"x",' * 900) + b'""]}'
        assert len(big_body) > 2048
        big_sig = sign_webhook_payload(hmac_secret, now_ts, big_body)
        r_413 = client.post(
            "/api/v1/webhooks/EP_HMAC_ORDERS",
            data=big_body,
            headers={
                "Content-Type": "application/json",
                "X-Webhook-Signature": big_sig,
                "X-Webhook-Timestamp": str(now_ts),
            },
        )
        assert r_413.status_code == 413
        assert r_413.get_json()["code"] == ErrorCode.WEBHOOK_PAYLOAD_TOO_LARGE

        # Valid HMAC + Idempotency-Key -> 202 Accepted + che header nhạy cảm trong DB Inbox
        valid_sig = sign_webhook_payload(hmac_secret, now_ts, payload_1)
        r_ok = client.post(
            "/api/v1/webhooks/EP_HMAC_ORDERS",
            data=payload_1,
            headers={
                "Content-Type": "application/json",
                "X-Webhook-Signature": valid_sig,
                "X-Webhook-Timestamp": str(now_ts),
                "Idempotency-Key": "evt-dtp-0001",
                "Authorization": "Bearer leaked_upstream_token",
                "Cookie": "sid=super_secret_cookie",
                "X-Api-Key": "partner_api_key_xyz",
            },
        )
        assert r_ok.status_code == 202
        body_ok = r_ok.get_json()
        assert body_ok["ok"] is True
        assert body_ok["duplicate"] is False
        first_inbox_id = int(body_ok["inbox_id"])

        # Gửi trùng cùng Idempotency-Key -> trả 200/202 với duplicate=True và KHÔNG chèn dòng thứ 2
        r_dup = client.post(
            "/api/v1/webhooks/EP_HMAC_ORDERS",
            data=payload_1,
            headers={
                "Content-Type": "application/json",
                "X-Webhook-Signature": valid_sig,
                "X-Webhook-Timestamp": str(now_ts),
                "Idempotency-Key": "evt-dtp-0001",
            },
        )
        assert r_dup.status_code in (200, 202)
        body_dup = r_dup.get_json()
        assert body_dup["duplicate"] is True
        assert int(body_dup["inbox_id"]) == first_inbox_id

        with engine.connect() as conn:
            cnt = conn.execute(
                select(func.count())
                .select_from(recon_webhook_inbox)
                .where(recon_webhook_inbox.c.ENDPOINT_ID == hmac_ep_id)
            ).scalar_one()
            assert int(cnt) == 1
            inbox_row = (
                conn.execute(select(recon_webhook_inbox).where(recon_webhook_inbox.c.ID == first_inbox_id))
                .mappings()
                .one()
            )
            assert inbox_row["STATUS"] == "PENDING"
            redacted_hdrs = inbox_row["HEADERS_REDACTED_JSON"]
            raw_hdr_dump = json.dumps(redacted_hdrs)
            assert "leaked_upstream_token" not in raw_hdr_dump
            assert "super_secret_cookie" not in raw_hdr_dump
            assert "partner_api_key_xyz" not in raw_hdr_dump
            assert valid_sig not in raw_hdr_dump

        # Valid BEARER_TOKEN endpoint cập nhật lại ORD-001 (kiểm chứng UPSERT của Flow!) và thêm ORD-003
        payload_2 = json.dumps(
            {
                "items": [
                    {"order": {"no": "ORD-001"}, "amount": "175000.75", "txn_date": "2026-03-01"},
                    {"order": {"no": "ORD-003"}, "amount": "99000.00", "txn_date": "2026-03-02"},
                ]
            }
        ).encode("utf-8")

        r_bad_bearer = client.post(
            "/api/v1/webhooks/EP_BEARER_ORDERS",
            data=payload_2,
            headers={"Authorization": "Bearer wrong_token"},
        )
        assert r_bad_bearer.status_code == 401
        assert r_bad_bearer.get_json()["code"] == ErrorCode.WEBHOOK_SIGNATURE_INVALID

        r_ok_bearer = client.post(
            "/api/v1/webhooks/EP_BEARER_ORDERS",
            data=payload_2,
            headers={"Authorization": f"Bearer {bearer_token}", "X-Event-Id": "evt-bearer-01"},
        )
        assert r_ok_bearer.status_code == 202

        # Deactivate endpoint -> trả 404
        update_webhook_endpoint(owner, bearer_ep_id, {"is_active": False})
        r_inactive = client.post(
            "/api/v1/webhooks/EP_BEARER_ORDERS",
            data=payload_2,
            headers={"Authorization": f"Bearer {bearer_token}"},
        )
        assert r_inactive.status_code == 404

        # 2. Worker xử lý nền hàng đợi Inbox -> áp FIELD_MAPPING + WRITE_MODE='UPSERT' vào RECON_DS_WH_ORDERS
        processed_cnt = process_pending_webhook_inbox(limit=20, engine=engine)
        assert processed_cnt == 2

        sample = query_dataset_sample(owner, dataset_id, limit=20)
        assert sample.ok and sample.data is not None
        assert sample.data["total_rows"] == 3
        by_order = {r["ORDER_NO"]: r for r in sample.data["rows"]}
        assert set(by_order) == {"ORD-001", "ORD-002", "ORD-003"}
        # ORD-001 đã được UPSERT từ 150000.25 lên 175000.75 (không bị nhân đôi dòng!)
        assert by_order["ORD-001"]["AMOUNT"].startswith("175000.75")

        inbox_list = list_webhook_inbox(owner, endpoint_id=hmac_ep_id)
        assert inbox_list.ok and inbox_list.data is not None
        assert inbox_list.data[0]["status"] == "PROCESSED"
        assert inbox_list.data[0]["batch_id"] is not None

    def test_worker_failed_payload_replay_and_post_action_trigger_run(
        self, wh_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import app.ui.app as app_mod

        engine = wh_env["engine"]
        monkeypatch.setattr(app_mod, "get_recon_engine", lambda: engine)
        create_app = app_mod.create_app
        owner = wh_env["users"]["TEMPLATE_OWNER"]
        dataset_id = wh_env["dataset_id"]
        now = utc_now_naive()

        # Tạo Data Source + Template ACTIVE để kiểm chứng POST_ACTION_TYPE = TRIGGER_TEMPLATE_RUN
        with engine.begin() as conn:
            ds_ext_res = conn.execute(
                recon_data_source.insert().values(
                    NAME="EXT_ORACLE_MOCK",
                    ENV="DEV",
                    PURPOSE="SOURCE",
                    DB_TYPE="SQLITE",
                    FILE_PATH=":memory:",
                    IS_ACTIVE="Y",
                    IS_CURRENT_METADATA="N",
                    CREATED_BY=owner.username,
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
            ext_ds_id = pk_from_insert(ds_ext_res)

            tpl_res = conn.execute(
                recon_template.insert().values(
                    CODE="TPL_WH_AUTO",
                    NAME="Template Auto Webhook",
                    OWNER=owner.username,
                    STATUS="ACTIVE",
                    CURRENT_VERSION=1,
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            tpl_id = pk_from_insert(tpl_res)

            tpl_cfg = {
                "schema_version": 1,
                "file": {"sheet": "Sheet1", "header_row": 1, "data_start_row": 2},
                "fields": [
                    {
                        "name": "ORDER_NO",
                        "label": "Số đơn",
                        "type": "text",
                        "excel": "ORDER_NO",
                        "db": "ORDER_NO",
                        "required": True,
                    },
                    {
                        "name": "AMOUNT",
                        "label": "Số tiền",
                        "type": "number",
                        "excel": "AMOUNT",
                        "db": "AMOUNT",
                        "required": True,
                    },
                    {
                        "name": "TXN_DATE",
                        "label": "Ngày GD",
                        "type": "date",
                        "excel": "TXN_DATE",
                        "db": "TXN_DATE",
                        "required": True,
                    },
                ],
                "db_source": {
                    "kind": "table",
                    "table": "EXT_ORDERS",
                    "filters": [
                        {"param": "p_from", "column": "TXN_DATE", "op": ">="},
                        {"param": "p_to", "column": "TXN_DATE", "op": "<="},
                    ],
                    "params": [
                        {"name": "p_from", "type": "datetime", "source": "user", "label": "Từ ngày", "required": True},
                        {"name": "p_to", "type": "datetime", "source": "user", "label": "Đến ngày", "required": True},
                    ],
                },
                "time_filter": {
                    "excel_field": "TXN_DATE",
                    "db_column": "TXN_DATE",
                    "granularity": "date",
                    "max_range_days": 93,
                },
                "profiles": [
                    {
                        "code": "DEFAULT",
                        "name": "Mặc định",
                        "is_default": True,
                        "aggregate": True,
                        "group_by": ["ORDER_NO"],
                        "main_measure": "SUM_AMT",
                        "measures": [
                            {
                                "name": "SUM_AMT",
                                "label": "Tổng tiền",
                                "field": "AMOUNT",
                                "agg": "sum",
                                "compare": "abs_tol",
                                "tolerance": 0,
                            }
                        ],
                    }
                ],
            }
            conn.execute(
                recon_template_version.insert().values(
                    TEMPLATE_ID=tpl_id,
                    VERSION=1,
                    STATUS="ACTIVE",
                    DATA_SOURCE_ID=ext_ds_id,
                    CONFIG_JSON=tpl_cfg,
                    CREATED_BY=owner.username,
                    CREATED_AT=now,
                )
            )

            flow_res = conn.execute(
                recon_integration_flow.insert().values(
                    CODE="FLOW_WH_AUTO_RUN",
                    NAME="Webhook kèm Auto Run",
                    SOURCE_TYPE="WEBHOOK",
                    SOURCE_CONFIG_JSON={"records_json_path": "$"},
                    TARGET_DATASET_ID=dataset_id,
                    WRITE_MODE="APPEND",
                    DEDUP_POLICY="LAST_WINS",
                    RANGE_MODE="PAYLOAD_MIN_MAX",
                    FIELD_MAPPING_JSON={
                        "ORDER_NO": "order_no",
                        "AMOUNT": "amount",
                        "TXN_DATE": "txn_date",
                    },
                    SCHEDULE_ENABLED="N",
                    POST_ACTION_TYPE="TRIGGER_TEMPLATE_RUN",
                    POST_ACTION_CONFIG_JSON={
                        "template_id": tpl_id,
                        "data_source_id": ext_ds_id,
                        "range_source": "PAYLOAD_MIN_MAX",
                    },
                    IS_ACTIVE="Y",
                    CREATED_BY=owner.username,
                    CREATED_AT=now,
                    UPDATED_BY=owner.username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            auto_flow_id = pk_from_insert(flow_res)

        ep_res = create_webhook_endpoint(
            owner,
            {
                "code": "EP_AUTO_RUN",
                "name": "Auto Run Endpoint",
                "flow_id": auto_flow_id,
                "signature_header": "X-Partner-Hmac",
                "timestamp_header": "X-Partner-Ts",
            },
        )
        assert ep_res.ok and ep_res.data is not None
        secret = str(ep_res.data["plain_secret"])

        dash_app = create_app()
        dash_app.server.config["TESTING"] = True
        client = dash_app.server.test_client()
        ts = int(time.time())

        # Gửi 1 bản tin JSON hỏng + 2 bản tin hợp lệ liên tiếp cùng ngày (kiểm chứng chống nhân bản run QUEUED khi burst!)
        bad_raw = b"{invalid_json_payload"
        r_bad = client.post(
            "/api/v1/webhooks/EP_AUTO_RUN",
            data=bad_raw,
            headers={
                "X-Partner-Hmac": sign_webhook_payload(secret, ts, bad_raw),
                "X-Partner-Ts": str(ts),
            },
        )
        assert r_bad.status_code == 202
        bad_inbox_id = int(r_bad.get_json()["inbox_id"])

        good_raw = json.dumps({"order_no": "ORD-AUTO-1", "amount": "50000", "txn_date": "2026-03-05"}).encode("utf-8")
        good_sig = sign_webhook_payload(secret, ts, good_raw)
        r_good = client.post(
            "/api/v1/webhooks/EP_AUTO_RUN",
            data=good_raw,
            headers={
                "X-Partner-Hmac": good_sig,
                "X-Partner-Ts": str(ts),
            },
        )
        assert r_good.status_code == 202
        good_inbox_id = int(r_good.get_json()["inbox_id"])

        good_raw_2 = json.dumps({"order_no": "ORD-AUTO-2", "amount": "75000", "txn_date": "2026-03-05"}).encode("utf-8")
        r_good_2 = client.post(
            "/api/v1/webhooks/EP_AUTO_RUN",
            data=good_raw_2,
            headers={
                "X-Partner-Hmac": sign_webhook_payload(secret, ts, good_raw_2),
                "X-Partner-Ts": str(ts),
            },
        )
        assert r_good_2.status_code == 202

        handled = process_pending_webhook_inbox(limit=10, engine=engine)
        assert handled == 3

        # Kiểm tra bản tin hỏng chuyển sang FAILED, bản tin hợp lệ sang PROCESSED + che X-Partner-Hmac + chỉ tạo 1 RECON_RUN QUEUED
        with engine.connect() as conn:
            bad_row = (
                conn.execute(select(recon_webhook_inbox).where(recon_webhook_inbox.c.ID == bad_inbox_id))
                .mappings()
                .one()
            )
            assert bad_row["STATUS"] == "FAILED"
            assert bad_row["ERROR_MESSAGE"]

            good_row = (
                conn.execute(select(recon_webhook_inbox).where(recon_webhook_inbox.c.ID == good_inbox_id))
                .mappings()
                .one()
            )
            assert good_row["STATUS"] == "PROCESSED"
            assert good_row["BATCH_ID"] is not None
            assert good_sig not in json.dumps(good_row["HEADERS_REDACTED_JSON"])

            queued_runs = (
                conn.execute(
                    select(recon_run, recon_run_queue.c.STATUS.label("Q_STATUS")).join(
                        recon_run_queue, recon_run_queue.c.RUN_ID == recon_run.c.ID
                    )
                )
                .mappings()
                .all()
            )
            assert len(queued_runs) == 1
            assert queued_runs[0]["TEMPLATE_ID"] == tpl_id
            assert queued_runs[0]["STATUS"] == "QUEUED"
            assert queued_runs[0]["Q_STATUS"] == "READY"

        # Không cho replay bản ghi đã PROCESSED; cho phép replay bản ghi FAILED -> PENDING + ghi RECON_AUDIT_LOG
        reject_replay = replay_webhook_inbox_item(owner, good_inbox_id)
        assert not reject_replay.ok and reject_replay.code == ErrorCode.VALIDATION_ERROR

        ok_replay = replay_webhook_inbox_item(owner, bad_inbox_id)
        assert ok_replay.ok and ok_replay.data is not None
        assert ok_replay.data["status"] == "PENDING"
        assert ok_replay.data["retry_count"] == 1

        with engine.connect() as conn:
            replay_audits = (
                conn.execute(
                    select(recon_audit_log).where(
                        recon_audit_log.c.ENTITY == "RECON_WEBHOOK_INBOX",
                        recon_audit_log.c.ENTITY_ID == str(bad_inbox_id),
                        recon_audit_log.c.ACTION == "REPLAY",
                    )
                )
                .mappings()
                .all()
            )
            assert len(replay_audits) == 1

    def test_large_payload_atomic_spill_and_worker_readback(self, wh_env: dict[str, Any]) -> None:
        engine = wh_env["engine"]
        owner = wh_env["users"]["TEMPLATE_OWNER"]
        flow_id = wh_env["flow_id"]
        dataset_id = wh_env["dataset_id"]
        storage_dir: Path = wh_env["storage_dir"]

        ep_res = create_webhook_endpoint(
            owner,
            {
                "code": "EP_LARGE_SPILL",
                "name": "Large Spill Endpoint",
                "flow_id": flow_id,
                "max_payload_bytes": 2 * 1024 * 1024,
            },
        )
        assert ep_res.ok and ep_res.data is not None
        secret = str(ep_res.data["plain_secret"])

        # Sinh payload > 256 KB (~320 KB) để kích hoạt cơ chế atomic spill (tmp + os.replace)
        items = [
            {
                "order": {"no": f"SPILL-{i:05d}"},
                "amount": f"{1000 + i}.50",
                "txn_date": "2026-03-10",
                "padding": "X" * 90,
            }
            for i in range(2200)
        ]
        large_raw = json.dumps({"items": items}).encode("utf-8")
        assert len(large_raw) > 256 * 1024

        ts = int(time.time())
        sig = sign_webhook_payload(secret, ts, large_raw)
        hdrs = {
            "Content-Type": "application/json",
            "X-Webhook-Signature": sig,
            "X-Webhook-Timestamp": str(ts),
        }

        # Gửi 2 bản tin cùng nội dung lớn (không Idempotency-Key) để kiểm chứng ghi đè nguyên tử os.replace
        st1, b1 = receive_inbound_webhook("EP_LARGE_SPILL", large_raw, hdrs, engine=engine)
        st2, b2 = receive_inbound_webhook("EP_LARGE_SPILL", large_raw, hdrs, engine=engine)
        assert st1 == 202 and st2 == 202
        inbox_id_1 = int(b1["inbox_id"])

        wh_dir = storage_dir / "webhooks"
        assert wh_dir.is_dir()
        # Không còn sót file tạm .tmp_* trong thư mục webhooks
        assert list(wh_dir.glob(".tmp_*")) == []
        spilled_files = list(wh_dir.glob("*.json"))
        assert len(spilled_files) == 1
        assert spilled_files[0].read_bytes() == large_raw

        with engine.connect() as conn:
            inbox_row = (
                conn.execute(select(recon_webhook_inbox).where(recon_webhook_inbox.c.ID == inbox_id_1)).mappings().one()
            )
            assert inbox_row["PAYLOAD_TEXT"] is None
            assert inbox_row["STORAGE_PATH"] == str(spilled_files[0])

        handled = process_pending_webhook_inbox(limit=10, engine=engine)
        assert handled == 2

        sample = query_dataset_sample(owner, dataset_id, limit=5)
        assert sample.ok and sample.data is not None
        assert sample.data["total_rows"] == 2200
