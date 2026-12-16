# AI Data Analyst — Trợ lý Phân tích Dữ liệu Multi-LLM trên Semantic Layer

- Mã: `SCR_AI_ANALYST`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Trợ lý phân tích BI tự phục vụ đa mô hình LLM (Ollama Local và OpenAI-compatible có fallback tự động) chuyển câu hỏi ngôn ngữ tự nhiên thành SemanticQueryIntent qua Semantic SQL Guard, hiển thị biểu đồ, bảng chéo Matrix và xuất Excel/Word.

## 1. Mục tiêu và Phạm vi
Cho phép người dùng nghiệp vụ đặt câu hỏi tiếng Việt trên Semantic Model đã phát hành để nhận số liệu, biểu đồ, bảng chéo và lời giải thích có kiểm chứng bảo mật RLS mà tuyệt đối không cho LLM sinh SQL thô.

## 2. Bố cục UX và Tính năng cốt lõi (`3-Pane Copilot Workspace (Session History & Model Scope | NL2Semantics Stream & Matrix/Chart | Explainability, SQL & Verified Queries)`)
- Quản lý phiên hội thoại phân tích (`RECON_AI_ANALYST_SESSION`) gắn với một Semantic Model đã phát hành, chọn nhà cung cấp Multi-LLM (Ollama Local hoặc OpenAI-compatible kèm `FALLBACK_PROVIDER_ID` và mức Thinking).
- Kiến trúc NL2Semantics 2 bước: LLM chỉ sinh `SemanticQueryIntent` có cấu trúc (hỗ trợ `FilterGroup` lồng `AND`/`OR`, bộ lọc sau gộp `HAVING`, phép tính dẫn xuất `PCT_OF_TOTAL`, so sánh kỳ `PERIOD_OVER_PERIOD`, xếp hạng `ROW_NUMBER` theo nhóm `rank_spec`), sau đó biên dịch qua `resolve_semantic_plan` -> `semantic_sql` -> `check_report_sql`.
- Tăng độ chính xác ngữ nghĩa bằng Value Indexing (`sample_values` cho trường phân loại), bộ câu hỏi mẫu đã kiểm chứng (`RECON_AI_ANALYST_VERIFIED_Q`) bơm làm few-shot và phản hồi minh bạch `warnings[]` hoặc trạng thái `CLARIFY` / `UNSUPPORTED`.
- Hiển thị trực quan đa chế độ (`kpi`, `bar`, `line`, `pie`, `table`, bảng xoay 2 chiều `matrix` có tổng dòng/cột), drawer Giải thích truy vấn (SQL tham số hóa, trường đã dùng, RLS áp dụng) và xuất báo cáo `.xlsx` / `.docx` có kiểm quyền chủ phiên.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- LLM hoàn toàn không sinh chuỗi SQL trực tiếp; 100% truy vấn đi qua tầng biên dịch Semantic Layer có bind param, giới hạn dòng an toàn và cưỡng chế Row-Level Security theo `ctx`.
- Bộ nhớ đệm kết quả truy vấn phiên phân tích bắt buộc phân tách theo khóa `(msg_id, username)` để không rò rỉ dữ liệu RLS giữa các người dùng khác nhau, và mọi giá trị tiền tệ giữ chuẩn `Decimal` khi xoay `matrix` hoặc xuất file.
- Bảng CSDL chính: `RECON_AI_ANALYST_SESSION, RECON_AI_ANALYST_MSG, RECON_AI_ANALYST_MODEL_CFG, RECON_AI_ANALYST_VERIFIED_Q`.
- Services liên quan: `app.services.ai_analyst, app.services.perm, app.services.semantic_query`.

## 4. Phân quyền và Bảo mật
- Kiểm tra quyền sở hữu phiên (`SESSION.USERNAME == ctx.username` hoặc `ADMIN` theo chính sách đọc) trên mọi thao tác xem tin nhắn, ghim Verified Query và tải tệp xuất `.xlsx`/`.docx` (chống IDOR).
- Chỉ `ADMIN` và `TEMPLATE_OWNER` được bật/sửa cấu hình mô hình AI (`RECON_AI_ANALYST_MODEL_CFG`) và quản trị kho Verified Queries; khóa secrets API key qua Fernet, không trả khóa ra UI hay prompt log.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, OPERATOR, VIEWER`.
- Bài học liên kết: `CAND-SQL-001, DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: AI Data Analyst — Trợ lý Phân tích Dữ liệu Multi-LLM trên Semantic Layer

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `3-Pane Copilot Workspace (Session History & Model Scope | NL2Semantics Stream & Matrix/Chart | Explainability, SQL & Verified Queries)`

## 1. Mục tiêu nghiệp vụ
Cho phép người dùng nghiệp vụ đặt câu hỏi tiếng Việt trên Semantic Model đã phát hành để nhận số liệu, biểu đồ, bảng chéo và lời giải thích có kiểm chứng bảo mật RLS mà tuyệt đối không cho LLM sinh SQL thô.

## 2. Yêu cầu chức năng và luồng tương tác
- Quản lý phiên hội thoại phân tích (`RECON_AI_ANALYST_SESSION`) gắn với một Semantic Model đã phát hành, chọn nhà cung cấp Multi-LLM (Ollama Local hoặc OpenAI-compatible kèm `FALLBACK_PROVIDER_ID` và mức Thinking).
- Kiến trúc NL2Semantics 2 bước: LLM chỉ sinh `SemanticQueryIntent` có cấu trúc (hỗ trợ `FilterGroup` lồng `AND`/`OR`, bộ lọc sau gộp `HAVING`, phép tính dẫn xuất `PCT_OF_TOTAL`, so sánh kỳ `PERIOD_OVER_PERIOD`, xếp hạng `ROW_NUMBER` theo nhóm `rank_spec`), sau đó biên dịch qua `resolve_semantic_plan` -> `semantic_sql` -> `check_report_sql`.
- Tăng độ chính xác ngữ nghĩa bằng Value Indexing (`sample_values` cho trường phân loại), bộ câu hỏi mẫu đã kiểm chứng (`RECON_AI_ANALYST_VERIFIED_Q`) bơm làm few-shot và phản hồi minh bạch `warnings[]` hoặc trạng thái `CLARIFY` / `UNSUPPORTED`.
- Hiển thị trực quan đa chế độ (`kpi`, `bar`, `line`, `pie`, `table`, bảng xoay 2 chiều `matrix` có tổng dòng/cột), drawer Giải thích truy vấn (SQL tham số hóa, trường đã dùng, RLS áp dụng) và xuất báo cáo `.xlsx` / `.docx` có kiểm quyền chủ phiên.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- LLM hoàn toàn không sinh chuỗi SQL trực tiếp; 100% truy vấn đi qua tầng biên dịch Semantic Layer có bind param, giới hạn dòng an toàn và cưỡng chế Row-Level Security theo `ctx`.
- Bộ nhớ đệm kết quả truy vấn phiên phân tích bắt buộc phân tách theo khóa `(msg_id, username)` để không rò rỉ dữ liệu RLS giữa các người dùng khác nhau, và mọi giá trị tiền tệ giữ chuẩn `Decimal` khi xoay `matrix` hoặc xuất file.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Kiểm tra quyền sở hữu phiên (`SESSION.USERNAME == ctx.username` hoặc `ADMIN` theo chính sách đọc) trên mọi thao tác xem tin nhắn, ghim Verified Query và tải tệp xuất `.xlsx`/`.docx` (chống IDOR).
- Chỉ `ADMIN` và `TEMPLATE_OWNER` được bật/sửa cấu hình mô hình AI (`RECON_AI_ANALYST_MODEL_CFG`) và quản trị kho Verified Queries; khóa secrets API key qua Fernet, không trả khóa ra UI hay prompt log.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Cho LLM tự viết SQL thô dẫn tới bịa tên cột, sai đường JOIN fan-out hoặc vượt rào RLS**: Text-to-SQL trực tiếp dễ sinh phép JOIN nhân bản dòng làm sai tổng tiền kế toán hoặc bỏ sót điều kiện phân quyền đơn vị. (Phòng tránh: Khóa cứng kiến trúc NL2Semantics: LLM chỉ trả `SemanticQueryIntent` trên danh mục trường/measure đã duyệt, mọi SQL đều do `semantic_sql` sinh kèm RLS và `check_report_sql`.)
2. **[HIGH] Âm thầm bỏ điều kiện lọc hoặc phép tính nâng cao mà LLM sinh sai tên trường**: Nếu hệ thống lặng lẽ lờ đi bộ lọc lỗi và vẫn trả bảng số liệu, lãnh đạo sẽ hiểu nhầm kết quả đã được lọc đúng yêu cầu. (Phòng tránh: Trả mảng `warnings[]` hiển thị rõ trên thẻ kết quả hoặc chuyển sang trạng thái `CLARIFY` / `UNSUPPORTED` yêu cầu người dùng xác nhận lại điều kiện.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Cache kết quả dữ liệu chỉ theo msg_id mà không kèm ngữ cảnh người dùng RLS**: Hai người dùng có phạm vi đơn vị RLS khác nhau có thể đọc nhầm tập dòng đã cache của nhau. (Phòng tránh: Định danh khóa cache theo `(msg_id, username)` kết hợp kiểm tra quyền sở hữu phiên trước khi đọc cache và xuất tệp.)
2. **[MEDIUM] Gọi LLM suy luận lâu trên giao diện mà không có cơ chế fallback provider và chỉ báo tiến trình**: Khi endpoint LLM chính quá tải hoặc ngắt kết nối, giao diện bị treo không rõ trạng thái (`UI-013`). (Phòng tránh: Đặt timeout rõ ràng trên `ocr_llm`, tự động chuyển sang `FALLBACK_PROVIDER_ID` khi cấu hình cho phép và hiển thị trạng thái đang phân tích trên luồng hội thoại.)
