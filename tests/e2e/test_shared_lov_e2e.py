"""Playwright E2E cho Shared LOV & Cấu hình Tham số/LOV ở Report Studio (Task 111 Bước 5).

Luồng kiểm chứng trên Chromium thật:
1. Đăng nhập với user ADMIN + TEMPLATE_OWNER.
2. /report-lovs: Tạo Shared LOV SQL (`LOV_E2E_REGION`) trên Data Source SQLite,
   bấm "Kiểm tra SQL & Xem trước" xác nhận hiện đủ dòng HN / HCM, Lưu Shared LOV.
3. /report-studio/<id>: Mở tab "Bộ lọc báo cáo", bấm "Cấu hình Tham số & LOV"
   mở Modal 2 cột, thêm tham số `REGION` toán tử `IN`, gắn Shared LOV `LOV_E2E_REGION`,
   bấm "Lưu Tham số & Layout".
4. Bấm "Xem trước" ngay trong Report Studio: chọn `Hà Nội` trong MultiSelect LOV,
   bấm "Nạp dữ liệu thử" xác nhận bảng chỉ hiển thị `Cong ty A` (150,000).
5. Bấm "Kiểm tra" -> "Phát hành" báo cáo.
6. Mở /reports/<id>: kiểm chứng dropdown Shared LOV hiển thị, lọc `TP. HCM` xác nhận
   chỉ hiện `Cong ty B` (250,000).
7. Mở lại /report-lovs: tab "Nơi đang sử dụng" liệt kê đúng báo cáo & tham số.
8. Mở /report-admin/<classic_id>: kiểm chứng Bước 3 có lựa chọn `SHARED` LOV.
9. Kiểm tra Desktop `1440×900` (Light & Dark), `1366×768`, Mobile `390×844` không
   tràn ngang, zero console/page/HTTP error (lọc nhiễu CDN iconify).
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
from playwright.sync_api import Page, expect, sync_playwright
from sqlalchemy import create_engine, text

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.core.session import invalidate_user_session_cache
from app.db.metadata import (
    metadata,
    recon_data_source,
    recon_rpt_model,
    recon_rpt_model_field,
    recon_rpt_model_measure,
    recon_rpt_model_rel,
    recon_rpt_model_table,
    recon_rpt_model_ver,
    recon_user,
)
from app.engine.catalog import invalidate_catalog_cache
from app.services.perm import clear_perm_cache
from app.services.report import create_report
from app.services.report_param import create_param
from app.services.report_studio import create_studio_report, save_studio_draft
from app.services.report_template import create_template

_CONSOLE_NOISE = (
    "ERR_TUNNEL_CONNECTION_FAILED",
    "api.iconify.design",
    "api.simplesvg.com",
    "api.unisvg.com",
)


def _is_noise(msg: str) -> bool:
    return any(tok in msg for tok in _CONSOLE_NOISE)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _seed_src_db(src_path: Path) -> None:
    eng = create_engine(f"sqlite:///{src_path.as_posix()}")
    with eng.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE DIM_REGION (REGION_CODE TEXT PRIMARY KEY, REGION_NAME TEXT NOT NULL)"
            )
        )
        conn.execute(
            text("INSERT INTO DIM_REGION VALUES ('HN', 'Hà Nội'), ('HCM', 'TP. HCM')")
        )
        conn.execute(
            text(
                "CREATE TABLE DIM_CUSTOMER ("
                "CUSTOMER_ID INTEGER PRIMARY KEY, "
                "CUSTOMER_NAME TEXT NOT NULL, "
                "REGION TEXT NOT NULL)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO DIM_CUSTOMER VALUES "
                "(1, 'Cong ty A', 'HN'), (2, 'Cong ty B', 'HCM')"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE FACT_SALES ("
                "SALES_ID INTEGER PRIMARY KEY, "
                "CUSTOMER_ID INTEGER NOT NULL REFERENCES DIM_CUSTOMER(CUSTOMER_ID), "
                "AMOUNT NUMERIC NOT NULL)"
            )
        )
        conn.execute(
            text("INSERT INTO FACT_SALES VALUES (101, 1, 150000), (102, 2, 250000)")
        )
    eng.dispose()


@pytest.fixture()
def live_shared_lov_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    invalidate_user_session_cache()
    invalidate_catalog_cache()
    clear_perm_cache()

    app_db = tmp_path / "e2e_shared_lov_app.db"
    src_db = tmp_path / "e2e_shared_lov_src.db"
    storage_dir = tmp_path / "storage"
    _seed_src_db(src_db)

    db_url = f"sqlite:///{app_db.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-shared-lov-playwright-secret")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)

    from app.services.menu_sync import sync_from_code
    from tests.conftest import seed_perm_basics

    sync_from_code(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        res_u = conn.execute(
            recon_user.insert().values(
                USERNAME="lov_e2e_admin",
                FULL_NAME="LOV E2E Admin",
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
        uid = int(res_u.inserted_primary_key[0])  # type: ignore[index]
        seed_perm_basics(engine, {uid: ["ADMIN", "TEMPLATE_OWNER"]}, conn=conn)
        ds_id = int(
            conn.execute(
                recon_data_source.insert().values(
                    NAME="SRC_LOV_SQLITE",
                    ENV="DEV",
                    PURPOSE="SOURCE",
                    DB_TYPE="SQLITE",
                    FILE_PATH=str(src_db),
                    DEFAULT_SCHEMA="main",
                    CALL_TIMEOUT_S=60,
                    MAX_ROWS=10000,
                    IS_ACTIVE="Y",
                    IS_CURRENT_METADATA="N",
                    CREATED_BY="lov_e2e_admin",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]
        )
        # Seed Semantic Model ACTIVE
        m_id = int(
            conn.execute(
                recon_rpt_model.insert().values(
                    CODE="E2E_LOV_MOD",
                    NAME="Model LOV E2E",
                    DATA_SOURCE_ID=ds_id,
                    IS_ARCHIVED="N",
                    CREATED_BY="lov_e2e_admin",
                    CREATED_AT=now,
                    UPDATED_BY="lov_e2e_admin",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            ).inserted_primary_key[0]
        )
        mv_id = int(
            conn.execute(
                recon_rpt_model_ver.insert().values(
                    MODEL_ID=m_id,
                    VERSION_NO=1,
                    STATUS="ACTIVE",
                    CREATED_BY="lov_e2e_admin",
                    CREATED_AT=now,
                    UPDATED_BY="lov_e2e_admin",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            ).inserted_primary_key[0]
        )
        conn.execute(
            recon_rpt_model.update().where(recon_rpt_model.c.ID == m_id).values(ACTIVE_VERSION_ID=mv_id)
        )
        t_fact = int(
            conn.execute(
                recon_rpt_model_table.insert().values(
                    MODEL_VERSION_ID=mv_id,
                    ALIAS="F",
                    DISPLAY_NAME="Fact Sales",
                    SOURCE_OWNER="main",
                    SOURCE_OBJECT="FACT_SALES",
                    OBJECT_TYPE="TABLE",
                    TABLE_ROLE="FACT",
                    GRAIN_DESC="1 row / sale",
                )
            ).inserted_primary_key[0]
        )
        t_cust = int(
            conn.execute(
                recon_rpt_model_table.insert().values(
                    MODEL_VERSION_ID=mv_id,
                    ALIAS="C",
                    DISPLAY_NAME="Dim Customer",
                    SOURCE_OWNER="main",
                    SOURCE_OBJECT="DIM_CUSTOMER",
                    OBJECT_TYPE="TABLE",
                    TABLE_ROLE="DIMENSION",
                )
            ).inserted_primary_key[0]
        )
        conn.execute(
            recon_rpt_model_rel.insert().values(
                MODEL_VERSION_ID=mv_id,
                NAME="F_TO_C",
                FROM_TABLE_ID=t_fact,
                FROM_COLUMN="CUSTOMER_ID",
                TO_TABLE_ID=t_cust,
                TO_COLUMN="CUSTOMER_ID",
                CARDINALITY="MANY_TO_ONE",
                JOIN_TYPE="LEFT_OUTER",
                CROSS_FILTER="SINGLE",
                IS_ACTIVE="Y",
            )
        )
        conn.execute(
            recon_rpt_model_field.insert().values(
                TABLE_ID=t_cust,
                SOURCE_COLUMN="CUSTOMER_ID",
                FIELD_CODE="CUSTOMER_ID",
                DISPLAY_NAME="Mã KH",
                DATA_TYPE="NUMBER",
                FIELD_ROLE="KEY",
                IS_PK="Y",
                IS_VISIBLE="N",
                DISPLAY_ORDER=5,
            )
        )
        f_cust_name = int(
            conn.execute(
                recon_rpt_model_field.insert().values(
                    TABLE_ID=t_cust,
                    SOURCE_COLUMN="CUSTOMER_NAME",
                    FIELD_CODE="CUSTOMER_NAME",
                    DISPLAY_NAME="Khách hàng",
                    DATA_TYPE="STRING",
                    FIELD_ROLE="DIMENSION",
                    IS_VISIBLE="Y",
                    DISPLAY_ORDER=10,
                )
            ).inserted_primary_key[0]
        )
        conn.execute(
            recon_rpt_model_field.insert().values(
                TABLE_ID=t_fact,
                SOURCE_COLUMN="CUSTOMER_ID",
                FIELD_CODE="FACT_CUSTOMER_ID",
                DISPLAY_NAME="FK KH",
                DATA_TYPE="NUMBER",
                FIELD_ROLE="KEY",
                IS_FK="Y",
                IS_VISIBLE="N",
                DISPLAY_ORDER=5,
            )
        )
        conn.execute(
            recon_rpt_model_field.insert().values(
                TABLE_ID=t_cust,
                SOURCE_COLUMN="REGION",
                FIELD_CODE="REGION",
                DISPLAY_NAME="Khu vực",
                DATA_TYPE="STRING",
                FIELD_ROLE="DIMENSION",
                IS_VISIBLE="Y",
                DISPLAY_ORDER=20,
            )
        )
        f_amount = int(
            conn.execute(
                recon_rpt_model_field.insert().values(
                    TABLE_ID=t_fact,
                    SOURCE_COLUMN="AMOUNT",
                    FIELD_CODE="AMOUNT",
                    DISPLAY_NAME="Doanh thu",
                    DATA_TYPE="NUMBER",
                    FIELD_ROLE="MEASURE_CANDIDATE",
                    DEFAULT_AGG="SUM",
                    IS_VISIBLE="Y",
                    DISPLAY_ORDER=30,
                )
            ).inserted_primary_key[0]
        )
        m_rev = int(
            conn.execute(
                recon_rpt_model_measure.insert().values(
                    MODEL_VERSION_ID=mv_id,
                    CODE="TOTAL_REV",
                    NAME="Tổng doanh thu",
                    MEASURE_TYPE="SIMPLE",
                    TABLE_ID=t_fact,
                    BASE_FIELD_ID=f_amount,
                    AGGREGATION="SUM",
                    FORMAT_MASK="#,##0",
                )
            ).inserted_primary_key[0]
        )

    admin_ctx = Ctx(user_id=uid, username="lov_e2e_admin", full_name="LOV E2E Admin", roles=[Role.ADMIN, Role.TEMPLATE_OWNER])
    r_studio = create_studio_report(
        admin_ctx,
        {"code": "E2E_STUDIO_LOV", "name": "Báo cáo Studio LOV", "model_version_id": mv_id},
    )
    assert r_studio.ok, r_studio.message
    studio_report_id = int(r_studio.data["report"]["id"])
    studio_ver_id = int(r_studio.data["version"]["id"])
    studio_rv = int(r_studio.data["version"]["row_version"])

    # Tạo sẵn 1 visual Table (CUSTOMER_NAME + TOTAL_REV) để tập trung kiểm chứng Tham số & LOV
    r_save_vis = save_studio_draft(
        admin_ctx,
        studio_ver_id,
        {
            "row_version": studio_rv,
            "visuals": [
                {
                    "code": "V_001",
                    "title": "Doanh thu theo khách hàng",
                    "visual_type": "TABLE",
                    "display_order": 10,
                    "grid_span": 12,
                    "height_size": "M",
                    "fields": [
                        {"well_role": "X", "field_id": f_cust_name, "display_order": 10},
                        {"well_role": "Y", "measure_id": m_rev, "display_order": 20},
                    ],
                }
            ],
            "params": [],
        },
    )
    assert r_save_vis.ok, r_save_vis.message

    # Tạo sẵn 1 Classic Report DRAFT có 1 tham số để kiểm chứng Bước 3 /report-admin/<id>
    r_classic = create_report(
        admin_ctx,
        {"code": "E2E_CLASSIC_LOV", "name": "Báo cáo Classic LOV", "category_code": "SALES", "owner": "lov_e2e_admin"},
    )
    assert r_classic.ok, r_classic.message
    classic_report_id = int(r_classic.data["id"])
    r_tpl = create_template(
        admin_ctx,
        classic_report_id,
        {
            "code": "MAIN",
            "name": "Mẫu chính",
            "data_source_id": ds_id,
            "source_type": "CUSTOM_SQL",
            "sql_text": "SELECT CUSTOMER_NAME, REGION FROM DIM_CUSTOMER WHERE REGION = :P_REG",
        },
    )
    assert r_tpl.ok, r_tpl.message
    classic_tpl_id = int(r_tpl.data["id"])
    classic_ver_id = int(r_tpl.data["versions"][0]["id"])
    r_cp = create_param(
        admin_ctx,
        classic_ver_id,
        {
            "code": "P_REG",
            "label": "Khu vực",
            "data_type": "STRING",
            "control_type": "TEXT",
            "filter_operator": "=",
        },
    )
    assert r_cp.ok, r_cp.message
    engine.dispose()

    port = _find_free_port()
    srv_env = os.environ.copy()
    srv_env["RECON_DB_URL"] = db_url
    srv_env["FLASK_SECRET_KEY"] = "test-shared-lov-playwright-secret"
    srv_env["RECON_STORAGE_DIR"] = str(storage_dir)
    srv_code = (
        "from werkzeug.serving import make_server; "
        "from app.ui.app import create_app; "
        f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
    )
    server_log_path = tmp_path / "e2e_lov_server.log"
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
            "studio_report_id": studio_report_id,
            "classic_report_id": classic_tpl_id,
            "shot_dir": tmp_path / "shots",
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        server_log_file.close()
        invalidate_catalog_cache()
        clear_perm_cache()


def _select_dmc_option(page: Page, selector: str, option_text: str) -> None:
    inp = page.locator(selector).first
    inp.wait_for(state="visible", timeout=10000)
    if option_text in (inp.input_value() or ""):
        return
    inp.scroll_into_view_if_needed()
    inp.click()
    opts = page.locator(".mantine-Select-option:visible")
    if opts.count() == 0:
        page.wait_for_timeout(150)
        inp.press("ArrowDown")
    opt = page.locator(".mantine-Select-option:visible").filter(has_text=option_text).first
    opt.wait_for(state="visible", timeout=5000)
    opt.click()


def test_shared_lov_and_studio_params_e2e(live_shared_lov_server: dict[str, Any]) -> None:
    base_url = live_shared_lov_server["base_url"]
    studio_id = live_shared_lov_server["studio_report_id"]
    classic_id = live_shared_lov_server["classic_report_id"]
    shot_dir = Path(live_shared_lov_server["shot_dir"])
    shot_dir.mkdir(parents=True, exist_ok=True)

    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" and not _is_noise(m.text) else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("response", lambda r: http_errors.append(f"{r.status} {r.url}") if r.status >= 500 else None)

        # 1. Đăng nhập
        page.goto(f"{base_url}/login", wait_until="networkidle")
        page.locator("#login-username").fill("lov_e2e_admin")
        page.locator("#login-password").fill("Admin@123456")
        page.locator("#login-submit-btn").click()
        page.wait_for_url(lambda url: "/login" not in url, timeout=15000)

        # 2. /report-lovs: tạo Shared LOV SQL + Test SQL + Lưu
        page.goto(f"{base_url}/report-lovs", wait_until="networkidle")
        page.wait_for_selector("#rlov-create-btn", timeout=15000)
        page.locator("#rlov-create-btn").click()
        page.wait_for_selector("#rlov-code-input", timeout=10000)
        page.locator("#rlov-code-input").fill("LOV_E2E_REGION")
        page.locator("#rlov-name-input").fill("Khu vực E2E")
        _select_dmc_option(page, "#rlov-type-input", "SQL")
        _select_dmc_option(page, "#rlov-ds-input", "SRC_LOV_SQLITE")
        page.locator("#rlov-sql-input").fill(
            "SELECT REGION_CODE AS VALUE, REGION_NAME AS LABEL FROM DIM_REGION ORDER BY REGION_CODE"
        )
        page.locator("#rlov-test-sql-btn").click()
        page.locator("#rlov-test-sql-result").get_by_text("Hà Nội").wait_for(state="visible", timeout=10000)
        page.locator("#rlov-save-btn").click()
        page.get_by_text("LOV_E2E_REGION").first.wait_for(state="visible", timeout=10000)

        # Kiểm tra layout /report-lovs 1440x900 & 1366x768 & Dark mode
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.evaluate("document.documentElement.setAttribute('data-mantine-color-scheme', 'dark')")
        page.screenshot(path=str(shot_dir / "lov_library_dark.png"))
        page.evaluate("document.documentElement.setAttribute('data-mantine-color-scheme', 'light')")

        # 3. /report-studio/<id>: mở Modal Cấu hình Tham số & LOV, thêm REGION (IN) + gắn Shared LOV
        page.goto(f"{base_url}/report-studio/{studio_id}", wait_until="networkidle")
        page.wait_for_selector("#rs-page", timeout=15000)
        page.get_by_role("tab", name="Bộ lọc báo cáo").click()
        page.locator("[id*='rs-param-open-modal-btn']").first.click()
        page.wait_for_selector("#rs-params-modal-body", timeout=10000)

        _select_dmc_option(page, "[id*='rs-pm-new-field']", "REGION")
        _select_dmc_option(page, "[id*='rs-pm-new-op']", "IN")
        page.locator("[id*='rs-pm-new-btn']").first.click()
        page.locator("#rs-params-modal-body").get_by_text("Setup LOV: P_REGION").wait_for(state="visible", timeout=10000)

        _select_dmc_option(page, "input[id*='rs-pm-lov-type']", "SHARED")
        _select_dmc_option(page, "input[id*='rs-pm-lov-shared']", "LOV_E2E_REGION")
        page.locator("[id*='rs-pm-apply-lov-btn']").first.click()
        page.locator("#rs-params-modal-body").get_by_text("SHARED:LOV_E2E_REGION").wait_for(
            state="visible", timeout=10000
        )
        page.locator("#rs-pmodal-save-btn").click()
        page.wait_for_function(
            "() => !document.querySelector('#rs-params-modal-body')",
            timeout=10000,
        )

        # 4. Xem trước trong Report Studio với Shared LOV MultiSelect
        page.locator("#rs-preview-btn").click()
        page.wait_for_selector("#rs-preview-filter-wrap", timeout=10000)
        ms_inp = page.locator("#rs-preview-filter-wrap input[placeholder='Chọn giá trị…']").first
        ms_inp.click()
        page.locator(".mantine-MultiSelect-option:visible").filter(has_text="Hà Nội").first.click()
        page.keyboard.press("Escape")
        page.locator("button[aria-label='Nạp dữ liệu thử']").click()
        try:
            page.wait_for_function(
                "() => document.querySelector('#rs-canvas-body') && document.querySelector('#rs-canvas-body').innerText.includes('Cong ty A')",
                timeout=15000,
            )
        except Exception as exc:
            body_txt = page.locator("#rs-canvas-body").inner_text()
            raise AssertionError(f"Preview did not show 'Cong ty A'. canvas_body={body_txt!r}") from exc
        assert "Cong ty B" not in page.locator("#rs-canvas-body").inner_text()

        # 5. Kiểm tra & Phát hành báo cáo
        page.locator("#rs-validate-btn").click()
        page.get_by_text("Báo cáo hợp lệ").first.wait_for(state="visible", timeout=10000)
        page.locator("#rs-publish-btn").click()
        page.wait_for_selector("#rs-publish-note", timeout=10000)
        page.locator("#rs-publish-note").fill("Phát hành kèm Shared LOV")
        page.locator("#rs-publish-submit").click()
        page.get_by_text("ACTIVE").first.wait_for(state="visible", timeout=15000)

        # 6. /reports/<id>: kiểm chứng Shared LOV trên Viewer thật
        page.goto(f"{base_url}/reports/{studio_id}", wait_until="networkidle")
        page.wait_for_selector("[id*='viewer-param']", timeout=15000)
        v_ms = page.locator("input[placeholder='Chọn giá trị…']").first
        v_ms.click()
        page.locator(".mantine-MultiSelect-option:visible").filter(has_text="TP. HCM").first.click()
        page.keyboard.press("Escape")
        page.locator("#viewer-run-btn").click()
        page.get_by_text("Cong ty B").wait_for(state="visible", timeout=15000)
        assert page.get_by_text("Cong ty A").count() == 0

        # 7. Kiểm tra tab Nơi đang sử dụng ở /report-lovs
        page.goto(f"{base_url}/report-lovs", wait_until="networkidle")
        page.wait_for_selector("#rlov-master-body", timeout=15000)
        page.get_by_role("tab", name="Nơi đang sử dụng (1)").click()
        page.get_by_text("E2E_STUDIO_LOV").wait_for(state="visible", timeout=10000)

        # 8. Kiểm tra /report-admin/<classic_id> Bước 3 có lựa chọn SHARED LOV
        page.goto(f"{base_url}/report-admin/{classic_id}", wait_until="networkidle")
        page.wait_for_selector("#admin-s1-save-btn", timeout=15000)
        page.locator("#admin-s1-save-btn").click()
        page.wait_for_selector("#admin-s2-analyze-btn", timeout=10000)
        page.locator("#admin-s2-analyze-btn").click()
        page.get_by_text("Cần phân tích SQL trước khi tiếp tục").wait_for(state="hidden", timeout=10000)
        page.locator("#admin-next-btn").click()
        page.wait_for_selector("#admin-p-lov-type", timeout=10000)
        _select_dmc_option(page, "#admin-p-lov-type", "SHARED")
        page.wait_for_selector("#admin-p-lov-shared", timeout=5000)

        # 9. Kiểm tra 1366x768 & Mobile 390x844
        page.set_viewport_size({"width": 1366, "height": 768})
        page.goto(f"{base_url}/report-lovs", wait_until="networkidle")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{base_url}/reports/{studio_id}", wait_until="networkidle")
        page.wait_for_selector("#viewer-run-btn", timeout=15000)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

        browser.close()

    assert console_errors == [], f"Console errors: {console_errors}"
    assert page_errors == [], f"Page errors: {page_errors}"
    assert http_errors == [], f"HTTP 5xx errors: {http_errors}"


def test_report_lovs_dynamic_form_pilot_e2e(live_shared_lov_server: dict[str, Any]) -> None:
    """E2E Pilot Task 116: Form Designer thêm field EXT & Publish -> /report-lovs dùng Dynamic Form -> Unpublish fallback."""
    base_url = live_shared_lov_server["base_url"]
    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" and not _is_noise(m.text) else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("response", lambda r: http_errors.append(f"{r.status} {r.url}") if r.status >= 500 else None)

        # 1. Đăng nhập
        page.goto(f"{base_url}/login", wait_until="networkidle")
        page.locator("#login-username").fill("lov_e2e_admin")
        page.locator("#login-password").fill("Admin@123456")
        page.locator("#login-submit-btn").click()
        page.wait_for_url(lambda url: "/login" not in url, timeout=15000)

        # 2. Mở /form-designer:
        #    2a. Khi LOV có 0 trường EXT -> Preview modal 2 tab DFF hiển thị cảnh báo chưa có EXT,
        #        và Publish bản chỉ có CORE -> /report-lovs KHÔNG hiện tab Thông tin mở rộng
        page.goto(f"{base_url}/form-designer", wait_until="networkidle")
        page.wait_for_selector("#fd-add-field-btn", timeout=15000)
        page.locator("#fd-preview-btn").click()
        page.locator("#fd-preview-content").get_by_role("tab", name="Thông tin mở rộng (DFF)").wait_for(
            state="visible", timeout=10000
        )
        page.locator("#fd-preview-content").get_by_role("tab", name="Ngữ cảnh Form chuẩn (CORE)").wait_for(
            state="visible", timeout=10000
        )
        page.locator("#fd-preview-content").get_by_text("Chưa có trường mở rộng (EXT) nào được gắn lên form").wait_for(
            state="visible", timeout=10000
        )
        page.keyboard.press("Escape")
        page.locator("#fd-preview-content").wait_for(state="hidden", timeout=10000)

        page.locator("#fd-publish-btn").click()
        page.wait_for_function(
            "() => { const b = document.querySelector('#fd-publish-btn'); return b && b.disabled; }",
            timeout=10000,
        )

        page.goto(f"{base_url}/report-lovs", wait_until="networkidle")
        page.wait_for_selector("#rlov-create-btn", timeout=15000)
        page.locator("#rlov-create-btn").click()
        page.wait_for_selector("#rlov-code-input", timeout=10000)
        page.get_by_role("tab", name="Cấu hình LOV").wait_for(state="visible", timeout=10000)
        assert page.locator("#rlov-desc-input").is_visible()
        assert page.get_by_role("tab", name="Thông tin mở rộng").count() == 0

        #    2b. Chuyển về Draft, thêm field EXT OWNER_DEPT, kiểm tra Preview 2 tab DFF & Publish
        page.goto(f"{base_url}/form-designer", wait_until="networkidle")
        page.wait_for_selector("#fd-unpublish-btn", timeout=15000)
        page.locator("#fd-unpublish-btn").click()
        page.wait_for_function(
            "() => { const b = document.querySelector('#fd-unpublish-btn'); return b && b.disabled; }",
            timeout=10000,
        )
        expect(page.locator("#fd-add-field-btn")).to_be_enabled(timeout=10000)
        expect(page.locator("input[id*='\"prop\":\"label\"']").first).to_be_enabled(timeout=10000)

        code_in = page.locator("input[id*='\"prop\":\"code\"']").first
        code_in.wait_for(state="visible", timeout=10000)
        page.locator("#fd-add-field-btn").click()
        expect(code_in).not_to_have_value("CACHE_SECONDS", timeout=10000)

        code_in.fill("OWNER_DEPT")
        code_in.press("Enter")
        page.locator("#fd-palette-wrap").get_by_text("OWNER_DEPT").first.wait_for(state="visible", timeout=10000)

        lbl_in = page.locator("input[id*='\"prop\":\"label\"']").first
        lbl_in.fill("Phòng ban phụ trách")
        lbl_in.press("Enter")
        page.locator("#fd-palette-wrap").get_by_text("Phòng ban phụ trách").first.wait_for(state="visible", timeout=10000)

        place_btn = page.locator("button[id*='\"action\":\"toggle-place\"']").first
        place_btn.click()
        page.locator("#fd-canvas-wrap").get_by_text("Phòng ban phụ trách").first.wait_for(state="visible", timeout=10000)

        page.locator("#fd-preview-btn").click()
        page.locator("#fd-preview-content").get_by_role("tab", name="Thông tin mở rộng (DFF)").wait_for(
            state="visible", timeout=10000
        )
        page.locator("#fd-preview-content").get_by_text("Phòng ban phụ trách").first.wait_for(
            state="visible", timeout=10000
        )
        page.keyboard.press("Escape")
        page.locator("#fd-preview-content").wait_for(state="hidden", timeout=10000)

        page.locator("#fd-publish-btn").click()
        page.wait_for_function(
            "() => { const b = document.querySelector('#fd-publish-btn'); return b && b.disabled; }",
            timeout=10000,
        )

        # 3. Mở /report-lovs -> bấm Tạo LOV -> Form chuẩn (Cấu hình LOV) giữ nguyên + Tab Thông tin mở rộng chỉ có EXT
        page.goto(f"{base_url}/report-lovs", wait_until="networkidle")
        page.wait_for_selector("#rlov-create-btn", timeout=15000)
        page.locator("#rlov-create-btn").click()
        page.wait_for_selector("#rlov-code-input", timeout=10000)
        page.get_by_role("tab", name="Cấu hình LOV").wait_for(state="visible", timeout=10000)
        assert page.locator("#rlov-desc-input").is_visible()
        ext_tab = page.get_by_role("tab", name="Thông tin mở rộng")
        ext_tab.wait_for(state="visible", timeout=10000)

        # Nhập CORE trên tab Cấu hình LOV + Kiểm tra SQL
        page.locator("#rlov-code-input").fill("LOV_DF_PILOT")
        page.locator("#rlov-name-input").fill("LOV Dynamic Pilot")
        page.locator("#rlov-desc-input").fill("Mô tả chuẩn trên Tab 1")
        _select_dmc_option(page, "#rlov-type-input", "SQL")
        _select_dmc_option(page, "#rlov-ds-input", "SRC_LOV_SQLITE")
        page.locator("#rlov-sql-input").fill(
            "SELECT REGION_CODE AS VALUE, REGION_NAME AS LABEL FROM DIM_REGION ORDER BY REGION_CODE"
        )
        page.locator("#rlov-test-sql-btn").click()
        page.locator("#rlov-test-sql-result").get_by_text("Hà Nội").wait_for(state="visible", timeout=10000)

        # Chuyển sang tab Thông tin mở rộng: chỉ có field EXT OWNER_DEPT, không rò rỉ DESCRIPTION/CORE
        ext_tab.click()
        df_ext = page.locator("input[id*='\"form\":\"RLOV_DF\"'][id*='\"field\":\"OWNER_DEPT\"'][id*='\"type\":\"df-input\"']").first
        df_ext.wait_for(state="visible", timeout=10000)
        assert page.locator("[id*='\"form\":\"RLOV_DF\"'][id*='\"field\":\"DESCRIPTION\"']").count() == 0
        df_ext.fill("KHOI_CNTT")

        page.locator("#rlov-save-btn").click()
        page.get_by_text("LOV_DF_PILOT").first.wait_for(state="visible", timeout=10000)

        page.reload(wait_until="networkidle")
        page.locator("button[id*='rlov-select-item']").filter(has_text="LOV_DF_PILOT").first.wait_for(
            state="visible", timeout=10000
        )
        page.get_by_role("tab", name="Thông tin mở rộng").click()
        df_ext_reloaded = page.locator("input[id*='\"form\":\"RLOV_DF\"'][id*='\"field\":\"OWNER_DEPT\"'][id*='\"type\":\"df-input\"']").first
        expect(df_ext_reloaded).to_have_value("KHOI_CNTT", timeout=10000)

        # 4. Chuyển về Draft ở /form-designer -> Tab Thông tin mở rộng biến mất, form chuẩn vẫn hoạt động bình thường
        page.goto(f"{base_url}/form-designer", wait_until="networkidle")
        page.wait_for_selector("#fd-unpublish-btn", timeout=15000)
        page.locator("#fd-unpublish-btn").click()
        page.wait_for_function(
            "() => { const b = document.querySelector('#fd-unpublish-btn'); return b && b.disabled; }",
            timeout=10000,
        )

        page.goto(f"{base_url}/report-lovs", wait_until="networkidle")
        page.wait_for_selector("#rlov-code-input", timeout=15000)
        assert page.locator("#rlov-code-input").is_visible()
        assert page.get_by_role("tab", name="Thông tin mở rộng").count() == 0

        browser.close()

    assert console_errors == [], f"Console errors: {console_errors}"
    assert page_errors == [], f"Page errors: {page_errors}"
    assert http_errors == [], f"HTTP 5xx errors: {http_errors}"
