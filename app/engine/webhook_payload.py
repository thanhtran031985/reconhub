"""Bộ biến đổi định dạng JSON Payload an toàn cho Outbound Webhook (AWS EventBridge Input Transformer style).

Thiết kế hàm thuần (app/engine):
- Tuyệt đối không dùng eval/Jinja2 SSTI hay nối chuỗi JSON thô dễ bị JSON Injection khi dữ liệu chứa dấu ngoặc kép/xuống dòng.
- Phân tích cú pháp mẫu thành cây JSON AST ở bước lưu/thực thi:
  + Cho phép nội suy chuỗi trong dấu ngoặc kép: ``"msg": "[{{event_type}}] {{data.dataset_code | '-'}}"``
  + Cho phép truyền giá trị có kiểu gốc (số, boolean, null, object, array) không ngoặc kép:
    ``"rows": {{data.inserted_rows | 0}}, "detail": {{data}}``
- Hỗ trợ các chế độ tích hợp sẵn của doanh nghiệp:
  + ``STANDARD``: Envelope chuẩn của ReconHub ``{event_type, event_key, emitted_at, data}``
  + ``DATA_ONLY``: Chỉ gửi đối tượng ``data`` phẳng (bỏ lớp vỏ envelope)
  + ``SLACK_CHAT``: Định dạng ``{"text": "..."}`` tương thích Slack / Google Chat / Mattermost
  + ``TEAMS_CARD``: Định dạng ``MessageCard`` tương thích Microsoft Teams Incoming Webhook
  + ``CUSTOM_JSON``: Biến đổi theo mẫu JSON AST tùy chỉnh của quản trị viên.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Final

from app.core.config import build_public_url
from app.engine.webhook_events import build_audit_sample_envelope

OUTBOUND_PAYLOAD_MODES: Final[tuple[str, ...]] = (
    "STANDARD",
    "DATA_ONLY",
    "SLACK_CHAT",
    "TEAMS_CARD",
    "CUSTOM_JSON",
)

MAX_PAYLOAD_TEMPLATE_CHARS: Final[int] = 16384

_VAR_PATH_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*$")
_STRING_PLACEHOLDER_RE: Final[re.Pattern[str]] = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
_RAW_SLOT_PREFIX: Final[str] = "__RECONHUB_AST_RAW_SLOT_9f3c7a_"
_RAW_SLOT_SUFFIX: Final[str] = "__"

DEFAULT_CUSTOM_PAYLOAD_TEMPLATE: Final[str] = (
    "{\n"
    '  "source": "ReconHub",\n'
    '  "event": "{{event_type}}",\n'
    '  "eventKey": "{{event_key | \'\'}}",\n'
    '  "timestamp": "{{emitted_at}}",\n'
    '  "datasetCode": {{data.dataset_code | null}},\n'
    '  "batchId": {{data.batch_id | null}},\n'
    '  "insertedRows": {{data.inserted_rows | 0}},\n'
    '  "runId": {{data.run_id | null}},\n'
    '  "discrepancyCount": {{data.discrepancy_count | 0}},\n'
    '  "payload": {{data}}\n'
    "}"
)


def _parse_placeholder_expr(raw_expr: str) -> tuple[str, bool, Any]:
    """Tách biểu thức ``path`` hoặc ``path | fallback`` bên trong ``{{ ... }}``."""
    expr = raw_expr.strip()
    if not expr:
        raise ValueError("Biến mẫu Payload '{{}}' không được để trống.")

    if "|" in expr:
        path_part, fallback_part = expr.split("|", 1)
        var_path = path_part.strip()
        has_fallback = True
        fb_val = _parse_fallback_literal(fallback_part.strip())
    else:
        var_path = expr
        has_fallback = False
        fb_val = None

    if not _VAR_PATH_RE.match(var_path):
        raise ValueError(
            f"Tên biến mẫu Payload '{var_path}' không hợp lệ (chỉ dùng chữ cái, chữ số, gạch dưới và dấu chấm như data.dataset_code)."
        )
    return var_path, has_fallback, fb_val


def _reject_non_finite_constant(token: str) -> Any:
    raise ValueError(f"Giá trị JSON không chuẩn '{token}' không được hỗ trợ.")


def _parse_fallback_literal(raw_fb: str) -> Any:
    """Chuyển giá trị mặc định sau dấu ``|`` sang kiểu gốc an toàn."""
    if raw_fb == "":
        return ""
    if len(raw_fb) >= 2 and raw_fb[0] == "'" and raw_fb[-1] == "'":
        return raw_fb[1:-1]
    try:
        return json.loads(raw_fb, parse_constant=_reject_non_finite_constant)
    except Exception:
        return raw_fb


def _preprocess_template_to_json_ast(
    template_text: str,
) -> tuple[Any, list[tuple[str, bool, Any]]]:
    """Chuyển các token ``{{ ... }}`` nằm ngoài chuỗi JSON sang slot tạm để ``json.loads`` kiểm tra cây cú pháp."""
    cleaned = (template_text or "").strip()
    if not cleaned:
        raise ValueError("Mẫu JSON Payload tùy chỉnh không được để trống khi chọn chế độ CUSTOM_JSON.")
    if len(cleaned) > MAX_PAYLOAD_TEMPLATE_CHARS:
        raise ValueError(f"Mẫu JSON Payload vượt quá giới hạn {MAX_PAYLOAD_TEMPLATE_CHARS} ký tự.")

    raw_slots: list[tuple[str, bool, Any]] = []
    out_chars: list[str] = []
    in_string = False
    escaped = False
    idx = 0
    length = len(cleaned)

    while idx < length:
        ch = cleaned[idx]
        if in_string:
            out_chars.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            idx += 1
            continue

        if ch == '"':
            in_string = True
            out_chars.append(ch)
            idx += 1
            continue

        if ch == "{" and idx + 1 < length and cleaned[idx + 1] == "{":
            end_idx = cleaned.find("}}", idx + 2)
            if end_idx == -1:
                raise ValueError("Mẫu JSON Payload có cặp ngoặc biến '{{' chưa được đóng '}}'.")
            inner_expr = cleaned[idx + 2 : end_idx]
            parsed_slot = _parse_placeholder_expr(inner_expr)
            slot_no = len(raw_slots)
            raw_slots.append(parsed_slot)
            out_chars.append(f'"{_RAW_SLOT_PREFIX}{slot_no}{_RAW_SLOT_SUFFIX}"')
            idx = end_idx + 2
            continue

        out_chars.append(ch)
        idx += 1

    preprocessed = "".join(out_chars)
    try:
        ast_root = json.loads(preprocessed, parse_constant=_reject_non_finite_constant)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Cú pháp mẫu JSON Payload không hợp lệ (dòng {exc.lineno}, cột {exc.colno}): {exc.msg}.") from exc

    # Kiểm tra luôn mọi biến {{...}} nằm bên trong chuỗi JSON
    _validate_string_placeholders_in_ast(ast_root, raw_slots)

    # Gốc JSON sau render phải là Object hoặc Array (hoặc slot trỏ tới Object như {{data}})
    if not isinstance(ast_root, (dict, list)):
        is_root_slot = (
            isinstance(ast_root, str)
            and ast_root.startswith(_RAW_SLOT_PREFIX)
            and ast_root.endswith(_RAW_SLOT_SUFFIX)
        )
        if not is_root_slot:
            raise ValueError("Mẫu JSON Payload phải là đối tượng JSON ({...}) hoặc mảng JSON ([...]).")

    return ast_root, raw_slots


def _validate_string_placeholders_in_ast(node: Any, raw_slots: list[tuple[str, bool, Any]]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            _validate_string_literal_tokens(str(k), raw_slots)
            _validate_string_placeholders_in_ast(v, raw_slots)
    elif isinstance(node, list):
        for item in node:
            _validate_string_placeholders_in_ast(item, raw_slots)
    elif isinstance(node, str):
        _validate_string_literal_tokens(node, raw_slots)


def _validate_string_literal_tokens(text: str, raw_slots: list[tuple[str, bool, Any]]) -> None:
    if text.startswith(_RAW_SLOT_PREFIX) and text.endswith(_RAW_SLOT_SUFFIX):
        slot_str = text[len(_RAW_SLOT_PREFIX) : -len(_RAW_SLOT_SUFFIX)]
        if slot_str.isdigit() and int(slot_str) < len(raw_slots):
            return
    # Phát hiện '{{' lẻ chưa đóng trong chuỗi
    stripped_valid = _STRING_PLACEHOLDER_RE.sub("", text)
    if "{{" in stripped_valid or "}}" in stripped_valid:
        raise ValueError("Chuỗi trong mẫu JSON Payload có dấu '{{' hoặc '}}' chưa khớp cặp.")
    for match in _STRING_PLACEHOLDER_RE.finditer(text):
        _parse_placeholder_expr(match.group(1))


def validate_payload_template(template_text: str) -> str:
    """Kiểm tra tính hợp lệ của mẫu JSON Payload tùy chỉnh trước khi lưu DB."""
    _preprocess_template_to_json_ast(template_text)
    return template_text.strip()


def resolve_envelope_variable(
    envelope: Mapping[str, Any],
    var_path: str,
    *,
    has_fallback: bool = False,
    fallback_value: Any = None,
) -> Any:
    """Tra cứu đường dẫn biến (VD ``event_type``, ``data.dataset_code``) trên envelope sự kiện."""
    parts = var_path.split(".")
    found, val = _walk_mapping_path(envelope, parts)

    # Hỗ trợ viết tắt 1 cấp (VD {{dataset_code}} tự tìm trong envelope["data"]["dataset_code"])
    if (not found or val is None) and len(parts) == 1:
        data_sub = envelope.get("data")
        if isinstance(data_sub, Mapping):
            sub_found, sub_val = _walk_mapping_path(data_sub, parts)
            if sub_found and sub_val is not None:
                found, val = True, sub_val

    if not found or val is None:
        return fallback_value if has_fallback else None
    return val


def _walk_mapping_path(root: Mapping[str, Any], parts: list[str]) -> tuple[bool, Any]:
    cur: Any = root
    for seg in parts:
        if seg.startswith("_") or not isinstance(cur, Mapping) or seg not in cur:
            return False, None
        cur = cur[seg]
    return True, cur


def _stringify_for_interpolation(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False, separators=(",", ":"), default=str)
    return str(val)


def _render_ast_node(
    node: Any,
    envelope: Mapping[str, Any],
    raw_slots: list[tuple[str, bool, Any]],
) -> Any:
    if isinstance(node, dict):
        rendered_dict: dict[str, Any] = {}
        for k, v in node.items():
            rk = _render_ast_node(k, envelope, raw_slots)
            rendered_dict[str(rk)] = _render_ast_node(v, envelope, raw_slots)
        return rendered_dict
    if isinstance(node, list):
        return [_render_ast_node(item, envelope, raw_slots) for item in node]
    if isinstance(node, str):
        if node.startswith(_RAW_SLOT_PREFIX) and node.endswith(_RAW_SLOT_SUFFIX):
            slot_str = node[len(_RAW_SLOT_PREFIX) : -len(_RAW_SLOT_SUFFIX)]
            if slot_str.isdigit():
                slot_idx = int(slot_str)
                if 0 <= slot_idx < len(raw_slots):
                    v_path, has_fb, fb_val = raw_slots[slot_idx]
                    return resolve_envelope_variable(
                        envelope,
                        v_path,
                        has_fallback=has_fb,
                        fallback_value=fb_val,
                    )

        def _replace_match(m: re.Match[str]) -> str:
            v_path, has_fb, fb_val = _parse_placeholder_expr(m.group(1))
            resolved = resolve_envelope_variable(
                envelope,
                v_path,
                has_fallback=has_fb,
                fallback_value=fb_val,
            )
            return _stringify_for_interpolation(resolved)

        return _STRING_PLACEHOLDER_RE.sub(_replace_match, node)
    return node


def _format_human_summary_line(envelope: Mapping[str, Any]) -> tuple[str, str, str]:
    """Sinh ``(title, summary_text, theme_hex_for_teams_protocol)`` cho thông báo Chat/Teams."""
    ev_type = str(envelope.get("event_type") or "EVENT").upper()
    ev_key = str(envelope.get("event_key") or "-")
    emitted = str(envelope.get("emitted_at") or "-")
    raw_data = envelope.get("data")
    data: Mapping[str, Any] = raw_data if isinstance(raw_data, Mapping) else {}

    if ev_type == "INGEST_COMPLETED":
        ds = data.get("dataset_code") or data.get("dataset_id") or "-"
        ins = data.get("inserted_rows", 0)
        upd = data.get("updated_rows", 0)
        dele = data.get("deleted_rows", 0)
        mode = data.get("write_mode") or "-"
        title = f"[ReconHub] Nạp dữ liệu hoàn tất — Dataset {ds}"
        body = (
            f"Sự kiện: {ev_type} ({ev_key}) lúc {emitted} | "
            f"Dataset: {ds} | Chế độ: {mode} | Thêm: {ins}, Cập nhật: {upd}, Xóa cũ: {dele}."
        )
        return title, body, "107C41"

    if ev_type == "INGEST_FAILED":
        ds = data.get("dataset_code") or data.get("dataset_id") or "-"
        err = data.get("error_message") or data.get("error_code") or "Lỗi nạp dữ liệu"
        title = f"[ReconHub] Cảnh báo lỗi nạp dữ liệu — Dataset {ds}"
        body = f"Sự kiện: {ev_type} ({ev_key}) lúc {emitted} | Dataset: {ds} | Chi tiết: {err}"
        return title, body, "D13438"

    if ev_type in ("RECON_RUN_COMPLETED", "RECON_MISMATCH_DETECTED"):
        run_id = data.get("run_id") or ev_key
        tpl = data.get("template_code") or data.get("template_id") or "-"
        diff = data.get("discrepancy_count", 0)
        matched = data.get("cnt_matched", 0)
        is_mismatch = ev_type == "RECON_MISMATCH_DETECTED" or (isinstance(diff, int) and diff > 0)
        title = (
            f"[ReconHub] Phát hiện lệch đối soát — Phiên #{run_id}"
            if is_mismatch
            else f"[ReconHub] Đối soát hoàn tất khớp — Phiên #{run_id}"
        )
        body = (
            f"Sự kiện: {ev_type} lúc {emitted} | Mẫu: {tpl} | Phiên: #{run_id} | "
            f"Khớp: {matched}, Tổng dòng lệch/thiếu: {diff}."
        )
        return title, body, ("D83B01" if is_mismatch else "107C41")

    if ev_type == "REPORT_EXPORT_READY":
        exp_id = data.get("export_id") or ev_key
        rpt_code = data.get("report_code") or data.get("report_id") or "-"
        rpt_name = data.get("report_name")
        fmt = data.get("format") or "-"
        row_count = data.get("row_count", 0)
        created_by = data.get("created_by") or "-"
        dl_path = data.get("download_path") or "-"
        rpt_label = f"{rpt_code} ({rpt_name})" if rpt_name else str(rpt_code)
        title = f"[ReconHub] Xuất báo cáo hoàn tất — {rpt_code} (#{exp_id})"
        body = (
            f"Sự kiện: {ev_type} lúc {emitted} | Báo cáo: {rpt_label} | "
            f"Định dạng: {fmt} | Số dòng: {row_count} | Mã xuất: #{exp_id} | "
            f"Người tạo: {created_by} | Tải xuống: {dl_path}"
        )
        return title, body, "107C41"

    if ev_type == "REPORT_EXPORT_FAILED":
        exp_id = data.get("export_id") or ev_key
        rpt_code = data.get("report_code") or data.get("report_id") or "-"
        err = data.get("error_message") or data.get("error_code") or "Lỗi xuất file báo cáo"
        title = f"[ReconHub] Xuất báo cáo thất bại — {rpt_code} (#{exp_id})"
        body = f"Sự kiện: {ev_type} lúc {emitted} | Báo cáo: {rpt_code} | Mã xuất: #{exp_id} | Chi tiết: {err}"
        return title, body, "D13438"

    if ev_type == "BATCH_RUN_COMPLETED":
        batch_id = data.get("batch_id") or data.get("batch_run_id") or data.get("run_id") or ev_key
        batch_name = data.get("name") or data.get("batch_name") or f"#{batch_id}"
        period = data.get("period") or "-"
        status = str(data.get("status") or "DONE").strip().upper()
        cnt_done = data.get("done_items") if data.get("done_items") is not None else data.get("cnt_done", 0)
        cnt_failed = data.get("failed_items") if data.get("failed_items") is not None else data.get("cnt_failed", 0)
        cnt_items = data.get("total_items") if data.get("total_items") is not None else data.get("cnt_items")
        color_by_status = {
            "DONE": "107C41",
            "PARTIAL": "D83B01",
            "FAILED": "D13438",
        }
        color = color_by_status.get(status, "0078D4")
        title = f"[ReconHub] Chạy bộ đối soát hoàn tất ({status}) — {batch_name}"
        total_part = f" | Tổng mục: {cnt_items}" if cnt_items is not None else ""
        body = (
            f"Sự kiện: {ev_type} lúc {emitted} | Bộ đối soát: {batch_name} | "
            f"Kỳ: {period} | Trạng thái: {status}{total_part} | "
            f"Thành công: {cnt_done}, Lỗi: {cnt_failed}"
        )
        return title, body, color

    if ev_type == "OCR_DOC_APPROVED":
        doc_id = data.get("doc_id") or ev_key
        doc_type = data.get("doc_type_code") or "OCR"
        raw_header = data.get("header")
        header: Mapping[str, Any] = raw_header if isinstance(raw_header, Mapping) else {}
        doc_no = header.get("doc_no") or data.get("file_name") or f"#{doc_id}"
        total = header.get("total_amount")
        approved_by = data.get("approved_by") or "-"
        source_ch = data.get("source_channel") or "WEB_UI"
        total_part = f" | Tổng tiền: {total}" if total is not None else ""
        title = f"[ReconHub] Chứng từ OCR đã duyệt — {doc_type} {doc_no} (#{doc_id})"
        body = (
            f"Sự kiện: {ev_type} lúc {emitted} | Loại: {doc_type} | Số CT: {doc_no}{total_part} | "
            f"Nguồn: {source_ch} | Người duyệt: {approved_by}"
        )
        return title, body, "107C41"

    if ev_type == "OCR_DOC_READY":
        doc_id = data.get("doc_id") or ev_key
        doc_type = data.get("doc_type_code") or "OCR"
        file_name = data.get("file_name") or f"#{doc_id}"
        status = data.get("review_status") or "NEEDS_REVIEW"
        source_ch = data.get("source_channel") or "WATCH_FOLDER"
        title = f"[ReconHub] Chứng từ OCR mới chờ duyệt — {doc_type} ({file_name})"
        body = (
            f"Sự kiện: {ev_type} lúc {emitted} | Tệp: {file_name} | Loại: {doc_type} | "
            f"Trạng thái OCR: {status} | Kênh nguồn: {source_ch}"
        )
        return title, body, ("107C41" if status == "AUTO_OK" else "D83B01")

    if ev_type.startswith("AUDIT."):
        parts = ev_type.split(".")
        entity = data.get("entity") or (parts[1] if len(parts) > 1 else "-")
        action = data.get("action") or (parts[2] if len(parts) > 2 else "-")
        actor = data.get("actor") or "-"
        entity_id = data.get("entity_id") or ev_key
        title = f"[ReconHub] Sự kiện Audit — {entity}.{action}"
        body = (
            f"Sự kiện: {ev_type} lúc {emitted} | Thực thể: {entity} (#{entity_id}) | "
            f"Hành động: {action} | Người thực hiện: {actor}"
        )
        return title, body, "0078D4"

    msg = data.get("message") or f"Sự kiện hệ thống {ev_type}"
    title = f"[ReconHub] {ev_type}"
    body = f"{msg} | Mã: {ev_key} | Thời gian: {emitted}"
    return title, body, "0078D4"


def transform_outbound_payload(
    envelope: Mapping[str, Any],
    *,
    payload_mode: str = "STANDARD",
    payload_template: str | None = None,
) -> Any:
    """Biến đổi gói sự kiện chuẩn ``envelope`` sang cấu trúc JSON đích theo cấu hình Subscription."""
    mode = str(payload_mode or "STANDARD").strip().upper()
    if mode == "STANDARD":
        return dict(envelope)

    if mode == "DATA_ONLY":
        data_obj = envelope.get("data")
        if isinstance(data_obj, Mapping):
            return dict(data_obj)
        return {"data": data_obj}

    if mode == "SLACK_CHAT":
        title, body, _ = _format_human_summary_line(envelope)
        return {"text": f"{title}\n{body}"}

    if mode == "TEAMS_CARD":
        title, body, color_code = _format_human_summary_line(envelope)
        return {
            "@type": "MessageCard",
            "@context": "https://schema.org/extensions",
            "summary": title,
            "themeColor": color_code,
            "title": title,
            "text": body,
        }

    if mode == "CUSTOM_JSON":
        ast_root, raw_slots = _preprocess_template_to_json_ast(payload_template or "")
        rendered = _render_ast_node(ast_root, envelope, raw_slots)
        if not isinstance(rendered, (dict, list)):
            return {"value": rendered}
        return rendered

    raise ValueError(f"Chế độ định dạng Payload '{payload_mode}' không được hỗ trợ.")


def build_sample_preview_envelope(event_type: str = "INGEST_COMPLETED") -> dict[str, Any]:
    """Tạo gói sự kiện mẫu phục vụ nút Xem thử JSON trên giao diện quản trị."""
    ev = str(event_type or "INGEST_COMPLETED").strip().upper()
    if ev.startswith("AUDIT."):
        return build_audit_sample_envelope(ev)

    if ev in ("OCR_DOC_APPROVED", "OCR_DOC_READY"):
        is_approved = ev == "OCR_DOC_APPROVED"
        return {
            "event_type": ev,
            "event_key": f"ocr-doc-101-{'approved' if is_approved else 'ready'}",
            "emitted_at": "2026-12-09T14:20:00",
            "data": {
                "doc_id": 101,
                "batch_id": 24,
                "doc_type_code": "INVOICE",
                "source_channel": "WATCH_FOLDER",
                "channel_code": "INBOX_HOA_DON_HCM",
                "external_ref_id": "ERP-AP-20261209-001",
                "file_name": "HD_00001234_ABC.xml",
                "download_url": build_public_url("/download/ocr-doc/101"),
                "review_status": "APPROVED" if is_approved else "AUTO_OK",
                "approved_by": "ketoan01" if is_approved else None,
                "approved_at": "2026-12-09T14:20:00" if is_approved else None,
                "confidence_score": "0.98",
                "review_note": "Đã đối chiếu khớp PO và duyệt đẩy sang ERP" if is_approved else None,
                "header": {
                    "doc_no": "00001234",
                    "doc_series": "1C26TAA",
                    "doc_date": "2026-12-09",
                    "seller_name": "Công ty TNHH Cung Ứng ABC",
                    "seller_tax_code": "0312345678",
                    "buyer_name": "Công ty Cổ phần Logistics ReconHub",
                    "buyer_tax_code": "0309998888",
                    "currency": "VND",
                    "subtotal_amount": "15000000",
                    "tax_amount": "1500000",
                    "total_amount": "16500000",
                    "po_no": "PO-2026-0891",
                },
                "lines": [
                    {
                        "line_no": 1,
                        "item_code": "DV-VC-01",
                        "item_name": "Dịch vụ vận chuyển container tuyến HCM - Bình Dương",
                        "unit": "Chuyến",
                        "qty": "2",
                        "unit_price": "5000000",
                        "discount": "0",
                        "tax_rate": "10",
                        "line_amount": "10000000",
                    },
                    {
                        "line_no": 2,
                        "item_code": "DV-BX-02",
                        "item_name": "Phí bốc xếp và nâng hạ tại kho",
                        "unit": "Lần",
                        "qty": "5",
                        "unit_price": "1000000",
                        "discount": "0",
                        "tax_rate": "10",
                        "line_amount": "5000000",
                    },
                ],
            },
        }

    if ev == "REPORT_EXPORT_READY":
        return {
            "event_type": "REPORT_EXPORT_READY",
            "event_key": "report-export-88",
            "emitted_at": "2026-12-08T10:25:00",
            "data": {
                "export_id": 88,
                "run_id": 412,
                "report_id": 12,
                "report_code": "RPT_DOANH_THU_THANG",
                "report_name": "Báo cáo doanh thu tổng hợp theo tháng",
                "format": "XLSX",
                "row_count": 4820,
                "part_count": 1,
                "file_size": 245760,
                "created_by": "admin",
                "download_path": build_public_url("/download/report-export/88"),
            },
        }

    if ev == "REPORT_EXPORT_FAILED":
        return {
            "event_type": "REPORT_EXPORT_FAILED",
            "event_key": "report-export-89",
            "emitted_at": "2026-12-08T10:26:00",
            "data": {
                "export_id": 89,
                "run_id": 413,
                "report_id": 12,
                "report_code": "RPT_DOANH_THU_THANG",
                "report_name": "Báo cáo doanh thu tổng hợp theo tháng",
                "format": "XLSX",
                "error_message": "Quá thời gian truy vấn nguồn Oracle khi xuất file báo cáo",
                "created_by": "admin",
            },
        }

    if ev == "BATCH_RUN_COMPLETED":
        return {
            "event_type": "BATCH_RUN_COMPLETED",
            "event_key": "batch-run-21",
            "emitted_at": "2026-12-08T10:20:00",
            "data": {
                "batch_id": 21,
                "batch_def_id": 3,
                "name": "Bộ đối soát doanh thu cuối tháng",
                "period": "2026-12",
                "status": "DONE",
                "period_from": "2026-12-01T00:00:00",
                "period_to": "2026-12-31T23:59:59",
                "total_items": 12,
                "done_items": 12,
                "failed_items": 0,
                "skipped_items": 0,
                "not_run_items": 0,
                "created_by": "admin",
            },
        }

    if ev == "INGEST_FAILED":
        return {
            "event_type": "INGEST_FAILED",
            "event_key": "ingest-batch-14",
            "emitted_at": "2026-12-08T10:18:00",
            "data": {
                "batch_id": 14,
                "dataset_id": 1,
                "dataset_code": "DS_ACT_ASSET_DEPR",
                "flow_id": 1,
                "source_type": "REST_API",
                "error_code": "INGEST_TRANSFORM_ERROR",
                "error_message": "Thiếu cột bắt buộc DOC_NO trong dữ liệu nguồn",
            },
        }

    if ev in ("RECON_RUN_COMPLETED", "RECON_MISMATCH_DETECTED"):
        return {
            "event_type": ev,
            "event_key": "recon-run-1054",
            "emitted_at": "2026-12-07T21:15:00",
            "data": {
                "run_id": 1054,
                "template_id": 1,
                "template_code": "DTP_HOA_DON_TAC_NGHIEP",
                "cnt_matched": 195,
                "cnt_mismatch": 3,
                "cnt_missing_in_db": 2,
                "cnt_missing_in_excel": 0,
                "discrepancy_count": 5,
            },
        }

    return {
        "event_type": "INGEST_COMPLETED",
        "event_key": "ingest-batch-13",
        "emitted_at": "2026-12-07T21:17:23",
        "data": {
            "batch_id": 13,
            "dataset_id": 1,
            "dataset_code": "DS_ACT_ASSET_DEPR",
            "table_name": "RECON_DS_DS_ACT_ASSET_DEPR",
            "flow_id": 1,
            "source_type": "REST_API",
            "source_ref": "MANUAL:FLOW_ACT_ASSET_DEPRECIATION",
            "write_mode": "TRUNCATE_LOAD",
            "total_rows": 200,
            "inserted_rows": 200,
            "updated_rows": 0,
            "deleted_rows": 13003,
            "rejected_rows": 0,
            "range_from": None,
            "range_to": None,
            "row_count_cached": 200,
        },
    }
