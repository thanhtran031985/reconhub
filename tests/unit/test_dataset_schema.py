"""Tests cho schema Dataset Core, migration 0026, drift guard RECON_DS_* và menu datasets (Bước 1 task 120)."""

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


def test_dataset_core_tables_in_metadata() -> None:
    expected = {
        "RECON_DATASET",
        "RECON_DATASET_COL",
        "RECON_INGEST_BATCH",
    }
    assert expected <= set(metadata.tables.keys())


def test_alembic_0026_upgrade_and_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "mig0026.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-1234567890")
    from app.core.config import get_settings

    get_settings.cache_clear()
    cfg = _alembic_cfg(db_url)
    command.upgrade(cfg, "0025_cau_hinh_ext_attrs")

    engine = create_engine(db_url)
    try:
        before_tables = set(inspect(engine).get_table_names())
        assert "RECON_DATASET" not in before_tables

        command.upgrade(cfg, "0026_dataset_core")
        after_tables = set(inspect(engine).get_table_names())
        expected = {
            "RECON_DATASET",
            "RECON_DATASET_COL",
            "RECON_INGEST_BATCH",
        }
        assert expected <= after_tables

        with engine.connect() as conn:
            menu_exists = conn.execute(
                text("SELECT PATH FROM RECON_MENU WHERE CODE = 'datasets'")
            ).scalar_one_or_none()
            assert menu_exists == "/datasets"

            granted_roles = {
                str(r[0])
                for r in conn.execute(
                    text(
                        "SELECT ro.CODE FROM RECON_ROLE_MENU rm "
                        "JOIN RECON_ROLE ro ON ro.ID = rm.ROLE_ID "
                        "WHERE rm.MENU_CODE = 'datasets'"
                    )
                ).fetchall()
            }
            assert {"TEMPLATE_OWNER", "OPERATOR"} <= granted_roles
            assert "VIEWER" not in granted_roles

        command.downgrade(cfg, "0025_cau_hinh_ext_attrs")
        downgraded_tables = set(inspect(engine).get_table_names())
        for name in expected:
            assert name not in downgraded_tables
    finally:
        engine.dispose()


def test_dataset_check_constraints(tmp_path: Path) -> None:
    db_file = tmp_path / "ds_constraints.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        metadata.create_all(engine)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO RECON_DATASET "
                    "(CODE, NAME, TABLE_NAME, DEFAULT_WRITE_MODE, ROW_COUNT_CACHED, IS_ACTIVE, "
                    "CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                    "VALUES ('SALES_DAILY', 'Doanh thu ngày', 'RECON_DS_SALES_DAILY', 'APPEND', 0, 'Y', "
                    "'admin', :now, 'admin', :now, 1)"
                ),
                {"now": now},
            )

        # Sai DEFAULT_WRITE_MODE -> IntegrityError
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO RECON_DATASET "
                        "(CODE, NAME, TABLE_NAME, DEFAULT_WRITE_MODE, ROW_COUNT_CACHED, IS_ACTIVE, "
                        "CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                        "VALUES ('BAD_MODE', 'Sai mode', 'RECON_DS_BAD_MODE', 'OVERWRITE_ALL', 0, 'Y', "
                        "'admin', :now, 'admin', :now, 1)"
                    ),
                    {"now": now},
                )

        # Sai DATA_TYPE trên RECON_DATASET_COL -> IntegrityError
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO RECON_DATASET_COL "
                        "(DATASET_ID, COL_NAME, LABEL, DATA_TYPE, IS_REQUIRED, IS_BUSINESS_KEY, DISPLAY_ORDER) "
                        "VALUES (1, 'AMT', 'Số tiền', 'FLOAT64_BAD', 'N', 'N', 10)"
                    )
                )

        # Sai STATUS trên RECON_INGEST_BATCH -> IntegrityError
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO RECON_INGEST_BATCH "
                        "(DATASET_ID, SOURCE_TYPE, WRITE_MODE, STATUS, TOTAL_ROWS, INSERTED_ROWS, "
                        "UPDATED_ROWS, DELETED_ROWS, REJECTED_ROWS, CREATED_BY, CREATED_AT) "
                        "VALUES (1, 'FILE_UPLOAD', 'APPEND', 'UNKNOWN_STATUS', 0, 0, 0, 0, 0, 'admin', :now)"
                    ),
                    {"now": now},
                )
    finally:
        engine.dispose()


def test_schema_drift_ignores_dynamic_recon_ds_tables_but_flags_rogue_tables(tmp_path: Path) -> None:
    from app.services.schema_drift import check_live_drift

    db_file = tmp_path / "drift_ds.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        metadata.create_all(engine)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE RECON_DS_BANK_STMT ("
                    "__ID INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "__BATCH_ID INTEGER NOT NULL, "
                    "TXN_ID VARCHAR(60) NOT NULL, "
                    "AMOUNT NUMERIC(28, 6))"
                )
            )
        res_clean = check_live_drift(engine)
        assert res_clean == {"status": "SYNCED", "drifts": []}

        # Bảng lạ không mang tiền tố RECON_DS_ vẫn phải bị phát hiện là TABLE_EXTRA
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE ROGUE_EXTRA_TABLE (ID INTEGER PRIMARY KEY)"))
        res_rogue = check_live_drift(engine)
        assert res_rogue["status"] == "DRIFT"
        assert any(d["type"] == "TABLE_EXTRA" and d["table"] == "ROGUE_EXTRA_TABLE" for d in res_rogue["drifts"])
    finally:
        engine.dispose()


def test_datasets_menu_and_role_seed() -> None:
    from app.ui.menus import MENU_BY_CODE, ROLE_MENUS_SEED

    assert "datasets" in MENU_BY_CODE
    m = MENU_BY_CODE["datasets"]
    assert m.path == "/datasets"
    assert m.group == "CAU_HINH"
    assert "datasets" in ROLE_MENUS_SEED["TEMPLATE_OWNER"]
    assert "datasets" in ROLE_MENUS_SEED["OPERATOR"]
    assert "datasets" not in ROLE_MENUS_SEED["VIEWER"]
