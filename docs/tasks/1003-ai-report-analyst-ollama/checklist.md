# Checklist kiểm thử — 1003-ai-report-analyst-ollama

Mục đích: Kiểm thử chức năng AI Report Analyst (Ollama → Semantic Intent → SQL Guard → Chart/Table/Excel/Word), kiểm kê 100% component có action trên `/ai-analyst`, scroll 2D `E2E-001` và bảo mật anti-IDOR.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | AI Planner sinh `SemanticQueryIntent` + Self-Correction | Ollama trả JSON hợp lệ → `resolve_semantic_plan` → `semantic_sql` + `sql_guard`; khi sai tên trường tự sửa 1 lần thành công | ⬜ |
| **TC-FN-02** | Chặn trường `HIDDEN` & SQL không an toàn | Từ chối `HIDDEN`, DDL/DML hoặc model chưa `ACTIVE` (`MODEL_VERSION_LOCKED`) | ⬜ |
| **TC-FN-03** | Sinh Chart & Table từ kết quả query | Dựng đúng cấu hình `bar` / `line` / `pie` / `kpi` và bảng dữ liệu chuẩn | ⬜ |
| **TC-FN-04** | Export Excel (`.xlsx`) & Word (`.docx`) | Tạo file `.xlsx` (2 sheet) và `.docx` (tiêu đề, nhận xét, bảng số liệu, phụ lục SQL) mở đọc hợp lệ | ⬜ |

---

## 2. Bảng kiểm kê 100% component có action trên màn hình `/ai-analyst` (E2E + Scroll `E2E-001`)

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi (`rAF < 1500 ms` + scroll `E2E-001`) | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Sidebar / Chat Header | Select Semantic Model, Select Ollama Model, Nút tạo phiên mới, Chọn phiên lịch sử | Nạp đúng ngữ cảnh model, đổi phiên mượt | ⬜ |
| **TC-UI-02** | Chat Input | Chip câu hỏi gợi ý, Ô nhập câu hỏi + Nút Gửi | Hiện tiến trình đang xử lý (`UI-013`), trả kết quả vào Output Canvas | ⬜ |
| **TC-UI-03** | Output Toolbar & Tabs | Chuyển 3 tab (`Biểu đồ & Tóm tắt` / `Bảng dữ liệu` / `Kiểm chứng & SQL`), Đổi loại Chart, Nút `Chạy lại Test` | Render Chart Plotly & Tabulator mượt, kiểm chứng được SQL & thời gian | ⬜ |
| **TC-UI-04** | Export | Nút `Xuất Excel (.xlsx)` & Nút `Xuất Word (.docx)` | Tải thành công cả 2 định dạng qua HTTP 200 | ⬜ |
| **TC-UI-05** | Layout & Scroll 2D | Kiểm chứng ở `1440×900` (Light/Dark) và `1366×768` | Đủ 4 trạng thái, không tràn viewport, scroll 2D nội bộ đạt `E2E-001` | ⬜ |

---

## 3. Kiểm thử hồi quy, Bảo mật & Data Model Explorer

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | Migration Alembic + `uv run poe schema-introspect --check` | Upgrade/downgrade/upgrade sạch trên SQLite, 0 drift | ⬜ |
| **TC-REG-02** | `uv run poe typecheck`, `uv run poe lint`, `uv run poe memory-check` | 0 lỗi | ⬜ |
| **TC-SEC-01** | `uv run poe security-check` & Anti-IDOR `/download/ai-analyst-export/*` | 6/6 pass; user khác tải export bị chặn `403` | ⬜ |
| **TC-REG-03** | Unit tests + `tests/e2e/test_ai_analyst_e2e.py` + `ponytail-review` | 100% pass, `Verdict: Ship.` | ⬜ |
