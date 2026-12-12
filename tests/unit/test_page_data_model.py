"""Test page Mô hình dữ liệu — bước 3: menu + route + skeleton + permission.

Viết trước (đỏ) rồi code cho xanh, theo quy tắc task.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx
from app.db.metadata import metadata, recon_user


@pytest.fixture
def dm_env(tmp_path, monkeypatch):
    db_file = tmp_path / "data_model_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)

    from tests.conftest import seed_perm_basics

    seed_perm_basics(engine)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        res_adm = conn.execute(
            recon_user.insert().values(
                USERNAME="admin_test",
                FULL_NAME="Quản Trị Viên",
                PASSWORD_HASH=hash_password("admin123"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        adm_id = res_adm.inserted_primary_key[0]
        seed_perm_basics(engine, {adm_id: ["ADMIN"]}, conn=conn)

        res_op = conn.execute(
            recon_user.insert().values(
                USERNAME="op_test",
                FULL_NAME="Vận Hành Viên",
                PASSWORD_HASH=hash_password("op123"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        op_id = res_op.inserted_primary_key[0]
        seed_perm_basics(engine, {op_id: ["OPERATOR"]}, conn=conn)

    return {
        "engine": engine,
        "admin_ctx": Ctx(user_id=adm_id, username="admin_test", full_name="Quản Trị Viên", roles=["ADMIN"]),
        "op_ctx": Ctx(user_id=op_id, username="op_test", full_name="Vận Hành Viên", roles=["OPERATOR"]),
    }


def _walk(node):
    """Duyệt cây component Dash theo chiều sâu."""
    yield node
    children = getattr(node, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _walk(child)
    elif children is not None:
        yield from _walk(children)


def test_menu_data_model_declared():
    """Menu data_model khai báo đúng nhóm QUẢN TRỊ, sau report_admin."""
    from app.ui.menus import MENU_BY_CODE, MENUS

    menu = MENU_BY_CODE["data_model"]
    assert menu.label == "Mô hình dữ liệu"
    assert menu.group == "QUAN_TRI"
    assert menu.path == "/data-model"
    assert menu.order == 50
    assert menu.icon == "lucide:network"
    assert menu.hideable == "Y"
    report_admin = MENU_BY_CODE["report_admin"]
    assert menu.order > report_admin.order
    assert menu in MENUS


def test_menu_visible_only_when_granted(dm_env):
    """ADMIN thấy menu; OPERATOR chưa cấp không thấy; cấp thì thấy."""
    from app.services.perm import clear_perm_cache, effective_menus

    assert "data_model" in effective_menus(dm_env["admin_ctx"], engine=dm_env["engine"])
    assert "data_model" not in effective_menus(dm_env["op_ctx"], engine=dm_env["engine"])

    # Cấp menu cho vai trò OPERATOR như ADMIN làm trên /roles.
    with dm_env["engine"].begin() as conn:
        role_id = conn.execute(text("SELECT ID FROM RECON_ROLE WHERE CODE = 'OPERATOR'")).scalar_one()
        conn.execute(
            text(
                "INSERT INTO RECON_ROLE_MENU (ROLE_ID, MENU_CODE, GRANTED_BY, GRANTED_AT) "
                "VALUES (:rid, 'data_model', 'admin_test', :now)"
            ),
            {"rid": int(role_id), "now": datetime.now(timezone.utc).replace(tzinfo=None)},
        )
    clear_perm_cache()
    assert "data_model" in effective_menus(dm_env["op_ctx"], engine=dm_env["engine"])


def test_get_data_model_returns_manifest_and_drift(dm_env):
    """Service trả 45 bảng từ manifest đã commit + drift SYNCED trên DB test."""
    from app.services.data_model import get_data_model

    res = get_data_model(dm_env["admin_ctx"])
    assert res.ok, res.message
    assert res.data is not None
    tables = res.data["manifest"]["tables"]
    assert len(tables) == 102
    names = {t["name"] for t in tables}
    assert "RECON_RUN" in names
    assert "RECON_RPT_PARAM" in names
    assert res.data["drift"]["status"] == "SYNCED"
    assert res.data["drift"]["drifts"] == []
    assert isinstance(res.data["history"], list)
    assert len(res.data["history"]) == 186  # task 120–123, 128, 130–133, 999, 1002, 1003, 1004 + 0031..0044


def test_get_data_model_forbidden_without_menu(dm_env):
    """Service bị chặn khi vai trò chưa được cấp menu data_model."""
    from app.services.data_model import get_data_model

    res = get_data_model(dm_env["op_ctx"])
    assert not res.ok
    assert res.code is not None
    assert "data_model" in str(res.details or "") or "quyền" in res.message.lower()


def test_layout_gate_redirects(dm_env, monkeypatch):
    """Chưa đăng nhập -> /login; không quyền -> /forbidden."""
    import app.ui.pages.data_model as page

    monkeypatch.setattr(page, "get_current_ctx", lambda: None)
    node = page.layout()
    assert "/login" in str(node)

    monkeypatch.setattr(page, "get_current_ctx", lambda: dm_env["op_ctx"])
    node = page.layout()
    assert "/forbidden" in str(node)


def test_layout_admin_skeleton(dm_env, monkeypatch):
    """ADMIN vào được: Box cao calc(100vh - 88px), đủ 3 panel + stores."""
    import app.ui.pages.data_model as page

    monkeypatch.setattr(page, "get_current_ctx", lambda: dm_env["admin_ctx"])
    box = page.layout()
    assert box.style["height"] == "calc(100vh - 88px)"
    text = str(box)
    assert "Mô hình dữ liệu" in text
    assert "Lịch sử thay đổi" in text
    assert "Đồng bộ schema" in text
    assert "data-model-search" in text
    for store_id in (
        "data-model-manifest-store",
        "data-model-selection-store",
        "data-model-ui-store",
        "data-model-dblclick-store",
    ):
        assert store_id in text, store_id
    nodes = list(_walk(box))
    ids = {getattr(n, "id", None) for n in nodes}
    assert "data-model-explorer-container" in ids
    assert "data-model-canvas-container" in ids
    assert "data-model-detail-container" in ids
    assert "data-model-status-bar" in ids


def test_layout_accepts_query_kwargs(dm_env, monkeypatch):
    """layout(**kwargs) đọc ?table=... và preselect table đó."""
    import app.ui.pages.data_model as page

    monkeypatch.setattr(page, "get_current_ctx", lambda: dm_env["admin_ctx"])
    box = page.layout(table="RECON_RUN")
    nodes = list(_walk(box))
    store = next(n for n in nodes if getattr(n, "id", None) == "data-model-selection-store")
    assert store.data["kind"] == "table"
    assert store.data["table"] == "RECON_RUN"
    box2 = page.layout(table="RECON_RUN", domain="recon", mode="compact")
    store2 = next(n for n in _walk(box2) if getattr(n, "id", None) == "data-model-selection-store")
    assert store2.data["table"] == "RECON_RUN"


# --- Bước 4: Schema Explorer + command bar ---


@pytest.fixture
def dm_manifest():
    from app.services.data_model import load_history, load_manifest

    return {
        "manifest": load_manifest(),
        "history": load_history(),
        "drift": {"status": "SYNCED", "drifts": []},
        "counts": {"tables": 50, "columns": 588, "relationships": 59},
    }


def _manifest_tables(dm_manifest):
    return dm_manifest["manifest"]["tables"]


def test_filter_tables_by_name_column_description(dm_manifest):
    import app.ui.pages.data_model as page

    tables = _manifest_tables(dm_manifest)
    by_name = page.filter_tables(tables, "RECON_RUN", "all")
    # Khớp tên bảng + tên FK constraint (vd FK của RECON_RESULT_ROW trỏ
    # RECON_RUN) nên có thêm 3 bảng ngoài 3 bảng tên chứa RECON_RUN.
    assert {t["name"] for t in by_name} == {
        "RECON_RUN",
        "RECON_RUN_QUEUE",
        "RECON_RUN_SUMMARY",
        "RECON_INVALID_ROW",
        "RECON_RESULT_DIFF",
        "RECON_RESULT_ROW",
    }
    # Tìm theo tên cột: GRID_SPAN chỉ có ở RECON_RPT_PARAM.
    by_col = page.filter_tables(tables, "GRID_SPAN", "all")
    assert [t["name"] for t in by_col] == ["RECON_RPT_PARAM", "RECON_RPT_VISUAL"]
    # Tìm không dấu vẫn ra mô tả có dấu.
    by_desc = page.filter_tables(tables, "bao cao", "all")
    assert "RECON_REPORT" in {t["name"] for t in by_desc}
    assert page.filter_tables(tables, "xyz-khong-co", "all") == []
    assert page.filter_tables(tables, "", "all") == tables


def test_filter_tables_by_domain(dm_manifest):
    import app.ui.pages.data_model as page

    tables = _manifest_tables(dm_manifest)
    assert len(page.filter_tables(tables, "", "report")) == 21
    assert len(page.filter_tables(tables, "", "core")) == 13
    assert len(page.filter_tables(tables, "", "recon")) == 54
    assert len(page.filter_tables(tables, "", "admin")) == 14
    assert len(page.filter_tables(tables, "", "other")) == 0
    # Domain + query kết hợp.
    assert [t["name"] for t in page.filter_tables(tables, "GRID_SPAN", "report")] == [
        "RECON_RPT_PARAM",
        "RECON_RPT_VISUAL",
    ]
    assert page.filter_tables(tables, "GRID_SPAN", "core") == []


def test_group_tables_order_and_counts(dm_manifest):
    import app.ui.pages.data_model as page

    groups = page.group_tables(_manifest_tables(dm_manifest))
    assert [code for code, _label, _t in groups] == ["core", "recon", "report", "admin"]
    assert [len(t) for _c, _l, t in groups] == [13, 54, 21, 14]
    assert groups[0][1] == "Core"
    assert groups[1][1] == "Đối soát"


def test_matching_columns(dm_manifest):
    import app.ui.pages.data_model as page

    tables = {t["name"]: t for t in _manifest_tables(dm_manifest)}
    assert page.matching_columns(tables["RECON_RPT_PARAM"], "GRID_SPAN") == ["GRID_SPAN"]
    assert page.matching_columns(tables["RECON_RPT_PARAM"], "grid_span") == ["GRID_SPAN"]
    assert page.matching_columns(tables["RECON_RUN"], "GRID_SPAN") == []
    assert page.matching_columns(tables["RECON_RUN"], "") == []


def _has_class(node, cls_name: str) -> bool:
    cls = str(getattr(node, "className", "") or "")
    return cls_name in cls.split()


def _data_prop(node, key: str):
    if not hasattr(node, "to_plotly_json"):
        return None
    return node.to_plotly_json().get("props", {}).get(key)


def test_render_explorer_groups_and_selection(dm_manifest):
    import app.ui.pages.data_model as page

    tables = _manifest_tables(dm_manifest)
    node = page.render_explorer(tables, {"kind": "table", "table": "RECON_RUN"}, {"expanded": {}}, "")
    text = str(node)
    assert "Core (13)" in text
    assert "Đối soát (54)" in text
    assert "Báo cáo (21)" in text
    assert "Quản trị (14)" in text
    assert "RECON_RUN" in text
    nodes = list(_walk(node))
    rows = [n for n in nodes if _has_class(n, "dm-table-item")]
    assert len(rows) == 102
    selected = [n for n in rows if _data_prop(n, "data-table") == "RECON_RUN"]
    assert len(selected) == 1
    assert "active" in (selected[0].className or "")
    assert _data_prop(selected[0], "aria-selected") in (True, "true")
    # Tooltip mô tả, không gọi backend: mô tả nằm trong cây.
    assert "Lần chạy đối soát" in text


def test_render_explorer_search_auto_expand_and_match(dm_manifest):
    import app.ui.pages.data_model as page

    tables = page.filter_tables(_manifest_tables(dm_manifest), "GRID_SPAN", "all")
    node = page.render_explorer(tables, {"kind": None, "table": None}, {"expanded": {}}, "GRID_SPAN")
    text = str(node)
    # Group có match tự expand dù ui-store không ghi expanded.
    assert "RECON_RPT_PARAM" in text
    assert "GRID_SPAN" in text
    assert "RECON_RUN" not in text


def test_render_explorer_empty_search(dm_manifest):
    import app.ui.pages.data_model as page

    node = page.render_explorer([], {"kind": None, "table": None}, {"expanded": {}}, "xyz")
    text = str(node)
    assert "Không tìm thấy table hoặc column phù hợp." in text
    assert "data-model-clear-filter-btn" in text


def test_handle_table_click_updates_selection_no_navigation(monkeypatch):
    """Click dòng table: chỉ đổi selection-store, KHÔNG ghi app-location href.

    Hồi quy treo trang 2026-11-10: ghi href gây navigation -> layout() chạy
    lại -> update_workspace render lại -> callback pattern-matching phát lại
    -> ghi store/href lại -> tab treo. URL đồng bộ bằng clientside
    replaceState (không navigation) nên zoom cũng không bị reset về 100%.
    """
    import json

    import dash

    import app.ui.pages.data_model as page

    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(
            triggered=[
                {
                    "prop_id": json.dumps({"type": "dm-table-item", "table": "RECON_RUN"}) + ".n_clicks",
                    "value": 1,
                }
            ]
        ),
    )
    selection = page.handle_table_click([1], {"kind": None, "table": None})
    assert selection == {"kind": "table", "table": "RECON_RUN"}
    # Không có trigger thì không đổi gì (trả no_update, không ghi store).
    monkeypatch.setattr("dash.callback_context", SimpleNamespace(triggered=[]))
    selection2 = page.handle_table_click([0], {"kind": None, "table": None})
    assert selection2 is dash.no_update
    # Phát lại lúc load với n_clicks=0 cũng không đổi (hồi quy: từng tự chọn
    # RECON_APP_SETTING và đổi URL ngay khi mở page).
    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(
            triggered=[
                {
                    "prop_id": json.dumps({"type": "dm-table-item", "table": "RECON_APP_SETTING"}) + ".n_clicks",
                    "value": 0,
                }
            ]
        ),
    )
    selection3 = page.handle_table_click([0], {"kind": None, "table": None})
    assert selection3 is dash.no_update


def test_handle_group_toggle(monkeypatch):
    import json

    import dash

    import app.ui.pages.data_model as page

    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(
            triggered=[
                {
                    "prop_id": json.dumps({"type": "dm-group-toggle", "domain": "report"}) + ".n_clicks",
                    "value": 1,
                }
            ]
        ),
    )
    ui = page.handle_group_toggle([1], {"expanded": {}, "domain": "all", "mode": "relations"})
    assert ui["expanded"] == {"report": False}
    ui2 = page.handle_group_toggle([1], {"expanded": {"report": False}, "domain": "all", "mode": "relations"})
    assert ui2["expanded"] == {"report": True}
    # Hồi quy treo trang 2026-11-10: guard-fail phải PreventUpdate, không ghi
    # lại ui-store (ghi lại giá trị hiện tại vẫn kích hoạt update_workspace
    # render lại -> phát lại -> ghi lại -> treo tab).
    monkeypatch.setattr("dash.callback_context", SimpleNamespace(triggered=[]))
    with pytest.raises(dash.exceptions.PreventUpdate):
        page.handle_group_toggle([0], {"expanded": {}, "domain": "all", "mode": "relations"})


def test_handle_context_menu_actions(monkeypatch):
    import json

    import dash

    import app.ui.pages.data_model as page

    def _trigger(action, table="RECON_RUN"):
        monkeypatch.setattr(
            "dash.callback_context",
            SimpleNamespace(
                triggered=[
                    {
                        "prop_id": json.dumps({"type": "dm-table-menu", "table": table, "action": action})
                        + ".n_clicks",
                        "value": 1,
                    }
                ]
            ),
        )

    _trigger("center")
    sel, ui, hist_filter, opened, _copy, _s, _t = page.handle_context_menu(
        [1], {"kind": None, "table": None}, {"expanded": {}}, {"query": "", "change_type": "all", "table": None}
    )
    assert sel == {"kind": "table", "table": "RECON_RUN"}
    assert ui["center_table"] == "RECON_RUN"
    assert opened is False

    _trigger("columns")
    sel, ui, _hf, _o, _copy, _s, _t = page.handle_context_menu(
        [1], {"kind": None, "table": None}, {"expanded": {}}, {"query": "", "change_type": "all", "table": None}
    )
    assert sel == {"kind": "table", "table": "RECON_RUN"}
    assert ui["mode"] == "relations"

    _trigger("history")
    _sel, _ui, hist_filter, opened, _copy, _s, _t = page.handle_context_menu(
        [1], {"kind": None, "table": None}, {"expanded": {}}, {"query": "", "change_type": "all", "table": None}
    )
    assert hist_filter["table"] == "RECON_RUN"
    assert opened is True
    assert _s == "" and _t == "all"

    _trigger("copy")
    _sel, _ui, _hf, opened_copy, copy_store, _s, _t = page.handle_context_menu(
        [1], {"kind": None, "table": None}, {"expanded": {}}, {"query": "", "change_type": "all", "table": None}
    )
    assert copy_store == {"text": "RECON_RUN"}
    # Copy không đổi selection/ui-store/history/drawer (hồi quy treo trang:
    # ghi lại giá trị hiện tại vẫn kích hoạt render lại).
    assert _sel is dash.no_update and _ui is dash.no_update
    assert _hf is dash.no_update and opened_copy is dash.no_update
    # Guard-fail (phát lại sau render): toàn bộ 7 outputs đều no_update.
    monkeypatch.setattr("dash.callback_context", SimpleNamespace(triggered=[]))
    out = page.handle_context_menu(
        [0], {"kind": None, "table": None}, {"expanded": {}}, {"query": "", "change_type": "all", "table": None}
    )
    assert all(v is dash.no_update for v in out)


def test_handle_dblclick_centers_and_zooms(monkeypatch):
    import dash

    import app.ui.pages.data_model as page

    sel, ui, zoom = page.handle_dblclick(
        {"table": "RECON_RPT_PARAM", "ts": 123},
        {"kind": None, "table": None},
        {"expanded": {}, "mode": "compact"},
        0.55,
    )
    assert sel == {"kind": "table", "table": "RECON_RPT_PARAM"}
    assert ui["center_table"] == "RECON_RPT_PARAM"
    assert ui["mode"] == "relations"
    assert zoom == 1.0
    with pytest.raises(dash.exceptions.PreventUpdate):
        page.handle_dblclick(None, {"kind": None, "table": None}, {"expanded": {}}, 1.0)


def test_handle_clear_filter(monkeypatch):
    import dash

    import app.ui.pages.data_model as page

    assert page.handle_clear_filter(1) == ("", "all")
    with pytest.raises(dash.exceptions.PreventUpdate):
        page.handle_clear_filter(0)


def test_update_workspace_filters_and_counts(dm_manifest):
    import app.ui.pages.data_model as page

    explorer, _canvas, _detail, count_text, _status, _zoom = page.update_workspace(
        dm_manifest, "", "all", "relations", {"kind": None, "table": None}, {"expanded": {}}, 1.0
    )
    assert "102 tables" in count_text
    assert "RECON_RUN" in str(explorer)
    # Nhãn zoom theo zoom-store (fit đổi zoom thì nhãn cũng đổi theo).
    assert _zoom == "100%"
    _e, _c, _d, _ct, _st, zoom_label = page.update_workspace(
        dm_manifest, "", "all", "relations", {"kind": None, "table": None}, {"expanded": {}}, 0.55
    )
    assert zoom_label == "55%"
    explorer2, _c2, _d2, count2, _s2, _z2 = page.update_workspace(
        dm_manifest, "GRID_SPAN", "all", "relations", {"kind": None, "table": None}, {"expanded": {}}, 1.0
    )
    assert "2 tables" in count2
    assert "RECON_RPT_PARAM" in str(explorer2)
    assert "RECON_RPT_VISUAL" in str(explorer2)
    explorer3, _c3, _d3, count3, _s3, _z3 = page.update_workspace(
        dm_manifest, "", "report", "relations", {"kind": None, "table": None}, {"expanded": {}}, 1.0
    )
    assert "21 tables" in count3
    # Không có manifest -> lỗi đọc metadata.
    explorer4, _c4, _d4, _ct4, _s4, _z4 = page.update_workspace(
        None, "", "all", "relations", {"kind": None, "table": None}, {"expanded": {}}, 1.0
    )
    assert "Không thể đọc metadata database." in str(explorer4)


def test_explorer_context_menu_has_no_destructive_actions(dm_manifest):
    import app.ui.pages.data_model as page

    node = page.render_explorer(_manifest_tables(dm_manifest), {"kind": None, "table": None}, {"expanded": {}}, "")
    text = str(node)
    assert "Center trong ER Diagram" in text
    assert "Xem columns" in text
    assert "Xem relationships" in text
    assert "Xem lịch sử thay đổi" in text
    assert "Copy table name" in text
    for forbidden in ("Drop table", "Alter table", "Delete column", "Run SQL"):
        assert forbidden not in text


# --- Bước 5: ER Canvas ---


def test_layout_entities_deterministic(dm_manifest):
    import app.ui.pages.data_model as page

    tables = _manifest_tables(dm_manifest)
    first = page.layout_entities(tables, "relations")
    second = page.layout_entities(tables, "relations")
    assert first == second
    assert len(first) == 102
    # Cột theo domain, thứ tự Core, Đối soát, Báo cáo, Quản trị.
    ew = page.ENTITY_W
    assert first["RECON_USER"]["x"] == 0
    assert first["RECON_RUN"]["x"] == ew + 40
    assert first["RECON_REPORT"]["x"] == 2 * (ew + 40)
    assert first["RECON_DATA_SOURCE"]["x"] == 3 * (ew + 40)
    # Trong domain xếp theo tên bảng alphabet: y tăng dần theo tên.
    core_names = sorted(t["name"] for t in tables if t["domain"] == "core")
    core_ys = [first[n]["y"] for n in core_names]
    assert core_ys == sorted(core_ys)
    # Chiều cao relations = 34 + 24 * số cột.
    run_table = next(t for t in tables if t["name"] == "RECON_RUN")
    assert first["RECON_RUN"]["h"] == 34 + 24 * len(run_table["columns"])
    assert first["RECON_RUN"]["w"] == ew
    # Canvas đủ chứa mọi entity.
    w, h = page.canvas_size(first)
    assert w == 4 * ew + 3 * 40
    assert h >= max(v["y"] + v["h"] for v in first.values())


def test_layout_entities_compact_fixed_height(dm_manifest):
    import app.ui.pages.data_model as page

    layout = page.layout_entities(_manifest_tables(dm_manifest), "compact")
    assert {v["h"] for v in layout.values()} == {40}
    assert len(layout) == 102


def test_relationship_lines_match_manifest_fk(dm_manifest):
    import app.ui.pages.data_model as page

    tables = _manifest_tables(dm_manifest)
    layout = page.layout_entities(tables, "relations")
    lines = page.relationship_lines(tables, layout)
    total_fk = sum(len(t.get("foreign_keys", [])) for t in tables)
    assert len(lines) == total_fk == 131
    assert all(line["length"] > 0 for line in lines)
    assert all(isinstance(line["angle_deg"], float) for line in lines)
    user_role_line = next(line for line in lines if line["source"] == "RECON_USER_ROLE" and line["column"] == "USER_ID")
    assert user_role_line["target"] == "RECON_USER"
    assert user_role_line["references_column"] == "ID"


def test_render_canvas_entities_and_markers(dm_manifest):
    import app.ui.pages.data_model as page

    tables = _manifest_tables(dm_manifest)
    node = page.render_canvas(tables, {"kind": None, "table": None}, {}, 1.0, "")
    text = str(node)
    assert "data-model-canvas-inner" in text
    assert "data-model-canvas-inner" in text
    nodes = list(_walk(node))
    entities = [n for n in nodes if _has_class(n, "dm-entity")]
    assert len(entities) == 102
    lines = [n for n in nodes if _has_class(n, "dm-rel-line")]
    assert len(lines) == 131
    # Marker PK/FK bằng ký tự, không chỉ bằng màu.
    assert "◆" in text
    assert "↗" in text
    # Compact: chỉ header, không liệt kê cột.
    compact = page.render_canvas(tables, {"kind": None, "table": None}, {}, 1.0, "")
    _ = compact
    compact_node = page.render_canvas(tables, {"kind": None, "table": None}, {}, 1.0, "")
    assert "RECON_RUN" in str(compact_node)


def test_render_canvas_compact_hides_columns(dm_manifest):
    import app.ui.pages.data_model as page

    tables = _manifest_tables(dm_manifest)
    # render_canvas nhận mode qua ui-store.
    relations = page.render_canvas(tables, {"kind": None, "table": None}, {"mode": "relations"}, 1.0, "")
    compact = page.render_canvas(tables, {"kind": None, "table": None}, {"mode": "compact"}, 1.0, "")
    assert "CREATED_AT" in str(relations)
    assert "CREATED_AT" not in str(compact)


def test_render_canvas_selection_highlight(dm_manifest):
    import app.ui.pages.data_model as page

    tables = _manifest_tables(dm_manifest)
    node = page.render_canvas(tables, {"kind": "table", "table": "RECON_RUN"}, {"mode": "relations"}, 1.0, "")
    nodes = list(_walk(node))
    entities = {_data_prop(n, "data-table"): n for n in nodes if _has_class(n, "dm-entity")}
    assert "selected" in (entities["RECON_RUN"].className or "")
    # Bảng liên quan (RECON_RESULT_ROW trỏ RECON_RUN) được accent, bảng không
    # liên quan (RECON_USER) mờ đi.
    assert "related" in (entities["RECON_RESULT_ROW"].className or "")
    assert "dimmed" in (entities["RECON_USER"].className or "")


def test_render_canvas_query_highlights_column(dm_manifest):
    import app.ui.pages.data_model as page

    tables = page.filter_tables(_manifest_tables(dm_manifest), "GRID_SPAN", "all")
    node = page.render_canvas(tables, {"kind": None, "table": None}, {"mode": "relations"}, 1.0, "GRID_SPAN")
    assert "RECON_RPT_PARAM" in str(node)
    assert "dm-match" in str(node)


def test_handle_zoom_clamps(monkeypatch):
    import dash

    import app.ui.pages.data_model as page

    # Phóng to từ 1.0 -> 1.1; tới max 1.35 thì kẹp.
    assert page.handle_zoom_in(1, 1.0) == 1.1
    assert page.handle_zoom_in(1, 1.35) == 1.35
    assert page.handle_zoom_in(1, 1.3) == 1.35
    # Thu nhỏ từ 1.0 -> 0.9; tới min 0.55 thì kẹp.
    assert page.handle_zoom_out(1, 1.0) == 0.9
    assert page.handle_zoom_out(1, 0.55) == 0.55
    assert page.handle_zoom_out(1, 0.6) == 0.55
    with pytest.raises(dash.exceptions.PreventUpdate):
        page.handle_zoom_in(0, 1.0)
    with pytest.raises(dash.exceptions.PreventUpdate):
        page.handle_zoom_out(None, 1.0)


def test_handle_entity_click(monkeypatch):
    import json

    import dash

    import app.ui.pages.data_model as page

    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(
            triggered=[
                {
                    "prop_id": json.dumps({"type": "dm-entity", "table": "RECON_RUN"}) + ".n_clicks",
                    "value": 1,
                }
            ]
        ),
    )
    selection = page.handle_entity_click([1], {"kind": None, "table": None})
    assert selection == {"kind": "table", "table": "RECON_RUN"}
    # Guard-fail: không ghi gì (hồi quy treo trang 2026-11-10).
    monkeypatch.setattr("dash.callback_context", SimpleNamespace(triggered=[]))
    assert page.handle_entity_click([0], {"kind": None, "table": None}) is dash.no_update


def test_handle_rel_click_selects_relationship(dm_manifest, monkeypatch):
    import json

    import app.ui.pages.data_model as page

    tables = _manifest_tables(dm_manifest)
    layout = page.layout_entities(tables, "relations")
    lines = page.relationship_lines(tables, layout)
    idx = next(i for i, line in enumerate(lines) if line["source"] == "RECON_USER_ROLE" and line["column"] == "USER_ID")
    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(
            triggered=[{"prop_id": json.dumps({"type": "dm-rel-line", "index": idx}) + ".n_clicks", "value": 1}]
        ),
    )
    selection = page.handle_rel_click([1] * len(lines), dm_manifest, {"kind": None, "table": None})
    assert selection["kind"] == "relationship"
    assert selection["source"] == "RECON_USER_ROLE"
    assert selection["target"] == "RECON_USER"
    assert selection["column"] == "USER_ID"
    assert selection["references_column"] == "ID"


# --- Bước 6: Detail Panel + History + Drift viewer ---


def test_render_table_detail_sections(dm_manifest):
    """Detail table: header, KPI, badges, column list, relationships, index/constraint, recent changes."""
    import app.ui.pages.data_model as page

    tables = {t["name"]: t for t in _manifest_tables(dm_manifest)}
    node = page.render_table_detail(tables["RECON_RUN"], dm_manifest["manifest"], dm_manifest["history"], "")
    text = str(node)
    assert "RECON_RUN" in text
    assert "Lần chạy đối soát" in text
    assert "28" in text  # KPI Columns
    assert "5" in text  # KPI Relationships (out)
    assert "Đối soát" in text  # badge domain
    assert "Đồng bộ" in text  # badge schema status (không drift)
    # Column list: PK, FK, type, nullable.
    assert "ID" in text and "INTEGER" in text
    assert "FILE_ID" in text and "RECON_FILE.ID" in text
    assert "NOT NULL" in text
    assert "Nullable" in text
    # Relationships out + in.
    assert "RECON_RUN.FILE_ID → RECON_FILE.ID" in text
    assert "RECON_RESULT_ROW.RUN_ID → RECON_RUN.ID" in text
    assert "fk_RECON_RUN_FILE_ID_RECON_FILE" in text
    # Index/constraint (không hide PK/FK).
    assert "Primary Key" in text
    assert "ID" in text
    # Recent changes theo table (TABLE_CREATED + 2 COLUMN_ADDED).
    assert "COLUMN_ADDED" in text
    assert "BATCH_RUN_ID" in text


def test_render_table_detail_query_highlight(dm_manifest):
    """Query khớp column thì highlight cột đó trong detail."""
    import app.ui.pages.data_model as page

    tables = {t["name"]: t for t in _manifest_tables(dm_manifest)}
    node = page.render_table_detail(
        tables["RECON_RUN"], dm_manifest["manifest"], dm_manifest["history"], "batch_run_id"
    )
    text = str(node)
    assert "BATCH_RUN_ID" in text
    assert "dm-match" in text


def test_render_table_detail_no_changes(dm_manifest):
    """Table không có history thì hiện 'Chưa ghi nhận thay đổi schema cho table này.'"""
    import app.ui.pages.data_model as page

    tables = {t["name"]: t for t in _manifest_tables(dm_manifest)}
    node = page.render_table_detail(tables["RECON_RUN"], dm_manifest["manifest"], [], "")
    assert "Chưa ghi nhận thay đổi schema cho table này." in str(node)


def test_render_table_detail_drift_badge(dm_manifest):
    """Table có drift thì badge schema status báo drift."""
    import app.ui.pages.data_model as page

    tables = {t["name"]: t for t in _manifest_tables(dm_manifest)}
    drifts = [
        {
            "type": "COLUMN_EXTRA",
            "table": "RECON_RUN",
            "column": "EXTRA_COL",
            "detail": "Cột EXTRA_COL có trong database nhưng không có trong model.",
            "db_value": "EXTRA_COL",
            "model_value": None,
        }
    ]
    node = page.render_table_detail(
        tables["RECON_RUN"], dm_manifest["manifest"], dm_manifest["history"], "", drifts=drifts
    )
    assert "Drift" in str(node)


def test_render_relationship_detail(dm_manifest):
    """Relationship detail: source/target/constraint/N:1/delete rule + nút Source/Target."""
    import app.ui.pages.data_model as page

    rel = {
        "kind": "relationship",
        "source": "RECON_USER_ROLE",
        "target": "RECON_USER",
        "column": "USER_ID",
        "references_column": "ID",
        "constraint": "fk_RECON_USER_ROLE_USER_ID_RECON_USER",
        "on_delete": None,
    }
    node = page.render_relationship_detail(rel, dm_manifest["manifest"])
    text = str(node)
    assert "RECON_USER_ROLE.USER_ID" in text
    assert "RECON_USER.ID" in text
    assert "fk_RECON_USER_ROLE_USER_ID_RECON_USER" in text
    assert "N:1" in text
    assert "—" in text  # delete rule chưa có trong metadata
    assert "Source table" in text
    assert "Target table" in text
    nodes = list(_walk(node))
    nav_ids = [n.id for n in nodes if isinstance(getattr(n, "id", None), dict) and n.id.get("type") == "dm-rel-nav"]
    assert {"type": "dm-rel-nav", "table": "RECON_USER_ROLE"} in nav_ids
    assert {"type": "dm-rel-nav", "table": "RECON_USER"} in nav_ids


def test_render_detail_empty_and_dispatch(dm_manifest):
    """Detail trống khi chưa chọn; dispatch sang relationship detail khi chọn relationship."""
    import app.ui.pages.data_model as page

    empty = page.render_detail({"kind": None, "table": None}, dm_manifest["manifest"], [], "")
    assert "Chọn một table hoặc relationship để xem chi tiết." in str(empty)

    rel = {
        "kind": "relationship",
        "source": "RECON_USER_ROLE",
        "target": "RECON_USER",
        "column": "USER_ID",
        "references_column": "ID",
        "constraint": "fk_RECON_USER_ROLE_USER_ID_RECON_USER",
        "on_delete": None,
    }
    node = page.render_detail(rel, dm_manifest["manifest"], [], "")
    assert "RECON_USER_ROLE.USER_ID" in str(node)


def test_filter_history_by_type_table_query(dm_manifest):
    """Lọc history theo type, theo table, theo query (migration/entity)."""
    import app.ui.pages.data_model as page

    history = dm_manifest["history"]
    assert (
        len(page.filter_history(history, "", "COLUMN_ADDED", None)) == 67
    )  # task 63..133, 1003: +EXT_ATTRS + batch trace + outbound + OCR ingest + approval GĐ1/GĐ2 + TRACE_JSON cols
    assert len(page.filter_history(history, "", "all", "RECON_RUN")) == 3
    assert len(page.filter_history(history, "0006", "all", None)) == 12
    assert len(page.filter_history(history, "menu_permission", "all", None)) == 9
    assert len(page.filter_history(history, "xyz-khong-co", "all", None)) == 0
    # Lọc theo table không nhầm RECON_RUN_QUEUE / RECON_RUN_SUMMARY vào RECON_RUN.
    names = {e["entity"] for e in page.filter_history(history, "", "TABLE_CREATED", "RECON_RUN")}
    assert names == {"RECON_RUN"}


def test_render_history_timeline(dm_manifest):
    """Timeline history: timestamp giờ VN, type, entity, migration, before/after."""
    import app.ui.pages.data_model as page

    events = page.filter_history(dm_manifest["history"], "", "COLUMN_ADDED", "RECON_USER_ROLE")
    assert len(events) == 3
    node = page.render_history_timeline(events)
    text = str(node)
    assert "05/11/2026 07:00" in text  # 00:00 UTC -> 07:00 giờ VN
    assert "COLUMN_ADDED" in text
    assert "RECON_USER_ROLE.ROLE_ID" in text
    assert "0003_menu_permission" in text
    assert "BIGINT, nullable=True" in text
    assert "3 thay đổi" in text

    empty = page.render_history_timeline([])
    assert "Không có thay đổi nào phù hợp." in str(empty)


def test_drift_group_and_filter():
    """Map 10 drift type về 5 nhóm filter; filter theo nhóm."""
    import app.ui.pages.data_model as page

    assert page.drift_group("TABLE_MISSING") == "table"
    assert page.drift_group("TABLE_EXTRA") == "table"
    assert page.drift_group("COLUMN_MISSING") == "column"
    assert page.drift_group("TYPE_CHANGED") == "column"
    assert page.drift_group("NULLABILITY_CHANGED") == "column"
    assert page.drift_group("FK_CHANGED") == "relationship"
    assert page.drift_group("INDEX_CHANGED") == "index"
    assert page.drift_group("PK_CHANGED") == "constraint"
    assert page.drift_group("CONSTRAINT_CHANGED") == "constraint"

    drifts = [
        {"type": "TABLE_MISSING", "table": "A", "column": None, "detail": "d1", "db_value": None, "model_value": "A"},
        {"type": "COLUMN_EXTRA", "table": "B", "column": "C", "detail": "d2", "db_value": "C", "model_value": None},
        {"type": "FK_CHANGED", "table": "B", "column": "C", "detail": "d3", "db_value": "x", "model_value": "y"},
    ]
    assert len(page.filter_drifts(drifts, "all")) == 3
    assert len(page.filter_drifts(drifts, "table")) == 1
    assert len(page.filter_drifts(drifts, "column")) == 1
    assert len(page.filter_drifts(drifts, "relationship")) == 1
    assert page.filter_drifts(drifts, "index") == []


def test_drift_report_text():
    """Report text: từng drift kèm DB vs Model, đủ để gửi cho AI/task."""
    import app.ui.pages.data_model as page

    drifts = [
        {
            "type": "COLUMN_EXTRA",
            "table": "RECON_RUN",
            "column": "EXTRA_COL",
            "detail": "Cột EXTRA_COL có trong database nhưng không có trong model.",
            "db_value": "EXTRA_COL",
            "model_value": None,
        },
        {
            "type": "TYPE_CHANGED",
            "table": "RECON_RUN",
            "column": "ID",
            "detail": "Kiểu dữ liệu khác.",
            "db_value": "BIGINT",
            "model_value": "INTEGER",
        },
    ]
    text = page.drift_report_text(drifts)
    assert "Schema drift" in text
    assert "COLUMN_EXTRA" in text and "RECON_RUN.EXTRA_COL" in text
    assert "DB: EXTRA_COL" in text
    assert "Model: —" in text
    assert "TYPE_CHANGED" in text
    assert "DB: BIGINT" in text and "Model: INTEGER" in text
    assert page.drift_report_text([]) == "Schema đồng bộ, không có drift."


def test_render_drift_list():
    """Drift list: marker theo loại, DB vs Model, empty khi đồng bộ."""
    import app.ui.pages.data_model as page

    drifts = [
        {
            "type": "COLUMN_EXTRA",
            "table": "RECON_RUN",
            "column": "EXTRA_COL",
            "detail": "d",
            "db_value": "EXTRA_COL",
            "model_value": None,
        },
        {
            "type": "TYPE_CHANGED",
            "table": "RECON_RUN",
            "column": "ID",
            "detail": "d",
            "db_value": "BIGINT",
            "model_value": "INTEGER",
        },
        {
            "type": "FK_CHANGED",
            "table": "RECON_RUN",
            "column": "FILE_ID",
            "detail": "d",
            "db_value": "a",
            "model_value": "b",
        },
    ]
    node = page.render_drift_list(drifts)
    text = str(node)
    assert "RECON_RUN.EXTRA_COL" in text
    assert "DB: EXTRA_COL" in text
    assert "Model: INTEGER" in text
    assert "3 drift" in text
    assert "Schema đồng bộ, không có drift." in str(page.render_drift_list([]))


def test_handle_history_open(monkeypatch):
    """Nút Lịch sử thay đổi mở drawer + reset filter về mặc định."""
    import dash

    import app.ui.pages.data_model as page

    opened, search, change_type, hist = page.handle_history_open(
        1, {"query": "x", "change_type": "COLUMN_ADDED", "table": "RECON_RUN"}
    )
    assert opened is True
    assert search == ""
    assert change_type == "all"
    assert hist == {"query": "", "change_type": "all", "table": None}

    with pytest.raises(dash.exceptions.PreventUpdate):
        page.handle_history_open(0, None)


def test_handle_history_timeline(dm_manifest):
    """Timeline render theo store + search/type trong drawer."""
    import app.ui.pages.data_model as page

    node = page.handle_history_timeline(
        dm_manifest,
        {"query": "", "change_type": "COLUMN_ADDED", "table": "RECON_USER_ROLE"},
        "",
        "COLUMN_ADDED",
    )
    assert "RECON_USER_ROLE.ROLE_ID" in str(node)
    node2 = page.handle_history_timeline(dm_manifest, None, "0006", "all")
    assert "RECON_RUN.BATCH_RUN_ID" in str(node2)
    assert page.handle_history_timeline(None, None, "", "all") is not None


def test_handle_drift_open(monkeypatch):
    """Nút Xem khác biệt mở drift drawer; không bấm thì PreventUpdate."""
    import dash

    import app.ui.pages.data_model as page

    assert page.handle_drift_open(1) is True
    with pytest.raises(dash.exceptions.PreventUpdate):
        page.handle_drift_open(0)


def test_handle_drift_list_and_copy(dm_manifest):
    """Drift list theo filter; copy report trả đúng text theo filter."""
    import app.ui.pages.data_model as page

    manifest_data = dict(dm_manifest)
    manifest_data["drift"] = {
        "status": "DRIFT",
        "drifts": [
            {
                "type": "COLUMN_EXTRA",
                "table": "RECON_RUN",
                "column": "EXTRA_COL",
                "detail": "d",
                "db_value": "EXTRA_COL",
                "model_value": None,
            },
            {
                "type": "TABLE_MISSING",
                "table": "RECON_X",
                "column": None,
                "detail": "d",
                "db_value": None,
                "model_value": "RECON_X",
            },
        ],
    }
    node = page.handle_drift_list(manifest_data, "column")
    assert "RECON_RUN.EXTRA_COL" in str(node)
    assert "RECON_X" not in str(node)
    assert page.handle_drift_list(None, "all") is not None

    text = page.handle_drift_copy(manifest_data, "all")
    assert "COLUMN_EXTRA" in text and "TABLE_MISSING" in text
    text_col = page.handle_drift_copy(manifest_data, "column")
    assert "COLUMN_EXTRA" in text_col and "TABLE_MISSING" not in text_col
    assert page.handle_drift_copy(None, "all") == "Schema đồng bộ, không có drift."


def test_handle_rel_nav(monkeypatch):
    """Nút Source/Target table trong relationship detail chọn table đó + URL."""
    import json

    import dash

    import app.ui.pages.data_model as page

    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(
            triggered=[
                {
                    "prop_id": json.dumps({"type": "dm-rel-nav", "table": "RECON_USER"}) + ".n_clicks",
                    "value": 1,
                }
            ]
        ),
    )
    selection = page.handle_rel_nav([1], {"kind": "relationship"})
    assert selection == {"kind": "table", "table": "RECON_USER"}

    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(triggered=[{"prop_id": "x.n_clicks", "value": 0}]),
    )
    selection2 = page.handle_rel_nav([0], {"kind": None, "table": None})
    # Guard-fail: không ghi gì (hồi quy treo trang 2026-11-10).
    assert selection2 is dash.no_update


# --- Bước 7: Sync state machine + loading/empty/error ---


def test_sync_result_to_ui_states():
    """State machine đủ 6 trạng thái: normal/running/no-change/changed/drift/error."""
    import app.ui.pages.data_model as page

    normal = page.sync_result_to_ui(None, current_health="SYNCED")
    assert normal["button_loading"] is False
    assert normal["button_disabled"] is False
    assert normal["button_label"] == "Đồng bộ schema"
    assert normal["health"] == "SYNCED"
    assert normal["message"] is None
    assert normal["show_drift"] is False

    normal_drift = page.sync_result_to_ui(None, current_health="DRIFT")
    assert normal_drift["health"] == "DRIFT"
    assert normal_drift["show_drift"] is True

    running = page.sync_result_to_ui({"running": True})
    assert running["button_loading"] is True
    assert running["button_disabled"] is True
    assert running["button_label"] == "Đang đồng bộ…"
    assert running["health"] == "CHECKING"
    assert running["message"] is None
    assert running["show_drift"] is False

    no_change = page.sync_result_to_ui({"ok": True, "changed": {"tables": 0, "columns": 0}, "drift_status": "SYNCED"})
    assert no_change["health"] == "SYNCED"
    assert no_change["message"] == ("ok", "✓ Schema đồng bộ")
    assert no_change["show_drift"] is False

    changed = page.sync_result_to_ui({"ok": True, "changed": {"tables": 2, "columns": 4}, "drift_status": "SYNCED"})
    assert changed["health"] == "SYNCED"
    assert changed["message"] == ("ok", "✓ Đã cập nhật mô hình — 2 tables, 4 columns thay đổi")

    drift = page.sync_result_to_ui(
        {"ok": True, "changed": {"tables": 0, "columns": 0}, "drift_status": "DRIFT", "drifts": [{}]}
    )
    assert drift["health"] == "DRIFT"
    assert drift["message"][0] == "warn"
    assert "Schema drift" in drift["message"][1]
    assert drift["show_drift"] is True

    error = page.sync_result_to_ui({"ok": False, "message": "Không thể đọc metadata database."})
    assert error["health"] == "ERROR"
    assert error["message"][0] == "crit"
    assert "Không thể đọc metadata database." in error["message"][1]
    assert error["button_disabled"] is False  # bấm lại được (Thử lại)


def test_update_workspace_empty_schema(dm_manifest):
    """Manifest 0 bảng: empty state + nút Đồng bộ lại (pattern id)."""
    import app.ui.pages.data_model as page

    empty_data = dict(dm_manifest)
    empty_data["manifest"] = dict(dm_manifest["manifest"], tables=[])
    empty_data["counts"] = {"tables": 0, "columns": 0, "relationships": 0}
    explorer, canvas, detail, count_text, _status, _zoom = page.update_workspace(
        empty_data, "", "all", "relations", {"kind": None, "table": None}, {"expanded": {}}, 1.0
    )
    assert "Chưa có table nào trong mô hình." in str(explorer)
    assert "Đồng bộ lại" in str(explorer)
    nodes = list(_walk(explorer))
    resync_ids = [
        n.id for n in nodes if isinstance(getattr(n, "id", None), dict) and n.id.get("type") == "dm-resync-btn"
    ]
    assert resync_ids, "thiếu nút Đồng bộ lại (dm-resync-btn)"
    assert "Chưa có table nào trong mô hình." in str(canvas)
    assert count_text == "0 tables"


def test_update_workspace_empty_search(dm_manifest):
    """Search không khớp: explorer empty + nút Xóa bộ lọc; canvas empty."""
    import app.ui.pages.data_model as page

    explorer, canvas, _detail, count_text, _status, _zoom = page.update_workspace(
        dm_manifest, "xyz-khong-co", "all", "relations", {"kind": None, "table": None}, {"expanded": {}}, 1.0
    )
    assert "Không tìm thấy table hoặc column phù hợp." in str(explorer)
    assert "Xóa bộ lọc" in str(explorer)
    assert "Không tìm thấy table hoặc column phù hợp." in str(canvas)
    assert count_text == "0 tables"


def test_layout_skeletons_and_retry(dm_env, monkeypatch):
    """Load đầu: 3 panel có dmc.Skeleton; lỗi load: alert + nút Thử lại (pattern id)."""
    import dash_mantine_components as dmc

    import app.ui.pages.data_model as page

    monkeypatch.setattr(page, "get_current_ctx", lambda: dm_env["admin_ctx"])
    box = page.layout()
    skeletons = [n for n in _walk(box) if isinstance(n, dmc.Skeleton)]
    assert len(skeletons) >= 9  # 3 panel x 3 skeleton

    # Giả lỗi load manifest: get_data_model trả fail.
    from app.schemas.errors import ServiceResult

    monkeypatch.setattr(
        page,
        "get_data_model",
        lambda ctx: ServiceResult(ok=False, code="DM_LOAD", message="Không thể đọc metadata database."),
    )
    box_err = page.layout()
    text = str(box_err)
    assert "Không thể đọc metadata database." in text
    nodes = list(_walk(box_err))
    retry_ids = [n.id for n in nodes if isinstance(getattr(n, "id", None), dict) and n.id.get("type") == "dm-retry-btn"]
    assert retry_ids, "thiếu nút Thử lại (dm-retry-btn)"


def test_handle_sync_click(monkeypatch):
    """Bấm Đồng bộ: loading/disabled + health đang kiểm tra + trigger tăng."""
    import dash

    import app.ui.pages.data_model as page

    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(triggered=[{"prop_id": "data-model-sync-btn.n_clicks", "value": 1}]),
    )
    loading, disabled, label, trigger, result, health, note, drift_style = page.handle_sync_click(1, [], [], 0)
    assert loading is True
    assert disabled is True
    assert label == "Đang đồng bộ…"
    assert trigger == 1
    assert result is None
    assert "Đang kiểm tra schema" in str(health)
    assert note is None
    assert drift_style == {"display": "none"}

    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(triggered=[{"prop_id": "data-model-sync-btn.n_clicks", "value": 0}]),
    )
    with pytest.raises(dash.exceptions.PreventUpdate):
        page.handle_sync_click(0, [], [], 0)


def test_handle_sync_click_retry(monkeypatch):
    """Bấm Thử lại (pattern id) cũng kích hoạt đồng bộ."""
    import json

    import app.ui.pages.data_model as page

    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(
            triggered=[
                {
                    "prop_id": json.dumps({"type": "dm-retry-btn", "index": 0}) + ".n_clicks",
                    "value": [1],
                }
            ]
        ),
    )
    _loading, _disabled, _label, trigger, _r, _h, _n, _d = page.handle_sync_click(None, [1], [], 3)
    assert trigger == 4


def test_handle_sync_run_success_no_change(dm_env, dm_manifest, monkeypatch):
    """Sync xong không đổi: manifest reload, health SYNCED, thông báo đồng bộ."""
    import dash

    import app.ui.pages.data_model as page
    from app.schemas.errors import ServiceResult

    monkeypatch.setattr(page, "get_current_ctx", lambda: dm_env["admin_ctx"])
    monkeypatch.setattr(
        page,
        "sync_schema",
        lambda ctx: ServiceResult(
            ok=True,
            data={"changed": {"tables": 0, "columns": 0}, "drift_status": "SYNCED", "drifts": []},
        ),
    )
    monkeypatch.setattr(page, "get_data_model", lambda ctx: ServiceResult(ok=True, data=dm_manifest))
    out = page.handle_sync_run(1)
    manifest_data, result, loading, disabled, label, health, note, drift_style, err, last_sync = out
    assert manifest_data == dm_manifest
    assert result["ok"] is True
    assert loading is False and disabled is False and label == "Đồng bộ schema"
    assert "Schema đồng bộ" in str(health)
    assert "✓ Schema đồng bộ" in str(note)
    assert drift_style == {"display": "none"}
    assert err is None
    assert "Cập nhật:" in str(last_sync)

    with pytest.raises(dash.exceptions.PreventUpdate):
        page.handle_sync_run(0)


def test_handle_sync_run_changed(dm_env, dm_manifest, monkeypatch):
    """Sync có thay đổi: thông báo số bảng/cột đã cập nhật."""
    import app.ui.pages.data_model as page
    from app.schemas.errors import ServiceResult

    monkeypatch.setattr(page, "get_current_ctx", lambda: dm_env["admin_ctx"])
    monkeypatch.setattr(
        page,
        "sync_schema",
        lambda ctx: ServiceResult(
            ok=True,
            data={"changed": {"tables": 2, "columns": 4}, "drift_status": "SYNCED", "drifts": []},
        ),
    )
    monkeypatch.setattr(page, "get_data_model", lambda ctx: ServiceResult(ok=True, data=dm_manifest))
    _m, _r, _l, _d, _lb, _h, note, _ds, _e, _ls = page.handle_sync_run(2)
    assert "✓ Đã cập nhật mô hình" in str(note)
    assert "2 tables, 4 columns thay đổi" in str(note)


def test_handle_sync_run_drift(dm_env, dm_manifest, monkeypatch):
    """Sync xong còn drift: health DRIFT + hiện nút Xem khác biệt."""
    import app.ui.pages.data_model as page
    from app.schemas.errors import ServiceResult

    monkeypatch.setattr(page, "get_current_ctx", lambda: dm_env["admin_ctx"])
    drift = {
        "type": "COLUMN_EXTRA",
        "table": "RECON_RUN",
        "column": "EXTRA_COL",
        "detail": "d",
        "db_value": "VARCHAR(10)",
        "model_value": None,
    }
    monkeypatch.setattr(
        page,
        "sync_schema",
        lambda ctx: ServiceResult(
            ok=True,
            data={"changed": {"tables": 0, "columns": 0}, "drift_status": "DRIFT", "drifts": [drift]},
        ),
    )
    monkeypatch.setattr(page, "get_data_model", lambda ctx: ServiceResult(ok=True, data=dm_manifest))
    _m, _r, _l, _d, _lb, health, note, drift_style, _e, _ls = page.handle_sync_run(1)
    assert "Schema drift" in str(health)
    assert "Schema drift" in str(note)
    assert drift_style == {}


def test_handle_sync_run_error(dm_env, dm_manifest, monkeypatch):
    """Sync lỗi: health ERROR + alert lỗi kèm nút Thử lại, nút Đồng bộ bấm lại được."""
    import app.ui.pages.data_model as page
    from app.schemas.errors import ServiceResult

    monkeypatch.setattr(page, "get_current_ctx", lambda: dm_env["admin_ctx"])
    monkeypatch.setattr(
        page,
        "sync_schema",
        lambda ctx: ServiceResult(ok=False, code="DM_SYNC", message="Không thể đọc metadata database."),
    )
    monkeypatch.setattr(page, "get_data_model", lambda ctx: ServiceResult(ok=True, data=dm_manifest))
    manifest_data, result, loading, disabled, _lb, health, note, drift_style, err, _ls = page.handle_sync_run(1)
    assert result["ok"] is False
    assert loading is False and disabled is False
    assert "Lỗi metadata" in str(health) or "ERROR" in str(health) or "Không xác định" in str(health)
    assert "Không thể đọc metadata database." in str(err)
    assert "Thử lại" in str(err)
    assert manifest_data is not None  # giữ manifest cũ khi sync lỗi


# --- Bổ sung sau review (2026-11-10): click-outside + thu nhỏ panel ---


def test_update_workspace_selection_none_shows_empty_detail(dm_manifest):
    """Click-outside xóa selection (store null): render với selection=None ->
    Detail về empty state, Explorer/Canvas không còn highlight."""
    import app.ui.pages.data_model as page

    explorer, canvas, detail, count_text, _status, _zoom = page.update_workspace(
        dm_manifest, "", "all", "relations", None, {"expanded": {}}, 1.0
    )
    assert "Chọn một table hoặc relationship để xem chi tiết." in str(detail)
    assert "RECON_RUN" in str(explorer)
    assert "102 tables" in count_text
    nodes = list(_walk(canvas))
    entities = {_data_prop(n, "data-table"): n for n in nodes if _has_class(n, "dm-entity")}
    assert entities
    assert all("selected" not in (n.className or "") for n in entities.values())
    assert all("dimmed" not in (n.className or "") for n in entities.values())


def test_handle_panel_toggle(monkeypatch):
    """Nút thu nhỏ/mở rộng ở header panel: đảo cờ trong panel-store, độc lập nhau.

    Hồi quy treo trang 2026-11-10 (v2): cờ thu nhỏ tách khỏi ui-store thành
    store riêng `data-model-panel-store` để bấm thu/mở panel KHÔNG kích hoạt
    `update_workspace` (render lại toàn bộ workspace ~5.000 component).
    Hồi quy v3: mỗi panel có 2 nút riêng (thu/mở) cùng tồn tại trong DOM,
    chỉ đổi style ẩn/hiện — không tạo lại header (tạo lại header sẽ remount
    `data-model-explorer-count` là Output của update_workspace khiến Dash
    chạy lại update_workspace -> render đầy đủ -> treo tab).
    """
    import dash

    import app.ui.pages.data_model as page

    def _trigger(btn_id):
        monkeypatch.setattr(
            "dash.callback_context",
            SimpleNamespace(triggered=[{"prop_id": btn_id + ".n_clicks", "value": 1}]),
        )

    base_panel: dict[str, bool] = {}
    _trigger("data-model-explorer-collapse-btn")
    panel = page.handle_panel_toggle(1, None, None, None, base_panel)
    assert panel.get("explorer_collapsed") is True
    assert panel.get("detail_collapsed") is not True
    # Bấm nút mở lại (nút riêng) -> mở ra.
    _trigger("data-model-explorer-expand-btn")
    panel2 = page.handle_panel_toggle(None, 1, None, None, panel)
    assert panel2.get("explorer_collapsed") is False
    # Nút Detail độc lập với Explorer.
    _trigger("data-model-detail-collapse-btn")
    panel3 = page.handle_panel_toggle(None, None, 1, None, panel2)
    assert panel3.get("detail_collapsed") is True
    assert panel3.get("explorer_collapsed") is False
    _trigger("data-model-detail-expand-btn")
    panel4 = page.handle_panel_toggle(None, None, None, 1, panel3)
    assert panel4.get("detail_collapsed") is False
    # n_clicks=0 (phát lại lúc load) -> không đổi.
    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(triggered=[{"prop_id": "data-model-explorer-collapse-btn.n_clicks", "value": 0}]),
    )
    with pytest.raises(dash.exceptions.PreventUpdate):
        page.handle_panel_toggle(0, None, None, None, panel4)


def test_update_panel_layout():
    """Style panel theo cờ thu nhỏ trong panel-store — CHỈ style, không tạo lại header.

    Hồi quy treo trang 2026-11-10 (v3): callback này trước đây output cả
    header children; tạo lại header sẽ remount `data-model-explorer-count`
    (Output của update_workspace) khiến Dash chạy lại update_workspace
    (render đầy đủ ~5.000 component, block ~76s). Nay header tĩnh (2 nút
    thu/mở cùng tồn tại, chỉ đổi style ẩn/hiện), callback chỉ trả style.
    """
    import app.ui.pages.data_model as page

    base_panel: dict[str, bool] = {}
    out = page.update_panel_layout(base_panel)
    assert len(out) == 16
    (
        exp_style,
        canvas_style,
        det_style,
        exp_cls,
        det_cls,
        exp_title_style,
        exp_count_style,
        exp_collapse_style,
        exp_expand_style,
        det_title_style,
        det_collapse_style,
        det_expand_style,
        _exp_head_style,
        _det_head_style,
        exp_cont_style,
        det_cont_style,
    ) = out
    assert exp_style["flex"] == 2
    assert canvas_style["flex"] == 5
    assert det_style["flex"] == 3
    assert exp_cls == "" and det_cls == ""
    # Mở: tiêu đề/count/nút thu hiện, nút mở ẩn, container hiện.
    assert exp_title_style.get("display") != "none"
    assert exp_count_style.get("display") != "none"
    assert exp_collapse_style.get("display") != "none"
    assert exp_expand_style == {"display": "none"}
    assert det_title_style.get("display") != "none"
    assert det_collapse_style.get("display") != "none"
    assert det_expand_style == {"display": "none"}
    assert exp_cont_style.get("display") != "none"
    assert det_cont_style.get("display") != "none"

    # Thu Explorer: dải hẹp 36px, tiêu đề/count/nút thu ẩn, nút mở hiện,
    # container ẩn, canvas giữ flex 5.
    out = page.update_panel_layout({**base_panel, "explorer_collapsed": True})
    assert out[0]["flex"] == "0 0 36px"
    assert out[3] == "dm-panel-collapsed"
    assert out[5] == {"display": "none"}
    assert out[6] == {"display": "none"}
    assert out[7] == {"display": "none"}
    assert out[8].get("display") != "none"
    assert out[14] == {"display": "none"}
    assert out[1]["flex"] == 5
    assert out[15].get("display") != "none"

    # Thu cả hai: ER chiếm toàn bộ chiều rộng còn lại.
    out2 = page.update_panel_layout({**base_panel, "explorer_collapsed": True, "detail_collapsed": True})
    assert out2[0]["flex"] == "0 0 36px"
    assert out2[2]["flex"] == "0 0 36px"
    assert out2[1]["flex"] == 5
    assert out2[9] == {"display": "none"}
    assert out2[10] == {"display": "none"}
    assert out2[11].get("display") != "none"
    assert out2[14] == {"display": "none"} and out2[15] == {"display": "none"}


# --- Hồi quy treo trang 2026-11-10 ---
# Bấm Wait thì trang hồi lại sau một lúc: không phải vòng lặp vô hạn mà là
# chuỗi render đầy đủ nối tiếp nhau. Tiêu chí nghiệm thu: một click chỉ gây
# TỐI ĐA 1 lần render workspace.


def test_handle_rel_click_guard_fail_prevents_update(dm_manifest, monkeypatch):
    """Guard-fail ở handle_rel_click phải PreventUpdate, không ghi selection."""
    import dash

    import app.ui.pages.data_model as page

    monkeypatch.setattr("dash.callback_context", SimpleNamespace(triggered=[]))
    with pytest.raises(dash.exceptions.PreventUpdate):
        page.handle_rel_click([0], dm_manifest, {"kind": None, "table": None})


def test_update_workspace_selection_only_skips_explorer(dm_manifest, monkeypatch):
    """Chỉ đổi selection thì Explorer + Canvas KHÔNG dựng lại (chỉ Detail).

    Hồi quy treo trang 2026-11-10 (v2): đo thực tế cho thấy dựng lại canvas
    (~5.000 component) tốn ~70s block main thread trên VM — một lần render
    đã đủ treo tab. Highlight canvas đồng bộ bằng clientside
    (data-model-selection-sink) nên server chỉ cần dựng Detail (nhỏ).
    Click table không tạo lại dòng Explorer/entity/line -> không phát lại
    callback click nào -> chuỗi render dừng ở 1 lần render nhỏ.
    """
    import dash

    import app.ui.pages.data_model as page

    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(
            triggered=[{"prop_id": "data-model-selection-store.data", "value": {"kind": "table", "table": "RECON_RUN"}}]
        ),
    )
    explorer, canvas, detail, count_text, _status, zoom_label = page.update_workspace(
        dm_manifest,
        "",
        "all",
        "relations",
        {"kind": "table", "table": "RECON_RUN"},
        {"expanded": {}},
        0.7,
    )
    assert explorer is dash.no_update
    assert canvas is dash.no_update
    assert count_text is dash.no_update
    assert "RECON_RUN" in str(detail)
    assert zoom_label == "70%"

    # Chỉ đổi zoom: toàn bộ no_update (zoom áp bằng clientside transform
    # + label, server không cần dựng gì).
    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(triggered=[{"prop_id": "data-model-zoom-store.data", "value": 0.9}]),
    )
    out = page.update_workspace(
        dm_manifest, "", "all", "relations", {"kind": None, "table": None}, {"expanded": {}}, 0.9
    )
    assert all(v is dash.no_update for v in out)


def test_update_workspace_search_change_rebuilds_explorer(dm_manifest, monkeypatch):
    """Đổi search/domain/mode thì Explorer vẫn dựng lại đầy đủ (không no_update)."""
    import dash

    import app.ui.pages.data_model as page

    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(triggered=[{"prop_id": "data-model-search.value", "value": "GRID_SPAN"}]),
    )
    explorer, _canvas, _detail, count_text, _status, _zoom = page.update_workspace(
        dm_manifest, "GRID_SPAN", "all", "relations", {"kind": None, "table": None}, {"expanded": {}}, 1.0
    )
    assert explorer is not dash.no_update
    assert "2 tables" in count_text
    assert "RECON_RPT_PARAM" in str(explorer)
    assert "RECON_RPT_VISUAL" in str(explorer)


def test_table_click_does_not_touch_zoom_or_url(monkeypatch):
    """Click table chỉ trả selection (1 giá trị, không tuple href).

    Không ghi app-location href -> không navigation -> layout() không chạy
    lại -> zoom-store không bị reset về 1.0. URL đồng bộ bằng clientside
    replaceState (xem callback data-model-url-sink).
    """
    import json

    import app.ui.pages.data_model as page

    monkeypatch.setattr(
        "dash.callback_context",
        SimpleNamespace(
            triggered=[
                {
                    "prop_id": json.dumps({"type": "dm-table-item", "table": "RECON_RUN"}) + ".n_clicks",
                    "value": 1,
                }
            ]
        ),
    )
    result = page.handle_table_click([1], {"kind": None, "table": None})
    assert isinstance(result, dict)
    assert result == {"kind": "table", "table": "RECON_RUN"}


def test_render_canvas_rel_lines_carry_data_attributes(dm_manifest):
    """Line relationship mang data-source/target/column để clientside tính related.

    Hồi quy treo trang 2026-11-10 (v2): highlight canvas đồng bộ bằng
    clientside (không dựng lại canvas khi đổi selection) nên line phải mang
    đủ dữ liệu để JS tự tính bảng liên quan.
    """
    import app.ui.pages.data_model as page

    tables = _manifest_tables(dm_manifest)
    node = page.render_canvas(tables, {"kind": None, "table": None}, {"mode": "relations"}, 1.0, "")
    lines = [n for n in _walk(node) if _has_class(n, "dm-rel-line")]
    assert len(lines) == 131
    for idx, line in enumerate(lines):
        props = line.to_plotly_json()["props"]
        assert props.get("data-source"), f"line {idx} thieu data-source"
        assert props.get("data-target"), f"line {idx} thieu data-target"
        assert props.get("data-column"), f"line {idx} thieu data-column"


# --- Task 127: Gói 1 — Cache metadata/drift & không dispose singleton ----


def test_data_model_cache_hit_and_sync_invalidation(dm_env, tmp_path, monkeypatch):
    """get_data_model cache drift trong TTL; sync_schema force refresh và cập nhật cache."""
    import app.services.data_model as dm_svc

    dm_svc.invalidate_data_model_cache()
    drift_calls = 0

    def _fake_check_live_drift(engine=None):
        nonlocal drift_calls
        drift_calls += 1
        return {"status": "SYNCED", "drifts": []}

    monkeypatch.setattr(dm_svc, "check_live_drift", _fake_check_live_drift)

    # Lần 1: cold -> gọi check_live_drift 1 lần.
    res1 = dm_svc.get_data_model(dm_env["admin_ctx"])
    assert res1.ok and res1.data is not None
    assert drift_calls == 1

    # Lần 2 trong TTL: hit cache -> không gọi lại check_live_drift.
    res2 = dm_svc.get_data_model(dm_env["admin_ctx"])
    assert res2.ok and res2.data is not None
    assert drift_calls == 1

    # sync_schema: luôn force refresh check_live_drift (tăng lên 2) và làm mới cache.
    out_dir = tmp_path / "dm_sync_out"
    res_sync = dm_svc.sync_schema(dm_env["admin_ctx"], out_dir=out_dir)
    assert res_sync.ok and res_sync.data is not None
    assert drift_calls == 2

    # Gọi get_data_model ngay sau sync_schema (như handle_sync_run): hit cache mới -> vẫn 2.
    res3 = dm_svc.get_data_model(dm_env["admin_ctx"], data_dir=out_dir)
    assert res3.ok and res3.data is not None
    assert drift_calls == 2
    dm_svc.invalidate_data_model_cache()


def test_data_model_live_drift_does_not_dispose_singleton(dm_env, monkeypatch):
    """_live_drift không gọi dispose() lên singleton engine của get_recon_engine()."""
    import app.services.data_model as dm_svc

    dm_svc.invalidate_data_model_cache()
    engine = dm_env["engine"]
    dispose_calls = 0
    real_dispose = engine.dispose

    def _spy_dispose(*args, **kwargs):
        nonlocal dispose_calls
        dispose_calls += 1
        return real_dispose(*args, **kwargs)

    monkeypatch.setattr(engine, "dispose", _spy_dispose)
    monkeypatch.setattr(dm_svc, "get_recon_engine", lambda: engine)
    res = dm_svc._live_drift(force_refresh=True)
    assert res["status"] == "SYNCED"
    assert dispose_calls == 0
    dm_svc.invalidate_data_model_cache()


# --- Task 127: Gói 2 — Slim DOM/React & Lazy Drawers ---------------------


def test_render_canvas_uses_lightweight_html_nodes(dm_manifest):
    """Canvas entity/column dùng HTML thuần (không dmc.Text/Stack/Group) để giảm mạnh DOM & JSON."""
    import json

    import dash_mantine_components as dmc
    from plotly.utils import PlotlyJSONEncoder

    import app.ui.pages.data_model as page

    tables = _manifest_tables(dm_manifest)
    node = page.render_canvas(tables, {"kind": None, "table": None}, {"mode": "relations"}, 1.0, "")
    nodes = list(_walk(node))
    heavy_dmc = [n for n in nodes if isinstance(n, (dmc.Text, dmc.Stack, dmc.Group))]
    assert heavy_dmc == [], f"Canvas vẫn còn {len(heavy_dmc)} Mantine wrapper nặng"

    entities = [n for n in nodes if _has_class(n, "dm-entity")]
    lines = [n for n in nodes if _has_class(n, "dm-rel-line")]
    assert len(entities) == 102
    assert len(lines) == 131
    dict_ids = [n for n in nodes if isinstance(getattr(n, "id", None), dict)]
    assert dict_ids == [], f"Canvas không được chứa dict ID: {len(dict_ids)}"

    payload_kb = len(json.dumps(node.to_plotly_json(), cls=PlotlyJSONEncoder, separators=(",", ":")).encode("utf-8")) / 1024
    assert payload_kb < 750, f"Canvas JSON vẫn quá lớn: {payload_kb:.1f} KB"


def test_render_explorer_slims_tooltips_and_icons(dm_manifest):
    """Explorer dùng native title, singleton menu HTML thuần (0 dmc.Menu, 0 dmc.Tooltip, <=10 DashIconify)."""
    import dash_mantine_components as dmc
    from dash_iconify import DashIconify

    import app.ui.pages.data_model as page

    tables = _manifest_tables(dm_manifest)
    node = page.render_explorer(tables, {"kind": "table", "table": "RECON_RUN"}, {"expanded": {}}, "")
    nodes = list(_walk(node))

    tooltips = [n for n in nodes if isinstance(n, dmc.Tooltip)]
    assert tooltips == [], f"Explorer vẫn còn {len(tooltips)} dmc.Tooltip"

    menus = [n for n in nodes if isinstance(n, dmc.Menu)]
    assert menus == [], f"Explorer vẫn còn {len(menus)} dmc.Menu (gây O(N^2) dashChildrenUpdate)"

    icons = [n for n in nodes if isinstance(n, DashIconify)]
    assert len(icons) <= 10, f"Explorer vẫn còn quá nhiều DashIconify: {len(icons)}"

    rows = [n for n in nodes if _has_class(n, "dm-table-item")]
    assert len(rows) == 102
    run_row = next(n for n in rows if _data_prop(n, "data-table") == "RECON_RUN")
    assert _data_prop(run_row, "title") == "Lần chạy đối soát"

    # 1 singleton context menu gồm 5 hành động (không lặp 75 lần).
    menu_items = [n for n in nodes if _has_class(n, "dm-table-menu-item")]
    assert len(menu_items) == 5


def test_build_workspace_spec_compact_and_relations(dm_manifest):
    """build_workspace_spec tạo JSON gọn nhẹ cho clientside DocumentFragment renderer."""
    import json

    import app.ui.pages.data_model as page

    tables = _manifest_tables(dm_manifest)
    spec_rel = page.build_workspace_spec(tables, {"kind": "table", "table": "RECON_RUN"}, {"mode": "relations"}, 1.0, "")
    assert len(spec_rel["explorer"]["groups"]) == 4
    assert len(spec_rel["canvas"]["entities"]) == 102
    assert len(spec_rel["canvas"]["lines"]) == 131
    assert sum(len(e["columns"]) for e in spec_rel["canvas"]["entities"]) == 1401
    spec_kb = len(json.dumps(spec_rel, separators=(",", ":")).encode("utf-8")) / 1024
    assert spec_kb < 240, f"Workspace spec JSON quá lớn: {spec_kb:.1f} KB"

    spec_cmp = page.build_workspace_spec(
        tables, {"kind": None, "table": None}, {"mode": "compact"}, 1.0, "", update_explorer=False
    )
    assert spec_cmp["update_explorer"] is False
    assert spec_cmp["explorer"]["groups"] == []
    assert all(e["columns"] == [] for e in spec_cmp["canvas"]["entities"])


def test_lazy_drawers_skip_when_closed_and_render_when_opened(dm_manifest):
    """History/Drift drawer callbacks bỏ qua khi opened=False và dựng đủ khi opened=True."""
    import dash

    import app.ui.pages.data_model as page

    assert page.handle_history_timeline(dm_manifest, None, "", "all", opened=False) is dash.no_update
    opened_hist = page.handle_history_timeline(dm_manifest, None, "0006", "all", opened=True)
    assert "RECON_RUN.BATCH_RUN_ID" in str(opened_hist)

    assert page.handle_drift_list(dm_manifest, "all", opened=False) is dash.no_update
    opened_drift = page.handle_drift_list(dm_manifest, "all", opened=True)
    assert "Schema đồng bộ, không có drift." in str(opened_drift)

    assert page.handle_drift_copy(dm_manifest, "all", opened=False) is dash.no_update
    assert page.handle_drift_copy(dm_manifest, "all", opened=True) == "Schema đồng bộ, không có drift."


def test_handle_menu_action_avoids_workspace_rerender_in_relations_mode():
    """Các action trong menu 3 chấm ở mode relations KHÔNG ghi ui-store (tránh treo render lại 75 bảng)."""
    import dash

    import app.ui.pages.data_model as page

    ui_rel = {"expanded": {}, "mode": "relations"}
    hist = {"query": "", "change_type": "all", "table": None}

    # Xem columns / relationships khi đang ở relations: chỉ đổi selection, không ghi ui-store.
    for action in ("columns", "relationships"):
        sel, ui_out, mode_out, center_out, hf, opened, copy_out, hs, ht = page.handle_menu_action(
            {"table": "RECON_APP_SETTING", "action": action, "ts": 1}, ui_rel, "relations", hist
        )
        assert sel == {"kind": "table", "table": "RECON_APP_SETTING"}
        assert ui_out is dash.no_update
        assert mode_out is dash.no_update
        assert center_out is dash.no_update
        assert hf is dash.no_update and opened is dash.no_update and copy_out is dash.no_update
        assert hs is dash.no_update and ht is dash.no_update

    # Xem columns khi đang ở compact: chuyển mode sang relations + cập nhật ui-store.
    sel_c, ui_c, mode_c, center_c, *_ = page.handle_menu_action(
        {"table": "RECON_APP_SETTING", "action": "columns", "ts": 2},
        {"expanded": {}, "mode": "compact"},
        "compact",
        hist,
    )
    assert sel_c == {"kind": "table", "table": "RECON_APP_SETTING"}
    assert ui_c["mode"] == "relations"
    assert mode_c == "relations"
    assert center_c == {"table": "RECON_APP_SETTING", "ts": 2}

    # Center: chỉ ghi selection + center-store (clientside scroll), không ghi ui-store.
    sel_ctr, ui_ctr, mode_ctr, center_ctr, *_ = page.handle_menu_action(
        {"table": "RECON_RUN", "action": "center", "ts": 3}, ui_rel, "relations", hist
    )
    assert sel_ctr == {"kind": "table", "table": "RECON_RUN"}
    assert ui_ctr is dash.no_update and mode_ctr is dash.no_update
    assert center_ctr == {"table": "RECON_RUN", "ts": 3}

    # History: mở drawer lọc bảng, không ghi ui-store.
    sel_h, ui_h, mode_h, center_h, hf_h, opened_h, copy_h, hs_h, ht_h = page.handle_menu_action(
        {"table": "RECON_RUN", "action": "history", "ts": 4}, ui_rel, "relations", hist
    )
    assert sel_h == {"kind": "table", "table": "RECON_RUN"}
    assert ui_h is dash.no_update and mode_h is dash.no_update and center_h is dash.no_update
    assert hf_h["table"] == "RECON_RUN" and opened_h is True and hs_h == "" and ht_h == "all"
    assert copy_h is dash.no_update

    # Copy: chỉ ghi copy-store.
    sel_cp, ui_cp, mode_cp, center_cp, hf_cp, opened_cp, copy_cp, hs_cp, ht_cp = page.handle_menu_action(
        {"table": "RECON_RUN", "action": "copy", "ts": 5}, ui_rel, "relations", hist
    )
    assert copy_cp == {"text": "RECON_RUN"}
    assert all(x is dash.no_update for x in (sel_cp, ui_cp, mode_cp, center_cp, hf_cp, opened_cp, hs_cp, ht_cp))
