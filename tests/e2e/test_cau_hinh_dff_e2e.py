"""Playwright E2E cho Dynamic Form (DFF) toàn bộ nhóm CẤU HÌNH (Task 117 Bước 3).

Luồng kiểm chứng trực tiếp trên Chromium thật (cơ sở dữ liệu SQLite tạm cô lập):
1. Mở /report-studio -> bấm nút 'Thiết kế form' (/form-designer?entity=REPORT_STUDIO) ->
   xác nhận chọn đúng REPORT_STUDIO, thêm trường EXT 'RPT_DEPT' ('Đơn vị chủ quản') có bật
   'Hiện trên bảng' (show_list), gắn lên canvas (hiện badge 'Bảng') và bấm 'Phát hành'.
2. Quay lại /report-studio -> xác nhận cột xem nhanh 'Đơn vị chủ quản' xuất hiện trên
   Tabulator, bấm nút 1-click DFF trên dòng -> điền 'Khối Tài chính' & bấm 'Lưu' trong Modal ->
   Modal đóng, hiện toast sạch (0 lỗi console), cột xem nhanh cập nhật tức thì & bền vững sau reload.
3. Kiểm chứng /data-sources (bảng dmc.Table + cột xem nhanh + Modal DFF + quy tắc ẩn/hiện tức thì
   visible_when + không lộ PASSWORD_ENC) và /templates (Tabulator + Modal DFF + cột xem nhanh).
4. Kiểm chứng /lookups (Tab 'Thông tin mở rộng' cho LOOKUP_TYPE + Modal DFF khóa phức hợp
   ISSUE_STATUS::OPEN & cột xem nhanh cho LOOKUP_CODE) và /mail-template-studio (Tab 'Thông tin mở rộng').
5. Kiểm chứng phân quyền RBAC với vai trò VIEWER (ẩn 'Thiết kế form', khóa nút 'Lưu' trong Modal DFF)
   và kiểm tra responsive 1440x900 (Light/Dark) + 1366x768 không tràn ngang, 0 lỗi JS/HTTP 5xx.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine

import app.db.engine as db_engine
from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.core.session import invalidate_user_session_cache
from app.db.metadata import (
    metadata,
    recon_batch_def,
    recon_data_source,
    recon_rpt_model,
    recon_rpt_model_ver,
    recon_template,
    recon_template_version,
    recon_user,
)
from app.dynamic_form import repository as df_repo
from app.dynamic_form.designer_state import place_field
from app.dynamic_form.models import FieldMeta
from app.dynamic_form.seeds import ensure_all_dff_seeds
from app.services import lookup as lookup_mod
from app.services.mail_template_studio import create_mail_template
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache
from app.services.report_studio import create_studio_report
from tests.conftest import seed_perm_basics

_CONSOLE_NOISE = (
    "ERR_TUNNEL_CONNECTION_FAILED",
    "api.iconify.design",
    "api.simplesvg.com",
    "api.unisvg.com",
)

_SECRET_CANARY = "gAAAAAB_E2E_FERNET_SECRET_CANARY_DO_NOT_LEAK_999"


def _is_noise(msg: str) -> bool:
    return any(tok in msg for tok in _CONSOLE_NOISE)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _pk(res: Any) -> int:
    pk = res.inserted_primary_key
    assert pk is not None
    return int(pk[0])


def _seed_published_ext(entity_code: str, ext_fields: list[FieldMeta]) -> None:
    fields, draft_layout = df_repo.get_draft(entity_code)
    by_code = {f.field_code: f for f in fields}
    layout_json = draft_layout.layout_json
    for ef in ext_fields:
        by_code[ef.field_code] = ef
        layout_json = place_field(layout_json, ef.field_code, tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft(entity_code, list(by_code.values()), layout_json, actor="dff_e2e_admin")
    df_repo.publish(entity_code, note="E2E seed publish", actor="dff_e2e_admin")


@pytest.fixture()
def live_cau_hinh_dff_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    invalidate_user_session_cache()
    df_repo.clear_cache()
    clear_perm_cache()
    lookup_mod._clear_cache()

    app_db = tmp_path / "e2e_cau_hinh_dff.db"
    src_db = tmp_path / "e2e_cau_hinh_src.db"
    src_db.touch()
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)

    db_url = f"sqlite:///{app_db.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-cau-hinh-dff-playwright-secret")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    monkeypatch.setattr(db_engine, "get_recon_engine", lambda: engine)
    monkeypatch.setattr(db_engine, "get_db_engine", lambda *_a, **_kw: engine)

    sync_from_code(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    with engine.begin() as conn:
        adm_uid = _pk(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="dff_e2e_admin",
                    FULL_NAME="DFF E2E Admin",
                    PASSWORD_HASH=hash_password("Admin@123456"),
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        )
        viewer_uid = _pk(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="dff_e2e_viewer",
                    FULL_NAME="DFF E2E Viewer",
                    PASSWORD_HASH=hash_password("Viewer@123456"),
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        )
        seed_perm_basics(
            engine,
            {adm_uid: ["ADMIN", "TEMPLATE_OWNER"], viewer_uid: ["VIEWER"]},
            conn=conn,
        )
        lookup_mod.ensure_default_lookup_data(conn)

        ds_id = _pk(
            conn.execute(
                recon_data_source.insert().values(
                    NAME="SRC_DFF_CORE",
                    ENV="DEV",
                    PURPOSE="SOURCE",
                    DB_TYPE="SQLITE",
                    FILE_PATH=str(src_db),
                    DEFAULT_SCHEMA="main",
                    USERNAME="svc_recon",
                    PASSWORD_ENC=_SECRET_CANARY,
                    CALL_TIMEOUT_S=60,
                    MAX_ROWS=10000,
                    IS_ACTIVE="Y",
                    IS_CURRENT_METADATA="N",
                    CREATED_BY="dff_e2e_admin",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )

        tmpl_id = _pk(
            conn.execute(
                recon_template.insert().values(
                    CODE="TMPL_DFF_E2E",
                    NAME="Template Đối soát DFF",
                    DESCRIPTION="Template kiểm thử E2E DFF",
                    OWNER="dff_e2e_admin",
                    STATUS="ACTIVE",
                    CURRENT_VERSION=1,
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        )
        conn.execute(
            recon_template_version.insert().values(
                TEMPLATE_ID=tmpl_id,
                VERSION=1,
                STATUS="ACTIVE",
                CONFIG_JSON='{"fields": [], "profiles": [], "file": {"sheet": "Data"}}',
                DRY_RUN_OK="Y",
                CREATED_BY="dff_e2e_admin",
                CREATED_AT=now,
            )
        )

        conn.execute(
            recon_batch_def.insert().values(
                CODE="BDEF_DFF_E2E",
                NAME="Bộ đối soát DFF",
                DESCRIPTION="Bộ đối soát kiểm thử E2E",
                STATUS="ACTIVE",
                MAX_PARALLEL_PER_DS=2,
                OWNER_ID=adm_uid,
                CREATED_BY="dff_e2e_admin",
                CREATED_AT=now,
                UPDATED_BY="dff_e2e_admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

        m_id = _pk(
            conn.execute(
                recon_rpt_model.insert().values(
                    CODE="MOD_DFF_E2E",
                    NAME="Mô hình DFF E2E",
                    DATA_SOURCE_ID=ds_id,
                    IS_ARCHIVED="N",
                    CREATED_BY="dff_e2e_admin",
                    CREATED_AT=now,
                    UPDATED_BY="dff_e2e_admin",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        )
        mv_id = _pk(
            conn.execute(
                recon_rpt_model_ver.insert().values(
                    MODEL_ID=m_id,
                    VERSION_NO=1,
                    STATUS="ACTIVE",
                    CREATED_BY="dff_e2e_admin",
                    CREATED_AT=now,
                    UPDATED_BY="dff_e2e_admin",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        )
        conn.execute(
            recon_rpt_model.update()
            .where(recon_rpt_model.c.ID == m_id)
            .values(ACTIVE_VERSION_ID=mv_id)
        )

    admin_ctx = Ctx(
        user_id=adm_uid,
        username="dff_e2e_admin",
        full_name="DFF E2E Admin",
        roles=[Role.ADMIN, Role.TEMPLATE_OWNER],
    )
    r_studio = create_studio_report(
        admin_ctx,
        {"code": "E2E_STUDIO_DFF", "name": "Báo cáo Studio DFF", "model_version_id": mv_id},
    )
    assert r_studio.ok, r_studio.message

    r_mail = create_mail_template(
        admin_ctx,
        "MAIL_DFF_E2E",
        "Mẫu email cảnh báo DFF",
        "BATCH_RUN_COMPLETED",
    )
    assert r_mail.ok, r_mail.message

    # Seed toàn bộ 9 entity; để REPORT_STUDIO chưa publish để kiểm thử luồng tạo & publish từ UI /form-designer?entity=REPORT_STUDIO
    ensure_all_dff_seeds("dff_e2e_admin")
    _seed_published_ext(
        "DATA_SOURCE",
        [
            FieldMeta(
                entity_code="DATA_SOURCE",
                field_code="SLA_TIER",
                label="Mức SLA",
                data_type="TEXT",
                storage="EXT",
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="DATA_SOURCE",
                field_code="SLA_ESCALATION",
                label="Đầu mối ứng cứu SLA",
                data_type="TEXT",
                storage="EXT",
                show_in_list=False,
                visible_when={"field": "SLA_TIER", "op": "eq", "value": "GOLD"},
            ),
        ],
    )
    _seed_published_ext(
        "TEMPLATE",
        [
            FieldMeta(
                entity_code="TEMPLATE",
                field_code="BIZ_DOMAIN",
                label="Mảng nghiệp vụ",
                data_type="TEXT",
                storage="EXT",
                show_in_list=True,
            ),
        ],
    )
    _seed_published_ext(
        "LOOKUP_TYPE",
        [
            FieldMeta(
                entity_code="LOOKUP_TYPE",
                field_code="GOV_OWNER",
                label="Đơn vị quản trị",
                data_type="TEXT",
                storage="EXT",
                show_in_list=False,
            ),
        ],
    )
    _seed_published_ext(
        "LOOKUP_CODE",
        [
            FieldMeta(
                entity_code="LOOKUP_CODE",
                field_code="SLA_HOURS",
                label="SLA xử lý (giờ)",
                data_type="NUMBER",
                storage="EXT",
                show_in_list=True,
            ),
        ],
    )
    _seed_published_ext(
        "MAIL_TEMPLATE",
        [
            FieldMeta(
                entity_code="MAIL_TEMPLATE",
                field_code="MAIL_CHANNEL_NOTE",
                label="Ghi chú kênh gửi",
                data_type="TEXT",
                storage="EXT",
                show_in_list=False,
            ),
        ],
    )
    df_repo.clear_cache()
    engine.dispose()

    shot_env = os.environ.get("RECON_E2E_SHOT_DIR", "").strip()
    shot_dir = Path(shot_env) if shot_env else (tmp_path / "shots")
    shot_dir.mkdir(parents=True, exist_ok=True)

    port = _find_free_port()
    srv_env = os.environ.copy()
    srv_env["RECON_DB_URL"] = db_url
    srv_env["FLASK_SECRET_KEY"] = "test-cau-hinh-dff-playwright-secret"
    srv_env["RECON_STORAGE_DIR"] = str(storage_dir)
    srv_code = (
        "from werkzeug.serving import make_server; "
        "from app.ui.app import create_app; "
        f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
    )
    server_log_path = tmp_path / "e2e_cau_hinh_dff_server.log"
    server_log_file = server_log_path.open("w", encoding="utf-8", buffering=1)
    proc = subprocess.Popen(
        [sys.executable, "-c", srv_code],
        env=srv_env,
        stdout=server_log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            server_log_file.flush()
            err_out = server_log_path.read_text(encoding="utf-8", errors="replace")
            server_log_file.close()
            raise RuntimeError(f"Live server exited prematurely: {err_out}")
        try:
            with urllib.request.urlopen(f"{base_url}/login", timeout=1.0) as resp:
                if resp.status == 200:
                    break
        except Exception:
            time.sleep(0.15)
    else:
        proc.terminate()
        server_log_file.close()
        raise RuntimeError("Live server did not become ready within 25s")

    try:
        yield {
            "base_url": base_url,
            "shot_dir": shot_dir,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        server_log_file.close()
        df_repo.clear_cache()
        clear_perm_cache()
        lookup_mod._clear_cache()


def test_cau_hinh_dff_end_to_end_playwright(live_cau_hinh_dff_server: dict[str, Any]) -> None:
    base_url = str(live_cau_hinh_dff_server["base_url"])
    shot_dir = Path(live_cau_hinh_dff_server["shot_dir"])

    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.on(
            "console",
            lambda m: console_errors.append(m.text)
            if m.type == "error" and not _is_noise(m.text)
            else None,
        )
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on(
            "response",
            lambda r: http_errors.append(f"{r.status} {r.url}") if r.status >= 500 else None,
        )

        # 1. Đăng nhập Admin
        page.goto(f"{base_url}/login", wait_until="networkidle")
        page.locator("#login-username").fill("dff_e2e_admin")
        page.locator("#login-password").fill("Admin@123456")
        page.locator("#login-submit-btn").click()
        page.wait_for_url(lambda url: "/login" not in url, timeout=15000)

        # 2. Mở /report-studio -> bấm 'Thiết kế form' -> đi tới /form-designer?entity=REPORT_STUDIO
        page.goto(f"{base_url}/report-studio", wait_until="networkidle")
        designer_link = page.locator("a[href='/form-designer?entity=REPORT_STUDIO']").first
        designer_link.wait_for(state="visible", timeout=15000)
        designer_link.click()
        page.wait_for_url(lambda url: "entity=REPORT_STUDIO" in url, timeout=15000)
        page.wait_for_selector("#fd-add-field-btn", timeout=15000)
        page.locator("#fd-canvas-wrap").get_by_text("CATEGORY_CODE").first.wait_for(
            state="visible", timeout=10000
        )

        # Thêm trường EXT 1: RPT_DEPT (mặc định bật Switch 'Mặc định hiện cột trên bảng')
        code_in = page.locator("input[id*='\"prop\":\"code\"']").first
        code_in.wait_for(state="visible", timeout=10000)
        prev_code = code_in.input_value()
        page.locator("#fd-add-field-btn").click()
        expect(code_in).not_to_have_value(prev_code, timeout=10000)

        code_in.fill("RPT_DEPT")
        code_in.press("Enter")
        page.locator("#fd-palette-wrap").get_by_text("RPT_DEPT").first.wait_for(
            state="visible", timeout=10000
        )

        lbl_in = page.locator("input[id*='\"prop\":\"label\"']").first
        lbl_in.fill("Đơn vị chủ quản")
        lbl_in.press("Enter")
        page.locator("#fd-palette-wrap").get_by_text("Đơn vị chủ quản").first.wait_for(
            state="visible", timeout=10000
        )

        show_list_sw = page.locator("input[id*='\"prop\":\"show_list\"']").first
        expect(show_list_sw).to_be_checked()
        page.locator("#fd-palette-wrap").get_by_text("Bảng").first.wait_for(
            state="visible", timeout=10000
        )

        page.locator("button[id*='\"action\":\"toggle-place\"']").first.click()
        page.locator("#fd-canvas-wrap").get_by_text("Đơn vị chủ quản").first.wait_for(
            state="visible", timeout=10000
        )

        # Thêm trường EXT 2: RPT_NOTE ('Ghi chú nội bộ'), gắn lên canvas rồi Publish
        prev_code_2 = code_in.input_value()
        page.locator("#fd-add-field-btn").click()
        expect(code_in).not_to_have_value(prev_code_2, timeout=10000)
        code_in.fill("RPT_NOTE")
        code_in.press("Enter")
        page.locator("#fd-palette-wrap").get_by_text("RPT_NOTE").first.wait_for(
            state="visible", timeout=10000
        )
        lbl_in.fill("Ghi chú nội bộ")
        lbl_in.press("Enter")
        page.locator("#fd-palette-wrap").get_by_text("Ghi chú nội bộ").first.wait_for(
            state="visible", timeout=10000
        )
        page.locator("button[id*='\"action\":\"toggle-place\"']").first.click()
        page.locator("#fd-canvas-wrap").get_by_text("Ghi chú nội bộ").first.wait_for(
            state="visible", timeout=10000
        )
        page.screenshot(path=str(shot_dir / "dff_form_designer_report_studio.png"))

        page.locator("#fd-publish-btn").click()
        page.wait_for_function(
            "() => { const b = document.querySelector('#fd-publish-btn'); return b && b.disabled; }",
            timeout=10000,
        )

        # Đang ở trạng thái Published: chờ _render_prop_panel khóa input thường rồi gạt tắt Switch 'Mặc định hiện cột trên bảng' cho RPT_NOTE
        expect(lbl_in).to_be_disabled(timeout=10000)
        expect(show_list_sw).to_be_enabled()
        show_list_sw.uncheck(force=True)
        page.get_by_text("Đã cập nhật mặc định hiển thị cột trên bảng.").first.wait_for(
            state="visible", timeout=10000
        )

        # 3. Quay lại /report-studio: kiểm chứng cột 'Mở rộng' độc lập + nút 'Cột mở rộng (1/2)' + Modal 100% EXT
        page.goto(f"{base_url}/report-studio", wait_until="networkidle")
        page.locator("#rs-tabulator-table .tabulator-col-title").filter(
            has_text="Mở rộng"
        ).first.wait_for(state="visible", timeout=15000)
        page.locator("#rs-tabulator-table .tabulator-col-title").filter(
            has_text="Đơn vị chủ quản"
        ).first.wait_for(state="visible", timeout=10000)
        assert (
            page.locator("#rs-tabulator-table .tabulator-col-title")
            .filter(has_text="Ghi chú nội bộ")
            .count()
            == 0
        )

        # Cột Thao tác và menu '...' tuyệt đối không chứa nút/mục DFF
        rs_menu_btn = page.locator("#rs-tabulator-table button[data-rs-menu-btn]").first
        assert (
            rs_menu_btn.locator("xpath=..").locator("button[data-dff-open-btn], button[data-dff-row-id]").count()
            == 0
        )
        rs_menu_btn.click()
        rs_float_menu = page.locator("#rs-floating-action-menu")
        rs_float_menu.wait_for(state="visible", timeout=5000)
        assert "Thông tin mở rộng" not in rs_float_menu.inner_text()
        page.keyboard.press("Escape")

        # Kiểm chứng bộ chọn 'Ẩn/hiện cột (7/8)' (6 cột chuẩn + 1/2 cột EXT) -> bấm 'Ẩn cột phụ' -> (1/8), cột Mở rộng vẫn giữ nguyên
        rs_picker_btn = page.locator("#rs-ext-cols-btn")
        rs_picker_btn.wait_for(state="visible", timeout=10000)
        expect(rs_picker_btn).to_contain_text("Ẩn/hiện cột (7/8)")
        rs_picker_btn.click()
        picker_menu_txt = page.locator("#rh-dff-ext-col-picker-menu").inner_text()
        assert picker_menu_txt.index("Cột trong bảng") < picker_menu_txt.index("Cột mở rộng")
        page.locator("#rh-dff-ext-col-picker-menu [data-dff-vis-all='hide']").click()
        expect(rs_picker_btn).to_contain_text("Ẩn/hiện cột (1/8)")
        assert (
            page.locator("#rs-tabulator-table .tabulator-col-title")
            .filter(has_text="Đơn vị chủ quản")
            .count()
            == 0
        )

        # Bấm nút ở cột 'Mở rộng' độc lập: Modal vẫn hiển thị đủ 100% trường EXT (RPT_DEPT & RPT_NOTE) và không có tiêu đề 'Ngữ cảnh'
        rs_dff_btn = page.locator("#rs-tabulator-table button[data-dff-open-btn='1']").first
        rs_dff_btn.wait_for(state="visible", timeout=10000)
        rs_dff_btn.click()

        rs_ext_in = page.locator(
            "input[id*='\"form\":\"rs-dff\"'][id*='\"field\":\"RPT_DEPT\"'][id*='\"type\":\"df-input\"']"
        ).first
        rs_note_in = page.locator(
            "input[id*='\"form\":\"rs-dff\"'][id*='\"field\":\"RPT_NOTE\"'][id*='\"type\":\"df-input\"']"
        ).first
        rs_ext_in.wait_for(state="visible", timeout=10000)
        rs_note_in.wait_for(state="visible", timeout=10000)
        rs_modal_content = page.locator("div[id*='\"form\":\"rs-dff\"'][id*='\"type\":\"df-modal-content\"']").first
        assert "Ngữ cảnh" not in rs_modal_content.inner_text()

        rs_ext_in.fill("Khối Tài chính")
        rs_note_in.fill("Đối chiếu quý 4")
        page.locator("button[id*='\"form\":\"rs-dff\"'][id*='\"type\":\"df-save-btn\"']").first.click()

        rs_ext_in.wait_for(state="hidden", timeout=10000)
        page.get_by_text("Đã lưu thông tin mở rộng").first.wait_for(state="visible", timeout=10000)

        # Bật 'Hiện tất cả' trên 'Ẩn/hiện cột' -> (8/8) -> đủ 6 cột chuẩn + 2 cột EXT xuất hiện tức thì
        page.locator("#rs-ext-cols-btn").click()
        page.locator("#rh-dff-ext-col-picker-menu [data-dff-vis-all='show']").click()
        expect(page.locator("#rs-ext-cols-btn")).to_contain_text("Ẩn/hiện cột (8/8)")
        page.locator("#rs-tabulator-table .tabulator-cell").filter(
            has_text="Khối Tài chính"
        ).first.wait_for(state="visible", timeout=10000)
        page.locator("#rs-tabulator-table .tabulator-cell").filter(
            has_text="Đối chiếu quý 4"
        ).first.wait_for(state="visible", timeout=10000)

        # Tắt cột chuẩn 'Semantic Model' rồi bật lại -> cột chuẩn vẫn phải nằm TRƯỚC cột mở rộng 'Đơn vị chủ quản'
        page.locator("#rh-dff-ext-col-picker-menu input[data-col-field='model_code']").uncheck()
        expect(page.locator("#rs-ext-cols-btn")).to_contain_text("Ẩn/hiện cột (7/8)")
        assert (
            page.locator("#rs-tabulator-table .tabulator-col-title")
            .filter(has_text="Semantic Model")
            .count()
            == 0
        )
        page.locator("#rh-dff-ext-col-picker-menu input[data-col-field='model_code']").check()
        expect(page.locator("#rs-ext-cols-btn")).to_contain_text("Ẩn/hiện cột (8/8)")
        rs_titles = [
            t.strip()
            for t in page.locator("#rs-tabulator-table .tabulator-col-title").all_inner_texts()
            if t.strip()
        ]
        assert rs_titles.index("Semantic Model") < rs_titles.index("Đơn vị chủ quản")
        assert rs_titles.index("Trạng thái") < rs_titles.index("Đơn vị chủ quản")

        page.keyboard.press("Escape")
        page.screenshot(path=str(shot_dir / "dff_report_studio_quick_view.png"))

        # Bấm 'Khôi phục gốc' -> quay về mặc định Form Designer (7/8: 6 cột chuẩn + 1/2 cột EXT)
        page.locator("#rs-btn-reset-default").click()
        expect(page.locator("#rs-ext-cols-btn")).to_contain_text("Ẩn/hiện cột (7/8)", timeout=10000)

        page.reload(wait_until="networkidle")
        page.locator("#rs-tabulator-table .tabulator-cell").filter(
            has_text="Khối Tài chính"
        ).first.wait_for(state="visible", timeout=15000)

        # 4. /data-sources: bảng dmc.Table có cột 'Mở rộng' riêng + 'Cột mở rộng (1/2)' + visible_when + che PASSWORD_ENC
        page.goto(f"{base_url}/data-sources", wait_until="networkidle")
        page.locator("th").filter(has_text="Mức SLA").first.wait_for(state="visible", timeout=15000)
        page.locator("th").filter(has_text="Mở rộng").first.wait_for(state="visible", timeout=10000)
        assert page.locator("th").filter(has_text="Đầu mối ứng cứu SLA").count() == 0
        assert _SECRET_CANARY not in page.content()

        ds_dff_btn = page.locator("button[id*='\"type\":\"ds-dff-btn\"']").first
        ds_dff_btn.wait_for(state="visible", timeout=10000)
        ds_dff_btn.click()

        ds_tier_in = page.locator(
            "input[id*='\"form\":\"ds-dff\"'][id*='\"field\":\"SLA_TIER\"'][id*='\"type\":\"df-input\"']"
        ).first
        ds_esc_wrap = page.locator(
            "div[id*='\"form\":\"ds-dff\"'][id*='\"field\":\"SLA_ESCALATION\"'][id*='\"type\":\"df-wrap\"']"
        ).first
        ds_tier_in.wait_for(state="visible", timeout=10000)
        assert not ds_esc_wrap.is_visible()
        ds_modal_content = page.locator("div[id*='\"form\":\"ds-dff\"'][id*='\"type\":\"df-modal-content\"']").first
        assert "Ngữ cảnh" not in ds_modal_content.inner_text()

        ds_tier_in.fill("GOLD")
        ds_esc_wrap.wait_for(state="visible", timeout=10000)
        ds_esc_in = page.locator(
            "input[id*='\"form\":\"ds-dff\"'][id*='\"field\":\"SLA_ESCALATION\"'][id*='\"type\":\"df-input\"']"
        ).first
        ds_esc_in.fill("Trực vận hành 24/7")
        assert _SECRET_CANARY not in page.content()
        page.screenshot(path=str(shot_dir / "dff_data_sources_modal.png"))

        page.locator("button[id*='\"form\":\"ds-dff\"'][id*='\"type\":\"df-save-btn\"']").first.click()
        ds_tier_in.wait_for(state="hidden", timeout=10000)
        page.locator("td").filter(has_text="GOLD").first.wait_for(state="visible", timeout=10000)

        # Mở menu 'Ẩn/hiện cột (9/10)' trên /data-sources -> ẩn cột chuẩn 'Schema', bật 'Đầu mối ứng cứu SLA',
        # rồi bật lại 'Schema' -> cột chuẩn 'Schema' vẫn nằm TRƯỚC 'Mức SLA' & 'Đầu mối ứng cứu SLA'
        ds_picker_btn = page.get_by_role("button", name="Ẩn/hiện cột (9/10)").first
        ds_picker_btn.wait_for(state="visible", timeout=10000)
        ds_picker_btn.click()
        ds_schema_chk = page.locator("input[type='checkbox'][value='schema']").first
        ds_schema_chk.wait_for(state="visible", timeout=10000)
        ds_schema_chk.click()
        expect(page.locator("th").filter(has_text="Schema")).to_have_count(0, timeout=10000)

        ds_esc_chk = page.locator("input[type='checkbox'][value='ext__SLA_ESCALATION']").first
        if not ds_esc_chk.is_visible():
            page.get_by_role("button", name="Ẩn/hiện cột (8/10)").first.click()
            ds_esc_chk.wait_for(state="visible", timeout=10000)
        ds_esc_chk.click()
        page.locator("th").filter(has_text="Đầu mối ứng cứu SLA").first.wait_for(
            state="visible", timeout=10000
        )
        page.locator("td").filter(has_text="Trực vận hành 24/7").first.wait_for(
            state="visible", timeout=10000
        )

        if not ds_schema_chk.is_visible():
            page.get_by_role("button", name="Ẩn/hiện cột (9/10)").first.click()
            ds_schema_chk.wait_for(state="visible", timeout=10000)
        ds_schema_chk.click()
        page.locator("th").filter(has_text="Schema").first.wait_for(state="visible", timeout=10000)
        ds_th_texts = [t.strip() for t in page.locator("th").all_inner_texts() if t.strip()]
        assert ds_th_texts.index("Schema") < ds_th_texts.index("Mức SLA")
        assert ds_th_texts.index("Sử dụng") < ds_th_texts.index("Mức SLA")
        page.keyboard.press("Escape")

        # 5. /templates: Tabulator cột 'Mở rộng' độc lập + cột xem nhanh + Modal DFF
        page.goto(f"{base_url}/templates", wait_until="networkidle")
        page.locator("#tmpl-tabulator-table .tabulator-col-title").filter(
            has_text="Mảng nghiệp vụ"
        ).first.wait_for(state="visible", timeout=15000)
        page.locator("#tmpl-tabulator-table .tabulator-col-title").filter(
            has_text="Mở rộng"
        ).first.wait_for(state="visible", timeout=10000)
        page.locator("#tmpl-tabulator-table button[data-dff-open-btn='1']").first.click()
        tmpl_ext_in = page.locator(
            "input[id*='\"form\":\"tmpl-dff\"'][id*='\"field\":\"BIZ_DOMAIN\"'][id*='\"type\":\"df-input\"']"
        ).first
        tmpl_ext_in.wait_for(state="visible", timeout=10000)
        tmpl_ext_in.fill("Thanh toán thẻ")
        page.locator("button[id*='\"form\":\"tmpl-dff\"'][id*='\"type\":\"df-save-btn\"']").first.click()
        tmpl_ext_in.wait_for(state="hidden", timeout=10000)
        page.locator("#tmpl-tabulator-table .tabulator-cell").filter(
            has_text="Thanh toán thẻ"
        ).first.wait_for(state="visible", timeout=10000)

        # 6. /lookups: cột 'Mở rộng' riêng + 'Cột mở rộng (1/1)' + LOOKUP_CODE composite PK Modal & LOOKUP_TYPE Tab
        page.goto(f"{base_url}/lookups", wait_until="networkidle")
        type_item = page.locator("div[id*='\"type\":\"lookups-type-item\"'][id*='ISSUE_STATUS']").first
        if type_item.count() == 0:
            type_item = page.locator("[id*='lookups-type-item']").filter(has_text="ISSUE_STATUS").first
        type_item.wait_for(state="visible", timeout=15000)
        type_item.click()

        page.locator("#lookups-code-table th").filter(has_text="SLA xử lý (giờ)").first.wait_for(
            state="visible", timeout=10000
        )
        page.locator("#lookups-code-table th").filter(has_text="Mở rộng").first.wait_for(
            state="visible", timeout=10000
        )
        page.get_by_role("button", name="Ẩn/hiện cột (6/6)").first.wait_for(
            state="visible", timeout=10000
        )
        open_code_dff_btn = page.locator(
            "button[id*='\"type\":\"lookups-code-dff-btn\"'][id*='ISSUE_STATUS::OPEN']"
        ).first
        open_code_dff_btn.wait_for(state="visible", timeout=10000)
        open_code_dff_btn.click()

        lk_code_in = page.locator(
            "input[id*='\"form\":\"LK_CODE_DF\"'][id*='\"field\":\"SLA_HOURS\"'][id*='\"type\":\"df-input\"']"
        ).first
        lk_code_in.wait_for(state="visible", timeout=10000)
        lk_code_in.fill("24")
        page.locator(
            "button[id*='\"form\":\"LK_CODE_DF\"'][id*='\"type\":\"df-save-btn\"']"
        ).first.click()
        lk_code_in.wait_for(state="hidden", timeout=10000)
        page.locator("#lookups-code-table td").filter(has_text="24").first.wait_for(
            state="visible", timeout=10000
        )

        # Chuyển sang Tab 'Thông tin mở rộng' của LOOKUP_TYPE (không hiện tiêu đề 'Ngữ cảnh')
        lk_ext_tab = page.get_by_role("tab", name="Thông tin mở rộng")
        lk_ext_tab.click()
        lk_type_in = page.locator(
            "input[id*='\"form\":\"LK_TYPE_DF\"'][id*='\"field\":\"GOV_OWNER\"'][id*='\"type\":\"df-input\"']"
        ).first
        lk_type_in.wait_for(state="visible", timeout=10000)
        assert "Ngữ cảnh" not in page.locator("#lookups-type-ext-panel").inner_text()
        lk_type_in.fill("Ban Đối soát")
        expect(lk_type_in).to_have_value("Ban Đối soát")
        page.locator(
            "button[id*='\"form\":\"LK_TYPE_DF\"'][id*='\"type\":\"df-save-btn\"']"
        ).first.click()
        page.get_by_text("Đã lưu thông tin mở rộng loại danh mục").first.wait_for(
            state="visible", timeout=10000
        )
        expect(lk_type_in).to_have_value("Ban Đối soát", timeout=10000)
        expect(lk_ext_tab).to_contain_text("1", timeout=10000)
        page.screenshot(path=str(shot_dir / "dff_lookups_composite_and_tab.png"))

        # 7. /mail-template-studio: Tab 'Thông tin mở rộng' cho MAIL_TEMPLATE (không hiện tiêu đề 'Ngữ cảnh')
        page.goto(f"{base_url}/mail-template-studio", wait_until="networkidle")
        mail_ext_tab = page.get_by_role("tab", name="Thông tin mở rộng")
        mail_ext_tab.wait_for(state="visible", timeout=15000)
        mail_ext_tab.click()

        mail_ext_in = page.locator(
            "input[id*='\"form\":\"MAIL_TPL_DF\"'][id*='\"field\":\"MAIL_CHANNEL_NOTE\"'][id*='\"type\":\"df-input\"']"
        ).first
        mail_ext_in.wait_for(state="visible", timeout=10000)
        assert "Ngữ cảnh" not in page.locator("#mail-studio-dff-panel").inner_text()
        mail_ext_in.fill("Ưu tiên SMTP nội bộ")
        page.locator(
            "button[id*='\"form\":\"MAIL_TPL_DF\"'][id*='\"type\":\"df-save-btn\"']"
        ).first.click()
        page.get_by_text("Đã lưu thông tin mở rộng mẫu email").first.wait_for(
            state="visible", timeout=10000
        )
        page.screenshot(path=str(shot_dir / "dff_mail_template_studio_tab.png"))

        # Kiểm chứng mở thẳng /report-runs:
        # không còn subtitle "Admin thấy tất cả...", thanh Template/View ẩn mặc định sau nút FAB góc phải dưới;
        # bấm FAB để hiện thanh icon toolbar, bấm nút icon 'Ẩn/hiện cột', tắt cột 'Nhóm' và khôi phục gốc
        page.goto(f"{base_url}/report-runs", wait_until="networkidle")
        page.locator("#report-runs-grid .tabulator-col-title").filter(has_text="Nhóm").first.wait_for(
            state="visible", timeout=15000
        )
        expect(page.get_by_text("Admin thấy tất cả; người dùng thường chỉ thấy run của mình.")).to_have_count(0)
        rruns_fab = page.locator("#rruns-sv-fab")
        rruns_fab.wait_for(state="visible", timeout=15000)
        expect(page.locator("#rruns-sv-toolbar")).to_be_hidden()
        rruns_fab.click()
        page.locator("#rruns-sv-toolbar").wait_for(state="visible", timeout=5000)

        rruns_picker_btn = page.locator("#rruns-ext-cols-btn")
        rruns_picker_btn.wait_for(state="visible", timeout=10000)
        expect(rruns_picker_btn).to_have_attribute("aria-label", "Ẩn/hiện cột (11/11)")
        expect(rruns_picker_btn).to_have_text("")
        rruns_picker_btn.click()
        rruns_menu = page.locator("#rh-dff-ext-col-picker-menu")
        rruns_menu.wait_for(state="visible", timeout=5000)
        menu_box = rruns_menu.bounding_box()
        assert menu_box is not None and 0 <= menu_box["y"] < 850, f"Menu nằm ngoài màn hình: {menu_box}"
        page.locator("#rh-dff-ext-col-picker-menu input[data-col-field='category']").uncheck()
        expect(rruns_picker_btn).to_have_attribute("aria-label", "Ẩn/hiện cột (10/11)")
        expect(page.locator("#report-runs-grid .tabulator-col-title").filter(has_text="Nhóm")).to_have_count(
            0, timeout=10000
        )
        page.keyboard.press("Escape")
        page.locator("#rruns-btn-reset-default").click()
        expect(rruns_picker_btn).to_have_attribute("aria-label", "Ẩn/hiện cột (11/11)", timeout=10000)
        page.locator("#report-runs-grid .tabulator-col-title").filter(has_text="Nhóm").first.wait_for(
            state="visible", timeout=10000
        )
        rruns_fab.click()
        expect(page.locator("#rruns-sv-toolbar")).to_be_hidden()

        # Kiểm tra Dark mode & 1366x768 không tràn ngang
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.evaluate("document.documentElement.setAttribute('data-mantine-color-scheme', 'dark')")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.evaluate("document.documentElement.setAttribute('data-mantine-color-scheme', 'light')")

        page.set_viewport_size({"width": 1366, "height": 768})
        page.goto(f"{base_url}/report-studio", wait_until="networkidle")
        page.locator("#rs-tabulator-table .tabulator-col-title").first.wait_for(
            state="visible", timeout=15000
        )
        page.wait_for_timeout(250)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        context.close()

        # 8. Kiểm chứng RBAC trên trình duyệt riêng của VIEWER
        v_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        v_page = v_ctx.new_page()
        v_page.on(
            "console",
            lambda m: console_errors.append(m.text)
            if m.type == "error" and not _is_noise(m.text)
            else None,
        )
        v_page.on("pageerror", lambda e: page_errors.append(str(e)))
        v_page.on(
            "response",
            lambda r: http_errors.append(f"{r.status} {r.url}") if r.status >= 500 else None,
        )

        v_page.goto(f"{base_url}/login", wait_until="networkidle")
        v_page.locator("#login-username").fill("dff_e2e_viewer")
        v_page.locator("#login-password").fill("Viewer@123456")
        v_page.locator("#login-submit-btn").click()
        v_page.wait_for_url(lambda url: "/login" not in url, timeout=15000)

        v_page.goto(f"{base_url}/templates", wait_until="networkidle")
        v_page.locator("#tmpl-tabulator-table .tabulator-cell").filter(
            has_text="Thanh toán thẻ"
        ).first.wait_for(state="visible", timeout=15000)
        assert v_page.locator("a[href*='/form-designer']").count() == 0

        v_page.locator("#tmpl-tabulator-table button[data-dff-open-btn='1']").first.click()
        v_save_btn = v_page.locator(
            "button[id*='\"form\":\"tmpl-dff\"'][id*='\"type\":\"df-save-btn\"']"
        ).first
        v_save_btn.wait_for(state="visible", timeout=10000)
        expect(v_save_btn).to_be_disabled()
        v_ctx.close()
        browser.close()

    assert console_errors == [], f"Console errors: {console_errors}"
    assert page_errors == [], f"Page errors: {page_errors}"
    assert http_errors == [], f"HTTP 5xx errors: {http_errors}"
