"""AI Analyst Planner (Task 1003 & Task 1012).

Chuyển câu hỏi tiếng Việt tự nhiên thành ``SemanticQueryIntent`` +
``AiAnalystChartSpecDTO`` thông qua LLM (Local-First Ollama hoặc Multi-LLM),
tuyệt đối không sinh hoặc chạy Raw SQL từ LLM. Mọi kế hoạch đều đi qua
``resolve_semantic_plan`` kèm self-correction và ghi nhận minh bạch các
điều chỉnh vào ``warnings[]`` (không âm thầm đổi nghĩa truy vấn).
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import ValidationError

from app.engine.ocr_llm import BaseLLMProvider, OcrLlmError
from app.engine.ollama_client import OllamaClientError, OllamaRuntimeClient
from app.engine.semantic_planner import ResolvedSemanticPlan, resolve_semantic_plan
from app.schemas.ai_analyst import (
    VALID_ANALYST_CHART_TYPES,
    VALID_ANALYST_INTENT_STATUSES,
    AiAnalystChartSpecDTO,
    AiAnalystQueryPlanDTO,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.ocr import ThinkingLevel
from app.schemas.semantic_query import (
    AGGREGATIONS,
    DATE_PARTS,
    FILTER_OPERATORS,
    RELATIVE_DATE_VALUES,
    SemanticQueryIntent,
)

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_MAX_HISTORY_TURNS = 4
_REASONING_MODEL_HINTS = ("qwen3", "deepseek", "qwq", "r1", "gpt-oss")
_MAX_PROMPT_FIELDS = 30
_VN_TZ = timezone(timedelta(hours=7))

_BILINGUAL_SYNONYMS: dict[str, tuple[str, ...]] = {
    "doanh": ("amount", "revenue", "amt", "total", "bill", "price", "money", "tien"),
    "thu": ("amount", "revenue", "amt", "total", "bill"),
    "tien": ("amount", "amt", "total", "price", "vat", "fee"),
    "hoa": ("invoice", "inv", "bill", "so"),
    "don": ("invoice", "inv", "bill", "order", "unit"),
    "ngay": ("date", "day", "time", "dt"),
    "thang": ("date", "month", "dt", "invoice_date", "transaction_date"),
    "nam": ("date", "year", "dt", "invoice_date", "transaction_date"),
    "khach": ("cust", "customer", "client", "payer"),
    "hang": ("cust", "customer", "item", "cargo", "line"),
    "chi": ("branch", "unit", "dept", "org", "site", "terminal"),
    "nhanh": ("branch", "site", "terminal", "org"),
    "vi": ("unit", "org", "dept", "branch"),
    "trang": ("status", "state"),
    "thai": ("status", "state"),
    "loai": ("type", "kind", "cat"),
    "so": ("no", "num", "code", "count", "qty", "quantity"),
    "luong": ("qty", "quantity", "count", "cnt"),
}


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    s = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return s.replace("đ", "d").replace("Đ", "D").lower()


_ALIAS_VALID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,127}$")


def _normalize_alias(raw: str, fallback: str) -> str:
    """Chuẩn hóa alias LLM đặt về ASCII snake_case hợp lệ FIELD_CODE_RE; alias đã hợp lệ giữ nguyên."""
    text = str(raw or "").strip()
    if _ALIAS_VALID_RE.match(text):
        return text
    slug = re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]+", "_", _strip_accents(text))).strip("_")
    if not slug:
        slug = re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]+", "_", _strip_accents(str(fallback or "")))).strip("_")
    if not slug:
        slug = "alias"
    if slug[0].isdigit():
        slug = f"a_{slug}"
    return slug[:128].rstrip("_") or "alias"


def _question_tokens(question: str) -> set[str]:
    norm = _strip_accents(question)
    raw_tokens = {t for t in re.split(r"[^a-z0-9]+", norm) if len(t) >= 2}
    expanded = set(raw_tokens)
    for tok in raw_tokens:
        for syn in _BILINGUAL_SYNONYMS.get(tok, ()):
            expanded.add(syn)
    return expanded


def select_relevant_fields_for_question(
    fields: list[dict[str, Any]],
    question: str,
    *,
    max_fields: int = _MAX_PROMPT_FIELDS,
) -> list[dict[str, Any]]:
    """Chọn tập trường liên quan nhất với câu hỏi khi Semantic Model có quá nhiều cột (>30)."""
    if len(fields) <= max_fields:
        return fields
    q_tokens = _question_tokens(question)

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, f in enumerate(fields):
        score = 0
        haystack = _strip_accents(
            f"{f.get('code', '')} {f.get('label', '')} {f.get('table', '')} {f.get('synonyms', '')}"
        )
        h_tokens = {t for t in re.split(r"[^a-z0-9]+", haystack) if len(t) >= 2}
        for qt in q_tokens:
            if qt in h_tokens:
                score += 12
            elif qt in haystack:
                score += 6
        role = str(f.get("role") or "").upper()
        dtype = str(f.get("type") or "").upper()
        if role == "MEASURE_CANDIDATE" or str(f.get("agg") or "").upper() not in ("", "NONE"):
            score += 4
        if dtype in ("DATE", "DATETIME"):
            score += 3
        if "FACT" in str(f.get("table") or "").upper():
            score += 2
        if f.get("ai_preferred"):
            score += 5
        scored.append((score, -idx, f))

    scored.sort(reverse=True)
    return [item[2] for item in scored[:max_fields]]


def _compact_field_entry(
    f: dict[str, Any],
    table_label: str,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "field_id": int(f["id"]),
        "code": str(f.get("field_code") or ""),
        "label": str(f.get("display_name") or f.get("field_code") or ""),
        "type": str(f.get("data_type") or "STRING").upper(),
        "role": str(f.get("field_role") or "").upper(),
    }
    if table_label:
        out["table"] = table_label
    agg = str(f.get("default_agg") or "").upper()
    if agg and agg != "NONE":
        out["agg"] = agg
    syn = str(f.get("ai_synonyms") or "").strip()
    if syn:
        out["synonyms"] = syn
        out["ai_preferred"] = True
    return out


def summarize_semantic_model_for_ai(
    bundle: dict[str, Any],
    *,
    question: str | None = None,
    max_fields: int = _MAX_PROMPT_FIELDS,
    allowed_field_codes: list[str] | set[str] | None = None,
    sample_values_map: dict[int, list[str]] | None = None,
) -> dict[str, Any]:
    """Rút gọn metadata Semantic Model ACTIVE cho prompt LLM, loại bỏ hoàn toàn trường HIDDEN."""
    model = bundle.get("model") or {}
    version = bundle.get("version") or {}
    _ = sample_values_map
    fields_out: list[dict[str, Any]] = []
    for table in bundle.get("tables") or []:
        if table.get("is_visible") is False or table.get("is_hidden"):
            continue
        table_label = str(table.get("display_name") or table.get("alias") or table.get("source_object") or "")
        for f in table.get("fields") or []:
            role = str(f.get("field_role") or "").upper()
            if role == "HIDDEN" or f.get("is_visible") is False:
                continue
            fields_out.append(_compact_field_entry(f, table_label))

    total_visible_fields = len(fields_out)
    selection_mode = "auto_all"
    allowed_set = {str(c).strip() for c in (allowed_field_codes or []) if str(c).strip()}
    if allowed_set:
        pinned = [f for f in fields_out if f["code"] in allowed_set]
        if pinned:
            fields_out = pinned
            selection_mode = "pinned"
    if selection_mode != "pinned" and question and len(fields_out) > max_fields:
        fields_out = select_relevant_fields_for_question(fields_out, question, max_fields=max_fields)
        selection_mode = "auto_top"

    measures_out: list[dict[str, Any]] = []
    for m in bundle.get("measures") or []:
        if m.get("is_visible") is False:
            continue
        entry: dict[str, Any] = {
            "measure_id": int(m["id"]),
            "code": str(m.get("code") or ""),
            "label": str(m.get("name") or m.get("code") or ""),
        }
        if m.get("aggregation"):
            entry["agg"] = m["aggregation"]
        syn = str(m.get("ai_synonyms") or "").strip()
        if syn:
            entry["synonyms"] = syn
        measures_out.append(entry)

    return {
        "model_name": str(model.get("name") or model.get("code") or ""),
        "model_version_id": int(version.get("id") or 0),
        "total_visible_fields": total_visible_fields,
        "selection_mode": selection_mode,
        "fields": fields_out,
        "measures": measures_out,
        "allowed_operators": list(FILTER_OPERATORS),
        "allowed_date_parts": list(DATE_PARTS),
        "allowed_aggregations": list(AGGREGATIONS),
        "allowed_relative_dates": list(RELATIVE_DATE_VALUES),
        "allowed_chart_types": list(VALID_ANALYST_CHART_TYPES),
    }


def _extract_json_dict(raw_text: str, *, err_hint: str) -> dict[str, Any]:
    """Trích xuất JSON object từ phản hồi LLM (bỏ code fence nếu có)."""
    text = (raw_text or "").strip()
    if not text:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "LLM trả về nội dung rỗng.")

    fence_match = _CODE_FENCE_RE.search(text)
    if fence_match:
        text = fence_match.group(1).strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, err_hint) from None
        try:
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Không thể phân tích JSON từ AI: {exc}",
            ) from exc

    if not isinstance(parsed, dict):
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "JSON trả về không phải đối tượng (object) hợp lệ.",
        )
    return parsed


def _parse_ollama_json(raw_text: str) -> dict[str, Any]:
    """Trích xuất JSON object từ phản hồi của LLM (hỗ trợ bỏ code fence)."""
    parsed = _extract_json_dict(
        raw_text,
        err_hint="Phản hồi của AI không đúng định dạng JSON SemanticQueryIntent.",
    )
    status = str(parsed.get("intent_status") or "READY").strip().upper()
    if status in ("CLARIFY", "UNSUPPORTED"):
        return parsed
    if not isinstance(parsed.get("intent"), dict):
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "JSON trả về thiếu khối 'intent' hợp lệ.",
        )
    return parsed


_MAX_VERIFIED_QUERIES_IN_PROMPT = 3
_MAX_VERIFIED_CHARS_TOTAL = 1500
_MAX_HISTORY_CHARS_TOTAL = 1800


def _compact_intent_for_prompt(value: Any) -> Any:
    """Bỏ khóa rỗng/null/metadata nội bộ và minify intent đưa vào prompt."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key == "model_version_id":
                continue
            compact = _compact_intent_for_prompt(item)
            if compact is None or compact == [] or compact == {}:
                continue
            out[str(key)] = compact
        return out
    if isinstance(value, list):
        return [_compact_intent_for_prompt(item) for item in value]
    return value


def _compact_intent_json(value: Any, *, max_chars: int = 600) -> str:
    parsed = value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return value.strip()[:max_chars]
    compact = _compact_intent_for_prompt(parsed)
    text = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    if len(text) <= max_chars or not isinstance(compact, dict):
        return text[:max_chars]
    # Giữ lõi ánh xạ của few-shot thay vì cắt giữa JSON làm ví dụ sai cú pháp.
    core = {
        key: compact[key]
        for key in ("dimensions", "measures", "filters", "filter_group", "having", "calculations", "rank_spec")
        if key in compact
    }
    return json.dumps(core, ensure_ascii=False, separators=(",", ":"))[:max_chars]


def _verified_queries_block(
    verified_queries: list[dict[str, Any]] | None,
    question: str | None,
) -> str:
    if not verified_queries:
        return ""
    ranked = list(verified_queries)
    if question:
        q_tokens = _question_tokens(question)
        ranked.sort(
            key=lambda vq: len(q_tokens & _question_tokens(str(vq.get("question_pattern") or ""))),
            reverse=True,
        )
    lines: list[str] = []
    used = 0
    for vq in ranked[:_MAX_VERIFIED_QUERIES_IN_PROMPT]:
        question_pattern = str(vq.get("question_pattern") or "").strip()[:120]
        intent_json = _compact_intent_json(vq.get("intent_json") or "{}", max_chars=420)
        line = f'- "{question_pattern}" -> {intent_json}'
        if used + len(line) > _MAX_VERIFIED_CHARS_TOTAL:
            break
        lines.append(line)
        used += len(line) + 1
    if not lines:
        return ""
    return "\nVÍ DỤ MẪU ĐÃ KIỂM CHỨNG (tham khảo ánh xạ):\n" + "\n".join(lines) + "\n"


def _fields_block(fields: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    current_table: str | None = None
    for f in fields:
        table = str(f.get("table") or "")
        if table != current_table:
            if table:
                lines.append(f"[{table}]")
            current_table = table
        line = f"{f['field_id']}|{f['code']}|{f['label']}|{f['type']}"
        if f.get("synonyms"):
            line += f"|syn:{f['synonyms']}"
        if f.get("ai_preferred"):
            line += "|ai_preferred"
        lines.append(line)
    return "\n".join(lines)


_ADV_CAPABILITY_HINTS: dict[str, tuple[str, ...]] = {
    "filter_group": ("hoac", " or ", "mot trong", "khong thuoc", "ngoai tru"),
    "having": (
        ">",
        "<",
        ">=",
        "<=",
        "lon hon",
        "nho hon",
        "tren ",
        "duoi ",
        "it nhat",
        "toi thieu",
        "toi da",
        "vuot ",
        "nhieu hon",
        "cao hon",
        "thap hon",
        "khong vuot",
    ),
    "calculations": (
        "ti trong",
        "ty trong",
        "phan tram",
        "%",
        "so sanh",
        "so voi",
        "tang truong",
        "ky truoc",
        "thang truoc",
        "quy truoc",
        "nam truoc",
        "cung ky",
        "bien dong",
        "chenh lech",
    ),
    "rank_spec": ("top ", "cao nhat", "thap nhat", "lon nhat", "nho nhat", "hang dau", "dau tien"),
    "filtered_measure": (
        "da ",
        "chua ",
        "huy",
        "thanh cong",
        "that bai",
        "qua han",
        "hop le",
        "khong hop le",
        "so sanh",
        "va tong",
        "trong do",
        "rieng ",
        "co dieu kien",
        "theo trang thai",
    ),
}
_RANK_GROUP_CUES: tuple[str, ...] = ("moi ", "tung ", "theo tung", "theo moi")


def _detect_needed_capabilities(question: str | None, previous_intent: dict[str, Any] | None) -> set[str]:
    if question is None:
        return set(_ADV_CAPABILITY_HINTS.keys())
    q_norm = f" {_strip_accents(question)} "
    needed: set[str] = set()
    for cap, cues in _ADV_CAPABILITY_HINTS.items():
        if cap == "rank_spec":
            if any(c in q_norm for c in cues) and any(g in q_norm for g in _RANK_GROUP_CUES):
                needed.add("rank_spec")
        elif any(c in q_norm for c in cues):
            needed.add(cap)
    if previous_intent:
        for cap in ("filter_group", "having", "calculations", "rank_spec"):
            if previous_intent.get(cap):
                needed.add(cap)
        if any(isinstance(m, dict) and m.get("filter") for m in (previous_intent.get("measures") or [])):
            needed.add("filtered_measure")
    return needed
def _build_system_prompt(
    model_summary: dict[str, Any],
    *,
    now: datetime | None = None,
    previous_intent: dict[str, Any] | None = None,
    verified_queries: list[dict[str, Any]] | None = None,
    question: str | None = None,
) -> str:
    """Dựng system prompt compact với Conditional Capability Injection để giảm token và tăng tỷ lệ trúng lần 1."""
    ref_now = now if now is not None else datetime.now(_VN_TZ)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=_VN_TZ)
    else:
        ref_now = ref_now.astimezone(_VN_TZ)
    today_str = ref_now.strftime("%Y-%m-%d")
    cur_month = ref_now.strftime("%Y-%m")
    cur_quarter = (ref_now.month - 1) // 3 + 1

    measures = list(model_summary.get("measures") or [])
    if measures:
        measures_lines = "\n".join(
            "|".join(
                p
                for p in (
                    str(m["measure_id"]),
                    m["code"],
                    m["label"],
                    str(m.get("agg") or ""),
                    f"syn:{m['synonyms']}" if m.get("synonyms") else "",
                )
                if p
            )
            for m in measures
        )
        measure_hint = '{"measure_id":1}'
        measure_rule = (
            'Ưu tiên {"measure_id":id}; chưa có dùng '
            '{"field_id":id,"aggregation":"SUM|AVG|MIN|MAX|COUNT|COUNT_DISTINCT"} (duy nhất=COUNT_DISTINCT).'
        )
        measures_block = f"MEASURES id|code|label|agg:\n{measures_lines}\n"
    else:
        measure_hint = '{"field_id":1,"aggregation":"SUM"}'
        measure_rule = (
            'measures dùng {"field_id":id,"aggregation":"SUM|AVG|MIN|MAX|COUNT|COUNT_DISTINCT"} (duy nhất=COUNT_DISTINCT).'
        )
        measures_block = "MEASURES: trống (dùng field_id+aggregation).\n"

    prev_block = ""
    if previous_intent:
        prev_json = _compact_intent_json(previous_intent, max_chars=900)
        prev_block = (
            f"\nprevious_intent={prev_json}\n"
            "Nếu câu hỏi nối tiếp, KẾ THỪA previous_intent và chỉ sửa phần được yêu cầu; "
            "đổi đối tượng lọc thì thay filter cùng field_id. Câu hỏi mới thì tạo intent mới.\n"
        )

    caps = _detect_needed_capabilities(question, previous_intent)
    adv_parts: list[str] = []
    if "filter_group" in caps:
        adv_parts.append('filter_group={"logic":"AND|OR","conditions":[filter|filter_group]}')
    if "having" in caps:
        if measures:
            adv_parts.append(
                'having=[{"measure_id":1,"operator":">","value":1}]|{"field_id":1,"aggregation":"SUM",...}'
            )
        else:
            adv_parts.append('having=[{"field_id":1,"aggregation":"SUM","operator":">","value":1}]')
    if "calculations" in caps:
        adv_parts.append(
            'calculations=[{"calc_type":"PCT_OF_TOTAL|PERIOD_OVER_PERIOD","measure_alias":"a","alias":"b",'
            '"partition_by":[],"compare_mode":"PREVIOUS_PERIOD|SAME_PERIOD_LAST_YEAR","output_metric":"PCT_CHANGE|DIFF|PREVIOUS_VALUE"}] '
            "(so sánh các kỳ: dimensions có date_part, sorts ASC thời gian, thêm PERIOD_OVER_PERIOD cho DIFF và PCT_CHANGE)"
        )
    if "rank_spec" in caps:
        adv_parts.append(
            'rank_spec={"partition_by":["dim_alias"],"order_by_alias":"a","direction":"DESC|ASC","top_n":3} Top N/nhóm'
        )
    if "filtered_measure" in caps or "filter_group" in caps or "calculations" in caps:
        adv_parts.append('measure.filter={"field_id":1,"operator":"=","value":"..."} lọc cục bộ')
    adv_block = f"Nâng cao:{'; '.join(adv_parts)}.\n" if adv_parts else ""

    operators = "|".join(FILTER_OPERATORS)
    relative_dates = "|".join(RELATIVE_DATE_VALUES)
    return (
        f"Trợ lý AI Phân tích Dữ liệu cho '{model_summary['model_name']}'. "
        f"Hôm nay là {today_str} (Tháng {cur_month}, Quý {ref_now.year}-Q{cur_quarter}, giờ Việt Nam). "
        "Trả 1 JSON hợp lệ, không viết raw SQL/markdown.\n"
        '{"intent_status":"READY","clarify_message":null,'
        '"intent":{"dimensions":[{"field_id":1}],'
        f'"measures":[{measure_hint}],'
        '"filters":[{"field_id":1,"operator":"=","value":"..."}],'
        '"sorts":[{"target_type":"MEASURE","id":1,"direction":"DESC"}],'
        '"visual_type":"TABLE","limit":10000},'
        '"chart_spec":{"chart_type":"table","title":"...","x_field":"CODE","y_fields":["CODE"]},'
        '"summary":"<=1 câu"}\n'
        "SQL: dimensions=GROUP BY (không đưa measure; hỏi đủ thông tin chọn đủ cột cùng cấp); "
        "filters/filter_group=WHERE, having=HAVING (lọc tổng sau GROUP BY, vd hóa đơn > X dùng having). "
        f"{measure_rule} "
        "limit mặc định 10000; chỉ đặt nhỏ hơn khi user hỏi rõ Top N hoặc giới hạn số dòng. "
        "alias ASCII không dấu. "
        "visual_type:TABLE|MATRIX|BAR|LINE|PIE|KPI; chart_type:table|matrix|bar|line|pie|kpi (MATRIX/matrix khi hỏi ma trận/bảng chéo). "
        "x_field/y_fields:code/alias. Bỏ rỗng.\n"
        f"{adv_block}"
        f"Ops:{operators}. RELATIVE_DATE:{relative_dates}. BETWEEN:[from,to]. "
        "date_part(DAY|MONTH|QUARTER|YEAR) cho DATE/DATETIME. "
        "Ưu tiên ai_preferred/synonyms. "
        "Mơ hồ/ngoài mô hình:CLARIFY|UNSUPPORTED+clarify_message.\n"
        f"FIELDS id|code|label|type:\n{_fields_block(list(model_summary.get('fields') or []))}\n"
        f"{measures_block}"
        f"{_verified_queries_block(verified_queries, question)}"
        f"{prev_block}"
    )
def _normalize_single_filter_dict(
    f: dict[str, Any],
    field_types: dict[int, str],
    field_labels: dict[int, str],
    warnings: list[str],
) -> dict[str, Any] | None:
    if not isinstance(f, dict) or not f.get("field_id") or not f.get("operator"):
        return None
    fid = int(f["field_id"])
    op = str(f["operator"]).strip().upper()
    orig_op = op
    warnings_before = len(warnings)
    val = f.get("value")
    if val is None and "values" in f and f.get("values") is not None:
        val = f.get("values")
    elif val is None and "from" in f and "to" in f:
        val = [f.get("from"), f.get("to")]

    if field_types.get(fid) == "STRING":
        vals_to_chk = val if isinstance(val, list) else [val]
        if vals_to_chk and all(
            isinstance(v, int) and not isinstance(v, bool) and int(v) in field_types for v in vals_to_chk
        ):
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Giá trị lọc trên trường '{field_labels.get(fid, fid)}' đang truyền nhầm ID trường ({val}) thay vì giá trị văn bản thực tế.",
            )

    if op in ("=DATE", "DATE=", "DATE_EQ", "ON_DATE", "EQUALS", "EQ"):
        op = "BETWEEN" if isinstance(val, list) and len(val) == 2 else "="
    elif op in ("NEQ", "NOT_EQUALS", "<>"):
        op = "!="
    elif op in ("GT",):
        op = ">"
    elif op in ("LT",):
        op = "<"
    elif op in ("GTE",):
        op = ">="
    elif op in ("LTE",):
        op = "<="
    elif op in ("DATE_BETWEEN", "RANGE"):
        op = "BETWEEN"
    elif op in ("STARTS_WITH",):
        op = "LIKE_PREFIX"
    elif op in ("ENDS_WITH",):
        op = "LIKE_SUFFIX"
    elif op in ("LIKE", "ILIKE"):
        op = "CONTAINS"
    elif op in ("NOT_LIKE", "NOT_ILIKE"):
        op = "NOT_CONTAINS"
    elif op in ("IS_NOT_NULL",):
        op = "NOT_NULL"
    elif op == "=" and isinstance(val, list) and len(val) == 2:
        op = "BETWEEN"
    elif op == "BETWEEN" and isinstance(val, str):
        val = [val, val]
        warnings.append(
            f"Đã mở rộng điều kiện BETWEEN trên '{field_labels.get(fid, fid)}' thành khoảng [{val[0]}, {val[1]}]."
        )
    elif op in ("IN", "NOT_IN") and val is not None and not isinstance(val, list):
        val = [val]
    if op in ("=", "!=", ">", "<", ">=", "<=") and isinstance(val, list):
        if len(val) == 1:
            val = val[0]
        elif len(val) == 2 and op == "=":
            op = "BETWEEN"
            warnings.append(f"Đã chuyển bộ lọc danh sách 2 mốc trên '{field_labels.get(fid, fid)}' sang BETWEEN.")
        elif len(val) > 2 and op == "=":
            op = "IN"
            warnings.append(f"Đã chuyển bộ lọc '=' với {len(val)} giá trị trên '{field_labels.get(fid, fid)}' sang IN.")
    if op != orig_op and len(warnings) == warnings_before:
        # Không âm thầm đổi nghĩa: mọi chuẩn hóa toán tử đều minh bạch qua warnings[] (TC-FN-03).
        warnings.append(f"Đã chuyển toán tử lọc '{orig_op}' trên trường '{field_labels.get(fid, fid)}' sang '{op}'.")
    return {"field_id": fid, "operator": op, "value": val}


def _normalize_filter_group_dict(
    node: Any,
    field_types: dict[int, str],
    field_labels: dict[int, str],
    warnings: list[str],
) -> dict[str, Any] | None:
    if not isinstance(node, dict):
        return None
    if "field_id" in node and "operator" in node:
        return _normalize_single_filter_dict(node, field_types, field_labels, warnings)
    logic = str(node.get("logic") or "AND").strip().upper()
    if logic not in ("AND", "OR"):
        logic = "AND"
    raw_conds = node.get("conditions")
    if not isinstance(raw_conds, list):
        return None
    clean_conds: list[dict[str, Any]] = []
    for c in raw_conds:
        norm = _normalize_filter_group_dict(c, field_types, field_labels, warnings)
        if norm is not None:
            clean_conds.append(norm)
    if not clean_conds:
        return None
    return {"logic": logic, "conditions": clean_conds}


def _sanitize_intent_dict(
    intent_raw: dict[str, Any],
    bundle: dict[str, Any],
    version_id: int,
) -> tuple[dict[str, Any], list[str]]:
    """Chuẩn hóa nhẹ lỗi cấu trúc JSON của LLM nhỏ và ghi nhận minh bạch mọi điều chỉnh vào warnings[]."""
    out = dict(intent_raw)
    warnings: list[str] = []
    out["model_version_id"] = version_id
    valid_measure_ids = {int(m["id"]) for m in (bundle.get("measures") or [])}
    measure_codes: dict[int, str] = {int(m["id"]): str(m.get("code") or "") for m in (bundle.get("measures") or [])}
    field_types: dict[int, str] = {}
    field_codes: dict[int, str] = {}
    field_labels: dict[int, str] = {}
    for tbl in bundle.get("tables") or []:
        for fld in tbl.get("fields") or []:
            fid_k = int(fld["id"])
            field_types[fid_k] = str(fld.get("data_type") or "STRING").upper()
            field_codes[fid_k] = str(fld.get("field_code") or fld.get("source_column") or f"F_{fid_k}")
            field_labels[fid_k] = str(fld.get("display_name") or field_codes[fid_k])

    alias_map: dict[str, str] = {}

    def _warn_alias_changed(old: str, new: str) -> None:
        if old.strip() != new:
            warnings.append(
                f"Đã chuẩn hóa bí danh '{old.strip()}' thành '{new}' (chỉ chữ không dấu, số và dấu gạch dưới)."
            )

    clean_dims: list[dict[str, Any]] = []
    seen_dims: set[tuple[int, str | None]] = set()
    for d in out.get("dimensions") or []:
        if not isinstance(d, dict) or not d.get("field_id"):
            continue
        fid = int(d["field_id"])
        raw_dp = str(d.get("date_part") or "").strip().upper()
        is_date_col = field_types.get(fid, "") in ("DATE", "DATETIME")
        dp_val = raw_dp if (raw_dp in DATE_PARTS and is_date_col) else None
        if raw_dp and dp_val is None:
            warnings.append(
                f"Đã bỏ date_part='{raw_dp}' trên trường '{field_labels.get(fid, fid)}' vì không phải kiểu DATE/DATETIME."
            )
        if (fid, dp_val) in seen_dims:
            continue
        seen_dims.add((fid, dp_val))
        item: dict[str, Any] = {"field_id": fid}
        if dp_val:
            item["date_part"] = dp_val
        if d.get("alias"):
            raw_alias = str(d["alias"])
            fallback = field_codes.get(fid, f"F_{fid}")
            if dp_val:
                fallback = f"{fallback}_{dp_val}"
            item["alias"] = _normalize_alias(raw_alias, fallback)
            item["_raw_alias"] = raw_alias
            _warn_alias_changed(raw_alias, item["alias"])
        clean_dims.append(item)

    clean_measures: list[dict[str, Any]] = []
    seen_measures: set[tuple[int | None, int | None, str | None, str | None]] = set()
    for m in out.get("measures") or []:
        if not isinstance(m, dict):
            continue
        m_mid = m.get("measure_id")
        m_fid = m.get("field_id")
        agg = str(m.get("aggregation") or "").strip().upper()
        m_alias_orig = str(m["alias"]).strip() if m.get("alias") else None
        m_fallback = (
            measure_codes.get(int(m_mid), "")
            if m_mid is not None
            else (field_codes.get(int(m_fid), "") if m_fid is not None else "")
        ) or "measure"
        m_alias_raw = _normalize_alias(m_alias_orig, m_fallback) if m_alias_orig else None
        if m_alias_orig and m_alias_raw:
            _warn_alias_changed(m_alias_orig, m_alias_raw)
        norm_m_flt = (
            _normalize_filter_group_dict(m.get("filter"), field_types, field_labels, warnings)
            if m.get("filter")
            else None
        )

        if m_mid is not None and int(m_mid) in valid_measure_ids:
            if m_fid is not None:
                warnings.append(f"Đã giữ measure #{int(m_mid)} và bỏ field_id thừa trong khai báo chỉ số.")
            mkey: tuple[int | None, int | None, str | None, str | None] = (int(m_mid), None, None, m_alias_raw)
            clean_m: dict[str, Any] = {"measure_id": int(m_mid)}
        elif m_fid is not None:
            eff_agg = agg if agg in AGGREGATIONS else "SUM"
            if agg not in AGGREGATIONS:
                warnings.append(f"Đã mặc định hàm tổng hợp SUM cho trường '{field_labels.get(int(m_fid), m_fid)}'.")
            mkey = (None, int(m_fid), eff_agg, m_alias_raw)
            clean_m = {"field_id": int(m_fid), "aggregation": eff_agg}
        elif m_mid is not None:
            mkey = (int(m_mid), None, None, m_alias_raw)
            clean_m = {"measure_id": int(m_mid)}
        else:
            continue
        if mkey in seen_measures:
            continue
        seen_measures.add(mkey)
        if m_alias_raw:
            clean_m["alias"] = m_alias_raw
        if m_alias_orig:
            clean_m["_raw_alias"] = m_alias_orig
        if norm_m_flt is not None:
            clean_m["filter"] = norm_m_flt
        clean_measures.append(clean_m)

    measure_field_ids = {int(m["field_id"]) for m in clean_measures if m.get("field_id")}
    if measure_field_ids and len(clean_dims) > 1:
        removed_dims = [
            d
            for d in clean_dims
            if int(d["field_id"]) in measure_field_ids
            and not d.get("date_part")
            and field_types.get(int(d["field_id"]), "") == "NUMBER"
        ]
        filtered_dims = [d for d in clean_dims if d not in removed_dims]
        if filtered_dims and removed_dims:
            clean_dims = filtered_dims
            names = ", ".join(field_labels.get(int(d["field_id"]), str(d["field_id"])) for d in removed_dims)
            warnings.append(f"Đã loại cột số liệu trùng lặp ({names}) khỏi danh sách nhóm chiều (dimensions).")

    used_aliases: set[str] = set()

    def _dedupe_alias(item: dict[str, Any], effective: str) -> str:
        if effective.upper() in used_aliases:
            seq = 2
            while f"{effective}_{seq}".upper() in used_aliases:
                seq += 1
            effective = f"{effective}_{seq}"
            item["alias"] = effective
        used_aliases.add(effective.upper())
        raw = str(item.pop("_raw_alias", "") or "")
        if raw:
            alias_map.setdefault(raw.strip().upper(), effective)
        return effective

    for d in clean_dims:
        base_code = field_codes.get(int(d["field_id"]), f"F_{d['field_id']}")
        d_alias = str(d.get("alias") or (f"{base_code}_{d['date_part']}" if d.get("date_part") else base_code))
        _dedupe_alias(d, d_alias)

    adhoc_aliases_by_field: dict[int, list[str]] = {}
    for m in clean_measures:
        if m.get("measure_id") is not None:
            m_alias = str(m.get("alias") or measure_codes.get(int(m["measure_id"]), f"M_{m['measure_id']}"))
            _dedupe_alias(m, m_alias)
            continue
        fid = int(m["field_id"])
        base_code = field_codes.get(fid, f"F_{fid}")
        agg_prefix = str(m.get("aggregation") or "SUM")
        m_alias = str(m.get("alias") or base_code)
        if m_alias.upper() in used_aliases:
            candidate = f"{agg_prefix}_{base_code}"
            if candidate.upper() in used_aliases:
                seq = 2
                while f"{candidate}_{seq}".upper() in used_aliases:
                    seq += 1
                candidate = f"{candidate}_{seq}"
            m["alias"] = candidate
            m_alias = candidate
            warnings.append(f"Đã gán bí danh '{m_alias}' để phân biệt chỉ số trùng tên cột.")
        m_alias = _dedupe_alias(m, m_alias)
        adhoc_aliases_by_field.setdefault(fid, []).append(m_alias)

    def _remap_alias(raw: str) -> str:
        text = str(raw or "").strip()
        return alias_map.get(text.upper()) or _normalize_alias(text, text)

    out["dimensions"] = clean_dims
    out["measures"] = clean_measures

    clean_filters: list[dict[str, Any]] = []
    for f in out.get("filters") or []:
        norm_f = _normalize_single_filter_dict(f, field_types, field_labels, warnings)
        if norm_f is not None:
            clean_filters.append(norm_f)
    out["filters"] = clean_filters

    if out.get("filter_group") is not None:
        norm_fg = _normalize_filter_group_dict(out.get("filter_group"), field_types, field_labels, warnings)
        if norm_fg and "conditions" in norm_fg:
            out["filter_group"] = norm_fg
        elif norm_fg:
            out["filter_group"] = {"logic": "AND", "conditions": [norm_fg]}
        else:
            out["filter_group"] = None

    clean_having: list[dict[str, Any]] = []
    for h in out.get("having") or []:
        if not isinstance(h, dict) or not h.get("operator"):
            continue
        op_h = str(h["operator"]).strip().upper()
        if op_h in ("EQUALS", "EQ"):
            op_h = "="
        elif op_h in ("NEQ", "NOT_EQUALS", "<>"):
            op_h = "!="
        elif op_h == "GT":
            op_h = ">"
        elif op_h == "LT":
            op_h = "<"
        elif op_h == "GTE":
            op_h = ">="
        elif op_h == "LTE":
            op_h = "<="
        item_h: dict[str, Any] = {"operator": op_h, "value": h.get("value")}
        h_mid = h.get("measure_id")
        h_fid = h.get("field_id")
        if h_mid is not None and int(h_mid) in valid_measure_ids:
            item_h["measure_id"] = int(h_mid)
        elif h_fid is not None:
            item_h["field_id"] = int(h_fid)
            agg_h = str(h.get("aggregation") or "SUM").strip().upper()
            item_h["aggregation"] = agg_h if agg_h in AGGREGATIONS else "SUM"
        elif h_mid is not None:
            item_h["measure_id"] = int(h_mid)
        else:
            continue
        clean_having.append(item_h)
    out["having"] = clean_having

    if clean_dims and not clean_having and clean_filters:
        summed_fids = {
            int(m["field_id"])
            for m in clean_measures
            if m.get("field_id") is not None and str(m.get("aggregation") or "").upper() == "SUM"
        }
        for flt in clean_filters:
            fid_f = int(flt["field_id"])
            op_f = str(flt["operator"])
            val_f = flt.get("value")
            if (
                fid_f in summed_fids
                and field_types.get(fid_f) == "NUMBER"
                and op_f in (">", ">=", "<", "<=")
                and isinstance(val_f, (int, float))
                and not isinstance(val_f, bool)
                and val_f > 0
            ):
                warnings.append(
                    f"Lưu ý: điều kiện '{field_labels.get(fid_f, fid_f)} {op_f} {val_f}' đang lọc theo từng dòng chi tiết (WHERE) "
                    "trước khi cộng SUM, không phải tổng sau khi gom nhóm (HAVING)."
                )

    if out.get("calculations"):
        clean_calcs: list[dict[str, Any]] = []
        for c in out.get("calculations") or []:
            if not isinstance(c, dict):
                continue
            item_c = dict(c)
            if item_c.get("measure_alias"):
                item_c["measure_alias"] = _remap_alias(str(item_c["measure_alias"]))
            if item_c.get("alias"):
                raw_calc_alias = str(item_c["alias"])
                calc_alias = _normalize_alias(raw_calc_alias, "calc")
                _warn_alias_changed(raw_calc_alias, calc_alias)
                if calc_alias.upper() in used_aliases:
                    seq = 2
                    while f"{calc_alias}_{seq}".upper() in used_aliases:
                        seq += 1
                    calc_alias = f"{calc_alias}_{seq}"
                used_aliases.add(calc_alias.upper())
                alias_map.setdefault(raw_calc_alias.strip().upper(), calc_alias)
                item_c["alias"] = calc_alias
            if isinstance(item_c.get("partition_by"), list):
                item_c["partition_by"] = [_remap_alias(str(p)) for p in item_c["partition_by"] if str(p).strip()]
            clean_calcs.append(item_c)
        out["calculations"] = clean_calcs

    if isinstance(out.get("rank_spec"), dict):
        rank = dict(out["rank_spec"])
        if not rank.get("order_by_alias") or not rank.get("top_n"):
            out["rank_spec"] = None
            warnings.append("Đã bỏ qua rank_spec rỗng hoặc thiếu order_by_alias/top_n.")
        else:
            if isinstance(rank.get("partition_by"), list):
                rank["partition_by"] = [_remap_alias(str(p)) for p in rank["partition_by"] if str(p).strip()]
            rank["order_by_alias"] = _remap_alias(str(rank["order_by_alias"]))
            out["rank_spec"] = rank
    sel_measure_ids = {int(m["measure_id"]) for m in clean_measures if m.get("measure_id")}
    sel_measure_field_ids = {int(m["field_id"]) for m in clean_measures if m.get("field_id")}
    sel_dim_field_ids = {int(d["field_id"]) for d in clean_dims}
    calc_aliases = {str(c.get("alias") or "").upper() for c in (out.get("calculations") or []) if isinstance(c, dict)}
    clean_sorts: list[dict[str, Any]] = []
    for s in out.get("sorts") or []:
        if not isinstance(s, dict):
            continue
        dir_val = str(s.get("direction") or s.get("order") or "ASC").strip().upper()
        if dir_val not in ("ASC", "DESC"):
            dir_val = "DESC" if "DESC" in dir_val else "ASC"
        tt = str(s.get("target_type") or "").strip().upper()
        ref_raw = (
            s.get("id")
            if s.get("id") is not None
            else (s.get("measure_id") if s.get("measure_id") is not None else s.get("field_id"))
        )
        ref_id = int(ref_raw) if ref_raw is not None and str(ref_raw).isdigit() else None
        alias_val = _remap_alias(str(s["alias"])) if s.get("alias") else None

        if tt not in ("FIELD", "MEASURE"):
            if alias_val and alias_val.upper() in calc_aliases:
                tt = "MEASURE"
            elif s.get("measure_id") is not None:
                tt = "MEASURE"
            elif ref_id is not None and ref_id in sel_measure_ids:
                tt = "MEASURE"
            elif ref_id is not None and ref_id in sel_measure_field_ids:
                tt = "MEASURE"
            elif ref_id is not None and ref_id in sel_dim_field_ids:
                tt = "FIELD"
            elif s.get("field_id") is not None:
                tt = "FIELD"
            else:
                tt = "MEASURE" if sel_measure_ids or sel_measure_field_ids or calc_aliases else "FIELD"

        if ref_id is not None and ref_id <= 0:
            ref_id = None
            if not alias_val:
                if tt == "MEASURE" and clean_measures:
                    m0 = clean_measures[0]
                    ref_id = int(m0["measure_id"]) if m0.get("measure_id") is not None else int(m0["field_id"])
                elif tt == "FIELD" and clean_dims:
                    ref_id = int(clean_dims[0]["field_id"])

        if ref_id is None and not alias_val:
            continue
        if tt == "MEASURE" and ref_id is not None and not alias_val:
            matches = adhoc_aliases_by_field.get(ref_id, [])
            if len(matches) > 1:
                if not clean_dims:
                    continue
                alias_val = matches[-1]
        sort_item: dict[str, Any] = {"target_type": tt, "direction": dir_val}
        if ref_id is not None:
            sort_item["id"] = ref_id
        if alias_val:
            sort_item["alias"] = alias_val
        clean_sorts.append(sort_item)
    out["sorts"] = clean_sorts

    if not out.get("limit"):
        out["limit"] = 10000
    if not out.get("visual_type"):
        out["visual_type"] = "TABLE"
    return out, warnings


def _normalize_chart_spec(
    raw_spec: Any,
    intent: SemanticQueryIntent,
    bundle: dict[str, Any] | None = None,
    question: str = "",
) -> AiAnalystChartSpecDTO:
    """Chuẩn hóa chart_spec: tôn trọng lựa chọn chart_type hợp lệ của LLM thay vì ghi đè cứng theo từ khóa."""
    spec_dict = dict(raw_spec) if isinstance(raw_spec, dict) else {}
    llm_chart = str(spec_dict.get("chart_type") or "").strip().lower()
    intent_vis = str(intent.visual_type or "").strip().lower()
    q_norm = _strip_accents(question)

    if llm_chart in VALID_ANALYST_CHART_TYPES:
        ctype = llm_chart
    elif any(kw in q_norm for kw in ("ma tran", "bang cheo", "matrix")):
        ctype = "matrix"
    elif any(kw in q_norm for kw in ("bieu do tron", "pie")):
        ctype = "pie"
    elif any(kw in q_norm for kw in ("bieu do duong", "xu huong", "line")):
        ctype = "line"
    elif any(kw in q_norm for kw in ("bieu do cot", "bar chart")):
        ctype = "bar"
    elif "kpi" in q_norm:
        ctype = "kpi"
    elif intent_vis in VALID_ANALYST_CHART_TYPES:
        ctype = intent_vis
    else:
        ctype = "table"

    field_code_by_id: dict[int, str] = {}
    measure_code_by_id: dict[int, str] = {}
    code_by_label: dict[str, str] = {}
    if bundle:
        for tbl in bundle.get("tables") or []:
            for fld in tbl.get("fields") or []:
                fcode = str(fld.get("field_code") or "")
                field_code_by_id[int(fld["id"])] = fcode
                if fld.get("display_name") and fcode:
                    code_by_label[str(fld["display_name"]).strip().lower()] = fcode
        for m in bundle.get("measures") or []:
            mcode = str(m.get("code") or "")
            measure_code_by_id[int(m["id"])] = mcode
            if m.get("name") and mcode:
                code_by_label[str(m["name"]).strip().lower()] = mcode

    raw_x = str(spec_dict["x_field"]).strip() if spec_dict.get("x_field") else None
    if raw_x and raw_x.lower() in code_by_label:
        raw_x = code_by_label[raw_x.lower()]

    raw_y = spec_dict.get("y_fields")
    y_fields: list[str] = []
    if isinstance(raw_y, list):
        for y in raw_y:
            if isinstance(y, dict):
                if y.get("measure_id") and int(y["measure_id"]) in measure_code_by_id:
                    y_fields.append(measure_code_by_id[int(y["measure_id"])])
                elif y.get("field_id") and int(y["field_id"]) in field_code_by_id:
                    y_fields.append(field_code_by_id[int(y["field_id"])])
            elif y:
                ys = str(y).strip()
                if ys.isdigit() and int(ys) in field_code_by_id:
                    y_fields.append(field_code_by_id[int(ys)])
                elif ys.lower() in code_by_label:
                    y_fields.append(code_by_label[ys.lower()])
                else:
                    y_fields.append(ys[:128])
    return AiAnalystChartSpecDTO(
        chart_type=ctype,  # type: ignore[arg-type]
        title=str(spec_dict.get("title") or "")[:200],
        x_field=raw_x[:128] if raw_x else None,
        y_fields=y_fields,
        series_field=str(spec_dict["series_field"])[:128] if spec_dict.get("series_field") else None,
    )


def explain_compiled_sql(
    resolved: ResolvedSemanticPlan,
    intent: SemanticQueryIntent,
    compiled_sql: str,
    binds: dict[str, Any],
) -> str:
    """Diễn giải cách Semantic Engine tự sinh câu SQL từ SemanticQueryIntent (0 Raw LLM SQL)."""
    root = resolved.root_table or {}
    root_name = str(root.get("source_object") or root.get("alias") or "bảng gốc")
    parts: list[str] = [f"Truy vấn xuất phát từ bảng gốc `{root_name}`"]
    if resolved.join_steps:
        joins = ", ".join(f"{j.rel_name} ({j.join_type})" for j in resolved.join_steps)
        parts.append(f"nối (JOIN) qua {len(resolved.join_steps)} quan hệ: {joins}")
    if resolved.selected_dims:
        dims = ", ".join(
            f"{d.source_column}" + (f" ({d.date_part})" if d.date_part else "") for d in resolved.selected_dims
        )
        parts.append(f"nhóm theo chiều: {dims}")
    if resolved.selected_measures:
        meas = ", ".join(
            f"{m.aggregation or 'EXPR'}({m.code})" + (" [lọc cục bộ]" if m.filter_group else "")
            for m in resolved.selected_measures
        )
        parts.append(f"tính chỉ số: {meas}")
    if resolved.resolved_filter_group is not None:
        parts.append(
            f"lọc theo cây điều kiện {resolved.resolved_filter_group.logic} ({len(resolved.resolved_filters)} điều kiện)"
        )
    elif resolved.resolved_filters:
        flts = ", ".join(f"{f.source_column} {f.operator}" for f in resolved.resolved_filters)
        parts.append(f"lọc theo: {flts}")
    if resolved.resolved_having:
        parts.append(f"lọc sau tổng hợp HAVING ({len(resolved.resolved_having)} điều kiện)")
    if resolved.resolved_calculations:
        calcs = ", ".join(f"{c.output_alias} ({c.calc_type})" for c in resolved.resolved_calculations)
        parts.append(f"tính hậu tổng hợp: {calcs}")
    if resolved.resolved_rank_spec is not None:
        parts.append(
            f"lấy Top {resolved.resolved_rank_spec.top_n} mỗi nhóm theo {resolved.resolved_rank_spec.order_by_alias}"
        )
    if resolved.resolved_rls:
        parts.append(f"áp dụng {len(resolved.resolved_rls)} chính sách bảo mật dòng (RLS)")
    if binds:
        parts.append(f"tham số hóa {len(binds)} bind param an toàn ({', '.join(sorted(binds.keys()))})")
    if int(intent.limit or 10000) < 10000:
        parts.append(f"giới hạn Top {intent.limit} dòng")
    else:
        parts.append("hiển thị phân trang 20 dòng/trang trên toàn bộ dữ liệu (xuất file tối đa 50.000 dòng)")
    if compiled_sql:
        parts.append("và đã qua kiểm tra chỉ đọc SELECT-only của SQL Guard.")
    return "; ".join(parts)


def _invoke_llm_chat(
    client: OllamaRuntimeClient | BaseLLMProvider,
    *,
    model_name: str,
    messages: list[dict[str, Any]],
    thinking_level: ThinkingLevel | None = None,
    disable_think: bool | None = None,
    max_tokens: int = 1536,
    ollama_num_predict: int = 800,
) -> tuple[str, dict[str, Any]]:
    """Gọi chat completion thống nhất cho cả BaseLLMProvider và OllamaRuntimeClient."""
    if isinstance(client, BaseLLMProvider):
        think_kw: dict[str, Any] = {}
        if thinking_level is not None:
            think_kw["think_level"] = thinking_level
        return client.chat_completion(
            messages,
            temperature=0.1,
            max_tokens=max_tokens,
            **think_kw,
        )
    chat_kwargs: dict[str, Any] = {
        "model": model_name,
        "messages": messages,
        "format_schema": "json",
        "options": {"temperature": 0.1, "num_predict": ollama_num_predict, "num_ctx": 6144},
        "keep_alive": "10m",
    }
    if thinking_level == "off":
        eff_ollama_think: bool | str | None = False
    elif thinking_level in ("low", "medium", "high"):
        eff_ollama_think = thinking_level
    else:
        eff_ollama_think = disable_think
    if eff_ollama_think is not None:
        chat_kwargs["think"] = eff_ollama_think
    resp = client.chat(**chat_kwargs)
    metrics_obj = getattr(resp, "metrics", None)
    metrics_dict = metrics_obj.to_dict() if metrics_obj is not None and hasattr(metrics_obj, "to_dict") else {}
    metrics_dict.setdefault("thinking_level", thinking_level or "auto")
    raw_resp_dict = getattr(resp, "raw", None)
    if isinstance(raw_resp_dict, dict):
        raw_msg_obj = raw_resp_dict.get("message")
        if isinstance(raw_msg_obj, dict) and raw_msg_obj.get("thinking"):
            metrics_dict["thoughts_preview"] = str(raw_msg_obj["thinking"]).strip()[:2000]
    return resp.content, metrics_dict


@dataclass
class SqlReviewResult:
    """Kết quả rà soát SQL của Chuyên gia SQL Reviewer (tùy chọn per LLM Provider)."""

    approved: bool
    revised_intent: dict[str, Any] | None = None
    issues: list[str] = field(default_factory=list)
    reason: str = ""
    warnings: list[str] = field(default_factory=list)
    duration_ms: int = 0
    metrics: dict[str, Any] = field(default_factory=dict)
    raw_output: str = ""
    error_message: str | None = None
    error_code: str | None = None
    error_details: dict[str, Any] | None = None


def _build_sql_reviewer_prompt(model_summary: dict[str, Any]) -> str:
    """System prompt gọn cho Chuyên gia SQL Reviewer đối chiếu câu hỏi với SQL đã biên dịch."""
    measures = list(model_summary.get("measures") or [])
    if measures:
        m_lines = "\n".join(f"{m['measure_id']}|{m['code']}|{m['label']}|{m.get('agg') or ''}" for m in measures)
        m_block = f"MEASURES id|code|label|agg:\n{m_lines}\n"
        having_hint = '{"measure_id":1,"operator":">","value":1} hoặc {"field_id":1,"aggregation":"SUM","operator":">","value":1}'
    else:
        m_block = "MEASURES: trống (dùng field_id+aggregation).\n"
        having_hint = '{"field_id":1,"aggregation":"SUM","operator":">","value":1}'

    return (
        f"Chuyên gia SQL Reviewer cho mô hình '{model_summary['model_name']}'. "
        "Đối chiếu câu hỏi người dùng với câu SQL đã biên dịch và JSON SemanticQueryIntent để phát hiện lỗi logic SQL. "
        "KHÔNG viết raw SQL; chỉ trả 1 JSON object hợp lệ:\n"
        '- Nếu SQL đã đúng: {"approved":true,"reason":"<=1 câu"}\n'
        '- Nếu SQL sai logic: {"approved":false,"reason":"<=1 câu","issues":["lỗi cụ thể"],"revised_intent":{...SemanticQueryIntent đã sửa...}}\n'
        "Tiêu chí kiểm tra bắt buộc:\n"
        "1. WHERE vs HAVING: Khi câu hỏi lọc theo tổng tiền/tổng số lượng/số đếm của từng nhóm (vd hóa đơn có số tiền > 100,000,000 trên bảng chi tiết nhiều dòng), "
        f"điều kiện PHẢI nằm ở `having` ({having_hint}) tạo HAVING SUM(...), TUYỆT ĐỐI không nằm ở `filters` (WHERE) gây mất dòng hoặc sai tổng.\n"
        "2. GROUP BY & phạm vi cột: Khi hỏi 'tất cả/đủ thông tin' của một đối tượng (vd hóa đơn), kiểm tra đã có đủ các cột thuộc tính cùng cấp và cột tiền liên quan (NET/VAT/TOTAL) chưa; không đưa cột tiền vào dimensions.\n"
        "3. Hàm tổng hợp: Đếm đối tượng duy nhất dùng COUNT_DISTINCT thay vì COUNT dòng chi tiết.\n"
        "4. Khoảng ngày và bộ lọc: Kiểm tra biên ngày BETWEEN/RELATIVE_DATE và điều kiện lọc hợp lệ.\n"
        "5. So sánh kỳ (PoP): Khi câu hỏi so sánh chỉ số giữa các kỳ (vd tháng 10 và tháng 11, kỳ trước, cùng kỳ), "
        "kiểm tra đã có dimensions thời gian có date_part, sorts ASC theo thời gian và `calculations` dạng PERIOD_OVER_PERIOD (DIFF và PCT_CHANGE) chưa.\n"
        "Chỉ dùng id hợp lệ dưới đây trong revised_intent (giữ nguyên cấu trúc SemanticQueryIntent hợp lệ):\n"
        f"FIELDS id|code|label|type:\n{_fields_block(list(model_summary.get('fields') or []))}\n"
        f"{m_block}"
    )


def review_compiled_sql_with_llm(
    client: OllamaRuntimeClient | BaseLLMProvider,
    *,
    model_name: str,
    question: str,
    bundle: dict[str, Any],
    intent_dict: dict[str, Any],
    compiled_sql: str,
    binds: dict[str, Any],
    allowed_field_codes: list[str] | set[str] | None = None,
    sample_values_map: dict[int, list[str]] | None = None,
    thinking_level: ThinkingLevel | None = None,
) -> SqlReviewResult:
    """Rà soát SQL biên dịch bằng LLM Chuyên gia SQL; chỉ trả về SemanticQueryIntent đã kiểm chứng (0 Raw SQL)."""
    t0 = time.perf_counter()
    version = bundle.get("version") or {}
    version_id = int(version.get("id") or 0)
    model_summary = summarize_semantic_model_for_ai(
        bundle,
        question=question,
        allowed_field_codes=allowed_field_codes,
        sample_values_map=sample_values_map,
    )
    sys_prompt = _build_sql_reviewer_prompt(model_summary)
    user_payload = (
        f"Câu hỏi người dùng: {question.strip()}\n"
        f"SQL đã biên dịch:\n{compiled_sql}\n"
        f"Binds: {json.dumps(binds, ensure_ascii=False, default=str)}\n"
        f"Intent hiện tại: {_compact_intent_json(intent_dict, max_chars=1600)}"
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_payload},
    ]
    model_lower = model_name.strip().lower()
    disable_think: bool | None = False if any(h in model_lower for h in _REASONING_MODEL_HINTS) else None
    try:
        raw_content, metrics_dict = _invoke_llm_chat(
            client,
            model_name=model_name,
            messages=messages,
            thinking_level=thinking_level,
            disable_think=disable_think,
            max_tokens=1536,
            ollama_num_predict=900,
        )
    except (OllamaClientError, OcrLlmError) as exc:
        dur = int((time.perf_counter() - t0) * 1000)
        err_msg = getattr(exc, "message", str(exc))
        err_code = str(getattr(exc, "code", "") or "")
        err_details = getattr(exc, "details", None)
        return SqlReviewResult(
            approved=True,
            reason="Không thể gọi Chuyên gia SQL Reviewer; giữ nguyên truy vấn đã biên dịch.",
            warnings=[f"Chuyên gia SQL Reviewer tạm thời không phản hồi ({err_msg[:180]}); đã dùng truy vấn gốc."],
            duration_ms=dur,
            error_message=err_msg,
            error_code=err_code or None,
            error_details=dict(err_details) if isinstance(err_details, dict) else None,
        )

    dur = int((time.perf_counter() - t0) * 1000)
    try:
        parsed = _extract_json_dict(raw_content, err_hint="Phản hồi Chuyên gia SQL Reviewer không phải JSON hợp lệ.")
    except ServiceError as exc:
        return SqlReviewResult(
            approved=True,
            reason="Phản hồi Chuyên gia SQL Reviewer không đúng JSON; giữ nguyên truy vấn gốc.",
            warnings=[f"Bỏ qua rà soát SQL do phản hồi không phải JSON hợp lệ ({exc.message})."],
            duration_ms=dur,
            metrics=metrics_dict,
            raw_output=(raw_content or "")[:4000],
            error_message=exc.message,
        )

    approved = bool(parsed.get("approved", True))
    reason = str(parsed.get("reason") or "").strip()[:400]
    raw_issues = parsed.get("issues")
    issues = [str(x).strip()[:240] for x in raw_issues if str(x).strip()] if isinstance(raw_issues, list) else []
    if approved:
        return SqlReviewResult(
            approved=True,
            reason=reason or "Câu SQL khớp đúng yêu cầu nghiệp vụ.",
            issues=issues,
            duration_ms=dur,
            metrics=metrics_dict,
            raw_output=(raw_content or "")[:4000],
        )

    rev_raw = parsed.get("revised_intent")
    if isinstance(rev_raw, dict) and isinstance(rev_raw.get("intent"), dict):
        rev_raw = rev_raw["intent"]
    if not isinstance(rev_raw, dict):
        issue_txt = "; ".join(issues) or reason or "phát hiện cần điều chỉnh"
        return SqlReviewResult(
            approved=True,
            issues=issues,
            reason=reason,
            warnings=[f"Chuyên gia SQL lưu ý ({issue_txt}) nhưng không trả revised_intent; giữ nguyên truy vấn gốc."],
            duration_ms=dur,
            metrics=metrics_dict,
            raw_output=(raw_content or "")[:4000],
        )

    try:
        sanitized, san_warnings = _sanitize_intent_dict(rev_raw, bundle, version_id)
        validated = SemanticQueryIntent.model_validate(sanitized)
        resolved = resolve_semantic_plan(validated, bundle)
    except (ValidationError, ServiceError) as exc:
        err_txt = exc.message if isinstance(exc, ServiceError) else str(exc)[:220]
        return SqlReviewResult(
            approved=True,
            issues=issues,
            reason=reason,
            warnings=[
                f"Chuyên gia SQL đề xuất chỉnh sửa nhưng không vượt qua kiểm chứng Semantic ({err_txt}); giữ nguyên truy vấn gốc."
            ],
            duration_ms=dur,
            metrics=metrics_dict,
            raw_output=(raw_content or "")[:4000],
            error_message=err_txt,
        )

    all_warnings = [*san_warnings, *resolved.warnings]
    return SqlReviewResult(
        approved=False,
        revised_intent=validated.model_dump(mode="json"),
        issues=issues,
        reason=reason or "Chuyên gia SQL đã điều chỉnh truy vấn chính xác hơn.",
        warnings=all_warnings,
        duration_ms=dur,
        metrics=metrics_dict,
        raw_output=(raw_content or "")[:4000],
    )


def plan_question_with_ollama(
    client: OllamaRuntimeClient | BaseLLMProvider,
    *,
    model_name: str,
    question: str,
    bundle: dict[str, Any],
    history: list[dict[str, str]] | None = None,
    previous_intent: dict[str, Any] | None = None,
    now: datetime | None = None,
    max_corrections: int = 2,
    allowed_field_codes: list[str] | set[str] | None = None,
    sample_values_map: dict[int, list[str]] | None = None,
    verified_queries: list[dict[str, Any]] | None = None,
    thinking_level: ThinkingLevel | None = None,
    on_progress: Callable[[list[dict[str, Any]], dict[str, Any]], None] | None = None,
) -> AiAnalystQueryPlanDTO:
    """Sinh SemanticQueryIntent từ câu hỏi tiếng Việt qua LLM, kèm self-correction và trace realtime."""
    clean_question = (question or "").strip()
    if not clean_question:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Câu hỏi không được để trống.")

    version = bundle.get("version") or {}
    version_id = int(version.get("id") or 0)
    if version_id <= 0 or str(version.get("status") or "").upper() != "ACTIVE":
        raise ServiceError(
            ErrorCode.MODEL_VERSION_LOCKED,
            "Chỉ Semantic Model ở trạng thái ACTIVE mới dùng được với AI Analyst.",
        )

    t0 = time.perf_counter()
    model_summary = summarize_semantic_model_for_ai(
        bundle,
        question=clean_question,
        allowed_field_codes=allowed_field_codes,
        sample_values_map=sample_values_map,
    )
    total_fields = sum(len(t.get("fields") or []) for t in (bundle.get("tables") or []))
    hidden_count = max(0, total_fields - int(model_summary["total_visible_fields"]))
    sys_prompt = _build_system_prompt(
        model_summary,
        now=now,
        previous_intent=previous_intent,
        verified_queries=verified_queries,
        question=clean_question,
    )

    messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
    history_messages: list[dict[str, Any]] = []
    history_budget = _MAX_HISTORY_CHARS_TOTAL
    for item in reversed((history or [])[-_MAX_HISTORY_TURNS:]):
        if history_budget <= 0:
            break
        role = str(item.get("role") or "user").lower()
        if role not in ("user", "assistant"):
            role = "user"
        content = str(item.get("content") or "").strip()[:700]
        if not content:
            continue
        content = content[:history_budget]
        history_budget -= len(content)
        history_messages.append({"role": role, "content": content})
    messages.extend(reversed(history_messages))
    messages.append({"role": "user", "content": clean_question})

    llm_input_preview = json.dumps(messages, ensure_ascii=False, indent=2)
    mode_txt = "đã ghim theo cấu hình" if model_summary.get("selection_mode") == "pinned" else "lọc tự động"
    trace_extra: dict[str, Any] = {
        "llm_model": model_name,
        "llm_input_chars": len(llm_input_preview),
        "llm_input_preview": llm_input_preview[:8000],
        "llm_raw_output": "",
        "llm_metrics": {},
    }
    trace_steps: list[dict[str, Any]] = [
        {
            "step": 1,
            "key": "summarize_metadata",
            "title": "Nạp & rút gọn dữ liệu gửi vào LLM",
            "status": "OK",
            "duration_ms": int((time.perf_counter() - t0) * 1000),
            "detail": (
                f"Mô hình '{model_summary['model_name']}': chọn {len(model_summary['fields'])}/{model_summary['total_visible_fields']} "
                f"trường ({mode_txt}), {len(model_summary['measures'])} measure (ẩn {hidden_count} HIDDEN) · "
                f"Payload gửi LLM: {len(llm_input_preview):,} ký tự."
            ),
        }
    ]
    if on_progress:
        on_progress(list(trace_steps), dict(trace_extra))

    last_err: ServiceError | None = None
    total_attempts = max(1, 1 + max(0, int(max_corrections)))
    model_lower = model_name.strip().lower()
    disable_think: bool | None = False if any(h in model_lower for h in _REASONING_MODEL_HINTS) else None
    for attempt in range(1, total_attempts + 1):
        step_idx = len(trace_steps) + 1
        running_step = {
            "step": step_idx,
            "key": f"ollama_attempt_{attempt}",
            "title": f"Gửi dữ liệu & chờ LLM ({model_name}) phản hồi (lần {attempt})",
            "status": "RUNNING",
            "started_at_ms": int(time.time() * 1000),
            "duration_ms": 0,
            "detail": f"Đang gửi {len(llm_input_preview):,} ký tự tới LLM và chờ sinh SemanticQueryIntent JSON...",
        }
        trace_steps.append(running_step)
        if on_progress:
            on_progress(list(trace_steps), dict(trace_extra))

        t_call = time.perf_counter()
        try:
            raw_content, metrics_dict = _invoke_llm_chat(
                client,
                model_name=model_name,
                messages=messages,
                thinking_level=thinking_level,
                disable_think=disable_think,
                max_tokens=1536,
                ollama_num_predict=800,
            )
        except (OllamaClientError, OcrLlmError) as exc:
            call_ms = int((time.perf_counter() - t_call) * 1000)
            err_msg = getattr(exc, "message", str(exc))
            err_code = getattr(exc, "code", ErrorCode.OCR_PROVIDER_CALL_FAILED.value)
            err_details = getattr(exc, "details", {}) or {}
            trace_steps[-1] = {
                "step": step_idx,
                "key": f"ollama_attempt_{attempt}",
                "title": f"Gọi LLM ({model_name})",
                "status": "ERROR",
                "duration_ms": call_ms,
                "detail": err_msg,
            }
            if on_progress:
                on_progress(list(trace_steps), dict(trace_extra))
            raise ServiceError(
                err_code,
                err_msg,
                {"trace_steps": trace_steps, **trace_extra, **err_details},
            ) from exc

        call_ms = int((time.perf_counter() - t_call) * 1000)
        trace_extra["llm_raw_output"] = (raw_content or "")[:6000]
        trace_extra["llm_metrics"] = metrics_dict
        tok_note = ""
        if metrics_dict:
            ptok = int(metrics_dict.get("prompt_tokens") or 0)
            etok = int(metrics_dict.get("eval_tokens") or 0)
            ttok = int(metrics_dict.get("thoughts_tokens") or 0)
            tlvl = str(metrics_dict.get("thinking_level") or thinking_level or "").strip()
            think_tag = f"think={tlvl}, " if tlvl else ""
            if ptok or etok or ttok or tlvl:
                tok_note = f" ({think_tag}prompt {ptok} tok, thinking {ttok} tok, sinh {etok} tok)"

        try:
            parsed = _parse_ollama_json(raw_content)
            raw_status = str(parsed.get("intent_status") or "READY").strip().upper()
            intent_status: Any = raw_status if raw_status in VALID_ANALYST_INTENT_STATUSES else "READY"
            clarify_msg = str(parsed.get("clarify_message") or "").strip() or None
            summary = str(parsed.get("summary") or "").strip()[:4000]

            if intent_status in ("CLARIFY", "UNSUPPORTED"):
                msg_out = (
                    clarify_msg
                    or summary
                    or (
                        "Vui lòng làm rõ thêm tiêu chí phân tích (khoảng thời gian, chỉ số hoặc đơn vị cần xem)."
                        if intent_status == "CLARIFY"
                        else "Yêu cầu này hiện nằm ngoài phạm vi dữ liệu của Semantic Model đang chọn."
                    )
                )
                trace_steps[-1] = {
                    "step": step_idx,
                    "key": f"ollama_attempt_{attempt}",
                    "title": f"LLM phản hồi trạng thái {intent_status} (lần {attempt})",
                    "status": "OK",
                    "duration_ms": call_ms,
                    "detail": msg_out,
                }
                if on_progress:
                    on_progress(list(trace_steps), dict(trace_extra))
                return AiAnalystQueryPlanDTO(
                    intent={},
                    intent_status=intent_status,
                    clarify_message=msg_out,
                    warnings=[],
                    chart_spec=AiAnalystChartSpecDTO(chart_type="table", title=clean_question[:120]),
                    summary=msg_out,
                    attempts=attempt,
                    trace_steps=trace_steps,
                    sql_explanation="",
                    llm_input_preview=trace_extra["llm_input_preview"],
                    llm_raw_output=trace_extra["llm_raw_output"],
                    llm_metrics=metrics_dict,
                )

            intent_raw, sanitize_warnings = _sanitize_intent_dict(dict(parsed["intent"]), bundle, version_id)
            intent = SemanticQueryIntent.model_validate(intent_raw)
            resolved = resolve_semantic_plan(intent, bundle)
            all_warnings = [*sanitize_warnings, *resolved.warnings]
            chart_spec = _normalize_chart_spec(parsed.get("chart_spec"), intent, bundle, question=clean_question)
            trace_steps[-1] = {
                "step": step_idx,
                "key": f"ollama_attempt_{attempt}",
                "title": f"LLM phản hồi & kiểm chứng SemanticQueryIntent (lần {attempt})",
                "status": "OK",
                "duration_ms": call_ms,
                "detail": (
                    f"Phản hồi sau {call_ms / 1000:.2f}s{tok_note}: chọn {len(resolved.selected_dims)} chiều, "
                    f"{len(resolved.selected_measures)} chỉ số, {len(resolved.resolved_filters)} bộ lọc, biểu đồ '{chart_spec.chart_type}'."
                ),
            }
            if on_progress:
                on_progress(list(trace_steps), dict(trace_extra))
            return AiAnalystQueryPlanDTO(
                intent=intent.model_dump(mode="json"),
                intent_status="READY",
                clarify_message=None,
                warnings=all_warnings,
                chart_spec=chart_spec,
                summary=summary,
                attempts=attempt,
                trace_steps=trace_steps,
                sql_explanation=explain_compiled_sql(resolved, intent, "", {}),
                llm_input_preview=trace_extra["llm_input_preview"],
                llm_raw_output=trace_extra["llm_raw_output"],
                llm_metrics=metrics_dict,
            )
        except ValidationError as exc:
            errs = exc.errors()
            if errs:
                loc_str = ".".join(str(x) for x in errs[0].get("loc", ()))
                msg_str = str(errs[0].get("msg") or exc)
            else:
                loc_str = ""
                msg_str = str(exc)
            err_msg = (
                f"Lỗi cấu trúc SemanticQueryIntent ({loc_str}): {msg_str}"
                if loc_str
                else f"Lỗi cấu trúc SemanticQueryIntent: {msg_str}"
            )
            last_err = ServiceError(ErrorCode.VALIDATION_ERROR, err_msg)
        except ServiceError as exc:
            last_err = exc

        trace_steps[-1] = {
            "step": step_idx,
            "key": f"ollama_attempt_{attempt}",
            "title": f"Kiểm chứng phản hồi LLM (lần {attempt})",
            "status": "RETRY" if attempt < total_attempts else "ERROR",
            "duration_ms": call_ms,
            "detail": f"Phản hồi sau {call_ms / 1000:.2f}s{tok_note} nhưng lỗi: {last_err.message}",
        }
        if on_progress:
            on_progress(list(trace_steps), dict(trace_extra))

        if attempt < total_attempts:
            messages.append({"role": "assistant", "content": raw_content[:1200]})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"JSON vừa tạo bị lỗi kiểm chứng: {last_err.message[:500]}. "
                        "Hãy sửa lại đúng field_id / measure_id / operator có trong Metadata và trả về JSON hợp lệ."
                    ),
                }
            )
            llm_input_preview = json.dumps(messages, ensure_ascii=False, indent=2)
            trace_extra["llm_input_chars"] = len(llm_input_preview)
            trace_extra["llm_input_preview"] = llm_input_preview[:8000]

    assert last_err is not None
    raise ServiceError(
        last_err.code,
        last_err.message,
        {"trace_steps": trace_steps, **trace_extra, **last_err.details},
    )
