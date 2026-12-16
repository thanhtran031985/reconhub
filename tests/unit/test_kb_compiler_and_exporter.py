"""Unit tests cho Bước 3 (Task 999): Prompt Compiler Đa-Stack & Cross-AI Hybrid Exporter."""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any

import pytest

from app.engine.kb_cross_ai_exporter import (
    AI_TARGET_ADAPTERS,
    BUNDLE_SCHEMA_VERSION,
    build_database_schema_blueprint_md,
    build_kb_explorer_html,
    build_screen_interaction_map_md,
    build_starter_kit_zip_bytes,
    compile_starter_kit_files,
    filter_items_for_export,
    list_ai_targets,
    preview_item_for_ai_target,
)
from app.engine.kb_prompt_compiler import (
    BUSINESS_PITFALLS_HEADING,
    STACK_PROFILES,
    TECH_PITFALLS_HEADING,
    compile_prompt,
    extract_template_vars,
    format_deep_anatomy_markdown,
    get_stack_profile,
    list_stack_profiles,
    render_template_vars,
)


def _sample_blueprint_item() -> dict[str, Any]:
    """Tạo một mục Screen Blueprint đầy đủ theo hợp đồng ITEM DICT."""
    return {
        "code": "SCR_APPROVAL_WORKFLOW",
        "project_code": "RECONHUB",
        "title": "Quy trình Phê duyệt Đa bước ({{entity_name | Chứng từ}})",
        "category": "SCREEN_BLUEPRINT",
        "scope_tier": "PROJECT_LOCAL",
        "stack_pack_code": None,
        "archetype_code": "APPROVAL_WORKFLOW",
        "summary": "Thiết kế và thực thi luồng duyệt nhiều bước kèm SLA và ủy quyền cho {{project_name}}.",
        "content_md": "Chi tiết thiết kế luồng duyệt cho {{project_name}} với CSDL {{db_dialect}}.",
        "prompt_core_md": (
            "Xây dựng màn hình quản trị luồng duyệt cho dự án {{project_name}} "
            "áp dụng cho đối tượng {{entity_name | Chứng từ}} trên nền {{db_dialect}}."
        ),
        "business_pitfalls": [
            {
                "severity": "CRITICAL",
                "title": "Maker-Checker tự duyệt phiếu của chính mình",
                "detail": "Người tạo phiếu có thể tự phê duyệt nếu chỉ kiểm tra vai trò mà không so sánh người tạo.",
                "guard": "Bắt buộc chặn actor_id == created_by tại tầng Service và ghi Audit Log khi từ chối.",
            },
            {
                "severity": "HIGH",
                "title": "Duyệt trùng đồng thời gây nhảy bước sai",
                "detail": "Hai người duyệt bấm cùng lúc trên cùng bước khiến trạng thái chuyển sai quy trình.",
                "guard": "Kiểm tra expected_row_version trong câu lệnh UPDATE có điều kiện và trả lỗi xung đột.",
            },
        ],
        "tech_pitfalls": [
            {
                "severity": "MEDIUM",
                "title": "Vòng lặp sự kiện trên canvas quy trình",
                "detail": "Cập nhật đồng thời node và store gây vẽ lại vô hạn.",
                "guard": "Tách rõ luồng sự kiện ghi và luồng đọc, không trộn Input tĩnh và động.",
            },
        ],
        "meta": {
            "route": "/approval-workflows",
            "roles": ["ADMIN", "TEMPLATE_OWNER"],
            "tables": ["RECON_APPROVAL_WORKFLOW", "RECON_APPROVAL_STEP"],
            "related_lessons": ["SEC-001", "UI-015"],
            "glob_pattern": "app/services/approval*.py",
        },
        "source_ref": "app/ui/pages/approval_workflows.py",
        "item_version": 2,
    }


def _sample_catalog() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Tập dữ liệu mẫu hỗn hợp đủ 3 tầng UNIVERSAL / STACK_PACK / PROJECT_LOCAL."""
    projects = [
        {
            "code": "GLOBAL",
            "name": "Chuẩn chung toàn hệ thống",
            "tech_stack_summary": "Stack-agnostic",
            "description": "Kho tri thức chung",
            "is_system": "Y",
        },
        {
            "code": "RECONHUB",
            "name": "ReconHub",
            "tech_stack_summary": "Python Dash + Mantine + SQLAlchemy",
            "description": "Hệ thống đối soát dữ liệu",
            "is_system": "Y",
        },
        {
            "code": "SECRET_INTERNAL_PROJ",
            "name": "Dự án nội bộ không xuất",
            "tech_stack_summary": "Internal",
            "description": "Không được rò rỉ",
            "is_system": "N",
        },
    ]

    items: list[dict[str, Any]] = [
        {
            "code": "RULE_SECURITY_RBAC",
            "project_code": "GLOBAL",
            "title": "Quy tắc Bảo mật & Phân quyền Server-side",
            "category": "AGENT_RULE",
            "scope_tier": "UNIVERSAL",
            "stack_pack_code": None,
            "archetype_code": None,
            "summary": "Kiểm quyền RBAC bắt buộc tại tầng Service và ghi Audit Log cùng transaction.",
            "content_md": "Mọi thao tác ghi của {{project_name}} phải kiểm quyền server-side.",
            "prompt_core_md": "",
            "business_pitfalls": [
                {
                    "severity": "HIGH",
                    "title": "Chỉ ẩn nút ở giao diện",
                    "detail": "Người dùng gọi thẳng API vẫn sửa được cấu hình.",
                    "guard": "Luôn xác thực quyền ở Service với ctx người dùng hiện tại.",
                }
            ],
            "tech_pitfalls": [],
            "meta": {"glob_pattern": "app/services/**/*.py"},
            "source_ref": ".agents/rules/security.md",
            "item_version": 1,
        },
        {
            "code": "SKILL_LAM_TASK",
            "project_code": "GLOBAL",
            "title": "Quy trình triển khai task từng bước",
            "category": "AGENT_SKILL",
            "scope_tier": "UNIVERSAL",
            "stack_pack_code": None,
            "archetype_code": None,
            "summary": "Lập kế hoạch, viết test trước, kiểm tra chất lượng và cập nhật tiến độ.",
            "content_md": "Thực hiện đúng trình tự TDD và review chất lượng cho {{project_name}}.",
            "prompt_core_md": "",
            "business_pitfalls": [],
            "tech_pitfalls": [],
            "meta": {},
            "source_ref": ".agents/skills/lam-task/SKILL.md",
            "item_version": 1,
        },
        {
            "code": "STACK_DASH_MANTINE_UI",
            "project_code": "GLOBAL",
            "title": "Quy chuẩn UI Dash 3 & Mantine v8",
            "category": "DESIGN_SYSTEM",
            "scope_tier": "STACK_PACK",
            "stack_pack_code": "python-dash-mantine",
            "archetype_code": None,
            "summary": "Fluent Compact, Tabulator và tránh lỗi layoutHashes trong Dash.",
            "content_md": "Dùng token từ designs/tokens.json cho Dash 3 + DMC 2.x.",
            "prompt_core_md": "",
            "business_pitfalls": [],
            "tech_pitfalls": [],
            "meta": {"glob_pattern": "app/ui/**/*.py"},
            "source_ref": ".agents/rules/ui-dash.md",
            "item_version": 1,
        },
        {
            "code": "STACK_NEXTJS_APP_ROUTER",
            "project_code": "GLOBAL",
            "title": "Quy chuẩn Next.js App Router & Tailwind",
            "category": "ARCHITECTURE",
            "scope_tier": "STACK_PACK",
            "stack_pack_code": "nextjs-ts-tailwind",
            "archetype_code": None,
            "summary": "Tách Server Components và Client Components an toàn trong Next.js.",
            "content_md": "Validate mọi Server Action bằng Zod và kiểm tra session phía server.",
            "prompt_core_md": "",
            "business_pitfalls": [],
            "tech_pitfalls": [],
            "meta": {"glob_pattern": "src/**/*.{ts,tsx}"},
            "source_ref": "",
            "item_version": 1,
        },
        _sample_blueprint_item(),
        {
            "code": "SCR_UNSELECTED_PRIVATE",
            "project_code": "RECONHUB",
            "title": "Màn hình riêng nội bộ KHÔNG ĐƯỢC CHỌN",
            "category": "SCREEN_BLUEPRINT",
            "scope_tier": "PROJECT_LOCAL",
            "stack_pack_code": None,
            "archetype_code": "INTERNAL_ONLY",
            "summary": "Cấu hình nội bộ riêng ReconHub không được rò rỉ.",
            "content_md": "SECRET_INTERNAL_RECON_MARKER_DO_NOT_LEAK",
            "prompt_core_md": "SECRET_INTERNAL_RECON_MARKER_DO_NOT_LEAK",
            "business_pitfalls": [],
            "tech_pitfalls": [],
            "meta": {},
            "source_ref": "",
            "item_version": 1,
        },
        {
            "code": "LOCAL_SECRET_NOTE",
            "project_code": "SECRET_INTERNAL_PROJ",
            "title": "Ghi chú riêng dự án khác",
            "category": "LESSON_LEARNED",
            "scope_tier": "PROJECT_LOCAL",
            "stack_pack_code": None,
            "archetype_code": None,
            "summary": "Ghi chú nội bộ",
            "content_md": "LOCAL_ONLY_DO_NOT_EXPORT_MARKER",
            "prompt_core_md": "",
            "business_pitfalls": [],
            "tech_pitfalls": [],
            "meta": {},
            "source_ref": "",
            "item_version": 1,
        },
        {
            "code": "INACTIVE_UNIVERSAL_RULE",
            "project_code": "GLOBAL",
            "title": "Quy tắc đã tắt",
            "category": "AGENT_RULE",
            "scope_tier": "UNIVERSAL",
            "stack_pack_code": None,
            "archetype_code": None,
            "summary": "Đã ngừng sử dụng",
            "content_md": "INACTIVE_MARKER",
            "prompt_core_md": "",
            "business_pitfalls": [],
            "tech_pitfalls": [],
            "meta": {},
            "source_ref": "",
            "item_version": 1,
            "is_active": "N",
        },
    ]
    return items, projects


class TestPromptCompiler:
    def test_stack_profiles_registry_and_immutability(self) -> None:
        expected_codes = {
            "python-dash-mantine",
            "nextjs-ts-tailwind",
            "react-fastapi-postgres",
            "vue-nestjs-postgres",
            "angular-dotnet-sqlserver",
            "custom",
        }
        assert set(STACK_PROFILES.keys()) == expected_codes

        profiles = list_stack_profiles()
        assert len(profiles) == 6
        required_fields = {
            "code",
            "name",
            "frontend",
            "backend",
            "database_default",
            "validation",
            "testing",
            "architecture_rules",
            "ui_guidelines",
        }
        for profile in profiles:
            assert required_fields.issubset(profile.keys())
            assert isinstance(profile["architecture_rules"], list) and profile["architecture_rules"]
            assert isinstance(profile["ui_guidelines"], list) and profile["ui_guidelines"]

        # Đảm bảo sửa bản sao trả về không làm biến đổi registry gốc
        copy_profile = get_stack_profile("nextjs-ts-tailwind")
        copy_profile["name"] = "MUTATED"
        copy_profile["architecture_rules"].append("INJECTED")
        fresh = get_stack_profile("nextjs-ts-tailwind")
        assert fresh["name"] != "MUTATED"
        assert "INJECTED" not in fresh["architecture_rules"]

    def test_render_template_vars_safe_and_default_fallback(self) -> None:
        template = (
            "Dự án {{project_name | DemoApp}} quản lý {{entity_name | Hóa đơn}}, "
            "cấp độ {{nested.level}}, giữ nguyên {{unknown_var}}."
        )
        rendered = render_template_vars(
            template,
            {"project_name": "WMS_V2", "entity_name": "   ", "nested": {"level": "L2"}},
        )
        assert "Dự án WMS_V2" in rendered
        assert "quản lý Hóa đơn" in rendered
        assert "cấp độ L2" in rendered
        assert "{{unknown_var}}" in rendered

        # Chống code injection / format-string injection / recursive expansion
        malicious = (
            "Payload1: {{__import__('os').system('echo pwn')}} "
            "Payload2: {0.__class__.__mro__} "
            "Payload3: {{user_input}}"
        )
        safe_out = render_template_vars(
            malicious,
            {"user_input": "{{secret_var}}", "secret_var": "TOP_SECRET"},
        )
        assert "{{__import__('os').system('echo pwn')}}" in safe_out
        assert "{0.__class__.__mro__}" in safe_out
        assert "TOP_SECRET" not in safe_out
        assert "{{secret_var}}" in safe_out

        extracted = extract_template_vars(template)
        keys = [entry["key"] for entry in extracted]
        assert keys == ["project_name", "entity_name", "nested.level", "unknown_var"]

    def test_compile_prompt_swaps_tech_stack_while_preserving_business_pitfalls(self) -> None:
        item = _sample_blueprint_item()
        variables = {"project_name": "ERP_Next", "entity_name": "Đề nghị thanh toán"}

        res_dash = compile_prompt(item, target_stack="python-dash-mantine", variables=variables)
        res_next = compile_prompt(item, target_stack="nextjs-ts-tailwind", variables=variables)
        res_dotnet = compile_prompt(
            item, target_stack="angular-dotnet-sqlserver", variables=variables
        )
        res_custom = compile_prompt(
            item,
            target_stack="custom",
            variables={**variables, "custom_stack": "SvelteKit + Go Fiber + PostgreSQL"},
        )

        # Kiểm tra khung công nghệ hoán đổi sạch theo từng Tech Stack đích
        assert "Dash 3" in res_dash["prompt_md"]
        assert "Next.js App Router" not in res_dash["prompt_md"]

        assert "Next.js App Router" in res_next["prompt_md"]
        assert "Zod" in res_next["prompt_md"]
        assert "Dash 3" not in res_next["prompt_md"]

        assert "ASP.NET Core 8" in res_dotnet["prompt_md"]
        assert "FluentValidation" in res_dotnet["prompt_md"]
        assert "SQL Server" in res_dotnet["prompt_md"]

        assert "SvelteKit + Go Fiber + PostgreSQL" in res_custom["prompt_md"]

        # Kiểm tra 100% cảnh báo lỗi nghiệp vụ được bảo toàn nguyên vẹn trên MỌI Tech Stack
        for res in (res_dash, res_next, res_dotnet, res_custom):
            md = res["prompt_md"]
            assert "# Đặc tả triển khai: Quy trình Phê duyệt Đa bước (Đề nghị thanh toán)" in md
            assert "ERP_Next" in md
            assert BUSINESS_PITFALLS_HEADING in md
            assert TECH_PITFALLS_HEADING in md
            assert "Maker-Checker tự duyệt phiếu của chính mình" in md
            assert "actor_id == created_by" in md
            assert "Duyệt trùng đồng thời gây nhảy bước sai" in md
            assert "expected_row_version" in md
            assert "requestAnimationFrame < 1500 ms" in md
            assert res["business_pitfall_count"] == 2
            assert res["tech_pitfall_count"] == 1
            assert res["char_count"] == len(md)

    def test_compile_prompt_toggle_pitfalls_off(self) -> None:
        item = _sample_blueprint_item()
        res = compile_prompt(
            item,
            target_stack="react-fastapi-postgres",
            include_business_pitfalls=False,
            include_tech_pitfalls=False,
        )
        assert BUSINESS_PITFALLS_HEADING not in res["prompt_md"]
        assert TECH_PITFALLS_HEADING not in res["prompt_md"]
        assert res["business_pitfall_count"] == 0
        assert res["tech_pitfall_count"] == 0


class TestCrossAiExporter:
    def test_filter_items_strips_unselected_project_local_and_stack_packs(self) -> None:
        items, _projects = _sample_catalog()

        # Mặc định: chỉ lấy UNIVERSAL + STACK_PACK khớp target_stack, tuyệt đối không lộ PROJECT_LOCAL
        filtered_next = filter_items_for_export(
            items,
            {
                "include_tiers": ["UNIVERSAL", "STACK_PACK"],
                "stack_packs": ["nextjs-ts-tailwind"],
                "include_screen_blueprints": False,
            },
        )
        codes_next = {it["code"] for it in filtered_next}
        assert codes_next == {
            "RULE_SECURITY_RBAC",
            "SKILL_LAM_TASK",
            "STACK_NEXTJS_APP_ROUTER",
        }
        assert "STACK_DASH_MANTINE_UI" not in codes_next
        assert "SCR_APPROVAL_WORKFLOW" not in codes_next
        assert "SCR_UNSELECTED_PRIVATE" not in codes_next
        assert "LOCAL_SECRET_NOTE" not in codes_next
        assert "INACTIVE_UNIVERSAL_RULE" not in codes_next

        # Chọn tường minh đúng 1 Screen Blueprint
        filtered_with_one_bp = filter_items_for_export(
            items,
            {
                "include_tiers": ["UNIVERSAL", "STACK_PACK"],
                "stack_packs": ["python-dash-mantine"],
                "include_screen_blueprints": True,
                "selected_screen_codes": ["SCR_APPROVAL_WORKFLOW"],
            },
        )
        codes_bp = {it["code"] for it in filtered_with_one_bp}
        assert codes_bp == {
            "RULE_SECURITY_RBAC",
            "SKILL_LAM_TASK",
            "STACK_DASH_MANTINE_UI",
            "SCR_APPROVAL_WORKFLOW",
        }
        assert "SCR_UNSELECTED_PRIVATE" not in codes_bp
        assert "LOCAL_SECRET_NOTE" not in codes_bp
        assert "STACK_NEXTJS_APP_ROUTER" not in codes_bp

    def test_preview_item_for_all_five_ai_targets(self) -> None:
        items, _ = _sample_catalog()
        rule_item = next(it for it in items if it["code"] == "RULE_SECURITY_RBAC")
        skill_item = next(it for it in items if it["code"] == "SKILL_LAM_TASK")

        assert set(AI_TARGET_ADAPTERS.keys()) == {
            "antigravity",
            "claude",
            "cursor",
            "copilot",
            "windsurf",
        }
        assert len(list_ai_targets()) == 5

        ag_rule = preview_item_for_ai_target(rule_item, "antigravity", project_name="WMS_V2")
        assert ag_rule["file_path"] == ".agents/rules/rule-security-rbac.md"
        assert "WMS_V2" in ag_rule["content"]

        ag_skill = preview_item_for_ai_target(skill_item, "antigravity", project_name="WMS_V2")
        assert ag_skill["file_path"] == ".agents/skills/skill-lam-task/SKILL.md"
        assert "name: skill-lam-task" in ag_skill["content"]

        cl_skill = preview_item_for_ai_target(skill_item, "claude", project_name="WMS_V2")
        assert cl_skill["file_path"] == ".claude/commands/skill-lam-task.md"

        cur_rule = preview_item_for_ai_target(rule_item, "cursor", project_name="WMS_V2")
        assert cur_rule["file_path"] == ".cursor/rules/rule-security-rbac.mdc"
        assert cur_rule["content"].startswith("---\n")
        assert "description:" in cur_rule["content"]
        assert 'globs: "app/services/**/*.py"' in cur_rule["content"]
        assert "alwaysApply: false" in cur_rule["content"]

        cop_rule = preview_item_for_ai_target(rule_item, "copilot", project_name="WMS_V2")
        assert cop_rule["file_path"] == ".github/instructions/rule-security-rbac.instructions.md"
        assert 'applyTo: "app/services/**/*.py"' in cop_rule["content"]

        cop_skill = preview_item_for_ai_target(skill_item, "copilot", project_name="WMS_V2")
        assert cop_skill["file_path"] == ".github/prompts/skill-lam-task.prompt.md"

        ws_rule = preview_item_for_ai_target(rule_item, "windsurf", project_name="WMS_V2")
        assert ws_rule["file_path"] == ".windsurf/rules/rule-security-rbac.md"
        assert "trigger: glob" in ws_rule["content"]

        with pytest.raises(ValueError):
            preview_item_for_ai_target(rule_item, "unknown_ai_agent")

    def test_build_starter_kit_zip_all_five_ecosystems_and_no_leak(self) -> None:
        items, projects = _sample_catalog()
        options = {
            "project_name": "WMS_V2",
            "target_stack": "nextjs-ts-tailwind",
            "ai_targets": ["antigravity", "claude", "cursor", "copilot", "windsurf"],
            "include_tiers": ["UNIVERSAL", "STACK_PACK"],
            "stack_packs": ["nextjs-ts-tailwind"],
            "include_screen_blueprints": True,
            "selected_screen_codes": ["SCR_APPROVAL_WORKFLOW"],
            "include_explorer_html": True,
            "exported_at": "2026-12-10T15:00:00Z",
        }

        zip_bytes_1, manifest = build_starter_kit_zip_bytes(items, projects, options)
        zip_bytes_2, _ = build_starter_kit_zip_bytes(items, projects, options)

        # Đảm bảo nén xác định byte-for-byte
        assert zip_bytes_1 == zip_bytes_2
        assert manifest["byte_size"] == len(zip_bytes_1)
        assert manifest["item_count"] == 4
        assert manifest["ai_targets"] == [
            "antigravity",
            "claude",
            "cursor",
            "copilot",
            "windsurf",
        ]

        with zipfile.ZipFile(io.BytesIO(zip_bytes_1), mode="r") as zf:
            names = set(zf.namelist())
            assert len(names) == manifest["file_count"]

            # 1. Google Antigravity / Codex
            assert "AGENTS.md" in names
            assert any(n.startswith(".agents/rules/") and n.endswith(".md") for n in names)
            assert ".agents/skills/skill-lam-task/SKILL.md" in names

            # 2. Claude Code
            assert "CLAUDE.md" in names
            assert any(n.startswith(".claude/rules/") and n.endswith(".md") for n in names)
            assert ".claude/commands/skill-lam-task.md" in names

            # 3. Cursor (.mdc với frontmatter hợp lệ)
            mdc_files = [n for n in names if n.startswith(".cursor/rules/") and n.endswith(".mdc")]
            assert len(mdc_files) >= 2
            for mdc_name in mdc_files:
                mdc_text = zf.read(mdc_name).decode("utf-8")
                assert mdc_text.startswith("---\n")
                assert "description:" in mdc_text
                assert "globs:" in mdc_text
                assert "alwaysApply:" in mdc_text

            # 4. GitHub Copilot
            assert ".github/copilot-instructions.md" in names
            assert any(
                n.startswith(".github/instructions/") and n.endswith(".instructions.md")
                for n in names
            )
            assert ".github/prompts/skill-lam-task.prompt.md" in names

            # 5. Windsurf / Cline
            assert any(n.startswith(".windsurf/rules/") and n.endswith(".md") for n in names)
            assert any(n.startswith(".clinerules/") and n.endswith(".md") for n in names)

            # 6. Khung dự án mới + Blueprints + Bundle + Explorer + README
            for required_path in (
                "docs/PRD.md",
                "docs/specs/01_architecture_adr.md",
                "designs/tokens.json",
                "docs/tasks/README.md",
                "docs/tasks/_template/task.md",
                "docs/ai-memory/README.md",
                "screen-blueprints/SCR_APPROVAL_WORKFLOW.md",
                "kb-bundle.json",
                "kb-explorer.html",
                "README_STARTER_KIT.md",
            ):
                assert required_path in names

            # Kiểm tra kb-bundle.json hợp lệ và không rò rỉ dự án/mục nội bộ không chọn
            bundle = json.loads(zf.read("kb-bundle.json").decode("utf-8"))
            assert bundle["schema_version"] == BUNDLE_SCHEMA_VERSION
            assert bundle["project_name"] == "WMS_V2"
            bundle_codes = {it["code"] for it in bundle["items"]}
            assert "SCR_APPROVAL_WORKFLOW" in bundle_codes
            assert "SCR_UNSELECTED_PRIVATE" not in bundle_codes
            assert "LOCAL_SECRET_NOTE" not in bundle_codes
            bundle_proj_codes = {p["code"] for p in bundle["projects"]}
            assert "SECRET_INTERNAL_PROJ" not in bundle_proj_codes

            # Quét toàn bộ tệp trong ZIP đảm bảo KHÔNG rò rỉ nội dung PROJECT_LOCAL chưa chọn
            for fname in names:
                text = zf.read(fname).decode("utf-8")
                assert "SECRET_INTERNAL_RECON_MARKER_DO_NOT_LEAK" not in text
                assert "LOCAL_ONLY_DO_NOT_EXPORT_MARKER" not in text

    def test_kb_explorer_html_offline_and_xss_safe(self) -> None:
        xss_project = 'Demo"><script>alert(1)</script><img src=x onerror=alert(2)>'
        xss_item: dict[str, Any] = {
            "code": "XSS_TEST_01",
            "project_code": "RECONHUB",
            "title": "<script>alert('title')</script>Tiêu đề thử nghiệm",
            "category": "SCREEN_BLUEPRINT",
            "scope_tier": "UNIVERSAL",
            "stack_pack_code": None,
            "archetype_code": "TEST",
            "summary": "</script><img src=x onerror=alert(1)>",
            "content_md": "Nội dung chứa </script><script>alert(9)</script>",
            "prompt_core_md": "Prompt chứa </script><svg onload=alert(3)> cho {{project_name}}",
            "business_pitfalls": [
                {
                    "severity": "CRITICAL",
                    "title": "<script>alert('pf')</script>",
                    "detail": "</script><img onerror=alert(1)>",
                    "guard": "Không dùng HTML thô",
                }
            ],
            "tech_pitfalls": [
                {
                    "severity": "HIGH",
                    "title": "XSS Guard",
                    "detail": '"><script>alert(4)</script>',
                    "guard": "Dùng textContent",
                }
            ],
            "meta": {},
            "source_ref": "",
            "item_version": 1,
        }

        html_out = build_kb_explorer_html(
            [xss_item],
            project_name=xss_project,
            default_stack="nextjs-ts-tailwind",
        )

        # 1. Offline 100%: không nạp bất kỳ CDN / URL ngoài nào
        assert "http://" not in html_out.lower()
        assert "https://" not in html_out.lower()
        assert "<script src=" not in html_out.lower()
        assert "<link " not in html_out.lower()

        # 2. Cấm tuyệt đối các sink DOM nguy hiểm trong mã JS
        assert ".innerhtml" not in html_out.lower()
        assert ".outerhtml" not in html_out.lower()
        assert "document.write" not in html_out.lower()
        assert "insertadjacenthtml" not in html_out.lower()

        # 3. Payload XSS bị escape hoàn toàn trong HTML & JSON nhúng
        head_and_markup = html_out.split('<script type="application/json"')[0]
        assert "<script>alert" not in html_out
        assert "</script><img" not in html_out
        assert "</script><svg" not in html_out
        assert "<img " not in head_and_markup
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in head_and_markup
        assert "&lt;img src=x onerror=alert(2)&gt;" in head_and_markup

        # 4. Khối JSON nhúng parse ngược lại chính xác dữ liệu gốc và đủ 6 Stack Profiles
        match = re.search(
            r'<script type="application/json" id="kb-data">(.*?)</script>',
            html_out,
            re.DOTALL,
        )
        assert match is not None
        raw_json_block = match.group(1)
        assert "</" not in raw_json_block
        assert "<script" not in raw_json_block

        parsed = json.loads(raw_json_block)
        assert parsed["project_name"] == xss_project
        assert parsed["default_stack"] == "nextjs-ts-tailwind"
        assert len(parsed["stack_profiles"]) == 6
        assert parsed["items"][0]["title"] == xss_item["title"]
        assert parsed["items"][0]["business_pitfalls"][0]["detail"] == "</script><img onerror=alert(1)>"

    def test_compile_starter_kit_files_without_explorer_html(self) -> None:
        items, projects = _sample_catalog()
        files = compile_starter_kit_files(
            items,
            projects,
            {
                "project_name": "MinimalApp",
                "ai_targets": ["cursor"],
                "include_explorer_html": False,
            },
        )
        assert "kb-explorer.html" not in files
        assert "AGENTS.md" not in files
        assert "CLAUDE.md" not in files
        assert any(path.startswith(".cursor/rules/") for path in files)
        assert "kb-bundle.json" in files

    def test_edge_cases_sentinel_and_path_traversal_safety(self) -> None:
        tricky_items: list[dict[str, Any]] = [
            {
                "code": "../../etc/passwd",
                "project_code": "GLOBAL",
                "title": "Mục mã có ký tự traversal",
                "category": "SCREEN_BLUEPRINT",
                "scope_tier": "UNIVERSAL",
                "stack_pack_code": None,
                "archetype_code": None,
                "summary": "Kiểm tra chống path traversal",
                "content_md": "An toàn",
                "prompt_core_md": "",
                "business_pitfalls": [],
                "tech_pitfalls": [],
                "meta": {},
                "source_ref": "",
                "item_version": 1,
            }
        ]
        html_out = build_kb_explorer_html(
            tricky_items,
            project_name="__SAFE_JSON_BLOB__",
            default_stack="python-dash-mantine",
        )
        assert "<title>AI Engineering Playbook Explorer — __SAFE_JSON_BLOB__</title>" in html_out
        match = re.search(
            r'<script type="application/json" id="kb-data">(.*?)</script>',
            html_out,
            re.DOTALL,
        )
        assert match is not None
        assert json.loads(match.group(1))["project_name"] == "__SAFE_JSON_BLOB__"

        zip_bytes, manifest = build_starter_kit_zip_bytes(tricky_items, [], {"project_name": "SafeApp"})
        assert manifest["file_count"] > 0
        with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
            for name in zf.namelist():
                assert ".." not in name
                assert not name.startswith("/")
                assert "\\" not in name

    def test_filter_items_empty_stack_packs_falls_back_to_target_stack(self) -> None:
        items, _projects = _sample_catalog()

        # Khi DTO mặc định truyền stack_packs=[] kèm target_stack='python-dash-mantine',
        # bộ lọc phải tự khớp các mục STACK_PACK của python-dash-mantine.
        filtered = filter_items_for_export(
            items,
            {
                "include_tiers": ["UNIVERSAL", "STACK_PACK"],
                "stack_packs": [],
                "target_stack": "python-dash-mantine",
                "include_screen_blueprints": False,
            },
        )
        codes = {it["code"] for it in filtered}
        assert "STACK_DASH_MANTINE_UI" in codes
        assert "STACK_NEXTJS_APP_ROUTER" not in codes
        assert "RULE_SECURITY_RBAC" in codes
        assert "SKILL_LAM_TASK" in codes

    def test_duplicate_skill_slug_uses_parent_dir_suffix_not_skill_2_md(self) -> None:
        dup_skills: list[dict[str, Any]] = [
            {
                "code": "SKILL_DUP_FLOW",
                "project_code": "GLOBAL",
                "title": "Kỹ năng trùng slug 1",
                "category": "AGENT_SKILL",
                "scope_tier": "UNIVERSAL",
                "stack_pack_code": None,
                "archetype_code": None,
                "summary": "Bản kỹ năng thứ nhất",
                "content_md": "Nội dung kỹ năng 1.",
                "prompt_core_md": "",
                "business_pitfalls": [],
                "tech_pitfalls": [],
                "meta": {},
                "source_ref": "",
                "item_version": 1,
            },
            {
                "code": "SKILL-DUP-FLOW",
                "project_code": "RECONHUB",
                "title": "Kỹ năng trùng slug 2",
                "category": "AGENT_SKILL",
                "scope_tier": "UNIVERSAL",
                "stack_pack_code": None,
                "archetype_code": None,
                "summary": "Bản kỹ năng thứ hai",
                "content_md": "Nội dung kỹ năng 2.",
                "prompt_core_md": "",
                "business_pitfalls": [],
                "tech_pitfalls": [],
                "meta": {},
                "source_ref": "",
                "item_version": 1,
            },
        ]
        files = compile_starter_kit_files(
            dup_skills,
            [],
            {
                "project_name": "SkillTest",
                "ai_targets": ["antigravity"],
                "include_tiers": ["UNIVERSAL"],
                "include_explorer_html": False,
                "include_scaffold": False,
            },
        )
        assert ".agents/skills/skill-dup-flow/SKILL.md" in files
        assert ".agents/skills/skill-dup-flow-2/SKILL.md" in files
        assert not any(path.endswith("SKILL-2.md") for path in files)

    def test_kb_explorer_substitute_vars_blocks_prototype_properties(self) -> None:
        proto_item: dict[str, Any] = {
            "code": "PROTO_GUARD_01",
            "project_code": "GLOBAL",
            "title": "Kiểm tra prototype lookup",
            "category": "PROMPT_TEMPLATE",
            "scope_tier": "UNIVERSAL",
            "stack_pack_code": None,
            "archetype_code": None,
            "summary": "Chặn tra cứu thuộc tính Object.prototype",
            "content_md": "Kiểm tra biến {{constructor}} và {{toString}} cho {{project_name}}.",
            "prompt_core_md": "Prompt {{constructor}} | {{toString}} | {{project_name}}",
            "business_pitfalls": [],
            "tech_pitfalls": [],
            "meta": {},
            "source_ref": "",
            "item_version": 1,
        }
        html_out = build_kb_explorer_html(
            [proto_item],
            project_name="DemoApp",
            default_stack="python-dash-mantine",
        )
        assert "Object.prototype.hasOwnProperty.call(vars, key)" in html_out

        node_bin = shutil.which("node")
        if node_bin is not None:
            fn_match = re.search(
                r"(var VAR_RE = .*?function substituteVars\(text, vars\) \{.*?\n  \})",
                html_out,
                re.DOTALL,
            )
            assert fn_match is not None
            js_snippet = (
                fn_match.group(1)
                + "\nconsole.log(substituteVars('{{constructor}} {{toString}} {{project_name}}', "
                "{project_name: 'DemoApp'}));"
            )
            proc = subprocess.run(
                [node_bin, "-e", js_snippet],
                check=True,
                capture_output=True,
                text=True,
            )
            rendered = proc.stdout.strip()
            assert "native code" not in rendered.lower()
            assert rendered == "{{constructor}} {{toString}} DemoApp"


def _sample_deep_anatomy() -> dict[str, Any]:
    """Hợp đồng 5 khối Deep Screen Anatomy mẫu đầy đủ theo Task 1000."""
    return {
        "layout_and_components": {
            "regions": ["header", "toolbar", "master_grid", "detail_panel"],
            "toolbar_groups": [
                ["btn-sync", "btn-new"],
                ["btn-export", "btn-import"],
            ],
            "filters": [
                {"id": "filter-search", "kind": "TextInput", "label": "Tìm kiếm"},
                {"id": "filter-status", "kind": "Select", "label": "Trạng thái"},
            ],
            "tabs": [
                {"value": "overview", "label": "Tổng quan"},
                {"value": "prompt", "label": "Biên dịch Prompt"},
            ],
            "grids": [
                {
                    "id": "kb-master-grid",
                    "engine": "Tabulator",
                    "columns": ["code", "title", "category", "scope_tier", "item_version"],
                }
            ],
            "modals_and_drawers": [
                {
                    "id": "modal-export",
                    "kind": "Modal",
                    "title": "Đóng gói Starter Kit",
                    "fields": ["export_mode", "target_stack", "db_dialect"],
                    "actions": ["btn-download-zip", "btn-cancel"],
                }
            ],
            "form_fields": [
                {
                    "id": "project_name",
                    "widget": "TextInput",
                    "label": "Tên dự án đích",
                    "validation": "Bắt buộc, tối đa 200 ký tự",
                }
            ],
        },
        "interaction_matrix": [
            {
                "callback_fn": "on_approve_workflow",
                "kind": "callback",
                "triggers": ["btn-approve.n_clicks"],
                "states": ["active-item-store.data", "row-version-input.value"],
                "service_calls": ["app.services.approval.approve_step"],
                "outputs": ["detail-status-badge.children", "toast-container.children"],
                "side_effects": ["Cập nhật trạng thái DB", "Ghi RECON_AUDIT_LOG"],
            }
        ],
        "api_rbac_audit_contract": {
            "menu_codes": ["approval_workflows"],
            "allowed_roles": ["ADMIN", "TEMPLATE_OWNER"],
            "write_guard": "Chặn actor_id == created_by và kiểm tra expected_row_version tại tầng Service.",
            "dtos": [
                {
                    "name": "ApprovalStepActionDTO",
                    "module": "app.schemas.approval",
                    "fields": [
                        {"name": "workflow_id", "type": "int", "constraints": "ge=1"},
                        {"name": "expected_row_version", "type": "int", "constraints": "ge=1"},
                    ],
                }
            ],
            "service_functions": [
                {
                    "name": "approve_step",
                    "module": "app.services.approval",
                    "decorators": ["@service", "@requires_menu('approval_workflows')"],
                    "writes_audit": True,
                    "audit_entities": ["RECON_APPROVAL_WORKFLOW", "RECON_APPROVAL_STEP"],
                }
            ],
            "audit_entities": ["RECON_APPROVAL_WORKFLOW", "RECON_APPROVAL_STEP"],
        },
        "database_schema": [
            {
                "table_name": "RECON_APPROVAL_WORKFLOW",
                "domain": "Quản trị quy trình",
                "description": "Bảng lưu cấu hình quy trình phê duyệt nhiều bước",
                "primary_key": ["ID"],
                "columns": [
                    {
                        "name": "ID",
                        "type": "INTEGER",
                        "nullable": False,
                        "primary_key": True,
                        "unique": False,
                        "default": None,
                        "foreign_key": None,
                    },
                    {
                        "name": "STATUS",
                        "type": "VARCHAR(30)",
                        "nullable": False,
                        "primary_key": False,
                        "unique": False,
                        "default": "DRAFT",
                        "foreign_key": None,
                    },
                    {
                        "name": "TEMPLATE_ID",
                        "type": "INTEGER",
                        "nullable": True,
                        "primary_key": False,
                        "unique": False,
                        "default": None,
                        "foreign_key": "RECON_TEMPLATE.ID",
                    },
                ],
                "foreign_keys": [
                    {
                        "column": "TEMPLATE_ID",
                        "references_table": "RECON_TEMPLATE",
                        "references_column": "ID",
                        "constraint_name": "fk_wf_template",
                        "on_delete": "SET NULL",
                    }
                ],
                "indexes": [
                    {"name": "ix_wf_status", "columns": ["STATUS"], "unique": False}
                ],
                "check_constraints": [
                    {"name": "ck_wf_status", "sqltext": "STATUS IN ('DRAFT', 'PENDING', 'APPROVED')"}
                ],
            }
        ],
        "state_machine": {
            "entity": "RECON_APPROVAL_WORKFLOW",
            "states": ["DRAFT", "PENDING", "APPROVED", "REJECTED"],
            "transitions": [
                {
                    "from_state": "DRAFT",
                    "event": "SUBMIT",
                    "to_state": "PENDING",
                    "guard": "Có ít nhất 1 bước phê duyệt hợp lệ",
                },
                {
                    "from_state": "PENDING",
                    "event": "APPROVE",
                    "to_state": "APPROVED",
                    "guard": "actor_id != created_by",
                },
            ],
            "mermaid": "stateDiagram-v2\n    DRAFT --> PENDING: SUBMIT\n    PENDING --> APPROVED: APPROVE",
        },
    }


class TestDeepBlueprintAndDualModeExport:
    def test_compile_prompt_embeds_5_deep_anatomy_blocks_across_all_stacks(self) -> None:
        item = _sample_blueprint_item()
        assert compile_prompt(item)["has_deep_anatomy"] is False
        assert format_deep_anatomy_markdown(None) == ""
        assert format_deep_anatomy_markdown({}) == ""

        item["meta"]["deep_anatomy"] = _sample_deep_anatomy()
        variables = {"project_name": "FinCore", "entity_name": "Phiếu đối soát"}

        res_dash = compile_prompt(item, target_stack="python-dash-mantine", variables=variables)
        res_next = compile_prompt(item, target_stack="nextjs-ts-tailwind", variables=variables)
        res_dotnet = compile_prompt(
            item, target_stack="angular-dotnet-sqlserver", variables=variables
        )

        for res in (res_dash, res_next, res_dotnet):
            assert res["has_deep_anatomy"] is True
            md = res["prompt_md"]
            assert "## 3. Giải phẫu Màn hình Sâu (Deep Screen Anatomy — Độc lập Ngôn ngữ)" in md
            assert "### 3.1 Sơ đồ Bố cục & Danh mục Component" in md
            assert "### 3.2 Ma trận Sự kiện & Luồng Tương tác" in md
            assert "### 3.3 Hợp đồng DTO / API, Phân quyền RBAC & Audit Log" in md
            assert "### 3.4 Schema CSDL Chi tiết của Màn hình" in md
            assert "### 3.5 Sơ đồ Chuyển Trạng thái (State Machine)" in md
            assert "`btn-sync`, `btn-new` | `btn-export`, `btn-import`" in md
            assert "`on_approve_workflow`" in md
            assert "ApprovalStepActionDTO" in md
            assert "RECON_APPROVAL_WORKFLOW" in md
            assert "stateDiagram-v2" in md
            assert "E2E-001" in md
            assert "scrollTop > 0" in md
            assert "scrollLeft > 0" in md
            # Đảm bảo Phần 3 đứng sau Phần 2 và trước Cảnh báo Lỗi Nghiệp vụ
            idx_sec2 = md.index("## 2. Khung Kiến trúc")
            idx_sec3 = md.index("## 3. Giải phẫu Màn hình Sâu")
            idx_biz = md.index(BUSINESS_PITFALLS_HEADING)
            assert idx_sec2 < idx_sec3 < idx_biz

    def test_kb_explorer_html_deep_anatomy_node_check_and_xss_safe(
        self, tmp_path: Path
    ) -> None:
        item = _sample_blueprint_item()
        anatomy = _sample_deep_anatomy()
        # Nhúng payload XSS vào bên trong deep_anatomy để kiểm chứng thoát HTML an toàn
        anatomy["layout_and_components"]["modals_and_drawers"][0]["title"] = (
            "</script><script>alert('anatomy-xss')</script>"
        )
        item["meta"]["deep_anatomy"] = anatomy

        html_out = build_kb_explorer_html(
            [item],
            project_name="BlueprintExplorer",
            default_stack="nextjs-ts-tailwind",
        )

        assert "http://" not in html_out.lower()
        assert "https://" not in html_out.lower()
        assert "<script src=" not in html_out.lower()
        assert "<link " not in html_out.lower()
        assert ".innerhtml" not in html_out.lower()
        assert ".outerhtml" not in html_out.lower()
        assert "document.write" not in html_out.lower()
        assert "insertadjacenthtml" not in html_out.lower()
        assert "</script><script>alert('anatomy-xss')" not in html_out

        # Giải mã JSON nhúng phải bảo toàn nguyên vẹn deep_anatomy
        match = re.search(
            r'<script type="application/json" id="kb-data">(.*?)</script>',
            html_out,
            re.DOTALL,
        )
        assert match is not None
        parsed = json.loads(match.group(1))
        assert parsed["items"][0]["meta"]["deep_anatomy"]["state_machine"]["entity"] == "RECON_APPROVAL_WORKFLOW"

        # Kiểm tra cú pháp JS inline bằng `node --check` và chạy thử `compilePromptJs`
        script_blocks = re.findall(r"<script>(.*?)</script>", html_out, re.DOTALL)
        assert len(script_blocks) == 1
        inline_js = script_blocks[0]

        node_bin = shutil.which("node")
        if node_bin is not None:
            js_file = tmp_path / "kb_explorer_check.js"
            js_file.write_text(inline_js, encoding="utf-8")
            subprocess.run([node_bin, "--check", str(js_file)], check=True)

            # Kiểm chứng formatDeepAnatomyJs thực thi thật bằng Node.js
            fn_match = re.search(
                r"(function joinTokens\(.*?\n  function formatDeepAnatomyJs\(anatomy\) \{.*?\n  \})",
                inline_js,
                re.DOTALL,
            )
            assert fn_match is not None
            js_probe = (
                fn_match.group(1)
                + "\nconst a = "
                + json.dumps(_sample_deep_anatomy(), ensure_ascii=False)
                + ";\nconsole.log(formatDeepAnatomyJs(a));"
            )
            proc = subprocess.run(
                [node_bin, "-e", js_probe],
                check=True,
                capture_output=True,
                text=True,
            )
            assert "### 3.1" in proc.stdout
            assert "### 3.5" in proc.stdout
            assert "RECON_APPROVAL_WORKFLOW" in proc.stdout
            assert "stateDiagram-v2" in proc.stdout

    def test_new_project_mode_scaffold_and_no_living_doc_leak(self) -> None:
        items, projects = _sample_catalog()
        items.append(
            {
                "code": "LIVING_DOC_PRD",
                "project_code": "RECONHUB",
                "title": "PRD Sống ReconHub",
                "category": "PRD_SPEC_ADR",
                "scope_tier": "PROJECT_LOCAL",
                "stack_pack_code": None,
                "archetype_code": None,
                "summary": "Tài liệu sống đặc thù ReconHub",
                "content_md": "RECONHUB_LIVING_DOC_DO_NOT_LEAK_NEW_PROJECT",
                "prompt_core_md": "",
                "business_pitfalls": [],
                "tech_pitfalls": [],
                "meta": {"is_living_doc": True, "doc_path": "docs/PRD.md"},
                "source_ref": "docs/PRD.md",
                "item_version": 1,
            }
        )

        # Ngay cả khi truyền include_tiers=["UNIVERSAL", "STACK_PACK", "PROJECT_LOCAL"] ở chế độ NEW_PROJECT,
        # tài liệu sống is_living_doc của RECONHUB tuyệt đối KHÔNG được rò rỉ!
        filtered = filter_items_for_export(
            items,
            {
                "export_mode": "NEW_PROJECT",
                "include_tiers": ["UNIVERSAL", "STACK_PACK", "PROJECT_LOCAL"],
                "stack_packs": ["nextjs-ts-tailwind"],
                "include_screen_blueprints": False,
            },
        )
        assert "LIVING_DOC_PRD" not in {it["code"] for it in filtered}

        zip_bytes, manifest = build_starter_kit_zip_bytes(
            items,
            projects,
            {
                "export_mode": "NEW_PROJECT",
                "project_name": "FreshCommerce",
                "project_code": "FRESH_COMMERCE",
                "target_stack": "nextjs-ts-tailwind",
                "db_dialect": "PostgreSQL",
                "include_tiers": ["UNIVERSAL", "STACK_PACK", "PROJECT_LOCAL"],
                "stack_packs": ["nextjs-ts-tailwind"],
                "include_screen_blueprints": False,
                "exported_at": "2026-12-11T08:00:00Z",
            },
        )
        assert manifest["export_mode"] == "NEW_PROJECT"

        with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
            names = set(zf.namelist())
            expected_paths = {
                "00_BOOTSTRAP_NEW_PROJECT.md",
                "docs/PRD.template.md",
                "docs/PRD.md",
                "docs/DESIGN_SYSTEM.md",
                "designs/tokens.json",
                "docs/specs/00_overview.md",
                "docs/specs/01_architecture_adr.md",
                "docs/specs/02_database_schema.md",
                "docs/specs/03_domain_engine_rules.md",
                "docs/specs/04_execution_and_worker.md",
                "docs/specs/05_services_and_pages.md",
                "docs/specs/06_security_and_ops.md",
                "docs/specs/07_test_and_e2e_strategy.md",
                "docs/tasks/README.md",
                "docs/tasks/_template/task.md",
                "docs/tasks/_template/checklist.md",
                "docs/ai-memory/README.md",
                "AGENTS.md",
                "CLAUDE.md",
                ".github/copilot-instructions.md",
                "kb-bundle.json",
                "kb-explorer.html",
                "README_STARTER_KIT.md",
            }
            assert expected_paths.issubset(names)
            assert any(n.startswith(".cursor/rules/") and n.endswith(".mdc") for n in names)
            assert any(n.startswith(".windsurf/rules/") and n.endswith(".md") for n in names)
            assert "system-blueprint/DATABASE_SCHEMA.md" not in names

            bootstrap = zf.read("00_BOOTSTRAP_NEW_PROJECT.md").decode("utf-8")
            assert "Pha 1" in bootstrap
            assert "Pha 2" in bootstrap
            assert "Pha 3" in bootstrap
            assert "Pha 4" in bootstrap
            assert "E2E-001" in bootstrap
            assert "FreshCommerce" in bootstrap

            for fname in names:
                assert "RECONHUB_LIVING_DOC_DO_NOT_LEAK_NEW_PROJECT" not in zf.read(fname).decode("utf-8")

    def test_system_blueprint_mode_exports_94_tables_living_docs_and_deep_screens(self) -> None:
        items, projects = _sample_catalog()
        bp = next(it for it in items if it["code"] == "SCR_APPROVAL_WORKFLOW")
        bp["meta"]["deep_anatomy"] = _sample_deep_anatomy()
        items.append(
            {
                "code": "LIVING_DOC_PRD",
                "project_code": "RECONHUB",
                "title": "PRD Sống Hệ thống",
                "category": "PRD_SPEC_ADR",
                "scope_tier": "PROJECT_LOCAL",
                "stack_pack_code": None,
                "archetype_code": None,
                "summary": "PRD đầy đủ từ repository",
                "content_md": "# PRD Sống\nSECRET_TOKEN_SAMPLE: password=\"supersecret123\" db=postgresql://u:mypass@db:5432/app",
                "prompt_core_md": "",
                "business_pitfalls": [],
                "tech_pitfalls": [],
                "meta": {"is_living_doc": True, "doc_path": "docs/PRD.md"},
                "source_ref": "docs/PRD.md",
                "item_version": 1,
            }
        )

        zip_bytes, manifest = build_starter_kit_zip_bytes(
            items,
            projects,
            {
                "export_mode": "SYSTEM_BLUEPRINT",
                "project_name": "ReconHubNext",
                "project_code": "RECONHUB_NEXT",
                "target_stack": "nextjs-ts-tailwind",
                "db_dialect": "PostgreSQL",
                "include_tiers": ["UNIVERSAL", "STACK_PACK"],
                "stack_packs": ["nextjs-ts-tailwind"],
                "include_screen_blueprints": True,
                "exported_at": "2026-12-11T08:00:00Z",
            },
        )
        assert manifest["export_mode"] == "SYSTEM_BLUEPRINT"

        with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
            names = set(zf.namelist())
            for expected in (
                "AGENTS.md",
                "CLAUDE.md",
                ".github/copilot-instructions.md",
                "docs/PRD.md",
                "docs/DESIGN_SYSTEM.md",
                "designs/tokens.json",
                "docs/specs/00_overview.md",
                "docs/specs/01_architecture_adr.md",
                "docs/specs/11_menu_permission_tables.md",
                "system-blueprint/DATABASE_SCHEMA.md",
                "system-blueprint/SCREEN_INTERACTION_MAP.md",
                "screen-blueprints/SCR_APPROVAL_WORKFLOW.md",
                "screen-blueprints/SCR_UNSELECTED_PRIVATE.md",
                "kb-bundle.json",
                "kb-explorer.html",
                "README_SYSTEM_BLUEPRINT.md",
            ):
                assert expected in names

            # Kiểm tra khử secret trong tài liệu sống
            prd_content = zf.read("docs/PRD.md").decode("utf-8")
            assert "supersecret123" not in prd_content
            assert "mypass" not in prd_content

            # Kiểm tra DATABASE_SCHEMA.md chứa đủ 107 bảng thật từ schema-manifest.json
            db_schema_md = zf.read("system-blueprint/DATABASE_SCHEMA.md").decode("utf-8")
            assert "**Tổng số bảng**: 107" in db_schema_md
            assert "`RECON_USER`" in db_schema_md
            assert "`RECON_TEMPLATE`" in db_schema_md
            assert "`RECON_KB_ITEM`" in db_schema_md

            # Kiểm tra SCREEN_INTERACTION_MAP.md & Screen Blueprint chứa 5 khối Deep Anatomy cho stack đích
            imap_md = zf.read("system-blueprint/SCREEN_INTERACTION_MAP.md").decode("utf-8")
            assert "SCR_APPROVAL_WORKFLOW" in imap_md
            assert "flowchart LR" in imap_md

            scr_md = zf.read("screen-blueprints/SCR_APPROVAL_WORKFLOW.md").decode("utf-8")
            assert "Next.js App Router" in scr_md
            assert "## 3. Giải phẫu Màn hình Sâu" in scr_md
            assert "### 3.2 Ma trận Sự kiện & Luồng Tương tác" in scr_md
            assert "stateDiagram-v2" in scr_md

            # Bảo đảm bí mật được khử sạch trên TOÀN BỘ các tệp xuất (cả rule, bundle JSON, explorer HTML)
            for fname in names:
                body = zf.read(fname).decode("utf-8", errors="ignore")
                assert "supersecret123" not in body, f"Lộ password trong {fname}"
                assert "mypass" not in body, f"Lộ db credential trong {fname}"

        # Đưa cả PROJECT_LOCAL vào export để ép item có secret đi qua AI rules + bundle JSON + explorer HTML
        zip_full_bytes, _ = build_starter_kit_zip_bytes(
            items,
            projects,
            {
                "export_mode": "SYSTEM_BLUEPRINT",
                "project_name": "ReconHubNext",
                "project_code": "RECONHUB_NEXT",
                "target_stack": "nextjs-ts-tailwind",
                "db_dialect": "PostgreSQL",
                "include_tiers": ["UNIVERSAL", "STACK_PACK", "PROJECT_LOCAL"],
                "stack_packs": ["nextjs-ts-tailwind"],
                "include_screen_blueprints": True,
                "exported_at": "2026-12-11T08:00:00Z",
            },
        )
        with zipfile.ZipFile(io.BytesIO(zip_full_bytes), mode="r") as zf_full:
            for fname in zf_full.namelist():
                body = zf_full.read(fname).decode("utf-8", errors="ignore")
                assert "supersecret123" not in body, f"Lộ password khi bật PROJECT_LOCAL trong {fname}"
                assert "mypass" not in body, f"Lộ db credential khi bật PROJECT_LOCAL trong {fname}"

    def test_helper_functions_schema_and_interaction_map_standalone(self) -> None:
        db_md = build_database_schema_blueprint_md(
            target_stack="angular-dotnet-sqlserver",
            db_dialect="SQL Server",
        )
        assert "**Tổng số bảng**: 107" in db_md
        assert "SQL Server" in db_md
        assert "`RECON_KB_ITEM`" in db_md

        bp = _sample_blueprint_item()
        bp["meta"]["deep_anatomy"] = _sample_deep_anatomy()
        map_md = build_screen_interaction_map_md(
            [bp],
            target_stack="nextjs-ts-tailwind",
            project_name="DemoPort",
        )
        assert "SCR_APPROVAL_WORKFLOW" in map_md
        assert "on_approve_workflow" in map_md
        assert "flowchart LR" in map_md


class TestTaskArtifactsAndScreenshotsExport:
    def test_compile_prompt_and_filter_task_artifacts_modes(self) -> None:
        from app.engine.kb_cross_ai_exporter import filter_items_for_export, is_task_artifact

        bp = _sample_blueprint_item()
        bp["meta"]["related_tasks"] = [
            {"code": "TASK_05_TEMPLATES", "task_dir": "05-templates", "task_num": 5, "title": "Templates"}
        ]
        bp["meta"]["screenshots"] = [
            {"screen_code": "SCR_APPROVAL_WORKFLOW", "rel_path": "SCR_APPROVAL_WORKFLOW/main.png", "title": "Main"}
        ]
        compiled = compile_prompt(bp)
        assert "task-artifacts/05-templates/{task,plan,decisions,checklist}.md" in compiled["prompt_md"]
        assert "screenshots/SCR_APPROVAL_WORKFLOW/main.png" in compiled["prompt_md"]

        task_item: dict[str, Any] = {
            "code": "TASK_05_TEMPLATES",
            "project_code": "RECONHUB",
            "title": "Task 05 Templates",
            "category": "PRD_SPEC_ADR",
            "scope_tier": "PROJECT_LOCAL",
            "archetype_code": "TASK_ARTIFACT",
            "summary": "Hồ sơ task 05",
            "content_md": "Nội dung task 05",
            "meta": {
                "artifact_kind": "TASK_ARTIFACT",
                "task_dir": "05-templates",
                "task_num": 5,
                "task_files": {"task_md": "# Task 05", "plan_md": "# Plan 05", "decisions_md": "", "checklist_md": ""},
            },
        }
        assert is_task_artifact(task_item) is True
        assert is_task_artifact(bp) is False

        # Chế độ NEW_PROJECT chặn TASK_ARTIFACT kể cả khi bật PROJECT_LOCAL
        new_proj_filtered = filter_items_for_export(
            [bp, task_item],
            {
                "export_mode": "NEW_PROJECT",
                "include_tiers": ["UNIVERSAL", "STACK_PACK", "PROJECT_LOCAL"],
                "include_screen_blueprints": True,
                "selected_project_codes": ["RECONHUB"],
                "include_task_artifacts": True,
            },
        )
        assert all(not is_task_artifact(it) for it in new_proj_filtered)

        # Chế độ SYSTEM_BLUEPRINT giữ TASK_ARTIFACT khi include_task_artifacts=True và bỏ khi False
        sys_with_tasks = filter_items_for_export(
            [bp, task_item],
            {"export_mode": "SYSTEM_BLUEPRINT", "include_task_artifacts": True},
        )
        assert any(it["code"] == "TASK_05_TEMPLATES" for it in sys_with_tasks)

        sys_without_tasks = filter_items_for_export(
            [bp, task_item],
            {"export_mode": "SYSTEM_BLUEPRINT", "include_task_artifacts": False},
        )
        assert all(not is_task_artifact(it) for it in sys_without_tasks)

    def test_system_blueprint_zip_bundles_task_artifacts_screenshots_and_links(
        self, tmp_path: Path
    ) -> None:
        fake_root = tmp_path / "repo"
        (fake_root / "docs").mkdir(parents=True, exist_ok=True)
        (fake_root / "docs" / "PRD.md").write_text("# PRD ReconHub\n", encoding="utf-8")
        (fake_root / "docs" / "DESIGN_SYSTEM.md").write_text("# Design System\n", encoding="utf-8")
        shot_dir = fake_root / "docs" / "ai-playbook" / "screenshots" / "SCR_APPROVAL_WORKFLOW"
        shot_dir.mkdir(parents=True, exist_ok=True)
        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake-png-payload"
        (shot_dir / "main.png").write_bytes(png_bytes)

        bp = _sample_blueprint_item()
        bp["meta"]["deep_anatomy"] = _sample_deep_anatomy()
        bp["meta"]["related_tasks"] = [
            {"code": "TASK_05_TEMPLATES", "task_dir": "05-templates", "task_num": 5, "title": "Task 05"}
        ]
        bp["meta"]["screenshots"] = [
            {
                "screen_code": "SCR_APPROVAL_WORKFLOW",
                "rel_path": "SCR_APPROVAL_WORKFLOW/main.png",
                "filename": "main.png",
                "kind": "SCREEN",
                "title": "Màn hình phê duyệt",
            },
            {
                "screen_code": "SCR_APPROVAL_WORKFLOW",
                "rel_path": "../secret.png",
                "filename": "secret.png",
                "kind": "SCREEN",
                "title": "Path traversal",
            },
        ]

        task_item: dict[str, Any] = {
            "code": "TASK_05_TEMPLATES",
            "project_code": "RECONHUB",
            "title": "Task 05 Templates",
            "category": "PRD_SPEC_ADR",
            "scope_tier": "PROJECT_LOCAL",
            "archetype_code": "TASK_ARTIFACT",
            "summary": "Hồ sơ task 05",
            "content_md": "# Task 05",
            "meta": {
                "artifact_kind": "TASK_ARTIFACT",
                "task_dir": "05-templates",
                "task_num": 5,
                "task_files": {
                    "task_md": "# Task 05\npassword: 'supersecret123'",
                    "plan_md": "# Plan 05",
                    "decisions_md": "# Decisions 05",
                    "checklist_md": "# Checklist 05",
                },
            },
        }
        prd_item: dict[str, Any] = {
            "code": "DOC_RECONHUB_PRD",
            "project_code": "RECONHUB",
            "title": "PRD ReconHub",
            "category": "PRD_SPEC_ADR",
            "scope_tier": "PROJECT_LOCAL",
            "summary": "PRD",
            "content_md": "# PRD ReconHub",
            "meta": {"is_living_doc": True, "is_project_doc": True, "doc_role": "PRD", "doc_path": "docs/PRD.md"},
            "source_ref": "docs/PRD.md",
        }

        zip_bytes, manifest = build_starter_kit_zip_bytes(
            [bp, task_item, prd_item],
            [{"code": "RECONHUB", "name": "ReconHub"}],
            {
                "export_mode": "SYSTEM_BLUEPRINT",
                "project_name": "ReconHubNext",
                "project_code": "RECONHUB",
                "target_stack": "nextjs-ts-tailwind",
                "repo_root": str(fake_root),
                "exported_at": "2026-12-11T08:00:00Z",
            },
        )
        assert "screenshots/SCR_APPROVAL_WORKFLOW/main.png" in manifest["files"]

        with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
            names = set(zf.namelist())
            assert "task-artifacts/05-templates/task.md" in names
            assert "task-artifacts/05-templates/plan.md" in names
            assert "task-artifacts/05-templates/decisions.md" in names
            assert "task-artifacts/05-templates/checklist.md" in names
            assert "screenshots/SCR_APPROVAL_WORKFLOW/main.png" in names
            assert not any("secret.png" in n for n in names)

            assert zf.read("screenshots/SCR_APPROVAL_WORKFLOW/main.png") == png_bytes
            task_md_body = zf.read("task-artifacts/05-templates/task.md").decode("utf-8")
            assert "supersecret123" not in task_md_body

            scr_md = zf.read("screen-blueprints/SCR_APPROVAL_WORKFLOW.md").decode("utf-8")
            assert "../task-artifacts/05-templates/task.md" in scr_md
            assert "../task-artifacts/05-templates/plan.md" in scr_md
            assert "../docs/PRD.md" in scr_md
            assert "../docs/DESIGN_SYSTEM.md" in scr_md
            assert "![Màn hình phê duyệt](../screenshots/SCR_APPROVAL_WORKFLOW/main.png)" in scr_md

            explorer_html = zf.read("kb-explorer.html").decode("utf-8")
            assert "TASK_BY_DIR" in explorer_html
            assert "renderTaskArtifactsCard" in explorer_html
            assert "renderScreenshotsCard" in explorer_html
            assert "openLightbox" in explorer_html
            assert "findProjectQuickDocs" in explorer_html
            assert 'loading = "lazy"' in explorer_html
            assert ".innerhtml" not in explorer_html.lower()
            assert "http://" not in explorer_html.lower()
            assert "https://" not in explorer_html.lower()

        # Tắt include_task_artifacts & include_screenshots -> không xuất 2 thư mục này
        zip_min_bytes, _ = build_starter_kit_zip_bytes(
            [bp, task_item, prd_item],
            [{"code": "RECONHUB", "name": "ReconHub"}],
            {
                "export_mode": "SYSTEM_BLUEPRINT",
                "project_name": "ReconHubNext",
                "project_code": "RECONHUB",
                "target_stack": "nextjs-ts-tailwind",
                "repo_root": str(fake_root),
                "include_task_artifacts": False,
                "include_screenshots": False,
            },
        )
        with zipfile.ZipFile(io.BytesIO(zip_min_bytes), mode="r") as zf_min:
            min_names = zf_min.namelist()
            assert not any(n.startswith("task-artifacts/") for n in min_names)
            assert not any(n.startswith("screenshots/") for n in min_names)
            explorer_no_shots = zf_min.read("kb-explorer.html").decode("utf-8")
            assert "SCR_APPROVAL_WORKFLOW/main.png" not in explorer_no_shots
            scr_no_shots = zf_min.read("screen-blueprints/SCR_APPROVAL_WORKFLOW.md").decode("utf-8")
            assert "../screenshots/" not in scr_no_shots
            assert "../task-artifacts/" not in scr_no_shots

    def test_prefixed_env_secrets_and_sqlalchemy_driver_uris_redacted(self) -> None:
        from app.engine.kb_introspector import find_secret_violations, redact_kb_secrets

        sample = (
            'RECON_SECRET_KEY="RealProdSecretKey987654"\n'
            "FLASK_SECRET_KEY=AnotherRealSecretValue123\n"
            "ORACLE_TEST_SRC_PASSWORD='SuperSecretOraPass!'\n"
            "DB_URL=oracle+oracledb://recon_user:RealOraPass99@10.0.0.15:1521/?service_name=PROD\n"
        )
        violations = find_secret_violations(sample)
        assert len(violations) >= 3
        cleaned = redact_kb_secrets(sample)
        for leak in ("RealProdSecretKey987654", "AnotherRealSecretValue123", "SuperSecretOraPass!", "RealOraPass99"):
            assert leak not in cleaned

