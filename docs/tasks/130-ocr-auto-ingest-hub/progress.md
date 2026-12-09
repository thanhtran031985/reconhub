# Tiến độ — 130-ocr-auto-ingest-hub

Trạng thái: ✅ Hoàn thành (2026-12-09) — Toàn bộ 5 bước xanh, `ponytail-review` đạt `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`.

## Bảng theo dõi bước
| Bước | Nội dung | Trạng thái | Ghi chú |
|---|---|---|---|
| 1 | Schema DB (`RECON_OCR_INGEST_CHANNEL` + mở rộng Batch/Doc), Alembic Migration `0035`, `RECON_OCR_WATCH_ROOT` & Data Model Explorer | ✅ | 82 bảng · 1135 cột · 103 quan hệ · 140 history events · 0 drift (`schema-introspect --check` xanh) |
| 2 | Engine Watch Folder đa nền tảng (`app/engine/ocr_watch_folder.py`) & Đăng ký sự kiện `OCR_DOC_APPROVED` / `OCR_DOC_READY` | ✅ | `pathlib.Path` 100% Windows/Linux, chặn traversal/symlink, di chuyển `processed/`/`failed/`, tương thích Visual JSON Payload Mapper |
| 3 | Service Ingest (`app/services/ocr_ingest.py`), Worker Polling, Hook Duyệt → Outbound Webhook & Web API Flask Blueprint (`app/routes/ocr_ingest_routes.py`) | ✅ | CRUD + RBAC ADMIN + Audit + API Key hằng thời gian + anti-IDOR + Transactional Outbox `OCR_DOC_APPROVED` |
| 4 | Giao diện Tab 4 Quản lý Kênh nạp & Nâng cấp Tab 1 (`/ocr-documents`) | ✅ | Tab 4 Master–Detail CRUD, Modal khóa API 1 lần, `Quét thư mục ngay` gắn `ocr-processing-bar`, Tab 1 Switch chạy nền & lọc Kênh nguồn |
| 5 | Full-Action Playwright E2E, Data Model E2E & Chốt chất lượng (`ponytail-review`) | ✅ | 321 unit tests xanh, `test_ocr_documents_e2e.py` & `test_data_model_e2e.py` xanh, 5/5 static gates xanh, `Verdict: Ship.` |
