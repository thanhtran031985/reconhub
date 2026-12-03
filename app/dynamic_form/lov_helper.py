"""Helper dùng chung để phân giải Shared LOV theo lov_code (Task 115)."""

from __future__ import annotations

from app.core.context import Ctx
from app.services.report_param import resolve_lov_payload
from app.services.shared_lov import get_shared_lov, list_shared_lovs


def list_active_lov_codes(ctx: Ctx | None) -> set[str]:
    """Liệt kê tập mã Shared LOV đang hoạt động."""
    if ctx is None:
        return set()
    try:
        res = list_shared_lovs(ctx, active_only=True)
    except Exception:
        return set()
    if not res.ok or not isinstance(res.data, list):
        return set()
    return {str(r["code"]) for r in res.data if isinstance(r, dict) and r.get("code")}


def resolve_lov_options_by_code(ctx: Ctx | None, lov_code: str | None) -> list[dict[str, str]]:
    """Trả danh sách [{label, value}] của Shared LOV theo lov_code."""
    if ctx is None or not lov_code:
        return []
    try:
        list_res = list_shared_lovs(ctx, search=lov_code, active_only=True)
        if not list_res.ok or not isinstance(list_res.data, list):
            return []
        match = next((r for r in list_res.data if isinstance(r, dict) and str(r.get("code")) == lov_code), None)
        if not match or match.get("id") is None:
            return []
        lov_res = get_shared_lov(ctx, int(match["id"]))
        if not lov_res.ok or not isinstance(lov_res.data, dict):
            return []
        res = resolve_lov_payload(ctx, lov_res.data)
    except Exception:
        return []
    if not res.ok or not isinstance(res.data, list):
        return []
    return [
        {"label": str(o.get("label", o.get("value"))), "value": str(o.get("value"))}
        for o in res.data
        if o.get("value") is not None
    ]
