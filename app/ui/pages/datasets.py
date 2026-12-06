"""Trang Kho dữ liệu (/datasets) — Bước 4 Task 120.

Giao diện Master–Detail Fluent Compact:
- Cột trái (Master): Tìm kiếm, danh sách Dataset nội bộ kèm bảng RECON_DS_<CODE>, chế độ ghi mặc định và số dòng.
- Cột phải (Detail) gồm 4 tab:
  1. Cấu trúc cột (xem danh sách cột, thêm cột mới, đồng bộ nguồn Report Studio RECON_APP_DATASET).
  2. Nạp Excel / CSV (kéo thả file .xlsx/.csv, chọn WRITE_MODE, DEDUP_POLICY, khoảng ngày, xem trước 50 dòng + báo lỗi dòng, xác nhận nạp).
  3. Dữ liệu mẫu (bảng đọc dữ liệu vật lý RECON_DS_<CODE>).
  4. Lịch sử đợt nạp (bảng RECON_INGEST_BATCH kèm nút Hoàn tác cho đợt nạp APPEND ở trạng thái DONE).
"""

from __future__ import annotations

import base64
from typing import Any

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, dcc, html
from dash_iconify import DashIconify

from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.services.dataset import (
    add_dataset_column,
    create_dataset,
    ensure_internal_dataset_source,
    get_dataset_detail,
    ingest_dataset_upload,
    list_datasets,
    list_ingest_batches,
    preview_dataset_upload,
    query_dataset_sample,
    rollback_ingest_batch,
)
from app.services.perm import has_role, page_gate
from app.ui.components.alert_box import alert_box
from app.ui.components.button import button_primary, button_subtle
from app.ui.components.empty_state import empty_state
from app.ui.components.error_state import error_state
from app.ui.components.modal_confirm import modal_confirm
from app.ui.components.notification import toast_error, toast_success
from app.ui.components.page_header import page_header
from app.ui.components.skeleton_grid import skeleton_grid
from app.ui.components.status_chip import status_chip

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/datasets",
        title="Kho dữ liệu – ReconHub",
    )
except Exception:
    pass

MENU_CODE = "datasets"

WRITE_MODE_OPTIONS = [
    {"label": "APPEND — Chèn nối tiếp", "value": "APPEND"},
    {"label": "UPSERT — Cập nhật theo khóa nghiệp vụ", "value": "UPSERT"},
    {"label": "REPLACE_RANGE — Thay thế theo khoảng ngày/kỳ", "value": "REPLACE_RANGE"},
    {"label": "TRUNCATE_LOAD — Làm mới toàn bộ bảng", "value": "TRUNCATE_LOAD"},
]

DEDUP_POLICY_OPTIONS = [
    {"label": "LAST_WINS — Giữ dòng cuối trong lô", "value": "LAST_WINS"},
    {"label": "REJECT_DUPLICATE — Từ chối nếu trùng trong lô", "value": "REJECT_DUPLICATE"},
]

DATA_TYPE_OPTIONS = [
    {"label": "STRING (Chuỗi)", "value": "STRING"},
    {"label": "NUMBER (Số chính xác Decimal)", "value": "NUMBER"},
    {"label": "DATE (Ngày YYYY-MM-DD)", "value": "DATE"},
    {"label": "DATETIME (Ngày giờ)", "value": "DATETIME"},
]

WRITE_MODE_COLORS: dict[str, str] = {
    "APPEND": "teal",
    "UPSERT": "blue",
    "REPLACE_RANGE": "orange",
    "TRUNCATE_LOAD": "violet",
}

DATA_TYPE_COLORS: dict[str, str] = {
    "STRING": "gray",
    "NUMBER": "indigo",
    "DATE": "teal",
    "DATETIME": "cyan",
}

DEFAULT_INIT_COLS: list[dict[str, Any]] = [
    {
        "col_name": "TXN_ID",
        "label": "Mã giao dịch",
        "data_type": "STRING",
        "is_required": True,
        "is_business_key": True,
    },
    {
        "col_name": "TXN_DATE",
        "label": "Ngày giao dịch",
        "data_type": "DATE",
        "is_required": True,
        "is_business_key": False,
    },
    {
        "col_name": "AMOUNT",
        "label": "Số tiền",
        "data_type": "NUMBER",
        "is_required": True,
        "is_business_key": False,
    },
]


def _can_manage_dataset_schema(ctx: Ctx | None) -> bool:
    return bool(ctx is not None and has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "AD", "TO"))


def _decode_upload_contents(contents: str | None) -> bytes:
    if not contents:
        return b""
    raw_b64 = contents.split(",", 1)[1] if "," in contents else contents
    return base64.b64decode(raw_b64)


def _format_int_vn(val: Any) -> str:
    try:
        return f"{int(val or 0):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "0"


def _batch_status_chip(status: str) -> dmc.Badge:
    st = str(status or "").upper()
    if st == "ROLLED_BACK":
        return status_chip("WARN", label="Đã hoàn tác", icon="lucide:undo-2", size="xs")
    if st == "PROCESSING":
        return status_chip("RUNNING", label="Đang nạp", icon="lucide:loader", size="xs")
    return status_chip(st, size="xs")


# ─── Pure Render Helpers (4 trạng thái: loading, empty, error, data) ─────────


def render_dataset_master_list(
    items: list[dict[str, Any]] | None,
    *,
    selected_id: int | None = None,
    loading: bool = False,
    error: str | None = None,
    has_filter: bool = False,
) -> Any:
    """Dựng danh sách Dataset ở cột trái với đủ 4 trạng thái chuẩn."""
    if loading:
        return skeleton_grid(rows=5)

    nodes: list[Any] = []
    if error:
        nodes.append(
            error_state(
                title="Không thể tải danh sách Dataset",
                message=error,
                retry_id="ds-retry-btn",
                banner_only=True,
            )
        )
        if not items:
            return dmc.Stack(nodes, gap="xs")

    if not items:
        return empty_state(
            title="Không tìm thấy Dataset phù hợp" if has_filter else "Chưa có Dataset nào",
            description=(
                "Hãy thử từ khóa tìm kiếm khác."
                if has_filter
                else "Bấm Tạo Dataset để đăng ký bảng dữ liệu nội bộ RECON_DS_* đầu tiên."
            ),
            icon="lucide:table-properties",
        )

    for item in items:
        ds_id = int(item["id"])
        code = str(item["code"])
        name = str(item["name"])
        tbl = str(item["table_name"])
        wmode = str(item.get("default_write_mode") or "APPEND")
        row_cnt = _format_int_vn(item.get("row_count_cached", 0))
        is_selected = selected_id is not None and int(selected_id) == ds_id
        cls = "ds-item-card ds-item-selected" if is_selected else "ds-item-card"

        nodes.append(
            html.Button(
                id={"type": "ds-item-btn", "id": ds_id},
                n_clicks=0,
                type="button",
                className=cls,
                children=[
                    dmc.Group(
                        justify="space-between",
                        align="center",
                        wrap="nowrap",
                        gap="xs",
                        children=[
                            html.Span(code, className="ds-mono ds-truncate"),
                            dmc.Badge(
                                wmode,
                                size="xs",
                                variant="light",
                                color=WRITE_MODE_COLORS.get(wmode, "gray"),
                            ),
                        ],
                    ),
                    dmc.Text(name, size="xs", fw=600, className="ds-truncate"),
                    dmc.Group(
                        justify="space-between",
                        align="center",
                        wrap="nowrap",
                        gap="xs",
                        children=[
                            dmc.Text(tbl, size="xs", c="dimmed", className="ds-mono ds-truncate"),
                            dmc.Badge(f"{row_cnt} dòng", size="xs", variant="outline", color="gray"),
                        ],
                    ),
                ],
            )
        )
    return nodes


def render_dataset_detail_header(detail: dict[str, Any] | None) -> Any:
    """Dựng thanh thông tin tóm tắt của Dataset đang chọn ở đầu cột phải."""
    if not detail:
        return dmc.Group(
            justify="space-between",
            align="center",
            children=[
                dmc.Text(
                    "Chưa chọn Dataset. Hãy chọn một Dataset ở danh sách bên trái hoặc tạo mới.",
                    size="xs",
                    c="dimmed",
                )
            ],
        )

    code = str(detail["code"])
    name = str(detail["name"])
    tbl = str(detail["table_name"])
    wmode = str(detail.get("default_write_mode") or "APPEND")
    bks = detail.get("business_keys") or []
    part_col = detail.get("partition_col")
    row_cnt = _format_int_vn(detail.get("row_count_cached", 0))
    is_active = bool(detail.get("is_active", True))
    internal_ds_id = detail.get("internal_data_source_id")

    badges: list[Any] = [
        status_chip("ACTIVE" if is_active else "DISABLED", size="xs"),
        dmc.Badge(tbl, size="xs", variant="outline", color="indigo", className="ds-mono"),
        dmc.Badge(
            f"Mặc định: {wmode}",
            size="xs",
            variant="light",
            color=WRITE_MODE_COLORS.get(wmode, "gray"),
        ),
        dmc.Badge(f"{row_cnt} dòng đang lưu", size="xs", variant="light", color="teal"),
    ]
    if bks:
        badges.append(dmc.Badge(f"Khóa: {', '.join(bks)}", size="xs", variant="outline", color="blue"))
    if part_col:
        badges.append(dmc.Badge(f"Cột kỳ/ngày: {part_col}", size="xs", variant="outline", color="orange"))
    if internal_ds_id:
        badges.append(dmc.Badge("Đã nối Report Studio", size="xs", variant="light", color="green"))

    return dmc.Stack(
        gap=4,
        children=[
            dmc.Group(
                justify="space-between",
                align="center",
                wrap="wrap",
                gap="xs",
                children=[
                    dmc.Group(
                        gap="xs",
                        align="baseline",
                        children=[
                            dmc.Title(f"{code} — {name}", order=5),
                            *(
                                [dmc.Text(str(detail["description"]), size="xs", c="dimmed")]
                                if detail.get("description")
                                else []
                            ),
                        ],
                    ),
                    dmc.Group(badges, gap=6, wrap="wrap"),
                ],
            )
        ],
    )


def render_dataset_columns_table(
    detail: dict[str, Any] | None,
    *,
    loading: bool = False,
    error: str | None = None,
) -> Any:
    """Dựng bảng cấu trúc cột nghiệp vụ của Dataset (4 trạng thái)."""
    if loading:
        return skeleton_grid(rows=4)
    if error:
        return error_state(
            title="Không thể tải cấu trúc cột",
            message=error,
            retry_id="ds-retry-btn",
            banner_only=True,
        )
    if not detail:
        return empty_state(
            title="Chưa chọn Dataset",
            description="Chọn một Dataset ở cột trái để xem cấu trúc cột và đồng bộ sang Report Studio.",
            icon="lucide:columns-3",
        )
    cols = detail.get("columns") or []
    if not cols:
        return empty_state(
            title="Dataset chưa có cột nghiệp vụ",
            description="Sử dụng biểu mẫu Thêm cột ở phía trên để bổ sung cột cho bảng.",
            icon="lucide:columns-3",
        )

    rows_ui = []
    for idx, col in enumerate(cols, start=1):
        dtype = str(col.get("data_type") or "STRING")
        is_bk = bool(col.get("is_business_key"))
        is_req = bool(col.get("is_required"))
        rows_ui.append(
            dmc.TableTr(
                [
                    dmc.TableTd(str(idx)),
                    dmc.TableTd(html.Span(str(col["col_name"]), className="ds-mono")),
                    dmc.TableTd(str(col.get("label") or col["col_name"])),
                    dmc.TableTd(
                        dmc.Badge(
                            dtype,
                            size="xs",
                            variant="light",
                            color=DATA_TYPE_COLORS.get(dtype, "gray"),
                        )
                    ),
                    dmc.TableTd(
                        dmc.Badge("Khóa nghiệp vụ", size="xs", color="blue", variant="light")
                        if is_bk
                        else dmc.Text("-", size="xs", c="dimmed")
                    ),
                    dmc.TableTd(
                        dmc.Badge("Bắt buộc", size="xs", color="red", variant="outline")
                        if is_req
                        else dmc.Text("Tùy chọn", size="xs", c="dimmed")
                    ),
                    dmc.TableTd(dmc.Text(str(col.get("format_hint") or "-"), size="xs", c="dimmed")),
                ]
            )
        )

    return dmc.Table(
        striped=True,
        highlightOnHover=True,
        withTableBorder=True,
        withColumnBorders=True,
        children=[
            dmc.TableThead(
                dmc.TableTr(
                    [
                        dmc.TableTh("STT"),
                        dmc.TableTh("Mã cột SQL"),
                        dmc.TableTh("Nhãn hiển thị"),
                        dmc.TableTh("Kiểu dữ liệu"),
                        dmc.TableTh("Khóa UPSERT"),
                        dmc.TableTh("Ràng buộc"),
                        dmc.TableTh("Định dạng gợi ý"),
                    ]
                )
            ),
            dmc.TableTbody(rows_ui),
        ],
    )


def render_ingest_preview_box(
    preview_data: dict[str, Any] | None = None,
    *,
    ingest_result: dict[str, Any] | None = None,
    error: str | None = None,
) -> Any:
    """Dựng vùng kết quả Xem trước 50 dòng + báo dòng lỗi hoặc kết quả nạp thành công."""
    if error:
        return alert_box(error, tone="crit")

    if ingest_result:
        batch = ingest_result.get("batch") or {}
        summ = ingest_result.get("summary") or {}
        total_cached = _format_int_vn(ingest_result.get("row_count_cached", 0))
        return dmc.Stack(
            gap="xs",
            children=[
                alert_box(
                    f"Đã nạp thành công lô #{batch.get('id')} ({batch.get('write_mode')}): "
                    f"thêm {_format_int_vn(summ.get('inserted_rows'))}, "
                    f"cập nhật {_format_int_vn(summ.get('updated_rows'))}, "
                    f"xóa {_format_int_vn(summ.get('deleted_rows'))}. "
                    f"Tổng số dòng hiện có trong bảng: {total_cached}.",
                    tone="ok",
                )
            ],
        )

    if not preview_data:
        return dmc.Text(
            "Chọn file .xlsx hoặc .csv rồi bấm Xem trước 50 dòng để kiểm tra dữ liệu và phát hiện lỗi trước khi nạp.",
            size="xs",
            c="dimmed",
        )

    total_r = _format_int_vn(preview_data.get("total_rows"))
    valid_r = _format_int_vn(preview_data.get("valid_rows"))
    rej_r = int(preview_data.get("rejected_rows") or 0)
    missing_cols = preview_data.get("missing_required_columns") or []
    errors = preview_data.get("errors") or []
    preview_rows = preview_data.get("preview_rows") or []
    cols = preview_data.get("columns") or []

    blocks: list[Any] = [
        dmc.Group(
            gap="xs",
            wrap="wrap",
            children=[
                dmc.Badge(f"Tổng đọc: {total_r} dòng", color="gray", variant="outline", size="sm"),
                dmc.Badge(f"Hợp lệ: {valid_r} dòng", color="teal", variant="light", size="sm"),
                dmc.Badge(
                    f"Lỗi dòng: {_format_int_vn(rej_r)}",
                    color="red" if rej_r > 0 else "gray",
                    variant="light",
                    size="sm",
                ),
            ],
        )
    ]

    if missing_cols:
        blocks.append(
            alert_box(f"File đang thiếu cột bắt buộc: {', '.join(missing_cols)}.", tone="crit")
        )

    if errors:
        err_trs = [
            dmc.TableTr(
                [
                    dmc.TableTd(html.Span(str(e.get("row_no", "")), className="ds-mono")),
                    dmc.TableTd(html.Span(str(e.get("col_name", "")), className="ds-mono")),
                    dmc.TableTd(
                        dmc.Badge(
                            str(e.get("error_code") or e.get("reason_code") or ""),
                            color="red",
                            variant="light",
                            size="xs",
                        ),
                        className="ds-nowrap",
                    ),
                    dmc.TableTd(html.Span(str(e.get("raw_value") or ""), className="ds-mono")),
                    dmc.TableTd(str(e.get("message") or "")),
                ]
            )
            for e in errors[:20]
        ]
        blocks.append(dmc.Text("Danh sách lỗi dòng phát hiện khi xem trước:", size="xs", fw=600, c="red"))
        blocks.append(
            dmc.Table(
                striped=True,
                withTableBorder=True,
                withColumnBorders=True,
                children=[
                    dmc.TableThead(
                        dmc.TableTr(
                            [
                                dmc.TableTh("Dòng"),
                                dmc.TableTh("Cột"),
                                dmc.TableTh("Mã lỗi"),
                                dmc.TableTh("Giá trị gốc"),
                                dmc.TableTh("Chi tiết"),
                            ]
                        )
                    ),
                    dmc.TableTbody(err_trs),
                ],
            )
        )

    if preview_rows and cols:
        p_trs = [
            dmc.TableTr([dmc.TableTd(str(r.get(c) if r.get(c) is not None else "")) for c in cols])
            for r in preview_rows[:50]
        ]
        blocks.append(dmc.Text(f"Xem trước tối đa 50 dòng hợp lệ đầu tiên ({len(preview_rows)} dòng):", size="xs", fw=600))
        blocks.append(
            dmc.Table(
                striped=True,
                highlightOnHover=True,
                withTableBorder=True,
                withColumnBorders=True,
                children=[
                    dmc.TableThead(dmc.TableTr([dmc.TableTh(c) for c in cols])),
                    dmc.TableTbody(p_trs),
                ],
            )
        )

    return dmc.Stack(blocks, gap="xs")


def render_dataset_sample_table(
    sample_data: dict[str, Any] | None,
    *,
    loading: bool = False,
    error: str | None = None,
) -> Any:
    """Dựng bảng dữ liệu mẫu đọc từ bảng vật lý RECON_DS_<CODE> (4 trạng thái)."""
    if loading:
        return skeleton_grid(rows=5)
    if error:
        return error_state(
            title="Không thể tải dữ liệu mẫu",
            message=error,
            retry_id="ds-sample-refresh-btn",
            banner_only=True,
        )
    if not sample_data:
        return empty_state(
            title="Chưa chọn Dataset",
            description="Chọn một Dataset ở bên trái để xem dữ liệu đang lưu.",
            icon="lucide:database",
        )

    rows = sample_data.get("rows") or []
    cols_meta = sample_data.get("columns") or []
    if not rows:
        return empty_state(
            title="Bảng Dataset đang trống",
            description="Chuyển sang tab Nạp Excel / CSV để tải dữ liệu lên bảng.",
            icon="lucide:inbox",
        )

    biz_cols = [str(c["col_name"]) for c in cols_meta]
    headers = ["__ID", "__BATCH_ID", *biz_cols, "__INGESTED_AT"]
    trs = []
    for r in rows:
        cells = [
            dmc.TableTd(html.Span(str(r.get("__ID", "")), className="ds-mono")),
            dmc.TableTd(html.Span(f"#{r.get('__BATCH_ID', '')}", className="ds-mono")),
        ]
        for bc in biz_cols:
            val = r.get(bc)
            cells.append(dmc.TableTd("" if val is None else str(val)))
        cells.append(dmc.TableTd(html.Span(str(r.get("__INGESTED_AT") or ""), className="ds-mono")))
        trs.append(dmc.TableTr(cells))

    return dmc.Table(
        striped=True,
        highlightOnHover=True,
        withTableBorder=True,
        withColumnBorders=True,
        children=[
            dmc.TableThead(dmc.TableTr([dmc.TableTh(h) for h in headers])),
            dmc.TableTbody(trs),
        ],
    )


def render_ingest_batches_table(
    batches: list[dict[str, Any]] | None,
    *,
    can_rollback: bool = False,
    loading: bool = False,
    error: str | None = None,
) -> Any:
    """Dựng bảng lịch sử đợt nạp RECON_INGEST_BATCH kèm nút Hoàn tác cho lô APPEND DONE."""
    if loading:
        return skeleton_grid(rows=4)
    if error:
        return error_state(
            title="Không thể tải lịch sử đợt nạp",
            message=error,
            retry_id="ds-batches-refresh-btn",
            banner_only=True,
        )
    if not batches:
        return empty_state(
            title="Chưa có đợt nạp nào",
            description="Mọi lần upload Excel/CSV, kéo REST API hoặc nhận Webhook đều được ghi nhận tại đây.",
            icon="lucide:history",
        )

    trs = []
    for b in batches:
        bid = int(b["id"])
        wmode = str(b.get("write_mode") or "APPEND").upper()
        st = str(b.get("status") or "").upper()
        src_type = str(b.get("source_type") or "FILE_UPLOAD")
        src_ref = str(b.get("source_ref") or "-")
        stats_txt = (
            f"Đọc {_format_int_vn(b.get('total_rows'))} · "
            f"+{_format_int_vn(b.get('inserted_rows'))} · "
            f"~{_format_int_vn(b.get('updated_rows'))} · "
            f"-{_format_int_vn(b.get('deleted_rows'))} · "
            f"Lỗi {_format_int_vn(b.get('rejected_rows'))}"
        )

        action_node: Any = dmc.Text("-", size="xs", c="dimmed")
        if st == "DONE" and wmode == "APPEND":
            action_node = button_subtle(
                "Hoàn tác",
                id={"type": "ds-rollback-btn", "id": bid},
                icon="lucide:undo-2",
                size="xs",
                disabled=not can_rollback,
            )

        trs.append(
            dmc.TableTr(
                [
                    dmc.TableTd(html.Span(f"#{bid}", className="ds-mono"), className="ds-nowrap"),
                    dmc.TableTd(f"{src_type}: {src_ref}"),
                    dmc.TableTd(
                        dmc.Badge(
                            wmode,
                            size="xs",
                            variant="light",
                            color=WRITE_MODE_COLORS.get(wmode, "gray"),
                        ),
                        className="ds-nowrap",
                    ),
                    dmc.TableTd(_batch_status_chip(st), className="ds-nowrap"),
                    dmc.TableTd(dmc.Text(stats_txt, size="xs", className="ds-mono")),
                    dmc.TableTd(dmc.Text(str(b.get("created_by") or ""), size="xs")),
                    dmc.TableTd(
                        dmc.Text(str(b.get("created_at") or "")[:19].replace("T", " "), size="xs", className="ds-mono"),
                        className="ds-nowrap",
                    ),
                    dmc.TableTd(action_node, className="ds-nowrap"),
                ]
            )
        )

    return dmc.Table(
        striped=True,
        highlightOnHover=True,
        withTableBorder=True,
        withColumnBorders=True,
        children=[
            dmc.TableThead(
                dmc.TableTr(
                    [
                        dmc.TableTh("Mã lô", className="ds-nowrap"),
                        dmc.TableTh("Nguồn nạp"),
                        dmc.TableTh("Chế độ ghi", className="ds-nowrap"),
                        dmc.TableTh("Trạng thái", className="ds-nowrap"),
                        dmc.TableTh("Thống kê dòng"),
                        dmc.TableTh("Người thực hiện"),
                        dmc.TableTh("Thời gian", className="ds-nowrap"),
                        dmc.TableTh("Thao tác", className="ds-nowrap"),
                    ]
                )
            ),
            dmc.TableTbody(trs),
        ],
    )


def render_create_modal_col_rows(col_defs: list[dict[str, Any]]) -> list[Any]:
    """Dựng danh sách dòng khai báo cột ban đầu trong Modal Tạo Dataset."""
    rows: list[Any] = []
    for idx, c in enumerate(col_defs):
        rows.append(
            dmc.Grid(
                gutter="xs",
                align="center",
                children=[
                    dmc.GridCol(
                        span=3,
                        children=dmc.TextInput(
                            id={"type": "ds-init-col-name", "idx": idx},
                            placeholder="VD: TXN_ID",
                            value=str(c.get("col_name") or ""),
                            size="xs",
                            className="ds-mono",
                            **{"aria-label": f"Mã cột {idx + 1}"},
                        ),
                    ),
                    dmc.GridCol(
                        span=3,
                        children=dmc.TextInput(
                            id={"type": "ds-init-col-label", "idx": idx},
                            placeholder="Nhãn cột",
                            value=str(c.get("label") or ""),
                            size="xs",
                            **{"aria-label": f"Nhãn cột {idx + 1}"},
                        ),
                    ),
                    dmc.GridCol(
                        span=3,
                        children=dmc.Select(
                            id={"type": "ds-init-col-type", "idx": idx},
                            data=DATA_TYPE_OPTIONS,
                            value=str(c.get("data_type") or "STRING"),
                            clearable=False,
                            size="xs",
                            **{"aria-label": f"Kiểu dữ liệu cột {idx + 1}"},
                        ),
                    ),
                    dmc.GridCol(
                        span=1,
                        children=dmc.Checkbox(
                            id={"type": "ds-init-col-req", "idx": idx},
                            label="Bắt buộc",
                            checked=bool(c.get("is_required", False)),
                            size="xs",
                        ),
                    ),
                    dmc.GridCol(
                        span=1,
                        children=dmc.Checkbox(
                            id={"type": "ds-init-col-bk", "idx": idx},
                            label="Khóa",
                            checked=bool(c.get("is_business_key", False)),
                            size="xs",
                        ),
                    ),
                    dmc.GridCol(
                        span=1,
                        children=dmc.ActionIcon(
                            DashIconify(icon="lucide:trash-2", width=14),
                            id={"type": "ds-init-col-del", "idx": idx},
                            color="red",
                            variant="subtle",
                            size="sm",
                            disabled=len(col_defs) <= 1,
                            **{"aria-label": f"Xóa dòng cột {idx + 1}"},
                        ),
                    ),
                ],
            )
        )
    return rows


# ─── Service Action Wrappers (dùng chung cho Callback & Unit Test) ───────────


def submit_create_dataset_form(
    ctx: Ctx | None,
    *,
    code: str | None,
    name: str | None,
    default_write_mode: str | None,
    partition_col: str | None,
    org_col: str | None,
    description: str | None,
    col_names: list[Any] | None,
    col_labels: list[Any] | None,
    col_types: list[Any] | None,
    col_reqs: list[Any] | None,
    col_bks: list[Any] | None,
    explicit_bks_csv: str | None = None,
) -> tuple[int | None, str | None, dict[str, Any] | None]:
    """Xác thực dữ liệu từ Modal Tạo Dataset và gọi service create_dataset."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn.", None

    columns_payload: list[dict[str, Any]] = []
    bks: list[str] = []
    if explicit_bks_csv and explicit_bks_csv.strip():
        bks = [part.strip().upper() for part in explicit_bks_csv.split(",") if part.strip()]

    names = col_names or []
    labels = col_labels or []
    types = col_types or []
    reqs = col_reqs or []
    bk_flags = col_bks or []

    for idx, raw_cn in enumerate(names):
        cn = str(raw_cn or "").strip().upper()
        if not cn:
            continue
        lbl = str(labels[idx] if idx < len(labels) and labels[idx] else cn).strip()
        dt = str(types[idx] if idx < len(types) and types[idx] else "STRING").strip().upper()
        is_req = bool(reqs[idx]) if idx < len(reqs) else False
        is_bk = (bool(bk_flags[idx]) if idx < len(bk_flags) else False) or (cn in bks)
        if is_bk and cn not in bks:
            bks.append(cn)
        columns_payload.append(
            {
                "col_name": cn,
                "label": lbl,
                "data_type": dt,
                "is_required": is_req or is_bk,
                "is_business_key": is_bk,
                "display_order": (idx + 1) * 10,
            }
        )

    if not columns_payload:
        return None, "Cần khai báo ít nhất một cột nghiệp vụ cho Dataset.", None

    payload: dict[str, Any] = {
        "code": str(code or "").strip().upper(),
        "name": str(name or "").strip(),
        "description": str(description).strip() if description and str(description).strip() else None,
        "default_write_mode": str(default_write_mode or "APPEND").strip().upper(),
        "business_keys": bks,
        "partition_col": str(partition_col).strip().upper() if partition_col and str(partition_col).strip() else None,
        "org_col": str(org_col).strip().upper() if org_col and str(org_col).strip() else None,
        "columns": columns_payload,
    }
    res = create_dataset(ctx, payload)
    if not res.ok or not res.data:
        return None, res.message or "Không thể tạo Dataset.", None
    return int(res.data["id"]), None, res.data


def submit_add_column_form(
    ctx: Ctx | None,
    *,
    dataset_id: int | None,
    col_name: str | None,
    label: str | None,
    data_type: str | None,
    is_required: bool = False,
) -> tuple[bool, str | None]:
    """Thêm cột mới vào Dataset đang chọn qua service add_dataset_column."""
    if ctx is None:
        return False, "Phiên đăng nhập đã hết hạn."
    if not dataset_id:
        return False, "Vui lòng chọn Dataset trước khi thêm cột."
    cn = str(col_name or "").strip().upper()
    lbl = str(label or cn).strip()
    if not cn:
        return False, "Nhập mã cột cần thêm."
    res = add_dataset_column(
        ctx,
        int(dataset_id),
        {
            "col_name": cn,
            "label": lbl,
            "data_type": str(data_type or "STRING").upper(),
            "is_required": bool(is_required),
        },
    )
    if not res.ok:
        return False, res.message or "Không thể thêm cột mới."
    return True, None


def run_preview_from_upload(
    ctx: Ctx | None,
    dataset_id: int | None,
    filename: str | None,
    contents: str | None,
) -> tuple[Any, str | None]:
    """Giải mã file upload base64 và gọi preview_dataset_upload."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if not dataset_id:
        return None, "Vui lòng chọn Dataset đích trước khi xem trước."
    if not filename or not contents:
        return None, "Vui lòng chọn file .xlsx hoặc .csv để xem trước."
    try:
        raw_bytes = _decode_upload_contents(contents)
    except Exception as exc:
        return None, f"Không thể đọc nội dung file tải lên: {exc}"

    res = preview_dataset_upload(ctx, int(dataset_id), filename, raw_bytes)
    if not res.ok or not res.data:
        err_msg = res.message or "Lỗi xem trước file."
        return render_ingest_preview_box(error=err_msg), err_msg
    return render_ingest_preview_box(res.data), None


def run_ingest_from_upload(
    ctx: Ctx | None,
    dataset_id: int | None,
    filename: str | None,
    contents: str | None,
    *,
    write_mode: str | None = None,
    dedup_policy: str = "LAST_WINS",
    range_from: str | None = None,
    range_to: str | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Giải mã file upload base64 và thực thi ingest_dataset_upload theo chế độ ghi đã chọn."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if not dataset_id:
        return None, "Vui lòng chọn Dataset đích trước khi nạp dữ liệu."
    if not filename or not contents:
        return None, "Vui lòng chọn file .xlsx hoặc .csv để nạp dữ liệu."
    try:
        raw_bytes = _decode_upload_contents(contents)
    except Exception as exc:
        return None, f"Không thể giải mã nội dung file tải lên: {exc}"

    clean_from = range_from.strip() if range_from and range_from.strip() else None
    clean_to = range_to.strip() if range_to and range_to.strip() else None
    res = ingest_dataset_upload(
        ctx,
        int(dataset_id),
        filename,
        raw_bytes,
        write_mode=write_mode,  # type: ignore[arg-type]
        dedup_policy=dedup_policy,  # type: ignore[arg-type]
        range_from=clean_from,
        range_to=clean_to,
    )
    if not res.ok or not res.data:
        return None, res.message or "Nạp dữ liệu thất bại."
    return res.data, None


def load_sample_tab_ui(ctx: Ctx | None, dataset_id: int | None) -> Any:
    """Nạp dữ liệu mẫu cho Tab Dữ liệu mẫu."""
    if ctx is None:
        return render_dataset_sample_table(None, error="Phiên đăng nhập đã hết hạn.")
    if not dataset_id:
        return render_dataset_sample_table(None)
    res = query_dataset_sample(ctx, int(dataset_id), limit=50, offset=0)
    if not res.ok:
        return render_dataset_sample_table(None, error=res.message or "Lỗi đọc dữ liệu mẫu.")
    return render_dataset_sample_table(res.data)


def execute_batch_rollback(
    ctx: Ctx | None,
    batch_id: int | None,
    dataset_id: int | None = None,
) -> tuple[bool, str]:
    """Thực thi hoàn tác một đợt nạp APPEND."""
    if ctx is None:
        return False, "Phiên đăng nhập đã hết hạn."
    if not batch_id:
        return False, "Chưa xác định mã đợt nạp cần hoàn tác."
    res = rollback_ingest_batch(ctx, int(batch_id), dataset_id=dataset_id)
    if not res.ok or not res.data:
        return False, res.message or "Không thể hoàn tác đợt nạp."
    deleted = _format_int_vn(res.data.get("deleted_rows", 0))
    return True, f"Đã hoàn tác đợt nạp #{batch_id} (đã xóa {deleted} dòng)."


# ─── Page Layout ─────────────────────────────────────────────────────────────


def layout() -> Any:
    """Layout chính của màn hình Kho dữ liệu (/datasets)."""
    ctx = get_current_ctx()
    gate = page_gate(ctx, MENU_CODE)
    if gate:
        return html.Div(
            className="ds-gate-wrap",
            children=[
                dcc.Location(id="ds-gate-redirect", href=gate),
                alert_box("Bạn không có quyền truy cập trang Kho dữ liệu.", tone="crit"),
            ],
        )

    assert ctx is not None
    can_manage = _can_manage_dataset_schema(ctx)

    list_res = list_datasets(ctx)
    items = list_res.data if (list_res.ok and list_res.data is not None) else []
    list_err = None if list_res.ok else (list_res.message or "Không thể tải danh sách Dataset.")
    initial_id: int | None = int(items[0]["id"]) if items else None

    initial_detail: dict[str, Any] | None = None
    initial_sample: dict[str, Any] | None = None
    initial_batches: list[dict[str, Any]] = []
    if initial_id is not None:
        det_res = get_dataset_detail(ctx, initial_id)
        if det_res.ok and det_res.data:
            initial_detail = det_res.data
            initial_batches = list(det_res.data.get("recent_batches") or [])
        samp_res = query_dataset_sample(ctx, initial_id, limit=50, offset=0)
        if samp_res.ok and samp_res.data:
            initial_sample = samp_res.data

    default_ingest_mode = str(initial_detail.get("default_write_mode") or "APPEND") if initial_detail else "APPEND"

    return html.Div(
        id="ds-page-root",
        className="ds-page-root",
        children=[
            dcc.Store(id="ds-selected-id", data=initial_id),
            dcc.Store(id="ds-refresh-seq", data=0),
            dcc.Store(id="ds-create-cols-store", data=DEFAULT_INIT_COLS),
            dcc.Store(id="ds-rollback-target-store", data=None),
            dmc.NotificationContainer(id="ds-toast-slot", position="top-right", **{"aria-live": "polite"}),
            page_header(
                title="Kho dữ liệu",
                subtitle="Quản trị cấu trúc Dataset nội bộ, nạp Excel/CSV theo 4 chế độ ghi và nối thẳng Report Studio",
                actions=[
                    button_subtle(
                        "Đồng bộ nguồn Report Studio",
                        id="ds-sync-source-btn",
                        icon="lucide:database",
                        size="xs",
                        disabled=not can_manage,
                    ),
                    button_primary(
                        "Tạo Dataset",
                        id="ds-open-create-btn",
                        icon="lucide:plus",
                        size="xs",
                        disabled=not can_manage,
                    ),
                ],
                mb=0,
            ),
            html.Div(
                className="ds-workspace",
                children=[
                    # Cột trái: Master list
                    html.Div(
                        className="ds-master-pane",
                        children=[
                            html.Div(
                                className="ds-master-toolbar",
                                children=dmc.Group(
                                    gap="xs",
                                    wrap="nowrap",
                                    children=[
                                        dmc.TextInput(
                                            id="ds-search-input",
                                            placeholder="Tìm mã, tên, bảng RECON_DS_...",
                                            leftSection=DashIconify(icon="lucide:search", width=14),
                                            size="xs",
                                            w="100%",
                                            **{"aria-label": "Tìm kiếm Dataset"},
                                        ),
                                        dmc.ActionIcon(
                                            DashIconify(icon="lucide:refresh-cw", width=14),
                                            id="ds-reload-btn",
                                            variant="default",
                                            size="md",
                                            **{"aria-label": "Làm mới danh sách Dataset"},
                                        ),
                                    ],
                                ),
                            ),
                            html.Div(
                                id="ds-master-list",
                                className="ds-master-scroll",
                                children=render_dataset_master_list(
                                    items,
                                    selected_id=initial_id,
                                    error=list_err,
                                ),
                            ),
                        ],
                    ),
                    # Cột phải: Detail tabs
                    html.Div(
                        className="ds-detail-pane",
                        children=[
                            html.Div(
                                id="ds-detail-header",
                                className="ds-detail-header",
                                children=render_dataset_detail_header(initial_detail),
                            ),
                            dmc.Tabs(
                                id="ds-detail-tabs",
                                value="schema",
                                className="ds-tabs-root",
                                children=[
                                    dmc.TabsList(
                                        className="ds-tabs-list",
                                        children=[
                                            dmc.TabsTab(
                                                "Cấu trúc cột",
                                                value="schema",
                                                leftSection=DashIconify(icon="lucide:columns-3", width=14),
                                            ),
                                            dmc.TabsTab(
                                                "Nạp Excel / CSV",
                                                value="ingest",
                                                leftSection=DashIconify(icon="lucide:upload", width=14),
                                            ),
                                            dmc.TabsTab(
                                                "Dữ liệu mẫu",
                                                value="sample",
                                                leftSection=DashIconify(icon="lucide:table", width=14),
                                            ),
                                            dmc.TabsTab(
                                                "Lịch sử đợt nạp",
                                                value="batches",
                                                leftSection=DashIconify(icon="lucide:history", width=14),
                                            ),
                                        ],
                                    ),
                                    # Tab 1: Cấu trúc cột
                                    dmc.TabsPanel(
                                        value="schema",
                                        className="ds-tab-panel",
                                        children=[
                                            html.Div(
                                                className="ds-form-bar",
                                                children=dmc.Grid(
                                                    gutter="xs",
                                                    align="flex-end",
                                                    children=[
                                                        dmc.GridCol(
                                                            span=3,
                                                            children=dmc.TextInput(
                                                                id="ds-add-col-name",
                                                                label="Mã cột mới",
                                                                placeholder="VD: ORG_CODE",
                                                                size="xs",
                                                                className="ds-mono",
                                                                disabled=not can_manage,
                                                            ),
                                                        ),
                                                        dmc.GridCol(
                                                            span=3,
                                                            children=dmc.TextInput(
                                                                id="ds-add-col-label",
                                                                label="Nhãn hiển thị",
                                                                placeholder="VD: Mã đơn vị",
                                                                size="xs",
                                                                disabled=not can_manage,
                                                            ),
                                                        ),
                                                        dmc.GridCol(
                                                            span=3,
                                                            children=dmc.Select(
                                                                id="ds-add-col-type",
                                                                label="Kiểu dữ liệu",
                                                                data=DATA_TYPE_OPTIONS,
                                                                value="STRING",
                                                                clearable=False,
                                                                size="xs",
                                                                disabled=not can_manage,
                                                            ),
                                                        ),
                                                        dmc.GridCol(
                                                            span=1,
                                                            children=dmc.Checkbox(
                                                                id="ds-add-col-req",
                                                                label="Bắt buộc",
                                                                checked=False,
                                                                size="xs",
                                                                disabled=not can_manage,
                                                            ),
                                                        ),
                                                        dmc.GridCol(
                                                            span=2,
                                                            children=button_primary(
                                                                "Thêm cột",
                                                                id="ds-add-col-submit-btn",
                                                                icon="lucide:plus",
                                                                size="xs",
                                                                disabled=(not can_manage) or (initial_id is None),
                                                            ),
                                                        ),
                                                    ],
                                                ),
                                            ),
                                            html.Div(
                                                id="ds-schema-table-slot",
                                                className="ds-tab-scroll",
                                                children=render_dataset_columns_table(initial_detail),
                                            ),
                                        ],
                                    ),
                                    # Tab 2: Nạp Excel / CSV
                                    dmc.TabsPanel(
                                        value="ingest",
                                        className="ds-tab-panel",
                                        children=[
                                            html.Div(
                                                className="ds-form-bar",
                                                children=dmc.Stack(
                                                    gap="xs",
                                                    children=[
                                                        dcc.Upload(
                                                            id="ds-upload-file",
                                                            multiple=False,
                                                            max_size=50 * 1024 * 1024,
                                                            children=html.Div(
                                                                className="ds-upload-zone",
                                                                children=dmc.Group(
                                                                    justify="center",
                                                                    gap="xs",
                                                                    children=[
                                                                        DashIconify(icon="lucide:file-up", width=18),
                                                                        dmc.Text(
                                                                            "Kéo thả hoặc bấm để chọn file dữ liệu (.xlsx, .csv · tối đa 50 MB)",
                                                                            id="ds-upload-filename-label",
                                                                            size="xs",
                                                                            fw=500,
                                                                        ),
                                                                    ],
                                                                ),
                                                            ),
                                                        ),
                                                        dmc.Grid(
                                                            gutter="xs",
                                                            align="flex-end",
                                                            children=[
                                                                dmc.GridCol(
                                                                    span=3,
                                                                    children=dmc.Select(
                                                                        id="ds-ingest-write-mode",
                                                                        label="Chế độ ghi (WRITE_MODE)",
                                                                        data=WRITE_MODE_OPTIONS,
                                                                        value=default_ingest_mode,
                                                                        clearable=False,
                                                                        size="xs",
                                                                    ),
                                                                ),
                                                                dmc.GridCol(
                                                                    span=3,
                                                                    children=dmc.Select(
                                                                        id="ds-ingest-dedup-policy",
                                                                        label="Trùng khóa trong lô",
                                                                        data=DEDUP_POLICY_OPTIONS,
                                                                        value="LAST_WINS",
                                                                        clearable=False,
                                                                        size="xs",
                                                                    ),
                                                                ),
                                                                dmc.GridCol(
                                                                    span=2,
                                                                    children=dmc.TextInput(
                                                                        id="ds-ingest-range-from",
                                                                        label="Từ ngày/kỳ",
                                                                        placeholder="YYYY-MM-DD",
                                                                        size="xs",
                                                                        className="ds-mono",
                                                                    ),
                                                                ),
                                                                dmc.GridCol(
                                                                    span=2,
                                                                    children=dmc.TextInput(
                                                                        id="ds-ingest-range-to",
                                                                        label="Đến ngày/kỳ",
                                                                        placeholder="YYYY-MM-DD",
                                                                        size="xs",
                                                                        className="ds-mono",
                                                                    ),
                                                                ),
                                                                dmc.GridCol(
                                                                    span=2,
                                                                    children=dmc.Group(
                                                                        gap=6,
                                                                        wrap="nowrap",
                                                                        children=[
                                                                            button_subtle(
                                                                                "Xem trước 50 dòng",
                                                                                id="ds-preview-btn",
                                                                                icon="lucide:eye",
                                                                                size="xs",
                                                                            ),
                                                                            button_primary(
                                                                                "Xác nhận nạp",
                                                                                id="ds-ingest-btn",
                                                                                icon="lucide:check",
                                                                                size="xs",
                                                                            ),
                                                                        ],
                                                                    ),
                                                                ),
                                                            ],
                                                        ),
                                                    ],
                                                ),
                                            ),
                                            html.Div(
                                                id="ds-preview-result-slot",
                                                className="ds-tab-scroll",
                                                children=render_ingest_preview_box(),
                                            ),
                                        ],
                                    ),
                                    # Tab 3: Dữ liệu mẫu
                                    dmc.TabsPanel(
                                        value="sample",
                                        className="ds-tab-panel",
                                        children=[
                                            dmc.Group(
                                                justify="space-between",
                                                align="center",
                                                children=[
                                                    dmc.Text(
                                                        "Hiển thị tối đa 50 dòng mới nhất từ bảng vật lý trên RECON_APP.",
                                                        size="xs",
                                                        c="dimmed",
                                                    ),
                                                    button_subtle(
                                                        "Làm mới dữ liệu mẫu",
                                                        id="ds-sample-refresh-btn",
                                                        icon="lucide:refresh-cw",
                                                        size="xs",
                                                    ),
                                                ],
                                            ),
                                            html.Div(
                                                id="ds-sample-table-slot",
                                                className="ds-tab-scroll",
                                                children=render_dataset_sample_table(initial_sample),
                                            ),
                                        ],
                                    ),
                                    # Tab 4: Lịch sử đợt nạp
                                    dmc.TabsPanel(
                                        value="batches",
                                        className="ds-tab-panel",
                                        children=[
                                            dmc.Group(
                                                justify="space-between",
                                                align="center",
                                                children=[
                                                    dmc.Text(
                                                        "Chỉ đợt nạp ở chế độ APPEND và trạng thái Đã xong mới hỗ trợ Hoàn tác theo lô.",
                                                        size="xs",
                                                        c="dimmed",
                                                    ),
                                                    button_subtle(
                                                        "Làm mới lịch sử",
                                                        id="ds-batches-refresh-btn",
                                                        icon="lucide:refresh-cw",
                                                        size="xs",
                                                    ),
                                                ],
                                            ),
                                            html.Div(
                                                id="ds-batches-table-slot",
                                                className="ds-tab-scroll",
                                                children=render_ingest_batches_table(
                                                    initial_batches,
                                                    can_rollback=can_manage,
                                                ),
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                        ],
                    ),
                ],
            ),
            # Modal Tạo Dataset mới
            dmc.Modal(
                id="ds-create-modal",
                title="Đăng ký Dataset mới",
                size="lg",
                centered=True,
                opened=False,
                children=dmc.Stack(
                    gap="xs",
                    children=[
                        html.Div(id="ds-create-alert"),
                        dmc.Grid(
                            gutter="xs",
                            children=[
                                dmc.GridCol(
                                    span=4,
                                    children=dmc.TextInput(
                                        id="ds-create-code",
                                        label="Mã Dataset (CODE) *",
                                        placeholder="VD: SALES_DAILY",
                                        size="xs",
                                        className="ds-mono",
                                    ),
                                ),
                                dmc.GridCol(
                                    span=8,
                                    children=dmc.TextInput(
                                        id="ds-create-name",
                                        label="Tên hiển thị *",
                                        placeholder="VD: Doanh thu bán hàng theo ngày",
                                        size="xs",
                                    ),
                                ),
                            ],
                        ),
                        dmc.Grid(
                            gutter="xs",
                            children=[
                                dmc.GridCol(
                                    span=4,
                                    children=dmc.Select(
                                        id="ds-create-write-mode",
                                        label="Chế độ ghi mặc định *",
                                        data=WRITE_MODE_OPTIONS,
                                        value="APPEND",
                                        clearable=False,
                                        size="xs",
                                    ),
                                ),
                                dmc.GridCol(
                                    span=4,
                                    children=dmc.TextInput(
                                        id="ds-create-partition-col",
                                        label="Cột ngày/kỳ (PARTITION_COL)",
                                        placeholder="VD: TXN_DATE",
                                        size="xs",
                                        className="ds-mono",
                                    ),
                                ),
                                dmc.GridCol(
                                    span=4,
                                    children=dmc.TextInput(
                                        id="ds-create-org-col",
                                        label="Cột đơn vị (ORG_COL)",
                                        placeholder="VD: ORG_CODE",
                                        size="xs",
                                        className="ds-mono",
                                    ),
                                ),
                            ],
                        ),
                        dmc.TextInput(
                            id="ds-create-bks-input",
                            label="Khóa nghiệp vụ cho UPSERT (BUSINESS_KEYS, phân cách dấu phẩy hoặc tích ô Khóa bên dưới)",
                            placeholder="VD: TXN_ID",
                            size="xs",
                            className="ds-mono",
                        ),
                        dmc.TextInput(
                            id="ds-create-desc",
                            label="Mô tả",
                            placeholder="Ghi chú nguồn dữ liệu và mục đích sử dụng",
                            size="xs",
                        ),
                        dmc.Divider(label="Danh sách cột nghiệp vụ khởi tạo", labelPosition="left"),
                        html.Div(
                            id="ds-create-cols-container",
                            className="ds-modal-cols-scroll",
                            children=render_create_modal_col_rows(DEFAULT_INIT_COLS),
                        ),
                        dmc.Group(
                            justify="space-between",
                            align="center",
                            mt="xs",
                            children=[
                                button_subtle(
                                    "Thêm dòng cột",
                                    id="ds-create-add-col-row-btn",
                                    icon="lucide:plus",
                                    size="xs",
                                ),
                                dmc.Group(
                                    gap="xs",
                                    children=[
                                        button_subtle("Hủy", id="ds-create-cancel-btn", size="xs"),
                                        button_primary(
                                            "Tạo bảng Dataset",
                                            id="ds-create-submit-btn",
                                            icon="lucide:check",
                                            size="xs",
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    ],
                ),
            ),
            # Modal xác nhận Hoàn tác đợt nạp APPEND
            modal_confirm(
                id="ds-rollback-modal",
                title="Xác nhận hoàn tác đợt nạp",
                description=(
                    "Hệ thống sẽ xóa toàn bộ các bản ghi thuộc đợt nạp APPEND đã chọn khỏi bảng Dataset vật lý, "
                    "giữ nguyên dữ liệu của các đợt nạp khác và ghi nhật ký kiểm toán RECON_AUDIT_LOG."
                ),
                confirm_label="Xác nhận hoàn tác",
                cancel_label="Đóng",
                danger=True,
                opened=False,
            ),
            # Nút ẩn phục vụ retry từ error_state mà không vi phạm callback ID tĩnh
            html.Button(id="ds-retry-btn", n_clicks=0, className="ds-hidden"),
        ],
    )


# ─── Dash Callbacks ──────────────────────────────────────────────────────────


@callback(
    Output("ds-selected-id", "data", allow_duplicate=True),
    Input({"type": "ds-item-btn", "id": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def handle_select_dataset_item(clicks: list[int | None]) -> Any:
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered or not any(clicks or []):
        return dash.no_update
    trig = ctx_dash.triggered_id
    if isinstance(trig, dict) and trig.get("id") is not None:
        return int(trig["id"])
    return dash.no_update


@callback(
    Output("ds-master-list", "children"),
    Output("ds-detail-header", "children"),
    Output("ds-schema-table-slot", "children"),
    Output("ds-sample-table-slot", "children"),
    Output("ds-batches-table-slot", "children"),
    Output("ds-ingest-write-mode", "value"),
    Output("ds-add-col-submit-btn", "disabled"),
    Input("ds-selected-id", "data"),
    Input("ds-search-input", "value"),
    Input("ds-reload-btn", "n_clicks"),
    Input("ds-retry-btn", "n_clicks"),
    Input("ds-sample-refresh-btn", "n_clicks"),
    Input("ds-batches-refresh-btn", "n_clicks"),
    Input("ds-refresh-seq", "data"),
    prevent_initial_call=True,
)
def refresh_dataset_workspace(
    selected_id: int | None,
    search_q: str | None,
    _reload_clicks: int | None,
    _retry_clicks: int | None,
    _sample_clicks: int | None,
    _batch_clicks: int | None,
    _seq: int | None,
) -> tuple[Any, Any, Any, Any, Any, Any, bool]:
    ctx = get_current_ctx()
    if ctx is None:
        return (
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            True,
        )

    can_manage = _can_manage_dataset_schema(ctx)
    has_filter = bool(search_q and search_q.strip())
    list_res = list_datasets(ctx, q=search_q)
    items = list_res.data if (list_res.ok and list_res.data is not None) else []
    list_err = None if list_res.ok else (list_res.message or "Không thể tải danh sách Dataset.")

    eff_id = selected_id
    if eff_id is None and items:
        eff_id = int(items[0]["id"])

    master_ui = render_dataset_master_list(
        items,
        selected_id=eff_id,
        error=list_err,
        has_filter=has_filter,
    )

    if eff_id is None:
        return (
            master_ui,
            render_dataset_detail_header(None),
            render_dataset_columns_table(None),
            render_dataset_sample_table(None),
            render_ingest_batches_table([], can_rollback=can_manage),
            "APPEND",
            True,
        )

    det_res = get_dataset_detail(ctx, int(eff_id))
    if not det_res.ok or not det_res.data:
        err_txt = det_res.message or "Không thể đọc chi tiết Dataset."
        return (
            master_ui,
            render_dataset_detail_header(None),
            render_dataset_columns_table(None, error=err_txt),
            render_dataset_sample_table(None, error=err_txt),
            render_ingest_batches_table(None, can_rollback=can_manage, error=err_txt),
            dash.no_update,
            True,
        )

    detail = det_res.data
    batches_res = list_ingest_batches(ctx, int(eff_id), limit=50)
    batches_data = batches_res.data if (batches_res.ok and batches_res.data is not None) else []
    batches_err = None if batches_res.ok else batches_res.message

    sample_ui = load_sample_tab_ui(ctx, int(eff_id))
    default_mode = str(detail.get("default_write_mode") or "APPEND")

    return (
        master_ui,
        render_dataset_detail_header(detail),
        render_dataset_columns_table(detail),
        sample_ui,
        render_ingest_batches_table(batches_data, can_rollback=can_manage, error=batches_err),
        default_mode,
        not can_manage,
    )


@callback(
    Output("ds-create-cols-store", "data"),
    Output("ds-create-cols-container", "children"),
    Input("ds-create-add-col-row-btn", "n_clicks"),
    Input({"type": "ds-init-col-del", "idx": ALL}, "n_clicks"),
    State({"type": "ds-init-col-name", "idx": ALL}, "value"),
    State({"type": "ds-init-col-label", "idx": ALL}, "value"),
    State({"type": "ds-init-col-type", "idx": ALL}, "value"),
    State({"type": "ds-init-col-req", "idx": ALL}, "checked"),
    State({"type": "ds-init-col-bk", "idx": ALL}, "checked"),
    prevent_initial_call=True,
)
def update_create_modal_columns(
    add_clicks: int | None,
    del_clicks: list[int | None],
    names: list[Any],
    labels: list[Any],
    types: list[Any],
    reqs: list[Any],
    bks: list[Any],
) -> tuple[Any, Any]:
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered:
        return dash.no_update, dash.no_update

    current: list[dict[str, Any]] = []
    for i in range(len(names or [])):
        current.append(
            {
                "col_name": names[i] if i < len(names) else "",
                "label": labels[i] if i < len(labels) else "",
                "data_type": types[i] if i < len(types) else "STRING",
                "is_required": bool(reqs[i]) if i < len(reqs) else False,
                "is_business_key": bool(bks[i]) if i < len(bks) else False,
            }
        )

    trig = ctx_dash.triggered_id
    if trig == "ds-create-add-col-row-btn":
        if not add_clicks:
            return dash.no_update, dash.no_update
        current.append(
            {
                "col_name": "",
                "label": "",
                "data_type": "STRING",
                "is_required": False,
                "is_business_key": False,
            }
        )
    elif isinstance(trig, dict) and trig.get("type") == "ds-init-col-del":
        idx = int(trig.get("idx", -1))
        if not del_clicks or idx < 0 or idx >= len(del_clicks) or not del_clicks[idx]:
            return dash.no_update, dash.no_update
        if len(current) > 1 and 0 <= idx < len(current):
            current.pop(idx)
    else:
        return dash.no_update, dash.no_update

    return current, render_create_modal_col_rows(current)


@callback(
    Output("ds-create-modal", "opened"),
    Output("ds-create-alert", "children"),
    Output("ds-selected-id", "data", allow_duplicate=True),
    Output("ds-refresh-seq", "data", allow_duplicate=True),
    Output("ds-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ds-open-create-btn", "n_clicks"),
    Input("ds-create-cancel-btn", "n_clicks"),
    Input("ds-create-submit-btn", "n_clicks"),
    State("ds-create-code", "value"),
    State("ds-create-name", "value"),
    State("ds-create-write-mode", "value"),
    State("ds-create-partition-col", "value"),
    State("ds-create-org-col", "value"),
    State("ds-create-bks-input", "value"),
    State("ds-create-desc", "value"),
    State({"type": "ds-init-col-name", "idx": ALL}, "value"),
    State({"type": "ds-init-col-label", "idx": ALL}, "value"),
    State({"type": "ds-init-col-type", "idx": ALL}, "value"),
    State({"type": "ds-init-col-req", "idx": ALL}, "checked"),
    State({"type": "ds-init-col-bk", "idx": ALL}, "checked"),
    State("ds-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_create_dataset_modal(
    open_clicks: int | None,
    cancel_clicks: int | None,
    submit_clicks: int | None,
    code: str | None,
    name: str | None,
    write_mode: str | None,
    partition_col: str | None,
    org_col: str | None,
    bks_csv: str | None,
    desc: str | None,
    col_names: list[Any],
    col_labels: list[Any],
    col_types: list[Any],
    col_reqs: list[Any],
    col_bks: list[Any],
    seq: int | None,
) -> tuple[Any, Any, Any, Any, Any]:
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered:
        return dash.no_update, dash.no_update, dash.no_update, dash.no_update, dash.no_update

    trig_id = ctx_dash.triggered_id
    if trig_id == "ds-open-create-btn":
        if not open_clicks:
            return dash.no_update, dash.no_update, dash.no_update, dash.no_update, dash.no_update
        return True, None, dash.no_update, dash.no_update, dash.no_update

    if trig_id == "ds-create-cancel-btn":
        if not cancel_clicks:
            return dash.no_update, dash.no_update, dash.no_update, dash.no_update, dash.no_update
        return False, None, dash.no_update, dash.no_update, dash.no_update

    if trig_id == "ds-create-submit-btn" and submit_clicks:
        ctx = get_current_ctx()
        new_id, err, created = submit_create_dataset_form(
            ctx,
            code=code,
            name=name,
            default_write_mode=write_mode,
            partition_col=partition_col,
            org_col=org_col,
            description=desc,
            col_names=col_names,
            col_labels=col_labels,
            col_types=col_types,
            col_reqs=col_reqs,
            col_bks=col_bks,
            explicit_bks_csv=bks_csv,
        )
        if err or new_id is None:
            return True, alert_box(err or "Lỗi tạo Dataset.", tone="crit"), dash.no_update, dash.no_update, dash.no_update
        tbl_name = created.get("table_name") if created else ""
        return (
            False,
            None,
            new_id,
            int(seq or 0) + 1,
            [toast_success(f"Đã tạo bảng {tbl_name} và đồng bộ nguồn Report Studio.", title="Tạo Dataset thành công")],
        )

    return dash.no_update, dash.no_update, dash.no_update, dash.no_update, dash.no_update


@callback(
    Output("ds-add-col-name", "value"),
    Output("ds-add-col-label", "value"),
    Output("ds-refresh-seq", "data", allow_duplicate=True),
    Output("ds-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ds-add-col-submit-btn", "n_clicks"),
    State("ds-selected-id", "data"),
    State("ds-add-col-name", "value"),
    State("ds-add-col-label", "value"),
    State("ds-add-col-type", "value"),
    State("ds-add-col-req", "checked"),
    State("ds-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_add_dataset_column(
    n_clicks: int | None,
    dataset_id: int | None,
    col_name: str | None,
    label: str | None,
    data_type: str | None,
    is_req: bool | None,
    seq: int | None,
) -> tuple[Any, Any, Any, Any]:
    if not n_clicks:
        return dash.no_update, dash.no_update, dash.no_update, dash.no_update
    ctx = get_current_ctx()
    ok, err = submit_add_column_form(
        ctx,
        dataset_id=dataset_id,
        col_name=col_name,
        label=label,
        data_type=data_type,
        is_required=bool(is_req),
    )
    if not ok:
        return dash.no_update, dash.no_update, dash.no_update, [toast_error(err or "Lỗi thêm cột.")]
    return "", "", int(seq or 0) + 1, [toast_success(f"Đã bổ sung cột {str(col_name or '').strip().upper()}.", title="Cập nhật cấu trúc")]


@callback(
    Output("ds-refresh-seq", "data", allow_duplicate=True),
    Output("ds-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ds-sync-source-btn", "n_clicks"),
    State("ds-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_sync_report_studio_source(n_clicks: int | None, seq: int | None) -> tuple[Any, Any]:
    if not n_clicks:
        return dash.no_update, dash.no_update
    ctx = get_current_ctx()
    if ctx is None:
        return dash.no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]
    res = ensure_internal_dataset_source(ctx)
    if not res.ok or not res.data:
        return dash.no_update, [toast_error(res.message or "Không thể đồng bộ Data Source nội bộ.")]
    return (
        int(seq or 0) + 1,
        [
            toast_success(
                f"Nguồn {res.data.get('name')} đã sẵn sàng trên Semantic Model & Report Studio.",
                title="Đã đồng bộ nguồn",
            )
        ],
    )


@callback(
    Output("ds-upload-filename-label", "children"),
    Input("ds-upload-file", "filename"),
    prevent_initial_call=True,
)
def update_upload_filename_label(filename: str | None) -> str:
    if filename:
        return f"Đã chọn file: {filename} (bấm Xem trước 50 dòng hoặc Xác nhận nạp)"
    return "Kéo thả hoặc bấm để chọn file dữ liệu (.xlsx, .csv · tối đa 50 MB)"


@callback(
    Output("ds-preview-result-slot", "children"),
    Output("ds-refresh-seq", "data", allow_duplicate=True),
    Output("ds-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ds-preview-btn", "n_clicks"),
    Input("ds-ingest-btn", "n_clicks"),
    Input("ds-upload-file", "contents"),
    State("ds-selected-id", "data"),
    State("ds-upload-file", "filename"),
    State("ds-ingest-write-mode", "value"),
    State("ds-ingest-dedup-policy", "value"),
    State("ds-ingest-range-from", "value"),
    State("ds-ingest-range-to", "value"),
    State("ds-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_preview_or_ingest_upload(
    preview_clicks: int | None,
    ingest_clicks: int | None,
    contents: str | None,
    dataset_id: int | None,
    filename: str | None,
    write_mode: str | None,
    dedup_policy: str | None,
    range_from: str | None,
    range_to: str | None,
    seq: int | None,
) -> tuple[Any, Any, Any]:
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered:
        return dash.no_update, dash.no_update, dash.no_update

    trig_id = ctx_dash.triggered_id
    ctx = get_current_ctx()

    # Tự động xem trước ngay khi người dùng chọn file hoặc khi bấm nút Xem trước 50 dòng
    if trig_id in ("ds-upload-file", "ds-preview-btn"):
        if trig_id == "ds-preview-btn" and not preview_clicks:
            return dash.no_update, dash.no_update, dash.no_update
        if not contents or not filename:
            if trig_id == "ds-preview-btn":
                return render_ingest_preview_box(error="Vui lòng chọn file .xlsx hoặc .csv trước."), dash.no_update, dash.no_update
            return dash.no_update, dash.no_update, dash.no_update
        preview_ui, err = run_preview_from_upload(ctx, dataset_id, filename, contents)
        if err:
            return preview_ui, dash.no_update, [toast_error(err, title="Lỗi xem trước")]
        return preview_ui, dash.no_update, [toast_success(f"Đã phân tích xem trước file {filename}.", title="Xem trước dữ liệu")]

    if trig_id == "ds-ingest-btn" and ingest_clicks:
        res_data, err = run_ingest_from_upload(
            ctx,
            dataset_id,
            filename,
            contents,
            write_mode=write_mode,
            dedup_policy=str(dedup_policy or "LAST_WINS"),
            range_from=range_from,
            range_to=range_to,
        )
        if err or res_data is None:
            return (
                render_ingest_preview_box(error=err or "Nạp dữ liệu thất bại."),
                dash.no_update,
                [toast_error(err or "Nạp dữ liệu thất bại.", title="Lỗi nạp dữ liệu")],
            )
        return (
            render_ingest_preview_box(ingest_result=res_data),
            int(seq or 0) + 1,
            [toast_success(f"Đã nạp file {filename} theo chế độ {write_mode}.", title="Nạp dữ liệu hoàn tất")],
        )

    return dash.no_update, dash.no_update, dash.no_update


@callback(
    Output("ds-rollback-modal", "opened"),
    Output("ds-rollback-target-store", "data"),
    Output("ds-refresh-seq", "data", allow_duplicate=True),
    Output("ds-toast-slot", "sendNotifications", allow_duplicate=True),
    Input({"type": "ds-rollback-btn", "id": ALL}, "n_clicks"),
    Input("ds-rollback-modal-confirm", "n_clicks"),
    Input("ds-rollback-modal-cancel", "n_clicks"),
    State("ds-rollback-target-store", "data"),
    State("ds-selected-id", "data"),
    State("ds-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_batch_rollback_modal(
    rb_clicks: list[int | None],
    confirm_clicks: int | None,
    cancel_clicks: int | None,
    target_batch_id: int | None,
    dataset_id: int | None,
    seq: int | None,
) -> tuple[Any, Any, Any, Any]:
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered:
        return dash.no_update, dash.no_update, dash.no_update, dash.no_update

    trig = ctx_dash.triggered_id
    trig_val = ctx_dash.triggered[0].get("value")
    if not trig_val:
        return dash.no_update, dash.no_update, dash.no_update, dash.no_update

    if isinstance(trig, dict) and trig.get("type") == "ds-rollback-btn":
        bid = int(trig["id"])
        return True, bid, dash.no_update, dash.no_update

    if trig == "ds-rollback-modal-cancel":
        return False, None, dash.no_update, dash.no_update

    if trig == "ds-rollback-modal-confirm" and confirm_clicks:
        ctx = get_current_ctx()
        ok, msg = execute_batch_rollback(ctx, target_batch_id, dataset_id)
        if not ok:
            return False, None, dash.no_update, [toast_error(msg, title="Không thể hoàn tác")]
        return False, None, int(seq or 0) + 1, [toast_success(msg, title="Hoàn tác thành công")]

    return dash.no_update, dash.no_update, dash.no_update, dash.no_update
