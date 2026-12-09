"""Bộ biến đổi 2 chiều cho Trình thiết kế Mapping kéo thả Field -> JSON (Visual Webhook Payload Mapper).

Thiết kế 100% hàm thuần (app/engine — không gọi DB, không side-effect):
- Trích xuất cây dữ liệu nguồn từ gói sự kiện mẫu kèm kiểu dữ liệu, giá trị mẫu rút gọn an toàn
  và lọc bỏ tuyệt đối mọi khóa nội bộ (``_...``) hoặc nhạy cảm (``SENSITIVE_AUDIT_TOKENS``).
- Biên dịch 2 chiều giữa Cây trực quan (Mapper Tree) và chuỗi ``PAYLOAD_TEMPLATE`` chuẩn ``CUSTOM_JSON``
  tái sử dụng trực tiếp bộ phân tích AST an toàn từ ``app/engine/webhook_payload.py``.
- Nhập cấu trúc từ JSON mẫu của hệ thống đối tác (có giới hạn kích thước, độ sâu và số nút).
- Sinh 3 Preset 1-click chuẩn sản xuất (MS Teams Adaptive Card v1.4, Slack Block Kit, ERP Flat JSON)
  thích ứng ngữ cảnh cho toàn bộ 7 Domain Events và các sự kiện ``AUDIT.*``.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from app.core.audit import SENSITIVE_AUDIT_TOKENS
from app.engine.webhook_payload import (
    _RAW_SLOT_PREFIX,
    _RAW_SLOT_SUFFIX,
    _VAR_PATH_RE,
    MAX_PAYLOAD_TEMPLATE_CHARS,
    _preprocess_template_to_json_ast,
    validate_payload_template,
)

MAX_MAPPER_TREE_DEPTH: Final[int] = 12
MAX_MAPPER_TREE_NODES: Final[int] = 400
MAX_SAMPLE_PREVIEW_CHARS: Final[int] = 80

MAPPER_PRESET_KEYS: Final[tuple[str, ...]] = (
    "TEAMS_ADAPTIVE_CARD",
    "SLACK_BLOCK_KIT",
    "ERP_FLAT_JSON",
)

_PRESET_META: Final[dict[str, tuple[str, str]]] = {
    "TEAMS_ADAPTIVE_CARD": (
        "MS Teams Adaptive Card",
        "Thẻ Adaptive Card v1.4 cho Microsoft Teams Workflows",
    ),
    "SLACK_BLOCK_KIT": (
        "Slack Block Kit",
        "Khối thông báo Block Kit có tiêu đề, bảng trường và ngữ cảnh",
    ),
    "ERP_FLAT_JSON": (
        "ERP / REST JSON phẳng",
        "JSON phẳng giữ nguyên kiểu dữ liệu gốc kèm đối tượng payload",
    ),
}

_VALID_ROOT_NODE_TYPES: Final[frozenset[str]] = frozenset({"object", "array", "raw_expr"})


def _is_sensitive_or_private_key(key: str) -> bool:
    if not key or key.startswith("_"):
        return True
    lowered = key.lower()
    return any(tok in lowered for tok in SENSITIVE_AUDIT_TOKENS)


def _detect_value_type(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "boolean"
    if isinstance(val, (int, float)):
        return "number"
    if isinstance(val, Mapping):
        return "object"
    if isinstance(val, list):
        return "array"
    return "string"


def _truncate_preview(text: str, max_len: int = MAX_SAMPLE_PREVIEW_CHARS) -> str:
    if len(text) <= max_len:
        return text
    return f"{text[: max_len - 3]}..."


def _format_sample_preview(val: Any, value_type: str, visible_child_count: int = 0) -> str:
    if value_type == "null":
        return "null"
    if value_type == "boolean":
        return "true" if val else "false"
    if value_type == "number":
        return _truncate_preview(str(val))
    if value_type == "object":
        return f"Object ({visible_child_count} trường)"
    if value_type == "array":
        arr_len = len(val) if isinstance(val, Sequence) else 0
        return f"Array ({arr_len} phần tử)"
    single_line = str(val).replace("\r", " ").replace("\n", " ")
    return _truncate_preview(single_line)


def _default_fallback_for_type(value_type: str) -> Any:
    if value_type == "number":
        return 0
    if value_type == "boolean":
        return False
    if value_type == "string":
        return ""
    return None


def _build_token_raw(path: str, value_type: str) -> str:
    if path == "data":
        return "{{data}}"
    if value_type == "number":
        return f"{{{{{path} | 0}}}}"
    if value_type == "boolean":
        return f"{{{{{path} | false}}}}"
    return f"{{{{{path} | null}}}}"


def _extract_source_nodes_recursive(
    mapping: Mapping[str, Any],
    *,
    prefix: str,
    depth: int,
) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for raw_key, val in mapping.items():
        key = str(raw_key)
        if _is_sensitive_or_private_key(key):
            continue
        path = f"{prefix}.{key}" if prefix else key
        if not _VAR_PATH_RE.match(path):
            continue

        value_type = _detect_value_type(val)
        children: list[dict[str, Any]] = []
        if isinstance(val, Mapping) and depth < MAX_MAPPER_TREE_DEPTH:
            children = _extract_source_nodes_recursive(val, prefix=path, depth=depth + 1)

        nodes.append(
            {
                "key": key,
                "path": path,
                "value_type": value_type,
                "sample_preview": _format_sample_preview(
                    val,
                    value_type,
                    visible_child_count=len(children),
                ),
                "token_string": f"{{{{{path}}}}}",
                "token_raw": _build_token_raw(path, value_type),
                "default_fallback": _default_fallback_for_type(value_type),
                "children": children,
            }
        )
    return nodes


def extract_source_field_tree(envelope: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Trích xuất cây trường dữ liệu nguồn đệ quy từ gói sự kiện mẫu (đã lọc trường nhạy cảm)."""
    if not isinstance(envelope, Mapping):
        return []
    return _extract_source_nodes_recursive(envelope, prefix="", depth=0)


def _check_budget(depth: int, counter: list[int]) -> None:
    if depth > MAX_MAPPER_TREE_DEPTH:
        raise ValueError(
            f"Cây JSON vượt quá độ sâu tối đa cho phép ({MAX_MAPPER_TREE_DEPTH} cấp)."
        )
    counter[0] += 1
    if counter[0] > MAX_MAPPER_TREE_NODES:
        raise ValueError(
            f"Cây JSON vượt quá số lượng nút tối đa cho phép ({MAX_MAPPER_TREE_NODES} nút)."
        )


def _ensure_finite_fallback(val: Any) -> None:
    if isinstance(val, float) and not math.isfinite(val):
        raise ValueError("Giá trị mặc định (fallback) dạng số không được là NaN hoặc Infinity.")
    if isinstance(val, Mapping):
        for child_v in val.values():
            _ensure_finite_fallback(child_v)
    elif isinstance(val, list):
        for item in val:
            _ensure_finite_fallback(item)


def _ast_to_mapper_tree(
    node: Any,
    raw_slots: list[tuple[str, bool, Any]],
    *,
    depth: int,
    counter: list[int],
) -> dict[str, Any]:
    _check_budget(depth, counter)

    if isinstance(node, dict):
        children = [
            {
                "key": str(k),
                "node": _ast_to_mapper_tree(v, raw_slots, depth=depth + 1, counter=counter),
            }
            for k, v in node.items()
        ]
        return {"type": "object", "children": children}

    if isinstance(node, list):
        items = [
            _ast_to_mapper_tree(item, raw_slots, depth=depth + 1, counter=counter)
            for item in node
        ]
        return {"type": "array", "items": items}

    if isinstance(node, str):
        if raw_slots and node.startswith(_RAW_SLOT_PREFIX) and node.endswith(_RAW_SLOT_SUFFIX):
            slot_str = node[len(_RAW_SLOT_PREFIX) : -len(_RAW_SLOT_SUFFIX)]
            if slot_str.isdigit():
                slot_idx = int(slot_str)
                if 0 <= slot_idx < len(raw_slots):
                    v_path, has_fb, fb_val = raw_slots[slot_idx]
                    if has_fb:
                        _ensure_finite_fallback(fb_val)
                    return {
                        "type": "raw_expr",
                        "var_path": v_path,
                        "has_fallback": bool(has_fb),
                        "fallback": fb_val,
                    }
        return {"type": "string", "value": node}

    if isinstance(node, bool):
        return {"type": "boolean", "value": bool(node)}

    if isinstance(node, (int, float)):
        if isinstance(node, float) and not math.isfinite(node):
            raise ValueError("Giá trị số trong JSON không được là NaN hoặc Infinity.")
        return {"type": "number", "value": node}

    if node is None:
        return {"type": "null", "value": None}

    return {"type": "string", "value": str(node)}


def parse_template_to_mapper_tree(template_text: str) -> dict[str, Any]:
    """Phân tích chuỗi mẫu ``CUSTOM_JSON`` AST sang cây trực quan (Mapper Tree)."""
    ast_root, raw_slots = _preprocess_template_to_json_ast(template_text)
    counter = [0]
    return _ast_to_mapper_tree(ast_root, raw_slots, depth=0, counter=counter)


def _format_raw_expr_node(node: Mapping[str, Any]) -> str:
    var_path = str(node.get("var_path") or "").strip()
    if (
        not var_path
        or not _VAR_PATH_RE.match(var_path)
        or any(seg.startswith("_") for seg in var_path.split("."))
    ):
        raise ValueError(
            f"Đường dẫn biến '{var_path}' không hợp lệ "
            "(chỉ dùng chữ cái, chữ số, gạch dưới, dấu chấm và không bắt đầu bằng gạch dưới)."
        )

    has_fallback = bool(node.get("has_fallback", False))
    if not has_fallback:
        return f"{{{{{var_path}}}}}"

    fallback = node.get("fallback")
    if isinstance(fallback, float) and not math.isfinite(fallback):
        raise ValueError("Giá trị mặc định (fallback) dạng số không được là NaN hoặc Infinity.")

    try:
        fb_literal = json.dumps(fallback, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Giá trị mặc định (fallback) cho biến '{var_path}' không hợp lệ.") from exc

    if isinstance(fallback, str) and "}}" in fb_literal:
        fb_literal = fb_literal.replace("}}", r"\u007d\u007d")
    elif "}}" in fb_literal:
        raise ValueError("Giá trị mặc định (fallback) không được chứa chuỗi '}}'.")

    if fb_literal.endswith("}"):
        return f"{{{{{var_path} | {fb_literal} }}}}"
    return f"{{{{{var_path} | {fb_literal}}}}}"


def _compile_node(
    node: Mapping[str, Any],
    *,
    depth: int,
    indent: int,
    counter: list[int],
) -> str:
    if not isinstance(node, Mapping):
        raise ValueError("Nút trong cây Mapper phải là đối tượng cấu trúc hợp lệ.")

    _check_budget(depth, counter)

    node_type = str(node.get("type") or "").strip().lower()

    if node_type == "object":
        raw_children = node.get("children")
        if not isinstance(raw_children, list):
            raise ValueError("Danh sách thuộc tính (children) của nút object phải là mảng.")
        if not raw_children:
            return "{}"

        lines: list[str] = []
        seen_keys: set[str] = set()
        child_pad = " " * (indent * (depth + 1)) if indent > 0 else ""
        close_pad = " " * (indent * depth) if indent > 0 else ""

        for entry in raw_children:
            if not isinstance(entry, Mapping):
                raise ValueError("Mỗi phần tử trong nút object phải có khóa (key) và giá trị (node).")
            raw_key = entry.get("key")
            if not isinstance(raw_key, str) or not raw_key.strip():
                raise ValueError("Tên khóa JSON không được để trống.")
            if raw_key in seen_keys:
                raise ValueError(f"Khóa JSON '{raw_key}' bị trùng lặp trong cùng đối tượng.")
            seen_keys.add(raw_key)
            child_node = entry.get("node")
            if not isinstance(child_node, Mapping):
                raise ValueError(f"Giá trị của khóa '{raw_key}' phải là một nút hợp lệ.")

            escaped_key = json.dumps(raw_key, ensure_ascii=False)
            compiled_val = _compile_node(child_node, depth=depth + 1, indent=indent, counter=counter)
            if indent > 0:
                lines.append(f"{child_pad}{escaped_key}: {compiled_val}")
            else:
                lines.append(f"{escaped_key}: {compiled_val}")

        if indent > 0:
            return "{\n" + ",\n".join(lines) + f"\n{close_pad}}}"
        return "{" + ", ".join(lines) + "}"

    if node_type == "array":
        raw_items = node.get("items")
        if not isinstance(raw_items, list):
            raise ValueError("Danh sách phần tử (items) của nút array phải là mảng.")
        if not raw_items:
            return "[]"

        item_pad = " " * (indent * (depth + 1)) if indent > 0 else ""
        close_pad = " " * (indent * depth) if indent > 0 else ""
        compiled_items: list[str] = []

        for item in raw_items:
            if not isinstance(item, Mapping):
                raise ValueError("Mỗi phần tử trong mảng phải là một nút hợp lệ.")
            compiled_val = _compile_node(item, depth=depth + 1, indent=indent, counter=counter)
            if indent > 0:
                compiled_items.append(f"{item_pad}{compiled_val}")
            else:
                compiled_items.append(compiled_val)

        if indent > 0:
            return "[\n" + ",\n".join(compiled_items) + f"\n{close_pad}]"
        return "[" + ", ".join(compiled_items) + "]"

    if node_type == "string":
        raw_val = node.get("value")
        text_val = "" if raw_val is None else str(raw_val)
        return json.dumps(text_val, ensure_ascii=False)

    if node_type == "raw_expr":
        return _format_raw_expr_node(node)

    if node_type == "number":
        num_val = node.get("value")
        if isinstance(num_val, bool) or not isinstance(num_val, (int, float)):
            raise ValueError("Giá trị của nút number phải là số hợp lệ.")
        if isinstance(num_val, float) and not math.isfinite(num_val):
            raise ValueError("Giá trị số không được là NaN hoặc Infinity.")
        return json.dumps(num_val, allow_nan=False)

    if node_type == "boolean":
        bool_val = node.get("value")
        if not isinstance(bool_val, bool):
            raise ValueError("Giá trị của nút boolean phải là true hoặc false.")
        return "true" if bool_val else "false"

    if node_type == "null":
        return "null"

    raise ValueError(f"Kiểu nút không hợp lệ trong cây Mapper: '{node_type}'.")


def compile_mapper_tree_to_template(
    tree_node: Mapping[str, Any],
    *,
    indent: int = 2,
) -> str:
    """Biên dịch cây trực quan (Mapper Tree) sang chuỗi mẫu ``CUSTOM_JSON`` hợp lệ."""
    if not isinstance(tree_node, Mapping):
        raise ValueError("Cây Mapper không hợp lệ.")
    if isinstance(indent, bool) or not isinstance(indent, int) or indent < 0 or indent > 8:
        raise ValueError("Giá trị thụt lề (indent) phải là số nguyên từ 0 đến 8.")

    root_type = str(tree_node.get("type") or "").strip().lower()
    if root_type not in _VALID_ROOT_NODE_TYPES:
        raise ValueError(
            "Gốc của mẫu JSON Payload phải là đối tượng (object), mảng (array) hoặc biểu thức gốc (raw_expr)."
        )

    counter = [0]
    compiled = _compile_node(tree_node, depth=0, indent=indent, counter=counter)
    validate_payload_template(compiled)
    return compiled


def _reject_nonstandard_json_constant(constant: str) -> Any:
    raise ValueError(f"JSON mẫu chứa hằng số không chuẩn '{constant}'.")


def import_partner_sample_json(sample_json_text: str) -> tuple[dict[str, Any], str]:
    """Phân tích JSON mẫu của hệ thống đối tác thành cặp ``(mapper_tree, canonical_template)``."""
    cleaned = (sample_json_text or "").strip()
    if not cleaned:
        raise ValueError("JSON mẫu của đối tác không được để trống.")
    if len(cleaned) > MAX_PAYLOAD_TEMPLATE_CHARS:
        raise ValueError(
            f"JSON mẫu vượt quá giới hạn {MAX_PAYLOAD_TEMPLATE_CHARS} ký tự."
        )

    try:
        parsed = json.loads(cleaned, parse_constant=_reject_nonstandard_json_constant)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Cú pháp JSON mẫu không hợp lệ (dòng {exc.lineno}, cột {exc.colno}): {exc.msg}."
        ) from exc

    if not isinstance(parsed, (dict, list)):
        raise ValueError(
            "JSON mẫu của đối tác phải là đối tượng JSON ({...}) hoặc mảng JSON ([...])."
        )

    counter = [0]
    tree = _ast_to_mapper_tree(parsed, [], depth=0, counter=counter)
    canonical_template = compile_mapper_tree_to_template(tree)
    return tree, canonical_template


def _n_obj(pairs: Sequence[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    return {"type": "object", "children": [{"key": k, "node": v} for k, v in pairs]}


def _n_arr(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "array", "items": list(items)}


def _n_str(val: str) -> dict[str, Any]:
    return {"type": "string", "value": val}


def _n_bool(val: bool) -> dict[str, Any]:
    return {"type": "boolean", "value": val}


def _n_null() -> dict[str, Any]:
    return {"type": "null", "value": None}


def _n_raw(var_path: str, *, has_fallback: bool = True, fallback: Any = None) -> dict[str, Any]:
    return {
        "type": "raw_expr",
        "var_path": var_path,
        "has_fallback": has_fallback,
        "fallback": fallback,
    }


@dataclass(frozen=True)
class _EventPresetSpec:
    title: str
    facts: tuple[tuple[str, str], ...]
    flat_fields: tuple[tuple[str, dict[str, Any]], ...]


def _get_event_preset_spec(event_type: str) -> _EventPresetSpec:
    ev = str(event_type or "INGEST_COMPLETED").strip().upper()

    if ev in ("OCR_DOC_APPROVED", "OCR_DOC_READY"):
        is_approved = ev == "OCR_DOC_APPROVED"
        return _EventPresetSpec(
            title=(
                "[ReconHub] Chứng từ OCR đã duyệt — {{data.doc_type_code | 'OCR'}} {{data.header.doc_no | '-'}}"
                if is_approved
                else "[ReconHub] Chứng từ OCR mới chờ duyệt — {{data.doc_type_code | 'OCR'}} ({{data.file_name | '-'}})"
            ),
            facts=(
                ("Mã chứng từ", "#{{data.doc_id | '-'}}"),
                ("Loại chứng từ", "{{data.doc_type_code | '-'}}"),
                ("Số chứng từ", "{{data.header.doc_no | '-'}}"),
                ("Tổng thanh toán", "{{data.header.total_amount | '-'}}"),
                ("Kênh nguồn", "{{data.source_channel | '-'}} ({{data.channel_code | '-'}})"),
                ("Người duyệt", "{{data.approved_by | '-'}}"),
                ("Tệp gốc", "{{data.download_url | '-'}}"),
            ),
            flat_fields=(
                ("docId", _n_raw("data.doc_id", fallback=None)),
                ("docTypeCode", _n_raw("data.doc_type_code", fallback=None)),
                ("sourceChannel", _n_raw("data.source_channel", fallback=None)),
                ("channelCode", _n_raw("data.channel_code", fallback=None)),
                ("externalRefId", _n_raw("data.external_ref_id", fallback=None)),
                ("approvedBy", _n_raw("data.approved_by", fallback=None)),
                ("downloadUrl", _n_raw("data.download_url", fallback=None)),
                ("header", _n_raw("data.header", fallback=None)),
                ("lines", _n_raw("data.lines", fallback=None)),
            ),
        )

    if ev == "REPORT_EXPORT_READY":
        return _EventPresetSpec(
            title="[ReconHub] Xuất báo cáo hoàn tất — {{data.report_code | '-'}}",
            facts=(
                ("Báo cáo", "{{data.report_code | '-'}} — {{data.report_name | '-'}}"),
                ("Mã xuất", "#{{data.export_id | '-'}}"),
                ("Định dạng", "{{data.format | '-'}}"),
                ("Số dòng", "{{data.row_count | 0}}"),
                ("Người tạo", "{{data.created_by | '-'}}"),
                ("Đường dẫn tải", "{{data.download_path | '-'}}"),
            ),
            flat_fields=(
                ("exportId", _n_raw("data.export_id", fallback=None)),
                ("reportCode", _n_raw("data.report_code", fallback=None)),
                ("reportName", _n_raw("data.report_name", fallback=None)),
                ("format", _n_raw("data.format", fallback=None)),
                ("rowCount", _n_raw("data.row_count", fallback=0)),
                ("createdBy", _n_raw("data.created_by", fallback=None)),
                ("downloadPath", _n_raw("data.download_path", fallback=None)),
            ),
        )

    if ev == "REPORT_EXPORT_FAILED":
        return _EventPresetSpec(
            title="[ReconHub] Xuất báo cáo thất bại — {{data.report_code | '-'}}",
            facts=(
                ("Báo cáo", "{{data.report_code | '-'}} — {{data.report_name | '-'}}"),
                ("Mã xuất", "#{{data.export_id | '-'}}"),
                ("Định dạng", "{{data.format | '-'}}"),
                ("Người tạo", "{{data.created_by | '-'}}"),
                ("Chi tiết lỗi", "{{data.error_message | '-'}}"),
            ),
            flat_fields=(
                ("exportId", _n_raw("data.export_id", fallback=None)),
                ("reportCode", _n_raw("data.report_code", fallback=None)),
                ("reportName", _n_raw("data.report_name", fallback=None)),
                ("format", _n_raw("data.format", fallback=None)),
                ("errorMessage", _n_raw("data.error_message", fallback=None)),
                ("createdBy", _n_raw("data.created_by", fallback=None)),
            ),
        )

    if ev == "BATCH_RUN_COMPLETED":
        return _EventPresetSpec(
            title="[ReconHub] Chạy bộ đối soát hoàn tất — {{data.name | '-'}}",
            facts=(
                ("Bộ đối soát", "{{data.name | '-'}}"),
                ("Kỳ đối soát", "{{data.period | '-'}}"),
                ("Trạng thái", "{{data.status | '-'}}"),
                ("Tổng mục", "{{data.total_items | 0}}"),
                ("Thành công", "{{data.done_items | 0}}"),
                ("Thất bại", "{{data.failed_items | 0}}"),
            ),
            flat_fields=(
                ("batchId", _n_raw("data.batch_id", fallback=None)),
                ("batchName", _n_raw("data.name", fallback=None)),
                ("period", _n_raw("data.period", fallback=None)),
                ("status", _n_raw("data.status", fallback=None)),
                ("totalItems", _n_raw("data.total_items", fallback=0)),
                ("doneItems", _n_raw("data.done_items", fallback=0)),
                ("failedItems", _n_raw("data.failed_items", fallback=0)),
                ("createdBy", _n_raw("data.created_by", fallback=None)),
            ),
        )

    if ev in ("RECON_RUN_COMPLETED", "RECON_MISMATCH_DETECTED"):
        title = (
            "[ReconHub] Phát hiện lệch đối soát — Phiên #{{data.run_id | '-'}}"
            if ev == "RECON_MISMATCH_DETECTED"
            else "[ReconHub] Đối soát hoàn tất — Phiên #{{data.run_id | '-'}}"
        )
        return _EventPresetSpec(
            title=title,
            facts=(
                ("Mẫu đối soát", "{{data.template_code | '-'}}"),
                ("Phiên đối soát", "#{{data.run_id | '-'}}"),
                ("Số dòng khớp", "{{data.cnt_matched | 0}}"),
                ("Lệch giá trị", "{{data.cnt_mismatch | 0}}"),
                ("Thiếu trong DB", "{{data.cnt_missing_in_db | 0}}"),
                ("Tổng sai lệch", "{{data.discrepancy_count | 0}}"),
            ),
            flat_fields=(
                ("runId", _n_raw("data.run_id", fallback=None)),
                ("templateCode", _n_raw("data.template_code", fallback=None)),
                ("matchedCount", _n_raw("data.cnt_matched", fallback=0)),
                ("mismatchCount", _n_raw("data.cnt_mismatch", fallback=0)),
                ("missingInDbCount", _n_raw("data.cnt_missing_in_db", fallback=0)),
                ("missingInExcelCount", _n_raw("data.cnt_missing_in_excel", fallback=0)),
                ("discrepancyCount", _n_raw("data.discrepancy_count", fallback=0)),
            ),
        )

    if ev == "INGEST_FAILED":
        return _EventPresetSpec(
            title="[ReconHub] Cảnh báo lỗi nạp dữ liệu — {{data.dataset_code | '-'}}",
            facts=(
                ("Dataset", "{{data.dataset_code | '-'}}"),
                ("Batch ID", "#{{data.batch_id | '-'}}"),
                ("Nguồn nạp", "{{data.source_type | '-'}}"),
                ("Mã lỗi", "{{data.error_code | '-'}}"),
                ("Chi tiết lỗi", "{{data.error_message | '-'}}"),
            ),
            flat_fields=(
                ("datasetCode", _n_raw("data.dataset_code", fallback=None)),
                ("batchId", _n_raw("data.batch_id", fallback=None)),
                ("sourceType", _n_raw("data.source_type", fallback=None)),
                ("errorCode", _n_raw("data.error_code", fallback=None)),
                ("errorMessage", _n_raw("data.error_message", fallback=None)),
            ),
        )

    if ev == "INGEST_COMPLETED":
        return _EventPresetSpec(
            title="[ReconHub] Nạp dữ liệu hoàn tất — {{data.dataset_code | '-'}}",
            facts=(
                ("Dataset", "{{data.dataset_code | '-'}}"),
                ("Batch ID", "#{{data.batch_id | '-'}}"),
                ("Chế độ ghi", "{{data.write_mode | '-'}}"),
                ("Tổng dòng", "{{data.total_rows | 0}}"),
                ("Thêm mới", "{{data.inserted_rows | 0}}"),
                ("Cập nhật / Xóa", "{{data.updated_rows | 0}} / {{data.deleted_rows | 0}}"),
            ),
            flat_fields=(
                ("datasetCode", _n_raw("data.dataset_code", fallback=None)),
                ("batchId", _n_raw("data.batch_id", fallback=None)),
                ("writeMode", _n_raw("data.write_mode", fallback=None)),
                ("totalRows", _n_raw("data.total_rows", fallback=0)),
                ("insertedRows", _n_raw("data.inserted_rows", fallback=0)),
                ("updatedRows", _n_raw("data.updated_rows", fallback=0)),
                ("deletedRows", _n_raw("data.deleted_rows", fallback=0)),
                ("rejectedRows", _n_raw("data.rejected_rows", fallback=0)),
            ),
        )

    if ev.startswith("AUDIT."):
        return _EventPresetSpec(
            title="[ReconHub] Sự kiện Audit — {{data.entity | '-'}}.{{data.action | '-'}}",
            facts=(
                ("Thực thể", "{{data.entity | '-'}}"),
                ("Mã đối tượng", "#{{data.entity_id | '-'}}"),
                ("Hành động", "{{data.action | '-'}}"),
                ("Người thực hiện", "{{data.actor | '-'}}"),
            ),
            flat_fields=(
                ("entity", _n_raw("data.entity", fallback=None)),
                ("entityId", _n_raw("data.entity_id", fallback=None)),
                ("action", _n_raw("data.action", fallback=None)),
                ("actor", _n_raw("data.actor", fallback=None)),
                ("oldData", _n_raw("data.old_data", fallback=None)),
                ("newData", _n_raw("data.new_data", fallback=None)),
            ),
        )

    return _EventPresetSpec(
        title="[ReconHub] Thông báo sự kiện — {{event_type}}",
        facts=(
            ("Loại sự kiện", "{{event_type}}"),
            ("Khóa sự kiện", "{{event_key | '-'}}"),
            ("Thời gian", "{{emitted_at}}"),
        ),
        flat_fields=(),
    )


def _build_preset_tree(preset_key: str, event_type: str) -> dict[str, Any]:
    key = str(preset_key or "").strip().upper()
    if key not in _PRESET_META:
        raise ValueError(
            f"Mẫu Preset '{preset_key}' không được hỗ trợ. "
            f"Chỉ hỗ trợ: {', '.join(MAPPER_PRESET_KEYS)}."
        )

    spec = _get_event_preset_spec(event_type)

    if key == "TEAMS_ADAPTIVE_CARD":
        fact_items = [
            _n_obj([("title", _n_str(label)), ("value", _n_str(value_tpl))])
            for label, value_tpl in spec.facts
        ]
        card_body = _n_arr(
            [
                _n_obj(
                    [
                        ("type", _n_str("TextBlock")),
                        ("size", _n_str("Medium")),
                        ("weight", _n_str("Bolder")),
                        ("wrap", _n_bool(True)),
                        ("text", _n_str(spec.title)),
                    ]
                ),
                _n_obj(
                    [
                        ("type", _n_str("TextBlock")),
                        ("isSubtle", _n_bool(True)),
                        ("spacing", _n_str("None")),
                        ("wrap", _n_bool(True)),
                        ("text", _n_str("Sự kiện: {{event_type}} | Thời gian: {{emitted_at}}")),
                    ]
                ),
                _n_obj(
                    [
                        ("type", _n_str("FactSet")),
                        ("facts", _n_arr(fact_items)),
                    ]
                ),
            ]
        )
        return _n_obj(
            [
                ("type", _n_str("message")),
                (
                    "attachments",
                    _n_arr(
                        [
                            _n_obj(
                                [
                                    (
                                        "contentType",
                                        _n_str("application/vnd.microsoft.card.adaptive"),
                                    ),
                                    ("contentUrl", _n_null()),
                                    (
                                        "content",
                                        _n_obj(
                                            [
                                                (
                                                    "$schema",
                                                    _n_str(
                                                        "http://adaptivecards.io/schemas/adaptive-card.json"
                                                    ),
                                                ),
                                                ("type", _n_str("AdaptiveCard")),
                                                ("version", _n_str("1.4")),
                                                ("body", card_body),
                                            ]
                                        ),
                                    ),
                                ]
                            )
                        ]
                    ),
                ),
            ]
        )

    if key == "SLACK_BLOCK_KIT":
        section_fields = [
            _n_obj(
                [
                    ("type", _n_str("mrkdwn")),
                    ("text", _n_str(f"*{label}:*\n{value_tpl}")),
                ]
            )
            for label, value_tpl in spec.facts
        ]
        return _n_obj(
            [
                ("text", _n_str(spec.title)),
                (
                    "blocks",
                    _n_arr(
                        [
                            _n_obj(
                                [
                                    ("type", _n_str("header")),
                                    (
                                        "text",
                                        _n_obj(
                                            [
                                                ("type", _n_str("plain_text")),
                                                ("text", _n_str(spec.title)),
                                                ("emoji", _n_bool(False)),
                                            ]
                                        ),
                                    ),
                                ]
                            ),
                            _n_obj(
                                [
                                    ("type", _n_str("section")),
                                    ("fields", _n_arr(section_fields)),
                                ]
                            ),
                            _n_obj(
                                [
                                    ("type", _n_str("context")),
                                    (
                                        "elements",
                                        _n_arr(
                                            [
                                                _n_obj(
                                                    [
                                                        ("type", _n_str("mrkdwn")),
                                                        (
                                                            "text",
                                                            _n_str(
                                                                "ReconHub | Sự kiện: `{{event_type}}` | "
                                                                "Khóa: `{{event_key | '-'}}` | Lúc: {{emitted_at}}"
                                                            ),
                                                        ),
                                                    ]
                                                )
                                            ]
                                        ),
                                    ),
                                ]
                            ),
                        ]
                    ),
                ),
            ]
        )

    # ERP_FLAT_JSON
    erp_pairs: list[tuple[str, dict[str, Any]]] = [
        ("source", _n_str("ReconHub")),
        ("event", _n_str("{{event_type}}")),
        ("eventKey", _n_str("{{event_key | ''}}")),
        ("timestamp", _n_str("{{emitted_at}}")),
        *spec.flat_fields,
        ("payload", _n_raw("data", has_fallback=False, fallback=None)),
    ]
    return _n_obj(erp_pairs)


def build_mapper_preset_template(
    preset_key: str,
    event_type: str = "INGEST_COMPLETED",
) -> str:
    """Sinh chuỗi mẫu ``CUSTOM_JSON`` theo Preset và ngữ cảnh sự kiện."""
    tree = _build_preset_tree(preset_key, event_type)
    return compile_mapper_tree_to_template(tree)


def get_mapper_presets(event_type: str = "INGEST_COMPLETED") -> list[dict[str, Any]]:
    """Trả danh sách 3 Preset kèm nhãn, mô tả, chuỗi mẫu và cây trực quan theo sự kiện."""
    presets: list[dict[str, Any]] = []
    for key in MAPPER_PRESET_KEYS:
        label, description = _PRESET_META[key]
        tree = _build_preset_tree(key, event_type)
        template = compile_mapper_tree_to_template(tree)
        presets.append(
            {
                "key": key,
                "label": label,
                "description": description,
                "template": template,
                "tree": tree,
            }
        )
    return presets
