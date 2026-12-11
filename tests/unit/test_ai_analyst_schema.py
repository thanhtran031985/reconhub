"""Unit tests Bước 1 — Schema DB RECON_AI_ANALYST_*, Migration 0041, DTOs và Menu."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect
from sqlalchemy.dialects import oracle, sqlite
from sqlalchemy.schema import CreateTable

from app.db.metadata import recon_ai_analyst_model_cfg, recon_ai_analyst_msg, recon_ai_analyst_session
from app.schemas.ai_analyst import (
    VALID_ANALYST_CHART_TYPES,
    VALID_ANALYST_MSG_ROLES,
    VALID_ANALYST_MSG_STATUSES,
    AiAnalystAskDTO,
    AiAnalystChartSpecDTO,
    AiAnalystQueryPlanDTO,
    AiAnalystRetestDTO,
    AiAnalystSessionCreateDTO,
)
from app.services.schema_drift import check_live_drift
from app.ui.menus import MENU_BY_CODE, ROLE_MENUS_SEED


def test_ai_analyst_tables_compile_sqlite_and_oracle() -> None:
    for tbl in (recon_ai_analyst_session, recon_ai_analyst_msg, recon_ai_analyst_model_cfg):
        ddl_sqlite = str(CreateTable(tbl).compile(dialect=sqlite.dialect()))
        ddl_oracle = str(CreateTable(tbl).compile(dialect=oracle.dialect()))
        assert tbl.name in ddl_sqlite
        assert tbl.name in ddl_oracle

    cfg_cols = {c.name for c in recon_ai_analyst_model_cfg.columns}
    assert {"MODEL_ID", "ALLOWED_FIELD_CODES_JSON", "UPDATED_BY", "UPDATED_AT"}.issubset(cfg_cols)

    sess_cols = {c.name for c in recon_ai_analyst_session.columns}
    assert {
        "ID",
        "TITLE",
        "MODEL_ID",
        "MODEL_VERSION_ID",
        "OLLAMA_MODEL",
        "CREATED_BY",
        "CREATED_AT",
        "UPDATED_AT",
    }.issubset(sess_cols)

    msg_cols = {c.name for c in recon_ai_analyst_msg.columns}
    assert {
        "ID",
        "SESSION_ID",
        "ROLE",
        "CONTENT",
        "INTENT_JSON",
        "CHART_SPEC_JSON",
        "COMPILED_SQL",
        "BINDS_JSON",
        "TRACE_JSON",
        "ROW_COUNT",
        "DURATION_MS",
        "STATUS",
        "ERROR_CODE",
        "ERROR_MESSAGE",
        "CREATED_BY",
        "CREATED_AT",
    }.issubset(msg_cols)


def test_ai_analyst_migration_roundtrip_and_zero_drift(tmp_path: Path) -> None:
    db_path = tmp_path / "ai_analyst_mig.db"
    db_url = f"sqlite:///{db_path.as_posix()}"

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "head")
    eng = create_engine(db_url)
    insp = inspect(eng)
    assert "RECON_AI_ANALYST_SESSION" in insp.get_table_names()
    assert "RECON_AI_ANALYST_MSG" in insp.get_table_names()
    assert "RECON_AI_ANALYST_MODEL_CFG" in insp.get_table_names()

    drift = check_live_drift(eng)
    ai_drifts = [
        d
        for d in drift["drifts"]
        if d.get("table") in ("RECON_AI_ANALYST_SESSION", "RECON_AI_ANALYST_MSG", "RECON_AI_ANALYST_MODEL_CFG")
    ]
    assert ai_drifts == [], f"Schema drift found on AI Analyst tables: {ai_drifts}"

    command.downgrade(cfg, "0040_approval_notif_log")
    eng.dispose()
    eng2 = create_engine(db_url)
    insp2 = inspect(eng2)
    assert "RECON_AI_ANALYST_SESSION" not in insp2.get_table_names()
    assert "RECON_AI_ANALYST_MSG" not in insp2.get_table_names()
    assert "RECON_AI_ANALYST_MODEL_CFG" not in insp2.get_table_names()
    eng2.dispose()

    command.upgrade(cfg, "head")
    eng3 = create_engine(db_url)
    insp3 = inspect(eng3)
    assert "RECON_AI_ANALYST_SESSION" in insp3.get_table_names()
    assert "RECON_AI_ANALYST_MSG" in insp3.get_table_names()
    assert "RECON_AI_ANALYST_MODEL_CFG" in insp3.get_table_names()
    eng3.dispose()


def test_ai_analyst_dtos_validation() -> None:
    assert "bar" in VALID_ANALYST_CHART_TYPES
    assert "line" in VALID_ANALYST_CHART_TYPES
    assert "pie" in VALID_ANALYST_CHART_TYPES
    assert "kpi" in VALID_ANALYST_CHART_TYPES
    assert "table" in VALID_ANALYST_CHART_TYPES
    assert {"USER", "ASSISTANT"} == set(VALID_ANALYST_MSG_ROLES)
    assert {"OK", "ERROR", "RUNNING"}.issubset(set(VALID_ANALYST_MSG_STATUSES))

    sess = AiAnalystSessionCreateDTO(
        title="Phân tích doanh thu Q4",
        model_id=1,
        model_version_id=2,
        ollama_model="qwen2.5:7b",
    )
    assert sess.title == "Phân tích doanh thu Q4"

    ask = AiAnalystAskDTO(
        session_id=1,
        question="Tổng doanh thu theo chi nhánh tháng này là bao nhiêu?",
        ollama_model="qwen2.5:7b",
    )
    assert ask.session_id == 1

    with pytest.raises(ValidationError):
        AiAnalystAskDTO(session_id=1, question="   ", ollama_model="qwen2.5:7b")

    spec = AiAnalystChartSpecDTO(
        chart_type="bar",
        title="Doanh thu theo chi nhánh",
        x_field="BRANCH_NAME",
        y_fields=["TOTAL_AMOUNT"],
    )
    assert spec.chart_type == "bar"

    with pytest.raises(ValidationError):
        AiAnalystChartSpecDTO(chart_type="radar", title="Invalid")  # type: ignore[arg-type]

    plan = AiAnalystQueryPlanDTO(
        intent={"model_version_id": 2, "dimensions": [{"field_id": 1}], "measures": [{"measure_id": 1}]},
        chart_spec=spec,
        summary="Tóm tắt doanh thu",
        attempts=1,
    )
    assert plan.attempts == 1

    retest = AiAnalystRetestDTO(msg_id=10, chart_type="line", limit=200)
    assert retest.limit == 200


def test_ai_analyst_menu_registered() -> None:
    assert "ai_analyst" in MENU_BY_CODE
    menu = MENU_BY_CODE["ai_analyst"]
    assert menu.path == "/ai-analyst"
    assert menu.group == "DOI_SOAT"
    for role_code in ("TEMPLATE_OWNER", "OPERATOR", "VIEWER"):
        assert "ai_analyst" in ROLE_MENUS_SEED[role_code]
