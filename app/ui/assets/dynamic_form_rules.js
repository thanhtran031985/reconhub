/* Dynamic Form Rules Engine (clientside — đồng bộ với app/dynamic_form/rules.py) */
(function () {
  const MAX_DEPTH = 10;

  function isEmpty(val) {
    return val === null || val === undefined || val === "" || val === false || (Array.isArray(val) && val.length === 0);
  }

  function normStr(val) {
    if (val === null || val === undefined) return "";
    if (typeof val === "boolean") return val ? "true" : "false";
    if (Array.isArray(val)) return val.map(String).join(",");
    return String(val);
  }

  function extractDeps(rule) {
    const deps = new Set();
    if (!rule || typeof rule !== "object") return deps;
    if (typeof rule.field === "string") deps.add(rule.field);
    for (const k of ["and", "or"]) {
      if (Array.isArray(rule[k])) {
        for (const child of rule[k]) {
          for (const d of extractDeps(child)) deps.add(d);
        }
      }
    }
    return deps;
  }

  function evalRule(rule, values, depth) {
    const d = depth || 0;
    if (!rule) return true;
    if (d > MAX_DEPTH) return false;
    if (Array.isArray(rule.and)) {
      return rule.and.every((sub) => evalRule(sub, values, d + 1));
    }
    if (Array.isArray(rule.or)) {
      return rule.or.some((sub) => evalRule(sub, values, d + 1));
    }
    const field = rule.field;
    const op = rule.op;
    if (typeof field !== "string" || !["eq", "neq", "in", "empty", "not_empty"].includes(op)) {
      return true;
    }
    const raw = values ? values[field] : undefined;
    if (op === "empty") return isEmpty(raw);
    if (op === "not_empty") return !isEmpty(raw);

    const actual = normStr(raw);
    const exp = rule.value;
    if (op === "eq") return actual === normStr(exp);
    if (op === "neq") return actual !== normStr(exp);
    if (op === "in") {
      const choices = Array.isArray(exp)
        ? exp.map((x) => normStr(x).trim())
        : normStr(exp)
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean);
      return choices.includes(actual);
    }
    return true;
  }

  function evaluateVisibilityMap(fieldsMeta, values) {
    const byCode = {};
    for (const f of fieldsMeta || []) {
      if (f && f.status === "ACTIVE") byCode[f.field_code] = f;
    }
    const memo = {};
    function isVis(code, stack, depth) {
      if (Object.prototype.hasOwnProperty.call(memo, code)) return memo[code];
      if (stack.has(code) || depth > MAX_DEPTH) return false;
      const f = byCode[code];
      if (!f) return false;
      if (!f.visible_when) {
        memo[code] = true;
        return true;
      }
      const nextStack = new Set(stack);
      nextStack.add(code);
      for (const dep of extractDeps(f.visible_when)) {
        if (byCode[dep] && !isVis(dep, nextStack, depth + 1)) {
          memo[code] = false;
          return false;
        }
      }
      const res = evalRule(f.visible_when, values, 0);
      memo[code] = res;
      return res;
    }
    const out = {};
    for (const code of Object.keys(byCode)) {
      out[code] = isVis(code, new Set(), 0);
    }
    return out;
  }

  window.ReconDynamicFormRules = {
    evalRule: evalRule,
    evaluateVisibilityMap: evaluateVisibilityMap,
  };

  window.dash_clientside = window.dash_clientside || {};
  window.dash_clientside.dynamic_form = {
    applyRules: function (inputValues, boolValues, inputIds, boolIds, wrapIds, metaStore) {
      const noUpdate = window.dash_clientside.no_update;
      if (!metaStore || !Array.isArray(metaStore.fields)) {
        return [
          (wrapIds || []).map(() => noUpdate),
          (inputIds || []).map(() => noUpdate),
        ];
      }
      const fieldMetaByCode = {};
      for (const f of metaStore.fields) {
        if (f && f.field_code) fieldMetaByCode[f.field_code] = f;
      }
      const values = Object.assign({}, metaStore.context_values || {});
      (inputIds || []).forEach((idObj, idx) => {
        if (idObj && idObj.field) {
          values[idObj.field] = (inputValues || [])[idx];
        }
      });
      (boolIds || []).forEach((idObj, idx) => {
        if (idObj && idObj.field) {
          const checked = Boolean((boolValues || [])[idx]);
          const pair = (fieldMetaByCode[idObj.field] && fieldMetaByCode[idObj.field].bool_pair) || "true_false";
          if (pair === "Y_N") values[idObj.field] = checked ? "Y" : "N";
          else if (pair === "yes_no") values[idObj.field] = checked ? "yes" : "no";
          else if (pair === "YES_NO") values[idObj.field] = checked ? "YES" : "NO";
          else if (pair === "1_0") values[idObj.field] = checked ? 1 : 0;
          else values[idObj.field] = checked;
        }
      });
      const visMap = evaluateVisibilityMap(metaStore.fields, values);
      const mode = metaStore.mode || "new";
      const roMap = {};
      for (const f of metaStore.fields) {
        let ro = Boolean(f.readonly) || (mode === "edit" && Boolean(f.immutable_on_edit));
        if (!ro && f.readonly_when) {
          ro = evalRule(f.readonly_when, values, 0);
        }
        if (f.role_readonly) ro = true;
        roMap[f.field_code] = ro;
      }

      const wrapStyles = (wrapIds || []).map((idObj) => {
        const fc = idObj && idObj.field;
        if (!fc || Object.prototype.hasOwnProperty.call(visMap, fc) === false) return {};
        return visMap[fc] ? {} : { display: "none" };
      });
      const disabledList = (inputIds || []).map((idObj) => {
        const fc = idObj && idObj.field;
        return Boolean(fc && roMap[fc]);
      });
      return [wrapStyles, disabledList];
    },
  };
})();
