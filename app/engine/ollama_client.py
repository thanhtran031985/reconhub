"""Ollama Local Runtime Client dùng chung cho toàn hệ thống ReconHub (Task 129).

Thiết kế độc lập hoàn toàn với nghiệp vụ OCR để mọi phân hệ AI tương lai
(OCR Document Studio, AI SQL Assistant, Report Copilot, ...) đều tái sử dụng được.

Đặc điểm chính:
- Gọi trực tiếp Ollama Native REST API qua ``httpx`` thuần (0 dependency ngoài):
  ``/api/version``, ``/api/tags``, ``/api/ps``, ``/api/show``, ``/api/chat``, ``/api/generate``.
- Bảo mật 2 lớp kết hợp ``app/engine/ssrf_guard.py``:
  * Luôn chặn link-local / cloud metadata (``169.254.169.254``, ``fd00:ec2::/32``),
    scheme phi-HTTP và ``follow_redirects=False``.
  * Khi ``local_privacy_mode=True`` (mặc định): chỉ cho phép Loopback
    (``127.0.0.1``, ``::1``, ``localhost``) hoặc mạng riêng LAN/VPN (khi Admin bật
    ``allow_private_net=True``), CHẶN TUYỆT ĐỐI địa chỉ Public Internet.
- Không hardcode danh sách model hay tên model Vision: đọc động từ ``/api/tags``,
  ``/api/ps`` và ``/api/show``.
"""

from __future__ import annotations

import ipaddress
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.engine.ssrf_guard import ResolverFn, SSRFViolationError, validate_url
from app.schemas.errors import ErrorCode

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"

_DATA_URI_RE = re.compile(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL)
_VISION_FAMILY_HINTS: tuple[str, ...] = ("vl", "vision", "clip", "llava", "mllama", "minicpmv", "bakllava")


class OllamaClientError(Exception):
    """Ngoại lệ chuẩn cho mọi thao tác giao tiếp với Ollama Local Server."""

    def __init__(
        self,
        message: str,
        *,
        code: str = ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = message
        self.details = details or {}


@dataclass(frozen=True)
class OllamaModelInfo:
    """Thông tin 1 model đã tải trong Ollama (từ GET /api/tags)."""

    name: str
    size_bytes: int = 0
    parameter_size: str = ""
    quantization_level: str = ""
    family: str = ""
    families: tuple[str, ...] = ()
    modified_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "size_bytes": self.size_bytes,
            "size_gb": round(self.size_bytes / (1024**3), 2) if self.size_bytes > 0 else 0.0,
            "parameter_size": self.parameter_size,
            "quantization_level": self.quantization_level,
            "family": self.family,
            "families": list(self.families),
            "modified_at": self.modified_at,
        }


@dataclass(frozen=True)
class OllamaRunningModel:
    """Thông tin 1 model đang được nạp trong RAM/VRAM (từ GET /api/ps)."""

    name: str
    size_bytes: int = 0
    size_vram_bytes: int = 0
    expires_at: str = ""
    context_length: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "size_bytes": self.size_bytes,
            "size_gb": round(self.size_bytes / (1024**3), 2) if self.size_bytes > 0 else 0.0,
            "size_vram_bytes": self.size_vram_bytes,
            "size_vram_gb": round(self.size_vram_bytes / (1024**3), 2) if self.size_vram_bytes > 0 else 0.0,
            "expires_at": self.expires_at,
            "context_length": self.context_length,
        }


@dataclass(frozen=True)
class OllamaModelCapabilities:
    """Năng lực thực tế của model truy vấn động từ POST /api/show."""

    name: str
    supports_vision: bool = False
    context_length: int | None = None
    capabilities: tuple[str, ...] = ()
    family: str = ""
    parameter_size: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "supports_vision": self.supports_vision,
            "context_length": self.context_length,
            "capabilities": list(self.capabilities),
            "family": self.family,
            "parameter_size": self.parameter_size,
        }


@dataclass(frozen=True)
class OllamaChatMetrics:
    """Số liệu vận hành trả về từ 1 lời gọi POST /api/chat."""

    model: str
    duration_ms: int
    prompt_tokens: int = 0
    eval_tokens: int = 0
    used_schema_format: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "duration_ms": self.duration_ms,
            "prompt_tokens": self.prompt_tokens,
            "eval_tokens": self.eval_tokens,
            "used_schema_format": self.used_schema_format,
        }


@dataclass(frozen=True)
class OllamaChatResponse:
    """Kết quả văn bản và telemetry từ POST /api/chat."""

    content: str
    metrics: OllamaChatMetrics
    raw: dict[str, Any] = field(default_factory=dict)


def _strip_data_uri_to_b64(img: str) -> str:
    cleaned = img.strip()
    match = _DATA_URI_RE.match(cleaned)
    if match:
        return match.group(2).strip()
    return cleaned


def _normalize_base_url(base_url: str | None) -> str:
    raw = (base_url or "").strip().rstrip("/")
    if not raw:
        return DEFAULT_OLLAMA_BASE_URL
    # Hỗ trợ trường hợp user nhập kèm hậu tố /api hoặc /v1
    for suffix in ("/api/chat", "/api/generate", "/api/tags", "/api", "/v1"):
        if raw.endswith(suffix):
            raw = raw[: -len(suffix)].rstrip("/")
            break
    return raw or DEFAULT_OLLAMA_BASE_URL


def model_name_matches(requested: str, installed_names: list[str]) -> bool:
    """So khớp tên model theo quy ước tag của Ollama (``qwen2.5`` khớp ``qwen2.5:latest``)."""
    req = requested.strip().lower()
    if not req:
        return False
    req_with_latest = req if ":" in req else f"{req}:latest"
    for candidate in installed_names:
        cand = candidate.strip().lower()
        cand_with_latest = cand if ":" in cand else f"{cand}:latest"
        if cand == req or cand_with_latest == req_with_latest:
            return True
    return False


def _is_loopback_or_private_ip(ip_text: str) -> tuple[bool, bool]:
    """Trả về ``(is_loopback, is_private_lan)`` cho địa chỉ IP đã vượt qua ssrf_guard."""
    parsed = ipaddress.ip_address(ip_text)
    if parsed.is_loopback:
        return True, False
    if parsed.is_private:
        return False, True
    return False, False


def validate_ollama_endpoint(
    url: str,
    *,
    allow_private_net: bool = False,
    local_privacy_mode: bool = True,
    resolver: ResolverFn | None = None,
) -> list[str]:
    """Kiểm tra URL Ollama theo 2 lớp: ``ssrf_guard`` + ``local_privacy_mode``.

    - Luôn chặn link-local / cloud metadata, scheme phi-HTTP, zone index.
    - Luôn cho phép loopback (``127.0.0.1``, ``::1``, ``localhost``) cho dịch vụ Ollama cục bộ.
    - Mạng riêng LAN/VPN (RFC1918) chỉ được phép khi ``allow_private_net=True``.
    - Khi ``local_privacy_mode=True``: CHẶN TUYỆT ĐỐI mọi địa chỉ Public Internet.
    """
    try:
        resolved_ips = validate_url(
            url,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=True,
            resolver=resolver,
        )
    except SSRFViolationError as exc:
        raise OllamaClientError(
            f"Địa chỉ máy chủ Ollama bị chặn bởi chính sách an toàn mạng: {exc}",
            code=ErrorCode.SSRF_BLOCKED.value,
        ) from exc

    if local_privacy_mode:
        for ip_text in resolved_ips:
            is_loopback, is_private = _is_loopback_or_private_ip(ip_text)
            if not (is_loopback or (allow_private_net and is_private)):
                raise OllamaClientError(
                    f"Chế độ bảo mật nội bộ (Local Privacy Mode) chặn gửi dữ liệu chứng từ ra địa chỉ Public Internet ({ip_text}). "
                    "Hãy dùng http://127.0.0.1:11434 hoặc máy chủ Ollama trong mạng nội bộ LAN/VPN.",
                    code=ErrorCode.SSRF_BLOCKED.value,
                    details={"blocked_ip": ip_text, "local_privacy_mode": True},
                )
    return resolved_ips


class OllamaRuntimeClient:
    """Client thuần Python (``httpx``) giao tiếp với Ollama Native REST API."""

    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout_sec: int = 180,
        allow_private_net: bool = False,
        local_privacy_mode: bool = True,
        headers: dict[str, str] | None = None,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
        resolver: ResolverFn | None = None,
    ) -> None:
        self.base_url = _normalize_base_url(base_url)
        self.timeout_sec = max(5, int(timeout_sec))
        self.allow_private_net = bool(allow_private_net)
        self.local_privacy_mode = bool(local_privacy_mode)
        self._headers = dict(headers or {})
        self._api_key = api_key
        self._transport = transport
        self._resolver = resolver

    def _sanitize_secret(self, text: str) -> str:
        sanitized = text
        if self._api_key:
            sanitized = sanitized.replace(self._api_key, "[REDACTED]")
        for val in self._headers.values():
            if val and len(str(val)) >= 8:
                sanitized = sanitized.replace(str(val), "[REDACTED]")
        return sanitized

    def _build_headers(self) -> dict[str, str]:
        merged: dict[str, str] = {"Content-Type": "application/json"}
        if self._api_key:
            merged["Authorization"] = f"Bearer {self._api_key}"
        for k, v in self._headers.items():
            clean_k = str(k).strip()
            if clean_k:
                merged[clean_k] = str(v)
        return merged

    def _request_raw(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout_override: float | None = None,
    ) -> httpx.Response:
        url = f"{self.base_url}{path}"
        validate_ollama_endpoint(
            url,
            allow_private_net=self.allow_private_net,
            local_privacy_mode=self.local_privacy_mode,
            resolver=self._resolver,
        )
        timeout = float(timeout_override if timeout_override is not None else self.timeout_sec)
        try:
            with httpx.Client(
                timeout=timeout,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                return client.request(method, url, headers=self._build_headers(), json=json_body)
        except httpx.TimeoutException as exc:
            raise OllamaClientError(
                f"Hết thời gian chờ ({int(timeout)}s) khi gọi Ollama tại {self.base_url}. "
                "Nếu đang chạy trên CPU Windows, hãy tăng Timeout hoặc dùng model nhẹ hơn.",
                code=ErrorCode.OCR_OLLAMA_UNREACHABLE.value,
                details={"base_url": self.base_url, "timeout_sec": int(timeout)},
            ) from exc
        except httpx.HTTPError as exc:
            raise OllamaClientError(
                self._sanitize_secret(
                    f"Không kết nối được tới dịch vụ Ollama tại {self.base_url} ({exc}). "
                    "Vui lòng kiểm tra Ollama đã khởi động trên máy chủ chưa."
                ),
                code=ErrorCode.OCR_OLLAMA_UNREACHABLE.value,
                details={"base_url": self.base_url},
            ) from exc

    def _parse_json_response(self, response: httpx.Response, *, model_hint: str | None = None) -> dict[str, Any]:
        if response.status_code == 404:
            err_text = self._sanitize_secret(response.text[:300])
            if model_hint:
                raise OllamaClientError(
                    f"Model '{model_hint}' chưa được tải trong Ollama tại {self.base_url}. "
                    f"Hãy chạy lệnh: ollama pull {model_hint}",
                    code=ErrorCode.OCR_OLLAMA_MODEL_NOT_FOUND.value,
                    details={"model": model_hint, "pull_command": f"ollama pull {model_hint}", "error_preview": err_text},
                )
            raise OllamaClientError(
                f"Endpoint Ollama trả về HTTP 404 tại {self.base_url}.",
                code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
                details={"status_code": 404, "error_preview": err_text},
            )

        if response.status_code >= 400:
            err_text = self._sanitize_secret(response.text[:300])
            if model_hint and "not found" in err_text.lower() and "model" in err_text.lower():
                raise OllamaClientError(
                    f"Model '{model_hint}' chưa được tải trong Ollama tại {self.base_url}. "
                    f"Hãy chạy lệnh: ollama pull {model_hint}",
                    code=ErrorCode.OCR_OLLAMA_MODEL_NOT_FOUND.value,
                    details={"model": model_hint, "pull_command": f"ollama pull {model_hint}", "error_preview": err_text},
                )
            raise OllamaClientError(
                f"Ollama trả về mã lỗi HTTP {response.status_code}: {err_text}",
                code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
                details={"status_code": response.status_code, "error_preview": err_text},
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise OllamaClientError(
                "Phản hồi từ Ollama không phải JSON hợp lệ.",
                code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
            ) from exc
        if not isinstance(data, dict):
            raise OllamaClientError(
                "Phản hồi từ Ollama không phải đối tượng JSON.",
                code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
            )
        return data

    def get_version(self) -> str:
        """Lấy phiên bản Ollama đang chạy (``GET /api/version``)."""
        resp = self._request_raw("GET", "/api/version", timeout_override=min(15.0, float(self.timeout_sec)))
        data = self._parse_json_response(resp)
        return str(data.get("version") or "").strip() or "unknown"

    def list_installed_models(self) -> list[OllamaModelInfo]:
        """Liệt kê toàn bộ model đã cài đặt trên máy Ollama (``GET /api/tags``)."""
        resp = self._request_raw("GET", "/api/tags", timeout_override=min(20.0, float(self.timeout_sec)))
        data = self._parse_json_response(resp)
        raw_models = data.get("models")
        if not isinstance(raw_models, list):
            return []
        result: list[OllamaModelInfo] = []
        for item in raw_models:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("model") or "").strip()
            if not name:
                continue
            raw_details = item.get("details")
            details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
            raw_families = details.get("families")
            families = tuple(str(f) for f in raw_families if f) if isinstance(raw_families, list) else ()
            result.append(
                OllamaModelInfo(
                    name=name,
                    size_bytes=int(item.get("size") or 0),
                    parameter_size=str(details.get("parameter_size") or ""),
                    quantization_level=str(details.get("quantization_level") or ""),
                    family=str(details.get("family") or ""),
                    families=families,
                    modified_at=str(item.get("modified_at") or ""),
                )
            )
        return result

    def list_running_models(self) -> list[OllamaRunningModel]:
        """Liệt kê model đang nạp trong RAM/VRAM (``GET /api/ps``)."""
        resp = self._request_raw("GET", "/api/ps", timeout_override=min(15.0, float(self.timeout_sec)))
        data = self._parse_json_response(resp)
        raw_models = data.get("models")
        if not isinstance(raw_models, list):
            return []
        result: list[OllamaRunningModel] = []
        for item in raw_models:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("model") or "").strip()
            if not name:
                continue
            ctx_len = item.get("context_length")
            result.append(
                OllamaRunningModel(
                    name=name,
                    size_bytes=int(item.get("size") or 0),
                    size_vram_bytes=int(item.get("size_vram") or 0),
                    expires_at=str(item.get("expires_at") or ""),
                    context_length=int(ctx_len) if isinstance(ctx_len, int) else None,
                )
            )
        return result

    def show_model_info(self, model: str) -> OllamaModelCapabilities:
        """Truy vấn năng lực thực tế của model từ ``POST /api/show`` (tự phát hiện Vision & context)."""
        clean_model = model.strip()
        resp = self._request_raw(
            "POST",
            "/api/show",
            json_body={"model": clean_model},
            timeout_override=min(20.0, float(self.timeout_sec)),
        )
        data = self._parse_json_response(resp, model_hint=clean_model)

        raw_caps = data.get("capabilities")
        caps = tuple(str(c).lower() for c in raw_caps if c) if isinstance(raw_caps, list) else ()
        raw_details = data.get("details")
        details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
        family = str(details.get("family") or "").lower()
        raw_families = details.get("families")
        families = [str(f).lower() for f in raw_families if f] if isinstance(raw_families, list) else []

        supports_vision = (
            "vision" in caps
            or bool(data.get("projector_info"))
            or any(hint in family for hint in _VISION_FAMILY_HINTS)
            or any(any(hint in fam for hint in _VISION_FAMILY_HINTS) for fam in families)
        )

        context_length: int | None = None
        model_info = data.get("model_info")
        if isinstance(model_info, dict):
            for key, value in model_info.items():
                if str(key).endswith("context_length") and isinstance(value, int):
                    context_length = value
                    break

        return OllamaModelCapabilities(
            name=clean_model,
            supports_vision=supports_vision,
            context_length=context_length,
            capabilities=caps,
            family=str(details.get("family") or ""),
            parameter_size=str(details.get("parameter_size") or ""),
        )

    def unload_model(self, model: str) -> bool:
        """Giải phóng RAM/VRAM của 1 model ngay lập tức bằng ``keep_alive = 0``."""
        clean_model = model.strip()
        if not clean_model:
            return False
        resp = self._request_raw(
            "POST",
            "/api/generate",
            json_body={"model": clean_model, "prompt": "", "keep_alive": 0, "stream": False},
            timeout_override=min(30.0, float(self.timeout_sec)),
        )
        self._parse_json_response(resp, model_hint=clean_model)
        return True

    def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        images_b64: list[str] | None = None,
        format_schema: dict[str, Any] | str | None = None,
        options: dict[str, Any] | None = None,
        keep_alive: str | int | None = None,
        think: bool | str | None = None,
    ) -> OllamaChatResponse:
        """Gửi yêu cầu ``POST /api/chat`` (non-streaming) hỗ trợ Structured Outputs & Vision."""
        clean_model = model.strip()
        prepared_messages = [dict(m) for m in messages]
        if images_b64:
            clean_images = [_strip_data_uri_to_b64(img) for img in images_b64 if img and img.strip()]
            if clean_images:
                # Đính kèm ảnh vào tin nhắn user cuối cùng theo đặc tả Ollama /api/chat
                attached = False
                for msg in reversed(prepared_messages):
                    if str(msg.get("role", "")).lower() == "user":
                        msg["images"] = clean_images
                        attached = True
                        break
                if not attached:
                    prepared_messages.append({"role": "user", "content": "", "images": clean_images})

        payload: dict[str, Any] = {
            "model": clean_model,
            "messages": prepared_messages,
            "stream": False,
        }
        used_schema_format = isinstance(format_schema, dict)
        if format_schema is not None:
            payload["format"] = format_schema
        if options:
            payload["options"] = dict(options)
        if keep_alive is not None and str(keep_alive).strip() != "":
            payload["keep_alive"] = keep_alive
        if think is not None:
            payload["think"] = think

        started = time.perf_counter()
        resp = self._request_raw("POST", "/api/chat", json_body=payload)

        # Fallback an toàn nếu phiên bản Ollama cũ không hỗ trợ mức think dạng chuỗi ("low"|"medium"|"high")
        if resp.status_code == 400 and isinstance(think, str):
            payload = dict(payload)
            payload["think"] = True
            resp = self._request_raw("POST", "/api/chat", json_body=payload)

        # Fallback an toàn nếu phiên bản Ollama cũ không hỗ trợ JSON Schema object ở tham số format
        if resp.status_code == 400 and isinstance(format_schema, dict):
            fallback_payload = dict(payload)
            fallback_payload["format"] = "json"
            used_schema_format = False
            resp = self._request_raw("POST", "/api/chat", json_body=fallback_payload)

        data = self._parse_json_response(resp, model_hint=clean_model)
        elapsed_ms = int((time.perf_counter() - started) * 1000)

        message_obj = data.get("message")
        content = str(message_obj.get("content") or "") if isinstance(message_obj, dict) else ""

        total_ns = data.get("total_duration")
        duration_ms = int(total_ns // 1_000_000) if isinstance(total_ns, int) and total_ns > 0 else elapsed_ms
        metrics = OllamaChatMetrics(
            model=str(data.get("model") or clean_model),
            duration_ms=duration_ms,
            prompt_tokens=int(data.get("prompt_eval_count") or 0),
            eval_tokens=int(data.get("eval_count") or 0),
            used_schema_format=used_schema_format,
        )
        return OllamaChatResponse(content=content, metrics=metrics, raw=data)
