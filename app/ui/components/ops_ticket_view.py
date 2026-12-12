"""Component dùng chung hiển thị Phiếu sự cố & Luồng Bug/Giao việc (Tasks 1004–1007)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Literal, cast

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, dcc, html
from dash_iconify import DashIconify

from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.core.time import utc_now_naive
from app.engine.bug_workflow import IMMUTABLE_STATUSES, allowed_next_statuses, parse_date_opt, today_vn
from app.schemas.ops_incident import (
    VALID_TICKET_KINDS,
    VALID_TICKET_PRIORITIES,
    VALID_TICKET_STATUSES,
    OpsApproverTransferDTO,
    OpsChecklistItemDTO,
    OpsChecklistToggleDTO,
    OpsCommentUpdateDTO,
    OpsExtensionRequestDTO,
    OpsExtensionReviewDTO,
    OpsSupportTicketCreateDTO,
    OpsSupportTicketFilterDTO,
    OpsTicketCommentDTO,
    OpsTicketTransitionDTO,
    TicketKindLit,
    TicketPriorityLit,
    TicketStatusLit,
)
from app.services.ops_incident import (
    COMMENT_EDIT_WINDOW_MINUTES,
    add_checklist_item,
    add_ticket_comment,
    create_assigned_bug_or_task,
    delete_checklist_item,
    edit_ticket_comment,
    get_bug_calendar_month,
    get_bug_report_summary,
    get_support_ticket_detail,
    list_support_tickets,
    request_due_extension,
    review_due_extension,
    soft_delete_ticket_comment,
    toggle_checklist_item,
    transfer_ticket_approver,
    transition_support_ticket,
)
from app.services.perm import is_admin as _is_admin
from app.ui.components.empty_state import empty_state
from app.ui.components.error_state import error_state
from app.ui.components.kpi_card import kpi_card
from app.ui.components.notification import toast_error, toast_success
from app.ui.components.semantic_visuals import render_semantic_visual
from app.ui.formatters import format_bytes, format_short_dt

PRIORITY_META: dict[str, tuple[str, str, str]] = {
    "P1": ("P1 · Khẩn cấp", "red", "lucide:flame"),
    "P2": ("P2 · Cao", "orange", "lucide:alert-triangle"),
    "P3": ("P3 · Trung bình", "blue", "lucide:minus-circle"),
    "P4": ("P4 · Thấp", "gray", "lucide:arrow-down-circle"),
}

STATUS_META: dict[str, tuple[str, str, str]] = {
    "NEW": ("Mới tiếp nhận", "gray", "lucide:inbox"),
    "TRIAGED": ("Đã phân loại", "blue", "lucide:tags"),
    "IN_PROGRESS": ("Đang xử lý", "orange", "lucide:loader"),
    "BLOCKED": ("Bị chặn", "red", "lucide:ban"),
    "PENDING_APPROVAL": ("Chờ duyệt", "indigo", "lucide:clock"),
    "FIXED": ("Đã sửa", "teal", "lucide:wrench"),
    "VERIFIED": ("Đã kiểm tra", "green", "lucide:check-circle"),
    "CLOSED": ("Đã đóng", "gray", "lucide:lock"),
    "CANCELLED": ("Đã hủy", "gray", "lucide:x-circle"),
}

SOURCE_LABEL: dict[str, str] = {
    "USER_REPORT": "Người dùng báo lỗi",
    "FROM_EVENT_LOG": "Từ nhật ký hệ thống",
}

KIND_META: dict[str, tuple[str, str, str]] = {
    "BUG": ("Bug", "red", "lucide:bug"),
    "TASK": ("Công việc", "violet", "lucide:check-square"),
}

_EVENT_LABEL_VI: dict[str, str] = {
    "TICKET_CREATED": "Tạo phiếu mới",
    "TICKET_UPDATED": "Cập nhật thông tin",
    "TRIAGE_UPDATED": "Phân công & xử lý",
    "STATUS_CHANGED": "Chuyển trạng thái",
    "APPROVAL_VOIDED_ON_EDIT": "Tự mở lại do sửa phạm vi",
    "CHECKLIST_ADDED": "Thêm mục checklist",
    "CHECKLIST_TOGGLED": "Cập nhật checklist",
    "CHECKLIST_DELETED": "Xóa mục checklist",
    "COLLABORATORS_UPDATED": "Cập nhật người phối hợp",
    "EXTENSION_REQUESTED": "Xin gia hạn deadline",
    "EXTENSION_APPROVED": "Chấp thuận gia hạn",
    "EXTENSION_REJECTED": "Từ chối gia hạn",
    "APPROVER_TRANSFERRED": "Chuyển người duyệt",
    "COMMENT_EDITED": "Chỉnh sửa bình luận",
}

_STEP_ORDER: tuple[str, ...] = ("NEW", "TRIAGED", "IN_PROGRESS", "PENDING_APPROVAL", "VERIFIED", "CLOSED")


def meta_badge(text: str, color: str, icon: str) -> dmc.Badge:
    return dmc.Badge(
        text,
        color=color,
        variant="light",
        size="sm",
        leftSection=DashIconify(icon=icon, width=12),
    )


def render_status_stepper(status: str) -> dmc.Box:
    """Hiển thị thanh tiến độ trực quan theo trạng thái hiện tại."""
    st = str(status or "NEW").upper()
    if st == "FIXED":
        active_idx = 3
    elif st == "BLOCKED":
        active_idx = 2
    elif st in _STEP_ORDER:
        active_idx = _STEP_ORDER.index(st)
    else:
        active_idx = 0
    if st == "CLOSED":
        active_idx = len(_STEP_ORDER)
    steps = [
        dmc.StepperStep(label="Tiếp nhận", description="Mới gửi"),
        dmc.StepperStep(label="Phân loại", description="Chia team"),
        dmc.StepperStep(label="Đang xử lý", description="Kỹ thuật sửa"),
        dmc.StepperStep(label="Nghiệm thu", description="Chờ duyệt"),
        dmc.StepperStep(label="Hoàn tất", description="Xác nhận OK"),
    ]
    return dmc.Box(
        dmc.Stack(
            [
                dmc.Group(
                    [
                        dmc.Text("Tiến độ xử lý", size="xs", fw=600, c="dimmed"),
                        meta_badge(*STATUS_META.get(st, (st, "gray", "lucide:circle"))),
                    ],
                    justify="space-between",
                ),
                dmc.Stepper(
                    children=steps,
                    active=active_idx,
                    size="xs",
                    allowNextStepsSelect=False,
                ),
            ],
            gap="xs",
        ),
        className="ops-stepper-wrap",
    )


def _parse_int_opt(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    s = str(raw).strip()
    return int(s) if s.isdigit() else None


def _can_edit_comment(cmt: dict[str, Any], *, current_username: str, is_mutable: bool, now: datetime) -> bool:
    if not is_mutable or str(cmt.get("author_username") or "") != current_username:
        return False
    raw_at = cmt.get("created_at")
    if not raw_at:
        return False
    try:
        dt = datetime.fromisoformat(str(raw_at))
    except ValueError:
        return False
    return (now - dt) <= timedelta(minutes=COMMENT_EDIT_WINDOW_MINUTES)


def render_tickets_master_list(
    ctx: Ctx | None,
    *,
    team_code: str | None,
    status: str | None,
    source: str | None,
    search: str | None,
    selected_id: int | None,
    only_mine: bool = False,
    view_mode: str | None = None,
    ticket_kind: str | None = None,
    due_scope: str | None = None,
    row_type: str = "ops-tkt-row",
    retry_id: str = "ops-tkt-refresh-btn",
    empty_title: str = "Chưa có phiếu báo lỗi nào",
    empty_description: str = "Dùng nút Báo lỗi trên thanh tiêu đề hoặc Tạo mới để gửi yêu cầu.",
) -> tuple[Any, dict[str, Any]]:
    """Dựng danh sách phiếu dùng chung cho /ops-incidents, /my-incidents và các view điều phối."""
    if ctx is None:
        return empty_state("Chưa đăng nhập", "Vui lòng đăng nhập để xem phản hồi lỗi."), {"count": 0}

    kind_lit: TicketKindLit | None = (
        cast(TicketKindLit, ticket_kind) if ticket_kind in VALID_TICKET_KINDS else None
    )
    dto = OpsSupportTicketFilterDTO(
        team_code=team_code or None,
        status=status or None,
        source=source or None,
        ticket_kind=kind_lit,
        view_mode=view_mode or None,
        due_scope=due_scope or None,
        search=(search or "").strip() or None,
        page=1,
        page_size=100,
        tree_mode=True,
    )
    res = list_support_tickets(ctx, dto, only_mine=only_mine)
    if not res.ok or not isinstance(res.data, dict):
        return error_state("Không tải được danh sách phiếu", res.message, retry_id=retry_id), {"count": 0}

    items = list(res.data.get("items") or [])
    if not items:
        return (
            empty_state(empty_title, empty_description, icon="lucide:life-buoy"),
            {"count": 0, "first_id": None, "visible_ids": []},
        )

    rows: list[Any] = []
    for item in items:
        tid = int(item["id"])
        is_sel = selected_id is not None and tid == int(selected_id)
        prio = str(item.get("priority") or "P3")
        st = str(item.get("status") or "NEW")
        kind = str(item.get("ticket_kind") or "BUG")
        p_label, p_color, p_icon = PRIORITY_META.get(prio, (prio, "gray", "lucide:circle"))
        s_label, s_color, s_icon = STATUS_META.get(st, (st, "gray", "lucide:circle"))

        sub_meta: list[Any] = [
            dmc.Text(item.get("ticket_code") or f"INC-{tid}", size="xs", fw=600, className="rh-code"),
            meta_badge(p_label, p_color, p_icon),
            meta_badge(s_label, s_color, s_icon),
        ]
        if kind == "TASK":
            sub_meta.append(meta_badge(*KIND_META["TASK"]))
        if item.get("team_code"):
            sub_meta.append(dmc.Badge(f"Team {item['team_code']}", size="xs", variant="outline", color="blue"))
        if item.get("is_overdue"):
            sub_meta.append(meta_badge("Quá hạn", "red", "lucide:alarm-clock"))

        footer_parts = [f"Gửi: {item.get('reporter_username') or '—'}"]
        if item.get("assignee_username"):
            footer_parts.append(f"Xử lý: {item['assignee_username']}")
        if item.get("approver_username"):
            footer_parts.append(f"Duyệt: {item['approver_username']}")
        if item.get("due_date"):
            footer_parts.append(f"Hạn: {item['due_date']}")
        if int(item.get("checklist_total") or 0) > 0:
            footer_parts.append(f"Checklist {item.get('checklist_done', 0)}/{item['checklist_total']}")
        if int(item.get("subtask_total") or 0) > 0:
            footer_parts.append(f"Con {item.get('subtask_done', 0)}/{item['subtask_total']}")
        if int(item.get("comment_count") or 0) > 0:
            footer_parts.append(f"{item['comment_count']} trao đổi")
        footer_parts.append(format_short_dt(item.get("updated_at")))

        depth = int(item.get("tree_depth") or 0)
        is_child = depth > 0
        title_text = f"↳ {item.get('title') or '(Không có tiêu đề)'}" if is_child else (item.get("title") or "(Không có tiêu đề)")
        row_style = {"marginLeft": f"{min(depth, 4) * 14}px", "width": f"calc(100% - {min(depth, 4) * 14}px)"} if is_child else None

        rows.append(
            html.Button(
                dmc.Stack(
                    [
                        dmc.Group(sub_meta, gap="xs", wrap="wrap"),
                        dmc.Text(title_text, size="sm", fw=600, lineClamp=2),
                        dmc.Text(" · ".join(footer_parts), size="xs", c="dimmed"),
                    ],
                    gap=4,
                ),
                id={"type": row_type, "index": tid},
                n_clicks=0,
                style=row_style,
                className=f"ops-list-item{' is-selected' if is_sel else ''}{' is-child' if is_child else ''}",
            )
        )

    visible_ids = [int(item["id"]) for item in items]
    return html.Div(rows), {"count": len(items), "first_id": visible_ids[0], "visible_ids": visible_ids}


def render_ticket_chat_thread(
    *,
    comments: list[dict[str, Any]],
    current_username: str,
    ticket_id: int,
    input_type: str,
    send_btn_type: str,
    action_prefix: str = "ops-tkt",
    is_mutable: bool = True,
) -> dmc.Stack:
    """Khung Chat trao đổi dạng hội thoại đầy đủ (reply, upload file/ảnh, sửa/xóa, Enter gửi)."""
    now = utc_now_naive()
    cmt_by_id = {int(c["id"]): c for c in comments}
    if comments:
        bubbles: list[Any] = []
        for c in comments:
            cid = int(c["id"])
            author = str(c.get("author_username") or "")
            is_mine = author == current_username
            is_del = bool(c.get("is_deleted"))
            can_edit = (not is_del) and _can_edit_comment(c, current_username=current_username, is_mutable=is_mutable, now=now)
            header_right: list[Any] = [dmc.Text(format_short_dt(c.get("created_at")), size="xs", c="dimmed")]
            if is_mutable and not is_del:
                header_right.append(
                    dmc.ActionIcon(
                        DashIconify(icon="lucide:reply", width=12),
                        id={"type": f"{action_prefix}-cmt-reply-open", "index": f"{ticket_id}|{cid}|{author}"},
                        size="xs",
                        variant="subtle",
                        color="blue",
                        **{"aria-label": "Trả lời tin nhắn"},
                    )
                )
            if can_edit:
                header_right.append(
                    dmc.ActionIcon(
                        DashIconify(icon="lucide:pencil", width=12),
                        id={"type": f"{action_prefix}-cmt-edit-open", "index": cid},
                        size="xs",
                        variant="subtle",
                        color="blue",
                        **{"aria-label": "Sửa bình luận"},
                    )
                )
            if is_mutable and not is_del and is_mine:
                header_right.append(
                    dmc.ActionIcon(
                        DashIconify(icon="lucide:trash-2", width=12),
                        id={"type": f"{action_prefix}-cmt-del-btn", "index": cid},
                        size="xs",
                        variant="subtle",
                        color="red",
                        **{"aria-label": "Thu hồi tin nhắn"},
                    )
                )

            msg_blocks: list[Any] = [
                dmc.Group(
                    [
                        dmc.Text(
                            "Bạn" if is_mine else f"{author} (Team hỗ trợ)",
                            size="xs",
                            fw=600,
                            c="blue" if is_mine else "dimmed",
                        ),
                        dmc.Group(header_right, gap=4),
                    ],
                    justify="space-between",
                    gap="sm",
                )
            ]
            rep_id = c.get("reply_to_comment_id")
            if rep_id is not None and int(rep_id) in cmt_by_id:
                orig = cmt_by_id[int(rep_id)]
                msg_blocks.append(
                    html.Div(
                        f"Trả lời @{orig.get('author_username')}: {str(orig.get('body') or '')[:90]}",
                        className="ops-chat-reply-quote",
                    )
                )
            del_props: dict[str, Any] = {"c": "dimmed", "fs": "italic"} if is_del else {}
            msg_blocks.append(
                dmc.Text(
                    str(c.get("body") or ""),
                    size="sm",
                    style={"whiteSpace": "pre-wrap"},
                    **del_props,
                )
            )
            att = c.get("attachment")
            if isinstance(att, dict) and not is_del:
                mime = str(att.get("mime_type") or "")
                if mime.startswith("image/"):
                    msg_blocks.append(
                        html.Button(
                            html.Img(
                                src=str(att.get("preview_url") or ""),
                                className="ops-thumb-img",
                                alt=str(att.get("file_name") or "Ảnh"),
                            ),
                            id={"type": f"{action_prefix}-att-thumb" if action_prefix == "my-inc" else "ops-att-thumb", "index": int(att["id"])},
                            n_clicks=0,
                            className="ops-thumb-btn",
                        )
                    )
                else:
                    msg_blocks.append(
                        html.A(
                            [DashIconify(icon="lucide:paperclip", width=13), str(att.get("file_name") or "Tệp đính kèm")],
                            href=str(att.get("download_url") or "#"),
                            target="_blank",
                            className="ops-chat-att-link",
                        )
                    )

            bubbles.append(
                html.Div(
                    dmc.Stack(msg_blocks, gap=4),
                    className=f"ops-chat-msg {'ops-chat-msg-mine' if is_mine else 'ops-chat-msg-team'}",
                )
            )
        thread_box: Any = html.Div(bubbles, className="ops-chat-thread")
    else:
        thread_box = html.Div(
            dmc.Text(
                "Chưa có tin nhắn trao đổi nào. Nhắn tin hoặc đính kèm tệp trực tiếp bên dưới.",
                size="xs",
                c="dimmed",
            ),
            className="ops-chat-thread",
        )

    composer: Any = (
        dmc.Stack(
            [
                dcc.Store(id={"type": f"{action_prefix}-chat-reply-store", "index": ticket_id}, data=None),
                html.Div(id={"type": f"{action_prefix}-chat-reply-banner", "index": ticket_id}),
                dcc.Loading(
                    html.Div(
                        [
                            dcc.Upload(
                                id={"type": f"{action_prefix}-chat-upload", "index": ticket_id},
                                children=dmc.Tooltip(
                                    dmc.ActionIcon(
                                        DashIconify(icon="lucide:paperclip", width=16),
                                        variant="subtle",
                                        color="blue",
                                        radius="xl",
                                        size="md",
                                        **{"aria-label": "Đính kèm tệp / ảnh"},
                                    ),
                                    label="Đính kèm ảnh hoặc tài liệu",
                                ),
                                multiple=False,
                            ),
                            dmc.Textarea(
                                id={"type": input_type, "index": ticket_id},
                                placeholder="Nhập tin nhắn (Enter gửi, Shift+Enter xuống dòng)...",
                                variant="unstyled",
                                minRows=1,
                                maxRows=3,
                                autosize=True,
                                className="ops-chat-enter-input",
                                style={"flex": 1},
                            ),
                            dmc.Tooltip(
                                dmc.ActionIcon(
                                    DashIconify(icon="lucide:send", width=16),
                                    id={"type": send_btn_type, "index": ticket_id},
                                    variant="filled",
                                    color="blue",
                                    radius="xl",
                                    size="lg",
                                    className="ops-chat-send-btn",
                                    **{"aria-label": "Gửi tin nhắn"},
                                ),
                                label="Gửi tin nhắn",
                            ),
                        ],
                        className="ops-composer-bar",
                    ),
                    type="dot",
                ),
            ],
            gap=4,
        )
        if is_mutable
        else dmc.Text("Phiếu đã hoàn tất/đóng/hủy nên chức năng nhắn mới đã khóa.", size="xs", c="dimmed")
    )

    return dmc.Stack(
        [
            dmc.Group(
                [
                    DashIconify(icon="lucide:messages-square", width=15),
                    dmc.Text(f"Chat trao đổi xử lý ({len(comments)})", size="xs", fw=600, c="dimmed"),
                ],
                gap="xs",
            ),
            thread_box,
            composer,
        ],
        gap="xs",
    )


def _render_action_toolbar(
    ctx: Ctx,
    ticket: dict[str, Any],
    *,
    pfx: str,
) -> Any:
    tid = int(ticket["id"])
    st = str(ticket.get("status") or "NEW").upper()
    kind = str(ticket.get("ticket_kind") or "BUG").upper()
    is_adm_bug = _is_admin(ctx) and kind == "BUG"
    is_creator = str(ticket.get("reporter_username") or "") == ctx.username
    assignee_uid = ticket.get("assignee_user_id")
    approver_uid = ticket.get("approver_user_id")
    is_assignee = assignee_uid is not None and int(assignee_uid) == ctx.user_id
    is_approver = approver_uid is not None and int(approver_uid) == ctx.user_id
    is_collab = any(int(c.get("user_id") or -1) == ctx.user_id for c in (ticket.get("collaborators") or []))
    is_mutable = st not in IMMUTABLE_STATUSES

    buttons: list[Any] = []
    if st in ("NEW", "TRIAGED") and (is_assignee or is_collab or is_creator or is_adm_bug):
        buttons.append(
            dmc.Button(
                "Bắt đầu xử lý",
                id={"type": f"{pfx}-act-start", "index": tid},
                size="xs",
                variant="filled",
                color="blue",
                leftSection=DashIconify(icon="lucide:play", width=13),
            )
        )
    if st in ("IN_PROGRESS", "BLOCKED", "FIXED") and (is_assignee or is_collab or is_creator or is_adm_bug):
        if st == "BLOCKED":
            buttons.append(
                dmc.Button(
                    "Tiếp tục xử lý",
                    id={"type": f"{pfx}-act-resume", "index": tid},
                    size="xs",
                    variant="filled",
                    color="blue",
                    leftSection=DashIconify(icon="lucide:rotate-cw", width=13),
                )
            )
        if approver_uid is not None and not is_approver:
            buttons.append(
                dmc.Button(
                    "Gửi nghiệm thu",
                    id={"type": f"{pfx}-act-submit", "index": tid},
                    size="xs",
                    variant="filled",
                    color="indigo",
                    leftSection=DashIconify(icon="lucide:send", width=13),
                )
            )
        if st == "IN_PROGRESS" and approver_uid is not None and assignee_uid is not None and approver_uid == assignee_uid and is_assignee:
            buttons.append(
                dmc.Button(
                    "Hoàn tất",
                    id={"type": f"{pfx}-act-self-complete", "index": tid},
                    size="xs",
                    variant="filled",
                    color="green",
                    leftSection=DashIconify(icon="lucide:check-circle", width=13),
                )
            )
    if st in ("NEW", "TRIAGED", "IN_PROGRESS") and (is_assignee or is_collab or is_creator or is_adm_bug):
        buttons.append(
            dmc.Button(
                "Báo vướng mắc",
                id={"type": f"{pfx}-act-open-block", "index": tid},
                size="xs",
                variant="light",
                color="red",
                leftSection=DashIconify(icon="lucide:ban", width=13),
            )
        )
    if st == "PENDING_APPROVAL" and (is_approver or is_adm_bug) and not is_assignee:
        buttons.extend(
            [
                dmc.Button(
                    "Phê duyệt hoàn thành",
                    id={"type": f"{pfx}-act-approve", "index": tid},
                    size="xs",
                    variant="filled",
                    color="green",
                    leftSection=DashIconify(icon="lucide:check-circle", width=13),
                ),
                dmc.Button(
                    "Trả lại xử lý",
                    id={"type": f"{pfx}-act-open-reject", "index": tid},
                    size="xs",
                    variant="light",
                    color="orange",
                    leftSection=DashIconify(icon="lucide:undo-2", width=13),
                ),
            ]
        )
    if st == "VERIFIED" and (is_creator or is_approver or is_adm_bug):
        buttons.append(
            dmc.Button(
                "Đóng phiếu",
                id={"type": f"{pfx}-act-close", "index": tid},
                size="xs",
                variant="light",
                color="gray",
                leftSection=DashIconify(icon="lucide:lock", width=13),
            )
        )
    if (
        is_mutable
        and ticket.get("due_date")
        and approver_uid is not None
        and (is_assignee or is_collab or is_creator)
        and not is_approver
        and int(ticket.get("pending_extension_count") or 0) == 0
    ):
        buttons.append(
            dmc.Button(
                "Xin gia hạn",
                id={"type": f"{pfx}-act-open-ext", "index": tid},
                size="xs",
                variant="light",
                color="blue",
                leftSection=DashIconify(icon="lucide:calendar-plus", width=13),
            )
        )
    if is_mutable and _is_admin(ctx):
        buttons.append(
            dmc.Button(
                "Chuyển người duyệt",
                id={"type": f"{pfx}-act-open-transfer", "index": tid},
                size="xs",
                variant="subtle",
                color="indigo",
                leftSection=DashIconify(icon="lucide:user-check", width=13),
            )
        )
    if is_mutable and (is_creator or is_approver or is_adm_bug):
        buttons.append(
            dmc.Button(
                "Hủy phiếu",
                id={"type": f"{pfx}-act-open-cancel", "index": tid},
                size="xs",
                variant="subtle",
                color="red",
                leftSection=DashIconify(icon="lucide:x-circle", width=13),
            )
        )

    has_active_children = any(
        str(s.get("status") or "").upper() != "CANCELLED"
        for s in (ticket.get("subtasks") or [])
    )
    progress_controls: Any = None
    if st in ("IN_PROGRESS", "BLOCKED") and (is_assignee or is_collab or is_creator or is_adm_bug):
        pct_val = int(ticket.get("progress_pct") or 0)
        if has_active_children:
            progress_controls = dmc.Group(
                [
                    dmc.Slider(
                        id={"type": f"{pfx}-act-progress-val", "index": tid},
                        value=pct_val,
                        min=0,
                        max=100,
                        step=5,
                        disabled=True,
                        size="xs",
                        w=150,
                    ),
                    dmc.Text(f"Tự tính từ việc con ({pct_val}%)", size="xs", c="dimmed"),
                ],
                gap="xs",
                align="center",
            )
        else:
            progress_controls = dmc.Group(
                [
                    dmc.Slider(
                        id={"type": f"{pfx}-act-progress-val", "index": tid},
                        value=pct_val,
                        min=0,
                        max=100,
                        step=5,
                        size="xs",
                        w=160,
                        marks=[{"value": 0, "label": "0%"}, {"value": 50, "label": "50%"}, {"value": 100, "label": "100%"}],
                    ),
                    dmc.Button(
                        "Lưu %",
                        id={"type": f"{pfx}-act-progress-btn", "index": tid},
                        size="xs",
                        variant="light",
                    ),
                ],
                gap="xs",
                align="center",
            )

    if not buttons and progress_controls is None:
        return None
    return dmc.Box(
        dmc.Group(
            [
                dmc.Group(buttons, gap="xs", wrap="wrap"),
                progress_controls,
            ],
            justify="space-between",
            align="center",
            wrap="wrap",
            gap="xs",
        ),
        className="ops-action-bar",
    )


def render_ticket_detail_card(
    ctx: Ctx | None,
    ticket_id: int | None,
    *,
    teams: list[dict[str, str]],
    users: list[dict[str, Any]],
    allow_admin_triage: bool,
    thumb_type: str = "ops-att-thumb",
    cmt_input_type: str = "ops-tkt-cmt-input",
    cmt_btn_type: str = "ops-tkt-cmt-btn",
    action_prefix: str | None = None,
    active_tab: str = "overview",
) -> Any:
    """Chi tiết phiếu 4 Tab dùng chung cho Admin (/ops-incidents) và Workspace (/my-incidents)."""
    if ctx is None:
        return empty_state("Chưa đăng nhập", "Vui lòng đăng nhập lại.")
    if not ticket_id:
        return dmc.Box(
            empty_state(
                "Chọn một phiếu để xem chi tiết",
                "Chọn phiếu ở cột bên trái để theo dõi tiến độ xử lý, checklist, công việc con và chat trao đổi.",
                icon="lucide:mouse-pointer-click",
            ),
            p="md",
        )

    res = get_support_ticket_detail(ctx, int(ticket_id))
    if not res.ok or not isinstance(res.data, dict):
        return dmc.Box(error_state("Không mở được phiếu sự cố", res.message), p="md")

    t = res.data
    tid = int(t["id"])
    pfx = action_prefix or ("my-inc" if str(cmt_btn_type).startswith("my-inc") else "ops-tkt")
    prio = str(t.get("priority") or "P3")
    st = str(t.get("status") or "NEW")
    kind = str(t.get("ticket_kind") or "BUG")
    is_mutable = st.upper() not in IMMUTABLE_STATUSES
    p_label, p_color, p_icon = PRIORITY_META.get(prio, (prio, "gray", "lucide:circle"))
    s_label, s_color, s_icon = STATUS_META.get(st, (st, "gray", "lucide:circle"))
    k_label, k_color, k_icon = KIND_META.get(kind, (kind, "gray", "lucide:tag"))

    ctx_badges: list[Any] = [
        meta_badge(k_label, k_color, k_icon),
        meta_badge(p_label, p_color, p_icon),
        meta_badge(s_label, s_color, s_icon),
        dmc.Badge(SOURCE_LABEL.get(str(t.get("source")), str(t.get("source"))), variant="light", color="gray", size="sm"),
    ]
    if t.get("is_overdue"):
        ctx_badges.append(meta_badge("Quá hạn", "red", "lucide:alarm-clock"))
    elif t.get("is_due_soon"):
        ctx_badges.append(meta_badge("Sắp đến hạn", "orange", "lucide:clock"))
    if t.get("page_path"):
        ctx_badges.append(dmc.Badge(f"Trang: {t['page_path']}", variant="light", color="blue", size="sm"))
    if t.get("request_id"):
        ctx_badges.append(
            dmc.Badge(f"Mã tham chiếu: {t['request_id']}", variant="light", color="red", size="sm", className="rh-code")
        )

    team_label_map = {str(tm["code"]): str(tm["label"]) for tm in teams}
    team_display = (
        f"{t['team_code']} — {team_label_map.get(str(t['team_code']), str(t['team_code']))}"
        if t.get("team_code")
        else "Chờ phân team"
    )
    assignee_display = (
        f"{t.get('assignee_full_name') or t.get('assignee_username')} (@{t.get('assignee_username')})"
        if t.get("assignee_username")
        else "Chưa gán người phụ trách"
    )
    approver_display = (
        f"{t.get('approver_full_name') or t.get('approver_username')} (@{t.get('approver_username')})"
        if t.get("approver_username")
        else "Chưa gán người duyệt"
    )
    collabs = list(t.get("collaborators") or [])
    collab_display = ", ".join(str(c.get("username") or "") for c in collabs) if collabs else "Không có"

    parent_t = t.get("parent_ticket")
    parent_crumb = (
        dmc.Button(
            f"Thuộc công việc cha: {parent_t['ticket_code']} · {parent_t['title']}",
            id={"type": f"{pfx}-open-subtask-btn", "index": int(parent_t["id"])},
            size="xs",
            variant="subtle",
            leftSection=DashIconify(icon="lucide:corner-left-up", width=13),
        )
        if isinstance(parent_t, dict)
        else None
    )

    progress_pct = int(t.get("progress_pct") or 0)
    due_line_parts: list[str] = []
    if t.get("start_date"):
        due_line_parts.append(f"Bắt đầu: {t['start_date']}")
    if t.get("due_date"):
        due_line_parts.append(f"Hạn xử lý: {t['due_date']}")
    if t.get("original_due_date") and t.get("original_due_date") != t.get("due_date"):
        due_line_parts.append(f"Hạn gốc: {t['original_due_date']}")
    due_summary = " · ".join(due_line_parts) if due_line_parts else "Chưa đặt hạn xử lý"

    # Tab 1: Tổng quan & Chat
    overview_sections: list[Any] = [
        render_status_stepper(st),
        dmc.Paper(
            dmc.Stack(
                [
                    dmc.Group(
                        [
                            dmc.Text(f"Tiến độ thực hiện: {progress_pct}%", size="xs", fw=600),
                            dmc.Text(due_summary, size="xs", c="red" if t.get("is_overdue") else "dimmed"),
                        ],
                        justify="space-between",
                    ),
                    dmc.Progress(value=progress_pct, size="sm", radius="xl", color="green" if progress_pct == 100 else "blue"),
                    dmc.SimpleGrid(
                        cols={"base": 1, "sm": 3},
                        spacing="xs",
                        children=[
                            dmc.Text(f"Người xử lý: {assignee_display}", size="xs"),
                            dmc.Text(f"Người duyệt: {approver_display}", size="xs"),
                            dmc.Text(f"Phối hợp: {collab_display}", size="xs"),
                        ],
                    ),
                ],
                gap="xs",
            ),
            withBorder=True,
            p="sm",
            radius="sm",
            bg="var(--surface)",
        ),
    ]

    # Thẻ Yêu cầu gia hạn đang chờ duyệt (hiển thị cho Approver hoặc Admin BUG không phải assignee)
    ext_reqs = list(t.get("extension_requests") or [])
    pending_exts = [er for er in ext_reqs if str(er.get("status") or "") == "PENDING"]
    is_adm_bug = _is_admin(ctx) and kind.upper() == "BUG"
    is_approver = t.get("approver_user_id") is not None and int(t["approver_user_id"]) == ctx.user_id
    is_assignee = t.get("assignee_user_id") is not None and int(t["assignee_user_id"]) == ctx.user_id
    for er in pending_exts:
        er_id = int(er["id"])
        can_review_ext = (
            (is_approver or is_adm_bug)
            and not is_assignee
            and int(er["requester_user_id"]) != ctx.user_id
        )
        ext_actions = (
            dmc.Group(
                [
                    dmc.Button(
                        "Duyệt gia hạn",
                        id={"type": f"{pfx}-ext-approve-btn", "index": er_id},
                        size="xs",
                        color="green",
                        leftSection=DashIconify(icon="lucide:check", width=13),
                    ),
                    dmc.Button(
                        "Từ chối gia hạn",
                        id={"type": f"{pfx}-ext-open-reject-btn", "index": er_id},
                        size="xs",
                        variant="light",
                        color="red",
                        leftSection=DashIconify(icon="lucide:x", width=13),
                    ),
                ],
                gap="xs",
            )
            if can_review_ext
            else meta_badge("Đang chờ người duyệt", "indigo", "lucide:clock")
        )
        overview_sections.append(
            dmc.Paper(
                dmc.Group(
                    [
                        dmc.Stack(
                            [
                                dmc.Text(
                                    f"Yêu cầu gia hạn từ {er.get('requester_username')}: {er.get('old_due_date')} -> {er.get('requested_due_date')}",
                                    size="xs",
                                    fw=600,
                                ),
                                dmc.Text(f"Lý do: {er.get('reason')}", size="xs", c="dimmed"),
                            ],
                            gap=2,
                        ),
                        ext_actions,
                    ],
                    justify="space-between",
                    align="center",
                    wrap="wrap",
                    gap="xs",
                ),
                withBorder=True,
                p="sm",
                radius="sm",
                bg="var(--surface)",
            )
        )

    extra_notes: list[Any] = []
    if t.get("blocked_reason"):
        extra_notes.append(dmc.Text(f"Lý do vướng mắc: {t['blocked_reason']}", size="xs", c="red", fw=500))
    if t.get("reject_note"):
        extra_notes.append(dmc.Text(f"Ghi chú trả lại: {t['reject_note']}", size="xs", c="orange", fw=500))
    if t.get("cancel_reason"):
        extra_notes.append(dmc.Text(f"Lý do hủy phiếu: {t['cancel_reason']}", size="xs", c="dimmed", fw=500))

    overview_sections.append(
        dmc.Paper(
            dmc.Stack(
                [
                    dmc.Text("Mô tả chi tiết", size="xs", fw=600, c="dimmed"),
                    dmc.Text(t.get("description") or "", size="sm", style={"whiteSpace": "pre-wrap"}),
                    *extra_notes,
                    dmc.Text(f"Ngữ cảnh trình duyệt: {t['browser_info']}", size="xs", c="dimmed")
                    if (allow_admin_triage and t.get("browser_info"))
                    else None,
                ],
                gap="xs",
            ),
            withBorder=True,
            p="sm",
            radius="sm",
            bg="var(--surface)",
        )
    )

    attachments = list(t.get("attachments") or [])
    if attachments:
        thumb_cards = [
            html.Button(
                [
                    html.Img(src=att["preview_url"], alt=att["file_name"], className="ops-thumb-img"),
                    dmc.Text(att["file_name"], size="xs", maw=138, truncate="end"),
                    dmc.Text(format_bytes(int(att.get("size_bytes") or 0)), size="xs", c="dimmed"),
                ],
                id={"type": thumb_type, "index": int(att["id"])},
                n_clicks=0,
                className="ops-thumb-btn",
                title="Bấm để phóng to ảnh",
            )
            for att in attachments
        ]
        overview_sections.append(
            dmc.Stack(
                [
                    dmc.Text(f"Ảnh chụp màn hình đính kèm ({len(attachments)})", size="xs", fw=600, c="dimmed"),
                    dmc.Group(thumb_cards, gap="sm", wrap="wrap"),
                ],
                gap="xs",
            )
        )

    if allow_admin_triage:
        team_options = [{"value": tm["code"], "label": f"{tm['code']} — {tm['label']}"} for tm in teams]
        user_options = [{"value": str(u["id"]), "label": f"{u['username']} ({u['full_name']})"} for u in users]
        status_options = [{"value": s, "label": STATUS_META[s][0]} for s in VALID_TICKET_STATUSES]
        prio_options = [{"value": p, "label": PRIORITY_META[p][0]} for p in VALID_TICKET_PRIORITIES]

        overview_sections.append(
            dmc.Paper(
                dmc.Stack(
                    [
                        dmc.Group(
                            [
                                DashIconify(icon="lucide:users-round", width=16),
                                dmc.Text("Phân chia Team xử lý & Kết luận kỹ thuật", size="sm", fw=600),
                            ],
                            gap="xs",
                        ),
                        dmc.SimpleGrid(
                            cols={"base": 1, "sm": 2},
                            spacing="sm",
                            children=[
                                dmc.Select(
                                    id={"type": "ops-triage-team", "index": tid},
                                    label="Team phụ trách",
                                    data=team_options,
                                    value=t.get("team_code"),
                                    clearable=True,
                                    placeholder="Chọn team...",
                                ),
                                dmc.Select(
                                    id={"type": "ops-triage-assignee", "index": tid},
                                    label="Người xử lý",
                                    data=user_options,
                                    value=str(t["assignee_user_id"]) if t.get("assignee_user_id") else None,
                                    clearable=True,
                                    searchable=True,
                                    disabled=not is_mutable,
                                    placeholder="Chọn người nhận...",
                                ),
                                dmc.Select(
                                    id={"type": "ops-triage-approver", "index": tid},
                                    label="Người duyệt nghiệm thu",
                                    data=user_options,
                                    value=str(t["approver_user_id"]) if t.get("approver_user_id") else None,
                                    clearable=True,
                                    searchable=True,
                                    disabled=not is_mutable,
                                    placeholder="Chọn người duyệt...",
                                ),
                                dmc.DateInput(
                                    id={"type": "ops-triage-start", "index": tid},
                                    label="Ngày bắt đầu",
                                    value=str(t.get("start_date") or ""),
                                    valueFormat="YYYY-MM-DD",
                                    clearable=True,
                                    disabled=not is_mutable,
                                ),
                                dmc.DateInput(
                                    id={"type": "ops-triage-due", "index": tid},
                                    label="Hạn xử lý",
                                    value=str(t.get("due_date") or ""),
                                    valueFormat="YYYY-MM-DD",
                                    clearable=True,
                                    disabled=not is_mutable,
                                ),
                                dmc.Select(
                                    id={"type": "ops-triage-status", "index": tid},
                                    label="Trạng thái xử lý",
                                    data=status_options,
                                    value=st,
                                    disabled=not is_mutable,
                                    allowDeselect=False,
                                ),
                                dmc.Select(
                                    id={"type": "ops-triage-prio", "index": tid},
                                    label="Mức ưu tiên",
                                    data=prio_options,
                                    value=prio,
                                    disabled=not is_mutable,
                                    allowDeselect=False,
                                ),
                            ],
                        ),
                        dmc.MultiSelect(
                            id={"type": "ops-triage-collabs", "index": tid},
                            label="Người phối hợp",
                            data=user_options,
                            value=[str(c["user_id"]) for c in (t.get("collaborators") or [])],
                            searchable=True,
                            clearable=True,
                            disabled=not is_mutable,
                            placeholder="Chọn người phối hợp...",
                        ),
                        dmc.Textarea(
                            id={"type": "ops-triage-root-cause", "index": tid},
                            label="Nguyên nhân gốc",
                            value=t.get("root_cause") or "",
                            placeholder="Ghi nhận nguyên nhân kỹ thuật gây ra sự cố...",
                            minRows=2,
                            maxRows=5,
                            autosize=True,
                        ),
                        dmc.Textarea(
                            id={"type": "ops-triage-fix-guide", "index": tid},
                            label="Hướng khắc phục / Hướng dẫn xử lý",
                            value=t.get("fix_guide") or "",
                            placeholder="Mô tả bước sửa lỗi hoặc hướng dẫn phản hồi cho người dùng...",
                            minRows=2,
                            maxRows=5,
                            autosize=True,
                        ),
                        dmc.Group(
                            [
                                dmc.Text(f"Phiên bản khóa: v{t.get('row_version', 1)}", size="xs", c="dimmed"),
                                dmc.Button(
                                    "Lưu xử lý",
                                    id={"type": "ops-triage-save-btn", "index": tid},
                                    leftSection=DashIconify(icon="lucide:save", width=15),
                                    size="sm",
                                    disabled=not is_mutable,
                                ),
                            ],
                            justify="space-between",
                            align="center",
                        ),
                        dcc.Store(id={"type": "ops-triage-rowver", "index": tid}, data=int(t.get("row_version") or 1)),
                    ],
                    gap="sm",
                ),
                withBorder=True,
                p="sm",
                radius="sm",
                bg="var(--surface)",
            )
        )
    else:
        overview_sections.append(
            dmc.Paper(
                dmc.Stack(
                    [
                        dmc.Group(
                            [
                                DashIconify(icon="lucide:headset", width=16),
                                dmc.Text("Thông tin Team tiếp nhận & Phản hồi kỹ thuật", size="sm", fw=600),
                            ],
                            gap="xs",
                        ),
                        dmc.SimpleGrid(
                            cols={"base": 1, "sm": 2},
                            spacing="xs",
                            children=[
                                dmc.Text(f"Team phụ trách: {team_display}", size="xs", fw=500),
                                dmc.Text(f"Người xử lý: {assignee_display}", size="xs", fw=500),
                            ],
                        ),
                        dmc.Text(f"Nguyên nhân: {t['root_cause']}", size="sm")
                        if t.get("root_cause")
                        else dmc.Text("Nguyên nhân: Đang được team kỹ thuật kiểm tra.", size="xs", c="dimmed"),
                        dmc.Text(f"Phản hồi / Hướng xử lý: {t['fix_guide']}", size="sm", fw=500)
                        if t.get("fix_guide")
                        else None,
                    ],
                    gap="xs",
                ),
                withBorder=True,
                p="sm",
                radius="sm",
                bg="var(--surface)",
            )
        )

    chat_panel = render_ticket_chat_thread(
        comments=list(t.get("comments") or []),
        current_username=ctx.username,
        ticket_id=tid,
        input_type=cmt_input_type,
        send_btn_type=cmt_btn_type,
        action_prefix=pfx,
        is_mutable=is_mutable,
    )

    # Tab 2: Checklist
    checklist_items = list(t.get("checklist") or [])
    chk_rows = [
        html.Div(
            [
                dcc.Store(id={"type": f"{pfx}-chk-state", "index": int(item["id"])}, data=bool(item.get("is_done"))),
                dmc.Checkbox(
                    id={"type": f"{pfx}-chk-toggle", "index": int(item["id"])},
                    label=str(item.get("title") or ""),
                    checked=bool(item.get("is_done")),
                    disabled=not is_mutable,
                    size="sm",
                ),
                dmc.Group(
                    [
                        dmc.Text(
                            f"Xong bởi {item['done_by']}" if item.get("done_by") else "",
                            size="xs",
                            c="dimmed",
                        ),
                        dmc.ActionIcon(
                            DashIconify(icon="lucide:trash-2", width=14),
                            id={"type": f"{pfx}-chk-del-btn", "index": int(item["id"])},
                            variant="subtle",
                            color="red",
                            size="sm",
                            disabled=not is_mutable,
                            **{"aria-label": "Xóa mục checklist"},
                        ),
                    ],
                    gap="xs",
                ),
            ],
            className="ops-chk-row",
        )
        for item in checklist_items
    ]
    chk_add_bar = (
        dmc.Group(
            [
                dmc.TextInput(
                    id={"type": f"{pfx}-chk-input", "index": tid},
                    placeholder="Thêm đầu việc kiểm tra mới...",
                    size="xs",
                    style={"flex": 1},
                ),
                dmc.Button(
                    "Thêm mục",
                    id={"type": f"{pfx}-chk-add-btn", "index": tid},
                    size="xs",
                    leftSection=DashIconify(icon="lucide:plus", width=13),
                ),
            ],
            gap="xs",
        )
        if is_mutable
        else None
    )
    checklist_panel = dmc.Stack(
        [
            chk_add_bar,
            *(
                chk_rows
                if chk_rows
                else [empty_state("Chưa có checklist", "Thêm các bước kiểm tra xử lý cho phiếu này.", icon="lucide:list-checks")]
            ),
        ],
        gap="xs",
    )

    # Tab 3: Công việc con (Sub-tasks)
    subtasks = list(t.get("subtasks") or [])
    subtask_cards = [
        html.Button(
            dmc.Group(
                [
                    dmc.Stack(
                        [
                            dmc.Group(
                                [
                                    dmc.Text(st_row["ticket_code"], size="xs", fw=600, className="rh-code"),
                                    meta_badge(*STATUS_META.get(str(st_row["status"]), (st_row["status"], "gray", "lucide:circle"))),
                                    meta_badge(*PRIORITY_META.get(str(st_row["priority"]), (st_row["priority"], "gray", "lucide:circle"))),
                                    meta_badge("Quá hạn", "red", "lucide:alarm-clock") if st_row.get("is_overdue") else None,
                                ],
                                gap="xs",
                                wrap="wrap",
                            ),
                            dmc.Text(st_row["title"], size="sm", fw=600),
                        ],
                        gap=4,
                    ),
                    dmc.Text(
                        f"{st_row.get('assignee_username') or 'Chưa giao'} · {st_row.get('progress_pct', 0)}%",
                        size="xs",
                        c="dimmed",
                    ),
                ],
                justify="space-between",
                align="center",
            ),
            id={"type": f"{pfx}-open-subtask-btn", "index": int(st_row["id"])},
            n_clicks=0,
            className="ops-subtask-card",
        )
        for st_row in subtasks
    ]
    subtask_header = dmc.Group(
        [
            dmc.Text(f"Công việc con ({t.get('subtask_done', 0)}/{t.get('subtask_total', 0)} hoàn thành)", size="xs", fw=600, c="dimmed"),
            dmc.Button(
                "Thêm công việc con",
                id={"type": f"{pfx}-subtask-open-btn", "index": tid},
                size="xs",
                variant="light",
                leftSection=DashIconify(icon="lucide:git-branch-plus", width=13),
                disabled=not is_mutable,
            ),
        ],
        justify="space-between",
        align="center",
    )
    subtasks_panel = dmc.Stack(
        [
            subtask_header,
            *(
                subtask_cards
                if subtask_cards
                else [empty_state("Chưa có công việc con", "Tạo công việc con để chia nhỏ tác vụ xử lý.", icon="lucide:git-branch")]
            ),
        ],
        gap="xs",
    )

    # Tab 4: Lịch sử & Gia hạn
    events = list(t.get("events") or [])
    ext_history_rows = [
        dmc.Paper(
            dmc.Group(
                [
                    dmc.Stack(
                        [
                            dmc.Text(
                                f"{er.get('requester_username')} xin gia hạn {er.get('old_due_date')} -> {er.get('requested_due_date')}",
                                size="xs",
                                fw=600,
                            ),
                            dmc.Text(f"Lý do: {er.get('reason')}", size="xs", c="dimmed"),
                            dmc.Text(f"Ghi chú duyệt: {er.get('review_note')}", size="xs", c="dimmed")
                            if er.get("review_note")
                            else None,
                        ],
                        gap=2,
                    ),
                    dmc.Badge(str(er.get("status") or ""), size="xs", variant="light"),
                ],
                justify="space-between",
            ),
            withBorder=True,
            p="xs",
            radius="sm",
            bg="var(--surface)",
        )
        for er in ext_reqs
    ]
    event_nodes = [
        html.Div(
            dmc.Group(
                [
                    dmc.Stack(
                        [
                            dmc.Text(
                                f"{ev.get('actor_username')} · {_EVENT_LABEL_VI.get(str(ev.get('event_code')), str(ev.get('event_code')))}",
                                size="xs",
                                fw=600,
                            ),
                            dmc.Text(str(ev.get("detail")), size="xs", c="dimmed") if ev.get("detail") else None,
                        ],
                        gap=2,
                    ),
                    dmc.Text(format_short_dt(ev.get("created_at")), size="xs", c="dimmed"),
                ],
                justify="space-between",
                align="flex-start",
            ),
            className="ops-evt-item",
        )
        for ev in events
    ]
    history_panel = dmc.Stack(
        [
            dmc.Text(f"Lịch sử xin gia hạn ({len(ext_history_rows)})", size="xs", fw=600, c="dimmed")
            if ext_history_rows
            else None,
            *ext_history_rows,
            dmc.Text(f"Nhật ký sự kiện ({len(event_nodes)})", size="xs", fw=600, c="dimmed"),
            *(
                event_nodes
                if event_nodes
                else [empty_state("Chưa có lịch sử", "Các thao tác chuyển trạng thái và gia hạn sẽ lưu tại đây.", icon="lucide:history")]
            ),
        ],
        gap="xs",
    )

    valid_tab = active_tab if active_tab in ("overview", "chat", "checklist", "subtasks", "history") else "overview"
    tabs = dmc.Tabs(
        [
            dmc.TabsList(
                [
                    dmc.TabsTab("Tổng quan", value="overview", leftSection=DashIconify(icon="lucide:info", width=14)),
                    dmc.TabsTab(
                        f"Trao đổi ({len(t.get('comments') or [])})",
                        value="chat",
                        leftSection=DashIconify(icon="lucide:message-square", width=14),
                    ),
                    dmc.TabsTab(
                        f"Checklist ({t.get('checklist_done', 0)}/{t.get('checklist_total', 0)})",
                        value="checklist",
                        leftSection=DashIconify(icon="lucide:check-square", width=14),
                    ),
                    dmc.TabsTab(
                        f"Công việc con ({t.get('subtask_total', 0)})",
                        value="subtasks",
                        leftSection=DashIconify(icon="lucide:git-branch", width=14),
                    ),
                    dmc.TabsTab(
                        f"Lịch sử ({len(events)})",
                        value="history",
                        leftSection=DashIconify(icon="lucide:history", width=14),
                    ),
                ]
            ),
            dmc.TabsPanel([s for s in overview_sections if s is not None], value="overview"),
            dmc.TabsPanel(chat_panel, value="chat"),
            dmc.TabsPanel(checklist_panel, value="checklist"),
            dmc.TabsPanel(subtasks_panel, value="subtasks"),
            dmc.TabsPanel([n for n in history_panel.children if n is not None] if isinstance(history_panel.children, list) else history_panel, value="history"),
        ],
        id={"type": f"{pfx}-detail-tabs", "index": tid},
        value=valid_tab,
        keepMounted=True,
        className="ops-detail-tabs",
    )

    header = dmc.Stack(
        [
            parent_crumb,
            dmc.Group(
                [
                    dmc.Text(t.get("ticket_code") or f"INC-{tid}", size="sm", fw=700, className="rh-code"),
                    dmc.Text(
                        f"· Gửi bởi {t.get('reporter_username')} lúc {format_short_dt(t.get('created_at'))}",
                        size="xs",
                        c="dimmed",
                    ),
                ],
                gap="xs",
            ),
            dmc.Title(t.get("title") or "", order=5),
            dmc.Group(ctx_badges, gap="xs", wrap="wrap"),
        ],
        gap="xs",
    )

    action_bar = _render_action_toolbar(ctx, t, pfx=pfx)
    return dmc.Stack(
        [
            dcc.Store(id={"type": f"{pfx}-tkt-rowver-store", "index": tid}, data=int(t.get("row_version") or 1)),
            header,
            action_bar,
            tabs,
        ],
        gap="sm",
        p="md",
    )


def build_bug_workflow_modals(
    prefix: str,
    *,
    teams: list[dict[str, str]],
    users: list[dict[str, Any]],
) -> html.Div:
    """Dựng các Modal tĩnh (CAND-UI-004 & CAND-UI-005 safe) dùng chung giữa các màn hình."""
    team_options = [{"value": tm["code"], "label": f"{tm['code']} — {tm['label']}"} for tm in teams]
    user_options = [{"value": str(u["id"]), "label": f"{u['username']} ({u['full_name']})"} for u in users]
    prio_options = [{"value": p, "label": PRIORITY_META[p][0]} for p in VALID_TICKET_PRIORITIES]
    kind_options = [
        {"value": "BUG", "label": "Bug hệ thống"},
        {"value": "TASK", "label": "Công việc nội bộ"},
    ]

    return html.Div(
        [
            dcc.Store(id=f"{prefix}-detail-tab-store", data="overview"),
            dcc.Store(id=f"{prefix}-wf-create-parent-store", data=None),
            dcc.Store(id=f"{prefix}-wf-reason-ctx-store", data=None),
            dcc.Store(id=f"{prefix}-wf-ext-tkt-store", data=None),
            dcc.Store(id=f"{prefix}-wf-transfer-tkt-store", data=None),
            dcc.Store(id=f"{prefix}-wf-cmtedit-id-store", data=None),
            dmc.Modal(
                id=f"{prefix}-wf-create-modal",
                title="Tạo mới & Giao xử lý Bug / Công việc",
                size="lg",
                radius="lg",
                centered=True,
                opened=False,
                children=[
                    dmc.Stack(
                        [
                            dmc.SimpleGrid(
                                cols={"base": 1, "sm": 3},
                                spacing="sm",
                                children=[
                                    dmc.Select(
                                        id=f"{prefix}-wf-create-kind",
                                        label="Loại phiếu",
                                        data=kind_options,
                                        value="BUG",
                                        allowDeselect=False,
                                    ),
                                    dmc.Select(
                                        id=f"{prefix}-wf-create-prio",
                                        label="Mức ưu tiên",
                                        data=prio_options,
                                        value="P2",
                                        allowDeselect=False,
                                    ),
                                    dmc.Select(
                                        id=f"{prefix}-wf-create-team",
                                        label="Team phụ trách",
                                        data=team_options,
                                        clearable=True,
                                        placeholder="Chọn team...",
                                    ),
                                ],
                            ),
                            dmc.TextInput(
                                id=f"{prefix}-wf-create-heading",
                                label="Tiêu đề công việc / lỗi",
                                placeholder="Mô tả ngắn gọn vấn đề cần xử lý",
                            ),
                            dmc.Textarea(
                                id=f"{prefix}-wf-create-desc",
                                label="Nội dung mô tả",
                                placeholder="Chi tiết bước tái hiện hoặc yêu cầu công việc...",
                                minRows=3,
                                maxRows=6,
                                autosize=True,
                            ),
                            dmc.SimpleGrid(
                                cols={"base": 1, "sm": 2},
                                spacing="sm",
                                children=[
                                    dmc.Select(
                                        id=f"{prefix}-wf-create-assignee",
                                        label="Người nhận xử lý",
                                        data=user_options,
                                        searchable=True,
                                        clearable=True,
                                        placeholder="Chọn thành viên...",
                                    ),
                                    dmc.Select(
                                        id=f"{prefix}-wf-create-approver",
                                        label="Người duyệt nghiệm thu",
                                        data=user_options,
                                        searchable=True,
                                        clearable=True,
                                        placeholder="Mặc định là người giao việc",
                                    ),
                                ],
                            ),
                            dmc.MultiSelect(
                                id=f"{prefix}-wf-create-collabs",
                                label="Người phối hợp theo dõi",
                                data=user_options,
                                searchable=True,
                                clearable=True,
                                placeholder="Chọn thêm người phối hợp nếu cần...",
                            ),
                            dmc.SimpleGrid(
                                cols={"base": 1, "sm": 2},
                                spacing="sm",
                                children=[
                                    dmc.DateInput(
                                        id=f"{prefix}-wf-create-start",
                                        label="Ngày bắt đầu",
                                        value="",
                                        valueFormat="YYYY-MM-DD",
                                        clearable=True,
                                    ),
                                    dmc.DateInput(
                                        id=f"{prefix}-wf-create-due",
                                        label="Hạn hoàn thành",
                                        value="",
                                        valueFormat="YYYY-MM-DD",
                                        clearable=True,
                                    ),
                                ],
                            ),
                            dmc.Group(
                                [
                                    dmc.Button("Hủy", id=f"{prefix}-wf-create-cancel", variant="default"),
                                    dmc.Button("Tạo & Giao việc", id=f"{prefix}-wf-create-submit", color="blue"),
                                ],
                                justify="flex-end",
                                gap="sm",
                            ),
                        ],
                        gap="sm",
                    )
                ],
            ),
            dmc.Modal(
                id=f"{prefix}-wf-reason-modal",
                title="Xác nhận lý do thao tác",
                size="md",
                radius="lg",
                centered=True,
                opened=False,
                children=[
                    dmc.Stack(
                        [
                            dmc.Textarea(
                                id=f"{prefix}-wf-reason-input",
                                label="Lý do chi tiết",
                                placeholder="Nhập lý do rõ ràng...",
                                minRows=3,
                                maxRows=5,
                                autosize=True,
                            ),
                            dmc.Group(
                                [
                                    dmc.Button("Hủy", id=f"{prefix}-wf-reason-cancel", variant="default"),
                                    dmc.Button("Xác nhận", id=f"{prefix}-wf-reason-submit", color="blue"),
                                ],
                                justify="flex-end",
                                gap="sm",
                            ),
                        ],
                        gap="sm",
                    )
                ],
            ),
            dmc.Modal(
                id=f"{prefix}-wf-ext-modal",
                title="Yêu cầu xin gia hạn xử lý",
                size="md",
                radius="lg",
                centered=True,
                opened=False,
                children=[
                    dmc.Stack(
                        [
                            dmc.DateInput(
                                id=f"{prefix}-wf-ext-date",
                                label="Ngày hạn đề xuất mới",
                                value="",
                                valueFormat="YYYY-MM-DD",
                                clearable=True,
                            ),
                            dmc.Textarea(
                                id=f"{prefix}-wf-ext-reason",
                                label="Lý do xin gia hạn",
                                placeholder="Nêu rõ nguyên nhân và kế hoạch xử lý...",
                                minRows=3,
                                maxRows=5,
                                autosize=True,
                            ),
                            dmc.Group(
                                [
                                    dmc.Button("Hủy", id=f"{prefix}-wf-ext-cancel", variant="default"),
                                    dmc.Button("Gửi xin gia hạn", id=f"{prefix}-wf-ext-submit", color="blue"),
                                ],
                                justify="flex-end",
                                gap="sm",
                            ),
                        ],
                        gap="sm",
                    )
                ],
            ),
            dmc.Modal(
                id=f"{prefix}-wf-transfer-modal",
                title="Chuyển Người duyệt nghiệm thu",
                size="md",
                radius="lg",
                centered=True,
                opened=False,
                children=[
                    dmc.Stack(
                        [
                            dmc.Select(
                                id=f"{prefix}-wf-transfer-user",
                                label="Người duyệt mới",
                                data=user_options,
                                searchable=True,
                                placeholder="Chọn người duyệt mới...",
                            ),
                            dmc.Textarea(
                                id=f"{prefix}-wf-transfer-reason",
                                label="Lý do chuyển người duyệt",
                                placeholder="Ghi chú lý do bàn giao quyền duyệt...",
                                minRows=2,
                                maxRows=4,
                                autosize=True,
                            ),
                            dmc.Group(
                                [
                                    dmc.Button("Hủy", id=f"{prefix}-wf-transfer-cancel", variant="default"),
                                    dmc.Button("Chuyển quyền duyệt", id=f"{prefix}-wf-transfer-submit", color="indigo"),
                                ],
                                justify="flex-end",
                                gap="sm",
                            ),
                        ],
                        gap="sm",
                    )
                ],
            ),
            dmc.Modal(
                id=f"{prefix}-wf-cmtedit-modal",
                title="Chỉnh sửa bình luận",
                size="md",
                radius="lg",
                centered=True,
                opened=False,
                children=[
                    dmc.Stack(
                        [
                            dmc.Textarea(
                                id=f"{prefix}-wf-cmtedit-input",
                                label="Nội dung bình luận",
                                minRows=3,
                                maxRows=6,
                                autosize=True,
                            ),
                            dmc.Group(
                                [
                                    dmc.Button("Hủy", id=f"{prefix}-wf-cmtedit-cancel", variant="default"),
                                    dmc.Button("Lưu bình luận", id=f"{prefix}-wf-cmtedit-submit", color="blue"),
                                ],
                                justify="flex-end",
                                gap="sm",
                            ),
                        ],
                        gap="sm",
                    )
                ],
            ),
        ]
    )


# ---------------------------------------------------------------------------
# Action Dispatchers (thuần Python dùng chung cho test & Dash callbacks)
# ---------------------------------------------------------------------------


def create_bug_or_subtask_action(
    ctx: Ctx | None,
    *,
    title: str | None,
    description: str | None,
    ticket_kind: str = "BUG",
    priority: str = "P2",
    team_code: str | None = None,
    parent_ticket_id: int | None = None,
    assignee_user_id: str | int | None = None,
    approver_user_id: str | int | None = None,
    collaborator_ids: list[str | int] | None = None,
    start_date: str | date | None = None,
    due_date: str | date | None = None,
) -> dict[str, Any]:
    if ctx is None:
        return {"ok": False, "message": "Chưa đăng nhập."}
    clean_title = str(title or "").strip()
    clean_desc = str(description or "").strip()
    if len(clean_title) < 3 or len(clean_desc) < 3:
        return {"ok": False, "message": "Tiêu đề và mô tả cần tối thiểu 3 ký tự."}

    s_date = parse_date_opt(start_date)
    d_date = parse_date_opt(due_date)
    if s_date and d_date and d_date < s_date:
        return {"ok": False, "message": "Hạn hoàn thành không được nhỏ hơn ngày bắt đầu."}

    collabs = [int(c) for c in (collaborator_ids or []) if str(c).isdigit()]
    kind_lit: TicketKindLit = cast(TicketKindLit, ticket_kind if ticket_kind in VALID_TICKET_KINDS else "BUG")
    prio_lit: TicketPriorityLit = cast(TicketPriorityLit, priority if priority in VALID_TICKET_PRIORITIES else "P2")

    dto = OpsSupportTicketCreateDTO(
        title=clean_title,
        description=clean_desc,
        ticket_kind=kind_lit,
        priority=prio_lit,
        team_code=team_code or None,
        parent_ticket_id=int(parent_ticket_id) if parent_ticket_id else None,
        assignee_user_id=_parse_int_opt(assignee_user_id),
        approver_user_id=_parse_int_opt(approver_user_id),
        collaborator_ids=collabs,
        start_date=s_date,
        due_date=d_date,
    )
    res = create_assigned_bug_or_task(ctx, dto)
    if not res.ok or not isinstance(res.data, dict):
        return {"ok": False, "message": res.message or "Không thể tạo phiếu."}
    return {"ok": True, "message": f"Đã tạo phiếu {res.data.get('ticket_code')}.", "ticket": res.data}


def execute_bug_transition_action(
    ctx: Ctx | None,
    *,
    ticket_id: int,
    to_status: str,
    expected_row_version: int,
    progress_pct: int | None = None,
    blocked_reason: str | None = None,
    reject_note: str | None = None,
    cancel_reason: str | None = None,
) -> dict[str, Any]:
    if ctx is None:
        return {"ok": False, "message": "Chưa đăng nhập."}
    st_lit: TicketStatusLit = cast(
        TicketStatusLit, to_status if to_status in VALID_TICKET_STATUSES else "IN_PROGRESS"
    )
    dto = OpsTicketTransitionDTO(
        ticket_id=int(ticket_id),
        to_status=st_lit,
        progress_pct=progress_pct,
        blocked_reason=blocked_reason,
        reject_note=reject_note,
        cancel_reason=cancel_reason,
        expected_row_version=int(expected_row_version),
    )
    res = transition_support_ticket(ctx, dto)
    if not res.ok or not isinstance(res.data, dict):
        return {"ok": False, "message": res.message or "Không thể chuyển trạng thái phiếu."}
    return {"ok": True, "message": f"Đã chuyển {res.data.get('ticket_code')} sang {st_lit}.", "ticket": res.data}


def checklist_add_action(ctx: Ctx | None, *, ticket_id: int, title: str | None) -> dict[str, Any]:
    if ctx is None:
        return {"ok": False, "message": "Chưa đăng nhập."}
    clean = str(title or "").strip()
    if not clean:
        return {"ok": False, "message": "Vui lòng nhập nội dung checklist."}
    res = add_checklist_item(ctx, OpsChecklistItemDTO(ticket_id=int(ticket_id), title=clean))
    if not res.ok or not isinstance(res.data, dict):
        return {"ok": False, "message": res.message or "Không thể thêm mục checklist."}
    return {"ok": True, "message": "Đã thêm mục checklist.", "ticket": res.data}


def checklist_toggle_action(ctx: Ctx | None, *, item_id: int, is_done: bool) -> dict[str, Any]:
    if ctx is None:
        return {"ok": False, "message": "Chưa đăng nhập."}
    res = toggle_checklist_item(ctx, OpsChecklistToggleDTO(item_id=int(item_id), is_done=bool(is_done)))
    if not res.ok or not isinstance(res.data, dict):
        return {"ok": False, "message": res.message or "Không thể cập nhật checklist."}
    return {"ok": True, "message": "Đã cập nhật checklist.", "ticket": res.data}


def checklist_delete_action(ctx: Ctx | None, *, item_id: int) -> dict[str, Any]:
    if ctx is None:
        return {"ok": False, "message": "Chưa đăng nhập."}
    res = delete_checklist_item(ctx, int(item_id))
    if not res.ok or not isinstance(res.data, dict):
        return {"ok": False, "message": res.message or "Không thể xóa mục checklist."}
    return {"ok": True, "message": "Đã xóa mục checklist.", "ticket": res.data}


def extension_request_action(
    ctx: Ctx | None, *, ticket_id: int, requested_due_date: str | date | None, reason: str | None
) -> dict[str, Any]:
    if ctx is None:
        return {"ok": False, "message": "Chưa đăng nhập."}
    parsed = parse_date_opt(requested_due_date)
    clean_reason = str(reason or "").strip()
    if parsed is None or len(clean_reason) < 3:
        return {"ok": False, "message": "Vui lòng chọn ngày gia hạn mới và nhập lý do (tối thiểu 3 ký tự)."}
    res = request_due_extension(
        ctx,
        OpsExtensionRequestDTO(ticket_id=int(ticket_id), requested_due_date=parsed, reason=clean_reason),
    )
    if not res.ok or not isinstance(res.data, dict):
        return {"ok": False, "message": res.message or "Không thể gửi yêu cầu gia hạn."}
    return {"ok": True, "message": "Đã gửi yêu cầu xin gia hạn tới Người duyệt.", "extension": res.data}


def extension_review_action(
    ctx: Ctx | None, *, ext_req_id: int, decision: str, review_note: str | None = None
) -> dict[str, Any]:
    if ctx is None:
        return {"ok": False, "message": "Chưa đăng nhập."}
    dec: Literal["APPROVED", "REJECTED"] = (
        "APPROVED" if str(decision).upper() == "APPROVED" else "REJECTED"
    )
    res = review_due_extension(
        ctx,
        OpsExtensionReviewDTO(ext_req_id=int(ext_req_id), decision=dec, review_note=review_note),
    )
    if not res.ok or not isinstance(res.data, dict):
        return {"ok": False, "message": res.message or "Không thể xử lý yêu cầu gia hạn."}
    msg = "Đã phê duyệt gia hạn deadline." if dec == "APPROVED" else "Đã từ chối yêu cầu gia hạn."
    return {"ok": True, "message": msg, "extension": res.data}


def transfer_approver_action(
    ctx: Ctx | None, *, ticket_id: int, new_approver_user_id: str | int | None, reason: str | None = None
) -> dict[str, Any]:
    if ctx is None:
        return {"ok": False, "message": "Chưa đăng nhập."}
    uid = _parse_int_opt(new_approver_user_id)
    if uid is None:
        return {"ok": False, "message": "Vui lòng chọn Người duyệt mới."}
    res = transfer_ticket_approver(
        ctx,
        OpsApproverTransferDTO(ticket_id=int(ticket_id), new_approver_user_id=uid, reason=reason),
    )
    if not res.ok or not isinstance(res.data, dict):
        return {"ok": False, "message": res.message or "Không thể chuyển Người duyệt."}
    return {"ok": True, "message": f"Đã chuyển Người duyệt cho {res.data.get('ticket_code')}.", "ticket": res.data}


def edit_comment_action(ctx: Ctx | None, *, comment_id: int, body: str | None) -> dict[str, Any]:
    if ctx is None:
        return {"ok": False, "message": "Chưa đăng nhập."}
    clean = str(body or "").strip()
    if not clean:
        return {"ok": False, "message": "Nội dung bình luận không được rỗng."}
    res = edit_ticket_comment(ctx, OpsCommentUpdateDTO(comment_id=int(comment_id), body=clean))
    if not res.ok or not isinstance(res.data, dict):
        return {"ok": False, "message": res.message or "Không thể chỉnh sửa bình luận."}
    return {"ok": True, "message": "Đã cập nhật bình luận.", "ticket": res.data}


# ---------------------------------------------------------------------------
# Callback registration helper (dùng chung cho /my-incidents & /ops-incidents)
# ---------------------------------------------------------------------------


def register_bug_workflow_callbacks(
    *,
    prefix: str,
    selected_store_id: str,
    refresh_store_id: str,
    toast_slot_id: str,
    create_btn_id: str | None = None,
) -> None:
    """Đăng ký trọn bộ callbacks xử lý State Machine, Sub-task, Checklist, Gia hạn cho 1 màn hình."""

    # 1. Mở/đóng Modal Tạo & Giao việc (từ nút Header nếu có hoặc nút Thêm sub-task)
    create_inputs: list[Any] = [
        Input({"type": f"{prefix}-subtask-open-btn", "index": ALL}, "n_clicks"),
        Input(f"{prefix}-wf-create-cancel", "n_clicks"),
    ]
    if create_btn_id:
        create_inputs.append(Input(create_btn_id, "n_clicks"))

    @callback(
        Output(f"{prefix}-wf-create-modal", "opened"),
        Output(f"{prefix}-wf-create-parent-store", "data"),
        *create_inputs,
        prevent_initial_call=True,
    )
    def _open_create_modal(*args: Any) -> tuple[Any, Any]:
        ctx_cb = dash.callback_context
        trig = ctx_cb.triggered_id
        sub_clicks = args[0] if args else []
        if trig == f"{prefix}-wf-create-cancel":
            return False, None
        if create_btn_id and trig == create_btn_id:
            clicks = args[-1]
            if not clicks:
                raise dash.exceptions.PreventUpdate
            parent_id = None
        elif isinstance(trig, dict) and trig.get("index") is not None:
            if not any(c for c in (sub_clicks or []) if c):
                raise dash.exceptions.PreventUpdate
            parent_id = int(trig["index"])
        else:
            raise dash.exceptions.PreventUpdate
        return True, parent_id

    # 2. Submit Tạo Bug / Sub-task
    @callback(
        Output(f"{prefix}-wf-create-modal", "opened", allow_duplicate=True),
        Output(refresh_store_id, "data", allow_duplicate=True),
        Output(selected_store_id, "data", allow_duplicate=True),
        Output(toast_slot_id, "sendNotifications", allow_duplicate=True),
        Output(f"{prefix}-wf-create-heading", "value"),
        Output(f"{prefix}-wf-create-desc", "value"),
        Input(f"{prefix}-wf-create-submit", "n_clicks"),
        State(f"{prefix}-wf-create-kind", "value"),
        State(f"{prefix}-wf-create-prio", "value"),
        State(f"{prefix}-wf-create-team", "value"),
        State(f"{prefix}-wf-create-heading", "value"),
        State(f"{prefix}-wf-create-desc", "value"),
        State(f"{prefix}-wf-create-assignee", "value"),
        State(f"{prefix}-wf-create-approver", "value"),
        State(f"{prefix}-wf-create-collabs", "value"),
        State(f"{prefix}-wf-create-start", "value"),
        State(f"{prefix}-wf-create-due", "value"),
        State(f"{prefix}-wf-create-parent-store", "data"),
        State(refresh_store_id, "data"),
        prevent_initial_call=True,
    )
    def _submit_create_modal(
        n_clicks: int | None,
        kind: str | None,
        prio: str | None,
        team: str | None,
        heading: str | None,
        desc: str | None,
        assignee: str | None,
        approver: str | None,
        collabs: list[str] | None,
        start_val: str | None,
        due_val: str | None,
        parent_id: int | None,
        tick: int | None,
    ) -> tuple[Any, Any, Any, Any, Any, Any]:
        if not n_clicks:
            raise dash.exceptions.PreventUpdate
        ctx = get_current_ctx()
        res = create_bug_or_subtask_action(
            ctx,
            title=heading,
            description=desc,
            ticket_kind=str(kind or "BUG"),
            priority=str(prio or "P2"),
            team_code=team,
            parent_ticket_id=parent_id,
            assignee_user_id=assignee,
            approver_user_id=approver,
            collaborator_ids=list(collabs or []),
            start_date=start_val or None,
            due_date=due_val or None,
        )
        if not res["ok"]:
            return dash.no_update, dash.no_update, dash.no_update, [toast_error(str(res["message"]))], dash.no_update, dash.no_update
        new_tid = int(res["ticket"]["id"])
        next_sel: Any = dash.no_update if parent_id else new_tid
        return False, int(tick or 0) + 1, next_sel, [toast_success(str(res["message"]))], "", ""

    # 3. Nhảy tới Sub-task hoặc Parent ticket
    @callback(
        Output(selected_store_id, "data", allow_duplicate=True),
        Input({"type": f"{prefix}-open-subtask-btn", "index": ALL}, "n_clicks"),
        prevent_initial_call=True,
    )
    def _jump_to_related_ticket(n_clicks: list[int | None] | None) -> int:
        if not any(c for c in (n_clicks or []) if c):
            raise dash.exceptions.PreventUpdate
        trig = dash.callback_context.triggered_id
        if not isinstance(trig, dict) or trig.get("index") is None:
            raise dash.exceptions.PreventUpdate
        return int(trig["index"])

    # 4. Chuyển trạng thái trực tiếp (Start, Resume, Submit, Approve, Close, Progress)
    @callback(
        Output(refresh_store_id, "data", allow_duplicate=True),
        Output(toast_slot_id, "sendNotifications", allow_duplicate=True),
        Input({"type": f"{prefix}-act-start", "index": ALL}, "n_clicks"),
        Input({"type": f"{prefix}-act-resume", "index": ALL}, "n_clicks"),
        Input({"type": f"{prefix}-act-submit", "index": ALL}, "n_clicks"),
        Input({"type": f"{prefix}-act-approve", "index": ALL}, "n_clicks"),
        Input({"type": f"{prefix}-act-self-complete", "index": ALL}, "n_clicks"),
        Input({"type": f"{prefix}-act-close", "index": ALL}, "n_clicks"),
        Input({"type": f"{prefix}-act-progress-btn", "index": ALL}, "n_clicks"),
        State({"type": f"{prefix}-act-progress-val", "index": ALL}, "value"),
        State({"type": f"{prefix}-tkt-rowver-store", "index": ALL}, "data"),
        State(refresh_store_id, "data"),
        prevent_initial_call=True,
    )
    def _direct_transition(
        c_start: list[int | None] | None,
        c_resume: list[int | None] | None,
        c_submit: list[int | None] | None,
        c_approve: list[int | None] | None,
        c_self_comp: list[int | None] | None,
        c_close: list[int | None] | None,
        c_prog: list[int | None] | None,
        prog_vals: list[Any],
        rowver_vals: list[Any],
        tick: int | None,
    ) -> tuple[Any, Any]:
        ctx_cb = dash.callback_context
        trig = ctx_cb.triggered_id
        if not isinstance(trig, dict) or trig.get("index") is None:
            raise dash.exceptions.PreventUpdate
        all_clicks = (
            (c_start or [])
            + (c_resume or [])
            + (c_submit or [])
            + (c_approve or [])
            + (c_self_comp or [])
            + (c_close or [])
            + (c_prog or [])
        )
        if not any(c for c in all_clicks if c):
            raise dash.exceptions.PreventUpdate
        tid = int(trig["index"])
        ttype = str(trig.get("type") or "")
        rowver = int(rowver_vals[0]) if rowver_vals and rowver_vals[0] else 1
        ctx = get_current_ctx()

        if ttype.endswith("-act-progress-btn"):
            pct = int(prog_vals[0]) if prog_vals and prog_vals[0] is not None else 0
            from app.schemas.ops_incident import OpsTicketUpdateDTO
            from app.services.ops_incident import update_support_ticket_details

            if ctx is None:
                return dash.no_update, [toast_error("Chưa đăng nhập.")]
            r = update_support_ticket_details(
                ctx, OpsTicketUpdateDTO(ticket_id=tid, progress_pct=pct, expected_row_version=rowver)
            )
            if not r.ok:
                return dash.no_update, [toast_error(str(r.message))]
            return int(tick or 0) + 1, [toast_success(f"Đã cập nhật tiến độ {pct}%.")]

        status_map = {
            f"{prefix}-act-start": "IN_PROGRESS",
            f"{prefix}-act-resume": "IN_PROGRESS",
            f"{prefix}-act-submit": "PENDING_APPROVAL",
            f"{prefix}-act-approve": "VERIFIED",
            f"{prefix}-act-self-complete": "VERIFIED",
            f"{prefix}-act-close": "CLOSED",
        }
        to_status = status_map.get(ttype)
        if not to_status:
            raise dash.exceptions.PreventUpdate
        res = execute_bug_transition_action(
            ctx,
            ticket_id=tid,
            to_status=to_status,
            expected_row_version=rowver,
        )
        if not res["ok"]:
            return dash.no_update, [toast_error(str(res["message"]))]
        return int(tick or 0) + 1, [toast_success(str(res["message"]))]

    # 5. Mở/đóng Modal Lý do (BLOCKED, REJECT_APPROVAL, CANCELLED, REJECT_EXT)
    @callback(
        Output(f"{prefix}-wf-reason-modal", "opened"),
        Output(f"{prefix}-wf-reason-ctx-store", "data"),
        Output(f"{prefix}-wf-reason-input", "value"),
        Input({"type": f"{prefix}-act-open-block", "index": ALL}, "n_clicks"),
        Input({"type": f"{prefix}-act-open-reject", "index": ALL}, "n_clicks"),
        Input({"type": f"{prefix}-act-open-cancel", "index": ALL}, "n_clicks"),
        Input({"type": f"{prefix}-ext-open-reject-btn", "index": ALL}, "n_clicks"),
        Input(f"{prefix}-wf-reason-cancel", "n_clicks"),
        State({"type": f"{prefix}-tkt-rowver-store", "index": ALL}, "data"),
        prevent_initial_call=True,
    )
    def _open_reason_modal(
        c_blk: list[int | None] | None,
        c_rej: list[int | None] | None,
        c_can: list[int | None] | None,
        c_ext_rej: list[int | None] | None,
        _cancel: int | None,
        rowver_vals: list[Any],
    ) -> tuple[bool, Any, str]:
        trig = dash.callback_context.triggered_id
        if trig == f"{prefix}-wf-reason-cancel":
            return False, None, ""
        if not isinstance(trig, dict) or trig.get("index") is None:
            raise dash.exceptions.PreventUpdate
        all_clicks = (c_blk or []) + (c_rej or []) + (c_can or []) + (c_ext_rej or [])
        if not any(c for c in all_clicks if c):
            raise dash.exceptions.PreventUpdate
        ttype = str(trig.get("type") or "")
        mode_map = {
            f"{prefix}-act-open-block": "BLOCKED",
            f"{prefix}-act-open-reject": "REJECT_APPROVAL",
            f"{prefix}-act-open-cancel": "CANCELLED",
            f"{prefix}-ext-open-reject-btn": "REJECT_EXT",
        }
        mode = mode_map.get(ttype)
        if not mode:
            raise dash.exceptions.PreventUpdate
        rowver = int(rowver_vals[0]) if rowver_vals and rowver_vals[0] else 1
        return True, {"mode": mode, "target_id": int(trig["index"]), "row_version": rowver}, ""

    @callback(
        Output(f"{prefix}-wf-reason-modal", "opened", allow_duplicate=True),
        Output(refresh_store_id, "data", allow_duplicate=True),
        Output(toast_slot_id, "sendNotifications", allow_duplicate=True),
        Input(f"{prefix}-wf-reason-submit", "n_clicks"),
        State(f"{prefix}-wf-reason-ctx-store", "data"),
        State(f"{prefix}-wf-reason-input", "value"),
        State({"type": f"{prefix}-tkt-rowver-store", "index": ALL}, "data"),
        State(refresh_store_id, "data"),
        prevent_initial_call=True,
    )
    def _submit_reason_modal(
        n_clicks: int | None,
        ctx_data: dict[str, Any] | None,
        reason_text: str | None,
        live_rowver_vals: list[Any],
        tick: int | None,
    ) -> tuple[Any, Any, Any]:
        if not n_clicks or not isinstance(ctx_data, dict):
            raise dash.exceptions.PreventUpdate
        ctx = get_current_ctx()
        mode = str(ctx_data.get("mode") or "")
        target_id = int(ctx_data["target_id"])
        rowver = (
            int(live_rowver_vals[0])
            if live_rowver_vals and live_rowver_vals[0]
            else int(ctx_data.get("row_version") or 1)
        )
        clean_reason = str(reason_text or "").strip()

        if mode == "REJECT_EXT":
            res = extension_review_action(ctx, ext_req_id=target_id, decision="REJECTED", review_note=clean_reason)
        elif mode == "BLOCKED":
            res = execute_bug_transition_action(
                ctx, ticket_id=target_id, to_status="BLOCKED", blocked_reason=clean_reason, expected_row_version=rowver
            )
        elif mode == "REJECT_APPROVAL":
            res = execute_bug_transition_action(
                ctx, ticket_id=target_id, to_status="IN_PROGRESS", reject_note=clean_reason, expected_row_version=rowver
            )
        elif mode == "CANCELLED":
            res = execute_bug_transition_action(
                ctx, ticket_id=target_id, to_status="CANCELLED", cancel_reason=clean_reason, expected_row_version=rowver
            )
        else:
            raise dash.exceptions.PreventUpdate

        if not res["ok"]:
            return dash.no_update, dash.no_update, [toast_error(str(res["message"]))]
        return False, int(tick or 0) + 1, [toast_success(str(res["message"]))]

    # 6. Checklist Add / Toggle / Delete
    @callback(
        Output(refresh_store_id, "data", allow_duplicate=True),
        Output(toast_slot_id, "sendNotifications", allow_duplicate=True),
        Input({"type": f"{prefix}-chk-add-btn", "index": ALL}, "n_clicks"),
        Input({"type": f"{prefix}-chk-toggle", "index": ALL}, "checked"),
        Input({"type": f"{prefix}-chk-del-btn", "index": ALL}, "n_clicks"),
        State({"type": f"{prefix}-chk-input", "index": ALL}, "value"),
        State({"type": f"{prefix}-chk-toggle", "index": ALL}, "id"),
        State({"type": f"{prefix}-chk-state", "index": ALL}, "data"),
        State(refresh_store_id, "data"),
        prevent_initial_call=True,
    )
    def _checklist_callbacks(
        add_clicks: list[int | None] | None,
        toggle_vals: list[bool] | None,
        del_clicks: list[int | None] | None,
        input_vals: list[Any],
        toggle_ids: list[Any],
        prev_states: list[Any],
        tick: int | None,
    ) -> tuple[Any, Any]:
        trig = dash.callback_context.triggered_id
        if not isinstance(trig, dict) or trig.get("index") is None:
            raise dash.exceptions.PreventUpdate
        ttype = str(trig.get("type") or "")
        ctx = get_current_ctx()

        if ttype == f"{prefix}-chk-add-btn":
            if not any(c for c in (add_clicks or []) if c):
                raise dash.exceptions.PreventUpdate
            res = checklist_add_action(ctx, ticket_id=int(trig["index"]), title=input_vals[0] if input_vals else "")
        elif ttype == f"{prefix}-chk-toggle":
            pos = 0
            for i, item_id in enumerate(toggle_ids or []):
                if isinstance(item_id, dict) and item_id.get("index") == trig["index"]:
                    pos = i
                    break
            checked_val = bool((toggle_vals or [])[pos]) if toggle_vals and pos < len(toggle_vals) else False
            prev_val = bool((prev_states or [])[pos]) if prev_states and pos < len(prev_states) else checked_val
            if checked_val == prev_val:
                raise dash.exceptions.PreventUpdate
            res = checklist_toggle_action(ctx, item_id=int(trig["index"]), is_done=checked_val)
        elif ttype == f"{prefix}-chk-del-btn":
            if not any(c for c in (del_clicks or []) if c):
                raise dash.exceptions.PreventUpdate
            res = checklist_delete_action(ctx, item_id=int(trig["index"]))
        else:
            raise dash.exceptions.PreventUpdate

        if not res["ok"]:
            return dash.no_update, [toast_error(str(res["message"]))]
        return int(tick or 0) + 1, [toast_success(str(res["message"]))]

    # 7. Xin gia hạn (Mở modal & Submit) + Duyệt nhanh gia hạn
    @callback(
        Output(f"{prefix}-wf-ext-modal", "opened"),
        Output(f"{prefix}-wf-ext-tkt-store", "data"),
        Output(f"{prefix}-wf-ext-reason", "value"),
        Input({"type": f"{prefix}-act-open-ext", "index": ALL}, "n_clicks"),
        Input(f"{prefix}-wf-ext-cancel", "n_clicks"),
        prevent_initial_call=True,
    )
    def _open_ext_modal(open_clicks: list[int | None] | None, _cancel: int | None) -> tuple[bool, Any, str]:
        trig = dash.callback_context.triggered_id
        if trig == f"{prefix}-wf-ext-cancel":
            return False, None, ""
        if not any(c for c in (open_clicks or []) if c) or not isinstance(trig, dict) or trig.get("index") is None:
            raise dash.exceptions.PreventUpdate
        return True, int(trig["index"]), ""

    @callback(
        Output(f"{prefix}-wf-ext-modal", "opened", allow_duplicate=True),
        Output(refresh_store_id, "data", allow_duplicate=True),
        Output(toast_slot_id, "sendNotifications", allow_duplicate=True),
        Input(f"{prefix}-wf-ext-submit", "n_clicks"),
        State(f"{prefix}-wf-ext-tkt-store", "data"),
        State(f"{prefix}-wf-ext-date", "value"),
        State(f"{prefix}-wf-ext-reason", "value"),
        State(refresh_store_id, "data"),
        prevent_initial_call=True,
    )
    def _submit_ext_modal(
        n_clicks: int | None, tid: int | None, req_date: str | None, reason: str | None, tick: int | None
    ) -> tuple[Any, Any, Any]:
        if not n_clicks or not tid:
            raise dash.exceptions.PreventUpdate
        res = extension_request_action(get_current_ctx(), ticket_id=int(tid), requested_due_date=req_date, reason=reason)
        if not res["ok"]:
            return dash.no_update, dash.no_update, [toast_error(str(res["message"]))]
        return False, int(tick or 0) + 1, [toast_success(str(res["message"]))]

    @callback(
        Output(refresh_store_id, "data", allow_duplicate=True),
        Output(toast_slot_id, "sendNotifications", allow_duplicate=True),
        Input({"type": f"{prefix}-ext-approve-btn", "index": ALL}, "n_clicks"),
        State(refresh_store_id, "data"),
        prevent_initial_call=True,
    )
    def _approve_ext_direct(n_clicks: list[int | None] | None, tick: int | None) -> tuple[Any, Any]:
        if not any(c for c in (n_clicks or []) if c):
            raise dash.exceptions.PreventUpdate
        trig = dash.callback_context.triggered_id
        if not isinstance(trig, dict) or trig.get("index") is None:
            raise dash.exceptions.PreventUpdate
        res = extension_review_action(get_current_ctx(), ext_req_id=int(trig["index"]), decision="APPROVED")
        if not res["ok"]:
            return dash.no_update, [toast_error(str(res["message"]))]
        return int(tick or 0) + 1, [toast_success(str(res["message"]))]

    # 8. Chuyển Người duyệt (Admin)
    @callback(
        Output(f"{prefix}-wf-transfer-modal", "opened"),
        Output(f"{prefix}-wf-transfer-tkt-store", "data"),
        Output(f"{prefix}-wf-transfer-reason", "value"),
        Input({"type": f"{prefix}-act-open-transfer", "index": ALL}, "n_clicks"),
        Input(f"{prefix}-wf-transfer-cancel", "n_clicks"),
        prevent_initial_call=True,
    )
    def _open_transfer_modal(open_clicks: list[int | None] | None, _cancel: int | None) -> tuple[bool, Any, str]:
        trig = dash.callback_context.triggered_id
        if trig == f"{prefix}-wf-transfer-cancel":
            return False, None, ""
        if not any(c for c in (open_clicks or []) if c) or not isinstance(trig, dict) or trig.get("index") is None:
            raise dash.exceptions.PreventUpdate
        return True, int(trig["index"]), ""

    @callback(
        Output(f"{prefix}-wf-transfer-modal", "opened", allow_duplicate=True),
        Output(refresh_store_id, "data", allow_duplicate=True),
        Output(toast_slot_id, "sendNotifications", allow_duplicate=True),
        Input(f"{prefix}-wf-transfer-submit", "n_clicks"),
        State(f"{prefix}-wf-transfer-tkt-store", "data"),
        State(f"{prefix}-wf-transfer-user", "value"),
        State(f"{prefix}-wf-transfer-reason", "value"),
        State(refresh_store_id, "data"),
        prevent_initial_call=True,
    )
    def _submit_transfer_modal(
        n_clicks: int | None, tid: int | None, uid: str | None, reason: str | None, tick: int | None
    ) -> tuple[Any, Any, Any]:
        if not n_clicks or not tid:
            raise dash.exceptions.PreventUpdate
        res = transfer_approver_action(
            get_current_ctx(), ticket_id=int(tid), new_approver_user_id=uid, reason=reason
        )
        if not res["ok"]:
            return dash.no_update, dash.no_update, [toast_error(str(res["message"]))]
        return False, int(tick or 0) + 1, [toast_success(str(res["message"]))]

    dash.clientside_callback(
        """
        function(tabVals) {
            if (!tabVals || !tabVals.length || !tabVals[0]) {
                return window.dash_clientside.no_update;
            }
            return String(tabVals[0]);
        }
        """,
        Output(f"{prefix}-detail-tab-store", "data"),
        Input({"type": f"{prefix}-detail-tabs", "index": ALL}, "value"),
        prevent_initial_call=True,
    )

    # 9. Chỉnh sửa bình luận (trong 15 phút)
    @callback(
        Output(f"{prefix}-wf-cmtedit-modal", "opened"),
        Output(f"{prefix}-wf-cmtedit-id-store", "data"),
        Output(f"{prefix}-wf-cmtedit-input", "value"),
        Input({"type": f"{prefix}-cmt-edit-open", "index": ALL}, "n_clicks"),
        Input(f"{prefix}-wf-cmtedit-cancel", "n_clicks"),
        prevent_initial_call=True,
    )
    def _open_cmtedit_modal(open_clicks: list[int | None] | None, _cancel: int | None) -> tuple[bool, Any, str]:
        trig = dash.callback_context.triggered_id
        if trig == f"{prefix}-wf-cmtedit-cancel":
            return False, None, ""
        if not any(c for c in (open_clicks or []) if c) or not isinstance(trig, dict) or trig.get("index") is None:
            raise dash.exceptions.PreventUpdate
        return True, int(trig["index"]), ""

    @callback(
        Output(f"{prefix}-wf-cmtedit-modal", "opened", allow_duplicate=True),
        Output(refresh_store_id, "data", allow_duplicate=True),
        Output(toast_slot_id, "sendNotifications", allow_duplicate=True),
        Input(f"{prefix}-wf-cmtedit-submit", "n_clicks"),
        State(f"{prefix}-wf-cmtedit-id-store", "data"),
        State(f"{prefix}-wf-cmtedit-input", "value"),
        State(refresh_store_id, "data"),
        prevent_initial_call=True,
    )
    def _submit_cmtedit_modal(
        n_clicks: int | None, cmt_id: int | None, body: str | None, tick: int | None
    ) -> tuple[Any, Any, Any]:
        if not n_clicks or not cmt_id:
            raise dash.exceptions.PreventUpdate
        res = edit_comment_action(get_current_ctx(), comment_id=int(cmt_id), body=body)
        if not res["ok"]:
            return dash.no_update, dash.no_update, [toast_error(str(res["message"]))]
        return False, int(tick or 0) + 1, [toast_success(str(res["message"]))]

    # 10. Chat nâng cao dùng chung: Reply trích dẫn, Upload file/ảnh & Thu hồi (im lặng không toast khi gửi/upload)
    @callback(
        Output({"type": f"{prefix}-chat-reply-store", "index": ALL}, "data"),
        Output({"type": f"{prefix}-chat-reply-banner", "index": ALL}, "children"),
        Input({"type": f"{prefix}-cmt-reply-open", "index": ALL}, "n_clicks"),
        Input({"type": f"{prefix}-chat-reply-cancel", "index": ALL}, "n_clicks"),
        State({"type": f"{prefix}-chat-reply-store", "index": ALL}, "data"),
        prevent_initial_call=True,
    )
    def _toggle_chat_reply(
        open_clicks: list[int | None] | None,
        cancel_clicks: list[int | None] | None,
        cur_stores: list[Any],
    ) -> tuple[list[Any], list[Any]]:
        if not cur_stores:
            raise dash.exceptions.PreventUpdate
        trig = dash.callback_context.triggered_id
        if not isinstance(trig, dict) or trig.get("index") is None:
            raise dash.exceptions.PreventUpdate
        ttype = str(trig.get("type") or "")
        if ttype.endswith("-chat-reply-cancel"):
            if not any(c for c in (cancel_clicks or []) if c):
                raise dash.exceptions.PreventUpdate
            return [None for _ in cur_stores], [html.Div() for _ in cur_stores]
        if not any(c for c in (open_clicks or []) if c):
            raise dash.exceptions.PreventUpdate
        parts = str(trig["index"]).split("|", 2)
        if len(parts) < 3:
            raise dash.exceptions.PreventUpdate
        cmt_id, author = int(parts[1]), parts[2]
        banner = html.Div(
            [
                dmc.Text(f"Đang trả lời @{author}", size="xs", fw=500),
                dmc.ActionIcon(
                    DashIconify(icon="lucide:x", width=12),
                    id={"type": f"{prefix}-chat-reply-cancel", "index": cmt_id},
                    size="xs",
                    variant="subtle",
                    color="gray",
                    **{"aria-label": "Hủy trả lời"},
                ),
            ],
            className="ops-chat-reply-banner",
        )
        return [cmt_id for _ in cur_stores], [banner for _ in cur_stores]

    @callback(
        Output(refresh_store_id, "data", allow_duplicate=True),
        Output(toast_slot_id, "sendNotifications", allow_duplicate=True),
        Input({"type": f"{prefix}-chat-upload", "index": ALL}, "contents"),
        State({"type": f"{prefix}-chat-upload", "index": ALL}, "filename"),
        State({"type": f"{prefix}-chat-reply-store", "index": ALL}, "data"),
        State(refresh_store_id, "data"),
        prevent_initial_call=True,
    )
    def _upload_chat_attachment(
        contents_list: list[str | None] | None,
        names_list: list[str | None] | None,
        reply_vals: list[Any],
        tick: int | None,
    ) -> tuple[Any, Any]:
        trig = dash.callback_context.triggered_id
        if not isinstance(trig, dict) or trig.get("index") is None:
            raise dash.exceptions.PreventUpdate
        if not contents_list or not contents_list[0]:
            raise dash.exceptions.PreventUpdate
        ctx = get_current_ctx()
        if ctx is None:
            return dash.no_update, [toast_error("Chưa đăng nhập.")]
        tid = int(trig["index"])
        fname = str(names_list[0] if names_list and names_list[0] else "attachment.bin")
        rep_id = int(reply_vals[0]) if reply_vals and reply_vals[0] else None
        res = add_ticket_comment(
            ctx,
            OpsTicketCommentDTO(
                ticket_id=tid,
                body="",
                reply_to_comment_id=rep_id,
                attachment_name=fname,
                attachment_b64=str(contents_list[0]),
                silent=True,
            ),
        )
        if not res.ok:
            return dash.no_update, [toast_error(str(res.message))]
        return int(tick or 0) + 1, dash.no_update

    @callback(
        Output(refresh_store_id, "data", allow_duplicate=True),
        Output(toast_slot_id, "sendNotifications", allow_duplicate=True),
        Input({"type": f"{prefix}-cmt-del-btn", "index": ALL}, "n_clicks"),
        State(refresh_store_id, "data"),
        prevent_initial_call=True,
    )
    def _soft_delete_chat_msg(
        n_clicks: list[int | None] | None,
        tick: int | None,
    ) -> tuple[Any, Any]:
        if not any(c for c in (n_clicks or []) if c):
            raise dash.exceptions.PreventUpdate
        trig = dash.callback_context.triggered_id
        ctx = get_current_ctx()
        if not isinstance(trig, dict) or trig.get("index") is None or ctx is None:
            raise dash.exceptions.PreventUpdate
        res = soft_delete_ticket_comment(ctx, comment_id=int(trig["index"]))
        if not res.ok:
            return dash.no_update, [toast_error(str(res.message))]
        return int(tick or 0) + 1, dash.no_update


# ---------------------------------------------------------------------------
# Task 1008 — Bảng tổng hợp (Server-side Pagination) & Bảng Kanban điều phối
# ---------------------------------------------------------------------------

KANBAN_COLUMNS: tuple[dict[str, Any], ...] = (
    {
        "key": "TRIAGED",
        "title": "Mới / Đã phân loại",
        "statuses": ("NEW", "TRIAGED"),
        "target_status": "TRIAGED",
        "color": "blue",
    },
    {
        "key": "IN_PROGRESS",
        "title": "Đang xử lý",
        "statuses": ("IN_PROGRESS", "FIXED"),
        "target_status": "IN_PROGRESS",
        "color": "orange",
    },
    {
        "key": "BLOCKED",
        "title": "Vướng mắc",
        "statuses": ("BLOCKED",),
        "target_status": "BLOCKED",
        "color": "red",
    },
    {
        "key": "PENDING_APPROVAL",
        "title": "Chờ nghiệm thu",
        "statuses": ("PENDING_APPROVAL",),
        "target_status": "PENDING_APPROVAL",
        "color": "indigo",
    },
    {
        "key": "VERIFIED",
        "title": "Đã nghiệm thu / Đóng",
        "statuses": ("VERIFIED", "CLOSED"),
        "target_status": "VERIFIED",
        "color": "green",
    },
)

_QUICK_NEXT_STEP: dict[str, tuple[str, str]] = {
    "NEW": ("TRIAGED", "Phân loại"),
    "TRIAGED": ("IN_PROGRESS", "Bắt đầu"),
    "IN_PROGRESS": ("PENDING_APPROVAL", "Trình duyệt"),
    "FIXED": ("PENDING_APPROVAL", "Trình duyệt"),
    "BLOCKED": ("IN_PROGRESS", "Tiếp tục"),
}


def _build_ticket_filter_dto(
    *,
    team_code: str | None,
    status: str | None,
    source: str | None,
    search: str | None,
    view_mode: str | None,
    due_scope: str | None,
    page: int | None = None,
    page_size: int = 20,
    limit: int = 120,
    tree_mode: bool = False,
) -> OpsSupportTicketFilterDTO:
    st_val = cast(TicketStatusLit, status) if status in VALID_TICKET_STATUSES else None
    vm_val = view_mode if view_mode in ("all", "mine", "reported", "assigned", "pending_approval") else "all"
    ds_upper = str(due_scope).strip().upper() if due_scope else None
    ds_val = ds_upper if ds_upper in ("OVERDUE", "DUE_SOON", "NO_DUE") else None
    return OpsSupportTicketFilterDTO(
        team_code=team_code or None,
        status=st_val,
        source=source or None,
        search=search or None,
        view_mode=vm_val,
        due_scope=ds_val,
        page=page,
        page_size=page_size,
        limit=limit,
        tree_mode=tree_mode,
    )


def render_tickets_table_view(
    ctx: Ctx | None,
    *,
    team_code: str | None,
    status: str | None,
    source: str | None,
    search: str | None,
    view_mode: str | None = "all",
    due_scope: str | None = None,
    page: int = 1,
    page_size: int = 20,
    row_btn_type: str = "ops-tkt-open-drawer",
) -> tuple[Any, dict[str, Any]]:
    """Render danh sách phiếu dạng bảng dmc.Table có phân trang theo việc cha & thụt cấp việc con."""
    safe_page = max(1, int(page or 1))
    safe_size = max(1, min(100, int(page_size or 20)))
    if ctx is None:
        return (
            empty_state("Chưa đăng nhập", description="Vui lòng đăng nhập để xem danh sách phiếu."),
            {"total": 0, "page": 1, "page_size": safe_size, "total_pages": 1, "count": 0},
        )
    flt = _build_ticket_filter_dto(
        team_code=team_code,
        status=status,
        source=source,
        search=search,
        view_mode=view_mode,
        due_scope=due_scope,
        page=safe_page,
        page_size=safe_size,
        tree_mode=True,
    )
    res = list_support_tickets(ctx, flt)
    if not res.ok:
        return (
            error_state(res.message or "Không tải được danh sách phiếu."),
            {"total": 0, "page": 1, "page_size": safe_size, "total_pages": 1, "count": 0},
        )
    data = res.data or {}
    items: list[dict[str, Any]] = list(data.get("items") or [])
    total = int(data.get("total") or 0)
    cur_page = int(data.get("page") or safe_page)
    total_pages = max(1, int(data.get("total_pages") or 1))
    meta = {
        "total": total,
        "page": cur_page,
        "page_size": safe_size,
        "total_pages": total_pages,
        "count": len(items),
    }
    if not items:
        return (
            empty_state(
                "Không có phiếu phù hợp bộ lọc",
                description="Thử thay đổi bộ lọc hoặc tạo Bug / Giao việc mới.",
            ),
            meta,
        )

    body_rows: list[Any] = []
    for item in items:
        tid = int(item["id"])
        st = str(item.get("status") or "NEW")
        s_label, s_color, s_icon = STATUS_META.get(st, (st, "gray", "lucide:circle"))
        prio = str(item.get("priority") or "P3")
        p_label, p_color, p_icon = PRIORITY_META.get(prio, (prio, "gray", "lucide:minus"))
        kind = str(item.get("ticket_kind") or "BUG")
        chk_tot = int(item.get("checklist_total") or 0)
        chk_done = int(item.get("checklist_done") or 0)
        sub_tot = int(item.get("subtask_total") or 0)
        sub_done = int(item.get("subtask_done") or 0)
        pct = int(item.get("progress_pct") or 0)

        code_bits: list[Any] = [dmc.Text(item.get("ticket_code") or f"INC-{tid}", size="xs", fw=600, className="rh-code")]
        if kind == "TASK":
            code_bits.append(meta_badge(*KIND_META["TASK"]))

        due_bits: list[Any] = []
        if item.get("due_date"):
            due_bits.append(dmc.Text(str(item["due_date"]), size="xs", className="rh-code"))
        if item.get("is_overdue"):
            due_bits.append(meta_badge("Quá hạn", "red", "lucide:alarm-clock"))
        if not due_bits:
            due_bits.append(dmc.Text("—", size="xs", c="dimmed"))

        prog_parts = [f"{pct}%"]
        if chk_tot > 0:
            prog_parts.append(f"Mục {chk_done}/{chk_tot}")
        if sub_tot > 0:
            prog_parts.append(f"Con {sub_done}/{sub_tot}")

        depth = int(item.get("tree_depth") or 0)
        is_child = depth > 0
        title_txt = f"↳ {item.get('title') or '(Không có tiêu đề)'}" if is_child else (item.get("title") or "(Không có tiêu đề)")
        body_rows.append(
            dmc.TableTr(
                [
                    dmc.TableTd(dmc.Stack(code_bits, gap=2)),
                    dmc.TableTd(
                        dmc.Button(
                            title_txt,
                            id={"type": row_btn_type, "index": tid},
                            variant="subtle",
                            color="blue",
                            size="xs",
                            justify="flex-start",
                            style={"paddingLeft": f"{min(depth, 4) * 16 + 4}px"} if is_child else None,
                            className="ops-tbl-title-btn",
                        )
                    ),
                    dmc.TableTd(
                        dmc.Group(
                            [
                                dmc.Badge(item.get("team_code") or "—", size="xs", variant="outline", color="blue"),
                                meta_badge(p_label, p_color, p_icon),
                            ],
                            gap=4,
                            wrap="wrap",
                        )
                    ),
                    dmc.TableTd(meta_badge(s_label, s_color, s_icon)),
                    dmc.TableTd(
                        dmc.Stack(
                            [
                                dmc.Text(f"XL: {item.get('assignee_username') or 'Chưa giao'}", size="xs"),
                                dmc.Text(f"Duyệt: {item.get('approver_username') or '—'}", size="xs", c="dimmed"),
                            ],
                            gap=2,
                        )
                    ),
                    dmc.TableTd(dmc.Text(" · ".join(prog_parts), size="xs")),
                    dmc.TableTd(dmc.Stack(due_bits, gap=2)),
                    dmc.TableTd(dmc.Text(format_short_dt(item.get("updated_at")), size="xs", c="dimmed")),
                ]
            )
        )

    table = dmc.Table(
        [
            dmc.TableThead(
                dmc.TableTr(
                    [
                        dmc.TableTh("Mã phiếu"),
                        dmc.TableTh("Tiêu đề"),
                        dmc.TableTh("Team / Ưu tiên"),
                        dmc.TableTh("Trạng thái"),
                        dmc.TableTh("Phụ trách"),
                        dmc.TableTh("Tiến độ"),
                        dmc.TableTh("Hạn xử lý"),
                        dmc.TableTh("Cập nhật"),
                    ]
                )
            ),
            dmc.TableTbody(body_rows),
        ],
        striped=True,
        highlightOnHover=True,
        withTableBorder=True,
        verticalSpacing="xs",
        horizontalSpacing="sm",
    )
    return html.Div(table, className="ops-table-wrap"), meta


def render_tickets_kanban_board(
    ctx: Ctx | None,
    *,
    team_code: str | None,
    status: str | None,
    source: str | None,
    search: str | None,
    view_mode: str | None = "all",
    due_scope: str | None = None,
    card_btn_type: str = "ops-tkt-open-drawer",
    step_btn_type: str = "ops-tkt-kb-step",
) -> tuple[Any, dict[str, Any]]:
    """Render bảng Kanban 5 cột với thẻ kéo-thả HTML5 và nút chuyển nhanh 1 chạm."""
    if ctx is None:
        return empty_state("Chưa đăng nhập", description="Vui lòng đăng nhập để xem bảng Kanban."), {"count": 0}
    flt = _build_ticket_filter_dto(
        team_code=team_code,
        status=status,
        source=source,
        search=search,
        view_mode=view_mode,
        due_scope=due_scope,
        page=None,
        limit=200,
    )
    res = list_support_tickets(ctx, flt)
    if not res.ok:
        return error_state(res.message or "Không tải được bảng Kanban."), {"count": 0}
    items: list[dict[str, Any]] = list((res.data or {}).get("items") or [])
    if not items:
        return (
            empty_state(
                "Chưa có phiếu nào trên bảng Kanban",
                description="Thay đổi bộ lọc hoặc tạo Bug / Giao việc mới.",
            ),
            {"count": 0},
        )

    by_col: dict[str, list[dict[str, Any]]] = {c["key"]: [] for c in KANBAN_COLUMNS}
    for item in items:
        st = str(item.get("status") or "NEW")
        for col in KANBAN_COLUMNS:
            if st in col["statuses"]:
                by_col[col["key"]].append(item)
                break

    col_nodes: list[Any] = []
    for col in KANBAN_COLUMNS:
        col_items = by_col[col["key"]]
        cards: list[Any] = []
        for item in col_items:
            tid = int(item["id"])
            st = str(item.get("status") or "NEW")
            rv = int(item.get("row_version") or 1)
            prio = str(item.get("priority") or "P3")
            p_label, p_color, p_icon = PRIORITY_META.get(prio, (prio, "gray", "lucide:minus"))
            kind = str(item.get("ticket_kind") or "BUG")
            badges: list[Any] = [
                dmc.Text(item.get("ticket_code") or f"INC-{tid}", size="xs", fw=600, className="rh-code"),
                meta_badge(p_label, p_color, p_icon),
            ]
            if kind == "TASK":
                badges.append(meta_badge(*KIND_META["TASK"]))
            if item.get("is_overdue"):
                badges.append(meta_badge("Quá hạn", "red", "lucide:alarm-clock"))

            meta_parts: list[str] = [str(item.get("team_code") or "—")]
            if item.get("assignee_username"):
                meta_parts.append(f"XL: {item['assignee_username']}")
            if item.get("due_date"):
                meta_parts.append(f"Hạn: {item['due_date']}")
            chk_tot = int(item.get("checklist_total") or 0)
            if chk_tot > 0:
                meta_parts.append(f"{item.get('checklist_done', 0)}/{chk_tot}")
            meta_parts.append(f"{int(item.get('progress_pct') or 0)}%")

            card_children: list[Any] = [
                dmc.Group(badges, gap=4, wrap="wrap"),
                dmc.Button(
                    item.get("title") or "(Không có tiêu đề)",
                    id={"type": card_btn_type, "index": tid},
                    variant="subtle",
                    size="xs",
                    justify="flex-start",
                    className="ops-kanban-card-title",
                ),
                dmc.Text(" · ".join(meta_parts), size="xs", c="dimmed"),
            ]
            quick = _QUICK_NEXT_STEP.get(st)
            if quick and st not in IMMUTABLE_STATUSES:
                next_st, next_label = quick
                card_children.append(
                    dmc.Group(
                        [
                            dmc.Button(
                                next_label,
                                id={"type": step_btn_type, "index": f"{tid}|{st}|{next_st}|{rv}"},
                                size="xs",
                                variant="light",
                                color=col["color"],
                                rightSection=DashIconify(icon="lucide:arrow-right", width=12),
                            )
                        ],
                        justify="flex-end",
                    )
                )

            card_attrs: dict[str, Any] = {
                "data-ticket-id": str(tid),
                "data-status": st,
                "data-row-version": str(rv),
            }
            cards.append(
                html.Div(
                    dmc.Stack(card_children, gap=6),
                    className="ops-kanban-card",
                    draggable="true",
                    **card_attrs,
                )
            )

        if not cards:
            cards.append(dmc.Text("Chưa có phiếu", size="xs", c="dimmed", ta="center", py="sm"))

        col_attrs: dict[str, Any] = {"data-target-status": col["target_status"], "data-col-key": col["key"]}
        col_nodes.append(
            html.Div(
                [
                    dmc.Group(
                        [
                            dmc.Text(col["title"], size="xs", fw=600),
                            dmc.Badge(str(len(col_items)), size="xs", variant="light", color=col["color"]),
                        ],
                        justify="space-between",
                        className="ops-kanban-col-head",
                    ),
                    html.Div(cards, className="ops-kanban-col-body"),
                ],
                className="ops-kanban-col",
                **col_attrs,
            )
        )

    return html.Div(col_nodes, className="ops-kanban-board"), {"count": len(items)}


def handle_kanban_drop_transition(
    ctx: Ctx | None,
    *,
    ticket_id: int,
    from_status: str,
    target_status: str,
    row_version: int,
) -> dict[str, Any]:
    """Xử lý kéo-thả / chuyển nhanh Kanban: giữ nguyên State Machine & RBAC server-side."""
    if ctx is None:
        return {"ok": False, "action": "error", "code": "AUTH_REQUIRED", "message": "Chưa đăng nhập."}
    src = (from_status or "").strip().upper()
    dst = (target_status or "").strip().upper()
    if not dst or dst == src:
        return {"ok": True, "action": "noop", "message": "Phiếu đã ở trạng thái này."}

    allowed = allowed_next_statuses(src)
    if dst in allowed:
        if dst == "BLOCKED":
            return {
                "ok": True,
                "action": "open_reason_modal",
                "mode": "BLOCKED",
                "ticket_id": int(ticket_id),
                "target_status": "BLOCKED",
                "row_version": int(row_version),
            }
        if src == "PENDING_APPROVAL" and dst == "IN_PROGRESS":
            return {
                "ok": True,
                "action": "open_reason_modal",
                "mode": "REJECT_APPROVAL",
                "ticket_id": int(ticket_id),
                "target_status": "IN_PROGRESS",
                "row_version": int(row_version),
            }

    res = transition_support_ticket(
        ctx,
        OpsTicketTransitionDTO(
            ticket_id=int(ticket_id),
            to_status=cast(TicketStatusLit, dst),
            expected_row_version=int(row_version),
        ),
    )
    if not res.ok:
        return {
            "ok": False,
            "action": "error",
            "code": res.code,
            "message": res.message,
        }
    return {
        "ok": True,
        "action": "done",
        "message": res.message or "Đã chuyển trạng thái phiếu.",
        "data": res.data,
    }


# ---------------------------------------------------------------------------
# Task 1009 — Lịch tháng xử lý Bug (7 cột T2–CN) & Popover +N mục
# ---------------------------------------------------------------------------

_CAL_WEEKDAYS: tuple[str, ...] = ("T2", "T3", "T4", "T5", "T6", "T7", "CN")
_CAL_EVENT_PREFIX: dict[str, tuple[str, str]] = {
    "START": ("▶", "kind-start"),
    "DUE": ("◆", "kind-due"),
    "SAME_DAY": ("◈", "kind-same"),
}
_CAL_STAT_ORDER: tuple[tuple[str, str], ...] = (
    ("ALL", "Tất cả"),
    ("TRIAGED", "Đã phân loại"),
    ("IN_PROGRESS", "Đang xử lý"),
    ("BLOCKED", "Bị chặn"),
    ("PENDING_APPROVAL", "Chờ duyệt"),
    ("VERIFIED", "Đã kiểm tra"),
    ("CLOSED", "Đã đóng"),
)


def _render_cal_event_button(
    ev: dict[str, Any],
    *,
    day_iso: str,
    idx: int,
    slot_tag: str,
    card_btn_type: str,
) -> Any:
    tid = int(ev["ticket_id"])
    kind = str(ev.get("kind") or "DUE")
    sym, kind_cls = _CAL_EVENT_PREFIX.get(kind, ("◆", "kind-due"))
    over_cls = " is-overdue" if ev.get("is_overdue") else ""
    code = str(ev.get("ticket_code") or f"INC-{tid}")
    title = str(ev.get("title") or "")
    return html.Button(
        f"{sym} {code} · {title}",
        id={"type": card_btn_type, "index": f"{tid}|{slot_tag}|{day_iso}|{kind}|{idx}"},
        n_clicks=0,
        title=f"{code}: {title}",
        className=f"ops-cal-badge {kind_cls}{over_cls}",
    )


def render_tickets_calendar_view(
    ctx: Ctx | None,
    *,
    year: int | None = None,
    month: int | None = None,
    team_code: str | None = None,
    status: str | None = None,
    source: str | None = None,
    search: str | None = None,
    view_mode: str | None = "all",
    card_btn_type: str = "ops-tkt-open-drawer",
    status_btn_type: str = "ops-tkt-cal-status",
    nav_btn_type: str = "ops-tkt-cal-nav",
) -> tuple[Any, dict[str, Any]]:
    """Render Lịch tháng 7 cột T2–CN với card thống kê tháng & Popover +N mục."""
    ref_today = today_vn()
    y = int(year) if year else ref_today.year
    m = int(month) if month else ref_today.month
    if ctx is None:
        return empty_state("Chưa đăng nhập", description="Vui lòng đăng nhập để xem lịch xử lý."), {
            "year": y,
            "month": m,
            "month_ticket_count": 0,
        }

    vm_val = view_mode if view_mode in ("all", "mine", "reported", "assigned", "pending_approval") else "all"
    res = get_bug_calendar_month(
        ctx,
        year=y,
        month=m,
        team_code=team_code or None,
        status=status if status in VALID_TICKET_STATUSES else None,
        source=source or None,
        search=search or None,
        view_mode=vm_val,
    )
    if not res.ok:
        return error_state(res.message or "Không tải được lịch xử lý."), {"year": y, "month": m, "month_ticket_count": 0}

    cal = res.data or {}
    events_by_date: dict[str, list[dict[str, Any]]] = cal.get("events_by_date") or {}
    status_counts: dict[str, int] = cal.get("status_counts") or {}
    weeks: list[list[dict[str, Any]]] = cal.get("weeks") or []
    cur_status = status if status in VALID_TICKET_STATUSES else "ALL"

    header = dmc.Group(
        [
            dmc.Group(
                [
                    dmc.ActionIcon(
                        DashIconify(icon="lucide:chevron-left", width=15),
                        id={"type": nav_btn_type, "index": "prev"},
                        variant="light",
                        color="blue",
                        size="sm",
                        **{"aria-label": "Tháng trước"},
                    ),
                    dmc.Button("Hôm nay", id={"type": nav_btn_type, "index": "today"}, size="xs", variant="light", color="blue"),
                    dmc.ActionIcon(
                        DashIconify(icon="lucide:chevron-right", width=15),
                        id={"type": nav_btn_type, "index": "next"},
                        variant="light",
                        color="blue",
                        size="sm",
                        **{"aria-label": "Tháng sau"},
                    ),
                    dmc.Text(str(cal.get("label") or f"Tháng {m:02d}/{y}"), fw=700, size="sm"),
                ],
                gap="xs",
            ),
            dmc.Group(
                [
                    dmc.Text("▶ Bắt đầu", size="xs", c="dimmed"),
                    dmc.Text("◆ Hết hạn", size="xs", c="dimmed"),
                    dmc.Text("◈ Cùng ngày", size="xs", c="dimmed"),
                ],
                gap="sm",
            ),
        ],
        justify="space-between",
        className="ops-cal-header",
    )

    stat_cards: list[Any] = []
    for st_key, st_label in _CAL_STAT_ORDER:
        cnt = int(status_counts.get(st_key, 0))
        is_act = cur_status == st_key
        badge_color = "blue" if st_key == "ALL" else STATUS_META.get(st_key, (st_label, "gray", ""))[1]
        stat_cards.append(
            html.Button(
                [
                    dmc.Text(st_label, size="xs", fw=600),
                    dmc.Badge(str(cnt), size="xs", variant="filled" if is_act else "light", color=badge_color),
                ],
                id={"type": status_btn_type, "index": st_key},
                n_clicks=0,
                className=f"ops-cal-stat-card{' is-active' if is_act else ''}",
            )
        )

    grid_cells: list[Any] = [html.Div(dow, className="ops-cal-dow") for dow in _CAL_WEEKDAYS]
    for wk in weeks:
        for cell in wk:
            day_iso = str(cell["iso"])
            day_events = events_by_date.get(day_iso, [])
            cell_children: list[Any] = [dmc.Text(str(cell["day"]), className="ops-cal-day-num")]
            for idx, ev in enumerate(day_events[:3]):
                cell_children.append(
                    _render_cal_event_button(
                        ev,
                        day_iso=day_iso,
                        idx=idx,
                        slot_tag="cell",
                        card_btn_type=card_btn_type,
                    )
                )
            if len(day_events) > 3:
                pop_items = [
                    _render_cal_event_button(
                        ev,
                        day_iso=day_iso,
                        idx=idx,
                        slot_tag="pop",
                        card_btn_type=card_btn_type,
                    )
                    for idx, ev in enumerate(day_events)
                ]
                cell_children.append(
                    dmc.Popover(
                        [
                            dmc.PopoverTarget(
                                dmc.Button(
                                    f"+{len(day_events) - 3} mục",
                                    size="compact-xs",
                                    variant="light",
                                    color="blue",
                                    radius="xl",
                                    className="ops-cal-more-btn",
                                )
                            ),
                            dmc.PopoverDropdown(
                                dmc.Stack(
                                    [
                                        dmc.Text(f"Ngày {day_iso} ({len(day_events)} mục)", size="xs", fw=600),
                                        *pop_items,
                                    ],
                                    gap=4,
                                )
                            ),
                        ],
                        width=280,
                        position="bottom-start",
                        withArrow=True,
                    )
                )

            cls = "ops-cal-cell"
            if not cell.get("in_month"):
                cls += " is-outside"
            if cell.get("is_today"):
                cls += " is-today"
            cell_attrs: dict[str, Any] = {"data-cal-date": day_iso}
            grid_cells.append(html.Div(cell_children, className=cls, **cell_attrs))

    wrap = html.Div(
        [
            header,
            html.Div(stat_cards, className="ops-cal-stats"),
            html.Div(grid_cells, className="ops-cal-grid"),
        ],
        className="ops-cal-wrap",
    )
    return wrap, {
        "year": int(cal.get("year") or y),
        "month": int(cal.get("month") or m),
        "prev_ym": cal.get("prev_ym"),
        "next_ym": cal.get("next_ym"),
        "month_ticket_count": int(cal.get("month_ticket_count") or 0),
        "status_counts": status_counts,
    }


# ---------------------------------------------------------------------------
# Task 1010 — Tab Báo cáo tiến độ & KPI luồng Bug (tuân thủ BR-14)
# ---------------------------------------------------------------------------


def render_bug_report_dashboard_content(
    ctx: Ctx | None,
    *,
    team_code: str | None = None,
    status: str | None = None,
    source: str | None = None,
    view_mode: str | None = "all",
    from_date: str | None = None,
    to_date: str | None = None,
    dark_mode: bool = False,
    open_btn_type: str = "ops-rpt-open-tkt",
) -> Any:
    """Render 4 thẻ KPI, biểu đồ Team/Status và danh sách quá hạn click mở chi tiết."""
    if ctx is None:
        return empty_state("Chưa đăng nhập", description="Vui lòng đăng nhập để xem báo cáo.")

    vm_val = view_mode if view_mode in ("all", "mine", "reported", "assigned", "pending_approval") else "all"
    res = get_bug_report_summary(
        ctx,
        team_code=team_code or None,
        status=status if status in VALID_TICKET_STATUSES else None,
        source=source or None,
        view_mode=vm_val,
        from_date=from_date or None,
        to_date=to_date or None,
    )
    if not res.ok:
        return error_state(res.message or "Không tải được báo cáo tiến độ.")

    data = res.data or {}
    kpi = data.get("kpi") or {}
    by_team: list[dict[str, Any]] = list(data.get("by_team") or [])
    by_status: list[dict[str, Any]] = list(data.get("by_status") or [])
    overdue_items: list[dict[str, Any]] = list(data.get("overdue_items") or [])

    total = int(kpi.get("total") or 0)
    completed_cnt = int(kpi.get("completed_cnt") or 0)
    completion_pct = float(kpi.get("completion_pct") or 0.0)
    overdue_cnt = int(kpi.get("overdue_cnt") or 0)
    mttr = float(kpi.get("avg_resolution_hours") or 0.0)

    kpi_grid = html.Div(
        [
            kpi_card("Tổng số phiếu", total, tone="primary", icon="lucide:layers", size="sm"),
            kpi_card(
                "Đã nghiệm thu",
                completed_cnt,
                tone="green",
                meta=f"MTTR TB: {mttr} giờ",
                icon="lucide:check-circle-2",
                size="sm",
            ),
            kpi_card(
                "Tỷ lệ hoàn thành",
                f"{completion_pct}%",
                tone="blue",
                meta="VERIFIED / CLOSED",
                icon="lucide:percent",
                size="sm",
            ),
            kpi_card(
                "Đang quá hạn",
                overdue_cnt,
                tone="crit" if overdue_cnt > 0 else "primary",
                meta="Theo ngày giờ VN",
                icon="lucide:alarm-clock",
                size="sm",
            ),
        ],
        className="ops-rpt-kpi-grid",
    )

    team_preview = {
        "columns": [
            {"name": "team", "label": "Team", "well_role": "X", "data_type": "STRING"},
            {"name": "total", "label": "Tổng phiếu", "well_role": "Y", "data_type": "NUMBER"},
            {"name": "completed", "label": "Hoàn thành", "well_role": "Y", "data_type": "NUMBER"},
            {"name": "overdue", "label": "Quá hạn", "well_role": "Y", "data_type": "NUMBER"},
        ],
        "rows": [
            {
                "team": str(r.get("team_label") or r.get("team_code") or "—"),
                "total": int(r.get("total") or 0),
                "completed": int(r.get("completed") or 0),
                "overdue": int(r.get("overdue") or 0),
            }
            for r in by_team
        ],
    }
    status_preview = {
        "columns": [
            {"name": "status_label", "label": "Trạng thái", "well_role": "X", "data_type": "STRING"},
            {"name": "count", "label": "Số phiếu", "well_role": "Y", "data_type": "NUMBER"},
        ],
        "rows": [
            {
                "status_label": STATUS_META.get(str(r.get("status")), (str(r.get("status")),))[0],
                "count": int(r.get("count") or 0),
            }
            for r in by_status
        ],
    }

    charts_grid = html.Div(
        [
            dmc.Paper(
                dmc.Stack(
                    [
                        dmc.Text("Phân bổ tiến độ theo Team", size="sm", fw=600),
                        render_semantic_visual(
                            {"visual_type": "BAR", "height_preset": "S", "code": "ops_rpt_team"},
                            team_preview,
                            dark_mode=dark_mode,
                        ),
                    ],
                    gap="xs",
                ),
                withBorder=True,
                p="sm",
                radius="md",
            ),
            dmc.Paper(
                dmc.Stack(
                    [
                        dmc.Text("Tỷ trọng theo Trạng thái", size="sm", fw=600),
                        render_semantic_visual(
                            {"visual_type": "DONUT", "height_preset": "S", "code": "ops_rpt_status"},
                            status_preview,
                            dark_mode=dark_mode,
                        ),
                    ],
                    gap="xs",
                ),
                withBorder=True,
                p="sm",
                radius="md",
            ),
        ],
        className="ops-rpt-charts-grid",
    )

    if overdue_items:
        over_rows = [
            dmc.TableTr(
                [
                    dmc.TableTd(dmc.Text(str(it.get("ticket_code") or f"INC-{it['id']}"), size="xs", fw=600, className="rh-code")),
                    dmc.TableTd(
                        dmc.Button(
                            str(it.get("title") or "(Không có tiêu đề)"),
                            id={"type": open_btn_type, "index": int(it["id"])},
                            variant="subtle",
                            size="xs",
                            justify="flex-start",
                            className="ops-tbl-title-btn",
                        )
                    ),
                    dmc.TableTd(dmc.Badge(str(it.get("team_code") or "—"), size="xs", variant="outline", color="blue")),
                    dmc.TableTd(meta_badge(*PRIORITY_META.get(str(it.get("priority") or "P3"), ("P3", "blue", "lucide:minus")))),
                    dmc.TableTd(dmc.Text(str(it.get("assignee_username") or "Chưa giao"), size="xs")),
                    dmc.TableTd(dmc.Text(str(it.get("due_date") or "—"), size="xs", className="rh-code")),
                ]
            )
            for it in overdue_items
        ]
        overdue_node: Any = html.Div(
            dmc.Table(
                [
                    dmc.TableThead(
                        dmc.TableTr(
                            [
                                dmc.TableTh("Mã phiếu"),
                                dmc.TableTh("Tiêu đề (bấm để xem chi tiết)"),
                                dmc.TableTh("Team"),
                                dmc.TableTh("Ưu tiên"),
                                dmc.TableTh("Người xử lý"),
                                dmc.TableTh("Hạn xử lý"),
                            ]
                        )
                    ),
                    dmc.TableTbody(over_rows),
                ],
                striped=True,
                highlightOnHover=True,
                withTableBorder=True,
                verticalSpacing="xs",
                horizontalSpacing="sm",
            ),
            className="ops-table-wrap",
        )
    else:
        overdue_node = empty_state(
            "Không có phiếu quá hạn",
            description="Không có phiếu nào trễ hạn theo điều kiện lọc hiện tại.",
        )

    overdue_panel = dmc.Paper(
        dmc.Stack(
            [
                dmc.Group(
                    [
                        dmc.Text("Danh sách phiếu đang quá hạn", size="sm", fw=600),
                        dmc.Badge(str(len(overdue_items)), size="xs", color="red" if overdue_items else "gray", variant="light"),
                    ],
                    justify="space-between",
                ),
                overdue_node,
            ],
            gap="xs",
        ),
        withBorder=True,
        p="sm",
        radius="md",
    )

    return dmc.Stack([kpi_grid, charts_grid, overdue_panel], gap="sm")
