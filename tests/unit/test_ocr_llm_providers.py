"""Unit tests cho Multi-LLM Provider Adapter, Self-Correction Loop & Ollama Local Stub (Task 128)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.engine.ocr_llm import (
    AnthropicProvider,
    GeminiNativeProvider,
    LlmProviderConfig,
    OcrLlmError,
    OllamaLocalProvider,
    OpenAICompatibleProvider,
    build_llm_provider,
    extract_with_self_correction,
)
from app.engine.ocr_prompt import BuiltOcrPrompt, build_ocr_prompt
from app.schemas.errors import ErrorCode
from app.schemas.ocr import DEFAULT_OCR_DOC_TYPES, OcrExtractionResult, OcrValidationRules

_PUBLIC_IP_RESOLVER = lambda _host, _port: ["93.184.216.34"]  # noqa: E731


def _sample_prompt(exec_mode: str = "TEXT_ONLY") -> BuiltOcrPrompt:
    invoice_spec = DEFAULT_OCR_DOC_TYPES[0]
    return build_ocr_prompt(
        doc_type_code="INVOICE",
        doc_type_name=str(invoice_spec["name"]),
        header_schema=invoice_spec["header_schema"],
        line_schema=invoice_spec["line_schema"],
        raw_text="Số hóa đơn: 0001234 | Tổng tiền thanh toán: 1.100.000",
        exec_mode=exec_mode,
    )


def _sample_invoice_json(total_amount: str = "1100000") -> dict[str, Any]:
    return {
        "doc_type_code": "INVOICE",
        "header": {
            "doc_no": "0001234",
            "doc_date": "2026-12-01",
            "seller_tax_code": "0101234567",
            "subtotal_amount": "1000000",
            "tax_amount": "100000",
            "total_amount": total_amount,
        },
        "lines": [
            {
                "line_no": 1,
                "item_code": "SP01",
                "item_name": "Dịch vụ phần mềm",
                "qty": "2",
                "unit_price": "500000",
                "line_amount": "1000000",
            }
        ],
        "confidence_score": 0.96,
    }


def test_openai_compatible_text_only_vision_and_ping() -> None:
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        captured.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": dict(request.headers),
                "body": body,
            }
        )
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "gpt-4o-mini"}]})
        payload_text = "```json\n" + json.dumps(_sample_invoice_json(), ensure_ascii=False) + "\n```"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": payload_text}}]},
        )

    transport = httpx.MockTransport(handler)
    cfg = LlmProviderConfig(
        code="OPENAI_MAIN",
        name="OpenAI Gateway",
        provider_type="OPENAI_COMPATIBLE",
        base_url="https://api.openai.com/v1",
        model_name="gpt-4o-mini",
        exec_mode="TEXT_ONLY",
        api_key="sk-secret-openai-999",
        headers={"X-Tenant-Id": "recon-vn"},
    )
    provider = build_llm_provider(cfg, transport=transport, resolver=_PUBLIC_IP_RESOLVER)
    assert isinstance(provider, OpenAICompatibleProvider)

    # 1. TEXT_ONLY extract (kèm bóc markdown fence)
    out_text = provider.extract(_sample_prompt("TEXT_ONLY"))
    assert out_text["header"]["doc_no"] == "0001234"
    req_text = captured[-1]
    assert req_text["url"] == "https://api.openai.com/v1/chat/completions"
    assert req_text["headers"]["authorization"] == "Bearer sk-secret-openai-999"
    assert req_text["headers"]["x-tenant-id"] == "recon-vn"
    assert req_text["body"]["response_format"] == {"type": "json_object"}
    assert req_text["body"]["temperature"] == 0
    assert isinstance(req_text["body"]["messages"][1]["content"], str)

    # 2. VISION extract
    vision_cfg = LlmProviderConfig(
        code="OPENAI_VISION",
        name="OpenAI Vision",
        provider_type="OPENAI_COMPATIBLE",
        base_url="https://api.openai.com/v1",
        model_name="gpt-4o",
        exec_mode="VISION",
        api_key="sk-secret-openai-999",
    )
    vision_provider = build_llm_provider(vision_cfg, transport=transport, resolver=_PUBLIC_IP_RESOLVER)
    out_vision = vision_provider.extract(_sample_prompt("VISION"), images_b64=["iVBORw0KGgoAAAANSUhEUg=="])
    assert out_vision["doc_type_code"] == "INVOICE"
    user_blocks = captured[-1]["body"]["messages"][1]["content"]
    assert isinstance(user_blocks, list)
    assert user_blocks[0]["type"] == "text"
    assert user_blocks[1]["type"] == "image_url"
    assert user_blocks[1]["image_url"]["url"] == "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg=="

    # 3. ping (/models trả 200)
    ping_res = provider.ping()
    assert ping_res.ok is True
    assert ping_res.status_code == 200
    assert ping_res.model_name == "gpt-4o-mini"


def test_openai_compatible_ping_falls_back_on_404() -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("/models"):
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    provider = build_llm_provider(
        {
            "code": "CUSTOM_OAI",
            "name": "Custom OpenAI",
            "provider_type": "OPENAI_COMPATIBLE",
            "base_url": "https://gateway.example.com/v1",
            "model_name": "qwen-plus",
            "api_key": "sk-custom-key",
        },
        transport=httpx.MockTransport(handler),
        resolver=_PUBLIC_IP_RESOLVER,
    )
    res = provider.ping()
    assert res.ok is True
    assert calls == [("GET", "/v1/models"), ("POST", "/v1/chat/completions")]


def test_gemini_native_text_vision_and_header_key_not_in_url() -> None:
    captured: list[dict[str, Any]] = []
    secret_key = "AIzaSy-secret-gemini-key-123"

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        captured.append(
            {
                "method": request.method,
                "url": str(request.url),
                "headers": dict(request.headers),
                "body": body,
            }
        )
        if request.method == "GET":
            return httpx.Response(200, json={"name": "models/gemini-2.5-flash"})
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": json.dumps(_sample_invoice_json(), ensure_ascii=False)}],
                        }
                    }
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    provider = build_llm_provider(
        LlmProviderConfig(
            code="GEMINI_FLASH",
            name="Google Gemini",
            provider_type="GEMINI",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            model_name="gemini-2.5-flash",
            exec_mode="TEXT_ONLY",
            api_key=secret_key,
        ),
        transport=transport,
        resolver=_PUBLIC_IP_RESOLVER,
    )
    assert isinstance(provider, GeminiNativeProvider)

    # 1. TEXT_ONLY
    result = provider.extract(_sample_prompt("TEXT_ONLY"))
    assert result["header"]["doc_no"] == "0001234"
    req_text = captured[-1]
    assert req_text["url"] == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    assert secret_key not in req_text["url"]
    assert "key=" not in req_text["url"]
    assert req_text["headers"]["x-goog-api-key"] == secret_key
    assert req_text["body"]["generationConfig"]["responseMimeType"] == "application/json"
    assert req_text["body"]["generationConfig"]["temperature"] == 0

    # 2. VISION
    vision_provider = build_llm_provider(
        LlmProviderConfig(
            code="GEMINI_VISION",
            name="Google Gemini Vision",
            provider_type="GEMINI",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            model_name="gemini-2.5-pro",
            exec_mode="VISION",
            api_key=secret_key,
        ),
        transport=transport,
        resolver=_PUBLIC_IP_RESOLVER,
    )
    vision_provider.extract(_sample_prompt("VISION"), images_b64=["AAAA"])
    parts = captured[-1]["body"]["contents"][0]["parts"]
    assert parts[1] == {"inlineData": {"mimeType": "image/png", "data": "AAAA"}}

    # 3. ping
    ping_res = provider.ping()
    assert ping_res.ok is True
    assert secret_key not in captured[-1]["url"]
    assert captured[-1]["headers"]["x-goog-api-key"] == secret_key


def test_anthropic_text_vision_and_headers() -> None:
    captured: list[dict[str, Any]] = []
    secret_key = "sk-ant-secret-key-888"

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append(
            {
                "url": str(request.url),
                "headers": dict(request.headers),
                "body": body,
            }
        )
        return httpx.Response(
            200,
            json={"content": [{"type": "text", "text": json.dumps(_sample_invoice_json(), ensure_ascii=False)}]},
        )

    transport = httpx.MockTransport(handler)
    provider = build_llm_provider(
        LlmProviderConfig(
            code="CLAUDE_SONNET",
            name="Anthropic Claude",
            provider_type="ANTHROPIC",
            base_url="https://api.anthropic.com/v1",
            model_name="claude-3-7-sonnet-latest",
            exec_mode="TEXT_ONLY",
            api_key=secret_key,
            headers={"X-App-Name": "ReconHub"},
        ),
        transport=transport,
        resolver=_PUBLIC_IP_RESOLVER,
    )
    assert isinstance(provider, AnthropicProvider)

    out_text = provider.extract(_sample_prompt("TEXT_ONLY"))
    assert out_text["doc_type_code"] == "INVOICE"
    req_text = captured[-1]
    assert req_text["url"] == "https://api.anthropic.com/v1/messages"
    assert req_text["headers"]["x-api-key"] == secret_key
    assert req_text["headers"]["anthropic-version"] == "2023-06-01"
    assert req_text["headers"]["x-app-name"] == "ReconHub"
    assert req_text["body"]["max_tokens"] == 4096
    assert req_text["body"]["temperature"] == 0

    # VISION
    vision_provider = build_llm_provider(
        LlmProviderConfig(
            code="CLAUDE_VISION",
            name="Anthropic Vision",
            provider_type="ANTHROPIC",
            base_url="https://api.anthropic.com/v1",
            model_name="claude-3-7-sonnet-latest",
            exec_mode="VISION",
            api_key=secret_key,
        ),
        transport=transport,
        resolver=_PUBLIC_IP_RESOLVER,
    )
    vision_provider.extract(_sample_prompt("VISION"), images_b64=["data:image/jpeg;base64,/9j/4AAQ"])
    content_blocks = captured[-1]["body"]["messages"][0]["content"]
    assert content_blocks[0] == {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/jpeg", "data": "/9j/4AAQ"},
    }
    assert content_blocks[1]["type"] == "text"

    # ping
    ping_res = provider.ping()
    assert ping_res.ok is True
    assert captured[-1]["body"]["max_tokens"] == 16


def test_ollama_local_runtime_extract_vision_and_ping() -> None:
    captured: list[tuple[str, str, dict[str, Any] | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        captured.append((request.method, request.url.path, body))
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.6.5"})
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "qwen2.5:7b", "size": 4_600_000_000, "details": {"family": "qwen2"}},
                        {"name": "qwen2.5vl:7b", "size": 5_900_000_000, "details": {"family": "qwen25vl"}},
                    ]
                },
            )
        if request.url.path == "/api/show":
            m = str((body or {}).get("model") or "")
            return httpx.Response(
                200,
                json={"capabilities": ["completion", "vision"] if "vl" in m else ["completion"]},
            )
        if request.url.path == "/api/chat":
            return httpx.Response(
                200,
                json={
                    "model": (body or {}).get("model", "qwen2.5:7b"),
                    "message": {"role": "assistant", "content": json.dumps(_sample_invoice_json(), ensure_ascii=False)},
                    "done": True,
                    "total_duration": 1_200_000_000,
                    "prompt_eval_count": 210,
                    "eval_count": 85,
                },
            )
        return httpx.Response(404, json={"error": "not found"})

    transport = httpx.MockTransport(handler)
    provider = build_llm_provider(
        LlmProviderConfig(
            code="OLLAMA_LOCAL",
            name="Ollama Local",
            provider_type="OLLAMA_LOCAL",
            base_url="http://127.0.0.1:11434",
            model_name="qwen2.5:7b",
            exec_mode="TEXT_ONLY",
            allow_private_net=True,
            extra_config={"local_privacy_mode": True, "keep_alive": "15m"},
        ),
        transport=transport,
    )
    assert isinstance(provider, OllamaLocalProvider)
    assert OllamaLocalProvider.CAPABILITIES["runtime_enabled"] is True
    assert OllamaLocalProvider.CAPABILITIES["recommended_text_model"] == "qwen2.5:7b"
    assert OllamaLocalProvider.CAPABILITIES["recommended_vision_model"] == "qwen2.5vl:7b"

    # 1. Ping thật: model đã cài -> ok=True
    ping_res = provider.ping()
    assert ping_res.ok is True
    assert "0.6.5" in ping_res.message
    assert "qwen2.5:7b" in ping_res.message

    # 2. Extract TEXT_ONLY với JSON Schema rút gọn trong tham số format + compact prompt + dynamic num_ctx + keep_alive + think=False
    data = provider.extract(_sample_prompt("TEXT_ONLY"))
    assert data["header"]["doc_no"] == "0001234"
    chat_call = [c for c in captured if c[1] == "/api/chat"][-1][2]
    assert chat_call is not None
    assert isinstance(chat_call["format"], dict)
    assert "description" not in json.dumps(chat_call["format"])
    assert len(chat_call["messages"][0]["content"]) < 3000
    assert chat_call["options"]["num_ctx"] <= 4096
    assert chat_call["keep_alive"] == "15m"
    assert chat_call["think"] is False
    assert provider.last_metrics is not None
    assert provider.last_metrics.duration_ms == 1200

    # 3. Extract VISION truyền images base64
    vis_provider = build_llm_provider(
        LlmProviderConfig(
            code="OLLAMA_VISION",
            name="Ollama Vision",
            provider_type="OLLAMA_LOCAL",
            base_url="http://127.0.0.1:11434",
            model_name="qwen2.5vl:7b",
            exec_mode="VISION",
            allow_private_net=True,
        ),
        transport=transport,
    )
    vis_ping = vis_provider.ping()
    assert vis_ping.ok is True
    vis_provider.extract(_sample_prompt("VISION"), images_b64=["data:image/png;base64,AAAA"])
    vis_call = [c for c in captured if c[1] == "/api/chat"][-1][2]
    assert vis_call is not None
    assert vis_call["messages"][1]["images"] == ["AAAA"]

    # 4. Ping với model chưa tải -> ok=False kèm lệnh ollama pull
    missing_provider = build_llm_provider(
        LlmProviderConfig(
            code="OLLAMA_MISS",
            name="Ollama Missing",
            provider_type="OLLAMA_LOCAL",
            base_url="http://127.0.0.1:11434",
            model_name="llama3.3:70b",
            allow_private_net=True,
        ),
        transport=transport,
    )
    miss_ping = missing_provider.ping()
    assert miss_ping.ok is False
    assert "ollama pull llama3.3:70b" in miss_ping.message

    # 5. Local Privacy Mode chặn Public Internet
    pub_provider = build_llm_provider(
        LlmProviderConfig(
            code="OLLAMA_PUB",
            name="Ollama Public",
            provider_type="OLLAMA_LOCAL",
            base_url="https://ollama.public.example",
            model_name="qwen2.5:7b",
            allow_private_net=True,
            extra_config={"local_privacy_mode": True},
        ),
        transport=transport,
        resolver=_PUBLIC_IP_RESOLVER,
    )
    with pytest.raises(OcrLlmError) as exc_priv:
        pub_provider.extract(_sample_prompt("TEXT_ONLY"))
    assert exc_priv.value.code == ErrorCode.SSRF_BLOCKED.value


def test_ssrf_guard_blocks_metadata_and_controls_private_net() -> None:
    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(_sample_invoice_json())}}]},
        )

    transport = httpx.MockTransport(handler)

    # 1. Chặn AWS/GCP metadata IP 169.254.169.254 khi allow_private_net=False
    imds_provider = build_llm_provider(
        LlmProviderConfig(
            code="IMDS",
            name="IMDS Test",
            provider_type="OPENAI_COMPATIBLE",
            base_url="http://169.254.169.254/latest/meta-data",
            model_name="gpt-4o",
            allow_private_net=False,
        ),
        transport=transport,
    )
    with pytest.raises(OcrLlmError) as exc_imds:
        imds_provider.extract(_sample_prompt("TEXT_ONLY"))
    assert exc_imds.value.code == ErrorCode.OCR_PROVIDER_CALL_FAILED.value
    assert "SSRF" in exc_imds.value.message
    assert called is False

    # 2. Chặn internal host khi allow_private_net=False
    internal_blocked = build_llm_provider(
        LlmProviderConfig(
            code="INTERNAL_NO",
            name="Internal Blocked",
            provider_type="OPENAI_COMPATIBLE",
            base_url="http://10.20.30.40:8000/v1",
            model_name="vllm-qwen",
            allow_private_net=False,
        ),
        transport=transport,
    )
    with pytest.raises(OcrLlmError):
        internal_blocked.extract(_sample_prompt("TEXT_ONLY"))
    assert called is False

    # 3. Cho phép internal host khi allow_private_net=True
    internal_allowed = build_llm_provider(
        LlmProviderConfig(
            code="INTERNAL_OK",
            name="Internal Allowed",
            provider_type="OPENAI_COMPATIBLE",
            base_url="http://10.20.30.40:8000/v1",
            model_name="vllm-qwen",
            allow_private_net=True,
        ),
        transport=transport,
    )
    out = internal_allowed.extract(_sample_prompt("TEXT_ONLY"))
    assert called is True
    assert out["header"]["doc_no"] == "0001234"


@dataclass
class _FakeValidationReport:
    is_valid: bool
    errors: list[str]


def test_extract_with_self_correction_retries_once_and_stops() -> None:
    prompts_seen: list[str] = []
    responses = [
        _sample_invoice_json(total_amount="999999"),  # Lần 1: sai tổng tiền
        _sample_invoice_json(total_amount="1100000"),  # Lần 2: đã sửa khớp
        _sample_invoice_json(total_amount="1100000"),  # Không được gọi tới lần 3
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        prompts_seen.append(str(body["messages"][1]["content"]))
        idx = len(prompts_seen) - 1
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(responses[idx], ensure_ascii=False)}}]},
        )

    provider = build_llm_provider(
        LlmProviderConfig(
            code="OAI_SC",
            name="OpenAI Self-Correct",
            provider_type="OPENAI_COMPATIBLE",
            base_url="https://api.openai.com/v1",
            model_name="gpt-4o-mini",
            api_key="sk-sc-test",
        ),
        transport=httpx.MockTransport(handler),
        resolver=_PUBLIC_IP_RESOLVER,
    )

    def validator(result: OcrExtractionResult, _rules: OcrValidationRules | dict[str, Any] | None) -> _FakeValidationReport:
        subtotal = Decimal(str(result.header.get("subtotal_amount") or "0"))
        tax = Decimal(str(result.header.get("tax_amount") or "0"))
        total = Decimal(str(result.header.get("total_amount") or "0"))
        if subtotal + tax != total:
            return _FakeValidationReport(
                is_valid=False,
                errors=[f"Tổng tiền thanh toán ({total}) không khớp tiền hàng + thuế ({subtotal + tax})."],
            )
        return _FakeValidationReport(is_valid=True, errors=[])

    result, final_errors = extract_with_self_correction(
        provider,
        _sample_prompt("TEXT_ONLY"),
        validation_rules=OcrValidationRules(),
        max_retries=1,
        validator_fn=validator,
    )
    assert len(prompts_seen) == 2
    assert "bị lỗi hậu kiểm toán học / nghiệp vụ" in prompts_seen[1]
    assert final_errors == []
    assert result.extraction_method == "LLM_OPENAI_COMPATIBLE"
    assert result.header["total_amount"] == "1100000"
    assert result.lines[0].qty == Decimal("2")
    assert result.lines[0].line_amount == Decimal("1000000")


def test_extract_with_self_correction_respects_max_retries_limit() -> None:
    call_count = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(_sample_invoice_json(total_amount="500"))}}]},
        )

    provider = build_llm_provider(
        LlmProviderConfig(
            code="OAI_LIMIT",
            name="OpenAI Limit",
            provider_type="OPENAI_COMPATIBLE",
            base_url="https://api.openai.com/v1",
            model_name="gpt-4o-mini",
        ),
        transport=httpx.MockTransport(handler),
        resolver=_PUBLIC_IP_RESOLVER,
    )

    def always_fail(
        _result: OcrExtractionResult,
        _rules: OcrValidationRules | dict[str, Any] | None,
    ) -> _FakeValidationReport:
        return _FakeValidationReport(is_valid=False, errors=["Lệch tổng tiền thanh toán."])

    _result, errors = extract_with_self_correction(
        provider,
        _sample_prompt("TEXT_ONLY"),
        max_retries=1,
        validator_fn=always_fail,
    )
    assert call_count == 2
    assert errors == ["Lệch tổng tiền thanh toán."]


@pytest.mark.parametrize("status_code", [401, 500])
def test_http_errors_never_leak_api_key(status_code: int) -> None:
    secret_key = "sk-super-sensitive-token-xyz-987654"

    def handler(_request: httpx.Request) -> httpx.Response:
        # Giả lập upstream echo ngược API key trong response body
        return httpx.Response(
            status_code,
            text=f"Upstream error {status_code}: invalid credential {secret_key}",
        )

    provider = build_llm_provider(
        LlmProviderConfig(
            code="OAI_ERR",
            name="OpenAI Error Test",
            provider_type="OPENAI_COMPATIBLE",
            base_url="https://api.openai.com/v1",
            model_name="gpt-4o-mini",
            api_key=secret_key,
        ),
        transport=httpx.MockTransport(handler),
        resolver=_PUBLIC_IP_RESOLVER,
    )

    with pytest.raises(OcrLlmError) as exc_info:
        provider.extract(_sample_prompt("TEXT_ONLY"))

    err = exc_info.value
    assert err.code == ErrorCode.OCR_PROVIDER_CALL_FAILED.value
    assert secret_key not in err.message
    assert secret_key not in str(err)
    assert secret_key not in json.dumps(err.details or {}, ensure_ascii=False)


@pytest.mark.parametrize(
    ("model_name", "extra_config", "expected_budget", "expected_max_output"),
    [
        ("gemini-flash-latest", {}, 0, 1536),
        ("gemini-2.5-flash", {}, 0, 1536),
        ("gemini-2.5-pro", {}, 512, 2048),
        ("gemini-2.0-flash", {}, None, 1536),
        ("gemini-2.5-flash", {"thinking_budget": 256}, 256, 1792),
        ("gemini-2.5-flash", {"thinking_budget": "off"}, None, 1536),
    ],
)
def test_gemini_chat_thinking_budget_by_model_and_override(
    model_name: str,
    extra_config: dict[str, Any],
    expected_budget: int | None,
    expected_max_output: int,
) -> None:
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "{}"}]}}],
                "usageMetadata": {
                    "promptTokenCount": 100,
                    "candidatesTokenCount": 20,
                    "thoughtsTokenCount": 7,
                },
            },
        )

    provider = GeminiNativeProvider(
        LlmProviderConfig(
            code="GEMINI_TRIAL",
            name="GEMINI_TRIAL",
            provider_type="GEMINI",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            model_name=model_name,
            extra_config=extra_config,
        ),
        transport=httpx.MockTransport(handler),
        resolver=_PUBLIC_IP_RESOLVER,
    )
    _text, metrics = provider.chat_completion(
        [{"role": "user", "content": "test"}],
        max_tokens=1536,
    )
    generation = captured[0]["generationConfig"]
    assert generation["maxOutputTokens"] == expected_max_output
    if expected_budget is None:
        assert "thinkingConfig" not in generation
    else:
        assert generation["thinkingConfig"] == {"thinkingBudget": expected_budget}
    assert metrics["thoughts_tokens"] == 7


def test_fallback_models_helpers_fast_429_and_cooldown() -> None:
    """Chuẩn hóa danh sách fallback_models, cắt retry 429 khi còn model dự phòng, và sắp xếp cooldown."""
    from app.engine.ocr_llm import (
        clear_model_cooldowns,
        expand_provider_model_configs,
        is_limit_or_overload_error,
        mark_model_rate_limited,
        order_candidates_with_cooldown,
    )
    from app.schemas.ocr import normalize_fallback_models

    clear_model_cooldowns()
    assert normalize_fallback_models(
        "gemini-2.5-flash, gemini-2.5-flash-lite; GEMINI-2.5-FLASH-LITE\ngemini-2.0-flash",
        primary_model="gemini-2.5-flash",
    ) == ["gemini-2.5-flash-lite", "gemini-2.0-flash"]

    base_cfg = LlmProviderConfig(
        code="GEM_FB",
        name="Gemini FB",
        provider_type="GEMINI",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        model_name="gemini-2.5-flash",
        api_key="k-secret",
        extra_config={"fallback_models": ["gemini-2.5-flash-lite", "gemini-2.0-flash"]},
    )
    cands = expand_provider_model_configs(base_cfg)
    assert [c.model_name for c in cands] == ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"]
    assert cands[0].extra_config.get("_has_fallback_models") is True
    assert cands[1].extra_config.get("_has_fallback_models") is True
    assert "_has_fallback_models" not in cands[2].extra_config

    mark_model_rate_limited("GEM_FB", "gemini-2.5-flash", cooldown_sec=30.0)
    ordered = order_candidates_with_cooldown(cands, key_fn=lambda c: (c.code, c.model_name))
    assert [c.model_name for c in ordered] == ["gemini-2.5-flash-lite", "gemini-2.0-flash", "gemini-2.5-flash"]

    # Khi _has_fallback_models=True: gặp HTTP 429 RPM (không phải per day) chỉ gọi 1 lần HTTP, không retry 3 lần.
    http_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        http_calls.append(str(request.url))
        if "gemini-2.5-flash:" in str(request.url):
            return httpx.Response(429, json={"error": {"message": "Rate limit exceeded"}})
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "{}"}]}}]},
        )

    p0 = build_llm_provider(
        cands[0],
        transport=httpx.MockTransport(handler),
        resolver=_PUBLIC_IP_RESOLVER,
    )
    with pytest.raises(OcrLlmError) as exc_info:
        p0.chat_completion([{"role": "user", "content": "hi"}])
    assert len(http_calls) == 1
    assert is_limit_or_overload_error(exc_info.value) is True

    # with_model giữ nguyên transport & resolver, nhảy sang model fallback 1 và thành công.
    p1 = p0.with_model("gemini-2.5-flash-lite", has_more_fallbacks=True)
    text, _metrics = p1.chat_completion([{"role": "user", "content": "hi"}])
    assert text == "{}"
    assert "gemini-2.5-flash-lite:generateContent" in http_calls[-1]

    # Lỗi 401 Unauthorized không được phép coi là lỗi limit để fallback
    assert (
        is_limit_or_overload_error(
            OcrLlmError("HTTP 401 Unauthorized", details={"status_code": 401, "error_preview": "invalid api key"})
        )
        is False
    )
    clear_model_cooldowns()

