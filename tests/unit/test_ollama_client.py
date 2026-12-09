"""Unit tests cho OllamaRuntimeClient dùng chung & chính sách Local Privacy (Task 129)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.engine.ollama_client import (
    DEFAULT_OLLAMA_BASE_URL,
    OllamaClientError,
    OllamaRuntimeClient,
    model_name_matches,
    validate_ollama_endpoint,
)
from app.schemas.errors import ErrorCode


def _resolver_factory(mapping: dict[str, list[str]]) -> Any:
    def _resolve(host: str, _port: int | None) -> list[str]:
        if host in mapping:
            return mapping[host]
        return ["93.184.216.34"]

    return _resolve


def test_validate_ollama_endpoint_local_privacy_policy() -> None:
    # Loopback luôn được phép cho Ollama Local
    assert validate_ollama_endpoint("http://127.0.0.1:11434", local_privacy_mode=True) == ["127.0.0.1"]
    assert validate_ollama_endpoint(
        "http://localhost:11434",
        local_privacy_mode=True,
        resolver=_resolver_factory({"localhost": ["127.0.0.1"]}),
    ) == ["127.0.0.1"]
    assert validate_ollama_endpoint("http://[::1]:11434", local_privacy_mode=True) == ["::1"]

    # LAN chỉ được phép khi Admin bật allow_private_net=True
    with pytest.raises(OllamaClientError) as exc_lan_blocked:
        validate_ollama_endpoint("http://192.168.1.50:11434", allow_private_net=False, local_privacy_mode=True)
    assert exc_lan_blocked.value.code == ErrorCode.SSRF_BLOCKED.value

    assert validate_ollama_endpoint(
        "http://192.168.1.50:11434",
        allow_private_net=True,
        local_privacy_mode=True,
    ) == ["192.168.1.50"]

    # Local Privacy Mode CHẶN TUYỆT ĐỐI Public Internet kể cả khi allow_private_net=True
    with pytest.raises(OllamaClientError) as exc_pub:
        validate_ollama_endpoint(
            "https://ollama.example-public.com",
            allow_private_net=True,
            local_privacy_mode=True,
            resolver=_resolver_factory({"ollama.example-public.com": ["8.8.8.8"]}),
        )
    assert exc_pub.value.code == ErrorCode.SSRF_BLOCKED.value
    assert "nội bộ" in exc_pub.value.message.lower() or "public" in exc_pub.value.message.lower()

    # Cloud metadata & link-local luôn bị chặn ở mọi chế độ
    for forbidden in ("http://169.254.169.254:11434", "http://[fd00:ec2::254]:11434", "file:///etc/passwd"):
        with pytest.raises(OllamaClientError) as exc_meta:
            validate_ollama_endpoint(forbidden, allow_private_net=True, local_privacy_mode=True)
        assert exc_meta.value.code == ErrorCode.SSRF_BLOCKED.value

    # Khi tắt local_privacy_mode: cho phép server public hợp lệ
    assert validate_ollama_endpoint(
        "https://ollama.corp-gateway.example",
        allow_private_net=False,
        local_privacy_mode=False,
        resolver=_resolver_factory({"ollama.corp-gateway.example": ["93.184.216.34"]}),
    ) == ["93.184.216.34"]


def test_ollama_client_version_tags_ps_show_and_unload() -> None:
    seen: list[tuple[str, str, dict[str, Any] | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        seen.append((request.method, request.url.path, body))
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.6.5"})
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "qwen2.5:7b",
                            "size": 4683087332,
                            "modified_at": "2026-12-09T09:00:00Z",
                            "details": {
                                "family": "qwen2",
                                "families": ["qwen2"],
                                "parameter_size": "7.6B",
                                "quantization_level": "Q4_K_M",
                            },
                        },
                        {
                            "name": "qwen2.5vl:7b",
                            "size": 5990000000,
                            "details": {
                                "family": "qwen25vl",
                                "families": ["qwen25vl", "clip"],
                                "parameter_size": "8.3B",
                                "quantization_level": "Q4_K_M",
                            },
                        },
                    ]
                },
            )
        if request.url.path == "/api/ps":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "qwen2.5:7b",
                            "size": 5200000000,
                            "size_vram": 0,
                            "expires_at": "2026-12-09T10:15:00Z",
                            "context_length": 8192,
                        }
                    ]
                },
            )
        if request.url.path == "/api/show":
            model = str((body or {}).get("model") or "")
            if "vl" in model:
                return httpx.Response(
                    200,
                    json={
                        "capabilities": ["completion", "vision"],
                        "details": {"family": "qwen25vl", "parameter_size": "8.3B"},
                        "model_info": {"qwen25vl.context_length": 32768},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "capabilities": ["completion"],
                    "details": {"family": "qwen2", "parameter_size": "7.6B"},
                    "model_info": {"qwen2.context_length": 32768},
                },
            )
        if request.url.path == "/api/generate":
            assert body is not None and body.get("keep_alive") == 0
            return httpx.Response(200, json={"done": True, "done_reason": "unload"})
        return httpx.Response(404, json={"error": "not found"})

    client = OllamaRuntimeClient(
        DEFAULT_OLLAMA_BASE_URL,
        transport=httpx.MockTransport(handler),
    )

    assert client.get_version() == "0.6.5"

    models = client.list_installed_models()
    assert len(models) == 2
    assert models[0].name == "qwen2.5:7b"
    assert models[0].quantization_level == "Q4_K_M"
    assert model_name_matches("qwen2.5:7b", [m.name for m in models])
    assert not model_name_matches("llama3.2:3b", [m.name for m in models])

    running = client.list_running_models()
    assert len(running) == 1
    assert running[0].name == "qwen2.5:7b"
    assert running[0].size_bytes == 5200000000
    assert running[0].context_length == 8192

    info_text = client.show_model_info("qwen2.5:7b")
    assert info_text.supports_vision is False
    assert info_text.context_length == 32768

    info_vis = client.show_model_info("qwen2.5vl:7b")
    assert info_vis.supports_vision is True
    assert info_vis.context_length == 32768

    assert client.unload_model("qwen2.5:7b") is True
    assert any(path == "/api/generate" for _, path, _ in seen)


def test_ollama_client_chat_structured_vision_and_schema_fallback() -> None:
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append(body)
        # Giả lập lần đầu server Ollama cũ từ chối JSON Schema object bằng HTTP 400
        if isinstance(body.get("format"), dict):
            return httpx.Response(400, json={"error": "invalid format parameter"})
        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "message": {"role": "assistant", "content": '{"doc_type_code":"INVOICE","header":{"doc_no":"HD01"},"lines":[]}'},
                "done": True,
                "total_duration": 2_500_000_000,
                "prompt_eval_count": 320,
                "eval_count": 64,
            },
        )

    client = OllamaRuntimeClient(
        "http://127.0.0.1:11434",
        transport=httpx.MockTransport(handler),
    )
    resp = client.chat(
        model="qwen2.5vl:7b",
        messages=[
            {"role": "system", "content": "Extract JSON"},
            {"role": "user", "content": "Read invoice"},
        ],
        images_b64=["data:image/png;base64,iVBORw0KGgo="],
        format_schema={"type": "object", "properties": {"header": {"type": "object"}}},
        options={"temperature": 0.0, "num_ctx": 8192},
        keep_alive="10m",
        think=False,
    )

    assert len(calls) == 2
    assert isinstance(calls[0]["format"], dict)
    assert calls[1]["format"] == "json"
    assert calls[0]["messages"][1]["images"] == ["iVBORw0KGgo="]
    assert calls[0]["options"] == {"temperature": 0.0, "num_ctx": 8192}
    assert calls[0]["keep_alive"] == "10m"
    assert calls[0]["think"] is False
    assert resp.metrics.used_schema_format is False
    assert resp.metrics.duration_ms == 2500
    assert resp.metrics.prompt_tokens == 320
    assert resp.metrics.eval_tokens == 64
    assert '"HD01"' in resp.content


def test_ollama_client_errors_unreachable_and_model_not_found() -> None:
    def handler_404(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model 'qwen2.5:7b' not found"})

    client_404 = OllamaRuntimeClient("http://127.0.0.1:11434", transport=httpx.MockTransport(handler_404))
    with pytest.raises(OllamaClientError) as exc_404:
        client_404.chat(model="qwen2.5:7b", messages=[{"role": "user", "content": "hi"}])
    assert exc_404.value.code == ErrorCode.OCR_OLLAMA_MODEL_NOT_FOUND.value
    assert "ollama pull qwen2.5:7b" in exc_404.value.message

    def handler_conn_err(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    client_down = OllamaRuntimeClient("http://127.0.0.1:11434", transport=httpx.MockTransport(handler_conn_err))
    with pytest.raises(OllamaClientError) as exc_down:
        client_down.get_version()
    assert exc_down.value.code == ErrorCode.OCR_OLLAMA_UNREACHABLE.value
    assert "11434" in exc_down.value.message
