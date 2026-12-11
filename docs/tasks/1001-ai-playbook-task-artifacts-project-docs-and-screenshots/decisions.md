# Quyết định kỹ thuật — 1001-ai-playbook-task-artifacts-project-docs-and-screenshots

1. **Bảo toàn `ck_kb_item_cat` trên `RECON_KB_ITEM` (0 DB Migration)**:
   - `app/db/metadata.py` khóa `CATEGORY` trong tập 9 giá trị cố định (`ARCHITECTURE`, `PRD_SPEC_ADR`, `DESIGN_SYSTEM`, `PROMPT_TEMPLATE`, `AGENT_RULE`, `AGENT_SKILL`, `LESSON_LEARNED`, `QUALITY_GATE`, `SCREEN_BLUEPRINT`).
   - Do đó các hồ sơ Task (`task.md`, `plan.md`, `decisions.md`, `checklist.md`) được lưu chuẩn hóa với `CATEGORY = "PRD_SPEC_ADR"` và `ARCHETYPE_CODE = "TASK_ARTIFACT"` (kèm `meta["artifact_kind"] = "TASK_ARTIFACT"`), giữ nguyên 0 schema drift trên SQLite & Oracle mà vẫn lọc, tìm kiếm, version và export độc lập.
2. **Tách ảnh Screenshot khỏi DB**:
   - Ảnh PNG lưu tại `docs/ai-playbook/screenshots/<SCREEN_CODE>/*.png` kèm `manifest.json`; `RECON_KB_ITEM.META_JSON["screenshots"]` chỉ lưu metadata nhẹ, không lưu base64 vào DB hay `kb-bundle.json`.
