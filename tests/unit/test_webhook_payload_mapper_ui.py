"""Unit tests cho Component Modal 3 cột Visual Webhook Payload Mapper (Bước 3B Task 126)."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import dash
import pytest
from sqlalchemy import create_engine, select

from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.core.session import invalidate_user_session_cache
from app.db.helpers import pk_from_insert
from app.db.metadata import metadata, recon_audit_log, recon_user, recon_webhook_subscription
from app.engine.catalog import invalidate_catalog_cache
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache

ROOT = Path(__file__).resolve().parent.parent.parent
WPM_PY = ROOT / "app" / "ui" / "components" / "webhook_payload_mapper.py"
WPM_CSS = ROOT / "app" / "ui" / "assets" / "webhook_payload_mapper.css"
WPM_JS = ROOT / "app" / "ui" / "assets" / "webhook_payload_mapper.js"
TOKENS_CSS = ROOT / "designs" / "tokens.css"


def _walk_nodes(node: Any) -> list[Any]:
    out: list[Any] = []
    if node is None or isinstance(node, (str, int, float, bool)):
        return out
    if isinstance(node, (list, tuple)):
        for item in node:
            out.extend(_walk_nodes(item))
        return out
    out.append(node)
    children = getattr(node, "children", None)
    if children is not None:
        out.extend(_walk_nodes(children))
    for prop in ("leftSection", "rightSection", "title"):
        pval = getattr(node, prop, None)
        if pval is not None and not isinstance(pval, (str, int, float, bool)):
            out.extend(_walk_nodes(pval))
    return out


def _find_by_id(root: Any, target_id: str) -> Any | None:
    for n in _walk_nodes(root):
        if getattr(n, "id", None) == target_id:
            return n
    return None


@pytest.fixture
def wpm_ui_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    invalidate_catalog_cache()
    clear_perm_cache()

    db_file = tmp_path / "wpm_ui_test.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-wpm-ui-126")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    sync_from_code(engine)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    from tests.conftest import seed_perm_basics

    with engine.begin() as conn:
        u_admin = pk_from_insert(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="admin_wpm",
                    FULL_NAME="Admin WPM",
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        u_op = pk_from_insert(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="operator_wpm",
                    FULL_NAME="Operator WPM",
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        seed_perm_basics(
            engine,
            {u_admin: ["ADMIN"], u_op: ["OPERATOR"]},
            conn=conn,
        )

    admin_ctx = Ctx(user_id=u_admin, username="admin_wpm", full_name="Admin WPM", roles=[Role.ADMIN])
    op_ctx = Ctx(user_id=u_op, username="operator_wpm", full_name="Operator WPM", roles=[Role.OPERATOR])

    try:
        yield {
            "engine": engine,
            "admin": admin_ctx,
            "operator": op_ctx,
        }
    finally:
        engine.dispose()
        invalidate_catalog_cache()
        clear_perm_cache()


# ─── Static & Architectural Guards (UI-001, UI-007, UI-010, CAND-UI-004, Dark Mode, Security) ─


def test_wpm_component_ui_001_no_pages_import() -> None:
    """UI-001: Component trong app/ui/components/ tuyệt đối không import từ app/ui/pages/*."""
    tree = ast.parse(WPM_PY.read_text(encoding="utf-8"))
    bad_imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("app.ui.pages"):
                    bad_imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod.startswith("app.ui.pages"):
                bad_imports.append(mod)
    assert not bad_imports, f"Vi phạm UI-001: {bad_imports}"


def test_wpm_modal_structure_ui_007_ui_010_and_cand_ui_004() -> None:
    """Kiểm tra cấu trúc Modal 3 cột chuẩn UI-010, nhãn sạch UI-007, không ID -body (CAND-UI-004) và không dấu chấm than."""
    from app.ui.components.webhook_payload_mapper import render_webhook_payload_mapper_modal

    root = render_webhook_payload_mapper_modal()
    modal = _find_by_id(root, "wpm-modal")
    assert modal is not None
    assert getattr(modal, "opened", None) is False
    assert getattr(modal, "size", None) == "94vw"

    modal_root = _find_by_id(modal, "wpm-modal-root")
    assert modal_root is not None
    assert "wpm-root" in str(getattr(modal_root, "className", ""))

    # UI-010: lưới 3 cột, 3 thẻ cột độc lập, footer và class .wpm-code-wrap khớp JS applyModeVisibility
    modal_nodes = _walk_nodes(modal)
    grid_nodes = [n for n in modal_nodes if "wpm-grid-3col" in str(getattr(n, "className", ""))]
    col_cards = [n for n in modal_nodes if "wpm-col-card" in str(getattr(n, "className", ""))]
    scroll_panes = [n for n in modal_nodes if "wpm-col-scroll" in str(getattr(n, "className", ""))]
    footer_nodes = [n for n in modal_nodes if "wpm-footer" in str(getattr(n, "className", ""))]
    assert len(grid_nodes) == 1
    assert len(col_cards) == 3
    assert len(scroll_panes) >= 4
    assert len(footer_nodes) == 1

    code_wrap = _find_by_id(modal, "wpm-code-editor-wrap")
    assert code_wrap is not None
    code_wrap_cls = str(getattr(code_wrap, "className", ""))
    assert "wpm-code-wrap" in code_wrap_cls
    assert "wpm-hidden" in code_wrap_cls

    # Đủ toàn bộ DOM ID & Store ID cần thiết khớp webhook_payload_mapper.js
    required_ids = (
        "wpm-context-store",
        "wpm-sync-template-store",
        "wpm-latest-template-store",
        "wpm-imported-store",
        "wpm-copy-done-store",
        "wpm-event-select",
        "wpm-source-search",
        "wpm-source-tree-host",
        "wpm-preset-teams-btn",
        "wpm-preset-slack-btn",
        "wpm-preset-erp-btn",
        "wpm-import-toggle-btn",
        "wpm-mode-segmented",
        "wpm-tree-parse-notice",
        "wpm-import-panel",
        "wpm-import-input",
        "wpm-import-apply-btn",
        "wpm-import-close-btn",
        "wpm-import-error",
        "wpm-tree-editor-host",
        "wpm-raw-json-input",
        "wpm-preview-status-badge",
        "wpm-copy-preview-btn",
        "wpm-preview-error-slot",
        "wpm-live-preview-pre",
        "wpm-cancel-btn",
        "wpm-apply-btn",
    )
    for req_id in required_ids:
        assert _find_by_id(root, req_id) is not None, f"Thiếu phần tử id={req_id}"

    apply_btn = _find_by_id(root, "wpm-apply-btn")
    assert apply_btn is not None
    assert getattr(apply_btn, "children", None) == "Áp dụng & Lưu"

    # CAND-UI-004: không ID hậu tố -body bên trong dmc.Modal
    bad_body_ids = [
        str(getattr(n, "id", ""))
        for n in modal_nodes
        if isinstance(getattr(n, "id", None), str) and str(getattr(n, "id", "")).endswith("-body")
    ]
    assert not bad_body_ids, f"Vi phạm CAND-UI-004: {bad_body_ids}"

    # UI-007 & quy chuẩn copy: label sạch 1 dòng, không VD:, không {{, không hằng kỹ thuật, không !
    for n in _walk_nodes(root):
        lbl = getattr(n, "label", None)
        if isinstance(lbl, str):
            assert "\n" not in lbl
            assert "VD:" not in lbl
            assert "{{" not in lbl
            assert "(CODE)" not in lbl
            assert "CUSTOM_JSON" not in lbl
            assert "!" not in lbl
        children_val = getattr(n, "children", None)
        if isinstance(children_val, str):
            assert "!" not in children_val


def test_wpm_dark_mode_tokens_and_js_security_guards() -> None:
    """Guard Dark Mode & Security: không c='dark', không hex cứng trong .py/.css, mọi token tồn tại, JS không dùng innerHTML/eval."""
    py_text = WPM_PY.read_text(encoding="utf-8")
    css_text = WPM_CSS.read_text(encoding="utf-8")
    js_text = WPM_JS.read_text(encoding="utf-8")
    tokens_text = TOKENS_CSS.read_text(encoding="utf-8")

    # Không c="dark" hay hex cứng trong .py
    assert 'c="dark"' not in py_text
    assert "c='dark'" not in py_text
    hex_pat = re.compile(r"#[0-9a-fA-F]{3,6}\b")
    for idx, line in enumerate(py_text.splitlines(), 1):
        if line.strip().startswith("#"):
            continue
        assert not hex_pat.search(line), f"Hex cứng trong {WPM_PY.name}:{idx}: {line.strip()}"

    # Không hex cứng trong .css và mọi var(--...) phải tồn tại trong designs/tokens.css hoặc --mantine-*
    defined_vars = set(re.findall(r"--([a-zA-Z0-9_-]+)\s*:", tokens_text))
    for idx, line in enumerate(css_text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("/*") or stripped.startswith("*"):
            continue
        assert not hex_pat.search(stripped), f"Hex cứng trong {WPM_CSS.name}:{idx}: {stripped}"
        for m in re.finditer(r"var\(--([a-zA-Z0-9_-]+)", stripped):
            var_name = m.group(1)
            if not var_name.startswith("mantine-"):
                assert var_name in defined_vars, f"Biến CSS chưa định nghĩa trong {WPM_CSS.name}:{idx}: --{var_name}"

    # Security guard trên .js: không sink HTML hay eval động và không chứa dead CSS/DOM IDs
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function("):
        assert forbidden not in js_text, f"Phát hiện sink không an toàn '{forbidden}' trong {WPM_JS.name}"
    assert "createElementNS" in js_text
    assert "http://www.w3.org/2000/svg" in js_text
    assert "wpm-latest-template-store" in js_text
    assert ".wpm-toolbar" not in css_text
    for expected_cls in (
        ".wpm-node-icon-btn",
        ".wpm-node-toggle-btn",
        ".wpm-node-collapsed-badge",
        "[data-tooltip]:hover::after",
    ):
        assert expected_cls in css_text, f"Thiếu style '{expected_cls}' trong {WPM_CSS.name}"
    for dead_id in ("wpm-visual-pane", "wpm-code-pane", "wpm-code-editor-host"):
        assert dead_id not in js_text, f"Còn sót DOM ID không tồn tại '{dead_id}' trong {WPM_JS.name}"


# ─── Server Callback Tests ───────────────────────────────────────────────────


def test_wpm_open_modal_valid_and_broken_templates_and_cancel(
    wpm_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mở Modal với template hợp lệ (-> visual), template lỗi cú pháp (-> code + cảnh báo), chặn người dùng không có quyền và đóng bằng nút Hủy."""
    import app.ui.components.webhook_payload_mapper as wpm

    admin: Ctx = wpm_ui_env["admin"]
    operator: Ctx = wpm_ui_env["operator"]

    def _set_trig(trig_id: str) -> None:
        monkeypatch.setattr(
            wpm.dash,
            "callback_context",
            SimpleNamespace(triggered=[{"prop_id": f"{trig_id}.n_clicks", "value": 1}], triggered_id=trig_id),
        )

    # 1. Chưa đăng nhập -> không mở Modal, trả toast lỗi
    monkeypatch.setattr(wpm, "get_current_ctx", lambda: None)
    _set_trig("ig-out-open-mapper-btn")
    anon_out = wpm.handle_wpm_open_or_event_change(1, None, None, None, ["REPORT_EXPORT_READY"], False, None, None, None)
    assert anon_out[0] is dash.no_update
    assert isinstance(anon_out[13], list) and anon_out[13][0]["color"] == "red"

    # 2. OPERATOR không có quyền menu integrations -> service từ chối, Modal giữ đóng
    monkeypatch.setattr(wpm, "get_current_ctx", lambda: operator)
    _set_trig("ig-out-open-mapper-btn")
    op_out = wpm.handle_wpm_open_or_event_change(1, None, None, None, ["REPORT_EXPORT_READY"], False, None, None, None)
    assert op_out[0] is dash.no_update
    assert isinstance(op_out[13], list) and op_out[13][0]["color"] == "red"

    # 3. ADMIN mở Modal với template hợp lệ -> opened=True, mode='visual', nạp đủ source_tree & 3 presets & Live Preview
    monkeypatch.setattr(wpm, "get_current_ctx", lambda: admin)
    valid_tpl = '{\n  "ev": "{{event_type}}",\n  "rows": {{data.row_count | 0}}\n}'
    _set_trig("ig-out-open-mapper-btn")
    out_ok = wpm.handle_wpm_open_or_event_change(
        1,
        "INGEST_COMPLETED",
        None,
        valid_tpl,
        ["REPORT_EXPORT_READY", "INGEST_COMPLETED"],
        False,
        None,
        None,
        None,
    )
    assert out_ok[0] is True
    assert out_ok[2] == "REPORT_EXPORT_READY"
    ev_vals = [opt["value"] for opt in out_ok[1]]
    assert "REPORT_EXPORT_READY" in ev_vals
    assert "AUDIT.USER.CREATE_USER" in ev_vals

    ctx_store = out_ok[3]
    assert ctx_store["sample_event_type"] == "REPORT_EXPORT_READY"
    assert ctx_store["preserve_template_on_event_change"] is False
    assert ctx_store["_seq"] == 1
    assert isinstance(ctx_store["source_tree"], list) and len(ctx_store["source_tree"]) > 0
    preset_keys = {p["key"] for p in ctx_store["presets"]}
    assert preset_keys == {"TEAMS_ADAPTIVE_CARD", "SLACK_BLOCK_KIT", "ERP_FLAT_JSON"}
    assert out_ok[4] == "visual"
    assert out_ok[5] == valid_tpl
    preview_parsed = json.loads(out_ok[6])
    assert preview_parsed["ev"] == "REPORT_EXPORT_READY"
    assert isinstance(preview_parsed["rows"], int)
    assert out_ok[7] is None
    assert out_ok[8] == "Hợp lệ"
    assert out_ok[9] == "teal"
    assert len(out_ok) == 16
    assert out_ok[14] is None
    assert out_ok[15] is None

    # 4. ADMIN mở Modal với template bị lỗi cú pháp -> tự chuyển sang mode='code' và hiển thị lỗi ở cột phải
    broken_tpl = '{"broken": {{data.row_count'
    _set_trig("ig-out-open-mapper-btn")
    out_bad = wpm.handle_wpm_open_or_event_change(
        2,
        "REPORT_EXPORT_READY",
        None,
        broken_tpl,
        ["REPORT_EXPORT_READY"],
        False,
        ctx_store,
        None,
        None,
    )
    assert out_bad[0] is True
    assert out_bad[3]["parse_error"]
    assert out_bad[3]["_seq"] == 2
    assert out_bad[4] == "code"
    assert out_bad[5] == broken_tpl
    assert out_bad[7] is not None
    assert out_bad[8] == "Lỗi cú pháp"
    assert out_bad[9] == "red"
    assert out_bad[14] is None
    assert out_bad[15] is None

    # 5. Bấm Hủy -> đóng Modal và reset cả wpm-sync-template-store lẫn wpm-latest-template-store về None
    _set_trig("wpm-cancel-btn")
    out_cancel = wpm.handle_wpm_open_or_event_change(
        2,
        "REPORT_EXPORT_READY",
        1,
        broken_tpl,
        None,
        True,
        out_bad[3],
        broken_tpl,
        {"template": valid_tpl, "mode": "visual", "compile_error": "Khóa JSON 'a' bị trùng lặp.", "_ts": 10},
        {"template": valid_tpl, "mode": "visual", "compile_error": None, "_ts": 11},
        "visual",
    )
    assert len(out_cancel) == 16
    assert out_cancel[0] is False
    assert all(x is dash.no_update for x in out_cancel[1:14])
    assert out_cancel[14] is None
    assert out_cancel[15] is None


def test_wpm_change_sample_event_preserves_in_progress_template_api_001(
    wpm_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """API-001: Đổi sự kiện mẫu khi Modal đang mở phải cập nhật cây nguồn & Live Preview nhưng GIỮ NGUYÊN mẫu người dùng đang soạn và không ghi đè tab chế độ."""
    import app.ui.components.webhook_payload_mapper as wpm

    admin: Ctx = wpm_ui_env["admin"]
    monkeypatch.setattr(wpm, "get_current_ctx", lambda: admin)
    monkeypatch.setattr(
        wpm.dash,
        "callback_context",
        SimpleNamespace(
            triggered=[{"prop_id": "wpm-event-select.value", "value": "AUDIT.USER.CREATE_USER"}],
            triggered_id="wpm-event-select",
        ),
    )

    in_progress_tpl = '{"actor": "{{data.actor | \'unknown\'}}", "action": "{{data.action | \'-\'}}"}'
    prev_ctx = {"sample_event_type": "REPORT_EXPORT_READY", "_seq": 3, "initial_template": '{"old": 1}'}

    out = wpm.handle_wpm_open_or_event_change(
        1,
        "AUDIT.USER.CREATE_USER",
        None,
        '{"form_old": 1}',
        ["REPORT_EXPORT_READY"],
        True,
        prev_ctx,
        '{"stale_hidden_textarea": 1}',
        {"template": '{"stale_sync": 1}', "mode": "visual", "_ts": 100},
        {"template": in_progress_tpl, "mode": "visual", "compile_error": None, "_ts": 200},
        "visual",
    )

    assert len(out) == 16
    # Không đóng/mở lại Modal, không ghi đè wpm-mode-segmented hay wpm-raw-json-input
    assert out[0] is dash.no_update
    assert out[4] is dash.no_update
    assert out[5] is dash.no_update
    assert out[14] is dash.no_update
    assert out[15] is dash.no_update

    new_ctx = out[3]
    assert new_ctx["sample_event_type"] == "AUDIT.USER.CREATE_USER"
    assert new_ctx["preserve_template_on_event_change"] is True
    assert new_ctx["_seq"] == 4
    # Cây nguồn đã cập nhật chứa trường data.entity / data.action của Audit
    src_paths = [
        child["path"]
        for node in new_ctx["source_tree"]
        for child in ([node] + list(node.get("children") or []))
    ]
    assert "data.entity" in src_paths
    assert "data.action" in src_paths

    # Live Preview dựng bằng in_progress_tpl với dữ liệu mẫu AUDIT.USER.CREATE_USER
    rendered = json.loads(out[6])
    assert rendered["action"] == "CREATE_USER"
    assert out[7] is None
    assert out[8] == "Hợp lệ"
    assert out[9] == "teal"

    # Nếu chọn lại đúng sự kiện hiện hành hoặc Modal đang đóng -> trả toàn bộ dash.no_update
    out_same = wpm.handle_wpm_open_or_event_change(
        1, "AUDIT.USER.CREATE_USER", None, None, None, True, new_ctx, in_progress_tpl, None
    )
    assert all(x is dash.no_update for x in out_same)

    out_closed = wpm.handle_wpm_open_or_event_change(
        1, "INGEST_COMPLETED", None, None, None, False, new_ctx, in_progress_tpl, None
    )
    assert all(x is dash.no_update for x in out_closed)


def test_wpm_live_preview_import_sample_apply_and_copy_callbacks(
    wpm_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm tra Live Preview (hợp lệ/lỗi), Nhập JSON mẫu đối tác (hợp lệ/lỗi), Áp dụng về biểu mẫu (hợp lệ/lỗi) và toast sao chép."""
    import app.ui.components.webhook_payload_mapper as wpm

    admin: Ctx = wpm_ui_env["admin"]
    monkeypatch.setattr(wpm, "get_current_ctx", lambda: admin)

    # 1. Live Preview hợp lệ từ wpm-sync-template-store
    pre_ok, err_ok, b_lbl_ok, b_col_ok = wpm.handle_wpm_live_preview(
        {"template": '{"msg": "Dataset {{data.dataset_code}}", "total": {{data.total_rows | 0}}}', "mode": "visual", "_ts": 1},
        "INGEST_COMPLETED",
        True,
    )
    parsed_live = json.loads(pre_ok)
    assert "Dataset " in parsed_live["msg"]
    assert isinstance(parsed_live["total"], int)
    assert err_ok is None
    assert b_lbl_ok == "Hợp lệ" and b_col_ok == "teal"

    # 2. Live Preview lỗi cú pháp -> giữ dữ liệu cũ (dash.no_update), hiện Alert đỏ + badge Lỗi cú pháp
    pre_bad, err_bad, b_lbl_bad, b_col_bad = wpm.handle_wpm_live_preview(
        {"template": '{"unclosed": {{data.total_rows', "mode": "code", "_ts": 2},
        "INGEST_COMPLETED",
        True,
    )
    assert pre_bad is dash.no_update
    assert err_bad is not None
    assert b_lbl_bad == "Lỗi cú pháp" and b_col_bad == "red"

    # 3. Nhập JSON mẫu đối tác không hợp lệ -> hiện lỗi trong wpm-import-error, giữ nguyên panel
    imp_bad = wpm.handle_wpm_import_sample(1, "{khong phai json", "INGEST_COMPLETED")
    assert imp_bad[0] is dash.no_update
    assert imp_bad[6] is dash.no_update
    assert imp_bad[7] is not None
    assert "Alert" in type(imp_bad[7]).__name__

    # 4. Nhập JSON mẫu đối tác hợp lệ -> đẩy vào wpm-imported-store, cập nhật Live Preview, đóng panel & toast thành công
    partner_json = '{"channel": "#ops", "count": 10, "active": true, "meta": {"env": "prod"}}'
    imp_ok = wpm.handle_wpm_import_sample(2, partner_json, "INGEST_COMPLETED")
    assert isinstance(imp_ok[0], dict)
    assert imp_ok[0]["tree"]["type"] == "object"
    assert '"channel": "#ops"' in imp_ok[0]["template"]
    assert imp_ok[1] == imp_ok[0]["template"]
    assert json.loads(imp_ok[2]) == {"channel": "#ops", "count": 10, "active": True, "meta": {"env": "prod"}}
    assert imp_ok[3] is None
    assert imp_ok[4] == "Hợp lệ" and imp_ok[5] == "teal"
    assert "wpm-hidden" in imp_ok[6]
    assert imp_ok[7] is None
    assert imp_ok[8] == ""
    assert isinstance(imp_ok[9], list) and imp_ok[9][0]["color"] == "teal"
    assert len(imp_ok) == 12
    assert imp_ok[10] is None
    assert isinstance(imp_ok[11], dict) and imp_ok[11]["template"] == imp_ok[0]["template"]
    assert imp_ok[11]["mode"] == "visual" and imp_ok[11]["compile_error"] is None

    # 5. Bấm Áp dụng khi mẫu bị lỗi cú pháp -> KHÔNG ghi rác về ig-out-payload-template, giữ Modal mở & báo lỗi
    app_bad = wpm.handle_wpm_apply_to_form(
        1,
        '{"bad": {{data.missing',
        None,
        None,
        "INGEST_COMPLETED",
    )
    assert len(app_bad) == 10
    assert app_bad[0] is dash.no_update
    assert app_bad[1] is dash.no_update
    assert app_bad[3] is not None
    assert app_bad[4] == "Lỗi cú pháp" and app_bad[5] == "red"
    assert isinstance(app_bad[6], list) and app_bad[6][0]["color"] == "red"
    assert app_bad[7] is dash.no_update
    assert app_bad[8] is dash.no_update
    assert app_bad[9] is dash.no_update

    # 6. Bấm Áp dụng khi đang tạo mới Subscription (selected_sub_id=None) -> ghi về biểu mẫu, đóng Modal & toast hướng dẫn
    final_tpl = '{\n  "event": "{{event_type}}",\n  "rows": {{data.total_rows | 0}}\n}'
    app_ok = wpm.handle_wpm_apply_to_form(
        2,
        None,
        {"template": final_tpl, "mode": "visual", "_ts": 99},
        None,
        "INGEST_COMPLETED",
    )
    assert len(app_ok) == 10
    assert app_ok[0] == final_tpl
    assert app_ok[1] is False
    assert json.loads(app_ok[2])["event"] == "INGEST_COMPLETED"
    assert app_ok[3] is None
    assert app_ok[4] == "Hợp lệ" and app_ok[5] == "teal"
    assert isinstance(app_ok[6], list) and app_ok[6][0]["color"] == "teal"
    assert "Lưu đăng ký" in app_ok[6][0]["message"]
    assert app_ok[7] == "CUSTOM_JSON"
    assert app_ok[8] is dash.no_update
    assert app_ok[9] is dash.no_update

    # 7. Toast sao chép JSON xem trước
    toast_cp = wpm.handle_wpm_copy_toast({"ok": True, "copied": True, "ts": 123})
    assert isinstance(toast_cp, list) and toast_cp[0]["color"] == "teal"
    assert wpm.handle_wpm_copy_toast({"ok": False, "copied": False}) is dash.no_update


def test_wpm_visual_compile_error_blocks_preview_and_apply(
    wpm_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finding #1: Khi cây Trực quan có compile_error, cả Live Preview và Apply phải từ chối ngay, không ghi template cũ."""
    import app.ui.components.webhook_payload_mapper as wpm

    admin: Ctx = wpm_ui_env["admin"]
    monkeypatch.setattr(wpm, "get_current_ctx", lambda: admin)

    stale_valid_tpl = '{"event": "{{event_type}}"}'
    err_msg = "Khóa JSON 'event' bị trùng lặp trong cùng đối tượng."
    sync_err_payload = {
        "template": stale_valid_tpl,
        "mode": "visual",
        "compile_error": err_msg,
        "_ts": 555,
    }

    # 1. Live Preview giữ nguyên khung cũ và hiển thị đúng lỗi biên dịch
    pre_val, err_slot, badge_lbl, badge_col = wpm.handle_wpm_live_preview(
        sync_err_payload,
        "INGEST_COMPLETED",
        True,
    )
    assert pre_val is dash.no_update
    assert err_slot is not None
    assert err_msg in str(err_slot)
    assert badge_lbl == "Lỗi cú pháp"
    assert badge_col == "red"

    # 2. Áp dụng ở chế độ Trực quan -> từ chối, giữ Modal mở, không ghi ig-out-payload-template
    app_blocked = wpm.handle_wpm_apply_to_form(
        1,
        stale_valid_tpl,
        sync_err_payload,
        None,
        "INGEST_COMPLETED",
        "visual",
    )
    assert len(app_blocked) == 10
    assert app_blocked[0] is dash.no_update
    assert app_blocked[1] is dash.no_update
    assert app_blocked[2] is dash.no_update
    assert app_blocked[3] is not None and err_msg in str(app_blocked[3])
    assert app_blocked[4] == "Lỗi cú pháp" and app_blocked[5] == "red"
    assert isinstance(app_blocked[6], list) and app_blocked[6][0]["color"] == "red"
    assert app_blocked[7] is dash.no_update

    # 2b. Áp dụng ở chế độ Trực quan khi compile_error nằm trong wpm-latest-template-store (0ms) -> cũng từ chối ngay
    app_blocked_latest = wpm.handle_wpm_apply_to_form(
        1,
        stale_valid_tpl,
        {"template": stale_valid_tpl, "mode": "visual", "compile_error": None, "_ts": 500},
        None,
        "INGEST_COMPLETED",
        "visual",
        {"template": stale_valid_tpl, "mode": "visual", "compile_error": err_msg, "_ts": 600},
    )
    assert len(app_blocked_latest) == 10
    assert app_blocked_latest[0] is dash.no_update
    assert app_blocked_latest[1] is dash.no_update
    assert app_blocked_latest[3] is not None and err_msg in str(app_blocked_latest[3])

    # 3. Nếu đang ở tab Mã JSON (code) với chuỗi hợp lệ -> vẫn cho phép áp dụng bình thường
    app_code_ok = wpm.handle_wpm_apply_to_form(
        2,
        stale_valid_tpl,
        sync_err_payload,
        None,
        "INGEST_COMPLETED",
        "code",
    )
    assert len(app_code_ok) == 10
    assert app_code_ok[0] == stale_valid_tpl
    assert app_code_ok[1] is False
    assert app_code_ok[4] == "Hợp lệ" and app_code_ok[5] == "teal"
    assert app_code_ok[7] == "CUSTOM_JSON"


def test_wpm_apply_persists_direct_db_insert_update_delete_and_guards(
    wpm_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm chứng vòng đời DB thực tế khi bấm Áp dụng & Lưu trên Subscription đã có: INSERT/UPDATE object & key, DELETE key, STALE_DATA và RBAC."""
    import app.ui.components.webhook_payload_mapper as wpm
    from app.services.webhook_outbound import create_webhook_subscription

    engine = wpm_ui_env["engine"]
    admin: Ctx = wpm_ui_env["admin"]
    operator: Ctx = wpm_ui_env["operator"]

    create_res = create_webhook_subscription(
        admin,
        {
            "code": "WPM_DB_PERSIST_01",
            "name": "Webhook Test Persist Mapper",
            "target_url": "https://10.10.10.10/hooks/recon",
            "events": ["INGEST_COMPLETED"],
            "allow_private_net": True,
            "payload_mode": "STANDARD",
        },
    )
    assert create_res.ok and create_res.data
    sub_id = int(create_res.data["id"])
    assert int(create_res.data["row_version"]) == 1

    monkeypatch.setattr(wpm, "get_current_ctx", lambda: admin)

    # 1. Thêm object & key mới trong visual mode (trong khi raw_json_val đang giữ chuỗi stale từ textarea ẩn)
    stale_textarea_tpl = '{"old_stale_key": "must_not_win"}'
    inserted_tpl = json.dumps(
        {
            "event": "{{event_type}}",
            "doi_tuong_1": {
                "truong_moi_1": "{{data.dataset_code}}",
                "so_dong": 123,
            },
        },
        indent=2,
        ensure_ascii=False,
    )
    resolved = wpm._resolve_working_template(
        stale_textarea_tpl,
        {"template": '{"older_sync": 1}', "mode": "visual", "_ts": 100},
        {"initial_template": stale_textarea_tpl},
        latest_data={"template": inserted_tpl, "mode": "visual", "compile_error": None, "_ts": 200},
        cur_mode="visual",
    )
    assert resolved == inserted_tpl

    out_ins = wpm.handle_wpm_apply_to_form(
        1,
        stale_textarea_tpl,
        {"template": '{"older_sync": 1}', "mode": "visual", "compile_error": None, "_ts": 100},
        {"initial_template": stale_textarea_tpl},
        "INGEST_COMPLETED",
        "visual",
        {"template": inserted_tpl, "mode": "visual", "compile_error": None, "_ts": 200},
        sub_id,
        1,
        5,
    )
    assert len(out_ins) == 10
    assert out_ins[0] == inserted_tpl
    assert out_ins[1] is False
    assert out_ins[3] is None
    assert out_ins[4] == "Hợp lệ" and out_ins[5] == "teal"
    assert isinstance(out_ins[6], list) and out_ins[6][0]["color"] == "teal"
    assert "cơ sở dữ liệu" in out_ins[6][0]["message"]
    assert out_ins[7] == "CUSTOM_JSON"
    assert out_ins[8] == 2
    assert out_ins[9] == 6

    with engine.connect() as conn:
        row_v2 = (
            conn.execute(select(recon_webhook_subscription).where(recon_webhook_subscription.c.ID == sub_id))
            .mappings()
            .first()
        )
        assert row_v2 is not None
        assert row_v2["PAYLOAD_MODE"] == "CUSTOM_JSON"
        assert row_v2["PAYLOAD_TEMPLATE"] == inserted_tpl
        assert "doi_tuong_1" in str(row_v2["PAYLOAD_TEMPLATE"])
        assert "truong_moi_1" in str(row_v2["PAYLOAD_TEMPLATE"])
        assert int(row_v2["ROW_VERSION"]) == 2

        audit_rows = (
            conn.execute(
                select(recon_audit_log).where(
                    recon_audit_log.c.ENTITY == "RECON_WEBHOOK_SUBSCRIPTION",
                    recon_audit_log.c.ENTITY_ID == str(sub_id),
                    recon_audit_log.c.ACTION == "UPDATE",
                )
            )
            .mappings()
            .all()
        )
        assert len(audit_rows) >= 1

    # 2. Xóa khóa & đối tượng vừa thêm và lưu lại với row_version=2 -> DB xóa sạch, ROW_VERSION lên 3
    deleted_tpl = json.dumps({"event": "{{event_type}}"}, indent=2, ensure_ascii=False)
    out_del = wpm.handle_wpm_apply_to_form(
        2,
        inserted_tpl,
        {"template": inserted_tpl, "mode": "visual", "compile_error": None, "_ts": 250},
        {"initial_template": inserted_tpl},
        "INGEST_COMPLETED",
        "visual",
        {"template": deleted_tpl, "mode": "visual", "compile_error": None, "_ts": 300},
        sub_id,
        2,
        6,
    )
    assert out_del[0] == deleted_tpl
    assert out_del[1] is False
    assert out_del[7] == "CUSTOM_JSON"
    assert out_del[8] == 3
    assert out_del[9] == 7

    with engine.connect() as conn:
        row_v3 = (
            conn.execute(select(recon_webhook_subscription).where(recon_webhook_subscription.c.ID == sub_id))
            .mappings()
            .first()
        )
        assert row_v3 is not None
        assert row_v3["PAYLOAD_TEMPLATE"] == deleted_tpl
        assert "doi_tuong_1" not in str(row_v3["PAYLOAD_TEMPLATE"])
        assert int(row_v3["ROW_VERSION"]) == 3

    # 3. row_version cũ (STALE_DATA) -> giữ Modal mở, báo lỗi, không ghi đè DB
    overwrite_tpl = '{"should_not_save": true}'
    out_stale = wpm.handle_wpm_apply_to_form(
        3,
        overwrite_tpl,
        None,
        None,
        "INGEST_COMPLETED",
        "visual",
        {"template": overwrite_tpl, "mode": "visual", "compile_error": None, "_ts": 400},
        sub_id,
        1,
        7,
    )
    assert out_stale[0] is dash.no_update
    assert out_stale[1] is dash.no_update
    assert out_stale[3] is not None
    assert out_stale[5] == "red"
    assert isinstance(out_stale[6], list) and out_stale[6][0]["color"] == "red"
    assert out_stale[8] is dash.no_update
    assert out_stale[9] is dash.no_update

    with engine.connect() as conn:
        row_after_stale = (
            conn.execute(select(recon_webhook_subscription).where(recon_webhook_subscription.c.ID == sub_id))
            .mappings()
            .first()
        )
        assert row_after_stale is not None
        assert row_after_stale["PAYLOAD_TEMPLATE"] == deleted_tpl
        assert int(row_after_stale["ROW_VERSION"]) == 3

    # 4. User không phải ADMIN (OPERATOR) -> giữ Modal mở, báo lỗi, không ghi đè DB
    monkeypatch.setattr(wpm, "get_current_ctx", lambda: operator)
    out_forbid = wpm.handle_wpm_apply_to_form(
        4,
        overwrite_tpl,
        None,
        None,
        "INGEST_COMPLETED",
        "visual",
        {"template": overwrite_tpl, "mode": "visual", "compile_error": None, "_ts": 500},
        sub_id,
        3,
        7,
    )
    assert out_forbid[0] is dash.no_update
    assert out_forbid[1] is dash.no_update
    assert out_forbid[5] == "red"
    assert isinstance(out_forbid[6], list) and out_forbid[6][0]["color"] == "red"

    with engine.connect() as conn:
        row_after_forbid = (
            conn.execute(select(recon_webhook_subscription).where(recon_webhook_subscription.c.ID == sub_id))
            .mappings()
            .first()
        )
        assert row_after_forbid is not None
        assert row_after_forbid["PAYLOAD_TEMPLATE"] == deleted_tpl
        assert int(row_after_forbid["ROW_VERSION"]) == 3


def test_wpm_event_change_with_empty_raw_json_reports_error_no_default_fallback(
    wpm_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finding #10: Đổi sự kiện mẫu khi người dùng đã xóa trắng Mã JSON phải báo lỗi mẫu rỗng, không tự fallback mẫu mặc định."""
    import app.ui.components.webhook_payload_mapper as wpm

    admin: Ctx = wpm_ui_env["admin"]
    monkeypatch.setattr(wpm, "get_current_ctx", lambda: admin)
    monkeypatch.setattr(
        wpm.dash,
        "callback_context",
        SimpleNamespace(
            triggered=[{"prop_id": "wpm-event-select.value", "value": "REPORT_EXPORT_READY"}],
            triggered_id="wpm-event-select",
        ),
    )

    prev_ctx = {"sample_event_type": "INGEST_COMPLETED", "_seq": 1, "initial_template": '{"a": 1}'}
    out = wpm.handle_wpm_open_or_event_change(
        1,
        "REPORT_EXPORT_READY",
        None,
        '{"form_old": 1}',
        ["INGEST_COMPLETED"],
        True,
        prev_ctx,
        "",
        None,
    )
    assert out[0] is dash.no_update
    assert out[6] is dash.no_update
    assert out[7] is not None
    assert out[8] == "Lỗi cú pháp"
    assert out[9] == "red"
    assert out[3]["preview_error"]


def test_wpm_js_compile_duplicate_keys_and_multi_placeholder_convert() -> None:
    """Finding #2, #7, #8 (JS): Kiểm tra cú pháp JS, chặn trùng khóa JSON, chuyển multi-placeholder và bỏ double rebuild tìm kiếm."""
    import shutil
    import subprocess

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js không sẵn có trong môi trường test.")

    check_res = subprocess.run([node_bin, "--check", str(WPM_JS)], capture_output=True, text=True, check=False)
    assert check_res.returncode == 0, f"Lỗi cú pháp JS: {check_res.stderr}"

    script = r"""
const fs = require('fs');
const vm = require('vm');
const jsPath = process.argv[1];
const code = fs.readFileSync(jsPath, 'utf8');

let renderCount = 0;
const fakeHost = {
  firstChild: null,
  appendChild() { renderCount += 1; },
  removeChild() {},
};
const sandbox = {
  window: {},
  document: {
    addEventListener() {},
    getElementById(id) { return id === 'wpm-source-tree-host' ? fakeHost : null; },
    createElement() {
      return {
        className: '',
        textContent: '',
        setAttribute() {},
        appendChild() {},
        addEventListener() {},
      };
    },
  },
  navigator: {},
  Event: function Event(t) { this.type = t; },
  setTimeout,
  clearTimeout,
  console,
};
sandbox.window = sandbox;
vm.runInNewContext(code, sandbox);
const api = sandbox.window.ReconWebhookMapper;

// 1. Trùng khóa JSON phải ném lỗi
let dupErr = null;
try {
  api.compileMapperTreeToTemplate({
    type: 'object',
    children: [
      { key: 'title', node: { type: 'string', value: 'A' } },
      { key: 'title', node: { type: 'string', value: 'B' } },
    ],
  }, 2);
} catch (err) {
  dupErr = err.message;
}
if (!dupErr || dupErr.indexOf('trùng lặp') === -1) {
  throw new Error('Expected duplicate key error, got: ' + dupErr);
}

// 2. convertNodeType chuỗi 2 placeholder không làm hỏng fallback
const multi = api.convertNodeType(
  { type: 'string', value: "{{event_type | 'a'}} - {{data.id}}" },
  'raw_expr'
);
if (multi.type !== 'raw_expr' || multi.var_path !== 'data' || multi.has_fallback !== false) {
  throw new Error('Unexpected multi-placeholder conversion: ' + JSON.stringify(multi));
}

// 3. convertNodeType chuỗi 1 placeholder vẫn giữ nguyên biến + fallback
const single = api.convertNodeType(
  { type: 'string', value: '{{data.row_count | 0}}' },
  'raw_expr'
);
if (single.type !== 'raw_expr' || single.var_path !== 'data.row_count' || single.has_fallback !== true || single.fallback !== 0) {
  throw new Error('Unexpected single-placeholder conversion: ' + JSON.stringify(single));
}

// 4. filterSourceTree không rebuild DOM lần 2 khi query không đổi
renderCount = 0;
api.filterSourceTree('row_count');
const afterFirst = renderCount;
api.filterSourceTree('row_count');
if (renderCount !== afterFirst) {
  throw new Error('Expected 0 rebuild on duplicate query, got ' + afterFirst + ' -> ' + renderCount);
}
console.log('OK');
"""
    run_res = subprocess.run(
        [node_bin, "-e", script, str(WPM_JS)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run_res.returncode == 0, f"JS runtime check failed: {run_res.stderr}\n{run_res.stdout}"
    assert "OK" in run_res.stdout


def test_wpm_js_svg_icon_buttons_tooltips_collapse_and_zero_ms_store_sync() -> None:
    """Kiểm tra runtime JS: nút SVG icon qua createElementNS + title/data-tooltip/aria-label, thu/mở nhánh, tự bung khi thêm con và sync 0ms vào wpm-latest-template-store."""
    import shutil
    import subprocess

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js không sẵn có trong môi trường test.")

    script = r"""
const fs = require('fs');
const vm = require('vm');
const jsPath = process.argv[1];
const code = fs.readFileSync(jsPath, 'utf8');

function makeEl(tag, ns) {
  const el = {
    tagName: String(tag).toUpperCase(),
    namespaceURI: ns || null,
    className: '',
    textContent: '',
    value: '',
    title: '',
    type: '',
    attrs: {},
    children: [],
    childNodes: [],
    listeners: {},
    style: {},
    parentElement: null,
    classList: {
      add() {},
      remove() {},
      contains() { return false; },
    },
    get firstChild() { return this.children[0] || null; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; },
    appendChild(child) {
      child.parentElement = this;
      this.children.push(child);
      this.childNodes = this.children;
      return child;
    },
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx !== -1) this.children.splice(idx, 1);
      this.childNodes = this.children;
      return child;
    },
    addEventListener(evt, fn) {
      if (!this.listeners[evt]) this.listeners[evt] = [];
      this.listeners[evt].push(fn);
    },
    dispatchClick() {
      const fns = this.listeners.click || [];
      for (const fn of fns) fn({ stopPropagation() {}, preventDefault() {} });
    },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    closest() { return null; },
  };
  return el;
}

function walkDom(root, out = []) {
  if (!root) return out;
  out.push(root);
  for (const ch of root.children || []) walkDom(ch, out);
  return out;
}

const hosts = {
  'wpm-source-tree-host': makeEl('div'),
  'wpm-tree-editor-host': makeEl('div'),
  'wpm-tree-parse-notice': makeEl('div'),
  'wpm-modal-root': makeEl('div'),
};

const latestEvents = [];
const syncEvents = [];
let svgNsCalls = 0;

const sandbox = {
  window: {},
  dash_clientside: {
    set_props(id, props) {
      if (id === 'wpm-latest-template-store') latestEvents.push(props.data);
      if (id === 'wpm-sync-template-store') syncEvents.push(props.data);
    },
  },
  document: {
    addEventListener() {},
    getElementById(id) { return hosts[id] || null; },
    createElement(tag) { return makeEl(tag, null); },
    createElementNS(ns, tag) {
      if (ns === 'http://www.w3.org/2000/svg') svgNsCalls += 1;
      return makeEl(tag, ns);
    },
  },
  navigator: {},
  Event: function Event(t) { this.type = t; },
  setTimeout: () => 1,
  clearTimeout() {},
  console,
};
sandbox.window = sandbox;
vm.runInNewContext(code, sandbox);
const api = sandbox.window.ReconWebhookMapper;

api.initContext({
  sample_event_type: 'INGEST_COMPLETED',
  source_tree: [
    {
      key: 'data',
      path: 'data',
      value_type: 'object',
      children: [
        { key: 'dataset_code', path: 'data.dataset_code', value_type: 'string' },
        { key: 'total_rows', path: 'data.total_rows', value_type: 'number', default_fallback: 0 },
      ],
    },
  ],
  presets: [],
  initial_template: '{"payload": {{data}}, "items": ["a", "b"]}',
  initial_tree: {
    type: 'object',
    children: [
      { key: 'payload', node: { type: 'raw_expr', var_path: 'data', has_fallback: false, fallback: null } },
      { key: 'items', node: { type: 'array', items: [{ type: 'string', value: 'a' }, { type: 'string', value: 'b' }] } },
    ],
  },
  parse_error: null,
});

if (svgNsCalls <= 0) {
  throw new Error('Expected createElementNS SVG calls, got 0');
}

const allNodes = walkDom(hosts['wpm-tree-editor-host']);
const iconBtns = allNodes.filter((n) => n.tagName === 'BUTTON' && n.className.includes('wpm-node-icon-btn'));
if (iconBtns.length < 6) {
  throw new Error('Expected at least 6 icon buttons (toggle, add, add-obj, expand, delete), got ' + iconBtns.length);
}
for (const btn of iconBtns) {
  if (!btn.title || !btn.getAttribute('data-tooltip') || !btn.getAttribute('aria-label')) {
    throw new Error('Button missing tooltip/aria-label: ' + btn.className);
  }
  const hasSvg = btn.children.some((c) => c.tagName === 'SVG' && c.namespaceURI === 'http://www.w3.org/2000/svg');
  if (!hasSvg) {
    throw new Error('Icon button missing SVG child: ' + btn.className);
  }
  if (btn.textContent && btn.textContent.trim() !== '') {
    throw new Error('Icon button should not have text label: ' + btn.textContent);
  }
}

// 1. Thu gọn mảng $.items -> ẩn .wpm-node-children và hiện .wpm-node-collapsed-badge "[2 mục]"
const itemsToggle = iconBtns.find((b) => b.getAttribute('data-wpm-toggle-path') === '$.items');
if (!itemsToggle || itemsToggle.title !== 'Thu gọn mảng') {
  throw new Error('Expected items toggle button with Thu gọn mảng');
}
itemsToggle.dispatchClick();

const afterCollapse = walkDom(hosts['wpm-tree-editor-host']);
const collapsedBadge = afterCollapse.find((n) => n.className === 'wpm-node-collapsed-badge');
if (!collapsedBadge || collapsedBadge.textContent !== '[2 mục]') {
  throw new Error('Expected collapsed badge [2 mục], got: ' + (collapsedBadge && collapsedBadge.textContent));
}
const itemsToggleCollapsed = afterCollapse.find((b) => b.getAttribute('data-wpm-toggle-path') === '$.items');
if (!itemsToggleCollapsed || itemsToggleCollapsed.title !== 'Mở rộng mảng') {
  throw new Error('Expected collapsed toggle title Mở rộng mảng');
}

// 2. Nhấn nút Thêm phần tử trên nhánh $.items đang thu gọn -> tự mở rộng và đẩy 0ms vào wpm-latest-template-store
const itemsRow = itemsToggleCollapsed.parentElement;
const addItemBtn = walkDom(itemsRow).find((b) => b.tagName === 'BUTTON' && b.className.includes('wpm-node-btn--add'));
if (!addItemBtn) throw new Error('Missing add button on $.items');
latestEvents.length = 0;
syncEvents.length = 0;
addItemBtn.dispatchClick();

if (latestEvents.length !== 1) {
  throw new Error('Expected immediate 0ms push to wpm-latest-template-store, got ' + latestEvents.length);
}
if (syncEvents.length !== 0) {
  throw new Error('Expected debounced wpm-sync-template-store NOT fired immediately, got ' + syncEvents.length);
}
const parsedAdded = JSON.parse(latestEvents[0].template.replace(/\{\{data\}\}/g, 'null'));
if (!Array.isArray(parsedAdded.items) || parsedAdded.items.length !== 3) {
  throw new Error('Expected 3 items after add, got: ' + latestEvents[0].template);
}
const badgeAfterAutoExpand = walkDom(hosts['wpm-tree-editor-host']).find((n) => n.className === 'wpm-node-collapsed-badge');
if (badgeAfterAutoExpand) {
  throw new Error('Expected $.items to auto-expand after adding element');
}

// 3. Nhấn nút Thêm đối tượng con trên root -> đẩy 0ms có doi_tuong_1
const rootAddObjBtn = walkDom(hosts['wpm-tree-editor-host']).find(
  (b) => b.tagName === 'BUTTON' && b.className.includes('wpm-node-btn--add-obj')
);
latestEvents.length = 0;
rootAddObjBtn.dispatchClick();
if (latestEvents.length !== 1 || !latestEvents[0].template.includes('"doi_tuong_1"')) {
  throw new Error('Expected 0ms latest template containing doi_tuong_1, got: ' + JSON.stringify(latestEvents));
}

// 4. Nhấn nút Xóa khóa trên doi_tuong_1 -> đẩy 0ms xóa sạch doi_tuong_1
const allCards = walkDom(hosts['wpm-tree-editor-host']).filter((n) => n.className === 'wpm-node-card');
const doiTuongCard = allCards.find((card) =>
  walkDom(card).some((el) => el.className === 'wpm-node-key-input' && el.value === 'doi_tuong_1')
);
if (!doiTuongCard) throw new Error('Missing doi_tuong_1 card');
const delBtn = walkDom(doiTuongCard).find(
  (b) => b.tagName === 'BUTTON' && b.className.includes('wpm-node-btn--danger')
);
latestEvents.length = 0;
delBtn.dispatchClick();
if (latestEvents.length !== 1 || latestEvents[0].template.includes('"doi_tuong_1"')) {
  throw new Error('Expected 0ms latest template with doi_tuong_1 deleted, got: ' + JSON.stringify(latestEvents));
}

console.log('OK_SVG_AND_0MS');
"""
    run_res = subprocess.run(
        [node_bin, "-e", script, str(WPM_JS)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run_res.returncode == 0, f"JS SVG/0ms runtime check failed: {run_res.stderr}\n{run_res.stdout}"
    assert "OK_SVG_AND_0MS" in run_res.stdout
