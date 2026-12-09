from __future__ import annotations

import json
import math
from typing import Any

import pytest

from app.core.audit import SENSITIVE_AUDIT_TOKENS
from app.engine.webhook_events import DOMAIN_EVENT_TYPES
from app.engine.webhook_payload import (
    DEFAULT_CUSTOM_PAYLOAD_TEMPLATE,
    MAX_PAYLOAD_TEMPLATE_CHARS,
    build_sample_preview_envelope,
    transform_outbound_payload,
    validate_payload_template,
)
from app.engine.webhook_payload_mapper import (
    MAPPER_PRESET_KEYS,
    MAX_MAPPER_TREE_DEPTH,
    MAX_MAPPER_TREE_NODES,
    build_mapper_preset_template,
    compile_mapper_tree_to_template,
    extract_source_field_tree,
    get_mapper_presets,
    import_partner_sample_json,
    parse_template_to_mapper_tree,
)


def _flatten_source_nodes(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    flat: list[dict[str, Any]] = []
    for node in nodes:
        flat.append(node)
        children = node.get("children") or []
        if children:
            flat.extend(_flatten_source_nodes(children))
    return flat


class TestExtractSourceFieldTree:
    @pytest.mark.parametrize(
        "event_type",
        [
            "INGEST_COMPLETED",
            "REPORT_EXPORT_READY",
            "RECON_RUN_COMPLETED",
            "BATCH_RUN_COMPLETED",
            "AUDIT.USER.CREATE_USER",
            "AUDIT.*",
        ],
    )
    def test_extracts_valid_source_tree_for_domain_and_audit_events(self, event_type: str) -> None:
        envelope = build_sample_preview_envelope(event_type)
        tree = extract_source_field_tree(envelope)
        flat = _flatten_source_nodes(tree)
        by_path = {item["path"]: item for item in flat}

        assert "event_type" in by_path
        assert by_path["event_type"]["value_type"] == "string"
        assert by_path["event_type"]["token_string"] == "{{event_type}}"
        assert by_path["event_type"]["token_raw"] == "{{event_type | null}}"
        assert by_path["event_type"]["default_fallback"] == ""

        assert "data" in by_path
        assert by_path["data"]["value_type"] == "object"
        assert by_path["data"]["token_string"] == "{{data}}"
        assert by_path["data"]["token_raw"] == "{{data}}"
        assert by_path["data"]["default_fallback"] is None
        assert len(by_path["data"]["children"]) > 0

        if event_type == "INGEST_COMPLETED":
            assert by_path["data.inserted_rows"]["value_type"] == "number"
            assert by_path["data.inserted_rows"]["token_raw"] == "{{data.inserted_rows | 0}}"
            assert by_path["data.inserted_rows"]["default_fallback"] == 0
            assert by_path["data.range_from"]["value_type"] == "null"
            assert by_path["data.range_from"]["token_raw"] == "{{data.range_from | null}}"
            assert by_path["data.range_from"]["default_fallback"] is None
        elif event_type == "REPORT_EXPORT_READY":
            assert by_path["data.download_path"]["value_type"] == "string"
            assert envelope["data"]["download_path"].startswith(("http://", "https://"))
            assert envelope["data"]["download_path"].endswith("/download/report-export/88")
            assert by_path["data.download_path"]["sample_preview"].startswith(("http://", "https://"))
        elif event_type.startswith("AUDIT."):
            assert "data.new_data" in by_path
            assert by_path["data.new_data"]["value_type"] == "object"
            assert by_path["data.new_data"]["token_raw"] == "{{data.new_data | null}}"
            assert len(by_path["data.new_data"]["children"]) > 0

    def test_types_and_truncation_and_sensitive_filtering(self) -> None:
        long_text = "A" * 120
        envelope: dict[str, Any] = {
            "event_type": "CUSTOM_TEST",
            "is_ok": True,
            "count": 42,
            "ratio": 3.14,
            "empty_val": None,
            "tags": ["a", "b"],
            "long_desc": long_text,
            "_internal": "hidden_value_internal",
            "password": "super_secret_password_1",
            "data": {
                "safe_field": "visible",
                "_private_meta": "hidden_meta",
                "user_password_hash": "hash_val",
                "client_secret": "sec_val",
                "access_token": "tok_val",
                "cred_enc": "enc_val",
                "api_key": "key_val",
                "private_key_pem": "pem_val",
                "authorization_header": "Bearer xyz",
                "session_cookie": "cookie_val",
                "nested": {
                    "ok_flag": False,
                    "secret_nested": "must_not_appear",
                },
            },
        }

        tree = extract_source_field_tree(envelope)
        flat = _flatten_source_nodes(tree)
        by_path = {item["path"]: item for item in flat}

        # Verify types & tokens
        assert by_path["is_ok"]["value_type"] == "boolean"
        assert by_path["is_ok"]["token_raw"] == "{{is_ok | false}}"
        assert by_path["is_ok"]["default_fallback"] is False

        assert by_path["count"]["value_type"] == "number"
        assert by_path["count"]["token_raw"] == "{{count | 0}}"
        assert by_path["count"]["default_fallback"] == 0

        assert by_path["ratio"]["value_type"] == "number"
        assert by_path["ratio"]["token_raw"] == "{{ratio | 0}}"

        assert by_path["empty_val"]["value_type"] == "null"
        assert by_path["empty_val"]["token_raw"] == "{{empty_val | null}}"
        assert by_path["empty_val"]["default_fallback"] is None

        assert by_path["tags"]["value_type"] == "array"
        assert by_path["tags"]["token_raw"] == "{{tags | null}}"
        assert by_path["tags"]["default_fallback"] is None
        assert by_path["tags"]["children"] == []

        assert len(by_path["long_desc"]["sample_preview"]) <= 80
        assert by_path["data.nested.ok_flag"]["value_type"] == "boolean"
        assert by_path["data.nested.ok_flag"]["token_raw"] == "{{data.nested.ok_flag | false}}"

        # Verify NO private or sensitive keys remain anywhere in tree
        for item in flat:
            key_lower = item["key"].lower()
            assert not item["key"].startswith("_")
            for tok in SENSITIVE_AUDIT_TOKENS:
                assert tok not in key_lower, f"Sensitive key leaked: {item['path']}"
            # Ensure secret values never leak via parent object sample_preview
            for secret_val in (
                "hidden_value_internal",
                "super_secret_password_1",
                "hash_val",
                "sec_val",
                "tok_val",
                "enc_val",
                "key_val",
                "pem_val",
                "Bearer xyz",
                "cookie_val",
                "must_not_appear",
            ):
                assert secret_val not in item["sample_preview"]


class TestRoundTripParseAndCompile:
    def test_round_trip_complex_mixed_types_and_special_chars(self) -> None:
        envelope = build_sample_preview_envelope("INGEST_COMPLETED")
        original_template = (
            "{\n"
            '  "z_title": "[{{event_type}}] {{data.dataset_code | \'-\'}} — {{data.inserted_rows | 0}} dòng",\n'
            '  "a_special": "Chứa \\"ngoặc kép\\", xuống dòng\\nvà <script>alert(1)</script> và \\\\backslash",\n'
            '  "m_raw_int": {{data.inserted_rows | 0}},\n'
            '  "b_raw_missing_default": {{data.not_exist_field | "MAC_DINH"}},\n'
            '  "c_raw_missing_null": {{data.not_exist_null | null}},\n'
            '  "d_raw_no_fallback": {{data}},\n'
            '  "e_static_num": 12.5,\n'
            '  "f_static_int": 99,\n'
            '  "g_static_bool_true": true,\n'
            '  "h_static_bool_false": false,\n'
            '  "i_static_null": null,\n'
            '  "j_empty_obj": {},\n'
            '  "k_empty_arr": [],\n'
            '  "l_nested": [\n'
            '    {"step": 1, "ok": true, "msg": "{{data.write_mode}}"},\n'
            '    {{data.batch_id | 0}}\n'
            "  ]\n"
            "}"
        )

        tree = parse_template_to_mapper_tree(original_template)
        # Preserve exact key order (API-001)
        keys = [child["key"] for child in tree["children"]]
        assert keys == [
            "z_title",
            "a_special",
            "m_raw_int",
            "b_raw_missing_default",
            "c_raw_missing_null",
            "d_raw_no_fallback",
            "e_static_num",
            "f_static_int",
            "g_static_bool_true",
            "h_static_bool_false",
            "i_static_null",
            "j_empty_obj",
            "k_empty_arr",
            "l_nested",
        ]

        # Check bool is NOT confused with number
        child_map = {child["key"]: child["node"] for child in tree["children"]}
        assert child_map["g_static_bool_true"] == {"type": "boolean", "value": True}
        assert child_map["h_static_bool_false"] == {"type": "boolean", "value": False}
        assert child_map["f_static_int"] == {"type": "number", "value": 99}
        assert child_map["i_static_null"] == {"type": "null", "value": None}
        assert child_map["m_raw_int"] == {
            "type": "raw_expr",
            "var_path": "data.inserted_rows",
            "has_fallback": True,
            "fallback": 0,
        }
        assert child_map["d_raw_no_fallback"] == {
            "type": "raw_expr",
            "var_path": "data",
            "has_fallback": False,
            "fallback": None,
        }

        compiled = compile_mapper_tree_to_template(tree)
        validate_payload_template(compiled)

        # Output of runtime engine must match 100%
        expected_out = transform_outbound_payload(
            envelope, payload_mode="CUSTOM_JSON", payload_template=original_template
        )
        actual_out = transform_outbound_payload(
            envelope, payload_mode="CUSTOM_JSON", payload_template=compiled
        )
        assert actual_out == expected_out
        assert list(actual_out.keys()) == keys
        assert isinstance(actual_out["m_raw_int"], int) and actual_out["m_raw_int"] == 200
        assert actual_out["b_raw_missing_default"] == "MAC_DINH"
        assert actual_out["c_raw_missing_null"] is None
        assert actual_out["d_raw_no_fallback"] == envelope["data"]

    def test_round_trip_root_array_and_root_raw_expr(self) -> None:
        envelope = build_sample_preview_envelope("REPORT_EXPORT_READY")

        arr_tpl = '[{"event": "{{event_type}}"}, {{data.row_count | 0}}]'
        arr_tree = parse_template_to_mapper_tree(arr_tpl)
        assert arr_tree["type"] == "array"
        arr_compiled = compile_mapper_tree_to_template(arr_tree)
        assert transform_outbound_payload(
            envelope, payload_mode="CUSTOM_JSON", payload_template=arr_compiled
        ) == [{"event": "REPORT_EXPORT_READY"}, 4820]

        raw_tpl = "{{data}}"
        raw_tree = parse_template_to_mapper_tree(raw_tpl)
        assert raw_tree["type"] == "raw_expr"
        raw_compiled = compile_mapper_tree_to_template(raw_tree)
        assert raw_compiled == "{{data}}"
        assert (
            transform_outbound_payload(
                envelope, payload_mode="CUSTOM_JSON", payload_template=raw_compiled
            )
            == envelope["data"]
        )

    def test_compile_prevents_json_injection_in_string_and_raw_fallback(self) -> None:
        envelope = build_sample_preview_envelope("INGEST_COMPLETED")
        tree = {
            "type": "object",
            "children": [
                {
                    "key": 'weird "key"\nline',
                    "node": {
                        "type": "string",
                        "value": 'Val "quoted"\n<script>alert(1)</script> {{event_type}}',
                    },
                },
                {
                    "key": "fb_braces",
                    "node": {
                        "type": "raw_expr",
                        "var_path": "data.missing_key",
                        "has_fallback": True,
                        "fallback": "safe}}text",
                    },
                },
            ],
        }
        compiled = compile_mapper_tree_to_template(tree)
        validate_payload_template(compiled)
        out = transform_outbound_payload(
            envelope, payload_mode="CUSTOM_JSON", payload_template=compiled
        )
        assert out['weird "key"\nline'] == 'Val "quoted"\n<script>alert(1)</script> INGEST_COMPLETED'
        assert out["fb_braces"] == "safe}}text"

    def test_round_trip_default_template_and_dict_fallback(self) -> None:
        envelope = build_sample_preview_envelope("INGEST_COMPLETED")
        tree = parse_template_to_mapper_tree(DEFAULT_CUSTOM_PAYLOAD_TEMPLATE)
        compiled = compile_mapper_tree_to_template(tree)
        assert transform_outbound_payload(
            envelope, payload_mode="CUSTOM_JSON", payload_template=compiled
        ) == transform_outbound_payload(
            envelope, payload_mode="CUSTOM_JSON", payload_template=DEFAULT_CUSTOM_PAYLOAD_TEMPLATE
        )

        # Dict fallback ending with '}' must not collide with closing '}}'
        dict_fb_tree = {
            "type": "object",
            "children": [
                {
                    "key": "extra",
                    "node": {
                        "type": "raw_expr",
                        "var_path": "data.missing_obj",
                        "has_fallback": True,
                        "fallback": {"k": 1},
                    },
                }
            ],
        }
        dict_fb_tpl = compile_mapper_tree_to_template(dict_fb_tree)
        reparsed = parse_template_to_mapper_tree(dict_fb_tpl)
        assert reparsed == dict_fb_tree
        assert transform_outbound_payload(
            envelope, payload_mode="CUSTOM_JSON", payload_template=dict_fb_tpl
        ) == {"extra": {"k": 1}}

    def test_compile_rejects_invalid_trees(self) -> None:
        # Scalar root rejected
        with pytest.raises(ValueError):
            compile_mapper_tree_to_template({"type": "string", "value": "hello"})

        # Empty object key rejected
        with pytest.raises(ValueError, match="Tên khóa JSON"):
            compile_mapper_tree_to_template(
                {"type": "object", "children": [{"key": "", "node": {"type": "string", "value": "x"}}]}
            )

        # Private underscore segment in raw_expr rejected
        with pytest.raises(ValueError):
            compile_mapper_tree_to_template(
                {
                    "type": "object",
                    "children": [
                        {
                            "key": "bad",
                            "node": {
                                "type": "raw_expr",
                                "var_path": "data._secret",
                                "has_fallback": False,
                                "fallback": None,
                            },
                        }
                    ],
                }
            )

        # Bool in number node rejected
        with pytest.raises(ValueError):
            compile_mapper_tree_to_template(
                {"type": "object", "children": [{"key": "n", "node": {"type": "number", "value": True}}]}
            )

        # NaN / Inf in number node rejected
        with pytest.raises(ValueError):
            compile_mapper_tree_to_template(
                {"type": "object", "children": [{"key": "n", "node": {"type": "number", "value": math.nan}}]}
            )
        with pytest.raises(ValueError):
            compile_mapper_tree_to_template(
                {"type": "object", "children": [{"key": "n", "node": {"type": "number", "value": math.inf}}]}
            )

    def test_compile_rejects_duplicate_object_keys(self) -> None:
        # Duplicate keys at root object -> raises ValueError mentioning the duplicate key
        dup_root_tree = {
            "type": "object",
            "children": [
                {"key": "status", "node": {"type": "string", "value": "OK"}},
                {"key": "count", "node": {"type": "number", "value": 1}},
                {"key": "status", "node": {"type": "string", "value": "FAIL"}},
            ],
        }
        with pytest.raises(ValueError, match="status"):
            compile_mapper_tree_to_template(dup_root_tree)

        # Duplicate keys inside nested object -> raises ValueError mentioning the duplicate key
        dup_nested_tree = {
            "type": "object",
            "children": [
                {
                    "key": "meta",
                    "node": {
                        "type": "object",
                        "children": [
                            {"key": "code", "node": {"type": "string", "value": "A"}},
                            {"key": "code", "node": {"type": "string", "value": "B"}},
                        ],
                    },
                }
            ],
        }
        with pytest.raises(ValueError, match="code"):
            compile_mapper_tree_to_template(dup_nested_tree)

        # Same key in separate sibling objects is valid
        sibling_tree = {
            "type": "object",
            "children": [
                {"key": "a", "node": {"type": "object", "children": [{"key": "id", "node": {"type": "number", "value": 1}}]}},
                {"key": "b", "node": {"type": "object", "children": [{"key": "id", "node": {"type": "number", "value": 2}}]}},
            ],
        }
        assert json.loads(compile_mapper_tree_to_template(sibling_tree)) == {"a": {"id": 1}, "b": {"id": 2}}

    @pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
    def test_non_finite_json_constants_rejected_and_fallback_treated_as_string(self, token: str) -> None:
        envelope = build_sample_preview_envelope("INGEST_COMPLETED")

        # Raw non-finite JSON literal in template must be rejected
        bad_tpl = f'{{"x": {token}}}'
        with pytest.raises(ValueError, match=token):
            validate_payload_template(bad_tpl)
        with pytest.raises(ValueError, match=token):
            parse_template_to_mapper_tree(bad_tpl)
        with pytest.raises(ValueError, match=token):
            transform_outbound_payload(envelope, payload_mode="CUSTOM_JSON", payload_template=bad_tpl)

        # Non-finite token as raw_expr fallback falls back to valid JSON string (matching JS JSON.parse)
        fb_tpl = f'{{"x": {{{{data.missing | {token}}}}}}}'
        tree = parse_template_to_mapper_tree(fb_tpl)
        raw_node = tree["children"][0]["node"]
        assert raw_node == {
            "type": "raw_expr",
            "var_path": "data.missing",
            "has_fallback": True,
            "fallback": token,
        }
        assert isinstance(raw_node["fallback"], str)

        compiled = compile_mapper_tree_to_template(tree)
        assert parse_template_to_mapper_tree(compiled) == tree

        out_orig = transform_outbound_payload(envelope, payload_mode="CUSTOM_JSON", payload_template=fb_tpl)
        out_compiled = transform_outbound_payload(envelope, payload_mode="CUSTOM_JSON", payload_template=compiled)
        assert out_orig == {"x": token}
        assert out_compiled == {"x": token}
        # Must serialize cleanly with allow_nan=False
        assert json.loads(json.dumps(out_compiled, allow_nan=False)) == {"x": token}

    def test_depth_and_node_count_limits_enforced(self) -> None:
        # Deeply nested JSON > MAX_MAPPER_TREE_DEPTH
        deep: dict[str, Any] = {"leaf": "ok"}
        for _ in range(MAX_MAPPER_TREE_DEPTH + 1):
            deep = {"n": deep}
        deep_json = json.dumps(deep)

        with pytest.raises(ValueError, match="độ sâu"):
            parse_template_to_mapper_tree(deep_json)

        # Too many nodes > MAX_MAPPER_TREE_NODES
        wide_arr = json.dumps(list(range(MAX_MAPPER_TREE_NODES + 5)))
        with pytest.raises(ValueError, match="số lượng nút"):
            parse_template_to_mapper_tree(wide_arr)

        # Also enforce on compile_mapper_tree_to_template directly
        deep_tree: dict[str, Any] = {"type": "string", "value": "ok"}
        for _ in range(MAX_MAPPER_TREE_DEPTH + 2):
            deep_tree = {"type": "object", "children": [{"key": "n", "node": deep_tree}]}
        with pytest.raises(ValueError, match="độ sâu"):
            compile_mapper_tree_to_template(deep_tree)

        wide_tree = {
            "type": "array",
            "items": [{"type": "number", "value": i} for i in range(MAX_MAPPER_TREE_NODES + 5)],
        }
        with pytest.raises(ValueError, match="số lượng nút"):
            compile_mapper_tree_to_template(wide_tree)


class TestImportPartnerSampleJson:
    def test_imports_valid_object_and_array_preserving_order(self) -> None:
        sample = json.dumps(
            {
                "channel": "ops-alerts",
                "priority": 1,
                "active": True,
                "meta": None,
                "items": [{"code": "A1", "amount": 100.5}],
            },
            ensure_ascii=False,
        )
        tree, canonical = import_partner_sample_json(sample)
        assert tree["type"] == "object"
        assert [c["key"] for c in tree["children"]] == ["channel", "priority", "active", "meta", "items"]
        assert json.loads(canonical) == json.loads(sample)

        arr_tree, arr_canonical = import_partner_sample_json('[{"id": 1}, {"id": 2}]')
        assert arr_tree["type"] == "array"
        assert json.loads(arr_canonical) == [{"id": 1}, {"id": 2}]

    @pytest.mark.parametrize(
        "bad_input",
        [
            "",
            "   ",
            "{invalid json",
            '"just a string"',
            "12345",
            "true",
            "null",
            '{"val": NaN}',
            '{"val": Infinity}',
        ],
    )
    def test_rejects_invalid_or_scalar_partner_json(self, bad_input: str) -> None:
        with pytest.raises(ValueError):
            import_partner_sample_json(bad_input)

    def test_rejects_oversized_deep_or_too_many_nodes_partner_json(self) -> None:
        huge = '{"x": "' + ("a" * (MAX_PAYLOAD_TEMPLATE_CHARS + 50)) + '"}'
        with pytest.raises(ValueError):
            import_partner_sample_json(huge)

        deep: dict[str, Any] = {"leaf": 1}
        for _ in range(MAX_MAPPER_TREE_DEPTH + 1):
            deep = {"n": deep}
        with pytest.raises(ValueError, match="độ sâu"):
            import_partner_sample_json(json.dumps(deep))

        wide = json.dumps(list(range(MAX_MAPPER_TREE_NODES + 2)))
        with pytest.raises(ValueError, match="số lượng nút"):
            import_partner_sample_json(wide)


class TestMapperPresets:
    @pytest.mark.parametrize("preset_key", MAPPER_PRESET_KEYS)
    @pytest.mark.parametrize(
        "event_type",
        [*DOMAIN_EVENT_TYPES, "AUDIT.USER.CREATE_USER", "AUDIT.*"],
    )
    def test_all_presets_valid_and_renderable_for_all_events(
        self, preset_key: str, event_type: str
    ) -> None:
        tpl = build_mapper_preset_template(preset_key, event_type)
        assert "!" not in tpl

        validate_payload_template(tpl)
        tree = parse_template_to_mapper_tree(tpl)
        recompiled = compile_mapper_tree_to_template(tree)

        envelope = build_sample_preview_envelope(event_type)
        rendered_orig = transform_outbound_payload(
            envelope, payload_mode="CUSTOM_JSON", payload_template=tpl
        )
        rendered_recompiled = transform_outbound_payload(
            envelope, payload_mode="CUSTOM_JSON", payload_template=recompiled
        )
        assert rendered_orig == rendered_recompiled
        assert "!" not in json.dumps(rendered_orig, ensure_ascii=False)

        if preset_key == "TEAMS_ADAPTIVE_CARD":
            assert rendered_orig["type"] == "message"
            attachments = rendered_orig["attachments"]
            assert isinstance(attachments, list) and len(attachments) == 1
            card = attachments[0]["content"]
            assert card["type"] == "AdaptiveCard"
            assert card["version"] == "1.4"
            body_types = [blk["type"] for blk in card["body"]]
            assert "TextBlock" in body_types
            assert "FactSet" in body_types
        elif preset_key == "SLACK_BLOCK_KIT":
            assert isinstance(rendered_orig["text"], str) and rendered_orig["text"]
            block_types = [blk["type"] for blk in rendered_orig["blocks"]]
            assert "header" in block_types
            assert "section" in block_types
            assert "context" in block_types
        elif preset_key == "ERP_FLAT_JSON":
            assert rendered_orig["source"] == "ReconHub"
            assert rendered_orig["event"] == envelope["event_type"]
            assert rendered_orig["timestamp"] == envelope["emitted_at"]
            assert rendered_orig["payload"] == envelope["data"]

    def test_get_mapper_presets_structure_and_invalid_key(self) -> None:
        presets = get_mapper_presets("REPORT_EXPORT_READY")
        assert [p["key"] for p in presets] == list(MAPPER_PRESET_KEYS)
        for p in presets:
            assert p["label"] and "!" not in p["label"]
            assert p["description"] and "!" not in p["description"]
            assert isinstance(p["template"], str)
            assert isinstance(p["tree"], dict)
            assert compile_mapper_tree_to_template(p["tree"]) == p["template"]

        with pytest.raises(ValueError):
            build_mapper_preset_template("UNKNOWN_PRESET", "INGEST_COMPLETED")
