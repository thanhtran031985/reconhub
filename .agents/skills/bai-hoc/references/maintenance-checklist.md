# Checklist bảo trì kho bài học (`/bai-hoc bao-tri`)

Thực hiện tuần tự và xuất kết quả ra `docs/ai-memory/reports/YYYY-MM-DD-maintenance.md`:

1. **YAML & Schema V2 (`validate_lessons.py`)**: Mọi file trong `lessons/`, `candidates/`, `incidents/` có frontmatter hợp lệ và đủ trường bắt buộc.
2. **Tính duy nhất của ID**: Không có hai file mang cùng ID; tên file chứa đúng ID.
3. **Liên kết & Tham chiếu (`verify_evidence.py`)**: Mọi đường dẫn trong `evidence`, `automation.regression_guard`, `related_lessons`, `superseded_by` đều tồn tại.
4. **Phát hiện trùng lặp (`detect_duplicates.py`)**: Quét toàn bộ cặp lesson/candidate tìm `duplicate_score >= 0.60` để đề xuất gộp.
5. **Bằng chứng Active Lesson**: Không có bài `active` nào thiếu `evidence`, `regression_guard` (hoặc lý do) hay chứa placeholder (`TODO`, `TBD`, `YYYY-MM-DD`).
6. **Độ mới & Revalidation**: Kiểm tra bài quá hạn `expires_after_days` (180 ngày), candidate quá 90 ngày, và thay đổi git trên `validity.revalidate_when` sau `last_verified_commit`.
7. **Độ đặc hiệu của Scope**: Cảnh báo các bài đặt `scope.paths` quá rộng (như `**` hoặc `*`) nếu không phải bài học cross-cutting thực sự.
8. **Tính nhất quán Superseded/Archived**: Bài `superseded` phải trỏ tới bài `active` hợp lệ và không còn nằm ở bảng Active trong `README.md`.
9. **Sức khỏe Automated Guard**: Test hoặc script nêu trong `automation.regression_guard` vẫn tồn tại và chạy xanh.
10. **Quét Secret & An toàn**: Không có password, API key, token, private key hoặc connection string chứa thông tin xác thực trong bất kỳ file memory/report nào.
11. **Đồng bộ Index (`rebuild_index.py`)**: Chạy tái tạo `README.md` (≤ 200 dòng) và `docs/ai-memory/by-source/`.
12. **Báo cáo không phá hủy**: Liệt kê rõ danh mục hợp lệ, cần cập nhật, cần merge, đề xuất `superseded`/`archived` và link hỏng; không tự xóa bài học khi chưa có chỉ dẫn của người dùng.
