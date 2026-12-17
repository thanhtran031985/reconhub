"""Unit tests cho Bước 1 Task 1016 — Sample JSON Tree, Blueprint Registry O2C/P2P, Service bổ trợ & Live Send."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from app.core.auth import hash_password
from app.core.context import Ctx
from app.core.crypto import decrypt_secret
from app.core.time import utc_now_naive
from app.db.metadata import (
    recon_audit_log,
    recon_dataset,
    recon_inbound_api,
    recon_inbound_api_log,
    recon_lookup_code,
    recon_lookup_type,
    recon_role,
    recon_role_menu,
    recon_user,
    recon_user_role,
)
from app.engine.json_extract import extract_sample_field_tree
from app.engine.webhook_sig import sign_webhook_payload, verify_webhook_hmac
from app.schemas.errors import ErrorCode
from app.schemas.inbound_api import AuthType, InboundApiUpdate
from app.services import lookup as lookup_service
from app.services.inbound_api import (
    _MAX_LOG_PREVIEW_BYTES,
    dry_run_inbound_api,
    get_inbound_api,
    get_inbound_log_detail,
    ingest_inbound_api_request,
    issue_inbound_oauth2_token,
    list_inbound_apis,
    list_inbound_logs,
    list_inbound_studio_metadata,
    replay_inbound_log,
    send_live_inbound_api_test,
    toggle_inbound_api_active,
    update_inbound_api,
)
from app.services.inbound_api_blueprints import (
    get_sample_payloads_for_api,
    install_inbound_blueprints,
    list_inbound_blueprints,
)
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache


def _alembic_cfg(db_path: Path) -> Config:
    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def _seed_roles_and_users(eng: sa.Engine) -> dict[str, Ctx]:
    now = utc_now_naive()
    ctxs: dict[str, Ctx] = {}
    with eng.begin() as conn:
        role_ids: dict[str, int] = {}
        for rcode, rname in (
            ("ADMIN", "Admin"),
            ("TEMPLATE_OWNER", "Template Owner"),
            ("OPERATOR", "Operator"),
            ("VIEWER", "Viewer"),
        ):
            existing = conn.execute(
                sa.select(recon_role.c.ID).where(recon_role.c.CODE == rcode)
            ).scalar_one_or_none()
            if existing is None:
                res = conn.execute(
                    recon_role.insert().values(
                        CODE=rcode,
                        NAME=rname,
                        IS_SYSTEM="Y" if rcode == "ADMIN" else "N",
                        IS_ACTIVE="Y",
                        CREATED_BY="system",
                        CREATED_AT=now,
                        UPDATED_BY="system",
                        UPDATED_AT=now,
                    )
                )
                assert res.inserted_primary_key is not None
                role_ids[rcode] = int(res.inserted_primary_key[0])
            else:
                role_ids[rcode] = int(existing)

        for rcode in ("TEMPLATE_OWNER", "OPERATOR", "VIEWER"):
            exists_rm = conn.execute(
                sa.select(recon_role_menu.c.ROLE_ID).where(
                    recon_role_menu.c.ROLE_ID == role_ids[rcode],
                    recon_role_menu.c.MENU_CODE == "inbound_apis",
                )
            ).scalar_one_or_none()
            if exists_rm is None:
                conn.execute(
                    recon_role_menu.insert().values(
                        ROLE_ID=role_ids[rcode],
                        MENU_CODE="inbound_apis",
                        GRANTED_BY="system",
                        GRANTED_AT=now,
                    )
                )

        for uname, rcode in (
            ("bp_admin", "ADMIN"),
            ("bp_owner", "TEMPLATE_OWNER"),
            ("bp_operator", "OPERATOR"),
            ("bp_viewer", "VIEWER"),
        ):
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
                assert ures.inserted_primary_key is not None
                uid = int(ures.inserted_primary_key[0])
            else:
                uid = int(u)
            ur = conn.execute(
                sa.select(recon_user_role.c.USER_ID).where(
                    recon_user_role.c.USER_ID == uid,
                    recon_user_role.c.ROLE_ID == role_ids[rcode],
                )
            ).scalar_one_or_none()
            if ur is None:
                conn.execute(
                    recon_user_role.insert().values(
                        USER_ID=uid,
                        ROLE_ID=role_ids[rcode],
                        CREATED_AT=now,
                    )
                )
            ctxs[rcode] = Ctx(user_id=uid, username=uname, full_name=uname.title(), roles=[rcode])
    return ctxs


@pytest.fixture()
def studio_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    db_path = tmp_path / "studio_bp.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_DB_URL", f"sqlite:///{db_path.as_posix()}")

    from app.core.config import get_settings
    from app.db.engine import dispose_db_engines, get_db_engine

    get_settings.cache_clear()
    dispose_db_engines()
    clear_perm_cache()
    command.upgrade(_alembic_cfg(db_path), "head")
    eng = get_db_engine()
    sync_from_code(eng)
    ctxs = _seed_roles_and_users(eng)
    clear_perm_cache()

    try:
        yield {
            "engine": eng,
            "ctxs": ctxs,
            "storage_dir": storage_dir,
        }
    finally:
        clear_perm_cache()
        dispose_db_engines()
        get_settings.cache_clear()


def _get_api_row_and_secret(eng: sa.Engine, api_code: str) -> tuple[dict[str, Any], str]:
    with eng.connect() as conn:
        row = (
            conn.execute(sa.select(recon_inbound_api).where(recon_inbound_api.c.CODE == api_code))
            .mappings()
            .one()
        )
    secret = decrypt_secret(str(row["SECRET_ENC"]))
    return dict(row), secret


def _make_auth_headers(eng: sa.Engine, api_code: str, raw_body: bytes, idemp_key: str) -> dict[str, str]:
    row, secret = _get_api_row_and_secret(eng, api_code)
    auth_type = str(row["AUTH_TYPE"])
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Idempotency-Key": idemp_key,
    }
    if auth_type == "HMAC_SHA256":
        ts = int(time.time())
        headers[str(row["SIGNATURE_HEADER"])] = sign_webhook_payload(secret, ts, raw_body)
        headers[str(row["TIMESTAMP_HEADER"])] = str(ts)
    elif auth_type == "BEARER_TOKEN":
        headers["Authorization"] = f"Bearer {secret}"
    elif auth_type == "API_KEY":
        headers[str(row["API_KEY_HEADER"])] = secret
    elif auth_type == "OAUTH2_CLIENT_CREDENTIALS":
        st, tok = issue_inbound_oauth2_token(
            eng,
            client_id=str(row["OAUTH_CLIENT_ID"]),
            client_secret=secret,
            requested_scope=str(row["OAUTH_SCOPE"] or "") or None,
            api_code=api_code,
        )
        assert st == 200, tok
        headers["Authorization"] = f"Bearer {tok['access_token']}"
    return headers


# ---------------------------------------------------------------------------
# 1. Sample Field Tree Extraction Tests
# ---------------------------------------------------------------------------


class TestExtractSampleFieldTree:
    def test_extracts_root_nested_and_array_targets(self) -> None:
        raw = json.dumps(
            {
                "order_no": "SO-001",
                "order_date": "2026-12-10",
                "is_urgent": True,
                "total_amount": 250.45,
                "customer": {"code": "CUS-01", "name": "Minh Phat"},
                "tags": ["vip", "fast"],
                "lines": [
                    {"line_no": 1, "sku": "SKU-A", "qty": 2, "unit_price": 100.10},
                    {"line_no": 2, "sku": "SKU-B", "qty": 1, "unit_price": 50.25, "note": "fragile"},
                ],
            }
        )
        tree = extract_sample_field_tree(raw)
        assert tree["root_records_path"] == "$"
        root_by_path = {f["path"]: f for f in tree["root_fields"]}
        assert root_by_path["order_no"]["value_type"] == "string"
        assert root_by_path["order_date"]["value_type"] == "date"
        assert root_by_path["is_urgent"]["value_type"] == "boolean"
        assert root_by_path["total_amount"]["value_type"] == "number"
        assert root_by_path["customer.code"]["sample_preview"] == "CUS-01"
        assert root_by_path["tags"]["value_type"] == "array"

        assert len(tree["array_targets"]) == 1
        arr = tree["array_targets"][0]
        assert arr["records_path"] == "$.lines[*]"
        assert arr["field_name"] == "lines"
        child_paths = {f["path"]: f["value_type"] for f in arr["fields"]}
        assert child_paths["line_no"] == "integer"
        assert child_paths["sku"] == "string"
        assert child_paths["note"] == "string"

        assert "order_no" in tree["all_paths"]
        assert "customer.code" in tree["all_paths"]
        assert "lines[].sku" in tree["all_paths"]
        assert "lines[].line_no" in tree["all_paths"]

    def test_root_array_of_objects(self) -> None:
        tree = extract_sample_field_tree([{"id": 1, "code": "A"}, {"id": 2, "extra": "X"}])
        assert tree["root_records_path"] == "$[*]"
        paths = [f["path"] for f in tree["root_fields"]]
        assert "id" in paths and "code" in paths and "extra" in paths

    def test_rejects_invalid_json_and_non_objects(self) -> None:
        with pytest.raises(ValueError):
            extract_sample_field_tree("{bad json")
        with pytest.raises(ValueError):
            extract_sample_field_tree('"just a string"')
        with pytest.raises(ValueError):
            extract_sample_field_tree([1, 2, 3])
        with pytest.raises(ValueError):
            extract_sample_field_tree([])

    def test_enforces_max_depth_and_max_nodes(self) -> None:
        deep = {"a": {"b": {"c": {"d": "leaf"}}}}
        tree_depth = extract_sample_field_tree(deep, max_depth=2)
        assert tree_depth["root_fields"][0]["path"] == "a.b"
        assert tree_depth["root_fields"][0]["value_type"] == "object"

        wide = {f"f_{i}": i for i in range(50)}
        tree_nodes = extract_sample_field_tree(wide, max_nodes=10)
        assert len(tree_nodes["root_fields"]) == 10
        assert tree_nodes["truncated"] is True


# ---------------------------------------------------------------------------
# 2. Blueprint Registry & Idempotent Installer Tests
# ---------------------------------------------------------------------------


class TestInboundBlueprints:
    def test_list_blueprints_and_presets(self) -> None:
        bps = list_inbound_blueprints()
        by_code = {b["code"]: b for b in bps}
        assert set(by_code.keys()) == {"O2C", "P2P"}
        assert by_code["O2C"]["datasets_count"] == 6
        assert by_code["O2C"]["apis_count"] == 4
        assert set(by_code["O2C"]["auth_types"]) == {
            "HMAC_SHA256",
            "BEARER_TOKEN",
            "API_KEY",
            "OAUTH2_CLIENT_CREDENTIALS",
        }
        assert by_code["P2P"]["datasets_count"] == 6
        assert by_code["P2P"]["apis_count"] == 4
        assert set(by_code["P2P"]["auth_types"]) == {
            "HMAC_SHA256",
            "BEARER_TOKEN",
            "API_KEY",
            "OAUTH2_CLIENT_CREDENTIALS",
        }

        for api_code in by_code["O2C"]["api_codes"] + by_code["P2P"]["api_codes"]:
            presets = get_sample_payloads_for_api(api_code)
            assert len(presets) >= 4
            assert all({"key", "label", "http_method", "description", "payload"} <= set(p.keys()) for p in presets)

        fallback = get_sample_payloads_for_api("CUSTOM_USER_API")
        assert len(fallback) >= 3

    def test_install_rbac_and_idempotency_and_zero_secret(self, studio_env: dict[str, Any]) -> None:
        eng: sa.Engine = studio_env["engine"]
        ctxs: dict[str, Ctx] = studio_env["ctxs"]

        # RBAC: VIEWER và OPERATOR bị từ chối
        for denied_role in ("VIEWER", "OPERATOR"):
            res_denied = install_inbound_blueprints(ctxs[denied_role], ["O2C"], engine=eng)
            assert not res_denied.ok and res_denied.code == ErrorCode.FORBIDDEN

        # Validation: rỗng hoặc mã không hợp lệ
        assert install_inbound_blueprints(ctxs["ADMIN"], [], engine=eng).code == ErrorCode.VALIDATION_ERROR
        assert install_inbound_blueprints(ctxs["ADMIN"], ["UNKNOWN_BP"], engine=eng).code == ErrorCode.VALIDATION_ERROR

        # Lần 1: TEMPLATE_OWNER cài cả O2C + P2P -> 12 dataset, 8 API, 6 lookup types, ZERO secret
        res1 = install_inbound_blueprints(ctxs["TEMPLATE_OWNER"], ["O2C", "P2P"], engine=eng)
        assert res1.ok and res1.data is not None, res1.message
        d1 = res1.data
        assert d1["counts"]["datasets_created"] == 12
        assert d1["counts"]["datasets_skipped"] == 0
        assert d1["counts"]["apis_created"] == 8
        assert d1["counts"]["apis_skipped"] == 0
        assert d1["counts"]["lookups_created"] == 6

        serialized = json.dumps(d1, ensure_ascii=False)
        assert "plain_secret" not in serialized
        assert "inbsec_" not in serialized

        # Kiểm tra bảng vật lý & audit log
        with eng.connect() as conn:
            assert conn.execute(sa.select(sa.func.count(recon_dataset.c.ID))).scalar_one() == 12
            assert conn.execute(sa.select(sa.func.count(recon_inbound_api.c.ID))).scalar_one() == 8
            audit_cnt = conn.execute(
                sa.select(sa.func.count(recon_audit_log.c.ID)).where(
                    recon_audit_log.c.ACTION == "INBOUND_BLUEPRINT_INSTALL"
                )
            ).scalar_one()
            assert int(audit_cnt or 0) == 1

        # Lần 2: 100% idempotent (0 created, toàn bộ skipped, không trùng dòng)
        res2 = install_inbound_blueprints(ctxs["ADMIN"], ["O2C", "P2P"], engine=eng)
        assert res2.ok and res2.data is not None, res2.message
        d2 = res2.data
        assert d2["counts"]["datasets_created"] == 0
        assert d2["counts"]["datasets_skipped"] == 12
        assert d2["counts"]["apis_created"] == 0
        assert d2["counts"]["apis_skipped"] == 8
        assert d2["counts"]["lookups_created"] == 0
        assert d2["counts"]["lookups_skipped"] == 6

        with eng.connect() as conn:
            assert conn.execute(sa.select(sa.func.count(recon_dataset.c.ID))).scalar_one() == 12
            assert conn.execute(sa.select(sa.func.count(recon_inbound_api.c.ID))).scalar_one() == 8
            assert (
                conn.execute(
                    sa.select(sa.func.count(recon_lookup_type.c.LOOKUP_TYPE)).where(
                        recon_lookup_type.c.LOOKUP_TYPE.like("O2C_%") | recon_lookup_type.c.LOOKUP_TYPE.like("P2P_%")
                    )
                ).scalar_one()
                == 6
            )

    def test_install_clears_lookup_cache_when_only_missing_code_inserted(
        self,
        studio_env: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        eng: sa.Engine = studio_env["engine"]
        ctxs: dict[str, Ctx] = studio_env["ctxs"]

        # Cài sẵn đủ 3 loại Lookup của O2C nhưng thiếu 1 mã trong O2C_CURRENCY
        assert install_inbound_blueprints(ctxs["ADMIN"], ["O2C"], engine=eng).ok
        with eng.begin() as conn:
            conn.execute(
                sa.delete(recon_lookup_code).where(
                    recon_lookup_code.c.LOOKUP_TYPE == "O2C_CURRENCY",
                    recon_lookup_code.c.LOOKUP_CODE == "EUR",
                )
            )

        clear_calls = 0
        orig_clear = lookup_service._clear_cache

        def _spy_clear() -> None:
            nonlocal clear_calls
            clear_calls += 1
            orig_clear()

        monkeypatch.setattr(lookup_service, "_clear_cache", _spy_clear)

        res = install_inbound_blueprints(ctxs["ADMIN"], ["O2C"], engine=eng)
        assert res.ok and res.data is not None
        assert res.data["counts"]["lookups_created"] == 0
        assert clear_calls == 1
        with eng.connect() as conn:
            eur = conn.execute(
                sa.select(recon_lookup_code.c.LOOKUP_CODE).where(
                    recon_lookup_code.c.LOOKUP_TYPE == "O2C_CURRENCY",
                    recon_lookup_code.c.LOOKUP_CODE == "EUR",
                )
            ).scalar_one_or_none()
            assert eur == "EUR"


# ---------------------------------------------------------------------------
# 3. End-to-End Engine Verification for O2C & P2P Sample Payloads
# ---------------------------------------------------------------------------


class TestBlueprintPayloadsThroughEngine:
    def test_o2c_and_p2p_sample_payloads_end_to_end(self, studio_env: dict[str, Any]) -> None:
        eng: sa.Engine = studio_env["engine"]
        ctxs: dict[str, Ctx] = studio_env["ctxs"]

        inst = install_inbound_blueprints(ctxs["ADMIN"], ["O2C", "P2P"], engine=eng)
        assert inst.ok, inst.message

        # Lấy map API code -> id
        with eng.connect() as conn:
            api_ids = {
                str(r["CODE"]): int(r["ID"])
                for r in conn.execute(sa.select(recon_inbound_api.c.ID, recon_inbound_api.c.CODE)).mappings().all()
            }

        def _preset(code: str, key: str) -> dict[str, Any]:
            return next(p for p in get_sample_payloads_for_api(code) if p["key"] == key)

        # RBAC Dry-run: OPERATOR được phép, VIEWER bị từ chối
        o2c_order_valid = _preset("O2C_ORDER_API", "valid_create")["payload"]
        assert dry_run_inbound_api(ctxs["VIEWER"], api_ids["O2C_ORDER_API"], o2c_order_valid, engine=eng).code == ErrorCode.FORBIDDEN
        dr_op = dry_run_inbound_api(ctxs["OPERATOR"], api_ids["O2C_ORDER_API"], o2c_order_valid, engine=eng)
        assert dr_op.ok and dr_op.data is not None
        assert dr_op.data["valid"] is True
        assert dr_op.data["total_would_insert"] == 3

        # --- O2C FLOW ---
        # 1. O2C Order + Lines -> 200
        raw_ord = json.dumps(o2c_order_valid).encode("utf-8")
        st, body = ingest_inbound_api_request(
            eng, "O2C_ORDER_API", "POST", raw_ord, _make_auth_headers(eng, "O2C_ORDER_API", raw_ord, "o2c-ord-1")
        )
        assert st == 200, body
        assert body["inserted"] == 3

        # Invalid O2C Order sum + missing cancel_reason -> 422
        raw_ord_bad = json.dumps(_preset("O2C_ORDER_API", "invalid_sum")["payload"]).encode("utf-8")
        st_bad, body_bad = ingest_inbound_api_request(
            eng, "O2C_ORDER_API", "POST", raw_ord_bad, _make_auth_headers(eng, "O2C_ORDER_API", raw_ord_bad, "o2c-ord-bad")
        )
        assert st_bad == 422
        bad_codes = {e["rule_code"] for e in body_bad["errors"]}
        assert "CROSS_FIELD" in bad_codes and "CONDITIONAL_REQUIRED" in bad_codes

        # 2. O2C Shipment (ASYNC) -> 202; invalid parent order -> 422
        raw_shp = json.dumps(_preset("O2C_SHIPMENT_API", "valid_create")["payload"]).encode("utf-8")
        st_shp, body_shp = ingest_inbound_api_request(
            eng, "O2C_SHIPMENT_API", "POST", raw_shp, _make_auth_headers(eng, "O2C_SHIPMENT_API", raw_shp, "o2c-shp-1")
        )
        assert st_shp == 202, body_shp

        raw_shp_bad = json.dumps(_preset("O2C_SHIPMENT_API", "invalid_parent")["payload"]).encode("utf-8")
        st_shp_bad, body_shp_bad = ingest_inbound_api_request(
            eng, "O2C_SHIPMENT_API", "POST", raw_shp_bad, _make_auth_headers(eng, "O2C_SHIPMENT_API", raw_shp_bad, "o2c-shp-bad")
        )
        assert st_shp_bad == 422
        assert body_shp_bad["errors"][0]["rule_code"] == "REFERENTIAL_NOT_FOUND"

        # 3. O2C Invoice + Lines -> 200
        raw_inv = json.dumps(_preset("O2C_INVOICE_API", "valid_create")["payload"]).encode("utf-8")
        st_inv, body_inv = ingest_inbound_api_request(
            eng, "O2C_INVOICE_API", "POST", raw_inv, _make_auth_headers(eng, "O2C_INVOICE_API", raw_inv, "o2c-inv-1")
        )
        assert st_inv == 200, body_inv
        assert body_inv["inserted"] == 3

        # 4. O2C Payment (OAuth2) -> 200
        raw_pay = json.dumps(_preset("O2C_PAYMENT_API", "valid_create")["payload"]).encode("utf-8")
        st_pay, body_pay = ingest_inbound_api_request(
            eng, "O2C_PAYMENT_API", "POST", raw_pay, _make_auth_headers(eng, "O2C_PAYMENT_API", raw_pay, "o2c-pay-1")
        )
        assert st_pay == 200, body_pay
        assert body_pay["inserted"] == 1

        # --- P2P FLOW ---
        # 1. P2P PO + Lines -> 200
        raw_po = json.dumps(_preset("P2P_PO_API", "valid_create")["payload"]).encode("utf-8")
        st_po, body_po = ingest_inbound_api_request(
            eng, "P2P_PO_API", "POST", raw_po, _make_auth_headers(eng, "P2P_PO_API", raw_po, "p2p-po-1")
        )
        assert st_po == 200, body_po
        assert body_po["inserted"] == 3

        # 2. P2P GRN (ASYNC) -> 202; invalid parent -> 422
        raw_grn = json.dumps(_preset("P2P_GRN_API", "valid_create")["payload"]).encode("utf-8")
        st_grn, body_grn = ingest_inbound_api_request(
            eng, "P2P_GRN_API", "POST", raw_grn, _make_auth_headers(eng, "P2P_GRN_API", raw_grn, "p2p-grn-1")
        )
        assert st_grn == 202, body_grn

        raw_grn_bad = json.dumps(_preset("P2P_GRN_API", "invalid_parent")["payload"]).encode("utf-8")
        st_grn_bad, body_grn_bad = ingest_inbound_api_request(
            eng, "P2P_GRN_API", "POST", raw_grn_bad, _make_auth_headers(eng, "P2P_GRN_API", raw_grn_bad, "p2p-grn-bad")
        )
        assert st_grn_bad == 422
        assert body_grn_bad["errors"][0]["rule_code"] == "REFERENTIAL_NOT_FOUND"

        # 3. P2P AP Invoice + Lines (USD with fx_rate) -> 200; invalid fx/sum -> 422
        raw_ap = json.dumps(_preset("P2P_AP_INVOICE_API", "valid_create")["payload"]).encode("utf-8")
        st_ap, body_ap = ingest_inbound_api_request(
            eng, "P2P_AP_INVOICE_API", "POST", raw_ap, _make_auth_headers(eng, "P2P_AP_INVOICE_API", raw_ap, "p2p-ap-1")
        )
        assert st_ap == 200, body_ap
        assert body_ap["inserted"] == 3

        raw_ap_bad = json.dumps(_preset("P2P_AP_INVOICE_API", "invalid_fx_and_sum")["payload"]).encode("utf-8")
        st_ap_bad, body_ap_bad = ingest_inbound_api_request(
            eng, "P2P_AP_INVOICE_API", "POST", raw_ap_bad, _make_auth_headers(eng, "P2P_AP_INVOICE_API", raw_ap_bad, "p2p-ap-bad")
        )
        assert st_ap_bad == 422
        ap_bad_codes = {e["rule_code"] for e in body_ap_bad["errors"]}
        assert "CONDITIONAL_REQUIRED" in ap_bad_codes and "CROSS_FIELD" in ap_bad_codes

        # 4. P2P Payment (OAuth2) -> 200
        raw_vpay = json.dumps(_preset("P2P_PAYMENT_API", "valid_create")["payload"]).encode("utf-8")
        st_vpay, body_vpay = ingest_inbound_api_request(
            eng, "P2P_PAYMENT_API", "POST", raw_vpay, _make_auth_headers(eng, "P2P_PAYMENT_API", raw_vpay, "p2p-pay-1")
        )
        assert st_vpay == 200, body_vpay
        assert body_vpay["inserted"] == 1

        # Replay RBAC: OPERATOR được phép replay log lỗi, VIEWER bị từ chối
        failed_log_id = int(body_shp_bad["log_id"])
        assert replay_inbound_log(ctxs["VIEWER"], failed_log_id, engine=eng).code == ErrorCode.FORBIDDEN
        rep_op = replay_inbound_log(ctxs["OPERATOR"], failed_log_id, process_now=False, engine=eng)
        assert rep_op.ok and rep_op.data is not None and rep_op.data["replayed"] is True


# ---------------------------------------------------------------------------
# 4. Studio Metadata, Log Filters & Log Detail Redaction/Overflow Tests
# ---------------------------------------------------------------------------


class TestStudioMetadataAndLogs:
    def test_studio_metadata_logs_filter_and_log_detail_overflow(self, studio_env: dict[str, Any]) -> None:
        eng: sa.Engine = studio_env["engine"]
        ctxs: dict[str, Ctx] = studio_env["ctxs"]

        assert install_inbound_blueprints(ctxs["ADMIN"], ["O2C"], engine=eng).ok

        # Metadata batched query (datasets + columns + lookup_types)
        meta_res = list_inbound_studio_metadata(ctxs["VIEWER"], engine=eng)
        assert meta_res.ok and meta_res.data is not None
        ds_by_code = {d["code"]: d for d in meta_res.data["datasets"]}
        assert "O2C_ORDER" in ds_by_code
        assert any(c["col_name"] == "ORDER_NO" and c["is_business_key"] for c in ds_by_code["O2C_ORDER"]["columns"])
        lt_codes = {lt["lookup_type"] for lt in meta_res.data["lookup_types"]}
        assert {"O2C_ORDER_STATUS", "O2C_CURRENCY", "O2C_PAYMENT_METHOD"} <= lt_codes

        # Tạo 2 log tại 2 mốc thời gian khác nhau (1 log nhỏ, 1 log tràn > 256 KB)
        t_old = datetime(2026, 12, 1, 10, 0, 0)
        t_new = datetime(2026, 12, 15, 10, 0, 0)
        small_payload = get_sample_payloads_for_api("O2C_ORDER_API")[0]["payload"]
        raw_small = json.dumps(small_payload).encode("utf-8")
        st1, b1 = ingest_inbound_api_request(
            eng,
            "O2C_ORDER_API",
            "POST",
            raw_small,
            _make_auth_headers(eng, "O2C_ORDER_API", raw_small, "log-old-1"),
            now=t_old,
        )
        assert st1 == 200

        big_payload = dict(small_payload, order_no="SO-2026-BIG", extra_metadata_blob="A" * 280_000)
        raw_big = json.dumps(big_payload).encode("utf-8")
        assert len(raw_big) > 256 * 1024
        st2, b2 = ingest_inbound_api_request(
            eng,
            "O2C_ORDER_API",
            "POST",
            raw_big,
            _make_auth_headers(eng, "O2C_ORDER_API", raw_big, "log-big-2"),
            now=t_new,
        )
        assert st2 == 200
        big_log_id = int(b2["log_id"])

        # Lọc from_dt / to_dt và xác nhận JOIN trả về api_code / api_name
        logs_new = list_inbound_logs(
            ctxs["VIEWER"],
            from_dt=t_new - timedelta(hours=1),
            to_dt=t_new + timedelta(hours=1),
            engine=eng,
        )
        assert logs_new.ok and logs_new.data is not None
        assert len(logs_new.data) == 1
        assert logs_new.data[0]["id"] == big_log_id
        assert logs_new.data[0]["api_code"] == "O2C_ORDER_API"
        assert logs_new.data[0]["api_name"]

        # Cố tình chèn header có khóa nhạy cảm trong DB để kiểm tra re-redaction defense-in-depth
        with eng.begin() as conn:
            conn.execute(
                sa.update(recon_inbound_api_log)
                .where(recon_inbound_api_log.c.ID == big_log_id)
                .values(
                    HEADERS_REDACTED_JSON=json.dumps(
                        {
                            "Authorization": "Bearer TOP_SECRET_LEAK",
                            "X-API-Key": "RAW_KEY_LEAK",
                            "X-ReconHub-Signature": "sha256=deadbeef",
                            "Content-Type": "application/json",
                        }
                    )
                )
            )

        detail_res = get_inbound_log_detail(ctxs["VIEWER"], big_log_id, engine=eng)
        assert detail_res.ok and detail_res.data is not None
        det = detail_res.data
        assert det["api_code"] == "O2C_ORDER_API"
        assert det["payload_truncated"] is True
        assert len(det["payload_preview"]) <= 200 * 1024
        assert "SO-2026-BIG" in det["payload_preview"]
        assert det["request_headers"]["Authorization"] == "***"
        assert det["request_headers"]["X-API-Key"] == "***"
        assert det["request_headers"]["X-ReconHub-Signature"] == "***"
        assert det["request_headers"]["Content-Type"] == "application/json"
        assert det["response_body"]["ok"] is True

        # Log không tồn tại -> INGEST_API_LOG_NOT_FOUND
        missing_det = get_inbound_log_detail(ctxs["VIEWER"], 999999, engine=eng)
        assert not missing_det.ok and missing_det.code == ErrorCode.INGEST_API_LOG_NOT_FOUND

    def test_restricted_role_without_inbound_menu_denied_on_all_five_read_services(
        self,
        studio_env: dict[str, Any],
    ) -> None:
        eng: sa.Engine = studio_env["engine"]
        ctxs: dict[str, Ctx] = studio_env["ctxs"]

        assert install_inbound_blueprints(ctxs["ADMIN"], ["O2C"], engine=eng).ok
        api_row, _ = _get_api_row_and_secret(eng, "O2C_ORDER_API")
        api_id = int(api_row["ID"])

        sample = get_sample_payloads_for_api("O2C_ORDER_API")[0]["payload"]
        raw = json.dumps(sample).encode("utf-8")
        st, body = ingest_inbound_api_request(
            eng,
            "O2C_ORDER_API",
            "POST",
            raw,
            _make_auth_headers(eng, "O2C_ORDER_API", raw, "menu-rbac-1"),
        )
        assert st == 200
        log_id = int(body["log_id"])

        now = utc_now_naive()
        with eng.begin() as conn:
            rres = conn.execute(
                recon_role.insert().values(
                    CODE="RESTRICTED_NO_INBOUND",
                    NAME="Restricted Without Inbound Menu",
                    IS_SYSTEM="N",
                    IS_ACTIVE="Y",
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_BY="system",
                    UPDATED_AT=now,
                )
            )
            assert rres.inserted_primary_key is not None
            role_id = int(rres.inserted_primary_key[0])
            ures = conn.execute(
                recon_user.insert().values(
                    USERNAME="bp_restricted",
                    FULL_NAME="Restricted User",
                    PASSWORD_HASH=hash_password("Pass1234!"),
                    IS_ACTIVE="Y",
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
            assert ures.inserted_primary_key is not None
            uid = int(ures.inserted_primary_key[0])
            conn.execute(
                recon_user_role.insert().values(
                    USER_ID=uid,
                    ROLE_ID=role_id,
                    CREATED_AT=now,
                )
            )

        restricted_ctx = Ctx(
            user_id=uid,
            username="bp_restricted",
            full_name="Restricted User",
            roles=["RESTRICTED_NO_INBOUND"],
        )
        clear_perm_cache()

        for res in (
            list_inbound_apis(restricted_ctx, engine=eng),
            get_inbound_api(restricted_ctx, api_id, engine=eng),
            list_inbound_studio_metadata(restricted_ctx, engine=eng),
            list_inbound_logs(restricted_ctx, engine=eng),
            get_inbound_log_detail(restricted_ctx, log_id, engine=eng),
        ):
            assert not res.ok
            assert res.code == ErrorCode.FORBIDDEN

        # ADMIN vẫn truy cập bình thường cả 5 service đọc
        assert list_inbound_apis(ctxs["ADMIN"], engine=eng).ok
        assert get_inbound_api(ctxs["ADMIN"], api_id, engine=eng).ok
        assert list_inbound_studio_metadata(ctxs["ADMIN"], engine=eng).ok
        assert list_inbound_logs(ctxs["ADMIN"], engine=eng).ok
        assert get_inbound_log_detail(ctxs["ADMIN"], log_id, engine=eng).ok

    def test_overflow_file_bounded_read_and_missing_file_resilience(
        self,
        studio_env: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        eng: sa.Engine = studio_env["engine"]
        ctxs: dict[str, Ctx] = studio_env["ctxs"]

        assert install_inbound_blueprints(ctxs["ADMIN"], ["O2C"], engine=eng).ok
        sample = get_sample_payloads_for_api("O2C_ORDER_API")[0]["payload"]
        big_payload = dict(sample, order_no="SO-2026-STREAM", extra_blob="X" * 300_000)
        raw_big = json.dumps(big_payload).encode("utf-8")
        assert len(raw_big) > 256 * 1024

        st, body = ingest_inbound_api_request(
            eng,
            "O2C_ORDER_API",
            "POST",
            raw_big,
            _make_auth_headers(eng, "O2C_ORDER_API", raw_big, "overflow-stream-1"),
        )
        assert st == 200
        log_id = int(body["log_id"])

        with eng.connect() as conn:
            spath = conn.execute(
                sa.select(recon_inbound_api_log.c.STORAGE_PATH).where(recon_inbound_api_log.c.ID == log_id)
            ).scalar_one()
        assert spath is not None
        overflow_file = Path(str(spath)).resolve()
        assert overflow_file.is_file()

        # Xác minh chỉ đọc giới hạn (_MAX_LOG_PREVIEW_BYTES + 1), không nạp trọn tệp lớn vào RAM
        read_sizes: list[int] = []
        orig_open = Path.open

        class _BoundedReadSpy:
            def __init__(self, fh: Any) -> None:
                self._fh = fh

            def __enter__(self) -> _BoundedReadSpy:
                self._fh.__enter__()
                return self

            def __exit__(self, *args: Any) -> Any:
                return self._fh.__exit__(*args)

            def read(self, size: int = -1) -> bytes:
                read_sizes.append(size)
                return bytes(self._fh.read(size))

        def _spy_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
            fh = orig_open(self, mode, *args, **kwargs)
            if self.resolve() == overflow_file and "b" in mode:
                return _BoundedReadSpy(fh)
            return fh

        monkeypatch.setattr(Path, "open", _spy_open)
        det_res = get_inbound_log_detail(ctxs["VIEWER"], log_id, engine=eng)
        assert det_res.ok and det_res.data is not None
        assert det_res.data["payload_truncated"] is True
        assert len(det_res.data["payload_preview"].encode("utf-8")) <= _MAX_LOG_PREVIEW_BYTES
        assert "SO-2026-STREAM" in det_res.data["payload_preview"]
        assert read_sizes == [_MAX_LOG_PREVIEW_BYTES + 1]

        # Xóa tệp overflow trên đĩa -> get_inbound_log_detail vẫn trả ok=True kèm thông báo rõ ràng
        overflow_file.unlink()
        assert not overflow_file.exists()

        missing_file_res = get_inbound_log_detail(ctxs["VIEWER"], log_id, engine=eng)
        assert missing_file_res.ok and missing_file_res.data is not None
        assert missing_file_res.data["payload_truncated"] is True
        assert (
            missing_file_res.data["payload_preview"]
            == "[Tệp payload tràn trên đĩa không còn tồn tại hoặc đã được xóa]"
        )

    def test_update_inbound_api_clears_optional_string_columns(self, studio_env: dict[str, Any]) -> None:
        eng: sa.Engine = studio_env["engine"]
        ctxs: dict[str, Ctx] = studio_env["ctxs"]

        assert install_inbound_blueprints(ctxs["ADMIN"], ["O2C"], engine=eng).ok
        row, _ = _get_api_row_and_secret(eng, "O2C_PAYMENT_API")
        api_id = int(row["ID"])
        assert row["DESCRIPTION"]
        assert row["OAUTH_SCOPE"]
        assert row["EVENT_VERSION_COL"]
        assert row["OAUTH_CLIENT_ID"]

        assert toggle_inbound_api_active(ctxs["ADMIN"], api_id, False, engine=eng).ok

        upd_res = update_inbound_api(
            ctxs["ADMIN"],
            api_id,
            InboundApiUpdate(
                auth_type=AuthType.HMAC_SHA256,
                description="",
                oauth_scope="   ",
                event_version_col="",
                oauth_client_id="",
            ),
            engine=eng,
        )
        assert upd_res.ok and upd_res.data is not None, upd_res.message
        assert upd_res.data["description"] is None
        assert upd_res.data["oauth_scope"] is None
        assert upd_res.data["event_version_col"] is None
        assert upd_res.data["oauth_client_id"] is None

        with eng.connect() as conn:
            db_row = (
                conn.execute(sa.select(recon_inbound_api).where(recon_inbound_api.c.ID == api_id))
                .mappings()
                .one()
            )
        assert db_row["DESCRIPTION"] is None
        assert db_row["OAUTH_SCOPE"] is None
        assert db_row["EVENT_VERSION_COL"] is None
        assert db_row["OAUTH_CLIENT_ID"] is None


# ---------------------------------------------------------------------------
# 5. Admin-Only Live Send Test across all 4 Auth Modes
# ---------------------------------------------------------------------------


class TestSendLiveInboundApiTest:
    def test_rbac_ssrf_and_inactive_guards(self, studio_env: dict[str, Any]) -> None:
        eng: sa.Engine = studio_env["engine"]
        ctxs: dict[str, Ctx] = studio_env["ctxs"]

        assert install_inbound_blueprints(ctxs["ADMIN"], ["O2C"], engine=eng).ok
        row, _ = _get_api_row_and_secret(eng, "O2C_ORDER_API")
        api_id = int(row["ID"])
        sample = get_sample_payloads_for_api("O2C_ORDER_API")[0]["payload"]

        # Chỉ ADMIN mới được gọi send_live_inbound_api_test
        for role in ("VIEWER", "OPERATOR", "TEMPLATE_OWNER"):
            res = send_live_inbound_api_test(ctxs[role], api_id, sample, engine=eng)
            assert not res.ok and res.code == ErrorCode.FORBIDDEN

        # Chặn SSRF nếu base_url_override không phải loopback hoặc cổng không hợp lệ
        res_ssrf = send_live_inbound_api_test(
            ctxs["ADMIN"],
            api_id,
            sample,
            base_url_override="http://169.254.169.254:80",
            engine=eng,
        )
        assert not res_ssrf.ok and res_ssrf.code == ErrorCode.SSRF_BLOCKED

        res_bad_port = send_live_inbound_api_test(
            ctxs["ADMIN"],
            api_id,
            sample,
            base_url_override="http://127.0.0.1:99999",
            engine=eng,
        )
        assert not res_bad_port.ok and res_bad_port.code == ErrorCode.SSRF_BLOCKED

        # Chặn nếu API đang tắt
        assert toggle_inbound_api_active(ctxs["ADMIN"], api_id, False, engine=eng).ok
        res_inact = send_live_inbound_api_test(ctxs["ADMIN"], api_id, sample, engine=eng)
        assert not res_inact.ok and res_inact.code == ErrorCode.INGEST_API_INACTIVE

    def test_all_four_auth_modes_with_mocked_httpx(
        self,
        studio_env: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        eng: sa.Engine = studio_env["engine"]
        ctxs: dict[str, Ctx] = studio_env["ctxs"]

        assert install_inbound_blueprints(ctxs["ADMIN"], ["O2C"], engine=eng).ok

        captured_calls: list[dict[str, Any]] = []
        captured_client_kwargs: list[dict[str, Any]] = []

        class _FakeResponse:
            def __init__(self, status_code: int, json_body: dict[str, Any]) -> None:
                self.status_code = status_code
                self._json = json_body
                self.text = json.dumps(json_body)

            def json(self) -> dict[str, Any]:
                return self._json

        class _FakeClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                _ = args
                captured_client_kwargs.append(dict(kwargs))

            def __enter__(self) -> _FakeClient:
                return self

            def __exit__(self, *args: Any) -> None:
                _ = args

            def post(self, url: str, *, json: dict[str, Any] | None = None, **kwargs: Any) -> _FakeResponse:
                _ = kwargs
                captured_calls.append({"kind": "POST_TOKEN", "url": url, "json": json})
                return _FakeResponse(
                    200,
                    {"access_token": "jwt_mock_access_token_xyz", "token_type": "Bearer", "expires_in": 3600},
                )

            def request(
                self,
                method: str,
                url: str,
                *,
                content: bytes = b"",
                headers: dict[str, str] | None = None,
            ) -> _FakeResponse:
                captured_calls.append(
                    {"kind": "INGEST", "method": method, "url": url, "content": content, "headers": dict(headers or {})}
                )
                return _FakeResponse(200, {"ok": True, "inserted": 1})

        monkeypatch.setattr(httpx, "Client", _FakeClient)

        for api_code, expect_oauth in (
            ("O2C_ORDER_API", False),      # HMAC_SHA256
            ("O2C_SHIPMENT_API", False),   # BEARER_TOKEN
            ("O2C_INVOICE_API", False),    # API_KEY
            ("O2C_PAYMENT_API", True),     # OAUTH2_CLIENT_CREDENTIALS
        ):
            captured_calls.clear()
            captured_client_kwargs.clear()
            row, secret = _get_api_row_and_secret(eng, api_code)
            sample = get_sample_payloads_for_api(api_code)[0]["payload"]
            res = send_live_inbound_api_test(
                ctxs["ADMIN"],
                int(row["ID"]),
                sample,
                http_method="POST",
                idempotency_key=f"test-{api_code}",
                base_url_override="http://127.0.0.1:8060",
                engine=eng,
            )
            assert res.ok and res.data is not None, res.message
            assert len(captured_client_kwargs) == 1
            assert captured_client_kwargs[0].get("follow_redirects") is False
            assert captured_client_kwargs[0].get("trust_env") is False
            data = res.data
            assert data["http_status"] == 200
            assert data["api_code"] == api_code
            assert data["oauth_token_exchanged"] is expect_oauth
            assert data["idempotency_key"] == f"test-{api_code}"

            # ZERO secret trong kết quả trả về
            dumped = json.dumps(data, ensure_ascii=False)
            assert secret not in dumped
            assert "jwt_mock_access_token_xyz" not in dumped

            ingest_call = next(c for c in captured_calls if c["kind"] == "INGEST")
            assert ingest_call["url"] == f"http://127.0.0.1:8060/api/v1/ingest/{api_code}"
            hdrs = ingest_call["headers"]
            if row["AUTH_TYPE"] == "HMAC_SHA256":
                ok_sig, err_sig = verify_webhook_hmac(
                    secret,
                    ingest_call["content"],
                    hdrs.get(row["SIGNATURE_HEADER"]),
                    hdrs.get(row["TIMESTAMP_HEADER"]),
                )
                assert ok_sig, err_sig
            elif row["AUTH_TYPE"] == "BEARER_TOKEN":
                assert hdrs["Authorization"] == f"Bearer {secret}"
            elif row["AUTH_TYPE"] == "API_KEY":
                assert hdrs[row["API_KEY_HEADER"]] == secret
            elif row["AUTH_TYPE"] == "OAUTH2_CLIENT_CREDENTIALS":
                tok_call = next(c for c in captured_calls if c["kind"] == "POST_TOKEN")
                assert tok_call["url"] == "http://127.0.0.1:8060/api/v1/ingest/oauth/token"
                assert tok_call["json"]["grant_type"] == "client_credentials"
                assert tok_call["json"]["client_id"] == "o2c-erp-payment"
                assert tok_call["json"]["client_secret"] == secret
                assert hdrs["Authorization"] == "Bearer jwt_mock_access_token_xyz"

    def test_connect_error_handled_cleanly_without_secret_leak(
        self,
        studio_env: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        eng: sa.Engine = studio_env["engine"]
        ctxs: dict[str, Ctx] = studio_env["ctxs"]
        assert install_inbound_blueprints(ctxs["ADMIN"], ["O2C"], engine=eng).ok
        row, secret = _get_api_row_and_secret(eng, "O2C_SHIPMENT_API")
        sample = get_sample_payloads_for_api("O2C_SHIPMENT_API")[0]["payload"]

        class _BrokenClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                _ = args, kwargs

            def __enter__(self) -> _BrokenClient:
                return self

            def __exit__(self, *args: Any) -> None:
                _ = args

            def request(self, *args: Any, **kwargs: Any) -> Any:
                _ = args, kwargs
                raise httpx.ConnectError("Connection refused")

        monkeypatch.setattr(httpx, "Client", _BrokenClient)
        res = send_live_inbound_api_test(
            ctxs["ADMIN"],
            int(row["ID"]),
            sample,
            base_url_override="http://127.0.0.1:8069",
            engine=eng,
        )
        assert not res.ok
        assert res.code == ErrorCode.API_FETCH_FAILED
        assert "8069" in (res.message or "")
        assert secret not in (res.message or "")

    def test_oauth2_non_200_token_exchange_returns_clean_error_without_secret_leak(
        self,
        studio_env: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        eng: sa.Engine = studio_env["engine"]
        ctxs: dict[str, Ctx] = studio_env["ctxs"]
        assert install_inbound_blueprints(ctxs["ADMIN"], ["O2C"], engine=eng).ok
        row, secret = _get_api_row_and_secret(eng, "O2C_PAYMENT_API")
        sample = get_sample_payloads_for_api("O2C_PAYMENT_API")[0]["payload"]

        client_kwargs: list[dict[str, Any]] = []

        class _DeniedTokenResp:
            status_code = 401
            text = '{"error":"invalid_client"}'

            def json(self) -> dict[str, Any]:
                return {"error": "invalid_client"}

        class _DeniedOAuthClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                _ = args
                client_kwargs.append(dict(kwargs))

            def __enter__(self) -> _DeniedOAuthClient:
                return self

            def __exit__(self, *args: Any) -> None:
                _ = args

            def post(self, url: str, *, json: dict[str, Any] | None = None, **kwargs: Any) -> _DeniedTokenResp:
                _ = url, json, kwargs
                return _DeniedTokenResp()

        monkeypatch.setattr(httpx, "Client", _DeniedOAuthClient)
        res = send_live_inbound_api_test(
            ctxs["ADMIN"],
            int(row["ID"]),
            sample,
            base_url_override="http://127.0.0.1:8061",
            engine=eng,
        )
        assert not res.ok
        assert res.code == ErrorCode.INGEST_API_OAUTH_INVALID
        assert res.data is None
        assert "401" in (res.message or "")
        assert secret not in (res.message or "")
        assert client_kwargs == [{"timeout": 15.0, "follow_redirects": False, "trust_env": False}]
