"""Pydantic v2 schemas & Default Document Type Registry cho OCR Document Studio (Task 128).

Định nghĩa hợp đồng dữ liệu dùng chung giữa Engine (parsers, RapidOCR, Prompt Engine,
Multi-LLM, Decimal Validator), Service/Repo, Worker và Giao diện Dash.
Mọi số lượng/đơn giá/thuế/tiền dùng ``Decimal`` (không dùng ``float``).
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,59}$")

OcrProviderType = Literal["OFFLINE_RULE", "OPENAI_COMPATIBLE", "GEMINI", "ANTHROPIC", "OLLAMA_LOCAL"]
OcrExecMode = Literal["TEXT_ONLY", "VISION"]
ThinkingLevel = Literal["auto", "off", "low", "medium", "high"]
VALID_THINKING_LEVELS: tuple[str, ...] = ("auto", "off", "low", "medium", "high")
MAX_FALLBACK_MODELS = 10
_FALLBACK_SPLIT_RE = re.compile(r"[,;\n\r]+")


def normalize_fallback_models(
    raw: Any,
    *,
    primary_model: str | None = None,
    max_items: int = MAX_FALLBACK_MODELS,
) -> list[str]:
    """Chuẩn hóa danh sách model fallback (giữ thứ tự ưu tiên, bỏ rỗng/trùng và tối đa max_items)."""
    if raw is None:
        return []
    tokens: list[str] = []
    if isinstance(raw, str):
        tokens = _FALLBACK_SPLIT_RE.split(raw)
    elif isinstance(raw, (list, tuple, set)):
        for item in raw:
            if isinstance(item, str):
                tokens.extend(_FALLBACK_SPLIT_RE.split(item))
            elif item is not None:
                tokens.append(str(item))
    else:
        return []

    primary_norm = (primary_model or "").strip().casefold()
    seen: set[str] = set()
    cleaned: list[str] = []
    for tok in tokens:
        val = tok.strip()[:120]
        if not val:
            continue
        key = val.casefold()
        if primary_norm and key == primary_norm:
            continue
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(val)
        if len(cleaned) >= max(1, int(max_items)):
            break
    return cleaned


def normalize_thinking_level(raw: Any, *, default: ThinkingLevel = "auto") -> ThinkingLevel:
    """Chuẩn hóa mức suy luận (Thinking Level) về tập hợp lệ auto/off/low/medium/high."""
    if raw is None:
        return default
    if isinstance(raw, bool):
        return "medium" if raw else "off"
    val = str(raw).strip().lower()
    if val in {"off", "none", "disabled", "false", "0", "tat"}:
        return "off"
    if val in {"low", "minimal", "thap"}:
        return "low"
    if val in {"medium", "med", "true", "1", "trung_binh"}:
        return "medium"
    if val in {"high", "max", "cao"}:
        return "high"
    if val in {"auto", "default", "tu_dong"}:
        return "auto"
    return default
OcrSourceKind = Literal["XML", "PDF_TEXT", "PDF_SCAN", "IMAGE", "EXCEL", "DOCX"]
OcrReviewStatus = Literal["PENDING", "AUTO_OK", "NEEDS_REVIEW", "APPROVED", "REJECTED", "FAILED"]
OcrBatchStatus = Literal["QUEUED", "PROCESSING", "DONE", "PARTIAL", "FAILED"]
OcrIngestChannelType = Literal["WATCH_FOLDER", "HTTP_API"]
OcrSourceChannel = Literal["WEB_UI", "WATCH_FOLDER", "HTTP_API"]
OcrDedupMode = Literal["SHA256", "EXTERNAL_REF", "NONE"]

ALLOWED_OCR_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".xml",
        ".pdf",
        ".jpg",
        ".jpeg",
        ".png",
        ".tiff",
        ".tif",
        ".webp",
        ".xlsx",
        ".xls",
        ".csv",
        ".docx",
    }
)


def parse_decimal_opt(value: Any) -> Decimal | None:
    """Chuyển chuỗi/số (hỗ trợ định dạng VN/EN) sang Decimal, trả None nếu rỗng."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(str(value))
    raw = str(value).strip()
    if not raw or raw in {"-", "—", "N/A", "null", "None"}:
        return None
    cleaned = raw.replace(" ", "").replace("\u00a0", "").replace("%", "")
    # Bỏ ký hiệu tiền tệ phổ biến
    for sym in ("₫", "VND", "USD", "$", "€"):
        cleaned = cleaned.replace(sym, "")
    # Xử lý dấu phân tách hàng nghìn vs thập phân
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            # 1.234.567,89 -> 1234567.89
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            # 1,234,567.89 -> 1234567.89
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2):
            cleaned = parts[0] + "." + parts[1]
        else:
            cleaned = cleaned.replace(",", "")
    elif cleaned.count(".") > 1:
        # 1.234.567 -> 1234567
        cleaned = cleaned.replace(".", "")
    try:
        return Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"Giá trị số không hợp lệ: {value!r}") from exc


# --- Schema Field & Validation Rule Specs --------------------------------


class OcrFieldSpec(BaseModel):
    """Định nghĩa 1 trường trong Header hoặc Line schema của loại chứng từ."""

    model_config = ConfigDict(extra="allow")

    name: str = Field(..., min_length=1, max_length=60)
    label: str = Field(..., min_length=1, max_length=120)
    data_type: Literal["string", "decimal", "date", "integer", "boolean"] = "string"
    required: bool = False
    description: str = ""
    aliases: list[str] = Field(default_factory=list)


class OcrValidationRules(BaseModel):
    """Quy tắc hậu kiểm toán học & nghiệp vụ (Decimal) theo loại chứng từ."""

    model_config = ConfigDict(extra="allow")

    check_line_math: bool = True
    check_subtotal_sum: bool = True
    check_grand_total: bool = True
    check_qty_sum: bool = False
    check_tax_code_format: bool = False
    tolerance: Decimal = Decimal("1")
    required_header_fields: list[str] = Field(default_factory=list)
    required_line_fields: list[str] = Field(default_factory=list)

    @field_validator("tolerance", mode="before")
    @classmethod
    def _coerce_tolerance(cls, v: Any) -> Decimal:
        parsed = parse_decimal_opt(v)
        return parsed if parsed is not None and parsed >= Decimal("0") else Decimal("1")


class OllamaExtensionConfig(BaseModel):
    """Cấu hình mở rộng chuẩn bị sẵn cho Ollama Local (Task 129)."""

    model_config = ConfigDict(extra="allow")

    primary_text_model: str = "qwen2.5:7b"
    lightweight_text_model: str = "qwen2.5:3b"
    vision_fallback_model: str = "qwen2.5vl:7b"
    strategy: Literal["text_layout_primary", "vision_first"] = "text_layout_primary"
    local_privacy_mode: bool = True
    temperature: Decimal = Decimal("0")
    num_ctx: int = Field(default=8192, ge=2048, le=65536)
    keep_alive: str = "10m"
    max_self_correction_rounds: int = Field(default=1, ge=0, le=2)

    @field_validator("temperature", mode="before")
    @classmethod
    def _coerce_temp(cls, v: Any) -> Decimal:
        parsed = parse_decimal_opt(v)
        return parsed if parsed is not None else Decimal("0")


# --- CRUD DTOs -----------------------------------------------------------


class OcrDocTypeCreateDTO(BaseModel):
    code: str = Field(..., min_length=2, max_length=60)
    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    header_schema: list[OcrFieldSpec] = Field(default_factory=list)
    line_schema: list[OcrFieldSpec] = Field(default_factory=list)
    validation_rules: OcrValidationRules = Field(default_factory=OcrValidationRules)
    prompt_addendum: str | None = None
    ollama_extension: OllamaExtensionConfig = Field(default_factory=OllamaExtensionConfig)
    target_dataset_id: int | None = None
    is_active: bool = True

    @field_validator("code")
    @classmethod
    def _validate_code(cls, v: str) -> str:
        code = v.strip().upper()
        if not _CODE_RE.match(code):
            raise ValueError("Mã loại chứng từ chỉ gồm chữ in hoa, số và dấu gạch dưới (2–60 ký tự).")
        return code


class OcrDocTypeUpdateDTO(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    header_schema: list[OcrFieldSpec] | None = None
    line_schema: list[OcrFieldSpec] | None = None
    validation_rules: OcrValidationRules | None = None
    prompt_addendum: str | None = None
    ollama_extension: OllamaExtensionConfig | None = None
    target_dataset_id: int | None = None
    is_active: bool | None = None
    row_version: int | None = None


class OcrProviderCreateDTO(BaseModel):
    code: str = Field(..., min_length=2, max_length=60)
    name: str = Field(..., min_length=1, max_length=200)
    provider_type: OcrProviderType = "OPENAI_COMPATIBLE"
    base_url: str | None = Field(default=None, max_length=1000)
    model_name: str | None = Field(default=None, max_length=120)
    exec_mode: OcrExecMode = "TEXT_ONLY"
    api_key: str | None = Field(default=None, max_length=2000)
    headers: dict[str, str] | None = None
    timeout_sec: int = Field(default=60, ge=5, le=1800)
    priority: int = Field(default=10, ge=1, le=1000)
    fallback_provider_id: int | None = None
    allow_private_net: bool = False
    thinking_level: ThinkingLevel = "auto"
    enable_sql_reviewer: bool = False
    fallback_models: list[str] = Field(default_factory=list)
    extra_config: dict[str, Any] = Field(default_factory=dict)
    is_default: bool = False
    is_active: bool = True

    @field_validator("fallback_models", mode="before")
    @classmethod
    def _validate_fallback_models_create(cls, v: Any) -> list[str]:
        return normalize_fallback_models(v)

    @field_validator("thinking_level", mode="before")
    @classmethod
    def _validate_thinking_level_create(cls, v: Any) -> ThinkingLevel:
        return normalize_thinking_level(v, default="auto")

    @field_validator("code")
    @classmethod
    def _validate_code(cls, v: str) -> str:
        code = v.strip().upper()
        if not _CODE_RE.match(code):
            raise ValueError("Mã Provider chỉ gồm chữ in hoa, số và dấu gạch dưới (2–60 ký tự).")
        return code


class OcrProviderUpdateDTO(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    provider_type: OcrProviderType | None = None
    base_url: str | None = Field(default=None, max_length=1000)
    model_name: str | None = Field(default=None, max_length=120)
    exec_mode: OcrExecMode | None = None
    api_key: str | None = Field(default=None, max_length=2000)
    headers: dict[str, str] | None = None
    timeout_sec: int | None = Field(default=None, ge=5, le=1800)
    priority: int | None = Field(default=None, ge=1, le=1000)
    fallback_provider_id: int | None = None
    allow_private_net: bool | None = None
    thinking_level: ThinkingLevel | None = None
    enable_sql_reviewer: bool | None = None
    fallback_models: list[str] | None = None
    extra_config: dict[str, Any] | None = None

    @field_validator("fallback_models", mode="before")
    @classmethod
    def _validate_fallback_models_update(cls, v: Any) -> list[str] | None:
        if v is None:
            return None
        return normalize_fallback_models(v)

    @field_validator("thinking_level", mode="before")
    @classmethod
    def _validate_thinking_level_update(cls, v: Any) -> ThinkingLevel | None:
        if v is None:
            return None
        return normalize_thinking_level(v, default="auto")
    is_default: bool | None = None
    is_active: bool | None = None
    row_version: int | None = None


class OcrPartnerHintDTO(BaseModel):
    doc_type_code: str = Field(..., min_length=2, max_length=60)
    partner_key: str = Field(..., min_length=1, max_length=120)
    partner_name: str | None = Field(default=None, max_length=200)
    hint_text: str = Field(..., min_length=1, max_length=4000)
    few_shot_json: dict[str, Any] | list[dict[str, Any]] | None = None
    is_active: bool = True

    @field_validator("doc_type_code")
    @classmethod
    def _upper_doc_type(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("partner_key")
    @classmethod
    def _strip_partner(cls, v: str) -> str:
        return v.strip()


class OcrLineDTO(BaseModel):
    """Một dòng hàng hóa của chứng từ đã trích xuất (mọi số dùng Decimal)."""

    model_config = ConfigDict(extra="allow")

    line_no: int = Field(default=1, ge=1)
    item_code: str | None = None
    item_name: str | None = None
    unit: str | None = None
    qty: Decimal | None = None
    unit_price: Decimal | None = None
    discount: Decimal | None = Decimal("0")
    tax_rate: Decimal | None = None
    line_amount: Decimal | None = None
    extra: dict[str, Any] = Field(default_factory=dict)
    confidence_score: Decimal | None = None
    needs_review: bool = False

    @field_validator("qty", "unit_price", "discount", "tax_rate", "line_amount", "confidence_score", mode="before")
    @classmethod
    def _coerce_dec(cls, v: Any) -> Decimal | None:
        return parse_decimal_opt(v)


class OcrExtractionResult(BaseModel):
    """Kết quả trích xuất chuẩn hóa từ Parser / Rule Extractor / LLM."""

    doc_type_code: str
    header: dict[str, Any] = Field(default_factory=dict)
    lines: list[OcrLineDTO] = Field(default_factory=list)
    confidence_score: Decimal = Decimal("0.85")
    extraction_method: str = "OFFLINE_RULE"
    warnings: list[str] = Field(default_factory=list)

    @field_validator("confidence_score", mode="before")
    @classmethod
    def _coerce_conf(cls, v: Any) -> Decimal:
        parsed = parse_decimal_opt(v)
        return parsed if parsed is not None else Decimal("0.85")


class OcrDocReviewUpdateDTO(BaseModel):
    """Payload lưu chỉnh sửa & duyệt chứng từ trên màn Side-by-Side."""

    doc_type_code: str | None = None
    header: dict[str, Any] = Field(default_factory=dict)
    lines: list[OcrLineDTO] = Field(default_factory=list)
    review_status: Literal["AUTO_OK", "NEEDS_REVIEW", "APPROVED", "REJECTED"] | None = None
    review_note: str | None = Field(default=None, max_length=1000)
    row_version: int = Field(..., ge=1)


def _normalize_watch_subpath(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip().replace("\\", "/")
    if not cleaned:
        return None
    if cleaned.startswith("/") or ":" in cleaned:
        raise ValueError("Đường dẫn con thư mục theo dõi phải là đường dẫn tương đối bên trong thư mục gốc.")
    parts = [p for p in cleaned.split("/") if p]
    if not parts or any(p in {".", ".."} for p in parts):
        raise ValueError("Đường dẫn con thư mục theo dõi không được chứa '.' hoặc '..'.")
    if any(p.lower() in {"processed", "failed"} for p in parts):
        raise ValueError("Đường dẫn con không được trùng với thư mục lưu trữ quy ước 'processed' hoặc 'failed'.")
    return "/".join(parts)


def _normalize_allowed_exts(exts: list[str] | None) -> list[str] | None:
    if exts is None:
        return None
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw_ext in exts:
        tok = str(raw_ext or "").strip().lower()
        if not tok:
            continue
        if not tok.startswith("."):
            tok = f".{tok}"
        if tok not in ALLOWED_OCR_EXTENSIONS:
            raise ValueError(f"Đuôi tệp '{tok}' không thuộc danh sách định dạng OCR hỗ trợ.")
        if tok not in seen:
            seen.add(tok)
            cleaned.append(tok)
    return cleaned or None


class OcrIngestChannelCreateDTO(BaseModel):
    """DTO tạo mới kênh nạp chứng từ tự động (WATCH_FOLDER hoặc HTTP_API)."""

    code: str = Field(..., min_length=2, max_length=60)
    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    channel_type: OcrIngestChannelType = "WATCH_FOLDER"
    doc_type_code: str = Field(default="AUTO", min_length=2, max_length=60)
    provider_id: int | None = None
    watch_subpath: str | None = Field(default=None, max_length=300)
    poll_interval_sec: int = Field(default=30, ge=5, le=86400)
    allowed_exts: list[str] | None = None
    max_file_mb: int = Field(default=25, ge=1, le=100)
    dedup_mode: OcrDedupMode = "SHA256"
    is_active: bool = True

    @field_validator("code")
    @classmethod
    def _validate_channel_code(cls, v: str) -> str:
        code = v.strip().upper()
        if not _CODE_RE.match(code):
            raise ValueError("Mã kênh nạp chỉ gồm chữ in hoa, số và dấu gạch dưới (2–60 ký tự).")
        return code

    @field_validator("doc_type_code")
    @classmethod
    def _validate_doc_type(cls, v: str) -> str:
        cleaned = v.strip().upper()
        if cleaned != "AUTO" and not _CODE_RE.match(cleaned):
            raise ValueError("Mã loại chứng từ phải là AUTO hoặc mã loại chứng từ hợp lệ.")
        return cleaned

    @field_validator("watch_subpath")
    @classmethod
    def _validate_subpath(cls, v: str | None) -> str | None:
        return _normalize_watch_subpath(v)

    @field_validator("allowed_exts")
    @classmethod
    def _validate_exts(cls, v: list[str] | None) -> list[str] | None:
        return _normalize_allowed_exts(v)


class OcrIngestChannelUpdateDTO(BaseModel):
    """DTO cập nhật kênh nạp chứng từ tự động (hỗ trợ optimistic locking ROW_VERSION)."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    channel_type: OcrIngestChannelType | None = None
    doc_type_code: str | None = Field(default=None, min_length=2, max_length=60)
    provider_id: int | None = None
    watch_subpath: str | None = Field(default=None, max_length=300)
    poll_interval_sec: int | None = Field(default=None, ge=5, le=86400)
    allowed_exts: list[str] | None = None
    max_file_mb: int | None = Field(default=None, ge=1, le=100)
    dedup_mode: OcrDedupMode | None = None
    is_active: bool | None = None
    row_version: int | None = Field(default=None, ge=1)

    @field_validator("doc_type_code")
    @classmethod
    def _validate_doc_type(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip().upper()
        if cleaned != "AUTO" and not _CODE_RE.match(cleaned):
            raise ValueError("Mã loại chứng từ phải là AUTO hoặc mã loại chứng từ hợp lệ.")
        return cleaned

    @field_validator("watch_subpath")
    @classmethod
    def _validate_subpath(cls, v: str | None) -> str | None:
        return _normalize_watch_subpath(v)

    @field_validator("allowed_exts")
    @classmethod
    def _validate_exts(cls, v: list[str] | None) -> list[str] | None:
        return _normalize_allowed_exts(v)


# --- Seed 4 loại chứng từ mặc định (INVOICE, PO, SO, DO) -----------------

_COMMON_LINE_FIELDS: list[dict[str, Any]] = [
    {"name": "item_code", "label": "Mã hàng", "data_type": "string", "required": False, "aliases": ["ma hang", "sku", "part no", "item code"]},
    {"name": "item_name", "label": "Tên hàng hóa / dịch vụ", "data_type": "string", "required": True, "aliases": ["ten hang", "description", "dien giai", "san pham"]},
    {"name": "unit", "label": "Đơn vị tính", "data_type": "string", "required": False, "aliases": ["dvt", "uom", "don vi"]},
    {"name": "qty", "label": "Số lượng", "data_type": "decimal", "required": True, "aliases": ["sl", "quantity", "so luong"]},
    {"name": "unit_price", "label": "Đơn giá", "data_type": "decimal", "required": False, "aliases": ["don gia", "price", "unit price"]},
    {"name": "discount", "label": "Chiết khấu", "data_type": "decimal", "required": False, "aliases": ["chiet khau", "discount", "ck"]},
    {"name": "tax_rate", "label": "Thuế suất (%)", "data_type": "decimal", "required": False, "aliases": ["thue suat", "vat", "tax"]},
    {"name": "line_amount", "label": "Thành tiền", "data_type": "decimal", "required": False, "aliases": ["thanh tien", "amount", "line total"]},
]

DEFAULT_OCR_DOC_TYPES: list[dict[str, Any]] = [
    {
        "code": "INVOICE",
        "name": "Hóa đơn GTGT / Thương mại",
        "description": "Hóa đơn điện tử TT78/TT32, PDF text/scan, ảnh chụp hoặc bảng kê Excel.",
        "header_schema": [
            {"name": "doc_no", "label": "Số hóa đơn", "data_type": "string", "required": True, "aliases": ["so hoa don", "invoice no", "shdon"]},
            {"name": "doc_series", "label": "Ký hiệu hóa đơn", "data_type": "string", "required": False, "aliases": ["ky hieu", "khhdon", "series"]},
            {"name": "doc_date", "label": "Ngày hóa đơn", "data_type": "date", "required": True, "aliases": ["ngay hoa don", "ngay lap", "tdlap", "invoice date"]},
            {"name": "seller_name", "label": "Tên người bán", "data_type": "string", "required": True, "aliases": ["don vi ban hang", "nguoi ban", "seller"]},
            {"name": "seller_tax_code", "label": "MST người bán", "data_type": "string", "required": True, "aliases": ["mst ban", "ma so thue", "seller tax"]},
            {"name": "buyer_name", "label": "Tên người mua", "data_type": "string", "required": False, "aliases": ["don vi mua hang", "khach hang", "buyer"]},
            {"name": "buyer_tax_code", "label": "MST người mua", "data_type": "string", "required": False, "aliases": ["mst mua", "buyer tax"]},
            {"name": "currency", "label": "Loại tiền", "data_type": "string", "required": False, "aliases": ["don vi tien te", "dvtte", "currency"]},
            {"name": "subtotal_amount", "label": "Tiền trước thuế", "data_type": "decimal", "required": True, "aliases": ["cong tien hang", "tgtcthue", "subtotal"]},
            {"name": "tax_amount", "label": "Tiền thuế GTGT", "data_type": "decimal", "required": False, "aliases": ["tien thue gtgt", "tgtthue", "vat amount"]},
            {"name": "total_amount", "label": "Tổng tiền thanh toán", "data_type": "decimal", "required": True, "aliases": ["tong cong tien thanh toan", "tgtttbso", "grand total"]},
            {"name": "po_no", "label": "Số đơn mua hàng tham chiếu", "data_type": "string", "required": False, "aliases": ["so po", "po no", "don dat hang"]},
        ],
        "line_schema": _COMMON_LINE_FIELDS,
        "validation_rules": {
            "check_line_math": True,
            "check_subtotal_sum": True,
            "check_grand_total": True,
            "check_qty_sum": False,
            "check_tax_code_format": True,
            "tolerance": "1",
            "required_header_fields": ["doc_no", "doc_date", "seller_tax_code", "total_amount"],
            "required_line_fields": ["item_name", "qty"],
        },
        "prompt_addendum": (
            "Ưu tiên nhận diện đầy đủ Ký hiệu (doc_series), Số hóa đơn (doc_no), MST người bán/mua 10 hoặc 13 ký tự, "
            "Tiền trước thuế, Tiền thuế GTGT và Tổng tiền thanh toán. Ngày định dạng YYYY-MM-DD."
        ),
        "ollama_extension": OllamaExtensionConfig().model_dump(mode="json"),
        "is_system": "Y",
    },
    {
        "code": "PO",
        "name": "Đơn mua hàng (Purchase Order)",
        "description": "Đơn đặt hàng gửi nhà cung cấp dùng đối soát 3 chiều (PO ↔ DO ↔ Hóa đơn).",
        "header_schema": [
            {"name": "doc_no", "label": "Số PO", "data_type": "string", "required": True, "aliases": ["po no", "so don mua", "purchase order"]},
            {"name": "doc_date", "label": "Ngày lập PO", "data_type": "date", "required": True, "aliases": ["ngay dat hang", "po date", "order date"]},
            {"name": "delivery_date", "label": "Ngày giao dự kiến", "data_type": "date", "required": False, "aliases": ["ngay giao hang", "delivery date", "eta"]},
            {"name": "vendor_code", "label": "Mã nhà cung cấp", "data_type": "string", "required": False, "aliases": ["ma ncc", "vendor code", "supplier code"]},
            {"name": "vendor_name", "label": "Tên nhà cung cấp", "data_type": "string", "required": True, "aliases": ["nha cung cap", "vendor", "supplier"]},
            {"name": "vendor_tax_code", "label": "MST nhà cung cấp", "data_type": "string", "required": False, "aliases": ["mst ncc", "vendor tax"]},
            {"name": "warehouse", "label": "Kho nhận hàng", "data_type": "string", "required": False, "aliases": ["kho nhan", "ship to", "warehouse"]},
            {"name": "currency", "label": "Loại tiền", "data_type": "string", "required": False, "aliases": ["tien te", "currency"]},
            {"name": "subtotal_amount", "label": "Tiền hàng trước thuế", "data_type": "decimal", "required": False, "aliases": ["tong tien hang", "subtotal"]},
            {"name": "tax_amount", "label": "Tiền thuế", "data_type": "decimal", "required": False, "aliases": ["thue vat", "tax"]},
            {"name": "total_amount", "label": "Tổng giá trị PO", "data_type": "decimal", "required": True, "aliases": ["tong cong", "total amount", "grand total"]},
        ],
        "line_schema": _COMMON_LINE_FIELDS,
        "validation_rules": {
            "check_line_math": True,
            "check_subtotal_sum": True,
            "check_grand_total": True,
            "check_qty_sum": False,
            "check_tax_code_format": False,
            "tolerance": "1",
            "required_header_fields": ["doc_no", "doc_date", "vendor_name", "total_amount"],
            "required_line_fields": ["item_name", "qty"],
        },
        "prompt_addendum": (
            "Trích xuất đầy đủ Số PO, Nhà cung cấp, Ngày giao dự kiến, Kho nhận và toàn bộ dòng mặt hàng kèm đơn giá, số lượng, thành tiền."
        ),
        "ollama_extension": OllamaExtensionConfig().model_dump(mode="json"),
        "is_system": "Y",
    },
    {
        "code": "SO",
        "name": "Đơn bán hàng (Sales Order)",
        "description": "Đơn đặt hàng của khách hàng dùng đối soát bán hàng và xuất hóa đơn.",
        "header_schema": [
            {"name": "doc_no", "label": "Số SO", "data_type": "string", "required": True, "aliases": ["so no", "sales order", "so don ban"]},
            {"name": "doc_date", "label": "Ngày đơn hàng", "data_type": "date", "required": True, "aliases": ["ngay don hang", "order date"]},
            {"name": "customer_code", "label": "Mã khách hàng", "data_type": "string", "required": False, "aliases": ["ma kh", "customer code"]},
            {"name": "customer_name", "label": "Tên khách hàng", "data_type": "string", "required": True, "aliases": ["khach hang", "customer", "nguoi mua"]},
            {"name": "customer_tax_code", "label": "MST khách hàng", "data_type": "string", "required": False, "aliases": ["mst kh", "customer tax"]},
            {"name": "po_ref_no", "label": "Số PO khách hàng", "data_type": "string", "required": False, "aliases": ["customer po", "po khach hang"]},
            {"name": "currency", "label": "Loại tiền", "data_type": "string", "required": False, "aliases": ["tien te", "currency"]},
            {"name": "subtotal_amount", "label": "Tiền hàng trước thuế", "data_type": "decimal", "required": False, "aliases": ["tong tien hang", "subtotal"]},
            {"name": "tax_amount", "label": "Tiền thuế", "data_type": "decimal", "required": False, "aliases": ["thue vat", "tax"]},
            {"name": "total_amount", "label": "Tổng giá trị đơn hàng", "data_type": "decimal", "required": True, "aliases": ["tong thanh toan", "total amount"]},
        ],
        "line_schema": _COMMON_LINE_FIELDS,
        "validation_rules": {
            "check_line_math": True,
            "check_subtotal_sum": True,
            "check_grand_total": True,
            "check_qty_sum": False,
            "check_tax_code_format": False,
            "tolerance": "1",
            "required_header_fields": ["doc_no", "doc_date", "customer_name", "total_amount"],
            "required_line_fields": ["item_name", "qty"],
        },
        "prompt_addendum": (
            "Trích xuất Số SO, Khách hàng, PO tham chiếu của khách hàng, và bảng dòng hàng hóa chuẩn hóa số lượng/đơn giá/thành tiền."
        ),
        "ollama_extension": OllamaExtensionConfig().model_dump(mode="json"),
        "is_system": "Y",
    },
    {
        "code": "DO",
        "name": "Phiếu giao hàng / Phiếu kho (DO / GRN)",
        "description": "Biên bản giao nhận, phiếu xuất kho / nhập kho kiểm đếm số lượng thực tế.",
        "header_schema": [
            {"name": "doc_no", "label": "Số phiếu giao / kho", "data_type": "string", "required": True, "aliases": ["so phieu", "do no", "grn no", "delivery note"]},
            {"name": "doc_date", "label": "Ngày giao / nhập kho", "data_type": "date", "required": True, "aliases": ["ngay giao", "ngay nhap", "delivery date"]},
            {"name": "ref_po_so_no", "label": "Số PO / SO tham chiếu", "data_type": "string", "required": False, "aliases": ["so po", "so so", "ref no", "don hang"]},
            {"name": "partner_name", "label": "Đơn vị giao / nhận", "data_type": "string", "required": True, "aliases": ["don vi giao", "don vi nhan", "khach hang", "nha cung cap"]},
            {"name": "warehouse", "label": "Kho xuất / nhập", "data_type": "string", "required": False, "aliases": ["kho", "warehouse", "dia diem giao"]},
            {"name": "vehicle_no", "label": "Biển số xe / Vận đơn", "data_type": "string", "required": False, "aliases": ["bien so xe", "so van don", "bol"]},
            {"name": "total_qty", "label": "Tổng số lượng", "data_type": "decimal", "required": False, "aliases": ["tong so luong", "total qty"]},
        ],
        "line_schema": [
            *_COMMON_LINE_FIELDS[:4],
            {"name": "lot_no", "label": "Số lô", "data_type": "string", "required": False, "aliases": ["so lo", "lot", "batch no"]},
            {"name": "expiry_date", "label": "Hạn sử dụng", "data_type": "date", "required": False, "aliases": ["hsd", "han su dung", "exp"]},
        ],
        "validation_rules": {
            "check_line_math": False,
            "check_subtotal_sum": False,
            "check_grand_total": False,
            "check_qty_sum": True,
            "check_tax_code_format": False,
            "tolerance": "0.001",
            "required_header_fields": ["doc_no", "doc_date", "partner_name"],
            "required_line_fields": ["item_name", "qty"],
        },
        "prompt_addendum": (
            "Tập trung độ chính xác vào Số phiếu, Số PO/SO tham chiếu, Kho, Mã hàng, Tên hàng, ĐVT, Số lượng thực giao/nhận và Số lô (nếu có)."
        ),
        "ollama_extension": OllamaExtensionConfig().model_dump(mode="json"),
        "is_system": "Y",
    },
]
