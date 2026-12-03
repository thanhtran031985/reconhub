"""Unit tests cho màn hình Thư viện Shared LOV (/report-lovs) — Bước 3 Task 111."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text

from app.core.context import Ctx, Role
from app.core.crypto import encrypt_secret
from app.db.metadata import metadata, recon_data_source, recon_lookup_code, recon_lookup_type, recon_user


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


@pytest.fixture()
def lov_ui_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache
    from tests.conftest import seed_perm_basics

    db_file = tmp_path / "lov_ui.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    src_file = tmp_path / "lov_ui_src.db"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-lov-ui-1234567890")
    from app.core.config import get_settings

    get_settings.cache_clear()
    engine = create_engine(db_url)
    metadata.create_all(engine)

    src_engine = create_engine(f"sqlite:///{src_file.as_posix()}")
    with src_engine.begin() as sconn:
        sconn.execute(text("CREATE TABLE DIM_DEPT (CODE TEXT PRIMARY KEY, NAME TEXT NOT NULL)"))
        sconn.execute(text("INSERT INTO DIM_DEPT VALUES ('KT', 'Kế toán'), ('KD', 'Kinh doanh')"))
    src_engine.dispose()

    import app.services.data_source  # noqa: F401
    import app.services.lookup  # noqa: F401
    import app.services.report_source  # noqa: F401
    import app.services.shared_lov  # noqa: F401

    for mod_path in (
        "app.db.engine",
        "app.services.perm",
        "app.services.menu_sync",
        "app.services.data_source",
        "app.services.lookup",
        "app.services.report_source",
    ):
        monkeypatch.setattr(f"{mod_path}.get_recon_engine", lambda: engine)

    sync_from_code(engine)
    now = _now()
    with engine.begin() as conn:
        for uid, uname in [(1, "admin"), (2, "owner"), (3, "viewer")]:
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=uname.upper(),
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
        ds_id = int(
            conn.execute(
                recon_data_source.insert().values(
                    NAME="SRC_DEPT",
                    ENV="DEV",
                    PURPOSE="SOURCE",
                    DB_TYPE="SQLITE",
                    FILE_PATH=str(src_file),
                    USERNAME="ro",
                    PASSWORD_ENC=encrypt_secret("secret"),
                    CALL_TIMEOUT_S=30,
                    MAX_ROWS=10000,
                    IS_ACTIVE="Y",
                    IS_CURRENT_METADATA="N",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]
        )
        conn.execute(
            recon_lookup_type.insert().values(
                LOOKUP_TYPE="DEPT_TYPE",
                TYPE_NAME="Loại phòng ban",
                IS_SYSTEM="N",
                IS_ACTIVE="Y",
            )
        )
        conn.execute(
            recon_lookup_code.insert().values(
                LOOKUP_TYPE="DEPT_TYPE",
                LOOKUP_CODE="CORE",
                MEANING="Khối chính",
                DISPLAY_ORDER=1,
                IS_DEFAULT="Y",
                IS_SYSTEM="N",
                IS_ACTIVE="Y",
            )
        )

    seed_perm_basics(engine, {1: ["ADMIN"], 2: ["TEMPLATE_OWNER"], 3: ["VIEWER"]})
    clear_perm_cache()

    yield {
        "admin": Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN]),
        "owner": Ctx(user_id=2, username="owner", full_name="Owner", roles=[Role.TEMPLATE_OWNER]),
        "viewer": Ctx(user_id=3, username="viewer", full_name="Viewer", roles=[Role.VIEWER]),
        "ds_id": ds_id,
    }
    engine.dispose()


def test_report_lovs_breadcrumbs_and_permission_gate(lov_ui_env, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ui.pages.report_lovs as page
    from app.ui.layout.shell import build_breadcrumbs

    crumbs = build_breadcrumbs("/report-lovs")
    assert any("Thư viện LOV" in c.get("label", "") for c in crumbs)

    monkeypatch.setattr(page, "get_current_ctx", lambda: None)
    unauth = _dump(page.layout())
    assert "/login" in unauth

    monkeypatch.setattr(page, "get_current_ctx", lambda: lov_ui_env["viewer"])
    forbid = _dump(page.layout())
    assert "/forbidden" in forbid

    monkeypatch.setattr(page, "get_current_ctx", lambda: lov_ui_env["owner"])
    ok_dump = _dump(page.layout())
    assert "Thư viện LOV" in ok_dump
    assert "rlov-create-btn" in ok_dump


def test_report_lovs_master_list_four_states() -> None:
    import app.ui.pages.report_lovs as page

    loading_dump = _dump(page.render_lov_master_list(None, loading=True))
    assert "Skeleton" in loading_dump

    err_dump = _dump(page.render_lov_master_list(None, error="Lỗi kết nối DB"))
    assert "Lỗi kết nối DB" in err_dump
    assert "rlov-retry-btn" in err_dump

    empty_dump = _dump(page.render_lov_master_list([]))
    assert "Chưa có Shared LOV nào" in empty_dump

    empty_filter_dump = _dump(page.render_lov_master_list([], has_filter=True))
    assert "Không có Shared LOV khớp bộ lọc" in empty_filter_dump

    data_dump = _dump(
        page.render_lov_master_list(
            [
                {
                    "id": 10,
                    "code": "LOV_DEPT",
                    "name": "Danh sách phòng ban",
                    "lov_type": "SQL",
                    "is_active": True,
                    "usage_count": 2,
                    "data_source_name": "SRC_DEPT",
                }
            ],
            selected_id=10,
        )
    )
    assert "LOV_DEPT" in data_dump
    assert "2 tham số" in data_dump
    assert "rlov-select-item" in data_dump
    assert "rlov-delete-item" in data_dump


def test_report_lovs_detail_form_toggles_and_save_sql_preview(lov_ui_env, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ui.pages.report_lovs as page

    owner = lov_ui_env["owner"]
    ds_id = lov_ui_env["ds_id"]
    monkeypatch.setattr(page, "get_current_ctx", lambda: owner)

    # Render form tạo mới — cả 3 box STATIC, SQL, LOOKUP luôn có mặt trong DOM
    detail_dump = _dump(page.render_lov_detail_panel(ctx=owner, detail=None, mode="create"))
    for box_id in ("rlov-static-box", "rlov-sql-box", "rlov-lookup-box"):
        assert box_id in detail_dump

    # Switch نوع LOV
    st_static, st_sql, st_lk = page.handle_lov_type_toggle("SQL")
    assert st_static["display"] == "none"
    assert st_sql["display"] == "block"
    assert st_lk["display"] == "none"

    # Kiểm tra SQL preview
    preview_ui, notifs = page.run_sql_test_helper(
        owner,
        ds_val=str(ds_id),
        sql_text="SELECT CODE AS VALUE, NAME AS LABEL FROM DIM_DEPT ORDER BY CODE",
    )
    prev_dump = _dump(preview_ui)
    assert "Kinh doanh" in prev_dump
    assert "Kế toán" in prev_dump
    assert notifs

    # Lưu tạo mới Shared LOV qua helper của page
    saved, err = page.save_lov_helper(
        owner,
        mode="create",
        selected_id=None,
        row_version=1,
        code="LOV_DEPT",
        name="Phòng ban",
        description="Danh mục phòng ban từ DB",
        lov_type="SQL",
        ds_val=str(ds_id),
        sql_text="SELECT CODE AS VALUE, NAME AS LABEL FROM DIM_DEPT ORDER BY CODE",
        lookup_type=None,
        static_text=None,
        cache_seconds=300,
        max_rows=1000,
        is_active=True,
    )
    assert err is None
    assert saved is not None and saved["code"] == "LOV_DEPT"

    # Render detail của LOV vừa tạo kèm Used By
    saved["usages"] = [
        {
            "report_id": 5,
            "report_code": "RPT_FIN",
            "report_name": "Báo cáo Tài chính",
            "version_no": 1,
            "version_status": "ACTIVE",
            "source_type": "SEMANTIC_MODEL",
            "param_code": "P_DEPT",
            "param_label": "Phòng ban",
        }
    ]
    used_dump = _dump(page.render_lov_detail_panel(ctx=owner, detail=saved, mode="edit"))
    assert "RPT_FIN" in used_dump
    assert "P_DEPT" in used_dump
