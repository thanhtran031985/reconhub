# Quyết định kỹ thuật — 1000-ai-playbook-deep-blueprint-and-scroll-guard

- **2026-12-11 — Giữ nguyên schema 3 bảng `RECON_KB_*` (0 migration mới)**:
  - *Quyết định*: Lưu 5 khối `deep_anatomy` vào `RECON_KB_ITEM.META_JSON["deep_anatomy"]` và đồng bộ 16 Tài liệu Sống (`docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/00..11`) thành các bản ghi `PRD_SPEC_ADR` / `DESIGN_SYSTEM` thuộc dự án `RECONHUB` (`PROJECT_LOCAL`).
  - *Lý do*: Không phát sinh bảng/cột thừa, tương thích hoàn toàn SQLite & Oracle hiện hữu, đồng thời ngăn rò rỉ tài liệu đặc thù ReconHub khi xuất gói Chế độ 1 (`NEW_PROJECT`), nhưng xuất trọn vẹn 100% ở Chế độ 2 (`SYSTEM_BLUEPRINT`).
- **2026-12-11 — Tách biệt dữ liệu bảng Master và Detail để bảo toàn hiệu năng (`UI-012`)**:
  - *Quyết định*: `kb-items-store` chỉ giữ tóm tắt nhẹ của từng dòng cho Tabulator; `deep_anatomy` và nội dung tài liệu đầy đủ chỉ nạp cho mục đang chọn.
  - *Lý do*: Đảm bảo tốc độ chuyển bộ lọc và phản hồi main thread `requestAnimationFrame << 1500 ms` ngay cả khi kho tri thức mở rộng lên hàng trăm mục.
