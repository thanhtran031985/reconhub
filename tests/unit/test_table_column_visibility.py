"""Unit tests cho Task 119: Ẩn/hiện toàn bộ cột trên bảng (ưu tiên cột bảng trước, cột mở rộng sau)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]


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
    for prop_name in ("leftSection", "rightSection", "label"):
        prop_val = getattr(node, prop_name, None)
        if prop_val is not None and not isinstance(prop_val, (str, int, float, bool)):
            out.extend(_walk(prop_val))
    return out


def test_python_table_column_picker_all_columns_and_order() -> None:
    """Bộ chọn dmc.Table hỗ trợ cả cột chuẩn + cột mở rộng, đổi nhãn 'Ẩn/hiện cột (k/N)',
    nhóm 'Cột trong bảng' đứng trước 'Cột mở rộng' và giữ cố định cột định danh chính."""
    from app.ui.components.dff_column_picker import (
        combine_picker_columns,
        default_visibility_map,
        dff_table_column_picker,
        resolve_visible_table_cols,
        table_column_picker,
        values_to_visibility_map,
    )

    base_cols: list[dict[str, Any]] = [
        {"field": "is_active", "label": "Kích hoạt"},
        {"field": "name", "label": "Tên nguồn", "locked": True},
        {"field": "env", "label": "Môi trường"},
        {"field": "schema", "label": "Schema"},
    ]
    ext_cols: list[dict[str, Any]] = [
        {"code": "SLA", "field": "ext__SLA", "label": "Mức SLA", "default_visible": True},
        {"code": "NOTE", "field": "ext__NOTE", "label": "Ghi chú nội bộ", "default_visible": False},
    ]

    # 1. combine_picker_columns luôn đặt base_cols trước, ext_cols sau
    combined = combine_picker_columns(base_cols, ext_cols)
    assert [c["field"] for c in combined] == [
        "is_active",
        "name",
        "env",
        "schema",
        "ext__SLA",
        "ext__NOTE",
    ]
    assert [c["group"] for c in combined] == ["base", "base", "base", "base", "ext", "ext"]

    # 2. Mặc định khi stored_map=None: tất cả base_cols hiện (4/4), ext_cols theo default_visible (1/2) => 5/6
    vis_base, vis_ext = resolve_visible_table_cols(base_cols, ext_cols, None)
    assert [c["field"] for c in vis_base] == ["is_active", "name", "env", "schema"]
    assert [c["field"] for c in vis_ext] == ["ext__SLA"]

    picker_default = table_column_picker("ds-col-chk", base_cols, ext_cols, None)
    dump_default = str(picker_default)
    assert "Ẩn/hiện cột (5/6)" in dump_default
    assert "Cột mở rộng (" not in dump_default
    assert dump_default.index("Cột trong bảng") < dump_default.index("Cột mở rộng")
    assert dump_default.index("Tên nguồn") < dump_default.index("Mức SLA")

    # 3. Khi chưa có trường EXT nào (ext_cols=[]): nút 'Ẩn/hiện cột (4/4)' vẫn hiện cho cột chuẩn
    picker_no_ext = table_column_picker("ds-col-chk", base_cols, [], None)
    dump_no_ext = str(picker_no_ext)
    assert "Ẩn/hiện cột (4/4)" in dump_no_ext
    assert "Cột trong bảng" in dump_no_ext
    assert "Cột mở rộng" not in dump_no_ext

    # 4. Bảo vệ cột locked (name): dù người dùng truyền selected=[] rỗng, cột locked vẫn luôn True
    vmap_empty = values_to_visibility_map(combined, [])
    assert vmap_empty["name"] is True
    assert vmap_empty["is_active"] is False
    assert vmap_empty["ext__SLA"] is False
    vis_base_min, vis_ext_min = resolve_visible_table_cols(base_cols, ext_cols, vmap_empty)
    assert [c["field"] for c in vis_base_min] == ["name"]
    assert vis_ext_min == []

    # 5. Bật lại cột chuẩn 'is_active' và 'schema' sau khi đang bật 'ext__NOTE':
    #    vis_base vẫn giữ đúng thứ tự gốc [is_active, name, schema] và tách trước vis_ext [ext__NOTE]
    vmap_mixed = values_to_visibility_map(combined, ["ext__NOTE", "schema", "is_active"])
    vis_base_mix, vis_ext_mix = resolve_visible_table_cols(base_cols, ext_cols, vmap_mixed)
    assert [c["field"] for c in vis_base_mix] == ["is_active", "name", "schema"]
    assert [c["field"] for c in vis_ext_mix] == ["ext__NOTE"]

    # 6. default_visibility_map trả về đúng mặc định gốc để nút 'Mặc định' khôi phục
    def_map = default_visibility_map(base_cols, ext_cols)
    assert def_map == {
        "is_active": True,
        "name": True,
        "env": True,
        "schema": True,
        "ext__SLA": True,
        "ext__NOTE": False,
    }

    # 7. Khi cả base_cols=[] và ext_cols=[]: vẫn render CheckboxGroup ẩn (an toàn CAND-UI-005)
    empty_picker = dff_table_column_picker("empty-chk", [], None)
    mounted_ids = [getattr(n, "id", None) for n in _walk(empty_picker)]
    assert "empty-chk" in mounted_ids


@pytest.mark.skipif(shutil.which("node") is None, reason="Cần Node.js để chạy kiểm thử runtime JS")
def test_js_tabulator_all_columns_order_grow_fallback_and_storage_migration() -> None:
    """Kiểm thử trực tiếp logic JS trong 00_tabulator_shared.js + 00_tabulator_dff_ext.js bằng Node:
    - Cột chuẩn luôn đứng trước cột mở rộng (kể cả khi ẩn rồi bật lại cột chuẩn hoặc Saved View cũ bị xáo trộn).
    - Tương thích ngược localStorage reconhub_dff_vis_<prefix>.
    - Khi ẩn cột growField ('name'), reconcileColumns tự chuyển widthGrow sang cột dữ liệu đầu tiên còn lại.
    """
    shared_path = (REPO / "app/ui/assets/00_tabulator_shared.js").as_posix()
    dff_path = (REPO / "app/ui/assets/00_tabulator_dff_ext.js").as_posix()

    node_script = f"""
const fs = require("fs");
const store = {{}};
global.window = {{}};
global.localStorage = {{
  getItem: (k) => (Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null),
  setItem: (k, v) => {{ store[k] = String(v); }},
  removeItem: (k) => {{ delete store[k]; }},
}};
global.document = {{
  addEventListener: () => {{}},
  getElementById: () => null,
}};

eval(fs.readFileSync({json.dumps(shared_path)}, "utf8"));
eval(fs.readFileSync({json.dumps(dff_path)}, "utf8"));

const S = window.ReconTabulatorShared;
const D = window.ReconTabulatorDFF;

const baseCols = [
  {{ field: "code", label: "Mã báo cáo", width: 155, locked: true }},
  {{ field: "name", label: "Tên báo cáo", width: null }},
  {{ field: "model_code", label: "Semantic Model", width: 150 }},
  {{ field: "version_label", label: "Phiên bản", width: 90 }},
  {{ field: "status", label: "Trạng thái", width: 130 }},
];
const extCols = [
  {{ field: "ext__F8", label: "Trường 8", default_visible: true }},
  {{ field: "ext__F9", label: "Trường 9", default_visible: false }},
];

// 1. Tương thích ngược dữ liệu cũ reconhub_dff_vis_rs
localStorage.setItem("reconhub_dff_vis_rs", JSON.stringify({{ ext__F8: false, ext__F9: true }}));
const visBase1 = D.getVisibleBaseColumns("rs", baseCols);
const visExt1 = D.getVisibleExtColumns("rs", extCols);

// 2. Ẩn 'model_code' và 'name', bật cả F8 & F9
D.setVisibilityMap("rs", {{
  code: false, // locked=true phải vẫn giữ hiển thị!
  name: false,
  model_code: false,
  version_label: true,
  status: true,
  ext__F8: true,
  ext__F9: true,
}});
const visBaseHidden = D.getVisibleBaseColumns("rs", baseCols);
const visExtAll = D.getVisibleExtColumns("rs", extCols);
const layoutHidden = D.mergeLayoutWithAllColumns(
  [
    {{ field: "actions", width: 110 }},
    {{ field: "code", width: 155 }},
    {{ field: "version_label", width: 95 }},
    {{ field: "status", width: 130 }},
    {{ field: "ext__F8", width: 160 }},
    {{ field: "ext__F9", width: 140 }},
    {{ field: "dff_open", width: 84 }},
  ],
  baseCols,
  visBaseHidden,
  visExtAll,
  {{ actionsPosition: "left", actionsWidth: 110, hasDff: true }}
);

// 3. Bật lại 'model_code' (vốn không có trong layoutHidden): phải chèn vào vùng base (trước ext__F8, ext__F9)!
D.setVisibilityMap("rs", {{
  code: true,
  name: false,
  model_code: true,
  version_label: true,
  status: true,
  ext__F8: true,
  ext__F9: true,
}});
const visBaseReenabled = D.getVisibleBaseColumns("rs", baseCols);
const layoutReenabled = D.mergeLayoutWithAllColumns(
  layoutHidden,
  baseCols,
  visBaseReenabled,
  visExtAll,
  {{ actionsPosition: "left", actionsWidth: 110, hasDff: true }}
);

// 4. Kể cả khi rawLayout cũ để ext__F8 đứng trước status, mergeLayoutWithAllColumns vẫn xếp toàn bộ base trước ext
const scrambledRaw = [
  {{ field: "actions", width: 110 }},
  {{ field: "code", width: 155 }},
  {{ field: "ext__F8", width: 175 }},
  {{ field: "status", width: 130 }},
  {{ field: "version_label", width: 95 }},
  {{ field: "dff_open", width: 84 }},
];
const layoutUnscrambled = D.mergeLayoutWithAllColumns(
  scrambledRaw,
  baseCols,
  visBaseReenabled,
  [extCols[0]],
  {{ actionsPosition: "left", actionsWidth: 110, hasDff: true }}
);

// 5. Khi 'name' (growField) bị ẩn, reconcileColumns tự cấp widthGrow cho cột dữ liệu đầu tiên ('code')
const allDefs = [
  {{ field: "actions", width: 110 }},
  {{ field: "code", width: 155 }},
  {{ field: "model_code", width: 150 }},
  {{ field: "ext__F8", width: 140 }},
  {{ field: "dff_open", width: 84 }},
];
const reconciledNoName = S.reconcileColumns(allDefs, [
  {{ field: "actions", width: 110 }},
  {{ field: "code", width: 155 }},
  {{ field: "model_code", width: 150 }},
  {{ field: "ext__F8", width: 140 }},
  {{ field: "dff_open", width: 84 }},
], {{ growField: "name" }});

// 6. clearVisibilityOverrides xóa sạch cả key mới lẫn key cũ
D.clearVisibilityOverrides("rs");

console.log(JSON.stringify({{
  visBase1: visBase1.map(c => c.field),
  visExt1: visExt1.map(c => c.field),
  visBaseHidden: visBaseHidden.map(c => c.field),
  layoutHidden: layoutHidden.map(c => c.field),
  layoutReenabled: layoutReenabled.map(c => c.field),
  layoutUnscrambled: layoutUnscrambled.map(c => c.field),
  preservedF8Width: layoutUnscrambled.find(c => c.field === "ext__F8").width,
  growColWhenNameHidden: reconciledNoName.find(c => c.widthGrow) ? reconciledNoName.find(c => c.widthGrow).field : null,
  afterClearExt: D.getVisibleExtColumns("rs", extCols).map(c => c.field),
}}));
"""
    proc = subprocess.run(
        ["node", "-e", node_script],
        capture_output=True,
        text=True,
        check=True,
        encoding="utf-8",
    )
    res = json.loads(proc.stdout.strip())

    # 1. Đọc đúng dữ liệu legacy reconhub_dff_vis_rs
    assert res["visBase1"] == ["code", "name", "model_code", "version_label", "status"]
    assert res["visExt1"] == ["ext__F9"]

    # 2. Cột locked 'code' vẫn giữ hiển thị dù map ghi false
    assert res["visBaseHidden"] == ["code", "version_label", "status"]
    assert res["layoutHidden"] == [
        "actions",
        "code",
        "version_label",
        "status",
        "ext__F8",
        "ext__F9",
        "dff_open",
    ]

    # 3. Bật lại 'model_code' -> nằm đúng giữa 'code' và 'version_label', TRƯỚC ext__F8 & ext__F9!
    assert res["layoutReenabled"] == [
        "actions",
        "code",
        "model_code",
        "version_label",
        "status",
        "ext__F8",
        "ext__F9",
        "dff_open",
    ]

    # 4. Layout bị xáo trộn vẫn được gom vùng cột chuẩn trước, cột mở rộng sau, giữ nguyên độ rộng đã kéo (175px)
    assert res["layoutUnscrambled"] == [
        "actions",
        "code",
        "model_code",
        "status",
        "version_label",
        "ext__F8",
        "dff_open",
    ]
    assert res["preservedF8Width"] == 175

    # 5. Fallback widthGrow khi ẩn cột 'name'
    assert res["growColWhenNameHidden"] == "code"

    # 6. Sau khi clearVisibilityOverrides -> quay về default_visible (chỉ ext__F8)
    assert res["afterClearExt"] == ["ext__F8"]


def test_future_screen_guard_all_saved_view_and_table_pickers_support_all_columns() -> None:
    """Guard tự động cho hiện tại và tương lai:
    1. Không còn nhãn cũ 'Cột mở rộng (' trong toàn bộ app/ui/.
    2. Mọi trang trong app/ui/pages/ gọi saved_view_toolbar('<prefix>') bắt buộc có controller JS
       gắn mountColumnPicker / pickerBaseCols cho đúng '<prefix>'.
    3. Mọi trang dùng table_column_picker / dff_table_column_picker bắt buộc truyền base_cols không rỗng.
    """
    import re

    old_btn_pattern = re.compile(r'Cột mở rộng\s*\(\s*(?:\d|\{|"|\')')
    for ui_file in sorted((REPO / "app/ui").rglob("*")):
        if ui_file.suffix in (".py", ".js"):
            content = ui_file.read_text(encoding="utf-8")
            assert not old_btn_pattern.search(content), f"Còn nhãn nút cũ 'Cột mở rộng (k/N)' trong {ui_file}"

    fd_src = (REPO / "app/ui/pages/form_designer.py").read_text(encoding="utf-8")
    assert "nút Ẩn/hiện cột trên bảng" in fd_src

    # Thu thập toàn bộ prefix của saved_view_toolbar("<prefix>") trong app/ui/pages/*.py
    found_prefixes: dict[str, str] = {}
    sv_pattern = re.compile(r'saved_view_toolbar\(\s*["\']([a-zA-Z0-9_-]+)["\']')
    for page_file in sorted((REPO / "app/ui/pages").glob("*.py")):
        src = page_file.read_text(encoding="utf-8")
        for m in sv_pattern.finditer(src):
            found_prefixes[m.group(1)] = page_file.name

    assert set(found_prefixes.keys()) >= {"rs", "rm", "tmpl", "batches", "viewer", "rruns"}

    all_js = "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((REPO / "app/ui/assets").glob("*.js"))
    )
    for prefix, page_name in found_prefixes.items():
        has_mount = (
            f'mountColumnPicker(this, "{prefix}"' in all_js
            or f'mountColumnPicker(self, "{prefix}"' in all_js
            or f'colPickerPrefix: "{prefix}"' in all_js
            or f'dffPrefix: "{prefix}"' in all_js
        )
        assert has_mount, (
            f"Trang {page_name} dùng saved_view_toolbar('{prefix}') nhưng chưa gắn mountColumnPicker cho '{prefix}'!"
        )

    # Mọi trang dmc.Table có picker (data_sources.py, lookups.py, hoặc trang mới tương lai) phải khai báo BASE_COLS
    for page_file in sorted((REPO / "app/ui/pages").glob("*.py")):
        src = page_file.read_text(encoding="utf-8")
        if "table_column_picker(" in src or "dff_table_column_picker(" in src:
            assert "base_cols" in src or "_BASE_TABLE_COLS" in src, (
                f"Trang {page_file.name} dùng bộ chọn cột dmc.Table nhưng chưa truyền danh sách cột chuẩn (base_cols)!"
            )


@pytest.mark.skipif(shutil.which("node") is None, reason="Cần Node.js để chạy kiểm thử runtime JS")
def test_all_6_js_controllers_mount_picker_and_prioritize_base_columns_before_ext() -> None:
    """Kiểm thử thực thi cả 6 controller JS (4 Tabulator DFF + Report Viewer + Report Runs AG Grid)."""
    assets_dir = REPO / "app/ui/assets"
    js_files = [
        (assets_dir / "00_tabulator_shared.js").as_posix(),
        (assets_dir / "00_tabulator_dff_ext.js").as_posix(),
        (assets_dir / "report_studio_tabulator.js").as_posix(),
        (assets_dir / "report_models_tabulator.js").as_posix(),
        (assets_dir / "templates_tabulator.js").as_posix(),
        (assets_dir / "batches_tabulator.js").as_posix(),
        (assets_dir / "viewer_tabulator.js").as_posix(),
        (assets_dir / "report_runs_views.js").as_posix(),
    ]

    node_script = f"""
const fs = require("fs");
const store = {{}};
const elements = {{}};

function makeEl(id, tag) {{
  return {{
    id: id || "",
    tagName: (tag || "DIV").toUpperCase(),
    className: "",
    style: {{}},
    textContent: "",
    innerHTML: "",
    isConnected: true,
    offsetParent: {{}},
    children: [],
    attrs: {{}},
    listeners: {{}},
    setAttribute(k, v) {{ this.attrs[k] = String(v); }},
    getAttribute(k) {{ return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }},
    addEventListener(ev, fn) {{ this.listeners[ev] = fn; }},
    appendChild(ch) {{
      this.children.push(ch);
      ch.parentNode = this;
      if (ch.id) elements[ch.id] = ch;
      return ch;
    }},
    removeChild(ch) {{
      this.children = this.children.filter(x => x !== ch);
    }},
    getBoundingClientRect() {{ return {{ top: 10, bottom: 38, left: 20, width: 120, height: 28 }}; }},
    querySelectorAll() {{ return []; }},
  }};
}}

[
  "rs-tab", "rs-ext-cols-slot",
  "rm-tab", "rm-ext-cols-slot",
  "tmpl-tab", "tmpl-ext-cols-slot",
  "batches-tab", "batches-ext-cols-slot",
  "viewer-tabulator-table", "viewer-ext-cols-slot",
  "report-runs-grid", "rruns-ext-cols-slot"
].forEach(id => {{ elements[id] = makeEl(id, "DIV"); }});

global.window = {{
  innerHeight: 900,
  innerWidth: 1440,
}};
global.localStorage = {{
  getItem: (k) => (Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null),
  setItem: (k, v) => {{ store[k] = String(v); }},
  removeItem: (k) => {{ delete store[k]; }},
}};
global.document = {{
  body: makeEl("body", "BODY"),
  addEventListener: () => {{}},
  createElement: (tag) => makeEl("", tag),
  getElementById: (id) => elements[id] || null,
}};
global.Tabulator = function(sel, opts) {{
  this.element = elements[sel.slice(1)];
  this._cols = (opts.columns || []).slice();
  this._handlers = {{}};
  this.on = (ev, fn) => {{ this._handlers[ev] = fn; }};
  this.setColumns = (cols) => {{ this._cols = cols.slice(); }};
  this.getColumns = () => this._cols.map(c => ({{
    getField: () => c.field,
    getWidth: () => c.width || 120,
  }}));
  this.redraw = () => {{}};
  this.destroy = () => {{}};
}};

{json.dumps(js_files)}.forEach(f => eval(fs.readFileSync(f, "utf8")));

// 1. Report Studio: có 6 cột chuẩn + 1 cột mở rộng -> tổng 7 cột, ẩn 'model_code' rồi bật lại vẫn đứng trước ext__DEPT
window.reportStudioTabulator.init("rs-tab", [{{ id: 1, code: "R1", has_dff: true }}], true, [], [
  {{ field: "ext__DEPT", label: "Đơn vị", default_visible: true }}
]);
window.reportStudioTabulator.table._handlers.tableBuilt();
const rsBtnInitial = elements["rs-ext-cols-btn"].innerHTML;

window.ReconTabulatorDFF.setVisibilityMap("rs", {{
  code: true, name: true, model_code: false, version_label: true, visual_count: true, status: true, ext__DEPT: true
}});
window.reportStudioTabulator.rebuildColumns();
const rsColsHidden = window.reportStudioTabulator.table._cols.map(c => c.field);

window.ReconTabulatorDFF.setVisibilityMap("rs", {{
  code: true, name: true, model_code: true, version_label: true, visual_count: true, status: true, ext__DEPT: true
}});
window.reportStudioTabulator.rebuildColumns();
const rsColsReenabled = window.reportStudioTabulator.table._cols.map(c => c.field);

// 2. Templates, Report Models, Batches & Viewer khi extCols=[] vẫn hiện nút 'Ẩn/hiện cột'
window.templatesTabulator.init("tmpl-tab", [{{ id: 1, code: "T1" }}], true, []);
window.templatesTabulator.table._handlers.tableBuilt();
window.reportModelsTabulator.init("rm-tab", [{{ id: 1, code: "M1" }}], true, []);
window.reportModelsTabulator.table._handlers.tableBuilt();
window.batchesTabulator.init("batches-tab", [{{ id: 1, code: "B1" }}], true, []);
window.batchesTabulator.table._handlers.tableBuilt();
window.viewerTabulator.init("viewer-tabulator-table", {{
  storage_key: "reconhub_viewer_views_rpt_10",
  columns: [
    {{ field: "INVOICE_NO", title: "Số hóa đơn" }},
    {{ field: "AMOUNT", title: "Số tiền", data_type: "MONEY" }},
    {{ field: "BRANCH", title: "Chi nhánh" }},
  ],
  rows: [{{ INVOICE_NO: "HD01", AMOUNT: "100", BRANCH: "HCM" }}],
}});
window.viewerTabulator.table._handlers.tableBuilt();

// Ẩn cột 'AMOUNT' trên Viewer
window.ReconTabulatorDFF.setVisibilityMap("viewer:reconhub_viewer_views_rpt_10", {{
  INVOICE_NO: true, AMOUNT: false, BRANCH: true
}});
window.viewerTabulator.rebuildColumns();
const viewerColsAfterHide = window.viewerTabulator.table._cols.map(c => c.field);

// 3. Report Runs (đã đồng bộ sang Tabulator Interactive Grid: 11 cột dữ liệu + cột Thao tác)
window.reportRunsViews.initOrUpdate("report-runs-grid", [{{ id: 19, run: "#19", report: "BC1" }}], true);
window.reportRunsViews.table._handlers.tableBuilt();
const rrunsBtnInit = elements["rruns-ext-cols-btn"] ? elements["rruns-ext-cols-btn"].innerHTML : "";
window.ReconTabulatorDFF.setVisibilityMap("rruns", {{
  run: true, report: true, category: false, runner: true, rows: true,
  status: true, started: true, finished: true, duration: true, file: true, params: false
}});
window.reportRunsViews.rebuildColumns();
const rrunsColsAfterHide = window.reportRunsViews.table._cols.map(c => c.field);

console.log(JSON.stringify({{
  rsBtnInitial,
  rsColsHidden,
  rsColsReenabled,
  tmplHasBtn: !!elements["tmpl-ext-cols-btn"] && elements["tmpl-ext-cols-btn"].innerHTML.includes("Ẩn/hiện cột (8/8)"),
  rmHasBtn: !!elements["rm-ext-cols-btn"] && elements["rm-ext-cols-btn"].innerHTML.includes("Ẩn/hiện cột (6/6)"),
  batchesHasBtn: !!elements["batches-ext-cols-btn"] && elements["batches-ext-cols-btn"].innerHTML.includes("Ẩn/hiện cột (5/5)"),
  viewerHasBtn: !!elements["viewer-ext-cols-btn"] && elements["viewer-ext-cols-btn"].innerHTML.includes("Ẩn/hiện cột (3/3)"),
  viewerColsAfterHide,
  rrunsHasBtn: rrunsBtnInit.includes("Ẩn/hiện cột (11/11)"),
  rrunsColsAfterHide,
}}));
"""
    proc = subprocess.run(
        ["node", "-e", node_script],
        capture_output=True,
        text=True,
        check=True,
        encoding="utf-8",
    )
    res = json.loads(proc.stdout.strip())

    assert "Ẩn/hiện cột (7/7)" in res["rsBtnInitial"]
    assert res["rsColsHidden"] == [
        "actions",
        "code",
        "name",
        "version_label",
        "visual_count",
        "status",
        "ext__DEPT",
        "dff_open",
    ]
    assert res["rsColsReenabled"] == [
        "actions",
        "code",
        "name",
        "model_code",
        "version_label",
        "visual_count",
        "status",
        "ext__DEPT",
        "dff_open",
    ]
    assert res["tmplHasBtn"] is True
    assert res["rmHasBtn"] is True
    assert res["batchesHasBtn"] is True
    assert res["viewerHasBtn"] is True
    assert res["viewerColsAfterHide"] == ["INVOICE_NO", "BRANCH"]
    assert res["rrunsHasBtn"] is True
    assert "category" not in res["rrunsColsAfterHide"]
    assert "params" not in res["rrunsColsAfterHide"]
    assert res["rrunsColsAfterHide"][0] == "actions"


def test_dmc_tables_data_sources_and_lookups_hide_show_base_and_ext_aligned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm tra /data-sources và /lookups (dmc.Table):
    - Hiện nút 'Ẩn/hiện cột (k/N)' ngay cả khi chưa có trường EXT.
    - Ẩn/hiện cột chuẩn + cột mở rộng giữ số lượng TableTh == số lượng TableTd từng dòng.
    - Cột chuẩn luôn đứng trước cột mở rộng, Mở rộng và Thao tác đứng cuối.
    """
    from types import SimpleNamespace

    import app.ui.pages.data_sources as ds_page
    import app.ui.pages.lookups as lk_page
    from app.core.context import Ctx, Role

    admin = Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN])

    # 1. /data-sources khi ext_cols=[] vẫn có 'Ẩn/hiện cột (8/8)'
    sample_ds = [
        {
            "id": 10,
            "name": "ORA_FIN",
            "env": "DEV",
            "host": "10.0.0.1",
            "port": 1521,
            "service_name": "ORCL",
            "username": "RECON_RO",
            "default_schema": "FIN",
            "last_check_status": "RO_OK",
            "last_check_ms": 12,
            "template_count": 3,
            "is_active": True,
            "has_dff": True,
            "ext__SLA": "GOLD",
        }
    ]
    ds_no_ext = ds_page.render_data_sources_table(sample_ds, ext_cols=[], ext_vis_map=None)
    assert "Ẩn/hiện cột (8/8)" in str(ds_no_ext)

    # Ẩn 3 cột chuẩn (host_service, schema, last_check) khi có 1 cột EXT (ext__SLA):
    # Tổng 9 cột -> còn 6 cột hiển thị, TableTh == TableTd, cột chuẩn đứng trước 'Mức SLA'
    ext_specs = [{"code": "SLA", "field": "ext__SLA", "label": "Mức SLA", "data_type": "TEXT", "default_visible": True}]
    vis_ds = {
        "is_active": True,
        "name": True,
        "env": True,
        "host_service": False,
        "username": True,
        "schema": False,
        "last_check": False,
        "template_count": True,
        "ext__SLA": True,
    }
    ds_custom = ds_page.render_data_sources_table(sample_ds, ext_cols=ext_specs, ext_vis_map=vis_ds)
    assert "Ẩn/hiện cột (6/9)" in str(ds_custom)
    ds_ths = [getattr(n, "children", None) for n in _walk(ds_custom) if type(n).__name__ == "TableTh"]
    ds_tbody = next(n for n in _walk(ds_custom) if type(n).__name__ == "TableTbody")
    ds_first_tr = ds_tbody.children[0]
    assert len(ds_ths) == len(ds_first_tr.children)
    assert ds_ths == ["Kích hoạt", "Tên nguồn", "Môi trường", "User", "Sử dụng", "Mức SLA", "Mở rộng", "Thao tác"]

    # 2. /lookups bảng Lookup Code
    monkeypatch.setattr(
        lk_page,
        "list_lookup_codes",
        lambda *_a, **_kw: SimpleNamespace(
            ok=True,
            data=[
                {
                    "lookup_type": "ISSUE_STATUS",
                    "lookup_code": "OPEN",
                    "meaning": "Đang mở",
                    "color_badge": "blue",
                    "icon_name": "lucide:circle",
                    "display_order": 1,
                    "is_active": "Y",
                    "is_system": "Y",
                    "ext_attrs": '{"SLA_HOURS": "8"}',
                }
            ],
        ),
    )
    monkeypatch.setattr(
        lk_page,
        "enrich_rows_with_ext_columns",
        lambda _ctx, _ent, rows, **_kw: (
            [{**r, "ext__SLA_HOURS": "8", "has_dff": True} for r in rows],
            [{"code": "SLA_HOURS", "field": "ext__SLA_HOURS", "label": "SLA giờ", "default_visible": True}],
        ),
    )
    monkeypatch.setattr(
        lk_page,
        "get_all_published_ext_columns",
        lambda _ent: [{"code": "SLA_HOURS", "field": "ext__SLA_HOURS", "label": "SLA giờ", "default_visible": True}],
    )

    vis_lk = {
        "stt": False,
        "lookup_code": True,
        "meaning_badge": True,
        "display_order": False,
        "is_active": True,
        "ext__SLA_HOURS": True,
    }
    picker_lk = lk_page.cb_sync_code_ext_picker_slot(vis_lk, 1)
    assert "Ẩn/hiện cột (4/6)" in str(picker_lk)

    lk_tbl = lk_page.render_code_table(admin, lookup_type="ISSUE_STATUS", ext_vis_map=vis_lk)
    lk_ths = [getattr(n, "children", None) for n in _walk(lk_tbl) if type(n).__name__ == "TableTh"]
    lk_tbody = next(n for n in _walk(lk_tbl) if type(n).__name__ == "TableTbody")
    lk_first_tr = lk_tbody.children[0]
    assert len(lk_ths) == len(lk_first_tr.children)
    assert lk_ths == ["Mã Code", "Nhãn hiển thị / Badge", "Trạng thái", "SLA giờ", "Mở rộng", "Thao tác"]
