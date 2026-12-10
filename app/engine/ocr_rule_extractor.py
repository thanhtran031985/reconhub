"""Bộ trích xuất Offline theo quy tắc & biểu thức chính quy cho OCR Document Studio (Task 128).

Nhận diện tự động loại chứng từ (INVOICE, PO, SO, DO) và trích xuất Header + Bảng
hàng hóa theo schema của 4 loại mặc định lẫn loại chứng từ tùy chỉnh do người dùng định nghĩa.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from decimal import Decimal
from typing import Any

from app.schemas.ocr import (
    DEFAULT_OCR_DOC_TYPES,
    OcrExtractionResult,
    OcrFieldSpec,
    OcrLineDTO,
    parse_decimal_opt,
)

_DEFAULT_SPECS_BY_CODE: dict[str, dict[str, Any]] = {
    str(spec["code"]).upper(): spec for spec in DEFAULT_OCR_DOC_TYPES
}

_DOC_TYPE_KEYWORDS: dict[str, tuple[tuple[str, int], ...]] = {
    "DO": (
        ("phieu giao hang", 6),
        ("bien ban giao nhan", 6),
        ("phieu xuat kho", 6),
        ("phieu nhap kho", 6),
        ("delivery order", 6),
        ("delivery note", 6),
        ("goods receipt", 6),
        ("packing list", 5),
        ("so phieu giao", 4),
        ("do no", 4),
        ("grn no", 4),
        ("bien so xe", 2),
        ("tong so luong", 2),
    ),
    "PO": (
        ("don mua hang", 6),
        ("don dat hang", 5),
        ("purchase order", 6),
        ("so po", 4),
        ("po no", 4),
        ("ngay lap po", 4),
        ("nha cung cap", 2),
        ("vendor", 2),
        ("kho nhan", 2),
    ),
    "SO": (
        ("don ban hang", 6),
        ("sales order", 6),
        ("so don ban", 5),
        ("so so", 4),
        ("so no", 4),
        ("po khach hang", 3),
        ("customer po", 3),
    ),
    "INVOICE": (
        ("hoa don gia tri gia tang", 6),
        ("hoa don gtgt", 6),
        ("hoa don dien tu", 6),
        ("hoa don ban hang", 5),
        ("hoa don thuong mai", 5),
        ("tax invoice", 6),
        ("vat invoice", 6),
        ("commercial invoice", 6),
        ("so hoa don", 4),
        ("invoice no", 4),
        ("ky hieu hoa don", 3),
        ("tien thue gtgt", 3),
        ("mst nguoi ban", 3),
    ),
}

_STANDARD_LINE_FIELDS: frozenset[str] = frozenset(
    {"item_code", "item_name", "unit", "qty", "unit_price", "discount", "tax_rate", "line_amount"}
)

_BASE_LINE_ALIASES: dict[str, tuple[str, ...]] = {
    "stt": ("stt", "no", "no.", "line", "line no"),
    "item_code": ("ma hang", "ma sp", "ma hh", "sku", "part no", "item code", "code"),
    "item_name": ("ten hang hoa", "ten hang", "dien giai", "san pham", "hang hoa", "description", "item name", "dich vu"),
    "unit": ("don vi tinh", "dvt", "don vi", "uom", "unit"),
    "qty": ("so luong", "sl", "qty", "quantity"),
    "unit_price": ("don gia", "unit price", "price", "gia don vi"),
    "discount": ("chiet khau", "discount", "ck"),
    "tax_rate": ("thue suat", "vat %", "vat", "tax rate", "tax"),
    "line_amount": ("thanh tien", "line amount", "line total", "amount", "tong tien"),
}

_SUMMARY_STOP_KEYWORDS: tuple[str, ...] = (
    "cong tien hang",
    "tien truoc thue",
    "tien thue gtgt",
    "thue gtgt",
    "tong cong",
    "tong tien thanh toan",
    "tong gia tri",
    "tong so luong",
    "subtotal",
    "grand total",
    "total amount",
    "total qty",
    "so tien viet bang chu",
    "ghi chu",
    "nguoi lap",
    "nguoi giao",
    "nguoi nhan",
    "dai dien",
)

_VN_DATE_RE = re.compile(
    r"ngay\s+(\d{1,2})\s+thang\s+(\d{1,2})\s+nam\s+(\d{4})",
    re.IGNORECASE,
)
_DMY_DATE_RE = re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\b")
_YMD_DATE_RE = re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b")
_TAX_CODE_INLINE_RE = re.compile(r"\b(\d{10}(?:-\d{3})?)\b")
_NUMERIC_TOKEN_RE = re.compile(r"^-?[\d.,\s]+%?$")


def _strip_accents(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    cleaned = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", cleaned).lower().strip()


def _compact_key(text: str) -> str:
    """Chuẩn hóa so khớp không dấu, chữ thường và bỏ toàn bộ khoảng trắng/ký tự đặc biệt."""
    return re.sub(r"[^a-z0-9]", "", _strip_accents(text))


_COL_NUMBER_TOKEN_RE = re.compile(r"^\(\d{1,2}\)(?:\s*[=x×*+-]\s*\(\d{1,2}\))*$")
_SMALL_INT_RE = re.compile(r"^\d{1,2}$")


def _is_column_index_row(cells: list[str]) -> bool:
    """Nhận diện dòng đánh số cột đặc trưng của hóa đơn VN: (1) | (2) | (3) | (6)=(4)x(5)."""
    non_empty = [c.strip() for c in cells if c.strip()]
    if len(non_empty) < 3:
        return False
    paren_matched = sum(1 for c in non_empty if _COL_NUMBER_TOKEN_RE.match(c.lower()))
    if paren_matched >= 3:
        return True
    # Chỉ coi là dòng số thứ tự cột không ngoặc nếu TẤT CẢ các ô đều là số nhỏ 1..20 liên tiếp
    if all(_SMALL_INT_RE.match(c) and 1 <= int(c) <= 20 for c in non_empty):
        return True
    return False


def _is_summary_stop_line(line: str) -> bool:
    norm = _strip_accents(line)
    compact = _compact_key(line)
    for kw in _SUMMARY_STOP_KEYWORDS:
        if norm.startswith(kw) or f"| {kw}" in norm:
            return True
        ckw = _compact_key(kw)
        if len(ckw) >= 6 and (compact.startswith(ckw) or f"|{ckw}" in line.replace(" ", "").lower()):
            return True
    return False


def _normalize_date(raw: str) -> str | None:
    norm = _strip_accents(raw)
    m_vn = _VN_DATE_RE.search(norm)
    if m_vn:
        return f"{m_vn.group(3)}-{int(m_vn.group(2)):02d}-{int(m_vn.group(1)):02d}"
    m_ymd = _YMD_DATE_RE.search(raw)
    if m_ymd:
        return f"{m_ymd.group(1)}-{int(m_ymd.group(2)):02d}-{int(m_ymd.group(3)):02d}"
    m_dmy = _DMY_DATE_RE.search(raw)
    if m_dmy:
        return f"{m_dmy.group(3)}-{int(m_dmy.group(2)):02d}-{int(m_dmy.group(1)):02d}"
    return None


_VN_THOUSANDS_DOT_RE = re.compile(r"^-?[1-9]\d{0,2}(?:\.\d{3})+$")
_AMOUNT_FIELD_HINTS: tuple[str, ...] = ("amount", "price", "total", "subtotal", "tax", "discount", "tien", "gia")


def _safe_dec(raw: str | None, *, treat_dot_as_thousands: bool = False) -> Decimal | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    if treat_dot_as_thousands:
        compact = s.replace(" ", "").replace("\u00a0", "")
        for sym in ("₫", "VND", "USD", "$", "€"):
            compact = compact.replace(sym, "")
        if _VN_THOUSANDS_DOT_RE.match(compact):
            s = compact.replace(".", "")
    try:
        return parse_decimal_opt(s)
    except ValueError:
        return None


def _coerce_field_value(raw_val: str, field_name: str, data_type: str) -> Any:
    val = raw_val.strip().strip(":").strip()
    if not val:
        return None
    if data_type == "date":
        return _normalize_date(val) or val
    if data_type == "decimal":
        is_money = any(h in field_name.lower() for h in _AMOUNT_FIELD_HINTS) and "qty" not in field_name.lower()
        # Trích số đầu tiên có dạng tiền/số lượng nếu đi kèm đơn vị (vd "10.000.000 VND")
        dec = _safe_dec(val, treat_dot_as_thousands=is_money)
        if dec is not None:
            return dec
        m_num = re.search(r"-?\d[\d.,]*", val)
        return _safe_dec(m_num.group(0), treat_dot_as_thousands=is_money) if m_num else None
    if data_type == "integer":
        m_int = re.search(r"-?\d+", val)
        return int(m_int.group(0)) if m_int else None
    if data_type == "boolean":
        norm = _strip_accents(val)
        return norm in {"true", "1", "yes", "co", "y"}

    # Kiểu chuỗi: chuẩn hóa riêng cho trường mã số thuế nếu đi kèm text phụ
    if field_name.endswith("tax_code") or field_name == "mst":
        m_tax = _TAX_CODE_INLINE_RE.search(val)
        if m_tax:
            return m_tax.group(1)
    return val


def detect_doc_type_from_text(raw_text: str) -> str:
    """Tự động nhận diện loại chứng từ (INVOICE, PO, SO, DO) từ văn bản thô."""
    if not raw_text or not raw_text.strip():
        return "INVOICE"

    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    top_norm = _strip_accents("\n".join(lines[:10]))
    full_norm = _strip_accents(raw_text)

    scores: dict[str, int] = {"INVOICE": 0, "PO": 0, "SO": 0, "DO": 0}
    for doc_type, kw_list in _DOC_TYPE_KEYWORDS.items():
        for kw, weight in kw_list:
            if kw in top_norm:
                scores[doc_type] += weight * 2
            elif kw in full_norm:
                scores[doc_type] += weight

    best_type = "INVOICE"
    best_score = scores["INVOICE"]
    for candidate in ("DO", "PO", "SO"):
        if scores[candidate] > best_score:
            best_type = candidate
            best_score = scores[candidate]
    return best_type


def _field_specs_from_raw(raw_list: list[Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in raw_list:
        if isinstance(item, OcrFieldSpec):
            result.append(item.model_dump())
        elif isinstance(item, dict):
            result.append(dict(item))
    return result


def _resolve_doc_type_spec(
    doc_type_code: str,
    doc_type_specs: dict[str, dict[str, Any]] | None,
) -> dict[str, Any]:
    upper = doc_type_code.upper()
    if doc_type_specs:
        if upper in doc_type_specs:
            return doc_type_specs[upper]
        for k, v in doc_type_specs.items():
            if k.upper() == upper:
                return v
    return _DEFAULT_SPECS_BY_CODE.get(upper, _DEFAULT_SPECS_BY_CODE["INVOICE"])


def _build_header_alias_index(header_schema: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """Trả về danh sách (normalized_alias, field_name, data_type) sắp xếp theo độ dài alias giảm dần."""
    pairs: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for spec in header_schema:
        name = str(spec.get("name", "")).strip()
        if not name:
            continue
        data_type = str(spec.get("data_type", "string")).strip()
        raw_aliases: list[str] = []
        label = spec.get("label")
        if isinstance(label, str) and label.strip():
            raw_aliases.append(label)
        aliases = spec.get("aliases")
        if isinstance(aliases, list):
            raw_aliases.extend(str(a) for a in aliases if str(a).strip())
        raw_aliases.append(name.replace("_", " "))

        for alias in raw_aliases:
            norm = _strip_accents(alias)
            if len(norm) < 2:
                continue
            key = (norm, name)
            if key not in seen:
                seen.add(key)
                pairs.append((norm, name, data_type))

    pairs.sort(key=lambda item: len(item[0]), reverse=True)
    return pairs


def _split_kv_segments(line: str) -> list[tuple[str, str]]:
    """Tách một dòng có thể chứa 1 hoặc nhiều cặp 'Nhãn: Giá trị' hoặc 'Nhãn | Giá trị' (Excel)."""
    has_pipe = "|" in line
    if has_pipe:
        chunks = [c.strip() for c in line.split("|") if c.strip()]
    elif "\t" in line:
        chunks = [c.strip() for c in line.split("\t") if c.strip()]
    else:
        chunks = [c.strip() for c in re.split(r"\s{3,}", line) if c.strip()]

    segments: list[tuple[str, str]] = []
    for chunk in chunks:
        if ":" in chunk:
            lbl, val = chunk.split(":", 1)
            lbl_s, val_s = lbl.strip(), val.strip()
            if lbl_s and val_s:
                segments.append((lbl_s, val_s))
        elif "=" in chunk:
            lbl, val = chunk.split("=", 1)
            lbl_s, val_s = lbl.strip(), val.strip()
            if lbl_s and val_s:
                segments.append((lbl_s, val_s))

    # Hỗ trợ dòng key-value dạng bảng tính (Excel/DOCX) đặt nhãn ở cột trái, giá trị ở cột phải:
    # VD: "Số hóa đơn | 00077410" hoặc "Ký hiệu | 1C26TBX | Số hóa đơn | 00077410"
    if not segments and has_pipe and len(chunks) in (2, 4):
        first_is_stt = bool(_SMALL_INT_RE.match(chunks[0]))
        if not first_is_stt:
            for i in range(0, len(chunks), 2):
                lbl_s, val_s = chunks[i].strip(), chunks[i + 1].strip()
                if lbl_s and val_s and not _NUMERIC_TOKEN_RE.match(lbl_s) and len(lbl_s) <= 80:
                    segments.append((lbl_s, val_s))
    return segments


def _split_table_cells(line: str, prefer_pipe: bool) -> list[str]:
    if prefer_pipe and "|" in line:
        return [c.strip() for c in line.strip().strip("|").split("|")]
    if "\t" in line:
        return [c.strip() for c in line.split("\t")]
    if "|" in line:
        return [c.strip() for c in line.strip().strip("|").split("|")]
    return [c.strip() for c in re.split(r"\s{2,}", line.strip()) if c.strip()]


def _build_line_alias_map(line_schema: list[dict[str, Any]]) -> dict[str, list[str]]:
    alias_map: dict[str, list[str]] = {k: list(v) for k, v in _BASE_LINE_ALIASES.items()}
    for spec in line_schema:
        name = str(spec.get("name", "")).strip()
        if not name:
            continue
        bucket = alias_map.setdefault(name, [])
        label = spec.get("label")
        if isinstance(label, str) and label.strip():
            norm_lbl = _strip_accents(label)
            if norm_lbl and norm_lbl not in bucket:
                bucket.append(norm_lbl)
        for alias in spec.get("aliases") or []:
            norm_a = _strip_accents(str(alias))
            if norm_a and norm_a not in bucket:
                bucket.append(norm_a)
    return alias_map


_FUZZY_MATCH_THRESHOLD = 0.82
_FUZZY_MIN_LEN = 6


def _fuzzy_match_score(compact_candidate: str, compact_alias: str) -> float:
    """Tính độ tương đồng tổng quát giữa nhãn OCR và alias schema (không hardcode từ/trường)."""
    if len(compact_candidate) < _FUZZY_MIN_LEN or len(compact_alias) < _FUZZY_MIN_LEN:
        return 0.0
    # Tránh so khớp nhãn quá dài với alias ngắn (chênh độ dài > 40%)
    shorter = min(len(compact_candidate), len(compact_alias))
    longer = max(len(compact_candidate), len(compact_alias))
    if shorter / longer < 0.65:
        return 0.0
    return difflib.SequenceMatcher(None, compact_candidate, compact_alias).ratio()


def _match_line_header(cells: list[str], alias_map: dict[str, list[str]]) -> dict[str, int]:
    col_map: dict[str, int] = {}
    # Ưu tiên alias dài hơn để tránh khớp nhầm; so khớp cả dạng có khoảng trắng lẫn bỏ toàn bộ khoảng trắng
    ranked_fields: list[tuple[str, str, str]] = []
    for field_name, aliases in alias_map.items():
        for alias in aliases:
            norm_a = _strip_accents(alias)
            comp_a = _compact_key(alias)
            if norm_a:
                ranked_fields.append((norm_a, comp_a, field_name))
    ranked_fields.sort(key=lambda x: len(x[1]), reverse=True)

    unmatched_cells: list[tuple[int, str]] = []
    for idx, cell in enumerate(cells):
        norm = _strip_accents(cell)
        comp = _compact_key(cell)
        if not comp:
            continue
        matched = False
        for alias, comp_alias, field_name in ranked_fields:
            if field_name in col_map:
                continue
            if (
                norm == alias
                or comp == comp_alias
                or (len(alias) >= 3 and alias in norm)
                or (len(comp_alias) >= 4 and comp_alias in comp)
            ):
                col_map[field_name] = idx
                matched = True
                break
        if not matched:
            unmatched_cells.append((idx, comp))

    # Bước 2: Fuzzy matching tổng quát (SequenceMatcher) cho các ô tiêu đề bị nhiễu 1-2 ký tự OCR
    for idx, comp in unmatched_cells:
        best_field: str | None = None
        best_score = _FUZZY_MATCH_THRESHOLD
        for _alias, comp_alias, field_name in ranked_fields:
            if field_name in col_map:
                continue
            score = _fuzzy_match_score(comp, comp_alias)
            if score >= best_score:
                best_score = score
                best_field = field_name
        if best_field is not None:
            col_map[best_field] = idx
    return col_map


def _find_table_header(
    text_lines: list[str],
    alias_map: dict[str, list[str]],
    *,
    only_pipe: bool,
) -> tuple[int, int, dict[str, int], bool]:
    for idx, line in enumerate(text_lines):
        has_pipe = "|" in line
        if only_pipe and not has_pipe:
            continue
        cells = _split_table_cells(line, prefer_pipe=has_pipe)
        if len(cells) < 2:
            continue
        candidate = _match_line_header(cells, alias_map)
        has_item = "item_name" in candidate or "item_code" in candidate
        has_num = any(k in candidate for k in ("qty", "unit_price", "line_amount"))
        if has_item and has_num and len(candidate) >= 2:
            col_map = dict(candidate)
            if "qty" not in col_map and "unit_price" in col_map:
                prev_pos = col_map["unit_price"] - 1
                if prev_pos >= 0 and prev_pos not in col_map.values():
                    col_map["qty"] = prev_pos
            return idx, len(cells), col_map, has_pipe
    return -1, 0, {}, False


def _extract_lines_from_text(
    text_lines: list[str],
    line_schema: list[dict[str, Any]],
) -> tuple[list[OcrLineDTO], set[int]]:
    """Trích xuất bảng dòng hàng hóa và trả về tập chỉ số dòng thuộc bảng.

    Ưu tiên quét khối bảng có phân tách ``|`` (từ ``pdfplumber`` / RapidOCR / DOCX)
    trước khi fallback sang dòng tách khoảng trắng để tránh khớp nhầm text rời của ``pymupdf``.
    """
    alias_map = _build_line_alias_map(line_schema)
    table_line_indices: set[int] = set()

    header_idx, header_len, col_map, prefer_pipe = _find_table_header(
        text_lines, alias_map, only_pipe=True
    )
    if header_idx < 0:
        header_idx, header_len, col_map, prefer_pipe = _find_table_header(
            text_lines, alias_map, only_pipe=False
        )

    extracted: list[OcrLineDTO] = []
    if header_idx >= 0:
        table_line_indices.add(header_idx)
        for idx in range(header_idx + 1, len(text_lines)):
            line = text_lines[idx]
            norm_line = _strip_accents(line)
            if not norm_line or set(norm_line) <= {"-", "=", "_", "|", " "}:
                table_line_indices.add(idx)
                continue
            if _is_summary_stop_line(line):
                break
            cells = _split_table_cells(line, prefer_pipe=prefer_pipe)
            if len(cells) < 2:
                if extracted:
                    break
                continue
            if _is_column_index_row(cells):
                table_line_indices.add(idx)
                continue

            # Nếu tiêu đề bị gộp 'STT Mã hàng' (và có thể gộp thêm cặp cột số) thành ít ô hơn dòng dữ liệu -> rút STT chuẩn
            # STT là số thứ tự dương nhỏ (1..999) không bắt đầu bằng '0' (tránh nhầm mã hàng '00201')
            inferred_stt: str | None = None
            first_cell = cells[0].strip() if cells else ""
            is_stt_token = (
                first_cell.isdigit()
                and not first_cell.startswith("0")
                and 1 <= int(first_cell) <= 999
            )
            if len(cells) > header_len and "stt" not in col_map and is_stt_token:
                inferred_stt = first_cell
                cells = cells[1:]

            def _cell(name: str, current_cells: list[str] = cells) -> str | None:
                pos = col_map.get(name)
                if pos is None or pos >= len(current_cells):
                    return None
                v = current_cells[pos].strip()
                return v if v else None

            item_code = _cell("item_code")
            if inferred_stt is None and "stt" not in col_map and item_code:
                parts_code = item_code.split(None, 1)
                if len(parts_code) == 2 and parts_code[0].isdigit():
                    inferred_stt = parts_code[0]
                    item_code = parts_code[1]
            item_name = _cell("item_name")
            qty = _safe_dec(_cell("qty"))
            unit_price = _safe_dec(_cell("unit_price"), treat_dot_as_thousands=True)
            line_amount = _safe_dec(_cell("line_amount"), treat_dot_as_thousands=True)

            # Fallback căn cột số từ phải sang trái nếu dòng lệch cột hoặc thiếu đơn giá do gộp ô tiêu đề
            if (qty is None or unit_price is None or line_amount is None or len(cells) > header_len) and len(cells) >= 4:
                trailing_nums: list[tuple[int, Decimal]] = []
                for c_idx in range(len(cells) - 1, 0, -1):
                    d_val = _safe_dec(cells[c_idx], treat_dot_as_thousands=True)
                    if d_val is not None:
                        trailing_nums.append((c_idx, d_val))
                    elif trailing_nums:
                        break
                trailing_nums.reverse()
                if len(trailing_nums) >= 3:
                    cand_q, cand_p, cand_a = trailing_nums[-3][1], trailing_nums[-2][1], trailing_nums[-1][1]
                    if cand_q > 0 and abs(cand_q * cand_p - cand_a) <= max(Decimal("1"), cand_a * Decimal("0.01")):
                        qty = cand_q
                        unit_price = cand_p
                        line_amount = cand_a

            if not item_name and not item_code:
                continue
            if qty is None and unit_price is None and line_amount is None:
                continue

            stt_raw = _cell("stt") or inferred_stt
            try:
                line_no = int(stt_raw) if stt_raw and stt_raw.isdigit() else len(extracted) + 1
            except ValueError:
                line_no = len(extracted) + 1
            if line_no < 1:
                line_no = len(extracted) + 1

            discount = _safe_dec(_cell("discount"), treat_dot_as_thousands=True)
            extra: dict[str, Any] = {}
            for field_name in col_map:
                if field_name in _STANDARD_LINE_FIELDS or field_name == "stt":
                    continue
                extra_val = _cell(field_name)
                if extra_val is not None:
                    extra[field_name] = extra_val

            extracted.append(
                OcrLineDTO(
                    line_no=line_no,
                    item_code=item_code,
                    item_name=item_name,
                    unit=_cell("unit"),
                    qty=qty,
                    unit_price=unit_price,
                    discount=discount if discount is not None else Decimal("0"),
                    tax_rate=_safe_dec(_cell("tax_rate")),
                    line_amount=line_amount,
                    extra=extra,
                    confidence_score=Decimal("0.85"),
                )
            )
            table_line_indices.add(idx)

    return extracted, table_line_indices


def extract_by_rules(
    raw_text: str,
    doc_type_code: str | None = None,
    doc_type_specs: dict[str, dict[str, Any]] | None = None,
) -> OcrExtractionResult:
    """Trích xuất Header và Line Items bằng quy tắc & regex từ văn bản OCR/Parser."""
    warnings: list[str] = []
    if not doc_type_code or doc_type_code.strip().upper() == "AUTO":
        resolved_type = detect_doc_type_from_text(raw_text)
    else:
        resolved_type = doc_type_code.strip().upper()

    spec = _resolve_doc_type_spec(resolved_type, doc_type_specs)
    header_schema = _field_specs_from_raw(spec.get("header_schema") or [])
    line_schema = _field_specs_from_raw(spec.get("line_schema") or [])

    text_lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    lines, table_line_indices = _extract_lines_from_text(text_lines, line_schema)

    alias_index = _build_header_alias_index(header_schema)
    header: dict[str, Any] = {}

    for idx, line in enumerate(text_lines):
        if idx in table_line_indices:
            continue

        # Ưu tiên bắt các cặp key: value
        segments = _split_kv_segments(line)
        for raw_label, raw_val in segments:
            norm_label = _strip_accents(raw_label)
            compact_label = _compact_key(raw_label)
            matched_field: tuple[str, str] | None = None
            for alias, field_name, data_type in alias_index:
                if field_name in header:
                    continue
                compact_alias = _compact_key(alias)
                if (
                    norm_label == alias
                    or alias in norm_label
                    or (len(compact_alias) >= 4 and compact_alias in compact_label)
                ):
                    matched_field = (field_name, data_type)
                    break
            # Bước 2: Fuzzy matching tổng quát theo độ tương đồng (chịu nhiễu 1-2 ký tự OCR trên nhãn có dấu)
            if matched_field is None and len(compact_label) >= _FUZZY_MIN_LEN:
                best_score = _FUZZY_MATCH_THRESHOLD
                for alias, field_name, data_type in alias_index:
                    if field_name in header:
                        continue
                    score = _fuzzy_match_score(compact_label, _compact_key(alias))
                    if score >= best_score:
                        best_score = score
                        matched_field = (field_name, data_type)
            if matched_field is not None:
                f_name, f_type = matched_field
                coerced = _coerce_field_value(raw_val, f_name, f_type)
                if coerced is not None:
                    header[f_name] = coerced

        # Fallback: dòng có ngày dạng "Ngày DD tháng MM năm YYYY" không có dấu ':'
        if "doc_date" not in header:
            norm_line = _strip_accents(line)
            if _VN_DATE_RE.search(norm_line):
                parsed_date = _normalize_date(line)
                if parsed_date:
                    header["doc_date"] = parsed_date

        # Fallback: dòng tổng kết dạng "Tổng cộng   11.000.000" (không có dấu ':')
        if not segments:
            norm_line = _strip_accents(line)
            for alias, field_name, data_type in alias_index:
                if field_name in header or data_type != "decimal":
                    continue
                if norm_line.startswith(alias):
                    remainder = line[len(alias) :].strip(" :|-=")
                    coerced = _coerce_field_value(remainder, field_name, "decimal")
                    if coerced is not None:
                        header[field_name] = coerced
                        break

    # Ước lượng độ tin cậy động theo tỷ lệ phủ trường bắt buộc + bảng dòng (không gán cứng 0.85)
    required_hdr = [str(s.get("name")) for s in header_schema if s.get("required") and s.get("name")]
    if required_hdr:
        found_req = sum(1 for fname in required_hdr if header.get(fname) not in (None, ""))
        hdr_ratio = Decimal(found_req) / Decimal(len(required_hdr))
    else:
        hdr_ratio = Decimal("1") if header else Decimal("0")
    line_ratio = Decimal("1") if lines else Decimal("0")
    if not header and not lines:
        confidence = Decimal("0.20")
        warnings.append("Không nhận diện được trường dữ liệu nào từ văn bản đầu vào.")
    else:
        confidence = (hdr_ratio * Decimal("0.70") + line_ratio * Decimal("0.30")).quantize(Decimal("0.0001"))
        if not lines:
            warnings.append("Chưa trích xuất được bảng dòng hàng hóa bằng luật offline.")

    return OcrExtractionResult(
        doc_type_code=resolved_type,
        header=header,
        lines=lines,
        confidence_score=confidence,
        extraction_method="OFFLINE_RULE",
        warnings=warnings,
    )
