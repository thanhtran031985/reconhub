from __future__ import annotations

import html
import threading
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Connection, desc, func, select, update

from app.core.audit import write_audit_log
from app.core.auth import hash_password, verify_password
from app.core.context import Ctx, require_role
from app.core.session import invalidate_user_session_cache
from app.db.engine import get_recon_engine
from app.db.metadata import recon_login_log, recon_role, recon_user, recon_user_role
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.user import UserCreateDTO, UserResponse, UserUpdateDTO
from app.services import service
from app.services.perm import require_admin, requires_menu
from app.services.smtp_settings import build_app_url


def _count_active_admins(conn: Connection) -> int:
    """Đếm số lượng quản trị viên ADMIN đang kích hoạt trong hệ thống."""
    stmt = (
        select(recon_user.c.ID)
        .join(recon_user_role, recon_user.c.ID == recon_user_role.c.USER_ID)
        .join(recon_role, recon_user_role.c.ROLE_ID == recon_role.c.ID)
        .where(recon_role.c.CODE == "ADMIN")
        .where(recon_user.c.IS_ACTIVE == "Y")
    )
    return len(conn.execute(stmt).scalars().all())


def _get_user_roles(conn: Connection, user_id: int) -> list[str]:
    """Lấy danh sách mã vai trò của một người dùng."""
    return list(
        conn.execute(
            select(recon_role.c.CODE)
            .select_from(recon_user_role.join(recon_role, recon_user_role.c.ROLE_ID == recon_role.c.ID))
            .where(recon_user_role.c.USER_ID == user_id)
        )
        .scalars()
        .all()
    )


def _get_roles_for_users(conn: Connection, user_ids: list[int]) -> dict[int, list[str]]:
    """Tải hàng loạt mã vai trò cho danh sách user_id (chống N+1 query trong list_users)."""
    if not user_ids:
        return {}
    out: dict[int, list[str]] = {uid: [] for uid in user_ids}
    # Chia lô tối đa 500 ID để an toàn với giới hạn IN (...) của Oracle (1000)
    for start in range(0, len(user_ids), 500):
        chunk = user_ids[start : start + 500]
        rows = conn.execute(
            select(recon_user_role.c.USER_ID, recon_role.c.CODE)
            .select_from(recon_user_role.join(recon_role, recon_user_role.c.ROLE_ID == recon_role.c.ID))
            .where(recon_user_role.c.USER_ID.in_(chunk))
        ).all()
        for uid, code in rows:
            out.setdefault(int(uid), []).append(str(code))
    return out


def _role_ids_by_code(conn: Connection, codes: list[str]) -> dict[str, int]:
    """Tra ID vai trò theo mã; mã không tồn tại thì báo lỗi rõ."""
    rows = conn.execute(select(recon_role.c.ID, recon_role.c.CODE).where(recon_role.c.CODE.in_(codes))).all()
    found = {str(code): int(role_id) for role_id, code in rows}
    missing = [code for code in codes if code not in found]
    if missing:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Vai trò không tồn tại: {', '.join(missing)}",
        )
    return found


def _assign_roles(
    conn: Connection,
    user_id: int,
    role_codes: list[str],
    assigned_by: str,
    now: datetime,
) -> None:
    """Gán lại toàn bộ vai trò cho user (xóa cũ, thêm mới theo ROLE_ID)."""
    conn.execute(recon_user_role.delete().where(recon_user_role.c.USER_ID == user_id))
    if not role_codes:
        return
    role_ids = _role_ids_by_code(conn, role_codes)
    conn.execute(
        recon_user_role.insert(),
        [
            {
                "USER_ID": user_id,
                "ROLE_ID": role_ids[code],
                "ASSIGNED_BY": assigned_by,
                "ASSIGNED_AT": now,
                "CREATED_AT": now,
            }
            for code in role_codes
        ],
    )


def _build_user_response(user_row: Any, roles: list[str]) -> UserResponse:
    """Tạo đối tượng UserResponse từ dữ liệu dòng DB."""
    return UserResponse(
        id=int(user_row["ID"]),
        username=str(user_row["USERNAME"]),
        full_name=str(user_row["FULL_NAME"]),
        email=user_row["EMAIL"],
        is_active=(user_row["IS_ACTIVE"] == "Y"),
        must_change_pw=(user_row["MUST_CHANGE_PW"] == "Y"),
        roles=roles,
        failed_count=int(user_row["FAILED_COUNT"] or 0),
        locked_until=user_row["LOCKED_UNTIL"],
        last_login_at=user_row["LAST_LOGIN_AT"],
        pw_changed_at=user_row["PW_CHANGED_AT"],
        created_at=user_row["CREATED_AT"],
        created_by=str(user_row["CREATED_BY"]),
    )


@service
@requires_menu("user")
def list_users(
    ctx: Ctx,
    q: str | None = None,
    role: str | None = None,
    active: bool | None = None,
) -> list[UserResponse]:
    """Danh sách người dùng cho Admin, hỗ trợ tìm kiếm và lọc."""
    engine = get_recon_engine()
    require_admin(ctx, engine)

    with engine.connect() as conn:
        stmt = select(recon_user).order_by(recon_user.c.USERNAME)

        if active is not None:
            stmt = stmt.where(recon_user.c.IS_ACTIVE == ("Y" if active else "N"))

        if q:
            term = f"%{q.strip().lower()}%"
            stmt = stmt.where(
                (func.lower(recon_user.c.USERNAME).like(term))
                | (func.lower(recon_user.c.FULL_NAME).like(term))
                | (func.lower(recon_user.c.EMAIL).like(term))
            )

        rows = conn.execute(stmt).mappings().all()
        roles_map = _get_roles_for_users(conn, [int(r["ID"]) for r in rows])

        results: list[UserResponse] = []
        for row in rows:
            u_id = int(row["ID"])
            roles = roles_map.get(u_id, [])
            if role and role.upper() not in [r.upper() for r in roles]:
                continue
            results.append(_build_user_response(row, roles))

        return results


@service
@requires_menu("user")
def create_user(
    ctx: Ctx,
    dto: UserCreateDTO,
    async_email: bool = True,
) -> UserResponse:
    """Tạo người dùng mới (chỉ Admin)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    norm_username = dto.username.strip().lower()

    with engine.begin() as conn:
        existing = conn.execute(
            select(recon_user.c.ID).where(recon_user.c.USERNAME == norm_username)
        ).scalar_one_or_none()

        if existing is not None:
            raise ServiceError(
                ErrorCode.USERNAME_EXISTS,
                f"Tên đăng nhập '{dto.username}' đã tồn tại trong hệ thống",
            )

        pw_hash = hash_password(dto.password)

        ins_res = conn.execute(
            recon_user.insert().values(
                USERNAME=norm_username,
                FULL_NAME=dto.full_name.strip(),
                EMAIL=dto.email.strip() if dto.email else None,
                PASSWORD_HASH=pw_hash,
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="Y" if dto.must_change_pw else "N",
                FAILED_COUNT=0,
                SESSION_VERSION=1,
                CREATED_BY=ctx.username,
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        if ins_res.inserted_primary_key is None:
            raise ServiceError(ErrorCode.INTERNAL_ERROR, "Không lấy được ID người dùng vừa tạo")
        user_id = int(ins_res.inserted_primary_key[0])

        assigned_roles = [r.upper() for r in dto.roles] if dto.roles else ["VIEWER"]
        _assign_roles(conn, user_id, assigned_roles, ctx.username, now)

        write_audit_log(
            conn=conn,
            entity="USER",
            entity_id=user_id,
            action="CREATE_USER",
            actor=ctx.username,
            new_data={
                "username": norm_username,
                "full_name": dto.full_name,
                "email": dto.email,
                "roles": assigned_roles,
                "must_change_pw": dto.must_change_pw,
                "password_hash": "***",
            },
            now=now,
        )

        user_row = conn.execute(select(recon_user).where(recon_user.c.ID == user_id)).mappings().one()
        user_res = _build_user_response(user_row, assigned_roles)

    # Sau khi transaction DB đã commit thành công: Gửi email chào mừng tự động qua Mail Template Studio
    # Chạy ngầm trong luồng nền (async_email=True) để lưu user và đóng modal ngay lập tức
    if async_email:
        _send_welcome_user_email_background(ctx, dto, assigned_roles)
    else:
        _send_welcome_user_email(ctx, dto, assigned_roles)

    return user_res


_last_welcome_email_thread: threading.Thread | None = None


def _send_welcome_user_email_background(
    ctx: Ctx, dto: UserCreateDTO, assigned_roles: list[str]
) -> threading.Thread:
    """Tự động gửi email chào mừng người dùng mới trong luồng nền (non-blocking)."""
    global _last_welcome_email_thread
    thread = threading.Thread(
        target=_send_welcome_user_email,
        args=(ctx, dto, assigned_roles),
        daemon=True,
        name=f"welcome-email-{dto.username.strip().lower()}",
    )
    thread.start()
    _last_welcome_email_thread = thread
    return thread


def _send_welcome_user_email(ctx: Ctx, dto: UserCreateDTO, assigned_roles: list[str]) -> bool:
    """Tự động gửi email chào mừng và bàn giao tài khoản mới qua Mail Template Studio."""
    if not dto.email or not dto.email.strip() or "@" not in dto.email:
        return False

    try:
        from app.engine.mail_renderer import render_html_email, resolve_tokens
        from app.engine.mailer import send_smtp_email
        from app.services.mail_template_studio import get_active_template_for_event
        from app.services.smtp_settings import get_smtp_config_internal

        smtp_cfg = get_smtp_config_internal()
        if not smtp_cfg.get("host"):
            return False

        to_email = dto.email.strip()
        sender_name = ctx.full_name or ctx.username
        now = datetime.now()
        now_str = now.strftime("%d/%m/%Y %H:%M")

        context = {
            # Tiền tố user.*
            "user.username": dto.username.strip().lower(),
            "user.full_name": dto.full_name.strip(),
            "user.email": to_email,
            "user.roles": ", ".join(assigned_roles),
            "user.temp_password": dto.password,
            "user.must_change_pw": "Có" if dto.must_change_pw else "Không",
            "user.is_active": "Y",
            "user.created_at": now_str,
            # Dạng ngắn không tiền tố
            "username": dto.username.strip().lower(),
            "full_name": dto.full_name.strip(),
            "email": to_email,
            "roles": ", ".join(assigned_roles),
            "temp_password": dto.password,
            "must_change_pw": "Có" if dto.must_change_pw else "Không",
            "is_active": "Y",
            # System tokens
            "actor.name": sender_name,
            "actor.username": ctx.username,
            "created_at": now_str,
            "system.app_name": "ReconHub",
            "links.login": build_app_url("/login"),
            "links.page": build_app_url("/users"),
        }

        # Ưu tiên mẫu ACTIVE cho sự kiện USER_CREATED
        studio_tpl = get_active_template_for_event("USER_CREATED")
        if studio_tpl and studio_tpl.get("design_json"):
            subject = resolve_tokens(studio_tpl.get("subject_template", ""), context, escape_html=False)
            if not subject:
                subject = f"[ReconHub] Thông tin tài khoản người dùng {dto.username.strip()}"

            html_body = render_html_email(
                studio_tpl["design_json"],
                context,
                preheader=studio_tpl.get("preheader_template", ""),
            )
        else:
            # Fallback HTML cơ bản đẹp mắt (escape toàn bộ dữ liệu động)
            safe_full_name = html.escape(dto.full_name.strip())
            safe_sender = html.escape(sender_name)
            safe_user = html.escape(dto.username.strip().lower())
            safe_roles = html.escape(", ".join(assigned_roles))
            safe_pw = html.escape(dto.password)
            subject = f"[ReconHub] Thông tin tài khoản người dùng {dto.username.strip()}"
            html_body = f"""
            <div style="font-family: Arial, sans-serif; color: #2D3748; line-height: 1.6; max-width: 600px; margin: 0 auto; padding: 20px; border: 1px solid #E2E8F0; border-radius: 8px;">
                <h2 style="color: #1A365D; border-bottom: 2px solid #3182CE; padding-bottom: 8px;">ReconHub — Chào mừng người dùng mới</h2>
                <p>Xin chào <strong>{safe_full_name}</strong>,</p>
                <p>Tài khoản người dùng của bạn trên hệ thống ReconHub đã được tạo thành công bởi Quản trị viên <strong>{safe_sender}</strong>.</p>
                <div style="background-color: #F7FAFC; padding: 12px 16px; border-radius: 6px; border-left: 4px solid #3182CE; margin: 16px 0;">
                    <p style="margin: 4px 0;"><strong>Tên đăng nhập:</strong> <code style="font-family: monospace; font-size: 14px; background: #EDF2F7; padding: 2px 6px; border-radius: 3px;">{safe_user}</code></p>
                    <p style="margin: 4px 0;"><strong>Vai trò:</strong> {safe_roles}</p>
                    <p style="margin: 4px 0;"><strong>Mật khẩu ban đầu:</strong> <code style="font-family: monospace; font-size: 14px; background: #EDF2F7; padding: 2px 6px; border-radius: 3px;">{safe_pw}</code></p>
                </div>
                <p>Vui lòng đăng nhập hệ thống và thực hiện đổi mật khẩu ngay trong lần đăng nhập đầu tiên.</p>
                <p style="font-size: 12px; color: #718096; margin-top: 30px; border-top: 1px solid #E2E8F0; padding-top: 10px;">
                    Email tự động từ hệ thống ReconHub. Vui lòng không trả lời thư này.
                </p>
            </div>
            """

        from_name = smtp_cfg.get("from_name", "").strip()
        from_email = smtp_cfg.get("from_email", "").strip() or "reconhub@noreply.com"
        from_header = f"{from_name} <{from_email}>" if from_name else from_email

        send_res = send_smtp_email(
            host=smtp_cfg["host"],
            port=smtp_cfg.get("port", 587),
            security=smtp_cfg.get("security", "STARTTLS"),
            username=smtp_cfg.get("username", ""),
            password=smtp_cfg.get("password", ""),
            from_addr=from_header,
            to_addrs=[to_email],
            subject=subject,
            body_html=html_body,
        )

        engine = get_recon_engine()
        with engine.begin() as audit_conn:
            write_audit_log(
                conn=audit_conn,
                entity="USER",
                entity_id=0,
                action="SEND_WELCOME_EMAIL",
                actor=ctx.username,
                new_data={
                    "recipient": to_email,
                    "username": dto.username,
                    "success": bool(send_res.get("ok")),
                    "message": send_res.get("message", "OK"),
                },
            )
        return bool(send_res.get("ok"))
    except Exception as exc:
        try:
            engine = get_recon_engine()
            with engine.begin() as audit_conn:
                write_audit_log(
                    conn=audit_conn,
                    entity="USER",
                    entity_id=0,
                    action="SEND_WELCOME_EMAIL",
                    actor=ctx.username,
                    new_data={
                        "recipient": dto.email,
                        "username": dto.username,
                        "success": False,
                        "error": str(exc),
                    },
                )
        except Exception:
            pass
        return False


@service
@requires_menu("user")
def update_user(ctx: Ctx, user_id: int, dto: UserUpdateDTO) -> UserResponse:
    """Cập nhật thông tin và vai trò của người dùng (chỉ Admin)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    with engine.begin() as conn:
        user_row = conn.execute(select(recon_user).where(recon_user.c.ID == user_id)).mappings().first()

        if user_row is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy người dùng")

        current_roles = _get_user_roles(conn, user_id)

        # Bảo vệ LAST_ADMIN: Nếu bỏ vai trò Admin của admin duy nhất
        if dto.roles is not None:
            new_roles_norm = [r.upper() for r in dto.roles]
            if "ADMIN" in current_roles and "ADMIN" not in new_roles_norm:
                if user_row["IS_ACTIVE"] == "Y" and _count_active_admins(conn) <= 1:
                    raise ServiceError(
                        ErrorCode.LAST_ADMIN,
                        "Không thể xóa vai trò Admin của quản trị viên cuối cùng đang hoạt động",
                    )

        update_values: dict[str, Any] = {"UPDATED_AT": now}
        if dto.full_name is not None:
            update_values["FULL_NAME"] = dto.full_name.strip()
        if dto.email is not None:
            update_values["EMAIL"] = dto.email.strip() if dto.email else None

        roles_changed = False
        if dto.roles is not None:
            new_roles = [r.upper() for r in dto.roles]
            if set(new_roles) != set(current_roles):
                roles_changed = True
                _assign_roles(conn, user_id, new_roles, ctx.username, now)
                update_values["SESSION_VERSION"] = int(user_row["SESSION_VERSION"] or 1) + 1

        conn.execute(update(recon_user).where(recon_user.c.ID == user_id).values(**update_values))

        if roles_changed:
            invalidate_user_session_cache(user_id)

        final_roles = _get_user_roles(conn, user_id)

        write_audit_log(
            conn=conn,
            entity="USER",
            entity_id=user_id,
            action="UPDATE_USER",
            actor=ctx.username,
            old_data={
                "full_name": user_row["FULL_NAME"],
                "email": user_row["EMAIL"],
                "roles": current_roles,
            },
            new_data={
                "full_name": update_values.get("FULL_NAME", user_row["FULL_NAME"]),
                "email": update_values.get("EMAIL", user_row["EMAIL"]),
                "roles": final_roles,
            },
            now=now,
        )

        updated_row = conn.execute(select(recon_user).where(recon_user.c.ID == user_id)).mappings().one()
        return _build_user_response(updated_row, final_roles)


@service
@requires_menu("user")
def set_active(ctx: Ctx, user_id: int, is_active: bool) -> UserResponse:
    """Kích hoạt hoặc vô hiệu hóa tài khoản (chỉ Admin)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    with engine.begin() as conn:
        user_row = conn.execute(select(recon_user).where(recon_user.c.ID == user_id)).mappings().first()

        if user_row is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy người dùng")

        roles = _get_user_roles(conn, user_id)

        # Bảo vệ LAST_ADMIN: không được vô hiệu hóa admin duy nhất
        if not is_active and "ADMIN" in roles and user_row["IS_ACTIVE"] == "Y":
            if _count_active_admins(conn) <= 1:
                raise ServiceError(
                    ErrorCode.LAST_ADMIN,
                    "Không thể vô hiệu hóa quản trị viên cuối cùng đang hoạt động",
                )

        new_status = "Y" if is_active else "N"
        conn.execute(
            update(recon_user)
            .where(recon_user.c.ID == user_id)
            .values(
                IS_ACTIVE=new_status,
                SESSION_VERSION=int(user_row["SESSION_VERSION"] or 1) + 1,
                UPDATED_AT=now,
            )
        )

        invalidate_user_session_cache(user_id)

        write_audit_log(
            conn=conn,
            entity="USER",
            entity_id=user_id,
            action="ACTIVATE_USER" if is_active else "DEACTIVATE_USER",
            actor=ctx.username,
            old_data={"is_active": user_row["IS_ACTIVE"]},
            new_data={"is_active": new_status},
            now=now,
        )

        updated_row = conn.execute(select(recon_user).where(recon_user.c.ID == user_id)).mappings().one()
        return _build_user_response(updated_row, roles)


@service
@requires_menu("user")
def unlock_user(ctx: Ctx, user_id: int) -> UserResponse:
    """Mở khóa thủ công cho tài khoản bị khóa tạm (chỉ Admin)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    with engine.begin() as conn:
        user_row = conn.execute(select(recon_user).where(recon_user.c.ID == user_id)).mappings().first()

        if user_row is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy người dùng")

        roles = _get_user_roles(conn, user_id)

        conn.execute(
            update(recon_user)
            .where(recon_user.c.ID == user_id)
            .values(
                FAILED_COUNT=0,
                LOCKED_UNTIL=None,
                UPDATED_AT=now,
            )
        )

        write_audit_log(
            conn=conn,
            entity="USER",
            entity_id=user_id,
            action="UNLOCK_USER",
            actor=ctx.username,
            old_data={
                "failed_count": user_row["FAILED_COUNT"],
                "locked_until": (user_row["LOCKED_UNTIL"].isoformat() if user_row["LOCKED_UNTIL"] else None),
            },
            new_data={"failed_count": 0, "locked_until": None},
            now=now,
        )

        updated_row = conn.execute(select(recon_user).where(recon_user.c.ID == user_id)).mappings().one()
        return _build_user_response(updated_row, roles)


@service
@requires_menu("user")
def reset_password(ctx: Ctx, user_id: int, new_pw: str) -> bool:
    """Admin đặt lại mật khẩu cho người dùng và bật cờ MUST_CHANGE_PW."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    new_hash = hash_password(new_pw)

    with engine.begin() as conn:
        user_row = conn.execute(select(recon_user).where(recon_user.c.ID == user_id)).mappings().first()

        if user_row is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy người dùng")

        conn.execute(
            update(recon_user)
            .where(recon_user.c.ID == user_id)
            .values(
                PASSWORD_HASH=new_hash,
                MUST_CHANGE_PW="Y",
                PW_CHANGED_AT=now,
                SESSION_VERSION=int(user_row["SESSION_VERSION"] or 1) + 1,
                UPDATED_AT=now,
            )
        )

        invalidate_user_session_cache(user_id)

        write_audit_log(
            conn=conn,
            entity="USER",
            entity_id=user_id,
            action="RESET_PASSWORD",
            actor=ctx.username,
            new_data={"password_hash": "***", "must_change_pw": "Y"},
            now=now,
        )

        return True


@service
def change_password(ctx: Ctx, old_pw: str, new_pw: str) -> bool:
    """Người dùng tự đổi mật khẩu cá nhân."""
    require_role(ctx)  # Yêu cầu đã đăng nhập
    engine = get_recon_engine()
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    with engine.begin() as conn:
        user_row = conn.execute(select(recon_user).where(recon_user.c.ID == ctx.user_id)).mappings().first()

        if user_row is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy người dùng")

        if not verify_password(user_row["PASSWORD_HASH"], old_pw):
            raise ServiceError(ErrorCode.LOGIN_FAILED, "Mật khẩu hiện tại không đúng")

        new_hash = hash_password(new_pw)

        conn.execute(
            update(recon_user)
            .where(recon_user.c.ID == ctx.user_id)
            .values(
                PASSWORD_HASH=new_hash,
                MUST_CHANGE_PW="N",
                PW_CHANGED_AT=now,
                SESSION_VERSION=int(user_row["SESSION_VERSION"] or 1) + 1,
                UPDATED_AT=now,
            )
        )

        invalidate_user_session_cache(ctx.user_id)

        write_audit_log(
            conn=conn,
            entity="USER",
            entity_id=ctx.user_id,
            action="CHANGE_PASSWORD",
            actor=ctx.username,
            new_data={"password_hash": "***", "must_change_pw": "N"},
            now=now,
        )

        return True


@service
def complete_forced_password_change(ctx: Ctx, new_pw: str) -> int:
    """Hoàn tất đổi mật khẩu bắt buộc lần đầu (/login?step=change), xóa cache phiên và ghi audit."""
    require_role(ctx)
    clean_pw = (new_pw or "").strip()
    if len(clean_pw) < 6:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Mật khẩu mới phải có tối thiểu 6 ký tự")

    engine = get_recon_engine()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    new_hash = hash_password(clean_pw)

    with engine.begin() as conn:
        user_row = conn.execute(select(recon_user).where(recon_user.c.ID == ctx.user_id)).mappings().first()
        if user_row is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy người dùng")

        new_ver = int(user_row["SESSION_VERSION"] or 1) + 1
        conn.execute(
            update(recon_user)
            .where(recon_user.c.ID == ctx.user_id)
            .values(
                PASSWORD_HASH=new_hash,
                MUST_CHANGE_PW="N",
                PW_CHANGED_AT=now,
                SESSION_VERSION=new_ver,
                UPDATED_AT=now,
            )
        )
        write_audit_log(
            conn=conn,
            entity="USER",
            entity_id=ctx.user_id,
            action="FORCE_CHANGE_PASSWORD",
            actor=ctx.username,
            new_data={"password_hash": "***", "must_change_pw": "N"},
            now=now,
        )

    invalidate_user_session_cache(ctx.user_id)
    return new_ver


@service
@requires_menu("user")
def get_login_log(
    ctx: Ctx,
    user_id: int | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Lấy danh sách nhật ký đăng nhập (chỉ Admin)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)

    with engine.connect() as conn:
        stmt = select(recon_login_log).order_by(desc(recon_login_log.c.CREATED_AT)).limit(limit)
        if user_id is not None:
            stmt = stmt.where(recon_login_log.c.USER_ID == user_id)

        rows = conn.execute(stmt).mappings().all()
        return [dict(r) for r in rows]
