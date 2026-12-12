"""Component dùng chung hiển thị Phiếu sự cố: Stepper tiến độ, Chi tiết, Lightbox & Chat hội thoại (Task 1004)."""

from __future__ import annotations

from typing import Any

import dash_mantine_components as dmc
from dash import dcc, html
from dash_iconify import DashIconify

from app.core.context import Ctx
from app.schemas.ops_incident import VALID_TICKET_PRIORITIES, VALID_TICKET_STATUSES, OpsSupportTicketFilterDTO
from app.services.ops_incident import get_support_ticket_detail, list_support_tickets
from app.ui.components.empty_state import empty_state
from app.ui.components.error_state import error_state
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

_STEP_ORDER: tuple[str, ...] = ("NEW", "TRIAGED", "IN_PROGRESS", "FIXED", "VERIFIED", "CLOSED")


def meta_badge(text: str, color: str, icon: str) -> dmc.Badge:
    return dmc.Badge(
        text,
        color=color,
        variant="light",
        size="sm",
        leftSection=DashIconify(icon=icon, width=12),
    )


def render_status_stepper(status: str) -> dmc.Box:
    """Hiển thị thanh tiến độ 6 bước trực quan cho người dùng & admin."""
    active_idx = _STEP_ORDER.index(status) if status in _STEP_ORDER else 0
    if status == "CLOSED":
        active_idx = len(_STEP_ORDER)
    steps = [
        dmc.StepperStep(label="Tiếp nhận", description="Mới gửi"),
        dmc.StepperStep(label="Phân loại", description="Chia team"),
        dmc.StepperStep(label="Đang xử lý", description="Kỹ thuật sửa"),
        dmc.StepperStep(label="Đã sửa", description="Hoàn tất fix"),
        dmc.StepperStep(label="Kiểm tra", description="Xác nhận OK"),
    ]
    return dmc.Box(
        dmc.Stack(
            [
                dmc.Group(
                    [
                        dmc.Text("Tiến độ xử lý", size="xs", fw=600, c="dimmed"),
                        meta_badge(*STATUS_META.get(status, (status, "gray", "lucide:circle"))),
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


def render_tickets_master_list(
    ctx: Ctx | None,
    *,
    team_code: str | None,
    status: str | None,
    source: str | None,
    search: str | None,
    selected_id: int | None,
    only_mine: bool = False,
    row_type: str = "ops-tkt-row",
    retry_id: str = "ops-tkt-refresh-btn",
    empty_title: str = "Chưa có phiếu báo lỗi nào",
) -> tuple[Any, dict[str, Any]]:
    """Dựng danh sách phiếu sự cố dùng chung cho /ops-incidents và /my-incidents."""
    if ctx is None:
        return empty_state("Chưa đăng nhập", "Vui lòng đăng nhập để xem phản hồi lỗi."), {"count": 0}

    dto = OpsSupportTicketFilterDTO(
        team_code=team_code or None,
        status=status or None,
        source=source or None,
        search=(search or "").strip() or None,
        limit=100,
    )
    res = list_support_tickets(ctx, dto, only_mine=only_mine)
    if not res.ok or not isinstance(res.data, dict):
        return error_state("Không tải được danh sách phiếu", res.message, retry_id=retry_id), {"count": 0}

    items = list(res.data.get("items") or [])
    if not items:
        return (
            empty_state(
                empty_title,
                "Dùng nút Báo lỗi trên thanh tiêu đề để gửi phản hồi kèm ảnh chụp màn hình.",
                icon="lucide:life-buoy",
            ),
            {"count": 0, "first_id": None, "visible_ids": []},
        )

    rows: list[Any] = []
    for item in items:
        tid = int(item["id"])
        is_sel = selected_id is not None and tid == int(selected_id)
        prio = str(item.get("priority") or "P3")
        st = str(item.get("status") or "NEW")
        p_label, p_color, p_icon = PRIORITY_META.get(prio, (prio, "gray", "lucide:circle"))
        s_label, s_color, s_icon = STATUS_META.get(st, (st, "gray", "lucide:circle"))

        sub_meta: list[Any] = [
            dmc.Text(item.get("ticket_code") or f"INC-{tid}", size="xs", fw=600, className="rh-code"),
            meta_badge(p_label, p_color, p_icon),
            meta_badge(s_label, s_color, s_icon),
        ]
        if item.get("team_code"):
            sub_meta.append(dmc.Badge(f"Team {item['team_code']}", size="xs", variant="outline", color="blue"))

        footer_parts = [f"Gửi bởi {item.get('reporter_username') or '—'}"]
        if item.get("assignee_username"):
            footer_parts.append(f"Xử lý: {item['assignee_username']}")
        if item.get("request_id"):
            footer_parts.append(f"Mã lỗi: {item['request_id']}")
        if int(item.get("attachment_count") or 0) > 0:
            footer_parts.append(f"{item['attachment_count']} ảnh")
        if int(item.get("comment_count") or 0) > 0:
            footer_parts.append(f"{item['comment_count']} trao đổi")
        footer_parts.append(format_short_dt(item.get("updated_at")))

        rows.append(
            html.Button(
                dmc.Stack(
                    [
                        dmc.Group(sub_meta, gap="xs", wrap="wrap"),
                        dmc.Text(item.get("title") or "(Không có tiêu đề)", size="sm", fw=600, lineClamp=2),
                        dmc.Text(" · ".join(footer_parts), size="xs", c="dimmed"),
                    ],
                    gap=4,
                ),
                id={"type": row_type, "index": tid},
                n_clicks=0,
                className=f"ops-list-item{' is-selected' if is_sel else ''}",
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
) -> dmc.Stack:
    """Khung Chat trao đổi dạng hội thoại phân biệt Tôi vs Team hỗ trợ."""
    if comments:
        bubbles: list[Any] = []
        for c in comments:
            author = str(c.get("author_username") or "")
            is_mine = author == current_username
            bubbles.append(
                html.Div(
                    dmc.Stack(
                        [
                            dmc.Group(
                                [
                                    dmc.Text(
                                        "Bạn" if is_mine else f"{author} (Team hỗ trợ)",
                                        size="xs",
                                        fw=600,
                                        c="blue" if is_mine else "dimmed",
                                    ),
                                    dmc.Text(format_short_dt(c.get("created_at")), size="xs", c="dimmed"),
                                ],
                                justify="space-between",
                                gap="sm",
                            ),
                            dmc.Text(str(c.get("body") or ""), size="sm", style={"whiteSpace": "pre-wrap"}),
                        ],
                        gap=4,
                    ),
                    className=f"ops-chat-msg {'ops-chat-msg-mine' if is_mine else 'ops-chat-msg-team'}",
                )
            )
        thread_box: Any = html.Div(bubbles, className="ops-chat-thread")
    else:
        thread_box = html.Div(
            dmc.Text("Chưa có tin nhắn trao đổi nào. Nhắn tin trực tiếp bên dưới cho bộ phận xử lý.", size="xs", c="dimmed"),
            className="ops-chat-thread",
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
            html.Div(
                [
                    dmc.Textarea(
                        id={"type": input_type, "index": ticket_id},
                        placeholder="Nhập tin nhắn trao đổi với Team hỗ trợ...",
                        variant="unstyled",
                        minRows=1,
                        maxRows=3,
                        autosize=True,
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
                            **{"aria-label": "Gửi tin nhắn"},
                        ),
                        label="Gửi tin nhắn",
                    ),
                ],
                className="ops-composer-bar",
            ),
        ],
        gap="xs",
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
) -> Any:
    """Chi tiết phiếu sự cố chuẩn dùng chung cho Admin (/ops-incidents) và End-user (/my-incidents)."""
    if ctx is None:
        return empty_state("Chưa đăng nhập", "Vui lòng đăng nhập lại.")
    if not ticket_id:
        return dmc.Box(
            empty_state(
                "Chọn một phiếu để xem chi tiết",
                "Chọn phiếu ở cột bên trái để theo dõi tiến độ xử lý, phản hồi của Team và chat trao đổi.",
                icon="lucide:mouse-pointer-click",
            ),
            p="md",
        )

    res = get_support_ticket_detail(ctx, int(ticket_id))
    if not res.ok or not isinstance(res.data, dict):
        return dmc.Box(error_state("Không mở được phiếu sự cố", res.message), p="md")

    t = res.data
    tid = int(t["id"])
    prio = str(t.get("priority") or "P3")
    st = str(t.get("status") or "NEW")
    p_label, p_color, p_icon = PRIORITY_META.get(prio, (prio, "gray", "lucide:circle"))
    s_label, s_color, s_icon = STATUS_META.get(st, (st, "gray", "lucide:circle"))

    ctx_badges: list[Any] = [
        meta_badge(p_label, p_color, p_icon),
        meta_badge(s_label, s_color, s_icon),
        dmc.Badge(SOURCE_LABEL.get(str(t.get("source")), str(t.get("source"))), variant="light", color="gray", size="sm"),
    ]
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

    sections: list[Any] = [
        dmc.Stack(
            [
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
            ],
            gap=2,
        ),
        dmc.Group(ctx_badges, gap="xs", wrap="wrap"),
        render_status_stepper(st),
        dmc.Paper(
            dmc.Stack(
                [
                    dmc.Text("Mô tả sự cố", size="xs", fw=600, c="dimmed"),
                    dmc.Text(t.get("description") or "", size="sm", style={"whiteSpace": "pre-wrap"}),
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
        ),
    ]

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
        sections.append(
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

        sections.append(
            dmc.Paper(
                dmc.Stack(
                    [
                        dmc.Group(
                            [
                                DashIconify(icon="lucide:users-round", width=16),
                                dmc.Text("Phân chia Team xử lý & Kết luận kỹ thuật (Admin)", size="sm", fw=600),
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
                                    placeholder="Chọn người nhận...",
                                ),
                                dmc.Select(
                                    id={"type": "ops-triage-status", "index": tid},
                                    label="Trạng thái xử lý",
                                    data=status_options,
                                    value=st,
                                    allowDeselect=False,
                                ),
                                dmc.Select(
                                    id={"type": "ops-triage-prio", "index": tid},
                                    label="Mức ưu tiên",
                                    data=prio_options,
                                    value=prio,
                                    allowDeselect=False,
                                ),
                            ],
                        ),
                        dmc.Textarea(
                            id={"type": "ops-triage-root-cause", "index": tid},
                            label="Nguyên nhân gốc (Root Cause)",
                            value=t.get("root_cause") or "",
                            placeholder="Ghi nhận nguyên nhân kỹ thuật gây ra sự cố...",
                            minRows=2,
                            maxRows=5,
                            autosize=True,
                        ),
                        dmc.Textarea(
                            id={"type": "ops-triage-fix-guide", "index": tid},
                            label="Hướng khắc phục / Hướng dẫn xử lý (Fix Guide)",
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
        sections.append(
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

    sections.append(
        render_ticket_chat_thread(
            comments=list(t.get("comments") or []),
            current_username=ctx.username,
            ticket_id=tid,
            input_type=cmt_input_type,
            send_btn_type=cmt_btn_type,
        )
    )

    return dmc.Stack([s for s in sections if s is not None], gap="sm", p="md")
