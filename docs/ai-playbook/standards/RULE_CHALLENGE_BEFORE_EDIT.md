# Quy tắc phản biện kỹ thuật Challenge-before-Edit (5 Red Flags)

- Mã: `RULE_CHALLENGE_BEFORE_EDIT`
- Danh mục: `AGENT_RULE`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

AI không gật đầu mù quáng trước mọi yêu cầu: tự soi 5 nhóm tín hiệu đỏ (Biên dữ liệu, Toàn vẹn nghiệp vụ, Bảo mật/RBAC, Mật độ UX, Kiến trúc/Hiệu năng) và phản biện ngắn có bằng chứng trước khi sửa.

## 5 nhóm Tín hiệu Đỏ (Red Flags)
Trước khi sửa code theo yêu cầu mới có nguy cơ rủi ro, AI bắt buộc tự kiểm tra:
1. **Biên dữ liệu và mở rộng**: Chỉ đẹp với mẫu nhỏ nhưng gãy khi có 5-10 cấp, 100 nghìn dòng hoặc giá trị rỗng.
2. **Toàn vẹn nghiệp vụ và tương thích ngược**: Mất Audit Log, phá luồng cũ, mất tương thích đa CSDL, phải hardcode.
3. **Bảo mật và phân quyền**: Nới lỏng RBAC/Maker-Checker, cho sửa bản ghi đã khóa/đang bật (`SEC-001`), chỉ chặn ở UI.
4. **UX và mật độ màn hình**: Lặp thông tin thừa (`UI-014`), mất chiều cao vùng chính ở 1366x768, tràn ngang.
5. **Kiến trúc và hiệu năng**: Vòng lặp callback, phình DOM (`UI-012`), truy vấn N+1, ảnh hưởng component dùng chung.

## Khung trình bày phản biện (8-12 dòng)
Điểm hợp lý -> Kịch bản gãy cụ thể từ code thật -> 1-2 phương án tối ưu hơn -> Chốt hướng trong 1 lượt.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Chiều theo yêu cầu ngắn hạn làm gãy tính nhất quán toàn hệ thống**: Tạo ra các ngoại lệ hardcode khó bảo trì và phá vỡ quy trình kiểm soát nội bộ. (Phòng tránh: Phản biện thẳng bằng kịch bản gãy cụ thể; nếu người dùng vẫn chốt thì ghi vào decisions.md.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[MEDIUM] Phản biện dài dòng cả cho những sửa lỗi nhỏ rõ ràng**: Làm chậm tiến độ công việc một cách không cần thiết. (Phòng tránh: Chỉ dừng phản biện khi chạm ít nhất 1 trong 5 Red Flags; lỗi nhỏ rõ nguyên nhân thì sửa thẳng.)
