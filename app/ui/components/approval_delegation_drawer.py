"""Component Drawer Ủy quyền phê duyệt khi vắng mặt dùng chung (Task 133 — Bước 4A).

Tái sử dụng trên ``/approval-workflows``, ``/ocr-documents`` và ``/issues`` thông qua tham số
``prefix`` (tránh trùng ID khi nhiều trang cùng đăng ký layout).

Quy chuẩn thiết kế bắt buộc:
- 100% Design Tokens (không mã màu hex cứng, không ép màu chữ tối cố định).
- Tiếng Việt có dấu, không emoji, không dấu chấm than.
- Mọi badge trạng thái luôn đi kèm icon Lucide + nhãn chữ.
- Nhãn ô nhập gọn sạch theo ``UI-007``; không đặt ID hậu tố ``-body`` theo ``CAND-UI-004``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import dash_mantine_components as dmc
from dash import html
from dash_iconify import DashIconify

from app.core.time import utc_now_naive
from app.ui.components.approval_flow_diagram import format_vn_datetime

DELEGATION_ENTITY_OPTIONS: list[dict[str, str]] = [
    {"value": "*", "label": "Tất cả phân hệ (*)"},
    {"value": "OCR_DOC", "label": "Chứng từ OCR"},
    {"value": "ISSUE", "label": "Chênh lệch đối soát"},
]

_DELEGATION_ENTITY_LABELS: dict[str, str] = {
    opt["value"]: opt["label"] for opt in DELEGATION_ENTITY_OPTIONS
}

_DELEGATION_STATUS_META: dict[str, tuple[str, str, str, str]] = {
    # status -> (mantine_color, lucide_icon, vietnamese_label, css_class)
    "ACTIVE": ("ok", "lucide:check-circle-2", "Đang hiệu lực", "is-active"),
    "UPCOMING": ("info", "lucide:calendar-clock", "Sắp tới", "is-upcoming"),
    "EXPIRED": ("off", "lucide:clock", "Hết hạn", "is-expired"),
    "REVOKED": ("crit", "lucide:ban", "Đã thu hồi", "is-revoked"),
}


_VN_TZ = timezone(timedelta(hours=7))


def default_delegation_window_vn(
    now_utc: datetime | None = None,
    *,
    days: int = 7,
) -> tuple[str, str]:
    """Trả khoảng mặc định `(start_str, end_str)` định dạng `YYYY-MM-DDTHH:MM` theo giờ Việt Nam (UTC+7)."""
    if now_utc is None:
        base_utc = utc_now_naive().replace(tzinfo=timezone.utc)
    elif now_utc.tzinfo is None:
        base_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        base_utc = now_utc.astimezone(timezone.utc)
    start_vn = base_utc.astimezone(_VN_TZ)
    end_vn = start_vn + timedelta(days=days)
    return start_vn.strftime("%Y-%m-%dT%H:%M"), end_vn.strftime("%Y-%m-%dT%H:%M")


def vn_datetime_local_to_utc_iso(raw: str | None) -> str:
    """Chuyển chuỗi `datetime-local` giờ Việt Nam (+07:00) hoặc ISO-8601 sang chuỗi ISO-8601 UTC (naive)."""
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_VN_TZ)
    return parsed.astimezone(timezone.utc).replace(tzinfo=None).isoformat()


def _is_truthy(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return val != 0
    if isinstance(val, str):
        return val.strip().upper() in {"Y", "TRUE", "1", "YES"}
    return False


def _to_naive_utc(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc).replace(tzinfo=None) if raw.tzinfo is not None else raw
    text = str(raw).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _resolve_delegation_status(
    item: dict[str, Any],
    *,
    now_utc: datetime | None = None,
) -> str:
    """Xác định trạng thái hiển thị của bản ghi ủy quyền: ACTIVE | UPCOMING | EXPIRED | REVOKED."""
    raw_status = str(item.get("status") or "").strip().upper()
    if raw_status in _DELEGATION_STATUS_META:
        return raw_status

    if not _is_truthy(item.get("is_active", True)):
        return "REVOKED"

    now = now_utc if now_utc is not None else utc_now_naive()
    vf = _to_naive_utc(item.get("valid_from"))
    vt = _to_naive_utc(item.get("valid_to"))
    if vf is not None and now < vf:
        return "UPCOMING"
    if vt is not None and now > vt:
        return "EXPIRED"
    return "ACTIVE"


def render_delegation_list(
    items: list[dict[str, Any]],
    *,
    prefix: str,
    current_user_id: int | None = None,
    is_admin: bool = False,
    can_revoke_all: bool | None = None,
) -> html.Div:
    """Dựng danh sách lịch ủy quyền phê duyệt (đang hiệu lực, sắp tới, hết hạn, đã thu hồi)."""
    allow_revoke_all = bool(is_admin) or bool(can_revoke_all)
    if not items:
        return html.Div(
            [
                DashIconify(icon="lucide:calendar-off", width=18),
                html.Span("Chưa có lịch ủy quyền phê duyệt nào."),
            ],
            className="aflow-delegation-empty",
        )

    now = utc_now_naive()
    cards: list[Any] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        from_user = str(raw.get("from_username") or raw.get("from_user") or "—").strip() or "—"
        to_user = str(raw.get("to_username") or raw.get("to_user") or "—").strip() or "—"
        st_code = _resolve_delegation_status(raw, now_utc=now)
        b_color, b_icon, b_label, state_cls = _DELEGATION_STATUS_META[st_code]

        entity_code = str(raw.get("entity_type") or "*").strip().upper()
        entity_label = _DELEGATION_ENTITY_LABELS.get(entity_code, entity_code)
        policy_label = str(raw.get("policy_name") or raw.get("policy_code") or "").strip()
        scope_txt = (
            f"{entity_label} · {policy_label}"
            if policy_label
            else f"{entity_label} · Tất cả quy trình"
        )

        vf_vn = format_vn_datetime(raw.get("valid_from"))
        vt_vn = format_vn_datetime(raw.get("valid_to"))
        reason = str(raw.get("reason") or "").strip()

        raw_id = raw.get("id")
        raw_from_uid = raw.get("from_user_id")
        is_owner = (
            current_user_id is not None
            and raw_from_uid is not None
            and int(raw_from_uid) == int(current_user_id)
        )
        can_revoke = (
            raw_id is not None
            and st_code in ("ACTIVE", "UPCOMING")
            and (allow_revoke_all or is_owner)
        )

        head_right: list[Any] = [
            dmc.Badge(
                b_label,
                color=b_color,
                variant="light",
                size="xs",
                leftSection=DashIconify(icon=b_icon, width=11),
            )
        ]
        if can_revoke and raw_id is not None:
            head_right.append(
                dmc.Button(
                    "Thu hồi",
                    id={"type": f"{prefix}-del-revoke", "id": int(raw_id)},
                    size="xs",
                    variant="light",
                    color="crit",
                    leftSection=DashIconify(icon="lucide:x-circle", width=12),
                )
            )

        card_rows: list[Any] = [
            html.Div(
                [
                    html.Div(
                        [
                            DashIconify(icon="lucide:arrow-left-right", width=14),
                            html.Span(f"{from_user} ⇄ {to_user}", className="aflow-delegation-pair"),
                        ],
                        className="aflow-delegation-pair-row",
                    ),
                    html.Div(head_right, className="aflow-delegation-card-actions"),
                ],
                className="aflow-delegation-card-head",
            ),
            html.Div(
                [
                    DashIconify(icon="lucide:layers", width=12),
                    html.Span(scope_txt),
                ],
                className="aflow-delegation-meta",
            ),
            html.Div(
                [
                    DashIconify(icon="lucide:calendar", width=12),
                    html.Span(f"{vf_vn} → {vt_vn}", className="aflow-mono"),
                ],
                className="aflow-delegation-meta",
            ),
        ]
        if reason:
            card_rows.append(
                html.Div(
                    [
                        DashIconify(icon="lucide:file-text", width=12),
                        html.Span(f"Lý do: {reason}"),
                    ],
                    className="aflow-delegation-meta aflow-delegation-reason",
                )
            )

        cards.append(html.Div(card_rows, className=f"aflow-delegation-card {state_cls}"))

    return html.Div(cards, className="aflow-delegation-list")


def render_delegation_drawer(
    prefix: str,
    *,
    is_admin: bool = False,
    user_options: list[dict[str, str]] | None = None,
    policy_options: list[dict[str, str]] | None = None,
    initial_items: list[dict[str, Any]] | None = None,
    current_user_id: int | None = None,
) -> dmc.Drawer:
    """Dựng Drawer bên phải quản lý Ủy quyền phê duyệt khi vắng mặt."""
    safe_users = list(user_options or [])
    safe_policies = list(policy_options or [])

    from_user_select = dmc.Select(
        id=f"{prefix}-del-from-user",
        label="Người ủy quyền",
        placeholder="Chọn người ủy quyền",
        data=safe_users,
        searchable=True,
        clearable=False,
        disabled=not is_admin,
        size="xs",
    )
    to_user_select = dmc.Select(
        id=f"{prefix}-del-to-user",
        label="Người nhận ủy quyền",
        placeholder="Chọn người duyệt thay",
        data=safe_users,
        searchable=True,
        clearable=True,
        size="xs",
    )

    form_section = html.Div(
        [
            html.Div("Tạo lịch ủy quyền mới", className="aflow-delegation-section-title"),
            html.Div(id=f"{prefix}-del-feedback", className="aflow-delegation-feedback"),
            dmc.Grid(
                gutter="xs",
                children=[
                    dmc.GridCol(
                        from_user_select,
                        span=6,
                        style=None if is_admin else {"display": "none"},
                        className="aflow-delegation-from-col"
                        if is_admin
                        else "aflow-delegation-from-col is-hidden",
                    ),
                    dmc.GridCol(
                        to_user_select,
                        span=6 if is_admin else 12,
                    ),
                    dmc.GridCol(
                        dmc.Select(
                            id=f"{prefix}-del-entity",
                            label="Phạm vi phân hệ",
                            value="*",
                            data=DELEGATION_ENTITY_OPTIONS,
                            allowDeselect=False,
                            size="xs",
                        ),
                        span=6,
                    ),
                    dmc.GridCol(
                        dmc.Select(
                            id=f"{prefix}-del-policy",
                            label="Quy trình áp dụng",
                            placeholder="Tất cả quy trình trong phân hệ",
                            data=safe_policies,
                            clearable=True,
                            searchable=True,
                            size="xs",
                        ),
                        span=6,
                    ),
                    dmc.GridCol(
                        dmc.TextInput(
                            id=f"{prefix}-del-valid-from",
                            label="Hiệu lực từ",
                            inputProps={"type": "datetime-local"},
                            size="xs",
                        ),
                        span=6,
                    ),
                    dmc.GridCol(
                        dmc.TextInput(
                            id=f"{prefix}-del-valid-to",
                            label="Hiệu lực đến",
                            inputProps={"type": "datetime-local"},
                            size="xs",
                        ),
                        span=6,
                    ),
                    dmc.GridCol(
                        dmc.TextInput(
                            id=f"{prefix}-del-reason",
                            label="Lý do ủy quyền",
                            placeholder="Nhập lý do vắng mặt hoặc bàn giao duyệt",
                            size="xs",
                        ),
                        span=12,
                    ),
                ],
            ),
            dmc.Group(
                [
                    dmc.Button(
                        "Lưu lịch ủy quyền",
                        id=f"{prefix}-del-save-btn",
                        size="xs",
                        color="primary",
                        leftSection=DashIconify(icon="lucide:save", width=14),
                    ),
                    dmc.Button(
                        "Làm mới biểu mẫu",
                        id=f"{prefix}-del-reset-btn",
                        size="xs",
                        variant="default",
                        leftSection=DashIconify(icon="lucide:rotate-ccw", width=14),
                    ),
                ],
                justify="flex-end",
                gap="xs",
                mt="xs",
            ),
        ],
        className="aflow-delegation-form",
    )

    list_section = html.Div(
        [
            html.Div("Danh sách lịch ủy quyền", className="aflow-delegation-section-title"),
            html.Div(
                render_delegation_list(
                    list(initial_items or []),
                    prefix=prefix,
                    current_user_id=current_user_id,
                    is_admin=is_admin,
                    can_revoke_all=is_admin,
                ),
                id=f"{prefix}-del-list-wrap",
                className="aflow-delegation-list-wrap",
            ),
        ],
        className="aflow-delegation-list-section",
    )

    return dmc.Drawer(
        id=f"{prefix}-delegation-drawer",
        title="Ủy quyền phê duyệt khi vắng mặt",
        position="right",
        size="lg",
        opened=False,
        padding="md",
        shadow="xl",
        children=html.Div(
            [form_section, list_section],
            className="aflow-delegation-drawer-content",
        ),
    )
