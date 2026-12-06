# Quyết định — 120-dataset-core-upload

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-05 | Dùng bảng vật lý định kiểu `RECON_DS_<CODE>` trên `RECON_APP` (Phương án A) và loại trừ tiền tố `RECON_DS_*` khỏi kiểm tra drift tĩnh | Tối ưu hiệu năng `SUM/GROUP BY/JOIN` trên Report Studio và giữ CI `schema-introspect --check` xanh | `docs/specs/09_data_ingestion_integration.md` |

## Câu hỏi còn mở
- Không có.
