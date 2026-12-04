"""Chuyển kiểu dữ liệu (Coercion) cho Dynamic Form (Task 115)."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any


class CoercionError(ValueError):
    """Lỗi khi không chuyển được giá trị về kiểu khai báo."""


def _parse_number(raw: Any) -> float | int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise CoercionError("Giá trị không phải số hợp lệ.")
    if isinstance(raw, (int, float)):
        return raw
    s = str(raw).strip().replace(" ", "")
    if not s:
        return None
    # Hỗ trợ định dạng VN (1.234,5) và US (1,234.5 hoặc 1234.5)
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        # Nếu phần sau dấu phẩy có 3 chữ số và có nhiều dấu phẩy -> phân cách nghìn, ngược lại dấu thập phân
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) != 3:
            s = s.replace(",", ".")
        elif len(parts) > 2:
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif s.count(".") > 1:
        s = s.replace(".", "")

    if not re.match(r"^[+-]?\d+(\.\d+)?$", s):
        raise CoercionError("Giá trị số không hợp lệ.")
    num = float(s)
    return int(num) if num.is_integer() and "." not in s else num


def _parse_date(raw: Any) -> str | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw.date().isoformat()
    if isinstance(raw, date):
        return raw.isoformat()
    s = str(raw).strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s.replace("Z", "")).date().isoformat()
    except ValueError as exc:
        raise CoercionError("Ngày không đúng định dạng.") from exc


def _parse_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None or raw == "":
        return False
    if isinstance(raw, (int, float)):
        return bool(raw)
    s = str(raw).strip().lower()
    if s in ("true", "1", "yes", "y", "on"):
        return True
    if s in ("false", "0", "no", "n", "off"):
        return False
    raise CoercionError("Giá trị đúng/sai không hợp lệ.")


BOOL_PAIRS: dict[str, tuple[Any, Any]] = {
    "true_false": (True, False),
    "yes_no": ("yes", "no"),
    "YES_NO": ("YES", "NO"),
    "Y_N": ("Y", "N"),
    "1_0": (1, 0),
}


def parse_bool_checked(raw: Any, format_json: dict[str, Any] | None = None) -> bool:
    """Chuyển giá trị lưu trữ hoặc input của trường BOOL sang trạng thái checked (True/False)."""
    fmt = format_json or {}
    pair_key = str(fmt.get("bool_pair") or "true_false")
    active_val, inactive_val = BOOL_PAIRS.get(pair_key, (True, False))
    if raw is active_val or (not isinstance(raw, bool) and raw == active_val):
        return True
    if raw is inactive_val or (not isinstance(raw, bool) and raw == inactive_val):
        return False
    try:
        return _parse_bool(raw)
    except CoercionError:
        return False


def coerce_bool_with_format(raw: Any, format_json: dict[str, Any] | None = None) -> Any:
    """Chuyển đổi giá trị BOOL về cặp Active / Inactive đã cấu hình (true/false, yes/no, Y/N...)."""
    checked = _parse_bool(raw)
    fmt = format_json or {}
    pair_key = str(fmt.get("bool_pair") or "true_false")
    active_val, inactive_val = BOOL_PAIRS.get(pair_key, (True, False))
    return active_val if checked else inactive_val


def _parse_multi_lov(raw: Any) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if x is not None and str(x).strip() != ""]
    return [part.strip() for part in str(raw).split(",") if part.strip()]


def coerce_value(data_type: str, raw: Any, format_json: dict[str, Any] | None = None) -> Any:
    """Chuyển đổi giá trị đầu vào theo data_type (và format_json nếu có) của Dynamic Form."""
    if data_type in ("TEXT", "TEXTAREA", "CODE_SQL", "LOV"):
        if raw is None:
            return None
        s = str(raw)
        return None if s == "" else s
    if data_type == "NUMBER":
        return _parse_number(raw)
    if data_type == "DATE":
        return _parse_date(raw)
    if data_type == "BOOL":
        return coerce_bool_with_format(raw, format_json)
    if data_type == "MULTI_LOV":
        return _parse_multi_lov(raw)
    return raw
