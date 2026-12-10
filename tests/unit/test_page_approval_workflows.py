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
    draft_2steps, title_s2, refs_opts, refs_val, _ = aw_page.cb_step_inspector_sync(
        "Kế toán trưởng",
        "USERS",
        ["TEMPLATE_OWNER"],  # vai trò cũ phải bị lọc bỏ khi chuyển sang USERS
        "ANY_ONE",
        "PREVIOUS_STEP",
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

    # 1. Mô phỏng Dash bắn cb_step_inspector_sync khi aw-skip-op mới mount với giá trị KHÔNG đổi -> phải trả (no_update,) * 5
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
    assert res_mount == (no_update, no_update, no_update, no_update, no_update)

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

    # 3. Bấm lại đúng cấp đang chọn (step_no=2 khi selected_step_no=2) -> trả (no_update,) * 13
    monkeypatch.setattr(
        aw_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id={"type": "aw-flow-select", "step_no": 2},
            triggered=[{"prop_id": '{"step_no":2,"type":"aw-flow-select"}.n_clicks', "value": 1}],
        ),
    )
    res_same = aw_page.cb_canvas_step_actions([], [0, 1], [], [], [], draft, 2, catalog)
    assert res_same == (no_update,) * 13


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

    # Khi Tạm ngưng (persisted_is_active=False) -> mở khóa toàn bộ
    paused_draft = dict(active_draft)
    paused_draft["is_active"] = False
    paused_draft["persisted_is_active"] = False
    assert aw_page._is_policy_editable(paused_draft, can_edit=True) is True
    unlock_out = aw_page.cb_sync_active_lock_controls(paused_draft, catalog)
    assert unlock_out[0] is None
    assert all(flag is False for flag in unlock_out[1:])
