# Tiến độ — 1015-inbound-data-api-engine

Trạng thái: ⬜

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Schema CSDL (`RECON_INBOUND_API*`), Dataset Soft-Delete & Pydantic DTO | ⬜ | | |
| 2 | Động cơ Validate Payload động (`app/engine/payload_validator.py`) | ⬜ | | |
| 3 | Mở rộng `dataset_writer.py`: Action-driven DML, Soft/Hard Delete & Ghi Cha–Con nguyên tử | ⬜ | | |
| 4 | Tầng Service (`app/services/inbound_api.py`), FastAPI `/api/v1/ingest/{api_code}` & Worker ASYNC | ⬜ | | |

## Nhật ký
- 2026-12-16: Tạo task 1015 (phần 1/2: Engine + FastAPI cho luồng tích hợp Inbound Data API cấu hình hóa không cần viết code).
