"""app/services/lookup.py — Quản lý danh mục Lookup Type & Lookup Code dùng chung.

Phân quyền:
- Đọc danh sách: mọi vai trò (VIEWER, OPERATOR, TEMPLATE_OWNER, ADMIN).
- Tạo / Sửa / Xóa / Bật-Tắt: chỉ ADMIN.

Bảo vệ dữ liệu:
- Mã có IS_SYSTEM='Y' không được xóa cứng, chỉ có thể vô hiệu hóa.
- Mã đã được dùng trong RECON_ISSUE (REASON_CODE) cũng không được xóa cứng.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, delete, func, select, update

from app.core.context import Ctx, Role
from app.db.engine import get_recon_engine
from app.db.metadata import recon_issue, recon_lookup_code, recon_lookup_type
from app.schemas.errors import ErrorCode, ServiceError
from app.services import service
from app.services.perm import require_admin, requires_menu

ALL_ROLES = (Role.VIEWER, Role.OPERATOR, Role.TEMPLATE_OWNER, Role.ADMIN)
ADMIN_ONLY = (Role.ADMIN,)

# Cache đơn giản trong bộ nhớ, xóa sau mỗi write
_lookup_cache: dict[str, list[dict[str, Any]]] = {}
_col_mapping_cache: dict[str, dict[str, str]] = {}

# ─── Dữ liệu mặc định khởi tạo ──────────────────────────────────────────────

_DEFAULT_TYPES = [
    ("ISSUE_STATUS", "Trạng thái đối soát", "Quản lý vòng đời xử lý chênh lệch", "Y"),
    ("ISSUE_REASON", "Nguyên nhân chênh lệch", "Phân loại nguyên nhân phát sinh chênh lệch", "Y"),
    ("OPS_SUPPORT_TEAM", "Nhóm xử lý sự cố (Team)", "Danh mục team phụ trách xử lý lỗi hệ thống và user báo lỗi", "Y"),
]

_DEFAULT_CODES: list[tuple[str, str, str, int, str, str, str, str]] = [
    # (lookup_type, code, meaning, order, color, icon, is_default, is_system)
    ("ISSUE_STATUS", "OPEN", "Chưa đối soát (Chờ xử lý)", 1, "gray", "lucide:clock", "Y", "Y"),
    ("ISSUE_STATUS", "IN_PROGRESS", "Đang kiểm tra", 2, "blue", "lucide:loader", "N", "Y"),
    ("ISSUE_STATUS", "ACCEPTED", "Xác nhận đối soát (Chấp nhận lệch)", 3, "teal", "lucide:check-circle", "N", "Y"),
    ("ISSUE_STATUS", "RESOLVED", "Đã xử lý xong", 4, "teal", "lucide:check-circle-2", "N", "Y"),
    ("ISSUE_REASON", "ROUNDING", "Lệch làm tròn số thập phân", 1, "blue", "lucide:calculator", "N", "Y"),
    ("ISSUE_REASON", "TIMING", "Lệch thời điểm ghi nhận giao dịch", 2, "blue", "lucide:clock", "N", "Y"),
    ("ISSUE_REASON", "SYSTEM_BUG", "Lỗi hệ thống tác nghiệp/billing", 3, "red", "lucide:bug", "N", "Y"),
    ("ISSUE_REASON", "DATA_INPUT", "Sai sót nhập liệu thủ công", 4, "warn", "lucide:pencil", "N", "Y"),
    (
        "ISSUE_REASON",
        "POLICY_EXCEPTION",
        "Ngoại lệ chính sách / Phê duyệt đặc biệt",
        5,
        "purple",
        "lucide:shield",
        "N",
        "Y",
    ),
    ("ISSUE_REASON", "OTHER", "Nguyên nhân khác", 6, "gray", "lucide:more-horizontal", "N", "Y"),
    ("OPS_SUPPORT_TEAM", "UI", "UI / Giao diện", 1, "blue", "lucide:layout", "N", "Y"),
    ("OPS_SUPPORT_TEAM", "BACKEND", "Backend / Nghiệp vụ", 2, "indigo", "lucide:server", "Y", "Y"),
    ("OPS_SUPPORT_TEAM", "AI", "AI / Ollama", 3, "purple", "lucide:sparkles", "N", "Y"),
    ("OPS_SUPPORT_TEAM", "DATA", "Dữ liệu / Oracle", 4, "teal", "lucide:database", "N", "Y"),
    ("OPS_SUPPORT_TEAM", "INFRA", "Hệ thống / Hạ tầng", 5, "orange", "lucide:cpu", "N", "Y"),
]


def ensure_default_lookup_data(conn: Connection) -> None:
    """Nạp dữ liệu mặc định vào RECON_LOOKUP_TYPE và RECON_LOOKUP_CODE (idempotent)."""
    for lt, type_name, desc, is_sys in _DEFAULT_TYPES:
        exists = conn.execute(
            select(recon_lookup_type.c.LOOKUP_TYPE).where(recon_lookup_type.c.LOOKUP_TYPE == lt)
        ).scalar()
        if not exists:
            conn.execute(
                recon_lookup_type.insert().values(
                    LOOKUP_TYPE=lt,
                    TYPE_NAME=type_name,
                    DESCRIPTION=desc,
                    IS_SYSTEM=is_sys,
                    IS_ACTIVE="Y",
                )
            )

    for lt, code, meaning, order, color, icon, is_def, is_sys in _DEFAULT_CODES:
        exists = conn.execute(
            select(recon_lookup_code.c.LOOKUP_CODE).where(
                recon_lookup_code.c.LOOKUP_TYPE == lt,
                recon_lookup_code.c.LOOKUP_CODE == code,
            )
        ).scalar()
        if not exists:
            conn.execute(
                recon_lookup_code.insert().values(
                    LOOKUP_TYPE=lt,
                    LOOKUP_CODE=code,
                    MEANING=meaning,
                    DISPLAY_ORDER=order,
                    COLOR_BADGE=color,
                    ICON_NAME=icon,
                    IS_DEFAULT=is_def,
                    IS_SYSTEM=is_sys,
                    IS_ACTIVE="Y",
                )
            )


# Danh sách 119 cột chuẩn của DATARAW.FACT_BILL kèm nhãn mặc định
FACT_BILL_COLUMNS: list[tuple[str, str]] = [
    ("TRANSACTION_DATE", "Ngày PS"),
    ("CONT_NO", "Số container"),
    ("INVOICE_STATUS", "Trạng thái"),
    ("CONFIRM_DATE", "Ngày xác nhận"),
    ("REVISE_DATE", "Revise Date"),
    ("CANCEL_DATE", "Cancel Date"),
    ("COMPLETE_DATE", "Complete Date"),
    ("CONT_TYPE", "Loại Cont"),
    ("CONT_STATE", "Cont State"),
    ("SZTP", "Sztp"),
    ("CONT_SIZE", "Cont Size"),
    ("SZTP2", "Sztp2"),
    ("BOX", "Box"),
    ("EXCHANGE_RATE", "Exchange Rate"),
    ("TEU", "Teu"),
    ("FE", "Fe"),
    ("INV_CURRENCY", "Tiền HĐ"),
    ("UNIT_PRICE", "Unit Price"),
    ("NET_AMOUNT", "Net Amount"),
    ("TAX_RATE", "Tax Rate"),
    ("TAX_AMOUNT", "Tax Amount"),
    ("VAT_RATE", "Vat Rate"),
    ("VAT_AMOUNT", "Vat Amount"),
    ("DISCOUNT_RATE", "Discount Rate"),
    ("DISCOUNT_AMOUNT", "Discount Amount"),
    ("AMOUNT", "Amount"),
    ("TOTAL_AMOUNT_VND", "Total Amount Vnd"),
    ("PAYER_CODE", "Payer Code"),
    ("PAYER_TYPE", "Payer Type"),
    ("PAYMENT_TYPE", "Payment Type"),
    ("PAYMENT_TYPE_NAME", "Payment Type Name"),
    ("PAYMENT_CURRENCY", "Payment Currency"),
    ("CONT_OPR_CODE", "Cont Opr Code"),
    ("CARGO_TYPE", "Cargo Type"),
    ("IX_CD", "Ix Cd"),
    ("JOB_MODE", "Job Mode"),
    ("JOB_MODE_NAME", "Job Mode Name"),
    ("TARIFF_CODE", "Tariff Code"),
    ("TARIFF_UNIT", "Tariff Unit"),
    ("PTNR_CODE", "Ptnr Code"),
    ("VPTNR_CODE", "Vptnr Code"),
    ("VESSEL_CODE", "Vessel Code"),
    ("CALL_YEAR", "Call Year"),
    ("CALL_SEQ", "Call Seq"),
    ("IN_VOY", "In Voy"),
    ("OUT_VOY", "Out Voy"),
    ("ATB", "Atb"),
    ("ATD", "Atd"),
    ("ATW", "Atw"),
    ("ATC", "Atc"),
    ("POL", "Pol"),
    ("POD", "Pod"),
    ("CONSIGNEE_NAME", "Consignee Name"),
    ("D_ORG_ID", "D Org Id"),
    ("ORG_CODE", "Org Code"),
    ("D_LINE_SHIP_ID", "D Line Ship Id"),
    ("D_VSL_ID", "D Vsl Id"),
    ("D_CONT_TYPE_ID", "D Cont Type Id"),
    ("D_CONT_STATE_ID", "D Cont State Id"),
    ("D_CONT_SIZE_ID", "D Cont Size Id"),
    ("INTERIM_INV_NO", "Interim Inv No"),
    ("EIR_NO", "Eir No"),
    ("IN_LANE", "In Lane"),
    ("OUT_LANE", "Out Lane"),
    ("IN_DATE", "In Date"),
    ("OUT_DATE", "Out Date"),
    ("JOB_TYPE", "Job Type"),
    ("CONTRACT_NO", "Contract No"),
    ("REF_INVOICE_NO", "Ref Invoice No"),
    ("MANUAL_CHECK", "Manual Check"),
    ("D_PAYER_ID", "D Payer Id"),
    ("D_BILL_MODE_ID", "D Bill Mode Id"),
    ("UNBILL_NO", "Unbill No"),
    ("BILL_LOCATION", "Bill Location"),
    ("BOOKING_NO", "Booking No"),
    ("CF_CODE", "Cf Code"),
    ("REMARK", "Remark"),
    ("INV_UNIT_ID", "Inv Unit Id"),
    ("SRC_ROWGUID", "Src Rowguid"),
    ("TRX_TYPE", "Trx Type"),
    ("APPLICATION", "Application"),
    ("DATA_SOURCE", "Data Source"),
    ("DESCRIPTION", "Description"),
    ("CREATION_DATE", "Creation Date"),
    ("ETL_DATE", "Etl Date"),
    ("ETL_BY", "Etl By"),
    ("LAST_UPDATED_BY", "Last Updated By"),
    ("ID_PK", "Id Pk"),
    ("FACT_REF_ID", "Fact Ref Id"),
    ("ADJUST_INVOICE_NO", "Adjust Invoice No"),
    ("D_LINE_CONT_OPR_ID", "D Line Cont Opr Id"),
    ("MLO", "Mlo"),
    ("D_MLO_ID", "D Mlo Id"),
    ("VESSEL_KEY", "Vessel Key"),
    ("CANCEL_FLAG", "Cancel Flag"),
    ("ADJUST_FLAG", "Adjust Flag"),
    ("REVENUE_LEVEL_4_CODE", "Revenue Level 4 Code"),
    ("D_REVENUE_LEVEL_4_ID", "D Revenue Level 4 Id"),
    ("METHOD_CODE", "Method Code"),
    ("DEPOT_CODE", "Depot Code"),
    ("INV_TARIFF_NAME", "Inv Tariff Name"),
    ("D_DATE_ID", "D Date Id"),
    ("DATE_VALUE", "Date Value"),
    ("INVOICE_NO", "Số hóa đơn"),
    ("INVOICE_DATE", "Ngày hóa đơn"),
    ("INVOICE_TYPE", "Invoice Type"),
    ("CNTR_ID", "Cntr Id"),
    ("TOTAL_AMOUNT", "Total Amount"),
    ("E_INVOICE", "E Invoice"),
    ("LAST_UPDATE_DATE", "Last Update Date"),
    ("D_DEPOT_ID", "D Depot Id"),
    ("TRANSTYPE_IN", "Transtype In"),
    ("TRANSTYPE_OUT", "Transtype Out"),
    ("JOB_CODE", "Job Code"),
    ("ISLOCALFOREIGN", "Islocalforeign"),
    ("TRANSIT_CODE", "Transit Code"),
    ("NET_AMOUNT_VND", "Net Amount Vnd"),
    ("D_TARIFF_ID", "D Tariff Id"),
    ("BILL_CREATED_BY", "Bill Created By"),
]


def migrate_fact_bill_columns(conn: Connection) -> int:
    """Nạp tất cả các field của bảng FACT_BILL vào DB_COLUMN_MAPPING nếu chưa tồn tại (idempotent)."""
    # 1. Đảm bảo loại danh mục DB_COLUMN_MAPPING tồn tại
    exists_type = conn.execute(
        select(recon_lookup_type.c.LOOKUP_TYPE).where(recon_lookup_type.c.LOOKUP_TYPE == "DB_COLUMN_MAPPING")
    ).scalar()
    if not exists_type:
        conn.execute(
            recon_lookup_type.insert().values(
                LOOKUP_TYPE="DB_COLUMN_MAPPING",
                TYPE_NAME="Hiển thị tự động tên database column sang header của báo cáo",
                DESCRIPTION="Hiển thị tự động tên database column sang header của báo cáo (DB_COLUMN_MAPPING)",
                IS_SYSTEM="N",
                IS_ACTIVE="Y",
            )
        )

    # 2. Lấy các code đã tồn tại
    existing_codes = set(
        conn.execute(
            select(recon_lookup_code.c.LOOKUP_CODE).where(recon_lookup_code.c.LOOKUP_TYPE == "DB_COLUMN_MAPPING")
        ).scalars().all()
    )
    existing_codes_upper = {str(c).strip().upper() for c in existing_codes}

    # 3. Tìm max order hiện tại
    max_order = conn.execute(
        select(func.max(recon_lookup_code.c.DISPLAY_ORDER)).where(
            recon_lookup_code.c.LOOKUP_TYPE == "DB_COLUMN_MAPPING"
        )
    ).scalar() or 0

    added = 0
    for field_name, label in FACT_BILL_COLUMNS:
        field_upper = field_name.strip().upper()
        if field_upper in existing_codes_upper:
            continue
        max_order += 1
        conn.execute(
            recon_lookup_code.insert().values(
                LOOKUP_TYPE="DB_COLUMN_MAPPING",
                LOOKUP_CODE=field_upper,
                MEANING=label,
                DISPLAY_ORDER=max_order,
                COLOR_BADGE="blue",
                ICON_NAME="lucide:circle",
                IS_DEFAULT="N",
                IS_SYSTEM="N",
                IS_ACTIVE="Y",
            )
        )
        existing_codes_upper.add(field_upper)
        added += 1

    if added > 0:
        _clear_cache()
    return added


def get_db_column_mappings(conn: Connection | None = None) -> dict[str, str]:
    """Trả về từ điển mapping {LOOKUP_CODE_UPPER: MEANING} của DB_COLUMN_MAPPING (chỉ lấy IS_ACTIVE='Y')."""
    engine = get_recon_engine()
    cache_key = f"db_col_map:{engine.url}"
    if cache_key in _col_mapping_cache:
        return _col_mapping_cache[cache_key]

    def _query(c: Connection) -> dict[str, str]:
        rows = c.execute(
            select(recon_lookup_code.c.LOOKUP_CODE, recon_lookup_code.c.MEANING).where(
                recon_lookup_code.c.LOOKUP_TYPE == "DB_COLUMN_MAPPING",
                recon_lookup_code.c.IS_ACTIVE == "Y",
            )
        ).all()
        return {str(r[0]).strip().upper(): str(r[1]) for r in rows}

    if conn is not None:
        mapping = _query(conn)
    else:
        with engine.begin() as c:
            mapping = _query(c)

    _col_mapping_cache[cache_key] = mapping
    return mapping


def _clear_cache() -> None:
    _lookup_cache.clear()
    _col_mapping_cache.clear()


def _parse_row_ext_attrs(d: dict[str, Any]) -> dict[str, Any]:
    from app.dynamic_form.dff_service import parse_ext_json

    raw = d.get("EXT_ATTRS") if "EXT_ATTRS" in d else d.get("ext_attrs")
    return parse_ext_json(raw)


def _row_to_type_dict(r: Any) -> dict[str, Any]:
    d = dict(r)
    return {
        "lookup_type": d.get("LOOKUP_TYPE") or d.get("lookup_type"),
        "type_name": d.get("TYPE_NAME") or d.get("type_name"),
        "description": d.get("DESCRIPTION") or d.get("description"),
        "is_system": d.get("IS_SYSTEM") or d.get("is_system") or "N",
        "is_active": d.get("IS_ACTIVE") or d.get("is_active") or "Y",
        "ext_attrs": _parse_row_ext_attrs(d),
    }


def _row_to_code_dict(r: Any) -> dict[str, Any]:
    d = dict(r)
    return {
        "lookup_type": d.get("LOOKUP_TYPE") or d.get("lookup_type"),
        "lookup_code": d.get("LOOKUP_CODE") or d.get("lookup_code"),
        "meaning": d.get("MEANING") or d.get("meaning"),
        "description": d.get("DESCRIPTION") or d.get("description"),
        "display_order": d.get("DISPLAY_ORDER") if d.get("DISPLAY_ORDER") is not None else d.get("display_order", 0),
        "color_badge": d.get("COLOR_BADGE") or d.get("color_badge"),
        "icon_name": d.get("ICON_NAME") or d.get("icon_name"),
        "is_default": d.get("IS_DEFAULT") or d.get("is_default") or "N",
        "is_system": d.get("IS_SYSTEM") or d.get("is_system") or "N",
        "is_active": d.get("IS_ACTIVE") or d.get("is_active") or "Y",
        "code_count": None,
        "ext_attrs": _parse_row_ext_attrs(d),
    }


# ─── LIST ────────────────────────────────────────────────────────────────────


@service
@requires_menu("lookup")
def list_lookup_types(ctx: Ctx) -> list[dict[str, Any]]:
    """Trả danh sách tất cả Lookup Type đang hoạt động kèm số lượng mã con."""

    engine = get_recon_engine()
    # Task 85-followup: tự seed dữ liệu mặc định khi đọc — hàm seed có sẵn
    # nhưng app không gọi nên DB thật không có 2 loại ISSUE_STATUS /
    # ISSUE_REASON (chỉ có loại tự tạo). Idempotent, theo tiền lệ
    # ensure_default_reasons trong list_reasons. Dùng begin() để INSERT
    # được commit (connect() không commit sẽ mất dữ liệu khi đóng).
    with engine.begin() as conn:
        ensure_default_lookup_data(conn)
        rows = conn.execute(select(recon_lookup_type).order_by(recon_lookup_type.c.LOOKUP_TYPE)).mappings().all()
        # Đếm số code active cho từng type
        counts_rows = conn.execute(
            select(
                recon_lookup_code.c.LOOKUP_TYPE,
                func.count(recon_lookup_code.c.LOOKUP_CODE).label("cnt"),
            )
            .where(recon_lookup_code.c.IS_ACTIVE == "Y")
            .group_by(recon_lookup_code.c.LOOKUP_TYPE)
        ).all()
        totals_rows = conn.execute(
            select(
                recon_lookup_code.c.LOOKUP_TYPE,
                func.count(recon_lookup_code.c.LOOKUP_CODE).label("cnt"),
            ).group_by(recon_lookup_code.c.LOOKUP_TYPE)
        ).all()
    counts = {r[0]: r[1] for r in counts_rows}
    totals = {r[0]: r[1] for r in totals_rows}
    result = []
    for r in rows:
        d = _row_to_type_dict(r)
        d["code_count"] = counts.get(d["lookup_type"], 0)
        # Tổng số giá trị, để thẻ loại hiển thị "X giá trị · Y đang dùng".
        d["code_total_count"] = totals.get(d["lookup_type"], 0)
        result.append(d)
    return result


@service
@requires_menu("lookup")
def list_lookup_codes(ctx: Ctx, *, lookup_type: str) -> list[dict[str, Any]]:
    """Trả danh sách các Lookup Code (kể cả inactive) theo Lookup Type."""

    # Không dùng cache nếu đang test (cache có thể chứa data từ DB khác)
    # Task 85-followup: tự seed mặc định khi đọc (xem list_lookup_types).
    engine = get_recon_engine()
    with engine.begin() as conn:
        ensure_default_lookup_data(conn)
        rows = (
            conn.execute(
                select(recon_lookup_code)
                .where(recon_lookup_code.c.LOOKUP_TYPE == lookup_type)
                .order_by(recon_lookup_code.c.DISPLAY_ORDER, recon_lookup_code.c.LOOKUP_CODE)
            )
            .mappings()
            .all()
        )
    result = [_row_to_code_dict(r) for r in rows]
    # Cache theo engine URL để tránh nhiễu test
    cache_key = f"codes:{lookup_type}:{engine.url}"
    _lookup_cache[cache_key] = result
    return result


@service
# Trang kết quả run (menu result) + trang xử lý chênh lệch (menu issue)
# cũng cần đọc mã lookup để mở drawer issue — như list_reasons.
@requires_menu("issue", "result", "lookup", "ops_incidents", "my_incidents", any_of=True)
def list_active_lookup_codes(ctx: Ctx, *, lookup_type: str) -> list[dict[str, Any]]:
    """Lấy các Lookup Code đang hoạt động của 1 loại, theo DISPLAY_ORDER.

    Task 85 (B): dùng cho drawer chi tiết run (Select trạng thái đối soát /
    nguyên nhân chênh lệch). Chỉ trả mã IS_ACTIVE='Y'; rỗng → caller dùng
    fallback dữ liệu hiện tại. Khác list_lookup_codes (yêu cầu menu lookup
    mà OPERATOR/TEMPLATE_OWNER không có) nên hàm này mở cho cả menu result
    và issue — nếu không, đúng người xử lý chênh lệch sẽ luôn rơi fallback.
    """
    engine = get_recon_engine()
    # Task 85-followup: tự seed mặc định khi đọc (xem list_lookup_types) —
    # drawer mở trên DB mới cũng phải đọc được nhãn từ lookup, không rơi
    # fallback chỉ vì /lookups chưa từng được mở.
    with engine.begin() as conn:
        ensure_default_lookup_data(conn)
        rows = (
            conn.execute(
                select(recon_lookup_code)
                .where(
                    recon_lookup_code.c.LOOKUP_TYPE == lookup_type,
                    recon_lookup_code.c.IS_ACTIVE == "Y",
                )
                .order_by(recon_lookup_code.c.DISPLAY_ORDER, recon_lookup_code.c.LOOKUP_CODE)
            )
            .mappings()
            .all()
        )
    return [_row_to_code_dict(r) for r in rows]


# ─── CREATE ──────────────────────────────────────────────────────────────────


@service
@requires_menu("lookup")
def create_lookup_type(
    ctx: Ctx,
    *,
    lookup_type: str,
    type_name: str,
    description: str | None = None,
    is_system: str = "N",
) -> dict[str, Any]:
    """Tạo mới Lookup Type. Mã phải là chữ hoa, không dấu, không trùng."""
    require_admin(ctx, get_recon_engine())
    lookup_type = lookup_type.strip().upper()
    if not lookup_type:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Mã loại danh mục không được để trống.")
    engine = get_recon_engine()
    with engine.begin() as conn:
        exists = conn.execute(
            select(recon_lookup_type.c.LOOKUP_TYPE).where(recon_lookup_type.c.LOOKUP_TYPE == lookup_type)
        ).scalar()
        if exists:
            raise ServiceError(ErrorCode.CONFLICT, f"Mã loại danh mục '{lookup_type}' đã tồn tại.")
        conn.execute(
            recon_lookup_type.insert().values(
                LOOKUP_TYPE=lookup_type,
                TYPE_NAME=type_name.strip(),
                DESCRIPTION=(description or "").strip() or None,
                IS_SYSTEM=is_system,
                IS_ACTIVE="Y",
            )
        )
    _clear_cache()
    return {"lookup_type": lookup_type}


@service
@requires_menu("lookup")
def create_lookup_code(
    ctx: Ctx,
    *,
    lookup_type: str,
    lookup_code: str,
    meaning: str,
    display_order: int = 0,
    description: str | None = None,
    color_badge: str | None = None,
    icon_name: str | None = None,
    is_default: str = "N",
) -> dict[str, Any]:
    """Tạo mới Lookup Code trong một Lookup Type. Mã không được trùng."""
    require_admin(ctx, get_recon_engine())
    lookup_code = lookup_code.strip().upper()
    if not lookup_code:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Mã giá trị không được để trống.")
    engine = get_recon_engine()
    with engine.begin() as conn:
        type_exists = conn.execute(
            select(recon_lookup_type.c.LOOKUP_TYPE).where(recon_lookup_type.c.LOOKUP_TYPE == lookup_type)
        ).scalar()
        if not type_exists:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Loại danh mục '{lookup_type}' không tồn tại.")
        code_exists = conn.execute(
            select(recon_lookup_code.c.LOOKUP_CODE).where(
                recon_lookup_code.c.LOOKUP_TYPE == lookup_type,
                recon_lookup_code.c.LOOKUP_CODE == lookup_code,
            )
        ).scalar()
        if code_exists:
            raise ServiceError(ErrorCode.CONFLICT, f"Mã '{lookup_code}' đã tồn tại trong '{lookup_type}'.")
        conn.execute(
            recon_lookup_code.insert().values(
                LOOKUP_TYPE=lookup_type,
                LOOKUP_CODE=lookup_code,
                MEANING=meaning.strip(),
                DESCRIPTION=(description or "").strip() or None,
                DISPLAY_ORDER=display_order,
                COLOR_BADGE=color_badge,
                ICON_NAME=icon_name,
                IS_DEFAULT=is_default,
                IS_SYSTEM="N",
                IS_ACTIVE="Y",
            )
        )
    _clear_cache()
    return {"lookup_type": lookup_type, "lookup_code": lookup_code}


# ─── UPDATE ──────────────────────────────────────────────────────────────────


@service
@requires_menu("lookup")
def update_lookup_type(
    ctx: Ctx,
    *,
    lookup_type: str,
    type_name: str | None = None,
    description: str | None = None,
    is_active: bool | None = None,
) -> dict[str, Any]:
    """Sửa thông tin Lookup Type (tên, mô tả, trạng thái)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    with engine.begin() as conn:
        row = (
            conn.execute(select(recon_lookup_type).where(recon_lookup_type.c.LOOKUP_TYPE == lookup_type))
            .mappings()
            .first()
        )
        if not row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Loại danh mục '{lookup_type}' không tồn tại.")
        vals: dict[str, Any] = {}
        if type_name is not None:
            vals["TYPE_NAME"] = type_name.strip()
        if description is not None:
            vals["DESCRIPTION"] = description.strip() or None
        if is_active is not None:
            vals["IS_ACTIVE"] = "Y" if is_active else "N"
        if vals:
            conn.execute(update(recon_lookup_type).where(recon_lookup_type.c.LOOKUP_TYPE == lookup_type).values(**vals))
    _clear_cache()
    return {"lookup_type": lookup_type}


@service
@requires_menu("lookup")
def update_lookup_code(
    ctx: Ctx,
    *,
    lookup_type: str,
    lookup_code: str,
    meaning: str | None = None,
    description: str | None = None,
    display_order: int | None = None,
    color_badge: str | None = None,
    icon_name: str | None = None,
    is_default: str | None = None,
) -> dict[str, Any]:
    """Sửa thông tin Lookup Code (nhãn, mô tả, thứ tự, màu, icon)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    with engine.begin() as conn:
        row = (
            conn.execute(
                select(recon_lookup_code).where(
                    recon_lookup_code.c.LOOKUP_TYPE == lookup_type,
                    recon_lookup_code.c.LOOKUP_CODE == lookup_code,
                )
            )
            .mappings()
            .first()
        )
        if not row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Mã '{lookup_code}' không tồn tại trong '{lookup_type}'.")
        vals: dict[str, Any] = {}
        if meaning is not None:
            vals["MEANING"] = meaning.strip()
        if description is not None:
            vals["DESCRIPTION"] = description.strip() or None
        if display_order is not None:
            vals["DISPLAY_ORDER"] = display_order
        if color_badge is not None:
            vals["COLOR_BADGE"] = color_badge
        if icon_name is not None:
            vals["ICON_NAME"] = icon_name
        if is_default is not None:
            vals["IS_DEFAULT"] = is_default
        if vals:
            conn.execute(
                update(recon_lookup_code)
                .where(
                    recon_lookup_code.c.LOOKUP_TYPE == lookup_type,
                    recon_lookup_code.c.LOOKUP_CODE == lookup_code,
                )
                .values(**vals)
            )
    _clear_cache()
    return {"lookup_type": lookup_type, "lookup_code": lookup_code}


# ─── TOGGLE / DELETE ─────────────────────────────────────────────────────────


@service
@requires_menu("lookup")
def toggle_lookup_code_status(
    ctx: Ctx,
    *,
    lookup_type: str,
    lookup_code: str,
    is_active: bool,
) -> dict[str, Any]:
    """Bật / Tắt trạng thái hoạt động của một Lookup Code (soft-delete)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    with engine.begin() as conn:
        row = (
            conn.execute(
                select(recon_lookup_code).where(
                    recon_lookup_code.c.LOOKUP_TYPE == lookup_type,
                    recon_lookup_code.c.LOOKUP_CODE == lookup_code,
                )
            )
            .mappings()
            .first()
        )
        if not row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Mã '{lookup_code}' không tồn tại trong '{lookup_type}'.")
        conn.execute(
            update(recon_lookup_code)
            .where(
                recon_lookup_code.c.LOOKUP_TYPE == lookup_type,
                recon_lookup_code.c.LOOKUP_CODE == lookup_code,
            )
            .values(IS_ACTIVE="Y" if is_active else "N")
        )
    _clear_cache()
    return {"lookup_type": lookup_type, "lookup_code": lookup_code, "is_active": is_active}


@service
@requires_menu("lookup")
def delete_lookup_code(
    ctx: Ctx,
    *,
    lookup_type: str,
    lookup_code: str,
) -> dict[str, Any]:
    """Xóa cứng Lookup Code nếu chưa dùng và không phải mã hệ thống.

    Nếu là IS_SYSTEM='Y' hoặc đã được dùng trong RECON_ISSUE → trả lỗi,
    đề nghị vô hiệu hóa thay vì xóa.
    """
    engine = get_recon_engine()
    require_admin(ctx, engine)
    with engine.begin() as conn:
        row = (
            conn.execute(
                select(recon_lookup_code).where(
                    recon_lookup_code.c.LOOKUP_TYPE == lookup_type,
                    recon_lookup_code.c.LOOKUP_CODE == lookup_code,
                )
            )
            .mappings()
            .first()
        )
        if not row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Mã '{lookup_code}' không tồn tại trong '{lookup_type}'.")

        is_sys = (row.get("IS_SYSTEM") or row.get("is_system") or "N") == "Y"
        if is_sys:
            raise ServiceError(
                ErrorCode.FORBIDDEN,
                f"Mã '{lookup_code}' là mã hệ thống, không thể xóa. Hãy vô hiệu hóa thay thế.",
            )

        # Kiểm tra xem mã đã dùng trong RECON_ISSUE chưa (chỉ áp dụng cho ISSUE_REASON)
        if lookup_type == "ISSUE_REASON":
            in_use = conn.execute(
                select(func.count(recon_issue.c.ID)).where(recon_issue.c.REASON_CODE == lookup_code)
            ).scalar()
            if in_use and in_use > 0:
                raise ServiceError(
                    ErrorCode.CONFLICT,
                    f"Mã '{lookup_code}' đã được dùng trong {in_use} bản ghi. Hãy vô hiệu hóa thay vì xóa.",
                )

        conn.execute(
            delete(recon_lookup_code).where(
                recon_lookup_code.c.LOOKUP_TYPE == lookup_type,
                recon_lookup_code.c.LOOKUP_CODE == lookup_code,
            )
        )
    _clear_cache()
    return {"lookup_type": lookup_type, "lookup_code": lookup_code}


@service
@requires_menu("lookup")
def delete_lookup_type(
    ctx: Ctx,
    *,
    lookup_type: str,
) -> dict[str, Any]:
    """Xóa cứng Lookup Type cùng toàn bộ mã của loại (dọn loại nhập test).

    Task 84: chỉ cấm 2 trường hợp — loại hệ thống (IS_SYSTEM='Y') và loại
    ISSUE_REASON có mã đang dùng trong RECON_ISSUE (giữ lịch sử như
    `delete_lookup_code`). Còn lại xóa mã của loại trước rồi xóa loại,
    trong cùng 1 transaction (FK mã → loại).
    """
    engine = get_recon_engine()
    require_admin(ctx, engine)
    with engine.begin() as conn:
        row = (
            conn.execute(select(recon_lookup_type).where(recon_lookup_type.c.LOOKUP_TYPE == lookup_type))
            .mappings()
            .first()
        )
        if not row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Loại danh mục '{lookup_type}' không tồn tại.")

        is_sys = (row.get("IS_SYSTEM") or row.get("is_system") or "N") == "Y"

        # Kiểm tra xem mã của loại đã dùng trong RECON_ISSUE chưa
        # (chỉ áp dụng cho ISSUE_REASON, như delete_lookup_code).
        # Kiểm tra TRƯỚC cấm hệ thống: ISSUE_REASON luôn là loại hệ
        # thống nên kiểm tra sau sẽ không bao giờ tới được nhánh này.
        if lookup_type == "ISSUE_REASON":
            in_use = conn.execute(
                select(func.count(recon_issue.c.ID)).where(
                    recon_issue.c.REASON_CODE.in_(
                        select(recon_lookup_code.c.LOOKUP_CODE).where(recon_lookup_code.c.LOOKUP_TYPE == lookup_type)
                    )
                )
            ).scalar()
            if in_use and in_use > 0:
                raise ServiceError(
                    ErrorCode.CONFLICT,
                    f"Loại '{lookup_type}' có {in_use} mã đang được dùng trong dữ liệu đối soát. "
                    "Hãy vô hiệu hóa thay vì xóa.",
                )

        if is_sys:
            raise ServiceError(
                ErrorCode.FORBIDDEN,
                f"Loại '{lookup_type}' là loại hệ thống, không thể xóa.",
            )

        conn.execute(delete(recon_lookup_code).where(recon_lookup_code.c.LOOKUP_TYPE == lookup_type))
        conn.execute(delete(recon_lookup_type).where(recon_lookup_type.c.LOOKUP_TYPE == lookup_type))
    _clear_cache()
    return {"lookup_type": lookup_type}
