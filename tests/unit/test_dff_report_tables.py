"""Unit tests cho tích hợp DFF Table Modal & Quick-View Columns trên /report-models và /report-studio (Task 117)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import dash_mantine_components as dmc
import pytest
from dash.exceptions import PreventUpdate
from sqlalchemy import create_engine, select

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_data_source,
    recon_rpt_model_ver,
    recon_rpt_shared_lov,
    recon_user,
)
from app.dynamic_form import repository as df_repo
from app.dynamic_form.designer_state import place_field
from app.dynamic_form.dff_service import save_record_ext_only
from app.dynamic_form.models import FieldMeta
from app.dynamic_form.seeds import ensure_all_dff_seeds
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache
from app.services.report_studio import create_studio_report, list_studio_reports
from app.services.semantic_model import create_model, list_models
from app.ui.components.dff_modal import forward_dff_row_action, open_dff_modal_view
from tests.conftest import seed_perm_basics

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


def _walk(node: Any) -> Any:
    yield node
    children = getattr(node, "children", None)
    if isinstance(children, (list, tuple)):
        for ch in children:
            yield from _walk(ch)
    elif children is not None:
        yield from _walk(children)


def _pk(res: Any) -> int:
    pk = res.inserted_primary_key
    assert pk is not None
    return int(pk[0])


def _publish_ext_fields(entity_code: str, ext_fields: list[FieldMeta]) -> None:
    """Đăng ký và publish danh sách trường EXT vào layout của entity_code."""
    fields, draft = df_repo.get_draft(entity_code)
    fields.extend(ext_fields)
    layout_json = draft.layout_json
    for f in ext_fields:
        layout_json = place_field(layout_json, f.field_code, tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft(entity_code, fields, layout_json, actor="admin")
    df_repo.publish(entity_code, note="v1", actor="admin")


@pytest.fixture()
def report_dff_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    db_file = tmp_path / "dff_report_tables.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    get_settings.cache_clear()
    df_repo.clear_cache()
    clear_perm_cache()

    engine = create_engine(db_url, echo=False)
    metadata.create_all(engine)

    monkeypatch.setattr("app.db.engine.get_db_engine", lambda *_a, **_kw: engine)
    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: engine)
    for mod in (
        "app.services.menu_sync",
        "app.services.perm",
        "app.services.data_source",
        "app.services.semantic_model",
        "app.services.semantic_model_validate",
        "app.services.report_studio",
        "app.services.report_template",
    ):
        monkeypatch.setattr(f"{mod}.get_recon_engine", lambda: engine)

    sync_from_code(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        adm_id = _pk(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="admin",
                    FULL_NAME="Admin",
                    PASSWORD_HASH=hash_password("pass123"),
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        owner_id = _pk(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="owner",
                    FULL_NAME="Template Owner",
                    PASSWORD_HASH=hash_password("pass123"),
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        viewer_id = _pk(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="viewer",
                    FULL_NAME="Viewer",
                    PASSWORD_HASH=hash_password("pass123"),
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        seed_perm_basics(
            engine,
            {
                adm_id: ["ADMIN"],
                owner_id: ["TEMPLATE_OWNER"],
                viewer_id: ["VIEWER"],
            },
            conn=conn,
        )

        ds_id = _pk(
            conn.execute(
                recon_data_source.insert().values(
                    NAME="ORA_BI_DEV",
                    ENV="DEV",
                    PURPOSE="SOURCE",
                    DB_TYPE="SQLITE",
                    FILE_PATH=str(db_file),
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
        )

        conn.execute(
            recon_rpt_shared_lov.insert().values(
                CODE="LOV_REGION_RPT",
                NAME="Danh sách Vùng",
                LOV_TYPE="STATIC",
                STATIC_JSON=[
                    {"value": "NORTH", "label": "Miền Bắc"},
                    {"value": "SOUTH", "label": "Miền Nam"},
                ],
                CACHE_SECONDS=300,
                MAX_ROWS=5000,
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
                UPDATED_BY="admin",
                ROW_VERSION=1,
            )
        )

    clear_perm_cache()
    ensure_all_dff_seeds(actor="admin")

    admin_ctx = Ctx(user_id=adm_id, username="admin", full_name="Admin", roles=[Role.ADMIN])
    owner_ctx = Ctx(user_id=owner_id, username="owner", full_name="Template Owner", roles=[Role.TEMPLATE_OWNER])
    viewer_ctx = Ctx(user_id=viewer_id, username="viewer", full_name="Viewer", roles=[Role.VIEWER])

    m_res = create_model(
        owner_ctx,
        {
            "code": "MDL_REVENUE",
            "name": "Mô hình doanh thu",
            "description": "Phân tích doanh thu",
            "data_source_id": ds_id,
        },
    )
    assert m_res.ok and m_res.data is not None
    model_id = int(m_res.data["id"])
    draft_ver_id = int(m_res.data["draft_version"]["id"])

    # Chuyển model version sang ACTIVE để tạo được báo cáo Studio
    with engine.begin() as conn:
        conn.execute(
            recon_rpt_model_ver.update()
            .where(recon_rpt_model_ver.c.ID == draft_ver_id)
            .values(STATUS="ACTIVE", PUBLISHED_BY="admin", PUBLISHED_AT=now)
        )
        from app.db.metadata import recon_rpt_model

        conn.execute(
            recon_rpt_model.update()
            .where(recon_rpt_model.c.ID == model_id)
            .values(ACTIVE_VERSION_ID=draft_ver_id)
        )

    r_res = create_studio_report(
        owner_ctx,
        {
            "code": "RPT_REV_MONTHLY",
            "name": "Báo cáo doanh thu tháng",
            "description": "Tổng hợp theo tháng",
            "model_version_id": draft_ver_id,
        },
    )
    assert r_res.ok and r_res.data is not None
    report_id = int(r_res.data["report"]["id"])

    try:
        yield {
            "engine": engine,
            "ds_id": ds_id,
            "model_id": model_id,
            "report_id": report_id,
            "admin": admin_ctx,
            "owner": owner_ctx,
            "viewer": viewer_ctx,
        }
    finally:
        df_repo.clear_cache()
        clear_perm_cache()
        engine.dispose()


def test_report_models_dff_enrichment_modal_and_refresh(
    report_dff_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm tra trọn luồng DFF trên /report-models: ext_attrs, show_in_list, modal, RBAC và refresh."""
    import app.ui.pages.report_models as rm_page

    admin = report_dff_env["admin"]
    owner = report_dff_env["owner"]
    viewer = report_dff_env["viewer"]
    model_id = report_dff_env["model_id"]
    engine = report_dff_env["engine"]

    # 1. Khi chưa publish trường EXT nào -> has_dff=False, ext_columns=[]
    models_before = list_models(owner, include_archived=True).data or []
    assert len(models_before) == 1
    assert "ext_attrs" in models_before[0]
    rows_before = rm_page.models_to_grid_rows(models_before, ctx=owner)
    assert rows_before[0]["has_dff"] is False

    # 2. Publish 3 trường EXT cho REPORT_MODEL (2 show_in_list=True, 1 show_in_list=False)
    _publish_ext_fields(
        "REPORT_MODEL",
        [
            FieldMeta(
                entity_code="REPORT_MODEL",
                field_code="DATA_STEWARD",
                label="Người phụ trách dữ liệu",
                data_type="TEXT",
                storage="EXT",
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="REPORT_MODEL",
                field_code="REGION_SCOPE",
                label="Phạm vi miền",
                data_type="LOV",
                storage="EXT",
                lov_code="LOV_REGION_RPT",
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="REPORT_MODEL",
                field_code="PRIVATE_MEMO",
                label="Ghi chú nội bộ",
                data_type="TEXT",
                storage="EXT",
                show_in_list=False,
            ),
        ],
    )

    # 3. Lưu EXT_ATTRS qua save_record_ext_only (kiểm tra cả chặn VIEWER và ghi Audit)
    denied = save_record_ext_only(
        viewer,
        "REPORT_MODEL",
        model_id,
        {"DATA_STEWARD": "hacker"},
    )
    assert denied.ok is False

    saved = save_record_ext_only(
        owner,
        "REPORT_MODEL",
        model_id,
        {
            "DATA_STEWARD": "Nguyễn Văn A",
            "REGION_SCOPE": "NORTH",
            "PRIVATE_MEMO": "Chỉ xem trong modal",
        },
    )
    assert saved.ok is True

    with engine.connect() as conn:
        audit_row = conn.execute(
            select(recon_audit_log).where(
                recon_audit_log.c.ENTITY == "DFF:REPORT_MODEL",
                recon_audit_log.c.ENTITY_ID == str(model_id),
            )
        ).mappings().first()
    assert audit_row is not None

    # 4. list_models trả ext_attrs và models_to_grid_rows làm giàu mọi trường EXT (kể cả default_visible=False)
    models_after = list_models(owner, include_archived=True).data or []
    rows_after = rm_page.models_to_grid_rows(models_after, ctx=owner)
    row0 = rows_after[0]
    assert row0["has_dff"] is True
    assert row0["ext__DATA_STEWARD"] == "Nguyễn Văn A"
    assert row0["ext__REGION_SCOPE"] == "Miền Bắc"
    assert row0["ext__PRIVATE_MEMO"] == "Chỉ xem trong modal"

    body_comp = rm_page.render_models_body(rows_after)
    body_dump = _dump(body_comp)
    assert "rm-ext-cols-slot" in body_dump
    ready_store = next(
        n for n in _walk(body_comp) if getattr(n, "id", None) == "rm-tabulator-ready-data"
    )
    ext_col_map = {c["field"]: c["default_visible"] for c in ready_store.data["ext_columns"]}
    assert ext_col_map == {
        "ext__DATA_STEWARD": True,
        "ext__REGION_SCOPE": True,
        "ext__PRIVATE_MEMO": False,
    }

    # 5. Header Thiết kế form chỉ hiển thị cho Admin + Modal không chứa ID hậu tố -body (CAND-UI-004)
    monkeypatch.setattr(rm_page, "get_current_ctx", lambda: admin)
    admin_layout = rm_page.layout()
    admin_dump = _dump(admin_layout)
    assert "/form-designer?entity=REPORT_MODEL" in admin_dump
    assert "rm-dff-open-trigger" in admin_dump

    for node in _walk(admin_layout):
        if isinstance(node, dmc.Modal):
            for inner in _walk(node):
                if inner is node:
                    continue
                inner_id = getattr(inner, "id", None)
                if isinstance(inner_id, str):
                    assert not inner_id.endswith("-body"), f"CAND-UI-004 vi phạm: {inner_id}"

    monkeypatch.setattr(rm_page, "get_current_ctx", lambda: owner)
    owner_dump = _dump(rm_page.layout())
    assert "/form-designer?entity=REPORT_MODEL" not in owner_dump

    # 6. Trigger hành động "dff" trên dòng qua helper dùng chung & mở Modal + làm mới sau khi lưu
    assert not hasattr(rm_page, "handle_dff_grid_action")
    with pytest.raises(PreventUpdate):
        forward_dff_row_action({"action": "clone", "id": model_id, "ts": 1})
    trig_out = forward_dff_row_action({"action": "dff", "id": model_id, "ts": 99})
    assert trig_out == {"record_id": model_id, "ts": 99}

    monkeypatch.setattr("app.ui.components.dff_modal.get_current_ctx", lambda: owner)
    opened, header, modal_comp, save_disabled = open_dff_modal_view(
        trig_out,
        form_key=rm_page.DFF_FORM_KEY,
        entity_code=rm_page.DFF_ENTITY_CODE,
    )
    assert opened is True
    assert save_disabled is False
    assert "MDL_REVENUE" in _dump(header)
    assert "Chỉ xem trong modal" in _dump(modal_comp)

    refreshed_store, refreshed_body = rm_page.handle_dff_saved_refresh({"record_id": model_id, "ts": 100})
    assert len(refreshed_store) == 1
    assert "Miền Bắc" in _dump(refreshed_body)


def test_report_studio_dff_enrichment_modal_and_refresh(
    report_dff_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm tra trọn luồng DFF trên /report-studio: ext_attrs, show_in_list, modal, RBAC và refresh."""
    import app.ui.pages.report_studio_center as rs_page

    admin = report_dff_env["admin"]
    owner = report_dff_env["owner"]
    viewer = report_dff_env["viewer"]
    report_id = report_dff_env["report_id"]

    # 1. Trước khi publish EXT -> has_dff=False
    reports_before = list_studio_reports(owner).data or []
    assert len(reports_before) == 1
    assert "ext_attrs" in reports_before[0]
    rows_before = rs_page.studio_reports_to_grid_rows(reports_before, ctx=owner)
    assert rows_before[0]["has_dff"] is False

    # 2. Publish trường EXT cho REPORT_STUDIO (LOV, BOOL Y/N, DATE)
    _publish_ext_fields(
        "REPORT_STUDIO",
        [
            FieldMeta(
                entity_code="REPORT_STUDIO",
                field_code="BIZ_REGION",
                label="Miền áp dụng",
                data_type="LOV",
                storage="EXT",
                lov_code="LOV_REGION_RPT",
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="REPORT_STUDIO",
                field_code="IS_REGULATORY",
                label="Báo cáo pháp quy",
                data_type="BOOL",
                storage="EXT",
                format_json={"bool_pair": "Y_N"},
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="REPORT_STUDIO",
                field_code="AUDIT_DUE_DATE",
                label="Hạn rà soát",
                data_type="DATE",
                storage="EXT",
                show_in_list=True,
            ),
        ],
    )

    assert save_record_ext_only(viewer, "REPORT_STUDIO", report_id, {"IS_REGULATORY": True}).ok is False

    saved = save_record_ext_only(
        owner,
        "REPORT_STUDIO",
        report_id,
        {
            "BIZ_REGION": "SOUTH",
            "IS_REGULATORY": True,
            "AUDIT_DUE_DATE": "2026-12-31",
        },
    )
    assert saved.ok is True

    # 3. list_studio_reports trả ext_attrs, studio_reports_to_grid_rows định dạng LOV/BOOL/DATE chuẩn
    reports_after = list_studio_reports(owner).data or []
    rows_after = rs_page.studio_reports_to_grid_rows(reports_after, ctx=owner)
    row0 = rows_after[0]
    assert row0["has_dff"] is True
    assert row0["ext__BIZ_REGION"] == "Miền Nam"
    assert row0["ext__IS_REGULATORY"] == "Y"
    assert row0["ext__AUDIT_DUE_DATE"] == "31/12/2026"

    body_comp = rs_page.render_studio_reports_body(rows_after)
    body_dump = _dump(body_comp)
    assert "rs-ext-cols-slot" in body_dump
    ready_store = next(
        n for n in _walk(body_comp) if getattr(n, "id", None) == "rs-tabulator-ready-data"
    )
    ext_col_map = {c["field"]: c["default_visible"] for c in ready_store.data["ext_columns"]}
    assert ext_col_map == {
        "ext__BIZ_REGION": True,
        "ext__IS_REGULATORY": True,
        "ext__AUDIT_DUE_DATE": True,
    }

    # 4. Header Thiết kế form theo quyền Admin + kiểm tra CAND-UI-004
    monkeypatch.setattr(rs_page, "get_current_ctx", lambda: admin)
    admin_layout = rs_page.layout()
    admin_dump = _dump(admin_layout)
    assert "/form-designer?entity=REPORT_STUDIO" in admin_dump
    assert "rs-dff-open-trigger" in admin_dump

    for node in _walk(admin_layout):
        if isinstance(node, dmc.Modal):
            for inner in _walk(node):
                if inner is node:
                    continue
                inner_id = getattr(inner, "id", None)
                if isinstance(inner_id, str):
                    assert not inner_id.endswith("-body"), f"CAND-UI-004 vi phạm: {inner_id}"

    monkeypatch.setattr(rs_page, "get_current_ctx", lambda: owner)
    owner_dump = _dump(rs_page.layout())
    assert "/form-designer?entity=REPORT_STUDIO" not in owner_dump

    # 5. Trigger hành động "dff" qua helper dùng chung & mở Modal + làm mới sau khi lưu
    assert not hasattr(rs_page, "handle_dff_grid_action")
    with pytest.raises(PreventUpdate):
        forward_dff_row_action({"action": "view", "id": report_id, "ts": 1})
    trig_out = forward_dff_row_action({"action": "dff", "id": report_id, "ts": 77})
    assert trig_out == {"record_id": report_id, "ts": 77}

    monkeypatch.setattr("app.ui.components.dff_modal.get_current_ctx", lambda: owner)
    opened, header, _modal_comp, save_disabled = open_dff_modal_view(
        trig_out,
        form_key=rs_page.DFF_FORM_KEY,
        entity_code=rs_page.DFF_ENTITY_CODE,
    )
    assert opened is True
    assert save_disabled is False
    assert "RPT_REV_MONTHLY" in _dump(header)

    refreshed_store, refreshed_body = rs_page.handle_dff_saved_refresh({"record_id": report_id, "ts": 88})
    assert len(refreshed_store) == 1
    assert "Miền Nam" in _dump(refreshed_body)


def test_report_tabulator_js_dff_wiring() -> None:
    """Kiểm tra cả 2 file Tabulator JS nối cột độc lập Mở rộng + bộ chọn Cột mở rộng runtime."""
    for rel_path, ctrl_expr, prefix in (
        ("app/ui/assets/report_models_tabulator.js", "window.reportModelsTabulator", '"rm"'),
        ("app/ui/assets/report_studio_tabulator.js", "window.reportStudioTabulator", '"rs"'),
    ):
        js = (REPO / rel_path).read_text(encoding="utf-8")
        for token in (
            "ReconTabulatorDFF",
            "buildExtColumnDefs",
            "buildDffOpenColumnDef",
            "getVisibleExtColumns",
            "mountExtColumnPicker",
            "clearVisibilityOverrides",
            "rebuildExtColumns",
            "mergeSavedLayoutWithExt",
            'f !== "actions" && f !== "dff_open"',
            prefix,
            ctrl_expr,
            "allExtCols",
            "self.table.element.isConnected",
        ):
            assert token in js, f"Thiếu {token} trong {rel_path}"
        assert "dffActionButtonHtml" not in js, f"Không đặt DFF trong cột Thao tác: {rel_path}"
        assert "dffMenuItem" not in js, f"Không đặt DFF trong menu ba chấm: {rel_path}"
