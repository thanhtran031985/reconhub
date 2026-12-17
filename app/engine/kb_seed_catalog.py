"""Seed Catalog chuẩn cho AI Engineering Playbook & Screen Knowledge Base (Task 999).

Cung cấp dữ liệu khởi tạo thuần dict (không phụ thuộc SQLAlchemy/Dash) gồm:
- 2 dự án hệ thống: `GLOBAL` và `RECONHUB`.
- 8 trụ cột Khung Chuẩn xây dựng dự án bằng AI (`UNIVERSAL` + `STACK_PACK`) và đồng bộ
  trực tiếp các bài học `active` từ `docs/ai-memory/lessons/`.
- 31 Hồ sơ Màn hình Thực chiến (`SCREEN_BLUEPRINT`) bao phủ 100% các trang nghiệp vụ
  của ReconHub (kèm `SCR_AI_PLAYBOOK`, `SCR_AI_ANALYST`, `SCR_OPS_INCIDENTS_WORKFLOW`,
  `SCR_MESSAGE_RELAY`, `SCR_INBOUND_APIS`).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.engine.kb_introspector import (
    build_static_deep_anatomy,
    compute_screen_blueprints_cache_sig,
    extract_all_screen_deep_anatomies,
    match_lessons_for_page,
    redact_kb_secrets,
    sanitize_kb_text,
    scan_agent_rules_and_skills,
    scan_ai_memory_lessons,
    scan_dash_pages,
    scan_living_docs,
    scan_screen_screenshots_manifest,
    scan_task_artifacts,
    strip_kb_emoji,
)

VALID_CATEGORIES: frozenset[str] = frozenset(
    {
        "ARCHITECTURE",
        "PRD_SPEC_ADR",
        "DESIGN_SYSTEM",
        "PROMPT_TEMPLATE",
        "AGENT_RULE",
        "AGENT_SKILL",
        "LESSON_LEARNED",
        "QUALITY_GATE",
        "SCREEN_BLUEPRINT",
    }
)

VALID_SCOPE_TIERS: frozenset[str] = frozenset(
    {
        "UNIVERSAL",
        "STACK_PACK",
        "PROJECT_LOCAL",
    }
)


def _pitfall(title: str, severity: str, detail: str, guard: str) -> dict[str, str]:
    return {
        "title": title,
        "severity": severity,
        "detail": detail,
        "guard": guard,
    }


def _make_item(
    *,
    code: str,
    project_code: str,
    title: str,
    category: str,
    scope_tier: str,
    summary: str,
    content_md: str,
    stack_pack_code: str | None = None,
    archetype_code: str | None = None,
    prompt_core_md: str | None = None,
    business_pitfalls: list[dict[str, str]] | None = None,
    tech_pitfalls: list[dict[str, str]] | None = None,
    meta: dict[str, Any] | None = None,
    source_ref: str | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "project_code": project_code,
        "title": title,
        "category": category,
        "scope_tier": scope_tier,
        "stack_pack_code": stack_pack_code,
        "archetype_code": archetype_code,
        "summary": summary[:450],
        "content_md": content_md.strip(),
        "prompt_core_md": prompt_core_md.strip() if prompt_core_md else None,
        "business_pitfalls": business_pitfalls or [],
        "tech_pitfalls": tech_pitfalls or [],
        "meta": meta or {},
        "source_ref": source_ref,
    }


def _build_screen_prompt(
    *,
    screen_name: str,
    ux_pattern: str,
    goal: str,
    capabilities: list[str],
    data_contract: list[str],
    security_rules: list[str],
) -> str:
    cap_lines = "\n".join(f"- {c}" for c in capabilities)
    data_lines = "\n".join(f"- {d}" for d in data_contract)
    sec_lines = "\n".join(f"- {s}" for s in security_rules)
    return (
        f"# Đặc tả triển khai màn hình: {screen_name}\n\n"
        f"- Dự án đích: `{{{{project_name}}}}`\n"
        f"- Đối tượng nghiệp vụ chính: `{{{{entity_name}}}}`\n"
        f"- Hệ quản trị CSDL: `{{{{db_dialect}}}}`\n"
        f"- Mẫu bố cục UX: `{ux_pattern}`\n\n"
        f"## 1. Mục tiêu nghiệp vụ\n"
        f"{goal}\n\n"
        f"## 2. Yêu cầu chức năng và luồng tương tác\n"
        f"{cap_lines}\n\n"
        f"## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng\n"
        f"{data_lines}\n"
        f"- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), "
        f"Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.\n"
        f"- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.\n\n"
        f"## 4. Phân quyền, Audit và kiểm chứng\n"
        f"{sec_lines}\n"
        f"- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.\n"
        f"- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình."
    )


def build_initial_seed_projects() -> list[dict[str, Any]]:
    """Danh sách dự án mặc định trong kho tri thức."""
    return [
        {
            "code": "GLOBAL",
            "name": "Kho Chuẩn Chung và Stack Packs",
            "tech_stack_summary": "Độc lập ngôn ngữ (UNIVERSAL) + Gói công nghệ gắn/gỡ linh hoạt (STACK_PACK)",
            "description": (
                "Lưu trữ khung phương pháp luận xây dựng phần mềm bằng AI từ A-Z gồm PRD, Spec/ADR, "
                "Kiến trúc 6 tầng, Design Tokens, Prompt 2 pha, Rules/Skills, Quality Gates và Stack Packs."
            ),
            "is_system": True,
        },
        {
            "code": "RECONHUB",
            "name": "ReconHub — Đối soát, Báo cáo, OCR và Quy trình duyệt",
            "tech_stack_summary": "Python 3.12 · Dash 3 · Mantine v8 · Tabulator · Polars · SQLAlchemy Core · SQLite/Oracle",
            "description": (
                "Thư viện Hồ sơ Màn hình Thực chiến (Screen Blueprints) và bài học đúc kết từ 132 task "
                "của ReconHub, sẵn sàng chuyển đổi sang các Tech Stack khác khi khởi tạo dự án mới."
            ),
            "is_system": True,
        },
    ]


def _build_static_framework_items() -> list[dict[str, Any]]:
    """8 Trụ cột Khung Chuẩn xây dựng dự án bằng AI (phần tĩnh cốt lõi)."""
    return [
        # --- 1. PRD / SPEC / ADR ---
        _make_item(
            code="STD_PRD_SCREEN_4STATES",
            project_code="GLOBAL",
            title="Chuẩn viết PRD theo màn hình và 4 trạng thái dữ liệu",
            category="PRD_SPEC_ADR",
            scope_tier="UNIVERSAL",
            summary=(
                "Khuôn PRD theo từng màn hình với ma trận quyền, biên dữ liệu, 4 trạng thái giao diện "
                "và tiêu chí nghiệm thu đo được để AI hiểu chính xác phạm vi ngay từ đầu."
            ),
            content_md=(
                "## Cấu trúc PRD theo màn hình\n"
                "Mỗi màn hình nghiệp vụ trong PRD bắt buộc mô tả đủ 6 mục ngắn gọn:\n"
                "1. **Mục tiêu và đối tượng sử dụng**: Vai trò nào được xem, tạo, sửa, duyệt, xóa.\n"
                "2. **Bố cục và mật độ**: Mẫu giao diện (Master-Detail, Wizard, Split Studio, Analytics Grid), "
                "không cuộn toàn trang ở 1366x768 và 1440x900.\n"
                "3. **4 trạng thái bắt buộc**: Đang tải (Skeleton), Trống (lý do và 1 hành động), "
                "Lỗi (giữ nguyên dữ liệu đang xem kèm nút Thử lại), Có dữ liệu.\n"
                "4. **Biên dữ liệu và quy tắc nghiệp vụ**: Giới hạn ký tự, tiền tệ dùng Decimal, múi giờ rõ ràng, "
                "luật khóa bản ghi đang hoạt động.\n"
                "5. **Ngoài phạm vi (Non-goals)**: Ghi rõ những gì không làm để chặn AI tự vẽ thêm tính năng.\n"
                "6. **Tiêu chí chấp nhận (Acceptance Criteria)**: Dạng checkbox kiểm chứng được bằng test."
            ),
            business_pitfalls=[
                _pitfall(
                    title="PRD mô tả chung chung không có mục Ngoài phạm vi",
                    severity="HIGH",
                    detail="AI có xu hướng tự suy diễn và thêm tính năng ngoài yêu cầu gây phình code và lệch nghiệp vụ.",
                    guard="Luôn có mục Ngoài phạm vi tường minh và ma trận RBAC theo từng hành động.",
                ),
                _pitfall(
                    title="Thiếu mô tả trạng thái lỗi và trạng thái trống",
                    severity="MEDIUM",
                    detail="Khi API lỗi hoặc truy vấn trả 0 dòng, màn hình bị trắng xóa hoặc mất sạch bộ lọc người dùng vừa nhập.",
                    guard="Đặc tả rõ cả 4 trạng thái và yêu cầu giữ nguyên dữ liệu cũ khi reload lỗi.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Tiêu chí nghiệm thu không gắn với kiểm thử tự động",
                    severity="MEDIUM",
                    detail="Khó xác định khi nào task thực sự hoàn tất nếu chỉ đánh giá bằng cảm quan.",
                    guard="Gắn mỗi mục Chấp nhận khi với tên test unit/E2E hoặc lệnh CLI cụ thể.",
                ),
            ],
            meta={"doc_files": ["docs/PRD.md"], "applies_to": "all_projects"},
            source_ref="docs/PRD.md",
        ),
        _make_item(
            code="STD_SPECS_ADR_00_07",
            project_code="GLOBAL",
            title="Bộ Specs và ADR chuẩn 00 đến 07 cho dự án doanh nghiệp",
            category="PRD_SPEC_ADR",
            scope_tier="UNIVERSAL",
            summary=(
                "Tách tài liệu kỹ thuật thành 8 hồ sơ chuyên biệt (Tổng quan, Kiến trúc ADR, Schema DB, "
                "Engine, Luồng chạy, Services-Pages, Bảo mật-Vận hành, UI-Testing) giúp AI nạp đúng ngữ cảnh."
            ),
            content_md=(
                "## Bộ 8 tài liệu Specs nguồn sự thật\n"
                "- `00_overview.md`: Biên giới hệ thống, thuật ngữ nghiệp vụ, danh mục vai trò.\n"
                "- `01_architecture_adr.md`: Quyết định kiến trúc (ADR) kèm lý do chọn và phương án loại bỏ.\n"
                "- `02_database_schema.md`: Sơ đồ bảng, kiểu dữ liệu, ràng buộc duy nhất, chính sách migration.\n"
                "- `03_engine_rules.md`: Thuật toán thuần, chuẩn hóa số/ngày, bảng chân lý trạng thái.\n"
                "- `04_execution_lifecycle.md`: Hàng đợi bất đồng bộ, vòng đời job, chính sách giữ và xóa dữ liệu tạm.\n"
                "- `05_services_pages.md`: Danh mục route, menu code, hợp đồng service và mã lỗi.\n"
                "- `06_security_ops.md`: Xác thực, băm mật khẩu, mã hóa secret, audit log, sao lưu và vận hành.\n"
                "- `07_ui_testing.md`: Quy chuẩn giao diện, golden test, integration test và E2E.\n\n"
                "## Nguyên tắc Progressive Loading\n"
                "Không nhồi toàn bộ specs vào một prompt. Mỗi task chỉ trỏ đúng 1-2 file spec liên quan."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Gộp toàn bộ kiến trúc vào một file đặc tả khổng lồ",
                    severity="MEDIUM",
                    detail="Làm loãng cửa sổ ngữ cảnh của AI và dễ phát sinh mâu thuẫn giữa phần đầu với phần cuối tài liệu.",
                    guard="Chia theo 8 miền trách nhiệm rõ ràng và ghi mọi thay đổi khác spec vào decisions.md.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Schema tài liệu bị lệch so với mã nguồn thực tế",
                    severity="HIGH",
                    detail="AI đọc tài liệu cũ và sinh truy vấn tới cột không còn tồn tại.",
                    guard="Dùng cơ chế introspect tự động sinh manifest schema từ mã nguồn và chặn CI khi lệch.",
                ),
            ],
            meta={"doc_dir": "docs/specs/"},
            source_ref="docs/specs/01_architecture_adr.md",
        ),
        # --- 2. ARCHITECTURE ---
        _make_item(
            code="STD_ARCHITECTURE_6LAYER",
            project_code="GLOBAL",
            title="Kiến trúc phân tầng một chiều 6 lớp và Hợp đồng ServiceResult",
            category="ARCHITECTURE",
            scope_tier="UNIVERSAL",
            summary=(
                "Tách rạch ròi UI/Routes -> Services (Ctx + RBAC + Audit + ServiceResult) -> Pure Engine -> "
                "Repo/DB -> Worker để giữ logic nghiệp vụ kiểm thử được 100% và dễ chuyển đổi Tech Stack."
            ),
            content_md=(
                "## Luồng phụ thuộc một chiều\n"
                "1. **UI / Routes (`app/ui`, `app/routes`)**: Chỉ lấy ngữ cảnh người dùng (`ctx`), validate đầu vào bằng schema, "
                "gọi Service và hiển thị kết quả. Cấm chứa SQL hoặc nghiệp vụ rẽ nhánh phức tạp.\n"
                "2. **Services (`app/services`)**: Điểm vào duy nhất cho nghiệp vụ. Tự kiểm quyền `require_role`/`require_menu`, "
                "mở transaction, gọi Pure Engine + Repo, ghi `AUDIT_LOG` cùng transaction và luôn trả `ServiceResult{ok, data | code, message, details}`.\n"
                "3. **Pure Engine (`app/engine`)**: Hàm thuần nhận dữ liệu/DTO, trả kết quả deterministic. Không đụng DB, không đọc env, không phụ thuộc framework UI.\n"
                "4. **Repository & DB (`app/repo`, `app/db`)**: Cô lập truy vấn SQL và khác biệt dialect (SQLite/Oracle/Postgres) vào một nơi duy nhất.\n"
                "5. **Schemas & Errors (`app/schemas`)**: Hợp đồng DTO bất biến và bảng mã lỗi tập trung.\n"
                "6. **Worker (`worker/`)**: Xử lý mọi tác vụ nặng quá 2 giây qua hàng đợi bền vững trong DB.\n\n"
                "## Khóa lạc quan và Audit\n"
                "Mọi bản ghi cấu hình quan trọng dùng cột `ROW_VERSION` kiểm tra xung đột cập nhật đồng thời, không cho exception kỹ thuật lọt ra giao diện."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Đặt quy tắc nghiệp vụ hoặc kiểm quyền chỉ ở giao diện",
                    severity="HIGH",
                    detail="Người dùng hoặc request API trực tiếp có thể vượt qua nút bị ẩn để sửa/xóa dữ liệu trái phép.",
                    guard="Mọi thao tác ghi phải kiểm quyền server-side ở tầng Service trước khi chạm DB.",
                ),
                _pitfall(
                    title="Ghi Audit Log ở transaction tách rời sau nghiệp vụ",
                    severity="HIGH",
                    detail="Nếu tiến trình dừng đột ngột giữa chừng, dữ liệu đã đổi nhưng mất hoàn toàn dấu vết kiểm toán.",
                    guard="Ghi bản ghi Audit Log trong cùng transaction với thao tác tạo/sửa/xóa chính.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Gọi tác vụ xử lý lâu trực tiếp trong HTTP/UI callback",
                    severity="HIGH",
                    detail="Gây timeout request, khóa worker web và treo giao diện người dùng.",
                    guard="Đẩy mọi tác vụ trên 2 giây sang bảng hàng đợi Worker kèm tiến độ trạng thái.",
                ),
                _pitfall(
                    title="Truy vấn N+1 trong vòng lặp render danh sách",
                    severity="MEDIUM",
                    detail="Hiệu năng sụp đổ khi dữ liệu tăng lên hàng trăm bản ghi hoặc chạy qua VPN.",
                    guard="Gom batch query theo danh sách ID (có chia lô IN) tại Repo trước khi lắp ráp DTO.",
                ),
            ],
            meta={"layers": ["ui", "routes", "services", "engine", "repo", "db", "schemas", "worker"]},
            source_ref="docs/specs/01_architecture_adr.md",
        ),
        # --- 3. DESIGN SYSTEM ---
        _make_item(
            code="STD_DESIGN_TOKENS_CODEGEN",
            project_code="GLOBAL",
            title="Hệ thống Design Tokens đơn nguồn sự thật và Code-gen Sáng/Tối",
            category="DESIGN_SYSTEM",
            scope_tier="UNIVERSAL",
            summary=(
                "Quản lý màu sắc, khoảng cách, bo góc và kích thước bố cục từ một file tokens.json duy nhất "
                "rồi sinh tự động CSS variables và theme framework, tuyệt đối không viết hex/px cứng trong page."
            ),
            content_md=(
                "## Chuỗi sinh mã từ Design Tokens\n"
                "- Nguồn sự thật duy nhất: `designs/tokens.json` (chỉ đọc với AI khi code page).\n"
                "- Sinh tự động `tokens.css` (CSS variables cho cả `:root` và `[data-theme=dark]`), `theme.py` / `tailwind.config` và `DESIGN_SYSTEM.md`.\n"
                "- Quy tắc nghiêm ngặt: cấm màu hex (`#xxxxxx`), cấm `px` cứng lặp lại trong code trang, "
                "cấm dùng emoji trang trí và dấu chấm than trong thông điệp giao diện.\n"
                "- Trạng thái luôn thể hiện bằng bộ ba: màu ngữ nghĩa + icon thống nhất (bộ `lucide:`) + nhãn chữ rõ ràng.\n"
                "- Số liệu tài chính, mã định danh và SQL bắt buộc dùng font monospace và `tabular-nums`."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Chỉ dùng màu sắc để phân biệt trạng thái Khớp và Lệch",
                    severity="MEDIUM",
                    detail="Người dùng mù màu hoặc in đen trắng không phân biệt được trạng thái nghiệp vụ.",
                    guard="Luôn kết hợp Badge màu ngữ nghĩa + icon + văn bản tiếng Việt rõ ràng.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Viết màu nền trắng/xám cứng khiến vỡ hoàn toàn Dark Mode",
                    severity="HIGH",
                    detail="Chữ bị tàng hình hoặc thẻ trắng chói khi người dùng chuyển sang giao diện tối.",
                    guard="Dùng 100% biến CSS từ tokens và bổ sung unit test kiểm tra tự động cấm hex trong page.",
                ),
            ],
            meta={"token_source": "designs/tokens.json", "generated": ["docs/DESIGN_SYSTEM.md", "app/ui/theme.py"]},
            source_ref="docs/DESIGN_SYSTEM.md",
        ),
        _make_item(
            code="STD_FLUENT_COMPACT_RUBRIC6",
            project_code="GLOBAL",
            title="Chuẩn bố cục Fluent Compact Master-Detail và Rubric 6 tiêu chuẩn UI",
            category="DESIGN_SYSTEM",
            scope_tier="UNIVERSAL",
            summary=(
                "Chuẩn mật độ cao cho phần mềm doanh nghiệp trên 1440x900 và 1366x768: 0 cuộn toàn trang, "
                "toolbar 1 hàng gọn, cuộn nội bộ độc lập từng vùng và Rubric 6 tiêu chí nghiệm thu."
            ),
            content_md=(
                "## Khung màn hình chuẩn Fluent Compact\n"
                "1. **Header 1 dòng**: Tiêu đề (`order=4`) + mô tả ngắn cùng hàng, nhóm nút hành động bên phải phân tách bằng dấu `|`.\n"
                "2. **Command Bar 1 dòng**: Ô tìm kiếm, bộ lọc chọn nhanh và nút thao tác phụ trong một khung viền mảnh.\n"
                "3. **Vùng làm việc chính chiếm 100% chiều cao còn lại**: Khóa chiều cao bằng flex/grid `minmax(0, 1fr)`; "
                "bảng Master trái và panel Detail phải cuộn độc lập bên trong.\n"
                "4. **Không sinh Alert diễn giải thừa** cho trạng thái đã thể hiện bằng Badge hoặc nút khóa (`UI-014`).\n\n"
                "## Rubric 6 tiêu chuẩn rà soát giao diện\n"
                "1. Bố cục và 0 cuộn toàn trang ở 1440x900 và 1366x768.\n"
                "2. Nhất quán mật độ control (`xs`/`sm`), căn lề thẳng hàng (`UI-008`).\n"
                "3. Đủ 4 trạng thái dữ liệu và phản hồi tiến trình cho tác vụ lâu (`UI-013`).\n"
                "4. Sáng và Tối tương phản chuẩn, không lộ hex cứng.\n"
                "5. Ngôn ngữ sạch: tiếng Việt có dấu, 0 emoji, 0 dấu chấm than, nhãn ô nhập không nhồi giá trị mẫu (`UI-007`).\n"
                "6. 100% component có action hoạt động thật khi bấm thử trên trình duyệt."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Nhồi nhiều hàng banner và bộ lọc làm mất không gian bảng dữ liệu",
                    severity="MEDIUM",
                    detail="Trên màn hình laptop 1366x768 chỉ còn thấy 2-3 dòng bảng, buộc người dùng phải cuộn liên tục.",
                    guard="Giới hạn Header và Toolbar mỗi vùng tối đa 1 hàng; bỏ các thông báo giải thích trạng thái hiển nhiên.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Dùng grid-template-rows: 1fr không có minmax(0, 1fr)",
                    severity="HIGH",
                    detail="Nội dung dài đẩy bung khung trang tạo thanh cuộn ngoài thay vì cuộn trong card (`UI-010`).",
                    guard="Dùng `minmax(0, 1fr)` kết hợp `min-height: 0` và `overflow-y: auto` trên từng vùng nội bộ.",
                ),
            ],
            meta={"viewports": ["1440x900", "1366x768"], "lessons": ["UI-007", "UI-010", "UI-013", "UI-014"]},
            source_ref=".agents/skills/ra-soat-ui/SKILL.md",
        ),
        # --- 4. PROMPT TEMPLATES (4 mẫu 2 pha) ---
        _make_item(
            code="PROMPT_PHASE1_GENERATE_TASK",
            project_code="GLOBAL",
            title="Mẫu Prompt Pha 1 — GENERATE-TASK-ONLY (Đặc tả và Kế hoạch)",
            category="PROMPT_TEMPLATE",
            scope_tier="UNIVERSAL",
            summary=(
                "Khóa chặt AI ở pha thiết kế: bắt buộc đối chiếu nội bộ + so sánh ưu/nhược điểm Big Tech, "
                "chốt schema/DTO/RBAC và tách bước rõ ràng trước khi sửa bất kỳ dòng code nào."
            ),
            content_md=(
                "## Khi nào dùng Pha 1\n"
                "Dùng trước mọi tính năng mới hoặc thay đổi ảnh hưởng từ 3 file trở lên. "
                "Chế độ `GENERATE-TASK-ONLY` ngăn AI nhảy thẳng vào viết code khi chưa chốt biên dữ liệu và hợp đồng."
            ),
            prompt_core_md=(
                "# CHẾ ĐỘ: GENERATE-TASK-ONLY (CHỈ LẬP ĐẶC TẢ VÀ KẾ HOẠCH — CHƯA SỬA CODE)\n\n"
                "Dự án: `{{project_name}}` | Đối tượng: `{{entity_name}}` | CSDL: `{{db_dialect}}`\n\n"
                "## Yêu cầu đầu ra bắt buộc\n"
                "1. **Tra cứu bài học hiện có**: Đọc kho bài học của dự án và liệt kê các bài học áp dụng.\n"
                "2. **Đối chiếu 2 chiều**:\n"
                "   - Nội bộ: Liệt kê các màn hình, service, helper sẵn có để tái sử dụng.\n"
                "   - Chuẩn ngành / Big Tech: So sánh tối thiểu 2-3 giải pháp tương đương kèm bảng Ưu điểm, Nhược điểm và phần chọn áp dụng.\n"
                "3. **Thiết kế tái sử dụng và chống hardcode**: Chỉ rõ phần tách ra engine/registry dùng chung.\n"
                "4. **Hợp đồng kỹ thuật**: Schema DB + Migration, DTO đầu vào/đầu ra, mã lỗi, ma trận RBAC, bố cục 4 trạng thái.\n"
                "5. **Chia bước thực hiện (3-6 bước)**: Mỗi bước nêu rõ danh sách file, test viết trước (TDD) và lệnh kiểm tra.\n"
                "6. **Dừng lại chờ người dùng phê duyệt kế hoạch** trước khi chuyển sang Pha 2."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Cho AI vừa thiết kế vừa code ngay trong một lượt",
                    severity="HIGH",
                    detail="Dễ dẫn đến sai cấu trúc bảng DB, bỏ sót phân quyền hoặc viết lặp lại helper đã có.",
                    guard="Luôn chạy Pha 1 GENERATE-TASK-ONLY để duyệt kiến trúc trước khi mở Pha 2.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Kế hoạch thiếu danh sách file cụ thể và lệnh kiểm chứng",
                    severity="MEDIUM",
                    detail="Khó kiểm soát phạm vi thay đổi và dễ phát sinh chỉnh sửa lan man ngoài task.",
                    guard="Mỗi bước trong kế hoạch phải liệt kê chính xác file sở hữu và lệnh test tương ứng.",
                ),
            ],
            meta={"variables": ["project_name", "entity_name", "db_dialect"], "phase": "PHASE_1"},
            source_ref=".agents/skills/tao-task/SKILL.md",
        ),
        _make_item(
            code="PROMPT_PHASE2_EXECUTE_STEP",
            project_code="GLOBAL",
            title="Mẫu Prompt Pha 2 — EXECUTE Từng Bước Chuẩn TDD và Review",
            category="PROMPT_TEMPLATE",
            scope_tier="UNIVERSAL",
            summary=(
                "Điều phối AI thực thi từng bước đã duyệt theo kỷ luật TDD (đỏ trước, xanh sau), "
                "tự rà soát ponytail-review, chạy đủ bộ kiểm tra và dừng chờ xác nhận trước khi commit."
            ),
            content_md=(
                "## Kỷ luật thực thi Pha 2\n"
                "Mỗi lượt chỉ làm đúng 1 bước trong `plan.md`, không gộp nhiều bước, không tự ý cài package mới "
                "và không bỏ qua bước tự review logic, an toàn, hiệu năng."
            ),
            prompt_core_md=(
                "# CHẾ ĐỘ: EXECUTE — THỰC THI BƯỚC TIẾP THEO TRONG KẾ HOẠCH ĐÃ DUYỆT\n\n"
                "Dự án: `{{project_name}}` | Đối tượng: `{{entity_name}}` | CSDL: `{{db_dialect}}`\n\n"
                "## Trình tự bắt buộc\n"
                "1. Đọc lại kế hoạch đã duyệt và trạng thái tiến độ hiện tại; không làm lại bước đã hoàn tất.\n"
                "2. **TDD**: Viết test hành vi cho bước hiện tại trước và chạy xác nhận fail đúng lý do.\n"
                "3. Triển khai mã nguồn gọn, tái sử dụng helper sẵn có, kiểm quyền server-side và tuân thủ giới hạn phạm vi bước.\n"
                "4. Chạy bộ kiểm tra của bước (unit test, typecheck, lint, security-check).\n"
                "5. Tự rà soát diff theo thứ tự: Logic -> Bảo mật -> Chịu tải (0 N+1) -> Độ phủ test -> Hiệu năng -> Gọn nhẹ.\n"
                "6. Cập nhật tiến độ, báo cáo ngắn kết quả kiểm tra và dừng chờ lệnh tiếp tục."
            ),
            business_pitfalls=[
                _pitfall(
                    title="AI tự ý mở rộng sang bước sau khi bước hiện tại chưa được nghiệm thu",
                    severity="MEDIUM",
                    detail="Sai sót nhỏ ở schema hoặc hợp đồng DTO lan rộng sang toàn bộ tầng UI.",
                    guard="Bắt buộc chốt kiểm tra và dừng sau mỗi bước để người dùng xác nhận.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Viết test sau để khớp với code lỗi thay vì viết test hành vi trước",
                    severity="HIGH",
                    detail="Test chỉ xác nhận lại bug hiện có thay vì bảo vệ yêu cầu nghiệp vụ.",
                    guard="Viết test theo đặc tả trước khi code và lưu bằng chứng chạy đỏ rồi xanh.",
                ),
            ],
            meta={"variables": ["project_name", "entity_name", "db_dialect"], "phase": "PHASE_2"},
            source_ref=".agents/skills/lam-task/SKILL.md",
        ),
        _make_item(
            code="PROMPT_SYSTEMATIC_DEBUG",
            project_code="GLOBAL",
            title="Mẫu Prompt SYSTEMATIC-DEBUG — Truy nguyên nhân gốc và Regression Guard",
            category="PROMPT_TEMPLATE",
            scope_tier="UNIVERSAL",
            summary=(
                "Chặn thói quen sửa mò triệu chứng: buộc AI tái hiện tối thiểu, chứng minh nguyên nhân gốc, "
                "vá triệt để kèm bài test chặn tái diễn và cập nhật kho bài học."
            ),
            content_md=(
                "## Quy trình 4 bước xử lý lỗi không tầm thường\n"
                "1. Thu thập triệu chứng, log, mã lỗi và tái hiện tối thiểu.\n"
                "2. Xác định nguyên nhân gốc (Root Cause) bằng bằng chứng từ code và test, không phỏng đoán.\n"
                "3. Triển khai bản vá bền vững và viết test hồi quy (regression guard) chứng minh lỗi không thể quay lại.\n"
                "4. Ghi nhận hoặc cập nhật bài học vào kho tri thức nếu lỗi có giá trị phòng tránh cho tương lai."
            ),
            prompt_core_md=(
                "# CHẾ ĐỘ: SYSTEMATIC-DEBUG — TRUY NGUYÊN NHÂN GỐC VÀ CHỐT REGRESSION GUARD\n\n"
                "Dự án: `{{project_name}}` | Phân hệ: `{{entity_name}}` | CSDL: `{{db_dialect}}`\n\n"
                "## Quy tắc bắt buộc\n"
                "1. Không đề xuất sửa code trước khi đọc đầy đủ mã nguồn caller/callee và tái hiện lỗi bằng test.\n"
                "2. Nêu rõ: Triệu chứng -> Đường đi dữ liệu -> Nguyên nhân gốc đã xác minh.\n"
                "3. Viết bài test tái hiện lỗi (phải fail trên code hiện tại).\n"
                "4. Sửa đúng nguyên nhân gốc (không che triệu chứng bằng try/except nuốt lỗi).\n"
                "5. Chạy lại toàn bộ test liên quan + typecheck + lint và đề xuất cập nhật kho bài học nếu cần."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Dùng try/except bắt mọi lỗi để giấu sự cố",
                    severity="HIGH",
                    detail="Làm sai lệch dữ liệu âm thầm và khiến việc điều tra sự cố sản xuất bất khả thi.",
                    guard="Chỉ bắt lỗi dự kiến, ánh xạ sang mã lỗi nghiệp vụ rõ ràng và giữ log kỹ thuật sạch.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Sửa xong lỗi nhưng không thêm regression test",
                    severity="HIGH",
                    detail="Lỗi tương tự tái phát khi người khác hoặc AI sửa tính năng kế bên.",
                    guard="Mọi lỗi mức High bắt buộc có test đơn vị, AST guard hoặc E2E khóa chặt.",
                ),
            ],
            meta={"variables": ["project_name", "entity_name", "db_dialect"], "phase": "DEBUG"},
            source_ref="docs/ai-memory/README.md",
        ),
        _make_item(
            code="PROMPT_REFACTOR_WITH_GUARD",
            project_code="GLOBAL",
            title="Mẫu Prompt REFACTOR-WITH-GUARD — Tái cấu trúc an toàn không vỡ hợp đồng",
            category="PROMPT_TEMPLATE",
            scope_tier="UNIVERSAL",
            summary=(
                "Tách module, gom helper dùng chung và loại bỏ hardcode mà vẫn bảo toàn 100% hành vi "
                "nhờ bộ characterization/golden tests chạy trước và sau tái cấu trúc."
            ),
            content_md=(
                "## Nguyên tắc Refactor an toàn\n"
                "- Không vừa refactor cấu trúc vừa thay đổi hành vi nghiệp vụ trong cùng một bước.\n"
                "- Khóa hành vi hiện tại bằng bộ test đặc trưng trước khi di chuyển hoặc gộp hàm.\n"
                "- Quét toàn bộ caller trên toàn repository để không bỏ sót chữ ký hàm cũ."
            ),
            prompt_core_md=(
                "# CHẾ ĐỘ: REFACTOR-WITH-GUARD — TÁI CẤU TRÚC AN TOÀN\n\n"
                "Dự án: `{{project_name}}` | Module mục tiêu: `{{entity_name}}` | CSDL: `{{db_dialect}}`\n\n"
                "## Trình tự thực hiện\n"
                "1. Quét toàn bộ caller và test đang phụ thuộc vào module mục tiêu.\n"
                "2. Bổ sung test bảo vệ hợp đồng đầu vào/đầu ra nếu vùng code chưa đủ độ phủ.\n"
                "3. Tách logic thuần sang tầng Engine, gom cấu hình lặp vào registry/helper dùng chung, xóa mã chết.\n"
                "4. Không thay đổi hành vi nghiệp vụ ngoài phạm vi yêu cầu.\n"
                "5. Xác minh 100% test cũ và mới xanh, typecheck strict và lint đạt 0 cảnh báo."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Đổi âm thầm mã lỗi hoặc định dạng xuất khi dọn dẹp code",
                    severity="HIGH",
                    detail="Làm hỏng các hệ thống tích hợp hoặc kịch bản kiểm thử phụ thuộc vào mã lỗi cũ.",
                    guard="Giữ nguyên hợp đồng DTO và mã lỗi trừ khi có quyết định thay đổi tường minh.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Tách quá nhiều lớp trừu tượng giả cho trường hợp chỉ dùng 1 lần",
                    severity="MEDIUM",
                    detail="Tăng độ phức tạp đọc hiểu mà không mang lại lợi ích tái sử dụng thực tế.",
                    guard="Chỉ tổng quát hóa khi có từ 2 điểm sử dụng thật hoặc registry mở rộng rõ ràng.",
                ),
            ],
            meta={"variables": ["project_name", "entity_name", "db_dialect"], "phase": "REFACTOR"},
            source_ref=".agents/skills/ponytail-review/SKILL.md",
        ),
        # --- 5. AGENT RULES & STACK PACKS ---
        _make_item(
            code="RULE_CHALLENGE_BEFORE_EDIT",
            project_code="GLOBAL",
            title="Quy tắc phản biện kỹ thuật Challenge-before-Edit (5 Red Flags)",
            category="AGENT_RULE",
            scope_tier="UNIVERSAL",
            summary=(
                "AI không gật đầu mù quáng trước mọi yêu cầu: tự soi 5 nhóm tín hiệu đỏ (Biên dữ liệu, "
                "Toàn vẹn nghiệp vụ, Bảo mật/RBAC, Mật độ UX, Kiến trúc/Hiệu năng) và phản biện ngắn có bằng chứng trước khi sửa."
            ),
            content_md=(
                "## 5 nhóm Tín hiệu Đỏ (Red Flags)\n"
                "Trước khi sửa code theo yêu cầu mới có nguy cơ rủi ro, AI bắt buộc tự kiểm tra:\n"
                "1. **Biên dữ liệu và mở rộng**: Chỉ đẹp với mẫu nhỏ nhưng gãy khi có 5-10 cấp, 100 nghìn dòng hoặc giá trị rỗng.\n"
                "2. **Toàn vẹn nghiệp vụ và tương thích ngược**: Mất Audit Log, phá luồng cũ, mất tương thích đa CSDL, phải hardcode.\n"
                "3. **Bảo mật và phân quyền**: Nới lỏng RBAC/Maker-Checker, cho sửa bản ghi đã khóa/đang bật (`SEC-001`), chỉ chặn ở UI.\n"
                "4. **UX và mật độ màn hình**: Lặp thông tin thừa (`UI-014`), mất chiều cao vùng chính ở 1366x768, tràn ngang.\n"
                "5. **Kiến trúc và hiệu năng**: Vòng lặp callback, phình DOM (`UI-012`), truy vấn N+1, ảnh hưởng component dùng chung.\n\n"
                "## Khung trình bày phản biện (8-12 dòng)\n"
                "Điểm hợp lý -> Kịch bản gãy cụ thể từ code thật -> 1-2 phương án tối ưu hơn -> Chốt hướng trong 1 lượt."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Chiều theo yêu cầu ngắn hạn làm gãy tính nhất quán toàn hệ thống",
                    severity="HIGH",
                    detail="Tạo ra các ngoại lệ hardcode khó bảo trì và phá vỡ quy trình kiểm soát nội bộ.",
                    guard="Phản biện thẳng bằng kịch bản gãy cụ thể; nếu người dùng vẫn chốt thì ghi vào decisions.md.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Phản biện dài dòng cả cho những sửa lỗi nhỏ rõ ràng",
                    severity="MEDIUM",
                    detail="Làm chậm tiến độ công việc một cách không cần thiết.",
                    guard="Chỉ dừng phản biện khi chạm ít nhất 1 trong 5 Red Flags; lỗi nhỏ rõ nguyên nhân thì sửa thẳng.",
                ),
            ],
            meta={"red_flags_count": 5},
            source_ref="AGENTS.md",
        ),
        _make_item(
            code="RULE_SECURITY_BASELINE",
            project_code="GLOBAL",
            title="Quy tắc Bảo mật Cốt lõi cho Ứng dụng Doanh nghiệp Nội bộ",
            category="AGENT_RULE",
            scope_tier="UNIVERSAL",
            summary=(
                "Chuẩn an toàn bắt buộc: mật khẩu argon2id, chống brute-force, phiên HttpOnly + SESSION_VERSION, "
                "mã hóa Fernet cho secret kết nối, kiểm soát upload 50MB + magic bytes và 0 secret trong log/UI."
            ),
            content_md=(
                "## Danh mục kiểm soát bảo mật bắt buộc\n"
                "- **Xác thực**: Băm mật khẩu bằng `argon2id`, khóa tài khoản sau `LOGIN_MAX_FAILS` lần sai, "
                "thông báo lỗi đăng nhập chung không lộ tài khoản tồn tại, tăng `SESSION_VERSION` khi đổi mật khẩu hoặc khóa.\n"
                "- **Phân quyền**: Mọi hành động ghi kiểm tra quyền ở Service (`require_role` / `require_menu`), không tin cờ trạng thái từ client.\n"
                "- **Bí mật kết nối**: Mã hóa bằng khóa đối xứng (Fernet), tuyệt đối không trả secret về UI, Store, log hay Audit.\n"
                "- **Upload tệp**: Giới hạn dung lượng tối đa 50MB, kiểm phần mở rộng kết hợp magic bytes, chống zip bomb và macro.\n"
                "- **SQL nguồn**: Dùng tài khoản chỉ đọc, whitelist định danh cột/bảng, 100% giá trị qua bind param, timeout và giới hạn dòng.\n"
                "- **Cấm đọc trực tiếp file `.env`** trong mã ứng dụng; chỉ nạp qua tầng cấu hình tập trung."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Lộ thông tin tồn tại tài khoản qua thông báo lỗi đăng nhập",
                    severity="HIGH",
                    detail="Kẻ tấn công dò danh sách username hợp lệ dựa trên thông báo Sai mật khẩu khác với Không tìm thấy tài khoản.",
                    guard="Trả duy nhất một thông điệp chung Tên đăng nhập hoặc mật khẩu không đúng.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Lưu mật khẩu Data Source hoặc token vào dcc.Store / localStorage",
                    severity="HIGH",
                    detail="Bị lộ hoàn toàn qua DevTools trình duyệt hoặc lỗi XSS.",
                    guard="Chỉ truyền trạng thái has_password dạng boolean ra client; giữ secret hoàn toàn ở server.",
                ),
            ],
            meta={"globs": ["app/core/**", "app/services/**", "app/routes/**"]},
            source_ref=".agents/rules/security.md",
        ),
        _make_item(
            code="STACK_PYTHON_DASH_MANTINE",
            project_code="GLOBAL",
            title="Stack Pack — Python Dash 3 + Mantine v8 + Tabulator",
            category="AGENT_RULE",
            scope_tier="STACK_PACK",
            stack_pack_code="python-dash-mantine",
            summary=(
                "Gói quy tắc và bài học thực chiến cho stack Dash 3 + dash-mantine-components 2.x + Tabulator: "
                "chặn import chéo page (UI-001), tránh phình layoutHashes (UI-012), chống vòng lặp ALL (UI-015) và khớp modal ID."
            ),
            content_md=(
                "## Ràng buộc đặc thù cho Python Dash + Mantine v8\n"
                "- **Không import chéo giữa các file trong `app/ui/pages/` (`UI-001`)**: Đưa mọi helper/component dùng chung sang `app/ui/components/`.\n"
                "- **Ưu tiên Tabulator (`UI-009`)**: Bảng danh sách lớn dùng Tabulator kết hợp helper dùng chung để không tạo hàng nghìn component Dash (`UI-012`).\n"
                "- **Tránh đụng độ slot Mantine (`CAND-UI-004`)**: Không đặt ID hậu tố `-body` cho container bên trong `dmc.Modal`.\n"
                "- **Callback động an toàn (`CAND-UI-005`, `UI-015`)**: Không trộn Input tĩnh có điều kiện với Input cố định; dùng `ALL` kèm kiểm tra `ctx.triggered` để chặn vòng lặp vô hạn; bảo toàn cờ quyền trên `dcc.Store`.\n"
                "- **Canh giữa inline Switch/Checkbox (`UI-008`)** và khóa cuộn nội bộ bằng `minmax(0, 1fr)` (`UI-010`)."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Mất cờ quyền đọc/ghi trên Store sau khi lưu bản ghi",
                    severity="HIGH",
                    detail="Callback cập nhật Store chỉ trả payload dữ liệu mà quên giữ cờ can_write khiến nút sửa biến mất hoặc mở nhầm.",
                    guard="Luôn hợp nhất cờ quyền từ nguồn server-side vào mọi nhánh cập nhật Store (`UI-015`).",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Render hàng trăm dmc.Menu hoặc hàng nghìn thẻ con trong layout Dash",
                    severity="HIGH",
                    detail="Làm `layoutHashes` của Dash chạy chậm gây treo tab Page Unresponsive (`UI-012`).",
                    guard="Render bảng dữ liệu qua Tabulator/AgGrid và dùng 1 context menu dùng chung thay vì lặp theo dòng.",
                ),
                _pitfall(
                    title="Đặt ID container con bên trong dmc.Modal kết thúc bằng -body",
                    severity="MEDIUM",
                    detail="Trùng ID slot nội bộ của Mantine Modal làm vỡ sự kiện đóng mở (`CAND-UI-004`).",
                    guard="Dùng hậu tố `-content` hoặc `-wrap` thay cho `-body` và chạy AST guard tự động.",
                ),
            ],
            meta={
                "globs": ["app/ui/**", "tests/e2e/**"],
                "lessons": ["UI-001", "UI-006", "UI-008", "UI-009", "UI-010", "UI-011", "UI-012", "UI-015"],
            },
            source_ref=".agents/rules/ui-dash.md",
        ),
        _make_item(
            code="STACK_SQLALCHEMY_SQLITE_ORACLE",
            project_code="GLOBAL",
            title="Stack Pack — SQLAlchemy 2 Core + Alembic Dual-Dialect (SQLite WAL và Oracle)",
            category="AGENT_RULE",
            scope_tier="STACK_PACK",
            stack_pack_code="sqlalchemy-sqlite-oracle",
            summary=(
                "Gói chuẩn CSDL kép SQLite WAL + Oracle Thin: DecimalText/JsonText, tên bảng/cột HOA <= 30 ký tự, "
                "Alembic batch mode, không dùng res.lastrowid, chia lô IN với chunked_ints và tách notify ra sau commit."
            ),
            content_md=(
                "## Quy chuẩn Dual-Dialect SQLite và Oracle\n"
                "- **Định nghĩa một nơi tại `app/db/metadata.py`**: Tên bảng/cột viết HOA, tối đa 30 ký tự để tương thích mọi phiên bản Oracle.\n"
                "- **Kiểu dữ liệu an toàn**: Tiền tệ dùng `DecimalText` (TEXT trên SQLite, `NUMBER(38,4)` trên Oracle); JSON dùng `JsonText` (TEXT / `CLOB IS JSON`); thời gian lưu UTC naive.\n"
                "- **SQLite vận hành bền vững**: Bật `PRAGMA journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=30000`, dùng `BEGIN IMMEDIATE` cho luồng đọc-rồi-ghi.\n"
                "- **Bài học bắt buộc (`DB-002`)**:\n"
                "  1. Không dùng `res.lastrowid` trong migration hoặc repo (trên Oracle trả về chuỗi ROWID gây lỗi ép kiểu `int`).\n"
                "  2. Chia lô mệnh đề `IN (...)` tối đa 900 phần tử bằng `chunked_ints` để tránh lỗi `ORA-01795`.\n"
                "  3. Tách các lời gọi `notify_user` mở kết nối ghi riêng ra NGOÀI khối `eng.begin()` để tránh lỗi `SQLite database is locked`.\n"
                "  4. Trong Alembic `downgrade` với SQLite batch mode, xóa check constraint trước khi xóa cột."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Dùng kiểu float lưu tiền tệ hoặc số lượng kế toán",
                    severity="HIGH",
                    detail="Sai số dấu phẩy động làm lệch tổng tiền khi đối soát số lượng lớn.",
                    guard="Lưu Decimal xuyên suốt từ đọc Excel, tính toán đến CSDL và xuất báo cáo.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Dùng res.lastrowid hoặc danh sách IN vượt quá 1000 phần tử trên Oracle",
                    severity="HIGH",
                    detail="Chạy xanh trên SQLite nhưng sập ngay khi triển khai lên Oracle (`DB-002`).",
                    guard="Dùng `inserted_primary_key` / truy vấn lại theo khóa duy nhất và luôn bọc `IN` bằng `chunked_ints`.",
                ),
                _pitfall(
                    title="Mở transaction ghi phụ bên trong transaction chính trên SQLite",
                    severity="HIGH",
                    detail="Gây khóa chéo `database is locked` khi gửi thông báo trong lúc đang lưu nghiệp vụ.",
                    guard="Gom danh sách sự kiện thông báo trong RAM rồi gọi gửi sau khi transaction chính commit xong.",
                ),
            ],
            meta={"globs": ["app/db/**", "app/repo/**", "migrations/**"], "lessons": ["DB-002", "CAND-DB-001"]},
            source_ref=".agents/rules/database.md",
        ),
        # --- 6. AGENT SKILLS ---
        _make_item(
            code="SKILL_TASK_LIFECYCLE",
            project_code="GLOBAL",
            title="Bộ kỹ năng vòng đời Task: tao-task, lam-task, ra-soat-ui và dong-task",
            category="AGENT_SKILL",
            scope_tier="UNIVERSAL",
            summary=(
                "Chuỗi 4 skill cốt lõi quản trị toàn bộ vòng đời tính năng từ khởi tạo task, lập kế hoạch, "
                "code theo TDD từng bước, rà soát UI theo Rubric đến cổng đóng task nghiêm ngặt."
            ),
            content_md=(
                "## Vòng đời chuẩn của một Task trong `docs/tasks/NN-slug/`\n"
                "1. **`/tao-task`**: Tạo thư mục task từ `_template/` gồm `task.md`, `progress.md`, `decisions.md`, `checklist.md`, "
                "đính kèm bảng đối chiếu nội bộ + Big Tech và cập nhật bảng tổng `docs/tasks/README.md`.\n"
                "2. **`/lam-task`**: Đọc ngữ cảnh, tra cứu `docs/ai-memory/`, lập `plan.md`, thực hiện tuần tự từng bước theo TDD, "
                "tự kiểm tra `ponytail-review`, cập nhật `progress.md`, sinh lại dashboard và dừng chờ xác nhận trước khi commit.\n"
                "3. **`/ra-soat-ui`**: Kiểm tra màn hình đã code ở 2 kích thước (`1440x900`, `1366x768`), 4 trạng thái và Sáng/Tối.\n"
                "4. **`/dong-task`**: Kiểm từng mục Chấp nhận khi, chạy toàn bộ bộ test + static check + `ponytail-review` đạt `Verdict: Ship.` "
                "rồi mới đổi trạng thái hoàn thành."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Sửa trực tiếp task.md để hạ chuẩn thay vì ghi nhận quyết định thay đổi",
                    severity="MEDIUM",
                    detail="Làm mất lịch sử lý do sai khác giữa yêu cầu ban đầu và thực tế triển khai.",
                    guard="Giữ `task.md` bất biến và ghi mọi điều chỉnh kèm lý do vào `decisions.md`.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Quên cập nhật hồ sơ màn hình và schema manifest khi đóng task",
                    severity="MEDIUM",
                    detail="Gây lệch giữa mã nguồn thật với tài liệu Data Model Explorer và Screen Blueprints.",
                    guard="Gắn bước kiểm tra `schema-introspect --check` và `detect_screen_drift` vào quy trình đóng task.",
                ),
            ],
            meta={"skills": ["tao-task", "lam-task", "ra-soat-ui", "dong-task"]},
            source_ref=".agents/skills/lam-task/SKILL.md",
        ),
        _make_item(
            code="SKILL_PONYTAIL_AND_MEMORY",
            project_code="GLOBAL",
            title="Cổng Review Ponytail và Kho Trí nhớ Học tập Dự án (bai-hoc V2)",
            category="AGENT_SKILL",
            scope_tier="UNIVERSAL",
            summary=(
                "Kết hợp `ponytail-review` (đọc cả caller/callee theo 6 trục chất lượng) với kho tri thức "
                "Git-native `docs/ai-memory/` để dự án càng code càng ít lặp lỗi cũ."
            ),
            content_md=(
                "## 6 trục rà soát của `ponytail-review`\n"
                "1. **Đúng logic**: Biên dữ liệu, trạng thái chuyển tiếp, race condition.\n"
                "2. **An toàn**: RBAC server-side, XSS, SQL injection, lộ secret.\n"
                "3. **Chịu tải thực tế**: 0 N+1, chia lô IN, không khóa bảng lâu.\n"
                "4. **Đủ test cho nhánh rủi ro**: Test bao phủ cả nhánh lỗi và phân quyền.\n"
                "5. **Tốc độ**: Không reflection/quét thừa lặp lại.\n"
                "6. **Gọn nhẹ**: Không copy-paste helper, không thêm lớp trừu tượng thừa.\n\n"
                "## Vòng đời kho `bai-hoc` V2 (`docs/ai-memory/`)\n"
                "- Trước khi code: `tra-cuu` theo đường dẫn file và công nghệ, nạp có chọn lọc các bài học `active`.\n"
                "- Sau khi sửa lỗi gốc: kiểm tra trùng bằng `detect_duplicates.py`, ưu tiên thêm regression guard tự động, "
                "chạy `memory-reindex` và `memory-check`."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Ghi bài học dài dòng cảm tính không có bằng chứng tái hiện",
                    severity="MEDIUM",
                    detail="Làm nhiễu kho tri thức khiến AI tuân theo các luật sai hoặc lỗi thời.",
                    guard="Chỉ thăng hạng `active` khi có nguyên nhân gốc xác minh và regression guard tự động.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Chỉ review phần diff mà không đọc caller và callee liên quan",
                    severity="HIGH",
                    detail="Bỏ sót tác dụng phụ khi đổi chữ ký hàm, định dạng trả về hoặc cấu trúc Store.",
                    guard="Bắt buộc đọc đầy đủ ngữ cảnh gọi hàm và đạt `Must fix = 0`, `Should fix = 0` trước khi đóng task.",
                ),
            ],
            meta={"skills": ["ponytail-review", "bai-hoc"]},
            source_ref=".agents/skills/ponytail-review/SKILL.md",
        ),
        # --- 7. QUALITY GATES ---
        _make_item(
            code="GATE_STATIC_AST_SECURITY",
            project_code="GLOBAL",
            title="Cổng kiểm định tĩnh, AST Hygiene Guards và Security Check tự động",
            category="QUALITY_GATE",
            scope_tier="UNIVERSAL",
            summary=(
                "Chuỗi kiểm định tự động chạy trước mọi commit: mypy strict, ruff, security-check, "
                "schema-introspect --check, memory-check và AST guards chặn tái diễn lỗi UI/DB."
            ),
            content_md=(
                "## Bộ lệnh Quality Gate bắt buộc xanh 100%\n"
                "1. **Kiểm kiểu tĩnh**: `uv run poe typecheck` (`mypy --strict`).\n"
                "2. **Lint & Format**: `uv run poe lint` (`ruff check`).\n"
                "3. **Bảo mật tự động**: `uv run poe security-check` (6 nhóm SEC-01..SEC-06: quét secret, cấm đọc `.env`, "
                "kiểm `argon2id`, chống SQL injection, che mật khẩu Data Source, baseline phiên/upload).\n"
                "4. **Đồng bộ Schema**: `uv run poe schema-introspect --check` (bắt buộc 0 drift).\n"
                "5. **Toàn vẹn kho bài học**: `uv run poe memory-check` (schema YAML, link nội bộ, quét secret).\n"
                "6. **AST Hygiene Guards**: Tự động quét mã nguồn UI phát hiện import chéo trang (`UI-001`), "
                "trộn Input tĩnh/động (`CAND-UI-005`), ID `-body` trong Modal (`CAND-UI-004`), màu hex, emoji và dấu chấm than."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Bỏ qua cảnh báo linter hoặc tắt kiểm tra bảo mật để đi nhanh",
                    severity="HIGH",
                    detail="Mở cửa cho lỗi lộ bí mật, SQL injection hoặc lệch schema lọt lên môi trường thật.",
                    guard="Đưa toàn bộ 6 cổng kiểm định vào quy trình đóng task bắt buộc và CI.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Chỉ ghi quy tắc bằng văn bản mà không chuyển thành AST test tự động",
                    severity="MEDIUM",
                    detail="AI vẫn có thể vi phạm quy tắc cũ khi ngữ cảnh dài hoặc ở phiên làm việc mới.",
                    guard="Mỗi lỗi lặp lại từ 2 lần phải được mã hóa thành một unit test quét AST.",
                ),
            ],
            meta={
                "commands": [
                    "uv run poe typecheck",
                    "uv run poe lint",
                    "uv run poe security-check",
                    "uv run poe schema-introspect --check",
                    "uv run poe memory-check",
                ]
            },
            source_ref="scripts/security_check.py",
        ),
        _make_item(
            code="GATE_PLAYWRIGHT_FULL_ACTION_E2E",
            project_code="GLOBAL",
            title="Chuẩn E2E Playwright Bấm đủ 100% Action và Đo Main Thread rAF < 1500 ms",
            category="QUALITY_GATE",
            scope_tier="UNIVERSAL",
            summary=(
                "Kiểm thử trình duyệt thực tế cho mọi màn hình mới: kiểm kê và bấm 100% nút/bộ lọc/menu/modal, "
                "đo phản hồi main thread rAF dưới 1500 ms, xác minh 0 cuộn toàn trang và Sáng/Tối."
            ),
            content_md=(
                "## Kỷ luật E2E Full-Action\n"
                "1. **Kiểm kê 100% component có action** vào `checklist.md`: nút header, ô tìm kiếm, bộ lọc dropdown, "
                "tab, nút trên dòng, mọi mục trong context menu 3 chấm, nút trong Modal/Drawer và EmptyState.\n"
                "2. **Bấm thử toàn bộ trên trình duyệt thật** (Playwright) ở cả `1440x900` và `1366x768`, cả Light và Dark mode.\n"
                "3. **Đo phản hồi Main Thread**: Dùng `requestAnimationFrame` xác nhận UI không bị đóng băng (`< 1500 ms`) "
                "và chờ hết spinner/callback dây chuyền trước khi khẳng định trạng thái.\n"
                "4. **Kiểm chứng cuộn**: `document.documentElement.scrollHeight <= innerHeight`, 0 tràn ngang, "
                "và kiểm chứng thật `scrollTop` của từng vùng cuộn nội bộ (`UI-010`)."
            ),
            business_pitfalls=[
                _pitfall(
                    title="Chỉ mở trang chụp ảnh mà không bấm thử các nút phụ và menu ngữ cảnh",
                    severity="HIGH",
                    detail="Nút xóa, nút xuất file hoặc modal xác nhận bị hỏng âm thầm đến khi người dùng bấm vào.",
                    guard="Lập bảng kiểm kê 100% action và yêu cầu E2E đi qua toàn bộ bảng kiểm kê.",
                ),
            ],
            tech_pitfalls=[
                _pitfall(
                    title="Thoát bài test E2E sớm trước khi chuỗi callback chạy xong",
                    severity="MEDIUM",
                    detail="Bỏ lỡ lỗi treo Page Unresponsive hoặc lỗi hiển thị phát sinh sau phản hồi thứ 2.",
                    guard="Chờ hết `.dash-spinner` và đo `rAF` sau mỗi hành động kích hoạt callback dây chuyền.",
                ),
            ],
            meta={"viewports": ["1440x900", "1366x768"], "raf_budget_ms": 1500},
            source_ref=".agents/rules/ui-dash.md",
        ),
    ]


def _build_lesson_items(
    repo_root: Path | None,
    *,
    scanned_lessons: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Đồng bộ bài học `active` từ `docs/ai-memory/lessons/` hoặc dùng tập nền khi không có repo_root."""
    lessons: Sequence[Mapping[str, Any]] | None = scanned_lessons
    if lessons is None and repo_root is not None and (repo_root / "docs" / "ai-memory" / "lessons").is_dir():
        lessons = scan_ai_memory_lessons(repo_root)

    if lessons:
        items: list[dict[str, Any]] = []
        for lesson in lessons:
            if lesson["status"] != "active":
                continue
            code = "LESSON_" + lesson["id"].replace("-", "_").upper()
            clean_title = sanitize_kb_text(lesson["title"])
            clean_summary = sanitize_kb_text(lesson["summary"])
            clean_content = strip_kb_emoji(
                redact_kb_secrets(str(lesson["content_md"] or clean_summary))
            )
            items.append(
                _make_item(
                    code=code,
                    project_code="GLOBAL",
                    title=f"Bài học {lesson['id']} — {clean_title}",
                    category="LESSON_LEARNED",
                    scope_tier=lesson["scope_tier"],
                    stack_pack_code=lesson["stack_pack_code"],
                    summary=clean_summary,
                    content_md=clean_content,
                    meta={
                        "lesson_id": lesson["id"],
                        "severity": lesson["severity"],
                        "scope_paths": lesson["scope_paths"],
                        "technologies": lesson["technologies"],
                    },
                    source_ref=lesson["source_ref"],
                )
            )
        if items:
            return items

    # Fallback tĩnh khi gọi catalog không truyền repo_root
    return [
        _make_item(
            code="LESSON_API_001",
            project_code="GLOBAL",
            title="Bài học API-001 — Giữ nguyên payload và query REST API theo cấu hình người dùng",
            category="LESSON_LEARNED",
            scope_tier="UNIVERSAL",
            summary="Không tự chèn hoặc ghi đè tham số phân trang page_size vào request REST API do người dùng cấu hình.",
            content_md="Giữ nguyên vẹn payload và tham số truy vấn mà người dùng khai báo khi gọi API đối tác.",
            meta={"lesson_id": "API-001", "severity": "high"},
            source_ref="docs/ai-memory/lessons/API-001-passthrough-user-configured-payload-without-hardcode.md",
        ),
        _make_item(
            code="LESSON_DB_002",
            project_code="GLOBAL",
            title="Bài học DB-002 — Tương thích Oracle/SQLite, chunked_ints và tách notify sau commit",
            category="LESSON_LEARNED",
            scope_tier="STACK_PACK",
            stack_pack_code="sqlalchemy-sqlite-oracle",
            summary="Không dùng res.lastrowid, chia lô IN bằng chunked_ints và tách notify_user ra khỏi transaction chính.",
            content_md="Đảm bảo migration và repo chạy đồng nhất trên cả SQLite WAL và Oracle Thin.",
            meta={"lesson_id": "DB-002", "severity": "high"},
            source_ref="docs/ai-memory/lessons/DB-002-oracle-sqlite-migration-chunked-in-and-post-commit-notify.md",
        ),
        _make_item(
            code="LESSON_SEC_001",
            project_code="GLOBAL",
            title="Bài học SEC-001 — Khóa sửa/xóa cấu hình đang bật ở cả Service và UI",
            category="LESSON_LEARNED",
            scope_tier="UNIVERSAL",
            summary="Mọi cấu hình đang ở trạng thái hoạt động phải bị chặn sửa/xóa ở cả tầng Service lẫn UI.",
            content_md="Thực thi khóa chỉnh sửa/xóa bản ghi đang kích hoạt tại tầng Service và phản ánh rõ trên UI.",
            meta={"lesson_id": "SEC-001", "severity": "high"},
            source_ref="docs/ai-memory/lessons/SEC-001-lock-active-config-mutations-and-safe-integrity-checks.md",
        ),
        _make_item(
            code="LESSON_UI_014",
            project_code="GLOBAL",
            title="Bài học UI-014 — Bỏ Alert diễn giải thừa và gom nút thao tác cùng 1 hàng toolbar",
            category="LESSON_LEARNED",
            scope_tier="UNIVERSAL",
            summary="Không hiển thị banner diễn giải trạng thái đã có Badge và gom toàn bộ nút hành động lên một hàng.",
            content_md="Giữ mật độ Fluent Compact gọn gàng, loại bỏ dải Alert thừa chiếm chiều cao vùng làm việc.",
            meta={"lesson_id": "UI-014", "severity": "medium"},
            source_ref="docs/ai-memory/lessons/UI-014-avoid-redundant-status-alerts-and-unify-toolbar-row.md",
        ),
        _make_item(
            code="LESSON_UI_015",
            project_code="GLOBAL",
            title="Bài học UI-015 — Chống vòng lặp Pattern-Matching ALL và giữ cờ quyền trên Store",
            category="LESSON_LEARNED",
            scope_tier="STACK_PACK",
            stack_pack_code="python-dash-mantine",
            summary="Kiểm soát vòng lặp vô hạn với Input ALL, giữ nguyên cờ phân quyền trên Store và tránh re-render thừa.",
            content_md="Kiểm tra chặt trigger trong callback ALL và bảo toàn cờ quyền trên Store ở mọi nhánh cập nhật.",
            meta={"lesson_id": "UI-015", "severity": "high"},
            source_ref="docs/ai-memory/lessons/UI-015-prevent-pattern-matching-loop-and-preserve-store-flags.md",
        ),
    ]


def _build_living_doc_items(
    repo_root: Path | None,
    *,
    scanned_docs: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Đồng bộ bộ Tài liệu Sống (`docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/*.md`)."""
    docs: Sequence[Mapping[str, Any]] | None = scanned_docs
    if docs is None and repo_root is not None and (repo_root / "docs").is_dir():
        docs = scan_living_docs(repo_root)
    if not docs:
        return []

    items: list[dict[str, Any]] = []
    for doc in docs:
        clean_title = sanitize_kb_text(str(doc.get("title") or doc["code"]))
        clean_summary = sanitize_kb_text(str(doc.get("summary") or clean_title))
        clean_content = sanitize_kb_text(str(doc.get("content_md") or clean_summary))
        items.append(
            _make_item(
                code=str(doc["code"]),
                project_code=str(doc.get("project_code") or "RECONHUB"),
                title=clean_title,
                category=str(doc["category"]),
                scope_tier=str(doc.get("scope_tier") or "PROJECT_LOCAL"),
                stack_pack_code=doc.get("stack_pack_code"),
                archetype_code=doc.get("archetype_code"),
                summary=clean_summary,
                content_md=clean_content,
                prompt_core_md=None,
                business_pitfalls=[],
                tech_pitfalls=[],
                meta=dict(doc.get("meta") or {}),
                source_ref=doc.get("source_ref"),
            )
        )
    return items


def _build_project_prompt_items() -> list[dict[str, Any]]:
    """Các mẫu Prompt chuyên biệt của dự án RECONHUB để chuyển đổi hoặc nhân bản màn hình."""
    return [
        _make_item(
            code="PROMPT_RECONHUB_SCREEN_PORT",
            project_code="RECONHUB",
            title="Mẫu Prompt Chuyển đổi Màn hình ReconHub sang Dự án và Tech Stack Mới",
            category="PROMPT_TEMPLATE",
            scope_tier="PROJECT_LOCAL",
            stack_pack_code=None,
            archetype_code="PROJECT_PROMPT",
            summary=(
                "Prompt chuẩn của dự án ReconHub dùng để tái tạo bất kỳ màn hình nghiệp vụ nào sang "
                "dự án đích và Tech Stack mới dựa trên Screen Blueprint, Deep Anatomy và Hồ sơ Task."
            ),
            content_md=(
                "## Mục đích sử dụng\n"
                "Dùng khi cần chuyển đổi một màn hình của `RECONHUB` (ví dụ `SCR_AI_PLAYBOOK`, "
                "`SCR_APPROVAL_WORKFLOWS`, `SCR_OCR_DOCUMENT_STUDIO`) sang dự án mới với Tech Stack khác.\n\n"
                "## Đầu vào bắt buộc khi chạy Prompt\n"
                "1. Hồ sơ màn hình (`SCREEN_BLUEPRINT`) kèm khối `deep_anatomy` 5 phần.\n"
                "2. Danh sách `related_tasks` và nội dung `task.md` / `decisions.md` liên quan.\n"
                "3. Tài liệu nền dự án (`DOC_RECONHUB_PRD`, `DOC_RECONHUB_DESIGN_SYSTEM`, `DOC_SPEC_*`)."
            ),
            prompt_core_md=(
                "# Yêu cầu Chuyển đổi Màn hình Nghiệp vụ từ ReconHub\n\n"
                "- Dự án đích: `{{project_name}}`\n"
                "- Đối tượng nghiệp vụ chính: `{{entity_name}}`\n"
                "- Hệ quản trị CSDL đích: `{{db_dialect}}`\n\n"
                "## Quy trình thực hiện bắt buộc\n"
                "1. Đọc kỹ `SCREEN_BLUEPRINT` và 5 khối `deep_anatomy` (bố cục, ma trận tương tác, "
                "hợp đồng Service/RBAC/Audit, schema CSDL, máy trạng thái).\n"
                "2. Đối chiếu các `TASK_ARTIFACT` liên quan để giữ nguyên biên dữ liệu và quyết định kiến trúc.\n"
                "3. Triển khai theo kiến trúc phân tầng một chiều, đủ 4 trạng thái UI (Đang tải, Trống, Lỗi, Có dữ liệu), "
                "không cuộn toàn trang ở 1440x900 và 1366x768.\n"
                "4. Viết unit test RBAC/Service và kiểm thử E2E xác minh 100 phần trăm thao tác người dùng."
            ),
            meta={"doc_role": "PROMPT", "is_project_doc": True},
            source_ref="app/engine/kb_seed_catalog.py",
        )
    ]


def _build_task_artifact_items(
    repo_root: Path | None,
    *,
    specs: Sequence[Mapping[str, Any]],
    scanned_tasks: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Chuyển đổi các hồ sơ `docs/tasks/NN-slug/` thành danh sách `TASK_ARTIFACT` items."""
    if scanned_tasks is None:
        if repo_root is None or not (repo_root / "docs" / "tasks").is_dir():
            return []
        scanned_tasks = scan_task_artifacts(repo_root, specs)

    items: list[dict[str, Any]] = []
    for raw in scanned_tasks.get("task_items") or []:
        items.append(
            _make_item(
                code=str(raw["code"]),
                project_code=str(raw.get("project_code") or "RECONHUB"),
                title=sanitize_kb_text(str(raw["title"])),
                category=str(raw.get("category") or "PRD_SPEC_ADR"),
                scope_tier=str(raw.get("scope_tier") or "PROJECT_LOCAL"),
                stack_pack_code=raw.get("stack_pack_code"),
                archetype_code=str(raw.get("archetype_code") or "TASK_ARTIFACT"),
                summary=sanitize_kb_text(str(raw["summary"])),
                content_md=sanitize_kb_text(str(raw["content_md"])),
                prompt_core_md=None,
                business_pitfalls=[],
                tech_pitfalls=[],
                meta=dict(raw.get("meta") or {}),
                source_ref=raw.get("source_ref"),
            )
        )
    return items


_DYNAMIC_CODE_SLUG_RE = re.compile(r"[^A-Z0-9]+")


def _dynamic_code_slug(raw: str) -> str:
    return _DYNAMIC_CODE_SLUG_RE.sub("_", (raw or "").strip().upper()).strip("_") or "CUSTOM"


def _ensure_dynamic_summary(raw_desc: str, fallback_title: str) -> str:
    cleaned = sanitize_kb_text(" ".join((raw_desc or "").split()))
    if len(cleaned.strip()) < 15:
        cleaned = sanitize_kb_text(
            f"{fallback_title} — quy chuẩn tự động đồng bộ từ cấu hình AI agent trong repository."
        )
    return cleaned[:450]


def _ensure_dynamic_content(raw_body: str, summary: str) -> str:
    cleaned = sanitize_kb_text(raw_body or "").strip()
    if len(cleaned) < 40:
        cleaned = f"{cleaned}\n\n{summary}".strip() if cleaned else f"## Tóm tắt\n\n{summary}"
    if len(cleaned) < 40:
        cleaned = f"{cleaned}\n\nÁp dụng thống nhất quy chuẩn này khi lập kế hoạch và triển khai mã nguồn."
    return sanitize_kb_text(cleaned)


def _build_dynamic_rule_and_skill_items(
    repo_root: Path | None,
    *,
    static_items: Sequence[Mapping[str, Any]],
    scanned_rules: Sequence[Mapping[str, Any]] | None = None,
    scanned_skills: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Nạp động các rule/skill mới từ `.agents/rules` và `.agents/skills` chưa có trong danh mục tĩnh."""
    if (
        scanned_rules is None
        and scanned_skills is None
        and repo_root is not None
        and (repo_root / ".agents").is_dir()
    ):
        scanned_pair = scan_agent_rules_and_skills(repo_root)
        scanned_rules = scanned_pair.get("rules") or []
        scanned_skills = scanned_pair.get("skills") or []

    if not scanned_rules and not scanned_skills:
        return []

    covered_refs: set[str] = set()
    covered_codes: set[str] = set()
    covered_rules: set[str] = set()
    covered_skills: set[str] = set()

    for it in static_items:
        code = str(it.get("code") or "").strip().upper()
        if code:
            covered_codes.add(code)
        ref = str(it.get("source_ref") or "").strip().replace("\\", "/")
        if ref:
            covered_refs.add(ref)
            if ref.startswith(".agents/rules/") and ref.endswith(".md"):
                covered_rules.add(Path(ref).stem.lower())
            elif ref.startswith(".agents/skills/") and ref.endswith("/SKILL.md"):
                covered_skills.add(Path(ref).parent.name.lower())
        meta = it.get("meta")
        if isinstance(meta, Mapping):
            if meta.get("rule_name"):
                covered_rules.add(str(meta["rule_name"]).strip().lower())
            for r_entry in meta.get("rules") or []:
                if str(r_entry).strip():
                    covered_rules.add(str(r_entry).strip().lower())
            for s_entry in meta.get("skills") or []:
                if str(s_entry).strip():
                    covered_skills.add(str(s_entry).strip().lower())

    dynamic_items: list[dict[str, Any]] = []

    for rule in scanned_rules or []:
        rname = str(rule.get("name") or "").strip()
        rref = str(rule.get("source_ref") or "").strip().replace("\\", "/")
        if not rname or rname.lower() in covered_rules or (rref and rref in covered_refs):
            continue
        scope_tier = str(rule.get("scope_tier") or "UNIVERSAL").strip().upper()
        if scope_tier not in VALID_SCOPE_TIERS:
            scope_tier = "UNIVERSAL"
        stack_pack_code = str(rule.get("stack_pack_code") or "").strip() or None
        if scope_tier != "STACK_PACK":
            stack_pack_code = None
        prefix = "STACK_" if (scope_tier == "STACK_PACK" and stack_pack_code) else "RULE_"
        code = f"{prefix}{_dynamic_code_slug(stack_pack_code or rname)}"
        if code in covered_codes:
            code = f"RULE_{_dynamic_code_slug(rname)}"
        if code in covered_codes:
            continue
        covered_codes.add(code)
        covered_rules.add(rname.lower())
        if rref:
            covered_refs.add(rref)

        raw_desc = str(rule.get("description") or rname).strip()
        short_desc = raw_desc.split(". ")[0].strip()[:120]
        title = sanitize_kb_text(f"Quy tắc Agent ({rname}) — {short_desc}")
        summary = _ensure_dynamic_summary(raw_desc, title)
        content_md = _ensure_dynamic_content(str(rule.get("content_md") or ""), summary)
        dynamic_items.append(
            _make_item(
                code=code,
                project_code="GLOBAL",
                title=title,
                category="AGENT_RULE",
                scope_tier=scope_tier,
                stack_pack_code=stack_pack_code,
                summary=summary,
                content_md=content_md,
                meta={
                    "globs": list(rule.get("globs") or []),
                    "rule_name": rname,
                    "auto_discovered": True,
                },
                source_ref=rref or None,
            )
        )

    for skill in scanned_skills or []:
        sname = str(skill.get("name") or "").strip()
        sref = str(skill.get("source_ref") or "").strip().replace("\\", "/")
        folder_name = Path(sref).parent.name.lower() if sref.endswith("/SKILL.md") else sname.lower()
        if (
            not sname
            or sname.lower() in covered_skills
            or folder_name in covered_skills
            or (sref and sref in covered_refs)
        ):
            continue
        scope_tier = str(skill.get("scope_tier") or "UNIVERSAL").strip().upper()
        if scope_tier not in VALID_SCOPE_TIERS:
            scope_tier = "UNIVERSAL"
        stack_pack_code = str(skill.get("stack_pack_code") or "").strip() or None
        if scope_tier != "STACK_PACK":
            stack_pack_code = None
        code = f"SKILL_{_dynamic_code_slug(sname)}"
        if code in covered_codes:
            continue
        covered_codes.add(code)
        covered_skills.add(sname.lower())
        covered_skills.add(folder_name)
        if sref:
            covered_refs.add(sref)

        raw_desc = str(skill.get("description") or sname).strip()
        short_desc = raw_desc.split(". ")[0].strip()[:120]
        title = sanitize_kb_text(f"Kỹ năng Agent ({sname}) — {short_desc}")
        summary = _ensure_dynamic_summary(raw_desc, title)
        content_md = _ensure_dynamic_content(str(skill.get("content_md") or ""), summary)
        dynamic_items.append(
            _make_item(
                code=code,
                project_code="GLOBAL",
                title=title,
                category="AGENT_SKILL",
                scope_tier=scope_tier,
                stack_pack_code=stack_pack_code,
                summary=summary,
                content_md=content_md,
                meta={
                    "skills": [sname],
                    "auto_discovered": True,
                },
                source_ref=sref or None,
            )
        )

    return dynamic_items


def build_standard_framework_items(
    repo_root: Path | None = None,
    *,
    repo_snapshot: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Trả về toàn bộ mục Khung Chuẩn 8 trụ cột (`GLOBAL`), bài học và Tài liệu Sống (`RECONHUB`)."""
    scanned_lessons: Sequence[Mapping[str, Any]] | None = None
    scanned_docs: Sequence[Mapping[str, Any]] | None = None
    scanned_rules: Sequence[Mapping[str, Any]] | None = None
    scanned_skills: Sequence[Mapping[str, Any]] | None = None
    if repo_snapshot is not None:
        if "lessons" in repo_snapshot:
            scanned_lessons = repo_snapshot["lessons"]
        if "living_docs" in repo_snapshot:
            scanned_docs = repo_snapshot["living_docs"]
        if "rules" in repo_snapshot:
            scanned_rules = repo_snapshot["rules"]
        if "skills" in repo_snapshot:
            scanned_skills = repo_snapshot["skills"]
    static_items = _build_static_framework_items()
    return (
        static_items
        + _build_dynamic_rule_and_skill_items(
            repo_root,
            static_items=static_items,
            scanned_rules=scanned_rules,
            scanned_skills=scanned_skills,
        )
        + _build_project_prompt_items()
        + _build_lesson_items(repo_root, scanned_lessons=scanned_lessons)
        + _build_living_doc_items(repo_root, scanned_docs=scanned_docs)
    )


def _blueprint_specs() -> list[dict[str, Any]]:
    """29 Hồ sơ Màn hình Thực chiến bao phủ 100% trang nghiệp vụ + xác thực của ReconHub."""
    return [
        # 1. Dashboard
        {
            "code": "SCR_DASHBOARD",
            "title": "Dashboard Tổng quan Đối soát và Chỉ số Vận hành",
            "archetype_code": "DASHBOARD_KPI",
            "ux_pattern": "KPI Strip + Recent Runs Grid + Pending Issues Panel",
            "routes": ["/"],
            "page_files": ["app/ui/pages/dashboard.py"],
            "menu_codes": ["dashboard"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR", "VIEWER"],
            "tables": ["RECON_RUN", "RECON_RUN_SUMMARY", "RECON_ISSUE", "RECON_TEMPLATE"],
            "services": ["app.services.dashboard", "app.services.perm"],
            "related_lessons": ["UI-009", "UI-010", "UI-014"],
            "summary": (
                "Trang chủ tổng hợp nhanh số phiên chạy trong kỳ, tỷ lệ khớp, số chênh lệch đang mở "
                "và danh sách phiên đối soát gần nhất theo phạm vi quyền của người dùng."
            ),
            "goal": "Cung cấp góc nhìn điều hành tức thì về chất lượng đối soát và lối tắt tới phiên chạy mới hoặc chênh lệch cần xử lý.",
            "capabilities": [
                "Hiển thị dải KPI tóm tắt (Tổng phiên chạy, Tỷ lệ khớp, Số chênh lệch chưa đóng, Số dòng không hợp lệ) theo bộ lọc khoảng thời gian.",
                "Bảng phiên chạy gần nhất cho phép bấm mở trực tiếp chi tiết kết quả đối soát.",
                "Danh sách chênh lệch ưu tiên cao giúp điều hướng nhanh sang màn xử lý chênh lệch.",
                "Tách hoàn toàn thẻ sức khỏe worker sang màn chuyên biệt để trang chủ gọn trong một khung hình.",
            ],
            "data_contract": [
                "Tổng hợp KPI bằng câu lệnh GROUP BY / COUNT trực tiếp trên bảng tóm tắt, không nạp toàn bộ dòng chi tiết vào RAM.",
                "Số tiền và tỷ lệ phần trăm định dạng chuẩn Việt Nam, dùng font tabular-nums.",
            ],
            "security_rules": [
                "Chỉ hiển thị số liệu trong phạm vi menu và dữ liệu người dùng được phân quyền xem.",
                "Không để lộ thông tin kết nối nguồn DB hay chi tiết lỗi kỹ thuật nội bộ trên thẻ KPI.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Tính tỷ lệ khớp sai khi tổng số dòng bằng 0 hoặc có dòng ngoài khoảng thời gian",
                    severity="HIGH",
                    detail="Chia cho 0 gây lỗi trang hoặc gộp cả dòng Excel ngoài khoảng lọc làm sai lệch KPI.",
                    guard="Tách riêng bộ đếm dòng ngoài khoảng và xử lý mẫu số bằng 0 trả về trạng thái chưa có dữ liệu.",
                ),
                _pitfall(
                    title="Nhầm múi giờ khi gom KPI Hôm nay và 7 ngày gần nhất",
                    severity="MEDIUM",
                    detail="DB lưu UTC nhưng người dùng xem theo giờ Việt Nam (UTC+7) khiến phiên chạy buổi sáng bị nhảy sang ngày hôm trước.",
                    guard="Quy đổi ranh giới ngày từ giờ địa phương sang khoảng UTC trước khi truy vấn DB.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Tính KPI bằng cách nạp toàn bộ RECON_RESULT_ROW lên ứng dụng",
                    severity="HIGH",
                    detail="Gây chậm trang chủ hàng chục giây khi hệ thống tích lũy nhiều phiên đối soát lớn.",
                    guard="Đọc từ bảng tổng hợp RECON_RUN_SUMMARY được tính sẵn khi worker chốt phiên.",
                ),
                _pitfall(
                    title="Đặt nhiều biểu đồ cao làm trang chủ bị cuộn dài ở 1366x768",
                    severity="MEDIUM",
                    detail="Phá vỡ chuẩn Fluent Compact không cuộn toàn trang.",
                    guard="Dùng 1 hàng KPI nhỏ gọn và chia 2 cột cuộn nội bộ cho bảng phiên gần nhất và chênh lệch mở.",
                ),
            ],
        },
        # 2. Templates Catalog + Diagram
        {
            "code": "SCR_TEMPLATES_CATALOG",
            "title": "Quản lý Danh mục Template Đối soát và Sơ đồ Diễn giải",
            "archetype_code": "MASTER_DETAIL_CRUD",
            "ux_pattern": "Master-Detail Catalog + Export/Import JSON + Visual Flow Diagram",
            "routes": ["/templates", "/templates/<template_id>/diagram"],
            "page_files": ["app/ui/pages/templates.py", "app/ui/pages/template_diagram.py"],
            "menu_codes": ["template"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "VIEWER"],
            "tables": ["RECON_TEMPLATE", "RECON_TEMPLATE_VERSION", "RECON_DATA_SOURCE"],
            "services": ["app.services.template", "app.services.template_export_import", "app.services.diagram"],
            "related_lessons": ["SEC-001", "UI-009", "UI-014"],
            "summary": (
                "Danh mục Template đối soát theo phiên bản (DRAFT/ACTIVE/ARCHIVED), hỗ trợ nhân bản, "
                "xuất nhập JSON an toàn giữa các môi trường và xem sơ đồ luồng ánh xạ Excel-DB."
            ),
            "goal": "Quản trị tập trung vòng đời cấu hình đối soát có versioning và cho phép đối chiếu nhanh luồng ánh xạ qua sơ đồ.",
            "capabilities": [
                "Lọc danh sách template theo trạng thái, nguồn dữ liệu và tìm kiếm nhanh theo mã/tên.",
                "Panel chi tiết hiển thị phiên bản hiện hành, danh sách profile đối soát, lịch sử phiên bản và nút chuyển trạng thái.",
                "Xuất/Nhập cấu hình template dưới dạng JSON chuẩn hóa (có kiểm tra schema và không mang theo thông tin bí mật Data Source).",
                "Màn sơ đồ diễn giải trực quan hóa nguồn Excel, phép chuẩn hóa, khóa ghép, nguồn DB và các Measure so sánh.",
            ],
            "data_contract": [
                "Mỗi lần sửa template đã từng chạy phải tạo phiên bản mới, không ghi đè phiên bản gắn với Run DONE.",
                "Nhập JSON template ánh xạ Data Source theo mã logic thay vì ID số nguyên cục bộ.",
            ],
            "security_rules": [
                "VIEWER chỉ được xem danh mục và sơ đồ; chỉ ADMIN và TEMPLATE_OWNER mới được tạo, kích hoạt, lưu trữ hoặc nhập JSON.",
                "Ghi RECON_AUDIT_LOG cho mọi thay đổi trạng thái và nhập cấu hình.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Cho phép sửa đè cấu hình template đang ACTIVE hoặc đã có phiên chạy DONE",
                    severity="HIGH",
                    detail="Làm sai lệch khả năng tái kiểm toán của các phiên đối soát lịch sử.",
                    guard="Khóa chỉnh sửa trực tiếp bản đang bật (`SEC-001`); bắt buộc tạo bản nháp phiên bản kế tiếp.",
                ),
                _pitfall(
                    title="Export template mang theo mật khẩu hoặc chuỗi kết nối thật của Data Source",
                    severity="HIGH",
                    detail="Rò rỉ thông tin đăng nhập CSDL khi chia sẻ file JSON giữa UAT và PROD.",
                    guard="Chỉ xuất mã tham chiếu Data Source và kiểm tra tồn tại khi nhập sang môi trường mới.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Vẽ sơ đồ bằng chuỗi HTML nối tay gây rủi ro XSS khi tên cột chứa ký tự đặc biệt",
                    severity="HIGH",
                    detail="Tên cột Excel hoặc mô tả người dùng nhập có thể chứa thẻ HTML hoặc cú pháp phá vỡ sơ đồ.",
                    guard="Escape toàn bộ nhãn node sơ đồ và dựng bằng cú pháp an toàn từ bộ sinh thuần ở tầng Engine.",
                ),
                _pitfall(
                    title="Tải toàn bộ lịch sử JSON phiên bản cho mọi dòng trong danh sách Master",
                    severity="MEDIUM",
                    detail="Làm nặng payload danh sách template khi có nhiều phiên bản.",
                    guard="Danh sách Master chỉ tải metadata tóm tắt; nạp JSON chi tiết khi chọn 1 template.",
                ),
            ],
        },
        # 3. Template Wizard 5 bước
        {
            "code": "SCR_TEMPLATE_WIZARD",
            "title": "Trình Wizard 5 bước Đăng ký và Cấu hình Template Đối soát",
            "archetype_code": "WIZARD_STEPPER",
            "ux_pattern": "5-Step Horizontal Stepper + Fixed Footer + Dry-Run Preview",
            "routes": ["/templates/new", "/templates/<template_id>/edit"],
            "page_files": ["app/ui/pages/template_wizard.py"],
            "menu_codes": ["template"],
            "roles": ["ADMIN", "TEMPLATE_OWNER"],
            "tables": ["RECON_TEMPLATE", "RECON_TEMPLATE_VERSION", "RECON_DATA_SOURCE"],
            "services": ["app.services.template", "app.services.data_source", "app.services.file_service", "app.services.run_service"],
            "related_lessons": ["UI-007", "UI-011", "UI-015", "SEC-001"],
            "summary": (
                "Trình hướng dẫn 5 bước cấu hình đầu vào Excel, nguồn bảng/view hoặc SQL nâng cao, "
                "ánh xạ trường logic, định nghĩa Profile Group-by/Measure/Sai số và chạy thử Dry-run."
            ),
            "goal": "Giúp Template Owner khai báo chính xác cấu hình đối soát phức tạp theo từng bước có kiểm tra hợp lệ ngay tại chỗ.",
            "capabilities": [
                "Bước 1: Thông tin chung, tải file Excel mẫu để tự phát hiện danh sách sheet và cột.",
                "Bước 2: Chọn Data Source, bảng/view nguồn (quét cột tự động) và cột lọc Từ ngày, Đến ngày, Đơn vị hoặc chế độ SQL nâng cao qua SQL guard.",
                "Bước 3: Ánh xạ cột Excel và cột DB về trường logic kèm kiểu dữ liệu chuẩn hóa (String, Decimal, DateTime).",
                "Bước 4: Cấu hình Profile gồm khóa Group by, Measure SUM/COUNT, quy tắc làm tròn và ngưỡng sai số tuyệt đối/tương đối.",
                "Bước 5: Xem sơ đồ tóm tắt, chạy thử Dry-run trên dữ liệu mẫu và lưu nháp hoặc kích hoạt.",
            ],
            "data_contract": [
                "Giữ toàn bộ cấu hình nháp trong trạng thái có cấu trúc Pydantic TemplateConfig, kiểm tra từng bước trước khi cho chuyển bước.",
                "Hỗ trợ mở ở chế độ tạo mới và chế độ chỉnh sửa phiên bản nháp từ cùng một màn hình.",
            ],
            "security_rules": [
                "Mọi câu SQL tự viết ở chế độ nâng cao phải đi qua SQL guard chỉ cho phép SELECT và kiểm tra bind parameter.",
                "Tên bảng và cột sinh SQL tự động phải đối chiếu whitelist từ catalog DB và được quote.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Cho phép lưu Profile có trường Group by chưa được ánh xạ đủ ở cả Excel và DB",
                    severity="HIGH",
                    detail="Khi chạy đối soát sẽ sinh khóa rỗng hoặc sai lệch toàn bộ dòng dữ liệu.",
                    guard="Validate chéo bắt buộc mọi khóa Group by và Measure đều có nguồn ánh xạ hợp lệ ở cả 2 phía.",
                ),
                _pitfall(
                    title="Quên cấu hình quy tắc làm tròn Decimal trước khi so ngưỡng sai số",
                    severity="HIGH",
                    detail="Số lẻ thập phân 4 chữ số của Oracle lệch với số đã làm tròn 2 chữ số trên Excel gây báo lệch giả.",
                    guard="Ép chọn quy tắc làm tròn ROUND_HALF_UP theo từng Measure và thử ngay ở bước Dry-run.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Trộn callback đóng/mở modal với các nút chỉ hiển thị ở từng bước Stepper",
                    severity="HIGH",
                    detail="Phát sinh ReferenceError khi bước hiện tại chưa render nút của bước khác (`CAND-UI-005`).",
                    guard="Tách riêng callback theo bước hoặc dùng pattern-matching ID (ALL) an toàn.",
                ),
                _pitfall(
                    title="Mất dữ liệu đang nhập ở bước 3 khi bấm Quay lại bước 2",
                    severity="MEDIUM",
                    detail="Do mỗi bước chỉ đọc DOM mà không đồng bộ vào Store trung tâm khi chuyển bước.",
                    guard="Đồng bộ trạng thái nháp vào Store duy nhất sau mỗi thao tác sửa cấu trúc con (`UI-011`).",
                ),
            ],
        },
        # 4. New Run
        {
            "code": "SCR_NEW_RUN",
            "title": "Khởi tạo Phiên Chạy Đối soát và Nạp File Excel / Dataset",
            "archetype_code": "EXECUTION_FORM",
            "ux_pattern": "Compact Execution Form + File/Dataset Source Switch + Progress Indicator",
            "routes": ["/runs/new"],
            "page_files": ["app/ui/pages/new_run.py"],
            "menu_codes": ["run"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR"],
            "tables": ["RECON_RUN", "RECON_RUN_QUEUE", "RECON_FILE", "RECON_TEMPLATE", "RECON_DATASET"],
            "services": ["app.services.run_service", "app.services.file_service", "app.services.dataset"],
            "related_lessons": ["UI-007", "UI-013", "UI-014"],
            "summary": (
                "Màn hình khởi chạy phiên đối soát mới: chọn Template phiên bản ACTIVE, nguồn file Excel tải lên "
                "hoặc Dataset có sẵn, nhập khoảng ngày giờ p_from/p_to (giờ Việt Nam) và đẩy job sang Worker."
            ),
            "goal": "Giúp Operator tạo phiên đối soát chính xác tham số thời gian, đơn vị và theo dõi ngay tiến trình nạp file.",
            "capabilities": [
                "Chọn Template đang ACTIVE và hiển thị tóm tắt nguồn DB, danh sách Profile sẽ chạy.",
                "Hỗ trợ chọn đầu vào từ tệp Excel tải lên (kiểm tra kích thước <= 50MB và định dạng hợp lệ) hoặc chọn từ Kho Dataset nội bộ.",
                "Nhập tham số p_from, p_to đầy đủ đến giây theo giờ Việt Nam (bao gồm cả 2 đầu mút) và bộ lọc Đơn vị.",
                "Gửi job vào hàng đợi RECON_RUN_QUEUE và điều hướng ngay sang trang theo dõi kết quả phiên chạy.",
            ],
            "data_contract": [
                "Khóa chặt phiên bản Template (`TEMPLATE_VERSION_ID`) tại thời điểm tạo Run để kết quả sau này bất biến.",
                "Áp dụng đúng p_from và p_to cho cả phía DB lẫn phía Excel; tuyệt đối không tự lấy min/max ngày trong file.",
            ],
            "security_rules": [
                "Kiểm tra phần mở rộng, magic bytes, dung lượng <= 50MB và chống zip bomb trước khi lưu file tải lên.",
                "Chỉ cho phép tạo Run với vai trò có quyền menu `run` và Template đang ở trạng thái ACTIVE.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Tự động suy khoảng ngày lọc DB từ min/max ngày có trong file Excel",
                    severity="HIGH",
                    detail="Nếu file Excel thiếu hoàn toàn dữ liệu ngày cuối tháng, hệ thống sẽ không kéo ngày đó từ DB và bỏ sót chênh lệch Thiếu trong Excel.",
                    guard="Bắt buộc người dùng nhập p_from và p_to tường minh và áp dụng thống nhất cho cả hai nguồn.",
                ),
                _pitfall(
                    title="Cho phép nạp Excel bằng kiểu tự đoán làm mất số 0 đầu của mã hóa đơn",
                    severity="HIGH",
                    detail="Số hóa đơn dạng 0012345 bị biến thành 12345 dẫn đến báo lệch toàn bộ khóa ghép.",
                    guard="Đọc toàn bộ cột Excel dưới dạng chuỗi trước rồi mới chuẩn hóa theo kiểu khai báo trên Template.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Không có chỉ báo tiến trình khi upload tệp Excel dung lượng lớn",
                    severity="HIGH",
                    detail="Người dùng tưởng nút không ăn và bấm Chạy nhiều lần tạo ra các phiên đối soát trùng lặp (`UI-013`).",
                    guard="Khóa nút gửi, hiển thị tiến trình upload/đẩy hàng đợi và dùng idempotency check ngắn hạn.",
                ),
                _pitfall(
                    title="Nhãn ô nhập tham số chứa ví dụ mẫu làm rối bố cục",
                    severity="MEDIUM",
                    detail="Vi phạm chuẩn nhãn sạch (`UI-007`).",
                    guard="Nhãn chỉ nêu ý nghĩa tham số; định dạng ngày giờ đặt trong placeholder hoặc hướng dẫn ngắn.",
                ),
            ],
        },
        # 5. Run Result
        {
            "code": "SCR_RUN_RESULT",
            "title": "Kết quả Đối soát Chênh lệch, Lọc Trạng thái và Drawer Chi tiết",
            "archetype_code": "ANALYTICS_GRID_DRAWER",
            "ux_pattern": "Summary Pills + Server-Side Infinite Grid + Row Detail Drawer",
            "routes": ["/runs/<run_id>"],
            "page_files": ["app/ui/pages/run_result.py"],
            "menu_codes": ["result"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR", "VIEWER"],
            "tables": ["RECON_RUN", "RECON_RUN_SUMMARY", "RECON_RESULT_ROW", "RECON_RESULT_DIFF", "RECON_INVALID_ROW", "RECON_EXCEL_ROW"],
            "services": ["app.services.run_service", "app.services.issue", "app.services.temp_data"],
            "related_lessons": ["UI-009", "UI-010", "UI-013", "UI-014"],
            "summary": (
                "Màn hình phân tích kết quả đối soát gồm thanh tóm tắt 7 trạng thái, số dòng ngoài khoảng, "
                "lưới kết quả phân trang phía máy chủ, Drawer soi chi tiết từng cột lệch, tạo Issue và xuất Excel."
            ),
            "goal": "Cho phép tra soát nhanh hàng chục nghìn dòng kết quả đối soát, phân biệt rõ nguyên nhân lệch và xuất báo cáo đầy đủ.",
            "capabilities": [
                "Hiển thị thanh trạng thái phiên chạy (QUEUED/RUNNING/DONE/FAILED) tự làm mới đến khi hoàn tất.",
                "Bộ lọc nhanh theo 7 trạng thái đối soát (Khớp, Lệch giá trị, Thiếu DB, Thiếu Excel, Không nhất quán, Trùng khóa, Không hợp lệ) và cảnh báo số dòng Excel ngoài khoảng.",
                "Lưới kết quả tải theo trang (server-side pagination/infinite scroll), tô nổi ô lệch bằng token chuyên dụng.",
                "Drawer chi tiết dòng so sánh từng Measure giữa Excel và DB, xem các dòng gốc nếu dữ liệu tạm chưa bị xóa và tạo Issue xử lý chênh lệch.",
                "Hiển thị rõ mốc thời gian nếu dữ liệu Excel tạm đã được người dùng chủ động xóa trước đó.",
            ],
            "data_contract": [
                "Thứ tự ưu tiên phân loại trạng thái bất biến: Không hợp lệ > Trùng khóa > Không nhất quán > Thiếu DB/Excel > Lệch giá trị > Khớp.",
                "Kết quả và tham số của phiên chạy ở trạng thái DONE là chỉ đọc vĩnh viễn.",
            ],
            "security_rules": [
                "Kiểm tra quyền xem menu `result`; nút tạo Issue và nút xóa dữ liệu tạm chỉ kích hoạt khi có quyền tương ứng ở Service.",
                "Đường dẫn tải file xuất kết quả đi qua route Flask có xác thực phiên đăng nhập.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Ẩn các dòng Excel nằm ngoài khoảng p_from/p_to mà không báo số lượng",
                    severity="HIGH",
                    detail="Tổng số dòng trong file Excel không khớp với tổng dòng kết quả làm kế toán nghi ngờ công cụ làm rơi dữ liệu.",
                    guard="Đếm riêng và hiển thị nổi bật số dòng Excel ngoài khoảng thời gian kèm khả năng kiểm tra.",
                ),
                _pitfall(
                    title="Ghi đè hoặc cho phép sửa kết quả đối soát sau khi phiên chạy đã DONE",
                    severity="HIGH",
                    detail="Phá hủy tính toàn vẹn bằng chứng đối soát khi kiểm toán lại.",
                    guard="Đóng băng toàn bộ bản ghi kết quả DONE; mọi xử lý nghiệp vụ được theo dõi tách biệt qua bảng Issue.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Tải toàn bộ 100.000 dòng kết quả về trình duyệt trong một lần gọi",
                    severity="HIGH",
                    detail="Trình duyệt hết bộ nhớ và treo hoàn toàn giao diện (`UI-012`).",
                    guard="Dùng infinite/server-side pagination theo khối 100-500 dòng kết hợp chỉ mục trên RUN_ID và STATUS.",
                ),
                _pitfall(
                    title="Báo lỗi sập trang khi người dùng mở Drawer xem dòng gốc của Run đã xóa dữ liệu tạm",
                    severity="MEDIUM",
                    detail="Truy vấn RECON_EXCEL_ROW trả rỗng sau khi purge nhưng UI giả định luôn có dữ liệu.",
                    guard="Kiểm tra cờ trạng thái xóa dữ liệu tạm và hiển thị thông điệp rõ Dữ liệu Excel gốc đã xóa lúc nào.",
                ),
            ],
        },
        # 6. Run History & Temp Purge
        {
            "code": "SCR_RUN_HISTORY",
            "title": "Lịch sử Chạy Đối soát và Quản trị Xóa Dữ liệu Tạm",
            "archetype_code": "MASTER_DETAIL_CRUD",
            "ux_pattern": "Filter Toolbar + Runs Grid + Explicit Temp Data Purge Modal",
            "routes": ["/history"],
            "page_files": ["app/ui/pages/history.py"],
            "menu_codes": ["history"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR", "VIEWER"],
            "tables": ["RECON_RUN", "RECON_EXCEL_LOAD", "RECON_EXCEL_ROW", "RECON_FILE", "RECON_PURGE_LOG"],
            "services": ["app.services.run_service", "app.services.temp_data", "app.services.template"],
            "related_lessons": ["DB-002", "UI-009", "UI-013", "UI-014"],
            "summary": (
                "Tra cứu lịch sử toàn bộ phiên đối soát theo template, người chạy, khoảng ngày và trạng thái; "
                "cảnh báo dung lượng dữ liệu tạm và cho phép người dùng chủ động xóa theo lô có xác nhận."
            ),
            "goal": "Cung cấp kho tra cứu lịch sử đối soát minh bạch và cơ chế giải phóng dữ liệu Excel tạm an toàn hoàn toàn do người dùng quyết định.",
            "capabilities": [
                "Lọc lịch sử theo Template, người chạy, trạng thái phiên, trạng thái dữ liệu tạm và khoảng thời gian.",
                "Hiển thị dung lượng dữ liệu tạm đang chiếm và cảnh báo mềm khi vượt ngưỡng cấu hình.",
                "Hỗ trợ xóa dữ liệu Excel tạm cho một phiên hoặc nhiều phiên qua Modal nêu rõ phần bị xóa và phần kết quả được giữ lại.",
                "Yêu cầu gõ chuỗi xác nhận khi xóa hàng loạt và ghi nhận đầy đủ vào RECON_PURGE_LOG và RECON_AUDIT_LOG.",
            ],
            "data_contract": [
                "Dữ liệu tạm KHÔNG bao giờ tự động xóa ngầm; chỉ xóa khi có yêu cầu tường minh từ người dùng hoặc lệnh CLI quản trị.",
                "Xóa theo từng lô nhỏ và giải phóng trang lưu trữ (SQLite incremental_vacuum) sau khi hoàn tất.",
            ],
            "security_rules": [
                "Chỉ ADMIN và vai trò được cấp quyền mới được xóa dữ liệu tạm; kiểm tra quyền tại `temp_data` service.",
                "Mọi lần xóa phải ghi rõ người xóa, thời điểm, số dòng và dung lượng giải phóng vào Audit Log.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Tự động lập lịch xóa ngầm file Excel gốc sau N ngày",
                    severity="HIGH",
                    detail="Vi phạm quy tắc nghiệp vụ cốt lõi: kế toán có thể cần đối chiếu chứng từ gốc sau kỳ quyết toán.",
                    guard="Chỉ hiển thị cảnh báo ngưỡng dung lượng và giữ quyền quyết định xóa hoàn toàn cho người dùng.",
                ),
                _pitfall(
                    title="Xóa nhầm cả bảng kết quả đối soát khi xóa dữ liệu tạm",
                    severity="HIGH",
                    detail="Làm mất lịch sử kết quả đối soát cần lưu giữ lâu dài.",
                    guard="Chỉ xóa RECON_EXCEL_ROW, file upload tạm và cache; giữ nguyên RECON_RUN, RECON_RUN_SUMMARY và RECON_RESULT_ROW.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Xóa hàng trăm nghìn dòng RECON_EXCEL_ROW trong một câu DELETE duy nhất",
                    severity="HIGH",
                    detail="Khóa file SQLite trong thời gian dài hoặc làm đầy undo segment trên Oracle.",
                    guard="Xóa theo từng lô giới hạn kích thước, giải phóng dần và hiển thị chỉ báo tiến trình (`UI-013`).",
                ),
                _pitfall(
                    title="Truy vấn N+1 lấy tên Template và người chạy cho từng dòng lịch sử",
                    severity="MEDIUM",
                    detail="Làm chậm tải trang lịch sử khi có hàng nghìn phiên chạy.",
                    guard="JOIN trực tiếp hoặc gom batch lookup một lần trong repo.",
                ),
            ],
        },
        # 7. Batch Definitions
        {
            "code": "SCR_BATCH_DEFINITIONS",
            "title": "Quản lý và Biên tập Bộ Đối soát Nhiều Template (Batch Definition)",
            "archetype_code": "MASTER_DETAIL_CRUD",
            "ux_pattern": "Catalog Grid + Detail Editor with Ordered Items & Rule Mapping",
            "routes": ["/batches", "/batches/<def_id>"],
            "page_files": ["app/ui/pages/batch_defs.py", "app/ui/pages/batch_def_edit.py"],
            "menu_codes": ["batch_def"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "VIEWER"],
            "tables": ["RECON_BATCH_DEF", "RECON_BATCH_DEF_ITEM", "RECON_TEMPLATE"],
            "services": ["app.services.batch_def", "app.services.perm"],
            "related_lessons": ["SEC-001", "UI-011", "CAND-UI-005"],
            "summary": (
                "Gom nhiều Template đối soát thành một Bộ đối soát định kỳ (theo kỳ kế toán/chi nhánh) với quy tắc "
                "khớp tệp tự động theo tên/sheet, thứ tự thực thi và quản lý trạng thái DRAFT/ACTIVE/ARCHIVED."
            ),
            "goal": "Cho phép thiết kế các gói đối soát tổng hợp nhiều bảng biểu để Operator chạy đồng loạt thay vì chạy lẻ từng Template.",
            "capabilities": [
                "Danh sách Bộ đối soát kèm bộ lọc trạng thái, số lượng mục con và lịch sử sử dụng.",
                "Màn biên tập chi tiết thêm/xóa/sắp xếp các Template thành phần, khai báo quy tắc tự nhận diện file Excel cho từng mục.",
                "Chuyển trạng thái DRAFT -> ACTIVE -> ARCHIVED có xác nhận qua Modal và khóa sửa trực tiếp khi đang ACTIVE.",
            ],
            "data_contract": [
                "Mỗi mục con trong bộ liên kết tới Template ACTIVE và lưu thứ tự chạy tường minh.",
                "Khóa lạc quan ROW_VERSION chống ghi đè khi hai người cùng sửa một Bộ đối soát.",
            ],
            "security_rules": [
                "Chỉ ADMIN và TEMPLATE_OWNER được tạo, sửa, kích hoạt hoặc lưu trữ Bộ đối soát.",
                "Ghi Audit Log cho mọi thao tác thay đổi cấu trúc mục con và trạng thái.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Cho phép kích hoạt Bộ đối soát rỗng hoặc chứa Template đã ARCHIVED",
                    severity="HIGH",
                    detail="Operator chọn chạy bộ sẽ bị lỗi hàng loạt ngay khi khởi tạo.",
                    guard="Validate tại Service trước khi kích hoạt: tối thiểu 1 mục con và mọi Template đều đang ACTIVE.",
                ),
                _pitfall(
                    title="Hai mục con có quy tắc khớp tên tệp trùng nhau gây gán nhầm file Excel",
                    severity="MEDIUM",
                    detail="Một file được gán cho sai Template dẫn đến kết quả đối soát sai hoàn toàn.",
                    guard="Cảnh báo ngay khi phát hiện mẫu nhận diện tệp trùng hoặc mơ hồ giữa các mục con.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Gắn chung nút Archive trong Modal cố định với nút Activate chỉ render khi DRAFT",
                    severity="HIGH",
                    detail="Gây ReferenceError khiến nút Lưu trữ bộ đang ACTIVE không thể bấm được (`CAND-UI-005`).",
                    guard="Luôn mount đủ các nút hành động trong layout (chỉ ẩn bằng style/disabled) hoặc tách callback độc lập.",
                ),
                _pitfall(
                    title="Không lưu thay đổi thứ tự mục con xuống DB khi bấm Lưu",
                    severity="MEDIUM",
                    detail="Trạng thái UI thay đổi nhưng tải lại trang quay về thứ tự cũ (`UI-011`).",
                    guard="Đồng bộ đầy đủ danh sách mục con trong một transaction nguyên tử khi lưu.",
                ),
            ],
        },
        # 8. Batch Run Wizard & Result
        {
            "code": "SCR_BATCH_RUN_STUDIO",
            "title": "Chạy Bộ Đối soát Hàng loạt và Tổng hợp Kết quả Batch",
            "archetype_code": "WIZARD_STEPPER",
            "ux_pattern": "Multi-File Dropzone Wizard + Auto-Match Mapping + Aggregated Batch Result",
            "routes": ["/batch-runs", "/batch-runs/<run_id>/result"],
            "page_files": ["app/ui/pages/batch_run_wizard.py", "app/ui/pages/batch_run_result.py"],
            "menu_codes": ["batch_run"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR"],
            "tables": ["RECON_BATCH_RUN", "RECON_BATCH_RUN_FILE", "RECON_BATCH_RUN_ITEM", "RECON_RUN"],
            "services": ["app.services.batch_run", "app.services.run_service", "app.services.temp_data"],
            "related_lessons": ["UI-013", "UI-014", "CAND-UI-005"],
            "summary": (
                "Kéo thả nhiều file Excel cùng lúc, tự động ghép vào từng Template trong Bộ đối soát, "
                "khởi chạy song song qua Worker và theo dõi tiến độ tổng hợp từng mục con."
            ),
            "goal": "Rút ngắn thời gian vận hành kỳ đối soát nhiều biểu mẫu từ hàng chục thao tác rời rạc xuống một quy trình thống nhất.",
            "capabilities": [
                "Chọn Bộ đối soát ACTIVE, tải lên đồng loạt nhiều tệp Excel và xem bảng ánh xạ tự động tệp <-> Template (cho phép chỉnh tay nếu cần).",
                "Nhập chung tham số p_from, p_to và Đơn vị áp dụng đồng nhất cho toàn bộ các phiên con.",
                "Màn kết quả Batch hiển thị tỷ lệ hoàn thành tổng thể, trạng thái từng phiên con, nút mở nhanh kết quả chi tiết và xuất báo cáo tổng hợp.",
                "Hỗ trợ chạy lại riêng các mục con bị lỗi (partial retry) mà không phải chạy lại các mục đã DONE.",
            ],
            "data_contract": [
                "Trạng thái tổng của Batch Run tính nhất quán từ tập trạng thái của các `RECON_BATCH_RUN_ITEM` (DONE, PARTIAL_FAILED, FAILED, RUNNING).",
                "Mỗi mục con sinh một `RECON_RUN` độc lập liên kết khóa ngoại về `RECON_BATCH_RUN`.",
            ],
            "security_rules": [
                "Kiểm tra tổng dung lượng và từng file upload chống zip bomb trước khi tạo bản ghi `RECON_BATCH_RUN_FILE`.",
                "Kiểm quyền `batch_run` ở Service cho cả bước khởi tạo, chạy lại mục lỗi và xóa dữ liệu tạm của batch.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Chạy tiếp toàn bộ batch khi một số mục bắt buộc chưa có tệp ghép",
                    severity="HIGH",
                    detail="Bỏ sót kiểm tra các biểu mẫu quan trọng mà người dùng tưởng đã chạy đủ.",
                    guard="Phân biệt rõ mục bắt buộc và mục tùy chọn; chặn chạy nếu thiếu file cho mục bắt buộc.",
                ),
                _pitfall(
                    title="Chạy lại toàn bộ batch khi chỉ 1 trong 10 template gặp lỗi mạng Oracle",
                    severity="MEDIUM",
                    detail="Lãng phí thời gian và tạo thêm 9 phiên đối soát trùng lặp.",
                    guard="Cung cấp hành động chạy lại riêng các mục FAILED và gắn liên kết lịch sử lần thử.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Polling quá dày trên màn hình kết quả batch khi tất cả mục đã kết thúc",
                    severity="MEDIUM",
                    detail="Gây tốn tải server và nhấp nháy giao diện.",
                    guard="Tự động tắt `dcc.Interval` ngay khi trạng thái batch chuyển sang trạng thái kết thúc.",
                ),
                _pitfall(
                    title="Mở/đóng modal hủy batch trộn chung Input với các nút động theo bước",
                    severity="HIGH",
                    detail="Phát sinh lỗi callback không tìm thấy Input (`CAND-UI-005`).",
                    guard="Tách riêng callback quản lý Modal khỏi các control chỉ tồn tại ở từng bước Wizard.",
                ),
            ],
        },
        # 9. Issue Handling
        {
            "code": "SCR_ISSUE_HANDLING",
            "title": "Xử lý Chênh lệch và Giải trình Nghiệp vụ (Issue Tracking)",
            "archetype_code": "MASTER_DETAIL_CRUD",
            "ux_pattern": "Master-Detail Issue Queue + Root Cause Tagging + Approval Integration",
            "routes": ["/issues"],
            "page_files": ["app/ui/pages/issues.py"],
            "menu_codes": ["issue"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR"],
            "tables": ["RECON_ISSUE", "RECON_ISSUE_REASON", "RECON_APPROVAL_INSTANCE", "RECON_LOOKUP_CODE"],
            "services": ["app.services.issue", "app.services.approval_workflow", "app.services.lookup"],
            "related_lessons": ["UI-009", "UI-014", "SEC-001"],
            "summary": (
                "Theo dõi vòng đời xử lý các khoản chênh lệch phát sinh từ kết quả đối soát: phân loại nguyên nhân "
                "từ danh mục chuẩn, giao người phụ trách, gửi phê duyệt đa cấp và đóng hồ sơ có dấu vết kiểm toán."
            ),
            "goal": "Biến mọi dòng lệch đối soát thành đầu việc có người chịu trách nhiệm, có nguyên nhân chuẩn hóa và có luồng phê duyệt khép kín.",
            "capabilities": [
                "Lọc Issue theo trạng thái (Mở, Đang xử lý, Chờ duyệt, Đã đóng), mã nguyên nhân, người phụ trách và Template.",
                "Panel chi tiết hiển thị số liệu chênh lệch gốc từ Run, lịch sử trao đổi giải trình, chứng từ đính kèm và trạng thái trình duyệt.",
                "Tích hợp trực tiếp luồng phê duyệt (gửi duyệt, phê duyệt, từ chối kèm lý do) và khóa chỉnh sửa khi Issue đã đóng.",
            ],
            "data_contract": [
                "Mã nguyên nhân lấy từ bảng danh mục chuẩn `RECON_LOOKUP_CODE`, không để nhập tự do gây vỡ thống kê.",
                "Mọi chuyển trạng thái Issue đi qua máy trạng thái hợp lệ ở Service và ghi Audit Log.",
            ],
            "security_rules": [
                "Ngăn người lập giải trình tự phê duyệt Issue của chính mình (Maker-Checker) khi gắn quy trình duyệt.",
                "Kiểm quyền đóng Issue và mở lại Issue ở Service theo vai trò.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Tạo nhiều Issue trùng cho cùng một dòng kết quả chênh lệch",
                    severity="HIGH",
                    detail="Làm sai số lượng tồn đọng và hai nhân sự xử lý chồng chéo cùng một khoản lệch.",
                    guard="Ràng buộc kiểm tra Issue đang mở theo `(RUN_ID, RESULT_ROW_ID)` trước khi cho tạo mới.",
                ),
                _pitfall(
                    title="Cho phép đóng Issue mà không nhập nguyên nhân gốc hoặc chưa qua bước duyệt bắt buộc",
                    severity="HIGH",
                    detail="Bỏ trống hồ sơ giải trình khi kiểm toán nội bộ rà soát.",
                    guard="Bắt buộc chọn mã nguyên nhân chuẩn và kiểm tra hoàn tất luồng phê duyệt ở tầng Service.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Hiển thị thêm Alert cảnh báo trùng lặp với Badge trạng thái Chờ duyệt",
                    severity="MEDIUM",
                    detail="Chiếm mất không gian đọc nội dung giải trình trên màn hình 1366x768 (`UI-014`).",
                    guard="Thể hiện trạng thái bằng Badge kết hợp thanh tiến trình duyệt gọn 1 dòng.",
                ),
                _pitfall(
                    title="Tải danh sách lý do và lịch sử duyệt bằng nhiều truy vấn lẻ theo từng dòng Issue",
                    severity="MEDIUM",
                    detail="Gây N+1 query khi danh sách Issue lên đến hàng nghìn bản ghi.",
                    guard="Nạp sẵn bảng tra cứu nguyên nhân và trạng thái duyệt theo lô bằng `chunked_ints`.",
                ),
            ],
        },
        # 10. Data Sources & Metadata Migration
        {
            "code": "SCR_DATA_SOURCES_MIGRATION",
            "title": "Quản trị Nguồn Dữ liệu Oracle, Kiểm tra Kết nối và Chuyển Metadata",
            "archetype_code": "MASTER_DETAIL_CRUD",
            "ux_pattern": "Master-Detail Data Sources + Connection Test + Metadata Migration Console",
            "routes": ["/data-sources"],
            "page_files": ["app/ui/pages/data_sources.py"],
            "menu_codes": ["data_source"],
            "roles": ["ADMIN"],
            "tables": ["RECON_DATA_SOURCE", "RECON_METADATA_MIGRATION", "RECON_AUDIT_LOG"],
            "services": [
                "app.services.data_source",
                "app.services.metadata_migration",
                "app.services.migration_checklist",
                "app.services.oracle_admin",
            ],
            "related_lessons": ["SEC-001", "DB-002", "UI-013", "CAND-UI-005"],
            "summary": (
                "Khai báo và kiểm thử kết nối Oracle chế độ Thin (chỉ đọc) với mật khẩu mã hóa Fernet, "
                "kèm quy trình kiểm tra điều kiện và chuyển đổi RECON_APP từ SQLite sang Oracle an toàn."
            ),
            "goal": "Quản lý tập trung mọi kết nối nguồn đối soát an toàn bí mật và hỗ trợ chuyển dịch hạ tầng CSDL nội bộ có kiểm chứng.",
            "capabilities": [
                "CRUD Data Source Oracle (Host, Port, Service Name, Username chỉ đọc, timeout, giới hạn dòng) với mật khẩu mã hóa Fernet.",
                "Nút Kiểm tra kết nối trực tiếp (có timeout ngắn, không treo UI) trả về phiên bản DB và độ trễ.",
                "Cảnh báo và chặn xóa Data Source đang được Template hoặc Báo cáo sử dụng.",
                "Tab Chuyển đổi Metadata (SQLite -> Oracle): chạy checklist điều kiện tiên quyết, sao lưu SQLite an toàn (`VACUUM INTO`), di chuyển và đối chiếu số dòng từng bảng.",
            ],
            "data_contract": [
                "Mật khẩu được mã hóa ngay trước khi lưu và chỉ gửi cờ `has_password` ra giao diện; bỏ trống khi sửa nghĩa là giữ nguyên mật khẩu cũ.",
                "Mọi thao tác chuyển metadata lưu nhật ký chi tiết vào `RECON_METADATA_MIGRATION`.",
            ],
            "security_rules": [
                "Chỉ ADMIN có quyền truy cập; cấm hoàn toàn lộ mật khẩu trong HTML, `dcc.Store`, log và Audit.",
                "Tài khoản nguồn đối soát chỉ cần quyền SELECT; không bao giờ tạo/xóa đối tượng trên schema Oracle nguồn.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Xóa nhầm mật khẩu cũ khi người dùng chỉ sửa timeout hoặc mô tả Data Source",
                    severity="HIGH",
                    detail="Làm gãy toàn bộ các phiên đối soát và báo cáo đang dùng nguồn đó.",
                    guard="Quy ước rõ: ô mật khẩu trống khi cập nhật nghĩa là giữ nguyên chuỗi mã hóa cũ trong DB.",
                ),
                _pitfall(
                    title="Chuyển metadata sang Oracle khi chưa sao lưu SQLite và chưa đối chiếu số lượng bản ghi",
                    severity="HIGH",
                    detail="Có nguy cơ mất cấu hình hoặc sai lệch dữ liệu giữa hai môi trường.",
                    guard="Bắt buộc chạy checklist điều kiện, sao lưu bằng `VACUUM INTO` và xác nhận số dòng khớp 100% sau migrate.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Kiểm tra kết nối Oracle qua VPN không đặt timeout kết nối",
                    severity="HIGH",
                    detail="Khi VPN rớt, request treo hàng phút làm nghẽn tiến trình web.",
                    guard="Đặt `tcp_connect_timeout` và `call_timeout` tường minh cho mọi thao tác test kết nối.",
                ),
                _pitfall(
                    title="Gộp callback mở/đóng modal xác nhận xóa với nút nằm trong tab phụ",
                    severity="HIGH",
                    detail="Phát sinh lỗi thiếu Input khi chuyển tab (`CAND-UI-005`).",
                    guard="Tách callback Modal độc lập với các tab con của màn hình.",
                ),
            ],
        },
        # 11. Dataset Core
        {
            "code": "SCR_DATASET_CORE",
            "title": "Kho Dữ liệu Nội bộ (Dataset Core) và Nạp Dữ liệu Phiên bản",
            "archetype_code": "DATASET_CATALOG",
            "ux_pattern": "Master-Detail Dataset Catalog + Schema Inspector + Preview Grid",
            "routes": ["/datasets"],
            "page_files": ["app/ui/pages/datasets.py"],
            "menu_codes": ["datasets"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR"],
            "tables": ["RECON_DATASET", "RECON_DATASET_COL", "RECON_INGEST_BATCH"],
            "services": ["app.services.dataset", "app.services.perm"],
            "related_lessons": ["UI-009", "UI-013", "DB-002"],
            "summary": (
                "Quản lý các bảng dữ liệu chuẩn hóa nạp từ Excel, CSV, API tích hợp hoặc OCR để dùng lại "
                "làm đầu vào cho Đối soát, Báo cáo và Quy trình tự động."
            ),
            "goal": "Tạo lớp dữ liệu trung gian có schema cột rõ ràng và lịch sử từng lô nạp (ingest batch) phục vụ tái sử dụng đa phân hệ.",
            "capabilities": [
                "Tạo Dataset mới bằng tải file Excel/CSV (tự gợi ý kiểu cột) hoặc từ luồng tích hợp/OCR.",
                "Xem cấu trúc cột (`RECON_DATASET_COL`), lịch sử các lô nạp (`RECON_INGEST_BATCH`) và xem trước dữ liệu theo trang.",
                "Hỗ trợ chế độ nạp Ghi đè (Replace) hoặc Nối thêm (Append) có kiểm tra tương thích cột.",
                "Quản lý trạng thái Dataset và chặn xóa khi đang được tham chiếu bởi Template hoặc Luồng tích hợp.",
            ],
            "data_contract": [
                "Tên cột vật lý chuẩn hóa an toàn (slug ASCII, chống đụng từ khóa SQL) và lưu song song nhãn hiển thị tiếng Việt.",
                "Mỗi lô nạp ghi rõ nguồn phát sinh, số dòng thành công, số dòng lỗi và người thực hiện.",
            ],
            "security_rules": [
                "Không nối trực tiếp tên cột người dùng nhập vào câu SQL khi xem trước; luôn quote theo danh sách `RECON_DATASET_COL`.",
                "Kiểm quyền ghi/xóa Dataset ở Service và ghi Audit Log.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Nối thêm lô dữ liệu mới bị lệch tên hoặc thiếu cột bắt buộc",
                    severity="HIGH",
                    detail="Làm lệch cột giá trị hoặc sinh NULL hàng loạt phá hỏng báo cáo downstream.",
                    guard="So khớp danh sách cột lô mới với `RECON_DATASET_COL` và từ chối nạp kèm báo cáo cột thiếu/thừa.",
                ),
                _pitfall(
                    title="Mất khả năng truy vết dữ liệu đến từ lô nạp nào khi có sai sót",
                    severity="MEDIUM",
                    detail="Không thể khoanh vùng hoặc gỡ riêng lô nạp bị lỗi.",
                    guard="Gắn `INGEST_BATCH_ID` vào từng bản ghi dữ liệu để hỗ trợ lọc và hoàn tác theo lô.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Tải toàn bộ dữ liệu Dataset để xem trước trên trình duyệt",
                    severity="HIGH",
                    detail="Tràn RAM và đóng băng UI với Dataset hàng chục nghìn dòng.",
                    guard="Giới hạn truy vấn xem trước theo phân trang server-side và dùng lưới Tabulator (`UI-009`).",
                ),
                _pitfall(
                    title="Tự đoán kiểu số cho cột mã bưu chính hoặc mã khách hàng bắt đầu bằng số 0",
                    severity="HIGH",
                    detail="Cắt mất số 0 đầu gây sai lệch khóa nối với hệ thống khác.",
                    guard="Đọc toàn bộ dữ liệu thô dạng chuỗi trước, chỉ ép kiểu số cho các cột được xác nhận là số lượng/tiền tệ.",
                ),
            ],
        },
        # 12. Integrations & Webhooks + Visual JSON Mapper
        {
            "code": "SCR_INTEGRATIONS_WEBHOOKS",
            "title": "Luồng Tích hợp REST API, Webhook Inbound/Outbound và Visual JSON Mapper",
            "archetype_code": "VISUAL_MAPPER",
            "ux_pattern": "Multi-Tab Integration Hub + Visual JSON Path Mapper + Delivery Logs",
            "routes": ["/integrations"],
            "page_files": ["app/ui/pages/integrations.py"],
            "menu_codes": ["integrations"],
            "roles": ["ADMIN", "TEMPLATE_OWNER"],
            "tables": [
                "RECON_API_CONNECTOR",
                "RECON_INTEGRATION_FLOW",
                "RECON_FLOW_REQUEST_LOG",
                "RECON_WEBHOOK_ENDPOINT",
                "RECON_WEBHOOK_INBOX",
                "RECON_WEBHOOK_SUBSCRIPTION",
                "RECON_WEBHOOK_OUTBOX",
            ],
            "services": [
                "app.services.api_connector",
                "app.services.integration_flow",
                "app.services.webhook_inbound",
                "app.services.webhook_outbound",
            ],
            "related_lessons": ["API-001", "SEC-001", "UI-011", "UI-013"],
            "summary": (
                "Cấu hình kết nối REST API đối tác, luồng kéo dữ liệu kèm trình ánh xạ JSON trực quan vào Dataset, "
                "cổng nhận Webhook ký HMAC và hàng đợi đẩy Webhook Outbox có thử lại tự động."
            ),
            "goal": "Kết nối tự động hai chiều giữa ứng dụng với các hệ thống vệ tinh bằng cấu hình không cần viết code mới.",
            "capabilities": [
                "Quản trị API Connector (Base URL, Auth header/Bearer/Basic mã hóa Fernet, timeout, retry).",
                "Thiết kế Integration Flow: chọn method, endpoint, query/body tùy biến nguyên vẹn, chạy thử mẫu JSON và ánh xạ trực quan JSONPath sang cột Dataset đích.",
                "Quản trị Inbound Webhook Endpoint (khóa bí mật xác thực chữ ký HMAC, chống phát lại, hộp thư Inbox).",
                "Quản trị Outbound Webhook Subscription (đăng ký sự kiện, hàng đợi Outbox, theo dõi nhật ký gửi và bấm gửi lại).",
            ],
            "data_contract": [
                "Giữ nguyên vẹn payload và query REST API người dùng khai báo, tuyệt đối không tự chèn tham số mặc định (`API-001`).",
                "Mọi request/response log phải che sạch Authorization header và token bí mật trước khi lưu DB.",
            ],
            "security_rules": [
                "Chặn SSRF đối với URL nội bộ/metadata cloud theo danh sách cho phép; xác thực HMAC thời gian hằng cho Inbound Webhook.",
                "Khóa sửa/xóa Connector hoặc Flow đang ở trạng thái kích hoạt (`SEC-001`).",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Hệ thống tự chèn tham số phân trang page_size hoặc limit vào API đối tác",
                    severity="HIGH",
                    detail="Nhiều API đối tác từ chối hoặc đổi cấu trúc phản hồi khi nhận tham số lạ (`API-001`).",
                    guard="Truyền nguyên trạng query và body theo đúng cấu hình người dùng; chỉ thêm tham số phân trang khi người dùng bật cấu hình tường minh.",
                ),
                _pitfall(
                    title="Xử lý trùng sự kiện khi đối tác gửi lại cùng một Webhook",
                    severity="HIGH",
                    detail="Tạo dữ liệu nhân đôi trong Dataset hoặc kích hoạt trùng quy trình nghiệp vụ.",
                    guard="Dùng khóa idempotency theo header sự kiện hoặc hash payload trong `RECON_WEBHOOK_INBOX`.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Ghi nguyên header Authorization hoặc API key vào bảng RECON_FLOW_REQUEST_LOG",
                    severity="HIGH",
                    detail="Làm lộ bí mật đối tác cho bất kỳ ai có quyền xem nhật ký tích hợp.",
                    guard="Chạy bộ lọc redaction trên toàn bộ headers và body trước khi ghi log.",
                ),
                _pitfall(
                    title="Đẩy Outbound Webhook đồng bộ ngay trong request người dùng",
                    severity="HIGH",
                    detail="Đối tác phản hồi chậm sẽ làm treo toàn bộ thao tác lưu nghiệp vụ chính.",
                    guard="Ghi sự kiện vào bảng `RECON_WEBHOOK_OUTBOX` trong cùng transaction rồi giao cho Worker gửi và retry theo backoff.",
                ),
            ],
        },
        # 13. Approval Workflows
        {
            "code": "SCR_APPROVAL_WORKFLOWS",
            "title": "Thiết kế và Vận hành Quy trình Phê duyệt Đa cấp (Visual Approval Flow)",
            "archetype_code": "APPROVAL_WORKFLOW",
            "ux_pattern": "Master-Detail Policy Builder + Visual Flow Canvas + Delegation & Task Inbox",
            "routes": ["/approval-workflows"],
            "page_files": ["app/ui/pages/approval_workflows.py"],
            "menu_codes": ["approval_workflows"],
            "roles": ["ADMIN", "TEMPLATE_OWNER"],
            "tables": [
                "RECON_APPROVAL_POLICY",
                "RECON_APPROVAL_POLICY_STEP",
                "RECON_APPROVAL_INSTANCE",
                "RECON_APPROVAL_STEP_TASK",
                "RECON_APPROVAL_DELEGATION",
                "RECON_APPROVAL_NOTIF_LOG",
            ],
            "services": ["app.services.approval_workflow", "app.services.perm"],
            "related_lessons": ["DB-002", "SEC-001", "UI-014", "UI-015"],
            "summary": (
                "Động cơ phê duyệt đa cấp dùng chung toàn hệ thống: định nghĩa Policy theo loại đối tượng và điều kiện giá trị, "
                "cấu hình chuỗi bước duyệt tuần tự/song song (ALL/ANY), ủy quyền có thời hạn, hộp thư duyệt và nhật ký thông báo đa kênh."
            ),
            "goal": "Chuẩn hóa quy trình Maker-Checker và phê duyệt nhiều cấp có thể gắn vào Chứng từ OCR, Issue chênh lệch hoặc bất kỳ nghiệp vụ mới nào.",
            "capabilities": [
                "Quản lý Policy theo `ENTITY_TYPE`, thứ tự ưu tiên, điều kiện kích hoạt (ngưỡng tiền, đơn vị) và trạng thái DRAFT/ACTIVE/ARCHIVED.",
                "Trình thiết kế bước duyệt trực quan: thêm/sửa/sắp xếp bước, chọn cơ chế duyệt ANY (1 người) hoặc ALL (mọi người), chỉ định vai trò/người duyệt và thời hạn SLA.",
                "Quản lý Ủy quyền phê duyệt (`RECON_APPROVAL_DELEGATION`) theo khoảng thời gian hiệu lực.",
                "Tab Hộp thư duyệt việc và Theo dõi hồ sơ: phê duyệt, từ chối bắt buộc nhập lý do, hoàn trả bước trước, xem sơ đồ trạng thái và Track Log giao nhận thông báo đa kênh (`IN_APP`, `EMAIL`, `CHAT`) trên `RECON_APPROVAL_NOTIF_LOG`.",
            ],
            "data_contract": [
                "Khi khởi tạo `RECON_APPROVAL_INSTANCE`, chụp cứng snapshot chuỗi bước hiện hành để việc sửa Policy sau này không phá hồ sơ đang chạy.",
                "Tách lời gọi gửi thông báo cho người duyệt kế tiếp ra sau khi commit transaction (`DB-002`).",
            ],
            "security_rules": [
                "Khóa sửa/xóa Policy đang ở trạng thái ACTIVE ở cả Service lẫn UI (`SEC-001`).",
                "Cấm người trình duyệt tự phê duyệt bước của chính mình và kiểm tra chặt quyền người duyệt hoặc người được ủy quyền hợp lệ tại Service.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Cho phép sửa cấu trúc bước của Policy đang có hồ sơ chờ duyệt",
                    severity="HIGH",
                    detail="Làm mồ côi các bước duyệt đang mở hoặc đổi tiêu chuẩn duyệt giữa chừng.",
                    guard="Khóa bất biến Policy đang ACTIVE (`SEC-001`) và chụp snapshot các bước vào Instance lúc trình duyệt.",
                ),
                _pitfall(
                    title="Ủy quyền vòng tròn hoặc ủy quyền không có ngày kết thúc",
                    severity="HIGH",
                    detail="A ủy quyền cho B và B ủy quyền ngược lại cho A gây vòng lặp vô hạn hoặc mất kiểm soát quyền duyệt.",
                    guard="Chặn ủy quyền vòng tròn, yêu cầu khoảng ngày hợp lệ và kiểm tra tại thời điểm xử lý bước duyệt.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Vòng lặp vô hạn khi vẽ lại sơ đồ Canvas kết hợp Pattern-Matching ALL",
                    severity="HIGH",
                    detail="Cập nhật sơ đồ kích hoạt lại callback chọn bước làm trang giật liên tục (`UI-015`).",
                    guard="Kiểm soát chặt `ctx.triggered_id`, chỉ re-render sơ đồ khi dữ liệu bước thực sự thay đổi và giữ cờ quyền trên Store.",
                ),
                _pitfall(
                    title="Gọi notify_user bên trong transaction duyệt trên SQLite",
                    severity="HIGH",
                    detail="Gây lỗi `database is locked` khi cập nhật trạng thái duyệt (`DB-002`).",
                    guard="Trả danh sách thông báo cần gửi ra ngoài khối `eng.begin()` rồi mới gọi gửi thông báo.",
                ),
            ],
        },
        # 14. OCR Document Studio
        {
            "code": "SCR_OCR_DOCUMENT_STUDIO",
            "title": "OCR Chứng từ Thông minh (Split-View Review, Ollama Local và Auto-Ingest)",
            "archetype_code": "OCR_REVIEW_STUDIO",
            "ux_pattern": "Master Queue + Split-View Document Viewer (PDF/Image) & Structured Form + Approval Bar",
            "routes": ["/ocr-documents"],
            "page_files": ["app/ui/pages/ocr_documents.py"],
            "menu_codes": ["ocr_documents"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR"],
            "tables": [
                "RECON_OCR_DOC",
                "RECON_OCR_LINE",
                "RECON_OCR_BATCH",
                "RECON_OCR_DOC_TYPE",
                "RECON_OCR_PROVIDER",
                "RECON_OCR_INGEST_CHANNEL",
                "RECON_OCR_PARTNER_HINT",
                "RECON_APPROVAL_NOTIF_LOG",
            ],
            "services": [
                "app.services.ocr_studio",
                "app.services.ocr_ingest",
                "app.services.approval_workflow",
                "app.services.dataset",
            ],
            "related_lessons": ["SEC-001", "UI-010", "UI-013", "UI-014", "UI-015"],
            "summary": (
                "Phòng xử lý chứng từ PDF/ảnh tự động kết hợp RapidOCR + Ollama Local LLM, giao diện chia đôi "
                "đối chiếu ảnh gốc với bảng dòng hàng hóa, kênh tự nhận chứng từ (Thư mục/Email/Webhook) và trình duyệt đa cấp kèm Track Log thông báo."
            ),
            "goal": "Số hóa nhanh hóa đơn, hợp đồng, biên bản thành dữ liệu có cấu trúc đáng tin cậy và đẩy thẳng vào Kho Dataset hoặc quy trình đối soát.",
            "capabilities": [
                "Tải lên đơn lẻ hoặc hàng loạt PDF/ảnh (kèm tiền xử lý xoay nghiêng, khử nhiễu, chỉ báo tiến trình rõ ràng).",
                "Màn đối soát chia đôi (Split-View): trái xem PDF/ảnh có phóng to/xoay/chuyển trang; phải sửa trường Header và lưới dòng hàng hóa (`RECON_OCR_LINE`) kèm mức độ tin cậy từng trường.",
                "Quản trị loại chứng từ (`RECON_OCR_DOC_TYPE`), cấu hình nhà cung cấp OCR/Ollama Local, gợi ý đối tác và kênh Auto-Ingest.",
                "Tích hợp thanh hành động 1 hàng gọn (Lưu, Chạy lại OCR, Trình duyệt/Phê duyệt, Đẩy sang Dataset) kèm nhật ký thông báo phê duyệt đa kênh (`RECON_APPROVAL_NOTIF_LOG`).",
            ],
            "data_contract": [
                "Tách rõ giá trị OCR thô và giá trị người dùng đã hiệu đính để đo độ chính xác và cải thiện gợi ý đối tác.",
                "Tổng tiền dòng hàng hóa và tổng tiền Header kiểm tra cân bằng bằng `Decimal` trước khi cho duyệt hoặc xuất Dataset.",
            ],
            "security_rules": [
                "Kiểm tra magic bytes, giới hạn số trang PDF/dung lượng tệp chống zip/decompression bomb trước khi render ảnh.",
                "Khóa sửa nội dung chứng từ khi đang Chờ duyệt hoặc Đã duyệt ở cả Service lẫn UI (`SEC-001`) và kiểm quyền mức bản ghi (`ADMIN`, `CREATED_BY`, người duyệt hoặc người nhận ủy quyền hợp lệ).",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Tin tuyệt đối kết quả bóc tách LLM/OCR mà không kiểm tra cân đối tổng tiền",
                    severity="HIGH",
                    detail="OCR dễ đọc nhầm dấu chấm và dấu phẩy thập phân hoặc bỏ sót 1 dòng hàng hóa.",
                    guard="Chạy kiểm tra chéo tổng tiền các dòng so với tiền hàng + thuế VAT trên Header bằng Decimal và tô nổi sai lệch.",
                ),
                _pitfall(
                    title="Nạp trùng cùng một file hóa đơn qua kênh Auto-Ingest nhiều lần",
                    severity="HIGH",
                    detail="Tạo chứng từ trùng trong danh sách chờ duyệt và nhân đôi doanh số/chi phí.",
                    guard="Tính mã băm SHA-256 tệp gốc và cảnh báo hoặc chặn nạp trùng theo `(DOC_TYPE, FILE_SHA256)`.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Chạy OCR hoặc gọi Ollama đồng bộ trong callback giao diện không có tiến trình",
                    severity="HIGH",
                    detail="Tác vụ kéo dài 5-30 giây làm người dùng tưởng treo trang (`UI-013`).",
                    guard="Hiển thị tiến trình tức thì, xử lý bất đồng bộ qua Worker hoặc luồng tách biệt có timeout rõ ràng.",
                ),
                _pitfall(
                    title="Dùng Alert trạng thái thừa và tách nút duyệt xuống hàng thứ 2 làm hẹp khung xem ảnh chứng từ",
                    severity="MEDIUM",
                    detail="Trên 1366x768 bị mất diện tích đối chiếu hóa đơn (`UI-014`).",
                    guard="Gom toàn bộ hành động lên 1 hàng toolbar ngăn bằng dấu `|` và giữ vùng cuộn độc lập bằng `minmax(0, 1fr)` (`UI-010`).",
                ),
            ],
        },
        # 15. Mail Template Studio V2
        {
            "code": "SCR_MAIL_TEMPLATE_STUDIO",
            "title": "Thiết kế Mẫu Email V2, Biên dịch Biến động và Gắn Luật Sự kiện",
            "archetype_code": "TEMPLATE_STUDIO",
            "ux_pattern": "Master-Detail Template Studio + Live Preview + Variable Palette + Event Rule Binding",
            "routes": ["/mail-template-studio"],
            "page_files": ["app/ui/pages/mail_template_studio.py"],
            "menu_codes": ["mail_template_studio"],
            "roles": ["ADMIN"],
            "tables": ["RECON_MAIL_TEMPLATE", "RECON_MAIL_TPL_VERSION", "RECON_MAIL_RULE_BINDING"],
            "services": ["app.services.mail_template_studio", "app.services.perm"],
            "related_lessons": ["SEC-001", "UI-010", "UI-011", "UI-014"],
            "summary": (
                "Trình thiết kế mẫu email thông báo có versioning, bảng biến `{{...}}` theo sự kiện, "
                "xem trước bản biên dịch trực tiếp với dữ liệu giả lập, gửi thử và gắn luật kích hoạt sự kiện."
            ),
            "goal": "Tách toàn bộ nội dung email nghiệp vụ ra khỏi mã nguồn, cho phép quản trị viên biên tập an toàn, kiểm thử và khôi phục phiên bản.",
            "capabilities": [
                "Quản lý danh mục mẫu email theo mã sự kiện, trạng thái DRAFT/PUBLISHED/ARCHIVED và lịch sử phiên bản.",
                "Chèn nhanh biến mẫu `{{...}}` từ danh sách biến hợp lệ của từng loại sự kiện, tránh sai chính tả tên biến.",
                "Xem trước trực tiếp tiêu đề và nội dung email sau khi thay biến bằng dữ liệu mẫu, hỗ trợ gửi email thử qua SMTP.",
                "Gắn luật nhận email (`RECON_MAIL_RULE_BINDING`) theo sự kiện nghiệp vụ và nhóm người nhận.",
            ],
            "data_contract": [
                "Thay biến bằng bộ biên dịch chuỗi an toàn (whitelist biến), tuyệt đối không dùng `eval` hoặc template engine cho phép thực thi mã.",
                "Mỗi lần phát hành tạo bản ghi `RECON_MAIL_TPL_VERSION` bất biến để truy vết nội dung đã gửi.",
            ],
            "security_rules": [
                "Escape giá trị biến trước khi chèn vào thân HTML email để chống HTML/CSS injection và header injection (CRLF) ở tiêu đề.",
                "Chỉ ADMIN được sửa mẫu và cấu hình luật gửi; ghi Audit Log khi phát hành hoặc thay đổi luật.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Phát hành mẫu email chứa biến chưa được hệ thống cung cấp",
                    severity="HIGH",
                    detail="Email gửi thật cho khách hàng hoặc lãnh đạo bị lộ nguyên chuỗi `{{ten_bien}}` thô.",
                    guard="Quét toàn bộ biến `{{...}}` trong tiêu đề và nội dung đối chiếu whitelist trước khi cho phát hành.",
                ),
                _pitfall(
                    title="Sửa trực tiếp mẫu đang phát hành làm ảnh hưởng email đang xếp hàng gửi",
                    severity="MEDIUM",
                    detail="Khó kiểm soát nội dung đã gửi ở thời điểm sự cố.",
                    guard="Mọi thay đổi tạo bản nháp mới và tăng số phiên bản khi phát hành.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Render bản xem trước email bằng raw HTML không qua sandbox/escape",
                    severity="HIGH",
                    detail="Cho phép script nhúng trong mẫu chạy trên trình duyệt của quản trị viên.",
                    guard="Sanitize nghiêm ngặt thẻ HTML hoặc render xem trước trong `iframe` có `sandbox` không cho chạy script.",
                ),
                _pitfall(
                    title="Khung soạn thảo và khung xem trước không cuộn độc lập",
                    severity="MEDIUM",
                    detail="Nội dung email dài đẩy trôi thanh công cụ Lưu và Gửi thử (`UI-010`).",
                    guard="Cố định thanh công cụ trên cùng và khóa chiều cao 2 pane bằng `minmax(0, 1fr)`.",
                ),
            ],
        },
        # 16. Internal Chat
        {
            "code": "SCR_INTERNAL_CHAT",
            "title": "Chat Nội bộ Thời gian thực Theo Phòng và Đính kèm Chứng từ",
            "archetype_code": "REALTIME_CHAT",
            "ux_pattern": "3-Pane Chat Workspace (Rooms | Message Stream | Members & Attachments)",
            "routes": ["/chat"],
            "page_files": ["app/ui/pages/chat.py"],
            "menu_codes": ["chat"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR", "VIEWER"],
            "tables": ["RECON_CHAT_ROOM", "RECON_CHAT_MEMBER", "RECON_CHAT_MESSAGE", "RECON_CHAT_ATTACHMENT"],
            "services": ["app.services.chat", "app.services.perm"],
            "schemas": ["app.schemas.chat"],
            "related_lessons": ["UI-010", "UI-012", "UI-013"],
            "summary": (
                "Kênh trao đổi nội bộ gắn liền với quy trình đối soát và phê duyệt: phòng chat trực tiếp và nhóm, "
                "đính kèm tệp an toàn, nhận thông báo đường dẫn bấm được và giao tiếp nhẹ qua endpoint REST/SSE riêng."
            ),
            "goal": "Giúp đội vận hành, kế toán và quản trị trao đổi xử lý chênh lệch ngay trong ứng dụng có lưu vết tập trung.",
            "capabilities": [
                "Danh sách phòng chat trực tiếp (1-1) và nhóm, hiển thị tin nhắn mới nhất và bộ đếm chưa đọc.",
                "Luồng tin nhắn cuộn ngược tải theo trang (cursor pagination), gửi tin nhắn nhanh bằng Enter, đính kèm tệp và tự biến liên kết nội bộ (`/`) hoặc `http(s)://` thành thẻ neo an toàn.",
                "Quản lý thành viên phòng nhóm, tìm kiếm tin nhắn và tải tệp đính kèm có kiểm tra quyền thành viên phòng.",
            ],
            "data_contract": [
                "Phân trang tin nhắn theo `before_message_id` (cursor) thay vì OFFSET để không bị nhảy tin khi có tin mới.",
                "Mọi tệp đính kèm lưu metadata ở `RECON_CHAT_ATTACHMENT` và kiểm soát dung lượng, định dạng an toàn.",
            ],
            "security_rules": [
                "Mọi API đọc/gửi tin nhắn và tải tệp đính kèm bắt buộc kiểm tra người dùng hiện tại có mặt trong `RECON_CHAT_MEMBER` (chống IDOR).",
                "Render nội dung tin nhắn bằng `textContent` thuần, tuyệt đối không dùng `innerHTML` thô chống XSS.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Người dùng ngoài phòng đoán được room_id hoặc attachment_id để xem trộm tin nhắn",
                    severity="HIGH",
                    detail="Lộ dữ liệu tài chính và chứng từ nội bộ giữa các phòng ban.",
                    guard="Kiểm tra tư cách thành viên phòng ở mọi endpoint đọc lịch sử, gửi tin và tải tệp.",
                ),
                _pitfall(
                    title="Bỏ sót đánh dấu đã đọc khiến badge thông báo tin nhắn mới bị lệch",
                    severity="MEDIUM",
                    detail="Người dùng luôn thấy thông báo chưa đọc dù đã mở phòng xem xong.",
                    guard="Cập nhật mốc `LAST_READ_MESSAGE_ID` theo từng thành viên ngay khi mở phòng và khi nhận tin lúc đang focus.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Dựng hàng trăm bong bóng chat bằng component Python Dash trong mỗi lần poll",
                    severity="HIGH",
                    detail="Gây chậm và phình cây component Dash (`UI-012`).",
                    guard="Dùng JS client gọn gọi API JSON riêng và tạo DOM an toàn bằng `document.createElement` + `textContent`.",
                ),
                _pitfall(
                    title="Cố định chiều cao sai khiến ô nhập chat bị đẩy ra khỏi màn hình 1366x768",
                    severity="MEDIUM",
                    detail="Phá vỡ trải nghiệm nhắn tin (`UI-010`).",
                    guard="Khóa khung chat 3 phần (header cố định, danh sách tin nhắn `flex: 1; min-height: 0; overflow-y: auto`, ô nhập cố định đáy).",
                ),
            ],
        },
        # 17. Semantic Model Studio
        {
            "code": "SCR_SEMANTIC_MODEL_STUDIO",
            "title": "Semantic Model Studio — Thiết kế Bảng, Quan hệ, Measure và RLS",
            "archetype_code": "SEMANTIC_STUDIO",
            "ux_pattern": "Catalog + 3-Pane Modeling Studio (Tables/Fields | Relationships/Measures | Validation & RLS)",
            "routes": ["/report-models", "/report-models/<model_id>"],
            "page_files": ["app/ui/pages/report_models.py", "app/ui/pages/report_model_studio.py"],
            "menu_codes": ["report_model"],
            "roles": ["ADMIN", "TEMPLATE_OWNER"],
            "tables": [
                "RECON_RPT_MODEL",
                "RECON_RPT_MODEL_TABLE",
                "RECON_RPT_MODEL_FIELD",
                "RECON_RPT_MODEL_REL",
                "RECON_RPT_MODEL_MEASURE",
                "RECON_RPT_MODEL_RLS",
                "RECON_RPT_MODEL_VER",
            ],
            "services": [
                "app.services.semantic_model",
                "app.services.semantic_model_validate",
                "app.services.data_source",
                "app.services.source_conn",
            ],
            "related_lessons": ["UI-009", "UI-011", "CAND-SQL-001"],
            "summary": (
                "Xây dựng tầng ngữ nghĩa (Semantic Layer) trên nguồn Oracle/Dataset: chọn bảng, định nghĩa quan hệ JOIN, "
                "khai báo trường hiển thị, công thức Measure, luật RLS, kiểm định mô hình và tự phân giải nguồn Active lúc runtime."
            ),
            "goal": "Chuẩn hóa định nghĩa nghiệp vụ dùng chung cho mọi báo cáo tự phục vụ mà không để người làm báo cáo phải viết lại SQL thô.",
            "capabilities": [
                "Danh mục Semantic Model có tìm kiếm, nhân bản, xuất/nhập và quản lý phiên bản phát hành.",
                "Nạp tự động metadata bảng/cột từ Data Source hoặc Dataset, đặt nhãn thân thiện và định dạng hiển thị.",
                "Khai báo quan hệ JOIN giữa các bảng (1-N, N-1, hướng lọc), phát hiện vòng lặp quan hệ và bảng cô lập.",
                "Định nghĩa Measure tổng hợp (SUM, COUNT, DISTINCT, biểu thức an toàn) và luật bảo mật theo dòng (Row-Level Security).",
                "Nút Kiểm định mô hình (Validate) phát hiện lỗi quan hệ, trùng tên cột hoặc công thức sai trước khi publish; tự phân giải sang Data Source `IS_ACTIVE = Y` tương thích cùng `DB_TYPE` và `PURPOSE` ở runtime khi nguồn gắn cứng tạm tắt (Task 1013).",
            ],
            "data_contract": [
                "Mọi biểu thức Measure và RLS chỉ chấp nhận định danh đã đăng ký trong mô hình, sinh SQL hoàn toàn có tham số ràng buộc.",
                "Lưu bản chụp bất biến vào `RECON_RPT_MODEL_VER` mỗi khi phát hành để báo cáo đang dùng không bị vỡ đột ngột.",
                "Phân giải nguồn dữ liệu runtime ưu tiên `RECON_RPT_MODEL.DATA_SOURCE_ID` khi đang `IS_ACTIVE = Y`, fallback an toàn sang nguồn đang bật cùng `DB_TYPE` và `PURPOSE` mà không ghi đè cấu hình gốc, đồng thời phản hồi rõ `configured_data_source_id` và `is_fallback_data_source`.",
            ],
            "security_rules": [
                "Luật RLS được cưỡng chế tự động tại tầng biên dịch truy vấn (`semantic_query`), người xem báo cáo không thể tắt RLS.",
                "Kiểm quyền `report_model` ở Service cho mọi thao tác thay đổi cấu trúc và phát hành.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Tạo vòng lặp quan hệ JOIN hoặc đường dẫn mơ hồ giữa hai bảng Fact/Dimension",
                    severity="HIGH",
                    detail="Gây nhân bản dòng (fan-out) làm tổng doanh thu hoặc số lượng bị tăng gấp nhiều lần.",
                    guard="Chạy bộ kiểm định đồ thị quan hệ (`semantic_model_validate`) chặn chu trình và đường JOIN mơ hồ trước khi phát hành.",
                ),
                _pitfall(
                    title="Xóa hoặc đổi tên cột trong Model đang được nhiều Report Studio sử dụng",
                    severity="HIGH",
                    detail="Làm hỏng hàng loạt báo cáo đã bàn giao cho người dùng cuối.",
                    guard="Kiểm tra tham chiếu báo cáo trước khi xóa trường và yêu cầu phát hành phiên bản mới có cảnh báo ảnh hưởng.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Quét lại toàn bộ catalog Oracle mỗi lần người dùng bấm chuyển tab trong Studio",
                    severity="HIGH",
                    detail="Chậm nặng khi kết nối Oracle qua VPN.",
                    guard="Cache danh sách bảng/cột theo Data Source và chỉ làm mới khi người dùng bấm nút Đồng bộ metadata.",
                ),
                _pitfall(
                    title="Trộn giới hạn xem trước (PREVIEW_MAX_ROWS) vào nhánh biên dịch SQL chạy thật",
                    severity="HIGH",
                    detail="Làm báo cáo xuất thật bị cắt cụt dữ liệu (`CAND-SQL-001`).",
                    guard="Tách rạch ròi cờ `for_run / unpaged` khỏi chế độ preview.",
                ),
            ],
        },
        # 18. Report Studio
        {
            "code": "SCR_REPORT_STUDIO",
            "title": "Report Studio — Thiết kế Biểu đồ, Bảng và Tham số trên Semantic Model",
            "archetype_code": "REPORT_STUDIO",
            "ux_pattern": "Studio Center + 3-Pane Visual Designer (Field Tree | Live Canvas | Properties & Params)",
            "routes": ["/report-studio", "/report-studio/<report_id>"],
            "page_files": ["app/ui/pages/report_studio_center.py", "app/ui/pages/report_studio.py"],
            "menu_codes": ["report_studio"],
            "roles": ["ADMIN", "TEMPLATE_OWNER"],
            "tables": ["RECON_REPORT", "RECON_RPT_VISUAL", "RECON_RPT_VISUAL_FIELD", "RECON_RPT_PARAM", "RECON_RPT_MODEL"],
            "services": ["app.services.report_studio", "app.services.semantic_query", "app.services.report_param", "app.services.shared_lov"],
            "related_lessons": ["CAND-SQL-001", "CAND-UI-003", "UI-010", "UI-011", "UI-015"],
            "summary": (
                "Môi trường thiết kế báo cáo tự phục vụ trên nền Semantic Model: lắp ghép bảng dữ liệu, biểu đồ cột/đường/tròn, "
                "cấu hình bộ lọc tham số dùng Shared LOV, xem trước tức thì và xuất bản sang Trung tâm Báo cáo."
            ),
            "goal": "Cho phép tạo nhanh báo cáo phân tích đa góc nhìn với truy vấn SQL tự sinh an toàn mà không cần viết mã.",
            "capabilities": [
                "Trung tâm quản lý danh sách báo cáo Studio: tạo mới từ Semantic Model, nhân bản, phân nhóm và xuất bản.",
                "Trình thiết kế 3 vùng: cây trường dữ liệu & Measure bên trái, khung hiển thị trực tiếp (bảng/biểu đồ) ở giữa và thuộc tính định dạng/bộ lọc bên phải.",
                "Gắn tham số lọc kết nối Thư viện LOV dùng chung, hỗ trợ chọn đơn, chọn nhiều rời rạc và khoảng thời gian.",
                "Chạy xem trước nhanh có giới hạn dòng bảo vệ và xuất bản sang màn hình người dùng cuối.",
            ],
            "data_contract": [
                "Bóc tách cấu hình từng visual (`RECON_RPT_VISUAL`, `RECON_RPT_VISUAL_FIELD`) và sinh truy vấn động qua `semantic_query`.",
                "Phân biệt tuyệt đối giá trị MultiSelect (toán tử `IN`) với kiểu khoảng từ-đến (`BETWEEN`) (`CAND-UI-003`).",
            ],
            "security_rules": [
                "Mọi truy vấn xem trước đều áp dụng đầy đủ luật RLS của Semantic Model và giới hạn timeout.",
                "Kiểm quyền `report_studio` ở Service; không cho xuất bản báo cáo khi có visual lỗi cấu hình.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Ép nhầm 2 giá trị chọn từ MultiSelect thành khoảng BETWEEN",
                    severity="HIGH",
                    detail="Chọn 2 mã đơn vị rời rạc lại kéo cả các đơn vị nằm giữa theo thứ tự chữ cái (`CAND-UI-003`).",
                    guard="Giữ nguyên ngữ nghĩa tập rời rạc `IN` cho MultiSelect và dùng cặp trường riêng cho kiểu Range.",
                ),
                _pitfall(
                    title="Cắt cụt dữ liệu khi chạy báo cáo thật do dùng chung giới hạn dòng xem trước",
                    severity="HIGH",
                    detail="Báo cáo xuất Excel cho lãnh đạo bị thiếu dòng mà không có cảnh báo (`CAND-SQL-001`).",
                    guard="Tách riêng tham số giới hạn preview và nhánh thực thi đầy đủ cho chế độ chạy/xuất.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Re-render toàn bộ cây cấu hình khi chỉ đổi tiêu đề 1 visual",
                    severity="MEDIUM",
                    detail="Gây giật giao diện và mất vị trí cuộn của panel thuộc tính (`UI-015`).",
                    guard="Tách callback cập nhật thuộc tính nhẹ khỏi callback chạy lại truy vấn dữ liệu.",
                ),
                _pitfall(
                    title="Lưu thuộc tính visual trên Store mà không ghi đồng bộ xuống DB khi đóng modal cấu trúc con",
                    severity="HIGH",
                    detail="Tải lại trang bị mất toàn bộ cấu hình cột vừa sửa (`UI-011`).",
                    guard="Đảm bảo vòng đời INSERT/UPDATE/DELETE xuống DB và đồng bộ lại Store tức thì.",
                ),
            ],
        },
        # 19. Report Center, Viewer & Run History
        {
            "code": "SCR_REPORT_CENTER_VIEWER",
            "title": "Trung tâm Báo cáo, Trình Xem Tham số động và Lịch sử Xuất file",
            "archetype_code": "REPORT_VIEWER",
            "ux_pattern": "Report Catalog + Dynamic Filter Bar & Result Grid + Async Export History",
            "routes": ["/reports", "/reports/<report_id>", "/report-runs"],
            "page_files": [
                "app/ui/pages/reports.py",
                "app/ui/pages/report_viewer.py",
                "app/ui/pages/report_runs.py",
            ],
            "menu_codes": ["report_center", "report_history"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR", "VIEWER"],
            "tables": ["RECON_REPORT", "RECON_REPORT_RUN", "RECON_RPT_EXPORT", "RECON_RPT_PRESET", "RECON_RPT_FAVORITE"],
            "services": ["app.services.report", "app.services.report_run", "app.services.report_export", "app.services.report_param"],
            "related_lessons": ["UI-006", "UI-009", "UI-013", "CAND-SQL-001", "CAND-UI-003"],
            "summary": (
                "Cổng khai thác báo cáo cho người dùng cuối: tìm kiếm, đánh dấu yêu thích, nhập tham số động theo preset, "
                "xem bảng/biểu đồ, ẩn hiện cột linh hoạt và tải file Excel/CSV xuất bất đồng bộ."
            ),
            "goal": "Cung cấp trải nghiệm tra cứu và xuất báo cáo nhanh, nhất quán tham số và không làm nghẽn hệ thống khi xuất dữ liệu lớn.",
            "capabilities": [
                "Trung tâm báo cáo liệt kê báo cáo đã xuất bản, nhóm theo danh mục và ghim báo cáo yêu thích (`RECON_RPT_FAVORITE`).",
                "Trình xem báo cáo dựng thanh bộ lọc gọn 1 hàng theo định nghĩa tham số, hỗ trợ lưu và nạp bộ lọc mẫu (`RECON_RPT_PRESET`).",
                "Lưới dữ liệu có nút Ẩn/hiện cột chuẩn (`UI-006`), định dạng số căn phải và xuất Excel/CSV theo mẫu báo cáo.",
                "Lịch sử báo cáo (`/report-runs`) theo dõi tiến độ các yêu cầu chạy/xuất lớn, tải lại tệp còn hạn lưu trữ và xem thông số đã chạy.",
            ],
            "data_contract": [
                "Mọi lượt chạy và xuất file lưu vết tham số đầu vào, thời gian thực thi, số dòng và trạng thái vào `RECON_REPORT_RUN` / `RECON_RPT_EXPORT`.",
                "Áp dụng cấu hình timeout báo cáo và chính sách lưu giữ file xuất (retention).",
            ],
            "security_rules": [
                "Kiểm tra quyền xem từng báo cáo và cưỡng chế RLS theo người dùng đăng nhập.",
                "Đường dẫn tải file xuất kiểm tra người sở hữu hoặc quyền hợp lệ để chống tải chéo dữ liệu.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Xuất báo cáo ra Excel mất định dạng số nguyên lớn hoặc mất số 0 đầu",
                    severity="HIGH",
                    detail="Số tài khoản ngân hàng hoặc mã hóa đơn bị Excel chuyển sang dạng khoa học 1.23E+15.",
                    guard="Định dạng rõ cột văn bản là chuỗi trong XlsxWriter và cột tiền tệ bằng định dạng số có phân tách.",
                ),
                _pitfall(
                    title="Người dùng chạy báo cáo khoảng thời gian quá rộng không có ràng buộc bắt buộc",
                    severity="MEDIUM",
                    detail="Quét toàn bộ bảng lịch sử nhiều năm trên Oracle gây nghẽn tài nguyên.",
                    guard="Cấu hình tham số ngày bắt buộc và giới hạn khoảng ngày tối đa ở tầng Service.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Chạy xuất file báo cáo hàng trăm nghìn dòng trực tiếp trong HTTP request",
                    severity="HIGH",
                    detail="Timeout trình duyệt và không có phản hồi tiến trình (`UI-013`).",
                    guard="Đẩy tác vụ xuất lớn sang Worker bất đồng bộ và theo dõi tại `/report-runs`.",
                ),
                _pitfall(
                    title="Sắp xếp nhầm cột mở rộng lẫn vào giữa cột bảng trong nút Ẩn/hiện cột",
                    severity="MEDIUM",
                    detail="Gây rối thao tác người dùng (`UI-006`).",
                    guard="Dùng component chọn cột dùng chung luôn xếp Cột trong bảng trước, Cột mở rộng sau và giữ cố định cột Thao tác.",
                ),
            ],
        },
        # 20. Report Admin & Shared LOVs
        {
            "code": "SCR_REPORT_ADMIN_LOV",
            "title": "Quản trị Báo cáo SQL/Mẫu và Thư viện Danh mục Tham số LOV",
            "archetype_code": "MASTER_DETAIL_CRUD",
            "ux_pattern": "Master-Detail Report Config + Sub-tabs (Source/Params/Columns/Template) + Shared LOV Library",
            "routes": ["/report-admin", "/report-lovs"],
            "page_files": ["app/ui/pages/report_admin.py", "app/ui/pages/report_lovs.py"],
            "menu_codes": ["report_admin", "report_lov"],
            "roles": ["ADMIN", "TEMPLATE_OWNER"],
            "tables": [
                "RECON_REPORT",
                "RECON_RPT_PARAM",
                "RECON_RPT_PARAM_LOV",
                "RECON_RPT_COLUMN",
                "RECON_REPORT_TEMPLATE",
                "RECON_RPT_TPL_VER",
                "RECON_RPT_SHARED_LOV",
                "RECON_RPT_LOV_CACHE",
            ],
            "services": [
                "app.services.report",
                "app.services.report_source",
                "app.services.report_param",
                "app.services.report_column",
                "app.services.report_template",
                "app.services.shared_lov",
            ],
            "related_lessons": ["SEC-001", "UI-007", "UI-011", "CAND-UI-004"],
            "summary": (
                "Cấu hình báo cáo nâng cao dựa trên SQL/View nguồn, quản lý tham số, cột hiển thị, mẫu xuất Excel "
                "có phiên bản và thư viện danh sách giá trị động (Shared LOV) có cơ chế cache TTL."
            ),
            "goal": "Cung cấp bộ công cụ quản trị mạnh mẽ cho báo cáo tùy biến cao và tái sử dụng nguồn danh mục tham số trên nhiều báo cáo.",
            "capabilities": [
                "Khai báo nguồn SQL chỉ đọc (qua SQL guard), tự phát hiện danh sách bind parameter và cột kết quả.",
                "Cấu hình chi tiết từng tham số (kiểu dữ liệu, bắt buộc, mặc định, nguồn Shared LOV, phụ thuộc phân cấp) và từng cột (nhãn, định dạng, tổng cộng).",
                "Quản lý mẫu xuất Excel (`RECON_REPORT_TEMPLATE`) với lịch sử phiên bản và ánh xạ vùng điền dữ liệu.",
                "Thư viện LOV dùng chung (`/report-lovs`): định nghĩa nguồn tĩnh hoặc truy vấn SQL có cache (`RECON_RPT_LOV_CACHE`) và nút làm mới cache.",
            ],
            "data_contract": [
                "Mọi truy vấn SQL nguồn và SQL LOV đều đi qua SQL guard chỉ cho phép SELECT và gắn timeout/row limit.",
                "Thay đổi cấu trúc cột hoặc tham số kiểm tra tương thích với mẫu xuất đang kích hoạt.",
            ],
            "security_rules": [
                "Trang `/report-admin` chỉ cấp cho ADMIN; ngăn SQL injection qua kiểm duyệt cú pháp và ép bind parameter 100%.",
                "Kiểm tra định dạng tệp `.xlsx` an toàn không chứa macro khi tải lên mẫu xuất báo cáo.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Dữ liệu danh mục LOV bị cũ nhưng không có cơ chế làm mới hoặc hết hạn TTL",
                    severity="MEDIUM",
                    detail="Đơn vị hoặc chi nhánh mới tạo trên Oracle không xuất hiện trong dropdown lọc báo cáo.",
                    guard="Cấu hình TTL cache tường minh cho mỗi Shared LOV và cung cấp nút Làm mới cache ngay trên UI.",
                ),
                _pitfall(
                    title="Sửa câu SQL đổi tên bí danh cột làm lệch toàn bộ định dạng cột và mẫu Excel",
                    severity="HIGH",
                    detail="Báo cáo chạy ra cột trống hoặc lỗi ánh xạ khi xuất file.",
                    guard="Chạy đồng bộ cột sau khi sửa SQL và cảnh báo các cột/tham số bị mất tham chiếu trước khi lưu.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Đặt nhiều sub-modal con có ID kết thúc bằng -body trong trang nhiều tab",
                    severity="MEDIUM",
                    detail="Xung đột slot nội bộ Mantine Modal (`CAND-UI-004`).",
                    guard="Đặt quy ước ID `<prefix>-modal-wrap` và kiểm chứng bằng AST guard tự động.",
                ),
                _pitfall(
                    title="Số lượng callback lớn khó bảo trì khi gộp hết logic vào file page",
                    severity="MEDIUM",
                    detail="Dễ phát sinh lỗi vòng lặp hoặc trùng Output.",
                    guard="Tách sạch nghiệp vụ sang các service chuyên trách (`report_source`, `report_param`, `report_column`, `report_template`).",
                ),
            ],
        },
        # 21. Lookups Catalog
        {
            "code": "SCR_LOOKUPS_CATALOG",
            "title": "Danh mục Hệ thống Hai Cấp (Shared Lookups Type và Code)",
            "archetype_code": "MASTER_DETAIL_CRUD",
            "ux_pattern": "Master-Detail 2-Level Catalog (Lookup Types Left | Lookup Codes Right)",
            "routes": ["/lookups"],
            "page_files": ["app/ui/pages/lookups.py"],
            "menu_codes": ["lookup"],
            "roles": ["ADMIN"],
            "tables": ["RECON_LOOKUP_TYPE", "RECON_LOOKUP_CODE"],
            "services": ["app.services.lookup", "app.services.perm"],
            "related_lessons": ["SEC-001", "UI-009", "UI-014"],
            "summary": (
                "Quản trị tập trung toàn bộ danh mục dùng chung hai cấp (Nhóm danh mục và Mã giá trị) "
                "phục vụ lý do chênh lệch, đơn vị, phân loại chứng từ và trường chọn động không hardcode."
            ),
            "goal": "Loại bỏ hoàn toàn danh mục mã cứng trong code, cho phép quản trị viên bổ sung và ngưng sử dụng giá trị danh mục an toàn.",
            "capabilities": [
                "Cột trái quản lý Nhóm danh mục (`RECON_LOOKUP_TYPE`), phân biệt rõ nhóm hệ thống (không được xóa mã) và nhóm tùy biến.",
                "Cột phải quản lý các Mã giá trị (`RECON_LOOKUP_CODE`) kèm nhãn hiển thị, thứ tự sắp xếp, màu ngữ nghĩa và cờ hiệu lực.",
                "Hỗ trợ lọc nhanh, vô hiệu hóa mềm (Soft Deactivate) thay vì xóa vật lý để bảo toàn dữ liệu lịch sử.",
            ],
            "data_contract": [
                "Khóa duy nhất theo `(TYPE_CODE, CODE)`, mã chuẩn hóa chữ HOA không dấu và không chứa khoảng trắng.",
                "Các màn hình khác đọc danh mục qua `lookup` service (chỉ lấy mã đang hiệu lực khi tạo mới, vẫn hiển thị nhãn mã cũ khi xem lịch sử).",
            ],
            "security_rules": [
                "Chỉ ADMIN được thêm/sửa/vô hiệu hóa danh mục; mọi thao tác ghi `RECON_AUDIT_LOG`.",
                "Chặn xóa vật lý hoặc đổi mã của các nhóm danh mục lõi được đánh dấu `IS_SYSTEM = Y`.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Xóa cứng mã danh mục đã được gắn vào Issue hoặc chứng từ cũ",
                    severity="HIGH",
                    detail="Làm mất nhãn hiển thị trên các báo cáo và hồ sơ lịch sử.",
                    guard="Chỉ cho phép chuyển trạng thái Ngưng hiệu lực và vẫn giữ bản ghi tra cứu nhãn cho dữ liệu cũ.",
                ),
                _pitfall(
                    title="Cho phép nhập trùng thứ tự hoặc để trống nhãn tiếng Việt",
                    severity="MEDIUM",
                    detail="Dropdown hiển thị mã thô khó hiểu và nhảy thứ tự ngẫu nhiên.",
                    guard="Validate bắt buộc mã hợp lệ, nhãn không rỗng và sắp xếp ổn định theo `(SORT_ORDER, CODE)`.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Gọi truy vấn DB lặp lại cho mỗi dòng bảng để dịch mã Lookup sang nhãn",
                    severity="MEDIUM",
                    detail="Tạo N+1 query trên các màn danh sách.",
                    guard="Tải bản đồ `code -> label` theo `type_code` một lần cho mỗi request.",
                ),
                _pitfall(
                    title="Khóa sai trạng thái chọn nhóm khi lọc danh sách bên trái",
                    severity="MEDIUM",
                    detail="Panel bên phải vẫn hiện mã con của nhóm cũ không khớp dòng đang chọn.",
                    guard="Đồng bộ lại `selected_type` hoặc đưa panel phải về trạng thái trống hợp lệ khi danh sách trái thay đổi.",
                ),
            ],
        },
        # 22. Dynamic Form Designer
        {
            "code": "SCR_DYNAMIC_FORM_DESIGNER",
            "title": "Dynamic Form Designer — Mở rộng Trường động CORE+EXT Không sửa Schema",
            "archetype_code": "FORM_DESIGNER",
            "ux_pattern": "Entity Selector + 3-Pane Form Builder (Palette | Tab/Section Canvas | Field Properties)",
            "routes": ["/form-designer"],
            "page_files": ["app/ui/pages/form_designer.py"],
            "menu_codes": ["form_designer"],
            "roles": ["ADMIN"],
            "tables": ["RECON_DF_ENTITY", "RECON_DF_FIELD", "RECON_DF_LAYOUT"],
            "services": ["app.services.perm"],
            "related_lessons": ["UI-006", "UI-011", "UI-015", "CAND-UI-005"],
            "summary": (
                "Trình thiết kế trường mở rộng động (CORE+EXT) cho các thực thể nghiệp vụ mà không cần tạo migration DB mới, "
                "tự động tích hợp nút Mở rộng độc lập và ẩn/hiện cột `ext__*` trên bảng danh sách."
            ),
            "goal": "Giúp doanh nghiệp tự bổ sung trường thông tin đặc thù (số hợp đồng, mã dự án, người duyệt phụ) vào màn hình chuẩn mà không phải sửa code.",
            "capabilities": [
                "Chọn thực thể nghiệp vụ đã đăng ký (`RECON_DF_ENTITY`), quản lý các Tab/Section bố cục (`RECON_DF_LAYOUT`).",
                "Thêm trường mở rộng (`RECON_DF_FIELD`) với đa dạng kiểu nhập (Text, Number, Decimal, Date, Select từ Lookup, Checkbox), luật bắt buộc và độ rộng cột.",
                "Tách biệt rõ trường lõi CORE (không được xóa) và trường mở rộng EXT (lưu JSON có kiểm định schema).",
                "Tự động xuất hiện trên Modal chi tiết đủ 100% trường EXT và trong nút Ẩn/hiện cột trên bảng danh sách (`UI-006`).",
            ],
            "data_contract": [
                "Mọi trường EXT sử dụng tiền tố ổn định `ext__<field_key>` khi trải phẳng lên lưới dữ liệu để không bao giờ va chạm cột lõi.",
                "Validate kiểu dữ liệu và giá trị bắt buộc của trường EXT ở tầng runtime trước khi lưu.",
            ],
            "security_rules": [
                "Chỉ ADMIN được thiết kế cấu trúc Form; không cho phép định nghĩa công thức/biểu thức thực thi mã tùy ý.",
                "Sanitize `field_key` chỉ nhận `[a-z0-9_]` để chống injection vào JSON path hoặc khóa HTML.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Đổi kiểu dữ liệu của trường EXT đang có dữ liệu thật từ Text sang Number",
                    severity="HIGH",
                    detail="Gây lỗi parse dữ liệu cũ khi người dùng mở bản ghi lịch sử.",
                    guard="Khóa đổi kiểu dữ liệu không tương thích khi trường đã có giá trị lưu trữ; hướng dẫn tạo trường mới và ẩn trường cũ.",
                ),
                _pitfall(
                    title="Thiếu trường EXT trên Modal nhập liệu hoặc bị trộn lẫn vào giữa cột lõi trên bảng",
                    severity="MEDIUM",
                    detail="Người dùng không nhập đủ trường mở rộng hoặc mất định hướng trên lưới (`UI-006`).",
                    guard="Bắt buộc Modal hiển thị đủ 100% trường EXT đang bật và lưới luôn xếp Cột bảng trước, Cột mở rộng sau.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Dùng ID chuỗi tĩnh cho các nút thêm Tab/Field sinh động trên Canvas",
                    severity="HIGH",
                    detail="Phát sinh ReferenceError khi tải trang (`CAND-UI-005`).",
                    guard="Dùng 100% dictionary ID với `ALL` cho các phần tử động trên Canvas và Property Panel.",
                ),
                _pitfall(
                    title="Cập nhật thuộc tính trường chỉ đổi state trên trình duyệt mà không ghi DB",
                    severity="HIGH",
                    detail="Mất toàn bộ thiết kế khi chuyển thực thể hoặc làm mới trang (`UI-011`).",
                    guard="Lưu nguyên tử cấu trúc Tab/Section/Field và đồng bộ lại Store ngay sau khi lưu thành công.",
                ),
            ],
        },
        # 23. Data Model Explorer
        {
            "code": "SCR_DATA_MODEL_EXPLORER",
            "title": "Data Model Explorer — Tự động Quét Schema, Drift và Sơ đồ ER",
            "archetype_code": "DATA_MODEL_ER",
            "ux_pattern": "Read-Only Schema Catalog + Drift Checker + Interactive ER Diagram + History Timeline",
            "routes": ["/data-model"],
            "page_files": ["app/ui/pages/data_model.py"],
            "menu_codes": ["data_model"],
            "roles": ["ADMIN"],
            "tables": ["RECON_APP_SETTING"],
            "services": ["app.services.data_model", "app.services.perm"],
            "related_lessons": ["DB-002", "UI-009", "UI-010", "UI-013"],
            "summary": (
                "Màn hình chỉ đọc tự động giới thiệu toàn bộ cấu trúc CSDL theo phân hệ, kiểm tra độ lệch (Drift) "
                "giữa metadata code với DB thật, xem lịch sử thay đổi schema và sơ đồ quan hệ ER tương tác."
            ),
            "goal": "Biến mô hình dữ liệu thành tài liệu sống luôn đồng bộ 100% với mã nguồn và phát hiện ngay mọi sai lệch migration.",
            "capabilities": [
                "Duyệt toàn bộ bảng, cột, kiểu dữ liệu, PK, FK, Unique, Index và mô tả nghiệp vụ theo từng phân hệ.",
                "Nút Đồng bộ schema (check live drift) đối chiếu trực tiếp `schema-manifest.json` với CSDL đang chạy và báo rõ bảng/cột thừa thiếu.",
                "Sơ đồ ER trực quan theo phân hệ cho phép chọn bảng để tô sáng các quan hệ khóa ngoại liên kết.",
                "Tab Lịch sử tiến hóa schema đọc từ `schema-history.json` theo từng migration.",
            ],
            "data_contract": [
                "Nguồn sự thật đến từ `app/db/metadata.py` được introspect ra `docs/data-model/schema-manifest.json` và commit vào git.",
                "Trang tuyệt đối CHỈ ĐỌC (READ-ONLY): không cho sửa schema hay chạy DDL từ giao diện web.",
            ],
            "security_rules": [
                "Chỉ cấp quyền xem cho ADMIN; không lộ dữ liệu nghiệp vụ trong bảng, chỉ hiển thị cấu trúc metadata.",
                "Chặn hoàn toàn thao tác sinh hoặc thực thi lệnh DDL từ web để bảo vệ toàn vẹn CSDL.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Quên chạy schema-introspect sau khi thêm bảng/cột mới ở task khác",
                    severity="HIGH",
                    detail="Tài liệu Data Model Explorer bị cũ, gây lệch thông tin cho cả đội kỹ thuật và AI.",
                    guard="Bắt buộc chạy `uv run poe schema-introspect --check` trong CI và quy trình đóng task.",
                ),
                _pitfall(
                    title="Cho phép nút Đồng bộ tự động chạy ALTER TABLE sửa drift trên production",
                    severity="HIGH",
                    detail="Gây rủi ro mất dữ liệu nghiêm trọng nếu tự động thay đổi schema không qua kiểm duyệt.",
                    guard="Giữ trang Data Model 100% chỉ đọc; mọi chỉnh sửa schema chỉ đi qua Alembic migration có review.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Quét reflection trực tiếp toàn bộ DB trong mỗi lần mở trang",
                    severity="HIGH",
                    detail="Chậm nhiều giây đặc biệt khi chạy trên Oracle qua VPN.",
                    guard="Đọc tức thì từ manifest JSON đã sinh sẵn; chỉ chạy live inspection khi người dùng bấm Đồng bộ schema.",
                ),
                _pitfall(
                    title="Vẽ sơ đồ ER tất cả 90+ bảng cùng một lúc trên một canvas",
                    severity="MEDIUM",
                    detail="Sơ đồ rối chữ chồng lên nhau, không thể đọc được.",
                    guard="Mặc định lọc sơ đồ ER theo từng phân hệ nghiệp vụ và cho phép thu gọn/phóng to.",
                ),
            ],
        },
        # 24. Users, Roles, Menus, SSO & Account
        {
            "code": "SCR_USERS_ROLES_MENUS_SSO",
            "title": "Quản trị Người dùng, Vai trò RBAC, Menu động, Multi-SSO và Tài khoản",
            "archetype_code": "RBAC_ADMIN",
            "ux_pattern": "Admin Suite (Master-Detail Users | Role-Menu Matrix | Menu Hierarchy | SSO Flow & Profile)",
            "routes": ["/users", "/roles", "/menus", "/sso-flow", "/account"],
            "page_files": [
                "app/ui/pages/users.py",
                "app/ui/pages/roles.py",
                "app/ui/pages/menus.py",
                "app/ui/pages/sso_flow.py",
                "app/ui/pages/account.py",
            ],
            "menu_codes": ["user", "role", "menu_admin", "sso_flow"],
            "roles": ["ADMIN"],
            "tables": [
                "RECON_USER",
                "RECON_USER_ROLE",
                "RECON_ROLE",
                "RECON_ROLE_MENU",
                "RECON_MENU",
                "RECON_MENU_GROUP",
                "RECON_SSO_PROVIDER",
                "RECON_USER_IDENTITY",
                "RECON_LOGIN_LOG",
            ],
            "services": [
                "app.services.user",
                "app.services.role",
                "app.services.menu_admin",
                "app.services.menu_sync",
                "app.services.sso_provider",
                "app.services.telegram_notify",
            ],
            "related_lessons": ["SEC-001", "UI-008", "UI-009", "UI-014"],
            "summary": (
                "Cụm quản trị định danh và phân quyền toàn hệ thống: quản lý tài khoản, ma trận Vai trò-Menu động, "
                "cấu hình cây Menu, tích hợp Multi-SSO (OIDC/SAML/OAuth2) và trang hồ sơ cá nhân/đổi mật khẩu."
            ),
            "goal": "Đảm bảo quản trị truy cập chặt chẽ theo nguyên tắc đặc quyền tối thiểu, hỗ trợ cả đăng nhập nội bộ lẫn SSO doanh nghiệp.",
            "capabilities": [
                "Quản trị Người dùng (`/users`): tạo, gán vai trò, khóa/mở khóa, đặt lại mật khẩu tạm và xuất danh sách người dùng.",
                "Quản trị Vai trò (`/roles`): ma trận bật/tắt quyền menu theo vai trò, khóa không cho sửa/xóa vai trò hệ thống `ADMIN`.",
                "Quản trị Menu (`/menus`): đồng bộ từ code (`app/ui/menus.py`), đổi nhãn/thứ tự, ẩn tạm các menu có `hideable=Y`.",
                "Kiến trúc Multi-SSO (`/sso-flow`): cấu hình nhiều nhà cung cấp SSO, liên kết danh tính (`RECON_USER_IDENTITY`) và theo dõi luồng xác thực.",
                "Tài khoản cá nhân (`/account`): đổi mật khẩu hiện tại, cấu hình nhận cảnh báo cá nhân (Telegram) và xem phiên đăng nhập.",
            ],
            "data_contract": [
                "Mọi thao tác khóa tài khoản, đổi mật khẩu hoặc thu hồi vai trò đều tăng `SESSION_VERSION` để vô hiệu ngay lập tức các phiên cũ.",
                "Danh sách menu cốt lõi đồng bộ một chiều từ code vào DB qua `menu_sync` để không bao giờ mất menu quản trị.",
            ],
            "security_rules": [
                "Chặn Admin tự khóa hoặc tự gỡ vai trò ADMIN của tài khoản quản trị cuối cùng đang hoạt động.",
                "Băm mật khẩu bằng `argon2id`, mã hóa `client_secret` SSO bằng Fernet và ghi Audit Log cho mọi thay đổi quyền.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Cho phép xóa hoặc khóa tài khoản ADMIN duy nhất còn hoạt động",
                    severity="HIGH",
                    detail="Hệ thống bị khóa chết quyền quản trị (admin lockout).",
                    guard="Kiểm tra ở Service luôn còn tối thiểu 1 tài khoản ADMIN đang kích hoạt trước khi cho khóa hoặc gỡ vai trò.",
                ),
                _pitfall(
                    title="Đổi mật khẩu hoặc khóa tài khoản nhưng phiên trình duyệt cũ vẫn dùng tiếp được",
                    severity="HIGH",
                    detail="Tài khoản đã bị thu hồi quyền vẫn thực hiện được thao tác đến khi cookie hết hạn.",
                    guard="Tăng `SESSION_VERSION` trong DB và đối chiếu `SESSION_VERSION` ở mỗi request trên Flask `before_request`.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Che giấu menu ở sidebar nhưng quên kiểm tra `effective_menus` ở trang đích và Service",
                    severity="HIGH",
                    detail="Người dùng gõ trực tiếp URL hoặc gọi callback Dash vẫn truy cập được màn quản trị.",
                    guard="Kiểm tra quyền menu ở cả đầu hàm layout trang lẫn trong mọi hàm Service.",
                ),
                _pitfall(
                    title="Lệch hàng dọc giữa Switch kích hoạt và ô nhập liệu trong form cấu hình SSO/User",
                    severity="MEDIUM",
                    detail="Làm giao diện form bị xộc xệch (`UI-008`).",
                    guard="Áp dụng lớp canh giữa hàng dọc chuẩn cho Switch và Checkbox đứng cùng hàng với TextInput/Select.",
                ),
            ],
        },
        # 25. System Settings, Notifications & Queue Health
        {
            "code": "SCR_SYSTEM_SETTINGS_NOTIF_QUEUE",
            "title": "Cài đặt Hệ thống, Trung tâm Thông báo và Sức khỏe Worker",
            "archetype_code": "OPS_CONSOLE",
            "ux_pattern": "Tabbed System Config + Notification Inbox + Real-Time Worker Queue Health Monitor",
            "routes": ["/settings", "/notifications", "/queue-health"],
            "page_files": [
                "app/ui/pages/settings.py",
                "app/ui/pages/notifications.py",
                "app/ui/pages/queue_health.py",
            ],
            "menu_codes": ["system_settings", "notifications", "queue_health"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR", "VIEWER"],
            "tables": ["RECON_APP_SETTING", "RECON_EMAIL_TEMPLATE", "RECON_NOTIFICATION", "RECON_NOTIFICATION_PREF", "RECON_RUN_QUEUE"],
            "services": [
                "app.services.smtp_settings",
                "app.services.telegram_notify",
                "app.services.export_retention",
                "app.services.report_timeouts",
                "app.services.notification",
                "app.services.worker_health",
            ],
            "related_lessons": ["DB-002", "SEC-001", "UI-008", "UI-013"],
            "summary": (
                "Cụm vận hành hệ thống: cấu hình SMTP, Telegram, ngưỡng timeout/retention (`/settings`), "
                "trung tâm thông báo trong ứng dụng kèm tùy chọn nhận tin (`/notifications`) và giám sát hàng đợi Worker (`/queue-health`)."
            ),
            "goal": "Cung cấp bảng điều khiển vận hành tập trung để cấu hình kênh gửi tin, quản lý thông báo cá nhân và giám sát độ khỏe tiến trình nền.",
            "capabilities": [
                "Cài đặt hệ thống (`/settings`): cấu hình SMTP (có nút gửi thử), Bot Telegram (token mã hóa Fernet), timeout báo cáo và chính sách giữ tệp xuất.",
                "Trung tâm thông báo (`/notifications`): xem tất cả/chưa đọc, đánh dấu đã đọc đơn lẻ hoặc tất cả, điều hướng tới đối tượng liên quan và thiết lập kênh nhận theo loại sự kiện.",
                "Sức khỏe hàng đợi (`/queue-health`): hiển thị trạng thái nhịp tim Worker, số job READY/RUNNING/FAILED, hàng đợi xuất báo cáo và lịch sử lỗi gần nhất.",
            ],
            "data_contract": [
                "Tất cả cấu hình hệ thống lưu dạng khóa-giá trị có kiểu trong `RECON_APP_SETTING`; các trường bí mật (SMTP password, Telegram token) mã hóa Fernet.",
                "Trạng thái sức khỏe Worker tính theo mốc heartbeat so với ngưỡng cảnh báo (không dựa vào biến RAM nội bộ của tiến trình web).",
            ],
            "security_rules": [
                "Trang `/settings` chỉ mở cho ADMIN; mọi người dùng chỉ được đọc và đánh dấu đã đọc thông báo của chính mình.",
                "Không trả mật khẩu SMTP hoặc token Telegram về client; chỉ trả trạng thái đã cấu hình.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Người dùng chạy đối soát khi Worker bị dừng nhưng không hề nhận được cảnh báo",
                    severity="HIGH",
                    detail="Phiên chạy nằm mãi ở trạng thái QUEUED làm đội vận hành chờ đợi vô ích.",
                    guard="Theo dõi nhịp tim Worker tại `/queue-health` và hiển thị cảnh báo trạng thái Worker khi bị trễ nhịp.",
                ),
                _pitfall(
                    title="Đánh dấu đã đọc nhầm thông báo của người dùng khác qua ID truyền từ client",
                    severity="HIGH",
                    detail="Lỗi IDOR làm người dùng khác bỏ lỡ thông báo phê duyệt hoặc lỗi hệ thống.",
                    guard="Mọi câu lệnh UPDATE trên `RECON_NOTIFICATION` bắt buộc có điều kiện `AND USER_ID = ctx.user_id`.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Poll thông báo trên shell gây lỗi ở các trang không có shell (login/reset-password)",
                    severity="HIGH",
                    detail="Callback gắn `dcc.Interval` với biểu tượng chuông không tồn tại ở trang đăng nhập (`CAND-UI-005`).",
                    guard="Giữ placeholder hoặc tách cơ chế poll không phụ thuộc vào phần tử chỉ có ở trang đã đăng nhập.",
                ),
                _pitfall(
                    title="Gửi thử SMTP không đặt timeout socket",
                    severity="MEDIUM",
                    detail="Máy chủ mail không phản hồi làm treo request kiểm tra cấu hình.",
                    guard="Đặt timeout kết nối 10 giây và hiển thị trạng thái đang gửi thử rõ ràng (`UI-013`).",
                ),
            ],
        },
        # 26. Auth & Session Flow (Login, Forgot/Reset Password, Forbidden, Suspended)
        {
            "code": "SCR_AUTH_SESSION_FLOW",
            "title": "Luồng Xác thực, Khôi phục Mật khẩu và Trang Chặn Truy cập",
            "archetype_code": "AUTH_FLOW",
            "ux_pattern": "Shellless Centered Auth Card + Secure Reset Token Flow + Access Error States",
            "routes": ["/login", "/forgot-password", "/reset-password", "/forbidden", "/suspended"],
            "page_files": [
                "app/ui/pages/login.py",
                "app/ui/pages/forgot_password.py",
                "app/ui/pages/reset_password.py",
                "app/ui/pages/forbidden.py",
                "app/ui/pages/suspended.py",
            ],
            "menu_codes": [],
            "roles": ["PUBLIC", "ADMIN", "TEMPLATE_OWNER", "OPERATOR", "VIEWER"],
            "tables": ["RECON_USER", "RECON_LOGIN_LOG", "RECON_PASSWORD_RESET_TOKEN", "RECON_SSO_PROVIDER"],
            "services": ["app.services.user", "app.services.password_reset", "app.services.sso_provider", "app.services.smtp_settings"],
            "related_lessons": ["SEC-001", "UI-007", "CAND-UI-005"],
            "summary": (
                "Cụm màn hình xác thực không dùng AppShell: đăng nhập tài khoản nội bộ hoặc nút SSO doanh nghiệp, "
                "quên/đặt lại mật khẩu bằng token một lần có hạn và các trang thông báo 403/tài khoản bị tạm khóa."
            ),
            "goal": "Bảo vệ cổng vào ứng dụng đạt chuẩn bảo mật doanh nghiệp với trải nghiệm đăng nhập và khôi phục mật khẩu rõ ràng.",
            "capabilities": [
                "Trang Đăng nhập (`/login`): đăng nhập username/mật khẩu nội bộ và tự hiển thị các nút nhà cung cấp SSO đang kích hoạt.",
                "Quên mật khẩu (`/forgot-password`) và Đặt lại mật khẩu (`/reset-password`): sinh token ngẫu nhiên băm trong DB, hết hạn ngắn và chỉ dùng 1 lần.",
                "Trang Không đủ quyền (`/forbidden`) và Tài khoản tạm khóa (`/suspended`): giải thích rõ nguyên nhân và nút quay lại an toàn.",
            ],
            "data_contract": [
                "Token đặt lại mật khẩu chỉ lưu dạng hash trong `RECON_PASSWORD_RESET_TOKEN` và đánh dấu `USED_AT` ngay khi sử dụng.",
                "Mọi lượt đăng nhập thành công/thất bại ghi vào `RECON_LOGIN_LOG` (không ghi mật khẩu).",
            ],
            "security_rules": [
                "Khóa tài khoản tạm thời sau `LOGIN_MAX_FAILS` lần sai liên tiếp; thông báo lỗi chung không tiết lộ tài khoản có tồn tại hay không.",
                "Cookie phiên đặt `HttpOnly`, `SameSite=Lax`, thời hạn `SESSION_HOURS`; chỉ điều hướng về đường dẫn nội bộ hợp lệ (chống Open Redirect).",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Cho phép dùng lại link đặt lại mật khẩu nhiều lần hoặc không có hạn sử dụng",
                    severity="HIGH",
                    detail="Email cũ bị lộ có thể bị dùng lại để chiếm đoạt tài khoản về sau.",
                    guard="Đặt thời hạn token ngắn (15-30 phút), vô hiệu ngay sau lần dùng đầu tiên và tăng `SESSION_VERSION`.",
                ),
                _pitfall(
                    title="Tạo vòng lặp chuyển hướng vô hạn khi người dùng chưa đăng nhập hoặc bị khóa mở trang chủ",
                    severity="HIGH",
                    detail="Trình duyệt báo ERR_TOO_MANY_REDIRECTS và không vào được trang đăng nhập.",
                    guard="Whitelist rõ `/login`, `/forgot-password`, `/reset-password`, `/suspended`, `/health`, `/assets` khỏi bộ lọc bắt buộc đăng nhập.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Lưu mật khẩu vào URL query hoặc log debug khi xảy ra lỗi xác thực",
                    severity="HIGH",
                    detail="Lộ trực tiếp mật khẩu trong lịch sử trình duyệt và tập tin log máy chủ.",
                    guard="Chỉ gửi mật khẩu qua POST body/callback an toàn và tuyệt đối không đưa giá trị mật khẩu vào log.",
                ),
                _pitfall(
                    title="Chấp nhận tham số `next=https://evil.example` sau khi đăng nhập thành công",
                    severity="HIGH",
                    detail="Lỗ hổng Open Redirect chuyển người dùng sang trang giả mạo.",
                    guard="Chỉ chấp nhận đường dẫn tương đối bắt đầu bằng một dấu `/` và không chứa `//` hay scheme.",
                ),
            ],
        },
        # 27. AI Engineering Playbook & Screen Knowledge Base (Task 999)
        {
            "code": "SCR_AI_PLAYBOOK",
            "title": "Kho Tri thức AI Engineering Playbook, Screen Blueprints và Xuất gói Đa-AI",
            "archetype_code": "PLAYBOOK_STUDIO",
            "ux_pattern": "Segmented Hub + Master Tabulator + 3-Tab Detail (Pitfalls | Stack Prompt Builder | Cross-AI Preview)",
            "routes": ["/ai-playbook"],
            "page_files": ["app/ui/pages/ai_playbook.py"],
            "menu_codes": ["ai_playbook"],
            "roles": ["ADMIN", "TEMPLATE_OWNER"],
            "tables": ["RECON_KB_PROJECT", "RECON_KB_ITEM", "RECON_KB_ITEM_REVISION"],
            "services": ["app.services.ai_playbook", "app.services.perm"],
            "related_lessons": ["DB-002", "SEC-001", "UI-009", "UI-010", "UI-013", "UI-014", "UI-015"],
            "summary": (
                "Kho tri thức chuẩn hóa cách xây dựng dự án phần mềm bằng AI theo 3 tầng UNIVERSAL/STACK_PACK/PROJECT_LOCAL, "
                "quản lý Hồ sơ Màn hình kèm Cảnh báo Lỗi, sinh Prompt Đa-Stack và đóng gói Starter Kit chuẩn cho 5 hệ AI."
            ),
            "goal": "Tích lũy và tái sử dụng toàn bộ kỷ luật kỹ thuật, bài học thực chiến và hồ sơ màn hình sang mọi dự án mới chỉ bằng một lượt đóng gói.",
            "capabilities": [
                "Chuyển nhanh 2 phân khu: Khung Chuẩn Dự Án (8 trụ cột) và Thư viện Màn hình Thực chiến (Screen Blueprints) kèm cảnh báo Screen Drift.",
                "Tab 1: Xem hồ sơ kiến trúc, route/bảng/bài học liên kết và 2 khung Cảnh báo Lỗi Nghiệp vụ và Kỹ thuật tách biệt.",
                "Tab 2: Trình sinh Prompt Đa-Stack cho phép chọn Tech Stack đích, điền biến mẫu và sao chép Prompt có tự động nhúng danh sách Cảnh báo Lỗi.",
                "Tab 3: Xem trước cấu hình biên dịch cho 5 hệ AI (`AGENTS.md`, `CLAUDE.md`, `.cursor/rules/*.mdc`, Copilot, Windsurf/Cline) và lịch sử phiên bản có khôi phục.",
                "Đồng bộ tự động từ Repo (không ghi đè phần người dùng chỉnh sửa), Nhập/Gộp gói `kb-bundle.json` đa dự án và Đóng gói `.zip` kèm `kb-explorer.html` offline.",
            ],
            "data_contract": [
                "Khóa duy nhất `(PROJECT_CODE, CODE)`, hỗ trợ thăng hạng từ `PROJECT_LOCAL` lên `STACK_PACK` hoặc `UNIVERSAL`.",
                "Mỗi lần sửa tạo bản chụp `RECON_KB_ITEM_REVISION` và tăng `ITEM_VERSION` kèm khóa lạc quan `ROW_VERSION`.",
            ],
            "security_rules": [
                "ADMIN và TEMPLATE_OWNER được xem, sinh Prompt và tải gói; chỉ ADMIN được tạo, sửa, xóa, thăng hạng, đồng bộ và nhập gói.",
                "Escape toàn bộ nội dung HTML trong `kb-explorer.html` xuất ra và quét chặn bí mật khi nhập gói `kb-bundle.json`.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Đồng bộ tự động từ mã nguồn ghi đè mất Cảnh báo Lỗi và Prompt do đội kỹ thuật đã tinh chỉnh",
                    severity="HIGH",
                    detail="Làm mất toàn bộ tri thức thực chiến quý giá sau mỗi lần bấm Đồng bộ Repo.",
                    guard="Đồng bộ chỉ cập nhật trường metadata tĩnh tự quét (routes, services, related_lessons) và thêm màn mới, bảo toàn 100% nội dung đã chỉnh sửa.",
                ),
                _pitfall(
                    title="Xuất gói dự án mới mang theo các mục PROJECT_LOCAL đặc thù của dự án cũ",
                    severity="MEDIUM",
                    detail="Gây nhiễu ngữ cảnh AI ở dự án mới vì chứa tên bảng và nghiệp vụ không liên quan.",
                    guard="Mặc định gói xuất chỉ gồm UNIVERSAL + Stack Pack đã chọn; chỉ đính kèm Screen Blueprint tham chiếu khi người dùng chọn rõ.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Dùng innerHTML thô khi hiển thị Prompt hoặc Markdown trong kb-explorer.html offline",
                    severity="HIGH",
                    detail="Phát sinh lỗ hổng XSS khi nội dung Prompt chứa thẻ `<script>` hoặc chuỗi HTML ví dụ.",
                    guard="Escape 100% ký tự đặc biệt HTML và gắn nội dung bằng `textContent` trong cả Web UI lẫn file tĩnh xuất ra.",
                ),
                _pitfall(
                    title="Tách thanh nút Đồng bộ / Nhập gói / Thêm mục / Đóng gói thành nhiều hàng gây chật màn hình",
                    severity="MEDIUM",
                    detail="Vi phạm chuẩn toolbar gọn 1 hàng (`UI-014`) và làm hẹp bảng Master ở 1366x768.",
                    guard="Gom toàn bộ cụm nút trên 1 hàng duy nhất phân nhóm bằng dấu `|` và khóa cuộn độc lập 2 cột bằng `minmax(0, 1fr)`.",
                ),
            ],
        },
        # 28. AI Data Analyst — Semantic BI Copilot (Tasks 1003, 1012)
        {
            "code": "SCR_AI_ANALYST",
            "title": "AI Data Analyst — Trợ lý Phân tích Dữ liệu Multi-LLM trên Semantic Layer",
            "archetype_code": "SEMANTIC_BI_COPILOT",
            "ux_pattern": "3-Pane Copilot Workspace (Session History & Model Scope | NL2Semantics Stream & Matrix/Chart | Explainability, SQL & Verified Queries)",
            "routes": ["/ai-analyst"],
            "page_files": ["app/ui/pages/ai_analyst.py"],
            "menu_codes": ["ai_analyst"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR", "VIEWER"],
            "tables": [
                "RECON_AI_ANALYST_SESSION",
                "RECON_AI_ANALYST_MSG",
                "RECON_AI_ANALYST_MODEL_CFG",
                "RECON_AI_ANALYST_VERIFIED_Q",
            ],
            "services": [
                "app.services.ai_analyst",
                "app.services.semantic_query",
                "app.services.perm",
            ],
            "engines": [
                "app.engine.ai_analyst_planner",
                "app.engine.ai_analyst_export",
                "app.engine.ocr_llm",
            ],
            "schemas": [
                "app.schemas.ai_analyst",
                "app.schemas.semantic_query",
            ],
            "repos": ["app.repo.ai_analyst_repo"],
            "related_lessons": ["CAND-SQL-001", "SEC-001", "UI-010", "UI-012", "UI-013", "UI-014"],
            "summary": (
                "Trợ lý phân tích BI tự phục vụ đa mô hình LLM (Ollama Local và OpenAI-compatible có fallback tự động) "
                "chuyển câu hỏi ngôn ngữ tự nhiên thành SemanticQueryIntent qua Semantic SQL Guard, hiển thị biểu đồ, bảng chéo Matrix và xuất Excel/Word."
            ),
            "goal": "Cho phép người dùng nghiệp vụ đặt câu hỏi tiếng Việt trên Semantic Model đã phát hành để nhận số liệu, biểu đồ, bảng chéo và lời giải thích có kiểm chứng bảo mật RLS mà tuyệt đối không cho LLM sinh SQL thô.",
            "capabilities": [
                "Quản lý phiên hội thoại phân tích (`RECON_AI_ANALYST_SESSION`) gắn với một Semantic Model đã phát hành, chọn nhà cung cấp Multi-LLM (Ollama Local hoặc OpenAI-compatible kèm `FALLBACK_PROVIDER_ID` và mức Thinking).",
                "Kiến trúc NL2Semantics 2 bước: LLM chỉ sinh `SemanticQueryIntent` có cấu trúc (hỗ trợ `FilterGroup` lồng `AND`/`OR`, bộ lọc sau gộp `HAVING`, phép tính dẫn xuất `PCT_OF_TOTAL`, so sánh kỳ `PERIOD_OVER_PERIOD`, xếp hạng `ROW_NUMBER` theo nhóm `rank_spec`), sau đó biên dịch qua `resolve_semantic_plan` -> `semantic_sql` -> `check_report_sql`.",
                "Tăng độ chính xác ngữ nghĩa bằng Value Indexing (`sample_values` cho trường phân loại), bộ câu hỏi mẫu đã kiểm chứng (`RECON_AI_ANALYST_VERIFIED_Q`) bơm làm few-shot và phản hồi minh bạch `warnings[]` hoặc trạng thái `CLARIFY` / `UNSUPPORTED`.",
                "Hiển thị trực quan đa chế độ (`kpi`, `bar`, `line`, `pie`, `table`, bảng xoay 2 chiều `matrix` có tổng dòng/cột), drawer Giải thích truy vấn (SQL tham số hóa, trường đã dùng, RLS áp dụng) và xuất báo cáo `.xlsx` / `.docx` có kiểm quyền chủ phiên.",
            ],
            "data_contract": [
                "LLM hoàn toàn không sinh chuỗi SQL trực tiếp; 100% truy vấn đi qua tầng biên dịch Semantic Layer có bind param, giới hạn dòng an toàn và cưỡng chế Row-Level Security theo `ctx`.",
                "Bộ nhớ đệm kết quả truy vấn phiên phân tích bắt buộc phân tách theo khóa `(msg_id, username)` để không rò rỉ dữ liệu RLS giữa các người dùng khác nhau, và mọi giá trị tiền tệ giữ chuẩn `Decimal` khi xoay `matrix` hoặc xuất file.",
            ],
            "security_rules": [
                "Kiểm tra quyền sở hữu phiên (`SESSION.USERNAME == ctx.username` hoặc `ADMIN` theo chính sách đọc) trên mọi thao tác xem tin nhắn, ghim Verified Query và tải tệp xuất `.xlsx`/`.docx` (chống IDOR).",
                "Chỉ `ADMIN` và `TEMPLATE_OWNER` được bật/sửa cấu hình mô hình AI (`RECON_AI_ANALYST_MODEL_CFG`) và quản trị kho Verified Queries; khóa secrets API key qua Fernet, không trả khóa ra UI hay prompt log.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Cho LLM tự viết SQL thô dẫn tới bịa tên cột, sai đường JOIN fan-out hoặc vượt rào RLS",
                    severity="HIGH",
                    detail="Text-to-SQL trực tiếp dễ sinh phép JOIN nhân bản dòng làm sai tổng tiền kế toán hoặc bỏ sót điều kiện phân quyền đơn vị.",
                    guard="Khóa cứng kiến trúc NL2Semantics: LLM chỉ trả `SemanticQueryIntent` trên danh mục trường/measure đã duyệt, mọi SQL đều do `semantic_sql` sinh kèm RLS và `check_report_sql`.",
                ),
                _pitfall(
                    title="Âm thầm bỏ điều kiện lọc hoặc phép tính nâng cao mà LLM sinh sai tên trường",
                    severity="HIGH",
                    detail="Nếu hệ thống lặng lẽ lờ đi bộ lọc lỗi và vẫn trả bảng số liệu, lãnh đạo sẽ hiểu nhầm kết quả đã được lọc đúng yêu cầu.",
                    guard="Trả mảng `warnings[]` hiển thị rõ trên thẻ kết quả hoặc chuyển sang trạng thái `CLARIFY` / `UNSUPPORTED` yêu cầu người dùng xác nhận lại điều kiện.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Cache kết quả dữ liệu chỉ theo msg_id mà không kèm ngữ cảnh người dùng RLS",
                    severity="HIGH",
                    detail="Hai người dùng có phạm vi đơn vị RLS khác nhau có thể đọc nhầm tập dòng đã cache của nhau.",
                    guard="Định danh khóa cache theo `(msg_id, username)` kết hợp kiểm tra quyền sở hữu phiên trước khi đọc cache và xuất tệp.",
                ),
                _pitfall(
                    title="Gọi LLM suy luận lâu trên giao diện mà không có cơ chế fallback provider và chỉ báo tiến trình",
                    severity="MEDIUM",
                    detail="Khi endpoint LLM chính quá tải hoặc ngắt kết nối, giao diện bị treo không rõ trạng thái (`UI-013`).",
                    guard="Đặt timeout rõ ràng trên `ocr_llm`, tự động chuyển sang `FALLBACK_PROVIDER_ID` khi cấu hình cho phép và hiển thị trạng thái đang phân tích trên luồng hội thoại.",
                ),
            ],
        },
        # 29. Ops Incidents, Telemetry & Multi-View Ticket Workflow (Tasks 1004..1011)
        {
            "code": "SCR_OPS_INCIDENTS_WORKFLOW",
            "title": "Trung tâm Giám sát Sự cố Vận hành, Telemetry và Quản trị Ticket Đa Chế độ",
            "archetype_code": "OPS_INCIDENT_WORKFLOW",
            "ux_pattern": "Dual-Portal Incident Suite (/ops-incidents & /my-incidents) + Shared Multi-View Workspace (Chat Rail | Table | Kanban | Monthly Calendar | Analytics) + Detail Drawer",
            "routes": ["/ops-incidents", "/my-incidents"],
            "page_files": [
                "app/ui/pages/ops_incidents.py",
                "app/ui/pages/my_incidents.py",
            ],
            "ui_components": ["app/ui/components/ops_ticket_view.py"],
            "menu_codes": ["ops_incidents", "my_incidents"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR", "VIEWER"],
            "tables": [
                "RECON_SYS_EVENT_LOG",
                "RECON_SUPPORT_TICKET",
                "RECON_SUPPORT_COMMENT",
                "RECON_SUPPORT_ATTACHMENT",
                "RECON_SUPPORT_COLLAB",
                "RECON_SUPPORT_CHECKLIST",
                "RECON_SUPPORT_EXT_REQ",
                "RECON_SUPPORT_EVENT",
            ],
            "services": [
                "app.services.ops_incident",
                "app.services.notification",
                "app.services.lookup",
                "app.services.perm",
            ],
            "engines": [
                "app.engine.ops_telemetry",
                "app.engine.bug_workflow",
                "app.engine.bug_sla",
                "app.engine.bug_calendar",
                "app.engine.bug_analytics",
                "app.engine.bug_export",
            ],
            "schemas": ["app.schemas.ops_incident"],
            "repos": ["app.repo.ops_incident_repo"],
            "related_lessons": ["DB-002", "SEC-001", "UI-010", "UI-012", "UI-013", "UI-014", "UI-015"],
            "summary": (
                "Hệ thống khép kín giám sát nhật ký thực thi và lỗi tự động kèm `ERROR_FINGERPRINT`, hộp thoại báo lỗi toàn cục dán ảnh `Ctrl+V`, "
                "cùng không gian quản trị Ticket hỗ trợ 5 góc nhìn (Chat, Bảng, Kanban, Lịch tháng, Thống kê SLA), cây cha-con và phê duyệt gia hạn."
            ),
            "goal": "Kết nối trực tiếp tín hiệu lỗi vận hành thực tế (`RECON_SYS_EVENT_LOG`) với quy trình xử lý sự cố và công việc có cam kết SLA, phê duyệt Maker-Checker và phân tích hiệu suất đội ngũ.",
            "capabilities": [
                "Thu thập tự động nhật ký thực thi & lỗi hệ thống (`@service` `request_id`, gom nhóm theo `ERROR_FINGERPRINT`, khử sạch secret) và cho phép tạo nhanh Ticket sự cố gắn thẳng mã vết lỗi.",
                "Nút Báo lỗi toàn cục trên AppShell hỗ trợ dán ảnh chụp màn hình trực tiếp từ clipboard (`Ctrl+V`), đính kèm tệp có kiểm định magic bytes và trang `/my-incidents` để người dùng theo dõi yêu cầu liên quan.",
                "Component dùng chung `ops_ticket_view.py` đồng bộ bộ lọc trên 5 chế độ xem: Luồng trao đổi (Chat Rail), Bảng Tabulator, Bảng kéo thả trạng thái Kanban, Lịch tháng 7 cột theo hạn xử lý (`bug_calendar`) và Bảng phân tích KPI/SLA (`bug_analytics`) kèm xuất Excel/CSV an toàn.",
                "Quản trị chiều sâu công việc: phân rã cây Ticket cha-con có tự động cuộn tiến độ phần trăm (`ROLLUP_PROGRESS`), danh sách việc con (`RECON_SUPPORT_CHECKLIST`), người phối hợp (`RECON_SUPPORT_COLLAB`), luồng duyệt phương án và yêu cầu xin gia hạn hạn chót (`RECON_SUPPORT_EXT_REQ`).",
            ],
            "data_contract": [
                "Mọi chuyển đổi trạng thái Ticket tuân thủ máy trạng thái thuần trong `bug_workflow`, kiểm tra khóa lạc quan `ROW_VERSION` và ghi dòng sự kiện bất biến vào `RECON_SUPPORT_EVENT` cùng `RECON_AUDIT_LOG`.",
                "Tách hoàn toàn lời gọi gửi thông báo (`notify_user`) ra sau khi transaction DB đã commit xong để tránh khóa chéo `database is locked` trên SQLite (`DB-002`).",
            ],
            "security_rules": [
                "Phân tách chặt phạm vi dữ liệu server-side: `/ops-incidents` dành cho đội vận hành có quyền `ops_incidents`; `/my-incidents` và endpoint tải tệp đính kèm `/download/ops-attachments/<id>` chỉ trả Ticket mà người dùng là người báo, người xử lý, người duyệt hoặc người phối hợp (chống IDOR).",
                "Khử sạch tham số nhạy cảm trong payload Telemetry trước khi ghi `RECON_SYS_EVENT_LOG`, kiểm tra magic bytes tệp đính kèm và khử ký tự công thức nguy hiểm (`=`, `+`, `-`, `@`) khi xuất Excel/CSV (`bug_export`).",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Cho phép tạo quan hệ Ticket cha-con vòng tròn hoặc đóng Ticket cha khi việc con chưa hoàn tất",
                    severity="HIGH",
                    detail="Gây lặp vô hạn khi tính phần trăm tiến độ tổng hợp (rollup) và làm sai lệch báo cáo SLA hoàn thành.",
                    guard="Kiểm tra chống chu trình cây cha-con trước khi lưu `PARENT_TICKET_ID` và chặn chuyển Ticket cha sang trạng thái hoàn tất khi còn Ticket con đang mở.",
                ),
                _pitfall(
                    title="Cho người xử lý tự ý lùi hạn chót SLA hoặc tự duyệt yêu cầu gia hạn của chính mình",
                    severity="HIGH",
                    detail="Làm mất ý nghĩa cam kết SLA và vi phạm nguyên tắc kiểm soát chéo Maker-Checker.",
                    guard="Bắt buộc tạo phiếu `RECON_SUPPORT_EXT_REQ` kèm lý do, khóa không cho người gửi tự phê duyệt gia hạn của mình và lưu lịch sử hạn cũ-mới vào `RECON_SUPPORT_EVENT`.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Sao chép trùng lặp layout và chuỗi callback giữa hai trang /ops-incidents và /my-incidents",
                    severity="MEDIUM",
                    detail="Khi bổ sung chế độ xem Kanban, Lịch hoặc trường mới dễ bị lệch hành vi và phát sinh đụng độ ID callback.",
                    guard="Đóng gói trọn bộ giao diện đa chế độ vào `app/ui/components/ops_ticket_view.py` với tiền tố ID tham số hóa (`prefix`) và kiểm quyền phạm vi tại tầng Service.",
                ),
                _pitfall(
                    title="Ghi thẳng ngoại lệ hoặc tham số hàm vào RECON_SYS_EVENT_LOG không qua bộ lọc che bí mật và ngân sách kích thước",
                    severity="HIGH",
                    detail="Làm lộ mật khẩu/token trong bảng nhật ký sự kiện hoặc phình dung lượng DB khi xảy ra bão lỗi lặp lại.",
                    guard="Chạy bộ khử secret, cắt gọn stack trace theo ngân sách ký tự và gom nhóm sự cố trùng bằng `ERROR_FINGERPRINT` trong `ops_telemetry`.",
                ),
            ],
        },
        # 30. Message Relay — 2-Phase Async API Relay (Task 1014)
        {
            "code": "SCR_MESSAGE_RELAY",
            "title": "Trung chuyển API Bất đồng bộ 2 Pha và Giám sát Heartbeat",
            "archetype_code": "ASYNC_API_RELAY",
            "ux_pattern": "3-Tab Master-Detail Workspace (Theo dõi & Workflow 4 chặng | Tuyến kết nối & Luồng mẫu | Giám sát Heartbeat)",
            "routes": ["/message-relay"],
            "page_files": ["app/ui/pages/message_relay.py"],
            "ui_components": ["app/ui/components/relay_workflow_diagram.py"],
            "menu_codes": ["message_relay"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR", "VIEWER"],
            "tables": [
                "RECON_RELAY_ROUTE",
                "RECON_RELAY_MESSAGE",
                "RECON_RELAY_HOP_LOG",
                "RECON_RELAY_HEALTH_LOG",
            ],
            "services": [
                "app.services.relay_route",
                "app.services.relay_message",
                "app.services.relay_heartbeat",
                "app.services.perm",
            ],
            "schemas": ["app.schemas.relay"],
            "related_lessons": ["DB-002", "SEC-001", "UI-006", "UI-010", "UI-012", "UI-014", "UI-015"],
            "summary": (
                "Trung chuyển bản tin RESTful bất đồng bộ 2 pha giữa Hệ thống A và Hệ thống B qua FastAPI cùng Worker: "
                "theo dõi sơ đồ Workflow 4 chặng, phát lại chọn lọc, quản trị tuyến khóa SEC-001 và giám sát Heartbeat Circuit Breaker."
            ),
            "goal": "Điều phối giao tiếp API bất đồng bộ 2 pha an toàn giữa các hệ thống đối tác, hỗ trợ cả cơ chế đẩy Callback lẫn tra cứu Pull, kèm truy vết từng chặng và giám sát sức khỏe đầu cuối.",
            "capabilities": [
                "Tab Theo dõi và Workflow: lọc thông điệp trên lưới Tabulator có Saved Views và Ẩn/hiện cột, bấm chọn từng chặng trên sơ đồ 4 chặng để xem Payload, Response, Headers đã che bí mật và phát lại chọn lọc sang B hoặc về A.",
                "Tab Tuyến kết nối và Luồng mẫu: CRUD tuyến trung chuyển có khóa chỉnh sửa khi đang bật theo SEC-001, xoay khóa bí mật hiển thị một lần, sơ đồ luồng cấu hình tĩnh và sao chép cURL mẫu cho hai phía.",
                "Tab Giám sát Heartbeat: 5 thẻ KPI trạng thái Worker và đầu cuối, lọc sức khỏe UP/DEGRADED/DOWN, Ping tức thời và chạy thử End-to-End qua Mock System B.",
                "Xóa chủ động payload cũ theo yêu cầu của Quản trị viên và ghi đầy đủ dấu vết vào RECON_AUDIT_LOG.",
            ],
            "data_contract": [
                "Mọi bản ghi thông điệp có khóa chống trùng Idempotency-Key và mã đối chiếu correlation_id duy nhất; payload lớn tràn an toàn ra thư mục lưu trữ tạm thay vì phình cột DB.",
                "Cập nhật tuyến kết nối bắt buộc kiểm tra optimistic lock ROW_VERSION và ghi RECON_AUDIT_LOG cùng transaction.",
            ],
            "security_rules": [
                "Khóa bí mật đầu vào A và Callback B mã hóa Fernet, chỉ hiển thị duy nhất một lần khi khởi tạo hoặc xoay khóa và tuyệt đối không lưu vào dcc.Store hay DOM thường trực.",
                "Kiểm quyền server-side theo vai trò: ADMIN và TEMPLATE_OWNER quản trị tuyến; OPERATOR được phát lại và kiểm tra Heartbeat; chỉ ADMIN được xóa payload cũ.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Chỉnh sửa URL đích hoặc khóa xác thực của tuyến đang nhận lưu lượng sản xuất",
                    severity="HIGH",
                    detail="Gây sai lệch định tuyến đột ngột và làm thất lạc Callback đang chờ từ đối tác (`SEC-001`).",
                    guard="Bắt buộc tạm ngưng (khóa) tuyến trước khi sửa hoặc xóa, đồng thời kiểm tra ROW_VERSION ở tầng Service.",
                ),
                _pitfall(
                    title="Để lộ Authorization hoặc token Callback trong hộp kiểm tra Headers của màn hình theo dõi",
                    severity="HIGH",
                    detail="Người dùng chỉ có quyền xem có thể đọc được bí mật tích hợp của đối tác.",
                    guard="Chạy bộ lọc che bí mật toàn bộ Headers và không bao giờ trả cột *_ENC ra DTO giao diện.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Gây vòng lặp callback khi đồng bộ trạng thái khóa form tuyến hoặc chọn chặng sơ đồ",
                    severity="HIGH",
                    detail="Phát sinh chuỗi render lặp vô hạn làm treo trình duyệt (`UI-015`).",
                    guard="Ngắn mạch so sánh prev == next trả no_update và giữ nút chặng sơ đồ ở dạng click-only.",
                ),
                _pitfall(
                    title="Ghi khóa bí mật mới tạo vào dcc.Store dùng chung cho tính năng sao chép",
                    severity="HIGH",
                    detail="Khóa bí mật tồn tại trong bộ nhớ ứng dụng client kể cả sau khi đã đóng hộp thoại.",
                    guard="Sao chép khóa trực tiếp bằng clientside callback từ thẻ DOM và xóa rỗng nội dung khi đóng hộp thoại.",
                ),
            ],
        },
        # 31. Inbound Data API Studio — Configurable Data Ingestion, Visual Mapper & Master–Detail Auto-ID (Tasks 1015, 1016, 1017)
        {
            "code": "SCR_INBOUND_APIS",
            "title": "Inbound Data API Studio — Cấu hình API Nhận Dữ liệu, Trình thiết kế Mapping & Validate 3 cột và Khóa tự sinh Cha–Con",
            "archetype_code": "INBOUND_API_STUDIO",
            "ux_pattern": "3-Tab Master-Detail Studio (Cấu hình API & Mapping 3 sub-tab kèm Modal 3 cột kéo-thả | Chạy thử Dry-Run & Mô phỏng | Nhật ký & Hàng đợi)",
            "routes": ["/inbound-apis"],
            "page_files": ["app/ui/pages/inbound_apis.py"],
            "ui_components": [
                "app/ui/components/inbound_api_builders.py",
                "app/ui/components/inbound_visual_mapper.py",
            ],
            "menu_codes": ["inbound_apis"],
            "roles": ["ADMIN", "TEMPLATE_OWNER", "OPERATOR", "VIEWER"],
            "tables": [
                "RECON_INBOUND_API",
                "RECON_INBOUND_API_TARGET",
                "RECON_INBOUND_API_LOG",
            ],
            "services": [
                "app.services.inbound_api",
                "app.services.inbound_api_blueprints",
                "app.services.perm",
            ],
            "engines": [
                "app.engine.payload_validator",
                "app.engine.inbound_mapping",
                "app.engine.inbound_hooks",
                "app.engine.dataset_writer",
                "app.engine.json_extract",
            ],
            "schemas": ["app.schemas.inbound_api"],
            "related_lessons": [
                "API-001",
                "DB-002",
                "E2E-001",
                "SEC-001",
                "UI-001",
                "UI-006",
                "UI-007",
                "UI-008",
                "UI-010",
                "UI-012",
                "UI-013",
                "UI-014",
                "UI-015",
            ],
            "summary": (
                "Studio cấu hình endpoint nhận dữ liệu Inbound API không cần viết code mới: hỗ trợ 4 cơ chế xác thực "
                "(HMAC, Bearer, API Key, OAuth2 Client Credentials), Trình thiết kế Mapping & Validate kéo-thả 3 cột "
                "kèm xem trước trực tiếp, đa luật Validate theo hành động CRUD, động cơ Mapping 6 nguồn nghiệp vụ "
                "(0 eval), lan truyền khóa tự sinh Master–Detail ($parent.__ID / AUTO_KEY), cài bộ mẫu O2C và P2P, "
                "mô phỏng Dry-Run 422/409/DML và nhật ký kèm Replay."
            ),
            "goal": "Cho phép đội vận hành và chủ mẫu khai báo API nhận dữ liệu ERP/đối tác trực tiếp vào bảng Dataset RECON_DS_* bằng giao diện kéo-thả 3 cột, hỗ trợ đầy đủ 6 nguồn nghiệp vụ, đa luật Validate theo trường và hành động, ghi nguyên tử Master–Detail nối bằng ID tự sinh và mô phỏng trực tiếp trước khi đưa vào vận hành.",
            "capabilities": [
                "Tab Cấu hình API và Mapping: quản trị danh sách Inbound API bằng Tabulator có Saved Views, Ẩn/hiện cột và menu nổi 3 chấm; khung chi tiết hiển thị sơ đồ Pipeline 4 chặng cùng 3 sub-tab gọn (Tổng quan và Auth đủ 4 cơ chế, Mapping và Validate kèm bảng tóm tắt Cha–Con và nút mở Modal kéo-thả 3 cột toàn khung, cURL tích hợp kể cả luồng OAuth2 2 bước).",
                "Modal Trình thiết kế Mapping và Validate 3 cột (size 95%): Cột trái hiển thị cây Payload JSON có tìm kiếm, thu gọn, badge số luật theo từng trường và panel thêm/sửa/xóa nhiều FieldValidationRule độc lập theo hành động (INSERT/UPDATE/DELETE); Cột giữa chuyển bước Master–Detail, nạp cột vật lý RECON_DATASET_COL, kéo-thả hoặc gán nhanh 6 nguồn (PAYLOAD, CONSTANT, SYSTEM, EXPR, LOOKUP_DERIVE, AUTO_KEY/PARENT_REF), cờ write_on (ALWAYS/INSERT_ONLY/UPDATE_ONLY/IGNORE), Hook whitelist và luật cấp bản ghi; Cột phải chạy Live Preview server-side hiển thị HỢP LỆ / N LỖI 422 / XUNG ĐỘT 409 cùng bản ghi mô phỏng.",
                "Bộ cài mẫu Blueprint idempotent cho hai quy trình ERP chuẩn Order-to-Cash (O2C minh họa đầy đủ Master–Detail nối bằng $parent.__ID, AUTO_KEY UUIDv7, EXPR, SYSTEM, INSERT_ONLY và đa luật theo action) và Procure-to-Pay (P2P).",
                "Tab Chạy thử Dry-Run và Mô phỏng và Tab Nhật ký và Hàng đợi: mô phỏng 422/409/DML không ghi DB, Gửi thật qua FastAPI (ADMIN), lọc nhật ký, xem payload/header đã che bí mật, Replay bản ghi lỗi và xóa log cũ theo yêu cầu (ADMIN).",
            ],
            "data_contract": [
                "Bộ kiểm tra payload động và động cơ Mapping 6 nguồn chạy hoàn toàn bằng DSL/AST whitelist thuần Python (0 eval), hỗ trợ nhiều luật độc lập trên cùng trường JSON, lọc luật theo apply_on_actions và nạp tra cứu LOOKUP_DERIVE theo lô tối đa 500 khóa (0 N+1).",
                "Mọi thao tác ghi Master–Detail chạy tuần tự trong một giao dịch nguyên tử: ghi Master rồi truy vấn lô không dùng lastrowid (tương thích SQLite và Oracle) để lấy __ID/AUTO_KEY bơm xuống Detail qua $parent.__ID; INSERT trùng khóa trả 409 Conflict; Partial UPDATE phân biệt field vắng mặt (KEEP_OLD) với null tường minh (SET_NULL) và giữ nguyên dòng con nếu không gửi mảng con; DELETE hỗ trợ Cascade xuống Detail.",
            ],
            "security_rules": [
                "Khóa sửa, xóa và thêm/xóa luật hoặc bảng đích khi API đang bật (IS_ACTIVE='Y') ở cả giao diện lẫn Service theo SEC-001, kèm kiểm tra optimistic lock expected_row_version.",
                "Tách chặt phân quyền server-side: ADMIN và TEMPLATE_OWNER quản trị cấu hình và cài Blueprint; OPERATOR được chạy Dry-Run và Replay; chỉ ADMIN được Gửi thật qua FastAPI (chặn SSRF chỉ cho phép loopback nội bộ) và Xóa log cũ; VIEWER chỉ đọc và không lộ secret trong Store hay DOM.",
            ],
            "business_pitfalls": [
                _pitfall(
                    title="Bật API hoặc chỉnh sửa ánh xạ bảng đích khi chưa kiểm thử dữ liệu đầu vào",
                    severity="HIGH",
                    detail="Dữ liệu sai định dạng hoặc lệch tổng dòng con có thể ghi hỏng bảng Dataset đối soát hoặc bị từ chối hàng loạt.",
                    guard="Bắt buộc tạm ngưng API khi chỉnh sửa (`SEC-001`), yêu cầu ít nhất một bảng đích hợp lệ khi kích hoạt và cung cấp Tab Dry-Run dự báo DML không chạm DB.",
                ),
                _pitfall(
                    title="Cho phép người dùng không phải Quản trị viên gửi dữ liệu thật qua cổng FastAPI hoặc xóa log lịch sử",
                    severity="HIGH",
                    detail="Làm phát sinh bản ghi dữ liệu thật ngoài kiểm soát hoặc xóa mất vết đối chiếu tiếp nhận.",
                    guard="Khóa nút Gửi thật qua FastAPI và Xóa log cũ chỉ hiển thị cho ADMIN, đồng thời cưỡng chế `_require_admin` và ghi `RECON_AUDIT_LOG` ở tầng Service.",
                ),
            ],
            "tech_pitfalls": [
                _pitfall(
                    title="Tạo vòng lặp callback với pattern-matching ALL inputs trong trình sửa Luật Validate và Mapping",
                    severity="HIGH",
                    detail="Đưa Input ALL của các ô nhập bên trong container làm đầu vào dựng lại chính container đó sẽ làm treo trình duyệt (`UI-015`).",
                    guard="Giữ nút xóa/sửa trên thẻ danh sách ở dạng click-only, chỉnh sửa qua biểu mẫu cố định kết hợp `dcc.Store` và ngắn mạch `prev == next -> no_update` cho callback khóa SEC-001.",
                ),
                _pitfall(
                    title="Ghi khóa bí mật mới tạo hoặc vừa xoay vào dcc.Store hoặc tải toàn bộ PAYLOAD_TEXT lớn khi liệt kê nhật ký",
                    severity="HIGH",
                    detail="Làm rò rỉ secret ở phía trình duyệt và gây chậm màn hình khi nhật ký có payload hàng trăm KB.",
                    guard="Khử toàn bộ khóa nhạy cảm trước khi lưu Store, hiển thị secret một lần trong modal copy clientside và chỉ tải lười nội dung payload qua `get_inbound_log_detail` khi chọn dòng.",
                ),
            ],
        },
    ]


_SCREEN_BLUEPRINTS_CACHE: dict[str, tuple[tuple[Any, ...], str]] = {}


def build_reconhub_screen_blueprints(
    repo_root: Path | None = None,
    *,
    repo_snapshot: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Dựng 31 Hồ sơ Màn hình Thực chiến (`RECONHUB` / `SCREEN_BLUEPRINT`) bao phủ 100% trang nghiệp vụ."""
    cache_key: str | None = None
    cache_sig: tuple[Any, ...] | None = None
    if repo_snapshot is None and repo_root is not None and (repo_root / "app" / "ui" / "pages").is_dir():
        cache_key = str(repo_root.resolve())
        cache_sig = compute_screen_blueprints_cache_sig(repo_root)
        cached_entry = _SCREEN_BLUEPRINTS_CACHE.get(cache_key)
        if cached_entry is not None and cached_entry[0] == cache_sig:
            cached_bps: list[dict[str, Any]] = json.loads(cached_entry[1])
            return cached_bps
    scanned_by_file: dict[str, dict[str, Any]] = {}
    scanned_lessons: list[dict[str, Any]] = []
    if repo_snapshot is not None:
        scanned_pages = list(repo_snapshot.get("pages") or [])
        scanned_by_file = {p["page_file"]: p for p in scanned_pages}
        scanned_lessons = list(repo_snapshot.get("lessons") or [])
    elif repo_root is not None and (repo_root / "app" / "ui" / "pages").is_dir():
        scanned_pages = scan_dash_pages(repo_root)
        scanned_by_file = {p["page_file"]: p for p in scanned_pages}
        if (repo_root / "docs" / "ai-memory").is_dir():
            scanned_lessons = scan_ai_memory_lessons(repo_root)

    specs = _blueprint_specs()
    deep_anatomies: dict[str, dict[str, Any]] = {}
    if repo_root is not None and (repo_root / "app" / "ui" / "pages").is_dir():
        deep_anatomies = extract_all_screen_deep_anatomies(
            repo_root,
            specs,
            page_snapshots=scanned_by_file,
        )

    tasks_by_screen: dict[str, list[dict[str, Any]]] = {}
    if repo_snapshot is not None and "tasks_by_screen" in repo_snapshot:
        tasks_by_screen = dict(repo_snapshot.get("tasks_by_screen") or {})
    elif repo_root is not None and (repo_root / "docs" / "tasks").is_dir():
        tasks_by_screen = (
            scan_task_artifacts(repo_root, specs, include_task_items=False).get("tasks_by_screen")
            or {}
        )

    screenshots_by_screen: dict[str, list[dict[str, Any]]] = {}
    if repo_snapshot is not None and "screenshots_by_screen" in repo_snapshot:
        screenshots_by_screen = dict(repo_snapshot.get("screenshots_by_screen") or {})
    elif repo_root is not None:
        screenshots_by_screen = scan_screen_screenshots_manifest(repo_root)

    blueprints: list[dict[str, Any]] = []
    for spec in specs:
        page_files: list[str] = list(spec["page_files"])
        routes: list[str] = list(spec["routes"])
        services_set: set[str] = set(spec["services"])
        lessons_set: set[str] = set(spec["related_lessons"])
        callback_total = 0

        for pf in page_files:
            scanned = scanned_by_file.get(pf)
            if scanned is None:
                continue
            services_set.update(scanned.get("imported_services") or [])
            callback_total += int(scanned.get("callback_count") or 0)
            if "matched_lessons" in scanned:
                lessons_set.update(scanned.get("matched_lessons") or [])
            elif scanned_lessons:
                lessons_set.update(match_lessons_for_page(scanned, scanned_lessons))

        services_sorted = sorted(services_set)
        lessons_sorted = sorted(lessons_set)
        tables_list: list[str] = list(spec["tables"])
        roles_list: list[str] = list(spec["roles"])
        menu_codes_list: list[str] = list(spec["menu_codes"])

        content_md = (
            f"## 1. Mục tiêu và Phạm vi\n"
            f"{spec['goal']}\n\n"
            f"## 2. Bố cục UX và Tính năng cốt lõi (`{spec['ux_pattern']}`)\n"
            + "\n".join(f"- {line}" for line in spec["capabilities"])
            + "\n\n## 3. Hợp đồng Dữ liệu và Bảng liên quan\n"
            + "\n".join(f"- {line}" for line in spec["data_contract"])
            + f"\n- Bảng CSDL chính: `{', '.join(tables_list) if tables_list else 'Không lưu bảng riêng'}`.\n"
            + f"- Services liên quan: `{', '.join(services_sorted)}`.\n\n"
            + "## 4. Phân quyền và Bảo mật\n"
            + "\n".join(f"- {line}" for line in spec["security_rules"])
            + f"\n- Vai trò truy cập: `{', '.join(roles_list)}`.\n"
            + f"- Bài học liên kết: `{', '.join(lessons_sorted)}`."
        )

        prompt_core_md = _build_screen_prompt(
            screen_name=spec["title"],
            ux_pattern=spec["ux_pattern"],
            goal=spec["goal"],
            capabilities=spec["capabilities"],
            data_contract=spec["data_contract"],
            security_rules=spec["security_rules"],
        )

        deep_anatomy = deep_anatomies.get(spec["code"]) or build_static_deep_anatomy(spec)

        meta: dict[str, Any] = {
            "routes": routes,
            "page_files": page_files,
            "menu_codes": menu_codes_list,
            "ux_pattern": spec["ux_pattern"],
            "roles": roles_list,
            "tables": tables_list,
            "services": services_sorted,
            "related_lessons": lessons_sorted,
            "related_tasks": list(tasks_by_screen.get(spec["code"], [])),
            "screenshots": list(screenshots_by_screen.get(spec["code"], [])),
            "callback_count": callback_total,
            "deep_anatomy": deep_anatomy,
        }
        for opt_key in ("ui_components", "engines", "schemas", "repos"):
            if spec.get(opt_key):
                meta[opt_key] = list(spec[opt_key])

        blueprints.append(
            _make_item(
                code=spec["code"],
                project_code="RECONHUB",
                title=sanitize_kb_text(spec["title"]),
                category="SCREEN_BLUEPRINT",
                scope_tier="PROJECT_LOCAL",
                stack_pack_code=None,
                archetype_code=spec["archetype_code"],
                summary=sanitize_kb_text(spec["summary"]),
                content_md=sanitize_kb_text(content_md),
                prompt_core_md=sanitize_kb_text(prompt_core_md),
                business_pitfalls=spec["business_pitfalls"],
                tech_pitfalls=spec["tech_pitfalls"],
                meta=meta,
                source_ref=page_files[0] if page_files else None,
            )
        )

    if cache_key is not None and cache_sig is not None:
        _SCREEN_BLUEPRINTS_CACHE[cache_key] = (
            cache_sig,
            json.dumps(blueprints, ensure_ascii=False),
        )

    return blueprints


def build_full_seed_catalog(
    repo_root: Path | None = None,
    *,
    repo_snapshot: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Trả về trọn bộ dữ liệu khởi tạo gồm `projects` và `items`."""
    projects = build_initial_seed_projects()
    specs = _blueprint_specs()
    scanned_tasks: Mapping[str, Any] | None = None
    if repo_snapshot is not None and "task_artifacts" in repo_snapshot:
        scanned_tasks = repo_snapshot["task_artifacts"]
    items = (
        build_standard_framework_items(repo_root, repo_snapshot=repo_snapshot)
        + _build_task_artifact_items(repo_root, specs=specs, scanned_tasks=scanned_tasks)
        + build_reconhub_screen_blueprints(repo_root, repo_snapshot=repo_snapshot)
    )
    return {
        "projects": projects,
        "items": items,
    }
