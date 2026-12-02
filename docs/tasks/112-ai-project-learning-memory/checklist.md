# Checklist kiểm thử — 112-ai-project-learning-memory

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task `112-ai-project-learning-memory`, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Cấu trúc `docs/ai-memory/` & skill `/bai-hoc` | Đủ thư mục `lessons`, `incidents`, `candidates`, `by-source`, `reports`, `archive`, `SKILL.md` và 5 file `references/` | ✅ |
| **TC-FN-02** | `validate_lessons.py` kiểm tra metadata V2, link, placeholder, index sync | Phát hiện đúng YAML lỗi, thiếu evidence, ID trùng, index lệch, vượt 200 dòng và trả exit code ≠ 0 | ✅ |
| **TC-FN-03** | `detect_duplicates.py` chấm điểm trùng lặp deterministic | Tính đúng trọng số 0.30/0.25/0.20/0.15/0.10; phân ngưỡng `>= 0.80`, `0.60–0.79`, `< 0.60` | ✅ |
| **TC-FN-04** | `rebuild_index.py` sinh `README.md` và `by-source/` + chế độ `--check` | Tái tạo deterministic bảng index giữa marker và file dẫn chiếu `by-source/`, không ghi đè ngoài marker | ✅ |
| **TC-FN-05** | `search_lessons.py` tra cứu progressive loading | Lọc đúng theo path/tech/error/category, bỏ qua `archived`, chuyển tiếp `superseded` sang bài thay thế | ✅ |
| **TC-FN-06** | `verify_evidence.py` kiểm tra bằng chứng & thay đổi source | Phát hiện file/test mất hoặc thay đổi trong `revalidate_when` sau `last_verified_commit` để báo `needs-revalidation` | ✅ |
| **TC-FN-07** | `update_usage.py` cập nhật telemetry nguyên tử | Tăng riêng `retrieved_count` và `applied_count`; từ chối tăng `applied_count` nếu thiếu `--evidence` | ✅ |
| **TC-FN-08** | Safe update & rollback khi validator thất bại | Backup trước khi sửa; tự khôi phục file cũ khi nội dung mới vi phạm validator/secret scan | ✅ |
| **TC-FN-09** | Automated guard `test_page_registry_guard.py` cho `UI-001` | Đảm bảo không có file `app/ui/pages/*.py` import chéo page khác và không trùng path đăng ký | ✅ |
| **TC-FN-10** | Tích hợp workflow `AGENTS.md`, `/lam-task`, `/dong-task`, `.agents/rules/` | Đủ hướng dẫn tra cứu trước khi sửa code và checklist 12 mục khi đóng task | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Không áp dụng (task hạ tầng AI Memory & CLI script, không thay đổi UI) | Không ảnh hưởng giao diện hiện hữu | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff (bao gồm cả script mới) | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy (`strict = true`, 207 file) | ✅ |
| **TC-REG-03** | `uv run poe memory-check` | Validator & index freshness đạt 100% | ✅ |
| **TC-REG-04** | Kiểm thử hồi quy unit tests liên quan | Toàn bộ unit test AI Memory, Page Registry, Tasks/Repo xanh | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt | ✅ |
| **TC-SEC-02** | Quét secret trong `validate_lessons.py` | Chặn password, token, API key, private key, connection string có credential trong mọi file `docs/ai-memory/` | ✅ |
| **TC-SEC-03** | Kiểm soát phạm vi ghi (allowed paths) | Script memory chỉ được phép ghi bên trong `docs/ai-memory/`, chặn path traversal | ✅ |
