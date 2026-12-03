---
incident_id: INC-20261202-001
task_id: 66-queue-health-tab
status: promoted-to-lesson
severity: high
technologies:
  - python
  - dash
  - dash-mantine-components
affected_files:
  - app/ui/pages/queue_health.py
  - app/ui/pages/dashboard.py
  - app/ui/components/lov_helpers.py
related_lessons:
  - UI-001
created_at: "2026-12-02"
resolved_at: "2026-12-02"
---

# Incident: Lỗi "duplicate paths" và HTTP 500 khi các module trang Dash import lẫn nhau

## Expected behavior
Mỗi trang trong `app/ui/pages/*.py` chỉ được đăng ký đúng một lần vào `dash.page_registry` theo đường dẫn `path` đã khai báo.

## Actual behavior
Khi một trang Dash import hàm định dạng hoặc hằng số trực tiếp từ một trang khác (ví dụ `from app.ui.pages.dashboard import ...`), cùng một file trang bị Python nạp dưới hai tên module khác nhau (`pages.dashboard` từ cơ chế discovery của Dash và `app.ui.pages.dashboard` từ câu lệnh import tường minh). Cả hai lần nạp đều gọi `dash.register_page(...)` trên cùng một `path`, gây lỗi `"duplicate paths"` và làm mọi request trả về HTTP 500.

## Reproduction steps
1. Trong một file thuộc `app/ui/pages/` (ví dụ `queue_health.py`), thêm `from app.ui.pages.dashboard import format_short_dt`.
2. Khởi chạy ứng dụng Dash để cơ chế discovery quét `app/ui/pages/`.
3. Gửi request tới bất kỳ route nào của ứng dụng.

## Sanitized error output
```text
dash.exceptions.PageError: Duplicate paths found in page_registry
```

## Investigation timeline
- Phát hiện và ghi nhận trực tiếp trong docstring của `app/ui/pages/queue_health.py` (commit `ef2c38e`, task `66-queue-health-tab`).
- Áp dụng lại quy tắc tách helper dùng chung sang `app/ui/components/lov_helpers.py` trong task `111-shared-lov-and-studio-params` (commit `3de9909`) thay vì import giữa `report_lovs.py`, `report_admin.py` và `report_studio.py`.

## Hypotheses considered
1. Bọc `try ... except Exception: pass` quanh `dash.register_page(...)` là đủ. (Chưa triệt để vì vẫn nạp trùng callback trong module page thứ hai).
2. Cấm hoàn toàn import chéo giữa các file trong `app/ui/pages/` và chuyển mọi helper dùng chung sang `app/ui/components/` hoặc `app/services/`. (Xác nhận đúng).

## Confirmed root cause
Dash page discovery nạp module theo namespace tương đối `pages.<module>`, khác với đường dẫn import tuyệt đối `app.ui.pages.<module>` trong `sys.modules`. Python coi đây là hai module độc lập và thực thi toàn bộ top-level code (gồm `dash.register_page` và `@callback`) hai lần.

## Fix applied
- Không import giữa các module trong `app/ui/pages/`.
- Tách hàm UI/helper dùng chung sang `app/ui/components/` (như `app/ui/components/lov_helpers.py`).
- Bổ sung unit test kiểm tra AST tự động tại `tests/unit/test_page_registry_guard.py`.

## Verification performed
- `uv run pytest tests/unit/test_page_registry_guard.py -v` xanh trên toàn bộ các file `app/ui/pages/*.py`.

## Remaining risks
- Không còn rủi ro nếu test guard luôn chạy trong suite unit test và CI.

## Lesson decision
- Tạo candidate / lesson mới: [UI-001](../../lessons/UI-001-avoid-duplicate-dash-page-registration.md) (`promoted-to-lesson`).
