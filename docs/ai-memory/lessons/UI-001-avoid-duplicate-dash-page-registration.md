---
id: UI-001
title: Không import trực tiếp giữa các module trang Dash trong app/ui/pages
status: active
severity: high

scope:
  paths:
    - app/ui/pages/**
  symbols:
    - dash.register_page
  excluded_paths:
    - tests/**

technologies:
  - python
  - dash
  - dash-mantine-components

error_signatures:
  - duplicate page registration
  - duplicate paths
  - Duplicate paths found in page_registry

root_cause_categories:
  - circular-import
  - page-imported-from-another-page

provenance:
  source_type: incident
  source_ref: INC-20261202-001
  discovered_in_branch: feat/66-queue-health-tab
  discovered_in_commit: ef2c38e
  created_by: ai-proposed-human-approved

evidence:
  - type: code
    ref: app/ui/pages/queue_health.py
  - type: code
    ref: app/ui/components/lov_helpers.py
  - type: code
    ref: app/ui/formatters.py
  - type: test
    ref: tests/unit/test_page_registry_guard.py
  - type: commit
    ref: 2d188b4

validity:
  last_verified_date: "2026-12-05"
  last_verified_branch: feat/118-codebase-audit-and-optimization
  last_verified_commit: 2d188b4
  expires_after_days: 180
  revalidate_when:
    - app/ui/app.py
    - app/ui/pages/**

usage:
  retrieved_count: 0
  applied_count: 1
  prevented_issue_count: 1
  failed_application_count: 0
  last_retrieved: "2026-12-02"
  last_applied: "2026-12-02"
  last_result: prevented_issue

automation:
  regression_guard: tests/unit/test_page_registry_guard.py
  ci_required: true

lifecycle:
  supersedes: []
  superseded_by: null
  related_lessons: []
  quarantine_reason: null
---

# UI-001: Không import trực tiếp giữa các module trang Dash trong app/ui/pages

## Context
Trong ReconHub, các màn hình thuộc `app/ui/pages/*.py` được Dash tự động quét và nạp vào `dash.page_registry` khi khởi tạo ứng dụng.

## Symptoms
- Khởi động server hoặc mở trang bất kỳ bị HTTP 500 kèm lỗi trùng đường dẫn trang (`duplicate paths`) hoặc trùng output callback.
- Cùng một trang xuất hiện hai lần dưới hai khóa module (`pages.<mod>` và `app.ui.pages.<mod>`).

## Error signatures
- `duplicate page registration`
- `duplicate paths`
- `Duplicate paths found in page_registry`

## Root cause
Dash nạp các file trong thư mục `pages` dưới tên module `pages.<mod>`. Khi một file page khác viết `from app.ui.pages.<mod> import ...`, Python nạp lại chính file đó thành một module thứ hai trong `sys.modules`, kích hoạt lại toàn bộ lệnh `dash.register_page(...)` và `@callback` ở mức module.

## Why the previous approach failed
Import trực tiếp hàm tiện ích hoặc hằng số từ một page có sẵn (ví dụ muốn dùng lại `format_short_dt` từ `dashboard.py` sang `queue_health.py`) tuy tiện ngắn hạn nhưng phá vỡ cơ chế module discovery của Dash. Việc chỉ bọc `try ... except` quanh `register_page` không ngăn được việc đăng ký lặp các `@callback` trong cùng file.

## Immediate workaround
Sao chép cục bộ hàm định dạng rất nhỏ (3–5 dòng) ngay trong page nếu chưa tách module dùng chung (đã ghi chú rõ trong `app/ui/pages/queue_health.py`). Đây không phải permanent fix cho logic lớn.

## Permanent fix
- Tuyệt đối không import từ `app.ui.pages.*` hay `pages.*` bên trong bất kỳ file nào thuộc `app/ui/pages/`.
- Đặt component, hàm dựng giao diện và helper dùng chung giữa nhiều trang vào `app/ui/components/` (ví dụ `app/ui/components/lov_helpers.py`).
- Đặt hằng số/nghiệp vụ dùng chung vào `app/services/` hoặc `app/schemas/`.

## Prevention checklist
- Trước khi chia sẻ helper/component giữa hai màn hình, tạo hoặc mở rộng module trong `app/ui/components/` thay vì import từ `app/ui/pages/`.
- Kiểm tra mọi câu lệnh `import` ở đầu file `app/ui/pages/*.py` không chứa `app.ui.pages` hoặc relative import cùng thư mục `pages`.
- Đảm bảo mỗi `path` và `path_template` trong `dash.register_page(...)` là duy nhất trên toàn bộ `app/ui/pages/`.

## Verification
- Chạy lệnh: `uv run pytest tests/unit/test_page_registry_guard.py -v`
- Kết quả mong đợi: cả 2 test kiểm tra không có cross-page import và không trùng static path đều `PASSED`.

## Regression guard
- Unit test tĩnh bằng AST tại `tests/unit/test_page_registry_guard.py` chạy tự động trong `uv run poe test-engine` trên CI.

## Applicability
- **Áp dụng khi**: tạo mới, tách file hoặc chia sẻ hàm/component/hằng số cho bất kỳ file nào trong `app/ui/pages/**`.
- **Không áp dụng khi**: viết unit test trong `tests/**` cần import trực tiếp một module `app.ui.pages.<name>` để kiểm thử hàm helper/callback đơn lẻ.

## Related tasks and incidents
- Incident gốc: [INC-20261202-001](../incidents/2026/INC-20261202-001-dash-duplicate-page-registration.md)
- Task liên quan: `66-queue-health-tab` (`ef2c38e`), `111-shared-lov-and-studio-params` (`3de9909`).

## Change history
- 2026-12-02: Khởi tạo và kích hoạt `UI-001` kèm automated AST guard `tests/unit/test_page_registry_guard.py`.
- 2026-12-05: Xác minh lại trên `2d188b4` (Task 118) và gom `format_short_dt` / `format_date_range` từ `dashboard.py`, `history.py`, `queue_health.py` về `app/ui/formatters.py`.
