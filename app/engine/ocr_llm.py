"""Multi-LLM Provider Adapter, Self-Correction Loop & Ollama Local Stub cho OCR Document Studio (Task 128).

Hỗ trợ thống nhất 4 loại provider:
- ``OPENAI_COMPATIBLE`` (OpenAI, Azure OpenAI, vLLM, LiteLLM, OpenRouter, ...)
- ``GEMINI`` (Google Gemini Native API, truyền key qua header ``x-goog-api-key``)
- ``ANTHROPIC`` (Claude Messages API)
- ``OLLAMA_LOCAL`` (Runtime Ollama Local qua ``OllamaRuntimeClient`` — Task 129)

Mọi HTTP request đều đi qua ``ssrf_guard.validate_url`` trước khi kết nối, không bao giờ
ghi/lộ ``api_key`` vào exception hay log, và bảo toàn header tùy chỉnh người dùng khai báo.
"""

from __future__ import annotations

import json
import re
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, ClassVar

import httpx

from app.engine.ocr_prompt import BuiltOcrPrompt, build_self_correction_prompt, strip_schema_descriptions
from app.engine.ollama_client import (
    DEFAULT_OLLAMA_BASE_URL,
    OllamaChatMetrics,
    OllamaClientError,
    OllamaRuntimeClient,
    model_name_matches,
)
from app.engine.ssrf_guard import ResolverFn, SSRFViolationError, validate_url
from app.schemas.errors import ErrorCode
from app.schemas.ocr import (
    OcrExecMode,
    OcrExtractionResult,
    OcrLineDTO,
    OcrProviderType,
    OcrValidationRules,
    ThinkingLevel,
    normalize_fallback_models,
    normalize_thinking_level,
)

OLLAMA_NOT_ENABLED_MESSAGE = (
    "Ollama Local chưa bật runtime trong phiên bản này "
    "(đã chuẩn bị sẵn giao diện và cấu hình prompt cho Task 129)."
)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_DATA_URI_RE = re.compile(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL)
_RETRYABLE_HTTP_STATUSES: tuple[int, ...] = (429, 502, 503, 504)
_RETRY_BACKOFF_SECONDS: tuple[float, ...] = (1.0, 2.2)
DEFAULT_RATE_LIMIT_COOLDOWN_SEC = 60.0
_LIMIT_OR_OVERLOAD_CUES: tuple[str, ...] = (
    "429",
    "503",
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
    "quota",
    "resource_exhausted",
    "per day",
    "per_day",
    "overloaded",
    "capacity",
    "exceeded",
)

_MODEL_COOLDOWN_LOCK = threading.Lock()
_MODEL_COOLDOWN_UNTIL: dict[tuple[str, str], float] = {}


def clear_model_cooldowns() -> None:
    """Xóa toàn bộ bộ nhớ cooldown 429 của các model (dùng khi cập nhật Provider hoặc chạy test)."""
    with _MODEL_COOLDOWN_LOCK:
        _MODEL_COOLDOWN_UNTIL.clear()


def mark_model_rate_limited(
    provider_key: str,
    model_name: str,
    *,
    cooldown_sec: float = DEFAULT_RATE_LIMIT_COOLDOWN_SEC,
) -> None:
    """Đánh dấu model vừa chạm ngưỡng limit để bỏ qua tạm thời trong ~60s ở các lần gọi kế tiếp."""
    p_key = (provider_key or "DEFAULT").strip().upper()
    m_key = (model_name or "").strip().casefold()
    if not m_key or cooldown_sec <= 0:
        return
    until = time.monotonic() + float(cooldown_sec)
    with _MODEL_COOLDOWN_LOCK:
        _MODEL_COOLDOWN_UNTIL[(p_key, m_key)] = until


def is_model_rate_limited(provider_key: str, model_name: str) -> bool:
    """Kiểm tra model có đang trong cửa sổ cooldown sau khi hết limit hay không."""
    p_key = (provider_key or "DEFAULT").strip().upper()
    m_key = (model_name or "").strip().casefold()
    if not m_key:
        return False
    now = time.monotonic()
    with _MODEL_COOLDOWN_LOCK:
        expired = [k for k, ts in _MODEL_COOLDOWN_UNTIL.items() if ts <= now]
        for k in expired:
            _MODEL_COOLDOWN_UNTIL.pop(k, None)
        return _MODEL_COOLDOWN_UNTIL.get((p_key, m_key), 0.0) > now


def order_candidates_with_cooldown(
    candidates: list[Any],
    *,
    key_fn: Callable[[Any], tuple[str, str]],
) -> list[Any]:
    """Đưa các model đang trong cooldown xuống cuối danh sách (giữ nguyên thứ tự ưu tiên phần còn lại)."""
    if len(candidates) <= 1:
        return list(candidates)
    ready: list[Any] = []
    cooled: list[Any] = []
    for item in candidates:
        p_key, m_key = key_fn(item)
        if is_model_rate_limited(p_key, m_key):
            cooled.append(item)
        else:
            ready.append(item)
    return [*ready, *cooled]


def is_limit_or_overload_error(exc: BaseException) -> bool:
    """Nhận diện lỗi hết limit/quota (HTTP 429) hoặc quá tải tạm thời (503) để chuyển model fallback."""
    details = getattr(exc, "details", None)
    if isinstance(details, dict) and details.get("status_code") in (429, 503):
        return True
    raw_code = getattr(exc, "code", None)
    code_str = str(getattr(raw_code, "value", raw_code) or "")
    if code_str == ErrorCode.SSRF_BLOCKED.value:
        return False
    chunks = [str(getattr(exc, "message", "") or exc)]
    if isinstance(details, dict) and details.get("error_preview"):
        chunks.append(str(details["error_preview"]))
    hay = " ".join(chunks).lower()
    if "401" in hay or "unauthorized" in hay or "invalid api key" in hay or "api key not valid" in hay:
        return False
    return any(cue in hay for cue in _LIMIT_OR_OVERLOAD_CUES)


def extract_fallback_models(extra_config: dict[str, Any] | None, *, primary_model: str | None = None) -> list[str]:
    """Đọc và chuẩn hóa danh sách model fallback từ extra_config của Provider."""
    if not isinstance(extra_config, dict):
        return []
    return normalize_fallback_models(extra_config.get("fallback_models"), primary_model=primary_model)


def expand_provider_model_configs(
    primary_cfg: LlmProviderConfig,
    *,
    fallback_provider_cfgs: list[LlmProviderConfig] | None = None,
) -> list[LlmProviderConfig]:
    """Trải phẳng chuỗi LlmProviderConfig theo thứ tự: model chính -> fallback_models -> fallback providers."""
    raw_list: list[LlmProviderConfig] = []
    seen: set[tuple[str, str]] = set()
    for base_cfg in [primary_cfg, *(fallback_provider_cfgs or [])]:
        p_model = (base_cfg.model_name or "").strip()
        models_for_cfg: list[str] = []
        if p_model:
            models_for_cfg.append(p_model)
        for fb_m in extract_fallback_models(base_cfg.extra_config, primary_model=p_model):
            models_for_cfg.append(fb_m)
        if not models_for_cfg:
            models_for_cfg.append("")
        for m_name in models_for_cfg:
            dedup_key = (base_cfg.code.strip().upper(), m_name.strip().casefold())
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            extra_clean = dict(base_cfg.extra_config or {})
            extra_clean.pop("_has_fallback_models", None)
            raw_list.append(replace(base_cfg, model_name=m_name, extra_config=extra_clean))

    total = len(raw_list)
    out: list[LlmProviderConfig] = []
    for idx, item in enumerate(raw_list):
        if idx + 1 < total:
            extra_flag = dict(item.extra_config or {})
            extra_flag["_has_fallback_models"] = True
            out.append(replace(item, extra_config=extra_flag))
        else:
            out.append(item)
    return out


def _retry_sleep(delay_sec: float) -> None:
    """Tách hàm sleep khi retry lỗi HTTP tạm thời để dễ kiểm thử đơn vị."""
    if delay_sec > 0:
        time.sleep(delay_sec)


class OcrLlmError(Exception):
    """Ngoại lệ chuẩn cho tầng gọi LLM và phân tích JSON trả về."""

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
        self.details = details


@dataclass(frozen=True)
class LlmProviderConfig:
    """Cấu hình chuẩn hóa cho một LLM Provider."""

    code: str
    name: str
    provider_type: OcrProviderType
    base_url: str
    model_name: str
    exec_mode: OcrExecMode = "TEXT_ONLY"
    api_key: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    timeout_sec: int = 60
    allow_private_net: bool = False
    extra_config: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LlmPingResult:
    """Kết quả kiểm tra kết nối (Test Connection / Ping) tới LLM Provider."""

    ok: bool
    latency_ms: int
    message: str
    model_name: str
    status_code: int | None = None
    details: dict[str, Any] = field(default_factory=dict)


def _split_data_uri(img_b64: str) -> tuple[str, str]:
    """Tách media_type và phần base64 thuần từ chuỗi ảnh đầu vào."""
    cleaned = img_b64.strip()
    match = _DATA_URI_RE.match(cleaned)
    if match:
        return match.group(1), match.group(2).strip()
    return "image/png", cleaned


class BaseLLMProvider(ABC):
    """Lớp cơ sở cho mọi adapter gọi LLM trong OCR Document Studio."""

    def __init__(
        self,
        config: LlmProviderConfig,
        *,
        transport: httpx.BaseTransport | None = None,
        resolver: ResolverFn | None = None,
    ) -> None:
        self.config = config
        self._transport = transport
        self._resolver = resolver

    @abstractmethod
    def extract(
        self,
        prompt: BuiltOcrPrompt,
        *,
        images_b64: list[str] | None = None,
    ) -> dict[str, Any]:
        """Gửi prompt (và ảnh nếu chế độ VISION) tới LLM và trả về dict JSON đã parse."""

    @abstractmethod
    def ping(self) -> LlmPingResult:
        """Kiểm tra kết nối và xác thực tới LLM Provider."""

    def with_model(self, model_name: str, *, has_more_fallbacks: bool = False) -> BaseLLMProvider:
        """Nhân bản provider hiện tại với model khác (giữ nguyên transport, resolver, api_key và headers)."""
        clean_model = model_name.strip()
        cur_flag = bool((self.config.extra_config or {}).get("_has_fallback_models"))
        if clean_model == self.config.model_name.strip() and cur_flag == has_more_fallbacks:
            return self
        extra = dict(self.config.extra_config or {})
        if has_more_fallbacks:
            extra["_has_fallback_models"] = True
        else:
            extra.pop("_has_fallback_models", None)
        new_cfg = replace(self.config, model_name=clean_model, extra_config=extra)
        if type(self) in (OpenAICompatibleProvider, GeminiNativeProvider, AnthropicProvider, OllamaLocalProvider):
            return type(self)(new_cfg, transport=self._transport, resolver=self._resolver)
        return build_llm_provider(new_cfg, transport=self._transport, resolver=self._resolver)

    def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.1,
        max_tokens: int = 800,
        think_level: ThinkingLevel | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Gửi hội thoại multi-turn (system/user/assistant) và trả về (raw_text, metrics)."""
        raise OcrLlmError(f"Provider {self.config.provider_type} chưa hỗ trợ chat_completion.")

    def _effective_thinking_level(self, think_level: ThinkingLevel | None = None) -> ThinkingLevel:
        if think_level is not None:
            norm = normalize_thinking_level(think_level, default="auto")
            if norm != "auto":
                return norm
        extra = self.config.extra_config or {}
        if "thinking_level" in extra and extra["thinking_level"] is not None:
            return normalize_thinking_level(extra["thinking_level"], default="auto")
        return "auto"

    def _validate_endpoint_url(self, url: str) -> None:
        """Kiểm tra URL đích qua SSRF guard trước khi gửi HTTP request."""
        try:
            if self._resolver is not None:
                validate_url(
                    url,
                    allow_private_net=self.config.allow_private_net,
                    resolver=self._resolver,
                )
            else:
                validate_url(url, allow_private_net=self.config.allow_private_net)
        except SSRFViolationError as exc:
            raise OcrLlmError(
                self._sanitize_secret(f"URL endpoint bị chặn bởi chính sách chống SSRF: {exc}"),
                code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
            ) from exc

    def _sanitize_secret(self, text: str) -> str:
        """Che toàn bộ API key nếu lỡ xuất hiện trong thông báo lỗi."""
        sanitized = text
        if self.config.api_key:
            sanitized = sanitized.replace(self.config.api_key, "[REDACTED]")
        return sanitized

    def _merge_headers(self, default_headers: dict[str, str]) -> dict[str, str]:
        """Ghép header mặc định với header tùy chỉnh của người dùng (bảo toàn cấu hình user)."""
        merged = dict(default_headers)
        for key, value in self.config.headers.items():
            clean_key = str(key).strip()
            if clean_key:
                merged[clean_key] = str(value)
        return merged

    def _build_client(self) -> httpx.Client:
        """Khởi tạo httpx.Client không tự follow redirect để bảo vệ SSRF."""
        total_t = max(1.0, float(self.config.timeout_sec))
        timeout_cfg = httpx.Timeout(total_t, connect=min(15.0, total_t))
        return httpx.Client(
            timeout=timeout_cfg,
            transport=self._transport,
            follow_redirects=False,
        )

    def _compute_retry_delay(self, attempt_idx: int, response: httpx.Response | None = None) -> float:
        if self._transport is not None:
            return 0.0
        base_delay = _RETRY_BACKOFF_SECONDS[min(attempt_idx, len(_RETRY_BACKOFF_SECONDS) - 1)]
        if response is not None:
            ra_hdr = (response.headers.get("Retry-After") or "").strip()
            if ra_hdr:
                try:
                    ra_val = float(ra_hdr)
                    if 0 < ra_val <= 8.0:
                        return ra_val
                except ValueError:
                    pass
        return base_delay

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Gửi HTTP request có kiểm tra SSRF, tự retry lỗi tạm thời (502/503/504/429) và xử lý lỗi an toàn."""
        self._validate_endpoint_url(url)
        max_attempts = 1 + len(_RETRY_BACKOFF_SECONDS)
        response: httpx.Response | None = None
        with self._build_client() as client:
            for attempt_idx in range(max_attempts):
                try:
                    response = client.request(method, url, headers=headers, json=json_body)
                except httpx.TimeoutException as exc:
                    raise OcrLlmError(
                        f"Hết thời gian chờ ({self.config.timeout_sec}s) khi gọi nhà cung cấp {self.config.name}.",
                        code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
                    ) from exc
                except (httpx.ConnectError, httpx.RemoteProtocolError) as exc:
                    if attempt_idx + 1 < max_attempts:
                        _retry_sleep(self._compute_retry_delay(attempt_idx))
                        continue
                    raise OcrLlmError(
                        self._sanitize_secret(f"Lỗi kết nối tới nhà cung cấp {self.config.name}: {exc}"),
                        code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
                    ) from exc
                except httpx.HTTPError as exc:
                    raise OcrLlmError(
                        self._sanitize_secret(f"Lỗi kết nối tới nhà cung cấp {self.config.name}: {exc}"),
                        code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
                    ) from exc

                if response.status_code in _RETRYABLE_HTTP_STATUSES and attempt_idx + 1 < max_attempts:
                    # Nếu HTTP 429 là lỗi hết quota ngày/tháng hoặc đang có model fallback phía sau,
                    # dừng retry sleep ngay để chuyển tức thì sang model dự phòng kế tiếp.
                    if response.status_code == 429:
                        low_body = response.text[:600].lower()
                        if (
                            bool((self.config.extra_config or {}).get("_has_fallback_models"))
                            or "per day" in low_body
                            or "per_day" in low_body
                            or "exceeded your current quota" in low_body
                        ):
                            break
                    _retry_sleep(self._compute_retry_delay(attempt_idx, response))
                    continue
                break

        assert response is not None
        if response.status_code >= 400:
            body_preview = self._sanitize_secret(response.text[:300])
            low_preview = body_preview.lower()
            if response.status_code == 503:
                err_msg = (
                    f"Nhà cung cấp {self.config.name} đang quá tải tạm thời "
                    f"(mã lỗi HTTP 503 sau {max_attempts} lần thử). Vui lòng thử lại sau vài giây hoặc đổi model."
                )
            elif response.status_code == 429:
                if "per day" in low_preview or "exceeded your current quota" in low_preview:
                    err_msg = (
                        f"Nhà cung cấp {self.config.name} đã chạm trần quota gói hiện tại (HTTP 429 — hết lượt gọi trong ngày cho model "
                        f"'{self.config.model_name}'). Vui lòng đổi model (vd gemini-2.5-flash / gemini-2.5-flash-lite), đổi API key hoặc dùng provider dự phòng."
                    )
                else:
                    err_msg = (
                        f"Nhà cung cấp {self.config.name} giới hạn tần suất gọi "
                        f"(mã lỗi HTTP 429 sau {max_attempts} lần thử). Vui lòng thử lại sau ít phút."
                    )
            else:
                err_msg = f"Nhà cung cấp {self.config.name} trả về mã lỗi HTTP {response.status_code}."
            raise OcrLlmError(
                err_msg,
                code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
                details={
                    "status_code": response.status_code,
                    "attempts": max_attempts if response.status_code in _RETRYABLE_HTTP_STATUSES else 1,
                    "error_preview": body_preview,
                },
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise OcrLlmError(
                f"Phản hồi từ nhà cung cấp {self.config.name} không phải JSON hợp lệ.",
                code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
            ) from exc

        if not isinstance(data, dict):
            raise OcrLlmError(
                f"Phản hồi JSON từ nhà cung cấp {self.config.name} không phải đối tượng (object).",
                code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
            )
        return data

    @staticmethod
    def _parse_json_object(raw_content: str) -> dict[str, Any]:
        """Phân tích chuỗi nội dung trả về từ LLM thành dict JSON (tự bóc markdown fence)."""
        text = (raw_content or "").strip()
        if not text:
            raise OcrLlmError(
                "Phản hồi từ LLM rỗng, không có dữ liệu JSON.",
                code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
            )

        # 1. Thử parse trực tiếp
        try:
            direct = json.loads(text)
            if isinstance(direct, dict):
                return direct
        except ValueError:
            pass

        # 2. Tách markdown code fence ```json ... ```
        for match in _JSON_FENCE_RE.finditer(text):
            candidate = match.group(1).strip()
            if not candidate:
                continue
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, dict):
                    return parsed
            except ValueError:
                continue

        # 3. Tìm đối tượng JSON đầu tiên trong chuỗi văn bản
        decoder = json.JSONDecoder()
        search_from = 0
        while True:
            brace_idx = text.find("{", search_from)
            if brace_idx < 0:
                break
            try:
                obj, _end_idx = decoder.raw_decode(text, brace_idx)
                if isinstance(obj, dict):
                    return obj
            except ValueError:
                pass
            search_from = brace_idx + 1

        raise OcrLlmError(
            "Không thể phân tích đối tượng JSON hợp lệ từ phản hồi của LLM.",
            code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
        )


class OpenAICompatibleProvider(BaseLLMProvider):
    """Adapter cho OpenAI và mọi endpoint tương thích chuẩn ``/chat/completions``."""

    def _chat_url(self) -> str:
        base = self.config.base_url.strip().rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _models_url(self) -> str:
        base = self.config.base_url.strip().rstrip("/")
        if base.endswith("/chat/completions"):
            base = base[: -len("/chat/completions")]
        return f"{base}/models"

    def _auth_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return self._merge_headers(headers)

    def extract(
        self,
        prompt: BuiltOcrPrompt,
        *,
        images_b64: list[str] | None = None,
    ) -> dict[str, Any]:
        use_vision = (self.config.exec_mode == "VISION" or prompt.exec_mode == "VISION") and bool(images_b64)
        user_content: str | list[dict[str, Any]]
        if use_vision and images_b64:
            parts: list[dict[str, Any]] = [{"type": "text", "text": prompt.user_prompt}]
            for img in images_b64:
                media_type, raw_b64 = _split_data_uri(img)
                parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{media_type};base64,{raw_b64}"},
                    }
                )
            user_content = parts
        else:
            user_content = prompt.user_prompt

        payload: dict[str, Any] = {
            "model": self.config.model_name,
            "messages": [
                {"role": "system", "content": prompt.system_prompt},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        data = self._request_json("POST", self._chat_url(), headers=self._auth_headers(), json_body=payload)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise OcrLlmError("Phản hồi OpenAI-compatible thiếu trường choices.")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(message, dict):
            raise OcrLlmError("Phản hồi OpenAI-compatible thiếu nội dung message.")
        raw_content = message.get("content")
        if isinstance(raw_content, list):
            text_parts = [
                str(block.get("text", ""))
                for block in raw_content
                if isinstance(block, dict) and block.get("type") == "text"
            ]
            content_str = "\n".join(text_parts)
        else:
            content_str = str(raw_content or "")
        return self._parse_json_object(content_str)

    def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.1,
        max_tokens: int = 800,
        think_level: ThinkingLevel | None = None,
    ) -> tuple[str, dict[str, Any]]:
        eff_think = self._effective_thinking_level(think_level)
        payload: dict[str, Any] = {
            "model": self.config.model_name,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max(2048, max_tokens),
            "response_format": {"type": "json_object"},
        }
        if eff_think in ("low", "medium", "high"):
            payload["reasoning_effort"] = eff_think
        elif eff_think == "off":
            model_low = self.config.model_name.strip().lower()
            if any(k in model_low for k in ("o1", "o3", "o4", "gpt-5", "reasoner", "r1", "qwq", "qwen3")):
                payload["reasoning_effort"] = "none"
        data = self._request_json("POST", self._chat_url(), headers=self._auth_headers(), json_body=payload)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise OcrLlmError("Phản hồi OpenAI-compatible thiếu trường choices.")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(message, dict):
            raise OcrLlmError("Phản hồi OpenAI-compatible thiếu nội dung message.")
        raw_content = message.get("content")
        if isinstance(raw_content, list):
            content_str = "\n".join(
                str(block.get("text", ""))
                for block in raw_content
                if isinstance(block, dict) and block.get("type") == "text"
            )
        else:
            content_str = str(raw_content or "")
        raw_usage = data.get("usage")
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        comp_details = usage.get("completion_tokens_details")
        reasoning_tok = int(comp_details.get("reasoning_tokens") or 0) if isinstance(comp_details, dict) else 0
        metrics: dict[str, Any] = {
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "eval_tokens": int(usage.get("completion_tokens") or 0),
            "thinking_level": eff_think,
        }
        if reasoning_tok > 0:
            metrics["thoughts_tokens"] = reasoning_tok
        reasoning_txt = str(message.get("reasoning_content") or message.get("reasoning") or "").strip()
        if reasoning_txt:
            metrics["thoughts_preview"] = reasoning_txt[:2000]
        return content_str, metrics

    def ping(self) -> LlmPingResult:
        models_url = self._models_url()
        self._validate_endpoint_url(models_url)
        headers = self._auth_headers()
        started = time.perf_counter()
        try:
            with self._build_client() as client:
                response = client.get(models_url, headers=headers)
                if response.status_code == 404:
                    chat_url = self._chat_url()
                    self._validate_endpoint_url(chat_url)
                    response = client.post(
                        chat_url,
                        headers=headers,
                        json={
                            "model": self.config.model_name,
                            "messages": [{"role": "user", "content": "ping"}],
                            "max_tokens": 1,
                            "temperature": 0,
                        },
                    )
        except httpx.HTTPError as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return LlmPingResult(
                ok=False,
                latency_ms=elapsed_ms,
                message=self._sanitize_secret(f"Không thể kết nối tới {self.config.name}: {exc}"),
                model_name=self.config.model_name,
            )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        if 200 <= response.status_code < 300:
            return LlmPingResult(
                ok=True,
                latency_ms=elapsed_ms,
                message="Kết nối thành công tới OpenAI-compatible endpoint.",
                model_name=self.config.model_name,
                status_code=response.status_code,
            )
        return LlmPingResult(
            ok=False,
            latency_ms=elapsed_ms,
            message=f"Kết nối thất bại (HTTP {response.status_code}).",
            model_name=self.config.model_name,
            status_code=response.status_code,
        )


class GeminiNativeProvider(BaseLLMProvider):
    """Adapter cho Google Gemini Native API (truyền API key qua header ``x-goog-api-key``)."""

    def _normalized_model(self) -> str:
        model = self.config.model_name.strip()
        if model.startswith("models/"):
            return model[len("models/") :]
        return model

    def _generate_url(self) -> str:
        base = self.config.base_url.strip().rstrip("/")
        if base.endswith(":generateContent"):
            return base
        return f"{base}/models/{self._normalized_model()}:generateContent"

    def _model_info_url(self) -> str:
        base = self.config.base_url.strip().rstrip("/")
        return f"{base}/models/{self._normalized_model()}"

    def _auth_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["x-goog-api-key"] = self.config.api_key
        return self._merge_headers(headers)

    def _thinking_budget(self, think_level: ThinkingLevel | None = None) -> int | None:
        """Ngân sách thinking cho chat JSON có cấu trúc; model cũ không nhận thinkingConfig.

        Hỗ trợ mức suy luận (off/low/medium/high/auto). Mặc định Flash/latest = 0, Pro = 512.
        """
        model = self._normalized_model().lower()
        supported = model.startswith("gemini") and (
            "gemini-2.5" in model or "gemini-3" in model or model.endswith("-latest")
        )
        if not supported:
            return None
        eff_think = self._effective_thinking_level(think_level)
        if eff_think != "auto":
            level_map = {"off": 0, "low": 256, "medium": 1024, "high": 4096}
            budget = level_map[eff_think]
            if "pro" in model and 0 <= budget < 128:
                return 128
            return budget
        extra = self.config.extra_config or {}
        raw = extra.get("thinking_budget", extra.get("thinkingBudget"))
        if raw is None and isinstance(extra.get("thinking_config"), dict):
            raw = extra["thinking_config"].get("thinking_budget", extra["thinking_config"].get("thinkingBudget"))
        if raw is None:
            return 512 if "pro" in model else 0
        if raw is False or (isinstance(raw, str) and raw.strip().lower() in ("off", "none", "disabled")):
            return None
        if isinstance(raw, bool):
            return None
        try:
            budget = int(raw)
        except (TypeError, ValueError):
            return 512 if "pro" in model else 0
        if budget < -1:
            return None
        if "pro" in model and 0 <= budget < 128:
            return 128
        return min(budget, 32768)

    def extract(
        self,
        prompt: BuiltOcrPrompt,
        *,
        images_b64: list[str] | None = None,
    ) -> dict[str, Any]:
        parts: list[dict[str, Any]] = [{"text": prompt.user_prompt}]
        use_vision = (self.config.exec_mode == "VISION" or prompt.exec_mode == "VISION") and bool(images_b64)
        if use_vision and images_b64:
            for img in images_b64:
                media_type, raw_b64 = _split_data_uri(img)
                parts.append({"inlineData": {"mimeType": media_type, "data": raw_b64}})

        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": prompt.system_prompt}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
            },
        }
        data = self._request_json("POST", self._generate_url(), headers=self._auth_headers(), json_body=payload)
        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise OcrLlmError("Phản hồi Gemini thiếu trường candidates.")
        content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
        resp_parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(resp_parts, list) or not resp_parts:
            raise OcrLlmError("Phản hồi Gemini thiếu nội dung parts.")
        text_chunks = [str(part.get("text", "")) for part in resp_parts if isinstance(part, dict) and "text" in part]
        return self._parse_json_object("\n".join(text_chunks))

    def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.1,
        max_tokens: int = 800,
        think_level: ThinkingLevel | None = None,
    ) -> tuple[str, dict[str, Any]]:
        sys_parts = [str(m.get("content") or "") for m in messages if m.get("role") == "system"]
        contents = [
            {
                "role": "model" if m.get("role") == "assistant" else "user",
                "parts": [{"text": str(m.get("content") or "")}],
            }
            for m in messages
            if m.get("role") != "system"
        ]
        eff_think = self._effective_thinking_level(think_level)
        thinking_budget = self._thinking_budget(think_level)
        # thinking token tính vào maxOutputTokens; cộng ngân sách thinking để không cắt JSON trả về.
        max_output_tokens = max(1024, int(max_tokens)) + max(0, thinking_budget or 0)
        generation_config: dict[str, Any] = {
            "temperature": temperature,
            "maxOutputTokens": max_output_tokens,
            "responseMimeType": "application/json",
        }
        if thinking_budget is not None:
            generation_config["thinkingConfig"] = {"thinkingBudget": thinking_budget}
        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": generation_config,
        }
        if sys_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n".join(sys_parts)}]}
        data = self._request_json("POST", self._generate_url(), headers=self._auth_headers(), json_body=payload)
        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise OcrLlmError("Phản hồi Gemini thiếu trường candidates.")
        content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
        resp_parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(resp_parts, list) or not resp_parts:
            raise OcrLlmError("Phản hồi Gemini thiếu nội dung parts.")
        thought_chunks = [
            str(part.get("text", ""))
            for part in resp_parts
            if isinstance(part, dict) and "text" in part and part.get("thought") is True
        ]
        text_chunks = [
            str(part.get("text", ""))
            for part in resp_parts
            if isinstance(part, dict) and "text" in part and not part.get("thought")
        ]
        if not text_chunks and thought_chunks:
            text_chunks = thought_chunks
            thought_chunks = []
        raw_usage = data.get("usageMetadata")
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        metrics: dict[str, Any] = {
            "prompt_tokens": int(usage.get("promptTokenCount") or 0),
            "eval_tokens": int(usage.get("candidatesTokenCount") or 0),
            "thoughts_tokens": int(usage.get("thoughtsTokenCount") or 0),
            "thinking_level": eff_think,
        }
        if thought_chunks:
            metrics["thoughts_preview"] = "\n".join(thought_chunks).strip()[:2000]
        return "\n".join(text_chunks), metrics

    def ping(self) -> LlmPingResult:
        url = self._model_info_url()
        self._validate_endpoint_url(url)
        started = time.perf_counter()
        try:
            with self._build_client() as client:
                response = client.get(url, headers=self._auth_headers())
        except httpx.HTTPError as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return LlmPingResult(
                ok=False,
                latency_ms=elapsed_ms,
                message=self._sanitize_secret(f"Không thể kết nối tới Gemini: {exc}"),
                model_name=self.config.model_name,
            )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        if 200 <= response.status_code < 300:
            return LlmPingResult(
                ok=True,
                latency_ms=elapsed_ms,
                message="Kết nối thành công tới Google Gemini API.",
                model_name=self.config.model_name,
                status_code=response.status_code,
            )
        return LlmPingResult(
            ok=False,
            latency_ms=elapsed_ms,
            message=f"Kết nối Gemini thất bại (HTTP {response.status_code}).",
            model_name=self.config.model_name,
            status_code=response.status_code,
        )


class AnthropicProvider(BaseLLMProvider):
    """Adapter cho Anthropic Claude Messages API."""

    def _messages_url(self) -> str:
        base = self.config.base_url.strip().rstrip("/")
        if base.endswith("/messages"):
            return base
        return f"{base}/messages"

    def _auth_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        if self.config.api_key:
            headers["x-api-key"] = self.config.api_key
        return self._merge_headers(headers)

    def extract(
        self,
        prompt: BuiltOcrPrompt,
        *,
        images_b64: list[str] | None = None,
    ) -> dict[str, Any]:
        use_vision = (self.config.exec_mode == "VISION" or prompt.exec_mode == "VISION") and bool(images_b64)
        user_content: str | list[dict[str, Any]]
        if use_vision and images_b64:
            blocks: list[dict[str, Any]] = []
            for img in images_b64:
                media_type, raw_b64 = _split_data_uri(img)
                blocks.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": raw_b64,
                        },
                    }
                )
            blocks.append({"type": "text", "text": prompt.user_prompt})
            user_content = blocks
        else:
            user_content = prompt.user_prompt

        payload: dict[str, Any] = {
            "model": self.config.model_name,
            "max_tokens": 4096,
            "temperature": 0,
            "system": prompt.system_prompt,
            "messages": [{"role": "user", "content": user_content}],
        }
        data = self._request_json("POST", self._messages_url(), headers=self._auth_headers(), json_body=payload)
        content_blocks = data.get("content")
        if not isinstance(content_blocks, list) or not content_blocks:
            raise OcrLlmError("Phản hồi Anthropic thiếu trường content.")
        text_chunks = [
            str(block.get("text", ""))
            for block in content_blocks
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        return self._parse_json_object("\n".join(text_chunks))

    def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.1,
        max_tokens: int = 800,
        think_level: ThinkingLevel | None = None,
    ) -> tuple[str, dict[str, Any]]:
        sys_parts = [str(m.get("content") or "") for m in messages if m.get("role") == "system"]
        chat_msgs = [
            {"role": "assistant" if m.get("role") == "assistant" else "user", "content": str(m.get("content") or "")}
            for m in messages
            if m.get("role") != "system"
        ]
        eff_think = self._effective_thinking_level(think_level)
        budget_map = {"low": 1024, "medium": 2048, "high": 4096}
        budget_tokens = budget_map.get(eff_think)
        base_out_tokens = max(2048, max_tokens)
        payload: dict[str, Any] = {
            "model": self.config.model_name,
            "max_tokens": base_out_tokens + (budget_tokens or 0),
            "messages": chat_msgs,
        }
        if budget_tokens is not None:
            payload["thinking"] = {"type": "enabled", "budget_tokens": budget_tokens}
        else:
            payload["temperature"] = temperature
        if sys_parts:
            payload["system"] = "\n".join(sys_parts)
        data = self._request_json("POST", self._messages_url(), headers=self._auth_headers(), json_body=payload)
        content_blocks = data.get("content")
        if not isinstance(content_blocks, list) or not content_blocks:
            raise OcrLlmError("Phản hồi Anthropic thiếu trường content.")
        thought_chunks = [
            str(block.get("thinking", ""))
            for block in content_blocks
            if isinstance(block, dict) and block.get("type") == "thinking"
        ]
        text_chunks = [
            str(block.get("text", ""))
            for block in content_blocks
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        raw_usage = data.get("usage")
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        metrics: dict[str, Any] = {
            "prompt_tokens": int(usage.get("input_tokens") or 0),
            "eval_tokens": int(usage.get("output_tokens") or 0),
            "thinking_level": eff_think,
        }
        if thought_chunks:
            metrics["thoughts_preview"] = "\n".join(thought_chunks).strip()[:2000]
        return "\n".join(text_chunks), metrics

    def ping(self) -> LlmPingResult:
        url = self._messages_url()
        self._validate_endpoint_url(url)
        started = time.perf_counter()
        try:
            with self._build_client() as client:
                response = client.post(
                    url,
                    headers=self._auth_headers(),
                    json={
                        "model": self.config.model_name,
                        "max_tokens": 16,
                        "temperature": 0,
                        "messages": [{"role": "user", "content": "ping"}],
                    },
                )
        except httpx.HTTPError as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return LlmPingResult(
                ok=False,
                latency_ms=elapsed_ms,
                message=self._sanitize_secret(f"Không thể kết nối tới Anthropic: {exc}"),
                model_name=self.config.model_name,
            )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        if 200 <= response.status_code < 300:
            return LlmPingResult(
                ok=True,
                latency_ms=elapsed_ms,
                message="Kết nối thành công tới Anthropic Messages API.",
                model_name=self.config.model_name,
                status_code=response.status_code,
            )
        return LlmPingResult(
            ok=False,
            latency_ms=elapsed_ms,
            message=f"Kết nối Anthropic thất bại (HTTP {response.status_code}).",
            model_name=self.config.model_name,
            status_code=response.status_code,
        )


class OllamaLocalProvider(BaseLLMProvider):
    """Adapter runtime thật kết nối Ollama Local Native API (Task 129)."""

    CAPABILITIES: ClassVar[dict[str, Any]] = {
        "runtime_enabled": True,
        "implemented_task": "129",
        "recommended_text_model": "qwen2.5:7b",
        "recommended_vision_model": "qwen2.5vl:7b",
        "supports_structured_schema": True,
        "supports_vision": True,
        "supports_local_privacy": True,
    }

    def __init__(
        self,
        config: LlmProviderConfig,
        *,
        transport: httpx.BaseTransport | None = None,
        resolver: ResolverFn | None = None,
    ) -> None:
        super().__init__(config, transport=transport, resolver=resolver)
        self.last_metrics: OllamaChatMetrics | None = None

    def _resolve_local_privacy(self, prompt: BuiltOcrPrompt | None = None) -> bool:
        extra = self.config.extra_config or {}
        if "local_privacy_mode" in extra:
            return _coerce_bool_flag(extra.get("local_privacy_mode"))
        if prompt is not None and isinstance(prompt.ollama_extension, dict):
            if "local_privacy_mode" in prompt.ollama_extension:
                return _coerce_bool_flag(prompt.ollama_extension.get("local_privacy_mode"))
        return True

    def _make_client(self, *, local_privacy_mode: bool) -> OllamaRuntimeClient:
        return OllamaRuntimeClient(
            self.config.base_url or DEFAULT_OLLAMA_BASE_URL,
            timeout_sec=self.config.timeout_sec,
            allow_private_net=self.config.allow_private_net,
            local_privacy_mode=local_privacy_mode,
            headers=self.config.headers,
            api_key=self.config.api_key,
            transport=self._transport,
            resolver=self._resolver,
        )

    def extract(
        self,
        prompt: BuiltOcrPrompt,
        *,
        images_b64: list[str] | None = None,
    ) -> dict[str, Any]:
        extra = self.config.extra_config or {}
        ollama_opts = prompt.ollama_request_options if isinstance(prompt.ollama_request_options, dict) else {}
        local_privacy = self._resolve_local_privacy(prompt)
        client = self._make_client(local_privacy_mode=local_privacy)

        model_name = (self.config.model_name or "").strip() or str(ollama_opts.get("model") or "qwen2.5:7b").strip()
        effective_system = (prompt.compact_system_prompt or "").strip() or prompt.system_prompt
        compact_schema = strip_schema_descriptions(prompt.json_schema)

        base_options = dict(ollama_opts.get("options") or {})
        if "temperature" not in base_options:
            base_options["temperature"] = 0.0
        explicit_num_ctx = False
        if extra.get("num_ctx"):
            try:
                num_ctx_val = int(extra["num_ctx"])
                if num_ctx_val >= 1024:
                    base_options["num_ctx"] = num_ctx_val
                    explicit_num_ctx = True
            except (TypeError, ValueError):
                pass
        if not explicit_num_ctx and "num_ctx" in base_options:
            try:
                cap_ctx = int(base_options["num_ctx"])
                # Tự co num_ctx vừa đủ theo độ dài thực tế (bội số 1024, min 3072, max cap_ctx) để tối ưu tốc độ CPU
                est_tokens = max(512, (len(effective_system) + len(prompt.user_prompt)) // 2) + 1536
                needed_ctx = ((est_tokens + 1023) // 1024) * 1024
                base_options["num_ctx"] = min(cap_ctx, max(3072, needed_ctx))
            except (TypeError, ValueError):
                pass

        keep_alive = extra.get("keep_alive")
        if keep_alive is None or str(keep_alive).strip() == "":
            keep_alive = ollama_opts.get("keep_alive", "10m")

        disable_thinking = _coerce_bool_flag(extra.get("disable_thinking", True))
        think_flag: bool | None = False if disable_thinking else None

        use_vision = (self.config.exec_mode == "VISION" or prompt.exec_mode == "VISION") and bool(images_b64)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": effective_system},
            {"role": "user", "content": prompt.user_prompt},
        ]
        try:
            resp = client.chat(
                model=model_name,
                messages=messages,
                images_b64=images_b64 if use_vision else None,
                format_schema=compact_schema,
                options=base_options,
                keep_alive=keep_alive,
                think=think_flag,
            )
        except OllamaClientError as exc:
            raise OcrLlmError(exc.message, code=exc.code, details=exc.details) from exc

        self.last_metrics = resp.metrics
        return self._parse_json_object(resp.content)

    def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.1,
        max_tokens: int = 800,
        think_level: ThinkingLevel | None = None,
    ) -> tuple[str, dict[str, Any]]:
        extra = self.config.extra_config or {}
        local_privacy = _coerce_bool_flag(extra.get("local_privacy_mode", True))
        client = self._make_client(local_privacy_mode=local_privacy)
        model_name = (self.config.model_name or "").strip() or "qwen2.5:7b"
        eff_think = self._effective_thinking_level(think_level)
        if eff_think == "off":
            ollama_think: bool | str | None = False
        elif eff_think in ("low", "medium", "high"):
            ollama_think = eff_think
        else:
            disable_thinking = _coerce_bool_flag(extra.get("disable_thinking", True))
            ollama_think = False if disable_thinking else None
        num_ctx = 4096
        if extra.get("num_ctx"):
            try:
                num_ctx = max(1024, int(extra["num_ctx"]))
            except (TypeError, ValueError):
                pass
        keep_alive = extra.get("keep_alive") or "10m"
        try:
            resp = client.chat(
                model=model_name,
                messages=messages,
                format_schema="json",
                options={"temperature": temperature, "num_predict": max(1024, max_tokens), "num_ctx": num_ctx},
                keep_alive=keep_alive,
                think=ollama_think,
            )
        except OllamaClientError as exc:
            raise OcrLlmError(exc.message, code=exc.code, details=exc.details) from exc
        self.last_metrics = resp.metrics
        metrics_dict = resp.metrics.to_dict() if resp.metrics is not None and hasattr(resp.metrics, "to_dict") else {}
        metrics_dict["thinking_level"] = eff_think
        raw_msg = resp.raw.get("message") if isinstance(resp.raw, dict) else None
        if isinstance(raw_msg, dict) and raw_msg.get("thinking"):
            metrics_dict["thoughts_preview"] = str(raw_msg["thinking"]).strip()[:2000]
        return resp.content, metrics_dict

    def ping(self) -> LlmPingResult:
        local_privacy = self._resolve_local_privacy(None)
        client = self._make_client(local_privacy_mode=local_privacy)
        model_name = (self.config.model_name or "").strip()
        started = time.perf_counter()
        try:
            version = client.get_version()
            installed = client.list_installed_models()
        except OllamaClientError as exc:
            if exc.code == ErrorCode.SSRF_BLOCKED.value:
                raise OcrLlmError(exc.message, code=exc.code, details=exc.details) from exc
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return LlmPingResult(
                ok=False,
                latency_ms=elapsed_ms,
                message=exc.message,
                model_name=model_name,
                details={"code": exc.code, "base_url": client.base_url},
            )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        installed_names = [m.name for m in installed]
        if not model_name:
            return LlmPingResult(
                ok=True,
                latency_ms=elapsed_ms,
                message=f"Kết nối thành công Ollama v{version} ({len(installed)} model đã cài). Chưa chọn tên model mặc định.",
                model_name="",
                status_code=200,
                details={"version": version, "installed_count": len(installed), "installed_models": installed_names},
            )

        if not model_name_matches(model_name, installed_names):
            return LlmPingResult(
                ok=False,
                latency_ms=elapsed_ms,
                message=(
                    f"Đã kết nối Ollama v{version} ({len(installed)} model), nhưng chưa có model '{model_name}'. "
                    f"Chạy lệnh: ollama pull {model_name}"
                ),
                model_name=model_name,
                status_code=404,
                details={
                    "version": version,
                    "installed_count": len(installed),
                    "installed_models": installed_names,
                    "pull_command": f"ollama pull {model_name}",
                },
            )

        supports_vision: bool | None = None
        if self.config.exec_mode == "VISION":
            try:
                caps = client.show_model_info(model_name)
                supports_vision = caps.supports_vision
            except OllamaClientError:
                supports_vision = None

        if self.config.exec_mode == "VISION" and supports_vision is False:
            return LlmPingResult(
                ok=False,
                latency_ms=elapsed_ms,
                message=(
                    f"Đã kết nối Ollama v{version}, model '{model_name}' đã cài nhưng không hỗ trợ chế độ VISION. "
                    "Hãy chọn model multimodal (như qwen2.5vl:7b) hoặc chuyển chế độ sang TEXT_ONLY."
                ),
                model_name=model_name,
                status_code=200,
                details={"version": version, "installed_count": len(installed), "supports_vision": False},
            )

        return LlmPingResult(
            ok=True,
            latency_ms=elapsed_ms,
            message=f"Kết nối thành công Ollama v{version} — model '{model_name}' sẵn sàng ({len(installed)} model đã cài).",
            model_name=model_name,
            status_code=200,
            details={
                "version": version,
                "installed_count": len(installed),
                "supports_vision": supports_vision,
            },
        )


def _coerce_bool_flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().upper() in {"Y", "YES", "TRUE", "1"}
    return bool(value)


def _coerce_provider_config(
    config: LlmProviderConfig | dict[str, Any],
    *,
    api_key: str | None = None,
    headers: dict[str, str] | None = None,
) -> LlmProviderConfig:
    if isinstance(config, LlmProviderConfig):
        merged_headers = dict(config.headers)
        if headers:
            merged_headers.update(headers)
        return replace(
            config,
            api_key=api_key if api_key is not None else config.api_key,
            headers=merged_headers,
        )

    raw_type = str(config.get("provider_type") or "OPENAI_COMPATIBLE").strip().upper()
    raw_mode = str(config.get("exec_mode") or "TEXT_ONLY").strip().upper()
    exec_mode: OcrExecMode = "VISION" if raw_mode == "VISION" else "TEXT_ONLY"

    raw_headers = config.get("headers")
    merged_headers = dict(raw_headers) if isinstance(raw_headers, dict) else {}
    if headers:
        merged_headers.update(headers)

    raw_extra = config.get("extra_config")
    extra_cfg = dict(raw_extra) if isinstance(raw_extra, dict) else {}

    return LlmProviderConfig(
        code=str(config.get("code") or "CUSTOM"),
        name=str(config.get("name") or config.get("code") or "LLM Provider"),
        provider_type=raw_type,  # type: ignore[arg-type]
        base_url=str(config.get("base_url") or ""),
        model_name=str(config.get("model_name") or ""),
        exec_mode=exec_mode,
        api_key=api_key if api_key is not None else (str(config["api_key"]) if config.get("api_key") else None),
        headers=merged_headers,
        timeout_sec=int(config.get("timeout_sec") or 60),
        allow_private_net=_coerce_bool_flag(config.get("allow_private_net", False)),
        extra_config=extra_cfg,
    )


def build_llm_provider(
    config: LlmProviderConfig | dict[str, Any],
    *,
    api_key: str | None = None,
    headers: dict[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
    resolver: ResolverFn | None = None,
) -> BaseLLMProvider:
    """Factory khởi tạo đúng adapter LLM theo ``provider_type``."""
    cfg = _coerce_provider_config(config, api_key=api_key, headers=headers)
    if cfg.provider_type == "OPENAI_COMPATIBLE":
        return OpenAICompatibleProvider(cfg, transport=transport, resolver=resolver)
    if cfg.provider_type == "GEMINI":
        return GeminiNativeProvider(cfg, transport=transport, resolver=resolver)
    if cfg.provider_type == "ANTHROPIC":
        return AnthropicProvider(cfg, transport=transport, resolver=resolver)
    if cfg.provider_type == "OLLAMA_LOCAL":
        return OllamaLocalProvider(cfg, transport=transport, resolver=resolver)
    raise OcrLlmError(
        f"Loại nhà cung cấp LLM không được hỗ trợ: {cfg.provider_type}.",
        code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
    )


def _raw_dict_to_extraction_result(
    raw: dict[str, Any],
    *,
    default_doc_type_code: str,
    provider_type: str,
) -> OcrExtractionResult:
    """Chuẩn hóa dict JSON từ LLM thành ``OcrExtractionResult`` với ``Decimal``."""
    doc_type_code = str(raw.get("doc_type_code") or default_doc_type_code).strip().upper()
    raw_header = raw.get("header")
    header = dict(raw_header) if isinstance(raw_header, dict) else {}

    raw_lines = raw.get("lines")
    lines: list[OcrLineDTO] = []
    if isinstance(raw_lines, list):
        for idx, item in enumerate(raw_lines, start=1):
            if not isinstance(item, dict):
                continue
            item_data = dict(item)
            raw_line_no = item_data.get("line_no")
            if raw_line_no is None or (isinstance(raw_line_no, int) and raw_line_no < 1):
                item_data["line_no"] = idx
            else:
                try:
                    parsed_no = int(raw_line_no)
                    item_data["line_no"] = parsed_no if parsed_no >= 1 else idx
                except (TypeError, ValueError):
                    item_data["line_no"] = idx
            lines.append(OcrLineDTO.model_validate(item_data))

    raw_warnings = raw.get("warnings")
    warnings = [str(w) for w in raw_warnings if w] if isinstance(raw_warnings, list) else []
    raw_conf = raw.get("confidence_score")
    confidence_score = raw_conf if raw_conf is not None else Decimal("0.85")

    return OcrExtractionResult(
        doc_type_code=doc_type_code,
        header=header,
        lines=lines,
        confidence_score=confidence_score,
        extraction_method=f"LLM_{provider_type}",
        warnings=warnings,
    )


def _normalize_validation_report(report: Any) -> tuple[bool, list[str]]:
    """Đọc trạng thái hợp lệ và danh sách lỗi từ kết quả validator."""
    if report is None:
        return True, []
    if isinstance(report, tuple) and len(report) == 2:
        is_valid = bool(report[0])
        raw_errors = report[1] or []
        return is_valid, [str(err) for err in raw_errors]
    if isinstance(report, dict):
        is_valid = bool(report.get("is_valid", True))
        raw_errors = report.get("errors") or []
        return is_valid, [str(err) for err in raw_errors]
    is_valid = bool(getattr(report, "is_valid", True))
    raw_errors = getattr(report, "errors", None) or []
    messages: list[str] = []
    for err in raw_errors:
        msg = getattr(err, "message", None)
        messages.append(str(msg if msg is not None else err))
    return is_valid, messages


def extract_with_self_correction(
    provider: BaseLLMProvider,
    prompt: BuiltOcrPrompt,
    *,
    validation_rules: OcrValidationRules | dict[str, Any] | None = None,
    images_b64: list[str] | None = None,
    max_retries: int = 1,
    validator_fn: Callable[[OcrExtractionResult, OcrValidationRules | dict[str, Any] | None], Any] | None = None,
) -> tuple[OcrExtractionResult, list[str]]:
    """Trích xuất dữ liệu qua LLM kèm vòng hậu kiểm và tự sửa sai có giới hạn ``max_retries``."""
    resolved_validator = validator_fn
    if resolved_validator is None:
        try:
            from app.engine.ocr_validator import validate_ocr_extraction

            resolved_validator = validate_ocr_extraction
        except ImportError:
            resolved_validator = None

    raw_data = provider.extract(prompt, images_b64=images_b64)
    result = _raw_dict_to_extraction_result(
        raw_data,
        default_doc_type_code=prompt.doc_type_code,
        provider_type=provider.config.provider_type,
    )

    if resolved_validator is None:
        return result, []

    is_valid, errors = _normalize_validation_report(resolved_validator(result, validation_rules))
    retries_allowed = max(0, int(max_retries))
    attempt = 0

    while not is_valid and errors and attempt < retries_allowed:
        attempt += 1
        correction_block = build_self_correction_prompt(
            previous_result=result.model_dump(mode="json"),
            validation_errors=errors,
            doc_type_code=result.doc_type_code,
        )
        retry_prompt = replace(
            prompt,
            user_prompt=f"{prompt.user_prompt}\n\n{correction_block}",
        )
        raw_data = provider.extract(retry_prompt, images_b64=images_b64)
        result = _raw_dict_to_extraction_result(
            raw_data,
            default_doc_type_code=prompt.doc_type_code,
            provider_type=provider.config.provider_type,
        )
        is_valid, errors = _normalize_validation_report(resolved_validator(result, validation_rules))

    return result, ([] if is_valid else errors)
