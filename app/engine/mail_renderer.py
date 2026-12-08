"""Mail Renderer & Compiler V2 for Mail Template Studio.

Biên dịch Design JSON (schemaVersion 1 & 2) thành Table-based HTML tương thích sâu với
Microsoft Outlook và Gmail, sinh phiên bản Plain Text, hỗ trợ Master Brand Shell,
các khối dữ liệu động (Key-Value Info, Dynamic KPI, Callout 4 sắc thái),
Markdown-lite an toàn chống XSS và xác thực tính hợp lệ (Validation).
Module hàm thuần (pure engine), không phụ thuộc vào database hay UI.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from collections.abc import Mapping
from typing import Any

from app.engine.mail_token_inspector import COLUMN_LABELS, get_all_valid_tokens_set
from app.schemas.mail_events import get_mail_event_contract

RENDERER_VERSION = "2.0.0"

# Whitelist các kiểu font an toàn cho email clients
SAFE_FONT_STACK = "Segoe UI, Arial, Tahoma, Helvetica, sans-serif"
MONO_FONT_STACK = "Consolas, 'Courier New', monospace"

# Whitelist thuộc tính căn lề
VALID_ALIGNS = {"left", "center", "right"}

# Whitelist các condition type
VALID_CONDITIONS = {"always", "errors", "noerrors", "target_only", "all_users", "batch_users"}

# Token regex
TOKEN_REGEX = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")

# Chỉ cho phép các thẻ định dạng inline vô hại không chứa thuộc tính từ mẫu V1
_SAFE_INLINE_TAG_RE = re.compile(r"<(/?)(strong|b|em|code)\s*>|<(br)\s*/?>", re.IGNORECASE)
_INLINE_MONO_STYLE = (
    "font-family:Consolas,monospace;background-color:#f1f5f9;"
    "padding:1px 5px;border-radius:4px;font-size:0.92em;"
)

# Bảng màu chuẩn cho khối Callout theo sắc thái
CALLOUT_TONES: dict[str, dict[str, str]] = {
    "info": {"bg": "#eff6ff", "border": "#2563eb", "color": "#1e40af"},
    "success": {"bg": "#ecfdf5", "border": "#059669", "color": "#065f46"},
    "warning": {"bg": "#fffbeb", "border": "#d97706", "color": "#92400e"},
    "danger": {"bg": "#fef2f2", "border": "#dc2626", "color": "#991b1b"},
}

# Bảng màu chuẩn cho các thẻ KPI động
KPI_TONES: dict[str, dict[str, str]] = {
    "neutral": {"bg": "#f8fafc", "border": "#e2e8f0", "label": "#64748b", "value": "#1e3a5f"},
    "info": {"bg": "#eff6ff", "border": "#bfdbfe", "label": "#1e40af", "value": "#1d4ed8"},
    "success": {"bg": "#ecfdf5", "border": "#a7f3d0", "label": "#065f46", "value": "#047857"},
    "warning": {"bg": "#fffbeb", "border": "#fde68a", "label": "#92400e", "value": "#b45309"},
    "danger": {"bg": "#fef2f2", "border": "#fecaca", "label": "#991b1b", "value": "#b91c1c"},
}


def sanitize_color(val: Any, default: str = "#000000") -> str:
    """Xác thực mã màu hex an toàn."""
    if not isinstance(val, str):
        return default
    val_str = str(val).strip()
    if re.match(r"^#(?:[0-9a-fA-F]{3}){1,2}$", val_str):
        return val_str
    return default


def clamp_int(val: Any, min_val: int, max_val: int, default: int) -> int:
    """Giới hạn giá trị số nguyên trong khoảng cho phép."""
    try:
        n = int(val)
        return max(min_val, min(max_val, n))
    except (ValueError, TypeError):
        return default


def _lookup_context_value(context: Mapping[str, Any], key: str) -> Any:
    """Tra cứu giá trị token từ context (hỗ trợ cả flat key và nested dict)."""
    if key in context:
        return context[key]
    if "." in key:
        cur: Any = context
        for part in key.split("."):
            if isinstance(cur, Mapping) and part in cur:
                cur = cur[part]
            else:
                return None
        return cur
    return None


def evaluate_condition(condition: str | dict[str, Any], context: dict[str, Any]) -> bool:
    """Đánh giá điều kiện hiển thị của component.

    - "always": Luôn hiển thị.
    - "errors": Hiển thị khi summary.failed > 0.
    - "noerrors": Hiển thị khi summary.failed == 0.
    - Hoặc object dict {"type": "...", "field": "...", "operator": "...", "value": ...}
    """
    if isinstance(condition, str):
        cond_str = condition.strip().lower()
        if cond_str == "errors":
            failed = _lookup_context_value(context, "summary.failed")
            try:
                return int(failed or 0) > 0
            except (ValueError, TypeError):
                return False
        elif cond_str == "noerrors":
            failed = _lookup_context_value(context, "summary.failed")
            try:
                return int(failed or 0) == 0
            except (ValueError, TypeError):
                return True
        elif cond_str in ("target_only", "single_user"):
            is_bulk = (
                int(context.get("items_count") or 0) > 1
                or len(context.get("batch.items") or []) > 1
            )
            has_target = bool(
                _lookup_context_value(context, "user.username")
                or context.get("username")
                or _lookup_context_value(context, "template.code")
            )
            return has_target and not is_bulk
        elif cond_str in ("all_users", "batch_users"):
            is_bulk = (
                int(context.get("items_count") or 0) > 1
                or len(context.get("items") or []) > 1
                or len(context.get("batch.items") or []) > 1
            )
            return is_bulk
        return True

    if isinstance(condition, dict):
        cond_type = condition.get("type", "always")
        if cond_type == "always":
            return True
        field = str(condition.get("field", ""))
        op = condition.get("operator", "==")
        val = condition.get("value")
        actual = _lookup_context_value(context, field)
        if op == ">":
            return actual is not None and bool(actual > val)
        elif op == ">=":
            return actual is not None and bool(actual >= val)
        elif op == "<":
            return actual is not None and bool(actual < val)
        elif op == "<=":
            return actual is not None and bool(actual <= val)
        elif op == "==":
            return bool(actual == val)
        elif op == "!=":
            return bool(actual != val)

    return True


def resolve_tokens(text: str, context: dict[str, Any], escape_html: bool = True) -> str:
    """Thay thế {{ variable }} bằng giá trị trong context an toàn."""
    if not text:
        return ""

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        val = _lookup_context_value(context, key)
        if val is None:
            return html.escape(f"[{key}]") if escape_html else f"[{key}]"
        if isinstance(val, (list, tuple)):
            s = ", ".join(str(item) for item in val)
        else:
            s = str(val)
        return html.escape(s) if escape_html else s

    return TOKEN_REGEX.sub(_replace, text)


def format_safe_inline_text(raw_text: str, context: dict[str, Any]) -> str:
    """Định dạng văn bản inline an toàn chống XSS cho V2 (tương thích ngược V1).

    - Mọi giá trị lấy từ `context` qua `{{ token }}` đều được `html.escape` tuyệt đối.
    - Trên khung văn bản mẫu: loại bỏ/escape toàn bộ thẻ và thuộc tính nguy hiểm
      (`<script`, `<iframe`, `<object`, `<embed`, `on*=`, `javascript:`),
      chỉ giữ các thẻ định dạng inline vô hại từ V1 (`<strong>`, `<b>`, `<em>`, `<code>`, `<br>`).
    - Hỗ trợ Markdown-lite sạch cho V2: `**chữ đậm**`, `` `mã mono` ``, và `\\n` -> `<br>`.
    """
    if not raw_text:
        return ""

    work = str(raw_text).replace("\x00", "")
    tok_map: dict[str, str] = {}
    tag_map: dict[str, str] = {}

    def _stash_token(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        val = _lookup_context_value(context, key)
        if val is None:
            escaped = html.escape(f"[{key}]")
        elif isinstance(val, (list, tuple)):
            escaped = html.escape(", ".join(str(item) for item in val))
        else:
            escaped = html.escape(str(val))
        escaped = escaped.replace("\r\n", "\n").replace("\n", "<br>")
        ph = f"\x00TOK_{len(tok_map)}\x00"
        tok_map[ph] = escaped
        return ph

    def _stash_safe_tag(match: re.Match[str]) -> str:
        if match.group(3):
            canonical = "<br>"
        else:
            slash = match.group(1) or ""
            tag_name = (match.group(2) or "").lower()
            canonical = f"<{slash}{tag_name}>"
        ph = f"\x00TAG_{len(tag_map)}\x00"
        tag_map[ph] = canonical
        return ph

    # 1. Cô lập toàn bộ giá trị token đã html.escape
    work = TOKEN_REGEX.sub(_stash_token, work)

    # 2. Cô lập các thẻ inline vô hại không có attribute từ mẫu V1
    work = _SAFE_INLINE_TAG_RE.sub(_stash_safe_tag, work)

    # 3. Loại bỏ event handler on*= và giao thức javascript: trên phần khung còn lại, rồi escape toàn bộ HTML
    work = re.sub(
        r"<[^>]*(?:>|$)",
        lambda m: re.sub(r"(?i)\bon\w+\s*=", "", m.group(0)),
        work,
    )
    work = re.sub(r"(?i)javascript\s*:", "", work)
    work = html.escape(work)

    # 4. Áp dụng Markdown-lite: `mã mono`, **in đậm**, \n -> <br>
    work = re.sub(
        r"`([^`\n]+?)`",
        rf'<code style="{_INLINE_MONO_STYLE}">\1</code>',
        work,
    )
    work = re.sub(r"\*\*([^\*\n]+?)\*\*", r"<strong>\1</strong>", work)
    work = work.replace("\r\n", "\n").replace("\n", "<br>")

    # 5. Khôi phục thẻ inline hợp lệ rồi khôi phục giá trị token (1 lượt, không tái diễn dịch)
    if tag_map:
        work = re.sub(r"\x00TAG_\d+\x00", lambda m: tag_map.get(m.group(0), ""), work)
    if tok_map:
        work = re.sub(r"\x00TOK_\d+\x00", lambda m: tok_map.get(m.group(0), ""), work)

    return work


def _format_plain_inline_text(raw_text: str, context: dict[str, Any]) -> str:
    """Làm sạch thẻ inline V1 và dấu Markdown-lite trên khung mẫu trước khi điền biến cho Plain Text."""
    if not raw_text:
        return ""
    cleaned = re.sub(r"(?i)<br\s*/?>", "\n", str(raw_text))
    cleaned = re.sub(r"(?i)</?(?:strong|b|em|code)\s*>", "", cleaned)
    cleaned = re.sub(r"`([^`\n]+?)`", r"\1", cleaned)
    cleaned = re.sub(r"\*\*([^\*\n]+?)\*\*", r"\1", cleaned)
    return resolve_tokens(cleaned, context, escape_html=False)


def compute_design_hash(design: dict[str, Any]) -> str:
    """Tính SHA256 checksum của Design JSON để phát hiện thay đổi."""
    raw = json.dumps(design, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def validate_text_variables(
    text: str,
    event_code: str,
    menu_code: str | None = None,
) -> list[str]:
    """Kiểm tra xem chuỗi có chứa biến nào không thuộc schema của event hoặc page không.

    So khớp không phân biệt hoa thường (case-insensitive).
    Trả về danh sách các biến vi phạm.
    """
    allowed = get_all_valid_tokens_set(menu_code, event_code)
    allowed_lower = {k.lower() for k in allowed}
    for k in list(allowed):
        if "." in k:
            allowed_lower.add(k.split(".", 1)[1].lower())

    used = TOKEN_REGEX.findall(text)
    invalid = [k for k in used if k.lower() not in allowed_lower]
    return list(dict.fromkeys(invalid))


def _extract_brand_shell(design: dict[str, Any]) -> dict[str, Any]:
    """Chuẩn hóa cấu hình Master Brand Shell từ Design JSON (mặc định tắt để tương thích V1)."""
    raw_shell = design.get("brandShell")
    shell = raw_shell if isinstance(raw_shell, dict) else {}
    enabled = bool(shell.get("enabled", design.get("useBrandShell", False)))
    title = str(shell.get("title") or "ReconHub")
    subtitle = str(shell.get("subtitle") or "")
    footer_raw = shell.get("footerText")
    if footer_raw is None:
        footer_raw = shell.get("footerNote")
    footer_text = (
        str(footer_raw)
        if footer_raw is not None
        else "Email tự động từ hệ thống {{system.app_name}}."
    )
    return {
        "enabled": enabled,
        "title": title,
        "subtitle": subtitle,
        "footerText": footer_text,
    }


def validate_design(
    design: dict[str, Any],
    event_code: str,
    subject: str = "",
    name: str = "",
    menu_code: str | None = None,
) -> list[str]:
    """Kiểm tra toàn diện tính hợp lệ của template trước khi lưu hoặc kích hoạt.

    Trả về danh sách các lỗi phát hiện được.
    """
    errors: list[str] = []

    if name is not None and not name.strip():
        errors.append("Tên mẫu email không được để trống.")

    if subject is not None and not subject.strip():
        errors.append("Tiêu đề email (Subject) không được để trống.")

    if subject:
        invalid_sub_vars = validate_text_variables(subject, event_code, menu_code)
        if invalid_sub_vars:
            errors.append(f"Tiêu đề chứa biến không thuộc sự kiện: {', '.join(invalid_sub_vars)}")

    shell = _extract_brand_shell(design)
    if shell["enabled"]:
        for field_label, shell_val in (
            ("Tiêu đề khung thương hiệu", shell["title"]),
            ("Phụ đề khung thương hiệu", shell["subtitle"]),
            ("Chân trang khung thương hiệu", shell["footerText"]),
        ):
            if shell_val:
                inv_shell = validate_text_variables(shell_val, event_code, menu_code)
                if inv_shell:
                    errors.append(
                        f"{field_label} chứa biến không thuộc sự kiện: {', '.join(inv_shell)}"
                    )

    blocks = design.get("blocks", [])
    if not blocks:
        errors.append("Cần ít nhất một component trong thiết kế email.")

    allowed_vars = get_all_valid_tokens_set(menu_code, event_code)
    allowed_lower = {k.lower() for k in allowed_vars}
    for k in list(allowed_vars):
        if "." in k:
            allowed_lower.add(k.split(".", 1)[1].lower())

    contract = get_mail_event_contract(event_code)

    for i, b in enumerate(blocks, start=1):
        b_type = str(b.get("type", ""))
        b_text = str(b.get("text", "") or "")

        # Kiểm tra biến trong text của từng block
        if b_text:
            invalid_block_vars = validate_text_variables(b_text, event_code, menu_code)
            if invalid_block_vars:
                errors.append(
                    f"Khối #{i} ({b_type}) chứa biến không thuộc sự kiện: {', '.join(invalid_block_vars)}"
                )

        # Kiểm tra title của callout / alert
        if b_type in ("callout", "alert") and b.get("title"):
            inv_title = validate_text_variables(str(b.get("title", "")), event_code, menu_code)
            if inv_title:
                errors.append(
                    f"Khối #{i} ({b_type}) chứa biến tiêu đề không thuộc sự kiện: {', '.join(inv_title)}"
                )

        # Kiểm tra danh sách Key-Value động của khối info
        if b_type == "info" and isinstance(b.get("items"), list):
            info_invalid: list[str] = []
            for itm in b["items"]:
                if isinstance(itm, dict):
                    info_invalid.extend(
                        validate_text_variables(str(itm.get("key", "")), event_code, menu_code)
                    )
                    info_invalid.extend(
                        validate_text_variables(str(itm.get("value", "")), event_code, menu_code)
                    )
            if info_invalid:
                dedup_info = list(dict.fromkeys(info_invalid))
                errors.append(
                    f"Khối #{i} (info) chứa biến không thuộc sự kiện: {', '.join(dedup_info)}"
                )

        # Kiểm tra danh sách thẻ chỉ số động của khối kpi
        if b_type == "kpi" and isinstance(b.get("metrics"), list):
            kpi_invalid: list[str] = []
            for metric in b["metrics"]:
                if isinstance(metric, dict):
                    kpi_invalid.extend(
                        validate_text_variables(str(metric.get("label", "")), event_code, menu_code)
                    )
                    kpi_invalid.extend(
                        validate_text_variables(str(metric.get("value", "")), event_code, menu_code)
                    )
            if kpi_invalid:
                dedup_kpi = list(dict.fromkeys(kpi_invalid))
                errors.append(
                    f"Khối #{i} (kpi) chứa biến không thuộc sự kiện: {', '.join(dedup_kpi)}"
                )

        # Kiểm tra cấu hình khối Table
        if b_type == "table":
            if event_code == "REPORT_EXPORT_COMPLETED":
                errors.append(f"Khối #{i} (table) không tương thích với sự kiện Báo cáo.")
            elif contract is not None and not contract.supports_table:
                errors.append(f"Khối #{i} (table) không tương thích với sự kiện {contract.label}.")
            cols = b.get("columns", [])
            if not cols:
                errors.append(f"Khối #{i} (Bảng dữ liệu) cần ít nhất một cột hiển thị.")

        # Kiểm tra URL nút bấm an toàn
        if b_type == "button":
            url_target = str(b.get("url") or "").strip()
            tok_match = TOKEN_REGEX.fullmatch(url_target)
            clean_target = tok_match.group(1).strip() if tok_match else url_target
            is_safe_internal_path = clean_target.startswith("/") and not clean_target.startswith("//")
            if not clean_target:
                errors.append(f"Khối #{i} (Nút liên kết) chưa chọn đích đến an toàn.")
            elif (
                not clean_target.startswith("links.")
                and not is_safe_internal_path
                and clean_target.lower() not in allowed_lower
            ):
                errors.append(
                    f"Khối #{i} (Nút liên kết) sử dụng URL '{url_target}' không an toàn. "
                    "Chỉ được dùng token thuộc nhóm 'links.*' hoặc đường dẫn nội bộ."
                )

    return list(dict.fromkeys(errors))


_FALLBACK_COL_MAP = {
    "name": "Tên",
    "status": "Trạng thái",
    "detail": "Chi tiết",
    "filename": "Tệp tin",
    "rows": "Số dòng",
    "roles": "Vai trò",
}


def _resolve_col_label(c_name: str) -> str:
    up_name = c_name.upper()
    if up_name in COLUMN_LABELS:
        return COLUMN_LABELS[up_name]
    return _FALLBACK_COL_MAP.get(c_name.lower(), c_name.replace("_", " ").title())


def _resolve_metric_value(raw_value: Any, context: dict[str, Any], *, escape_html: bool) -> str:
    """Giải quyết giá trị chỉ số KPI (hỗ trợ cả '{{summary.total}}' lẫn key 'summary.total')."""
    val_str = str(raw_value if raw_value is not None else "").strip()
    if not val_str:
        return "0"
    if "{{" in val_str:
        return resolve_tokens(val_str, context, escape_html=escape_html)
    looked_up = _lookup_context_value(context, val_str)
    if looked_up is not None:
        s = str(looked_up)
        return html.escape(s) if escape_html else s
    if re.fullmatch(r"[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)+", val_str):
        return "0"
    return html.escape(val_str) if escape_html else val_str


def _resolve_button_href(url_spec: str, context: dict[str, Any], *, expand_app_url: bool) -> str:
    """Giải quyết URL đích của nút bấm từ token hoặc đường dẫn nội bộ."""
    spec = (url_spec or "links.result").strip()
    tok_match = TOKEN_REGEX.fullmatch(spec)
    lookup_key = tok_match.group(1).strip() if tok_match else spec

    looked_up = _lookup_context_value(context, lookup_key)
    if looked_up is not None:
        raw_target = str(looked_up)
    elif spec.startswith("/") and not spec.startswith("//"):
        raw_target = spec
    else:
        raw_target = "#" if expand_app_url else ""

    low_target = raw_target.strip().lower()
    if low_target.startswith(("javascript:", "data:", "vbscript:")):
        return "#" if expand_app_url else ""

    if expand_app_url and raw_target.startswith("/") and not raw_target.startswith("//"):
        try:
            from app.services.smtp_settings import build_app_url

            raw_target = build_app_url(raw_target)
        except Exception:
            raw_target = f"http://127.0.0.1:8050{raw_target}"

    return raw_target


def _extract_table_rows(
    block: dict[str, Any],
    context: dict[str, Any],
    cols: list[str],
) -> list[dict[str, Any]]:
    """Trích xuất và lọc danh sách dòng cho khối bảng dữ liệu."""
    data_key = str(block.get("data_key") or "")
    raw_items = (
        (_lookup_context_value(context, data_key) if data_key else None)
        or _lookup_context_value(context, "items")
        or _lookup_context_value(context, "batch.items")
        or _lookup_context_value(context, "rows")
        or _lookup_context_value(context, "data")
        or _lookup_context_value(context, "files_list")
        or []
    )
    if isinstance(raw_items, (list, tuple)) and raw_items and isinstance(raw_items[0], str):
        items: list[dict[str, Any]] = [
            {"name": str(s), "status": "Đính kèm", "detail": "Hoàn tất"} for s in raw_items
        ]
    elif isinstance(raw_items, list):
        items = [it for it in raw_items if isinstance(it, dict)]
    else:
        items = []

    table_scope = block.get("table_scope", "all")
    if table_scope in ("target_only", "single_user"):
        target_uname = _lookup_context_value(context, "user.username") or context.get("username")
        if target_uname:
            matched = [
                it
                for it in items
                if str(it.get("username", "")).lower() == str(target_uname).lower()
            ]
            if matched:
                items = matched
            else:
                synth_row = {
                    c: str(_lookup_context_value(context, f"user.{c}") or context.get(c, ""))
                    for c in cols
                }
                if not any(synth_row.values()):
                    synth_row["username"] = str(target_uname)
                items = [synth_row]
        elif items:
            items = items[:1]

    return items


def _render_block_html(block: dict[str, Any], context: dict[str, Any]) -> str:
    """Biên dịch từng component đơn lẻ sang bảng HTML lồng nhau."""
    b_type = str(block.get("type", "text"))
    raw_text = str(block.get("text", "") or "")
    text_content = format_safe_inline_text(raw_text, context)

    color = sanitize_color(block.get("color"), "#26354a")
    bg = sanitize_color(block.get("bg"), "#ffffff")
    size = clamp_int(block.get("size"), 10, 32, 14)
    pad_top = clamp_int(block.get("pad_top", block.get("pad", 16)), 0, 60, 16)
    pad_bottom = clamp_int(block.get("pad_bottom", block.get("pad", 16)), 0, 60, 16)
    pad_left = clamp_int(block.get("pad_left", 24), 0, 60, 24)
    pad_right = clamp_int(block.get("pad_right", 24), 0, 60, 24)
    align = block.get("align", "left")
    if align not in VALID_ALIGNS:
        align = "left"

    if b_type == "divider":
        return f"""<tr>
  <td style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:{bg};">
    <table border="0" cellpadding="0" cellspacing="0" width="100%">
      <tr><td style="border-top:1px solid #dce3ed; font-size:1px; line-height:1px;">&nbsp;</td></tr>
    </table>
  </td>
</tr>"""

    if b_type == "spacer":
        h = max(8, pad_top)
        return f"""<tr>
  <td height="{h}" style="font-size:1px; line-height:{h}px; background-color:{bg};">&nbsp;</td>
</tr>"""

    if b_type == "header":
        return f"""<tr>
  <td align="{align}" style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:{bg};">
    <div style="font-size:{size}px; font-weight:700; color:{color}; line-height:1.3; font-family:{SAFE_FONT_STACK};">
      {text_content}
    </div>
  </td>
</tr>"""

    if b_type == "footer":
        return f"""<tr>
  <td align="{align}" style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:{bg}; border-top:1px solid #e5eaf1;">
    <div style="font-size:{size}px; color:{color}; line-height:1.5; font-family:{SAFE_FONT_STACK};">
      {text_content}
    </div>
  </td>
</tr>"""

    if b_type == "button":
        btn_bg = sanitize_color(block.get("bg"), "#2563eb")
        btn_color = sanitize_color(block.get("color"), "#ffffff")
        url_token = str(block.get("url") or "links.result")
        raw_target = _resolve_button_href(url_token, context, expand_app_url=True)
        safe_url = html.escape(raw_target)

        b_shape = block.get("button_shape", "rounded")
        if b_shape == "round":
            radius_px = "24px"
        elif b_shape == "square":
            radius_px = "0px"
        else:
            radius_px = "6px"

        b_width = block.get("button_width", "auto")
        tbl_width = "100%" if b_width == "full" else "auto"
        a_display = "block" if b_width == "full" else "inline-block"
        border_css = "border:1px solid #cbd5e1;" if btn_bg.lower() in ("#ffffff", "#fff") else ""
        margin_css = (
            "margin:0 auto;"
            if align == "center"
            else ("margin:0 0 0 auto;" if align == "right" else "margin:0 auto 0 0;")
        )

        return f"""<tr>
  <td align="{align}" style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:#ffffff;">
    <table border="0" cellpadding="0" cellspacing="0" width="{tbl_width}" style="width:{tbl_width}; {margin_css}">
      <tr>
        <td align="center" bgcolor="{btn_bg}" style="border-radius:{radius_px}; {border_css} background-color:{btn_bg}; padding:10px 22px;">
          <a href="{safe_url}" target="_blank" style="color:{btn_color}; font-size:{size}px; font-weight:600; text-decoration:none; display:{a_display}; font-family:{SAFE_FONT_STACK};">
            {text_content}
          </a>
        </td>
      </tr>
    </table>
  </td>
</tr>"""

    if b_type in ("callout", "alert"):
        tone = str(block.get("tone") or "").strip().lower()
        if tone in CALLOUT_TONES:
            tone_cfg = CALLOUT_TONES[tone]
            alert_bg = tone_cfg["bg"]
            border_col = tone_cfg["border"]
            alert_color = tone_cfg["color"]
        elif b_type == "callout" and not block.get("bg") and not block.get("color"):
            tone_cfg = CALLOUT_TONES["info"]
            alert_bg = tone_cfg["bg"]
            border_col = tone_cfg["border"]
            alert_color = tone_cfg["color"]
        else:
            alert_bg = sanitize_color(block.get("bg"), "#fff4e5")
            alert_color = sanitize_color(block.get("color"), "#b54708")
            border_col = sanitize_color(block.get("border_color"), alert_color)

        raw_title = str(block.get("title") or "").strip()
        title_div = ""
        if raw_title:
            title_html = format_safe_inline_text(raw_title, context)
            title_div = (
                f'<div style="font-size:{size}px; font-weight:700; color:{alert_color}; '
                f'margin-bottom:4px; font-family:{SAFE_FONT_STACK};">{title_html}</div>'
            )

        return f"""<tr>
  <td style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:transparent;">
    <table border="0" cellpadding="0" cellspacing="0" width="100%" bgcolor="{alert_bg}" style="background-color:{alert_bg}; border-radius:6px; border-left:4px solid {border_col};">
      <tr>
        <td style="padding:12px 16px; font-size:{size}px; color:{alert_color}; line-height:1.5; font-family:{SAFE_FONT_STACK};">
          {title_div}{text_content}
        </td>
      </tr>
    </table>
  </td>
</tr>"""

    if b_type == "kpi":
        raw_metrics = block.get("metrics")
        valid_metrics = (
            [m for m in raw_metrics if isinstance(m, dict)][:4]
            if isinstance(raw_metrics, list)
            else []
        )
        heading_div = (
            f'<div style="font-size:{size}px; font-weight:600; color:{color}; margin-bottom:12px; font-family:{SAFE_FONT_STACK};">{text_content}</div>'
            if raw_text.strip()
            else ""
        )

        if valid_metrics:
            n = len(valid_metrics)
            if n == 1:
                cell_w, gap_w = 100, 0
            elif n == 2:
                cell_w, gap_w = 49, 2
            elif n == 3:
                cell_w, gap_w = 32, 2
            else:
                cell_w, gap_w = 24, 1

            metric_tds: list[str] = []
            for idx, m in enumerate(valid_metrics):
                m_tone = str(m.get("tone") or "neutral").strip().lower()
                t_cfg = KPI_TONES.get(m_tone, KPI_TONES["neutral"])
                m_lbl = format_safe_inline_text(str(m.get("label") or ""), context)
                m_val = _resolve_metric_value(m.get("value"), context, escape_html=True)
                if idx > 0 and gap_w > 0:
                    metric_tds.append(f'<td width="{gap_w}%">&nbsp;</td>')
                metric_tds.append(
                    f'<td width="{cell_w}%" bgcolor="{t_cfg["bg"]}" '
                    f'style="width:{cell_w}%; padding:12px 10px; background-color:{t_cfg["bg"]}; '
                    f'border:1px solid {t_cfg["border"]}; border-radius:6px; text-align:center;">'
                    f'<div style="font-size:11px; color:{t_cfg["label"]}; font-family:{SAFE_FONT_STACK};">{m_lbl}</div>'
                    f'<div style="font-size:20px; font-weight:700; color:{t_cfg["value"]}; margin-top:4px; overflow-wrap:anywhere; word-break:break-word; font-family:{SAFE_FONT_STACK};">{m_val}</div>'
                    f"</td>"
                )
            cells_html = "\n        ".join(metric_tds)
            return f"""<tr>
  <td style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:{bg};">
    {heading_div}
    <table border="0" cellpadding="0" cellspacing="0" width="100%">
      <tr>
        {cells_html}
      </tr>
    </table>
  </td>
</tr>"""

        # Fallback V1 3 cột cố định
        lbl1 = format_safe_inline_text(str(block.get("kpi1_label") or "Tổng số"), context)
        val1 = (
            _lookup_context_value(context, "summary.total")
            if _lookup_context_value(context, "summary.total") is not None
            else (
                context.get("summary_total")
                or context.get("items_count")
                or context.get("total")
                or 0
            )
        )
        lbl2 = format_safe_inline_text(str(block.get("kpi2_label") or "Thành công"), context)
        val2 = (
            _lookup_context_value(context, "summary.success")
            if _lookup_context_value(context, "summary.success") is not None
            else (context.get("summary_success") or context.get("success_count") or 0)
        )
        lbl3 = format_safe_inline_text(str(block.get("kpi3_label") or "Có lỗi"), context)
        val3 = (
            _lookup_context_value(context, "summary.failed")
            if _lookup_context_value(context, "summary.failed") is not None
            else (
                context.get("summary_failed")
                or context.get("failed_count")
                or context.get("errors_count")
                or 0
            )
        )

        return f"""<tr>
  <td style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:{bg};">
    {heading_div}
    <table border="0" cellpadding="0" cellspacing="0" width="100%">
      <tr>
        <td width="32%" bgcolor="#f3f6fa" style="padding:12px; border-radius:6px; text-align:center;">
          <div style="font-size:11px; color:#64748b; font-family:{SAFE_FONT_STACK};">{lbl1}</div>
          <div style="font-size:22px; font-weight:700; color:#1e3a5f; margin-top:4px; font-family:{SAFE_FONT_STACK};">{html.escape(str(val1))}</div>
        </td>
        <td width="2%">&nbsp;</td>
        <td width="32%" bgcolor="#ecfdf5" style="padding:12px; border-radius:6px; text-align:center;">
          <div style="font-size:11px; color:#065f46; font-family:{SAFE_FONT_STACK};">{lbl2}</div>
          <div style="font-size:22px; font-weight:700; color:#047857; margin-top:4px; font-family:{SAFE_FONT_STACK};">{html.escape(str(val2))}</div>
        </td>
        <td width="2%">&nbsp;</td>
        <td width="32%" bgcolor="#fef2f2" style="padding:12px; border-radius:6px; text-align:center;">
          <div style="font-size:11px; color:#991b1b; font-family:{SAFE_FONT_STACK};">{lbl3}</div>
          <div style="font-size:22px; font-weight:700; color:#b91c1c; margin-top:4px; font-family:{SAFE_FONT_STACK};">{html.escape(str(val3))}</div>
        </td>
      </tr>
    </table>
  </td>
</tr>"""

    if b_type == "table":
        cols = [str(c) for c in block.get("columns", ["name", "status", "detail"])]
        limit = clamp_int(block.get("limit"), 1, 20, 5)
        items = _extract_table_rows(block, context, cols)

        headers_html = "".join(
            f'<th align="left" bgcolor="#f2f5f9" style="padding:8px 10px; font-size:11px; font-weight:600; color:#475569; font-family:{SAFE_FONT_STACK};">{html.escape(_resolve_col_label(c))}</th>'
            for c in cols
        )

        rows_html = ""
        sliced_items = items[:limit]
        if not sliced_items:
            rows_html = (
                f'<tr><td colspan="{len(cols)}" style="padding:12px 10px; font-size:12px; '
                f'color:#64748b; text-align:center; font-family:{SAFE_FONT_STACK};">'
                "Không có dữ liệu mục cần kiểm tra.</td></tr>"
            )
        else:
            for item in sliced_items:
                tds = "".join(
                    f'<td style="padding:8px 10px; font-size:12px; color:#1e293b; border-bottom:1px solid #e5eaf1; font-family:{SAFE_FONT_STACK};">{html.escape(str(item.get(c, "")))}</td>'
                    for c in cols
                )
                rows_html += f"<tr>{tds}</tr>"

        heading_div = (
            f'<div style="font-size:{size}px; font-weight:600; color:{color}; margin-bottom:8px; font-family:{SAFE_FONT_STACK};">{text_content}</div>'
            if raw_text.strip()
            else ""
        )

        return f"""<tr>
  <td style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:{bg};">
    {heading_div}
    <table border="0" cellpadding="0" cellspacing="0" width="100%" style="border-collapse:collapse; width:100%;">
      <thead><tr>{headers_html}</tr></thead>
      <tbody>{rows_html}</tbody>
    </table>
  </td>
</tr>"""

    if b_type == "info":
        custom_items = block.get("items")
        valid_items = (
            [it for it in custom_items if isinstance(it, dict)]
            if isinstance(custom_items, list)
            else []
        )
        heading_div = (
            f'<div style="font-size:{size}px; font-weight:600; color:{color}; margin-bottom:8px; font-family:{SAFE_FONT_STACK};">{text_content}</div>'
            if raw_text.strip()
            else ""
        )

        if valid_items:
            kv_rows: list[str] = []
            total_kv = len(valid_items)
            for idx, itm in enumerate(valid_items):
                raw_k = itm.get("key") if itm.get("key") is not None else itm.get("label", "")
                k_html = format_safe_inline_text(str(raw_k), context)
                v_html = format_safe_inline_text(str(itm.get("value", "")), context)
                is_mono = bool(itm.get("mono", False))
                v_font = MONO_FONT_STACK if is_mono else SAFE_FONT_STACK
                row_border = "border-bottom:1px solid #e2e8f0;" if idx < total_kv - 1 else ""
                kv_rows.append(
                    f"<tr>"
                    f'<td width="38%" valign="top" style="width:38%; padding:9px 12px; font-size:12px; color:#64748b; {row_border} font-family:{SAFE_FONT_STACK};">{k_html}</td>'
                    f'<td width="62%" valign="top" style="width:62%; padding:9px 12px; font-size:13px; font-weight:600; color:#1e293b; {row_border} font-family:{v_font};">{v_html}</td>'
                    f"</tr>"
                )
            rows_joined = "\n      ".join(kv_rows)
            return f"""<tr>
  <td align="{align}" style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:{bg};">
    {heading_div}
    <table border="0" cellpadding="0" cellspacing="0" width="100%" bgcolor="#f8fafc" style="width:100%; background-color:#f8fafc; border:1px solid #e2e8f0; border-radius:6px; border-collapse:separate; border-spacing:0;">
      {rows_joined}
    </table>
  </td>
</tr>"""

        # Fallback V1 khi items rỗng hoặc không có
        period_val = html.escape(str(_lookup_context_value(context, "batch.period") or "—"))
        actor_val = html.escape(str(_lookup_context_value(context, "actor.name") or "—"))
        run_code_val = html.escape(str(_lookup_context_value(context, "batch.run_code") or "—"))
        return f"""<tr>
  <td align="{align}" style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:{bg};">
    {heading_div}
    <table border="0" cellpadding="0" cellspacing="0" width="100%" style="font-size:12px; color:#475569; line-height:1.8; font-family:{SAFE_FONT_STACK};">
      <tr><td><strong>Kỳ đối soát:</strong> {period_val}</td></tr>
      <tr><td><strong>Người thực hiện:</strong> {actor_val}</td></tr>
      <tr><td><strong>Mã phiên chạy:</strong> {run_code_val}</td></tr>
    </table>
  </td>
</tr>"""

    if b_type == "indicator":
        ind_type = block.get("indicator_type", "dot")
        tone = str(block.get("tone") or "").strip().lower()
        if tone in CALLOUT_TONES:
            ind_bg = CALLOUT_TONES[tone]["bg"]
            ind_color = CALLOUT_TONES[tone]["border"]
            border_color = CALLOUT_TONES[tone]["border"]
        else:
            ind_color = sanitize_color(
                block.get("indicator_color") or block.get("color"),
                "#2563eb",
            )
            ind_bg = sanitize_color(block.get("bg"), "#eff6ff")
            border_color = sanitize_color(block.get("border_color"), ind_color)

        ind_shape = block.get("indicator_shape", "round")
        dot_radius = "50%" if ind_shape == "round" else ("4px" if ind_shape == "rounded" else "0px")
        badge_radius = "999px" if ind_shape == "round" else ("4px" if ind_shape == "rounded" else "0px")

        if ind_type == "bar":
            return f"""<tr>
  <td align="{align}" style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:#ffffff;">
    <table border="0" cellpadding="0" cellspacing="0" width="100%">
      <tr>
        <td style="border-left:4px solid {ind_color}; background-color:{ind_bg}; padding:8px 12px; font-size:{size}px; color:{ind_color}; font-weight:600; font-family:{SAFE_FONT_STACK};">
          {text_content}
        </td>
      </tr>
    </table>
  </td>
</tr>"""
        elif ind_type == "badge":
            return f"""<tr>
  <td align="{align}" style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:#ffffff;">
    <span style="display:inline-block; padding:4px 12px; border-radius:{badge_radius}; background-color:{ind_bg}; color:{ind_color}; border:1px solid {border_color}; font-size:{size}px; font-weight:600; font-family:{SAFE_FONT_STACK};">{text_content}</span>
  </td>
</tr>"""
        else:
            return f"""<tr>
  <td align="{align}" style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:{bg}; font-size:{size}px; color:{color}; line-height:1.6; font-family:{SAFE_FONT_STACK};">
    <span style="display:inline-block; width:10px; height:10px; border-radius:{dot_radius}; background-color:{ind_color}; margin-right:8px; vertical-align:middle;"></span>{text_content}
  </td>
</tr>"""

    # Mặc định là khối text (hỗ trợ indicator gắn trước nếu có)
    has_indicator = bool(block.get("has_indicator", False))
    if has_indicator:
        ind_type = block.get("indicator_type", "dot")
        ind_color = sanitize_color(block.get("indicator_color"), "#2563eb")
        ind_shape = block.get("indicator_shape", "round")
        dot_radius = "50%" if ind_shape == "round" else ("4px" if ind_shape == "rounded" else "0px")
        badge_radius = "999px" if ind_shape == "round" else ("4px" if ind_shape == "rounded" else "0px")
        ind_label = format_safe_inline_text(str(block.get("indicator_text", "")), context)

        if ind_type == "bar":
            return f"""<tr>
  <td align="{align}" style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:{bg};">
    <table border="0" cellpadding="0" cellspacing="0" width="100%">
      <tr>
        <td style="border-left:4px solid {ind_color}; padding-left:12px; font-size:{size}px; color:{color}; line-height:1.6; font-family:{SAFE_FONT_STACK};">
          {text_content}
        </td>
      </tr>
    </table>
  </td>
</tr>"""
        elif ind_type == "badge":
            badge_label = ind_label or "THÔNG BÁO"
            badge_html = (
                f'<span style="display:inline-block; padding:2px 9px; border-radius:{badge_radius}; '
                f"background-color:{ind_color}1a; color:{ind_color}; border:1px solid {ind_color}; "
                f"font-size:11px; line-height:1.4; font-weight:700; margin-right:8px; vertical-align:middle; "
                f'font-family:{SAFE_FONT_STACK};">{badge_label}</span>'
            )
            return f"""<tr>
  <td align="{align}" style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:{bg}; font-size:{size}px; color:{color}; line-height:1.6; font-family:{SAFE_FONT_STACK};">
    {badge_html}{text_content}
  </td>
</tr>"""
        else:
            dot_html = (
                f'<span style="display:inline-block; width:10px; height:10px; border-radius:{dot_radius}; '
                f'background-color:{ind_color}; margin-right:8px; vertical-align:middle;"></span>'
            )
            return f"""<tr>
  <td align="{align}" style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:{bg}; font-size:{size}px; color:{color}; line-height:1.6; font-family:{SAFE_FONT_STACK};">
    {dot_html}{text_content}
  </td>
</tr>"""

    return f"""<tr>
  <td align="{align}" style="padding:{pad_top}px {pad_right}px {pad_bottom}px {pad_left}px; background-color:{bg}; font-size:{size}px; color:{color}; line-height:1.6; font-family:{SAFE_FONT_STACK};">
    {text_content}
  </td>
</tr>"""


def _render_brand_header_tr(shell: dict[str, Any], context: dict[str, Any]) -> str:
    """Dựng hàng <tr> Header của Master Brand Shell (dùng chung cho Soạn thảo và Xem trước HTML)."""
    title_html = format_safe_inline_text(shell["title"], context)
    subtitle_html = (
        format_safe_inline_text(shell["subtitle"], context)
        if shell["subtitle"].strip()
        else ""
    )
    pill_td = (
        f'<td align="right" valign="middle">'
        f'<span style="display:inline-block; background-color:#eff6ff; color:#0F6CBD; '
        f"border:1px solid #bfdbfe; border-radius:999px; padding:3px 10px; "
        f'font-size:11px; line-height:1.4; font-weight:600; font-family:{SAFE_FONT_STACK};">'
        f"{subtitle_html}</span></td>"
        if subtitle_html
        else ""
    )
    return f"""<tr>
  <td bgcolor="#ffffff" style="padding:16px 24px; background-color:#ffffff; border-bottom:1px solid #e5eaf1;">
    <table border="0" cellpadding="0" cellspacing="0" width="100%">
      <tr>
        <td align="left" valign="middle" style="font-size:16px; font-weight:700; color:#0F6CBD; font-family:{SAFE_FONT_STACK};">
          {title_html}
        </td>
        {pill_td}
      </tr>
    </table>
  </td>
</tr>"""


def _render_brand_footer_tr(shell: dict[str, Any], context: dict[str, Any]) -> str:
    """Dựng hàng <tr> Footer của Master Brand Shell (dùng chung cho Soạn thảo và Xem trước HTML)."""
    footer_html = format_safe_inline_text(shell["footerText"], context)
    return f"""<tr>
  <td align="left" bgcolor="#f8fafc" style="padding:14px 24px; background-color:#f8fafc; border-top:1px solid #e5eaf1; font-size:12px; color:#64748b; line-height:1.5; font-family:{SAFE_FONT_STACK};">
    {footer_html}
  </td>
</tr>"""


def _wrap_tr_fragment(tr_html: str) -> str:
    """Bọc <tr> thành bảng HTML khép kín không dòng trống và không thụt đầu dòng cho Canvas Soạn thảo."""
    raw = (
        '<table border="0" cellpadding="0" cellspacing="0" width="100%" '
        'style="width:100%; border-collapse:collapse; border-spacing:0;">'
        f"<tbody>\n{tr_html}\n</tbody></table>"
    )
    return "\n".join(line.lstrip() for line in raw.splitlines() if line.strip())


def render_block_fragment_html(block: dict[str, Any], context: dict[str, Any]) -> str:
    """Biên dịch đúng 1 khối sang mảnh bảng HTML chuẩn (Single Source of Truth cho Edit Canvas)."""
    return _wrap_tr_fragment(_render_block_html(block, context))


def render_brand_shell_fragments_html(
    design: dict[str, Any],
    context: dict[str, Any],
) -> tuple[str | None, str | None]:
    """Biên dịch Header & Footer của Master Brand Shell sang mảnh bảng HTML cho Edit Canvas."""
    shell = _extract_brand_shell(design)
    if not shell["enabled"]:
        return None, None
    header_frag = _wrap_tr_fragment(_render_brand_header_tr(shell, context))
    footer_frag = (
        _wrap_tr_fragment(_render_brand_footer_tr(shell, context))
        if shell["footerText"].strip()
        else None
    )
    return header_frag, footer_frag


def render_html_email(
    design: dict[str, Any],
    context: dict[str, Any],
    preheader: str = "",
    *,
    embed_preview: bool = False,
) -> str:
    """Biên dịch Design JSON thành Table-based HTML hoàn chỉnh tương thích Outlook & Gmail."""
    canvas = design.get("canvasSettings", {})
    max_width = clamp_int(canvas.get("maxWidth"), 320, 800, 600)
    bg_color = sanitize_color(canvas.get("bgColor"), "#f3f5f9")
    blocks = design.get("blocks", [])
    shell = _extract_brand_shell(design)

    # Preheader ẩn
    preheader_html = ""
    if preheader:
        resolved_pre = resolve_tokens(preheader, context, escape_html=True)
        preheader_html = f"""<div style="display:none; font-size:1px; color:#333333; line-height:1px; max-height:0px; max-width:0px; opacity:0; overflow:hidden;">
  {resolved_pre}
</div>"""

    rendered_rows: list[str] = []

    # Master Brand Shell Header (khi enabled=True)
    top_border_css = ""
    if shell["enabled"]:
        top_border_css = "border-top:4px solid #0F6CBD; "
        rendered_rows.append(_render_brand_header_tr(shell, context))

    # Render từng block thỏa mãn condition
    for b in blocks:
        cond = b.get("condition", "always")
        if evaluate_condition(cond, context):
            rendered_rows.append(_render_block_html(b, context))

    # Master Brand Shell Footer (khi enabled=True)
    if shell["enabled"] and shell["footerText"].strip():
        rendered_rows.append(_render_brand_footer_tr(shell, context))

    body_content = "\n".join(rendered_rows)
    outer_pad = "0" if embed_preview else "20px 0"

    return f"""<!DOCTYPE html>
<html lang="vi" xmlns="http://www.w3.org/1999/xhtml">
<head>
  <meta http-equiv="Content-Type" content="text/html; charset=UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <title>ReconHub Notification</title>
</head>
<body style="margin:0; padding:0; background-color:{bg_color}; font-family:{SAFE_FONT_STACK}; -webkit-font-smoothing:antialiased;">
  {preheader_html}
  <table border="0" cellpadding="0" cellspacing="0" width="100%" bgcolor="{bg_color}" style="background-color:{bg_color};">
    <tr>
      <td align="center" style="padding:{outer_pad};">
        <!-- Container chính tối đa {max_width}px -->
        <table border="0" cellpadding="0" cellspacing="0" width="{max_width}" style="max-width:{max_width}px; width:100%; background-color:#ffffff; {top_border_css}border-radius:8px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,0.05);">
          {body_content}
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def render_plain_text(design: dict[str, Any], context: dict[str, Any]) -> str:
    """Sinh phiên bản Plain Text từ Design JSON."""
    blocks = design.get("blocks", [])
    shell = _extract_brand_shell(design)
    lines: list[str] = []

    if shell["enabled"]:
        shell_title = _format_plain_inline_text(shell["title"], context).strip()
        shell_sub = _format_plain_inline_text(shell["subtitle"], context).strip()
        lines.append(
            f"=== {shell_title} | {shell_sub} ===" if shell_sub else f"=== {shell_title} ==="
        )

    for b in blocks:
        cond = b.get("condition", "always")
        if not evaluate_condition(cond, context):
            continue

        b_type = str(b.get("type", "text"))
        raw_text = str(b.get("text", "") or "")
        t = _format_plain_inline_text(raw_text, context)

        if b_type == "header":
            lines.append(f"=== {t.upper()} ===")
        elif b_type == "divider":
            lines.append("-" * 40)
        elif b_type == "spacer":
            lines.append("")
        elif b_type == "button":
            url_token = str(b.get("url") or "links.result")
            url = _resolve_button_href(url_token, context, expand_app_url=False)
            lines.append(f"[{t}]: {url}")
        elif b_type in ("callout", "alert"):
            raw_title = str(b.get("title") or "").strip()
            if raw_title:
                t_title = _format_plain_inline_text(raw_title, context)
                lines.append(f"[{t_title}] {t}".strip())
            else:
                lines.append(t)
        elif b_type == "info":
            custom_items = b.get("items")
            valid_items = (
                [it for it in custom_items if isinstance(it, dict)]
                if isinstance(custom_items, list)
                else []
            )
            info_lines: list[str] = []
            if t.strip():
                info_lines.append(t.strip())
            if valid_items:
                for itm in valid_items:
                    raw_k = itm.get("key") if itm.get("key") is not None else itm.get("label", "")
                    k_txt = _format_plain_inline_text(str(raw_k), context)
                    v_txt = _format_plain_inline_text(str(itm.get("value", "")), context)
                    info_lines.append(f"- {k_txt}: {v_txt}")
            else:
                info_lines.extend(
                    [
                        f"- Kỳ đối soát: {_lookup_context_value(context, 'batch.period') or '—'}",
                        f"- Người thực hiện: {_lookup_context_value(context, 'actor.name') or '—'}",
                        f"- Mã phiên chạy: {_lookup_context_value(context, 'batch.run_code') or '—'}",
                    ]
                )
            lines.append("\n".join(info_lines))
        elif b_type == "kpi":
            raw_metrics = b.get("metrics")
            valid_metrics = (
                [m for m in raw_metrics if isinstance(m, dict)][:4]
                if isinstance(raw_metrics, list)
                else []
            )
            if valid_metrics:
                parts = [
                    f"{_format_plain_inline_text(str(m.get('label') or ''), context)}: "
                    f"{_resolve_metric_value(m.get('value'), context, escape_html=False)}"
                    for m in valid_metrics
                ]
                prefix = f"[KẾT QUẢ] {t}:" if t.strip() else "[KẾT QUẢ]:"
                lines.append(f"{prefix} {' | '.join(parts)}")
            else:
                lbl1 = _format_plain_inline_text(str(b.get("kpi1_label") or "Tổng số"), context)
                val1 = (
                    _lookup_context_value(context, "summary.total")
                    if _lookup_context_value(context, "summary.total") is not None
                    else (
                        context.get("summary_total")
                        or context.get("items_count")
                        or context.get("total")
                        or 0
                    )
                )
                lbl2 = _format_plain_inline_text(str(b.get("kpi2_label") or "Thành công"), context)
                val2 = (
                    _lookup_context_value(context, "summary.success")
                    if _lookup_context_value(context, "summary.success") is not None
                    else (context.get("summary_success") or context.get("success_count") or 0)
                )
                lbl3 = _format_plain_inline_text(str(b.get("kpi3_label") or "Lỗi"), context)
                val3 = (
                    _lookup_context_value(context, "summary.failed")
                    if _lookup_context_value(context, "summary.failed") is not None
                    else (
                        context.get("summary_failed")
                        or context.get("failed_count")
                        or context.get("errors_count")
                        or 0
                    )
                )
                lines.append(f"[KẾT QUẢ] {t}: {lbl1}: {val1} | {lbl2}: {val2} | {lbl3}: {val3}")
        elif b_type == "table":
            if t.strip():
                lines.append(f"[{t}]")
            cols = [str(c) for c in b.get("columns", ["name", "status", "detail"])]
            limit = clamp_int(b.get("limit"), 1, 20, 5)
            items = _extract_table_rows(b, context, cols)
            for item in items[:limit]:
                row_str = " | ".join(f"{_resolve_col_label(c)}: {item.get(c, '')}" for c in cols)
                lines.append(f"  * {row_str}")
        elif b_type == "indicator":
            lines.append(f"[•] {t}")
        else:
            if b.get("has_indicator"):
                ind_label = _format_plain_inline_text(str(b.get("indicator_text", "")), context)
                if ind_label:
                    lines.append(f"[{ind_label}] {t}")
                else:
                    lines.append(f"• {t}")
            else:
                lines.append(t)

    if shell["enabled"] and shell["footerText"].strip():
        shell_footer = _format_plain_inline_text(shell["footerText"], context).strip()
        if shell_footer:
            lines.append("-" * 40)
            lines.append(shell_footer)

    return "\n\n".join(line for line in lines if line.strip())
