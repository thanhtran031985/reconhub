"""Unit tests Bước 1 — Schema DB RECON_KB_*, Migration 0039, DTOs, ErrorCodes và Menu."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect
from sqlalchemy.dialects import oracle, sqlite
from sqlalchemy.schema import CreateTable

from app.db.metadata import recon_kb_item, recon_kb_item_revision, recon_kb_project
from app.schemas.ai_playbook import (
    KB_AI_TARGETS,
    KB_CATEGORIES,
    KB_CATEGORY_LABELS,
    KB_EXPORT_MODE_LABELS,
    KB_EXPORT_MODES,
    KB_SCOPE_TIER_LABELS,
    KB_SCOPE_TIERS,
    KbBundleExportOptionsDTO,
    KbBundlePayloadDTO,
    KbItemCreateDTO,
    KbItemUpdateDTO,
    KbPitfallDTO,
    KbProjectCreateDTO,
    KbPromoteTierDTO,
    KbPromptCompileRequestDTO,
    StackProfileDTO,
)
from app.schemas.errors import ErrorCode
from app.services.schema_drift import check_live_drift
from app.ui.menus import MENU_BY_CODE, ROLE_MENUS_SEED


def test_kb_tables_compile_sqlite_and_oracle() -> None:
    tables = [recon_kb_project, recon_kb_item, recon_kb_item_revision]
    for tbl in tables:
        assert len(tbl.name) <= 30, f"Tên bảng quá 30 ký tự Oracle: {tbl.name}"
        for col in tbl.columns:
            assert len(col.name) <= 30, f"Tên cột quá 30 ký tự Oracle: {tbl.name}.{col.name}"
        ddl_sqlite = str(CreateTable(tbl).compile(dialect=sqlite.dialect()))
        ddl_oracle = str(CreateTable(tbl).compile(dialect=oracle.dialect()))
        assert tbl.name in ddl_sqlite
        assert tbl.name in ddl_oracle

    proj_cols = {c.name for c in recon_kb_project.columns}
    assert proj_cols == {
        "ID",
        "CODE",
        "NAME",
        "TECH_STACK_SUMMARY",
        "DESCRIPTION",
        "IS_SYSTEM",
        "CREATED_BY",
        "CREATED_AT",
        "UPDATED_AT",
    }

    item_cols = {c.name for c in recon_kb_item.columns}
    assert item_cols == {
        "ID",
        "CODE",
        "PROJECT_CODE",
        "TITLE",
        "CATEGORY",
        "SCOPE_TIER",
        "STACK_PACK_CODE",
        "ARCHETYPE_CODE",
        "SUMMARY",
        "CONTENT_MD",
        "PROMPT_CORE_MD",
        "BUSINESS_PITFALLS_JSON",
        "TECH_PITFALLS_JSON",
        "META_JSON",
        "SOURCE_REF",
        "ITEM_VERSION",
        "IS_ACTIVE",
        "CREATED_BY",
        "CREATED_AT",
        "UPDATED_BY",
        "UPDATED_AT",
        "ROW_VERSION",
    }

    rev_cols = {c.name for c in recon_kb_item_revision.columns}
    assert rev_cols == {
        "ID",
        "ITEM_ID",
        "ITEM_VERSION",
        "SNAPSHOT_JSON",
        "CHANGE_NOTE",
        "CREATED_BY",
        "CREATED_AT",
    }


def test_kb_error_codes_and_menu_present() -> None:
    required = [
        "KB_ITEM_NOT_FOUND",
        "KB_ITEM_CODE_EXISTS",
        "KB_PROJECT_NOT_FOUND",
        "KB_BUNDLE_INVALID",
        "KB_REVISION_NOT_FOUND",
    ]
    for name in required:
        assert hasattr(ErrorCode, name), f"Thiếu ErrorCode.{name}"

    assert "ai_playbook" in MENU_BY_CODE
    menu = MENU_BY_CODE["ai_playbook"]
    assert menu.group == "CAU_HINH"
    assert menu.path == "/ai-playbook"
    assert menu.label == "Kho tri thức AI & Màn hình"
    assert menu.icon == "lucide:book-open-check"
    assert "ai_playbook" in ROLE_MENUS_SEED["TEMPLATE_OWNER"]
    assert "ai_playbook" not in ROLE_MENUS_SEED["OPERATOR"]
    assert "ai_playbook" not in ROLE_MENUS_SEED["VIEWER"]


def test_kb_constants_and_labels() -> None:
    assert len(KB_CATEGORIES) == 9
    assert set(KB_CATEGORY_LABELS.keys()) == set(KB_CATEGORIES)
    assert KB_SCOPE_TIERS == ("UNIVERSAL", "STACK_PACK", "PROJECT_LOCAL")
    assert KB_SCOPE_TIER_LABELS == {
        "UNIVERSAL": "Chung mọi dự án",
        "STACK_PACK": "Theo Stack",
        "PROJECT_LOCAL": "Riêng dự án",
    }
    assert KB_AI_TARGETS == ("antigravity", "claude", "cursor", "copilot", "windsurf")
    assert KB_EXPORT_MODES == ("NEW_PROJECT", "SYSTEM_BLUEPRINT")
    assert set(KB_EXPORT_MODE_LABELS.keys()) == set(KB_EXPORT_MODES)
    for label in (
        list(KB_CATEGORY_LABELS.values())
        + list(KB_SCOPE_TIER_LABELS.values())
        + list(KB_EXPORT_MODE_LABELS.values())
    ):
        assert label.strip()
        assert "!" not in label


def test_kb_dtos_validation() -> None:
    proj = KbProjectCreateDTO(
        code="wms_v2",
        name="  Kho vận WMS v2  ",
        tech_stack_summary="Next.js + FastAPI",
        description="  Dự án kho vận  ",
    )
    assert proj.code == "WMS_V2"
    assert proj.name == "Kho vận WMS v2"
    assert proj.description == "Dự án kho vận"

    with pytest.raises(ValidationError):
        KbProjectCreateDTO(code="x", name="Ngắn quá")
    with pytest.raises(ValidationError):
        KbProjectCreateDTO(code="BAD CODE!", name="Tên")

    pitfall = KbPitfallDTO(title="Trùng khóa", severity="medium", detail="Kiểm tra unique trước khi insert")
    assert pitfall.severity == "MEDIUM"
    with pytest.raises(ValidationError):
        KbPitfallDTO(title="Lỗi", severity="CRITICAL", detail="Sai mức")  # type: ignore[arg-type]

    item = KbItemCreateDTO(
        code="scr_dashboard",
        project_code="reconhub",
        title="Hồ sơ màn hình Dashboard",
        category="SCREEN_BLUEPRINT",
        scope_tier="PROJECT_LOCAL",
        archetype_code="dashboard_kpi",
        content_md="# Dashboard",
        business_pitfalls=[{"title": "Lệch ngày VN", "detail": "Luôn dùng giờ Việt Nam"}],
        tech_pitfalls=[{"title": "N+1 Query", "severity": "HIGH", "detail": "Gom batch truy vấn"}],
        meta={"route": "/"},
    )
    assert item.code == "SCR_DASHBOARD"
    assert item.project_code == "RECONHUB"
    assert item.archetype_code == "DASHBOARD_KPI"
    assert item.business_pitfalls[0]["severity"] == "HIGH"

    # STACK_PACK bắt buộc có stack_pack_code
    with pytest.raises(ValidationError):
        KbItemCreateDTO(
            code="STACK_TEST",
            title="Thiếu stack pack",
            category="AGENT_RULE",
            scope_tier="STACK_PACK",
            content_md="Nội dung",
        )

    upd = KbItemUpdateDTO(title="  Cập nhật tiêu đề  ", row_version=2)
    assert upd.title == "Cập nhật tiêu đề"
    assert upd.row_version == 2
    with pytest.raises(ValidationError):
        KbItemUpdateDTO(scope_tier="STACK_PACK")

    promo = KbPromoteTierDTO(target_tier="STACK_PACK", stack_pack_code="python-dash-mantine", row_version=1)
    assert promo.target_tier == "STACK_PACK"
    with pytest.raises(ValidationError):
        KbPromoteTierDTO(target_tier="STACK_PACK")

    compile_req = KbPromptCompileRequestDTO(item_id=10, target_stack="nextjs-ts-tailwind", variables={"project_name": "WMS"})
    assert compile_req.include_business_pitfalls is True
    assert compile_req.include_tech_pitfalls is True

    export_opt = KbBundleExportOptionsDTO(
        project_name="Hệ thống WMS",
        project_code="wms_v2",
        include_tiers=["universal", "STACK_PACK", "UNIVERSAL"],
        stack_packs=["python-dash-mantine", "python-dash-mantine"],
        ai_targets=["ANTIGRAVITY", "claude"],
    )
    assert export_opt.export_mode == "NEW_PROJECT"
    assert export_opt.project_code == "WMS_V2"
    assert export_opt.include_tiers == ["UNIVERSAL", "STACK_PACK"]
    assert export_opt.stack_packs == ["python-dash-mantine"]
    assert export_opt.ai_targets == ["antigravity", "claude"]

    bp_opt = KbBundleExportOptionsDTO(
        export_mode="system_blueprint",  # type: ignore[arg-type]
        project_name="ReconHub Next",
        project_code="reconhub_next",
    )
    assert bp_opt.export_mode == "SYSTEM_BLUEPRINT"

    with pytest.raises(ValidationError):
        KbBundleExportOptionsDTO(
            export_mode="UNKNOWN_MODE",  # type: ignore[arg-type]
            project_name="WMS",
            project_code="WMS_V2",
        )
    with pytest.raises(ValidationError):
        KbBundleExportOptionsDTO(project_name="WMS", project_code="WMS_V2", include_tiers=["INVALID"])
    with pytest.raises(ValidationError):
        KbBundleExportOptionsDTO(project_name="WMS", project_code="WMS_V2", ai_targets=["unknown_ai"])

    bundle = KbBundlePayloadDTO(source_project="reconhub", projects=[], items=[])
    assert bundle.source_project == "RECONHUB"
    assert bundle.schema_version == "1.0"

    stack_profile = StackProfileDTO(code="python-dash-mantine", label="Python Dash + Mantine")
    assert stack_profile.code == "python-dash-mantine"

    assert export_opt.include_task_artifacts is True
    assert export_opt.include_screenshots is True
    opts_no_extra = KbBundleExportOptionsDTO(
        project_name="Demo",
        project_code="DEMO_APP",
        include_task_artifacts=False,
        include_screenshots=False,
    )
    assert opts_no_extra.include_task_artifacts is False
    assert opts_no_extra.include_screenshots is False


def test_alembic_0039_upgrade_downgrade_upgrade_and_zero_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "kb_0039_mig.db"
    url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", url)

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)

    checked_tables = {"RECON_KB_PROJECT", "RECON_KB_ITEM", "RECON_KB_ITEM_REVISION"}

    # 1. Upgrade lên head (0039)
    command.upgrade(cfg, "head")
    eng = create_engine(url)
    try:
        insp = inspect(eng)
        assert checked_tables.issubset(set(insp.get_table_names()))

        item_idxs = {ix["name"] for ix in insp.get_indexes("RECON_KB_ITEM")}
        assert {"ix_kb_item_cat_tier", "ix_kb_item_proj_active"}.issubset(item_idxs)

        rev_idxs = {ix["name"] for ix in insp.get_indexes("RECON_KB_ITEM_REVISION")}
        assert "ix_kb_rev_item_ver" in rev_idxs

        drift = check_live_drift(eng)
        relevant_drifts = [d for d in drift["drifts"] if d["table"] in checked_tables]
        assert relevant_drifts == [], f"Drift sau migration 0039: {relevant_drifts}"

        # 2. Downgrade về 0038 phải gỡ sạch 3 bảng mới
        command.downgrade(cfg, "0038_approval_sla_delegation")
        insp_down = inspect(eng)
        tables_down = set(insp_down.get_table_names())
        for tbl_name in checked_tables:
            assert tbl_name not in tables_down

        # 3. Upgrade lại lên head (DB-002: full upgrade -> downgrade -> upgrade)
        command.upgrade(cfg, "head")
        drift_reup = check_live_drift(eng)
        relevant_drifts_reup = [d for d in drift_reup["drifts"] if d["table"] in checked_tables]
        assert relevant_drifts_reup == [], f"Drift sau re-upgrade 0039: {relevant_drifts_reup}"
    finally:
        eng.dispose()
