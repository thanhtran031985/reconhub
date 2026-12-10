"""Pure-Python AST & Markdown Introspector cho AI Engineering Playbook (Task 999).

Module thuần đọc mã nguồn tĩnh bằng `ast`, `pathlib`, `fnmatch` và bộ tách YAML
frontmatter an toàn (không import Dash, không SQLAlchemy, không `eval`).
"""

from __future__ import annotations

import ast
import fnmatch
import re
from pathlib import Path
from typing import Any

try:
    import yaml as _yaml
except ImportError:  # pragma: no cover - fallback thuần khi thiếu PyYAML
    _yaml = None

AUTH_UTILITY_MODULES: frozenset[str] = frozenset(
    {
        "login",
        "forgot_password",
        "reset_password",
        "forbidden",
        "suspended",
        "sso_flow",
        "dev_gallery",
    }
)

UNIVERSAL_LESSON_IDS: frozenset[str] = frozenset(
    {
        "API-001",
        "SEC-001",
        "UI-007",
        "UI-013",
        "UI-014",
    }
)

DASH_STACK_TECHS: frozenset[str] = frozenset(
    {
        "dash",
        "dash-mantine-components",
        "tabulator",
        "dash-ag-grid",
        "css",
    }
)

DB_STACK_TECHS: frozenset[str] = frozenset(
    {
        "sqlalchemy",
        "alembic",
        "sqlite",
        "oracle",
    }
)

RULE_STACK_CLASSIFICATION: dict[str, tuple[str, str | None]] = {
    "security": ("UNIVERSAL", None),
    "ui-dash": ("STACK_PACK", "python-dash-mantine"),
    "database": ("STACK_PACK", "sqlalchemy-sqlite-oracle"),
    "engine": ("STACK_PACK", "python-polars-engine"),
}

_HEADING_RE = re.compile(r"^#{1,6}\s+")


def _to_posix(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _strip_quotes(val: str) -> str:
    text = val.strip()
    if len(text) >= 2 and ((text[0] == '"' and text[-1] == '"') or (text[0] == "'" and text[-1] == "'")):
        return text[1:-1]
    return text


def _parse_simple_yaml_fallback(raw_yaml: str) -> dict[str, Any]:
    """Bộ phân tích YAML frontmatter đơn giản không dùng eval cho file có dấu `:` không ngoặc kép."""
    result: dict[str, Any] = {}
    current_key: str | None = None
    current_subkey: str | None = None

    for raw_line in raw_yaml.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        stripped = raw_line.strip()

        if indent == 0:
            current_subkey = None
            if ":" in stripped:
                key, _, rest = stripped.partition(":")
                key = key.strip()
                rest_val = rest.strip()
                current_key = key
                if not rest_val:
                    result[key] = {}
                elif rest_val == "[]":
                    result[key] = []
                elif rest_val.startswith("[") and rest_val.endswith("]"):
                    inner = rest_val[1:-1].strip()
                    result[key] = [_strip_quotes(x) for x in inner.split(",") if x.strip()]
                else:
                    result[key] = _strip_quotes(rest_val)
            continue

        if current_key is None:
            continue

        if stripped.startswith("- "):
            item_val = _strip_quotes(stripped[2:])
            if current_subkey is not None and isinstance(result.get(current_key), dict):
                parent_map: dict[str, Any] = result[current_key]
                existing = parent_map.get(current_subkey)
                if not isinstance(existing, list):
                    existing = []
                    parent_map[current_subkey] = existing
                existing.append(item_val)
            else:
                cur = result.get(current_key)
                if not isinstance(cur, list):
                    cur = []
                    result[current_key] = cur
                cur.append(item_val)
            continue

        if ":" in stripped:
            sub_k, _, sub_rest = stripped.partition(":")
            sub_k = sub_k.strip()
            sub_val = sub_rest.strip()
            cur_parent = result.get(current_key)
            if not isinstance(cur_parent, dict):
                cur_parent = {}
                result[current_key] = cur_parent
            current_subkey = sub_k
            if not sub_val:
                cur_parent[sub_k] = []
            elif sub_val == "[]":
                cur_parent[sub_k] = []
            else:
                cur_parent[sub_k] = _strip_quotes(sub_val)

    return result


def parse_frontmatter_safe(text: str) -> tuple[dict[str, Any], str]:
    """Tách YAML frontmatter an toàn và phần thân Markdown (không dùng eval)."""
    normalized = text.replace("\r\n", "\n").lstrip("\ufeff")
    if not normalized.startswith("---\n"):
        return {}, normalized.strip()

    end_idx = normalized.find("\n---\n", 4)
    if end_idx == -1:
        if normalized.endswith("\n---"):
            end_idx = len(normalized) - 4
            body = ""
        else:
            return {}, normalized.strip()
    else:
        body = normalized[end_idx + 5 :].strip()

    raw_yaml = normalized[4:end_idx]
    if _yaml is not None:
        try:
            loaded = _yaml.safe_load(raw_yaml)
            if isinstance(loaded, dict):
                return loaded, body
        except Exception:
            pass

    return _parse_simple_yaml_fallback(raw_yaml), body


def _const_str(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _const_int(node: ast.AST | None) -> int | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return node.value
    return None


def _call_name(node: ast.Call) -> str:
    fn = node.func
    if isinstance(fn, ast.Attribute):
        return fn.attr
    if isinstance(fn, ast.Name):
        return fn.id
    return ""


def scan_dash_pages(repo_root: Path) -> list[dict[str, Any]]:
    """Quét AST toàn bộ file trang Dash trong `app/ui/pages/*.py` mà không import Dash."""
    pages_dir = repo_root / "app" / "ui" / "pages"
    if not pages_dir.is_dir():
        raise FileNotFoundError(f"Không tìm thấy thư mục trang Dash: {pages_dir}")

    results: list[dict[str, Any]] = []
    for path in sorted(pages_dir.glob("*.py")):
        if path.name == "__init__.py":
            continue

        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))

        module_name = path.stem
        page_file = _to_posix(path, repo_root)
        menu_code: str | None = None
        path_val: str | None = None
        path_template_val: str | None = None
        title: str | None = None
        imported_services: set[str] = set()
        imported_components: set[str] = set()
        callback_count = 0

        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "MENU_CODE":
                        val = _const_str(node.value)
                        if val is not None:
                            menu_code = val
            elif isinstance(node, ast.AnnAssign):
                if isinstance(node.target, ast.Name) and node.target.id == "MENU_CODE":
                    val = _const_str(node.value)
                    if val is not None:
                        menu_code = val
            elif isinstance(node, ast.Call):
                cname = _call_name(node)
                if cname == "register_page":
                    for kw in node.keywords:
                        if kw.arg == "path":
                            path_val = _const_str(kw.value) or path_val
                        elif kw.arg == "path_template":
                            path_template_val = _const_str(kw.value) or path_template_val
                        elif kw.arg == "title":
                            title = _const_str(kw.value) or title
                elif cname in {"callback", "clientside_callback"}:
                    callback_count += 1
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith("app.services"):
                    imported_services.add(node.module)
                elif node.module.startswith("app.ui.components"):
                    imported_components.add(node.module)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("app.services"):
                        imported_services.add(alias.name)
                    elif alias.name.startswith("app.ui.components"):
                        imported_components.add(alias.name)

        routes: list[str] = []
        if path_template_val:
            routes.append(path_template_val)
        if path_val and path_val not in routes:
            # Với dynamic route như /batches/<def_id> có fallback mẫu /batches/1, giữ path_template chính;
            # với /templates/new + /templates/<template_id>/edit thì giữ cả hai.
            if not path_template_val or not re.search(r"/\d+(?:/|$)", path_val):
                routes.append(path_val)
        primary_route = path_template_val or path_val

        results.append(
            {
                "page_file": page_file,
                "module_name": module_name,
                "route": primary_route,
                "routes": routes,
                "title": title,
                "menu_code": menu_code,
                "imported_services": sorted(imported_services),
                "imported_components": sorted(imported_components),
                "callback_count": callback_count,
                "is_auth_utility": module_name in AUTH_UTILITY_MODULES,
            }
        )

    return results


def scan_menus(repo_root: Path) -> dict[str, dict[str, Any]]:
    """Quét AST `app/ui/menus.py` để trích xuất metadata menu và vai trò seed."""
    menus_path = repo_root / "app" / "ui" / "menus.py"
    if not menus_path.is_file():
        return {}

    tree = ast.parse(menus_path.read_text(encoding="utf-8"), filename=str(menus_path))
    menus_map: dict[str, dict[str, Any]] = {}
    role_menus: dict[str, list[str]] = {}

    for node in tree.body:
        target_name: str | None = None
        value_node: ast.AST | None = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target_name = node.targets[0].id
            value_node = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            value_node = node.value

        if target_name == "MENUS" and isinstance(value_node, ast.List):
            for elt in value_node.elts:
                if not isinstance(elt, ast.Call) or _call_name(elt) != "MenuDef":
                    continue
                args = elt.args
                if len(args) < 6:
                    continue
                code = _const_str(args[0])
                label = _const_str(args[1])
                group = _const_str(args[2])
                path = _const_str(args[3])
                order = _const_int(args[4]) or 0
                icon = _const_str(args[5]) or ""
                hideable = _const_str(args[6]) if len(args) >= 7 else "Y"
                if code:
                    menus_map[code] = {
                        "code": code,
                        "label": label or code,
                        "group": group or "",
                        "path": path or "",
                        "order": order,
                        "icon": icon,
                        "hideable": hideable or "Y",
                        "roles": ["ADMIN"],
                    }
        elif target_name == "ROLE_MENUS_SEED" and isinstance(value_node, ast.Dict):
            for k_node, v_node in zip(value_node.keys, value_node.values, strict=False):
                role_code = _const_str(k_node)
                if role_code and isinstance(v_node, ast.List):
                    codes = [c for c in (_const_str(x) for x in v_node.elts) if c is not None]
                    role_menus[role_code] = codes

    for role_code, codes in role_menus.items():
        for code in codes:
            if code in menus_map and role_code not in menus_map[code]["roles"]:
                menus_map[code]["roles"].append(role_code)

    return menus_map


def _classify_lesson_scope(
    lesson_id: str,
    technologies: list[str],
    scope_paths: list[str],
) -> tuple[str, str | None]:
    """Tự phân loại bài học sang UNIVERSAL hoặc STACK_PACK kèm stack_pack_code."""
    upper_id = lesson_id.upper()
    if upper_id in UNIVERSAL_LESSON_IDS:
        return "UNIVERSAL", None

    tech_set = {t.strip().lower() for t in technologies if isinstance(t, str)}
    path_joined = " ".join(scope_paths).lower()

    if tech_set & DASH_STACK_TECHS or "app/ui/" in path_joined:
        if upper_id.startswith(("SEC-", "API-", "ARCH-")):
            return "UNIVERSAL", None
        return "STACK_PACK", "python-dash-mantine"

    if tech_set & DB_STACK_TECHS or "migrations/" in path_joined or "app/repo/" in path_joined:
        return "STACK_PACK", "sqlalchemy-sqlite-oracle"

    return "UNIVERSAL", None


def _extract_lesson_summary(meta: dict[str, Any], body: str, fallback_title: str) -> str:
    raw_summary = meta.get("summary")
    if isinstance(raw_summary, str) and raw_summary.strip():
        return raw_summary.strip()[:450]

    for line in body.splitlines():
        stripped = line.strip()
        if not stripped or _HEADING_RE.match(stripped) or stripped.startswith(("|", "```", "---")):
            continue
        cleaned = re.sub(r"^[-*]\s+", "", stripped)
        if len(cleaned) >= 15:
            return cleaned[:450]
    return fallback_title[:450]


def scan_ai_memory_lessons(repo_root: Path) -> list[dict[str, Any]]:
    """Quét toàn bộ bài học trong `docs/ai-memory/lessons/*.md` và `candidates/*.md`."""
    memory_root = repo_root / "docs" / "ai-memory"
    folders = (
        ("active_dir", memory_root / "lessons"),
        ("candidate_dir", memory_root / "candidates"),
    )

    records: list[dict[str, Any]] = []
    for folder_kind, folder_path in folders:
        if not folder_path.is_dir():
            continue
        for md_path in sorted(folder_path.glob("*.md")):
            raw_text = md_path.read_text(encoding="utf-8")
            meta, body = parse_frontmatter_safe(raw_text)

            lesson_id = str(meta.get("id") or md_path.stem).strip()
            title = str(meta.get("title") or lesson_id).strip()
            default_status = "candidate" if folder_kind == "candidate_dir" else "active"
            status = str(meta.get("status") or default_status).strip().lower()
            severity = str(meta.get("severity") or "medium").strip().lower()

            scope_raw = meta.get("scope")
            scope_paths: list[str] = []
            excluded_paths: list[str] = []
            if isinstance(scope_raw, dict):
                raw_paths = scope_raw.get("paths")
                if isinstance(raw_paths, list):
                    scope_paths = [str(p).strip() for p in raw_paths if str(p).strip()]
                raw_excl = scope_raw.get("excluded_paths")
                if isinstance(raw_excl, list):
                    excluded_paths = [str(p).strip() for p in raw_excl if str(p).strip()]

            raw_techs = meta.get("technologies")
            technologies = (
                [str(t).strip() for t in raw_techs if str(t).strip()] if isinstance(raw_techs, list) else []
            )

            scope_tier, stack_pack_code = _classify_lesson_scope(lesson_id, technologies, scope_paths)
            summary = _extract_lesson_summary(meta, body, title)

            records.append(
                {
                    "id": lesson_id,
                    "title": title,
                    "status": status,
                    "severity": severity,
                    "scope_paths": scope_paths,
                    "excluded_paths": excluded_paths,
                    "technologies": technologies,
                    "summary": summary,
                    "content_md": body,
                    "source_ref": _to_posix(md_path, repo_root),
                    "scope_tier": scope_tier,
                    "stack_pack_code": stack_pack_code,
                }
            )

    return records


def scan_agent_rules_and_skills(repo_root: Path) -> dict[str, list[dict[str, Any]]]:
    """Quét `.agents/rules/*.md` và `.agents/skills/*/SKILL.md`."""
    rules: list[dict[str, Any]] = []
    skills: list[dict[str, Any]] = []

    rules_dir = repo_root / ".agents" / "rules"
    if rules_dir.is_dir():
        for md_path in sorted(rules_dir.glob("*.md")):
            meta, body = parse_frontmatter_safe(md_path.read_text(encoding="utf-8"))
            name = md_path.stem
            raw_globs = meta.get("globs")
            if isinstance(raw_globs, str):
                globs = [g.strip() for g in raw_globs.split(",") if g.strip()]
            elif isinstance(raw_globs, list):
                globs = [str(g).strip() for g in raw_globs if str(g).strip()]
            else:
                globs = []

            scope_tier, stack_pack_code = RULE_STACK_CLASSIFICATION.get(name, ("UNIVERSAL", None))
            rules.append(
                {
                    "name": name,
                    "description": str(meta.get("description") or "").strip(),
                    "globs": globs,
                    "scope_tier": scope_tier,
                    "stack_pack_code": stack_pack_code,
                    "source_ref": _to_posix(md_path, repo_root),
                    "content_md": body,
                }
            )

    skills_dir = repo_root / ".agents" / "skills"
    if skills_dir.is_dir():
        for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
            meta, body = parse_frontmatter_safe(skill_md.read_text(encoding="utf-8"))
            name = str(meta.get("name") or skill_md.parent.name).strip()
            skills.append(
                {
                    "name": name,
                    "description": str(meta.get("description") or "").strip(),
                    "globs": [],
                    "scope_tier": "UNIVERSAL",
                    "stack_pack_code": None,
                    "source_ref": _to_posix(skill_md, repo_root),
                    "content_md": body,
                }
            )

    return {"rules": rules, "skills": skills}


def _matches_glob(rel_path: str, pattern: str) -> bool:
    norm_path = rel_path.replace("\\", "/")
    norm_pat = pattern.replace("\\", "/")
    if fnmatch.fnmatch(norm_path, norm_pat):
        return True
    if norm_pat.endswith("/**"):
        prefix = norm_pat[:-3]
        return norm_path.startswith(prefix + "/") or norm_path == prefix
    return False


def match_lessons_for_page(page_info: dict[str, Any], lessons: list[dict[str, Any]]) -> list[str]:
    """Ánh xạ danh sách ID bài học `active` áp dụng cho một trang Dash theo `scope_paths`."""
    candidate_paths: list[str] = []
    page_file = page_info.get("page_file")
    if isinstance(page_file, str) and page_file:
        candidate_paths.append(page_file.replace("\\", "/"))

    for mod_list_key in ("imported_services", "imported_components"):
        for mod_name in page_info.get(mod_list_key) or []:
            if isinstance(mod_name, str) and mod_name:
                candidate_paths.append(mod_name.replace(".", "/") + ".py")

    matched: list[str] = []
    for lesson in lessons:
        if str(lesson.get("status") or "").lower() != "active":
            continue
        scope_paths = lesson.get("scope_paths") or []
        excluded_paths = lesson.get("excluded_paths") or []
        is_matched = False
        for cpath in candidate_paths:
            if any(_matches_glob(cpath, excl) for excl in excluded_paths):
                continue
            if any(_matches_glob(cpath, pat) for pat in scope_paths):
                is_matched = True
                break
        if is_matched:
            lid = str(lesson.get("id") or "")
            if lid:
                matched.append(lid)

    return sorted(set(matched))


def detect_screen_drift(
    scanned_pages: list[dict[str, Any]],
    blueprints: list[dict[str, Any]],
) -> dict[str, Any]:
    """Phát hiện trang nghiệp vụ trong `app/ui/pages/` chưa được bao phủ bởi bất kỳ `SCREEN_BLUEPRINT` nào."""
    covered_by_blueprints: set[str] = set()
    for bp in blueprints:
        meta = bp.get("meta")
        if not isinstance(meta, dict):
            continue
        for pf in meta.get("page_files") or []:
            if isinstance(pf, str) and pf.strip():
                covered_by_blueprints.add(pf.strip().replace("\\", "/"))

    business_pages = [p for p in scanned_pages if not p.get("is_auth_utility", False)]
    utility_pages = [p for p in scanned_pages if p.get("is_auth_utility", False)]

    covered_pages = sorted(
        p["page_file"] for p in scanned_pages if p["page_file"].replace("\\", "/") in covered_by_blueprints
    )
    uncovered_business_pages = sorted(
        p["page_file"] for p in business_pages if p["page_file"].replace("\\", "/") not in covered_by_blueprints
    )
    uncovered_utility_pages = sorted(
        p["page_file"] for p in utility_pages if p["page_file"].replace("\\", "/") not in covered_by_blueprints
    )

    total_business = len(business_pages)
    covered_business_count = total_business - len(uncovered_business_pages)
    coverage_pct = round(100.0 * covered_business_count / total_business, 2) if total_business else 100.0

    return {
        "covered_pages": covered_pages,
        "uncovered_business_pages": uncovered_business_pages,
        "uncovered_utility_pages": uncovered_utility_pages,
        "total_pages": len(scanned_pages),
        "total_business_pages": total_business,
        "coverage_pct": coverage_pct,
    }


def introspect_reconhub_repo(repo_root: Path) -> dict[str, Any]:
    """Tổng hợp toàn bộ metadata tĩnh của repository ReconHub thành một snapshot deterministic."""
    pages = scan_dash_pages(repo_root)
    menus = scan_menus(repo_root)
    lessons = scan_ai_memory_lessons(repo_root)
    rules_and_skills = scan_agent_rules_and_skills(repo_root)

    enriched_pages: list[dict[str, Any]] = []
    for page in pages:
        item = dict(page)
        item["matched_lessons"] = match_lessons_for_page(page, lessons)
        mcode = page.get("menu_code")
        item["menu_info"] = menus.get(mcode) if isinstance(mcode, str) else None
        enriched_pages.append(item)

    return {
        "repo_root": str(repo_root),
        "pages": enriched_pages,
        "menus": menus,
        "lessons": lessons,
        "rules": rules_and_skills["rules"],
        "skills": rules_and_skills["skills"],
        "summary": {
            "total_pages": len(enriched_pages),
            "business_pages": sum(1 for p in enriched_pages if not p["is_auth_utility"]),
            "utility_pages": sum(1 for p in enriched_pages if p["is_auth_utility"]),
            "total_menus": len(menus),
            "active_lessons": sum(1 for item in lessons if item["status"] == "active"),
            "candidate_lessons": sum(1 for item in lessons if item["status"] == "candidate"),
            "total_rules": len(rules_and_skills["rules"]),
            "total_skills": len(rules_and_skills["skills"]),
        },
    }
