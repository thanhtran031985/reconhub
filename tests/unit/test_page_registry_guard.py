"""Automated regression guard cho bài học UI-001 (task 112-ai-project-learning-memory).

Đảm bảo:
1. Không có module nào trong `app/ui/pages/*.py` import trực tiếp từ một page module khác
   (`app.ui.pages.*` hoặc `pages.*`), tránh kích hoạt `dash.register_page()` trùng lặp.
2. Không có 2 module page đăng ký cùng một `path` tĩnh trong `dash.register_page(...)`.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGES_DIR = REPO_ROOT / "app" / "ui" / "pages"


def _iter_page_files() -> list[Path]:
    return sorted(p for p in PAGES_DIR.glob("*.py") if p.name != "__init__.py")


def test_no_cross_page_imports_in_dash_pages() -> None:
    violations: list[str] = []
    for page_file in _iter_page_files():
        tree = ast.parse(page_file.read_text(encoding="utf-8"), filename=str(page_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    mod = alias.name
                    if mod.startswith("app.ui.pages.") or mod.startswith("pages."):
                        violations.append(f"{page_file.name}:{node.lineno} imports `{mod}`")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if (
                    mod == "app.ui.pages"
                    or mod.startswith("app.ui.pages.")
                    or mod == "pages"
                    or mod.startswith("pages.")
                    or (node.level == 1 and page_file.parent == PAGES_DIR)
                ):
                    violations.append(
                        f"{page_file.name}:{node.lineno} imports from `{'.' * node.level}{mod}`"
                    )

    assert not violations, (
        "Phát hiện import chéo giữa các Dash page (vi phạm UI-001, gây duplicate page registration):\n"
        + "\n".join(violations)
    )


def test_no_duplicate_static_paths_in_register_page() -> None:
    seen_paths: dict[str, str] = {}
    duplicates: list[str] = []

    for page_file in _iter_page_files():
        tree = ast.parse(page_file.read_text(encoding="utf-8"), filename=str(page_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func_name = ""
            if isinstance(node.func, ast.Name):
                func_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                func_name = node.func.attr
            if func_name != "register_page":
                continue

            for kw in node.keywords:
                if kw.arg in ("path", "path_template") and isinstance(kw.value, ast.Constant):
                    val = str(kw.value.value)
                    key = f"{kw.arg}={val}"
                    if key in seen_paths and seen_paths[key] != page_file.name:
                        duplicates.append(
                            f"Trùng `{key}` giữa `{seen_paths[key]}` và `{page_file.name}`"
                        )
                    seen_paths[key] = page_file.name

    assert not duplicates, "\n".join(duplicates)
