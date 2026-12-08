"""Tests cho schema Outbound Webhook (RECON_WEBHOOK_SUBSCRIPTION, RECON_WEBHOOK_OUTBOX) & migration 0029 (Bước 1 task 123)."""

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


def test_webhook_outbound_tables_in_metadata() -> None:
    expected = {"RECON_WEBHOOK_SUBSCRIPTION", "RECON_WEBHOOK_OUTBOX"}
    assert expected <= set(metadata.tables.keys())
    assert "EXT_ATTRS" in metadata.tables["RECON_WEBHOOK_SUBSCRIPTION"].c


def test_alembic_0029_upgrade_and_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "mig0029.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-1234567890")
    from app.core.config import get_settings

    get_settings.cache_clear()
    cfg = _alembic_cfg(db_url)
    command.upgrade(cfg, "0028_inbound_webhooks")

    engine = create_engine(db_url)
    try:
        before_tables = set(inspect(engine).get_table_names())
        assert "RECON_WEBHOOK_SUBSCRIPTION" not in before_tables
        assert "RECON_WEBHOOK_OUTBOX" not in before_tables

        command.upgrade(cfg, "0029_outbound_webhooks")
        after_tables = set(inspect(engine).get_table_names())
        assert {"RECON_WEBHOOK_SUBSCRIPTION", "RECON_WEBHOOK_OUTBOX"} <= after_tables

        command.downgrade(cfg, "0028_inbound_webhooks")
        downgraded_tables = set(inspect(engine).get_table_names())
        assert "RECON_WEBHOOK_SUBSCRIPTION" not in downgraded_tables
        assert "RECON_WEBHOOK_OUTBOX" not in downgraded_tables
    finally:
        engine.dispose()


def test_webhook_outbound_check_constraints(tmp_path: Path) -> None:
    db_file = tmp_path / "wh_out_constraints.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        metadata.create_all(engine)
        assert check_live_drift(engine) == {"status": "SYNCED", "drifts": []}

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO RECON_WEBHOOK_SUBSCRIPTION "
                    "(CODE, NAME, TARGET_URL, SECRET_ENC, EVENTS_JSON, TIMEOUT_SEC, MAX_RETRIES, "
                    "ALLOW_PRIVATE_NET, IS_ACTIVE, CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                    "VALUES ('SUB_ERP_ALERT', 'Cảnh báo ERP', 'https://erp.example.com/hook', 'enc_secret', "
                    '\'["RECON_RUN_COMPLETED", "INGEST_COMPLETED"]\', 10, 5, '
                    "'N', 'Y', 'admin', :now, 'admin', :now, 1)"
                ),
                {"now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO RECON_WEBHOOK_OUTBOX "
                    "(SUBSCRIPTION_ID, EVENT_TYPE, EVENT_KEY, PAYLOAD_JSON, STATUS, ATTEMPT_COUNT, CREATED_AT) "
                    "VALUES (1, 'RECON_RUN_COMPLETED', 'run:101', '{\"run_id\": 101}', 'PENDING', 0, :now)"
                ),
                {"now": now},
            )

        # Sai STATUS trên RECON_WEBHOOK_OUTBOX -> IntegrityError
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO RECON_WEBHOOK_OUTBOX "
                        "(SUBSCRIPTION_ID, EVENT_TYPE, EVENT_KEY, PAYLOAD_JSON, STATUS, ATTEMPT_COUNT, CREATED_AT) "
                        "VALUES (1, 'RECON_RUN_COMPLETED', 'run:102', '{}', 'UNKNOWN_STATUS', 0, :now)"
                    ),
                    {"now": now},
                )

        # Sai DEST_AUTH_TYPE trên RECON_WEBHOOK_SUBSCRIPTION -> IntegrityError
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO RECON_WEBHOOK_SUBSCRIPTION "
                        "(CODE, NAME, TARGET_URL, SECRET_ENC, DEST_AUTH_TYPE, EVENTS_JSON, TIMEOUT_SEC, MAX_RETRIES, "
                        "ALLOW_PRIVATE_NET, IS_ACTIVE, CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                        "VALUES ('SUB_BAD_AUTH', 'Bad Auth', 'https://erp.example.com/hook', 'enc', 'INVALID_AUTH', "
                        "'[\"RECON_RUN_COMPLETED\"]', 10, 5, 'N', 'Y', 'admin', :now, 'admin', :now, 1)"
                    ),
                    {"now": now},
                )
    finally:
        engine.dispose()


def test_alembic_0032_upgrade_and_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "mig0032.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-1234567890")
    from app.core.config import get_settings

    get_settings.cache_clear()
    cfg = _alembic_cfg(db_url)
    command.upgrade(cfg, "0031_flow_execution_trace")

    engine = create_engine(db_url)
    try:
        before_cols = {c["name"].upper() for c in inspect(engine).get_columns("RECON_WEBHOOK_SUBSCRIPTION")}
        assert "DEST_AUTH_TYPE" not in before_cols

        command.upgrade(cfg, "0032_outbound_webhook_dest_auth")
        insp_after = inspect(engine)
        after_cols = {c["name"].upper() for c in insp_after.get_columns("RECON_WEBHOOK_SUBSCRIPTION")}
        assert {"DEST_AUTH_TYPE", "API_CONNECTOR_ID", "DEST_AUTH_CONFIG_ENC", "CUSTOM_HEADERS_ENC"} <= after_cols
        fks_after = {fk.get("name") for fk in insp_after.get_foreign_keys("RECON_WEBHOOK_SUBSCRIPTION")}
        cks_after = {ck.get("name") for ck in insp_after.get_check_constraints("RECON_WEBHOOK_SUBSCRIPTION")}
        assert any("fk_recon_wh_sub_conn" in (fk or "") for fk in fks_after)
        assert any("ck_recon_wh_sub_dest_auth" in (ck or "") for ck in cks_after)

        command.downgrade(cfg, "0031_flow_execution_trace")
        insp_down = inspect(engine)
        down_cols = {c["name"].upper() for c in insp_down.get_columns("RECON_WEBHOOK_SUBSCRIPTION")}
        down_cks = {ck.get("name") for ck in insp_down.get_check_constraints("RECON_WEBHOOK_SUBSCRIPTION")}
        assert "DEST_AUTH_TYPE" not in down_cols
        assert "DEST_AUTH_CONFIG_ENC" not in down_cols
        assert not any("ck_recon_wh_sub_dest_auth" in (ck or "") for ck in down_cks)
    finally:
        engine.dispose()


def test_alembic_0033_payload_template_upgrade_and_downgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "mig0033.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-1234567890")
    from app.core.config import get_settings

    get_settings.cache_clear()
    cfg = _alembic_cfg(db_url)
    command.upgrade(cfg, "0032_outbound_webhook_dest_auth")

    engine = create_engine(db_url)
    try:
        before_cols = {c["name"].upper() for c in inspect(engine).get_columns("RECON_WEBHOOK_SUBSCRIPTION")}
        assert "PAYLOAD_MODE" not in before_cols
        assert "PAYLOAD_TEMPLATE" not in before_cols

        command.upgrade(cfg, "0033_outbound_webhook_payload_template")
        insp_after = inspect(engine)
        after_cols = {c["name"].upper() for c in insp_after.get_columns("RECON_WEBHOOK_SUBSCRIPTION")}
        cks_after = {ck.get("name") for ck in insp_after.get_check_constraints("RECON_WEBHOOK_SUBSCRIPTION")}
        assert {"PAYLOAD_MODE", "PAYLOAD_TEMPLATE"} <= after_cols
        assert any("ck_recon_wh_sub_payload_mode" in (ck or "") for ck in cks_after)
        sub_drifts = [d for d in check_live_drift(engine)["drifts"] if d.get("table") == "RECON_WEBHOOK_SUBSCRIPTION"]
        assert sub_drifts == []

        command.downgrade(cfg, "0032_outbound_webhook_dest_auth")
        insp_down = inspect(engine)
        down_cols = {c["name"].upper() for c in insp_down.get_columns("RECON_WEBHOOK_SUBSCRIPTION")}
        down_cks = {ck.get("name") for ck in insp_down.get_check_constraints("RECON_WEBHOOK_SUBSCRIPTION")}
        assert "PAYLOAD_MODE" not in down_cols
        assert "PAYLOAD_TEMPLATE" not in down_cols
        assert not any("ck_recon_wh_sub_payload_mode" in (ck or "") for ck in down_cks)
    finally:
        engine.dispose()
