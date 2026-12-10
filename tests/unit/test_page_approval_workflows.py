"""Unit tests cho trang Quy trình phê duyệt (/approval-workflows) — Task 132 Bước 4B."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from dash import no_update
from sqlalchemy import create_engine

from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.core.session import invalidate_user_session_cache
from app.db.metadata import metadata, recon_user
from app.engine.catalog import invalidate_catalog_cache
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
    for n in _walk(root):
        if getattr(n, "id", None) == target_id:
            return n
    return None


def _all_ids(root: Any) -> list[Any]:
    return [getattr(n, "id", None) for n in _walk(root) if getattr(n, "id", None) is not None]


def _collect_text(node: Any) -> str:
    if node is None or isinstance(node, bool):
        return ""
    if isinstance(node, (str, int, float)):
        return str(node)
    if isinstance(node, (list, tuple)):
        return " ".join(t for item in node if (t := _collect_text(item)))
    children = getattr(node, "children", None)
    return _collect_text(children) if children is not None else ""


@pytest.fixture
def aw_ui_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    invalidate_catalog_cache()
    clear_perm_cache()

    db_file = tmp_path / "approval_workflows_ui_test.db"
    storage_dir = tmp_path / "storage"
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-approval-workflows-ui")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    sync_from_code(engine)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    from tests.conftest import seed_perm_basics

    with engine.begin() as conn:
        def _insert_user(uname: str, fname: str) -> int:
            return int(
                conn.execute(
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
                ).inserted_primary_key[0]  # type: ignore[index]
            )

        u_admin = _insert_user("admin_aw", "Admin AW")
        u_owner = _insert_user("owner_aw", "Owner AW")
        u_owner2 = _insert_user("ktt_aw", "Ke Toan Truong")
        u_op = _insert_user("operator_aw", "Operator AW")
        u_viewer = _insert_user("viewer_aw", "Viewer AW")

        seed_perm_basics(
            engine,
            {
                u_admin: ["ADMIN"],
                u_owner: ["TEMPLATE_OWNER"],
                u_owner2: ["TEMPLATE_OWNER"],
                u_op: ["OPERATOR"],
                u_viewer: ["VIEWER"],
            },
            conn=conn,
        )

    yield {
        "engine": engine,
        "admin": Ctx(user_id=u_admin, username="admin_aw", full_name="Admin AW", roles=[Role.ADMIN]),
        "owner": Ctx(user_id=u_owner, username="owner_aw", full_name="Owner AW", roles=[Role.TEMPLATE_OWNER]),
        "ktt": Ctx(user_id=u_owner2, username="ktt_aw", full_name="Ke Toan Truong", roles=[Role.TEMPLATE_OWNER]),
        "operator": Ctx(user_id=u_op, username="operator_aw", full_name="Operator AW", roles=[Role.OPERATOR]),
        "viewer": Ctx(user_id=u_viewer, username="viewer_aw", full_name="Viewer AW", roles=[Role.VIEWER]),
    }

    invalidate_catalog_cache()
    clear_perm_cache()
    engine.dispose()


# ---------------------------------------------------------------------------
# 1. Đăng ký page, kiểm quyền menu & chế độ chỉ xem cho TEMPLATE_OWNER
# ---------------------------------------------------------------------------


def test_approval_workflows_page_registration_and_permissions(
    aw_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ui.pages.approval_workflows as aw_page

    # 1. Kiểm tra đăng ký path trong source / registry
    src = Path(aw_page.__file__).read_text(encoding="utf-8")
    assert 'path="/approval-workflows"' in src
    assert 'title="Quy trình phê duyệt — ReconHub"' in src
    assert 'name="Quy trình phê duyệt"' in src

    # 2. Chưa đăng nhập -> /login
    monkeypatch.setattr(aw_page, "get_current_ctx", lambda: None)
    anon_ui = aw_page.layout()
    loc_anon = _find_by_id(anon_ui, "aw-gate-redirect")
    assert loc_anon is not None and loc_anon.href == "/login"

    # 3. OPERATOR & VIEWER -> /forbidden
    for role_key in ("operator", "viewer"):
        monkeypatch.setattr(aw_page, "get_current_ctx", lambda rk=role_key: aw_ui_env[rk])
        denied_ui = aw_page.layout()
        loc_denied = _find_by_id(denied_ui, "aw-gate-redirect")
        assert loc_denied is not None and loc_denied.href == "/forbidden"

    # 4. TEMPLATE_OWNER -> chế độ chỉ xem: hiện banner, khóa nút sửa, vẫn bật Mô phỏng thử, không có nút [+]
    monkeypatch.setattr(aw_page, "get_current_ctx", lambda: aw_ui_env["owner"])
    owner_ui = aw_page.layout(entity="OCR_DOC")
    assert _find_by_id(owner_ui, "aw-page-root") is not None
    banner = _find_by_id(owner_ui, "aw-readonly-banner")
    assert banner is not None
    assert "Chế độ chỉ xem" in _collect_text(banner)

    for disabled_id in (
        "aw-btn-new",
        "aw-btn-save",
        "aw-btn-clone",
        "aw-btn-toggle-active",
        "aw-btn-delete-open",
        "aw-cond-add",
        "aw-skip-add",
    ):
        btn = _find_by_id(owner_ui, disabled_id)
        assert btn is not None, f"Thiếu component #{disabled_id}"
        assert getattr(btn, "disabled", False) is True

    dryrun_btn = _find_by_id(owner_ui, "aw-btn-open-dryrun")
    assert dryrun_btn is not None and not getattr(dryrun_btn, "disabled", False)

    # Cả TEMPLATE_OWNER và ADMIN đều thấy nút Ủy quyền vắng mặt và Drawer dùng chung
    del_btn_owner = _find_by_id(owner_ui, "aw-btn-open-delegation")
    assert del_btn_owner is not None and not getattr(del_btn_owner, "disabled", False)
    assert _find_by_id(owner_ui, "aw-delegation-drawer") is not None

    # Bộ lọc & select phân hệ chứa cả OCR_DOC và ISSUE ("Chênh lệch đối soát (ISSUE)")
    flt_ent_opts = getattr(_find_by_id(owner_ui, "aw-filter-entity"), "data", [])
    inp_ent_opts = getattr(_find_by_id(owner_ui, "aw-input-entity"), "data", [])
    assert {"value": "ISSUE", "label": "Chênh lệch đối soát (ISSUE)"} in flt_ent_opts
    assert {"value": "ISSUE", "label": "Chênh lệch đối soát (ISSUE)"} in inp_ent_opts

    # Sơ đồ không có nút [+] chèn cấp khi can_edit=False
    canvas = _find_by_id(owner_ui, "aw-flow-canvas")
    assert canvas is not None
    canvas_ids = _all_ids(canvas)
    assert not any(isinstance(i, dict) and i.get("type") == "aw-flow-insert" for i in canvas_ids)

    # Query param ?entity=OCR_DOC được nạp vào bộ lọc
    flt_ent = _find_by_id(owner_ui, "aw-filter-entity")
    assert flt_ent is not None and flt_ent.value == "OCR_DOC"

    # 5. ADMIN -> đầy đủ quyền chỉnh sửa, không có banner chỉ xem, có nút [+] trên Canvas
    monkeypatch.setattr(aw_page, "get_current_ctx", lambda: aw_ui_env["admin"])
    admin_ui = aw_page.layout()
    assert _find_by_id(admin_ui, "aw-page-root") is not None
    assert _find_by_id(admin_ui, "aw-readonly-banner") is None
    save_btn = _find_by_id(admin_ui, "aw-btn-save")
    new_btn = _find_by_id(admin_ui, "aw-btn-new")
    assert save_btn is not None and not getattr(save_btn, "disabled", False)
    assert new_btn is not None and not getattr(new_btn, "disabled", False)
    admin_canvas = _find_by_id(admin_ui, "aw-flow-canvas")
    assert any(isinstance(i, dict) and i.get("type") == "aw-flow-insert" for i in _all_ids(admin_canvas))


def test_parse_entity_query_param_and_url_callback() -> None:
    from app.ui.pages.approval_workflows import cb_sync_entity_from_url, parse_entity_query_param

    assert parse_entity_query_param("?entity=OCR_DOC") == "OCR_DOC"
    assert parse_entity_query_param("?entity=issue&foo=bar") == "ISSUE"
    assert parse_entity_query_param("?entity=INVALID_CODE") is None
    assert parse_entity_query_param("") is None
    assert cb_sync_entity_from_url("?entity=OCR_DOC") == "OCR_DOC"
    assert cb_sync_entity_from_url("?foo=1") is no_update


# ---------------------------------------------------------------------------
# 2. Pure Helpers: chèn, di chuyển, xóa cấp, giữ skip_condition, đóng gói DTO & 4 trạng thái
# ---------------------------------------------------------------------------


def test_pure_step_draft_mutations_and_dto_persistence(aw_ui_env: dict[str, Any]) -> None:
    from app.ui.pages.approval_workflows import (
        build_condition_group_from_rows,
        build_save_dto_from_draft,
        delete_step_in_draft,
        insert_step_in_draft,
        load_policy_detail_action,
        make_blank_policy_draft,
        move_step_in_draft,
        save_policy_action,
        update_step_in_draft,
    )

    draft = make_blank_policy_draft("OCR_DOC")
    draft["code"] = "OCR_TEST_3_STEPS"
    draft["name"] = "Quy trình 3 cấp kiểm thử"
    draft["priority"] = 25
    draft["scope_filter"] = {"doc_type_codes": ["INVOICE"], "source_channels": ["WEB_UI"]}
    draft["condition_rules"] = build_condition_group_from_rows(
        "ALL",
        ["total_amount", "has_validation_warning", "vendor_tax_code"],
        ["GTE", "EQ", "NOT_EMPTY"],
        ["10000000", "false", "ignored_for_unary"],
    )
    assert draft["condition_rules"] is not None
    assert draft["condition_rules"]["rules"][1]["value"] is False
    assert draft["condition_rules"]["rules"][2]["value"] is None

    # Cập nhật cấp 1
    draft = update_step_in_draft(
        draft,
        1,
        {
            "step_name": "Kiểm soát sơ bộ",
            "approver_type": "ROLE",
            "approver_refs": ["TEMPLATE_OWNER"],
            "approval_mode": "ANY_ONE",
            "send_back_target": "SUBMITTER",
        },
    )

    # Chèn cấp cuối (after_step=1) -> 2 cấp
    draft, new_no = insert_step_in_draft(draft, after_step=1)
    assert new_no == 2
    assert [s["step_no"] for s in draft["steps"]] == [1, 2]
    draft = update_step_in_draft(
        draft,
        2,
        {
            "step_name": "Giám đốc duyệt cuối",
            "approver_type": "USERS",
            "approver_refs": ["admin_aw"],
            "approval_mode": "ANY_ONE",
            "send_back_target": "PREVIOUS_STEP",
        },
    )

    # Chèn cấp GIỮA (after_step=1) -> 3 cấp liên tục 1, 2, 3
    draft, mid_no = insert_step_in_draft(draft, after_step=1)
    assert mid_no == 2
    assert [s["step_no"] for s in draft["steps"]] == [1, 2, 3]
    assert draft["steps"][0]["step_name"] == "Kiểm soát sơ bộ"
    assert draft["steps"][2]["step_name"] == "Giám đốc duyệt cuối"

    # Gắn skip_condition cho cấp giữa (cấp 2), sau đó sửa tên -> phải giữ nguyên skip_condition!
    skip_cond = {
        "logic": "ALL",
        "rules": [{"field": "total_amount", "op": "LT", "value": "50000000"}],
    }
    draft = update_step_in_draft(
        draft,
        2,
        {
            "step_name": "Kế toán trưởng",
            "approver_type": "USERS",
            "approver_refs": ["ktt_aw"],
            "approval_mode": "ANY_ONE",
            "send_back_target": "PREVIOUS_STEP",
            "skip_condition": skip_cond,
        },
    )
    draft = update_step_in_draft(draft, 2, {"step_name": "Kế toán trưởng (đã sửa)"})
    assert draft["steps"][1]["skip_condition"] == skip_cond

    # Di chuyển cấp 2 lên cấp 1 rồi di chuyển lại xuống cấp 2
    draft, sel_after_up = move_step_in_draft(draft, 2, "up")
    assert sel_after_up == 1
    assert [s["step_no"] for s in draft["steps"]] == [1, 2, 3]
    assert draft["steps"][0]["step_name"] == "Kế toán trưởng (đã sửa)"
    assert draft["steps"][0]["skip_condition"] == skip_cond

    draft, sel_after_down = move_step_in_draft(draft, 1, "down")
    assert sel_after_down == 2
    assert draft["steps"][1]["step_name"] == "Kế toán trưởng (đã sửa)"

    # Lưu xuống DB qua DTO -> đọc lại (mô phỏng F5) -> giữ bền vững 100%
    dto = build_save_dto_from_draft(draft)
    assert len(dto.steps) == 3
    assert dto.steps[1].skip_condition is not None

    saved, err = save_policy_action(aw_ui_env["admin"], draft)
    assert err is None and saved is not None
    assert saved["id"] is not None

    reloaded, reload_err = load_policy_detail_action(aw_ui_env["admin"], int(saved["id"]))
    assert reload_err is None and reloaded is not None
    assert reloaded["code"] == "OCR_TEST_3_STEPS"
    assert reloaded["priority"] == 25
    assert reloaded["scope_filter"] == {"doc_type_codes": ["INVOICE"], "source_channels": ["WEB_UI"]}
    assert reloaded["condition_rules"]["logic"] == "ALL"
    assert len(reloaded["condition_rules"]["rules"]) == 3
    assert len(reloaded["steps"]) == 3
    assert reloaded["steps"][1]["step_name"] == "Kế toán trưởng (đã sửa)"
    assert reloaded["steps"][1]["skip_condition"] == skip_cond

    # Xóa cấp 2 -> đánh số lại liên tục 1, 2
    after_del, next_sel = delete_step_in_draft(reloaded, 2)
    assert next_sel == 2
    assert [s["step_no"] for s in after_del["steps"]] == [1, 2]
    assert [s["step_name"] for s in after_del["steps"]] == ["Kiểm soát sơ bộ", "Giám đốc duyệt cuối"]

    # Xóa toàn bộ các cấp -> selected_step_no = None
    one_left, sel_one = delete_step_in_draft(after_del, 2)
    assert sel_one == 1
    zero_left, sel_zero = delete_step_in_draft(one_left, 1)
    assert sel_zero is None and zero_left["steps"] == []


def test_master_list_four_states_rendering() -> None:
    from app.ui.pages.approval_workflows import render_policy_master_list

    # 1. Loading
    assert "Skeleton" in str(render_policy_master_list(None, loading=True))

    # 2. Empty
    empty_txt = _collect_text(render_policy_master_list([], has_filter=False))
    assert "Chưa có quy trình phê duyệt" in empty_txt

    # 3. Error giữ dữ liệu cũ + Thử lại
    old_items = [
        {
            "id": 99,
            "code": "OLD_POL",
            "name": "Quy trình cũ",
            "priority": 10,
            "step_count": 2,
            "policy_version": 3,
            "is_active": True,
        }
    ]
    err_ui = render_policy_master_list(old_items, selected_id=99, error="Lỗi mạng tạm thời")
    err_txt = _collect_text(err_ui)
    assert "Lỗi mạng tạm thời" in err_txt
    assert "Thử lại" in err_txt
    assert "OLD_POL" in err_txt

    # 4. Data hiển thị đúng mã, ưu tiên, số cấp, phiên bản và trạng thái
    data_ui = render_policy_master_list(old_items, selected_id=99)
    data_txt = _collect_text(data_ui)
    assert "OLD_POL" in data_txt
    assert "Ưu tiên 10" in data_txt
    assert "2 cấp" in data_txt
    assert "v3" in data_txt
    assert "Đang bật" in data_txt


# ---------------------------------------------------------------------------
# 3. Callbacks end-to-end: List, Lifecycle (New/Save/Clone/Toggle/Delete),
#    Canvas & Step Inspector, Dynamic Catalog, và Dry-run Simulator
# ---------------------------------------------------------------------------


def test_callbacks_full_crud_and_canvas_and_dryrun(
    aw_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ui.pages.approval_workflows as aw_page
    from app.services.approval_workflow import get_rule_builder_catalog

    admin_ctx = aw_ui_env["admin"]
    owner_ctx = aw_ui_env["owner"]
    monkeypatch.setattr(aw_page, "get_current_ctx", lambda: admin_ctx)

    def _set_trig(tid: Any, val: Any = 1) -> None:
        monkeypatch.setattr(
            aw_page,
            "dash_ctx",
            SimpleNamespace(triggered_id=tid, triggered=[{"prop_id": f"{tid}.n_clicks", "value": val}]),
        )

    # 1. Tải danh sách (seed nháp mặc định) + lọc
    _set_trig("aw-btn-refresh", 1)
    list_ui, list_data = aw_page.cb_load_policy_list("", "ALL", "ALL", 1, 0, [], None, [])
    assert isinstance(list_data, list) and len(list_data) >= 1
    seeded_id = int(list_data[0]["id"])
    assert _find_by_id(list_ui, {"type": "aw-policy-item", "policy_id": seeded_id}) is not None

    # 2. Tải catalog trường động khi đổi loại chứng từ
    cat_res = get_rule_builder_catalog(admin_ctx, entity_type="OCR_DOC")
    assert cat_res.ok and cat_res.data is not None
    catalog = dict(cat_res.data)
    new_cat, cond_rows_ui, skip_rows_ui = aw_page.cb_refresh_rule_catalog(
        "OCR_DOC",
        ["INVOICE"],
        aw_page.make_blank_policy_draft("OCR_DOC"),
        1,
    )
    assert isinstance(new_cat, dict)
    assert new_cat.get("can_edit") is True
    assert any(f["key"] == "total_amount" for f in new_cat["fields"])
    assert cond_rows_ui is not None and skip_rows_ui is not None

    # Helper gọi cb_policy_lifecycle với draft hiện tại
    def _call_lifecycle(draft_in: dict[str, Any], sel_pid: int | None, sel_step: int | None) -> tuple[Any, ...]:
        scope = draft_in.get("scope_filter") or {}
        post = draft_in.get("post_action") or {}
        cond = draft_in.get("condition_rules") or {}
        c_rules = list(cond.get("rules") or [])
        step = aw_page.find_step_in_draft(draft_in, sel_step) or {}
        sk = step.get("skip_condition") or {}
        sk_rules = list(sk.get("rules") or [])
        return aw_page.cb_policy_lifecycle(
            [],
            1,
            1,
            1,
            1,
            1,
            draft_in,
            sel_pid,
            sel_step,
            0,
            catalog,
            "ALL",
            draft_in.get("code"),
            draft_in.get("name"),
            draft_in.get("entity_type"),
            draft_in.get("priority"),
            draft_in.get("trigger_mode"),
            scope.get("doc_type_codes"),
            scope.get("source_channels"),
            draft_in.get("description"),
            cond.get("logic") or "ALL",
            [r.get("field") for r in c_rules],
            [r.get("op") for r in c_rules],
            [r.get("value") for r in c_rules],
            draft_in.get("maker_checker_mode"),
            draft_in.get("require_comment_on_override"),
            post.get("emit_webhook"),
            post.get("auto_push_dataset"),
            draft_in.get("is_active"),
            step.get("step_name"),
            step.get("approver_type"),
            step.get("approver_refs"),
            step.get("approval_mode"),
            step.get("send_back_target"),
            sk.get("logic") or "ALL",
            [r.get("field") for r in sk_rules],
            [r.get("op") for r in sk_rules],
            [r.get("value") for r in sk_rules],
        )

    # 3. Chọn quy trình từ danh sách
    _set_trig({"type": "aw-policy-item", "policy_id": seeded_id}, 1)
    res_sel = _call_lifecycle(aw_page.make_blank_policy_draft(), None, 1)
    assert res_sel[1] == seeded_id
    assert res_sel[0]["id"] == seeded_id

    # 4. Tạo quy trình mới qua nút + Tạo quy trình
    _set_trig("aw-btn-new", 1)
    res_new = _call_lifecycle(res_sel[0], seeded_id, 1)
    draft_new = res_new[0]
    assert draft_new["id"] is None
    assert len(draft_new["steps"]) == 1

    # 5. Thêm điều kiện kích hoạt qua cb_policy_condition_builder
    _set_trig("aw-cond-add", 1)
    draft_with_cond, _ = aw_page.cb_policy_condition_builder(1, [], "ALL", [], [], [], draft_new, catalog)
    assert len(draft_with_cond["condition_rules"]["rules"]) == 1

    # 6. Chèn cấp 2 bằng nút [+] trên Canvas -> cb_canvas_step_actions
    _set_trig({"type": "aw-flow-insert", "after_step": 1}, 1)
    res_ins = aw_page.cb_canvas_step_actions([1], [], [], [], [], draft_with_cond, 1, catalog)
    draft_2steps = res_ins[0]
    assert res_ins[1] == 2
    assert [s["step_no"] for s in draft_2steps["steps"]] == [1, 2]

    # 7. Đổi approver_type cấp 2 sang USERS qua Step Inspector -> options tự chuyển sang danh sách user
    _set_trig("aw-step-approver-type", "USERS")
    sync_out = aw_page.cb_step_inspector_sync(
        "Kế toán trưởng",
        "USERS",
        ["TEMPLATE_OWNER"],  # vai trò cũ phải bị lọc bỏ khi chuyển sang USERS
        "ANY_ONE",
        "PREVIOUS_STEP",
        None,
        False,
        None,
        "WALL_CLOCK",
        None,
        ["IN_APP"],
        "NONE",
        None,
        [],
        "ALL",
        0,
        [],
        [],
        [],
        [],
        draft_2steps,
        2,
        catalog,
    )
    draft_2steps, title_s2, refs_opts, refs_val = sync_out[0], sync_out[1], sync_out[2], sync_out[3]
    assert "Cấp 2" in title_s2
    assert any(o["value"] == "ktt_aw" for o in refs_opts)
    assert refs_val == []

    # Gán người duyệt hợp lệ cho cấp 1 & cấp 2 + điều kiện bỏ qua cho cấp 2
    draft_2steps["code"] = "OCR_CB_FLOW"
    draft_2steps["name"] = "Quy trình kiểm thử Callback"
    draft_2steps["condition_rules"] = {
        "logic": "ALL",
        "rules": [{"field": "total_amount", "op": "GTE", "value": "10000000"}],
    }
    draft_2steps["steps"][0]["step_name"] = "Kiểm soát 1"
    draft_2steps["steps"][0]["approver_type"] = "ROLE"
    draft_2steps["steps"][0]["approver_refs"] = ["TEMPLATE_OWNER"]
    draft_2steps["steps"][1]["approver_type"] = "USERS"
    draft_2steps["steps"][1]["approver_refs"] = ["ktt_aw"]
    draft_2steps["steps"][1]["skip_condition"] = {
        "logic": "ALL",
        "rules": [{"field": "total_amount", "op": "LT", "value": "50000000"}],
    }

    # 8. Lưu quy trình xuống DB qua aw-btn-save
    _set_trig("aw-btn-save", 1)
    res_save = _call_lifecycle(draft_2steps, None, 2)
    saved_draft = res_save[0]
    assert saved_draft["id"] is not None
    assert saved_draft["code"] == "OCR_CB_FLOW"
    assert res_save[4] == 1  # refresh_seq tăng

    # 9. Chạy Dry-run Simulator (tổng tiền 20.000.000 -> cấp 1 WILL_RUN, cấp 2 WILL_SKIP!)
    _set_trig("aw-dryrun-run", 1)
    sim_data, sim_panel = aw_page.cb_run_dryrun(
        1,
        0,
        saved_draft,
        "SAMPLE",
        None,
        "INVOICE",
        "20000000",
        "0.96",
        False,
        "operator_aw",
        "",
    )
    assert sim_data is not None
    assert sim_data["matched"] is True
    assert sim_data["steps"][0]["status"] == "WILL_RUN"
    assert sim_data["steps"][1]["status"] == "WILL_SKIP"
    assert "Sẽ chạy" in _collect_text(sim_panel)
    assert "Tự động bỏ qua" in _collect_text(sim_panel)

    # Render Canvas với sim_data -> tô sáng sim-active và sim-skipped
    canvas_sim, lint_bar = aw_page.cb_render_flow_canvas(saved_draft, 2, sim_data, catalog)
    canvas_str = str(canvas_sim)
    assert "sim-active" in canvas_str
    assert "sim-skipped" in canvas_str
    assert "Cấu hình hợp lệ" in _collect_text(lint_bar)

    # Xóa tô sáng mô phỏng
    _set_trig("aw-dryrun-clear", 1)
    cleared_sim, _ = aw_page.cb_run_dryrun(
        1, 1, saved_draft, "SAMPLE", None, "INVOICE", "20000000", "0.96", False, "", ""
    )
    assert cleared_sim is None

    # JSON lỗi trong Dry-run trả cảnh báo sạch
    _set_trig("aw-dryrun-run", 2)
    bad_sim, bad_panel = aw_page.cb_run_dryrun(
        2, 1, saved_draft, "SAMPLE", None, "INVOICE", "20000000", "0.96", False, "", "{bad json"
    )
    assert bad_sim is no_update
    assert "JSON trường bổ sung không hợp lệ" in _collect_text(bad_panel)

    # 10. Bật quy trình qua aw-btn-toggle-active
    _set_trig("aw-btn-toggle-active", 1)
    res_toggle = _call_lifecycle(saved_draft, saved_draft["id"], 2)
    toggled_draft = res_toggle[0]
    assert toggled_draft["is_active"] is True
    assert res_toggle[9] == "Tạm ngưng"

    # 11. Nhân bản quy trình qua aw-btn-clone
    _set_trig("aw-btn-clone", 1)
    res_clone = _call_lifecycle(toggled_draft, toggled_draft["id"], 1)
    cloned_draft = res_clone[0]
    assert cloned_draft["id"] != toggled_draft["id"]
    assert cloned_draft["code"].startswith("OCR_CB_FLOW_COPY")
    assert cloned_draft["is_active"] is False

    # 12. Mở modal xóa + xác nhận xóa bản sao
    _set_trig("aw-btn-delete-open", 1)
    opened, del_msg = aw_page.cb_toggle_delete_modal(1, 0, cloned_draft)
    assert opened is True
    assert cloned_draft["code"] in _collect_text(del_msg)

    _set_trig("aw-delete-confirm", 1)
    res_del = _call_lifecycle(cloned_draft, cloned_draft["id"], 1)
    assert res_del[7] is False  # đóng delete modal
    assert "Đã xóa quy trình" in _collect_text(res_del[5])

    # 13. TEMPLATE_OWNER chạy Dry-run được nhưng không được Lưu
    monkeypatch.setattr(aw_page, "get_current_ctx", lambda: owner_ctx)
    _set_trig("aw-dryrun-run", 3)
    owner_sim, _ = aw_page.cb_run_dryrun(
        3, 1, toggled_draft, "SAMPLE", None, "INVOICE", "80000000", "0.95", False, "ktt_aw", ""
    )
    assert owner_sim is not None
    assert owner_sim["steps"][1]["status"] == "MAKER_CHECKER_CONFLICT"

    _set_trig("aw-btn-save", 2)
    owner_save = _call_lifecycle(toggled_draft, toggled_draft["id"], 1)
    assert owner_save[0] is no_update
    assert "ADMIN" in _collect_text(owner_save[5])


def test_toggle_active_uses_persisted_state_not_unsaved_switch_draft(
    aw_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fix #9: Quy trình Nháp (persisted_is_active=False) dù gạt Switch is_active=True chưa lưu,
    bấm aw-btn-toggle-active vẫn gửi is_active=True (Bật quy trình).
    """
    import app.ui.pages.approval_workflows as aw_page
    from app.services.approval_workflow import get_rule_builder_catalog

    admin_ctx = aw_ui_env["admin"]
    monkeypatch.setattr(aw_page, "get_current_ctx", lambda: admin_ctx)

    cat_res = get_rule_builder_catalog(admin_ctx, entity_type="OCR_DOC")
    assert cat_res.ok and cat_res.data is not None
    catalog = dict(cat_res.data)

    # Tạo & lưu 1 quy trình ở trạng thái Nháp (is_active=False)
    draft = aw_page.make_blank_policy_draft("OCR_DOC")
    assert draft["persisted_is_active"] is False
    draft["code"] = "OCR_FIX9_DRAFT"
    draft["name"] = "Quy trình kiểm thử Fix 9"
    draft["steps"][0]["step_name"] = "Kiểm soát"
    draft["steps"][0]["approver_type"] = "ROLE"
    draft["steps"][0]["approver_refs"] = ["TEMPLATE_OWNER"]
    draft["is_active"] = False

    saved, err = aw_page.save_policy_action(admin_ctx, draft)
    assert err is None and saved is not None
    assert saved["is_active"] is False
    assert saved["persisted_is_active"] is False

    # User gạt Switch Khối 3 sang True nhưng CHƯA bấm Lưu -> cb_sync_policy_fields_to_draft giữ persisted_is_active=False
    dirty_draft, _ = aw_page.cb_sync_policy_fields_to_draft(
        saved["code"],
        saved["name"],
        saved["entity_type"],
        saved["priority"],
        saved["trigger_mode"],
        saved["scope_filter"]["doc_type_codes"],
        saved["scope_filter"]["source_channels"],
        saved["description"],
        saved["maker_checker_mode"],
        saved["require_comment_on_override"],
        saved["post_action"]["emit_webhook"],
        saved["post_action"]["auto_push_dataset"],
        True,  # Switch gạt sang True chưa lưu
        saved,
    )
    assert dirty_draft["is_active"] is True
    assert dirty_draft["persisted_is_active"] is False

    # Nhãn nút toggle vẫn phải là "Bật quy trình" theo trạng thái đã lưu trong DB
    form_props = aw_page._policy_form_props_for(dirty_draft, catalog, can_edit=True)
    assert form_props[1] == "Bật quy trình"

    # Bấm aw-btn-toggle-active -> phải gửi is_active=True để Bật quy trình
    captured_calls: list[dict[str, Any]] = []
    orig_toggle = aw_page.toggle_policy_active_action

    def _spy_toggle(
        ctx: Any,
        policy_id: int | None,
        *,
        is_active: bool,
        row_version: int | None = None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        captured_calls.append({"policy_id": policy_id, "is_active": is_active, "row_version": row_version})
        return orig_toggle(ctx, policy_id, is_active=is_active, row_version=row_version)

    monkeypatch.setattr(aw_page, "toggle_policy_active_action", _spy_toggle)
    monkeypatch.setattr(
        aw_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id="aw-btn-toggle-active",
            triggered=[{"prop_id": "aw-btn-toggle-active.n_clicks", "value": 1}],
        ),
    )

    step = dirty_draft["steps"][0]
    res = aw_page.cb_policy_lifecycle(
        [],
        0,
        0,
        0,
        1,
        0,
        dirty_draft,
        dirty_draft["id"],
        1,
        0,
        catalog,
        "ALL",
        dirty_draft["code"],
        dirty_draft["name"],
        dirty_draft["entity_type"],
        dirty_draft["priority"],
        dirty_draft["trigger_mode"],
        [],
        [],
        "",
        "ALL",
        [],
        [],
        [],
        dirty_draft["maker_checker_mode"],
        dirty_draft["require_comment_on_override"],
        True,
        False,
        True,
        step["step_name"],
        step["approver_type"],
        step["approver_refs"],
        step["approval_mode"],
        step["send_back_target"],
        "ALL",
        [],
        [],
        [],
    )
    assert len(captured_calls) == 1
    assert captured_calls[0]["is_active"] is True
    assert res[0]["is_active"] is True
    assert res[0]["persisted_is_active"] is True
    assert res[9] == "Tạm ngưng"


def test_step_inspector_skip_op_mount_does_not_loop_and_reselect_is_noop(
    aw_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Chống vòng lặp vô hạn khi mount mới aw-skip-op ở cấp có skip_condition và no-op khi bấm lại cấp đang chọn."""
    import app.ui.pages.approval_workflows as aw_page
    from app.services.approval_workflow import get_rule_builder_catalog

    admin_ctx = aw_ui_env["admin"]
    monkeypatch.setattr(aw_page, "get_current_ctx", lambda: admin_ctx)
    cat_res = get_rule_builder_catalog(admin_ctx, entity_type="OCR_DOC")
    assert cat_res.ok and cat_res.data is not None
    catalog = dict(cat_res.data)

    draft = aw_page.make_blank_policy_draft("OCR_DOC")
    draft, _ = aw_page.insert_step_in_draft(draft, after_step=1)
    draft["steps"][1] = {
        "step_no": 2,
        "step_name": "Kế toán trưởng",
        "approver_type": "ROLE",
        "approver_refs": ["TEMPLATE_OWNER"],
        "approval_mode": "ANY_ONE",
        "quorum_count": None,
        "send_back_target": "SUBMITTER",
        "skip_condition": {
            "logic": "ALL",
            "rules": [{"field": "total_amount", "op": "LT", "value": "50000000"}],
        },
    }

    # 1. Mô phỏng Dash bắn cb_step_inspector_sync khi aw-skip-op mới mount với giá trị KHÔNG đổi -> phải trả (no_update,) * 10
    monkeypatch.setattr(
        aw_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id={"type": "aw-skip-op", "idx": 0},
            triggered=[{"prop_id": '{"idx":0,"type":"aw-skip-op"}.value', "value": "LT"}],
        ),
    )
    res_mount = aw_page.cb_step_inspector_sync(
        "Kế toán trưởng",
        "ROLE",
        ["TEMPLATE_OWNER"],
        "ANY_ONE",
        "SUBMITTER",
        None,
        False,
        None,
        "WALL_CLOCK",
        None,
        ["IN_APP"],
        "NONE",
        None,
        [],
        "ALL",
        0,
        [],
        ["total_amount"],
        ["LT"],
        ["50000000"],
        draft,
        2,
        catalog,
    )
    assert res_mount == (no_update,) * 10

    # 2. Khi user thực sự đổi toán tử sang 1 ngôi (IS_EMPTY) -> re-render aw-skip-rows đúng 1 lần
    monkeypatch.setattr(
        aw_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id={"type": "aw-skip-op", "idx": 0},
            triggered=[{"prop_id": '{"idx":0,"type":"aw-skip-op"}.value', "value": "IS_EMPTY"}],
        ),
    )
    res_unary = aw_page.cb_step_inspector_sync(
        "Kế toán trưởng",
        "ROLE",
        ["TEMPLATE_OWNER"],
        "ANY_ONE",
        "SUBMITTER",
        None,
        False,
        None,
        "WALL_CLOCK",
        None,
        ["IN_APP"],
        "NONE",
        None,
        [],
        "ALL",
        0,
        [],
        ["total_amount"],
        ["IS_EMPTY"],
        ["50000000"],
        draft,
        2,
        catalog,
    )
    assert res_unary[0] is not no_update
    assert res_unary[4] is not no_update

    # 3. Bấm lại đúng cấp đang chọn (step_no=2 khi selected_step_no=2) -> trả (no_update,) * 25
    monkeypatch.setattr(
        aw_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id={"type": "aw-flow-select", "step_no": 2},
            triggered=[{"prop_id": '{"step_no":2,"type":"aw-flow-select"}.n_clicks', "value": 1}],
        ),
    )
    res_same = aw_page.cb_canvas_step_actions([], [0, 1], [], [], [], draft, 2, catalog)
    assert res_same == (no_update,) * 25


def test_active_policy_locks_edit_and_delete_controls(
    aw_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Quy trình Đang bật khóa toàn bộ nút Lưu, Xóa, ô nhập liệu và nút chèn/xóa cấp, nhưng vẫn cho chọn cấp xem."""
    import app.ui.pages.approval_workflows as aw_page
    from app.services.approval_workflow import get_rule_builder_catalog

    admin_ctx = aw_ui_env["admin"]
    monkeypatch.setattr(aw_page, "get_current_ctx", lambda: admin_ctx)
    cat_res = get_rule_builder_catalog(admin_ctx, entity_type="OCR_DOC")
    assert cat_res.ok and cat_res.data is not None
    catalog = dict(cat_res.data)

    active_draft = aw_page.make_blank_policy_draft("OCR_DOC")
    active_draft["id"] = 99
    active_draft["code"] = "WF_ACTIVE_LOCK"
    active_draft["name"] = "Quy trình đang bật"
    active_draft["is_active"] = True
    active_draft["persisted_is_active"] = True
    active_draft, _ = aw_page.insert_step_in_draft(active_draft, after_step=1)

    assert aw_page._is_policy_editable(active_draft, can_edit=True) is False
    lock_out = aw_page.cb_sync_active_lock_controls(active_draft, catalog)
    assert lock_out[0] is not None and "đã khóa chỉnh sửa và xóa" in str(lock_out[0])
    assert all(flag is True for flag in lock_out[1:])

    form_props = aw_page._policy_form_props_for(active_draft, catalog, can_edit=True)
    # toggle_disabled=False, clone_disabled=False, delete_disabled=True
    assert form_props[2] is False
    assert form_props[3] is False
    assert form_props[4] is True

    # Canvas ẩn nút chèn [+] nhưng vẫn cho chọn cấp 2 để xem
    canvas_ui, _ = aw_page.cb_render_flow_canvas(active_draft, 1, None, catalog)
    assert "aw-flow-insert" not in str(canvas_ui)
    monkeypatch.setattr(
        aw_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id={"type": "aw-flow-select", "step_no": 2},
            triggered=[{"prop_id": '{"step_no":2,"type":"aw-flow-select"}.n_clicks', "value": 1}],
        ),
    )
    sel_out = aw_page.cb_canvas_step_actions([], [0, 1], [], [], [], active_draft, 1, catalog)
    assert sel_out[1] == 2

    # Khi Tạm ngưng (persisted_is_active=False) -> mở khóa toàn bộ (gồm 9 control GĐ2)
    paused_draft = dict(active_draft)
    paused_draft["is_active"] = False
    paused_draft["persisted_is_active"] = False
    assert aw_page._is_policy_editable(paused_draft, can_edit=True) is True
    unlock_out = aw_page.cb_sync_active_lock_controls(paused_draft, catalog)
    assert len(unlock_out) == 33
    assert unlock_out[0] is None
    assert all(flag is False for flag in unlock_out[1:])
    # Short-circuit khi prev_locked == locked
    assert aw_page.cb_sync_active_lock_controls(paused_draft, catalog, prev_locked=False) == (no_update,) * 33


# ---------------------------------------------------------------------------
# 4. Task 133 Bước 4B: GĐ2 Step Inspector Fields, ISSUE Entity & Delegation Drawer
# ---------------------------------------------------------------------------


def test_gd2_step_inspector_fields_save_reload_and_sync(
    aw_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lưu & nạp lại đủ trường GĐ2 (Quorum K, Allow Bulk, SLA, Calendar, Remind, Channels, Escalation)
    và kiểm tra đồng bộ Step Inspector không lặp vô hạn.
    """
    import app.ui.pages.approval_workflows as aw_page
    from app.services.approval_workflow import get_rule_builder_catalog

    admin_ctx = aw_ui_env["admin"]
    monkeypatch.setattr(aw_page, "get_current_ctx", lambda: admin_ctx)
    cat_res = get_rule_builder_catalog(admin_ctx, entity_type="OCR_DOC")
    assert cat_res.ok and cat_res.data is not None
    catalog = dict(cat_res.data)

    draft = aw_page.make_blank_policy_draft("OCR_DOC")
    draft["code"] = "WF_GD2_FULL_STEP"
    draft["name"] = "Quy trình GĐ2 đầy đủ SLA và Quorum"

    # 1. Chọn chế độ QUORUM qua cb_step_inspector_sync -> hiện ô Quorum
    monkeypatch.setattr(
        aw_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id="aw-step-mode",
            triggered=[{"prop_id": "aw-step-mode.value", "value": "QUORUM"}],
        ),
    )
    out_q = aw_page.cb_step_inspector_sync(
        "Ban kiểm soát",
        "ROLE",
        ["TEMPLATE_OWNER"],
        "QUORUM",
        "SUBMITTER",
        2,
        True,
        16,
        "BUSINESS_HOURS",
        60,
        ["IN_APP", "EMAIL", "CHAT"],
        "NONE",
        None,
        [],
        "ALL",
        0,
        [],
        [],
        [],
        [],
        draft,
        1,
        catalog,
    )
    assert out_q[5] == {"display": "block"}
    draft = out_q[0]
    assert draft["steps"][0]["approval_mode"] == "QUORUM"
    assert draft["steps"][0]["quorum_count"] == 2
    assert draft["steps"][0]["allow_bulk"] is True
    assert draft["steps"][0]["sla_hours"] == 16
    assert draft["steps"][0]["sla_calendar_mode"] == "BUSINESS_HOURS"
    assert draft["steps"][0]["remind_before_minutes"] == 60
    assert draft["steps"][0]["notify_channels"] == ["IN_APP", "EMAIL", "CHAT"]

    # 2. Chọn ESCALATE_TO -> hiện khối chọn đối tượng leo thang & tự mặc định ROLE
    monkeypatch.setattr(
        aw_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id="aw-step-esc-action",
            triggered=[{"prop_id": "aw-step-esc-action.value", "value": "ESCALATE_TO"}],
        ),
    )
    out_esc = aw_page.cb_step_inspector_sync(
        "Ban kiểm soát",
        "ROLE",
        ["TEMPLATE_OWNER"],
        "QUORUM",
        "SUBMITTER",
        2,
        True,
        16,
        "BUSINESS_HOURS",
        60,
        ["IN_APP", "EMAIL", "CHAT"],
        "ESCALATE_TO",
        None,
        [],
        "ALL",
        0,
        [],
        [],
        [],
        [],
        draft,
        1,
        catalog,
    )
    assert out_esc[6] == {"display": "block"}
    assert out_esc[7] == "ROLE"
    assert any(opt["value"] == "ADMIN" for opt in out_esc[8])
    draft = out_esc[0]

    # 3. Gán escalate_to_refs = ["ADMIN"] và kiểm tra gọi lại với giá trị không đổi -> noop (chống lặp)
    draft = aw_page.update_step_in_draft(draft, 1, {"escalate_to_type": "ROLE", "escalate_to_refs": ["ADMIN"]})
    monkeypatch.setattr(
        aw_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id="aw-step-esc-type",
            triggered=[{"prop_id": "aw-step-esc-type.value", "value": "ROLE"}],
        ),
    )
    noop_out = aw_page.cb_step_inspector_sync(
        "Ban kiểm soát",
        "ROLE",
        ["TEMPLATE_OWNER"],
        "QUORUM",
        "SUBMITTER",
        2,
        True,
        16,
        "BUSINESS_HOURS",
        60,
        ["IN_APP", "EMAIL", "CHAT"],
        "ESCALATE_TO",
        "ROLE",
        ["ADMIN"],
        "ALL",
        0,
        [],
        [],
        [],
        [],
        draft,
        1,
        catalog,
    )
    assert noop_out == (no_update,) * 10

    # 4. Lưu xuống DB qua cb_policy_lifecycle (aw-btn-save) -> đọc lại từ DB (mô phỏng F5)
    monkeypatch.setattr(
        aw_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id="aw-btn-save",
            triggered=[{"prop_id": "aw-btn-save.n_clicks", "value": 1}],
        ),
    )
    save_res = aw_page.cb_policy_lifecycle(
        [],
        0,
        1,
        0,
        0,
        0,
        draft,
        None,
        1,
        0,
        catalog,
        "ALL",
        draft["code"],
        draft["name"],
        "OCR_DOC",
        10,
        "MANUAL_SUBMIT",
        [],
        [],
        "Mô tả quy trình GĐ2",
        "ALL",
        [],
        [],
        [],
        "NO_SELF_APPROVE",
        True,
        True,
        False,
        False,
        "Ban kiểm soát",
        "ROLE",
        ["TEMPLATE_OWNER"],
        "QUORUM",
        "SUBMITTER",
        "ALL",
        [],
        [],
        [],
        2,
        True,
        16,
        "BUSINESS_HOURS",
        60,
        ["IN_APP", "EMAIL", "CHAT"],
        "ESCALATE_TO",
        "ROLE",
        ["ADMIN"],
    )
    saved = save_res[0]
    assert saved is not no_update and saved["id"] is not None

    reloaded, err = aw_page.load_policy_detail_action(admin_ctx, int(saved["id"]))
    assert err is None and reloaded is not None
    st = reloaded["steps"][0]
    assert st["approval_mode"] == "QUORUM"
    assert st["quorum_count"] == 2
    assert st["allow_bulk"] is True
    assert st["sla_hours"] == 16
    assert st["sla_calendar_mode"] == "BUSINESS_HOURS"
    assert st["remind_before_minutes"] == 60
    assert st["notify_channels"] == ["IN_APP", "EMAIL", "CHAT"]
    assert st["escalation_action"] == "ESCALATE_TO"
    assert st["escalate_to_type"] == "ROLE"
    assert st["escalate_to_refs"] == ["ADMIN"]

    # 5. Canvas hiển thị đủ badge Quorum 2, Duyệt hàng loạt và nhánh SLA 16 giờ
    canvas_ui, _ = aw_page.cb_render_flow_canvas(reloaded, 1, None, catalog)
    canvas_txt = _collect_text(canvas_ui)
    assert "Quorum 2" in canvas_txt
    assert "Duyệt hàng loạt" in canvas_txt
    assert "SLA 16 giờ" in canvas_txt


def test_issue_entity_policy_catalog_and_dryrun(
    aw_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tạo quy trình phân hệ ISSUE, kiểm tra cb_refresh_rule_catalog('ISSUE', ...) giữ can_edit=True
    và chạy Dry-run Simulator cho ISSUE.
    """
    import app.ui.pages.approval_workflows as aw_page

    admin_ctx = aw_ui_env["admin"]
    monkeypatch.setattr(aw_page, "get_current_ctx", lambda: admin_ctx)

    # 1. cb_refresh_rule_catalog cho ISSUE trả đủ trường ISSUE và giữ can_edit=True
    issue_draft = aw_page.make_blank_policy_draft("ISSUE")
    new_cat, cond_ui, skip_ui = aw_page.cb_refresh_rule_catalog("ISSUE", [], issue_draft, 1)
    assert isinstance(new_cat, dict)
    assert new_cat.get("entity_type") == "ISSUE"
    assert new_cat.get("can_edit") is True
    field_keys = {f["key"] for f in new_cat.get("fields") or []}
    assert {"abs_diff_amount", "status", "reason_code", "template_code"}.issubset(field_keys)
    assert cond_ui is not None and skip_ui is not None

    # 2. Tạo & lưu quy trình ISSUE có điều kiện abs_diff_amount >= 10000000
    issue_draft["code"] = "WF_ISSUE_HIGH_DIFF"
    issue_draft["name"] = "Phê duyệt chênh lệch giá trị lớn"
    issue_draft["condition_rules"] = {
        "logic": "ALL",
        "rules": [{"field": "abs_diff_amount", "op": "GTE", "value": "10000000"}],
    }
    issue_draft["steps"][0]["step_name"] = "Trưởng bộ phận đối soát"
    issue_draft["steps"][0]["approver_type"] = "ROLE"
    issue_draft["steps"][0]["approver_refs"] = ["TEMPLATE_OWNER"]
    issue_draft["steps"][0]["sla_hours"] = 8
    issue_draft["steps"][0]["allow_bulk"] = True

    saved, err = aw_page.save_policy_action(admin_ctx, issue_draft)
    assert err is None and saved is not None
    assert saved["entity_type"] == "ISSUE"

    reloaded, reload_err = aw_page.load_policy_detail_action(admin_ctx, int(saved["id"]))
    assert reload_err is None and reloaded is not None
    assert reloaded["entity_type"] == "ISSUE"
    assert reloaded["steps"][0]["sla_hours"] == 8
    assert reloaded["steps"][0]["allow_bulk"] is True

    # 3. Dry-run cho ISSUE với diff_amount = 25000000 -> khớp quy trình và WILL_RUN
    monkeypatch.setattr(
        aw_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id="aw-dryrun-run",
            triggered=[{"prop_id": "aw-dryrun-run.n_clicks", "value": 1}],
        ),
    )
    sim_data, sim_panel = aw_page.cb_run_dryrun(
        1,
        0,
        reloaded,
        "SAMPLE",
        None,
        "DTP_HD",
        "25000000",
        "",
        False,
        "operator_aw",
        '{"reason_code": "MISSING_IN_DB"}',
    )
    assert sim_data is not None
    assert sim_data["matched"] is True
    assert sim_data["steps"][0]["status"] == "WILL_RUN"
    assert sim_data["steps"][0].get("predicted_due_at") is not None
    panel_txt = _collect_text(sim_panel)
    assert "Sẽ chạy" in panel_txt
    assert "Hạn SLA dự kiến" in panel_txt


def test_delegation_drawer_callbacks_end_to_end(
    aw_ui_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Drawer Ủy quyền vắng mặt: Mở -> Tạo -> Tải lại layout (F5) -> Làm mới form -> Thu hồi."""
    import app.ui.pages.approval_workflows as aw_page
    from app.services.approval_workflow import get_rule_builder_catalog

    admin_ctx = aw_ui_env["admin"]
    owner_ctx = aw_ui_env["owner"]
    ktt_ctx = aw_ui_env["ktt"]

    monkeypatch.setattr(aw_page, "get_current_ctx", lambda: admin_ctx)
    cat_res = get_rule_builder_catalog(admin_ctx, entity_type="OCR_DOC")
    assert cat_res.ok and cat_res.data is not None
    catalog = dict(cat_res.data)

    # 1. Mở Drawer Ủy quyền
    open_out = aw_page.cb_open_delegation_drawer(1, catalog, [])
    assert open_out[0] is True
    assert open_out[3] == str(admin_ctx.user_id)
    assert any(o["value"] == str(owner_ctx.user_id) for o in open_out[2])
    assert open_out[6] and open_out[7]  # default VN datetime-local window

    # 2. Tạo lịch ủy quyền owner_aw -> ktt_aw bằng giờ VN (+07)
    save_out = aw_page.cb_save_delegation(
        1,
        str(owner_ctx.user_id),
        str(ktt_ctx.user_id),
        "ISSUE",
        None,
        "2030-05-01T08:00",
        "2030-05-05T17:30",
        "Nghỉ phép năm",
    )
    list_ui, feedback_ui, toast_ui, cleared_to, cleared_pol, cleared_reason = save_out
    assert cleared_to is None and cleared_pol is None and cleared_reason == ""
    assert "owner_aw" in _collect_text(feedback_ui)
    assert "ktt_aw" in _collect_text(feedback_ui)
    assert isinstance(toast_ui, list) and len(toast_ui) == 1
    list_txt = _collect_text(list_ui)
    assert "owner_aw" in list_txt and "ktt_aw" in list_txt and "Nghỉ phép năm" in list_txt

    # Tìm ID nút Thu hồi pattern-matching
    revoke_ids = [
        i for i in _all_ids(list_ui) if isinstance(i, dict) and i.get("type") == "aw-del-revoke"
    ]
    assert len(revoke_ids) == 1
    del_id = int(revoke_ids[0]["id"])

    # 3. Mô phỏng F5 reload layout() -> dữ liệu ủy quyền bền vững trong DB (UI-011)
    reloaded_layout = aw_page.layout()
    drawer_list = _find_by_id(reloaded_layout, "aw-del-list-wrap")
    assert drawer_list is not None
    assert "Nghỉ phép năm" in _collect_text(drawer_list)

    # 4. Nút Làm mới biểu mẫu trả giá trị mặc định sạch
    reset_out = aw_page.cb_reset_delegation_form(1)
    assert reset_out[0] == str(admin_ctx.user_id)
    assert reset_out[1] is None
    assert reset_out[2] == "*"
    assert reset_out[6] == ""

    # 5. Thu hồi lịch ủy quyền qua callback pattern-matching riêng biệt
    monkeypatch.setattr(
        aw_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id={"type": "aw-del-revoke", "id": del_id},
            triggered=[{"prop_id": f'{{"id":{del_id},"type":"aw-del-revoke"}}.n_clicks', "value": 1}],
        ),
    )
    rev_list, rev_fb, rev_toast = aw_page.cb_revoke_delegation([1])
    assert "Đã thu hồi" in _collect_text(rev_fb)
    assert "Đã thu hồi" in _collect_text(rev_list)
    assert isinstance(rev_toast, list) and len(rev_toast) == 1

    # 6. TEMPLATE_OWNER cũng mở Drawer và tự tạo ủy quyền cho chính mình được
    monkeypatch.setattr(aw_page, "get_current_ctx", lambda: owner_ctx)
    owner_open = aw_page.cb_open_delegation_drawer(1, catalog, [])
    assert owner_open[0] is True
    assert owner_open[3] == str(owner_ctx.user_id)
    owner_save = aw_page.cb_save_delegation(
        1,
        str(admin_ctx.user_id),  # non-admin cố truyền người khác -> server tự ép về chính mình
        str(ktt_ctx.user_id),
        "*",
        None,
        "2030-06-01T08:00",
        "2030-06-02T17:00",
        "Công tác ngắn ngày",
    )
    assert "owner_aw" in _collect_text(owner_save[1])
    assert "ktt_aw" in _collect_text(owner_save[1])


def test_open_dryrun_modal_issue_uses_recon_templates_and_never_invoice() -> None:
    """Finding #11 & #13: Dry-run modal phân hệ ISSUE nạp danh sách templates thật, reset về None (không chọn INVOICE)."""
    import app.ui.pages.approval_workflows as aw_page
    from app.ui.components.approval_delegation_drawer import (
        vn_datetime_local_to_utc_iso as shared_vn_to_utc,
    )

    assert aw_page.vn_datetime_local_to_utc_iso is shared_vn_to_utc

    catalog = {
        "doc_types": [{"value": "INVOICE", "label": "INVOICE — Hóa đơn GTGT"}],
        "templates": [
            {"code": "DTP_HD_TN", "name": "Hóa đơn tác nghiệp"},
            {"code": "BANK_RECON", "name": "Đối soát ngân hàng"},
        ],
        "sample_docs": [{"id": 10, "label": "#10 · INVOICE · inv.pdf"}],
        "sample_issues": [{"id": 20, "label": "#20 · DTP_HD_TN · KEY-001"}],
    }

    # 1. Phân hệ ISSUE không cấu hình scope_filter -> dt_opts lấy từ templates, preferred_dt = None (không phải INVOICE)
    issue_draft = aw_page.make_blank_policy_draft("ISSUE")
    res_issue = aw_page.cb_open_dryrun_modal(1, catalog, issue_draft)
    assert res_issue[0] is True
    assert res_issue[3] == [{"value": "20", "label": "#20 · DTP_HD_TN · KEY-001"}]
    assert res_issue[4] == "Mã template đối soát"
    assert res_issue[5] == [
        {"value": "DTP_HD_TN", "label": "DTP_HD_TN — Hóa đơn tác nghiệp"},
        {"value": "BANK_RECON", "label": "BANK_RECON — Đối soát ngân hàng"},
    ]
    assert res_issue[6] is None

    # 2. Phân hệ ISSUE có cấu hình scope template cụ thể -> ưu tiên template đó
    scoped_issue_draft = aw_page.make_blank_policy_draft("ISSUE")
    scoped_issue_draft["scope_filter"] = {"doc_type_codes": ["BANK_RECON"], "source_channels": []}
    res_scoped = aw_page.cb_open_dryrun_modal(1, catalog, scoped_issue_draft)
    assert res_scoped[6] == "BANK_RECON"

    # 3. Phân hệ OCR_DOC vẫn giữ nguyên danh sách doc_types và chọn INVOICE
    ocr_draft = aw_page.make_blank_policy_draft("OCR_DOC")
    res_ocr = aw_page.cb_open_dryrun_modal(1, catalog, ocr_draft)
    assert res_ocr[4] == "Loại chứng từ"
    assert res_ocr[5] == [{"value": "INVOICE", "label": "INVOICE — Hóa đơn GTGT"}]
    assert res_ocr[6] == "INVOICE"
