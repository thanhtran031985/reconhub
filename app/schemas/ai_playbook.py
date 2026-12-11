"""Pydantic v2 DTOs & hằng số nghiệp vụ cho AI Engineering Playbook & Screen Knowledge Base (Task 999).

Định nghĩa 9 danh mục tri thức (8 trụ cột + hồ sơ màn hình), 3 tầng kế thừa
(``UNIVERSAL`` -> ``STACK_PACK`` -> ``PROJECT_LOCAL``), 5 chuẩn AI coding agents
và toàn bộ DTO cho CRUD, thăng hạng tầng, biên dịch Prompt đa-stack, đóng gói
Starter Kit và trao đổi liên dự án (``kb-bundle.json``).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Hằng số & Literals chuẩn hóa
# ---------------------------------------------------------------------------

KbCategory = Literal[
    "ARCHITECTURE",
    "PRD_SPEC_ADR",
    "DESIGN_SYSTEM",
    "PROMPT_TEMPLATE",
    "AGENT_RULE",
    "AGENT_SKILL",
    "LESSON_LEARNED",
    "QUALITY_GATE",
    "SCREEN_BLUEPRINT",
]

KB_CATEGORIES: tuple[str, ...] = (
    "ARCHITECTURE",
    "PRD_SPEC_ADR",
    "DESIGN_SYSTEM",
    "PROMPT_TEMPLATE",
    "AGENT_RULE",
    "AGENT_SKILL",
    "LESSON_LEARNED",
    "QUALITY_GATE",
    "SCREEN_BLUEPRINT",
)

KB_CATEGORY_LABELS: dict[str, str] = {
    "ARCHITECTURE": "Kiến trúc hệ thống",
    "PRD_SPEC_ADR": "PRD, Spec và ADR",
    "DESIGN_SYSTEM": "Design System và UI/UX",
    "PROMPT_TEMPLATE": "Mẫu Prompt đặc tả",
    "AGENT_RULE": "Quy tắc AI Agent",
    "AGENT_SKILL": "Kỹ năng và Quy trình",
    "LESSON_LEARNED": "Bài học dự án",
    "QUALITY_GATE": "Cổng chất lượng và Kiểm thử",
    "SCREEN_BLUEPRINT": "Hồ sơ Màn hình",
}

KbScopeTier = Literal["UNIVERSAL", "STACK_PACK", "PROJECT_LOCAL"]

KB_SCOPE_TIERS: tuple[str, ...] = (
    "UNIVERSAL",
    "STACK_PACK",
    "PROJECT_LOCAL",
)

KB_SCOPE_TIER_LABELS: dict[str, str] = {
    "UNIVERSAL": "Chung mọi dự án",
    "STACK_PACK": "Theo Stack",
    "PROJECT_LOCAL": "Riêng dự án",
}

KbAiTarget = Literal["antigravity", "claude", "cursor", "copilot", "windsurf"]

KB_AI_TARGETS: tuple[str, ...] = (
    "antigravity",
    "claude",
    "cursor",
    "copilot",
    "windsurf",
)

KB_AI_TARGET_LABELS: dict[str, str] = {
    "antigravity": "Antigravity / Codex (AGENTS.md)",
    "claude": "Claude Code (CLAUDE.md)",
    "cursor": "Cursor (.cursor/rules/*.mdc)",
    "copilot": "GitHub Copilot (.github/)",
    "windsurf": "Windsurf / Cline (.windsurf/)",
}

KbExportMode = Literal["NEW_PROJECT", "SYSTEM_BLUEPRINT"]

KB_EXPORT_MODES: tuple[str, ...] = (
    "NEW_PROJECT",
    "SYSTEM_BLUEPRINT",
)

KB_EXPORT_MODE_LABELS: dict[str, str] = {
    "NEW_PROJECT": "Khởi tạo Dự án Mới (New Project Starter Kit)",
    "SYSTEM_BLUEPRINT": "Chuyển đổi Hệ thống sang AI và Tech Stack Khác (Full System Blueprint)",
}

KbScreenshotKind = Literal["SCREEN", "FEATURE", "MODAL"]

KB_SCREENSHOT_KINDS: tuple[str, ...] = ("SCREEN", "FEATURE", "MODAL")

KB_SCREENSHOT_KIND_LABELS: dict[str, str] = {
    "SCREEN": "Màn hình chính",
    "FEATURE": "Chức năng / Tab",
    "MODAL": "Modal / Drawer",
}

KbPitfallSeverity = Literal["HIGH", "MEDIUM", "LOW"]

_PROJECT_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_\-]{1,59}$")
_ITEM_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_\-\.]{1,79}$")


def _clean_optional_str(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


def _normalize_pitfalls(items: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for raw in items or []:
        if isinstance(raw, KbPitfallDTO):
            normalized.append(raw.model_dump())
        elif isinstance(raw, dict):
            validated = KbPitfallDTO.model_validate(raw)
            merged = dict(raw)
            merged.update(validated.model_dump())
            normalized.append(merged)
        else:
            raise ValueError("Mỗi cảnh báo lỗi phải là đối tượng JSON hợp lệ.")
    return normalized


# ---------------------------------------------------------------------------
# DTOs Dự án, Cảnh báo Lỗi & Stack Profile
# ---------------------------------------------------------------------------


class StackProfileDTO(BaseModel):
    code: str = Field(..., min_length=1, max_length=60)
    label: str = Field(..., min_length=1, max_length=120)
    frontend: str = ""
    backend: str = ""
    database: str = ""
    ui_library: str = ""
    testing: str = ""
    conventions: list[str] = Field(default_factory=list)


class KbProjectCreateDTO(BaseModel):
    code: str = Field(..., min_length=2, max_length=60)
    name: str = Field(..., min_length=1, max_length=200)
    tech_stack_summary: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=1000)

    @field_validator("code")
    @classmethod
    def _validate_code(cls, v: str) -> str:
        code = v.strip().upper()
        if not _PROJECT_CODE_RE.match(code):
            raise ValueError("Mã dự án chỉ gồm chữ HOA, số, gạch dưới hoặc gạch nối (2-60 ký tự).")
        return code

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Tên dự án không được để trống.")
        return s

    @field_validator("tech_stack_summary", "description")
    @classmethod
    def _clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional_str(v)


class KbPitfallDTO(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    severity: KbPitfallSeverity = "HIGH"
    detail: str = Field(..., min_length=1, max_length=2000)
    guard: str | None = Field(default=None, max_length=500)

    @field_validator("severity", mode="before")
    @classmethod
    def _normalize_severity(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().upper()
        return v

    @field_validator("title", "detail")
    @classmethod
    def _validate_non_empty(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Trường tiêu đề và mô tả cảnh báo lỗi không được để trống.")
        return s

    @field_validator("guard")
    @classmethod
    def _clean_guard(cls, v: str | None) -> str | None:
        return _clean_optional_str(v)


# ---------------------------------------------------------------------------
# DTOs Mục Tri thức (Create / Update / Promote)
# ---------------------------------------------------------------------------


class KbItemCreateDTO(BaseModel):
    code: str = Field(..., min_length=2, max_length=80)
    project_code: str = Field(default="GLOBAL", min_length=2, max_length=60)
    title: str = Field(..., min_length=1, max_length=240)
    category: KbCategory
    scope_tier: KbScopeTier = "UNIVERSAL"
    stack_pack_code: str | None = Field(default=None, max_length=60)
    archetype_code: str | None = Field(default=None, max_length=60)
    summary: str | None = Field(default=None, max_length=500)
    content_md: str = Field(..., min_length=1)
    prompt_core_md: str | None = None
    business_pitfalls: list[dict[str, Any]] = Field(default_factory=list)
    tech_pitfalls: list[dict[str, Any]] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)
    source_ref: str | None = Field(default=None, max_length=300)
    is_active: bool = True
    change_note: str | None = Field(default=None, max_length=500)
    row_version: int | None = Field(default=None, ge=1)

    @field_validator("code")
    @classmethod
    def _validate_code(cls, v: str) -> str:
        code = v.strip().upper()
        if not _ITEM_CODE_RE.match(code):
            raise ValueError("Mã mục tri thức chỉ gồm chữ HOA, số, dấu gạch dưới, gạch nối hoặc chấm (2-80 ký tự).")
        return code

    @field_validator("project_code")
    @classmethod
    def _validate_project_code(cls, v: str) -> str:
        code = v.strip().upper()
        if not _PROJECT_CODE_RE.match(code):
            raise ValueError("Mã dự án không hợp lệ.")
        return code

    @field_validator("category", "scope_tier", mode="before")
    @classmethod
    def _upper_enum(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().upper()
        return v

    @field_validator("title", "content_md")
    @classmethod
    def _validate_required_text(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Tiêu đề và nội dung Markdown không được để trống.")
        return s

    @field_validator("stack_pack_code", "summary", "prompt_core_md", "source_ref", "change_note")
    @classmethod
    def _clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional_str(v)

    @field_validator("archetype_code")
    @classmethod
    def _clean_archetype(cls, v: str | None) -> str | None:
        cleaned = _clean_optional_str(v)
        return cleaned.upper() if cleaned else None

    @field_validator("business_pitfalls", "tech_pitfalls")
    @classmethod
    def _validate_pitfalls(cls, v: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return _normalize_pitfalls(v)

    @model_validator(mode="after")
    def _validate_tier_rules(self) -> KbItemCreateDTO:
        if self.scope_tier == "STACK_PACK" and not self.stack_pack_code:
            raise ValueError("Cần chỉ định mã Stack Pack khi chọn tầng Theo Stack.")
        return self


class KbItemUpdateDTO(BaseModel):
    code: str | None = Field(default=None, min_length=2, max_length=80)
    project_code: str | None = Field(default=None, min_length=2, max_length=60)
    title: str | None = Field(default=None, min_length=1, max_length=240)
    category: KbCategory | None = None
    scope_tier: KbScopeTier | None = None
    stack_pack_code: str | None = Field(default=None, max_length=60)
    archetype_code: str | None = Field(default=None, max_length=60)
    summary: str | None = Field(default=None, max_length=500)
    content_md: str | None = None
    prompt_core_md: str | None = None
    business_pitfalls: list[dict[str, Any]] | None = None
    tech_pitfalls: list[dict[str, Any]] | None = None
    meta: dict[str, Any] | None = None
    source_ref: str | None = Field(default=None, max_length=300)
    is_active: bool | None = None
    change_note: str | None = Field(default=None, max_length=500)
    row_version: int | None = Field(default=None, ge=1)

    @field_validator("code")
    @classmethod
    def _validate_code(cls, v: str | None) -> str | None:
        if v is None:
            return None
        code = v.strip().upper()
        if not _ITEM_CODE_RE.match(code):
            raise ValueError("Mã mục tri thức không hợp lệ.")
        return code

    @field_validator("project_code")
    @classmethod
    def _validate_project_code(cls, v: str | None) -> str | None:
        if v is None:
            return None
        code = v.strip().upper()
        if not _PROJECT_CODE_RE.match(code):
            raise ValueError("Mã dự án không hợp lệ.")
        return code

    @field_validator("category", "scope_tier", mode="before")
    @classmethod
    def _upper_enum(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().upper()
        return v

    @field_validator("title", "content_md")
    @classmethod
    def _validate_optional_non_empty(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("Tiêu đề và nội dung Markdown không được để trống.")
        return s

    @field_validator("stack_pack_code", "summary", "prompt_core_md", "source_ref", "change_note")
    @classmethod
    def _clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional_str(v)

    @field_validator("archetype_code")
    @classmethod
    def _clean_archetype(cls, v: str | None) -> str | None:
        cleaned = _clean_optional_str(v)
        return cleaned.upper() if cleaned else None

    @field_validator("business_pitfalls", "tech_pitfalls")
    @classmethod
    def _validate_pitfalls(cls, v: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
        if v is None:
            return None
        return _normalize_pitfalls(v)

    @model_validator(mode="after")
    def _validate_tier_rules(self) -> KbItemUpdateDTO:
        if self.scope_tier == "STACK_PACK" and not self.stack_pack_code:
            raise ValueError("Cần chỉ định mã Stack Pack khi chọn tầng Theo Stack.")
        return self


class KbPromoteTierDTO(BaseModel):
    target_tier: Literal["UNIVERSAL", "STACK_PACK"]
    stack_pack_code: str | None = Field(default=None, max_length=60)
    change_note: str | None = Field(default=None, max_length=500)
    row_version: int | None = Field(default=None, ge=1)

    @field_validator("target_tier", mode="before")
    @classmethod
    def _upper_tier(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().upper()
        return v

    @field_validator("stack_pack_code", "change_note")
    @classmethod
    def _clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional_str(v)

    @model_validator(mode="after")
    def _validate_promote(self) -> KbPromoteTierDTO:
        if self.target_tier == "STACK_PACK" and not self.stack_pack_code:
            raise ValueError("Cần chỉ định mã Stack Pack khi thăng hạng lên tầng Theo Stack.")
        return self


# ---------------------------------------------------------------------------
# DTOs Biên dịch Prompt & Xuất/Nhập Gói Hybrid Đa-AI
# ---------------------------------------------------------------------------


class KbPromptCompileRequestDTO(BaseModel):
    item_id: int = Field(..., ge=1)
    target_stack: str = Field(default="python-dash-mantine", min_length=1, max_length=60)
    variables: dict[str, str] = Field(default_factory=dict)
    include_business_pitfalls: bool = True
    include_tech_pitfalls: bool = True

    @field_validator("target_stack")
    @classmethod
    def _clean_stack(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Tech Stack đích không được để trống.")
        return s


class KbBundleExportOptionsDTO(BaseModel):
    export_mode: KbExportMode = "NEW_PROJECT"
    project_name: str = Field(..., min_length=1, max_length=200)
    project_code: str = Field(..., min_length=2, max_length=60)
    target_stack: str = Field(default="python-dash-mantine", min_length=1, max_length=60)
    db_dialect: str = Field(default="PostgreSQL", min_length=1, max_length=60)
    include_tiers: list[str] = Field(default_factory=lambda: ["UNIVERSAL", "STACK_PACK"])
    stack_packs: list[str] = Field(default_factory=list)
    include_screen_blueprints: bool = True
    selected_screen_codes: list[str] | None = None
    ai_targets: list[str] = Field(default_factory=lambda: list(KB_AI_TARGETS))
    include_explorer_html: bool = True
    include_task_artifacts: bool = True
    include_screenshots: bool = True

    @field_validator("export_mode", mode="before")
    @classmethod
    def _normalize_export_mode(cls, v: Any) -> Any:
        if v is None:
            return "NEW_PROJECT"
        if isinstance(v, str):
            s = v.strip().upper()
            return s if s else "NEW_PROJECT"
        return v

    @field_validator("project_name", "target_stack", "db_dialect")
    @classmethod
    def _clean_required(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Tham số đóng gói không được để trống.")
        return s

    @field_validator("project_code")
    @classmethod
    def _validate_project_code(cls, v: str) -> str:
        code = v.strip().upper()
        if not _PROJECT_CODE_RE.match(code):
            raise ValueError("Mã dự án đích chỉ gồm chữ HOA, số, gạch dưới hoặc gạch nối (2-60 ký tự).")
        return code

    @field_validator("include_tiers")
    @classmethod
    def _validate_tiers(cls, v: list[str]) -> list[str]:
        allowed = set(KB_SCOPE_TIERS)
        out: list[str] = []
        seen: set[str] = set()
        for item in v or []:
            tier = str(item or "").strip().upper()
            if not tier:
                continue
            if tier not in allowed:
                raise ValueError(f"Tầng tri thức không hợp lệ: {tier}")
            if tier not in seen:
                seen.add(tier)
                out.append(tier)
        if not out:
            raise ValueError("Cần chọn ít nhất 1 tầng tri thức để đóng gói.")
        return out

    @field_validator("stack_packs")
    @classmethod
    def _clean_stack_packs(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for item in v or []:
            s = str(item or "").strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out

    @field_validator("selected_screen_codes")
    @classmethod
    def _clean_screen_codes(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        out: list[str] = []
        seen: set[str] = set()
        for item in v:
            code = str(item or "").strip().upper()
            if code and code not in seen:
                seen.add(code)
                out.append(code)
        return out

    @field_validator("ai_targets")
    @classmethod
    def _validate_ai_targets(cls, v: list[str]) -> list[str]:
        allowed = set(KB_AI_TARGETS)
        out: list[str] = []
        seen: set[str] = set()
        for item in v or []:
            tgt = str(item or "").strip().lower()
            if not tgt:
                continue
            if tgt not in allowed:
                raise ValueError(f"Đích AI không hợp lệ: {tgt}")
            if tgt not in seen:
                seen.add(tgt)
                out.append(tgt)
        if not out:
            raise ValueError("Cần chọn ít nhất 1 hệ sinh thái AI đích.")
        return out


class KbBundlePayloadDTO(BaseModel):
    schema_version: str = Field(default="1.0", min_length=1, max_length=20)
    exported_at: str | None = None
    source_project: str = Field(..., min_length=1, max_length=60)
    projects: list[dict[str, Any]] = Field(default_factory=list)
    items: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("source_project")
    @classmethod
    def _validate_source_project(cls, v: str) -> str:
        s = v.strip().upper()
        if not s:
            raise ValueError("Mã dự án nguồn không được để trống.")
        return s
