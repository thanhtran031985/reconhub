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
   - **Chuẩn ngành / Big Tech & hãng chuyên dụng**: khảo sát tối thiểu 2–3 giải pháp tương đương từ các hãng Big Tech hoặc sản phẩm chuyên dụng dẫn đầu, **bắt buộc so sánh rõ ưu điểm và nhược điểm** của từng giải pháp (tách tầng kiến trúc, UX layout, data contract, chi phí vận hành, khả năng mở rộng), rồi rút gọn thành thiết kế vừa vặn với stack dự án.
   - **Thiết kế tái sử dụng & chống hardcode**: xác định rõ phần nào có thể tổng quát hóa (helper, adapter, registry/cấu hình DB, UI component dùng chung) để các module khác tái sử dụng; tránh hardcode trừ khi chứng minh không có cách nào tối ưu hơn.
5. Bước đã ✅ không làm lại.

## Lập kế hoạch (khi chưa có plan.md)
Implementation Plan:
- Đọc `.agents/skills/ponytail-review/SKILL.md` trước khi chốt thiết kế để đưa kiểm soát **Lean / chống trùng lặp**, **Scale** và **Security** ngay vào kế hoạch.
- Nếu task tạo/sửa trang UI nhiều bảng/node, `layout()`, callback tần suất cao, asset JS canvas/explorer/grid hoặc service gọi nhiều truy vấn tuần tự: **bắt buộc tạo subagent riêng** (`invoke_subagent`, `TypeName: "self"`, `Role: "Performance Benchmark Optimizer"`) đọc `.agents/skills/toi-uu-hieu-nang/SKILL.md` để đo baseline (`audit-only`) bằng `bench_page.py` và đề xuất chỉ tiêu benchmark (`layout()` warm, số kết nối `NullPool`, `dash_nodes`, lazy-load tab/modal, `rAF`, POST/`204` thừa). Agent chính không tự chạy benchmark hay tối ưu trong ngữ cảnh code tính năng.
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
  - So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng):
    | Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
    |---|---|---|---|
    | <Giải pháp A> | ... | ... | ... |
    | <Giải pháp B> | ... | ... | ... |
  - Phương án chốt & lý do chọn: <vì sao tối ưu nhất với stack ReconHub>
  - Thiết kế tái sử dụng & chống hardcode:
    - Thành phần thiết kế tổng quát cho module khác dùng lại: <engine / service / component / registry cấu hình>
    - Điểm buộc phải hardcode (nếu có) & lý do không có cách tối ưu hơn: <không có / nêu rõ lý do>
  Ponytail design checks (Lean / Scale / Security):
  - Reuse / merge helpers & components sẵn có: <đường dẫn cụ thể, không viết trùng>
  - Scale & tải thực tế: <0 N+1 query, gộp 1 connection bundle tránh NullPool lặp, 0 reflection lặp trên Oracle VPN, giao dịch nguyên tử>
  - Benchmark & UX hiệu năng (nếu chạm UI/query nặng): <baseline/mục tiêu layout ms, dash_nodes UI-012, lazy-load tab/modal, tách Input tĩnh–động CAND-UI-005, rAF < 30 ms>
  - Security & RBAC: <kiểm quyền server-side chống sửa State client, che secret/audit, chống XSS>
  ```
- Mỗi bước ghi file tạo/sửa, test viết trước (kèm regression test từ bài học liên quan), lệnh kiểm tra, rủi ro; chỗ tự suy ra; câu hỏi; package cần cài thêm (phải hỏi). DỪNG chờ duyệt.

## Bắt đầu (sau khi duyệt)
- Chép nguyên văn kế hoạch vào `plan.md`; `git checkout -b feat/NN-slug`; đổi trạng thái 🔄 trong README và progress.

## Mỗi bước
1. Viết test hành vi trước, chạy thấy đỏ.
2. Code cho xanh, chỉ trong phạm vi bước.
3. Chạy đúng lệnh ở "Kiểm tra". Test Oracle bị skip vì thiếu biến môi trường: ghi rõ trong báo cáo và nhờ người dùng chạy `uv run poe test-oracle` khi có VPN.
4. Tự rà soát diff của bước theo `.agents/skills/ponytail-review/SKILL.md` (theo thứ tự: đúng logic, an toàn, chịu tải, đủ test cho nhánh rủi ro, tốc độ, gọn nhẹ/không copy-paste helper) và sửa dứt điểm trước khi báo cáo. Nếu bước chạm `layout()`, callback tần suất cao, asset JS render lớn hoặc chuỗi query danh sách/bundle, **giao một subagent riêng** (`Performance Benchmark Optimizer`) chạy `.agents/skills/toi-uu-hieu-nang/SKILL.md` để đo benchmark Trước → Sau (và tối ưu nếu được duyệt) thay vì agent code tự chạy.
5. Cập nhật `progress.md` (dòng của bước + nhật ký: đã làm, lệnh + kết quả, suy ra gì, việc người dùng làm tay).
6. Chạy `uv run poe tasks-dashboard`.
7. Báo cáo ngắn + đề xuất commit `NN-slug: step N — <mô tả>`; bước có giao diện đính ảnh chụp.
8. **DỪNG** chờ "continue". Chỉ commit khi được đồng ý.

## Khi có vấn đề
- Khác task.md/spec/thiết kế: ghi `decisions.md` (ngày, quyết định, lý do, ảnh hưởng spec).
- Mơ hồ hoặc mâu thuẫn: DỪNG và hỏi.

## Kết thúc task
Chạy skill `dong-task`.
