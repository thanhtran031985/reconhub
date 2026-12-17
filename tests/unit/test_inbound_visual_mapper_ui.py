"""Unit tests cho Trình thiết kế Mapping & Validate 3 cột (Task 1017 — Bước 4)."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import dash_mantine_components as dmc
import pytest
from dash import no_update
from sqlalchemy import create_engine

from app.core.config import get_settings
from app.core.context import Ctx
from app.core.session import invalidate_user_session_cache
from app.db.metadata import metadata
from app.services.inbound_api_blueprints import install_inbound_blueprints
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache
from app.ui.components import inbound_visual_mapper as vm
from app.ui.components.inbound_api_builders import render_mapping_validate_summary

ROOT = Path(__file__).resolve().parents[2]
VM_PY = ROOT / "app" / "ui" / "components" / "inbound_visual_mapper.py"
VM_JS = ROOT / "app" / "ui" / "assets" / "inbound_visual_mapper.js"
VM_CSS = ROOT / "app" / "ui" / "assets" / "inbound_visual_mapper.css"
TOKENS_CSS = ROOT / "app" / "ui" / "assets" / "tokens.css"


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
    for prop in ("leftSection", "rightSection", "label", "title"):
        pval = getattr(node, prop, None)
        if pval is not None and not isinstance(pval, (str, int, float, bool)):
            out.extend(_walk(pval))
    return out


def _serialize(node: Any) -> str:
    def _conv(obj: Any) -> Any:
        if hasattr(obj, "to_plotly_json"):
            return obj.to_plotly_json()
        if isinstance(obj, (list, tuple)):
            return [_conv(x) for x in obj]
        if isinstance(obj, dict):
            return {str(k): _conv(v) for k, v in obj.items()}
        return obj

    return json.dumps(_conv(node), ensure_ascii=False, default=str)


def test_visual_mapper_static_guards_ui001_xss_tokens_and_no_body_ids() -> None:
    """Kiểm tra UI-001 (không import page), 0 innerHTML trong JS, 0 hex trong CSS, 0 ID -body."""
    # UI-001: component không import app.ui.pages
    tree_ast = ast.parse(VM_PY.read_text(encoding="utf-8"))
    for node in ast.walk(tree_ast):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("app.ui.pages"), f"Vi phạm UI-001: {node.module}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("app.ui.pages"), f"Vi phạm UI-001: {alias.name}"

    # Chống XSS: JS tuyệt đối không dùng innerHTML / outerHTML / insertAdjacentHTML / eval trong code
    js_src = VM_JS.read_text(encoding="utf-8")
    js_code_only = re.sub(r"/\*.*?\*/", "", js_src, flags=re.S)
    js_code_only = re.sub(r"//.*", "", js_code_only)
    assert "innerHTML" not in js_code_only
    assert "outerHTML" not in js_code_only
    assert "insertAdjacentHTML" not in js_code_only
    assert "eval(" not in js_code_only
    assert "ReconInboundMapper" in js_src
    # Không hardcode biến ngữ cảnh mẫu ORDER_UUID / order_no trong Tab 4 Response
    assert "RESP_VAR_CHIPS" not in js_src
    assert "buildDynamicResponseVarGroups" in js_src
    assert "{{$master[0].ORDER_UUID}}" not in js_src
    assert "{{$request.order_no}}" not in js_src

    # Chống hardcode hex màu trong CSS (100% design tokens) và mọi var(--...) phải tồn tại trong tokens.css
    css_src = VM_CSS.read_text(encoding="utf-8")
    hex_matches = re.findall(r"#[0-9a-fA-F]{3,8}\b", css_src)
    assert not hex_matches, f"CSS chứa mã màu hex cứng: {hex_matches}"
    defined_tokens = set(re.findall(r"(--[a-zA-Z0-9_-]+)\s*:", TOKENS_CSS.read_text(encoding="utf-8")))
    used_tokens = set(re.findall(r"var\((--[a-zA-Z0-9_-]+)", css_src))
    missing_tokens = sorted(used_tokens - defined_tokens)
    assert not missing_tokens, f"CSS dùng design token chưa định nghĩa trong tokens.css: {missing_tokens}"

    # Modal layout: size="95%", bố cục OIC 3 cột + SVG overlay + Inspector Dock, 0 ID hậu tố -body, không 'VD:' hoặc '!'
    modal_tree = vm.render_inbound_visual_mapper_modal()
    nodes = _walk(modal_tree)
    modals = [n for n in nodes if isinstance(n, dmc.Modal)]
    assert len(modals) == 1
    assert modals[0].id == "ivm-modal"
    assert modals[0].size == "95%"
    ids = [getattr(n, "id", None) for n in nodes if getattr(n, "id", None) is not None]
    assert not [i for i in ids if isinstance(i, str) and i.endswith("-body")]
    for req_id in (
        "ivm-main-tabs",
        "ivm-tab-btn-json",
        "ivm-tab-btn-mapping",
        "ivm-tab-btn-preview",
        "ivm-tab-btn-response",
        "ivm-response-host",
        "ivm-btn-open-rules-popup",
        "ivm-oic-stage",
        "ivm-svg-host",
        "ivm-col-inspector",
        "ivm-inspector-host",
        "ivm-rules-overlay",
        "ivm-rules-dialog",
        "ivm-left-host",
        "ivm-mid-host",
        "ivm-live-preview-slot",
        "ivm-btn-apply",
        "ivm-btn-cancel",
    ):
        assert req_id in ids
    dumped = _serialize(modal_tree)
    assert "VD:" not in dumped
    assert "!" not in dumped


def test_render_mapping_validate_summary_and_preview_panel() -> None:
    rules = {
        "records_path": "$",
        "fields": [{"field": "order_no", "required": True}, {"field": "order_no", "regex": "^SO-"}],
        "conditional": [{"name": "c1", "when": {"field": "a", "op": "eq", "value": "1"}, "then_required": ["b"]}],
        "cross_field": [{"name": "x1", "left": "total", "op": "eq", "right": "sum(lines.amt)"}],
        "referential": [],
    }
    targets = [
        {
            "step_order": 1,
            "target_name": "Master Order",
            "target_dataset_id": 10,
            "records_path": "$",
            "write_action_default": "UPSERT",
            "field_mapping": {
                "ORDER_UID": {"source": "AUTO_KEY", "auto_key": "UUIDV7", "write_on": "INSERT_ONLY"},
                "ORDER_NO": {"source": "PAYLOAD", "path": "order_no"},
            },
        },
        {
            "step_order": 2,
            "target_name": "Detail Line",
            "target_dataset_id": 11,
            "records_path": "$.lines[*]",
            "write_action_default": "REPLACE_BY_PARENT_KEY",
            "field_mapping": {
                "ORDER_ID": {"source": "PARENT_REF", "path": "$parent.__ID"},
                "LINE_AMOUNT": {"source": "EXPR", "expr": "round(qty * unit_price, 2)"},
            },
        },
    ]
    ds_map = {
        10: {"id": 10, "code": "O2C_ORDER", "columns": [{"col_name": "ORDER_UID"}, {"col_name": "ORDER_NO"}]},
        11: {"id": 11, "code": "O2C_ORDER_LINE", "columns": [{"col_name": "ORDER_ID"}, {"col_name": "LINE_AMOUNT"}]},
    }
    summary = render_mapping_validate_summary(
        rules,
        targets,
        {"pre_write_hook_code": "TRIM_UPPER_STRINGS", "target_hooks": {"1": "O2C_ENRICH_ORDER_SUMMARY"}},
        dataset_map=ds_map,
        disabled=False,
    )
    txt = _serialize(summary)
    assert "Master Order" in txt and "Detail Line" in txt
    assert "AUTO_KEY" in txt and "$parent" in txt and "EXPR" in txt
    assert "TRIM_UPPER_STRINGS" in txt and "O2C_ENRICH_ORDER_SUMMARY" in txt
    assert "ia-mv-open-target-btn" in txt

    # Preview panel: valid, 422, 409, error
    ok_panel = vm.render_visual_mapper_preview_panel(
        {
            "valid": True,
            "validation_errors": [],
            "total_would_insert": 2,
            "total_would_update": 0,
            "total_would_delete": 0,
            "total_would_conflict": 0,
            "simulated_response": {
                "http_status": 201,
                "matched_key": "POST:SUCCESS",
                "headers": {"X-Order-Id": "101"},
                "body": {"responseCode": "00", "order_id": 101},
            },
            "targets": [
                {
                    "step_order": 1,
                    "target_name": "Master",
                    "table_name": "RECON_DS_O2C_ORDER",
                    "write_action": "UPSERT",
                    "sample_rows": [{"ORDER_NO": "SO-1"}],
                    "row_notes": [{"row_index": 0, "skipped_cols": ["CREATED_AT"]}],
                }
            ],
        }
    )
    ok_ser = _serialize(ok_panel)
    assert "HỢP LỆ" in ok_ser
    assert "CREATED_AT" in ok_ser
    assert "HTTP 201" in ok_ser and "POST:SUCCESS" in ok_ser and "responseCode" in ok_ser

    err422 = vm.render_visual_mapper_preview_panel(
        {
            "valid": False,
            "validation_errors": [{"field": "order_no", "message": "Thiếu số đơn"}],
            "targets": [],
        }
    )
    assert "1 LỖI 422" in _serialize(err422)

    err409 = vm.render_visual_mapper_preview_panel(
        {
            "valid": False,
            "validation_errors": [],
            "total_would_conflict": 1,
            "targets": [{"step_order": 1, "target_name": "Master", "conflicts": ["Trùng khóa SO-1"]}],
        }
    )
    assert "XUNG ĐỘT 409" in _serialize(err409)

    err_msg = vm.render_visual_mapper_preview_panel(None, error_message="JSON không hợp lệ")
    assert "JSON không hợp lệ" in _serialize(err_msg)


def test_visual_mapper_callbacks_open_live_preview_apply_cancel_and_locks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    invalidate_user_session_cache()
    clear_perm_cache()
    db_file = tmp_path / "vm_cb_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-vm-1017")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(tmp_path / "storage"))
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    sync_from_code(engine)
    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.inbound_api.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.inbound_api_blueprints.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.lookup.get_recon_engine", lambda: engine)

    from datetime import datetime, timezone

    from app.db.metadata import recon_user
    from tests.conftest import seed_perm_basics

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        u_adm = int(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="adm_vm",
                    FULL_NAME="Admin VM",
                    PASSWORD_HASH="x",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )
        u_view = int(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="view_vm",
                    FULL_NAME="Viewer VM",
                    PASSWORD_HASH="x",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )
        seed_perm_basics(engine, {u_adm: ["ADMIN"], u_view: ["VIEWER"]}, conn=conn)

    admin_ctx = Ctx(user_id=u_adm, username="adm_vm", full_name="Admin VM", roles=["ADMIN"])
    viewer_ctx = Ctx(user_id=u_view, username="view_vm", full_name="Viewer VM", roles=["VIEWER"])

    try:
        bp = install_inbound_blueprints(admin_ctx, ["O2C"], activate_apis=False, engine=engine)
        assert bp.ok

        # 1. Open from target summary card #1 -> initial_target_idx == 1
        monkeypatch.setattr(
            vm.dash,
            "ctx",
            SimpleNamespace(
                triggered_id={"type": "ia-mv-open-target-btn", "idx": 1},
                triggered=[{"value": 1}],
            ),
        )
        opened, init_data, apply_dis, method_val = vm.cb_open_visual_mapper_modal(
            0, [0, 1], {"id": 1, "code": "O2C_ORDER_API", "is_active": False},
            {}, [{"step_order": 1}, {"step_order": 2}], {}, {"datasets": []}, {"can_edit": True},
            "O2C_ORDER_API", "SOFT_DELETE", "", "PAYLOAD_FIELD", "action", "UPSERT",
        )
        assert opened is True
        assert apply_dis is False
        assert method_val == "POST"
        assert init_data["initial_target_idx"] == 1
        assert init_data["locked"] is False

        # 2. SEC-001 lock when API is active
        monkeypatch.setattr(
            vm.dash,
            "ctx",
            SimpleNamespace(triggered_id="ia-btn-open-visual-mapper", triggered=[{"value": 1}]),
        )
        opened2, init_locked, apply_dis2, _ = vm.cb_open_visual_mapper_modal(
            1, None, {"id": 1, "code": "O2C_ORDER_API", "is_active": True},
            {}, [], {}, {}, {"can_edit": True},
            "O2C_ORDER_API", "SOFT_DELETE", "", "PAYLOAD_FIELD", "action", "UPSERT",
        )
        assert opened2 is True and apply_dis2 is True and init_locked["locked"] is True

        # 3. Live preview callback (server-side, 0 commit)
        monkeypatch.setattr(vm, "get_current_ctx", lambda: admin_ctx)
        sample_draft = {
            "api_code": "O2C_ORDER_API",
            "sample_json": json.dumps({"order_no": "SO-900", "customer_code": "KH01", "total_amount": "100"}),
            "rules": {"records_path": "$", "fields": [{"field": "order_no", "required": True}]},
            "targets": [],
            "action_mode_config": {"mode": "PAYLOAD_FIELD", "action_field": "action", "default_action": "UPSERT"},
            "delete_policy": "SOFT_DELETE",
            "post_action": {},
        }
        prev_panel = vm.cb_run_visual_mapper_live_preview(sample_draft, None, sample_draft, "POST")
        assert "HỢP LỆ" in _serialize(prev_panel)

        # 4. Cancel does not mutate draft stores
        monkeypatch.setattr(vm.dash, "ctx", SimpleNamespace(triggered_id="ivm-btn-cancel", triggered=[{"value": 1}]))
        c_out = vm.cb_apply_or_cancel_visual_mapper(0, 1, sample_draft, {"is_active": False}, {"can_edit": True})
        assert c_out == (False, no_update, no_update, no_update, no_update, no_update)

        # 5. VIEWER blocked on Apply server-side
        monkeypatch.setattr(vm, "get_current_ctx", lambda: viewer_ctx)
        monkeypatch.setattr(vm.dash, "ctx", SimpleNamespace(triggered_id="ivm-btn-apply", triggered=[{"value": 1}]))
        v_out = vm.cb_apply_or_cancel_visual_mapper(1, 0, sample_draft, {"is_active": False}, {"can_edit": False})
        assert v_out[0] is no_update and v_out[5][0]["color"] == "red"

        # 6. Active API blocked on Apply (SEC-001)
        monkeypatch.setattr(vm, "get_current_ctx", lambda: admin_ctx)
        a_out = vm.cb_apply_or_cancel_visual_mapper(1, 0, sample_draft, {"id": 1, "is_active": True}, {"can_edit": True})
        assert a_out[0] is no_update and a_out[5][0]["color"] == "red"

        # 7. Missing dataset_id on target rejected clearly
        bad_ds_draft = {
            "rules": {},
            "targets": [{"step_order": 1, "target_name": "Thiếu DS", "target_dataset_id": ""}],
            "post_action": {},
        }
        ds_out = vm.cb_apply_or_cancel_visual_mapper(1, 0, bad_ds_draft, {"is_active": False}, {"can_edit": True})
        assert ds_out[0] is no_update and "Dataset đích" in ds_out[5][0]["message"]

        # 8. Existing saved API: Apply persists response_templates + rules + targets DIRECTLY to DB
        from app.services.inbound_api import get_inbound_api, list_inbound_apis

        apis_res = list_inbound_apis(admin_ctx, engine=engine)
        assert apis_res.ok and apis_res.data
        existing_api_id = int(apis_res.data[0]["id"])
        det_res = get_inbound_api(admin_ctx, existing_api_id, engine=engine)
        assert det_res.ok and isinstance(det_res.data, dict)
        existing_detail = det_res.data
        orig_rv = int(existing_detail["row_version"])

        persist_draft = {
            "rules": existing_detail.get("validation_rules") or {},
            "targets": list(existing_detail.get("targets") or []),
            "post_action": {
                **(existing_detail.get("post_action_config") or {}),
                "response_templates": {
                    "POST:SUCCESS": {
                        "http_status": 201,
                        "headers": {"X-Record-Id": "{{$master[0].__ID}}"},
                        "body_template": {
                            "responseCode": "00",
                            "id": "{{$master[0].__ID}}",
                            "inserted": "{{$result.inserted}}",
                        },
                    }
                },
            },
        }
        ok_out = vm.cb_apply_or_cancel_visual_mapper(1, 0, persist_draft, existing_detail, {"can_edit": True})
        assert ok_out[0] is False  # Modal đóng
        assert ok_out[3]["response_templates"]["POST:SUCCESS"]["http_status"] == 201
        assert isinstance(ok_out[4], dict) and int(ok_out[4]["row_version"]) == orig_rv + 1
        assert "SECRET_ENC" not in ok_out[4]
        assert ok_out[5][0]["color"] == "teal"

        # Xác nhận đọc lại từ CSDL vẫn giữ nguyên mẫu Response vừa lưu
        reloaded = get_inbound_api(admin_ctx, existing_api_id, engine=engine)
        assert reloaded.ok and isinstance(reloaded.data, dict)
        assert reloaded.data["post_action_config"]["response_templates"]["POST:SUCCESS"]["http_status"] == 201
        assert int(reloaded.data["row_version"]) == orig_rv + 1
    finally:
        engine.dispose()
        clear_perm_cache()
        invalidate_user_session_cache()
        get_settings.cache_clear()
