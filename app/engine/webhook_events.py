"""Danh mục sự kiện động, khớp wildcard và lọc nội dung cho Universal Outbound Webhook Bus.

Thiết kế hàm thuần (app/engine — không import app/services hay app/db):
- Tách biệt 2 không gian tên sự kiện:
  1. Domain Events chuẩn (7 mã nghiệp vụ giàu ngữ cảnh).
  2. Audit Events tự động theo mẫu ``AUDIT.*``, ``AUDIT.<ENTITY>.*``, ``AUDIT.<ENTITY>.<ACTION>``.
- Hỗ trợ bí danh tiền tố ``RECON_`` (VD ``AUDIT.DATA_SOURCE.*`` khớp cả ``RECON_DATA_SOURCE``).
- Bộ lọc điều kiện nội dung ``field_equals`` theo đường dẫn dấu chấm an toàn (không eval/regex động).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

DOMAIN_EVENT_TYPES: Final[tuple[str, ...]] = (
    "RECON_RUN_COMPLETED",
    "RECON_MISMATCH_DETECTED",
    "BATCH_RUN_COMPLETED",
    "INGEST_COMPLETED",
    "INGEST_FAILED",
    "REPORT_EXPORT_READY",
    "REPORT_EXPORT_FAILED",
    "OCR_DOC_APPROVED",
    "OCR_DOC_READY",
    "INBOUND_API_APPLIED",
    "INBOUND_API_FAILED",
)

_DOMAIN_EVENT_SET: Final[frozenset[str]] = frozenset(DOMAIN_EVENT_TYPES)

DOMAIN_EVENT_CATALOG: Final[tuple[dict[str, str], ...]] = (
    {
        "value": "RECON_RUN_COMPLETED",
        "label": "RECON_RUN_COMPLETED — Phiên đối soát hoàn tất",
    },
    {
        "value": "RECON_MISMATCH_DETECTED",
        "label": "RECON_MISMATCH_DETECTED — Phát hiện sai lệch đối soát",
    },
    {
        "value": "BATCH_RUN_COMPLETED",
        "label": "BATCH_RUN_COMPLETED — Chạy bộ đối soát hoàn tất",
    },
    {
        "value": "INGEST_COMPLETED",
        "label": "INGEST_COMPLETED — Nạp dữ liệu Dataset hoàn tất",
    },
    {
        "value": "INGEST_FAILED",
        "label": "INGEST_FAILED — Nạp dữ liệu Dataset thất bại",
    },
    {
        "value": "REPORT_EXPORT_READY",
        "label": "REPORT_EXPORT_READY — Xuất file báo cáo hoàn tất",
    },
    {
        "value": "REPORT_EXPORT_FAILED",
        "label": "REPORT_EXPORT_FAILED — Xuất file báo cáo thất bại",
    },
    {
        "value": "OCR_DOC_APPROVED",
        "label": "OCR_DOC_APPROVED — Chứng từ OCR đã được duyệt thủ công",
    },
    {
        "value": "OCR_DOC_READY",
        "label": "OCR_DOC_READY — Chứng từ OCR quét xong chờ duyệt",
    },
    {
        "value": "INBOUND_API_APPLIED",
        "label": "INBOUND_API_APPLIED — Inbound Data API ghi dữ liệu thành công",
    },
    {
        "value": "INBOUND_API_FAILED",
        "label": "INBOUND_API_FAILED — Inbound Data API xử lý thất bại",
    },
)

AUDIT_DOMAIN_GROUPS: Final[tuple[dict[str, Any], ...]] = (
    {
        "group": "Toàn cục",
        "items": [
            {
                "value": "AUDIT.*",
                "label": "AUDIT.* — Tất cả sự kiện Audit toàn hệ thống",
            },
        ],
    },
    {
        "group": "Báo cáo & Xuất file",
        "items": [
            {
                "value": "AUDIT.RECON_RPT_EXPORT.*",
                "label": "AUDIT.RECON_RPT_EXPORT.* — Xuất file báo cáo",
            },
            {
                "value": "AUDIT.RECON_REPORT.*",
                "label": "AUDIT.RECON_REPORT.* — Định nghĩa báo cáo",
            },
            {
                "value": "AUDIT.RECON_REPORT_RUN.*",
                "label": "AUDIT.RECON_REPORT_RUN.* — Lượt chạy báo cáo",
            },
            {
                "value": "AUDIT.RECON_RPT_MODEL.*",
                "label": "AUDIT.RECON_RPT_MODEL.* — Mô hình dữ liệu báo cáo",
            },
            {
                "value": "AUDIT.RECON_RPT_LOV.*",
                "label": "AUDIT.RECON_RPT_LOV.* — Danh mục giá trị báo cáo (LOV)",
            },
        ],
    },
    {
        "group": "Đối soát & Mẫu",
        "items": [
            {
                "value": "AUDIT.TEMPLATE.*",
                "label": "AUDIT.TEMPLATE.* — Mẫu đối soát (Template)",
            },
            {
                "value": "AUDIT.BATCH_RUN.*",
                "label": "AUDIT.BATCH_RUN.* — Phiên chạy bộ đối soát (Batch Run)",
            },
            {
                "value": "AUDIT.ISSUE.*",
                "label": "AUDIT.ISSUE.* — Vấn đề và sai lệch đối soát",
            },
            {
                "value": "AUDIT.DATA_SOURCE.*",
                "label": "AUDIT.DATA_SOURCE.* — Nguồn dữ liệu Oracle (Data Source)",
            },
        ],
    },
    {
        "group": "Dataset & Tích hợp",
        "items": [
            {
                "value": "AUDIT.RECON_DATASET.*",
                "label": "AUDIT.RECON_DATASET.* — Tập dữ liệu (Dataset)",
            },
            {
                "value": "AUDIT.RECON_INTEGRATION_FLOW.*",
                "label": "AUDIT.RECON_INTEGRATION_FLOW.* — Luồng tích hợp dữ liệu",
            },
            {
                "value": "AUDIT.RECON_API_CONNECTOR.*",
                "label": "AUDIT.RECON_API_CONNECTOR.* — Kết nối REST API",
            },
            {
                "value": "AUDIT.RECON_OCR_DOC.*",
                "label": "AUDIT.RECON_OCR_DOC.* — Chứng từ OCR Document Studio",
            },
            {
                "value": "AUDIT.RECON_OCR_INGEST_CHANNEL.*",
                "label": "AUDIT.RECON_OCR_INGEST_CHANNEL.* — Kênh nạp chứng từ OCR tự động",
            },
            {
                "value": "AUDIT.RECON_INBOUND_API.*",
                "label": "AUDIT.RECON_INBOUND_API.* — Cấu hình Inbound Data API động",
            },
        ],
    },
    {
        "group": "Quản trị, Người dùng & Bảo mật",
        "items": [
            {
                "value": "AUDIT.USER.*",
                "label": "AUDIT.USER.* — Người dùng hệ thống",
            },
            {
                "value": "AUDIT.ROLE.*",
                "label": "AUDIT.ROLE.* — Vai trò và phân quyền",
            },
            {
                "value": "AUDIT.SSO_PROVIDER.*",
                "label": "AUDIT.SSO_PROVIDER.* — Nhà cung cấp đăng nhập SSO",
            },
            {
                "value": "AUDIT.SETTING.*",
                "label": "AUDIT.SETTING.* — Cấu hình hệ thống",
            },
            {
                "value": "AUDIT.RECON_MAIL_TEMPLATE.*",
                "label": "AUDIT.RECON_MAIL_TEMPLATE.* — Mẫu email thông báo",
            },
            {
                "value": "AUDIT.RECON_FORM_SCHEMA.*",
                "label": "AUDIT.RECON_FORM_SCHEMA.* — Trường mở rộng (Form Schema)",
            },
        ],
    },
)

EXCLUDED_WEBHOOK_AUDIT_ENTITIES: Final[frozenset[str]] = frozenset(
    {
        "RECON_WEBHOOK_OUTBOX",
        "RECON_WEBHOOK_SUBSCRIPTION",
        "RECON_WEBHOOK_ENDPOINT",
        "RECON_WEBHOOK_INBOX",
    }
)

MAX_EVENT_PATTERNS_PER_SUBSCRIPTION: Final[int] = 50
MAX_FIELD_EQUALS_PAIRS: Final[int] = 10
MAX_FIELD_EQUALS_KEY_LEN: Final[int] = 100
MAX_FIELD_EQUALS_VAL_LEN: Final[int] = 200

_AUDIT_ENTITY_WILDCARD_RE: Final[re.Pattern[str]] = re.compile(r"AUDIT\.[A-Z][A-Z0-9_]{1,63}\.\*")
_AUDIT_EXACT_RE: Final[re.Pattern[str]] = re.compile(r"AUDIT\.[A-Z][A-Z0-9_]{1,63}\.[A-Z][A-Z0-9_]{1,63}")
_FIELD_PATH_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*")
_SPLIT_FIELD_EQUALS_RE: Final[re.Pattern[str]] = re.compile(r"[,\r\n]+")

_RECON_PREFIX: Final[str] = "RECON_"


def canonicalize_audit_entity(entity: str) -> str:
    """Chuẩn hóa tên thực thể Audit (bỏ tiền tố ``RECON_`` nếu phần sau không rỗng)."""
    cleaned = str(entity or "").strip().upper()
    if cleaned.startswith(_RECON_PREFIX) and len(cleaned) > len(_RECON_PREFIX):
        return cleaned[len(_RECON_PREFIX) :]
    return cleaned


_EXCLUDED_CANON_ENTITIES: Final[frozenset[str]] = frozenset(
    canonicalize_audit_entity(e) for e in EXCLUDED_WEBHOOK_AUDIT_ENTITIES
)


def is_excluded_audit_entity(entity: str) -> bool:
    """Trả True nếu thực thể Audit thuộc nhóm bảng Webhook nội bộ (chặn vòng lặp đệ quy)."""
    cleaned = str(entity or "").strip().upper()
    if not cleaned:
        return False
    if cleaned in EXCLUDED_WEBHOOK_AUDIT_ENTITIES:
        return True
    return canonicalize_audit_entity(cleaned) in _EXCLUDED_CANON_ENTITIES


def validate_webhook_event_pattern(pattern: str) -> str:
    """Kiểm tra cú pháp mẫu sự kiện đăng ký webhook và trả về dạng viết hoa đã cắt khoảng trắng."""
    if not isinstance(pattern, str):
        raise ValueError("Mẫu sự kiện webhook phải là chuỗi ký tự hợp lệ.")
    cleaned = pattern.strip().upper()
    if not cleaned:
        raise ValueError("Mẫu sự kiện webhook không được để trống.")
    if cleaned in _DOMAIN_EVENT_SET:
        return cleaned
    if cleaned == "AUDIT.*":
        return cleaned
    if _AUDIT_ENTITY_WILDCARD_RE.fullmatch(cleaned) or _AUDIT_EXACT_RE.fullmatch(cleaned):
        return cleaned
    raise ValueError(
        f"Mẫu sự kiện webhook '{cleaned}' không hợp lệ. "
        "Chỉ chấp nhận sự kiện nghiệp vụ chuẩn hoặc mẫu AUDIT.*, AUDIT.<THUC_THE>.*, AUDIT.<THUC_THE>.<HANH_DONG>."
    )


def is_valid_emitted_event_type(event_type: str) -> bool:
    """Trả True nếu ``event_type`` là mã sự kiện cụ thể hợp lệ có thể phát ra (không chứa wildcard '*')."""
    if not isinstance(event_type, str):
        return False
    cleaned = event_type.strip().upper()
    if not cleaned:
        return False
    if cleaned in _DOMAIN_EVENT_SET:
        return True
    return bool(_AUDIT_EXACT_RE.fullmatch(cleaned))


def matches_event_pattern(subscribed_patterns: Sequence[str], emitted_event: str) -> bool:
    """Kiểm tra sự kiện phát ra có khớp danh sách mẫu đăng ký hay không.

    - Khớp chính xác (không phân biệt hoa/thường).
    - Nếu ``emitted_event`` thuộc không gian ``AUDIT.<ENTITY>.<ACTION>``:
      + Khớp ``AUDIT.*``
      + Khớp ``AUDIT.<P_E>.*`` và ``AUDIT.<P_E>.<P_A>`` kèm đồng bộ bí danh tiền tố ``RECON_``.
    - ``AUDIT.*`` không bao giờ khớp Domain Events.
    """
    emitted = str(emitted_event or "").strip().upper()
    if not emitted or not subscribed_patterns:
        return False

    is_emitted_audit = bool(_AUDIT_EXACT_RE.fullmatch(emitted))
    emitted_entity = ""
    emitted_action = ""
    emitted_canon = ""
    if is_emitted_audit:
        _, emitted_entity, emitted_action = emitted.split(".")
        emitted_canon = canonicalize_audit_entity(emitted_entity)

    for raw_pat in subscribed_patterns:
        pat = str(raw_pat or "").strip().upper()
        if not pat:
            continue
        if pat == emitted:
            return True
        if not is_emitted_audit:
            continue
        if pat == "AUDIT.*":
            return True
        parts = pat.split(".")
        if len(parts) == 3 and parts[0] == "AUDIT":
            pat_entity, pat_action = parts[1], parts[2]
            if pat_action not in ("*", emitted_action):
                continue
            if pat_entity == emitted_entity or canonicalize_audit_entity(pat_entity) == emitted_canon:
                return True
    return False


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def validate_field_equals_map(field_equals: Mapping[str, Any] | None) -> dict[str, str] | None:
    """Validate và chuẩn hóa ánh xạ điều kiện lọc ``field_equals`` về ``dict[str, str]``."""
    if field_equals is None:
        return None
    if not isinstance(field_equals, Mapping):
        raise ValueError("Điều kiện lọc dữ liệu phải là tập cặp khóa=giá trị hợp lệ.")
    if not field_equals:
        return None
    if len(field_equals) > MAX_FIELD_EQUALS_PAIRS:
        raise ValueError(f"Điều kiện lọc dữ liệu chỉ hỗ trợ tối đa {MAX_FIELD_EQUALS_PAIRS} cặp khóa=giá trị.")

    cleaned: dict[str, str] = {}
    for raw_k, raw_v in field_equals.items():
        key = str(raw_k).strip()
        if not key:
            raise ValueError("Tên trường trong điều kiện lọc không được để trống.")
        if len(key) > MAX_FIELD_EQUALS_KEY_LEN:
            raise ValueError(f"Tên trường lọc '{key}' vượt quá giới hạn {MAX_FIELD_EQUALS_KEY_LEN} ký tự.")
        if not _FIELD_PATH_RE.fullmatch(key):
            raise ValueError(
                f"Đường dẫn trường lọc '{key}' không hợp lệ "
                "(chỉ dùng chữ cái, chữ số, gạch dưới, dấu chấm và không bắt đầu bằng gạch dưới)."
            )

        if raw_v is None:
            val = "null"
        elif isinstance(raw_v, bool):
            val = "true" if raw_v else "false"
        else:
            val = str(raw_v).strip()

        if len(val) > MAX_FIELD_EQUALS_VAL_LEN:
            raise ValueError(f"Giá trị lọc cho trường '{key}' vượt quá giới hạn {MAX_FIELD_EQUALS_VAL_LEN} ký tự.")
        if _has_control_chars(val):
            raise ValueError(f"Giá trị lọc cho trường '{key}' chứa ký tự điều khiển không hợp lệ.")
        cleaned[key] = val

    return cleaned if cleaned else None


def parse_field_equals_text(raw: str | None) -> dict[str, str] | None:
    """Phân tích chuỗi ``k1=v1, k2=v2`` (ngăn cách dấu phẩy hoặc xuống dòng) thành ``dict[str, str]``."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None

    tokens = [tok.strip() for tok in _SPLIT_FIELD_EQUALS_RE.split(text) if tok.strip()]
    if not tokens:
        return None
    if len(tokens) > MAX_FIELD_EQUALS_PAIRS:
        raise ValueError(f"Điều kiện lọc dữ liệu chỉ hỗ trợ tối đa {MAX_FIELD_EQUALS_PAIRS} cặp khóa=giá trị.")

    parsed: dict[str, str] = {}
    for tok in tokens:
        if "=" not in tok:
            raise ValueError(f"Điều kiện lọc '{tok}' sai cú pháp: cần có dấu '=' theo dạng trường=giá_trị.")
        raw_k, raw_v = tok.split("=", 1)
        k = raw_k.strip()
        if not k:
            raise ValueError(f"Điều kiện lọc '{tok}' thiếu tên trường trước dấu '='.")
        parsed[k] = raw_v.strip()

    return validate_field_equals_map(parsed)


def format_field_equals_text(field_equals: Mapping[str, Any] | None) -> str:
    """Định dạng ánh xạ ``field_equals`` về chuỗi ``k1=v1, k2=v2`` cho ô nhập liệu."""
    if not field_equals:
        return ""
    return ", ".join(f"{k}={v}" for k, v in field_equals.items())


def _walk_safe_path(data: Mapping[str, Any], dot_path: str) -> tuple[bool, Any]:
    parts = dot_path.split(".")
    cur: Any = data
    for seg in parts:
        if not seg or seg.startswith("_") or not isinstance(cur, Mapping) or seg not in cur:
            return False, None
        cur = cur[seg]
    return True, cur


def matches_payload_conditions(data: Mapping[str, Any], field_equals: Mapping[str, Any] | None) -> bool:
    """Kiểm tra toàn bộ điều kiện ``field_equals`` trên payload dữ liệu theo đường dẫn dấu chấm."""
    if not field_equals:
        return True
    if not isinstance(data, Mapping):
        return False

    for raw_path, expected in field_equals.items():
        dot_path = str(raw_path).strip()
        if not dot_path:
            return False
        found, actual = _walk_safe_path(data, dot_path)
        if not found:
            return False

        if actual is None:
            if expected is None:
                continue
            if str(expected).strip().lower() in ("null", ""):
                continue
            return False

        if isinstance(actual, bool):
            actual_bool_str = "true" if actual else "false"
            if isinstance(expected, bool):
                expected_bool_str = "true" if expected else "false"
            else:
                expected_bool_str = str(expected).strip().lower()
            if actual_bool_str != expected_bool_str:
                return False
            continue

        if expected is None:
            return False
        if str(actual).strip().lower() != str(expected).strip().lower():
            return False

    return True


def build_grouped_event_catalog(
    observed_audit_pairs: Sequence[tuple[str, str]] = (),
) -> list[dict[str, Any]]:
    """Dựng danh mục sự kiện gom nhóm cho DMC ``MultiSelect`` (bảo đảm không trùng ``value``)."""
    groups: list[dict[str, Any]] = [
        {
            "group": "Sự kiện nghiệp vụ chuẩn",
            "items": [dict(item) for item in DOMAIN_EVENT_CATALOG],
        }
    ]
    seen_values: set[str] = {item["value"] for item in DOMAIN_EVENT_CATALOG}

    entity_to_group: dict[str, dict[str, Any]] = {}
    for raw_grp in AUDIT_DOMAIN_GROUPS:
        grp_items: list[dict[str, str]] = []
        for raw_item in raw_grp["items"]:
            val = str(raw_item["value"])
            if val in seen_values:
                continue
            seen_values.add(val)
            grp_items.append({"value": val, "label": str(raw_item["label"])})
        grp_copy: dict[str, Any] = {"group": str(raw_grp["group"]), "items": grp_items}
        groups.append(grp_copy)

        for item in grp_items:
            parts = item["value"].split(".")
            if len(parts) == 3 and parts[0] == "AUDIT" and parts[1] != "*":
                entity_to_group[canonicalize_audit_entity(parts[1])] = grp_copy

    other_items: list[dict[str, str]] = []
    for raw_entity, raw_action in observed_audit_pairs:
        entity = str(raw_entity or "").strip().upper()
        action = str(raw_action or "").strip().upper()
        if not entity or not action:
            continue
        if is_excluded_audit_entity(entity):
            continue
        canon_entity = canonicalize_audit_entity(entity)
        event_val = f"AUDIT.{entity}.{action}"
        if not is_valid_emitted_event_type(event_val) or event_val in seen_values:
            continue
        seen_values.add(event_val)
        item = {"value": event_val, "label": f"{event_val} — {entity}: {action}"}
        target_grp = entity_to_group.get(canon_entity)
        if target_grp is not None:
            target_grp["items"].append(item)
        else:
            other_items.append(item)

    if other_items:
        groups.append(
            {
                "group": "Sự kiện hệ thống khác (tự phát hiện từ Audit)",
                "items": other_items,
            }
        )

    return groups


def get_event_variable_hints(event_type: str) -> list[str]:
    """Trả danh sách biến ``{{...}}`` gợi ý cho trình soạn thảo ``CUSTOM_JSON`` theo từng loại sự kiện."""
    ev = str(event_type or "").strip().upper()
    base = ["{{event_type}}", "{{event_key}}", "{{emitted_at}}"]

    if ev == "REPORT_EXPORT_READY":
        return [
            *base,
            "{{data.export_id}}",
            "{{data.run_id}}",
            "{{data.report_id}}",
            "{{data.report_code}}",
            "{{data.report_name}}",
            "{{data.format}}",
            "{{data.row_count}}",
            "{{data.part_count}}",
            "{{data.file_size}}",
            "{{data.created_by}}",
            "{{data.download_path}}",
            "{{data}}",
        ]

    if ev == "REPORT_EXPORT_FAILED":
        return [
            *base,
            "{{data.export_id}}",
            "{{data.run_id}}",
            "{{data.report_id}}",
            "{{data.report_code}}",
            "{{data.report_name}}",
            "{{data.format}}",
            "{{data.error_message}}",
            "{{data.created_by}}",
            "{{data}}",
        ]

    if ev == "BATCH_RUN_COMPLETED":
        return [
            *base,
            "{{data.batch_id}}",
            "{{data.batch_def_id}}",
            "{{data.name}}",
            "{{data.period}}",
            "{{data.status}}",
            "{{data.total_items}}",
            "{{data.done_items}}",
            "{{data.failed_items}}",
            "{{data.skipped_items}}",
            "{{data.created_by}}",
            "{{data}}",
        ]

    if ev in ("RECON_RUN_COMPLETED", "RECON_MISMATCH_DETECTED"):
        return [
            *base,
            "{{data.run_id}}",
            "{{data.template_id}}",
            "{{data.template_code}}",
            "{{data.cnt_matched}}",
            "{{data.cnt_mismatch}}",
            "{{data.cnt_missing_in_db}}",
            "{{data.cnt_missing_in_excel}}",
            "{{data.discrepancy_count}}",
            "{{data}}",
        ]

    if ev == "INGEST_COMPLETED":
        return [
            *base,
            "{{data.batch_id}}",
            "{{data.dataset_id}}",
            "{{data.dataset_code}}",
            "{{data.write_mode}}",
            "{{data.total_rows}}",
            "{{data.inserted_rows}}",
            "{{data.updated_rows}}",
            "{{data.deleted_rows}}",
            "{{data.rejected_rows}}",
            "{{data}}",
        ]

    if ev == "INGEST_FAILED":
        return [
            *base,
            "{{data.batch_id}}",
            "{{data.dataset_id}}",
            "{{data.dataset_code}}",
            "{{data.error_code}}",
            "{{data.error_message}}",
            "{{data}}",
        ]

    if ev in ("OCR_DOC_APPROVED", "OCR_DOC_READY"):
        return [
            *base,
            "{{data.doc_id}}",
            "{{data.batch_id}}",
            "{{data.doc_type_code}}",
            "{{data.source_channel}}",
            "{{data.channel_code}}",
            "{{data.external_ref_id}}",
            "{{data.file_name}}",
            "{{data.download_url}}",
            "{{data.review_status}}",
            "{{data.approved_by}}",
            "{{data.approved_at}}",
            "{{data.confidence_score}}",
            "{{data.review_note}}",
            "{{data.header}}",
            "{{data.lines}}",
            "{{data}}",
        ]

    if ev.startswith("AUDIT."):
        return [
            *base,
            "{{data.entity}}",
            "{{data.entity_id}}",
            "{{data.action}}",
            "{{data.actor}}",
            "{{data.old_data}}",
            "{{data.new_data}}",
            "{{data}}",
        ]

    return [*base, "{{data}}"]


_AUDIT_SAMPLE_SPECS: Final[dict[str, tuple[str, str, dict[str, Any], dict[str, Any]]]] = {
    "USER": (
        "CREATE_USER",
        "42",
        {"is_active": "Y", "role": "OPERATOR"},
        {
            "username": "nguyenvana",
            "full_name": "Nguyễn Văn A",
            "role": "ADMIN",
            "is_active": "Y",
        },
    ),
    "ISSUE": (
        "UPDATE_ISSUE",
        "308",
        {"status": "OPEN", "assignee": "operator01"},
        {
            "status": "RESOLVED",
            "assignee": "operator01",
            "resolution_note": "Đã xác nhận điều chỉnh chứng từ đối soát",
        },
    ),
    "RPT_EXPORT": (
        "EXECUTE_EXPORT",
        "88",
        {"status": "RUNNING"},
        {
            "status": "DONE",
            "report_id": 12,
            "report_code": "RPT_DOANH_THU_THANG",
            "format": "XLSX",
            "row_count": 4820,
        },
    ),
    "TEMPLATE": (
        "PUBLISH_VERSION",
        "15",
        {"status": "DRAFT", "version": 2},
        {"code": "DTP_HOA_DON_TAC_NGHIEP", "status": "ACTIVE", "version": 3},
    ),
    "DATA_SOURCE": (
        "UPDATE_DATA_SOURCE",
        "4",
        {"is_active": "Y"},
        {"code": "ORA_ERP_UAT", "host": "erp-db.internal", "is_active": "Y"},
    ),
    "BATCH_RUN": (
        "COMPLETE_BATCH",
        "21",
        {"status": "RUNNING"},
        {"period": "2026-12", "status": "DONE", "cnt_done": 12, "cnt_failed": 0},
    ),
    "DATASET": (
        "UPDATE_DATASET",
        "7",
        {"status": "DRAFT"},
        {"code": "DS_ACT_ASSET_DEPR", "status": "ACTIVE"},
    ),
}


def build_audit_sample_envelope(event_pattern: str) -> dict[str, Any]:
    """Sinh gói sự kiện mẫu không chứa bí mật cho bất kỳ mẫu ``AUDIT.*`` / ``AUDIT.<ENTITY>.*`` / ``AUDIT.<ENTITY>.<ACTION>``."""
    pat = str(event_pattern or "AUDIT.*").strip().upper()
    entity = "USER"
    explicit_action: str | None = None

    if pat.startswith("AUDIT.") and pat != "AUDIT.*":
        parts = pat.split(".")
        if len(parts) >= 2 and parts[1] and parts[1] != "*":
            entity = parts[1]
        if len(parts) >= 3 and parts[2] and parts[2] != "*":
            explicit_action = parts[2]

    canon = canonicalize_audit_entity(entity)
    default_action, entity_id, old_data, new_data = _AUDIT_SAMPLE_SPECS.get(
        canon,
        (
            "UPDATE",
            "101",
            {"status": "DRAFT"},
            {"entity": entity, "status": "ACTIVE", "note": "Cập nhật mẫu"},
        ),
    )
    action = explicit_action or default_action
    concrete_event = f"AUDIT.{entity}.{action}"

    return {
        "event_type": concrete_event,
        "event_key": f"audit:{entity.lower()}:{entity_id}:{action.lower()}",
        "emitted_at": "2026-12-08T10:30:00",
        "data": {
            "entity": entity,
            "entity_id": entity_id,
            "action": action,
            "actor": "admin",
            "old_data": dict(old_data),
            "new_data": dict(new_data),
        },
    }
