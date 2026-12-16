"""Unit tests cho Task 1013 — Phân giải Data Source active lúc runtime cho Semantic Model."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, delete, text, update

from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.db.engine import dispose_db_engines
from app.db.metadata import (
    metadata,
    recon_data_source,
    recon_rpt_model,
    recon_rpt_model_field,
    recon_rpt_model_measure,
    recon_rpt_model_rel,
    recon_rpt_model_rls,
    recon_rpt_model_table,
    recon_rpt_model_ver,
    recon_user,
)
from app.engine.catalog import invalidate_catalog_cache
from app.schemas.errors import ErrorCode, ServiceError


@pytest.fixture(scope="module")
def _module_ds_db(tmp_path_factory: pytest.TempPathFactory):
    """Khởi tạo SQLite metadata DB + 2 DB nguồn một lần cho cả module test."""
    tmp_path = tmp_path_factory.mktemp("runtime_ds_mod")
    meta_db = tmp_path / "meta.db"
    dev_db = tmp_path / "gmd_dev.db"
    prod_db = tmp_path / "gmd_dwprod.db"
    meta_url = f"sqlite:///{meta_db.as_posix()}"

    for db_p, env_tag in ((dev_db, "DEV_ROW"), (prod_db, "PROD_ROW")):
        e = create_engine(f"sqlite:///{db_p.as_posix()}")
        with e.begin() as c:
            c.execute(text("CREATE TABLE FACT_BILL (ID INTEGER PRIMARY KEY, ORG_CODE TEXT, AMOUNT REAL)"))
            c.execute(
                text("INSERT INTO FACT_BILL (ID, ORG_CODE, AMOUNT) VALUES (1, :org, 100.0)"),
                {"org": env_tag},
            )
        e.dispose()

    engine = create_engine(meta_url)
    metadata.create_all(engine)

    from app.services.menu_sync import sync_from_code
    from tests.conftest import seed_perm_basics

    sync_from_code(engine)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        conn.execute(
            recon_user.insert().values(
                ID=1,
                USERNAME="admin",
                FULL_NAME="Admin",
                PASSWORD_HASH="hash",
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                FAILED_COUNT=0,
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now_utc,
                UPDATED_AT=now_utc,
                ROW_VERSION=1,
            )
        )
    seed_perm_basics(engine, {1: ["ADMIN"]})
    yield engine, meta_url, meta_db, dev_db, prod_db
    engine.dispose()


@pytest.fixture()
def runtime_ds_env(_module_ds_db, monkeypatch: pytest.MonkeyPatch):
    """Reset dữ liệu Data Source & Model sạch trước mỗi test case."""
    engine, meta_url, meta_db, dev_db, prod_db = _module_ds_db
    invalidate_catalog_cache()

    monkeypatch.setenv("RECON_DB_URL", meta_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "super-secret-key-123456789")
    get_settings.cache_clear()
    dispose_db_engines()

    from app.services import ai_analyst, semantic_query
    from app.services.perm import clear_perm_cache

    for mod_path in (
        "app.db.engine",
        "app.services.perm",
        "app.services.menu_sync",
        "app.services.source_conn",
        "app.services.report_run",
        "app.services.report_source",
        "app.services.semantic_model",
        "app.services.semantic_model_validate",
        "app.services.semantic_query",
        "app.services.ai_analyst",
        "app.engine.catalog",
    ):
        monkeypatch.setattr(f"{mod_path}.get_recon_engine", lambda: engine)

    now = datetime(2026, 12, 15, 10, 0, 0)
    with engine.begin() as conn:
        conn.execute(delete(recon_rpt_model_rls))
        conn.execute(delete(recon_rpt_model_measure))
        conn.execute(delete(recon_rpt_model_rel))
        conn.execute(delete(recon_rpt_model_field))
        conn.execute(delete(recon_rpt_model_table))
        conn.execute(delete(recon_rpt_model_ver))
        conn.execute(delete(recon_rpt_model))
        conn.execute(delete(recon_data_source))

        # ID=1: METADATA (SQLITE)
        conn.execute(
            recon_data_source.insert().values(
                ID=1,
                NAME="RECON_APP",
                ENV="DEV",
                PURPOSE="METADATA",
                DB_TYPE="SQLITE",
                FILE_PATH=str(meta_db),
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        # ID=2: GMD_DEV (Inactive)
        conn.execute(
            recon_data_source.insert().values(
                ID=2,
                NAME="GMD_DEV",
                ENV="DEV",
                PURPOSE="SOURCE",
                DB_TYPE="SQLITE",
                FILE_PATH=str(dev_db),
                DEFAULT_SCHEMA="main",
                IS_ACTIVE="N",
                IS_CURRENT_METADATA="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        # ID=3: GMD_DWPROD (Active)
        conn.execute(
            recon_data_source.insert().values(
                ID=3,
                NAME="GMD_DWPROD",
                ENV="PROD",
                PURPOSE="SOURCE",
                DB_TYPE="SQLITE",
                FILE_PATH=str(prod_db),
                DEFAULT_SCHEMA="main",
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now + timedelta(minutes=5),
            )
        )
        # Model ID=1 trỏ cấu hình gốc vào ID=2 (GMD_DEV)
        conn.execute(
            recon_rpt_model.insert().values(
                ID=1,
                CODE="FACT_BILL",
                NAME="Doanh Thu",
                DATA_SOURCE_ID=2,
                ACTIVE_VERSION_ID=1,
                IS_ARCHIVED="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        conn.execute(
            recon_rpt_model_ver.insert().values(
                ID=1,
                MODEL_ID=1,
                VERSION_NO=1,
                STATUS="DRAFT",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

    clear_perm_cache()
    semantic_query.invalidate_semantic_query_cache()
    with ai_analyst._SAMPLE_CACHE_LOCK:
        ai_analyst._SAMPLE_VALUES_CACHE.clear()
    ctx = Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN])
    yield engine, ctx
    semantic_query.invalidate_semantic_query_cache()


def test_resolve_active_ds_fallback_when_configured_inactive(runtime_ds_env) -> None:
    from app.services import semantic_model
    from app.services.source_conn import resolve_active_data_source_id

    _engine, ctx = runtime_ds_env
    eff_id, is_fb = resolve_active_data_source_id(2)
    assert eff_id == 3
    assert is_fb is True

    res = semantic_model.get_model_version_detail(ctx, 1)
    assert res.ok and res.data
    m = res.data["model"]
    assert m["data_source_id"] == 3
    assert m["configured_data_source_id"] == 2
    assert m["is_fallback_data_source"] is True
    assert m["data_source"]["name"] == "GMD_DWPROD"

    m_res = semantic_model.get_model(ctx, 1)
    assert m_res.ok and m_res.data
    assert m_res.data["data_source_id"] == 3
    assert m_res.data["is_fallback_data_source"] is True


def test_resolve_active_ds_prefers_configured_when_active(runtime_ds_env) -> None:
    from app.services import semantic_model
    from app.services.source_conn import resolve_active_data_source_id

    engine, ctx = runtime_ds_env
    with engine.begin() as conn:
        conn.execute(update(recon_data_source).where(recon_data_source.c.ID == 2).values(IS_ACTIVE="Y"))

    eff_id, is_fb = resolve_active_data_source_id(2)
    assert eff_id == 2
    assert is_fb is False

    res = semantic_model.get_model_version_detail(ctx, 1)
    assert res.ok and res.data
    assert res.data["model"]["data_source_id"] == 2
    assert res.data["model"]["is_fallback_data_source"] is False


def test_resolve_active_ds_does_not_cross_purpose_or_fail_silently(runtime_ds_env) -> None:
    from app.services.source_conn import resolve_active_data_source

    engine, _ctx = runtime_ds_env
    with engine.begin() as conn:
        # Tắt cả ID=2 và ID=3; chỉ còn ID=1 (PURPOSE='METADATA') đang active
        conn.execute(update(recon_data_source).where(recon_data_source.c.ID == 3).values(IS_ACTIVE="N"))

    with pytest.raises(ServiceError) as exc_info:
        with engine.connect() as conn:
            resolve_active_data_source(conn, 2)
    assert exc_info.value.code == ErrorCode.NOT_FOUND
    assert "GMD_DEV" in exc_info.value.message


def test_discover_add_table_validate_query_and_header_use_runtime_active_ds(runtime_ds_env) -> None:
    from app.services import ai_analyst, semantic_model, semantic_model_validate, semantic_query
    from app.ui.pages.report_model_studio import render_studio_header

    _engine, ctx = runtime_ds_env
    disc = semantic_model.discover_source_objects(ctx, 2, enrich=False)
    assert disc.ok and disc.data
    assert disc.data["data_source"]["id"] == 3
    assert any(o["name"] == "FACT_BILL" for o in disc.data["objects"])

    add_res = semantic_model.add_table_to_draft(
        ctx,
        1,
        {"source_owner": "main", "source_object": "FACT_BILL", "object_type": "TABLE"},
    )
    assert add_res.ok and add_res.data

    tbl_id = int(add_res.data["id"])
    semantic_model.update_table_props(
        ctx,
        tbl_id,
        {"table_role": "FACT", "grain_desc": "1 dòng / hóa đơn", "grain_keys": ["ID"]},
    )
    val_res = semantic_model_validate.validate_model(ctx, 1, check_physical=True)
    assert val_res.ok and val_res.data
    assert val_res.data["summary"]["error_count"] == 0
    assert any(i["code"] == "RUNTIME_FALLBACK_DATASOURCE" for i in val_res.data["issues"])

    # Publish để chạy semantic_query preview & ai_analyst sample_dimension_values trên nguồn active ID=3
    pub_res = semantic_model_validate.publish_model_version(ctx, 1, {"change_note": "v1"})
    assert pub_res.ok and pub_res.data
    assert pub_res.data["data_source_id"] == 3

    bundle = semantic_model.get_model_version_detail(ctx, 1).data
    assert bundle is not None
    org_fld = next(f for f in bundle["tables"][0]["fields"] if f["source_column"] == "ORG_CODE")

    samples = ai_analyst.sample_dimension_values(bundle)
    assert samples.get(int(org_fld["id"])) == ["PROD_ROW"]

    prev_res = semantic_query.execute_semantic_preview(
        ctx,
        {
            "model_version_id": 1,
            "dimensions": [{"field_id": int(org_fld["id"])}],
            "measures": [],
            "visual_type": "TABLE",
        },
    )
    assert prev_res.ok and prev_res.data
    assert prev_res.data["rows"][0][org_fld["field_code"]] == "PROD_ROW"

    # Header Model Studio hiển thị badge nguồn thay thế
    header_str = str(render_studio_header(bundle))
    assert "GMD_DWPROD" in header_str


def test_load_bundle_cached_refreshes_active_ds_on_toggle(runtime_ds_env) -> None:
    from app.services import semantic_query

    engine, _ctx = runtime_ds_env
    with engine.connect() as conn:
        b1 = semantic_query.load_bundle_cached(conn, 1)
        assert b1["model"]["data_source_id"] == 3
        assert b1["model"]["is_fallback_data_source"] is True

    with engine.begin() as conn:
        conn.execute(update(recon_data_source).where(recon_data_source.c.ID == 2).values(IS_ACTIVE="Y"))

    with engine.connect() as conn:
        b2 = semantic_query.load_bundle_cached(conn, 1)
        assert b2["model"]["data_source_id"] == 2
        assert b2["model"]["is_fallback_data_source"] is False


def test_oracle_fallback_remaps_source_owner_and_list_models_filters_runtime_ds(runtime_ds_env) -> None:
    """Mục 10 & 12: Oracle fallback ánh xạ SOURCE_OWNER sang schema nguồn active và list_models lọc đúng runtime DS."""
    from app.services import semantic_model

    engine, ctx = runtime_ds_env
    with engine.begin() as conn:
        conn.execute(
            update(recon_data_source)
            .where(recon_data_source.c.ID == 2)
            .values(DB_TYPE="ORACLE", DEFAULT_SCHEMA="GMD_DEV_OWNER")
        )
        conn.execute(
            update(recon_data_source)
            .where(recon_data_source.c.ID == 3)
            .values(DB_TYPE="ORACLE", DEFAULT_SCHEMA="GMD_PROD_OWNER")
        )
        conn.execute(
            recon_rpt_model_table.insert().values(
                ID=10,
                MODEL_VERSION_ID=1,
                SOURCE_OWNER="GMD_DEV_OWNER",
                SOURCE_OBJECT="FACT_BILL",
                OBJECT_TYPE="TABLE",
                ALIAS="fact",
                DISPLAY_NAME="Fact Bill",
                TABLE_ROLE="FACT",
                IS_HIDDEN="N",
                POS_X=0,
                POS_Y=0,
            )
        )

    res = semantic_model.get_model_version_detail(ctx, 1)
    assert res.ok and res.data
    assert res.data["tables"][0]["source_owner"] == "GMD_PROD_OWNER"
    assert res.data["tables"][0]["configured_source_owner"] == "GMD_DEV_OWNER"

    # list_models lọc theo data_source_id=3 (nguồn runtime fallback) phải trả về Model ID=1
    listed = semantic_model.list_models(ctx, data_source_id=3)
    assert listed.ok and listed.data
    assert [int(m["id"]) for m in listed.data] == [1]

    # Khi bật lại nguồn 2, source_owner tự khôi phục về GMD_DEV_OWNER
    with engine.begin() as conn:
        conn.execute(update(recon_data_source).where(recon_data_source.c.ID == 2).values(IS_ACTIVE="Y"))
    res_back = semantic_model.get_model_version_detail(ctx, 1)
    assert res_back.ok and res_back.data
    assert res_back.data["tables"][0]["source_owner"] == "GMD_DEV_OWNER"


def test_report_run_prod_guard_and_sql_lov_use_runtime_active_ds(runtime_ds_env) -> None:
    """Mục 11: _check_prod_admin theo nguồn runtime và LOV SQL tự fallback sang nguồn active."""
    from app.db.metadata import (
        recon_report,
        recon_report_run,
        recon_report_template,
        recon_rpt_tpl_ver,
        recon_user_role,
    )
    from app.services import report_param, report_run
    from tests.conftest import seed_perm_basics

    engine, _ctx = runtime_ds_env
    now = datetime(2026, 12, 15, 10, 0, 0)
    with engine.begin() as conn:
        conn.execute(delete(recon_report_run))
        conn.execute(delete(recon_rpt_tpl_ver))
        conn.execute(delete(recon_report_template))
        conn.execute(delete(recon_report))
        conn.execute(delete(recon_user_role).where(recon_user_role.c.USER_ID == 2))
        conn.execute(delete(recon_user).where(recon_user.c.ID == 2))
        conn.execute(
            recon_user.insert().values(
                ID=2,
                USERNAME="op1",
                FULL_NAME="Operator 1",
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
        conn.execute(
            recon_report.insert().values(
                ID=1,
                CODE="RPT_STUDIO",
                NAME="Báo cáo Studio",
                OWNER="admin",
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        conn.execute(
            recon_report_template.insert().values(
                ID=1,
                REPORT_ID=1,
                CODE="MAIN",
                NAME="Main",
                ACTIVE_VERSION_ID=1,
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        # TPL_VER ghi nhận DATA_SOURCE_ID=2 (DEV) nhưng hiện nguồn 2 tắt, model đang fallback sang 3 (PROD)
        conn.execute(
            recon_rpt_tpl_ver.insert().values(
                ID=1,
                TEMPLATE_ID=1,
                VERSION_NO=1,
                STATUS="ACTIVE",
                DATA_SOURCE_ID=2,
                MODEL_VERSION_ID=1,
                SOURCE_TYPE="SEMANTIC_MODEL",
                TIMEOUT_SEC=60,
                PREVIEW_MAX_ROWS=100,
                EXPORT_MAX_ROWS=1000,
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

    seed_perm_basics(engine, {1: ["ADMIN"], 2: ["OPERATOR"]})
    op_ctx = Ctx(user_id=2, username="op1", full_name="Operator 1", roles=[Role.OPERATOR])
    # Nguồn runtime là ID=3 (ENV='PROD') -> Operator bị chặn ngay từ create_report_run
    res_block = report_run.create_report_run(op_ctx, report_id=1, visual_id=1)
    assert not res_block.ok
    assert res_block.code == ErrorCode.FORBIDDEN
    assert "PROD" in res_block.message

    # SQL LOV trỏ vào ID=2 (đang tắt) tự fallback sang ID=3 (đang bật)
    opts = report_param._resolve_lov_options(
        engine,
        None,
        {
            "lov": {
                "lov_type": "SQL",
                "data_source_id": 2,
                "sql_text": "SELECT ORG_CODE AS VALUE, ORG_CODE AS LABEL FROM FACT_BILL",
                "cache_seconds": 0,
                "max_rows": 50,
            }
        },
        {},
    )
    assert opts == [{"value": "PROD_ROW", "label": "PROD_ROW"}]


def test_data_source_toggle_invalidates_peek_bundle_cache(runtime_ds_env) -> None:
    """Mục 12: bật/tắt Data Source qua service data_source phải xóa cache semantic_query."""
    from app.services import data_source, semantic_query

    engine, ctx = runtime_ds_env
    with engine.connect() as conn:
        semantic_query.load_bundle_cached(conn, 1)
    assert semantic_query.peek_bundle_cached(1, engine) is not None

    act_res = data_source.activate_data_source(ctx, 2)
    assert act_res.ok
    assert semantic_query.peek_bundle_cached(1, engine) is None
