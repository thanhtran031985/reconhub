# Báo cáo khởi tạo & bảo trì lần đầu — Project Learning Memory V2

- Ngày chạy: `2026-12-02`
- Task: `112-ai-project-learning-memory`

## 1. Kết quả kiểm định (`validate_lessons.py` & `verify_evidence.py`)
- Active lessons hợp lệ: `1` (`UI-001`)
- Candidates đang theo dõi: `4` (`CAND-UI-002`, `CAND-UI-003`, `CAND-CSS-001`, `CAND-DB-001`)
- Incidents đã ghi nhận: `1` (`INC-20261202-001`, trạng thái `promoted-to-lesson`)
- Lỗi YAML / ID trùng / link hỏng / placeholder / lộ secret: `0`

## 2. Kết quả quét trùng lặp (`detect_duplicates.py`)
- Không có cặp bài học hoặc ứng viên nào vượt ngưỡng `0.60`.

## 3. Đồng bộ chỉ mục (`rebuild_index.py`)
- Đã cập nhật bảng trong `docs/ai-memory/README.md` (dưới giới hạn 200 dòng).
- Đã sinh tự động `docs/ai-memory/by-source/app/ui/pages.md` từ `UI-001`.
