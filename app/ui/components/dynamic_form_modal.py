"""Component Modal dùng chung để attach Dynamic Form vào bất kỳ page nào (Task 115)."""

from __future__ import annotations

from typing import Any

import dash_mantine_components as dmc
from dash import dcc, html
from dash_iconify import DashIconify

from app.dynamic_form.ids import (
    df_modal_content_id,
    df_modal_id,
    df_save_btn_id,
    df_saved_signal_id,
)


def dynamic_form_modal(
    form_key: str,
    *,
    title: str = "Biểu mẫu",
    size: str = "lg",
    save_label: str = "Lưu",
    initial_content: Any = None,
) -> html.Div:
    """Tạo Modal chứa Dynamic Form + nút Lưu chuẩn + Store df-saved-signal.

    Page chỉ cần:
    1. Đặt `dynamic_form_modal(ENTITY_CODE)` vào `layout()`.
    2. Mở modal + đổ `build_form(...)` vào `df_modal_content_id(ENTITY_CODE)`.
    3. Lắng nghe `Input(df_saved_signal_id(ENTITY_CODE), "data")` để reload danh sách và đóng modal.
    """
    return html.Div(
        [
            dcc.Store(id=df_saved_signal_id(form_key), data=None),
            dmc.Modal(
                id=df_modal_id(form_key),
                title=title,
                size=size,
                opened=False,
                centered=True,
                children=[
                    html.Div(
                        initial_content or [],
                        id=df_modal_content_id(form_key),
                    ),
                    dmc.Group(
                        [
                            dmc.Button(
                                save_label,
                                id=df_save_btn_id(form_key),
                                leftSection=DashIconify(icon="lucide:save", width=16),
                                size="xs",
                            ),
                        ],
                        justify="flex-end",
                        mt="md",
                    ),
                ],
            ),
        ]
    )
