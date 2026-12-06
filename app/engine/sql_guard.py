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


_DATASET_TABLE_NAME_RE = re.compile(r"^RECON_DS_[A-Z][A-Z0-9_]{0,20}$")
_SAFE_SCHEMA_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]{0,63}$")
_FROM_EXPR_FUNCS = frozenset({"EXTRACT", "TRIM", "SUBSTRING", "OVERLAY", "POSITION"})
_JOIN_MODIFIERS = frozenset({"INNER", "LEFT", "RIGHT", "FULL", "CROSS", "NATURAL", "OUTER"})
_POST_FROM_KEYWORDS = frozenset(
    {
        "WHERE",
        "GROUP",
        "HAVING",
        "ORDER",
        "LIMIT",
        "OFFSET",
        "FETCH",
        "WINDOW",
    }
)
_CLAUSE_STOP_KEYWORDS = _POST_FROM_KEYWORDS | frozenset(
    {
        "ON",
        "USING",
        "JOIN",
        "INNER",
        "LEFT",
        "RIGHT",
        "FULL",
        "CROSS",
        "NATURAL",
        "OUTER",
    }
)


def _tokenize_sql_for_tables(sql: str) -> list[tuple[str, str]]:
    """Tách token từ câu SQL đã qua _check_core để phân tích danh sách bảng nguồn."""
    tokens: list[tuple[str, str]] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch.isspace():
            i += 1
            continue
        if sql[i : i + 2] == "--":
            nl = sql.find("\n", i + 2)
            i = n if nl == -1 else nl + 1
            continue
        if sql[i : i + 2] == "/*":
            end_c = sql.find("*/", i + 2)
            i = n if end_c == -1 else end_c + 2
            continue
        if ch == "'":
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            tokens.append(("STRING", ""))
            continue
        if ch == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                if sql[i] == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        buf.append('"')
                        i += 2
                        continue
                    i += 1
                    break
                buf.append(sql[i])
                i += 1
            tokens.append(("QIDENT", "".join(buf)))
            continue
        if ch == ":" and i + 1 < n and (sql[i + 1].isalpha() or sql[i + 1] == "_"):
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            tokens.append(("BIND", sql[i + 1 : j]))
            i = j
            continue
        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] in ("_", "$", "#")):
                j += 1
            tokens.append(("WORD", sql[i:j]))
            i = j
            continue
        if ch in ("`", "[", "]"):
            tokens.append(("BAD_QUOTE", ch))
        elif ch == "(":
            tokens.append(("LPAREN", "("))
        elif ch == ")":
            tokens.append(("RPAREN", ")"))
        elif ch == ",":
            tokens.append(("COMMA", ","))
        elif ch == ".":
            tokens.append(("DOT", "."))
        else:
            tokens.append(("OTHER", ch))
        i += 1
    return tokens


def check_dataset_source_tables(sql: str) -> tuple[bool, str | None]:
    """Kiểm tra câu lệnh SQL trên nguồn PURPOSE='DATASET' chỉ truy vấn các bảng RECON_DS_*.

    Chặn mọi truy cập trực tiếp, JOIN, comma-join, subquery, CTE hoặc hàm bảng
    tới các bảng ngoài tiền tố RECON_DS_ (như RECON_USER, RECON_DATA_SOURCE, sqlite_master...).
    """
    ok, err, _cleaned = _check_core(sql)
    if not ok:
        return False, err

    tokens = _tokenize_sql_for_tables(sql)
    match_paren: dict[int, int] = {}
    stack: list[int] = []
    for idx, (kind, val) in enumerate(tokens):
        if kind == "BAD_QUOTE":
            return False, f"Không cho phép sử dụng ký tự trích dẫn phi chuẩn '{val}' trong câu lệnh SQL."
        if kind == "LPAREN":
            stack.append(idx)
        elif kind == "RPAREN":
            if not stack:
                return False, "Câu lệnh SQL có dấu ngoặc đóng ')' dư thừa."
            match_paren[stack.pop()] = idx
    if stack:
        return False, "Câu lệnh SQL có dấu ngoặc mở '(' chưa được đóng."

    physical_tables: list[str] = []

    def _scan_expr_range(
        start: int,
        end: int,
        ctes: set[str],
        *,
        allow_func_from: bool = False,
    ) -> tuple[bool, str | None]:
        pos = start
        while pos < end:
            kind, val = tokens[pos]
            if kind == "WORD":
                uw = val.upper()
                if uw == "JOIN":
                    return False, "Phát hiện từ khóa JOIN ở vị trí biểu thức không hợp lệ."
                if uw == "FROM" and not allow_func_from:
                    return False, "Phát hiện từ khóa FROM ở vị trí biểu thức không hợp lệ."
            if kind == "LPAREN":
                close_idx = match_paren[pos]
                prev_word = (
                    tokens[pos - 1][1].upper()
                    if pos > start and tokens[pos - 1][0] == "WORD"
                    else ""
                )
                inner_first = tokens[pos + 1] if pos + 1 < close_idx else ("", "")
                if prev_word in _FROM_EXPR_FUNCS:
                    sub_ok, sub_err = _scan_expr_range(
                        pos + 1, close_idx, ctes, allow_func_from=True
                    )
                elif inner_first[0] == "WORD" and inner_first[1].upper() in ("SELECT", "WITH"):
                    sub_ok, sub_err = _scan_query_block(pos + 1, close_idx, ctes)
                else:
                    sub_ok, sub_err = _scan_expr_range(pos + 1, close_idx, ctes)
                if not sub_ok:
                    return False, sub_err
                pos = close_idx + 1
                continue
            pos += 1
        return True, None

    def _parse_table_factor(pos: int, end: int, ctes: set[str]) -> tuple[bool, str | None, int]:
        if pos < end and tokens[pos][0] == "WORD" and tokens[pos][1].upper() == "LATERAL":
            pos += 1
        if pos >= end:
            return False, "Thiếu tên bảng trong mệnh đề FROM/JOIN.", pos

        if tokens[pos][0] == "LPAREN":
            close_idx = match_paren[pos]
            inner_first = tokens[pos + 1] if pos + 1 < close_idx else ("", "")
            if inner_first[0] == "WORD" and inner_first[1].upper() in ("SELECT", "WITH"):
                sub_ok, sub_err = _scan_query_block(pos + 1, close_idx, ctes)
                if not sub_ok:
                    return False, sub_err, pos
            else:
                sub_ok, sub_err, sub_end = _parse_from_list(pos + 1, close_idx, ctes)
                if not sub_ok:
                    return False, sub_err, pos
                if sub_end != close_idx:
                    return False, "Cú pháp biểu thức bảng trong dấu ngoặc đơn của mệnh đề FROM không hợp lệ.", pos
            pos = close_idx + 1
        elif tokens[pos][0] in ("WORD", "QIDENT"):
            parts: list[tuple[str, str]] = [tokens[pos]]
            pos += 1
            while pos + 1 < end and tokens[pos][0] == "DOT" and tokens[pos + 1][0] in ("WORD", "QIDENT"):
                parts.append(tokens[pos + 1])
                pos += 2
            if pos < end and tokens[pos][0] == "DOT":
                return False, "Định danh bảng không hợp lệ trong mệnh đề FROM/JOIN.", pos
            if len(parts) > 2:
                return False, "Không cho phép định danh bảng nhiều hơn 2 cấp (schema.table).", pos

            raw_tbl = parts[-1][1].strip()
            if pos < end and tokens[pos][0] == "LPAREN":
                return False, f"Không cho phép sử dụng hàm bảng '{raw_tbl}' trên nguồn Dataset.", pos

            upper_tbl = raw_tbl.upper()
            if len(parts) == 1 and upper_tbl in ctes and not _DATASET_TABLE_NAME_RE.match(upper_tbl):
                pass
            else:
                if len(parts) == 2:
                    raw_schema = parts[0][1].strip()
                    if not _SAFE_SCHEMA_RE.match(raw_schema) or raw_schema.lower() in (
                        "temp",
                        "sqlite_temp_master",
                    ):
                        return False, f"Schema '{raw_schema}' không được phép truy vấn trên nguồn Dataset.", pos
                if not _DATASET_TABLE_NAME_RE.match(upper_tbl):
                    return (
                        False,
                        f"Nguồn dữ liệu Dataset chỉ cho phép truy vấn bảng có tiền tố 'RECON_DS_' (vi phạm: '{raw_tbl}').",
                        pos,
                    )
                physical_tables.append(upper_tbl)
        else:
            return False, "Cú pháp tên bảng trong mệnh đề FROM/JOIN không hợp lệ.", pos

        # Bỏ qua alias tùy chọn (AS alias / alias)
        if pos < end and tokens[pos][0] == "WORD" and tokens[pos][1].upper() == "AS":
            pos += 1
        if pos < end and (
            tokens[pos][0] == "QIDENT"
            or (tokens[pos][0] == "WORD" and tokens[pos][1].upper() not in _CLAUSE_STOP_KEYWORDS)
        ):
            pos += 1
            if pos < end and tokens[pos][0] == "LPAREN":
                pos = match_paren[pos] + 1

        return True, None, pos

    def _parse_from_list(pos: int, end: int, ctes: set[str]) -> tuple[bool, str | None, int]:
        f_ok, f_err, pos = _parse_table_factor(pos, end, ctes)
        if not f_ok:
            return False, f_err, pos

        while pos < end:
            if tokens[pos][0] == "COMMA":
                pos += 1
                f_ok, f_err, pos = _parse_table_factor(pos, end, ctes)
                if not f_ok:
                    return False, f_err, pos
                continue

            j_pos = pos
            while j_pos < end and tokens[j_pos][0] == "WORD" and tokens[j_pos][1].upper() in _JOIN_MODIFIERS:
                j_pos += 1
            if j_pos < end and tokens[j_pos][0] == "WORD" and tokens[j_pos][1].upper() == "JOIN":
                pos = j_pos + 1
                f_ok, f_err, pos = _parse_table_factor(pos, end, ctes)
                if not f_ok:
                    return False, f_err, pos
                # Quét điều kiện ON / USING cho tới dấu phẩy, JOIN tiếp theo hoặc mệnh đề kết thúc
                if pos < end and tokens[pos][0] == "WORD" and tokens[pos][1].upper() == "USING":
                    pos += 1
                    if pos < end and tokens[pos][0] == "LPAREN":
                        pos = match_paren[pos] + 1
                elif pos < end and tokens[pos][0] == "WORD" and tokens[pos][1].upper() == "ON":
                    pos += 1
                    on_start = pos
                    while pos < end:
                        if tokens[pos][0] == "LPAREN":
                            pos = match_paren[pos] + 1
                            continue
                        if tokens[pos][0] == "COMMA":
                            break
                        if tokens[pos][0] == "WORD":
                            uw = tokens[pos][1].upper()
                            if uw in _CLAUSE_STOP_KEYWORDS:
                                break
                        pos += 1
                    sub_ok, sub_err = _scan_expr_range(on_start, pos, ctes)
                    if not sub_ok:
                        return False, sub_err, pos
                continue

            break

        # Fail-closed: kết thúc mệnh đề FROM bắt buộc ở cuối khối hoặc ngay tại từ khóa mệnh đề hợp lệ sau FROM
        if pos < end and not (tokens[pos][0] == "WORD" and tokens[pos][1].upper() in _POST_FROM_KEYWORDS):
            return (
                False,
                f"Mệnh đề FROM/JOIN chứa cú pháp hoặc bổ ngữ không được phép ('{tokens[pos][1]}').",
                pos,
            )

        return True, None, pos

    def _scan_query_block(start: int, end: int, inherited_ctes: set[str]) -> tuple[bool, str | None]:
        local_ctes = set(inherited_ctes)
        pos = start
        if pos < end and tokens[pos][0] == "WORD" and tokens[pos][1].upper() == "WITH":
            pos += 1
            if pos < end and tokens[pos][0] == "WORD" and tokens[pos][1].upper() == "RECURSIVE":
                pos += 1
            while pos < end:
                if tokens[pos][0] not in ("WORD", "QIDENT"):
                    return False, "Tên bảng tạm (CTE) trong mệnh đề WITH không hợp lệ."
                cte_name = tokens[pos][1].strip().upper()
                pos += 1
                if pos < end and tokens[pos][0] == "LPAREN":
                    pos = match_paren[pos] + 1
                if pos >= end or tokens[pos][0] != "WORD" or tokens[pos][1].upper() != "AS":
                    return False, "Thiếu từ khóa AS trong mệnh đề WITH."
                pos += 1
                if pos < end and tokens[pos][0] == "WORD" and tokens[pos][1].upper() == "NOT":
                    pos += 1
                if pos < end and tokens[pos][0] == "WORD" and tokens[pos][1].upper() == "MATERIALIZED":
                    pos += 1
                if pos >= end or tokens[pos][0] != "LPAREN":
                    return False, "Thiếu truy vấn con trong mệnh đề WITH."
                close_idx = match_paren[pos]
                sub_ok, sub_err = _scan_query_block(pos + 1, close_idx, local_ctes)
                if not sub_ok:
                    return False, sub_err
                local_ctes.add(cte_name)
                pos = close_idx + 1
                if pos < end and tokens[pos][0] == "COMMA":
                    pos += 1
                    continue
                break

        while pos < end:
            kind, val = tokens[pos]
            if kind == "LPAREN":
                close_idx = match_paren[pos]
                prev_word = (
                    tokens[pos - 1][1].upper()
                    if pos > start and tokens[pos - 1][0] == "WORD"
                    else ""
                )
                inner_first = tokens[pos + 1] if pos + 1 < close_idx else ("", "")
                if prev_word in _FROM_EXPR_FUNCS:
                    sub_ok, sub_err = _scan_expr_range(
                        pos + 1, close_idx, local_ctes, allow_func_from=True
                    )
                elif inner_first[0] == "WORD" and inner_first[1].upper() in ("SELECT", "WITH"):
                    sub_ok, sub_err = _scan_query_block(pos + 1, close_idx, local_ctes)
                else:
                    sub_ok, sub_err = _scan_expr_range(pos + 1, close_idx, local_ctes)
                if not sub_ok:
                    return False, sub_err
                pos = close_idx + 1
                continue
            if kind == "WORD":
                uw = val.upper()
                if uw == "JOIN":
                    return False, "Phát hiện từ khóa JOIN ngoài mệnh đề FROM hợp lệ."
                if uw == "FROM":
                    f_ok, f_err, pos = _parse_from_list(pos + 1, end, local_ctes)
                    if not f_ok:
                        return False, f_err
                    continue
            pos += 1

        return True, None

    block_ok, block_err = _scan_query_block(0, len(tokens), set())
    if not block_ok:
        return False, block_err
    if not physical_tables:
        return False, "Câu lệnh SQL trên nguồn Dataset bắt buộc phải truy vấn ít nhất một bảng 'RECON_DS_*'."
    return True, None
