"""Pure-Python AST & Markdown Introspector cho AI Engineering Playbook (Task 999).

Module thuần đọc mã nguồn tĩnh bằng `ast`, `pathlib`, `fnmatch` và bộ tách YAML
frontmatter an toàn (không import Dash, không SQLAlchemy, không `eval`).
"""

from __future__ import annotations

import ast
import copy
import fnmatch
import functools
import json
import os
import re
import time
from collections.abc import Mapping, Sequence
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
        "E2E-001",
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

_EMOJI_STRIP_RE = re.compile(
    "["
    "\U0001f300-\U0001f5ff"
    "\U0001f600-\U0001f64f"
    "\U0001f680-\U0001f6ff"
    "\U0001f700-\U0001f77f"
    "\U0001f900-\U0001f9ff"
    "\U0001fa00-\U0001faff"
    "\u2600-\u26ff"
    "\u2700-\u27bf"
    "\ufe0f\u200d"
    "]+",
    flags=re.UNICODE,
)

_SYMBOL_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("✅", "[x]"),
    ("✔", "[x]"),
    ("✓", "[x]"),
    ("❌", "[-]"),
    ("✖", "[-]"),
    ("⬜", "[ ]"),
    ("⚠️", "[WARN]"),
    ("⚠", "[WARN]"),
    ("🔄", "[IN_PROGRESS]"),
    ("❓", "[?]"),
)

KB_SECRET_TOKEN_SPECS: tuple[tuple[str, re.Pattern[str], re.Pattern[str], str], ...] = (
    (
        "AWS Access Key",
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
        "<REDACTED_AWS_KEY>",
    ),
    (
        "Private Key PEM",
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"
        ),
        "<REDACTED_PRIVATE_KEY>",
    ),
    (
        "GitHub Token",
        re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
        re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
        "<REDACTED_GH_TOKEN>",
    ),
    (
        "API Secret Key",
        re.compile(r"\bsk-[A-Za-z0-9\-_]{20,}\b"),
        re.compile(r"\bsk-[A-Za-z0-9\-_]{20,}\b"),
        "<REDACTED_API_KEY>",
    ),
    (
        "Google API Key",
        re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b"),
        re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b"),
        "<REDACTED_GOOGLE_KEY>",
    ),
)

_KB_SECRET_TOKEN_SPECS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (redact_re, replacement) for _label, _detect_re, redact_re, replacement in KB_SECRET_TOKEN_SPECS
)

_SECRET_KEY_NAME_PATTERN = (
    r"(?<![A-Za-z0-9_])"
    r"(?!(?:has|is|allow|enable|require|show|hide|mask|check|validate|min|max)_)"
    r"(?:[A-Za-z0-9]+_)*"
    r"(?:password|passwd|pwd|secret_key|api_key|api_secret|client_secret|"
    r"access_token|auth_token|refresh_token|bot_token|bearer_token|"
    r"webhook_secret|fernet_key|signing_key|private_key|secret)\b"
)

KB_SECRET_ASSIGN_RE: re.Pattern[str] = re.compile(
    rf"""(?i)(?P<q_pre>{_SECRET_KEY_NAME_PATTERN}[ \t]*[:=][ \t]*(?P<q>['"]))(?P<q_val>[^'"\r\n]{{4,}})(?P<q_post>(?P=q))"""
    rf"""|(?P<u_pre>{_SECRET_KEY_NAME_PATTERN}[ \t]*=[ \t]*)(?P<u_val>[^\s'"#;,)`\]}}>]{{4,}})"""
)
_KB_SECRET_ASSIGN_RE = KB_SECRET_ASSIGN_RE

KB_DB_URI_CRED_RE: re.Pattern[str] = re.compile(
    r"""(?i)(\b(?:oracle|postgresql|postgres|mysql|mariadb|mssql)(?:\+[a-z0-9_]+)?://[^/\s:@<]+:)([^@\s<>{'"`]{3,})(@)"""
)
_KB_DB_URI_CRED_RE = KB_DB_URI_CRED_RE

_KB_PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "***",
    "xxx",
    "placeholder",
    "changeme",
    "change-me",
    "change_me",
    "your_",
    "your-",
    "example",
    "sample",
    "dummy",
    "replace_me",
    "replace-me",
    "secret_here",
    "[redacted",
    "redacted",
    "<",
    "{{",
    "${",
    "os.environ",
    "os.getenv",
    "environ.",
    "getenv(",
    "settings.",
    "get_settings",
    "config.",
    "app.config",
    "self.",
    "cls.",
    "ctx.",
    "dto.",
    "field(",
    "column(",
    "fernet.",
    "secrets.",
)

_KB_EXACT_SAFE_VALUES: frozenset[str] = frozenset(
    {
        "none",
        "null",
        "true",
        "false",
        "undefined",
        "empty",
        "todo",
        "tbd",
        "argon2",
        "argon2id",
        "fernet",
    }
)


def extract_secret_assign_parts(match: re.Match[str]) -> tuple[str, str, str]:
    """Tách `(prefix, value, suffix)` cho cả dạng có dấu nháy và dạng `.env` không dấu nháy."""
    q_val = match.group("q_val")
    if q_val is not None:
        return (match.group("q_pre") or "", q_val, match.group("q_post") or "")
    return (match.group("u_pre") or "", match.group("u_val") or "", "")


def is_kb_placeholder_secret(value: str) -> bool:
    low = value.strip().lower()
    if not low or set(low) <= {"*", "x", ".", "-", "_"}:
        return True
    if low in _KB_EXACT_SAFE_VALUES or low.startswith(("$", ":")):
        return True
    return any(marker in low for marker in _KB_PLACEHOLDER_MARKERS)


_is_kb_placeholder_secret = is_kb_placeholder_secret


_KB_SECRET_FAST_PRECHECK_RE: re.Pattern[str] = re.compile(
    r"(?i)AKIA|-----BEGIN|gh[pousr]_|sk-|AIza|://|password|passwd|\bpwd\b|secret|token|api[_-]?key|access[_-]?key|private[_-]?key"
)


def redact_kb_secrets(text: str) -> str:
    """Khử toàn bộ token bí mật, biến `.env` nhạy cảm và mật khẩu trong DB URI."""
    if not text or not _KB_SECRET_FAST_PRECHECK_RE.search(text):
        return text
    cleaned = text
    for _label, _detect_re, redact_re, replacement in KB_SECRET_TOKEN_SPECS:
        cleaned = redact_re.sub(replacement, cleaned)

    def _mask_assign(match: re.Match[str]) -> str:
        pre, val, post = extract_secret_assign_parts(match)
        if is_kb_placeholder_secret(val):
            return match.group(0)
        return f"{pre}<REDACTED_SECRET>{post}"

    def _mask_uri(match: re.Match[str]) -> str:
        val = match.group(2)
        if is_kb_placeholder_secret(val):
            return match.group(0)
        return f"{match.group(1)}<REDACTED_PASSWORD>{match.group(3)}"

    cleaned = KB_SECRET_ASSIGN_RE.sub(_mask_assign, cleaned)
    cleaned = KB_DB_URI_CRED_RE.sub(_mask_uri, cleaned)
    return cleaned


_redact_kb_secrets = redact_kb_secrets


def iter_text_values(obj: Any, prefix: str = "") -> list[tuple[str, str]]:
    """Thu thập đệ quy mọi cặp ``(field_path, text)`` từ cấu trúc lồng nhau để kiểm tra/khử bí mật."""
    out: list[tuple[str, str]] = []
    if isinstance(obj, str):
        if obj:
            out.append((prefix or "text", obj))
    elif isinstance(obj, Mapping):
        for k, v in obj.items():
            sub_prefix = f"{prefix}.{k}" if prefix else str(k)
            out.extend(iter_text_values(v, sub_prefix))
    elif isinstance(obj, (list, tuple)):
        for idx, v in enumerate(obj):
            sub_prefix = f"{prefix}[{idx}]"
            out.extend(iter_text_values(v, sub_prefix))
    return out


def find_secret_violations(fields_to_scan: Any) -> list[dict[str, str]]:
    """Phát hiện chuỗi bí mật hoặc mật khẩu thực gán cứng; trả danh sách mọi vi phạm (rỗng nếu an toàn)."""
    violations: list[dict[str, str]] = []
    for field_path, text in iter_text_values(fields_to_scan):
        if not _KB_SECRET_FAST_PRECHECK_RE.search(text):
            continue
        for label, detect_re, _redact_re, _replacement in KB_SECRET_TOKEN_SPECS:
            for _m in detect_re.finditer(text):
                violations.append(
                    {
                        "field": field_path,
                        "rule": label,
                        "message": (
                            f"Phát hiện chuỗi nghi ngờ là {label} tại trường {field_path}. "
                            "Vui lòng xóa hoặc thay bằng placeholder trước khi lưu."
                        ),
                    }
                )
        for match in KB_SECRET_ASSIGN_RE.finditer(text):
            _prefix, candidate, _suffix = extract_secret_assign_parts(match)
            if not is_kb_placeholder_secret(candidate):
                violations.append(
                    {
                        "field": field_path,
                        "rule": "hardcoded_password",
                        "message": (
                            f"Phát hiện mật khẩu hoặc khóa bí mật gán cứng tại trường {field_path}. "
                            "Vui lòng thay bằng placeholder trước khi lưu."
                        ),
                    }
                )
        for match in KB_DB_URI_CRED_RE.finditer(text):
            candidate = match.group(2)
            if not is_kb_placeholder_secret(candidate):
                violations.append(
                    {
                        "field": field_path,
                        "rule": "db_uri_credential",
                        "message": (
                            f"Phát hiện chuỗi kết nối CSDL chứa mật khẩu thực tại trường {field_path}. "
                            "Vui lòng thay bằng placeholder trước khi lưu."
                        ),
                    }
                )
    return violations


def strip_kb_emoji(text: str) -> str:
    """Loại bỏ ký tự emoji trang trí nhưng giữ nguyên dấu câu mã nguồn (dùng cho bài học có code block)."""
    cleaned = text
    for src, dst in _SYMBOL_REPLACEMENTS:
        if src in cleaned:
            cleaned = cleaned.replace(src, dst)
    return _EMOJI_STRIP_RE.sub("", cleaned)


@functools.lru_cache(maxsize=4096)
def _sanitize_kb_text_cached(raw_text: str) -> str:
    cleaned = _redact_kb_secrets(raw_text)
    for src, dst in _SYMBOL_REPLACEMENTS:
        if src in cleaned:
            cleaned = cleaned.replace(src, dst)
    cleaned = _EMOJI_STRIP_RE.sub("", cleaned)
    cleaned = cleaned.replace("!==", "<>")
    cleaned = cleaned.replace("!=", "<>")
    cleaned = cleaned.replace("!important", "important")
    cleaned = cleaned.replace("!", ".")
    return cleaned


def sanitize_kb_text(text: str | None) -> str:
    """Làm sạch emoji trang trí, dấu chấm than và chuỗi bí mật để tuân thủ chuẩn vệ sinh KB."""
    if not text:
        return ""
    return _sanitize_kb_text_cached(str(text))


# Cache trong bộ nhớ theo (đường dẫn chuẩn hóa / repo_root, chữ ký mtime)
_FILE_AST_CACHE: dict[tuple[str, int, int], ast.Module] = {}
_DASH_PAGES_CACHE: dict[str, tuple[tuple[tuple[str, int, int], ...], list[dict[str, Any]]]] = {}
_LESSONS_CACHE: dict[str, tuple[tuple[tuple[str, int, int], ...], list[dict[str, Any]]]] = {}
_LIVING_DOCS_CACHE: dict[str, tuple[tuple[tuple[str, int, int], ...], list[dict[str, Any]]]] = {}
_TASK_ARTIFACTS_CACHE: dict[str, tuple[tuple[Any, ...], tuple[Any, ...], float, str, str]] = {}
_SCREENSHOTS_MANIFEST_CACHE: dict[str, tuple[tuple[int, int], str]] = {}
_METADATA_CHECKS_CACHE: dict[str, tuple[tuple[int, int], dict[str, list[dict[str, str]]]]] = {}
_MANIFEST_CACHE: dict[str, tuple[tuple[int, int], dict[str, dict[str, Any]]]] = {}
_JS_GRIDS_CACHE: dict[str, tuple[tuple[tuple[str, int, int], ...], dict[str, Any]]] = {}
_SCHEMA_MOD_CACHE: dict[tuple[str, int, int], list[dict[str, Any]]] = {}
_SERVICE_MOD_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}
_UI_MOD_AST_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}
_ROUTE_MOD_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}
_PAGE_DEEP_CACHE: dict[tuple[str, int, int, tuple[Any, ...]], dict[str, Any]] = {}
_DEEP_ANATOMY_REPO_CACHE: dict[str, tuple[tuple[Any, ...], str]] = {}


def _file_sig(path: Path) -> tuple[int, int]:
    st = path.stat()
    return (int(st.st_mtime_ns), int(st.st_size))


def _scandir_files_sig(
    folder: Path,
    *,
    suffix: str | None = None,
    exclude_names: frozenset[str] = frozenset(),
) -> tuple[list[Path], tuple[tuple[str, int, int], ...]]:
    """Quét nhanh `(name, mtime_ns, size)` bằng `os.scandir` (0 syscall `stat` thừa trên Windows)."""
    if not folder.is_dir():
        return [], ()
    entries: list[tuple[str, int, int, Path]] = []
    with os.scandir(folder) as it:
        for entry in it:
            name = entry.name
            if name in exclude_names:
                continue
            if suffix is not None and not name.endswith(suffix):
                continue
            if not entry.is_file(follow_symlinks=False):
                continue
            st = entry.stat(follow_symlinks=False)
            entries.append((name, int(st.st_mtime_ns), int(st.st_size), Path(entry.path)))
    entries.sort(key=lambda item: item[0])
    paths = [item[3] for item in entries]
    sig = tuple((item[0], item[1], item[2]) for item in entries)
    return paths, sig


def _parse_python_ast_cached(path: Path) -> ast.Module:
    resolved = str(path.resolve())
    mtime_ns, size = _file_sig(path)
    key = (resolved, mtime_ns, size)
    cached = _FILE_AST_CACHE.get(key)
    if cached is not None:
        return cached
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    _FILE_AST_CACHE[key] = tree
    return tree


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


def scan_dash_page_entries(repo_root: Path) -> list[dict[str, Any]]:
    """Quét nhanh danh sách file trang Dash trong `app/ui/pages/*.py` mà không parse AST."""
    pages_dir = repo_root / "app" / "ui" / "pages"
    if not pages_dir.is_dir():
        return []
    page_paths, _sig = _scandir_files_sig(
        pages_dir, suffix=".py", exclude_names=frozenset({"__init__.py"})
    )
    return [
        {
            "page_file": _to_posix(path, repo_root),
            "module_name": path.stem,
            "is_auth_utility": path.stem in AUTH_UTILITY_MODULES,
        }
        for path in page_paths
    ]


def scan_dash_pages(repo_root: Path) -> list[dict[str, Any]]:
    """Quét AST toàn bộ file trang Dash trong `app/ui/pages/*.py` mà không import Dash."""
    pages_dir = repo_root / "app" / "ui" / "pages"
    if not pages_dir.is_dir():
        raise FileNotFoundError(f"Không tìm thấy thư mục trang Dash: {pages_dir}")

    page_paths, sig = _scandir_files_sig(
        pages_dir, suffix=".py", exclude_names=frozenset({"__init__.py"})
    )
    root_key = str(repo_root.resolve())
    cached = _DASH_PAGES_CACHE.get(root_key)
    if cached is not None and cached[0] == sig:
        return [dict(item) for item in cached[1]]

    results: list[dict[str, Any]] = []
    for path in page_paths:
        tree = _parse_python_ast_cached(path)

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
                if node.module == "app.services":
                    for alias in node.names:
                        if alias.name != "service" and not alias.name.startswith("_"):
                            imported_services.add(f"app.services.{alias.name}")
                elif node.module.startswith("app.services."):
                    imported_services.add(node.module)
                elif node.module == "app.ui.components":
                    for alias in node.names:
                        if not alias.name.startswith("_"):
                            imported_components.add(f"app.ui.components.{alias.name}")
                elif node.module.startswith("app.ui.components."):
                    imported_components.add(node.module)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("app.services."):
                        imported_services.add(alias.name)
                    elif alias.name.startswith("app.ui.components."):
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

    _DASH_PAGES_CACHE[root_key] = (sig, results)
    return [dict(item) for item in results]


def scan_menus(repo_root: Path) -> dict[str, dict[str, Any]]:
    """Quét AST `app/ui/menus.py` để trích xuất metadata menu và vai trò seed."""
    menus_path = repo_root / "app" / "ui" / "menus.py"
    if not menus_path.is_file():
        return {}

    tree = _parse_python_ast_cached(menus_path)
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

    all_files: list[tuple[str, Path]] = []
    sig_items: list[tuple[str, int, int]] = []
    for folder_kind, folder_path in folders:
        paths, folder_sig = _scandir_files_sig(folder_path, suffix=".md")
        for md_path in paths:
            all_files.append((folder_kind, md_path))
        for fname, mtime_ns, fsize in folder_sig:
            sig_items.append((f"{folder_kind}:{fname}", mtime_ns, fsize))

    root_key = str(repo_root.resolve())
    sig = tuple(sig_items)
    cached = _LESSONS_CACHE.get(root_key)
    if cached is not None and cached[0] == sig:
        return [dict(item) for item in cached[1]]

    records: list[dict[str, Any]] = []
    for folder_kind, md_path in all_files:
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

    _LESSONS_CACHE[root_key] = (sig, records)
    return [dict(item) for item in records]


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


def _extract_living_doc_headings(text: str) -> list[str]:
    headings: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if _HEADING_RE.match(stripped):
            clean_h = sanitize_kb_text(_HEADING_RE.sub("", stripped).strip())
            if clean_h:
                headings.append(clean_h)
    return headings


def _extract_living_doc_summary(headings: list[str], body: str, fallback_title: str) -> str:
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped or _HEADING_RE.match(stripped) or stripped.startswith(("|", "```", "---", ">")):
            continue
        cleaned = re.sub(r"^[-*]\s+", "", stripped)
        cleaned = sanitize_kb_text(cleaned).strip()
        if len(cleaned) >= 15:
            return cleaned[:450]
    joined = sanitize_kb_text(" · ".join(headings[:4])).strip()
    if len(joined) >= 15:
        return joined[:450]
    return sanitize_kb_text(fallback_title)[:450]


def scan_living_docs(repo_root: Path) -> list[dict[str, Any]]:
    """Quét và đồng bộ 16 Tài liệu Sống (`docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/*.md`)."""
    docs_dir = repo_root / "docs"
    if not docs_dir.is_dir():
        return []

    candidate_specs: list[tuple[Path, str, str, str | None, str]] = []
    prd_path = docs_dir / "PRD.md"
    if prd_path.is_file():
        candidate_specs.append(
            (
                prd_path,
                "DOC_RECONHUB_PRD",
                "PRD_SPEC_ADR",
                "Tài liệu PRD Tổng thể Hệ thống ReconHub (Living PRD)",
                "PRD",
            )
        )
    ds_path = docs_dir / "DESIGN_SYSTEM.md"
    if ds_path.is_file():
        candidate_specs.append(
            (
                ds_path,
                "DOC_RECONHUB_DESIGN_SYSTEM",
                "DESIGN_SYSTEM",
                "Hệ thống Thiết kế Fluent Compact & Design Tokens (Living Design System)",
                "DESIGN_SYSTEM",
            )
        )
    specs_dir = docs_dir / "specs"
    if specs_dir.is_dir():
        for spec_path in sorted(specs_dir.glob("*.md")):
            candidate_specs.append(
                (
                    spec_path,
                    f"DOC_SPEC_{spec_path.stem.upper()}",
                    "PRD_SPEC_ADR",
                    None,
                    "SPEC",
                )
            )

    if not candidate_specs:
        return []

    root_key = str(repo_root.resolve())
    sig = tuple((_to_posix(p, repo_root), *_file_sig(p)) for p, _, _, _, _ in candidate_specs)
    cached = _LIVING_DOCS_CACHE.get(root_key)
    if cached is not None and cached[0] == sig:
        return copy.deepcopy(cached[1])

    records: list[dict[str, Any]] = []
    for doc_path, code, category, fixed_title, doc_role in candidate_specs:
        raw_text = doc_path.read_text(encoding="utf-8").replace("\r\n", "\n").lstrip("\ufeff")
        sanitized_md = sanitize_kb_text(raw_text).strip()
        headings = _extract_living_doc_headings(sanitized_md)
        title = sanitize_kb_text(fixed_title) if fixed_title else (headings[0] if headings else f"Tài liệu {doc_path.stem}")
        summary = _extract_living_doc_summary(headings, sanitized_md, title)
        rel_path = _to_posix(doc_path, repo_root)
        line_count = len(sanitized_md.splitlines()) if sanitized_md else 0

        records.append(
            {
                "code": code,
                "project_code": "RECONHUB",
                "title": title,
                "category": category,
                "scope_tier": "PROJECT_LOCAL",
                "stack_pack_code": None,
                "archetype_code": None,
                "summary": summary,
                "content_md": sanitized_md,
                "prompt_core_md": None,
                "business_pitfalls": [],
                "tech_pitfalls": [],
                "source_ref": rel_path,
                "meta": {
                    "is_living_doc": True,
                    "is_project_doc": True,
                    "doc_role": doc_role,
                    "doc_path": rel_path,
                    "headings": headings,
                    "line_count": line_count,
                },
            }
        )

    _LIVING_DOCS_CACHE[root_key] = (sig, records)
    return copy.deepcopy(records)


def _task_folder_sort_key(folder_name: str) -> tuple[int, int, str]:
    m = re.match(r"^(\d+)", folder_name)
    if m:
        return (0, int(m.group(1)), folder_name)
    return (1, 0, folder_name)


def _extract_task_title(task_md: str, folder_name: str) -> str:
    for raw_line in task_md.splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("# "):
            heading = sanitize_kb_text(stripped[2:].strip())
            if heading:
                return heading[:200]
    return sanitize_kb_text(f"Task {folder_name}")[:200]


def _extract_task_summary(task_md: str, title: str, folder_name: str) -> str:
    lines: list[str] = []
    for raw_line in task_md.splitlines():
        stripped = raw_line.strip()
        if not stripped or _HEADING_RE.match(stripped):
            continue
        if stripped.startswith("```") or stripped.startswith("---"):
            continue
        lines.append(stripped)
        if sum(len(x) for x in lines) >= 320:
            break
    candidate = sanitize_kb_text(" ".join(lines)).strip()
    if len(candidate) >= 15:
        return candidate[:450]
    fallback = sanitize_kb_text(f"Hồ sơ triển khai {folder_name}: {title}").strip()
    if len(fallback) < 15:
        fallback = f"Hồ sơ task {folder_name}"
    return fallback[:450]


_NOISY_TASK_SECTION_HEADING_RE = re.compile(
    r"(?i)^##\s+(?:"
    r"Tham\s+chiếu\s+chuẩn\s+ngành"
    r"|Benchmark\s+nội\s+bộ"
    r"|Đối\s+chiếu\s+chuẩn\s+ngành"
    r"|Ngoài\s+phạm\s+vi"
    r"|Out\s+of\s+scope"
    r"|Non-goals"
    r"|Phụ\s+thuộc\s+tham\s+khảo"
    r")\b"
)
_TOP_H2_HEADING_RE = re.compile(r"^##\s+")
_GOAL_OR_TITLE_SECTION_STOP_RE = re.compile(
    r"(?i)^##\s+(?!Mục\s+tiêu\b|Tóm\s+tắt\b|Tổng\s+quan\b)"
)
_DASHBOARD_SCREEN_EXPLICIT_RE = re.compile(
    r"(?:app[\\/]+ui[\\/]+pages[\\/]+dashboard\.py"
    r"|(?<![A-Za-z0-9_])SCR_DASHBOARD(?![A-Za-z0-9_])"
    r"|(?:màn\s+hình|trang(?:\s+chủ)?)\s+Dashboard\b"
    r"|Dashboard\s+(?:tổng\s+quan|tối\s+thiểu|đầy\s+đủ)\b"
    r"|trang\s+chủ\s*\(\s*`?/`?\s*\))",
    re.IGNORECASE,
)


def _strip_task_noise_sections(text: str) -> str:
    """Loại bỏ các mục Benchmark/Tham chiếu chuẩn ngành và Ngoài phạm vi để tránh khớp nhầm màn hình khác."""
    if not text:
        return ""
    kept: list[str] = []
    skipping = False
    skipping_preamble_bench = False
    for line in text.splitlines():
        stripped = line.strip()
        if _TOP_H2_HEADING_RE.match(stripped):
            skipping_preamble_bench = False
            skipping = bool(_NOISY_TASK_SECTION_HEADING_RE.match(stripped))
        elif stripped.startswith("Benchmark & Reference"):
            skipping_preamble_bench = True
        elif skipping_preamble_bench and (
            stripped.startswith("- Phương án chốt")
            or stripped.startswith("```")
            or stripped.startswith("Ponytail")
        ):
            skipping_preamble_bench = False
        if not skipping and not skipping_preamble_bench:
            kept.append(line)
    return "\n".join(kept)


def _extract_title_and_goal_slice(clean_corpus: str) -> str:
    """Trích xuất tiêu đề `# ...` và mục `## Mục tiêu` đầu tài liệu."""
    out: list[str] = []
    for line in clean_corpus.splitlines():
        stripped = line.strip()
        if _GOAL_OR_TITLE_SECTION_STOP_RE.match(stripped):
            break
        out.append(line)
    return "\n".join(out)


def _match_route_in_text(route_str: str, text: str) -> bool:
    if not route_str or not text:
        return False
    if route_str == "/":
        return bool(_DASHBOARD_SCREEN_EXPLICIT_RE.search(text))
    if "<" in route_str and ">" in route_str:
        parts = re.split(r"<[^/>]+>", route_str)
        dyn_pat = r"<[A-Za-z0-9_]+>".join(re.escape(p) for p in parts)
        return bool(re.search(rf"(?<![A-Za-z0-9_\-/]){dyn_pat}(?![A-Za-z0-9_\-])", text))
    return bool(
        re.search(rf"(?<![A-Za-z0-9_\-/]){re.escape(route_str)}(?![A-Za-z0-9_\-])", text)
    )


def _build_unique_domain_tokens(
    blueprint_specs: Sequence[Mapping[str, Any]],
) -> dict[str, tuple[str, ...]]:
    """Tìm bảng DB và module service/schema/engine/repo thuộc độc quyền 1 `SCREEN_BLUEPRINT` duy nhất."""
    token_owners: dict[str, set[str]] = {}
    for spec in blueprint_specs:
        code = str(spec.get("code") or "").strip()
        if not code:
            continue
        for tbl in spec.get("tables") or []:
            t_str = str(tbl).strip().upper()
            if t_str:
                token_owners.setdefault(t_str, set()).add(code)
        for key in ("services", "schemas", "engines", "repos"):
            for mod in spec.get(key) or []:
                m_str = str(mod).strip()
                if not m_str or m_str == "app.services.perm":
                    continue
                rel_py = m_str.replace(".", "/") + ".py"
                token_owners.setdefault(rel_py, set()).add(code)
                token_owners.setdefault(m_str, set()).add(code)

    by_screen: dict[str, list[str]] = {}
    for token, owners in token_owners.items():
        if len(owners) == 1:
            sole_owner = next(iter(owners))
            by_screen.setdefault(sole_owner, []).append(token)
    return {k: tuple(v) for k, v in by_screen.items()}


def _match_task_to_screens(
    match_corpus: str,
    blueprint_specs: Sequence[Mapping[str, Any]],
) -> list[str]:
    if not match_corpus.strip():
        return []

    clean_corpus = _strip_task_noise_sections(match_corpus)
    if not clean_corpus.strip():
        clean_corpus = match_corpus
    title_goal_slice = _extract_title_and_goal_slice(clean_corpus)

    explicit_file_or_code_hits: list[str] = []
    title_route_hits: list[str] = []
    body_route_hits: list[str] = []

    for spec in blueprint_specs:
        screen_code = str(spec.get("code") or "").strip()
        if not screen_code:
            continue

        # 1. Khớp trực tiếp mã SCR_* hoặc đường dẫn page_files / ui_components
        explicit_hit = False
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(screen_code)}(?![A-Za-z0-9_])", clean_corpus):
            explicit_hit = True

        if not explicit_hit:
            ui_files = list(spec.get("page_files") or []) + list(spec.get("ui_components") or [])
            for pf in ui_files:
                pf_str = str(pf).strip()
                if not pf_str:
                    continue
                if pf_str in clean_corpus or pf_str.replace("/", "\\") in clean_corpus:
                    explicit_hit = True
                    break
                basename = Path(pf_str).name
                if basename == "dashboard.py":
                    if re.search(r"pages[\\/]+dashboard\.py\b", clean_corpus, re.IGNORECASE):
                        explicit_hit = True
                        break
                elif basename and re.search(
                    rf"(?:app[\\/]+ui[\\/]+(?:pages|components)[\\/]+|(?<![A-Za-z0-9_/\\])){re.escape(basename)}(?![A-Za-z0-9_])",
                    clean_corpus,
                ):
                    if re.search(
                        rf"(?<![A-Za-z0-9_])(?:services|schemas|engine|repo)[\\/]+{re.escape(basename)}",
                        clean_corpus,
                    ) and not re.search(
                        rf"(?:pages|components)[\\/]+{re.escape(basename)}",
                        clean_corpus,
                    ):
                        continue
                    explicit_hit = True
                    break

        if explicit_hit:
            explicit_file_or_code_hits.append(screen_code)
            continue

        # 2. Khớp tuyến đường (route) trong tiêu đề/mục tiêu hoặc trong thân phạm vi
        for route in spec.get("routes") or []:
            route_str = str(route).strip()
            if not route_str:
                continue
            if _match_route_in_text(route_str, title_goal_slice):
                title_route_hits.append(screen_code)
                break
            if _match_route_in_text(route_str, clean_corpus):
                body_route_hits.append(screen_code)
                break

    if explicit_file_or_code_hits:
        return list(dict.fromkeys(explicit_file_or_code_hits + title_route_hits))

    if title_route_hits or body_route_hits:
        return list(dict.fromkeys(title_route_hits + body_route_hits))

    # 3. Fallback cho các task thuần DB Schema / Engine / Service không chạm trực tiếp file UI page
    unique_tokens_by_screen = _build_unique_domain_tokens(blueprint_specs)
    domain_hits: list[str] = []
    upper_corpus = clean_corpus.upper()
    for spec in blueprint_specs:
        screen_code = str(spec.get("code") or "").strip()
        tokens = unique_tokens_by_screen.get(screen_code) or ()
        for tok in tokens:
            if tok.isupper():
                if tok in upper_corpus and re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])",
                    upper_corpus,
                ):
                    domain_hits.append(screen_code)
                    break
            else:
                if tok in clean_corpus or tok.replace("/", "\\") in clean_corpus:
                    domain_hits.append(screen_code)
                    break

    return list(dict.fromkeys(domain_hits))


def scan_task_artifacts(
    repo_root: Path,
    blueprint_specs: Sequence[Mapping[str, Any]],
    *,
    include_task_items: bool = True,
) -> dict[str, Any]:
    """Quét `docs/tasks/NN-slug/` (bỏ qua `_template`, `_archive`), khử secret và ánh xạ màn hình."""
    tasks_dir = repo_root / "docs" / "tasks"
    if not tasks_dir.is_dir():
        return {"task_items": [], "tasks_by_screen": {}}

    file_names = ("task.md", "plan.md", "decisions.md", "checklist.md")
    file_name_set = frozenset(file_names)
    specs_codes_sig = tuple(str(s.get("code") or "") for s in blueprint_specs)
    root_key = str(repo_root.resolve())

    top_dirs: list[tuple[str, int, Path]] = []
    readme_sig: tuple[int, int] = (0, 0)
    with os.scandir(tasks_dir) as it:
        for entry in it:
            dname = entry.name
            if dname == "README.md" and entry.is_file(follow_symlinks=False):
                rst = entry.stat(follow_symlinks=False)
                readme_sig = (int(rst.st_mtime_ns), int(rst.st_size))
                continue
            if (
                dname in {"_template", "_archive"}
                or dname.startswith("_")
                or dname.startswith(".")
                or not entry.is_dir(follow_symlinks=False)
            ):
                continue
            dst = entry.stat(follow_symlinks=False)
            top_dirs.append((dname, int(dst.st_mtime_ns), Path(entry.path)))

    top_dirs.sort(key=lambda item: _task_folder_sort_key(item[0]))
    fast_top_sig: tuple[Any, ...] = (
        specs_codes_sig,
        readme_sig,
        tuple((item[0], item[1]) for item in top_dirs),
    )

    now_mono = time.perf_counter()
    cached = _TASK_ARTIFACTS_CACHE.get(root_key)
    if (
        cached is not None
        and len(top_dirs) > 15
        and cached[1] == fast_top_sig
        and (now_mono - cached[2]) < 2.0
    ):
        fast_items: list[dict[str, Any]] = json.loads(cached[3]) if include_task_items else []
        fast_by_screen: dict[str, list[dict[str, Any]]] = json.loads(cached[4])
        return {
            "task_items": fast_items,
            "tasks_by_screen": fast_by_screen,
        }

    folders_with_files: list[tuple[Path, dict[str, tuple[int, int]]]] = []
    for _dname, _dmtime, dpath in top_dirs:
        fmap: dict[str, tuple[int, int]] = {}
        with os.scandir(dpath) as sub_it:
            for sub_entry in sub_it:
                if sub_entry.name in file_name_set and sub_entry.is_file(follow_symlinks=False):
                    st = sub_entry.stat(follow_symlinks=False)
                    fmap[sub_entry.name] = (int(st.st_mtime_ns), int(st.st_size))
        if "task.md" in fmap:
            folders_with_files.append((dpath, fmap))

    sig_parts: list[Any] = [specs_codes_sig]
    for folder, fmap in folders_with_files:
        for fname in file_names:
            fsig = fmap.get(fname)
            if fsig is not None:
                sig_parts.append((folder.name, fname, fsig[0], fsig[1]))
    sig = tuple(sig_parts)

    if cached is not None and cached[0] == sig:
        _TASK_ARTIFACTS_CACHE[root_key] = (sig, fast_top_sig, now_mono, cached[3], cached[4])
        loaded_items: list[dict[str, Any]] = json.loads(cached[3]) if include_task_items else []
        loaded_by_screen: dict[str, list[dict[str, Any]]] = json.loads(cached[4])
        return {
            "task_items": loaded_items,
            "tasks_by_screen": loaded_by_screen,
        }

    task_items: list[dict[str, Any]] = []
    tasks_by_screen: dict[str, list[dict[str, Any]]] = {}
    used_codes: set[str] = set()

    for folder, fmap in folders_with_files:
        task_files: dict[str, str] = {}
        for fname in file_names:
            key = fname.replace(".", "_")
            if fname in fmap:
                fpath = folder / fname
                raw = fpath.read_text(encoding="utf-8").replace("\r\n", "\n").lstrip("\ufeff")
                task_files[key] = sanitize_kb_text(raw).strip()
            else:
                task_files[key] = ""

        task_md = task_files["task_md"]
        plan_md = task_files["plan_md"]
        title = _extract_task_title(task_md, folder.name)
        summary = _extract_task_summary(task_md, title, folder.name)
        content_md = task_md if len(task_md.strip()) >= 40 else f"{task_md}\n\nThư mục task: {folder.name}".strip()

        m_num = re.match(r"^(\d+)", folder.name)
        task_num: int | str = int(m_num.group(1)) if m_num else folder.name

        slug = re.sub(r"[^A-Z0-9]+", "_", folder.name.upper()).strip("_")[:74]
        if not slug:
            slug = "UNNAMED"
        code = f"TASK_{slug}"
        if code in used_codes:
            suffix_idx = 2
            while True:
                suffix = f"_{suffix_idx}"
                candidate = f"TASK_{slug[: 74 - len(suffix)]}{suffix}"
                if candidate not in used_codes:
                    code = candidate
                    break
                suffix_idx += 1
        used_codes.add(code)

        related_screens = _match_task_to_screens(f"{task_md}\n{plan_md}", blueprint_specs)

        task_items.append(
            {
                "code": code,
                "project_code": "RECONHUB",
                "title": title,
                "category": "PRD_SPEC_ADR",
                "scope_tier": "PROJECT_LOCAL",
                "stack_pack_code": None,
                "archetype_code": "TASK_ARTIFACT",
                "summary": summary,
                "content_md": content_md,
                "prompt_core_md": None,
                "business_pitfalls": [],
                "tech_pitfalls": [],
                "source_ref": _to_posix(folder / "task.md", repo_root),
                "meta": {
                    "artifact_kind": "TASK_ARTIFACT",
                    "task_dir": folder.name,
                    "task_num": task_num,
                    "related_screens": related_screens,
                    "task_files": task_files,
                },
            }
        )

        light_entry = {
            "code": code,
            "task_dir": folder.name,
            "task_num": task_num,
            "title": title,
        }
        for screen_code in related_screens:
            tasks_by_screen.setdefault(screen_code, []).append(light_entry)

    _TASK_ARTIFACTS_CACHE[root_key] = (
        sig,
        fast_top_sig,
        now_mono,
        json.dumps(task_items, ensure_ascii=False),
        json.dumps(tasks_by_screen, ensure_ascii=False),
    )
    return {
        "task_items": task_items if include_task_items else [],
        "tasks_by_screen": tasks_by_screen,
    }


def scan_screen_screenshots_manifest(repo_root: Path) -> dict[str, list[dict[str, Any]]]:
    """Đọc `docs/ai-playbook/screenshots/manifest.json` an toàn, chặn path traversal và file thiếu."""
    screenshots_dir = repo_root / "docs" / "ai-playbook" / "screenshots"
    manifest_path = screenshots_dir / "manifest.json"
    if not manifest_path.is_file():
        return {}

    root_key = str(repo_root.resolve())
    manifest_sig = _file_sig(manifest_path)
    cached_manifest = _SCREENSHOTS_MANIFEST_CACHE.get(root_key)
    if cached_manifest is not None and cached_manifest[0] == manifest_sig:
        loaded_shots: dict[str, list[dict[str, Any]]] = json.loads(cached_manifest[1])
        return loaded_shots

    try:
        raw_payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}

    entries: list[tuple[str | None, Mapping[str, Any]]] = []
    if isinstance(raw_payload, list):
        for item in raw_payload:
            if isinstance(item, Mapping):
                entries.append((None, item))
    elif isinstance(raw_payload, Mapping):
        for list_key in ("screenshots", "items"):
            val = raw_payload.get(list_key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, Mapping):
                        entries.append((None, item))
                break
        else:
            for sc_key, sc_items in raw_payload.items():
                if isinstance(sc_items, list):
                    for item in sc_items:
                        if isinstance(item, Mapping):
                            entries.append((str(sc_key), item))

    screenshots_root_resolved = screenshots_dir.resolve()
    grouped: dict[str, list[dict[str, Any]]] = {}

    for fallback_sc, entry in entries:
        screen_code = str(entry.get("screen_code") or fallback_sc or "").strip()
        rel_path_raw = entry.get("rel_path")
        if not screen_code or not isinstance(rel_path_raw, str):
            continue
        rel_path_clean = rel_path_raw.strip()
        if not rel_path_clean or "\x00" in rel_path_clean or "\\" in rel_path_clean:
            continue
        rel_path_obj = Path(rel_path_clean)
        if rel_path_obj.is_absolute() or ".." in rel_path_obj.parts or ".." in rel_path_clean:
            continue

        resolved = (screenshots_root_resolved / rel_path_obj).resolve()
        if not resolved.is_relative_to(screenshots_root_resolved) or not resolved.is_file():
            continue

        kind_raw = str(entry.get("kind") or "SCREEN").strip().upper()
        kind = kind_raw if kind_raw in {"SCREEN", "FEATURE", "MODAL"} else "SCREEN"
        item_record: dict[str, Any] = {
            "screen_code": screen_code,
            "rel_path": rel_path_obj.as_posix(),
            "filename": resolved.name,
            "kind": kind,
            "title": sanitize_kb_text(str(entry.get("title") or resolved.stem)),
            "caption": sanitize_kb_text(str(entry.get("caption") or "")),
        }
        for optional_key in ("theme", "viewport", "captured_at"):
            if entry.get(optional_key) is not None:
                item_record[optional_key] = sanitize_kb_text(str(entry[optional_key]))
        grouped.setdefault(screen_code, []).append(item_record)

    _SCREENSHOTS_MANIFEST_CACHE[root_key] = (manifest_sig, json.dumps(grouped, ensure_ascii=False))
    return grouped


def introspect_reconhub_repo(repo_root: Path) -> dict[str, Any]:
    """Tổng hợp toàn bộ metadata tĩnh của repository ReconHub thành một snapshot deterministic."""
    pages = scan_dash_pages(repo_root)
    menus = scan_menus(repo_root)
    lessons = scan_ai_memory_lessons(repo_root)
    rules_and_skills = scan_agent_rules_and_skills(repo_root)
    living_docs = scan_living_docs(repo_root)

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
        "living_docs": living_docs,
        "summary": {
            "total_pages": len(enriched_pages),
            "business_pages": sum(1 for p in enriched_pages if not p["is_auth_utility"]),
            "utility_pages": sum(1 for p in enriched_pages if p["is_auth_utility"]),
            "total_menus": len(menus),
            "active_lessons": sum(1 for item in lessons if item["status"] == "active"),
            "candidate_lessons": sum(1 for item in lessons if item["status"] == "candidate"),
            "total_rules": len(rules_and_skills["rules"]),
            "total_skills": len(rules_and_skills["skills"]),
            "total_living_docs": len(living_docs),
        },
    }



# ---------------------------------------------------------------------------
# Deep Screen Anatomy (5 khối giải phẫu màn hình từ Pure Python AST + Manifest)
# ---------------------------------------------------------------------------

_FORM_WIDGET_NAMES: frozenset[str] = frozenset(
    {
        "TextInput",
        "PasswordInput",
        "Textarea",
        "NumberInput",
        "Select",
        "MultiSelect",
        "Autocomplete",
        "Switch",
        "Checkbox",
        "DateTimePicker",
        "DatePickerInput",
        "SegmentedControl",
        "RadioGroup",
        "FileInput",
        "Upload",
    }
)

_FILTER_WIDGET_NAMES: frozenset[str] = frozenset(
    {
        "SegmentedControl",
        "Select",
        "MultiSelect",
        "DateTimePicker",
        "DatePickerInput",
    }
)

_BUTTON_CALL_NAMES: frozenset[str] = frozenset(
    {
        "Button",
        "ActionIcon",
        "button_primary",
        "button_danger",
        "button_subtle",
    }
)

_REGION_CLASS_KEYWORDS: tuple[str, ...] = (
    "page-root",
    "toolbar",
    "master-pane",
    "detail-pane",
    "workspace",
    "header",
    "footer",
    "wizard",
    "stepper",
    "split",
    "canvas",
    "tab-panel",
    "tabs-root",
    "sidebar",
    "kpi",
    "empty",
    "error-bar",
    "pane",
)


def _const_str_or_concat(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _const_str_or_concat(node.left)
        right = _const_str_or_concat(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _kw_map(call: ast.Call) -> dict[str, ast.AST]:
    return {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}


def _format_dash_id(node: ast.AST | None) -> str:
    if node is None:
        return ""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Dict):
        parts: dict[str, str] = {}
        for k_node, v_node in zip(node.keys, node.values, strict=False):
            k_str = _const_str(k_node)
            if not k_str:
                continue
            if isinstance(v_node, ast.Constant):
                parts[k_str] = str(v_node.value)
            elif isinstance(v_node, ast.Name):
                parts[k_str] = v_node.id
            else:
                parts[k_str] = "dynamic"
        if "type" in parts:
            suffix = ",".join(f"{k}={v}" for k, v in parts.items() if k != "type")
            return f"{parts['type']}[{suffix}]" if suffix else parts["type"]
        return "{" + ", ".join(f"{k}:{v}" for k, v in parts.items()) + "}"
    if isinstance(node, ast.JoinedStr):
        try:
            return sanitize_kb_text(ast.unparse(node))
        except Exception:
            return "dynamic-id"
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _extract_label_from_call(call: ast.Call, kw: dict[str, ast.AST]) -> str:
    for key in ("label", "title", "aria-label", "placeholder"):
        if key in kw:
            s = _const_str_or_concat(kw[key])
            if s:
                return sanitize_kb_text(s).strip()
    # Positional arg 0 for dmc.Button("Label", ...), button_primary("Label", ...)
    if call.args:
        s = _const_str_or_concat(call.args[0])
        if s:
            return sanitize_kb_text(s).strip()
    if "children" in kw:
        s = _const_str_or_concat(kw["children"])
        if s:
            return sanitize_kb_text(s).strip()
    return ""


def _extract_kw_str(kw: dict[str, ast.AST], key: str) -> str:
    node = kw.get(key)
    if node is None:
        return ""
    s = _const_str_or_concat(node)
    if s is not None:
        return sanitize_kb_text(s).strip()
    return ""


def _is_truthy_const(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _is_falsy_const(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is False


def _infer_widget_validation(widget: str, kw: dict[str, ast.AST]) -> str:
    rules: list[str] = []
    if _is_truthy_const(kw.get("withAsterisk")) or _is_truthy_const(kw.get("required")):
        rules.append("required")
    if _is_falsy_const(kw.get("allowDeselect")):
        rules.append("non-empty")
    for k in ("minLength", "maxLength", "min", "max", "accept"):
        val_node = kw.get(k)
        if isinstance(val_node, ast.Constant) and isinstance(val_node.value, (str, int, float, bool)):
            rules.append(f"{k}={val_node.value}")
    if not rules:
        return "optional" if widget not in {"Select", "SegmentedControl"} else "choice"
    return ", ".join(rules)


def _extract_toolbar_groups_from_nodes(
    items: list[ast.AST],
    func_defs: dict[str, ast.FunctionDef],
    depth: int = 0,
) -> list[list[str]]:
    groups: list[list[str]] = []
    current: list[str] = []

    def _flush() -> None:
        nonlocal current
        if current:
            groups.append(current)
            current = []

    for elt in items:
        if isinstance(elt, ast.Starred):
            elt = elt.value
        if isinstance(elt, ast.Constant) and isinstance(elt.value, str) and elt.value.strip() == "|":
            _flush()
            continue
        if not isinstance(elt, ast.Call):
            continue
        cname = _call_name(elt)
        kw = _kw_map(elt)
        if cname == "_toolbar_sep":
            _flush()
            continue
        if cname == "Divider" and _extract_kw_str(kw, "orientation") == "vertical":
            _flush()
            continue
        if cname == "Span":
            txt = _const_str_or_concat(elt.args[0]) if elt.args else _extract_kw_str(kw, "children")
            if txt and txt.strip() == "|":
                _flush()
                continue
        if cname in _BUTTON_CALL_NAMES:
            lbl = _extract_label_from_call(elt, kw) or _format_dash_id(kw.get("id"))
            if lbl and lbl not in current:
                current.append(lbl)
            continue
        # Handle html.A(..., children=dmc.Button(...)) or Group(children=[...])
        sub_children = kw.get("children")
        if isinstance(sub_children, ast.Call) and _call_name(sub_children) in _BUTTON_CALL_NAMES:
            sub_kw = _kw_map(sub_children)
            lbl = _extract_label_from_call(sub_children, sub_kw) or _format_dash_id(sub_kw.get("id"))
            if lbl and lbl not in current:
                current.append(lbl)
        elif isinstance(sub_children, (ast.List, ast.Tuple)) and depth < 3:
            sub_groups = _extract_toolbar_groups_from_nodes(list(sub_children.elts), func_defs, depth + 1)
            for sg in sub_groups:
                if len(sub_groups) > 1:
                    _flush()
                current.extend(x for x in sg if x not in current)
        elif isinstance(sub_children, ast.Call) and depth < 3:
            sub_name = _call_name(sub_children)
            if sub_name in func_defs:
                # inline simple helper returning button
                pass
    _flush()
    return groups


def _extract_modal_or_drawer_details(
    call: ast.Call,
    kind: str,
    func_defs: dict[str, ast.FunctionDef],
) -> dict[str, Any]:
    kw = _kw_map(call)
    comp_id = _format_dash_id(kw.get("id")) or f"unnamed-{kind.lower()}"
    title = _extract_kw_str(kw, "title") or comp_id

    fields: list[dict[str, str]] = []
    actions: list[str] = []
    seen_fields: set[tuple[str, str]] = set()
    seen_actions: set[str] = set()

    to_visit: list[ast.AST] = []
    if "children" in kw:
        to_visit.append(kw["children"])
    for a in call.args:
        to_visit.append(a)

    visited_funcs: set[str] = set()
    while to_visit:
        root_node = to_visit.pop(0)
        for sub in ast.walk(root_node):
            if not isinstance(sub, ast.Call):
                continue
            cname = _call_name(sub)
            skw = _kw_map(sub)
            if cname in _FORM_WIDGET_NAMES:
                fid = _format_dash_id(skw.get("id")) or cname
                flabel = _extract_label_from_call(sub, skw) or fid
                fkey = (fid, cname)
                if fkey not in seen_fields:
                    seen_fields.add(fkey)
                    fields.append({"id": fid, "widget": cname, "label": flabel})
            elif cname in _BUTTON_CALL_NAMES:
                albl = _extract_label_from_call(sub, skw) or _format_dash_id(skw.get("id"))
                if albl and albl not in seen_actions:
                    seen_actions.add(albl)
                    actions.append(albl)
            elif cname in func_defs and cname not in visited_funcs:
                visited_funcs.add(cname)
                to_visit.append(func_defs[cname])

    return {
        "id": comp_id,
        "kind": kind,
        "title": title,
        "fields": fields,
        "actions": actions,
    }


def _collect_dep_specs(node: ast.AST, dep_kind: str) -> list[str]:
    """Trích xuất danh sách `component_id.prop` cho Input/Output/State từ AST node."""
    results: list[str] = []
    if isinstance(node, ast.Call):
        cname = _call_name(node)
        if cname == dep_kind:
            kw = _kw_map(node)
            cid_node = node.args[0] if len(node.args) >= 1 else kw.get("component_id")
            prop_node = node.args[1] if len(node.args) >= 2 else kw.get("component_property")
            cid = _format_dash_id(cid_node)
            prop = _const_str(prop_node) or ""
            if cid and prop:
                results.append(f"{cid}.{prop}")
            elif cid:
                results.append(cid)
            return results
    for child in ast.iter_child_nodes(node):
        results.extend(_collect_dep_specs(child, dep_kind))
    return results


def _parse_callback_decorator_deps(dec: ast.Call) -> tuple[list[str], list[str], list[str], bool]:
    outputs: list[str] = []
    inputs: list[str] = []
    states: list[str] = []
    has_running = False

    for arg in dec.args:
        outputs.extend(_collect_dep_specs(arg, "Output"))
        inputs.extend(_collect_dep_specs(arg, "Input"))
        states.extend(_collect_dep_specs(arg, "State"))
    for kw in dec.keywords:
        if kw.arg in ("output", "outputs"):
            outputs.extend(_collect_dep_specs(kw.value, "Output"))
        elif kw.arg in ("input", "inputs"):
            inputs.extend(_collect_dep_specs(kw.value, "Input"))
        elif kw.arg in ("state", "states"):
            states.extend(_collect_dep_specs(kw.value, "State"))
        elif kw.arg == "running":
            has_running = True
    return (
        list(dict.fromkeys(inputs)),
        list(dict.fromkeys(states)),
        list(dict.fromkeys(outputs)),
        has_running,
    )


def _infer_side_effects(
    fn_node: ast.AST | None,
    outputs: list[str],
    *,
    has_running: bool = False,
    kind: str = "server",
    js_hint: str = "",
) -> list[str]:
    effects: list[str] = []
    if has_running:
        effects.append("loading_indicator")
    if any(out.endswith(".opened") for out in outputs):
        effects.append("modal_toggle")
    if any(out.endswith(".data") for out in outputs):
        effects.append("store_sync")
    if any(out.endswith((".href", ".pathname")) for out in outputs):
        effects.append("navigation")

    if kind == "clientside":
        low = js_hint.lower()
        if "copy" in low or "clipboard" in low:
            effects.append("clipboard_copy")
        if "grid" in low or "tabulator" in low or "table" in low:
            effects.append("tabulator_render")
        if "mermaid" in low:
            effects.append("diagram_render")
        return list(dict.fromkeys(effects or ["dom_sync"]))

    if fn_node is not None:
        for sub in ast.walk(fn_node):
            if not isinstance(sub, ast.Call):
                continue
            cname = _call_name(sub)
            if cname in {"toast_success", "toast_error", "toast_warning", "notify_success", "notify_error", "notify_warning"}:
                effects.append("toast_notification")
            elif cname in {"send_bytes", "send_file", "Download"}:
                effects.append("download")
            elif cname == "build_starter_kit_download_url":
                effects.append("download")
            elif cname in {"Loading", "Skeleton"}:
                effects.append("loading_indicator")

    return list(dict.fromkeys(effects))


_ATOMIC_UI_COMPONENTS: frozenset[str] = frozenset(
    {
        "__init__",
        "alert_box",
        "approval_delegation_drawer",
        "button",
        "code_block",
        "command_bar",
        "data_grid",
        "drawer",
        "empty_state",
        "error_state",
        "field",
        "file_drop",
        "filter_bar",
        "grid_defaults",
        "kpi_card",
        "lov_helpers",
        "master_detail",
        "modal_confirm",
        "notification",
        "page_header",
        "search_utils",
        "semantic_visuals",
        "skeleton_grid",
        "status_chip",
        "wizard_shell",
    }
)


def _scan_js_tabulator_grids(repo_root: Path) -> dict[str, Any]:
    """Quét toàn bộ `app/ui/assets/*.js` để trích xuất cấu trúc cột Tabulator chính xác."""
    assets_dir = repo_root / "app" / "ui" / "assets"
    if not assets_dir.is_dir():
        return {"by_grid_id": {}, "by_namespace": {}, "by_ns_cols": {}, "all_files": {}}

    js_files, sig = _scandir_files_sig(assets_dir, suffix=".js")
    root_key = str(repo_root.resolve())
    cached = _JS_GRIDS_CACHE.get(root_key)
    if cached is not None and cached[0] == sig:
        return cached[1]

    by_grid_id: dict[str, list[str]] = {}
    by_namespace: dict[str, list[dict[str, Any]]] = {}
    by_ns_cols: dict[str, list[str]] = {}
    all_files: dict[str, dict[str, Any]] = {}

    title_field_block_re = re.compile(
        r"\{[^{}]*?\btitle\s*:\s*([\"'])(?P<title>[^\"']+)\1[^{}]*?\bfield\s*:\s*([\"'])(?P<field>[^\"']+)\3"
        r"|\{[^{}]*?\bfield\s*:\s*([\"'])(?P<field2>[^\"']+)\5[^{}]*?\btitle\s*:\s*([\"'])(?P<title2>[^\"']+)\7",
        re.DOTALL,
    )
    tab_call_re = re.compile(r"new\s+(?:window\.)?Tabulator\s*\(\s*([^,\)]+)")
    quoted_sel_re = re.compile(r"""^["']#?([A-Za-z0-9_-]+)["']$""")
    ident_re = re.compile(r"""^(?:#\s*\+\s*)?([A-Za-z_$][A-Za-z0-9_$]*)$""")
    grid_like_id_re = re.compile(r"""^[A-Za-z0-9_-]*(?:grid|tabulator|table)[A-Za-z0-9_-]*$""", re.IGNORECASE)
    hash_grid_re = re.compile(r"""#([a-zA-Z0-9_-]*(?:grid|tabulator|table)[a-zA-Z0-9_-]*)""")
    window_ns_re = re.compile(r"""window\.([a-zA-Z0-9_]+)\s*=\s*""")
    dash_ns_re = re.compile(r"""dash_clientside\.([a-zA-Z0-9_]+)\s*=\s*""")

    for js_path in js_files:
        txt = js_path.read_text(encoding="utf-8")
        if "Tabulator" not in txt:
            continue

        cols_global: list[str] = []
        for m in title_field_block_re.finditer(txt):
            t_val = sanitize_kb_text(m.group("title") or m.group("title2") or "").strip()
            f_val = (m.group("field") or m.group("field2") or "").strip()
            col_str = f"{t_val} ({f_val})" if (t_val and f_val) else (f_val or t_val)
            if col_str and col_str not in cols_global:
                cols_global.append(col_str)

        header_hash_ids = list(dict.fromkeys(hash_grid_re.findall(txt[:1000])))
        tab_matches = list(tab_call_re.finditer(txt))
        is_multi_table_file = len(tab_matches) > 1 or len(header_hash_ids) > 1

        grid_entries: list[dict[str, Any]] = []
        seen_file_grid_ids: set[str] = set()
        for idx, tm in enumerate(tab_matches):
            raw_arg = tm.group(1).strip()
            grid_id = ""

            # 1. Chỉ chấp nhận trực tiếp nếu đối số đầu là chuỗi literal ("#my-grid" / 'my-grid')
            qm = quoted_sel_re.match(raw_arg)
            if qm:
                grid_id = qm.group(1)
            else:
                # 2. Đối số là biến JS hoặc `"#" + varName` -> tìm `getElementById("...")` trong phạm vi hàm hiện tại
                pre_window = txt[max(0, tm.start() - 3000) : tm.start()]
                fn_bounds = list(
                    re.finditer(
                        r"(?:function\s+[A-Za-z0-9_]+\s*\(|[A-Za-z0-9_]+\s*:\s*function\s*\()",
                        pre_window,
                    )
                )
                fn_scope = pre_window[fn_bounds[-1].start() :] if fn_bounds else pre_window
                idm = ident_re.match(raw_arg.replace('"', "").replace("'", ""))
                var_name = idm.group(1) if idm else ""
                if not var_name:
                    plus_m = re.match(r"""^["']#["']\s*\+\s*([A-Za-z_$][A-Za-z0-9_$]*)$""", raw_arg)
                    if plus_m:
                        var_name = plus_m.group(1)

                if var_name:
                    var_assign_re = re.compile(
                        rf"""(?:var|let|const)?\s*\b{re.escape(var_name)}\s*=\s*(?:document\.getElementById\(\s*["']([A-Za-z0-9_-]+)["']\s*\)|["']#?([A-Za-z0-9_-]+)["'])"""
                    )
                    vm = list(var_assign_re.finditer(fn_scope))
                    if vm:
                        grid_id = vm[-1].group(1) or vm[-1].group(2) or ""

                if not grid_id:
                    el_hits = [
                        hid
                        for hid in re.findall(
                            r"""getElementById\s*\(\s*["']([A-Za-z0-9_-]+)["']\s*\)""",
                            fn_scope,
                        )
                        if grid_like_id_re.match(hid)
                    ]
                    if el_hits:
                        grid_id = el_hits[-1]

            next_fn_m = re.search(
                r"\n {0,8}function\s+[a-zA-Z0-9_]+\s*\(",
                txt[tm.end() :],
            )
            next_fn_pos = (tm.end() + next_fn_m.start()) if next_fn_m else len(txt)
            next_tab_pos = tab_matches[idx + 1].start() if idx + 1 < len(tab_matches) else len(txt)
            end_pos = min(next_fn_pos, next_tab_pos, tm.end() + 12000)
            local_slice = txt[tm.start() : end_pos]
            local_cols: list[str] = []
            for m in title_field_block_re.finditer(local_slice):
                t_val = sanitize_kb_text(m.group("title") or m.group("title2") or "").strip()
                f_val = (m.group("field") or m.group("field2") or "").strip()
                col_str = f"{t_val} ({f_val})" if (t_val and f_val) else (f_val or t_val)
                if col_str and col_str not in local_cols:
                    local_cols.append(col_str)

            if not local_cols:
                helper_m = re.search(r"columns\s*:\s*([a-zA-Z0-9_]+)\s*\(", local_slice)
                if helper_m:
                    hname = helper_m.group(1)
                    fn_m = re.search(rf"function\s+{re.escape(hname)}\s*\(", txt)
                    if fn_m:
                        fn_slice = txt[fn_m.start() : min(len(txt), fn_m.start() + 3500)]
                        for m in title_field_block_re.finditer(fn_slice):
                            t_val = sanitize_kb_text(m.group("title") or m.group("title2") or "").strip()
                            f_val = (m.group("field") or m.group("field2") or "").strip()
                            col_str = f"{t_val} ({f_val})" if (t_val and f_val) else (f_val or t_val)
                            if col_str and col_str not in local_cols:
                                local_cols.append(col_str)

            # Không gán bừa cols_global của cả file cho từng bảng con khi file có nhiều bảng Tabulator
            cols = local_cols if is_multi_table_file else (local_cols or cols_global)

            if grid_id:
                if grid_id not in by_grid_id or len(cols) > len(by_grid_id[grid_id]):
                    by_grid_id[grid_id] = cols
                if grid_id not in seen_file_grid_ids:
                    seen_file_grid_ids.add(grid_id)
                    grid_entries.append({"id": grid_id, "engine": "tabulator", "columns": cols})

        # Chỉ dùng header comment `#<grid-id>` khi file chỉ quản lý đúng 1 bảng duy nhất
        if len(header_hash_ids) == 1 and not is_multi_table_file:
            hid = header_hash_ids[0]
            if hid not in by_grid_id and cols_global:
                by_grid_id[hid] = cols_global

        namespaces = [
            n
            for n in (window_ns_re.findall(txt) + dash_ns_re.findall(txt))
            if n not in {"dash_clientside", "Tabulator", "set_props", "no_update", "reconLazy"}
        ]
        for ns in namespaces:
            if grid_entries:
                by_namespace[ns] = grid_entries
            if not is_multi_table_file and cols_global:
                by_ns_cols[ns] = cols_global

        all_files[js_path.name] = {
            "namespaces": namespaces,
            "grids": grid_entries,
            "columns": [] if is_multi_table_file else cols_global,
        }

    result = {
        "by_grid_id": by_grid_id,
        "by_namespace": by_namespace,
        "by_ns_cols": by_ns_cols,
        "all_files": all_files,
    }
    _JS_GRIDS_CACHE[root_key] = (sig, result)
    return result


def _resolve_ast_service_call(
    call_node: ast.Call,
    imported_service_syms: Mapping[str, str],
    imported_service_mod_aliases: Mapping[str, str],
    imported_service_mods: set[str],
) -> str | None:
    fn = call_node.func
    if isinstance(fn, ast.Name) and fn.id in imported_service_syms:
        return imported_service_syms[fn.id]
    if isinstance(fn, ast.Attribute):
        if isinstance(fn.value, ast.Name) and fn.value.id in imported_service_mod_aliases:
            return f"{imported_service_mod_aliases[fn.value.id]}.{fn.attr}"
        try:
            dotted = ast.unparse(fn.value).strip()
        except Exception:
            dotted = ""
        if dotted in imported_service_mods:
            return f"{dotted}.{fn.attr}"
    return None


def _collect_module_imports(
    tree: ast.Module,
) -> tuple[
    set[str],
    dict[str, str],
    dict[str, str],
    set[str],
    dict[str, set[str]],
    set[str],
    set[str],
]:
    imported_service_mods: set[str] = set()
    imported_service_syms: dict[str, str] = {}
    imported_service_mod_aliases: dict[str, str] = {}
    imported_schema_mods: set[str] = set()
    imported_schema_syms: dict[str, set[str]] = {}
    imported_component_mods: set[str] = set()
    imported_component_syms: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module == "app.services":
                for alias in node.names:
                    if alias.name == "service" or alias.name.startswith("_"):
                        continue
                    mod_full = f"app.services.{alias.name}"
                    imported_service_mods.add(mod_full)
                    imported_service_mod_aliases[alias.asname or alias.name] = mod_full
            elif node.module.startswith("app.services."):
                imported_service_mods.add(node.module)
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    local = alias.asname or alias.name
                    imported_service_syms[local] = f"{node.module}.{alias.name}"
            elif node.module == "app.schemas":
                for alias in node.names:
                    if not alias.name.startswith("_"):
                        imported_schema_mods.add(f"app.schemas.{alias.name}")
            elif node.module.startswith("app.schemas."):
                imported_schema_mods.add(node.module)
                sym_set = imported_schema_syms.setdefault(node.module, set())
                for alias in node.names:
                    if alias.name != "*":
                        sym_set.add(alias.name)
            elif node.module == "app.ui.components":
                for alias in node.names:
                    if alias.name not in _ATOMIC_UI_COMPONENTS and not alias.name.startswith("_"):
                        imported_component_mods.add(f"app.ui.components.{alias.name}")
            elif node.module.startswith("app.ui.components."):
                comp_stem = node.module.rsplit(".", 1)[-1]
                if comp_stem not in _ATOMIC_UI_COMPONENTS:
                    imported_component_mods.add(node.module)
                    for alias in node.names:
                        if alias.name != "*":
                            imported_component_syms.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("app.services."):
                    imported_service_mods.add(alias.name)
                    if alias.asname:
                        imported_service_mod_aliases[alias.asname] = alias.name
                elif alias.name.startswith("app.schemas."):
                    imported_schema_mods.add(alias.name)
                elif alias.name.startswith("app.ui.components."):
                    comp_stem = alias.name.rsplit(".", 1)[-1]
                    if comp_stem not in _ATOMIC_UI_COMPONENTS:
                        imported_component_mods.add(alias.name)

    return (
        imported_service_mods,
        imported_service_syms,
        imported_service_mod_aliases,
        imported_schema_mods,
        imported_schema_syms,
        imported_component_mods,
        imported_component_syms,
    )


def _scan_ui_module_ast_cached(
    mod_path: Path,
    js_index: dict[str, Any],
) -> dict[str, Any]:
    """Quét AST cho 1 module UI (`app/ui/pages/*.py` hoặc composite `app/ui/components/*.py`)."""
    resolved = str(mod_path.resolve())
    mtime_ns, size = _file_sig(mod_path)
    cache_key = (resolved, mtime_ns, size)
    cached = _UI_MOD_AST_CACHE.get(cache_key)
    if cached is not None:
        return cached

    tree = _parse_python_ast_cached(mod_path)
    source_text = mod_path.read_text(encoding="utf-8")

    top_func_defs: dict[str, ast.FunctionDef] = {
        n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)
    }
    all_func_defs: dict[str, ast.FunctionDef] = {}
    for walked_fn in ast.walk(tree):
        if isinstance(walked_fn, ast.FunctionDef) and walked_fn.name not in all_func_defs:
            all_func_defs[walked_fn.name] = walked_fn

    module_menu_code: str | None = None
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name) and target.id == "MENU_CODE":
                    module_menu_code = _const_str(stmt.value) or module_menu_code
        elif isinstance(stmt, ast.AnnAssign):
            if isinstance(stmt.target, ast.Name) and stmt.target.id == "MENU_CODE":
                module_menu_code = _const_str(stmt.value) or module_menu_code

    (
        imported_service_mods,
        imported_service_syms,
        imported_service_mod_aliases,
        imported_schema_mods,
        imported_schema_syms,
        imported_component_mods,
        imported_component_syms,
    ) = _collect_module_imports(tree)

    js_namespaces: set[str] = set()
    for m in re.finditer(r"window\.([a-zA-Z0-9_]+)", source_text):
        ns = m.group(1)
        if ns not in {"dash_clientside", "Tabulator", "reconLazy", "location"}:
            js_namespaces.add(ns)

    js_init_bindings: dict[str, str] = {}
    for m_init in re.finditer(
        r"""window\.([A-Za-z0-9_]+)\.init\s*\(\s*["']([A-Za-z0-9_-]+)["']""",
        source_text,
    ):
        js_init_bindings[m_init.group(2)] = m_init.group(1)

    regions: list[str] = []
    toolbar_groups: list[list[str]] = []
    filters: list[dict[str, str]] = []
    tabs: list[dict[str, str]] = []
    grids: list[dict[str, Any]] = []
    modals_and_drawers: list[dict[str, Any]] = []
    form_fields: list[dict[str, str]] = []
    page_gate_menus: list[str] = []
    effective_menu_codes: list[str] = []
    has_effective_menus_call = False
    has_is_admin_check = False

    seen_regions: set[str] = set()
    seen_filters: set[str] = set()
    seen_tabs: set[tuple[str, str]] = set()
    seen_modals: set[str] = set()
    seen_fields: set[tuple[str, str]] = set()
    seen_grids: set[str] = set()

    modal_func_names = {
        fname for fname in top_func_defs if "modal" in fname.lower() or "drawer" in fname.lower()
    }
    skip_grid_tokens = (
        "wrap",
        "sink",
        "dummy",
        "toolbar",
        "pager",
        "footer",
        "header",
        "filter",
        "meta-grid",
        "pitfall-grid",
        "anatomy-kv-grid",
        "shot-grid",
        "kpi-grid",
        "stat-grid",
    )
    by_ns_cols: Mapping[str, list[str]] = js_index.get("by_ns_cols") or {}

    for walked in ast.walk(tree):
        if isinstance(walked, ast.Compare):
            if any(isinstance(op, (ast.In, ast.NotIn)) for op in walked.ops):
                if any(
                    isinstance(comp, ast.Call) and _call_name(comp) == "effective_menus"
                    for comp in walked.comparators
                ):
                    has_effective_menus_call = True
                    m_lit = _const_str(walked.left)
                    if m_lit is None and isinstance(walked.left, ast.Name) and walked.left.id == "MENU_CODE":
                        m_lit = module_menu_code
                    if m_lit and m_lit not in effective_menu_codes:
                        effective_menu_codes.append(m_lit)

        if not isinstance(walked, ast.Call):
            continue

        cname = _call_name(walked)
        kw = _kw_map(walked)

        if cname == "page_gate" and len(walked.args) >= 2:
            arg1 = walked.args[1]
            m_arg = _const_str(arg1)
            if m_arg is None and isinstance(arg1, ast.Name) and arg1.id == "MENU_CODE":
                m_arg = module_menu_code
            if m_arg and m_arg not in page_gate_menus:
                page_gate_menus.append(m_arg)
        elif cname == "effective_menus":
            has_effective_menus_call = True
        elif cname in {"is_admin", "has_role", "_is_admin"}:
            has_is_admin_check = True
        elif cname == "ClientsideFunction":
            ns = _extract_kw_str(kw, "namespace")
            if ns:
                js_namespaces.add(ns)

        cls_val = _extract_kw_str(kw, "className")
        if cls_val:
            for tok in cls_val.split():
                if any(k in tok for k in _REGION_CLASS_KEYWORDS):
                    if tok not in seen_regions:
                        seen_regions.add(tok)
                        regions.append(tok)

        if cname in {"Stepper", "AppShell"} and cname not in seen_regions:
            seen_regions.add(cname)
            regions.append(cname)

        if cname in {"TabsTab", "Tab"}:
            lbl = _extract_label_from_call(walked, kw)
            val = _extract_kw_str(kw, "value")
            if (val or lbl) and (val, lbl) not in seen_tabs:
                seen_tabs.add((val, lbl))
                tabs.append({"value": val or lbl, "label": lbl or val})

        if cname in {"Modal", "Drawer"}:
            md = _extract_modal_or_drawer_details(walked, cname, all_func_defs)
            if md["id"] not in seen_modals:
                seen_modals.add(md["id"])
                modals_and_drawers.append(md)
        elif cname == "render_delegation_drawer":
            prefix = _extract_kw_str(kw, "prefix") or "delegation"
            did = f"{prefix}-delegation-drawer"
            if did not in seen_modals:
                seen_modals.add(did)
                modals_and_drawers.append(
                    {
                        "id": did,
                        "kind": "Drawer",
                        "title": "Ủy quyền phê duyệt khi vắng mặt",
                        "fields": [
                            {"id": f"{prefix}-dlg-delegate", "widget": "Select", "label": "Người nhận ủy quyền"},
                            {"id": f"{prefix}-dlg-from", "widget": "TextInput", "label": "Từ thời điểm"},
                            {"id": f"{prefix}-dlg-to", "widget": "TextInput", "label": "Đến thời điểm"},
                            {"id": f"{prefix}-dlg-reason", "widget": "Textarea", "label": "Lý do ủy quyền"},
                        ],
                        "actions": ["Lưu ủy quyền", "Hủy ủy quyền"],
                    }
                )

        if cname == "AgGrid":
            gid = _format_dash_id(kw.get("id")) or "ag-grid"
            cols: list[str] = []
            col_defs_node = kw.get("columnDefs")
            if isinstance(col_defs_node, ast.List):
                for col_el in col_defs_node.elts:
                    if isinstance(col_el, ast.Dict):
                        h_name = ""
                        f_name = ""
                        for ck, cv in zip(col_el.keys, col_el.values, strict=False):
                            k_str = _const_str(ck)
                            v_str = _const_str(cv)
                            if k_str == "headerName" and v_str:
                                h_name = sanitize_kb_text(v_str)
                            elif k_str == "field" and v_str:
                                f_name = v_str
                        col_label = f"{h_name} ({f_name})" if (h_name and f_name) else (f_name or h_name)
                        if col_label:
                            cols.append(col_label)
            if gid not in seen_grids:
                seen_grids.add(gid)
                grids.append({"id": gid, "engine": "ag-grid", "columns": cols})

        if cname == "Div":
            did = _format_dash_id(kw.get("id"))
            if did and not any(tok in did for tok in skip_grid_tokens):
                is_tab_div = (
                    did in js_index["by_grid_id"]
                    or did in js_init_bindings
                    or ("tabulator-host" in cls_val)
                    or ("tabulator" in did)
                    or did.endswith("-grid")
                )
                if is_tab_div:
                    js_cols = list(js_index["by_grid_id"].get(did) or [])
                    if not js_cols and did in js_init_bindings:
                        bound_ns = js_init_bindings[did]
                        js_cols = list(by_ns_cols.get(bound_ns) or [])
                    if did not in seen_grids and (
                        js_cols or "tabulator" in cls_val or "tabulator" in did or did in js_init_bindings
                    ):
                        seen_grids.add(did)
                        grids.append({"id": did, "engine": "tabulator", "columns": js_cols})

        if cname in _FORM_WIDGET_NAMES:
            fid = _format_dash_id(kw.get("id")) or cname
            flabel = _extract_label_from_call(walked, kw) or fid
            validation = _infer_widget_validation(cname, kw)
            if (fid, cname) not in seen_fields:
                seen_fields.add((fid, cname))
                form_fields.append(
                    {
                        "id": fid,
                        "widget": cname,
                        "label": flabel,
                        "validation": validation,
                    }
                )

        if cname == "page_header" and "actions" in kw and isinstance(kw["actions"], (ast.List, ast.Tuple)):
            ph_groups = _extract_toolbar_groups_from_nodes(list(kw["actions"].elts), top_func_defs)
            for pg in ph_groups:
                if pg and pg not in toolbar_groups:
                    toolbar_groups.append(pg)

    if has_effective_menus_call and module_menu_code and module_menu_code not in effective_menu_codes:
        effective_menu_codes.append(module_menu_code)

    for fname, fnode in top_func_defs.items():
        if fname in modal_func_names:
            continue
        local_lists: dict[str, list[ast.AST]] = {}
        for inner_node in ast.walk(fnode):
            if isinstance(inner_node, ast.Assign) and len(inner_node.targets) == 1 and isinstance(inner_node.targets[0], ast.Name):
                if isinstance(inner_node.value, (ast.List, ast.Tuple)):
                    local_lists[inner_node.targets[0].id] = list(inner_node.value.elts)
            elif isinstance(inner_node, ast.AnnAssign) and isinstance(inner_node.target, ast.Name):
                if isinstance(inner_node.value, (ast.List, ast.Tuple)):
                    local_lists[inner_node.target.id] = list(inner_node.value.elts)

        for sub in ast.walk(fnode):
            if not isinstance(sub, ast.Call):
                continue
            cname = _call_name(sub)
            kw = _kw_map(sub)
            cls_val = _extract_kw_str(kw, "className")

            if cname == "page_header" and "actions" in kw and isinstance(kw["actions"], ast.Name):
                elts = local_lists.get(kw["actions"].id)
                if elts:
                    ph_groups = _extract_toolbar_groups_from_nodes(elts, top_func_defs)
                    for pg in ph_groups:
                        if pg and pg not in toolbar_groups:
                            toolbar_groups.append(pg)

            ch_node = kw.get("children")
            ch_elts: list[ast.AST] = list(ch_node.elts) if isinstance(ch_node, (ast.List, ast.Tuple)) else []
            if cname in {"Div", "Group"} and (
                any(k in cls_val for k in ("toolbar", "header-actions", "action-bar", "command-bar"))
                or any(isinstance(c, ast.Call) and _call_name(c) == "_toolbar_sep" for c in ch_elts)
            ):
                elts_list: list[ast.AST] | None = ch_elts if ch_elts else None
                if elts_list is None and isinstance(ch_node, ast.Name) and ch_node.id in local_lists:
                    elts_list = local_lists[ch_node.id]
                if elts_list:
                    tgroups = _extract_toolbar_groups_from_nodes(elts_list, top_func_defs)
                    for tg in tgroups:
                        if tg and tg not in toolbar_groups:
                            toolbar_groups.append(tg)

            if cname in _FILTER_WIDGET_NAMES or (
                cname == "TextInput"
                and (
                    "search" in _format_dash_id(kw.get("id")).lower()
                    or "filter" in _format_dash_id(kw.get("id")).lower()
                    or "tìm" in _extract_label_from_call(sub, kw).lower()
                )
            ):
                fid = _format_dash_id(kw.get("id"))
                low_id = fid.lower()
                if fid and not any(tok in low_id for tok in ("-ed-", "-prom-", "-exp-", "-imp-", "-modal-")):
                    if (
                        "filter" in low_id
                        or "search" in low_id
                        or "view-mode" in low_id
                        or fname == "layout"
                        or "_tab" in fname
                    ):
                        if fid not in seen_filters:
                            seen_filters.add(fid)
                            filters.append(
                                {
                                    "id": fid,
                                    "kind": "SearchInput" if cname == "TextInput" else cname,
                                    "label": _extract_label_from_call(sub, kw) or fid,
                                }
                            )

    # Enrich grids from referenced JS namespaces (chỉ lấy các bảng DOM thật, không đẻ bảng ảo trùng tên file JS)
    for ns in sorted(js_namespaces):
        for g in js_index["by_namespace"].get(ns, []):
            gid = str(g.get("id") or "")
            if gid and gid not in seen_grids:
                seen_grids.add(gid)
                grids.append(
                    {
                        "id": gid,
                        "engine": "tabulator",
                        "columns": list(g.get("columns") or []),
                    }
                )

    # Trích xuất đồ thị gọi hàm nội bộ & service_calls cho từng FunctionDef
    fn_direct_svcs: dict[str, list[str]] = {}
    fn_called_names: dict[str, list[str]] = {}
    all_called_service_syms: dict[str, str] = dict(imported_service_syms)
    all_called_identifiers: set[str] = set()

    for walked_call in ast.walk(tree):
        if isinstance(walked_call, ast.Call):
            cn = _call_name(walked_call)
            if cn:
                all_called_identifiers.add(cn)
            resolved_svc = _resolve_ast_service_call(
                walked_call,
                imported_service_syms,
                imported_service_mod_aliases,
                imported_service_mods,
            )
            if resolved_svc:
                all_called_service_syms[resolved_svc.rsplit(".", 1)[-1]] = resolved_svc

    for fname, fnode in all_func_defs.items():
        d_svcs: list[str] = []
        c_names: list[str] = []
        for sub in ast.walk(fnode):
            if not isinstance(sub, ast.Call):
                continue
            resolved_svc = _resolve_ast_service_call(
                sub,
                imported_service_syms,
                imported_service_mod_aliases,
                imported_service_mods,
            )
            if resolved_svc:
                if resolved_svc not in d_svcs:
                    d_svcs.append(resolved_svc)
                continue
            cn = _call_name(sub)
            if cn and cn != fname and cn not in c_names:
                c_names.append(cn)
        fn_direct_svcs[fname] = d_svcs
        fn_called_names[fname] = c_names

    # Interaction Matrix (@callback & clientside_callback, kể cả nested bên trong register_*_callbacks)
    raw_callbacks: list[dict[str, Any]] = []
    for walked in ast.walk(tree):
        if isinstance(walked, ast.FunctionDef):
            cb_dec: ast.Call | None = None
            for dec in walked.decorator_list:
                if isinstance(dec, ast.Call) and _call_name(dec) == "callback":
                    cb_dec = dec
                    break
            if cb_dec is None:
                continue
            triggers, states, outputs, has_running = _parse_callback_decorator_deps(cb_dec)
            side_effects = _infer_side_effects(walked, outputs, has_running=has_running, kind="server")
            raw_callbacks.append(
                {
                    "callback_fn": walked.name,
                    "kind": "server",
                    "triggers": triggers,
                    "states": states,
                    "direct_service_calls": list(fn_direct_svcs.get(walked.name) or []),
                    "called_helpers": list(fn_called_names.get(walked.name) or []),
                    "outputs": outputs,
                    "side_effects": side_effects,
                }
            )
        elif isinstance(walked, ast.Expr) and isinstance(walked.value, ast.Call):
            if _call_name(walked.value) == "clientside_callback":
                call = walked.value
                js_fn = call.args[0] if call.args else _kw_map(call).get("clientside_function")
                cb_name = "clientside_inline"
                js_hint = ""
                if isinstance(js_fn, ast.Call) and _call_name(js_fn) == "ClientsideFunction":
                    fkw = _kw_map(js_fn)
                    ns = _extract_kw_str(fkw, "namespace")
                    fn_s = _extract_kw_str(fkw, "function_name")
                    cb_name = f"{ns}.{fn_s}" if ns and fn_s else (fn_s or cb_name)
                    js_hint = cb_name
                elif js_fn is not None:
                    raw_js = _const_str_or_concat(js_fn) or ""
                    js_hint = raw_js
                    wm = re.search(r"window\.([a-zA-Z0-9_]+\.[a-zA-Z0-9_]+)", raw_js)
                    if wm:
                        cb_name = wm.group(1)

                dep_call = ast.Call(func=call.func, args=call.args[1:], keywords=call.keywords)
                triggers, states, outputs, has_running = _parse_callback_decorator_deps(dep_call)
                side_effects = _infer_side_effects(
                    None, outputs, has_running=has_running, kind="clientside", js_hint=js_hint
                )
                raw_callbacks.append(
                    {
                        "callback_fn": cb_name,
                        "kind": "clientside",
                        "triggers": triggers,
                        "states": states,
                        "direct_service_calls": [],
                        "called_helpers": [],
                        "outputs": outputs,
                        "side_effects": side_effects,
                    }
                )

    mod_result = {
        "regions": regions,
        "toolbar_groups": toolbar_groups,
        "filters": filters,
        "tabs": tabs,
        "grids": grids,
        "modals_and_drawers": modals_and_drawers,
        "form_fields": form_fields,
        "raw_callbacks": raw_callbacks,
        "fn_direct_svcs": fn_direct_svcs,
        "fn_called_names": fn_called_names,
        "all_called_identifiers": sorted(all_called_identifiers),
        "imported_service_mods": sorted(imported_service_mods),
        "imported_service_syms": all_called_service_syms,
        "imported_schema_mods": sorted(imported_schema_mods),
        "imported_schema_syms": {k: sorted(v) for k, v in imported_schema_syms.items()},
        "imported_component_mods": sorted(imported_component_mods),
        "imported_component_syms": sorted(imported_component_syms),
        "page_gate_menus": page_gate_menus,
        "effective_menu_codes": effective_menu_codes,
        "has_is_admin_check": has_is_admin_check,
        "has_top_level_callbacks": any(
            isinstance(n, ast.FunctionDef)
            and any(isinstance(d, ast.Call) and _call_name(d) == "callback" for d in n.decorator_list)
            for n in tree.body
        ),
    }
    _UI_MOD_AST_CACHE[cache_key] = mod_result
    return mod_result


def _resolve_transitive_service_calls(
    start_svcs: Sequence[str],
    start_helpers: Sequence[str],
    fn_direct_svcs: Mapping[str, Sequence[str]],
    fn_called_names: Mapping[str, Sequence[str]],
    *,
    max_depth: int = 3,
) -> list[str]:
    """Truyền bắc cầu `service_calls` từ chuỗi hàm helper nội bộ/component lên `@callback` (tối đa `max_depth` cấp)."""
    collected: list[str] = list(dict.fromkeys(start_svcs))
    frontier: list[str] = [h for h in start_helpers if h in fn_direct_svcs or h in fn_called_names]
    visited: set[str] = set()
    depth = 0
    while frontier and depth < max_depth:
        next_frontier: list[str] = []
        for hname in frontier:
            if hname in visited:
                continue
            visited.add(hname)
            for svc in fn_direct_svcs.get(hname) or ():
                if svc not in collected:
                    collected.append(svc)
            for sub_h in fn_called_names.get(hname) or ():
                if sub_h not in visited and (sub_h in fn_direct_svcs or sub_h in fn_called_names):
                    next_frontier.append(sub_h)
        frontier = next_frontier
        depth += 1
    return collected


def _scan_route_module_cached(route_path: Path) -> dict[str, Any]:
    """Quét AST Flask Blueprint (`app/routes/*_routes.py`) trích xuất REST/SSE endpoints cho màn dùng JS client."""
    resolved = str(route_path.resolve())
    mtime_ns, size = _file_sig(route_path)
    cache_key = (resolved, mtime_ns, size)
    cached = _ROUTE_MOD_CACHE.get(cache_key)
    if cached is not None:
        return cached

    tree = _parse_python_ast_cached(route_path)
    (
        imported_service_mods,
        imported_service_syms,
        imported_service_mod_aliases,
        imported_schema_mods,
        imported_schema_syms,
        _comp_mods,
        _comp_syms,
    ) = _collect_module_imports(tree)

    endpoints: list[dict[str, Any]] = []
    called_service_syms: dict[str, str] = dict(imported_service_syms)
    effective_menu_codes: list[str] = []

    for walked in ast.walk(tree):
        if isinstance(walked, ast.Compare) and any(isinstance(op, (ast.In, ast.NotIn)) for op in walked.ops):
            if any(
                isinstance(comp, ast.Call) and _call_name(comp) == "effective_menus"
                for comp in walked.comparators
            ):
                m_lit = _const_str(walked.left)
                if m_lit and m_lit not in effective_menu_codes:
                    effective_menu_codes.append(m_lit)

    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        route_specs: list[tuple[str, list[str]]] = []
        for dec in node.decorator_list:
            if isinstance(dec, ast.Call) and _call_name(dec) == "route" and dec.args:
                rpath = _const_str(dec.args[0])
                if not rpath:
                    continue
                dkw = _kw_map(dec)
                methods: list[str] = ["GET"]
                m_node = dkw.get("methods")
                if isinstance(m_node, (ast.List, ast.Tuple)):
                    parsed_m = [_const_str(x) for x in m_node.elts]
                    clean_m = [m.upper() for m in parsed_m if m]
                    if clean_m:
                        methods = clean_m
                route_specs.append((rpath, methods))
        if not route_specs:
            continue

        svc_calls: list[str] = []
        dto_states: list[str] = []
        is_sse = False
        is_download = False
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and sub.value == "text/event-stream":
                is_sse = True
            if not isinstance(sub, ast.Call):
                continue
            resolved_svc = _resolve_ast_service_call(
                sub,
                imported_service_syms,
                imported_service_mod_aliases,
                imported_service_mods,
            )
            if resolved_svc:
                if resolved_svc not in svc_calls:
                    svc_calls.append(resolved_svc)
                called_service_syms[resolved_svc.rsplit(".", 1)[-1]] = resolved_svc
            cname = _call_name(sub)
            if cname == "send_file":
                is_download = True
            elif cname == "model_validate" and isinstance(sub.func, ast.Attribute) and isinstance(sub.func.value, ast.Name):
                dto_name = sub.func.value.id
                if dto_name not in dto_states:
                    dto_states.append(dto_name)

        triggers = [f"{m} {rpath}" for rpath, methods in route_specs for m in methods]
        kind = "rest_sse" if is_sse else "rest_api"
        outputs = (
            ["SSE text/event-stream"]
            if is_sse
            else (["HTTP file download"] if is_download else ["JSON ServiceResult"])
        )
        effects = ["sse_stream"] if is_sse else (["download"] if is_download else ["json_response"])
        endpoints.append(
            {
                "callback_fn": node.name,
                "kind": kind,
                "triggers": triggers,
                "states": dto_states,
                "service_calls": svc_calls,
                "outputs": outputs,
                "side_effects": effects,
            }
        )

    res = {
        "endpoints": endpoints,
        "imported_service_mods": sorted(imported_service_mods),
        "imported_service_syms": called_service_syms,
        "imported_schema_mods": sorted(imported_schema_mods),
        "imported_schema_syms": {k: sorted(v) for k, v in imported_schema_syms.items()},
        "effective_menu_codes": effective_menu_codes,
    }
    _ROUTE_MOD_CACHE[cache_key] = res
    return res


def _find_js_client_route_files(repo_root: Path, page_path: Path) -> list[Path]:
    """Tìm file Flask route (`app/routes/*_routes.py`) phục vụ trực tiếp cho trang dùng JS client (vd `/chat`)."""
    routes_dir = repo_root / "app" / "routes"
    if not routes_dir.is_dir():
        return []
    stem = page_path.stem
    matched: list[Path] = []
    direct = routes_dir / f"{stem}_routes.py"
    if direct.is_file():
        matched.append(direct)

    js_asset = repo_root / "app" / "ui" / "assets" / f"{stem}.js"
    if js_asset.is_file():
        js_txt = js_asset.read_text(encoding="utf-8")
        api_prefixes = set(re.findall(r"""["'](/api/[A-Za-z0-9_/\-]+)""", js_txt))
        if api_prefixes:
            route_files, _ = _scandir_files_sig(
                routes_dir, suffix=".py", exclude_names=frozenset({"__init__.py"})
            )
            for rf in route_files:
                if rf in matched:
                    continue
                r_txt = rf.read_text(encoding="utf-8")
                if any(pref in r_txt for pref in api_prefixes):
                    matched.append(rf)
    return matched


def _scan_page_deep_ast_cached(repo_root: Path, page_path: Path, js_index: dict[str, Any]) -> dict[str, Any]:
    """Quét AST chuyên sâu cho 1 file trang Dash kèm composite UI components và REST endpoints liên kết."""
    base_mod = _scan_ui_module_ast_cached(page_path, js_index)

    comp_paths: list[Path] = []
    for comp_mod in base_mod["imported_component_mods"]:
        cpath = repo_root / (comp_mod.replace(".", "/") + ".py")
        if cpath.is_file():
            comp_paths.append(cpath)

    route_paths = _find_js_client_route_files(repo_root, page_path)

    dep_sigs = tuple(
        (str(p.resolve()), *_file_sig(p)) for p in [*comp_paths, *route_paths]
    )
    resolved = str(page_path.resolve())
    mtime_ns, size = _file_sig(page_path)
    cache_key = (resolved, mtime_ns, size, dep_sigs)
    cached = _PAGE_DEEP_CACHE.get(cache_key)
    if cached is not None:
        return cached

    regions = list(base_mod["regions"])
    toolbar_groups = list(base_mod["toolbar_groups"])
    filters = list(base_mod["filters"])
    tabs = list(base_mod["tabs"])
    grids = list(base_mod["grids"])
    modals_and_drawers = list(base_mod["modals_and_drawers"])
    form_fields = list(base_mod["form_fields"])
    page_gate_menus = list(base_mod["page_gate_menus"])
    effective_menu_codes = list(base_mod["effective_menu_codes"])
    has_is_admin_check = bool(base_mod["has_is_admin_check"])

    seen_regions = set(regions)
    seen_filters = {f["id"] for f in filters}
    seen_tabs = {(t["value"], t["label"]) for t in tabs}
    seen_grids = {g["id"] for g in grids}
    seen_modals = {m["id"] for m in modals_and_drawers}
    seen_fields = {(f["id"], f["widget"]) for f in form_fields}

    imported_service_mods: set[str] = set(base_mod["imported_service_mods"])
    imported_service_syms: dict[str, str] = dict(base_mod["imported_service_syms"])
    imported_schema_mods: set[str] = set(base_mod["imported_schema_mods"])
    imported_schema_syms: dict[str, set[str]] = {
        k: set(v) for k, v in base_mod["imported_schema_syms"].items()
    }

    combined_fn_svcs: dict[str, list[str]] = {
        k: list(v) for k, v in base_mod["fn_direct_svcs"].items()
    }
    combined_fn_calls: dict[str, list[str]] = {
        k: list(v) for k, v in base_mod["fn_called_names"].items()
    }
    page_called_ids = set(base_mod["all_called_identifiers"])

    extra_raw_callbacks: list[dict[str, Any]] = []
    for cpath in comp_paths:
        comp_data = _scan_ui_module_ast_cached(cpath, js_index)
        imported_service_mods.update(comp_data["imported_service_mods"])
        imported_service_syms.update(comp_data["imported_service_syms"])
        imported_schema_mods.update(comp_data["imported_schema_mods"])
        for smod, syms in comp_data["imported_schema_syms"].items():
            imported_schema_syms.setdefault(smod, set()).update(syms)
        if comp_data["has_is_admin_check"]:
            has_is_admin_check = True

        for fn_k, svcs_v in comp_data["fn_direct_svcs"].items():
            if fn_k not in combined_fn_svcs:
                combined_fn_svcs[fn_k] = list(svcs_v)
        for fn_k, calls_v in comp_data["fn_called_names"].items():
            if fn_k not in combined_fn_calls:
                combined_fn_calls[fn_k] = list(calls_v)

        for r in comp_data["regions"]:
            if r not in seen_regions:
                seen_regions.add(r)
                regions.append(r)
        for flt in comp_data["filters"]:
            if flt["id"] not in seen_filters:
                seen_filters.add(flt["id"])
                filters.append(flt)
        for tb in comp_data["tabs"]:
            tkey = (tb["value"], tb["label"])
            if tkey not in seen_tabs:
                seen_tabs.add(tkey)
                tabs.append(tb)
        for gr in comp_data["grids"]:
            if gr["id"] not in seen_grids:
                seen_grids.add(gr["id"])
                grids.append(gr)
        for md in comp_data["modals_and_drawers"]:
            if md["id"] not in seen_modals:
                seen_modals.add(md["id"])
                modals_and_drawers.append(md)
        for ff in comp_data["form_fields"]:
            fkey = (ff["id"], ff["widget"])
            if fkey not in seen_fields:
                seen_fields.add(fkey)
                form_fields.append(ff)

        registers_called = any(
            fn_name.startswith("register_") and fn_name in page_called_ids
            for fn_name in comp_data["fn_direct_svcs"]
        )
        if registers_called or comp_data["has_top_level_callbacks"]:
            extra_raw_callbacks.extend(comp_data["raw_callbacks"])

    interaction_matrix: list[dict[str, Any]] = []
    seen_cb_sigs: set[tuple[str, str, tuple[str, ...], tuple[str, ...]]] = set()
    for raw_cb in [*base_mod["raw_callbacks"], *extra_raw_callbacks]:
        resolved_svcs = (
            _resolve_transitive_service_calls(
                raw_cb["direct_service_calls"],
                raw_cb["called_helpers"],
                combined_fn_svcs,
                combined_fn_calls,
                max_depth=3,
            )
            if raw_cb["kind"] == "server"
            else []
        )
        for full_svc in resolved_svcs:
            imported_service_syms[full_svc.rsplit(".", 1)[-1]] = full_svc
        cb_sig = (
            str(raw_cb["callback_fn"]),
            str(raw_cb["kind"]),
            tuple(raw_cb["triggers"]),
            tuple(raw_cb["outputs"]),
        )
        if cb_sig in seen_cb_sigs:
            continue
        seen_cb_sigs.add(cb_sig)
        interaction_matrix.append(
            {
                "callback_fn": raw_cb["callback_fn"],
                "kind": raw_cb["kind"],
                "triggers": raw_cb["triggers"],
                "states": raw_cb["states"],
                "service_calls": resolved_svcs,
                "outputs": raw_cb["outputs"],
                "side_effects": raw_cb["side_effects"],
            }
        )

    for rpath in route_paths:
        rdata = _scan_route_module_cached(rpath)
        imported_service_mods.update(rdata["imported_service_mods"])
        imported_service_syms.update(rdata["imported_service_syms"])
        imported_schema_mods.update(rdata["imported_schema_mods"])
        for smod, syms in rdata["imported_schema_syms"].items():
            imported_schema_syms.setdefault(smod, set()).update(syms)
        for em in rdata["effective_menu_codes"]:
            if em not in effective_menu_codes:
                effective_menu_codes.append(em)
        for ep in rdata["endpoints"]:
            cb_sig = (
                str(ep["callback_fn"]),
                str(ep["kind"]),
                tuple(ep["triggers"]),
                tuple(ep["outputs"]),
            )
            if cb_sig not in seen_cb_sigs:
                seen_cb_sigs.add(cb_sig)
                interaction_matrix.append(ep)

    result = {
        "regions": regions,
        "toolbar_groups": toolbar_groups,
        "filters": filters,
        "tabs": tabs,
        "grids": grids,
        "modals_and_drawers": modals_and_drawers,
        "form_fields": form_fields,
        "interaction_matrix": interaction_matrix,
        "imported_service_mods": sorted(imported_service_mods),
        "imported_service_syms": imported_service_syms,
        "imported_schema_mods": sorted(imported_schema_mods),
        "imported_schema_syms": {k: sorted(v) for k, v in imported_schema_syms.items()},
        "page_gate_menus": page_gate_menus,
        "effective_menu_codes": effective_menu_codes,
        "has_is_admin_check": has_is_admin_check,
    }
    _PAGE_DEEP_CACHE[cache_key] = result
    return result


def _extract_field_constraints(value_node: ast.AST | None) -> str:
    if value_node is None:
        return "required"
    if isinstance(value_node, ast.Call) and _call_name(value_node) == "Field":
        parts: list[str] = []
        if value_node.args and isinstance(value_node.args[0], ast.Constant) and value_node.args[0].value is Ellipsis:
            parts.append("required")
        for kw in value_node.keywords:
            if kw.arg in {"min_length", "max_length", "ge", "le", "gt", "lt", "pattern"}:
                try:
                    parts.append(f"{kw.arg}={sanitize_kb_text(ast.unparse(kw.value))}")
                except Exception:
                    pass
            elif kw.arg == "default":
                if isinstance(kw.value, ast.Constant) and kw.value.value is Ellipsis:
                    parts.append("required")
                else:
                    try:
                        parts.append(f"default={sanitize_kb_text(ast.unparse(kw.value))}")
                    except Exception:
                        pass
            elif kw.arg == "default_factory":
                parts.append("default_factory")
        return ", ".join(parts) if parts else "validated"
    try:
        return f"default={sanitize_kb_text(ast.unparse(value_node))}"
    except Exception:
        return "optional"


def _scan_schema_module_cached(repo_root: Path, mod_name: str) -> list[dict[str, Any]]:
    """Quét AST `app/schemas/<mod>.py` trích xuất Pydantic BaseModel DTO và trường/ràng buộc."""
    rel = mod_name.replace(".", "/") + ".py"
    schema_path = repo_root / rel
    if not schema_path.is_file():
        return []
    resolved = str(schema_path.resolve())
    mtime_ns, size = _file_sig(schema_path)
    cache_key = (resolved, mtime_ns, size)
    cached = _SCHEMA_MOD_CACHE.get(cache_key)
    if cached is not None:
        return cached

    tree = _parse_python_ast_cached(schema_path)
    dtos: list[dict[str, Any]] = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        base_names = [_call_name(ast.Call(func=b, args=[], keywords=[])) if not isinstance(b, ast.Call) else "" for b in node.bases]
        raw_bases = [ast.unparse(b) for b in node.bases]
        if not any("BaseModel" in rb or "DTO" in rb for rb in raw_bases + base_names):
            continue
        fields: list[dict[str, str]] = []
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                fname = stmt.target.id
                if fname == "model_config" or fname.startswith("_"):
                    continue
                try:
                    ftype = sanitize_kb_text(ast.unparse(stmt.annotation))
                except Exception:
                    ftype = "Any"
                if ftype.startswith("ClassVar"):
                    continue
                constraints = _extract_field_constraints(stmt.value)
                fields.append(
                    {
                        "name": fname,
                        "type": ftype,
                        "constraints": constraints,
                    }
                )
        dtos.append(
            {
                "name": node.name,
                "module": mod_name,
                "fields": fields,
            }
        )

    _SCHEMA_MOD_CACHE[cache_key] = dtos
    return dtos


def _extract_audit_entities_from_node(node: ast.AST) -> list[str]:
    entities: list[str] = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and _call_name(sub) == "write_audit_log":
            kw = _kw_map(sub)
            ent_node = kw.get("entity") if "entity" in kw else (sub.args[1] if len(sub.args) >= 2 else None)
            ent = _const_str(ent_node)
            if ent and ent not in entities:
                entities.append(ent)
    return entities


def _scan_service_module_cached(repo_root: Path, mod_name: str) -> dict[str, Any]:
    """Quét AST `app/services/<mod>.py` trích xuất hàm @service, RBAC decorator, audit và schema imports."""
    rel = mod_name.replace(".", "/") + ".py"
    svc_path = repo_root / rel
    if not svc_path.is_file():
        return {"functions": [], "imported_schemas": {}, "has_is_admin": False}

    resolved = str(svc_path.resolve())
    mtime_ns, size = _file_sig(svc_path)
    cache_key = (resolved, mtime_ns, size)
    cached = _SERVICE_MOD_CACHE.get(cache_key)
    if cached is not None:
        return cached

    tree = _parse_python_ast_cached(svc_path)
    imported_schemas: dict[str, set[str]] = {}
    internal_audits: dict[str, list[str]] = {}
    functions: list[dict[str, Any]] = []
    has_is_admin = False

    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app.schemas"):
            sym_set = imported_schemas.setdefault(node.module, set())
            for alias in node.names:
                sym_set.add(alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("app.schemas"):
                    imported_schemas.setdefault(alias.name, set())
        elif isinstance(node, ast.FunctionDef) and node.name.startswith("_"):
            ents = _extract_audit_entities_from_node(node)
            if ents:
                internal_audits[node.name] = ents

    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name.startswith("_"):
            continue
        decorators: list[str] = []
        for dec in node.decorator_list:
            try:
                decorators.append(sanitize_kb_text(ast.unparse(dec)))
            except Exception:
                pass
        direct_audits = _extract_audit_entities_from_node(node)
        helper_audits: list[str] = []
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call):
                cn = _call_name(sub)
                if cn in internal_audits:
                    helper_audits.extend(internal_audits[cn])
                elif cn in {"is_admin", "require_role", "has_role"}:
                    has_is_admin = True
        all_audits = sorted(set(direct_audits + helper_audits))
        functions.append(
            {
                "name": node.name,
                "module": mod_name,
                "decorators": decorators,
                "writes_audit": bool(all_audits) or ("write_audit_log" in ast.dump(node)),
                "audit_entities": all_audits,
            }
        )

    result = {
        "functions": functions,
        "imported_schemas": {k: sorted(v) for k, v in imported_schemas.items()},
        "has_is_admin": has_is_admin,
    }
    _SERVICE_MOD_CACHE[cache_key] = result
    return result


def _scan_metadata_check_constraints(repo_root: Path) -> dict[str, list[dict[str, str]]]:
    """Quét AST `app/db/metadata.py` trích xuất toàn bộ `CheckConstraint` theo tên bảng."""
    meta_path = repo_root / "app" / "db" / "metadata.py"
    if not meta_path.is_file():
        return {}

    root_key = str(repo_root.resolve())
    sig = _file_sig(meta_path)
    cached = _METADATA_CHECKS_CACHE.get(root_key)
    if cached is not None and cached[0] == sig:
        return cached[1]

    tree = _parse_python_ast_cached(meta_path)
    checks_by_table: dict[str, list[dict[str, str]]] = {}

    for node in tree.body:
        val_node: ast.AST | None = None
        if isinstance(node, ast.Assign):
            val_node = node.value
        elif isinstance(node, ast.AnnAssign):
            val_node = node.value
        if not isinstance(val_node, ast.Call) or _call_name(val_node) != "Table":
            continue
        if not val_node.args:
            continue
        table_name = _const_str(val_node.args[0])
        if not table_name:
            continue

        table_checks: list[dict[str, str]] = []
        for arg in val_node.args[2:]:
            if isinstance(arg, ast.Call) and _call_name(arg) == "CheckConstraint":
                ck_kw = _kw_map(arg)
                sql_node = arg.args[0] if arg.args else ck_kw.get("sqltext")
                name_node = ck_kw.get("name") or (arg.args[1] if len(arg.args) >= 2 else None)
                sqltext = _const_str_or_concat(sql_node)
                if sqltext is None and sql_node is not None:
                    try:
                        sqltext = ast.unparse(sql_node)
                    except Exception:
                        sqltext = ""
                ck_name = _const_str(name_node) or f"ck_{table_name.lower()}_{len(table_checks) + 1}"
                if sqltext:
                    table_checks.append(
                        {
                            "name": sanitize_kb_text(ck_name),
                            "sqltext": sanitize_kb_text(sqltext),
                        }
                    )
        if table_checks:
            checks_by_table[table_name.upper()] = table_checks

    _METADATA_CHECKS_CACHE[root_key] = (sig, checks_by_table)
    return checks_by_table


def _load_schema_manifest_cached(repo_root: Path) -> dict[str, dict[str, Any]]:
    """Đọc `docs/data-model/schema-manifest.json` có cache theo mtime + size."""
    manifest_path = repo_root / "docs" / "data-model" / "schema-manifest.json"
    if not manifest_path.is_file():
        return {}

    root_key = str(repo_root.resolve())
    sig = _file_sig(manifest_path)
    cached = _MANIFEST_CACHE.get(root_key)
    if cached is not None and cached[0] == sig:
        return cached[1]

    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    by_name: dict[str, dict[str, Any]] = {}
    for tbl in raw.get("tables") or []:
        tname = str(tbl.get("name") or "").upper()
        if tname:
            by_name[tname] = tbl

    _MANIFEST_CACHE[root_key] = (sig, by_name)
    return by_name


def _build_mermaid_state_diagram(
    entity: str,
    states: list[str],
    transitions: list[dict[str, str]],
) -> str:
    lines = ["stateDiagram-v2"]
    if states:
        lines.append(f"    [*] --> {states[0]}")
    for tr in transitions:
        frm = tr["from_state"]
        to_st = tr["to_state"]
        evt = sanitize_kb_text(tr["event"])
        guard = sanitize_kb_text(tr["guard"])
        label = f"{evt} [{guard}]" if guard else evt
        lines.append(f"    {frm} --> {to_st} : {label}")
    return sanitize_kb_text("\n".join(lines))


def _sm(entity: str, states: list[str], transitions: list[tuple[str, str, str, str]]) -> dict[str, Any]:
    trans_dicts = [
        {
            "from_state": f,
            "event": sanitize_kb_text(e),
            "to_state": t,
            "guard": sanitize_kb_text(g),
        }
        for f, e, t, g in transitions
    ]
    return {
        "entity": entity,
        "states": list(states),
        "transitions": trans_dicts,
        "mermaid": _build_mermaid_state_diagram(entity, states, trans_dicts),
    }


_SCREEN_STATE_MACHINES: dict[str, dict[str, Any]] = {
    "SCR_DASHBOARD": _sm(
        "RECON_DASHBOARD_VIEW",
        ["LOADING", "READY", "EMPTY", "ERROR"],
        [
            ("LOADING", "load_summary_ok", "READY", "has_runs"),
            ("LOADING", "load_summary_empty", "EMPTY", "total_runs == 0"),
            ("LOADING", "load_summary_fail", "ERROR", "keep_previous_kpi"),
            ("ERROR", "retry_click", "LOADING", "manual_refresh"),
            ("READY", "filter_period", "LOADING", "tz_vn_to_utc"),
        ],
    ),
    "SCR_TEMPLATES_CATALOG": _sm(
        "RECON_TEMPLATE_VERSION",
        ["DRAFT", "ACTIVE", "ARCHIVED"],
        [
            ("DRAFT", "activate_version", "ACTIVE", "dry_run_passed and role_owner_or_admin"),
            ("ACTIVE", "clone_new_version", "DRAFT", "preserve_done_runs"),
            ("ACTIVE", "archive_template", "ARCHIVED", "confirm_archive_sec_001"),
            ("DRAFT", "archive_draft", "ARCHIVED", "unused_version"),
        ],
    ),
    "SCR_TEMPLATE_WIZARD": _sm(
        "TEMPLATE_WIZARD_STEP",
        ["STEP_1_SAMPLE", "STEP_2_FIELDS", "STEP_3_SOURCE", "STEP_4_PROFILE", "STEP_5_DRY_RUN", "ACTIVE"],
        [
            ("STEP_1_SAMPLE", "next_step_1", "STEP_2_FIELDS", "valid_excel_header"),
            ("STEP_2_FIELDS", "next_step_2", "STEP_3_SOURCE", "unique_logic_fields"),
            ("STEP_3_SOURCE", "next_step_3", "STEP_4_PROFILE", "sql_guard_or_table_mapped"),
            ("STEP_4_PROFILE", "next_step_4", "STEP_5_DRY_RUN", "group_by_and_measure_mapped"),
            ("STEP_5_DRY_RUN", "save_and_activate", "ACTIVE", "dry_run_ok and decimal_balanced"),
        ],
    ),
    "SCR_NEW_RUN": _sm(
        "RECON_RUN_QUEUE",
        ["DRAFT_PARAMS", "PRECHECKED", "QUEUED", "RUNNING", "DONE", "FAILED"],
        [
            ("DRAFT_PARAMS", "run_precheck", "PRECHECKED", "p_from_le_p_to and file_under_50mb"),
            ("PRECHECKED", "submit_run", "QUEUED", "active_template_and_prod_confirmed"),
            ("QUEUED", "worker_claim", "RUNNING", "worker_heartbeat_alive"),
            ("RUNNING", "recon_complete", "DONE", "summary_persisted"),
            ("RUNNING", "recon_error", "FAILED", "error_code_logged"),
        ],
    ),
    "SCR_RUN_RESULT": _sm(
        "RECON_RUN_REVIEW",
        ["RUNNING", "UNREVIEWED", "REVIEWED_TEMP_KEPT", "REVIEWED_TEMP_PURGED", "FAILED"],
        [
            ("RUNNING", "worker_finish", "UNREVIEWED", "result_rows_committed"),
            ("RUNNING", "worker_abort", "FAILED", "error_recorded"),
            ("UNREVIEWED", "mark_reviewed_keep", "REVIEWED_TEMP_KEPT", "purge_checked=False"),
            ("UNREVIEWED", "mark_reviewed_purge", "REVIEWED_TEMP_PURGED", "explicit_confirm_audit"),
            ("REVIEWED_TEMP_KEPT", "purge_temp_later", "REVIEWED_TEMP_PURGED", "user_explicit_delete"),
        ],
    ),
    "SCR_RUN_HISTORY": _sm(
        "RECON_TEMP_DATA",
        ["TEMP_AVAILABLE", "REVIEWED", "TEMP_PURGED"],
        [
            ("TEMP_AVAILABLE", "mark_checked", "REVIEWED", "role_operator_or_above"),
            ("TEMP_AVAILABLE", "bulk_purge_temp", "TEMP_PURGED", "admin_typed_XOA_and_audit"),
            ("REVIEWED", "purge_temp", "TEMP_PURGED", "user_confirm_audit"),
        ],
    ),
    "SCR_BATCH_DEFINITIONS": _sm(
        "RECON_BATCH_DEF",
        ["DRAFT", "ACTIVE", "ARCHIVED"],
        [
            ("DRAFT", "activate_batch_def", "ACTIVE", "non_empty_and_all_templates_active"),
            ("ACTIVE", "create_draft_copy", "DRAFT", "sec_001_immutable_active"),
            ("ACTIVE", "archive_batch_def", "ARCHIVED", "row_version_match"),
        ],
    ),
    "SCR_BATCH_RUN_STUDIO": _sm(
        "RECON_BATCH_RUN",
        ["DRAFT", "RUNNING", "DONE", "PARTIAL", "CANCELLED"],
        [
            ("DRAFT", "start_batch", "RUNNING", "required_files_matched"),
            ("RUNNING", "all_items_done", "DONE", "all_child_runs_done"),
            ("RUNNING", "some_items_failed", "PARTIAL", "partial_failure_logged"),
            ("PARTIAL", "retry_failed_items", "RUNNING", "retry_only_failed"),
            ("RUNNING", "cancel_batch", "CANCELLED", "explicit_user_cancel"),
        ],
    ),
    "SCR_ISSUE_HANDLING": _sm(
        "RECON_ISSUE",
        ["OPEN", "IN_PROGRESS", "PENDING_APPROVAL", "CLOSED", "WAIVED"],
        [
            ("OPEN", "assign_and_tag", "IN_PROGRESS", "valid_lookup_reason"),
            ("IN_PROGRESS", "submit_approval", "PENDING_APPROVAL", "maker_checker_enforced"),
            ("PENDING_APPROVAL", "approve_issue", "CLOSED", "approver_not_maker"),
            ("PENDING_APPROVAL", "reject_issue", "IN_PROGRESS", "reason_required"),
            ("IN_PROGRESS", "waive_issue", "WAIVED", "role_owner_or_admin"),
        ],
    ),
    "SCR_DATA_SOURCES_MIGRATION": _sm(
        "RECON_DATA_SOURCE",
        ["CREATED", "TESTED_OK", "TEST_FAILED", "ACTIVE_IN_USE", "MIGRATED_ORACLE"],
        [
            ("CREATED", "test_connection", "TESTED_OK", "read_only_oracle_thin_ok"),
            ("CREATED", "test_connection_fail", "TEST_FAILED", "timeout_or_auth_err"),
            ("TESTED_OK", "bind_template", "ACTIVE_IN_USE", "delete_locked_sec_001"),
            ("ACTIVE_IN_USE", "migrate_metadata", "MIGRATED_ORACLE", "vacuum_backup_and_row_count_match"),
        ],
    ),
    "SCR_DATASET_CORE": _sm(
        "RECON_INGEST_BATCH",
        ["STAGING", "VALIDATED", "COMMITTED", "FAILED", "ROLLED_BACK"],
        [
            ("STAGING", "validate_schema", "VALIDATED", "columns_match_dataset_col"),
            ("STAGING", "schema_mismatch", "FAILED", "missing_or_bad_column"),
            ("VALIDATED", "commit_batch", "COMMITTED", "replace_or_append_ok"),
            ("COMMITTED", "rollback_batch", "ROLLED_BACK", "no_downstream_lock"),
        ],
    ),
    "SCR_INTEGRATIONS_WEBHOOKS": _sm(
        "RECON_WEBHOOK_OUTBOX",
        ["PENDING", "SENDING", "DELIVERED", "DEAD_LETTER"],
        [
            ("PENDING", "worker_dispatch", "SENDING", "ssrf_guard_passed"),
            ("SENDING", "http_2xx", "DELIVERED", "ack_received"),
            ("SENDING", "retry_exhausted", "DEAD_LETTER", "max_attempts_reached"),
            ("DEAD_LETTER", "manual_replay", "PENDING", "admin_requeue_audit"),
        ],
    ),
    "SCR_APPROVAL_WORKFLOWS": _sm(
        "RECON_APPROVAL_INSTANCE",
        ["DRAFT_POLICY", "ACTIVE_POLICY", "IN_PROGRESS", "SENT_BACK", "APPROVED", "REJECTED", "RECALLED"],
        [
            ("DRAFT_POLICY", "activate_policy", "ACTIVE_POLICY", "lint_passed_and_sec_001_locked"),
            ("ACTIVE_POLICY", "submit_instance", "IN_PROGRESS", "snapshot_steps_frozen"),
            ("IN_PROGRESS", "approve_final_step", "APPROVED", "quorum_met_and_maker_checker_ok"),
            ("IN_PROGRESS", "send_back", "SENT_BACK", "comment_required"),
            ("SENT_BACK", "resubmit", "IN_PROGRESS", "creator_resubmits"),
            ("IN_PROGRESS", "reject", "REJECTED", "reason_required"),
            ("IN_PROGRESS", "recall", "RECALLED", "maker_before_final_step"),
        ],
    ),
    "SCR_OCR_DOCUMENT_STUDIO": _sm(
        "RECON_OCR_DOC",
        ["PENDING", "PROCESSING", "AUTO_OK", "NEEDS_REVIEW", "APPROVED", "REJECTED", "FAILED"],
        [
            ("PENDING", "start_ocr_scan", "PROCESSING", "magic_bytes_and_sha256_checked"),
            ("PROCESSING", "confidence_high_balanced", "AUTO_OK", "decimal_totals_balanced"),
            ("PROCESSING", "confidence_low_or_unbalanced", "NEEDS_REVIEW", "human_review_required"),
            ("PROCESSING", "ocr_error", "FAILED", "error_trace_saved"),
            ("NEEDS_REVIEW", "submit_and_approve", "APPROVED", "approval_flow_ok_and_locked"),
            ("NEEDS_REVIEW", "reject_doc", "REJECTED", "reject_reason_required"),
        ],
    ),
    "SCR_MAIL_TEMPLATE_STUDIO": _sm(
        "RECON_MAIL_TEMPLATE",
        ["DRAFT", "PREVIEW_TESTED", "PUBLISHED", "ARCHIVED"],
        [
            ("DRAFT", "compile_preview", "PREVIEW_TESTED", "whitelist_tokens_only"),
            ("PREVIEW_TESTED", "publish_version", "PUBLISHED", "immutable_version_created"),
            ("PUBLISHED", "create_draft_version", "DRAFT", "sec_001_no_inplace_edit"),
            ("PUBLISHED", "archive_template", "ARCHIVED", "admin_audit"),
        ],
    ),
    "SCR_INTERNAL_CHAT": _sm(
        "RECON_CHAT_MESSAGE",
        ["COMPOSING", "SENT", "DELIVERED", "READ", "EDITED", "DELETED"],
        [
            ("COMPOSING", "send_message", "SENT", "room_member_verified"),
            ("SENT", "persist_and_broadcast", "DELIVERED", "attachments_validated"),
            ("DELIVERED", "mark_room_read", "READ", "last_read_seq_updated"),
            ("READ", "edit_message", "EDITED", "author_only"),
            ("READ", "soft_delete_message", "DELETED", "author_or_admin"),
        ],
    ),
    "SCR_SEMANTIC_MODEL_STUDIO": _sm(
        "RECON_RPT_MODEL",
        ["DRAFT", "VALIDATED_JOINS", "PUBLISHED", "ARCHIVED"],
        [
            ("DRAFT", "validate_graph", "VALIDATED_JOINS", "acyclic_joins_and_rls_ok"),
            ("VALIDATED_JOINS", "publish_model", "PUBLISHED", "immutable_model_version"),
            ("PUBLISHED", "fork_draft", "DRAFT", "sec_001_active_locked"),
            ("PUBLISHED", "archive_model", "ARCHIVED", "no_active_reports"),
        ],
    ),
    "SCR_REPORT_STUDIO": _sm(
        "RECON_REPORT_STUDIO",
        ["DRAFT", "PREVIEW_OK", "PUBLISHED", "ARCHIVED"],
        [
            ("DRAFT", "run_preview_query", "PREVIEW_OK", "semantic_model_published"),
            ("PREVIEW_OK", "publish_report", "PUBLISHED", "version_snapshot_saved"),
            ("PUBLISHED", "edit_new_draft", "DRAFT", "preserve_published_version"),
            ("PUBLISHED", "archive_report", "ARCHIVED", "admin_or_owner"),
        ],
    ),
    "SCR_REPORT_CENTER_VIEWER": _sm(
        "RECON_REPORT_RUN",
        ["PARAM_READY", "RUNNING", "DONE", "FAILED", "EXPORTED"],
        [
            ("PARAM_READY", "execute_report", "RUNNING", "required_params_valid_and_rls"),
            ("RUNNING", "query_complete", "DONE", "within_timeout_sec"),
            ("RUNNING", "query_timeout_or_error", "FAILED", "safe_error_message"),
            ("DONE", "export_xlsx", "EXPORTED", "retention_file_recorded"),
        ],
    ),
    "SCR_REPORT_ADMIN_LOV": _sm(
        "RECON_RPT_SHARED_LOV",
        ["DRAFT", "SQL_GUARD_PASSED", "ACTIVE", "CACHE_STALE"],
        [
            ("DRAFT", "validate_lov_sql", "SQL_GUARD_PASSED", "select_only_and_bind_params"),
            ("SQL_GUARD_PASSED", "activate_lov", "ACTIVE", "admin_only"),
            ("ACTIVE", "ttl_expired", "CACHE_STALE", "ttl_sec_elapsed"),
            ("CACHE_STALE", "refresh_lov_cache", "ACTIVE", "manual_or_auto_reload"),
        ],
    ),
    "SCR_LOOKUPS_CATALOG": _sm(
        "RECON_LOOKUP_CODE",
        ["ACTIVE", "INACTIVE", "SYSTEM_LOCKED"],
        [
            ("ACTIVE", "soft_deactivate", "INACTIVE", "not_is_system_and_preserve_history"),
            ("INACTIVE", "reactivate", "ACTIVE", "admin_audit"),
            ("SYSTEM_LOCKED", "protect_system_type", "SYSTEM_LOCKED", "is_system_eq_Y_cannot_delete"),
        ],
    ),
    "SCR_DYNAMIC_FORM_DESIGNER": _sm(
        "RECON_DF_FIELD",
        ["DRAFT_LAYOUT", "PUBLISHED", "EXT_IN_USE", "HIDDEN"],
        [
            ("DRAFT_LAYOUT", "publish_layout", "PUBLISHED", "safe_field_key_regex"),
            ("PUBLISHED", "record_saved_with_ext", "EXT_IN_USE", "data_type_locked"),
            ("EXT_IN_USE", "hide_ext_field", "HIDDEN", "preserve_historical_json"),
        ],
    ),
    "SCR_DATA_MODEL_EXPLORER": _sm(
        "SCHEMA_DRIFT_CHECK",
        ["MANIFEST_LOADED", "CHECKING_LIVE_DB", "ZERO_DRIFT", "DRIFT_DETECTED"],
        [
            ("MANIFEST_LOADED", "sync_check_click", "CHECKING_LIVE_DB", "read_only_admin_only"),
            ("CHECKING_LIVE_DB", "all_tables_match", "ZERO_DRIFT", "no_ddl_executed"),
            ("CHECKING_LIVE_DB", "diff_found", "DRIFT_DETECTED", "report_missing_or_extra_cols"),
        ],
    ),
    "SCR_USERS_ROLES_MENUS_SSO": _sm(
        "RECON_USER_ACCOUNT",
        ["ACTIVE", "LOCKED", "DISABLED"],
        [
            ("ACTIVE", "exceed_login_fails", "LOCKED", "failed_count_ge_max"),
            ("ACTIVE", "admin_disable", "DISABLED", "not_last_active_admin_bump_session_ver"),
            ("LOCKED", "admin_unlock", "ACTIVE", "reset_failed_count_and_audit"),
            ("DISABLED", "admin_enable", "ACTIVE", "audit_logged"),
        ],
    ),
    "SCR_SYSTEM_SETTINGS_NOTIF_QUEUE": _sm(
        "WORKER_QUEUE_HEALTH",
        ["HEALTHY", "LAG_WARNING", "STALE_OFFLINE"],
        [
            ("HEALTHY", "heartbeat_delayed", "LAG_WARNING", "lag_gt_warn_threshold"),
            ("LAG_WARNING", "heartbeat_lost", "STALE_OFFLINE", "lag_gt_crit_threshold"),
            ("STALE_OFFLINE", "worker_recovered", "HEALTHY", "fresh_heartbeat_recorded"),
        ],
    ),
    "SCR_AUTH_SESSION_FLOW": _sm(
        "AUTH_SESSION",
        ["ANONYMOUS", "AUTHENTICATING", "MUST_CHANGE_PW", "AUTHENTICATED", "SUSPENDED"],
        [
            ("ANONYMOUS", "submit_login", "AUTHENTICATING", "argon2id_or_sso_verified"),
            ("AUTHENTICATING", "pw_expired_or_first_login", "MUST_CHANGE_PW", "must_change_pw_eq_Y"),
            ("AUTHENTICATING", "login_ok", "AUTHENTICATED", "session_cookie_httponly"),
            ("AUTHENTICATING", "account_locked", "SUSPENDED", "locked_or_inactive"),
            ("MUST_CHANGE_PW", "change_pw_ok", "AUTHENTICATED", "session_version_incremented"),
        ],
    ),
    "SCR_AI_PLAYBOOK": _sm(
        "RECON_KB_ITEM",
        ["PROJECT_LOCAL", "STACK_PACK", "UNIVERSAL", "REVISION_RESTORED"],
        [
            ("PROJECT_LOCAL", "promote_to_stack", "STACK_PACK", "admin_and_stack_pack_code_set"),
            ("PROJECT_LOCAL", "promote_to_universal", "UNIVERSAL", "admin_and_zero_secrets"),
            ("STACK_PACK", "promote_to_universal", "UNIVERSAL", "admin_and_zero_secrets"),
            ("UNIVERSAL", "restore_revision", "REVISION_RESTORED", "row_version_match_and_new_rev"),
        ],
    ),
    "SCR_AI_ANALYST": _sm(
        "RECON_AI_ANALYST_MSG",
        ["IDLE", "PLANNING_INTENT", "SELF_CORRECTING", "CLARIFY_NEEDED", "EXECUTING_SQL", "READY", "CANCELLED", "ERROR"],
        [
            ("IDLE", "submit_question", "PLANNING_INTENT", "active_semantic_model_and_menu_ok"),
            ("PLANNING_INTENT", "intent_ready", "EXECUTING_SQL", "semantic_plan_and_sql_guard_passed"),
            ("PLANNING_INTENT", "plan_invalid_retry", "SELF_CORRECTING", "attempts_le_max_corrections"),
            ("SELF_CORRECTING", "corrected_ok", "EXECUTING_SQL", "semantic_plan_and_sql_guard_passed"),
            ("PLANNING_INTENT", "ambiguous_or_unsupported", "CLARIFY_NEEDED", "intent_status_clarify_or_unsupported"),
            ("EXECUTING_SQL", "query_complete", "READY", "rls_enforced_and_cached_by_user"),
            ("EXECUTING_SQL", "user_cancel", "CANCELLED", "session_owner"),
            ("EXECUTING_SQL", "timeout_or_db_error", "ERROR", "telemetry_masked_logged"),
        ],
    ),
    "SCR_OPS_INCIDENTS_WORKFLOW": _sm(
        "RECON_SUPPORT_TICKET",
        ["NEW", "TRIAGED", "IN_PROGRESS", "BLOCKED", "PENDING_APPROVAL", "FIXED", "VERIFIED", "CLOSED", "CANCELLED"],
        [
            ("NEW", "triage_assign_team", "TRIAGED", "admin_or_dispatcher"),
            ("TRIAGED", "start_work", "IN_PROGRESS", "assignee_or_admin"),
            ("IN_PROGRESS", "mark_blocked", "BLOCKED", "blocked_reason_required"),
            ("BLOCKED", "resume_work", "IN_PROGRESS", "assignee_or_admin"),
            ("IN_PROGRESS", "mark_fixed", "FIXED", "assignee_or_admin"),
            ("IN_PROGRESS", "submit_for_approval", "PENDING_APPROVAL", "approver_assigned"),
            ("FIXED", "submit_for_approval", "PENDING_APPROVAL", "approver_assigned"),
            ("PENDING_APPROVAL", "approve_verify", "VERIFIED", "approver_not_self_unless_explicit"),
            ("PENDING_APPROVAL", "reject_return", "IN_PROGRESS", "reject_note_required"),
            ("VERIFIED", "close_ticket", "CLOSED", "immutable_after_close"),
            ("IN_PROGRESS", "cancel_ticket", "CANCELLED", "cancel_reason_and_cascade_children"),
        ],
    ),
}


def _build_state_machine_for_spec(spec: Mapping[str, Any]) -> dict[str, Any]:
    code = str(spec.get("code") or "").upper()
    if code in _SCREEN_STATE_MACHINES:
        return copy.deepcopy(_SCREEN_STATE_MACHINES[code])
    archetype = str(spec.get("archetype_code") or "SCREEN_ENTITY").upper()
    return _sm(
        archetype,
        ["INITIAL", "LOADING", "READY", "ERROR"],
        [
            ("INITIAL", "mount_screen", "LOADING", "menu_permission_ok"),
            ("LOADING", "data_loaded", "READY", "service_ok"),
            ("LOADING", "load_failed", "ERROR", "keep_previous_state"),
            ("ERROR", "retry", "LOADING", "user_retry"),
        ],
    )


def build_static_deep_anatomy(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Dựng khung `deep_anatomy` hợp lệ từ metadata tĩnh của `spec` khi không có `repo_root`."""
    tables = [str(t) for t in (spec.get("tables") or [])]
    services = [str(s) for s in (spec.get("services") or [])]
    menu_codes = [str(m) for m in (spec.get("menu_codes") or [])]
    roles = [str(r) for r in (spec.get("roles") or [])]
    ux_pattern = sanitize_kb_text(str(spec.get("ux_pattern") or ""))

    return {
        "layout_and_components": {
            "regions": [p.strip() for p in ux_pattern.split("+") if p.strip()] or ["Master-Detail Workspace"],
            "toolbar_groups": [],
            "filters": [],
            "tabs": [],
            "grids": [],
            "modals_and_drawers": [],
            "form_fields": [],
        },
        "interaction_matrix": [],
        "api_rbac_audit_contract": {
            "menu_codes": menu_codes,
            "allowed_roles": roles,
            "write_guard": (
                f"page_gate(ctx, {menu_codes[0]}) + kiểm quyền server-side ở Service"
                if menu_codes
                else "Kiểm quyền server-side theo phiên và trạng thái tài khoản"
            ),
            "dtos": [],
            "service_functions": [
                {
                    "name": svc.split(".")[-1],
                    "module": svc,
                    "decorators": [],
                    "writes_audit": True,
                    "audit_entities": [],
                }
                for svc in services
                if svc != "app.services.perm"
            ],
            "audit_entities": [],
        },
        "database_schema": [
            {
                "table_name": tname,
                "domain": "recon",
                "description": "",
                "primary_key": ["ID"],
                "columns": [],
                "foreign_keys": [],
                "indexes": [],
                "check_constraints": [],
            }
            for tname in tables
        ],
        "state_machine": _build_state_machine_for_spec(spec),
    }


def _compute_anatomy_repo_sig(repo_root: Path) -> tuple[Any, ...]:
    """Chữ ký mtime + size chi tiết từng file theo thư mục bằng `os.scandir` để phát hiện tức thì mọi thay đổi tại chỗ."""
    dirs_to_watch = (
        repo_root / "app" / "ui" / "pages",
        repo_root / "app" / "ui" / "components",
        repo_root / "app" / "ui" / "assets",
        repo_root / "app" / "services",
        repo_root / "app" / "schemas",
        repo_root / "app" / "routes",
    )
    files_to_watch = (
        repo_root / "app" / "db" / "metadata.py",
        repo_root / "docs" / "data-model" / "schema-manifest.json",
    )
    dir_sigs = tuple(
        (str(d), _scandir_files_sig(d)[1])
        for d in dirs_to_watch
    )
    file_sigs = tuple(
        (str(f), *_file_sig(f)) if f.is_file() else (str(f), 0, 0)
        for f in files_to_watch
    )
    return (dir_sigs, file_sigs)


def compute_screen_blueprints_cache_sig(repo_root: Path) -> tuple[Any, ...]:
    """Chữ ký mtime + size gọn cho toàn bộ nguồn dữ liệu tạo `build_reconhub_screen_blueprints`."""
    anatomy_sig = _compute_anatomy_repo_sig(repo_root)
    lessons_sig = _scandir_files_sig(repo_root / "docs" / "ai-memory" / "lessons", suffix=".md")[1]
    shots_manifest = repo_root / "docs" / "ai-playbook" / "screenshots" / "manifest.json"
    shots_sig = _file_sig(shots_manifest) if shots_manifest.is_file() else (0, 0)

    tasks_dir = repo_root / "docs" / "tasks"
    tasks_top: list[tuple[str, int]] = []
    if tasks_dir.is_dir():
        with os.scandir(tasks_dir) as it:
            for entry in it:
                dname = entry.name
                if dname == "README.md" and entry.is_file(follow_symlinks=False):
                    st = entry.stat(follow_symlinks=False)
                    tasks_top.append((dname, int(st.st_mtime_ns)))
                elif (
                    dname not in {"_template", "_archive"}
                    and not dname.startswith(("_", "."))
                    and entry.is_dir(follow_symlinks=False)
                ):
                    st = entry.stat(follow_symlinks=False)
                    tasks_top.append((dname, int(st.st_mtime_ns)))
        tasks_top.sort()
    return (anatomy_sig, lessons_sig, shots_sig, tuple(tasks_top))


def extract_screen_deep_anatomy(
    repo_root: Path,
    spec: Mapping[str, Any],
    *,
    page_snapshots: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Trích xuất 5 khối Deep Screen Anatomy từ AST thật + JS + schemas + services + metadata + manifest."""
    js_index = _scan_js_tabulator_grids(repo_root)
    manifest_tables = _load_schema_manifest_cached(repo_root)
    metadata_checks = _scan_metadata_check_constraints(repo_root)

    page_files = [str(pf) for pf in (spec.get("page_files") or [])]
    regions: list[str] = []
    toolbar_groups: list[list[str]] = []
    filters: list[dict[str, str]] = []
    tabs: list[dict[str, str]] = []
    grids: list[dict[str, Any]] = []
    modals_and_drawers: list[dict[str, Any]] = []
    form_fields: list[dict[str, str]] = []
    interaction_matrix: list[dict[str, Any]] = []

    seen_regions: set[str] = set()
    seen_filters: set[str] = set()
    seen_tabs: set[tuple[str, str]] = set()
    seen_grids: set[str] = set()
    seen_modals: set[str] = set()
    seen_fields: set[tuple[str, str]] = set()

    all_service_mods: set[str] = {
        str(s) for s in (spec.get("services") or []) if str(s) and str(s) != "app.services"
    }
    page_service_syms: dict[str, set[str]] = {}
    all_schema_syms: dict[str, set[str]] = {}
    all_schema_mods: set[str] = {
        str(s) for s in (spec.get("schemas") or []) if str(s) and str(s) != "app.schemas"
    }
    page_gate_menus: list[str] = []
    effective_menu_codes: list[str] = []
    has_is_admin = False

    for pf in page_files:
        snap = page_snapshots.get(pf) if page_snapshots else None
        if snap:
            all_service_mods.update(
                str(s) for s in (snap.get("imported_services") or []) if str(s) != "app.services"
            )
        ppath = repo_root / pf
        if not ppath.is_file():
            continue
        pdata = _scan_page_deep_ast_cached(repo_root, ppath, js_index)
        all_service_mods.update(s for s in pdata["imported_service_mods"] if s != "app.services")
        for full_sym in pdata["imported_service_syms"].values():
            mod_part, _, fn_part = full_sym.rpartition(".")
            if mod_part and fn_part:
                page_service_syms.setdefault(mod_part, set()).add(fn_part)

        all_schema_mods.update(s for s in pdata["imported_schema_mods"] if s != "app.schemas")
        for smod, syms in pdata["imported_schema_syms"].items():
            all_schema_syms.setdefault(smod, set()).update(syms)

        for mg in pdata["page_gate_menus"]:
            if mg not in page_gate_menus:
                page_gate_menus.append(mg)
        for em in pdata.get("effective_menu_codes") or []:
            if em not in effective_menu_codes:
                effective_menu_codes.append(em)
        if pdata["has_is_admin_check"]:
            has_is_admin = True

        for r in pdata["regions"]:
            if r not in seen_regions:
                seen_regions.add(r)
                regions.append(r)
        for tg in pdata["toolbar_groups"]:
            if tg and tg not in toolbar_groups:
                toolbar_groups.append(tg)
        for flt in pdata["filters"]:
            if flt["id"] not in seen_filters:
                seen_filters.add(flt["id"])
                filters.append(flt)
        for tb in pdata["tabs"]:
            tkey = (tb["value"], tb["label"])
            if tkey not in seen_tabs:
                seen_tabs.add(tkey)
                tabs.append(tb)
        for gr in pdata["grids"]:
            if gr["id"] not in seen_grids:
                seen_grids.add(gr["id"])
                grids.append(gr)
        for md in pdata["modals_and_drawers"]:
            if md["id"] not in seen_modals:
                seen_modals.add(md["id"])
                modals_and_drawers.append(md)
        for ff in pdata["form_fields"]:
            fkey = (ff["id"], ff["widget"])
            if fkey not in seen_fields:
                seen_fields.add(fkey)
                form_fields.append(ff)
        interaction_matrix.extend(pdata["interaction_matrix"])

    if not regions:
        ux_pattern = sanitize_kb_text(str(spec.get("ux_pattern") or ""))
        regions = [p.strip() for p in ux_pattern.split("+") if p.strip()]

    # Khối 3: API, RBAC & Audit Contract
    spec_primary_services = {str(s) for s in (spec.get("services") or [])}
    service_functions: list[dict[str, Any]] = []
    seen_svc_fns: set[tuple[str, str]] = set()
    audit_entities_set: set[str] = set()
    rbac_decorators_seen: set[str] = set()

    for smod in sorted(all_service_mods):
        sdata = _scan_service_module_cached(repo_root, smod)
        if sdata["has_is_admin"]:
            has_is_admin = True
        for sch_mod, sch_syms in sdata["imported_schemas"].items():
            all_schema_mods.add(sch_mod)
            all_schema_syms.setdefault(sch_mod, set()).update(sch_syms)

        is_primary = smod in spec_primary_services and smod != "app.services.perm"
        selected_syms = page_service_syms.get(smod)
        for fn_info in sdata["functions"]:
            if not is_primary and selected_syms is not None and fn_info["name"] not in selected_syms:
                continue
            key = (fn_info["module"], fn_info["name"])
            if key not in seen_svc_fns:
                seen_svc_fns.add(key)
                service_functions.append(fn_info)
                audit_entities_set.update(fn_info["audit_entities"])
                for dec in fn_info["decorators"]:
                    if dec.startswith(("requires_menu", "requires_role")):
                        rbac_decorators_seen.add(f"@{dec}")

    dtos: list[dict[str, Any]] = []
    seen_dtos: set[tuple[str, str]] = set()
    for sch_mod in sorted(all_schema_mods):
        if sch_mod == "app.schemas.errors":
            continue
        mod_dtos = _scan_schema_module_cached(repo_root, sch_mod)
        wanted_names = all_schema_syms.get(sch_mod) or set()
        matched_wanted = [d for d in mod_dtos if d["name"] in wanted_names]
        chosen = matched_wanted if matched_wanted else mod_dtos
        for dto in chosen:
            dkey = (dto["module"], dto["name"])
            if dkey not in seen_dtos:
                seen_dtos.add(dkey)
                dtos.append(dto)

    menu_codes = [str(m) for m in (spec.get("menu_codes") or [])] or page_gate_menus or effective_menu_codes
    allowed_roles = [str(r) for r in (spec.get("roles") or [])]
    guard_parts: list[str] = []
    if page_gate_menus:
        guard_parts.append(f"page_gate(ctx, {', '.join(page_gate_menus)})")
    if effective_menu_codes:
        guard_parts.append(f"effective_menus(ctx) in [{', '.join(effective_menu_codes)}]")
    if rbac_decorators_seen:
        guard_parts.extend(sorted(rbac_decorators_seen)[:3])
    if has_is_admin:
        guard_parts.append("is_admin/has_role check")
    write_guard = " + ".join(guard_parts) if guard_parts else (
        f"Server-side RBAC cho vai trò {', '.join(allowed_roles)}" if allowed_roles else "Public / Session check"
    )

    # Khối 4: Database Schema từ schema-manifest.json + metadata.py CheckConstraints
    database_schema: list[dict[str, Any]] = []
    for raw_tname in spec.get("tables") or []:
        tname = str(raw_tname).upper()
        manifest_entry = manifest_tables.get(tname) or {}
        cols_out: list[dict[str, Any]] = []
        for col in manifest_entry.get("columns") or []:
            raw_def = col.get("default")
            cols_out.append(
                {
                    "name": str(col.get("name") or ""),
                    "type": sanitize_kb_text(str(col.get("type") or "")),
                    "nullable": bool(col.get("nullable", True)),
                    "primary_key": bool(col.get("primary_key", False)),
                    "unique": bool(col.get("unique", False)),
                    "default": sanitize_kb_text(str(raw_def)) if raw_def is not None else None,
                    "foreign_key": str(col.get("foreign_key")) if col.get("foreign_key") else None,
                }
            )
        database_schema.append(
            {
                "table_name": tname,
                "domain": str(manifest_entry.get("domain") or "recon"),
                "description": sanitize_kb_text(str(manifest_entry.get("description") or "")),
                "primary_key": [str(x) for x in (manifest_entry.get("primary_key") or [])],
                "columns": cols_out,
                "foreign_keys": copy.deepcopy(list(manifest_entry.get("foreign_keys") or [])),
                "indexes": copy.deepcopy(list(manifest_entry.get("indexes") or [])),
                "check_constraints": copy.deepcopy(list(metadata_checks.get(tname) or [])),
            }
        )

    return {
        "layout_and_components": {
            "regions": regions,
            "toolbar_groups": toolbar_groups,
            "filters": filters,
            "tabs": tabs,
            "grids": grids,
            "modals_and_drawers": modals_and_drawers,
            "form_fields": form_fields,
        },
        "interaction_matrix": interaction_matrix,
        "api_rbac_audit_contract": {
            "menu_codes": menu_codes,
            "allowed_roles": allowed_roles,
            "write_guard": sanitize_kb_text(write_guard),
            "dtos": dtos,
            "service_functions": service_functions,
            "audit_entities": sorted(audit_entities_set),
        },
        "database_schema": database_schema,
        "state_machine": _build_state_machine_for_spec(spec),
    }


def extract_all_screen_deep_anatomies(
    repo_root: Path,
    specs: Sequence[Mapping[str, Any]],
    *,
    page_snapshots: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Quét và cache `deep_anatomy` cho toàn bộ Screen Blueprints theo `repo_root` + file mtime."""
    root_key = str(repo_root.resolve())
    specs_sig = tuple(
        (str(spec.get("code") or ""), tuple(str(pf) for pf in (spec.get("page_files") or ())))
        for spec in specs
    )
    snap_sig = (
        tuple(
            (
                str(k),
                str(v.get("route") or ""),
                int(v.get("callback_count") or 0),
                tuple(str(s) for s in (v.get("services") or ())),
            )
            for k, v in sorted(page_snapshots.items())
        )
        if page_snapshots is not None
        else None
    )
    sig = (_compute_anatomy_repo_sig(repo_root), specs_sig, snap_sig)
    cached = _DEEP_ANATOMY_REPO_CACHE.get(root_key)
    if cached is not None and cached[0] == sig:
        loaded_out: dict[str, dict[str, Any]] = json.loads(cached[1])
        return loaded_out

    out: dict[str, dict[str, Any]] = {}
    for spec in specs:
        code = str(spec.get("code") or "")
        if code:
            out[code] = extract_screen_deep_anatomy(
                repo_root,
                spec,
                page_snapshots=page_snapshots,
            )

    _DEEP_ANATOMY_REPO_CACHE[root_key] = (sig, json.dumps(out, ensure_ascii=False))
    return out
