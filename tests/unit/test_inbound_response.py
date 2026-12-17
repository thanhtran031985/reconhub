"""Unit tests cho Schema & Động cơ tùy biến Response theo (API × Method × Outcome) (Task 1017)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.engine.inbound_response import (
    render_inbound_response,
    resolve_response_template,
    resolve_template_expr,
)
from app.schemas.inbound_api import PostActionConfig, ResponseTemplateSpec


def test_response_template_schema_validation_and_guards() -> None:
    cfg = PostActionConfig.model_validate(
        {
            "response_templates": {
                "post:success": {
                    "http_status": 201,
                    "headers": {"X-Order-Uid": "{{$master[0].ORDER_UUID}}"},
                    "body_template": {
                        "code": "00",
                        "id": "{{$master[0].__ID}}",
                        "count": "{{$result.inserted}}",
                    },
                },
                "*:validation_failed": {
                    "http_status": 422,
                    "body_template": {"code": "E422", "errors": "{{$error.errors}}"},
                },
            }
        }
    )
    assert "POST:SUCCESS" in cfg.response_templates
    assert "*:VALIDATION_FAILED" in cfg.response_templates

    # Khóa sai phương thức hoặc sai trạng thái bị từ chối
    with pytest.raises(ValidationError):
        PostActionConfig.model_validate({"response_templates": {"GET:SUCCESS": {"http_status": 200}}})
    with pytest.raises(ValidationError):
        PostActionConfig.model_validate({"response_templates": {"POST:UNKNOWN": {"http_status": 200}}})

    # Header nguy hiểm, bảo mật (Cache-Control / CORS / Set-Cookie) & CRLF bị chặn
    with pytest.raises(ValidationError):
        ResponseTemplateSpec.model_validate({"headers": {"Set-Cookie": "a=b"}})
    with pytest.raises(ValidationError):
        ResponseTemplateSpec.model_validate({"headers": {"cache-control": "public, max-age=86400"}})
    with pytest.raises(ValidationError):
        ResponseTemplateSpec.model_validate({"headers": {"Access-Control-Allow-Origin": "*"}})
    with pytest.raises(ValidationError):
        ResponseTemplateSpec.model_validate({"headers": {"X-Custom": "ok\r\nX-Evil: 1"}})

    # Giới hạn độ sâu template chống DoS
    deep: dict[str, object] = {}
    cur = deep
    for _ in range(13):
        nxt: dict[str, object] = {}
        cur["a"] = nxt
        cur = nxt
    with pytest.raises(ValidationError):
        ResponseTemplateSpec.model_validate({"body_template": deep})


def test_render_inbound_response_method_precedence_types_and_security() -> None:
    post_action = {
        "response_templates": {
            "POST:SUCCESS": {
                "http_status": 201,
                "headers": {"X-Order-Id": "{{$master[0].__ID}}", "X-Ref": "ORD-{{$request.order_no}}"},
                "body_template": {
                    "code": "00",
                    "message": "Tạo đơn {{$request.order_no}} thành công",
                    "id": "{{$master[0].__ID}}",
                    "uuid": "{{$master.ORDER_UUID}}",
                    "amount": "{{$master[0].TOTAL_AMOUNT}}",
                    "inserted": "{{$result.inserted}}",
                    "ok": "{{$result.ok}}",
                    "line_count": "{{$targets[1].inserted}}",
                    "blocked_dunder": "{{$master[0].__class__}}",
                    "blocked_root": "{{$secret.token}}",
                },
            },
            "DELETE:SUCCESS": {
                "http_status": 200,
                "body_template": {"code": "00", "deleted": "{{$result.deleted}}", "order_no": "{{$request.order_no}}"},
            },
            "*:SUCCESS": {
                "http_status": 200,
                "body_template": {"code": "00", "method": "{{$result.http_method}}"},
            },
        }
    }
    ctx = {
        "$result": {"ok": True, "inserted": 3, "deleted": 2, "http_method": "POST"},
        "$master": [{"__ID": 42, "ORDER_UUID": "uid-7", "TOTAL_AMOUNT": Decimal("2500000.50")}],
        "$targets": [{"step_order": 1, "inserted": 1}, {"step_order": 2, "inserted": 2}],
        "$request": {"order_no": "SO-2026-001"},
        "$error": {},
        "$system": {"now_vn": "2026-12-17T16:00:00+07:00"},
    }

    # 1. POST ưu tiên POST:SUCCESS -> HTTP 201, giữ nguyên kiểu int/bool, nội suy chuỗi, chặn dunder/root lạ
    st, body, hdrs, matched = render_inbound_response(
        post_action,
        http_method="POST",
        outcome="SUCCESS",
        default_status=200,
        default_body={"default": True},
        context=ctx,
    )
    assert st == 201
    assert matched == "POST:SUCCESS"
    assert hdrs == {"X-Order-Id": "42", "X-Ref": "ORD-SO-2026-001"}
    assert body["id"] == 42 and isinstance(body["id"], int)
    assert body["inserted"] == 3 and isinstance(body["inserted"], int)
    assert body["ok"] is True
    assert body["uuid"] == "uid-7"
    assert body["amount"] == "2500000.50"
    assert body["line_count"] == 2
    assert body["message"] == "Tạo đơn SO-2026-001 thành công"
    assert body["blocked_dunder"] is None
    assert body["blocked_root"] is None

    # 2. PUT rơi về *:SUCCESS
    ctx_put = {**ctx, "$result": {**ctx["$result"], "http_method": "PUT"}}
    st_put, body_put, _, matched_put = render_inbound_response(
        post_action,
        http_method="PUT",
        outcome="SUCCESS",
        default_status=200,
        default_body={"default": True},
        context=ctx_put,
    )
    assert st_put == 200 and matched_put == "*:SUCCESS" and body_put == {"code": "00", "method": "PUT"}

    # 3. DELETE khớp DELETE:SUCCESS
    st_del, body_del, _, matched_del = render_inbound_response(
        post_action,
        http_method="DELETE",
        outcome="SUCCESS",
        default_status=200,
        default_body={"default": True},
        context=ctx,
    )
    assert st_del == 200 and matched_del == "DELETE:SUCCESS"
    assert body_del == {"code": "00", "deleted": 2, "order_no": "SO-2026-001"}

    # 4. HTTP 204 No Content trả body = None (RFC 9110, tránh lỗi h11 trên uvicorn)
    st_204, body_204, hdrs_204, matched_204 = render_inbound_response(
        {"response_templates": {"DELETE:SUCCESS": {"http_status": 204, "headers": {"X-Deleted": "{{$result.deleted}}"}}}},
        http_method="DELETE",
        outcome="SUCCESS",
        default_status=200,
        default_body={"ok": True},
        context=ctx,
    )
    assert st_204 == 204 and body_204 is None and hdrs_204 == {"X-Deleted": "2"} and matched_204 == "DELETE:SUCCESS"

    # 5. Không có mẫu khớp -> giữ nguyên mặc định 100%
    st_def, body_def, hdrs_def, matched_def = render_inbound_response(
        None,
        http_method="POST",
        outcome="SUCCESS",
        default_status=200,
        default_body={"ok": True},
        context=ctx,
    )
    assert (st_def, body_def, hdrs_def, matched_def) == (200, {"ok": True}, {}, None)
    assert resolve_response_template(post_action, http_method="POST", outcome="CONFLICT") == (None, None)
    assert resolve_template_expr("$request.missing.field", ctx) is None
