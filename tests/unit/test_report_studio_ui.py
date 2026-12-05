"""Tests cho Report Studio Center + Designer khung 3 panel — Bước 3 task 109 (test viết trước)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text

from app.core.context import Ctx, Role
from app.core.crypto import encrypt_secret
from app.db.metadata import metadata, recon_data_source, recon_user
from app.engine.catalog import invalidate_catalog_cache


def _admin() -> Ctx:
    return Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN])


def _owner() -> Ctx:
    return Ctx(user_id=2, username="owner", full_name="Owner", roles=[Role.TEMPLATE_OWNER])


def _viewer() -> Ctx:
    return Ctx(user_id=3, username="viewer", full_name="Viewer", roles=[Role.VIEWER])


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


@pytest.fixture()
def rs_ui_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    invalidate_catalog_cache()
    db_file = tmp_path / "rs_ui.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    src_db = tmp_path / "rs_ui_src.db"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "super-secret-key-123456789")
    from app.core.config import get_settings

    get_settings.cache_clear()
    engine = create_engine(db_url)
    metadata.create_all(engine)

    src_engine = create_engine(f"sqlite:///{src_db.as_posix()}")
    with src_engine.begin() as sconn:
        sconn.execute(
            text(
                "CREATE TABLE DIM_CUSTOMER ("
                "CUSTOMER_ID INTEGER PRIMARY KEY, CUSTOMER_NAME TEXT NOT NULL, "
                "SEGMENT TEXT NOT NULL, ORG_CODE TEXT NOT NULL)"
            )
        )
        sconn.execute(text("CREATE TABLE DIM_DATE (CAL_DATE DATE NOT NULL, MONTH_LABEL TEXT NOT NULL)"))
        sconn.execute(
            text(
                "CREATE TABLE FACT_SALES ("
                "SALE_ID INTEGER PRIMARY KEY, CUSTOMER_ID INTEGER NOT NULL, "
                "SALE_DAY DATE NOT NULL, REVENUE NUMERIC NOT NULL, QTY INTEGER NOT NULL, "
                "FOREIGN KEY (CUSTOMER_ID) REFERENCES DIM_CUSTOMER(CUSTOMER_ID))"
            )
        )
        sconn.execute(text("INSERT INTO DIM_CUSTOMER VALUES (1, 'Cong ty A', 'VIP', 'BDP'), (2, 'Cong ty B', 'STD', 'HCM')"))
        sconn.execute(text("INSERT INTO DIM_DATE VALUES ('2026-01-01', '2026-01'), ('2026-02-01', '2026-02')"))
        sconn.execute(
            text(
                "INSERT INTO FACT_SALES VALUES "
                "(1, 1, '2026-01-01', 500000, 5), (2, 2, '2026-01-01', 200000, 2), "
                "(3, 1, '2026-02-01', 300000, 3)"
            )
        )

    import app.services.report_studio  # noqa: F401
    import app.services.semantic_model  # noqa: F401

    for mod_path in (
        "app.db.engine",
        "app.services.perm",
        "app.services.menu_sync",
        "app.engine.catalog",
        "app.services.semantic_model",
        "app.services.semantic_model_validate",
        "app.services.semantic_query",
        "app.services.report_source",
        "app.services.report_studio",
        "app.services.report_template",
        "app.services.report",
        "app.services.report_param",
    ):
        monkeypatch.setattr(f"{mod_path}.get_recon_engine", lambda: engine)

    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache
    from app.services.semantic_query import invalidate_semantic_query_cache
    from tests.conftest import seed_perm_basics

    sync_from_code(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        for uid, uname in [(1, "admin"), (2, "owner"), (3, "viewer")]:
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=uname.title(),
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    FAILED_COUNT=0,
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        res_ds = conn.execute(
            recon_data_source.insert().values(
                NAME="STAR_SQLITE",
                ENV="DEV",
                PURPOSE="SOURCE",
                DB_TYPE="SQLITE",
                FILE_PATH=str(src_db),
                USERNAME="ro_user",
                PASSWORD_ENC=encrypt_secret("top_secret_pw"),
                CALL_TIMEOUT_S=30,
                MAX_ROWS=1000000,
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        ds_id = int(res_ds.inserted_primary_key[0])

    seed_perm_basics(engine, {1: ["ADMIN"], 2: ["TEMPLATE_OWNER"], 3: ["VIEWER"]})
    clear_perm_cache()
    invalidate_semantic_query_cache()

    ver_id, bundle = _build_published_model(_owner(), ds_id)
    created = _create_studio_report(_owner(), ver_id)
    # Một model chỉ có DRAFT (không ACTIVE) để kiểm tra modal tạo chỉ liệt kê ACTIVE.
    from app.services.semantic_model import create_model

    draft_only = create_model(_owner(), {"code": "M_DRAFT", "name": "Nháp", "data_source_id": ds_id})
    assert draft_only.ok
    try:
        yield engine, ds_id, ver_id, bundle, created
    finally:
        src_engine.dispose()
        engine.dispose()


def _build_published_model(owner_ctx, ds_id, code="M_SALES", hide_field=None):
    from app.services.semantic_model import (
        add_table_to_draft,
        create_model,
        get_model_version_detail,
        update_field_props,
        update_table_props,
        upsert_measure,
    )
    from app.services.semantic_model_validate import publish_model_version, upsert_relationship

    created = create_model(owner_ctx, {"code": code, "name": "Sales Q", "data_source_id": ds_id})
    assert created.ok, created.message
    ver_id = created.data["draft_version"]["id"]
    tables = {}
    for obj in ("FACT_SALES", "DIM_CUSTOMER", "DIM_DATE"):
        res = add_table_to_draft(owner_ctx, ver_id, {"source_object": obj})
        assert res.ok, res.message
        tables[obj] = res.data
    fact = tables["FACT_SALES"]
    assert update_table_props(
        owner_ctx,
        fact["id"],
        {"table_role": "FACT", "grain_desc": "Theo dòng bán", "grain_keys": ["SALE_ID"]},
    ).ok
    for obj in ("DIM_CUSTOMER", "DIM_DATE"):
        assert update_table_props(owner_ctx, tables[obj]["id"], {"table_role": "DIMENSION"}).ok
    for name, from_tid, from_col, to_tid, to_col in [
        ("SALES_CUSTOMER", fact["id"], "CUSTOMER_ID", tables["DIM_CUSTOMER"]["id"], "CUSTOMER_ID"),
        ("SALES_DATE", fact["id"], "SALE_DAY", tables["DIM_DATE"]["id"], "CAL_DATE"),
    ]:
        res = upsert_relationship(
            owner_ctx,
            ver_id,
            {
                "name": name,
                "from_table_id": from_tid,
                "from_column": from_col,
                "to_table_id": to_tid,
                "to_column": to_col,
                "cardinality": "MANY_TO_ONE",
                "join_type": "LEFT_OUTER",
            },
        )
        assert res.ok, res.message
    fact_cols = {f["source_column"]: f for f in fact["fields"]}
    m = upsert_measure(
        owner_ctx,
        ver_id,
        {
            "code": "REV_SUM",
            "name": "Tong doanh thu",
            "table_id": fact["id"],
            "measure_type": "SIMPLE",
            "base_field_id": fact_cols["REVENUE"]["id"],
            "aggregation": "SUM",
        },
    )
    assert m.ok, m.message
    if hide_field is not None:
        alias, col = hide_field
        fld = next(f for f in tables[alias]["fields"] if f["source_column"] == col)
        assert update_field_props(owner_ctx, fld["id"], {"is_visible": False}).ok
    pub = publish_model_version(owner_ctx, ver_id, {"change_note": "Phat hanh v1"})
    assert pub.ok, pub.message
    detail = get_model_version_detail(owner_ctx, ver_id)
    assert detail.ok, detail.message
    return ver_id, detail.data


def _create_studio_report(owner_ctx, ver_id, code="RPT_SALES"):
    from app.services.report_studio import create_studio_report

    res = create_studio_report(
        owner_ctx,
        {"code": code, "name": "Báo cáo doanh thu", "model_version_id": ver_id},
    )
    assert res.ok, res.message
    return res.data


def test_center_breadcrumbs_and_permission_gate(rs_ui_env, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ui.pages.report_studio_center as page
    from app.ui.layout.shell import build_breadcrumbs

    assert page.MENU_CODE == "report_studio"

    bc = build_breadcrumbs("/report-studio")
    assert any(item["label"] == "Report Studio" for item in bc)
    bc_detail = build_breadcrumbs("/report-studio/12")
    assert any(item.get("href") == "/report-studio" for item in bc_detail)

    monkeypatch.setattr(page, "get_current_ctx", lambda: None)
    assert "/login" in _dump(page.layout())
    monkeypatch.setattr(page, "get_current_ctx", _viewer)
    assert "/forbidden" in _dump(page.layout())
    monkeypatch.setattr(page, "get_current_ctx", _owner)
    ok_dump = _dump(page.layout())
    assert "Report Studio" in ok_dump
    assert "Tạo báo cáo" in ok_dump
    assert "RPT_SALES" in ok_dump


def test_center_four_states_and_filter_helpers(rs_ui_env) -> None:
    import app.ui.pages.report_studio_center as page
    from app.services.report_studio import list_studio_reports

    reports = list_studio_reports(_owner()).data

    sk_dump = _dump(page.render_studio_reports_body(rows=[], loading=True, error_msg=None))
    assert "Skeleton" in sk_dump
    empty_raw = _dump(page.render_studio_reports_body(rows=[], loading=False, error_msg=None))
    assert "Chưa có báo cáo Studio" in empty_raw
    err_dump = _dump(
        page.render_studio_reports_body(
            rows=page.studio_reports_to_grid_rows(reports),
            loading=False,
            error_msg="Mất kết nối tạm thời",
        )
    )
    assert "Mất kết nối tạm thời" in err_dump
    assert "Thử lại" in err_dump
    assert "RPT_SALES" in err_dump

    # Dữ liệu -> Tabulator (thay AG Grid): div bảng + Store dữ liệu sẵn sàng.
    tab_dump = _dump(
        page.render_studio_reports_body(
            rows=page.studio_reports_to_grid_rows(reports),
            loading=False,
            error_msg=None,
        )
    )
    assert "rs-tabulator-table" in tab_dump
    assert "rs-tabulator-ready-data" in tab_dump
    assert "RPT_SALES" in tab_dump

    filtered_q = page.filter_studio_reports(reports, query="doanh thu")
    assert [r["code"] for r in filtered_q] == ["RPT_SALES"]
    filtered_none = page.filter_studio_reports(reports, query="không có")
    assert filtered_none == []
    filtered_status = page.filter_studio_reports(reports, status="ACTIVE")
    assert filtered_status == []
    filtered_draft = page.filter_studio_reports(reports, status="DRAFT")
    assert len(filtered_draft) == 1


def test_center_create_modal_lists_only_active_models(rs_ui_env) -> None:
    import app.ui.pages.report_studio_center as page

    opts = page.studio_model_options(_owner())
    codes = [o["label"] for o in opts]
    assert any("M_SALES" in c for c in codes)
    assert not any("M_DRAFT" in c for c in codes)
    # Modal tạo báo cáo chỉ liệt kê model ACTIVE.
    modal_dump = _dump(page.render_create_report_modal(_owner()))
    assert "M_SALES" in modal_dump
    assert "M_DRAFT" not in modal_dump


def test_center_submit_create_and_open_flows(rs_ui_env) -> None:
    import app.ui.pages.report_studio_center as page
    from app.services.report_studio import list_studio_reports

    _, _, ver_id, _, _ = rs_ui_env
    new_id, err, rows, toast = page.submit_create_studio_report(
        _owner(), code="RPT_NEW", name="Báo cáo mới", model_version_id=ver_id
    )
    assert err is None and new_id is not None
    assert toast is not None
    assert any(r["code"] == "RPT_NEW" for r in (rows or []))

    dup_id, dup_err, _, _ = page.submit_create_studio_report(
        _owner(), code="RPT_SALES", name="Trùng", model_version_id=ver_id
    )
    assert dup_id is None and dup_err is not None

    denied_id, denied_err, _, _ = page.submit_create_studio_report(
        _viewer(), code="RPT_V", name="Viewer", model_version_id=ver_id
    )
    assert denied_id is None and denied_err is not None

    listed = list_studio_reports(_owner()).data
    assert {r["code"] for r in listed} == {"RPT_SALES", "RPT_NEW"}


def test_designer_layout_three_panels_and_field_search(rs_ui_env, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ui.pages.report_studio as studio
    from app.services.report_studio import open_or_create_studio_draft

    _, _, _, _, created = rs_ui_env
    report_id = created["report"]["id"]

    monkeypatch.setattr(studio, "get_current_ctx", lambda: None)
    assert "/login" in _dump(studio.layout(report_id=str(report_id)))
    monkeypatch.setattr(studio, "get_current_ctx", _viewer)
    assert "/forbidden" in _dump(studio.layout(report_id=str(report_id)))

    monkeypatch.setattr(studio, "get_current_ctx", _owner)
    root_dump = _dump(studio.layout(report_id=str(report_id)))
    assert "rs-fields-panel" in root_dump
    assert "rs-canvas" in root_dump
    assert "rs-settings-panel" in root_dump
    assert "rs-status-bar" in root_dump
    assert "Trường & Chỉ số" in root_dump
    assert "Xem trước" in root_dump
    assert "Kiểm tra" in root_dump
    assert "Lưu nháp" in root_dump
    assert "Phát hành" in root_dump

    # Search in-memory trên bundle đã tải, không query DB.
    opened = open_or_create_studio_draft(_owner(), report_id)
    assert opened.ok
    bundle = opened.data["model"]
    panel = studio.render_fields_panel(bundle, query="CUSTOMER_NAME")
    panel_dump = _dump(panel)
    assert "CUSTOMER_NAME" in panel_dump
    assert "REVENUE" not in panel_dump
    panel_all = studio.render_fields_panel(bundle, query="")
    assert "CUSTOMER_NAME" in _dump(panel_all)
    assert "REVENUE" in _dump(panel_all)


def test_designer_fields_panel_hides_hidden_and_groups(rs_ui_env) -> None:
    import app.ui.pages.report_studio as studio

    _, ds_id, _, _, _ = rs_ui_env
    _, bundle_hidden = _build_published_model(_owner(), ds_id, code="M_HIDDEN", hide_field=("DIM_CUSTOMER", "SEGMENT"))
    panel = studio.render_fields_panel(bundle_hidden, query="")
    panel_dump = _dump(panel)
    # Field SEGMENT đã ẩn trong model -> không hiện ở panel.
    assert "SEGMENT" not in panel_dump
    assert "CUSTOMER_NAME" in panel_dump
    # Nhóm Dimensions / Measures hiện đủ.
    assert "Dimensions" in panel_dump
    assert "Measures" in panel_dump
    assert "REV_SUM" in panel_dump
    # Search không khớp -> trạng thái trống, không lộ field ẩn.
    empty_panel = studio.render_fields_panel(bundle_hidden, query="zzz-khong-co")
    assert "Không tìm thấy trường" in _dump(empty_panel)
    assert "SEGMENT" not in _dump(empty_panel)


def test_designer_readonly_active_and_invalid_report(rs_ui_env, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ui.pages.report_studio as studio
    from app.services.report_studio import (
        open_or_create_studio_draft,
        publish_studio_report,
        save_studio_draft,
        validate_studio_report,
    )

    _, _, _, bundle, created = rs_ui_env
    report_id = created["report"]["id"]
    opened = open_or_create_studio_draft(_owner(), report_id)
    assert opened.ok
    vid = opened.data["version"]["id"]
    rv = opened.data["version"]["row_version"]
    assert save_studio_draft(_owner(), vid, {"row_version": rv, "visuals": []}).ok
    assert validate_studio_report(_owner(), vid).ok
    assert publish_studio_report(_owner(), vid, {"change_note": "v1"}).ok

    monkeypatch.setattr(studio, "get_current_ctx", _owner)
    # Bản ACTIVE -> chỉ đọc, có nút tạo bản nháp mới.
    active_dump = _dump(studio.layout(report_id=str(report_id)))
    assert "chỉ đọc" in active_dump.lower() or "Chỉ đọc" in active_dump
    assert "Tạo bản nháp mới" in active_dump
    # Report không tồn tại -> trạng thái lỗi.
    bad_dump = _dump(studio.layout(report_id="999999"))
    assert "Không mở được Report Studio" in bad_dump


# ─── Bước 4: Canvas 12 cột, 5 visual types, Data Wells, Filters & Preview ───


def _ui_field_id(bundle, alias, source_column):
    for t in bundle.get("tables") or []:
        if str(t.get("alias")) == alias:
            for f in t.get("fields") or []:
                if str(f.get("source_column")) == source_column:
                    return int(f["id"])
    raise AssertionError(f"Không thấy field {alias}.{source_column}")


def _ui_measure_id(bundle, code):
    for m in bundle.get("measures") or []:
        if str(m.get("code")) == code:
            return int(m["id"])
    raise AssertionError(f"Không thấy measure {code}")


def _ui_well(role, field_id=None, measure_id=None, agg="NONE", **kw):
    d = {
        "well_role": role,
        "field_id": field_id,
        "measure_id": measure_id,
        "aggregation": agg,
        "date_part": None,
        "alias": None,
        "label_override": None,
        "format_mask": None,
        "sort_direction": None,
        "display_order": 10,
    }
    d.update(kw)
    return d


def _ui_visual(code, vtype, fields, **kw):
    d = {
        "code": code,
        "title": kw.pop("title", code),
        "visual_type": vtype,
        "display_order": kw.pop("display_order", 10),
        "grid_span": kw.pop("grid_span", 12),
        "height_size": kw.pop("height_size", "M"),
        "config": kw.pop("config", {}),
        "fields": fields,
    }
    d.update(kw)
    return d


def _ui_preview(visual_type, columns, rows, **kw):
    d = {
        "visual_code": "V_001",
        "visual_type": visual_type,
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": False,
        "warning_message": None,
        "request_seq": 1,
        "elapsed_ms": 12,
    }
    d.update(kw)
    return d


def _ui_detail(bundle, created, visuals):
    return {
        "report": created["report"],
        "version": created["version"],
        "model": bundle,
        "visuals": visuals,
    }


def _ui_find_all(component, type_name):
    """Thu thập mọi component có tên lớp type_name trong cây Dash."""
    found = []
    stack = [component]
    while stack:
        node = stack.pop()
        if type(node).__name__ == type_name:
            found.append(node)
        children = getattr(node, "children", None)
        if isinstance(children, (list, tuple)):
            stack.extend(children)
        elif children is not None:
            stack.append(children)
    return found


def test_semantic_visuals_render_all_five_types(rs_ui_env) -> None:
    from app.ui.components.semantic_visuals import render_semantic_visual

    _, _, _, bundle, _ = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg = _ui_field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    rev = _ui_field_id(bundle, "FACT_SALES", "REVENUE")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    cols = [
        {"name": "CUSTOMER_NAME", "label": "CUSTOMER_NAME", "data_type": "STRING"},
        {"name": "REV_SUM", "label": "REV_SUM", "data_type": "NUMBER"},
    ]
    rows = [
        {"CUSTOMER_NAME": "Cong ty A", "REV_SUM": 800000},
        {"CUSTOMER_NAME": "Cong ty B", "REV_SUM": 200000},
    ]

    table_vis = _ui_visual("V_001", "TABLE", [_ui_well("X", cust), _ui_well("Y", rev_sum)])
    table_node = render_semantic_visual(table_vis, _ui_preview("TABLE", cols, rows))
    grids = _ui_find_all(table_node, "AgGrid")
    assert len(grids) == 1
    assert [c["field"] for c in grids[0].columnDefs] == ["CUSTOMER_NAME", "REV_SUM"]
    assert grids[0].rowData == rows

    matrix_vis = _ui_visual(
        "V_002",
        "MATRIX",
        [_ui_well("ROWS", cust), _ui_well("COLUMNS", seg), _ui_well("VALUES", rev_sum)],
    )
    matrix_prev = _ui_preview(
        "MATRIX",
        cols,
        rows,
        visual_code="V_002",
        pivot={
            "row_headers": ["Cong ty A", "Cong ty B"],
            "col_headers": ["VIP", "STD"],
            "cells": [[800000, None], [None, 200000]],
            "truncated": False,
        },
    )
    matrix_node = render_semantic_visual(matrix_vis, matrix_prev)
    matrix_grids = _ui_find_all(matrix_node, "AgGrid")
    assert len(matrix_grids) == 1
    assert [c["field"] for c in matrix_grids[0].columnDefs] == ["__row_key", "VIP", "STD"]
    assert matrix_grids[0].rowData[0]["VIP"] == 800000

    kpi_vis = _ui_visual("V_003", "KPI", [_ui_well("VALUE", rev_sum)])
    kpi_prev = _ui_preview(
        "KPI",
        [{"name": "REV_SUM", "label": "REV_SUM", "data_type": "NUMBER"}],
        [{"REV_SUM": 1000000}],
        visual_code="V_003",
    )
    assert "1,000,000" in _dump(render_semantic_visual(kpi_vis, kpi_prev))

    bar_vis = _ui_visual("V_004", "BAR", [_ui_well("X", cust), _ui_well("Y", rev, agg="SUM")])
    bar_node = render_semantic_visual(bar_vis, _ui_preview("BAR", cols, rows, visual_code="V_004"))
    graphs = _ui_find_all(bar_node, "Graph")
    assert len(graphs) == 1
    fig = graphs[0].figure
    assert list(fig["data"][0]["x"]) == ["Cong ty A", "Cong ty B"]
    assert list(fig["data"][0]["y"]) == [800000, 200000]
    assert fig["data"][0]["type"] == "bar"
    assert graphs[0].config.get("displayModeBar") is False

    line_vis = _ui_visual("V_005", "LINE", [_ui_well("X", cust), _ui_well("Y", rev, agg="SUM")])
    line_node = render_semantic_visual(line_vis, _ui_preview("LINE", cols, rows, visual_code="V_005"))
    line_graphs = _ui_find_all(line_node, "Graph")
    assert len(line_graphs) == 1
    assert line_graphs[0].figure["data"][0]["type"] == "scatter"
    assert line_graphs[0].figure["data"][0]["mode"] == "lines+markers"


def test_semantic_visual_states(rs_ui_env) -> None:
    from app.ui.components.semantic_visuals import render_semantic_visual

    _, _, _, bundle, _ = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis = _ui_visual("V_001", "TABLE", [_ui_well("X", cust), _ui_well("Y", rev_sum)])

    loading_dump = _dump(render_semantic_visual(vis, None, state="loading"))
    assert "Skeleton" in loading_dump

    empty_dump = _dump(render_semantic_visual(vis, _ui_preview("TABLE", [], []), state="empty"))
    assert "Chưa có dữ liệu" in empty_dump

    err_dump = _dump(
        render_semantic_visual(vis, None, state="error", error_message="Lỗi kết nối nguồn")
    )
    assert "Lỗi kết nối nguồn" in err_dump
    assert "rs-visual-retry" in err_dump

    cols = [{"name": "REV_SUM", "label": "REV_SUM", "data_type": "NUMBER"}]
    trunc_dump = _dump(
        render_semantic_visual(
            vis,
            _ui_preview("TABLE", cols, [{"REV_SUM": 1}], truncated=True),
        )
    )
    assert "chỉ hiển thị" in trunc_dump.lower()


def test_matrix_truncation_warning(rs_ui_env) -> None:
    from app.ui.components.semantic_visuals import render_semantic_visual

    _, _, _, bundle, _ = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg = _ui_field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis = _ui_visual(
        "V_002",
        "MATRIX",
        [_ui_well("ROWS", cust), _ui_well("COLUMNS", seg), _ui_well("VALUES", rev_sum)],
    )
    prev = _ui_preview(
        "MATRIX",
        [{"name": "CUSTOMER_NAME", "label": "CUSTOMER_NAME", "data_type": "STRING"}],
        [{"CUSTOMER_NAME": "Cong ty A"}],
        visual_code="V_002",
        truncated=True,
        pivot={
            "row_headers": ["Cong ty A"],
            "col_headers": ["VIP"],
            "cells": [[800000]],
            "truncated": True,
        },
    )
    dump = _dump(render_semantic_visual(vis, prev))
    assert "giới hạn" in dump.lower() or "chỉ hiển thị" in dump.lower()


def test_invalid_drop_rejected_keeps_visual(rs_ui_env) -> None:
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg = _ui_field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    rev = _ui_field_id(bundle, "FACT_SALES", "REVENUE")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    table_vis = _ui_visual("V_001", "TABLE", [_ui_well("X", cust), _ui_well("Y", rev_sum)])
    matrix_vis = _ui_visual(
        "V_002",
        "MATRIX",
        [_ui_well("ROWS", cust), _ui_well("COLUMNS", seg), _ui_well("VALUES", rev_sum)],
    )
    detail = _ui_detail(bundle, created, [table_vis, matrix_vis])
    before = _dump(detail)

    # Measure không đặt được ở well dimension X.
    _, err = studio.apply_field_drop(
        detail, kind="measure", field_id=rev_sum, visual_code="V_001", well_role="X"
    )
    assert err and "Measure" in err
    assert _dump(detail) == before

    # Field không đặt được ở well không thuộc loại visual (ROWS ở TABLE).
    _, err = studio.apply_field_drop(
        detail, kind="field", field_id=seg, visual_code="V_001", well_role="ROWS"
    )
    assert err and "ROWS" in err
    assert _dump(detail) == before

    # Well đơn (MATRIX ROWS) đã có field -> từ chối field thứ hai.
    _, err = studio.apply_field_drop(
        detail, kind="field", field_id=seg, visual_code="V_002", well_role="ROWS"
    )
    assert err and "chỉ chứa một" in err
    assert _dump(detail) == before

    # Trùng field trong cùng well -> từ chối.
    _, err = studio.apply_field_drop(
        detail, kind="field", field_id=cust, visual_code="V_001", well_role="X"
    )
    assert err and "đã có" in err
    assert _dump(detail) == before

    # Visual không tồn tại -> từ chối.
    _, err = studio.apply_field_drop(
        detail, kind="field", field_id=cust, visual_code="V_999", well_role="X"
    )
    assert err
    assert _dump(detail) == before

    # Hợp lệ: measure vào Y giữ aggregation NONE.
    new_detail, err = studio.apply_field_drop(
        detail, kind="measure", field_id=rev_sum, visual_code="V_001", well_role="Y"
    )
    assert err is None
    added = [f for f in new_detail["visuals"][0]["fields"] if f.get("measure_id") == rev_sum]
    assert added and added[0]["aggregation"] == "NONE"

    # Hợp lệ: field NUMBER vào Y tự lấy aggregation SUM.
    new_detail, err = studio.apply_field_drop(
        detail, kind="field", field_id=rev, visual_code="V_001", well_role="Y"
    )
    assert err is None
    added = [f for f in new_detail["visuals"][0]["fields"] if f.get("field_id") == rev]
    assert added and added[0]["aggregation"] == "SUM"


def test_change_visual_type_confirm_lists_dropped_fields(rs_ui_env) -> None:
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, _ = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg = _ui_field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    rev = _ui_field_id(bundle, "FACT_SALES", "REVENUE")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")

    table_vis = _ui_visual(
        "V_001", "TABLE", [_ui_well("X", cust), _ui_well("Y", rev, agg="SUM")]
    )
    kept, dropped = studio.remap_visual_fields(table_vis, "KPI", bundle)
    assert [f["well_role"] for f in kept] == ["VALUE"]
    assert dropped == ["CUSTOMER_NAME"]

    kept, dropped = studio.remap_visual_fields(table_vis, "MATRIX", bundle)
    assert dropped == []
    assert [f["well_role"] for f in kept] == ["ROWS", "VALUES"]

    bar_vis = _ui_visual(
        "V_004",
        "BAR",
        [_ui_well("X", cust), _ui_well("Y", rev, agg="SUM"), _ui_well("SERIES", seg)],
    )
    kept, dropped = studio.remap_visual_fields(bar_vis, "TABLE", bundle)
    assert dropped == ["SEGMENT"]
    assert [f["well_role"] for f in kept] == ["X", "Y"]

    two_x = _ui_visual(
        "V_001",
        "TABLE",
        [_ui_well("X", cust), _ui_well("X", seg), _ui_well("Y", rev, agg="SUM")],
    )
    kept, dropped = studio.remap_visual_fields(two_x, "MATRIX", bundle)
    assert dropped == ["SEGMENT"]
    assert [f["well_role"] for f in kept] == ["ROWS", "VALUES"]

    kpi_vis = _ui_visual("V_003", "KPI", [_ui_well("VALUE", rev_sum)])
    kept, dropped = studio.remap_visual_fields(kpi_vis, "BAR", bundle)
    assert dropped == []
    assert [f["well_role"] for f in kept] == ["Y"]


def test_stale_preview_response_ignored() -> None:
    import app.ui.pages.report_studio as studio

    store: dict[str, Any] = {"seq": 5, "results": {}}
    result = {"rows": [{"REV_SUM": 1}], "row_count": 1}
    new_store, applied = studio.apply_preview_result(store, "V_001", result, request_seq=3)
    assert applied is False
    assert new_store == store

    new_store, applied = studio.apply_preview_result(store, "V_001", result, request_seq=5)
    assert applied is True
    assert new_store["results"]["V_001"] == result
    assert new_store["seq"] == 5

    new_store, applied = studio.apply_preview_result(new_store, "V_001", result, request_seq=6)
    assert applied is True
    assert new_store["seq"] == 6


def test_visual_move_duplicate_delete(rs_ui_env) -> None:
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    visuals = [
        _ui_visual("V_001", "TABLE", [_ui_well("X", cust)], display_order=10),
        _ui_visual("V_002", "BAR", [_ui_well("X", cust), _ui_well("Y", rev_sum)], display_order=20),
        _ui_visual("V_003", "KPI", [_ui_well("VALUE", rev_sum)], display_order=30),
    ]
    detail = _ui_detail(bundle, created, visuals)

    moved, ok = studio.move_visual(detail, "V_002", "up")
    assert ok is True
    assert [v["code"] for v in sorted(moved["visuals"], key=lambda v: v["display_order"])] == [
        "V_002",
        "V_001",
        "V_003",
    ]
    _, ok = studio.move_visual(detail, "V_001", "up")
    assert ok is False
    _, ok = studio.move_visual(detail, "V_003", "down")
    assert ok is False

    duped = studio.duplicate_visual(detail, "V_001")
    assert len(duped["visuals"]) == 4
    clone = next(v for v in duped["visuals"] if v["code"] == "V_004")
    assert clone["title"].endswith("(bản sao)")
    assert clone["fields"] == visuals[0]["fields"]
    assert clone["display_order"] == 40

    deleted = studio.delete_visual(detail, "V_002")
    assert [v["code"] for v in deleted["visuals"]] == ["V_001", "V_003"]


def test_settings_panel_controls(rs_ui_env) -> None:
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev = _ui_field_id(bundle, "FACT_SALES", "REVENUE")
    vis = _ui_visual(
        "V_001",
        "TABLE",
        [_ui_well("X", cust), _ui_well("Y", rev, agg="SUM", sort_direction="DESC")],
    )
    detail = _ui_detail(bundle, created, [vis])
    dump = _dump(studio.render_settings_panel(detail, {"visual_code": "V_001"}))
    assert "rs-set-title" in dump
    assert "rs-set-type" in dump
    # Follow-up 109f mục 1: bỏ dropdown "Rộng (cột)" — mọi card luôn full width.
    assert "rs-set-grid-span" not in dump
    assert "rs-set-height-size" in dump
    assert "rs-well-agg" in dump
    assert "rs-well-sort" in dump
    assert "rs-well-format" in dump
    assert "SUM" in dump
    assert "Bộ lọc visual" in dump
    assert "rs-visual-delete-btn" in dump


def test_canvas_visuals_full_width(rs_ui_env) -> None:
    """Report Canvas hiển thị mỗi visual thành 1 Tab full width (không chia cột 6/12, không xếp chồng cuộn dọc)."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    visuals = [
        _ui_visual("V_001", "TABLE", [_ui_well("X", cust)], grid_span=6),
        _ui_visual("V_002", "KPI", [_ui_well("VALUE", rev_sum)], grid_span=6),
    ]
    detail = _ui_detail(bundle, created, visuals)
    canvas = studio.render_canvas_panel(detail, selection={"visual_code": "V_002"})
    dump = _dump(canvas)
    assert "rs-visual-move-up" in dump
    assert "rs-visual-move-down" in dump
    assert "rs-visual-duplicate" in dump
    assert "rs-visual-delete" in dump
    assert "rs-canvas-tabs" in dump
    tabs = _ui_find_all(canvas, "Tabs")
    assert any(getattr(t, "id", None) == "rs-canvas-tabs" and getattr(t, "value", None) == "V_002" for t in tabs)
    tabs_list = _ui_find_all(canvas, "TabsList")
    assert len(tabs_list) == 1
    assert [getattr(th, "value", None) for th in tabs_list[0].children] == ["V_001", "V_002"]
    assert "6/12 cột" not in dump


def _walk_components(node: Any) -> Any:
    """Đi bộ cây component Dash (children có thể là list/dict/component)."""
    yield node
    children = getattr(node, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _walk_components(child)
    elif children is not None:
        yield from _walk_components(children)


def test_canvas_action_buttons_not_inside_clickable_card(rs_ui_env) -> None:
    """Hồi quy race bubbling (Bước 6): nút lên/xuống/nhân bản/xóa KHÔNG
    được là con cháu của div clickable chọn visual.

    Trước fix, click nút Nhân bản/Xóa bubble lên n_clicks của card, bắn
    thêm handle_visual_select vẽ lại canvas từ store cũ — visual mới
    nhân bản biến mất khỏi canvas dù store đã có (status bar vẫn đếm
    đủ), xóa xong visual hiện lại.
    """
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    visuals = [
        _ui_visual("V_001", "TABLE", [_ui_well("X", cust), _ui_well("Y", rev_sum, kind="measure")]),
    ]
    detail = _ui_detail(bundle, created, visuals)
    canvas = studio.render_canvas_panel(detail)
    action_types = {"rs-visual-move-up", "rs-visual-move-down", "rs-visual-duplicate", "rs-visual-delete"}
    for node in _walk_components(canvas):
        node_id = getattr(node, "id", None)
        if isinstance(node_id, dict) and node_id.get("type") == "rs-visual-card":
            for desc in _walk_components(node):
                desc_id = getattr(desc, "id", None)
                assert not (
                    isinstance(desc_id, dict) and desc_id.get("type") in action_types
                ), f"Nút {desc_id} còn nằm trong div clickable của card"
            break
    else:
        raise AssertionError("Không tìm thấy div clickable rs-visual-card")
    # Nút action vẫn tồn tại trong canvas (chỉ tách ra ngoài div clickable).
    dump = _dump(canvas)
    for action in action_types:
        assert action in dump


def test_add_field_to_bar_line_selected(rs_ui_env) -> None:
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg = _ui_field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    rev = _ui_field_id(bundle, "FACT_SALES", "REVENUE")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    bar_vis = _ui_visual("V_001", "BAR", [_ui_well("X", cust)])
    detail = _ui_detail(bundle, created, [bar_vis])
    selection = {"visual_code": "V_001"}

    new_detail, msg = studio.add_field_to_draft(detail, kind="measure", field_id=rev_sum, selection=selection)
    assert msg is not None
    assert len(new_detail["visuals"]) == 1
    assert any(f.get("measure_id") == rev_sum and f["well_role"] == "Y" for f in new_detail["visuals"][0]["fields"])

    matrix_vis = _ui_visual(
        "V_002",
        "MATRIX",
        [_ui_well("ROWS", cust), _ui_well("COLUMNS", seg), _ui_well("VALUES", rev_sum)],
    )
    detail2 = _ui_detail(bundle, created, [matrix_vis])
    new_detail2, _ = studio.add_field_to_draft(
        detail2, kind="field", field_id=rev, selection={"visual_code": "V_002"}
    )
    assert len(new_detail2["visuals"]) == 2
    assert new_detail2["visuals"][1]["visual_type"] == "TABLE"


def test_model_studio_report_studio_button_enabled() -> None:
    """Nút 'Report Studio' ở header Model Studio phải bật và mở /report-studio (task 109).

    Trước task 109 nút bị disabled với tooltip 'Khả dụng ở Task 109';
    nay Report Studio đã có nên nút phải bấm được (hồi quy: đỏ khi nút
    còn disabled hoặc không có link /report-studio).
    """
    from app.ui.pages.report_model_studio import render_studio_header

    bundle = {
        "model": {"name": "SALES_MODEL", "code": "SALES_MODEL", "active_version_no": 1},
        "version": {"version_no": 1, "status": "ACTIVE"},
    }
    # _dump() chỉ chuỗi hóa các component lồng nhau thành repr nên không
    # duyệt được cây — duyệt trực tiếp trên cây component sống.
    header = render_studio_header(bundle)

    found: dict[str, Any] = {}

    def walk(node: Any, parent_href: str | None = None) -> None:
        if isinstance(node, (list, tuple)):
            for item in node:
                walk(item, parent_href)
            return
        if not hasattr(node, "to_plotly_json"):
            return
        props = node.to_plotly_json().get("props") or {}
        href = str(props.get("href") or parent_href or "")
        if props.get("id") == "rms-open-report-studio-btn":
            found["button"] = props
            found["href"] = href
        walk(props.get("children"), href)

    walk(header)
    assert "button" in found, "Không tìm thấy nút rms-open-report-studio-btn trong header Model Studio."
    assert found["button"].get("disabled") is not True, "Nút Report Studio vẫn đang disabled."
    assert found.get("href") == "/report-studio", "Nút Report Studio phải mở /report-studio."


def test_bar_line_chart_with_series_splits_traces_by_series(rs_ui_env) -> None:
    """BAR/LINE có well SERIES phải tách trace theo từng giá trị của SERIES, không vẽ cột chuỗi lên trục Y."""
    from app.ui.components.semantic_visuals import render_semantic_visual

    _, _, _, bundle, _ = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg = _ui_field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    cols = [
        {"name": "CUSTOMER_NAME", "label": "CUSTOMER_NAME", "data_type": "STRING", "well_role": "X"},
        {"name": "SEGMENT", "label": "SEGMENT", "data_type": "STRING", "well_role": "SERIES"},
        {"name": "REV_SUM", "label": "REV_SUM", "data_type": "NUMBER", "well_role": "Y"},
    ]
    rows = [
        {"CUSTOMER_NAME": "Cong ty A", "SEGMENT": "VIP", "REV_SUM": 800000},
        {"CUSTOMER_NAME": "Cong ty B", "SEGMENT": "STD", "REV_SUM": 200000},
    ]
    for vtype in ("BAR", "LINE"):
        vis = _ui_visual(
            f"V_{vtype}",
            vtype,
            [_ui_well("X", cust), _ui_well("SERIES", seg), _ui_well("Y", measure_id=rev_sum)],
        )
        node = render_semantic_visual(vis, _ui_preview(vtype, cols, rows, visual_code=f"V_{vtype}"))
        graphs = _ui_find_all(node, "Graph")
        assert len(graphs) == 1
        fig = graphs[0].figure
        assert [t["name"] for t in fig["data"]] == ["VIP", "STD"]
        assert list(fig["data"][0]["y"]) == [800000, None]
        assert list(fig["data"][1]["y"]) == [None, 200000]
        assert fig["layout"]["showlegend"] is True


def test_kpi_and_table_apply_format_mask(rs_ui_env) -> None:
    """FORMAT_MASK cấu hình trên well phải áp cho KPI và AG Grid Table."""
    from app.ui.components.semantic_visuals import render_semantic_visual

    _, _, _, bundle, _ = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    kpi_vis = _ui_visual("V_KPI", "KPI", [_ui_well("VALUE", measure_id=rev_sum, format_mask="#,##0.00")])
    kpi_cols = [
        {"name": "REV_SUM", "label": "REV_SUM", "data_type": "NUMBER", "format_mask": "#,##0.00", "well_role": "VALUE"}
    ]
    kpi_dump = _dump(render_semantic_visual(kpi_vis, _ui_preview("KPI", kpi_cols, [{"REV_SUM": 1000000}])))
    assert "1.000.000,00" in kpi_dump

    tbl_vis = _ui_visual(
        "V_TBL",
        "TABLE",
        [_ui_well("X", cust), _ui_well("Y", measure_id=rev_sum, format_mask="#,##0.00")],
    )
    tbl_cols = [
        {"name": "CUSTOMER_NAME", "label": "CUSTOMER_NAME", "data_type": "STRING", "well_role": "X"},
        {"name": "REV_SUM", "label": "REV_SUM", "data_type": "NUMBER", "format_mask": "#,##0.00", "well_role": "Y"},
    ]
    tbl_node = render_semantic_visual(
        tbl_vis, _ui_preview("TABLE", tbl_cols, [{"CUSTOMER_NAME": "Cong ty A", "REV_SUM": 800000}])
    )
    grid = _ui_find_all(tbl_node, "AgGrid")[0]
    rev_col = next(c for c in grid.columnDefs if c["field"] == "REV_SUM")
    assert rev_col.get("valueFormatter") is not None


def test_fields_panel_search_matches_table_alias_and_bulk_add(rs_ui_env) -> None:
    """Tìm theo tên bảng phải trả về các field của bảng đó; thêm hàng loạt field đã tick hoạt động."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust_panel = studio.render_fields_panel(bundle, query="DIM_CUSTOMER")
    assert "CUSTOMER_NAME" in _dump(cust_panel)

    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    detail = _ui_detail(bundle, created, [])
    new_detail, msg = studio.add_checked_fields_to_draft(
        detail,
        [{"kind": "field", "id": cust}, {"kind": "measure", "id": rev_sum}],
    )
    assert msg is not None
    assert len(new_detail["visuals"]) == 1
    assert len(new_detail["visuals"][0]["fields"]) == 2


def test_well_date_part_dropdown_and_param_editor(rs_ui_env) -> None:
    """Trường DATE/DATETIME trong dimension well hiện dropdown DATE_PART; không chọn visual hiện quản lý tham số."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    sale_day = _ui_field_id(bundle, "FACT_SALES", "SALE_DAY")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis = _ui_visual(
        "V_001",
        "BAR",
        [_ui_well("X", sale_day, date_part="MONTH"), _ui_well("Y", measure_id=rev_sum)],
    )
    detail = _ui_detail(bundle, created, [vis])
    detail["params"] = []

    panel_selected = studio.render_settings_panel(detail, {"visual_code": "V_001"})
    assert "rs-well-datepart" in _dump(panel_selected)

    updated_detail, msg = studio.add_studio_param(detail, field_id=sale_day, operator=">=", label="Từ ngày")
    assert msg is None
    assert len(updated_detail["params"]) == 1
    assert updated_detail["params"][0]["filter_column"] == "SALE_DAY"
    panel_report = studio.render_settings_panel(updated_detail, None)
    assert "rs-param-add-btn" in _dump(panel_report)
    assert "Từ ngày" in _dump(panel_report)


def test_studio_readonly_active_blocks_edit_callbacks(rs_ui_env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Khi báo cáo ở trạng thái ACTIVE, panel khóa chỉnh sửa và callback sửa bị chặn."""
    from dash.exceptions import PreventUpdate

    import app.ui.pages.report_studio as studio
    from app.services.report_studio import (
        open_or_create_studio_draft,
        publish_studio_report,
        save_studio_draft,
        validate_studio_report,
    )

    _, _, _, bundle, created = rs_ui_env
    report_id = created["report"]["id"]
    opened = open_or_create_studio_draft(_owner(), report_id)
    vid = opened.data["version"]["id"]
    rv = opened.data["version"]["row_version"]
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis = _ui_visual("V_001", "TABLE", [_ui_well("X", cust), _ui_well("Y", measure_id=rev_sum)])
    assert save_studio_draft(_owner(), vid, {"row_version": rv, "visuals": [vis]}).ok
    assert validate_studio_report(_owner(), vid).ok
    pub = publish_studio_report(_owner(), vid, {"change_note": "v1"})
    assert pub.ok
    active_detail = pub.data
    monkeypatch.setattr(studio, "get_current_ctx", _owner)

    fields_ui = studio.render_fields_panel(bundle, is_editable=False)
    add_btns = [b for b in _ui_find_all(fields_ui, "ActionIcon") if isinstance(getattr(b, "id", None), dict)]
    assert add_btns and all(getattr(b, "disabled", False) is True for b in add_btns)

    with pytest.raises(PreventUpdate):
        studio.handle_settings_change("Sửa tên", "TABLE", "M", active_detail, {"visual_code": "V_001"})
    with pytest.raises(PreventUpdate):
        studio.handle_dnd_drop(
            {"kind": "field-drop", "field_kind": "field", "field_id": cust, "visual_code": "V_001", "well_role": "X"},
            active_detail,
            {"visual_code": "V_001"},
        )


def test_center_impact_drawer_scopes_to_report_and_shows_draft_breaking(rs_ui_env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Drawer Ảnh hưởng ở /report-studio kiểm tra model Draft breaking change và lọc đúng báo cáo đang xem."""
    import app.ui.pages.report_studio_center as center
    from app.services.report_studio import (
        create_studio_report,
        open_or_create_studio_draft,
        save_studio_draft,
    )
    from app.services.semantic_model import get_model_version_detail, open_or_create_draft, update_field_props

    _, _, _, bundle, created_a = rs_ui_env
    model_id = int(bundle["model"]["id"])
    ver_id = int(bundle["version"]["id"])
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg = _ui_field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")

    res_a = save_studio_draft(
        _owner(),
        created_a["version"]["id"],
        {
            "row_version": created_a["version"]["row_version"],
            "visuals": [_ui_visual("V_A", "TABLE", [_ui_well("X", cust), _ui_well("Y", measure_id=rev_sum)], title="Visual A")],
        },
    )
    assert res_a.ok

    created_b = create_studio_report(
        _owner(),
        {"code": "RPT_IMP_B", "name": "Báo cáo B", "model_version_id": ver_id},
    )
    assert created_b.ok
    rpt_b_id = created_b.data["report"]["id"]
    draft_b = open_or_create_studio_draft(_owner(), rpt_b_id)
    assert save_studio_draft(
        _owner(),
        draft_b.data["version"]["id"],
        {
            "row_version": draft_b.data["version"]["row_version"],
            "visuals": [_ui_visual("V_B", "TABLE", [_ui_well("X", seg), _ui_well("Y", measure_id=rev_sum)], title="Visual B")],
        },
    ).ok

    # Tạo Draft v2 ẩn cột SEGMENT -> chỉ RPT_IMP_B (Visual B) bị ảnh hưởng.
    model_draft = open_or_create_draft(_owner(), model_id)
    assert model_draft.ok
    d_ver_id = int(model_draft.data["version"]["id"])
    detail2 = get_model_version_detail(_owner(), d_ver_id)
    assert detail2.ok
    seg_id = _ui_field_id(detail2.data, "DIM_CUSTOMER", "SEGMENT")
    assert update_field_props(_owner(), seg_id, {"is_visible": False}).ok

    monkeypatch.setattr(center, "get_current_ctx", _owner)
    drawer_b = _dump(center.build_impact_drawer_content(_owner(), rpt_b_id))
    assert "Breaking changes" in drawer_b
    assert "Visual B" in drawer_b
    assert "Visual A" not in drawer_b

    drawer_a = _dump(center.build_impact_drawer_content(_owner(), created_a["report"]["id"]))
    assert "Visual B" not in drawer_a
    assert "Visual A" not in drawer_a


def test_quick_add_visual_and_auto_selection_on_field_add(rs_ui_env) -> None:
    """Thêm nhanh 5 loại visual + tự chọn visual vừa tạo để click + lần sau gộp cùng card."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")

    empty_detail = _ui_detail(bundle, created, [])
    empty_detail["params"] = []

    # 1. Click + lần 1 (chưa chọn visual) -> tạo V_001 và trả về selection V_001.
    d1, msg1, sel1 = studio.add_field_with_selection(
        empty_detail, kind="field", field_id=cust, selection=None
    )
    assert msg1 and sel1 == {"visual_code": "V_001"}
    assert len(d1["visuals"]) == 1

    # 2. Click + lần 2 dùng sel1 -> gộp vào V_001 (không đẻ thêm visual V_002 rời).
    d2, msg2, sel2 = studio.add_field_with_selection(
        d1, kind="measure", field_id=rev_sum, selection=sel1
    )
    assert msg2 and sel2 == {"visual_code": "V_001"}
    assert len(d2["visuals"]) == 1
    assert [f["well_role"] for f in d2["visuals"][0]["fields"]] == ["X", "Y"]

    # 3. Thêm nhanh KPI rỗng rồi bấm + vào measure -> gắn thẳng vào well VALUE.
    d3, kpi_code = studio.add_empty_visual_to_draft(empty_detail, "KPI")
    assert d3["visuals"][0]["visual_type"] == "KPI"
    d4, _, sel4 = studio.add_field_with_selection(
        d3, kind="measure", field_id=rev_sum, selection={"visual_code": kpi_code}
    )
    assert sel4 == {"visual_code": kpi_code}
    assert len(d4["visuals"]) == 1
    assert [f["well_role"] for f in d4["visuals"][0]["fields"]] == ["VALUE"]


def test_canvas_schematic_tabs_and_active_viewer_link(rs_ui_env) -> None:
    """Canvas có toolbar 5 loại, wireframe trực quan, panel phải có tab, ACTIVE có link Mở Viewer."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis_bar = _ui_visual("V_001", "BAR", [_ui_well("X", cust)])
    vis_tbl = _ui_visual("V_002", "TABLE", [_ui_well("X", cust), _ui_well("Y", measure_id=rev_sum)])
    detail = _ui_detail(bundle, created, [vis_bar, vis_tbl])
    detail["params"] = []

    canvas_dump = _dump(studio.render_canvas_panel(detail, selection={"visual_code": "V_001"}, is_editable=True))
    assert "rs-quick-add-visual" in canvas_dump
    assert "rs-card-wire" in canvas_dump
    # Bar thiếu Y -> hiện gợi ý ngay trên card.
    assert "Giá trị Y" in canvas_dump

    settings_dump = _dump(studio.render_settings_panel(detail, {"visual_code": "V_001"}, is_editable=True))
    assert "rs-settings-tabs" in settings_dump
    assert "Bộ lọc báo cáo" in settings_dump
    assert "Bảng (TABLE)" in settings_dump
    assert "Biểu đồ cột (BAR)" in settings_dump

    active_header = _dump(studio.render_designer_header(detail, is_editable=False))
    assert "rs-open-viewer-btn" in active_header
    assert f"/reports/{int(created['report']['id'])}" in active_header


def test_canvas_field_chips_show_label_and_code_and_reorder(rs_ui_env) -> None:
    """Thành phần cột trong Card Canvas hiển thị dạng chip (đủ label + code) và kéo đổi vị trí được."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg = _ui_field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis_tbl = _ui_visual(
        "V_001",
        "TABLE",
        [
            _ui_well("X", cust, display_order=10),
            _ui_well("X", seg, display_order=20),
            _ui_well("Y", measure_id=rev_sum, display_order=30),
        ],
    )
    detail = _ui_detail(bundle, created, [vis_tbl])
    detail["params"] = []

    canvas = studio.render_canvas_panel(detail, selection={"visual_code": "V_001"}, is_editable=True)
    canvas_dump = _dump(canvas)
    assert "rs-field-chip" in canvas_dump
    # Follow-up 109f mục 5: bỏ nút X trên chip field trong card canvas
    # (gỡ field chỉ ở Data Well panel Thiết lập).
    assert "rs-chip-remove" not in canvas_dump
    # Hiện đủ cả Label (display_name / measure name) lẫn tên field (code).
    assert "Customer Name" in canvas_dump and "CUSTOMER_NAME" in canvas_dump
    assert "Tong doanh thu" in canvas_dump and "REV_SUM" in canvas_dump

    # Kéo đổi vị trí hai cột Dimension X trong cùng Table.
    reordered, ok, err = studio.reorder_visual_field(detail, "V_001", from_idx=0, to_idx=1)
    assert ok is True and err is None
    x_fields = [f for f in reordered["visuals"][0]["fields"] if f["well_role"] == "X"]
    assert [f["field_id"] for f in x_fields] == [seg, cust]
    assert [f["display_order"] for f in reordered["visuals"][0]["fields"]] == [10, 20, 30]

    # Kéo Dimension X sang Measure Y phải bị chặn kèm lý do rõ ràng.
    _, ok_cross, err_cross = studio.reorder_visual_field(detail, "V_001", from_idx=0, to_idx=2)
    assert ok_cross is False and err_cross

    # Xóa chip trực tiếp trên card.
    trimmed, ok_rm = studio.remove_visual_field(reordered, "V_001", idx=0)
    assert ok_rm is True
    assert len(trimmed["visuals"][0]["fields"]) == 2

    # Thanh trạng thái hiển thị status_note dạng text thay vì notification popup.
    bar_dump = _dump(studio.render_status_bar(trimmed, dirty=True, status_note="Đã đổi thứ tự cột trên card."))
    assert "rs-status-note" in bar_dump
    assert "Đã đổi thứ tự cột trên card." in bar_dump


def test_settings_compact_well_chips_and_searchable_table_qualified_params(rs_ui_env) -> None:
    """Data Well dạng chip gọn có popover/collapsible, Bộ lọc báo cáo có searchable và tên bảng.field."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis_tbl = _ui_visual("V_001", "TABLE", [_ui_well("X", cust), _ui_well("Y", measure_id=rev_sum)])
    detail = _ui_detail(bundle, created, [vis_tbl])
    detail["params"] = []

    panel = studio.render_settings_panel(detail, {"visual_code": "V_001"}, is_editable=True)
    panel_dump = _dump(panel)
    assert "rs-well-chip" in panel_dump
    assert "Thêm bộ lọc" in panel_dump
    assert "DIM_CUSTOMER.CUSTOMER_NAME" in panel_dump
    param_selects = [
        n
        for n in _walk_components(panel)
        if isinstance(getattr(n, "id", None), dict) and n.id.get("type") == "rs-param-field"
    ]
    assert len(param_selects) == 1
    assert getattr(param_selects[0], "searchable", False) is True


def test_fields_panel_marks_used_roles_and_toggle_and_filter(rs_ui_env) -> None:
    """Panel trái tô màu + chấm tròn + badge vai trò cho field đang gắn, lọc Đang dùng và bấm toggle gỡ."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg = _ui_field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis_tbl = _ui_visual(
        "V_001",
        "TABLE",
        [_ui_well("X", cust, display_order=10), _ui_well("Y", measure_id=rev_sum, display_order=20)],
    )
    vis_bar = _ui_visual("V_002", "BAR", [_ui_well("X", seg, display_order=10)])
    detail = _ui_detail(bundle, created, [vis_tbl, vis_bar])

    panel = studio.render_fields_panel(
        bundle,
        query="",
        is_editable=True,
        detail=detail,
        selection={"visual_code": "V_001"},
        checked_items=[{"kind": "field", "id": cust}],
    )
    panel_dump = _dump(panel)
    assert "rs-field-active-dim" in panel_dump
    assert "rs-field-active-meas" in panel_dump
    assert "rs-dot-dim" in panel_dump
    assert "rs-dot-meas" in panel_dump
    assert "rs-dot-other" in panel_dump
    assert "Gỡ trường CUSTOMER_NAME khỏi visual" in panel_dump
    assert "Gỡ trường REV_SUM khỏi visual" in panel_dump
    assert "Thêm trường SEGMENT vào visual" in panel_dump

    # Giữ trạng thái checkbox đã tick khi re-render.
    checks = [
        n
        for n in _walk_components(panel)
        if isinstance(getattr(n, "id", None), dict)
        and n.id.get("type") == "rs-field-check"
        and int(n.id.get("id") or 0) == cust
    ]
    assert len(checks) == 1 and getattr(checks[0], "checked", False) is True

    # Chế độ lọc "Đã kéo" (follow-up 109f2 mục 1): chỉ giữ field/measure
    # trong Data Well của visual ĐANG CHỌN (V_001: CUSTOMER_NAME + REV_SUM);
    # SEGMENT chỉ có trong V_002 nên bị lọc ra.
    used_panel = studio.render_fields_panel(
        bundle,
        query="",
        is_editable=True,
        detail=detail,
        selection={"visual_code": "V_001"},
        usage_filter="used",
    )
    used_dump = _dump(used_panel)
    assert "CUSTOMER_NAME" in used_dump
    assert "REV_SUM" in used_dump
    assert "SEGMENT" not in used_dump

    # Chế độ lọc "Chưa kéo": giữ field/measure chưa có trong well của
    # visual đang chọn — SEGMENT (chỉ ở V_002) vẫn hiện.
    unused_panel = studio.render_fields_panel(
        bundle,
        query="",
        is_editable=True,
        detail=detail,
        selection={"visual_code": "V_001"},
        usage_filter="unused",
    )
    unused_dump = _dump(unused_panel)
    assert "CUSTOMER_NAME" not in unused_dump
    assert "REV_SUM" not in unused_dump
    assert "SEGMENT" in unused_dump
    assert "REVENUE" in unused_dump

    # Chế độ chỉ đọc (ACTIVE): giữ màu đánh dấu nhưng nút bị khóa và giữ aria-label Thêm trường.
    ro_panel = studio.render_fields_panel(
        bundle,
        query="",
        is_editable=False,
        detail=detail,
        selection={"visual_code": "V_001"},
    )
    ro_dump = _dump(ro_panel)
    assert "rs-field-active-dim" in ro_dump
    assert "Thêm trường CUSTOMER_NAME vào visual" in ro_dump

    # Toggle: bấm vào field đang dùng -> gỡ khỏi V_001; bấm vào field chưa dùng -> thêm vào V_001.
    removed_detail, rm_msg, rm_sel = studio.toggle_field_with_selection(
        detail, kind="field", field_id=cust, selection={"visual_code": "V_001"}
    )
    assert rm_msg and "Đã gỡ" in rm_msg
    assert rm_sel == {"visual_code": "V_001"}
    assert all(f.get("field_id") != cust for f in removed_detail["visuals"][0]["fields"])

    added_detail, add_msg, add_sel = studio.toggle_field_with_selection(
        removed_detail, kind="field", field_id=seg, selection={"visual_code": "V_001"}
    )
    assert add_msg and "Đã thêm" in add_msg
    assert add_sel == {"visual_code": "V_001"}
    assert any(f.get("field_id") == seg for f in added_detail["visuals"][0]["fields"])


def test_preview_schema_mode_and_configured_params_without_db_query(rs_ui_env) -> None:
    """Xem trước dựng ngay bảng các cột đã chọn (không data) + bộ lọc đã chọn; Nạp dữ liệu thử mới query."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis_tbl = _ui_visual(
        "V_001",
        "TABLE",
        [
            _ui_well("X", cust, display_order=10),
            _ui_well("Y", measure_id=rev_sum, display_order=20),
        ],
    )
    vis_kpi = _ui_visual("V_002", "KPI", [_ui_well("VALUE", measure_id=rev_sum)])
    vis_bar = _ui_visual("V_003", "BAR", [_ui_well("X", cust), _ui_well("Y", measure_id=rev_sum)])
    detail = _ui_detail(bundle, created, [vis_tbl, vis_kpi, vis_bar])
    detail["params"] = [
        {
            "code": "P_CUSTOMER_NAME",
            "label": "Khách hàng",
            "data_type": "STRING",
            "control_type": "TEXT",
            "required": False,
            "default_type": "NONE",
            "default_value": None,
            "grid_span": 6,
            "filter_column": "CUSTOMER_NAME",
            "filter_operator": "LIKE_PREFIX",
            "is_visible": True,
            "lov": None,
        }
    ]

    # 1. Thanh lọc xem trước hiển thị Bộ lọc báo cáo đã chọn + nút Nạp dữ liệu thử, bỏ Trường lọc tự do cũ.
    fbar = studio.render_preview_filter_bar(detail)
    fbar_dump = _dump(fbar)
    assert "Khách hàng" in fbar_dump
    assert "rs-preview-run-btn" in fbar_dump
    assert "Nạp dữ liệu thử" in fbar_dump
    assert "rs-preview-filter-field" not in fbar_dump
    param_inputs = [
        n
        for n in _walk_components(fbar)
        if isinstance(getattr(n, "id", None), dict) and n.id.get("type") == "rs-preview-param"
    ]
    assert len(param_inputs) == 1

    # Khi chưa có bộ lọc báo cáo: vẫn hiện thông báo gọn + nút Nạp dữ liệu thử.
    detail_no_param = dict(detail, params=[])
    empty_fbar_dump = _dump(studio.render_preview_filter_bar(detail_no_param))
    assert "rs-preview-run-btn" in empty_fbar_dump
    assert "Chưa có bộ lọc báo cáo" in empty_fbar_dump

    # 2. Canvas Preview mặc định (previews=None): dựng TABLE với cột đã chọn + 0 data, không loading Skeleton.
    canvas = studio.render_canvas_panel(detail, preview_mode=True, previews=None)
    grids = _ui_find_all(canvas, "AgGrid")
    assert len(grids) == 1
    assert [c["field"] for c in grids[0].columnDefs] == ["CUSTOMER_NAME", "REV_SUM"]
    assert grids[0].rowData == []
    assert len(_ui_find_all(canvas, "Skeleton")) == 0
    canvas_dump = _dump(canvas)
    assert "Customer Name" in canvas_dump and "REV_SUM" in canvas_dump
    assert "—" in canvas_dump

    # 3. Khi bấm Nạp dữ liệu thử -> convert giá trị rs-preview-param thành QueryFilter của Studio.
    qfilters = studio.preview_filters_from_inputs(
        detail,
        ["Cong ty A"],
        [{"type": "rs-preview-param", "index": "P_CUSTOMER_NAME"}],
    )
    assert qfilters == [{"field_id": cust, "operator": "LIKE_PREFIX", "value": "Cong ty A"}]


# ─── Follow-up 109f (01/12/2026) ─────────────────────────────────────────────


def test_new_visual_defaults_full_width(rs_ui_env) -> None:
    """Mục 1: visual mới tạo mặc định full width 12/12 (mọi loại)."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    detail = _ui_detail(bundle, created, [])
    for vtype in ("TABLE", "BAR", "LINE", "KPI", "MATRIX"):
        new_detail, _msg = studio.add_empty_visual_to_draft(detail, vtype)
        assert new_detail["visuals"][-1]["grid_span"] == 12, vtype


def test_fields_usage_options_counts(rs_ui_env) -> None:
    """Mục 2: switch 3 nấc có đủ nhãn + số lượng theo Data Well mọi visual."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg = _ui_field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis_tbl = _ui_visual(
        "V_001",
        "TABLE",
        [_ui_well("X", cust, display_order=10), _ui_well("Y", measure_id=rev_sum, display_order=20)],
    )
    vis_bar = _ui_visual("V_002", "BAR", [_ui_well("X", seg, display_order=10)])
    detail = _ui_detail(bundle, created, [vis_tbl, vis_bar])

    options = studio.fields_usage_options(detail, bundle)
    assert [o["value"] for o in options] == ["all", "used", "unused"]
    labels = {o["value"]: o["label"] for o in options}
    assert labels["all"].startswith("Tất cả (")
    assert labels["used"] == "Đã kéo (3)"
    assert labels["unused"].startswith("Chưa kéo (")
    total = int(labels["all"].split("(")[1].rstrip(")"))
    used = int(labels["used"].split("(")[1].rstrip(")"))
    unused = int(labels["unused"].split("(")[1].rstrip(")"))
    assert total == used + unused and total > used > 0


def test_fields_usage_options_counts_per_selected_visual(rs_ui_env) -> None:
    """Follow-up 109f2 mục 1: số đếm "Đã kéo" tính theo visual ĐANG CHỌN.

    V_001 (Table) có 2 well, V_002 (Bar) có 1 well; hợp cả 2 là 3.
    Chưa chọn visual nào thì giữ nghĩa cũ (hợp mọi visual) để panel không
    rỗng bất ngờ.
    """
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg = _ui_field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis_tbl = _ui_visual(
        "V_001",
        "TABLE",
        [_ui_well("X", cust, display_order=10), _ui_well("Y", measure_id=rev_sum, display_order=20)],
    )
    vis_bar = _ui_visual("V_002", "BAR", [_ui_well("X", seg, display_order=10)])
    detail = _ui_detail(bundle, created, [vis_tbl, vis_bar])

    def _labels(selection: dict[str, Any] | None) -> dict[str, str]:
        return {o["value"]: o["label"] for o in studio.fields_usage_options(detail, bundle, selection)}

    assert _labels({"visual_code": "V_001"})["used"] == "Đã kéo (2)"
    assert _labels({"visual_code": "V_002"})["used"] == "Đã kéo (1)"
    assert _labels({"visual_code": "V_001"})["unused"].startswith("Chưa kéo (")
    assert _labels(None)["used"] == "Đã kéo (3)"


def test_well_chip_x_vertically_centered() -> None:
    """Mục 3: nút X trên chip Data Well căn giữa dọc (CSS .rs-well-chip)."""
    root = Path(__file__).resolve().parent.parent.parent
    css = (root / "app" / "ui" / "assets" / "custom.css").read_text(encoding="utf-8")
    block = css.split(".rs-well-chip")[1].split("}")[0]
    assert "align-items: center" in block


def test_designer_header_shows_attach_hint(rs_ui_env) -> None:
    """Mục 4: dòng 'Đang gắn vào...' nằm trong header, sau badge trạng thái."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis = _ui_visual("V_001", "TABLE", [_ui_well("X", cust), _ui_well("Y", measure_id=rev_sum)])
    detail = _ui_detail(bundle, created, [vis])

    header = studio.render_designer_header(
        detail, is_editable=True, selection={"visual_code": "V_001"}
    )
    dump = _dump(header)
    assert "rs-header-hint" in dump
    assert "Đang gắn vào: V_001" in dump

    header_none = studio.render_designer_header(detail, is_editable=True, selection=None)
    assert "Chưa chọn visual" in _dump(header_none)


def test_studio_visual_sql_returns_compiled_sql(rs_ui_env) -> None:
    """Mục 6: SQL tự sinh của visual — chủ báo cáo (TEMPLATE_OWNER, không
    ADMIN) vẫn xem được; chỉ trả TÊN bind, không lộ giá trị."""
    from app.services.report_studio import get_studio_visual_sql

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis = _ui_visual(
        "V_001", "BAR", [_ui_well("X", cust), _ui_well("Y", measure_id=rev_sum)]
    )
    res = get_studio_visual_sql(
        _owner(), int(created["version"]["id"]), "V_001", visual=vis
    )
    assert res.ok, res.message
    data = res.data
    assert "SELECT" in str(data["sql"]).upper()
    assert "FACT_SALES" in str(data["sql"]).upper()
    assert isinstance(data["binds"], list)
    assert all(isinstance(b, str) for b in data["binds"])
    assert "values" not in data
    assert str(data["sql"]) not in ("", None)


def test_studio_visual_sql_incomplete_visual_reports_reason(rs_ui_env) -> None:
    """Mục 6: visual chưa đủ field (BAR thiếu Giá trị Y) thì trả lý do
    thay vì SQL — UI hiện lý do đó trong modal."""
    from app.services.report_studio import get_studio_visual_sql

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    vis = _ui_visual("V_001", "BAR", [_ui_well("X", cust)])
    res = get_studio_visual_sql(
        _owner(), int(created["version"]["id"]), "V_001", visual=vis
    )
    assert not res.ok
    assert res.message


def _ui_report_params(bundle) -> list[dict[str, Any]]:
    """3 bộ lọc báo cáo như /report-studio/16 thật + 1 param cột không khớp."""
    return [
        {
            "code": "P_ORG_CODE", "label": "Org Code", "data_type": "STRING",
            "control_type": "TEXT", "filter_column": "ORG_CODE",
            "filter_operator": "=", "is_visible": True,
        },
        {
            "code": "P_FROM", "label": "Từ ngày", "data_type": "DATE",
            "control_type": "DATE", "filter_column": "SALE_DAY",
            "filter_operator": ">=", "is_visible": True,
        },
        {
            "code": "P_TO", "label": "Đến ngày", "data_type": "DATE",
            "control_type": "DATE", "filter_column": "SALE_DAY",
            "filter_operator": "<=", "is_visible": True,
        },
        {
            "code": "P_NOPE", "label": "Không có", "data_type": "STRING",
            "control_type": "TEXT", "filter_column": "DATE_VALUE",
            "filter_operator": "=", "is_visible": True,
        },
    ]


def test_report_param_placeholder_filters(rs_ui_env) -> None:
    """Follow-up 109f2 mục 2: dựng filter báo cáo từ params với giá trị
    placeholder theo kiểu dữ liệu; param có filter_column không khớp field
    trong model thì bị bỏ qua và ghi vào skipped."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    org = _ui_field_id(bundle, "DIM_CUSTOMER", "ORG_CODE")
    day = _ui_field_id(bundle, "FACT_SALES", "SALE_DAY")
    detail = _ui_detail(bundle, created, [])
    detail["params"] = _ui_report_params(bundle)
    filters, skipped = studio.report_param_placeholder_filters(detail)
    assert [f["operator"] for f in filters] == ["=", ">=", "<="]
    assert {f["field_id"] for f in filters} == {org, day}
    assert skipped == ["P_NOPE"]
    assert studio.report_param_placeholder_filters({**detail, "params": []}) == ([], [])


def test_preview_canvas_no_alert_before_fetch(rs_ui_env) -> None:
    """Chế độ Xem trước không hiện alert 'Chế độ xem trước' và 'Kết quả đã bị cắt ngắn'."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis = _ui_visual(
        "V_001", "TABLE", [_ui_well("X", cust), _ui_well("Y", measure_id=rev_sum)]
    )
    detail = _ui_detail(bundle, created, [vis])

    before = _dump(studio.render_canvas_panel(detail, preview_mode=True, previews=None))
    assert "Đang xem cấu trúc bảng" not in before
    assert "Chế độ xem trước" not in before

    after = _dump(
        studio.render_canvas_panel(
            detail,
            preview_mode=True,
            previews={
                "fetched": True,
                "results": {
                    "V_001": {
                        "state": "data",
                        "data": {
                            "columns": [{"field": "CUSTOMER_NAME", "label": "Khách hàng", "data_type": "STRING"}],
                            "rows": [{"CUSTOMER_NAME": "A"}],
                            "row_count": 1,
                            "truncated": True,
                        },
                    }
                },
            },
        )
    )
    assert "Chế độ xem trước" not in after
    assert "Kết quả đã bị cắt ngắn" not in after


def test_preview_progress_bar_hidden_by_default(rs_ui_env) -> None:
    """Follow-up 109f2 mục 3b: thanh progress "Đang nạp dữ liệu thử" có sẵn
    trong layout, mặc định ẩn, dùng Progress chạy động của DMC."""
    import app.ui.pages.report_studio as studio

    wrap = studio.render_preview_progress()
    assert getattr(wrap, "id", None) == "rs-preview-progress-wrap"
    assert (getattr(wrap, "style", None) or {}).get("display") == "none"
    dump = _dump(wrap)
    assert "Đang nạp dữ liệu thử" in dump
    bars = _ui_find_all(wrap, "Progress")
    assert len(bars) == 1
    assert getattr(bars[0], "animated", False) is True


def test_preview_loading_hide_callback(rs_ui_env, monkeypatch) -> None:
    """Follow-up 109f2 mục 3b: khi preview-data-store có dữ liệu mới thì
    thanh progress ẩn đi (callback ẩn chạy sau khi fetch xong)."""
    import app.ui.pages.report_studio as studio

    assert studio.handle_preview_loading_hide({"seq": 1, "fetched": True, "results": {}}) == {
        "display": "none"
    }


def test_designer_panels_have_collapse_toggles(rs_ui_env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Follow-up 109f2 mục 4: mỗi panel bên có nút thu gọn + Store trạng thái
    ẩn/hiện trong layout Designer."""
    import app.ui.pages.report_studio as studio

    _, _, _, _, created = rs_ui_env
    monkeypatch.setattr(studio, "get_current_ctx", _owner)
    dump = _dump(studio.layout(report_id=str(created["report"]["id"])))
    assert "rs-panels-store" in dump
    assert "rs-fields-collapse-btn" in dump
    assert "rs-settings-collapse-btn" in dump


def test_panel_title_row_has_no_inline_display(rs_ui_env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Hồi quy (live check 109f2): hàng tiêu đề panel (.rs-panel-title)
    KHÔNG được mang inline display — inline thắng CSS nên rule ẩn
    `.rs-panel-collapsed .rs-panel-title { display: none; }` không có tác
    dụng, chữ tiêu đề vẫn rò ra dải hẹp khi thu gọn."""
    import app.ui.pages.report_studio as studio

    _, _, _, _, created = rs_ui_env
    monkeypatch.setattr(studio, "get_current_ctx", _owner)
    layout = studio.layout(report_id=str(created["report"]["id"]))
    titles = [
        node
        for node in _walk_components(layout)
        if getattr(node, "className", None) == "rs-panel-title"
    ]
    assert len(titles) == 2, f"can 2 hang tieu de panel, thay {len(titles)}"
    for node in titles:
        style = getattr(node, "style", None) or {}
        assert "display" not in style, f"hang tieu de con inline display: {style!r}"


def test_panels_toggle_collapses_independently(monkeypatch) -> None:
    """Follow-up 109f2 mục 4: bấm thu gọn panel trái thì chỉ panel trái thu
    lại (class rs-panel-collapsed), icon đổi chiều; bấm lại thì mở ra.
    Panel phải độc lập."""
    import dash

    import app.ui.pages.report_studio as studio

    class _FakeCtx:
        triggered_id = "rs-fields-collapse-btn"

    monkeypatch.setattr(dash, "callback_context", _FakeCtx())
    store, f_cls, s_cls, f_icon, _s_icon = studio.handle_panels_toggle(
        1, None, {"fields_collapsed": False, "settings_collapsed": False}
    )
    assert store == {"fields_collapsed": True, "settings_collapsed": False}
    assert "rs-panel-collapsed" in f_cls
    assert "rs-panel-collapsed" not in s_cls
    assert "chevrons-right" in _dump(f_icon)
    store2, f_cls2, _s_cls2, f_icon2, _s_icon2 = studio.handle_panels_toggle(
        2, None, store
    )
    assert store2 == {"fields_collapsed": False, "settings_collapsed": False}
    assert "rs-panel-collapsed" not in f_cls2
    assert "chevrons-left" in _dump(f_icon2)


def test_panels_collapsed_css() -> None:
    """Follow-up 109f2 mục 4: class .rs-panel-collapsed thu panel còn dải hẹp
    36px và ẩn tiêu đề + nội dung, chỉ chừa nút toggle."""
    root = Path(__file__).resolve().parent.parent.parent
    css = (root / "app" / "ui" / "assets" / "custom.css").read_text(encoding="utf-8")
    assert ".rs-panel-collapsed" in css
    assert "36px" in css.split(".rs-panel-collapsed", 1)[1].split("}", 1)[0]
    assert ".rs-panel-collapsed .rs-panel-title" in css


def test_studio_visual_sql_with_extra_filters(rs_ui_env) -> None:
    """Follow-up 109f2 mục 2: get_studio_visual_sql với extra_filters (bộ lọc
    báo cáo) thì SQL có WHERE + tên bind, không lộ giá trị literal."""
    from app.services.report_studio import get_studio_visual_sql

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg = _ui_field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis = _ui_visual(
        "V_001", "BAR", [_ui_well("X", cust), _ui_well("Y", measure_id=rev_sum)]
    )
    res = get_studio_visual_sql(
        _owner(),
        int(created["version"]["id"]),
        "V_001",
        visual=vis,
        extra_filters=[{"field_id": seg, "operator": "=", "value": "VIP"}],
    )
    assert res.ok, res.message
    sql = str(res.data["sql"])
    assert "WHERE" in sql.upper()
    assert ":b0" in sql
    assert "VIP" not in sql


def test_visual_sql_modal_includes_report_filters(rs_ui_env, monkeypatch) -> None:
    """Follow-up 109f2 mục 2: modal SQL kèm WHERE của bộ lọc báo cáo (chỉ tên
    bind, không lộ giá trị placeholder) + ghi chú param bị bỏ qua."""
    import dash

    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis = _ui_visual(
        "V_001", "BAR", [_ui_well("X", cust), _ui_well("Y", measure_id=rev_sum)]
    )
    detail = _ui_detail(bundle, created, [vis])
    detail["params"] = _ui_report_params(bundle)

    class _FakeCtx:
        triggered_id = {"type": "rs-visual-sql-btn", "code": "V_001"}

    monkeypatch.setattr(studio, "get_current_ctx", _owner)
    monkeypatch.setattr(dash, "callback_context", _FakeCtx())
    opened, _title, body = studio.handle_visual_sql([1], None, detail)
    assert opened is True
    dump = _dump(body)
    assert "WHERE" in dump.upper()
    assert "ORG_CODE" in dump
    assert "SALE_DAY" in dump
    assert "DATE_VALUE" in dump
    assert "VIP" not in dump
    assert "2000-01-01" not in dump
    assert "__RS_PARAM__" not in dump


def test_draft_roundtrips_visual_with_nonempty_config(rs_ui_env) -> None:
    """Hồi quy (phát hiện khi kiểm chứng live 109f): visual có config không
    rỗng (vd filter SEGMENT = VIP) phải đọc lại được qua get_studio_draft.

    CONFIG_JSON là kiểu JsonText (tự parse dict khi đọc) nên _visual_dict
    không được json.loads() lại giá trị đã parse — trước fix, Designer vỡ
    hoàn toàn (service_internal_error) khi mở báo cáo có visual như vậy.
    """
    from app.services.report_studio import (
        get_studio_draft,
        open_or_create_studio_draft,
        save_studio_draft,
    )

    _, _, _, bundle, created = rs_ui_env
    report_id = int(created["report"]["id"])
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg = _ui_field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    rev = _ui_measure_id(bundle, "REV_SUM")
    vis = _ui_visual(
        "V_001",
        "BAR",
        [_ui_well("X", cust), _ui_well("Y", None, rev), _ui_well("SERIES", seg)],
        config={"filters": [{"field_id": seg, "operator": "=", "value": "VIP"}]},
    )
    opened = open_or_create_studio_draft(_owner(), report_id)
    assert opened.ok, opened.message
    vid = int(opened.data["version"]["id"])
    rv = int(opened.data["version"]["row_version"])
    assert save_studio_draft(_owner(), vid, {"row_version": rv, "visuals": [vis]}).ok
    reloaded = get_studio_draft(_owner(), vid)
    assert reloaded.ok, reloaded.message
    assert reloaded.data["visuals"][0]["config"] == {
        "filters": [{"field_id": seg, "operator": "=", "value": "VIP"}]
    }


def test_canvas_card_has_sql_button_outside_clickable(rs_ui_env) -> None:
    """Mục 6: mỗi card canvas có nút SQL trên header, KHÔNG nằm trong div
    clickable chọn visual (tránh bubble như Bước 6)."""
    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    visuals = [
        _ui_visual("V_001", "TABLE", [_ui_well("X", cust), _ui_well("Y", rev_sum)]),
    ]
    detail = _ui_detail(bundle, created, visuals)
    canvas = studio.render_canvas_panel(detail)
    for node in _walk_components(canvas):
        node_id = getattr(node, "id", None)
        if isinstance(node_id, dict) and node_id.get("type") == "rs-visual-card":
            for desc in _walk_components(node):
                desc_id = getattr(desc, "id", None)
                assert not (
                    isinstance(desc_id, dict) and desc_id.get("type") == "rs-visual-sql-btn"
                ), "Nút SQL còn nằm trong div clickable của card"
            break
    else:
        raise AssertionError("Không tìm thấy div clickable rs-visual-card")
    assert "rs-visual-sql-btn" in _dump(canvas)


def test_sql_modal_component() -> None:
    """Mục 6: modal SQL có đủ id để callback mở/đóng và nút Sao chép."""
    import app.ui.pages.report_studio as studio

    dump = _dump(studio.render_sql_modal())
    assert "rs-sql-modal" in dump
    assert "rs-sql-modal-content" in dump
    assert "rs-sql-copy" in dump
    assert "rs-sql-code" in dump
    # DMC tự sinh id "-body"/"-title" từ id Modal nên div nội dung KHÔNG
    # được dùng lại "rs-sql-modal-body" (trùng id DOM, check live 109f2 bắt).
    assert "rs-sql-modal-body" not in dump
    assert "rs-sql-modal-title-text" in dump


def test_well_chip_exposes_label_and_alignment_and_roundtrips(rs_ui_env) -> None:
    """Bước 5 task 113: chip trong Data Well của Studio có Tiêu đề cột (rs-well-label) và Canh lề (rs-well-align) và lưu tròn qua DB."""
    import app.ui.pages.report_studio as studio
    from app.services.report_studio import get_studio_draft, open_or_create_studio_draft, save_studio_draft

    _, _, _, bundle, created = rs_ui_env
    report_id = int(created["report"]["id"])
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev = _ui_measure_id(bundle, "REV_SUM")
    vis = _ui_visual(
        "V_001",
        "TABLE",
        [
            _ui_well("X", cust, label_override="Khách hàng A", alignment="CENTER"),
            _ui_well("Y", None, rev, label_override="Tổng DT", alignment="LEFT"),
        ],
    )
    detail = _ui_detail(bundle, created, [vis])
    panel_selected = studio.render_settings_panel(detail, {"visual_code": "V_001"})
    dump = _dump(panel_selected)
    assert "rs-well-label" in dump
    assert "rs-well-align" in dump

    opened = open_or_create_studio_draft(_owner(), report_id)
    assert opened.ok, opened.message
    vid = int(opened.data["version"]["id"])
    rv = int(opened.data["version"]["row_version"])
    saved = save_studio_draft(_owner(), vid, {"row_version": rv, "visuals": [vis]})
    assert saved.ok, saved.message
    reloaded = get_studio_draft(_owner(), vid)
    assert reloaded.ok, reloaded.message
    f_x, f_y = reloaded.data["visuals"][0]["fields"]
    assert f_x["label_override"] == "Khách hàng A"
    assert f_x["alignment"] == "CENTER"
    assert f_y["label_override"] == "Tổng DT"
    assert f_y["alignment"] == "LEFT"


def test_handle_save_draft_shows_notification_never_opens_modal_even_on_stale(
    rs_ui_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bấm Lưu nháp chỉ hiện notification (kể cả khi STALE_DATA), không mở modal."""
    import app.ui.pages.report_studio as studio
    from app.services.report_studio import open_or_create_studio_draft

    _, _, _, bundle, created = rs_ui_env
    report_id = int(created["report"]["id"])
    opened = open_or_create_studio_draft(_owner(), report_id)
    assert opened.ok, opened.message
    detail = opened.data
    monkeypatch.setattr(studio, "get_current_ctx", _owner)

    # 1. Lưu hợp lệ -> notification thành công, không mở modal, tắt loading
    out_ok = studio.handle_save_draft(1, detail, None, [], [], [])
    assert out_ok[3][0]["color"] == "teal"
    assert "Đã lưu bản nháp" in out_ok[3][0]["message"]
    assert out_ok[4] is False
    assert out_ok[7] is False

    # 2. Gọi lại với row_version cũ (STALE_DATA) -> vẫn chỉ notification lỗi, KHÔNG mở rs-stale-modal
    out_stale = studio.handle_save_draft(2, detail, None, [], [], [])
    assert out_stale[3][0]["color"] == "red"
    assert out_stale[4] is False
    assert out_stale[7] is False


def test_render_semantic_visual_extended_charts_light_and_dark() -> None:
    """Task 114 Bước 3: render PIE, DONUT, TREEMAP, AREA, COMBO và BAR (stack/horizontal)."""
    from dash import dcc

    from app.ui.components.semantic_visuals import render_semantic_visual

    def _find_graph(node):
        if isinstance(node, dcc.Graph):
            return node
        children = getattr(node, "children", None)
        if isinstance(children, (list, tuple)):
            for c in children:
                g = _find_graph(c)
                if g is not None:
                    return g
        elif children is not None:
            return _find_graph(children)
        return None

    preview_xy = {
        "columns": [
            {"name": "CAT", "label": "Danh mục", "well_role": "X"},
            {"name": "AMT", "label": "Doanh thu", "well_role": "Y"},
        ],
        "rows": [{"CAT": "A", "AMT": 100}, {"CAT": "B", "AMT": 200}],
        "row_count": 2,
    }

    # PIE & DONUT
    g_pie = _find_graph(
        render_semantic_visual({"code": "V_PIE", "visual_type": "PIE", "config": {"show_percent": True}}, preview_xy)
    )
    assert g_pie is not None
    assert g_pie.figure["data"][0]["type"] == "pie"
    assert g_pie.figure["data"][0]["hole"] == 0

    g_donut = _find_graph(
        render_semantic_visual({"code": "V_DON", "visual_type": "DONUT", "config": {}}, preview_xy, dark_mode=True)
    )
    assert g_donut is not None
    assert g_donut.figure["data"][0]["type"] == "pie"
    assert g_donut.figure["data"][0]["hole"] > 0
    assert g_donut.figure["layout"]["paper_bgcolor"] == "#1A1B1E"

    # TREEMAP (2 cấp X)
    preview_tree = {
        "columns": [
            {"name": "GRP", "label": "Nhóm", "well_role": "X"},
            {"name": "CAT", "label": "Danh mục", "well_role": "X"},
            {"name": "AMT", "label": "Doanh thu", "well_role": "Y"},
        ],
        "rows": [
            {"GRP": "G1", "CAT": "A", "AMT": 100},
            {"GRP": "G1", "CAT": "B", "AMT": 200},
        ],
        "row_count": 2,
    }
    g_tree = _find_graph(render_semantic_visual({"code": "V_TREE", "visual_type": "TREEMAP"}, preview_tree))
    assert g_tree is not None
    assert g_tree.figure["data"][0]["type"] == "treemap"
    assert len(g_tree.figure["data"][0]["labels"]) >= 2

    # AREA (stacked)
    g_area = _find_graph(
        render_semantic_visual({"code": "V_AREA", "visual_type": "AREA", "config": {"stacked": True}}, preview_xy)
    )
    assert g_area is not None
    assert g_area.figure["data"][0]["type"] == "scatter"
    assert g_area.figure["data"][0]["stackgroup"] == "one"

    # COMBO (BAR Y + LINE Y2)
    preview_combo = {
        "columns": [
            {"name": "CAT", "label": "Danh mục", "well_role": "X"},
            {"name": "AMT", "label": "Doanh thu", "well_role": "Y"},
            {"name": "CNT", "label": "Số lượng", "well_role": "Y2"},
        ],
        "rows": [{"CAT": "A", "AMT": 100, "CNT": 5}, {"CAT": "B", "AMT": 200, "CNT": 8}],
        "row_count": 2,
    }
    g_combo = _find_graph(render_semantic_visual({"code": "V_COMBO", "visual_type": "COMBO"}, preview_combo))
    assert g_combo is not None
    assert g_combo.figure["data"][0]["type"] == "bar"
    assert g_combo.figure["data"][1]["type"] == "scatter"
    assert g_combo.figure["data"][1]["yaxis"] == "y2"
    assert g_combo.figure["layout"]["yaxis2"]["overlaying"] == "y"

    # BAR stacked + horizontal
    g_bar_h = _find_graph(
        render_semantic_visual(
            {"code": "V_BAR", "visual_type": "BAR", "config": {"bar_mode": "stack", "orientation": "h"}},
            preview_xy,
        )
    )
    assert g_bar_h is not None
    assert g_bar_h.figure["data"][0]["orientation"] == "h"
    assert g_bar_h.figure["layout"]["barmode"] == "stack"

    # Schema preview state cho các loại mới
    for vt in ("PIE", "DONUT", "TREEMAP", "AREA", "COMBO"):
        cols = preview_combo["columns"] if vt == "COMBO" else preview_xy["columns"]
        schema_node = render_semantic_visual({"code": f"S_{vt}", "visual_type": vt}, {"columns": cols, "rows": []}, state="schema")
        assert _find_graph(schema_node) is not None


def test_designer_extended_chart_types_wells_and_config(rs_ui_env) -> None:
    """Task 114 Bước 4: Designer hỗ trợ PIE/DONUT/TREEMAP/AREA/COMBO, well Y2 và config nhanh."""
    import app.ui.pages.report_studio as studio
    from app.services.report_studio import open_or_create_studio_draft

    _, _, _, bundle, created = rs_ui_env
    for vt in ("PIE", "DONUT", "TREEMAP", "AREA", "COMBO"):
        assert vt in studio._VISUAL_TYPE_ORDER
        assert vt in studio._VISUAL_TYPE_META
        assert vt in studio._VISUAL_WELLS_UI

    opened = open_or_create_studio_draft(_owner(), int(created["report"]["id"]))
    assert opened.ok
    detail = opened.data

    # Thêm visual COMBO và gắn X, Y, Y2
    detail, combo_code = studio.add_empty_visual_to_draft(detail, "COMBO")
    vis_dims = [
        int(f["id"])
        for t in bundle["tables"]
        for f in t["fields"]
        if f.get("is_visible") and str(f.get("data_type") or "").upper() == "STRING"
    ]
    meas_id = int(bundle["measures"][0]["id"])
    num_fields = [
        int(f["id"])
        for t in bundle["tables"]
        for f in t["fields"]
        if f.get("is_visible") and str(f.get("data_type") or "").upper() == "NUMBER"
    ]
    detail, err1 = studio.apply_field_drop(
        detail, kind="field", field_id=vis_dims[0], visual_code=combo_code, well_role="X"
    )
    assert err1 is None
    detail, err2 = studio.apply_field_drop(
        detail, kind="measure", field_id=meas_id, visual_code=combo_code, well_role="Y"
    )
    assert err2 is None
    detail, err3 = studio.apply_field_drop(
        detail, kind="field", field_id=num_fields[0], visual_code=combo_code, well_role="Y2"
    )
    assert err3 is None

    # Remap từ BAR -> PIE giữ X và Y
    bar_vis = {
        "code": "V_B",
        "title": "Bar",
        "visual_type": "BAR",
        "fields": [
            {"well_role": "X", "field_id": vis_dims[0], "aggregation": "NONE"},
            {"well_role": "Y", "measure_id": meas_id, "aggregation": "NONE"},
        ],
    }
    kept, dropped = studio.remap_visual_fields(bar_vis, "PIE", bundle)
    assert len(kept) == 2 and dropped == []

    # Settings panel hiển thị control cấu hình cho BAR / AREA / PIE
    detail, bar_code = studio.add_empty_visual_to_draft(detail, "BAR")
    panel_bar = studio.render_settings_panel(detail, {"visual_code": bar_code})
    assert "rs-cfg-bar-mode" in str(panel_bar)
    assert "rs-cfg-bar-orient" in str(panel_bar)


def test_handle_validate_shows_notification_never_opens_drawer(
    rs_ui_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bấm Kiểm tra chỉ hiện notification, không mở drawer/modal."""
    import app.ui.pages.report_studio as studio
    from app.services.report_studio import open_or_create_studio_draft

    _, _, _, _, created = rs_ui_env
    opened = open_or_create_studio_draft(_owner(), int(created["report"]["id"]))
    assert opened.ok
    detail = opened.data
    monkeypatch.setattr(studio, "get_current_ctx", _owner)

    drawer_open, _body, _nd, _sts, _dirty, notif = studio.handle_validate(1, detail, False)
    assert drawer_open is False
    assert isinstance(notif, list) and len(notif) == 1
    assert notif[0]["color"] in ("teal", "red")


def test_sync_studio_draft_model_upgrades_and_remaps_visuals_and_filters(
    rs_ui_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Khi Semantic Model phát hành phiên bản mới (thêm bảng/cột/measure, ẩn cột cũ),
    nút Đồng bộ Model nâng cấp bản nháp báo cáo sang version ACTIVE mới, remap field_id/measure_id
    và bộ lọc visual, giữ nguyên cả visual đang dựng dở."""
    import app.ui.pages.report_studio as studio
    from app.services.report_studio import (
        get_studio_draft,
        open_or_create_studio_draft,
        save_studio_draft,
        sync_studio_draft_model,
    )
    from app.services.semantic_model import (
        add_table_to_draft,
        get_model_version_detail,
        open_or_create_draft,
        update_field_props,
        update_table_props,
        upsert_measure,
    )
    from app.services.semantic_model_validate import publish_model_version, upsert_relationship

    engine, ds_id, _ver_id, bundle_v1, created = rs_ui_env
    # Tạo thêm bảng mới DIM_CHANNEL trên nguồn SQLite để nạp vào Model v2
    with engine.connect() as conn:
        src_path = conn.execute(
            text("SELECT FILE_PATH FROM RECON_DATA_SOURCE WHERE ID = :id"), {"id": ds_id}
        ).scalar_one()
    src_eng = create_engine(f"sqlite:///{Path(src_path).as_posix()}")
    with src_eng.begin() as sconn:
        sconn.execute(
            text("CREATE TABLE DIM_CHANNEL (CHANNEL_CODE TEXT PRIMARY KEY, CHANNEL_NAME TEXT NOT NULL)")
        )
        sconn.execute(text("ALTER TABLE FACT_SALES ADD COLUMN CHANNEL_CODE TEXT"))
    src_eng.dispose()
    invalidate_catalog_cache()

    report_id = int(created["report"]["id"])
    opened = open_or_create_studio_draft(_owner(), report_id)
    assert opened.ok
    vid = int(opened.data["version"]["id"])
    rv = int(opened.data["version"]["row_version"])
    cust_v1 = _ui_field_id(bundle_v1, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg_v1 = _ui_field_id(bundle_v1, "DIM_CUSTOMER", "SEGMENT")
    rev_v1 = _ui_measure_id(bundle_v1, "REV_SUM")
    vis_saved = _ui_visual(
        "V_001",
        "TABLE",
        [_ui_well("X", cust_v1, label_override="Tên KH"), _ui_well("X", seg_v1), _ui_well("Y", None, rev_v1)],
        config={"filters": [{"field_id": seg_v1, "operator": "=", "value": "VIP"}, {"field_id": cust_v1, "operator": "=", "value": "A"}]},
    )
    assert save_studio_draft(_owner(), vid, {"row_version": rv, "visuals": [vis_saved]}).ok

    # Nâng cấp Model lên v2 ACTIVE: thêm DIM_CHANNEL, ẩn SEGMENT, thêm measure QTY_SUM
    model_id = int(bundle_v1["model"]["id"])
    m_draft = open_or_create_draft(_owner(), model_id)
    assert m_draft.ok
    m_v2_id = int(m_draft.data["version"]["id"])
    add_ch = add_table_to_draft(_owner(), m_v2_id, {"source_object": "DIM_CHANNEL"})
    assert add_ch.ok, add_ch.message
    assert update_table_props(_owner(), int(add_ch.data["id"]), {"table_role": "DIMENSION"}).ok
    detail_m2 = get_model_version_detail(_owner(), m_v2_id).data
    fact_m2 = next(t for t in detail_m2["tables"] if t["alias"] == "FACT_SALES")
    cust_m2_tbl = next(t for t in detail_m2["tables"] if t["alias"] == "DIM_CUSTOMER")
    assert upsert_relationship(
        _owner(),
        m_v2_id,
        {
            "name": "CUST_CHANNEL",
            "from_table_id": int(cust_m2_tbl["id"]),
            "from_column": "ORG_CODE",
            "to_table_id": int(add_ch.data["id"]),
            "to_column": "CHANNEL_CODE",
            "cardinality": "MANY_TO_ONE",
            "join_type": "LEFT_OUTER",
        },
    ).ok
    seg_m2 = _ui_field_id(detail_m2, "DIM_CUSTOMER", "SEGMENT")
    qty_m2 = _ui_field_id(detail_m2, "FACT_SALES", "QTY")
    assert update_field_props(_owner(), seg_m2, {"is_visible": False}).ok
    assert upsert_measure(
        _owner(),
        m_v2_id,
        {
            "code": "QTY_SUM",
            "name": "Tổng số lượng",
            "table_id": int(fact_m2["id"]),
            "measure_type": "SIMPLE",
            "base_field_id": qty_m2,
            "aggregation": "SUM",
        },
    ).ok
    pub2 = publish_model_version(_owner(), m_v2_id, {"change_note": "Model v2 thêm DIM_CHANNEL"})
    assert pub2.ok, pub2.message

    # Viewer không có quyền đồng bộ
    denied = sync_studio_draft_model(_viewer(), vid)
    assert not denied.ok

    # Trước khi sync: nút đồng bộ báo có bản mới v1 -> v2
    stale_draft = get_studio_draft(_owner(), vid).data
    sync_ctrl_dump = _dump(studio.render_sync_model_control(stale_draft, is_editable=True))
    assert "rs-sync-model-btn" in sync_ctrl_dump
    assert "v2" in sync_ctrl_dump

    # Giả lập trên Canvas đang có thêm 1 visual BAR dựng dở (chỉ mới gắn X=cust_v1, chưa có Y)
    unsaved_bar = _ui_visual("V_002", "BAR", [_ui_well("X", cust_v1)], display_order=20)
    stale_draft["visuals"] = [*stale_draft["visuals"], unsaved_bar]

    monkeypatch.setattr(studio, "get_current_ctx", _owner)
    synced_res = sync_studio_draft_model(
        _owner(),
        vid,
        {
            "row_version": stale_draft["version"]["row_version"],
            "visuals": [studio._visual_payload_from_store(v) for v in stale_draft["visuals"]],
        },
    )
    assert synced_res.ok, synced_res.message
    sdata = synced_res.data
    assert sdata["upgraded"] is True
    assert int(sdata["detail"]["version"]["model_version_id"]) == m_v2_id
    assert any("SEGMENT" in d for d in sdata["dropped_fields"])
    assert sdata["added_fields_count"] >= 2

    new_bundle = sdata["detail"]["model"]
    cust_v2 = _ui_field_id(new_bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_v2 = _ui_measure_id(new_bundle, "REV_SUM")
    assert cust_v2 != cust_v1
    assert rev_v2 != rev_v1

    v1_after = next(v for v in sdata["detail"]["visuals"] if v["code"] == "V_001")
    assert [f["field_id"] for f in v1_after["fields"] if f["field_id"] is not None] == [cust_v2]
    assert v1_after["fields"][0]["label_override"] == "Tên KH"
    assert [f["measure_id"] for f in v1_after["fields"] if f["measure_id"] is not None] == [rev_v2]
    # Filter SEGMENT bị gỡ, filter CUSTOMER_NAME được remap sang cust_v2
    assert v1_after["config"]["filters"] == [{"field_id": cust_v2, "operator": "=", "value": "A"}]

    # Visual dựng dở V_002 vẫn được giữ nguyên và remap sang cust_v2
    v2_after = next(v for v in sdata["detail"]["visuals"] if v["code"] == "V_002")
    assert v2_after["fields"][0]["field_id"] == cust_v2

    # Panel trái nay hiện trường mới CHANNEL_NAME và measure mới QTY_SUM
    fpanel_dump = _dump(studio.render_fields_panel(new_bundle))
    assert "CHANNEL_NAME" in fpanel_dump
    assert "QTY_SUM" in fpanel_dump

    # Mở thêm bản nháp Model v3 nhưng CHƯA phát hành -> bấm sync lần nữa báo rõ đang có nháp v3
    m_draft3 = open_or_create_draft(_owner(), model_id)
    assert m_draft3.ok
    synced_again = sync_studio_draft_model(_owner(), vid)
    assert synced_again.ok
    assert synced_again.data["upgraded"] is False
    assert synced_again.data["unpublished_model_version_no"] == 3


def test_canvas_tabs_in_design_and_preview_and_tab_switch(rs_ui_env) -> None:
    """Report Canvas chuyển mỗi vùng Table/Chart thành 1 Tab ở cả Thiết kế lẫn Xem trước;
    đổi tab cập nhật selection và panel Thiết lập mà không vẽ lại Canvas."""
    import dash

    import app.ui.pages.report_studio as studio

    _, _, _, bundle, created = rs_ui_env
    cust = _ui_field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_sum = _ui_measure_id(bundle, "REV_SUM")
    vis_tbl = _ui_visual("V_001", "TABLE", [_ui_well("X", cust), _ui_well("Y", measure_id=rev_sum)], title="Bảng chi tiết", display_order=10)
    vis_bar = _ui_visual("V_002", "BAR", [_ui_well("X", cust), _ui_well("Y", measure_id=rev_sum)], title="Biểu đồ cột", display_order=20)
    detail = _ui_detail(bundle, created, [vis_tbl, vis_bar])

    # Chế độ Xem trước cũng dùng rs-canvas-tabs và giữ đúng tab đang chọn
    prev_canvas = studio.render_canvas_panel(detail, preview_mode=True, selection={"visual_code": "V_002"})
    tabs = [t for t in _ui_find_all(prev_canvas, "Tabs") if getattr(t, "id", None) == "rs-canvas-tabs"]
    assert len(tabs) == 1 and tabs[0].value == "V_002"
    panels = [c for c in tabs[0].children if type(c).__name__ == "TabsPanel"]
    assert [getattr(p, "value", None) for p in panels] == ["V_001", "V_002"]

    # Đổi tab trên Canvas -> đổi selection + render settings, không vẽ lại canvas
    sel_out, settings_out = studio.handle_canvas_tab_change("V_002", detail, {"visual_code": "V_001"})
    assert sel_out == {"visual_code": "V_002"}
    assert settings_out is not dash.no_update
    assert "Biểu đồ cột" in _dump(settings_out)


def test_designer_lightweight_draft_store_and_bundle_cache(
    rs_ui_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Layout tách model sang rs-model-store để rs-draft-store nhẹ, và load_bundle_cached cache metadata model."""
    import app.ui.pages.report_studio as studio
    from app.services.semantic_query import invalidate_semantic_query_cache, load_bundle_cached

    engine, _, ver_id, _, created = rs_ui_env
    monkeypatch.setattr(studio, "get_current_ctx", _owner)
    root = studio.layout(report_id=str(created["report"]["id"]))
    stores = {getattr(s, "id", None): getattr(s, "data", None) for s in _ui_find_all(root, "Store")}
    assert "rs-model-store" in stores and isinstance(stores["rs-model-store"], dict)
    assert "tables" in stores["rs-model-store"]
    assert "rs-draft-store" in stores and isinstance(stores["rs-draft-store"], dict)
    assert "model" not in stores["rs-draft-store"]

    # Callback vẫn chạy đúng khi truyền draft nhẹ không có khóa 'model'
    light_draft = stores["rs-draft-store"]
    out_save = studio.handle_save_draft(1, light_draft, None, [], [], [])
    assert out_save[3][0]["color"] == "teal"
    assert "model" not in out_save[0]

    # Kiểm chứng load_bundle_cached: lần 2 không đọc lại bảng RECON_RPT_MODEL_FIELD
    invalidate_semantic_query_cache()
    queries: list[str] = []
    from sqlalchemy import event

    def _before_exec(conn, cursor, statement, parameters, context, executemany):
        queries.append(str(statement))

    event.listen(engine, "before_cursor_execute", _before_exec)
    try:
        with engine.connect() as conn:
            b1 = load_bundle_cached(conn, ver_id)
            queries.clear()
            b2 = load_bundle_cached(conn, ver_id)
        assert b1["version"]["id"] == b2["version"]["id"]
        assert not any("RECON_RPT_MODEL_FIELD" in q.upper() for q in queries)
    finally:
        event.remove(engine, "before_cursor_execute", _before_exec)



