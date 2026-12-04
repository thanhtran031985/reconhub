"""Helper dùng chung để phân giải Shared LOV & System LOV theo lov_code (Task 115–116)."""

from __future__ import annotations

from app.core.context import Ctx
from app.services.data_source import options_data_sources
from app.services.report_param import resolve_lov_payload
from app.services.shared_lov import get_shared_lov, list_shared_lovs, options_lookup_types

SYSTEM_LOV_CODES: dict[str, str] = {
    "__SYS_LOV_TYPES__": "Hệ thống — Loại nguồn Shared LOV (SQL / STATIC / LOOKUP)",
    "__SYS_DATA_SOURCES__": "Hệ thống — Danh sách Data Source nguồn",
    "__SYS_LOOKUP_TYPES__": "Hệ thống — Danh mục hệ thống (Lookup Type)",
    "__SYS_YES_NO__": "Hệ thống — Trạng thái Hoạt động / Ngừng (Y / N)",
}

_SYS_LOV_TYPE_OPTIONS: list[dict[str, str]] = [
    {"label": "SQL — Truy vấn Data Source", "value": "SQL"},
    {"label": "STATIC — Danh sách tĩnh (value|label)", "value": "STATIC"},
    {"label": "LOOKUP — Danh mục hệ thống", "value": "LOOKUP"},
]

_SYS_YES_NO_OPTIONS: list[dict[str, str]] = [
    {"label": "Đang hoạt động (Y)", "value": "Y"},
    {"label": "Ngừng hoạt động (N)", "value": "N"},
]


def list_active_lov_codes(ctx: Ctx | None) -> set[str]:
    """Liệt kê tập mã Shared LOV đang hoạt động (luôn gồm System LOV providers)."""
    codes = set(SYSTEM_LOV_CODES.keys())
    if ctx is None:
        return codes
    try:
        res = list_shared_lovs(ctx, active_only=True)
    except Exception:
        return codes
    if not res.ok or not isinstance(res.data, list):
        return codes
    return codes | {str(r["code"]) for r in res.data if isinstance(r, dict) and r.get("code")}


def list_lov_selector_options(ctx: Ctx | None) -> list[dict[str, str]]:
    """Danh sách tùy chọn cho dropdown chọn LOV trong Form Designer."""
    opts: list[dict[str, str]] = [
        {"label": f"{code} — {desc}", "value": code}
        for code, desc in sorted(SYSTEM_LOV_CODES.items())
    ]
    if ctx is None:
        return opts
    try:
        res = list_shared_lovs(ctx, active_only=True)
        if res.ok and isinstance(res.data, list):
            for r in sorted(res.data, key=lambda x: str(x.get("code") or "")):
                c = str(r.get("code") or "")
                if c and c not in SYSTEM_LOV_CODES:
                    name = str(r.get("name") or c)
                    opts.append({"label": f"{c} — {name}", "value": c})
    except Exception:
        pass
    return opts


def _resolve_system_lov(ctx: Ctx | None, lov_code: str) -> list[dict[str, str]] | None:
    if lov_code == "__SYS_LOV_TYPES__":
        return list(_SYS_LOV_TYPE_OPTIONS)
    if lov_code == "__SYS_YES_NO__":
        return list(_SYS_YES_NO_OPTIONS)
    if lov_code == "__SYS_DATA_SOURCES__":
        if ctx is None:
            return []
        try:
            res = options_data_sources(ctx, purpose="SOURCE")
            if not res.ok or not res.data:
                return []
            return [
                {"label": f"{opt.name} ({opt.env} · {opt.db_type})", "value": str(opt.id)}
                for opt in res.data
            ]
        except Exception:
            return []
    if lov_code == "__SYS_LOOKUP_TYPES__":
        if ctx is None:
            return []
        try:
            res = options_lookup_types(ctx)
            if not res.ok or not isinstance(res.data, list):
                return []
            return [
                {"label": str(o.get("label", o.get("value"))), "value": str(o.get("value"))}
                for o in res.data
                if o.get("value") is not None
            ]
        except Exception:
            return []
    return None


def resolve_lov_options_by_code(ctx: Ctx | None, lov_code: str | None) -> list[dict[str, str]]:
    """Trả danh sách [{label, value}] của System LOV hoặc Shared LOV theo lov_code."""
    if not lov_code:
        return []
    sys_opts = _resolve_system_lov(ctx, lov_code)
    if sys_opts is not None:
        return sys_opts
    if ctx is None:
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
