"""Unit tests kiểm tra cấu trúc, an toàn XSS, token màu & RBAC của trang Chat nội bộ (/chat)."""

from __future__ import annotations

import re
from pathlib import Path

from app.core.context import Ctx

ROOT = Path(__file__).resolve().parent.parent.parent


def _collect_ids(node) -> set[str]:
    found: set[str] = set()
    if node is None or isinstance(node, (str, int, float, bool)):
        return found
    if isinstance(node, (list, tuple)):
        for item in node:
            found.update(_collect_ids(item))
        return found
    node_id = getattr(node, "id", None)
    if isinstance(node_id, str):
        found.add(node_id)
    children = getattr(node, "children", None)
    if children is not None:
        found.update(_collect_ids(children))
    return found


def test_chat_page_layout_ids_and_rbac(monkeypatch) -> None:
    import dash

    monkeypatch.setattr(dash, "register_page", lambda *a, **kw: None)
    import importlib

    import app.ui.pages.chat as page

    importlib.reload(page)

    # Chưa đăng nhập -> không hiện workspace
    monkeypatch.setattr(page, "get_current_ctx", lambda: None)
    anon_ids = _collect_ids(page.layout())
    assert "chat-page-root" not in anon_ids

    # User có quyền menu chat -> dựng đủ các ID bắt buộc, không dùng hậu tố -body trong modal (CAND-UI-004)
    ctx = Ctx(user_id=1, username="admin", full_name="Quản trị viên", roles=["ADMIN"])
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctx)
    monkeypatch.setattr(page, "effective_menus", lambda _c: {"chat"})
    monkeypatch.setattr(page, "is_admin", lambda _c: True)

    ids = _collect_ids(page.layout())
    expected = {
        "chat-page-root",
        "chat-room-search-host",
        "chat-room-filter",
        "chat-btn-new-room",
        "chat-room-list",
        "chat-detail-identity",
        "chat-room-avatar",
        "chat-room-title",
        "chat-room-meta",
        "chat-msg-search-host",
        "chat-conn-badge",
        "chat-btn-mute",
        "chat-icon-bell-on",
        "chat-icon-bell-off",
        "chat-btn-members",
        "chat-btn-refresh",
        "chat-btn-load-older",
        "chat-messages-stream",
        "chat-reply-banner",
        "chat-edit-banner",
        "chat-upload-progress",
        "chat-attach-preview",
        "chat-file-input-host",
        "chat-btn-attach",
        "chat-input-box-host",
        "chat-btn-send",
        "chat-new-room-modal",
        "chat-new-room-modal-content",
        "chat-members-modal",
        "chat-members-modal-content",
        "chat-info-avatar",
        "chat-info-name",
        "chat-members-count-pill",
        "chat-add-member-select-host",
    }
    assert expected.issubset(ids)
    assert not any(cid.endswith("-body") for cid in ids)


def test_chat_static_hygiene_zero_hex_zero_innerhtml_zero_bang() -> None:
    py_src = (ROOT / "app" / "ui" / "pages" / "chat.py").read_text(encoding="utf-8")
    js_src = (ROOT / "app" / "ui" / "assets" / "chat.js").read_text(encoding="utf-8")
    css_src = (ROOT / "app" / "ui" / "assets" / "custom.css").read_text(encoding="utf-8")

    # 0 hex color trong page/chat.py và khối .chat-* của custom.css
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", py_src)
    chat_css = css_src.split("/* Chat nội bộ GĐ1 (/chat)", 1)[1]
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", chat_css)

    # 0 innerHTML / outerHTML / insertAdjacentHTML trong chat.js (chống XSS)
    assert "innerHTML" not in js_src
    assert "outerHTML" not in js_src
    assert "insertAdjacentHTML" not in js_src

    # Không có dấu chấm than trong chuỗi hiển thị người dùng của page/chat.py
    for literal in re.findall(r'"([^"]+)"', py_src):
        assert "!" not in literal, f"Không dùng dấu chấm than trong UI: {literal}"


def test_shell_keeps_chat_indicator_placeholders_for_cand_ui_005(monkeypatch) -> None:
    import app.ui.layout.shell as shell

    monkeypatch.setattr(shell, "get_current_ctx", lambda: None)
    login_ids = _collect_ids(shell.render_app_shell("/login", False))
    assert "app-chat-shortcut" in login_ids
    assert "app-chat-indicator" in login_ids

    header_ids = _collect_ids(shell.create_header(None, "dev", "/", is_mini=False, nav_groups=None))
    assert "app-chat-shortcut" in header_ids
    assert "app-chat-indicator" in header_ids
