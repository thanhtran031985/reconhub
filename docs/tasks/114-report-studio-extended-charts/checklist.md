# Checklist kiểm thử — 114-report-studio-extended-charts

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Migration & constraint `ck_recon_rpt_visual_type` | Chấp nhận `PIE`, `DONUT`, `TREEMAP`, `AREA`, `COMBO`; từ chối giá trị không hợp lệ; downgrade sạch | ⬜ |
| **TC-FN-02** | Validate Data Wells cho từng loại chart mới | `PIE`/`DONUT` yêu cầu 1 `X` + 1 `Y`; `TREEMAP` yêu cầu `X` + 1 `Y`; `AREA` yêu cầu `X` + `Y`; `COMBO` yêu cầu `X` + `Y` + `Y2` | ⬜ |
| **TC-FN-03** | Query Planner & Preview dữ liệu | Sinh SQL hợp lệ, áp dụng giới hạn `chart_max_points` và đánh dấu `truncated` khi vượt ngưỡng | ⬜ |
| **TC-FN-04** | Tùy chọn cấu hình `BAR` (`stack` / `horizontal`) & `AREA` (`stacked`) | Lưu trong `config` JSON và render đúng `barmode` / `orientation` / `stackgroup` | ⬜ |
| **TC-FN-05** | Per-visual Export XLSX/CSV trên Report Viewer | Xuất file thành công cho các visual loại `PIE`, `DONUT`, `TREEMAP`, `AREA`, `COMBO` | ⬜ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Chọn & chuyển đổi loại biểu đồ trên Report Studio Designer | Hiện đủ icon/tên tiếng Việt, chuyển đổi remap well hợp lý, cảnh báo nếu mất trường không tương thích | ⬜ |
| **TC-UI-02** | 4 trạng thái visual (Loading / Empty / Error+Retry / Data) | Hiển thị đầy đủ Skeleton, EmptyState, Error+Retry, và chart dữ liệu thật | ⬜ |
| **TC-UI-03** | Chủ đề Sáng / Tối (Light / Dark) ở 1440×900 và 1366×768 | Màu chữ, lưới, nền, series đồng bộ `tokens.json`; không tràn trang, không lỗi JS console | ⬜ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ⬜ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ⬜ |
| **TC-REG-03** | `uv run poe schema-introspect --check` | Manifest và history khớp DB model, drift = 0 | ⬜ |
| **TC-REG-04** | `uv run poe test-engine` | Toàn bộ unit/integration test xanh | ⬜ |
| **TC-REG-05** | `uv run poe e2e` | Toàn bộ E2E Playwright xanh | ⬜ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt (zero leaks/injections) | ⬜ |
| **TC-SEC-02** | Phân quyền truy cập (RBAC) | Service gọi `require_role(ctx, ...)` đúng vai trò quy định | ⬜ |
| **TC-SEC-03** | Bảo vệ dữ liệu & Bí mật | Không leak SQL/secret/stacktrace ra UI, `dcc.Store` hoặc log | ⬜ |
