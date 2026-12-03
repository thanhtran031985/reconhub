"""Tests cho Shared LOV (RECON_RPT_SHARED_LOV) & mở rộng RECON_RPT_PARAM_LOV — Task 111."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.db.metadata import metadata

ROOT = Path(__file__).resolve().parent.parent.parent


def _alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ─── Bước 1: Schema DB, Migration 0020, Menu & Schema Inspector ──────────────


def test_shared_lov_tables_in_metadata() -> None:
    assert "RECON_RPT_SHARED_LOV" in metadata.tables
    tbl = metadata.tables["RECON_RPT_SHARED_LOV"]
    for col in (
        "ID",
        "CODE",
        "NAME",
        "DESCRIPTION",
        "LOV_TYPE",
        "DATA_SOURCE_ID",
        "SQL_TEXT",
        "LOOKUP_TYPE",
        "STATIC_JSON",
        "CACHE_SECONDS",
        "MAX_ROWS",
        "IS_ACTIVE",
        "CREATED_BY",
        "CREATED_AT",
        "UPDATED_BY",
        "UPDATED_AT",
        "ROW_VERSION",
    ):
        assert col in tbl.c
    param_lov = metadata.tables["RECON_RPT_PARAM_LOV"]
    assert "SHARED_LOV_ID" in param_lov.c


def test_alembic_0020_upgrade_and_downgrade(tmp_path: Path) -> None:
    db_path = tmp_path / "m0020.db"
    db_url = f"sqlite:///{db_path}"
    cfg = _alembic_cfg(db_url)
    command.upgrade(cfg, "0019_report_studio")
    command.upgrade(cfg, "head")

    engine = create_engine(db_url)
    insp = inspect(engine)
    assert "RECON_RPT_SHARED_LOV" in insp.get_table_names()
    param_lov_cols = {c["name"] for c in insp.get_columns("RECON_RPT_PARAM_LOV")}
    assert "SHARED_LOV_ID" in param_lov_cols

    with engine.connect() as conn:
        menu_row = conn.execute(
            text("SELECT CODE, PATH, SOURCE_GROUP FROM RECON_MENU WHERE CODE = 'report_lov'")
        ).mappings().first()
        assert menu_row is not None
        assert menu_row["PATH"] == "/report-lovs"
        assert menu_row["SOURCE_GROUP"] == "CAU_HINH"
    engine.dispose()

    command.downgrade(cfg, "0019_report_studio")
    engine2 = create_engine(db_url)
    insp2 = inspect(engine2)
    assert "RECON_RPT_SHARED_LOV" not in insp2.get_table_names()
    param_lov_cols2 = {c["name"] for c in insp2.get_columns("RECON_RPT_PARAM_LOV")}
    assert "SHARED_LOV_ID" not in param_lov_cols2
    with engine2.connect() as conn:
        assert (
            conn.execute(text("SELECT 1 FROM RECON_MENU WHERE CODE = 'report_lov'")).scalar_one_or_none()
            is None
        )
    engine2.dispose()


def test_shared_lov_check_constraints_and_fk(tmp_path: Path) -> None:
    db_path = tmp_path / "m0020_ck.db"
    db_url = f"sqlite:///{db_path}"
    command.upgrade(_alembic_cfg(db_url), "head")

    engine = create_engine(db_url)
    now = _now()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys = ON"))
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO RECON_RPT_SHARED_LOV "
                    "(CODE, NAME, LOV_TYPE, CACHE_SECONDS, MAX_ROWS, IS_ACTIVE, CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                    "VALUES ('BAD_TYPE', 'Bad', 'INVALID', 300, 100, 'Y', 'admin', :now, 'admin', :now, 1)"
                ),
                {"now": now},
            )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO RECON_RPT_SHARED_LOV "
                "(CODE, NAME, LOV_TYPE, STATIC_JSON, CACHE_SECONDS, MAX_ROWS, IS_ACTIVE, CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                "VALUES ('LOV_STATUS', 'Trạng thái', 'STATIC', '[{\"value\":\"A\",\"label\":\"Active\"}]', 300, 5000, 'Y', 'admin', :now, 'admin', :now, 1)"
            ),
            {"now": now},
        )
    engine.dispose()


def test_menu_report_lov_and_metadata_migration_order() -> None:
    from app.services.metadata_migration import CONFIG_ONLY_TABLES, RECON_TABLES_ORDER
    from app.services.schema_inspector import TABLE_DESCRIPTIONS, domain_for_table
    from app.ui.menus import MENU_BY_CODE, ROLE_MENUS_SEED

    assert "report_lov" in MENU_BY_CODE
    assert MENU_BY_CODE["report_lov"].path == "/report-lovs"
    assert "report_lov" in ROLE_MENUS_SEED["TEMPLATE_OWNER"]
    assert "RECON_RPT_SHARED_LOV" in TABLE_DESCRIPTIONS
    assert domain_for_table("RECON_RPT_SHARED_LOV")[0] == "report"
    assert RECON_TABLES_ORDER.index("RECON_RPT_SHARED_LOV") < RECON_TABLES_ORDER.index("RECON_RPT_PARAM_LOV")
    assert "RECON_RPT_SHARED_LOV" in CONFIG_ONLY_TABLES


# ─── Bước 2: Service Shared LOV, report_param & report_studio ─────────────────


@pytest.fixture()
def lov_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app.core.context import Ctx, Role
    from app.core.crypto import encrypt_secret
    from app.db.metadata import recon_data_source, recon_lookup_code, recon_lookup_type, recon_user
    from app.engine.catalog import invalidate_catalog_cache
    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache
    from tests.conftest import seed_perm_basics

    invalidate_catalog_cache()
    db_file = tmp_path / "shared_lov_svc.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    src_file = tmp_path / "shared_lov_src.db"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-shared-lov-123456")
    from app.core.config import get_settings

    get_settings.cache_clear()
    engine = create_engine(db_url)
    metadata.create_all(engine)

    src_engine = create_engine(f"sqlite:///{src_file.as_posix()}")
    with src_engine.begin() as sconn:
        sconn.execute(
            text("CREATE TABLE DIM_BRANCH (BRANCH_CODE TEXT PRIMARY KEY, BRANCH_NAME TEXT NOT NULL, REGION TEXT NOT NULL)")
        )
        sconn.execute(
            text(
                "INSERT INTO DIM_BRANCH VALUES "
                "('HN', 'Hà Nội', 'NORTH'), ('HCM', 'TP. HCM', 'SOUTH'), ('DN', 'Đà Nẵng', 'CENTRAL')"
            )
        )
        sconn.execute(
            text("CREATE TABLE FACT_TXN (TXN_ID INTEGER PRIMARY KEY, BRANCH_CODE TEXT NOT NULL, AMOUNT NUMERIC NOT NULL)")
        )
        sconn.execute(
            text("INSERT INTO FACT_TXN VALUES (1, 'HN', 100), (2, 'HCM', 200), (3, 'DN', 300)")
        )
    src_engine.dispose()

    import app.services.data_source  # noqa: F401
    import app.services.report  # noqa: F401
    import app.services.report_param  # noqa: F401
    import app.services.report_source  # noqa: F401
    import app.services.report_studio  # noqa: F401
    import app.services.report_template  # noqa: F401

    for mod_path in (
        "app.db.engine",
        "app.services.perm",
        "app.services.menu_sync",
        "app.services.data_source",
        "app.services.report_source",
        "app.services.report_studio",
        "app.services.report_template",
        "app.services.report",
        "app.services.report_param",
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
                    EMAIL=f"{uname}@test.local",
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
        ds_res = conn.execute(
            recon_data_source.insert().values(
                NAME="SRC_SQLITE",
                ENV="DEV",
                PURPOSE="SOURCE",
                DB_TYPE="SQLITE",
                FILE_PATH=str(src_file),
                USERNAME="ro",
                PASSWORD_ENC=encrypt_secret("secret"),
                CALL_TIMEOUT_S=30,
                MAX_ROWS=100000,
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        ds_id = int(ds_res.inserted_primary_key[0])
        conn.execute(
            recon_lookup_type.insert().values(
                LOOKUP_TYPE="BRANCH_STATUS",
                TYPE_NAME="Trạng thái",
                IS_SYSTEM="N",
                IS_ACTIVE="Y",
            )
        )
        conn.execute(
            recon_lookup_code.insert().values(
                LOOKUP_TYPE="BRANCH_STATUS",
                LOOKUP_CODE="ACTIVE",
                MEANING="Đang hoạt động",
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
        "src_url": f"sqlite:///{src_file.as_posix()}",
        "engine": engine,
    }
    engine.dispose()


def test_shared_lov_crud_rbac_and_sql_guard(lov_env) -> None:
    from app.schemas.errors import ErrorCode
    from app.services.data_source import options_data_sources
    from app.services.shared_lov import (
        create_shared_lov,
        get_shared_lov,
        list_shared_lovs,
        options_shared_lovs,
        update_shared_lov,
    )

    owner = lov_env["owner"]
    viewer = lov_env["viewer"]
    ds_id = lov_env["ds_id"]

    # TEMPLATE_OWNER lấy được options_data_sources
    ds_opts = options_data_sources(owner, purpose="SOURCE")
    assert ds_opts.ok and len(ds_opts.data or []) == 1

    # VIEWER bị chặn tạo/đọc thư viện Shared LOV
    r_forbid = list_shared_lovs(viewer)
    assert not r_forbid.ok and r_forbid.code == ErrorCode.FORBIDDEN

    # Chặn SQL nguy hiểm (UPDATE/DELETE)
    r_bad_sql = create_shared_lov(
        owner,
        {
            "code": "LOV_BAD",
            "name": "Bad SQL",
            "lov_type": "SQL",
            "data_source_id": ds_id,
            "sql_text": "DELETE FROM DIM_BRANCH",
        },
    )
    assert not r_bad_sql.ok and r_bad_sql.code == ErrorCode.SQL_NOT_ALLOWED

    # Tạo STATIC Shared LOV
    r_create = create_shared_lov(
        owner,
        {
            "code": "LOV_SEGMENT",
            "name": "Phân khúc khách hàng",
            "lov_type": "STATIC",
            "static_json": [
                {"value": "VIP", "label": "Khách VIP"},
                {"value": "STD", "label": "Tiêu chuẩn"},
            ],
        },
    )
    assert r_create.ok, r_create.message
    lov_id = int(r_create.data["id"])
    assert r_create.data["row_version"] == 1

    # Optimistic lock conflict
    r_stale = update_shared_lov(
        owner,
        lov_id,
        {
            "name": "Đổi tên",
            "lov_type": "STATIC",
            "static_json": [{"value": "VIP", "label": "VIP"}],
            "row_version": 99,
        },
    )
    assert not r_stale.ok and r_stale.code == ErrorCode.STALE_DATA

    # Update hợp lệ
    r_upd = update_shared_lov(
        owner,
        lov_id,
        {
            "name": "Phân khúc KH v2",
            "lov_type": "STATIC",
            "static_json": [
                {"value": "VIP", "label": "VIP mới"},
                {"value": "CORP", "label": "Doanh nghiệp"},
            ],
            "row_version": 1,
        },
    )
    assert r_upd.ok and r_upd.data["row_version"] == 2

    r_get = get_shared_lov(owner, lov_id)
    assert r_get.ok and r_get.data["name"] == "Phân khúc KH v2"
    r_opts = options_shared_lovs(owner)
    assert r_opts.ok and any(o["code"] == "LOV_SEGMENT" for o in (r_opts.data or []))


def test_shared_lov_test_sql_usages_and_delete_guard(lov_env) -> None:
    from app.schemas.errors import ErrorCode
    from app.services.report import create_report
    from app.services.report_param import create_param, preview_layout, resolve_lov
    from app.services.report_template import create_template
    from app.services.shared_lov import (
        create_shared_lov,
        delete_shared_lov,
        list_shared_lov_usages,
        test_shared_lov_sql,
        update_shared_lov,
    )

    owner = lov_env["owner"]
    admin = lov_env["admin"]
    ds_id = lov_env["ds_id"]

    # Test SQL preview trước khi lưu (chạy thật qua SQLite FILE_PATH)
    r_test = test_shared_lov_sql(
        owner,
        {
            "data_source_id": ds_id,
            "sql_text": "SELECT BRANCH_CODE AS VALUE, BRANCH_NAME AS LABEL FROM DIM_BRANCH ORDER BY BRANCH_CODE",
        },
    )
    assert r_test.ok, r_test.message
    assert len(r_test.data["rows"]) == 3

    # Tạo Shared LOV SQL
    r_lov = create_shared_lov(
        owner,
        {
            "code": "LOV_BRANCH",
            "name": "Chi nhánh",
            "lov_type": "SQL",
            "data_source_id": ds_id,
            "sql_text": "SELECT BRANCH_CODE AS VALUE, BRANCH_NAME AS LABEL FROM DIM_BRANCH ORDER BY BRANCH_CODE",
            "cache_seconds": 300,
        },
    )
    assert r_lov.ok, r_lov.message
    shared_id = int(r_lov.data["id"])

    # Tạo report classic và gắn tham số dùng Shared LOV
    r_rep = create_report(
        admin,
        {"code": "RPT_LOV_TEST", "name": "Báo cáo LOV", "category_code": "SALES", "owner": "admin"},
    )
    assert r_rep.ok, r_rep.message
    report_id = int(r_rep.data["id"])
    r_tpl = create_template(
        admin,
        report_id,
        {
            "code": "MAIN",
            "name": "Mẫu chính",
            "data_source_id": ds_id,
            "source_type": "CUSTOM_SQL",
            "sql_text": "SELECT TXN_ID, BRANCH_CODE, AMOUNT FROM FACT_TXN WHERE BRANCH_CODE = :P_BRANCH",
        },
    )
    assert r_tpl.ok, r_tpl.message
    ver_id = int(r_tpl.data["versions"][0]["id"])
    r_param = create_param(
        admin,
        ver_id,
        {
            "code": "P_BRANCH",
            "label": "Chi nhánh",
            "data_type": "STRING",
            "control_type": "MULTI_SELECT",
            "filter_operator": "IN",
            "default_type": "FIRST_LOV",
            "lov": {"lov_type": "SHARED", "shared_lov_id": shared_id},
        },
    )
    assert r_param.ok, r_param.message
    param_id = int(r_param.data["id"])

    # Used By liệt kê đúng báo cáo
    r_usages = list_shared_lov_usages(owner, shared_id)
    assert r_usages.ok
    assert len(r_usages.data or []) == 1
    assert r_usages.data[0]["param_code"] == "P_BRANCH"

    # Không cho xóa khi đang được tham chiếu
    r_del_fail = delete_shared_lov(owner, shared_id)
    assert not r_del_fail.ok and r_del_fail.code == ErrorCode.CONFLICT

    # Resolve LOV động & preview_layout FIRST_LOV trên MULTI_SELECT
    r_opts = resolve_lov(admin, ver_id, param_id)
    assert r_opts.ok and [o["value"] for o in r_opts.data] == ["DN", "HCM", "HN"]
    r_prev = preview_layout(admin, ver_id)
    assert r_prev.ok
    assert r_prev.data["rows"][0]["params"][0]["value"] == ["DN"]

    # Cập nhật Shared LOV (thay đổi SQL) -> resolve_lov phản ánh ngay
    r_upd = update_shared_lov(
        owner,
        shared_id,
        {
            "name": "Chi nhánh miền Bắc",
            "lov_type": "SQL",
            "data_source_id": ds_id,
            "sql_text": "SELECT BRANCH_CODE AS VALUE, BRANCH_NAME AS LABEL FROM DIM_BRANCH WHERE REGION = 'NORTH'",
            "row_version": 1,
        },
    )
    assert r_upd.ok
    r_opts2 = resolve_lov(admin, ver_id, param_id)
    assert r_opts2.ok and [o["value"] for o in r_opts2.data] == ["HN"]

    # Đổi LOV của tham số về NONE rồi xóa Shared LOV thành công
    from app.services.report_param import update_param

    r_unpin = update_param(admin, ver_id, param_id, {"control_type": "TEXT", "default_type": "NONE", "lov": {"lov_type": "NONE"}})
    assert r_unpin.ok, r_unpin.message
    r_del_ok = delete_shared_lov(owner, shared_id)
    assert r_del_ok.ok


def test_studio_params_persist_shared_lov_and_multi_select(lov_env) -> None:
    from app.db.metadata import recon_rpt_model, recon_rpt_model_field, recon_rpt_model_table, recon_rpt_model_ver
    from app.services.report_studio import (
        build_param_filters,
        create_studio_report,
        open_or_create_studio_draft,
        save_studio_params,
    )
    from app.services.shared_lov import create_shared_lov

    owner = lov_env["owner"]
    ds_id = lov_env["ds_id"]
    engine = lov_env["engine"]
    now = _now()

    with engine.begin() as conn:
        m_id = int(
            conn.execute(
                recon_rpt_model.insert().values(
                    CODE="MOD_LOV",
                    NAME="Model LOV",
                    DATA_SOURCE_ID=ds_id,
                    IS_ARCHIVED="N",
                    CREATED_BY="owner",
                    CREATED_AT=now,
                    UPDATED_BY="owner",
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
                    CREATED_BY="owner",
                    CREATED_AT=now,
                    UPDATED_BY="owner",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            ).inserted_primary_key[0]
        )
        conn.execute(
            recon_rpt_model.update()
            .where(recon_rpt_model.c.ID == m_id)
            .values(ACTIVE_VERSION_ID=mv_id)
        )
        mt_id = int(
            conn.execute(
                recon_rpt_model_table.insert().values(
                    MODEL_VERSION_ID=mv_id,
                    ALIAS="F",
                    DISPLAY_NAME="Fact Txn",
                    SOURCE_OWNER="RO",
                    SOURCE_OBJECT="FACT_TXN",
                    OBJECT_TYPE="TABLE",
                    TABLE_ROLE="FACT",
                    GRAIN_DESC="1 tx",
                )
            ).inserted_primary_key[0]
        )
        conn.execute(
            recon_rpt_model_field.insert().values(
                TABLE_ID=mt_id,
                SOURCE_COLUMN="BRANCH_CODE",
                FIELD_CODE="BRANCH_CODE",
                DISPLAY_NAME="Chi nhánh",
                DATA_TYPE="STRING",
                FIELD_ROLE="DIMENSION",
                IS_VISIBLE="Y",
                DISPLAY_ORDER=10,
            )
        )

    r_lov = create_shared_lov(
        owner,
        {
            "code": "LOV_STUDIO_BR",
            "name": "Chi nhánh Studio",
            "lov_type": "STATIC",
            "static_json": [{"value": "HN", "label": "Hà Nội"}, {"value": "HCM", "label": "HCM"}],
        },
    )
    assert r_lov.ok
    shared_id = int(r_lov.data["id"])

    r_rep = create_studio_report(
        owner,
        {"code": "RPT_ST_LOV", "name": "Báo cáo Studio LOV", "model_version_id": mv_id},
    )
    assert r_rep.ok, r_rep.message
    ver_id = int(r_rep.data["version"]["id"])
    rv = int(r_rep.data["version"]["row_version"])

    r_save = save_studio_params(
        owner,
        ver_id,
        {
            "row_version": rv,
            "params": [
                {
                    "code": "P_BRANCH",
                    "label": "Chi nhánh",
                    "data_type": "STRING",
                    "control_type": "MULTI_SELECT",
                    "required": False,
                    "default_type": "NONE",
                    "display_row": 1,
                    "display_order": 10,
                    "grid_span": 6,
                    "filter_column": "BRANCH_CODE",
                    "filter_operator": "IN",
                    "is_visible": True,
                    "lov": {"lov_type": "SHARED", "shared_lov_id": shared_id},
                }
            ],
        },
    )
    assert r_save.ok, r_save.message
    r_draft = open_or_create_studio_draft(owner, int(r_rep.data["report"]["id"]))
    assert r_draft.ok
    params = r_draft.data["params"]
    assert len(params) == 1
    assert params[0]["control_type"] == "MULTI_SELECT"
    assert params[0]["lov"]["lov_type"] == "SHARED"
    assert params[0]["lov"]["shared_lov_id"] == shared_id
    assert params[0]["lov"]["shared_lov"]["code"] == "LOV_STUDIO_BR"

    filters = build_param_filters({"P_BRANCH": ["HN", "HCM"]}, params, r_draft.data["model"])
    assert len(filters) == 1
    assert filters[0]["operator"] == "IN"
    assert filters[0]["value"] == ["HN", "HCM"]
