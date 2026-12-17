"""Integration tests for Task 1017 Step 3: Master–Detail Auto-ID ($parent.__ID), 6-source mapping, 409/UPDATE/Cascade DELETE & Live Preview."""

from __future__ import annotations

import json
import time
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.core.auth import hash_password
from app.core.context import Ctx
from app.core.crypto import decrypt_secret
from app.core.time import utc_now_naive
from app.db.metadata import (
    recon_inbound_api,
    recon_lookup_code,
    recon_lookup_type,
    recon_role,
    recon_role_menu,
    recon_user,
    recon_user_role,
)
from app.engine.webhook_sig import sign_webhook_payload
from app.schemas.dataset import DatasetColSpec, DatasetCreateDTO, DatasetDataType
from app.schemas.errors import ErrorCode
from app.schemas.inbound_api import (
    ActionModeConfig,
    AuthType,
    DeletePolicy,
    ExecutionMode,
    InboundApiCreate,
    InboundApiTargetIn,
    LookupDeriveConfig,
    PostActionConfig,
    WriteAction,
)
from app.services.dataset import create_dataset
from app.services.inbound_api import (
    create_inbound_api,
    dry_run_inbound_api,
    ingest_inbound_api_request,
    ingest_inbound_api_request_with_headers,
    preview_inbound_visual_mapper,
    toggle_inbound_api_active,
)
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache


def _alembic_cfg(db_path: Path) -> Config:
    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "md_autokey.db"
    command.upgrade(_alembic_cfg(db_path), "head")
    eng = sa.create_engine(f"sqlite:///{db_path.as_posix()}", future=True)
    monkeypatch.setattr("app.services.dataset.get_recon_engine", lambda: eng)
    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: eng)
    sync_from_code(eng)

    now = utc_now_naive()
    with eng.begin() as conn:
        role_ids: dict[str, int] = {}
        for rcode, rname in (("ADMIN", "Admin"), ("VIEWER", "Viewer")):
            existing = conn.execute(sa.select(recon_role.c.ID).where(recon_role.c.CODE == rcode)).scalar_one_or_none()
            if existing is None:
                res = conn.execute(
                    recon_role.insert().values(
                        CODE=rcode,
                        NAME=rname,
                        IS_SYSTEM="Y" if rcode == "ADMIN" else "N",
                        IS_ACTIVE="Y",
                        CREATED_BY="sys",
                        CREATED_AT=now,
                        UPDATED_BY="sys",
                        UPDATED_AT=now,
                    )
                )
                assert res.inserted_primary_key is not None
                role_ids[rcode] = int(res.inserted_primary_key[0])
            else:
                role_ids[rcode] = int(existing)

        exists_rm = conn.execute(
            sa.select(recon_role_menu.c.ROLE_ID).where(
                recon_role_menu.c.ROLE_ID == role_ids["VIEWER"],
                recon_role_menu.c.MENU_CODE == "inbound_apis",
            )
        ).scalar_one_or_none()
        if exists_rm is None:
            conn.execute(
                recon_role_menu.insert().values(
                    ROLE_ID=role_ids["VIEWER"],
                    MENU_CODE="inbound_apis",
                    GRANTED_BY="sys",
                    GRANTED_AT=now,
                )
            )

        ctxs: dict[str, Ctx] = {}
        for uname, rcode in (("ak_admin", "ADMIN"), ("ak_viewer", "VIEWER")):
            ures = conn.execute(
                recon_user.insert().values(
                    USERNAME=uname,
                    FULL_NAME=uname.title(),
                    PASSWORD_HASH=hash_password("Pass123!"),
                    IS_ACTIVE="Y",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
            assert ures.inserted_primary_key is not None
            uid = int(ures.inserted_primary_key[0])
            conn.execute(recon_user_role.insert().values(USER_ID=uid, ROLE_ID=role_ids[rcode], CREATED_AT=now))
            ctxs[rcode] = Ctx(user_id=uid, username=uname, full_name=uname.title(), roles=[rcode])

        conn.execute(
            recon_lookup_type.insert().values(
                LOOKUP_TYPE="AK_CURR",
                TYPE_NAME="Tiền tệ AK",
                IS_ACTIVE="Y",
            )
        )
        conn.execute(
            recon_lookup_code.insert(),
            [
                {"LOOKUP_TYPE": "AK_CURR", "LOOKUP_CODE": "VND", "MEANING": "Đồng VN", "IS_ACTIVE": "Y"},
                {"LOOKUP_TYPE": "AK_CURR", "LOOKUP_CODE": "USD", "MEANING": "Đô la Mỹ", "IS_ACTIVE": "Y"},
            ],
        )

    clear_perm_cache()
    admin_ctx = ctxs["ADMIN"]

    ds_master = create_dataset(
        admin_ctx,
        DatasetCreateDTO(
            code="AK_ORDER",
            name="AutoKey Order Master",
            default_write_mode="UPSERT",
            columns=[
                DatasetColSpec(col_name="ORDER_NO", label="Số đơn", data_type=DatasetDataType.STRING, is_business_key=True),
                DatasetColSpec(col_name="ORDER_UUID", label="UUID tự sinh", data_type=DatasetDataType.STRING),
                DatasetColSpec(col_name="CUSTOMER_NAME", label="Khách hàng", data_type=DatasetDataType.STRING),
                DatasetColSpec(col_name="CURRENCY", label="Tiền tệ", data_type=DatasetDataType.STRING),
                DatasetColSpec(col_name="CURRENCY_LABEL", label="Tên tiền tệ", data_type=DatasetDataType.STRING),
                DatasetColSpec(col_name="STATUS", label="Trạng thái", data_type=DatasetDataType.STRING),
                DatasetColSpec(col_name="NOTE", label="Ghi chú", data_type=DatasetDataType.STRING),
                DatasetColSpec(col_name="CREATED_VN", label="Giờ tạo VN", data_type=DatasetDataType.STRING),
                DatasetColSpec(col_name="SOURCE_SYS", label="Nguồn", data_type=DatasetDataType.STRING),
            ],
        ),
    )
    assert ds_master.ok and ds_master.data is not None, ds_master

    ds_detail = create_dataset(
        admin_ctx,
        DatasetCreateDTO(
            code="AK_ORDER_LINE",
            name="AutoKey Order Line Detail",
            default_write_mode="APPEND",
            columns=[
                DatasetColSpec(col_name="ORDER_ID", label="ID đơn cha", data_type=DatasetDataType.NUMBER, precision=19, scale=0),
                DatasetColSpec(col_name="ORDER_UUID_REF", label="UUID đơn cha", data_type=DatasetDataType.STRING),
                DatasetColSpec(col_name="LINE_NO", label="Số dòng", data_type=DatasetDataType.NUMBER, precision=10, scale=0),
                DatasetColSpec(col_name="SKU", label="SKU", data_type=DatasetDataType.STRING, is_required=True),
                DatasetColSpec(col_name="QTY", label="Số lượng", data_type=DatasetDataType.NUMBER, precision=18, scale=4),
                DatasetColSpec(col_name="UNIT_PRICE", label="Đơn giá", data_type=DatasetDataType.NUMBER, precision=18, scale=2),
                DatasetColSpec(col_name="LINE_TOTAL", label="Thành tiền", data_type=DatasetDataType.NUMBER, precision=18, scale=2),
            ],
        ),
    )
    assert ds_detail.ok and ds_detail.data is not None, ds_detail

    return {
        "engine": eng,
        "admin": admin_ctx,
        "viewer": ctxs["VIEWER"],
        "master_ds_id": int(ds_master.data["id"]),
        "detail_ds_id": int(ds_detail.data["id"]),
    }


def _sign_headers(eng: sa.Engine, api_code: str, raw_body: bytes, idemp: str) -> dict[str, str]:
    with eng.connect() as conn:
        row = conn.execute(sa.select(recon_inbound_api).where(recon_inbound_api.c.CODE == api_code)).mappings().one()
    secret = decrypt_secret(str(row["SECRET_ENC"]))
    ts = int(time.time())
    return {
        "Content-Type": "application/json",
        "Idempotency-Key": idemp,
        str(row["SIGNATURE_HEADER"]): sign_webhook_payload(secret, ts, raw_body),
        str(row["TIMESTAMP_HEADER"]): str(ts),
    }


def _create_autokey_api(
    env: dict[str, Any],
    *,
    code: str,
    delete_policy: DeletePolicy = DeletePolicy.SOFT_DELETE,
) -> int:
    res = create_inbound_api(
        env["admin"],
        InboundApiCreate(
            code=code,
            name=f"AutoKey Master-Detail ({code})",
            execution_mode=ExecutionMode.SYNC,
            auth_type=AuthType.HMAC_SHA256,
            delete_policy=delete_policy,
            action_mode_config=ActionModeConfig(mode="PAYLOAD_FIELD", action_field="action"),
            post_action_config=PostActionConfig(
                emit_outbound_event=False,
                target_hooks={"1": "TRIM_UPPER_STRINGS"},
            ),
            validation_rules={
                "records_path": "$",
                "fields": [
                    {
                        "rule_id": "r_ord_req",
                        "field": "order_no",
                        "required": True,
                        "apply_on_actions": ["INSERT", "UPDATE", "DELETE"],
                        "message": "Thiếu mã đơn",
                    },
                    {
                        "rule_id": "r_ord_fmt",
                        "field": "order_no",
                        "regex": r"^AK-\d+$",
                        "apply_on_actions": ["INSERT", "UPDATE"],
                        "message": "Mã đơn phải dạng AK-<số>",
                    },
                    {
                        "field": "customer_name",
                        "required": True,
                        "apply_on_actions": ["INSERT"],
                        "message": "Tên khách hàng bắt buộc khi tạo mới",
                    },
                ],
                "conditional": [],
                "cross_field": [],
                "referential": [],
            },
            targets=[
                InboundApiTargetIn(
                    step_order=1,
                    target_name="Order Master",
                    target_dataset_id=env["master_ds_id"],
                    records_path="$",
                    write_action_default=WriteAction.ACTION_DRIVEN,
                    business_key_cols=["ORDER_NO"],
                    field_mapping={
                        "ORDER_NO": "$.order_no",
                        "ORDER_UUID": {"source": "AUTO_KEY", "auto_key_kind": "UUIDV7", "write_on": "INSERT_ONLY"},
                        "CUSTOMER_NAME": {
                            "source": "PAYLOAD",
                            "path": "$.customer_name",
                            "missing_policy": "KEEP_OLD",
                        },
                        "CURRENCY": {"source": "PAYLOAD", "path": "$.currency", "missing_policy": "KEEP_OLD"},
                        "CURRENCY_LABEL": {
                            "source": "LOOKUP_DERIVE",
                            "lookup_derive": LookupDeriveConfig(
                                source_kind="LOOKUP_CODE",
                                source_field="$.currency",
                                lookup_type="AK_CURR",
                                return_field="LABEL",
                                default="KHAC",
                            ).model_dump(mode="json"),
                            "write_on": "INSERT_ONLY",
                        },
                        "STATUS": {"source": "PAYLOAD", "path": "$.status", "missing_policy": "KEEP_OLD"},
                        "NOTE": {"source": "PAYLOAD", "path": "$.note", "missing_policy": "KEEP_OLD"},
                        "CREATED_VN": {"source": "SYSTEM", "system_var": "$now_vn", "write_on": "INSERT_ONLY"},
                        "SOURCE_SYS": {"source": "CONSTANT", "value": "ERP_CORE", "write_on": "INSERT_ONLY"},
                    },
                ),
                InboundApiTargetIn(
                    step_order=2,
                    target_name="Order Lines",
                    target_dataset_id=env["detail_ds_id"],
                    records_path="$.lines[*]",
                    write_action_default=WriteAction.REPLACE_BY_PARENT_KEY,
                    parent_key_cols=["ORDER_ID"],
                    field_mapping={
                        "ORDER_ID": {"source": "PARENT_REF", "parent_ref": "$parent.__ID"},
                        "ORDER_UUID_REF": {"source": "PARENT_REF", "parent_ref": "$parent.ORDER_UUID"},
                        "LINE_NO": "$.line_no",
                        "SKU": "$.sku",
                        "QTY": "$.qty",
                        "UNIT_PRICE": "$.unit_price",
                        "LINE_TOTAL": {"source": "EXPR", "expr": "round(qty * unit_price, 2)"},
                    },
                ),
            ],
        ),
        engine=env["engine"],
    )
    assert res.ok and res.data is not None, res
    api_id = int(res.data["id"])
    tog = toggle_inbound_api_active(env["admin"], api_id, True, engine=env["engine"])
    assert tog.ok, tog
    return api_id


def test_master_detail_autokey_full_crud_409_partial_update_and_cascade_soft_delete(env: dict[str, Any]) -> None:
    eng: sa.Engine = env["engine"]
    api_code = "AK_SOFT_API"
    api_id = _create_autokey_api(env, code=api_code, delete_policy=DeletePolicy.SOFT_DELETE)

    # 1. INSERT Master + Detail -> Detail links to DB-generated Master.__ID and Master.ORDER_UUID
    p_ins = {
        "action": "INSERT",
        "order_no": "  ak-1001  ",  # TRIM_UPPER_STRINGS hook -> AK-1001
        "customer_name": "Cong Ty Minh Phat",
        "currency": "VND",
        "status": "NEW",
        "note": "Initial note",
        "lines": [
            {"line_no": 1, "sku": "SKU-A", "qty": "2", "unit_price": "15.125"},
            {"line_no": 2, "sku": "SKU-B", "qty": "3", "unit_price": "10.00"},
        ],
    }
    raw_ins = json.dumps(p_ins).encode("utf-8")
    # Note: regex checks pre-hook raw payload; send normalized AK-1001 so regex passes
    p_ins["order_no"] = "AK-1001"
    raw_ins = json.dumps(p_ins).encode("utf-8")
    st, body = ingest_inbound_api_request(
        eng,
        api_code,
        "POST",
        raw_ins,
        _sign_headers(eng, api_code, raw_ins, "idemp-ins-1"),
    )
    assert st == 200, body
    assert body["inserted"] == 3  # 1 master + 2 lines

    with eng.connect() as conn:
        m_row = conn.execute(
            text('SELECT "__ID", "ORDER_NO", "ORDER_UUID", "CUSTOMER_NAME", "CURRENCY_LABEL", "STATUS", "NOTE", "CREATED_VN", "SOURCE_SYS", "__IS_DELETED" FROM "RECON_DS_AK_ORDER"')
        ).mappings().one()
        d_rows = conn.execute(
            text('SELECT "ORDER_ID", "ORDER_UUID_REF", "LINE_NO", "SKU", "LINE_TOTAL", "__IS_DELETED" FROM "RECON_DS_AK_ORDER_LINE" ORDER BY "LINE_NO"')
        ).mappings().all()

    master_id_1 = int(m_row["__ID"])
    master_uuid_1 = str(m_row["ORDER_UUID"])
    created_vn_1 = str(m_row["CREATED_VN"])
    assert uuid.UUID(master_uuid_1).version == 7
    assert m_row["CUSTOMER_NAME"] == "CONG TY MINH PHAT"  # Hook TRIM_UPPER_STRINGS ran
    assert m_row["CURRENCY_LABEL"] == "ĐỒNG VN"
    assert m_row["SOURCE_SYS"] == "ERP_CORE"
    assert len(d_rows) == 2
    assert all(int(r["ORDER_ID"]) == master_id_1 for r in d_rows)
    assert all(str(r["ORDER_UUID_REF"]) == master_uuid_1 for r in d_rows)
    assert Decimal(str(d_rows[0]["LINE_TOTAL"])) == Decimal("30.25")
    assert Decimal(str(d_rows[1]["LINE_TOTAL"])) == Decimal("30.00")

    # 2. Duplicate INSERT -> HTTP 409 Conflict!
    st_dup, body_dup = ingest_inbound_api_request(
        eng,
        api_code,
        "POST",
        raw_ins,
        _sign_headers(eng, api_code, raw_ins, "idemp-ins-dup"),
    )
    assert st_dup == 409, body_dup
    assert body_dup["code"] == ErrorCode.INGEST_API_CONFLICT.value

    # 3. Partial UPDATE: omits customer_name (KEEP_OLD), sends note=null (SET_NULL), omits lines (KEEP DETAIL!)
    p_upd_partial = {
        "action": "UPDATE",
        "order_no": "AK-1001",
        "status": "CONFIRMED",
        "note": None,
    }
    raw_upd_p = json.dumps(p_upd_partial).encode("utf-8")
    st_up, body_up = ingest_inbound_api_request(
        eng,
        api_code,
        "POST",
        raw_upd_p,
        _sign_headers(eng, api_code, raw_upd_p, "idemp-upd-1"),
    )
    assert st_up == 200, body_up
    with eng.connect() as conn:
        m_after = conn.execute(
            text('SELECT "__ID", "ORDER_UUID", "CUSTOMER_NAME", "STATUS", "NOTE", "CREATED_VN", "SOURCE_SYS" FROM "RECON_DS_AK_ORDER" WHERE "ORDER_NO" = \'AK-1001\'')
        ).mappings().one()
        d_active = conn.execute(
            text('SELECT "ORDER_ID", "SKU" FROM "RECON_DS_AK_ORDER_LINE" WHERE "__IS_DELETED" = \'N\' ORDER BY "LINE_NO"')
        ).mappings().all()

    assert int(m_after["__ID"]) == master_id_1
    assert str(m_after["ORDER_UUID"]) == master_uuid_1  # INSERT_ONLY preserved!
    assert str(m_after["CREATED_VN"]) == created_vn_1  # INSERT_ONLY preserved!
    assert m_after["SOURCE_SYS"] == "ERP_CORE"  # INSERT_ONLY preserved!
    assert m_after["CUSTOMER_NAME"] == "CONG TY MINH PHAT"  # absent + KEEP_OLD preserved!
    assert m_after["STATUS"] == "CONFIRMED"  # updated!
    assert m_after["NOTE"] is None  # explicit null cleared!
    assert len(d_active) == 2  # Detail preserved when lines omitted!

    # 4. UPDATE with explicit lines -> replaces Detail using SAME Master.__ID & ORDER_UUID
    p_upd_lines = {
        "action": "UPDATE",
        "order_no": "AK-1001",
        "status": "SHIPPED",
        "lines": [{"line_no": 1, "sku": "SKU-NEW", "qty": "5", "unit_price": "20.00"}],
    }
    raw_upd_l = json.dumps(p_upd_lines).encode("utf-8")
    st_ul, body_ul = ingest_inbound_api_request(
        eng,
        api_code,
        "POST",
        raw_upd_l,
        _sign_headers(eng, api_code, raw_upd_l, "idemp-upd-2"),
    )
    assert st_ul == 200, body_ul
    with eng.connect() as conn:
        d_active2 = conn.execute(
            text('SELECT "ORDER_ID", "ORDER_UUID_REF", "SKU", "LINE_TOTAL" FROM "RECON_DS_AK_ORDER_LINE" WHERE "__IS_DELETED" = \'N\'')
        ).mappings().all()
    assert len(d_active2) == 1
    assert int(d_active2[0]["ORDER_ID"]) == master_id_1
    assert str(d_active2[0]["ORDER_UUID_REF"]) == master_uuid_1
    assert d_active2[0]["SKU"] == "SKU-NEW"
    assert Decimal(str(d_active2[0]["LINE_TOTAL"])) == Decimal("100.00")

    # 5. Live Preview (preview_inbound_visual_mapper) + dry_run check on duplicate INSERT & UPDATE
    dr_dup = dry_run_inbound_api(env["admin"], api_id, p_ins, engine=eng)
    assert dr_dup.ok and dr_dup.data is not None
    assert dr_dup.data["total_would_conflict"] == 1
    assert dr_dup.data["valid"] is False

    dr_upd = dry_run_inbound_api(env["admin"], api_id, p_upd_partial, engine=eng)
    assert dr_upd.ok and dr_upd.data is not None
    assert dr_upd.data["valid"] is True
    assert dr_upd.data["targets"][0]["sample_rows"][0]["__ID"] == master_id_1
    assert any("ORDER_UUID" in s for s in dr_upd.data["targets"][0]["row_notes"][0]["skipped_cols"])

    # 6. DELETE (SOFT_DELETE) sending ONLY order_no -> 0 false 422, cascades soft-delete to Detail!
    p_del = {"action": "DELETE", "order_no": "AK-1001"}
    raw_del = json.dumps(p_del).encode("utf-8")
    st_del, body_del = ingest_inbound_api_request(
        eng,
        api_code,
        "POST",
        raw_del,
        _sign_headers(eng, api_code, raw_del, "idemp-del-1"),
    )
    assert st_del == 200, body_del
    assert body_del["deleted"] == 2  # 1 master + 1 active line cascaded!
    with eng.connect() as conn:
        m_del_cnt = conn.execute(
            text('SELECT COUNT(*) FROM "RECON_DS_AK_ORDER" WHERE "ORDER_NO" = \'AK-1001\' AND "__IS_DELETED" = \'N\'')
        ).scalar_one()
        d_del_cnt = conn.execute(
            text('SELECT COUNT(*) FROM "RECON_DS_AK_ORDER_LINE" WHERE "ORDER_ID" = :oid AND "__IS_DELETED" = \'N\''),
            {"oid": master_id_1},
        ).scalar_one()
    assert m_del_cnt == 0
    assert d_del_cnt == 0

    # 7. Re-INSERT after SOFT_DELETE succeeds (new __ID!)
    st_reins, body_reins = ingest_inbound_api_request(
        eng,
        api_code,
        "POST",
        raw_ins,
        _sign_headers(eng, api_code, raw_ins, "idemp-reins-1"),
    )
    assert st_reins == 200, body_reins
    with eng.connect() as conn:
        new_master_id = conn.execute(
            text('SELECT "__ID" FROM "RECON_DS_AK_ORDER" WHERE "ORDER_NO" = \'AK-1001\' AND "__IS_DELETED" = \'N\'')
        ).scalar_one()
        new_d_ids = [
            int(r[0])
            for r in conn.execute(
                text('SELECT "ORDER_ID" FROM "RECON_DS_AK_ORDER_LINE" WHERE "__IS_DELETED" = \'N\'')
            ).fetchall()
        ]
    assert int(new_master_id) > master_id_1
    assert new_d_ids == [int(new_master_id), int(new_master_id)]

    # 8. Ponytail #1: UPDATE sau re-INSERT KHÔNG được hồi sinh dòng soft-deleted cũ (vẫn chỉ 1 dòng active)
    p_upd_after_reins = {"action": "UPDATE", "order_no": "AK-1001", "status": "POST_REINSERT"}
    raw_u2 = json.dumps(p_upd_after_reins).encode("utf-8")
    st_u2, body_u2 = ingest_inbound_api_request(
        eng,
        api_code,
        "POST",
        raw_u2,
        _sign_headers(eng, api_code, raw_u2, "idemp-upd-after-reins"),
    )
    assert st_u2 == 200, body_u2
    assert body_u2["updated"] == 1
    with eng.connect() as conn:
        active_masters = conn.execute(
            text('SELECT "__ID", "STATUS" FROM "RECON_DS_AK_ORDER" WHERE "ORDER_NO" = \'AK-1001\' AND "__IS_DELETED" = \'N\'')
        ).mappings().all()
        deleted_masters = conn.execute(
            text('SELECT "__ID" FROM "RECON_DS_AK_ORDER" WHERE "ORDER_NO" = \'AK-1001\' AND "__IS_DELETED" = \'Y\'')
        ).mappings().all()
    assert len(active_masters) == 1
    assert int(active_masters[0]["__ID"]) == int(new_master_id)
    assert active_masters[0]["STATUS"] == "POST_REINSERT"
    assert len(deleted_masters) == 1 and int(deleted_masters[0]["__ID"]) == master_id_1

    # 9. Ponytail #3: UPDATE trên khóa Master không tồn tại -> KHÔNG ghi dòng Detail mồ côi và KHÔNG văng lỗi
    p_upd_missing = {
        "action": "UPDATE",
        "order_no": "AK-9999",
        "status": "CONFIRMED",
        "lines": [{"line_no": 1, "sku": "SKU-ORPHAN", "qty": "1", "unit_price": "10.00"}],
    }
    raw_um = json.dumps(p_upd_missing).encode("utf-8")
    st_um, body_um = ingest_inbound_api_request(
        eng,
        api_code,
        "POST",
        raw_um,
        _sign_headers(eng, api_code, raw_um, "idemp-upd-missing"),
    )
    assert st_um == 200, body_um
    assert body_um["updated"] == 0 and body_um["inserted"] == 0
    with eng.connect() as conn:
        orphan_cnt = conn.execute(
            text('SELECT COUNT(*) FROM "RECON_DS_AK_ORDER_LINE" WHERE "SKU" = \'SKU-ORPHAN\'')
        ).scalar_one()
    assert int(orphan_cnt) == 0


def test_cascade_hard_delete_and_visual_mapper_preview_service(env: dict[str, Any]) -> None:
    eng: sa.Engine = env["engine"]
    api_code = "AK_HARD_API"
    _create_autokey_api(env, code=api_code, delete_policy=DeletePolicy.HARD_DELETE)

    p_ins = {
        "action": "INSERT",
        "order_no": "AK-2001",
        "customer_name": "Hard Delete Co",
        "currency": "USD",
        "status": "NEW",
        "lines": [{"line_no": 1, "sku": "SKU-HD", "qty": "4", "unit_price": "5.00"}],
    }
    raw_ins = json.dumps(p_ins).encode("utf-8")
    st, body = ingest_inbound_api_request(
        eng, api_code, "POST", raw_ins, _sign_headers(eng, api_code, raw_ins, "hd-ins-1")
    )
    assert st == 200, body

    p_del = {"action": "DELETE", "order_no": "AK-2001"}
    raw_del = json.dumps(p_del).encode("utf-8")
    st_del, body_del = ingest_inbound_api_request(
        eng, api_code, "POST", raw_del, _sign_headers(eng, api_code, raw_del, "hd-del-1")
    )
    assert st_del == 200, body_del
    assert body_del["deleted"] == 2

    with eng.connect() as conn:
        assert conn.execute(text('SELECT COUNT(*) FROM "RECON_DS_AK_ORDER" WHERE "ORDER_NO" = \'AK-2001\'')).scalar_one() == 0
        assert conn.execute(text('SELECT COUNT(*) FROM "RECON_DS_AK_ORDER_LINE"')).scalar_one() == 0

    # preview_inbound_visual_mapper works for VIEWER (read-only) and shows simulated __ID propagation
    prev = preview_inbound_visual_mapper(
        env["viewer"],
        payload=p_ins,
        targets=[
            {
                "step_order": 1,
                "target_name": "Master",
                "target_dataset_id": env["master_ds_id"],
                "records_path": "$",
                "write_action_default": "INSERT",
                "business_key_cols": ["ORDER_NO"],
                "field_mapping": {
                    "ORDER_NO": "$.order_no",
                    "ORDER_UUID": {"source": "AUTO_KEY", "auto_key_kind": "UUIDV7", "write_on": "INSERT_ONLY"},
                    "SOURCE_SYS": {"source": "CONSTANT", "value": "ERP_SIM"},
                },
            },
            {
                "step_order": 2,
                "target_name": "Detail",
                "target_dataset_id": env["detail_ds_id"],
                "records_path": "$.lines[*]",
                "write_action_default": "REPLACE_BY_PARENT_KEY",
                "parent_key_cols": ["ORDER_ID"],
                "field_mapping": {
                    "ORDER_ID": {"source": "PARENT_REF", "parent_ref": "$parent.__ID"},
                    "LINE_NO": "$.line_no",
                    "SKU": "$.sku",
                    "LINE_TOTAL": {"source": "EXPR", "expr": "round(qty * unit_price, 2)"},
                },
            },
        ],
        engine=eng,
    )
    assert prev.ok and prev.data is not None, prev
    assert prev.data["valid"] is True
    assert prev.data["targets"][0]["sample_rows"][0]["__ID"] == "[Tự sinh #1]"
    assert prev.data["targets"][1]["sample_rows"][0]["ORDER_ID"] == "[Tự sinh #1]"
    assert Decimal(str(prev.data["targets"][1]["sample_rows"][0]["LINE_TOTAL"])) == Decimal("20.00")
    # Zero rows committed to DB!
    with eng.connect() as conn:
        assert conn.execute(text('SELECT COUNT(*) FROM "RECON_DS_AK_ORDER"')).scalar_one() == 0


def test_atomic_rollback_on_detail_failure_whitespace_key_and_preview_rbac(env: dict[str, Any]) -> None:
    """Ponytail #4 & #9: Rollback nguyên tử khi Detail lỗi, trim khóa Master khi nối $parent.__ID, và chặn RBAC preview."""
    eng: sa.Engine = env["engine"]

    # 1. RBAC denial on preview_inbound_visual_mapper for user without 'inbound_apis' permission
    no_perm_ctx = Ctx(user_id=9999, username="no_perm_u", full_name="No Perm", roles=["NO_SUCH_ROLE"])
    denied = preview_inbound_visual_mapper(
        no_perm_ctx,
        payload={"order_no": "X-1"},
        validation_rules={"records_path": "$", "fields": []},
        targets=[],
        engine=eng,
    )
    assert denied.ok is False
    assert denied.code == "FORBIDDEN"

    # 2. Atomic rollback: Master succeeds, Detail fails due to EXPR division-by-zero -> Master MUST rollback to 0 rows
    api_rb = "AK_ROLLBACK_API"
    rb_res = create_inbound_api(
        env["admin"],
        {
            "code": api_rb,
            "name": "Rollback Test API",
            "execution_mode": "SYNC",
            "auth_type": "HMAC_SHA256",
            "delete_policy": "SOFT_DELETE",
            "allowed_methods": ["POST"],
            "action_mode_config": {"mode": "PAYLOAD_FIELD", "action_field": "action", "default_action": "INSERT"},
            "targets": [
                {
                    "step_order": 1,
                    "target_name": "Master",
                    "target_dataset_id": env["master_ds_id"],
                    "records_path": "$",
                    "write_action_default": "ACTION_DRIVEN",
                    "business_key_cols": ["ORDER_NO"],
                    "field_mapping": {
                        "ORDER_NO": {"source": "PAYLOAD", "path": "order_no"},
                        "CUSTOMER_NAME": {"source": "PAYLOAD", "path": "customer_name"},
                        "STATUS": {"source": "CONSTANT", "value": "NEW"},
                    },
                },
                {
                    "step_order": 2,
                    "target_name": "Detail Fail",
                    "target_dataset_id": env["detail_ds_id"],
                    "records_path": "$.lines[*]",
                    "write_action_default": "REPLACE_BY_PARENT_KEY",
                    "business_key_cols": ["ORDER_ID", "LINE_NO"],
                    "parent_key_cols": ["ORDER_ID"],
                    "field_mapping": {
                        "ORDER_ID": {"source": "PARENT_REF", "parent_ref": "$parent.__ID"},
                        "LINE_NO": {"source": "PAYLOAD", "path": "line_no"},
                        "SKU": {"source": "PAYLOAD", "path": "sku"},
                        "QTY": {"source": "PAYLOAD", "path": "qty"},
                        "UNIT_PRICE": {"source": "PAYLOAD", "path": "unit_price"},
                        "LINE_TOTAL": {"source": "EXPR", "expr": "qty / unit_price"},
                    },
                },
            ],
        },
        engine=eng,
    )
    assert rb_res.ok and rb_res.data is not None
    toggle_inbound_api_active(env["admin"], int(rb_res.data["id"]), True, engine=eng)

    bad_detail_payload = {
        "action": "INSERT",
        "order_no": "AK-RB-001",
        "customer_name": "Must Rollback",
        "lines": [{"line_no": 1, "sku": "SKU-Z", "qty": "10", "unit_price": "0"}],
    }
    raw_rb = json.dumps(bad_detail_payload).encode("utf-8")
    st_rb, _ = ingest_inbound_api_request(
        eng, api_rb, "POST", raw_rb, _sign_headers(eng, api_rb, raw_rb, "rb-1")
    )
    assert st_rb == 422
    with eng.connect() as conn:
        rb_master_cnt = conn.execute(
            text('SELECT COUNT(*) FROM "RECON_DS_AK_ORDER" WHERE "ORDER_NO" = \'AK-RB-001\'')
        ).scalar_one()
    assert int(rb_master_cnt) == 0

    # 3. Ponytail #4: Master business key with leading/trailing spaces still resolves $parent.__ID & Cascade DELETE
    ws_payload = {
        "action": "INSERT",
        "order_no": "  AK-WS-001  ",
        "customer_name": "Whitespace Key Co",
        "lines": [{"line_no": 1, "sku": "SKU-WS", "qty": "4", "unit_price": "2"}],
    }
    raw_ws = json.dumps(ws_payload).encode("utf-8")
    st_ws, body_ws = ingest_inbound_api_request(
        eng, api_rb, "POST", raw_ws, _sign_headers(eng, api_rb, raw_ws, "ws-ins-1")
    )
    assert st_ws == 200, body_ws
    with eng.connect() as conn:
        m_ws_id = int(
            conn.execute(
                text('SELECT "__ID" FROM "RECON_DS_AK_ORDER" WHERE "ORDER_NO" = \'AK-WS-001\'')
            ).scalar_one()
        )
        d_ws_oid = int(
            conn.execute(
                text('SELECT "ORDER_ID" FROM "RECON_DS_AK_ORDER_LINE" WHERE "SKU" = \'SKU-WS\'')
            ).scalar_one()
        )
    assert d_ws_oid == m_ws_id

    raw_ws_del = json.dumps({"action": "DELETE", "order_no": "  AK-WS-001  "}).encode("utf-8")
    st_ws_del, body_ws_del = ingest_inbound_api_request(
        eng, api_rb, "POST", raw_ws_del, _sign_headers(eng, api_rb, raw_ws_del, "ws-del-1")
    )
    assert st_ws_del == 200, body_ws_del
    assert body_ws_del["deleted"] == 2


def test_custom_response_templates_per_method_and_outcome_end_to_end(
    env: dict[str, Any],
) -> None:
    """Kiểm chứng tùy biến Response theo từng API × Method × Outcome (POST 201, PUT 200, DELETE 200, 409, 422, DUPLICATE & Live Preview)."""
    eng = env["engine"]
    admin_ctx = env["admin"]
    ds_master_id = env["master_ds_id"]
    ds_detail_id = env["detail_ds_id"]

    api_code = "AK_CUSTOM_RESP_API"
    resp_templates = {
        "POST:SUCCESS": {
            "http_status": 201,
            "headers": {"X-Order-Id": "{{$master[0].__ID}}", "X-Order-No": "{{$request.order_no}}"},
            "body_template": {
                "responseCode": "00",
                "message": "Tạo đơn {{$request.order_no}} thành công",
                "data": {
                    "id": "{{$master[0].__ID}}",
                    "order_uuid": "{{$master[0].ORDER_UUID}}",
                    "lines_created": "{{$targets[1].inserted}}",
                },
            },
        },
        "PUT:SUCCESS": {
            "http_status": 200,
            "body_template": {
                "responseCode": "00",
                "mode": "UPDATED",
                "order_no": "{{$request.order_no}}",
                "updated_rows": "{{$result.updated}}",
            },
        },
        "DELETE:SUCCESS": {
            "http_status": 200,
            "body_template": {
                "responseCode": "00",
                "mode": "DELETED",
                "deleted_rows": "{{$result.deleted}}",
                "deleted_id": "{{$master[0].__ID}}",
                "deleted_uuid": "{{$master[0].ORDER_UUID}}",
            },
        },
        "POST:CONFLICT": {
            "http_status": 409,
            "body_template": {
                "responseCode": "E409",
                "reason": "{{$error.message}}",
            },
        },
        "POST:DUPLICATE": {
            "http_status": 200,
            "body_template": {
                "responseCode": "DUP",
                "duplicate": "{{$result.duplicate}}",
                "log_id": "{{$result.log_id}}",
            },
        },
        "*:VALIDATION_FAILED": {
            "http_status": 422,
            "body_template": {
                "responseCode": "E422",
                "error_count_msg": "{{$error.message}}",
                "details": "{{$error.errors}}",
            },
        },
    }
    post_action_cfg = {
        "emit_outbound_event": False,
        "response_templates": resp_templates,
    }
    targets_cfg = [
        {
            "step_order": 1,
            "target_name": "Master",
            "target_dataset_id": ds_master_id,
            "records_path": "$",
            "write_action_default": "ACTION_DRIVEN",
            "business_key_cols": ["ORDER_NO"],
            "field_mapping": {
                "ORDER_NO": {"source": "PAYLOAD", "path": "order_no"},
                "ORDER_UUID": {"source": "AUTO_KEY", "auto_key_kind": "UUIDV7", "write_on": "INSERT_ONLY"},
                "CUSTOMER_NAME": {"source": "PAYLOAD", "path": "customer_name", "missing_policy": "KEEP_OLD"},
            },
        },
        {
            "step_order": 2,
            "target_name": "Detail",
            "target_dataset_id": ds_detail_id,
            "records_path": "$.lines[*]",
            "write_action_default": "REPLACE_BY_PARENT_KEY",
            "business_key_cols": ["ORDER_ID", "LINE_NO"],
            "parent_key_cols": ["ORDER_ID"],
            "field_mapping": {
                "ORDER_ID": {"source": "PARENT_REF", "parent_ref": "$parent.__ID"},
                "LINE_NO": {"source": "PAYLOAD", "path": "line_no"},
                "SKU": {"source": "PAYLOAD", "path": "sku"},
                "QTY": {"source": "PAYLOAD", "path": "qty"},
                "UNIT_PRICE": {"source": "PAYLOAD", "path": "unit_price"},
                "LINE_TOTAL": {"source": "EXPR", "expr": "round(qty * unit_price, 2)"},
            },
        },
    ]
    rules_cfg = {
        "records_path": "$",
        "fields": [{"field": "order_no", "required": True, "message": "Thiếu mã đơn"}],
    }
    created = create_inbound_api(
        admin_ctx,
        {
            "code": api_code,
            "name": "API Custom Response",
            "allowed_methods": ["POST", "PUT", "DELETE"],
            "auth_type": "HMAC_SHA256",
            "action_mode_config": {"mode": "HTTP_METHOD", "method_map": {"POST": "INSERT", "PUT": "UPDATE", "DELETE": "DELETE"}},
            "validation_rules": rules_cfg,
            "post_action_config": post_action_cfg,
            "targets": targets_cfg,
        },
        engine=eng,
    )
    assert created.ok, created
    api_id = int(created.data["id"])
    tog = toggle_inbound_api_active(admin_ctx, api_id, True, engine=eng)
    assert tog.ok

    # 1. Live Preview mô phỏng trả đúng HTTP 201 + custom body & headers
    payload_post = {
        "order_no": "CR-2026-001",
        "customer_name": "Custom Corp",
        "lines": [{"line_no": 1, "sku": "SKU-C1", "qty": 2, "unit_price": "500"}],
    }
    prev_res = preview_inbound_visual_mapper(
        admin_ctx,
        payload=payload_post,
        validation_rules=rules_cfg,
        targets=targets_cfg,
        action_mode_config={"mode": "HTTP_METHOD", "method_map": {"POST": "INSERT", "PUT": "UPDATE", "DELETE": "DELETE"}},
        post_action_config=post_action_cfg,
        http_method="POST",
        api_code=api_code,
        engine=eng,
    )
    assert prev_res.ok, prev_res
    sim_resp = prev_res.data["simulated_response"]
    assert sim_resp["http_status"] == 201
    assert sim_resp["matched_key"] == "POST:SUCCESS"
    assert sim_resp["body"]["responseCode"] == "00"
    assert sim_resp["body"]["data"]["lines_created"] == 1
    assert sim_resp["headers"]["X-Order-No"] == "CR-2026-001"

    # 2. POST thật -> HTTP 201 + custom headers + real DB __ID & ORDER_UUID
    raw_post = json.dumps(payload_post).encode("utf-8")
    st_p, body_p, hdrs_p = ingest_inbound_api_request_with_headers(
        eng, api_code, "POST", raw_post, _sign_headers(eng, api_code, raw_post, "cr-post-1")
    )
    assert st_p == 201, body_p
    assert body_p["responseCode"] == "00"
    assert isinstance(body_p["data"]["id"], int) and body_p["data"]["id"] > 0
    assert body_p["data"]["order_uuid"]
    assert body_p["data"]["lines_created"] == 1
    assert hdrs_p["X-Order-Id"] == str(body_p["data"]["id"])
    assert hdrs_p["X-Order-No"] == "CR-2026-001"

    # 3. Gửi trùng Idempotency-Key -> POST:DUPLICATE
    st_dup, body_dup, _ = ingest_inbound_api_request_with_headers(
        eng, api_code, "POST", raw_post, _sign_headers(eng, api_code, raw_post, "cr-post-1")
    )
    assert st_dup == 200 and body_dup["responseCode"] == "DUP" and body_dup["duplicate"] is True

    # 4. Gửi trùng khóa nghiệp vụ (POST INSERT) -> POST:CONFLICT 409
    st_409, body_409, _ = ingest_inbound_api_request_with_headers(
        eng, api_code, "POST", raw_post, _sign_headers(eng, api_code, raw_post, "cr-post-conflict")
    )
    assert st_409 == 409 and body_409["responseCode"] == "E409"

    # 5. PUT -> PUT:SUCCESS 200 (khác hoàn toàn format POST)
    raw_put = json.dumps({"order_no": "CR-2026-001", "customer_name": "Updated Corp"}).encode("utf-8")
    st_u, body_u, _ = ingest_inbound_api_request_with_headers(
        eng, api_code, "PUT", raw_put, _sign_headers(eng, api_code, raw_put, "cr-put-1")
    )
    assert st_u == 200 and body_u == {
        "responseCode": "00",
        "mode": "UPDATED",
        "order_no": "CR-2026-001",
        "updated_rows": 1,
    }

    # 6. DELETE -> DELETE:SUCCESS 200 (xóa cascade Master + Detail, giữ đủ $master[0].__ID & ORDER_UUID)
    raw_del = json.dumps({"order_no": "CR-2026-001"}).encode("utf-8")
    st_d, body_d, _ = ingest_inbound_api_request_with_headers(
        eng, api_code, "DELETE", raw_del, _sign_headers(eng, api_code, raw_del, "cr-del-1")
    )
    assert st_d == 200 and body_d == {
        "responseCode": "00",
        "mode": "DELETED",
        "deleted_rows": 2,
        "deleted_id": body_p["data"]["id"],
        "deleted_uuid": body_p["data"]["order_uuid"],
    }

    # 7. Thiếu order_no -> *:VALIDATION_FAILED 422 custom format
    raw_bad = json.dumps({"customer_name": "No Order No"}).encode("utf-8")
    st_422, body_422, _ = ingest_inbound_api_request_with_headers(
        eng, api_code, "POST", raw_bad, _sign_headers(eng, api_code, raw_bad, "cr-422-1")
    )
    assert st_422 == 422 and body_422["responseCode"] == "E422" and len(body_422["details"]) == 1
