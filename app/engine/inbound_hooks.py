"""Hook Registry có kiểm soát theo whitelist cho Inbound Data API (Task 1017 Bước 2).

Bảo mật:
- Tuyệt đối KHÔNG dynamic import chuỗi tên module/hàm từ DB.
- Mọi hook phải được đăng ký tường minh trong code bằng ``register_inbound_hook`` với mã ``HOOK_CODE_REGEX``.
- Nếu cấu hình gọi ``hook_code`` chưa đăng ký -> từ chối fail-closed bằng ``ServiceError``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.inbound_api import HOOK_CODE_REGEX


@dataclass
class InboundHookContext:
    """Ngữ cảnh truyền vào Hook tiền xử lý / hậu xử lý Inbound Data API."""

    api_code: str
    step_order: int
    target_name: str
    http_method: str
    records: list[dict[str, Any]]
    raw_records: Sequence[Mapping[str, Any]] = field(default_factory=tuple)
    parent_contexts: Sequence[Mapping[str, Any]] = field(default_factory=tuple)
    extra: dict[str, Any] = field(default_factory=dict)


InboundHookFn = Callable[[InboundHookContext], list[dict[str, Any]]]


@dataclass(frozen=True)
class InboundHookEntry:
    code: str
    label: str
    description: str
    fn: InboundHookFn


_HOOK_REGISTRY: dict[str, InboundHookEntry] = {}


def register_inbound_hook(
    code: str,
    fn: InboundHookFn,
    *,
    label: str = "",
    description: str = "",
) -> None:
    """Đăng ký 1 hook an toàn vào whitelist tĩnh của hệ thống."""
    norm_code = (code or "").strip().upper()
    if not HOOK_CODE_REGEX.match(norm_code):
        raise ValueError(f"Mã hook không hợp lệ: {code!r} (chỉ gồm A-Z, 0-9, _, 2..64 ký tự)")
    _HOOK_REGISTRY[norm_code] = InboundHookEntry(
        code=norm_code,
        label=label.strip() or norm_code,
        description=description.strip(),
        fn=fn,
    )


def get_inbound_hook(code: str | None) -> InboundHookEntry | None:
    if not code or not code.strip():
        return None
    return _HOOK_REGISTRY.get(code.strip().upper())


def list_inbound_hooks() -> list[dict[str, str]]:
    """Trả danh sách hook đã đăng ký phục vụ giao diện chọn Hook trong Visual Mapper."""
    return [
        {
            "code": entry.code,
            "label": entry.label,
            "description": entry.description,
        }
        for entry in sorted(_HOOK_REGISTRY.values(), key=lambda e: e.code)
    ]


def run_inbound_hook(hook_code: str, ctx: InboundHookContext) -> list[dict[str, Any]]:
    """Thực thi hook trong whitelist; từ chối fail-closed nếu ``hook_code`` chưa đăng ký."""
    norm_code = (hook_code or "").strip().upper()
    entry = _HOOK_REGISTRY.get(norm_code)
    if entry is None:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Mã hook '{norm_code or hook_code}' chưa được đăng ký trong hệ thống.",
        )
    out = entry.fn(ctx)
    if not isinstance(out, list):
        raise ServiceError(
            ErrorCode.INTERNAL_ERROR,
            f"Hook '{norm_code}' phải trả về danh sách bản ghi (list[dict]).",
        )
    return [dict(r) for r in out]


# ---------------------------------------------------------------------------
# Các Hook chuẩn cài sẵn (Built-in Whitelisted Hooks)
# ---------------------------------------------------------------------------


def _hook_trim_upper_strings(ctx: InboundHookContext) -> list[dict[str, Any]]:
    """Cắt khoảng trắng đầu/cuối, viết hoa chuỗi và chuyển chuỗi rỗng thành None."""
    out: list[dict[str, Any]] = []
    for row in ctx.records:
        cleaned: dict[str, Any] = {}
        for k, v in row.items():
            if isinstance(v, str):
                s = v.strip().upper()
                cleaned[k] = s if s else None
            else:
                cleaned[k] = v
        out.append(cleaned)
    return out


def _hook_o2c_enrich_order_summary(ctx: InboundHookContext) -> list[dict[str, Any]]:
    """Bổ sung ghi chú tóm tắt chuẩn cho đơn hàng O2C nếu trường NOTE đang trống."""
    out: list[dict[str, Any]] = []
    for row in ctx.records:
        cp = dict(row)
        note = cp.get("NOTE")
        if note is None or (isinstance(note, str) and not note.strip()):
            ord_no = cp.get("ORDER_NO") or ""
            cp["NOTE"] = f"Tạo qua {ctx.api_code} ({ord_no})".strip()
        out.append(cp)
    return out


register_inbound_hook(
    "TRIM_UPPER_STRINGS",
    _hook_trim_upper_strings,
    label="Chuẩn hóa chuỗi (Trim & Upper)",
    description="Cắt khoảng trắng, viết hoa toàn bộ cột chuỗi và chuyển chuỗi rỗng về NULL.",
)

register_inbound_hook(
    "O2C_ENRICH_ORDER_SUMMARY",
    _hook_o2c_enrich_order_summary,
    label="Bổ sung tóm tắt đơn hàng O2C",
    description="Tự điền ghi chú tóm tắt nguồn API nếu cột NOTE đang để trống.",
)
