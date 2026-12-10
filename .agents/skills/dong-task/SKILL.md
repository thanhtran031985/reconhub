---
name: dong-task
description: Rà soát và đóng một task: kiểm từng mục "Chấp nhận khi", chạy toàn bộ kiểm tra, đổi trạng thái ✅. Dùng khi người dùng nói "đóng task", "kiểm tra hoàn thành" hoặc gọi /dong-task.
---

# Đóng task

1. Đọc mục "Chấp nhận khi" trong `docs/tasks/NN-slug/task.md`.
2. Chạy `uv run poe typecheck`, `uv run poe lint`, `uv run poe test`, `uv run poe security-check`, `uv run poe memory-check`; task có giao diện chạy `uv run poe e2e` và đối chiếu bảng kiểm kê trong `checklist.md` để xác nhận Playwright đã bấm thử nghiệm **100% component có action trên màn hình** kèm đo main-thread responsiveness (`requestAnimationFrame` + không kẹt `.dash-spinner`); task có phần Oracle nhắc người dùng chạy `uv run poe test-oracle` qua VPN và dán kết quả.
3. Chạy rà soát chất lượng bắt buộc theo `.agents/skills/ponytail-review/SKILL.md` trên toàn bộ diff của task (đọc cả caller/callee liên quan, kiểm tra đúng logic, an toàn/RBAC/XSS/secret, chịu tải/0 N+1, đủ test, tốc độ và gọn nhẹ/không lặp mã):
   - Nếu còn bất kỳ mục **Must fix** hoặc **Should fix** nào: sửa dứt điểm và chạy lại mục 2 cho tới khi đạt `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`.
4. Rà soát **Project Learning Memory** theo 12 mục bắt buộc (chi tiết: `.agents/skills/bai-hoc/SKILL.md`):
   1. Task có phát sinh defect hoặc giả định sai không?
   2. Symptom và error signature đã được ghi nhận chưa?
   3. Root cause đã được xác minh bằng bằng chứng chưa?
   4. Fix là workaround hay permanent fix?
   5. Fix đã được kiểm thử bằng cách nào?
   6. Có lesson hiện hữu cần cập nhật không (`detect_duplicates.py`)?
   7. Có cần tạo incident trong `docs/ai-memory/incidents/` không?
   8. Có đủ điều kiện tạo candidate / đề xuất lesson mới không (lần kích hoạt `active` đầu tiên cần người duyệt)?
   9. Đã có regression guard chưa?
   10. Có thể nâng checklist thủ công thành automated check không?
   11. Đã loại bỏ hoàn toàn secret và dữ liệu nhạy cảm chưa?
   12. Đã cập nhật index (`uv run poe memory-reindex`) và chạy `uv run poe memory-check` xanh chưa?
   Chốt đúng một trong các kết luận chuẩn trong báo cáo đóng task:
   - `No new reusable lesson.`
   - `Incident recorded: <incident-id>.`
   - `Existing lesson updated: <lesson-id>.`
   - `New lesson created: <lesson-id>.`
   - `Lesson kept as draft pending verification: <lesson-id>.`
   - **AI Engineering Playbook (`/ai-playbook`)**: nếu task tạo mới hoặc sửa đáng kể trang UI trong `app/ui/pages/`, cập nhật `SCREEN_BLUEPRINT` cùng cảnh báo lỗi nghiệp vụ/kỹ thuật tương ứng (hoặc chạy **Đồng bộ Repo** trên `/ai-playbook`) để tránh phát sinh Screen Drift.
5. Báo bảng: Mục | Đạt/Chưa đạt | Bằng chứng (gồm dòng kết luận `ponytail-review` ở mục 3 và kết luận bài học ở mục 4).
6. Tất cả đạt và người dùng đồng ý: đổi ✅ trong README và progress, chạy `uv run poe tasks-dashboard`, đề xuất commit `NN-slug: done`, nhắc merge nhánh.
7. Chưa đạt: liệt kê việc còn thiếu, không đổi trạng thái.
