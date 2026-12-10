"""Trang Chat nội bộ (/chat) — GĐ1 Phương án C (Task 131).

Thiết kế kết hợp phong cách Microsoft Teams (Fluent) + Telegram Desktop:
- Cột trái (Master 320px): tìm kiếm dạng pill, lọc kiểu tab mảnh (Tất cả / Chưa đọc / Nhóm / Lưu trữ),
  danh sách cuộc trò chuyện có avatar màu phân biệt theo người dùng, thanh nhấn trái phòng đang chọn.
- Cột giữa (Detail): thanh tiêu đề gọn nhẹ (bấm vào tên phòng để mở bảng Thông tin bên phải),
  nút tắt/bật thông báo đổi icon chuông thật, luồng tin nhắn tối đa 920px trên nền chấm nhẹ kiểu
  Telegram với timestamp + trạng thái đã gửi/đã xem (✓ / ✓✓) trong bong bóng và thanh thao tác nổi
  khi hover kiểu MS Teams; khung soạn thảo dạng thẻ nổi hiện đại (auto-grow).
- Cột phải (Info & Members Slide-Over Panel): bảng thông tin phòng & quản lý thành viên mở ngay
  bên phải kiểu Telegram/Teams (không còn modal nhỏ bó hẹp), vẫn nhìn song song lịch sử trò chuyện.
"""

from __future__ import annotations

from typing import Any, cast

import dash
import dash_mantine_components as dmc
from dash import html
from dash_iconify import DashIconify

from app.core.config import get_settings
from app.core.session import get_current_ctx
from app.services.perm import effective_menus, is_admin

MENU_CODE = "chat"

dash.register_page(  # type: ignore[no-untyped-call]
    __name__,
    path="/chat",
    name="Chat nội bộ",
    title="Chat nội bộ — ReconHub",
)


def _html_attrs(mapping: dict[str, str]) -> dict[str, Any]:
    return cast(dict[str, Any], mapping)


def _no_permission_view() -> Any:
    return html.Div(
        dmc.Alert(
            "Bạn chưa được cấp quyền truy cập chức năng Chat nội bộ. Vui lòng liên hệ quản trị viên.",
            title="Không có quyền truy cập",
            color="yellow",
            icon=DashIconify(icon="lucide:lock", width=18),
        ),
        className="chat-gate-wrap",
    )


def layout(**_kwargs: Any) -> Any:
    ctx = get_current_ctx()
    if ctx is None or MENU_CODE not in effective_menus(ctx):
        return _no_permission_view()

    max_mb = max(1, int(get_settings().CHAT_MAX_ATTACHMENT_MB))
    admin_flag = "true" if is_admin(ctx) else "false"

    return html.Div(
        id="chat-page-root",
        className="chat-page-root",
        **_html_attrs(
            {
                "data-user-id": str(ctx.user_id),
                "data-username": ctx.username,
                "data-full-name": ctx.full_name,
                "data-is-admin": admin_flag,
                "data-max-mb": str(max_mb),
            }
        ),
        children=[
            html.Div(
                className="chat-workspace",
                children=[
                    # 1. Cột trái — Danh sách hội thoại (MS Teams + Telegram Rail)
                    html.Aside(
                        className="chat-master-pane",
                        children=[
                            html.Div(
                                className="chat-master-header",
                                children=[
                                    html.Div(
                                        className="chat-master-title-row",
                                        children=[
                                            html.Div(
                                                className="chat-title-group",
                                                children=[
                                                    html.H2("Chat nội bộ", className="chat-page-title"),
                                                    html.Span(
                                                        [
                                                            html.Span(className="chat-conn-dot"),
                                                            html.Span("Đang kết nối...", id="chat-conn-label"),
                                                        ],
                                                        id="chat-conn-badge",
                                                        className="chat-conn-badge chat-conn-connecting",
                                                        title="Trạng thái kết nối thời gian thực (SSE)",
                                                    ),
                                                ],
                                            ),
                                            html.Button(
                                                DashIconify(icon="lucide:square-pen", width=16),
                                                id="chat-btn-new-room",
                                                type="button",
                                                className="chat-compose-icon-btn",
                                                title="Cuộc trò chuyện mới (1–1 hoặc Nhóm)",
                                                **_html_attrs({"aria-label": "Cuộc trò chuyện mới"}),
                                            ),
                                        ],
                                    ),
                                    html.Div(
                                        className="chat-search-pill",
                                        children=[
                                            DashIconify(icon="lucide:search", width=14),
                                            html.Div(
                                                id="chat-room-search-host",
                                                className="chat-input-host",
                                            ),
                                        ],
                                    ),
                                    html.Div(
                                        id="chat-room-filter",
                                        className="chat-filter-tabs",
                                        children=[
                                            html.Button(
                                                "Tất cả",
                                                id="chat-filter-all",
                                                type="button",
                                                className="chat-filter-tab chat-filter-active",
                                                **_html_attrs({"data-filter": "all"}),
                                            ),
                                            html.Button(
                                                "Chưa đọc",
                                                id="chat-filter-unread",
                                                type="button",
                                                className="chat-filter-tab",
                                                **_html_attrs({"data-filter": "unread"}),
                                            ),
                                            html.Button(
                                                "Nhóm",
                                                id="chat-filter-group",
                                                type="button",
                                                className="chat-filter-tab",
                                                **_html_attrs({"data-filter": "group"}),
                                            ),
                                            html.Button(
                                                "Lưu trữ",
                                                id="chat-btn-show-archived",
                                                type="button",
                                                className="chat-filter-tab",
                                                title="Xem các phòng nhóm đã lưu trữ",
                                                **_html_attrs({"data-filter": "archived"}),
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                            html.Div(
                                id="chat-room-list",
                                className="chat-room-list",
                                children=[
                                    html.Div("Đang tải danh sách cuộc trò chuyện...", className="chat-state-box"),
                                ],
                            ),
                        ],
                    ),
                    # 2. Cột giữa — Khung hội thoại & luồng tin nhắn (Telegram Canvas + MS Teams Actions)
                    html.Section(
                        className="chat-detail-pane",
                        children=[
                            html.Header(
                                id="chat-detail-header",
                                className="chat-detail-header",
                                children=[
                                    html.Button(
                                        id="chat-detail-identity",
                                        type="button",
                                        className="chat-detail-identity",
                                        title="Xem thông tin phòng và thành viên",
                                        children=[
                                            html.Div("?", id="chat-room-avatar", className="chat-avatar chat-avatar-md chat-hidden"),
                                            html.Div(
                                                className="chat-detail-title-col",
                                                children=[
                                                    html.Div("Chọn một cuộc trò chuyện", id="chat-room-title", className="chat-room-title"),
                                                    html.Div("Bắt đầu nhắn 1–1 hoặc tạo nhóm trao đổi nội bộ.", id="chat-room-meta", className="chat-room-meta"),
                                                ],
                                            ),
                                        ],
                                    ),
                                    html.Div(
                                        className="chat-detail-actions",
                                        children=[
                                            html.Div(
                                                className="chat-msg-search-wrap",
                                                children=[
                                                    DashIconify(icon="lucide:search", width=13),
                                                    html.Div(
                                                        id="chat-msg-search-host",
                                                        className="chat-input-host",
                                                    ),
                                                    html.Button(
                                                        DashIconify(icon="lucide:x", width=12),
                                                        id="chat-msg-search-clear",
                                                        type="button",
                                                        className="chat-clear-inline-btn chat-hidden",
                                                        title="Xóa từ khóa tìm kiếm",
                                                        **_html_attrs({"aria-label": "Xóa từ khóa tìm kiếm"}),
                                                    ),
                                                ],
                                            ),
                                            html.Button(
                                                [
                                                    html.Span(
                                                        DashIconify(icon="lucide:bell", width=16),
                                                        id="chat-icon-bell-on",
                                                        className="chat-icon-slot",
                                                    ),
                                                    html.Span(
                                                        DashIconify(icon="lucide:bell-off", width=16),
                                                        id="chat-icon-bell-off",
                                                        className="chat-icon-slot chat-hidden",
                                                    ),
                                                ],
                                                id="chat-btn-mute",
                                                type="button",
                                                className="chat-ghost-icon-btn",
                                                title="Tắt thông báo phòng",
                                                disabled=True,
                                                **_html_attrs(
                                                    {
                                                        "aria-label": "Tắt thông báo phòng",
                                                        "aria-pressed": "false",
                                                        "data-muted": "false",
                                                    }
                                                ),
                                            ),
                                            html.Button(
                                                DashIconify(icon="lucide:panel-right", width=16),
                                                id="chat-btn-members",
                                                type="button",
                                                className="chat-ghost-icon-btn",
                                                title="Thông tin phòng và thành viên",
                                                disabled=True,
                                                **_html_attrs({"aria-label": "Thông tin phòng và thành viên"}),
                                            ),
                                            html.Button(
                                                DashIconify(icon="lucide:refresh-cw", width=15),
                                                id="chat-btn-refresh",
                                                type="button",
                                                className="chat-ghost-icon-btn",
                                                title="Làm mới cuộc trò chuyện",
                                                **_html_attrs({"aria-label": "Làm mới cuộc trò chuyện"}),
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                            html.Div(
                                id="chat-messages-pane",
                                className="chat-messages-pane",
                                children=[
                                    html.Div(
                                        className="chat-stream-inner",
                                        children=[
                                            html.Div(
                                                className="chat-load-older-wrap",
                                                children=[
                                                    html.Button(
                                                        "Tải tin nhắn cũ hơn",
                                                        id="chat-btn-load-older",
                                                        type="button",
                                                        className="chat-btn chat-btn-subtle chat-hidden",
                                                    ),
                                                ],
                                            ),
                                            html.Div(
                                                id="chat-messages-stream",
                                                className="chat-messages-stream",
                                                children=[
                                                    html.Div(
                                                        "Chọn một phòng ở cột trái hoặc bấm biểu tượng soạn tin để bắt đầu.",
                                                        className="chat-state-box",
                                                    ),
                                                ],
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                            html.Div(
                                id="chat-composer",
                                className="chat-composer-wrap",
                                children=[
                                    html.Div(
                                        className="chat-composer-card",
                                        children=[
                                            html.Div(
                                                id="chat-reply-banner",
                                                className="chat-context-banner chat-hidden",
                                                children=[
                                                    html.Span(id="chat-reply-banner-text", className="chat-context-banner-text"),
                                                    html.Button(
                                                        DashIconify(icon="lucide:x", width=14),
                                                        id="chat-reply-cancel",
                                                        type="button",
                                                        className="chat-clear-inline-btn",
                                                        title="Hủy trả lời",
                                                        **_html_attrs({"aria-label": "Hủy trả lời"}),
                                                    ),
                                                ],
                                            ),
                                            html.Div(
                                                id="chat-edit-banner",
                                                className="chat-context-banner chat-context-edit chat-hidden",
                                                children=[
                                                    html.Span("Đang chỉnh sửa tin nhắn", id="chat-edit-banner-text", className="chat-context-banner-text"),
                                                    html.Button(
                                                        DashIconify(icon="lucide:x", width=14),
                                                        id="chat-edit-cancel",
                                                        type="button",
                                                        className="chat-clear-inline-btn",
                                                        title="Hủy chỉnh sửa",
                                                        **_html_attrs({"aria-label": "Hủy chỉnh sửa"}),
                                                    ),
                                                ],
                                            ),
                                            html.Div(
                                                id="chat-upload-progress",
                                                className="chat-upload-progress chat-hidden",
                                                children=[
                                                    html.Div(className="chat-upload-progress-track", children=[html.Div(id="chat-upload-progress-fill", className="chat-upload-progress-fill")]),
                                                    html.Span("Đang tải tệp đính kèm...", id="chat-upload-progress-text", className="chat-upload-progress-text"),
                                                ],
                                            ),
                                            html.Div(id="chat-attach-preview", className="chat-attach-preview chat-hidden"),
                                            html.Div(id="chat-composer-error", className="chat-inline-error chat-hidden"),
                                            html.Div(
                                                className="chat-composer-row",
                                                children=[
                                                    html.Span(
                                                        id="chat-file-input-host",
                                                        className="chat-hidden",
                                                    ),
                                                    html.Button(
                                                        DashIconify(icon="lucide:paperclip", width=17),
                                                        id="chat-btn-attach",
                                                        type="button",
                                                        className="chat-ghost-icon-btn chat-composer-btn",
                                                        title=f"Đính kèm tệp (tối đa {max_mb} MB mỗi tệp)",
                                                        disabled=True,
                                                        **_html_attrs({"aria-label": "Đính kèm tệp"}),
                                                    ),
                                                    html.Div(
                                                        id="chat-input-box-host",
                                                        className="chat-textarea-host",
                                                    ),
                                                    html.Button(
                                                        DashIconify(icon="lucide:send-horizontal", width=16),
                                                        id="chat-btn-send",
                                                        type="button",
                                                        className="chat-send-circle-btn",
                                                        title="Gửi tin nhắn (Enter)",
                                                        disabled=True,
                                                        **_html_attrs({"aria-label": "Gửi tin nhắn"}),
                                                    ),
                                                ],
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                        ],
                    ),
                    # 3. Cột phải — Bảng Thông tin phòng & Thành viên kiểu Telegram / MS Teams (Slide-Over Drawer)
                    html.Aside(
                        id="chat-members-modal",
                        className="chat-info-drawer chat-hidden",
                        children=[
                            html.Div(
                                id="chat-members-modal-content",
                                className="chat-info-drawer-inner",
                                children=[
                                    html.Div(
                                        className="chat-info-drawer-header",
                                        children=[
                                            html.H3("Thông tin hội thoại", className="chat-info-drawer-title"),
                                            html.Button(
                                                DashIconify(icon="lucide:x", width=16),
                                                id="chat-members-close",
                                                type="button",
                                                className="chat-ghost-icon-btn",
                                                title="Đóng bảng thông tin",
                                                **_html_attrs({"aria-label": "Đóng bảng thông tin"}),
                                            ),
                                        ],
                                    ),
                                    html.Div(
                                        className="chat-info-drawer-scroll",
                                        children=[
                                            html.Div(
                                                className="chat-info-profile",
                                                children=[
                                                    html.Div("?", id="chat-info-avatar", className="chat-avatar chat-avatar-lg"),
                                                    html.Div("—", id="chat-info-name", className="chat-info-profile-name"),
                                                    html.Div("—", id="chat-info-sub", className="chat-info-profile-sub"),
                                                ],
                                            ),
                                            html.Div(id="chat-members-error", className="chat-inline-error chat-hidden"),
                                            html.Div(
                                                id="chat-group-settings-section",
                                                className="chat-info-section chat-hidden",
                                                children=[
                                                    html.Div("Thiết lập nhóm", className="chat-info-section-title"),
                                                    html.Label("Tên nhóm", htmlFor="chat-edit-group-name", className="chat-field-label"),
                                                    html.Div(id="chat-edit-group-name-host", className="chat-field-host"),
                                                    html.Label("Mô tả nhóm", htmlFor="chat-edit-group-desc", className="chat-field-label"),
                                                    html.Div(id="chat-edit-group-desc-host", className="chat-field-host"),
                                                    html.Div(
                                                        className="chat-info-btn-row",
                                                        children=[
                                                            html.Button(
                                                                [
                                                                    DashIconify(icon="lucide:check", width=14),
                                                                    html.Span("Lưu thay đổi"),
                                                                ],
                                                                id="chat-btn-save-group",
                                                                type="button",
                                                                className="chat-btn chat-btn-primary chat-btn-grow",
                                                            ),
                                                            html.Button(
                                                                [
                                                                    html.Span(
                                                                        DashIconify(icon="lucide:archive", width=16),
                                                                        id="chat-icon-archive",
                                                                        className="chat-icon-slot",
                                                                    ),
                                                                    html.Span(
                                                                        DashIconify(icon="lucide:archive-restore", width=16),
                                                                        id="chat-icon-unarchive",
                                                                        className="chat-icon-slot chat-hidden",
                                                                    ),
                                                                ],
                                                                id="chat-btn-archive-group",
                                                                type="button",
                                                                className="chat-icon-action-btn chat-icon-action-danger chat-tip",
                                                                title="Lưu trữ nhóm",
                                                                **_html_attrs(
                                                                    {
                                                                        "aria-label": "Lưu trữ nhóm",
                                                                        "data-tooltip": "Lưu trữ nhóm",
                                                                    }
                                                                ),
                                                            ),
                                                        ],
                                                    ),
                                                    html.Div("Thêm thành viên mới", className="chat-info-subsection-title"),
                                                    html.Div(
                                                        className="chat-add-member-row",
                                                        children=[
                                                            html.Div(
                                                                id="chat-add-member-select-host",
                                                                className="chat-select-host",
                                                            ),
                                                            html.Button(
                                                                DashIconify(icon="lucide:user-plus", width=16),
                                                                id="chat-btn-add-member",
                                                                type="button",
                                                                className="chat-icon-action-btn chat-icon-action-primary chat-tip",
                                                                title="Thêm thành viên vào nhóm",
                                                                **_html_attrs(
                                                                    {
                                                                        "aria-label": "Thêm thành viên vào nhóm",
                                                                        "data-tooltip": "Thêm thành viên",
                                                                    }
                                                                ),
                                                            ),
                                                        ],
                                                    ),
                                                ],
                                            ),
                                            html.Div(
                                                className="chat-info-section",
                                                children=[
                                                    html.Div(
                                                        className="chat-info-section-head",
                                                        children=[
                                                            html.Span("Thành viên", className="chat-info-section-title"),
                                                            html.Span("0", id="chat-members-count-pill", className="chat-count-pill"),
                                                        ],
                                                    ),
                                                    html.Div(id="chat-members-list", className="chat-drawer-members-list"),
                                                ],
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                        ],
                    ),
                ],
            ),
            # Modal tạo cuộc trò chuyện mới (1–1 hoặc Nhóm — thoáng rộng kiểu Telegram/Teams)
            html.Div(
                id="chat-new-room-modal",
                className="chat-modal-backdrop chat-hidden",
                children=[
                    html.Div(
                        id="chat-new-room-modal-content",
                        className="chat-modal-dialog",
                        children=[
                            html.Div(
                                className="chat-modal-header",
                                children=[
                                    html.Div(
                                        className="chat-modal-header-text",
                                        children=[
                                            html.H3("Cuộc trò chuyện mới", className="chat-modal-title"),
                                            html.Div("Chọn đồng nghiệp để nhắn 1–1 hoặc lập nhóm trao đổi", className="chat-modal-subtitle"),
                                        ],
                                    ),
                                    html.Button(
                                        DashIconify(icon="lucide:x", width=16),
                                        id="chat-new-room-close",
                                        type="button",
                                        className="chat-ghost-icon-btn",
                                        title="Đóng",
                                        **_html_attrs({"aria-label": "Đóng hộp thoại tạo cuộc trò chuyện"}),
                                    ),
                                ],
                            ),
                            html.Div(
                                className="chat-segmented-tabs",
                                children=[
                                    html.Button(
                                        [
                                            DashIconify(icon="lucide:user", width=14),
                                            html.Span("Nhắn trực tiếp 1–1"),
                                        ],
                                        id="chat-tab-direct",
                                        type="button",
                                        className="chat-seg-btn chat-tab-active",
                                    ),
                                    html.Button(
                                        [
                                            DashIconify(icon="lucide:users", width=14),
                                            html.Span("Tạo nhóm mới"),
                                        ],
                                        id="chat-tab-group",
                                        type="button",
                                        className="chat-seg-btn",
                                    ),
                                ],
                            ),
                            html.Div(id="chat-new-room-error", className="chat-inline-error chat-hidden"),
                            html.Div(
                                className="chat-search-pill",
                                children=[
                                    DashIconify(icon="lucide:search", width=14),
                                    html.Div(
                                        id="chat-user-picker-search-host",
                                        className="chat-input-host",
                                    ),
                                ],
                            ),
                            html.Div(
                                id="chat-direct-panel",
                                className="chat-modal-panel",
                                children=[
                                    html.Div(id="chat-direct-user-list", className="chat-user-list"),
                                ],
                            ),
                            html.Div(
                                id="chat-group-panel",
                                className="chat-modal-panel chat-hidden",
                                children=[
                                    html.Div(
                                        className="chat-form-grid",
                                        children=[
                                            html.Div(
                                                className="chat-form-group",
                                                children=[
                                                    html.Label("Tên nhóm", htmlFor="chat-group-name-input", className="chat-field-label"),
                                                    html.Div(id="chat-group-name-host", className="chat-field-host"),
                                                ],
                                            ),
                                            html.Div(
                                                className="chat-form-group",
                                                children=[
                                                    html.Label("Mô tả (tùy chọn)", htmlFor="chat-group-desc-input", className="chat-field-label"),
                                                    html.Div(id="chat-group-desc-host", className="chat-field-host"),
                                                ],
                                            ),
                                        ],
                                    ),
                                    html.Div("Chọn thành viên tham gia", className="chat-field-label"),
                                    html.Div(id="chat-group-member-list", className="chat-user-list"),
                                    html.Div(
                                        className="chat-modal-footer",
                                        children=[
                                            html.Button(
                                                [
                                                    DashIconify(icon="lucide:plus", width=14),
                                                    html.Span("Tạo nhóm"),
                                                ],
                                                id="chat-btn-create-group",
                                                type="button",
                                                className="chat-btn chat-btn-primary",
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                        ],
                    )
                ],
            ),
        ],
    )
