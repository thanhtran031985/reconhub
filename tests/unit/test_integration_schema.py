"""Tests cho schema REST API Connector & Integration Flow, migration 0027 và menu integrations (Bước 1 task 121)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.db.metadata import metadata
from app.services.schema_drift import check_live_drift

ROOT = Path(__file__).resolve().parent.parent.parent


def _alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_integration_tables_in_metadata() -> None:
    expected = {"RECON_API_CONNECTOR", "RECON_INTEGRATION_FLOW"}
    assert expected <= set(metadata.tables.keys())
    for tbl_name in expected:
        assert "EXT_ATTRS" in metadata.tables[tbl_name].c


def test_alembic_0027_upgrade_and_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "mig0027.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-1234567890")
    from app.core.config import get_settings

    get_settings.cache_clear()
    cfg = _alembic_cfg(db_url)
    command.upgrade(cfg, "0026_dataset_core")

    engine = create_engine(db_url)
    try:
        before_tables = set(inspect(engine).get_table_names())
        assert "RECON_API_CONNECTOR" not in before_tables
        assert "RECON_INTEGRATION_FLOW" not in before_tables

        command.upgrade(cfg, "0027_integration_flows")
        after_tables = set(inspect(engine).get_table_names())
        assert {"RECON_API_CONNECTOR", "RECON_INTEGRATION_FLOW"} <= after_tables

        with engine.connect() as conn:
            menu_row = (
                conn.execute(
                    text(
                        "SELECT PATH, SOURCE_GROUP, SOURCE_ORDER, ICON "
                        "FROM RECON_MENU WHERE CODE = 'integrations'"
                    )
                )
                .mappings()
                .first()
            )
            assert menu_row is not None
            assert menu_row["PATH"] == "/integrations"
            assert menu_row["SOURCE_GROUP"] == "CAU_HINH"
            assert menu_row["SOURCE_ORDER"] == 37
            assert menu_row["ICON"] == "lucide:workflow"

            granted_roles = {
                str(r[0])
                for r in conn.execute(
                    text(
                        "SELECT ro.CODE FROM RECON_ROLE_MENU rm "
                        "JOIN RECON_ROLE ro ON ro.ID = rm.ROLE_ID "
                        "WHERE rm.MENU_CODE = 'integrations'"
                    )
                ).fetchall()
            }
            assert "TEMPLATE_OWNER" in granted_roles
            assert "OPERATOR" not in granted_roles
            assert "VIEWER" not in granted_roles

        command.downgrade(cfg, "0026_dataset_core")
        downgraded_tables = set(inspect(engine).get_table_names())
        assert "RECON_API_CONNECTOR" not in downgraded_tables
        assert "RECON_INTEGRATION_FLOW" not in downgraded_tables
        with engine.connect() as conn:
            menu_after = conn.execute(
                text("SELECT 1 FROM RECON_MENU WHERE CODE = 'integrations'")
            ).scalar_one_or_none()
            assert menu_after is None
    finally:
        engine.dispose()


def test_integration_check_constraints_and_zero_drift(tmp_path: Path) -> None:
    db_file = tmp_path / "int_constraints.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        metadata.create_all(engine)
        assert check_live_drift(engine) == {"status": "SYNCED", "drifts": []}

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO RECON_DATASET "
                    "(CODE, NAME, TABLE_NAME, DEFAULT_WRITE_MODE, ROW_COUNT_CACHED, IS_ACTIVE, "
                    "CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                    "VALUES ('ERP_INV', 'Hóa đơn ERP', 'RECON_DS_ERP_INV', 'UPSERT', 0, 'Y', "
                    "'admin', :now, 'admin', :now, 1)"
                ),
                {"now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO RECON_API_CONNECTOR "
                    "(CODE, NAME, BASE_URL, AUTH_TYPE, TIMEOUT_SEC, VERIFY_SSL, ALLOW_PRIVATE_NET, "
                    "IS_ACTIVE, CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                    "VALUES ('ERP_API', 'ERP REST API', 'https://erp.example.com/api', 'BEARER', 30, 'Y', 'N', "
                    "'Y', 'admin', :now, 'admin', :now, 1)"
                ),
                {"now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO RECON_INTEGRATION_FLOW "
                    "(CODE, NAME, SOURCE_TYPE, API_CONNECTOR_ID, TARGET_DATASET_ID, WRITE_MODE, "
                    "DEDUP_POLICY, RANGE_MODE, SCHEDULE_ENABLED, POST_ACTION_TYPE, IS_ACTIVE, "
                    "CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                    "VALUES ('FLOW_ERP_HOURLY', 'Đồng bộ ERP theo giờ', 'REST_API', 1, 1, 'UPSERT', "
                    "'LAST_WINS', 'PAYLOAD_MIN_MAX', 'Y', 'TRIGGER_TEMPLATE_RUN', 'Y', "
                    "'admin', :now, 'admin', :now, 1)"
                ),
                {"now": now},
            )

        # Sai AUTH_TYPE -> IntegrityError
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO RECON_API_CONNECTOR "
                        "(CODE, NAME, BASE_URL, AUTH_TYPE, TIMEOUT_SEC, VERIFY_SSL, ALLOW_PRIVATE_NET, "
                        "IS_ACTIVE, CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                        "VALUES ('BAD_AUTH', 'Sai auth', 'https://example.com', 'KERBEROS_BAD', 30, 'Y', 'N', "
                        "'Y', 'admin', :now, 'admin', :now, 1)"
                    ),
                    {"now": now},
                )

        # Sai SOURCE_TYPE / WRITE_MODE / DEDUP_POLICY / POST_ACTION_TYPE trên RECON_INTEGRATION_FLOW
        for idx, (src_type, wmode, dedup, pact) in enumerate(
            [
                ("FTP_BAD", "APPEND", "LAST_WINS", "NONE"),
                ("REST_API", "MERGE_BAD", "LAST_WINS", "NONE"),
                ("REST_API", "UPSERT", "FIRST_WINS_BAD", "NONE"),
                ("REST_API", "APPEND", "LAST_WINS", "SEND_SMS_BAD"),
            ],
            start=1,
        ):
            with pytest.raises(IntegrityError):
                with engine.begin() as conn:
                    conn.execute(
                        text(
                            "INSERT INTO RECON_INTEGRATION_FLOW "
                            "(CODE, NAME, SOURCE_TYPE, API_CONNECTOR_ID, TARGET_DATASET_ID, WRITE_MODE, "
                            "DEDUP_POLICY, RANGE_MODE, SCHEDULE_ENABLED, POST_ACTION_TYPE, IS_ACTIVE, "
                            "CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                            "VALUES (:code, 'Bad Flow', :src, 1, 1, :wmode, "
                            ":dedup, 'PAYLOAD_MIN_MAX', 'N', :pact, 'Y', "
                            "'admin', :now, 'admin', :now, 1)"
                        ),
                        {
                            "code": f"BAD_FLOW_{idx}",
                            "src": src_type,
                            "wmode": wmode,
                            "dedup": dedup,
                            "pact": pact,
                            "now": now,
                        },
                    )
    finally:
        engine.dispose()


def test_integrations_menu_and_role_seed() -> None:
    from app.ui.menus import MENU_BY_CODE, ROLE_MENUS_SEED

    assert "integrations" in MENU_BY_CODE
    m = MENU_BY_CODE["integrations"]
    assert m.label == "Luồng tích hợp"
    assert m.path == "/integrations"
    assert m.group == "CAU_HINH"
    assert m.order == 37
    assert m.icon == "lucide:workflow"
    assert "integrations" in ROLE_MENUS_SEED["TEMPLATE_OWNER"]
    assert "integrations" not in ROLE_MENUS_SEED["OPERATOR"]
    assert "integrations" not in ROLE_MENUS_SEED["VIEWER"]
