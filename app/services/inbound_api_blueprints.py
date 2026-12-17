"""Blueprint Registry khai báo cho Inbound Data API Studio (Task 1016).

Chứa 2 gói mẫu chuẩn ERP đầy đủ (dữ liệu khai báo thuần, không hardcode nghiệp vụ vào engine):
1. ``O2C`` (Order-to-Cash): 3 Lookup Types, 6 Dataset ``RECON_DS_O2C_*``, 4 Inbound API phủ đủ 4 Auth modes.
2. ``P2P`` (Procure-to-Pay): 3 Lookup Types, 6 Dataset ``RECON_DS_P2P_*``, 4 Inbound API phủ đủ 4 Auth modes.

Bảo mật:
- Chỉ ``ADMIN`` hoặc ``TEMPLATE_OWNER`` được cài Blueprint (``_require_api_editor``).
- Tuyệt đối không trả plain secret từ ``install_inbound_blueprints`` (người dùng xoay khóa 1 lần khi cần cấp cho đối tác).
- Cài đặt idempotent 100%, không ghi đè Dataset/Lookup/API hiện hữu, ghi ``RECON_AUDIT_LOG``.
"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Engine, select

from app.core.audit import write_audit_log
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.dialect import resolve_conn_dialect_name
from app.db.engine import get_recon_engine
from app.db.helpers import pk_from_insert
from app.db.metadata import (
    recon_dataset,
    recon_dataset_col,
    recon_inbound_api,
    recon_lookup_code,
    recon_lookup_type,
)
from app.engine.catalog import invalidate_catalog_cache
from app.engine.dataset_ddl import create_physical_dataset_table, drop_physical_dataset_table
from app.schemas.dataset import DatasetColSpec, DatasetCreateDTO
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.inbound_api import InboundApiCreate
from app.services import lookup as lookup_service
from app.services import service
from app.services.dataset import _ensure_internal_dataset_source_conn
from app.services.inbound_api import (
    _require_api_editor,
    create_inbound_api,
    toggle_inbound_api_active,
)

# ---------------------------------------------------------------------------
# Declarative Blueprint Registry (O2C & P2P)
# ---------------------------------------------------------------------------


def _col(
    col_name: str,
    label: str,
    data_type: str = "STRING",
    *,
    req: bool = False,
    bk: bool = False,
    precision: int | None = None,
    scale: int | None = None,
    max_length: int | None = None,
) -> dict[str, Any]:
    return {
        "col_name": col_name,
        "label": label,
        "data_type": data_type,
        "is_required": req or bk,
        "is_business_key": bk,
        "precision": precision,
        "scale": scale,
        "max_length": max_length,
    }


INBOUND_BLUEPRINTS: dict[str, dict[str, Any]] = {
    "O2C": {
        "code": "O2C",
        "name": "Order-to-Cash (O2C)",
        "description": (
            "Quy trình bán hàng chuẩn ERP: Đơn hàng & Dòng chi tiết (HMAC), "
            "Phiếu giao hàng (Bearer ASYNC), Hóa đơn & Dòng chi tiết (API Key) "
            "và Chứng từ thanh toán (OAuth2 Client Credentials)."
        ),
        "lookups": [
            {
                "lookup_type": "O2C_ORDER_STATUS",
                "type_name": "Trạng thái đơn hàng O2C",
                "description": "Danh mục trạng thái vòng đời đơn hàng bán O2C",
                "codes": [
                    ("NEW", "Mới tạo", 1, "blue"),
                    ("CONFIRMED", "Đã xác nhận", 2, "indigo"),
                    ("SHIPPED", "Đã giao hàng", 3, "cyan"),
                    ("INVOICED", "Đã xuất hóa đơn", 4, "teal"),
                    ("CANCELLED", "Đã hủy", 5, "red"),
                ],
            },
            {
                "lookup_type": "O2C_CURRENCY",
                "type_name": "Tiền tệ O2C",
                "description": "Danh mục mã tiền tệ được phép cho quy trình O2C",
                "codes": [
                    ("VND", "Việt Nam Đồng", 1, "teal"),
                    ("USD", "Đô la Mỹ", 2, "blue"),
                    ("EUR", "Euro", 3, "indigo"),
                ],
            },
            {
                "lookup_type": "O2C_PAYMENT_METHOD",
                "type_name": "Phương thức thanh toán O2C",
                "description": "Danh mục hình thức thu tiền khách hàng O2C",
                "codes": [
                    ("BANK_TRANSFER", "Chuyển khoản ngân hàng", 1, "blue"),
                    ("CASH", "Tiền mặt", 2, "teal"),
                    ("CARD", "Thẻ thanh toán", 3, "indigo"),
                ],
            },
        ],
        "datasets": [
            {
                "code": "O2C_ORDER",
                "name": "Đơn hàng bán (O2C Order)",
                "description": "Bảng đầu mục đơn hàng bán trong quy trình Order-to-Cash",
                "default_write_mode": "UPSERT",
                "columns": [
                    _col("ORDER_NO", "Số đơn hàng", "STRING", req=True, bk=True, max_length=80),
                    _col("CUSTOMER_CODE", "Mã khách hàng", "STRING", req=True, max_length=80),
                    _col("CUSTOMER_NAME", "Tên khách hàng", "STRING", max_length=250),
                    _col("ORDER_DATE", "Ngày đơn hàng", "DATE", req=True),
                    _col("DUE_DATE", "Ngày đến hạn", "DATE"),
                    _col("CURRENCY", "Tiền tệ", "STRING", req=True, max_length=16),
                    _col("STATUS", "Trạng thái đơn", "STRING", req=True, max_length=32),
                    _col("TOTAL_AMOUNT", "Tổng tiền đơn", "NUMBER", req=True, precision=18, scale=2),
                    _col("CANCEL_REASON", "Lý do hủy", "STRING", max_length=300),
                    _col("ORDER_UUID", "Khóa UUID tự sinh", "STRING", max_length=40),
                    _col("CREATED_AT_VN", "Thời điểm tạo (VN)", "STRING", max_length=32),
                    _col("SOURCE_SYS", "Hệ thống nguồn", "STRING", max_length=40),
                ],
            },
            {
                "code": "O2C_ORDER_LINE",
                "name": "Chi tiết dòng đơn hàng (O2C Order Line)",
                "description": "Bảng chi tiết dòng hàng hóa của đơn hàng bán O2C",
                "default_write_mode": "UPSERT",
                "columns": [
                    _col("ORDER_NO", "Số đơn hàng", "STRING", req=True, bk=True, max_length=80),
                    _col("ORDER_ID", "ID đơn hàng cha", "NUMBER", precision=19, scale=0),
                    _col("LINE_NO", "Số dòng", "NUMBER", req=True, bk=True, precision=10, scale=0),
                    _col("SKU", "Mã hàng hóa", "STRING", req=True, max_length=80),
                    _col("ITEM_NAME", "Tên hàng hóa", "STRING", max_length=250),
                    _col("QTY", "Số lượng", "NUMBER", req=True, precision=18, scale=4),
                    _col("UNIT_PRICE", "Đơn giá", "NUMBER", req=True, precision=18, scale=2),
                    _col("LINE_AMOUNT", "Thành tiền dòng", "NUMBER", precision=18, scale=2),
                    _col("LINE_CALC_AMT", "Thành tiền tự tính", "NUMBER", precision=18, scale=2),
                ],
            },
            {
                "code": "O2C_SHIPMENT",
                "name": "Phiếu giao hàng (O2C Shipment)",
                "description": "Bảng chứng từ xuất kho / giao hàng O2C",
                "default_write_mode": "UPSERT",
                "columns": [
                    _col("SHIPMENT_NO", "Số phiếu giao", "STRING", req=True, bk=True, max_length=80),
                    _col("ORDER_NO", "Số đơn hàng", "STRING", req=True, max_length=80),
                    _col("SHIP_DATE", "Ngày giao hàng", "DATE", req=True),
                    _col("WAREHOUSE_CODE", "Mã kho xuất", "STRING", max_length=60),
                    _col("CARRIER", "Đơn vị vận chuyển", "STRING", max_length=120),
                    _col("STATUS", "Trạng thái giao", "STRING", max_length=32),
                ],
            },
            {
                "code": "O2C_INVOICE",
                "name": "Hóa đơn bán hàng (O2C Invoice)",
                "description": "Bảng đầu mục hóa đơn bán hàng O2C",
                "default_write_mode": "UPSERT",
                "columns": [
                    _col("INVOICE_NO", "Số hóa đơn", "STRING", req=True, bk=True, max_length=80),
                    _col("ORDER_NO", "Số đơn hàng", "STRING", req=True, max_length=80),
                    _col("INVOICE_DATE", "Ngày hóa đơn", "DATE", req=True),
                    _col("CURRENCY", "Tiền tệ", "STRING", req=True, max_length=16),
                    _col("TOTAL_AMOUNT", "Tổng tiền hóa đơn", "NUMBER", req=True, precision=18, scale=2),
                    _col("TAX_AMOUNT", "Tiền thuế", "NUMBER", precision=18, scale=2),
                ],
            },
            {
                "code": "O2C_INVOICE_LINE",
                "name": "Chi tiết dòng hóa đơn (O2C Invoice Line)",
                "description": "Bảng dòng chi tiết của hóa đơn bán hàng O2C",
                "default_write_mode": "UPSERT",
                "columns": [
                    _col("INVOICE_NO", "Số hóa đơn", "STRING", req=True, bk=True, max_length=80),
                    _col("LINE_NO", "Số dòng", "NUMBER", req=True, bk=True, precision=10, scale=0),
                    _col("SKU", "Mã hàng hóa", "STRING", req=True, max_length=80),
                    _col("QTY", "Số lượng", "NUMBER", req=True, precision=18, scale=4),
                    _col("UNIT_PRICE", "Đơn giá", "NUMBER", req=True, precision=18, scale=2),
                    _col("LINE_AMOUNT", "Thành tiền dòng", "NUMBER", precision=18, scale=2),
                ],
            },
            {
                "code": "O2C_PAYMENT",
                "name": "Chứng từ thanh toán (O2C Payment)",
                "description": "Bảng ghi nhận thu tiền khách hàng O2C",
                "default_write_mode": "UPSERT",
                "columns": [
                    _col("PAYMENT_NO", "Số chứng từ thu", "STRING", req=True, bk=True, max_length=80),
                    _col("INVOICE_NO", "Số hóa đơn", "STRING", req=True, max_length=80),
                    _col("PAYMENT_DATE", "Ngày thanh toán", "DATE", req=True),
                    _col("PAYMENT_METHOD", "Phương thức TT", "STRING", req=True, max_length=40),
                    _col("CURRENCY", "Tiền tệ", "STRING", req=True, max_length=16),
                    _col("PAID_AMOUNT", "Số tiền thanh toán", "NUMBER", req=True, precision=18, scale=2),
                    _col("BANK_REF", "Mã tham chiếu NH", "STRING", max_length=120),
                ],
            },
        ],
        "apis": [
            {
                "code": "O2C_ORDER_API",
                "name": "O2C — Tiếp nhận Đơn hàng & Dòng chi tiết",
                "description": "Nhận đơn hàng bán Cha–Con từ ERP qua HMAC-SHA256 đồng bộ (SYNC).",
                "execution_mode": "SYNC",
                "allowed_methods": ["POST", "PUT", "DELETE"],
                "auth_type": "HMAC_SHA256",
                "delete_policy": "SOFT_DELETE",
                "event_version_col": "event_version",
                "action_mode_config": {"mode": "PAYLOAD_FIELD", "action_field": "action"},
                "post_action_config": {"emit_outbound_event": True, "event_type": "INBOUND_API_APPLIED"},
                "validation_rules": {
                    "records_path": "$",
                    "fields": [
                        {
                            "rule_id": "o2c_ord_no_req",
                            "name": "Bắt buộc số đơn hàng",
                            "field": "order_no",
                            "required": True,
                            "data_type": "STRING",
                            "apply_on_actions": ["INSERT", "UPDATE", "DELETE"],
                            "message": "Số đơn hàng (order_no) là bắt buộc.",
                        },
                        {
                            "rule_id": "o2c_ord_no_len",
                            "name": "Độ dài tối thiểu số đơn hàng",
                            "field": "order_no",
                            "min_length": 3,
                            "apply_on_actions": ["INSERT", "UPDATE"],
                            "message": "Số đơn hàng (order_no) phải có tối thiểu 3 ký tự.",
                        },
                        {
                            "field": "customer_code",
                            "required": True,
                            "data_type": "STRING",
                            "apply_on_actions": ["INSERT", "UPDATE"],
                        },
                        {
                            "field": "order_date",
                            "required": True,
                            "data_type": "DATE",
                            "apply_on_actions": ["INSERT", "UPDATE"],
                        },
                        {
                            "field": "currency",
                            "required": True,
                            "lookup": {"lookup_type": "O2C_CURRENCY"},
                            "apply_on_actions": ["INSERT", "UPDATE"],
                        },
                        {
                            "field": "status",
                            "required": True,
                            "lookup": {"lookup_type": "O2C_ORDER_STATUS"},
                            "apply_on_actions": ["INSERT", "UPDATE"],
                        },
                        {
                            "field": "total_amount",
                            "required": True,
                            "data_type": "DECIMAL",
                            "min_value": "0",
                            "apply_on_actions": ["INSERT", "UPDATE"],
                        },
                        {
                            "field": "sku",
                            "records_path": "$.lines[*]",
                            "required": True,
                            "data_type": "STRING",
                            "apply_on_actions": ["INSERT", "UPDATE"],
                        },
                        {
                            "field": "qty",
                            "records_path": "$.lines[*]",
                            "required": True,
                            "data_type": "DECIMAL",
                            "min_value": "1",
                            "apply_on_actions": ["INSERT", "UPDATE"],
                        },
                        {
                            "field": "unit_price",
                            "records_path": "$.lines[*]",
                            "required": True,
                            "data_type": "DECIMAL",
                            "min_value": "0",
                            "apply_on_actions": ["INSERT", "UPDATE"],
                        },
                    ],
                    "conditional": [
                        {
                            "name": "cancel_reason_required",
                            "when": {"field": "status", "op": "eq", "value": "CANCELLED"},
                            "then_required": ["cancel_reason"],
                            "apply_on_actions": ["INSERT", "UPDATE"],
                            "message": "Đơn hàng trạng thái CANCELLED bắt buộc khai báo lý do hủy (cancel_reason).",
                        }
                    ],
                    "cross_field": [
                        {
                            "name": "order_total_matches_lines",
                            "left": "total_amount",
                            "op": "eq",
                            "right": "sum(lines.qty * lines.unit_price)",
                            "compare_as": "DECIMAL",
                            "apply_on_actions": ["INSERT", "UPDATE"],
                            "message": "Tổng tiền đơn hàng (total_amount) phải khớp tổng (qty * unit_price) các dòng chi tiết.",
                        }
                    ],
                    "referential": [],
                },
                "targets": [
                    {
                        "step_order": 1,
                        "target_name": "Order Header",
                        "dataset_code": "O2C_ORDER",
                        "records_path": "$",
                        "write_action_default": "ACTION_DRIVEN",
                        "business_key_cols": ["ORDER_NO"],
                        "field_mapping": {
                            "ORDER_NO": "order_no",
                            "CUSTOMER_CODE": "customer_code",
                            "CUSTOMER_NAME": "customer_name",
                            "ORDER_DATE": "order_date",
                            "DUE_DATE": "due_date",
                            "CURRENCY": "currency",
                            "STATUS": "status",
                            "TOTAL_AMOUNT": "total_amount",
                            "CANCEL_REASON": "cancel_reason",
                            "ORDER_UUID": {
                                "source": "AUTO_KEY",
                                "auto_key_kind": "UUIDV7",
                                "write_on": "INSERT_ONLY",
                            },
                            "CREATED_AT_VN": {
                                "source": "SYSTEM",
                                "system_var": "$now_vn",
                                "write_on": "INSERT_ONLY",
                            },
                            "SOURCE_SYS": {
                                "source": "CONSTANT",
                                "value": "O2C_ERP",
                                "write_on": "INSERT_ONLY",
                            },
                        },
                    },
                    {
                        "step_order": 2,
                        "target_name": "Order Lines",
                        "dataset_code": "O2C_ORDER_LINE",
                        "records_path": "$.lines[*]",
                        "parent_key_inherit": {"ORDER_NO": "order_no"},
                        "write_action_default": "REPLACE_BY_PARENT_KEY",
                        "business_key_cols": ["ORDER_NO", "LINE_NO"],
                        "parent_key_cols": ["ORDER_NO"],
                        "field_mapping": {
                            "ORDER_ID": {"source": "PARENT_REF", "parent_ref": "$parent.__ID"},
                            "LINE_NO": "line_no",
                            "SKU": "sku",
                            "ITEM_NAME": "item_name",
                            "QTY": "qty",
                            "UNIT_PRICE": "unit_price",
                            "LINE_AMOUNT": "line_amount",
                            "LINE_CALC_AMT": {
                                "source": "EXPR",
                                "expr": "round(qty * unit_price, 2)",
                            },
                        },
                    },
                ],
            },
            {
                "code": "O2C_SHIPMENT_API",
                "name": "O2C — Tiếp nhận Phiếu giao hàng (ASYNC)",
                "description": "Nhận phiếu giao hàng WMS qua Bearer Token bất đồng bộ (ASYNC 202), đối chiếu khóa cha O2C_ORDER.",
                "execution_mode": "ASYNC",
                "async_validate_on_ingest": True,
                "allowed_methods": ["POST", "PUT", "DELETE"],
                "auth_type": "BEARER_TOKEN",
                "delete_policy": "SOFT_DELETE",
                "event_version_col": "event_version",
                "action_mode_config": {"mode": "PAYLOAD_FIELD", "action_field": "action"},
                "post_action_config": {"emit_outbound_event": True, "event_type": "INBOUND_API_APPLIED"},
                "validation_rules": {
                    "records_path": "$",
                    "fields": [
                        {"field": "shipment_no", "required": True, "data_type": "STRING", "min_length": 3},
                        {"field": "order_no", "required": True, "data_type": "STRING"},
                        {"field": "ship_date", "required": True, "data_type": "DATE"},
                    ],
                    "conditional": [],
                    "cross_field": [],
                    "referential": [
                        {
                            "field": "order_no",
                            "dataset_code": "O2C_ORDER",
                            "key_col": "ORDER_NO",
                            "exclude_deleted": True,
                            "message": "Đơn hàng gốc (order_no) không tồn tại hoặc đã bị xóa mềm trong O2C_ORDER.",
                        }
                    ],
                },
                "targets": [
                    {
                        "step_order": 1,
                        "target_name": "Shipment Header",
                        "dataset_code": "O2C_SHIPMENT",
                        "records_path": "$",
                        "write_action_default": "ACTION_DRIVEN",
                        "business_key_cols": ["SHIPMENT_NO"],
                        "field_mapping": {
                            "SHIPMENT_NO": "shipment_no",
                            "ORDER_NO": "order_no",
                            "SHIP_DATE": "ship_date",
                            "WAREHOUSE_CODE": "warehouse_code",
                            "CARRIER": "carrier",
                            "STATUS": "status",
                        },
                    }
                ],
            },
            {
                "code": "O2C_INVOICE_API",
                "name": "O2C — Tiếp nhận Hóa đơn & Dòng chi tiết",
                "description": "Nhận hóa đơn bán hàng Cha–Con qua X-API-Key đồng bộ (SYNC), kiểm tra khóa cha O2C_ORDER và tổng tiền.",
                "execution_mode": "SYNC",
                "allowed_methods": ["POST", "PUT", "DELETE"],
                "auth_type": "API_KEY",
                "api_key_header": "X-API-Key",
                "delete_policy": "SOFT_DELETE",
                "event_version_col": "event_version",
                "action_mode_config": {"mode": "PAYLOAD_FIELD", "action_field": "action"},
                "post_action_config": {"emit_outbound_event": True, "event_type": "INBOUND_API_APPLIED"},
                "validation_rules": {
                    "records_path": "$",
                    "fields": [
                        {"field": "invoice_no", "required": True, "data_type": "STRING", "min_length": 3},
                        {"field": "order_no", "required": True, "data_type": "STRING"},
                        {"field": "invoice_date", "required": True, "data_type": "DATE"},
                        {
                            "field": "currency",
                            "required": True,
                            "lookup": {"lookup_type": "O2C_CURRENCY"},
                        },
                        {"field": "total_amount", "required": True, "data_type": "DECIMAL", "min_value": "0"},
                        {
                            "field": "sku",
                            "records_path": "$.lines[*]",
                            "required": True,
                            "data_type": "STRING",
                        },
                        {
                            "field": "qty",
                            "records_path": "$.lines[*]",
                            "required": True,
                            "data_type": "DECIMAL",
                            "min_value": "1",
                        },
                        {
                            "field": "unit_price",
                            "records_path": "$.lines[*]",
                            "required": True,
                            "data_type": "DECIMAL",
                            "min_value": "0",
                        },
                    ],
                    "conditional": [],
                    "cross_field": [
                        {
                            "name": "invoice_total_matches_lines",
                            "left": "total_amount",
                            "op": "eq",
                            "right": "sum(lines.qty * lines.unit_price)",
                            "compare_as": "DECIMAL",
                            "message": "Tổng tiền hóa đơn (total_amount) phải bằng tổng (qty * unit_price) các dòng chi tiết.",
                        }
                    ],
                    "referential": [
                        {
                            "field": "order_no",
                            "dataset_code": "O2C_ORDER",
                            "key_col": "ORDER_NO",
                            "exclude_deleted": True,
                            "message": "Đơn hàng gốc (order_no) không tồn tại hoặc đã bị xóa trong O2C_ORDER.",
                        }
                    ],
                },
                "targets": [
                    {
                        "step_order": 1,
                        "target_name": "Invoice Header",
                        "dataset_code": "O2C_INVOICE",
                        "records_path": "$",
                        "write_action_default": "ACTION_DRIVEN",
                        "business_key_cols": ["INVOICE_NO"],
                        "field_mapping": {
                            "INVOICE_NO": "invoice_no",
                            "ORDER_NO": "order_no",
                            "INVOICE_DATE": "invoice_date",
                            "CURRENCY": "currency",
                            "TOTAL_AMOUNT": "total_amount",
                            "TAX_AMOUNT": "tax_amount",
                        },
                    },
                    {
                        "step_order": 2,
                        "target_name": "Invoice Lines",
                        "dataset_code": "O2C_INVOICE_LINE",
                        "records_path": "$.lines[*]",
                        "parent_key_inherit": {"INVOICE_NO": "invoice_no"},
                        "write_action_default": "REPLACE_BY_PARENT_KEY",
                        "business_key_cols": ["INVOICE_NO", "LINE_NO"],
                        "parent_key_cols": ["INVOICE_NO"],
                        "field_mapping": {
                            "LINE_NO": "line_no",
                            "SKU": "sku",
                            "QTY": "qty",
                            "UNIT_PRICE": "unit_price",
                            "LINE_AMOUNT": "line_amount",
                        },
                    },
                ],
            },
            {
                "code": "O2C_PAYMENT_API",
                "name": "O2C — Tiếp nhận Chứng từ thanh toán (OAuth2)",
                "description": "Nhận chứng từ thu tiền qua OAuth2 Client Credentials (RFC 6749), kiểm tra hóa đơn O2C_INVOICE & phương thức TT.",
                "execution_mode": "SYNC",
                "allowed_methods": ["POST", "PUT", "DELETE"],
                "auth_type": "OAUTH2_CLIENT_CREDENTIALS",
                "oauth_client_id": "o2c-erp-payment",
                "oauth_token_ttl_sec": 3600,
                "oauth_scope": "o2c:payment:write",
                "delete_policy": "SOFT_DELETE",
                "event_version_col": "event_version",
                "action_mode_config": {"mode": "PAYLOAD_FIELD", "action_field": "action"},
                "post_action_config": {"emit_outbound_event": True, "event_type": "INBOUND_API_APPLIED"},
                "validation_rules": {
                    "records_path": "$",
                    "fields": [
                        {"field": "payment_no", "required": True, "data_type": "STRING", "min_length": 3},
                        {"field": "invoice_no", "required": True, "data_type": "STRING"},
                        {"field": "payment_date", "required": True, "data_type": "DATE"},
                        {
                            "field": "payment_method",
                            "required": True,
                            "lookup": {"lookup_type": "O2C_PAYMENT_METHOD"},
                        },
                        {
                            "field": "currency",
                            "required": True,
                            "lookup": {"lookup_type": "O2C_CURRENCY"},
                        },
                        {"field": "paid_amount", "required": True, "data_type": "DECIMAL", "min_value": "0.01"},
                    ],
                    "conditional": [],
                    "cross_field": [],
                    "referential": [
                        {
                            "field": "invoice_no",
                            "dataset_code": "O2C_INVOICE",
                            "key_col": "INVOICE_NO",
                            "exclude_deleted": True,
                            "message": "Số hóa đơn (invoice_no) không tồn tại hoặc đã bị xóa trong O2C_INVOICE.",
                        }
                    ],
                },
                "targets": [
                    {
                        "step_order": 1,
                        "target_name": "Payment Record",
                        "dataset_code": "O2C_PAYMENT",
                        "records_path": "$",
                        "write_action_default": "ACTION_DRIVEN",
                        "business_key_cols": ["PAYMENT_NO"],
                        "field_mapping": {
                            "PAYMENT_NO": "payment_no",
                            "INVOICE_NO": "invoice_no",
                            "PAYMENT_DATE": "payment_date",
                            "PAYMENT_METHOD": "payment_method",
                            "CURRENCY": "currency",
                            "PAID_AMOUNT": "paid_amount",
                            "BANK_REF": "bank_ref",
                        },
                    }
                ],
            },
        ],
    },
    "P2P": {
        "code": "P2P",
        "name": "Procure-to-Pay (P2P)",
        "description": (
            "Quy trình mua hàng chuẩn ERP: Đơn mua hàng PO & Dòng chi tiết (HMAC), "
            "Phiếu nhập kho GRN (API Key ASYNC), Hóa đơn NCC AP Invoice & Dòng (Bearer + When/Then tỷ giá) "
            "và Thanh toán NCC (OAuth2 Client Credentials)."
        ),
        "lookups": [
            {
                "lookup_type": "P2P_PO_STATUS",
                "type_name": "Trạng thái đơn mua hàng P2P",
                "description": "Danh mục trạng thái vòng đời đơn mua hàng (Purchase Order)",
                "codes": [
                    ("DRAFT", "Nháp", 1, "gray"),
                    ("APPROVED", "Đã duyệt", 2, "blue"),
                    ("RECEIVED", "Đã nhận hàng", 3, "cyan"),
                    ("CLOSED", "Đã đóng", 4, "teal"),
                    ("CANCELLED", "Đã hủy", 5, "red"),
                ],
            },
            {
                "lookup_type": "P2P_CURRENCY",
                "type_name": "Tiền tệ P2P",
                "description": "Danh mục mã tiền tệ được phép cho quy trình P2P",
                "codes": [
                    ("VND", "Việt Nam Đồng", 1, "teal"),
                    ("USD", "Đô la Mỹ", 2, "blue"),
                    ("EUR", "Euro", 3, "indigo"),
                ],
            },
            {
                "lookup_type": "P2P_PAY_STATUS",
                "type_name": "Trạng thái thanh toán NCC P2P",
                "description": "Danh mục trạng thái chi trả nhà cung cấp P2P",
                "codes": [
                    ("PAID", "Đã thanh toán đủ", 1, "teal"),
                    ("PARTIAL", "Thanh toán một phần", 2, "yellow"),
                    ("VOID", "Đã hủy chi", 3, "red"),
                ],
            },
        ],
        "datasets": [
            {
                "code": "P2P_PO",
                "name": "Đơn mua hàng (P2P PO)",
                "description": "Bảng đầu mục đơn mua hàng trong quy trình Procure-to-Pay",
                "default_write_mode": "UPSERT",
                "columns": [
                    _col("PO_NO", "Số đơn mua hàng", "STRING", req=True, bk=True, max_length=80),
                    _col("VENDOR_CODE", "Mã nhà cung cấp", "STRING", req=True, max_length=80),
                    _col("VENDOR_NAME", "Tên nhà cung cấp", "STRING", max_length=250),
                    _col("PO_DATE", "Ngày lập PO", "DATE", req=True),
                    _col("CURRENCY", "Tiền tệ", "STRING", req=True, max_length=16),
                    _col("STATUS", "Trạng thái PO", "STRING", req=True, max_length=32),
                    _col("TOTAL_AMOUNT", "Tổng tiền PO", "NUMBER", req=True, precision=18, scale=2),
                ],
            },
            {
                "code": "P2P_PO_LINE",
                "name": "Chi tiết dòng đơn mua hàng (P2P PO Line)",
                "description": "Bảng chi tiết mặt hàng đặt mua trong đơn PO",
                "default_write_mode": "UPSERT",
                "columns": [
                    _col("PO_NO", "Số đơn mua hàng", "STRING", req=True, bk=True, max_length=80),
                    _col("LINE_NO", "Số dòng", "NUMBER", req=True, bk=True, precision=10, scale=0),
                    _col("ITEM_CODE", "Mã vật tư / hàng hóa", "STRING", req=True, max_length=80),
                    _col("QTY", "Số lượng đặt", "NUMBER", req=True, precision=18, scale=4),
                    _col("UNIT_PRICE", "Đơn giá mua", "NUMBER", req=True, precision=18, scale=2),
                    _col("LINE_AMOUNT", "Thành tiền dòng", "NUMBER", precision=18, scale=2),
                ],
            },
            {
                "code": "P2P_GRN",
                "name": "Phiếu nhập kho (P2P GRN)",
                "description": "Bảng ghi nhận nhập kho hàng hóa từ nhà cung cấp",
                "default_write_mode": "UPSERT",
                "columns": [
                    _col("GRN_NO", "Số phiếu nhập kho", "STRING", req=True, bk=True, max_length=80),
                    _col("PO_NO", "Số đơn mua hàng", "STRING", req=True, max_length=80),
                    _col("RECEIPT_DATE", "Ngày nhập kho", "DATE", req=True),
                    _col("WAREHOUSE_CODE", "Mã kho nhận", "STRING", max_length=60),
                    _col("RECEIVED_QTY", "Tổng SL thực nhận", "NUMBER", req=True, precision=18, scale=4),
                ],
            },
            {
                "code": "P2P_AP_INV",
                "name": "Hóa đơn nhà cung cấp (P2P AP Invoice)",
                "description": "Bảng đầu mục hóa đơn công nợ phải trả nhà cung cấp",
                "default_write_mode": "UPSERT",
                "columns": [
                    _col("AP_INV_NO", "Số hóa đơn NCC", "STRING", req=True, bk=True, max_length=80),
                    _col("PO_NO", "Số đơn mua hàng", "STRING", req=True, max_length=80),
                    _col("VENDOR_CODE", "Mã nhà cung cấp", "STRING", req=True, max_length=80),
                    _col("INVOICE_DATE", "Ngày hóa đơn", "DATE", req=True),
                    _col("CURRENCY", "Tiền tệ", "STRING", req=True, max_length=16),
                    _col("FX_RATE", "Tỷ giá quy đổi", "NUMBER", precision=18, scale=6),
                    _col("TOTAL_AMOUNT", "Tổng tiền hóa đơn", "NUMBER", req=True, precision=18, scale=2),
                ],
            },
            {
                "code": "P2P_AP_INV_LINE",
                "name": "Chi tiết dòng hóa đơn NCC (P2P AP Inv Line)",
                "description": "Bảng dòng chi tiết hóa đơn công nợ phải trả nhà cung cấp",
                "default_write_mode": "UPSERT",
                "columns": [
                    _col("AP_INV_NO", "Số hóa đơn NCC", "STRING", req=True, bk=True, max_length=80),
                    _col("LINE_NO", "Số dòng", "NUMBER", req=True, bk=True, precision=10, scale=0),
                    _col("ITEM_CODE", "Mã vật tư / hàng hóa", "STRING", req=True, max_length=80),
                    _col("QTY", "Số lượng hóa đơn", "NUMBER", req=True, precision=18, scale=4),
                    _col("UNIT_PRICE", "Đơn giá", "NUMBER", req=True, precision=18, scale=2),
                    _col("LINE_AMOUNT", "Thành tiền dòng", "NUMBER", precision=18, scale=2),
                ],
            },
            {
                "code": "P2P_PAYMENT",
                "name": "Thanh toán nhà cung cấp (P2P Payment)",
                "description": "Bảng chứng từ chi trả công nợ nhà cung cấp",
                "default_write_mode": "UPSERT",
                "columns": [
                    _col("PAY_NO", "Số chứng từ chi", "STRING", req=True, bk=True, max_length=80),
                    _col("AP_INV_NO", "Số hóa đơn NCC", "STRING", req=True, max_length=80),
                    _col("PAY_DATE", "Ngày chi tiền", "DATE", req=True),
                    _col("PAY_STATUS", "Trạng thái chi", "STRING", req=True, max_length=32),
                    _col("CURRENCY", "Tiền tệ", "STRING", req=True, max_length=16),
                    _col("PAID_AMOUNT", "Số tiền đã chi", "NUMBER", req=True, precision=18, scale=2),
                ],
            },
        ],
        "apis": [
            {
                "code": "P2P_PO_API",
                "name": "P2P — Tiếp nhận Đơn mua hàng (PO) & Dòng chi tiết",
                "description": "Nhận đơn mua hàng Cha–Con qua HMAC-SHA256 đồng bộ (SYNC), kiểm tra Lookup và tổng dòng con.",
                "execution_mode": "SYNC",
                "allowed_methods": ["POST", "PUT", "DELETE"],
                "auth_type": "HMAC_SHA256",
                "delete_policy": "SOFT_DELETE",
                "event_version_col": "event_version",
                "action_mode_config": {"mode": "PAYLOAD_FIELD", "action_field": "action"},
                "post_action_config": {"emit_outbound_event": True, "event_type": "INBOUND_API_APPLIED"},
                "validation_rules": {
                    "records_path": "$",
                    "fields": [
                        {"field": "po_no", "required": True, "data_type": "STRING", "min_length": 3},
                        {"field": "vendor_code", "required": True, "data_type": "STRING"},
                        {"field": "po_date", "required": True, "data_type": "DATE"},
                        {
                            "field": "currency",
                            "required": True,
                            "lookup": {"lookup_type": "P2P_CURRENCY"},
                        },
                        {
                            "field": "status",
                            "required": True,
                            "lookup": {"lookup_type": "P2P_PO_STATUS"},
                        },
                        {"field": "total_amount", "required": True, "data_type": "DECIMAL", "min_value": "0"},
                        {
                            "field": "item_code",
                            "records_path": "$.lines[*]",
                            "required": True,
                            "data_type": "STRING",
                        },
                        {
                            "field": "qty",
                            "records_path": "$.lines[*]",
                            "required": True,
                            "data_type": "DECIMAL",
                            "min_value": "1",
                        },
                        {
                            "field": "unit_price",
                            "records_path": "$.lines[*]",
                            "required": True,
                            "data_type": "DECIMAL",
                            "min_value": "0",
                        },
                    ],
                    "conditional": [],
                    "cross_field": [
                        {
                            "name": "po_total_matches_lines",
                            "left": "total_amount",
                            "op": "eq",
                            "right": "sum(lines.qty * lines.unit_price)",
                            "compare_as": "DECIMAL",
                            "message": "Tổng tiền đơn mua hàng (total_amount) phải bằng tổng (qty * unit_price) các dòng chi tiết.",
                        }
                    ],
                    "referential": [],
                },
                "targets": [
                    {
                        "step_order": 1,
                        "target_name": "PO Header",
                        "dataset_code": "P2P_PO",
                        "records_path": "$",
                        "write_action_default": "ACTION_DRIVEN",
                        "business_key_cols": ["PO_NO"],
                        "field_mapping": {
                            "PO_NO": "po_no",
                            "VENDOR_CODE": "vendor_code",
                            "VENDOR_NAME": "vendor_name",
                            "PO_DATE": "po_date",
                            "CURRENCY": "currency",
                            "STATUS": "status",
                            "TOTAL_AMOUNT": "total_amount",
                        },
                    },
                    {
                        "step_order": 2,
                        "target_name": "PO Lines",
                        "dataset_code": "P2P_PO_LINE",
                        "records_path": "$.lines[*]",
                        "parent_key_inherit": {"PO_NO": "po_no"},
                        "write_action_default": "REPLACE_BY_PARENT_KEY",
                        "business_key_cols": ["PO_NO", "LINE_NO"],
                        "parent_key_cols": ["PO_NO"],
                        "field_mapping": {
                            "LINE_NO": "line_no",
                            "ITEM_CODE": "item_code",
                            "QTY": "qty",
                            "UNIT_PRICE": "unit_price",
                            "LINE_AMOUNT": "line_amount",
                        },
                    },
                ],
            },
            {
                "code": "P2P_GRN_API",
                "name": "P2P — Tiếp nhận Phiếu nhập kho GRN (ASYNC)",
                "description": "Nhận phiếu nhập kho WMS qua X-API-Key bất đồng bộ (ASYNC 202), đối chiếu khóa cha P2P_PO.",
                "execution_mode": "ASYNC",
                "async_validate_on_ingest": True,
                "allowed_methods": ["POST", "PUT", "DELETE"],
                "auth_type": "API_KEY",
                "api_key_header": "X-API-Key",
                "delete_policy": "SOFT_DELETE",
                "event_version_col": "event_version",
                "action_mode_config": {"mode": "PAYLOAD_FIELD", "action_field": "action"},
                "post_action_config": {"emit_outbound_event": True, "event_type": "INBOUND_API_APPLIED"},
                "validation_rules": {
                    "records_path": "$",
                    "fields": [
                        {"field": "grn_no", "required": True, "data_type": "STRING", "min_length": 3},
                        {"field": "po_no", "required": True, "data_type": "STRING"},
                        {"field": "receipt_date", "required": True, "data_type": "DATE"},
                        {"field": "received_qty", "required": True, "data_type": "DECIMAL", "min_value": "0.01"},
                    ],
                    "conditional": [],
                    "cross_field": [],
                    "referential": [
                        {
                            "field": "po_no",
                            "dataset_code": "P2P_PO",
                            "key_col": "PO_NO",
                            "exclude_deleted": True,
                            "message": "Số đơn mua hàng (po_no) không tồn tại hoặc đã bị xóa trong P2P_PO.",
                        }
                    ],
                },
                "targets": [
                    {
                        "step_order": 1,
                        "target_name": "GRN Record",
                        "dataset_code": "P2P_GRN",
                        "records_path": "$",
                        "write_action_default": "ACTION_DRIVEN",
                        "business_key_cols": ["GRN_NO"],
                        "field_mapping": {
                            "GRN_NO": "grn_no",
                            "PO_NO": "po_no",
                            "RECEIPT_DATE": "receipt_date",
                            "WAREHOUSE_CODE": "warehouse_code",
                            "RECEIVED_QTY": "received_qty",
                        },
                    }
                ],
            },
            {
                "code": "P2P_AP_INVOICE_API",
                "name": "P2P — Tiếp nhận Hóa đơn NCC (AP Invoice) & Dòng chi tiết",
                "description": "Nhận hóa đơn NCC Cha–Con qua Bearer Token (SYNC), kiểm tra khóa cha PO, tỷ giá ngoại tệ và tổng tiền.",
                "execution_mode": "SYNC",
                "allowed_methods": ["POST", "PUT", "DELETE"],
                "auth_type": "BEARER_TOKEN",
                "delete_policy": "SOFT_DELETE",
                "event_version_col": "event_version",
                "action_mode_config": {"mode": "PAYLOAD_FIELD", "action_field": "action"},
                "post_action_config": {"emit_outbound_event": True, "event_type": "INBOUND_API_APPLIED"},
                "validation_rules": {
                    "records_path": "$",
                    "fields": [
                        {"field": "ap_inv_no", "required": True, "data_type": "STRING", "min_length": 3},
                        {"field": "po_no", "required": True, "data_type": "STRING"},
                        {"field": "vendor_code", "required": True, "data_type": "STRING"},
                        {"field": "invoice_date", "required": True, "data_type": "DATE"},
                        {
                            "field": "currency",
                            "required": True,
                            "lookup": {"lookup_type": "P2P_CURRENCY"},
                        },
                        {"field": "total_amount", "required": True, "data_type": "DECIMAL", "min_value": "0"},
                        {
                            "field": "item_code",
                            "records_path": "$.lines[*]",
                            "required": True,
                            "data_type": "STRING",
                        },
                        {
                            "field": "qty",
                            "records_path": "$.lines[*]",
                            "required": True,
                            "data_type": "DECIMAL",
                            "min_value": "1",
                        },
                        {
                            "field": "unit_price",
                            "records_path": "$.lines[*]",
                            "required": True,
                            "data_type": "DECIMAL",
                            "min_value": "0",
                        },
                    ],
                    "conditional": [
                        {
                            "name": "fx_rate_required_non_vnd",
                            "when": {"field": "currency", "op": "neq", "value": "VND"},
                            "then_required": ["fx_rate"],
                            "message": "Hóa đơn NCC ngoại tệ (currency != VND) bắt buộc khai báo tỷ giá (fx_rate).",
                        }
                    ],
                    "cross_field": [
                        {
                            "name": "ap_inv_total_matches_lines",
                            "left": "total_amount",
                            "op": "eq",
                            "right": "sum(lines.qty * lines.unit_price)",
                            "compare_as": "DECIMAL",
                            "message": "Tổng tiền hóa đơn NCC (total_amount) phải bằng tổng (qty * unit_price) các dòng chi tiết.",
                        }
                    ],
                    "referential": [
                        {
                            "field": "po_no",
                            "dataset_code": "P2P_PO",
                            "key_col": "PO_NO",
                            "exclude_deleted": True,
                            "message": "Số đơn mua hàng (po_no) không tồn tại hoặc đã bị xóa trong P2P_PO.",
                        }
                    ],
                },
                "targets": [
                    {
                        "step_order": 1,
                        "target_name": "AP Invoice Header",
                        "dataset_code": "P2P_AP_INV",
                        "records_path": "$",
                        "write_action_default": "ACTION_DRIVEN",
                        "business_key_cols": ["AP_INV_NO"],
                        "field_mapping": {
                            "AP_INV_NO": "ap_inv_no",
                            "PO_NO": "po_no",
                            "VENDOR_CODE": "vendor_code",
                            "INVOICE_DATE": "invoice_date",
                            "CURRENCY": "currency",
                            "FX_RATE": "fx_rate",
                            "TOTAL_AMOUNT": "total_amount",
                        },
                    },
                    {
                        "step_order": 2,
                        "target_name": "AP Invoice Lines",
                        "dataset_code": "P2P_AP_INV_LINE",
                        "records_path": "$.lines[*]",
                        "parent_key_inherit": {"AP_INV_NO": "ap_inv_no"},
                        "write_action_default": "REPLACE_BY_PARENT_KEY",
                        "business_key_cols": ["AP_INV_NO", "LINE_NO"],
                        "parent_key_cols": ["AP_INV_NO"],
                        "field_mapping": {
                            "LINE_NO": "line_no",
                            "ITEM_CODE": "item_code",
                            "QTY": "qty",
                            "UNIT_PRICE": "unit_price",
                            "LINE_AMOUNT": "line_amount",
                        },
                    },
                ],
            },
            {
                "code": "P2P_PAYMENT_API",
                "name": "P2P — Tiếp nhận Thanh toán NCC (OAuth2)",
                "description": "Nhận chứng từ chi trả nhà cung cấp qua OAuth2 Client Credentials, kiểm tra P2P_AP_INV & trạng thái chi.",
                "execution_mode": "SYNC",
                "allowed_methods": ["POST", "PUT", "DELETE"],
                "auth_type": "OAUTH2_CLIENT_CREDENTIALS",
                "oauth_client_id": "p2p-treasury-pay",
                "oauth_token_ttl_sec": 3600,
                "oauth_scope": "p2p:payment:write",
                "delete_policy": "SOFT_DELETE",
                "event_version_col": "event_version",
                "action_mode_config": {"mode": "PAYLOAD_FIELD", "action_field": "action"},
                "post_action_config": {"emit_outbound_event": True, "event_type": "INBOUND_API_APPLIED"},
                "validation_rules": {
                    "records_path": "$",
                    "fields": [
                        {"field": "pay_no", "required": True, "data_type": "STRING", "min_length": 3},
                        {"field": "ap_inv_no", "required": True, "data_type": "STRING"},
                        {"field": "pay_date", "required": True, "data_type": "DATE"},
                        {
                            "field": "pay_status",
                            "required": True,
                            "lookup": {"lookup_type": "P2P_PAY_STATUS"},
                        },
                        {
                            "field": "currency",
                            "required": True,
                            "lookup": {"lookup_type": "P2P_CURRENCY"},
                        },
                        {"field": "paid_amount", "required": True, "data_type": "DECIMAL", "min_value": "0.01"},
                    ],
                    "conditional": [],
                    "cross_field": [],
                    "referential": [
                        {
                            "field": "ap_inv_no",
                            "dataset_code": "P2P_AP_INV",
                            "key_col": "AP_INV_NO",
                            "exclude_deleted": True,
                            "message": "Số hóa đơn NCC (ap_inv_no) không tồn tại hoặc đã bị xóa trong P2P_AP_INV.",
                        }
                    ],
                },
                "targets": [
                    {
                        "step_order": 1,
                        "target_name": "Vendor Payment",
                        "dataset_code": "P2P_PAYMENT",
                        "records_path": "$",
                        "write_action_default": "ACTION_DRIVEN",
                        "business_key_cols": ["PAY_NO"],
                        "field_mapping": {
                            "PAY_NO": "pay_no",
                            "AP_INV_NO": "ap_inv_no",
                            "PAY_DATE": "pay_date",
                            "PAY_STATUS": "pay_status",
                            "CURRENCY": "currency",
                            "PAID_AMOUNT": "paid_amount",
                        },
                    }
                ],
            },
        ],
    },
}


# ---------------------------------------------------------------------------
# Sample Payload Presets cho Tab Dry-Run & Mô phỏng
# ---------------------------------------------------------------------------

_SAMPLE_PAYLOADS_BY_API: dict[str, list[dict[str, Any]]] = {
    "O2C_ORDER_API": [
        {
            "key": "valid_create",
            "label": "Hợp lệ (Tạo mới)",
            "http_method": "POST",
            "description": "Đơn hàng SO-2026-001 kèm 2 dòng chi tiết khớp tổng tiền Decimal (2500000.50).",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "order_no": "SO-2026-001",
                "customer_code": "CUST-001",
                "customer_name": "Công ty TNHH Thương Mại Minh Phát",
                "order_date": "2026-12-10",
                "due_date": "2026-12-25",
                "currency": "VND",
                "status": "CONFIRMED",
                "total_amount": "2500000.50",
                "lines": [
                    {
                        "line_no": 1,
                        "sku": "SKU-LAPTOP-01",
                        "item_name": "Máy tính xách tay doanh nghiệp",
                        "qty": 2,
                        "unit_price": "1000000.00",
                        "line_amount": "2000000.00",
                    },
                    {
                        "line_no": 2,
                        "sku": "SKU-MOUSE-02",
                        "item_name": "Chuột không dây công thái học",
                        "qty": 1,
                        "unit_price": "500000.50",
                        "line_amount": "500000.50",
                    },
                ],
            },
        },
        {
            "key": "valid_update",
            "label": "Hợp lệ (Cập nhật)",
            "http_method": "PUT",
            "description": "Cập nhật trạng thái đơn SO-2026-001 sang SHIPPED với event_version=2.",
            "payload": {
                "action": "UPDATE",
                "event_version": 2,
                "order_no": "SO-2026-001",
                "customer_code": "CUST-001",
                "customer_name": "Công ty TNHH Thương Mại Minh Phát",
                "order_date": "2026-12-10",
                "due_date": "2026-12-25",
                "currency": "VND",
                "status": "SHIPPED",
                "total_amount": "2500000.50",
                "lines": [
                    {
                        "line_no": 1,
                        "sku": "SKU-LAPTOP-01",
                        "item_name": "Máy tính xách tay doanh nghiệp",
                        "qty": 2,
                        "unit_price": "1000000.00",
                        "line_amount": "2000000.00",
                    },
                    {
                        "line_no": 2,
                        "sku": "SKU-MOUSE-02",
                        "item_name": "Chuột không dây công thái học",
                        "qty": 1,
                        "unit_price": "500000.50",
                        "line_amount": "500000.50",
                    },
                ],
            },
        },
        {
            "key": "valid_delete",
            "label": "Xóa mềm (DELETE)",
            "http_method": "DELETE",
            "description": "Xóa mềm đơn hàng SO-2026-001 (kèm lý do hủy khi chuyển CANCELLED).",
            "payload": {
                "action": "DELETE",
                "event_version": 3,
                "order_no": "SO-2026-001",
                "customer_code": "CUST-001",
                "customer_name": "Công ty TNHH Thương Mại Minh Phát",
                "order_date": "2026-12-10",
                "due_date": "2026-12-25",
                "currency": "VND",
                "status": "CANCELLED",
                "cancel_reason": "Khách hàng yêu cầu hủy đơn trước khi giao",
                "total_amount": "2500000.50",
                "lines": [
                    {
                        "line_no": 1,
                        "sku": "SKU-LAPTOP-01",
                        "item_name": "Máy tính xách tay doanh nghiệp",
                        "qty": 2,
                        "unit_price": "1000000.00",
                        "line_amount": "2000000.00",
                    },
                    {
                        "line_no": 2,
                        "sku": "SKU-MOUSE-02",
                        "item_name": "Chuột không dây công thái học",
                        "qty": 1,
                        "unit_price": "500000.50",
                        "line_amount": "500000.50",
                    },
                ],
            },
        },
        {
            "key": "invalid_sum",
            "label": "Lỗi 422 (Thiếu trường / Sai tổng tiền)",
            "http_method": "POST",
            "description": "Tổng tiền 9999999.00 không khớp tổng các dòng chi tiết và CANCELLED thiếu cancel_reason.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "order_no": "SO-2026-ERR-SUM",
                "customer_code": "CUST-001",
                "order_date": "2026-12-10",
                "currency": "VND",
                "status": "CANCELLED",
                "total_amount": "9999999.00",
                "lines": [
                    {"line_no": 1, "sku": "SKU-01", "qty": 2, "unit_price": "100000.00"},
                ],
            },
        },
        {
            "key": "invalid_lookup",
            "label": "Lỗi 422 (Sai khóa cha / Lookup)",
            "http_method": "POST",
            "description": "Mã tiền tệ JPY và trạng thái UNKNOWN không nằm trong danh mục Lookup O2C.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "order_no": "SO-2026-ERR-LKP",
                "customer_code": "CUST-001",
                "order_date": "2026-12-10",
                "currency": "JPY",
                "status": "UNKNOWN",
                "total_amount": "200000.00",
                "lines": [
                    {"line_no": 1, "sku": "SKU-01", "qty": 2, "unit_price": "100000.00"},
                ],
            },
        },
    ],
    "O2C_SHIPMENT_API": [
        {
            "key": "valid_create",
            "label": "Hợp lệ (Tạo mới)",
            "http_method": "POST",
            "description": "Phiếu giao hàng SHP-2026-001 tham chiếu đơn hàng SO-2026-001 (ASYNC 202).",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "shipment_no": "SHP-2026-001",
                "order_no": "SO-2026-001",
                "ship_date": "2026-12-12",
                "warehouse_code": "WH-HCM-01",
                "carrier": "VNPOST-EXPRESS",
                "status": "DISPATCHED",
            },
        },
        {
            "key": "valid_update",
            "label": "Hợp lệ (Cập nhật)",
            "http_method": "PUT",
            "description": "Cập nhật trạng thái phiếu giao SHP-2026-001 sang DELIVERED.",
            "payload": {
                "action": "UPDATE",
                "event_version": 2,
                "shipment_no": "SHP-2026-001",
                "order_no": "SO-2026-001",
                "ship_date": "2026-12-13",
                "warehouse_code": "WH-HCM-01",
                "carrier": "VNPOST-EXPRESS",
                "status": "DELIVERED",
            },
        },
        {
            "key": "valid_delete",
            "label": "Xóa mềm (DELETE)",
            "http_method": "DELETE",
            "description": "Xóa mềm phiếu giao hàng SHP-2026-001.",
            "payload": {
                "action": "DELETE",
                "event_version": 3,
                "shipment_no": "SHP-2026-001",
                "order_no": "SO-2026-001",
                "ship_date": "2026-12-13",
            },
        },
        {
            "key": "invalid_missing",
            "label": "Lỗi 422 (Thiếu trường / Sai tổng tiền)",
            "http_method": "POST",
            "description": "Thiếu số phiếu giao (shipment_no) và sai định dạng ngày ship_date.",
            "payload": {
                "action": "UPSERT",
                "shipment_no": "",
                "order_no": "SO-2026-001",
                "ship_date": "12/12/2026",
            },
        },
        {
            "key": "invalid_parent",
            "label": "Lỗi 422 (Sai khóa cha / Lookup)",
            "http_method": "POST",
            "description": "Tham chiếu đơn hàng SO-NOT-FOUND chưa tồn tại trong O2C_ORDER.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "shipment_no": "SHP-2026-ERR",
                "order_no": "SO-NOT-FOUND",
                "ship_date": "2026-12-12",
            },
        },
    ],
    "O2C_INVOICE_API": [
        {
            "key": "valid_create",
            "label": "Hợp lệ (Tạo mới)",
            "http_method": "POST",
            "description": "Hóa đơn INV-2026-001 kèm 2 dòng chi tiết khớp tổng tiền cho đơn SO-2026-001.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "invoice_no": "INV-2026-001",
                "order_no": "SO-2026-001",
                "invoice_date": "2026-12-14",
                "currency": "VND",
                "total_amount": "2500000.50",
                "tax_amount": "250000.05",
                "lines": [
                    {
                        "line_no": 1,
                        "sku": "SKU-LAPTOP-01",
                        "qty": 2,
                        "unit_price": "1000000.00",
                        "line_amount": "2000000.00",
                    },
                    {
                        "line_no": 2,
                        "sku": "SKU-MOUSE-02",
                        "qty": 1,
                        "unit_price": "500000.50",
                        "line_amount": "500000.50",
                    },
                ],
            },
        },
        {
            "key": "valid_update",
            "label": "Hợp lệ (Cập nhật)",
            "http_method": "PUT",
            "description": "Cập nhật hóa đơn INV-2026-001 điều chỉnh số tiền thuế.",
            "payload": {
                "action": "UPDATE",
                "event_version": 2,
                "invoice_no": "INV-2026-001",
                "order_no": "SO-2026-001",
                "invoice_date": "2026-12-14",
                "currency": "VND",
                "total_amount": "2500000.50",
                "tax_amount": "200000.04",
                "lines": [
                    {
                        "line_no": 1,
                        "sku": "SKU-LAPTOP-01",
                        "qty": 2,
                        "unit_price": "1000000.00",
                        "line_amount": "2000000.00",
                    },
                    {
                        "line_no": 2,
                        "sku": "SKU-MOUSE-02",
                        "qty": 1,
                        "unit_price": "500000.50",
                        "line_amount": "500000.50",
                    },
                ],
            },
        },
        {
            "key": "valid_delete",
            "label": "Xóa mềm (DELETE)",
            "http_method": "DELETE",
            "description": "Xóa mềm hóa đơn INV-2026-001.",
            "payload": {
                "action": "DELETE",
                "event_version": 3,
                "invoice_no": "INV-2026-001",
                "order_no": "SO-2026-001",
                "invoice_date": "2026-12-14",
                "currency": "VND",
                "total_amount": "2500000.50",
                "lines": [
                    {"line_no": 1, "sku": "SKU-LAPTOP-01", "qty": 2, "unit_price": "1000000.00"},
                    {"line_no": 2, "sku": "SKU-MOUSE-02", "qty": 1, "unit_price": "500000.50"},
                ],
            },
        },
        {
            "key": "invalid_sum",
            "label": "Lỗi 422 (Thiếu trường / Sai tổng tiền)",
            "http_method": "POST",
            "description": "Tổng tiền hóa đơn 123456.00 lệch so với tổng dòng chi tiết.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "invoice_no": "INV-2026-ERR-SUM",
                "order_no": "SO-2026-001",
                "invoice_date": "2026-12-14",
                "currency": "VND",
                "total_amount": "123456.00",
                "lines": [
                    {"line_no": 1, "sku": "SKU-LAPTOP-01", "qty": 2, "unit_price": "1000000.00"},
                ],
            },
        },
        {
            "key": "invalid_parent",
            "label": "Lỗi 422 (Sai khóa cha / Lookup)",
            "http_method": "POST",
            "description": "Hóa đơn trỏ tới đơn hàng SO-NOT-FOUND không tồn tại trong O2C_ORDER.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "invoice_no": "INV-2026-ERR-REF",
                "order_no": "SO-NOT-FOUND",
                "invoice_date": "2026-12-14",
                "currency": "VND",
                "total_amount": "2000000.00",
                "lines": [
                    {"line_no": 1, "sku": "SKU-LAPTOP-01", "qty": 2, "unit_price": "1000000.00"},
                ],
            },
        },
    ],
    "O2C_PAYMENT_API": [
        {
            "key": "valid_create",
            "label": "Hợp lệ (Tạo mới)",
            "http_method": "POST",
            "description": "Chứng từ thanh toán PAY-2026-001 cho hóa đơn INV-2026-001 (OAuth2).",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "payment_no": "PAY-2026-001",
                "invoice_no": "INV-2026-001",
                "payment_date": "2026-12-15",
                "payment_method": "BANK_TRANSFER",
                "currency": "VND",
                "paid_amount": "2500000.50",
                "bank_ref": "VCB-FT-20261215-001",
            },
        },
        {
            "key": "valid_update",
            "label": "Hợp lệ (Cập nhật)",
            "http_method": "PUT",
            "description": "Cập nhật mã tham chiếu ngân hàng cho chứng từ PAY-2026-001.",
            "payload": {
                "action": "UPDATE",
                "event_version": 2,
                "payment_no": "PAY-2026-001",
                "invoice_no": "INV-2026-001",
                "payment_date": "2026-12-15",
                "payment_method": "BANK_TRANSFER",
                "currency": "VND",
                "paid_amount": "2500000.50",
                "bank_ref": "VCB-FT-20261215-UPDATED",
            },
        },
        {
            "key": "valid_delete",
            "label": "Xóa mềm (DELETE)",
            "http_method": "DELETE",
            "description": "Xóa mềm chứng từ thanh toán PAY-2026-001.",
            "payload": {
                "action": "DELETE",
                "event_version": 3,
                "payment_no": "PAY-2026-001",
                "invoice_no": "INV-2026-001",
                "payment_date": "2026-12-15",
                "payment_method": "BANK_TRANSFER",
                "currency": "VND",
                "paid_amount": "2500000.50",
            },
        },
        {
            "key": "invalid_amount",
            "label": "Lỗi 422 (Thiếu trường / Sai tổng tiền)",
            "http_method": "POST",
            "description": "Số tiền thanh toán <= 0 vi phạm ràng buộc min_value=0.01.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "payment_no": "PAY-2026-ERR-AMT",
                "invoice_no": "INV-2026-001",
                "payment_date": "2026-12-15",
                "payment_method": "BANK_TRANSFER",
                "currency": "VND",
                "paid_amount": "0",
            },
        },
        {
            "key": "invalid_parent_lookup",
            "label": "Lỗi 422 (Sai khóa cha / Lookup)",
            "http_method": "POST",
            "description": "Hóa đơn INV-NOT-FOUND không tồn tại và phương thức CRYPTO sai Lookup.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "payment_no": "PAY-2026-ERR-REF",
                "invoice_no": "INV-NOT-FOUND",
                "payment_date": "2026-12-15",
                "payment_method": "CRYPTO",
                "currency": "VND",
                "paid_amount": "100000.00",
            },
        },
    ],
    "P2P_PO_API": [
        {
            "key": "valid_create",
            "label": "Hợp lệ (Tạo mới)",
            "http_method": "POST",
            "description": "Đơn mua hàng PO-2026-001 kèm 2 dòng vật tư khớp tổng tiền 1500.00 USD.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "po_no": "PO-2026-001",
                "vendor_code": "VND-SUP-01",
                "vendor_name": "Global Components Co., Ltd",
                "po_date": "2026-12-10",
                "currency": "USD",
                "status": "APPROVED",
                "total_amount": "1500.00",
                "lines": [
                    {
                        "line_no": 1,
                        "item_code": "MAT-STEEL-01",
                        "qty": 10,
                        "unit_price": "100.00",
                        "line_amount": "1000.00",
                    },
                    {
                        "line_no": 2,
                        "item_code": "MAT-BOLT-02",
                        "qty": 20,
                        "unit_price": "25.00",
                        "line_amount": "500.00",
                    },
                ],
            },
        },
        {
            "key": "valid_update",
            "label": "Hợp lệ (Cập nhật)",
            "http_method": "PUT",
            "description": "Cập nhật đơn mua hàng PO-2026-001 sang trạng thái RECEIVED.",
            "payload": {
                "action": "UPDATE",
                "event_version": 2,
                "po_no": "PO-2026-001",
                "vendor_code": "VND-SUP-01",
                "vendor_name": "Global Components Co., Ltd",
                "po_date": "2026-12-10",
                "currency": "USD",
                "status": "RECEIVED",
                "total_amount": "1500.00",
                "lines": [
                    {"line_no": 1, "item_code": "MAT-STEEL-01", "qty": 10, "unit_price": "100.00", "line_amount": "1000.00"},
                    {"line_no": 2, "item_code": "MAT-BOLT-02", "qty": 20, "unit_price": "25.00", "line_amount": "500.00"},
                ],
            },
        },
        {
            "key": "valid_delete",
            "label": "Xóa mềm (DELETE)",
            "http_method": "DELETE",
            "description": "Xóa mềm đơn mua hàng PO-2026-001.",
            "payload": {
                "action": "DELETE",
                "event_version": 3,
                "po_no": "PO-2026-001",
                "vendor_code": "VND-SUP-01",
                "po_date": "2026-12-10",
                "currency": "USD",
                "status": "CANCELLED",
                "total_amount": "1500.00",
                "lines": [
                    {"line_no": 1, "item_code": "MAT-STEEL-01", "qty": 10, "unit_price": "100.00"},
                    {"line_no": 2, "item_code": "MAT-BOLT-02", "qty": 20, "unit_price": "25.00"},
                ],
            },
        },
        {
            "key": "invalid_sum",
            "label": "Lỗi 422 (Thiếu trường / Sai tổng tiền)",
            "http_method": "POST",
            "description": "Tổng tiền PO 9999.00 lệch so với tổng dòng chi tiết.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "po_no": "PO-2026-ERR-SUM",
                "vendor_code": "VND-SUP-01",
                "po_date": "2026-12-10",
                "currency": "USD",
                "status": "APPROVED",
                "total_amount": "9999.00",
                "lines": [
                    {"line_no": 1, "item_code": "MAT-STEEL-01", "qty": 10, "unit_price": "100.00"},
                ],
            },
        },
        {
            "key": "invalid_lookup",
            "label": "Lỗi 422 (Sai khóa cha / Lookup)",
            "http_method": "POST",
            "description": "Trạng thái INVALID_ST và tiền tệ GBP không thuộc Lookup P2P.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "po_no": "PO-2026-ERR-LKP",
                "vendor_code": "VND-SUP-01",
                "po_date": "2026-12-10",
                "currency": "GBP",
                "status": "INVALID_ST",
                "total_amount": "1000.00",
                "lines": [
                    {"line_no": 1, "item_code": "MAT-STEEL-01", "qty": 10, "unit_price": "100.00"},
                ],
            },
        },
    ],
    "P2P_GRN_API": [
        {
            "key": "valid_create",
            "label": "Hợp lệ (Tạo mới)",
            "http_method": "POST",
            "description": "Phiếu nhập kho GRN-2026-001 cho đơn mua hàng PO-2026-001 (ASYNC 202).",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "grn_no": "GRN-2026-001",
                "po_no": "PO-2026-001",
                "receipt_date": "2026-12-12",
                "warehouse_code": "WH-MAIN-01",
                "received_qty": "30",
            },
        },
        {
            "key": "valid_update",
            "label": "Hợp lệ (Cập nhật)",
            "http_method": "PUT",
            "description": "Điều chỉnh số lượng thực nhận phiếu nhập kho GRN-2026-001.",
            "payload": {
                "action": "UPDATE",
                "event_version": 2,
                "grn_no": "GRN-2026-001",
                "po_no": "PO-2026-001",
                "receipt_date": "2026-12-12",
                "warehouse_code": "WH-MAIN-01",
                "received_qty": "28",
            },
        },
        {
            "key": "valid_delete",
            "label": "Xóa mềm (DELETE)",
            "http_method": "DELETE",
            "description": "Xóa mềm phiếu nhập kho GRN-2026-001.",
            "payload": {
                "action": "DELETE",
                "event_version": 3,
                "grn_no": "GRN-2026-001",
                "po_no": "PO-2026-001",
                "receipt_date": "2026-12-12",
                "received_qty": "28",
            },
        },
        {
            "key": "invalid_missing",
            "label": "Lỗi 422 (Thiếu trường / Sai tổng tiền)",
            "http_method": "POST",
            "description": "Số lượng nhập kho = 0 không đạt min_value=0.01.",
            "payload": {
                "action": "UPSERT",
                "grn_no": "GRN-2026-ERR-QTY",
                "po_no": "PO-2026-001",
                "receipt_date": "2026-12-12",
                "received_qty": "0",
            },
        },
        {
            "key": "invalid_parent",
            "label": "Lỗi 422 (Sai khóa cha / Lookup)",
            "http_method": "POST",
            "description": "Tham chiếu PO-NOT-FOUND không tồn tại trong P2P_PO.",
            "payload": {
                "action": "UPSERT",
                "grn_no": "GRN-2026-ERR-REF",
                "po_no": "PO-NOT-FOUND",
                "receipt_date": "2026-12-12",
                "received_qty": "10",
            },
        },
    ],
    "P2P_AP_INVOICE_API": [
        {
            "key": "valid_create",
            "label": "Hợp lệ (Tạo mới)",
            "http_method": "POST",
            "description": "Hóa đơn NCC APINV-2026-001 (USD có fx_rate) kèm 2 dòng chi tiết khớp 1500.00.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "ap_inv_no": "APINV-2026-001",
                "po_no": "PO-2026-001",
                "vendor_code": "VND-SUP-01",
                "invoice_date": "2026-12-14",
                "currency": "USD",
                "fx_rate": "25450.00",
                "total_amount": "1500.00",
                "lines": [
                    {"line_no": 1, "item_code": "MAT-STEEL-01", "qty": 10, "unit_price": "100.00", "line_amount": "1000.00"},
                    {"line_no": 2, "item_code": "MAT-BOLT-02", "qty": 20, "unit_price": "25.00", "line_amount": "500.00"},
                ],
            },
        },
        {
            "key": "valid_update",
            "label": "Hợp lệ (Cập nhật)",
            "http_method": "PUT",
            "description": "Cập nhật tỷ giá quy đổi của hóa đơn NCC APINV-2026-001.",
            "payload": {
                "action": "UPDATE",
                "event_version": 2,
                "ap_inv_no": "APINV-2026-001",
                "po_no": "PO-2026-001",
                "vendor_code": "VND-SUP-01",
                "invoice_date": "2026-12-14",
                "currency": "USD",
                "fx_rate": "25500.00",
                "total_amount": "1500.00",
                "lines": [
                    {"line_no": 1, "item_code": "MAT-STEEL-01", "qty": 10, "unit_price": "100.00", "line_amount": "1000.00"},
                    {"line_no": 2, "item_code": "MAT-BOLT-02", "qty": 20, "unit_price": "25.00", "line_amount": "500.00"},
                ],
            },
        },
        {
            "key": "valid_delete",
            "label": "Xóa mềm (DELETE)",
            "http_method": "DELETE",
            "description": "Xóa mềm hóa đơn NCC APINV-2026-001.",
            "payload": {
                "action": "DELETE",
                "event_version": 3,
                "ap_inv_no": "APINV-2026-001",
                "po_no": "PO-2026-001",
                "vendor_code": "VND-SUP-01",
                "invoice_date": "2026-12-14",
                "currency": "USD",
                "fx_rate": "25500.00",
                "total_amount": "1500.00",
                "lines": [
                    {"line_no": 1, "item_code": "MAT-STEEL-01", "qty": 10, "unit_price": "100.00"},
                    {"line_no": 2, "item_code": "MAT-BOLT-02", "qty": 20, "unit_price": "25.00"},
                ],
            },
        },
        {
            "key": "invalid_fx_and_sum",
            "label": "Lỗi 422 (Thiếu trường / Sai tổng tiền)",
            "http_method": "POST",
            "description": "Hóa đơn USD thiếu fx_rate (When/Then) và tổng tiền 8888.00 lệch dòng chi tiết.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "ap_inv_no": "APINV-2026-ERR-FX",
                "po_no": "PO-2026-001",
                "vendor_code": "VND-SUP-01",
                "invoice_date": "2026-12-14",
                "currency": "USD",
                "total_amount": "8888.00",
                "lines": [
                    {"line_no": 1, "item_code": "MAT-STEEL-01", "qty": 10, "unit_price": "100.00"},
                ],
            },
        },
        {
            "key": "invalid_parent",
            "label": "Lỗi 422 (Sai khóa cha / Lookup)",
            "http_method": "POST",
            "description": "Tham chiếu PO-NOT-FOUND không tồn tại trong P2P_PO.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "ap_inv_no": "APINV-2026-ERR-REF",
                "po_no": "PO-NOT-FOUND",
                "vendor_code": "VND-SUP-01",
                "invoice_date": "2026-12-14",
                "currency": "VND",
                "total_amount": "1000.00",
                "lines": [
                    {"line_no": 1, "item_code": "MAT-STEEL-01", "qty": 10, "unit_price": "100.00"},
                ],
            },
        },
    ],
    "P2P_PAYMENT_API": [
        {
            "key": "valid_create",
            "label": "Hợp lệ (Tạo mới)",
            "http_method": "POST",
            "description": "Chứng từ thanh toán NCC VPAY-2026-001 cho hóa đơn APINV-2026-001 (OAuth2).",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "pay_no": "VPAY-2026-001",
                "ap_inv_no": "APINV-2026-001",
                "pay_date": "2026-12-15",
                "pay_status": "PAID",
                "currency": "USD",
                "paid_amount": "1500.00",
            },
        },
        {
            "key": "valid_update",
            "label": "Hợp lệ (Cập nhật)",
            "http_method": "PUT",
            "description": "Cập nhật trạng thái chứng từ VPAY-2026-001 sang PARTIAL.",
            "payload": {
                "action": "UPDATE",
                "event_version": 2,
                "pay_no": "VPAY-2026-001",
                "ap_inv_no": "APINV-2026-001",
                "pay_date": "2026-12-15",
                "pay_status": "PARTIAL",
                "currency": "USD",
                "paid_amount": "750.00",
            },
        },
        {
            "key": "valid_delete",
            "label": "Xóa mềm (DELETE)",
            "http_method": "DELETE",
            "description": "Xóa mềm chứng từ chi VPAY-2026-001.",
            "payload": {
                "action": "DELETE",
                "event_version": 3,
                "pay_no": "VPAY-2026-001",
                "ap_inv_no": "APINV-2026-001",
                "pay_date": "2026-12-15",
                "pay_status": "VOID",
                "currency": "USD",
                "paid_amount": "750.00",
            },
        },
        {
            "key": "invalid_amount",
            "label": "Lỗi 422 (Thiếu trường / Sai tổng tiền)",
            "http_method": "POST",
            "description": "Số tiền chi trả âm vi phạm ràng buộc min_value=0.01.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "pay_no": "VPAY-2026-ERR-AMT",
                "ap_inv_no": "APINV-2026-001",
                "pay_date": "2026-12-15",
                "pay_status": "PAID",
                "currency": "USD",
                "paid_amount": "-10.00",
            },
        },
        {
            "key": "invalid_parent_lookup",
            "label": "Lỗi 422 (Sai khóa cha / Lookup)",
            "http_method": "POST",
            "description": "Hóa đơn NCC APINV-NOT-FOUND không tồn tại và pay_status=UNKNOWN sai Lookup.",
            "payload": {
                "action": "UPSERT",
                "event_version": 1,
                "pay_no": "VPAY-2026-ERR-REF",
                "ap_inv_no": "APINV-NOT-FOUND",
                "pay_date": "2026-12-15",
                "pay_status": "UNKNOWN",
                "currency": "USD",
                "paid_amount": "100.00",
            },
        },
    ],
}

_GENERIC_FALLBACK_PRESETS: list[dict[str, Any]] = [
    {
        "key": "valid_create",
        "label": "Hợp lệ (Tạo mới)",
        "http_method": "POST",
        "description": "Mẫu payload đối tượng JSON cơ bản để thử nghiệm tạo mới/upsert.",
        "payload": {
            "action": "UPSERT",
            "event_version": 1,
            "code": "DOC-2026-001",
            "doc_date": "2026-12-15",
            "amount": "100000.00",
        },
    },
    {
        "key": "valid_update",
        "label": "Hợp lệ (Cập nhật)",
        "http_method": "PUT",
        "description": "Mẫu payload cập nhật bản ghi theo khóa nghiệp vụ.",
        "payload": {
            "action": "UPDATE",
            "event_version": 2,
            "code": "DOC-2026-001",
            "doc_date": "2026-12-15",
            "amount": "150000.00",
        },
    },
    {
        "key": "valid_delete",
        "label": "Xóa mềm (DELETE)",
        "http_method": "DELETE",
        "description": "Mẫu payload xóa mềm bản ghi theo khóa nghiệp vụ.",
        "payload": {
            "action": "DELETE",
            "event_version": 3,
            "code": "DOC-2026-001",
        },
    },
]


# ---------------------------------------------------------------------------
# Public Functions
# ---------------------------------------------------------------------------


def list_inbound_blueprints() -> list[dict[str, Any]]:
    """Trả về danh sách tóm tắt các gói mẫu Blueprint có sẵn trong Registry."""
    out: list[dict[str, Any]] = []
    for bp in INBOUND_BLUEPRINTS.values():
        out.append(
            {
                "code": str(bp["code"]),
                "name": str(bp["name"]),
                "description": str(bp["description"]),
                "lookup_types_count": len(bp["lookups"]),
                "datasets_count": len(bp["datasets"]),
                "apis_count": len(bp["apis"]),
                "dataset_codes": [str(d["code"]) for d in bp["datasets"]],
                "api_codes": [str(a["code"]) for a in bp["apis"]],
                "auth_types": [str(a["auth_type"]) for a in bp["apis"]],
            }
        )
    return out


def get_sample_payloads_for_api(api_code: str) -> list[dict[str, Any]]:
    """Trả về danh sách preset payload mẫu (bản sao độc lập) cho một Inbound API."""
    key = (api_code or "").strip().upper()
    presets = _SAMPLE_PAYLOADS_BY_API.get(key, _GENERIC_FALLBACK_PRESETS)
    return copy.deepcopy(presets)


@service
def install_inbound_blueprints(
    ctx: Ctx,
    blueprint_codes: Sequence[str],
    *,
    activate_apis: bool = True,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Cài đặt idempotent một hoặc nhiều bộ mẫu Blueprint (O2C / P2P) vào RECON_APP.

    Không bao giờ trả plain secret; ghi ``RECON_AUDIT_LOG`` (``INBOUND_BLUEPRINT_INSTALL``).
    """
    eng = engine if engine is not None else get_recon_engine()
    _require_api_editor(ctx, eng)

    normalized_codes: list[str] = []
    seen_codes: set[str] = set()
    for raw_code in blueprint_codes:
        c = str(raw_code or "").strip().upper()
        if not c:
            continue
        if c not in INBOUND_BLUEPRINTS:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Blueprint '{c}' không tồn tại trong hệ thống (hỗ trợ: {', '.join(INBOUND_BLUEPRINTS)}).",
            )
        if c not in seen_codes:
            seen_codes.add(c)
            normalized_codes.append(c)

    if not normalized_codes:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "Vui lòng chọn ít nhất một bộ mẫu Blueprint để cài đặt.",
        )

    now = utc_now_naive()
    lookups_created: list[str] = []
    lookups_skipped: list[str] = []
    any_lookup_changed = False
    datasets_created: list[str] = []
    datasets_skipped: list[str] = []
    apis_created: list[str] = []
    apis_skipped: list[str] = []
    dataset_id_by_code: dict[str, int] = {}
    internal_ds_id_to_invalidate: int | None = None

    # Bước 1: Seed Lookups & Datasets idempotent
    with eng.begin() as conn:
        for bp_code in normalized_codes:
            bp = INBOUND_BLUEPRINTS[bp_code]

            # 1a. Lookup Types & Codes
            for lt_spec in bp["lookups"]:
                lt_code = str(lt_spec["lookup_type"]).upper()
                exists_lt = conn.execute(
                    select(recon_lookup_type.c.LOOKUP_TYPE).where(recon_lookup_type.c.LOOKUP_TYPE == lt_code)
                ).scalar_one_or_none()
                if exists_lt is None:
                    conn.execute(
                        recon_lookup_type.insert().values(
                            LOOKUP_TYPE=lt_code,
                            TYPE_NAME=str(lt_spec["type_name"]),
                            DESCRIPTION=str(lt_spec.get("description") or ""),
                            IS_SYSTEM="N",
                            IS_ACTIVE="Y",
                        )
                    )
                    lookups_created.append(lt_code)
                    any_lookup_changed = True
                else:
                    lookups_skipped.append(lt_code)

                for code_val, meaning, disp_order, color_badge in lt_spec["codes"]:
                    exists_code = conn.execute(
                        select(recon_lookup_code.c.LOOKUP_CODE).where(
                            recon_lookup_code.c.LOOKUP_TYPE == lt_code,
                            recon_lookup_code.c.LOOKUP_CODE == code_val,
                        )
                    ).scalar_one_or_none()
                    if exists_code is None:
                        conn.execute(
                            recon_lookup_code.insert().values(
                                LOOKUP_TYPE=lt_code,
                                LOOKUP_CODE=code_val,
                                MEANING=meaning,
                                DISPLAY_ORDER=disp_order,
                                COLOR_BADGE=color_badge,
                                ICON_NAME="lucide:circle",
                                IS_DEFAULT="N",
                                IS_SYSTEM="N",
                                IS_ACTIVE="Y",
                            )
                        )
                        any_lookup_changed = True

            # 1b. Datasets (vật lý + metadata, không ghi đè Dataset đã có)
            for ds_spec in bp["datasets"]:
                ds_code = str(ds_spec["code"]).upper()
                existing_ds_id = conn.execute(
                    select(recon_dataset.c.ID).where(recon_dataset.c.CODE == ds_code)
                ).scalar_one_or_none()
                if existing_ds_id is not None:
                    dataset_id_by_code[ds_code] = int(existing_ds_id)
                    datasets_skipped.append(ds_code)
                    continue

                cols = [DatasetColSpec.model_validate(c) for c in ds_spec["columns"]]
                dto = DatasetCreateDTO(
                    code=ds_code,
                    name=str(ds_spec["name"]),
                    description=ds_spec.get("description"),
                    default_write_mode=ds_spec.get("default_write_mode", "UPSERT"),
                    columns=cols,
                )
                create_physical_dataset_table(conn, dto)
                try:
                    ds_res = conn.execute(
                        recon_dataset.insert().values(
                            CODE=dto.code,
                            NAME=dto.name,
                            DESCRIPTION=dto.description,
                            TABLE_NAME=dto.table_name,
                            BUSINESS_KEYS_JSON=dto.business_keys,
                            PARTITION_COL=dto.partition_col,
                            ORG_COL=dto.org_col,
                            DEFAULT_WRITE_MODE=str(dto.default_write_mode),
                            ROW_COUNT_CACHED=0,
                            LAST_INGESTED_AT=None,
                            IS_ACTIVE="Y",
                            CREATED_BY=ctx.username,
                            CREATED_AT=now,
                            UPDATED_BY=ctx.username,
                            UPDATED_AT=now,
                            ROW_VERSION=1,
                        )
                    )
                    ds_id = pk_from_insert(ds_res)
                    col_payloads = [
                        {
                            "DATASET_ID": ds_id,
                            "COL_NAME": col.col_name,
                            "LABEL": col.label,
                            "DATA_TYPE": str(col.data_type),
                            "MAX_LENGTH": col.max_length,
                            "PRECISION": col.precision,
                            "SCALE": col.scale,
                            "IS_REQUIRED": "Y" if (col.is_required or col.is_business_key) else "N",
                            "IS_BUSINESS_KEY": "Y" if col.is_business_key else "N",
                            "FORMAT_HINT": col.format_hint,
                            "NORM_RULES_JSON": col.norm_rules if col.norm_rules else None,
                            "DISPLAY_ORDER": idx * 10,
                        }
                        for idx, col in enumerate(dto.columns, start=1)
                    ]
                    conn.execute(recon_dataset_col.insert(), col_payloads)
                    internal_ds = _ensure_internal_dataset_source_conn(conn, ctx.username, now)
                    internal_ds_id_to_invalidate = int(internal_ds["id"])
                    write_audit_log(
                        conn,
                        "RECON_DATASET",
                        ds_id,
                        "CREATE",
                        ctx.username,
                        new_data={
                            "code": dto.code,
                            "table_name": dto.table_name,
                            "blueprint": bp_code,
                        },
                        now=now,
                    )
                except Exception:
                    if resolve_conn_dialect_name(conn) == "ORACLE":
                        try:
                            drop_physical_dataset_table(conn, dto.table_name, if_exists=True)
                        except Exception:  # noqa: BLE001
                            pass
                    raise

                dataset_id_by_code[ds_code] = ds_id
                datasets_created.append(ds_code)

    if any_lookup_changed:
        lookup_service._clear_cache()
    if internal_ds_id_to_invalidate is not None:
        invalidate_catalog_cache(internal_ds_id_to_invalidate)

    # Bước 2: Seed Inbound APIs idempotent qua service chuẩn (không ghi đè API đã có, không trả secret)
    for bp_code in normalized_codes:
        bp = INBOUND_BLUEPRINTS[bp_code]
        for api_spec in bp["apis"]:
            api_code = str(api_spec["code"]).upper()
            with eng.connect() as conn:
                existing_api_id = conn.execute(
                    select(recon_inbound_api.c.ID).where(recon_inbound_api.c.CODE == api_code)
                ).scalar_one_or_none()
            if existing_api_id is not None:
                apis_skipped.append(api_code)
                continue

            resolved_targets: list[dict[str, Any]] = []
            for t in api_spec["targets"]:
                t_copy = dict(t)
                ds_code = str(t_copy.pop("dataset_code")).upper()
                if ds_code not in dataset_id_by_code:
                    raise ServiceError(
                        ErrorCode.INGEST_API_INVALID_TARGET,
                        f"Không tìm thấy Dataset '{ds_code}' cho API mẫu '{api_code}'.",
                    )
                t_copy["target_dataset_id"] = dataset_id_by_code[ds_code]
                resolved_targets.append(t_copy)

            payload_dict = dict(api_spec)
            payload_dict["targets"] = resolved_targets
            create_dto = InboundApiCreate.model_validate(payload_dict)

            create_res = create_inbound_api(ctx, create_dto, engine=eng)
            if not create_res.ok or create_res.data is None:
                raise ServiceError(
                    create_res.code or ErrorCode.INTERNAL_ERROR,
                    create_res.message or f"Không thể tạo Inbound API mẫu '{api_code}'.",
                )
            new_api_id = int(create_res.data["id"])
            if activate_apis:
                act_res = toggle_inbound_api_active(ctx, new_api_id, True, engine=eng)
                if not act_res.ok:
                    raise ServiceError(
                        act_res.code or ErrorCode.INTERNAL_ERROR,
                        act_res.message or f"Không thể kích hoạt Inbound API mẫu '{api_code}'.",
                    )
            apis_created.append(api_code)

    # Bước 3: Ghi RECON_AUDIT_LOG tổng kết cài Blueprint
    with eng.begin() as conn:
        write_audit_log(
            conn,
            "RECON_INBOUND_API",
            ",".join(normalized_codes),
            "INBOUND_BLUEPRINT_INSTALL",
            ctx.username,
            new_data={
                "blueprints": normalized_codes,
                "activate_apis": activate_apis,
                "lookups_created": lookups_created,
                "lookups_skipped": lookups_skipped,
                "datasets_created": datasets_created,
                "datasets_skipped": datasets_skipped,
                "apis_created": apis_created,
                "apis_skipped": apis_skipped,
            },
            now=utc_now_naive(),
        )

    return {
        "blueprints": normalized_codes,
        "lookups_created": lookups_created,
        "lookups_skipped": lookups_skipped,
        "datasets_created": datasets_created,
        "datasets_skipped": datasets_skipped,
        "apis_created": apis_created,
        "apis_skipped": apis_skipped,
        "counts": {
            "lookups_created": len(lookups_created),
            "lookups_skipped": len(lookups_skipped),
            "datasets_created": len(datasets_created),
            "datasets_skipped": len(datasets_skipped),
            "apis_created": len(apis_created),
            "apis_skipped": len(apis_skipped),
        },
    }
