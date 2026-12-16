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
from pathlib import Path
from typing import Any, Final

from app.engine.kb_introspector import (
    KB_DB_URI_CRED_RE,
    KB_SECRET_ASSIGN_RE,
    KB_SECRET_TOKEN_SPECS,
    is_kb_placeholder_secret,
    redact_kb_secrets,
)
from app.engine.kb_introspector import (
    find_secret_violations as find_secret_violations,
)
from app.engine.kb_introspector import (
    iter_text_values as iter_text_values,
)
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
DEFAULT_EXPORT_MODE: Final[str] = "NEW_PROJECT"
SUPPORTED_EXPORT_MODES: Final[frozenset[str]] = frozenset({"NEW_PROJECT", "SYSTEM_BLUEPRINT"})
DEFAULT_REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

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


def _is_living_doc(item: Mapping[str, Any]) -> bool:
    """Kiểm tra mục tri thức có phải Tài liệu Sống đặc thù của hệ thống hiện hữu không."""
    meta = item.get("meta")
    return isinstance(meta, Mapping) and bool(meta.get("is_living_doc"))


def is_task_artifact(item: Mapping[str, Any]) -> bool:
    """Kiểm tra mục tri thức có phải hồ sơ Task Artifact (`docs/tasks/NN-slug/`) không."""
    archetype = str(item.get("archetype_code") or "").strip().upper()
    if archetype == "TASK_ARTIFACT":
        return True
    meta = item.get("meta")
    if isinstance(meta, Mapping):
        return str(meta.get("artifact_kind") or "").strip().upper() == "TASK_ARTIFACT"
    return False


def _resolve_export_mode(options: Mapping[str, Any]) -> str:
    """Chuẩn hóa và xác thực `export_mode` (`NEW_PROJECT` hoặc `SYSTEM_BLUEPRINT`)."""
    raw = options.get("export_mode")
    if raw is None or not str(raw).strip():
        return DEFAULT_EXPORT_MODE
    mode = str(raw).strip().upper()
    if mode not in SUPPORTED_EXPORT_MODES:
        raise ValueError(f"Chế độ đóng gói không hợp lệ: {raw!r}")
    return mode


_SECRET_TOKEN_SPECS = KB_SECRET_TOKEN_SPECS
_SECRET_ASSIGN_RE: Final[re.Pattern[str]] = KB_SECRET_ASSIGN_RE
_DB_URI_CRED_RE: Final[re.Pattern[str]] = KB_DB_URI_CRED_RE


def _is_placeholder_secret(value: str) -> bool:
    return is_kb_placeholder_secret(value)


def sanitize_blueprint_text(text: str) -> str:
    """Khử sạch khóa bí mật hoặc mật khẩu thực trước khi đóng gói tài liệu hệ thống."""
    return redact_kb_secrets(text)


def _sanitize_nested_value(obj: Any) -> Any:
    if isinstance(obj, str):
        return sanitize_blueprint_text(obj)
    if isinstance(obj, Mapping):
        return {k: _sanitize_nested_value(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_nested_value(v) for v in obj]
    if isinstance(obj, tuple):
        return [_sanitize_nested_value(v) for v in obj]
    return copy.deepcopy(obj)


def _sanitize_item_for_export(item: Mapping[str, Any]) -> dict[str, Any]:
    """Sao chép và khử sạch mọi khóa bí mật khỏi toàn bộ trường văn bản/JSON của một item trước khi export."""
    clean_item = copy.deepcopy(dict(item))
    for field_name in (
        "title",
        "summary",
        "content_md",
        "prompt_core_md",
        "source_ref",
        "business_pitfalls",
        "tech_pitfalls",
        "meta",
    ):
        if field_name in clean_item and clean_item[field_name] is not None:
            clean_item[field_name] = _sanitize_nested_value(clean_item[field_name])
    return clean_item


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
    """Lọc nghiêm ngặt danh sách mục tri thức trước khi xuất gói Starter Kit / System Blueprint.

    Quy tắc chống rò rỉ dữ liệu nội bộ:
    - Chế độ ``NEW_PROJECT`` (mặc định):
      - Loại bỏ tuyệt đối các mục Tài liệu Sống (``meta.is_living_doc == True``) đặc thù hệ thống
        cũ (trừ khi người dùng chọn đích danh mã dự án tương ứng qua ``selected_project_codes``).
      - ``UNIVERSAL``: chỉ xuất khi ``"UNIVERSAL"`` nằm trong ``include_tiers``.
      - ``STACK_PACK``: chỉ xuất khi ``"STACK_PACK"`` nằm trong ``include_tiers`` VÀ
        ``stack_pack_code`` khớp ``stack_packs`` đã chọn (hoặc ``target_stack``).
      - ``PROJECT_LOCAL``: chỉ xuất ``SCREEN_BLUEPRINT`` khi ``include_screen_blueprints=True``
        (và khớp ``selected_screen_codes`` nếu có) hoặc khi ``"PROJECT_LOCAL"`` được chọn tường minh.
    - Chế độ ``SYSTEM_BLUEPRINT``:
      - Bao gồm toàn bộ ``UNIVERSAL`` + ``STACK_PACK`` phù hợp + toàn bộ Tài liệu Sống
        (``is_living_doc``) + toàn bộ ``SCREEN_BLUEPRINT`` (trừ khi ``include_screen_blueprints=False``
        hoặc lọc theo ``selected_screen_codes``).
    """
    opts: Mapping[str, Any] = options if options is not None else {}
    export_mode = _resolve_export_mode(opts)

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
    if export_mode == "SYSTEM_BLUEPRINT":
        include_blueprints = (
            True if include_blueprints_raw is None else bool(include_blueprints_raw)
        )
    else:
        include_blueprints = bool(include_blueprints_raw)

    include_task_artifacts = (
        True if opts.get("include_task_artifacts") is None else bool(opts.get("include_task_artifacts"))
    )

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
        is_living = _is_living_doc(raw_item)

        if is_task_artifact(raw_item):
            if export_mode == "SYSTEM_BLUEPRINT" and include_task_artifacts:
                include = (
                    project_upper in selected_project_codes
                    if has_selected_projects
                    else True
                )
                if include:
                    filtered.append(copy.deepcopy(dict(raw_item)))
            continue

        if is_living:
            if export_mode == "SYSTEM_BLUEPRINT":
                include = (
                    project_upper in selected_project_codes
                    if has_selected_projects
                    else True
                )
            else:
                include = bool(
                    has_selected_projects and project_upper in selected_project_codes
                )
            if include:
                filtered.append(copy.deepcopy(dict(raw_item)))
            continue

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
    export_mode: str = DEFAULT_EXPORT_MODE,
    db_dialect: str = "",
    table_count: int = 0,
    blueprint_count: int = 0,
) -> str:
    """Sinh nội dung tệp chỉ dẫn gốc (`AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`)."""
    profile = get_stack_profile(target_stack)
    vars_map = {
        "project_name": project_name,
        "custom_stack": target_stack,
        "db_dialect": db_dialect,
    }
    stack_name = render_template_vars(str(profile["name"]), vars_map)
    frontend = render_template_vars(str(profile["frontend"]), vars_map)
    backend = render_template_vars(str(profile["backend"]), vars_map)
    db_default = db_dialect or render_template_vars(str(profile["database_default"]), vars_map)
    testing = render_template_vars(str(profile["testing"]), vars_map)

    mode_desc = (
        "Chuyển đổi Hệ thống hiện hữu sang AI & Tech Stack mới (`SYSTEM_BLUEPRINT`)"
        if export_mode == "SYSTEM_BLUEPRINT"
        else "Khởi tạo Dự án Mới từ đầu (`NEW_PROJECT`)"
    )

    lines: list[str] = [
        f"# {heading}",
        "",
        f"Tài liệu vận hành AI Engineering cho dự án **{project_name}**, xuất tự động từ AI Engineering Playbook.",
        f"- **Chế độ đóng gói**: {mode_desc}",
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
            "## 3. Cấu trúc quy tắc, tài liệu & bản đồ hệ thống",
            "",
            f"- Quy tắc chuyên sâu: `{rules_location}`",
            f"- Quy trình / kỹ năng tái sử dụng: `{skills_location}`",
        ]
    )
    if export_mode == "SYSTEM_BLUEPRINT":
        eff_bp_count = blueprint_count or sum(
            1
            for it in items
            if str(it.get("category") or "").strip().upper() == "SCREEN_BLUEPRINT"
        )
        table_suffix = f" ({table_count} bảng)" if table_count > 0 else ""
        bp_suffix = f" ({eff_bp_count} screen-blueprints)" if eff_bp_count > 0 else ""
        lines.extend(
            [
                "- Tài liệu Sống hệ thống: `docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `designs/tokens.json`, `docs/specs/00_*.md .. 11_*.md`",
                f"- Bản đồ Schema CSDL đầy đủ{table_suffix}: `system-blueprint/DATABASE_SCHEMA.md`",
                "- Bản đồ Liên kết & Tương tác Màn hình: `system-blueprint/SCREEN_INTERACTION_MAP.md`",
                f"- Hồ sơ chi tiết từng màn hình kèm Giải phẫu 5 khối{bp_suffix}: `screen-blueprints/<CODE>.md`",
                "- Hướng dẫn quy trình chuyển đổi toàn hệ thống: `README_SYSTEM_BLUEPRINT.md`",
            ]
        )
    else:
        lines.extend(
            [
                "- Prompt mồi khởi tạo 4 pha từ số 0: `00_BOOTSTRAP_NEW_PROJECT.md`",
                "- Khuôn PRD & Bộ Specs 00..07: `docs/PRD.template.md`, `docs/PRD.md`, `docs/specs/00_overview.md .. 07_test_and_e2e_strategy.md`",
                "- Design System & Tokens chuẩn Fluent Compact: `docs/DESIGN_SYSTEM.md`, `designs/tokens.json`",
                "- Khung quản lý task & bài học: `docs/tasks/`, `docs/ai-memory/`",
            ]
        )
    lines.extend(
        [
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
            "- Chạy sạch typecheck, lint, unit/integration test và E2E full-action (`requestAnimationFrame < 1500 ms`) kèm kiểm thử cuộn 2 chiều (`E2E-001`) ở `1440x900` và `1366x768`.",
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


def _load_design_tokens_json(repo_root: Path | None = None) -> str:
    """Đọc `designs/tokens.json` chuẩn từ repo (fallback về `_STARTER_DESIGN_TOKENS` nếu thiếu)."""
    root = repo_root or DEFAULT_REPO_ROOT
    tokens_path = root / "designs" / "tokens.json"
    if tokens_path.is_file():
        try:
            raw = tokens_path.read_text(encoding="utf-8")
            parsed = json.loads(raw)
            if isinstance(parsed, Mapping) and "color" in parsed:
                return json.dumps(parsed, ensure_ascii=False, indent=2) + "\n"
        except (OSError, json.JSONDecodeError):
            pass
    return json.dumps(_STARTER_DESIGN_TOKENS, ensure_ascii=False, indent=2) + "\n"


def _build_design_system_md(*, project_name: str, target_stack: str) -> str:
    """Sinh tài liệu `docs/DESIGN_SYSTEM.md` chuẩn Fluent Compact + Master–Detail."""
    profile = get_stack_profile(target_stack)
    vars_map = {"project_name": project_name, "custom_stack": target_stack}
    stack_name = render_template_vars(str(profile["name"]), vars_map)

    return "\n".join(
        [
            f"# Design System — {project_name} (Fluent Compact + Master–Detail)",
            "",
            f"- **Hồ sơ công nghệ**: {stack_name} (`{profile['code']}`)",
            "- **Nguồn sự thật token**: `designs/tokens.json` (không viết cứng mã màu hex hoặc px trong code màn hình).",
            "- **Mật độ & độ phân giải mục tiêu**: tối ưu desktop `1440x900` và `1366x768`, không cuộn toàn trang.",
            "",
            "## 1. Bảng Token Màu (Chế độ Sáng / Tối)",
            "",
            "| Token | Light | Dark | Mục đích sử dụng |",
            "|---|---|---|---|",
            "| `bg` | `#F5F5F5` | `#1F1F1F` | Nền vùng nội dung tổng thể |",
            "| `surface` | `#FFFFFF` | `#292929` | Mặt panel, bảng dữ liệu, ô nhập, modal, drawer |",
            "| `surface-2` | `#FAFAFA` | `#2E2E2E` | Header bảng, hover dòng, panel phụ |",
            "| `line` | `#E0E0E0` | `#3D3D3D` | Viền mảnh chia khối và đường kẻ bảng |",
            "| `ink` | `#242424` | `#F0F0F0` | Chữ chính (độ tương phản >= 4.5:1) |",
            "| `ink-soft` | `#616161` | `#ADADAD` | Chữ phụ, nhãn cột, ghi chú |",
            "| `primary` | `#0F6CBD` | `#479EF5` | Nút chính, tab/bước đang chọn, đường dẫn |",
            "| `primary-soft` | `#EBF3FC` | `#0F2C48` | Nền dòng đang chọn, chip thông tin |",
            "| `ok` / `ok-soft` | `#107C10` / `#F1FAF1` | `#54B054` / `#0D2E0D` | Trạng thái thành công, khớp |",
            "| `warn` / `warn-soft` | `#BC4B09` / `#FFF9F5` | `#F7A46B` / `#3A2210` | Cảnh báo, thiếu dữ liệu |",
            "| `crit` / `crit-soft` | `#C50F1F` / `#FDF3F4` | `#F1707B` / `#3B1418` | Lỗi nghiêm trọng, thao tác xóa |",
            "",
            "## 2. Typography & Spacing",
            "",
            "- **Font UI**: `Segoe UI`, `Roboto`, `Arial`, `sans-serif`; kích thước thân `13px–14px`, không dùng cỡ chữ dưới `11px`.",
            "- **Font Mono**: `Consolas`, `Cascadia Mono`, `ui-monospace`, `monospace` cho mã định danh, số chứng từ, cột DB, câu SQL và log.",
            "- **Số liệu**: dùng `tabular-nums`, căn phải cho cột tiền tệ và số lượng.",
            "- **Thang khoảng cách**: `4 / 8 / 12 / 16 / 24 px` (`xs`, `sm`, `md`, `lg`, `xl`); bo góc `4px` cho nút/input, `6px` cho card.",
            "",
            "## 3. Khóa Chiều Cao Viewport & Cuộn Nội Bộ Độc Lập",
            "",
            "- Vùng làm việc chính khóa chiều cao tường minh: `height: calc(100vh - var(--size-header) - var(--space-24))`.",
            "- Bố cục lưới dùng `grid-template-rows: auto minmax(0, 1fr)` và `min-height: 0` xuyên suốt từ container cha tới bảng dữ liệu và khung chi tiết.",
            "- Thanh toolbar gom nút thao tác chính trên **1 hàng**, phân nhóm bằng dấu `|`.",
            "- Mọi vùng bảng/code dài phải có cuộn dọc (`scrollTop`) và cuộn ngang (`scrollLeft`) hoạt động độc lập, không bị cắt đáy ở `1440x900` và `1366x768`.",
            "",
            "## 4. Bốn Trạng Thái Bắt Buộc Trên Mọi Màn Hình",
            "",
            "1. **Đang tải (Loading)**: hiển thị Skeleton đúng kích thước vùng dữ liệu hoặc thanh tiến trình cho tác vụ lâu.",
            "2. **Trống (Empty)**: nêu rõ lý do trống và cung cấp 1 hành động khởi tạo tiếp theo.",
            "3. **Lỗi (Error)**: giữ nguyên dữ liệu cũ đang xem trên màn hình, hiển thị thông báo rõ phần nào lỗi kèm nút **Thử lại**.",
            "4. **Có dữ liệu (Data)**: hiển thị đầy đủ dữ liệu với phân trang/ảo hóa và tìm kiếm mượt.",
            "",
            "## 5. Rubric 6 Tiêu Chí Nghiệm Thu UI/UX",
            "",
            "1. **Phân cấp thị giác & Mật độ**: thông tin chính nổi bật ngay trên một khung nhìn `1440x900` / `1366x768`.",
            "2. **Nhất quán Master–Detail**: danh sách chọn bên trái/trên, chi tiết đa tab bên phải/dưới; toolbar 1 hàng gọn.",
            "3. **4 Trạng thái & Phản hồi tức thì**: không trắng màn hình khi lỗi/trống; không treo spinner.",
            "4. **Sáng/Tối & Tương phản**: hỗ trợ đầy đủ 2 giao diện Light/Dark từ token, không mã màu cứng.",
            "5. **Chuẩn bảng & Dữ liệu định lượng**: mã/SQL dùng mono, số căn phải, trạng thái luôn có icon + chữ.",
            "6. **Cuộn 2 chiều & Bàn phím (`E2E-001`)**: `rect.bottom <= innerHeight`, `rect.right <= innerWidth`, kéo được tới dòng cuối và cột cuối.",
        ]
    ) + "\n"


def _build_bootstrap_new_project_md(
    *,
    project_name: str,
    target_stack: str,
    db_dialect: str,
) -> str:
    """Sinh Prompt mồi 4 pha `00_BOOTSTRAP_NEW_PROJECT.md` cho dự án mới từ con số 0."""
    profile = get_stack_profile(target_stack)
    vars_map = {
        "project_name": project_name,
        "custom_stack": target_stack,
        "db_dialect": db_dialect,
    }
    stack_name = render_template_vars(str(profile["name"]), vars_map)
    resolved_db = db_dialect or render_template_vars(str(profile["database_default"]), vars_map)

    return "\n".join(
        [
            f"# Prompt Mồi Khởi Tạo Dự Án Mới — {project_name}",
            "",
            "Tài liệu này dẫn dắt AI Coding Agent khởi tạo dự án **{project_name}** từ con số 0 theo quy trình 4 pha có kiểm soát.",
            "",
            f"- **Dự án**: {project_name}",
            f"- **Tech Stack đích**: {stack_name} (`{profile['code']}`)",
            f"- **Hệ quản trị CSDL**: {resolved_db}",
            "- **Chuẩn giao diện**: Fluent Compact + Master–Detail (`docs/DESIGN_SYSTEM.md`, `designs/tokens.json`)",
            "- **Tra cứu tri thức nền**: `kb-explorer.html`, `docs/specs/00_overview.md .. 07_test_and_e2e_strategy.md`",
            "",
            "---",
            "",
            "## Pha 1 — Phỏng vấn Nghiệp vụ có Cấu trúc (Structured Discovery)",
            "",
            "Trước khi viết bất kỳ dòng code nào, hãy phỏng vấn người dùng theo 6 nhóm câu hỏi ngắn gọn để chốt phạm vi:",
            "1. **Bối cảnh & Mục tiêu**: bài toán cốt lõi, đối tượng sử dụng chính, KPI đo thành công và phạm vi ngoài dự án (Non-goals).",
            "2. **Vai trò & Phân quyền RBAC**: liệt kê từng vai trò (`ADMIN`, `OWNER`, `OPERATOR`, `VIEWER`...), ma trận quyền đọc/tạo/sửa/xóa/duyệt và quy tắc Maker-Checker.",
            "3. **Danh mục Màn hình & Luồng nghiệp vụ**: các màn hình chính, mẫu bố cục (Master-Detail, Wizard, Studio, Analytics) và luồng chuyển trạng thái.",
            "4. **Quy tắc Tiền tệ, Số lượng & Thời gian**: kiểu `Decimal` chính xác (cấm float), múi giờ chuẩn, quy tắc lọc biên từ ngày – đến ngày.",
            "5. **Tích hợp & Nhập/Xuất dữ liệu**: nguồn API/DB ngoài (chống SSRF, SQL Guard), định dạng import/export (Excel/CSV/JSON).",
            "6. **SLA & Phi chức năng**: ngưỡng tải đồng thời, dung lượng file tối đa, chính sách lưu trữ dữ liệu tạm và Audit Log.",
            "",
            "---",
            "",
            "## Pha 2 — Sinh `docs/PRD.md` theo Màn hình & Hoàn thiện Bộ `docs/specs/00..07`",
            "",
            "1. Dựa trên kết quả Pha 1 và khuôn `docs/PRD.template.md`, sinh đầy đủ `docs/PRD.md` theo từng màn hình (đủ 4 trạng thái: Đang tải, Trống, Lỗi giữ dữ liệu cũ + Thử lại, Có dữ liệu; kèm biên dữ liệu và Non-goals).",
            "2. Hoàn thiện trọn bộ 8 hồ sơ đặc tả kỹ thuật:",
            "   - `docs/specs/00_overview.md` (biên giới hệ thống, thuật ngữ)",
            "   - `docs/specs/01_architecture_adr.md` (phân tầng một chiều & ADR)",
            "   - `docs/specs/02_database_schema.md` (chuẩn hóa bảng, PK/FK/Index/Audit)",
            "   - `docs/specs/03_domain_engine_rules.md` (hàm thuần, Decimal, state machine)",
            "   - `docs/specs/04_execution_and_worker.md` (job bất đồng bộ, retry, dữ liệu tạm)",
            "   - `docs/specs/05_services_and_pages.md` (hợp đồng ServiceResult, DTO, routes, menu)",
            "   - `docs/specs/06_security_and_ops.md` (auth, RBAC server-side, secret encryption, audit)",
            "   - `docs/specs/07_test_and_e2e_strategy.md` (unit/integration/E2E & `E2E-001`)",
            "",
            "---",
            "",
            "## Pha 3 — Thiết kế Schema CSDL Chuẩn hóa & Migration Đầu tiên",
            "",
            f"1. Thiết kế mô hình dữ liệu chuẩn hóa trên **{resolved_db}** và **{stack_name}**.",
            "2. Bắt buộc có: khóa chính rõ ràng, khóa ngoại có chỉ mục đi kèm, cột `ROW_VERSION` (optimistic locking), `CREATED_BY/AT`, `UPDATED_BY/AT` và bảng `AUDIT_LOG`.",
            "3. Tạo migration khởi tạo đầu tiên kèm dữ liệu seed tối thiểu (vai trò, tài khoản quản trị mẫu không hardcode mật khẩu thực).",
            "",
            "---",
            "",
            "## Pha 4 — Lập Backlog Task `docs/tasks/` & Thực thi theo Cổng Chất lượng",
            "",
            "1. Chia nhỏ công việc thành các task độc lập trong `docs/tasks/README.md` và `docs/tasks/NN-slug/` (dùng khuôn `docs/tasks/_template/task.md` và `checklist.md`).",
            "2. Với mỗi task, bắt buộc tuân thủ:",
            "   - **Challenge-before-Edit (5 Red Flags)**: tự soi Biên dữ liệu, Toàn vẹn nghiệp vụ/Audit, Bảo mật/RBAC server-side, UX 1440x900 & 1366x768, Kiến trúc/Hiệu năng (N+1, DOM bloat).",
            "   - **TDD (Red -> Green)**: viết unit/integration test cho pure engine & service trước khi viết code thực thi.",
            "   - **Ponytail Review**: rà soát toàn diff và caller/callee liên quan tới `Must fix = 0`, `Should fix = 0`.",
            "   - **Playwright E2E Full-action & Cuộn 2 chiều (`E2E-001`)**: kiểm kê 100% nút/action, đo `requestAnimationFrame < 1500 ms`, và xác minh `rect.bottom <= innerHeight`, `rect.right <= innerWidth`, `scrollTop > 0` tới dòng cuối và `scrollLeft` tới cột cuối trên mọi vùng cuộn nội bộ ở `1440x900` & `1366x768`.",
        ]
    ).replace("{project_name}", project_name) + "\n"


def _build_new_project_prd_template_md(*, project_name: str) -> str:
    """Sinh khuôn `docs/PRD.template.md` chi tiết theo màn hình và 4 trạng thái."""
    return "\n".join(
        [
            f"# PRD Template — {project_name}",
            "",
            "> Sao chép và điền đầy đủ khuôn này vào `docs/PRD.md` sau khi hoàn tất Pha 1 trong `00_BOOTSTRAP_NEW_PROJECT.md`.",
            "",
            "## 1. Tóm tắt Sản phẩm & Phạm vi (Scope / Non-goals)",
            "- **Mục tiêu kinh doanh**: `<Mô tả bài toán và giá trị đo được>`",
            "- **Đối tượng người dùng**: `<Danh sách nhóm người dùng>`",
            "- **Ngoài phạm vi (Non-goals)**: `<Liệt kê rõ những tính năng KHÔNG làm ở giai đoạn này>`",
            "",
            "## 2. Ma trận Vai trò & Phân quyền (RBAC)",
            "| Vai trò | Xem | Tạo / Sửa | Phê duyệt (Maker-Checker) | Xóa / Cấu hình | Ghi chú kiểm quyền server-side |",
            "|---|---|---|---|---|---|",
            "| `ADMIN` | Có | Có | Không tự duyệt bản ghi mình tạo | Có | Ghi `AUDIT_LOG` trong cùng transaction |",
            "| `OWNER` | Có | Có | Theo chính sách | Hạn chế bản ghi đang khóa | Kiểm tra `row_version` chống ghi đè |",
            "| `OPERATOR` | Có | Tác nghiệp | Không | Không | Chỉ thao tác dữ liệu thuộc phạm vi được giao |",
            "| `VIEWER` | Có | Không | Không | Không | Chặn 403 ở Service với mọi API đột biến |",
            "",
            "## 3. Đặc tả Từng Màn hình (Khuôn Chuẩn 6 Mục)",
            "",
            "### Màn hình `SCR_01` — `<Tên màn hình>` (`/route`)",
            "1. **Mục tiêu & Vai trò truy cập**: `<Vai trò được phép vào menu và thao tác chính>`",
            "2. **Bố cục & Mật độ (`1440x900` / `1366x768`)**: `<Master-Detail / Wizard / Studio; thanh toolbar 1 hàng ngăn bằng |; cuộn nội bộ độc lập>`",
            "3. **Danh mục Thành phần & Trường dữ liệu**: `<Toolbar, Bộ lọc, Bảng cột, Modal/Drawer, Validation>`",
            "4. **4 Trạng thái dữ liệu bắt buộc**:",
            "   - **Đang tải**: Skeleton đúng kích thước.",
            "   - **Trống**: Thông điệp lý do + 1 CTA rõ ràng.",
            "   - **Lỗi**: Giữ dữ liệu đang hiển thị + cảnh báo phần lỗi + nút Thử lại.",
            "   - **Có dữ liệu**: Bảng/chi tiết cuộn dọc-ngang mượt (`E2E-001`).",
            "5. **Biên dữ liệu & Quy tắc nghiệp vụ**: `<Decimal, múi giờ, độ dài tối đa, luật khóa bản ghi đang bật>`",
            "6. **Tiêu chí nghiệm thu (Acceptance Criteria)**:",
            "   - [ ] Unit/Integration test phủ nghiệp vụ thuần và từ chối quyền 403.",
            "   - [ ] E2E full-action + kiểm chứng scroll 2 chiều ở `1440x900` và `1366x768`.",
        ]
    ) + "\n"


def _build_new_project_specs_00_07(
    *,
    project_name: str,
    target_stack: str,
    db_dialect: str,
) -> dict[str, str]:
    """Sinh trọn bộ 8 khuôn đặc tả `docs/specs/00..07` cho dự án mới."""
    profile = get_stack_profile(target_stack)
    vars_map = {
        "project_name": project_name,
        "custom_stack": target_stack,
        "db_dialect": db_dialect,
    }
    stack_name = render_template_vars(str(profile["name"]), vars_map)
    frontend = render_template_vars(str(profile["frontend"]), vars_map)
    backend = render_template_vars(str(profile["backend"]), vars_map)
    resolved_db = db_dialect or render_template_vars(str(profile["database_default"]), vars_map)
    validation = render_template_vars(str(profile["validation"]), vars_map)
    testing = render_template_vars(str(profile["testing"]), vars_map)

    return {
        "docs/specs/00_overview.md": "\n".join(
            [
                f"# Spec 00 — Tổng quan Hệ thống ({project_name})",
                "",
                "## 1. Biên giới Hệ thống & Mục tiêu",
                f"- **Tên dự án**: {project_name}",
                f"- **Tech Stack**: {stack_name} (`{profile['code']}`)",
                f"- **CSDL mục tiêu**: {resolved_db}",
                "- **Phạm vi**: `<Mô tả các phân hệ chính và hệ thống tích hợp ngoài>`",
                "",
                "## 2. Bảng Thuật ngữ Nghiệp vụ (Ubiquitous Language)",
                "| Thuật ngữ | Định nghĩa chuẩn | Mã / Thực thể tương ứng |",
                "|---|---|---|",
                "| `<Entity>` | `<Định nghĩa nghiệp vụ>` | `<TABLE_NAME>` |",
                "",
                "## 3. Nguyên tắc Thiết kế Cốt lõi",
                "- Tách nghiệp vụ thuần khỏi framework UI/DB.",
                "- Mọi cấu hình/danh mục ưu tiên đọc từ registry/DB, tránh hardcode theo 1 trường hợp riêng.",
            ]
        )
        + "\n",
        "docs/specs/01_architecture_adr.md": "\n".join(
            [
                f"# Spec 01 — Kiến trúc Hệ thống & ADR ({project_name})",
                "",
                f"- **Tech Stack**: {stack_name} (`{profile['code']}`)",
                f"- **Frontend**: {frontend}",
                f"- **Backend**: {backend}",
                f"- **CSDL**: {resolved_db}",
                f"- **Validation**: {validation}",
                "",
                "## Quyết định Kiến trúc Cốt lõi (ADR)",
                "",
                "1. **ADR-01 — Phân tầng một chiều**: UI/Routes -> Application Services -> Pure Domain Engine -> Repository/DB.",
                "2. **ADR-02 — Hợp đồng ServiceResult thống nhất**: tầng Service trả cấu trúc `{ok, data | code, message, details}`, không để exception thô lọt ra UI.",
                "3. **ADR-03 — Audit & Optimistic Concurrency**: mọi đột biến trọng yếu ghi `AUDIT_LOG` cùng transaction và kiểm tra `row_version`.",
                "4. **ADR-04 — Progressive Loading tài liệu**: mỗi task chỉ nạp đúng spec liên quan và giữ đồng bộ schema manifest.",
            ]
        )
        + "\n",
        "docs/specs/02_database_schema.md": "\n".join(
            [
                f"# Spec 02 — Thiết kế Schema CSDL & Migration ({project_name})",
                "",
                f"- **CSDL đích**: {resolved_db}",
                "",
                "## 1. Quy ước Bảng & Cột Chuẩn",
                "- Tên bảng viết HOA dạng `DOMAIN_ENTITY`, khóa chính `ID` (hoặc UUID/Identity nhất quán).",
                "- Mọi bảng nghiệp vụ có cột kiểm soát: `ROW_VERSION`, `IS_ACTIVE`, `CREATED_BY`, `CREATED_AT`, `UPDATED_BY`, `UPDATED_AT`.",
                "- Mọi khóa ngoại bắt buộc có index hỗ trợ truy vấn và quy tắc `ON DELETE` tường minh.",
                "",
                "## 2. Nhóm Bảng Nền tảng Bắt buộc",
                "- `APP_USER` & `APP_ROLE_MENU`: quản lý tài khoản, vai trò RBAC và phân quyền menu.",
                "- `APP_AUDIT_LOG`: vết kiểm toán bất biến (actor, action, entity_type, entity_id, before/after summary, created_at).",
                "- `<DOMAIN_TABLE>`: mô tả chi tiết cột, PK, FK, Unique, Check Constraint cho từng phân hệ.",
                "",
                "## 3. Chính sách Migration & Kiểm tra Drift",
                "- Mọi thay đổi schema thực hiện qua migration script có khả năng rollback an toàn.",
                "- Không sửa tay cấu trúc bảng trực tiếp trên môi trường chạy; kiểm tra drift định kỳ qua CI.",
            ]
        )
        + "\n",
        "docs/specs/03_domain_engine_rules.md": "\n".join(
            [
                f"# Spec 03 — Quy tắc Nghiệp vụ Thuần & State Machine ({project_name})",
                "",
                "## 1. Nguyên tắc Tầng Domain Engine",
                "- 100% hàm thuần (pure functions), không phụ thuộc I/O, DB connection hay HTTP/UI context.",
                "- Tiền tệ và số lượng định lượng bắt buộc tính bằng `Decimal` / kiểu số thập phân chính xác, cấm dùng `float`.",
                "- Múi giờ và lọc khoảng thời gian `[from_ts, to_ts]` xử lý nhất quán ở cả truy vấn DB và dữ liệu đọc từ file.",
                "",
                "## 2. Bảng Chân lý & Chuyển Trạng thái (State Machine)",
                "| Thực thể | Trạng thái đầu | Sự kiện | Trạng thái đích | Điều kiện chắn (Guard) |",
                "|---|---|---|---|---|",
                "| `<Document>` | `DRAFT` | `SUBMIT` | `PENDING` | Hợp lệ DTO & người tạo có quyền |",
                "| `<Document>` | `PENDING` | `APPROVE` | `APPROVED` | `actor_id != created_by` (Maker-Checker) |",
            ]
        )
        + "\n",
        "docs/specs/04_execution_and_worker.md": "\n".join(
            [
                f"# Spec 04 — Luồng Thực thi, Hàng đợi & Dữ liệu Tạm ({project_name})",
                "",
                "## 1. Xử lý Tác vụ Bất đồng bộ (Worker / Queue)",
                "- Tác vụ chạy nặng (import file lớn, đối chiếu, kết xuất báo cáo, đồng bộ ngoài) đẩy vào hàng đợi job trạng thái `QUEUED -> RUNNING -> DONE | FAILED`.",
                "- Hỗ trợ idempotency key và timeout/retry có giới hạn, không để job treo vô hạn.",
                "",
                "## 2. Quản lý Dữ liệu Tạm & Dọn dẹp An toàn",
                "- Dữ liệu tải lên tạm chỉ xóa theo hành động chủ động của người dùng (kèm xác nhận và ghi `AUDIT_LOG`), không tự ý xóa ngầm gây mất bằng chứng đối soát.",
                "- Sau khi xóa dữ liệu tạm, giao diện hiển thị rõ dấu thời gian đã xóa.",
            ]
        )
        + "\n",
        "docs/specs/05_services_and_pages.md": "\n".join(
            [
                f"# Spec 05 — Hợp đồng Service, DTO & Danh mục Màn hình ({project_name})",
                "",
                "## 1. Hợp đồng Tầng Service",
                "- Mỗi hàm Service nhận ngữ cảnh người dùng (`ctx`), tự kiểm tra menu/RBAC và điều kiện khóa trạng thái trước khi thao tác DB.",
                "- Trả về `ServiceResult {ok, data | code, message, details}` với mã lỗi chuẩn hóa.",
                "- Chia lô tham số `IN` khi tập khóa lớn, tránh truy vấn N+1 trong vòng lặp.",
                "",
                "## 2. Danh mục Tuyến đường & Màn hình",
                "| Mã Màn hình | Route | Menu Code | Vai trò cho phép | Mẫu UX |",
                "|---|---|---|---|---|",
                "| `SCR_HOME` | `/` | `home` | Tất cả vai trò đăng nhập | Dashboard / Master-Detail |",
            ]
        )
        + "\n",
        "docs/specs/06_security_and_ops.md": "\n".join(
            [
                f"# Spec 06 — Bảo mật, Phân quyền & Vận hành ({project_name})",
                "",
                "## 1. Xác thực & Phân quyền Server-side",
                "- Mật khẩu người dùng băm bằng thuật toán kháng brute-force (Argon2id/bcrypt); khóa bí mật tích hợp mã hóa đối xứng trước khi lưu.",
                "- Kiểm quyền RBAC và chính sách Maker-Checker ở tầng Service cho 100% thao tác đọc nhạy cảm và đột biến.",
                "- Không đặt secret vào biến client, state trình duyệt, log hay audit payload.",
                "",
                "## 2. Phòng chống Lỗ hổng OWASP",
                "- SQL: chỉ dùng bind parameters; nếu có SQL động phải qua SQL Guard + allowlist bảng/cột được quote.",
                "- XSS: cấm render HTML thô từ dữ liệu người dùng; dùng cơ chế escape/textContent chuẩn.",
                "- SSRF & Path Traversal: kiểm tra scheme/host private net cho webhook/API ngoài và chuẩn hóa đường dẫn tệp.",
            ]
        )
        + "\n",
        "docs/specs/07_test_and_e2e_strategy.md": "\n".join(
            [
                f"# Spec 07 — Chiến lược Kiểm thử & Cổng Nghiệm thu E2E ({project_name})",
                "",
                f"- **Bộ công cụ kiểm thử**: {testing}",
                "",
                "## 1. Tháp Kiểm thử Bắt buộc",
                "- **Unit Tests**: phủ 100% hàm thuần ở Domain Engine, biên dữ liệu (0, âm, rỗng, trùng khóa, tràn độ dài).",
                "- **Service & Integration Tests**: test cả nhánh thành công, từ chối quyền 403, xung đột `row_version` và bản ghi `AUDIT_LOG`.",
                "- **UI Component & Hygiene Tests**: kiểm tra đủ 4 trạng thái, không hardcode màu/px, không chuỗi nhạy cảm.",
                "",
                "## 2. Hợp đồng Kiểm thử Cuộn 2 Chiều & Full-Action (`E2E-001`)",
                "- Bấm kiểm kê 100% thành phần có hành động trên màn hình; đo độ trễ main thread (`requestAnimationFrame < 1500 ms`) và không còn spinner treo.",
                "- Kiểm chứng trên cả `1440x900` (Light & Dark) và `1366x768` với dữ liệu nhiều dòng và nhiều cột:",
                "  1. Khung bao vùng cuộn nằm gọn trong viewport (`rect.bottom <= innerHeight`, `rect.right <= innerWidth`).",
                "  2. Cuộn dọc thực tế (`scrollTop > 0`) chạm tới dòng cuối cùng của danh sách/bảng.",
                "  3. Cột cuối hiển thị đầy đủ hoặc kéo `scrollLeft > 0` tới sát cột cuối mà thanh cuộn ngang không bị che.",
            ]
        )
        + "\n",
    }


def _build_new_project_scaffold_files(
    *,
    project_name: str,
    target_stack: str,
    db_dialect: str = "",
    repo_root: Path | None = None,
) -> dict[str, str]:
    """Sinh trọn bộ khung khởi tạo sạch cho chế độ `NEW_PROJECT` (không rò rỉ tài liệu đặc thù ReconHub)."""
    root = repo_root or DEFAULT_REPO_ROOT
    scaffold: dict[str, str] = {}

    scaffold["00_BOOTSTRAP_NEW_PROJECT.md"] = _build_bootstrap_new_project_md(
        project_name=project_name,
        target_stack=target_stack,
        db_dialect=db_dialect,
    )
    scaffold["docs/DESIGN_SYSTEM.md"] = _build_design_system_md(
        project_name=project_name,
        target_stack=target_stack,
    )
    scaffold["designs/tokens.json"] = _load_design_tokens_json(root)
    scaffold["docs/PRD.template.md"] = _build_new_project_prd_template_md(
        project_name=project_name
    )
    scaffold["docs/PRD.md"] = "\n".join(
        [
            f"# PRD — {project_name}",
            "",
            "> Tài liệu khởi tạo ban đầu. Thực hiện Pha 1 & Pha 2 trong `00_BOOTSTRAP_NEW_PROJECT.md` "
            "và điền đầy đủ theo khuôn `docs/PRD.template.md`.",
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
            "Liệt kê từng màn hình theo cấu trúc: Đường dẫn, Luồng nghiệp vụ, 4 trạng thái dữ liệu (Đang tải / Trống / Lỗi / Có dữ liệu), Cảnh báo biên dữ liệu.",
        ]
    ) + "\n"

    scaffold.update(
        _build_new_project_specs_00_07(
            project_name=project_name,
            target_stack=target_stack,
            db_dialect=db_dialect,
        )
    )

    scaffold["docs/tasks/README.md"] = "\n".join(
        [
            f"# Bảng theo dõi Task — {project_name}",
            "",
            "| # | Task | Trạng thái | Phụ thuộc | Nhánh git |",
            "|---|---|---|---|---|",
            "| 00 | `00-repo-setup` | ⬜ | — | `feat/00-repo-setup` |",
        ]
    ) + "\n"

    scaffold["docs/tasks/_template/task.md"] = "\n".join(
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
            "- [ ] Toàn bộ test đơn vị, tích hợp và E2E (`E2E-001` cuộn 2 chiều) xanh.",
            "- [ ] Đã kiểm tra RBAC server-side và Audit Log.",
            "- [ ] Không lộ bí mật, không lỗ hổng XSS/SQLi.",
        ]
    ) + "\n"

    scaffold["docs/tasks/_template/checklist.md"] = "\n".join(
        [
            "# Checklist Nghiệm thu Task",
            "",
            "- [ ] Đã đối chiếu `docs/ai-memory/README.md` và bài học liên quan.",
            "- [ ] Đã kiểm tra 5 Red Flags (Biên dữ liệu, Toàn vẹn nghiệp vụ, Bảo mật RBAC, UX 1440x900/1366x768, Hiệu năng).",
            "- [ ] Unit + Integration + E2E (`E2E-001`) + Lint + Typecheck xanh 100%.",
        ]
    ) + "\n"

    scaffold["docs/ai-memory/README.md"] = "\n".join(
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
            "| `E2E-001` | E2E | UI / Playwright | Kiểm chứng scroll dọc/ngang thực tế trên mọi vùng cuộn nội bộ ở 1440x900 & 1366x768 | High |",
        ]
    ) + "\n"

    return scaffold


def _md_table_cell(value: Any, *, fallback: str = "—") -> str:
    """Chuẩn hóa nội dung ô bảng Markdown trên một dòng và escape ký tự `|`."""
    if value is None:
        return fallback
    text = " ".join(str(value).replace("\r\n", "\n").splitlines()).strip()
    return text.replace("|", "\\|") if text else fallback


def _load_schema_manifest_and_counts(
    *,
    repo_root: Path | None = None,
    schema_manifest: Mapping[str, Any] | None = None,
) -> tuple[Mapping[str, Any], list[Mapping[str, Any]], int, int]:
    """Đọc `schema-manifest.json` và trả về `(manifest, tables, total_tables, total_columns)`."""
    manifest: Mapping[str, Any]
    if isinstance(schema_manifest, Mapping):
        manifest = schema_manifest
    else:
        root = repo_root or DEFAULT_REPO_ROOT
        manifest_path = root / "docs" / "data-model" / "schema-manifest.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                manifest = {"tables": []}
        else:
            manifest = {"tables": []}

    raw_tables = manifest.get("tables")
    tables: list[Mapping[str, Any]] = [
        t for t in (raw_tables if isinstance(raw_tables, Sequence) else []) if isinstance(t, Mapping)
    ]
    total_tables = len(tables)
    total_columns = sum(
        len(t.get("columns") or []) for t in tables if isinstance(t.get("columns"), Sequence)
    )
    return manifest, tables, total_tables, total_columns


def build_database_schema_blueprint_md(
    *,
    repo_root: Path | None = None,
    schema_manifest: Mapping[str, Any] | None = None,
    target_stack: str = DEFAULT_STACK_CODE,
    db_dialect: str = "PostgreSQL",
) -> str:
    """Sinh `system-blueprint/DATABASE_SCHEMA.md` đầy đủ từ `docs/data-model/schema-manifest.json`."""
    manifest, tables, total_tables, total_columns = _load_schema_manifest_and_counts(
        repo_root=repo_root,
        schema_manifest=schema_manifest,
    )

    profile = get_stack_profile(target_stack)
    stack_name = render_template_vars(
        str(profile["name"]), {"custom_stack": target_stack, "db_dialect": db_dialect}
    )

    lines: list[str] = [
        "# System Blueprint — Toàn bộ Schema CSDL Hệ thống",
        "",
        f"- **Tech Stack đích**: {stack_name} (`{profile['code']}`)",
        f"- **CSDL đích**: {db_dialect}",
        f"- **Tổng số bảng**: {total_tables}",
        f"- **Tổng số cột**: {total_columns}",
        f"- **Nguồn manifest**: `docs/data-model/schema-manifest.json` (CSDL tham chiếu: `{manifest.get('database', 'sqlite')}`)",
        "",
        "## 1. Bảng Tổng hợp Toàn hệ thống",
        "",
        "| # | Phân hệ | Tên bảng | Số cột | Primary Key | Mô tả |",
        "|---|---|---|---|---|---|",
    ]

    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for idx, tbl in enumerate(tables, start=1):
        domain_label = str(tbl.get("domain_label") or tbl.get("domain") or "Khác").strip()
        grouped.setdefault(domain_label, []).append(tbl)
        tname = str(tbl.get("name") or tbl.get("table_name") or "").strip()
        cols = tbl.get("columns") or []
        col_count = len(cols) if isinstance(cols, Sequence) else 0
        pk_list = tbl.get("primary_key") or []
        pk_str = (
            ", ".join(f"`{c}`" for c in pk_list if str(c).strip())
            if isinstance(pk_list, Sequence) and pk_list
            else "—"
        )
        desc = _md_table_cell(tbl.get("description"))
        lines.append(
            f"| {idx} | {_md_table_cell(domain_label)} | `{tname}` | {col_count} | {pk_str} | {desc} |"
        )

    lines.extend(["", "## 2. Chi tiết Từng Bảng theo Phân hệ", ""])

    for domain_label, domain_tables in grouped.items():
        lines.extend([f"### Phân hệ: {domain_label} ({len(domain_tables)} bảng)", ""])
        for tbl in domain_tables:
            tname = str(tbl.get("name") or tbl.get("table_name") or "").strip()
            desc = str(tbl.get("description") or "").strip()
            pk_list = tbl.get("primary_key") or []
            pk_str = (
                ", ".join(f"`{c}`" for c in pk_list if str(c).strip())
                if isinstance(pk_list, Sequence) and pk_list
                else "—"
            )
            lines.append(f"#### `{tname}`")
            lines.append("")
            if desc:
                lines.append(f"- **Mô tả**: {desc}")
            lines.append(f"- **Primary Key**: {pk_str}")

            uqs = tbl.get("unique_constraints") or []
            if isinstance(uqs, Sequence) and uqs:
                uq_parts: list[str] = []
                for uq in uqs:
                    if isinstance(uq, Mapping):
                        ucols = uq.get("columns") or []
                        uname = str(uq.get("name") or "uq").strip()
                        col_s = ", ".join(str(c) for c in ucols)
                        uq_parts.append(f"`{uname}` ({col_s})")
                if uq_parts:
                    lines.append(f"- **Unique Constraints**: {', '.join(uq_parts)}")

            cols = tbl.get("columns") or []
            if isinstance(cols, Sequence) and cols:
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
                    default_str = (
                        f"`{_md_table_cell(default_val)}`"
                        if default_val is not None and str(default_val).strip()
                        else "—"
                    )
                    lines.append(
                        f"| `{_md_table_cell(col.get('name'))}` | `{_md_table_cell(col.get('type'))}` | "
                        f"{nullable_str} | {flag_str} | {default_str} |"
                    )

            fks = tbl.get("foreign_keys") or []
            if isinstance(fks, Sequence) and fks:
                lines.extend(["", "- **Foreign Keys**:"])
                for fk in fks:
                    if isinstance(fk, Mapping):
                        col = str(fk.get("column") or "").strip()
                        rt = str(fk.get("references_table") or "").strip()
                        rc = str(fk.get("references_column") or "").strip()
                        cname = str(fk.get("constraint_name") or "").strip()
                        on_del = str(fk.get("on_delete") or "").strip()
                        extra = ", ".join(
                            p for p in (cname, f"ON DELETE {on_del}" if on_del else "") if p
                        )
                        suffix = f" ({extra})" if extra else ""
                        lines.append(f"  - `{col}` -> `{rt}({rc})`{suffix}")

            idxs = tbl.get("indexes") or []
            if isinstance(idxs, Sequence) and idxs:
                lines.append("- **Indexes**:")
                for idx in idxs:
                    if isinstance(idx, Mapping):
                        iname = str(idx.get("name") or "index").strip()
                        uflag = " [UNIQUE]" if idx.get("unique") else ""
                        icols = ", ".join(
                            f"`{c}`" for c in (idx.get("columns") or []) if str(c).strip()
                        )
                        lines.append(f"  - `{iname}`{uflag}: {icols or '—'}")

            lines.append("")

    return "\n".join(lines).strip() + "\n"


def _mermaid_node_id(code: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", (code or "").strip())
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"N_{cleaned}"
    return cleaned[:48]


def _mermaid_label(text: str) -> str:
    return (text or "").replace('"', "'").replace("<", "").replace(">", "").strip()


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def build_screen_interaction_map_md(
    blueprints: Sequence[Mapping[str, Any]],
    *,
    target_stack: str = DEFAULT_STACK_CODE,
    project_name: str = "System",
) -> str:
    """Sinh `system-blueprint/SCREEN_INTERACTION_MAP.md` liên kết toàn bộ Hồ sơ Màn hình."""
    screen_items = [
        it
        for it in blueprints
        if str(it.get("category") or "SCREEN_BLUEPRINT").strip().upper() == "SCREEN_BLUEPRINT"
    ]
    screen_items.sort(key=lambda it: str(it.get("code") or "").upper())

    profile = get_stack_profile(target_stack)
    stack_name = render_template_vars(str(profile["name"]), {"custom_stack": target_stack})

    lines: list[str] = [
        f"# System Blueprint — Bản đồ Liên kết & Tương tác Màn hình ({project_name})",
        "",
        f"- **Tech Stack đích**: {stack_name} (`{profile['code']}`)",
        f"- **Số lượng Hồ sơ Màn hình**: {len(screen_items)}",
        "",
        "## 1. Bảng Tổng hợp Toàn bộ Màn hình",
        "",
        "| Mã Blueprint | Màn hình | Routes | Menu & Roles | UX Pattern | Services | Bảng DB |",
        "|---|---|---|---|---|---|---|",
    ]

    table_to_codes: dict[str, list[str]] = {}

    for item in screen_items:
        code = str(item.get("code") or "").strip()
        title = str(item.get("title") or code).strip()
        meta = _as_mapping(item.get("meta"))
        anatomy = _as_mapping(meta.get("deep_anatomy"))
        contract = _as_mapping(anatomy.get("api_rbac_audit_contract"))

        raw_routes = meta.get("routes") or meta.get("route") or []
        routes_list = (
            [str(r).strip() for r in raw_routes if str(r).strip()]
            if isinstance(raw_routes, Sequence) and not isinstance(raw_routes, (str, bytes))
            else ([str(raw_routes).strip()] if str(raw_routes or "").strip() else [])
        )

        menu_codes = meta.get("menu_codes") or contract.get("menu_codes") or []
        roles = meta.get("roles") or contract.get("allowed_roles") or []
        ux_pattern = str(
            item.get("archetype_code") or meta.get("ux_pattern") or "Master-Detail"
        ).strip()
        services = meta.get("services") or [
            f"{fn.get('module', '')}.{fn.get('name', '')}".strip(".")
            for fn in (contract.get("service_functions") or [])
            if isinstance(fn, Mapping)
        ]
        tables = meta.get("tables") or [
            str(t.get("table_name") or "").strip()
            for t in (anatomy.get("database_schema") or [])
            if isinstance(t, Mapping) and str(t.get("table_name") or "").strip()
        ]
        for t in tables:
            tname = str(t).strip()
            if tname:
                table_to_codes.setdefault(tname, []).append(code)

        routes_cell = ", ".join(f"`{r}`" for r in routes_list) or "—"
        menu_cell = ", ".join(f"`{m}`" for m in menu_codes) or "—"
        roles_cell = ", ".join(f"`{r}`" for r in roles) or "—"
        menu_role_cell = f"Menu: {menu_cell} / Roles: {roles_cell}"
        svc_cell = ", ".join(f"`{s}`" for s in services[:6]) or "—"
        tbl_cell = ", ".join(f"`{t}`" for t in tables[:6]) or "—"

        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{_md_table_cell(code)}`",
                    _md_table_cell(title),
                    _md_table_cell(routes_cell),
                    _md_table_cell(menu_role_cell),
                    f"`{_md_table_cell(ux_pattern)}`",
                    _md_table_cell(svc_cell),
                    _md_table_cell(tbl_cell),
                ]
            )
            + " |"
        )

    # 2. Sơ đồ luồng liên màn hình Mermaid
    lines.extend(["", "## 2. Sơ đồ Luồng Liên Màn hình (Mermaid)", "", "```mermaid", "flowchart LR"])
    lines.append('    HUB_AUTH["Dang nhap & Phan quyen RBAC"]')
    for item in screen_items:
        code = str(item.get("code") or "").strip()
        title = str(item.get("title") or code).strip()
        meta = _as_mapping(item.get("meta"))
        raw_routes = meta.get("routes") or meta.get("route") or []
        first_route = ""
        if isinstance(raw_routes, Sequence) and not isinstance(raw_routes, (str, bytes)) and raw_routes:
            first_route = str(raw_routes[0]).strip()
        elif isinstance(raw_routes, str):
            first_route = raw_routes.strip()
        nid = _mermaid_node_id(code)
        lbl = _mermaid_label(f"{code}: {title}" + (f" ({first_route})" if first_route else ""))
        lines.append(f'    {nid}["{lbl}"]')
        lines.append(f"    HUB_AUTH --> {nid}")

    # Nối cạnh theo liên kết bảng dữ liệu dùng chung (tối đa 1 cạnh đại diện cho mỗi cặp)
    seen_edges: set[tuple[str, str]] = set()
    for tname, linked_codes in sorted(table_to_codes.items()):
        unique_codes = list(dict.fromkeys(linked_codes))
        if len(unique_codes) < 2:
            continue
        src = unique_codes[0]
        for dst in unique_codes[1:4]:
            if src != dst and (src, dst) not in seen_edges:
                seen_edges.add((src, dst))
                lines.append(
                    f'    {_mermaid_node_id(src)} -. "{_mermaid_label(tname)}" .-> {_mermaid_node_id(dst)}'
                )
    lines.append("```")

    # 3. Tóm tắt Ma trận Sự kiện & State Machine theo từng màn hình
    lines.extend(["", "## 3. Tóm tắt Ma trận Sự kiện & State Machine từng Màn hình", ""])
    for item in screen_items:
        code = str(item.get("code") or "").strip()
        title = str(item.get("title") or code).strip()
        meta = _as_mapping(item.get("meta"))
        anatomy = _as_mapping(meta.get("deep_anatomy"))
        matrix = anatomy.get("interaction_matrix") or []
        sm = _as_mapping(anatomy.get("state_machine"))

        lines.append(f"### `{code}` — {title}")
        if isinstance(matrix, Sequence) and matrix:
            lines.append(f"- **Sự kiện tương tác ({len(matrix)})**:")
            for row in list(matrix)[:8]:
                if isinstance(row, Mapping):
                    fn = str(row.get("callback_fn") or "callback").strip()
                    trigs = ", ".join(str(x) for x in (row.get("triggers") or [])) or "—"
                    svcs = ", ".join(str(x) for x in (row.get("service_calls") or [])) or "—"
                    outs = ", ".join(str(x) for x in (row.get("outputs") or [])) or "—"
                    lines.append(f"  - `{fn}`: `{trigs}` -> `{svcs}` -> `{outs}`")
        else:
            lines.append(
                f"- **Sự kiện tương tác**: _Xem chi tiết trong `screen-blueprints/{code}.md`._"
            )

        transitions = sm.get("transitions")
        if isinstance(transitions, Sequence) and not isinstance(transitions, (str, bytes)) and transitions:
            entity = str(sm.get("entity") or code).strip()
            lines.append(f"- **State Machine (`{entity}`)**:")
            for tr in list(transitions)[:8]:
                if isinstance(tr, Mapping):
                    lines.append(
                        f"  - `{tr.get('from_state')}` --[`{tr.get('event')}`]--> `{tr.get('to_state')}`"
                    )
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def _build_system_blueprint_docs(
    *,
    items: Sequence[Mapping[str, Any]],
    repo_root: Path | None = None,
) -> dict[str, str]:
    """Thu thập trọn bộ Tài liệu Sống (`docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `designs/tokens.json`, `docs/specs/00..11`)."""
    root = repo_root or DEFAULT_REPO_ROOT
    docs_map: dict[str, str] = {}

    # 1. Ưu tiên lấy nội dung Tài liệu Sống từ items đã truyền vào
    for item in items:
        if not _is_living_doc(item):
            continue
        meta = _as_mapping(item.get("meta"))
        ref = str(item.get("source_ref") or meta.get("doc_path") or "").strip().replace("\\", "/")
        content = str(item.get("content_md") or "").strip()
        if ref and content and (ref in {"docs/PRD.md", "docs/DESIGN_SYSTEM.md"} or ref.startswith("docs/specs/")):
            docs_map[ref] = sanitize_blueprint_text(content) + "\n"

    # 2. Bổ sung trực tiếp từ repo_root cho bất kỳ tệp Tài liệu Sống nào chưa có trong items
    candidate_paths: list[Path] = [
        root / "docs" / "PRD.md",
        root / "docs" / "DESIGN_SYSTEM.md",
    ]
    specs_dir = root / "docs" / "specs"
    if specs_dir.is_dir():
        candidate_paths.extend(sorted(specs_dir.glob("*.md")))

    for path in candidate_paths:
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            if rel not in docs_map:
                raw = path.read_text(encoding="utf-8")
                docs_map[rel] = sanitize_blueprint_text(raw)

    docs_map["designs/tokens.json"] = _load_design_tokens_json(root)
    return docs_map


def _build_starter_kit_readme(
    *,
    project_name: str,
    target_stack: str,
    ai_targets: Sequence[str],
    item_count: int,
    blueprint_count: int,
    include_explorer_html: bool,
) -> str:
    """Sinh hướng dẫn khởi động nhanh tiếng Việt `README_STARTER_KIT.md` cho chế độ `NEW_PROJECT`."""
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
        f"Gói khởi tạo dự án mới đa-AI (`NEW_PROJECT`) cho **{project_name}** (Tech Stack: **{stack_name}**), "
        f"đóng gói **{item_count}** mục tri thức chuẩn hóa (trong đó có **{blueprint_count}** Hồ sơ Màn hình tham chiếu).",
        "",
        "## 1. Hướng dẫn sử dụng nhanh",
        "",
        "1. Giải nén toàn bộ tệp vào thư mục gốc repository của dự án mới.",
        "2. Mở dự án bằng AI coding agent ưa thích (các cấu hình dưới đây đã được biên dịch sẵn):",
        *target_lines,
        "3. Đưa tệp **`00_BOOTSTRAP_NEW_PROJECT.md`** cho AI đọc đầu tiên để chạy quy trình 4 pha: Phỏng vấn nghiệp vụ -> Sinh `docs/PRD.md` (từ `docs/PRD.template.md`) & hoàn thiện `docs/specs/00..07` -> Thiết kế Schema CSDL -> Lập Backlog Task.",
        "4. Tham chiếu chuẩn giao diện Fluent Compact trong `docs/DESIGN_SYSTEM.md` và `designs/tokens.json`.",
    ]
    if include_explorer_html:
        lines.append(
            "5. Mở tệp **`kb-explorer.html`** trực tiếp bằng trình duyệt Chrome/Edge "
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


def _build_system_blueprint_readme(
    *,
    project_name: str,
    target_stack: str,
    db_dialect: str,
    ai_targets: Sequence[str],
    item_count: int,
    blueprint_count: int,
    include_explorer_html: bool,
    table_count: int = 0,
    column_count: int = 0,
) -> str:
    """Sinh hướng dẫn chuyển đổi toàn hệ thống `README_SYSTEM_BLUEPRINT.md` cho chế độ `SYSTEM_BLUEPRINT`."""
    profile = get_stack_profile(target_stack)
    vars_map = {
        "project_name": project_name,
        "custom_stack": target_stack,
        "db_dialect": db_dialect,
    }
    stack_name = render_template_vars(str(profile["name"]), vars_map)
    resolved_db = db_dialect or render_template_vars(str(profile["database_default"]), vars_map)

    target_lines: list[str] = []
    for key in ai_targets:
        adapter = AI_TARGET_ADAPTERS[key]
        target_lines.append(f"- **{adapter['name']}**: `{adapter['description']}`")

    if table_count > 0 and column_count > 0:
        schema_stats = f"đủ {table_count} bảng, {column_count} cột, PK/FK/Index"
    elif table_count > 0:
        schema_stats = f"đủ {table_count} bảng, PK/FK/Index"
    else:
        schema_stats = "đầy đủ bảng, cột, PK/FK/Index"

    bp_step_suffix = f" ({blueprint_count} screen-blueprints)" if blueprint_count > 0 else ""

    lines: list[str] = [
        f"# System Blueprint Migration Guide — {project_name}",
        "",
        f"Gói đặc tả chuyển đổi toàn hệ thống (`SYSTEM_BLUEPRINT`) sang Tech Stack **{stack_name}** (`{profile['code']}`) "
        f"và CSDL **{resolved_db}**, đóng gói **{item_count}** mục tri thức cùng **{blueprint_count}** Hồ sơ Màn hình Sâu.",
        "",
        "## 1. Trình tự Đọc & Port Hệ thống cho AI Coding Agent",
        "",
        "1. **Hiểu tổng thể & quy tắc AI đích**: đọc tệp cấu hình AI tương ứng (`AGENTS.md`, `CLAUDE.md`, `.cursor/rules/*.mdc`, `.github/copilot-instructions.md`, `.windsurf/rules/`):",
        *target_lines,
        "2. **Nắm toàn bộ nghiệp vụ & kiến trúc gốc**: đọc `docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `designs/tokens.json` và trọn bộ `docs/specs/00_*.md .. 11_*.md`.",
        f"3. **Sinh Schema CSDL & Migration đích**: đọc `system-blueprint/DATABASE_SCHEMA.md` ({schema_stats}) để tạo Prisma/Drizzle/SQLAlchemy/EF Core schema tương ứng trên "
        f"**{resolved_db}**.",
        "4. **Nắm bản đồ liên màn hình & phân quyền**: đọc `system-blueprint/SCREEN_INTERACTION_MAP.md` (tuyến đường, menu RBAC, luồng chuyển màn hình và tóm tắt ma trận sự kiện).",
        f"5. **Triển khai từng màn hình theo thứ tự phụ thuộc{bp_step_suffix}**: đọc từng tệp `screen-blueprints/<CODE>.md` — mỗi tệp chứa đầy đủ **5 khối Giải phẫu Màn hình Sâu** (Layout/Components, Interaction Matrix, DTO/RBAC/Audit, Schema CSDL màn hình, State Machine) và **Cảnh báo Lỗi Nghiệp vụ bắt buộc bảo toàn 100%**.",
    ]
    if include_explorer_html:
        lines.append(
            "6. **Tra cứu nhanh offline**: mở **`kb-explorer.html`** trên trình duyệt để lọc theo màn hình/bài học, xem trực quan 5 khối Giải phẫu Màn hình Sâu và biên dịch lại Prompt sang Tech Stack khác khi cần."
        )
    lines.extend(
        [
            "",
            "## 2. Cổng Kiểm tra Chuyển đổi",
            "",
            "- Bảo toàn 100% quy tắc RBAC server-side, Maker-Checker, Decimal cho tiền tệ và Audit Log cùng transaction.",
            "- Xác minh giao diện mới ở `1440x900` (Sáng/Tối) và `1366x768` với kiểm thử E2E cuộn 2 chiều (`E2E-001`).",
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
.anatomy-sub {
  margin: 12px 0 6px 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--primary);
}
.anatomy-kv {
  margin: 4px 0;
  font-size: 12px;
}
.anatomy-list {
  margin: 4px 0 8px 0;
  padding-left: 18px;
  font-size: 12px;
}
.table-wrap {
  width: 100%;
  overflow-x: auto;
  margin: 6px 0 10px 0;
  border: 1px solid var(--line);
  border-radius: 4px;
}
.anatomy-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.anatomy-table th, .anatomy-table td {
  padding: 6px 8px;
  text-align: left;
  border-bottom: 1px solid var(--line);
  vertical-align: top;
}
.anatomy-table thead th {
  background: var(--surface-2);
  font-weight: 600;
  white-space: nowrap;
}
.anatomy-table tbody tr:last-child td {
  border-bottom: none;
}
.quick-nav-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
}
.tab-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}
.tab-btn {
  height: 28px;
  padding: 0 10px;
  border: 1px solid var(--line);
  border-radius: 4px;
  background: var(--surface-2);
  color: var(--ink);
  font-size: 12px;
  font-family: var(--font-mono);
  cursor: pointer;
}
.tab-btn.active {
  background: var(--primary);
  border-color: var(--primary);
  color: var(--on-primary);
  font-weight: 600;
}
.screenshot-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px;
}
.screenshot-card {
  border: 1px solid var(--line);
  border-radius: 6px;
  background: var(--surface-2);
  overflow: hidden;
  cursor: pointer;
  padding: 0;
  text-align: left;
  color: var(--ink);
}
.screenshot-card:hover {
  border-color: var(--primary);
}
.screenshot-thumb {
  display: block;
  width: 100%;
  height: 140px;
  object-fit: cover;
  background: var(--bg);
}
.screenshot-caption {
  padding: 6px 8px;
  font-size: 12px;
}
.lightbox-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.72);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  z-index: 9999;
}
.lightbox-dialog {
  background: var(--surface);
  color: var(--ink);
  border: 1px solid var(--line);
  border-radius: 8px;
  max-width: 92vw;
  max-height: 90vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.lightbox-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--line);
}
.lightbox-body {
  padding: 12px;
  overflow: auto;
  text-align: center;
}
.lightbox-img {
  max-width: 100%;
  max-height: 70vh;
  border: 1px solid var(--line);
  border-radius: 4px;
}
.lightbox-meta {
  padding: 8px 14px;
  border-top: 1px solid var(--line);
  font-size: 12px;
  color: var(--ink-soft);
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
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
  var SEARCH_INDEX = ALL_ITEMS.map(function (it) {
    return [
      it.code, it.title, it.summary, it.content_md, it.prompt_core_md,
      JSON.stringify(it.business_pitfalls || []),
      JSON.stringify(it.tech_pitfalls || []),
      JSON.stringify((it.meta && it.meta.deep_anatomy) || {})
    ].join(" ").toLowerCase();
  });
  var STACK_PROFILES = Array.isArray(KB.stack_profiles) ? KB.stack_profiles : [];
  var STACK_BY_CODE = {};
  STACK_PROFILES.forEach(function (sp) { STACK_BY_CODE[sp.code] = sp; });

  var TASK_BY_DIR = {};
  ALL_ITEMS.forEach(function (it) {
    var m = it && it.meta;
    if (m && m.task_dir && m.task_files) {
      TASK_BY_DIR[String(m.task_dir)] = it;
    }
  });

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

  function joinTokens(arr, sep) {
    if (!Array.isArray(arr) || arr.length === 0) { return "—"; }
    var out = [];
    arr.forEach(function (v) {
      if (v && typeof v === "object") {
        var lbl = v.name || v.field || v.id || v.header || v.title || "";
        if (String(lbl).trim()) { out.push(String(lbl).trim()); }
      } else if (v !== undefined && v !== null && String(v).trim()) {
        out.push(String(v).trim());
      }
    });
    return out.length > 0 ? out.join(sep || ", ") : "—";
  }

  function mdCell(val) {
    if (val === undefined || val === null) { return "—"; }
    var s = String(val).replace(/\r\n/g, "\n").split("\n").join(" ").trim();
    return s ? s.replace(/\|/g, "\\|") : "—";
  }

  function hasDeepAnatomy(anatomy) {
    if (!anatomy || typeof anatomy !== "object") { return false; }
    var l = anatomy.layout_and_components;
    if (l && typeof l === "object") {
      if ((Array.isArray(l.regions) && l.regions.length) ||
          (Array.isArray(l.toolbar_groups) && l.toolbar_groups.length) ||
          (Array.isArray(l.filters) && l.filters.length) ||
          (Array.isArray(l.tabs) && l.tabs.length) ||
          (Array.isArray(l.grids) && l.grids.length) ||
          (Array.isArray(l.modals_and_drawers) && l.modals_and_drawers.length) ||
          (Array.isArray(l.form_fields) && l.form_fields.length)) {
        return true;
      }
    }
    if (Array.isArray(anatomy.interaction_matrix) && anatomy.interaction_matrix.length) { return true; }
    var c = anatomy.api_rbac_audit_contract;
    if (c && typeof c === "object") {
      if ((Array.isArray(c.menu_codes) && c.menu_codes.length) ||
          (Array.isArray(c.allowed_roles) && c.allowed_roles.length) ||
          c.write_guard ||
          (Array.isArray(c.dtos) && c.dtos.length) ||
          (Array.isArray(c.service_functions) && c.service_functions.length) ||
          (Array.isArray(c.audit_entities) && c.audit_entities.length)) {
        return true;
      }
    }
    if (Array.isArray(anatomy.database_schema) && anatomy.database_schema.length) { return true; }
    var sm = anatomy.state_machine;
    if (sm && typeof sm === "object") {
      if (sm.entity || sm.mermaid ||
          (Array.isArray(sm.states) && sm.states.length) ||
          (Array.isArray(sm.transitions) && sm.transitions.length)) {
        return true;
      }
    }
    return false;
  }

  function formatDeepAnatomyJs(anatomy) {
    if (!hasDeepAnatomy(anatomy)) { return ""; }
    var out = [
      "## 3. Giải phẫu Màn hình Sâu (Deep Screen Anatomy — Độc lập Ngôn ngữ)",
      "",
      "### 3.1 Sơ đồ Bố cục & Danh mục Component (UI Layout & Component Inventory)",
      ""
    ];
    var l = anatomy.layout_and_components || {};
    if (Array.isArray(l.regions) && l.regions.length) {
      out.push("- **Vùng bố cục (Regions)**: " + joinTokens(l.regions, ", "));
    }
    if (Array.isArray(l.toolbar_groups) && l.toolbar_groups.length) {
      var groups = l.toolbar_groups.map(function (g) {
        return Array.isArray(g) ? joinTokens(g, ", ") : String(g || "");
      }).filter(function (s) { return s && s !== "—"; });
      if (groups.length) { out.push("- **Cụm nút Toolbar**: " + groups.join(" | ")); }
    }
    if (Array.isArray(l.filters) && l.filters.length) {
      out.push("- **Bộ lọc**: " + l.filters.map(function (f) {
        return f && typeof f === "object" ? ("`" + (f.id || "") + "` (" + (f.kind || "") + " - " + (f.label || "") + ")") : String(f);
      }).join(", "));
    }
    if (Array.isArray(l.tabs) && l.tabs.length) {
      out.push("- **Tabs**: " + l.tabs.map(function (t) {
        return t && typeof t === "object" ? ("`" + (t.value || "") + "` (" + (t.label || "") + ")") : String(t);
      }).join(", "));
    }
    if (Array.isArray(l.grids) && l.grids.length) {
      out.push("- **Bảng dữ liệu (Grids)**:");
      l.grids.forEach(function (g) {
        if (g && typeof g === "object") {
          out.push("  - `" + (g.id || "grid") + "` (`" + (g.engine || "DataGrid") + "`): " + joinTokens(g.columns, ", "));
        }
      });
    }
    if (Array.isArray(l.modals_and_drawers) && l.modals_and_drawers.length) {
      out.push("- **Modals & Drawers**:");
      l.modals_and_drawers.forEach(function (m) {
        if (m && typeof m === "object") {
          out.push("  - `" + (m.id || "modal") + "` (`" + (m.kind || "Modal") + "`) \"" + (m.title || "") + "\" — Trường: " + joinTokens(m.fields, ", ") + " · Hành động: " + joinTokens(m.actions, ", "));
        }
      });
    }
    if (Array.isArray(l.form_fields) && l.form_fields.length) {
      out.push("", "| ID trường | Widget | Nhãn | Ràng buộc (Validation) |", "|---|---|---|---|");
      l.form_fields.forEach(function (f) {
        if (f && typeof f === "object") {
          out.push("| `" + mdCell(f.id) + "` | " + mdCell(f.widget) + " | " + mdCell(f.label) + " | " + mdCell(f.validation) + " |");
        }
      });
    }

    out.push("", "### 3.2 Ma trận Sự kiện & Luồng Tương tác (Trigger -> Input/State -> Service -> Outputs & Side Effects)", "");
    var mx = Array.isArray(anatomy.interaction_matrix) ? anatomy.interaction_matrix : [];
    if (mx.length) {
      out.push("| Hàm xử lý | Loại | Trigger | State | Service Call | Outputs | Side Effects |", "|---|---|---|---|---|---|---|");
      mx.forEach(function (r) {
        if (r && typeof r === "object") {
          out.push("| `" + mdCell(r.callback_fn) + "` | " + mdCell(r.kind) + " | " + mdCell(joinTokens(r.triggers)) + " | " + mdCell(joinTokens(r.states)) + " | " + mdCell(joinTokens(r.service_calls)) + " | " + mdCell(joinTokens(r.outputs)) + " | " + mdCell(joinTokens(r.side_effects)) + " |");
        }
      });
    } else {
      out.push("_Không có sự kiện tương tác khai báo._");
    }

    out.push("", "### 3.3 Hợp đồng DTO / API, Phân quyền RBAC & Audit Log", "");
    var c = anatomy.api_rbac_audit_contract || {};
    out.push("- **Menu Codes**: " + joinTokens(c.menu_codes, ", "));
    out.push("- **Vai trò được phép**: " + joinTokens(c.allowed_roles, ", "));
    out.push("- **Quy tắc khóa ghi server-side**: " + (c.write_guard || "Kiểm quyền server-side theo vai trò"));
    out.push("- **Thực thể ghi Audit Log**: " + joinTokens(c.audit_entities, ", "));
    if (Array.isArray(c.dtos)) {
      c.dtos.forEach(function (d) {
        if (d && typeof d === "object") {
          out.push("", "#### DTO `" + (d.name || "DTO") + "`" + (d.module ? " (`" + d.module + "`)" : ""), "");
          if (Array.isArray(d.fields) && d.fields.length) {
            out.push("| Trường | Kiểu | Ràng buộc |", "|---|---|---|");
            d.fields.forEach(function (f) {
              out.push("| `" + mdCell(f.name) + "` | `" + mdCell(f.type) + "` | " + mdCell(f.constraints) + " |");
            });
          }
        }
      });
    }
    if (Array.isArray(c.service_functions) && c.service_functions.length) {
      out.push("", "| Hàm Service | Module | Decorators | Ghi Audit | Thực thể Audit |", "|---|---|---|---|---|");
      c.service_functions.forEach(function (fn) {
        if (fn && typeof fn === "object") {
          out.push("| `" + mdCell(fn.name) + "` | `" + mdCell(fn.module) + "` | " + mdCell(joinTokens(fn.decorators)) + " | " + (fn.writes_audit ? "Có" : "Không") + " | " + mdCell(joinTokens(fn.audit_entities)) + " |");
        }
      });
    }

    out.push("", "### 3.4 Schema CSDL Chi tiết của Màn hình", "");
    var dbs = Array.isArray(anatomy.database_schema) ? anatomy.database_schema : [];
    if (dbs.length) {
      dbs.forEach(function (t) {
        if (!t || typeof t !== "object") { return; }
        out.push("#### Bảng `" + (t.table_name || t.name || "TABLE") + "`" + (t.domain ? " (" + t.domain + ")" : ""), "");
        if (t.description) { out.push("- **Mô tả**: " + t.description); }
        out.push("- **Primary Key**: " + joinTokens(t.primary_key, ", "));
        if (Array.isArray(t.columns) && t.columns.length) {
          out.push("", "| Cột | Kiểu | Nullable | PK/UQ/FK | Mặc định |", "|---|---|---|---|---|");
          t.columns.forEach(function (col) {
            var flags = [];
            if (col.primary_key) { flags.push("PK"); }
            if (col.unique) { flags.push("UQ"); }
            if (col.foreign_key) { flags.push("FK -> " + col.foreign_key); }
            out.push("| `" + mdCell(col.name) + "` | `" + mdCell(col.type) + "` | " + (col.nullable === false ? "NOT NULL" : "NULL") + " | " + (flags.length ? flags.join(", ") : "—") + " | " + (col.default !== undefined && col.default !== null && String(col.default).trim() ? "`" + mdCell(col.default) + "`" : "—") + " |");
          });
        }
        if (Array.isArray(t.foreign_keys) && t.foreign_keys.length) {
          out.push("- **Foreign Keys**: " + t.foreign_keys.map(function (fk) {
            return "`" + (fk.column || "") + "` -> `" + (fk.references_table || "") + "(" + (fk.references_column || "") + ")`";
          }).join(", "));
        }
        if (Array.isArray(t.indexes) && t.indexes.length) {
          out.push("- **Indexes**: " + t.indexes.map(function (ix) {
            return "`" + (ix.name || "") + "` (" + joinTokens(ix.columns, ", ") + ")";
          }).join(", "));
        }
        if (Array.isArray(t.check_constraints) && t.check_constraints.length) {
          out.push("- **Check Constraints**: " + joinTokens(t.check_constraints, ", "));
        }
        out.push("");
      });
    } else {
      out.push("_Màn hình không gắn bảng CSDL trực tiếp._");
    }

    out.push("", "### 3.5 Sơ đồ Chuyển Trạng thái (State Machine)", "");
    var sm = anatomy.state_machine || {};
    if (sm.entity) { out.push("- **Thực thể**: `" + sm.entity + "`"); }
    if (Array.isArray(sm.states) && sm.states.length) {
      out.push("- **Tập trạng thái**: " + joinTokens(sm.states, ", "));
    }
    if (Array.isArray(sm.transitions) && sm.transitions.length) {
      out.push("", "| Từ trạng thái | Sự kiện | Sang trạng thái | Điều kiện chắn (Guard) |", "|---|---|---|---|");
      sm.transitions.forEach(function (tr) {
        out.push("| `" + mdCell(tr.from_state) + "` | `" + mdCell(tr.event) + "` | `" + mdCell(tr.to_state) + "` | " + mdCell(tr.guard) + " |");
      });
    }
    var mSrc = String(sm.mermaid || "").trim();
    if (!mSrc && Array.isArray(sm.transitions) && sm.transitions.length) {
      var mLines = ["stateDiagram-v2"];
      sm.transitions.forEach(function (tr) {
        mLines.push("    " + (tr.from_state || "[*]") + " --> " + (tr.to_state || "[*]") + (tr.event ? ": " + tr.event : ""));
      });
      mSrc = mLines.join("\n");
    }
    if (mSrc) {
      if (mSrc.indexOf("stateDiagram") !== 0) { mSrc = "stateDiagram-v2\n" + mSrc; }
      out.push("", "```mermaid", mSrc, "```");
    }
    return out.join("\n");
  }

  function renderAnatomyTable(headers, rows) {
    var wrap = el("div", "table-wrap");
    var tbl = el("table", "anatomy-table");
    var thead = el("thead");
    var htr = el("tr");
    headers.forEach(function (h) { htr.appendChild(el("th", "", h)); });
    thead.appendChild(htr);
    tbl.appendChild(thead);
    var tbody = el("tbody");
    rows.forEach(function (r) {
      var tr = el("tr");
      r.forEach(function (cell) { tr.appendChild(el("td", "", cell)); });
      tbody.appendChild(tr);
    });
    tbl.appendChild(tbody);
    wrap.appendChild(tbl);
    return wrap;
  }

  function renderDeepAnatomyCard(anatomy) {
    var card = el("div", "card");
    card.appendChild(el("h3", "card-title", "Giải phẫu Màn hình Sâu (5 khối)"));

    // 3.1 Bố cục & Component
    card.appendChild(el("div", "anatomy-sub", "3.1 Sơ đồ Bố cục & Danh mục Component"));
    var l = anatomy.layout_and_components || {};
    if (Array.isArray(l.regions) && l.regions.length) {
      card.appendChild(el("div", "anatomy-kv", "Vùng bố cục: " + joinTokens(l.regions, ", ")));
    }
    if (Array.isArray(l.toolbar_groups) && l.toolbar_groups.length) {
      var grpTxt = l.toolbar_groups.map(function (g) {
        return Array.isArray(g) ? joinTokens(g, ", ") : String(g || "");
      }).filter(Boolean).join(" | ");
      card.appendChild(el("div", "anatomy-kv", "Toolbar: " + grpTxt));
    }
    if (Array.isArray(l.filters) && l.filters.length) {
      card.appendChild(el("div", "anatomy-kv", "Bộ lọc: " + l.filters.map(function (f) {
        return (f.id || "") + " (" + (f.kind || "") + ": " + (f.label || "") + ")";
      }).join(", ")));
    }
    if (Array.isArray(l.tabs) && l.tabs.length) {
      card.appendChild(el("div", "anatomy-kv", "Tabs: " + l.tabs.map(function (t) {
        return (t.value || "") + " (" + (t.label || "") + ")";
      }).join(", ")));
    }
    if (Array.isArray(l.grids) && l.grids.length) {
      var gUl = el("ul", "anatomy-list");
      l.grids.forEach(function (g) {
        gUl.appendChild(el("li", "", (g.id || "grid") + " [" + (g.engine || "DataGrid") + "]: " + joinTokens(g.columns, ", ")));
      });
      card.appendChild(gUl);
    }
    if (Array.isArray(l.modals_and_drawers) && l.modals_and_drawers.length) {
      var mUl = el("ul", "anatomy-list");
      l.modals_and_drawers.forEach(function (m) {
        mUl.appendChild(el("li", "", (m.id || "modal") + " [" + (m.kind || "Modal") + "] " + (m.title || "") + " — Trường: " + joinTokens(m.fields, ", ") + " · Nút: " + joinTokens(m.actions, ", ")));
      });
      card.appendChild(mUl);
    }
    if (Array.isArray(l.form_fields) && l.form_fields.length) {
      card.appendChild(renderAnatomyTable(
        ["ID trường", "Widget", "Nhãn", "Validation"],
        l.form_fields.map(function (f) { return [f.id || "—", f.widget || "—", f.label || "—", f.validation || "—"]; })
      ));
    }

    // 3.2 Ma trận Tương tác
    card.appendChild(el("div", "anatomy-sub", "3.2 Ma trận Sự kiện & Luồng Tương tác"));
    var mx = Array.isArray(anatomy.interaction_matrix) ? anatomy.interaction_matrix : [];
    if (mx.length) {
      card.appendChild(renderAnatomyTable(
        ["Hàm xử lý", "Loại", "Trigger", "State", "Service Call", "Outputs", "Side Effects"],
        mx.map(function (r) {
          return [
            r.callback_fn || "—",
            r.kind || "—",
            joinTokens(r.triggers),
            joinTokens(r.states),
            joinTokens(r.service_calls),
            joinTokens(r.outputs),
            joinTokens(r.side_effects)
          ];
        })
      ));
    } else {
      card.appendChild(el("div", "anatomy-kv", "Không có sự kiện tương tác khai báo."));
    }

    // 3.3 Hợp đồng DTO / RBAC / Audit
    card.appendChild(el("div", "anatomy-sub", "3.3 Hợp đồng DTO / API, Phân quyền RBAC & Audit Log"));
    var c = anatomy.api_rbac_audit_contract || {};
    card.appendChild(el("div", "anatomy-kv", "Menu Codes: " + joinTokens(c.menu_codes) + " · Vai trò: " + joinTokens(c.allowed_roles)));
    if (c.write_guard) { card.appendChild(el("div", "anatomy-kv", "Write Guard: " + c.write_guard)); }
    card.appendChild(el("div", "anatomy-kv", "Audit Entities: " + joinTokens(c.audit_entities)));
    if (Array.isArray(c.dtos)) {
      c.dtos.forEach(function (d) {
        card.appendChild(el("div", "anatomy-kv mono", "DTO " + (d.name || "") + (d.module ? " (" + d.module + ")" : "")));
        if (Array.isArray(d.fields) && d.fields.length) {
          card.appendChild(renderAnatomyTable(
            ["Trường", "Kiểu", "Ràng buộc"],
            d.fields.map(function (f) { return [f.name || "—", f.type || "—", f.constraints || "—"]; })
          ));
        }
      });
    }
    if (Array.isArray(c.service_functions) && c.service_functions.length) {
      card.appendChild(renderAnatomyTable(
        ["Hàm Service", "Module", "Decorators", "Ghi Audit", "Thực thể Audit"],
        c.service_functions.map(function (fn) {
          return [fn.name || "—", fn.module || "—", joinTokens(fn.decorators), fn.writes_audit ? "Có" : "Không", joinTokens(fn.audit_entities)];
        })
      ));
    }

    // 3.4 Schema CSDL Chi tiết
    card.appendChild(el("div", "anatomy-sub", "3.4 Schema CSDL Chi tiết"));
    var dbs = Array.isArray(anatomy.database_schema) ? anatomy.database_schema : [];
    if (dbs.length) {
      dbs.forEach(function (t) {
        card.appendChild(el("div", "anatomy-kv mono", "Bảng " + (t.table_name || t.name || "") + (t.domain ? " (" + t.domain + ")" : "") + " · PK: " + joinTokens(t.primary_key)));
        if (t.description) { card.appendChild(el("div", "anatomy-kv", t.description)); }
        if (Array.isArray(t.columns) && t.columns.length) {
          card.appendChild(renderAnatomyTable(
            ["Cột", "Kiểu", "Nullable", "PK/UQ/FK", "Mặc định"],
            t.columns.map(function (col) {
              var flags = [];
              if (col.primary_key) { flags.push("PK"); }
              if (col.unique) { flags.push("UQ"); }
              if (col.foreign_key) { flags.push("FK -> " + col.foreign_key); }
              return [
                col.name || "—",
                col.type || "—",
                col.nullable === false ? "NOT NULL" : "NULL",
                flags.length ? flags.join(", ") : "—",
                col.default !== undefined && col.default !== null && String(col.default).trim() ? String(col.default) : "—"
              ];
            })
          ));
        }
      });
    } else {
      card.appendChild(el("div", "anatomy-kv", "Không gắn bảng CSDL trực tiếp."));
    }

    // 3.5 State Machine & Mermaid
    card.appendChild(el("div", "anatomy-sub", "3.5 State Machine & Mermaid"));
    var sm = anatomy.state_machine || {};
    if (sm.entity || (Array.isArray(sm.states) && sm.states.length)) {
      card.appendChild(el("div", "anatomy-kv", "Thực thể: " + (sm.entity || "—") + " · Trạng thái: " + joinTokens(sm.states)));
    }
    if (Array.isArray(sm.transitions) && sm.transitions.length) {
      card.appendChild(renderAnatomyTable(
        ["Từ trạng thái", "Sự kiện", "Sang trạng thái", "Điều kiện chắn (Guard)"],
        sm.transitions.map(function (tr) {
          return [tr.from_state || "—", tr.event || "—", tr.to_state || "—", tr.guard || "—"];
        })
      ));
    }
    var mSrc = String(sm.mermaid || "").trim();
    if (!mSrc && Array.isArray(sm.transitions) && sm.transitions.length) {
      var mLines = ["stateDiagram-v2"];
      sm.transitions.forEach(function (tr) {
        mLines.push("    " + (tr.from_state || "[*]") + " --> " + (tr.to_state || "[*]") + (tr.event ? ": " + tr.event : ""));
      });
      mSrc = mLines.join("\n");
    }
    if (mSrc) {
      card.appendChild(el("pre", "code-block", mSrc));
    }

    return card;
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
    var anatomyMd = formatDeepAnatomyJs(item.meta && item.meta.deep_anatomy);
    if (anatomyMd) {
      lines.push("", substituteVars(anatomyMd, vars));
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
      "3. Đủ 4 trạng thái giao diện (Sáng/Tối), E2E full-action (requestAnimationFrame < 1500 ms) và kiểm chứng cuộn 2 chiều E2E-001 ở 1440x900 & 1366x768."
    );
    return lines.join("\n");
  }

  function isTaskArtifactItem(it) {
    if (!it || typeof it !== "object") { return false; }
    if (String(it.archetype_code || "").toUpperCase() === "TASK_ARTIFACT") { return true; }
    var m = it.meta || {};
    return String(m.artifact_kind || "").toUpperCase() === "TASK_ARTIFACT";
  }

  function populateDynamicFilters() {
    var cats = {};
    var projs = {};
    var hasTaskArtifacts = false;
    ALL_ITEMS.forEach(function (it) {
      if (isTaskArtifactItem(it)) {
        hasTaskArtifacts = true;
      } else if (it.category) {
        cats[it.category] = true;
      }
      if (it.project_code) { projs[it.project_code] = true; }
    });
    if (hasTaskArtifacts) {
      cats["TASK_ARTIFACT"] = true;
    }
    Object.keys(cats).sort().forEach(function (c) {
      var lbl = c === "TASK_ARTIFACT" ? "Hồ sơ Task (TASK_ARTIFACT)" : c;
      var opt = el("option", "", lbl);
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
    var matched = [];
    for (var i = 0; i < ALL_ITEMS.length; i++) {
      var it = ALL_ITEMS[i];
      if (state.tier && String(it.scope_tier || "") !== state.tier) { continue; }
      if (state.category) {
        if (state.category === "TASK_ARTIFACT") {
          if (!isTaskArtifactItem(it) && String(it.category || "") !== "TASK_ARTIFACT") { continue; }
        } else {
          if (isTaskArtifactItem(it) || String(it.category || "") !== state.category) { continue; }
        }
      }
      if (state.project && String(it.project_code || "") !== state.project) { continue; }
      if (q && SEARCH_INDEX[i].indexOf(q) === -1) { continue; }
      matched.push(it);
    }
    return matched;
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

  function isSafeRelPath(raw) {
    if (typeof raw !== "string") { return false; }
    var s = raw.trim();
    if (!s || s.indexOf("..") !== -1 || s.indexOf("\\") !== -1) { return false; }
    var lower = s.toLowerCase();
    if (lower.indexOf("http:") === 0 || lower.indexOf("https:") === 0 || lower.indexOf("javascript:") === 0 || lower.indexOf("data:") === 0) {
      return false;
    }
    return true;
  }

  function findProjectQuickDocs(item) {
    var proj = String(item.project_code || "").toUpperCase();
    if (!proj) { return []; }
    var found = { PRD: null, SPECS: null, DESIGN_SYSTEM: null, PROMPT: null };
    ALL_ITEMS.forEach(function (it) {
      if (!it || String(it.project_code || "").toUpperCase() !== proj || it.code === item.code) { return; }
      var m = it.meta || {};
      if (isTaskArtifactItem(it)) { return; }
      var role = String(m.doc_role || "").toUpperCase();
      var cat = String(it.category || "").toUpperCase();
      var codeUpper = String(it.code || "").toUpperCase();
      var docPath = String(m.doc_path || it.source_ref || "").replace(/\\/g, "/");
      if (!found.PRD && (role === "PRD" || codeUpper.indexOf("_PRD") !== -1)) {
        found.PRD = it;
      } else if (!found.SPECS && (role === "SPEC" || codeUpper.indexOf("DOC_SPEC_") === 0 || docPath.indexOf("docs/specs/") === 0)) {
        found.SPECS = it;
      } else if (!found.DESIGN_SYSTEM && (role === "DESIGN_SYSTEM" || cat === "DESIGN_SYSTEM")) {
        found.DESIGN_SYSTEM = it;
      } else if (!found.PROMPT && (role === "PROMPT" || cat === "PROMPT_TEMPLATE")) {
        found.PROMPT = it;
      }
    });
    var out = [];
    if (found.PRD) { out.push({ label: "PRD", item: found.PRD }); }
    if (found.SPECS) { out.push({ label: "Specs", item: found.SPECS }); }
    if (found.DESIGN_SYSTEM) { out.push({ label: "DESIGN_SYSTEM", item: found.DESIGN_SYSTEM }); }
    if (found.PROMPT) { out.push({ label: "Prompt", item: found.PROMPT }); }
    return out;
  }

  function jumpToItem(targetItem) {
    if (!targetItem) { return; }
    state.search = "";
    state.tier = "";
    state.category = "";
    if (state.project && String(targetItem.project_code || "") !== state.project) {
      state.project = "";
      elProj.value = "";
    }
    elSearch.value = "";
    elTier.value = "";
    elCat.value = "";
    var list = getFilteredItems();
    var idx = list.indexOf(targetItem);
    state.selectedIndex = idx >= 0 ? idx : 0;
    render();
  }

  function renderTaskArtifactsCard(item) {
    var meta = item.meta || {};
    var entries = [];
    if (meta.task_files && typeof meta.task_files === "object") {
      entries.push({
        task_dir: String(meta.task_dir || item.code || "task"),
        title: String(item.title || ""),
        task_files: meta.task_files
      });
    } else if (Array.isArray(meta.related_tasks) && meta.related_tasks.length > 0) {
      meta.related_tasks.forEach(function (rt) {
        if (!rt) { return; }
        var tDir = typeof rt === "object" ? String(rt.task_dir || "") : String(rt || "");
        if (!tDir) { return; }
        var taskObj = TASK_BY_DIR[tDir];
        entries.push({
          task_dir: tDir,
          title: (typeof rt === "object" && rt.title) ? String(rt.title) : (taskObj ? String(taskObj.title || "") : ""),
          task_files: taskObj && taskObj.meta ? (taskObj.meta.task_files || null) : null
        });
      });
    }
    if (entries.length === 0) { return null; }

    var card = el("div", "card");
    card.appendChild(el("h3", "card-title", "Hồ sơ Task liên quan (" + entries.length + ")"));

    var activeTaskIdx = 0;
    var activeFileKey = "task_md";
    var fileTabs = [
      { key: "task_md", label: "task.md" },
      { key: "plan_md", label: "plan.md" },
      { key: "decisions_md", label: "decisions.md" },
      { key: "checklist_md", label: "checklist.md" }
    ];

    var taskBar = el("div", "tab-bar");
    var fileBar = el("div", "tab-bar");
    var pre = el("pre", "code-block", "");

    function refreshTaskView() {
      clearNode(taskBar);
      clearNode(fileBar);
      entries.forEach(function (ent, idx) {
        var lbl = ent.task_dir + (ent.title ? " — " + ent.title : "");
        var btn = el("button", "tab-btn" + (idx === activeTaskIdx ? " active" : ""), lbl);
        btn.type = "button";
        btn.addEventListener("click", function () {
          activeTaskIdx = idx;
          refreshTaskView();
        });
        taskBar.appendChild(btn);
      });
      var cur = entries[activeTaskIdx];
      fileTabs.forEach(function (ft) {
        var fBtn = el("button", "tab-btn" + (ft.key === activeFileKey ? " active" : ""), ft.label);
        fBtn.type = "button";
        fBtn.addEventListener("click", function () {
          activeFileKey = ft.key;
          refreshTaskView();
        });
        fileBar.appendChild(fBtn);
      });
      if (cur && cur.task_files) {
        var txt = String(cur.task_files[activeFileKey] || "").trim();
        pre.textContent = txt || "Tệp này chưa có nội dung trong hồ sơ task.";
      } else {
        pre.textContent = "Hồ sơ task chưa được nhúng trong gói hiện tại (chọn chế độ SYSTEM_BLUEPRINT để xem đầy đủ).";
      }
    }

    refreshTaskView();
    card.appendChild(taskBar);
    card.appendChild(fileBar);
    card.appendChild(pre);
    return card;
  }

  function openLightbox(shots, startIdx) {
    var curIdx = startIdx || 0;
    var backdrop = el("div", "lightbox-backdrop");
    var dialog = el("div", "lightbox-dialog");
    var head = el("div", "lightbox-head");
    var titleEl = el("strong", "", "");
    var closeBtn = el("button", "btn", "Đóng");
    closeBtn.type = "button";
    head.appendChild(titleEl);
    head.appendChild(closeBtn);

    var body = el("div", "lightbox-body");
    var img = el("img", "lightbox-img");
    body.appendChild(img);

    var foot = el("div", "lightbox-meta");
    var metaText = el("span", "", "");
    var navBox = el("div", "row-meta");
    var prevBtn = el("button", "btn", "Trước");
    prevBtn.type = "button";
    var nextBtn = el("button", "btn", "Tiếp");
    nextBtn.type = "button";
    navBox.appendChild(prevBtn);
    navBox.appendChild(nextBtn);
    foot.appendChild(metaText);
    foot.appendChild(navBox);

    dialog.appendChild(head);
    dialog.appendChild(body);
    dialog.appendChild(foot);
    backdrop.appendChild(dialog);

    function syncShot() {
      var s = shots[curIdx];
      var rel = String(s.rel_path || "").replace(/^\/+/, "");
      titleEl.textContent = String(s.title || s.filename || rel);
      img.src = "screenshots/" + rel;
      img.alt = titleEl.textContent;
      var parts = [];
      if (s.kind) { parts.push(String(s.kind)); }
      if (s.viewport) { parts.push(String(s.viewport)); }
      if (s.theme) { parts.push(String(s.theme)); }
      if (s.caption) { parts.push(String(s.caption)); }
      metaText.textContent = (curIdx + 1) + "/" + shots.length + (parts.length ? " · " + parts.join(" · ") : "");
      prevBtn.disabled = shots.length <= 1;
      nextBtn.disabled = shots.length <= 1;
    }

    function cleanup() {
      document.removeEventListener("keydown", onKey);
      if (backdrop.parentNode) { backdrop.parentNode.removeChild(backdrop); }
    }
    function onKey(ev) {
      if (ev.key === "Escape") { cleanup(); }
      else if (ev.key === "ArrowLeft" && shots.length > 1) { curIdx = (curIdx - 1 + shots.length) % shots.length; syncShot(); }
      else if (ev.key === "ArrowRight" && shots.length > 1) { curIdx = (curIdx + 1) % shots.length; syncShot(); }
    }

    closeBtn.addEventListener("click", cleanup);
    backdrop.addEventListener("click", function (ev) { if (ev.target === backdrop) { cleanup(); } });
    prevBtn.addEventListener("click", function () { curIdx = (curIdx - 1 + shots.length) % shots.length; syncShot(); });
    nextBtn.addEventListener("click", function () { curIdx = (curIdx + 1) % shots.length; syncShot(); });
    document.addEventListener("keydown", onKey);

    syncShot();
    document.body.appendChild(backdrop);
  }

  function renderScreenshotsCard(item) {
    var rawShots = (item.meta && Array.isArray(item.meta.screenshots)) ? item.meta.screenshots : [];
    var validShots = rawShots.filter(function (s) {
      return s && typeof s === "object" && isSafeRelPath(s.rel_path);
    });
    if (validShots.length === 0) { return null; }

    var card = el("div", "card");
    card.appendChild(el("h3", "card-title", "Ảnh chụp màn hình (" + validShots.length + ")"));
    var grid = el("div", "screenshot-grid");
    validShots.forEach(function (s, idx) {
      var rel = String(s.rel_path || "").replace(/^\/+/, "");
      var btn = el("button", "screenshot-card");
      btn.type = "button";
      var img = el("img", "screenshot-thumb");
      img.loading = "lazy";
      img.src = "screenshots/" + rel;
      img.alt = String(s.title || s.filename || rel);
      btn.appendChild(img);
      var cap = el("div", "screenshot-caption");
      cap.appendChild(el("div", "row-title", String(s.title || s.filename || rel)));
      if (s.kind || s.viewport) {
        cap.appendChild(el("div", "row-meta", [s.kind, s.viewport].filter(Boolean).join(" · ")));
      }
      btn.appendChild(cap);
      btn.addEventListener("click", function () { openLightbox(validShots, idx); });
      grid.appendChild(btn);
    });
    card.appendChild(grid);
    return card;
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
    metaRow.appendChild(el("span", "badge badge-ok", isTaskArtifactItem(item) ? "TASK_ARTIFACT" : (item.category || "")));
    metaRow.appendChild(el("span", "badge badge-warn", item.project_code || "GLOBAL"));
    headCard.appendChild(metaRow);
    var quickDocs = findProjectQuickDocs(item);
    if (quickDocs.length > 0) {
      var quickBar = el("div", "quick-nav-bar");
      quickBar.appendChild(el("span", "row-meta", "Nhảy nhanh cùng dự án:"));
      quickDocs.forEach(function (qd) {
        var qBtn = el("button", "btn", qd.label);
        qBtn.type = "button";
        qBtn.addEventListener("click", function () { jumpToItem(qd.item); });
        quickBar.appendChild(qBtn);
      });
      headCard.appendChild(quickBar);
    }
    if (item.summary) {
      var p = el("p", "", item.summary);
      p.style.margin = "8px 0 0 0";
      headCard.appendChild(p);
    }
    elDetail.appendChild(headCard);

    var taskCard = renderTaskArtifactsCard(item);
    if (taskCard) {
      elDetail.appendChild(taskCard);
    }

    var shotCard = renderScreenshotsCard(item);
    if (shotCard) {
      elDetail.appendChild(shotCard);
    }

    var anatomyData = item.meta && item.meta.deep_anatomy;
    if (hasDeepAnatomy(anatomyData)) {
      elDetail.appendChild(renderDeepAnatomyCard(anatomyData));
    }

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
      meta.appendChild(el("span", "", isTaskArtifactItem(it) ? "TASK_ARTIFACT" : (it.category || "")));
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


def _safe_task_dir(raw_dir: Any) -> str:
    """Chuẩn hóa tên thư mục task, chặn path traversal và ký tự điều khiển."""
    cleaned = str(raw_dir or "").strip()
    if not cleaned or "\x00" in cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        return ""
    if cleaned in {".", ".."} or cleaned.startswith("."):
        return ""
    return cleaned


def _write_system_blueprint_task_artifacts(
    files: dict[str, str],
    items: Sequence[Mapping[str, Any]],
) -> None:
    """Ghi mỗi hồ sơ task duy nhất 1 lần vào `task-artifacts/<task_dir>/{task,plan,decisions,checklist}.md`."""
    seen_dirs: set[str] = set()
    file_pairs = (
        ("task_md", "task.md"),
        ("plan_md", "plan.md"),
        ("decisions_md", "decisions.md"),
        ("checklist_md", "checklist.md"),
    )
    for item in items:
        if not is_task_artifact(item):
            continue
        meta = _as_mapping(item.get("meta"))
        task_dir = _safe_task_dir(meta.get("task_dir"))
        if not task_dir or task_dir in seen_dirs:
            continue
        seen_dirs.add(task_dir)

        raw_files = _as_mapping(meta.get("task_files"))
        for key, fname in file_pairs:
            raw_text = str(raw_files.get(key) or "")
            if key == "task_md" and not raw_text.strip():
                raw_text = str(item.get("content_md") or "")
            if not raw_text.strip():
                continue
            sanitized = sanitize_blueprint_text(raw_text).strip()
            if sanitized:
                _put_unique_file(files, f"task-artifacts/{task_dir}/{fname}", sanitized + "\n")


def _collect_system_blueprint_screenshots(
    screen_blueprints: Sequence[Mapping[str, Any]],
    *,
    repo_root: Path,
) -> dict[str, bytes]:
    """Đọc PNG nhị phân an toàn từ `docs/ai-playbook/screenshots/` theo `meta['screenshots']`."""
    screenshots_dir = repo_root / "docs" / "ai-playbook" / "screenshots"
    if not screenshots_dir.is_dir():
        return {}
    screenshots_root = screenshots_dir.resolve()
    binary_files: dict[str, bytes] = {}

    for item in screen_blueprints:
        meta = _as_mapping(item.get("meta"))
        raw_shots = meta.get("screenshots")
        if not isinstance(raw_shots, Sequence) or isinstance(raw_shots, (str, bytes)):
            continue
        for shot in raw_shots:
            rel_raw = (
                shot.get("rel_path")
                if isinstance(shot, Mapping)
                else (shot if isinstance(shot, str) else None)
            )
            if not isinstance(rel_raw, str):
                continue
            rel_clean = rel_raw.strip().lstrip("/")
            if not rel_clean or "\x00" in rel_clean or "\\" in rel_clean or ".." in rel_clean:
                continue
            rel_obj = Path(rel_clean)
            if rel_obj.is_absolute() or ".." in rel_obj.parts:
                continue
            resolved = (screenshots_root / rel_obj).resolve()
            try:
                resolved.relative_to(screenshots_root)
            except ValueError:
                continue
            if not resolved.is_file() or resolved.suffix.lower() != ".png":
                continue
            zip_rel = _normalize_zip_path(f"screenshots/{rel_obj.as_posix()}")
            if zip_rel not in binary_files:
                binary_files[zip_rel] = resolved.read_bytes()

    return binary_files


def _append_blueprint_cross_links(
    prompt_md: str,
    item: Mapping[str, Any],
    *,
    files: Mapping[str, str],
    binary_files: Mapping[str, bytes],
) -> str:
    """Bổ sung liên kết tương đối tới `task-artifacts/`, `docs/PRD.md`, `docs/DESIGN_SYSTEM.md` và `screenshots/`."""
    meta = _as_mapping(item.get("meta"))
    lines: list[str] = ["## Tài liệu Liên kết & Ảnh Màn hình (System Blueprint)", ""]

    doc_links: list[str] = []
    if "docs/PRD.md" in files:
        doc_links.append("[PRD](../docs/PRD.md)")
    if "docs/DESIGN_SYSTEM.md" in files:
        doc_links.append("[DESIGN_SYSTEM](../docs/DESIGN_SYSTEM.md)")
    if doc_links:
        lines.append(f"- **Tài liệu Hệ thống**: {' · '.join(doc_links)}")

    raw_tasks = meta.get("related_tasks")
    task_lines: list[str] = []
    if isinstance(raw_tasks, Sequence) and not isinstance(raw_tasks, (str, bytes)):
        seen_dirs: set[str] = set()
        for entry in raw_tasks:
            task_dir = _safe_task_dir(
                entry.get("task_dir") if isinstance(entry, Mapping) else entry
            )
            if not task_dir or task_dir in seen_dirs:
                continue
            seen_dirs.add(task_dir)
            links: list[str] = []
            for fname in ("task.md", "plan.md", "decisions.md", "checklist.md"):
                if f"task-artifacts/{task_dir}/{fname}" in files:
                    links.append(f"[{fname}](../task-artifacts/{task_dir}/{fname})")
            if links:
                title = (
                    str(entry.get("title") or "").strip()
                    if isinstance(entry, Mapping)
                    else ""
                )
                label = f"`{task_dir}` ({title})" if title else f"`{task_dir}`"
                task_lines.append(f"  - {label}: {' · '.join(links)}")
    if task_lines:
        lines.append("- **Hồ sơ Task liên quan**:")
        lines.extend(task_lines)

    raw_shots = meta.get("screenshots")
    shot_lines: list[str] = []
    if isinstance(raw_shots, Sequence) and not isinstance(raw_shots, (str, bytes)):
        seen_shots: set[str] = set()
        for shot in raw_shots:
            rel_raw = (
                shot.get("rel_path")
                if isinstance(shot, Mapping)
                else (shot if isinstance(shot, str) else None)
            )
            if not isinstance(rel_raw, str):
                continue
            rel_clean = rel_raw.strip().lstrip("/")
            if (
                not rel_clean
                or "\x00" in rel_clean
                or "\\" in rel_clean
                or ".." in rel_clean
                or rel_clean in seen_shots
            ):
                continue
            zip_rel = _normalize_zip_path(f"screenshots/{rel_clean}")
            if zip_rel not in binary_files:
                continue
            seen_shots.add(rel_clean)
            title = (
                str(shot.get("title") or shot.get("filename") or rel_clean).strip()
                if isinstance(shot, Mapping)
                else rel_clean
            )
            safe_alt = title.replace("[", "(").replace("]", ")")
            shot_lines.append(f"  - ![{safe_alt}](../{zip_rel})")
    if shot_lines:
        lines.append("- **Ảnh chụp màn hình**:")
        lines.extend(shot_lines)

    if len(lines) <= 2:
        return prompt_md
    return prompt_md.rstrip() + "\n\n" + "\n".join(lines).rstrip() + "\n"


def _compile_starter_kit_internal(
    items: Sequence[Mapping[str, Any]],
    projects: Sequence[Mapping[str, Any]],
    options: Mapping[str, Any] | None = None,
) -> tuple[dict[str, str], dict[str, bytes], list[dict[str, Any]], list[str], str, str, str]:
    """Biên dịch cây tệp ảo kèm metadata đã lọc cho 2 chế độ `NEW_PROJECT` & `SYSTEM_BLUEPRINT`."""
    opts: Mapping[str, Any] = options if options is not None else {}
    export_mode = _resolve_export_mode(opts)
    project_name = str(opts.get("project_name") or "NewProject").strip() or "NewProject"
    target_stack = str(opts.get("target_stack") or DEFAULT_STACK_CODE).strip() or DEFAULT_STACK_CODE
    raw_db_dialect = str(opts.get("db_dialect") or "").strip()
    db_dialect = raw_db_dialect or str(get_stack_profile(target_stack).get("database_default") or "")
    ai_targets = _resolve_ai_targets(opts.get("ai_targets"))
    include_explorer_html = bool(opts.get("include_explorer_html", True))
    include_scaffold = bool(opts.get("include_scaffold", True))
    include_task_artifacts = (
        True if opts.get("include_task_artifacts") is None else bool(opts.get("include_task_artifacts"))
    )
    include_screenshots = (
        True if opts.get("include_screenshots") is None else bool(opts.get("include_screenshots"))
    )
    exported_at = str(
        opts.get("exported_at") or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    raw_repo_root = opts.get("repo_root")
    repo_root = Path(str(raw_repo_root)) if raw_repo_root else DEFAULT_REPO_ROOT
    schema_manifest = (
        opts.get("schema_manifest")
        if isinstance(opts.get("schema_manifest"), Mapping)
        else None
    )

    filtered_items = [
        _sanitize_item_for_export(it)
        for it in filter_items_for_export(items, opts)
    ]
    files: dict[str, str] = {}
    binary_files: dict[str, bytes] = {}

    screen_blueprints = [
        it
        for it in filtered_items
        if str(it.get("category") or "").strip().upper() == "SCREEN_BLUEPRINT"
    ]
    blueprint_count = len(screen_blueprints)

    _manifest_obj, _manifest_tables, total_tables, total_columns = _load_schema_manifest_and_counts(
        repo_root=repo_root,
        schema_manifest=schema_manifest,
    )

    attach_task_artifacts = export_mode == "SYSTEM_BLUEPRINT" and include_task_artifacts
    attach_screenshots = export_mode == "SYSTEM_BLUEPRINT" and include_screenshots

    if attach_screenshots:
        binary_files.update(
            _collect_system_blueprint_screenshots(screen_blueprints, repo_root=repo_root)
        )

    # Đảm bảo không để lọt đường dẫn ảnh gãy (ERR_FILE_NOT_FOUND) vào kb-explorer.html,
    # kb-bundle.json và screen-blueprints/*.md khi gói xuất không đính kèm screenshots
    # hoặc khi mục chứa ảnh không tồn tại / path traversal.
    for item_copy in filtered_items:
        meta_obj = item_copy.get("meta")
        if not isinstance(meta_obj, dict):
            continue
        if not attach_screenshots:
            if "screenshots" in meta_obj:
                meta_obj["screenshots"] = []
        elif isinstance(meta_obj.get("screenshots"), Sequence) and not isinstance(
            meta_obj.get("screenshots"), (str, bytes)
        ):
            bundled_shots: list[Any] = []
            for shot in meta_obj["screenshots"]:
                rel_raw = (
                    shot.get("rel_path")
                    if isinstance(shot, Mapping)
                    else (shot if isinstance(shot, str) else None)
                )
                if not isinstance(rel_raw, str):
                    continue
                rel_clean = rel_raw.strip().lstrip("/")
                if (
                    not rel_clean
                    or "\x00" in rel_clean
                    or "\\" in rel_clean
                    or ".." in rel_clean
                ):
                    continue
                try:
                    zip_rel = _normalize_zip_path(f"screenshots/{rel_clean}")
                except ValueError:
                    continue
                if zip_rel in binary_files:
                    bundled_shots.append(shot)
            meta_obj["screenshots"] = bundled_shots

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
                    export_mode=export_mode,
                    db_dialect=db_dialect,
                    table_count=total_tables,
                    blueprint_count=blueprint_count,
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
                    export_mode=export_mode,
                    db_dialect=db_dialect,
                    table_count=total_tables,
                    blueprint_count=blueprint_count,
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
                    export_mode=export_mode,
                    db_dialect=db_dialect,
                    table_count=total_tables,
                    blueprint_count=blueprint_count,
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

    # 2. Tài liệu theo chế độ đóng gói (`NEW_PROJECT` vs `SYSTEM_BLUEPRINT`)
    if include_scaffold:
        if export_mode == "SYSTEM_BLUEPRINT":
            for path, content in _build_system_blueprint_docs(
                items=filtered_items,
                repo_root=repo_root,
            ).items():
                _put_unique_file(files, path, content)
            _put_unique_file(
                files,
                "system-blueprint/DATABASE_SCHEMA.md",
                build_database_schema_blueprint_md(
                    repo_root=repo_root,
                    schema_manifest=_manifest_obj,
                    target_stack=target_stack,
                    db_dialect=db_dialect,
                ),
            )
            _put_unique_file(
                files,
                "system-blueprint/SCREEN_INTERACTION_MAP.md",
                build_screen_interaction_map_md(
                    screen_blueprints,
                    target_stack=target_stack,
                    project_name=project_name,
                ),
            )
        else:
            for path, content in _build_new_project_scaffold_files(
                project_name=project_name,
                target_stack=target_stack,
                db_dialect=raw_db_dialect,
                repo_root=repo_root,
            ).items():
                _put_unique_file(files, path, content)

    # 3. Hồ sơ màn hình tham chiếu (`screen-blueprints/<CODE>.md`) kèm 5 khối Deep Screen Anatomy
    if attach_task_artifacts:
        _write_system_blueprint_task_artifacts(files, filtered_items)

    blueprint_vars: dict[str, str] = {"project_name": project_name}
    if raw_db_dialect:
        blueprint_vars["db_dialect"] = raw_db_dialect
    for idx_bp, item in enumerate(screen_blueprints, start=1):
        safe_code = _safe_filename_code(str(item.get("code") or f"SCREEN_{idx_bp}"))
        item_for_prompt: Mapping[str, Any] = item
        if not attach_task_artifacts and isinstance(item.get("meta"), Mapping) and item["meta"].get("related_tasks"):
            cloned_bp = dict(item)
            cloned_meta = dict(item["meta"])
            cloned_meta["related_tasks"] = []
            cloned_bp["meta"] = cloned_meta
            item_for_prompt = cloned_bp
        compiled_bp = compile_prompt(
            item_for_prompt,
            target_stack=target_stack,
            variables=blueprint_vars,
            include_business_pitfalls=True,
            include_tech_pitfalls=True,
        )
        bp_md = compiled_bp["prompt_md"]
        if export_mode == "SYSTEM_BLUEPRINT":
            bp_md = _append_blueprint_cross_links(
                bp_md,
                item_for_prompt,
                files=files,
                binary_files=binary_files,
            )
        _put_unique_file(files, f"screen-blueprints/{safe_code}.md", bp_md)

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
        "export_mode": export_mode,
        "source_project": source_project,
        "project_name": project_name,
        "target_stack": target_stack,
        "db_dialect": db_dialect,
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

    # 6. Hướng dẫn sử dụng theo từng chế độ
    if export_mode == "SYSTEM_BLUEPRINT":
        _put_unique_file(
            files,
            "README_SYSTEM_BLUEPRINT.md",
            _build_system_blueprint_readme(
                project_name=project_name,
                target_stack=target_stack,
                db_dialect=db_dialect,
                ai_targets=ai_targets,
                item_count=len(filtered_items),
                blueprint_count=blueprint_count,
                include_explorer_html=include_explorer_html,
                table_count=total_tables,
                column_count=total_columns,
            ),
        )
    else:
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

    return files, binary_files, filtered_items, ai_targets, project_name, target_stack, export_mode


def compile_starter_kit_files(
    items: Sequence[Mapping[str, Any]],
    projects: Sequence[Mapping[str, Any]],
    options: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """Biên dịch toàn bộ cây tệp ảo (`path -> utf-8 content`) cho Gói Starter Kit / System Blueprint."""
    files, _binary_files, _filtered, _targets, _project_name, _target_stack, _mode = (
        _compile_starter_kit_internal(items, projects, options)
    )
    return files


def build_starter_kit_zip_bytes(
    items: Sequence[Mapping[str, Any]],
    projects: Sequence[Mapping[str, Any]],
    options: Mapping[str, Any] | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Nén toàn bộ Gói Starter Kit / System Blueprint thành bytes `.zip` xác định trong bộ nhớ."""
    files, binary_files, filtered_items, ai_targets, project_name, target_stack, export_mode = (
        _compile_starter_kit_internal(items, projects, options)
    )
    sorted_paths = sorted(set(files.keys()) | set(binary_files.keys()))

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_path in sorted_paths:
            info = zipfile.ZipInfo(filename=rel_path, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            if rel_path in binary_files:
                zf.writestr(info, binary_files[rel_path])
            else:
                zf.writestr(info, files[rel_path].encode("utf-8"))

    zip_bytes = buf.getvalue()
    manifest: dict[str, Any] = {
        "export_mode": export_mode,
        "file_count": len(sorted_paths),
        "byte_size": len(zip_bytes),
        "ai_targets": ai_targets,
        "item_count": len(filtered_items),
        "files": sorted_paths,
        "project_name": project_name,
        "target_stack": target_stack,
    }
    return zip_bytes, manifest
