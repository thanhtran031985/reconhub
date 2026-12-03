---
id: CAND-SQL-001
target_lesson_id: SQL-001
title: Tách nhánh biên dịch SQL thực thi (for_run / unpaged) khỏi trần PREVIEW_MAX_ROWS và không bind hằng số giới hạn vào tham số mặc định Python
status: candidate
severity: high

scope:
  paths:
    - app/services/semantic_query.py
    - app/services/report_run.py
    - app/services/report_studio.py
  symbols:
    - get_semantic_sql_debug
    - _execute_semantic_page
    - _pivot_matrix
  excluded_paths: []

technologies:
  - python
  - sqlalchemy
  - polars

error_signatures:
  - FETCH FIRST 500 ROWS ONLY
  - Kết quả đã bị cắt ngắn, chỉ hiển thị 200 dòng đầu
  - capped.data truncated assertion

root_cause_categories:
  - preview-limit-leaked-into-runtime
  - python-default-arg-late-binding

source_incidents:
  - 113-semantic-viewer-sql-chart-layout

compared_lessons: []
created_at: "2026-12-03"
next_review_date: "2027-03-03"
created_by: ai-proposed
---

# CAND-SQL-001: Tách nhánh biên dịch SQL thực thi (for_run / unpaged) khỏi trần PREVIEW_MAX_ROWS và không bind hằng số giới hạn vào tham số mặc định Python

## Root cause hypothesis
1. Đường xem trước (Studio preview) áp trần an toàn `PREVIEW_MAX_ROWS` (500) / `CHART_MAX_POINTS` (50) / `_MATRIX_MAX_ROWS×_MATRIX_MAX_COLS` (50×20). Khi viewer (`get_run_sql`, `_execute_semantic_page`) dùng chung đường preview hoặc cố định `page_size=200` cho các visual tổng hợp (`MATRIX`, `BAR`, `LINE`), kết quả thực tế bị cắt ngắn ở 500/200 dòng và `SQL thực hiện` hiển thị sai `FETCH FIRST 500 ROWS ONLY`.
2. Khi tách tham số giới hạn thành hàm có default arg `max_rows=_MATRIX_MAX_ROWS`, Python đánh giá default lúc `def` nên test monkeypatch `studio_mod._MATRIX_MAX_ROWS = 1` lúc runtime bị mất tác dụng.

## Current evidence
- Trong task `113-semantic-viewer-sql-chart-layout`:
  - `app/services/semantic_query.py` (`get_semantic_sql_debug` hỗ trợ `for_run=True` + `unpaged=True`) và `app/services/report_run.py` (`_execute_semantic_page` dùng `open_semantic_export_stream` cho `MATRIX`/`BAR`/`LINE`, phân trang thật cho `TABLE`).
  - `app/services/report_studio.py` (`_pivot_matrix` dùng cờ `unbounded: bool = False` và đọc `_MATRIX_MAX_ROWS`/`_MATRIX_MAX_COLS` động trong thân hàm).
- Kiểm chứng bởi `test_get_run_sql_semantic_uses_run_paging_not_preview_500`, `test_viewer_full_matrix_and_chart_no_truncation_with_per_chart_excel` (`tests/unit/test_report_viewer_semantic.py`), và `test_preview_studio_visual_matrix_pivot_and_truncation` (`tests/unit/test_report_studio_persistence.py`).

## Missing evidence
- Cần phê duyệt của người dùng/maintainer cho lần kích hoạt đầu tiên từ `candidate` lên `active` (`SQL-001`).

## Promotion conditions
- Đã có kiểm thử hồi quy tự động ở cả tầng unit service (`test_report_viewer_semantic.py`, `test_report_studio_persistence.py`) lẫn E2E (`test_report_studio_e2e.py`).
- Duyệt kích hoạt thành `SQL-001` (`active`).

## Proposed prevention checklist
- Không dùng lại `for_run=False` (preview path) cho `get_run_sql` hoặc chạy báo cáo Viewer; truyền rõ `for_run=True` (và `unpaged=True` với visual không phân trang như `MATRIX`/`BAR`/`LINE`).
- Không gán trực tiếp hằng số module có thể bị override trong test làm default arg của hàm Python; dùng sentinel/boolean flag (`unbounded: bool = False`) và đọc hằng số trong thân hàm.

## Compared lessons
- Sẽ đối chiếu tự động bằng `detect_duplicates.py` và kiểm chứng bằng `uv run poe memory-check`.
