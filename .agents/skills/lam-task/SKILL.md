---
name: lam-task
description: Làm một task trong docs/tasks theo quy trình từng bước (plan, test trước, kiểm tra, cập nhật progress, dừng chờ duyệt). Dùng khi người dùng nói "làm task NN", "tiếp tục task", "continue" hoặc gọi /lam-task.
---

# Làm một task

Đầu vào: `NN-slug` (nếu chỉ nói "tiếp tục", lấy task đang 🔄 trong `docs/tasks/README.md`).

## Đọc, Tra cứu bài học & Đối chiếu chuẩn ngành
1. `docs/tasks/README.md` → `docs/tasks/NN-slug/task.md` → `progress.md` → `decisions.md`.
2. Chỉ các spec và thiết kế mà task.md liệt kê. Task có giao diện: đọc trang DMC của component sẽ dùng.
3. Đọc `docs/ai-memory/README.md`, liệt kê file/module dự kiến sửa, công nghệ và vùng rủi ro; chạy tra cứu `/bai-hoc tra-cuu` (`uv run python .agents/skills/bai-hoc/scripts/search_lessons.py --path ... --tech ...`), chỉ mở các lesson `active` liên quan. Nếu lesson xung đột với code hoặc yêu cầu hiện tại, DỪNG và nêu rõ xung đột, không âm thầm bỏ qua.
4. **Tra cứu 2 chiều trước khi đề xuất giải pháp**:
   - **Nội bộ codebase**: tìm các chức năng, màn hình, helper, service tương tự đã có trong repo để kế thừa UX pattern và dùng lại hạ tầng chung.
   - **Chuẩn ngành / Big Tech**: khảo sát cách các hãng Big Tech hoặc sản phẩm dẫn đầu giải quyết vấn đề tương đương (tách tầng kiến trúc, UX layout, data contract, DX nhúng vào code), rồi rút gọn thành thiết kế vừa vặn với stack dự án.
5. Bước đã ✅ không làm lại.

## Lập kế hoạch (khi chưa có plan.md)
Implementation Plan:
- Đọc `.agents/skills/ponytail-review/SKILL.md` trước khi chốt thiết kế để đưa kiểm soát **Lean / chống trùng lặp**, **Scale** và **Security** ngay vào kế hoạch.
- Ghi rõ khối tra cứu bài học, đối chiếu Benchmark (Nội bộ + Big Tech) & kiểm soát `ponytail-review` đầu kế hoạch (nếu không có bài học phù hợp, ghi rõ `Không tìm thấy lesson đã xác minh phù hợp với scope hiện tại.`):
  ```text
  Applicable lessons:
  - <ID>: <tóm tắt>
  Pre-implementation checks:
  - ...
  Planned regression guards:
  - ...
  Benchmark & Reference (Internal + Big Tech):
  - Chức năng tương tự trong codebase: <màn hình / service / component tham chiếu & cách đồng bộ>
  - Chuẩn ngành / Big Tech tham chiếu: <cách các hãng lớn giải quyết & phần tinh gọn áp dụng cho ReconHub>
  Ponytail design checks (Lean / Scale / Security):
  - Reuse / merge helpers & components sẵn có: <đường dẫn cụ thể, không viết trùng>
  - Scale & tải thực tế: <0 N+1 query, 0 reflection lặp trên Oracle VPN, giao dịch nguyên tử>
  - Security & RBAC: <kiểm quyền server-side chống sửa State client, che secret/audit, chống XSS>
  ```
- Mỗi bước ghi file tạo/sửa, test viết trước (kèm regression test từ bài học liên quan), lệnh kiểm tra, rủi ro; chỗ tự suy ra; câu hỏi; package cần cài thêm (phải hỏi). DỪNG chờ duyệt.

## Bắt đầu (sau khi duyệt)
- Chép nguyên văn kế hoạch vào `plan.md`; `git checkout -b feat/NN-slug`; đổi trạng thái 🔄 trong README và progress.

## Mỗi bước
1. Viết test hành vi trước, chạy thấy đỏ.
2. Code cho xanh, chỉ trong phạm vi bước.
3. Chạy đúng lệnh ở "Kiểm tra". Test Oracle bị skip vì thiếu biến môi trường: ghi rõ trong báo cáo và nhờ người dùng chạy `uv run poe test-oracle` khi có VPN.
4. Tự rà soát diff của bước theo `.agents/skills/ponytail-review/SKILL.md` (theo thứ tự: đúng logic, an toàn, chịu tải, đủ test cho nhánh rủi ro, tốc độ, gọn nhẹ/không copy-paste helper) và sửa dứt điểm trước khi báo cáo.
5. Cập nhật `progress.md` (dòng của bước + nhật ký: đã làm, lệnh + kết quả, suy ra gì, việc người dùng làm tay).
6. Chạy `uv run poe tasks-dashboard`.
7. Báo cáo ngắn + đề xuất commit `NN-slug: step N — <mô tả>`; bước có giao diện đính ảnh chụp.
8. **DỪNG** chờ "continue". Chỉ commit khi được đồng ý.

## Khi có vấn đề
- Khác task.md/spec/thiết kế: ghi `decisions.md` (ngày, quyết định, lý do, ảnh hưởng spec).
- Mơ hồ hoặc mâu thuẫn: DỪNG và hỏi.

## Kết thúc task
Chạy skill `dong-task`.
