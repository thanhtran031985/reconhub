"""AI Analyst Planner (Task 1003 Bước 2).

Chuyển câu hỏi tiếng Việt tự nhiên thành ``SemanticQueryIntent`` +
``AiAnalystChartSpecDTO`` thông qua ``OllamaRuntimeClient`` (Local-First),
tuyệt đối không sinh hoặc chạy Raw SQL từ LLM. Mọi kế hoạch đều đi qua
``resolve_semantic_plan`` (và tối đa 1 lượt self-correction khi sai tên
trường/toán tử).
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from app.engine.ocr_llm import BaseLLMProvider, OcrLlmError
from app.engine.ollama_client import OllamaClientError, OllamaRuntimeClient
from app.engine.semantic_planner import ResolvedSemanticPlan, resolve_semantic_plan
from app.schemas.ai_analyst import VALID_ANALYST_CHART_TYPES, AiAnalystChartSpecDTO, AiAnalystQueryPlanDTO
from app.schemas.errors import ErrorCode, ServiceError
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
    """Chọn tập trường liên quan nhất với câu hỏi khi Semantic Model có quá nhiều cột (>45)."""
    if len(fields) <= max_fields:
        return fields
    q_tokens = _question_tokens(question)

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, f in enumerate(fields):
        score = 0
        haystack = _strip_accents(f"{f.get('code', '')} {f.get('label', '')} {f.get('table', '')}")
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
        scored.append((score, -idx, f))

    scored.sort(reverse=True)
    return [item[2] for item in scored[:max_fields]]


def _compact_field_entry(f: dict[str, Any], table_label: str) -> dict[str, Any]:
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
    return out


def summarize_semantic_model_for_ai(
    bundle: dict[str, Any],
    *,
    question: str | None = None,
    max_fields: int = _MAX_PROMPT_FIELDS,
    allowed_field_codes: list[str] | set[str] | None = None,
) -> dict[str, Any]:
    """Rút gọn metadata Semantic Model ACTIVE cho prompt LLM, loại bỏ hoàn toàn trường HIDDEN."""
    model = bundle.get("model") or {}
    version = bundle.get("version") or {}
    fields_out: list[dict[str, Any]] = []
    for table in bundle.get("tables") or []:
        if table.get("is_visible") is False:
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


def _parse_ollama_json(raw_text: str) -> dict[str, Any]:
    """Trích xuất JSON object từ phản hồi của Ollama (hỗ trợ bỏ code fence)."""
    text = (raw_text or "").strip()
    if not text:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Ollama trả về nội dung rỗng.")

    fence_match = _CODE_FENCE_RE.search(text)
    if fence_match:
        text = fence_match.group(1).strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Phản hồi của AI không đúng định dạng JSON SemanticQueryIntent.",
            ) from None
        try:
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Không thể phân tích JSON từ AI: {exc}",
            ) from exc

    if not isinstance(parsed, dict) or not isinstance(parsed.get("intent"), dict):
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "JSON trả về thiếu khối 'intent' hợp lệ.",
        )
    return parsed


def _build_system_prompt(model_summary: dict[str, Any]) -> str:
    """Dựng system prompt compact (giảm token cho Ollama CPU) hướng dẫn sinh SemanticQueryIntent JSON."""
    fields_lines = "\n".join(
        f"{f['field_id']}|{f['code']}|{f['label']}|{f['type']}|{f.get('table', '')}"
        for f in model_summary.get("fields") or []
    )
    measures = list(model_summary.get("measures") or [])
    if measures:
        measures_lines = "\n".join(
            f"{m['measure_id']}|{m['code']}|{m['label']}|{m.get('agg', '')}" for m in measures
        )
        measure_hint = '[{"measure_id": <id>}] hoặc [{"field_id": <id>, "aggregation": "SUM"}] (KHÔNG dùng cả measure_id và field_id trong cùng 1 phần tử)'
        measures_block = f"MEASURES (measure_id|code|label|agg):\n{measures_lines}\n"
    else:
        measure_hint = '[{"field_id": <id>, "aggregation": "SUM|AVG|MIN|MAX|COUNT|COUNT_DISTINCT"}]'
        measures_block = "MEASURES: (Chưa định nghĩa measure sẵn, hãy dùng field_id + aggregation)\n"

    return (
        f"Bạn là Trợ lý AI Phân tích Dữ liệu cho mô hình '{model_summary['model_name']}'.\n"
        "Trả về ĐÚNG 1 JSON object gồm 3 khóa: intent, chart_spec, summary. KHÔNG sinh câu SQL.\n"
        "Khuôn JSON:\n"
        "{\n"
        '  "intent": {\n'
        '    "dimensions": [{"field_id": <int>, "date_part": "DAY|MONTH|QUARTER|YEAR (chỉ dùng nếu cần nhóm theo ngày)"}],\n'
        f'    "measures": {measure_hint},\n'
        '    "filters": [{"field_id": <int>, "operator": "=|>=|<=|BETWEEN|IN|LIKE_PREFIX|IS_NULL|RELATIVE_DATE", "value": <val>}],\n'
        '    "sorts": [{"target_type": "MEASURE|FIELD", "id": <int>, "direction": "DESC|ASC"}],\n'
        '    "visual_type": "TABLE|BAR|LINE|PIE|KPI",\n'
        '    "limit": 10000\n'
        "  },\n"
        '  "chart_spec": {"chart_type": "table|bar|line|pie|kpi", "title": "<tiêu đề>", "x_field": "<code hoặc null>", "y_fields": []},\n'
        '  "summary": "<giải thích ngắn tiếng Việt>"\n'
        "}\n"
        "Quy tắc: BETWEEN dùng value là mảng 2 phần tử [from, to] (vd ngày ['2026-12-01','2026-12-31']). "
        "CHỈ gắn date_part cho cột kiểu DATE/DATETIME (TUYỆT ĐỐI KHÔNG gắn cho cột NUMBER/STRING). "
        "sorts dùng khóa target_type ('MEASURE' nếu theo chỉ số trong measures, 'FIELD' nếu theo chiều trong dimensions) và id (KHÔNG dùng khóa field_id trong sorts). "
        "KHÔNG đưa cột số lượng/tiền đã nằm trong measures vào lại dimensions. "
        "Ưu tiên cột chính có nhãn tiếng Việt rõ nghĩa. Chỉ dùng field_id/measure_id có trong danh sách sau:\n"
        f"FIELDS (field_id|code|label|type|table):\n{fields_lines}\n"
        f"{measures_block}"
    )


def _sanitize_intent_dict(intent_raw: dict[str, Any], bundle: dict[str, Any], version_id: int) -> dict[str, Any]:
    """Chuẩn hóa nhẹ các lỗi cấu trúc hay gặp ở LLM nhỏ (vd gộp measure_id + field_id, date_part trên NUMBER)."""
    out = dict(intent_raw)
    out["model_version_id"] = version_id
    valid_measure_ids = {int(m["id"]) for m in (bundle.get("measures") or [])}
    measure_codes: dict[int, str] = {int(m["id"]): str(m.get("code") or "") for m in (bundle.get("measures") or [])}
    field_types: dict[int, str] = {}
    field_codes: dict[int, str] = {}
    for tbl in bundle.get("tables") or []:
        for fld in tbl.get("fields") or []:
            fid_k = int(fld["id"])
            field_types[fid_k] = str(fld.get("data_type") or "STRING").upper()
            field_codes[fid_k] = str(fld.get("field_code") or fld.get("source_column") or f"F_{fid_k}")

    clean_dims: list[dict[str, Any]] = []
    seen_dims: set[tuple[int, str | None]] = set()
    for d in out.get("dimensions") or []:
        if not isinstance(d, dict) or not d.get("field_id"):
            continue
        fid = int(d["field_id"])
        dp = str(d.get("date_part") or "").strip().upper()
        dp_val = dp if (dp in DATE_PARTS and field_types.get(fid, "") in ("DATE", "DATETIME")) else None
        if (fid, dp_val) in seen_dims:
            continue
        seen_dims.add((fid, dp_val))
        item: dict[str, Any] = {"field_id": fid}
        if dp_val:
            item["date_part"] = dp_val
        if d.get("alias"):
            item["alias"] = str(d["alias"])
        clean_dims.append(item)

    clean_measures: list[dict[str, Any]] = []
    seen_measures: set[tuple[int | None, int | None, str | None]] = set()
    for m in out.get("measures") or []:
        if not isinstance(m, dict):
            continue
        m_mid = m.get("measure_id")
        m_fid = m.get("field_id")
        agg = str(m.get("aggregation") or "").strip().upper()
        if m_mid is not None and int(m_mid) in valid_measure_ids:
            mkey: tuple[int | None, int | None, str | None] = (int(m_mid), None, None)
            clean_m: dict[str, Any] = {"measure_id": int(m_mid)}
        elif m_fid is not None:
            eff_agg = agg if agg in AGGREGATIONS else "SUM"
            mkey = (None, int(m_fid), eff_agg)
            clean_m = {"field_id": int(m_fid), "aggregation": eff_agg}
        elif m_mid is not None:
            mkey = (int(m_mid), None, None)
            clean_m = {"measure_id": int(m_mid)}
        else:
            continue
        if mkey in seen_measures:
            continue
        seen_measures.add(mkey)
        if m.get("alias"):
            clean_m["alias"] = str(m["alias"])
        clean_measures.append(clean_m)

    # Nếu LLM đưa trùng cột NUMBER (đã tổng hợp trong measures) vào dimensions (vd GROUP BY TOTAL_AMOUNT_VND, ...) -> lọc bỏ để không gãy GROUP BY & trùng tên cột
    measure_field_ids = {int(m["field_id"]) for m in clean_measures if m.get("field_id")}
    if measure_field_ids and len(clean_dims) > 1:
        filtered_dims = [
            d
            for d in clean_dims
            if not (int(d["field_id"]) in measure_field_ids and not d.get("date_part") and field_types.get(int(d["field_id"]), "") == "NUMBER")
        ]
        if filtered_dims:
            clean_dims = filtered_dims

    # Tự gán alias duy nhất cho ad-hoc measure nếu trùng tên cột với dimension hoặc measure khác (tránh lỗi 'Tên cột đầu ra bị trùng')
    used_aliases: set[str] = set()
    for d in clean_dims:
        base_code = field_codes.get(int(d["field_id"]), f"F_{d['field_id']}")
        d_alias = str(d.get("alias") or (f"{base_code}_{d['date_part']}" if d.get("date_part") else base_code))
        if d_alias.upper() in used_aliases:
            seq = 2
            while f"{d_alias}_{seq}".upper() in used_aliases:
                seq += 1
            d["alias"] = f"{d_alias}_{seq}"
            d_alias = d["alias"]
        used_aliases.add(d_alias.upper())

    adhoc_aliases_by_field: dict[int, list[str]] = {}
    for m in clean_measures:
        if m.get("measure_id") is not None:
            m_alias = str(m.get("alias") or measure_codes.get(int(m["measure_id"]), f"M_{m['measure_id']}"))
            used_aliases.add(m_alias.upper())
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
        used_aliases.add(m_alias.upper())
        adhoc_aliases_by_field.setdefault(fid, []).append(m_alias)

    out["dimensions"] = clean_dims
    out["measures"] = clean_measures

    clean_filters: list[dict[str, Any]] = []
    for f in out.get("filters") or []:
        if not isinstance(f, dict) or not f.get("field_id") or not f.get("operator"):
            continue
        op = str(f["operator"]).strip().upper()
        val = f.get("value")
        # Chuẩn hóa các biến thể operator hay gặp của model nhỏ, tuyệt đối không âm thầm bỏ filter
        if op in ("=DATE", "DATE=", "DATE_EQ", "ON_DATE", "EQUALS", "EQ"):
            op = "BETWEEN" if isinstance(val, list) and len(val) == 2 else "="
        elif op in ("DATE_BETWEEN", "RANGE"):
            op = "BETWEEN"
        elif op in ("LIKE", "CONTAINS", "STARTS_WITH"):
            op = "LIKE_PREFIX"
        elif op == "=" and isinstance(val, list) and len(val) == 2:
            op = "BETWEEN"
        elif op == "BETWEEN" and isinstance(val, str):
            val = [val, val]
        elif op == "IN" and val is not None and not isinstance(val, list):
            val = [val]
        if op in ("=", ">=", "<=") and isinstance(val, list):
            if len(val) == 1:
                val = val[0]
            elif len(val) == 2:
                op = "BETWEEN"
            elif len(val) > 2 and op == "=":
                op = "IN"
        clean_filters.append({"field_id": int(f["field_id"]), "operator": op, "value": val})
    out["filters"] = clean_filters

    # Chuẩn hóa sorts: LLM nhỏ hay viết {"field_id": 584, "direction": "DESC"} thay vì target_type + id
    sel_measure_ids = {int(m["measure_id"]) for m in clean_measures if m.get("measure_id")}
    sel_measure_field_ids = {int(m["field_id"]) for m in clean_measures if m.get("field_id")}
    sel_dim_field_ids = {int(d["field_id"]) for d in clean_dims}
    clean_sorts: list[dict[str, Any]] = []
    for s in out.get("sorts") or []:
        if not isinstance(s, dict):
            continue
        dir_val = str(s.get("direction") or s.get("order") or "ASC").strip().upper()
        if dir_val not in ("ASC", "DESC"):
            dir_val = "DESC" if "DESC" in dir_val else "ASC"
        tt = str(s.get("target_type") or "").strip().upper()
        ref_raw = s.get("id") if s.get("id") is not None else (s.get("measure_id") if s.get("measure_id") is not None else s.get("field_id"))
        ref_id = int(ref_raw) if ref_raw is not None and str(ref_raw).isdigit() else None
        alias_val = str(s["alias"]).strip() if s.get("alias") else None

        if tt not in ("FIELD", "MEASURE"):
            if s.get("measure_id") is not None:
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
                tt = "MEASURE" if sel_measure_ids or sel_measure_field_ids else "FIELD"

        if ref_id is not None and ref_id <= 0:
            # LLM đôi khi điền id=0 theo chỉ số mảng -> tự suy ra measure/dimension đầu tiên nếu có
            ref_id = None
            if not alias_val:
                if tt == "MEASURE" and clean_measures:
                    m0 = clean_measures[0]
                    ref_id = int(m0["measure_id"]) if m0.get("measure_id") is not None else int(m0["field_id"])
                elif tt == "FIELD" and clean_dims:
                    ref_id = int(clean_dims[0]["field_id"])

        if ref_id is None and not alias_val:
            continue
        # Nếu sắp xếp theo field có nhiều measure ad-hoc mà LLM chưa ghi alias -> tự chọn alias của measure phù hợp (tránh lỗi ambiguous)
        if tt == "MEASURE" and ref_id is not None and not alias_val:
            matches = adhoc_aliases_by_field.get(ref_id, [])
            if len(matches) > 1:
                if not clean_dims:
                    # KPI tổng hợp 1 dòng duy nhất -> bỏ sort dư thừa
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
    return out


def _normalize_chart_spec(
    raw_spec: Any,
    intent: SemanticQueryIntent,
    bundle: dict[str, Any] | None = None,
    question: str = "",
) -> AiAnalystChartSpecDTO:
    spec_dict = dict(raw_spec) if isinstance(raw_spec, dict) else {}
    ctype = str(spec_dict.get("chart_type") or intent.visual_type or "table").strip().lower()
    if ctype not in VALID_ANALYST_CHART_TYPES:
        ctype = "table"
    q_norm = _strip_accents(question)
    if any(kw in q_norm for kw in ("bieu do tron", "pie")):
        ctype = "pie"
    elif any(kw in q_norm for kw in ("bieu do duong", "xu huong", "line")):
        ctype = "line"
    elif any(kw in q_norm for kw in ("bieu do cot", "bar chart")):
        ctype = "bar"
    elif "kpi" in q_norm:
        ctype = "kpi"
    elif not any(kw in q_norm for kw in ("bieu do", "chart", "do thi", "kpi")):
        # Mặc định ưu tiên hiển thị dạng Bảng (table) theo thiết kế chuẩn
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
            f"{d.source_column}" + (f" ({d.date_part})" if d.date_part else "")
            for d in resolved.selected_dims
        )
        parts.append(f"nhóm theo chiều: {dims}")
    if resolved.selected_measures:
        meas = ", ".join(
            f"{m.aggregation or 'EXPR'}({m.code})" for m in resolved.selected_measures
        )
        parts.append(f"tính chỉ số: {meas}")
    if resolved.resolved_filters:
        flts = ", ".join(f"{f.source_column} {f.operator}" for f in resolved.resolved_filters)
        parts.append(f"lọc theo: {flts}")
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


def plan_question_with_ollama(
    client: OllamaRuntimeClient | BaseLLMProvider,
    *,
    model_name: str,
    question: str,
    bundle: dict[str, Any],
    history: list[dict[str, str]] | None = None,
    max_corrections: int = 1,
    allowed_field_codes: list[str] | set[str] | None = None,
    on_progress: Callable[[list[dict[str, Any]], dict[str, Any]], None] | None = None,
) -> AiAnalystQueryPlanDTO:
    """Sinh SemanticQueryIntent từ câu hỏi tiếng Việt qua Ollama, kèm tối đa 1 lượt tự sửa và trace realtime."""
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
    )
    total_fields = sum(len(t.get("fields") or []) for t in (bundle.get("tables") or []))
    hidden_count = max(0, total_fields - int(model_summary["total_visible_fields"]))
    sys_prompt = _build_system_prompt(model_summary)

    messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
    for item in (history or [])[-_MAX_HISTORY_TURNS:]:
        role = str(item.get("role") or "user").lower()
        if role not in ("user", "assistant"):
            role = "user"
        content = str(item.get("content") or "").strip()
        if content:
            messages.append({"role": role, "content": content[:1500]})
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
            "detail": f"Đang gửi {len(llm_input_preview):,} ký tự tới Ollama và chờ sinh SemanticQueryIntent JSON...",
        }
        trace_steps.append(running_step)
        if on_progress:
            on_progress(list(trace_steps), dict(trace_extra))

        t_call = time.perf_counter()
        try:
            if isinstance(client, BaseLLMProvider):
                raw_content, metrics_dict = client.chat_completion(
                    messages,
                    temperature=0.1,
                    max_tokens=4096,
                )
            else:
                chat_kwargs: dict[str, Any] = {
                    "model": model_name,
                    "messages": messages,
                    "format_schema": "json",
                    "options": {"temperature": 0.1, "num_predict": 400, "num_ctx": 4096},
                    "keep_alive": "10m",
                }
                if disable_think is not None:
                    chat_kwargs["think"] = disable_think
                resp = client.chat(**chat_kwargs)
                raw_content = resp.content
                metrics_obj = getattr(resp, "metrics", None)
                metrics_dict = metrics_obj.to_dict() if metrics_obj is not None and hasattr(metrics_obj, "to_dict") else {}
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
            if ptok or etok:
                tok_note = f" (prompt {ptok} tok, sinh {etok} tok)"

        try:
            parsed = _parse_ollama_json(raw_content)
            intent_raw = _sanitize_intent_dict(dict(parsed["intent"]), bundle, version_id)
            intent = SemanticQueryIntent.model_validate(intent_raw)
            resolved = resolve_semantic_plan(intent, bundle)
            chart_spec = _normalize_chart_spec(parsed.get("chart_spec"), intent, bundle, question=clean_question)
            summary = str(parsed.get("summary") or "").strip()[:4000]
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
            messages.append({"role": "assistant", "content": raw_content[:2000]})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"JSON vừa tạo bị lỗi kiểm chứng: {last_err.message}. "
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
