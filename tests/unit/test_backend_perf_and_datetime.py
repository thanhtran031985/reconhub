"""Regression tests for Task 118 Pillar 2 & 3:
- Python 3.12 sqlite3 datetime/date adapter (zero DeprecationWarning)
- SQLite NullPool caching & Oracle QueuePool sizing in app/db/engine.py
- URL-keyed table-existence caches & static metadata column resolution (0 VPN reflection)
- Batched SQL queries (eliminating N+1 in list_models, list_roles, _load_params_with_lov, smtp_settings, worker_health)
- Shared helpers in app/core/time.py, app/db/helpers.py, worker/heartbeat.py, and app/engine/export_styles.py
"""

from __future__ import annotations

import io
import sqlite3
import threading
import warnings
import zipfile
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator
from unittest.mock import patch

import pytest
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.pool import NullPool, QueuePool

from app.core.context import Ctx, Role
from app.db.helpers import pk_from_insert
from app.db.metadata import (
    metadata,
    recon_data_source,
    recon_report,
    recon_report_run,
    recon_report_template,
    recon_rpt_model,
    recon_rpt_model_rel,
    recon_rpt_model_table,
    recon_rpt_model_ver,
    recon_rpt_param,
    recon_rpt_param_lov,
    recon_rpt_shared_lov,
    recon_rpt_tpl_ver,
    recon_user,
)
from tests.conftest import seed_perm_basics


@contextmanager
def _count_queries(engine: Engine) -> Iterator[list[str]]:
    statements: list[str] = []

    def _before_exec(_conn: Any, _cursor: Any, statement: str, _params: Any, _ctx: Any, _many: bool) -> None:
        s = statement.strip().upper()
        if not s.startswith("PRAGMA"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", _before_exec)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", _before_exec)


def test_python312_sqlite3_datetime_adapter_emits_zero_warnings() -> None:
    import app.db  # noqa: F401 - ensures adapter registration

    dt_sec = datetime(2026, 12, 5, 10, 20, 30)
    dt_us = datetime(2026, 12, 5, 10, 20, 30, 654321)
    d_val = date(2026, 12, 5)

    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)

        raw = sqlite3.connect(":memory:")
        try:
            row_raw = raw.execute("SELECT ?, ?, ?", (dt_sec, dt_us, d_val)).fetchone()
            assert row_raw == ("2026-12-05 10:20:30", "2026-12-05 10:20:30.654321", "2026-12-05")
        finally:
            raw.close()

        eng = create_engine("sqlite:///:memory:")
        try:
            with eng.connect() as conn:
                row_sa = conn.execute(
                    text("SELECT :dt_sec, :dt_us, :d_val"),
                    {"dt_sec": dt_sec, "dt_us": dt_us, "d_val": d_val},
                ).fetchone()
                assert row_sa == ("2026-12-05 10:20:30", "2026-12-05 10:20:30.654321", "2026-12-05")
        finally:
            eng.dispose()


def test_db_engine_caching_nullpool_and_windows_file_release(tmp_path: Path) -> None:
    from app.db.engine import dispose_db_engines, get_db_engine, get_oracle_engine

    db_file = tmp_path / "engine_cache_test.db"
    url = f"sqlite:///{db_file.as_posix()}"

    e1 = get_db_engine(url)
    e2 = get_db_engine(url)
    assert e1 is e2
    assert isinstance(e1.pool, NullPool)

    with e1.begin() as conn:
        conn.execute(text("CREATE TABLE T_PROBE (ID INTEGER PRIMARY KEY)"))

    # NullPool must immediately release Windows file locks after connection closes
    db_file.unlink()
    assert not db_file.exists()

    # In-memory SQLite must never share cached Engine instances
    m1 = get_db_engine("sqlite:///:memory:")
    m2 = get_db_engine("sqlite:///:memory:")
    assert m1 is not m2
    m1.dispose()
    m2.dispose()

    ora = get_oracle_engine("oracle+oracledb://scott:tiger@127.0.0.1:1521/FREEPDB1")
    try:
        assert isinstance(ora.pool, QueuePool)
        assert ora.pool.size() == 5
    finally:
        ora.dispose()
        dispose_db_engines()


def test_url_keyed_table_caches_and_static_metadata_no_reflection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.dynamic_form import renderer
    from app.services import perm, sso_client, sso_provider

    db_file = tmp_path / "url_cache.db"
    url = f"sqlite:///{db_file.as_posix()}"
    eng_a = create_engine(url)
    eng_b = create_engine(url)
    metadata.create_all(eng_a)
    perm.clear_perm_cache()

    try:
        assert perm._tables_exist(eng_a) is True
        with _count_queries(eng_b) as q_perm:
            assert perm._tables_exist(eng_b) is True
        assert len(q_perm) == 0

        assert sso_client._identity_table_exists(eng_a) is True
        with _count_queries(eng_b) as q_id:
            assert sso_client._identity_table_exists(eng_b) is True
        assert len(q_id) == 0

        assert sso_provider._provider_table_exists(eng_a) is True
        with _count_queries(eng_b) as q_prov:
            assert sso_provider._provider_table_exists(eng_b) is True
        assert len(q_prov) == 0

        # renderer._resolve_core_columns should resolve static metadata tables without live inspect(conn)
        monkeypatch.setattr("app.dynamic_form.renderer.db_engine.get_recon_engine", lambda: eng_a)
        from app.dynamic_form.models import EntityMeta

        monkeypatch.setattr(
            "app.dynamic_form.renderer.repo.get_entity",
            lambda code: EntityMeta(
                entity_code="DATA_SOURCE",
                entity_name="Data Source",
                table_name="RECON_DATA_SOURCE",
                pk_column="ID",
            ),
        )
        with _count_queries(eng_a) as q_dff:
            cols = renderer._resolve_core_columns("DATA_SOURCE")
        assert "HOST" in cols and "SERVICE_NAME" in cols
        assert len(q_dff) == 0
    finally:
        eng_a.dispose()
        eng_b.dispose()


def test_batched_queries_no_n_plus_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.time import utc_now_naive
    from app.services import report_param, report_run, role, semantic_model, smtp_settings, worker_health

    db_file = tmp_path / "n_plus_one.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}")
    metadata.create_all(eng)

    for mod in (
        "app.services.menu_sync",
        "app.services.perm",
        "app.services.role",
        "app.services.semantic_model",
        "app.services.report_run",
        "app.services.smtp_settings",
        "app.services.worker_health",
    ):
        monkeypatch.setattr(f"{mod}.get_recon_engine", lambda: eng)

    now = utc_now_naive()
    with eng.begin() as conn:
        conn.execute(
            recon_user.insert().values(
                ID=1,
                USERNAME="admin",
                FULL_NAME="Admin",
                PASSWORD_HASH="h",
                IS_ACTIVE="Y",
                CREATED_BY="SEED",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
    seed_perm_basics(eng, {1: ["ADMIN"]})
    admin_ctx = Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN])

    with eng.begin() as conn:
        ds_id = pk_from_insert(
            conn.execute(
                recon_data_source.insert().values(
                    NAME="DS1",
                    ENV="DEV",
                    PURPOSE="SOURCE",
                    DB_TYPE="SQLITE",
                    IS_ACTIVE="Y",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        for idx in range(8):
            m_id = pk_from_insert(
                conn.execute(
                    recon_rpt_model.insert().values(
                        CODE=f"MDL_{idx:02d}",
                        NAME=f"Model {idx}",
                        DATA_SOURCE_ID=ds_id,
                        IS_ARCHIVED="N",
                        CREATED_BY="admin",
                        CREATED_AT=now,
                        UPDATED_BY="admin",
                        UPDATED_AT=now,
                        ROW_VERSION=1,
                    )
                )
            )
            v_id = pk_from_insert(
                conn.execute(
                    recon_rpt_model_ver.insert().values(
                        MODEL_ID=m_id,
                        VERSION_NO=1,
                        STATUS="ACTIVE",
                        CREATED_BY="admin",
                        CREATED_AT=now,
                        UPDATED_BY="admin",
                        UPDATED_AT=now,
                    )
                )
            )
            conn.execute(recon_rpt_model.update().where(recon_rpt_model.c.ID == m_id).values(ACTIVE_VERSION_ID=v_id))
            t1 = pk_from_insert(
                conn.execute(
                    recon_rpt_model_table.insert().values(
                        MODEL_VERSION_ID=v_id,
                        SOURCE_OWNER="MAIN",
                        SOURCE_OBJECT="FACT_T",
                        OBJECT_TYPE="TABLE",
                        ALIAS="f",
                        DISPLAY_NAME="Fact T",
                        TABLE_ROLE="FACT",
                        IS_HIDDEN="N",
                        POS_X=0,
                        POS_Y=0,
                    )
                )
            )
            t2 = pk_from_insert(
                conn.execute(
                    recon_rpt_model_table.insert().values(
                        MODEL_VERSION_ID=v_id,
                        SOURCE_OWNER="MAIN",
                        SOURCE_OBJECT="DIM_T",
                        OBJECT_TYPE="TABLE",
                        ALIAS="d",
                        DISPLAY_NAME="Dim T",
                        TABLE_ROLE="DIMENSION",
                        IS_HIDDEN="N",
                        POS_X=100,
                        POS_Y=0,
                    )
                )
            )
            conn.execute(
                recon_rpt_model_rel.insert().values(
                    MODEL_VERSION_ID=v_id,
                    NAME=f"REL_{idx}",
                    FROM_TABLE_ID=t1,
                    FROM_COLUMN="DIM_ID",
                    TO_TABLE_ID=t2,
                    TO_COLUMN="ID",
                    CARDINALITY="MANY_TO_ONE",
                    JOIN_TYPE="LEFT_OUTER",
                    CROSS_FILTER="SINGLE",
                    IS_ACTIVE="Y",
                )
            )

        rpt_id = pk_from_insert(
            conn.execute(
                recon_report.insert().values(
                    CODE="RPT_PERF",
                    NAME="Perf Report",
                    OWNER="admin",
                    IS_VISIBLE="Y",
                    IS_ACTIVE="Y",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_BY="admin",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        )
        tpl_id = pk_from_insert(
            conn.execute(
                recon_report_template.insert().values(
                    REPORT_ID=rpt_id,
                    CODE="MAIN",
                    NAME="Main",
                    DISPLAY_ORDER=1,
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_BY="admin",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        )
        ver_id = pk_from_insert(
            conn.execute(
                recon_rpt_tpl_ver.insert().values(
                    TEMPLATE_ID=tpl_id,
                    VERSION_NO=1,
                    STATUS="DRAFT",
                    DATA_SOURCE_ID=ds_id,
                    SOURCE_TYPE="CUSTOM_SQL",
                    SQL_TEXT="SELECT 1",
                    TIMEOUT_SEC=60,
                    PREVIEW_MAX_ROWS=500,
                    EXPORT_MAX_ROWS=50000,
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_BY="admin",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        )
        slov_id = pk_from_insert(
            conn.execute(
                recon_rpt_shared_lov.insert().values(
                    CODE="SLOV_01",
                    NAME="Shared LOV 1",
                    LOV_TYPE="STATIC",
                    STATIC_JSON=[{"value": "A", "label": "A"}],
                    CACHE_SECONDS=300,
                    MAX_ROWS=500,
                    IS_ACTIVE="Y",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_BY="admin",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        )
        for p_idx in range(8):
            pid = pk_from_insert(
                conn.execute(
                    recon_rpt_param.insert().values(
                        VERSION_ID=ver_id,
                        CODE=f"P_{p_idx}",
                        LABEL=f"Param {p_idx}",
                        DATA_TYPE="STRING",
                        CONTROL_TYPE="SELECT",
                        REQUIRED="N",
                        DISPLAY_ROW=1,
                        DISPLAY_ORDER=p_idx,
                        GRID_SPAN=3,
                        IS_VISIBLE="Y",
                    )
                )
            )
            conn.execute(
                recon_rpt_param_lov.insert().values(
                    PARAM_ID=pid,
                    LOV_TYPE="STATIC",
                    STATIC_JSON=[{"value": "1", "label": "One"}],
                    CACHE_SECONDS=60,
                    MAX_ROWS=100,
                    SHARED_LOV_ID=slov_id,
                )
            )
        for r_idx in range(5):
            conn.execute(
                recon_report_run.insert().values(
                    REPORT_ID=rpt_id,
                    TEMPLATE_ID=tpl_id,
                    VERSION_ID=ver_id,
                    STATUS="DONE",
                    PARAMS_JSON={},
                    ROW_COUNT=10,
                    QUERY_MS=100 + r_idx * 20,
                    CREATED_BY="admin",
                    CREATED_AT=now,
                )
            )

    try:
        role.list_roles(admin_ctx)

        with _count_queries(eng) as q_models:
            res_models = semantic_model.list_models(admin_ctx)
        assert res_models.ok and res_models.data is not None
        assert len(res_models.data) == 8
        assert all(
            m["fact_count"] == 1 and m["dimension_count"] == 1 and m["relationship_count"] == 1
            for m in res_models.data
        )
        assert len(q_models) <= 6, f"Expected batched <=6 queries, got {len(q_models)}"

        with _count_queries(eng) as q_roles:
            res_roles = role.list_roles(admin_ctx)
        assert res_roles.ok and res_roles.data is not None
        assert len(res_roles.data) >= 4
        assert len(q_roles) <= 4, f"Expected batched <=4 queries, got {len(q_roles)}"

        with eng.connect() as conn:
            with _count_queries(eng) as q_params:
                params = report_param._load_params_with_lov(conn, ver_id)
        assert len(params) == 8
        assert all(p["lov"]["shared_lov"]["code"] == "SLOV_01" for p in params)
        assert len(q_params) <= 3, f"Expected batched <=3 queries, got {len(q_params)}"

        res_runs = report_run.list_report_runs(admin_ctx, page=1, page_size=2)
        assert res_runs.ok and res_runs.data is not None
        assert res_runs.data["total"] == 5 and len(res_runs.data["runs"]) == 2

        res_metrics = report_run.report_run_metrics(admin_ctx)
        assert res_metrics.ok and res_metrics.data is not None
        assert res_metrics.data["total_runs"] == 5
        assert res_metrics.data["total_rows"] == 50
        assert res_metrics.data["avg_query_ms"] == 140

        with _count_queries(eng) as q_smtp:
            cfg = smtp_settings.get_smtp_config_internal()
        assert cfg["port"] == 587
        assert len(q_smtp) == 1

        worker_health.write_worker_heartbeat(eng, "w-1", "recon", now=now)
        worker_health.write_worker_heartbeat(eng, "w-2", "export", now=now)
        with _count_queries(eng) as q_wh:
            wh = worker_health.get_worker_health(eng, now=now)
        assert wh["status"] == "running"
        assert len(q_wh) == 1
    finally:
        eng.dispose()


def test_shared_helpers_and_export_builders() -> None:
    from app.core.time import format_dt, to_iso, utc_now_naive
    from app.engine.template_export import (
        build_templates_list_docx,
        build_templates_list_excel,
        build_templates_list_pdf,
    )
    from app.engine.user_export import build_users_list_pdf
    from worker.heartbeat import start_heartbeat_thread

    now = utc_now_naive()
    assert now.tzinfo is None
    assert to_iso(now) == now.isoformat()
    assert format_dt(datetime(2026, 12, 5, 8, 9, 10), "%d/%m/%Y %H:%M") == "05/12/2026 08:09"

    ticks: list[datetime] = []
    stop_ev = threading.Event()
    t = start_heartbeat_thread(stop_ev, lambda ts: ticks.append(ts), interval_seconds=0.02)
    stop_ev.set()
    t.join(timeout=1.0)
    assert not t.is_alive()

    tmpl_items = [{"code": "T1", "name": "Template 1", "status": "ACTIVE", "field_count": 3}]
    xlsx_b = build_templates_list_excel(tmpl_items, exported_by="admin")
    assert xlsx_b.startswith(b"PK")
    docx_b = build_templates_list_docx(tmpl_items, exported_by="admin")
    with zipfile.ZipFile(io.BytesIO(docx_b), "r") as zf:
        assert "DANH SÁCH TEMPLATE ĐỐI SOÁT" in zf.read("word/document.xml").decode("utf-8")

    with patch("playwright.sync_api.sync_playwright", side_effect=RuntimeError("no browser")):
        fallback = build_users_list_pdf([{"username": "u1", "full_name": "U1", "is_active": "Y"}])
    assert "DANH SÁCH TÀI KHOẢN NGƯỜI DÙNG".encode("utf-8") in fallback
    _ = build_templates_list_pdf
