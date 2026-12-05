"""Helper UI dùng chung cho các màn hình gắn Dynamic Form (DFF) dạng Tab hoặc Header (Task 117)."""

from __future__ import annotations

from typing import Any

import dash_mantine_components as dmc
from dash_iconify import DashIconify

from app.dynamic_form.ids import extract_df_inputs_to_dict

__all__ = ["dff_designer_button", "extract_df_inputs_to_dict"]


def dff_designer_button(
    entity_code: str,
    is_admin_user: bool,
    label: str = "Thiết kế form",
) -> Any:
    """Nút mở nhanh Form Designer đúng entity (?entity=<CODE>) — chỉ hiển thị cho Admin."""
    if not is_admin_user:
        return None
    code = str(entity_code).strip().upper()
    return dmc.Anchor(
        dmc.Button(
            label,
            variant="subtle",
            color="gray",
            size="compact-xs",
            leftSection=DashIconify(icon="lucide:sliders-horizontal", width=13),
            className="rh-hover-border-btn",
        ),
        href=f"/form-designer?entity={code}",
        underline=False,
    )
