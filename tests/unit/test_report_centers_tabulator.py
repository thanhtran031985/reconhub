"""Tests-first task 110: wiring Tabulator cho 2 trang Center.

Kiểm tra tĩnh: toolbar Saved Views (prefix rm/rs), container + Store +
trigger Store + hidden filter inputs + menu Xuất + modals lưu/xóa view,
file JS Tabulator từng trang, và handle_grid_action nhận trigger Store
{action, id, ts} thay cho AG Grid cellRendererData.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]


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


def test_saved_view_toolbar_prefixes() -> None:
    from app.ui.components.saved_view_toolbar import saved_view_toolbar

    rm_dump = _dump(saved_view_toolbar("rm"))
    for frag in (
        "rm-view-select",
        "rm-btn-save-view",
        "rm-btn-save-as-view",
        "rm-btn-set-default",
        "rm-btn-reset-default",
        "rm-btn-delete-view",
        "rm-grid-notification",
    ):
        assert frag in rm_dump, frag

    rs_dump = _dump(saved_view_toolbar("rs"))
    for frag in ("rs-view-select", "rs-btn-save-view", "rs-grid-notification"):
        assert frag in rs_dump, frag


def test_report_models_tabulator_js() -> None:
    js = (REPO / "app/ui/assets/report_models_tabulator.js").read_text(encoding="utf-8")
    for frag in (
        "window.reportModelsTabulator",
        "reconhub_report_models_views",
        "rm-row-action-trigger",
        "rm-view-select",
        "rm-grid-notification",
        "rm-filter-search",
        "rm-filter-status",
        "triggerRowAction",
        "openFloatingMenu",
        "saveCurrentView",
        "applyView",
        "View cá nhân",
    ):
        assert frag in js, frag
    assert "Template cá nhân" not in js


def test_report_studio_tabulator_js() -> None:
    js = (REPO / "app/ui/assets/report_studio_tabulator.js").read_text(encoding="utf-8")
    for frag in (
        "window.reportStudioTabulator",
        "reconhub_report_studio_views",
        "rs-row-action-trigger",
        "rs-view-select",
        "rs-grid-notification",
        "rs-filter-search",
        "rs-filter-status",
        "rs-filter-model",
        "triggerRowAction",
        "openFloatingMenu",
        "View cá nhân",
    ):
        assert frag in js, frag
    assert "Template cá nhân" not in js


def test_models_layout_has_tabulator_wiring(rm_center_env, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ui.pages.report_models as page

    monkeypatch.setattr(page, "get_current_ctx", lambda: _owner_ctx())
    dump = _dump(page.layout())
    for frag in (
        "rm-tabulator-table",
        "rm-tabulator-ready-data",
        "rm-tabulator-dummy-output",
        "rm-row-action-trigger",
        "rm-filter-search",
        "rm-filter-status",
        "rm-view-select",
        "rm-export-excel-btn",
        "rm-export-word-btn",
        "rm-export-pdf-btn",
        "rm-export-email-btn",
        "rm-list-download",
        "rm-save-view-modal",
        "rm-delete-view-modal",
        "rm-email-modal",
        "rm-center-refresh-btn",
    ):
        assert frag in dump, frag
    # Command bar cũ (tìm kiếm chung + Select) đã bỏ
    assert "rm-center-search" not in dump
    assert "rm-center-status-filter" not in dump


def test_studio_layout_has_tabulator_wiring(rs_center_env, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    import app.ui.pages.report_studio_center as page

    monkeypatch.setattr(page, "get_current_ctx", lambda: _owner_ctx())
    # DB trống -> layout render trạng thái trống; giả lập 1 báo cáo để lưới Tabulator xuất hiện.
    monkeypatch.setattr(
        page,
        "list_studio_reports",
        lambda ctx: SimpleNamespace(
            ok=True,
            data=[
                {
                    "id": 7,
                    "code": "RPT_SALES",
                    "name": "Báo cáo doanh thu",
                    "category_code": "",
                    "model_code": "M_SALES",
                    "model_version_id": 3,
                    "version_no": 1,
                    "visual_count": 2,
                    "version_status": "DRAFT",
                    "is_active": True,
                }
            ],
        ),
    )
    dump = _dump(page.layout())
    for frag in (
        "rs-tabulator-table",
        "rs-tabulator-ready-data",
        "rs-tabulator-dummy-output",
        "rs-row-action-trigger",
        "rs-filter-search",
        "rs-filter-status",
        "rs-filter-model",
        "rs-view-select",
        "rs-export-excel-btn",
        "rs-export-word-btn",
        "rs-export-pdf-btn",
        "rs-export-email-btn",
        "rs-list-download",
        "rs-save-view-modal",
        "rs-delete-view-modal",
        "rs-email-modal",
        "rs-center-refresh-btn",
    ):
        assert frag in dump, frag
    assert "rs-center-search" not in dump
    assert "rs-center-status-filter" not in dump
    assert "rs-center-model-filter" not in dump


# Fixture gọn cho Studio Center: chỉ cần DB có menu + quyền, danh sách rỗng.
@pytest.fixture()
def rs_center_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from datetime import datetime, timezone

    from sqlalchemy import create_engine, text

    from app.db.metadata import metadata
    from tests.conftest import seed_perm_basics

    db_path = tmp_path / "rs_tab.db"
    engine = create_engine(f"sqlite:///{db_path.as_posix()}", echo=False)
    metadata.create_all(engine)
    for mod in (
        "app.services.menu_sync",
        "app.services.perm",
        "app.services.semantic_model",
        "app.services.semantic_model_validate",
        "app.services.report_studio",
        "app.services.report_template",
    ):
        monkeypatch.setattr(f"{mod}.get_recon_engine", lambda: engine)

    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache

    sync_from_code(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        for uid, uname in [(1, "admin"), (2, "owner"), (3, "viewer")]:
            conn.execute(
                text(
                    "INSERT INTO RECON_USER (ID, USERNAME, FULL_NAME, PASSWORD_HASH, "
                    "IS_ACTIVE, MUST_CHANGE_PW, FAILED_COUNT, SESSION_VERSION, "
                    "CREATED_BY, CREATED_AT, UPDATED_AT, ROW_VERSION) "
                    "VALUES (:id, :u, :u, 'hash', 'Y', 'N', 0, 1, 'SEED', :now, :now, 1)"
                ),
                {"id": uid, "u": uname, "now": now},
            )

    seed_perm_basics(engine, {1: ["ADMIN"], 2: ["TEMPLATE_OWNER"], 3: ["VIEWER"]})
    clear_perm_cache()
    try:
        yield engine
    finally:
        clear_perm_cache()
        engine.dispose()


def _owner_ctx():
    from app.core.context import Ctx, Role

    return Ctx(user_id=2, username="owner", full_name="Owner", roles=[Role.TEMPLATE_OWNER])


# Fixture gọn cho Model Center (mượn mẫu test_page_report_models).
@pytest.fixture()
def rm_center_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from datetime import datetime, timezone

    from sqlalchemy import create_engine, text

    from app.db.metadata import metadata, recon_data_source
    from tests.conftest import seed_perm_basics

    db_path = tmp_path / "rm_tab.db"
    engine = create_engine(f"sqlite:///{db_path.as_posix()}", echo=False)
    metadata.create_all(engine)
    for mod in (
        "app.services.menu_sync",
        "app.services.perm",
        "app.services.data_source",
        "app.services.semantic_model",
        "app.services.semantic_model_validate",
    ):
        monkeypatch.setattr(f"{mod}.get_recon_engine", lambda: engine)

    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache
    from app.services.semantic_model import create_model

    sync_from_code(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        for uid, uname in [(1, "admin"), (2, "owner"), (3, "viewer")]:
            conn.execute(
                text(
                    "INSERT INTO RECON_USER (ID, USERNAME, FULL_NAME, PASSWORD_HASH, "
                    "IS_ACTIVE, MUST_CHANGE_PW, FAILED_COUNT, SESSION_VERSION, "
                    "CREATED_BY, CREATED_AT, UPDATED_AT, ROW_VERSION) "
                    "VALUES (:id, :u, :u, 'hash', 'Y', 'N', 0, 1, 'SEED', :now, :now, 1)"
                ),
                {"id": uid, "u": uname, "now": now},
            )
        ds_res = conn.execute(
            recon_data_source.insert().values(
                NAME="ORACLE_FIN_DEV",
                ENV="DEV",
                PURPOSE="SOURCE",
                DB_TYPE="SQLITE",
                FILE_PATH=str(db_path),
                DEFAULT_SCHEMA="main",
                CALL_TIMEOUT_S=60,
                MAX_ROWS=10000,
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        ds_id = int(ds_res.inserted_primary_key[0])

    seed_perm_basics(engine, {1: ["ADMIN"], 2: ["TEMPLATE_OWNER"], 3: ["VIEWER"]})
    clear_perm_cache()
    m1 = create_model(
        _owner_ctx(),
        {"code": "FIN_SALES", "name": "Mô hình doanh thu", "data_source_id": ds_id},
    )
    assert m1.ok, m1.message
    try:
        yield engine, ds_id, {"FIN_SALES": m1.data}
    finally:
        clear_perm_cache()
        engine.dispose()


def test_models_grid_action_from_trigger_store(rm_center_env, monkeypatch: pytest.MonkeyPatch) -> None:
    from dash.exceptions import PreventUpdate

    import app.ui.pages.report_models as page
    from app.services.semantic_model import list_models

    _, _, models_map = rm_center_env
    fin_id = int(models_map["FIN_SALES"]["id"])
    models = list_models(_owner_ctx(), include_archived=True).data or []
    monkeypatch.setattr(page, "get_current_ctx", lambda: _owner_ctx())

    with pytest.raises(PreventUpdate):
        page.handle_grid_action(None, models)
    with pytest.raises(PreventUpdate):
        page.handle_grid_action({}, models)
    with pytest.raises(PreventUpdate):
        page.handle_grid_action({"action": "bogus", "id": fin_id}, models)

    res = page.handle_grid_action({"action": "open", "id": fin_id, "ts": 123}, models)
    assert res[0] == f"/report-models/{fin_id}"

    res_clone = page.handle_grid_action({"action": "clone", "id": fin_id, "ts": 123}, models)
    assert res_clone[2] is True  # clone modal mở
    assert "FIN_SALES_COPY" in str(res_clone[5])


def test_models_refresh_or_retry_mount_guard(rm_center_env, monkeypatch: pytest.MonkeyPatch) -> None:
    import dash
    from dash.exceptions import PreventUpdate

    import app.ui.pages.report_models as page
    from app.services.semantic_model import list_models

    models = list_models(_owner_ctx(), include_archived=True).data or []
    monkeypatch.setattr(page, "get_current_ctx", lambda: _owner_ctx())

    class _FakeCtx:
        def __init__(self, triggered_id):
            self.triggered_id = triggered_id

    # Nút Thử lại mount (n_clicks=None) -> PreventUpdate
    monkeypatch.setattr(dash, "callback_context", _FakeCtx({"type": "rm-center-retry-btn", "k": "full"}))
    with pytest.raises(PreventUpdate):
        page.handle_center_refresh_or_retry(None, [None], models)

    # Bấm Làm mới -> nạp lại danh sách, body chứa FIN_SALES
    monkeypatch.setattr(dash, "callback_context", _FakeCtx("rm-center-refresh-btn"))
    store_data, body = page.handle_center_refresh_or_retry(1, None, models)
    assert store_data is not None and len(store_data) >= 1
    assert "FIN_SALES" in _dump(body)

    # Bấm Thử lại (n_clicks=1) -> nạp lại
    monkeypatch.setattr(dash, "callback_context", _FakeCtx({"type": "rm-center-retry-btn", "k": "banner"}))
    store_data2, body2 = page.handle_center_refresh_or_retry(None, [1], models)
    assert store_data2 is not None and "FIN_SALES" in _dump(body2)


def _fake_rs_reports() -> list[dict[str, Any]]:
    return [
        {
            "id": 7,
            "code": "RPT_SALES",
            "name": "Báo cáo doanh thu",
            "model_code": "M_SALES",
            "version_id": 3,
            "version_status": "DRAFT",
        }
    ]


def test_studio_grid_action_from_trigger_store(rs_center_env, monkeypatch: pytest.MonkeyPatch) -> None:
    from dash.exceptions import PreventUpdate

    import app.ui.pages.report_studio_center as page

    reports = _fake_rs_reports()
    monkeypatch.setattr(page, "get_current_ctx", lambda: _owner_ctx())

    with pytest.raises(PreventUpdate):
        page.handle_grid_action(None, reports)
    with pytest.raises(PreventUpdate):
        page.handle_grid_action({}, reports)
    with pytest.raises(PreventUpdate):
        page.handle_grid_action({"action": "bogus", "id": 7}, reports)

    res = page.handle_grid_action({"action": "design", "id": 7, "ts": 123}, reports)
    assert res[0] == "/report-studio/7"
    assert res[1] == 7

    res_view = page.handle_grid_action({"action": "view", "id": 7, "ts": 123}, reports)
    assert res_view[0] == "/reports/7"

    res_clone = page.handle_grid_action({"action": "clone", "id": 7, "ts": 123}, reports)
    assert res_clone[3] is True  # clone modal mở
    assert "RPT_SALES_COPY" in str(res_clone[6])

    res_archive = page.handle_grid_action({"action": "archive", "id": 7, "ts": 123}, reports)
    assert res_archive[10] is True  # archive modal mở
    assert "RPT_SALES" in str(res_archive[11])

    # Publish khi version chưa DRY_RUN_OK -> cảnh báo, không mở modal
    res_pub = page.handle_grid_action({"action": "publish", "id": 7, "ts": 123}, reports)
    assert res_pub[12] is True
    assert "DRY_RUN_OK" in str(res_pub[13])


def test_studio_refresh_or_retry_mount_guard(rs_center_env, monkeypatch: pytest.MonkeyPatch) -> None:
    import dash
    from dash.exceptions import PreventUpdate

    import app.ui.pages.report_studio_center as page

    monkeypatch.setattr(page, "get_current_ctx", lambda: _owner_ctx())

    class _FakeCtx:
        def __init__(self, triggered_id):
            self.triggered_id = triggered_id

    # Nút Thử lại mount (n_clicks=None) -> PreventUpdate
    monkeypatch.setattr(dash, "callback_context", _FakeCtx({"type": "rs-center-retry-btn", "k": "full"}))
    with pytest.raises(PreventUpdate):
        page.handle_center_refresh_or_retry(None, [None], [])

    # Bấm Làm mới trên DB trống -> danh sách rỗng, body trạng thái trống
    monkeypatch.setattr(dash, "callback_context", _FakeCtx("rs-center-refresh-btn"))
    store_data, body = page.handle_center_refresh_or_retry(1, None, [])
    assert store_data == []
    assert "Chưa có báo cáo Studio" in _dump(body)

    # Bấm Thử lại (n_clicks=1) -> nạp lại
    monkeypatch.setattr(dash, "callback_context", _FakeCtx({"type": "rs-center-retry-btn", "k": "banner"}))
    store_data2, body2 = page.handle_center_refresh_or_retry(None, [1], [])
    assert store_data2 == []
    assert "Chưa có báo cáo Studio" in _dump(body2)
