---
id: UI-008
title: Canh giữa hàng dọc cho Checkbox và Switch khi đứng cùng hàng với TextInput hoặc Select có nhãn
status: active
severity: medium

scope:
  paths:
    - app/ui/pages/**
    - app/ui/components/**
    - app/ui/assets/custom.css
  symbols:
    - dmc.Switch
    - dmc.Checkbox
    - rh-inline-switch-cell
  excluded_paths:
    - tests/fixtures/**

technologies:
  - python
  - css
  - dash
  - dash-mantine-components

error_signatures:
  - switch misaligned vertically next to labeled textinput
  - checkbox sits at bottom edge or floats into label row in dmc.Grid

root_cause_categories:
  - label-height-offset-ignored-in-mixed-control-row
  - flex-end-aligns-track-bottom-instead-of-input-center

provenance:
  source_type: task-review
  source_ref: 121-api-integration-flows
  discovered_in_branch: feat/120-dataset-core-upload
  discovered_in_commit: 06c1b6f
  created_by: ai-proposed-human-approved

evidence:
  - type: code
    ref: app/ui/assets/custom.css
  - type: code
    ref: app/ui/pages/integrations.py
  - type: test
    ref: tests/unit/test_page_integrations.py

validity:
  last_verified_date: "2026-12-06"
  last_verified_branch: feat/120-dataset-core-upload
  last_verified_commit: 06c1b6f
  expires_after_days: 180
  revalidate_when:
    - app/ui/assets/custom.css
    - app/ui/pages/**

usage:
  retrieved_count: 1
  applied_count: 1
  prevented_issue_count: 1
  failed_application_count: 0
  last_retrieved: "2026-12-06"
  last_applied: "2026-12-06"
  last_result: applied_in_integrations_ui

automation:
  regression_guard: tests/unit/test_page_integrations.py
  ci_required: true

lifecycle:
  supersedes: []
  superseded_by: null
  related_lessons:
    - UI-007
  quarantine_reason: null
---

# UI-008: Canh giữa hàng dọc cho Checkbox và Switch khi đứng cùng hàng với TextInput hoặc Select có nhãn

## Context
Áp dụng cho mọi bố cục hàng ngang (`dmc.Grid`, `dmc.Group`, `dmc.SimpleGrid`) đặt `dmc.Switch` hoặc `dmc.Checkbox` nằm cạnh các ô có nhãn phía trên như `dmc.TextInput`, `dmc.Select` (poplist), `dmc.NumberInput`.

## Symptoms
- Nếu đặt `align="center"` cho cả `dmc.Grid`: `Switch`/`Checkbox` bị đẩy vọt lên giữa tổng chiều cao `(nhãn + hộp nhập)`, lệch hẳn lên phía nhãn chữ của ô kế bên.
- Nếu đặt `align="flex-end"` cho `dmc.Grid`: đáy của `Switch` (cao ~20px) chạm sát viền dưới của hộp `TextInput` (cao ~30px ở `size="xs"`), làm tâm của nút gạt bị tụt thấp hơn tâm ngang của hộp chữ và poplist.

## Error signatures
- `switch misaligned vertically next to labeled textinput`
- `checkbox sits at bottom edge or floats into label row in dmc.Grid`

## Root cause
Các control `TextInput` / `Select` có phần `.mantine-InputWrapper-label` chiếm chiều cao phía trên hộp nhập thực tế, trong khi `Switch` / `Checkbox` có nhãn nằm ngang bên cạnh thân nút gạt (không có nhãn đỉnh). Căn chỉnh trực tiếp trên khung bao ngoài (`align="center"` hoặc `align="flex-end"`) so sánh toàn khối `(label + input)` với thân `Switch` nên không bao giờ trùng tâm hộp input.

## Why the previous approach failed
Dùng `dmc.Grid(align="flex-end")` chỉ khớp mép đáy chứ không khớp trục tâm ngang của hộp nhập 30px/36px, nhìn bằng mắt thường thấy hàng bị gãy khúc (như cụm `Bật lịch chạy` — `Biểu thức lịch chạy` — `Đang hoạt động`).

## Immediate workaround
Không gán `margin-top` bằng số pixel cứng rời rạc trong từng trang Python (vi phạm quy tắc không hardcode `px` trong page).

## Permanent fix
- Bọc `dmc.Switch` hoặc `dmc.Checkbox` (khi đứng chung hàng với `TextInput` / `Select` có nhãn) trong container mang class CSS dùng chung `.rh-inline-switch-cell` khai báo trong `app/ui/assets/custom.css`:
  - Bù phần chiều cao dòng nhãn phía trên bằng `padding-top` theo biến font/spacing của Mantine.
  - Đặt `min-height` bằng đúng chiều cao hộp input cùng cỡ (`--mantine-input-height-xs` / `--mantine-input-height-sm`) kèm `display: flex; align-items: center;` để trục tâm của `Switch` / `Checkbox` thẳng hàng tuyệt đối với trục tâm của hộp `TextInput` và poplist `Select`.

## Prevention checklist
- Mọi nơi xếp `dmc.Switch` hoặc `dmc.Checkbox` chung hàng `dmc.Grid` / `dmc.Group` với `TextInput`, `NumberInput`, `PasswordInput`, `Select`, `MultiSelect` có `label` đều phải bọc bằng `.rh-inline-switch-cell`.
- Không viết inline `style={"marginTop": "...px"}` trong file trang Python.

## Verification
- Chạy unit test giao diện `uv run pytest tests/unit/test_page_integrations.py -q` và kiểm tra trực quan ở cả `1440×900` và `1366×768`.

## Regression guard
- Kiểm tra class `.rh-inline-switch-cell` trên các vùng chứa `Switch` cùng hàng trong `tests/unit/test_page_integrations.py`.

## Applicability
- **Áp dụng khi**: `dmc.Switch` hoặc `dmc.Checkbox` nằm cùng hàng ngang với bất kỳ input/select nào có `label` phía trên.
- **Không áp dụng khi**: hàng chỉ gồm toàn các `Switch`/`Checkbox` đứng với nhau hoặc các input không có `label` (khi đó `dmc.Group(align="center")` đã thẳng tâm tự nhiên).

## Related tasks and incidents
- Task liên quan: `121-api-integration-flows` (`06c1b6f`).

## Change history
- 2026-12-06: Khởi tạo và kích hoạt `UI-008` theo quy chuẩn căn hàng biểu mẫu của người dùng.
