"""Automated AST & behavioral regression guards cho Task 118 Pillar 4 (UI Hygiene & DRY):

1. CAND-UI-004: Không có `dmc.Modal(id=X)` hoặc `dmc.Drawer(id=X)` nào chứa phần tử con trùng
   ID slot nội bộ của Mantine v8 (`<X>-body`, `<X>-header`, `<X>-title`).
2. CAND-UI-005: Không có `@callback` / `clientside_callback` nào trộn `Input("<id>", ...)` tĩnh
   luôn có trong `layout()` với một `Input("<id>", ...)` tĩnh khác chỉ xuất hiện ở nhánh render
   có điều kiện (tránh `ReferenceError: A nonexistent object was used in an Input of a Dash callback`),
   kể cả chế độ shellless (`/login`) của `app/ui/layout/shell.py`.
3. Tabulator & Clientside Hygiene: `00_tabulator_shared.js` gom logic dùng chung, `viewer_tabulator.js`
   escape tiêu đề cột chống XSS, xóa hàm chết & JSON thừa trong `/assets/`, và không còn `alert()`/`confirm()`
   trong `clientside_callback`.
4. Shared UI Helpers: `saved_view_modals`, `list_export_email`, `format_short_dt`, `format_iso_minute_dt`,
   và cache `shell.py` theo `str(engine.url)`.
"""

from __future__ import annotations

import ast
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine

REPO_ROOT = Path(__file__).resolve().parents[2]
UI_ROOT = REPO_ROOT / "app" / "ui"
PAGES_DIR = UI_ROOT / "pages"
ASSETS_DIR = UI_ROOT / "assets"


def _walk_components(node: Any) -> Any:
    if node is None or isinstance(node, (str, int, float, bool)):
        return
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk_components(item)
        return
    yield node
    children = getattr(node, "children", None)
    if children is not None:
        yield from _walk_components(children)


def _extract_generated_ids_from_call(call: ast.Call) -> set[str]:
    out: set[str] = set()
    fn = (
        call.func.id
        if isinstance(call.func, ast.Name)
        else (call.func.attr if isinstance(call.func, ast.Attribute) else "")
    )
    if fn == "modal_confirm":
        mid = (
            call.args[0].value
            if (call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str))
            else None
        )
        for kw in call.keywords:
            if kw.arg == "id" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                mid = kw.value.value
        if mid:
            out |= {mid, f"{mid}-cancel", f"{mid}-confirm"}
    elif fn == "saved_view_toolbar":
        pfx = (
            call.args[0].value
            if (call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str))
            else None
        )
        sel_id = bp = notif_id = None
        for kw in call.keywords:
            if kw.arg == "prefix" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                pfx = kw.value.value
            if kw.arg == "select_id" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                sel_id = kw.value.value
            if kw.arg == "btn_prefix" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                bp = kw.value.value
            if kw.arg == "notification_id" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                notif_id = kw.value.value
        if pfx:
            bp = bp or f"{pfx}-btn"
            out |= {
                sel_id or f"{pfx}-view-select",
                notif_id or f"{pfx}-grid-notification",
                f"{bp}-save-view",
                f"{bp}-save-as-view",
                f"{bp}-set-default",
                f"{bp}-reset-default",
                f"{bp}-delete-view",
                f"{pfx}-ext-cols-slot",
            }
    elif fn == "saved_view_modals":
        mpfx = (
            call.args[0].value
            if (call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str))
            else None
        )
        for kw in call.keywords:
            if kw.arg == "modal_prefix" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                mpfx = kw.value.value
        if mpfx:
            out |= {
                f"{mpfx}-save-view-modal",
                f"{mpfx}-new-view-name",
                f"{mpfx}-new-view-default",
                f"{mpfx}-cancel-save-view-btn",
                f"{mpfx}-confirm-save-view-btn",
                f"{mpfx}-delete-view-modal",
                f"{mpfx}-cancel-delete-view-btn",
                f"{mpfx}-confirm-delete-view-btn",
            }
    elif fn == "export_list_menu":
        pfx = (
            call.args[0].value
            if (call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str))
            else None
        )
        for kw in call.keywords:
            if kw.arg == "prefix" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                pfx = kw.value.value
        if pfx:
            out |= {
                f"{pfx}-export-menu-btn",
                f"{pfx}-export-excel-btn",
                f"{pfx}-export-word-btn",
                f"{pfx}-export-pdf-btn",
                f"{pfx}-export-email-btn",
            }
    elif fn == "list_email_modal":
        pfx = (
            call.args[0].value
            if (call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str))
            else None
        )
        for kw in call.keywords:
            if kw.arg == "prefix" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                pfx = kw.value.value
        if pfx:
            out |= {
                f"{pfx}-email-modal",
                f"{pfx}-email-formats",
                f"{pfx}-email-recipients",
                f"{pfx}-email-subject",
                f"{pfx}-email-notes",
                f"{pfx}-email-progress-container",
                f"{pfx}-email-alert",
                f"{pfx}-email-cancel-btn",
                f"{pfx}-email-submit-btn",
            }
    else:
        for kw in call.keywords:
            if kw.arg and kw.arg.endswith("_id") and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                out.add(kw.value.value)
    return out


def test_cand_ui_004_no_modal_or_drawer_slot_id_collisions() -> None:
    """CAND-UI-004: dmc.Modal / dmc.Drawer không có phần tử con trùng ID `<id>-body`, `<id>-header`, `<id>-title`."""
    py_files = sorted(UI_ROOT.rglob("*.py")) + sorted((REPO_ROOT / "app" / "dynamic_form").rglob("*.py"))
    collisions: list[str] = []

    for p in py_files:
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = (
                node.func.attr
                if isinstance(node.func, ast.Attribute)
                else (node.func.id if isinstance(node.func, ast.Name) else "")
            )
            if fn not in ("Modal", "Drawer"):
                continue
            container_id: str | None = None
            for kw in node.keywords:
                if kw.arg == "id" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    container_id = kw.value.value
            if not container_id:
                continue
            reserved = {f"{container_id}-body", f"{container_id}-header", f"{container_id}-title"}
            for sub in ast.walk(node):
                if sub is node:
                    continue
                if (
                    isinstance(sub, ast.keyword)
                    and sub.arg == "id"
                    and isinstance(sub.value, ast.Constant)
                    and isinstance(sub.value.value, str)
                ):
                    inner_id = sub.value.value
                    if inner_id in reserved:
                        rel = p.relative_to(REPO_ROOT).as_posix()
                        collisions.append(f"{rel}:{sub.value.lineno} {fn}({container_id!r}) -> inner id={inner_id!r}")

    assert not collisions, (
        "Phát hiện phần tử con bên trong dmc.Modal/dmc.Drawer trùng ID slot nội bộ của Mantine v8 (CAND-UI-004):\n"
        + "\n".join(collisions)
    )


def test_cand_ui_005_no_mixed_layout_and_conditional_static_inputs() -> None:
    """CAND-UI-005: Callback không được trộn static Input luôn có trong layout() với static Input chỉ render động."""
    violations: list[str] = []

    for p in sorted(PAGES_DIR.glob("*.py")):
        if p.name == "__init__.py":
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        func_ids: dict[str, set[str]] = defaultdict(set)
        func_calls: dict[str, set[str]] = defaultdict(set)
        module_ids: set[str] = set()

        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                for sub in ast.walk(node):
                    if (
                        isinstance(sub, ast.keyword)
                        and sub.arg == "id"
                        and isinstance(sub.value, ast.Constant)
                        and isinstance(sub.value.value, str)
                    ):
                        func_ids[node.name].add(sub.value.value)
                    if isinstance(sub, ast.Call):
                        func_ids[node.name] |= _extract_generated_ids_from_call(sub)
                        if isinstance(sub.func, ast.Name):
                            func_calls[node.name].add(sub.func.id)
            else:
                for sub in ast.walk(node):
                    if (
                        isinstance(sub, ast.keyword)
                        and sub.arg == "id"
                        and isinstance(sub.value, ast.Constant)
                        and isinstance(sub.value.value, str)
                    ):
                        module_ids.add(sub.value.value)
                    if isinstance(sub, ast.Call):
                        module_ids |= _extract_generated_ids_from_call(sub)

        reachable: set[str] = set()
        stack = ["layout"]
        while stack:
            fn = stack.pop()
            if fn in reachable:
                continue
            reachable.add(fn)
            stack.extend(set(func_calls.get(fn, ())) - reachable)

        layout_ids = set(module_ids)
        for fn in reachable:
            layout_ids |= func_ids.get(fn, set())
        non_layout_ids: set[str] = set()
        for fn, ids in func_ids.items():
            if fn not in reachable:
                non_layout_ids |= ids
        only_dynamic_ids = non_layout_ids - layout_ids

        for walk_node in ast.walk(tree):
            if not isinstance(walk_node, ast.Call):
                continue
            cname = (
                walk_node.func.id
                if isinstance(walk_node.func, ast.Name)
                else (walk_node.func.attr if isinstance(walk_node.func, ast.Attribute) else "")
            )
            if cname not in ("callback", "clientside_callback"):
                continue
            all_args = list(walk_node.args)
            for kw in walk_node.keywords:
                if isinstance(kw.value, (ast.List, ast.Tuple)):
                    all_args.extend(kw.value.elts)
                else:
                    all_args.append(kw.value)
            ins: list[tuple[str, int]] = []
            for arg in all_args:
                if isinstance(arg, ast.Call):
                    aname = (
                        arg.func.id
                        if isinstance(arg.func, ast.Name)
                        else (arg.func.attr if isinstance(arg.func, ast.Attribute) else "")
                    )
                    if aname == "Input" and arg.args and isinstance(arg.args[0], ast.Constant) and isinstance(arg.args[0].value, str):
                        ins.append((arg.args[0].value, arg.lineno))
            dyn_ins = [(cid, ln) for cid, ln in ins if cid in only_dynamic_ids]
            lay_ins = [cid for cid, _ in ins if cid in layout_ids]
            if dyn_ins and lay_ins:
                violations.append(
                    f"{p.name}: static layout Inputs {lay_ins} trộn chung với dynamic-only Inputs {dyn_ins}"
                )

    assert not violations, (
        "Phát hiện callback trộn static Input trong layout() với static Input chỉ có ở nhánh động (CAND-UI-005):\n"
        + "\n".join(violations)
    )


def test_shell_shellless_placeholders_and_url_keyed_caches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shell ở trang `/login` (shellless) hoặc `ctx=None` vẫn có đủ ID của chuông thông báo và cache theo URL."""
    import app.ui.layout.shell as shell_mod

    monkeypatch.setattr(shell_mod, "get_current_ctx", lambda: None)
    shellless = shell_mod.render_app_shell("/login", False)
    shellless_ids = {
        getattr(n, "id", None)
        for n in _walk_components(shellless)
        if isinstance(getattr(n, "id", None), str)
    }
    for req_id in ("app-notif-bell", "app-notif-tabs", "app-notif-panel", "app-notif-indicator"):
        assert req_id in shellless_ids, f"Thiếu placeholder #{req_id} trên shellless (/login)"

    anon_header = shell_mod.create_header(None, "DEV", "/")
    anon_ids = {
        getattr(n, "id", None)
        for n in _walk_components(anon_header)
        if isinstance(getattr(n, "id", None), str)
    }
    for req_id in ("app-notif-bell", "app-notif-tabs", "app-notif-panel", "app-notif-indicator"):
        assert req_id in anon_ids, f"Thiếu placeholder #{req_id} khi ctx=None"

    # Cache theo str(engine.url): 2 Engine riêng cùng trỏ 1 SQLite file vẫn trúng cache (không WeakKeyDictionary miss)
    assert isinstance(shell_mod._SIDEBAR_TABLES_READY, dict)
    assert isinstance(shell_mod._SIDEBAR_TREE_CACHE, dict)
    assert isinstance(shell_mod._MAINT_CACHE, dict)
    assert isinstance(shell_mod._STORAGE_USAGE_CACHE, dict)

    db_file = tmp_path / "shell_cache.db"
    url = f"sqlite:///{db_file.as_posix()}"
    eng1 = create_engine(url)
    eng2 = create_engine(url)
    try:
        from app.db.metadata import metadata

        metadata.create_all(eng1)
        shell_mod.invalidate_shell_meta_cache()
        assert shell_mod._get_cached_maintenance_mode(eng1) is False
        assert str(eng2.url) in shell_mod._MAINT_CACHE
    finally:
        shell_mod.invalidate_sidebar_tree_cache()
        shell_mod.invalidate_shell_meta_cache()
        eng1.dispose()
        eng2.dispose()


def test_batch_def_edit_always_mounts_action_buttons(monkeypatch: pytest.MonkeyPatch) -> None:
    """Trang /batches/<id> ở trạng thái ACTIVE vẫn mount cả bdef-activate-btn (ẩn) và bdef-archive-btn."""
    import app.ui.pages.batch_def_edit as bdef_edit

    monkeypatch.setattr(bdef_edit, "_can_write", lambda _ctx: True)
    res = bdef_edit._populate_info(
        {"id": 10, "code": "B1", "name": "Bộ 1", "status": "ACTIVE", "max_parallel_per_ds": 2, "items": []},
    )
    header = res[0]
    ids_by_style = {
        getattr(n, "id", None): getattr(n, "style", None)
        for n in _walk_components(header)
        if isinstance(getattr(n, "id", None), str)
    }
    assert "bdef-activate-btn" in ids_by_style
    assert "bdef-archive-btn" in ids_by_style
    assert (ids_by_style["bdef-activate-btn"] or {}).get("display") == "none"


def test_tabulator_js_shared_runtime_xss_and_assets_hygiene() -> None:
    """Kiểm tra 00_tabulator_shared.js, escapeHtml tiêu đề viewer_tabulator.js, không có alert() và xóa JSON thừa."""
    shared_js = ASSETS_DIR / "00_tabulator_shared.js"
    assert shared_js.is_file(), "Thiếu app/ui/assets/00_tabulator_shared.js"
    shared_src = shared_js.read_text(encoding="utf-8")
    for token in (
        "window.ReconTabulatorShared",
        "escapeHtml:",
        "createHeaderInputFilter:",
        "createSelectHeaderFilter:",
        "openFloatingMenu:",
        "closeFloatingMenu:",
        "createSavedViewMethods:",
    ):
        assert token in shared_src, token

    viewer_src = (ASSETS_DIR / "viewer_tabulator.js").read_text(encoding="utf-8")
    assert "title: title," not in viewer_src, "viewer_tabulator.js không được gán thô `title: title` (XSS)"
    assert re.search(r"title:\s*self\.(_escapeHtml|escapeHtml)\(", viewer_src), (
        "viewer_tabulator.js phải escape tiêu đề cột"
    )

    dff_ext_src = (ASSETS_DIR / "00_tabulator_dff_ext.js").read_text(encoding="utf-8")
    assert "dffActionButtonHtml" not in dff_ext_src
    assert "dffMenuItem" not in dff_ext_src

    for orphan in (
        "sso_flow_archify.delivery.json",
        "sso_flow_archify.finalize.json",
        "sso_flow_archify.finalize-summary.json",
    ):
        assert not (ASSETS_DIR / orphan).exists(), f"File build trung gian thừa trong /assets/: {orphan}"

    # Không có alert(...) hay confirm(...) trong clientside_callback Python
    bad_dialogs: list[str] = []
    for p in sorted(UI_ROOT.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                cname = (
                    node.func.id
                    if isinstance(node.func, ast.Name)
                    else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
                )
                if cname == "clientside_callback" and node.args and isinstance(node.args[0], ast.Constant):
                    js_code = str(node.args[0].value)
                    if re.search(r"\b(alert|confirm)\s*\(", js_code):
                        bad_dialogs.append(f"{p.relative_to(REPO_ROOT).as_posix()}:{node.lineno}")
    assert not bad_dialogs, f"Không dùng blocking alert()/confirm() trong clientside_callback: {bad_dialogs}"

    # Mọi lời gọi .redraw(true) trong assets/*tabulator*.js phải kiểm tra offsetParent và bọc try/catch
    for js_path in sorted(ASSETS_DIR.glob("*tabulator*.js")):
        js_lines = js_path.read_text(encoding="utf-8").splitlines()
        for idx, line in enumerate(js_lines):
            if ".redraw(true)" in line:
                window_src = "\n".join(js_lines[max(0, idx - 4) : idx + 2])
                assert "offsetParent" in window_src and "try" in window_src, (
                    f"{js_path.name}:{idx + 1}: .redraw(true) thiếu guard offsetParent + try/catch"
                )


def test_shared_saved_view_modals_export_email_and_formatters() -> None:
    """Kiểm tra helper dùng chung saved_view_modals, list_export_email và formatters."""
    from app.ui.components.list_export_email import export_list_menu, list_email_modal
    from app.ui.components.saved_view_toolbar import saved_view_modals
    from app.ui.formatters import format_iso_minute_dt, format_short_dt

    assert format_short_dt(None) == "—"
    assert format_short_dt("2026-12-05T14:35:59") == "05/12 14:35"
    assert format_iso_minute_dt(None) == "—"
    assert format_iso_minute_dt("2026-12-05T14:35:59") == "2026-12-05 14:35"

    modals = saved_view_modals("tmpl")
    modal_dump = json.dumps([m.to_plotly_json() for m in modals], ensure_ascii=False, default=str)
    for mid in (
        "tmpl-save-view-modal",
        "tmpl-new-view-name",
        "tmpl-new-view-default",
        "tmpl-cancel-save-view-btn",
        "tmpl-confirm-save-view-btn",
        "tmpl-delete-view-modal",
        "tmpl-cancel-delete-view-btn",
        "tmpl-confirm-delete-view-btn",
    ):
        assert mid in modal_dump

    exp_menu = export_list_menu("rm")
    em_modal = list_email_modal("rm", title="Gửi danh sách Mô hình báo cáo qua Email", subject_placeholder="vd: ...")
    em_dump = json.dumps([exp_menu.to_plotly_json(), em_modal.to_plotly_json()], ensure_ascii=False, default=str)
    for eid in (
        "rm-export-menu-btn",
        "rm-export-excel-btn",
        "rm-export-word-btn",
        "rm-export-pdf-btn",
        "rm-export-email-btn",
        "rm-email-modal",
        "rm-email-formats",
        "rm-email-recipients",
        "rm-email-subject",
        "rm-email-notes",
        "rm-email-progress-container",
        "rm-email-alert",
        "rm-email-cancel-btn",
        "rm-email-submit-btn",
    ):
        assert eid in em_dump


def test_form_designer_entity_pk_lov_and_badge(monkeypatch: pytest.MonkeyPatch) -> None:
    """Kiểm tra LOV cột khóa chính (PK badge, composite PK, autofill & server validation) ở /form-designer."""
    from types import SimpleNamespace

    from dash import no_update

    from app.core.context import Ctx
    from app.dynamic_form.models import EntityMeta
    from app.ui.pages import form_designer as fd

    # 1. Static metadata resolution (0 live DB reflection cho bảng RECON_APP)
    def _no_db() -> Any:
        raise RuntimeError("Không được mở kết nối DB cho bảng đã có trong app_metadata")

    monkeypatch.setattr("app.ui.pages.form_designer.db_engine.get_recon_engine", _no_db)

    single_opts, single_vals = fd._table_pk_column_options("RECON_LOOKUP_TYPE")
    assert single_opts[0]["value"] == "LOOKUP_TYPE"
    assert single_opts[0]["is_pk"] is True
    assert any(o["value"] == "TYPE_NAME" and o["is_pk"] is False for o in single_opts[1:])
    assert "LOOKUP_TYPE" in single_vals and "TYPE_NAME" in single_vals

    comp_opts, comp_vals = fd._table_pk_column_options("RECON_LOOKUP_CODE")
    assert comp_opts[0] == {
        "value": "LOOKUP_TYPE,LOOKUP_CODE",
        "label": "LOOKUP_TYPE, LOOKUP_CODE",
        "is_pk": True,
        "pk_kind": "composite",
    }
    assert comp_opts[1]["value"] == "LOOKUP_TYPE" and comp_opts[1]["is_pk"] is True
    assert comp_opts[2]["value"] == "LOOKUP_CODE" and comp_opts[2]["is_pk"] is True
    assert any(o["value"] == "MEANING" and o["is_pk"] is False for o in comp_opts[3:])
    assert "LOOKUP_TYPE,LOOKUP_CODE" in comp_vals

    empty_opts, empty_vals = fd._table_pk_column_options(None, "LEGACY_PK")
    assert empty_opts[0] == {"value": "ID", "label": "ID", "is_pk": True}
    assert empty_opts[1]["value"] == "LEGACY_PK"
    assert empty_vals == {"ID"}

    # 2. JS renderOption helper đăng ký vào window.dashMantineFunctions và vẽ badge PK
    dnd_src = (ASSETS_DIR / "form_designer_dnd.js").read_text(encoding="utf-8")
    assert "window.dashMantineFunctions" in dnd_src
    assert "renderEntityPkOption" in dnd_src
    assert "data-pk-badge" in dnd_src

    fd_src = (PAGES_DIR / "form_designer.py").read_text(encoding="utf-8")
    assert '"renderEntityPkOption"' in fd_src

    # 3. Callbacks _open_entity_modal, _autofill_entity_pk và _handle_master_entity_actions
    admin_ctx = Ctx(user_id=1, username="admin", full_name="Admin", roles=["ADMIN"])
    monkeypatch.setattr(fd, "get_current_ctx", lambda: admin_ctx)
    monkeypatch.setattr(fd, "is_admin", lambda _ctx: True)

    monkeypatch.setattr(
        fd,
        "dash_ctx",
        SimpleNamespace(
            triggered_id="fd-add-ent-btn",
            triggered=[{"prop_id": "fd-add-ent-btn.n_clicks", "value": 1}],
        ),
    )
    add_res = fd._open_entity_modal(1, [])
    assert add_res[0] is True
    assert add_res[1] == "new"
    assert add_res[6] == [{"value": "ID", "label": "ID", "is_pk": True}]
    assert add_res[7] == "ID"

    monkeypatch.setattr(
        fd,
        "dash_ctx",
        SimpleNamespace(
            triggered_id={"type": "fd-ent-edit", "code": "LOOKUP_CODE"},
            triggered=[{"prop_id": '{"code":"LOOKUP_CODE","type":"fd-ent-edit"}.n_clicks', "value": 1}],
        ),
    )
    monkeypatch.setattr(
        "app.ui.pages.form_designer.repo.get_entity",
        lambda code, use_cache=False: EntityMeta(
            entity_code=code,
            entity_name="Danh mục",
            table_name="RECON_LOOKUP_CODE",
            pk_column="LOOKUP_TYPE,LOOKUP_CODE",
            ext_column="EXT_ATTRS",
            menu_code="lookups",
        ),
    )
    edit_res = fd._open_entity_modal(0, [1])
    assert edit_res[1] == "edit"
    assert edit_res[6][0]["value"] == "LOOKUP_TYPE,LOOKUP_CODE"
    assert edit_res[7] == "LOOKUP_TYPE,LOOKUP_CODE"

    auto_new_opts, auto_new_val = fd._autofill_entity_pk("RECON_LOOKUP_TYPE", "new", "ID")
    assert auto_new_val == "LOOKUP_TYPE"
    assert auto_new_opts[0]["value"] == "LOOKUP_TYPE"

    auto_edit_keep_opts, auto_edit_keep_val = fd._autofill_entity_pk("RECON_TEMPLATE", "edit", "CODE")
    assert auto_edit_keep_val == "CODE"
    assert any(o["value"] == "CODE" for o in auto_edit_keep_opts)

    _, auto_edit_reset_val = fd._autofill_entity_pk("RECON_LOOKUP_TYPE", "edit", "CODE")
    assert auto_edit_reset_val == "LOOKUP_TYPE"

    # Server validation từ chối cột PK không thuộc bảng
    monkeypatch.setattr(fd, "_all_db_tables", lambda: ["RECON_LOOKUP_TYPE"])
    monkeypatch.setattr(
        fd,
        "dash_ctx",
        SimpleNamespace(
            triggered_id="fd-ent-save-btn",
            triggered=[{"prop_id": "fd-ent-save-btn.n_clicks", "value": 1}],
        ),
    )
    bad_save = fd._handle_master_entity_actions(
        1,
        None,
        [],
        "TEST_ENT",
        "Test Entity",
        "RECON_LOOKUP_TYPE",
        "NOT_A_COLUMN",
        "EXT_ATTRS",
        "",
        "LOV",
    )
    assert bad_save[0] is no_update
    assert "không thuộc bảng" in json.dumps(bad_save[-1], ensure_ascii=False)

