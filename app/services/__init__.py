from __future__ import annotations

import functools
import traceback
import uuid
from collections.abc import Callable
from typing import Any, ParamSpec, TypeVar

from pydantic import ValidationError

from app.core.logging import get_logger
from app.schemas.errors import ErrorCode, ServiceError, ServiceResult

P = ParamSpec("P")
R = TypeVar("R")
logger = get_logger("service")


def service(func: Callable[P, R]) -> Callable[P, ServiceResult[Any]]:
    """Decorator bọc các hàm service nghiệp vụ.

    Tự động chuẩn hóa kết quả thành ServiceResult, chuyển đổi ValidationError
    và ServiceError thành kết quả lỗi chuẩn, và ẩn stack trace của lỗi nội bộ.
    """

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> ServiceResult[Any]:
        try:
            res = func(*args, **kwargs)
            if isinstance(res, ServiceResult):
                return res
            return ServiceResult.success(data=res)

        except ServiceError as exc:
            return ServiceResult.fail(code=exc.code, message=exc.message, details=exc.details)

        except ValidationError as exc:
            err_details = []
            for err in exc.errors():
                loc = ".".join(str(part) for part in err.get("loc", []))
                err_details.append(
                    {
                        "field": loc,
                        "message": err.get("msg", ""),
                        "type": err.get("type", ""),
                    }
                )
            return ServiceResult.fail(
                code=ErrorCode.VALIDATION_ERROR,
                message="Dữ liệu không hợp lệ",
                details={"errors": err_details},
            )

        except Exception as exc:
            req_id = uuid.uuid4().hex[:12]
            logger.error(
                "service_internal_error",
                request_id=req_id,
                function=func.__qualname__,
                error=str(exc),
                exc_info=True,
            )
            _capture_service_exception(func, args, req_id, exc)
            return ServiceResult.fail(
                code=ErrorCode.INTERNAL_ERROR,
                message=f"Lỗi hệ thống nội bộ (mã tham chiếu: {req_id})",
                details={"request_id": req_id},
            )

    wrapper._is_service = True  # type: ignore[attr-defined]
    return wrapper


def _capture_service_exception(func: Callable[..., Any], args: tuple[Any, ...], req_id: str, exc: Exception) -> None:
    """Ghi fail-safe lỗi nội bộ @service vào RECON_SYS_EVENT_LOG để Admin tra cứu theo request_id."""
    try:
        mod = getattr(func, "__module__", "") or ""
        if mod.endswith(".ops_incident"):
            return
        user_name: str | None = None
        if args and hasattr(args[0], "username"):
            user_name = str(getattr(args[0], "username", "") or "") or None
        if not user_name:
            try:
                from app.core.session import get_current_ctx

                cur_ctx = get_current_ctx()
                if cur_ctx is not None:
                    user_name = cur_ctx.username
            except Exception:
                user_name = None
        page_path: str | None = None
        try:
            from flask import has_request_context, request

            if has_request_context():
                page_path = request.headers.get("X-Recon-Page-Path") or request.path
        except Exception:
            page_path = None

        from app.services.ops_incident import record_system_event

        record_system_event(
            event_type="SERVICE_ERROR",
            summary=f"{func.__qualname__}: {type(exc).__name__}: {exc}",
            request_id=req_id,
            error_code=ErrorCode.INTERNAL_ERROR,
            fingerprint_seed=f"{mod}.{func.__qualname__}|{type(exc).__name__}|{exc}",
            page_path=page_path,
            user_name=user_name,
            trace_payload={"function": f"{mod}.{func.__qualname__}"},
            stacktrace=traceback.format_exc(),
            dedup_by_fingerprint=True,
        )
    except Exception:
        pass


__all__ = ["service"]
