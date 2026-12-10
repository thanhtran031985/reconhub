"""Pure Engine — Cross-AI Hybrid Exporter & Offline `kb-explorer.html` Generator.

Biên dịch kho tri thức `RECON_KB_ITEM` từ một nguồn chuẩn trung tâm sang cấu trúc
gốc của 5 hệ sinh thái AI coding agents phổ biến:
1. Google Antigravity / OpenAI Codex / OpenCode / Aider (`AGENTS.md`, `.agents/`)
2. Claude Code (`CLAUDE.md`, `.claude/rules/`, `.claude/commands/`)
3. Cursor (`.cursor/rules/*.mdc` với MDC YAML frontmatter hợp lệ)
4. GitHub Copilot (`.github/copilot-instructions.md`, `.github/instructions/`, `.github/prompts/`)
5. Windsurf / Cline / Roo Code (`.windsurf/rules/*.md`, `.clinerules/*.md`)

Kèm theo:
- Bộ khung dự án mới (`docs/PRD.md`, `docs/specs/01_architecture_adr.md`,
  `designs/tokens.json`, `docs/tasks/`, `docs/ai-memory/README.md`).
- Thư mục `screen-blueprints/<CODE>.md` cho các Hồ sơ Màn hình được chọn.
- Tệp trao đổi liên dự án `kb-bundle.json` (chuẩn Import & Merge ngược vào ReconHub).
- Ứng dụng HTML tĩnh 1 tệp `kb-explorer.html` chạy hoàn toàn offline (0 CDN,
  escape XSS nghiêm ngặt, 0 DOM HTML thô).
- Đóng gói `.zip` xác định (deterministic) hoàn toàn trong bộ nhớ.

Module 100% hàm thuần Python (chỉ dùng stdlib + `kb_prompt_compiler`), không phụ thuộc DB hay UI.
"""

from __future__ import annotations

import copy
import html
import io
import json
import re
import zipfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final

from app.engine.kb_prompt_compiler import (
    BUSINESS_PITFALLS_HEADING,
    DEFAULT_STACK_CODE,
    TECH_PITFALLS_HEADING,
    compile_prompt,
    get_stack_profile,
    list_stack_profiles,
    render_template_vars,
)

BUNDLE_SCHEMA_VERSION: Final[str] = "1.0"
DEFAULT_INCLUDE_TIERS: Final[tuple[str, ...]] = ("UNIVERSAL", "STACK_PACK")

AI_TARGET_ADAPTERS: dict[str, dict[str, Any]] = {
    "antigravity": {
        "code": "antigravity",
        "name": "Google Antigravity / OpenAI Codex / OpenCode / Aider",
        "entry_file": "AGENTS.md",
        "rules_dir": ".agents/rules",
        "skills_dir": ".agents/skills",
        "description": "Chuẩn mở AGENTS.md + .agents/rules/*.md + .agents/skills/<slug>/SKILL.md",
    },
    "claude": {
        "code": "claude",
        "name": "Claude Code (Anthropic)",
        "entry_file": "CLAUDE.md",
        "rules_dir": ".claude/rules",
        "commands_dir": ".claude/commands",
        "description": "CLAUDE.md + .claude/rules/*.md + .claude/commands/<slug>.md",
    },
    "cursor": {
        "code": "cursor",
        "name": "Cursor IDE",
        "entry_file": ".cursor/rules/00-project-core.mdc",
        "rules_dir": ".cursor/rules",
        "description": ".cursor/rules/<slug>.mdc với YAML frontmatter chuẩn MDC (description, globs, alwaysApply)",
    },
    "copilot": {
        "code": "copilot",
        "name": "GitHub Copilot",
        "entry_file": ".github/copilot-instructions.md",
        "instructions_dir": ".github/instructions",
        "prompts_dir": ".github/prompts",
        "description": ".github/copilot-instructions.md + .github/instructions/*.instructions.md + .github/prompts/*.prompt.md",
    },
    "windsurf": {
        "code": "windsurf",
        "name": "Windsurf / Cline / Roo Code",
        "entry_file": ".windsurf/rules/00-project-core.md",
        "rules_dir": ".windsurf/rules",
        "cline_dir": ".clinerules",
        "description": ".windsurf/rules/<slug>.md + .clinerules/<slug>.md",
    },
}

DEFAULT_AI_TARGETS: Final[tuple[str, ...]] = tuple(AI_TARGET_ADAPTERS.keys())

_SKILL_CATEGORIES: Final[frozenset[str]] = frozenset({"AGENT_SKILL", "PROMPT_TEMPLATE"})
_TIER_SORT_ORDER: Final[dict[str, int]] = {
    "UNIVERSAL": 0,
    "STACK_PACK": 1,
    "PROJECT_LOCAL": 2,
}
_SLUG_INVALID_RE: Final[re.Pattern[str]] = re.compile(r"[^a-z0-9]+")
_CODE_SAFE_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9_.-]+")

# Token thiết kế chuẩn Fluent Compact (light/dark) cho dự án khởi tạo mới
_STARTER_DESIGN_TOKENS: Final[dict[str, Any]] = {
    "version": 1,
    "meta": {
        "style": "Fluent Compact + Master-Detail",
        "note": "Tối ưu desktop 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.",
    },
    "font": {
        "ui": "\"Segoe UI\", Roboto, Arial, sans-serif",
        "mono": "Consolas, \"Cascadia Mono\", ui-monospace, monospace",
    },
    "color": {
        "bg": {"light": "#F5F5F5", "dark": "#1F1F1F"},
        "surface": {"light": "#FFFFFF", "dark": "#292929"},
        "surface-2": {"light": "#FAFAFA", "dark": "#2E2E2E"},
        "line": {"light": "#E0E0E0", "dark": "#3D3D3D"},
        "ink": {"light": "#242424", "dark": "#F0F0F0"},
        "ink-soft": {"light": "#616161", "dark": "#ADADAD"},
        "primary": {"light": "#0F6CBD", "dark": "#479EF5"},
        "primary-soft": {"light": "#EBF3FC", "dark": "#0F2C48"},
        "ok": {"light": "#107C10", "dark": "#54B054"},
        "warn": {"light": "#BC4B09", "dark": "#F7A46B"},
        "crit": {"light": "#C50F1F", "dark": "#F1707B"},
    },
    "space": {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24},
    "radius": {"control": 4, "card": 6, "pill": 999},
}


def list_ai_targets() -> list[dict[str, Any]]:
    """Trả về danh sách bản sao toàn bộ AI Target Adapters hỗ trợ."""
    return [copy.deepcopy(adapter) for adapter in AI_TARGET_ADAPTERS.values()]


def _slugify(value: str, fallback: str = "item") -> str:
    """Chuyển mã/tiêu đề thành slug tên tệp an toàn (chỉ `[a-z0-9-]`, chống path traversal)."""
    cleaned = _SLUG_INVALID_RE.sub("-", (value or "").strip().lower()).strip("-")
    if not cleaned:
        return fallback
    return cleaned[:64].rstrip("-") or fallback


def _safe_filename_code(code: str, fallback: str = "BLUEPRINT") -> str:
    """Chuẩn hóa mã thành tên file an toàn (không chứa `/`, `\\`, `..`)."""
    cleaned = _CODE_SAFE_RE.sub("_", (code or "").strip()).strip("._")
    if not cleaned or ".." in cleaned:
        return fallback
    return cleaned[:80]


def _yaml_quote(value: str) -> str:
    """Escape chuỗi an toàn cho giá trị YAML scalar trong dấu ngoặc kép."""
    single_line = " ".join((value or "").replace("\r", " ").replace("\n", " ").split())
    escaped = single_line.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _extract_globs(item: Mapping[str, Any]) -> str:
    """Lấy glob pattern áp dụng từ `item['meta']` (nếu có)."""
    meta = item.get("meta")
    if not isinstance(meta, Mapping):
        return ""
    raw_globs = meta.get("glob_pattern") or meta.get("globs") or meta.get("paths")
    if isinstance(raw_globs, str):
        return raw_globs.strip()
    if isinstance(raw_globs, Sequence) and not isinstance(raw_globs, (str, bytes)):
        parts = [str(g).strip() for g in raw_globs if str(g).strip()]
        return ", ".join(parts)
    return ""


def _is_item_active(item: Mapping[str, Any]) -> bool:
    """Kiểm tra mục tri thức có đang kích hoạt không."""
    is_active = item.get("is_active", "Y")
    if isinstance(is_active, bool):
        return is_active
    return str(is_active).strip().upper() not in {"N", "FALSE", "0"}


def _safe_json_for_html(payload: Any) -> str:
    """Serialize JSON an toàn để nhúng vào thẻ `<script type="application/json">`.

    Escape toàn bộ `<`, `>`, `&`, `\\u2028`, `\\u2029` thành chuỗi Unicode escape hợp lệ của JSON
    để tuyệt đối ngăn chặn bứt phá thẻ `</script>` hoặc chèn HTML/XSS.
    """
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _normalize_zip_path(path: str) -> str:
    """Chuẩn hóa đường dẫn POSIX và chặn path traversal trong gói `.zip`."""
    normalized = path.replace("\\", "/").lstrip("/")
    parts = [p for p in normalized.split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        raise ValueError(f"Đường dẫn xuất không hợp lệ: {path!r}")
    return "/".join(parts)


def _resolve_ai_targets(raw_targets: Any) -> list[str]:
    """Lọc và giữ thứ tự danh sách AI targets hợp lệ."""
    if raw_targets is None:
        return list(DEFAULT_AI_TARGETS)
    resolved: list[str] = []
    seen: set[str] = set()
    if isinstance(raw_targets, Sequence) and not isinstance(raw_targets, (str, bytes)):
        for entry in raw_targets:
            key = str(entry).strip().lower()
            if key in AI_TARGET_ADAPTERS and key not in seen:
                seen.add(key)
                resolved.append(key)
    return resolved


def filter_items_for_export(
    items: Sequence[Mapping[str, Any]],
    options: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Lọc nghiêm ngặt danh sách mục tri thức trước khi xuất gói Starter Kit.

    Quy tắc chống rò rỉ dữ liệu nội bộ:
    - `UNIVERSAL`: chỉ xuất khi `"UNIVERSAL"` nằm trong `include_tiers`.
    - `STACK_PACK`: chỉ xuất khi `"STACK_PACK"` nằm trong `include_tiers` VÀ
      `stack_pack_code` thuộc `stack_packs` đã chọn (hoặc khớp `target_stack` nếu không truyền `stack_packs`).
    - `PROJECT_LOCAL`: mặc định KHÔNG xuất. Chỉ xuất khi:
      1) Là `SCREEN_BLUEPRINT` và `include_screen_blueprints=True` (nếu có `selected_screen_codes`
         thì bắt buộc khớp mã trong danh sách đó); HOẶC
      2) Người dùng tường minh đưa `"PROJECT_LOCAL"` vào `include_tiers` (và không bị loại bởi
         `selected_project_codes` hoặc `include_screen_blueprints=False`).
    """
    opts: Mapping[str, Any] = options if options is not None else {}

    raw_tiers = opts.get("include_tiers")
    if raw_tiers is None:
        include_tiers: set[str] = set(DEFAULT_INCLUDE_TIERS)
    else:
        include_tiers = {str(t).strip().upper() for t in raw_tiers if str(t).strip()}

    raw_stack_packs = opts.get("stack_packs")
    selected_packs: set[str] = {
        str(p).strip().lower() for p in (raw_stack_packs or []) if str(p).strip()
    }
    if not selected_packs and opts.get("target_stack"):
        target_stack_norm = str(opts["target_stack"]).strip().lower()
        if target_stack_norm:
            selected_packs = {target_stack_norm}

    include_blueprints_raw = opts.get("include_screen_blueprints")
    include_blueprints = bool(include_blueprints_raw)

    has_selected_screens = (
        "selected_screen_codes" in opts and opts.get("selected_screen_codes") is not None
    )
    selected_screen_codes: set[str] = set()
    if has_selected_screens:
        selected_screen_codes = {
            str(c).strip().upper()
            for c in (opts.get("selected_screen_codes") or [])
            if str(c).strip()
        }

    has_selected_projects = (
        "selected_project_codes" in opts and opts.get("selected_project_codes") is not None
    )
    selected_project_codes: set[str] = set()
    if has_selected_projects:
        selected_project_codes = {
            str(p).strip().upper()
            for p in (opts.get("selected_project_codes") or [])
            if str(p).strip()
        }

    filtered: list[dict[str, Any]] = []
    for raw_item in items:
        if not _is_item_active(raw_item):
            continue

        tier = str(raw_item.get("scope_tier") or "PROJECT_LOCAL").strip().upper()
        category = str(raw_item.get("category") or "").strip().upper()
        code_upper = str(raw_item.get("code") or "").strip().upper()
        project_upper = str(raw_item.get("project_code") or "").strip().upper()
        pack_lower = str(raw_item.get("stack_pack_code") or "").strip().lower()

        include = False
        if tier == "UNIVERSAL":
            include = "UNIVERSAL" in include_tiers
        elif tier == "STACK_PACK":
            if "STACK_PACK" in include_tiers:
                if selected_packs or (raw_stack_packs is not None and not opts.get("target_stack")):
                    include = bool(pack_lower) and pack_lower in selected_packs
                else:
                    include = True
        elif tier == "PROJECT_LOCAL":
            if category == "SCREEN_BLUEPRINT":
                if include_blueprints:
                    include = (
                        code_upper in selected_screen_codes
                        if has_selected_screens
                        else True
                    )
                elif "PROJECT_LOCAL" in include_tiers and include_blueprints_raw is not False:
                    include = (
                        code_upper in selected_screen_codes
                        if has_selected_screens
                        else True
                    )
            else:
                if "PROJECT_LOCAL" in include_tiers:
                    include = (
                        project_upper in selected_project_codes
                        if has_selected_projects
                        else True
                    )

        if include:
            filtered.append(copy.deepcopy(dict(raw_item)))

    filtered.sort(
        key=lambda it: (
            _TIER_SORT_ORDER.get(str(it.get("scope_tier") or "").upper(), 9),
            str(it.get("category") or "").upper(),
            str(it.get("project_code") or "").upper(),
            str(it.get("code") or "").upper(),
        )
    )
    return filtered


def _render_item_body_markdown(
    item: Mapping[str, Any],
    *,
    project_name: str,
    target_stack: str = DEFAULT_STACK_CODE,
) -> str:
    """Biên dịch phần thân Markdown đầy đủ (nội dung + cảnh báo lỗi) cho một mục tri thức."""
    variables = {"project_name": project_name, "target_stack": target_stack}
    title = render_template_vars(str(item.get("title") or item.get("code") or ""), variables)
    code = str(item.get("code") or "").strip()
    category = str(item.get("category") or "").strip().upper()
    tier = str(item.get("scope_tier") or "").strip().upper()
    summary = render_template_vars(str(item.get("summary") or "").strip(), variables)
    content_md = render_template_vars(str(item.get("content_md") or "").strip(), variables)
    prompt_core = render_template_vars(str(item.get("prompt_core_md") or "").strip(), variables)

    lines: list[str] = [
        f"# {title}",
        "",
        f"> Mã: `{code}` · Danh mục: `{category}` · Tầng: `{tier}` · Dự án đích: `{project_name}`",
    ]
    if summary:
        lines.extend(["", summary])
    if content_md:
        lines.extend(["", content_md])
    if prompt_core and prompt_core not in content_md:
        lines.extend(["", "## Khuôn đặc tả triển khai", "", prompt_core])

    biz = item.get("business_pitfalls")
    if isinstance(biz, Sequence) and not isinstance(biz, (str, bytes)) and len(biz) > 0:
        lines.extend(["", BUSINESS_PITFALLS_HEADING, ""])
        for idx, entry in enumerate(biz, start=1):
            lines.append(_format_pitfall_line(idx, entry, variables))

    tech = item.get("tech_pitfalls")
    if isinstance(tech, Sequence) and not isinstance(tech, (str, bytes)) and len(tech) > 0:
        lines.extend(["", TECH_PITFALLS_HEADING, ""])
        for idx, entry in enumerate(tech, start=1):
            lines.append(_format_pitfall_line(idx, entry, variables))

    return "\n".join(lines).strip() + "\n"


def _format_pitfall_line(idx: int, entry: Any, variables: Mapping[str, Any]) -> str:
    """Định dạng 1 dòng cảnh báo lỗi ngắn gọn cho file rule AI."""
    if isinstance(entry, Mapping):
        sev = str(entry.get("severity") or "HIGH").strip().upper()
        title = render_template_vars(
            str(entry.get("title") or entry.get("name") or entry.get("code") or "").strip(),
            variables,
        )
        detail = render_template_vars(
            str(entry.get("detail") or entry.get("description") or "").strip(),
            variables,
        )
        guard = render_template_vars(
            str(entry.get("guard") or entry.get("prevention") or "").strip(),
            variables,
        )
        parts: list[str] = []
        if title:
            parts.append(f"**[{sev}] {title}**")
        else:
            parts.append(f"**[{sev}]**")
        if detail:
            parts.append(detail)
        if guard:
            parts.append(f"Phòng tránh: {guard}")
        return f"{idx}. " + " — ".join(parts)
    return f"{idx}. **[HIGH]** {render_template_vars(str(entry).strip(), variables)}"


def preview_item_for_ai_target(
    item: Mapping[str, Any],
    ai_target: str,
    *,
    project_name: str = "NewProject",
    target_stack: str = DEFAULT_STACK_CODE,
) -> dict[str, str]:
    """Biên dịch một mục tri thức sang định dạng gốc của 1 hệ sinh thái AI cụ thể.

    Dùng cho Tab 3 của `/ai-playbook` (xem trước trực tiếp theo từng chuẩn AI)
    và dùng chung bên trong `compile_starter_kit_files`.
    """
    target_key = (ai_target or "").strip().lower()
    if target_key not in AI_TARGET_ADAPTERS:
        valid = ", ".join(DEFAULT_AI_TARGETS)
        raise ValueError(f"AI target không hợp lệ: {ai_target!r}. Hỗ trợ: {valid}")

    code = str(item.get("code") or "kb-item")
    slug = _slugify(code)
    category = str(item.get("category") or "AGENT_RULE").strip().upper()
    title = str(item.get("title") or code).strip()
    summary = str(item.get("summary") or title).strip()
    globs = _extract_globs(item)
    always_apply = not bool(globs)
    body = _render_item_body_markdown(
        item, project_name=project_name, target_stack=target_stack
    )

    if target_key == "antigravity":
        if category in _SKILL_CATEGORIES:
            file_path = f".agents/skills/{slug}/SKILL.md"
            frontmatter = "\n".join(
                [
                    "---",
                    f"name: {slug}",
                    f"description: {_yaml_quote(summary)}",
                    "---",
                    "",
                ]
            )
            return {"ai_target": target_key, "file_path": file_path, "content": frontmatter + body}
        file_path = f".agents/rules/{slug}.md"
        frontmatter_lines = ["---", f"description: {_yaml_quote(summary)}"]
        if globs:
            frontmatter_lines.append(f"globs: {_yaml_quote(globs)}")
        frontmatter_lines.extend(["---", ""])
        return {
            "ai_target": target_key,
            "file_path": file_path,
            "content": "\n".join(frontmatter_lines) + body,
        }

    if target_key == "claude":
        if category in _SKILL_CATEGORIES:
            file_path = f".claude/commands/{slug}.md"
            frontmatter = "\n".join(
                [
                    "---",
                    f"description: {_yaml_quote(summary)}",
                    "---",
                    "",
                ]
            )
            return {"ai_target": target_key, "file_path": file_path, "content": frontmatter + body}
        file_path = f".claude/rules/{slug}.md"
        if globs:
            frontmatter = "\n".join(
                [
                    "---",
                    f"paths: {_yaml_quote(globs)}",
                    "---",
                    "",
                ]
            )
            return {"ai_target": target_key, "file_path": file_path, "content": frontmatter + body}
        return {"ai_target": target_key, "file_path": file_path, "content": body}

    if target_key == "cursor":
        file_path = f".cursor/rules/{slug}.mdc"
        frontmatter = "\n".join(
            [
                "---",
                f"description: {_yaml_quote(summary)}",
                f"globs: {_yaml_quote(globs)}",
                f"alwaysApply: {'true' if always_apply else 'false'}",
                "---",
                "",
            ]
        )
        return {"ai_target": target_key, "file_path": file_path, "content": frontmatter + body}

    if target_key == "copilot":
        if category in _SKILL_CATEGORIES:
            file_path = f".github/prompts/{slug}.prompt.md"
            frontmatter = "\n".join(
                [
                    "---",
                    'mode: "agent"',
                    f"description: {_yaml_quote(summary)}",
                    "---",
                    "",
                ]
            )
            return {"ai_target": target_key, "file_path": file_path, "content": frontmatter + body}
        file_path = f".github/instructions/{slug}.instructions.md"
        apply_to = globs or "**/*"
        frontmatter = "\n".join(
            [
                "---",
                f"applyTo: {_yaml_quote(apply_to)}",
                "---",
                "",
            ]
        )
        return {"ai_target": target_key, "file_path": file_path, "content": frontmatter + body}

    # windsurf (đồng thời tương thích .clinerules)
    file_path = f".windsurf/rules/{slug}.md"
    trigger = "glob" if globs else "always_on"
    frontmatter_lines = [
        "---",
        f"trigger: {trigger}",
        f"description: {_yaml_quote(summary)}",
    ]
    if globs:
        frontmatter_lines.append(f"globs: {_yaml_quote(globs)}")
    frontmatter_lines.extend(["---", ""])
    return {
        "ai_target": target_key,
        "file_path": file_path,
        "content": "\n".join(frontmatter_lines) + body,
    }


def _build_root_guide_markdown(
    *,
    heading: str,
    project_name: str,
    target_stack: str,
    items: Sequence[Mapping[str, Any]],
    rules_location: str,
    skills_location: str,
) -> str:
    """Sinh nội dung tệp chỉ dẫn gốc (`AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`)."""
    profile = get_stack_profile(target_stack)
    vars_map = {"project_name": project_name, "custom_stack": target_stack}
    stack_name = render_template_vars(str(profile["name"]), vars_map)
    frontend = render_template_vars(str(profile["frontend"]), vars_map)
    backend = render_template_vars(str(profile["backend"]), vars_map)
    db_default = render_template_vars(str(profile["database_default"]), vars_map)
    testing = render_template_vars(str(profile["testing"]), vars_map)

    lines: list[str] = [
        f"# {heading}",
        "",
        f"Tài liệu vận hành AI Engineering cho dự án **{project_name}**, xuất tự động từ AI Engineering Playbook.",
        "",
        "## 1. Tech Stack mục tiêu",
        "",
        f"- **Hồ sơ công nghệ**: {stack_name} (`{profile['code']}`)",
        f"- **Frontend**: {frontend}",
        f"- **Backend**: {backend}",
        f"- **CSDL**: {db_default}",
        f"- **Kiểm thử & Kiểm tra tĩnh**: {testing}",
        "",
        "## 2. Nguyên tắc kiến trúc & Phản biện kỹ thuật (Challenge-before-Edit)",
        "",
    ]
    for rule in profile.get("architecture_rules", []):
        lines.append(f"- {render_template_vars(str(rule), vars_map)}")
    lines.extend(
        [
            "",
            "### 5 nhóm tín hiệu đỏ (Red Flags) cần phản biện trước khi sửa",
            "",
            "1. **Biên dữ liệu & mở rộng**: cấu trúc chỉ đẹp với dữ liệu nhỏ nhưng vỡ khi dữ liệu lớn, cây sâu hoặc chuỗi dài.",
            "2. **Toàn vẹn nghiệp vụ & tương thích ngược**: mất Audit Log, phá luồng cũ hoặc hardcode cho 1 trường hợp riêng.",
            "3. **Bảo mật & phân quyền**: nới lỏng RBAC/Maker-Checker hoặc chỉ chặn ở UI mà thiếu chặn server-side.",
            "4. **UX & mật độ màn hình (1440x900 / 1366x768)**: tràn ngang, cuộn toàn trang hoặc thiếu 4 trạng thái dữ liệu.",
            "5. **Kiến trúc & hiệu năng**: vòng lặp sự kiện, truy vấn N+1, phình DOM hoặc phá tách lớp.",
            "",
            "## 3. Cấu trúc quy tắc & kỹ năng trong dự án",
            "",
            f"- Quy tắc chuyên sâu: `{rules_location}`",
            f"- Quy trình / kỹ năng tái sử dụng: `{skills_location}`",
            "- Khung tài liệu thiết kế & quản lý task: `docs/PRD.md`, `docs/specs/`, `docs/tasks/`, `docs/ai-memory/`",
            "- Tra cứu offline toàn bộ tri thức & sinh Prompt Đa-Stack: mở `kb-explorer.html` trực tiếp trên trình duyệt.",
            "",
            "## 4. Danh mục tri thức đã đóng gói",
            "",
            "| Mã | Tiêu đề | Danh mục | Tầng |",
            "|---|---|---|---|",
        ]
    )
    for item in items:
        code = str(item.get("code") or "").replace("|", "\\|")
        title = str(item.get("title") or "").replace("|", "\\|")
        cat = str(item.get("category") or "").replace("|", "\\|")
        tier = str(item.get("scope_tier") or "").replace("|", "\\|")
        lines.append(f"| `{code}` | {title} | `{cat}` | `{tier}` |")

    lines.extend(
        [
            "",
            "## 5. Cổng nghiệm thu bắt buộc trước khi hoàn tất task",
            "",
            "- Viết test hành vi trước (red -> green) cho nghiệp vụ thuần và phân quyền RBAC server-side.",
            "- Chạy sạch typecheck, lint, unit/integration test và E2E full-action (`requestAnimationFrame < 1500 ms`).",
            "- Rà soát diff kỹ lưỡng theo chuẩn bảo mật (không lộ secret, không XSS, không SQLi).",
        ]
    )
    return "\n".join(lines).strip() + "\n"


def _build_core_rule_item(project_name: str, target_stack: str) -> dict[str, Any]:
    """Tạo mục quy tắc lõi mặc định bảo đảm mọi hệ sinh thái AI đều có tệp nền tảng."""
    profile = get_stack_profile(target_stack)
    vars_map = {"project_name": project_name, "custom_stack": target_stack}
    stack_name = render_template_vars(str(profile["name"]), vars_map)
    arch_bullets = "\n".join(
        f"- {render_template_vars(str(r), vars_map)}"
        for r in profile.get("architecture_rules", [])
    )
    ui_bullets = "\n".join(
        f"- {render_template_vars(str(r), vars_map)}"
        for r in profile.get("ui_guidelines", [])
    )
    return {
        "code": "00-project-core",
        "project_code": "GLOBAL",
        "title": f"Quy tắc lõi dự án {project_name} ({stack_name})",
        "category": "AGENT_RULE",
        "scope_tier": "UNIVERSAL",
        "summary": f"Nguyên tắc kiến trúc phân tầng, bảo mật RBAC server-side và chuẩn UI cho {project_name}",
        "content_md": (
            f"## Kiến trúc & Bảo mật ({stack_name})\n\n{arch_bullets}\n\n"
            f"## Giao diện & Trải nghiệm\n\n{ui_bullets}"
        ),
        "prompt_core_md": "",
        "business_pitfalls": [],
        "tech_pitfalls": [],
        "meta": {"globs": ""},
    }


def _build_baseline_workflow_skill(project_name: str) -> dict[str, Any]:
    """Tạo kỹ năng quy trình triển khai task chuẩn nếu danh sách lọc chưa có mục `AGENT_SKILL`."""
    return {
        "code": "implement-task",
        "project_code": "GLOBAL",
        "title": f"Quy trình triển khai task từng bước cho {project_name}",
        "category": "AGENT_SKILL",
        "scope_tier": "UNIVERSAL",
        "summary": "Lập kế hoạch, tra cứu bài học, viết test trước (TDD), kiểm tra chất lượng và cập nhật tiến độ",
        "content_md": "\n".join(
            [
                "1. Đọc kỹ `docs/tasks/README.md`, `task.md` và `docs/ai-memory/README.md` trước khi sửa mã.",
                "2. Lập kế hoạch triển khai rõ ràng, chỉ rõ các thành phần tái sử dụng và chống N+1/lỗ hổng RBAC.",
                "3. Viết test hành vi trước (red) rồi triển khai code cho xanh (green).",
                "4. Chạy đầy đủ typecheck, lint, unit test và E2E trước khi đề xuất đóng task.",
            ]
        ),
        "prompt_core_md": "",
        "business_pitfalls": [],
        "tech_pitfalls": [],
        "meta": {},
    }


def _put_unique_file(files: dict[str, str], path: str, content: str) -> str:
    """Ghi nội dung vào `files` với đường dẫn chuẩn hóa, tránh ghi đè âm thầm khi trùng slug."""
    norm_path = _normalize_zip_path(path)
    if norm_path not in files:
        files[norm_path] = content
        return norm_path

    if norm_path.endswith("/SKILL.md"):
        parent_dir = norm_path[: -len("/SKILL.md")]
        idx = 2
        while f"{parent_dir}-{idx}/SKILL.md" in files:
            idx += 1
        unique_path = f"{parent_dir}-{idx}/SKILL.md"
        files[unique_path] = content
        return unique_path

    # Tách phần mở rộng cuối (hỗ trợ .instructions.md, .prompt.md, .mdc, .md)
    for multi_suffix in (".instructions.md", ".prompt.md"):
        if norm_path.endswith(multi_suffix):
            stem = norm_path[: -len(multi_suffix)]
            suffix = multi_suffix
            break
    else:
        if "." in norm_path.rsplit("/", 1)[-1]:
            stem, ext = norm_path.rsplit(".", 1)
            suffix = f".{ext}"
        else:
            stem, suffix = norm_path, ""

    idx = 2
    while f"{stem}-{idx}{suffix}" in files:
        idx += 1
    unique_path = f"{stem}-{idx}{suffix}"
    files[unique_path] = content
    return unique_path


def _build_scaffold_files(
    *,
    project_name: str,
    target_stack: str,
) -> dict[str, str]:
    """Sinh bộ khung tài liệu chuẩn cho dự án mới."""
    profile = get_stack_profile(target_stack)
    vars_map = {"project_name": project_name, "custom_stack": target_stack}
    stack_name = render_template_vars(str(profile["name"]), vars_map)

    prd_md = "\n".join(
        [
            f"# PRD — {project_name}",
            "",
            "## 1. Mục tiêu sản phẩm",
            f"Mô tả phạm vi nghiệp vụ, đối tượng người dùng và giá trị cốt lõi của **{project_name}**.",
            "",
            "## 2. Vai trò & Phân quyền (RBAC)",
            "| Vai trò | Phạm vi truy cập | Ghi chú |",
            "|---|---|---|",
            "| `ADMIN` | Toàn quyền cấu hình, phân quyền, quản trị dữ liệu | Ghi Audit Log mọi thao tác ghi |",
            "| `OPERATOR` | Vận hành nghiệp vụ hằng ngày | Kiểm quyền server-side |",
            "| `VIEWER` | Chỉ xem báo cáo và tra cứu | Không có quyền đột biến |",
            "",
            "## 3. Danh mục màn hình",
            "Liệt kê từng màn hình theo cấu trúc: Đường dẫn, Luồng nghiệp vụ, Trạng thái dữ liệu (Đang tải / Trống / Lỗi / Có dữ liệu), Cảnh báo biên dữ liệu.",
        ]
    ) + "\n"

    adr_md = "\n".join(
        [
            f"# Spec 01 — Kiến trúc hệ thống & ADR ({project_name})",
            "",
            f"- **Tech Stack**: {stack_name} (`{profile['code']}`)",
            f"- **Frontend**: {render_template_vars(str(profile['frontend']), vars_map)}",
            f"- **Backend**: {render_template_vars(str(profile['backend']), vars_map)}",
            f"- **CSDL**: {render_template_vars(str(profile['database_default']), vars_map)}",
            f"- **Validation**: {render_template_vars(str(profile['validation']), vars_map)}",
            "",
            "## Quyết định kiến trúc cốt lõi (ADR)",
            "",
            "1. **Phân tầng một chiều**: UI/Routes -> Application Services -> Pure Engine -> Repository/DB.",
            "2. **Hợp đồng kết quả thống nhất**: tầng Service trả về kết quả có cấu trúc (`ok`, `data` | `code`, `message`), không để exception nội bộ lọt ra giao diện.",
            "3. **Audit & Concurrency**: mọi thay đổi dữ liệu trọng yếu ghi Audit Log cùng transaction và dùng `row_version` chống ghi đè.",
        ]
    ) + "\n"

    tasks_readme_md = "\n".join(
        [
            f"# Bảng theo dõi Task — {project_name}",
            "",
            "| # | Task | Trạng thái | Phụ thuộc | Nhánh git |",
            "|---|---|---|---|---|",
            "| 00 | `00-repo-setup` | ⬜ | — | `feat/00-repo-setup` |",
        ]
    ) + "\n"

    task_template_md = "\n".join(
        [
            "# NN-slug — Tiêu đề task",
            "",
            "- Ngày tạo: YYYY-MM-DD",
            "- Phụ thuộc: —",
            "- Nhánh git: `feat/NN-slug`",
            "",
            "## Mục tiêu",
            "Mô tả ngắn gọn mục tiêu nghiệp vụ và kết quả đo được.",
            "",
            "## Phạm vi",
            "1. Phần DB / Migration & Schema.",
            "2. Phần Pure Engine & Service.",
            "3. Phần Giao diện & Kiểm thử E2E.",
            "",
            "## Các bước",
            "### Bước 1 — ...",
            "- Làm: ...",
            "- Test viết trước: ...",
            "- Kiểm tra: ...",
            "",
            "## Chấp nhận khi",
            "- [ ] Toàn bộ test đơn vị, tích hợp và E2E xanh.",
            "- [ ] Đã kiểm tra RBAC server-side và Audit Log.",
            "- [ ] Không lộ bí mật, không lỗ hổng XSS/SQLi.",
        ]
    ) + "\n"

    ai_memory_readme_md = "\n".join(
        [
            f"# Project Learning Memory — {project_name}",
            "",
            "Kho lưu trữ bài học kỹ thuật đã xác minh bằng bằng chứng thực tế trong repository.",
            "",
            "## Quy trình tra cứu trước khi làm task",
            "1. Đọc bảng bài học đang hoạt động bên dưới.",
            "2. Chỉ mở các bài học khớp vùng mã dự kiến sửa.",
            "3. Ghi rõ mã bài học áp dụng và kiểm tra phòng ngừa vào `plan.md`.",
            "",
            "## Active lessons",
            "| ID | Khu vực | Phạm vi | Tóm tắt | Mức độ |",
            "|---|---|---|---|---|",
            "| `SEC-001` | Security | Services / UI | Khóa sửa/xóa cấu hình đang bật ở cả Service lẫn UI | High |",
        ]
    ) + "\n"

    tokens_json = json.dumps(_STARTER_DESIGN_TOKENS, ensure_ascii=False, indent=2) + "\n"

    return {
        "docs/PRD.md": prd_md,
        "docs/specs/01_architecture_adr.md": adr_md,
        "designs/tokens.json": tokens_json,
        "docs/tasks/README.md": tasks_readme_md,
        "docs/tasks/_template/task.md": task_template_md,
        "docs/ai-memory/README.md": ai_memory_readme_md,
    }


def _build_starter_kit_readme(
    *,
    project_name: str,
    target_stack: str,
    ai_targets: Sequence[str],
    item_count: int,
    blueprint_count: int,
    include_explorer_html: bool,
) -> str:
    """Sinh hướng dẫn khởi động nhanh tiếng Việt `README_STARTER_KIT.md`."""
    profile = get_stack_profile(target_stack)
    vars_map = {"project_name": project_name, "custom_stack": target_stack}
    stack_name = render_template_vars(str(profile["name"]), vars_map)

    target_lines: list[str] = []
    for key in ai_targets:
        adapter = AI_TARGET_ADAPTERS[key]
        target_lines.append(f"- **{adapter['name']}**: `{adapter['description']}`")

    lines: list[str] = [
        f"# AI Engineering Starter Kit — {project_name}",
        "",
        f"Gói khởi tạo đa-AI cho dự án **{project_name}** (Tech Stack: **{stack_name}**), "
        f"đóng gói **{item_count}** mục tri thức chuẩn hóa (trong đó có **{blueprint_count}** Hồ sơ Màn hình tham chiếu).",
        "",
        "## 1. Hướng dẫn sử dụng nhanh",
        "",
        "1. Giải nén toàn bộ tệp vào thư mục gốc repository của dự án mới.",
        "2. Mở dự án bằng AI coding agent ưa thích (các cấu hình dưới đây đã được biên dịch sẵn):",
        *target_lines,
        "3. Cập nhật `docs/PRD.md` và `docs/specs/01_architecture_adr.md` theo nghiệp vụ cụ thể của dự án.",
    ]
    if include_explorer_html:
        lines.append(
            "4. Mở tệp **`kb-explorer.html`** trực tiếp bằng trình duyệt Chrome/Edge "
            "(hoạt động 100% offline qua `file://`, không cần chạy server) để tìm kiếm mục tri thức, "
            "đổi Tech Stack động và sao chép Prompt chỉ với 1 lần bấm."
        )
    lines.extend(
        [
            "",
            "## 2. Trao đổi & Hợp nhất tri thức liên dự án (`kb-bundle.json`)",
            "",
            "- Tệp `kb-bundle.json` (chuẩn schema `1.0`) lưu toàn bộ dự án và mục tri thức đi kèm gói.",
            "- Khi dự án mới tích lũy thêm bài học hoặc Hồ sơ Màn hình mới, hãy cập nhật `kb-bundle.json` "
            "và dùng tính năng **Nhập gói dự án** tại trang `/ai-playbook` của ReconHub để hợp nhất theo khóa `(PROJECT_CODE, CODE)`.",
        ]
    )
    return "\n".join(lines).strip() + "\n"


_EXPLORER_SENTINEL_RE: Final[re.Pattern[str]] = re.compile(
    r"__SAFE_PROJECT_TITLE__|__SAFE_JSON_BLOB__"
)

_KB_EXPLORER_HTML_TEMPLATE: Final[str] = r"""<!DOCTYPE html>
<html lang="vi" data-theme="light">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>AI Engineering Playbook Explorer — __SAFE_PROJECT_TITLE__</title>
<style>
:root {
  --bg: #F5F5F5;
  --surface: #FFFFFF;
  --surface-2: #FAFAFA;
  --line: #E0E0E0;
  --ink: #242424;
  --ink-soft: #616161;
  --primary: #0F6CBD;
  --primary-hover: #115EA3;
  --primary-soft: #EBF3FC;
  --on-primary: #FFFFFF;
  --ok: #107C10;
  --ok-soft: #F1FAF1;
  --warn: #BC4B09;
  --warn-soft: #FFF9F5;
  --crit: #C50F1F;
  --crit-soft: #FDF3F4;
  --code-bg: #1E1E1E;
  --code-ink: #D4D4D4;
  --font-ui: "Segoe UI", Roboto, Arial, sans-serif;
  --font-mono: Consolas, "Cascadia Mono", ui-monospace, monospace;
}
[data-theme="dark"] {
  --bg: #1F1F1F;
  --surface: #292929;
  --surface-2: #2E2E2E;
  --line: #3D3D3D;
  --ink: #F0F0F0;
  --ink-soft: #ADADAD;
  --primary: #479EF5;
  --primary-hover: #62ABF5;
  --primary-soft: #0F2C48;
  --on-primary: #0A0A0A;
  --ok: #54B054;
  --ok-soft: #0D2E0D;
  --warn: #F7A46B;
  --warn-soft: #3A2210;
  --crit: #F1707B;
  --crit-soft: #3B1418;
  --code-bg: #141414;
  --code-ink: #D4D4D4;
}
* { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  height: 100%;
  background: var(--bg);
  color: var(--ink);
  font-family: var(--font-ui);
  font-size: 13px;
  line-height: 1.45;
  overflow: hidden;
}
.app-shell {
  display: grid;
  grid-template-rows: auto auto minmax(0, 1fr);
  height: 100vh;
}
.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 16px;
  background: var(--surface);
  border-bottom: 1px solid var(--line);
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
}
.brand-title {
  font-size: 15px;
  font-weight: 600;
}
.badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
  background: var(--primary-soft);
  color: var(--primary);
}
.badge-warn { background: var(--warn-soft); color: var(--warn); }
.badge-crit { background: var(--crit-soft); color: var(--crit); }
.badge-ok { background: var(--ok-soft); color: var(--ok); }
.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  background: var(--surface-2);
  border-bottom: 1px solid var(--line);
}
.input, .select {
  height: 30px;
  padding: 4px 8px;
  border: 1px solid var(--line);
  border-radius: 4px;
  background: var(--surface);
  color: var(--ink);
  font-family: var(--font-ui);
  font-size: 12px;
}
.input-search { min-width: 240px; flex: 1; max-width: 360px; }
.btn {
  height: 30px;
  padding: 0 12px;
  border: 1px solid var(--line);
  border-radius: 4px;
  background: var(--surface);
  color: var(--ink);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.btn:hover { background: var(--surface-2); }
.btn-primary {
  background: var(--primary);
  border-color: var(--primary);
  color: var(--on-primary);
}
.btn-primary:hover { background: var(--primary-hover); }
.workspace {
  display: grid;
  grid-template-columns: 360px minmax(0, 1fr);
  min-height: 0;
  overflow: hidden;
}
.master-pane {
  border-right: 1px solid var(--line);
  background: var(--surface);
  overflow-y: auto;
  min-height: 0;
}
.detail-pane {
  background: var(--bg);
  overflow-y: auto;
  min-height: 0;
  padding: 14px 16px;
}
.master-row {
  padding: 10px 12px;
  border-bottom: 1px solid var(--line);
  cursor: pointer;
}
.master-row:hover { background: var(--surface-2); }
.master-row.active {
  background: var(--primary-soft);
  border-left: 3px solid var(--primary);
}
.row-title { font-weight: 600; margin-bottom: 4px; }
.row-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 11px;
  color: var(--ink-soft);
}
.mono { font-family: var(--font-mono); font-size: 12px; }
.card {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 12px 14px;
  margin-bottom: 12px;
}
.card-title {
  font-size: 14px;
  font-weight: 600;
  margin: 0 0 8px 0;
}
.pitfall-list {
  margin: 0;
  padding-left: 18px;
}
.pitfall-list li { margin-bottom: 6px; }
.prompt-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}
.check-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
}
.code-block {
  margin: 0;
  padding: 12px;
  border-radius: 4px;
  background: var(--code-bg);
  color: var(--code-ink);
  font-family: var(--font-mono);
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 420px;
  overflow-y: auto;
}
.empty-state {
  padding: 24px;
  color: var(--ink-soft);
  text-align: center;
}
</style>
</head>
<body>
<div class="app-shell">
  <header class="topbar">
    <div class="brand">
      <span class="brand-title">AI Engineering Playbook Explorer — __SAFE_PROJECT_TITLE__</span>
      <span id="count-badge" class="badge">0 mục</span>
    </div>
    <div>
      <button id="theme-toggle" type="button" class="btn">Chuyển chế độ Tối</button>
    </div>
  </header>
  <section class="toolbar">
    <input id="search-input" type="search" class="input input-search" placeholder="Tìm theo mã, tiêu đề, nội dung hoặc cảnh báo lỗi...">
    <select id="tier-filter" class="select">
      <option value="">Tất cả tầng</option>
      <option value="UNIVERSAL">UNIVERSAL</option>
      <option value="STACK_PACK">STACK_PACK</option>
      <option value="PROJECT_LOCAL">PROJECT_LOCAL</option>
    </select>
    <select id="category-filter" class="select">
      <option value="">Tất cả danh mục</option>
    </select>
    <select id="project-filter" class="select">
      <option value="">Tất cả dự án</option>
    </select>
  </section>
  <main class="workspace">
    <aside id="master-list" class="master-pane"></aside>
    <section id="detail-pane" class="detail-pane"></section>
  </main>
</div>
<script type="application/json" id="kb-data">__SAFE_JSON_BLOB__</script>
<script>
(function () {
  "use strict";
  var dataNode = document.getElementById("kb-data");
  var KB = JSON.parse(dataNode ? dataNode.textContent : "{}");
  var ALL_ITEMS = Array.isArray(KB.items) ? KB.items : [];
  var STACK_PROFILES = Array.isArray(KB.stack_profiles) ? KB.stack_profiles : [];
  var STACK_BY_CODE = {};
  STACK_PROFILES.forEach(function (sp) { STACK_BY_CODE[sp.code] = sp; });

  var state = {
    search: "",
    tier: "",
    category: "",
    project: "",
    selectedIndex: 0,
    targetStack: KB.default_stack || "python-dash-mantine",
    projectName: KB.project_name || "NewProject",
    entityName: "",
    includeBiz: true,
    includeTech: true
  };

  var elCount = document.getElementById("count-badge");
  var elSearch = document.getElementById("search-input");
  var elTier = document.getElementById("tier-filter");
  var elCat = document.getElementById("category-filter");
  var elProj = document.getElementById("project-filter");
  var elMaster = document.getElementById("master-list");
  var elDetail = document.getElementById("detail-pane");
  var elTheme = document.getElementById("theme-toggle");

  function clearNode(node) {
    while (node.firstChild) { node.removeChild(node.firstChild); }
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  var VAR_RE = /\{\{\s*([a-zA-Z_][a-zA-Z0-9_.]*)\s*(?:\|\s*([^{}]*?))?\s*\}\}/g;
  function substituteVars(text, vars) {
    if (!text) { return ""; }
    return String(text).replace(VAR_RE, function (full, key, defVal) {
      var val = vars && Object.prototype.hasOwnProperty.call(vars, key) ? vars[key] : undefined;
      if (val !== undefined && val !== null && String(val).trim() !== "") {
        return String(val).trim();
      }
      if (defVal !== undefined && defVal !== null) {
        return String(defVal).trim();
      }
      return full;
    });
  }

  function normalizePitfalls(raw) {
    if (!Array.isArray(raw)) { return []; }
    return raw.map(function (entry) {
      if (typeof entry === "string") {
        return { severity: "HIGH", title: "", detail: entry, guard: "" };
      }
      if (entry && typeof entry === "object") {
        return {
          severity: String(entry.severity || "HIGH").toUpperCase(),
          title: String(entry.title || entry.name || entry.code || ""),
          detail: String(entry.detail || entry.description || entry.summary || ""),
          guard: String(entry.guard || entry.prevention || entry.mitigation || "")
        };
      }
      return null;
    }).filter(Boolean);
  }

  function compilePromptJs(item) {
    var profile = STACK_BY_CODE[state.targetStack] || STACK_PROFILES[0] || {
      code: state.targetStack,
      name: state.targetStack,
      frontend: "",
      backend: "",
      database_default: "",
      validation: "",
      testing: "",
      architecture_rules: [],
      ui_guidelines: []
    };
    var vars = {
      project_name: state.projectName || KB.project_name || "Dự án mới",
      entity_name: state.entityName || item.title || item.code || "Nghiệp vụ chính",
      target_stack: profile.code,
      custom_stack: state.targetStack
    };
    vars.db_dialect = substituteVars(profile.database_default || "", vars);
    var stackName = substituteVars(profile.name || profile.code, vars);
    var coreSrc = (item.prompt_core_md || item.content_md || item.summary || "").trim();
    var lines = [
      "# Đặc tả triển khai: " + substituteVars(item.title || item.code || "", vars),
      "",
      "- **Dự án**: " + vars.project_name,
      "- **Mã mục tri thức**: `" + (item.code || "") + "`",
      "- **Tech Stack đích**: " + stackName + " (`" + profile.code + "`)",
      "- **CSDL**: " + vars.db_dialect,
      "",
      "## 1. Bối cảnh & Mục tiêu nghiệp vụ",
      "",
      substituteVars(coreSrc, vars),
      "",
      "## 2. Khung Kiến trúc & Ràng buộc Công nghệ đích (" + stackName + ")",
      "",
      "- **Frontend**: " + substituteVars(profile.frontend || "", vars),
      "- **Backend**: " + substituteVars(profile.backend || "", vars),
      "- **Validation**: " + substituteVars(profile.validation || "", vars),
      "- **Kiểm thử**: " + substituteVars(profile.testing || "", vars)
    ];
    if (Array.isArray(profile.architecture_rules) && profile.architecture_rules.length > 0) {
      lines.push("", "### Quy tắc Kiến trúc & Bảo mật", "");
      profile.architecture_rules.forEach(function (r) {
        lines.push("- " + substituteVars(r, vars));
      });
    }
    var biz = normalizePitfalls(item.business_pitfalls);
    if (state.includeBiz && biz.length > 0) {
      lines.push("", "## CẢNH BÁO LỖI NGHIỆP VỤ & EDGE CASES BẮT BUỘC PHÒNG TRÁNH", "");
      biz.forEach(function (p, i) {
        var head = p.title ? ("**[" + p.severity + "] " + substituteVars(p.title, vars) + "**") : ("**[" + p.severity + "]**");
        lines.push((i + 1) + ". " + head + (p.detail ? " — " + substituteVars(p.detail, vars) : ""));
        if (p.guard) { lines.push("   - Phòng tránh: " + substituteVars(p.guard, vars)); }
      });
    }
    var tech = normalizePitfalls(item.tech_pitfalls);
    if (state.includeTech && tech.length > 0) {
      lines.push("", "## CẢNH BÁO KỸ THUẬT & UI/UX", "");
      tech.forEach(function (p, i) {
        var head = p.title ? ("**[" + p.severity + "] " + substituteVars(p.title, vars) + "**") : ("**[" + p.severity + "]**");
        lines.push((i + 1) + ". " + head + (p.detail ? " — " + substituteVars(p.detail, vars) : ""));
        if (p.guard) { lines.push("   - Phòng tránh: " + substituteVars(p.guard, vars)); }
      });
    }
    lines.push(
      "",
      "## Yêu cầu kiểm thử & Nghiệm thu",
      "",
      "1. Unit tests cho nghiệp vụ thuần và biên dữ liệu.",
      "2. Kiểm quyền RBAC server-side và ghi Audit Log trong cùng transaction.",
      "3. Đủ 4 trạng thái giao diện (Sáng/Tối) và E2E full-action (requestAnimationFrame < 1500 ms)."
    );
    return lines.join("\n");
  }

  function populateDynamicFilters() {
    var cats = {};
    var projs = {};
    ALL_ITEMS.forEach(function (it) {
      if (it.category) { cats[it.category] = true; }
      if (it.project_code) { projs[it.project_code] = true; }
    });
    Object.keys(cats).sort().forEach(function (c) {
      var opt = el("option", "", c);
      opt.value = c;
      elCat.appendChild(opt);
    });
    Object.keys(projs).sort().forEach(function (p) {
      var opt = el("option", "", p);
      opt.value = p;
      elProj.appendChild(opt);
    });
  }

  function getFilteredItems() {
    var q = state.search.trim().toLowerCase();
    return ALL_ITEMS.filter(function (it) {
      if (state.tier && String(it.scope_tier || "") !== state.tier) { return false; }
      if (state.category && String(it.category || "") !== state.category) { return false; }
      if (state.project && String(it.project_code || "") !== state.project) { return false; }
      if (!q) { return true; }
      var hay = [
        it.code, it.title, it.summary, it.content_md, it.prompt_core_md,
        JSON.stringify(it.business_pitfalls || []),
        JSON.stringify(it.tech_pitfalls || [])
      ].join(" ").toLowerCase();
      return hay.indexOf(q) !== -1;
    });
  }

  function copyText(text, btn) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () {
        btn.textContent = "Đã sao chép Prompt";
        window.setTimeout(function () { btn.textContent = "Sao chép Prompt"; }, 1800);
      }, function () {
        fallbackCopy(text, btn);
      });
    } else {
      fallbackCopy(text, btn);
    }
  }

  function fallbackCopy(text, btn) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); btn.textContent = "Đã sao chép Prompt"; }
    catch (_e) { btn.textContent = "Không thể sao chép tự động"; }
    document.body.removeChild(ta);
    window.setTimeout(function () { btn.textContent = "Sao chép Prompt"; }, 1800);
  }

  function renderDetail(item) {
    clearNode(elDetail);
    if (!item) {
      elDetail.appendChild(el("div", "empty-state", "Không có mục tri thức nào khớp bộ lọc hiện tại."));
      return;
    }

    var headCard = el("div", "card");
    headCard.appendChild(el("h2", "card-title", item.title || item.code || ""));
    var metaRow = el("div", "row-meta");
    metaRow.appendChild(el("span", "badge mono", item.code || ""));
    metaRow.appendChild(el("span", "badge", item.scope_tier || ""));
    metaRow.appendChild(el("span", "badge badge-ok", item.category || ""));
    metaRow.appendChild(el("span", "badge badge-warn", item.project_code || "GLOBAL"));
    headCard.appendChild(metaRow);
    if (item.summary) {
      var p = el("p", "", item.summary);
      p.style.margin = "8px 0 0 0";
      headCard.appendChild(p);
    }
    elDetail.appendChild(headCard);

    var biz = normalizePitfalls(item.business_pitfalls);
    if (biz.length > 0) {
      var bizCard = el("div", "card");
      bizCard.appendChild(el("h3", "card-title", "Cảnh báo Lỗi Nghiệp vụ & Biên dữ liệu (" + biz.length + ")"));
      var ulBiz = el("ol", "pitfall-list");
      biz.forEach(function (pf) {
        var li = el("li");
        var badge = el("span", "badge badge-crit", pf.severity);
        li.appendChild(badge);
        li.appendChild(document.createTextNode(" " + (pf.title ? pf.title + ": " : "") + pf.detail));
        if (pf.guard) {
          var g = el("div", "", "Phòng tránh: " + pf.guard);
          g.style.color = "var(--ink-soft)";
          li.appendChild(g);
        }
        ulBiz.appendChild(li);
      });
      bizCard.appendChild(ulBiz);
      elDetail.appendChild(bizCard);
    }

    var tech = normalizePitfalls(item.tech_pitfalls);
    if (tech.length > 0) {
      var techCard = el("div", "card");
      techCard.appendChild(el("h3", "card-title", "Cảnh báo Kỹ thuật & UI/UX (" + tech.length + ")"));
      var ulTech = el("ol", "pitfall-list");
      tech.forEach(function (pf) {
        var li = el("li");
        var badge = el("span", "badge badge-warn", pf.severity);
        li.appendChild(badge);
        li.appendChild(document.createTextNode(" " + (pf.title ? pf.title + ": " : "") + pf.detail));
        if (pf.guard) {
          var g = el("div", "", "Phòng tránh: " + pf.guard);
          g.style.color = "var(--ink-soft)";
          li.appendChild(g);
        }
        ulTech.appendChild(li);
      });
      techCard.appendChild(ulTech);
      elDetail.appendChild(techCard);
    }

    var promptCard = el("div", "card");
    promptCard.appendChild(el("h3", "card-title", "Trình sinh Prompt Đa-Stack (Offline)"));
    var ctrl = el("div", "prompt-controls");

    var stackSel = el("select", "select");
    STACK_PROFILES.forEach(function (sp) {
      var opt = el("option", "", sp.name + " (" + sp.code + ")");
      opt.value = sp.code;
      if (sp.code === state.targetStack) { opt.selected = true; }
      stackSel.appendChild(opt);
    });

    var projInp = el("input", "input");
    projInp.type = "text";
    projInp.placeholder = "Tên dự án";
    projInp.value = state.projectName;

    var entInp = el("input", "input");
    entInp.type = "text";
    entInp.placeholder = "Đối tượng nghiệp vụ";
    entInp.value = state.entityName;

    var bizLbl = el("label", "check-label");
    var bizChk = el("input");
    bizChk.type = "checkbox";
    bizChk.checked = state.includeBiz;
    bizLbl.appendChild(bizChk);
    bizLbl.appendChild(document.createTextNode("Kèm lỗi nghiệp vụ"));

    var techLbl = el("label", "check-label");
    var techChk = el("input");
    techChk.type = "checkbox";
    techChk.checked = state.includeTech;
    techLbl.appendChild(techChk);
    techLbl.appendChild(document.createTextNode("Kèm lỗi kỹ thuật"));

    var copyBtn = el("button", "btn btn-primary", "Sao chép Prompt");
    copyBtn.type = "button";

    var prePrompt = el("pre", "code-block", compilePromptJs(item));

    function updatePromptOutput() {
      prePrompt.textContent = compilePromptJs(item);
    }
    stackSel.addEventListener("change", function () { state.targetStack = stackSel.value; updatePromptOutput(); });
    projInp.addEventListener("input", function () { state.projectName = projInp.value; updatePromptOutput(); });
    entInp.addEventListener("input", function () { state.entityName = entInp.value; updatePromptOutput(); });
    bizChk.addEventListener("change", function () { state.includeBiz = bizChk.checked; updatePromptOutput(); });
    techChk.addEventListener("change", function () { state.includeTech = techChk.checked; updatePromptOutput(); });
    copyBtn.addEventListener("click", function () { copyText(prePrompt.textContent || "", copyBtn); });

    ctrl.appendChild(stackSel);
    ctrl.appendChild(projInp);
    ctrl.appendChild(entInp);
    ctrl.appendChild(bizLbl);
    ctrl.appendChild(techLbl);
    ctrl.appendChild(copyBtn);
    promptCard.appendChild(ctrl);
    promptCard.appendChild(prePrompt);
    elDetail.appendChild(promptCard);

    if (item.content_md) {
      var contentCard = el("div", "card");
      contentCard.appendChild(el("h3", "card-title", "Nội dung chi tiết (Markdown)"));
      contentCard.appendChild(el("pre", "code-block", item.content_md));
      elDetail.appendChild(contentCard);
    }
  }

  function render() {
    var filtered = getFilteredItems();
    elCount.textContent = filtered.length + " mục";
    if (state.selectedIndex >= filtered.length) { state.selectedIndex = 0; }
    clearNode(elMaster);
    if (filtered.length === 0) {
      elMaster.appendChild(el("div", "empty-state", "Không tìm thấy mục phù hợp."));
      renderDetail(null);
      return;
    }
    filtered.forEach(function (it, idx) {
      var row = el("div", "master-row" + (idx === state.selectedIndex ? " active" : ""));
      row.appendChild(el("div", "row-title", it.title || it.code || ""));
      var meta = el("div", "row-meta");
      meta.appendChild(el("span", "mono", it.code || ""));
      meta.appendChild(el("span", "", it.scope_tier || ""));
      meta.appendChild(el("span", "", it.category || ""));
      var pfCount = (Array.isArray(it.business_pitfalls) ? it.business_pitfalls.length : 0)
        + (Array.isArray(it.tech_pitfalls) ? it.tech_pitfalls.length : 0);
      if (pfCount > 0) {
        meta.appendChild(el("span", "badge badge-crit", pfCount + " cảnh báo"));
      }
      row.appendChild(meta);
      row.addEventListener("click", function () {
        state.selectedIndex = idx;
        render();
      });
      elMaster.appendChild(row);
    });
    renderDetail(filtered[state.selectedIndex]);
  }

  elSearch.addEventListener("input", function () { state.search = elSearch.value; state.selectedIndex = 0; render(); });
  elTier.addEventListener("change", function () { state.tier = elTier.value; state.selectedIndex = 0; render(); });
  elCat.addEventListener("change", function () { state.category = elCat.value; state.selectedIndex = 0; render(); });
  elProj.addEventListener("change", function () { state.project = elProj.value; state.selectedIndex = 0; render(); });
  elTheme.addEventListener("click", function () {
    var cur = document.documentElement.getAttribute("data-theme") || "light";
    var next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    elTheme.textContent = next === "dark" ? "Chuyển chế độ Sáng" : "Chuyển chế độ Tối";
  });

  populateDynamicFilters();
  render();
})();
</script>
</body>
</html>
"""


def build_kb_explorer_html(
    items: Sequence[Mapping[str, Any]],
    *,
    project_name: str,
    default_stack: str = DEFAULT_STACK_CODE,
) -> str:
    """Sinh trang HTML tĩnh 1 tệp `kb-explorer.html` chạy hoàn toàn offline.

    Đặc tính an toàn & chức năng:
    - ZERO thẻ `<script src=...>` hay `<link href=...>` bên ngoài (0 CDN).
    - Hỗ trợ chế độ Sáng/Tối, tìm kiếm tức thì, lọc theo Tầng / Danh mục / Dự án.
    - Hiển thị riêng Cảnh báo Lỗi Nghiệp vụ và Cảnh báo Lỗi Kỹ thuật.
    - Dropdown đổi Tech Stack (6 hồ sơ) biên dịch Prompt động bằng JS thuần + nút Sao chép.
    - Chống XSS tuyệt đối: escape `project_name` bằng `html.escape`, nhúng JSON an toàn
      trong `<script type="application/json" id="kb-data">` (escape `<`, `>`, `&`, `\\u2028`, `\\u2029`)
      và dựng 100% DOM bằng `document.createElement` + `.textContent`.
    """
    safe_project_title = html.escape(project_name or "NewProject", quote=True)
    resolved_default_stack = str(get_stack_profile(default_stack)["code"])

    payload = {
        "project_name": project_name or "NewProject",
        "default_stack": resolved_default_stack,
        "stack_profiles": list_stack_profiles(),
        "items": [dict(it) for it in items],
    }
    safe_json_blob = _safe_json_for_html(payload)
    replacements = {
        "__SAFE_PROJECT_TITLE__": safe_project_title,
        "__SAFE_JSON_BLOB__": safe_json_blob,
    }
    return _EXPLORER_SENTINEL_RE.sub(
        lambda m: replacements[m.group(0)], _KB_EXPLORER_HTML_TEMPLATE
    )


def _compile_starter_kit_internal(
    items: Sequence[Mapping[str, Any]],
    projects: Sequence[Mapping[str, Any]],
    options: Mapping[str, Any] | None = None,
) -> tuple[dict[str, str], list[dict[str, Any]], list[str], str, str]:
    """Biên dịch cây tệp ảo kèm metadata đã lọc (dùng chung cho files & zip)."""
    opts: Mapping[str, Any] = options if options is not None else {}
    project_name = str(opts.get("project_name") or "NewProject").strip() or "NewProject"
    target_stack = str(opts.get("target_stack") or DEFAULT_STACK_CODE).strip() or DEFAULT_STACK_CODE
    ai_targets = _resolve_ai_targets(opts.get("ai_targets"))
    include_explorer_html = bool(opts.get("include_explorer_html", True))
    include_scaffold = bool(opts.get("include_scaffold", True))
    exported_at = str(
        opts.get("exported_at") or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    filtered_items = filter_items_for_export(items, opts)
    files: dict[str, str] = {}

    core_rule_item = _build_core_rule_item(project_name, target_stack)
    has_skill_item = any(
        str(it.get("category") or "").strip().upper() in _SKILL_CATEGORIES
        for it in filtered_items
    )
    baseline_skill = _build_baseline_workflow_skill(project_name)

    # 1. Biên dịch các tệp cho từng hệ sinh thái AI đã chọn
    for target in ai_targets:
        if target == "antigravity":
            _put_unique_file(
                files,
                "AGENTS.md",
                _build_root_guide_markdown(
                    heading=f"{project_name} — Hướng dẫn cho AI Agent (AGENTS.md)",
                    project_name=project_name,
                    target_stack=target_stack,
                    items=filtered_items,
                    rules_location=".agents/rules/*.md",
                    skills_location=".agents/skills/<slug>/SKILL.md",
                ),
            )
            core_compiled = preview_item_for_ai_target(
                core_rule_item, "antigravity", project_name=project_name, target_stack=target_stack
            )
            _put_unique_file(files, core_compiled["file_path"], core_compiled["content"])
            for item in filtered_items:
                compiled = preview_item_for_ai_target(
                    item, "antigravity", project_name=project_name, target_stack=target_stack
                )
                _put_unique_file(files, compiled["file_path"], compiled["content"])
            if not has_skill_item:
                sk = preview_item_for_ai_target(
                    baseline_skill, "antigravity", project_name=project_name, target_stack=target_stack
                )
                _put_unique_file(files, sk["file_path"], sk["content"])

        elif target == "claude":
            _put_unique_file(
                files,
                "CLAUDE.md",
                _build_root_guide_markdown(
                    heading=f"{project_name} — Claude Code Guide (CLAUDE.md)",
                    project_name=project_name,
                    target_stack=target_stack,
                    items=filtered_items,
                    rules_location=".claude/rules/*.md",
                    skills_location=".claude/commands/<slug>.md",
                ),
            )
            core_compiled = preview_item_for_ai_target(
                core_rule_item, "claude", project_name=project_name, target_stack=target_stack
            )
            _put_unique_file(files, core_compiled["file_path"], core_compiled["content"])
            for item in filtered_items:
                compiled = preview_item_for_ai_target(
                    item, "claude", project_name=project_name, target_stack=target_stack
                )
                _put_unique_file(files, compiled["file_path"], compiled["content"])
            if not has_skill_item:
                cmd = preview_item_for_ai_target(
                    baseline_skill, "claude", project_name=project_name, target_stack=target_stack
                )
                _put_unique_file(files, cmd["file_path"], cmd["content"])

        elif target == "cursor":
            core_compiled = preview_item_for_ai_target(
                core_rule_item, "cursor", project_name=project_name, target_stack=target_stack
            )
            _put_unique_file(files, core_compiled["file_path"], core_compiled["content"])
            for item in filtered_items:
                compiled = preview_item_for_ai_target(
                    item, "cursor", project_name=project_name, target_stack=target_stack
                )
                _put_unique_file(files, compiled["file_path"], compiled["content"])

        elif target == "copilot":
            _put_unique_file(
                files,
                ".github/copilot-instructions.md",
                _build_root_guide_markdown(
                    heading=f"{project_name} — GitHub Copilot Instructions",
                    project_name=project_name,
                    target_stack=target_stack,
                    items=filtered_items,
                    rules_location=".github/instructions/*.instructions.md",
                    skills_location=".github/prompts/*.prompt.md",
                ),
            )
            core_compiled = preview_item_for_ai_target(
                core_rule_item, "copilot", project_name=project_name, target_stack=target_stack
            )
            _put_unique_file(files, core_compiled["file_path"], core_compiled["content"])
            for item in filtered_items:
                compiled = preview_item_for_ai_target(
                    item, "copilot", project_name=project_name, target_stack=target_stack
                )
                _put_unique_file(files, compiled["file_path"], compiled["content"])
            if not has_skill_item:
                pr = preview_item_for_ai_target(
                    baseline_skill, "copilot", project_name=project_name, target_stack=target_stack
                )
                _put_unique_file(files, pr["file_path"], pr["content"])

        elif target == "windsurf":
            core_ws = preview_item_for_ai_target(
                core_rule_item, "windsurf", project_name=project_name, target_stack=target_stack
            )
            _put_unique_file(files, core_ws["file_path"], core_ws["content"])
            _put_unique_file(
                files,
                ".clinerules/00-project-core.md",
                _render_item_body_markdown(
                    core_rule_item, project_name=project_name, target_stack=target_stack
                ),
            )
            for item in filtered_items:
                compiled_ws = preview_item_for_ai_target(
                    item, "windsurf", project_name=project_name, target_stack=target_stack
                )
                _put_unique_file(files, compiled_ws["file_path"], compiled_ws["content"])
                slug = _slugify(str(item.get("code") or "item"))
                _put_unique_file(
                    files,
                    f".clinerules/{slug}.md",
                    _render_item_body_markdown(
                        item, project_name=project_name, target_stack=target_stack
                    ),
                )

    # 2. Khung dự án mới (Scaffold)
    if include_scaffold:
        for path, content in _build_scaffold_files(
            project_name=project_name, target_stack=target_stack
        ).items():
            _put_unique_file(files, path, content)

    # 3. Hồ sơ màn hình tham chiếu (`screen-blueprints/<CODE>.md`)
    blueprint_count = 0
    for item in filtered_items:
        if str(item.get("category") or "").strip().upper() == "SCREEN_BLUEPRINT":
            blueprint_count += 1
            safe_code = _safe_filename_code(str(item.get("code") or f"SCREEN_{blueprint_count}"))
            compiled_bp = compile_prompt(
                item,
                target_stack=target_stack,
                variables={"project_name": project_name},
                include_business_pitfalls=True,
                include_tech_pitfalls=True,
            )
            _put_unique_file(files, f"screen-blueprints/{safe_code}.md", compiled_bp["prompt_md"])

    # 4. Tệp trao đổi liên dự án `kb-bundle.json` (chỉ kèm dự án liên quan)
    referenced_project_codes = {
        str(it.get("project_code") or "GLOBAL").strip().upper() for it in filtered_items
    }
    referenced_project_codes.add("GLOBAL")
    filtered_projects = [
        copy.deepcopy(dict(p))
        for p in projects
        if str(p.get("code") or "").strip().upper() in referenced_project_codes
    ]
    source_project = _safe_filename_code(
        str(opts.get("project_code") or project_name or "RECONHUB"), "RECONHUB"
    ).upper()[:60]
    bundle_payload = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "exported_at": exported_at,
        "source_project": source_project,
        "project_name": project_name,
        "target_stack": target_stack,
        "projects": filtered_projects,
        "items": filtered_items,
    }
    _put_unique_file(
        files,
        "kb-bundle.json",
        json.dumps(bundle_payload, ensure_ascii=False, indent=2) + "\n",
    )

    # 5. Trang tra cứu tĩnh `kb-explorer.html` (offline, 0 CDN, chống XSS)
    if include_explorer_html:
        _put_unique_file(
            files,
            "kb-explorer.html",
            build_kb_explorer_html(
                filtered_items,
                project_name=project_name,
                default_stack=target_stack,
            ),
        )

    # 6. Hướng dẫn khởi động nhanh
    _put_unique_file(
        files,
        "README_STARTER_KIT.md",
        _build_starter_kit_readme(
            project_name=project_name,
            target_stack=target_stack,
            ai_targets=ai_targets,
            item_count=len(filtered_items),
            blueprint_count=blueprint_count,
            include_explorer_html=include_explorer_html,
        ),
    )

    return files, filtered_items, ai_targets, project_name, target_stack


def compile_starter_kit_files(
    items: Sequence[Mapping[str, Any]],
    projects: Sequence[Mapping[str, Any]],
    options: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """Biên dịch toàn bộ cây tệp ảo (`path -> utf-8 content`) cho Gói Starter Kit Đa-AI."""
    files, _filtered, _targets, _project_name, _target_stack = _compile_starter_kit_internal(
        items, projects, options
    )
    return files


def build_starter_kit_zip_bytes(
    items: Sequence[Mapping[str, Any]],
    projects: Sequence[Mapping[str, Any]],
    options: Mapping[str, Any] | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Nén toàn bộ Gói Starter Kit Đa-AI thành bytes `.zip` xác định trong bộ nhớ."""
    files, filtered_items, ai_targets, project_name, target_stack = (
        _compile_starter_kit_internal(items, projects, options)
    )
    sorted_paths = sorted(files.keys())

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_path in sorted_paths:
            info = zipfile.ZipInfo(filename=rel_path, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, files[rel_path].encode("utf-8"))

    zip_bytes = buf.getvalue()
    manifest: dict[str, Any] = {
        "file_count": len(sorted_paths),
        "byte_size": len(zip_bytes),
        "ai_targets": ai_targets,
        "item_count": len(filtered_items),
        "files": sorted_paths,
        "project_name": project_name,
        "target_stack": target_stack,
    }
    return zip_bytes, manifest
