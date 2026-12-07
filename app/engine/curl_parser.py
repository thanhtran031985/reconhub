"""Bộ phân tích lệnh cURL an toàn phục vụ tự động điền cấu hình REST API Connector & Flow.

Nguyên tắc an toàn:
- Tuyệt đối KHÔNG thực thi shell/eval; chỉ tách token văn bản bằng ``shlex`` tĩnh.
- Hỗ trợ cú pháp cURL sao chép từ Postman (``--location``, ``--header``, ``--data``,
  ``--data-urlencode``), Chrome DevTools (bash ``\\`` / cmd ``^`` / ``$'...'``), Swagger/OpenAPI.
- Tự động nhận diện OAuth2 Client Credentials (giải mã ``Authorization: Basic`` ra ``client_id``
  và ``client_secret``), Bearer Token, Basic Auth, API Key và bóc tách JSON Body / Query / Endpoint.
"""

from __future__ import annotations

import base64
import json
import re
import shlex
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

_OAUTH_PATH_SUFFIXES: tuple[str, ...] = (
    "/protocol/openid-connect/token",
    "/oauth2/v2.0/token",
    "/oauth2/v1/token",
    "/oauth2/token",
    "/oauth/token",
    "/connect/token",
    "/api/oauth/token",
)

_SESSION_LOGIN_PATH_MARKERS: tuple[str, ...] = (
    "/tokenauth/authenticate",
    "/authenticate",
    "/auth/login",
    "/auth/token",
    "/login",
    "/signin",
    "/sign-in",
    "/gettoken",
    "/get-token",
    "/createsession",
)

_SESSION_CREDENTIAL_BODY_KEYS: frozenset[str] = frozenset(
    {
        "password",
        "pass",
        "pwd",
        "passcode",
        "secret",
        "clientsecret",
        "client_secret",
        "usernameoremailaddress",
        "apikey",
        "api_key",
    }
)

_IGNORED_DEFAULT_HEADERS: frozenset[str] = frozenset(
    {
        "accept",
        "content-type",
        "content-length",
        "user-agent",
        "host",
        "connection",
        "accept-encoding",
        "cache-control",
        "postman-token",
    }
)

_SENSITIVE_HEADER_SUBSTRINGS: tuple[str, ...] = (
    "authorization",
    "cookie",
    "secret",
    "token",
    "password",
    "api-key",
    "apikey",
    "subscription-key",
)

_API_KEY_HEADER_CANDIDATES: frozenset[str] = frozenset(
    {
        "x-api-key",
        "api-key",
        "apikey",
        "x-apikey",
        "ocp-apim-subscription-key",
        "x-functions-key",
        "x-partner-key",
    }
)

_PAGE_PARAM_CANDIDATES: tuple[str, ...] = (
    "page_number",
    "pagenumber",
    "page_no",
    "pageno",
    "page",
    "offset",
    "cursor",
)


@dataclass(frozen=True)
class ParsedCurlRequest:
    """Biểu diễn trung gian của một lệnh cURL đã tách token."""

    url: str
    method: Literal["GET", "POST"]
    headers: dict[str, str]
    query_params: dict[str, str]
    raw_body: str | None
    urlencoded_params: dict[str, str]
    basic_user_flag: str | None = None
    verify_ssl: bool = True


@dataclass(frozen=True)
class ConnectorCurlSuggestion:
    """Kết quả gợi ý điền tự động cho Tab 2 — Kết nối REST API."""

    suggested_code: str
    suggested_name: str
    base_url: str
    auth_type: Literal["NONE", "API_KEY", "BEARER", "BASIC", "OAUTH2_CLIENT_CREDENTIALS", "SESSION_TOKEN"]
    auth_location: Literal["HEADER", "QUERY"] = "HEADER"
    auth_key_name: str = ""
    auth_username: str = ""
    auth_token_url: str = ""
    auth_client_id: str = ""
    auth_scope: str = ""
    oauth_client_auth_method: Literal["AUTO", "BASIC", "POST"] = "AUTO"
    login_url: str = ""
    login_method: Literal["POST", "GET"] = "POST"
    login_content_type: Literal["JSON", "FORM"] = "JSON"
    login_body: str = field(default="", repr=False)
    token_extract_path: str = "AUTO"
    token_prefix: str = "Bearer "
    secret_value: str = field(default="", repr=False)
    default_headers: dict[str, str] = field(default_factory=dict)
    verify_ssl: bool = True
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FlowCurlSuggestion:
    """Kết quả gợi ý điền tự động cho Tab 1 — Luồng tích hợp."""

    matched_connector_id: int | None
    matched_connector_code: str | None
    inferred_base_url: str
    endpoint_path: str
    method: Literal["GET", "POST"]
    query_params: dict[str, str]
    body_json_text: str
    detected_page_param: str
    detected_pagination_mode: Literal["NONE", "PAGE", "OFFSET", "CURSOR"]
    detected_page_size: int | None = None
    stripped_auth_header: bool = False
    notes: list[str] = field(default_factory=list)


def _normalize_curl_script(raw_text: str) -> str:
    text = raw_text.strip()
    if not text:
        raise ValueError("Lệnh cURL đang để trống.")
    # Chuẩn hóa xuống dòng Windows/Unix và nối dòng backslash `\` hoặc caret `^` của cmd.exe
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\\\s*\n\s*", " ", text)
    text = re.sub(r"\^\s*\n\s*", " ", text)
    # Chuyển chuỗi ANSI-C $'...' của Chrome DevTools thành chuỗi đơn chuẩn
    text = re.sub(r"\$'((?:[^'\\]|\\.)*)'", lambda m: "'" + m.group(1).replace("\\'", "'") + "'", text)
    return text.strip()


def parse_curl_command(raw_text: str) -> ParsedCurlRequest:
    """Phân tích chuỗi lệnh ``curl`` thành URL, HTTP method, headers, query và body."""
    cleaned = _normalize_curl_script(raw_text)
    try:
        tokens = shlex.split(cleaned, posix=True)
    except ValueError as exc:
        raise ValueError(f"Không thể tách cú pháp lệnh cURL (kiểm tra dấu nháy đơn/kép): {exc}") from exc

    if not tokens:
        raise ValueError("Lệnh cURL không hợp lệ.")

    idx = 0
    if tokens[0].lower() in ("curl", "curl.exe"):
        idx = 1

    url_candidate: str | None = None
    explicit_method: str | None = None
    force_get = False
    verify_ssl = True
    basic_user_flag: str | None = None
    headers: dict[str, str] = {}
    data_parts: list[str] = []
    urlencoded_pairs: list[tuple[str, str]] = []

    while idx < len(tokens):
        tok = tokens[idx]
        if tok in ("-X", "--request") and idx + 1 < len(tokens):
            explicit_method = tokens[idx + 1].strip().upper()
            idx += 2
            continue
        if tok.startswith("-X") and len(tok) > 2:
            explicit_method = tok[2:].strip().upper()
            idx += 1
            continue
        if tok == "--url" and idx + 1 < len(tokens):
            url_candidate = tokens[idx + 1].strip()
            idx += 2
            continue
        if tok in ("-H", "--header") and idx + 1 < len(tokens):
            hdr_line = tokens[idx + 1]
            if ":" in hdr_line:
                hk, hv = hdr_line.split(":", 1)
                headers[hk.strip()] = hv.strip()
            idx += 2
            continue
        if tok in ("-u", "--user") and idx + 1 < len(tokens):
            basic_user_flag = tokens[idx + 1]
            idx += 2
            continue
        if tok in ("-d", "--data", "--data-raw", "--data-binary", "--data-ascii") and idx + 1 < len(tokens):
            data_parts.append(tokens[idx + 1])
            idx += 2
            continue
        if tok == "--data-urlencode" and idx + 1 < len(tokens):
            raw_item = tokens[idx + 1]
            if "=" in raw_item:
                uk, uv = raw_item.split("=", 1)
                urlencoded_pairs.append((uk.strip(), uv))
            else:
                data_parts.append(raw_item)
            idx += 2
            continue
        if tok in ("-G", "--get"):
            force_get = True
            idx += 1
            continue
        if tok in ("-k", "--insecure"):
            verify_ssl = False
            idx += 1
            continue
        if tok in (
            "-L",
            "--location",
            "--compressed",
            "-s",
            "--silent",
            "-S",
            "--show-error",
            "-i",
            "--include",
            "-v",
            "--verbose",
        ):
            idx += 1
            continue
        if tok.startswith("-"):
            # Bỏ qua cờ phụ không ảnh hưởng payload (VD: --max-time 30)
            if (
                idx + 1 < len(tokens)
                and not tokens[idx + 1].startswith("-")
                and tok in ("-m", "--max-time", "--connect-timeout")
            ):
                idx += 2
            else:
                idx += 1
            continue
        if url_candidate is None and tok.lower().startswith(("http://", "https://")):
            url_candidate = tok.strip()
        idx += 1

    if not url_candidate:
        raise ValueError("Không tìm thấy địa chỉ URL hợp lệ (http:// hoặc https://) trong lệnh cURL.")

    parsed_url = urllib.parse.urlsplit(url_candidate)
    if parsed_url.scheme.lower() not in ("http", "https") or not parsed_url.hostname:
        raise ValueError(f"URL trong lệnh cURL không hợp lệ: {url_candidate!r}")

    query_params = dict(urllib.parse.parse_qsl(parsed_url.query, keep_blank_values=True))
    clean_url_no_query = urllib.parse.urlunsplit((parsed_url.scheme, parsed_url.netloc, parsed_url.path, "", ""))

    urlencoded_map: dict[str, str] = dict(urlencoded_pairs)
    for part in data_parts:
        s_part = part.strip()
        if s_part and not s_part.startswith(("{", "[")) and "=" in s_part:
            for fk, fv in urllib.parse.parse_qsl(s_part, keep_blank_values=True):
                urlencoded_map.setdefault(fk, fv)

    raw_body: str | None = None
    if force_get:
        for fk, fv in urlencoded_map.items():
            query_params[fk] = fv
        urlencoded_map = {}
    elif data_parts:
        raw_body = "\n".join(data_parts).strip()
    elif urlencoded_pairs:
        raw_body = urllib.parse.urlencode(urlencoded_pairs)

    has_body = raw_body is not None and len(raw_body) > 0
    if explicit_method in ("GET", "POST"):
        resolved_method: Literal["GET", "POST"] = "POST" if explicit_method == "POST" else "GET"
    elif force_get:
        resolved_method = "GET"
    elif has_body:
        resolved_method = "POST"
    else:
        resolved_method = "GET"

    return ParsedCurlRequest(
        url=clean_url_no_query,
        method=resolved_method,
        headers=headers,
        query_params=query_params,
        raw_body=raw_body,
        urlencoded_params=urlencoded_map,
        basic_user_flag=basic_user_flag,
        verify_ssl=verify_ssl,
    )


def _decode_basic_pair(b64_token: str) -> tuple[str, str] | None:
    token = b64_token.strip()
    if not token:
        return None
    # Bổ sung padding '=' nếu chuỗi base64 bị cắt thiếu
    pad = (-len(token)) % 4
    if pad:
        token = token + ("=" * pad)
    try:
        decoded = base64.b64decode(token, validate=False).decode("utf-8")
    except Exception:
        return None
    if ":" not in decoded:
        return None
    user, pw = decoded.split(":", 1)
    return user, pw


def _suggest_code_from_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    skip_segs = {
        "ords",
        "oauth",
        "oauth2",
        "token",
        "tokenauth",
        "authenticate",
        "auth",
        "login",
        "signin",
        "api",
        "v1",
        "v2",
    }
    path_segs = [seg for seg in parsed.path.split("/") if seg and seg.lower() not in skip_segs]
    host_part = (parsed.hostname or "API").split(".")[0]
    raw_token = path_segs[0] if path_segs else host_part
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", raw_token).strip("_").upper()
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"API_{cleaned}" if cleaned else "API_CONN"
    cleaned = cleaned[:36]
    if len(cleaned) < 2:
        cleaned = f"{cleaned}_API"
    return cleaned


def _strip_oauth_suffix_for_base_url(token_url: str) -> str:
    parsed = urllib.parse.urlsplit(token_url)
    lower_path = parsed.path.rstrip("/").lower()
    base_path = parsed.path.rstrip("/")
    for suffix in _OAUTH_PATH_SUFFIXES:
        if lower_path.endswith(suffix):
            base_path = base_path[: len(base_path) - len(suffix)]
            break
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, base_path, "", "")).rstrip("/")


def parse_curl_for_connector(raw_text: str) -> ConnectorCurlSuggestion:
    """Phân tích lệnh cURL (Token endpoint hoặc Data endpoint) để điền tự động biểu mẫu REST API Connector."""
    parsed = parse_curl_command(raw_text)
    lower_headers = {k.lower(): (k, v) for k, v in parsed.headers.items()}
    auth_hdr_val = lower_headers["authorization"][1].strip() if "authorization" in lower_headers else ""

    safe_default_headers: dict[str, str] = {}
    detected_api_key_header: tuple[str, str] | None = None
    for orig_k, orig_v in parsed.headers.items():
        lk = orig_k.lower()
        if lk in _API_KEY_HEADER_CANDIDATES and detected_api_key_header is None:
            detected_api_key_header = (orig_k, orig_v)
            continue
        if lk in _IGNORED_DEFAULT_HEADERS:
            continue
        if any(sub in lk for sub in _SENSITIVE_HEADER_SUBSTRINGS):
            continue
        safe_default_headers[orig_k] = orig_v

    lower_url_path = urllib.parse.urlsplit(parsed.url).path.rstrip("/").lower()
    is_oauth_token_req = parsed.urlencoded_params.get("grant_type", "").strip().lower() == "client_credentials" or any(
        lower_url_path.endswith(sfx) for sfx in _OAUTH_PATH_SUFFIXES
    )

    code_guess = _suggest_code_from_url(parsed.url)
    notes: list[str] = []

    if is_oauth_token_req:
        inferred_base = _strip_oauth_suffix_for_base_url(parsed.url)
        cid = ""
        csec = ""
        oauth_mode: Literal["AUTO", "BASIC", "POST"] = "AUTO"

        if auth_hdr_val.lower().startswith("basic "):
            pair = _decode_basic_pair(auth_hdr_val[6:])
            if pair is not None:
                cid, csec = pair
                oauth_mode = "BASIC"
                notes.append("Đã tự giải mã Client ID & Client Secret từ header Authorization: Basic.")
        elif parsed.basic_user_flag and ":" in parsed.basic_user_flag:
            cid, csec = parsed.basic_user_flag.split(":", 1)
            oauth_mode = "BASIC"

        if not cid and "client_id" in parsed.urlencoded_params:
            cid = parsed.urlencoded_params.get("client_id", "")
            csec = parsed.urlencoded_params.get("client_secret", "")
            oauth_mode = "POST"

        scope = parsed.urlencoded_params.get("scope", "")
        return ConnectorCurlSuggestion(
            suggested_code=code_guess,
            suggested_name=f"Kết nối OAuth2 {code_guess}",
            base_url=inferred_base,
            auth_type="OAUTH2_CLIENT_CREDENTIALS",
            auth_token_url=parsed.url,
            auth_client_id=cid,
            auth_scope=scope,
            oauth_client_auth_method=oauth_mode,
            secret_value=csec,
            default_headers=safe_default_headers,
            verify_ssl=parsed.verify_ssl,
            notes=notes,
        )

    # Nhận diện Custom Login / Session Token Endpoint (VD: /api/TokenAuth/Authenticate, /auth/login, JSON body chứa password)
    parsed_u = urllib.parse.urlsplit(parsed.url)
    root_base_url = f"{parsed_u.scheme}://{parsed_u.netloc}"

    body_dict_keys_low: set[str] = set()
    pretty_login_body = parsed.raw_body or ""
    login_ct: Literal["JSON", "FORM"] = (
        "FORM" if (parsed.urlencoded_params and not (parsed.raw_body or "").strip().startswith("{")) else "JSON"
    )
    if parsed.raw_body and parsed.raw_body.strip().startswith("{"):
        try:
            loaded_lb = json.loads(parsed.raw_body)
            if isinstance(loaded_lb, dict):
                body_dict_keys_low = {str(k).lower() for k in loaded_lb}
                pretty_login_body = json.dumps(loaded_lb, ensure_ascii=False, indent=2)
                login_ct = "JSON"
        except ValueError:
            pass
    for fk in parsed.urlencoded_params:
        body_dict_keys_low.add(str(fk).lower())

    is_session_login_req = (
        not auth_hdr_val
        and not parsed.basic_user_flag
        and (
            any(marker in lower_url_path for marker in _SESSION_LOGIN_PATH_MARKERS)
            or bool(body_dict_keys_low & _SESSION_CREDENTIAL_BODY_KEYS)
        )
    )
    if is_session_login_req:
        notes.append(
            "Đã nhận diện cổng đăng nhập tùy chỉnh (SESSION_TOKEN): tự trích xuất Token (AUTO) "
            "và gắn Authorization: Bearer <token> cho các API tiếp theo."
        )
        return ConnectorCurlSuggestion(
            suggested_code=code_guess,
            suggested_name=f"Kết nối Session {code_guess}",
            base_url=root_base_url,
            auth_type="SESSION_TOKEN",
            auth_location="HEADER",
            auth_key_name="Authorization",
            login_url=parsed.url,
            login_method=parsed.method,
            login_content_type=login_ct,
            login_body=pretty_login_body,
            token_extract_path="AUTO",
            token_prefix="Bearer ",
            default_headers=safe_default_headers,
            verify_ssl=parsed.verify_ssl,
            notes=notes,
        )

    # Trường hợp người dùng dán thẳng lệnh cURL gọi dữ liệu vào Tab Kết nối

    if auth_hdr_val.lower().startswith("bearer "):
        tok = auth_hdr_val[7:].strip()
        notes.append(
            "Đã trích xuất Bearer Token tĩnh. Lưu ý: nếu đây là OAuth2 access_token ngắn hạn, "
            "hãy dán lệnh cURL lấy token (/oauth/token) để ReconHub tự động cấp mới token mỗi lần chạy."
        )
        return ConnectorCurlSuggestion(
            suggested_code=code_guess,
            suggested_name=f"Kết nối API {code_guess}",
            base_url=root_base_url,
            auth_type="BEARER",
            secret_value=tok,
            default_headers=safe_default_headers,
            verify_ssl=parsed.verify_ssl,
            notes=notes,
        )

    if auth_hdr_val.lower().startswith("basic ") or (parsed.basic_user_flag and ":" in parsed.basic_user_flag):
        basic_pair: tuple[str, str] | None = None
        if auth_hdr_val.lower().startswith("basic "):
            basic_pair = _decode_basic_pair(auth_hdr_val[6:])
        elif parsed.basic_user_flag and ":" in parsed.basic_user_flag:
            u_part, p_part = parsed.basic_user_flag.split(":", 1)
            basic_pair = (u_part, p_part)
        uname = basic_pair[0] if basic_pair else ""
        pw = basic_pair[1] if basic_pair else ""
        return ConnectorCurlSuggestion(
            suggested_code=code_guess,
            suggested_name=f"Kết nối Basic {code_guess}",
            base_url=root_base_url,
            auth_type="BASIC",
            auth_username=uname,
            secret_value=pw,
            default_headers=safe_default_headers,
            verify_ssl=parsed.verify_ssl,
            notes=notes,
        )

    if detected_api_key_header is not None:
        return ConnectorCurlSuggestion(
            suggested_code=code_guess,
            suggested_name=f"Kết nối API Key {code_guess}",
            base_url=root_base_url,
            auth_type="API_KEY",
            auth_location="HEADER",
            auth_key_name=detected_api_key_header[0],
            secret_value=detected_api_key_header[1],
            default_headers=safe_default_headers,
            verify_ssl=parsed.verify_ssl,
            notes=notes,
        )

    for qk in ("api_key", "apikey", "key", "access_key"):
        if qk in parsed.query_params:
            return ConnectorCurlSuggestion(
                suggested_code=code_guess,
                suggested_name=f"Kết nối API Key {code_guess}",
                base_url=root_base_url,
                auth_type="API_KEY",
                auth_location="QUERY",
                auth_key_name=qk,
                secret_value=parsed.query_params[qk],
                default_headers=safe_default_headers,
                verify_ssl=parsed.verify_ssl,
                notes=notes,
            )

    return ConnectorCurlSuggestion(
        suggested_code=code_guess,
        suggested_name=f"Kết nối REST {code_guess}",
        base_url=root_base_url,
        auth_type="NONE",
        default_headers=safe_default_headers,
        verify_ssl=parsed.verify_ssl,
        notes=notes,
    )


def parse_curl_for_flow(
    raw_text: str,
    *,
    connectors: Sequence[dict[str, Any]] = (),
    selected_connector_id: int | None = None,
) -> FlowCurlSuggestion:
    """Phân tích lệnh cURL lấy dữ liệu để tự khớp Connector, tách Endpoint tương đối, Query, Body JSON & tham số trang."""
    parsed = parse_curl_command(raw_text)
    notes: list[str] = []

    stripped_auth = any(
        any(sub in hk.lower() for sub in ("authorization", "api-key", "apikey", "cookie")) for hk in parsed.headers
    )
    if stripped_auth:
        notes.append("Đã tự lược bỏ header xác thực tĩnh trong cURL (phiên chạy sẽ dùng xác thực động từ Connector).")

    # Tìm Connector khớp tiền tố BASE_URL dài nhất (ưu tiên Connector đang chọn nếu khớp)
    matched_id: int | None = None
    matched_code: str | None = None
    matched_base = ""

    candidates: list[tuple[int, int, str, str]] = []
    for c in connectors:
        cid = int(c["id"])
        b_url = str(c.get("base_url") or "").rstrip("/")
        if b_url and (parsed.url == b_url or parsed.url.startswith(b_url + "/")):
            prio = 1 if (selected_connector_id is not None and cid == int(selected_connector_id)) else 0
            candidates.append((len(b_url), prio, str(c.get("code") or ""), b_url + f"|{cid}"))

    if candidates:
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        _, _, m_code, packed = candidates[0]
        b_str, cid_str = packed.rsplit("|", 1)
        matched_id = int(cid_str)
        matched_code = m_code
        matched_base = b_str
        rel_path = parsed.url[len(matched_base) :] or "/"
    else:
        split_u = urllib.parse.urlsplit(parsed.url)
        matched_base = f"{split_u.scheme}://{split_u.netloc}"
        rel_path = split_u.path or "/"

    if not rel_path.startswith("/"):
        rel_path = f"/{rel_path}"

    body_json_text = ""
    body_obj: dict[str, Any] | None = None
    if parsed.raw_body:
        try:
            loaded = json.loads(parsed.raw_body)
            body_json_text = json.dumps(loaded, ensure_ascii=False, indent=2)
            if isinstance(loaded, dict):
                body_obj = loaded
        except ValueError:
            body_json_text = parsed.raw_body

    # Tự phát hiện tham số phân trang phổ biến trong Body JSON hoặc Query
    detected_param = "page"
    detected_mode: Literal["NONE", "PAGE", "OFFSET", "CURSOR"] = "NONE"
    search_space: dict[str, Any] = {**(body_obj or {}), **parsed.query_params}
    lower_key_map = {str(k).lower(): str(k) for k in search_space}
    for cand in _PAGE_PARAM_CANDIDATES:
        if cand in lower_key_map:
            detected_param = lower_key_map[cand]
            notes.append(
                f"Phát hiện tham số '{detected_param}' trong request (bật Phân trang = PAGE/OFFSET/CURSOR nếu muốn quét nhiều trang tự động)."
            )
            break

    detected_size: int | None = None
    for s_cand in ("page_size", "pagesize", "per_page", "perpage", "limit", "maxresultcount", "size"):
        if s_cand in lower_key_map:
            raw_sv = search_space.get(lower_key_map[s_cand])
            if isinstance(raw_sv, int) and not isinstance(raw_sv, bool) and 1 <= raw_sv <= 5000:
                detected_size = raw_sv
                break
            if isinstance(raw_sv, str) and raw_sv.strip().isdigit() and 1 <= int(raw_sv.strip()) <= 5000:
                detected_size = int(raw_sv.strip())
                break

    return FlowCurlSuggestion(
        matched_connector_id=matched_id,
        matched_connector_code=matched_code,
        inferred_base_url=matched_base,
        endpoint_path=rel_path,
        method=parsed.method,
        query_params=parsed.query_params,
        body_json_text=body_json_text,
        detected_page_param=detected_param,
        detected_pagination_mode=detected_mode,
        detected_page_size=detected_size,
        stripped_auth_header=stripped_auth,
        notes=notes,
    )
