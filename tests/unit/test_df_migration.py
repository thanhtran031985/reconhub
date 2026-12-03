"""Unit test cho migration Dynamic Form Designer (Task 115 Bước 1)."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from app.db.metadata import metadata


def test_dynamic_form_tables_in_metadata() -> None:
    """Ba bảng RECON_DF_* phải được khai báo trong SQLAlchemy metadata."""
    assert "RECON_DF_ENTITY" in metadata.tables
    assert "RECON_DF_FIELD" in metadata.tables
    assert "RECON_DF_LAYOUT" in metadata.tables


def test_dynamic_form_migration_upgrade_idempotent(tmp_path: Path, monkeypatch) -> None:
    """Migration 0023_dynamic_form chạy upgrade thành công trên SQLite mới."""
    db_file = tmp_path / "df_mig.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    # Chạy lại lần 2 không lỗi (idempotent)
    command.upgrade(cfg, "head")

    engine = create_engine(db_url)
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    assert {"RECON_DF_ENTITY", "RECON_DF_FIELD", "RECON_DF_LAYOUT"}.issubset(tables)

    entity_cols = {c["name"] for c in insp.get_columns("RECON_DF_ENTITY")}
    assert {"ENTITY_CODE", "ENTITY_NAME", "TABLE_NAME", "PK_COLUMN", "EXT_COLUMN", "MENU_CODE", "IS_ACTIVE"}.issubset(
        entity_cols
    )

    field_cols = {c["name"] for c in insp.get_columns("RECON_DF_FIELD")}
    assert {
        "ENTITY_CODE",
        "FIELD_CODE",
        "LABEL",
        "DATA_TYPE",
        "STORAGE",
        "COLUMN_NAME",
        "VISIBLE_WHEN",
        "READONLY_WHEN",
        "STATUS",
    }.issubset(field_cols)

    layout_cols = {c["name"] for c in insp.get_columns("RECON_DF_LAYOUT")}
    assert {"ENTITY_CODE", "VERSION", "STATUS", "LAYOUT_JSON", "FIELDS_JSON"}.issubset(layout_cols)
    engine.dispose()
