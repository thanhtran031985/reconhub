"""Benchmark cô lập hiệu năng trang Dash của ReconHub (Python layout + SQL + Chromium).

Ví dụ chạy:
    uv run python .agents/skills/toi-uu-hieu-nang/scripts/bench_page.py \
        --route /inbound-apis \
        --tables RECON_INBOUND_API,RECON_INBOUND_API_TARGET,RECON_INBOUND_API_LOG,RECON_DATASET,RECON_DATASET_COL,RECON_LOOKUP_TYPE,RECON_LOOKUP_CODE \
        --wait-selector "#ia-main-tabs"
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import socket
import sqlite3
import tempfile
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

_BASE_TABLES: tuple[str, ...] = (
    "RECON_ROLE",
    "RECON_MENU",
    "RECON_ROLE_MENU",
    "RECON_SAVED_VIEW",
)
_BENCH_USER = "bench_admin"
_BENCH_PW = "Bench@123456"


def _build_isolated_db(src_db: Path, dst_db: Path, extra_tables: Iterable[str]) -> int:
    """Tạo SQLite tạm gọn từ metadata và chỉ copy các bảng chỉ định (mode=ro)."""
    from sqlalchemy import create_engine

    from app.core.auth import hash_password
    from app.db.metadata import metadata as sa_meta

    dst_engine = create_engine(f"sqlite:///{dst_db.as_posix()}")
    sa_meta.create_all(dst_engine)
    dst_engine.dispose()

    tables: list[str] = []
    for tbl in (*_BASE_TABLES, *extra_tables):
        clean = tbl.strip()
        if clean and clean not in tables:
            tables.append(clean)

    src = sqlite3.connect(f"file:{src_db.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(str(dst_db))
    try:
        dst.execute("PRAGMA foreign_keys = OFF")
        for tbl in tables:
            dst_cols = [r[1] for r in dst.execute(f'PRAGMA table_info("{tbl}")').fetchall()]
            src_cols = [r[1] for r in src.execute(f'PRAGMA table_info("{tbl}")').fetchall()]
            cols = [c for c in src_cols if c in dst_cols]
            if not cols:
                continue
            col_sql = ", ".join(f'"{c}"' for c in cols)
            ph = ", ".join("?" for _ in cols)
            rows = src.execute(f'SELECT {col_sql} FROM "{tbl}"').fetchall()
            if rows:
                dst.executemany(f'INSERT OR IGNORE INTO "{tbl}" ({col_sql}) VALUES ({ph})', rows)

        now = "2026-12-19 12:00:00"
        admin_id = 1
        dst.execute(
            """INSERT INTO RECON_USER (
                ID, USERNAME, FULL_NAME, EMAIL, PASSWORD_HASH, IS_ACTIVE,
                MUST_CHANGE_PW, FAILED_COUNT, SESSION_VERSION, CREATED_BY,
                CREATED_AT, UPDATED_AT, ROW_VERSION
            ) VALUES (?, ?, 'Bench Admin', 'bench@local', ?, 'Y', 'N', 0, 1, 'bench', ?, ?, 1)""",
            (admin_id, _BENCH_USER, hash_password(_BENCH_PW), now, now),
        )
        admin_role = dst.execute("SELECT ID FROM RECON_ROLE WHERE CODE = 'ADMIN'").fetchone()
        if admin_role:
            dst.execute(
                """INSERT OR IGNORE INTO RECON_USER_ROLE (
                    USER_ID, ROLE_ID, ASSIGNED_AT, ASSIGNED_BY, CREATED_AT
                ) VALUES (?, ?, ?, 'bench', ?)""",
                (admin_id, int(admin_role[0]), now, now),
            )
        dst.commit()
        return admin_id
    finally:
        dst.close()
        src.close()


def _count_dash_nodes(obj: Any) -> int:
    if isinstance(obj, dict):
        count = 1 if ("type" in obj and "namespace" in obj) else 0
        for val in obj.values():
            count += _count_dash_nodes(val)
        return count
    if isinstance(obj, list):
        return sum(_count_dash_nodes(item) for item in obj)
    return 0


def _collect_node_types(obj: Any, counts: dict[str, int]) -> None:
    if isinstance(obj, dict):
        if "type" in obj and "namespace" in obj:
            key = f"{obj['namespace']}.{obj['type']}"
            counts[key] = counts.get(key, 0) + 1
        for val in obj.values():
            _collect_node_types(val, counts)
    elif isinstance(obj, list):
        for item in obj:
            _collect_node_types(item, counts)


def _resolve_page_entry(route: str) -> dict[str, Any]:
    """Tra trang trong dash.page_registry (không import trực tiếp app.ui.pages.*)."""
    import dash

    norm = route.rstrip("/") or "/"
    for entry in dash.page_registry.values():
        path = str(entry.get("path") or "").rstrip("/") or "/"
        if path == norm:
            return dict(entry)
    for entry in dash.page_registry.values():
        tmpl = str(entry.get("path_template") or "")
        if tmpl and norm.startswith(tmpl.split("<", 1)[0].rstrip("/")):
            return dict(entry)
    raise SystemExit(f"Không tìm thấy route '{route}' trong dash.page_registry.")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Benchmark cô lập trang Dash của ReconHub.")
    parser.add_argument("--route", required=True, help="Đường dẫn trang, VD: /inbound-apis hoặc /report-models/1")
    parser.add_argument(
        "--tables",
        default="",
        help="Danh sách bảng SQLite cần copy (phân cách bằng dấu phẩy), ngoài các bảng quyền/menu cơ bản.",
    )
    parser.add_argument("--db", default="data/recon_app.db", help="Đường dẫn SQLite gốc (chỉ đọc).")
    parser.add_argument("--wait-selector", default="", help="CSS selector chờ sau khi mở trang trên Chromium.")
    parser.add_argument("--layout-arg", default="", help="Tham số vị trí truyền vào layout(arg) cho trang dynamic.")
    parser.add_argument("--skip-browser", action="store_true", help="Chỉ đo Python layout() + SQL + JSON payload.")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    src_db = Path(args.db)
    if not src_db.exists():
        raise SystemExit(f"Không thấy file SQLite nguồn: {src_db}")

    extra_tables = [t.strip() for t in str(args.tables).split(",") if t.strip()]
    tmpdir = Path(tempfile.mkdtemp(prefix="rh_bench_"))
    dst_db = tmpdir / "bench.db"

    try:
        os.environ["RECON_DB_URL"] = f"sqlite:///{dst_db.as_posix()}"
        admin_id = _build_isolated_db(src_db, dst_db, extra_tables)

        import flask
        from plotly.utils import PlotlyJSONEncoder
        from sqlalchemy import event

        from app.db.engine import get_recon_engine
        from app.ui.app import server

        eng = get_recon_engine()
        sql_log: list[tuple[float, str]] = []

        @event.listens_for(eng, "before_cursor_execute")
        def _before_exec(conn: Any, cursor: Any, stmt: str, params: Any, ctx: Any, execmany: bool) -> None:
            conn.info.setdefault("_rh_t0", []).append(time.perf_counter())

        @event.listens_for(eng, "after_cursor_execute")
        def _after_exec(conn: Any, cursor: Any, stmt: str, params: Any, ctx: Any, execmany: bool) -> None:
            t0 = conn.info["_rh_t0"].pop()
            sql_log.append(((time.perf_counter() - t0) * 1000.0, " ".join(stmt.split())[:110]))

        page_entry = _resolve_page_entry(args.route)
        layout_fn = page_entry["layout"]

        def _call_layout() -> Any:
            if args.layout_arg:
                return layout_fn(args.layout_arg)
            return layout_fn()

        with server.test_request_context(args.route):
            flask.session["user_id"] = admin_id
            flask.session["username"] = _BENCH_USER
            flask.session["sv"] = 1

            sql_log.clear()
            t0 = time.perf_counter()
            comp = _call_layout()
            cold_ms = (time.perf_counter() - t0) * 1000.0
            cold_sql = list(sql_log)

            t1 = time.perf_counter()
            payload = json.dumps(comp.to_plotly_json(), cls=PlotlyJSONEncoder)
            enc_ms = (time.perf_counter() - t1) * 1000.0

            t2 = time.perf_counter()
            parsed = json.loads(payload)
            dec_ms = (time.perf_counter() - t2) * 1000.0

            nodes = _count_dash_nodes(parsed)
            type_counts: dict[str, int] = {}
            _collect_node_types(parsed, type_counts)
            top_types = sorted(type_counts.items(), key=lambda x: -x[1])[:10]

            sql_log.clear()
            t3 = time.perf_counter()
            _ = _call_layout()
            warm_ms = (time.perf_counter() - t3) * 1000.0
            warm_sql = list(sql_log)

        warm_pragmas = sum(1 for _, stmt in warm_sql if "PRAGMA" in stmt.upper())
        print(
            f"LAYOUT_PY route={args.route} cold={cold_ms:.1f}ms warm={warm_ms:.1f}ms "
            f"json_enc={enc_ms:.1f}ms json_dec={dec_ms:.1f}ms "
            f"bytes={len(payload)} ({len(payload) / 1024:.1f} KB) dash_nodes={nodes}"
        )
        print(
            f"LAYOUT_SQL cold_count={len(cold_sql)} cold_sql_ms={sum(x[0] for x in cold_sql):.2f}ms "
            f"warm_count={len(warm_sql)} warm_sql_ms={sum(x[0] for x in warm_sql):.2f}ms warm_pragmas={warm_pragmas}"
        )
        for ms, stmt in sorted(warm_sql or cold_sql, key=lambda x: -x[0])[:8]:
            print(f"  SQL {ms:5.2f}ms: {stmt}")
        print(f"TOP_NODE_TYPES {top_types}")

        if args.skip_browser:
            return 0

        from playwright.sync_api import sync_playwright
        from werkzeug.serving import make_server

        logging.getLogger("werkzeug").setLevel(logging.ERROR)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        httpd = make_server("127.0.0.1", port, server, threaded=True)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"

        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                context = browser.new_context(viewport={"width": 1440, "height": 900})
                page = context.new_page()
                console_errors: list[str] = []
                page_errors: list[str] = []
                reqs: list[tuple[int, str, str]] = []

                page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
                page.on("pageerror", lambda e: page_errors.append(str(e)))
                page.on(
                    "response",
                    lambda r: reqs.append(
                        (r.status, r.headers.get("content-length") or "", (r.request.post_data or "")[:80])
                    )
                    if "_dash-update-component" in r.url
                    else None,
                )

                page.goto(f"{base}/login", wait_until="networkidle")
                page.locator("#login-username").fill(_BENCH_USER)
                page.locator("#login-password").fill(_BENCH_PW)
                page.locator("#login-submit-btn").click()
                page.wait_for_url(lambda u: "/login" not in u, timeout=15000)

                for phase in ("COLD", "WARM"):
                    reqs.clear()
                    sql_log.clear()
                    t0 = time.perf_counter()
                    page.goto(f"{base}{args.route}", wait_until="networkidle")
                    if args.wait_selector:
                        page.wait_for_selector(args.wait_selector, timeout=15000)
                    page.wait_for_timeout(450)
                    open_ms = (time.perf_counter() - t0) * 1000.0
                    dom_count = int(page.evaluate("() => document.querySelectorAll('*').length"))
                    raf_ms = float(
                        page.evaluate(
                            "() => new Promise(res => { const t = performance.now(); "
                            "requestAnimationFrame(() => requestAnimationFrame(() => res(performance.now() - t))); })"
                        )
                    )
                    pc = page.evaluate(
                        "() => performance.getEntriesByType('resource')"
                        ".filter(e => e.name.includes('_dash-update-component'))"
                        ".map(e => ({dur: Math.round(e.duration), enc: e.encodedBodySize, dec: e.decodedBodySize}))"
                    )
                    cnt_200 = sum(1 for r in reqs if r[0] == 200)
                    cnt_204 = sum(1 for r in reqs if r[0] == 204)
                    print(
                        f"{phase} open={open_ms:.1f}ms dom={dom_count} posts={len(reqs)} "
                        f"(200={cnt_200}, 204={cnt_204}) sql_count={len(sql_log)} "
                        f"sql_ms={sum(x[0] for x in sql_log):.2f}ms raf={raf_ms:.2f}ms"
                    )
                    print(f"  {phase}_PERF={pc}")
                    if phase == "WARM":
                        for st, cl, body in reqs:
                            print(f"  MOUNT_POST status={st} len={cl} body={body}")

                print(f"ERRORS console={len(console_errors)} page={len(page_errors)}")
                if console_errors:
                    print("  CONSOLE_ERRS:", console_errors[:10])
                if page_errors:
                    print("  PAGE_ERRS:", page_errors[:10])
                browser.close()
        finally:
            httpd.shutdown()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
