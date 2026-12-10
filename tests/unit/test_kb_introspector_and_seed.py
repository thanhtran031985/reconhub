"""Unit tests cho Pure Engine AST Introspector và Seed Catalog (Task 999 — Bước 2)."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import pytest

from app.engine.kb_introspector import (
    AUTH_UTILITY_MODULES,
    detect_screen_drift,
    introspect_reconhub_repo,
    match_lessons_for_page,
    scan_agent_rules_and_skills,
    scan_ai_memory_lessons,
    scan_dash_pages,
)
from app.engine.kb_seed_catalog import (
    VALID_CATEGORIES,
    VALID_SCOPE_TIERS,
    build_full_seed_catalog,
    build_initial_seed_projects,
    build_reconhub_screen_blueprints,
    build_standard_framework_items,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

EMOJI_RE = re.compile(
    "["
    "\U0001f300-\U0001f5ff"
    "\U0001f600-\U0001f64f"
    "\U0001f680-\U0001f6ff"
    "\U0001f700-\U0001f77f"
    "\U0001f900-\U0001f9ff"
    "\U0001fa00-\U0001faff"
    "\u2600-\u26ff"
    "\u2700-\u27bf"
    "]+",
    flags=re.UNICODE,
)

SECRET_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA|EC|DSA|OPENSSH|PGP|PRIVATE) KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:sk-[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z\-_]{30,})\b"),
    re.compile(r"(?:oracle|postgresql|postgres|mysql|mssql)://[^/\s:@<]+:[^@\s<>{]{3,}@", re.IGNORECASE),
)

REQUIRED_ITEM_KEYS = {
    "code",
    "project_code",
    "title",
    "category",
    "scope_tier",
    "stack_pack_code",
    "archetype_code",
    "summary",
    "content_md",
    "prompt_core_md",
    "business_pitfalls",
    "tech_pitfalls",
    "meta",
    "source_ref",
}

REQUIRED_BLUEPRINT_META_KEYS = {
    "routes",
    "page_files",
    "menu_codes",
    "ux_pattern",
    "roles",
    "tables",
    "services",
    "related_lessons",
}


def _collect_item_text(item: dict[str, Any]) -> list[tuple[str, str]]:
    """Thu thập toàn bộ chuỗi văn bản hiển thị của 1 KB item để kiểm tra vệ sinh."""
    fields: list[tuple[str, str]] = [
        ("title", str(item.get("title") or "")),
        ("summary", str(item.get("summary") or "")),
        ("content_md", str(item.get("content_md") or "")),
        ("prompt_core_md", str(item.get("prompt_core_md") or "")),
    ]
    for kind in ("business_pitfalls", "tech_pitfalls"):
        for idx, pitfall in enumerate(item.get(kind) or []):
            for key in ("title", "detail", "guard"):
                fields.append((f"{kind}[{idx}].{key}", str(pitfall.get(key) or "")))
    return fields


class TestKbIntrospector:
    def test_scan_dash_pages_finds_all_pages_without_importing_dash(self) -> None:
        was_dash_loaded = "dash" in sys.modules
        pages = scan_dash_pages(REPO_ROOT)
        if not was_dash_loaded:
            assert "dash" not in sys.modules

        actual_files = sorted(
            f"app/ui/pages/{p.name}"
            for p in (REPO_ROOT / "app" / "ui" / "pages").glob("*.py")
            if p.name != "__init__.py"
        )
        scanned_files = [p["page_file"] for p in pages]
        assert scanned_files == actual_files
        assert len(pages) >= 40

        by_module = {p["module_name"]: p for p in pages}
        assert by_module["approval_workflows"]["route"] == "/approval-workflows"
        assert by_module["approval_workflows"]["menu_code"] == "approval_workflows"
        assert "app.services.approval_workflow" in by_module["approval_workflows"]["imported_services"]
        assert by_module["approval_workflows"]["callback_count"] >= 1
        assert by_module["approval_workflows"]["is_auth_utility"] is False

        assert by_module["template_wizard"]["route"] in ("/templates/<template_id>/edit", "/templates/new")
        assert "/templates/new" in by_module["template_wizard"]["routes"]
        assert "/templates/<template_id>/edit" in by_module["template_wizard"]["routes"]

        for util_mod in ("login", "forgot_password", "reset_password", "forbidden", "suspended", "dev_gallery"):
            assert util_mod in AUTH_UTILITY_MODULES
            assert by_module[util_mod]["is_auth_utility"] is True

    def test_scan_ai_memory_lessons_classifies_scope_tiers(self) -> None:
        lessons = scan_ai_memory_lessons(REPO_ROOT)
        by_id = {item["id"]: item for item in lessons}

        for expected_id in ("UI-014", "UI-015", "SEC-001", "DB-002", "API-001", "UI-007", "UI-013"):
            assert expected_id in by_id, f"Thiếu bài học {expected_id}"

        assert by_id["UI-014"]["scope_tier"] == "UNIVERSAL"
        assert by_id["UI-014"]["stack_pack_code"] is None
        assert by_id["UI-007"]["scope_tier"] == "UNIVERSAL"
        assert by_id["UI-013"]["scope_tier"] == "UNIVERSAL"
        assert by_id["SEC-001"]["scope_tier"] == "UNIVERSAL"
        assert by_id["API-001"]["scope_tier"] == "UNIVERSAL"

        assert by_id["UI-015"]["scope_tier"] == "STACK_PACK"
        assert by_id["UI-015"]["stack_pack_code"] == "python-dash-mantine"

        assert by_id["DB-002"]["scope_tier"] == "STACK_PACK"
        assert by_id["DB-002"]["stack_pack_code"] == "sqlalchemy-sqlite-oracle"

        assert any(item["status"] == "candidate" for item in lessons)
        assert by_id["UI-014"]["source_ref"].startswith("docs/ai-memory/lessons/")
        assert len(by_id["UI-014"]["scope_paths"]) >= 1
        assert len(by_id["UI-014"]["content_md"]) > 50

    def test_scan_agent_rules_and_skills_handles_all_files(self) -> None:
        result = scan_agent_rules_and_skills(REPO_ROOT)
        rules = {r["name"]: r for r in result["rules"]}
        skills = {s["name"]: s for s in result["skills"]}

        assert {"database", "engine", "security", "ui-dash"}.issubset(rules.keys())
        assert rules["security"]["scope_tier"] == "UNIVERSAL"
        assert rules["ui-dash"]["scope_tier"] == "STACK_PACK"
        assert rules["ui-dash"]["stack_pack_code"] == "python-dash-mantine"
        assert rules["database"]["scope_tier"] == "STACK_PACK"
        assert rules["database"]["stack_pack_code"] == "sqlalchemy-sqlite-oracle"
        assert len(rules["ui-dash"]["globs"]) >= 1

        assert {"lam-task", "dong-task", "tao-task", "ponytail-review", "bai-hoc"}.issubset(skills.keys())
        assert skills["dong-task"]["description"]
        assert skills["lam-task"]["scope_tier"] == "UNIVERSAL"

    def test_match_lessons_for_page_respects_active_status_and_globs(self) -> None:
        lessons = scan_ai_memory_lessons(REPO_ROOT)
        pages = {p["module_name"]: p for p in scan_dash_pages(REPO_ROOT)}

        matched_integrations = match_lessons_for_page(pages["integrations"], lessons)
        assert "API-001" in matched_integrations
        assert "UI-001" in matched_integrations
        assert "SEC-001" in matched_integrations
        assert not any(lid.startswith("CAND-") for lid in matched_integrations)

        matched_ocr = match_lessons_for_page(pages["ocr_documents"], lessons)
        assert "UI-014" in matched_ocr
        assert "UI-015" in matched_ocr
        assert "API-001" not in matched_ocr

    def test_detect_screen_drift_and_full_introspection(self) -> None:
        snapshot = introspect_reconhub_repo(REPO_ROOT)
        assert snapshot["summary"]["total_pages"] == len(snapshot["pages"])
        assert snapshot["summary"]["active_lessons"] >= 10
        assert snapshot["summary"]["total_rules"] >= 4
        assert snapshot["summary"]["total_skills"] >= 6

        blueprints = build_reconhub_screen_blueprints(REPO_ROOT)
        drift = detect_screen_drift(snapshot["pages"], blueprints)
        assert drift["uncovered_business_pages"] == [], (
            f"Phát hiện màn hình nghiệp vụ chưa có blueprint: {drift['uncovered_business_pages']}"
        )
        assert drift["coverage_pct"] == 100.0
        assert drift["total_pages"] == len(snapshot["pages"])

        # Giả lập thiếu 1 blueprint để xác nhận detect_screen_drift bắt được drift thật
        reduced = [bp for bp in blueprints if bp["code"] != "SCR_APPROVAL_WORKFLOWS"]
        drift_missing = detect_screen_drift(snapshot["pages"], reduced)
        assert "app/ui/pages/approval_workflows.py" in drift_missing["uncovered_business_pages"]
        assert drift_missing["coverage_pct"] < 100.0


class TestKbSeedCatalog:
    def test_seed_projects_contract(self) -> None:
        projects = build_initial_seed_projects()
        codes = [p["code"] for p in projects]
        assert codes == ["GLOBAL", "RECONHUB"]
        for proj in projects:
            assert set(proj.keys()) == {"code", "name", "tech_stack_summary", "description", "is_system"}
            assert proj["is_system"] is True
            assert not EMOJI_RE.search(proj["name"] + proj["description"])
            assert "!" not in proj["name"]
            assert "!" not in proj["description"]

    def test_standard_framework_covers_all_8_categories_and_live_lessons(self) -> None:
        items = build_standard_framework_items(REPO_ROOT)
        categories = {item["category"] for item in items}
        expected_8 = {
            "PRD_SPEC_ADR",
            "ARCHITECTURE",
            "DESIGN_SYSTEM",
            "PROMPT_TEMPLATE",
            "AGENT_RULE",
            "AGENT_SKILL",
            "QUALITY_GATE",
            "LESSON_LEARNED",
        }
        assert expected_8.issubset(categories), f"Thiếu danh mục: {expected_8 - categories}"

        codes = {item["code"] for item in items}
        assert "PROMPT_PHASE1_GENERATE_TASK" in codes
        assert "PROMPT_PHASE2_EXECUTE_STEP" in codes
        assert "PROMPT_SYSTEMATIC_DEBUG" in codes
        assert "PROMPT_REFACTOR_WITH_GUARD" in codes
        assert "STACK_PYTHON_DASH_MANTINE" in codes
        assert "STACK_SQLALCHEMY_SQLITE_ORACLE" in codes
        assert "LESSON_UI_014" in codes
        assert "LESSON_DB_002" in codes
        assert "LESSON_SEC_001" in codes

        for item in items:
            if item["category"] == "PROMPT_TEMPLATE":
                assert item["prompt_core_md"] and len(item["prompt_core_md"].strip()) >= 80

    def test_screen_blueprints_quality_and_100pct_coverage(self) -> None:
        blueprints = build_reconhub_screen_blueprints(REPO_ROOT)
        assert len(blueprints) >= 24

        codes = [bp["code"] for bp in blueprints]
        assert len(codes) == len(set(codes)), "Trùng mã SCREEN_BLUEPRINT"
        assert "SCR_AI_PLAYBOOK" in codes
        assert "SCR_APPROVAL_WORKFLOWS" in codes
        assert "SCR_OCR_DOCUMENT_STUDIO" in codes

        ai_bp = next(bp for bp in blueprints if bp["code"] == "SCR_AI_PLAYBOOK")
        assert "app/ui/pages/ai_playbook.py" in ai_bp["meta"]["page_files"]

        for bp in blueprints:
            assert bp["category"] == "SCREEN_BLUEPRINT"
            assert bp["project_code"] == "RECONHUB"
            assert bp["scope_tier"] == "PROJECT_LOCAL"
            assert bp["archetype_code"], f"{bp['code']} thiếu archetype_code"
            assert bp["prompt_core_md"] and "{{project_name}}" in bp["prompt_core_md"], (
                f"{bp['code']} thiếu placeholder {{project_name}} trong prompt_core_md"
            )
            assert "{{entity_name}}" in bp["prompt_core_md"], (
                f"{bp['code']} thiếu placeholder {{entity_name}} trong prompt_core_md"
            )
            assert "{{db_dialect}}" in bp["prompt_core_md"], (
                f"{bp['code']} thiếu placeholder {{db_dialect}} trong prompt_core_md"
            )
            assert len(bp["business_pitfalls"]) >= 2, f"{bp['code']} cần tối thiểu 2 business_pitfalls"
            assert len(bp["tech_pitfalls"]) >= 2, f"{bp['code']} cần tối thiểu 2 tech_pitfalls"

            for pitfall in bp["business_pitfalls"] + bp["tech_pitfalls"]:
                assert set(pitfall.keys()) == {"title", "severity", "detail", "guard"}
                assert pitfall["severity"] in {"HIGH", "MEDIUM"}
                assert pitfall["title"].strip()
                assert pitfall["detail"].strip()
                assert pitfall["guard"].strip()

            assert REQUIRED_BLUEPRINT_META_KEYS.issubset(bp["meta"].keys())
            assert len(bp["meta"]["routes"]) >= 1
            assert len(bp["meta"]["page_files"]) >= 1
            assert len(bp["meta"]["roles"]) >= 1

    def test_full_catalog_hygiene_uniqueness_and_zero_secrets(self) -> None:
        catalog = build_full_seed_catalog(REPO_ROOT)
        assert set(catalog.keys()) == {"projects", "items"}
        items = catalog["items"]
        assert len(items) >= 45

        seen_keys: set[tuple[str, str]] = set()
        for item in items:
            assert set(item.keys()) == REQUIRED_ITEM_KEYS, f"Sai schema keys ở {item.get('code')}"
            pair = (item["project_code"], item["code"])
            assert pair not in seen_keys, f"Trùng khóa (project_code, code): {pair}"
            seen_keys.add(pair)

            assert item["category"] in VALID_CATEGORIES
            assert item["scope_tier"] in VALID_SCOPE_TIERS
            assert len(item["summary"]) <= 450, f"{item['code']} summary dài hơn 450 ký tự"
            assert len(item["summary"].strip()) >= 15
            assert len(item["content_md"].strip()) >= 40

            for field_name, text in _collect_item_text(item):
                assert not EMOJI_RE.search(text), f"{item['code']}.{field_name} chứa emoji"
                if item["category"] != "LESSON_LEARNED":
                    assert "!" not in text, f"{item['code']}.{field_name} chứa dấu chấm than"
                else:
                    # Tiêu đề và tóm tắt bài học cũng không chứa dấu chấm than
                    if field_name in ("title", "summary"):
                        assert "!" not in text, f"{item['code']}.{field_name} chứa dấu chấm than"
                for pat in SECRET_PATTERNS:
                    assert not pat.search(text), f"{item['code']}.{field_name} khớp mẫu bí mật"

    def test_catalog_works_without_repo_root(self) -> None:
        catalog = build_full_seed_catalog(repo_root=None)
        assert len(catalog["projects"]) == 2
        assert len(catalog["items"]) >= 35
        bp_items = [i for i in catalog["items"] if i["category"] == "SCREEN_BLUEPRINT"]
        assert len(bp_items) >= 24
        with pytest.raises(FileNotFoundError):
            scan_dash_pages(REPO_ROOT / "nonexistent_dir_xyz")
