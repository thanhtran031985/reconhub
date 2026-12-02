"""Các hàm dùng chung cho cấu hình LOV (tĩnh & kiểm tra SQL) ở nhiều màn hình."""

from __future__ import annotations

from typing import Any

import dash_mantine_components as dmc
from dash_iconify import DashIconify

from app.core.context import Ctx
from app.services.shared_lov import test_shared_lov_sql
from app.ui.components.alert_box import alert_box
from app.ui.components.notification import toast_error, toast_success


def parse_static_lov_text(text_val: str | None) -> list[dict[str, str]]:
    """Chuyển văn bản nhiều dòng 'value|label' thành danh sách [{'value', 'label'}]."""
    if not text_val:
        return []
    items: list[dict[str, str]] = []
    for raw_line in text_val.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "|" in line:
            val, lbl = line.split("|", 1)
        else:
            val, lbl = line, line
        items.append({"value": val.strip(), "label": lbl.strip() or val.strip()})
    return items


def format_static_lov_text(items: list[dict[str, Any]] | None) -> str:
    """Chuyển danh sách [{'value', 'label'}] thành văn bản nhiều dòng."""
    if not items:
        return ""
    return "\n".join(f"{i.get('value', '')}|{i.get('label', '')}" for i in items)


def run_sql_test_helper(
    ctx: Ctx,
    *,
    ds_val: str | int | None,
    sql_text: str | None,
) -> tuple[Any, list[Any]]:
    """Chạy kiểm tra SQL LOV và dựng bảng xem trước tối đa 20 dòng."""
    if not ds_val:
        return alert_box("Thiếu thông tin", "Vui lòng chọn Data Source trước khi kiểm tra SQL.", tone="crit"), [
            toast_error("Chưa chọn Data Source.")
        ]
    clean_sql = (sql_text or "").strip()
    if not clean_sql:
        return alert_box("Thiếu câu lệnh SQL", "Vui lòng nhập câu lệnh SELECT.", tone="crit"), [
            toast_error("Chưa nhập câu lệnh SQL.")
        ]
    res = test_shared_lov_sql(
        ctx,
        {
            "data_source_id": int(ds_val),
            "sql_text": clean_sql,
            "preview_limit": 20,
        },
    )
    if not res.ok or not res.data:
        msg = res.message or "Câu lệnh SQL không hợp lệ."
        return alert_box("Kiểm tra SQL thất bại", msg, tone="crit"), [toast_error(msg)]

    data = res.data
    rows = data.get("rows") or []
    preview_nodes: list[Any] = [
        dmc.Alert(
            str(data.get("message") or "Câu lệnh hợp lệ."),
            color="green",
            variant="light",
            icon=DashIconify(icon="lucide:check-circle-2", width=16),
        )
    ]
    if rows:
        tr_list = [
            dmc.TableTr(
                [
                    dmc.TableTd(dmc.Text(str(r.get("value", "")), size="xs", className="rh-code")),
                    dmc.TableTd(dmc.Text(str(r.get("label", "")), size="xs")),
                ]
            )
            for r in rows[:20]
        ]
        preview_nodes.append(
            dmc.Table(
                [
                    dmc.TableThead(
                        dmc.TableTr([dmc.TableTh("VALUE"), dmc.TableTh("LABEL")])
                    ),
                    dmc.TableTbody(tr_list),
                ],
                withTableBorder=True,
                striped=True,
                verticalSpacing="xs",
            )
        )
    return dmc.Stack(preview_nodes, gap="xs"), [toast_success("Câu lệnh SQL LOV hợp lệ.")]
