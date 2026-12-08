"""Unit tests for Mail Template Studio V2 Page, Canvas Modes, Inspector & UI Guards."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from dash import html
from sqlalchemy import create_engine

from app.core.context import Ctx
from app.db.metadata import metadata
from app.services.mail_template_studio import (
    activate_version,
    clone_version,
    create_mail_template,
)
from app.ui.pages.mail_template_studio import (
    format_kpi_metrics_text,
    format_kv_items_text,
    handle_brand_shell_toggle,
    handle_canvas_bg_change,
    handle_drag_reorder,
    handle_property_change,
    handle_switch_version,
    handle_top_bar_changes,
    handle_validate,
    insert_token_at_caret,
    layout,
    parse_kpi_metrics_text,
    parse_kv_items_text,
    render_canvas,
    sync_chrome_and_outline,
    sync_properties_panel,
    update_tokens_container,
)
from tests.conftest import seed_perm_basics

REPO_ROOT = Path(__file__).resolve().parents[2]


def _walk_components(node: Any) -> list[Any]:
    """Duyệt đệ quy toàn bộ cây component Dash."""
    visited: list[Any] = []
    if node is None or isinstance(node, (str, int, float, bool)):
        return visited
    if isinstance(node, (list, tuple)):
        for child in node:
            visited.extend(_walk_components(child))
        return visited
    visited.append(node)
    children = getattr(node, "children", None)
    if children is not None:
        visited.extend(_walk_components(children))
    return visited


@pytest.fixture(autouse=True)
def isolated_page_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Cách ly database hoàn toàn trên tmp_path."""
    db_file = tmp_path / "studio_page_v2_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    engine = create_engine(db_url)
    metadata.create_all(engine)
    seed_perm_basics(engine, assignments={1: ["ADMIN"], 2: ["VIEWER"]})

    monkeypatch.setattr("app.services.mail_template_studio.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.smtp_settings.get_recon_engine", lambda: engine)
    yield engine


@pytest.fixture
def admin_ctx() -> Ctx:
    return Ctx(user_id=1, username="admin", full_name="Admin", roles=["ADMIN"])


@pytest.fixture
def viewer_ctx() -> Ctx:
    return Ctx(user_id=2, username="viewer", full_name="Viewer", roles=["VIEWER"])


def test_layout_admin_logged_in_and_v2_chrome(admin_ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.ui.pages.mail_template_studio.get_current_ctx", lambda: admin_ctx)
    create_mail_template(admin_ctx, "TMPL_LAYOUT_V2", "Mẫu kiểm tra layout V2", "BATCH_RUN_COMPLETED")

    page_component = layout()
    assert page_component is not None
    assert getattr(page_component, "className", "") == "mail-studio-root"

    children = getattr(page_component, "children", [])
    has_store = any(getattr(c, "id", None) == "mail-studio-state" for c in children)
    assert has_store

    all_ids = {
        getattr(comp, "id", None)
        for comp in _walk_components(page_component)
        if isinstance(getattr(comp, "id", None), str)
    }
    expected_v2_ids = {
        "mail-studio-btn-open-catalog",
        "mail-studio-drawer-catalog",
        "mail-studio-event-badge",
        "mail-studio-version-select",
        "mail-studio-brand-shell-switch",
        "mail-studio-outline-list",
        "mail-studio-token-search",
        "mail-studio-mode-toggle",
        "mail-studio-scenario-toggle",
        "mail-studio-device-toggle",
        "mail-studio-prop-callout-tone",
        "mail-studio-prop-callout-title",
        "mail-studio-prop-ind-wrap",
        "mail-studio-prop-ind-enabled",
        "mail-studio-prop-ind-type",
        "mail-studio-prop-ind-color",
        "mail-studio-prop-ind-shape",
        "mail-studio-prop-ind-text",
        "mail-studio-prop-kv-text",
        "mail-studio-prop-kpi-text",
        "mail-studio-test-progress-wrap",
        "mail-studio-test-progress",
    }
    assert expected_v2_ids.issubset(all_ids)


def test_layout_viewer_forbidden(viewer_ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.ui.pages.mail_template_studio.get_current_ctx", lambda: viewer_ctx)
    page_component = layout()
    assert page_component is not None
    children = getattr(page_component, "children", [])
    has_redirect = any(getattr(c, "id", None) == "mail-studio-forbidden-loc" for c in children)
    assert has_redirect


def test_render_canvas_three_modes_and_scenarios(admin_ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.ui.pages.mail_template_studio.get_current_ctx", lambda: admin_ctx)
    created = create_mail_template(admin_ctx, "TMPL_MODES", "Mẫu 3 chế độ", "BATCH_RUN_COMPLETED").data
    assert created is not None
    tmpl_id = created["template"]["id"]

    base_state: dict[str, Any] = {
        "template_id": tmpl_id,
        "event_code": "BATCH_RUN_COMPLETED",
        "event_label": "Hoàn tất chạy bộ đối soát",
        "menu_code": "batch_run",
        "selected_block_id": 1,
        "scenario": "success",
        "device_mode": "desktop",
        "view_mode": "edit",
        "subject": "[ReconHub] Kết quả {{batch.name}}",
        "preheader": "Phiên {{batch.run_code}}",
        "design_json": created["current_version"]["design_json"],
    }

    # 1. Chế độ edit: Document-First tờ thư liền mạch có Floating Action Pill
    edit_children, edit_style, wrapper_style = render_canvas(base_state)
    assert isinstance(edit_children, list) and len(edit_children) > 0
    assert edit_style["maxWidth"] == "600px"
    assert "backgroundColor" in wrapper_style

    edit_classes = [getattr(c, "className", "") for c in _walk_components(edit_children)]
    assert any("mail-canvas-block--selected" in str(cls) for cls in edit_classes)
    assert any("mail-block-floating-bar" in str(cls) for cls in edit_classes)
    # Trong scenario success (summary.failed == 0), khối có condition='errors' bị làm mờ
    assert any("mail-canvas-block--dimmed" in str(cls) for cls in edit_classes)

    # Chuyển sang scenario error & mobile 375px qua handle_top_bar_changes (không bật dirty!)
    err_state = handle_top_bar_changes(
        "mobile",
        "edit",
        "error",
        base_state["subject"],
        base_state["preheader"],
        base_state,
    )
    assert err_state["scenario"] == "error"
    assert err_state["device_mode"] == "mobile"
    assert err_state.get("dirty") is not True

    err_children, err_style, _ = render_canvas(err_state)
    assert err_style["maxWidth"] == "375px"
    err_classes = [getattr(c, "className", "") for c in _walk_components(err_children)]
    # Trong scenario error (summary.failed > 0), tất cả khối errors đều hiển thị rõ (không dimmed)
    assert not any("mail-canvas-block--dimmed" in str(cls) for cls in err_classes)

    # Chuyển sang scenario empty
    empty_state_data = handle_top_bar_changes(
        "desktop",
        "edit",
        "empty",
        base_state["subject"],
        base_state["preheader"],
        base_state,
    )
    assert empty_state_data["scenario"] == "empty"
    empty_children, _, _ = render_canvas(empty_state_data)
    assert isinstance(empty_children, list) and len(empty_children) > 0

    # 2. Chế độ preview: trả về html.Iframe có srcDoc cô lập hoàn toàn
    preview_state = {**base_state, "view_mode": "preview", "scenario": "error"}
    prev_children, prev_style, _ = render_canvas(preview_state)
    assert prev_style["maxWidth"] == "600px"
    iframes = [c for c in _walk_components(prev_children) if isinstance(c, html.Iframe)]
    assert len(iframes) == 1
    src_doc = getattr(iframes[0], "srcDoc", "")
    assert isinstance(src_doc, str) and "<!DOCTYPE html" in src_doc
    assert "Đối soát Doanh thu Cuối ngày" in src_doc

    # 3. Chế độ plaintext: trả về html.Pre chứa văn bản thuần đã thay biến
    plain_state = {**base_state, "view_mode": "plaintext", "scenario": "success"}
    plain_children, _, _ = render_canvas(plain_state)
    pres = [c for c in _walk_components(plain_children) if isinstance(c, html.Pre)]
    assert len(pres) == 1
    assert "Nguyễn Văn A" in str(getattr(pres[0], "children", ""))


def test_brand_shell_toggle_and_outline_chrome_sync(admin_ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.ui.pages.mail_template_studio.get_current_ctx", lambda: admin_ctx)
    state: dict[str, Any] = {
        "event_code": "USER_CREATED",
        "event_label": "Tạo mới người dùng",
        "menu_code": "user",
        "version_no": 2,
        "status": "DRAFT",
        "selected_block_id": 1,
        "dirty": False,
        "design_json": {
            "blocks": [
                {"id": 1, "type": "text", "text": "Xin chào {{user.full_name}}", "condition": "always"},
                {"id": 2, "type": "callout", "text": "Đổi mật khẩu ngay", "condition": "errors"},
            ]
        },
    }

    toggled = handle_brand_shell_toggle(True, state)
    assert toggled["dirty"] is True
    assert toggled["design_json"]["brandShell"]["enabled"] is True

    # Kiểm tra dải Header & Footer thương hiệu vẽ trên Edit Canvas
    sheet_children, _, _ = render_canvas(toggled)
    classes = [str(getattr(c, "className", "")) for c in _walk_components(sheet_children)]
    assert "mail-brand-shell-header" in classes
    assert "mail-brand-shell-footer" in classes

    # Kiểm tra Outline Tree và Badge • Chưa lưu
    outline_ui, badge_txt, badge_col, ev_lbl, _, brand_checked = sync_chrome_and_outline(toggled)
    assert "v2 · DRAFT • Chưa lưu" == badge_txt
    assert badge_col == "orange"
    assert ev_lbl == "Tạo mới người dùng"
    assert brand_checked is True
    assert "Khi có lỗi" in str(outline_ui)

    toggled_off = handle_brand_shell_toggle(False, toggled)
    assert toggled_off["design_json"]["brandShell"]["enabled"] is False


def test_dynamic_kv_kpi_callout_and_inspector_sync(admin_ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.ui.pages.mail_template_studio.get_current_ctx", lambda: admin_ctx)

    # 1. Unit test helper parse & format Key-Value (info)
    kv_raw = (
        "Tên đăng nhập | {{user.username}} | mono\n"
        "Họ và tên | {{user.full_name}}\n"
        "Vai trò | {{user.roles}}"
    )
    kv_items = parse_kv_items_text(kv_raw)
    assert kv_items == [
        {"key": "Tên đăng nhập", "value": "{{user.username}}", "mono": True},
        {"key": "Họ và tên", "value": "{{user.full_name}}", "mono": False},
        {"key": "Vai trò", "value": "{{user.roles}}", "mono": False},
    ]
    assert format_kv_items_text(kv_items) == kv_raw

    # 2. Unit test helper parse & format KPI metrics (tối đa 4 thẻ)
    kpi_raw = (
        "Tổng số | {{summary.total}} | neutral\n"
        "Thành công | {{summary.success}} | success\n"
        "Cảnh báo | 3 | warning\n"
        "Có lỗi | {{summary.failed}} | danger\n"
        "Thẻ thừa thứ 5 | 99 | neutral"
    )
    metrics = parse_kpi_metrics_text(kpi_raw)
    assert len(metrics) == 4
    assert metrics[0] == {"label": "Tổng số", "value": "{{summary.total}}", "tone": "neutral"}
    assert metrics[2]["tone"] == "warning"
    assert metrics[3]["tone"] == "danger"
    assert "Tháng" not in format_kpi_metrics_text({"metrics": metrics})

    # 3. Kiểm tra cập nhật qua handle_property_change & sync_properties_panel
    state: dict[str, Any] = {
        "menu_code": "user",
        "event_code": "USER_CREATED",
        "selected_block_id": 10,
        "dirty": False,
        "design_json": {
            "blocks": [
                {"id": 10, "type": "info", "text": "Thông tin tài khoản", "condition": "always"},
                {"id": 11, "type": "kpi", "text": "Thống kê", "condition": "always"},
                {"id": 12, "type": "callout", "text": "Nội dung lưu ý", "tone": "info", "condition": "always"},
                {"id": 13, "type": "button", "text": "Đặt lại", "url": "links.login", "condition": "always"},
            ]
        },
    }

    st_info = handle_property_change(
        "Thông tin bàn giao",
        "info",
        "",
        kv_raw,
        "",
        "links.page",
        5,
        ["username", "full_name"],
        "all",
        15,
        14,
        14,
        24,
        24,
        "#26354a",
        "#ffffff",
        "left",
        "always",
        "rounded",
        "auto",
        state,
    )
    info_blk = st_info["design_json"]["blocks"][0]
    assert info_blk["items"] == kv_items
    assert info_blk["size"] == 15
    assert st_info["dirty"] is True

    props_info = sync_properties_panel(1, st_info)
    assert props_info[0] == "Thuộc tính: Danh sách thuộc tính"
    assert props_info[4] == kv_raw  # kv_text synced ngược lại chính xác

    # Chọn sang khối KPI (id=11) và cập nhật metrics
    st_kpi_sel = {**st_info, "selected_block_id": 11}
    st_kpi = handle_property_change(
        "Chỉ số đối soát",
        "info",
        "",
        "",
        kpi_raw,
        "links.page",
        5,
        ["username"],
        "all",
        14,
        12,
        12,
        24,
        24,
        "#26354a",
        "#ffffff",
        "left",
        "always",
        "rounded",
        "auto",
        st_kpi_sel,
    )
    assert len(st_kpi["design_json"]["blocks"][1]["metrics"]) == 4

    # Chọn sang khối Callout (id=12) và đổi tone -> danger + title
    st_call_sel = {**st_kpi, "selected_block_id": 12}
    st_call = handle_property_change(
        "Phát hiện chênh lệch trọng yếu",
        "danger",
        "Cảnh báo mức độ cao",
        "",
        "",
        "links.page",
        5,
        ["username"],
        "all",
        14,
        12,
        12,
        24,
        24,
        "#991b1b",
        "#fef2f2",
        "left",
        "errors",
        "rounded",
        "auto",
        st_call_sel,
    )
    call_blk = st_call["design_json"]["blocks"][2]
    assert call_blk["tone"] == "danger"
    assert call_blk["title"] == "Cảnh báo mức độ cao"
    assert call_blk["condition"] == "errors"

    # Chọn sang khối Button (id=13) hỗ trợ links.reset
    st_btn_sel = {**st_call, "selected_block_id": 13}
    st_btn = handle_property_change(
        "Đặt lại mật khẩu ngay",
        "info",
        "",
        "",
        "",
        "links.reset",
        5,
        ["username"],
        "all",
        13,
        12,
        12,
        24,
        24,
        "#ffffff",
        "#0f6cbd",
        "center",
        "always",
        "round",
        "full",
        st_btn_sel,
    )
    btn_blk = st_btn["design_json"]["blocks"][3]
    assert btn_blk["url"] == "links.reset"
    assert btn_blk["button_shape"] == "round"
    assert btn_blk["button_width"] == "full"


def test_switch_version_validate_and_tokens_caret(admin_ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.ui.pages.mail_template_studio.get_current_ctx", lambda: admin_ctx)
    created = create_mail_template(admin_ctx, "TMPL_VERS", "Mẫu đa phiên bản", "BATCH_RUN_COMPLETED").data
    assert created is not None
    tmpl_id = created["template"]["id"]
    v1_id = created["current_version"]["id"]

    act_res = activate_version(admin_ctx, tmpl_id, v1_id)
    assert act_res.ok
    clone_res = clone_version(admin_ctx, tmpl_id, v1_id)
    assert clone_res.ok and clone_res.data is not None
    v2_id = clone_res.data["current_version"]["id"]

    state_v2: dict[str, Any] = {
        "template_id": tmpl_id,
        "version_id": v2_id,
        "version_no": 2,
        "status": "DRAFT",
        "subject": "Tiêu đề nháp v2",
        "preheader": "",
        "design_json": clone_res.data["current_version"]["design_json"],
    }

    switched_st, sync_cnt, subj_v1, _ = handle_switch_version(str(v1_id), state_v2, 3)
    assert switched_st["version_id"] == v1_id
    assert switched_st["version_no"] == 1
    assert switched_st["status"] == "ACTIVE"
    assert switched_st["dirty"] is False
    assert sync_cnt == 4
    assert "ReconHub" in subj_v1

    opened, val_content = handle_validate(1, switched_st)
    assert opened is True
    assert val_content is not None

    tokens_div = update_tokens_container({"template_id": tmpl_id, "event_code": "BATCH_RUN_COMPLETED", "menu_code": "batch_run"})
    token_cards = [
        c for c in _walk_components(tokens_div) if "mail-token-card" in str(getattr(c, "className", ""))
    ]
    assert len(token_cards) > 0

    # Kiểm tra chèn token đúng vị trí con trỏ
    inserted, next_pos = insert_token_at_caret("Xin chào , cảm ơn.", "actor.name", 9, 9)
    assert inserted == "Xin chào {{actor.name}}, cảm ơn."
    assert next_pos == 9 + len("{{actor.name}}")


def test_handle_drag_reorder_and_canvas_bg() -> None:
    state: dict[str, Any] = {
        "selected_block_id": 1,
        "dirty": False,
        "design_json": {
            "canvasSettings": {"bgColor": "#f3f5f9"},
            "blocks": [
                {"id": 1, "type": "header", "text": "Khối 1"},
                {"id": 2, "type": "text", "text": "Khối 2"},
                {"id": 3, "type": "footer", "text": "Khối 3"},
            ],
        },
    }

    bg_st = handle_canvas_bg_change("#ffffff", state)
    assert bg_st["dirty"] is True
    assert bg_st["design_json"]["canvasSettings"]["bgColor"] == "#ffffff"

    reorder_data = {"from_id": 1, "to_id": 3}
    new_st, sync_cnt = handle_drag_reorder(reorder_data, state, 1)
    new_blocks = new_st["design_json"]["blocks"]
    assert [b["id"] for b in new_blocks] == [2, 3, 1]
    assert new_st["dirty"] is True
    assert sync_cnt == 2


def test_indicator_setup_and_test_send_progress_reset(
    admin_ctx: Ctx,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.ui.pages.mail_template_studio import (
        handle_indicator_property_change,
        handle_test_send,
        toggle_test_modal,
    )

    monkeypatch.setattr("app.ui.pages.mail_template_studio.get_current_ctx", lambda: admin_ctx)
    state: dict[str, Any] = {
        "template_id": 1,
        "version_id": 1,
        "event_code": "USER_CREATED",
        "menu_code": "user",
        "selected_block_id": 1,
        "dirty": False,
        "design_json": {
            "blocks": [
                {"id": 1, "type": "text", "text": "User: {{user.username}}", "condition": "always"},
                {"id": 2, "type": "indicator", "text": "Hoàn tất khởi tạo", "condition": "always"},
            ]
        },
    }

    # Bật Indicator kiểu thanh đứng (bar) màu xanh cho khối Đoạn văn (id=1)
    st_ind = handle_indicator_property_change(True, "bar", "#2563eb", "rounded", "", state)
    blk1 = st_ind["design_json"]["blocks"][0]
    assert blk1["has_indicator"] is True
    assert blk1["indicator_type"] == "bar"
    assert blk1["indicator_color"] == "#2563eb"
    assert st_ind["dirty"] is True

    # Canvas Soạn thảo phải dùng chính mảnh HTML của mail_renderer (khớp 100% với Xem trước HTML)
    edit_nodes, _, _ = render_canvas(st_ind)
    md_contents = [
        str(getattr(c, "children", ""))
        for c in _walk_components(edit_nodes)
        if getattr(c, "className", "") == "mail-canvas-html-fragment"
    ]
    assert any("border-left:4px solid #2563eb" in m for m in md_contents)

    # Đổi sang Indicator kiểu Nhãn màu (badge = 'Note') -> pill 999px nằm cùng hàng với văn bản
    st_badge = handle_indicator_property_change(True, "badge", "#2563eb", "round", "Note", st_ind)
    badge_nodes, _, _ = render_canvas(st_badge)
    badge_fragments = [
        str(getattr(c, "children", ""))
        for c in _walk_components(badge_nodes)
        if getattr(c, "className", "") == "mail-canvas-html-fragment"
    ]
    assert any("border-radius:999px" in m and ">Note</span>User: " in m for m in badge_fragments)

    preview_nodes, _, _ = render_canvas({**st_badge, "view_mode": "preview"})
    iframes = [c for c in _walk_components(preview_nodes) if isinstance(c, html.Iframe)]
    assert len(iframes) == 1
    preview_src = str(getattr(iframes[0], "srcDoc", ""))
    assert "border-radius:999px" in preview_src and ">Note</span>User: " in preview_src

    # Inspector đồng bộ đúng các trường Indicator ở cuối tuple
    synced = sync_properties_panel(1, st_ind)
    assert synced[32] == {"display": "block"}  # ind_wrap_style
    assert synced[35] is True  # ind_enabled
    assert synced[36] == "bar"  # ind_type

    # Hộp thoại Gửi thử đặt lại và tắt thanh tiến trình sau khi hoàn thành
    opened, prog_style, alert_init, loading_init, dis_sub, dis_can = toggle_test_modal(1, 0, False)
    assert opened is True
    assert prog_style == {"display": "none"}
    assert alert_init is None
    assert loading_init is False and dis_sub is False and dis_can is False

    alert_res, _, prog_done, load_done, dis_done, can_done = handle_test_send(
        1, "tester@reconhub.local", "success", st_ind
    )
    assert alert_res is not None
    assert prog_done == {"display": "none"}
    assert load_done is False and dis_done is False and can_done is False


def test_ui_007_clean_labels_and_mail_studio_css_tokens_guard(
    admin_ctx: Ctx,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression guard đảm bảo không vi phạm UI-007 và biến CSS token hợp lệ."""
    monkeypatch.setattr("app.ui.pages.mail_template_studio.get_current_ctx", lambda: admin_ctx)
    tree = layout()

    target_input_types = {"TextInput", "Textarea", "Select", "MultiSelect", "NumberInput", "PasswordInput"}
    forbidden_label_patterns = re.compile(
        r"(?:\bvd\s*:|\(CODE\)|\(Subject\)|\(Align\)|\(Shape\)|\(Safe Link\)|\(px\)|\(Page\)|!)",
        re.IGNORECASE,
    )

    checked_labels: list[str] = []
    violations: list[str] = []
    for comp in _walk_components(tree):
        comp_type = type(comp).__name__
        if comp_type not in target_input_types:
            continue
        lbl = getattr(comp, "label", None)
        if isinstance(lbl, str) and lbl.strip():
            checked_labels.append(lbl)
            if "\n" in lbl or forbidden_label_patterns.search(lbl):
                violations.append(f"{getattr(comp, 'id', comp_type)}: label={lbl!r}")

    assert len(checked_labels) >= 15
    assert not violations, f"Vi phạm UI-007 trên nhãn ô nhập: {violations}"

    # Kiểm tra toàn bộ var(--...) trong mail_studio.css thuộc danh mục tokens.json hoặc --mantine-*
    tokens_json = json.loads((REPO_ROOT / "designs" / "tokens.json").read_text(encoding="utf-8"))
    defined_vars = set(tokens_json["color"]) | set(tokens_json["shadow"])
    defined_vars |= {f"type-{k}-{s}" for k in tokens_json["type"] for s in ("size", "line", "weight")}
    defined_vars |= set(tokens_json["space"]) | set(tokens_json["radius"]) | set(tokens_json["size"])
    defined_vars |= {"font-ui", "font-mono"}

    css_path = REPO_ROOT / "app" / "ui" / "assets" / "mail_studio.css"
    css_text = css_path.read_text(encoding="utf-8")
    unknown_vars: list[str] = []
    for match in re.finditer(r"var\(--([a-zA-Z0-9_-]+)", css_text):
        v_name = match.group(1)
        if not v_name.startswith("mantine-") and v_name not in defined_vars:
            unknown_vars.append(v_name)
    assert not unknown_vars, f"Biến CSS chưa định nghĩa trong mail_studio.css: {unknown_vars}"
