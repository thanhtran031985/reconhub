"""Unit tests cho Pure Engine AST Introspector và Seed Catalog (Task 999 — Bước 2)."""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from app.engine.kb_introspector import (
    AUTH_UTILITY_MODULES,
    UNIVERSAL_LESSON_IDS,
    detect_screen_drift,
    introspect_reconhub_repo,
    match_lessons_for_page,
    scan_agent_rules_and_skills,
    scan_ai_memory_lessons,
    scan_dash_pages,
    scan_living_docs,
    scan_screen_screenshots_manifest,
    scan_task_artifacts,
)
from app.engine.kb_seed_catalog import (
    VALID_CATEGORIES,
    VALID_SCOPE_TIERS,
    _blueprint_specs,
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

        for expected_id in ("UI-014", "UI-015", "SEC-001", "DB-002", "API-001", "UI-007", "UI-013", "E2E-001"):
            assert expected_id in by_id, f"Thiếu bài học {expected_id}"

        assert "E2E-001" in UNIVERSAL_LESSON_IDS
        assert by_id["E2E-001"]["scope_tier"] == "UNIVERSAL"
        assert by_id["E2E-001"]["stack_pack_code"] is None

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

    def test_scan_living_docs_covers_prd_design_system_and_all_specs(self) -> None:
        docs = scan_living_docs(REPO_ROOT)
        assert len(docs) >= 16

        by_code = {d["code"]: d for d in docs}
        assert "DOC_RECONHUB_PRD" in by_code
        assert by_code["DOC_RECONHUB_PRD"]["category"] == "PRD_SPEC_ADR"
        assert by_code["DOC_RECONHUB_PRD"]["source_ref"] == "docs/PRD.md"

        assert "DOC_RECONHUB_DESIGN_SYSTEM" in by_code
        assert by_code["DOC_RECONHUB_DESIGN_SYSTEM"]["category"] == "DESIGN_SYSTEM"
        assert by_code["DOC_RECONHUB_DESIGN_SYSTEM"]["source_ref"] == "docs/DESIGN_SYSTEM.md"

        spec_files = sorted((REPO_ROOT / "docs" / "specs").glob("*.md"))
        for sf in spec_files:
            expected_code = f"DOC_SPEC_{sf.stem.upper()}"
            assert expected_code in by_code, f"Thiếu tài liệu sống cho {sf.name}"
            assert by_code[expected_code]["category"] == "PRD_SPEC_ADR"

        for doc in docs:
            assert doc["project_code"] == "RECONHUB"
            assert doc["scope_tier"] == "PROJECT_LOCAL"
            assert doc["meta"]["is_living_doc"] is True
            assert doc["meta"]["doc_path"] == doc["source_ref"]
            assert len(doc["meta"]["headings"]) >= 1
            assert doc["meta"]["line_count"] >= 10
            for text in (doc["title"], doc["summary"], doc["content_md"]):
                assert not EMOJI_RE.search(text), f"{doc['code']} chứa emoji"
                assert "!" not in text, f"{doc['code']} chứa dấu chấm than"

        snapshot = introspect_reconhub_repo(REPO_ROOT)
        assert len(snapshot["living_docs"]) == len(docs)
        assert snapshot["summary"]["total_living_docs"] == len(docs)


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
        assert "LESSON_E2E_001" in codes
        assert "DOC_RECONHUB_PRD" in codes
        assert "DOC_RECONHUB_DESIGN_SYSTEM" in codes
        assert "DOC_SPEC_00_OVERVIEW" in codes
        assert "DOC_SPEC_11_MENU_PERMISSION_TABLES" in codes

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
        assert "SCR_MESSAGE_RELAY" in codes
        assert "SCR_INBOUND_APIS" in codes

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

    def test_deep_screen_anatomy_contract_and_cache_speed(self) -> None:
        # Warm-up cache
        build_reconhub_screen_blueprints(REPO_ROOT)
        t0 = time.perf_counter()
        blueprints = build_reconhub_screen_blueprints(REPO_ROOT)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert elapsed_ms < 200.0, f"Cache deep_anatomy quá chậm: {elapsed_ms:.1f} ms"
        assert len(blueprints) == 31

        required_anatomy_keys = {
            "layout_and_components",
            "interaction_matrix",
            "api_rbac_audit_contract",
            "database_schema",
            "state_machine",
        }
        required_layout_keys = {
            "regions",
            "toolbar_groups",
            "filters",
            "tabs",
            "grids",
            "modals_and_drawers",
            "form_fields",
        }
        required_rbac_keys = {
            "menu_codes",
            "allowed_roles",
            "write_guard",
            "dtos",
            "service_functions",
            "audit_entities",
        }

        for bp in blueprints:
            da = bp["meta"].get("deep_anatomy")
            assert isinstance(da, dict), f"{bp['code']} thiếu deep_anatomy"
            assert set(da.keys()) == required_anatomy_keys, f"{bp['code']} thiếu khóa trong deep_anatomy"
            assert set(da["layout_and_components"].keys()) == required_layout_keys
            assert isinstance(da["interaction_matrix"], list)
            assert set(da["api_rbac_audit_contract"].keys()) == required_rbac_keys
            assert isinstance(da["database_schema"], list)

            sm = da["state_machine"]
            assert sm["entity"]
            assert len(sm["states"]) >= 2
            assert len(sm["transitions"]) >= 1
            assert "stateDiagram-v2" in sm["mermaid"]
            assert "!" not in sm["mermaid"]
            assert not EMOJI_RE.search(sm["mermaid"])

            for tbl in da["database_schema"]:
                assert tbl["table_name"]
                assert len(tbl["columns"]) >= 1, f"{bp['code']}.{tbl['table_name']} thiếu columns từ manifest"
                assert len(tbl["primary_key"]) >= 1
                for ck in tbl["check_constraints"]:
                    assert "!" not in ck["sqltext"], f"{tbl['table_name']} check_constraint chứa '!'"

        by_code = {bp["code"]: bp for bp in blueprints}

        # 1. SCR_AI_PLAYBOOK
        ai_da = by_code["SCR_AI_PLAYBOOK"]["meta"]["deep_anatomy"]
        assert len(ai_da["layout_and_components"]["toolbar_groups"]) >= 2
        assert len(ai_da["layout_and_components"]["tabs"]) >= 7
        assert any(g["id"] == "kb-master-grid" and len(g["columns"]) >= 7 for g in ai_da["layout_and_components"]["grids"])
        assert len(ai_da["layout_and_components"]["modals_and_drawers"]) >= 5
        assert any(cb["kind"] == "server" and cb["service_calls"] for cb in ai_da["interaction_matrix"])
        assert any(cb["kind"] == "clientside" for cb in ai_da["interaction_matrix"])
        assert any(d["name"] == "KbItemCreateDTO" for d in ai_da["api_rbac_audit_contract"]["dtos"])
        assert any(s["name"] == "create_kb_item" for s in ai_da["api_rbac_audit_contract"]["service_functions"])
        assert "KB_ITEM" in ai_da["api_rbac_audit_contract"]["audit_entities"]
        assert any(t["table_name"] == "RECON_KB_ITEM" and t["check_constraints"] for t in ai_da["database_schema"])

        # 2. SCR_APPROVAL_WORKFLOWS
        aw_da = by_code["SCR_APPROVAL_WORKFLOWS"]["meta"]["deep_anatomy"]
        assert len(aw_da["layout_and_components"]["toolbar_groups"]) >= 1
        assert len(aw_da["layout_and_components"]["filters"]) >= 1
        assert len(aw_da["layout_and_components"]["modals_and_drawers"]) >= 3
        assert len(aw_da["interaction_matrix"]) >= 15
        assert any(d["name"] == "ApprovalPolicySaveDTO" for d in aw_da["api_rbac_audit_contract"]["dtos"])
        assert any(s["name"] == "save_policy_with_steps" for s in aw_da["api_rbac_audit_contract"]["service_functions"])
        assert "RECON_APPROVAL_POLICY" in aw_da["api_rbac_audit_contract"]["audit_entities"]
        assert any(t["table_name"] == "RECON_APPROVAL_POLICY" and t["check_constraints"] for t in aw_da["database_schema"])

        # 3. SCR_OCR_DOCUMENT_STUDIO
        ocr_da = by_code["SCR_OCR_DOCUMENT_STUDIO"]["meta"]["deep_anatomy"]
        assert len(ocr_da["layout_and_components"]["tabs"]) >= 4
        ocr_grids = {g["id"]: g for g in ocr_da["layout_and_components"]["grids"]}
        assert {"ocr-doc-list-grid", "ocr-lines-grid", "ocr-hints-grid"}.issubset(ocr_grids.keys())
        assert len(ocr_grids["ocr-doc-list-grid"]["columns"]) >= 3
        assert len(ocr_grids["ocr-lines-grid"]["columns"]) >= 8
        assert len(ocr_da["layout_and_components"]["modals_and_drawers"]) >= 8
        assert len(ocr_da["interaction_matrix"]) >= 40
        assert any(d["name"] == "OcrDocTypeCreateDTO" for d in ocr_da["api_rbac_audit_contract"]["dtos"])
        assert "RECON_OCR_DOC" in ocr_da["api_rbac_audit_contract"]["audit_entities"]
        assert any(t["table_name"] == "RECON_OCR_DOC" and t["check_constraints"] for t in ocr_da["database_schema"])

        # 4. SCR_TEMPLATE_WIZARD
        wiz_da = by_code["SCR_TEMPLATE_WIZARD"]["meta"]["deep_anatomy"]
        assert len(wiz_da["layout_and_components"]["form_fields"]) >= 20
        assert len(wiz_da["layout_and_components"]["modals_and_drawers"]) >= 1
        assert len(wiz_da["interaction_matrix"]) >= 20
        assert any(d["name"] == "TemplateConfig" for d in wiz_da["api_rbac_audit_contract"]["dtos"])
        assert any(s["name"] == "save_draft_template" for s in wiz_da["api_rbac_audit_contract"]["service_functions"])
        assert "TEMPLATE" in wiz_da["api_rbac_audit_contract"]["audit_entities"]
        assert any(t["table_name"] == "RECON_TEMPLATE" and t["columns"] for t in wiz_da["database_schema"])

    def test_catalog_works_without_repo_root(self) -> None:
        catalog = build_full_seed_catalog(repo_root=None)
        assert len(catalog["projects"]) == 2
        assert len(catalog["items"]) >= 35
        bp_items = [i for i in catalog["items"] if i["category"] == "SCREEN_BLUEPRINT"]
        assert len(bp_items) >= 24
        for bp in bp_items:
            da = bp["meta"].get("deep_anatomy")
            assert isinstance(da, dict)
            assert set(da.keys()) == {
                "layout_and_components",
                "interaction_matrix",
                "api_rbac_audit_contract",
                "database_schema",
                "state_machine",
            }
            assert "stateDiagram-v2" in da["state_machine"]["mermaid"]
        with pytest.raises(FileNotFoundError):
            scan_dash_pages(REPO_ROOT / "nonexistent_dir_xyz")

    def test_deep_anatomy_cache_invalidates_on_inplace_edit_and_isolates_copies(
        self, tmp_path: Path
    ) -> None:
        import os

        from app.engine.kb_introspector import extract_all_screen_deep_anatomies

        pages_dir = tmp_path / "app" / "ui" / "pages"
        pages_dir.mkdir(parents=True)
        page_file = pages_dir / "sample_page.py"
        page_file.write_text(
            "import dash\ndash.register_page(__name__, path='/sample')\n"
            "layout = lambda: None\n",
            encoding="utf-8",
        )
        specs = [{"code": "SCR_SAMPLE", "page_files": ["app/ui/pages/sample_page.py"]}]

        first = extract_all_screen_deep_anatomies(tmp_path, specs)
        assert first["SCR_SAMPLE"]["layout_and_components"]["tabs"] == []
        # Sửa trả về của caller không được làm bẩn cache
        first["SCR_SAMPLE"]["layout_and_components"]["tabs"].append({"value": "MUTATED", "label": "X"})
        second = extract_all_screen_deep_anatomies(tmp_path, specs)
        assert second["SCR_SAMPLE"]["layout_and_components"]["tabs"] == []

        # Sửa file tại chỗ (không thêm/bớt file trong thư mục) và đẩy mtime -> cache phải nạp lại
        page_file.write_text(
            "import dash\nimport dash_mantine_components as dmc\n"
            "dash.register_page(__name__, path='/sample')\n"
            "def layout():\n    return dmc.TabsList([dmc.TabsTab('Tab Mới', value='new_tab')])\n",
            encoding="utf-8",
        )
        st = page_file.stat()
        os.utime(page_file, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))

        third = extract_all_screen_deep_anatomies(tmp_path, specs)
        tabs = third["SCR_SAMPLE"]["layout_and_components"]["tabs"]
        assert any(t.get("value") == "new_tab" for t in tabs)

    def test_scan_task_artifacts_maps_screens_redacts_secrets_and_stays_lightweight(
        self, tmp_path: Path
    ) -> None:
        specs = _blueprint_specs()
        scanned = scan_task_artifacts(REPO_ROOT, specs)
        task_items = scanned["task_items"]
        tasks_by_screen = scanned["tasks_by_screen"]

        assert len(task_items) >= 50
        task_dirs = {item["meta"]["task_dir"] for item in task_items}
        assert "_template" not in task_dirs
        assert "_archive" not in task_dirs

        for item in task_items:
            assert len(item["code"]) <= 80
            assert item["code"].startswith("TASK_")
            assert item["category"] == "PRD_SPEC_ADR"
            assert item["scope_tier"] == "PROJECT_LOCAL"
            assert item["archetype_code"] == "TASK_ARTIFACT"
            assert item["project_code"] == "RECONHUB"
            assert item["meta"]["artifact_kind"] == "TASK_ARTIFACT"
            assert set(item["meta"]["task_files"].keys()) == {
                "task_md",
                "plan_md",
                "decisions_md",
                "checklist_md",
            }

        ai_task_nums = {entry["task_num"] for entry in tasks_by_screen.get("SCR_AI_PLAYBOOK", [])}
        assert 999 in ai_task_nums
        assert 1000 in ai_task_nums

        aw_task_nums = {entry["task_num"] for entry in tasks_by_screen.get("SCR_APPROVAL_WORKFLOWS", [])}
        assert 132 in aw_task_nums
        assert 133 in aw_task_nums

        # Kiểm tra SCREEN_BLUEPRINT.meta["related_tasks"] chỉ chứa metadata nhẹ, không nhồi task_files
        blueprints = build_reconhub_screen_blueprints(REPO_ROOT)
        by_code = {bp["code"]: bp for bp in blueprints}
        ai_related = by_code["SCR_AI_PLAYBOOK"]["meta"]["related_tasks"]
        assert any(t["task_num"] == 999 for t in ai_related)
        for entry in ai_related:
            assert set(entry.keys()) == {"code", "task_dir", "task_num", "title"}
            assert "task_files" not in entry
            assert "content_md" not in entry

        # Kiểm tra khử secret và bỏ qua _template/_archive trên tmp_path
        fake_tasks = tmp_path / "docs" / "tasks"
        (fake_tasks / "_template").mkdir(parents=True)
        (fake_tasks / "_template" / "task.md").write_text("# Template", encoding="utf-8")
        (fake_tasks / "_archive").mkdir(parents=True)
        (fake_tasks / "_archive" / "task.md").write_text("# Archive", encoding="utf-8")
        t_dir = fake_tasks / "01-secret-test"
        t_dir.mkdir(parents=True)
        (t_dir / "task.md").write_text(
            "# Task Secret Test!\n\nConnect oracle://admin:MyRealPass123@db.local:1521/ORCL and /ai-playbook\n",
            encoding="utf-8",
        )
        fake_res = scan_task_artifacts(tmp_path, specs)
        assert len(fake_res["task_items"]) == 1
        fake_item = fake_res["task_items"][0]
        assert "MyRealPass123" not in fake_item["meta"]["task_files"]["task_md"]
        assert "<REDACTED_PASSWORD>" in fake_item["meta"]["task_files"]["task_md"]
        assert "!" not in fake_item["title"]
        assert "SCR_AI_PLAYBOOK" in fake_item["meta"]["related_screens"]

    def test_scan_screen_screenshots_manifest_blocks_traversal_and_missing_files(
        self, tmp_path: Path
    ) -> None:
        import json

        shots_dir = tmp_path / "docs" / "ai-playbook" / "screenshots"
        valid_dir = shots_dir / "SCR_AI_PLAYBOOK"
        valid_dir.mkdir(parents=True)
        valid_file = valid_dir / "main.png"
        valid_file.write_bytes(b"\x89PNG\r\n\x1a\n")

        outside_file = tmp_path / "secret.png"
        outside_file.write_bytes(b"\x89PNG\r\n\x1a\n")

        manifest = {
            "screenshots": [
                {
                    "screen_code": "SCR_AI_PLAYBOOK",
                    "rel_path": "SCR_AI_PLAYBOOK/main.png",
                    "kind": "SCREEN",
                    "title": "Màn hình chính!",
                    "caption": "Ảnh chụp hợp lệ",
                },
                {
                    "screen_code": "SCR_AI_PLAYBOOK",
                    "rel_path": "../../../secret.png",
                    "kind": "SCREEN",
                    "title": "Traversal",
                },
                {
                    "screen_code": "SCR_AI_PLAYBOOK",
                    "rel_path": "SCR_AI_PLAYBOOK/missing.png",
                    "kind": "MODAL",
                    "title": "Missing",
                },
                {
                    "screen_code": "SCR_AI_PLAYBOOK",
                    "rel_path": "/abs/path.png",
                    "kind": "SCREEN",
                    "title": "Absolute",
                },
            ]
        }
        (shots_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

        grouped = scan_screen_screenshots_manifest(tmp_path)
        assert list(grouped.keys()) == ["SCR_AI_PLAYBOOK"]
        assert len(grouped["SCR_AI_PLAYBOOK"]) == 1
        entry = grouped["SCR_AI_PLAYBOOK"][0]
        assert entry["rel_path"] == "SCR_AI_PLAYBOOK/main.png"
        assert entry["filename"] == "main.png"
        assert "!" not in entry["title"]

    def test_full_catalog_includes_task_artifacts_project_prompt_and_doc_roles(self) -> None:
        catalog = build_full_seed_catalog(REPO_ROOT)
        items = catalog["items"]
        by_code = {item["code"]: item for item in items}

        task_artifacts = [i for i in items if i["archetype_code"] == "TASK_ARTIFACT"]
        assert len(task_artifacts) >= 50
        assert any(i["meta"]["task_num"] == 999 for i in task_artifacts)

        assert "PROMPT_RECONHUB_SCREEN_PORT" in by_code
        prompt_item = by_code["PROMPT_RECONHUB_SCREEN_PORT"]
        assert prompt_item["category"] == "PROMPT_TEMPLATE"
        assert prompt_item["project_code"] == "RECONHUB"
        assert prompt_item["scope_tier"] == "PROJECT_LOCAL"
        assert prompt_item["archetype_code"] == "PROJECT_PROMPT"
        assert prompt_item["meta"]["doc_role"] == "PROMPT"
        assert prompt_item["meta"]["is_project_doc"] is True
        assert prompt_item["prompt_core_md"] and "{{project_name}}" in prompt_item["prompt_core_md"]

        prd_doc = by_code["DOC_RECONHUB_PRD"]
        assert prd_doc["meta"]["doc_role"] == "PRD"
        assert prd_doc["meta"]["is_project_doc"] is True

        ds_doc = by_code["DOC_RECONHUB_DESIGN_SYSTEM"]
        assert ds_doc["meta"]["doc_role"] == "DESIGN_SYSTEM"
        assert ds_doc["meta"]["is_project_doc"] is True

        spec_doc = by_code["DOC_SPEC_00_OVERVIEW"]
        assert spec_doc["meta"]["doc_role"] == "SPEC"
        assert spec_doc["meta"]["is_project_doc"] is True

        # Khi repo_root is None -> related_tasks và screenshots mặc định []
        no_root_bps = build_reconhub_screen_blueprints(repo_root=None)
        for bp in no_root_bps:
            assert bp["meta"]["related_tasks"] == []
            assert bp["meta"]["screenshots"] == []
