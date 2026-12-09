"""Multi-LLM Provider Adapter, Self-Correction Loop & Ollama Local Stub cho OCR Document Studio (Task 128).

Hỗ trợ thống nhất 4 loại provider:
- ``OPENAI_COMPATIBLE`` (OpenAI, Azure OpenAI, vLLM, LiteLLM, OpenRouter, ...)
- ``GEMINI`` (Google Gemini Native API, truyền key qua header ``x-goog-api-key``)
- ``ANTHROPIC`` (Claude Messages API)
- ``OLLAMA_LOCAL`` (Stub sẵn sàng cho Task 129 — trả mã lỗi ``OCR_OLLAMA_NOT_ENABLED``)

Mọi HTTP request đều đi qua ``ssrf_guard.validate_url`` trước khi kết nối, không bao giờ
ghi/lộ ``api_key`` vào exception hay log, và bảo toàn header tùy chỉnh người dùng khai báo.
"""

from __future__ import annotations

import json
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, ClassVar

import httpx

from app.engine.ocr_prompt import BuiltOcrPrompt, build_self_correction_prompt
from app.engine.ssrf_guard import ResolverFn, SSRFViolationError, validate_url
from app.schemas.errors import ErrorCode
from app.schemas.ocr import (
    OcrExecMode,
    OcrExtractionResult,
    OcrLineDTO,
    OcrProviderType,
    OcrValidationRules,
)

OLLAMA_NOT_ENABLED_MESSAGE = (
    "Ollama Local chưa bật runtime trong phiên bản này "
    "(đã chuẩn bị sẵn giao diện và cấu hình prompt cho Task 129)."
)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_DATA_URI_RE = re.compile(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL)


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
        return httpx.Client(
            timeout=float(self.config.timeout_sec),
            transport=self._transport,
            follow_redirects=False,
        )

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Gửi HTTP request có kiểm tra SSRF và xử lý lỗi an toàn (không lộ API key)."""
        self._validate_endpoint_url(url)
        try:
            with self._build_client() as client:
                response = client.request(method, url, headers=headers, json=json_body)
        except httpx.TimeoutException as exc:
            raise OcrLlmError(
                f"Hết thời gian chờ ({self.config.timeout_sec}s) khi gọi nhà cung cấp {self.config.name}.",
                code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
            ) from exc
        except httpx.HTTPError as exc:
            raise OcrLlmError(
                self._sanitize_secret(f"Lỗi kết nối tới nhà cung cấp {self.config.name}: {exc}"),
                code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
            ) from exc

        if response.status_code >= 400:
            body_preview = self._sanitize_secret(response.text[:300])
            raise OcrLlmError(
                f"Nhà cung cấp {self.config.name} trả về mã lỗi HTTP {response.status_code}.",
                code=ErrorCode.OCR_PROVIDER_CALL_FAILED.value,
                details={"status_code": response.status_code, "error_preview": body_preview},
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
    """Stub sẵn sàng cho Ollama Local (Task 129)."""

    CAPABILITIES: ClassVar[dict[str, Any]] = {
        "runtime_enabled": False,
        "planned_task": "129",
        "recommended_text_model": "qwen2.5:7b",
        "recommended_vision_model": "qwen2.5vl:7b",
    }

    def extract(
        self,
        prompt: BuiltOcrPrompt,
        *,
        images_b64: list[str] | None = None,
    ) -> dict[str, Any]:
        del prompt, images_b64
        raise OcrLlmError(
            OLLAMA_NOT_ENABLED_MESSAGE,
            code=ErrorCode.OCR_OLLAMA_NOT_ENABLED.value,
            details={"capabilities": dict(self.CAPABILITIES)},
        )

    def ping(self) -> LlmPingResult:
        raise OcrLlmError(
            OLLAMA_NOT_ENABLED_MESSAGE,
            code=ErrorCode.OCR_OLLAMA_NOT_ENABLED.value,
            details={"capabilities": dict(self.CAPABILITIES)},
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
