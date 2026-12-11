# Báo cáo kiểm thử 35 Test Case AI Analyst với Ollama (`qwen2.5:7b`)

- **Model kiểm thử**: `qwen2.5:7b` qua Ollama Local (`http://127.0.0.1:11434`) trên Semantic Model **Doanh Thu (`FACT_BILL` v4)**.
- **Tổng số test case**: **35** (30 test case gốc theo từng nhóm nghiệp vụ khác nhau + 5 test case mở rộng kịch bản biên `TC31`–`TC35`).
- **Kết quả trước khi sửa root cause**: `22/30` PASS (`8` case fail do trùng alias / multi-measure sort / dimension `NUMBER` dư thừa).
- **Kết quả sau khi sửa 4 nhóm nguyên nhân gốc (0 hardcode)**: **`35/35` PASS** (tất cả 13 case lỗi & mở rộng đều PASS ở lượt gọi đầu tiên `att=1` sau sửa).

## 1. Các nguyên nhân gốc (Root Causes) đã phát hiện & cách xử lý hệ thống

1. **Lọc ngày thuần `YYYY-MM-DD` bị rơi bản ghi có giờ phát sinh (`08/10/2026` trả về 0 dòng)**:
   - *Nguyên nhân gốc*: Trong [semantic_sql.py](../../app/engine/semantic_sql.py), toán tử `BETWEEN`, `=` và `<=` trên cột `DATE`/`DATETIME` biên dịch ngày thuần `2026-10-08` thành `BETWEEN 2026-10-08 00:00:00 AND 2026-10-08 00:00:00`, làm rơi toàn bộ hóa đơn có giờ phát sinh sau `00:00:00`.
   - *Cách xử lý*: Mở biên tự động thành khoảng nửa mở `[00:00:00 ngày bắt đầu, 00:00:00 ngày kế tiếp)` khi giá trị lọc là ngày thuần `YYYY-MM-DD`, hoạt động đồng nhất trên cả Oracle và SQLite.
2. **Trùng tên cột đầu ra & dimension `NUMBER` dư thừa (`TC10`, `TC13`, `TC15`, `TC23`, `TC24`, `TC25`, `TC27`)**:
   - *Nguyên nhân gốc*: LLM thường đưa cùng 1 cột vào cả `dimensions` và `measures` (vd `CONT_STATE` + `COUNT(CONT_STATE)`, hoặc `TOTAL_AMOUNT_VND` + `SUM(TOTAL_AMOUNT_VND)`), khiến `semantic_planner.py` sinh trùng `output_alias`.
   - *Cách xử lý*: Trong `_sanitize_intent_dict` ([ai_analyst_planner.py](../../app/engine/ai_analyst_planner.py)), loại bỏ dimension `NUMBER` không `date_part` nếu đã nằm trong `measures` (khi có chiều khác), đồng thời tự động sinh alias duy nhất `{AGG}_{FIELD_CODE}` (vd `COUNT_CONT_STATE`, `MAX_TOTAL_AMOUNT_VND`) và map nhãn tiếng Việt tương ứng `Tên trường (AGG)` trong `_enrich_column_labels`.
3. **Lỗi sắp xếp (`sorts`) sai schema `QuerySort` (`TC04`, `TC17`, `TC32`)**:
   - *Nguyên nhân gốc*: LLM trả `{"field_id": 584}` thiếu `target_type`, hoặc trả `id: 0` (theo chỉ số mảng), hoặc sắp xếp trên trường có nhiều measure ad-hoc (`AVG` + `MAX`) không chỉ định `alias`.
   - *Cách xử lý*: Chuẩn hóa tổng quát khối `sorts` trong `_sanitize_intent_dict` (suy ra `target_type` `'MEASURE'|'FIELD'`, ánh xạ `id <= 0` sang measure/dimension đầu tiên, tự gán `alias` khi có nhiều measure ad-hoc trên cùng cột hoặc bỏ sort dư trên KPI 1 dòng), đồng thời cập nhật hướng dẫn khuôn `sorts` trong system prompt.
4. **Toán tử so sánh đơn nhận mảng 1 hoặc 2 phần tử (`TC34`)**:
   - *Nguyên nhân gốc*: LLM bọc giá trị ngày đơn trong mảng `>= ["2026-01-01"]`.
   - *Cách xử lý*: Tự động mở bọc mảng 1 phần tử cho `=`, `>=`, `<=` (và chuyển mảng 2 phần tử sang `BETWEEN`) trong `_sanitize_intent_dict`.

## 2. Bảng chi tiết 35 Test Case

| ID | Câu hỏi kiểm thử | Trước sửa | Sau sửa | Lượt LLM | Thời gian (s) |
|---|---|---|---|---:|---:|
| TC01 | Tổng doanh thu (Tổng tiền VND) toàn hệ thống là bao nhiêu? | PASS | **PASS** | 1 | 23.51 |
| TC02 | Có tổng cộng bao nhiêu hóa đơn (số hóa đơn duy nhất)? | PASS | **PASS** | 1 | 22.25 |
| TC03 | Tổng số Box và tổng số TEU là bao nhiêu? | PASS | **PASS** | 1 | 29.24 |
| TC04 | Giá trị hóa đơn trung bình và hóa đơn cao nhất (Tổng tiền VND) là bao nhiêu? | FAIL: Có nhiều measure ad-hoc trên trường #584; hãy chỉ định 'alias' khi sắp xếp. | **PASS** | 1 | 59.88 |
| TC05 | Tổng tiền trước thuế (Net Amount) và tổng VAT (Vat Amount)? | PASS | **PASS** | 1 | 32.65 |
| TC06 | Tổng doanh thu theo từng đơn vị (Org Code)? | PASS | **PASS** | 1 | 33.06 |
| TC07 | Thống kê doanh thu và số lượng Box theo loại container (Loại Cont)? | PASS | **PASS** | 1 | 39.92 |
| TC08 | Doanh thu theo kích cỡ cont (Cont Size) và trạng thái FE? | PASS | **PASS** | 1 | 38.97 |
| TC09 | Tổng tiền theo loại tiền hóa đơn (Tiền HĐ) và tiền thanh toán? | PASS | **PASS** | 1 | 39.78 |
| TC10 | Đếm số container theo trạng thái Cont State? | FAIL: Tên cột đầu ra 'CONT_STATE' bị trùng, hãy đặt alias khác nhau. | **PASS** | 1 | 36.12 |
| TC11 | Doanh thu theo từng ngày trong tháng 12 năm 2026? | PASS | **PASS** | 1 | 50.87 |
| TC12 | Tổng doanh thu theo từng tháng trong năm 2026? | PASS | **PASS** | 2 | 105.2 |
| TC13 | Doanh thu theo từng quý năm 2026? | FAIL: Tên cột đầu ra 'TOTAL_AMOUNT_VND' bị trùng, hãy đặt alias khác nhau. | **PASS** | 1 | 50.29 |
| TC14 | Tổng hợp doanh thu qua các năm? | PASS | **PASS** | 1 | 38.3 |
| TC15 | Xu hướng doanh thu theo ngày xác nhận (Confirm Date)? | FAIL: Tên cột đầu ra 'TOTAL_AMOUNT_VND' bị trùng, hãy đặt alias khác nhau. | **PASS** | 1 | 45.26 |
| TC16 | Top 5 đơn vị có tổng doanh thu cao nhất? | PASS | **PASS** | 1 | 36.59 |
| TC17 | Liệt kê 10 hóa đơn có doanh thu cao nhất của đơn vị BDP ngày 10/10/2026 | PASS | **PASS** | 1 | 58.11 |
| TC18 | Top 5 loại container có số TEU thấp nhất? | PASS | **PASS** | 1 | 35.02 |
| TC19 | Top 10 số container có tổng tiền VND cao nhất trong tháng 11/2026? | PASS | **PASS** | 1 | 50.71 |
| TC20 | Doanh số của hóa đơn C26TBD0299410 trong tháng 12 năm 2026 là bao nhiêu? | PASS | **PASS** | 1 | 61.76 |
| TC21 | Doanh thu của hai đơn vị BDP và GML từ ngày 10/08/2026 đến 25/08/2026? | PASS | **PASS** | 1 | 69.2 |
| TC22 | Các hóa đơn có số hóa đơn bắt đầu bằng C26T? | PASS | **PASS** | 1 | 37.85 |
| TC23 | Danh sách các dòng có tổng tiền VND từ 10000000 trở lên? | FAIL: Tên cột đầu ra 'TOTAL_AMOUNT_VND' bị trùng, hãy đặt alias khác nhau. | **PASS** | 1 | 49.15 |
| TC24 | Đếm số hóa đơn chưa có ngày xác nhận (Confirm Date bị trống)? | FAIL: Tên cột đầu ra 'INVOICE_NO' bị trùng, hãy đặt alias khác nhau. | **PASS** | 1 | 40.33 |
| TC25 | Tổng doanh thu hôm nay? | FAIL: Tên cột đầu ra 'VAT_AMOUNT' bị trùng, hãy đặt alias khác nhau. | **PASS** | 1 | 48.15 |
| TC26 | Vẽ biểu đồ cột tổng doanh thu theo đơn vị | PASS | **PASS** | 1 | 38.99 |
| TC27 | Vẽ biểu đồ đường xu hướng doanh thu theo tháng năm 2026 | FAIL: Tên cột đầu ra 'TOTAL_AMOUNT_VND' bị trùng, hãy đặt alias khác nhau. | **PASS** | 1 | 56.95 |
| TC28 | Vẽ biểu đồ tròn tỷ trọng doanh thu theo loại tiền hóa đơn | PASS | **PASS** | 2 | 68.14 |
| TC29 | còn đơn vị GML thì sao? | PASS | **PASS** | 1 | 60.82 |
| TC30 | top 5 don vi co tong tien vnd cao nhat thang 12/2026 | PASS | **PASS** | 1 | 54.83 |
| TC31 | Hiển thị 10 hóa đơn có doanh thu cao nhất của BDP trong ngày 08/10/2026 | PASS | **PASS** | 1 | 55.25 |
| TC32 | Đếm số hóa đơn theo từng đơn vị, sắp xếp từ cao đến thấp | FAIL: Lỗi cấu trúc SemanticQueryIntent (sorts.0.id): Input should be greater than 0 | **PASS** | 1 | 37.53 |
| TC33 | Tổng tiền VND các hóa đơn chưa có ngày xác nhận trong tháng 09/2026? | PASS | **PASS** | 1 | 64.29 |
| TC34 | So sánh doanh thu theo loại tiền hóa đơn từ ngày 01/01/2026 trở đi | FAIL: Toán tử >= cần value là giá trị đơn. | **PASS** | 1 | 58.11 |
| TC35 | Liệt kê 5 số container có tổng VAT cao nhất của đơn vị GML | PASS | **PASS** | 1 | 45.81 |
