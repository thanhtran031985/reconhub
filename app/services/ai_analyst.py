"""Service nghiệp vụ cho AI Report Analyst (Task 1003)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.core.audit import write_audit_log
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.engine import get_recon_engine
from app.db.metadata import recon_rpt_model, recon_rpt_model_ver
from app.engine.ai_analyst_export import export_ai_analyst_docx, export_ai_analyst_xlsx
from app.engine.ai_analyst_planner import plan_question_with_ollama
from app.engine.ollama_client import DEFAULT_OLLAMA_BASE_URL, OllamaClientError, OllamaRuntimeClient
from app.engine.semantic_planner import resolve_semantic_plan
from app.engine.semantic_sql import compile_semantic_query
from app.repo.ai_analyst_repo import (
    delete_session_row,
    get_message,
    get_session,
    insert_message,
    insert_session,
    list_messages_for_session,
    list_sessions_by_owner,
    touch_session,
    update_message_retest,
)
from app.schemas.ai_analyst import (
    AiAnalystAskDTO,
    AiAnalystChartSpecDTO,
    AiAnalystRetestDTO,
    AiAnalystSessionCreateDTO,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.semantic_query import SemanticQueryIntent
from app.services import service
from app.services.perm import is_admin, requires_menu
from app.services.semantic_query import execute_semantic_preview, load_bundle_cached

_AI_ANALYST_OLLAMA_LOCK = threading.Lock()


def _check_session_owner(ctx: Ctx, sess: dict[str, Any] | None) -> dict[str, Any]:
    if sess is None:
        raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy phiên hỏi đáp AI.")
    if not is_admin(ctx) and str(sess.get("CREATED_BY") or "") != ctx.username:
        raise ServiceError(ErrorCode.FORBIDDEN, "Bạn không có quyền truy cập phiên hỏi đáp này.")
    return sess


def _default_ollama_client() -> OllamaRuntimeClient:
    import os

    settings = get_settings()
    base_url = os.environ.get("OLLAMA_BASE_URL") or getattr(settings, "OLLAMA_BASE_URL", None) or DEFAULT_OLLAMA_BASE_URL
    return OllamaRuntimeClient(base_url=str(base_url), local_privacy_mode=True)


def _serialize_session(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["ID"]),
        "title": str(row["TITLE"]),
        "model_id": int(row["MODEL_ID"]),
        "model_version_id": int(row["MODEL_VERSION_ID"]),
        "ollama_model": str(row["OLLAMA_MODEL"]),
        "created_by": str(row["CREATED_BY"]),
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
        "row_count": row.get("ROW_COUNT"),
        "duration_ms": row.get("DURATION_MS"),
        "status": str(row.get("STATUS") or "OK"),
        "error_code": row.get("ERROR_CODE"),
        "error_message": row.get("ERROR_MESSAGE"),
        "created_by": str(row["CREATED_BY"]),
        "created_at": row["CREATED_AT"].isoformat() if row.get("CREATED_AT") else None,
    }


def _compile_sql_preview(bundle: dict[str, Any], intent: SemanticQueryIntent, *, username: str) -> tuple[str, dict[str, Any]]:
    ds_info = bundle.get("data_source") or {}
    db_type = str(ds_info.get("db_type") or "SQLITE").upper()
    resolved = resolve_semantic_plan(intent, bundle)
    dialect: Any = "ORACLE" if db_type == "ORACLE" else "SQLITE"
    plan = compile_semantic_query(resolved, intent, username=username, dialect=dialect)
    return plan.sql, dict(plan.binds)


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
    """Lấy danh sách model Ollama Local từ /api/tags (không crash nếu Ollama chưa bật)."""
    client = ollama_client or _default_ollama_client()
    try:
        tags = client.list_installed_models()
        return {
            "online": True,
            "models": [m.name for m in tags],
            "warning": None,
        }
    except OllamaClientError as exc:
        return {
            "online": False,
            "models": [],
            "warning": exc.message,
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
    dto = payload if isinstance(payload, AiAnalystSessionCreateDTO) else AiAnalystSessionCreateDTO.model_validate(payload)
    eng = get_recon_engine()
    now = utc_now_naive()
    with eng.begin() as conn:
        bundle = load_bundle_cached(conn, dto.model_version_id)
        if str((bundle.get("version") or {}).get("status") or "").upper() != "ACTIVE":
            raise ServiceError(ErrorCode.MODEL_VERSION_LOCKED, "Chỉ chọn được Semantic Model ở trạng thái ACTIVE.")
        sess_id = insert_session(
            conn,
            title=dto.title,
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
    return {
        "session": _serialize_session(sess),
        "messages": [_serialize_message(m) for m in msgs],
    }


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
def ask_question(
    ctx: Ctx,
    payload: AiAnalystAskDTO | dict[str, Any],
    *,
    ollama_client: OllamaRuntimeClient | None = None,
) -> dict[str, Any]:
    """Đặt câu hỏi tiếng Việt: gọi Ollama (khóa tuần tự CPU) -> Semantic Engine -> lưu lịch sử."""
    dto = payload if isinstance(payload, AiAnalystAskDTO) else AiAnalystAskDTO.model_validate(payload)
    eng = get_recon_engine()
    with eng.connect() as conn:
        sess = _check_session_owner(ctx, get_session(conn, dto.session_id))
        prev_msgs = list_messages_for_session(conn, dto.session_id)
        bundle = load_bundle_cached(conn, int(sess["MODEL_VERSION_ID"]))

    ollama_model = (dto.ollama_model or str(sess["OLLAMA_MODEL"])).strip()
    now_ask = utc_now_naive()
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
        touch_session(conn, dto.session_id, now=now_ask, ollama_model=ollama_model)

    history_ctx = [
        {"role": str(m["ROLE"]).lower(), "content": str(m["CONTENT"])}
        for m in prev_msgs[-6:]
    ]

    started = time.perf_counter()
    client = ollama_client or _default_ollama_client()
    try:
        with _AI_ANALYST_OLLAMA_LOCK:
            plan_dto = plan_question_with_ollama(
                client,
                model_name=ollama_model,
                question=dto.question,
                bundle=bundle,
                history=history_ctx,
                max_corrections=1,
            )
        intent = SemanticQueryIntent.model_validate(plan_dto.intent)
        compiled_sql, binds = _compile_sql_preview(bundle, intent, username=ctx.username)
        exec_res = execute_semantic_preview(ctx, intent)
        if not exec_res.ok or not isinstance(exec_res.data, dict):
            raise ServiceError(exec_res.code or ErrorCode.INTERNAL_ERROR, exec_res.message or "Lỗi chạy truy vấn.")
        qdata = exec_res.data
        duration_ms = int((time.perf_counter() - started) * 1000)
        now_ans = utc_now_naive()
        with eng.begin() as conn:
            asst_msg_id = insert_message(
                conn,
                session_id=dto.session_id,
                role="ASSISTANT",
                content=plan_dto.summary or "Đã thực thi truy vấn dữ liệu thành công.",
                created_by=ctx.username,
                now=now_ans,
                intent_json=json.dumps(plan_dto.intent, ensure_ascii=False),
                chart_spec_json=json.dumps(plan_dto.chart_spec.model_dump(mode="json"), ensure_ascii=False),
                compiled_sql=compiled_sql,
                binds_json=json.dumps(binds, ensure_ascii=False, default=str),
                row_count=int(qdata.get("row_count") or 0),
                duration_ms=duration_ms,
                status="OK",
            )
            user_row = get_message(conn, user_msg_id)
            asst_row = get_message(conn, asst_msg_id)
        assert user_row is not None and asst_row is not None
        return {
            "user_message": _serialize_message(user_row),
            "assistant_message": _serialize_message(asst_row),
            "query_result": qdata,
            "attempts": plan_dto.attempts,
        }
    except ServiceError as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        with eng.begin() as conn:
            asst_msg_id = insert_message(
                conn,
                session_id=dto.session_id,
                role="ASSISTANT",
                content=f"Không thể hoàn tất truy vấn: {exc.message}",
                created_by=ctx.username,
                now=utc_now_naive(),
                duration_ms=duration_ms,
                status="ERROR",
                error_code=exc.code,
                error_message=exc.message[:500],
            )
            asst_row = get_message(conn, asst_msg_id)
        raise ServiceError(
            exc.code,
            exc.message,
            {"assistant_message": _serialize_message(asst_row)} if asst_row else None,
        ) from exc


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
    compiled_sql, binds = _compile_sql_preview(bundle, intent, username=ctx.username)
    exec_res = execute_semantic_preview(ctx, intent)
    if not exec_res.ok or not isinstance(exec_res.data, dict):
        raise ServiceError(exec_res.code or ErrorCode.INTERNAL_ERROR, exec_res.message or "Lỗi chạy lại truy vấn.")
    qdata = exec_res.data
    duration_ms = int((time.perf_counter() - started) * 1000)

    with eng.begin() as conn:
        update_message_retest(
            conn,
            dto.msg_id,
            intent_json=json.dumps(intent.model_dump(mode="json"), ensure_ascii=False),
            chart_spec_json=json.dumps(chart_spec.model_dump(mode="json"), ensure_ascii=False),
            compiled_sql=compiled_sql,
            binds_json=json.dumps(binds, ensure_ascii=False, default=str),
            row_count=int(qdata.get("row_count") or 0),
            duration_ms=duration_ms,
        )
        updated = get_message(conn, dto.msg_id)
    assert updated is not None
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

    # Tìm câu hỏi USER ngay trước message ASSISTANT này
    question_text = str(sess["TITLE"])
    for idx, m in enumerate(msgs):
        if int(m["ID"]) == int(msg_id) and idx > 0 and str(msgs[idx - 1]["ROLE"]) == "USER":
            question_text = str(msgs[idx - 1]["CONTENT"])
            break

    intent = SemanticQueryIntent.model_validate(json.loads(str(msg["INTENT_JSON"])))
    compiled_sql, _binds = _compile_sql_preview(bundle, intent, username=ctx.username)
    exec_res = execute_semantic_preview(ctx, intent)
    if not exec_res.ok or not isinstance(exec_res.data, dict):
        raise ServiceError(exec_res.code or ErrorCode.INTERNAL_ERROR, exec_res.message or "Lỗi chạy truy vấn xuất file.")
    qdata = exec_res.data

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
            summary=str(msg["CONTENT"]),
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
            summary=str(msg["CONTENT"]),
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
