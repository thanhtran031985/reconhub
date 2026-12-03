# Chính sách vòng đời, Promotion Gate & Chống trùng (V2)

## 1. Quy ước Domain ID
- `UI-NNN`: Giao diện, component, Dash / Dash Mantine Components.
- `CSS-NNN`: Layout, style, overflow, responsive.
- `DB-NNN`: Database, schema, SQLite/Oracle dialect, Alembic migration.
- `API-NNN`: Flask routes, FastAPI SSO, callback, HTTP integration.
- `SQL-NNN`: SQL sinh động, SQL guard, Oracle query.
- `E2E-NNN`: Kiểm thử Playwright end-to-end.
- `SEC-NNN`: Bảo mật, xác thực, phân quyền, mã hóa, secret.
- `PERF-NNN`: Hiệu năng, Polars, batching, cache.
- `ARCH-NNN`: Kiến trúc, ranh giới tầng (`ui` / `services` / `engine` / `repo`).

ID không tái sử dụng; đổi tên file không đổi ID.

## 2. Trạng thái (Lifecycle Status)
- `draft`: Đang soạn thảo, chưa đủ cấu trúc.
- `candidate`: Có tiềm năng tái sử dụng nhưng chưa vượt promotion gate (không áp dụng bắt buộc).
- `active`: Đã xác minh đầy đủ và được người duyệt, áp dụng trong `/lam-task`.
- `needs-revalidation`: File/symbol tham chiếu hoặc vùng `revalidate_when` đã thay đổi đáng kể sau `last_verified_commit`.
- `stale`: Quá hạn `expires_after_days` (mặc định 180 ngày) chưa kiểm chứng lại.
- `superseded`: Đã được thay thế bởi bài học mới (`lifecycle.superseded_by` bắt buộc khác rỗng).
- `quarantined`: Lỗi kiểm định, nguồn gốc mờ ám, nghi ngờ chứa secret hoặc prompt injection.
- `archived`: Lưu trữ lịch sử, mặc định bỏ qua khi tra cứu.

## 3. Promotion Gate (`candidate` → `active`)
```yaml
promotion_policy:
  minimum_evidence_count: 1
  minimum_successful_verifications: 1
  reusable_scope_required: true
  require_permanent_fix: true
  require_regression_guard_or_reason: true
  require_human_approval_for_first_activation: true
```
Đồng thời phải đạt đủ 11 điều kiện tại mục 10 của đặc tả V2 (có symptom, tái hiện được, root cause xác minh, permanent fix đã kiểm tra, tái sử dụng được, không trùng, có prevention checklist, có regression guard/lý do, không secret, nêu rõ applicability).

## 4. Công thức Duplicate Scoring
```text
duplicate_score =
    0.30 * error_signature_similarity
  + 0.25 * root_cause_similarity
  + 0.20 * scope_overlap
  + 0.15 * technology_overlap
  + 0.10 * prevention_similarity
```
- `>= 0.80`: Ưu tiên cập nhật bài học hiện có (`update_existing`).
- `0.60–0.79`: Xuất bảng đối chiếu và chờ người duyệt (`review_required`).
- `< 0.60`: Cho phép đề xuất mới nếu đạt promotion gate (`allow_new`).

## 5. Rà soát định kỳ
- Lesson `active` quá 180 ngày chưa xác minh → cảnh báo review (không tự động archive).
- Candidate quá 90 ngày không tiến triển → đưa vào báo cáo bảo trì để quyết định bổ sung bằng chứng hoặc đóng.
