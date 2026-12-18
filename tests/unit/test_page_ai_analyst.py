"""Unit tests Bước 4 — Giao diện /ai-analyst (Master–Detail theo layout Chat, 4 trạng thái & RBAC)."""

from __future__ import annotations

from typing import Any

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
    monkeypatch.setattr(
        page,
        "get_model_ai_fields_config",
        lambda _ctx, _mid, _vid: ServiceResult.success({"total_fields": 5, "selected_codes": ["BRANCH_NAME"]}),
    )
    monkeypatch.setattr(
        page,
        "get_model_sample_questions_cfg",
        lambda _ctx, _mid: ServiceResult.success(
            {
                "model_id": 10,
                "questions": ["Câu hỏi mẫu A", "Câu hỏi mẫu B"],
                "custom_questions": ["Câu hỏi mẫu A", "Câu hỏi mẫu B"],
                "is_custom": True,
            }
        ),
    )

    node = page.layout()
    rendered = str(node)
    # Bố cục AI hiện đại 3 vùng + thanh icon rail trái: Sidebar Phiên Chat · Left Rail · Chat Center · Slider SQL (ẩn)
    assert page._TABLE_PAGE_SIZE == 20
    assert "ai-analyst-page-root" in rendered
    assert "ai-analyst-sidebar" in rendered
    assert "ai-analyst-left-rail-host" in rendered
    assert "ai-analyst-icon-rail" in rendered
    assert "ai-analyst-main-chat" in rendered
    assert "ai-analyst-slider-closed" in rendered
    assert "ai-analyst-btn-new-session" in rendered
    assert "Cuộc trò chuyện mới" in rendered
    assert "ai-analyst-btn-open-fields" in rendered
    assert "Trường LLM (1/5)" in rendered
    assert "ai-analyst-btn-open-samples" in rendered
    assert "Câu hỏi mẫu (2)" in rendered
    assert "ai-analyst-samples-modal" in rendered
    assert "Câu hỏi mẫu A" in rendered
    assert "ai-analyst-fields-count-badge" in rendered
    assert "Tôi là Trợ lý AI Dữ liệu, tôi có thể giúp gì cho bạn?" in rendered
    assert "Sẵn sàng hỏi đáp dữ liệu" not in rendered
    assert "Xin chào Admin" in rendered
    assert "chat-detail-header" in rendered
    assert "chat-messages-pane" in rendered
    assert "ai-analyst-messages-history" in rendered
    assert "ai-analyst-live-progress-host" in rendered
    assert "chat-composer-card" in rendered
    assert "chat-send-circle-btn" in rendered
    assert "Kiểm chứng & SQL" in rendered
    assert "Chạy lại Test" in rendered

    # Danh sách sidebar ẩn phiên nháp rỗng cũ
    visible = page._visible_sidebar_sessions(
        [
            {"id": 1, "title": "Phân tích dữ liệu mới", "msg_count": 0},
            {"id": 2, "title": "Doanh thu theo chi nhánh", "msg_count": 2},
        ]
    )
    assert [int(s["id"]) for s in visible] == [2]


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
        if ctype == "table":
            assert "Table(" in str(vis)
            assert "AgGrid" not in str(vis)

    # Trạng thái trống & lỗi
    empty_vis = page.render_output_visual(chart_spec={"chart_type": "bar"}, columns=[], rows=[], dark_mode=True)
    assert "Chưa có dữ liệu" in str(empty_vis)

    trace_node = page._render_trace_steps_block(
        {
            "duration_ms": 140,
            "compiled_sql": "SELECT BRANCH_NAME FROM FACT_SALES",
            "trace": {
                "steps": [{"step": 1, "title": "Nạp metadata", "status": "OK", "duration_ms": 5, "detail": "1 bảng"}],
                "sql_explanation": "Truy vấn từ FACT_SALES",
            },
        },
        open_by_default=True,
    )
    assert "Quá trình xử lý (1 bước" in str(trace_node)
    assert "SELECT BRANCH_NAME FROM FACT_SALES" in str(trace_node)

    # Phân trang bảng 20 dòng/trang + cây chọn trường Bảng -> Field
    many_rows = [{"BRANCH": f"CN {i}", "TOTAL": i * 10} for i in range(1, 21)]
    tbl_paged = page.render_output_visual(
        chart_spec={"chart_type": "table", "title": "Demo Paging"},
        columns=cols,
        rows=many_rows,
        total_rows=25,
        msg_id=99,
        page=1,
        page_size=20,
    )
    tbl_str = str(tbl_paged)
    assert "Trang 1/2" in tbl_str
    assert "25 dòng" in tbl_str
    assert "Chi nhánh" in tbl_str

    tree_nodes, badge_txt = page._render_fields_tree(
        [
            {"field_code": "BRANCH_NAME", "display_name": "Chi nhánh", "data_type": "STRING", "table_name": "Bảng A"},
            {"field_code": "AMOUNT", "display_name": "Doanh thu", "data_type": "NUMBER", "table_name": "Bảng A"},
        ],
        selected_codes=["BRANCH_NAME"],
    )
    assert badge_txt == "Đã chọn: 1 / 2 trường"
    assert "Bảng A" in str(tree_nodes)
    assert "1/2" in str(tree_nodes)


def test_tc_ui_01_message_bubble_shows_warnings_and_clarify_unsupported_badges() -> None:
    """TC-UI-01: bong bóng assistant hiện warnings[] + badge CLARIFY/UNSUPPORTED; READY không cảnh báo thì ẩn khối."""
    import app.ui.pages.ai_analyst as page

    warning_text = "Đã chuyển toán tử lọc 'LIKE' trên trường 'Chi nhánh' sang 'CONTAINS'."

    # Khối warnings độc lập.
    block = page._render_msg_warnings_block({"trace": {"warnings": [warning_text], "intent_status": "READY"}})
    assert block is not None
    assert "ai-analyst-msg-warnings" in str(block)
    assert warning_text in str(block)
    assert "Cần làm rõ thêm" not in str(block)

    # Không warnings + READY -> không render khối.
    assert page._render_msg_warnings_block({"trace": {"warnings": [], "intent_status": "READY"}}) is None
    assert page._render_msg_warnings_block({}) is None

    # Bong bóng đầy đủ với CLARIFY + warnings.
    clarify_msg = {
        "id": 501,
        "role": "ASSISTANT",
        "status": "OK",
        "content": "Bạn muốn xem doanh thu theo tháng hay theo quý?",
        "row_count": 0,
        "trace": {"warnings": [warning_text], "intent_status": "CLARIFY"},
    }
    rendered = str(page._render_single_message_item(clarify_msg, None, username="op1"))
    assert "Cần làm rõ thêm" in rendered
    assert warning_text in rendered
    assert "ai-analyst-msg-warnings" in rendered
    assert "Bạn muốn xem doanh thu theo tháng hay theo quý?" in rendered

    # Bong bóng UNSUPPORTED (không warnings vẫn hiện badge).
    unsupported_msg = {
        "id": 502,
        "role": "ASSISTANT",
        "status": "OK",
        "content": "Mô hình hiện tại không có dữ liệu tồn kho để trả lời.",
        "row_count": 0,
        "trace": {"warnings": [], "intent_status": "UNSUPPORTED"},
    }
    rendered2 = str(page._render_single_message_item(unsupported_msg, None, username="op1"))
    assert "Ngoài khả năng hiện tại" in rendered2
    assert "ai-analyst-msg-warnings" in rendered2

    # Bong bóng READY có warnings (vd gợi ý 0 dòng) hiện text, không hiện badge trạng thái.
    zero_hint = "Trường 'Chi nhánh' không có 'Ha Noi'; giá trị gần giống trong dữ liệu: Hà Nội."
    ready_msg = {
        "id": 503,
        "role": "ASSISTANT",
        "status": "OK",
        "content": f"Doanh thu chi nhánh Ha Noi.\nGợi ý: {zero_hint}",
        "row_count": 0,
        "trace": {"warnings": [zero_hint], "intent_status": "READY"},
    }
    rendered3 = str(page._render_single_message_item(ready_msg, None, username="op1"))
    assert zero_hint in rendered3
    assert "Cần làm rõ thêm" not in rendered3
    assert "Ngoài khả năng hiện tại" not in rendered3


def test_matrix_toolbar_and_render_pivot_or_table_fallback() -> None:
    """Follow-up 1012: toolbar có nút Ma trận; có pivot render bảng Mantine (không AG Grid), thiếu pivot fallback Bảng."""
    import app.ui.pages.ai_analyst as page

    toolbar = page._render_top_toolbar(
        {"id": 7, "intent": {"visual_type": "MATRIX"}, "status": "OK", "chart_spec": {"chart_type": "matrix"}}
    )
    toolbar_str = str(toolbar)
    assert "ai-analyst-tb-view-matrix" in toolbar_str
    assert "Hiển thị dạng Ma trận" in toolbar_str
    assert "lucide:grid-3x3" in toolbar_str
    assert "ai-analyst-rail-btn-active" in toolbar_str

    cols = [
        {"name": "BRANCH", "label": "Chi nhánh", "data_type": "STRING"},
        {"name": "MONTH", "label": "Tháng", "data_type": "STRING"},
        {"name": "TOTAL", "label": "Doanh thu", "data_type": "NUMBER"},
    ]
    rows = [{"BRANCH": "Hà Nội", "MONTH": "2026-01", "TOTAL": 100}]
    pivot = {
        "row_headers": ["Hà Nội"],
        "col_headers": ["2026-01"],
        "cells": [[1000000]],
        "truncated": False,
        "row_label": "Chi nhánh",
        "col_label": "Tháng",
        "orientation": "Hàng: Chi nhánh · Cột: Tháng · Giá trị: Doanh thu",
    }
    vis = page.render_output_visual(
        chart_spec={"chart_type": "matrix", "title": "Ma trận doanh thu"},
        columns=cols,
        rows=rows,
        pivot=pivot,
        total_rows=1,
    )
    vis_str = str(vis)
    assert "AgGrid" not in vis_str
    assert "Table(" in vis_str
    assert "ai-analyst-matrix-table" in vis_str
    assert "ai-analyst-matrix-wrap" in vis_str
    assert "Hà Nội" in vis_str
    assert "2026-01" in vis_str
    assert "1,000,000" in vis_str
    assert "1 dòng × 1 cột" in vis_str
    assert "Hàng: Chi nhánh · Cột: Tháng" in vis_str
    assert "'textAlign': 'center'" in vis_str
    assert "'textAlign': 'right'" in vis_str

    fallback = page.render_output_visual(
        chart_spec={"chart_type": "matrix", "title": "Ma trận doanh thu"},
        columns=cols,
        rows=rows,
        pivot=None,
        total_rows=1,
    )
    assert "Table(" in str(fallback)
    assert "AgGrid" not in str(fallback)

    # Mục 9: Không lặp cảnh báo "Ma trận vượt giới hạn hiển thị" khi Matrix pivot đã có alert_box riêng
    dup_warn = "Ma trận vượt giới hạn hiển thị 200 hàng × 36 cột: chỉ hiển thị 200/250 hàng."
    other_warn = "Một cảnh báo khác."
    blk = page._render_msg_warnings_block(
        {
            "chart_spec": {"chart_type": "matrix"},
            "trace": {
                "intent_status": "READY",
                "warnings": [dup_warn, other_warn],
                "preview_data": {"pivot": {"row_headers": ["A"], "col_headers": ["B"]}},
            },
        }
    )
    assert blk is not None
    assert dup_warn not in str(blk)
    assert other_warn in str(blk)


def test_matrix_ui_bold_totals_chips_and_thinking_trace() -> None:
    """Matrix UI có cột & dòng Tổng cộng in đậm, thanh chip Chỉ số/Hàng/Cột và Trace hiển thị Suy luận của LLM."""
    import app.ui.pages.ai_analyst as page

    cols = [
        {"name": "BRANCH", "label": "Chi nhánh", "data_type": "STRING"},
        {"name": "MONTH", "label": "Tháng", "data_type": "STRING"},
        {"name": "AMT", "label": "Thành tiền", "data_type": "NUMBER"},
        {"name": "TEU", "label": "TEU", "data_type": "NUMBER"},
    ]
    rows = [{"BRANCH": "BDP", "MONTH": "2026-01", "AMT": 5000, "TEU": 10}]
    pivot = {
        "row_headers": ["BDP"],
        "col_headers": ["2026-01 · Thành tiền", "2026-01 · TEU"],
        "cells": [[5000, 10]],
        "truncated": False,
        "row_label": "Chi nhánh",
        "col_label": "Tháng",
        "value_label": "Thành tiền · TEU",
        "orientation": "Hàng: Chi nhánh · Cột: Tháng · Giá trị: Thành tiền · TEU",
        "available_dimensions": [{"idx": 0, "label": "Chi nhánh"}, {"idx": 1, "label": "Tháng"}],
        "available_measures": [{"idx": 0, "label": "Thành tiền"}, {"idx": 1, "label": "TEU"}],
        "matrix_options": {"row_dims": [0], "col_dims": [1], "measure_idx": None},
    }
    vis = page.render_output_visual(
        chart_spec={"chart_type": "matrix", "title": "Ma trận đa chỉ số"},
        columns=cols,
        rows=rows,
        pivot=pivot,
        total_rows=1,
        msg_id=88,
    )
    vis_str = str(vis)
    assert "Tổng cộng · Thành tiền" in vis_str
    assert "Tổng cộng · TEU" in vis_str
    assert "ai-analyst-matrix-total-col" in vis_str
    assert "ai-analyst-matrix-total-row" in vis_str
    assert "'fontWeight': 700" in vis_str
    assert "ai-analyst-matrix-controls" in vis_str
    assert "ai-analyst-matrix-chip" in vis_str
    assert "Chỉ số:" in vis_str
    assert "Hàng:" in vis_str
    assert "Cột:" in vis_str

    trace_node = page._render_trace_steps_block(
        {
            "duration_ms": 1200,
            "compiled_sql": "SELECT 1",
            "trace": {
                "steps": [{"step": 1, "title": "Gọi LLM", "status": "OK", "duration_ms": 900, "detail": "ok"}],
                "llm_raw_output": '{"intent_status":"READY"}',
                "llm_metrics": {
                    "prompt_tokens": 300,
                    "eval_tokens": 80,
                    "thoughts_tokens": 64,
                    "thinking_level": "low",
                    "thoughts_preview": "Bước 1: chọn bảng FACT_BILL...",
                },
            },
        },
        open_by_default=True,
    )
    tr_str = str(trace_node)
    assert "Suy luận của LLM (think=low · 64 tokens)" in tr_str
    assert "Bước 1: chọn bảng FACT_BILL..." in tr_str
    assert "thinking 64" in tr_str


def test_all_chart_types_render_chip_controls_for_multi_measure_and_multi_dim() -> None:
    """Bar, Line, Pie, KPI đều hiển thị cụm chip Chỉ số / Hàng / Cột khi có nhiều chiều hoặc nhiều measure."""
    import app.ui.pages.ai_analyst as page

    cols = [
        {"name": "BRANCH", "label": "Chi nhánh", "data_type": "STRING"},
        {"name": "MONTH", "label": "Tháng", "data_type": "STRING"},
        {"name": "AMT", "label": "Thành tiền", "data_type": "NUMBER"},
        {"name": "TEU", "label": "TEU", "data_type": "NUMBER"},
    ]
    rows = [
        {"BRANCH": "BDP", "MONTH": "2026-01", "AMT": 1000, "TEU": 2},
        {"BRANCH": "BDP", "MONTH": "2026-02", "AMT": 1500, "TEU": 3},
        {"BRANCH": "GML", "MONTH": "2026-01", "AMT": 2000, "TEU": 4},
    ]
    intent = {
        "dimensions": [{"field_id": 1}, {"field_id": 2, "date_part": "MONTH"}],
        "measures": [{"field_id": 3, "aggregation": "SUM"}, {"field_id": 4, "aggregation": "SUM"}],
    }

    for ctype, expected_labels in (
        ("bar", ("Chỉ số:", "Hàng (Trục X):", "Cột (Phân nhóm):", "Gộp chung")),
        ("line", ("Chỉ số:", "Hàng (Trục X):", "Cột (Phân nhóm):", "Gộp chung")),
        ("pie", ("Chỉ số:", "Nhóm:")),
        ("kpi", ("Chỉ số:", "4,500", "9")),
    ):
        node = page.render_output_visual(
            chart_spec={"chart_type": ctype, "title": f"Demo {ctype}", "x_field": "MONTH"},
            columns=cols,
            rows=rows,
            msg_id=101,
            intent=intent,
        )
        s = str(node)
        assert "ai-analyst-matrix-controls" in s
        assert "ai-analyst-matrix-chip" in s
        for lbl in expected_labels:
            assert lbl in s


def test_poll_skips_redundant_dom_update_and_visual_slot_isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    """Poll khi RUNNING khong thay doi phai tra no_update (khong giat DOM); visual slot tach rieng tung msg."""
    from dash import no_update

    import app.ui.pages.ai_analyst as page
    from app.schemas.errors import ServiceResult

    msg_running = {
        "id": 77,
        "role": "ASSISTANT",
        "status": "RUNNING",
        "content": "Đang phân tích...",
        "trace": {"started_at_ms": 1000, "steps": [{"step": 1, "key": "llm_1", "status": "RUNNING", "detail": "Đợi LLM"}]},
    }
    sig1 = page._trace_poll_signature(msg_running)
    assert sig1 == page._trace_poll_signature(dict(msg_running))
    assert "ai-analyst-msg-visual-slot" not in str(page._render_single_message_item(msg_running, None))

    msg_done = {
        "id": 77,
        "role": "ASSISTANT",
        "status": "OK",
        "content": "Xong",
        "row_count": 0,
        "trace": {"steps": [{"step": 1, "key": "llm_1", "status": "OK", "detail": "Xong"}]},
    }
    assert "ai-analyst-msg-visual-slot" in str(page._render_single_message_item(msg_done, 77))

    ctx = Ctx(user_id=1, username="admin", full_name="Admin", role=Role.ADMIN)
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctx)
    monkeypatch.setattr(page, "get_running_message_progress", lambda _ctx, _mid: ServiceResult.success(msg_running))

    # Poll cung signature -> tra no_update cho DOM & SQL panel.
    dis, new_sig, live_dom, sql_dom, done_seq = page.on_analyst_poll(
        1,
        {"running_msg_id": 77, "live_user_msg": {"id": 76, "role": "USER", "content": "Hỏi"}},
        sig1,
        0,
    )
    assert dis is False
    assert new_sig is no_update
    assert live_dom is no_update
    assert sql_dom is no_update
    assert done_seq is no_update

    # Khi job hoan tat -> dung interval va tang job_done_seq.
    monkeypatch.setattr(page, "get_running_message_progress", lambda _ctx, _mid: ServiceResult.success(msg_done))
    dis2, new_sig2, _live2, _sql2, done_seq2 = page.on_analyst_poll(2, {"running_msg_id": 77}, sig1, 4)
    assert dis2 is True
    assert new_sig2 is None
    assert done_seq2 == 5


def test_samples_modal_and_dynamic_welcome_chips(monkeypatch: pytest.MonkeyPatch) -> None:
    """Modal khai báo câu hỏi mẫu cho phép mở, thêm, di chuyển, xóa, lưu, khôi phục mặc định và cập nhật chip màn chào."""
    from types import SimpleNamespace

    import app.ui.pages.ai_analyst as page
    from app.schemas.ai_analyst import DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS
    from app.schemas.errors import ServiceResult

    ctx = Ctx(user_id=1, username="admin", full_name="Admin", role=Role.ADMIN)
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctx)

    rows_ui, badge_txt = page._render_samples_editor_rows(["Q1", "Q2"])
    assert badge_txt == "2 / 20 câu hỏi"
    assert "ai-analyst-sample-item-input" in str(rows_ui)

    fake_trig = SimpleNamespace(triggered_id=None, triggered=[])
    monkeypatch.setattr(page.dash, "ctx", fake_trig)

    # 1. Mở modal -> tải cấu hình hiện tại
    saved_calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        page,
        "get_model_sample_questions_cfg",
        lambda _ctx, mid: ServiceResult.success(
            {"model_id": mid, "questions": ["Mẫu 1", "Mẫu 2"], "custom_questions": ["Mẫu 1", "Mẫu 2"], "is_custom": True}
        ),
    )
    fake_trig.triggered_id = "ai-analyst-btn-open-samples"
    fake_trig.triggered = [{"prop_id": "ai-analyst-btn-open-samples.n_clicks", "value": 1}]
    opened, _list, draft, badge, new_val, _btn_lbl, _active_s, _hist = page.on_samples_modal_action(
        1, 0, 0, 0, 0, "10:100", [], [], False, [], "", [], {"session_id": None}
    )
    assert opened is True
    assert draft == ["Mẫu 1", "Mẫu 2"]
    assert badge == "2 / 20 câu hỏi"
    assert new_val == ""

    # 2. Thêm câu hỏi mới
    fake_trig.triggered_id = "ai-analyst-btn-sample-add"
    fake_trig.triggered = [{"prop_id": "ai-analyst-btn-sample-add.n_clicks", "value": 1}]
    opened, _list, draft, badge, new_val, _btn_lbl, _active_s, _hist = page.on_samples_modal_action(
        1, 1, 0, 0, 0, "10:100", [], [], True, ["Mẫu 1", "Mẫu 2"], "  Mẫu 3 mới  ", ["Mẫu 1", "Mẫu 2"], {"session_id": None}
    )
    assert opened is True
    assert draft == ["Mẫu 1", "Mẫu 2", "Mẫu 3 mới"]
    assert badge == "3 / 20 câu hỏi"
    assert new_val == ""

    # 3. Di chuyển item index 2 lên trên
    fake_trig.triggered_id = {"type": "ai-analyst-sample-move", "idx": 2, "dir": "up"}
    fake_trig.triggered = [{"prop_id": '{"dir":"up","idx":2,"type":"ai-analyst-sample-move"}.n_clicks', "value": 1}]
    _opened, _list, draft, _badge, _new_val, _btn_lbl, _active_s, _hist = page.on_samples_modal_action(
        1, 1, 0, 0, 0, "10:100", [0, 0, 1], [], True, draft, "", draft, {"session_id": None}
    )
    assert draft == ["Mẫu 1", "Mẫu 3 mới", "Mẫu 2"]

    # 4. Xóa item index 0
    fake_trig.triggered_id = {"type": "ai-analyst-sample-del", "idx": 0}
    fake_trig.triggered = [{"prop_id": '{"idx":0,"type":"ai-analyst-sample-del"}.n_clicks', "value": 1}]
    _opened, _list, draft, badge, _new_val, _btn_lbl, _active_s, _hist = page.on_samples_modal_action(
        1, 1, 0, 0, 0, "10:100", [], [1], True, draft, "", draft, {"session_id": None}
    )
    assert draft == ["Mẫu 3 mới", "Mẫu 2"]
    assert badge == "2 / 20 câu hỏi"

    # 5. Lưu cấu hình -> đóng modal, cập nhật badge nút, active store và chip ở màn chào
    def _fake_save(_ctx: object, payload: Any) -> ServiceResult:
        data = payload.model_dump() if hasattr(payload, "model_dump") else dict(payload)
        saved_calls.append(data)
        qs = list(data["questions"])
        return ServiceResult.success(
            {"model_id": data["model_id"], "questions": qs, "custom_questions": qs, "is_custom": bool(qs)}
        )

    monkeypatch.setattr(page, "save_model_sample_questions_cfg", _fake_save)
    fake_trig.triggered_id = "ai-analyst-btn-samples-save"
    opened, _list, draft, _badge, _new_val, btn_lbl, active_s, hist = page.on_samples_modal_action(
        1, 1, 1, 0, 0, "10:100", [], [], True, draft, "", ["Mẫu 3 mới", "Mẫu 2"], {"session_id": None}
    )
    assert opened is False
    assert saved_calls == [{"model_id": 10, "questions": ["Mẫu 3 mới", "Mẫu 2"]}]
    assert btn_lbl == "Câu hỏi mẫu (2)"
    assert active_s == ["Mẫu 3 mới", "Mẫu 2"]
    assert "Mẫu 3 mới" in str(hist)

    # 6. Click chip đọc đúng active store
    fake_trig.triggered_id = {"type": "ai-analyst-sample-chip", "idx": 0}
    assert page.on_sample_chip_click([1, None], active_s) == "Mẫu 3 mới"

    # 7. Khôi phục mặc định
    fake_trig.triggered_id = "ai-analyst-btn-samples-reset"
    opened, _list, draft, _badge, _new_val, btn_lbl, active_s, hist = page.on_samples_modal_action(
        1, 1, 1, 1, 0, "10:100", [], [], True, draft, "", draft, {"session_id": None}
    )
    assert opened is False
    assert saved_calls[-1] == {"model_id": 10, "questions": []}
    assert btn_lbl == "Câu hỏi mẫu"
    assert active_s == list(DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS)
    assert DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS[0] in str(hist)


