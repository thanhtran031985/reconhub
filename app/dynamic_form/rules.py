"""Rules Engine JSON DSL cho Dynamic Form (Task 115)."""

from __future__ import annotations

from typing import Any

from app.dynamic_form.models import FieldMeta

VALID_OPS = ("eq", "neq", "in", "empty", "not_empty")
MAX_RULE_DEPTH = 10


def _is_empty(val: Any) -> bool:
    return val is None or val == "" or val == [] or val is False


def _norm_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, list):
        return ",".join(str(x) for x in val)
    return str(val)


def extract_rule_dependencies(rule: dict[str, Any] | None) -> set[str]:
    """Trích xuất tập mã field được tham chiếu trong một rule JSON."""
    if not isinstance(rule, dict):
        return set()
    deps: set[str] = set()
    if "field" in rule and isinstance(rule["field"], str):
        deps.add(rule["field"])
    for key in ("and", "or"):
        children = rule.get(key)
        if isinstance(children, list):
            for child in children:
                deps |= extract_rule_dependencies(child)
    return deps


def eval_rule(rule: dict[str, Any] | None, values: dict[str, Any], _depth: int = 0) -> bool:
    """Đánh giá một rule JSON DSL trên dict values."""
    if not rule:
        return True
    if _depth > MAX_RULE_DEPTH:
        return False
    if "and" in rule and isinstance(rule["and"], list):
        return all(eval_rule(sub, values, _depth + 1) for sub in rule["and"])
    if "or" in rule and isinstance(rule["or"], list):
        return any(eval_rule(sub, values, _depth + 1) for sub in rule["or"])

    field_code = rule.get("field")
    op = rule.get("op")
    if not isinstance(field_code, str) or op not in VALID_OPS:
        return True

    raw = values.get(field_code)
    if op == "empty":
        return _is_empty(raw)
    if op == "not_empty":
        return not _is_empty(raw)

    actual = _norm_str(raw)
    expected_raw = rule.get("value")
    if op == "eq":
        return actual == _norm_str(expected_raw)
    if op == "neq":
        return actual != _norm_str(expected_raw)
    if op == "in":
        if isinstance(expected_raw, list):
            choices = [_norm_str(x).strip() for x in expected_raw]
        else:
            choices = [part.strip() for part in _norm_str(expected_raw).split(",") if part.strip()]
        return actual in choices
    return True


def evaluate_visibility_map(fields: list[FieldMeta], values: dict[str, Any]) -> dict[str, bool]:
    """Đánh giá trạng thái hiển thị cho toàn bộ field (ẩn lan truyền theo phụ thuộc, tối đa 10 cấp)."""
    by_code = {f.field_code: f for f in fields if f.status == "ACTIVE"}
    memo: dict[str, bool] = {}

    def _is_visible(code: str, stack: set[str], depth: int) -> bool:
        if code in memo:
            return memo[code]
        if code in stack or depth > MAX_RULE_DEPTH:
            return False
        f = by_code.get(code)
        if f is None:
            return False
        if not f.visible_when:
            memo[code] = True
            return True
        deps = extract_rule_dependencies(f.visible_when)
        next_stack = stack | {code}
        for dep in deps:
            if dep in by_code and not _is_visible(dep, next_stack, depth + 1):
                memo[code] = False
                return False
        res = eval_rule(f.visible_when, values)
        memo[code] = res
        return res

    return {code: _is_visible(code, set(), 0) for code in by_code}


def evaluate_readonly_map(
    fields: list[FieldMeta],
    values: dict[str, Any],
    mode: str = "new",
) -> dict[str, bool]:
    """Đánh giá trạng thái chỉ đọc cho từng field."""
    out: dict[str, bool] = {}
    for f in fields:
        if f.status != "ACTIVE":
            continue
        is_ro = bool(f.readonly) or (mode == "edit" and bool(f.immutable_on_edit))
        if not is_ro and f.readonly_when:
            is_ro = eval_rule(f.readonly_when, values)
        out[f.field_code] = is_ro
    return out


def detect_rule_cycles(fields: list[FieldMeta]) -> list[str]:
    """Phát hiện vòng lặp phụ thuộc trong visible_when / readonly_when."""
    graph: dict[str, set[str]] = {}
    for f in fields:
        deps = extract_rule_dependencies(f.visible_when) | extract_rule_dependencies(f.readonly_when)
        graph[f.field_code] = deps

    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    cyclic: set[str] = set()

    def _dfs(node: str) -> bool:
        st = state.get(node, 0)
        if st == 1:
            cyclic.add(node)
            return True
        if st == 2:
            return False
        state[node] = 1
        for dep in graph.get(node, set()):
            if dep in graph and _dfs(dep):
                cyclic.add(node)
        state[node] = 2
        return False

    for code in graph:
        if state.get(code, 0) == 0:
            _dfs(code)
    return sorted(cyclic)
