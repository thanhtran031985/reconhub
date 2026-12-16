"""Integration tests for Task 1015: End-to-End Order-to-Cash Inbound Data API Flow.

Kiểm chứng toàn bộ động cơ Inbound Data API bằng cấu hình 100% (không code nghiệp vụ riêng):
- 4 endpoint O2C: O2C_ORDER (+ O2C_ORDER_LINE Cha–Con) -> O2C_SHIPMENT -> O2C_INVOICE (ASYNC) -> O2C_PAYMENT (HTTP Method CRUD)
- 4 cơ chế xác thực: OAUTH2_CLIENT_CREDENTIALS (RFC 6749 JWT + thu hồi khi xoay khóa), HMAC_SHA256, API_KEY, BEARER_TOKEN
- Validate động: Field, Lookup, Conditional, Cross-field Date, Decimal sum(lines), Referential exists_in (kể cả exclude_deleted)
- Action-driven DML, Soft/Hard Delete, Out-of-order EVENT_VERSION, Idempotency, Async Worker + Outbound Event, Replay, Dry-run, Purge
- Bảo mật: RBAC, SEC-001 khóa sửa/xóa khi IS_ACTIVE='Y', streaming guard 413, tràn file > 256 KB
"""

from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.core.auth import hash_password
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.metadata import (
    recon_audit_log,
    recon_inbound_api_log,
    recon_lookup_code,
    recon_lookup_type,
    recon_role,
    recon_user,
    recon_user_role,
    recon_webhook_outbox,
    recon_webhook_subscription,
)
from app.engine.webhook_sig import sign_webhook_payload
from app.schemas.dataset import DatasetColSpec, DatasetCreateDTO
from app.schemas.errors import ErrorCode
from app.schemas.inbound_api import (
    ActionModeConfig,
    AuthType,
    ConditionalRule,
    CrossFieldRule,
    DeletePolicy,
    ExecutionMode,
    FieldDataType,
    FieldValidationRule,
    InboundApiCreate,
    InboundApiTargetIn,
    InboundApiUpdate,
    LookupRule,
    PayloadValidationConfig,
    PostActionConfig,
    ReferentialCheckRule,
    WriteAction,
)
from app.services.dataset import create_dataset
from app.services.inbound_api import (
    create_inbound_api,
    delete_inbound_api,
    dry_run_inbound_api,
    list_inbound_apis,
    list_inbound_logs,
    purge_inbound_logs,
    replay_inbound_log,
    rotate_inbound_api_secret,
    toggle_inbound_api_active,
    update_inbound_api,
)
from relay_api.main import create_relay_app
from worker.relay_runner import RelayWorker


def _alembic_cfg(db_path: Path) -> Config:
    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def _seed_users_and_lookups(eng: sa.Engine) -> tuple[Ctx, Ctx]:
    now = utc_now_naive()
    with eng.begin() as conn:
        # Roles
        role_ids: dict[str, int] = {}
        for rcode, rname in (("ADMIN", "Admin"), ("VIEWER", "Viewer")):
            existing = conn.execute(select_id := sa.select(recon_role.c.ID).where(recon_role.c.CODE == rcode)).scalar_one_or_none()
            if existing is None:
                res = conn.execute(
                    recon_role.insert().values(
                        CODE=rcode,
                        NAME=rname,
                        IS_SYSTEM="Y",
                        IS_ACTIVE="Y",
                        CREATED_AT=now,
                    )
                )
                role_ids[rcode] = int(res.inserted_primary_key[0])
            else:
                role_ids[rcode] = int(existing)
            _ = select_id

        # Users
        def _ensure_user(uname: str, role_code: str) -> Ctx:
            u = conn.execute(sa.select(recon_user.c.ID).where(recon_user.c.USERNAME == uname)).scalar_one_or_none()
            if u is None:
                ures = conn.execute(
                    recon_user.insert().values(
                        USERNAME=uname,
                        FULL_NAME=uname.title(),
                        PASSWORD_HASH=hash_password("Pass1234!"),
                        IS_ACTIVE="Y",
                        CREATED_BY="system",
                        CREATED_AT=now,
                        UPDATED_AT=now,
                    )
                )
                uid = int(ures.inserted_primary_key[0])
            else:
                uid = int(u)
            ur = conn.execute(
                sa.select(recon_user_role.c.USER_ID).where(
                    recon_user_role.c.USER_ID == uid,
                    recon_user_role.c.ROLE_ID == role_ids[role_code],
                )
            ).scalar_one_or_none()
            if ur is None:
                conn.execute(
                    recon_user_role.insert().values(
                        USER_ID=uid,
                        ROLE_ID=role_ids[role_code],
                        CREATED_AT=now,
                    )
                )
            return Ctx(user_id=uid, username=uname, full_name=uname.title(), roles=[role_code])

        admin_ctx = _ensure_user("o2c_admin", "ADMIN")
        viewer_ctx = _ensure_user("o2c_viewer", "VIEWER")

        # Lookups for O2C
        for ltype, tname, codes in (
            ("CURRENCY_CODE", "Tiền tệ", [("VND", "Việt Nam Đồng"), ("USD", "Đô la Mỹ")]),
            (
                "ORDER_STATUS",
                "Trạng thái đơn hàng",
                [("NEW", "Mới"), ("CONFIRMED", "Đã xác nhận"), ("CANCELLED", "Đã hủy")],
            ),
        ):
            if (
                conn.execute(
                    sa.select(recon_lookup_type.c.LOOKUP_TYPE).where(recon_lookup_type.c.LOOKUP_TYPE == ltype)
                ).scalar_one_or_none()
                is None
            ):
                conn.execute(
                    recon_lookup_type.insert().values(
                        LOOKUP_TYPE=ltype,
                        TYPE_NAME=tname,
                        IS_SYSTEM="N",
                        IS_ACTIVE="Y",
                    )
                )
            for idx, (code, meaning) in enumerate(codes, start=1):
                if (
                    conn.execute(
                        sa.select(recon_lookup_code.c.LOOKUP_CODE).where(
                            recon_lookup_code.c.LOOKUP_TYPE == ltype,
                            recon_lookup_code.c.LOOKUP_CODE == code,
                        )
                    ).scalar_one_or_none()
                    is None
                ):
                    conn.execute(
                        recon_lookup_code.insert().values(
                            LOOKUP_TYPE=ltype,
                            LOOKUP_CODE=code,
                            MEANING=meaning,
                            DISPLAY_ORDER=idx,
                            IS_DEFAULT="N",
                            IS_SYSTEM="N",
                            IS_ACTIVE="Y",
                        )
                    )

        # Outbound webhook subscription to capture INBOUND_API_APPLIED events
        conn.execute(
            recon_webhook_subscription.insert().values(
                CODE="O2C_EVENT_BUS",
                NAME="ERP O2C Event Bus",
                TARGET_URL="https://erp.example.com/events",
                EVENTS_JSON=["INBOUND_API_APPLIED", "INBOUND_API_FAILED"],
                IS_ACTIVE="Y",
                CREATED_BY="o2c_admin",
                CREATED_AT=now,
                UPDATED_BY="o2c_admin",
                UPDATED_AT=now,
            )
        )

    return admin_ctx, viewer_ctx


def _create_o2c_datasets(eng: sa.Engine, admin_ctx: Ctx) -> dict[str, int]:
    specs: list[tuple[str, str, list[DatasetColSpec]]] = [
        (
            "O2C_ORDER",
            "Đơn hàng O2C",
            [
                DatasetColSpec(col_name="ORDER_NO", label="Số đơn", data_type="STRING", is_required=True, is_business_key=True),
                DatasetColSpec(col_name="CUSTOMER_CODE", label="Mã KH", data_type="STRING"),
                DatasetColSpec(col_name="ORDER_DATE", label="Ngày đơn", data_type="DATE"),
                DatasetColSpec(col_name="DUE_DATE", label="Ngày hạn", data_type="DATE"),
                DatasetColSpec(col_name="CURRENCY", label="Tiền tệ", data_type="STRING"),
                DatasetColSpec(col_name="STATUS", label="Trạng thái", data_type="STRING"),
                DatasetColSpec(col_name="TOTAL_AMOUNT", label="Tổng tiền", data_type="NUMBER", precision=18, scale=2),
                DatasetColSpec(col_name="CANCEL_REASON", label="Lý do hủy", data_type="STRING"),
            ],
        ),
        (
            "O2C_ORDER_LINE",
            "Chi tiết dòng đơn hàng O2C",
            [
                DatasetColSpec(col_name="ORDER_NO", label="Số đơn", data_type="STRING", is_required=True, is_business_key=True),
                DatasetColSpec(col_name="LINE_NO", label="Số dòng", data_type="NUMBER", is_required=True, is_business_key=True),
                DatasetColSpec(col_name="SKU", label="Mã hàng", data_type="STRING"),
                DatasetColSpec(col_name="QTY", label="Số lượng", data_type="NUMBER", precision=18, scale=2),
                DatasetColSpec(col_name="UNIT_PRICE", label="Đơn giá", data_type="NUMBER", precision=18, scale=2),
            ],
        ),
        (
            "O2C_SHIPMENT",
            "Phiếu giao hàng O2C",
            [
                DatasetColSpec(col_name="SHIPMENT_NO", label="Số phiếu giao", data_type="STRING", is_required=True, is_business_key=True),
                DatasetColSpec(col_name="ORDER_NO", label="Số đơn", data_type="STRING", is_required=True),
                DatasetColSpec(col_name="SHIP_DATE", label="Ngày giao", data_type="DATE"),
            ],
        ),
        (
            "O2C_INVOICE",
            "Hóa đơn O2C",
            [
                DatasetColSpec(col_name="INVOICE_NO", label="Số hóa đơn", data_type="STRING", is_required=True, is_business_key=True),
                DatasetColSpec(col_name="ORDER_NO", label="Số đơn", data_type="STRING", is_required=True),
                DatasetColSpec(col_name="INVOICE_AMOUNT", label="Tiền hóa đơn", data_type="NUMBER", precision=18, scale=2),
            ],
        ),
        (
            "O2C_PAYMENT",
            "Thanh toán O2C",
            [
                DatasetColSpec(col_name="PAYMENT_NO", label="Số chứng từ", data_type="STRING", is_required=True, is_business_key=True),
                DatasetColSpec(col_name="INVOICE_NO", label="Số hóa đơn", data_type="STRING", is_required=True),
                DatasetColSpec(col_name="PAID_AMOUNT", label="Số tiền thanh toán", data_type="NUMBER", precision=18, scale=2),
            ],
        ),
    ]
    out: dict[str, int] = {}
    for code, name, cols in specs:
        res = create_dataset(
            admin_ctx,
            DatasetCreateDTO(code=code, name=name, default_write_mode="UPSERT", columns=cols),
        )
        assert res.ok and res.data is not None, res.message
        out[code] = int(res.data["id"])
    return out


@pytest.fixture()
def o2c_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "o2c_inbound.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_DB_URL", f"sqlite:///{db_path.as_posix()}")

    from app.core.config import get_settings
    from app.db.engine import dispose_db_engines, get_db_engine

    get_settings.cache_clear()
    dispose_db_engines()

    command.upgrade(_alembic_cfg(db_path), "head")
    eng = get_db_engine()
    admin_ctx, viewer_ctx = _seed_users_and_lookups(eng)
    ds_ids = _create_o2c_datasets(eng, admin_ctx)
    app = create_relay_app(engine=eng, enable_mock_b=False)
    client = TestClient(app)

    try:
        yield {
            "engine": eng,
            "admin_ctx": admin_ctx,
            "viewer_ctx": viewer_ctx,
            "ds_ids": ds_ids,
            "client": client,
            "storage_dir": storage_dir,
        }
    finally:
        client.close()
        dispose_db_engines()
        get_settings.cache_clear()


def test_o2c_full_flow_oauth2_hmac_apikey_bearer_sync_async_replay_and_security(
    o2c_env: dict[str, Any],
) -> None:
    eng: sa.Engine = o2c_env["engine"]
    admin_ctx: Ctx = o2c_env["admin_ctx"]
    viewer_ctx: Ctx = o2c_env["viewer_ctx"]
    ds_ids: dict[str, int] = o2c_env["ds_ids"]
    client: TestClient = o2c_env["client"]

    # ------------------------------------------------------------------
    # 0. RBAC guard: Viewer không được tạo Inbound API
    # ------------------------------------------------------------------
    denied = create_inbound_api(
        viewer_ctx,
        InboundApiCreate(code="VIEWER_DENIED", name="No Perm"),
        engine=eng,
    )
    assert not denied.ok and denied.code == ErrorCode.FORBIDDEN

    # ------------------------------------------------------------------
    # 1. Cấu hình API 1: O2C_ORDER_API (OAUTH2_CLIENT_CREDENTIALS + SYNC + Cha–Con)
    # ------------------------------------------------------------------
    order_rules = PayloadValidationConfig(
        records_path="$",
        fields=[
            FieldValidationRule(field="order_no", required=True, data_type=FieldDataType.STRING, min_length=3),
            FieldValidationRule(
                field="currency",
                required=True,
                lookup=LookupRule(lookup_type="CURRENCY_CODE"),
            ),
            FieldValidationRule(
                field="status",
                required=True,
                lookup=LookupRule(lookup_type="ORDER_STATUS"),
            ),
            FieldValidationRule(
                field="qty",
                records_path="$.lines[*]",
                required=True,
                data_type=FieldDataType.DECIMAL,
                min_value=1,
            ),
        ],
        conditional=[
            ConditionalRule(
                name="cancel_needs_reason",
                when={"field": "status", "op": "eq", "value": "CANCELLED"},
                then_required=["cancel_reason"],
            )
        ],
        cross_field=[
            CrossFieldRule(
                name="due_gte_order",
                left="due_date",
                op="gte",
                right="order_date",
                compare_as="DATE",
                message="Ngày hạn phải >= ngày đơn hàng",
            ),
            CrossFieldRule(
                name="order_total_matches_lines",
                left="total_amount",
                op="eq",
                right="sum(lines.qty * lines.unit_price)",
                compare_as="DECIMAL",
                message="Tổng tiền đơn hàng không khớp tổng dòng chi tiết",
            ),
        ],
    )

    order_api_res = create_inbound_api(
        admin_ctx,
        InboundApiCreate(
            code="O2C_ORDER_API",
            name="Order-to-Cash Order & Lines API",
            execution_mode=ExecutionMode.SYNC,
            auth_type=AuthType.OAUTH2_CLIENT_CREDENTIALS,
            oauth_client_id="erp_o2c_client",
            oauth_token_ttl_sec=1800,
            oauth_scope="o2c:write",
            delete_policy=DeletePolicy.SOFT_DELETE,
            event_version_col="event_version",
            action_mode_config=ActionModeConfig(mode="PAYLOAD_FIELD", action_field="action"),
            validation_rules=order_rules,
            post_action_config=PostActionConfig(emit_outbound_event=True, event_type="INBOUND_API_APPLIED"),
            targets=[
                InboundApiTargetIn(
                    step_order=1,
                    target_name="Order Header",
                    target_dataset_id=ds_ids["O2C_ORDER"],
                    records_path="$",
                    write_action_default=WriteAction.ACTION_DRIVEN,
                    business_key_cols=["ORDER_NO"],
                    field_mapping={
                        "ORDER_NO": "order_no",
                        "CUSTOMER_CODE": "customer_code",
                        "ORDER_DATE": "order_date",
                        "DUE_DATE": "due_date",
                        "CURRENCY": "currency",
                        "STATUS": "status",
                        "TOTAL_AMOUNT": "total_amount",
                        "CANCEL_REASON": "cancel_reason",
                    },
                ),
                InboundApiTargetIn(
                    step_order=2,
                    target_name="Order Lines",
                    target_dataset_id=ds_ids["O2C_ORDER_LINE"],
                    records_path="$.lines[*]",
                    parent_key_inherit={"ORDER_NO": "order_no"},
                    write_action_default=WriteAction.REPLACE_BY_PARENT_KEY,
                    parent_key_cols=["ORDER_NO"],
                    field_mapping={
                        "LINE_NO": "line_no",
                        "SKU": "sku",
                        "QTY": "qty",
                        "UNIT_PRICE": "unit_price",
                    },
                ),
            ],
        ),
        engine=eng,
    )
    assert order_api_res.ok and order_api_res.data is not None, order_api_res.message
    order_api_id = int(order_api_res.data["id"])
    order_client_secret = str(order_api_res.data["plain_secret"])

    # Kích hoạt API -> kiểm tra SEC-001 khóa sửa & xóa khi IS_ACTIVE='Y'
    act_res = toggle_inbound_api_active(admin_ctx, order_api_id, True, expected_row_version=1, engine=eng)
    assert act_res.ok and act_res.data is not None and act_res.data["is_active"] is True

    upd_locked = update_inbound_api(admin_ctx, order_api_id, InboundApiUpdate(name="Illegal Edit"), engine=eng)
    assert not upd_locked.ok and upd_locked.code == ErrorCode.INGEST_API_ACTIVE_LOCKED

    del_locked = delete_inbound_api(admin_ctx, order_api_id, engine=eng)
    assert not del_locked.ok and del_locked.code == ErrorCode.INGEST_API_ACTIVE_LOCKED

    # Xin token OAuth2 Client Credentials qua form-urlencoded (RFC 6749)
    bad_tok = client.post(
        "/api/v1/ingest/oauth/token",
        data={
            "grant_type": "client_credentials",
            "client_id": "erp_o2c_client",
            "client_secret": "wrong_secret",
        },
    )
    assert bad_tok.status_code == 401

    bad_scope = client.post(
        "/api/v1/ingest/oauth/token",
        data={
            "grant_type": "client_credentials",
            "client_id": "erp_o2c_client",
            "client_secret": order_client_secret,
            "scope": "admin:all",
        },
    )
    assert bad_scope.status_code == 400

    tok_resp = client.post(
        "/api/v1/ingest/oauth/token",
        data={
            "grant_type": "client_credentials",
            "client_id": "erp_o2c_client",
            "client_secret": order_client_secret,
            "scope": "o2c:write",
        },
    )
    assert tok_resp.status_code == 200, tok_resp.text
    assert tok_resp.headers.get("cache-control") == "no-store"
    tok_data = tok_resp.json()
    access_token = tok_data["access_token"]
    assert tok_data["token_type"] == "Bearer"
    assert tok_data["expires_in"] == 1800

    # Gửi Order + 2 Lines hợp lệ (Decimal 100.10*2 + 50.25*1 = 250.45)
    order_payload = {
        "action": "UPSERT",
        "event_version": 10,
        "order_no": "SO-2026-001",
        "customer_code": "CUS-01",
        "order_date": "2026-12-10",
        "due_date": "2026-12-20",
        "currency": "VND",
        "status": "CONFIRMED",
        "total_amount": "250.45",
        "lines": [
            {"line_no": 1, "sku": "ITEM-A", "qty": 2, "unit_price": "100.10"},
            {"line_no": 2, "sku": "ITEM-B", "qty": 1, "unit_price": "50.25"},
        ],
    }

    # Dry-run trước -> dự báo 1 header + 2 lines insert, KHÔNG ghi vào DB
    dr = dry_run_inbound_api(admin_ctx, order_api_id, order_payload, engine=eng)
    assert dr.ok and dr.data is not None
    assert dr.data["valid"] is True
    assert dr.data["total_would_insert"] == 3
    with eng.connect() as conn:
        assert conn.execute(sa.text('SELECT COUNT(*) FROM "RECON_DS_O2C_ORDER"')).scalar_one() == 0

    r_ok = client.post(
        "/api/v1/ingest/O2C_ORDER_API",
        json=order_payload,
        headers={"Authorization": f"Bearer {access_token}", "Idempotency-Key": "ord-001-v10"},
    )
    assert r_ok.status_code == 200, r_ok.text
    body_ok = r_ok.json()
    assert body_ok["ok"] is True
    assert body_ok["inserted"] == 3  # 1 order + 2 lines
    assert body_ok["batch_id"] is not None

    with eng.connect() as conn:
        assert conn.execute(sa.text('SELECT COUNT(*) FROM "RECON_DS_O2C_ORDER"')).scalar_one() == 1
        assert conn.execute(sa.text('SELECT COUNT(*) FROM "RECON_DS_O2C_ORDER_LINE"')).scalar_one() == 2

    # Idempotency: gửi lại đúng Idempotency-Key -> duplicate=True, không chèn thêm
    r_dup = client.post(
        "/api/v1/ingest/O2C_ORDER_API",
        json=order_payload,
        headers={"Authorization": f"Bearer {access_token}", "Idempotency-Key": "ord-001-v10"},
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["duplicate"] is True

    # Out-of-order: gửi gói tin version cũ hơn (event_version=5 < 10) -> bị bỏ qua (skipped_stale >= 1)
    stale_payload = dict(order_payload, event_version=5, customer_code="CUS-STALE")
    r_stale = client.post(
        "/api/v1/ingest/O2C_ORDER_API",
        json=stale_payload,
        headers={"Authorization": f"Bearer {access_token}", "Idempotency-Key": "ord-001-v5"},
    )
    assert r_stale.status_code == 200, r_stale.text
    assert r_stale.json()["skipped_stale"] == 3  # 1 order header + 2 child lines skipped (#4)
    assert r_stale.json()["inserted"] == 0
    assert r_stale.json()["deleted"] == 0
    with eng.connect() as conn:
        cust = conn.execute(
            sa.text('SELECT "CUSTOMER_CODE" FROM "RECON_DS_O2C_ORDER" WHERE "ORDER_NO" = \'SO-2026-001\'')
        ).scalar_one()
        assert cust == "CUS-01"

    # Validation 422: sai tổng tiền + sai Lookup + thiếu cancel_reason khi CANCELLED
    bad_order = dict(
        order_payload,
        order_no="SO-2026-BAD",
        currency="EUR",
        status="CANCELLED",
        total_amount="999.00",
    )
    r_422 = client.post(
        "/api/v1/ingest/O2C_ORDER_API",
        json=bad_order,
        headers={"Authorization": f"Bearer {access_token}", "Idempotency-Key": "ord-bad-1"},
    )
    assert r_422.status_code == 422
    errs = r_422.json()["errors"]
    rule_codes = {e["rule_code"] for e in errs}
    assert "INVALID_LOOKUP" in rule_codes
    assert "CONDITIONAL_REQUIRED" in rule_codes
    assert "CROSS_FIELD" in rule_codes
    with eng.connect() as conn:
        assert conn.execute(sa.text('SELECT COUNT(*) FROM "RECON_DS_O2C_ORDER"')).scalar_one() == 1

    # Xoay OAuth2 client_secret -> token cũ LẬP TỨC bị từ chối (401), token mới (HTTP Basic Auth) hợp lệ
    rot_res = rotate_inbound_api_secret(admin_ctx, order_api_id, engine=eng)
    assert rot_res.ok and rot_res.data is not None
    new_order_secret = str(rot_res.data["plain_secret"])

    r_revoked = client.post(
        "/api/v1/ingest/O2C_ORDER_API",
        json=order_payload,
        headers={"Authorization": f"Bearer {access_token}", "Idempotency-Key": "ord-revoked"},
    )
    assert r_revoked.status_code == 401

    basic_b64 = base64.b64encode(f"erp_o2c_client:{new_order_secret}".encode("utf-8")).decode("ascii")
    tok_resp2 = client.post(
        "/api/v1/ingest/oauth/token",
        data={"grant_type": "client_credentials"},
        headers={"Authorization": f"Basic {basic_b64}"},
    )
    assert tok_resp2.status_code == 200
    new_token = tok_resp2.json()["access_token"]

    # Tạo thêm đơn SO-2026-002 rồi Soft Delete nó (chứng minh Soft Delete giữ bản ghi với __IS_DELETED='Y')
    order2 = dict(order_payload, order_no="SO-2026-002", event_version=1)
    assert (
        client.post(
            "/api/v1/ingest/O2C_ORDER_API",
            json=order2,
            headers={"Authorization": f"Bearer {new_token}", "Idempotency-Key": "ord-002-create"},
        ).status_code
        == 200
    )
    order2_del = dict(order2, action="DELETE", event_version=2)
    r_del = client.post(
        "/api/v1/ingest/O2C_ORDER_API",
        json=order2_del,
        headers={"Authorization": f"Bearer {new_token}", "Idempotency-Key": "ord-002-del"},
    )
    assert r_del.status_code == 200, r_del.text
    assert r_del.json()["deleted"] >= 1
    with eng.connect() as conn:
        is_del = conn.execute(
            sa.text('SELECT "__IS_DELETED" FROM "RECON_DS_O2C_ORDER" WHERE "ORDER_NO" = \'SO-2026-002\'')
        ).scalar_one()
        assert is_del == "Y"

    # ------------------------------------------------------------------
    # 2. Cấu hình API 2: O2C_SHIPMENT_API (HMAC_SHA256 + SYNC + Referential exists_in)
    # ------------------------------------------------------------------
    ship_res = create_inbound_api(
        admin_ctx,
        InboundApiCreate(
            code="O2C_SHIPMENT_API",
            name="O2C Shipment API",
            execution_mode=ExecutionMode.SYNC,
            auth_type=AuthType.HMAC_SHA256,
            max_payload_bytes=2048,  # Nhỏ để kiểm tra 413
            validation_rules=PayloadValidationConfig(
                fields=[FieldValidationRule(field="shipment_no", required=True)],
                referential=[
                    ReferentialCheckRule(
                        field="order_no",
                        dataset_code="O2C_ORDER",
                        key_col="ORDER_NO",
                        exclude_deleted=True,
                        message="Đơn hàng không tồn tại hoặc đã bị xóa mềm",
                    )
                ],
            ),
            targets=[
                InboundApiTargetIn(
                    step_order=1,
                    target_name="Shipment",
                    target_dataset_id=ds_ids["O2C_SHIPMENT"],
                    records_path="$",
                    write_action_default=WriteAction.UPSERT,
                    business_key_cols=["SHIPMENT_NO"],
                    field_mapping={"SHIPMENT_NO": "shipment_no", "ORDER_NO": "order_no", "SHIP_DATE": "ship_date"},
                )
            ],
        ),
        engine=eng,
    )
    assert ship_res.ok and ship_res.data is not None
    ship_secret = str(ship_res.data["plain_secret"])
    assert toggle_inbound_api_active(admin_ctx, int(ship_res.data["id"]), True, engine=eng).ok

    def _post_hmac(body_obj: dict[str, Any], idemp: str) -> Any:
        raw = json.dumps(body_obj).encode("utf-8")
        ts = int(time.time())
        sig = sign_webhook_payload(ship_secret, ts, raw)
        return client.post(
            "/api/v1/ingest/O2C_SHIPMENT_API",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-ReconHub-Signature": sig,
                "X-ReconHub-Timestamp": str(ts),
                "Idempotency-Key": idemp,
            },
        )

    # Tham chiếu SO-2026-001 đang active -> 200 OK
    assert _post_hmac({"shipment_no": "SHP-001", "order_no": "SO-2026-001", "ship_date": "2026-12-12"}, "shp-1").status_code == 200

    # Tham chiếu SO-2026-002 đã xóa mềm -> 422 REFERENTIAL_NOT_FOUND
    r_ship_del = _post_hmac({"shipment_no": "SHP-002", "order_no": "SO-2026-002", "ship_date": "2026-12-12"}, "shp-2")
    assert r_ship_del.status_code == 422
    assert r_ship_del.json()["errors"][0]["rule_code"] == "REFERENTIAL_NOT_FOUND"

    # Vượt max_payload_bytes (2048) -> 413
    r_413 = _post_hmac({"shipment_no": "SHP-BIG", "order_no": "SO-2026-001", "pad": "x" * 3000}, "shp-big")
    assert r_413.status_code == 413
    assert r_413.json()["code"] == ErrorCode.INGEST_API_PAYLOAD_TOO_LARGE.value

    # ------------------------------------------------------------------
    # 3. Cấu hình API 3: O2C_INVOICE_API (API_KEY + ASYNC 202 + Worker + Replay)
    # ------------------------------------------------------------------
    inv_res = create_inbound_api(
        admin_ctx,
        InboundApiCreate(
            code="O2C_INVOICE_API",
            name="O2C Invoice ASYNC API",
            execution_mode=ExecutionMode.ASYNC,
            auth_type=AuthType.API_KEY,
            async_validate_on_ingest=False,  # Để Worker validate & chứng minh Replay khi lỗi
            validation_rules=PayloadValidationConfig(
                fields=[FieldValidationRule(field="invoice_no", required=True)],
                referential=[
                    ReferentialCheckRule(
                        field="order_no",
                        dataset_code="O2C_ORDER",
                        key_col="ORDER_NO",
                        exclude_deleted=True,
                    )
                ],
            ),
            targets=[
                InboundApiTargetIn(
                    step_order=1,
                    target_name="Invoice",
                    target_dataset_id=ds_ids["O2C_INVOICE"],
                    records_path="$",
                    write_action_default=WriteAction.UPSERT,
                    business_key_cols=["INVOICE_NO"],
                    field_mapping={
                        "INVOICE_NO": "invoice_no",
                        "ORDER_NO": "order_no",
                        "INVOICE_AMOUNT": "invoice_amount",
                    },
                )
            ],
        ),
        engine=eng,
    )
    assert inv_res.ok and inv_res.data is not None
    inv_api_id = int(inv_res.data["id"])
    inv_api_key = str(inv_res.data["plain_secret"])
    assert toggle_inbound_api_active(admin_ctx, inv_api_id, True, engine=eng).ok

    r_inv_202 = client.post(
        "/api/v1/ingest/O2C_INVOICE_API",
        json={"invoice_no": "INV-001", "order_no": "SO-2026-001", "invoice_amount": "250.45"},
        headers={"X-API-Key": inv_api_key, "Idempotency-Key": "inv-001"},
    )
    assert r_inv_202.status_code == 202, r_inv_202.text
    inv_log_id = int(r_inv_202.json()["log_id"])

    # Chạy RelayWorker -> claim nguyên tử & ghi vào RECON_DS_O2C_INVOICE + phát Outbound Event
    worker = RelayWorker(engine=eng, max_workers=2, enable_heartbeat_probe=False)
    try:
        stats = worker.run_once()
        assert stats["inbound_api_processed"] == 1
    finally:
        worker.close()

    with eng.connect() as conn:
        assert conn.execute(sa.text('SELECT COUNT(*) FROM "RECON_DS_O2C_INVOICE"')).scalar_one() == 1
        st = conn.execute(
            sa.select(recon_inbound_api_log.c.STATUS).where(recon_inbound_api_log.c.ID == inv_log_id)
        ).scalar_one()
        assert st == "APPLIED"
        outbox_cnt = conn.execute(
            sa.select(sa.func.count(recon_webhook_outbox.c.ID)).where(
                recon_webhook_outbox.c.EVENT_TYPE == "INBOUND_API_APPLIED"
            )
        ).scalar_one()
        assert int(outbox_cnt or 0) >= 1

    # Gửi Invoice tham chiếu đơn SO-2026-999 chưa tồn tại -> Worker đánh VALIDATION_FAILED -> tạo đơn -> Replay -> APPLIED!
    r_inv_fail = client.post(
        "/api/v1/ingest/O2C_INVOICE_API",
        json={"invoice_no": "INV-LATE", "order_no": "SO-2026-999", "invoice_amount": "100.00"},
        headers={"X-API-Key": inv_api_key, "Idempotency-Key": "inv-late"},
    )
    assert r_inv_fail.status_code == 202
    late_log_id = int(r_inv_fail.json()["log_id"])

    worker2 = RelayWorker(engine=eng, max_workers=1, enable_heartbeat_probe=False)
    try:
        worker2.run_once()
    finally:
        worker2.close()

    with eng.connect() as conn:
        assert (
            conn.execute(
                sa.select(recon_inbound_api_log.c.STATUS).where(recon_inbound_api_log.c.ID == late_log_id)
            ).scalar_one()
            == "VALIDATION_FAILED"
        )

    # Giờ tạo đơn SO-2026-999, rồi Replay log INV-LATE
    order999 = {
        "action": "UPSERT",
        "event_version": 1,
        "order_no": "SO-2026-999",
        "customer_code": "CUS-99",
        "order_date": "2026-12-10",
        "due_date": "2026-12-20",
        "currency": "VND",
        "status": "NEW",
        "total_amount": "100.00",
        "lines": [{"line_no": 1, "sku": "SKU-99", "qty": 1, "unit_price": "100.00"}],
    }
    assert (
        client.post(
            "/api/v1/ingest/O2C_ORDER_API",
            json=order999,
            headers={"Authorization": f"Bearer {new_token}", "Idempotency-Key": "ord-999"},
        ).status_code
        == 200
    )

    rep_res = replay_inbound_log(admin_ctx, late_log_id, process_now=True, engine=eng)
    assert rep_res.ok and rep_res.data is not None
    assert rep_res.data["processed"]["status"] == "APPLIED"

    # ------------------------------------------------------------------
    # 4. Cấu hình API 4: O2C_PAYMENT_API (BEARER_TOKEN + HTTP_METHOD POST/PUT/DELETE)
    # ------------------------------------------------------------------
    pay_res = create_inbound_api(
        admin_ctx,
        InboundApiCreate(
            code="O2C_PAYMENT_API",
            name="O2C Payment HTTP Method API",
            execution_mode=ExecutionMode.SYNC,
            auth_type=AuthType.BEARER_TOKEN,
            allowed_methods=["POST", "PUT", "DELETE"],
            action_mode_config=ActionModeConfig(mode="HTTP_METHOD"),
            validation_rules=PayloadValidationConfig(
                fields=[FieldValidationRule(field="payment_no", required=True)],
                referential=[
                    ReferentialCheckRule(
                        field="invoice_no",
                        dataset_code="O2C_INVOICE",
                        key_col="INVOICE_NO",
                        exclude_deleted=True,
                    )
                ],
            ),
            targets=[
                InboundApiTargetIn(
                    step_order=1,
                    target_name="Payment",
                    target_dataset_id=ds_ids["O2C_PAYMENT"],
                    records_path="$",
                    write_action_default=WriteAction.UPSERT,
                    business_key_cols=["PAYMENT_NO"],
                    field_mapping={
                        "PAYMENT_NO": "payment_no",
                        "INVOICE_NO": "invoice_no",
                        "PAID_AMOUNT": "paid_amount",
                    },
                )
            ],
        ),
        engine=eng,
    )
    assert pay_res.ok and pay_res.data is not None
    pay_token = str(pay_res.data["plain_secret"])
    assert toggle_inbound_api_active(admin_ctx, int(pay_res.data["id"]), True, engine=eng).ok

    pay_hdrs = {"Authorization": f"Bearer {pay_token}"}
    r_pay_post = client.post(
        "/api/v1/ingest/O2C_PAYMENT_API",
        json={"payment_no": "PAY-001", "invoice_no": "INV-001", "paid_amount": "100.00"},
        headers={**pay_hdrs, "Idempotency-Key": "pay-1-post"},
    )
    assert r_pay_post.status_code == 200 and r_pay_post.json()["inserted"] == 1

    r_pay_put = client.put(
        "/api/v1/ingest/O2C_PAYMENT_API",
        json={"payment_no": "PAY-001", "invoice_no": "INV-001", "paid_amount": "250.45"},
        headers={**pay_hdrs, "Idempotency-Key": "pay-1-put"},
    )
    assert r_pay_put.status_code == 200 and r_pay_put.json()["updated"] == 1

    r_pay_del = client.request(
        "DELETE",
        "/api/v1/ingest/O2C_PAYMENT_API",
        json={"payment_no": "PAY-001", "invoice_no": "INV-001"},
        headers={**pay_hdrs, "Idempotency-Key": "pay-1-del"},
    )
    assert r_pay_del.status_code == 200 and r_pay_del.json()["deleted"] == 1
    with eng.connect() as conn:
        p_del = conn.execute(
            sa.text('SELECT "__IS_DELETED" FROM "RECON_DS_O2C_PAYMENT" WHERE "PAYMENT_NO" = \'PAY-001\'')
        ).scalar_one()
        assert p_del == "Y"

    # ------------------------------------------------------------------
    # 5. List APIs, Logs, User-requested Purge & Audit check (không lộ secret)
    # ------------------------------------------------------------------
    apis_res = list_inbound_apis(admin_ctx, engine=eng)
    assert apis_res.ok and apis_res.data is not None and len(apis_res.data) == 4
    assert all("plain_secret" not in a and "SECRET_ENC" not in a for a in apis_res.data)

    logs_res = list_inbound_logs(admin_ctx, api_id=inv_api_id, engine=eng)
    assert logs_res.ok and logs_res.data is not None and len(logs_res.data) == 2

    purge_denied = purge_inbound_logs(viewer_ctx, api_id=inv_api_id, engine=eng)
    assert not purge_denied.ok and purge_denied.code == ErrorCode.FORBIDDEN

    purge_ok = purge_inbound_logs(admin_ctx, api_id=inv_api_id, engine=eng)
    assert purge_ok.ok and purge_ok.data is not None and purge_ok.data["deleted_count"] == 2

    with eng.connect() as conn:
        audits = conn.execute(
            sa.select(recon_audit_log.c.ACTION, recon_audit_log.c.NEW_JSON).where(
                recon_audit_log.c.ENTITY.in_(["RECON_INBOUND_API", "RECON_INBOUND_API_LOG"])
            )
        ).all()
        actions = {str(a[0]) for a in audits}
        assert {"CREATE", "ACTIVATE", "ROTATE_SECRET", "REPLAY", "PURGE"} <= actions
        for _act, new_json in audits:
            blob = json.dumps(new_json) if new_json is not None else ""
            assert order_client_secret not in blob
            assert new_order_secret not in blob
            assert ship_secret not in blob
            assert inv_api_key not in blob
            assert pay_token not in blob

    # ------------------------------------------------------------------
    # 6. Payload overflow > 256 KB lưu ra storage/inbound_api/ và dọn khi Purge
    # ------------------------------------------------------------------
    big_order = {
        "action": "UPSERT",
        "event_version": 1,
        "order_no": "SO-2026-BIG",
        "customer_code": "CUS-BIG",
        "order_date": "2026-12-10",
        "due_date": "2026-12-20",
        "currency": "VND",
        "status": "NEW",
        "total_amount": "10.00",
        "extra_note": "A" * (270 * 1024),
        "lines": [{"line_no": 1, "sku": "SKU-BIG", "qty": 1, "unit_price": "10.00"}],
    }
    r_big = client.post(
        "/api/v1/ingest/O2C_ORDER_API",
        json=big_order,
        headers={"Authorization": f"Bearer {new_token}", "Idempotency-Key": "ord-big-overflow"},
    )
    assert r_big.status_code == 200, r_big.text
    big_log_id = int(r_big.json()["log_id"])

    with eng.connect() as conn:
        lrow = (
            conn.execute(
                sa.select(recon_inbound_api_log.c.PAYLOAD_TEXT, recon_inbound_api_log.c.STORAGE_PATH).where(
                    recon_inbound_api_log.c.ID == big_log_id
                )
            )
            .mappings()
            .one()
        )
        assert lrow["PAYLOAD_TEXT"] is None
        assert lrow["STORAGE_PATH"] is not None
        overflow_file = Path(str(lrow["STORAGE_PATH"]))
        assert overflow_file.exists()

    purge_big = purge_inbound_logs(admin_ctx, log_ids=[big_log_id], engine=eng)
    assert purge_big.ok and purge_big.data is not None
    assert purge_big.data["deleted_count"] == 1
    assert purge_big.data["removed_files"] == 1
    assert not overflow_file.exists()

    # ------------------------------------------------------------------
    # 7. Kiểm tra hồi quy các phát hiện Ponytail (#3, #4, #6, #7, #14)
    # ------------------------------------------------------------------
    # (#4) Kiểm chứng SO-2026-002 bị xóa mềm ở trên cũng KHÔNG còn dòng con active
    with eng.connect() as conn:
        active_lines_002 = conn.execute(
            sa.text(
                'SELECT COUNT(*) FROM "RECON_DS_O2C_ORDER_LINE" '
                "WHERE \"ORDER_NO\" = 'SO-2026-002' AND (\"__IS_DELETED\" IS NULL OR \"__IS_DELETED\" <> 'Y')"
            )
        ).scalar_one()
        assert int(active_lines_002 or 0) == 0

    # (#7) Dry-run REPLACE_BY_PARENT_KEY đếm chính xác 2 dòng con sẽ xóa (không đếm 1!) và báo VALIDATION_ERROR khi JSON hỏng
    dr_replace = dry_run_inbound_api(admin_ctx, order_api_id, order_payload, engine=eng)
    assert dr_replace.ok and dr_replace.data is not None
    line_preview = next(t for t in dr_replace.data["targets"] if t["target_name"] == "Order Lines")
    assert line_preview["would_delete"] == 2
    assert line_preview["would_insert"] == 2

    dr_bad_json = dry_run_inbound_api(admin_ctx, order_api_id, "{invalid-json", engine=eng)
    assert not dr_bad_json.ok and dr_bad_json.code == ErrorCode.VALIDATION_ERROR

    # Dry-run với khóa số không hợp lệ (InvalidOperation) trả kết quả sạch, KHÔNG văng INTERNAL_ERROR
    dr_bad_num = dry_run_inbound_api(
        admin_ctx,
        order_api_id,
        dict(order_payload, lines=[{"line_no": "ABC", "sku": "X", "qty": "NOT_NUM", "unit_price": "10"}]),
        engine=eng,
    )
    assert dr_bad_num.ok and dr_bad_num.data is not None and dr_bad_num.data["valid"] is False

    # (#6) Malformed JSON > 256 KB trả 422 và KHÔNG rò file mồ côi trên đĩa
    inb_storage_dir: Path = o2c_env["storage_dir"] / "inbound_api"
    before_files = set(inb_storage_dir.glob("*.json")) if inb_storage_dir.exists() else set()
    r_bad_big = client.post(
        "/api/v1/ingest/O2C_ORDER_API",
        content=(b'{"broken": "' + b"Z" * (270 * 1024)),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {new_token}",
            "Idempotency-Key": "ord-broken-big",
        },
    )
    assert r_bad_big.status_code == 422
    after_files = set(inb_storage_dir.glob("*.json")) if inb_storage_dir.exists() else set()
    assert after_files == before_files

    # (#3) Partial UPDATE chỉ map ORDER_NO + STATUS KHÔNG xóa các cột không ánh xạ (CUSTOMER_CODE, TOTAL_AMOUNT)
    partial_res = create_inbound_api(
        admin_ctx,
        InboundApiCreate(
            code="O2C_ORDER_STATUS_PATCH",
            name="Order Status Partial Update",
            execution_mode=ExecutionMode.SYNC,
            auth_type=AuthType.BEARER_TOKEN,
            targets=[
                InboundApiTargetIn(
                    step_order=1,
                    target_name="Order Status Only",
                    target_dataset_id=ds_ids["O2C_ORDER"],
                    records_path="$",
                    write_action_default=WriteAction.UPDATE,
                    business_key_cols=["ORDER_NO"],
                    field_mapping={"ORDER_NO": "order_no", "STATUS": "status"},
                )
            ],
        ),
        engine=eng,
    )
    assert partial_res.ok and partial_res.data is not None
    partial_id = int(partial_res.data["id"])
    partial_tok = str(partial_res.data["plain_secret"])
    # (#14d) Optimistic lock conflict on expected_row_version
    bad_rv = update_inbound_api(
        admin_ctx,
        partial_id,
        InboundApiUpdate(name="Wrong RV", expected_row_version=99),
        engine=eng,
    )
    assert not bad_rv.ok and bad_rv.code == ErrorCode.INGEST_API_CONFLICT

    assert toggle_inbound_api_active(admin_ctx, partial_id, True, engine=eng).ok
    r_patch = client.post(
        "/api/v1/ingest/O2C_ORDER_STATUS_PATCH",
        json={"order_no": "SO-2026-001", "status": "NEW"},
        headers={"Authorization": f"Bearer {partial_tok}", "Idempotency-Key": "patch-001"},
    )
    assert r_patch.status_code == 200, r_patch.text
    with eng.connect() as conn:
        row_001 = conn.execute(
            sa.text(
                'SELECT "CUSTOMER_CODE", "STATUS", "TOTAL_AMOUNT" '
                'FROM "RECON_DS_O2C_ORDER" WHERE "ORDER_NO" = \'SO-2026-001\''
            )
        ).one()
        assert row_001[0] == "CUS-01"
        assert row_001[1] == "NEW"
        assert str(row_001[2]) in ("250.45", "250.4500")

    # (#14b) Worker retry backoff -> MAX_RETRIES -> DLQ + INBOUND_API_FAILED + recover_stale_inbound_api_locks
    from datetime import timedelta

    from app.db.dialect import get_dialect
    from app.services.inbound_api import _load_stored_payload_bytes, process_inbound_api_log

    dlq_api = create_inbound_api(
        admin_ctx,
        InboundApiCreate(
            code="O2C_DLQ_TEST_API",
            name="DLQ Test API",
            execution_mode=ExecutionMode.ASYNC,
            auth_type=AuthType.API_KEY,
            async_validate_on_ingest=False,
            max_retries=1,
            targets=[
                InboundApiTargetIn(
                    step_order=1,
                    target_name="Order Missing Key",
                    target_dataset_id=ds_ids["O2C_ORDER"],
                    records_path="$",
                    write_action_default=WriteAction.UPSERT,
                    business_key_cols=["ORDER_NO"],
                    field_mapping={"ORDER_NO": "order_no", "CUSTOMER_CODE": "customer_code"},
                )
            ],
        ),
        engine=eng,
    )
    assert dlq_api.ok and dlq_api.data is not None
    dlq_key = str(dlq_api.data["plain_secret"])
    assert toggle_inbound_api_active(admin_ctx, int(dlq_api.data["id"]), True, engine=eng).ok

    # Payload thiếu business key order_no -> _execute_targets_atomic raises ValueError -> retry -> DLQ
    r_dlq = client.post(
        "/api/v1/ingest/O2C_DLQ_TEST_API",
        json={"customer_code": "CUS-NO-KEY"},
        headers={"X-API-Key": dlq_key, "Idempotency-Key": "dlq-1"},
    )
    assert r_dlq.status_code == 202
    dlq_log_id = int(r_dlq.json()["log_id"])

    t_start = utc_now_naive()
    # Attempt 1 -> ACCEPTED with NEXT_RETRY_AT (retry_count=1 <= max_retries=1)
    res_try1 = process_inbound_api_log(eng, dlq_log_id, worker_id="w-dlq", now=t_start)
    assert res_try1["status"] == "ACCEPTED"
    # Attempt 2 -> DLQ + emit INBOUND_API_FAILED
    res_try2 = process_inbound_api_log(eng, dlq_log_id, worker_id="w-dlq", now=t_start + timedelta(minutes=5))
    assert res_try2["status"] == "DLQ"
    with eng.connect() as conn:
        fail_ev = conn.execute(
            sa.select(sa.func.count(recon_webhook_outbox.c.ID)).where(
                recon_webhook_outbox.c.EVENT_TYPE == "INBOUND_API_FAILED"
            )
        ).scalar_one()
        assert int(fail_ev or 0) >= 1

    # Stale PROCESSING lock recovery
    with eng.begin() as conn:
        conn.execute(
            sa.update(recon_inbound_api_log)
            .where(recon_inbound_api_log.c.ID == dlq_log_id)
            .values(STATUS="PROCESSING", LOCKED_BY="dead-worker", LOCKED_AT=t_start - timedelta(hours=1))
        )
    recovered = get_dialect(eng).recover_stale_inbound_api_locks(t_start - timedelta(minutes=10), now=t_start)
    assert recovered == 1

    # (#14c) Path traversal rejection in _load_stored_payload_bytes
    outside_file = o2c_env["storage_dir"].parent / "secret_outside.txt"
    outside_file.write_text("DO_NOT_READ", encoding="utf-8")
    from app.schemas.errors import ServiceError

    with pytest.raises(ServiceError) as exc_info:
        _load_stored_payload_bytes(None, str(outside_file))
    assert exc_info.value.code == ErrorCode.FORBIDDEN
