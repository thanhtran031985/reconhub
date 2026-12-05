"""Tests kiểm tra bảng Lịch sử báo cáo (/report-runs) dùng Tabulator sạch console & giữ placeholder rỗng."""

from __future__ import annotations

from tests.unit.test_page_report_viewer import _dump, _find_by_id
from tests.unit.test_report_export_queue import export_env, run_env
from tests.unit.test_report_run_execute import admin_ctx, operator_ctx

__all__ = ["export_env", "run_env", "admin_ctx", "operator_ctx"]


class TestRunsGridTabulatorWrapper:
    def test_grid_uses_tabulator_wrapper_without_aggrid(self, export_env, operator_ctx, monkeypatch):
        import app.ui.pages.report_runs as page

        monkeypatch.setattr(page, "get_current_ctx", lambda: operator_ctx)
        grid = _find_by_id(page.layout(), "report-runs-grid")
        assert grid is not None
        assert "tabulator-fluent-wrapper" in str(getattr(grid, "className", ""))
        assert type(grid).__name__ != "AgGrid"

    def test_empty_overlay_text_kept(self, export_env, operator_ctx, monkeypatch):
        import app.ui.pages.report_runs as page

        monkeypatch.setattr(page, "get_current_ctx", lambda: operator_ctx)
        assert "Chưa có run nào." in _dump(page.layout())
