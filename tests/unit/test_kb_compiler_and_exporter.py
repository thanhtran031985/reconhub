"""Unit tests cho Bước 3 (Task 999): Prompt Compiler Đa-Stack & Cross-AI Hybrid Exporter."""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import zipfile
from typing import Any

import pytest

from app.engine.kb_cross_ai_exporter import (
    AI_TARGET_ADAPTERS,
    BUNDLE_SCHEMA_VERSION,
    build_kb_explorer_html,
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
