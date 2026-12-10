"""Unit tests Bước 5 (Task 999) — Giao diện Trang /ai-playbook, Tabulator JS, Token CSS & Callbacks."""

from __future__ import annotations

import ast
import base64
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from dash import no_update
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from app.core.config import get_settings
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.engine import dispose_db_engines
from app.db.helpers import pk_from_insert
from app.db.metadata import (
    metadata,
    recon_role,
    recon_role_menu,
    recon_user,
    recon_user_role,
)
from app.schemas.ai_playbook import KB_AI_TARGETS
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache
from app.ui.menus import ROLE_MENUS_SEED
from app.ui.pages import ai_playbook as kb_page

ROOT = Path(__file__).resolve().parents[2]
PAGE_PY = ROOT / "app" / "ui" / "pages" / "ai_playbook.py"
ASSET_JS = ROOT / "app" / "ui" / "assets" / "ai_playbook.js"
CUSTOM_CSS = ROOT / "app" / "ui" / "assets" / "custom.css"

_HEX_COLOR_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
_JS_STRING_RE = re.compile(r'(["\'])(?:\\.|(?!\1).)*\1')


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


def _index_by_id(root: Any) -> dict[Any, Any]:
    out: dict[Any, Any] = {}
    for comp in _walk_components(root):
        cid = getattr(comp, "id", None)
        if cid is not None:
            out[cid] = comp
    return out


@pytest.fixture()
def kb_ui_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_file = tmp_path / "ai_playbook_ui.db"
    url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", url)

    get_settings.cache_clear()
    dispose_db_engines()
    clear_perm_cache()

    eng: Engine = create_engine(url)
    metadata.create_all(eng)
    sync_from_code(eng)

    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: eng)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: eng)
    monkeypatch.setattr("app.services.ai_playbook.get_recon_engine", lambda: eng)

    now = utc_now_naive()
    with eng.begin() as conn:
        role_ids: dict[str, int] = {}
        for code, name, is_sys in [
            ("ADMIN", "Quản trị viên", "Y"),
            ("TEMPLATE_OWNER", "Chủ template", "N"),
            ("OPERATOR", "Vận hành", "N"),
        ]:
            res = conn.execute(
                recon_role.insert().values(
                    CODE=code,
                    NAME=name,
                    IS_SYSTEM=is_sys,
                    IS_ACTIVE="Y",
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_BY="system",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            role_ids[code] = pk_from_insert(res)

        for rcode, menus in ROLE_MENUS_SEED.items():
            if rcode not in role_ids:
                continue
            for mcode in menus:
                conn.execute(
                    recon_role_menu.insert().values(
                        ROLE_ID=role_ids[rcode],
                        MENU_CODE=mcode,
                        GRANTED_BY="system",
                        GRANTED_AT=now,
                    )
                )

        users: dict[str, Ctx] = {}
        for uname, fname, rcode in [
            ("admin_ui", "Quản trị UI", "ADMIN"),
            ("owner_ui", "Chủ template UI", "TEMPLATE_OWNER"),
            ("oper_ui", "Vận hành UI", "OPERATOR"),
        ]:
            u_res = conn.execute(
                recon_user.insert().values(
                    USERNAME=uname,
                    FULL_NAME=fname,
                    EMAIL=f"{uname}@reconhub.local",
                    PASSWORD_HASH="hashed",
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
            uid = pk_from_insert(u_res)
            conn.execute(
                recon_user_role.insert().values(
                    USER_ID=uid,
                    ROLE_ID=role_ids[rcode],
                    ASSIGNED_BY="system",
                    ASSIGNED_AT=now,
                    CREATED_AT=now,
                )
            )
            users[rcode] = Ctx(user_id=uid, username=uname, full_name=fname, roles=[rcode])

    clear_perm_cache()
    try:
        yield {
            "engine": eng,
            "admin": users["ADMIN"],
            "owner": users["TEMPLATE_OWNER"],
            "operator": users["OPERATOR"],
        }
    finally:
        clear_perm_cache()
        eng.dispose()


class TestAiPlaybookStaticGuards:
    def test_zero_hex_zero_emoji_zero_bang_zero_forbidden_imports(self) -> None:
        py_src = PAGE_PY.read_text(encoding="utf-8")
        js_src = ASSET_JS.read_text(encoding="utf-8")
        css_src = CUSTOM_CSS.read_text(encoding="utf-8")

        marker = "Task 999: AI Engineering Playbook & Screen Knowledge Base (.kb-*)"
        assert marker in css_src
        kb_css = css_src.split(marker, 1)[1]

        # 1. Zero hex colors in Python, JS, and .kb-* CSS
        for idx, line in enumerate(py_src.splitlines(), start=1):
            if line.strip().startswith("#"):
                continue
            assert not _HEX_COLOR_RE.search(line), f"ai_playbook.py:{idx} chứa mã hex: {line.strip()}"
        assert not _HEX_COLOR_RE.search(js_src), "ai_playbook.js không được chứa mã hex"
        assert not _HEX_COLOR_RE.search(kb_css), "Khối .kb-* trong custom.css không được chứa mã hex"

        # 2. Zero emoji in Python, JS, and .kb-* CSS
        assert not _EMOJI_RE.search(py_src), "ai_playbook.py không được chứa emoji"
        assert not _EMOJI_RE.search(js_src), "ai_playbook.js không được chứa emoji"
        assert not _EMOJI_RE.search(kb_css), "Khối .kb-* không được chứa emoji"

        # 3. Zero '!' in Python string constants, JS string literals, and .kb-* CSS
        tree = ast.parse(py_src, filename=str(PAGE_PY))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert "!" not in node.value, f"Phát hiện dấu chấm than trong chuỗi Python: {node.value!r}"
        assert "!" not in kb_css, "Khối .kb-* không được chứa dấu chấm than"
        for m in _JS_STRING_RE.finditer(js_src):
            assert "!" not in m.group(0), f"Phát hiện dấu chấm than trong chuỗi JS: {m.group(0)!r}"

        # 4. Zero .innerHTML / insertAdjacentHTML in JS & zero [data-active] in CSS
        assert ".innerHTML" not in js_src
        assert "insertAdjacentHTML" not in js_src
        assert "bindResizeAndSidebarRedraw" in js_src
        assert ".mantine-Tabs-panel[data-active]" not in kb_css

        # 5. Zero forbidden imports (app.repo, get_recon_engine, app.ui.pages)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("app.repo"), alias.name
                    assert not alias.name.startswith("app.ui.pages"), alias.name
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert not mod.startswith("app.repo"), mod
                assert not mod.startswith("app.ui.pages"), mod
                for alias in node.names:
                    assert alias.name != "get_recon_engine"

        # 6. UI-013: running= feedback on 4 key action buttons
        assert 'Output("kb-btn-sync-repo", "loading")' in py_src
        assert 'Output("kb-import-confirm", "loading")' in py_src
        assert 'Output("kb-ed-save", "loading")' in py_src
        assert 'Output("kb-exp-download-btn", "loading")' in py_src

    def test_js_syntax_valid_with_node_check(self) -> None:
        node_bin = shutil.which("node")
        if not node_bin:
            pytest.skip("Không tìm thấy node trong PATH để chạy node --check")
        proc = subprocess.run(
            [node_bin, "--check", str(ASSET_JS)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"node --check thất bại: {proc.stderr}"


class TestAiPlaybookLayoutAndRbac:
    def test_unauthenticated_and_unauthorized_redirect(
        self,
        kb_ui_env: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(kb_page, "get_current_ctx", lambda: None)
        anon_root = kb_page.layout()
        anon_ids = _index_by_id(anon_root)
        assert "kb-gate-redirect" in anon_ids
        assert str(anon_ids["kb-gate-redirect"].href).startswith("/login")

        monkeypatch.setattr(kb_page, "get_current_ctx", lambda: kb_ui_env["operator"])
        oper_root = kb_page.layout()
        oper_ids = _index_by_id(oper_root)
        assert "kb-gate-redirect" in oper_ids

    def test_admin_layout_renders_all_ids_and_write_controls(
        self,
        kb_ui_env: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(kb_page, "get_current_ctx", lambda: kb_ui_env["admin"])
        root = kb_page.layout()
        ids = _index_by_id(root)

        required_ids = [
            "kb-view-mode",
            "kb-drift-badge",
            "kb-search",
            "kb-filter-tier",
            "kb-filter-category",
            "kb-filter-project",
            "kb-btn-sync-repo",
            "kb-btn-open-import",
            "kb-btn-new-item",
            "kb-btn-open-export",
            "kb-master-grid",
            "kb-selected-item-id",
            "kb-btn-retry",
            "kb-btn-edit-item",
            "kb-btn-open-promote",
            "kb-btn-open-delete",
            "kb-detail-tabs",
            "kb-detail-meta-panel",
            "kb-detail-pitfalls-panel",
            "kb-detail-content-panel",
            "kb-prompt-stack",
            "kb-prompt-var-project",
            "kb-prompt-var-entity",
            "kb-prompt-var-db",
            "kb-prompt-inc-biz",
            "kb-prompt-inc-tech",
            "kb-btn-copy-prompt",
            "kb-prompt-output",
            "kb-ai-preview-target",
            "kb-ai-preview-path",
            "kb-btn-copy-ai-preview",
            "kb-ai-preview-code",
            "kb-revisions-panel",
            "kb-editor-modal",
            "kb-ed-project",
            "kb-ed-code",
            "kb-ed-title",
            "kb-ed-category",
            "kb-ed-tier",
            "kb-ed-stack-pack",
            "kb-ed-archetype",
            "kb-ed-summary",
            "kb-ed-content-md",
            "kb-ed-prompt-md",
            "kb-ed-biz-pitfalls-json",
            "kb-ed-tech-pitfalls-json",
            "kb-ed-change-note",
            "kb-ed-cancel",
            "kb-ed-save",
            "kb-promote-modal",
            "kb-prom-target-tier",
            "kb-prom-stack-pack",
            "kb-prom-note",
            "kb-prom-cancel",
            "kb-prom-confirm",
            "kb-delete-modal",
            "kb-del-summary",
            "kb-del-cancel",
            "kb-del-confirm",
            "kb-import-modal",
            "kb-import-upload",
            "kb-import-json-text",
            "kb-import-cancel",
            "kb-import-confirm",
            "kb-export-modal",
            "kb-exp-project-name",
            "kb-exp-project-code",
            "kb-exp-target-stack",
            "kb-exp-db-dialect",
            "kb-exp-tiers",
            "kb-exp-stack-packs",
            "kb-exp-ai-targets",
            "kb-exp-inc-blueprints",
            "kb-exp-inc-explorer",
            "kb-exp-download-link",
            "kb-exp-bundle-link",
            "kb-exp-close",
        ]
        for req_id in required_ids:
            assert req_id in ids, f"Thiếu component #{req_id} trong layout()"

        assert len(ids["kb-items-store"].data) >= 58
        assert ids["kb-btn-sync-repo"].disabled is False
        assert ids["kb-btn-open-import"].disabled is False
        assert ids["kb-btn-new-item"].disabled is False
        assert (ids["kb-btn-new-item"].style or {}).get("display") != "none"
        # 0 drift ban đầu -> ẩn badge drift (UI-014)
        assert (ids["kb-drift-badge"].style or {}).get("display") == "none"

    def test_template_owner_layout_hides_write_buttons_keeps_export(
        self,
        kb_ui_env: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(kb_page, "get_current_ctx", lambda: kb_ui_env["owner"])
        root = kb_page.layout()
        ids = _index_by_id(root)

        assert ids["kb-btn-sync-repo"].disabled is True
        assert (ids["kb-btn-sync-repo"].style or {}).get("display") == "none"
        assert ids["kb-btn-open-import"].disabled is True
        assert (ids["kb-btn-open-import"].style or {}).get("display") == "none"
        assert ids["kb-btn-new-item"].disabled is True
        assert (ids["kb-btn-new-item"].style or {}).get("display") == "none"

        # Export Starter Kit luôn mở cho mọi user có quyền menu ai_playbook
        assert getattr(ids["kb-btn-open-export"], "disabled", False) is False
        assert (getattr(ids["kb-btn-open-export"], "style", None) or {}).get("display") != "none"


class TestAiPlaybookCallbacksEndToEnd:
    def test_overview_filter_prompt_compile_and_5_ai_previews(
        self,
        kb_ui_env: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        admin = kb_ui_env["admin"]
        monkeypatch.setattr(kb_page, "get_current_ctx", lambda: admin)

        # 1. Load overview ALL -> 58+ items
        ov_all = kb_page.load_kb_overview_cb("ALL", "", "ALL", "ALL", "ALL", 0, 0, None, [])
        all_rows = ov_all[0]
        assert isinstance(all_rows, list) and len(all_rows) >= 58

        # 2. Filter BLUEPRINTS
        ov_bp = kb_page.load_kb_overview_cb("BLUEPRINTS", "", "ALL", "ALL", "ALL", 0, 0, None, all_rows)
        bp_rows = ov_bp[0]
        assert len(bp_rows) >= 25
        assert all(r["category"] == "SCREEN_BLUEPRINT" for r in bp_rows)
        bp_id = int(bp_rows[0]["id"])

        # 3. Compile prompt across 2 stacks
        p_dash, stats_dash = kb_page.compile_prompt_cb(
            bp_id, "python-dash-mantine", "AlphaERP", "Invoice", "Oracle", True, True, 0
        )
        p_next, stats_next = kb_page.compile_prompt_cb(
            bp_id, "nextjs-ts-tailwind", "AlphaERP", "Invoice", "PostgreSQL", True, True, 0
        )
        assert "AlphaERP" in p_dash and "Dash 3" in p_dash
        assert "AlphaERP" in p_next and "Next.js" in p_next
        assert "CẢNH BÁO LỖI NGHIỆP VỤ" in p_dash
        assert "CẢNH BÁO LỖI NGHIỆP VỤ" in p_next
        assert "ký tự" in stats_dash and "ký tự" in stats_next

        # 4. Preview across all 5 AI targets
        for target in KB_AI_TARGETS:
            fpath, content = kb_page.preview_cross_ai_cb(bp_id, target, "nextjs-ts-tailwind", "AlphaERP", 0)
            assert fpath, f"Thiếu file_path cho {target}"
            assert content and len(content) > 40, f"Nội dung rỗng cho {target}"

    def test_full_crud_promote_restore_delete_sync_import_export(
        self,
        kb_ui_env: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        admin = kb_ui_env["admin"]
        monkeypatch.setattr(kb_page, "get_current_ctx", lambda: admin)

        # Ensure seeded
        kb_page.load_kb_overview_cb("ALL", "", "ALL", "ALL", "ALL", 0, 0, None, [])

        # 1. Create new PROJECT_LOCAL item via editor modal callback
        biz_json = json.dumps(
            [{"title": "Khóa trùng mã đơn", "severity": "HIGH", "detail": "Tránh tạo trùng mã đơn hàng.", "guard": "Unique constraint"}],
            ensure_ascii=False,
        )
        tech_json = json.dumps(
            [{"title": "Tránh N+1 query", "severity": "MEDIUM", "detail": "Gom truy vấn danh sách.", "guard": "Batch IN query"}],
            ensure_ascii=False,
        )
        cr_res = kb_page.save_editor_item_cb(
            1,
            {"mode": "create", "item_id": None, "row_version": None},
            "RECONHUB",
            "SCREEN_TEST_UI_CB",
            "Màn hình thử nghiệm UI Callback",
            "SCREEN_BLUEPRINT",
            "PROJECT_LOCAL",
            "",
            "MASTER_DETAIL",
            "Tóm tắt màn thử nghiệm",
            "Nội dung v1 cho kiểm thử callback.",
            "Xây dựng màn hình {{entity_name}} cho {{project_name}}.",
            biz_json,
            tech_json,
            "Khởi tạo v1",
            0,
        )
        assert cr_res[0] is False  # modal closed
        created_id = cr_res[2]
        assert isinstance(created_id, int) and created_id > 0

        # 2. Load detail & verify promote button visible (since PROJECT_LOCAL)
        det = kb_page.load_kb_detail_cb(created_id, 1)
        active_item = det[0]
        assert active_item["code"] == "SCREEN_TEST_UI_CB"
        assert active_item["item_version"] == 1
        assert det[8] == {}  # kb-btn-open-promote visible

        # 3. Update item -> v2
        upd_res = kb_page.save_editor_item_cb(
            2,
            {"mode": "edit", "item_id": created_id, "row_version": active_item["row_version"]},
            "RECONHUB",
            "SCREEN_TEST_UI_CB",
            "Màn hình thử nghiệm UI Callback v2",
            "SCREEN_BLUEPRINT",
            "PROJECT_LOCAL",
            "",
            "MASTER_DETAIL",
            "Tóm tắt v2",
            "Nội dung v2 đã cập nhật.",
            "Prompt v2 cho {{project_name}}.",
            biz_json,
            tech_json,
            "Cập nhật lên v2",
            1,
        )
        assert upd_res[0] is False
        det2 = kb_page.load_kb_detail_cb(created_id, 2)
        assert det2[0]["item_version"] == 2

        # 4. Promote PROJECT_LOCAL -> UNIVERSAL -> v3
        prom_res = kb_page.confirm_promote_cb(
            1,
            det2[0],
            "UNIVERSAL",
            "",
            "Đưa lên chuẩn chung mọi dự án",
            2,
        )
        assert prom_res[0] is False
        det3 = kb_page.load_kb_detail_cb(created_id, 3)
        assert det3[0]["scope_tier"] == "UNIVERSAL"
        assert det3[0]["project_code"] == "GLOBAL"
        assert det3[0]["item_version"] == 3
        assert det3[8] == {"display": "none"}  # Đã UNIVERSAL -> ẩn nút Thăng hạng

        # 5. Restore revision v1 -> v4 via pattern-matching callback
        monkeypatch.setattr(
            kb_page,
            "dash_ctx",
            SimpleNamespace(triggered_id={"type": "kb-btn-restore-rev", "version": 1}),
        )
        rest_seq, rest_toast = kb_page.restore_revision_cb([1, None], created_id, 3)
        assert rest_seq == 4
        assert rest_toast and "v1" in rest_toast[0]["message"]
        det4 = kb_page.load_kb_detail_cb(created_id, 4)
        assert det4[0]["item_version"] == 4
        assert "Nội dung v1" in det4[0]["content_md"]

        # 6. Delete item
        del_res = kb_page.confirm_delete_cb(1, det4[0], 4)
        assert del_res[0] is False
        assert del_res[1] is None
        assert del_res[2] == 5

        # 7. Sync Repo
        sync_seq, sync_toast = kb_page.sync_repo_cb(1, 5)
        assert sync_seq == 6
        assert sync_toast and "Đồng bộ" in sync_toast[0]["title"]

        # 8. Export URL builder
        href, exp_summary = kb_page.update_export_download_link_cb(
            "KhoVanV2",
            "WMS_V2",
            "react-fastapi-postgres",
            "PostgreSQL",
            ["UNIVERSAL", "STACK_PACK"],
            ["python-dash-mantine"],
            ["antigravity", "claude", "cursor"],
            True,
            True,
        )
        parsed = urlparse(href)
        qs = parse_qs(parsed.query)
        assert parsed.path == "/download/ai-playbook-kit"
        assert qs["project_name"] == ["KhoVanV2"]
        assert qs["project_code"] == ["WMS_V2"]
        assert qs["target_stack"] == ["react-fastapi-postgres"]
        assert qs["tiers"] == ["UNIVERSAL,STACK_PACK"]
        assert qs["ai_targets"] == ["antigravity,claude,cursor"]
        assert qs["include_blueprints"] == ["1"]
        assert qs["include_explorer"] == ["1"]
        assert "3 chuẩn AI" in exp_summary

        # 9. Import bundle via upload + confirm
        bundle_obj = {
            "schema_version": "1.0",
            "source_project": "WMS_V2",
            "projects": [{"code": "WMS_V2", "name": "Kho vận V2", "tech_stack_summary": "React + FastAPI"}],
            "items": [
                {
                    "code": "WMS_STOCK_TRANSFER",
                    "project_code": "WMS_V2",
                    "title": "Phiếu điều chuyển kho",
                    "category": "SCREEN_BLUEPRINT",
                    "scope_tier": "PROJECT_LOCAL",
                    "content_md": "Hồ sơ màn hình điều chuyển kho giữa các chi nhánh.",
                    "prompt_core_md": "Xây dựng màn hình điều chuyển kho cho {{project_name}}.",
                    "business_pitfalls": [
                        {"title": "Âm tồn kho khi xuất đồng thời", "severity": "HIGH", "detail": "Chặn tồn kho âm.", "guard": "Row lock"}
                    ],
                }
            ],
        }
        b64 = base64.b64encode(json.dumps(bundle_obj, ensure_ascii=False).encode("utf-8")).decode("ascii")
        parsed_text, file_badge, err_box = kb_page.parse_import_upload_cb(
            f"data:application/json;base64,{b64}",
            "wms_v2_bundle.json",
        )
        assert err_box is None
        assert "WMS_STOCK_TRANSFER" in parsed_text
        assert file_badge is not None

        imp_res = kb_page.confirm_import_cb(1, parsed_text, 6)
        assert imp_res[0] is False
        assert imp_res[2] == 7
        assert "thêm 1" in imp_res[3][0]["message"]

        # Verify imported project appears in overview filter
        ov_wms = kb_page.load_kb_overview_cb("ALL", "", "ALL", "ALL", "WMS_V2", 7, 0, None, [])
        assert len(ov_wms[0]) == 1
        assert ov_wms[0][0]["code"] == "WMS_STOCK_TRANSFER"

    def test_overview_error_preserves_previous_rows(
        self,
        kb_ui_env: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(kb_page, "get_current_ctx", lambda: None)
        prev = [{"id": 1, "code": "KEEP_ME"}]
        res = kb_page.load_kb_overview_cb("ALL", "", "ALL", "ALL", "ALL", 0, 0, 1, prev)
        assert res[0] is no_update
        assert res[9] == {}  # error bar visible
        assert "hết hạn" in str(res[10])
