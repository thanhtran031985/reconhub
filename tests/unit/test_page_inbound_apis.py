"""Unit tests cho trang Inbound Data API Studio (/inbound-apis) — Task 1016 Bước 3."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import dash_mantine_components as dmc
import pytest
from dash import dcc, no_update
from sqlalchemy import create_engine, select, text

from app.core.config import get_settings
from app.core.context import Ctx
from app.core.session import invalidate_user_session_cache
from app.db.metadata import (
    metadata,
    recon_inbound_api,
    recon_inbound_api_log,
    recon_user,
)
from app.services.inbound_api import create_inbound_api, ingest_inbound_api_request
from app.services.inbound_api_blueprints import get_sample_payloads_for_api, install_inbound_blueprints
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache


def _walk(node: Any) -> list[Any]:
    out: list[Any] = []
    if node is None or isinstance(node, (str, int, float, bool)):
        return out
    if isinstance(node, (list, tuple)):
        for item in node:
            out.extend(_walk(item))
        return out
    out.append(node)
    children = getattr(node, "children", None)
    if children is not None:
        out.extend(_walk(children))
    for prop in ("leftSection", "rightSection", "label", "title", "actions"):
        pval = getattr(node, prop, None)
        if pval is not None and not isinstance(pval, (str, int, float, bool)):
            out.extend(_walk(pval))
    return out


def _find_by_id(root: Any, target_id: Any) -> Any | None:
    for node in _walk(root):
        if getattr(node, "id", None) == target_id:
            return node
    return None


def _all_ids(root: Any) -> list[Any]:
    return [getattr(node, "id", None) for node in _walk(root) if getattr(node, "id", None) is not None]


def _serialize_tree(component: Any) -> str:
    def _conv(obj: Any) -> Any:
        if hasattr(obj, "to_plotly_json"):
            return obj.to_plotly_json()
        if isinstance(obj, (list, tuple)):
            return [_conv(x) for x in obj]
        if isinstance(obj, dict):
            return {str(k): _conv(v) for k, v in obj.items()}
        return obj

    return json.dumps(_conv(component), ensure_ascii=False, default=str)


@pytest.fixture()
def ia_ui_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    clear_perm_cache()

    db_file = tmp_path / "inbound_apis_ui_test.db"
    storage_dir = tmp_path / "storage"
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-inbound-apis-ui-1016")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    sync_from_code(engine)

    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.inbound_api.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.inbound_api_blueprints.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.lookup.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.webhook_outbound.get_recon_engine", lambda: engine)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    from tests.conftest import seed_perm_basics

    with engine.begin() as conn:

        def _insert_user(uname: str, fname: str) -> int:
            res = conn.execute(
                recon_user.insert().values(
                    USERNAME=uname,
                    FULL_NAME=fname,
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
            return int(res.inserted_primary_key[0])  # type: ignore[index]

        u_admin = _insert_user("admin_ia", "Admin Inbound")
        u_owner = _insert_user("owner_ia", "Owner Inbound")
        u_op = _insert_user("operator_ia", "Operator Inbound")
        u_viewer = _insert_user("viewer_ia", "Viewer Inbound")
        u_noaccess = _insert_user("guest_ia", "No Access")

        seed_perm_basics(
            engine,
            {
                u_admin: ["ADMIN"],
                u_owner: ["TEMPLATE_OWNER"],
                u_op: ["OPERATOR"],
                u_viewer: ["VIEWER"],
            },
            conn=conn,
        )
        role_res = conn.execute(
            text(
                "INSERT INTO RECON_ROLE (CODE, NAME, IS_SYSTEM, IS_ACTIVE, "
                "CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                "VALUES ('LIMITED_NO_IA', 'Limited', 'N', 'Y', 'sys', :now, 'sys', :now, 1)"
            ),
            {"now": now},
        )
        limited_role_id = int(role_res.lastrowid)
        conn.execute(
            text(
                "INSERT INTO RECON_ROLE_MENU (ROLE_ID, MENU_CODE, GRANTED_BY, GRANTED_AT) "
                "VALUES (:rid, 'dashboard', 'sys', :now)"
            ),
            {"rid": limited_role_id, "now": now},
        )
        conn.execute(
            text(
                "INSERT INTO RECON_USER_ROLE (USER_ID, ROLE_ID, ASSIGNED_BY, ASSIGNED_AT, CREATED_AT) "
                "VALUES (:uid, :rid, 'sys', :now, :now)"
            ),
            {"uid": u_noaccess, "rid": limited_role_id, "now": now},
        )

    ctxs = {
        "ADMIN": Ctx(user_id=u_admin, username="admin_ia", full_name="Admin Inbound", roles=["ADMIN"]),
        "TEMPLATE_OWNER": Ctx(user_id=u_owner, username="owner_ia", full_name="Owner Inbound", roles=["TEMPLATE_OWNER"]),
        "OPERATOR": Ctx(user_id=u_op, username="operator_ia", full_name="Operator Inbound", roles=["OPERATOR"]),
        "VIEWER": Ctx(user_id=u_viewer, username="viewer_ia", full_name="Viewer Inbound", roles=["VIEWER"]),
        "NO_ACCESS": Ctx(user_id=u_noaccess, username="guest_ia", full_name="No Access", roles=["LIMITED_NO_IA"]),
    }

    try:
        yield {"engine": engine, "ctxs": ctxs}
    finally:
        engine.dispose()
        clear_perm_cache()
        invalidate_user_session_cache()
        get_settings.cache_clear()


class TestRegistrationRBACAndLayoutInvariants:
    def test_page_registered_and_gate_redirects(
        self, ia_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import inbound_apis as page

        assert page.MENU_CODE == "inbound_apis"

        monkeypatch.setattr(page, "get_current_ctx", lambda: None)
        unauth_tree = page.layout()
        loc = _find_by_id(unauth_tree, "ia-gate-redirect")
        assert loc is not None and getattr(loc, "href", None) == "/login"

        monkeypatch.setattr(page, "get_current_ctx", lambda: ia_ui_env["ctxs"]["NO_ACCESS"])
        denied_tree = page.layout()
        loc2 = _find_by_id(denied_tree, "ia-gate-redirect")
        assert loc2 is not None and getattr(loc2, "href", None) == "/forbidden"

    def test_admin_layout_has_all_controls_no_body_modal_ids_clean_labels_and_saved_view(
        self, ia_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import inbound_apis as page

        monkeypatch.setattr(page, "get_current_ctx", lambda: ia_ui_env["ctxs"]["ADMIN"])
        tree = page.layout()

        tabs = _find_by_id(tree, "ia-main-tabs")
        assert tabs is not None and getattr(tabs, "value", None) == "config"
        assert _find_by_id(tree, "ia-btn-send-live") is not None
        assert _find_by_id(tree, "ia-btn-open-purge") is not None
        assert _find_by_id(tree, "ia-purge-logs-modal") is not None
        assert getattr(_find_by_id(tree, "ia-btn-open-blueprint"), "disabled", None) is False
        assert getattr(_find_by_id(tree, "ia-btn-new-api"), "disabled", None) is False
        assert getattr(_find_by_id(tree, "ia-btn-run-dryrun"), "disabled", None) is False

        # UI-006: saved_view_toolbar + ext-cols-slot
        assert _find_by_id(tree, "ia-api-view-select") is not None
        assert _find_by_id(tree, "ia-api-ext-cols-slot") is not None

        # Tabulator host IDs match JS
        assert _find_by_id(tree, "ia-api-grid-host") is not None
        assert _find_by_id(tree, "ia-logs-grid-host") is not None

        # UI-012: zero per-row dmc.Menu
        assert not [n for n in _walk(tree) if isinstance(n, dmc.Menu)]

        # CAND-UI-004: zero modal child IDs ending with -body
        modals = [n for n in _walk(tree) if isinstance(n, dmc.Modal)]
        assert len(modals) >= 6  # blueprint, secret, delete, purge, 2 saved-view
        for modal in modals:
            bad_ids = [cid for cid in _all_ids(modal) if isinstance(cid, str) and cid.endswith("-body")]
            assert not bad_ids, f"Modal {modal.id} chứa ID hậu tố -body: {bad_ids}"

        # UI-007: Không chứa 'VD:' trong thuộc tính label
        for node in _walk(tree):
            lbl = getattr(node, "label", None)
            if isinstance(lbl, str):
                assert "VD:" not in lbl, f"Label chứa 'VD:': {lbl}"
                assert "!" not in lbl, f"Label chứa '!': {lbl}"

        # UI-013: Không bọc dcc.Loading quanh instant-select slots (#ia-pipeline-card-slot, #ia-log-detail-slot)
        for node in _walk(tree):
            if isinstance(node, dcc.Loading):
                assert _find_by_id(node, "ia-pipeline-card-slot") is None
                assert _find_by_id(node, "ia-log-detail-slot") is None

    def test_role_matrix_template_owner_operator_viewer(
        self, ia_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import inbound_apis as page

        # TEMPLATE_OWNER: được sửa, chạy Dry-Run, KHÔNG thấy Live Send & Purge
        monkeypatch.setattr(page, "get_current_ctx", lambda: ia_ui_env["ctxs"]["TEMPLATE_OWNER"])
        owner_tree = page.layout()
        assert getattr(_find_by_id(owner_tree, "ia-btn-open-blueprint"), "disabled", None) is False
        assert getattr(_find_by_id(owner_tree, "ia-btn-new-api"), "disabled", None) is False
        assert getattr(_find_by_id(owner_tree, "ia-btn-run-dryrun"), "disabled", None) is False
        assert _find_by_id(owner_tree, "ia-btn-send-live") is None
        assert _find_by_id(owner_tree, "ia-btn-open-purge") is None
        assert _find_by_id(owner_tree, "ia-purge-logs-modal") is None

        # OPERATOR: edit bị khóa, Dry-Run bật, KHÔNG thấy Live Send & Purge
        monkeypatch.setattr(page, "get_current_ctx", lambda: ia_ui_env["ctxs"]["OPERATOR"])
        op_tree = page.layout()
        assert getattr(_find_by_id(op_tree, "ia-btn-open-blueprint"), "disabled", None) is True
        assert getattr(_find_by_id(op_tree, "ia-btn-new-api"), "disabled", None) is True
        assert getattr(_find_by_id(op_tree, "ia-btn-save-api"), "disabled", None) is True
        assert getattr(_find_by_id(op_tree, "ia-btn-run-dryrun"), "disabled", None) is False
        assert _find_by_id(op_tree, "ia-btn-send-live") is None
        assert _find_by_id(op_tree, "ia-btn-open-purge") is None

        # VIEWER: toàn bộ nút ghi / Dry-Run / Replay đều disabled và không thấy nút Admin
        monkeypatch.setattr(page, "get_current_ctx", lambda: ia_ui_env["ctxs"]["VIEWER"])
        viewer_tree = page.layout()
        assert _find_by_id(viewer_tree, "ia-btn-send-live") is None
        assert _find_by_id(viewer_tree, "ia-btn-open-purge") is None
        for btn_id in (
            "ia-btn-open-blueprint",
            "ia-btn-new-api",
            "ia-btn-save-api",
            "ia-btn-toggle-active",
            "ia-btn-rotate-secret",
            "ia-btn-delete-api",
            "ia-btn-add-rule",
            "ia-btn-save-target",
            "ia-btn-run-dryrun",
            "ia-btn-replay-log",
        ):
            btn = _find_by_id(viewer_tree, btn_id)
            assert btn is not None, f"Thiếu nút {btn_id}"
            assert getattr(btn, "disabled", False) is True, f"Viewer phải thấy nút {btn_id} bị khóa"


class TestSecretHygieneAndSEC001Lock:
    def test_strip_api_secrets_removes_all_sensitive_keys(self) -> None:
        from app.ui.pages.inbound_apis import _strip_api_secrets

        raw = {
            "id": 7,
            "code": "O2C_PAYMENT_API",
            "auth_type": "OAUTH2_CLIENT_CREDENTIALS",
            "has_secret": True,
            "oauth_client_id": "o2c-erp-payment",
            "signature_header": "X-ReconHub-Signature",
            "api_key_header": "X-API-Key",
            "SECRET_ENC": "gAAAAAB_encrypted",
            "auth_secret_enc": "gAAAAAB_encrypted_2",
            "plain_secret": "inbsec_raw_secret_123456",
            "client_secret": "raw_client_secret_999",
            "secret": "raw_secret",
            "nested": {"plain_token": "tok_secret", "safe": "ok"},
        }
        cleaned = _strip_api_secrets(raw)
        assert cleaned is not None
        assert cleaned["id"] == 7
        assert cleaned["has_secret"] is True
        assert cleaned["oauth_client_id"] == "o2c-erp-payment"
        assert cleaned["auth_type"] == "OAUTH2_CLIENT_CREDENTIALS"
        assert cleaned["nested"] == {"safe": "ok"}
        for bad in ("SECRET_ENC", "auth_secret_enc", "plain_secret", "client_secret", "secret"):
            assert bad not in cleaned

    def test_secret_modal_hardened_copy_clientside_and_clear_on_close(
        self, ia_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import dash._callback as dash_cb

        from app.ui.pages import inbound_apis as page

        monkeypatch.setattr(page, "get_current_ctx", lambda: ia_ui_env["ctxs"]["ADMIN"])
        tree = page.layout()

        secret_modal = _find_by_id(tree, "ia-secret-modal")
        assert secret_modal is not None
        assert getattr(secret_modal, "withCloseButton", None) is False
        assert getattr(secret_modal, "closeOnEscape", None) is False
        assert getattr(secret_modal, "closeOnClickOutside", None) is False

        copy_cbs = [
            cb
            for cb in dash_cb.GLOBAL_CALLBACK_LIST
            if any(inp.get("id") == "ia-secret-btn-copy" for inp in cb.get("inputs", []))
        ]
        assert copy_cbs, "Phải có clientside callback sao chép khóa bí mật"
        for cb in copy_cbs:
            assert cb.get("clientside_function") is not None
            assert "ia-copy-payload-store" not in str(cb.get("output") or "")

        assert page.cb_close_secret_modal(0) == (no_update, no_update)
        assert page.cb_close_secret_modal(1) == (False, "")

    def test_sec001_lock_sync_and_ui015_short_circuit_and_zero_secret_in_dom(
        self, ia_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import inbound_apis as page

        engine = ia_ui_env["engine"]
        admin_ctx = ia_ui_env["ctxs"]["ADMIN"]
        bp_res = install_inbound_blueprints(admin_ctx, ["O2C"], activate_apis=True, engine=engine)
        assert bp_res.ok

        # Tạo thêm 1 API có plain_secret biết trước để xác nhận không rò rỉ ra DOM/Store
        secret_sentinel = "inbsec_never_leak_to_dom_or_store_998877"
        cr = create_inbound_api(
            admin_ctx,
            {
                "code": "SEC_CHECK_API",
                "name": "API Kiểm tra Bảo mật",
                "plain_secret": secret_sentinel,
            },
            engine=engine,
        )
        assert cr.ok and cr.data is not None

        monkeypatch.setattr(page, "get_current_ctx", lambda: admin_ctx)
        tree = page.layout()
        dumped = _serialize_tree(tree)
        assert secret_sentinel not in dumped
        assert "SECRET_ENC" not in dumped
        assert "gAAAAA" not in dumped

        # SEC-001 lock sync: API đang active -> khóa form, Lưu, Xóa, Thêm luật, Thêm đích; giữ Tạm ngưng mở
        active_detail = {"id": 10, "code": "O2C_ORDER_API", "is_active": True}
        perms = {"can_edit": True, "can_operate": True, "is_admin": True}
        res_active = page.cb_sync_api_lock_states(active_detail, perms, None)
        assert res_active[1] is True  # save_disabled
        assert res_active[2] is False  # toggle_disabled
        assert res_active[3] == "Tạm ngưng"
        assert res_active[6] is True  # delete_disabled
        assert res_active[8] is True  # add_rule disabled
        assert res_active[9] is True  # save_target disabled
        assert all(val is True for val in res_active[11:])

        # UI-015 short-circuit: gọi lại với prev == next -> toàn bộ trả no_update
        res_same = page.cb_sync_api_lock_states(active_detail, perms, res_active[0])
        assert all(item is no_update for item in res_same)

        # Khi tạm ngưng (is_active=False) -> mở khóa form (trừ ia-f-code bất biến)
        inactive_detail = {"id": 10, "code": "O2C_ORDER_API", "is_active": False}
        res_inactive = page.cb_sync_api_lock_states(inactive_detail, perms, res_active[0])
        assert res_inactive[1] is False  # save_disabled
        assert res_inactive[3] == "Bật API"
        assert res_inactive[6] is False  # delete_disabled
        assert res_inactive[11] is True  # ia-f-code disabled on persisted API
        assert all(val is False for val in res_inactive[12:])


class TestCallbacksEndToEndOnSQLite:
    def test_blueprint_install_crud_rules_targets_dryrun_live_and_logs(
        self, ia_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import inbound_apis as page

        engine = ia_ui_env["engine"]
        admin_ctx = ia_ui_env["ctxs"]["ADMIN"]
        owner_ctx = ia_ui_env["ctxs"]["TEMPLATE_OWNER"]
        viewer_ctx = ia_ui_env["ctxs"]["VIEWER"]

        monkeypatch.setattr(page, "get_current_ctx", lambda: admin_ctx)

        # 1. Cài bộ mẫu O2C + P2P qua modal callback
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-confirm-blueprint", triggered=[{"value": 1}]))
        bp_out = page.cb_blueprint_modal_actions(0, 0, 1, ["O2C", "P2P"], True, 0)
        assert bp_out[0] is False  # đóng modal
        assert len(bp_out[6]["rows"]) == 8  # 4 O2C + 4 P2P
        meta_data = bp_out[2]
        assert len(meta_data["datasets"]) == 12
        assert len(meta_data["lookup_types"]) == 6
        o2c_order_ds = next(d for d in meta_data["datasets"] if d["code"] == "O2C_ORDER")
        o2c_line_ds = next(d for d in meta_data["datasets"] if d["code"] == "O2C_ORDER_LINE")

        # 2. Phân tích JSON mẫu & gợi ý ánh xạ & thêm/sửa/xóa Target Cha–Con
        sample_json = json.dumps(
            {
                "order_no": "SO-100",
                "customer_code": "KH01",
                "order_date": "2026-12-15",
                "currency": "VND",
                "status": "NEW",
                "total_amount": "500000",
                "lines": [{"line_no": 1, "sku": "SKU-1", "qty": 2, "unit_price": "250000"}],
            }
        )
        tree_data, tree_ui, tree_toast = page.cb_parse_sample_json(1, sample_json)
        assert tree_data["root_records_path"] == "$"
        assert len(tree_data["array_targets"]) == 1
        assert tree_ui is not no_update and tree_toast[0]["color"] == "teal"

        mapping_txt, bkeys_txt, auto_toast = page.cb_autofill_target_mapping(
            1, str(o2c_order_ds["id"]), "$", "", meta_data, tree_data
        )
        assert "ORDER_NO=order_no" in mapping_txt
        assert "ORDER_NO" in bkeys_txt
        assert auto_toast[0]["color"] == "teal"

        draft_detail = page._blank_api_detail()
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-save-target", triggered=[{"value": 1}]))
        tgt_out1 = page.cb_manage_targets(
            1,
            0,
            None,
            None,
            [],
            None,
            draft_detail,
            meta_data,
            1,
            "Order Header",
            str(o2c_order_ds["id"]),
            "$",
            "UPSERT",
            "ORDER_NO",
            "",
            "",
            "",
            "ORDER_NO=order_no\nCUSTOMER_CODE=customer_code\nORDER_DATE=order_date\nCURRENCY=currency\nSTATUS=status\nTOTAL_AMOUNT=total_amount",
        )
        targets_list = tgt_out1[0]
        assert len(targets_list) == 1
        assert targets_list[0]["target_name"] == "Order Header"

        # Thêm target con
        tgt_out2 = page.cb_manage_targets(
            2,
            0,
            None,
            None,
            targets_list,
            None,
            draft_detail,
            meta_data,
            2,
            "Order Lines",
            str(o2c_line_ds["id"]),
            "$.lines[*]",
            "REPLACE_BY_PARENT_KEY",
            "ORDER_NO, LINE_NO",
            "ORDER_NO",
            "ORDER_NO=order_no",
            "",
            "LINE_NO=line_no\nSKU=sku\nQTY=qty\nUNIT_PRICE=unit_price",
        )
        targets_list = tgt_out2[0]
        assert len(targets_list) == 2

        # Sửa target index 0 -> load vào form -> xóa target index 1
        monkeypatch.setattr(
            page,
            "dash_ctx",
            SimpleNamespace(triggered_id={"type": "ia-tgt-edit-btn", "idx": 0}, triggered=[{"value": 1}]),
        )
        edit_out = page.cb_manage_targets(
            0, 0, [1, 0], [0, 0], targets_list, None, draft_detail, meta_data,
            1, "", None, "$", "UPSERT", "", "", "", "", "",
        )
        assert edit_out[1] == 0
        assert edit_out[3] == "Order Header"
        assert edit_out[12] == "Cập nhật bảng đích"

        monkeypatch.setattr(
            page,
            "dash_ctx",
            SimpleNamespace(triggered_id={"type": "ia-tgt-del-btn", "idx": 1}, triggered=[{"value": 1}]),
        )
        del_tgt_out = page.cb_manage_targets(
            0, 0, [0, 0], [0, 1], targets_list, None, draft_detail, meta_data,
            1, "", None, "$", "UPSERT", "", "", "", "", "",
        )
        assert len(del_tgt_out[0]) == 1

        # 3. Thêm & xóa luật Validate (Field, Conditional, Cross-field, Referential)
        rules_state = page._empty_rules_dict()
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-add-rule", triggered=[{"value": 1}]))
        rules_state, t1 = page.cb_manage_validation_rules(
            1, None, rules_state, draft_detail, "field",
            "order_no", "", "STRING", True, "", "", "", "", "",
            "", "", "eq", "", "", "", "", "eq", "", "0", "", None, "", "Thiếu số đơn",
        )
        assert len(rules_state["fields"]) == 1 and t1[0]["color"] == "teal"

        rules_state, _ = page.cb_manage_validation_rules(
            2, None, rules_state, draft_detail, "conditional",
            "", "", "", False, "", "", "", "", "",
            "cancel_chk", "status", "eq", "CANCELLED", "cancel_reason",
            "", "", "eq", "", "0", "", None, "", "",
        )
        assert len(rules_state["conditional"]) == 1

        rules_state, _ = page.cb_manage_validation_rules(
            3, None, rules_state, draft_detail, "cross_field",
            "", "", "", False, "", "", "", "", "",
            "", "", "eq", "", "",
            "sum_chk", "total_amount", "eq", "sum(lines.qty * lines.unit_price)", "0",
            "", None, "", "",
        )
        assert len(rules_state["cross_field"]) == 1

        rules_state, _ = page.cb_manage_validation_rules(
            4, None, rules_state, draft_detail, "referential",
            "", "", "", False, "", "", "", "", "",
            "", "", "eq", "", "", "", "", "eq", "", "0",
            "order_no", "O2C_ORDER", "ORDER_NO", "",
        )
        assert len(rules_state["referential"]) == 1

        # Xóa luật referential
        monkeypatch.setattr(
            page,
            "dash_ctx",
            SimpleNamespace(
                triggered_id={"type": "ia-rule-del-btn", "group": "referential", "idx": 0},
                triggered=[{"value": 1}],
            ),
        )
        rules_state, _ = page.cb_manage_validation_rules(
            0, [1], rules_state, draft_detail, "field",
            "", "", "", False, "", "", "", "", "",
            "", "", "eq", "", "", "", "", "eq", "", "0", "", None, "", "",
        )
        assert len(rules_state["referential"]) == 0

        # 4. Tạo API mới -> hiển thị Secret modal 1 lần -> Update -> Toggle Active -> Rotate -> Deactivate -> Delete
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-save-api", triggered=[{"value": 1}]))
        save_new = page.cb_api_save_and_lifecycle(
            1, 0, 0, draft_detail, rules_state, "$", targets_list, 0,
            "CUSTOM_O2C_API", "API Đơn hàng tùy chỉnh", "Mô tả kiểm thử",
            "SYNC", ["POST", "PUT"], "SOFT_DELETE", "HMAC_SHA256",
            "X-ReconHub-Signature", "X-ReconHub-Timestamp", "X-API-Key",
            "", 3600, "",
            "PAYLOAD_FIELD", "action", "UPSERT", "event_version", 5, 3, 30, True, True,
        )
        created_detail = save_new[0]
        assert created_detail["code"] == "CUSTOM_O2C_API"
        assert "plain_secret" not in created_detail
        assert save_new[5] is True  # mở secret modal
        assert str(save_new[6]).startswith("inbsec_")

        # Update API (inactive) với expected_row_version
        upd_out = page.cb_api_save_and_lifecycle(
            2, 0, 0, created_detail, rules_state, "$", targets_list, 1,
            "CUSTOM_O2C_API", "API Đơn hàng đã sửa", "Mô tả mới",
            "SYNC", ["POST", "PUT", "DELETE"], "SOFT_DELETE", "HMAC_SHA256",
            "X-ReconHub-Signature", "X-ReconHub-Timestamp", "X-API-Key",
            "", 3600, "",
            "PAYLOAD_FIELD", "action", "UPSERT", "event_version", 10, 4, 45, True, True,
        )
        updated_detail = upd_out[0]
        assert updated_detail["name"] == "API Đơn hàng đã sửa"
        assert updated_detail["row_version"] == created_detail["row_version"] + 1

        # Toggle Active = True
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-toggle-active", triggered=[{"value": 1}]))
        act_out = page.cb_api_save_and_lifecycle(
            0, 1, 0, updated_detail, rules_state, "$", targets_list, 2, *([None] * len(page._API_FORM_FIELD_IDS))
        )
        active_detail = act_out[0]
        assert active_detail["is_active"] is True

        # Rotate Secret -> mở modal secret 1 lần
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-rotate-secret", triggered=[{"value": 1}]))
        rot_out = page.cb_api_save_and_lifecycle(
            0, 0, 1, active_detail, rules_state, "$", targets_list, 3, *([None] * len(page._API_FORM_FIELD_IDS))
        )
        assert rot_out[5] is True
        assert str(rot_out[6]).startswith("inbsec_")
        rotated_detail = rot_out[0]
        assert "plain_secret" not in rotated_detail

        # Thử xóa khi đang active -> bị chặn bằng toast cảnh báo
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-delete-api", triggered=[{"value": 1}]))
        del_blocked = page.cb_delete_api_modal(1, 0, 0, rotated_detail, None)
        assert del_blocked[0] is no_update
        assert del_blocked[11][0]["color"] == "orange"

        # Nhân bản từ 3-dot menu
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-api-row-action-trigger", triggered=[{"value": 1}]))
        dup_out = page.cb_api_select_or_row_action(
            0, {"action": "duplicate", "id": rotated_detail["id"]}, 0
        )
        assert dup_out[0]["id"] is None
        assert dup_out[0]["code"] == "CUSTOM_O2C_API_COPY"

        # Tạm ngưng rồi xóa thành công
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-toggle-active", triggered=[{"value": 1}]))
        deact_out = page.cb_api_save_and_lifecycle(
            0, 2, 0, rotated_detail, rules_state, "$", targets_list, 4, *([None] * len(page._API_FORM_FIELD_IDS))
        )
        assert deact_out[0]["is_active"] is False

        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-confirm-delete-api", triggered=[{"value": 1}]))
        del_ok = page.cb_delete_api_modal(0, 0, 1, deact_out[0], {"id": rotated_detail["id"], "code": "CUSTOM_O2C_API"})
        assert del_ok[0] is False
        assert del_ok[11][0]["color"] == "teal"

        # 5. Dry-Run hợp lệ (200) & lỗi (422) trên O2C_ORDER_API + chặn VIEWER
        with engine.connect() as conn:
            o2c_api_id = int(
                conn.execute(select(recon_inbound_api.c.ID).where(recon_inbound_api.c.CODE == "O2C_ORDER_API")).scalar_one()
            )
        presets = get_sample_payloads_for_api("O2C_ORDER_API")
        valid_preset = next(p for p in presets if p["key"] == "valid_create")
        invalid_preset = next(p for p in presets if p["key"].startswith("invalid"))

        dr_ok_panel, dr_ok_toast = page.cb_run_dryrun(
            1, str(o2c_api_id), "POST", json.dumps(valid_preset["payload"])
        )
        assert "200 Hợp lệ" in _serialize_tree(dr_ok_panel)
        assert dr_ok_toast[0]["color"] == "teal"

        dr_err_panel, dr_err_toast = page.cb_run_dryrun(
            2, str(o2c_api_id), "POST", json.dumps(invalid_preset["payload"])
        )
        assert "422 Lỗi dữ liệu" in _serialize_tree(dr_err_panel)
        assert dr_err_toast[0]["color"] == "orange"

        monkeypatch.setattr(page, "get_current_ctx", lambda: viewer_ctx)
        v_panel, v_toast = page.cb_run_dryrun(3, str(o2c_api_id), "POST", json.dumps(valid_preset["payload"]))
        assert v_panel is no_update and v_toast[0]["color"] == "red"

        # 6. Live Send: non-Admin bị từ chối server-side; Admin gọi thành công
        monkeypatch.setattr(page, "get_current_ctx", lambda: owner_ctx)
        own_live = page.cb_send_live_fastapi(1, str(o2c_api_id), "POST", json.dumps(valid_preset["payload"]), "", 0)
        assert own_live[0] is no_update and own_live[2][0]["color"] == "red"

        monkeypatch.setattr(page, "get_current_ctx", lambda: admin_ctx)
        monkeypatch.setattr(
            page,
            "send_live_inbound_api_test",
            lambda _ctx, _aid, _payload, **_kw: SimpleNamespace(
                ok=True,
                data={
                    "http_status": 200,
                    "api_code": "O2C_ORDER_API",
                    "idempotency_key": "studio-test-1",
                    "oauth_token_exchanged": False,
                    "elapsed_ms": 14,
                    "response_body": {"ok": True, "inserted": 3},
                },
            ),
        )
        live_panel, live_nonce, live_toast = page.cb_send_live_fastapi(
            1, str(o2c_api_id), "POST", json.dumps(valid_preset["payload"]), "studio-test-1", 5
        )
        assert live_nonce == 6
        assert "HTTP 200" in _serialize_tree(live_panel)
        assert live_toast[0]["color"] == "teal"

        # 7. Log detail, Replay & Purge
        # Tạo 1 bản ghi log VALIDATION_FAILED thật qua ingest engine (có secret Bearer để test redaction)
        with engine.connect() as conn:
            ship_api_id = int(
                conn.execute(select(recon_inbound_api.c.ID).where(recon_inbound_api.c.CODE == "O2C_SHIPMENT_API")).scalar_one()
            )
        rot_ship = page.rotate_inbound_api_secret(admin_ctx, ship_api_id, engine=engine)
        assert rot_ship.ok and rot_ship.data is not None
        ship_secret = str(rot_ship.data["plain_secret"])

        st_422, resp_422 = ingest_inbound_api_request(
            engine,
            "O2C_SHIPMENT_API",
            "POST",
            json.dumps({"shipment_no": "SHP-ERR-1", "order_no": "MISSING-ORD", "ship_date": "2026-12-15"}).encode("utf-8"),
            {"Authorization": f"Bearer {ship_secret}", "Idempotency-Key": "idem-log-422-1"},
        )
        assert st_422 == 422
        log_id = int(resp_422["log_id"])

        detail_node, replay_disabled = page.cb_load_log_detail(log_id, 1)
        detail_dump = _serialize_tree(detail_node)
        assert ship_secret not in detail_dump
        assert "MISSING-ORD" in detail_dump
        assert replay_disabled is False  # Admin + VALIDATION_FAILED -> bật Replay

        # Viewer xem log vẫn bị khóa nút Replay & chặn gọi cb_replay_log
        monkeypatch.setattr(page, "get_current_ctx", lambda: viewer_ctx)
        _, viewer_replay_disabled = page.cb_load_log_detail(log_id, 1)
        assert viewer_replay_disabled is True
        v_rep_nonce, v_rep_toast = page.cb_replay_log(1, log_id, 1)
        assert v_rep_nonce is no_update and v_rep_toast[0]["color"] == "red"

        # Admin Replay log
        monkeypatch.setattr(page, "get_current_ctx", lambda: admin_ctx)
        rep_nonce, rep_toast = page.cb_replay_log(1, log_id, 1)
        assert rep_nonce == 2 and rep_toast[0]["color"] == "teal"

        # Non-Admin bị chặn Purge
        monkeypatch.setattr(page, "get_current_ctx", lambda: owner_ctx)
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-confirm-purge", triggered=[{"value": 1}]))
        own_purge = page.cb_purge_logs_modal(0, 0, 1, "", 0, 2)
        assert own_purge[0] is False and own_purge[3][0]["color"] == "red"

        # Đẩy RECEIVED_AT lùi 60 ngày rồi Admin xóa log cũ (> 30 ngày)
        old_ts = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=60)
        with engine.begin() as conn:
            conn.execute(
                recon_inbound_api_log.update()
                .where(recon_inbound_api_log.c.ID == log_id)
                .values(RECEIVED_AT=old_ts)
            )

        monkeypatch.setattr(page, "get_current_ctx", lambda: admin_ctx)
        adm_purge = page.cb_purge_logs_modal(0, 0, 1, "", 30, 2)
        assert adm_purge[0] is False
        assert adm_purge[2] == 3
        assert adm_purge[3][0]["color"] == "teal"
        with engine.connect() as conn:
            rem = conn.execute(select(recon_inbound_api_log.c.ID).where(recon_inbound_api_log.c.ID == log_id)).first()
        assert rem is None


class TestPonytailReviewRegressions:
    def test_no_fake_warning_toast_on_dynamic_all_button_mount_when_locked(
        self, ia_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import inbound_apis as page

        admin_ctx = ia_ui_env["ctxs"]["ADMIN"]
        monkeypatch.setattr(page, "get_current_ctx", lambda: admin_ctx)
        locked_detail = {"id": 99, "code": "LOCKED_API", "is_active": True}

        # Dynamic ALL rule delete button mounts with value=None while form_locked=True
        monkeypatch.setattr(
            page,
            "dash_ctx",
            SimpleNamespace(
                triggered_id={"type": "ia-rule-del-btn", "group": "fields", "idx": 0},
                triggered=[{"prop_id": '{"group":"fields","idx":0,"type":"ia-rule-del-btn"}.n_clicks', "value": None}],
            ),
        )
        r_out = page.cb_manage_validation_rules(
            None, [None], page._empty_rules_dict(), locked_detail, "field",
            "", "", "", False, "", "", "", "", "",
            "", "", "eq", "", "", "", "", "eq", "", "0", "", None, "", "",
        )
        assert r_out == (no_update, no_update)

        # Static add-rule button with falsy click count while form_locked=True
        monkeypatch.setattr(
            page,
            "dash_ctx",
            SimpleNamespace(
                triggered_id="ia-btn-add-rule",
                triggered=[{"prop_id": "ia-btn-add-rule.n_clicks", "value": None}],
            ),
        )
        r_out2 = page.cb_manage_validation_rules(
            None, [], page._empty_rules_dict(), locked_detail, "field",
            "", "", "", False, "", "", "", "", "",
            "", "", "eq", "", "", "", "", "eq", "", "0", "", None, "", "",
        )
        assert r_out2 == (no_update, no_update)

        # Dynamic ALL target edit/del buttons mount with value=None while form_locked=True
        for btn_type in ("ia-tgt-edit-btn", "ia-tgt-del-btn"):
            monkeypatch.setattr(
                page,
                "dash_ctx",
                SimpleNamespace(
                    triggered_id={"type": btn_type, "idx": 0},
                    triggered=[{"prop_id": f'{{"idx":0,"type":"{btn_type}"}}.n_clicks', "value": None}],
                ),
            )
            t_out = page.cb_manage_targets(
                None, None, [None], [None], [{"target_name": "T1"}], None, locked_detail, {},
                1, "", None, "$", "UPSERT", "", "", "", "", "",
            )
            assert all(item is no_update for item in t_out)

    def test_rules_compare_as_auto_and_pydantic_validation_rejection(
        self, ia_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import inbound_apis as page

        admin_ctx = ia_ui_env["ctxs"]["ADMIN"]
        monkeypatch.setattr(page, "get_current_ctx", lambda: admin_ctx)
        draft_detail = page._blank_api_detail()
        rules_state = page._empty_rules_dict()
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-add-rule", triggered=[{"value": 1}]))

        # #11: Cross-field rule uses compare_as="AUTO"
        rules_state, toast_ok = page.cb_manage_validation_rules(
            1, None, rules_state, draft_detail, "cross_field",
            "", "", "", False, "", "", "", "", "",
            "", "", "eq", "", "",
            "date_order_chk", "ship_date", "gte", "order_date", "0",
            "", None, "", "",
        )
        assert len(rules_state["cross_field"]) == 1
        assert rules_state["cross_field"][0]["compare_as"] == "AUTO"
        assert toast_ok[0]["color"] == "teal"

        # #12: Invalid regex rejected by FieldValidationRule with toast_warning
        bad_regex_out, bad_regex_toast = page.cb_manage_validation_rules(
            2, None, rules_state, draft_detail, "field",
            "order_no", "", "STRING", True, "", "", "[unclosed(", "", "",
            "", "", "eq", "", "", "", "", "eq", "", "0", "", None, "", "",
        )
        assert bad_regex_out is no_update
        assert bad_regex_toast[0]["color"] == "orange"

        # #12: Invalid min_value (non-numeric) rejected by FieldValidationRule
        bad_min_out, bad_min_toast = page.cb_manage_validation_rules(
            3, None, rules_state, draft_detail, "field",
            "amount", "", "DECIMAL", False, "not-a-number", "", "", "", "",
            "", "", "eq", "", "", "", "", "eq", "", "0", "", None, "", "",
        )
        assert bad_min_out is no_update
        assert bad_min_toast[0]["color"] == "orange"

        # #12: min_value > max_value rejected
        bad_bounds_out, bad_bounds_toast = page.cb_manage_validation_rules(
            4, None, rules_state, draft_detail, "field",
            "amount", "", "DECIMAL", False, "100", "10", "", "", "",
            "", "", "eq", "", "", "", "", "eq", "", "0", "", None, "", "",
        )
        assert bad_bounds_out is no_update
        assert bad_bounds_toast[0]["color"] == "orange"

        # #12: Invalid negative tolerance on cross_field rejected
        bad_tol_out, bad_tol_toast = page.cb_manage_validation_rules(
            5, None, rules_state, draft_detail, "cross_field",
            "", "", "", False, "", "", "", "", "",
            "", "", "eq", "", "",
            "neg_tol", "a", "eq", "b", "-1",
            "", None, "", "",
        )
        assert bad_tol_out is no_update
        assert bad_tol_toast[0]["color"] == "orange"

        # #12: System table in referential rule rejected
        bad_ref_out, bad_ref_toast = page.cb_manage_validation_rules(
            6, None, rules_state, draft_detail, "referential",
            "", "", "", False, "", "", "", "", "",
            "", "", "eq", "", "", "", "", "eq", "", "0",
            "user_id", "RECON_USER", "ID", "",
        )
        assert bad_ref_out is no_update
        assert bad_ref_toast[0]["color"] == "orange"

    def test_target_edit_preserves_hidden_fields_and_api_change_resets_editor(
        self, ia_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import inbound_apis as page

        admin_ctx = ia_ui_env["ctxs"]["ADMIN"]
        monkeypatch.setattr(page, "get_current_ctx", lambda: admin_ctx)
        draft_detail = page._blank_api_detail()
        meta_data = {"datasets": [{"id": 5, "code": "DS_TEST", "table_name": "RECON_DS_DS_TEST"}]}
        existing_targets = [
            {
                "step_order": 1,
                "target_name": "Header Cũ",
                "target_dataset_id": 5,
                "dataset_code": "DS_TEST",
                "table_name": "RECON_DS_DS_TEST",
                "records_path": "$",
                "write_action_default": "UPSERT",
                "business_key_cols": ["ORDER_NO"],
                "parent_key_cols": [],
                "parent_key_inherit": {},
                "event_version_source": None,
                "field_mapping": {"ORDER_NO": "order_no"},
                "delete_policy_override": "HARD_DELETE",
                "dedup_policy": "FIRST_WINS",
                "is_enabled": False,
            }
        ]

        # #10: Save edit on index 0 preserves delete_policy_override, dedup_policy, is_enabled
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-save-target", triggered=[{"value": 1}]))
        out = page.cb_manage_targets(
            1, 0, None, None, existing_targets, 0, draft_detail, meta_data,
            1, "Header Mới", "5", "$", "UPSERT", "ORDER_NO", "", "", "", "ORDER_NO=order_no",
        )
        updated_tgt = out[0][0]
        assert updated_tgt["target_name"] == "Header Mới"
        assert updated_tgt["delete_policy_override"] == "HARD_DELETE"
        assert updated_tgt["dedup_policy"] == "FIRST_WINS"
        assert updated_tgt["is_enabled"] is False

        # #7: Reset target editor & sample tree whenever selected API changes (including switching/deleting)
        reset_two = page.cb_reset_target_editor_on_api_change({"id": 2, "targets": [{"step_order": 1}, {"step_order": 2}]})
        assert reset_two[0] is None  # ia-target-edit-idx-store
        assert reset_two[1] == 3  # ia-t-step-order = len(targets) + 1
        assert reset_two[2] == ""  # ia-t-name
        assert reset_two[3] is None  # ia-t-dataset-id
        assert reset_two[4] == "$"  # ia-t-records-path
        assert reset_two[5] == "UPSERT"  # ia-t-write-action
        assert reset_two[6:11] == ("", "", "", "", "")  # keys, inherit, event_ver, mapping
        assert reset_two[11] == "Thêm bảng đích"  # ia-btn-save-target label
        assert reset_two[12] == ""  # ia-sample-json-input
        assert reset_two[13] is None  # ia-sample-tree-store
        assert "Phân tích cây trường" in _serialize_tree(reset_two[14])  # ia-sample-tree-slot cleared

        reset_blank = page.cb_reset_target_editor_on_api_change(page._blank_api_detail())
        assert reset_blank[0] is None
        assert reset_blank[1] == 1
        assert reset_blank[11] == "Thêm bảng đích"
        assert reset_blank[13] is None

    def test_clear_optional_fields_on_update_toggle_dropdowns_purge_refresh_and_duplicate_truncation(
        self, ia_ui_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.ui.pages import inbound_apis as page

        engine = ia_ui_env["engine"]
        admin_ctx = ia_ui_env["ctxs"]["ADMIN"]
        monkeypatch.setattr(page, "get_current_ctx", lambda: admin_ctx)

        # Install O2C so we have a valid dataset for creating an API with optional fields populated
        bp_res = install_inbound_blueprints(admin_ctx, ["O2C"], activate_apis=False, engine=engine)
        assert bp_res.ok

        long_name = "A" * 198
        cr = create_inbound_api(
            admin_ctx,
            {
                "code": "OPT_CLEAR_API",
                "name": long_name,
                "description": "Mô tả ban đầu",
                "auth_type": "OAUTH2_CLIENT_CREDENTIALS",
                "oauth_client_id": "opt-client-01",
                "oauth_scope": "orders:write",
                "event_version_col": "event_version",
            },
            engine=engine,
        )
        assert cr.ok and cr.data is not None
        api_detail = page._strip_api_secrets(cr.data)
        assert api_detail is not None

        # #15b: Duplicate truncates base name to 190 chars before appending " (Bản sao)"
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-api-row-action-trigger", triggered=[{"value": 1}]))
        dup_out = page.cb_api_select_or_row_action(0, {"action": "duplicate", "id": api_detail["id"]}, 2)
        assert len(dup_out[0]["name"]) == 200
        assert dup_out[0]["name"].endswith(" (Bản sao)")

        # #5-UI: Emptying optional fields on update clears them in DB (switching away from OAuth2 so client_id can clear)
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-save-api", triggered=[{"value": 1}]))
        upd_out = page.cb_api_save_and_lifecycle(
            1, 0, 0, api_detail, page._empty_rules_dict(), "$", [], 0,
            "OPT_CLEAR_API", "API Đã xóa trường tùy chọn", "",
            "SYNC", ["POST"], "SOFT_DELETE", "HMAC_SHA256",
            "X-ReconHub-Signature", "X-ReconHub-Timestamp", "X-API-Key",
            "", 3600, "",
            "PAYLOAD_FIELD", "action", "UPSERT", "", 5, 3, 30, True, True,
        )
        cleared = upd_out[0]
        assert (cleared.get("description") or "") == ""
        assert not cleared.get("oauth_client_id")
        assert (cleared.get("oauth_scope") or "") == ""
        assert (cleared.get("event_version_col") or "") == ""

        # #8: 3-dot toggle updates Tab 2/Tab 3 dropdown options and increments refresh nonce
        with engine.connect() as conn:
            o2c_id = int(
                conn.execute(select(recon_inbound_api.c.ID).where(recon_inbound_api.c.CODE == "O2C_ORDER_API")).scalar_one()
            )
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-api-row-action-trigger", triggered=[{"value": 1}]))
        tog_out = page.cb_api_select_or_row_action(0, {"action": "toggle", "id": o2c_id}, 7)
        assert tog_out[0]["is_active"] is True
        assert isinstance(tog_out[11], list) and any(opt["value"] == str(o2c_id) for opt in tog_out[11])
        assert isinstance(tog_out[12], list) and tog_out[12][0]["value"] == ""
        assert tog_out[13] == 8

        # #9: Opening Purge Logs modal refreshes ia-purge-api-select options
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-open-purge", triggered=[{"value": 1}]))
        purge_open = page.cb_purge_logs_modal(1, 0, 0, "", 30, 8)
        assert purge_open[0] is True
        assert isinstance(purge_open[4], list)
        assert purge_open[4][0]["value"] == ""
        assert any(opt["value"] == str(api_detail["id"]) for opt in purge_open[4])

        # Cancel returns no_update for purge options
        monkeypatch.setattr(page, "dash_ctx", SimpleNamespace(triggered_id="ia-btn-cancel-purge", triggered=[{"value": 1}]))
        purge_cancel = page.cb_purge_logs_modal(0, 1, 0, "", 30, 8)
        assert purge_cancel[0] is False
        assert purge_cancel[4] is no_update
