"""Unit tests for Task 121 Bước 2: SSRF Guard, JSONPath Extractor & Pagination, Cron Parser."""

from __future__ import annotations

import base64
import json
import urllib.request
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import polars as pl
import pytest

from app.engine.cron import VN_TZ, next_cron_run, next_cron_run_utc_naive, parse_cron
from app.engine.curl_parser import parse_curl_for_connector, parse_curl_for_flow
from app.engine.json_extract import (
    apply_field_mapping,
    collect_paginated_records,
    discover_records_json_path,
    discover_session_token,
    extract_json_path,
    extract_pagination_hints,
    extract_records,
    infer_dataset_schema_from_records,
    mask_secrets_in_json_preview,
    parse_json_safe,
    records_to_polars_df,
)
from app.engine.ssrf_guard import (
    SafeRedirectHandler,
    SSRFViolationError,
    is_url_safe,
    validate_ip_address,
    validate_url,
)

# ==============================================================================
# 1. SSRF Guard (app/engine/ssrf_guard.py)
# ==============================================================================


class TestSSRFGuard:
    @pytest.mark.parametrize(
        "blocked_url",
        [
            "http://127.0.0.1:8050",
            "http://127.0.0.1:8050/health",
            "http://127.0.0.53/dns",
            "http://localhost",
            "http://localhost:8050/api",
            "http://sub.localhost/api",
            "http://169.254.169.254/latest/meta-data",
            "http://169.254.169.254/metadata/v1/",
            "http://[::1]",
            "http://[::1]:8050/hook",
            "http://[::ffff:127.0.0.1]:8050/hook",
            "http://[::ffff:169.254.169.254]/latest/meta-data",
            "http://[fe80::1]/link-local",
            "http://[fd00:ec2::254]/latest/meta-data",
            "http://100.100.100.200/latest/meta-data",
            "http://0.0.0.0:8050",
            "file:///etc/passwd",
            "ftp://93.184.216.34/export.csv",
            "gopher://93.184.216.34:70/_",
            "javascript:alert(1)",
            "data:text/plain;base64,SGVsbG8=",
            "",
            "http:///missing-host",
            "https://93.184.216.34:99999/bad-port",
            "http://public.example@169.254.169.254/latest",
            "http://169.254.169.254\\@93.184.216.34/latest",
        ],
    )
    def test_blocks_loopback_metadata_and_non_http_by_default(self, blocked_url: str) -> None:
        with pytest.raises(SSRFViolationError):
            validate_url(blocked_url)
        ok, err = is_url_safe(blocked_url)
        assert ok is False
        assert err is not None and len(err) > 0

    @pytest.mark.parametrize(
        "private_url",
        [
            "http://10.0.0.1/api/orders",
            "https://10.255.255.254:8443/v1",
            "http://192.168.1.100/v1/items",
            "http://172.16.0.1/v1",
            "http://172.24.10.5/v1",
            "http://172.31.255.254/v1",
            "http://[fd12:3456:789a::1]/v1",
            "http://[::ffff:10.1.2.3]/v1",
        ],
    )
    def test_rfc1918_blocked_by_default_and_allowed_when_allow_private_net(self, private_url: str) -> None:
        # Default: blocked
        with pytest.raises(SSRFViolationError):
            validate_url(private_url, allow_private_net=False)

        # Even if allow_loopback_for_test=True, RFC1918 must remain blocked when allow_private_net=False
        with pytest.raises(SSRFViolationError):
            validate_url(
                private_url,
                allow_private_net=False,
                allow_loopback_for_test=True,
            )

        # When ADMIN enables allow_private_net=True (LAN/VPN), RFC1918/ULA is allowed
        ips = validate_url(private_url, allow_private_net=True)
        assert len(ips) == 1

    @pytest.mark.parametrize(
        "public_url",
        [
            "https://93.184.216.34/api/v1/transactions",
            "http://172.15.255.254/public-adjacent-low",
            "http://172.32.0.1/public-adjacent-high",
            "https://[2606:2800:220:1:248:1893:25c8:1946]/v1",
        ],
    )
    def test_allows_public_ips_by_default(self, public_url: str) -> None:
        ips = validate_url(public_url)
        assert len(ips) == 1
        ok, err = is_url_safe(public_url)
        assert ok is True
        assert err is None

    @pytest.mark.parametrize(
        "always_forbidden_url",
        [
            "http://169.254.169.254/latest/meta-data",
            "http://169.254.0.10/link-local",
            "http://[::ffff:169.254.169.254]/latest/meta-data",
            "http://[fe80::1]/link-local",
            "http://[fd00:ec2::254]/latest/meta-data",
            "http://100.100.100.200/latest/meta-data",
            "http://0.0.0.0:8050",
            "file:///etc/passwd",
            "ftp://10.0.0.5/internal.csv",
        ],
    )
    def test_metadata_link_local_and_non_http_still_blocked_when_all_flags_enabled(
        self, always_forbidden_url: str
    ) -> None:
        with pytest.raises(SSRFViolationError):
            validate_url(
                always_forbidden_url,
                allow_private_net=True,
                allow_loopback_for_test=True,
            )

    @pytest.mark.parametrize(
        "loopback_url",
        [
            "http://127.0.0.1:8050/mock-api",
            "http://localhost:9000/webhook",
            "http://[::1]:8080/test",
        ],
    )
    def test_loopback_allowed_only_via_allow_loopback_for_test_or_allow_private_net(self, loopback_url: str) -> None:
        fake_loopback_resolver = lambda host, port: ["127.0.0.1"]  # noqa: E731

        # 1. Both False -> blocked
        with pytest.raises(SSRFViolationError):
            validate_url(
                loopback_url,
                allow_private_net=False,
                allow_loopback_for_test=False,
                resolver=fake_loopback_resolver,
            )

        # 2. allow_loopback_for_test=True, allow_private_net=False -> allowed
        ips_test = validate_url(
            loopback_url,
            allow_private_net=False,
            allow_loopback_for_test=True,
            resolver=fake_loopback_resolver,
        )
        assert len(ips_test) >= 1

        # 3. allow_private_net=True, allow_loopback_for_test=False -> allowed
        ips_priv = validate_url(
            loopback_url,
            allow_private_net=True,
            allow_loopback_for_test=False,
            resolver=fake_loopback_resolver,
        )
        assert len(ips_priv) >= 1

    def test_dns_resolution_blocks_mixed_rebinding_answer(self) -> None:
        def rebind_resolver(host: str, port: int | None) -> list[str]:
            assert host == "rebind.partner.example"
            return ["93.184.216.34", "169.254.169.254"]

        with pytest.raises(SSRFViolationError):
            validate_url(
                "https://rebind.partner.example/v1/data",
                allow_private_net=True,
                resolver=rebind_resolver,
            )

    def test_dns_resolution_allows_clean_public_domain_and_blocks_empty(self) -> None:
        ips = validate_url(
            "https://api.partner.example/v1/data",
            resolver=lambda h, p: ["93.184.216.34", "93.184.216.35"],
        )
        assert ips == ["93.184.216.34", "93.184.216.35"]

        with pytest.raises(SSRFViolationError):
            validate_url("https://dead.partner.example/v1", resolver=lambda h, p: [])

    def test_safe_redirect_handler_blocks_redirect_to_metadata(self) -> None:
        handler = SafeRedirectHandler(allow_private_net=False)
        req = urllib.request.Request("https://93.184.216.34/start")
        with pytest.raises(SSRFViolationError):
            handler.redirect_request(
                req,
                None,  # type: ignore[arg-type]
                302,
                "Found",
                {},  # type: ignore[arg-type]
                "http://169.254.169.254/latest/meta-data/",
            )

    def test_validate_ip_address_rejects_invalid_literal(self) -> None:
        with pytest.raises(SSRFViolationError):
            validate_ip_address("not-an-ip")
        with pytest.raises(SSRFViolationError):
            validate_ip_address("fe80::1%eth0", allow_private_net=True)


# ==============================================================================
# 2. JSONPath Extractor, Field Mapping & Pagination (app/engine/json_extract.py)
# ==============================================================================


class TestJsonExtract:
    def test_extract_from_root_list(self) -> None:
        payload = [{"id": 1, "code": "A"}, {"id": 2, "code": "B"}]
        assert extract_records(payload, "$") == payload
        assert extract_records(payload, None) == payload
        assert extract_records(payload, "") == payload

    def test_extract_nested_dot_path_and_bracket_index(self) -> None:
        payload = {
            "status": "ok",
            "data": {"items": [{"inv": "HD01", "amt": 100}, {"inv": "HD02", "amt": 200}]},
            "results": [
                {"rows": [{"tx": "T1"}, {"tx": "T2"}]},
                {"rows": [{"tx": "T3"}]},
            ],
            "special.key": {"rows": [{"tx": "S1"}]},
        }
        assert extract_records(payload, "$.data.items") == [
            {"inv": "HD01", "amt": 100},
            {"inv": "HD02", "amt": 200},
        ]
        assert extract_records(payload, "data.items") == [
            {"inv": "HD01", "amt": 100},
            {"inv": "HD02", "amt": 200},
        ]
        assert extract_records(payload, "$.results[0].rows") == [{"tx": "T1"}, {"tx": "T2"}]
        assert extract_records(payload, "$.results[1].rows") == [{"tx": "T3"}]
        assert extract_records(payload, "$['special.key'].rows") == [{"tx": "S1"}]
        assert extract_records(payload, "$.results[*].rows") == [
            {"tx": "T1"},
            {"tx": "T2"},
            {"tx": "T3"},
        ]

    def test_extract_empty_list_missing_path_and_max_rows(self) -> None:
        assert extract_records({"data": {"items": []}}, "$.data.items") == []
        assert extract_records({"data": {}}, "$.data.items") == []
        assert extract_records({"results": []}, "$.results[0].rows") == []

        many = [{"n": i} for i in range(10)]
        assert extract_records(many, "$", max_rows=3) == [{"n": 0}, {"n": 1}, {"n": 2}]

    @pytest.mark.parametrize(
        "bad_path",
        [
            "$.results[abc]",
            "$.results[0",
            "$.data..items",
            "$.results[-1].rows",
        ],
    )
    def test_rejects_invalid_json_path_syntax(self, bad_path: str) -> None:
        with pytest.raises(ValueError):
            extract_json_path({"results": [{"rows": []}]}, bad_path)

    def test_rejects_non_list_or_non_dict_elements(self) -> None:
        with pytest.raises(ValueError):
            extract_records({"data": {"items": "not-a-list"}}, "$.data.items")
        with pytest.raises(ValueError):
            extract_records({"data": {"items": [1, 2, 3]}}, "$.data.items")

    def test_parse_json_safe_preserves_decimal_precision(self) -> None:
        raw = '{"items": [{"amount": 1234567890123456.78, "qty": 3}]}'
        parsed = parse_json_safe(raw)
        rows = extract_records(parsed, "$.items")
        assert rows[0]["amount"] == Decimal("1234567890123456.78")
        assert rows[0]["qty"] == 3
        with pytest.raises(ValueError):
            parse_json_safe('{"amount": NaN}')

    def test_apply_field_mapping_nested_keys_and_specs(self) -> None:
        records = [
            {
                "customer": {"code": "  kh001 "},
                "amount": Decimal("150000.50"),
                "lines": [{"sku": "SKU-9"}],
                "flat.key": "FLAT_VAL",
            },
            {
                "customer": {},
                "amount": 0,
                "lines": [],
            },
        ]
        mapping: dict[str, Any] = {
            "CUSTOMER_CODE": {"source": "customer.code", "norm": ["trim", "upper"]},
            "AMOUNT": "amount",
            "FIRST_SKU": {"source": "lines[0].sku", "default": "NONE"},
            "FLAT_COL": "flat.key",
        }
        mapped = apply_field_mapping(records, mapping)
        assert mapped == [
            {
                "CUSTOMER_CODE": "KH001",
                "AMOUNT": Decimal("150000.50"),
                "FIRST_SKU": "SKU-9",
                "FLAT_COL": "FLAT_VAL",
            },
            {
                "CUSTOMER_CODE": None,
                "AMOUNT": 0,
                "FIRST_SKU": "NONE",
                "FLAT_COL": None,
            },
        ]

        # Also support list-of-mapping-dicts format stored by UI tables
        list_mapping: list[dict[str, Any]] = [
            {"source": "customer.code", "target": "CUSTOMER_CODE", "norm": ["trim", "upper"]},
            {"source_path": "amount", "col_name": "AMOUNT"},
        ]
        mapped_from_list = apply_field_mapping(records[:1], list_mapping)
        assert mapped_from_list == [{"CUSTOMER_CODE": "KH001", "AMOUNT": Decimal("150000.50")}]

    def test_apply_field_mapping_rejects_invalid_target_col_name(self) -> None:
        with pytest.raises(ValueError):
            apply_field_mapping([{"a": 1}], {"__BATCH_ID": "a"})
        with pytest.raises(ValueError):
            apply_field_mapping([{"a": 1}], {"customer.code": "a"})

    def test_scalar_coercion_to_string_first_polars_dataframe(self) -> None:
        mapped = [
            {
                "INV_NO": 10045,
                "AMOUNT": Decimal("0.0000005"),
                "IS_PAID": True,
                "NOTE": None,
                "META": {"channel": "POS"},
            },
            {
                "INV_NO": "HD-200",
                "AMOUNT": 42.5,
                "IS_PAID": False,
                "NOTE": "ok",
                "META": ["x", "y"],
            },
        ]
        df = records_to_polars_df(mapped, include_row_no=True)
        assert df.columns == ["INV_NO", "AMOUNT", "IS_PAID", "NOTE", "META", "__row_no"]
        for col in ["INV_NO", "AMOUNT", "IS_PAID", "NOTE", "META"]:
            assert df.schema[col] == pl.String
        assert df.schema["__row_no"] == pl.Int64

        assert df["INV_NO"].to_list() == ["10045", "HD-200"]
        assert df["AMOUNT"].to_list() == ["0.0000005", "42.5"]
        assert df["IS_PAID"].to_list() == ["true", "false"]
        assert df["NOTE"].to_list() == [None, "ok"]
        assert df["META"].to_list() == ['{"channel": "POS"}', '["x", "y"]']
        assert df["__row_no"].to_list() == [1, 2]

        # Empty records with explicit columns preserve String schema
        empty_df = records_to_polars_df([], columns=["INV_NO", "AMOUNT"])
        assert empty_df.height == 0
        assert empty_df.schema == {"INV_NO": pl.String, "AMOUNT": pl.String}

    def test_pagination_page_offset_cursor_and_limits(self) -> None:
        # 1. PAGE mode bounded by max_pages and max_rows
        calls_page: list[dict[str, Any]] = []

        def fetch_page(params: dict[str, Any]) -> dict[str, Any]:
            calls_page.append(dict(params))
            p = params["page"]
            return {"data": [{"id": (p - 1) * 2 + 1}, {"id": (p - 1) * 2 + 2}]}

        res_max_pages = collect_paginated_records(
            fetch_page,
            mode="PAGE",
            records_json_path="$.data",
            page_size=2,
            max_pages=3,
            max_rows=100,
        )
        assert res_max_pages.pages_fetched == 3
        assert res_max_pages.truncated_by_max_pages is True
        assert len(res_max_pages.records) == 6

        res_max_rows = collect_paginated_records(
            fetch_page,
            mode="PAGE",
            records_json_path="$.data",
            page_size=2,
            max_pages=10,
            max_rows=5,
        )
        assert res_max_rows.pages_fetched == 3
        assert res_max_rows.truncated_by_max_rows is True
        assert [r["id"] for r in res_max_rows.records] == [1, 2, 3, 4, 5]

        # 2. OFFSET mode stops naturally on empty page
        dataset = [{"k": i} for i in range(5)]

        def fetch_offset(params: dict[str, Any]) -> dict[str, Any]:
            off = params["offset"]
            lim = params["limit"]
            return {"items": dataset[off : off + lim]}

        res_offset = collect_paginated_records(
            fetch_offset,
            mode="OFFSET",
            records_json_path="$.items",
            page_size=2,
            max_pages=10,
            max_rows=50,
        )
        assert res_offset.records == dataset
        assert res_offset.truncated_by_max_pages is False

        # 3. CURSOR mode + repeated cursor loop guard
        cursor_pages = {
            None: {"rows": [{"id": 1}], "meta": {"next": "c2"}},
            "c2": {"rows": [{"id": 2}], "meta": {"next": None}},
        }
        res_cursor = collect_paginated_records(
            lambda params: cursor_pages[params.get("cursor")],
            mode="CURSOR",
            records_json_path="$.rows",
            next_cursor_json_path="$.meta.next",
            max_pages=5,
            max_rows=50,
        )
        assert res_cursor.records == [{"id": 1}, {"id": 2}]
        assert res_cursor.pages_fetched == 2

        with pytest.raises(ValueError, match="cursor"):
            collect_paginated_records(
                lambda params: {"rows": [{"id": 1}], "meta": {"next": "stuck"}},
                mode="CURSOR",
                records_json_path="$.rows",
                next_cursor_json_path="$.meta.next",
                max_pages=5,
                max_rows=50,
            )

        # 4. PAGE mode with $.pagination.has_next boolean stop condition
        #    (continues when len(batch)=2 < page_size=100 while has_next=True, and stops immediately at has_next=False)
        seen_pnos: list[int] = []

        def fetch_ords_page(params: dict[str, Any]) -> dict[str, Any]:
            pno = int(params["page_number"])
            seen_pnos.append(pno)
            if pno == 1:
                return {
                    "status_code": 200,
                    "data": [{"id": 1}, {"id": 2}],
                    "pagination": {"page_number": 1, "page_size": 2, "total_pages": 2, "has_next": True},
                }
            if pno == 2:
                return {
                    "status_code": 200,
                    "data": [{"id": 3}],
                    "pagination": {"page_number": 2, "page_size": 2, "total_pages": 2, "has_next": False},
                }
            raise AssertionError(f"Must not request page {pno} after has_next=False")

        res_has_next = collect_paginated_records(
            fetch_ords_page,
            mode="PAGE",
            records_json_path="$.data",
            page_param="page_number",
            page_size=100,
            next_cursor_json_path="$.pagination.has_next",
            max_pages=2000,
            max_rows=50_000,
        )
        assert [r["id"] for r in res_has_next.records] == [1, 2, 3]
        assert res_has_next.pages_fetched == 2
        assert res_has_next.total_pages_hint == 2
        assert seen_pnos == [1, 2]
        assert [t["page_label"] for t in res_has_next.page_traces] == ["Trang 1 / 2", "Trang 2 / 2"]
        assert res_has_next.page_traces[0]["stop_reason"] == "has_next=true (tiếp tục)"
        assert res_has_next.page_traces[1]["stop_reason"] == "has_next=false (dừng)"

    def test_duplicate_page_sha256_guard_and_pagination_hints(self) -> None:
        assert extract_pagination_hints({"pagination": {"total_pages": 1301, "total_records": 130050}}) == (
            1301,
            130050,
        )
        assert extract_pagination_hints({"result": {"pageCount": 12, "totalCount": 1150}}) == (12, 1150)
        assert extract_pagination_hints({"totalPages": "5", "total": "480"}) == (5, 480)

        # Buggy upstream server ignores page_number > 2 and repeats page 2 payload forever
        requested_pages: list[int] = []

        def buggy_server(params: dict[str, Any]) -> dict[str, Any]:
            p = int(params["page"])
            requested_pages.append(p)
            if p == 1:
                return {"items": [{"id": "A1"}, {"id": "A2"}], "meta": {"total_pages": 999}}
            # Page 2, 3, ... all return the exact same records
            return {"items": [{"id": "B1"}, {"id": "B2"}], "meta": {"total_pages": 999}}

        res_dup = collect_paginated_records(
            buggy_server,
            mode="PAGE",
            records_json_path="$.items",
            page_size=2,
            max_pages=100_000,
            max_rows=500_000,
        )
        # Must NOT append page 3's duplicate records and must break immediately on page 3!
        assert [r["id"] for r in res_dup.records] == ["A1", "A2", "B1", "B2"]
        assert res_dup.stopped_by_duplicate_page is True
        assert res_dup.pages_fetched == 3
        assert requested_pages == [1, 2, 3]
        assert res_dup.page_traces[-1]["stop_reason"] == "Trùng dữ liệu trang trước (dừng chống lặp)"

        # Same guard in OFFSET mode
        res_off_dup = collect_paginated_records(
            lambda params: {"items": [{"k": 1}, {"k": 2}]},
            mode="OFFSET",
            records_json_path="$.items",
            page_size=2,
            max_pages=50,
        )
        assert res_off_dup.records == [{"k": 1}, {"k": 2}]
        assert res_off_dup.stopped_by_duplicate_page is True
        assert res_off_dup.pages_fetched == 2

    def test_parallel_wave_concurrency_preserves_order_stops_cleanly_and_is_faster(self) -> None:
        import time

        def slow_paged_api(params: dict[str, Any]) -> dict[str, Any]:
            p = int(params["page"])
            time.sleep(0.05)
            # 6 pages total: pages 1..5 have 2 items, page 6 has 1 item and has_next=False
            if p <= 5:
                return {
                    "data": [{"id": (p - 1) * 2 + 1}, {"id": (p - 1) * 2 + 2}],
                    "pagination": {"total_pages": 6, "total_records": 11, "has_next": True},
                }
            if p == 6:
                return {
                    "data": [{"id": 11}],
                    "pagination": {"total_pages": 6, "total_records": 11, "has_next": False},
                }
            return {"data": [], "pagination": {"total_pages": 6, "total_records": 11, "has_next": False}}

        t_seq0 = time.perf_counter()
        res_seq = collect_paginated_records(
            slow_paged_api,
            mode="PAGE",
            records_json_path="$.data",
            page_size=2,
            max_pages=100,
            concurrency=1,
        )
        seq_elapsed = time.perf_counter() - t_seq0

        progress_events: list[tuple[int, int]] = []
        t_par0 = time.perf_counter()
        res_par = collect_paginated_records(
            slow_paged_api,
            mode="PAGE",
            records_json_path="$.data",
            page_size=2,
            max_pages=100,
            concurrency=4,
            on_page_progress=lambda p, r: progress_events.append((p, r)),
        )
        par_elapsed = time.perf_counter() - t_par0

        expected_ids = list(range(1, 12))
        assert [r["id"] for r in res_seq.records] == expected_ids
        assert [r["id"] for r in res_par.records] == expected_ids
        assert res_par.pages_fetched == 6
        assert res_par.total_pages_hint == 6
        assert res_par.total_records_hint == 11
        assert [t["seq_no"] for t in res_par.page_traces] == [1, 2, 3, 4, 5, 6]
        assert res_par.page_traces[-1]["stop_reason"] == "has_next=false (dừng)"
        assert progress_events[-1] == (6, 11)
        # Sequential takes ~6 * 50ms = ~300ms; concurrency=4 takes Page 1 (50ms) + Wave [2..5] (50ms) + Wave [6] (50ms) = ~150ms
        assert par_elapsed < seq_elapsed * 0.85


# ==============================================================================
# 3. Cron Parser (app/engine/cron.py)
# ==============================================================================


class TestCronParser:
    def test_parse_supported_5_field_tokens(self) -> None:
        sched = parse_cron("*/15 8-18/2 1,15 1-6 1-5")
        assert sched.minutes == (0, 15, 30, 45)
        assert sched.hours == (8, 10, 12, 14, 16, 18)
        assert sched.doms == (1, 15)
        assert sched.months == (1, 2, 3, 4, 5, 6)
        assert sched.dows == (1, 2, 3, 4, 5)

        # Both 0 and 7 represent Sunday
        sun_sched = parse_cron("0 9 * * 5-7")
        assert sun_sched.dows == (0, 5, 6)

    def test_next_cron_run_across_hour_day_month_year_and_leap_boundaries(self) -> None:
        # 1. Intra-hour & hour rollover
        assert next_cron_run("*/15 * * * *", datetime(2026, 12, 5, 10, 0, 0)) == datetime(2026, 12, 5, 10, 15, 0)
        assert next_cron_run("*/15 * * * *", datetime(2026, 12, 5, 10, 45, 0)) == datetime(2026, 12, 5, 11, 0, 0)
        # Seconds > 0 still allow the next whole minute
        assert next_cron_run("1 10 * * *", datetime(2026, 12, 5, 10, 0, 45)) == datetime(2026, 12, 5, 10, 1, 0)

        # 2. Day rollover
        assert next_cron_run("30 2 * * *", datetime(2026, 12, 5, 2, 30, 0)) == datetime(2026, 12, 6, 2, 30, 0)

        # 3. Month rollover + skipping 30-day month (April -> May 31)
        assert next_cron_run("15 6 1 * *", datetime(2026, 4, 30, 23, 50, 0)) == datetime(2026, 5, 1, 6, 15, 0)
        assert next_cron_run("0 0 31 * *", datetime(2026, 4, 1, 0, 0, 0)) == datetime(2026, 5, 31, 0, 0, 0)

        # 4. Year rollover
        assert next_cron_run("5 0 1 1 *", datetime(2026, 12, 31, 23, 59, 0)) == datetime(2027, 1, 1, 0, 5, 0)

        # 5. Leap-year Feb 29 boundary (including non-leap century year 2100)
        assert next_cron_run("0 4 29 2 *", datetime(2025, 3, 1, 0, 0, 0)) == datetime(2028, 2, 29, 4, 0, 0)
        assert next_cron_run("0 4 29 2 *", datetime(2096, 3, 1, 0, 0, 0)) == datetime(2104, 2, 29, 4, 0, 0)

        # 6. Weekday (Mon-Fri = 1-5): Friday 2026-12-04 after 08:00 jumps to Monday 2026-12-07 08:00
        assert next_cron_run("0 8 * * 1-5", datetime(2026, 12, 4, 8, 0, 0)) == datetime(2026, 12, 7, 8, 0, 0)
        # Sunday via 0 or 7: Saturday 2026-12-05 -> Sunday 2026-12-06
        assert next_cron_run("0 9 * * 0", datetime(2026, 12, 5, 12, 0, 0)) == datetime(2026, 12, 6, 9, 0, 0)
        assert next_cron_run("0 9 * * 7", datetime(2026, 12, 5, 12, 0, 0)) == datetime(2026, 12, 6, 9, 0, 0)

    def test_timezone_aware_and_utc_naive_helpers(self) -> None:
        # 2026-12-05 16:55 UTC == 2026-12-05 23:55 VN -> next 00:10 VN is 2026-12-06 00:10 VN (17:10 UTC)
        after_utc = datetime(2026, 12, 5, 16, 55, 0, tzinfo=timezone.utc)
        nxt_vn = next_cron_run("10 0 * * *", after_utc)
        assert nxt_vn == datetime(2026, 12, 6, 0, 10, 0, tzinfo=VN_TZ)

        nxt_utc_naive = next_cron_run_utc_naive("10 0 * * *", datetime(2026, 12, 5, 16, 55, 0))
        assert nxt_utc_naive == datetime(2026, 12, 5, 17, 10, 0)
        assert nxt_utc_naive - datetime(2026, 12, 5, 16, 55, 0) == timedelta(minutes=15)

    @pytest.mark.parametrize(
        "bad_cron",
        [
            "",
            "   ",
            "* * * *",  # 4 fields
            "0 * * * * *",  # 6 fields
            "60 * * * *",  # minute > 59
            "-1 * * * *",  # negative
            "* 24 * * *",  # hour > 23
            "* * 0 * *",  # dom < 1
            "* * 32 * *",  # dom > 31
            "* * * 0 *",  # month < 1
            "* * * 13 *",  # month > 12
            "* * * * 8",  # dow > 7
            "*/0 * * * *",  # zero step
            "*/-5 * * * *",  # negative step
            "30-10 * * * *",  # inverted range
            "1,,2 * * * *",  # empty comma item
            "abc * * * *",  # non-numeric
            "1-2-3 * * * *",  # malformed range
            "1/2/3 * * * *",  # malformed step
            "0 0 31 2 *",  # Feb 31 never exists
            "0 0 31 4,6,9,11 *",  # 31st in 30-day months never exists
        ],
    )
    def test_rejects_invalid_cron_syntax(self, bad_cron: str) -> None:
        with pytest.raises(ValueError):
            parse_cron(bad_cron)
        with pytest.raises(ValueError):
            next_cron_run(bad_cron, datetime(2026, 12, 5, 0, 0, 0))


# ==============================================================================
# 4. Cloud UX Engine: cURL Parser, Auto-JSONPath & Schema Inference
# ==============================================================================


class TestCurlParserAndAutoDiscovery:
    def test_parse_oauth2_basic_and_post_curls_for_connector(self) -> None:
        raw_pair = base64.b64encode(b"demo_client_id..:demo_secret_xyz..").decode("ascii")
        oauth_curl = (
            "curl --location 'http://93.184.216.34:8080/ords/demo_ws/oauth/token' \\\n"
            "--header 'Content-Type: application/x-www-form-urlencoded' \\\n"
            f"--header 'Authorization: Basic {raw_pair}' \\\n"
            "--data-urlencode 'grant_type=client_credentials'"
        )
        sug = parse_curl_for_connector(oauth_curl)
        assert sug.auth_type == "OAUTH2_CLIENT_CREDENTIALS"
        assert sug.base_url == "http://93.184.216.34:8080/ords/demo_ws"
        assert sug.auth_token_url == "http://93.184.216.34:8080/ords/demo_ws/oauth/token"
        assert sug.auth_client_id == "demo_client_id.."
        assert sug.secret_value == "demo_secret_xyz.."
        assert sug.oauth_client_auth_method == "BASIC"

        # API Key header + custom default header + --insecure
        apikey_curl = "curl -k 'https://93.184.216.34/v1/items' -H 'X-API-Key: k_test_01' -H 'X-Tenant-Id: VN01'"
        sug_key = parse_curl_for_connector(apikey_curl)
        assert sug_key.auth_type == "API_KEY"
        assert sug_key.auth_location == "HEADER"
        assert sug_key.auth_key_name == "X-API-Key"
        assert sug_key.secret_value == "k_test_01"
        assert sug_key.default_headers == {"X-Tenant-Id": "VN01"}
        assert sug_key.verify_ssl is False

    def test_parse_data_curl_for_flow_matches_connector_and_strips_auth(self) -> None:
        data_curl = (
            "curl --location 'http://93.184.216.34:8080/ords/demo_ws/atc/v1/asset_depr' \\\n"
            "--header 'Content-Type: application/json' \\\n"
            "--header 'Authorization: Bearer temp_short_lived_tok' \\\n"
            '--data \'{"init_data": "Y", "operating_unit": "NDV", "page_number": 1}\''
        )
        connectors = [
            {"id": 7, "code": "DEMO_WS", "base_url": "http://93.184.216.34:8080/ords/demo_ws"},
        ]
        flow_sug = parse_curl_for_flow(data_curl, connectors=connectors)
        assert flow_sug.matched_connector_id == 7
        assert flow_sug.matched_connector_code == "DEMO_WS"
        assert flow_sug.endpoint_path == "/atc/v1/asset_depr"
        assert flow_sug.method == "POST"
        assert flow_sug.detected_page_param == "page_number"
        assert flow_sug.stripped_auth_header is True
        assert "temp_short_lived_tok" not in flow_sug.body_json_text
        assert json.loads(flow_sug.body_json_text)["operating_unit"] == "NDV"

    def test_auto_discover_records_json_path_and_schema_inference(self) -> None:
        p1, r1 = discover_records_json_path(
            {"items": [{"asset_no": "00102", "depr_amt": Decimal("120.50")}], "hasMore": False}
        )
        assert p1 == "$.items" and len(r1) == 1

        p2, r2 = discover_records_json_path({"d": {"results": [{"id": 1}]}})
        assert p2 == "$.d.results" and r2 == [{"id": 1}]

        assert extract_records({"value": [{"code": "A"}]}, "AUTO") == [{"code": "A"}]

        sample = [
            {
                "assetNumber": "001020",
                "operating_unit": "NDV",
                "deprn_amount": Decimal("15400.25"),
                "trans_date": "2026-11-30",
                "updated_at": "2026-11-30T08:15:00Z",
            }
        ]
        cols, fmap = infer_dataset_schema_from_records(sample)
        col_by_name = {c["col_name"]: c["data_type"] for c in cols}
        assert col_by_name == {
            "ASSET_NUMBER": "STRING",
            "OPERATING_UNIT": "STRING",
            "DEPRN_AMOUNT": "NUMBER",
            "TRANS_DATE": "DATE",
            "UPDATED_AT": "DATETIME",
        }
        # Only camelCase key needed explicit mapping; snake_case matches case-insensitively
        assert fmap == [{"source": "assetNumber", "target": "ASSET_NUMBER"}]

    def test_parse_session_token_login_curl_and_discover_token(self) -> None:
        abp_curl = (
            "curl --location 'https://93.184.216.34/api/TokenAuth/Authenticate' \\\n"
            "--header 'Abp.TenantId: 2' \\\n"
            "--header 'Content-Type: application/json' \\\n"
            '--data-raw \'{\n  "userNameOrEmailAddress": "demo_admin",\n  "password": "synthetic_test_pw_123"\n}\''
        )
        sug = parse_curl_for_connector(abp_curl)
        assert sug.auth_type == "SESSION_TOKEN"
        assert sug.base_url == "https://93.184.216.34"
        assert sug.login_url == "https://93.184.216.34/api/TokenAuth/Authenticate"
        assert sug.login_method == "POST"
        assert sug.login_content_type == "JSON"
        assert sug.token_extract_path == "AUTO"
        assert sug.token_prefix == "Bearer "
        assert sug.default_headers == {"Abp.TenantId": "2"}
        assert json.loads(sug.login_body)["userNameOrEmailAddress"] == "demo_admin"

        fake_jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
        abp_resp = {
            "result": {
                "accessToken": fake_jwt,
                "encryptedAccessToken": "enc_blob_9876543210",
                "expireInSeconds": 86400,
                "userId": 42,
            },
            "success": True,
            "__abp": True,
        }
        tok_path, tok, cands = discover_session_token(abp_resp, {}, "AUTO")
        assert tok == fake_jwt
        assert tok_path == "$.result.accessToken"
        assert cands[0]["path"] == "$.result.accessToken"

        # Explicit custom path & response header extraction
        p_custom, tok_custom, _ = discover_session_token(
            {"envelope": {"sid_value": "custom_sid_token_abcdef123456"}},
            {},
            "$.envelope.sid_value",
        )
        assert tok_custom == "custom_sid_token_abcdef123456"
        assert p_custom == "$.envelope.sid_value"

        p_hdr, tok_hdr, _ = discover_session_token(
            {"ok": True},
            {"x-subject-token": "hdr_token_xyz_987654321"},
            "header:X-Subject-Token",
        )
        assert tok_hdr == "hdr_token_xyz_987654321"
        assert p_hdr.lower() == "header:x-subject-token"

        masked = mask_secrets_in_json_preview(abp_resp, extracted_token=fake_jwt)
        masked_txt = json.dumps(masked)
        assert fake_jwt not in masked_txt
        assert masked["result"]["expireInSeconds"] == 86400
        assert "..." in masked["result"]["accessToken"]
