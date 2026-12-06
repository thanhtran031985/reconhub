"""Tests cho schema Inbound Webhook (RECON_WEBHOOK_ENDPOINT, RECON_WEBHOOK_INBOX) & migration 0028 (Bước 1 task 122)."""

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


def test_webhook_inbound_tables_in_metadata() -> None:
    expected = {"RECON_WEBHOOK_ENDPOINT", "RECON_WEBHOOK_INBOX"}
    assert expected <= set(metadata.tables.keys())
    assert "EXT_ATTRS" in metadata.tables["RECON_WEBHOOK_ENDPOINT"].c


def test_alembic_0028_upgrade_and_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "mig0028.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-1234567890")
    from app.core.config import get_settings

    get_settings.cache_clear()
    cfg = _alembic_cfg(db_url)
    command.upgrade(cfg, "0027_integration_flows")

    engine = create_engine(db_url)
    try:
        before_tables = set(inspect(engine).get_table_names())
        assert "RECON_WEBHOOK_ENDPOINT" not in before_tables
        assert "RECON_WEBHOOK_INBOX" not in before_tables

        command.upgrade(cfg, "0028_inbound_webhooks")
        after_tables = set(inspect(engine).get_table_names())
        assert {"RECON_WEBHOOK_ENDPOINT", "RECON_WEBHOOK_INBOX"} <= after_tables

        command.downgrade(cfg, "0027_integration_flows")
        downgraded_tables = set(inspect(engine).get_table_names())
        assert "RECON_WEBHOOK_ENDPOINT" not in downgraded_tables
        assert "RECON_WEBHOOK_INBOX" not in downgraded_tables
    finally:
        engine.dispose()


def test_webhook_inbound_unique_and_check_constraints(tmp_path: Path) -> None:
    db_file = tmp_path / "wh_in_constraints.db"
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
                    "VALUES ('PGW_TXN', 'Giao dịch cổng thanh toán', 'RECON_DS_PGW_TXN', 'APPEND', 0, 'Y', "
                    "'admin', :now, 'admin', :now, 1)"
                ),
                {"now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO RECON_INTEGRATION_FLOW "
                    "(CODE, NAME, SOURCE_TYPE, TARGET_DATASET_ID, WRITE_MODE, DEDUP_POLICY, "
                    "RANGE_MODE, SCHEDULE_ENABLED, POST_ACTION_TYPE, IS_ACTIVE, "
                    "CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                    "VALUES ('FLOW_PGW_WH', 'Luồng Webhook PGW', 'WEBHOOK', 1, 'APPEND', 'LAST_WINS', "
                    "'PAYLOAD_MIN_MAX', 'N', 'NONE', 'Y', 'admin', :now, 'admin', :now, 1)"
                ),
                {"now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO RECON_WEBHOOK_ENDPOINT "
                    "(CODE, NAME, FLOW_ID, AUTH_MODE, SECRET_ENC, SIGNATURE_HEADER, TIMESTAMP_HEADER, "
                    "MAX_PAYLOAD_BYTES, IS_ACTIVE, CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                    "VALUES ('PGW_EVENTS', 'Webhook PGW', 1, 'HMAC_SHA256', 'enc_secret', "
                    "'X-Webhook-Signature', 'X-Webhook-Timestamp', 5242880, 'Y', "
                    "'admin', :now, 'admin', :now, 1)"
                ),
                {"now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO RECON_WEBHOOK_INBOX "
                    "(ENDPOINT_ID, EVENT_UID, PAYLOAD_TEXT, SOURCE_IP, STATUS, RECEIVED_AT, RETRY_COUNT) "
                    "VALUES (1, 'idem-001', '{\"id\": 1}', '10.0.0.5', 'PENDING', :now, 0)"
                ),
                {"now": now},
            )

        # Trùng (ENDPOINT_ID, EVENT_UID) -> IntegrityError
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO RECON_WEBHOOK_INBOX "
                        "(ENDPOINT_ID, EVENT_UID, PAYLOAD_TEXT, SOURCE_IP, STATUS, RECEIVED_AT, RETRY_COUNT) "
                        "VALUES (1, 'idem-001', '{\"id\": 1}', '10.0.0.5', 'PENDING', :now, 0)"
                    ),
                    {"now": now},
                )

        # Sai AUTH_MODE trên RECON_WEBHOOK_ENDPOINT -> IntegrityError
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO RECON_WEBHOOK_ENDPOINT "
                        "(CODE, NAME, FLOW_ID, AUTH_MODE, SECRET_ENC, SIGNATURE_HEADER, TIMESTAMP_HEADER, "
                        "MAX_PAYLOAD_BYTES, IS_ACTIVE, CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                        "VALUES ('BAD_WH', 'Bad Auth', 1, 'PLAIN_NONE_BAD', 'enc', "
                        "'X-Webhook-Signature', 'X-Webhook-Timestamp', 5242880, 'Y', "
                        "'admin', :now, 'admin', :now, 1)"
                    ),
                    {"now": now},
                )

        # Sai STATUS trên RECON_WEBHOOK_INBOX -> IntegrityError
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO RECON_WEBHOOK_INBOX "
                        "(ENDPOINT_ID, EVENT_UID, PAYLOAD_TEXT, SOURCE_IP, STATUS, RECEIVED_AT, RETRY_COUNT) "
                        "VALUES (1, 'idem-002', '{}', '10.0.0.5', 'INVALID_STATUS', :now, 0)"
                    ),
                    {"now": now},
                )
    finally:
        engine.dispose()
