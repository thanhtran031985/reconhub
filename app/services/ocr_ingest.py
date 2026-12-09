"""Service quản trị kênh nạp chứng từ tự động (Watch Folder · Web API) & Worker Polling (Task 130).

Điều phối:
- CRUD kênh nạp ``RECON_OCR_INGEST_CHANNEL`` (RBAC ``ADMIN`` + menu ``ocr_documents``,
  optimistic locking ``ROW_VERSION``, ghi ``RECON_AUDIT_LOG``, mã hóa Fernet khóa API).
- Xoay khóa API Key (``rotate_ocr_channel_api_key``) — chỉ trả plaintext 1 lần duy nhất.
- Lõi nạp dùng chung ``ingest_files_for_channel`` (chống nạp trùng theo ``SHA256`` /
  ``EXTERNAL_REF``, lưu vào ``storage/ocr/``, tạo batch & doc ở trạng thái ``PENDING``).
- Quét thư mục máy chủ đa nền tảng Windows/Linux (``poll_due_watch_folders`` &
  ``trigger_watch_folder_scan``), di chuyển file gốc sang ``processed/`` hoặc ``failed/``
  (tuyệt đối không tự xóa vĩnh viễn theo Spec 04).
- Xác thực hằng thời gian & tra cứu chống IDOR cho Web API ``/api/v1/ocr/ingest/<channel_code>``.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError

from app.core.audit import write_audit_log
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.logging import get_logger
from app.core.time import utc_now_naive
from app.db.engine import get_recon_engine
from app.engine.ocr_router import detect_source_kind, validate_file_extension
from app.engine.ocr_watch_folder import (
    WatchFolderError,
    move_file_to_archive,
    resolve_confined_watch_dir,
    scan_ready_files,
)
from app.repo import ocr as ocr_repo
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.ocr import (
    ALLOWED_OCR_EXTENSIONS,
    OcrIngestChannelCreateDTO,
    OcrIngestChannelUpdateDTO,
)
from app.services import service
from app.services.ocr_studio import (
    _get_ocr_storage_root,
    _run_doc_extraction_pipeline,
    _sanitize_filename,
)
from app.services.perm import require_admin, requires_menu

logger = get_logger(__name__)

_MAX_FILES_PER_INGEST_CALL = 50


def generate_ocr_channel_api_key() -> str:
    """Sinh khóa API ngẫu nhiên chuẩn mật mã cho kênh HTTP_API."""
    return f"ocrk_{secrets.token_urlsafe(32)}"


def _hash_api_key(plain_key: str) -> str:
    return hashlib.sha256(plain_key.encode("utf-8")).hexdigest()


def _verify_channel_api_key(channel_raw: dict[str, Any], provided_key: str) -> bool:
    """Xác thực khóa API hằng thời gian (chống timing attack)."""
    candidate = (provided_key or "").strip()
    if not candidate:
        return False

    enc = channel_raw.get("API_KEY_ENC")
    if enc:
        try:
            expected_plain = decrypt_secret(str(enc))
            if hmac.compare_digest(candidate, expected_plain):
                return True
        except Exception:  # noqa: BLE001
            pass

    stored_hash = channel_raw.get("API_KEY_HASH")
    if stored_hash:
        cand_hash = _hash_api_key(candidate)
        return hmac.compare_digest(cand_hash, str(stored_hash))
    return False


def _validate_channel_references(
    conn: Any,
    *,
    doc_type_code: str,
    provider_id: int | None,
) -> None:
    if doc_type_code != "AUTO":
        ocr_repo.seed_default_doc_types_if_empty(conn)
        if ocr_repo.get_doc_type_by_code(conn, doc_type_code) is None:
            raise ServiceError(
                ErrorCode.OCR_DOC_TYPE_NOT_FOUND,
                f"Loại chứng từ '{doc_type_code}' không tồn tại.",
            )
    if provider_id is not None:
        if ocr_repo.get_provider_by_id(conn, provider_id) is None:
            raise ServiceError(
                ErrorCode.OCR_PROVIDER_NOT_FOUND,
                f"Không tìm thấy OCR Provider id={provider_id}.",
            )


def _validate_watch_subpath_confined(subpath: str | None, *, create_if_missing: bool = False) -> Path:
    watch_root = get_settings().ocr_watch_root
    try:
        return resolve_confined_watch_dir(watch_root, subpath, create_if_missing=create_if_missing)
    except WatchFolderError as exc:
        raise ServiceError(ErrorCode.OCR_CHANNEL_PATH_INVALID, str(exc)) from exc
    except OSError as exc:
        raise ServiceError(
            ErrorCode.OCR_CHANNEL_PATH_INVALID,
            f"Không thể truy cập hoặc khởi tạo thư mục theo dõi: {exc}",
        ) from exc


# ---------------------------------------------------------------------------
# 1. CRUD & Quản trị Kênh nạp tự động (RBAC ADMIN + Audit Log)
# ---------------------------------------------------------------------------


@service
@requires_menu("ocr_documents")
def list_ocr_ingest_channels(
    ctx: Ctx,
    *,
    channel_type: str | None = None,
    only_active: bool = False,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        return ocr_repo.list_ingest_channels(conn, channel_type=channel_type, only_active=only_active)


@service
@requires_menu("ocr_documents")
def get_ocr_ingest_channel(
    ctx: Ctx,
    channel_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        item = ocr_repo.get_ingest_channel_by_id(conn, channel_id)
        if item is None:
            raise ServiceError(ErrorCode.OCR_CHANNEL_NOT_FOUND, f"Không tìm thấy kênh nạp id={channel_id}.")
        return item


@service
@requires_menu("ocr_documents")
def create_ocr_ingest_channel(
    ctx: Ctx,
    dto: OcrIngestChannelCreateDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    require_admin(ctx, eng)

    if dto.channel_type == "WATCH_FOLDER":
        _validate_watch_subpath_confined(dto.watch_subpath, create_if_missing=True)

    plain_api_key: str | None = None
    api_key_hash: str | None = None
    api_key_enc: str | None = None
    if dto.channel_type == "HTTP_API":
        plain_api_key = generate_ocr_channel_api_key()
        api_key_hash = _hash_api_key(plain_api_key)
        api_key_enc = encrypt_secret(plain_api_key)

    now = utc_now_naive()
    try:
        with eng.begin() as conn:
            if ocr_repo.get_ingest_channel_by_code(conn, dto.code) is not None:
                raise ServiceError(
                    ErrorCode.OCR_CHANNEL_CODE_EXISTS,
                    f"Mã kênh nạp '{dto.code}' đã tồn tại.",
                )
            _validate_channel_references(
                conn,
                doc_type_code=dto.doc_type_code,
                provider_id=dto.provider_id,
            )
            ch_id = ocr_repo.create_ingest_channel(
                conn,
                {
                    "CODE": dto.code,
                    "NAME": dto.name.strip(),
                    "DESCRIPTION": (dto.description or "").strip() or None,
                    "CHANNEL_TYPE": dto.channel_type,
                    "DOC_TYPE_CODE": dto.doc_type_code,
                    "PROVIDER_ID": dto.provider_id,
                    "WATCH_SUBPATH": dto.watch_subpath if dto.channel_type == "WATCH_FOLDER" else None,
                    "POLL_INTERVAL_SEC": dto.poll_interval_sec,
                    "ALLOWED_EXTS_JSON": dto.allowed_exts,
                    "API_KEY_HASH": api_key_hash,
                    "API_KEY_ENC": api_key_enc,
                    "MAX_FILE_MB": dto.max_file_mb,
                    "DEDUP_MODE": dto.dedup_mode,
                    "LAST_SCAN_AT": None,
                    "LAST_SCAN_STATUS": None,
                    "LAST_ERROR": None,
                    "IS_ACTIVE": "Y" if dto.is_active else "N",
                    "CREATED_BY": ctx.username,
                    "CREATED_AT": now,
                    "UPDATED_BY": ctx.username,
                    "UPDATED_AT": now,
                    "ROW_VERSION": 1,
                },
            )
            write_audit_log(
                conn,
                "RECON_OCR_INGEST_CHANNEL",
                ch_id,
                "CREATE",
                ctx.username,
                new_data={
                    "code": dto.code,
                    "name": dto.name.strip(),
                    "channel_type": dto.channel_type,
                    "doc_type_code": dto.doc_type_code,
                    "watch_subpath": dto.watch_subpath if dto.channel_type == "WATCH_FOLDER" else None,
                    "dedup_mode": dto.dedup_mode,
                    "is_active": dto.is_active,
                },
                now=now,
            )
            created = ocr_repo.get_ingest_channel_by_id(conn, ch_id)
            assert created is not None
            if plain_api_key is not None:
                created["plain_api_key"] = plain_api_key
            return created
    except IntegrityError as exc:
        raise ServiceError(ErrorCode.OCR_CHANNEL_CODE_EXISTS, f"Mã kênh nạp '{dto.code}' đã tồn tại.") from exc


@service
@requires_menu("ocr_documents")
def update_ocr_ingest_channel(
    ctx: Ctx,
    channel_id: int,
    dto: OcrIngestChannelUpdateDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    require_admin(ctx, eng)

    now = utc_now_naive()
    plain_api_key: str | None = None
    with eng.begin() as conn:
        existing_raw = ocr_repo.get_ingest_channel_raw_by_id(conn, channel_id)
        if existing_raw is None:
            raise ServiceError(ErrorCode.OCR_CHANNEL_NOT_FOUND, f"Không tìm thấy kênh nạp id={channel_id}.")

        eff_type = dto.channel_type if dto.channel_type is not None else str(existing_raw["CHANNEL_TYPE"])
        eff_doc_type = dto.doc_type_code if dto.doc_type_code is not None else str(existing_raw["DOC_TYPE_CODE"])
        eff_provider_id = (
            dto.provider_id
            if "provider_id" in dto.model_fields_set
            else (int(existing_raw["PROVIDER_ID"]) if existing_raw["PROVIDER_ID"] is not None else None)
        )
        eff_subpath = (
            dto.watch_subpath
            if "watch_subpath" in dto.model_fields_set
            else existing_raw.get("WATCH_SUBPATH")
        )

        _validate_channel_references(conn, doc_type_code=eff_doc_type, provider_id=eff_provider_id)
        if eff_type == "WATCH_FOLDER":
            _validate_watch_subpath_confined(eff_subpath, create_if_missing=True)

        values: dict[str, Any] = {
            "CHANNEL_TYPE": eff_type,
            "DOC_TYPE_CODE": eff_doc_type,
            "PROVIDER_ID": eff_provider_id,
            "WATCH_SUBPATH": eff_subpath if eff_type == "WATCH_FOLDER" else None,
            "UPDATED_BY": ctx.username,
            "UPDATED_AT": now,
        }
        if dto.name is not None:
            values["NAME"] = dto.name.strip()
        if "description" in dto.model_fields_set:
            values["DESCRIPTION"] = (dto.description or "").strip() or None
        if dto.poll_interval_sec is not None:
            values["POLL_INTERVAL_SEC"] = dto.poll_interval_sec
        if "allowed_exts" in dto.model_fields_set:
            values["ALLOWED_EXTS_JSON"] = dto.allowed_exts
        if dto.max_file_mb is not None:
            values["MAX_FILE_MB"] = dto.max_file_mb
        if dto.dedup_mode is not None:
            values["DEDUP_MODE"] = dto.dedup_mode
        if dto.is_active is not None:
            values["IS_ACTIVE"] = "Y" if dto.is_active else "N"

        # Nếu chuyển sang HTTP_API mà chưa có API key thì tự sinh 1 lần
        if eff_type == "HTTP_API" and not existing_raw.get("API_KEY_ENC"):
            plain_api_key = generate_ocr_channel_api_key()
            values["API_KEY_HASH"] = _hash_api_key(plain_api_key)
            values["API_KEY_ENC"] = encrypt_secret(plain_api_key)

        updated_rows = ocr_repo.update_ingest_channel(
            conn,
            channel_id,
            values,
            expected_row_version=dto.row_version,
        )
        if updated_rows == 0:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Kênh nạp đã được người khác cập nhật, vui lòng tải lại trước khi lưu.",
            )

        write_audit_log(
            conn,
            "RECON_OCR_INGEST_CHANNEL",
            channel_id,
            "UPDATE",
            ctx.username,
            old_data={
                "name": existing_raw["NAME"],
                "channel_type": existing_raw["CHANNEL_TYPE"],
                "doc_type_code": existing_raw["DOC_TYPE_CODE"],
                "is_active": existing_raw["IS_ACTIVE"],
            },
            new_data={
                "name": values.get("NAME", existing_raw["NAME"]),
                "channel_type": eff_type,
                "doc_type_code": eff_doc_type,
                "is_active": values.get("IS_ACTIVE", existing_raw["IS_ACTIVE"]),
            },
            now=now,
        )
        updated = ocr_repo.get_ingest_channel_by_id(conn, channel_id)
        assert updated is not None
        if plain_api_key is not None:
            updated["plain_api_key"] = plain_api_key
        return updated


@service
@requires_menu("ocr_documents")
def rotate_ocr_channel_api_key(
    ctx: Ctx,
    channel_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Xoay khóa API Key mới cho kênh HTTP_API — chỉ trả plaintext 1 lần duy nhất."""
    eng = engine if engine is not None else get_recon_engine()
    require_admin(ctx, eng)

    now = utc_now_naive()
    plain_api_key = generate_ocr_channel_api_key()
    with eng.begin() as conn:
        existing = ocr_repo.get_ingest_channel_by_id(conn, channel_id)
        if existing is None:
            raise ServiceError(ErrorCode.OCR_CHANNEL_NOT_FOUND, f"Không tìm thấy kênh nạp id={channel_id}.")
        if existing["channel_type"] != "HTTP_API":
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Chỉ kênh loại Web API (HTTP_API) mới sử dụng khóa API Key.",
            )

        ocr_repo.update_ingest_channel(
            conn,
            channel_id,
            {
                "API_KEY_HASH": _hash_api_key(plain_api_key),
                "API_KEY_ENC": encrypt_secret(plain_api_key),
                "UPDATED_BY": ctx.username,
                "UPDATED_AT": now,
            },
        )
        write_audit_log(
            conn,
            "RECON_OCR_INGEST_CHANNEL",
            channel_id,
            "ROTATE_KEY",
            ctx.username,
            new_data={"code": existing["code"]},
            now=now,
        )
        refreshed = ocr_repo.get_ingest_channel_by_id(conn, channel_id)
        assert refreshed is not None
        refreshed["plain_api_key"] = plain_api_key
        return refreshed


@service
@requires_menu("ocr_documents")
def delete_ocr_ingest_channel(
    ctx: Ctx,
    channel_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    require_admin(ctx, eng)

    now = utc_now_naive()
    with eng.begin() as conn:
        existing = ocr_repo.get_ingest_channel_by_id(conn, channel_id)
        if existing is None:
            raise ServiceError(ErrorCode.OCR_CHANNEL_NOT_FOUND, f"Không tìm thấy kênh nạp id={channel_id}.")
        write_audit_log(
            conn,
            "RECON_OCR_INGEST_CHANNEL",
            channel_id,
            "DELETE",
            ctx.username,
            old_data={"code": existing["code"], "channel_type": existing["channel_type"]},
            now=now,
        )
        ocr_repo.delete_ingest_channel(conn, channel_id)
        return {"deleted_id": channel_id, "code": existing["code"]}


# ---------------------------------------------------------------------------
# 2. Lõi nạp tệp dùng chung (Watch Folder & Web API)
# ---------------------------------------------------------------------------


def ingest_files_for_channel(
    eng: Engine,
    channel: dict[str, Any],
    items: list[dict[str, Any]],
    *,
    actor: str,
    doc_type_override: str | None = None,
) -> dict[str, Any]:
    """Nạp 1 hoặc nhiều tệp thuộc một kênh vào ``storage/ocr/`` và tạo batch/doc ``PENDING``.

    Mỗi phần tử trong ``items`` gồm:
    - ``file_name`` (str), ``content`` (bytes), ``external_ref_id`` (str | None),
      ``source_original_path`` (str | None).
    """
    if not items:
        return {"batch_id": None, "created_doc_ids": [], "duplicates": [], "rejected": []}
    if len(items) > _MAX_FILES_PER_INGEST_CALL:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Mỗi lượt nạp chỉ nhận tối đa {_MAX_FILES_PER_INGEST_CALL} tệp.",
        )

    channel_id = int(channel["id"])
    channel_code = str(channel["code"])
    source_channel = str(channel["channel_type"])
    dedup_mode = str(channel.get("dedup_mode") or "SHA256").upper()
    max_file_mb = int(channel.get("max_file_mb") or 25)
    max_bytes = max_file_mb * 1024 * 1024
    allowed_exts = (
        {str(e).lower() for e in channel["allowed_exts"]}
        if channel.get("allowed_exts")
        else set(ALLOWED_OCR_EXTENSIONS)
    )
    eff_doc_type = (doc_type_override or channel.get("doc_type_code") or "AUTO").strip().upper()
    provider_id = channel.get("provider_id")

    accepted: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_sha_in_batch: set[str] = set()
    seen_ref_in_batch: set[str] = set()

    with eng.connect() as conn:
        if doc_type_override and eff_doc_type != "AUTO":
            ocr_repo.seed_default_doc_types_if_empty(conn)
            if ocr_repo.get_doc_type_by_code(conn, eff_doc_type) is None:
                raise ServiceError(
                    ErrorCode.OCR_DOC_TYPE_NOT_FOUND,
                    f"Loại chứng từ '{eff_doc_type}' không tồn tại.",
                )
        for raw_item in items:
            fname = str(raw_item.get("file_name") or "").strip()
            content = raw_item.get("content")
            ext_ref = str(raw_item.get("external_ref_id") or "").strip() or None
            orig_path = str(raw_item.get("source_original_path") or "").strip() or None

            if not fname or not isinstance(content, (bytes, bytearray)) or len(content) == 0:
                rejected.append({"file_name": fname or "(không tên)", "reason": "Tệp rỗng hoặc thiếu tên tệp."})
                continue
            content_bytes = bytes(content)
            if len(content_bytes) > max_bytes:
                rejected.append(
                    {
                        "file_name": fname,
                        "reason": f"Tệp vượt quá giới hạn {max_file_mb} MB của kênh '{channel_code}'.",
                        "code": ErrorCode.FILE_TOO_LARGE,
                    }
                )
                continue
            try:
                ext = validate_file_extension(fname)
            except ValueError as exc:
                rejected.append({"file_name": fname, "reason": str(exc), "code": ErrorCode.OCR_FILE_UNSUPPORTED})
                continue
            if ext.lower() not in allowed_exts:
                rejected.append(
                    {
                        "file_name": fname,
                        "reason": f"Đuôi tệp '{ext}' không nằm trong danh sách cho phép của kênh '{channel_code}'.",
                        "code": ErrorCode.OCR_FILE_UNSUPPORTED,
                    }
                )
                continue

            sha256 = hashlib.sha256(content_bytes).hexdigest()

            # Kiểm tra chống trùng theo DEDUP_MODE
            if dedup_mode == "SHA256":
                existing_id = ocr_repo.find_existing_doc_by_sha256(conn, sha256, channel_id=channel_id)
                if existing_id is not None or sha256 in seen_sha_in_batch:
                    duplicates.append(
                        {
                            "file_name": fname,
                            "existing_doc_id": existing_id,
                            "reason": "Trùng nội dung tệp (SHA-256) đã nạp trước đó.",
                        }
                    )
                    continue
                seen_sha_in_batch.add(sha256)
            elif dedup_mode == "EXTERNAL_REF" and ext_ref:
                existing_id = ocr_repo.find_existing_doc_by_external_ref(conn, ext_ref, channel_id=channel_id)
                if existing_id is not None or ext_ref in seen_ref_in_batch:
                    duplicates.append(
                        {
                            "file_name": fname,
                            "existing_doc_id": existing_id,
                            "external_ref_id": ext_ref,
                            "reason": f"Trùng mã tham chiếu ngoài '{ext_ref}'.",
                        }
                    )
                    continue
                seen_ref_in_batch.add(ext_ref)

            accepted.append(
                {
                    "file_name": fname,
                    "ext": ext,
                    "content": content_bytes,
                    "sha256": sha256,
                    "external_ref_id": ext_ref,
                    "source_original_path": orig_path,
                }
            )

    if not accepted:
        return {
            "batch_id": None,
            "created_doc_ids": [],
            "duplicates": duplicates,
            "rejected": rejected,
        }

    now = utc_now_naive()
    prefix = "WF" if source_channel == "WATCH_FOLDER" else "API"
    batch_no = f"OCR-{prefix}-{now.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
    storage_root = _get_ocr_storage_root()
    created_doc_ids: list[int] = []

    with eng.begin() as conn:
        ocr_repo.seed_default_doc_types_if_empty(conn)
        batch_id = ocr_repo.create_batch(
            conn,
            {
                "BATCH_NO": batch_no,
                "DOC_TYPE_CODE": eff_doc_type,
                "PROVIDER_ID": provider_id,
                "CHANNEL_ID": channel_id,
                "SOURCE_CHANNEL": source_channel,
                "STATUS": "QUEUED",
                "TOTAL_FILES": len(accepted),
                "DONE_FILES": 0,
                "FAILED_FILES": 0,
                "CREATED_BY": actor[:60],
                "CREATED_AT": now,
                "FINISHED_AT": None,
            },
        )
        batch_dir = storage_root / f"batch_{batch_id}"
        batch_dir.mkdir(parents=True, exist_ok=True)

        for idx, item in enumerate(accepted, start=1):
            safe_name = _sanitize_filename(item["file_name"], idx)
            file_path = batch_dir / safe_name
            file_path.write_bytes(item["content"])
            try:
                source_kind = detect_source_kind(file_path)
            except ValueError:
                source_kind = "IMAGE"
            doc_id = ocr_repo.create_doc(
                conn,
                {
                    "BATCH_ID": batch_id,
                    "FILE_NAME": Path(item["file_name"]).name[:260],
                    "FILE_EXT": item["ext"],
                    "FILE_SIZE_BYTES": len(item["content"]),
                    "FILE_SHA256": item["sha256"],
                    "STORAGE_PATH": str(file_path),
                    "SOURCE_KIND": source_kind,
                    "DOC_TYPE_CODE": eff_doc_type if eff_doc_type != "AUTO" else "INVOICE",
                    "EXTRACTION_METHOD": "OFFLINE_RULE",
                    "REVIEW_STATUS": "PENDING",
                    "EXTERNAL_REF_ID": item["external_ref_id"][:160] if item["external_ref_id"] else None,
                    "SOURCE_ORIGINAL_PATH": item["source_original_path"][:500] if item["source_original_path"] else None,
                    "CREATED_BY": actor[:60],
                    "CREATED_AT": now,
                    "UPDATED_BY": actor[:60],
                    "UPDATED_AT": now,
                    "ROW_VERSION": 1,
                },
            )
            created_doc_ids.append(doc_id)

    return {
        "batch_id": batch_id,
        "created_doc_ids": created_doc_ids,
        "duplicates": duplicates,
        "rejected": rejected,
    }


# ---------------------------------------------------------------------------
# 3. Watch Folder Scanner (Worker Polling & Manual Scan Trigger)
# ---------------------------------------------------------------------------


def _scan_watch_channel_internal(
    eng: Engine,
    channel: dict[str, Any],
    *,
    actor: str,
    stability_sec: float = 2.0,
    process_immediately: bool = False,
    transport: Any | None = None,
) -> dict[str, Any]:
    channel_id = int(channel["id"])
    now = utc_now_naive()
    watch_root = get_settings().ocr_watch_root

    try:
        watch_dir = resolve_confined_watch_dir(
            watch_root,
            channel.get("watch_subpath") or None,
            create_if_missing=True,
        )
    except (WatchFolderError, OSError) as exc:
        err_msg = str(exc)
        with eng.begin() as conn:
            ocr_repo.update_ingest_channel_scan_state(
                conn,
                channel_id,
                last_scan_at=now,
                last_scan_status="ERROR",
                last_error=err_msg,
            )
        return {
            "channel_id": channel_id,
            "channel_code": channel["code"],
            "watch_dir": str(watch_root),
            "scanned_files": 0,
            "queued_count": 0,
            "duplicate_count": 0,
            "failed_count": 0,
            "created_doc_ids": [],
            "error": err_msg,
        }

    ready_files = scan_ready_files(
        watch_dir,
        allowed_exts=channel.get("allowed_exts") or None,
        stability_sec=stability_sec,
        max_files=_MAX_FILES_PER_INGEST_CALL,
    )

    queued_ids: list[int] = []
    duplicate_count = 0
    failed_count = 0
    errors: list[str] = []

    for src_path in ready_files:
        try:
            content = src_path.read_bytes()
        except OSError as exc:
            failed_count += 1
            errors.append(f"{src_path.name}: Không đọc được tệp ({exc})")
            continue

        # Kiểm tra trước kết quả nạp cho từng file để biết chuyển sang processed/ hay failed/
        res = ingest_files_for_channel(
            eng,
            channel,
            [
                {
                    "file_name": src_path.name,
                    "content": content,
                    "external_ref_id": None,
                    "source_original_path": str(src_path),
                }
            ],
            actor=actor,
        )

        created_ids = res["created_doc_ids"]
        if created_ids:
            doc_id = created_ids[0]
            try:
                archived_path = move_file_to_archive(src_path, watch_dir, "processed")
                with eng.begin() as conn:
                    ocr_repo.update_doc_extraction(
                        conn,
                        doc_id,
                        {"SOURCE_ORIGINAL_PATH": str(archived_path)[:500]},
                    )
            except (WatchFolderError, OSError) as exc:
                errors.append(f"{src_path.name}: Đã nạp doc #{doc_id} nhưng chưa di chuyển được sang processed/ ({exc})")
            queued_ids.append(doc_id)
        elif res["duplicates"]:
            try:
                move_file_to_archive(src_path, watch_dir, "processed")
            except (WatchFolderError, OSError) as exc:
                errors.append(f"{src_path.name}: Tệp trùng nhưng chưa di chuyển được sang processed/ ({exc})")
            duplicate_count += 1
        else:
            try:
                move_file_to_archive(src_path, watch_dir, "failed")
            except (WatchFolderError, OSError) as exc:
                errors.append(f"{src_path.name}: Không di chuyển được tệp lỗi sang failed/ ({exc})")
            failed_count += 1
            if res["rejected"]:
                errors.append(f"{src_path.name}: {res['rejected'][0].get('reason', 'Tệp không hợp lệ')}")

    processed_docs: list[dict[str, Any]] = []
    if process_immediately and queued_ids:
        for d_id in queued_ids:
            processed_docs.append(
                _run_doc_extraction_pipeline(
                    eng,
                    d_id,
                    actor=actor,
                    provider_id=channel.get("provider_id"),
                    override_doc_type_code=channel.get("doc_type_code"),
                    transport=transport,
                )
            )

    scan_status = "OK"
    if failed_count > 0 and queued_ids:
        scan_status = "PARTIAL"
    elif failed_count > 0 and not queued_ids:
        scan_status = "ERROR"

    last_err = "; ".join(errors)[:950] if errors else None
    with eng.begin() as conn:
        ocr_repo.update_ingest_channel_scan_state(
            conn,
            channel_id,
            last_scan_at=utc_now_naive(),
            last_scan_status=scan_status,
            last_error=last_err,
        )

    return {
        "channel_id": channel_id,
        "channel_code": channel["code"],
        "watch_dir": str(watch_dir),
        "scanned_files": len(ready_files),
        "queued_count": len(queued_ids),
        "duplicate_count": duplicate_count,
        "failed_count": failed_count,
        "created_doc_ids": queued_ids,
        "processed_docs": processed_docs,
        "error": last_err,
    }


def poll_due_watch_folders(
    worker_id: str,
    *,
    engine: Engine | None = None,
    stability_sec: float = 2.0,
) -> int:
    """Worker gọi định kỳ: quét các kênh WATCH_FOLDER đã đến hạn chu kỳ ``POLL_INTERVAL_SEC``."""
    eng = engine if engine is not None else get_recon_engine()
    now = utc_now_naive()
    with eng.connect() as conn:
        raw_channels = ocr_repo.list_active_watch_channels_raw(conn)

    total_queued = 0
    for ch_raw in raw_channels:
        last_scan = ch_raw.get("LAST_SCAN_AT")
        interval = max(5, int(ch_raw.get("POLL_INTERVAL_SEC") or 30))
        if last_scan is not None and (now - last_scan) < timedelta(seconds=interval):
            continue
        channel = ocr_repo.serialize_ingest_channel(ch_raw)
        try:
            summary = _scan_watch_channel_internal(
                eng,
                channel,
                actor=f"worker:{worker_id}",
                stability_sec=stability_sec,
                process_immediately=False,
            )
            total_queued += int(summary.get("queued_count") or 0)
        except Exception as exc:  # noqa: BLE001
            logger.warn("Lỗi quét kênh Watch Folder OCR", channel_code=channel["code"], error=str(exc))
    return total_queued


@service
@requires_menu("ocr_documents")
def trigger_watch_folder_scan(
    ctx: Ctx,
    channel_id: int,
    *,
    process_immediately: bool = True,
    stability_sec: float = 0.0,
    transport: Any | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Quét thư mục theo dõi ngay lập tức từ giao diện quản trị (chỉ ADMIN)."""
    eng = engine if engine is not None else get_recon_engine()
    require_admin(ctx, eng)

    with eng.connect() as conn:
        channel = ocr_repo.get_ingest_channel_by_id(conn, channel_id)
        if channel is None:
            raise ServiceError(ErrorCode.OCR_CHANNEL_NOT_FOUND, f"Không tìm thấy kênh nạp id={channel_id}.")
        if channel["channel_type"] != "WATCH_FOLDER":
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Chỉ có thể quét thư mục đối với kênh loại Watch Folder.",
            )

    return _scan_watch_channel_internal(
        eng,
        channel,
        actor=ctx.username,
        stability_sec=stability_sec,
        process_immediately=process_immediately,
        transport=transport,
    )


# ---------------------------------------------------------------------------
# 4. Xác thực & Nghiệp vụ Web API (POST / GET /api/v1/ocr/ingest/<channel_code>)
# ---------------------------------------------------------------------------


def authenticate_http_ingest_channel(
    channel_code: str,
    provided_key: str,
    *,
    engine: Engine | None = None,
) -> tuple[dict[str, Any] | None, str | None, int]:
    """Xác thực API Key hằng thời gian cho kênh HTTP_API. Trả về ``(channel, error_msg, http_status)``."""
    code = (channel_code or "").strip().upper()
    if not code:
        return None, "Mã kênh nạp không hợp lệ.", 404

    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        raw = ocr_repo.get_ingest_channel_raw_by_code(conn, code)

    if raw is None or str(raw["CHANNEL_TYPE"]).upper() != "HTTP_API":
        return None, f"Không tìm thấy kênh Web API '{code}'.", 404

    if not _verify_channel_api_key(raw, provided_key):
        return None, "Khóa API xác thực không hợp lệ hoặc bị thiếu.", 401

    if str(raw["IS_ACTIVE"]).upper() != "Y":
        return None, f"Kênh nạp '{code}' đang tạm ngưng hoạt động.", 403

    return ocr_repo.serialize_ingest_channel(raw), None, 200


def get_http_api_doc_status(
    channel: dict[str, Any],
    doc_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any] | None:
    """Tra cứu trạng thái & dữ liệu OCR của chứng từ — bắt buộc thuộc đúng kênh (chống IDOR)."""
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        doc = ocr_repo.get_doc_by_id(conn, doc_id)
        if doc is None or doc.get("channel_id") != int(channel["id"]):
            return None
        lines = ocr_repo.get_doc_lines(conn, doc_id)

    return {
        "doc_id": doc["id"],
        "batch_id": doc["batch_id"],
        "channel_code": channel["code"],
        "doc_type_code": doc["doc_type_code"],
        "file_name": doc["file_name"],
        "external_ref_id": doc.get("external_ref_id") or None,
        "review_status": doc["review_status"],
        "confidence_score": doc.get("confidence_score"),
        "header": doc.get("header") or {},
        "lines": lines,
        "validation": doc.get("validation") or {},
        "review_note": doc.get("review_note") or "",
        "error_message": doc.get("error_message") or "",
        "updated_at": doc.get("updated_at"),
    }
