from __future__ import annotations

import re

DISALLOWED_KEYWORDS = [
    "INSERT",
    "UPDATE",
    "DELETE",
    "MERGE",
    "DROP",
    "CREATE",
    "ALTER",
    "TRUNCATE",
    "GRANT",
    "REVOKE",
    "BEGIN",
    "DECLARE",
    "EXECUTE",
    "EXEC",
    "CALL",
    "COMMIT",
    "ROLLBACK",
    "LOCK",
]


def _scan_sql(sql: str) -> tuple[bool, str | None, str]:
    """Quét từ vựng SQL: loại bỏ chú thích, chuẩn hóa literal/identifier có dấu nháy và chặn cú pháp mở chưa đóng."""
    res: list[str] = []
    i = 0
    n = len(sql)
    in_single_quote = False
    in_double_quote = False
    in_line_comment = False
    in_block_comment = False

    while i < n:
        if in_single_quote:
            if sql[i] == "'":
                if i + 1 < n and sql[i + 1] == "'":
                    i += 2
                    continue
                in_single_quote = False
            i += 1
            continue

        if in_double_quote:
            if sql[i] == '"':
                if i + 1 < n and sql[i + 1] == '"':
                    res.append(" ")
                    i += 2
                    continue
                in_double_quote = False
                res.append('" ')
                i += 1
                continue
            ch = sql[i]
            res.append(ch if (ch.isalnum() or ch in ("_", "$", "#", ";", "@", " ")) else " ")
            i += 1
            continue

        if in_line_comment:
            if sql[i] == "\n":
                in_line_comment = False
                res.append("\n")
            i += 1
            continue

        if in_block_comment:
            if sql[i : i + 2] == "*/":
                in_block_comment = False
                res.append(" ")
                i += 2
                continue
            i += 1
            continue

        # Chặn cú pháp alternative quoting q'...' / nq'...' của Oracle ở ngoài comment/literal
        prev_is_ident = i > 0 and (sql[i - 1].isalnum() or sql[i - 1] in ("_", "$", "#"))
        if not prev_is_ident:
            if sql[i] in ("q", "Q") and i + 1 < n and sql[i + 1] == "'":
                return False, "Không cho phép sử dụng cú pháp trích dẫn mở rộng q'...' của Oracle.", ""
            if sql[i : i + 2].lower() == "nq" and i + 2 < n and sql[i + 2] == "'":
                return False, "Không cho phép sử dụng cú pháp trích dẫn mở rộng nq'...' của Oracle.", ""

        # Trạng thái văn bản SQL thông thường
        if sql[i] == "'":
            in_single_quote = True
            res.append(" 'LITERAL' ")
            i += 1
            continue

        if sql[i] == '"':
            in_double_quote = True
            res.append(' "')
            i += 1
            continue

        if sql[i : i + 2] == "--":
            in_line_comment = True
            i += 2
            continue

        if sql[i : i + 2] == "/*":
            in_block_comment = True
            i += 2
            continue

        res.append(sql[i])
        i += 1

    if in_single_quote:
        return False, "Câu lệnh SQL có chuỗi ký tự nháy đơn (') chưa được đóng.", ""
    if in_double_quote:
        return False, 'Câu lệnh SQL có định danh nháy kép (") chưa được đóng.', ""
    if in_block_comment:
        return False, "Câu lệnh SQL có chú thích khối (/* ... */) chưa được đóng.", ""

    return True, None, "".join(res)


def strip_comments_and_literals(sql: str) -> str:
    """Loại bỏ các chú thích (-- và /* */), chuỗi nháy đơn và định danh nháy kép khỏi câu lệnh SQL."""
    _ok, _err, cleaned = _scan_sql(sql)
    return cleaned


def _check_core(sql: str) -> tuple[bool, str | None, str]:
    """Kiểm tra lõi SELECT-only dùng chung cho template đối soát và báo cáo.

    Trả về (ok, lý do lỗi, câu lệnh đã loại bỏ chú thích/literal).
    """
    if not sql or not sql.strip():
        return False, "Câu lệnh SQL không được để trống.", ""

    scan_ok, scan_err, raw_cleaned = _scan_sql(sql)
    if not scan_ok:
        return False, scan_err, ""

    cleaned = raw_cleaned.strip()
    if not cleaned:
        return False, "Câu lệnh SQL không được để trống sau khi loại bỏ chú thích.", ""

    # 1. Kiểm tra dấu chấm phẩy
    if ";" in cleaned:
        return False, "Câu lệnh SQL không được chứa dấu chấm phẩy (;).", ""

    # 2. Kiểm tra từ khóa bắt đầu (SELECT hoặc WITH)
    first_token = cleaned.split()[0].upper()
    if first_token not in ("SELECT", "WITH"):
        return False, "Câu lệnh SQL phải bắt đầu bằng SELECT hoặc WITH.", ""

    # 3. Kiểm tra FOR UPDATE
    if re.search(r"\bFOR\s+UPDATE\b", cleaned, re.IGNORECASE):
        return False, "Không cho phép sử dụng mệnh đề FOR UPDATE.", ""

    # 4. Kiểm tra các từ khóa DML/DDL/DCL/PL-SQL nguy hiểm
    for kw in DISALLOWED_KEYWORDS:
        if re.search(rf"\b{kw}\b", cleaned, re.IGNORECASE):
            return False, f"Không cho phép sử dụng câu lệnh hoặc từ khóa nguy hiểm '{kw}'.", ""

    # 4b. Kiểm tra toán tử tập hợp (task 28, T28-08): chỉ cho phép một
    # SELECT duy nhất — UNION/INTERSECT/MINUS/EXCEPT có thể đọc trộm bảng khác
    # mà tài khoản read-only vẫn thấy được.
    if re.search(r"\b(UNION|INTERSECT|MINUS|EXCEPT)\b", cleaned, re.IGNORECASE):
        return False, "Không cho phép sử dụng toán tử tập hợp (UNION/INTERSECT/MINUS/EXCEPT).", ""

    # 5. Kiểm tra Database link (@)
    if "@" in cleaned:
        return False, "Không cho phép sử dụng liên kết cơ sở dữ liệu (@ - Database Link).", ""

    # 6. Kiểm tra Package / kiểu hệ thống nguy hiểm (DBMS_, UTL_, URITYPE, CTXSYS, ORDSYS)
    if re.search(r"\bDBMS_[A-Z0-9_]*", cleaned, re.IGNORECASE):
        return False, "Không cho phép gọi các package hệ thống DBMS_.", ""
    if re.search(r"\bUTL_[A-Z0-9_]*", cleaned, re.IGNORECASE):
        return False, "Không cho phép gọi các package hệ thống UTL_.", ""
    if re.search(r"\b(?:HTTP|DB|XDB|FTP)URITYPE\b", cleaned, re.IGNORECASE):
        return False, "Không cho phép sử dụng kiểu dữ liệu URITYPE truy cập mạng/hệ thống.", ""
    if re.search(r"\b(?:CTXSYS|ORDSYS)\.", cleaned, re.IGNORECASE):
        return False, "Không cho phép gọi các schema hệ thống CTXSYS/ORDSYS.", ""

    return True, None, cleaned


def discover_binds(cleaned_sql: str) -> list[str]:
    """Liệt kê các bind variable :tên trong câu lệnh đã làm sạch (duy nhất, sắp xếp)."""
    return sorted(set(re.findall(r":([a-zA-Z0-9_]+)", cleaned_sql)))


def check_sql(sql: str, allowed_params: list[str]) -> tuple[bool, str | None]:
    """Kiểm tra độ an toàn của câu lệnh SQL tùy biến (SQL guard).

    Trả về (True, None) nếu hợp lệ, hoặc (False, lý do tiếng Việt) nếu vi phạm.
    """
    ok, err, cleaned = _check_core(sql)
    if not ok:
        return False, err

    # 7. Kiểm tra bind parameters
    # Tìm tất cả :param_name (không nằm trong literal vì literal đã bị loại bỏ)
    binds = set(re.findall(r":([a-zA-Z0-9_]+)", cleaned))
    allowed_set = set(allowed_params)

    unknown = binds - allowed_set
    if unknown:
        unknown_param = sorted(unknown)[0]
        return (
            False,
            f"Biến bind ':{unknown_param}' chưa được đăng ký trong danh sách tham số lọc (hãy bấm '+ Thêm tham số lọc' bên phải để khai báo).",
        )

    # Bắt buộc phải có :p_from và :p_to
    if "p_from" not in binds:
        return False, "Câu lệnh SQL bắt buộc phải sử dụng tham số lọc thời gian :p_from."
    if "p_to" not in binds:
        return False, "Câu lệnh SQL bắt buộc phải sử dụng tham số lọc thời gian :p_to."

    return True, None


def check_report_sql(sql: str) -> tuple[bool, str | None, list[str]]:
    """Kiểm tra SQL nguồn báo cáo (SELECT-only) và phát hiện bind variables.

    Dùng chung lõi với check_sql nhưng KHÔNG bắt buộc :p_from/:p_to và
    không kiểm tra bind theo danh sách đăng ký — các bind phát hiện được
    trả về để tạo tham số báo cáo (task 23). Trả về (ok, lý do, binds).
    """
    ok, err, cleaned = _check_core(sql)
    if not ok:
        return False, err, []
    return True, None, discover_binds(cleaned)
