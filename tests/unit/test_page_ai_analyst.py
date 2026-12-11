"""Unit tests Bước 4 — Giao diện /ai-analyst (Master–Detail theo layout Chat, 4 trạng thái & RBAC)."""

from __future__ import annotations

import pytest

from app.core.context import Ctx, Role


@pytest.fixture(autouse=True, scope="module")
def _ensure_dash_app() -> None:
    from app.ui.app import create_app

    create_app()


def test_ai_analyst_page_registered_and_rbac(monkeypatch: pytest.MonkeyPatch) -> None:
    import dash

    import app.ui.pages.ai_analyst as page

    assert page.MENU_CODE == "ai_analyst"
    assert any(p.get("path") == "/ai-analyst" for p in dash.page_registry.values())

    # Không đăng nhập -> cảnh báo không có quyền
    monkeypatch.setattr(page, "get_current_ctx", lambda: None)
    unauth = page.layout()
    assert "Không có quyền truy cập" in str(unauth)

    # Có đăng nhập nhưng thiếu menu ai_analyst -> cảnh báo không có quyền
    monkeypatch.setattr(
        page,
        "get_current_ctx",
        lambda: Ctx(user_id=2, username="u2", full_name="User 2", role=Role.VIEWER),
    )
    monkeypatch.setattr(page, "effective_menus", lambda _ctx: {"dashboard"})
    denied = page.layout()
    assert "Không có quyền truy cập" in str(denied)


def test_ai_analyst_layout_uses_chat_master_detail_and_tabs(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ui.pages.ai_analyst as page
    from app.schemas.errors import ServiceResult

    ctx = Ctx(user_id=1, username="admin", full_name="Admin", role=Role.ADMIN)
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctx)
    monkeypatch.setattr(page, "effective_menus", lambda _ctx: {"ai_analyst"})
    monkeypatch.setattr(
        page,
        "list_active_models_for_analyst",
        lambda _ctx: ServiceResult.success(
            [{"model_id": 10, "code": "DTP", "name": "Doanh thu DTP", "active_version_id": 100, "version_no": 1}]
        ),
    )
    monkeypatch.setattr(
        page,
        "list_ollama_models_for_analyst",
        lambda _ctx: ServiceResult.success({"online": True, "models": ["qwen2.5:7b"], "warning": None}),
    )
    monkeypatch.setattr(page, "list_sessions", lambda _ctx: ServiceResult.success([]))

    node = page.layout()
    rendered = str(node)
    # Tái sử dụng layout & class của phần Chat nội bộ
    assert "ai-analyst-page-root" in rendered
    assert "chat-workspace" in rendered
    assert "chat-messages-pane" in rendered
    assert "chat-composer" in rendered
    assert "chat-send-circle-btn" in rendered
    # 3 tab bên phải & nút export/test
    assert "Biểu đồ & Tóm tắt" in rendered
    assert "Bảng dữ liệu" in rendered
    assert "Kiểm chứng & SQL" in rendered
    assert "Xuất Excel" in rendered
    assert "Xuất Word" in rendered
    assert "Chạy lại Test" in rendered


def test_ai_analyst_render_chart_and_table_helpers() -> None:
    import app.ui.pages.ai_analyst as page

    cols = [
        {"key": "BRANCH", "label": "Chi nhánh", "data_type": "STRING"},
        {"key": "TOTAL", "label": "Tổng tiền", "data_type": "NUMBER"},
    ]
    rows = [{"BRANCH": "Hà Nội", "TOTAL": 1200}, {"BRANCH": "Đà Nẵng", "TOTAL": 800}]

    for ctype in ("bar", "line", "pie", "kpi", "table"):
        vis = page.render_output_visual(
            chart_spec={"chart_type": ctype, "title": "Demo", "x_field": "BRANCH", "y_fields": ["TOTAL"]},
            columns=cols,
            rows=rows,
            dark_mode=False,
        )
        assert vis is not None

    # Trạng thái trống & lỗi
    empty_vis = page.render_output_visual(chart_spec={"chart_type": "bar"}, columns=[], rows=[], dark_mode=True)
    assert "Chưa có dữ liệu" in str(empty_vis)
