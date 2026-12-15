"""Service nghiệp vụ cho AI Report Analyst (Task 1003 & Task 1012)."""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.core.audit import write_audit_log
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.crypto import decrypt_secret
from app.core.time import utc_now_naive
from app.db.engine import get_recon_engine
from app.db.metadata import recon_data_source, recon_ocr_provider, recon_rpt_model, recon_rpt_model_ver
from app.engine.ai_analyst_export import export_ai_analyst_docx, export_ai_analyst_xlsx
from app.engine.ai_analyst_planner import (
    _strip_accents,
    explain_compiled_sql,
    plan_question_with_ollama,
    select_relevant_fields_for_question,
)
from app.engine.ocr_llm import BaseLLMProvider, build_llm_provider
from app.engine.ollama_client import DEFAULT_OLLAMA_BASE_URL, OllamaClientError, OllamaRuntimeClient
from app.engine.semantic_planner import resolve_semantic_plan
from app.engine.semantic_sql import compile_semantic_query
from app.engine.sql_dialect import quote_identifier
from app.engine.sql_guard import check_report_sql
from app.repo.ai_analyst_repo import (
    delete_session_row,
    delete_verified_query,
    get_message,
    get_model_field_cfg,
    get_session,
    insert_message,
    insert_session,
    list_messages_for_session,
    list_sessions_by_owner,
    list_verified_queries,
    touch_session,
    update_message_execution,
    update_message_retest,
    upsert_model_field_cfg,
    upsert_verified_query,
)
from app.schemas.ai_analyst import (
    AiAnalystAskDTO,
    AiAnalystChartSpecDTO,
    AiAnalystModelFieldCfgDTO,
    AiAnalystRetestDTO,
    AiAnalystSessionCreateDTO,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.semantic_query import SemanticQueryIntent
from app.services import service
from app.services.perm import is_admin, requires_menu
from app.services.semantic_query import (
    _open_semantic_source,
    execute_semantic_query_for_run,
    load_bundle_cached,
    open_semantic_export_stream,
)

_AI_ANALYST_OLLAMA_LOCK = threading.Lock()
_ACTIVE_JOB_LOCK = threading.Lock()
_ACTIVE_ASK_JOB_IDS: set[int] = set()
_LIVE_RESULT_LOCK = threading.Lock()
_LIVE_QUERY_RESULTS: OrderedDict[tuple[int, str], dict[str, Any]] = OrderedDict()
_SAMPLE_CACHE_LOCK = threading.Lock()
_SAMPLE_VALUES_CACHE: OrderedDict[tuple[int, int, str], tuple[float, list[str]]] = OrderedDict()
_SAMPLE_TTL_SEC = 600.0


def _normalize_question_key(question: str) -> str:
    clean = _strip_accents(question or "")
    tokens = [t for t in re.split(r"[^a-z0-9]+", clean) if t]
    return " ".join(tokens)[:500]


def sample_dimension_values(
    bundle: dict[str, Any],
    *,
    question: str = "",
    allowed_field_codes: list[str] | None = None,
    max_values: int = 15,
    timeout_sec: int = 3,
) -> dict[int, list[str]]:
    """Lấy mẫu tối đa `max_values` giá trị distinct của các cột STRING chọn lọc (cache LRU 10 phút)."""
    model = bundle.get("model") or {}
    ds_id = int(model.get("data_source_id") or 0)
    if ds_id <= 0:
        return {}

    cand_fields: list[dict[str, Any]] = []
    tbl_by_id: dict[int, dict[str, Any]] = {}
    for tbl in bundle.get("tables") or []:
        if tbl.get("is_visible") is False or tbl.get("is_hidden"):
            continue
        tbl_by_id[int(tbl["id"])] = tbl
        for f in tbl.get("fields") or []:
            if str(f.get("field_role") or "").upper() == "HIDDEN" or f.get("is_visible") is False:
                continue
            if str(f.get("data_type") or "").upper() != "STRING":
                continue
            if f.get("is_filterable") is False:
                continue
            cand_fields.append(
                {
                    "field_id": int(f["id"]),
                    "table_id": int(tbl["id"]),
                    "code": str(f.get("field_code") or ""),
                    "source_column": str(f.get("source_column") or ""),
                    "label": str(f.get("display_name") or ""),
                    "table": str(tbl.get("display_name") or tbl.get("alias") or ""),
                    "synonyms": str(f.get("ai_synonyms") or ""),
                }
            )
    if not cand_fields:
        return {}

    allowed_set = {str(c).strip() for c in (allowed_field_codes or []) if str(c).strip()}
    if allowed_set:
        cand_fields = [f for f in cand_fields if f["code"] in allowed_set]
    # Kể cả khi đã ghim field, chỉ lấy sample cho tối đa 8 cột liên quan nhất để không
    # truy vấn DISTINCT hàng loạt và không làm phình prompt.
    if question and len(cand_fields) > 8:
        cand_fields = select_relevant_fields_for_question(cand_fields, question, max_fields=8)
    else:
        cand_fields = cand_fields[:8]

    now_ts = time.monotonic()
    result: dict[int, list[str]] = {}
    to_query: list[dict[str, Any]] = []
    with _SAMPLE_CACHE_LOCK:
        for f in cand_fields:
            ckey = (ds_id, int(f["table_id"]), f["source_column"].upper())
            hit = _SAMPLE_VALUES_CACHE.get(ckey)
            if hit is not None and (now_ts - hit[0]) < _SAMPLE_TTL_SEC:
                _SAMPLE_VALUES_CACHE.move_to_end(ckey)
                if hit[1]:
                    result[int(f["field_id"])] = list(hit[1])
            else:
                to_query.append(f)

    if not to_query:
        return result

    try:
        eng = get_recon_engine()
        with eng.connect() as conn:
            ds_row = (
                conn.execute(
                    select(
                        recon_data_source.c.DB_TYPE,
                        recon_data_source.c.IS_ACTIVE,
                        recon_data_source.c.FILE_PATH,
                    ).where(recon_data_source.c.ID == ds_id)
                )
                .mappings()
                .first()
            )
        if ds_row is None or str(ds_row["IS_ACTIVE"] or "Y").upper() != "Y":
            return result
        db_type = str(ds_row["DB_TYPE"] or "SQLITE").upper()
        if db_type not in ("ORACLE", "SQLITE"):
            return result
        dialect: Any = "ORACLE" if db_type == "ORACLE" else "SQLITE"
        file_path = str(ds_row["FILE_PATH"]) if ds_row.get("FILE_PATH") else None

        with _open_semantic_source(ds_id, db_type, file_path, max(1, int(timeout_sec))) as raw_conn:
            for f in to_query:
                tbl = tbl_by_id.get(int(f["table_id"]))
                if tbl is None:
                    continue
                obj = quote_identifier(str(tbl["source_object"]), dialect)
                owner = str(tbl.get("source_owner") or "").strip()
                tbl_sql = f"{quote_identifier(owner, dialect)}.{obj}" if (dialect == "ORACLE" and owner) else obj
                col_sql = quote_identifier(str(f["source_column"]), dialect)
                if dialect == "ORACLE":
                    sql = f"SELECT DISTINCT {col_sql} FROM {tbl_sql} WHERE {col_sql} IS NOT NULL AND ROWNUM <= {int(max_values)}"
                else:
                    sql = (
                        f"SELECT DISTINCT {col_sql} FROM {tbl_sql} WHERE {col_sql} IS NOT NULL LIMIT {int(max_values)}"
                    )
                ok, _r, _d = check_report_sql(sql)
                if not ok:
                    continue
                vals: list[str] = []
                cur = raw_conn.cursor()
                try:
                    cur.execute(sql)
                    for row in cur.fetchmany(int(max_values)):
                        if row and row[0] is not None:
                            sval = str(row[0]).strip()
                            if sval and len(sval) <= 80:
                                vals.append(sval)
                except Exception:
                    vals = []
                finally:
                    try:
                        cur.close()
                    except Exception:
                        pass
                ckey = (ds_id, int(f["table_id"]), f["source_column"].upper())
                with _SAMPLE_CACHE_LOCK:
                    _SAMPLE_VALUES_CACHE[ckey] = (time.monotonic(), vals)
                    _SAMPLE_VALUES_CACHE.move_to_end(ckey)
                    while len(_SAMPLE_VALUES_CACHE) > 256:
                        _SAMPLE_VALUES_CACHE.popitem(last=False)
                if vals:
                    result[int(f["field_id"])] = vals
    except Exception:
        return result
    return result


def _build_zero_row_suggestion(
    intent: SemanticQueryIntent,
    sample_values_map: dict[int, list[str]],
    bundle: dict[str, Any],
) -> str | None:
    """Khi truy vấn 0 dòng và có filter giá trị gần giống sample_values, gợi ý giá trị hợp lệ (B2)."""
    if not sample_values_map:
        return None
    field_labels: dict[int, str] = {}
    for tbl in bundle.get("tables") or []:
        for f in tbl.get("fields") or []:
            field_labels[int(f["id"])] = str(f.get("display_name") or f.get("field_code") or f["id"])

    hints: list[str] = []
    for flt in intent.filters:
        if flt.operator not in ("=", "IN", "LIKE_PREFIX", "CONTAINS"):
            continue
        samples = sample_values_map.get(int(flt.field_id)) or []
        if not samples:
            continue
        raw_vals = flt.value if isinstance(flt.value, list) else [flt.value]
        for rv in raw_vals:
            if not isinstance(rv, str) or not rv.strip():
                continue
            rv_norm = _strip_accents(rv)
            if any(rv.strip().lower() == s.lower() for s in samples):
                continue
            close = [s for s in samples if rv_norm in _strip_accents(s) or _strip_accents(s) in rv_norm]
            if close:
                lbl = field_labels.get(int(flt.field_id), str(flt.field_id))
                hints.append(
                    f"Trường '{lbl}' không có '{rv}'; giá trị gần giống trong dữ liệu: {', '.join(close[:5])}."
                )
    return " ".join(hints) if hints else None


def _register_active_job(msg_id: int) -> None:
    with _ACTIVE_JOB_LOCK:
        _ACTIVE_ASK_JOB_IDS.add(int(msg_id))


def _unregister_active_job(msg_id: int) -> None:
    with _ACTIVE_JOB_LOCK:
        _ACTIVE_ASK_JOB_IDS.discard(int(msg_id))


def _is_active_job(msg_id: int) -> bool:
    with _ACTIVE_JOB_LOCK:
        return int(msg_id) in _ACTIVE_ASK_JOB_IDS


def _mark_orphaned_running_messages(eng: Any, msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Dọn các bản ghi RUNNING mồ côi do server khởi động lại hoặc dừng đột ngột trước đó."""
    stale_ids = [
        int(m["ID"])
        for m in msgs
        if str(m.get("ROLE") or "") == "ASSISTANT"
        and str(m.get("STATUS") or "") == "RUNNING"
        and not _is_active_job(int(m["ID"]))
    ]
    if not stale_ids:
        return msgs
    msg_by_id = {int(m["ID"]): m for m in msgs}
    with eng.begin() as conn:
        for mid in stale_ids:
            row = msg_by_id.get(mid)
            if row is None:
                continue
            try:
                trace = json.loads(str(row.get("TRACE_JSON") or "{}"))
                if not isinstance(trace, dict):
                    trace = {}
            except Exception:
                trace = {}
            steps = list(trace.get("steps") or [])
            clean_steps: list[dict[str, Any]] = []
            for st in steps:
                s = dict(st)
                if str(s.get("status") or "").upper() == "RUNNING":
                    s["status"] = "ERROR"
                    s["detail"] = (
                        "Tác vụ xử lý bị gián đoạn (server khởi động lại hoặc dừng giữa chừng). Vui lòng gửi lại câu hỏi."
                    )
                clean_steps.append(s)
            trace["steps"] = clean_steps
            update_message_execution(
                conn,
                mid,
                content="Truy vấn trước đó bị gián đoạn trước khi hoàn tất.",
                trace_json=json.dumps(trace, ensure_ascii=False, default=str),
                status="ERROR",
                error_code=ErrorCode.INTERNAL_ERROR,
                error_message="Tác vụ xử lý trước đó bị gián đoạn trước khi hoàn tất. Vui lòng gửi lại câu hỏi.",
            )
    with eng.connect() as conn:
        if msgs:
            return list_messages_for_session(conn, int(msgs[0]["SESSION_ID"]))
    return msgs


def _cache_live_query_result(msg_id: int, username: str, qdata: dict[str, Any]) -> None:
    key = (int(msg_id), str(username or ""))
    with _LIVE_RESULT_LOCK:
        _LIVE_QUERY_RESULTS[key] = qdata
        _LIVE_QUERY_RESULTS.move_to_end(key)
        while len(_LIVE_QUERY_RESULTS) > 100:
            _LIVE_QUERY_RESULTS.popitem(last=False)


def get_cached_query_result(msg_id: int, username: str = "") -> dict[str, Any] | None:
    with _LIVE_RESULT_LOCK:
        return _LIVE_QUERY_RESULTS.get((int(msg_id), str(username or "")))


def _check_session_owner(ctx: Ctx, sess: dict[str, Any] | None) -> dict[str, Any]:
    if sess is None:
        raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy phiên hỏi đáp AI.")
    if not is_admin(ctx) and str(sess.get("CREATED_BY") or "") != ctx.username:
        raise ServiceError(ErrorCode.FORBIDDEN, "Bạn không có quyền truy cập phiên hỏi đáp này.")
    return sess


DEFAULT_AI_ANALYST_TIMEOUT_SEC = 300


def resolve_ollama_runtime_config(timeout_override: int | None = None) -> dict[str, Any]:
    """Đọc cấu hình Ollama từ UI override -> RECON_OCR_PROVIDER (OLLAMA_LOCAL) -> env -> mặc định 300s."""
    import os

    settings = get_settings()
    base_url = (
        os.environ.get("OLLAMA_BASE_URL") or getattr(settings, "OLLAMA_BASE_URL", None) or DEFAULT_OLLAMA_BASE_URL
    )
    env_timeout = os.environ.get("OLLAMA_TIMEOUT_SEC")
    timeout_sec = int(env_timeout) if env_timeout and env_timeout.isdigit() else DEFAULT_AI_ANALYST_TIMEOUT_SEC
    allow_private_net = False
    local_privacy_mode = True

    try:
        eng = get_recon_engine()
        with eng.connect() as conn:
            prov = (
                conn.execute(
                    select(recon_ocr_provider)
                    .where(
                        recon_ocr_provider.c.PROVIDER_TYPE == "OLLAMA_LOCAL",
                        recon_ocr_provider.c.IS_ACTIVE == "Y",
                    )
                    .order_by(recon_ocr_provider.c.ID.asc())
                )
                .mappings()
                .first()
            )
            if prov is not None:
                if not os.environ.get("OLLAMA_BASE_URL") and prov.get("BASE_URL"):
                    base_url = str(prov["BASE_URL"])
                if not env_timeout and prov.get("TIMEOUT_SEC"):
                    timeout_sec = max(DEFAULT_AI_ANALYST_TIMEOUT_SEC, int(prov["TIMEOUT_SEC"]))
                raw_extra = prov.get("EXTRA_CONFIG_JSON")
                if raw_extra:
                    extra = json.loads(str(raw_extra)) if isinstance(raw_extra, str) else dict(raw_extra)
                    if "allow_private_net" in extra:
                        allow_private_net = bool(extra["allow_private_net"])
                    if "local_privacy_mode" in extra:
                        local_privacy_mode = bool(extra["local_privacy_mode"])
    except Exception:
        pass

    if timeout_override is not None:
        timeout_sec = max(15, min(1800, int(timeout_override)))

    return {
        "base_url": str(base_url),
        "timeout_sec": int(timeout_sec),
        "allow_private_net": allow_private_net,
        "local_privacy_mode": local_privacy_mode,
    }


def _default_ollama_client(timeout_override: int | None = None) -> OllamaRuntimeClient:
    cfg = resolve_ollama_runtime_config(timeout_override=timeout_override)
    return OllamaRuntimeClient(
        base_url=str(cfg["base_url"]),
        timeout_sec=int(cfg["timeout_sec"]),
        allow_private_net=bool(cfg["allow_private_net"]),
        local_privacy_mode=bool(cfg["local_privacy_mode"]),
    )


def _instantiate_provider_row(
    prov: dict[str, Any],
    *,
    timeout_override: int | None = None,
) -> tuple[BaseLLMProvider, str, bool]:
    api_key = decrypt_secret(str(prov["API_KEY_ENC"])) if prov.get("API_KEY_ENC") else None
    headers: dict[str, str] | None = None
    if prov.get("HEADERS_ENC"):
        raw_hdr = decrypt_secret(str(prov["HEADERS_ENC"]))
        headers = json.loads(raw_hdr) if raw_hdr else None
    extra_cfg: dict[str, Any] = {}
    if prov.get("EXTRA_CONFIG_JSON"):
        raw_ex = prov["EXTRA_CONFIG_JSON"]
        extra_cfg = json.loads(str(raw_ex)) if isinstance(raw_ex, str) else dict(raw_ex)

    ptype = str(prov["PROVIDER_TYPE"] or "OPENAI_COMPATIBLE").upper()
    default_t = int(prov.get("TIMEOUT_SEC") or DEFAULT_AI_ANALYST_TIMEOUT_SEC)
    eff_timeout = max(15, min(1800, int(timeout_override))) if timeout_override is not None else max(30, default_t)
    provider = build_llm_provider(
        {
            "id": int(prov["ID"]),
            "code": str(prov["CODE"]),
            "name": str(prov["NAME"]),
            "provider_type": ptype,
            "base_url": str(prov.get("BASE_URL") or ""),
            "model_name": str(prov.get("MODEL_NAME") or ""),
            "exec_mode": str(prov.get("EXEC_MODE") or "TEXT_ONLY"),
            "timeout_sec": eff_timeout,
            "allow_private_net": str(prov.get("ALLOW_PRIVATE_NET") or "N") == "Y",
            "extra_config": extra_cfg,
        },
        api_key=api_key,
        headers=headers,
    )
    display_name = f"{prov['NAME']} · {prov.get('MODEL_NAME') or ptype}"
    return provider, display_name, (ptype == "OLLAMA_LOCAL")


def _build_llm_client_with_fallback(
    selection: str,
    *,
    timeout_override: int | None = None,
) -> tuple[OllamaRuntimeClient | BaseLLMProvider, str, bool, tuple[BaseLLMProvider, str, bool] | None]:
    """Khởi tạo client LLM chính và tùy chọn fallback provider nếu có cấu hình FALLBACK_PROVIDER_ID."""
    sel = (selection or "").strip()
    if not sel.startswith("provider:"):
        return _default_ollama_client(timeout_override=timeout_override), (sel or "qwen2.5:7b"), True, None

    try:
        prov_id = int(sel.split(":", 1)[1])
    except (TypeError, ValueError) as exc:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Mã nhà cung cấp LLM không hợp lệ: {sel}") from exc

    eng = get_recon_engine()
    with eng.connect() as conn:
        prov = (
            conn.execute(
                select(recon_ocr_provider).where(
                    recon_ocr_provider.c.ID == prov_id,
                    recon_ocr_provider.c.IS_ACTIVE == "Y",
                )
            )
            .mappings()
            .first()
        )
        if prov is None:
            raise ServiceError(
                ErrorCode.NOT_FOUND,
                "Nhà cung cấp LLM đã chọn không tồn tại hoặc đang bị vô hiệu hóa.",
            )
        fallback_tuple: tuple[BaseLLMProvider, str, bool] | None = None
        fb_id = prov.get("FALLBACK_PROVIDER_ID")
        if fb_id is not None and int(fb_id) != prov_id:
            fb_row = (
                conn.execute(
                    select(recon_ocr_provider).where(
                        recon_ocr_provider.c.ID == int(fb_id),
                        recon_ocr_provider.c.IS_ACTIVE == "Y",
                    )
                )
                .mappings()
                .first()
            )
            if fb_row is not None:
                fallback_tuple = _instantiate_provider_row(dict(fb_row), timeout_override=timeout_override)

    primary_client, display_name, needs_lock = _instantiate_provider_row(dict(prov), timeout_override=timeout_override)
    return primary_client, display_name, needs_lock, fallback_tuple


def _build_llm_client_for_selection(
    selection: str,
    *,
    timeout_override: int | None = None,
) -> tuple[OllamaRuntimeClient | BaseLLMProvider, str, bool]:
    """Khởi tạo client LLM từ lựa chọn `provider:<id>` (RECON_OCR_PROVIDER) hoặc tên model Ollama."""
    primary_client, display_name, needs_lock, _fb = _build_llm_client_with_fallback(
        selection, timeout_override=timeout_override
    )
    return primary_client, display_name, needs_lock


def _serialize_session(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["ID"]),
        "title": str(row["TITLE"]),
        "model_id": int(row["MODEL_ID"]),
        "model_version_id": int(row["MODEL_VERSION_ID"]),
        "ollama_model": str(row["OLLAMA_MODEL"]),
        "created_by": str(row["CREATED_BY"]),
        "msg_count": int(row.get("msg_count") or 0),
        "created_at": row["CREATED_AT"].isoformat() if row.get("CREATED_AT") else None,
        "updated_at": row["UPDATED_AT"].isoformat() if row.get("UPDATED_AT") else None,
    }


def _serialize_message(row: dict[str, Any]) -> dict[str, Any]:
    def _loads(raw: Any) -> Any:
        if not raw:
            return None
        try:
            return json.loads(str(raw))
        except Exception:
            return None

    return {
        "id": int(row["ID"]),
        "session_id": int(row["SESSION_ID"]),
        "role": str(row["ROLE"]),
        "content": str(row["CONTENT"]),
        "intent": _loads(row.get("INTENT_JSON")),
        "chart_spec": _loads(row.get("CHART_SPEC_JSON")),
        "compiled_sql": row.get("COMPILED_SQL"),
        "binds": _loads(row.get("BINDS_JSON")),
        "trace": _loads(row.get("TRACE_JSON")),
        "row_count": row.get("ROW_COUNT"),
        "duration_ms": row.get("DURATION_MS"),
        "status": str(row.get("STATUS") or "OK"),
        "error_code": row.get("ERROR_CODE"),
        "error_message": row.get("ERROR_MESSAGE"),
        "created_by": str(row["CREATED_BY"]),
        "created_at": row["CREATED_AT"].isoformat() if row.get("CREATED_AT") else None,
    }


def _enrich_column_labels(
    columns: list[dict[str, Any]],
    bundle: dict[str, Any],
    intent: SemanticQueryIntent,
) -> list[dict[str, Any]]:
    """Map tên cột kỹ thuật (output_alias) sang tên hiển thị tiếng Việt (display_name) từ Semantic Model."""
    field_by_id: dict[int, dict[str, Any]] = {}
    field_by_code: dict[str, dict[str, Any]] = {}
    for tbl in bundle.get("tables") or []:
        for f in tbl.get("fields") or []:
            field_by_id[int(f["id"])] = f
            for k in (f.get("field_code"), f.get("source_column")):
                if k:
                    field_by_code[str(k).upper()] = f
    measure_by_id: dict[int, dict[str, Any]] = {int(m["id"]): m for m in (bundle.get("measures") or [])}
    measure_by_code: dict[str, dict[str, Any]] = {
        str(m.get("code") or "").upper(): m for m in (bundle.get("measures") or []) if m.get("code")
    }

    alias_label_map: dict[str, str] = {}
    for d in intent.dimensions:
        f = field_by_id.get(int(d.field_id))
        if f is not None:
            disp = str(f.get("display_name") or f.get("field_code") or f.get("source_column") or "")
            if d.date_part:
                disp = f"{disp} ({d.date_part})"
            for k in (d.alias, f.get("field_code"), f.get("source_column")):
                if k:
                    alias_label_map[str(k).upper()] = disp
    for m in intent.measures:
        if m.measure_id and int(m.measure_id) in measure_by_id:
            m_obj = measure_by_id[int(m.measure_id)]
            disp = str(m_obj.get("name") or m_obj.get("code") or "")
            for k in (m.alias, m_obj.get("code")):
                if k:
                    alias_label_map[str(k).upper()] = disp
        elif m.field_id and int(m.field_id) in field_by_id:
            f = field_by_id[int(m.field_id)]
            base_disp = str(f.get("display_name") or f.get("field_code") or f.get("source_column") or "")
            if m.alias:
                agg_lbl = str(m.aggregation or "").upper()
                alias_label_map[str(m.alias).upper()] = f"{base_disp} ({agg_lbl})" if agg_lbl else base_disp
            else:
                for k in (f.get("field_code"), f.get("source_column")):
                    if k:
                        alias_label_map[str(k).upper()] = base_disp
    for c in intent.calculations:
        if c.calc_type == "PCT_OF_TOTAL":
            alias_label_map[c.alias.upper()] = "Tỉ trọng (%)"
        elif c.calc_type == "PERIOD_OVER_PERIOD":
            lbl_map = {
                "PCT_CHANGE": "Tăng trưởng kỳ trước (%)",
                "DIFF": "Chênh lệch kỳ trước",
                "PREVIOUS_VALUE": "Giá trị kỳ trước",
            }
            alias_label_map[c.alias.upper()] = lbl_map.get(c.output_metric, c.alias)

    enriched: list[dict[str, Any]] = []
    for col in columns:
        col_dict = dict(col)
        raw_name = str(col_dict.get("name") or col_dict.get("key") or "")
        up = raw_name.upper()
        if up in alias_label_map:
            col_dict["label"] = alias_label_map[up]
        elif up in measure_by_code:
            col_dict["label"] = str(measure_by_code[up].get("name") or raw_name)
        elif up in field_by_code:
            col_dict["label"] = str(field_by_code[up].get("display_name") or raw_name)
        enriched.append(col_dict)
    return enriched


_MATRIX_FETCH_ROWS = 1000
_MATRIX_DISPLAY_MAX_ROWS = 200
_MATRIX_DISPLAY_MAX_COLS = 36
_MATRIX_FALLBACK_WARNING = (
    "Không hiển thị được dạng Ma trận vì kết quả cần ít nhất 2 chiều (dimension) và 1 chỉ số; "
    "đã hiển thị dạng Bảng."
)

_MATRIX_IDENTIFIER_HINTS = (
    "invoice_no",
    "so_hoa_don",
    "so hoa don",
    "mst",
    "ma_so_thue",
    "ma so thue",
    "tax_code",
    "tax_id",
    "payer_code",
    "ma_nguoi_thanh_toan",
    "ma nguoi thanh toan",
    "ma_khach",
    "ma khach",
    "customer_code",
    "customer_name",
    "ten_khach",
    "ten khach",
    "ten_nguoi",
    "ten nguoi",
    "ptnr_lnm_name",
    "partner_name",
    "address",
    "dia_chi",
    "dia chi",
    "phone",
    "dien_thoai",
    "email",
    "cont_no",
    "so_container",
    "so container",
    "ma_chung_tu",
    "ma chung tu",
)
_MATRIX_CATEGORICAL_HINTS = (
    "don_vi",
    "don vi",
    "org_code",
    "org",
    "chi_nhanh",
    "chi nhanh",
    "branch",
    "trang_thai",
    "trang thai",
    "status",
    "loai",
    "type",
    "category",
    "kenh",
    "channel",
    "khu_vuc",
    "khu vuc",
    "region",
    "tinh",
    "province",
    "phuong_thuc",
    "phuong thuc",
    "method",
)
_MATRIX_DATE_HINTS = (
    "ngay",
    "thang",
    "quy",
    "nam",
    "date",
    "month",
    "quarter",
    "year",
)


def _choose_matrix_column_dimension(
    columns: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    intent: SemanticQueryIntent,
    *,
    keys: list[str],
    labels: list[str],
    value_count: int,
    unbounded: bool,
) -> tuple[int, str | None]:
    """Chọn chiều làm cột Ma trận theo số giá trị phân biệt và ngữ nghĩa chiều.

    Chiều ngày/tháng trong trần cột được ưu tiên như mẫu Report Studio
    (đơn vị làm hàng, ngày làm cột), tiếp theo là chiều phân loại ít giá trị
    như đơn vị/trạng thái. Chiều định danh như số hóa đơn, MST, tên khách
    hàng chỉ được chọn khi không còn lựa chọn nào khác.
    """
    candidates: list[dict[str, Any]] = []
    for idx, dim in enumerate(intent.dimensions):
        distinct = {(type(row.get(keys[idx])).__name__, str(row.get(keys[idx]))) for row in rows}
        text = _strip_accents(f"{keys[idx]} {labels[idx]} {dim.alias or ''}")
        dtype = str(columns[idx].get("data_type") or "").upper()
        text_tokens = {token for token in re.split(r"[^a-z0-9]+", text) if token}
        is_date = bool(dim.date_part) or dtype in ("DATE", "DATETIME") or bool(
            text_tokens.intersection(_MATRIX_DATE_HINTS)
        )
        is_identifier = any(hint in text for hint in _MATRIX_IDENTIFIER_HINTS)
        # Ngày hóa đơn là chiều thời gian hợp lệ, không phải định danh hóa đơn.
        if is_date and "invoice_date" in text:
            is_identifier = False
        is_categorical = any(hint in text for hint in _MATRIX_CATEGORICAL_HINTS)
        candidates.append(
            {
                "idx": idx,
                "distinct": len(distinct),
                "effective_cols": max(1, len(distinct)) * max(1, value_count),
                "is_date": is_date,
                "date_part": str(dim.date_part or ""),
                "is_identifier": is_identifier,
                "is_categorical": is_categorical,
            }
        )

    def _date_rank(candidate: dict[str, Any]) -> int:
        return {"MONTH": 0, "QUARTER": 0, "YEAR": 0, "DAY": 1}.get(str(candidate["date_part"]), 1)

    chosen: dict[str, Any] | None = None
    date_candidates = [
        c
        for c in candidates
        if c["is_date"]
        and not c["is_identifier"]
        and int(c["distinct"]) <= 31
        and int(c["effective_cols"]) <= _MATRIX_DISPLAY_MAX_COLS
    ]
    if date_candidates:
        chosen = min(
            date_candidates,
            key=lambda c: (_date_rank(c), int(c["effective_cols"]), int(c["idx"])),
        )
    if chosen is None:
        categorical_candidates = [
            c
            for c in candidates
            if c["is_categorical"]
            and not c["is_identifier"]
            and int(c["effective_cols"]) <= _MATRIX_DISPLAY_MAX_COLS
        ]
        if categorical_candidates:
            chosen = min(
                categorical_candidates,
                key=lambda c: (int(c["effective_cols"]), int(c["idx"])),
            )
    if chosen is None:
        other_candidates = [
            c
            for c in candidates
            if not c["is_identifier"] and int(c["effective_cols"]) <= _MATRIX_DISPLAY_MAX_COLS
        ]
        if other_candidates:
            chosen = min(
                other_candidates,
                key=lambda c: (int(c["effective_cols"]), int(c["idx"])),
            )
    if chosen is None:
        # Mọi chiều đều vượt trần hoặc là định danh: chọn ít xấu nhất và cảnh báo rõ.
        chosen = min(
            candidates,
            key=lambda c: (
                bool(c["is_identifier"]),
                int(c["effective_cols"]),
                int(c["distinct"]),
                int(c["idx"]),
            ),
        )

    warning: str | None = None
    if bool(chosen["is_identifier"]) or int(chosen["effective_cols"]) > _MATRIX_DISPLAY_MAX_COLS:
        label = labels[int(chosen["idx"])]
        if unbounded:
            warning = (
                f"Ma trận dùng chiều '{label}' làm cột với {int(chosen['distinct']):,} giá trị phân biệt; "
                "chiều này có thể làm bảng rất rộng, cân nhắc dùng dạng Bảng hoặc thu hẹp bộ lọc."
            )
        else:
            warning = (
                f"Ma trận dùng chiều '{label}' làm cột với {int(chosen['distinct']):,} giá trị phân biệt, "
                f"vượt giới hạn hiển thị {_MATRIX_DISPLAY_MAX_COLS} cột; "
                "cân nhắc dùng dạng Bảng hoặc thu hẹp bộ lọc."
            )
    return int(chosen["idx"]), warning


def build_ai_analyst_matrix_preview(
    columns: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    intent: SemanticQueryIntent,
    *,
    unbounded: bool = False,
) -> tuple[dict[str, Any] | None, str | None]:
    """Pivot kết quả AI Analyst như Matrix Report Studio theo chiều cột ít giá trị nhất.

    Tái sử dụng ``pivot_visual_rows`` với giới hạn hiển thị 200 hàng x 36 cột;
    ``unbounded=True`` cho export. Chiều ngày/tháng, đơn vị hoặc trạng thái ít
    giá trị được ưu tiên làm cột, các chiều còn lại gộp vào nhãn hàng và nhiều
    measure/calculation thành cột riêng để không làm mất hoặc cộng dồn sai số liệu.
    """
    dim_count = len(intent.dimensions)
    value_count = len(intent.measures) + len(intent.calculations)
    if dim_count < 2 or value_count < 1 or len(columns) < dim_count + value_count:
        return None, _MATRIX_FALLBACK_WARNING

    keys = [str(c.get("key") or c.get("name") or "") for c in columns]
    labels = [str(c.get("label") or c.get("display_name") or k) for c, k in zip(columns, keys, strict=False)]
    col_idx, orientation_warning = _choose_matrix_column_dimension(
        columns,
        rows,
        intent,
        keys=keys,
        labels=labels,
        value_count=value_count,
        unbounded=unbounded,
    )
    row_idx = [idx for idx in range(dim_count) if idx != col_idx]
    value_idx = list(range(dim_count, dim_count + value_count))

    def _cell_text(val: Any) -> str:
        return "—" if val is None or val == "" else str(val)

    transformed: list[dict[str, Any]] = []
    for row in rows:
        row_key = " · ".join(_cell_text(row.get(keys[i])) for i in row_idx)
        col_key = row.get(keys[col_idx])
        for vi in value_idx:
            out_col: Any = col_key
            if len(value_idx) > 1:
                out_col = f"{_cell_text(col_key)} · {labels[vi]}"
            transformed.append({"__row_key": row_key, "__col_key": out_col, "__value": row.get(keys[vi])})

    from app.services.report_studio import pivot_visual_rows

    pivot = pivot_visual_rows(
        {},
        [
            {"name": "__row_key", "well_role": "ROWS"},
            {"name": "__col_key", "well_role": "COLUMNS"},
            {"name": "__value", "well_role": "VALUES"},
        ],
        transformed,
        unbounded=unbounded,
        max_rows=_MATRIX_DISPLAY_MAX_ROWS,
        max_cols=_MATRIX_DISPLAY_MAX_COLS,
    )
    pivot["row_label"] = " · ".join(labels[i] for i in row_idx)
    pivot["col_label"] = labels[col_idx]
    pivot["value_label"] = " · ".join(labels[i] for i in value_idx)
    pivot["row_dimension_labels"] = [labels[i] for i in row_idx]
    pivot["col_dimension_label"] = labels[col_idx]
    pivot["orientation"] = (
        f"Hàng: {pivot['row_label']} · Cột: {labels[col_idx]} · Giá trị: {pivot['value_label']}"
    )
    warnings = [orientation_warning] if orientation_warning else []
    if not unbounded and pivot.get("truncated"):
        shown_rows = len(list(pivot.get("row_headers") or []))
        shown_cols = len(list(pivot.get("col_headers") or []))
        total_rows = int(pivot.get("total_row_headers") or shown_rows)
        total_cols = int(pivot.get("total_col_headers") or shown_cols)
        warnings.append(
            "Ma trận vượt giới hạn hiển thị "
            f"{_MATRIX_DISPLAY_MAX_ROWS} hàng × {_MATRIX_DISPLAY_MAX_COLS} cột: "
            f"chỉ hiển thị {shown_rows:,}/{total_rows:,} hàng và {shown_cols:,}/{total_cols:,} cột "
            f"(đã cắt {max(0, total_rows - shown_rows):,} hàng, {max(0, total_cols - shown_cols):,} cột). "
            "Thu hẹp bộ lọc hoặc dùng dạng Bảng để xem đủ dữ liệu."
        )
    return pivot, " ".join(warnings) if warnings else None


def _apply_matrix_preview(
    qdata: dict[str, Any],
    intent: SemanticQueryIntent,
    *,
    total_rows: int,
) -> str | None:
    """Gắn pivot vào qdata hiển thị; trả warning nếu phải fallback Bảng hoặc pivot chưa đủ nguồn."""
    rows = list(qdata.get("rows") or [])
    pivot, warning = build_ai_analyst_matrix_preview(list(qdata.get("columns") or []), rows, intent)
    if pivot is None:
        qdata.pop("pivot", None)
        return warning
    qdata["pivot"] = pivot
    qdata["truncated"] = bool(pivot.get("truncated"))
    qdata["matrix_source_rows"] = len(rows)
    qdata["rows"] = rows[:20]
    qdata["row_count"] = len(qdata["rows"])
    qdata["page"] = 1
    qdata["page_size"] = 20
    warnings = [warning] if warning else []
    if total_rows > len(rows):
        warnings.append(
            f"Ma trận được dựng từ {len(rows):,} dòng tổng hợp đầu tiên trong tổng {total_rows:,} dòng; "
            "thu hẹp bộ lọc để xem đủ dữ liệu."
        )
    return " ".join(warnings) if warnings else None


def _matrix_export_table(
    columns: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    intent: SemanticQueryIntent,
) -> tuple[dict[str, Any] | None, str | None]:
    """Biến kết quả phẳng thành bảng Ma trận để xuất Excel/Word không bị giới hạn hiển thị."""
    pivot, warning = build_ai_analyst_matrix_preview(columns, rows, intent, unbounded=True)
    if pivot is None:
        return None, warning
    col_headers = list(pivot.get("col_headers") or [])
    matrix_cols: list[dict[str, Any]] = [
        {"name": "__row_key", "label": str(pivot.get("row_label") or ""), "data_type": "STRING"}
    ]
    matrix_cols.extend(
        {"name": f"__col_{idx}", "label": "—" if h is None else str(h), "data_type": "NUMBER"}
        for idx, h in enumerate(col_headers)
    )
    matrix_rows = [
        {
            "__row_key": row_header,
            **{f"__col_{idx}": (cells[idx] if idx < len(cells) else None) for idx in range(len(col_headers))},
        }
        for row_header, cells in zip(
            list(pivot.get("row_headers") or []), list(pivot.get("cells") or []), strict=False
        )
    ]
    return {"columns": matrix_cols, "rows": matrix_rows}, None


def _compile_sql_preview(
    bundle: dict[str, Any], intent: SemanticQueryIntent, *, username: str
) -> tuple[str, dict[str, Any], str]:
    ds_info = bundle.get("data_source") or {}
    db_type = str(ds_info.get("db_type") or "SQLITE").upper()
    resolved = resolve_semantic_plan(intent, bundle)
    dialect: Any = "ORACLE" if db_type == "ORACLE" else "SQLITE"
    eff_limit = int(intent.limit or 10000)
    run_intent = intent.model_copy(update={"visual_type": "TABLE", "limit": eff_limit, "offset": 0})
    plan = compile_semantic_query(
        resolved,
        run_intent,
        username=username,
        dialect=dialect,
        # SQL preview phải phản ánh đúng limit của intent (mặc định 10.000);
        # không truyền export_max_rows vì compiler ưu tiên trần export và sẽ
        # biến SQL hiển thị thành LIMIT 100000 dù truy vấn thật không chạy như vậy.
        preview_max_rows=max(eff_limit, 10000),
    )
    explanation = explain_compiled_sql(resolved, run_intent, plan.sql, dict(plan.binds))
    return plan.sql, dict(plan.binds), explanation


@service
@requires_menu("ai_analyst")
def list_active_models_for_analyst(ctx: Ctx) -> list[dict[str, Any]]:
    """Lấy danh sách Semantic Model đang có phiên bản ACTIVE."""
    eng = get_recon_engine()
    with eng.connect() as conn:
        rows = (
            conn.execute(
                select(
                    recon_rpt_model.c.ID,
                    recon_rpt_model.c.CODE,
                    recon_rpt_model.c.NAME,
                    recon_rpt_model.c.ACTIVE_VERSION_ID,
                    recon_rpt_model_ver.c.VERSION_NO,
                )
                .join(
                    recon_rpt_model_ver,
                    recon_rpt_model_ver.c.ID == recon_rpt_model.c.ACTIVE_VERSION_ID,
                )
                .where(
                    recon_rpt_model.c.IS_ARCHIVED == "N",
                    recon_rpt_model.c.ACTIVE_VERSION_ID.is_not(None),
                    recon_rpt_model_ver.c.STATUS == "ACTIVE",
                )
                .order_by(recon_rpt_model.c.NAME.asc())
            )
            .mappings()
            .all()
        )
    return [
        {
            "model_id": int(r["ID"]),
            "code": str(r["CODE"]),
            "name": str(r["NAME"]),
            "active_version_id": int(r["ACTIVE_VERSION_ID"]),
            "version_no": int(r["VERSION_NO"]),
        }
        for r in rows
    ]


@service
@requires_menu("ai_analyst")
def list_ollama_models_for_analyst(
    ctx: Ctx,
    *,
    ollama_client: OllamaRuntimeClient | None = None,
) -> dict[str, Any]:
    """Lấy danh sách Multi-LLM từ RECON_OCR_PROVIDER (fallback sang Ollama Local /api/tags nếu chưa cấu hình)."""
    cfg = resolve_ollama_runtime_config()
    choices: list[dict[str, Any]] = []
    try:
        eng = get_recon_engine()
        with eng.connect() as conn:
            rows = (
                conn.execute(
                    select(
                        recon_ocr_provider.c.ID,
                        recon_ocr_provider.c.CODE,
                        recon_ocr_provider.c.NAME,
                        recon_ocr_provider.c.PROVIDER_TYPE,
                        recon_ocr_provider.c.MODEL_NAME,
                        recon_ocr_provider.c.TIMEOUT_SEC,
                        recon_ocr_provider.c.IS_DEFAULT,
                    )
                    .where(recon_ocr_provider.c.IS_ACTIVE == "Y")
                    .order_by(
                        recon_ocr_provider.c.IS_DEFAULT.desc(),
                        recon_ocr_provider.c.PRIORITY.asc(),
                        recon_ocr_provider.c.ID.asc(),
                    )
                )
                .mappings()
                .all()
            )
        type_short = {
            "OLLAMA_LOCAL": "Ollama",
            "OPENAI_COMPATIBLE": "OpenAI",
            "GEMINI": "Gemini",
            "ANTHROPIC": "Claude",
        }
        for r in rows:
            ptype = str(r["PROVIDER_TYPE"] or "OPENAI_COMPATIBLE").upper()
            mname = str(r.get("MODEL_NAME") or "").strip() or str(r.get("CODE") or "")
            choices.append(
                {
                    "value": f"provider:{int(r['ID'])}",
                    "label": f"[{type_short.get(ptype, ptype)}] {r['NAME']} · {mname}",
                    "provider_type": ptype,
                    "is_default": str(r.get("IS_DEFAULT") or "N") == "Y",
                    "timeout_sec": int(r.get("TIMEOUT_SEC") or cfg["timeout_sec"]),
                }
            )
    except Exception:
        choices = []

    client = ollama_client or _default_ollama_client()
    tags_names: list[str] = []
    ollama_online = False
    warning: str | None = None
    try:
        tags = client.list_installed_models()
        tags_names = [m.name for m in tags]
        ollama_online = True
    except OllamaClientError as exc:
        warning = exc.message

    if not choices and tags_names:
        choices = [
            {
                "value": m,
                "label": f"[Ollama] {m}",
                "provider_type": "OLLAMA_LOCAL",
                "is_default": idx == 0,
                "timeout_sec": cfg["timeout_sec"],
            }
            for idx, m in enumerate(tags_names)
        ]

    has_remote_provider = any(c.get("provider_type") != "OLLAMA_LOCAL" for c in choices)
    return {
        "online": ollama_online or has_remote_provider or bool(choices),
        "ollama_online": ollama_online,
        "models": tags_names,
        "choices": choices,
        "timeout_sec": cfg["timeout_sec"],
        "warning": None if (ollama_online or choices) else warning,
    }


@service
@requires_menu("ai_analyst")
def list_sessions(ctx: Ctx) -> list[dict[str, Any]]:
    eng = get_recon_engine()
    owner = None if is_admin(ctx) else ctx.username
    with eng.connect() as conn:
        rows = list_sessions_by_owner(conn, owner)
    return [_serialize_session(r) for r in rows]


@service
@requires_menu("ai_analyst")
def create_session(ctx: Ctx, payload: AiAnalystSessionCreateDTO | dict[str, Any]) -> dict[str, Any]:
    dto = (
        payload if isinstance(payload, AiAnalystSessionCreateDTO) else AiAnalystSessionCreateDTO.model_validate(payload)
    )
    eng = get_recon_engine()
    now = utc_now_naive()
    with eng.begin() as conn:
        bundle = load_bundle_cached(conn, dto.model_version_id)
        if str((bundle.get("version") or {}).get("status") or "").upper() != "ACTIVE":
            raise ServiceError(ErrorCode.MODEL_VERSION_LOCKED, "Chỉ chọn được Semantic Model ở trạng thái ACTIVE.")
        base_title = (dto.title or "").strip()[:120] or "Phiên hỏi đáp mới"
        existing_titles = {str(r["TITLE"]) for r in list_sessions_by_owner(conn, ctx.username, limit=200)}
        unique_title = base_title
        if unique_title in existing_titles:
            seq = 2
            while f"{base_title[:110]} #{seq}" in existing_titles:
                seq += 1
            unique_title = f"{base_title[:110]} #{seq}"
        sess_id = insert_session(
            conn,
            title=unique_title,
            model_id=dto.model_id,
            model_version_id=dto.model_version_id,
            ollama_model=dto.ollama_model,
            created_by=ctx.username,
            now=now,
        )
        sess = get_session(conn, sess_id)
    assert sess is not None
    return _serialize_session(sess)


@service
@requires_menu("ai_analyst")
def get_session_detail(ctx: Ctx, session_id: int) -> dict[str, Any]:
    eng = get_recon_engine()
    with eng.connect() as conn:
        sess = _check_session_owner(ctx, get_session(conn, session_id))
        msgs = list_messages_for_session(conn, session_id)
    msgs = _mark_orphaned_running_messages(eng, msgs)
    return {
        "session": _serialize_session(sess),
        "messages": [_serialize_message(m) for m in msgs],
    }


@service
@requires_menu("ai_analyst")
def get_running_message_progress(ctx: Ctx, msg_id: int) -> dict[str, Any]:
    """Đọc nhanh trạng thái + trace của đúng 1 message đang chạy (không tải lại toàn bộ lịch sử phiên)."""
    eng = get_recon_engine()
    with eng.connect() as conn:
        msg = get_message(conn, msg_id)
        if msg is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy tiến trình xử lý AI.")
        _check_session_owner(ctx, get_session(conn, int(msg["SESSION_ID"])))
    cleaned = _mark_orphaned_running_messages(eng, [msg])
    return _serialize_message(cleaned[0])


@service
@requires_menu("ai_analyst")
def delete_session(ctx: Ctx, session_id: int) -> dict[str, Any]:
    eng = get_recon_engine()
    with eng.begin() as conn:
        sess = _check_session_owner(ctx, get_session(conn, session_id))
        delete_session_row(conn, int(sess["ID"]))
        write_audit_log(
            conn,
            entity="AI_ANALYST_SESSION",
            entity_id=str(session_id),
            action="AI_ANALYST_DELETE_SESSION",
            actor=ctx.username,
            new_data={"title": str(sess["TITLE"])},
        )
    return {"deleted_id": int(session_id)}


@service
@requires_menu("ai_analyst")
def verify_analyst_message_query(ctx: Ctx, msg_id: int) -> dict[str, Any]:
    """Lưu truy vấn của message assistant thành Verified Query cho Semantic Model (B4)."""
    eng = get_recon_engine()
    now = utc_now_naive()
    with eng.begin() as conn:
        msg = get_message(conn, msg_id)
        if msg is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy tin nhắn cần lưu mẫu.")
        sess = _check_session_owner(ctx, get_session(conn, int(msg["SESSION_ID"])))
        if not msg.get("INTENT_JSON"):
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Tin nhắn này chưa có truy vấn để lưu làm mẫu kiểm chứng.")
        question_text = str(sess["TITLE"])
        msgs = list_messages_for_session(conn, int(sess["ID"]))
        for idx, m in enumerate(msgs):
            if int(m["ID"]) == int(msg_id) and idx > 0 and str(msgs[idx - 1]["ROLE"]) == "USER":
                question_text = str(msgs[idx - 1]["CONTENT"])
                break
        vq_id = upsert_verified_query(
            conn,
            model_id=int(sess["MODEL_ID"]),
            question_pattern=question_text,
            normalized_key=_normalize_question_key(question_text),
            intent_json=str(msg["INTENT_JSON"]),
            chart_spec_json=str(msg["CHART_SPEC_JSON"]) if msg.get("CHART_SPEC_JSON") else None,
            actor=ctx.username,
            now=now,
        )
    return {"verified_query_id": vq_id, "question_pattern": question_text}


@service
@requires_menu("ai_analyst")
def list_model_verified_queries(ctx: Ctx, model_id: int) -> list[dict[str, Any]]:
    _ = ctx
    eng = get_recon_engine()
    with eng.connect() as conn:
        rows = list_verified_queries(conn, int(model_id), active_only=True, limit=50)
    return [
        {
            "id": int(r["ID"]),
            "model_id": int(r["MODEL_ID"]),
            "question_pattern": str(r["QUESTION_PATTERN"]),
            "intent_json": str(r["INTENT_JSON"]),
            "chart_spec_json": r.get("CHART_SPEC_JSON"),
            "use_count": int(r.get("USE_COUNT") or 1),
            "created_by": str(r["CREATED_BY"]),
        }
        for r in rows
    ]


@service
@requires_menu("ai_analyst")
def remove_verified_query(ctx: Ctx, vq_id: int) -> dict[str, Any]:
    _ = ctx
    eng = get_recon_engine()
    with eng.begin() as conn:
        delete_verified_query(conn, int(vq_id))
    return {"deleted_id": int(vq_id)}


def _run_planner_with_optional_fallback(
    client: OllamaRuntimeClient | BaseLLMProvider,
    fallback: tuple[BaseLLMProvider, str, bool] | None,
    *,
    model_name: str,
    question: str,
    bundle: dict[str, Any],
    history_ctx: list[dict[str, str]],
    previous_intent: dict[str, Any] | None,
    allowed_field_codes: list[str] | None,
    sample_values_map: dict[int, list[str]] | None,
    verified_queries: list[dict[str, Any]] | None,
    needs_cpu_lock: bool,
    on_progress: Any,
) -> tuple[Any, str]:
    def _invoke(c: Any, m: str, lock: bool) -> Any:
        if lock:
            with _AI_ANALYST_OLLAMA_LOCK:
                return plan_question_with_ollama(
                    c,
                    model_name=m,
                    question=question,
                    bundle=bundle,
                    history=history_ctx,
                    previous_intent=previous_intent,
                    allowed_field_codes=allowed_field_codes,
                    sample_values_map=sample_values_map,
                    verified_queries=verified_queries,
                    on_progress=on_progress,
                )
        return plan_question_with_ollama(
            c,
            model_name=m,
            question=question,
            bundle=bundle,
            history=history_ctx,
            previous_intent=previous_intent,
            allowed_field_codes=allowed_field_codes,
            sample_values_map=sample_values_map,
            verified_queries=verified_queries,
            on_progress=on_progress,
        )

    try:
        return _invoke(client, model_name, needs_cpu_lock), model_name
    except ServiceError as exc:
        if fallback is None or exc.code not in (
            ErrorCode.OCR_PROVIDER_CALL_FAILED,  # gồm HTTP 429 từ provider
            ErrorCode.OCR_OLLAMA_UNREACHABLE,  # gồm timeout/không kết nối được
        ):
            raise
        fb_client, fb_name, fb_lock = fallback
        plan_fb = _invoke(fb_client, fb_name, fb_lock)
        fb_steps = [
            {
                "step": 0,
                "key": "fallback_provider",
                "title": f"Chuyển sang nhà cung cấp dự phòng ({fb_name})",
                "status": "OK",
                "duration_ms": 0,
                "detail": f"Nhà cung cấp chính gặp lỗi ({exc.message}); tự động chuyển sang {fb_name}.",
            },
            *plan_fb.trace_steps,
        ]
        for idx, st in enumerate(fb_steps, start=1):
            st["step"] = idx
        plan_fb.trace_steps = fb_steps
        return plan_fb, fb_name


def _execute_ask_pipeline(
    ctx: Ctx,
    *,
    session_id: int,
    question: str,
    ollama_model: str,
    timeout_sec: int | None,
    bundle: dict[str, Any],
    history_ctx: list[dict[str, str]],
    previous_intent: dict[str, Any] | None = None,
    allowed_field_codes: list[str] | None,
    sample_values_map: dict[int, list[str]] | None = None,
    verified_queries: list[dict[str, Any]] | None = None,
    asst_msg_id: int,
    started_at_ms: int,
    client: OllamaRuntimeClient | BaseLLMProvider,
    needs_cpu_lock: bool = True,
    fallback_client: tuple[BaseLLMProvider, str, bool] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], int]:
    """Thực thi trọn pipeline AI Analyst và cập nhật từng bước realtime vào RECON_AI_ANALYST_MSG."""
    _ = timeout_sec
    eng = get_recon_engine()
    started = time.perf_counter()
    trace_steps: list[dict[str, Any]] = []
    trace_extra: dict[str, Any] = {}
    sql_explanation = ""

    def _save_progress(
        steps: list[dict[str, Any]],
        extra: dict[str, Any],
        *,
        compiled_sql: str | None = None,
        binds: dict[str, Any] | None = None,
    ) -> None:
        nonlocal trace_steps, trace_extra
        trace_steps = list(steps)
        trace_extra = dict(extra)
        payload = {
            "started_at_ms": started_at_ms,
            "steps": trace_steps,
            "sql_explanation": sql_explanation,
            **trace_extra,
        }
        with eng.begin() as conn:
            update_message_execution(
                conn,
                asst_msg_id,
                compiled_sql=compiled_sql,
                binds_json=json.dumps(binds, ensure_ascii=False, default=str) if binds is not None else None,
                trace_json=json.dumps(payload, ensure_ascii=False, default=str),
                duration_ms=int((time.perf_counter() - started) * 1000),
            )

    _register_active_job(asst_msg_id)
    active_model_label = ollama_model
    try:
        plan_dto, active_model_label = _run_planner_with_optional_fallback(
            client,
            fallback_client,
            model_name=ollama_model,
            question=question,
            bundle=bundle,
            history_ctx=history_ctx,
            previous_intent=previous_intent,
            allowed_field_codes=allowed_field_codes,
            sample_values_map=sample_values_map,
            verified_queries=verified_queries,
            needs_cpu_lock=needs_cpu_lock,
            on_progress=lambda st, ex: _save_progress(st, ex),
        )
        trace_steps = list(plan_dto.trace_steps)
        trace_extra = {
            "llm_model": active_model_label,
            "llm_input_chars": len(plan_dto.llm_input_preview),
            "llm_input_preview": plan_dto.llm_input_preview,
            "llm_raw_output": plan_dto.llm_raw_output,
            "llm_metrics": plan_dto.llm_metrics,
            "warnings": list(plan_dto.warnings),
            "intent_status": plan_dto.intent_status,
        }

        if plan_dto.intent_status in ("CLARIFY", "UNSUPPORTED"):
            duration_ms = int((time.perf_counter() - started) * 1000)
            msg_txt = plan_dto.clarify_message or plan_dto.summary
            trace_payload = {
                "started_at_ms": started_at_ms,
                "steps": trace_steps,
                "sql_explanation": "",
                "attempts": plan_dto.attempts,
                **trace_extra,
            }
            with eng.begin() as conn:
                update_message_execution(
                    conn,
                    asst_msg_id,
                    content=msg_txt,
                    trace_json=json.dumps(trace_payload, ensure_ascii=False, default=str),
                    row_count=0,
                    duration_ms=duration_ms,
                    status="OK",
                )
                asst_row = get_message(conn, asst_msg_id)
            assert asst_row is not None
            return (
                _serialize_message(asst_row),
                {"columns": [], "rows": [], "row_count": 0, "total": 0},
                plan_dto.attempts,
            )

        intent = SemanticQueryIntent.model_validate(plan_dto.intent)
        t_comp = time.perf_counter()
        compiled_sql, binds, sql_explanation = _compile_sql_preview(bundle, intent, username=ctx.username)
        trace_steps.append(
            {
                "step": len(trace_steps) + 1,
                "key": "semantic_sql_compile",
                "title": "Biên dịch SQL an toàn & SQL Guard",
                "status": "OK",
                "duration_ms": int((time.perf_counter() - t_comp) * 1000),
                "detail": sql_explanation,
            }
        )
        trace_steps.append(
            {
                "step": len(trace_steps) + 1,
                "key": "db_execute",
                "title": "Thực thi truy vấn SQL trên Data Source",
                "status": "RUNNING",
                "started_at_ms": int(time.time() * 1000),
                "duration_ms": 0,
                "detail": "Đang chạy câu SELECT an toàn và tổng hợp dữ liệu...",
            }
        )
        _save_progress(trace_steps, trace_extra, compiled_sql=compiled_sql, binds=binds)

        t_exec = time.perf_counter()
        version_id = int((bundle.get("version") or {}).get("id") or 0)
        page_size = 20
        wants_matrix = plan_dto.chart_spec.chart_type == "matrix" or intent.visual_type == "MATRIX"
        exec_res = execute_semantic_query_for_run(
            ctx,
            version_id,
            intent,
            page=1,
            page_size=_MATRIX_FETCH_ROWS if wants_matrix else page_size,
        )
        if not exec_res.ok or not isinstance(exec_res.data, dict):
            raise ServiceError(exec_res.code or ErrorCode.INTERNAL_ERROR, exec_res.message or "Lỗi chạy truy vấn.")
        qdata = dict(exec_res.data)
        qdata["columns"] = _enrich_column_labels(list(qdata.get("columns") or []), bundle, intent)
        raw_total = qdata.get("total")
        total_rows = int(raw_total if raw_total is not None else (qdata.get("row_count") or 0))
        if wants_matrix:
            matrix_warning = _apply_matrix_preview(qdata, intent, total_rows=total_rows)
            if qdata.get("pivot"):
                plan_dto.chart_spec.chart_type = "matrix"
            else:
                plan_dto.chart_spec.chart_type = "table"
            if matrix_warning:
                trace_extra["warnings"] = [*list(trace_extra.get("warnings") or []), matrix_warning]
        exec_ms = int((time.perf_counter() - t_exec) * 1000)
        trace_steps[-1] = {
            "step": len(trace_steps),
            "key": "db_execute",
            "title": "Thực thi truy vấn SQL trên Data Source",
            "status": "OK",
            "duration_ms": exec_ms,
            "detail": f"Chạy SQL thành công trong {exec_ms / 1000:.2f}s, tổng {total_rows:,} dòng (trang 1: {len(qdata.get('rows') or [])} dòng).",
        }
        summary_text = plan_dto.summary or "Đã thực thi truy vấn dữ liệu thành công."
        if total_rows == 0:
            zero_hint = _build_zero_row_suggestion(intent, sample_values_map or {}, bundle)
            if zero_hint:
                summary_text = f"{summary_text}\nGợi ý: {zero_hint}"
                trace_extra["warnings"] = [*list(trace_extra.get("warnings") or []), zero_hint]

        duration_ms = int((time.perf_counter() - started) * 1000)
        preview_snapshot = {
            "columns": list(qdata.get("columns") or []),
            "rows": list(qdata.get("rows") or [])[:page_size],
            "row_count": len(qdata.get("rows") or []),
            "total": total_rows,
            "page": 1,
            "page_size": page_size,
            **({"pivot": qdata["pivot"], "truncated": bool(qdata.get("truncated"))} if qdata.get("pivot") else {}),
        }
        trace_payload = {
            "started_at_ms": started_at_ms,
            "steps": trace_steps,
            "sql_explanation": sql_explanation,
            "attempts": plan_dto.attempts,
            "preview_data": preview_snapshot,
            **trace_extra,
        }
        with eng.begin() as conn:
            update_message_execution(
                conn,
                asst_msg_id,
                content=summary_text,
                intent_json=json.dumps(plan_dto.intent, ensure_ascii=False),
                chart_spec_json=json.dumps(plan_dto.chart_spec.model_dump(mode="json"), ensure_ascii=False),
                compiled_sql=compiled_sql,
                binds_json=json.dumps(binds, ensure_ascii=False, default=str),
                trace_json=json.dumps(trace_payload, ensure_ascii=False, default=str),
                row_count=total_rows,
                duration_ms=duration_ms,
                status="OK",
            )
            asst_row = get_message(conn, asst_msg_id)
        assert asst_row is not None
        _cache_live_query_result(asst_msg_id, ctx.username, qdata)
        from app.services.ops_incident import sync_ai_run_event

        sync_ai_run_event(
            user_name=ctx.username,
            question=question,
            answer=summary_text,
            duration_ms=duration_ms,
            ai_msg_id=asst_msg_id,
            trace_payload=trace_payload,
            compiled_sql=compiled_sql,
            status="OK",
        )
        return _serialize_message(asst_row), qdata, plan_dto.attempts
    except ServiceError as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        err_steps = list(exc.details.get("trace_steps") or trace_steps)
        if err_steps and str(err_steps[-1].get("status") or "") == "RUNNING":
            err_steps[-1] = {**err_steps[-1], "status": "ERROR", "detail": exc.message}
        err_extra = {
            "llm_model": active_model_label,
            "llm_input_chars": exc.details.get("llm_input_chars", trace_extra.get("llm_input_chars", 0)),
            "llm_input_preview": exc.details.get("llm_input_preview", trace_extra.get("llm_input_preview", "")),
            "llm_raw_output": exc.details.get("llm_raw_output", trace_extra.get("llm_raw_output", "")),
            "llm_metrics": exc.details.get("llm_metrics", trace_extra.get("llm_metrics", {})),
        }
        trace_payload = {
            "started_at_ms": started_at_ms,
            "steps": err_steps,
            "sql_explanation": sql_explanation,
            **err_extra,
        }
        with eng.begin() as conn:
            update_message_execution(
                conn,
                asst_msg_id,
                content=f"Không thể hoàn tất truy vấn: {exc.message}",
                trace_json=json.dumps(trace_payload, ensure_ascii=False, default=str),
                duration_ms=duration_ms,
                status="ERROR",
                error_code=exc.code,
                error_message=exc.message[:500],
            )
            asst_row = get_message(conn, asst_msg_id)
        from app.services.ops_incident import sync_ai_run_event

        sync_ai_run_event(
            user_name=ctx.username,
            question=question,
            answer=None,
            duration_ms=duration_ms,
            ai_msg_id=asst_msg_id,
            trace_payload=trace_payload,
            compiled_sql=None,
            status="ERROR",
            error_code=str(exc.code),
            error_message=exc.message[:500],
        )
        raise ServiceError(
            exc.code,
            exc.message,
            {"assistant_message": _serialize_message(asst_row)} if asst_row else None,
        ) from exc
    except Exception as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        err_steps = list(trace_steps)
        if err_steps and str(err_steps[-1].get("status") or "") == "RUNNING":
            err_steps[-1] = {**err_steps[-1], "status": "ERROR", "detail": f"Lỗi nội bộ: {exc}"}
        trace_payload = {
            "started_at_ms": started_at_ms,
            "steps": err_steps,
            "sql_explanation": sql_explanation,
            **trace_extra,
        }
        err_text = str(exc)[:500] or "Lỗi không xác định khi xử lý AI."
        with eng.begin() as conn:
            update_message_execution(
                conn,
                asst_msg_id,
                content=f"Không thể hoàn tất truy vấn: {err_text}",
                trace_json=json.dumps(trace_payload, ensure_ascii=False, default=str),
                duration_ms=duration_ms,
                status="ERROR",
                error_code=ErrorCode.INTERNAL_ERROR,
                error_message=err_text,
            )
            asst_row = get_message(conn, asst_msg_id)
        from app.services.ops_incident import sync_ai_run_event

        sync_ai_run_event(
            user_name=ctx.username,
            question=question,
            answer=None,
            duration_ms=duration_ms,
            ai_msg_id=asst_msg_id,
            trace_payload=trace_payload,
            compiled_sql=None,
            status="ERROR",
            error_code=ErrorCode.INTERNAL_ERROR,
            error_message=err_text,
        )
        raise ServiceError(
            ErrorCode.INTERNAL_ERROR,
            err_text,
            {"assistant_message": _serialize_message(asst_row)} if asst_row else None,
        ) from exc
    finally:
        _unregister_active_job(asst_msg_id)


def _prepare_ask_records(
    ctx: Ctx,
    dto: AiAnalystAskDTO,
) -> tuple[
    dict[str, Any],
    str,
    dict[str, Any],
    list[dict[str, str]],
    dict[str, Any] | None,
    list[str] | None,
    dict[int, list[str]],
    list[dict[str, Any]],
    dict[str, Any],
    int,
    int,
]:
    eng = get_recon_engine()
    with eng.connect() as conn:
        sess = _check_session_owner(ctx, get_session(conn, dto.session_id))
        prev_msgs = list_messages_for_session(conn, dto.session_id)
        bundle = load_bundle_cached(conn, int(sess["MODEL_VERSION_ID"]))
        allowed_field_codes = get_model_field_cfg(conn, int(sess["MODEL_ID"]))
        try:
            raw_vqs = list_verified_queries(conn, int(sess["MODEL_ID"]), active_only=True, limit=10)
        except Exception:
            raw_vqs = []

    verified_queries = [
        {
            "question_pattern": str(vq["QUESTION_PATTERN"]),
            "intent_json": str(vq["INTENT_JSON"]),
        }
        for vq in raw_vqs
    ]
    sample_values = sample_dimension_values(
        bundle,
        question=dto.question,
        allowed_field_codes=allowed_field_codes,
    )

    last_ok_intent: dict[str, Any] | None = None
    for m in reversed(prev_msgs):
        if (
            str(m.get("ROLE") or "") == "ASSISTANT"
            and str(m.get("STATUS") or "").upper() == "OK"
            and m.get("INTENT_JSON")
        ):
            try:
                parsed_prev = json.loads(str(m["INTENT_JSON"]))
                if isinstance(parsed_prev, dict):
                    last_ok_intent = parsed_prev
                    break
            except Exception:
                pass

    ollama_model = (dto.ollama_model or str(sess["OLLAMA_MODEL"])).strip()
    now_ask = utc_now_naive()
    started_at_ms = int(time.time() * 1000)
    init_trace = {
        "started_at_ms": started_at_ms,
        "steps": [
            {
                "step": 1,
                "key": "init_job",
                "title": f"Khởi tạo xử lý với {ollama_model}",
                "status": "RUNNING",
                "started_at_ms": started_at_ms,
                "duration_ms": 0,
                "detail": "Đang chuẩn bị metadata Semantic Model và dữ liệu gửi vào LLM...",
            }
        ],
        "sql_explanation": "",
        "llm_model": ollama_model,
    }
    with eng.begin() as conn:
        user_msg_id = insert_message(
            conn,
            session_id=dto.session_id,
            role="USER",
            content=dto.question,
            created_by=ctx.username,
            now=now_ask,
            status="OK",
        )
        asst_msg_id = insert_message(
            conn,
            session_id=dto.session_id,
            role="ASSISTANT",
            content="Đang phân tích câu hỏi và xây dựng truy vấn...",
            created_by=ctx.username,
            now=now_ask,
            trace_json=json.dumps(init_trace, ensure_ascii=False),
            status="RUNNING",
        )
        auto_title: str | None = None
        if not prev_msgs and (
            not str(sess.get("TITLE") or "").strip()
            or str(sess.get("TITLE") or "").strip().startswith("Phân tích dữ liệu mới")
        ):
            auto_title = dto.question.strip()[:80]
        touch_session(conn, dto.session_id, now=now_ask, ollama_model=ollama_model, title=auto_title)
        user_row = get_message(conn, user_msg_id)
        asst_row = get_message(conn, asst_msg_id)
    assert user_row is not None and asst_row is not None
    history_ctx = [
        {"role": str(m["ROLE"]).lower(), "content": str(m["CONTENT"])}
        for m in prev_msgs[-6:]
        if str(m.get("STATUS") or "OK").upper() == "OK"
    ]
    return (
        sess,
        ollama_model,
        bundle,
        history_ctx,
        last_ok_intent,
        allowed_field_codes,
        sample_values,
        verified_queries,
        _serialize_message(user_row),
        asst_msg_id,
        started_at_ms,
    )


@service
@requires_menu("ai_analyst")
def get_model_ai_fields_config(ctx: Ctx, model_id: int, version_id: int) -> dict[str, Any]:
    """Lấy toàn bộ danh sách field hợp lệ của Semantic Model và tập field đã ghim gửi LLM."""
    eng = get_recon_engine()
    with eng.connect() as conn:
        bundle = load_bundle_cached(conn, int(version_id))
        selected_codes = get_model_field_cfg(conn, int(model_id))
    fields: list[dict[str, Any]] = []
    for tbl in bundle.get("tables") or []:
        if tbl.get("is_visible") is False:
            continue
        tname = str(tbl.get("display_name") or tbl.get("alias") or tbl.get("source_object") or "")
        for f in tbl.get("fields") or []:
            if str(f.get("field_role") or "").upper() == "HIDDEN" or f.get("is_visible") is False:
                continue
            fields.append(
                {
                    "field_code": str(f.get("field_code") or ""),
                    "display_name": str(f.get("display_name") or f.get("field_code") or ""),
                    "data_type": str(f.get("data_type") or "STRING").upper(),
                    "field_role": str(f.get("field_role") or "").upper(),
                    "table_name": tname,
                }
            )
    return {
        "model_id": int(model_id),
        "version_id": int(version_id),
        "total_fields": len(fields),
        "fields": fields,
        "selected_codes": selected_codes or [],
    }


@service
@requires_menu("ai_analyst")
def save_model_ai_fields_config(ctx: Ctx, payload: AiAnalystModelFieldCfgDTO | dict[str, Any]) -> dict[str, Any]:
    """Lưu danh sách trường được phép gửi LLM cho một Semantic Model (Phương án B)."""
    dto = (
        payload if isinstance(payload, AiAnalystModelFieldCfgDTO) else AiAnalystModelFieldCfgDTO.model_validate(payload)
    )
    eng = get_recon_engine()
    now = utc_now_naive()
    with eng.begin() as conn:
        upsert_model_field_cfg(
            conn,
            model_id=dto.model_id,
            field_codes=dto.field_codes,
            updated_by=ctx.username,
            now=now,
        )
        write_audit_log(
            conn,
            entity="AI_ANALYST_MODEL_CFG",
            entity_id=str(dto.model_id),
            action="AI_ANALYST_SAVE_MODEL_FIELDS",
            actor=ctx.username,
            new_data={"count": len(dto.field_codes), "field_codes": dto.field_codes[:40]},
        )
    return {"model_id": dto.model_id, "selected_codes": dto.field_codes}


@service
@requires_menu("ai_analyst")
def switch_message_chart_view(ctx: Ctx, msg_id: int, chart_type: str) -> dict[str, Any]:
    """Đổi kiểu hiển thị của 1 message; riêng Matrix nạp tối đa 1000 dòng tổng hợp để pivot đủ."""
    clean_type = (chart_type or "table").strip().lower()
    if clean_type not in ("bar", "line", "pie", "kpi", "table", "matrix"):
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Loại hiển thị không hợp lệ.")
    eng = get_recon_engine()
    with eng.connect() as conn:
        msg = get_message(conn, msg_id)
        if msg is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy tin nhắn kết quả.")
        sess = _check_session_owner(ctx, get_session(conn, int(msg["SESSION_ID"])))
        bundle = load_bundle_cached(conn, int(sess["MODEL_VERSION_ID"])) if clean_type == "matrix" else None
    spec = json.loads(str(msg["CHART_SPEC_JSON"])) if msg.get("CHART_SPEC_JSON") else {}
    trace = json.loads(str(msg["TRACE_JSON"])) if msg.get("TRACE_JSON") else {}
    if clean_type == "matrix":
        if not msg.get("INTENT_JSON"):
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Tin nhắn này không có dữ liệu truy vấn.")
        intent = SemanticQueryIntent.model_validate(json.loads(str(msg["INTENT_JSON"])))
        exec_res = execute_semantic_query_for_run(
            ctx, int(sess["MODEL_VERSION_ID"]), intent, page=1, page_size=_MATRIX_FETCH_ROWS
        )
        if not exec_res.ok or not isinstance(exec_res.data, dict):
            raise ServiceError(exec_res.code or ErrorCode.INTERNAL_ERROR, exec_res.message or "Lỗi tải dữ liệu Ma trận.")
        qdata = dict(exec_res.data)
        assert bundle is not None
        qdata["columns"] = _enrich_column_labels(list(qdata.get("columns") or []), bundle, intent)
        total_rows = int(qdata.get("total") or qdata.get("row_count") or 0)
        matrix_warning = _apply_matrix_preview(qdata, intent, total_rows=total_rows)
        if not qdata.get("pivot"):
            clean_type = "table"
        if matrix_warning:
            warnings = [str(w) for w in (trace.get("warnings") or [])]
            if matrix_warning not in warnings:
                trace["warnings"] = [*warnings, matrix_warning]
        preview = dict(trace.get("preview_data") or {})
        preview.update(
            {
                "columns": list(qdata.get("columns") or []),
                "rows": list(qdata.get("rows") or []),
                "row_count": len(qdata.get("rows") or []),
                "total": total_rows,
                "page": 1,
                "page_size": 20,
            }
        )
        if qdata.get("pivot"):
            preview["pivot"] = qdata["pivot"]
            preview["truncated"] = bool(qdata.get("truncated"))
        else:
            preview.pop("pivot", None)
            preview.pop("truncated", None)
        trace["preview_data"] = preview
        _cache_live_query_result(msg_id, ctx.username, qdata)
    spec["chart_type"] = clean_type
    with eng.begin() as conn:
        update_message_execution(
            conn,
            msg_id,
            chart_spec_json=json.dumps(spec, ensure_ascii=False),
            trace_json=json.dumps(trace, ensure_ascii=False, default=str),
        )
        updated = get_message(conn, msg_id)
    assert updated is not None
    return _serialize_message(updated)


@service
@requires_menu("ai_analyst")
def get_message_table_page(ctx: Ctx, msg_id: int, *, page: int = 1, page_size: int = 20) -> dict[str, Any]:
    """Lấy dữ liệu phân trang (mặc định 20 dòng/trang) cho bảng trong bong bóng chat."""
    eng = get_recon_engine()
    with eng.connect() as conn:
        msg = get_message(conn, msg_id)
        if msg is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy kết quả hỏi đáp.")
        sess = _check_session_owner(ctx, get_session(conn, int(msg["SESSION_ID"])))
        if not msg.get("INTENT_JSON"):
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Tin nhắn này không có dữ liệu truy vấn.")
        bundle = load_bundle_cached(conn, int(sess["MODEL_VERSION_ID"]))

    intent = SemanticQueryIntent.model_validate(json.loads(str(msg["INTENT_JSON"])))
    version_id = int(sess["MODEL_VERSION_ID"])
    exec_res = execute_semantic_query_for_run(ctx, version_id, intent, page=max(1, int(page)), page_size=page_size)
    if not exec_res.ok or not isinstance(exec_res.data, dict):
        raise ServiceError(exec_res.code or ErrorCode.INTERNAL_ERROR, exec_res.message or "Lỗi tải trang dữ liệu.")
    qdata = dict(exec_res.data)
    qdata["columns"] = _enrich_column_labels(list(qdata.get("columns") or []), bundle, intent)
    return qdata


@service
@requires_menu("ai_analyst")
def start_ask_job(
    ctx: Ctx,
    payload: AiAnalystAskDTO | dict[str, Any],
    *,
    ollama_client: OllamaRuntimeClient | None = None,
) -> dict[str, Any]:
    """Khởi chạy tác vụ hỏi đáp AI ở luồng nền, trả về ngay message RUNNING để UI theo dõi realtime."""
    dto = payload if isinstance(payload, AiAnalystAskDTO) else AiAnalystAskDTO.model_validate(payload)
    (
        _sess,
        ollama_model,
        bundle,
        history_ctx,
        prev_intent,
        allowed_codes,
        sample_vals,
        verified_qs,
        user_msg,
        asst_msg_id,
        started_at_ms,
    ) = _prepare_ask_records(ctx, dto)
    fallback_client: tuple[BaseLLMProvider, str, bool] | None = None
    if ollama_client is not None:
        client: OllamaRuntimeClient | BaseLLMProvider = ollama_client
        display_model = ollama_model
        needs_lock = True
    else:
        client, display_model, needs_lock, fallback_client = _build_llm_client_with_fallback(
            ollama_model, timeout_override=dto.timeout_sec
        )

    def _worker() -> None:
        try:
            _execute_ask_pipeline(
                ctx,
                session_id=dto.session_id,
                question=dto.question,
                ollama_model=display_model,
                timeout_sec=dto.timeout_sec,
                bundle=bundle,
                history_ctx=history_ctx,
                previous_intent=prev_intent,
                allowed_field_codes=allowed_codes,
                sample_values_map=sample_vals,
                verified_queries=verified_qs,
                asst_msg_id=asst_msg_id,
                started_at_ms=started_at_ms,
                client=client,
                needs_cpu_lock=needs_lock,
                fallback_client=fallback_client,
            )
        except ServiceError:
            return

    _register_active_job(asst_msg_id)
    t = threading.Thread(target=_worker, name=f"ai-analyst-{asst_msg_id}", daemon=True)
    try:
        t.start()
    except Exception:
        _unregister_active_job(asst_msg_id)
        raise
    eng = get_recon_engine()
    with eng.connect() as conn:
        asst_row = get_message(conn, asst_msg_id)
    assert asst_row is not None
    return {
        "session_id": dto.session_id,
        "user_message": user_msg,
        "assistant_message": _serialize_message(asst_row),
    }


@service
@requires_menu("ai_analyst")
def ask_question(
    ctx: Ctx,
    payload: AiAnalystAskDTO | dict[str, Any],
    *,
    ollama_client: OllamaRuntimeClient | None = None,
) -> dict[str, Any]:
    """Đặt câu hỏi tiếng Việt (đồng bộ): gọi LLM -> Semantic Engine -> lưu lịch sử."""
    dto = payload if isinstance(payload, AiAnalystAskDTO) else AiAnalystAskDTO.model_validate(payload)
    (
        _sess,
        ollama_model,
        bundle,
        history_ctx,
        prev_intent,
        allowed_codes,
        sample_vals,
        verified_qs,
        user_msg,
        asst_msg_id,
        started_at_ms,
    ) = _prepare_ask_records(ctx, dto)
    fallback_client: tuple[BaseLLMProvider, str, bool] | None = None
    if ollama_client is not None:
        client: OllamaRuntimeClient | BaseLLMProvider = ollama_client
        display_model = ollama_model
        needs_lock = True
    else:
        client, display_model, needs_lock, fallback_client = _build_llm_client_with_fallback(
            ollama_model, timeout_override=dto.timeout_sec
        )
    asst_msg, qdata, attempts = _execute_ask_pipeline(
        ctx,
        session_id=dto.session_id,
        question=dto.question,
        ollama_model=display_model,
        timeout_sec=dto.timeout_sec,
        bundle=bundle,
        history_ctx=history_ctx,
        previous_intent=prev_intent,
        allowed_field_codes=allowed_codes,
        sample_values_map=sample_vals,
        verified_queries=verified_qs,
        asst_msg_id=asst_msg_id,
        started_at_ms=started_at_ms,
        client=client,
        needs_cpu_lock=needs_lock,
        fallback_client=fallback_client,
    )
    return {
        "user_message": user_msg,
        "assistant_message": asst_msg,
        "query_result": qdata,
        "attempts": attempts,
    }


@service
@requires_menu("ai_analyst")
def retest_message(ctx: Ctx, payload: AiAnalystRetestDTO | dict[str, Any]) -> dict[str, Any]:
    """Chạy lại truy vấn kiểm chứng từ INTENT_JSON đã lưu hoặc đổi kiểu biểu đồ."""
    dto = payload if isinstance(payload, AiAnalystRetestDTO) else AiAnalystRetestDTO.model_validate(payload)
    eng = get_recon_engine()
    with eng.connect() as conn:
        msg = get_message(conn, dto.msg_id)
        if msg is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy kết quả hỏi đáp.")
        sess = _check_session_owner(ctx, get_session(conn, int(msg["SESSION_ID"])))
        if not msg.get("INTENT_JSON"):
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Tin nhắn này không có SemanticQueryIntent để chạy lại.")
        bundle = load_bundle_cached(conn, int(sess["MODEL_VERSION_ID"]))

    intent_dict = json.loads(str(msg["INTENT_JSON"]))
    if dto.limit is not None:
        intent_dict["limit"] = int(dto.limit)
    intent = SemanticQueryIntent.model_validate(intent_dict)

    chart_dict = json.loads(str(msg["CHART_SPEC_JSON"])) if msg.get("CHART_SPEC_JSON") else {}
    if dto.chart_type is not None:
        chart_dict["chart_type"] = dto.chart_type
    chart_spec = AiAnalystChartSpecDTO.model_validate(chart_dict)

    started = time.perf_counter()
    compiled_sql, binds, sql_explanation = _compile_sql_preview(bundle, intent, username=ctx.username)
    version_id = int(sess["MODEL_VERSION_ID"])
    page_size = 20
    wants_matrix = chart_spec.chart_type == "matrix" or intent.visual_type == "MATRIX"
    exec_res = execute_semantic_query_for_run(
        ctx, version_id, intent, page=1, page_size=_MATRIX_FETCH_ROWS if wants_matrix else page_size
    )
    if not exec_res.ok or not isinstance(exec_res.data, dict):
        raise ServiceError(exec_res.code or ErrorCode.INTERNAL_ERROR, exec_res.message or "Lỗi chạy lại truy vấn.")
    qdata = dict(exec_res.data)
    qdata["columns"] = _enrich_column_labels(list(qdata.get("columns") or []), bundle, intent)
    raw_retest_total = qdata.get("total")
    total_rows = int(raw_retest_total if raw_retest_total is not None else (qdata.get("row_count") or 0))
    matrix_warning = _apply_matrix_preview(qdata, intent, total_rows=total_rows) if wants_matrix else None
    if wants_matrix:
        chart_spec.chart_type = "matrix" if qdata.get("pivot") else "table"
    duration_ms = int((time.perf_counter() - started) * 1000)
    prev_trace = json.loads(str(msg["TRACE_JSON"])) if msg.get("TRACE_JSON") else {}
    prev_steps = list(prev_trace.get("steps") or [])
    preview_snapshot = {
        "columns": list(qdata.get("columns") or []),
        "rows": list(qdata.get("rows") or [])[:page_size],
        "row_count": len(qdata.get("rows") or []),
        "total": total_rows,
        "page": 1,
        "page_size": page_size,
        **({"pivot": qdata["pivot"], "truncated": bool(qdata.get("truncated"))} if qdata.get("pivot") else {}),
    }
    retest_trace = {
        **prev_trace,
        "steps": [
            *prev_steps,
            {
                "step": len(prev_steps) + 1,
                "key": "retest_sql",
                "title": "Chạy lại Test SQL kiểm chứng",
                "status": "OK",
                "duration_ms": duration_ms,
                "detail": f"Chạy lại thành công, tổng {total_rows:,} dòng.",
            },
        ],
        "sql_explanation": sql_explanation,
        "preview_data": preview_snapshot,
    }

    if matrix_warning:
        warnings = [str(w) for w in (retest_trace.get("warnings") or [])]
        if matrix_warning not in warnings:
            retest_trace["warnings"] = [*warnings, matrix_warning]
    with eng.begin() as conn:
        update_message_retest(
            conn,
            dto.msg_id,
            intent_json=json.dumps(intent.model_dump(mode="json"), ensure_ascii=False),
            chart_spec_json=json.dumps(chart_spec.model_dump(mode="json"), ensure_ascii=False),
            compiled_sql=compiled_sql,
            binds_json=json.dumps(binds, ensure_ascii=False, default=str),
            trace_json=json.dumps(retest_trace, ensure_ascii=False, default=str),
            row_count=total_rows,
            duration_ms=duration_ms,
        )
        updated = get_message(conn, dto.msg_id)
    assert updated is not None
    _cache_live_query_result(dto.msg_id, ctx.username, qdata)
    res = _serialize_message(updated)
    res["query_result"] = qdata
    return res


@service
@requires_menu("ai_analyst")
def prepare_export_file(ctx: Ctx, msg_id: int, fmt: str) -> dict[str, Any]:
    """Sinh file Excel (.xlsx) hoặc Word (.docx) từ kết quả message và ghi Audit Log."""
    clean_fmt = (fmt or "").strip().lower()
    if clean_fmt not in ("xlsx", "docx"):
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Định dạng xuất chỉ hỗ trợ xlsx hoặc docx.")

    eng = get_recon_engine()
    with eng.connect() as conn:
        msg = get_message(conn, msg_id)
        if msg is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy kết quả hỏi đáp.")
        sess = _check_session_owner(ctx, get_session(conn, int(msg["SESSION_ID"])))
        if not msg.get("INTENT_JSON"):
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Tin nhắn này chưa có dữ liệu truy vấn để xuất.")
        bundle = load_bundle_cached(conn, int(sess["MODEL_VERSION_ID"]))
        msgs = list_messages_for_session(conn, int(sess["ID"]))

    question_text = str(sess["TITLE"])
    for idx, m in enumerate(msgs):
        if int(m["ID"]) == int(msg_id) and idx > 0 and str(msgs[idx - 1]["ROLE"]) == "USER":
            question_text = str(msgs[idx - 1]["CONTENT"])
            break

    intent = SemanticQueryIntent.model_validate(json.loads(str(msg["INTENT_JSON"])))
    compiled_sql, _binds, _expl = _compile_sql_preview(bundle, intent, username=ctx.username)
    version_id = int(sess["MODEL_VERSION_ID"])
    raw_cols, stream_iter = open_semantic_export_stream(
        ctx,
        version_id,
        intent,
        batch_size=2000,
        max_rows=50_000,
    )
    cols = _enrich_column_labels(raw_cols, bundle, intent)
    all_rows: list[dict[str, Any]] = []
    for batch in stream_iter:
        all_rows.extend(batch)
        if len(all_rows) >= 50_000:
            break
    qdata = {"columns": cols, "rows": all_rows}
    export_summary = str(msg["CONTENT"])
    chart_spec = json.loads(str(msg["CHART_SPEC_JSON"])) if msg.get("CHART_SPEC_JSON") else {}
    if str(chart_spec.get("chart_type") or "").lower() == "matrix" or intent.visual_type == "MATRIX":
        matrix_qdata, matrix_warning = _matrix_export_table(cols, all_rows, intent)
        if matrix_qdata is not None:
            qdata = matrix_qdata
        elif matrix_warning:
            export_summary = f"{export_summary}\n{matrix_warning}"

    settings = get_settings()
    export_dir = Path(settings.RECON_STORAGE_DIR).resolve() / "ai_analyst_exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    file_name = f"ai_analyst_msg_{int(msg_id)}.{clean_fmt}"
    out_path = export_dir / file_name
    model_name = str((bundle.get("model") or {}).get("name") or sess["MODEL_ID"])
    now = utc_now_naive()

    if clean_fmt == "xlsx":
        export_ai_analyst_xlsx(
            out_path,
            title=str(sess["TITLE"]),
            question=question_text,
            summary=export_summary,
            model_name=model_name,
            compiled_sql=compiled_sql,
            columns=list(qdata.get("columns") or []),
            rows=list(qdata.get("rows") or []),
            generated_at=now,
        )
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        export_ai_analyst_docx(
            out_path,
            title=str(sess["TITLE"]),
            question=question_text,
            summary=export_summary,
            model_name=model_name,
            compiled_sql=compiled_sql,
            columns=list(qdata.get("columns") or []),
            rows=list(qdata.get("rows") or []),
            generated_at=now,
        )
        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    with eng.begin() as conn:
        write_audit_log(
            conn,
            entity="AI_ANALYST_MSG",
            entity_id=str(msg_id),
            action=f"AI_ANALYST_EXPORT_{clean_fmt.upper()}",
            actor=ctx.username,
            new_data={"format": clean_fmt, "row_count": len(qdata.get("rows") or [])},
        )

    return {
        "file_path": str(out_path),
        "file_name": file_name,
        "media_type": media_type,
    }
