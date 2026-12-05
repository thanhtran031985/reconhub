"""Unit tests cho cấu hình Tham số, LOV & Layout 12 cột trong Report Studio — Bước 4 Task 111."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine

from app.core.context import Ctx, Role
from app.core.crypto import encrypt_secret
from app.db.metadata import metadata, recon_data_source, recon_user


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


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


def _sample_detail() -> dict[str, Any]:
    return {
        "report": {"id": 16, "code": "RPT_16", "name": "Báo cáo mẫu 16"},
        "version": {"id": 100, "version_no": 1, "status": "DRAFT", "row_version": 1},
        "model": {
            "model": {"id": 1, "code": "M_SALES", "data_source_id": 1},
            "tables": [
                {
                    "id": 10,
                    "alias": "F",
                    "source_object": "FACT_SALES",
                    "fields": [
                        {
                            "id": 101,
                            "field_code": "BRANCH_CODE",
                            "source_column": "BRANCH_CODE",
                            "display_name": "Chi nhánh",
                            "data_type": "STRING",
                            "field_role": "DIMENSION",
                            "is_visible": True,
                        },
                        {
                            "id": 102,
                            "field_code": "TXN_DATE",
                            "source_column": "TXN_DATE",
                            "display_name": "Ngày giao dịch",
                            "data_type": "DATE",
                            "field_role": "DIMENSION",
                            "is_visible": True,
                        },
                    ],
                }
            ],
            "measures": [],
        },
        "visuals": [],
        "params": [
            {
                "id": 1,
                "code": "P_BRANCH",
                "label": "Chi nhánh",
                "data_type": "STRING",
                "control_type": "TEXT",
                "required": False,
                "default_type": "NONE",
                "default_value": None,
                "display_row": 1,
                "display_order": 10,
                "grid_span": 8,
                "filter_column": "BRANCH_CODE",
                "filter_operator": "IN",
                "is_visible": True,
                "lov": None,
            },
            {
                "id": 2,
                "code": "P_DATE",
                "label": "Ngày GD",
                "data_type": "DATE",
                "control_type": "DATE",
                "required": True,
                "default_type": "TODAY",
                "default_value": None,
                "display_row": 1,
                "display_order": 20,
                "grid_span": 8,
                "filter_column": "TXN_DATE",
                "filter_operator": "=",
                "is_visible": True,
                "lov": None,
            },
        ],
    }


def test_studio_params_section_has_open_modal_button_and_lov_badges() -> None:
    import app.ui.pages.report_studio as studio

    detail = _sample_detail()
    detail["params"][0]["lov"] = {
        "lov_type": "SHARED",
        "shared_lov_id": 5,
        "shared_lov": {"code": "LOV_CN", "name": "Chi nhánh"},
    }
    panel_dump = _dump(studio.render_settings_panel(detail, None, is_editable=True, active_tab="report"))
    assert "rs-param-open-modal-btn" in panel_dump
    assert "rs-param-add-btn" in panel_dump
    assert "LOV_CN" in panel_dump
    assert "kiểu Oracle APEX" not in panel_dump


def test_studio_params_modal_canvas_and_auto_layout() -> None:
    import app.ui.pages.report_studio as studio

    detail = _sample_detail()
    # Hàng 1 tổng 8 + 8 = 16 > 12 -> cảnh báo vượt cột
    modal_dump = _dump(
        studio.render_studio_params_modal_body(
            detail,
            detail["params"],
            editing_code="P_BRANCH",
            ctx=None,
            is_editable=True,
        )
    )
    assert "Vượt" in modal_dump
    for box_id in (
        "rs-pm-lov-none-box",
        "rs-pm-lov-shared-box",
        "rs-pm-lov-static-box",
        "rs-pm-lov-sql-box",
        "rs-pm-lov-lookup-box",
    ):
        assert box_id in modal_dump

    fixed = studio.auto_layout_studio_params(detail["params"])
    assert fixed[0]["display_row"] == 1
    assert fixed[1]["display_row"] == 2


def test_apply_lov_to_studio_param_auto_switches_control_type() -> None:
    import app.ui.pages.report_studio as studio

    params = _sample_detail()["params"]
    updated, err = studio.apply_lov_to_studio_param(
        params,
        target_code="P_BRANCH",
        lov_type="SHARED",
        shared_lov_id=9,
        ds_id=None,
        sql_text=None,
        lookup_type=None,
        static_text=None,
        cache_seconds=300,
        max_rows=5000,
    )
    assert err is None
    # P_BRANCH đang có filter_operator == 'IN' -> tự chuyển sang MULTI_SELECT
    assert updated[0]["control_type"] == "MULTI_SELECT"
    assert updated[0]["lov"]["lov_type"] == "SHARED"
    assert updated[0]["lov"]["shared_lov_id"] == 9

    # Gỡ về NONE -> MULTI_SELECT tự hạ về TEXT
    reset_params, err2 = studio.apply_lov_to_studio_param(
        updated,
        target_code="P_BRANCH",
        lov_type="NONE",
        shared_lov_id=None,
        ds_id=None,
        sql_text=None,
        lookup_type=None,
        static_text=None,
        cache_seconds=300,
        max_rows=5000,
    )
    assert err2 is None
    assert reset_params[0]["control_type"] == "TEXT"


def test_preview_filter_bar_resolves_shared_lov_options_and_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.ui.pages.report_studio as studio
    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache
    from app.services.shared_lov import create_shared_lov
    from tests.conftest import seed_perm_basics

    db_file = tmp_path / "studio_prev_lov.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-studio-prev-123456")
    from app.core.config import get_settings

    get_settings.cache_clear()
    engine = create_engine(db_url)
    metadata.create_all(engine)

    import app.services.report_param  # noqa: F401
    import app.services.shared_lov  # noqa: F401

    for mod_path in (
        "app.db.engine",
        "app.services.perm",
        "app.services.menu_sync",
        "app.services.report_param",
    ):
        monkeypatch.setattr(f"{mod_path}.get_recon_engine", lambda: engine)

    sync_from_code(engine)
    now = _now()
    with engine.begin() as conn:
        conn.execute(
            recon_user.insert().values(
                ID=2,
                USERNAME="owner",
                FULL_NAME="Owner",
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
        conn.execute(
            recon_data_source.insert().values(
                NAME="DS1",
                ENV="DEV",
                PURPOSE="SOURCE",
                DB_TYPE="SQLITE",
                FILE_PATH=str(db_file),
                USERNAME="ro",
                PASSWORD_ENC=encrypt_secret("s"),
                CALL_TIMEOUT_S=30,
                MAX_ROWS=1000,
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY="owner",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
    seed_perm_basics(engine, {2: ["TEMPLATE_OWNER"]})
    clear_perm_cache()
    owner = Ctx(user_id=2, username="owner", full_name="Owner", roles=[Role.TEMPLATE_OWNER])
    monkeypatch.setattr(studio, "get_current_ctx", lambda: owner)

    r_lov = create_shared_lov(
        owner,
        {
            "code": "LOV_CN",
            "name": "Chi nhánh",
            "lov_type": "STATIC",
            "static_json": [
                {"value": "HN", "label": "Chi nhánh Hà Nội"},
                {"value": "HCM", "label": "Chi nhánh HCM"},
            ],
        },
    )
    assert r_lov.ok
    sid = int(r_lov.data["id"])

    detail = _sample_detail()
    detail["params"][0]["control_type"] = "MULTI_SELECT"
    detail["params"][0]["default_type"] = "FIRST_LOV"
    detail["params"][0]["lov"] = {"lov_type": "SHARED", "shared_lov_id": sid}
    detail["params"][0]["grid_span"] = 6
    detail["params"][1]["grid_span"] = 6

    bar_dump = _dump(studio.render_preview_filter_bar(detail))
    assert "Chi nhánh Hà Nội" in bar_dump
    assert "Chi nhánh HCM" in bar_dump
    engine.dispose()


def test_report_admin_step3_shared_lov_support() -> None:
    import app.ui.pages.report_admin as admin_page

    values = [o["value"] for o in admin_page.LOV_TYPE_OPTIONS]
    assert "SHARED" in values

    payload = admin_page._lov_payload(
        "SHARED",
        None,
        None,
        None,
        data_source_id=None,
        lov_shared_id="7",
    )
    assert payload["lov_type"] == "SHARED"
    assert payload["shared_lov_id"] == 7

    fields_dump = _dump(
        admin_page._render_lov_fields(
            "SHARED",
            {"lov_type": "SHARED", "shared_lov_id": 7},
            [],
            [{"label": "LOV_CN — Chi nhánh (STATIC)", "value": "7"}],
        )
    )
    assert "admin-p-lov-shared-box" in fields_dump
    assert "admin-p-lov-shared" in fields_dump
    assert "/report-lovs" in fields_dump

    styles = admin_page.handle_p_lov_type_switch("SHARED")
    assert len(styles) == 5
    assert styles[4]["display"] == "block"
    assert styles[0]["display"] == "none"


def test_studio_params_modal_compact_layout_and_drag_reorder() -> None:
    import app.ui.components.studio_params_modal as modal_mod

    detail = _sample_detail()
    body_dump = _dump(
        modal_mod.render_studio_params_modal_body(
            detail,
            detail["params"],
            editing_code="P_BRANCH",
            ctx=None,
            is_editable=True,
        )
    )
    assert "rs-pmodal-layout" in body_dump
    assert "rs-pmodal-detail" in body_dump
    assert "rs-pmodal-table" in body_dump
    assert "rs-pmodal-drag-handle" in body_dump
    assert "rs-pmodal-card-controls" in body_dump
    assert "Cột (1-12)" not in body_dump
    assert "Tham chiếu động giống Oracle APEX" not in body_dump

    # Kéo thả trong cùng hàng: đưa P_BRANCH lên sau P_DATE
    reordered = modal_mod.reorder_studio_param_card(
        detail["params"],
        from_code="P_BRANCH",
        to_code="P_DATE",
    )
    assert [p["code"] for p in reordered] == ["P_DATE", "P_BRANCH"]
    assert [p["display_order"] for p in reordered] == [10, 20]

    # Kéo thả sang hàng khác (từ hàng 1 xuống hàng 2)
    moved_row = modal_mod.reorder_studio_param_card(
        reordered,
        from_code="P_BRANCH",
        to_row=2,
    )
    p_branch = next(p for p in moved_row if p["code"] == "P_BRANCH")
    p_date = next(p for p in moved_row if p["code"] == "P_DATE")
    assert p_branch["display_row"] == 2
    assert p_date["display_row"] == 1


def test_values_from_param_inputs_preserves_two_item_multiselect_for_in_operator() -> None:
    """MultiSelect chọn đúng 2 phần tử không bị đổi nhầm sang dict {from, to} của DATE_RANGE."""
    from app.services.report_studio import build_param_filters
    from app.ui.components.report_widgets import values_from_param_inputs

    detail = _sample_detail()
    vals = values_from_param_inputs(
        [["CATOS", "SMART_PORT"], "2026-08-01", "2026-08-13"],
        [
            {"type": "rs-preview-param", "index": "P_BRANCH"},
            {"type": "rs-preview-param", "index": "P_DATE__from"},
            {"type": "rs-preview-param", "index": "P_DATE__to"},
        ],
    )
    assert vals["P_BRANCH"] == ["CATOS", "SMART_PORT"]
    assert vals["P_DATE"] == {"from": "2026-08-01", "to": "2026-08-13"}

    filters = build_param_filters({"P_BRANCH": vals["P_BRANCH"]}, detail["params"], detail["model"])
    assert len(filters) == 1
    assert filters[0]["operator"] == "IN"
    assert filters[0]["value"] == ["CATOS", "SMART_PORT"]

    # Khi MultiSelect để trống ([]) thì bỏ qua filter -> trả tất cả
    empty_vals = values_from_param_inputs([[]], [{"type": "rs-preview-param", "index": "P_BRANCH"}])
    assert "P_BRANCH" not in empty_vals
    assert build_param_filters(empty_vals, detail["params"], detail["model"]) == []


def test_well_change_idx_zero_updates_axis_and_preview_card_has_sql_btn(monkeypatch: pytest.MonkeyPatch) -> None:
    """Chỉnh thuộc tính field đầu tiên (idx=0, Trục X) không bị rơi do `0 or -1`, và Preview card có nút SQL."""
    import types

    import dash

    import app.ui.pages.report_studio as studio

    detail = _sample_detail()
    detail["visuals"] = [
        {
            "code": "V_001",
            "title": "Biểu đồ cột",
            "visual_type": "BAR",
            "display_order": 10,
            "grid_span": 12,
            "height_size": "M",
            "config": {},
            "fields": [
                {
                    "well_role": "X",
                    "field_id": 102,
                    "measure_id": None,
                    "aggregation": "NONE",
                    "date_part": None,
                    "alias": None,
                    "label_override": None,
                    "format_mask": None,
                    "sort_direction": None,
                    "display_order": 10,
                },
                {
                    "well_role": "Y",
                    "field_id": 101,
                    "measure_id": None,
                    "aggregation": "COUNT",
                    "date_part": None,
                    "alias": None,
                    "label_override": None,
                    "format_mask": None,
                    "sort_direction": None,
                    "display_order": 20,
                },
            ],
        }
    ]

    # 1. Preview mode card phải có nút Xem SQL tự sinh
    preview_dump = _dump(studio.render_canvas_panel(detail, preview_mode=True, previews={"fetched": False, "results": {}}))
    assert "rs-visual-sql-btn" in preview_dump
    assert "V_001" in preview_dump

    # 2. Đổi date_part của field idx=0 (Trục X) sang MONTH
    fake_ctx_dp = types.SimpleNamespace(
        triggered_id={"type": "rs-well-datepart", "code": "V_001", "idx": 0},
        inputs_list=[
            [{"id": {"type": "rs-well-agg", "code": "V_001", "idx": 1}, "value": "COUNT"}],
            [{"id": {"type": "rs-well-sort", "code": "V_001", "idx": 0}, "value": ""}],
            [],
            [],
            [{"id": {"type": "rs-well-datepart", "code": "V_001", "idx": 0}, "value": "MONTH"}],
        ],
    )
    monkeypatch.setattr(dash, "callback_context", fake_ctx_dp)
    updated_detail, _canvas, _status, dirty, _settings = studio.handle_well_change(
        ["COUNT"], [""], [], [], ["MONTH"], detail, {"visual_code": "V_001"}
    )
    assert dirty is True
    assert updated_detail["visuals"][0]["fields"][0]["date_part"] == "MONTH"

    # 3. Đổi sort_direction của field idx=0 (Trục X) sang ASC
    fake_ctx_sort = types.SimpleNamespace(
        triggered_id={"type": "rs-well-sort", "code": "V_001", "idx": 0},
        inputs_list=[
            [],
            [{"id": {"type": "rs-well-sort", "code": "V_001", "idx": 0}, "value": "ASC"}],
            [],
            [],
            [],
        ],
    )
    monkeypatch.setattr(dash, "callback_context", fake_ctx_sort)
    updated_detail2, _c2, _s2, dirty2, _set2 = studio.handle_well_change(
        [], ["ASC"], [], [], [], updated_detail, {"visual_code": "V_001"}
    )
    assert dirty2 is True
    assert updated_detail2["visuals"][0]["fields"][0]["sort_direction"] == "ASC"


def test_preview_toggle_never_blocks_on_unreachable_sql_lov_and_uses_stale_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hồi quy /report-studio/16: bấm nút Xem trước phải mở ngay (0 kết nối tới DB nguồn Oracle),
    dùng lại cache LOV SQL đã lưu (kể cả hết hạn) để không treo 60–120s khi mất VPN."""
    from datetime import timedelta

    import app.ui.pages.report_studio as studio
    from app.db.metadata import recon_rpt_lov_cache
    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache
    from app.services.report_param import _lov_cache_key
    from app.services.shared_lov import create_shared_lov
    from tests.conftest import seed_perm_basics

    db_file = tmp_path / "studio_prev_sql_lov.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-studio-prev-sql-123456")
    from app.core.config import get_settings

    get_settings.cache_clear()
    engine = create_engine(db_url)
    metadata.create_all(engine)

    import app.services.report_param  # noqa: F401
    import app.services.shared_lov  # noqa: F401

    for mod_path in (
        "app.db.engine",
        "app.services.perm",
        "app.services.menu_sync",
        "app.services.report_param",
    ):
        monkeypatch.setattr(f"{mod_path}.get_recon_engine", lambda: engine)

    sync_from_code(engine)
    now = _now()
    with engine.begin() as conn:
        conn.execute(
            recon_user.insert().values(
                ID=2,
                USERNAME="owner",
                FULL_NAME="Owner",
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
        res_ds = conn.execute(
            recon_data_source.insert().values(
                NAME="ORA_VPN",
                ENV="DEV",
                PURPOSE="SOURCE",
                DB_TYPE="ORACLE",
                HOST="10.255.255.1",
                PORT=1521,
                SERVICE_NAME="ORCL",
                USERNAME="ro",
                PASSWORD_ENC=encrypt_secret("s"),
                CALL_TIMEOUT_S=30,
                MAX_ROWS=1000,
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY="owner",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        ds_id = int(res_ds.inserted_primary_key[0])

    seed_perm_basics(engine, {2: ["ADMIN", "TEMPLATE_OWNER"]})
    clear_perm_cache()
    owner = Ctx(user_id=2, username="owner", full_name="Owner", roles=[Role.ADMIN, Role.TEMPLATE_OWNER])
    monkeypatch.setattr(studio, "get_current_ctx", lambda: owner)

    sql_txt = "SELECT ORG_CODE AS VALUE, ORG_NAME AS LABEL FROM dataraw.dim_operating_unit"
    r_lov = create_shared_lov(
        owner,
        {
            "code": "LOV_OPERATING_UNIT",
            "name": "Danh sách Operating Unit",
            "lov_type": "SQL",
            "data_source_id": ds_id,
            "sql_text": sql_txt,
            "cache_seconds": 300,
        },
    )
    assert r_lov.ok, r_lov.message
    sid = int(r_lov.data["id"])

    # Ghi sẵn cache đã HẾT HẠN (mô phỏng đúng dữ liệu thật của /report-studio/16)
    ckey = _lov_cache_key(ds_id, sql_txt, {})
    with engine.begin() as conn:
        conn.execute(
            recon_rpt_lov_cache.insert().values(
                CACHE_KEY=ckey,
                PAYLOAD_JSON=[{"value": "BDP", "label": "Cảng BDP"}],
                ROW_COUNT=1,
                EXPIRES_AT=now - timedelta(hours=1),
                CREATED_AT=now - timedelta(hours=2),
            )
        )

    oracle_calls: list[int] = []

    def _forbid_oracle_conn(*_args, **_kwargs):
        oracle_calls.append(1)
        raise RuntimeError("Bấm Xem trước KHÔNG được mở kết nối DB nguồn đồng bộ")

    monkeypatch.setattr("app.services.report_source.open_source_connection", _forbid_oracle_conn)
    monkeypatch.setattr("app.services.source_conn.open_source_connection", _forbid_oracle_conn)

    detail = _sample_detail()
    detail["params"] = [
        {
            "id": 154,
            "code": "P_ORG_CODE",
            "label": "Org Code",
            "data_type": "STRING",
            "control_type": "SELECT",
            "required": False,
            "default_type": "FIRST_LOV",
            "default_value": None,
            "display_row": 1,
            "display_order": 10,
            "grid_span": 6,
            "filter_column": "ORG_CODE",
            "filter_operator": "=",
            "is_visible": True,
            "lov": {"lov_type": "SHARED", "shared_lov_id": sid},
        }
    ]

    new_preview, _canvas, _hdr, fbar, _pdata = studio.handle_preview_toggle(1, detail, False, None, False)
    assert oracle_calls == [], f"handle_preview_toggle đã gọi Oracle {len(oracle_calls)} lần"
    assert new_preview is True
    fbar_dump = _dump(fbar)
    assert "Org Code" in fbar_dump
    assert "Cảng BDP" in fbar_dump
    engine.dispose()
