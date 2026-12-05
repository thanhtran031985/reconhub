"""Component Menu Xuất danh sách & Modal Gửi qua Email dùng chung cho /templates, /report-models, /report-studio."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

import dash
import dash_mantine_components as dmc
from dash import html
from dash.exceptions import PreventUpdate
from dash_iconify import DashIconify

from app.core.session import get_current_ctx
from app.ui.components.alert_box import alert_box
from app.ui.components.button import button_primary, button_subtle
from app.ui.components.notification import notify_success


def export_list_menu(prefix: str) -> Any:
    """Dựng Menu 'Xuất danh sách' (Excel, Word, PDF, Gửi qua Email) với ID `<prefix>-export-*`."""
    return dmc.Menu(
        [
            dmc.MenuTarget(
                button_subtle(
                    "Xuất danh sách",
                    id=f"{prefix}-export-menu-btn",
                    icon="lucide:download",
                    rightSection=DashIconify(icon="lucide:chevron-down", width=12),
                    size="xs",
                )
            ),
            dmc.MenuDropdown(
                [
                    dmc.MenuItem(
                        "Xuất Excel (.xlsx)",
                        id=f"{prefix}-export-excel-btn",
                        leftSection=DashIconify(
                            icon="lucide:file-spreadsheet",
                            width=14,
                            color="var(--ok, #1D6F42)",
                        ),
                    ),
                    dmc.MenuItem(
                        "Xuất Word (.docx)",
                        id=f"{prefix}-export-word-btn",
                        leftSection=DashIconify(
                            icon="lucide:file-text",
                            width=14,
                            color="var(--info, #185ABD)",
                        ),
                    ),
                    dmc.MenuItem(
                        "Xuất PDF (.pdf)",
                        id=f"{prefix}-export-pdf-btn",
                        leftSection=DashIconify(
                            icon="lucide:file-type-2",
                            width=14,
                            color="var(--crit, #E02424)",
                        ),
                    ),
                    dmc.MenuDivider(),
                    dmc.MenuItem(
                        "Gửi qua Email...",
                        id=f"{prefix}-export-email-btn",
                        leftSection=DashIconify(
                            icon="lucide:mail",
                            width=14,
                            color="var(--primary, #0C8599)",
                        ),
                    ),
                ]
            ),
        ],
        position="bottom-end",
        withArrow=True,
    )


def list_email_modal(
    prefix: str,
    *,
    title: str,
    subject_placeholder: str,
) -> Any:
    """Dựng Modal gửi danh sách qua Email với ID `<prefix>-email-*` chuẩn token."""
    return dmc.Modal(
        id=f"{prefix}-email-modal",
        title=dmc.Text(title, fw=700, size="md"),
        opened=False,
        size="md",
        children=dmc.Stack(
            [
                dmc.Text(
                    "Chọn định dạng tệp đính kèm và nhập danh sách địa chỉ email nhận thư. "
                    "Hệ thống sẽ kết xuất theo đúng bộ lọc hiện tại và gửi thư qua máy chủ SMTP đã cấu hình.",
                    size="sm",
                    c="dimmed",
                ),
                dmc.CheckboxGroup(
                    id=f"{prefix}-email-formats",
                    label="Định dạng tệp đính kèm",
                    description="Chọn ít nhất 1 định dạng",
                    children=dmc.Group(
                        [
                            dmc.Checkbox(label="Excel (.xlsx)", value="XLSX"),
                            dmc.Checkbox(label="Word (.docx)", value="DOCX"),
                            dmc.Checkbox(label="PDF (.pdf)", value="PDF"),
                        ],
                        gap="md",
                    ),
                    value=["XLSX"],
                ),
                dmc.TextInput(
                    id=f"{prefix}-email-recipients",
                    label="Người nhận (To)",
                    placeholder="vd: nguoinhan@company.com, ketoan@company.com",
                    description="Nhiều email cách nhau bằng dấu phẩy",
                    required=True,
                ),
                dmc.TextInput(
                    id=f"{prefix}-email-subject",
                    label="Tiêu đề email",
                    placeholder=subject_placeholder,
                    required=True,
                ),
                dmc.Textarea(
                    id=f"{prefix}-email-notes",
                    label="Lời nhắn kèm theo (tùy chọn)",
                    placeholder="Nhập nội dung ghi chú cho người nhận...",
                    minRows=3,
                ),
                html.Div(
                    [
                        dmc.Group(
                            [
                                DashIconify(icon="lucide:loader-2", width=14, color="var(--primary, #228be6)"),
                                dmc.Text(
                                    "Đang kết xuất tệp và gửi email qua SMTP...",
                                    size="xs",
                                    c="blue",
                                    fw=500,
                                ),
                            ],
                            gap=6,
                            mb=4,
                        ),
                        dmc.Progress(
                            value=100,
                            animated=True,
                            striped=True,
                            color="blue",
                            size="sm",
                            radius="xs",
                        ),
                    ],
                    id=f"{prefix}-email-progress-container",
                    style={"display": "none"},
                ),
                html.Div(id=f"{prefix}-email-alert"),
                dmc.Group(
                    [
                        button_subtle("Hủy", id=f"{prefix}-email-cancel-btn"),
                        button_primary("Gửi email", id=f"{prefix}-email-submit-btn", icon="lucide:send"),
                    ],
                    justify="flex-end",
                    gap="sm",
                    mt="sm",
                ),
            ],
            gap="sm",
        ),
    )


def process_list_email_modal_action(
    *,
    prefix: str,
    default_subject_prefix: str,
    success_entity_label: str,
    recipients_val: str | None,
    formats_val: list[str] | None,
    subject_val: str | None,
    notes_val: str | None,
    send_fn: Callable[[Any, list[str], list[str], str, str], Any],
    get_ctx_fn: Callable[[], Any] = get_current_ctx,
) -> tuple[Any, Any, Any, Any, Any, dict[str, str], bool]:
    """Xử lý mở / hủy / validate / gửi email danh sách dùng chung cho 3 màn hình bảng."""
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered:
        raise PreventUpdate

    trigger_id = ctx_dash.triggered[0]["prop_id"].split(".")[0]

    if trigger_id == f"{prefix}-export-email-btn":
        today_str = datetime.now().strftime("%d/%m/%Y")
        default_subject = f"{default_subject_prefix} — {today_str}"
        return True, default_subject, "", None, dash.no_update, {"display": "none"}, False

    if trigger_id == f"{prefix}-email-cancel-btn":
        return False, dash.no_update, dash.no_update, None, dash.no_update, {"display": "none"}, False

    if trigger_id == f"{prefix}-email-submit-btn":
        ctx = get_ctx_fn()
        if ctx is None:
            return (
                True,
                dash.no_update,
                dash.no_update,
                alert_box("Lỗi xác thực", "Chưa đăng nhập.", tone="crit"),
                dash.no_update,
                {"display": "none"},
                False,
            )

        recipients_raw = (recipients_val or "").strip()
        if not recipients_raw:
            return (
                True,
                dash.no_update,
                dash.no_update,
                alert_box("Thiếu thông tin", "Vui lòng nhập ít nhất một địa chỉ email người nhận.", tone="crit"),
                dash.no_update,
                {"display": "none"},
                False,
            )

        recipients = [r.strip() for r in recipients_raw.split(",") if r.strip()]
        formats = formats_val or []
        if not formats:
            return (
                True,
                dash.no_update,
                dash.no_update,
                alert_box("Thiếu thông tin", "Vui lòng chọn ít nhất một định dạng tệp đính kèm.", tone="crit"),
                dash.no_update,
                {"display": "none"},
                False,
            )

        res = send_fn(
            ctx,
            recipients,
            formats,
            (subject_val or "").strip(),
            (notes_val or "").strip(),
        )
        if not res.ok:
            return (
                True,
                dash.no_update,
                dash.no_update,
                alert_box("Gửi email thất bại", res.message or "Lỗi không xác định khi gửi email.", tone="crit"),
                dash.no_update,
                {"display": "none"},
                False,
            )

        recipients_str = ", ".join(res.data.get("to_emails", [])) if res.data else recipients_raw
        return (
            False,
            dash.no_update,
            dash.no_update,
            None,
            notify_success(f"Đã gửi email {success_entity_label} thành công tới: {recipients_str}"),
            {"display": "none"},
            False,
        )

    raise PreventUpdate
