"""Khai báo danh sách menu trong code (task 19, spec 11 mục 2.1).

`code` là khóa bất biến; mỗi page Dash và mỗi service khai báo
`menu_code` mà nó thuộc về. Danh sách này tự đồng bộ vào DB khi khởi
động qua `app.services.menu_sync`. Không import DMC ở đây để migration
và test có thể dùng chung mà không kéo giao diện.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class GroupDef:
    code: str
    label: str
    order: int


@dataclass(frozen=True)
class MenuDef:
    code: str
    label: str
    group: str
    path: str
    order: int
    icon: str
    # "Y" = Admin được tạm ẩn, "N" = menu bắt buộc của quản trị
    hideable: str = "Y"


GROUPS: list[GroupDef] = [
    GroupDef("DOI_SOAT", "Đối soát", 10),
    GroupDef("CAU_HINH", "Cấu hình", 20),
    GroupDef("QUAN_TRI", "Quản trị", 30),
]

# Đường dẫn history giữ "/history" theo Q3 (code hiện tại), khác bảng
# seed 11a mục 7 ghi "/runs".
MENUS: list[MenuDef] = [
    MenuDef("dashboard", "Dashboard", "DOI_SOAT", "/", 10, "lucide:layout-dashboard"),
    MenuDef("run", "Chạy đối soát", "DOI_SOAT", "/runs/new", 20, "lucide:play"),
    MenuDef("result", "Kết quả run", "DOI_SOAT", "/runs/<id>", 30, "lucide:file-text"),
    MenuDef("batch_run", "Chạy bộ đối soát", "DOI_SOAT", "/batch-runs", 40, "lucide:layers"),
    MenuDef("history", "Lịch sử", "DOI_SOAT", "/history", 50, "lucide:history"),
    MenuDef("ocr_documents", "OCR Chứng từ", "DOI_SOAT", "/ocr-documents", 55, "lucide:scan-text"),
    MenuDef("chat", "Chat nội bộ", "DOI_SOAT", "/chat", 58, "lucide:message-square"),
    MenuDef("issue", "Xử lý chênh lệch", "DOI_SOAT", "/issues", 60, "lucide:alert-circle"),
    MenuDef("template", "Templates", "CAU_HINH", "/templates", 10, "lucide:file-spreadsheet"),
    MenuDef("batch_def", "Bộ đối soát", "CAU_HINH", "/batches", 20, "lucide:layers"),
    MenuDef("data_source", "Data Sources", "CAU_HINH", "/data-sources", 30, "lucide:database"),
    MenuDef("datasets", "Kho dữ liệu", "CAU_HINH", "/datasets", 35, "lucide:table-properties"),
    MenuDef("inbound_apis", "API Dữ liệu vào", "CAU_HINH", "/inbound-apis", 36, "lucide:webhook"),
    MenuDef("integrations", "Luồng tích hợp", "CAU_HINH", "/integrations", 37, "lucide:workflow"),
    MenuDef("approval_workflows", "Quy trình phê duyệt", "CAU_HINH", "/approval-workflows", 38, "lucide:git-pull-request-arrow"),
    MenuDef("message_relay", "Trung chuyển API", "CAU_HINH", "/message-relay", 39, "lucide:arrow-left-right"),
    MenuDef("lookup", "Danh mục hệ thống", "CAU_HINH", "/lookups", 40, "lucide:list"),
    MenuDef("report_model", "Mô hình báo cáo", "CAU_HINH", "/report-models", 45, "lucide:boxes"),
    MenuDef("report_studio", "Report Studio", "CAU_HINH", "/report-studio", 47, "lucide:bar-chart-2"),
    MenuDef("report_lov", "Thư viện LOV", "CAU_HINH", "/report-lovs", 48, "lucide:list-filter"),
    MenuDef("mail_template_studio", "Thiết kế mẫu mail", "CAU_HINH", "/mail-template-studio", 50, "lucide:mail"),
    MenuDef("ai_playbook", "Kho tri thức AI & Màn hình", "CAU_HINH", "/ai-playbook", 55, "lucide:book-open-check"),
    MenuDef("user", "Người dùng", "QUAN_TRI", "/users", 10, "lucide:users", "N"),
    MenuDef("role", "Vai trò và phân quyền", "QUAN_TRI", "/roles", 20, "lucide:shield", "N"),
    MenuDef("menu_admin", "Danh sách menu", "QUAN_TRI", "/menus", 30, "lucide:list", "N"),
    # Task 78: trung tâm thông báo trong app; task 79: chuyển sang
    # nhóm QUẢN TRỊ (order 70 — order 30 đã có menu_admin; theo ảnh
    # thiết kế NOTIFICATION-01).
    MenuDef("notifications", "Thông báo", "QUAN_TRI", "/notifications", 70, "lucide:bell"),
    MenuDef("report_center", "Trung tâm báo cáo", "DOI_SOAT", "/reports", 70, "lucide:bar-chart-3"),
    MenuDef("ai_analyst", "Trợ lý AI Dữ liệu", "DOI_SOAT", "/ai-analyst", 75, "lucide:sparkles"),
    MenuDef("report_history", "Lịch sử báo cáo", "DOI_SOAT", "/report-runs", 80, "lucide:clipboard-list"),
    # Task 66: tách card sức khỏe khỏi dashboard thành tab riêng.
    MenuDef("queue_health", "Hàng đợi & worker", "DOI_SOAT", "/queue-health", 90, "lucide:activity"),
    MenuDef("my_incidents", "Theo dõi lỗi đã gửi", "DOI_SOAT", "/my-incidents", 95, "lucide:message-square-warning", "Y"),
    MenuDef("report_admin", "Quản trị báo cáo", "QUAN_TRI", "/report-admin", 40, "lucide:settings", "N"),
    MenuDef("data_model", "Mô hình dữ liệu", "QUAN_TRI", "/data-model", 50, "lucide:network"),
    MenuDef("system_settings", "Cài đặt hệ thống", "QUAN_TRI", "/settings", 60, "lucide:settings-2", "N"),
    MenuDef("ops_incidents", "Nhật ký & Xử lý lỗi", "QUAN_TRI", "/ops-incidents", 75, "lucide:life-buoy", "Y"),
    MenuDef("sso_flow", "Kiến trúc SSO", "QUAN_TRI", "/sso-flow", 80, "lucide:shield-check", "Y"),
    MenuDef("form_designer", "Form Designer", "QUAN_TRI", "/form-designer", 90, "lucide:layout-template", "Y"),
]

MENU_BY_CODE: dict[str, MenuDef] = {m.code: m for m in MENUS}
GROUP_BY_CODE: dict[str, GroupDef] = {g.code: g for g in GROUPS}

# Vai trò seed -> menu, theo spec 11a mục 7. ADMIN không có dòng
# (quyền tính theo IS_SYSTEM). Dùng cho migration seed và đường lui
# của effective_menus khi ctx không phải user trong DB (CLI, worker).
# Task 21 (Q1): report_center + report_history cho cả 3 vai trò còn lại,
# report_admin chỉ ADMIN.
# Task 66: queue_health cho cả 3 vai trò còn lại (như card sức khỏe cũ,
# ai cũng xem được).
ROLE_MENUS_SEED: dict[str, list[str]] = {
    "TEMPLATE_OWNER": [
        "dashboard",
        "run",
        "result",
        "batch_run",
        "history",
        "ocr_documents",
        "chat",
        "issue",
        "template",
        "batch_def",
        "datasets",
        "inbound_apis",
        "integrations",
        "approval_workflows",
        "message_relay",
        "ai_playbook",
        "report_model",
        "report_studio",
        "report_lov",
        "report_center",
        "ai_analyst",
        "report_history",
        "queue_health",
        "notifications",
        "ops_incidents",
        "my_incidents",
    ],
    "OPERATOR": [
        "dashboard",
        "run",
        "result",
        "batch_run",
        "history",
        "ocr_documents",
        "chat",
        "issue",
        "datasets",
        "inbound_apis",
        "message_relay",
        "report_center",
        "ai_analyst",
        "report_history",
        "queue_health",
        "notifications",
        "ops_incidents",
        "my_incidents",
    ],
    "VIEWER": [
        "dashboard",
        "result",
        "history",
        "template",
        "batch_def",
        "inbound_apis",
        "message_relay",
        "report_center",
        "ai_analyst",
        "report_history",
        "queue_health",
        "chat",
        "notifications",
        "ops_incidents",
        "my_incidents",
    ],
}


def menu_label(code: str) -> str:
    """Tên hiển thị mặc định (từ code) của một menu."""
    menu = MENU_BY_CODE.get(code)
    return menu.label if menu else code
