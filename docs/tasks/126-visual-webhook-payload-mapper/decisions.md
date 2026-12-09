# Quyết định — 126-visual-webhook-payload-mapper

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-08 | Tách Visual Payload Mapper thành component độc lập `app/ui/components/webhook_payload_mapper.py` + `app/ui/assets/webhook_payload_mapper.{js,css}` thay vì viết trực tiếp vào `app/ui/pages/integrations.py` | `integrations.py` đã >7.100 dòng; tách module giúp dễ test, dễ bảo trì, tránh phình trang và tuân thủ `UI-001` + `ponytail-review` Lean | Không thay đổi URL hay luồng nghiệp vụ `/integrations` |
| 2026-12-08 | Chỉnh sửa cây trực quan & kéo thả chạy mượt ở client bằng vanilla JS (DOM an toàn 0 `innerHTML`), còn Live Preview và kiểm tra cú pháp chuẩn cuối dùng Python AST engine `transform_outbound_payload` trên server (debounce 250ms) | Tránh round-trip Dash server giật lag khi thao tác JSON lồng sâu (Adaptive Card 20+ node), đồng thời giữ Python AST làm Single Source of Truth 100% khớp runtime thật | Tương thích 100% với `PAYLOAD_TEMPLATE` (`CUSTOM_JSON`) của Task 123 & 125 |

## Câu hỏi còn mở
- Không có.
