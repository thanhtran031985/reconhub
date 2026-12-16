"""Pure Engine — Stack-Agnostic Prompt Compiler cho AI Engineering Playbook.

Biên dịch một mục tri thức (`RECON_KB_ITEM` / `SCREEN_BLUEPRINT`) thành bản Prompt
hoàn chỉnh sẵn sàng dán cho AI coding agent theo bất kỳ Tech Stack đích nào:
- Registry `STACK_PROFILES` cấu hình hóa (6 hồ sơ công nghệ + `custom`).
- Thay biến mẫu `{{key}}` và `{{key | default}}` bằng regex an toàn (tuyệt đối không
  dùng `eval`, `exec` hay `str.format` lên dữ liệu động).
- Giữ nguyên 100% khối **Cảnh báo Lỗi Nghiệp vụ & Edge Cases** khi hoán đổi Tech Stack.

Module 100% hàm thuần Python (chỉ dùng stdlib), không phụ thuộc DB, Flask hay Dash.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

DEFAULT_STACK_CODE: Final[str] = "python-dash-mantine"

# Regex thay biến an toàn: chỉ chấp nhận tên biến chữ/số/gạch dưới/dấu chấm
# và tùy chọn giá trị mặc định sau dấu `|`. Không thực thi biểu thức.
TEMPLATE_VAR_RE: Final[re.Pattern[str]] = re.compile(
    r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_.]*)\s*(?:\|\s*([^{}]*?))?\s*\}\}"
)

BUSINESS_PITFALLS_HEADING: Final[str] = (
    "## CẢNH BÁO LỖI NGHIỆP VỤ & EDGE CASES BẮT BUỘC PHÒNG TRÁNH"
)
TECH_PITFALLS_HEADING: Final[str] = "## CẢNH BÁO KỸ THUẬT & UI/UX"

STACK_PROFILES: dict[str, dict[str, Any]] = {
    "python-dash-mantine": {
        "code": "python-dash-mantine",
        "name": "Python 3.12 + Dash 3 + Mantine v8 (DMC 2.x)",
        "frontend": (
            "Dash 3 + dash-mantine-components 2.x (Mantine v8) + "
            "Tabulator + dash-iconify (lucide:)"
        ),
        "backend": (
            "Python 3.12 + Flask + Service Layer (ServiceResult) + "
            "Pure Engine + SQLAlchemy 2 Core"
        ),
        "database_default": "SQLite (WAL) / Oracle (python-oracledb Thin) + Alembic (batch mode)",
        "validation": "Pydantic v2 (DTOs chuẩn hóa & mã lỗi ErrorCode)",
        "testing": "pytest + pytest-playwright + ruff + mypy (strict)",
        "architecture_rules": [
            "Phân tầng một chiều nghiêm ngặt: UI Callback -> Services (Ctx + RBAC + Audit + ServiceResult) -> Pure Engine -> Repo/DB.",
            "Callback Dash chỉ lấy người dùng hiện tại, validate DTO bằng Pydantic, gọi Service và dựng lại component; không đặt logic nghiệp vụ trong UI.",
            "Truy cập CSDL qua SQLAlchemy Core với bind param, tương thích đồng thời SQLite (batch mode) và Oracle (không dùng res.lastrowid, chia lô IN với chunked_ints).",
            "Ghi Audit Log trong cùng transaction thay đổi dữ liệu và dùng khóa lạc quan (row_version) chống ghi đè đồng thời.",
            "Không lưu secret hoặc mật khẩu trong component, dcc.Store, log hay audit payload.",
        ],
        "ui_guidelines": [
            "Phong cách Fluent Compact + Master-Detail, tối ưu desktop 1440x900 và 1366x768, không cuộn toàn trang (dùng grid minmax(0, 1fr) cho cuộn nội bộ độc lập).",
            "Chỉ dùng design token từ theme DMC sinh ra từ designs/tokens.json; không viết mã màu hex hoặc px cứng trong file page.",
            "Ưu tiên Tabulator cho bảng dữ liệu tương tác; tránh nhét hàng trăm Dash component động vào layoutHashes.",
            "Không đặt ID hậu tố -body bên trong dmc.Modal, không trộn Input tĩnh-động dễ gây vòng lặp callback Pattern-Matching ALL.",
            "Đủ 4 trạng thái dữ liệu (đang tải, trống, lỗi giữ nguyên dữ liệu cũ kèm Thử lại, có dữ liệu); gom nút toolbar trên 1 hàng ngăn bằng dấu |; không dùng emoji và dấu chấm than.",
        ],
    },
    "nextjs-ts-tailwind": {
        "code": "nextjs-ts-tailwind",
        "name": "Next.js App Router + TypeScript + Tailwind CSS + shadcn/ui",
        "frontend": (
            "Next.js App Router (RSC + Client Components) + TypeScript strict + "
            "Tailwind CSS + shadcn/ui + TanStack Table"
        ),
        "backend": (
            "Next.js Route Handlers / Server Actions + Service Layer (typed Result) + "
            "Pure Domain Engine + Prisma / Drizzle ORM"
        ),
        "database_default": "PostgreSQL + Prisma / Drizzle Migrations",
        "validation": "Zod (chia sẻ schema đầu vào giữa Client và Server)",
        "testing": "Vitest + React Testing Library + Playwright + ESLint + tsc --noEmit",
        "architecture_rules": [
            "Kiểm tra xác thực và phân quyền RBAC ở phía Server (Route Handler / Server Action / Service) cho mọi thao tác đọc/ghi, không tin cờ phân quyền từ Client.",
            "Tách sạch nghiệp vụ thuần (Pure TypeScript Engine) khỏi lớp DB và HTTP để kiểm thử đơn vị độc lập.",
            "Mọi thao tác đột biến dữ liệu thực thi trong database transaction kèm ghi Audit Log và kiểm soát phiên bản (optimistic concurrency).",
            "Cấm truyền dữ liệu không tin cậy vào dangerouslySetInnerHTML; mọi đầu ra động render qua JSX text an toàn.",
            "Không để lộ biến môi trường bí mật (server-only env) sang bundle Client (NEXT_PUBLIC_*).",
        ],
        "ui_guidelines": [
            "Ánh xạ Design Tokens vào CSS variables và Tailwind theme (hỗ trợ Light/Dark nhất quán, không hardcode mã hex rải rác).",
            "Bố cục Master-Detail gọn mật độ cao ở 1440x900 và 1366x768 với vùng cuộn nội bộ độc lập (min-h-0 overflow-y-auto).",
            "Dùng TanStack Table (ảo hóa hoặc phân trang) cho danh sách lớn; quản lý tải dữ liệu với đủ 4 trạng thái (loading, empty, error giữ dữ liệu cũ + Retry, data).",
            "Mọi tác vụ chạy lâu (xuất file, đồng bộ, xử lý lô) hiển thị trạng thái tiến trình rõ ràng và vô hiệu hóa nút tránh bấm đúp.",
            "Ngôn ngữ rõ ràng, nhất quán thuật ngữ nghiệp vụ, hỗ trợ điều hướng bàn phím đầy đủ.",
        ],
    },
    "react-fastapi-postgres": {
        "code": "react-fastapi-postgres",
        "name": "React + TypeScript + Vite + FastAPI + PostgreSQL",
        "frontend": (
            "React + TypeScript strict + Vite + TanStack Table + TanStack Query + "
            "CSS Design Tokens"
        ),
        "backend": (
            "Python 3.12 + FastAPI + Service Layer (ServiceResult) + "
            "Pure Engine + SQLAlchemy 2 + Alembic"
        ),
        "database_default": "PostgreSQL + SQLAlchemy 2 + Alembic Migrations",
        "validation": "Pydantic v2 (FastAPI Backend) + Zod (Frontend API contract)",
        "testing": "pytest + httpx + Vitest + Playwright + ruff + mypy (strict)",
        "architecture_rules": [
            "FastAPI router chỉ xác thực ngữ cảnh người dùng, validate request DTO bằng Pydantic v2, gọi Service và ánh xạ ServiceResult sang HTTP status chuẩn.",
            "Tách hàm tính toán và quy tắc nghiệp vụ thuần vào tầng engine không import SQLAlchemy hay FastAPI.",
            "Mọi truy vấn SQL dùng tham số bind (SQLAlchemy Core/ORM), chống N+1 và chia lô truy vấn IN khi tập khóa lớn.",
            "Kiểm quyền RBAC bắt buộc trong Service; ghi Audit Log trong cùng transaction với dữ liệu chính.",
            "Tách rõ API contract phân trang/lọc phía server, tránh tải toàn bộ bảng lớn về trình duyệt.",
        ],
        "ui_guidelines": [
            "Bố cục Master-Detail mật độ cao trên 1440x900 và 1366x768 với grid minmax(0, 1fr) tránh cuộn toàn trang.",
            "Dùng TanStack Query cấu hình giữ dữ liệu cũ khi làm mới hoặc gặp lỗi (placeholderData / keepPreviousData) kèm nút Thử lại.",
            "Sử dụng biến CSS theo Design Tokens cho cả chế độ Sáng và Tối; render dữ liệu bảng qua TanStack Table.",
            "Hiển thị Spinner/Progress ngay lập tức cho tác vụ đồng bộ, tải lên hoặc xuất file.",
            "Không dùng dangerouslySetInnerHTML cho nội dung người dùng nhập.",
        ],
    },
    "vue-nestjs-postgres": {
        "code": "vue-nestjs-postgres",
        "name": "Vue 3 + TypeScript + NestJS + PostgreSQL",
        "frontend": (
            "Vue 3 (Composition API, script setup) + TypeScript strict + "
            "PrimeVue / Tailwind CSS + Pinia"
        ),
        "backend": (
            "NestJS + Modular Services + Auth/RBAC Guards + "
            "Pure Domain Modules + TypeORM / Prisma"
        ),
        "database_default": "PostgreSQL + TypeORM / Prisma Migrations",
        "validation": "class-validator / Zod DTOs (NestJS ValidationPipe whitelist strict)",
        "testing": "Vitest + Jest + Supertest + Playwright + vue-tsc",
        "architecture_rules": [
            "Controller NestJS mỏng, ủy quyền toàn bộ nghiệp vụ cho Application Service; bắt buộc gắn Guard phân quyền RBAC trên mọi endpoint đột biến.",
            "Đóng gói quy tắc nghiệp vụ thuần trong các module domain độc lập framework để test đơn vị tốc độ cao.",
            "Sử dụng database transaction bọc trọn ghi dữ liệu + ghi Audit Log và kiểm tra version chống xung đột cập nhật.",
            "Bật ValidationPipe với whitelist và forbidNonWhitelisted để chặn mass-assignment.",
            "Cấm dùng chỉ thị v-html với dữ liệu không tin cậy từ người dùng hoặc DB.",
        ],
        "ui_guidelines": [
            "Thiết kế giao diện Master-Detail gọn, hỗ trợ 1440x900 và 1366x768 không cuộn tràn toàn trang.",
            "Sử dụng CSS custom properties theo bộ Design Tokens hỗ trợ chuyển đổi Sáng/Tối mượt mà.",
            "Dùng PrimeVue DataTable hoặc bảng ảo hóa cho dữ liệu nhiều dòng; quản lý đủ 4 trạng thái tải, trống, lỗi (giữ dữ liệu cũ + Thử lại), có dữ liệu.",
            "Đặt thanh thao tác tập trung trên 1 hàng gọn, hiển thị chỉ báo tiến trình cho tác vụ chạy lâu.",
        ],
    },
    "angular-dotnet-sqlserver": {
        "code": "angular-dotnet-sqlserver",
        "name": "Angular 18+ + ASP.NET Core 8 + SQL Server",
        "frontend": (
            "Angular 18+ Standalone Components (Signals) + TypeScript strict + "
            "Angular Material / Design Tokens"
        ),
        "backend": (
            "ASP.NET Core 8 Web API (.NET 8) + Application Services (Result pattern) + "
            "Pure Domain Layer + EF Core 8"
        ),
        "database_default": "SQL Server + EF Core Migrations (RowVersion concurrency)",
        "validation": "FluentValidation (Backend) + Typed Reactive Forms (Frontend)",
        "testing": "xUnit + WebApplicationFactory + Vitest/Jasmine + Playwright",
        "architecture_rules": [
            "Controller ASP.NET Core mỏng: xác thực Policy/RBAC phía server, chạy FluentValidation và gọi Application Service trả về Result<T>.",
            "Tách hoàn toàn logic tính toán/đối chiếu sang Pure Domain Layer không phụ thuộc DbContext hay HttpContext.",
            "Mọi cập nhật dữ liệu chạy trong transaction tường minh kèm AuditLog và kiểm tra [Timestamp]/RowVersion chống ghi đè.",
            "Chỉ dùng truy vấn tham số hóa qua LINQ/EF Core hoặc FromSqlInterpolated; tuyệt đối không nối chuỗi SQL.",
            "Không trả stack trace nội bộ ra API response; dùng ProblemDetails và mã lỗi nghiệp vụ chuẩn.",
        ],
        "ui_guidelines": [
            "Dùng Angular Signals để quản lý trạng thái màn hình mạch lạc, tránh vòng lặp change detection không cần thiết.",
            "Bố cục Master-Detail tối ưu 1440x900 và 1366x768 với cuộn nội bộ từng panel độc lập.",
            "Định nghĩa biến CSS Design Tokens cho chế độ Sáng/Tối; bảo đảm đủ 4 trạng thái dữ liệu và phản hồi tiến trình cho tác vụ lâu.",
            "Tránh gán innerHTML động không qua sanitizer an toàn; ưu tiên template binding chuẩn của Angular.",
        ],
    },
    "custom": {
        "code": "custom",
        "name": "Custom Tech Stack ({{custom_stack | Công nghệ tùy chỉnh}})",
        "frontend": "{{custom_frontend | Giao diện theo Tech Stack đích ({{custom_stack | tùy chỉnh}})}}",
        "backend": "{{custom_backend | Backend phân tầng UI/API -> Services -> Pure Engine -> Repo/DB}}",
        "database_default": "{{db_dialect | CSDL quan hệ chuẩn của dự án}}",
        "validation": "{{custom_validation | Schema validation chặt ở biên đầu vào & Service}}",
        "testing": "{{custom_testing | Unit test + Integration test + E2E Playwright}}",
        "architecture_rules": [
            "Phân tầng một chiều: UI/API -> Application Services (Auth + RBAC + Audit + Result chuẩn) -> Pure Domain Engine -> Repository/DB.",
            "Mọi kiểm tra phân quyền, hợp lệ dữ liệu và khóa trạng thái bắt buộc thực thi phía máy chủ (server-side).",
            "Ghi nhận Audit Log trong cùng transaction với thao tác ghi dữ liệu và áp dụng khóa lạc quan (optimistic locking).",
            "Chỉ sử dụng truy vấn tham số hóa (bind parameters), chống XSS/SQLi/SSRF và không lưu secret trong log hay client state.",
            "Tách cấu hình và adapter theo registry thay vì hardcode quy tắc nghiệp vụ rải rác.",
        ],
        "ui_guidelines": [
            "Thiết kế mật độ gọn (Compact Master-Detail), làm việc tốt trên màn hình 1440x900 và 1366x768 không cuộn toàn trang.",
            "Quản lý màu sắc, khoảng cách, cỡ chữ qua Design Tokens hỗ trợ đủ chế độ Sáng và Tối.",
            "Mọi bảng và màn hình xử lý đủ 4 trạng thái: đang tải, trống, lỗi (giữ dữ liệu cũ + nút Thử lại), có dữ liệu.",
            "Tác vụ chạy lâu bắt buộc có chỉ báo tiến trình rõ ràng; không dùng emoji và không tạo thông báo thừa.",
        ],
    },
}

_CATEGORY_LABELS: Final[dict[str, str]] = {
    "ARCHITECTURE": "Kiến trúc hệ thống",
    "PRD_SPEC_ADR": "PRD / Đặc tả / ADR",
    "DESIGN_SYSTEM": "Hệ thống thiết kế (Design System)",
    "PROMPT_TEMPLATE": "Mẫu Prompt Đặc tả",
    "AGENT_RULE": "Quy tắc AI Agent",
    "AGENT_SKILL": "Kỹ năng & Quy trình (Skill)",
    "LESSON_LEARNED": "Bài học kinh nghiệm",
    "QUALITY_GATE": "Cổng kiểm soát chất lượng",
    "SCREEN_BLUEPRINT": "Hồ sơ Màn hình (Screen Blueprint)",
}

_TIER_LABELS: Final[dict[str, str]] = {
    "UNIVERSAL": "Chung mọi dự án (UNIVERSAL)",
    "STACK_PACK": "Gói công nghệ (STACK_PACK)",
    "PROJECT_LOCAL": "Riêng dự án (PROJECT_LOCAL)",
}


def list_stack_profiles() -> list[dict[str, Any]]:
    """Trả về bản sao danh sách toàn bộ Stack Profiles đã đăng ký."""
    return [copy.deepcopy(profile) for profile in STACK_PROFILES.values()]


def get_stack_profile(code: str) -> dict[str, Any]:
    """Lấy cấu hình Stack Profile theo mã.

    Nếu mã rỗng sẽ trả về `DEFAULT_STACK_CODE`; nếu mã không có trong registry
    sẽ tự rơi về hồ sơ `custom` để không làm gãy quy trình sinh prompt.
    """
    normalized = (code or "").strip().lower()
    if not normalized:
        return copy.deepcopy(STACK_PROFILES[DEFAULT_STACK_CODE])
    if normalized in STACK_PROFILES:
        return copy.deepcopy(STACK_PROFILES[normalized])
    fallback = copy.deepcopy(STACK_PROFILES["custom"])
    fallback["requested_stack"] = code.strip()
    return fallback


def _lookup_variable(variables: Mapping[str, Any], key: str) -> Any:
    """Tra cứu giá trị biến theo khóa phẳng hoặc khóa phân cấp dấu chấm."""
    if key in variables:
        return variables[key]
    if "." in key:
        current: Any = variables
        for part in key.split("."):
            if isinstance(current, Mapping) and part in current:
                current = current[part]
            else:
                return None
        return current
    return None


def render_template_vars(template: str, variables: Mapping[str, Any] | None = None) -> str:
    """Thay biến mẫu `{{key}}` và `{{key | default}}` an toàn bằng regex.

    - Không sử dụng `eval`, `exec`, hay `str.format`.
    - Thay thế một lượt duy nhất (không đệ quy trên giá trị người dùng nhập).
    - Biến không có trong `variables` sẽ dùng `default` (nếu khai báo) hoặc giữ nguyên placeholder.
    """
    if not template:
        return ""
    var_map: Mapping[str, Any] = variables if variables is not None else {}

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        default_val = match.group(2)
        value = _lookup_variable(var_map, key)
        if value is not None:
            str_val = str(value).strip()
            if str_val:
                return str_val
        if default_val is not None:
            return default_val.strip()
        return match.group(0)

    return TEMPLATE_VAR_RE.sub(_replace, template)


def extract_template_vars(template: str) -> list[dict[str, str]]:
    """Trích xuất danh sách biến `{{key | default}}` duy nhất xuất hiện trong văn bản."""
    if not template:
        return []
    seen: set[str] = set()
    result: list[dict[str, str]] = []
    for match in TEMPLATE_VAR_RE.finditer(template):
        key = match.group(1)
        if key in seen:
            continue
        seen.add(key)
        default_val = (match.group(2) or "").strip()
        result.append({"key": key, "default": default_val})
    return result


def _normalize_pitfalls(raw_pitfalls: Any) -> list[dict[str, str]]:
    """Chuẩn hóa danh sách cảnh báo lỗi về cùng khuôn `{severity, title, detail, guard}`."""
    if not isinstance(raw_pitfalls, Sequence) or isinstance(raw_pitfalls, (str, bytes)):
        return []
    normalized: list[dict[str, str]] = []
    for entry in raw_pitfalls:
        if isinstance(entry, Mapping):
            severity = str(entry.get("severity") or "HIGH").strip().upper()
            title = str(
                entry.get("title") or entry.get("name") or entry.get("code") or ""
            ).strip()
            detail = str(
                entry.get("detail")
                or entry.get("description")
                or entry.get("symptom")
                or entry.get("summary")
                or ""
            ).strip()
            guard = str(
                entry.get("guard")
                or entry.get("prevention")
                or entry.get("mitigation")
                or entry.get("rule")
                or ""
            ).strip()
            if title or detail or guard:
                normalized.append(
                    {
                        "severity": severity or "HIGH",
                        "title": title,
                        "detail": detail,
                        "guard": guard,
                    }
                )
        elif isinstance(entry, str) and entry.strip():
            normalized.append(
                {
                    "severity": "HIGH",
                    "title": "",
                    "detail": entry.strip(),
                    "guard": "",
                }
            )
    return normalized


def _format_pitfall_section(
    heading: str,
    pitfalls: list[dict[str, str]],
    variables: Mapping[str, Any],
    *,
    intro_note: str | None = None,
) -> str:
    """Định dạng khối cảnh báo lỗi thành danh sách đánh số rõ ràng."""
    lines: list[str] = [heading]
    if intro_note:
        lines.append("")
        lines.append(intro_note)
    lines.append("")
    for idx, pitfall in enumerate(pitfalls, start=1):
        sev = pitfall["severity"]
        title = render_template_vars(pitfall["title"], variables)
        detail = render_template_vars(pitfall["detail"], variables)
        guard = render_template_vars(pitfall["guard"], variables)

        if title:
            lines.append(f"{idx}. **[{sev}] {title}**")
            if detail:
                lines.append(f"   - **Chi tiết rủi ro**: {detail}")
        elif detail:
            lines.append(f"{idx}. **[{sev}]** {detail}")
        else:
            lines.append(f"{idx}. **[{sev}]** Cảnh báo bắt buộc kiểm soát")

        if guard:
            lines.append(f"   - **Biện pháp phòng tránh bắt buộc**: {guard}")
    return "\n".join(lines)


def _extract_meta_default_vars(meta: Mapping[str, Any]) -> dict[str, str]:
    """Đọc giá trị biến mặc định khai báo trong `item['meta']['variables']` nếu có."""
    defaults: dict[str, str] = {}
    raw_vars = meta.get("variables")
    if isinstance(raw_vars, Mapping):
        for k, v in raw_vars.items():
            if isinstance(k, str) and v is not None and str(v).strip():
                defaults[k.strip()] = str(v).strip()
    elif isinstance(raw_vars, Sequence) and not isinstance(raw_vars, (str, bytes)):
        for entry in raw_vars:
            if isinstance(entry, Mapping):
                key = str(entry.get("key") or entry.get("name") or "").strip()
                default_val = str(entry.get("default") or "").strip()
                if key and default_val:
                    defaults[key] = default_val
    return defaults


def _format_meta_list(value: Any) -> str:
    """Chuyển danh sách chuỗi trong metadata thành chuỗi hiển thị gọn."""
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        parts = [str(x).strip() for x in value if str(x).strip()]
        return ", ".join(f"`{p}`" for p in parts)
    if isinstance(value, str) and value.strip():
        return f"`{value.strip()}`"
    return ""


def _is_safe_task_dir_token(value: str) -> bool:
    """Chỉ chấp nhận tên thư mục task đơn cấp an toàn (không chứa `/`, `\\`, `..`, `:`)."""
    cleaned = value.strip()
    if (
        not cleaned
        or "\x00" in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or ":" in cleaned
        or ".." in cleaned
        or cleaned.startswith(".")
    ):
        return False
    return True


def _is_safe_screenshot_rel_path(value: str) -> bool:
    """Chỉ chấp nhận đường dẫn tương đối an toàn trong `screenshots/` (không traversal, không URL ngoài)."""
    cleaned = value.strip()
    if (
        not cleaned
        or "\x00" in cleaned
        or "\\" in cleaned
        or ":" in cleaned
        or cleaned.startswith("/")
    ):
        return False
    parts = [p for p in cleaned.split("/") if p]
    if not parts or any(p in {".", ".."} for p in parts):
        return False
    return True


def _format_task_artifact_refs(raw_tasks: Any) -> str:
    """Định dạng danh sách `related_tasks` thành tham chiếu `task-artifacts/<task_dir>/{task,plan,decisions,checklist}.md`."""
    if not isinstance(raw_tasks, Sequence) or isinstance(raw_tasks, (str, bytes)) or not raw_tasks:
        return ""
    refs: list[str] = []
    seen: set[str] = set()
    for entry in raw_tasks:
        task_dir = (
            str(entry.get("task_dir") or "").strip()
            if isinstance(entry, Mapping)
            else str(entry or "").strip()
        )
        if not _is_safe_task_dir_token(task_dir) or task_dir in seen:
            continue
        seen.add(task_dir)
        refs.append(f"`task-artifacts/{task_dir}/{{task,plan,decisions,checklist}}.md`")
    return ", ".join(refs)


def _format_screenshot_refs(raw_shots: Any) -> str:
    """Định dạng danh sách `screenshots` thành tham chiếu `screenshots/<rel_path>`."""
    if not isinstance(raw_shots, Sequence) or isinstance(raw_shots, (str, bytes)) or not raw_shots:
        return ""
    refs: list[str] = []
    seen: set[str] = set()
    for entry in raw_shots:
        raw_val = (
            str(entry.get("rel_path") or "").strip()
            if isinstance(entry, Mapping)
            else str(entry or "").strip()
        )
        if not raw_val or raw_val.startswith("/"):
            continue
        if not _is_safe_screenshot_rel_path(raw_val) or raw_val in seen:
            continue
        seen.add(raw_val)
        refs.append(f"`screenshots/{raw_val}`")
    return ", ".join(refs)


def _md_cell(value: Any, *, fallback: str = "—") -> str:
    """Chuẩn hóa nội dung ô bảng Markdown trên một dòng và escape dấu `|`."""
    if value is None:
        return fallback
    text = " ".join(str(value).replace("\r\n", "\n").splitlines()).strip()
    if not text:
        return fallback
    return text.replace("|", "\\|")


def _format_code_tokens(values: Any, *, fallback: str = "—") -> str:
    """Định dạng danh sách giá trị thành chuỗi token inline code."""
    if isinstance(values, str):
        cleaned = values.strip()
        return f"`{cleaned}`" if cleaned else fallback
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
        return fallback
    tokens: list[str] = []
    for entry in values:
        if isinstance(entry, Mapping):
            label = str(
                entry.get("name")
                or entry.get("field")
                or entry.get("id")
                or entry.get("header")
                or entry.get("title")
                or ""
            ).strip()
        else:
            label = str(entry or "").strip()
        if label:
            tokens.append(f"`{label}`")
    return ", ".join(tokens) if tokens else fallback


def _has_deep_anatomy_content(deep_anatomy: Mapping[str, Any]) -> bool:
    """Kiểm tra `deep_anatomy` có ít nhất 1 khối mang dữ liệu thực chất hay không."""
    layout = deep_anatomy.get("layout_and_components")
    if isinstance(layout, Mapping) and any(
        bool(layout.get(k))
        for k in (
            "regions",
            "toolbar_groups",
            "filters",
            "tabs",
            "grids",
            "modals_and_drawers",
            "form_fields",
        )
    ):
        return True

    matrix = deep_anatomy.get("interaction_matrix")
    if isinstance(matrix, Sequence) and not isinstance(matrix, (str, bytes)) and len(matrix) > 0:
        return True

    contract = deep_anatomy.get("api_rbac_audit_contract")
    if isinstance(contract, Mapping) and any(
        bool(contract.get(k))
        for k in (
            "menu_codes",
            "allowed_roles",
            "write_guard",
            "dtos",
            "service_functions",
            "audit_entities",
        )
    ):
        return True

    db_schema = deep_anatomy.get("database_schema")
    if isinstance(db_schema, Sequence) and not isinstance(db_schema, (str, bytes)) and len(db_schema) > 0:
        return True

    sm = deep_anatomy.get("state_machine")
    if isinstance(sm, Mapping) and any(
        bool(sm.get(k)) for k in ("entity", "states", "transitions", "mermaid")
    ):
        return True

    return False


def _format_layout_and_components_md(layout: Mapping[str, Any] | None) -> list[str]:
    """Định dạng khối 3.1 — Sơ đồ Bố cục & Danh mục Component."""
    lines: list[str] = [
        "### 3.1 Sơ đồ Bố cục & Danh mục Component (UI Layout & Component Inventory)",
        "",
    ]
    if not isinstance(layout, Mapping):
        lines.append("_Không khai báo chi tiết bố cục và thành phần UI._")
        return lines

    regions = layout.get("regions")
    toolbar_groups = layout.get("toolbar_groups")
    filters = layout.get("filters")
    tabs = layout.get("tabs")
    grids = layout.get("grids")
    modals = layout.get("modals_and_drawers")
    form_fields = layout.get("form_fields")

    has_any = False

    if isinstance(regions, Sequence) and not isinstance(regions, (str, bytes)) and regions:
        has_any = True
        lines.append(f"- **Vùng bố cục (Regions)**: {_format_code_tokens(regions)}")

    if isinstance(toolbar_groups, Sequence) and not isinstance(toolbar_groups, (str, bytes)):
        group_strs: list[str] = []
        for grp in toolbar_groups:
            if isinstance(grp, Sequence) and not isinstance(grp, (str, bytes)):
                btns = [str(b).strip() for b in grp if str(b).strip()]
                if btns:
                    group_strs.append(", ".join(f"`{b}`" for b in btns))
            elif isinstance(grp, str) and grp.strip():
                group_strs.append(f"`{grp.strip()}`")
        if group_strs:
            has_any = True
            lines.append(f"- **Cụm nút Toolbar**: {' | '.join(group_strs)}")

    if isinstance(filters, Sequence) and not isinstance(filters, (str, bytes)) and filters:
        has_any = True
        filter_parts: list[str] = []
        for f in filters:
            if isinstance(f, Mapping):
                fid = str(f.get("id") or "").strip()
                fkind = str(f.get("kind") or "").strip()
                flabel = str(f.get("label") or "").strip()
                desc = " · ".join(p for p in (fkind, flabel) if p)
                filter_parts.append(f"`{fid}` ({desc})" if fid and desc else f"`{fid or desc}`")
            elif str(f or "").strip():
                filter_parts.append(f"`{str(f).strip()}`")
        if filter_parts:
            lines.append(f"- **Bộ lọc (Filters)**: {', '.join(filter_parts)}")

    if isinstance(tabs, Sequence) and not isinstance(tabs, (str, bytes)) and tabs:
        has_any = True
        tab_parts: list[str] = []
        for t in tabs:
            if isinstance(t, Mapping):
                tval = str(t.get("value") or "").strip()
                tlbl = str(t.get("label") or "").strip()
                tab_parts.append(f"`{tval}` ({tlbl})" if tval and tlbl else f"`{tval or tlbl}`")
            elif str(t or "").strip():
                tab_parts.append(f"`{str(t).strip()}`")
        if tab_parts:
            lines.append(f"- **Tabs**: {', '.join(tab_parts)}")

    if isinstance(grids, Sequence) and not isinstance(grids, (str, bytes)) and grids:
        has_any = True
        lines.append("- **Bảng dữ liệu (Grids)**:")
        for g in grids:
            if isinstance(g, Mapping):
                gid = str(g.get("id") or "grid").strip()
                gengine = str(g.get("engine") or "DataGrid").strip()
                cols = _format_code_tokens(g.get("columns"))
                lines.append(f"  - `{gid}` (`{gengine}`): {cols}")
            elif str(g or "").strip():
                lines.append(f"  - `{str(g).strip()}`")

    if isinstance(modals, Sequence) and not isinstance(modals, (str, bytes)) and modals:
        has_any = True
        lines.append("- **Modals & Drawers**:")
        for m in modals:
            if isinstance(m, Mapping):
                mid = str(m.get("id") or "modal").strip()
                mkind = str(m.get("kind") or "Modal").strip()
                mtitle = str(m.get("title") or "").strip()
                mfields = _format_code_tokens(m.get("fields"))
                mactions = _format_code_tokens(m.get("actions"))
                title_part = f' "{mtitle}"' if mtitle else ""
                lines.append(
                    f"  - `{mid}` (`{mkind}`){title_part} — Trường: {mfields} · Hành động: {mactions}"
                )
            elif str(m or "").strip():
                lines.append(f"  - `{str(m).strip()}`")

    if isinstance(form_fields, Sequence) and not isinstance(form_fields, (str, bytes)) and form_fields:
        has_any = True
        lines.extend(
            [
                "",
                "| ID trường | Widget | Nhãn | Ràng buộc (Validation) |",
                "|---|---|---|---|",
            ]
        )
        for fld in form_fields:
            if isinstance(fld, Mapping):
                lines.append(
                    "| "
                    + " | ".join(
                        [
                            f"`{_md_cell(fld.get('id'))}`",
                            _md_cell(fld.get("widget")),
                            _md_cell(fld.get("label")),
                            _md_cell(fld.get("validation")),
                        ]
                    )
                    + " |"
                )

    if not has_any:
        lines.append("_Không khai báo chi tiết bố cục và thành phần UI._")

    return lines


def _format_interaction_matrix_md(matrix: Any) -> list[str]:
    """Định dạng khối 3.2 — Ma trận Sự kiện & Luồng Tương tác."""
    lines: list[str] = [
        "### 3.2 Ma trận Sự kiện & Luồng Tương tác (Trigger -> Input/State -> Service -> Outputs & Side Effects)",
        "",
    ]
    if not isinstance(matrix, Sequence) or isinstance(matrix, (str, bytes)) or not matrix:
        lines.append("_Không có sự kiện tương tác được khai báo._")
        return lines

    lines.extend(
        [
            "| Hàm xử lý | Loại | Trigger (Input) | State đầu vào | Service Call | Outputs | Side Effects |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for row in matrix:
        if not isinstance(row, Mapping):
            continue
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{_md_cell(row.get('callback_fn'))}`",
                    _md_cell(row.get("kind")),
                    _md_cell(_format_code_tokens(row.get("triggers")), fallback="—"),
                    _md_cell(_format_code_tokens(row.get("states")), fallback="—"),
                    _md_cell(_format_code_tokens(row.get("service_calls")), fallback="—"),
                    _md_cell(_format_code_tokens(row.get("outputs")), fallback="—"),
                    _md_cell(_format_code_tokens(row.get("side_effects")), fallback="—"),
                ]
            )
            + " |"
        )
    return lines


def _format_api_rbac_audit_md(contract: Mapping[str, Any] | None) -> list[str]:
    """Định dạng khối 3.3 — Hợp đồng DTO / API, Phân quyền RBAC & Audit Log."""
    lines: list[str] = [
        "### 3.3 Hợp đồng DTO / API, Phân quyền RBAC & Audit Log",
        "",
    ]
    if not isinstance(contract, Mapping):
        lines.append("_Không khai báo hợp đồng API/RBAC/Audit._")
        return lines

    menu_codes = _format_code_tokens(contract.get("menu_codes"))
    allowed_roles = _format_code_tokens(contract.get("allowed_roles"))
    write_guard = str(contract.get("write_guard") or "").strip() or "Kiểm quyền server-side theo vai trò"
    audit_entities = _format_code_tokens(contract.get("audit_entities"))

    lines.extend(
        [
            f"- **Menu Codes**: {menu_codes}",
            f"- **Vai trò được phép (Allowed Roles)**: {allowed_roles}",
            f"- **Quy tắc khóa ghi server-side (Write Guard)**: {write_guard}",
            f"- **Thực thể ghi Audit Log**: {audit_entities}",
        ]
    )

    dtos = contract.get("dtos")
    if isinstance(dtos, Sequence) and not isinstance(dtos, (str, bytes)) and dtos:
        for dto in dtos:
            if not isinstance(dto, Mapping):
                continue
            dname = str(dto.get("name") or "DTO").strip()
            dmod = str(dto.get("module") or "").strip()
            mod_suffix = f" (`{dmod}`)" if dmod else ""
            lines.extend(["", f"#### DTO `{dname}`{mod_suffix}", ""])
            fields = dto.get("fields")
            if isinstance(fields, Sequence) and not isinstance(fields, (str, bytes)) and fields:
                lines.extend(["| Trường | Kiểu | Ràng buộc |", "|---|---|---|"])
                for fld in fields:
                    if isinstance(fld, Mapping):
                        lines.append(
                            f"| `{_md_cell(fld.get('name'))}` | `{_md_cell(fld.get('type'))}` | {_md_cell(fld.get('constraints'))} |"
                        )
            else:
                lines.append("_Không có trường khai báo._")

    services = contract.get("service_functions")
    if isinstance(services, Sequence) and not isinstance(services, (str, bytes)) and services:
        lines.extend(
            [
                "",
                "| Hàm Service | Module | Decorators | Ghi Audit | Thực thể Audit |",
                "|---|---|---|---|---|",
            ]
        )
        for fn in services:
            if not isinstance(fn, Mapping):
                continue
            writes_audit = "Có" if bool(fn.get("writes_audit")) else "Không"
            lines.append(
                "| "
                + " | ".join(
                    [
                        f"`{_md_cell(fn.get('name'))}`",
                        f"`{_md_cell(fn.get('module'))}`",
                        _md_cell(_format_code_tokens(fn.get("decorators")), fallback="—"),
                        writes_audit,
                        _md_cell(_format_code_tokens(fn.get("audit_entities")), fallback="—"),
                    ]
                )
                + " |"
            )

    return lines


def _format_database_schema_md(tables: Any) -> list[str]:
    """Định dạng khối 3.4 — Schema CSDL Chi tiết của Màn hình."""
    lines: list[str] = [
        "### 3.4 Schema CSDL Chi tiết của Màn hình",
        "",
    ]
    if not isinstance(tables, Sequence) or isinstance(tables, (str, bytes)) or not tables:
        lines.append("_Màn hình không gắn bảng CSDL trực tiếp._")
        return lines

    for tbl in tables:
        if not isinstance(tbl, Mapping):
            continue
        tname = str(tbl.get("table_name") or tbl.get("name") or "TABLE").strip()
        domain = str(tbl.get("domain") or "").strip()
        desc = str(tbl.get("description") or "").strip()
        pk_cols = _format_code_tokens(tbl.get("primary_key"))

        domain_suffix = f" ({domain})" if domain else ""
        lines.append(f"#### Bảng `{tname}`{domain_suffix}")
        lines.append("")
        if desc:
            lines.append(f"- **Mô tả**: {desc}")
        lines.append(f"- **Primary Key**: {pk_cols}")

        cols = tbl.get("columns")
        if isinstance(cols, Sequence) and not isinstance(cols, (str, bytes)) and cols:
            lines.extend(
                [
                    "",
                    "| Cột | Kiểu | Nullable | PK/UQ/FK | Mặc định |",
                    "|---|---|---|---|---|",
                ]
            )
            for col in cols:
                if not isinstance(col, Mapping):
                    continue
                flags: list[str] = []
                if col.get("primary_key"):
                    flags.append("PK")
                if col.get("unique"):
                    flags.append("UQ")
                fk_ref = str(col.get("foreign_key") or "").strip()
                if fk_ref:
                    flags.append(f"FK -> `{fk_ref}`")
                flag_str = ", ".join(flags) if flags else "—"
                nullable_str = "NULL" if bool(col.get("nullable", True)) else "NOT NULL"
                default_val = col.get("default")
                default_str = f"`{_md_cell(default_val)}`" if default_val is not None and str(default_val).strip() else "—"
                lines.append(
                    f"| `{_md_cell(col.get('name'))}` | `{_md_cell(col.get('type'))}` | {nullable_str} | {flag_str} | {default_str} |"
                )

        fks = tbl.get("foreign_keys")
        if isinstance(fks, Sequence) and not isinstance(fks, (str, bytes)) and fks:
            lines.append("")
            lines.append("- **Foreign Keys**:")
            for fk in fks:
                if isinstance(fk, Mapping):
                    col = str(fk.get("column") or "").strip()
                    ref_t = str(fk.get("references_table") or "").strip()
                    ref_c = str(fk.get("references_column") or "").strip()
                    cname = str(fk.get("constraint_name") or "").strip()
                    on_del = str(fk.get("on_delete") or "").strip()
                    extra = ", ".join(p for p in (cname, f"ON DELETE {on_del}" if on_del else "") if p)
                    suffix = f" ({extra})" if extra else ""
                    lines.append(f"  - `{col}` -> `{ref_t}({ref_c})`{suffix}")

        idxs = tbl.get("indexes")
        if isinstance(idxs, Sequence) and not isinstance(idxs, (str, bytes)) and idxs:
            lines.append("- **Indexes**:")
            for idx in idxs:
                if isinstance(idx, Mapping):
                    iname = str(idx.get("name") or "index").strip()
                    uflag = " [UNIQUE]" if idx.get("unique") else ""
                    icols = _format_code_tokens(idx.get("columns"))
                    lines.append(f"  - `{iname}`{uflag}: {icols}")

        checks = tbl.get("check_constraints")
        if isinstance(checks, Sequence) and not isinstance(checks, (str, bytes)) and checks:
            lines.append("- **Check Constraints**:")
            for chk in checks:
                if isinstance(chk, Mapping):
                    cname = str(chk.get("name") or "check").strip()
                    expr = str(chk.get("sqltext") or chk.get("expression") or chk.get("rule") or "").strip()
                    lines.append(f"  - `{cname}`: `{expr}`" if expr else f"  - `{cname}`")
                elif str(chk or "").strip():
                    lines.append(f"  - `{str(chk).strip()}`")

        lines.append("")

    return lines


def _format_state_machine_md(sm: Mapping[str, Any] | None) -> list[str]:
    """Định dạng khối 3.5 — Sơ đồ Chuyển Trạng thái (State Machine)."""
    lines: list[str] = [
        "### 3.5 Sơ đồ Chuyển Trạng thái (State Machine)",
        "",
    ]
    if not isinstance(sm, Mapping):
        lines.append("_Màn hình không có State Machine chuyển trạng thái riêng._")
        return lines

    entity = str(sm.get("entity") or "").strip()
    states = sm.get("states")
    transitions = sm.get("transitions")
    mermaid_src = str(sm.get("mermaid") or "").strip()

    has_any = bool(entity or states or transitions or mermaid_src)
    if not has_any:
        lines.append("_Màn hình không có State Machine chuyển trạng thái riêng._")
        return lines

    if entity:
        lines.append(f"- **Thực thể**: `{entity}`")
    if isinstance(states, Sequence) and not isinstance(states, (str, bytes)) and states:
        lines.append(f"- **Tập trạng thái**: {_format_code_tokens(states)}")

    if isinstance(transitions, Sequence) and not isinstance(transitions, (str, bytes)) and transitions:
        lines.extend(
            [
                "",
                "| Từ trạng thái | Sự kiện | Sang trạng thái | Điều kiện chắn (Guard) |",
                "|---|---|---|---|",
            ]
        )
        for tr in transitions:
            if not isinstance(tr, Mapping):
                continue
            lines.append(
                "| "
                + " | ".join(
                    [
                        f"`{_md_cell(tr.get('from_state'))}`",
                        f"`{_md_cell(tr.get('event'))}`",
                        f"`{_md_cell(tr.get('to_state'))}`",
                        _md_cell(tr.get("guard")),
                    ]
                )
                + " |"
            )

    if not mermaid_src and isinstance(transitions, Sequence) and not isinstance(transitions, (str, bytes)) and transitions:
        m_lines = ["stateDiagram-v2"]
        for tr in transitions:
            if isinstance(tr, Mapping):
                fs = str(tr.get("from_state") or "[*]").strip() or "[*]"
                ts = str(tr.get("to_state") or "[*]").strip() or "[*]"
                ev = str(tr.get("event") or "").strip()
                m_lines.append(f"    {fs} --> {ts}" + (f": {ev}" if ev else ""))
        mermaid_src = "\n".join(m_lines)

    if mermaid_src:
        if not mermaid_src.lstrip().startswith("stateDiagram"):
            mermaid_src = "stateDiagram-v2\n" + mermaid_src
        lines.extend(["", "```mermaid", mermaid_src, "```"])

    return lines


def format_deep_anatomy_markdown(deep_anatomy: Mapping[str, Any] | None) -> str:
    """Định dạng 5 khối Giải phẫu Màn hình Sâu (`deep_anatomy`) sang Markdown độc lập ngôn ngữ."""
    if not isinstance(deep_anatomy, Mapping) or not _has_deep_anatomy_content(deep_anatomy):
        return ""

    blocks: list[str] = [
        "## 3. Giải phẫu Màn hình Sâu (Deep Screen Anatomy — Độc lập Ngôn ngữ)",
        "",
        "Các hợp đồng cấu trúc, luồng sự kiện, phân quyền, schema dữ liệu và máy trạng thái dưới đây "
        "độc lập với framework và cần được ánh xạ đầy đủ 100% sang Tech Stack đích.",
        "",
        *_format_layout_and_components_md(
            deep_anatomy.get("layout_and_components")
            if isinstance(deep_anatomy.get("layout_and_components"), Mapping)
            else None
        ),
        "",
        *_format_interaction_matrix_md(deep_anatomy.get("interaction_matrix")),
        "",
        *_format_api_rbac_audit_md(
            deep_anatomy.get("api_rbac_audit_contract")
            if isinstance(deep_anatomy.get("api_rbac_audit_contract"), Mapping)
            else None
        ),
        "",
        *_format_database_schema_md(deep_anatomy.get("database_schema")),
        "",
        *_format_state_machine_md(
            deep_anatomy.get("state_machine")
            if isinstance(deep_anatomy.get("state_machine"), Mapping)
            else None
        ),
    ]
    return "\n".join(blocks).strip()


def compile_prompt(
    item: Mapping[str, Any],
    *,
    target_stack: str = DEFAULT_STACK_CODE,
    variables: Mapping[str, Any] | None = None,
    include_business_pitfalls: bool = True,
    include_tech_pitfalls: bool = True,
) -> dict[str, Any]:
    """Biên dịch một mục tri thức thành Prompt Markdown hoàn chỉnh theo Tech Stack đích.

    Trả về dict gồm:
    `prompt_md`, `target_stack`, `stack_name`, `business_pitfall_count`,
    `tech_pitfall_count`, `char_count`, `has_deep_anatomy`.
    """
    profile = get_stack_profile(target_stack)
    resolved_stack_code = str(profile["code"])
    meta_raw = item.get("meta")
    meta: Mapping[str, Any] = meta_raw if isinstance(meta_raw, Mapping) else {}

    title_raw = str(item.get("title") or item.get("code") or "Chức năng hệ thống").strip()
    code = str(item.get("code") or "KB_ITEM").strip()
    category = str(item.get("category") or "SCREEN_BLUEPRINT").strip().upper()
    scope_tier = str(item.get("scope_tier") or "UNIVERSAL").strip().upper()
    archetype_code = str(item.get("archetype_code") or meta.get("ux_pattern") or "").strip()
    item_version = item.get("item_version") or 1

    # Dựng bảng biến hợp nhất theo thứ tự ưu tiên:
    # 1) mặc định cơ sở -> 2) mặc định từ meta.variables -> 3) biến người dùng truyền vào
    merged_vars: dict[str, Any] = {
        "project_name": "Dự án mới",
        "entity_name": title_raw,
        "target_stack": resolved_stack_code,
    }
    if "requested_stack" in profile:
        merged_vars["custom_stack"] = str(profile["requested_stack"])

    merged_vars.update(_extract_meta_default_vars(meta))
    if variables:
        for k, v in variables.items():
            if v is not None and str(v).strip():
                merged_vars[k] = v

    # Resolve database_default và các trường của profile bằng render_template_vars
    if "db_dialect" not in merged_vars or not str(merged_vars.get("db_dialect", "")).strip():
        merged_vars["db_dialect"] = render_template_vars(
            str(profile["database_default"]), merged_vars
        )

    stack_name = render_template_vars(str(profile["name"]), merged_vars)
    frontend_desc = render_template_vars(str(profile["frontend"]), merged_vars)
    backend_desc = render_template_vars(str(profile["backend"]), merged_vars)
    db_desc = render_template_vars(str(merged_vars["db_dialect"]), merged_vars)
    validation_desc = render_template_vars(str(profile["validation"]), merged_vars)
    testing_desc = render_template_vars(str(profile["testing"]), merged_vars)
    arch_rules = [
        render_template_vars(str(rule), merged_vars)
        for rule in profile.get("architecture_rules", [])
    ]
    ui_rules = [
        render_template_vars(str(rule), merged_vars)
        for rule in profile.get("ui_guidelines", [])
    ]

    title_rendered = render_template_vars(title_raw, merged_vars)
    project_name_rendered = str(merged_vars.get("project_name") or "Dự án mới")
    category_label = _CATEGORY_LABELS.get(category, category)
    tier_label = _TIER_LABELS.get(scope_tier, scope_tier)
    archetype_display = archetype_code or "Master-Detail / Phân tầng chuẩn"

    # Phần đầu & Metadata
    header_lines: list[str] = [
        f"# Đặc tả triển khai: {title_rendered}",
        "",
        f"- **Dự án**: {project_name_rendered}",
        f"- **Mã mục tri thức**: `{code}` (v{item_version} · {category_label} · {tier_label})",
        f"- **Tech Stack đích**: {stack_name} (`{resolved_stack_code}`)",
        f"- **CSDL**: {db_desc}",
        f"- **Mẫu kiến trúc**: `{archetype_display}`",
    ]
    route_str = _format_meta_list(meta.get("route") or meta.get("routes"))
    roles_str = _format_meta_list(meta.get("roles"))
    tables_str = _format_meta_list(meta.get("tables"))
    lessons_str = _format_meta_list(meta.get("related_lessons"))
    if route_str:
        header_lines.append(f"- **Tuyến đường tham chiếu (Route)**: {route_str}")
    if roles_str:
        header_lines.append(f"- **Phân quyền tham chiếu (RBAC)**: {roles_str}")
    if tables_str:
        header_lines.append(f"- **Thực thể / Bảng dữ liệu tham chiếu**: {tables_str}")
    if lessons_str:
        header_lines.append(f"- **Bài học liên kết**: {lessons_str}")
    task_refs_str = _format_task_artifact_refs(meta.get("related_tasks"))
    shot_refs_str = _format_screenshot_refs(meta.get("screenshots"))
    if task_refs_str:
        header_lines.append(f"- **Hồ sơ Task liên quan**: {task_refs_str}")
    if shot_refs_str:
        header_lines.append(f"- **Ảnh màn hình tham chiếu**: {shot_refs_str}")

    # Phần 1: Bối cảnh & Mục tiêu nghiệp vụ
    core_source = str(item.get("prompt_core_md") or "").strip()
    if not core_source:
        core_source = str(item.get("content_md") or "").strip()
    if not core_source:
        core_source = str(item.get("summary") or "").strip()

    summary_text = render_template_vars(str(item.get("summary") or "").strip(), merged_vars)
    core_rendered = render_template_vars(core_source, merged_vars)

    section_1_lines: list[str] = ["## 1. Bối cảnh & Mục tiêu nghiệp vụ", ""]
    if summary_text and summary_text not in core_rendered:
        section_1_lines.append(summary_text)
        section_1_lines.append("")
    if core_rendered:
        section_1_lines.append(core_rendered)
    else:
        section_1_lines.append(
            f"Triển khai chức năng **{title_rendered}** cho dự án **{project_name_rendered}** "
            "đáp ứng đầy đủ luồng nghiệp vụ, phân quyền và kiểm soát dữ liệu."
        )

    # Phần 2: Khung Kiến trúc & Ràng buộc Công nghệ đích
    section_2_lines: list[str] = [
        f"## 2. Khung Kiến trúc & Ràng buộc Công nghệ đích ({stack_name})",
        "",
        f"- **Frontend**: {frontend_desc}",
        f"- **Backend**: {backend_desc}",
        f"- **CSDL**: {db_desc}",
        f"- **Validation**: {validation_desc}",
        f"- **Kiểm thử & Công cụ chất lượng**: {testing_desc}",
    ]
    if arch_rules:
        section_2_lines.extend(["", "### Quy tắc Kiến trúc & Bảo mật", ""])
        section_2_lines.extend(f"- {rule}" for rule in arch_rules)
    if ui_rules:
        section_2_lines.extend(["", "### Quy chuẩn Giao diện (UI/UX)", ""])
        section_2_lines.extend(f"- {rule}" for rule in ui_rules)

    sections: list[str] = [
        "\n".join(header_lines),
        "\n".join(section_1_lines),
        "\n".join(section_2_lines),
    ]

    # Phần 3: Giải phẫu Màn hình Sâu (nếu có trong meta.deep_anatomy)
    raw_anatomy = meta.get("deep_anatomy")
    anatomy_md = format_deep_anatomy_markdown(
        raw_anatomy if isinstance(raw_anatomy, Mapping) else None
    )
    has_deep_anatomy = bool(anatomy_md)
    if anatomy_md:
        sections.append(render_template_vars(anatomy_md, merged_vars))

    # Phần Cảnh báo Lỗi Nghiệp vụ (độc lập Tech Stack — bảo toàn 100%)
    biz_pitfalls = _normalize_pitfalls(item.get("business_pitfalls"))
    biz_count = 0
    if include_business_pitfalls and biz_pitfalls:
        biz_count = len(biz_pitfalls)
        sections.append(
            _format_pitfall_section(
                BUSINESS_PITFALLS_HEADING,
                biz_pitfalls,
                merged_vars,
                intro_note=(
                    "Các quy tắc và biên dữ liệu dưới đây độc lập với ngôn ngữ/framework "
                    "và bắt buộc phải được bảo toàn 100% khi triển khai."
                ),
            )
        )

    # Phần Cảnh báo Kỹ thuật & UI/UX
    tech_pitfalls = _normalize_pitfalls(item.get("tech_pitfalls"))
    tech_count = 0
    if include_tech_pitfalls and tech_pitfalls:
        tech_count = len(tech_pitfalls)
        sections.append(
            _format_pitfall_section(
                TECH_PITFALLS_HEADING,
                tech_pitfalls,
                merged_vars,
            )
        )

    # Phần Yêu cầu kiểm thử & Nghiệm thu
    qa_section = "\n".join(
        [
            "## Yêu cầu kiểm thử & Nghiệm thu",
            "",
            "1. **Unit & Integration Tests**: viết test hành vi trước (red -> green) cho toàn bộ hàm nghiệp vụ thuần, biên dữ liệu và các cạm bẫy nghiệp vụ đã liệt kê ở trên.",
            "2. **Bảo mật & Phân quyền RBAC server-side**: mọi thao tác ghi/sửa/xóa/duyệt bắt buộc kiểm quyền tại tầng Service, có test phủ cả trường hợp từ chối quyền (403) và ghi Audit Log trong cùng transaction.",
            "3. **Đủ 4 trạng thái giao diện (Sáng & Tối)**: kiểm chứng đầy đủ trạng thái đang tải, trống, lỗi (giữ nguyên dữ liệu cũ kèm nút Thử lại) và có dữ liệu ở độ phân giải 1440x900 và 1366x768.",
            "4. **Kiểm thử E2E full-action & Cuộn 2 chiều (`E2E-001`)**: kiểm kê và bấm thử 100% thành phần có hành động trên màn hình, đo độ trễ phản hồi main thread (`requestAnimationFrame < 1500 ms`) và không còn spinner treo; kiểm chứng trên mọi vùng cuộn nội bộ ở `1440x900` và `1366x768`: `rect.bottom <= innerHeight`, `rect.right <= innerWidth`, kéo cuộn dọc `scrollTop > 0` tới dòng cuối và hiển thị đủ cột cuối / kéo `scrollLeft > 0` không bị thanh cuộn ngang che khuất.",
        ]
    )
    sections.append(qa_section)

    prompt_md = "\n\n".join(sections).strip() + "\n"
    return {
        "prompt_md": prompt_md,
        "target_stack": resolved_stack_code,
        "stack_name": stack_name,
        "business_pitfall_count": biz_count,
        "tech_pitfall_count": tech_count,
        "char_count": len(prompt_md),
        "has_deep_anatomy": has_deep_anatomy,
    }


# Bí danh tương thích với mô tả trong docs/tasks/999-ai-engineering-playbook/task.md
compile_screen_or_template_prompt = compile_prompt
