"""Unit tests for Task 117 Tab/Master-Detail DFF integration: /lookups, /mail-template-studio, /report-lovs."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import dash
import pytest
from sqlalchemy import create_engine, select

from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_lookup_code,
    recon_lookup_type,
    recon_mail_template,
    recon_user,
)


def _walk(node: Any) -> Any:
    yield node
    children = getattr(node, "children", None)
    if isinstance(children, (list, tuple)):
        for ch in children:
            if ch is not None:
                yield from _walk(ch)
    elif children is not None:
        yield from _walk(children)


def _dump(component: Any) -> str:
    def conv(obj: Any) -> Any:
        if hasattr(obj, "to_plotly_json"):
            return obj.to_plotly_json()
        if isinstance(obj, (list, tuple)):
            return [conv(o) for o in obj]
        if isinstance(obj, dict):
            return {k: conv(v) for k, v in obj.items()}
        return obj

    return json.dumps(conv(component), ensure_ascii=False, default=str)


def _collect_static_ids(node: Any) -> list[str]:
    return [
        cid
        for comp in _walk(node)
        if isinstance((cid := getattr(comp, "id", None)), str)
    ]


@pytest.fixture()
def dff_tab_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.seeds import ensure_all_dff_seeds
    from app.services import lookup as lookup_mod
    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache
    from tests.conftest import seed_perm_basics

    df_repo.clear_cache()
    lookup_mod._clear_cache()

    db_file = tmp_path / "dff_tab_pages.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-dff-tab-pages-123456")
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)

    import app.services.data_source  # noqa: F401
    import app.services.mail_template_studio  # noqa: F401
    import app.services.report_source  # noqa: F401
    import app.services.shared_lov  # noqa: F401
    import app.services.smtp_settings  # noqa: F401

    for mod_path in (
        "app.db.engine",
        "app.services.perm",
        "app.services.menu_sync",
        "app.services.data_source",
        "app.services.lookup",
        "app.services.mail_template_studio",
        "app.services.smtp_settings",
        "app.services.report_source",
    ):
        monkeypatch.setattr(f"{mod_path}.get_recon_engine", lambda: engine)

    sync_from_code(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        for uid, uname in [(1, "admin"), (2, "owner"), (3, "viewer")]:
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=uname.upper(),
                    PASSWORD_HASH="x",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    FAILED_COUNT=0,
                    SESSION_VERSION=1,
                    CREATED_BY="seed",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        lookup_mod.ensure_default_lookup_data(conn)

    seed_perm_basics(engine, {1: ["ADMIN"], 2: ["TEMPLATE_OWNER"], 3: ["VIEWER"]})
    clear_perm_cache()
    ensure_all_dff_seeds("admin")

    yield {
        "engine": engine,
        "admin": Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN]),
        "owner": Ctx(user_id=2, username="owner", full_name="Owner", roles=[Role.TEMPLATE_OWNER]),
        "viewer": Ctx(user_id=3, username="viewer", full_name="Viewer", roles=[Role.VIEWER]),
    }

    df_repo.clear_cache()
    lookup_mod._clear_cache()
    clear_perm_cache()
    engine.dispose()
    get_settings.cache_clear()


def _publish_ext_fields(entity_code: str, extra_fields: list[Any]) -> None:
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field

    fields, draft_layout = df_repo.get_draft(entity_code)
    layout_json = draft_layout.layout_json
    for f in extra_fields:
        fields.append(f)
        layout_json = place_field(layout_json, f.field_code, tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft(entity_code, fields, layout_json, actor="admin")
    df_repo.publish(entity_code, note="publish-ext", actor="admin")


def test_lookups_lookup_type_dff_tab_save_rbac_and_audit(
    dff_tab_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ui.pages.lookups as page
    from app.dynamic_form.callbacks import _handle_dynamic_form_save
    from app.dynamic_form.dff_service import save_record_ext_only
    from app.dynamic_form.ids import df_saved_signal_id
    from app.dynamic_form.models import FieldMeta
    from app.services.lookup import list_lookup_types

    admin = dff_tab_env["admin"]
    owner = dff_tab_env["owner"]
    engine = dff_tab_env["engine"]
    monkeypatch.setattr(page, "get_current_ctx", lambda: admin)
    monkeypatch.setattr("app.dynamic_form.callbacks.get_current_ctx", lambda: admin)

    # 1. Trước khi publish EXT cho LOOKUP_TYPE: thanh Tabs ẩn, Admin vẫn có link Thiết kế form
    tabs_init, style_init, _ = page.render_type_dff_tab_state(admin, "ISSUE_REASON")
    assert len(tabs_init) == 1
    assert style_init == {"display": "none"}
    init_dump = _dump(page.layout())
    assert "/form-designer?entity=LOOKUP_TYPE" in init_dump
    assert "/form-designer?entity=LOOKUP_CODE" in init_dump

    # 2. Publish 2 trường EXT cho LOOKUP_TYPE
    _publish_ext_fields(
        "LOOKUP_TYPE",
        [
            FieldMeta(
                entity_code="LOOKUP_TYPE",
                field_code="OWNER_UNIT",
                label="Đơn vị quản lý",
                data_type="TEXT",
                storage="EXT",
                required=True,
            ),
            FieldMeta(
                entity_code="LOOKUP_TYPE",
                field_code="SYS_POLICY_NOTE",
                label="Ghi chú chính sách hệ thống",
                data_type="TEXT",
                storage="EXT",
                visible_when={"field": "IS_SYSTEM", "op": "eq", "value": "Y"},
            ),
        ],
    )

    tabs_pub, style_pub, panel_pub = page.render_type_dff_tab_state(admin, "ISSUE_REASON")
    assert len(tabs_pub) == 2
    assert style_pub == {}
    panel_dump = _dump(panel_pub)
    assert "Thông tin mở rộng — Nguyên nhân chênh lệch (ISSUE_REASON)" in panel_dump
    assert "OWNER_UNIT" in panel_dump
    assert "SYS_POLICY_NOTE" in panel_dump
    assert "/form-designer?entity=LOOKUP_TYPE" in panel_dump

    # 3. RBAC: non-admin (owner) bị chặn lưu LOOKUP_TYPE
    denied = save_record_ext_only(owner, "LOOKUP_TYPE", "ISSUE_REASON", {"OWNER_UNIT": "KHOI_VH"})
    assert not denied.ok

    # 4. Validation lỗi thiếu trường bắt buộc qua _handle_dynamic_form_save (ext_only=True)
    meta_store = {
        "entity_code": "LOOKUP_TYPE",
        "form_key": page.LK_TYPE_FORM_KEY,
        "mode": "edit",
        "record_id": "ISSUE_REASON",
        "ext_only": True,
    }
    err_ids = [
        {"type": "df-error", "form": page.LK_TYPE_FORM_KEY, "field": "OWNER_UNIT"},
        {"type": "df-error", "form": page.LK_TYPE_FORM_KEY, "field": "SYS_POLICY_NOTE"},
    ]
    errs_bad, alert_bad, sig_bad = _handle_dynamic_form_save(
        1,
        ["", "Ghi chú"],
        [
            {"type": "df-input", "form": page.LK_TYPE_FORM_KEY, "field": "OWNER_UNIT"},
            {"type": "df-input", "form": page.LK_TYPE_FORM_KEY, "field": "SYS_POLICY_NOTE"},
        ],
        [],
        [],
        err_ids,
        meta_store,
    )
    assert errs_bad[0] != ""
    assert alert_bad is not None
    assert sig_bad is dash.no_update

    # 5. Lưu hợp lệ -> ghi DB + Audit Log + cập nhật badge số trường đã điền
    errs_ok, alert_ok, sig_ok = _handle_dynamic_form_save(
        2,
        ["KHOI_VAN_HANH", "Chính sách chuẩn"],
        [
            {"type": "df-input", "form": page.LK_TYPE_FORM_KEY, "field": "OWNER_UNIT"},
            {"type": "df-input", "form": page.LK_TYPE_FORM_KEY, "field": "SYS_POLICY_NOTE"},
        ],
        [],
        [],
        err_ids,
        meta_store,
    )
    assert errs_ok == ["", ""]
    assert alert_ok is None
    assert isinstance(sig_ok, dict) and sig_ok["record_id"] == "ISSUE_REASON"

    types_res = list_lookup_types(admin)
    assert types_res.ok and types_res.data
    ir_row = next(t for t in types_res.data if t["lookup_type"] == "ISSUE_REASON")
    assert ir_row["ext_attrs"] == {
        "OWNER_UNIT": "KHOI_VAN_HANH",
        "SYS_POLICY_NOTE": "Chính sách chuẩn",
    }

    with engine.connect() as conn:
        raw_ext = conn.execute(
            select(recon_lookup_type.c.EXT_ATTRS).where(recon_lookup_type.c.LOOKUP_TYPE == "ISSUE_REASON")
        ).scalar_one()
        assert json.loads(raw_ext)["OWNER_UNIT"] == "KHOI_VAN_HANH"
        audit_rows = conn.execute(
            select(recon_audit_log.c.ID).where(
                recon_audit_log.c.ENTITY == "DFF:LOOKUP_TYPE",
                recon_audit_log.c.ENTITY_ID == "ISSUE_REASON",
            )
        ).all()
        assert len(audit_rows) == 1

    monkeypatch.setattr(
        dash,
        "ctx",
        SimpleNamespace(triggered_id=df_saved_signal_id(page.LK_TYPE_FORM_KEY)),
    )
    tabs_after, _, _, next_tab_after = page.cb_sync_lookup_type_dff_tab("ISSUE_REASON", sig_ok, "ext")
    assert "2" in _dump(tabs_after)
    assert next_tab_after is dash.no_update

    next_ref, toasts = page.cb_refresh_on_dff_saved(sig_ok, None, 3)
    assert next_ref is dash.no_update
    assert isinstance(toasts, list) and len(toasts) == 1

    # 6. Regression Fix #5: Lưu LOOKUP_CODE modal hoặc refresh bảng mã không bao giờ ghi đè tab LOOKUP_TYPE đang gõ dở
    monkeypatch.setattr(
        dash,
        "ctx",
        SimpleNamespace(triggered_id=df_saved_signal_id(page.LK_CODE_FORM_KEY)),
    )
    code_ref, code_toasts = page.cb_refresh_on_dff_saved(None, {"record_id": "ISSUE_REASON::ROUNDING", "ts": 2.0}, 3)
    assert code_ref == 4
    assert code_toasts is dash.no_update

    monkeypatch.setattr(
        dash,
        "ctx",
        SimpleNamespace(triggered_id="lookups-selected-type-store"),
    )
    with pytest.raises(dash.exceptions.PreventUpdate):
        page.cb_sync_lookup_type_dff_tab(
            "ISSUE_REASON",
            None,
            "ext",
            meta_list=[{"form_key": page.LK_TYPE_FORM_KEY, "record_id": "ISSUE_REASON"}],
        )


def test_lookups_lookup_code_composite_pk_modal_and_show_in_list_columns(
    dff_tab_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ui.pages.lookups as page
    from app.dynamic_form.dff_service import save_record_ext_only
    from app.dynamic_form.models import FieldMeta
    from app.services.lookup import list_lookup_codes
    from app.services.shared_lov import create_shared_lov
    from app.ui.components.dff_modal import open_dff_modal_view

    admin = dff_tab_env["admin"]
    owner = dff_tab_env["owner"]
    engine = dff_tab_env["engine"]
    monkeypatch.setattr(page, "get_current_ctx", lambda: admin)
    monkeypatch.setattr("app.ui.components.dff_modal.get_current_ctx", lambda: admin)

    # Tạo Shared LOV tĩnh để kiểm chứng phân giải nhãn LOV trên bảng dmc.Table
    lov_res = create_shared_lov(
        admin,
        {
            "code": "LOV_SLA_TEAM",
            "name": "Nhóm xử lý SLA",
            "lov_type": "STATIC",
            "static_json": [
                {"value": "TEAM_KT", "label": "Tổ Kế toán đối soát"},
                {"value": "TEAM_IT", "label": "Tổ Vận hành CNTT"},
            ],
            "is_active": True,
        },
    )
    assert lov_res.ok

    # 1. Trước khi publish LOOKUP_CODE: không có nút DFF, không có cột "Mở rộng" và không có cột mở rộng
    before_tbl = page.render_code_table(admin, lookup_type="ISSUE_STATUS")
    before_ths = [getattr(c, "children", None) for c in _walk(before_tbl) if type(c).__name__ == "TableTh"]
    assert "lookups-code-dff-btn" not in _dump(before_tbl)
    assert "Mở rộng" not in before_ths

    # 2. Publish LOOKUP_CODE với 2 cột show_in_list=True và 1 trường show_in_list=False
    _publish_ext_fields(
        "LOOKUP_CODE",
        [
            FieldMeta(
                entity_code="LOOKUP_CODE",
                field_code="SLA_HOURS",
                label="Cam kết SLA (giờ)",
                data_type="NUMBER",
                storage="EXT",
                required=True,
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="LOOKUP_CODE",
                field_code="SLA_TEAM",
                label="Nhóm phụ trách",
                data_type="LOV",
                lov_code="LOV_SLA_TEAM",
                storage="EXT",
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="LOOKUP_CODE",
                field_code="INTERNAL_GUIDE",
                label="Hướng dẫn nội bộ ẩn trên bảng",
                data_type="TEXT",
                storage="EXT",
                show_in_list=False,
            ),
        ],
    )

    table_pub = page.render_code_table(admin, lookup_type="ISSUE_STATUS")
    pub_ths = [getattr(c, "children", None) for c in _walk(table_pub) if type(c).__name__ == "TableTh"]
    pub_dump = _dump(table_pub)
    assert "Cam kết SLA (giờ)" in pub_ths
    assert "Nhóm phụ trách" in pub_ths
    assert "Hướng dẫn nội bộ ẩn trên bảng" not in pub_ths
    assert "Mở rộng" in pub_ths
    assert "ISSUE_STATUS::OPEN" in pub_dump

    # Đảm bảo nút DFF nằm ở cột "Mở rộng" riêng, KHÔNG trộn vào Group cột "Thao tác"
    for comp in _walk(table_pub):
        if type(comp).__name__ == "Group":
            action_types = {
                d.id.get("type")
                for d in _walk(comp)
                if type(d).__name__ == "ActionIcon" and isinstance(getattr(d, "id", None), dict)
            }
            if "lookups-edit-code-btn" in action_types:
                assert "lookups-code-dff-btn" not in action_types

    # 3. Guard n_clicks=0/None không mở modal; n_clicks=1 phát đúng composite PK ISSUE_STATUS::OPEN
    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(
            triggered=[
                {
                    "prop_id": '{"type": "lookups-code-dff-btn", "index": "ISSUE_STATUS::OPEN"}.n_clicks',
                    "value": 0,
                }
            ]
        ),
    )
    with pytest.raises(dash.exceptions.PreventUpdate):
        page.cb_open_code_dff_modal([0])

    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(
            triggered=[
                {
                    "prop_id": '{"type": "lookups-code-dff-btn", "index": "ISSUE_STATUS::OPEN"}.n_clicks',
                    "value": 1,
                }
            ]
        ),
    )
    open_payload = page.cb_open_code_dff_modal([1])
    assert open_payload["record_id"] == "ISSUE_STATUS::OPEN"

    # 4. Mở Modal DFF qua open_dff_modal_view với khóa ghép ISSUE_STATUS::OPEN
    opened, header_nodes, modal_form, save_disabled = open_dff_modal_view(
        open_payload,
        form_key=page.LK_CODE_FORM_KEY,
        entity_code="LOOKUP_CODE",
    )
    assert opened is True
    assert save_disabled is False
    assert "OPEN" in _dump(header_nodes)
    assert "/form-designer?entity=LOOKUP_CODE" in _dump(header_nodes)
    assert "SLA_HOURS" in _dump(modal_form)

    # Non-admin bị disable nút Lưu trong modal LOOKUP_CODE và không thấy link Thiết kế form
    monkeypatch.setattr("app.ui.components.dff_modal.get_current_ctx", lambda: owner)
    _, owner_hdr, _, owner_save_disabled = open_dff_modal_view(
        open_payload,
        form_key=page.LK_CODE_FORM_KEY,
        entity_code="LOOKUP_CODE",
    )
    assert owner_save_disabled is True
    assert "/form-designer" not in _dump(owner_hdr)

    # 5. Lưu DFF cho đúng bản ghi ghép ISSUE_STATUS::OPEN -> không chạm ISSUE_STATUS::RESOLVED
    save_res = save_record_ext_only(
        admin,
        "LOOKUP_CODE",
        "ISSUE_STATUS::OPEN",
        {
            "SLA_HOURS": 12,
            "SLA_TEAM": "TEAM_KT",
            "INTERNAL_GUIDE": "Đối chiếu sổ phụ ngay",
        },
    )
    assert save_res.ok, save_res.message

    codes_res = list_lookup_codes(admin, lookup_type="ISSUE_STATUS")
    assert codes_res.ok and codes_res.data
    by_code = {c["lookup_code"]: c for c in codes_res.data}
    assert by_code["OPEN"]["ext_attrs"] == {
        "SLA_HOURS": 12,
        "SLA_TEAM": "TEAM_KT",
        "INTERNAL_GUIDE": "Đối chiếu sổ phụ ngay",
    }
    assert by_code["RESOLVED"]["ext_attrs"] == {}

    with engine.connect() as conn:
        open_db_ext = conn.execute(
            select(recon_lookup_code.c.EXT_ATTRS).where(
                recon_lookup_code.c.LOOKUP_TYPE == "ISSUE_STATUS",
                recon_lookup_code.c.LOOKUP_CODE == "OPEN",
            )
        ).scalar_one()
        assert json.loads(open_db_ext)["SLA_TEAM"] == "TEAM_KT"

    # 6. Render lại bảng (mặc định 2/3 cột): hiển thị nhãn LOV "Tổ Kế toán đối soát" và số "12"
    refreshed_dump = _dump(page.render_code_table(admin, lookup_type="ISSUE_STATUS"))
    assert "Tổ Kế toán đối soát" in refreshed_dump
    assert "12" in refreshed_dump
    assert "Đối chiếu sổ phụ ngay" not in refreshed_dump

    # 7. Runtime Column Picker ("Ẩn/hiện cột (k/N)"): bật/tắt cả 5 cột chuẩn + 3 cột EXT ngay trên bảng
    base_lk_fields = [str(c["field"]) for c in page._BASE_TABLE_COLS]
    picker_init_dump = _dump(page.cb_sync_code_ext_picker_slot(None, 1))
    assert "Ẩn/hiện cột (7/8)" in picker_init_dump

    with pytest.raises(dash.exceptions.PreventUpdate):
        page.cb_update_code_ext_vis_store([[*base_lk_fields, "ext__SLA_HOURS", "ext__SLA_TEAM"]], None)

    vis_all = page.cb_update_code_ext_vis_store(
        [[*base_lk_fields, "ext__SLA_HOURS", "ext__SLA_TEAM", "ext__INTERNAL_GUIDE"]],
        None,
    )
    assert vis_all["ext__SLA_HOURS"] is True
    assert vis_all["ext__SLA_TEAM"] is True
    assert vis_all["ext__INTERNAL_GUIDE"] is True
    picker_all_dump = _dump(page.cb_sync_code_ext_picker_slot(vis_all, 2))
    assert "Ẩn/hiện cột (8/8)" in picker_all_dump

    all_cols_table_dump = _dump(
        page.render_code_table(admin, lookup_type="ISSUE_STATUS", ext_vis_map=vis_all)
    )
    assert "Hướng dẫn nội bộ ẩn trên bảng" in all_cols_table_dump
    assert "Đối chiếu sổ phụ ngay" in all_cols_table_dump

    # Bỏ chọn toàn bộ -> giữ tối thiểu cột chính 'Mã Code' (1/8), ẩn hết cột EXT, cột "Mở rộng" vẫn hiển thị và Modal vẫn đủ 100% 3 trường EXT
    vis_none = page.cb_update_code_ext_vis_store([[]], vis_all)
    assert vis_none["lookup_code"] is True
    assert vis_none["ext__SLA_HOURS"] is False
    assert vis_none["ext__SLA_TEAM"] is False
    assert vis_none["ext__INTERNAL_GUIDE"] is False
    picker_none_dump = _dump(page.cb_sync_code_ext_picker_slot(vis_none, 3))
    assert "Ẩn/hiện cột (1/8)" in picker_none_dump

    none_cols_tbl = page.render_code_table(admin, lookup_type="ISSUE_STATUS", ext_vis_map=vis_none)
    none_ths = [getattr(c, "children", None) for c in _walk(none_cols_tbl) if type(c).__name__ == "TableTh"]
    none_cols_table_dump = _dump(none_cols_tbl)
    assert "Cam kết SLA (giờ)" not in none_ths
    assert "Nhóm phụ trách" not in none_ths
    assert "Hướng dẫn nội bộ ẩn trên bảng" not in none_ths
    assert "Mở rộng" in none_ths
    assert "ISSUE_STATUS::OPEN" in none_cols_table_dump

    monkeypatch.setattr("app.ui.components.dff_modal.get_current_ctx", lambda: admin)
    _, _, modal_all_fields, _ = open_dff_modal_view(
        open_payload,
        form_key=page.LK_CODE_FORM_KEY,
        entity_code="LOOKUP_CODE",
    )
    modal_all_dump = _dump(modal_all_fields)
    for fc in ("SLA_HOURS", "SLA_TEAM", "INTERNAL_GUIDE"):
        assert fc in modal_all_dump


def test_mail_template_studio_dff_tab_save_draft_and_ext_only_button(
    dff_tab_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ui.pages.mail_template_studio as page
    from app.dynamic_form.callbacks import _handle_dynamic_form_save
    from app.dynamic_form.ids import df_saved_signal_id
    from app.dynamic_form.models import FieldMeta
    from app.services.mail_template_studio import (
        create_mail_template,
        get_mail_template_detail,
        list_mail_templates,
    )

    admin = dff_tab_env["admin"]
    owner = dff_tab_env["owner"]
    engine = dff_tab_env["engine"]
    monkeypatch.setattr(page, "get_current_ctx", lambda: admin)
    monkeypatch.setattr("app.dynamic_form.callbacks.get_current_ctx", lambda: owner)

    t1 = create_mail_template(admin, "TMPL_DFF_01", "Mẫu email đối soát ngày", "BATCH_RUN_COMPLETED").data
    t2 = create_mail_template(admin, "TMPL_DFF_02", "Mẫu email kết xuất", "GENERAL_EXPORT").data
    assert t1 is not None and t2 is not None
    t1_id = int(t1["template"]["id"])
    t2_id = int(t2["template"]["id"])

    # 1. Chế độ chưa publish EXT: Admin thấy link /form-designer?entity=MAIL_TEMPLATE, Owner không thấy
    fallback_admin = page.layout()
    fallback_admin_dump = _dump(fallback_admin)
    assert "/form-designer?entity=MAIL_TEMPLATE" in fallback_admin_dump
    assert "Thông tin mở rộng" not in fallback_admin_dump

    monkeypatch.setattr(page, "get_current_ctx", lambda: owner)
    fallback_owner_dump = _dump(page.layout())
    assert "/form-designer?entity=MAIL_TEMPLATE" not in fallback_owner_dump

    # 2. Publish trường EXT cho MAIL_TEMPLATE
    _publish_ext_fields(
        "MAIL_TEMPLATE",
        [
            FieldMeta(
                entity_code="MAIL_TEMPLATE",
                field_code="APPROVER_UNIT",
                label="Đơn vị phê duyệt mẫu",
                data_type="TEXT",
                storage="EXT",
                required=True,
            ),
            FieldMeta(
                entity_code="MAIL_TEMPLATE",
                field_code="IS_HIGH_PRIORITY",
                label="Ưu tiên cao",
                data_type="BOOL",
                storage="EXT",
            ),
        ],
    )

    monkeypatch.setattr(page, "get_current_ctx", lambda: admin)
    pub_tree = page.layout()
    pub_dump = _dump(pub_tree)
    assert "Thông tin mở rộng" in pub_dump
    assert "APPROVER_UNIT" in pub_dump
    assert "/form-designer?entity=MAIL_TEMPLATE" in pub_dump

    # 3. Lưu qua nút "Lưu nháp" (handle_save_draft): thiếu APPROVER_UNIT -> báo lỗi field + chuyển tab "ext"
    state_t1 = {
        "template_id": t1_id,
        "version_id": t1["current_version"]["id"],
        "version_no": 1,
        "status": "DRAFT",
        "menu_code": "batch_run",
        "subject": "[ReconHub] Kết quả chạy bộ",
        "preheader": "Tóm tắt phiên chạy",
        "design_json": t1["current_version"]["design_json"],
    }
    err_ids = [
        {"type": "df-error", "form": page.MAIL_TPL_FORM_KEY, "field": "APPROVER_UNIT"},
        {"type": "df-error", "form": page.MAIL_TPL_FORM_KEY, "field": "IS_HIGH_PRIORITY"},
    ]
    notif_err, _, _, st_err, f_errs, tab_err, sig_err = page.handle_save_draft(
        1,
        state_t1,
        "batch_run",
        df_input_values=[""],
        df_input_ids=[{"type": "df-input", "form": page.MAIL_TPL_FORM_KEY, "field": "APPROVER_UNIT"}],
        df_bool_values=[True],
        df_bool_ids=[{"type": "df-bool", "form": page.MAIL_TPL_FORM_KEY, "field": "IS_HIGH_PRIORITY"}],
        df_error_ids=err_ids,
    )
    assert notif_err is not None
    assert st_err is dash.no_update
    assert f_errs[0] != ""
    assert tab_err == "ext"
    assert sig_err is dash.no_update

    # 4. Lưu nháp hợp lệ -> lưu cả version nháp + EXT_ATTRS trên RECON_MAIL_TEMPLATE
    notif_ok, badge_txt, _, st_ok, f_errs_ok, tab_ok, sig_ok = page.handle_save_draft(
        2,
        state_t1,
        "batch_run",
        df_input_values=["BAN_TCKT"],
        df_input_ids=[{"type": "df-input", "form": page.MAIL_TPL_FORM_KEY, "field": "APPROVER_UNIT"}],
        df_bool_values=[True],
        df_bool_ids=[{"type": "df-bool", "form": page.MAIL_TPL_FORM_KEY, "field": "IS_HIGH_PRIORITY"}],
        df_error_ids=err_ids,
    )
    assert notif_ok is not None
    assert "v1" in badge_txt
    assert st_ok["dirty"] is False
    assert f_errs_ok == ["", ""]
    assert tab_ok is dash.no_update
    assert isinstance(sig_ok, dict) and sig_ok["source"] == "draft"

    det_t1 = get_mail_template_detail(admin, t1_id)
    assert det_t1.ok and det_t1.data
    assert det_t1.data["template"]["ext_attrs"] == {
        "APPROVER_UNIT": "BAN_TCKT",
        "IS_HIGH_PRIORITY": True,
    }

    # 5a. RBAC: user không có quyền menu mail_template_studio bị chặn khi lưu DFF
    meta_t2 = {
        "entity_code": "MAIL_TEMPLATE",
        "form_key": page.MAIL_TPL_FORM_KEY,
        "mode": "edit",
        "record_id": t2_id,
        "ext_only": True,
    }
    _, alert_denied, sig_denied = _handle_dynamic_form_save(
        1,
        ["KHOI_CNTT"],
        [{"type": "df-input", "form": page.MAIL_TPL_FORM_KEY, "field": "APPROVER_UNIT"}],
        [False],
        [{"type": "df-bool", "form": page.MAIL_TPL_FORM_KEY, "field": "IS_HIGH_PRIORITY"}],
        err_ids,
        meta_t2,
    )
    assert alert_denied is not None
    assert sig_denied is dash.no_update

    # 5b. Lưu trực tiếp từ nút "Lưu thông tin mở rộng" trên Tab (với quyền hợp lệ)
    monkeypatch.setattr("app.dynamic_form.callbacks.get_current_ctx", lambda: admin)
    errs_tab, alert_tab, sig_tab = _handle_dynamic_form_save(
        2,
        ["KHOI_CNTT"],
        [{"type": "df-input", "form": page.MAIL_TPL_FORM_KEY, "field": "APPROVER_UNIT"}],
        [False],
        [{"type": "df-bool", "form": page.MAIL_TPL_FORM_KEY, "field": "IS_HIGH_PRIORITY"}],
        err_ids,
        meta_t2,
    )
    assert errs_tab == ["", ""]
    assert alert_tab is None
    assert isinstance(sig_tab, dict) and sig_tab["ext_only"] is True

    all_tpls = list_mail_templates(admin)
    assert all_tpls.ok and all_tpls.data
    by_id = {t["id"]: t for t in all_tpls.data}
    assert by_id[t2_id]["ext_attrs"] == {
        "APPROVER_UNIT": "KHOI_CNTT",
        "IS_HIGH_PRIORITY": False,
    }

    with engine.connect() as conn:
        raw_t2 = conn.execute(
            select(recon_mail_template.c.EXT_ATTRS).where(recon_mail_template.c.ID == t2_id)
        ).scalar_one()
        assert json.loads(raw_t2)["APPROVER_UNIT"] == "KHOI_CNTT"

    # Đồng bộ tab khi đổi template hoặc nhận df-saved-signal
    monkeypatch.setattr(
        dash,
        "ctx",
        SimpleNamespace(triggered_id=df_saved_signal_id(page.MAIL_TPL_FORM_KEY)),
    )
    tabs_sync, style_sync, panel_sync, next_tab_sync, toast_sync = page.cb_sync_mail_dff_tab(
        str(t2_id),
        sig_tab,
        "ext",
    )
    assert len(tabs_sync) == 2
    assert style_sync == {}
    assert "KHOI_CNTT" in _dump(panel_sync)
    assert next_tab_sync is dash.no_update
    assert isinstance(toast_sync, list) and len(toast_sync) == 1


def test_report_lovs_designer_button_uses_entity_lov_deeplink_and_static_id_guards(
    dff_tab_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ui.pages.lookups as lookups_page
    import app.ui.pages.mail_template_studio as mail_page
    import app.ui.pages.report_lovs as lov_page
    from app.dynamic_form.models import FieldMeta
    from app.ui.app import create_app

    admin = dff_tab_env["admin"]
    owner = dff_tab_env["owner"]

    # 1. /report-lovs ở chế độ chưa publish EXT: nút Thiết kế mở rộng trỏ đúng ?entity=LOV cho Admin
    fb_admin_dump = _dump(lov_page.render_lov_detail_panel(admin, None, mode="create"))
    assert "/form-designer?entity=LOV" in fb_admin_dump
    fb_owner_dump = _dump(lov_page.render_lov_detail_panel(owner, None, mode="create"))
    assert "/form-designer?entity=LOV" not in fb_owner_dump

    # 2. /report-lovs sau khi publish EXT: nút Thiết kế form trong tab ext cũng trỏ ?entity=LOV
    _publish_ext_fields(
        "LOV",
        [
            FieldMeta(
                entity_code="LOV",
                field_code="LOV_SCOPE_TAG",
                label="Nhãn phạm vi",
                data_type="TEXT",
                storage="EXT",
            )
        ],
    )
    pub_admin_dump = _dump(lov_page.render_lov_detail_panel(admin, None, mode="create"))
    assert "/form-designer?entity=LOV" in pub_admin_dump
    pub_owner_dump = _dump(lov_page.render_lov_detail_panel(owner, None, mode="create"))
    assert "/form-designer" not in pub_owner_dump

    # 3. Regression guard CAND-UI-004 (không có ID hậu tố -body trong dmc.Modal) & CAND-UI-005 (mọi static ID hiện diện 1 lần)
    monkeypatch.setattr(lookups_page, "get_current_ctx", lambda: admin)
    monkeypatch.setattr(mail_page, "get_current_ctx", lambda: admin)
    monkeypatch.setattr(lov_page, "get_current_ctx", lambda: admin)

    lk_tree = lookups_page.layout()
    ms_tree = mail_page.layout()
    lv_tree = lov_page.layout()

    # Regression Fix #8: lookups-code-pagination hiện diện đúng 1 lần ở mọi trạng thái của render_code_table
    from app.schemas.errors import ErrorCode, ServiceResult

    for state_name, tbl_tree in (
        ("no_type", lookups_page.render_code_table(admin, lookup_type=None)),
        ("empty_filter", lookups_page.render_code_table(admin, lookup_type="ISSUE_STATUS", search_query="__NO_MATCH__")),
        ("populated", lookups_page.render_code_table(admin, lookup_type="ISSUE_STATUS")),
    ):
        p_cnt = Counter(_collect_static_ids(tbl_tree))["lookups-code-pagination"]
        assert p_cnt == 1, f"[{state_name}] lookups-code-pagination count = {p_cnt}"

    monkeypatch.setattr(
        lookups_page,
        "list_lookup_codes",
        lambda ctx, lookup_type: ServiceResult.fail(ErrorCode.INTERNAL_ERROR, "Lỗi DB"),
    )
    err_tbl = lookups_page.render_code_table(admin, lookup_type="ISSUE_STATUS")
    assert Counter(_collect_static_ids(err_tbl))["lookups-code-pagination"] == 1

    for tree in (lk_tree, ms_tree, lv_tree):
        for comp in _walk(tree):
            if type(comp).__name__ == "Modal":
                for inner in _walk(comp):
                    if inner is comp:
                        continue
                    inner_id = getattr(inner, "id", None)
                    if isinstance(inner_id, str):
                        assert not inner_id.endswith("-body"), f"CAND-UI-004 violation: {inner_id}"

    dash_app = create_app()
    for prefix, tree in (("lookups-", lk_tree), ("mail-studio-", ms_tree)):
        static_cb_ids: set[str] = set()
        for cb_spec in dash_app.callback_map.values():
            for key in ("inputs", "state"):
                for item in cb_spec.get(key, []):
                    cid = item.get("id")
                    if isinstance(cid, str) and cid.startswith(prefix):
                        static_cb_ids.add(cid)
        counts = Counter(_collect_static_ids(tree))
        for cid in static_cb_ids:
            assert counts[cid] == 1, f"Static callback ID '{cid}' appeared {counts[cid]} times"
