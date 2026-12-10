"""Entity Approval Adapter Registry (Task 133).

Tách biệt hoàn toàn logic đặc thù từng phân hệ (``OCR_DOC``, ``ISSUE``, tương lai
``TEMPLATE`` / ``DATASET_BATCH``) khỏi lõi máy trạng thái trong ``approval_workflow.py``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable

from sqlalchemy import Connection, Engine, select

from app.core.audit import write_audit_log
from app.core.context import Ctx
from app.core.logging import get_logger
from app.db.metadata import recon_issue, recon_result_row, recon_template, recon_user
from app.engine.approval_rules import (
    build_issue_eval_context,
    build_ocr_eval_context,
    compute_issue_snapshot_sha256,
    compute_ocr_snapshot_sha256,
    extract_dynamic_fields_for_entity,
    extract_dynamic_fields_from_doc_types,
)
from app.repo import approval_repo
from app.repo import ocr as ocr_repo
from app.schemas.approval import ENTITY_TYPE_LABELS
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.ocr import parse_decimal_opt

logger = get_logger("approval_adapters")


@dataclass
class EntityApprovalBundle:
    """Ngữ cảnh chuẩn hóa của 1 hồ sơ cần phê duyệt thuộc bất kỳ phân hệ nào."""

    entity_type: str
    entity_id: int
    raw: dict[str, Any]
    eval_ctx: dict[str, Any]
    field_labels: dict[str, str]
    snapshot_sha256: str
    approval_state: str
    approval_instance_id: int | None
    row_version: int | None
    display_title: str
    link_url: str
    has_override_warn: bool = False
    is_clean: bool = True
    can_submit_new: bool = True
    can_resubmit_after_send_back: bool = True
    direct_approve_status_ok: bool = True
    extra: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class ApprovalEntityAdapter(Protocol):
    """Giao diện chuẩn để gắn bất kỳ phân hệ nào vào Hệ thống Phê duyệt nhiều cấp."""

    entity_type: str
    display_label: str
    required_menu: str

    def get_link(self, entity_id: int) -> str: ...

    def format_short_ref(self, entity_id: int) -> str: ...

    def load_bundle(
        self,
        conn: Connection,
        entity_id: int,
        *,
        preloaded: Mapping[str, Any] | None = None,
    ) -> EntityApprovalBundle: ...

    def validate_can_submit(self, bundle: EntityApprovalBundle) -> None: ...

    def is_clean_for_auto_skip(self, conn: Connection, entity_id: int) -> bool: ...

    def on_submitted(
        self,
        conn: Connection,
        bundle: EntityApprovalBundle,
        instance_id: int,
        actor: str,
        now: datetime,
    ) -> None: ...

    def on_recalled(
        self,
        conn: Connection,
        entity_id: int,
        actor: str,
        now: datetime,
    ) -> None: ...

    def on_sent_back_to_submitter(
        self,
        conn: Connection,
        bundle: EntityApprovalBundle,
        instance_id: int,
        actor: str,
        comment: str,
        now: datetime,
    ) -> None: ...

    def on_rejected(
        self,
        conn: Connection,
        bundle: EntityApprovalBundle,
        instance_id: int,
        actor: str,
        comment: str,
        now: datetime,
    ) -> None: ...

    def on_final_approved(
        self,
        conn: Connection,
        bundle: EntityApprovalBundle,
        instance_id: int,
        post_action: Mapping[str, Any],
        actor: str,
        final_note: str | None,
        now: datetime,
        *,
        use_doc_optimistic_lock: bool = False,
    ) -> tuple[int, int | None]: ...

    def post_commit_after_approved(
        self,
        ctx: Ctx,
        entity_id: int,
        auto_push_dataset_id: int | None,
        engine: Engine,
    ) -> tuple[int | None, str | None]: ...


# ---------------------------------------------------------------------------
# Built-in Adapter 1: OCR_DOC
# ---------------------------------------------------------------------------


class OcrDocApprovalAdapter:
    entity_type: str = "OCR_DOC"
    display_label: str = ENTITY_TYPE_LABELS.get("OCR_DOC", "OCR Chứng từ")
    required_menu: str = "ocr_documents"

    def get_link(self, entity_id: int) -> str:
        return f"/ocr-documents?doc_id={int(entity_id)}"

    def format_short_ref(self, entity_id: int) -> str:
        return f"Chứng từ #{int(entity_id)}"

    def load_bundle(
        self,
        conn: Connection,
        entity_id: int,
        *,
        preloaded: Mapping[str, Any] | None = None,
    ) -> EntityApprovalBundle:
        doc_id = int(entity_id)
        pre = dict(preloaded or {})
        pre_doc = pre.get("doc")
        if pre_doc is not None:
            doc = dict(pre_doc)
            lines = (
                list(pre["lines"])
                if pre.get("lines") is not None
                else ocr_repo.get_doc_lines(conn, doc_id)
            )
            doc_type = (
                pre["doc_type"]
                if "doc_type" in pre
                else ocr_repo.get_doc_type_by_code(conn, str(doc.get("doc_type_code") or ""))
            )
            doc_types_for_labels = [doc_type] if doc_type is not None else []
        else:
            loaded_doc = ocr_repo.get_doc_by_id(conn, doc_id)
            if loaded_doc is None:
                raise ServiceError(ErrorCode.OCR_DOC_NOT_FOUND, f"Không tìm thấy chứng từ id={doc_id}.")
            doc = loaded_doc
            lines = ocr_repo.get_doc_lines(conn, doc_id)
            doc_types_for_labels = ocr_repo.list_doc_types(conn)
            doc_type = next((dt for dt in doc_types_for_labels if dt["code"] == doc["doc_type_code"]), None)

        eval_ctx = build_ocr_eval_context(doc, doc_type, len(lines))
        fields = extract_dynamic_fields_from_doc_types(
            doc_types_for_labels,
            doc_type_codes=[str(doc.get("doc_type_code") or "")],
        )
        field_labels = {str(f["key"]): str(f["label"]) for f in fields}
        snapshot_sha = compute_ocr_snapshot_sha256(doc, lines)

        validation = doc.get("validation") or {}
        has_errors = bool(validation.get("errors"))
        has_warnings = bool(validation.get("warnings"))
        review_status = str(doc.get("review_status") or "PENDING").upper()
        approval_state = str(doc.get("approval_state") or "NONE").upper()
        inst_id = int(doc["approval_instance_id"]) if doc.get("approval_instance_id") else None
        file_name = str(doc.get("file_name") or f"#{doc_id}")
        doc_type_code = str(doc.get("doc_type_code") or "")

        return EntityApprovalBundle(
            entity_type=self.entity_type,
            entity_id=doc_id,
            raw=doc,
            eval_ctx=eval_ctx,
            field_labels=field_labels,
            snapshot_sha256=snapshot_sha,
            approval_state=approval_state,
            approval_instance_id=inst_id,
            row_version=int(doc["row_version"]) if doc.get("row_version") is not None else None,
            display_title=f"Chứng từ #{doc_id} ({file_name})",
            link_url=self.get_link(doc_id),
            has_override_warn=(has_errors or has_warnings),
            is_clean=(not has_errors and not has_warnings),
            can_submit_new=(review_status in ("AUTO_OK", "NEEDS_REVIEW")),
            can_resubmit_after_send_back=(review_status not in ("PENDING", "FAILED")),
            direct_approve_status_ok=(review_status in ("AUTO_OK", "NEEDS_REVIEW")),
            extra={
                "doc": doc,
                "lines": lines,
                "doc_type": doc_type,
                "batch_id": int(doc["batch_id"]),
                "file_name": file_name,
                "doc_type_code": doc_type_code,
                "review_status": review_status,
            },
        )

    def validate_can_submit(self, bundle: EntityApprovalBundle) -> None:
        doc = bundle.raw
        if bundle.approval_state == "IN_PROGRESS":
            raise ServiceError(ErrorCode.APPROVAL_INVALID_STATE, "Chứng từ đang trong quy trình phê duyệt.")
        review_status = str(doc.get("review_status") or "").upper()
        if review_status in ("PENDING", "FAILED"):
            raise ServiceError(
                ErrorCode.APPROVAL_INVALID_STATE,
                "Chỉ có thể trình phê duyệt chứng từ đã trích xuất xong.",
            )
        if review_status in ("APPROVED", "REJECTED") and bundle.approval_state != "SENT_BACK":
            raise ServiceError(
                ErrorCode.APPROVAL_INVALID_STATE,
                "Chứng từ đã kết thúc duyệt, không thể trình lại.",
            )

    def is_clean_for_auto_skip(self, conn: Connection, entity_id: int) -> bool:
        doc = ocr_repo.get_doc_by_id(conn, int(entity_id))
        if doc is None:
            return False
        validation = doc.get("validation") or {}
        return not bool(validation.get("errors")) and not bool(validation.get("warnings"))

    def on_submitted(
        self,
        conn: Connection,
        bundle: EntityApprovalBundle,
        instance_id: int,
        actor: str,
        now: datetime,
    ) -> None:
        if bundle.row_version is not None:
            doc_updated = ocr_repo.update_doc_review(
                conn,
                bundle.entity_id,
                {
                    "APPROVAL_INSTANCE_ID": int(instance_id),
                    "APPROVAL_STATE": "IN_PROGRESS",
                    "UPDATED_BY": actor[:60],
                    "UPDATED_AT": now,
                },
                expected_row_version=int(bundle.row_version),
            )
            if doc_updated == 0:
                raise ServiceError(
                    ErrorCode.STALE_DATA,
                    "Chứng từ đã được cập nhật hoặc trình duyệt bởi thao tác khác, vui lòng tải lại.",
                )
        else:
            ocr_repo.update_doc_extraction(
                conn,
                bundle.entity_id,
                {
                    "APPROVAL_INSTANCE_ID": int(instance_id),
                    "APPROVAL_STATE": "IN_PROGRESS",
                    "UPDATED_BY": actor[:60],
                    "UPDATED_AT": now,
                },
            )

    def on_recalled(
        self,
        conn: Connection,
        entity_id: int,
        actor: str,
        now: datetime,
    ) -> None:
        ocr_repo.update_doc_extraction(
            conn,
            int(entity_id),
            {
                "APPROVAL_STATE": "NONE",
                "UPDATED_BY": actor[:60],
                "UPDATED_AT": now,
            },
        )

    def on_sent_back_to_submitter(
        self,
        conn: Connection,
        bundle: EntityApprovalBundle,
        instance_id: int,
        actor: str,
        comment: str,
        now: datetime,
    ) -> None:
        _ = instance_id
        ocr_repo.update_doc_extraction(
            conn,
            bundle.entity_id,
            {
                "APPROVAL_STATE": "SENT_BACK",
                "REVIEW_STATUS": "NEEDS_REVIEW",
                "REVIEW_NOTE": comment,
                "UPDATED_BY": actor[:60],
                "UPDATED_AT": now,
            },
        )
        ocr_repo.refresh_batch_counters(conn, int(bundle.extra["batch_id"]), now=now)

    def on_rejected(
        self,
        conn: Connection,
        bundle: EntityApprovalBundle,
        instance_id: int,
        actor: str,
        comment: str,
        now: datetime,
    ) -> None:
        doc = bundle.raw
        ocr_repo.update_doc_extraction(
            conn,
            bundle.entity_id,
            {
                "REVIEW_STATUS": "REJECTED",
                "APPROVAL_STATE": "REJECTED",
                "REVIEW_NOTE": comment,
                "UPDATED_BY": actor[:60],
                "UPDATED_AT": now,
            },
        )
        ocr_repo.refresh_batch_counters(conn, int(bundle.extra["batch_id"]), now=now)
        write_audit_log(
            conn,
            "RECON_OCR_DOC",
            bundle.entity_id,
            "REJECTED",
            actor,
            old_data={"review_status": doc.get("review_status")},
            new_data={"review_status": "REJECTED", "instance_id": int(instance_id), "comment": comment},
            now=now,
        )

    def on_final_approved(
        self,
        conn: Connection,
        bundle: EntityApprovalBundle,
        instance_id: int,
        post_action: Mapping[str, Any],
        actor: str,
        final_note: str | None,
        now: datetime,
        *,
        use_doc_optimistic_lock: bool = False,
    ) -> tuple[int, int | None]:
        doc = bundle.raw
        doc_id = bundle.entity_id
        lines = list(bundle.extra.get("lines") or [])
        doc_type = bundle.extra.get("doc_type")

        doc_patch: dict[str, Any] = {
            "REVIEW_STATUS": "APPROVED",
            "APPROVAL_STATE": "APPROVED",
            "APPROVAL_INSTANCE_ID": int(instance_id),
            "REVIEW_NOTE": (final_note or "").strip() or doc.get("review_note") or None,
            "UPDATED_BY": actor[:60],
            "UPDATED_AT": now,
        }
        if use_doc_optimistic_lock and bundle.row_version is not None:
            doc_updated = ocr_repo.update_doc_review(
                conn,
                doc_id,
                doc_patch,
                expected_row_version=int(bundle.row_version),
            )
            if doc_updated == 0:
                raise ServiceError(
                    ErrorCode.STALE_DATA,
                    "Chứng từ đã được cập nhật hoặc trình duyệt đồng thời, vui lòng tải lại.",
                )
        else:
            ocr_repo.update_doc_extraction(conn, doc_id, doc_patch)
        ocr_repo.refresh_batch_counters(conn, int(bundle.extra["batch_id"]), now=now)

        refreshed = ocr_repo.get_doc_by_id(conn, doc_id)
        assert refreshed is not None
        write_audit_log(
            conn,
            "RECON_OCR_DOC",
            doc_id,
            "APPROVED",
            actor,
            old_data={"review_status": doc.get("review_status"), "approval_state": doc.get("approval_state")},
            new_data={"review_status": "APPROVED", "approval_state": "APPROVED", "instance_id": int(instance_id)},
            now=now,
        )

        webhook_enqueued = 0
        if bool(post_action.get("emit_webhook", True)):
            from app.services.ocr_studio import emit_ocr_doc_approved_webhook

            webhook_enqueued = emit_ocr_doc_approved_webhook(conn, refreshed, lines, actor=actor, now=now)

        auto_push_ds_id: int | None = None
        if bool(post_action.get("auto_push_dataset", False)) and doc_type and doc_type.get("target_dataset_id"):
            auto_push_ds_id = int(doc_type["target_dataset_id"])
        return webhook_enqueued, auto_push_ds_id

    def post_commit_after_approved(
        self,
        ctx: Ctx,
        entity_id: int,
        auto_push_dataset_id: int | None,
        engine: Engine,
    ) -> tuple[int | None, str | None]:
        if auto_push_dataset_id is None:
            return None, None
        from app.services.ocr_studio import push_ocr_doc_to_dataset

        push_res = push_ocr_doc_to_dataset(ctx, int(entity_id), int(auto_push_dataset_id), engine=engine)
        if not push_res.ok:
            logger.warn(
                "Tự động đẩy chứng từ OCR sang Dataset thất bại",
                doc_id=entity_id,
                dataset_id=auto_push_dataset_id,
                code=push_res.code,
                error=push_res.message,
            )
            return None, push_res.message
        return int(auto_push_dataset_id), None


# ---------------------------------------------------------------------------
# Built-in Adapter 2: ISSUE (Xử lý chênh lệch đối soát)
# ---------------------------------------------------------------------------


def extract_issue_diff_amount_from_result_row(result_row: Mapping[str, Any] | None) -> Decimal | None:
    """Rút trích giá trị chênh lệch ``Decimal`` từ ``RECON_RESULT_ROW`` mới nhất của issue."""
    if not result_row:
        return None

    abs_main_raw = result_row.get("ABS_DIFF_MAIN")
    abs_main: Decimal | None = None
    if abs_main_raw is not None:
        try:
            abs_main = parse_decimal_opt(abs_main_raw)
        except ValueError:
            abs_main = None

    diff_json = result_row.get("DIFF_JSON")
    signed_candidates: list[Decimal] = []
    if isinstance(diff_json, Mapping):
        for val in diff_json.values():
            if val is None or isinstance(val, bool):
                continue
            try:
                dec = parse_decimal_opt(val)
            except ValueError:
                continue
            if dec is not None and dec.is_finite():
                signed_candidates.append(dec)

    if abs_main is not None:
        for cand in signed_candidates:
            if abs(cand) == abs(abs_main):
                return cand
        return abs_main

    if signed_candidates:
        return max(signed_candidates, key=lambda d: abs(d))
    return None


_UNSET: Any = object()


def load_issue_eval_context_in_conn(
    conn: Connection,
    issue_row: Mapping[str, Any],
    *,
    preloaded_diff_amount: Decimal | None | object = _UNSET,
) -> tuple[dict[str, Any], str, Decimal | None]:
    """Tải ``template_code`` + ``diff_amount`` (nếu thiếu trên ``issue_row``) và dựng ``eval_ctx``."""
    has_template_code_key = "TEMPLATE_CODE" in issue_row or "template_code" in issue_row
    template_code = str(issue_row.get("TEMPLATE_CODE") or issue_row.get("template_code") or "").strip().upper()
    if not template_code and not has_template_code_key and issue_row.get("TEMPLATE_ID") is not None:
        raw_code = conn.execute(
            select(recon_template.c.CODE).where(recon_template.c.ID == int(issue_row["TEMPLATE_ID"]))
        ).scalar_one_or_none()
        template_code = str(raw_code or "").strip().upper()

    diff_amount: Decimal | None
    if preloaded_diff_amount is not _UNSET:
        if isinstance(preloaded_diff_amount, Decimal):
            diff_amount = preloaded_diff_amount
        elif preloaded_diff_amount is None:
            diff_amount = None
        else:
            try:
                diff_amount = parse_decimal_opt(preloaded_diff_amount)
            except ValueError:
                diff_amount = None
    else:
        diff_amount = None
        last_run_id = issue_row.get("LAST_RUN_ID") or issue_row.get("FIRST_RUN_ID")
        key_hash = issue_row.get("KEY_HASH")
        if last_run_id is not None and key_hash:
            res_row = (
                conn.execute(
                    select(recon_result_row.c.ABS_DIFF_MAIN, recon_result_row.c.DIFF_JSON)
                    .where(
                        recon_result_row.c.RUN_ID == int(last_run_id),
                        recon_result_row.c.KEY_HASH == str(key_hash),
                    )
                    .limit(1)
                )
                .mappings()
                .first()
            )
            diff_amount = extract_issue_diff_amount_from_result_row(dict(res_row) if res_row is not None else None)

    eval_ctx = build_issue_eval_context(issue_row, template_code=template_code, diff_amount=diff_amount)
    return eval_ctx, template_code, diff_amount


class IssueApprovalAdapter:
    entity_type: str = "ISSUE"
    display_label: str = ENTITY_TYPE_LABELS.get("ISSUE", "Xử lý chênh lệch")
    required_menu: str = "issue"

    def get_link(self, entity_id: int) -> str:
        return f"/issues?issue_id={int(entity_id)}"

    def format_short_ref(self, entity_id: int) -> str:
        return f"Chênh lệch #{int(entity_id)}"

    def load_bundle(
        self,
        conn: Connection,
        entity_id: int,
        *,
        preloaded: Mapping[str, Any] | None = None,
    ) -> EntityApprovalBundle:
        issue_id = int(entity_id)
        pre = dict(preloaded or {})
        pre_issue = pre.get("issue")
        if pre_issue is not None:
            row_dict = dict(pre_issue)
        else:
            stmt = (
                select(
                    recon_issue,
                    recon_template.c.CODE.label("TEMPLATE_CODE"),
                    recon_template.c.NAME.label("TEMPLATE_NAME"),
                    recon_user.c.USERNAME.label("ASSIGNEE_USERNAME"),
                )
                .outerjoin(recon_template, recon_issue.c.TEMPLATE_ID == recon_template.c.ID)
                .outerjoin(recon_user, recon_issue.c.ASSIGNEE_ID == recon_user.c.ID)
                .where(recon_issue.c.ID == issue_id)
            )
            row = conn.execute(stmt).mappings().first()
            if row is None:
                raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy Issue với ID {issue_id}.")
            row_dict = dict(row)

        if "diff_amount" in pre:
            eval_ctx, template_code, diff_amount = load_issue_eval_context_in_conn(
                conn,
                row_dict,
                preloaded_diff_amount=pre["diff_amount"],
            )
        else:
            eval_ctx, template_code, diff_amount = load_issue_eval_context_in_conn(conn, row_dict)
        fields = extract_dynamic_fields_for_entity("ISSUE")
        field_labels = {str(f["key"]): str(f["label"]) for f in fields}
        snapshot_sha = compute_issue_snapshot_sha256(row_dict)

        status = str(row_dict.get("STATUS") or "OPEN").strip().upper()
        approval_state = str(row_dict.get("APPROVAL_STATE") or "NONE").strip().upper()
        raw_inst_id = row_dict.get("APPROVAL_INSTANCE_ID")
        inst_id = int(raw_inst_id) if raw_inst_id is not None else None
        raw_rv = row_dict.get("ROW_VERSION")
        display_title = f"Chênh lệch #{issue_id} ({template_code})" if template_code else f"Chênh lệch #{issue_id}"

        return EntityApprovalBundle(
            entity_type=self.entity_type,
            entity_id=issue_id,
            raw=row_dict,
            eval_ctx=eval_ctx,
            field_labels=field_labels,
            snapshot_sha256=snapshot_sha,
            approval_state=approval_state,
            approval_instance_id=inst_id,
            row_version=int(raw_rv) if raw_rv is not None else None,
            display_title=display_title,
            link_url=self.get_link(issue_id),
            has_override_warn=False,
            is_clean=True,
            can_submit_new=(status in ("OPEN", "IN_PROGRESS")),
            can_resubmit_after_send_back=(status not in ("RESOLVED", "ACCEPTED")),
            direct_approve_status_ok=(status in ("OPEN", "IN_PROGRESS")),
            extra={
                "template_code": template_code,
                "status": status,
                "diff_amount": str(diff_amount) if diff_amount is not None else None,
            },
        )

    def validate_can_submit(self, bundle: EntityApprovalBundle) -> None:
        if bundle.approval_state == "IN_PROGRESS":
            raise ServiceError(ErrorCode.APPROVAL_INVALID_STATE, "Chênh lệch đang trong quy trình phê duyệt.")
        status = str(bundle.raw.get("STATUS") or "OPEN").strip().upper()
        if status in ("RESOLVED", "ACCEPTED") and bundle.approval_state != "SENT_BACK":
            raise ServiceError(
                ErrorCode.APPROVAL_INVALID_STATE,
                "Chênh lệch đã được chốt xử lý, không thể trình phê duyệt lại.",
            )

    def is_clean_for_auto_skip(self, conn: Connection, entity_id: int) -> bool:
        _ = (conn, entity_id)
        return True

    def on_submitted(
        self,
        conn: Connection,
        bundle: EntityApprovalBundle,
        instance_id: int,
        actor: str,
        now: datetime,
    ) -> None:
        approval_repo.update_issue_approval_link(
            conn,
            bundle.entity_id,
            int(instance_id),
            "IN_PROGRESS",
            updated_by=actor,
            now=now,
        )

    def on_recalled(
        self,
        conn: Connection,
        entity_id: int,
        actor: str,
        now: datetime,
    ) -> None:
        approval_repo.update_issue_approval_link(
            conn,
            int(entity_id),
            None,
            "NONE",
            updated_by=actor,
            now=now,
        )

    def on_sent_back_to_submitter(
        self,
        conn: Connection,
        bundle: EntityApprovalBundle,
        instance_id: int,
        actor: str,
        comment: str,
        now: datetime,
    ) -> None:
        _ = comment
        approval_repo.update_issue_approval_link(
            conn,
            bundle.entity_id,
            int(instance_id),
            "SENT_BACK",
            updated_by=actor,
            now=now,
        )

    def on_rejected(
        self,
        conn: Connection,
        bundle: EntityApprovalBundle,
        instance_id: int,
        actor: str,
        comment: str,
        now: datetime,
    ) -> None:
        old_status = str(bundle.raw.get("STATUS") or "OPEN").strip().upper()
        approval_repo.update_issue_approval_link(
            conn,
            bundle.entity_id,
            int(instance_id),
            "REJECTED",
            status="OPEN",
            updated_by=actor,
            now=now,
        )
        write_audit_log(
            conn,
            "ISSUE",
            str(bundle.entity_id),
            "APPROVAL_REJECTED",
            actor,
            old_data={"status": old_status, "approval_state": bundle.approval_state},
            new_data={"status": "OPEN", "approval_state": "REJECTED", "instance_id": int(instance_id), "comment": comment},
            now=now,
        )

    def on_final_approved(
        self,
        conn: Connection,
        bundle: EntityApprovalBundle,
        instance_id: int,
        post_action: Mapping[str, Any],
        actor: str,
        final_note: str | None,
        now: datetime,
        *,
        use_doc_optimistic_lock: bool = False,
    ) -> tuple[int, int | None]:
        _ = (post_action, use_doc_optimistic_lock)
        old_status = str(bundle.raw.get("STATUS") or "OPEN").strip().upper()
        next_status = "RESOLVED" if old_status in ("OPEN", "IN_PROGRESS") else old_status
        approval_repo.update_issue_approval_link(
            conn,
            bundle.entity_id,
            int(instance_id),
            "APPROVED",
            status=next_status,
            updated_by=actor,
            now=now,
        )
        write_audit_log(
            conn,
            "ISSUE",
            str(bundle.entity_id),
            "APPROVAL_APPROVED",
            actor,
            old_data={"status": old_status, "approval_state": bundle.approval_state},
            new_data={
                "status": next_status,
                "approval_state": "APPROVED",
                "instance_id": int(instance_id),
                "note": (final_note or "").strip(),
            },
            now=now,
        )
        return 0, None

    def post_commit_after_approved(
        self,
        ctx: Ctx,
        entity_id: int,
        auto_push_dataset_id: int | None,
        engine: Engine,
    ) -> tuple[int | None, str | None]:
        _ = (ctx, entity_id, auto_push_dataset_id, engine)
        return None, None


# ---------------------------------------------------------------------------
# Adapter Registry
# ---------------------------------------------------------------------------

_ADAPTER_REGISTRY: dict[str, ApprovalEntityAdapter] = {}


def register_approval_entity_adapter(entity_type: str, adapter: ApprovalEntityAdapter) -> None:
    """Đăng ký adapter phê duyệt cho một phân hệ ``entity_type``."""
    key = str(entity_type or "").strip().upper()
    if not key:
        raise ValueError("entity_type không được để trống.")
    _ADAPTER_REGISTRY[key] = adapter


def get_approval_entity_adapter(entity_type: str) -> ApprovalEntityAdapter:
    """Lấy adapter phê duyệt đã đăng ký cho ``entity_type``."""
    key = str(entity_type or "OCR_DOC").strip().upper()
    adapter = _ADAPTER_REGISTRY.get(key)
    if adapter is None:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Phân hệ '{key}' chưa được đăng ký adapter phê duyệt.",
        )
    return adapter


def list_registered_approval_entity_types() -> list[dict[str, str]]:
    """Liệt kê các phân hệ đã hỗ trợ phê duyệt (theo thứ tự đăng ký)."""
    return [
        {
            "entity_type": key,
            "value": key,
            "label": adapter.display_label,
        }
        for key, adapter in _ADAPTER_REGISTRY.items()
    ]


register_approval_entity_adapter("OCR_DOC", OcrDocApprovalAdapter())
register_approval_entity_adapter("ISSUE", IssueApprovalAdapter())
