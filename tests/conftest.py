from __future__ import annotations

from typing import Any, Generator

import pytest
from sqlalchemy import Engine, create_engine, select, text

from app.core.config import get_settings
from app.core.time import utc_now_naive
from app.db.engine import dispose_db_engines, register_sqlite_datetime_adapters
from app.db.helpers import pk_from_insert
from app.db.metadata import recon_role, recon_role_menu, recon_user_role

register_sqlite_datetime_adapters()


def _seed_perm_rows(conn: Any, assignments: dict[int, list[str]] | None, now: Any, role_ids: dict[str, int]) -> None:
    """Chèn vai trò/menu/gán vai trò trên một connection sẵn có (gộp truy vấn lô)."""
    from app.ui.menus import ROLE_MENUS_SEED

    seed_roles = [
        ("ADMIN", "Y"),
        ("TEMPLATE_OWNER", "N"),
        ("OPERATOR", "N"),
        ("VIEWER", "N"),
    ]
    existing_roles = {
        str(code): int(rid)
        for code, rid in conn.execute(
            select(recon_role.c.CODE, recon_role.c.ID).where(
                recon_role.c.CODE.in_([c for c, _ in seed_roles])
            )
        ).all()
    }
    for code, is_system in seed_roles:
        if code in existing_roles:
            role_ids[code] = existing_roles[code]
            continue
        res = conn.execute(
            recon_role.insert().values(
                CODE=code,
                NAME=code,
                IS_SYSTEM=is_system,
                IS_ACTIVE="Y",
                CREATED_BY="SEED",
                CREATED_AT=now,
                UPDATED_BY="SEED",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        role_ids[code] = pk_from_insert(res)

    existing_role_menus = {
        (int(rid), str(mcode))
        for rid, mcode in conn.execute(
            select(recon_role_menu.c.ROLE_ID, recon_role_menu.c.MENU_CODE).where(
                recon_role_menu.c.ROLE_ID.in_(list(role_ids.values()))
            )
        ).all()
    }
    rm_to_insert = [
        {
            "ROLE_ID": role_ids[role_code],
            "MENU_CODE": menu,
            "GRANTED_BY": "SEED",
            "GRANTED_AT": now,
        }
        for role_code, menus in ROLE_MENUS_SEED.items()
        for menu in menus
        if (role_ids[role_code], menu) not in existing_role_menus
    ]
    if rm_to_insert:
        conn.execute(recon_role_menu.insert(), rm_to_insert)

    if assignments:
        target_uids = [int(uid) for uid in assignments]
        existing_user_roles = {
            (int(uid), int(rid))
            for uid, rid in conn.execute(
                select(recon_user_role.c.USER_ID, recon_user_role.c.ROLE_ID).where(
                    recon_user_role.c.USER_ID.in_(target_uids)
                )
            ).all()
        }
        ur_to_insert = [
            {
                "USER_ID": int(user_id),
                "ROLE_ID": role_ids[role_code],
                "ASSIGNED_BY": "SEED",
                "ASSIGNED_AT": now,
                "CREATED_AT": now,
            }
            for user_id, roles in assignments.items()
            for role_code in roles
            if (int(user_id), role_ids[role_code]) not in existing_user_roles
        ]
        if ur_to_insert:
            conn.execute(recon_user_role.insert(), ur_to_insert)


def seed_perm_basics(
    engine: Engine,
    assignments: dict[int, list[str]] | None = None,
    conn: object = None,
) -> dict[str, int]:
    """Seed dữ liệu phân quyền tối thiểu cho fixture test cũ (task 19).

    Đồng bộ menu từ code, tạo 4 vai trò seed kèm menu, rồi gán vai trò cho
    các user đã tồn tại trong DB theo `assignments` ({user_id: [mã vai trò]}).
    Trả về {mã vai trò: role_id}. Xóa cache quyền sau khi seed để test sau
    không dùng nhầm cache của DB khác. Truyền `conn` khi gọi trong một
    transaction đang mở để thấy các user vừa chèn chưa commit; khi đó
    menu/vai trò phải được đồng bộ trước bằng một lần gọi không có `conn`
    (đồng bộ mở transaction riêng nên không gọi được trong transaction).
    """
    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache

    now = utc_now_naive()
    role_ids: dict[str, int] = {}
    if conn is not None:
        _seed_perm_rows(conn, assignments, now, role_ids)
    else:
        sync_from_code(engine)
        with engine.begin() as tx_conn:
            _seed_perm_rows(tx_conn, assignments, now, role_ids)
    clear_perm_cache()
    return role_ids


@pytest.fixture(autouse=True)
def _clear_perm_cache() -> Generator[None, None, None]:
    """Xóa cache quyền trước/sau mỗi test (task 19).

    Cache menu hiệu lực key theo (user_id, PERM_REVISION); các test dùng
    DB tạm khác nhau nhưng cùng user_id/revision nên cache cũ sẽ rò
    sang test sau nếu không xóa.
    """
    from app.services.perm import clear_perm_cache

    clear_perm_cache()
    yield
    clear_perm_cache()


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Generator[None, None, None]:
    """Xóa cache settings trước/sau mỗi test (task 20 bước 3).

    `get_settings` là lru_cache: fixture đổi RECON_DB_URL (kèm
    cache_clear ở setup, không có ở teardown) sẽ để settings trỏ sang
    DB tạm của test trước, khiến test sau dùng nhầm engine — ví dụ
    test_page_dashboard để user_id=1 là operator, làm thanh bên của
    test_ui_shell rỗng vì `get_nav_items_for_menus` giờ đọc cây menu
    từ DB thay vì hằng số code.
    """
    from app.core.config import get_settings

    get_settings.cache_clear()
    dispose_db_engines()
    yield
    dispose_db_engines()
    get_settings.cache_clear()


@pytest.fixture
def oracle_test() -> Generator[Engine, None, None]:
    """Fixture kết nối tới CSDL Oracle test qua VPN.

    Tự động skip nếu thiếu các biến môi trường ORACLE_TEST_*
    hoặc không kết nối được qua VPN.
    """
    settings = get_settings()
    if not settings.ORACLE_TEST_DSN or not settings.ORACLE_TEST_SRC_USER or not settings.ORACLE_TEST_SRC_PASSWORD:
        pytest.skip("Thiếu cấu hình ORACLE_TEST_* trong môi trường; tự động skip test Oracle.")

    # Tạo URL kết nối Oracle Thin mode
    oracle_url = (
        f"oracle+oracledb://{settings.ORACLE_TEST_SRC_USER}:{settings.ORACLE_TEST_SRC_PASSWORD}@"
        f"{settings.ORACLE_TEST_DSN}"
    )

    try:
        engine = create_engine(oracle_url, pool_pre_ping=True)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1 FROM DUAL"))
    except Exception as exc:
        pytest.skip(f"Không thể kết nối tới Oracle server qua VPN: {exc}")

    yield engine
    engine.dispose()
