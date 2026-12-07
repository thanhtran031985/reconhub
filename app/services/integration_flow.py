"""Service quản trị Luồng tích hợp, thực thi WRITE_MODE theo nguồn, Dry-run & Lập lịch Worker (Task 121 Bước 3)."""

from __future__ import annotations

import json
import os
import re
import threading
import time as _time
import urllib.request
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta
from typing import Any, Literal

from sqlalchemy import Connection, Engine, or_, select
from sqlalchemy.exc import IntegrityError

from app.core.audit import write_audit_log
from app.core.context import Ctx
from app.core.time import to_iso, utc_now_naive
from app.db.engine import get_recon_engine
from app.db.helpers import chunked_ints, pk_from_insert
from app.db.metadata import (
    recon_api_connector,
    recon_batch_def,
    recon_batch_def_item,
    recon_batch_run,
    recon_batch_run_item,
    recon_dataset,
    recon_flow_request_log,
    recon_ingest_batch,
    recon_integration_flow,
    recon_run,
    recon_run_queue,
    recon_template,
    recon_template_version,
)
from app.engine.catalog import invalidate_catalog_cache
from app.engine.cron import VN_TZ, next_cron_run_utc_naive
from app.engine.dataset_writer import validate_and_prepare_dataset_df, write_dataframe_to_dataset
from app.engine.json_extract import (
    apply_field_mapping,
    discover_records_json_path,
    extract_records,
    infer_dataset_schema_from_records,
    mask_secrets_in_json_preview,
    records_to_polars_df,
)
from app.engine.ssrf_guard import ResolverFn
from app.schemas.dataset import DatasetColSpec, DedupPolicy, WriteMode
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.integration import (
    FieldMappingItemDTO,
    FlowSourceType,
    IntegrationFlowCreateDTO,
    IntegrationFlowUpdateDTO,
    PostActionConfigDTO,
    PostActionType,
    RangeMode,
    RestApiSourceConfigDTO,
)
from app.schemas.template_config import TemplateConfig
from app.services import service
from app.services.api_connector import (
    _require_integration_editor,
    fetch_connector_records,
    fetch_connector_single_raw_page,
    load_connector_or_404,
    render_template_vars,
)
from app.services.dataset import (
    _col_row_to_spec,
    _count_physical_rows,
    _json_safe_value,
    _load_dataset_col_rows,
    _load_dataset_or_404,
    _serialize_batch_row,
    create_dataset,
    ingest_records_or_df_to_dataset,
)
from app.services.perm import requires_menu
from app.services.webhook_outbound import emit_outbound_event

_FLOW_LOCK_STALE_MINUTES = 15
_VN_OFFSET = timedelta(hours=7)


def _load_flow_or_404(conn: Connection, flow_id: int) -> Any:
    row = (
        conn.execute(select(recon_integration_flow).where(recon_integration_flow.c.ID == int(flow_id)))
        .mappings()
        .first()
    )
    if row is None:
        raise ServiceError(
            ErrorCode.FLOW_NOT_FOUND,
            f"Không tìm thấy luồng tích hợp với id={flow_id}.",
        )
    return row


def _serialize_flow_row(
    row: Any,
    *,
    dataset_info: dict[str, Any] | None = None,
    connector_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw_src_cfg = row["SOURCE_CONFIG_JSON"]
    raw_mapping = row["FIELD_MAPPING_JSON"]
    raw_post_cfg = row["POST_ACTION_CONFIG_JSON"]

    out: dict[str, Any] = {
        "id": int(row["ID"]),
        "code": str(row["CODE"]),
        "name": str(row["NAME"]),
        "description": row["DESCRIPTION"],
        "source_type": str(row["SOURCE_TYPE"]),
        "api_connector_id": int(row["API_CONNECTOR_ID"]) if row["API_CONNECTOR_ID"] is not None else None,
        "source_config": dict(raw_src_cfg) if isinstance(raw_src_cfg, Mapping) else {},
        "target_dataset_id": int(row["TARGET_DATASET_ID"]),
        "write_mode": str(row["WRITE_MODE"]),
        "dedup_policy": str(row["DEDUP_POLICY"]),
        "range_mode": str(row["RANGE_MODE"]),
        "field_mapping": list(raw_mapping) if isinstance(raw_mapping, list) else [],
        "schedule_enabled": str(row["SCHEDULE_ENABLED"]).upper() == "Y",
        "cron_expr": row["CRON_EXPR"],
        "next_run_at": to_iso(row["NEXT_RUN_AT"]),
        "last_run_at": to_iso(row["LAST_RUN_AT"]),
        "locked_by": row["LOCKED_BY"],
        "locked_at": to_iso(row["LOCKED_AT"]),
        "post_action_type": str(row["POST_ACTION_TYPE"]),
        "post_action_config": dict(raw_post_cfg) if isinstance(raw_post_cfg, Mapping) else None,
        "is_active": str(row["IS_ACTIVE"]).upper() == "Y",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
        "row_version": int(row["ROW_VERSION"] or 1),
    }
    if dataset_info is not None:
        out["dataset_code"] = dataset_info.get("code")
        out["dataset_name"] = dataset_info.get("name")
        out["dataset_table"] = dataset_info.get("table_name")
    if connector_info is not None:
        out["connector_code"] = connector_info.get("code")
        out["connector_name"] = connector_info.get("name")
    return out


def _validate_flow_against_dataset(
    conn: Connection,
    *,
    dataset_id: int,
    write_mode: WriteMode,
    field_mapping: Sequence[FieldMappingItemDTO],
) -> tuple[Any, list[DatasetColSpec]]:
    ds_row = _load_dataset_or_404(conn, dataset_id)
    col_rows = _load_dataset_col_rows(conn, dataset_id)
    col_specs = [_col_row_to_spec(c) for c in col_rows]
    col_names = {c.col_name for c in col_specs}

    bks = list(ds_row["BUSINESS_KEYS_JSON"]) if isinstance(ds_row["BUSINESS_KEYS_JSON"], list) else []
    part_col = ds_row["PARTITION_COL"]

    if write_mode == WriteMode.UPSERT and not bks:
        raise ServiceError(
            ErrorCode.DATASET_INVALID_SCHEMA,
            f"Dataset '{ds_row['CODE']}' chưa khai báo BUSINESS_KEYS nên không thể dùng chế độ UPSERT trên luồng này.",
        )
    if write_mode == WriteMode.REPLACE_RANGE and not part_col:
        raise ServiceError(
            ErrorCode.DATASET_INVALID_SCHEMA,
            f"Dataset '{ds_row['CODE']}' chưa khai báo PARTITION_COL nên không thể dùng chế độ REPLACE_RANGE trên luồng này.",
        )

    for item in field_mapping:
        if item.target not in col_names:
            raise ServiceError(
                ErrorCode.DATASET_INVALID_SCHEMA,
                f"Cột đích '{item.target}' trong ánh xạ trường không tồn tại trên Dataset '{ds_row['CODE']}'.",
            )

    return ds_row, col_specs


def _build_default_template_vars(now_utc: datetime) -> dict[str, str]:
    vn_now = now_utc + _VN_OFFSET
    vn_today = vn_now.date()
    vn_yesterday = vn_today - timedelta(days=1)
    return {
        "today": vn_today.isoformat(),
        "yesterday": vn_yesterday.isoformat(),
        "from_date": vn_yesterday.isoformat(),
        "to_date": vn_today.isoformat(),
        "from_datetime": datetime.combine(vn_yesterday, time.min).isoformat(),
        "to_datetime": datetime.combine(vn_today, time(23, 59, 59)).isoformat(),
    }


def _parse_iso_day_or_dt(raw: Any, *, is_end: bool) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=None)
    if isinstance(raw, date):
        return datetime.combine(raw, time(23, 59, 59) if is_end else time.min)
    s = str(raw).strip()
    if not s:
        return None
    try:
        if len(s) == 10:
            d = date.fromisoformat(s)
            return datetime.combine(d, time(23, 59, 59) if is_end else time.min)
        dt = datetime.fromisoformat(s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s)
        if dt.tzinfo is not None:
            dt = dt.astimezone(VN_TZ).replace(tzinfo=None)
        return dt
    except ValueError:
        return None


def _derive_post_action_window(
    *,
    post_cfg: PostActionConfigDTO,
    summary_dict: Mapping[str, Any],
    mapped_records: Sequence[Mapping[str, Any]],
    partition_col: str | None,
    now_utc: datetime,
) -> tuple[datetime, datetime]:
    """Tính khoảng ``[p_from, p_to]`` theo giờ Việt Nam cho lệnh tự kích hoạt đối soát."""
    vn_today = (now_utc + _VN_OFFSET).date()
    window_days = max(int(post_cfg.window_days), 1)

    if post_cfg.range_source == "PAYLOAD_MIN_MAX":
        rf = _parse_iso_day_or_dt(summary_dict.get("range_from"), is_end=False)
        rt = _parse_iso_day_or_dt(summary_dict.get("range_to"), is_end=True)
        if rf is not None and rt is not None and rf <= rt:
            return rf, rt

        if partition_col and mapped_records:
            parsed_starts: list[datetime] = []
            parsed_ends: list[datetime] = []
            for r in mapped_records:
                ps = _parse_iso_day_or_dt(r.get(partition_col), is_end=False)
                pe = _parse_iso_day_or_dt(r.get(partition_col), is_end=True)
                if ps is not None and pe is not None:
                    parsed_starts.append(ps)
                    parsed_ends.append(pe)
            if parsed_starts and parsed_ends:
                return min(parsed_starts), max(parsed_ends)

    if post_cfg.range_source == "YESTERDAY":
        y = vn_today - timedelta(days=1)
        return datetime.combine(y, time.min), datetime.combine(y, time(23, 59, 59))

    if post_cfg.range_source == "TODAY":
        return datetime.combine(vn_today, time.min), datetime.combine(vn_today, time(23, 59, 59))

    start_d = vn_today - timedelta(days=window_days - 1)
    return datetime.combine(start_d, time.min), datetime.combine(vn_today, time(23, 59, 59))


def _enqueue_post_action(
    eng: Engine,
    *,
    flow_row: Any,
    ds_row: Any,
    batch_id: int,
    summary_dict: Mapping[str, Any],
    mapped_records: Sequence[Mapping[str, Any]],
    actor: str,
    now_utc: datetime,
) -> dict[str, Any] | None:
    """Kích hoạt tự động Template Run hoặc Batch Run trên Dataset đích sau khi nạp xong."""
    action_str = str(flow_row["POST_ACTION_TYPE"] or "NONE").upper()
    if action_str == PostActionType.NONE:
        return None

    action_type = PostActionType(action_str)
    raw_cfg = flow_row["POST_ACTION_CONFIG_JSON"]
    post_cfg = PostActionConfigDTO.model_validate(
        dict(raw_cfg) if isinstance(raw_cfg, Mapping) else {}
    ).validate_for_action(action_type)

    part_col = str(ds_row["PARTITION_COL"]) if ds_row["PARTITION_COL"] else None
    p_from, p_to = _derive_post_action_window(
        post_cfg=post_cfg,
        summary_dict=summary_dict,
        mapped_records=mapped_records,
        partition_col=part_col,
        now_utc=now_utc,
    )

    dataset_id = int(ds_row["ID"])
    dataset_code = str(ds_row["CODE"])
    dataset_table = str(ds_row["TABLE_NAME"])
    flow_id = int(flow_row["ID"])
    flow_code = str(flow_row["CODE"])

    dataset_run_params: dict[str, Any] = {
        "__input_source": "DATASET",
        "dataset_id": dataset_id,
        "dataset_code": dataset_code,
        "dataset_table": dataset_table,
        "triggered_by_flow_id": flow_id,
        "ingest_batch_id": batch_id,
    }

    with eng.begin() as conn:
        if action_type == PostActionType.TRIGGER_TEMPLATE_RUN:
            assert post_cfg.template_id is not None
            tmpl = (
                conn.execute(select(recon_template).where(recon_template.c.ID == int(post_cfg.template_id)))
                .mappings()
                .first()
            )
            if tmpl is None:
                raise ServiceError(
                    ErrorCode.NOT_FOUND,
                    f"Không tìm thấy Template id={post_cfg.template_id} để kích hoạt sau nạp.",
                )
            tv = (
                conn.execute(
                    select(recon_template_version).where(
                        recon_template_version.c.TEMPLATE_ID == int(post_cfg.template_id),
                        recon_template_version.c.STATUS == "ACTIVE",
                    )
                )
                .mappings()
                .first()
            )
            if tv is None:
                raise ServiceError(
                    ErrorCode.TEMPLATE_NOT_ACTIVE,
                    f"Template '{tmpl['CODE']}' chưa có phiên bản ACTIVE để chạy đối soát tự động.",
                )
            tpl_cfg = TemplateConfig.model_validate(tv["CONFIG_JSON"])
            profile_code = tpl_cfg.profiles[0].code
            ds_source_id = post_cfg.data_source_id or tv["DATA_SOURCE_ID"]
            if not ds_source_id:
                raise ServiceError(
                    ErrorCode.NOT_FOUND,
                    f"Template '{tmpl['CODE']}' chưa gắn Data Source nguồn.",
                )

            # Coalesce burst triggers: nếu đã có run QUEUED + hàng đợi READY (chưa bị worker khóa)
            # cho đúng (TEMPLATE_ID, PROFILE_CODE, DATA_SOURCE_ID, FILE_ID IS NULL, P_FROM, P_TO, dataset_id),
            # dùng lại run đó thay vì nhân bản hàng đợi.
            pending_candidates = (
                conn.execute(
                    select(recon_run.c.ID, recon_run.c.PARAMS_JSON)
                    .select_from(recon_run.join(recon_run_queue, recon_run_queue.c.RUN_ID == recon_run.c.ID))
                    .where(
                        recon_run.c.TEMPLATE_ID == int(post_cfg.template_id),
                        recon_run.c.PROFILE_CODE == profile_code,
                        recon_run.c.DATA_SOURCE_ID == int(ds_source_id),
                        recon_run.c.FILE_ID.is_(None),
                        recon_run.c.P_FROM == p_from,
                        recon_run.c.P_TO == p_to,
                        recon_run.c.STATUS == "QUEUED",
                        recon_run_queue.c.STATUS == "READY",
                        recon_run_queue.c.LOCKED_BY.is_(None),
                    )
                    .order_by(recon_run.c.ID.desc())
                )
                .mappings()
                .all()
            )
            for cand in pending_candidates:
                pjson = cand["PARAMS_JSON"]
                if (
                    isinstance(pjson, Mapping)
                    and pjson.get("dataset_id") is not None
                    and int(pjson["dataset_id"]) == dataset_id
                ):
                    return {
                        "action_type": str(action_type),
                        "run_id": int(cand["ID"]),
                        "coalesced": True,
                        "p_from": p_from.isoformat(),
                        "p_to": p_to.isoformat(),
                    }

            run_res = conn.execute(
                recon_run.insert().values(
                    TEMPLATE_ID=int(post_cfg.template_id),
                    TEMPLATE_VERSION=int(tv["VERSION"]),
                    PROFILE_CODE=profile_code,
                    FILE_ID=None,
                    EXCEL_LOAD_ID=None,
                    SHEET_NAME=None,
                    DATA_SOURCE_ID=int(ds_source_id),
                    P_FROM=p_from,
                    P_TO=p_to,
                    PARAMS_JSON=dataset_run_params,
                    APPLY_RANGE_EXCEL="Y",
                    STATUS="QUEUED",
                    PROGRESS_PCT=0,
                    CREATED_BY=actor,
                    CREATED_AT=now_utc,
                )
            )
            run_id = pk_from_insert(run_res)
            conn.execute(
                recon_run_queue.insert().values(
                    RUN_ID=run_id,
                    STATUS="READY",
                    RETRY_COUNT=0,
                    ENQUEUED_AT=now_utc,
                )
            )
            write_audit_log(
                conn,
                "RECON_RUN",
                run_id,
                "AUTO_TRIGGER_FROM_FLOW",
                actor,
                new_data={
                    "run_id": run_id,
                    "flow_id": flow_id,
                    "batch_id": batch_id,
                    "dataset_table": dataset_table,
                    "p_from": p_from.isoformat(),
                    "p_to": p_to.isoformat(),
                },
                now=now_utc,
            )
            return {
                "action_type": str(action_type),
                "run_id": run_id,
                "coalesced": False,
                "p_from": p_from.isoformat(),
                "p_to": p_to.isoformat(),
            }

        # TRIGGER_BATCH_RUN
        assert post_cfg.batch_def_id is not None
        bdef = (
            conn.execute(select(recon_batch_def).where(recon_batch_def.c.ID == int(post_cfg.batch_def_id)))
            .mappings()
            .first()
        )
        if bdef is None:
            raise ServiceError(
                ErrorCode.BATCH_NOT_FOUND,
                f"Không tìm thấy bộ đối soát id={post_cfg.batch_def_id} để kích hoạt sau nạp.",
            )
        def_items = (
            conn.execute(
                select(recon_batch_def_item)
                .where(
                    recon_batch_def_item.c.BATCH_DEF_ID == int(post_cfg.batch_def_id),
                    recon_batch_def_item.c.IS_ACTIVE == "Y",
                )
                .order_by(recon_batch_def_item.c.PRIORITY.asc(), recon_batch_def_item.c.SEQ_NO.asc())
            )
            .mappings()
            .all()
        )
        if not def_items:
            raise ServiceError(
                ErrorCode.BATCH_NOTHING_TO_RUN,
                f"Bộ đối soát '{bdef['CODE']}' chưa có mục con đang hoạt động.",
            )

        ready_items: list[tuple[Any, Any, TemplateConfig]] = []
        for di in def_items:
            tid = int(di["TEMPLATE_ID"])
            tv = (
                conn.execute(
                    select(recon_template_version).where(
                        recon_template_version.c.TEMPLATE_ID == tid,
                        recon_template_version.c.STATUS == "ACTIVE",
                    )
                )
                .mappings()
                .first()
            )
            if tv is None:
                continue
            tpl_cfg = TemplateConfig.model_validate(tv["CONFIG_JSON"])
            ready_items.append((di, tv, tpl_cfg))

        if not ready_items:
            raise ServiceError(
                ErrorCode.BATCH_TEMPLATE_NOT_ACTIVE,
                f"Bộ đối soát '{bdef['CODE']}' không có mục nào gắn Template phiên bản ACTIVE.",
            )

        br_res = conn.execute(
            recon_batch_run.insert().values(
                BATCH_DEF_ID=int(post_cfg.batch_def_id),
                NAME=f"Auto {flow_code} ({p_from:%Y-%m-%d})",
                PERIOD=p_from.strftime("%Y-%m"),
                PERIOD_FROM=p_from,
                PERIOD_TO=p_to,
                STATUS="RUNNING",
                INCLUDE_WARN="Y",
                CNT_ITEMS=len(ready_items),
                CNT_DONE=0,
                CNT_FAILED=0,
                CNT_SKIPPED=0,
                CNT_NOT_RUN=0,
                STARTED_AT=now_utc,
                CREATED_BY=actor,
                CREATED_AT=now_utc,
                UPDATED_BY=actor,
                UPDATED_AT=now_utc,
                ROW_VERSION=1,
            )
        )
        batch_run_id = pk_from_insert(br_res)
        enqueued_run_ids: list[int] = []

        for di, tv, tpl_cfg in ready_items:
            tid = int(di["TEMPLATE_ID"])
            prof_code = str(di["PROFILE_CODE"]) if di["PROFILE_CODE"] else tpl_cfg.profiles[0].code
            item_ds_id = int(di["DATA_SOURCE_ID"] or post_cfg.data_source_id or tv["DATA_SOURCE_ID"])

            bri_res = conn.execute(
                recon_batch_run_item.insert().values(
                    BATCH_RUN_ID=batch_run_id,
                    BATCH_DEF_ITEM_ID=int(di["ID"]),
                    TEMPLATE_ID=tid,
                    TEMPLATE_VERSION=int(tv["VERSION"]),
                    PROFILE_CODE=prof_code,
                    DATA_SOURCE_ID=item_ds_id,
                    SEQ_NO=int(di["SEQ_NO"]),
                    PRIORITY=int(di["PRIORITY"]),
                    MULTI_FILE=str(di["MULTI_FILE"]),
                    IS_REQUIRED=str(di["IS_REQUIRED"]),
                    STATUS="QUEUED",
                    ATTEMPT_NO=1,
                    CREATED_BY=actor,
                    CREATED_AT=now_utc,
                    UPDATED_BY=actor,
                    UPDATED_AT=now_utc,
                    ROW_VERSION=1,
                )
            )
            bri_id = pk_from_insert(bri_res)

            child_res = conn.execute(
                recon_run.insert().values(
                    TEMPLATE_ID=tid,
                    TEMPLATE_VERSION=int(tv["VERSION"]),
                    PROFILE_CODE=prof_code,
                    FILE_ID=None,
                    EXCEL_LOAD_ID=None,
                    SHEET_NAME=None,
                    DATA_SOURCE_ID=item_ds_id,
                    P_FROM=p_from,
                    P_TO=p_to,
                    PARAMS_JSON=dataset_run_params,
                    APPLY_RANGE_EXCEL="Y",
                    STATUS="QUEUED",
                    PROGRESS_PCT=0,
                    BATCH_RUN_ID=batch_run_id,
                    BATCH_RUN_ITEM_ID=bri_id,
                    CREATED_BY=actor,
                    CREATED_AT=now_utc,
                )
            )
            child_run_id = pk_from_insert(child_res)
            conn.execute(
                recon_batch_run_item.update()
                .where(recon_batch_run_item.c.ID == bri_id)
                .values(CURRENT_RUN_ID=child_run_id)
            )
            conn.execute(
                recon_run_queue.insert().values(
                    RUN_ID=child_run_id,
                    STATUS="READY",
                    RETRY_COUNT=0,
                    ENQUEUED_AT=now_utc,
                )
            )
            enqueued_run_ids.append(child_run_id)

        write_audit_log(
            conn,
            "RECON_BATCH_RUN",
            batch_run_id,
            "AUTO_TRIGGER_FROM_FLOW",
            actor,
            new_data={
                "batch_run_id": batch_run_id,
                "batch_def_id": int(post_cfg.batch_def_id),
                "flow_id": flow_id,
                "ingest_batch_id": batch_id,
                "run_ids": enqueued_run_ids,
            },
            now=now_utc,
        )
        return {
            "action_type": str(action_type),
            "batch_run_id": batch_run_id,
            "run_ids": enqueued_run_ids,
            "p_from": p_from.isoformat(),
            "p_to": p_to.isoformat(),
        }


def _map_records_for_flow(
    raw_records: Sequence[Mapping[str, Any]],
    raw_mapping: Any,
    col_specs: Sequence[DatasetColSpec],
) -> list[dict[str, Any]]:
    mapping_list = list(raw_mapping) if isinstance(raw_mapping, list) else []
    if mapping_list:
        return apply_field_mapping(raw_records, mapping_list)
    if isinstance(raw_mapping, Mapping) and raw_mapping:
        return apply_field_mapping(raw_records, raw_mapping)
    # Khi không khai báo ánh xạ trường: ưu tiên khớp chính xác COL_NAME, sau đó khớp không phân biệt hoa/thường
    expected_cols = [c.col_name for c in col_specs]
    mapped_out: list[dict[str, Any]] = []
    for rec in raw_records:
        lower_lookup = {str(k).lower(): v for k, v in rec.items()}
        row_dict: dict[str, Any] = {}
        for col in expected_cols:
            if col in rec:
                row_dict[col] = rec[col]
            elif col.lower() in lower_lookup:
                row_dict[col] = lower_lookup[col.lower()]
        mapped_out.append(row_dict)
    return mapped_out


def _build_flow_request_meta(
    source_config: RestApiSourceConfigDTO | Mapping[str, Any] | None,
    template_vars: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Dựng siêu dữ liệu request an toàn (tuyệt đối không lưu header/secret xác thực) cho RECON_INGEST_BATCH."""
    if source_config is None:
        return {}
    try:
        src_dto = (
            source_config
            if isinstance(source_config, RestApiSourceConfigDTO)
            else RestApiSourceConfigDTO.model_validate(dict(source_config))
        )
    except Exception:
        return {}

    vars_map = dict(template_vars or {})
    rendered_ep = str(render_template_vars(src_dto.endpoint_path, vars_map))
    rendered_q = render_template_vars(src_dto.query_params, vars_map)
    safe_q = mask_secrets_in_json_preview(dict(rendered_q)) if isinstance(rendered_q, Mapping) else {}

    rendered_b = render_template_vars(src_dto.body_template, vars_map)
    safe_body: Any = None
    if rendered_b is not None:
        if isinstance(rendered_b, (Mapping, list)):
            safe_body = mask_secrets_in_json_preview(rendered_b)
        elif isinstance(rendered_b, str) and rendered_b.strip():
            try:
                parsed_b = json.loads(rendered_b.strip())
                safe_body = mask_secrets_in_json_preview(parsed_b)
            except ValueError:
                safe_body = rendered_b.strip()[:2000]

    return {
        "method": str(src_dto.method),
        "endpoint_path": rendered_ep,
        "query_params": safe_q,
        "body_json": safe_body,
        "pagination_mode": str(src_dto.pagination_mode),
        "page_param": str(src_dto.page_param),
    }


def _format_duration_label(duration_ms: int | None) -> str:
    if duration_ms is None:
        return "—"
    ms = max(0, int(duration_ms))
    if ms < 60_000:
        return f"{ms / 1000.0:.1f}s"
    if ms < 3_600_000:
        mins, secs = divmod(ms // 1000, 60)
        return f"{mins}m {secs}s"
    hours, rem = divmod(ms // 1000, 3600)
    return f"{hours}h {rem // 60}m"


def _build_request_body_summary(req_meta: Mapping[str, Any]) -> str:
    body_val = req_meta.get("body_json")
    if body_val is not None:
        if isinstance(body_val, (Mapping, list)):
            s = json.dumps(body_val, ensure_ascii=False, default=str)
        else:
            s = re.sub(r"\s+", " ", str(body_val)).strip()
    elif isinstance(req_meta.get("query_params"), Mapping) and req_meta["query_params"]:
        s = json.dumps(dict(req_meta["query_params"]), ensure_ascii=False, default=str)
    else:
        return ""
    return (s[:117] + "...") if len(s) > 120 else s


def _serialize_flow_execution_row(
    row: Any,
    *,
    live_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Mở rộng ``_serialize_batch_row`` kèm thời lượng, tiến độ trang và siêu dữ liệu request cho UI."""
    base = _serialize_batch_row(row)
    row_get = row.get if hasattr(row, "get") else lambda k, d=None: row[k] if k in row else d

    started_dt = row_get("STARTED_AT")
    finished_dt = row_get("FINISHED_AT")
    status_upper = str(base.get("status") or "").upper()

    duration_ms: int | None = None
    if isinstance(started_dt, datetime) and isinstance(finished_dt, datetime):
        duration_ms = max(0, int((finished_dt - started_dt).total_seconds() * 1000))
    elif live_state is not None and live_state.get("started_mono") is not None and status_upper == "PROCESSING":
        duration_ms = max(0, int((_time.monotonic() - float(live_state["started_mono"])) * 1000))
    elif isinstance(started_dt, datetime) and status_upper == "PROCESSING":
        duration_ms = max(0, int((utc_now_naive() - started_dt).total_seconds() * 1000))

    raw_meta = row_get("REQUEST_META_JSON")
    req_meta: dict[str, Any] = dict(raw_meta) if isinstance(raw_meta, Mapping) else {}

    raw_pf = row_get("PAGES_FETCHED")
    raw_tp = row_get("TOTAL_PAGES_HINT")
    raw_tr = row_get("TOTAL_RECORDS_HINT")

    pages_fetched = int(raw_pf) if raw_pf is not None else None
    total_pages_hint = int(raw_tp) if raw_tp is not None else None
    total_records_hint = int(raw_tr) if raw_tr is not None else None

    if live_state is not None and status_upper == "PROCESSING":
        if live_state.get("pages_fetched") is not None:
            pages_fetched = int(live_state["pages_fetched"])
        if live_state.get("total_pages_hint") is not None:
            total_pages_hint = int(live_state["total_pages_hint"])
        if live_state.get("total_records_hint") is not None:
            total_records_hint = int(live_state["total_records_hint"])

    base["duration_ms"] = duration_ms
    base["duration_label"] = _format_duration_label(duration_ms)
    base["pages_fetched"] = pages_fetched
    base["total_pages_hint"] = total_pages_hint
    base["total_records_hint"] = total_records_hint
    base["request_meta"] = req_meta
    base["request_body_summary"] = _build_request_body_summary(req_meta)
    return base


def _bulk_insert_request_logs(
    conn: Connection,
    batch_id: int,
    traces: Sequence[Mapping[str, Any]],
    *,
    default_method: str = "GET",
    fallback_ts: datetime | None = None,
) -> None:
    """Ghi hàng loạt nhật ký request phân trang vào ``RECON_FLOW_REQUEST_LOG`` theo chunk 500 dòng."""
    if not traces:
        return
    def_ts = fallback_ts if fallback_ts is not None else utc_now_naive()
    rows_payload: list[dict[str, Any]] = []
    for idx, tr in enumerate(traces, start=1):
        raw_created = tr.get("created_at")
        created_dt = raw_created if isinstance(raw_created, datetime) else def_ts
        raw_body = tr.get("request_body_json")
        raw_stop = tr.get("stop_reason")
        raw_err = tr.get("error_message")
        raw_st = tr.get("http_status")
        rows_payload.append(
            {
                "BATCH_ID": int(batch_id),
                "SEQ_NO": int(tr.get("seq_no") or idx),
                "PAGE_LABEL": str(tr.get("page_label") or f"Trang {idx}")[:100],
                "HTTP_METHOD": str(tr.get("http_method") or default_method).upper()[:10],
                "REQUEST_URL": str(tr.get("request_url") or "/")[:1000],
                "REQUEST_BODY_JSON": str(raw_body)[:2000] if raw_body is not None else None,
                "HTTP_STATUS": int(raw_st) if raw_st is not None else None,
                "ATTEMPT_COUNT": max(1, int(tr.get("attempt_count") or 1)),
                "ROWS_RETURNED": max(0, int(tr.get("rows_returned") or 0)),
                "ELAPSED_MS": max(0, int(tr.get("elapsed_ms") or 0)),
                "STOP_REASON": str(raw_stop)[:200] if raw_stop is not None else None,
                "ERROR_MESSAGE": str(raw_err)[:1000] if raw_err is not None else None,
                "CREATED_AT": created_dt,
                "EXT_ATTRS": None,
            }
        )

    for offset in range(0, len(rows_payload), 500):
        conn.execute(recon_flow_request_log.insert(), rows_payload[offset : offset + 500])


def _serialize_request_log_item(item: Mapping[Any, Any]) -> dict[str, Any]:
    """Chuẩn hóa 1 dòng request log (từ DB hoặc từ RAM live) sang dict trả về UI."""
    get_fn = item.get
    is_db_row = "SEQ_NO" in item
    if is_db_row:
        seq_no = int(item["SEQ_NO"])
        page_label = str(item["PAGE_LABEL"])
        http_method = str(item["HTTP_METHOD"])
        request_url = str(item["REQUEST_URL"])
        request_body_json = get_fn("REQUEST_BODY_JSON")
        http_status = int(item["HTTP_STATUS"]) if get_fn("HTTP_STATUS") is not None else None
        attempt_count = int(get_fn("ATTEMPT_COUNT") or 1)
        rows_returned = int(get_fn("ROWS_RETURNED") or 0)
        elapsed_ms = int(get_fn("ELAPSED_MS") or 0)
        stop_reason = get_fn("STOP_REASON")
        error_message = get_fn("ERROR_MESSAGE")
        created_at = to_iso(get_fn("CREATED_AT"))
        status = "FAILED" if (error_message and (http_status is None or http_status >= 400)) else "DONE"
    else:
        seq_no = int(get_fn("seq_no") or 1)
        page_label = str(get_fn("page_label") or f"Trang {seq_no}")
        http_method = str(get_fn("http_method") or "GET")
        request_url = str(get_fn("request_url") or "/")
        request_body_json = get_fn("request_body_json")
        http_status = int(item["http_status"]) if get_fn("http_status") is not None else None
        attempt_count = int(get_fn("attempt_count") or 1)
        rows_returned = int(get_fn("rows_returned") or 0)
        elapsed_ms = int(get_fn("elapsed_ms") or 0)
        stop_reason = get_fn("stop_reason")
        error_message = get_fn("error_message")
        raw_ts = get_fn("created_at")
        created_at = to_iso(raw_ts) if isinstance(raw_ts, datetime) else (str(raw_ts) if raw_ts else None)
        raw_status = get_fn("status")
        if raw_status:
            status = str(raw_status)
        else:
            status = "FAILED" if (error_message and (http_status is None or http_status >= 400)) else "DONE"

    return {
        "seq_no": seq_no,
        "page_label": page_label,
        "http_method": http_method,
        "request_url": request_url,
        "request_body_json": request_body_json,
        "http_status": http_status,
        "attempt_count": attempt_count,
        "rows_returned": rows_returned,
        "elapsed_ms": elapsed_ms,
        "stop_reason": stop_reason,
        "error_message": error_message,
        "status": status,
        "created_at": created_at,
    }


def execute_flow_with_records(
    flow_id: int,
    raw_records: Sequence[Mapping[str, Any]],
    *,
    actor: str = "worker",
    source_type_override: Literal["FILE_UPLOAD", "REST_API", "WEBHOOK"] | None = None,
    source_ref: str | None = None,
    range_from: date | datetime | str | None = None,
    range_to: date | datetime | str | None = None,
    reject_on_row_errors: bool = True,
    now_utc: datetime | None = None,
    engine: Engine | None = None,
    existing_batch_id: int | None = None,
    request_meta: Mapping[str, Any] | None = None,
    pages_fetched: int | None = None,
    total_pages_hint: int | None = None,
    total_records_hint: int | None = None,
    page_traces: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Thực thi ánh xạ trường, ghi vào ``RECON_DS_<CODE>`` theo ``flow.WRITE_MODE`` riêng và kích hoạt Post-Action."""
    eng = engine if engine is not None else get_recon_engine()
    ref_now = now_utc if now_utc is not None else utc_now_naive()

    with eng.connect() as conn:
        flow_row = _load_flow_or_404(conn, flow_id)
        if str(flow_row["IS_ACTIVE"]).upper() != "Y":
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Luồng tích hợp '{flow_row['CODE']}' đang bị vô hiệu hóa.",
            )
        ds_id = int(flow_row["TARGET_DATASET_ID"])
        ds_row = _load_dataset_or_404(conn, ds_id)
        col_rows = _load_dataset_col_rows(conn, ds_id)

    col_specs = [_col_row_to_spec(c) for c in col_rows]
    mapped_records = _map_records_for_flow(raw_records, flow_row["FIELD_MAPPING_JSON"], col_specs)
    df_str = records_to_polars_df(
        mapped_records,
        columns=[c.col_name for c in col_specs],
        include_row_no=True,
    )

    flow_src = str(flow_row["SOURCE_TYPE"]).upper()
    batch_source_type: Literal["FILE_UPLOAD", "REST_API", "WEBHOOK"]
    if source_type_override is not None:
        batch_source_type = source_type_override
    elif flow_src == FlowSourceType.WEBHOOK:
        batch_source_type = "WEBHOOK"
    elif flow_src == FlowSourceType.FILE_DROP:
        batch_source_type = "FILE_UPLOAD"
    else:
        batch_source_type = "REST_API"

    flow_write_mode = WriteMode(str(flow_row["WRITE_MODE"]))
    flow_dedup = DedupPolicy(str(flow_row["DEDUP_POLICY"]))
    flow_range_mode = RangeMode(str(flow_row["RANGE_MODE"]))

    eff_from = range_from
    eff_to = range_to
    if (
        flow_write_mode == WriteMode.REPLACE_RANGE
        and flow_range_mode == RangeMode.FLOW_WINDOW
        and eff_from is None
        and eff_to is None
    ):
        raw_post = flow_row["POST_ACTION_CONFIG_JSON"]
        win_days = (
            int(raw_post.get("window_days", 1))
            if isinstance(raw_post, Mapping) and raw_post.get("window_days") is not None
            else 1
        )
        vn_today = (ref_now + _VN_OFFSET).date()
        eff_from = vn_today - timedelta(days=max(win_days - 1, 0))
        eff_to = vn_today

    eff_source_ref = source_ref or str(flow_row["CODE"])

    if existing_batch_id is None:
        ingest_res = ingest_records_or_df_to_dataset(
            ds_id,
            df_str,
            actor=actor,
            source_type=batch_source_type,
            source_ref=eff_source_ref,
            flow_id=int(flow_row["ID"]),
            write_mode=flow_write_mode,
            dedup_policy=flow_dedup,
            range_from=eff_from,
            range_to=eff_to,
            reject_on_row_errors=reject_on_row_errors,
            engine=eng,
        )
        final_batch_id = int(ingest_res["batch"]["id"])
        meta_upd: dict[str, Any] = {}
        if request_meta is not None:
            meta_upd["REQUEST_META_JSON"] = dict(request_meta)
        if pages_fetched is not None:
            meta_upd["PAGES_FETCHED"] = int(pages_fetched)
        if total_pages_hint is not None:
            meta_upd["TOTAL_PAGES_HINT"] = int(total_pages_hint)
        if total_records_hint is not None:
            meta_upd["TOTAL_RECORDS_HINT"] = int(total_records_hint)

        with eng.begin() as conn:
            if meta_upd:
                conn.execute(
                    recon_ingest_batch.update().where(recon_ingest_batch.c.ID == final_batch_id).values(**meta_upd)
                )
            if page_traces:
                def_method = str((request_meta or {}).get("method") or "GET")
                _bulk_insert_request_logs(
                    conn,
                    final_batch_id,
                    page_traces,
                    default_method=def_method,
                    fallback_ts=ref_now,
                )
            conn.execute(
                recon_integration_flow.update()
                .where(recon_integration_flow.c.ID == int(flow_id))
                .values(LAST_RUN_AT=ref_now, UPDATED_AT=ref_now)
            )
            refreshed_b = (
                conn.execute(select(recon_ingest_batch).where(recon_ingest_batch.c.ID == final_batch_id))
                .mappings()
                .one()
            )
            ingest_res["batch"] = _serialize_flow_execution_row(refreshed_b)
    else:
        # Cập nhật trực tiếp vào lô RECON_INGEST_BATCH đang PROCESSING (không tạo thêm lô thứ 2)
        final_batch_id = int(existing_batch_id)
        table_name = str(ds_row["TABLE_NAME"])
        bks = list(ds_row["BUSINESS_KEYS_JSON"]) if isinstance(ds_row["BUSINESS_KEYS_JSON"], list) else []
        part_col = str(ds_row["PARTITION_COL"]) if ds_row["PARTITION_COL"] else None

        valid_df, row_errors, rejected_rows, missing_req_cols = validate_and_prepare_dataset_df(df_str, col_specs)
        total_rows = df_str.height
        err_samples = [e.model_dump() for e in row_errors[:50]]

        if missing_req_cols or (reject_on_row_errors and rejected_rows > 0):
            err_msg = (
                f"Thiếu cột bắt buộc trong dữ liệu nguồn: {', '.join(missing_req_cols)}."
                if missing_req_cols
                else f"Có {rejected_rows}/{total_rows} dòng không hợp lệ ({row_errors[0].message if row_errors else ''})."
            )
            fail_at = utc_now_naive()
            with eng.begin() as conn_fail:
                conn_fail.execute(
                    recon_ingest_batch.update()
                    .where(recon_ingest_batch.c.ID == final_batch_id)
                    .values(
                        RANGE_FROM=to_iso(eff_from) if eff_from is not None else None,
                        RANGE_TO=to_iso(eff_to) if eff_to is not None else None,
                        STATUS="FAILED",
                        TOTAL_ROWS=total_rows,
                        INSERTED_ROWS=0,
                        UPDATED_ROWS=0,
                        DELETED_ROWS=0,
                        REJECTED_ROWS=rejected_rows,
                        ERROR_CODE=str(ErrorCode.DATASET_INVALID_SCHEMA),
                        ERROR_MESSAGE=err_msg[:1000],
                        ERROR_SAMPLE_JSON=err_samples if err_samples else None,
                        PAGES_FETCHED=pages_fetched,
                        TOTAL_PAGES_HINT=total_pages_hint,
                        TOTAL_RECORDS_HINT=total_records_hint,
                        FINISHED_AT=fail_at,
                    )
                )
            try:
                emit_outbound_event(
                    "INGEST_FAILED",
                    f"ingest-batch-{final_batch_id}",
                    {
                        "dataset_id": ds_id,
                        "dataset_code": str(ds_row["CODE"]),
                        "table_name": table_name,
                        "batch_id": final_batch_id,
                        "flow_id": int(flow_id),
                        "source_type": batch_source_type,
                        "source_ref": eff_source_ref,
                        "write_mode": str(flow_write_mode),
                        "total_rows": total_rows,
                        "rejected_rows": rejected_rows,
                        "error_code": str(ErrorCode.DATASET_INVALID_SCHEMA),
                        "error_message": err_msg[:500],
                    },
                    dataset_id=ds_id,
                    engine=eng,
                )
            except Exception:
                pass
            raise ServiceError(
                ErrorCode.DATASET_INVALID_SCHEMA,
                err_msg,
                details={
                    "batch_id": final_batch_id,
                    "rejected_rows": rejected_rows,
                    "missing_columns": missing_req_cols,
                    "errors": err_samples,
                },
            )

        try:
            with eng.begin() as conn_ok:
                summary = write_dataframe_to_dataset(
                    conn_ok,
                    table_name,
                    col_specs,
                    valid_df,
                    batch_id=final_batch_id,
                    write_mode=flow_write_mode,
                    business_keys=bks,
                    dedup_policy=flow_dedup,
                    partition_col=part_col,
                    range_from=eff_from,
                    range_to=eff_to,
                    ingested_at=ref_now,
                    already_prepared=True,
                )
                live_count = _count_physical_rows(conn_ok, table_name)
                done_at = utc_now_naive()

                upd_vals: dict[str, Any] = {
                    "STATUS": "DONE",
                    "RANGE_FROM": summary.range_from,
                    "RANGE_TO": summary.range_to,
                    "TOTAL_ROWS": total_rows,
                    "INSERTED_ROWS": summary.inserted_rows,
                    "UPDATED_ROWS": summary.updated_rows,
                    "DELETED_ROWS": summary.deleted_rows,
                    "REJECTED_ROWS": rejected_rows,
                    "ERROR_SAMPLE_JSON": err_samples if err_samples else None,
                    "FINISHED_AT": done_at,
                }
                if request_meta is not None:
                    upd_vals["REQUEST_META_JSON"] = dict(request_meta)
                if pages_fetched is not None:
                    upd_vals["PAGES_FETCHED"] = int(pages_fetched)
                if total_pages_hint is not None:
                    upd_vals["TOTAL_PAGES_HINT"] = int(total_pages_hint)
                if total_records_hint is not None:
                    upd_vals["TOTAL_RECORDS_HINT"] = int(total_records_hint)

                conn_ok.execute(
                    recon_ingest_batch.update().where(recon_ingest_batch.c.ID == final_batch_id).values(**upd_vals)
                )
                if page_traces:
                    def_method = str((request_meta or {}).get("method") or "GET")
                    _bulk_insert_request_logs(
                        conn_ok,
                        final_batch_id,
                        page_traces,
                        default_method=def_method,
                        fallback_ts=ref_now,
                    )
                conn_ok.execute(
                    recon_dataset.update()
                    .where(recon_dataset.c.ID == ds_id)
                    .values(
                        ROW_COUNT_CACHED=live_count,
                        LAST_INGESTED_AT=done_at,
                        UPDATED_BY=actor,
                        UPDATED_AT=done_at,
                    )
                )
                conn_ok.execute(
                    recon_integration_flow.update()
                    .where(recon_integration_flow.c.ID == int(flow_id))
                    .values(LAST_RUN_AT=done_at, UPDATED_AT=done_at)
                )
                write_audit_log(
                    conn_ok,
                    "RECON_INGEST_BATCH",
                    final_batch_id,
                    f"INGEST_{flow_write_mode}",
                    actor,
                    new_data={
                        "dataset_id": ds_id,
                        "table_name": table_name,
                        "source_type": batch_source_type,
                        "source_ref": eff_source_ref,
                        "flow_id": int(flow_id),
                        "write_mode": str(flow_write_mode),
                        "total_rows": total_rows,
                        "inserted_rows": summary.inserted_rows,
                        "updated_rows": summary.updated_rows,
                        "deleted_rows": summary.deleted_rows,
                        "rejected_rows": rejected_rows,
                        "range_from": summary.range_from,
                        "range_to": summary.range_to,
                        "row_count_cached": live_count,
                    },
                    now=done_at,
                )
                batch_row = (
                    conn_ok.execute(select(recon_ingest_batch).where(recon_ingest_batch.c.ID == final_batch_id))
                    .mappings()
                    .one()
                )
                batch_dict = _serialize_flow_execution_row(batch_row)
        except (ServiceError, IntegrityError) as exc:
            svc_exc = (
                exc
                if isinstance(exc, ServiceError)
                else ServiceError(
                    ErrorCode.DATASET_WRITE_CONFLICT,
                    "Xung đột khóa duy nhất khi ghi dữ liệu vào bảng Dataset.",
                )
            )
            fail_at2 = utc_now_naive()
            err_list = svc_exc.details.get("errors") if isinstance(svc_exc.details, dict) else None
            with eng.begin() as conn_fail2:
                conn_fail2.execute(
                    recon_ingest_batch.update()
                    .where(recon_ingest_batch.c.ID == final_batch_id)
                    .values(
                        RANGE_FROM=to_iso(eff_from) if eff_from is not None else None,
                        RANGE_TO=to_iso(eff_to) if eff_to is not None else None,
                        STATUS="FAILED",
                        TOTAL_ROWS=total_rows,
                        INSERTED_ROWS=0,
                        UPDATED_ROWS=0,
                        DELETED_ROWS=0,
                        REJECTED_ROWS=rejected_rows,
                        ERROR_CODE=str(svc_exc.code)[:60],
                        ERROR_MESSAGE=str(svc_exc.message)[:1000],
                        ERROR_SAMPLE_JSON=err_list if isinstance(err_list, list) and err_list else None,
                        PAGES_FETCHED=pages_fetched,
                        TOTAL_PAGES_HINT=total_pages_hint,
                        TOTAL_RECORDS_HINT=total_records_hint,
                        FINISHED_AT=fail_at2,
                    )
                )
            try:
                emit_outbound_event(
                    "INGEST_FAILED",
                    f"ingest-batch-{final_batch_id}",
                    {
                        "dataset_id": ds_id,
                        "dataset_code": str(ds_row["CODE"]),
                        "table_name": table_name,
                        "batch_id": final_batch_id,
                        "flow_id": int(flow_id),
                        "source_type": batch_source_type,
                        "source_ref": eff_source_ref,
                        "write_mode": str(flow_write_mode),
                        "total_rows": total_rows,
                        "rejected_rows": rejected_rows,
                        "error_code": str(svc_exc.code)[:60],
                        "error_message": str(svc_exc.message)[:500],
                    },
                    dataset_id=ds_id,
                    engine=eng,
                )
            except Exception:
                pass
            if isinstance(exc, ServiceError):
                raise
            raise svc_exc from exc

        invalidate_catalog_cache()
        try:
            emit_outbound_event(
                "INGEST_COMPLETED",
                f"ingest-batch-{final_batch_id}",
                {
                    "dataset_id": ds_id,
                    "dataset_code": str(ds_row["CODE"]),
                    "table_name": table_name,
                    "batch_id": final_batch_id,
                    "flow_id": int(flow_id),
                    "source_type": batch_source_type,
                    "source_ref": eff_source_ref,
                    "write_mode": str(flow_write_mode),
                    "total_rows": total_rows,
                    "inserted_rows": summary.inserted_rows,
                    "updated_rows": summary.updated_rows,
                    "deleted_rows": summary.deleted_rows,
                    "rejected_rows": rejected_rows,
                    "range_from": summary.range_from,
                    "range_to": summary.range_to,
                    "row_count_cached": live_count,
                },
                dataset_id=ds_id,
                engine=eng,
            )
        except Exception:
            pass
        ingest_res = {
            "batch": batch_dict,
            "summary": summary.model_dump(),
            "row_count_cached": live_count,
        }

    post_res = _enqueue_post_action(
        eng,
        flow_row=flow_row,
        ds_row=ds_row,
        batch_id=final_batch_id,
        summary_dict=ingest_res["summary"],
        mapped_records=mapped_records,
        actor=actor,
        now_utc=ref_now,
    )
    return {
        **ingest_res,
        "flow_id": int(flow_id),
        "flow_code": str(flow_row["CODE"]),
        "post_action_result": post_res,
    }


def _create_processing_flow_batch(
    eng: Engine,
    *,
    flow_row: Any,
    actor: str,
    source_ref: str,
    request_meta: Mapping[str, Any],
    range_from: date | datetime | str | None,
    range_to: date | datetime | str | None,
    now_utc: datetime,
) -> int:
    with eng.begin() as conn:
        res = conn.execute(
            recon_ingest_batch.insert().values(
                DATASET_ID=int(flow_row["TARGET_DATASET_ID"]),
                FLOW_ID=int(flow_row["ID"]),
                SOURCE_TYPE="REST_API",
                SOURCE_REF=source_ref,
                WRITE_MODE=str(flow_row["WRITE_MODE"]),
                RANGE_FROM=to_iso(range_from) if range_from is not None else None,
                RANGE_TO=to_iso(range_to) if range_to is not None else None,
                STATUS="PROCESSING",
                TOTAL_ROWS=0,
                INSERTED_ROWS=0,
                UPDATED_ROWS=0,
                DELETED_ROWS=0,
                REJECTED_ROWS=0,
                REQUEST_META_JSON=dict(request_meta),
                PAGES_FETCHED=0,
                STARTED_AT=now_utc,
                CREATED_BY=actor,
                CREATED_AT=now_utc,
            )
        )
        return pk_from_insert(res)


_ACTIVE_MANUAL_RUNS_LOCK = threading.Lock()
_ACTIVE_MANUAL_RUNS: dict[int, dict[str, Any]] = {}


def _run_rest_flow_with_online_trace(
    eng: Engine,
    *,
    flow_row: Any,
    actor: str,
    source_ref: str,
    now_utc: datetime,
    existing_batch_id: int | None = None,
    range_from: date | datetime | str | None = None,
    range_to: date | datetime | str | None = None,
    allow_loopback_for_test: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
    resolver: ResolverFn | None = None,
    retry_backoff_base: float | None = None,
) -> dict[str, Any]:
    """Thực thi REST_API flow kèm ghi nhật ký request ONLINE từng trang (flush mỗi 5 trang & khi lỗi)."""
    fid_int = int(flow_row["ID"])
    conn_id = int(flow_row["API_CONNECTOR_ID"])
    raw_src_cfg = flow_row["SOURCE_CONFIG_JSON"]
    src_cfg = dict(raw_src_cfg) if isinstance(raw_src_cfg, Mapping) else {}

    tpl_vars = _build_default_template_vars(now_utc)
    if range_from is not None:
        tpl_vars["from_date"] = str(range_from)[:10]
        tpl_vars["from_datetime"] = str(range_from)
    if range_to is not None:
        tpl_vars["to_date"] = str(range_to)[:10]
        tpl_vars["to_datetime"] = str(range_to)

    req_meta = _build_flow_request_meta(src_cfg, tpl_vars)
    req_method = str(req_meta.get("method") or "GET")

    batch_id = (
        int(existing_batch_id)
        if existing_batch_id is not None
        else _create_processing_flow_batch(
            eng,
            flow_row=flow_row,
            actor=actor,
            source_ref=source_ref,
            request_meta=req_meta,
            range_from=range_from,
            range_to=range_to,
            now_utc=now_utc,
        )
    )

    with _ACTIVE_MANUAL_RUNS_LOCK:
        prev_entry = _ACTIVE_MANUAL_RUNS.get(fid_int) or {}
        started_mono = float(prev_entry.get("started_mono") or _time.monotonic())
        cancel_ev = prev_entry.get("cancel_event")
        if not isinstance(cancel_ev, threading.Event):
            cancel_ev = threading.Event()
        live_state: dict[str, Any] = {
            "batch_id": batch_id,
            "flow_id": fid_int,
            "flow_code": str(flow_row["CODE"]),
            "actor": actor,
            "cancel_event": cancel_ev,
            "pages": 0,
            "rows": 0,
            "pages_fetched": 0,
            "total_pages_hint": None,
            "rows_fetched": 0,
            "total_records_hint": None,
            "inserted_rows": 0,
            "updated_rows": 0,
            "rejected_rows": 0,
            "started_mono": started_mono,
            "status": "PROCESSING",
            "error_message": None,
            "live_logs": [],
            "in_flight_by_seq": {},
            "flushed_seq": 0,
        }
        _ACTIVE_MANUAL_RUNS[fid_int] = live_state

    def _flush_pending_to_db(*, force_db_progress: bool = False) -> None:
        with _ACTIVE_MANUAL_RUNS_LOCK:
            pending = list(live_state["live_logs"])
            cur_pf = int(live_state["pages_fetched"] or 0)
            cur_tp = live_state["total_pages_hint"]
            cur_tr = live_state["total_records_hint"]
        if not pending and not force_db_progress:
            return
        max_flushed = max((int(it.get("seq_no") or 0) for it in pending), default=0)
        with eng.begin() as flush_conn:
            if pending:
                _bulk_insert_request_logs(
                    flush_conn,
                    batch_id,
                    pending,
                    default_method=req_method,
                    fallback_ts=now_utc,
                )
            if force_db_progress or cur_pf == 1 or (cur_pf > 0 and cur_pf % 20 == 0) or pending:
                upd_prog = flush_conn.execute(
                    recon_ingest_batch.update()
                    .where(
                        recon_ingest_batch.c.ID == batch_id,
                        recon_ingest_batch.c.STATUS == "PROCESSING",
                    )
                    .values(
                        PAGES_FETCHED=cur_pf,
                        TOTAL_PAGES_HINT=int(cur_tp) if cur_tp is not None else None,
                        TOTAL_RECORDS_HINT=int(cur_tr) if cur_tr is not None else None,
                    )
                )
                if not upd_prog.rowcount:
                    cancel_ev.set()
                else:
                    flush_conn.execute(
                        recon_integration_flow.update()
                        .where(recon_integration_flow.c.ID == fid_int)
                        .values(LOCKED_AT=utc_now_naive())
                    )
        if pending:
            with _ACTIVE_MANUAL_RUNS_LOCK:
                live_state["flushed_seq"] = max(int(live_state["flushed_seq"]), max_flushed)
                live_state["live_logs"] = [
                    it for it in live_state["live_logs"] if int(it.get("seq_no") or 0) > max_flushed
                ]

    def _on_request_attempt(attempt_info: dict[str, Any]) -> None:
        seq_no = int(attempt_info.get("seq_no") or 0)
        if seq_no <= 0:
            return
        with _ACTIVE_MANUAL_RUNS_LOCK:
            if seq_no > int(live_state["flushed_seq"]):
                live_state["in_flight_by_seq"][seq_no] = dict(attempt_info)

    def _on_page_event(trace_item: dict[str, Any]) -> None:
        seq_no = int(trace_item.get("seq_no") or 0)
        should_flush = False
        force_prog = False
        with _ACTIVE_MANUAL_RUNS_LOCK:
            live_state["in_flight_by_seq"].pop(seq_no, None)
            for k_seq in [k for k in live_state["in_flight_by_seq"] if k <= seq_no]:
                live_state["in_flight_by_seq"].pop(k_seq, None)
            live_state["pages_fetched"] = seq_no
            live_state["pages"] = seq_no
            acc_rows = int(trace_item.get("total_rows_accumulated") or live_state["rows_fetched"] or 0)
            live_state["rows_fetched"] = acc_rows
            live_state["rows"] = acc_rows
            if trace_item.get("total_pages_hint") is not None:
                live_state["total_pages_hint"] = int(trace_item["total_pages_hint"])
            if trace_item.get("total_records_hint") is not None:
                live_state["total_records_hint"] = int(trace_item["total_records_hint"])
            live_state["live_logs"].append(dict(trace_item))
            if len(live_state["live_logs"]) >= 5 or trace_item.get("status") == "FAILED" or seq_no == 1:
                should_flush = True
            if seq_no == 1 or seq_no % 20 == 0:
                force_prog = True
        if should_flush or force_prog:
            _flush_pending_to_db(force_db_progress=force_prog)

    try:
        fetched = fetch_connector_records(
            conn_id,
            src_cfg,
            template_vars=tpl_vars,
            retry_backoff_base=retry_backoff_base,
            allow_loopback_for_test=allow_loopback_for_test,
            opener=opener,
            resolver=resolver,
            engine=eng,
            on_page_event=_on_page_event,
            on_request_attempt=_on_request_attempt,
            cancel_check=cancel_ev.is_set,
        )
        with eng.connect() as chk_conn:
            cur_st_db = chk_conn.execute(
                select(recon_ingest_batch.c.STATUS).where(recon_ingest_batch.c.ID == batch_id)
            ).scalar()
        if cancel_ev.is_set() or str(cur_st_db or "").upper() != "PROCESSING":
            cancel_ev.set()
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Tiến trình đã được người dùng chủ động dừng.",
                details={"user_cancelled": True},
            )
    except ServiceError as exc:
        is_user_cancel = bool(isinstance(exc.details, Mapping) and exc.details.get("user_cancelled"))
        err_code_db = "USER_CANCELLED" if is_user_cancel else str(exc.code)[:60]
        with _ACTIVE_MANUAL_RUNS_LOCK:
            live_state["in_flight_by_seq"].clear()
            live_state["status"] = "FAILED"
            live_state["error_message"] = exc.message[:1000]
            pf_err = int(live_state["pages_fetched"] or 0)
            tp_err = live_state["total_pages_hint"]
            tr_err = live_state["total_records_hint"]

        _flush_pending_to_db(force_db_progress=False)

        fail_ts = utc_now_naive()
        with eng.begin() as conn_f:
            conn_f.execute(
                recon_ingest_batch.update()
                .where(
                    recon_ingest_batch.c.ID == batch_id,
                    recon_ingest_batch.c.STATUS.in_(["QUEUED", "PROCESSING"]),
                )
                .values(
                    STATUS="FAILED",
                    ERROR_CODE=err_code_db,
                    ERROR_MESSAGE=exc.message[:1000],
                    PAGES_FETCHED=pf_err,
                    TOTAL_PAGES_HINT=int(tp_err) if tp_err is not None else None,
                    TOTAL_RECORDS_HINT=int(tr_err) if tr_err is not None else None,
                    FINISHED_AT=fail_ts,
                )
            )
        try:
            emit_outbound_event(
                "INGEST_FAILED",
                f"ingest-batch-{batch_id}",
                {
                    "dataset_id": int(flow_row["TARGET_DATASET_ID"]),
                    "batch_id": batch_id,
                    "flow_id": fid_int,
                    "source_type": "REST_API",
                    "source_ref": source_ref,
                    "write_mode": str(flow_row["WRITE_MODE"]),
                    "total_rows": 0,
                    "rejected_rows": 0,
                    "error_code": str(exc.code)[:60],
                    "error_message": exc.message[:500],
                },
                dataset_id=int(flow_row["TARGET_DATASET_ID"]),
                engine=eng,
            )
        except Exception:
            pass
        raise

    with _ACTIVE_MANUAL_RUNS_LOCK:
        live_state["in_flight_by_seq"].clear()
    _flush_pending_to_db(force_db_progress=True)

    exec_out = execute_flow_with_records(
        fid_int,
        fetched.records,
        actor=actor,
        source_ref=source_ref,
        range_from=range_from,
        range_to=range_to,
        now_utc=now_utc,
        engine=eng,
        existing_batch_id=batch_id,
        request_meta=req_meta,
        pages_fetched=fetched.pages_fetched,
        total_pages_hint=fetched.total_pages_hint,
        total_records_hint=fetched.total_records_hint,
        page_traces=None,  # Đã flush trực tuyến vào RECON_FLOW_REQUEST_LOG
    )
    with _ACTIVE_MANUAL_RUNS_LOCK:
        live_state["status"] = "DONE"
        live_state["inserted_rows"] = int(exec_out["summary"].get("inserted_rows") or 0)
        live_state["updated_rows"] = int(exec_out["summary"].get("updated_rows") or 0)
        live_state["rejected_rows"] = int(exec_out["summary"].get("rejected_rows") or 0)
    return exec_out


def _acquire_flow_lock(eng: Engine, flow_id: int, holder: str, now_utc: datetime) -> bool:
    stale_before = now_utc - timedelta(minutes=_FLOW_LOCK_STALE_MINUTES)
    fid = int(flow_id)
    with _ACTIVE_MANUAL_RUNS_LOCK:
        is_live_in_proc = fid in _ACTIVE_MANUAL_RUNS

    with eng.begin() as conn:
        free_conds = [
            recon_integration_flow.c.LOCKED_BY.is_(None),
            recon_integration_flow.c.LOCKED_AT.is_(None),
            recon_integration_flow.c.LOCKED_AT < stale_before,
        ]
        # Nếu khóa cũ là khóa chạy tay (manual:*) nhưng tiến trình hiện tại không có thread nào đang giữ -> thu hồi khóa mồ côi ngay
        if not is_live_in_proc:
            free_conds.append(recon_integration_flow.c.LOCKED_BY.like("manual:%"))

        res = conn.execute(
            recon_integration_flow.update()
            .where(
                recon_integration_flow.c.ID == fid,
                or_(*free_conds),
            )
            .values(LOCKED_BY=holder, LOCKED_AT=now_utc)
        )
        return res.rowcount == 1


def _release_flow_lock(
    eng: Engine,
    flow_id: int,
    *,
    expected_holder: str | None = None,
    next_run_at: datetime | None = None,
    update_next_run: bool = False,
) -> None:
    vals: dict[str, Any] = {"LOCKED_BY": None, "LOCKED_AT": None}
    if update_next_run:
        vals["NEXT_RUN_AT"] = next_run_at
    with eng.begin() as conn:
        stmt = recon_integration_flow.update().where(recon_integration_flow.c.ID == int(flow_id))
        if expected_holder is not None:
            stmt = stmt.where(
                or_(
                    recon_integration_flow.c.LOCKED_BY == expected_holder,
                    recon_integration_flow.c.LOCKED_BY.is_(None),
                )
            )
        conn.execute(stmt.values(**vals))


# ---------------------------------------------------------------------------
# Worker Cron Scheduler
# ---------------------------------------------------------------------------


def claim_and_run_due_flows(
    worker_id: str,
    *,
    now_utc: datetime | None = None,
    limit: int = 10,
    allow_loopback_for_test: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
    resolver: ResolverFn | None = None,
    engine: Engine | None = None,
) -> int:
    """Quét và thực thi an toàn các luồng tích hợp đến hạn lịch Cron (chống chạy trùng & thu hồi khóa treo > 15p)."""
    eng = engine if engine is not None else get_recon_engine()
    ref_now = now_utc if now_utc is not None else utc_now_naive()
    stale_before = ref_now - timedelta(minutes=_FLOW_LOCK_STALE_MINUTES)

    with eng.connect() as conn:
        due_rows = (
            conn.execute(
                select(recon_integration_flow)
                .where(
                    recon_integration_flow.c.SCHEDULE_ENABLED == "Y",
                    recon_integration_flow.c.IS_ACTIVE == "Y",
                    recon_integration_flow.c.NEXT_RUN_AT.is_not(None),
                    recon_integration_flow.c.NEXT_RUN_AT <= ref_now,
                    or_(
                        recon_integration_flow.c.LOCKED_BY.is_(None),
                        recon_integration_flow.c.LOCKED_AT.is_(None),
                        recon_integration_flow.c.LOCKED_AT < stale_before,
                    ),
                )
                .order_by(recon_integration_flow.c.NEXT_RUN_AT.asc(), recon_integration_flow.c.ID.asc())
                .limit(max(1, int(limit)))
            )
            .mappings()
            .all()
        )

    executed = 0
    for candidate in due_rows:
        fid = int(candidate["ID"])
        with eng.begin() as conn:
            cas = conn.execute(
                recon_integration_flow.update()
                .where(
                    recon_integration_flow.c.ID == fid,
                    recon_integration_flow.c.SCHEDULE_ENABLED == "Y",
                    recon_integration_flow.c.IS_ACTIVE == "Y",
                    recon_integration_flow.c.NEXT_RUN_AT <= ref_now,
                    or_(
                        recon_integration_flow.c.LOCKED_BY.is_(None),
                        recon_integration_flow.c.LOCKED_AT.is_(None),
                        recon_integration_flow.c.LOCKED_AT < stale_before,
                    ),
                )
                .values(LOCKED_BY=worker_id, LOCKED_AT=ref_now)
            )
            if cas.rowcount != 1:
                continue
            flow_row = _load_flow_or_404(conn, fid)

        cron_expr = str(flow_row["CRON_EXPR"] or "").strip()
        next_run = next_cron_run_utc_naive(cron_expr, ref_now) if cron_expr else None

        try:
            if str(flow_row["SOURCE_TYPE"]).upper() == FlowSourceType.REST_API:
                _run_rest_flow_with_online_trace(
                    eng,
                    flow_row=flow_row,
                    actor=f"cron:{worker_id}",
                    source_ref=f"CRON:{flow_row['CODE']}",
                    now_utc=ref_now,
                    allow_loopback_for_test=allow_loopback_for_test,
                    opener=opener,
                    resolver=resolver,
                )
            executed += 1
        except Exception:
            # Lỗi của một luồng đã được ghi vào RECON_INGEST_BATCH; vẫn phải trả khóa & tăng NEXT_RUN_AT
            executed += 1
        finally:
            with _ACTIVE_MANUAL_RUNS_LOCK:
                _ACTIVE_MANUAL_RUNS.pop(fid, None)
            _release_flow_lock(eng, fid, expected_holder=worker_id, next_run_at=next_run, update_next_run=True)

    return executed


# ---------------------------------------------------------------------------
# Public @service API
# ---------------------------------------------------------------------------


@service
@requires_menu("integrations")
def list_integration_flows(
    ctx: Ctx,
    *,
    dataset_id: int | None = None,
    source_type: str | None = None,
    include_inactive: bool = True,
) -> list[dict[str, Any]]:
    """Liệt kê danh sách Luồng tích hợp kèm thông tin Dataset đích & Connector (0 N+1 query)."""
    _ = ctx
    engine = get_recon_engine()
    with engine.connect() as conn:
        stmt = select(recon_integration_flow).order_by(recon_integration_flow.c.CODE.asc())
        if dataset_id is not None:
            stmt = stmt.where(recon_integration_flow.c.TARGET_DATASET_ID == int(dataset_id))
        if source_type:
            stmt = stmt.where(recon_integration_flow.c.SOURCE_TYPE == source_type.strip().upper())
        if not include_inactive:
            stmt = stmt.where(recon_integration_flow.c.IS_ACTIVE == "Y")
        rows = conn.execute(stmt).mappings().all()

        ds_map: dict[int, dict[str, Any]] = {}
        conn_map: dict[int, dict[str, Any]] = {}
        if rows:
            ds_ids = sorted({int(r["TARGET_DATASET_ID"]) for r in rows})
            for chunk in chunked_ints(ds_ids):
                for d in (
                    conn.execute(
                        select(
                            recon_dataset.c.ID,
                            recon_dataset.c.CODE,
                            recon_dataset.c.NAME,
                            recon_dataset.c.TABLE_NAME,
                        ).where(recon_dataset.c.ID.in_(chunk))
                    )
                    .mappings()
                    .all()
                ):
                    ds_map[int(d["ID"])] = {
                        "code": str(d["CODE"]),
                        "name": str(d["NAME"]),
                        "table_name": str(d["TABLE_NAME"]),
                    }

            c_ids = sorted({int(r["API_CONNECTOR_ID"]) for r in rows if r["API_CONNECTOR_ID"] is not None})
            for chunk in chunked_ints(c_ids):
                for c in (
                    conn.execute(
                        select(
                            recon_api_connector.c.ID,
                            recon_api_connector.c.CODE,
                            recon_api_connector.c.NAME,
                        ).where(recon_api_connector.c.ID.in_(chunk))
                    )
                    .mappings()
                    .all()
                ):
                    conn_map[int(c["ID"])] = {
                        "code": str(c["CODE"]),
                        "name": str(c["NAME"]),
                    }

    return [
        _serialize_flow_row(
            r,
            dataset_info=ds_map.get(int(r["TARGET_DATASET_ID"])),
            connector_info=(conn_map.get(int(r["API_CONNECTOR_ID"])) if r["API_CONNECTOR_ID"] is not None else None),
        )
        for r in rows
    ]


@service
@requires_menu("integrations")
def get_integration_flow(ctx: Ctx, flow_id: int) -> dict[str, Any]:
    """Lấy chi tiết cấu hình một Luồng tích hợp."""
    _ = ctx
    engine = get_recon_engine()
    with engine.connect() as conn:
        row = _load_flow_or_404(conn, flow_id)
        ds_row = _load_dataset_or_404(conn, int(row["TARGET_DATASET_ID"]))
        conn_info: dict[str, Any] | None = None
        if row["API_CONNECTOR_ID"] is not None:
            c_row = load_connector_or_404(conn, int(row["API_CONNECTOR_ID"]))
            conn_info = {"code": str(c_row["CODE"]), "name": str(c_row["NAME"])}
        return _serialize_flow_row(
            row,
            dataset_info={
                "code": str(ds_row["CODE"]),
                "name": str(ds_row["NAME"]),
                "table_name": str(ds_row["TABLE_NAME"]),
            },
            connector_info=conn_info,
        )


@service
@requires_menu("integrations")
def create_integration_flow(
    ctx: Ctx,
    payload: IntegrationFlowCreateDTO | Mapping[str, Any],
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Tạo mới Luồng tích hợp với WRITE_MODE riêng theo nguồn và tính sẵn NEXT_RUN_AT nếu bật lịch."""
    engine = get_recon_engine()
    _require_integration_editor(ctx, engine)
    dto = (
        payload
        if isinstance(payload, IntegrationFlowCreateDTO)
        else IntegrationFlowCreateDTO.model_validate(dict(payload))
    )
    ref_now = now_utc if now_utc is not None else utc_now_naive()
    next_run = next_cron_run_utc_naive(dto.cron_expr, ref_now) if dto.schedule_enabled and dto.cron_expr else None

    src_cfg_dict = (
        dto.source_config.model_dump()
        if isinstance(dto.source_config, RestApiSourceConfigDTO)
        else dict(dto.source_config)
    )
    mapping_json = [m.model_dump(exclude_none=True) for m in dto.field_mapping]
    post_cfg_json = dto.post_action_config.model_dump(exclude_none=True) if dto.post_action_config is not None else None

    try:
        with engine.begin() as conn:
            dup = conn.execute(
                select(recon_integration_flow.c.ID).where(recon_integration_flow.c.CODE == dto.code)
            ).first()
            if dup is not None:
                raise ServiceError(
                    ErrorCode.FLOW_CODE_EXISTS,
                    f"Mã luồng tích hợp '{dto.code}' đã tồn tại.",
                )

            ds_row, _ = _validate_flow_against_dataset(
                conn,
                dataset_id=dto.target_dataset_id,
                write_mode=WriteMode(str(dto.write_mode)),
                field_mapping=dto.field_mapping,
            )

            conn_info: dict[str, Any] | None = None
            if dto.api_connector_id is not None:
                c_row = load_connector_or_404(conn, dto.api_connector_id)
                conn_info = {"code": str(c_row["CODE"]), "name": str(c_row["NAME"])}

            res = conn.execute(
                recon_integration_flow.insert().values(
                    CODE=dto.code,
                    NAME=dto.name,
                    DESCRIPTION=dto.description,
                    SOURCE_TYPE=str(dto.source_type),
                    API_CONNECTOR_ID=dto.api_connector_id,
                    SOURCE_CONFIG_JSON=src_cfg_dict,
                    TARGET_DATASET_ID=dto.target_dataset_id,
                    WRITE_MODE=str(dto.write_mode),
                    DEDUP_POLICY=str(dto.dedup_policy),
                    RANGE_MODE=str(dto.range_mode),
                    FIELD_MAPPING_JSON=mapping_json,
                    SCHEDULE_ENABLED="Y" if dto.schedule_enabled else "N",
                    CRON_EXPR=dto.cron_expr,
                    NEXT_RUN_AT=next_run,
                    POST_ACTION_TYPE=str(dto.post_action_type),
                    POST_ACTION_CONFIG_JSON=post_cfg_json,
                    IS_ACTIVE="Y" if dto.is_active else "N",
                    CREATED_BY=ctx.username,
                    CREATED_AT=ref_now,
                    UPDATED_BY=ctx.username,
                    UPDATED_AT=ref_now,
                    ROW_VERSION=1,
                )
            )
            flow_id = pk_from_insert(res)
            created = _load_flow_or_404(conn, flow_id)
            serialized = _serialize_flow_row(
                created,
                dataset_info={
                    "code": str(ds_row["CODE"]),
                    "name": str(ds_row["NAME"]),
                    "table_name": str(ds_row["TABLE_NAME"]),
                },
                connector_info=conn_info,
            )

            write_audit_log(
                conn,
                "RECON_INTEGRATION_FLOW",
                flow_id,
                "CREATE",
                ctx.username,
                new_data=serialized,
                now=ref_now,
            )
            return serialized
    except IntegrityError as exc:
        raise ServiceError(
            ErrorCode.FLOW_CODE_EXISTS,
            f"Mã luồng tích hợp '{dto.code}' đã tồn tại.",
        ) from exc


@service
@requires_menu("integrations")
def update_integration_flow(
    ctx: Ctx,
    flow_id: int,
    payload: IntegrationFlowUpdateDTO | Mapping[str, Any],
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Cập nhật Luồng tích hợp, kiểm tra tương thích WRITE_MODE, tính lại NEXT_RUN_AT và ghi audit log."""
    engine = get_recon_engine()
    _require_integration_editor(ctx, engine)
    dto = (
        payload
        if isinstance(payload, IntegrationFlowUpdateDTO)
        else IntegrationFlowUpdateDTO.model_validate(dict(payload))
    )
    ref_now = now_utc if now_utc is not None else utc_now_naive()

    with engine.begin() as conn:
        existing = _load_flow_or_404(conn, flow_id)
        old_serialized = _serialize_flow_row(existing)
        current_ver = int(existing["ROW_VERSION"] or 1)
        if dto.expected_row_version is not None and dto.expected_row_version != current_ver:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Cấu hình luồng tích hợp đã được người khác cập nhật, vui lòng tải lại.",
            )

        eff_source_type = (
            FlowSourceType(str(dto.source_type))
            if dto.source_type is not None
            else FlowSourceType(str(existing["SOURCE_TYPE"]))
        )
        eff_conn_id = (
            dto.api_connector_id
            if dto.api_connector_id is not None
            else (int(existing["API_CONNECTOR_ID"]) if existing["API_CONNECTOR_ID"] is not None else None)
        )
        if eff_source_type == FlowSourceType.REST_API and eff_conn_id is None:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Luồng nguồn REST_API bắt buộc chọn kết nối API (api_connector_id).",
            )

        if dto.source_config is not None:
            if eff_source_type == FlowSourceType.REST_API:
                src_dto = (
                    dto.source_config
                    if isinstance(dto.source_config, RestApiSourceConfigDTO)
                    else RestApiSourceConfigDTO.model_validate(dict(dto.source_config))
                )
                eff_src_cfg = src_dto.model_dump()
            else:
                eff_src_cfg = (
                    dto.source_config.model_dump()
                    if isinstance(dto.source_config, RestApiSourceConfigDTO)
                    else dict(dto.source_config)
                )
        else:
            raw_old_src = existing["SOURCE_CONFIG_JSON"]
            eff_src_cfg = dict(raw_old_src) if isinstance(raw_old_src, Mapping) else {}

        eff_dataset_id = (
            dto.target_dataset_id if dto.target_dataset_id is not None else int(existing["TARGET_DATASET_ID"])
        )
        eff_write_mode = (
            WriteMode(str(dto.write_mode)) if dto.write_mode is not None else WriteMode(str(existing["WRITE_MODE"]))
        )
        eff_dedup = (
            DedupPolicy(str(dto.dedup_policy))
            if dto.dedup_policy is not None
            else DedupPolicy(str(existing["DEDUP_POLICY"]))
        )
        eff_range_mode = (
            RangeMode(str(dto.range_mode)) if dto.range_mode is not None else RangeMode(str(existing["RANGE_MODE"]))
        )

        if dto.field_mapping is not None:
            eff_mapping_dtos = list(dto.field_mapping)
            eff_mapping_json = [m.model_dump(exclude_none=True) for m in eff_mapping_dtos]
        else:
            raw_old_map = existing["FIELD_MAPPING_JSON"]
            old_list = list(raw_old_map) if isinstance(raw_old_map, list) else []
            eff_mapping_dtos = [FieldMappingItemDTO.model_validate(m) for m in old_list]
            eff_mapping_json = old_list

        ds_row, _ = _validate_flow_against_dataset(
            conn,
            dataset_id=eff_dataset_id,
            write_mode=eff_write_mode,
            field_mapping=eff_mapping_dtos,
        )

        conn_info: dict[str, Any] | None = None
        if eff_conn_id is not None:
            c_row = load_connector_or_404(conn, eff_conn_id)
            conn_info = {"code": str(c_row["CODE"]), "name": str(c_row["NAME"])}

        old_sched_enabled = str(existing["SCHEDULE_ENABLED"]).upper() == "Y"
        eff_sched_enabled = dto.schedule_enabled if dto.schedule_enabled is not None else old_sched_enabled
        eff_cron = dto.cron_expr if dto.cron_expr is not None else existing["CRON_EXPR"]

        if eff_sched_enabled:
            if not eff_cron:
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    "Khi bật lịch chạy tự động, bắt buộc cấu hình biểu thức Cron (cron_expr).",
                )
            if (not old_sched_enabled) or (dto.cron_expr is not None) or existing["NEXT_RUN_AT"] is None:
                eff_next_run: datetime | None = next_cron_run_utc_naive(str(eff_cron), ref_now)
            else:
                eff_next_run = existing["NEXT_RUN_AT"]
        else:
            eff_next_run = None

        eff_post_type = (
            PostActionType(str(dto.post_action_type))
            if dto.post_action_type is not None
            else PostActionType(str(existing["POST_ACTION_TYPE"]))
        )
        if eff_post_type == PostActionType.NONE:
            eff_post_cfg_json: dict[str, Any] | None = None
        elif dto.post_action_config is not None:
            dto.post_action_config.validate_for_action(eff_post_type)
            eff_post_cfg_json = dto.post_action_config.model_dump(exclude_none=True)
        else:
            raw_old_post = existing["POST_ACTION_CONFIG_JSON"]
            if not isinstance(raw_old_post, Mapping):
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    f"Hành động sau nạp '{eff_post_type}' yêu cầu khai báo post_action_config.",
                )
            PostActionConfigDTO.model_validate(dict(raw_old_post)).validate_for_action(eff_post_type)
            eff_post_cfg_json = dict(raw_old_post)

        upd_res = conn.execute(
            recon_integration_flow.update()
            .where(
                recon_integration_flow.c.ID == int(flow_id),
                recon_integration_flow.c.ROW_VERSION == current_ver,
            )
            .values(
                NAME=dto.name if dto.name is not None else existing["NAME"],
                DESCRIPTION=(dto.description if dto.description is not None else existing["DESCRIPTION"]),
                SOURCE_TYPE=str(eff_source_type),
                API_CONNECTOR_ID=eff_conn_id,
                SOURCE_CONFIG_JSON=eff_src_cfg,
                TARGET_DATASET_ID=eff_dataset_id,
                WRITE_MODE=str(eff_write_mode),
                DEDUP_POLICY=str(eff_dedup),
                RANGE_MODE=str(eff_range_mode),
                FIELD_MAPPING_JSON=eff_mapping_json,
                SCHEDULE_ENABLED="Y" if eff_sched_enabled else "N",
                CRON_EXPR=eff_cron,
                NEXT_RUN_AT=eff_next_run,
                POST_ACTION_TYPE=str(eff_post_type),
                POST_ACTION_CONFIG_JSON=eff_post_cfg_json,
                IS_ACTIVE=(("Y" if dto.is_active else "N") if dto.is_active is not None else existing["IS_ACTIVE"]),
                UPDATED_BY=ctx.username,
                UPDATED_AT=ref_now,
                ROW_VERSION=current_ver + 1,
            )
        )
        if upd_res.rowcount != 1:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu luồng tích hợp đã thay đổi đồng thời, vui lòng tải lại.",
            )

        updated = _load_flow_or_404(conn, flow_id)
        new_serialized = _serialize_flow_row(
            updated,
            dataset_info={
                "code": str(ds_row["CODE"]),
                "name": str(ds_row["NAME"]),
                "table_name": str(ds_row["TABLE_NAME"]),
            },
            connector_info=conn_info,
        )

        write_audit_log(
            conn,
            "RECON_INTEGRATION_FLOW",
            int(flow_id),
            "UPDATE",
            ctx.username,
            old_data=old_serialized,
            new_data=new_serialized,
            now=ref_now,
        )
        return new_serialized


@service
@requires_menu("integrations")
def dry_run_integration_flow(
    ctx: Ctx,
    flow_id_or_payload: int | IntegrationFlowCreateDTO | Mapping[str, Any],
    *,
    sample_records: Sequence[Mapping[str, Any]] | None = None,
    preview_limit: int = 20,
    allow_loopback_for_test: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
    resolver: ResolverFn | None = None,
) -> dict[str, Any]:
    """Chạy thử (Dry-run) Luồng tích hợp: xem trước tối đa 20 dòng chuẩn hóa + lỗi dòng, KHÔNG ghi DB."""
    engine = get_recon_engine()
    _require_integration_editor(ctx, engine)
    eff_limit = max(1, min(int(preview_limit), 5000))
    now_ref = utc_now_naive()

    with engine.connect() as conn:
        if isinstance(flow_id_or_payload, int):
            flow_row = _load_flow_or_404(conn, flow_id_or_payload)
            source_type = FlowSourceType(str(flow_row["SOURCE_TYPE"]))
            connector_id = int(flow_row["API_CONNECTOR_ID"]) if flow_row["API_CONNECTOR_ID"] is not None else None
            raw_src_cfg = flow_row["SOURCE_CONFIG_JSON"]
            src_cfg = dict(raw_src_cfg) if isinstance(raw_src_cfg, Mapping) else {}
            dataset_id = int(flow_row["TARGET_DATASET_ID"])
            raw_mapping = flow_row["FIELD_MAPPING_JSON"]
        else:
            draft = (
                flow_id_or_payload
                if isinstance(flow_id_or_payload, IntegrationFlowCreateDTO)
                else IntegrationFlowCreateDTO.model_validate(dict(flow_id_or_payload))
            )
            source_type = FlowSourceType(str(draft.source_type))
            connector_id = draft.api_connector_id
            src_cfg = (
                draft.source_config.model_dump()
                if isinstance(draft.source_config, RestApiSourceConfigDTO)
                else dict(draft.source_config)
            )
            dataset_id = draft.target_dataset_id
            raw_mapping = [m.model_dump(exclude_none=True) for m in draft.field_mapping]

        ds_row = _load_dataset_or_404(conn, dataset_id)
        col_rows = _load_dataset_col_rows(conn, dataset_id)

    col_specs = [_col_row_to_spec(c) for c in col_rows]

    raw_list: Sequence[Mapping[str, Any]]
    if sample_records is not None:
        raw_list = list(sample_records)
    elif source_type == FlowSourceType.REST_API:
        if connector_id is None:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Thiếu api_connector_id để chạy thử REST API.")
        fetched = fetch_connector_records(
            connector_id,
            src_cfg,
            template_vars=_build_default_template_vars(now_ref),
            max_pages_override=1,
            max_rows_override=5000,
            allow_loopback_for_test=allow_loopback_for_test,
            opener=opener,
            resolver=resolver,
            engine=engine,
        )
        raw_list = fetched.records
    else:
        raw_list = []

    mapped_records = _map_records_for_flow(raw_list, raw_mapping, col_specs)
    df_str = records_to_polars_df(
        mapped_records,
        columns=[c.col_name for c in col_specs],
        include_row_no=True,
    )
    valid_df, row_errors, rejected_rows, missing_req_cols = validate_and_prepare_dataset_df(df_str, col_specs)

    preview_dicts: list[dict[str, Any]] = []
    if valid_df.height > 0:
        for row in valid_df.head(eff_limit).iter_rows(named=True):
            preview_dicts.append({k: _json_safe_value(v) for k, v in row.items() if k != "__row_no"})

    return {
        "dataset_id": int(ds_row["ID"]),
        "dataset_code": str(ds_row["CODE"]),
        "columns": [c.col_name for c in col_specs],
        "missing_required_columns": missing_req_cols,
        "total_rows": df_str.height,
        "valid_rows": valid_df.height,
        "rejected_rows": rejected_rows,
        "preview_rows": preview_dicts,
        "errors": [e.model_dump() for e in row_errors[:50]],
    }


def _generate_unique_dataset_code(conn: Connection, raw_hint: str) -> str:
    """Sinh mã Dataset hợp lệ <= 20 ký tự (khớp ``^[A-Z][A-Z0-9_]{0,19}$``) chưa tồn tại trong DB."""
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", raw_hint.strip()).strip("_").upper()
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    if cleaned.startswith("FLOW_"):
        cleaned = cleaned[5:]
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"API_{cleaned}" if cleaned else "API_DATA"
    if not cleaned.startswith("DS_"):
        cleaned = f"DS_{cleaned}"
    base = cleaned[:17] if len(cleaned) > 20 else cleaned
    candidate = base[:20]

    existing_codes = {str(r[0]) for r in conn.execute(select(recon_dataset.c.CODE)).all()}
    suffix = 2
    while candidate in existing_codes:
        tag = f"_{suffix}"
        candidate = f"{base[: 20 - len(tag)]}{tag}"
        suffix += 1
    return candidate


@service
@requires_menu("integrations")
def discover_and_prepare_rest_flow(
    ctx: Ctx,
    *,
    api_connector_id: int,
    source_config: RestApiSourceConfigDTO | Mapping[str, Any],
    target_dataset_id: int | None = None,
    flow_code_hint: str | None = None,
    flow_name_hint: str | None = None,
    write_mode: str = "APPEND",
    field_mapping: Sequence[Mapping[str, Any]] | None = None,
    auto_create_dataset: bool = True,
    preview_limit: int = 20,
    allow_loopback_for_test: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
    resolver: ResolverFn | None = None,
) -> dict[str, Any]:
    """Gọi thử REST API trực tiếp từ biểu mẫu, tự nhận diện JSONPath mảng dữ liệu và tự khởi tạo bảng Dataset đích (nếu chưa chọn)."""
    engine = get_recon_engine()
    _require_integration_editor(ctx, engine)
    eff_limit = max(1, min(int(preview_limit), 5000))
    now_ref = utc_now_naive()

    try:
        src_dto = (
            source_config
            if isinstance(source_config, RestApiSourceConfigDTO)
            else RestApiSourceConfigDTO.model_validate(dict(source_config))
        )
    except Exception as exc:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Cấu hình nguồn REST API không hợp lệ: {exc}") from exc

    with engine.connect() as conn:
        conn_row = load_connector_or_404(conn, int(api_connector_id))

    fetched = fetch_connector_records(
        int(api_connector_id),
        src_dto,
        template_vars=_build_default_template_vars(now_ref),
        max_pages_override=1,
        max_rows_override=5000,
        allow_loopback_for_test=allow_loopback_for_test,
        opener=opener,
        resolver=resolver,
        engine=engine,
    )
    discovered_path = fetched.resolved_records_path or src_dto.records_json_path

    created_new_dataset = False
    eff_mapping: list[dict[str, Any]] = [dict(m) for m in field_mapping] if field_mapping else []

    if target_dataset_id is None:
        if not auto_create_dataset:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Vui lòng chọn Dataset đích trước khi xem trước.",
            )
        if not fetched.records:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"API kết nối thành công (JSONPath: {discovered_path}) nhưng trả về 0 bản ghi nên chưa thể tự suy luận cấu trúc cột Dataset. "
                "Vui lòng điều chỉnh điều kiện lọc để có ít nhất 1 bản ghi mẫu, hoặc chọn Dataset có sẵn.",
            )
        inferred_cols, inferred_map = infer_dataset_schema_from_records(fetched.records)
        if not inferred_cols:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Bản ghi mẫu từ API không chứa trường thuộc tính nào để khởi tạo cột Dataset.",
            )

        with engine.connect() as conn:
            hint_token = (
                (flow_code_hint or "").strip()
                or src_dto.endpoint_path.strip("/").split("/")[-1]
                or str(conn_row["CODE"])
            )
            new_ds_code = _generate_unique_dataset_code(conn, hint_token)

        new_ds_name = (
            f"Dataset tự động — {flow_name_hint.strip()}"
            if flow_name_hint and flow_name_hint.strip()
            else f"Dataset API {new_ds_code}"
        )[:200]
        wm_upper = str(write_mode or "APPEND").strip().upper()
        safe_default_wm = wm_upper if wm_upper in ("APPEND", "TRUNCATE_LOAD") else "APPEND"

        ds_create_res = create_dataset(
            ctx,
            {
                "code": new_ds_code,
                "name": new_ds_name,
                "description": f"Khởi tạo tự động từ kết nối REST API {conn_row['CODE']} ({src_dto.method} {src_dto.endpoint_path})",
                "default_write_mode": safe_default_wm,
                "columns": inferred_cols,
            },
        )
        if not ds_create_res.ok or not ds_create_res.data:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                ds_create_res.message or "Không thể tự động khởi tạo bảng Dataset đích.",
            )
        eff_dataset_id = int(ds_create_res.data["id"])
        created_new_dataset = True
        if not eff_mapping:
            eff_mapping = inferred_map
    else:
        eff_dataset_id = int(target_dataset_id)

    with engine.connect() as conn:
        ds_row = _load_dataset_or_404(conn, eff_dataset_id)
        col_rows = _load_dataset_col_rows(conn, eff_dataset_id)

    col_specs = [_col_row_to_spec(c) for c in col_rows]
    mapped_records = _map_records_for_flow(fetched.records, eff_mapping, col_specs)
    df_str = records_to_polars_df(
        mapped_records,
        columns=[c.col_name for c in col_specs],
        include_row_no=True,
    )
    valid_df, row_errors, rejected_rows, missing_req_cols = validate_and_prepare_dataset_df(df_str, col_specs)

    preview_dicts: list[dict[str, Any]] = []
    if valid_df.height > 0:
        for row in valid_df.head(eff_limit).iter_rows(named=True):
            preview_dicts.append({k: _json_safe_value(v) for k, v in row.items() if k != "__row_no"})

    return {
        "dataset_id": eff_dataset_id,
        "dataset_code": str(ds_row["CODE"]),
        "dataset_table": str(ds_row["TABLE_NAME"]),
        "created_new_dataset": created_new_dataset,
        "discovered_records_path": discovered_path,
        "inferred_field_mapping": eff_mapping,
        "columns": [c.col_name for c in col_specs],
        "missing_required_columns": missing_req_cols,
        "total_rows": df_str.height,
        "valid_rows": valid_df.height,
        "rejected_rows": rejected_rows,
        "preview_rows": preview_dicts,
        "errors": [e.model_dump() for e in row_errors[:50]],
    }


def _infer_webhook_columns_from_mapping(
    field_mapping: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Suy luận danh sách cột Dataset từ mảng ``field_mapping`` [{source, target}] cho luồng WEBHOOK."""
    numeric_tokens = ("AMOUNT", "AMT", "TOTAL", "PRICE", "QTY", "QUANTITY", "COST", "FEE", "TAX", "BALANCE")
    validated_items = [FieldMappingItemDTO.model_validate(dict(m)) for m in field_mapping]
    seen_targets: set[str] = set()
    cols: list[dict[str, Any]] = []
    norm_map: list[dict[str, Any]] = []
    for idx, item in enumerate(validated_items):
        if item.target in seen_targets:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Cột đích Dataset '{item.target}' bị ánh xạ trùng lặp trong field_mapping.",
            )
        seen_targets.add(item.target)
        t_up = item.target.upper()
        is_num = any(t_up == tok or t_up.endswith(f"_{tok}") for tok in numeric_tokens)
        col_def: dict[str, Any] = {
            "col_name": item.target,
            "label": item.target,
            "data_type": "NUMBER" if is_num else "STRING",
            "is_required": False,
            "is_business_key": False,
            "source_header": item.source[:200],
            "display_order": (idx + 1) * 10,
        }
        if is_num:
            col_def["precision"] = 28
            col_def["scale"] = 6
        else:
            col_def["max_length"] = 500
        cols.append(col_def)
        norm_map.append(item.model_dump(exclude_none=True))
    return cols, norm_map


@service
@requires_menu("integrations")
def discover_and_prepare_webhook_flow(
    ctx: Ctx,
    *,
    target_dataset_id: int | None = None,
    flow_code_hint: str | None = None,
    flow_name_hint: str | None = None,
    write_mode: str = "APPEND",
    records_json_path: str = "AUTO",
    field_mapping: Sequence[Mapping[str, Any]] | None = None,
    sample_records: Sequence[Mapping[str, Any]] | None = None,
    auto_create_dataset: bool = True,
) -> dict[str, Any]:
    """Tự khởi tạo bảng Dataset đích (hoặc kiểm tra khớp cột) cho luồng nguồn WEBHOOK mà không cần REST API Connector."""
    engine = get_recon_engine()
    _require_integration_editor(ctx, engine)

    created_new_dataset = False
    eff_mapping: list[dict[str, Any]] = [dict(m) for m in field_mapping] if field_mapping else []
    rec_path_clean = (records_json_path or "AUTO").strip() or "AUTO"

    if target_dataset_id is None:
        if not auto_create_dataset:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Vui lòng chọn Dataset đích.")

        inferred_cols: list[dict[str, Any]] = []
        if eff_mapping:
            try:
                inferred_cols, eff_mapping = _infer_webhook_columns_from_mapping(eff_mapping)
            except ServiceError:
                raise
            except Exception as exc:
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    f"Ánh xạ trường dữ liệu không hợp lệ: {exc}",
                ) from exc
        elif sample_records:
            inferred_cols, inferred_map = infer_dataset_schema_from_records(list(sample_records))
            eff_mapping = inferred_map

        if not inferred_cols:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                'Với luồng WEBHOOK chưa chọn Dataset đích, vui lòng nhập Ánh xạ trường dữ liệu (ví dụ [{"source": "$.doc_no", "target": "DOC_NO"}]) để hệ thống tự sinh bảng Dataset.',
            )

        with engine.connect() as conn:
            hint_token = (flow_code_hint or "").strip() or "WEBHOOK_DATA"
            new_ds_code = _generate_unique_dataset_code(conn, hint_token)

        new_ds_name = (
            f"Dataset Webhook — {flow_name_hint.strip()}"
            if flow_name_hint and flow_name_hint.strip()
            else f"Dataset Webhook {new_ds_code}"
        )[:200]
        wm_upper = str(write_mode or "APPEND").strip().upper()
        safe_default_wm = wm_upper if wm_upper in ("APPEND", "TRUNCATE_LOAD") else "APPEND"

        ds_create_res = create_dataset(
            ctx,
            {
                "code": new_ds_code,
                "name": new_ds_name,
                "description": f"Khởi tạo tự động cho luồng Inbound Webhook {flow_code_hint or new_ds_code}",
                "default_write_mode": safe_default_wm,
                "columns": inferred_cols,
            },
        )
        if not ds_create_res.ok or not ds_create_res.data:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                ds_create_res.message or "Không thể tự động khởi tạo bảng Dataset đích cho Webhook.",
            )
        eff_dataset_id = int(ds_create_res.data["id"])
        created_new_dataset = True
    else:
        eff_dataset_id = int(target_dataset_id)

    with engine.connect() as conn:
        ds_row = _load_dataset_or_404(conn, eff_dataset_id)
        col_rows = _load_dataset_col_rows(conn, eff_dataset_id)

    col_specs = [_col_row_to_spec(c) for c in col_rows]
    preview_dicts: list[dict[str, Any]] = []
    total_r = 0
    valid_r = 0
    rej_r = 0
    missing_req: list[str] = []
    row_err_dicts: list[dict[str, Any]] = []
    if sample_records:
        mapped_records = _map_records_for_flow(list(sample_records), eff_mapping, col_specs)
        df_str = records_to_polars_df(
            mapped_records,
            columns=[c.col_name for c in col_specs],
            include_row_no=True,
        )
        valid_df, row_errors, rej_r, missing_req = validate_and_prepare_dataset_df(df_str, col_specs)
        total_r = df_str.height
        valid_r = valid_df.height
        row_err_dicts = [e.model_dump() for e in row_errors[:50]]
        if valid_df.height > 0:
            for row in valid_df.head(500).iter_rows(named=True):
                preview_dicts.append({k: _json_safe_value(v) for k, v in row.items() if k != "__row_no"})

    return {
        "dataset_id": eff_dataset_id,
        "dataset_code": str(ds_row["CODE"]),
        "dataset_table": str(ds_row["TABLE_NAME"]),
        "created_new_dataset": created_new_dataset,
        "discovered_records_path": rec_path_clean,
        "inferred_field_mapping": eff_mapping,
        "columns": [c.col_name for c in col_specs],
        "missing_required_columns": missing_req,
        "total_rows": total_r,
        "valid_rows": valid_r,
        "rejected_rows": rej_r,
        "preview_rows": preview_dicts,
        "errors": row_err_dicts,
    }


@service
@requires_menu("integrations")
def fetch_flow_raw_json_preview(
    ctx: Ctx,
    *,
    api_connector_id: int,
    source_config: RestApiSourceConfigDTO | Mapping[str, Any],
    allow_loopback_for_test: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
    resolver: ResolverFn | None = None,
) -> dict[str, Any]:
    """Gọi thử 1 trang API nguồn của Luồng tích hợp và trả JSON kết quả gốc (để kiểm tra cấu trúc phản hồi)."""
    import json as _json

    engine = get_recon_engine()
    _require_integration_editor(ctx, engine)
    now_ref = utc_now_naive()

    try:
        src_dto = (
            source_config
            if isinstance(source_config, RestApiSourceConfigDTO)
            else RestApiSourceConfigDTO.model_validate(dict(source_config))
        )
    except Exception as exc:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Cấu hình nguồn REST API không hợp lệ: {exc}") from exc

    page_info = fetch_connector_single_raw_page(
        int(api_connector_id),
        src_dto,
        template_vars=_build_default_template_vars(now_ref),
        allow_loopback_for_test=allow_loopback_for_test,
        opener=opener,
        resolver=resolver,
        engine=engine,
    )
    raw_payload = page_info["payload"]

    disc_path: str | None = None
    rec_cnt = 0
    try:
        if src_dto.records_json_path.upper() in ("AUTO", "$AUTO"):
            disc_path, recs = discover_records_json_path(raw_payload)
            rec_cnt = len(recs)
        else:
            recs = extract_records(raw_payload, src_dto.records_json_path)
            disc_path = src_dto.records_json_path
            rec_cnt = len(recs)
    except ValueError:
        disc_path = None
        rec_cnt = 0

    safe_payload = mask_secrets_in_json_preview(raw_payload)
    json_str = _json.dumps(safe_payload, ensure_ascii=False, indent=2, default=str)
    truncated = len(json_str) > 65536
    if truncated:
        json_str = json_str[:65536] + "\n... [Đã cắt bớt hiển thị ở mức 64 KB]"

    return {
        "target_url": page_info["target_url"],
        "method": page_info["method"],
        "status_code": page_info["status_code"],
        "elapsed_ms": page_info["elapsed_ms"],
        "discovered_records_path": disc_path,
        "record_count": rec_cnt,
        "truncated": truncated,
        "json_text": json_str,
    }


@service
@requires_menu("integrations")
def run_integration_flow_now(
    ctx: Ctx,
    flow_id: int,
    *,
    range_from: date | datetime | str | None = None,
    range_to: date | datetime | str | None = None,
    allow_loopback_for_test: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
    resolver: ResolverFn | None = None,
    retry_backoff_base: float | None = None,
) -> dict[str, Any]:
    """Thực thi tức thời (hoặc Replay) một Luồng tích hợp REST_API có kiểm soát khóa chống chạy trùng."""
    engine = get_recon_engine()
    _require_integration_editor(ctx, engine)
    now_ref = utc_now_naive()

    with engine.connect() as conn:
        flow_row = _load_flow_or_404(conn, flow_id)
        if str(flow_row["IS_ACTIVE"]).upper() != "Y":
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Luồng tích hợp '{flow_row['CODE']}' đang bị vô hiệu hóa.",
            )

    if str(flow_row["SOURCE_TYPE"]).upper() != FlowSourceType.REST_API:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Chỉ luồng nguồn REST_API mới hỗ trợ kéo dữ liệu trực tiếp (luồng hiện tại: {flow_row['SOURCE_TYPE']}).",
        )

    fid_int = int(flow_id)
    holder_tag = f"manual:{os.getpid()}:{ctx.username}"[:100]
    if not _acquire_flow_lock(engine, fid_int, holder_tag, now_ref):
        with _ACTIVE_MANUAL_RUNS_LOCK:
            live_prog = dict(_ACTIVE_MANUAL_RUNS.get(fid_int) or {})
        if live_prog:
            p_cnt = live_prog.get("pages_fetched", live_prog.get("pages", 0))
            r_cnt = live_prog.get("rows_fetched", live_prog.get("rows", 0))
            raise ServiceError(
                ErrorCode.FLOW_LOCKED,
                f"Luồng '{flow_row['CODE']}' đang kéo dữ liệu nền (đã tải trang {p_cnt} — {r_cnt} dòng). "
                "Vui lòng đợi hoàn tất rồi bấm Làm mới toàn trang.",
            )
        raise ServiceError(
            ErrorCode.FLOW_LOCKED,
            f"Luồng tích hợp '{flow_row['CODE']}' đang được thực thi bởi tiến trình khác.",
        )

    try:
        return _run_rest_flow_with_online_trace(
            engine,
            flow_row=flow_row,
            actor=ctx.username,
            source_ref=f"MANUAL:{flow_row['CODE']}",
            now_utc=now_ref,
            range_from=range_from,
            range_to=range_to,
            allow_loopback_for_test=allow_loopback_for_test,
            opener=opener,
            resolver=resolver,
            retry_backoff_base=retry_backoff_base,
        )
    finally:
        with _ACTIVE_MANUAL_RUNS_LOCK:
            _ACTIVE_MANUAL_RUNS.pop(fid_int, None)
        _release_flow_lock(engine, fid_int)


@service
@requires_menu("integrations")
def start_integration_flow_async(
    ctx: Ctx,
    flow_id: int,
    *,
    range_from: date | datetime | str | None = None,
    range_to: date | datetime | str | None = None,
    allow_loopback_for_test: bool = False,
    opener: urllib.request.OpenerDirector | None = None,
    resolver: ResolverFn | None = None,
    retry_backoff_base: float | None = None,
) -> dict[str, Any]:
    """Khởi chạy bất đồng bộ Luồng tích hợp REST_API trên luồng nền và trả ngay ``batch_id`` để UI theo dõi tiến độ."""
    engine = get_recon_engine()
    _require_integration_editor(ctx, engine)
    now_ref = utc_now_naive()

    with engine.connect() as conn:
        flow_row = _load_flow_or_404(conn, flow_id)
        if str(flow_row["IS_ACTIVE"]).upper() != "Y":
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Luồng tích hợp '{flow_row['CODE']}' đang bị vô hiệu hóa.",
            )
        if str(flow_row["SOURCE_TYPE"]).upper() != FlowSourceType.REST_API:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Chỉ luồng nguồn REST_API mới hỗ trợ kéo dữ liệu trực tiếp (luồng hiện tại: {flow_row['SOURCE_TYPE']}).",
            )
        if flow_row["API_CONNECTOR_ID"] is None:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Luồng REST_API chưa cấu hình api_connector_id.")
        conn_row = load_connector_or_404(conn, int(flow_row["API_CONNECTOR_ID"]))
        if str(conn_row["IS_ACTIVE"]).upper() != "Y":
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Kết nối REST API '{conn_row['CODE']}' đang bị vô hiệu hóa.",
            )
        ds_row = _load_dataset_or_404(conn, int(flow_row["TARGET_DATASET_ID"]))
        if str(ds_row["IS_ACTIVE"]).upper() != "Y":
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Dataset '{ds_row['CODE']}' đang bị vô hiệu hóa.",
            )

    fid_int = int(flow_id)
    flow_code = str(flow_row["CODE"])
    holder_tag = f"manual:{os.getpid()}:{ctx.username}"[:100]
    if not _acquire_flow_lock(engine, fid_int, holder_tag, now_ref):
        with _ACTIVE_MANUAL_RUNS_LOCK:
            live_prog = dict(_ACTIVE_MANUAL_RUNS.get(fid_int) or {})
        if live_prog:
            p_cnt = live_prog.get("pages_fetched", live_prog.get("pages", 0))
            r_cnt = live_prog.get("rows_fetched", live_prog.get("rows", 0))
            raise ServiceError(
                ErrorCode.FLOW_LOCKED,
                f"Luồng '{flow_code}' đang kéo dữ liệu nền (đã tải trang {p_cnt} — {r_cnt} dòng). "
                "Vui lòng đợi hoàn tất.",
                details={"batch_id": live_prog.get("batch_id")},
            )
        raise ServiceError(
            ErrorCode.FLOW_LOCKED,
            f"Luồng tích hợp '{flow_code}' đang được thực thi bởi tiến trình khác.",
        )

    raw_src_cfg = flow_row["SOURCE_CONFIG_JSON"]
    src_cfg = dict(raw_src_cfg) if isinstance(raw_src_cfg, Mapping) else {}
    tpl_vars = _build_default_template_vars(now_ref)
    if range_from is not None:
        tpl_vars["from_date"] = str(range_from)[:10]
        tpl_vars["from_datetime"] = str(range_from)
    if range_to is not None:
        tpl_vars["to_date"] = str(range_to)[:10]
        tpl_vars["to_datetime"] = str(range_to)
    req_meta = _build_flow_request_meta(src_cfg, tpl_vars)

    try:
        batch_id = _create_processing_flow_batch(
            engine,
            flow_row=flow_row,
            actor=ctx.username,
            source_ref=f"MANUAL:{flow_code}",
            request_meta=req_meta,
            range_from=range_from,
            range_to=range_to,
            now_utc=now_ref,
        )
    except Exception:
        _release_flow_lock(engine, fid_int)
        raise

    started_mono = _time.monotonic()
    cancel_ev = threading.Event()
    holder_with_batch = f"manual:{os.getpid()}:{batch_id}:{ctx.username}"[:100]
    with engine.begin() as lock_upd_conn:
        lock_upd_conn.execute(
            recon_integration_flow.update()
            .where(recon_integration_flow.c.ID == fid_int)
            .values(LOCKED_BY=holder_with_batch)
        )
    with _ACTIVE_MANUAL_RUNS_LOCK:
        _ACTIVE_MANUAL_RUNS[fid_int] = {
            "batch_id": batch_id,
            "flow_id": fid_int,
            "flow_code": flow_code,
            "actor": ctx.username,
            "cancel_event": cancel_ev,
            "pages": 0,
            "rows": 0,
            "pages_fetched": 0,
            "total_pages_hint": None,
            "rows_fetched": 0,
            "total_records_hint": None,
            "inserted_rows": 0,
            "updated_rows": 0,
            "rejected_rows": 0,
            "started_mono": started_mono,
            "status": "PROCESSING",
            "error_message": None,
            "live_logs": [],
            "in_flight_by_seq": {},
            "flushed_seq": 0,
        }

    actor_name = ctx.username

    def _background_runner() -> None:
        try:
            _run_rest_flow_with_online_trace(
                engine,
                flow_row=flow_row,
                actor=actor_name,
                source_ref=f"MANUAL:{flow_code}",
                now_utc=now_ref,
                existing_batch_id=batch_id,
                range_from=range_from,
                range_to=range_to,
                allow_loopback_for_test=allow_loopback_for_test,
                opener=opener,
                resolver=resolver,
                retry_backoff_base=retry_backoff_base,
            )
        except ServiceError as svc_err:
            with engine.begin() as err_conn:
                st_row = err_conn.execute(
                    select(recon_ingest_batch.c.STATUS).where(recon_ingest_batch.c.ID == batch_id)
                ).first()
                cur_st = str(st_row[0]).upper() if st_row is not None else ""
                if cur_st == "PROCESSING":
                    err_conn.execute(
                        recon_ingest_batch.update()
                        .where(recon_ingest_batch.c.ID == batch_id)
                        .values(
                            STATUS="FAILED",
                            ERROR_CODE=str(svc_err.code)[:60],
                            ERROR_MESSAGE=svc_err.message[:1000],
                            FINISHED_AT=utc_now_naive(),
                        )
                    )
                elif cur_st == "DONE":
                    err_conn.execute(
                        recon_ingest_batch.update()
                        .where(recon_ingest_batch.c.ID == batch_id)
                        .values(
                            ERROR_CODE=str(svc_err.code)[:60],
                            ERROR_MESSAGE=f"Nạp dữ liệu xong nhưng Post-Action lỗi: {svc_err.message}"[:1000],
                        )
                    )
        except Exception as exc:
            with engine.begin() as err_conn:
                err_conn.execute(
                    recon_ingest_batch.update()
                    .where(
                        recon_ingest_batch.c.ID == batch_id,
                        recon_ingest_batch.c.STATUS == "PROCESSING",
                    )
                    .values(
                        STATUS="FAILED",
                        ERROR_CODE=str(ErrorCode.INTERNAL_ERROR),
                        ERROR_MESSAGE=f"Lỗi không mong đợi khi thực thi nền: {exc}"[:1000],
                        FINISHED_AT=utc_now_naive(),
                    )
                )
        finally:
            with _ACTIVE_MANUAL_RUNS_LOCK:
                cur_active = _ACTIVE_MANUAL_RUNS.get(fid_int)
                if cur_active is not None and int(cur_active.get("batch_id") or -1) == batch_id:
                    _ACTIVE_MANUAL_RUNS.pop(fid_int, None)
            _release_flow_lock(engine, fid_int, expected_holder=holder_with_batch)

    worker_thread = threading.Thread(
        target=_background_runner,
        name=f"recon-flow-async-{fid_int}-{batch_id}",
        daemon=True,
    )
    worker_thread.start()

    return {
        "batch_id": batch_id,
        "flow_id": fid_int,
        "flow_code": flow_code,
        "status": "PROCESSING",
    }


def _find_live_state_by_batch_id(batch_id: int) -> dict[str, Any] | None:
    bid = int(batch_id)
    with _ACTIVE_MANUAL_RUNS_LOCK:
        for state in _ACTIVE_MANUAL_RUNS.values():
            if int(state.get("batch_id") or -1) == bid:
                return {
                    **state,
                    "live_logs": [dict(it) for it in state.get("live_logs", [])],
                    "in_flight_by_seq": {int(k): dict(v) for k, v in state.get("in_flight_by_seq", {}).items()},
                }
    return None


@service
@requires_menu("integrations")
def get_flow_run_progress(ctx: Ctx, batch_id: int) -> dict[str, Any]:
    """Đọc tiến độ thời gian thực của lần chạy luồng tích hợp (từ bộ nhớ live kết hợp ``RECON_INGEST_BATCH``)."""
    _ = ctx
    bid = int(batch_id)
    engine = get_recon_engine()
    live = _find_live_state_by_batch_id(bid)

    with engine.connect() as conn:
        batch_row = conn.execute(select(recon_ingest_batch).where(recon_ingest_batch.c.ID == bid)).mappings().first()
        if batch_row is None:
            raise ServiceError(
                ErrorCode.INGEST_BATCH_NOT_FOUND,
                f"Không tìm thấy đợt thực thi luồng với batch_id={bid}.",
            )
        flow_id_val = int(batch_row["FLOW_ID"]) if batch_row["FLOW_ID"] is not None else 0
        flow_code = ""
        if flow_id_val:
            f_row = conn.execute(
                select(recon_integration_flow.c.CODE).where(recon_integration_flow.c.ID == flow_id_val)
            ).first()
            if f_row is not None:
                flow_code = str(f_row[0])

    db_status = str(batch_row["STATUS"] or "PROCESSING").upper()
    if live is not None and db_status == "PROCESSING":
        status = str(live.get("status") or db_status).upper()
        pages_fetched = int(live.get("pages_fetched") or batch_row["PAGES_FETCHED"] or 0)
        total_pages = (
            int(live["total_pages_hint"])
            if live.get("total_pages_hint") is not None
            else (int(batch_row["TOTAL_PAGES_HINT"]) if batch_row["TOTAL_PAGES_HINT"] is not None else None)
        )
        rows_fetched = int(live.get("rows_fetched") or batch_row["TOTAL_ROWS"] or 0)
        total_records = (
            int(live["total_records_hint"])
            if live.get("total_records_hint") is not None
            else (int(batch_row["TOTAL_RECORDS_HINT"]) if batch_row["TOTAL_RECORDS_HINT"] is not None else None)
        )
        inserted_rows = int(live.get("inserted_rows") or batch_row["INSERTED_ROWS"] or 0)
        updated_rows = int(live.get("updated_rows") or batch_row["UPDATED_ROWS"] or 0)
        rejected_rows = int(live.get("rejected_rows") or batch_row["REJECTED_ROWS"] or 0)
        elapsed_sec = round(max(0.0, _time.monotonic() - float(live["started_mono"])), 2)
        error_message = live.get("error_message") or batch_row["ERROR_MESSAGE"]
        if not flow_code and live.get("flow_code"):
            flow_code = str(live["flow_code"])
    else:
        status = db_status
        pages_fetched = int(batch_row["PAGES_FETCHED"] or 0)
        total_pages = int(batch_row["TOTAL_PAGES_HINT"]) if batch_row["TOTAL_PAGES_HINT"] is not None else None
        rows_fetched = int(batch_row["TOTAL_ROWS"] or 0)
        total_records = int(batch_row["TOTAL_RECORDS_HINT"]) if batch_row["TOTAL_RECORDS_HINT"] is not None else None
        inserted_rows = int(batch_row["INSERTED_ROWS"] or 0)
        updated_rows = int(batch_row["UPDATED_ROWS"] or 0)
        rejected_rows = int(batch_row["REJECTED_ROWS"] or 0)
        started_dt = batch_row["STARTED_AT"]
        finished_dt = batch_row["FINISHED_AT"]
        if isinstance(started_dt, datetime) and isinstance(finished_dt, datetime):
            elapsed_sec = round(max(0.0, (finished_dt - started_dt).total_seconds()), 2)
        elif isinstance(started_dt, datetime):
            elapsed_sec = round(max(0.0, (utc_now_naive() - started_dt).total_seconds()), 2)
        else:
            elapsed_sec = 0.0
        error_message = batch_row["ERROR_MESSAGE"]

    percent: float | None = None
    if status == "DONE":
        percent = 100.0
    elif total_pages is not None and total_pages > 0:
        percent = round(min(99.0, (pages_fetched / total_pages) * 100.0), 1)
    elif total_records is not None and total_records > 0:
        percent = round(min(99.0, (rows_fetched / total_records) * 100.0), 1)

    return {
        "batch_id": bid,
        "flow_id": flow_id_val,
        "flow_code": flow_code,
        "status": status,
        "pages_fetched": pages_fetched,
        "total_pages": total_pages,
        "rows_fetched": rows_fetched,
        "total_records": total_records,
        "inserted_rows": inserted_rows,
        "updated_rows": updated_rows,
        "rejected_rows": rejected_rows,
        "elapsed_sec": elapsed_sec,
        "percent": percent,
        "error_message": error_message,
    }


@service
@requires_menu("integrations")
def list_flow_executions(
    ctx: Ctx,
    *,
    flow_id: int | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Liệt kê lịch sử các đợt thực thi luồng tích hợp (từ RECON_INGEST_BATCH có FLOW_ID)."""
    _ = ctx
    eff_limit = max(1, min(int(limit), 200))
    engine = get_recon_engine()
    with _ACTIVE_MANUAL_RUNS_LOCK:
        live_by_batch: dict[int, dict[str, Any]] = {
            int(st["batch_id"]): dict(st) for st in _ACTIVE_MANUAL_RUNS.values() if st.get("batch_id") is not None
        }

    with engine.connect() as conn:
        stmt = (
            select(recon_ingest_batch)
            .where(recon_ingest_batch.c.FLOW_ID.is_not(None))
            .order_by(recon_ingest_batch.c.ID.desc())
            .limit(eff_limit)
        )
        if flow_id is not None:
            stmt = stmt.where(recon_ingest_batch.c.FLOW_ID == int(flow_id))
        rows = conn.execute(stmt).mappings().all()

        flow_map: dict[int, tuple[str, str]] = {}
        ds_map: dict[int, tuple[str, str]] = {}
        if rows:
            fids = sorted({int(r["FLOW_ID"]) for r in rows if r["FLOW_ID"] is not None})
            if fids:
                for f in (
                    conn.execute(
                        select(
                            recon_integration_flow.c.ID,
                            recon_integration_flow.c.CODE,
                            recon_integration_flow.c.NAME,
                        ).where(recon_integration_flow.c.ID.in_(fids))
                    )
                    .mappings()
                    .all()
                ):
                    flow_map[int(f["ID"])] = (str(f["CODE"]), str(f["NAME"]))

            dids = sorted({int(r["DATASET_ID"]) for r in rows})
            for d in (
                conn.execute(
                    select(
                        recon_dataset.c.ID,
                        recon_dataset.c.CODE,
                        recon_dataset.c.NAME,
                    ).where(recon_dataset.c.ID.in_(dids))
                )
                .mappings()
                .all()
            ):
                ds_map[int(d["ID"])] = (str(d["CODE"]), str(d["NAME"]))

    out: list[dict[str, Any]] = []
    for r in rows:
        bid = int(r["ID"])
        b = _serialize_flow_execution_row(r, live_state=live_by_batch.get(bid))
        fid = b["flow_id"]
        if fid is not None and fid in flow_map:
            b["flow_code"], b["flow_name"] = flow_map[fid]
        did = b["dataset_id"]
        if did in ds_map:
            b["dataset_code"], b["dataset_name"] = ds_map[did]
        out.append(b)
    return out


@service
@requires_menu("integrations")
def get_flow_execution_detail(ctx: Ctx, batch_id: int) -> dict[str, Any]:
    """Lấy chi tiết đợt thực thi ``batch_id`` kèm toàn bộ nhật ký request con (hợp nhất DB + RAM live nếu đang chạy)."""
    _ = ctx
    bid = int(batch_id)
    engine = get_recon_engine()
    live = _find_live_state_by_batch_id(bid)

    with engine.connect() as conn:
        batch_row = conn.execute(select(recon_ingest_batch).where(recon_ingest_batch.c.ID == bid)).mappings().first()
        if batch_row is None:
            raise ServiceError(
                ErrorCode.INGEST_BATCH_NOT_FOUND,
                f"Không tìm thấy đợt thực thi luồng với batch_id={bid}.",
            )

        flow_code: str | None = None
        flow_name: str | None = None
        if batch_row["FLOW_ID"] is not None:
            f_row = (
                conn.execute(
                    select(recon_integration_flow.c.CODE, recon_integration_flow.c.NAME).where(
                        recon_integration_flow.c.ID == int(batch_row["FLOW_ID"])
                    )
                )
                .mappings()
                .first()
            )
            if f_row is not None:
                flow_code = str(f_row["CODE"])
                flow_name = str(f_row["NAME"])

        ds_row = (
            conn.execute(
                select(recon_dataset.c.CODE, recon_dataset.c.NAME).where(
                    recon_dataset.c.ID == int(batch_row["DATASET_ID"])
                )
            )
            .mappings()
            .first()
        )

        log_rows = (
            conn.execute(
                select(recon_flow_request_log)
                .where(recon_flow_request_log.c.BATCH_ID == bid)
                .order_by(recon_flow_request_log.c.SEQ_NO.asc(), recon_flow_request_log.c.ID.asc())
            )
            .mappings()
            .all()
        )

    detail = _serialize_flow_execution_row(batch_row, live_state=live)
    detail["flow_code"] = flow_code
    detail["flow_name"] = flow_name
    detail["dataset_code"] = str(ds_row["CODE"]) if ds_row is not None else None
    detail["dataset_name"] = str(ds_row["NAME"]) if ds_row is not None else None

    body_val = detail["request_meta"].get("body_json")
    if body_val is not None:
        detail["request_body_pretty"] = (
            json.dumps(body_val, ensure_ascii=False, indent=2, default=str)
            if isinstance(body_val, (Mapping, list))
            else str(body_val)
        )
    else:
        detail["request_body_pretty"] = ""

    merged_by_seq: dict[int, dict[str, Any]] = {}
    for lr in log_rows:
        ser = _serialize_request_log_item(lr)
        merged_by_seq[int(ser["seq_no"])] = ser

    if live is not None:
        for ram_item in live.get("live_logs", []):
            ser_ram = _serialize_request_log_item(ram_item)
            s_no = int(ser_ram["seq_no"])
            if s_no not in merged_by_seq:
                merged_by_seq[s_no] = ser_ram
        for s_no_inf, inf_item in sorted(live.get("in_flight_by_seq", {}).items()):
            if int(s_no_inf) not in merged_by_seq:
                merged_by_seq[int(s_no_inf)] = _serialize_request_log_item(inf_item)

    detail["request_logs"] = [merged_by_seq[k] for k in sorted(merged_by_seq)]
    return detail


@service
@requires_menu("integrations")
def list_running_flow_jobs(ctx: Ctx) -> list[dict[str, Any]]:
    """Liệt kê tất cả tiến trình luồng tích hợp đang chạy hoặc đang bị treo khóa (PROCESSING / QUEUED / LOCKED_BY)."""
    _ = ctx
    engine = get_recon_engine()
    now_utc = utc_now_naive()
    stale_before = now_utc - timedelta(minutes=_FLOW_LOCK_STALE_MINUTES)

    with _ACTIVE_MANUAL_RUNS_LOCK:
        live_by_flow: dict[int, dict[str, Any]] = {int(fid): dict(st) for fid, st in _ACTIVE_MANUAL_RUNS.items()}
        live_by_batch: dict[int, dict[str, Any]] = {
            int(st["batch_id"]): dict(st) for st in _ACTIVE_MANUAL_RUNS.values() if st.get("batch_id") is not None
        }

    with engine.connect() as conn:
        active_batches = (
            conn.execute(
                select(recon_ingest_batch)
                .where(
                    recon_ingest_batch.c.FLOW_ID.is_not(None),
                    recon_ingest_batch.c.STATUS.in_(["QUEUED", "PROCESSING"]),
                )
                .order_by(recon_ingest_batch.c.ID.desc())
            )
            .mappings()
            .all()
        )
        locked_flows = (
            conn.execute(select(recon_integration_flow).where(recon_integration_flow.c.LOCKED_BY.is_not(None)))
            .mappings()
            .all()
        )

        fids = {int(b["FLOW_ID"]) for b in active_batches if b["FLOW_ID"] is not None} | {
            int(f["ID"]) for f in locked_flows
        }
        flow_map: dict[int, Any] = {}
        ds_map: dict[int, tuple[str, str]] = {}
        if fids:
            for f in (
                conn.execute(select(recon_integration_flow).where(recon_integration_flow.c.ID.in_(sorted(fids))))
                .mappings()
                .all()
            ):
                flow_map[int(f["ID"])] = f
            dids = sorted({int(f["TARGET_DATASET_ID"]) for f in flow_map.values()})
            if dids:
                for d in (
                    conn.execute(
                        select(recon_dataset.c.ID, recon_dataset.c.CODE, recon_dataset.c.NAME).where(
                            recon_dataset.c.ID.in_(dids)
                        )
                    )
                    .mappings()
                    .all()
                ):
                    ds_map[int(d["ID"])] = (str(d["CODE"]), str(d["NAME"]))

    jobs: list[dict[str, Any]] = []
    seen_flow_ids_with_batch: set[int] = set()

    for b_row in active_batches:
        bid = int(b_row["ID"])
        fid = int(b_row["FLOW_ID"])
        seen_flow_ids_with_batch.add(fid)
        live = live_by_batch.get(bid)
        f_row = flow_map.get(fid)
        locked_by = str(f_row["LOCKED_BY"]) if (f_row is not None and f_row["LOCKED_BY"]) else None
        locked_at = f_row["LOCKED_AT"] if f_row is not None else None

        is_live_thread = live is not None
        is_active_worker_lock = bool(
            locked_by
            and not locked_by.startswith("manual:")
            and isinstance(locked_at, datetime)
            and locked_at >= stale_before
        )
        job_state = "RUNNING" if (is_live_thread or is_active_worker_lock) else "ORPHANED"

        ser = _serialize_flow_execution_row(b_row, live_state=live)
        ds_code, ds_name = ds_map.get(int(b_row["DATASET_ID"]), ("-", "-"))
        jobs.append(
            {
                "job_key": f"batch:{bid}",
                "batch_id": bid,
                "flow_id": fid,
                "flow_code": str(f_row["CODE"]) if f_row is not None else f"FLOW_{fid}",
                "flow_name": str(f_row["NAME"]) if f_row is not None else "-",
                "dataset_code": ds_code,
                "dataset_name": ds_name,
                "write_mode": ser["write_mode"],
                "status": ser["status"],
                "job_state": job_state,
                "job_state_label": "Đang chạy thực tế" if job_state == "RUNNING" else "Treo / Mất tiến trình",
                "locked_by": locked_by or str(b_row["CREATED_BY"] or "-"),
                "created_by": str(b_row["CREATED_BY"] or "-"),
                "started_at": ser["started_at"],
                "duration_label": ser["duration_label"],
                "pages_fetched": ser["pages_fetched"],
                "total_pages_hint": ser["total_pages_hint"],
                "rows_fetched": int((live or {}).get("rows_fetched") or ser["total_rows"] or 0),
                "total_records_hint": ser["total_records_hint"],
            }
        )

    # Các luồng giữ LOCKED_BY nhưng không có dòng RECON_INGEST_BATCH đang PROCESSING
    for f_row in locked_flows:
        fid = int(f_row["ID"])
        if fid in seen_flow_ids_with_batch:
            continue
        live = live_by_flow.get(fid)
        locked_by = str(f_row["LOCKED_BY"] or "")
        locked_at = f_row["LOCKED_AT"]
        is_active_worker_lock = bool(
            not locked_by.startswith("manual:") and isinstance(locked_at, datetime) and locked_at >= stale_before
        )
        job_state = "RUNNING" if (live is not None or is_active_worker_lock) else "ORPHANED"
        dur_ms = (
            int(max(0.0, (now_utc - locked_at).total_seconds()) * 1000) if isinstance(locked_at, datetime) else None
        )
        ds_code, ds_name = ds_map.get(int(f_row["TARGET_DATASET_ID"]), ("-", "-"))
        jobs.append(
            {
                "job_key": f"flow:{fid}",
                "batch_id": int(live["batch_id"]) if (live and live.get("batch_id")) else None,
                "flow_id": fid,
                "flow_code": str(f_row["CODE"]),
                "flow_name": str(f_row["NAME"]),
                "dataset_code": ds_code,
                "dataset_name": ds_name,
                "write_mode": str(f_row["WRITE_MODE"]),
                "status": "PROCESSING",
                "job_state": job_state,
                "job_state_label": "Đang chạy thực tế" if job_state == "RUNNING" else "Treo / Mất tiến trình",
                "locked_by": locked_by,
                "created_by": locked_by,
                "started_at": to_iso(locked_at) if locked_at is not None else None,
                "duration_label": _format_duration_label(dur_ms),
                "pages_fetched": int(live["pages_fetched"]) if (live and live.get("pages_fetched")) else 0,
                "total_pages_hint": live.get("total_pages_hint") if live else None,
                "rows_fetched": int(live["rows_fetched"]) if (live and live.get("rows_fetched")) else 0,
                "total_records_hint": live.get("total_records_hint") if live else None,
            }
        )

    jobs.sort(key=lambda j: (0 if j["job_state"] == "RUNNING" else 1, -(int(j["batch_id"] or 0))))
    return jobs


@service
@requires_menu("integrations")
def kill_flow_job(
    ctx: Ctx,
    *,
    batch_id: int | None = None,
    flow_id: int | None = None,
) -> dict[str, Any]:
    """Dừng cưỡng bức (Kill) một tiến trình luồng đang chạy hoặc dọn khóa/lô bị treo, ghi RECON_AUDIT_LOG."""
    engine = get_recon_engine()
    _require_integration_editor(ctx, engine)
    if batch_id is None and flow_id is None:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Cần cung cấp batch_id hoặc flow_id của tiến trình cần dừng.")

    now_utc = utc_now_naive()
    target_bid: int | None = int(batch_id) if batch_id is not None else None
    target_fid: int | None = int(flow_id) if flow_id is not None else None

    with engine.connect() as conn:
        if target_bid is not None and target_fid is None:
            b_row = (
                conn.execute(select(recon_ingest_batch).where(recon_ingest_batch.c.ID == target_bid)).mappings().first()
            )
            if b_row is None:
                raise ServiceError(
                    ErrorCode.INGEST_BATCH_NOT_FOUND,
                    f"Không tìm thấy tiến trình lô #{target_bid}.",
                )
            if b_row["FLOW_ID"] is not None:
                target_fid = int(b_row["FLOW_ID"])

    signalled_live = False
    if target_fid is not None:
        with _ACTIVE_MANUAL_RUNS_LOCK:
            live_st = _ACTIVE_MANUAL_RUNS.get(target_fid)
            if live_st is not None and (target_bid is None or int(live_st.get("batch_id") or -1) == target_bid):
                ev = live_st.get("cancel_event")
                if isinstance(ev, threading.Event):
                    ev.set()
                    signalled_live = True
                if target_bid is None and live_st.get("batch_id") is not None:
                    target_bid = int(live_st["batch_id"])
                _ACTIVE_MANUAL_RUNS.pop(target_fid, None)

    cancel_msg = f"Đã dừng chủ động bởi {ctx.username}."
    killed_batches: list[int] = []
    flow_code = ""

    with engine.begin() as conn:
        if target_fid is not None:
            f_row = (
                conn.execute(select(recon_integration_flow).where(recon_integration_flow.c.ID == target_fid))
                .mappings()
                .first()
            )
            if f_row is not None:
                flow_code = str(f_row["CODE"])
                conn.execute(
                    recon_integration_flow.update()
                    .where(recon_integration_flow.c.ID == target_fid)
                    .values(LOCKED_BY=None, LOCKED_AT=None)
                )

        if target_bid is not None:
            upd_b = conn.execute(
                recon_ingest_batch.update()
                .where(
                    recon_ingest_batch.c.ID == target_bid,
                    recon_ingest_batch.c.STATUS.in_(["QUEUED", "PROCESSING"]),
                )
                .values(
                    STATUS="FAILED",
                    ERROR_CODE="USER_CANCELLED",
                    ERROR_MESSAGE=cancel_msg,
                    FINISHED_AT=now_utc,
                )
            )
            if upd_b.rowcount:
                killed_batches.append(target_bid)
        elif target_fid is not None:
            open_ids = [
                int(r[0])
                for r in conn.execute(
                    select(recon_ingest_batch.c.ID).where(
                        recon_ingest_batch.c.FLOW_ID == target_fid,
                        recon_ingest_batch.c.STATUS.in_(["QUEUED", "PROCESSING"]),
                    )
                ).fetchall()
            ]
            if open_ids:
                conn.execute(
                    recon_ingest_batch.update()
                    .where(recon_ingest_batch.c.ID.in_(open_ids))
                    .values(
                        STATUS="FAILED",
                        ERROR_CODE="USER_CANCELLED",
                        ERROR_MESSAGE=cancel_msg,
                        FINISHED_AT=now_utc,
                    )
                )
                killed_batches.extend(open_ids)

        audit_entity_id = target_bid if target_bid is not None else int(target_fid or 0)
        write_audit_log(
            conn,
            "RECON_INTEGRATION_FLOW",
            audit_entity_id,
            "KILL_JOB",
            ctx.username,
            new_data={
                "flow_id": target_fid,
                "flow_code": flow_code,
                "killed_batches": killed_batches,
                "signalled_live_thread": signalled_live,
            },
            now=now_utc,
        )

    return {
        "flow_id": target_fid,
        "flow_code": flow_code,
        "killed_batches": killed_batches,
        "signalled_live": signalled_live,
    }


@service
@requires_menu("integrations")
def kill_all_orphaned_flow_jobs(ctx: Ctx) -> dict[str, Any]:
    """Dọn toàn bộ các tiến trình bị treo / mất kết nối worker nhưng không chạm vào tiến trình đang chạy thật."""
    jobs_res = list_running_flow_jobs(ctx)
    if not jobs_res.ok or jobs_res.data is None:
        raise ServiceError(ErrorCode.INTERNAL_ERROR, jobs_res.message or "Không thể đọc danh sách tiến trình.")
    orphaned = [j for j in jobs_res.data if j.get("job_state") == "ORPHANED"]
    killed_cnt = 0
    for j in orphaned:
        res = kill_flow_job(ctx, batch_id=j.get("batch_id"), flow_id=j.get("flow_id"))
        if res.ok:
            killed_cnt += 1
    return {"killed_count": killed_cnt}
