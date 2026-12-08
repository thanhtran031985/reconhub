"""Typed Mail Event Contracts for Mail Template Studio V2.

Nguồn sự thật duy nhất (Single Source of Truth) định nghĩa hợp đồng dữ liệu
cho các sự kiện gửi email nghiệp vụ bằng Pydantic v2:
- Danh mục biến chuẩn (MailTokenSpec)
- Cấu hình sự kiện, tiêu đề mặc định, kịch bản giả lập (MailEventContract)
- Bộ chuẩn hóa & trải phẳng runtime context (build_mail_context)
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class MailTokenSpec(BaseModel):
    """Đặc tả một biến dữ liệu (token) hợp lệ của sự kiện email."""

    key: str
    label: str
    data_type: str = "string"  # "string" | "integer" | "number" | "array" | "link_token"
    category: str = "source"  # "actor" | "source" | "summary" | "collection" | "links" | "system"
    description: str = ""
    example_value: Any = None


class MailEventContract(BaseModel):
    """Hợp đồng kiểu mạnh của một sự kiện gửi email nghiệp vụ."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    code: str
    menu_code: str
    label: str
    description: str
    default_subject: str
    default_preheader: str = ""
    tokens: list[MailTokenSpec] = Field(default_factory=list)
    scenarios: dict[str, dict[str, Any]] = Field(default_factory=dict)
    supports_table: bool = True
    payload_model: type[BaseModel] | None = Field(default=None, exclude=True)

    @property
    def allowed_keys(self) -> set[str]:
        """Tập hợp toàn bộ key hợp lệ (cả dạng đầy đủ prefix.field và tên ngắn field)."""
        keys: set[str] = set()
        for tok in self.tokens:
            keys.add(tok.key)
            if "." in tok.key:
                keys.add(tok.key.split(".", 1)[1])
        return keys


# 1. Hoàn tất chạy bộ đối soát
CONTRACT_BATCH_RUN_COMPLETED = MailEventContract(
    code="BATCH_RUN_COMPLETED",
    menu_code="batch_run",
    label="Hoàn tất chạy bộ đối soát",
    description="Sự kiện phát sinh sau khi worker hoàn tất thực hiện một phiên chạy bộ đối soát (Batch Run)",
    default_subject="[ReconHub] Kết quả chạy bộ đối soát {{batch.name}} ({{batch.period}})",
    default_preheader="Tổng số: {{summary.total}} | Thành công: {{summary.success}} | Lỗi: {{summary.failed}}",
    supports_table=True,
    tokens=[
        MailTokenSpec(
            key="actor.name",
            label="Người thực hiện",
            data_type="string",
            category="actor",
            description="Họ tên người bấm chạy hoặc Schedule",
            example_value="Nguyễn Văn A",
        ),
        MailTokenSpec(
            key="batch.name",
            label="Tên bộ đối soát",
            data_type="string",
            category="source",
            description="Tên cấu hình bộ đối soát",
            example_value="Đối soát Doanh thu Cuối ngày",
        ),
        MailTokenSpec(
            key="batch.period",
            label="Kỳ đối soát",
            data_type="string",
            category="source",
            description="Kỳ đối soát định dạng MM/YYYY hoặc YYYY-MM-DD",
            example_value="10/2026",
        ),
        MailTokenSpec(
            key="batch.run_code",
            label="Mã phiên chạy",
            data_type="string",
            category="source",
            description="Mã định danh duy nhất của Batch Run",
            example_value="BR-202610-0042",
        ),
        MailTokenSpec(
            key="summary.total",
            label="Tổng số template",
            data_type="integer",
            category="summary",
            description="Tổng số template trong bộ",
            example_value=20,
        ),
        MailTokenSpec(
            key="summary.success",
            label="Số template thành công",
            data_type="integer",
            category="summary",
            description="Số template khớp hoặc không lệch",
            example_value=18,
        ),
        MailTokenSpec(
            key="summary.failed",
            label="Số template có lỗi",
            data_type="integer",
            category="summary",
            description="Số template có lỗi hoặc lệch giá trị",
            example_value=2,
        ),
        MailTokenSpec(
            key="batch.items",
            label="Danh sách template",
            data_type="array",
            category="collection",
            description="Danh sách chi tiết các template và trạng thái",
        ),
        MailTokenSpec(
            key="links.result",
            label="Liên kết kết quả",
            data_type="link_token",
            category="links",
            description="Đích đến an toàn mở trang chi tiết Batch Run",
            example_value="/batch-runs/BR-202610-0042",
        ),
        MailTokenSpec(
            key="created_at",
            label="Thời gian hoàn thành",
            data_type="string",
            category="system",
            description="Thời điểm kết thúc phiên chạy",
            example_value="18/11/2026 14:30",
        ),
    ],
    scenarios={
        "success": {
            "actor.name": "Nguyễn Văn A",
            "batch.name": "Đối soát Doanh thu Cuối ngày",
            "batch.period": "10/2026",
            "batch.run_code": "BR-202610-0042",
            "summary.total": 20,
            "summary.success": 20,
            "summary.failed": 0,
            "batch.items": [
                {"name": "DTP_HOA_DON_TAC_NGHIEP", "status": "Khớp", "detail": "100% khớp dữ liệu"},
                {"name": "DTP_DOANH_THU_THE", "status": "Khớp", "detail": "100% khớp dữ liệu"},
            ],
            "links.result": "/batch-runs/BR-202610-0042",
            "created_at": "18/11/2026 14:30",
        },
        "error": {
            "actor.name": "Nguyễn Văn A",
            "batch.name": "Đối soát Doanh thu Cuối ngày",
            "batch.period": "10/2026",
            "batch.run_code": "BR-202610-0042",
            "summary.total": 20,
            "summary.success": 18,
            "summary.failed": 2,
            "batch.items": [
                {"name": "NGAN_HANG_B", "status": "Lỗi", "detail": "Mất kết nối Oracle timeout 300s"},
                {"name": "PHI_HA_TANG", "status": "Lệch", "detail": "Lệch 15 bản ghi (42.500.000 VNĐ)"},
            ],
            "links.result": "/batch-runs/BR-202610-0042",
            "created_at": "18/11/2026 14:30",
        },
        "empty": {
            "actor.name": "Nguyễn Văn A",
            "batch.name": "Đối soát Doanh thu Cuối ngày",
            "batch.period": "10/2026",
            "batch.run_code": "BR-202610-0043",
            "summary.total": 0,
            "summary.success": 0,
            "summary.failed": 0,
            "batch.items": [],
            "links.result": "/batch-runs/BR-202610-0043",
            "created_at": "18/11/2026 14:30",
        },
    },
)

# 2. Hoàn tất kết xuất báo cáo
CONTRACT_REPORT_EXPORT_COMPLETED = MailEventContract(
    code="REPORT_EXPORT_COMPLETED",
    menu_code="report",
    label="Hoàn tất kết xuất báo cáo",
    description="Sự kiện phát sinh sau khi tạo file báo cáo nền (XLSX, CSV, ZIP)",
    default_subject="[ReconHub] Hoàn tất kết xuất báo cáo {{report.name}}",
    default_preheader="Tệp {{export.filename}} ({{export.rows}} dòng) đã sẵn sàng tải về.",
    supports_table=False,
    tokens=[
        MailTokenSpec(
            key="actor.name",
            label="Người xuất báo cáo",
            data_type="string",
            category="actor",
            description="Họ tên người yêu cầu kết xuất",
            example_value="Trần Thị B",
        ),
        MailTokenSpec(
            key="report.name",
            label="Tên báo cáo",
            data_type="string",
            category="source",
            description="Tên báo cáo được kết xuất",
            example_value="Báo cáo tổng hợp chênh lệch",
        ),
        MailTokenSpec(
            key="export.filename",
            label="Tên file kết xuất",
            data_type="string",
            category="source",
            description="Tên tệp tin đã tạo",
            example_value="BAO_CAO_CHENH_LECH_202610.xlsx",
        ),
        MailTokenSpec(
            key="export.rows",
            label="Số dòng dữ liệu",
            data_type="integer",
            category="summary",
            description="Tổng số bản ghi trong file",
            example_value=12458,
        ),
        MailTokenSpec(
            key="export.format",
            label="Định dạng file",
            data_type="string",
            category="source",
            description="Định dạng tệp tin (XLSX, CSV, ZIP)",
            example_value="XLSX",
        ),
        MailTokenSpec(
            key="links.download",
            label="Liên kết tải về",
            data_type="link_token",
            category="links",
            description="Liên kết an toàn để tải file",
            example_value="/downloads/report-001",
        ),
        MailTokenSpec(
            key="created_at",
            label="Thời gian kết xuất",
            data_type="string",
            category="system",
            description="Thời điểm tạo file",
            example_value="18/11/2026 15:00",
        ),
    ],
    scenarios={
        "success": {
            "actor.name": "Trần Thị B",
            "report.name": "Báo cáo tổng hợp chênh lệch",
            "export.filename": "BAO_CAO_CHENH_LECH_202610.xlsx",
            "export.rows": 12458,
            "export.format": "XLSX",
            "links.download": "/downloads/report-001",
            "created_at": "18/11/2026 15:00",
        },
        "error": {
            "actor.name": "Trần Thị B",
            "report.name": "Báo cáo tổng hợp chênh lệch",
            "export.filename": "BAO_CAO_CHENH_LECH_202610.xlsx",
            "export.rows": 150,
            "export.format": "XLSX",
            "links.download": "/downloads/report-001",
            "created_at": "18/11/2026 15:00",
        },
        "empty": {
            "actor.name": "Trần Thị B",
            "report.name": "Báo cáo tổng hợp chênh lệch",
            "export.filename": "BAO_CAO_CHENH_LECH_202610.xlsx",
            "export.rows": 0,
            "export.format": "XLSX",
            "links.download": "/downloads/report-001",
            "created_at": "18/11/2026 15:00",
        },
    },
)

# 3. Xuất danh sách Template đối soát
CONTRACT_TEMPLATE_LIST_EXPORT = MailEventContract(
    code="TEMPLATE_LIST_EXPORT",
    menu_code="template",
    label="Xuất danh sách mẫu đối soát",
    description="Sự kiện gửi thư kèm danh sách cấu hình template từ trang Quản lý Template",
    default_subject="[ReconHub] Danh sách mẫu đối soát ({{items_count}} mẫu)",
    default_preheader="Danh sách cấu hình template được kết xuất bởi {{actor.name}}.",
    supports_table=True,
    tokens=[
        MailTokenSpec(
            key="actor.name",
            label="Người gửi",
            data_type="string",
            category="actor",
            description="Họ tên người gửi thư",
            example_value="Lê Văn C",
        ),
        MailTokenSpec(
            key="items_count",
            label="Số lượng template",
            data_type="integer",
            category="summary",
            description="Số lượng cấu hình template được xuất",
            example_value=12,
        ),
        MailTokenSpec(
            key="files_list",
            label="Tệp đính kèm",
            data_type="array",
            category="source",
            description="Danh sách tên các tệp đính kèm",
            example_value=["templates_export.xlsx"],
        ),
        MailTokenSpec(
            key="filters_info",
            label="Bộ lọc áp dụng",
            data_type="string",
            category="source",
            description="Mô tả tiêu chí tìm kiếm",
            example_value="Trạng thái: Hoạt động",
        ),
        MailTokenSpec(
            key="notes",
            label="Ghi chú kèm theo",
            data_type="string",
            category="source",
            description="Lời nhắn của người gửi",
            example_value="Gửi anh chị danh sách cập nhật.",
        ),
        MailTokenSpec(
            key="links.template",
            label="Liên kết trang Template",
            data_type="link_token",
            category="links",
            description="Liên kết mở trang Quản lý Template",
            example_value="/templates",
        ),
        MailTokenSpec(
            key="created_at",
            label="Thời gian xuất",
            data_type="string",
            category="system",
            description="Thời điểm kết xuất",
            example_value="18/11/2026 15:30",
        ),
    ],
    scenarios={
        "success": {
            "actor.name": "Lê Văn C",
            "items_count": 12,
            "files_list": ["templates_export.xlsx"],
            "filters_info": "Trạng thái: Hoạt động",
            "notes": "Gửi anh chị danh sách cấu hình template đối soát cập nhật mới nhất.",
            "links.template": "/templates",
            "created_at": "18/11/2026 15:30",
        },
        "error": {
            "actor.name": "Lê Văn C",
            "items_count": 1,
            "files_list": ["templates_export.xlsx"],
            "filters_info": "Bộ lọc lỗi",
            "notes": "Có 1 template bị vô hiệu hóa.",
            "links.template": "/templates",
            "created_at": "18/11/2026 15:30",
        },
        "empty": {
            "actor.name": "Lê Văn C",
            "items_count": 0,
            "files_list": [],
            "filters_info": "Không có bộ lọc",
            "notes": "",
            "links.template": "/templates",
            "created_at": "18/11/2026 15:30",
        },
    },
)

# 4. Xuất danh sách người dùng
CONTRACT_USER_LIST_EXPORT = MailEventContract(
    code="USER_LIST_EXPORT",
    menu_code="user",
    label="Xuất danh sách người dùng",
    description="Sự kiện gửi thư đính kèm danh sách tài khoản người dùng từ trang Quản lý Người dùng",
    default_subject="[ReconHub] Danh sách tài khoản người dùng ({{items_count}} tài khoản)",
    default_preheader="Danh sách tài khoản người dùng được gửi bởi {{actor.name}}.",
    supports_table=True,
    tokens=[
        MailTokenSpec(
            key="actor.name",
            label="Người gửi",
            data_type="string",
            category="actor",
            description="Họ tên người gửi thư",
            example_value="Quản trị viên",
        ),
        MailTokenSpec(
            key="items_count",
            label="Số lượng tài khoản",
            data_type="integer",
            category="summary",
            description="Tổng số tài khoản được xuất",
            example_value=25,
        ),
        MailTokenSpec(
            key="files_list",
            label="Tệp đính kèm",
            data_type="array",
            category="source",
            description="Danh sách tệp tin đính kèm",
            example_value=["danh_sach_nguoi_dung.xlsx"],
        ),
        MailTokenSpec(
            key="filters_info",
            label="Bộ lọc áp dụng",
            data_type="string",
            category="source",
            description="Mô tả tiêu chí tìm kiếm",
            example_value="Vai trò: Tất cả",
        ),
        MailTokenSpec(
            key="notes",
            label="Ghi chú kèm theo",
            data_type="string",
            category="source",
            description="Lời nhắn của người gửi",
            example_value="Gửi anh chị danh sách tài khoản cập nhật.",
        ),
        MailTokenSpec(
            key="items",
            label="Danh sách tài khoản",
            data_type="array",
            category="collection",
            description="Danh sách chi tiết tài khoản hiển thị trong bảng",
        ),
        MailTokenSpec(
            key="links.page",
            label="Liên kết trang Người dùng",
            data_type="link_token",
            category="links",
            description="Liên kết mở trang Người dùng",
            example_value="/users",
        ),
        MailTokenSpec(
            key="links.login",
            label="Liên kết đăng nhập",
            data_type="link_token",
            category="links",
            description="Liên kết mở trang đăng nhập hệ thống",
            example_value="/login",
        ),
        MailTokenSpec(
            key="created_at",
            label="Thời gian xuất",
            data_type="string",
            category="system",
            description="Thời điểm kết xuất",
            example_value="18/11/2026 16:00",
        ),
    ],
    scenarios={
        "success": {
            "actor.name": "Quản trị viên",
            "items_count": 25,
            "files_list": ["danh_sach_nguoi_dung.xlsx"],
            "filters_info": "Vai trò: Tất cả",
            "notes": "Gửi anh chị danh sách tài khoản người dùng cập nhật.",
            "items": [
                {
                    "username": "nguyenvana",
                    "full_name": "Nguyễn Văn A",
                    "email": "nguyenvana@reconhub.vn",
                    "roles": "Operator",
                    "is_active": "Kích hoạt",
                    "created_at": "18/11/2026 14:30",
                },
                {
                    "username": "tranthib",
                    "full_name": "Trần Thị B",
                    "email": "tranthib@reconhub.vn",
                    "roles": "Viewer",
                    "is_active": "Kích hoạt",
                    "created_at": "18/11/2026 15:00",
                },
            ],
            "links.page": "/users",
            "links.login": "/login",
            "created_at": "18/11/2026 16:00",
        },
        "error": {
            "actor.name": "Quản trị viên",
            "items_count": 1,
            "files_list": ["danh_sach_nguoi_dung.xlsx"],
            "filters_info": "Trạng thái: Tạm khóa",
            "notes": "Có tài khoản bị tạm khóa cần xử lý.",
            "items": [
                {
                    "username": "lequangc",
                    "full_name": "Lê Quang C",
                    "email": "lequangc@reconhub.vn",
                    "roles": "Operator",
                    "is_active": "Tạm khóa",
                    "created_at": "17/11/2026 09:15",
                }
            ],
            "links.page": "/users",
            "links.login": "/login",
            "created_at": "18/11/2026 16:00",
        },
        "empty": {
            "actor.name": "Quản trị viên",
            "items_count": 0,
            "files_list": [],
            "filters_info": "Không tìm thấy tài khoản",
            "notes": "",
            "items": [],
            "links.page": "/users",
            "links.login": "/login",
            "created_at": "18/11/2026 16:00",
        },
    },
)

# 5. Tạo mới người dùng (Welcome Email)
CONTRACT_USER_CREATED = MailEventContract(
    code="USER_CREATED",
    menu_code="user",
    label="Tạo mới người dùng",
    description="Sự kiện gửi thư thông tin tài khoản và chào mừng khi Quản trị viên tạo người dùng mới",
    default_subject="[ReconHub] Thông tin tài khoản đăng nhập của {{user.full_name}}",
    default_preheader="Tài khoản {{user.username}} đã được khởi tạo trên hệ thống ReconHub.",
    supports_table=True,
    tokens=[
        MailTokenSpec(
            key="user.username",
            label="Tên đăng nhập",
            data_type="string",
            category="source",
            description="Tên đăng nhập người dùng mới",
            example_value="nguyenvana",
        ),
        MailTokenSpec(
            key="user.full_name",
            label="Họ và tên",
            data_type="string",
            category="source",
            description="Họ và tên đầy đủ",
            example_value="Nguyễn Văn A",
        ),
        MailTokenSpec(
            key="user.email",
            label="Địa chỉ email",
            data_type="string",
            category="source",
            description="Email nhận thư",
            example_value="nguyenvana@reconhub.vn",
        ),
        MailTokenSpec(
            key="user.roles",
            label="Vai trò",
            data_type="string",
            category="source",
            description="Các vai trò phân quyền",
            example_value="Operator, Viewer",
        ),
        MailTokenSpec(
            key="user.temp_password",
            label="Mật khẩu ban đầu",
            data_type="string",
            category="source",
            description="Mật khẩu khởi tạo được cấp",
            example_value="ReconHub@2026",
        ),
        MailTokenSpec(
            key="user.must_change_pw",
            label="Yêu cầu đổi mật khẩu",
            data_type="string",
            category="source",
            description="Trạng thái bắt buộc đổi mật khẩu",
            example_value="Có",
        ),
        MailTokenSpec(
            key="user.is_active",
            label="Trạng thái hoạt động",
            data_type="string",
            category="source",
            description="Trạng thái kích hoạt tài khoản",
            example_value="Y",
        ),
        MailTokenSpec(
            key="actor.name",
            label="Quản trị viên tạo",
            data_type="string",
            category="actor",
            description="Họ tên Admin tạo tài khoản",
            example_value="Quản trị viên",
        ),
        MailTokenSpec(
            key="actor.username",
            label="Username Admin",
            data_type="string",
            category="actor",
            description="Tên đăng nhập Admin",
            example_value="admin",
        ),
        MailTokenSpec(
            key="created_at",
            label="Thời điểm tạo",
            data_type="string",
            category="system",
            description="Thời gian tạo tài khoản",
            example_value="18/11/2026 16:00",
        ),
        MailTokenSpec(
            key="system.app_name",
            label="Tên ứng dụng",
            data_type="string",
            category="system",
            description="Tên hệ thống",
            example_value="ReconHub",
        ),
        MailTokenSpec(
            key="links.login",
            label="Liên kết đăng nhập",
            data_type="link_token",
            category="links",
            description="Liên kết mở trang đăng nhập",
            example_value="/login",
        ),
        MailTokenSpec(
            key="links.page",
            label="Liên kết trang Người dùng",
            data_type="link_token",
            category="links",
            description="Liên kết mở trang Người dùng",
            example_value="/users",
        ),
    ],
    scenarios={
        "success": {
            "user.username": "nguyenvana",
            "username": "nguyenvana",
            "user.full_name": "Nguyễn Văn A",
            "full_name": "Nguyễn Văn A",
            "user.email": "nguyenvana@reconhub.vn",
            "email": "nguyenvana@reconhub.vn",
            "user.roles": "Operator, Viewer",
            "roles": "Operator, Viewer",
            "user.temp_password": "ReconHub@2026",
            "temp_password": "ReconHub@2026",
            "user.must_change_pw": "Có",
            "must_change_pw": "Có",
            "user.is_active": "Y",
            "is_active": "Y",
            "actor.name": "Quản trị viên",
            "actor.username": "admin",
            "created_at": "18/11/2026 16:00",
            "system.app_name": "ReconHub",
            "links.login": "/login",
            "links.page": "/users",
        },
        "error": {
            "user.username": "nguyenvana",
            "username": "nguyenvana",
            "user.full_name": "Nguyễn Văn A",
            "full_name": "Nguyễn Văn A",
            "user.email": "nguyenvana@reconhub.vn",
            "email": "nguyenvana@reconhub.vn",
            "user.roles": "Viewer",
            "roles": "Viewer",
            "user.temp_password": "ReconHub@2026",
            "temp_password": "ReconHub@2026",
            "user.must_change_pw": "Có",
            "must_change_pw": "Có",
            "user.is_active": "N",
            "is_active": "N",
            "actor.name": "Quản trị viên",
            "actor.username": "admin",
            "created_at": "18/11/2026 16:00",
            "system.app_name": "ReconHub",
            "links.login": "/login",
            "links.page": "/users",
        },
        "empty": {
            "user.username": "test_user",
            "username": "test_user",
            "user.full_name": "Người dùng thử nghiệm",
            "full_name": "Người dùng thử nghiệm",
            "user.email": "test@reconhub.vn",
            "email": "test@reconhub.vn",
            "user.roles": "Viewer",
            "roles": "Viewer",
            "user.temp_password": "ReconHub@2026",
            "temp_password": "ReconHub@2026",
            "user.must_change_pw": "Không",
            "must_change_pw": "Không",
            "user.is_active": "Y",
            "is_active": "Y",
            "actor.name": "Quản trị viên",
            "actor.username": "admin",
            "created_at": "18/11/2026 16:00",
            "system.app_name": "ReconHub",
            "links.login": "/login",
            "links.page": "/users",
        },
    },
)

# 6. Đặt lại mật khẩu
CONTRACT_PASSWORD_RESET = MailEventContract(
    code="PASSWORD_RESET",
    menu_code="user",
    label="Đặt lại mật khẩu",
    description="Sự kiện gửi liên kết đặt lại mật khẩu một lần khi người dùng yêu cầu khôi phục mật khẩu",
    default_subject="[ReconHub] Yêu cầu đặt lại mật khẩu",
    default_preheader="Liên kết đặt lại mật khẩu có hiệu lực trong {{reset_ttl_minutes}} phút.",
    supports_table=False,
    tokens=[
        MailTokenSpec(
            key="user.full_name",
            label="Họ và tên",
            data_type="string",
            category="source",
            description="Họ và tên người dùng yêu cầu đặt lại mật khẩu",
            example_value="Nguyễn Văn A",
        ),
        MailTokenSpec(
            key="user.username",
            label="Tên đăng nhập",
            data_type="string",
            category="source",
            description="Tên đăng nhập tài khoản",
            example_value="nguyenvana",
        ),
        MailTokenSpec(
            key="reset_ttl_minutes",
            label="Thời hạn hiệu lực (phút)",
            data_type="integer",
            category="source",
            description="Thời hạn hiệu lực của liên kết đặt lại mật khẩu",
            example_value=20,
        ),
        MailTokenSpec(
            key="links.reset",
            label="Liên kết đặt lại mật khẩu",
            data_type="link_token",
            category="links",
            description="Liên kết một lần để thiết lập mật khẩu mới",
            example_value="/reset-password?token=sample-reset-token",
        ),
        MailTokenSpec(
            key="links.login",
            label="Liên kết đăng nhập",
            data_type="link_token",
            category="links",
            description="Liên kết mở trang đăng nhập",
            example_value="/login",
        ),
        MailTokenSpec(
            key="system.app_name",
            label="Tên ứng dụng",
            data_type="string",
            category="system",
            description="Tên hệ thống",
            example_value="ReconHub",
        ),
        MailTokenSpec(
            key="created_at",
            label="Thời điểm yêu cầu",
            data_type="string",
            category="system",
            description="Thời gian phát sinh yêu cầu đặt lại mật khẩu",
            example_value="18/11/2026 16:15",
        ),
    ],
    scenarios={
        "success": {
            "user.full_name": "Nguyễn Văn A",
            "full_name": "Nguyễn Văn A",
            "user.username": "nguyenvana",
            "username": "nguyenvana",
            "reset_ttl_minutes": 20,
            "links.reset": "/reset-password?token=sample-reset-token",
            "links.login": "/login",
            "system.app_name": "ReconHub",
            "created_at": "18/11/2026 16:15",
        },
        "error": {
            "user.full_name": "Nguyễn Văn A",
            "full_name": "Nguyễn Văn A",
            "user.username": "nguyenvana",
            "username": "nguyenvana",
            "reset_ttl_minutes": 5,
            "links.reset": "/reset-password?token=expiring-reset-token",
            "links.login": "/login",
            "system.app_name": "ReconHub",
            "created_at": "18/11/2026 16:15",
        },
        "empty": {
            "user.full_name": "Người dùng thử nghiệm",
            "full_name": "Người dùng thử nghiệm",
            "user.username": "test_user",
            "username": "test_user",
            "reset_ttl_minutes": 20,
            "links.reset": "/reset-password?token=test-reset-token",
            "links.login": "/login",
            "system.app_name": "ReconHub",
            "created_at": "18/11/2026 16:15",
        },
    },
)

# 7. Xuất dữ liệu chung (Fallback)
CONTRACT_GENERAL_EXPORT = MailEventContract(
    code="GENERAL_EXPORT",
    menu_code="common",
    label="Kết xuất dữ liệu chung (Fallback)",
    description="Sự kiện mặc định dùng cho mọi tính năng xuất dữ liệu chưa đăng ký mẫu riêng",
    default_subject="[ReconHub] Kết xuất dữ liệu {{module_name}}",
    default_preheader="Tệp dữ liệu {{module_name}} ({{items_count}} bản ghi) từ {{actor.name}}.",
    supports_table=True,
    tokens=[
        MailTokenSpec(
            key="actor.name",
            label="Người gửi",
            data_type="string",
            category="actor",
            description="Họ tên người gửi thư",
            example_value="Quản trị viên",
        ),
        MailTokenSpec(
            key="module_name",
            label="Tên phân hệ",
            data_type="string",
            category="source",
            description="Tên phân hệ xuất dữ liệu",
            example_value="Danh sách người dùng",
        ),
        MailTokenSpec(
            key="items_count",
            label="Số lượng bản ghi",
            data_type="integer",
            category="summary",
            description="Tổng số dòng/mục được xuất",
            example_value=50,
        ),
        MailTokenSpec(
            key="files_list",
            label="Tệp đính kèm",
            data_type="array",
            category="source",
            description="Danh sách tệp tin đính kèm",
            example_value=["export_data.xlsx"],
        ),
        MailTokenSpec(
            key="filters_info",
            label="Bộ lọc áp dụng",
            data_type="string",
            category="source",
            description="Tiêu chí lọc dữ liệu khi kết xuất",
            example_value="Tất cả bản ghi",
        ),
        MailTokenSpec(
            key="notes",
            label="Ghi chú kèm theo",
            data_type="string",
            category="source",
            description="Lời nhắn của người gửi",
            example_value="Gửi dữ liệu kết xuất theo yêu cầu.",
        ),
        MailTokenSpec(
            key="links.download",
            label="Liên kết tải về",
            data_type="link_token",
            category="links",
            description="Liên kết an toàn để tải file",
            example_value="/downloads/general-001",
        ),
        MailTokenSpec(
            key="links.page",
            label="Liên kết trang nghiệp vụ",
            data_type="link_token",
            category="links",
            description="Đường dẫn mở trang nghiệp vụ",
            example_value="/",
        ),
        MailTokenSpec(
            key="created_at",
            label="Thời gian xuất",
            data_type="string",
            category="system",
            description="Thời điểm kết xuất",
            example_value="18/11/2026 16:00",
        ),
    ],
    scenarios={
        "success": {
            "actor.name": "Quản trị viên",
            "module_name": "Danh sách người dùng",
            "items_count": 50,
            "files_list": ["users_export.xlsx"],
            "filters_info": "Tất cả bản ghi",
            "notes": "Gửi danh sách tài khoản theo yêu cầu rà soát bảo mật.",
            "links.download": "/downloads/general-001",
            "links.page": "/users",
            "created_at": "18/11/2026 16:00",
        },
        "error": {
            "actor.name": "Quản trị viên",
            "module_name": "Danh sách người dùng",
            "items_count": 2,
            "files_list": ["users_export.xlsx"],
            "filters_info": "Trạng thái: Cần rà soát",
            "notes": "Có tài khoản cần lưu ý.",
            "links.download": "/downloads/general-001",
            "links.page": "/users",
            "created_at": "18/11/2026 16:00",
        },
        "empty": {
            "actor.name": "Quản trị viên",
            "module_name": "Danh sách người dùng",
            "items_count": 0,
            "files_list": [],
            "filters_info": "Không có dữ liệu",
            "notes": "",
            "links.download": "/downloads/general-001",
            "links.page": "/users",
            "created_at": "18/11/2026 16:00",
        },
    },
)

MAIL_EVENT_CONTRACTS: dict[str, MailEventContract] = {
    c.code: c
    for c in (
        CONTRACT_BATCH_RUN_COMPLETED,
        CONTRACT_REPORT_EXPORT_COMPLETED,
        CONTRACT_TEMPLATE_LIST_EXPORT,
        CONTRACT_USER_LIST_EXPORT,
        CONTRACT_USER_CREATED,
        CONTRACT_PASSWORD_RESET,
        CONTRACT_GENERAL_EXPORT,
    )
}


def get_mail_event_contract(event_code: str) -> MailEventContract | None:
    """Lấy hợp đồng sự kiện email theo mã sự kiện."""
    return MAIL_EVENT_CONTRACTS.get(event_code)


def list_mail_event_contracts() -> list[MailEventContract]:
    """Trả về danh sách toàn bộ hợp đồng sự kiện email chuẩn."""
    return list(MAIL_EVENT_CONTRACTS.values())


def _flatten_mapping(data: Mapping[str, Any]) -> dict[str, Any]:
    """Trải phẳng dict lồng nhau thành key dạng 'prefix.field' kèm alias ngắn 'field'.

    Giữ nguyên vẹn các mảng/danh sách (items, batch.items, files_list, rows...)
    và không ghi đè các key đã khai báo tường minh ở cấp gốc.
    """
    root_keys: set[str] = {str(k) for k, v in data.items() if not isinstance(v, Mapping)}
    flat: dict[str, Any] = {}

    def _walk(prefix: str, obj: Mapping[str, Any]) -> None:
        for raw_k, val in obj.items():
            key_str = str(raw_k)
            full_key = f"{prefix}.{key_str}" if prefix else key_str
            if isinstance(val, Mapping):
                if val:
                    _walk(full_key, val)
                else:
                    flat[full_key] = {}
            else:
                flat[full_key] = copy.deepcopy(val) if isinstance(val, list) else val

    _walk("", data)

    # Bổ sung alias ngắn cho các key có dấu chấm (trừ nhóm links.*) nếu cấp gốc chưa có
    for full_key, val in list(flat.items()):
        if "." in full_key and not full_key.startswith("links."):
            after_first = full_key.split(".", 1)[1]
            if after_first not in root_keys and after_first not in flat:
                flat[after_first] = val
            leaf = full_key.rsplit(".", 1)[-1]
            if leaf not in root_keys and leaf not in flat:
                flat[leaf] = val

    return flat


def build_mail_context(
    event_code: str,
    payload: BaseModel | Mapping[str, Any] | None = None,
    scenario: str | None = None,
) -> dict[str, Any]:
    """Chuẩn hóa dữ liệu ngữ cảnh (context) dùng cho biên dịch mẫu email.

    - Nếu truyền `scenario`, khởi tạo dữ liệu nền từ mock scenario của `event_code`.
    - Nếu `payload` là Pydantic `BaseModel`, tự chuyển qua `model_dump()`.
    - Trải phẳng các dict lồng nhau (`{"user": {"username": "ann"}}` -> `"user.username"` và `"username"`).
    - Giữ nguyên vẹn danh sách (`items`, `batch.items`, `files_list`, `rows`...).
    - Điền giá trị mặc định an toàn cho `system.app_name` và `links.login`.
    """
    ctx: dict[str, Any] = {}
    contract = get_mail_event_contract(event_code)

    if scenario is not None and contract is not None:
        raw_scenario = contract.scenarios.get(scenario) or contract.scenarios.get("success", {})
        ctx.update(_flatten_mapping(raw_scenario))

    raw_payload: Mapping[str, Any] = {}
    if isinstance(payload, BaseModel):
        raw_payload = payload.model_dump()
    elif isinstance(payload, Mapping):
        raw_payload = payload

    if raw_payload:
        ctx.update(_flatten_mapping(raw_payload))

    ctx.setdefault("system.app_name", "ReconHub")
    ctx.setdefault("app_name", str(ctx["system.app_name"]))
    ctx.setdefault("links.login", "/login")

    return ctx
