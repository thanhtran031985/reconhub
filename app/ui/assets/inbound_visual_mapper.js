/* ReconHub — Oracle Integration Cloud (OIC) 3-Tab Visual Mapper & Master–Detail Validator (Task 1017)
   100% document.createElement / createElementNS + textContent/.value (ZERO innerHTML, anti-XSS, UI-012 / UI-015). */

(function () {
  "use strict";

  var SYSTEM_VARS = [
    { value: "$now_vn", label: "$now_vn — Giờ hiện tại (VN)" },
    { value: "$now_utc", label: "$now_utc — Giờ hiện tại (UTC)" },
    { value: "$today_vn", label: "$today_vn — Ngày hôm nay (VN)" },
    { value: "$uuid4", label: "$uuid4 — Mã UUID v4 ngẫu nhiên" },
    { value: "$ulid", label: "$ulid — Mã ULID 26 ký tự" },
    { value: "$api_code", label: "$api_code — Mã Inbound API" },
    { value: "$idempotency_key", label: "$idempotency_key — Khóa chống trùng" },
    { value: "$batch_id", label: "$batch_id — Mã lô nạp" },
    { value: "$http_method", label: "$http_method — Phương thức HTTP" },
  ];

  var SOURCE_OPTIONS = [
    { value: "", label: "— Chưa ánh xạ —" },
    { value: "PAYLOAD", label: "Trường Payload JSON" },
    { value: "CONSTANT", label: "Hằng số cố định" },
    { value: "SYSTEM", label: "Biến hệ thống ($system)" },
    { value: "EXPR", label: "Công thức (EXPR)" },
    { value: "LOOKUP_DERIVE", label: "Tra cứu bổ sung (Lookup/DS)" },
    { value: "AUTO_KEY", label: "Khóa tự sinh (AUTO_KEY)" },
    { value: "PARENT_REF", label: "Kế thừa từ Cha ($parent)" },
  ];

  var WRITE_ON_OPTIONS = [
    { value: "ALWAYS", label: "Luôn ghi (ALWAYS)" },
    { value: "INSERT_ONLY", label: "Chỉ khi tạo mới (INSERT_ONLY)" },
    { value: "UPDATE_ONLY", label: "Chỉ khi cập nhật (UPDATE_ONLY)" },
    { value: "IGNORE", label: "Bỏ qua (IGNORE)" },
  ];

  var MISSING_POLICY_OPTIONS = [
    { value: "", label: "Mặc định (KEEP_OLD khi UPDATE)" },
    { value: "KEEP_OLD", label: "Giữ giá trị cũ (KEEP_OLD)" },
    { value: "SET_NULL", label: "Ghi NULL (SET_NULL)" },
    { value: "USE_DEFAULT", label: "Dùng mặc định (USE_DEFAULT)" },
  ];

  var WRITE_ACTION_OPTIONS = [
    { value: "UPSERT", label: "UPSERT (Thêm/Cập nhật)" },
    { value: "ACTION_DRIVEN", label: "ACTION_DRIVEN (Theo payload)" },
    { value: "REPLACE_BY_PARENT_KEY", label: "REPLACE_BY_PARENT_KEY (Cha–Con)" },
    { value: "INSERT", label: "INSERT (Chặn trùng 409)" },
    { value: "UPDATE", label: "UPDATE (Cập nhật bán phần)" },
    { value: "DELETE", label: "DELETE (Xóa theo khóa)" },
  ];

  var ACTION_LIST = ["INSERT", "UPDATE", "UPSERT", "DELETE"];
  var RESP_METHOD_OPTIONS = [
    { value: "*", label: "* — Mọi phương thức" },
    { value: "POST", label: "POST" },
    { value: "PUT", label: "PUT" },
    { value: "PATCH", label: "PATCH" },
    { value: "DELETE", label: "DELETE" },
  ];
  var RESP_OUTCOME_OPTIONS = [
    { value: "SUCCESS", label: "SUCCESS — Thành công (SYNC)" },
    { value: "ASYNC_ACCEPTED", label: "ASYNC_ACCEPTED — Tiếp nhận (202)" },
    { value: "VALIDATION_FAILED", label: "VALIDATION_FAILED — Lỗi kiểm tra (422)" },
    { value: "CONFLICT", label: "CONFLICT — Trùng khóa (409)" },
    { value: "DUPLICATE", label: "DUPLICATE — Trùng Idempotency-Key" },
  ];
  var FORBIDDEN_RESP_HEADERS = {
    "access-control-allow-credentials": true,
    "access-control-allow-headers": true,
    "access-control-allow-methods": true,
    "access-control-allow-origin": true,
    "access-control-expose-headers": true,
    "authorization": true,
    "cache-control": true,
    "connection": true,
    "content-length": true,
    "content-security-policy": true,
    "content-type": true,
    "host": true,
    "keep-alive": true,
    "location": true,
    "pragma": true,
    "proxy-authenticate": true,
    "refresh": true,
    "set-cookie": true,
    "strict-transport-security": true,
    "te": true,
    "trailer": true,
    "transfer-encoding": true,
    "upgrade": true,
    "www-authenticate": true,
    "x-content-type-options": true,
    "x-frame-options": true,
  };
  var RESP_HEADER_NAME_RE = /^[A-Za-z][A-Za-z0-9-]{1,63}$/;
  var CONDITION_OP_OPTIONS = [
    { value: "eq", label: "=" },
    { value: "neq", label: "≠" },
    { value: "gt", label: ">" },
    { value: "gte", label: "≥" },
    { value: "lt", label: "<" },
    { value: "lte", label: "≤" },
    { value: "in", label: "trong danh sách" },
    { value: "not_empty", label: "khác rỗng" },
    { value: "empty", label: "rỗng" },
  ];
  var SVG_NS = "http://www.w3.org/2000/svg";

  var state = {
    nonce: 0,
    locked: false,
    apiCode: "PREVIEW",
    deletePolicy: "SOFT_DELETE",
    eventVersionCol: null,
    actionModeConfig: { mode: "PAYLOAD_FIELD", action_field: "action", default_action: "UPSERT" },
    sampleJson: "",
    parsedSampleJson: null,
    sampleTree: null,
    presets: [],
    rules: { records_path: "$", fields: [], conditional: [], cross_field: [], referential: [] },
    targets: [],
    postAction: {
      emit_outbound_event: true,
      event_type: "INBOUND_API_APPLIED",
      pre_write_hook_code: null,
      post_write_hook_code: null,
      target_hooks: {},
      response_templates: {},
    },
    meta: { datasets: [], lookup_types: [], hooks: [] },
    activeTab: "mapping", // "json" | "mapping" | "preview" | "response"
    selectedRespKey: null,
    activeTargetIdx: 0,
    activeColName: null,
    searchQuery: "",
    collapsedBranches: {},
    previewMethod: "POST",
    hoveredSrc: null, // { path, recordsPath }
    hoveredColName: null,
    // Master–Detail Rule Popup state
    rulesPopupOpen: false,
    rulesMode: "field", // "field" | "record"
    rulesTargetField: null, // { recordsPath, field }
    rulesRecKind: "conditional", // "conditional" | "cross_field" | "referential"
    selectedRuleIdx: null, // index into state.rules.fields or state.rules[recKind], or null when creating new
    // Lifecycle & observers
    svgRafId: null,
    winListenersBound: false,
    observedStage: null,
    resizeObs: null,
    observedPreviewSlot: null,
    previewObs: null,
    debounceTimer: null,
    syncSeq: 0,
  };

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgEl(tag, cls) {
    var n = document.createElementNS(SVG_NS, tag);
    if (cls) n.setAttribute("class", cls);
    return n;
  }

  function makeSvgIcon(kind) {
    var svg = svgEl("svg", "");
    svg.setAttribute("width", "13");
    svg.setAttribute("height", "13");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2.2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    if (kind === "plus") {
      var l1 = svgEl("line", "");
      l1.setAttribute("x1", "12");
      l1.setAttribute("y1", "5");
      l1.setAttribute("x2", "12");
      l1.setAttribute("y2", "19");
      var l2 = svgEl("line", "");
      l2.setAttribute("x1", "5");
      l2.setAttribute("y1", "12");
      l2.setAttribute("x2", "19");
      l2.setAttribute("y2", "12");
      svg.appendChild(l1);
      svg.appendChild(l2);
    } else if (kind === "trash") {
      var p1 = svgEl("polyline", "");
      p1.setAttribute("points", "3 6 5 6 21 6");
      var p2 = svgEl("path", "");
      p2.setAttribute("d", "M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6");
      var p3 = svgEl("path", "");
      p3.setAttribute("d", "M10 11v6");
      var p4 = svgEl("path", "");
      p4.setAttribute("d", "M14 11v6");
      var p5 = svgEl("path", "");
      p5.setAttribute("d", "M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2");
      svg.appendChild(p1);
      svg.appendChild(p2);
      svg.appendChild(p3);
      svg.appendChild(p4);
      svg.appendChild(p5);
    } else if (kind === "x") {
      var x1 = svgEl("line", "");
      x1.setAttribute("x1", "18");
      x1.setAttribute("y1", "6");
      x1.setAttribute("x2", "6");
      x1.setAttribute("y2", "18");
      var x2 = svgEl("line", "");
      x2.setAttribute("x1", "6");
      x2.setAttribute("y1", "6");
      x2.setAttribute("x2", "18");
      x2.setAttribute("y2", "18");
      svg.appendChild(x1);
      svg.appendChild(x2);
    }
    return svg;
  }

  function clearNode(node) {
    while (node && node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function deepClone(obj) {
    try {
      return JSON.parse(JSON.stringify(obj));
    } catch (_e) {
      return obj;
    }
  }

  function makeSelect(options, selectedVal, cls, disabled) {
    var sel = el("select", cls || "ivm-select");
    if (disabled) sel.disabled = true;
    for (var i = 0; i < options.length; i++) {
      var opt = document.createElement("option");
      opt.value = String(options[i].value);
      opt.textContent = String(options[i].label);
      if (String(options[i].value) === String(selectedVal === null || selectedVal === undefined ? "" : selectedVal)) {
        opt.selected = true;
      }
      sel.appendChild(opt);
    }
    return sel;
  }

  function makeInput(val, placeholder, cls, disabled, id) {
    var inp = el("input", cls || "ivm-input");
    inp.type = "text";
    inp.value = val === null || val === undefined ? "" : String(val);
    if (placeholder) inp.placeholder = placeholder;
    if (disabled) inp.disabled = true;
    if (id) inp.id = id;
    return inp;
  }

  function typeChipClass(rawType) {
    var t = String(rawType || "STRING").toUpperCase();
    if (t === "STRING" || t === "STR") return "ivm-badge ivm-badge-primary ivm-mono";
    if (t === "INTEGER" || t === "INT" || t === "NUMBER" || t === "DECIMAL" || t === "DEC") {
      return "ivm-badge ivm-badge-ok ivm-mono";
    }
    if (t === "BOOLEAN" || t === "BOOL") return "ivm-badge ivm-badge-purple ivm-mono";
    if (t === "DATE" || t === "DATETIME") return "ivm-badge ivm-badge-warn ivm-mono";
    if (t === "ARRAY" || t === "ARR") return "ivm-badge ivm-badge-info ivm-mono";
    return "ivm-badge ivm-mono";
  }

  function sourceChipInfo(src) {
    var s = String(src || "").toUpperCase();
    if (s === "PAYLOAD") return { label: "PAYLOAD", cls: "ivm-badge ivm-badge-primary ivm-mono" };
    if (s === "EXPR") return { label: "EXPR", cls: "ivm-badge ivm-badge-warn ivm-mono" };
    if (s === "AUTO_KEY") return { label: "AUTO_KEY", cls: "ivm-badge ivm-badge-info ivm-mono" };
    if (s === "PARENT_REF") return { label: "$parent", cls: "ivm-badge ivm-badge-purple ivm-mono" };
    if (s === "SYSTEM") return { label: "SYSTEM", cls: "ivm-badge ivm-badge-ok ivm-mono" };
    if (s === "LOOKUP_DERIVE") return { label: "LOOKUP", cls: "ivm-badge ivm-badge-purple ivm-mono" };
    if (s === "CONSTANT") return { label: "CONST", cls: "ivm-badge ivm-mono" };
    return { label: s || "—", cls: "ivm-badge ivm-mono" };
  }

  function summarizeMappingSpec(spec) {
    if (!spec) return "";
    if (spec.source === "PAYLOAD") return spec.path || "";
    if (spec.source === "CONSTANT") return JSON.stringify(spec.value !== undefined ? spec.value : "");
    if (spec.source === "SYSTEM") return spec.system_var || "$now_vn";
    if (spec.source === "EXPR") return spec.expr || "";
    if (spec.source === "AUTO_KEY") return spec.auto_key_kind || "UUIDV7";
    if (spec.source === "PARENT_REF") return spec.parent_ref || "$parent.__ID";
    if (spec.source === "LOOKUP_DERIVE") {
      var ld = spec.lookup_derive || {};
      var tbl = ld.source_kind === "DATASET" ? ld.dataset_code || "DS" : ld.lookup_type || "LOOKUP";
      return tbl + "(" + (ld.source_field || "?") + ")";
    }
    return "";
  }

  function normalizePayloadPathKey(rawPath) {
    var s = String(rawPath || "").trim();
    if (!s) return "";
    if (s.indexOf("$.") === 0) s = s.slice(2);
    else if (s.indexOf("$") === 0) s = s.slice(1);
    return s.replace(/^\.+/, "");
  }

  function detectValueType(val) {
    if (val === null || val === undefined) return "null";
    if (typeof val === "boolean") return "boolean";
    if (typeof val === "number") return Number.isInteger(val) ? "integer" : "number";
    if (Array.isArray(val)) return "array";
    if (typeof val === "object") return "object";
    var s = String(val).trim();
    if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return "date";
    if (/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/.test(s)) return "datetime";
    return "string";
  }

  function typeChipLabel(vtype) {
    var m = {
      string: "STR",
      integer: "INT",
      number: "DEC",
      boolean: "BOOL",
      date: "DATE",
      datetime: "DT",
      array: "ARR",
      object: "OBJ",
      null: "NULL",
    };
    return m[vtype] || "STR";
  }

  function parseSampleJsonToTree(rawText) {
    if (!rawText || !String(rawText).trim()) return null;
    var parsed;
    try {
      parsed = JSON.parse(String(rawText));
    } catch (_e) {
      return { parse_error: "JSON mẫu không hợp lệ." };
    }
    var rootObj = parsed;
    var rootPath = "$";
    if (Array.isArray(parsed)) {
      rootPath = "$[*]";
      rootObj = parsed.length && parsed[0] && typeof parsed[0] === "object" ? parsed[0] : {};
    }
    if (!rootObj || typeof rootObj !== "object") {
      return { parse_error: "JSON mẫu phải là đối tượng JSON hoặc mảng đối tượng." };
    }

    var rootFields = [];
    var arrayTargets = [];
    var maxNodes = 250;
    var nodeCount = 0;

    function walkObj(obj, prefix, targetList, depth) {
      if (!obj || typeof obj !== "object" || depth > 6) return;
      var keys = Object.keys(obj);
      for (var i = 0; i < keys.length; i++) {
        if (nodeCount >= maxNodes) break;
        var k = keys[i];
        var v = obj[k];
        var fullPath = prefix ? prefix + "." + k : k;
        if (Array.isArray(v)) {
          var firstObj = null;
          for (var j = 0; j < v.length; j++) {
            if (v[j] && typeof v[j] === "object" && !Array.isArray(v[j])) {
              firstObj = v[j];
              break;
            }
          }
          if (firstObj && targetList === rootFields) {
            var arrFields = [];
            var mergedChild = {};
            for (var m = 0; m < Math.min(v.length, 5); m++) {
              if (v[m] && typeof v[m] === "object" && !Array.isArray(v[m])) {
                var ckeys = Object.keys(v[m]);
                for (var c = 0; c < ckeys.length; c++) {
                  if (!(ckeys[c] in mergedChild) || mergedChild[ckeys[c]] === null) {
                    mergedChild[ckeys[c]] = v[m][ckeys[c]];
                  }
                }
              }
            }
            walkObj(mergedChild, "", arrFields, depth + 1);
            arrayTargets.push({
              field_name: fullPath,
              records_path: "$." + fullPath + "[*]",
              fields: arrFields,
            });
          } else {
            nodeCount++;
            targetList.push({
              path: fullPath,
              value_type: "array",
              sample_preview: "[" + v.length + " mục]",
            });
          }
        } else if (v && typeof v === "object") {
          walkObj(v, fullPath, targetList, depth + 1);
        } else {
          nodeCount++;
          var prev = v === null || v === undefined ? "null" : String(v);
          if (prev.length > 36) prev = prev.slice(0, 33) + "...";
          targetList.push({
            path: fullPath,
            value_type: detectValueType(v),
            sample_preview: prev,
          });
        }
      }
    }

    walkObj(rootObj, "", rootFields, 0);
    return {
      root_records_path: rootPath,
      root_fields: rootFields,
      array_targets: arrayTargets,
    };
  }

  function normalizeSpecForUi(raw) {
    if (raw === null || raw === undefined || raw === "") return null;
    if (typeof raw === "string") {
      var s = raw.trim();
      if (!s) return null;
      if (s.indexOf("$parent.") === 0) {
        return { source: "PARENT_REF", parent_ref: s, write_on: "ALWAYS" };
      }
      for (var i = 0; i < SYSTEM_VARS.length; i++) {
        if (SYSTEM_VARS[i].value === s) {
          return { source: "SYSTEM", system_var: s, write_on: "ALWAYS" };
        }
      }
      return { source: "PAYLOAD", path: s, write_on: "ALWAYS", norm: [], default: null, missing_policy: null };
    }
    if (typeof raw === "object") {
      if (raw.source) {
        return deepClone(raw);
      }
      return {
        source: "PAYLOAD",
        path: String(raw.path || raw.source_path || ""),
        default: raw.default !== undefined ? raw.default : null,
        norm: Array.isArray(raw.norm) ? raw.norm.slice() : Array.isArray(raw.norm_rules) ? raw.norm_rules.slice() : [],
        missing_policy: raw.missing_policy || null,
        write_on: raw.write_on || "ALWAYS",
      };
    }
    return null;
  }

  function cleanSpecForSave(spec) {
    if (!spec || !spec.source) return null;
    var out = { source: spec.source, write_on: spec.write_on || "ALWAYS" };
    if (spec.source === "PAYLOAD") {
      out.path = String(spec.path || "").trim();
      if (!out.path) return null;
      if (spec.default !== undefined && spec.default !== null && spec.default !== "") out.default = spec.default;
      if (Array.isArray(spec.norm) && spec.norm.length) out.norm = spec.norm;
      if (spec.missing_policy) out.missing_policy = spec.missing_policy;
    } else if (spec.source === "CONSTANT") {
      out.value = spec.value !== undefined ? spec.value : "";
    } else if (spec.source === "SYSTEM") {
      out.system_var = spec.system_var || "$now_vn";
    } else if (spec.source === "EXPR") {
      out.expr = String(spec.expr || "").trim();
      if (!out.expr) return null;
      if (spec.default !== undefined && spec.default !== null && spec.default !== "") out.default = spec.default;
    } else if (spec.source === "LOOKUP_DERIVE") {
      var ld = spec.lookup_derive || {};
      var kind = ld.source_kind || "LOOKUP_CODE";
      var cleanLd = {
        source_kind: kind,
        source_field: String(ld.source_field || "").trim(),
        exclude_deleted: ld.exclude_deleted !== false,
      };
      if (ld.default !== undefined && ld.default !== null && ld.default !== "") cleanLd.default = ld.default;
      if (kind === "LOOKUP_CODE") {
        cleanLd.lookup_type = String(ld.lookup_type || "").trim().toUpperCase();
        cleanLd.match_by = ld.match_by || "CODE";
        cleanLd.return_field = ld.return_field || "LABEL";
      } else {
        cleanLd.dataset_code = String(ld.dataset_code || "").trim().toUpperCase();
        cleanLd.key_col = String(ld.key_col || "").trim().toUpperCase();
        cleanLd.return_col = String(ld.return_col || "").trim().toUpperCase();
      }
      out.lookup_derive = cleanLd;
    } else if (spec.source === "AUTO_KEY") {
      out.auto_key_kind = spec.auto_key_kind || "UUIDV7";
    } else if (spec.source === "PARENT_REF") {
      out.parent_ref = String(spec.parent_ref || "$parent.__ID").trim();
    }
    return out;
  }

  function findDatasetById(dsId) {
    var dsList = (state.meta && state.meta.datasets) || [];
    for (var i = 0; i < dsList.length; i++) {
      if (String(dsList[i].id) === String(dsId)) return dsList[i];
    }
    return null;
  }

  function getMasterParentRefOptions() {
    var opts = [{ value: "$parent.__ID", label: "$parent.__ID — ID tự sinh của bảng Cha" }];
    if (state.targets.length > 0) {
      var masterDs = findDatasetById(state.targets[0].target_dataset_id);
      if (masterDs && Array.isArray(masterDs.columns)) {
        for (var i = 0; i < masterDs.columns.length; i++) {
          var c = masterDs.columns[i];
          opts.push({
            value: "$parent." + c.col_name,
            label: "$parent." + c.col_name + " — " + (c.label || c.col_name),
          });
        }
      }
    }
    return opts;
  }

  function buildDraftSnapshot() {
    var cleanTargets = [];
    for (var i = 0; i < state.targets.length; i++) {
      var t = deepClone(state.targets[i]);
      t.step_order = i + 1;
      var rawFm = t.field_mapping || {};
      var cleanFm = {};
      var fmKeys = Object.keys(rawFm);
      for (var k = 0; k < fmKeys.length; k++) {
        var col = fmKeys[k];
        var cleaned = cleanSpecForSave(normalizeSpecForUi(rawFm[col]));
        if (cleaned) cleanFm[col] = cleaned;
      }
      t.field_mapping = cleanFm;
      cleanTargets.push(t);
    }
    return {
      nonce: ++state.syncSeq,
      api_code: state.apiCode,
      delete_policy: state.deletePolicy,
      event_version_col: state.eventVersionCol,
      action_mode_config: deepClone(state.actionModeConfig),
      rules: deepClone(state.rules),
      targets: cleanTargets,
      post_action: deepClone(state.postAction),
      sample_json: state.sampleJson,
      http_method: state.previewMethod,
    };
  }

  function pushDraftToDash(immediatePreview) {
    var snap = buildDraftSnapshot();
    if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
      try {
        window.dash_clientside.set_props("ivm-latest-draft-store", { data: snap });
      } catch (_e) {
        // ignore if unmounted
      }
    }
    if (state.debounceTimer) {
      window.clearTimeout(state.debounceTimer);
      state.debounceTimer = null;
    }
    var delay = immediatePreview ? 10 : 250;
    state.debounceTimer = window.setTimeout(function () {
      state.debounceTimer = null;
      if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
        try {
          window.dash_clientside.set_props("ivm-preview-trigger-store", { data: snap });
        } catch (_e) {
          // ignore
        }
      }
    }, delay);
  }

  /* ==================== OIC SVG Bezier Connectors ==================== */

  function collectLinkedSourcePaths() {
    var linked = {};
    var tgt = state.targets[state.activeTargetIdx];
    if (!tgt || !tgt.field_mapping) return linked;
    var cols = Object.keys(tgt.field_mapping);
    for (var i = 0; i < cols.length; i++) {
      var sp = normalizeSpecForUi(tgt.field_mapping[cols[i]]);
      if (sp && sp.source === "PAYLOAD" && sp.path) {
        linked[normalizePayloadPathKey(sp.path)] = true;
      }
    }
    return linked;
  }

  function resolveActiveSourcePortMap(tgt) {
    var srcPorts = document.querySelectorAll("#ivm-left-host [data-port-src]");
    var srcMap = {};
    var tgtRp = String((tgt && tgt.records_path) || "$").trim() || "$";
    for (var s = 0; s < srcPorts.length; s++) {
      var pNode = srcPorts[s];
      var pKey = normalizePayloadPathKey(pNode.getAttribute("data-port-src"));
      var pRp = String(pNode.getAttribute("data-port-rp") || "$").trim() || "$";
      if (!srcMap[pKey] || pRp === tgtRp) {
        srcMap[pKey] = pNode;
      }
    }
    return srcMap;
  }

  function syncSourcePortLinks() {
    var tgt = state.targets[state.activeTargetIdx];
    var linkedMap = collectLinkedSourcePaths();
    var activePorts = resolveActiveSourcePortMap(tgt);
    var linkedNodes = [];
    var lKeys = Object.keys(linkedMap);
    for (var k = 0; k < lKeys.length; k++) {
      var pn = activePorts[lKeys[k]];
      if (pn) linkedNodes.push(pn);
    }
    var allPorts = document.querySelectorAll("#ivm-left-host [data-port-src]");
    for (var i = 0; i < allPorts.length; i++) {
      var node = allPorts[i];
      node.classList.toggle("ivm-port-linked", linkedNodes.indexOf(node) >= 0);
    }
    scheduleDrawConnectors();
  }

  function releaseDetachedObservers() {
    if (state.observedStage && !state.observedStage.isConnected) {
      if (state.resizeObs) {
        try {
          state.resizeObs.disconnect();
        } catch (_e) {
          // ignore
        }
        state.resizeObs = null;
      }
      state.observedStage = null;
    }
    if (state.observedPreviewSlot && !state.observedPreviewSlot.isConnected) {
      if (state.previewObs) {
        try {
          state.previewObs.disconnect();
        } catch (_e2) {
          // ignore
        }
        state.previewObs = null;
      }
      state.observedPreviewSlot = null;
    }
  }

  function scheduleDrawConnectors() {
    if (state.svgRafId !== null) return;
    state.svgRafId = window.requestAnimationFrame(function () {
      state.svgRafId = null;
      drawConnectors();
    });
  }

  function drawConnectors() {
    var svgHost = document.getElementById("ivm-svg-host");
    var stage = document.getElementById("ivm-oic-stage");
    var leftScroll = document.getElementById("ivm-left-scroll");
    var midScroll = document.getElementById("ivm-mid-scroll");
    if (!svgHost || !stage || !leftScroll || !midScroll) {
      releaseDetachedObservers();
      return;
    }
    clearNode(svgHost);

    if (state.activeTab !== "mapping") return;
    var tgt = state.targets[state.activeTargetIdx];
    if (!tgt || !tgt.field_mapping) return;

    var stageRect = stage.getBoundingClientRect();
    if (stageRect.width < 10 || stageRect.height < 10) return;

    var leftRect = leftScroll.getBoundingClientRect();
    var midRect = midScroll.getBoundingClientRect();
    var leftMinY = leftRect.top - stageRect.top + 6;
    var leftMaxY = leftRect.bottom - stageRect.top - 6;
    var midMinY = midRect.top - stageRect.top + 6;
    var midMaxY = midRect.bottom - stageRect.top - 6;

    var srcMap = resolveActiveSourcePortMap(tgt);

    var dstPorts = document.querySelectorAll("#ivm-mid-host [data-port-dst]");
    var dstMap = {};
    for (var d = 0; d < dstPorts.length; d++) {
      var dNode = dstPorts[d];
      dstMap[String(dNode.getAttribute("data-port-dst") || "").toUpperCase()] = dNode;
    }

    var svg = svgEl("svg", "");
    svg.id = "ivm-svg-canvas";
    svg.setAttribute("width", String(Math.round(stageRect.width)));
    svg.setAttribute("height", String(Math.round(stageRect.height)));
    svg.setAttribute("viewBox", "0 0 " + Math.round(stageRect.width) + " " + Math.round(stageRect.height));

    var focusCol = state.hoveredColName || state.activeColName;
    var focusSrc = state.hoveredSrc;
    var hasFocus = Boolean(state.hoveredColName || focusSrc);

    var fmCols = Object.keys(tgt.field_mapping);
    for (var i = 0; i < fmCols.length; i++) {
      var colName = fmCols[i];
      var sp = normalizeSpecForUi(tgt.field_mapping[colName]);
      if (!sp || sp.source !== "PAYLOAD" || !sp.path) continue;
      var srcKey = normalizePayloadPathKey(sp.path);
      var sEl = srcMap[srcKey];
      var dEl = dstMap[String(colName).toUpperCase()];
      if (!sEl || !dEl) continue;

      var sr = sEl.getBoundingClientRect();
      var dr = dEl.getBoundingClientRect();
      var x1 = sr.left + sr.width / 2 - stageRect.left;
      var rawY1 = sr.top + sr.height / 2 - stageRect.top;
      var x2 = dr.left + dr.width / 2 - stageRect.left;
      var rawY2 = dr.top + dr.height / 2 - stageRect.top;

      var clipped = false;
      var y1 = rawY1;
      var y2 = rawY2;
      if (y1 < leftMinY) { y1 = leftMinY; clipped = true; }
      else if (y1 > leftMaxY) { y1 = leftMaxY; clipped = true; }
      if (y2 < midMinY) { y2 = midMinY; clipped = true; }
      else if (y2 > midMaxY) { y2 = midMaxY; clipped = true; }

      var dx = Math.max(26, Math.abs(x2 - x1) * 0.45);
      var dPath = "M " + x1.toFixed(1) + "," + y1.toFixed(1)
        + " C " + (x1 + dx).toFixed(1) + "," + y1.toFixed(1)
        + " " + (x2 - dx).toFixed(1) + "," + y2.toFixed(1)
        + " " + x2.toFixed(1) + "," + y2.toFixed(1);

      var sElRp = String(sEl.getAttribute("data-port-rp") || "$").trim() || "$";
      var isFocused = (focusCol && String(colName).toUpperCase() === String(focusCol).toUpperCase())
        || (focusSrc && srcKey === focusSrc.path && sElRp === focusSrc.recordsPath);
      var pathCls = "ivm-conn-path";
      if (isFocused) pathCls += " ivm-conn-active";
      else if (hasFocus) pathCls += " ivm-conn-dimmed";
      if (clipped) pathCls += " ivm-conn-clipped";

      var pathEl = svgEl("path", pathCls);
      pathEl.setAttribute("d", dPath);
      pathEl.setAttribute("data-conn-src", srcKey);
      pathEl.setAttribute("data-conn-dst", String(colName).toUpperCase());
      svg.appendChild(pathEl);

      if (!clipped) {
        var dotCls = "ivm-conn-dot" + (!isFocused && hasFocus ? " ivm-conn-dimmed" : "");
        var c1 = svgEl("circle", dotCls);
        c1.setAttribute("cx", x1.toFixed(1));
        c1.setAttribute("cy", y1.toFixed(1));
        c1.setAttribute("r", isFocused ? "4" : "3");
        var c2 = svgEl("circle", dotCls);
        c2.setAttribute("cx", x2.toFixed(1));
        c2.setAttribute("cy", y2.toFixed(1));
        c2.setAttribute("r", isFocused ? "4" : "3");
        svg.appendChild(c1);
        svg.appendChild(c2);
      }
    }
    svgHost.appendChild(svg);
  }

  /* ==================== Tab Switching & Header Badges ==================== */

  function countTotalRules() {
    if (!state.rules) return 0;
    return (
      (state.rules.fields || []).length +
      (state.rules.conditional || []).length +
      (state.rules.cross_field || []).length +
      (state.rules.referential || []).length
    );
  }

  function updateRulesTotalBadge() {
    var lbl = document.getElementById("ivm-rules-total-label");
    if (lbl) {
      lbl.textContent = "Luật Validate (" + countTotalRules() + ")";
    }
  }

  function syncPreviewTabBadge() {
    var badge = document.getElementById("ivm-tab-preview-badge");
    var slot = document.getElementById("ivm-live-preview-slot");
    if (!badge || !slot) return;
    var statusNode = slot.querySelector("#ivm-preview-status-badge");
    var txt = statusNode ? (statusNode.textContent || "").trim() : "";
    if (txt.indexOf("LỖI 422") >= 0) {
      var m = txt.match(/(\d+)\s*LỖI 422/);
      badge.className = "ivm-badge ivm-badge-pill ivm-badge-crit";
      badge.textContent = m ? m[1] + " lỗi" : "422";
      badge.style.display = "inline-flex";
    } else if (txt.indexOf("Lỗi cấu hình") >= 0) {
      badge.className = "ivm-badge ivm-badge-pill ivm-badge-crit";
      badge.textContent = "Lỗi";
      badge.style.display = "inline-flex";
    } else if (txt.indexOf("XUNG ĐỘT 409") >= 0) {
      badge.className = "ivm-badge ivm-badge-pill ivm-badge-warn";
      badge.textContent = "409";
      badge.style.display = "inline-flex";
    } else if (txt.indexOf("HỢP LỆ") >= 0) {
      badge.className = "ivm-badge ivm-badge-pill ivm-badge-ok";
      badge.textContent = "Hợp lệ";
      badge.style.display = "inline-flex";
    } else {
      badge.textContent = "";
      badge.style.display = "none";
    }
  }

  function ensureSampleTreeCurrent(triggerPreview) {
    if (state.sampleJson === state.parsedSampleJson && state.sampleTree !== null) return;
    state.sampleTree = parseSampleJsonToTree(state.sampleJson);
    state.parsedSampleJson = state.sampleJson;
    renderJsonSchemaPreview();
    renderTreeOnly();
    if (triggerPreview) pushDraftToDash(true);
  }

  function updateResponseTabBadge() {
    var badge = document.getElementById("ivm-tab-resp-badge");
    if (!badge) return;
    var map = (state.postAction && state.postAction.response_templates) || {};
    var cnt = Object.keys(map).length;
    if (cnt > 0) {
      badge.textContent = String(cnt);
      badge.style.display = "inline-flex";
    } else {
      badge.textContent = "";
      badge.style.display = "none";
    }
  }

  function setActiveTab(tabKey) {
    if (tabKey !== "json" && tabKey !== "mapping" && tabKey !== "preview" && tabKey !== "response") return;
    state.activeTab = tabKey;
    var tabDefs = [
      { key: "json", btn: "ivm-tab-btn-json", panel: "ivm-tab-panel-json" },
      { key: "mapping", btn: "ivm-tab-btn-mapping", panel: "ivm-tab-panel-mapping" },
      { key: "preview", btn: "ivm-tab-btn-preview", panel: "ivm-tab-panel-preview" },
      { key: "response", btn: "ivm-tab-btn-response", panel: "ivm-tab-panel-response" },
    ];
    for (var i = 0; i < tabDefs.length; i++) {
      var isAct = tabDefs[i].key === tabKey;
      var btn = document.getElementById(tabDefs[i].btn);
      var pnl = document.getElementById(tabDefs[i].panel);
      if (btn) {
        btn.classList.toggle("ivm-tab-btn-active", isAct);
        btn.setAttribute("aria-selected", isAct ? "true" : "false");
      }
      if (pnl) {
        pnl.classList.toggle("ivm-tab-panel-active", isAct);
      }
    }
    if (tabKey === "mapping") {
      ensureSampleTreeCurrent(false);
      scheduleDrawConnectors();
      setTimeout(scheduleDrawConnectors, 80);
    } else if (tabKey === "preview") {
      ensureSampleTreeCurrent(false);
      pushDraftToDash(true);
    } else if (tabKey === "response") {
      ensureSampleTreeCurrent(false);
      renderResponseTemplatesTab();
    }
  }

  function bindModalListeners() {
    var leftScroll = document.getElementById("ivm-left-scroll");
    var midScroll = document.getElementById("ivm-mid-scroll");
    var stage = document.getElementById("ivm-oic-stage");
    var previewSlot = document.getElementById("ivm-live-preview-slot");
    var gotoJsonBtn = document.getElementById("ivm-btn-goto-json");
    var openRulesBtn = document.getElementById("ivm-btn-open-rules-popup");
    var rulesOverlay = document.getElementById("ivm-rules-overlay");

    if (!state.winListenersBound) {
      window.addEventListener("resize", scheduleDrawConnectors);
      state.winListenersBound = true;
    }

    var tabButtons = [
      { id: "ivm-tab-btn-json", key: "json" },
      { id: "ivm-tab-btn-mapping", key: "mapping" },
      { id: "ivm-tab-btn-preview", key: "preview" },
      { id: "ivm-tab-btn-response", key: "response" },
    ];
    for (var i = 0; i < tabButtons.length; i++) {
      (function (tb) {
        var btn = document.getElementById(tb.id);
        if (btn && btn.dataset.ivmBound !== "1") {
          btn.addEventListener("click", function () {
            setActiveTab(tb.key);
          });
          btn.dataset.ivmBound = "1";
        }
      })(tabButtons[i]);
    }

    if (gotoJsonBtn && gotoJsonBtn.dataset.ivmBound !== "1") {
      gotoJsonBtn.addEventListener("click", function () {
        setActiveTab("json");
      });
      gotoJsonBtn.dataset.ivmBound = "1";
    }

    if (openRulesBtn && openRulesBtn.dataset.ivmBound !== "1") {
      openRulesBtn.addEventListener("click", function () {
        openRulesPopup("record", null, null);
      });
      openRulesBtn.dataset.ivmBound = "1";
    }

    if (rulesOverlay && rulesOverlay.dataset.ivmBound !== "1") {
      rulesOverlay.addEventListener("click", function (ev) {
        if (ev.target === rulesOverlay) {
          closeRulesPopup();
        }
      });
      rulesOverlay.dataset.ivmBound = "1";
    }

    if (leftScroll && leftScroll.dataset.ivmBound !== "1") {
      leftScroll.addEventListener("scroll", scheduleDrawConnectors, { passive: true });
      leftScroll.dataset.ivmBound = "1";
    }
    if (midScroll && midScroll.dataset.ivmBound !== "1") {
      midScroll.addEventListener("scroll", scheduleDrawConnectors, { passive: true });
      midScroll.dataset.ivmBound = "1";
    }

    if (stage && stage !== state.observedStage && typeof window.ResizeObserver === "function") {
      if (state.resizeObs) {
        try {
          state.resizeObs.disconnect();
        } catch (_e) {
          // ignore
        }
      }
      state.resizeObs = new window.ResizeObserver(function () {
        scheduleDrawConnectors();
      });
      state.resizeObs.observe(stage);
      state.observedStage = stage;
    }

    if (previewSlot && previewSlot !== state.observedPreviewSlot && typeof window.MutationObserver === "function") {
      if (state.previewObs) {
        try {
          state.previewObs.disconnect();
        } catch (_e2) {
          // ignore
        }
      }
      state.previewObs = new window.MutationObserver(function () {
        syncPreviewTabBadge();
      });
      state.previewObs.observe(previewSlot, { childList: true, subtree: true, characterData: true });
      state.observedPreviewSlot = previewSlot;
      syncPreviewTabBadge();
    }
  }

  /* ==================== Tab 1: Chọn / Dán JSON mẫu ==================== */

  function renderJsonSampleTab() {
    var host = document.getElementById("ivm-json-host");
    if (!host) return;
    clearNode(host);

    // Left Card: Preset selector + JSON editor + actions
    var leftCard = el("div", "ivm-json-card");
    var leftHead = el("div", "ivm-col-header");
    var leftHeadRow = el("div", "ivm-col-title-row");
    leftHeadRow.appendChild(el("span", "ivm-col-title", "Chọn hoặc dán Payload JSON mẫu"));
    leftHead.appendChild(leftHeadRow);
    leftCard.appendChild(leftHead);

    var leftBody = el("div", "ivm-json-editor-body");

    if (state.presets && state.presets.length) {
      var presetWrap = el("div", "");
      presetWrap.appendChild(el("span", "ivm-field-lbl", "Mẫu JSON có sẵn"));
      var pOpts = [{ value: "", label: "— Chọn JSON mẫu có sẵn —" }];
      for (var p = 0; p < state.presets.length; p++) {
        pOpts.push({ value: state.presets[p].key, label: state.presets[p].label });
      }
      var pSel = makeSelect(pOpts, "", "ivm-select", false);
      pSel.id = "ivm-preset-select";
      pSel.addEventListener("change", function () {
        var k = pSel.value;
        for (var i = 0; i < state.presets.length; i++) {
          if (state.presets[i].key === k) {
            state.sampleJson = JSON.stringify(state.presets[i].payload, null, 2);
            state.sampleTree = parseSampleJsonToTree(state.sampleJson);
            state.parsedSampleJson = state.sampleJson;
            if (state.presets[i].http_method) {
              state.previewMethod = String(state.presets[i].http_method).toUpperCase();
              if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
                try {
                  window.dash_clientside.set_props("ivm-preview-method", { value: state.previewMethod });
                } catch (_e) {
                  // ignore
                }
              }
            }
            ta.value = state.sampleJson;
            renderJsonSchemaPreview();
            renderTreeOnly();
            pushDraftToDash(true);
            break;
          }
        }
      });
      presetWrap.appendChild(pSel);
      leftBody.appendChild(presetWrap);
    }

    var ta = el("textarea", "ivm-textarea ivm-mono ivm-json-editor-ta");
    ta.id = "ivm-sample-textarea";
    ta.placeholder = 'Dán JSON mẫu (vd {"order_no": "SO-001", "lines": [...]})';
    ta.value = state.sampleJson || "";
    ta.addEventListener("input", function () {
      state.sampleJson = ta.value;
      pushDraftToDash(false);
    });
    leftBody.appendChild(ta);

    var actRow = el("div", "ivm-row-between");
    var leftBtns = el("div", "ivm-row-flex");
    var parseBtn = el("button", "ivm-btn ivm-btn-primary", "Phân tích JSON mẫu");
    parseBtn.type = "button";
    parseBtn.id = "ivm-btn-parse-sample";
    parseBtn.addEventListener("click", function () {
      state.sampleJson = ta.value;
      state.sampleTree = parseSampleJsonToTree(state.sampleJson);
      state.parsedSampleJson = state.sampleJson;
      renderJsonSchemaPreview();
      renderTreeOnly();
      pushDraftToDash(true);
    });
    leftBtns.appendChild(parseBtn);

    var gotoMapBtn = el("button", "ivm-btn ivm-btn-soft", "Sang Mapping JSON & Dataset");
    gotoMapBtn.type = "button";
    gotoMapBtn.id = "ivm-btn-goto-mapping";
    gotoMapBtn.addEventListener("click", function () {
      state.sampleJson = ta.value;
      ensureSampleTreeCurrent(true);
      setActiveTab("mapping");
    });
    leftBtns.appendChild(gotoMapBtn);
    actRow.appendChild(leftBtns);
    leftBody.appendChild(actRow);
    leftCard.appendChild(leftBody);

    // Right Card: Parsed JSON schema structure preview
    var rightCard = el("div", "ivm-json-card");
    var rightHead = el("div", "ivm-col-header");
    var rightHeadRow = el("div", "ivm-col-title-row");
    rightHeadRow.appendChild(el("span", "ivm-col-title", "Cấu trúc trường đã phân tích"));
    rightHead.appendChild(rightHeadRow);
    rightCard.appendChild(rightHead);

    var rightScroll = el("div", "ivm-col-scroll");
    var schemaWrap = el("div", "");
    schemaWrap.id = "ivm-json-schema-preview";
    rightScroll.appendChild(schemaWrap);
    rightCard.appendChild(rightScroll);

    host.appendChild(leftCard);
    host.appendChild(rightCard);
    renderJsonSchemaPreview();
  }

  function renderJsonSchemaPreview() {
    var wrap = document.getElementById("ivm-json-schema-preview");
    if (!wrap) return;
    clearNode(wrap);
    if (!state.sampleTree) {
      wrap.appendChild(el("div", "ivm-src-sample", "Chưa có JSON mẫu. Chọn mẫu có sẵn hoặc dán JSON bên trái rồi bấm Phân tích JSON mẫu."));
      return;
    }
    if (state.sampleTree.parse_error) {
      wrap.appendChild(el("div", "ivm-badge ivm-badge-crit", state.sampleTree.parse_error));
      return;
    }

    function appendPreviewBranch(title, fields) {
      var br = el("div", "ivm-branch");
      var hd = el("div", "ivm-branch-head");
      hd.appendChild(el("span", "ivm-branch-title", title));
      hd.appendChild(el("span", "ivm-badge ivm-badge-pill ivm-mono", fields.length + " trường"));
      br.appendChild(hd);
      var lst = el("div", "ivm-src-list");
      for (var i = 0; i < fields.length; i++) {
        var r = el("div", "ivm-src-row");
        r.style.cursor = "default";
        var m = el("div", "ivm-src-main");
        m.style.cursor = "default";
        m.appendChild(el("span", "ivm-src-name", fields[i].path));
        if (fields[i].sample_preview !== undefined && fields[i].sample_preview !== null) {
          m.appendChild(el("span", "ivm-src-sample", String(fields[i].sample_preview)));
        }
        r.appendChild(m);
        r.appendChild(el("span", typeChipClass(fields[i].value_type), typeChipLabel(fields[i].value_type)));
        lst.appendChild(r);
      }
      br.appendChild(lst);
      wrap.appendChild(br);
    }

    appendPreviewBranch("Nhánh gốc (" + (state.sampleTree.root_records_path || "$") + ")", state.sampleTree.root_fields || []);
    var arrs = state.sampleTree.array_targets || [];
    for (var i = 0; i < arrs.length; i++) {
      appendPreviewBranch("Mảng con (" + arrs[i].records_path + ")", arrs[i].fields || []);
    }
  }

  /* ==================== Tab 2 — Card 1: Source JSON Tree ==================== */

  function getFieldRulesFor(recordsPath, fieldName) {
    var normRp = !recordsPath || recordsPath === "$" || recordsPath === "$[*]" ? null : recordsPath;
    var out = [];
    var list = (state.rules && state.rules.fields) || [];
    for (var i = 0; i < list.length; i++) {
      var r = list[i];
      var rRp = !r.records_path || r.records_path === "$" ? null : r.records_path;
      if (rRp === normRp && String(r.field) === String(fieldName)) {
        out.push({ idx: i, rule: r });
      }
    }
    return out;
  }

  function assignPayloadFieldToTargetColumn(fieldPath, colNameOpt) {
    if (state.locked) return;
    var tgt = state.targets[state.activeTargetIdx];
    if (!tgt) return;
    var targetCol = colNameOpt || state.activeColName;
    if (!targetCol) {
      var ds = findDatasetById(tgt.target_dataset_id);
      if (ds && Array.isArray(ds.columns) && ds.columns.length) {
        var normField = String(fieldPath || "").replace(/^\$\./, "").toUpperCase();
        for (var i = 0; i < ds.columns.length; i++) {
          if (ds.columns[i].col_name.toUpperCase() === normField) {
            targetCol = ds.columns[i].col_name;
            break;
          }
        }
        if (!targetCol) targetCol = ds.columns[0].col_name;
      }
    }
    if (!targetCol) return;
    if (!tgt.field_mapping) tgt.field_mapping = {};
    var prev = normalizeSpecForUi(tgt.field_mapping[targetCol]) || { write_on: "ALWAYS" };
    tgt.field_mapping[targetCol] = {
      source: "PAYLOAD",
      path: fieldPath.indexOf("$") === 0 ? fieldPath : "$." + fieldPath,
      write_on: prev.write_on || "ALWAYS",
      missing_policy: prev.missing_policy || null,
      default: prev.default !== undefined ? prev.default : null,
      norm: Array.isArray(prev.norm) ? prev.norm : [],
    };
    state.activeColName = targetCol;
    renderMiddleColumn();
    syncSourcePortLinks();
    pushDraftToDash(false);
  }

  function renderBranch(title, recordsPath, fields, branchKey) {
    var q = (state.searchQuery || "").trim().toLowerCase();
    var filtered = [];
    for (var i = 0; i < fields.length; i++) {
      var f = fields[i];
      if (!q || String(f.path).toLowerCase().indexOf(q) >= 0) {
        filtered.push(f);
      }
    }
    if (q && !filtered.length) return null;

    var branch = el("div", "ivm-branch");
    var isCollapsed = Boolean(state.collapsedBranches[branchKey]);
    var head = el("div", "ivm-branch-head");
    head.setAttribute("data-branch-key", branchKey);
    head.appendChild(el("span", "ivm-branch-title", (isCollapsed ? "▸ " : "▾ ") + title));
    head.appendChild(el("span", "ivm-badge ivm-badge-pill ivm-mono", filtered.length + " trường"));
    head.addEventListener("click", function () {
      state.collapsedBranches[branchKey] = !state.collapsedBranches[branchKey];
      renderTreeOnly();
    });
    branch.appendChild(head);

    if (isCollapsed) return branch;

    var list = el("div", "ivm-src-list");
    for (var j = 0; j < filtered.length; j++) {
      (function (fld) {
        var rpNorm = recordsPath || "$";
        var ruleKey = rpNorm + "::" + fld.path;
        var rulesCount = getFieldRulesFor(recordsPath, fld.path).length;

        var row = el("div", "ivm-src-row");
        row.setAttribute("data-field-path", fld.path);
        row.setAttribute("data-records-path", rpNorm);
        row.addEventListener("mouseenter", function () {
          state.hoveredSrc = { path: normalizePayloadPathKey(fld.path), recordsPath: rpNorm };
          scheduleDrawConnectors();
        });
        row.addEventListener("mouseleave", function () {
          if (
            state.hoveredSrc &&
            state.hoveredSrc.path === normalizePayloadPathKey(fld.path) &&
            state.hoveredSrc.recordsPath === rpNorm
          ) {
            state.hoveredSrc = null;
            scheduleDrawConnectors();
          }
        });
        if (!state.locked) {
          row.draggable = true;
          row.addEventListener("dragstart", function (ev) {
            if (ev.dataTransfer) {
              ev.dataTransfer.setData(
                "application/json",
                JSON.stringify({ path: fld.path, records_path: rpNorm })
              );
              ev.dataTransfer.effectAllowed = "copy";
            }
          });
        }

        var main = el("div", "ivm-src-main");
        main.appendChild(el("span", "ivm-src-name", fld.path));
        if (fld.sample_preview !== undefined && fld.sample_preview !== null) {
          main.appendChild(el("span", "ivm-src-sample", String(fld.sample_preview)));
        }
        main.addEventListener("click", function () {
          openRulesPopup("field", rpNorm, fld.path);
        });
        row.appendChild(main);

        var actions = el("div", "ivm-src-actions");
        actions.appendChild(el("span", typeChipClass(fld.value_type), typeChipLabel(fld.value_type)));

        var ruleBtn = el(
          "button",
          "ivm-btn ivm-btn-xs" + (rulesCount > 0 ? " ivm-btn-soft" : ""),
          rulesCount > 0 ? rulesCount + " luật" : "+ Luật"
        );
        ruleBtn.type = "button";
        ruleBtn.setAttribute("data-field-rule-btn", ruleKey);
        ruleBtn.title = "Mở cửa sổ Luật Validate (Master–Detail) cho trường " + fld.path;
        ruleBtn.addEventListener("click", function (ev) {
          ev.stopPropagation();
          openRulesPopup("field", rpNorm, fld.path);
        });
        actions.appendChild(ruleBtn);

        if (!state.locked) {
          var plusBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-quick-map", "+");
          plusBtn.type = "button";
          plusBtn.setAttribute("data-quick-map", fld.path);
          plusBtn.title = "Gán nhanh vào cột DB đang chọn";
          plusBtn.addEventListener("click", function (ev) {
            ev.stopPropagation();
            assignPayloadFieldToTargetColumn(fld.path, null);
          });
          actions.appendChild(plusBtn);
        }

        var port = el("span", "ivm-port");
        port.setAttribute("data-port-src", fld.path);
        port.setAttribute("data-port-rp", rpNorm);
        actions.appendChild(port);

        row.appendChild(actions);
        list.appendChild(row);
      })(filtered[j]);
    }
    branch.appendChild(list);
    return branch;
  }

  function renderLeftColumn() {
    var host = document.getElementById("ivm-left-host");
    if (!host) return;
    clearNode(host);

    var toolbar = el("div", "ivm-src-toolbar");
    var searchInp = makeInput(state.searchQuery, "Tìm nhanh trường JSON...", "ivm-input", false, "ivm-src-search");
    searchInp.addEventListener("input", function () {
      state.searchQuery = searchInp.value;
      renderTreeOnly();
    });
    toolbar.appendChild(searchInp);

    var collapseBtn = el("button", "ivm-btn ivm-btn-xs", "Thu gọn / Mở rộng");
    collapseBtn.type = "button";
    collapseBtn.id = "ivm-btn-toggle-collapse";
    collapseBtn.addEventListener("click", function () {
      var anyOpen = false;
      var keys = ["root"];
      var arrs = (state.sampleTree && state.sampleTree.array_targets) || [];
      for (var i = 0; i < arrs.length; i++) keys.push("arr_" + i);
      for (var j = 0; j < keys.length; j++) {
        if (!state.collapsedBranches[keys[j]]) anyOpen = true;
      }
      for (var m = 0; m < keys.length; m++) {
        state.collapsedBranches[keys[m]] = anyOpen;
      }
      renderTreeOnly();
    });
    toolbar.appendChild(collapseBtn);
    host.appendChild(toolbar);

    var treeWrap = el("div", "");
    treeWrap.id = "ivm-src-tree-wrap";
    host.appendChild(treeWrap);
    renderTreeOnly();
  }

  function renderTreeOnly() {
    var treeWrap = document.getElementById("ivm-src-tree-wrap");
    if (!treeWrap) return;
    clearNode(treeWrap);

    if (!state.sampleTree) {
      var emptyBox = el("div", "ivm-target-meta-box");
      emptyBox.appendChild(el("div", "ivm-src-sample", "Chưa có JSON mẫu. Chuyển sang tab 1 để chọn mẫu hoặc dán JSON nguồn."));
      var goBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-primary", "Chọn / Dán JSON mẫu");
      goBtn.type = "button";
      goBtn.addEventListener("click", function () {
        setActiveTab("json");
      });
      emptyBox.appendChild(goBtn);
      treeWrap.appendChild(emptyBox);
      syncSourcePortLinks();
      return;
    }
    if (state.sampleTree.parse_error) {
      treeWrap.appendChild(el("div", "ivm-badge ivm-badge-crit", state.sampleTree.parse_error));
      syncSourcePortLinks();
      return;
    }

    var rootBranch = renderBranch(
      "Nhánh gốc (" + (state.sampleTree.root_records_path || "$") + ")",
      "$",
      state.sampleTree.root_fields || [],
      "root"
    );
    if (rootBranch) treeWrap.appendChild(rootBranch);

    var arrs = state.sampleTree.array_targets || [];
    for (var i = 0; i < arrs.length; i++) {
      var arr = arrs[i];
      var ab = renderBranch(
        "Mảng con (" + arr.records_path + ")",
        arr.records_path,
        arr.fields || [],
        "arr_" + i
      );
      if (ab) treeWrap.appendChild(ab);
    }
    syncSourcePortLinks();
  }

  /* ==================== Tab 2 — Card 2: Target DB Dataset Columns ==================== */

  function renderColumnRow(tgt, colSpec, isBk) {
    var colName = colSpec.col_name;
    var fm = tgt.field_mapping || {};
    var spec = normalizeSpecForUi(fm[colName]);
    var isSelected = state.activeColName === colName;

    var rowCls = "ivm-col-row";
    if (spec) rowCls += " ivm-col-row-mapped";
    if (isSelected) rowCls += " ivm-col-row-active";

    var row = el("div", rowCls);
    row.setAttribute("data-col-name", colName);

    row.addEventListener("click", function () {
      state.activeColName = colName;
      renderMiddleColumnRowsOnly();
      renderInspectorCard();
    });
    row.addEventListener("mouseenter", function () {
      state.hoveredColName = colName;
      scheduleDrawConnectors();
    });
    row.addEventListener("mouseleave", function () {
      if (state.hoveredColName === colName) {
        state.hoveredColName = null;
        scheduleDrawConnectors();
      }
    });

    if (!state.locked) {
      row.addEventListener("dragover", function (ev) {
        ev.preventDefault();
        row.classList.add("ivm-col-row-dropover");
      });
      row.addEventListener("dragleave", function () {
        row.classList.remove("ivm-col-row-dropover");
      });
      row.addEventListener("drop", function (ev) {
        ev.preventDefault();
        row.classList.remove("ivm-col-row-dropover");
        var raw = ev.dataTransfer ? ev.dataTransfer.getData("application/json") || ev.dataTransfer.getData("text/plain") : "";
        if (!raw) return;
        var fieldPath = raw;
        try {
          var parsed = JSON.parse(raw);
          if (parsed && parsed.path) fieldPath = parsed.path;
        } catch (_e) {
          // plain text fallback
        }
        assignPayloadFieldToTargetColumn(fieldPath, colName);
      });
    }

    var portCls = "ivm-port";
    if (spec) {
      if (spec.source === "PAYLOAD") portCls += " ivm-port-linked";
      else if (spec.source === "PARENT_REF") portCls += " ivm-port-parent";
      else portCls += " ivm-port-logic";
    }
    var port = el("span", portCls);
    port.setAttribute("data-port-dst", colName);
    row.appendChild(port);

    var meta = el("div", "ivm-col-meta");
    meta.appendChild(el("span", "ivm-col-name", colName));
    if (isBk) meta.appendChild(el("span", "ivm-badge ivm-badge-primary ivm-mono", "BK"));
    if (colSpec.is_required) meta.appendChild(el("span", "ivm-badge ivm-badge-warn", "Bắt buộc"));
    meta.appendChild(el("span", typeChipClass(colSpec.data_type || "STRING"), colSpec.data_type || "STRING"));
    row.appendChild(meta);

    var exprPill = el("div", "ivm-col-expr-pill");
    if (spec) {
      var sInfo = sourceChipInfo(spec.source);
      exprPill.appendChild(el("span", sInfo.cls, sInfo.label));
      var sumTxt = summarizeMappingSpec(spec);
      if (sumTxt) {
        var tEl = el("span", "ivm-col-expr-text", sumTxt);
        tEl.title = sumTxt;
        exprPill.appendChild(tEl);
      }
      if (spec.write_on && spec.write_on !== "ALWAYS") {
        exprPill.appendChild(el("span", "ivm-badge ivm-badge-warn ivm-mono", spec.write_on));
      }
      if (!state.locked) {
        var unlinkBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-icon ivm-btn-danger");
        unlinkBtn.type = "button";
        unlinkBtn.title = "Bỏ ánh xạ cột " + colName;
        unlinkBtn.setAttribute("aria-label", "Bỏ ánh xạ cột " + colName);
        unlinkBtn.appendChild(makeSvgIcon("x"));
        unlinkBtn.addEventListener("click", function (ev) {
          ev.stopPropagation();
          if (tgt.field_mapping) delete tgt.field_mapping[colName];
          renderMiddleColumn();
          syncSourcePortLinks();
          pushDraftToDash(false);
        });
        exprPill.appendChild(unlinkBtn);
      }
    } else {
      exprPill.appendChild(el("span", "ivm-col-unmapped-hint", "Chưa ánh xạ"));
    }
    row.appendChild(exprPill);
    return row;
  }

  function renderMiddleColumnRowsOnly() {
    var colList = document.getElementById("ivm-col-list-wrap");
    if (!colList) return;
    var tgt = state.targets[state.activeTargetIdx];
    var ds = tgt ? findDatasetById(tgt.target_dataset_id) : null;
    if (!tgt || !ds || !Array.isArray(ds.columns)) return;
    clearNode(colList);
    var bkSet = {};
    var bks = tgt.business_key_cols || [];
    for (var b = 0; b < bks.length; b++) bkSet[String(bks[b]).toUpperCase()] = true;
    for (var c = 0; c < ds.columns.length; c++) {
      var colSpec = ds.columns[c];
      colList.appendChild(renderColumnRow(tgt, colSpec, Boolean(bkSet[String(colSpec.col_name).toUpperCase()])));
    }
    var cntBadge = document.getElementById("ivm-mapped-count-badge");
    if (cntBadge) {
      cntBadge.textContent = Object.keys(tgt.field_mapping || {}).length + "/" + ds.columns.length;
    }
    scheduleDrawConnectors();
  }

  function renderMiddleColumn() {
    var host = document.getElementById("ivm-mid-host");
    if (!host) return;
    clearNode(host);

    if (!state.targets.length) {
      var firstDsId = state.meta && state.meta.datasets && state.meta.datasets.length ? state.meta.datasets[0].id : null;
      state.targets.push({
        step_order: 1,
        target_name: "Bảng chính (Master)",
        target_dataset_id: firstDsId,
        records_path: "$",
        write_action_default: "UPSERT",
        business_key_cols: [],
        parent_key_cols: [],
        parent_key_inherit: {},
        field_mapping: {},
        delete_policy_override: null,
        is_enabled: true,
      });
      state.activeTargetIdx = 0;
    }
    if (state.activeTargetIdx >= state.targets.length) {
      state.activeTargetIdx = state.targets.length - 1;
    }

    // 1. Target Stepper Bar (icon-only Add & Delete buttons with hover title)
    var stepper = el("div", "ivm-stepper");
    for (var i = 0; i < state.targets.length; i++) {
      (function (idx, t) {
        var roleTag = idx === 0 ? "Master" : "Detail";
        var pill = el(
          "button",
          "ivm-step-pill" + (idx === state.activeTargetIdx ? " ivm-step-pill-active" : ""),
          (idx + 1) + ". " + (t.target_name || roleTag) + " (" + roleTag + ")"
        );
        pill.type = "button";
        pill.setAttribute("data-target-step", String(idx));
        pill.addEventListener("click", function () {
          state.activeTargetIdx = idx;
          state.activeColName = null;
          renderMiddleColumn();
          syncSourcePortLinks();
        });
        stepper.appendChild(pill);
      })(i, state.targets[i]);
    }
    if (!state.locked) {
      var addTgtBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-icon ivm-btn-soft");
      addTgtBtn.type = "button";
      addTgtBtn.id = "ivm-btn-add-target";
      addTgtBtn.title = "Thêm bảng đích";
      addTgtBtn.setAttribute("aria-label", "Thêm bảng đích");
      addTgtBtn.appendChild(makeSvgIcon("plus"));
      addTgtBtn.addEventListener("click", function () {
        var nextIdx = state.targets.length;
        var arrs = (state.sampleTree && state.sampleTree.array_targets) || [];
        var defPath = arrs.length ? arrs[0].records_path : "$.lines[*]";
        state.targets.push({
          step_order: nextIdx + 1,
          target_name: "Bảng con " + nextIdx,
          target_dataset_id: null,
          records_path: defPath,
          write_action_default: "REPLACE_BY_PARENT_KEY",
          business_key_cols: [],
          parent_key_cols: [],
          parent_key_inherit: {},
          field_mapping: {},
          delete_policy_override: null,
          is_enabled: true,
        });
        state.activeTargetIdx = nextIdx;
        state.activeColName = null;
        renderMiddleColumn();
        syncSourcePortLinks();
        pushDraftToDash(false);
      });
      stepper.appendChild(addTgtBtn);

      if (state.targets.length > 1) {
        var delTgtBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-icon ivm-btn-danger");
        delTgtBtn.type = "button";
        delTgtBtn.id = "ivm-btn-del-target";
        delTgtBtn.title = "Xóa bước này";
        delTgtBtn.setAttribute("aria-label", "Xóa bước này");
        delTgtBtn.appendChild(makeSvgIcon("trash"));
        delTgtBtn.addEventListener("click", function () {
          var removedStep = state.activeTargetIdx + 1;
          state.targets.splice(state.activeTargetIdx, 1);
          if (state.postAction && state.postAction.target_hooks && typeof state.postAction.target_hooks === "object") {
            var oldHooks = state.postAction.target_hooks;
            var nextHooks = {};
            var hKeys = Object.keys(oldHooks);
            for (var hi = 0; hi < hKeys.length; hi++) {
              var stepNum = parseInt(hKeys[hi], 10);
              if (isNaN(stepNum) || stepNum === removedStep) continue;
              var shifted = stepNum > removedStep ? stepNum - 1 : stepNum;
              nextHooks[String(shifted)] = oldHooks[hKeys[hi]];
            }
            state.postAction.target_hooks = nextHooks;
          }
          state.activeTargetIdx = Math.max(0, state.activeTargetIdx - 1);
          state.activeColName = null;
          renderMiddleColumn();
          syncSourcePortLinks();
          pushDraftToDash(false);
        });
        stepper.appendChild(delTgtBtn);
      }
    }
    host.appendChild(stepper);

    var tgt = state.targets[state.activeTargetIdx];
    var ds = findDatasetById(tgt.target_dataset_id);

    // 2. Target Metadata Strip (2-row x 4-col compact aligned header)
    var metaBox = el("div", "ivm-target-meta-box");
    var mg1 = el("div", "ivm-grid-4");

    var nameWrap = el("div", "");
    nameWrap.appendChild(el("span", "ivm-field-lbl", "Tên đích"));
    var tNameInp = makeInput(tgt.target_name || "", "Order Header", "ivm-input", state.locked, "ivm-t-name");
    tNameInp.addEventListener("input", function () {
      tgt.target_name = tNameInp.value;
      pushDraftToDash(false);
    });
    nameWrap.appendChild(tNameInp);

    var dsWrap = el("div", "");
    dsWrap.appendChild(el("span", "ivm-field-lbl", "Dataset đích"));
    var dsOpts = [{ value: "", label: "— Chọn Dataset —" }];
    var allDs = (state.meta && state.meta.datasets) || [];
    for (var d = 0; d < allDs.length; d++) {
      dsOpts.push({ value: String(allDs[d].id), label: allDs[d].code + " — " + allDs[d].name });
    }
    var dsSel = makeSelect(dsOpts, tgt.target_dataset_id || "", "ivm-select", state.locked);
    dsSel.id = "ivm-t-dataset";
    dsSel.addEventListener("change", function () {
      tgt.target_dataset_id = dsSel.value ? parseInt(dsSel.value, 10) : null;
      var nextDs = findDatasetById(tgt.target_dataset_id);
      if (nextDs && Array.isArray(nextDs.business_keys) && (!tgt.business_key_cols || !tgt.business_key_cols.length)) {
        tgt.business_key_cols = nextDs.business_keys.slice();
      }
      state.activeColName = null;
      renderMiddleColumn();
      syncSourcePortLinks();
      pushDraftToDash(false);
    });
    dsWrap.appendChild(dsSel);

    var rpWrap = el("div", "");
    rpWrap.appendChild(el("span", "ivm-field-lbl", "Đường dẫn"));
    var rpInp = makeInput(tgt.records_path || "$", "$ hoặc $.lines[*]", "ivm-input ivm-mono", state.locked, "ivm-t-rpath");
    rpInp.addEventListener("input", function () {
      tgt.records_path = rpInp.value.trim() || "$";
      syncSourcePortLinks();
      pushDraftToDash(false);
    });
    rpWrap.appendChild(rpInp);

    var waWrap = el("div", "");
    waWrap.appendChild(el("span", "ivm-field-lbl", "Chế độ ghi"));
    var waSel = makeSelect(WRITE_ACTION_OPTIONS, tgt.write_action_default || "UPSERT", "ivm-select", state.locked);
    waSel.id = "ivm-t-waction";
    waSel.addEventListener("change", function () {
      tgt.write_action_default = waSel.value;
      pushDraftToDash(false);
    });
    waWrap.appendChild(waSel);

    mg1.appendChild(nameWrap);
    mg1.appendChild(dsWrap);
    mg1.appendChild(rpWrap);
    mg1.appendChild(waWrap);
    metaBox.appendChild(mg1);

    var mg2 = el("div", "ivm-grid-4");
    var bkWrap = el("div", "");
    bkWrap.appendChild(el("span", "ivm-field-lbl", "Khóa BK"));
    var bkInp = makeInput((tgt.business_key_cols || []).join(", "), "ORDER_NO", "ivm-input ivm-mono", state.locked, "ivm-t-bkeys");
    bkInp.addEventListener("input", function () {
      tgt.business_key_cols = bkInp.value.split(",").map(function (s) { return s.trim().toUpperCase(); }).filter(Boolean);
      pushDraftToDash(false);
    });
    bkWrap.appendChild(bkInp);

    var pkWrap = el("div", "");
    pkWrap.appendChild(el("span", "ivm-field-lbl", "Khóa cha FK"));
    var pkInp = makeInput((tgt.parent_key_cols || []).join(", "), "ORDER_ID / ORDER_NO", "ivm-input ivm-mono", state.locked, "ivm-t-pkeys");
    pkInp.addEventListener("input", function () {
      tgt.parent_key_cols = pkInp.value.split(",").map(function (s) { return s.trim().toUpperCase(); }).filter(Boolean);
      pushDraftToDash(false);
    });
    pkWrap.appendChild(pkInp);

    var dpWrap = el("div", "");
    dpWrap.appendChild(el("span", "ivm-field-lbl", "Chính sách xóa"));
    var dpSel = makeSelect(
      [
        { value: "", label: "Theo cấu hình API" },
        { value: "SOFT_DELETE", label: "Xóa mềm" },
        { value: "HARD_DELETE", label: "Xóa cứng" },
      ],
      tgt.delete_policy_override || "",
      "ivm-select",
      state.locked
    );
    dpSel.id = "ivm-t-delpol";
    dpSel.addEventListener("change", function () {
      tgt.delete_policy_override = dpSel.value || null;
      pushDraftToDash(false);
    });
    dpWrap.appendChild(dpSel);

    var hookWrap = el("div", "");
    hookWrap.appendChild(el("span", "ivm-field-lbl", "Hook bước này"));
    var hookOpts = [{ value: "", label: "— Không dùng Hook —" }];
    var hooks = (state.meta && state.meta.hooks) || [];
    for (var h = 0; h < hooks.length; h++) {
      hookOpts.push({ value: hooks[h].code, label: hooks[h].code + " — " + hooks[h].label });
    }
    var curStepKey = String(state.activeTargetIdx + 1);
    var curHook = (state.postAction && state.postAction.target_hooks && state.postAction.target_hooks[curStepKey]) || "";
    var hookSel = makeSelect(hookOpts, curHook, "ivm-select", state.locked);
    hookSel.id = "ivm-t-hook";
    hookSel.addEventListener("change", function () {
      if (!state.postAction.target_hooks) state.postAction.target_hooks = {};
      if (hookSel.value) {
        state.postAction.target_hooks[curStepKey] = hookSel.value;
      } else {
        delete state.postAction.target_hooks[curStepKey];
      }
      pushDraftToDash(false);
    });
    hookWrap.appendChild(hookSel);

    mg2.appendChild(bkWrap);
    mg2.appendChild(pkWrap);
    mg2.appendChild(dpWrap);
    mg2.appendChild(hookWrap);
    metaBox.appendChild(mg2);
    host.appendChild(metaBox);

    // 3. Compact 1-Line DB Columns List
    var mappedCount = Object.keys(tgt.field_mapping || {}).length;
    var totalCols = ds && Array.isArray(ds.columns) ? ds.columns.length : 0;

    var listHead = el("div", "ivm-col-list-head");
    listHead.appendChild(el("span", "ivm-field-lbl", "Danh sách cột vật lý (RECON_DATASET_COL)"));
    var cntBadge = el("span", "ivm-badge ivm-badge-primary ivm-mono", mappedCount + "/" + totalCols);
    cntBadge.id = "ivm-mapped-count-badge";
    listHead.appendChild(cntBadge);
    host.appendChild(listHead);

    if (!ds || !Array.isArray(ds.columns) || !ds.columns.length) {
      host.appendChild(el("div", "ivm-src-sample", "Chọn Dataset đích ở trên để nạp toàn bộ cột vật lý từ RECON_DATASET_COL."));
      renderInspectorCard();
      scheduleDrawConnectors();
      return;
    }

    if (!state.activeColName || !ds.columns.some(function (x) { return x.col_name === state.activeColName; })) {
      state.activeColName = ds.columns[0].col_name;
    }

    var bkSet = {};
    var bks = tgt.business_key_cols || [];
    for (var b = 0; b < bks.length; b++) bkSet[String(bks[b]).toUpperCase()] = true;

    var colListWrap = el("div", "ivm-col-list");
    colListWrap.id = "ivm-col-list-wrap";
    for (var c = 0; c < ds.columns.length; c++) {
      var colSpec = ds.columns[c];
      colListWrap.appendChild(renderColumnRow(tgt, colSpec, Boolean(bkSet[String(colSpec.col_name).toUpperCase()])));
    }
    host.appendChild(colListWrap);
    renderInspectorCard();
    scheduleDrawConnectors();
  }

  /* ==================== Tab 2 — Card 3: Cột đích đang chọn (OIC Inspector) ==================== */

  function renderInspectorCard() {
    var host = document.getElementById("ivm-inspector-host");
    if (!host) return;
    clearNode(host);

    var tgt = state.targets[state.activeTargetIdx];
    var ds = tgt ? findDatasetById(tgt.target_dataset_id) : null;
    if (!tgt || !ds || !Array.isArray(ds.columns) || !ds.columns.length) {
      var emptyBox = el("div", "ivm-inspector-summary");
      emptyBox.appendChild(
        el(
          "div",
          "ivm-src-sample",
          "Chọn Dataset đích ở cột giữa và bấm vào một cột DB để cấu hình 6 nguồn Business Logic, phạm vi ghi (write_on) hoặc công thức EXPR."
        )
      );
      host.appendChild(emptyBox);
      return;
    }

    var colSpec = null;
    for (var i = 0; i < ds.columns.length; i++) {
      if (ds.columns[i].col_name === state.activeColName) {
        colSpec = ds.columns[i];
        break;
      }
    }
    if (!colSpec) {
      colSpec = ds.columns[0];
      state.activeColName = colSpec.col_name;
    }

    var colName = colSpec.col_name;
    var fm = tgt.field_mapping || {};
    var spec = normalizeSpecForUi(fm[colName]);
    var isBk = (tgt.business_key_cols || []).some(function (b) {
      return String(b).toUpperCase() === colName.toUpperCase();
    });

    // Selected column summary header card
    var summary = el("div", "ivm-inspector-summary");
    var topRow = el("div", "ivm-row-between");
    var badgeGrp = el("div", "ivm-row-flex");
    badgeGrp.appendChild(el("span", "ivm-badge ivm-badge-primary ivm-mono", colName));
    badgeGrp.appendChild(el("span", typeChipClass(colSpec.data_type || "STRING"), colSpec.data_type || "STRING"));
    if (isBk) badgeGrp.appendChild(el("span", "ivm-badge ivm-badge-primary ivm-mono", "BK"));
    if (colSpec.is_required) badgeGrp.appendChild(el("span", "ivm-badge ivm-badge-warn", "Bắt buộc"));
    topRow.appendChild(badgeGrp);

    if (!state.locked && spec) {
      var clearBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-danger", "Bỏ ánh xạ");
      clearBtn.type = "button";
      clearBtn.addEventListener("click", function () {
        delete tgt.field_mapping[colName];
        renderMiddleColumn();
        syncSourcePortLinks();
        pushDraftToDash(false);
      });
      topRow.appendChild(clearBtn);
    }
    summary.appendChild(topRow);

    if (colSpec.label && colSpec.label !== colName) {
      summary.appendChild(el("div", "ivm-src-sample", colSpec.label));
    }
    host.appendChild(summary);

    // Core configurator section
    var sec = el("div", "ivm-inspector-section");

    var srcWrap = el("div", "");
    srcWrap.appendChild(el("span", "ivm-field-lbl", "Nguồn giá trị (6 nguồn an toàn)"));
    var curSrc = spec ? spec.source : "";
    var srcSel = makeSelect(SOURCE_OPTIONS, curSrc, "ivm-select", state.locked);
    srcSel.setAttribute("data-col-source", colName);
    srcSel.addEventListener("change", function () {
      var nextSrc = srcSel.value;
      if (!tgt.field_mapping) tgt.field_mapping = {};
      if (!nextSrc) {
        delete tgt.field_mapping[colName];
      } else if (nextSrc === "PAYLOAD") {
        tgt.field_mapping[colName] = { source: "PAYLOAD", path: "$." + colName.toLowerCase(), write_on: "ALWAYS", missing_policy: "KEEP_OLD" };
      } else if (nextSrc === "CONSTANT") {
        tgt.field_mapping[colName] = { source: "CONSTANT", value: "", write_on: "ALWAYS" };
      } else if (nextSrc === "SYSTEM") {
        tgt.field_mapping[colName] = { source: "SYSTEM", system_var: "$now_vn", write_on: "INSERT_ONLY" };
      } else if (nextSrc === "EXPR") {
        tgt.field_mapping[colName] = { source: "EXPR", expr: "", write_on: "ALWAYS" };
      } else if (nextSrc === "LOOKUP_DERIVE") {
        var firstLt = state.meta && state.meta.lookup_types && state.meta.lookup_types.length ? state.meta.lookup_types[0].lookup_type : "";
        tgt.field_mapping[colName] = {
          source: "LOOKUP_DERIVE",
          lookup_derive: { source_kind: "LOOKUP_CODE", source_field: "", lookup_type: firstLt, match_by: "CODE", return_field: "LABEL" },
          write_on: "ALWAYS",
        };
      } else if (nextSrc === "AUTO_KEY") {
        tgt.field_mapping[colName] = { source: "AUTO_KEY", auto_key_kind: "UUIDV7", write_on: "INSERT_ONLY" };
      } else if (nextSrc === "PARENT_REF") {
        tgt.field_mapping[colName] = { source: "PARENT_REF", parent_ref: "$parent.__ID", write_on: "ALWAYS" };
      }
      renderMiddleColumn();
      syncSourcePortLinks();
      pushDraftToDash(false);
    });
    srcWrap.appendChild(srcSel);
    sec.appendChild(srcWrap);

    var woWrap = el("div", "");
    woWrap.appendChild(el("span", "ivm-field-lbl", "Phạm vi ghi (write_on)"));
    var writeOnSel = makeSelect(WRITE_ON_OPTIONS, spec ? spec.write_on || "ALWAYS" : "ALWAYS", "ivm-select", state.locked || !spec);
    writeOnSel.setAttribute("data-col-write-on", colName);
    writeOnSel.addEventListener("change", function () {
      if (!spec) return;
      spec.write_on = writeOnSel.value;
      tgt.field_mapping[colName] = spec;
      renderMiddleColumnRowsOnly();
      pushDraftToDash(false);
    });
    woWrap.appendChild(writeOnSel);
    sec.appendChild(woWrap);

    if (!spec) {
      sec.appendChild(
        el("div", "ivm-src-sample", "Chọn một nguồn giá trị ở trên hoặc kéo-thả trường JSON từ cột trái vào cột DB này.")
      );
      host.appendChild(sec);
      return;
    }

    if (spec.source === "PAYLOAD") {
      var p1 = el("div", "");
      p1.appendChild(el("span", "ivm-field-lbl", "Đường dẫn JSONPath"));
      var pathInp = makeInput(spec.path || "", "order_no hoặc $.order_no", "ivm-input ivm-mono", state.locked);
      pathInp.setAttribute("data-col-path", colName);
      pathInp.addEventListener("input", function () {
        spec.path = pathInp.value;
        tgt.field_mapping[colName] = spec;
        renderMiddleColumnRowsOnly();
        syncSourcePortLinks();
        pushDraftToDash(false);
      });
      p1.appendChild(pathInp);
      sec.appendChild(p1);

      var p2 = el("div", "");
      p2.appendChild(el("span", "ivm-field-lbl", "Xử lý khi thiếu trường (missing_policy)"));
      var missSel = makeSelect(MISSING_POLICY_OPTIONS, spec.missing_policy || "", "ivm-select", state.locked);
      missSel.setAttribute("data-col-missing", colName);
      missSel.addEventListener("change", function () {
        spec.missing_policy = missSel.value || null;
        tgt.field_mapping[colName] = spec;
        pushDraftToDash(false);
      });
      p2.appendChild(missSel);
      sec.appendChild(p2);

      var p3 = el("div", "");
      p3.appendChild(el("span", "ivm-field-lbl", "Giá trị mặc định (nếu thiếu/rỗng)"));
      var defInp = makeInput(
        spec.default !== undefined && spec.default !== null ? spec.default : "",
        "Giá trị mặc định",
        "ivm-input ivm-mono",
        state.locked
      );
      defInp.addEventListener("input", function () {
        spec.default = defInp.value === "" ? null : defInp.value;
        tgt.field_mapping[colName] = spec;
        pushDraftToDash(false);
      });
      p3.appendChild(defInp);
      sec.appendChild(p3);
    } else if (spec.source === "CONSTANT") {
      var cWrap = el("div", "");
      cWrap.appendChild(el("span", "ivm-field-lbl", "Giá trị hằng số cố định"));
      var cInp = makeInput(spec.value !== undefined && spec.value !== null ? spec.value : "", "CONFIRMED", "ivm-input ivm-mono", state.locked);
      cInp.setAttribute("data-col-const", colName);
      cInp.addEventListener("input", function () {
        spec.value = cInp.value;
        tgt.field_mapping[colName] = spec;
        renderMiddleColumnRowsOnly();
        pushDraftToDash(false);
      });
      cWrap.appendChild(cInp);
      sec.appendChild(cWrap);
    } else if (spec.source === "SYSTEM") {
      var sWrap = el("div", "");
      sWrap.appendChild(el("span", "ivm-field-lbl", "Biến hệ thống"));
      var sysSel = makeSelect(SYSTEM_VARS, spec.system_var || "$now_vn", "ivm-select ivm-mono", state.locked);
      sysSel.setAttribute("data-col-sysvar", colName);
      sysSel.addEventListener("change", function () {
        spec.system_var = sysSel.value;
        tgt.field_mapping[colName] = spec;
        renderMiddleColumnRowsOnly();
        pushDraftToDash(false);
      });
      sWrap.appendChild(sysSel);
      sec.appendChild(sWrap);
    } else if (spec.source === "EXPR") {
      var eWrap = el("div", "");
      eWrap.appendChild(el("span", "ivm-field-lbl", "Công thức AST an toàn (Decimal / chuỗi)"));
      var exprTa = el("textarea", "ivm-textarea ivm-mono ivm-inspector-expr-ta");
      exprTa.placeholder = "round(qty * unit_price, 2)";
      exprTa.value = spec.expr || "";
      if (state.locked) exprTa.disabled = true;
      exprTa.setAttribute("data-col-expr", colName);
      exprTa.addEventListener("input", function () {
        spec.expr = exprTa.value;
        tgt.field_mapping[colName] = spec;
        renderMiddleColumnRowsOnly();
        pushDraftToDash(false);
      });
      eWrap.appendChild(exprTa);
      sec.appendChild(eWrap);

      if (!state.locked) {
        var fnWrap = el("div", "");
        fnWrap.appendChild(el("span", "ivm-field-lbl", "Chèn nhanh hàm chuẩn"));
        var fnBar = el("div", "ivm-row-flex");
        var fnSnippets = [
          "round(a * b, 2)",
          "coalesce(a, '0')",
          "concat(a, '-', b)",
          "if_else(a > 0, a, 0)",
          "$parent.__ID",
        ];
        for (var fi = 0; fi < fnSnippets.length; fi++) {
          (function (snip) {
            var chip = el("button", "ivm-fn-chip", snip);
            chip.type = "button";
            chip.addEventListener("click", function () {
              exprTa.value = exprTa.value ? exprTa.value + " " + snip : snip;
              spec.expr = exprTa.value;
              tgt.field_mapping[colName] = spec;
              renderMiddleColumnRowsOnly();
              pushDraftToDash(false);
            });
            fnBar.appendChild(chip);
          })(fnSnippets[fi]);
        }
        fnWrap.appendChild(fnBar);
        sec.appendChild(fnWrap);
      }
    } else if (spec.source === "AUTO_KEY") {
      var akWrap = el("div", "");
      akWrap.appendChild(el("span", "ivm-field-lbl", "Thuật toán sinh khóa"));
      var akSel = makeSelect(
        [
          { value: "UUIDV7", label: "UUIDv7 (36 ký tự sắp xếp theo thời gian)" },
          { value: "ULID", label: "ULID (26 ký tự)" },
          { value: "DB_IDENTITY", label: "DB_IDENTITY (Tự tăng của DB)" },
        ],
        spec.auto_key_kind || "UUIDV7",
        "ivm-select",
        state.locked
      );
      akSel.setAttribute("data-col-autokey", colName);
      akSel.addEventListener("change", function () {
        spec.auto_key_kind = akSel.value;
        tgt.field_mapping[colName] = spec;
        renderMiddleColumnRowsOnly();
        pushDraftToDash(false);
      });
      akWrap.appendChild(akSel);
      sec.appendChild(akWrap);
    } else if (spec.source === "PARENT_REF") {
      var prWrap = el("div", "");
      prWrap.appendChild(el("span", "ivm-field-lbl", "Trường kế thừa từ bảng Cha"));
      var prOpts = getMasterParentRefOptions();
      var curPr = spec.parent_ref || "$parent.__ID";
      if (!prOpts.some(function (o) { return o.value === curPr; })) {
        prOpts.push({ value: curPr, label: curPr });
      }
      var prSel = makeSelect(prOpts, curPr, "ivm-select ivm-mono", state.locked);
      prSel.setAttribute("data-col-parentref", colName);
      prSel.addEventListener("change", function () {
        spec.parent_ref = prSel.value;
        tgt.field_mapping[colName] = spec;
        renderMiddleColumnRowsOnly();
        pushDraftToDash(false);
      });
      prWrap.appendChild(prSel);
      sec.appendChild(prWrap);
    } else if (spec.source === "LOOKUP_DERIVE") {
      var ld = spec.lookup_derive || { source_kind: "LOOKUP_CODE", source_field: "", lookup_type: "", match_by: "CODE", return_field: "LABEL" };

      var lk1 = el("div", "");
      lk1.appendChild(el("span", "ivm-field-lbl", "Nguồn bảng tra cứu"));
      var kindSel = makeSelect(
        [
          { value: "LOOKUP_CODE", label: "Danh mục RECON_LOOKUP_CODE" },
          { value: "DATASET", label: "Bảng Dataset RECON_DS_*" },
        ],
        ld.source_kind || "LOOKUP_CODE",
        "ivm-select",
        state.locked
      );
      kindSel.setAttribute("data-col-ld-kind", colName);
      kindSel.addEventListener("change", function () {
        ld.source_kind = kindSel.value;
        spec.lookup_derive = ld;
        tgt.field_mapping[colName] = spec;
        renderMiddleColumnRowsOnly();
        renderInspectorCard();
        pushDraftToDash(false);
      });
      lk1.appendChild(kindSel);
      sec.appendChild(lk1);

      var lk2 = el("div", "");
      lk2.appendChild(el("span", "ivm-field-lbl", "Trường payload mang mã tra cứu"));
      var srcFieldInp = makeInput(ld.source_field || "", "currency", "ivm-input ivm-mono", state.locked);
      srcFieldInp.setAttribute("data-col-ld-source", colName);
      srcFieldInp.addEventListener("input", function () {
        ld.source_field = srcFieldInp.value;
        spec.lookup_derive = ld;
        tgt.field_mapping[colName] = spec;
        renderMiddleColumnRowsOnly();
        pushDraftToDash(false);
      });
      lk2.appendChild(srcFieldInp);
      sec.appendChild(lk2);

      if ((ld.source_kind || "LOOKUP_CODE") === "LOOKUP_CODE") {
        var lk3 = el("div", "");
        lk3.appendChild(el("span", "ivm-field-lbl", "Loại danh mục (Lookup Type)"));
        var ltOpts = [{ value: "", label: "— Chọn loại danh mục —" }];
        var lts = (state.meta && state.meta.lookup_types) || [];
        for (var l = 0; l < lts.length; l++) {
          ltOpts.push({ value: lts[l].lookup_type, label: lts[l].lookup_type + " — " + (lts[l].type_name || "") });
        }
        var ltSel = makeSelect(ltOpts, ld.lookup_type || "", "ivm-select", state.locked);
        ltSel.setAttribute("data-col-ld-type", colName);
        ltSel.addEventListener("change", function () {
          ld.lookup_type = ltSel.value;
          spec.lookup_derive = ld;
          tgt.field_mapping[colName] = spec;
          renderMiddleColumnRowsOnly();
          pushDraftToDash(false);
        });
        lk3.appendChild(ltSel);
        sec.appendChild(lk3);

        var lk4 = el("div", "");
        lk4.appendChild(el("span", "ivm-field-lbl", "Giá trị trả về"));
        var retSel = makeSelect(
          [
            { value: "LABEL", label: "Trả về Nhãn (LABEL)" },
            { value: "CODE", label: "Trả về Mã (CODE)" },
            { value: "DESCRIPTION", label: "Trả về Mô tả (DESCRIPTION)" },
            { value: "EXTRA_JSON", label: "Trả về Dữ liệu mở rộng (EXTRA_JSON)" },
          ],
          ld.return_field || "LABEL",
          "ivm-select",
          state.locked
        );
        retSel.addEventListener("change", function () {
          ld.return_field = retSel.value;
          spec.lookup_derive = ld;
          tgt.field_mapping[colName] = spec;
          pushDraftToDash(false);
        });
        lk4.appendChild(retSel);
        sec.appendChild(lk4);
      } else {
        var lkDs = el("div", "");
        lkDs.appendChild(el("span", "ivm-field-lbl", "Dataset tra cứu"));
        var dsOpts = [{ value: "", label: "— Chọn Dataset —" }];
        var dss = (state.meta && state.meta.datasets) || [];
        for (var j = 0; j < dss.length; j++) {
          dsOpts.push({ value: dss[j].code, label: dss[j].code + " — " + dss[j].name });
        }
        var dsSel = makeSelect(dsOpts, ld.dataset_code || "", "ivm-select", state.locked);
        dsSel.setAttribute("data-col-ld-ds", colName);
        dsSel.addEventListener("change", function () {
          ld.dataset_code = dsSel.value;
          spec.lookup_derive = ld;
          tgt.field_mapping[colName] = spec;
          renderMiddleColumnRowsOnly();
          pushDraftToDash(false);
        });
        lkDs.appendChild(dsSel);
        sec.appendChild(lkDs);

        var lg2 = el("div", "ivm-grid-2");
        var kcWrap = el("div", "");
        kcWrap.appendChild(el("span", "ivm-field-lbl", "Cột khóa"));
        var keyColInp = makeInput(ld.key_col || "", "KEY_COL", "ivm-input ivm-mono", state.locked);
        keyColInp.addEventListener("input", function () {
          ld.key_col = keyColInp.value.toUpperCase();
          spec.lookup_derive = ld;
          tgt.field_mapping[colName] = spec;
          pushDraftToDash(false);
        });
        kcWrap.appendChild(keyColInp);

        var rcWrap = el("div", "");
        rcWrap.appendChild(el("span", "ivm-field-lbl", "Cột lấy về"));
        var retColInp = makeInput(ld.return_col || "", "RET_COL", "ivm-input ivm-mono", state.locked);
        retColInp.addEventListener("input", function () {
          ld.return_col = retColInp.value.toUpperCase();
          spec.lookup_derive = ld;
          tgt.field_mapping[colName] = spec;
          pushDraftToDash(false);
        });
        rcWrap.appendChild(retColInp);
        lg2.appendChild(kcWrap);
        lg2.appendChild(rcWrap);
        sec.appendChild(lg2);
      }
    }
    host.appendChild(sec);
  }

  function parseNonNegInt(rawText) {
    var s = String(rawText || "").trim();
    if (!/^\d+$/.test(s)) return null;
    return parseInt(s, 10);
  }

  function formatWhenValue(val) {
    if (Array.isArray(val)) return val.join(", ");
    return val !== undefined && val !== null ? String(val) : "";
  }

  function buildWhenCondition(fieldRaw, opRaw, valRaw) {
    var fld = String(fieldRaw || "").trim();
    if (!fld) return null;
    var op = opRaw || "eq";
    var wObj = { field: fld, op: op };
    if (op === "in") {
      wObj.value = String(valRaw || "")
        .split(",")
        .map(function (s) { return s.trim(); })
        .filter(Boolean);
    } else if (op !== "empty" && op !== "not_empty") {
      wObj.value = String(valRaw || "").trim();
    }
    return wObj;
  }

  /* ==================== Master–Detail Validate Rules Popup ==================== */

  function summarizeFieldRule(r, fallbackIdx) {
    var title = r.name || "Luật #" + (fallbackIdx + 1);
    var parts = [];
    if (r.required) parts.push("Bắt buộc");
    if (r.data_type) parts.push(r.data_type);
    if (r.min_value !== undefined && r.min_value !== null) parts.push("min=" + r.min_value);
    if (r.max_value !== undefined && r.max_value !== null) parts.push("max=" + r.max_value);
    if (r.min_length !== undefined && r.min_length !== null) parts.push("minLen=" + r.min_length);
    if (r.max_length !== undefined && r.max_length !== null) parts.push("maxLen=" + r.max_length);
    if (r.regex) parts.push("regex");
    if (r.lookup && r.lookup.lookup_type) parts.push("lookup:" + r.lookup.lookup_type);
    if (r.when && r.when.field) parts.push("khi " + r.when.field + " " + r.when.op + " " + (r.when.value || ""));
    return {
      title: title,
      subtitle: parts.join(" · ") || r.message || "Luật kiểm tra trường",
      actions: Array.isArray(r.apply_on_actions) ? r.apply_on_actions : [],
    };
  }

  function summarizeRecordRule(recKind, rObj, fallbackIdx) {
    var title = rObj.name || (recKind === "referential" ? rObj.field : "Luật #" + (fallbackIdx + 1));
    var sub = "";
    if (recKind === "conditional") {
      sub =
        (rObj.when ? rObj.when.field + " " + rObj.when.op + " " + (rObj.when.value || "") : "") +
        " → [" +
        (rObj.then_required || []).join(", ") +
        "]";
    } else if (recKind === "cross_field") {
      sub = (rObj.left || "") + " " + (rObj.op || "=") + " " + (rObj.right || "");
    } else {
      sub = (rObj.field || "") + " exists_in(" + (rObj.dataset_code || "") + "." + (rObj.key_col || "") + ")";
    }
    return {
      title: title,
      subtitle: sub || rObj.message || "Luật cấp bản ghi",
      actions: Array.isArray(rObj.apply_on_actions) ? rObj.apply_on_actions : [],
    };
  }

  function openRulesPopup(kind, recordsPath, fieldName) {
    ensureSampleTreeCurrent(false);
    state.rulesPopupOpen = true;
    if (kind === "field" && fieldName) {
      state.rulesMode = "field";
      state.rulesTargetField = { recordsPath: recordsPath || "$", field: fieldName };
      var existingFieldRules = getFieldRulesFor(state.rulesTargetField.recordsPath, fieldName);
      state.selectedRuleIdx = existingFieldRules.length > 0 ? existingFieldRules[0].idx : null;
    } else {
      state.rulesMode = "record";
      var nextKind = fieldName || state.rulesRecKind || "conditional";
      if (!fieldName) {
        var order = ["conditional", "cross_field", "referential"];
        for (var k = 0; k < order.length; k++) {
          if (((state.rules && state.rules[order[k]]) || []).length > 0) {
            nextKind = order[k];
            break;
          }
        }
      }
      state.rulesRecKind = nextKind;
      var recList = (state.rules && state.rules[state.rulesRecKind]) || [];
      state.selectedRuleIdx = recList.length > 0 ? 0 : null;
    }
    var overlay = document.getElementById("ivm-rules-overlay");
    if (overlay) overlay.classList.add("ivm-rules-open");
    renderRulesPopup();
  }

  function closeRulesPopup() {
    state.rulesPopupOpen = false;
    state.selectedRuleIdx = null;
    var overlay = document.getElementById("ivm-rules-overlay");
    if (overlay) overlay.classList.remove("ivm-rules-open");
    renderTreeOnly();
    updateRulesTotalBadge();
  }

  function renderRulesPopup() {
    var dialog = document.getElementById("ivm-rules-dialog");
    if (!dialog) return;
    clearNode(dialog);

    // Header
    var head = el("div", "ivm-rules-head");
    var titleGrp = el("div", "ivm-row-flex");
    if (state.rulesMode === "field" && state.rulesTargetField) {
      var fieldExisting = getFieldRulesFor(state.rulesTargetField.recordsPath, state.rulesTargetField.field);
      titleGrp.appendChild(el("span", "ivm-col-title", "Luật Validate — Trường"));
      titleGrp.appendChild(el("span", "ivm-badge ivm-badge-primary ivm-mono", state.rulesTargetField.field));
      titleGrp.appendChild(el("span", "ivm-badge ivm-mono", state.rulesTargetField.recordsPath || "$"));
      titleGrp.appendChild(el("span", "ivm-badge ivm-badge-pill ivm-mono", fieldExisting.length + " luật"));
    } else {
      titleGrp.appendChild(el("span", "ivm-col-title", "Luật cấp bản ghi & Đa trường"));
      var recTabs = [
        { key: "conditional", label: "When / Then", count: ((state.rules && state.rules.conditional) || []).length },
        { key: "cross_field", label: "So sánh chéo & sum(...)", count: ((state.rules && state.rules.cross_field) || []).length },
        { key: "referential", label: "Khóa cha exists_in", count: ((state.rules && state.rules.referential) || []).length },
      ];
      for (var t = 0; t < recTabs.length; t++) {
        (function (rt) {
          var isAct = state.rulesRecKind === rt.key;
          var tBtn = el(
            "button",
            "ivm-step-pill" + (isAct ? " ivm-step-pill-active" : ""),
            rt.label + " (" + rt.count + ")"
          );
          tBtn.type = "button";
          tBtn.setAttribute("data-recrule-kind", rt.key);
          tBtn.addEventListener("click", function () {
            state.rulesRecKind = rt.key;
            var lst = (state.rules && state.rules[rt.key]) || [];
            state.selectedRuleIdx = lst.length > 0 ? 0 : null;
            renderRulesPopup();
          });
          titleGrp.appendChild(tBtn);
        })(recTabs[t]);
      }
    }
    head.appendChild(titleGrp);

    var closeBtn = el("button", "ivm-btn ivm-btn-xs", "Đóng");
    closeBtn.type = "button";
    closeBtn.id = "ivm-rules-close";
    closeBtn.addEventListener("click", closeRulesPopup);
    head.appendChild(closeBtn);
    dialog.appendChild(head);

    // Split Master–Detail body: Left Card = Danh sách luật | Right Card = Thuộc tính luật
    var split = el("div", "ivm-rules-split");

    // Left Card (Master): Rules list + "Tạo mới" button
    var master = el("div", "ivm-rules-master");
    var mHead = el("div", "ivm-rules-master-head");
    var countNow =
      state.rulesMode === "field" && state.rulesTargetField
        ? getFieldRulesFor(state.rulesTargetField.recordsPath, state.rulesTargetField.field).length
        : ((state.rules && state.rules[state.rulesRecKind]) || []).length;
    mHead.appendChild(el("span", "ivm-col-title", "Danh sách luật (" + countNow + ")"));

    if (!state.locked) {
      var newBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-primary");
      newBtn.type = "button";
      newBtn.id = "ivm-rule-btn-new";
      newBtn.appendChild(makeSvgIcon("plus"));
      newBtn.appendChild(el("span", "", "Tạo mới"));
      newBtn.addEventListener("click", function () {
        state.selectedRuleIdx = null;
        renderRulesMasterList();
        renderRulesDetailPane();
      });
      mHead.appendChild(newBtn);
    }
    master.appendChild(mHead);

    var mList = el("div", "ivm-rules-master-list");
    mList.id = "ivm-rules-master-list";
    master.appendChild(mList);

    // Right Card (Detail): Saved properties of selected rule + Lưu / Xóa luật
    var detail = el("div", "ivm-rules-detail");
    detail.id = "ivm-rules-detail";

    split.appendChild(master);
    split.appendChild(detail);
    dialog.appendChild(split);

    renderRulesMasterList();
    renderRulesDetailPane();
  }

  function renderRulesMasterList() {
    var list = document.getElementById("ivm-rules-master-list");
    if (!list) return;
    clearNode(list);

    var entries = [];
    if (state.rulesMode === "field" && state.rulesTargetField) {
      var fEntries = getFieldRulesFor(state.rulesTargetField.recordsPath, state.rulesTargetField.field);
      for (var i = 0; i < fEntries.length; i++) {
        entries.push({
          idx: fEntries[i].idx,
          summary: summarizeFieldRule(fEntries[i].rule, i),
        });
      }
    } else {
      var recItems = (state.rules && state.rules[state.rulesRecKind]) || [];
      for (var j = 0; j < recItems.length; j++) {
        entries.push({
          idx: j,
          summary: summarizeRecordRule(state.rulesRecKind, recItems[j], j),
        });
      }
    }

    if (!entries.length) {
      list.appendChild(
        el(
          "div",
          "ivm-src-sample",
          state.locked ? "Chưa có luật nào được cấu hình." : "Chưa có luật nào. Nhập thông tin bên phải rồi bấm Lưu để tạo luật đầu tiên."
        )
      );
    }

    for (var k = 0; k < entries.length; k++) {
      (function (entry) {
        var isAct = state.selectedRuleIdx === entry.idx;
        var card = el("button", "ivm-rules-mitem" + (isAct ? " ivm-rules-mitem-active" : ""));
        card.type = "button";
        card.setAttribute("data-rule-idx", String(entry.idx));

        var topLine = el("div", "ivm-row-between");
        topLine.appendChild(el("span", "ivm-rules-mitem-title", entry.summary.title));
        if (entry.summary.actions.length) {
          topLine.appendChild(el("span", "ivm-badge ivm-badge-info ivm-mono", entry.summary.actions.join(",")));
        }
        card.appendChild(topLine);
        card.appendChild(el("div", "ivm-src-sample ivm-mono", entry.summary.subtitle));

        card.addEventListener("click", function () {
          state.selectedRuleIdx = entry.idx;
          renderRulesMasterList();
          renderRulesDetailPane();
        });
        list.appendChild(card);
      })(entries[k]);
    }

    if (!state.locked && state.selectedRuleIdx === null && entries.length > 0) {
      var draftCard = el("div", "ivm-rules-mitem ivm-rules-mitem-active");
      draftCard.appendChild(el("span", "ivm-rules-mitem-title", "Luật mới (chưa lưu)"));
      draftCard.appendChild(el("div", "ivm-src-sample", "Nhập thuộc tính bên phải và bấm Lưu"));
      list.appendChild(draftCard);
    }
  }

  function renderRulesDetailPane() {
    var detail = document.getElementById("ivm-rules-detail");
    if (!detail) return;
    clearNode(detail);

    if (state.rulesMode === "field" && state.rulesTargetField) {
      renderFieldRulesDetail(detail, state.rulesTargetField.recordsPath, state.rulesTargetField.field);
    } else {
      renderRecordRulesDetail(detail, state.rulesRecKind || "conditional");
    }
  }

  function renderFieldRulesDetail(container, recordsPath, fieldName) {
    var isEditingExisting =
      state.selectedRuleIdx !== null &&
      Array.isArray(state.rules.fields) &&
      state.selectedRuleIdx >= 0 &&
      state.selectedRuleIdx < state.rules.fields.length;
    var editing = isEditingExisting ? state.rules.fields[state.selectedRuleIdx] : null;

    if (state.locked && !editing) {
      container.appendChild(el("div", "ivm-src-sample", "Chưa có luật nào cho trường " + fieldName + "."));
      return;
    }

    var form = el("div", "ivm-rule-form");

    // Detail Header with Save & Delete buttons
    var head = el("div", "ivm-row-between");
    var titleGrp = el("div", "ivm-row-flex");
    titleGrp.appendChild(
      el("span", "ivm-col-title", editing ? "Thuộc tính luật đã lưu" : "Tạo luật mới cho trường " + fieldName)
    );
    if (editing && editing.name) {
      titleGrp.appendChild(el("span", "ivm-badge ivm-badge-primary ivm-mono", editing.name));
    }
    head.appendChild(titleGrp);

    var headBtns = el("div", "ivm-row-flex");
    var saveBtn = null;
    if (!state.locked) {
      saveBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-primary", "Lưu");
      saveBtn.type = "button";
      saveBtn.id = "ivm-fr-save";
      headBtns.appendChild(saveBtn);

      if (editing) {
        var delBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-danger", "Xóa luật");
        delBtn.type = "button";
        delBtn.id = "ivm-rule-btn-delete";
        delBtn.addEventListener("click", function () {
          state.rules.fields.splice(state.selectedRuleIdx, 1);
          var remaining = getFieldRulesFor(recordsPath, fieldName);
          state.selectedRuleIdx = remaining.length > 0 ? remaining[0].idx : null;
          renderRulesPopup();
          renderTreeOnly();
          updateRulesTotalBadge();
          pushDraftToDash(false);
        });
        headBtns.appendChild(delBtn);
      }
    }
    head.appendChild(headBtns);
    form.appendChild(head);

    var dis = state.locked;

    var g1 = el("div", "ivm-grid-2");
    var nWrap = el("div", "");
    nWrap.appendChild(el("span", "ivm-field-lbl", "Tên luật (tùy chọn)"));
    var nameInp = makeInput(editing ? editing.name : "", "req_order_no", "ivm-input", dis, "ivm-fr-name");
    nWrap.appendChild(nameInp);

    var dtWrap = el("div", "");
    dtWrap.appendChild(el("span", "ivm-field-lbl", "Kiểu dữ liệu"));
    var dtypeSel = makeSelect(
      [
        { value: "", label: "Kiểu (mặc định)" },
        { value: "STRING", label: "STRING" },
        { value: "DECIMAL", label: "DECIMAL" },
        { value: "INTEGER", label: "INTEGER" },
        { value: "DATE", label: "DATE" },
        { value: "DATETIME", label: "DATETIME" },
        { value: "BOOLEAN", label: "BOOLEAN" },
      ],
      editing ? editing.data_type || "" : "",
      "ivm-select",
      dis
    );
    dtypeSel.id = "ivm-fr-dtype";
    dtWrap.appendChild(dtypeSel);
    g1.appendChild(nWrap);
    g1.appendChild(dtWrap);
    form.appendChild(g1);

    var reqWrap = el("label", "ivm-check-inline");
    var reqChk = document.createElement("input");
    reqChk.type = "checkbox";
    reqChk.id = "ivm-fr-required";
    reqChk.disabled = dis;
    reqChk.checked = editing ? Boolean(editing.required) : true;
    reqWrap.appendChild(reqChk);
    reqWrap.appendChild(el("span", "", "Bắt buộc nhập (required)"));
    form.appendChild(reqWrap);

    var g2 = el("div", "ivm-grid-4");
    var minW = el("div", "");
    minW.appendChild(el("span", "ivm-field-lbl", "Giá trị min"));
    var minInp = makeInput(editing && editing.min_value !== undefined && editing.min_value !== null ? editing.min_value : "", "0", "ivm-input ivm-mono", dis, "ivm-fr-min");
    minW.appendChild(minInp);

    var maxW = el("div", "");
    maxW.appendChild(el("span", "ivm-field-lbl", "Giá trị max"));
    var maxInp = makeInput(editing && editing.max_value !== undefined && editing.max_value !== null ? editing.max_value : "", "999999999", "ivm-input ivm-mono", dis, "ivm-fr-max");
    maxW.appendChild(maxInp);

    var mlW = el("div", "");
    mlW.appendChild(el("span", "ivm-field-lbl", "Độ dài min"));
    var minLenInp = makeInput(editing && editing.min_length !== undefined && editing.min_length !== null ? editing.min_length : "", "1", "ivm-input ivm-mono", dis, "ivm-fr-minlen");
    mlW.appendChild(minLenInp);

    var mxlW = el("div", "");
    mxlW.appendChild(el("span", "ivm-field-lbl", "Độ dài max"));
    var maxLenInp = makeInput(editing && editing.max_length !== undefined && editing.max_length !== null ? editing.max_length : "", "255", "ivm-input ivm-mono", dis, "ivm-fr-maxlen");
    mxlW.appendChild(maxLenInp);

    g2.appendChild(minW);
    g2.appendChild(maxW);
    g2.appendChild(mlW);
    g2.appendChild(mxlW);
    form.appendChild(g2);

    var g3 = el("div", "ivm-grid-2");
    var rgW = el("div", "");
    rgW.appendChild(el("span", "ivm-field-lbl", "Biểu thức chính quy (Regex)"));
    var regexInp = makeInput(editing ? editing.regex || "" : "", "^SO-\\d+$", "ivm-input ivm-mono", dis, "ivm-fr-regex");
    rgW.appendChild(regexInp);

    var lkW = el("div", "");
    lkW.appendChild(el("span", "ivm-field-lbl", "Đối chiếu Danh mục Lookup"));
    var ltOpts = [{ value: "", label: "— Không đối chiếu Lookup —" }];
    var lts = (state.meta && state.meta.lookup_types) || [];
    for (var l = 0; l < lts.length; l++) {
      ltOpts.push({ value: lts[l].lookup_type, label: lts[l].lookup_type + " — " + (lts[l].type_name || "") });
    }
    var ltSel = makeSelect(ltOpts, editing && editing.lookup ? editing.lookup.lookup_type : "", "ivm-select", dis);
    ltSel.id = "ivm-fr-lookup";
    lkW.appendChild(ltSel);
    g3.appendChild(rgW);
    g3.appendChild(lkW);
    form.appendChild(g3);

    var actWrap = el("div", "ivm-row-flex");
    actWrap.appendChild(el("span", "ivm-field-lbl", "Áp dụng cho hành động:"));
    var actChecks = {};
    var curActs = editing && Array.isArray(editing.apply_on_actions) ? editing.apply_on_actions : [];
    for (var a = 0; a < ACTION_LIST.length; a++) {
      var ac = ACTION_LIST[a];
      var lbl = el("label", "ivm-check-inline");
      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.value = ac;
      cb.disabled = dis;
      cb.setAttribute("data-fr-action", ac);
      cb.checked = curActs.indexOf(ac) >= 0;
      actChecks[ac] = cb;
      lbl.appendChild(cb);
      lbl.appendChild(el("span", "ivm-mono", ac));
      actWrap.appendChild(lbl);
    }
    form.appendChild(actWrap);

    var wGrid = el("div", "ivm-grid-3");
    var curWhen = editing && editing.when && typeof editing.when === "object" ? editing.when : {};
    var wfW = el("div", "");
    wfW.appendChild(el("span", "ivm-field-lbl", "Điều kiện khi trường"));
    var wFieldInp = makeInput(curWhen.field || "", "status", "ivm-input ivm-mono", dis, "ivm-fr-when-field");
    wfW.appendChild(wFieldInp);

    var woW = el("div", "");
    woW.appendChild(el("span", "ivm-field-lbl", "Toán tử"));
    var wOpSel = makeSelect(CONDITION_OP_OPTIONS, curWhen.op || "eq", "ivm-select", dis);
    wOpSel.id = "ivm-fr-when-op";
    woW.appendChild(wOpSel);

    var wvW = el("div", "");
    wvW.appendChild(el("span", "ivm-field-lbl", "Giá trị điều kiện"));
    var wValInp = makeInput(formatWhenValue(curWhen.value), "CONFIRMED", "ivm-input ivm-mono", dis, "ivm-fr-when-val");
    wvW.appendChild(wValInp);

    wGrid.appendChild(wfW);
    wGrid.appendChild(woW);
    wGrid.appendChild(wvW);
    form.appendChild(wGrid);

    var msgWrap = el("div", "");
    msgWrap.appendChild(el("span", "ivm-field-lbl", "Thông báo lỗi 422 tùy chỉnh"));
    var msgInp = makeInput(editing ? editing.message || "" : "", "Thông báo lỗi riêng cho luật này", "ivm-input", dis, "ivm-fr-message");
    msgWrap.appendChild(msgInp);
    form.appendChild(msgWrap);

    if (saveBtn) {
      saveBtn.addEventListener("click", function () {
        var normRp = !recordsPath || recordsPath === "$" || recordsPath === "$[*]" ? null : recordsPath;
        var newRule = editing ? deepClone(editing) : {};
        newRule.rule_id = editing && editing.rule_id ? editing.rule_id : "r_" + Date.now() + "_" + Math.floor(Math.random() * 999);
        newRule.field = fieldName;
        newRule.required = Boolean(reqChk.checked);
        if (normRp) newRule.records_path = normRp;
        else delete newRule.records_path;
        if (nameInp.value.trim()) newRule.name = nameInp.value.trim();
        else delete newRule.name;
        if (dtypeSel.value) newRule.data_type = dtypeSel.value;
        else delete newRule.data_type;
        if (minInp.value.trim() !== "") newRule.min_value = minInp.value.trim();
        else delete newRule.min_value;
        if (maxInp.value.trim() !== "") newRule.max_value = maxInp.value.trim();
        else delete newRule.max_value;
        var minLenNum = parseNonNegInt(minLenInp.value);
        if (minLenNum !== null) newRule.min_length = minLenNum;
        else delete newRule.min_length;
        var maxLenNum = parseNonNegInt(maxLenInp.value);
        if (maxLenNum !== null) newRule.max_length = maxLenNum;
        else delete newRule.max_length;
        if (regexInp.value.trim()) newRule.regex = regexInp.value.trim();
        else delete newRule.regex;
        if (ltSel.value) {
          var prevLookup = editing && editing.lookup && typeof editing.lookup === "object" ? deepClone(editing.lookup) : {};
          prevLookup.lookup_type = ltSel.value;
          newRule.lookup = prevLookup;
        } else {
          delete newRule.lookup;
        }
        var chosenActs = [];
        for (var k = 0; k < ACTION_LIST.length; k++) {
          if (actChecks[ACTION_LIST[k]].checked) chosenActs.push(ACTION_LIST[k]);
        }
        if (chosenActs.length) newRule.apply_on_actions = chosenActs;
        else delete newRule.apply_on_actions;
        var builtWhen = buildWhenCondition(wFieldInp.value, wOpSel.value, wValInp.value);
        if (builtWhen) newRule.when = builtWhen;
        else delete newRule.when;
        if (msgInp.value.trim()) newRule.message = msgInp.value.trim();
        else delete newRule.message;

        if (!Array.isArray(state.rules.fields)) state.rules.fields = [];
        if (isEditingExisting) {
          state.rules.fields[state.selectedRuleIdx] = newRule;
        } else {
          state.rules.fields.push(newRule);
          state.selectedRuleIdx = state.rules.fields.length - 1;
        }
        renderRulesPopup();
        renderTreeOnly();
        updateRulesTotalBadge();
        pushDraftToDash(false);
      });
    }

    container.appendChild(form);
  }

  function renderRecordRulesDetail(container, recKind) {
    var items = (state.rules && state.rules[recKind]) || [];
    var isEditingExisting =
      state.selectedRuleIdx !== null && state.selectedRuleIdx >= 0 && state.selectedRuleIdx < items.length;
    var editing = isEditingExisting ? items[state.selectedRuleIdx] : null;

    if (state.locked && !editing) {
      container.appendChild(el("div", "ivm-src-sample", "Chưa có luật nào trong nhóm này."));
      return;
    }

    var form = el("div", "ivm-rule-form");
    var head = el("div", "ivm-row-between");
    head.appendChild(el("span", "ivm-col-title", editing ? "Thuộc tính luật đã lưu" : "Tạo luật cấp bản ghi mới"));

    var headBtns = el("div", "ivm-row-flex");
    var saveBtn = null;
    if (!state.locked) {
      saveBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-primary", "Lưu");
      saveBtn.type = "button";
      saveBtn.id = "ivm-rr-add";
      headBtns.appendChild(saveBtn);

      if (editing) {
        var delBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-danger", "Xóa luật");
        delBtn.type = "button";
        delBtn.id = "ivm-rule-btn-delete";
        delBtn.addEventListener("click", function () {
          state.rules[recKind].splice(state.selectedRuleIdx, 1);
          state.selectedRuleIdx = state.rules[recKind].length > 0 ? Math.min(state.selectedRuleIdx, state.rules[recKind].length - 1) : null;
          renderRulesPopup();
          updateRulesTotalBadge();
          pushDraftToDash(false);
        });
        headBtns.appendChild(delBtn);
      }
    }
    head.appendChild(headBtns);
    form.appendChild(head);

    var dis = state.locked;
    var actChecks = {};
    var curActs =
      editing && Array.isArray(editing.apply_on_actions)
        ? editing.apply_on_actions
        : editing
        ? []
        : ["INSERT", "UPDATE"];
    var actRow = el("div", "ivm-row-flex");
    actRow.appendChild(el("span", "ivm-field-lbl", "Áp dụng hành động:"));
    for (var a = 0; a < ACTION_LIST.length; a++) {
      var ac = ACTION_LIST[a];
      var lbl = el("label", "ivm-check-inline");
      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.value = ac;
      cb.disabled = dis;
      cb.checked = curActs.indexOf(ac) >= 0;
      actChecks[ac] = cb;
      lbl.appendChild(cb);
      lbl.appendChild(el("span", "ivm-mono", ac));
      actRow.appendChild(lbl);
    }

    var msgWrap = el("div", "");
    msgWrap.appendChild(el("span", "ivm-field-lbl", "Thông báo lỗi 422 tùy chỉnh"));
    var msgInp = makeInput(editing ? editing.message || "" : "", "Thông báo lỗi tùy chỉnh", "ivm-input", dis, "ivm-rr-msg");
    msgWrap.appendChild(msgInp);

    if (recKind === "conditional") {
      var curWhen = editing && editing.when && typeof editing.when === "object" ? editing.when : {};
      var g1 = el("div", "ivm-grid-2");
      var cnW = el("div", "");
      cnW.appendChild(el("span", "ivm-field-lbl", "Tên luật"));
      var cName = makeInput(editing ? editing.name || "" : "", "cancel_reason_req", "ivm-input ivm-mono", dis, "ivm-rr-cond-name");
      cnW.appendChild(cName);

      var ctW = el("div", "");
      ctW.appendChild(el("span", "ivm-field-lbl", "Trường bắt buộc (ngăn cách dấu phẩy)"));
      var cThen = makeInput(editing && Array.isArray(editing.then_required) ? editing.then_required.join(", ") : "", "cancel_reason", "ivm-input ivm-mono", dis, "ivm-rr-cond-then");
      ctW.appendChild(cThen);
      g1.appendChild(cnW);
      g1.appendChild(ctW);

      var g2 = el("div", "ivm-grid-3");
      var cfW = el("div", "");
      cfW.appendChild(el("span", "ivm-field-lbl", "Trường khi"));
      var cFld = makeInput(curWhen.field || "", "status", "ivm-input ivm-mono", dis, "ivm-rr-cond-field");
      cfW.appendChild(cFld);

      var coW = el("div", "");
      coW.appendChild(el("span", "ivm-field-lbl", "Toán tử"));
      var cOp = makeSelect(CONDITION_OP_OPTIONS, curWhen.op || "eq", "ivm-select", dis);
      coW.appendChild(cOp);

      var cvW = el("div", "");
      cvW.appendChild(el("span", "ivm-field-lbl", "Giá trị điều kiện"));
      var cVal = makeInput(formatWhenValue(curWhen.value), "CANCELLED", "ivm-input ivm-mono", dis, "ivm-rr-cond-val");
      cvW.appendChild(cVal);
      g2.appendChild(cfW);
      g2.appendChild(coW);
      g2.appendChild(cvW);

      form.appendChild(g1);
      form.appendChild(g2);
      form.appendChild(actRow);
      form.appendChild(msgWrap);

      if (saveBtn) {
        saveBtn.addEventListener("click", function () {
          if (!cName.value.trim() || !cFld.value.trim() || !cThen.value.trim()) return;
          var thenList = cThen.value.split(",").map(function (x) { return x.trim(); }).filter(Boolean);
          var acts = ACTION_LIST.filter(function (x) { return actChecks[x].checked; });
          var condWhen = buildWhenCondition(cFld.value, cOp.value, cVal.value);
          if (!condWhen) return;
          var ruleObj = editing ? deepClone(editing) : {};
          ruleObj.name = cName.value.trim();
          ruleObj.when = condWhen;
          ruleObj.then_required = thenList;
          if (acts.length) ruleObj.apply_on_actions = acts;
          else delete ruleObj.apply_on_actions;
          if (msgInp.value.trim()) ruleObj.message = msgInp.value.trim();
          else delete ruleObj.message;

          if (isEditingExisting) {
            state.rules.conditional[state.selectedRuleIdx] = ruleObj;
          } else {
            state.rules.conditional.push(ruleObj);
            state.selectedRuleIdx = state.rules.conditional.length - 1;
          }
          renderRulesPopup();
          updateRulesTotalBadge();
          pushDraftToDash(false);
        });
      }
    } else if (recKind === "cross_field") {
      var cg1 = el("div", "ivm-grid-2");
      var xnW = el("div", "");
      xnW.appendChild(el("span", "ivm-field-lbl", "Tên luật đối chiếu"));
      var xName = makeInput(editing ? editing.name || "" : "", "sum_lines_check", "ivm-input ivm-mono", dis, "ivm-rr-cross-name");
      xnW.appendChild(xName);

      var xtW = el("div", "");
      xtW.appendChild(el("span", "ivm-field-lbl", "Sai số cho phép"));
      var xTol = makeInput(editing && editing.tolerance !== undefined ? editing.tolerance : "0", "0", "ivm-input ivm-mono", dis, "ivm-rr-cross-tol");
      xtW.appendChild(xTol);
      cg1.appendChild(xnW);
      cg1.appendChild(xtW);

      var cg2 = el("div", "ivm-grid-3");
      var xlW = el("div", "");
      xlW.appendChild(el("span", "ivm-field-lbl", "Vế trái"));
      var xLeft = makeInput(editing ? editing.left || "" : "", "total_amount", "ivm-input ivm-mono", dis, "ivm-rr-cross-left");
      xlW.appendChild(xLeft);

      var xoW = el("div", "");
      xoW.appendChild(el("span", "ivm-field-lbl", "So sánh"));
      var xOp = makeSelect(
        [
          { value: "eq", label: "=" },
          { value: "neq", label: "≠" },
          { value: "gte", label: "≥" },
          { value: "gt", label: ">" },
          { value: "lte", label: "≤" },
          { value: "lt", label: "<" },
        ],
        editing ? editing.op || "eq" : "eq",
        "ivm-select",
        dis
      );
      xoW.appendChild(xOp);

      var xrW = el("div", "");
      xrW.appendChild(el("span", "ivm-field-lbl", "Vế phải"));
      var xRight = makeInput(editing ? editing.right || "" : "", "sum(lines.qty * lines.unit_price)", "ivm-input ivm-mono", dis, "ivm-rr-cross-right");
      xrW.appendChild(xRight);
      cg2.appendChild(xlW);
      cg2.appendChild(xoW);
      cg2.appendChild(xrW);

      form.appendChild(cg1);
      form.appendChild(cg2);
      form.appendChild(actRow);
      form.appendChild(msgWrap);

      if (saveBtn) {
        saveBtn.addEventListener("click", function () {
          if (!xName.value.trim() || !xLeft.value.trim() || !xRight.value.trim()) return;
          var acts = ACTION_LIST.filter(function (x) { return actChecks[x].checked; });
          var ruleObj = editing ? deepClone(editing) : {};
          ruleObj.name = xName.value.trim();
          ruleObj.left = xLeft.value.trim();
          ruleObj.op = xOp.value;
          ruleObj.right = xRight.value.trim();
          ruleObj.tolerance = xTol.value.trim() || "0";
          ruleObj.compare_as = editing && editing.compare_as ? editing.compare_as : "AUTO";
          if (acts.length) ruleObj.apply_on_actions = acts;
          else delete ruleObj.apply_on_actions;
          if (msgInp.value.trim()) ruleObj.message = msgInp.value.trim();
          else delete ruleObj.message;

          if (isEditingExisting) {
            state.rules.cross_field[state.selectedRuleIdx] = ruleObj;
          } else {
            state.rules.cross_field.push(ruleObj);
            state.selectedRuleIdx = state.rules.cross_field.length - 1;
          }
          renderRulesPopup();
          updateRulesTotalBadge();
          pushDraftToDash(false);
        });
      }
    } else {
      var rg = el("div", "ivm-grid-3");
      var rfW = el("div", "");
      rfW.appendChild(el("span", "ivm-field-lbl", "Trường khóa ngoại"));
      var rFld = makeInput(editing ? editing.field || "" : "", "order_no", "ivm-input ivm-mono", dis, "ivm-rr-ref-field");
      rfW.appendChild(rFld);

      var rdW = el("div", "");
      rdW.appendChild(el("span", "ivm-field-lbl", "Dataset cha"));
      var dsOpts = [{ value: "", label: "— Dataset cha —" }];
      var dss = (state.meta && state.meta.datasets) || [];
      for (var i = 0; i < dss.length; i++) dsOpts.push({ value: dss[i].code, label: dss[i].code });
      var rDs = makeSelect(dsOpts, editing ? editing.dataset_code || "" : "", "ivm-select ivm-mono", dis);
      rDs.id = "ivm-rr-ref-ds";
      rdW.appendChild(rDs);

      var rkW = el("div", "");
      rkW.appendChild(el("span", "ivm-field-lbl", "Cột khóa cha"));
      var rKey = makeInput(editing ? editing.key_col || "" : "", "ORDER_NO", "ivm-input ivm-mono", dis, "ivm-rr-ref-key");
      rkW.appendChild(rKey);
      rg.appendChild(rfW);
      rg.appendChild(rdW);
      rg.appendChild(rkW);

      form.appendChild(rg);
      form.appendChild(actRow);
      form.appendChild(msgWrap);

      if (saveBtn) {
        saveBtn.addEventListener("click", function () {
          if (!rFld.value.trim() || !rDs.value || !rKey.value.trim()) return;
          var acts = ACTION_LIST.filter(function (x) { return actChecks[x].checked; });
          var ruleObj = editing ? deepClone(editing) : {};
          ruleObj.field = rFld.value.trim();
          ruleObj.dataset_code = rDs.value;
          ruleObj.key_col = rKey.value.trim().toUpperCase();
          ruleObj.exclude_deleted = editing ? editing.exclude_deleted !== false : true;
          if (acts.length) ruleObj.apply_on_actions = acts;
          else delete ruleObj.apply_on_actions;
          if (msgInp.value.trim()) ruleObj.message = msgInp.value.trim();
          else delete ruleObj.message;

          if (isEditingExisting) {
            state.rules.referential[state.selectedRuleIdx] = ruleObj;
          } else {
            state.rules.referential.push(ruleObj);
            state.selectedRuleIdx = state.rules.referential.length - 1;
          }
          renderRulesPopup();
          updateRulesTotalBadge();
          pushDraftToDash(false);
        });
      }
    }
    container.appendChild(form);
  }

  /* ==================== Tab 4: Tùy biến Response Template (Master–Detail) ==================== */

  function getMasterDatasetInfo() {
    var masterTgt = state.targets && state.targets.length > 0 ? state.targets[0] : null;
    var masterDs = masterTgt ? findDatasetById(masterTgt.target_dataset_id) : null;
    return { target: masterTgt, dataset: masterDs };
  }

  function buildDynamicResponseVarGroups() {
    var groups = [];
    var mInfo = getMasterDatasetInfo();
    var masterTgt = mInfo.target;
    var masterDs = mInfo.dataset;

    // 1. Cột thực tế từ bảng Master trong DB (đọc tự động từ RECON_DATASET_COL sau khi ghi)
    var masterItems = [
      {
        token: "{{$master[0].__ID}}",
        hint: "Khóa tự sinh __ID trong CSDL của bản ghi Master vừa ghi",
      },
    ];
    if (masterDs && Array.isArray(masterDs.columns)) {
      var seenCol = { __ID: true };
      for (var ci = 0; ci < masterDs.columns.length; ci++) {
        var col = masterDs.columns[ci];
        var cname = String(col.col_name || "").trim().toUpperCase();
        if (!cname || seenCol[cname]) continue;
        seenCol[cname] = true;
        masterItems.push({
          token: "{{$master[0]." + cname + "}}",
          hint: "Cột DB " + cname + " (" + (col.data_type || "STRING") + ") của bảng Master " + (masterDs.code || ""),
        });
      }
    }
    groups.push({
      title: masterDs
        ? "Cột DB Master (" + masterDs.code + " — đọc thực sau ghi)"
        : "Cột DB Master ($master[0].* — chọn Dataset Master ở Tab 2)",
      items: masterItems,
    });

    // 2. Trường Payload JSON gửi lên ($request.*)
    var reqItems = [];
    var rootFields = (state.sampleTree && Array.isArray(state.sampleTree.root_fields) && state.sampleTree.root_fields) || [];
    for (var ri = 0; ri < rootFields.length && reqItems.length < 16; ri++) {
      var rf = rootFields[ri];
      if (!rf || !rf.path || rf.value_type === "array" || rf.value_type === "object") continue;
      reqItems.push({
        token: "{{$request." + rf.path + "}}",
        hint: "Trường '" + rf.path + "' đọc trực tiếp từ JSON gửi lên",
      });
    }
    if (reqItems.length > 0) {
      groups.push({
        title: "Payload JSON gửi lên ($request.*)",
        items: reqItems,
      });
    }

    // 3. Kết quả thực thi & bộ đếm từng bảng đích ($result.*, $targets[*])
    var resItems = [
      { token: "{{$result.inserted}}", hint: "Tổng số dòng thêm mới" },
      { token: "{{$result.updated}}", hint: "Tổng số dòng cập nhật" },
      { token: "{{$result.deleted}}", hint: "Tổng số dòng đã xóa" },
      { token: "{{$result.batch_id}}", hint: "Mã lô nạp RECON_INGEST_BATCH.ID" },
      { token: "{{$result.log_id}}", hint: "Mã nhật ký RECON_INBOUND_API_LOG.ID" },
      { token: "{{$result.status}}", hint: "Trạng thái xử lý (APPLIED / ACCEPTED / ...)" },
      { token: "{{$result.duplicate}}", hint: "Cờ trùng Idempotency-Key (true/false)" },
    ];
    for (var ti = 0; ti < state.targets.length; ti++) {
      var tObj = state.targets[ti];
      var tLbl = (tObj && tObj.target_name) || "Bước " + (ti + 1);
      resItems.push({
        token: "{{$targets[" + ti + "].inserted}}",
        hint: "Số dòng thêm mới ở bước " + (ti + 1) + " (" + tLbl + ")",
      });
      resItems.push({
        token: "{{$targets[" + ti + "].updated}}",
        hint: "Số dòng cập nhật ở bước " + (ti + 1) + " (" + tLbl + ")",
      });
      resItems.push({
        token: "{{$targets[" + ti + "].deleted}}",
        hint: "Số dòng đã xóa ở bước " + (ti + 1) + " (" + tLbl + ")",
      });
    }
    groups.push({
      title: "Kết quả ghi & Bảng đích ($result.*, $targets[*])",
      items: resItems,
    });

    // 4. Lỗi kiểm tra & thông tin hệ thống ($error.*, $system.*)
    groups.push({
      title: "Lỗi & Hệ thống ($error.*, $system.*)",
      items: [
        { token: "{{$error.code}}", hint: "Mã lỗi hệ thống (422 / 409)" },
        { token: "{{$error.message}}", hint: "Thông báo lỗi tiếng Việt" },
        { token: "{{$error.errors}}", hint: "Danh sách chi tiết lỗi theo từng trường" },
        { token: "{{$system.now_vn}}", hint: "Thời điểm phản hồi theo giờ Việt Nam (ISO 8601)" },
        { token: "{{$system.idempotency_key}}", hint: "Giá trị Idempotency-Key của request" },
        { token: "{{$system.duration_ms}}", hint: "Thời gian xử lý tính bằng mili giây" },
      ],
    });
    return groups;
  }

  function pickMasterHighlightCol() {
    var mInfo = getMasterDatasetInfo();
    var tgt = mInfo.target;
    var ds = mInfo.dataset;
    if (tgt && tgt.field_mapping && typeof tgt.field_mapping === "object") {
      var fmKeys = Object.keys(tgt.field_mapping);
      for (var i = 0; i < fmKeys.length; i++) {
        var sp = normalizeSpecForUi(tgt.field_mapping[fmKeys[i]]);
        if (sp && sp.source === "AUTO_KEY") {
          return String(fmKeys[i]).toUpperCase();
        }
      }
    }
    if (tgt && Array.isArray(tgt.business_key_cols) && tgt.business_key_cols.length > 0) {
      return String(tgt.business_key_cols[0]).toUpperCase();
    }
    if (ds && Array.isArray(ds.columns) && ds.columns.length > 0) {
      return String(ds.columns[0].col_name || "").toUpperCase();
    }
    return null;
  }

  function buildSampleResponsePreset(method, outcome) {
    if (outcome === "VALIDATION_FAILED") {
      return {
        http_status: 422,
        headers: {},
        body_template: {
          responseCode: "E422",
          message: "{{$error.message}}",
          errors: "{{$error.errors}}",
        },
      };
    }
    if (outcome === "CONFLICT") {
      return {
        http_status: 409,
        headers: {},
        body_template: {
          responseCode: "E409",
          message: "{{$error.message}}",
          log_id: "{{$result.log_id}}",
        },
      };
    }
    if (outcome === "DUPLICATE") {
      return {
        http_status: 200,
        headers: {},
        body_template: {
          responseCode: "DUP",
          duplicate: "{{$result.duplicate}}",
          log_id: "{{$result.log_id}}",
          batch_id: "{{$result.batch_id}}",
        },
      };
    }
    if (outcome === "ASYNC_ACCEPTED") {
      return {
        http_status: 202,
        headers: {},
        body_template: {
          responseCode: "02",
          status: "ACCEPTED",
          tracking_id: "{{$result.log_id}}",
          received_at: "{{$system.now_vn}}",
        },
      };
    }
    if (method === "DELETE") {
      return {
        http_status: 200,
        headers: {},
        body_template: {
          responseCode: "00",
          message: "Đã xóa dữ liệu thành công",
          deleted_rows: "{{$result.deleted}}",
        },
      };
    }
    if (method === "PUT" || method === "PATCH") {
      return {
        http_status: 200,
        headers: {},
        body_template: {
          responseCode: "00",
          message: "Cập nhật thành công",
          updated_rows: "{{$result.updated}}",
          batch_id: "{{$result.batch_id}}",
        },
      };
    }
    var dataObj = { id: "{{$master[0].__ID}}" };
    var highlightCol = pickMasterHighlightCol();
    if (highlightCol && highlightCol !== "__ID") {
      dataObj[highlightCol.toLowerCase()] = "{{$master[0]." + highlightCol + "}}";
    }
    dataObj.inserted = "{{$result.inserted}}";
    dataObj.batch_id = "{{$result.batch_id}}";
    return {
      http_status: 201,
      headers: { "X-Record-Id": "{{$master[0].__ID}}" },
      body_template: {
        responseCode: "00",
        message: "Tiếp nhận thành công",
        data: dataObj,
      },
    };
  }

  function renderResponseTemplatesTab() {
    var host = document.getElementById("ivm-response-host");
    if (!host) return;
    clearNode(host);

    if (!state.postAction.response_templates || typeof state.postAction.response_templates !== "object") {
      state.postAction.response_templates = {};
    }
    var tplMap = state.postAction.response_templates;
    var keys = Object.keys(tplMap).sort();

    if (state.selectedRespKey !== null && !tplMap[state.selectedRespKey]) {
      state.selectedRespKey = keys.length > 0 ? keys[0] : null;
    }

    // Left Card (Master): Danh sách mẫu phản hồi theo (Method × Outcome)
    var leftCard = el("div", "ivm-json-card");
    var leftHead = el("div", "ivm-rules-master-head");
    leftHead.appendChild(el("span", "ivm-col-title", "Mẫu phản hồi (" + keys.length + ")"));
    if (!state.locked) {
      var newBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-primary");
      newBtn.type = "button";
      newBtn.id = "ivm-resp-btn-new";
      newBtn.appendChild(makeSvgIcon("plus"));
      newBtn.appendChild(el("span", "", "Tạo mới"));
      newBtn.addEventListener("click", function () {
        state.selectedRespKey = null;
        renderResponseTemplatesTab();
      });
      leftHead.appendChild(newBtn);
    }
    leftCard.appendChild(leftHead);

    var mList = el("div", "ivm-rules-master-list");
    mList.id = "ivm-resp-master-list";
    if (!keys.length) {
      mList.appendChild(
        el(
          "div",
          "ivm-empty-hint",
          "Chưa có mẫu phản hồi tùy biến (đang dùng khung mặc định ReconHub). Tạo mẫu bên phải để tùy biến theo từng Method và trạng thái."
        )
      );
    }
    for (var i = 0; i < keys.length; i++) {
      (function (k) {
        var sp = tplMap[k] || {};
        var parts = k.split(":");
        var mLbl = parts[0] || "*";
        var oLbl = parts[1] || "SUCCESS";
        var isAct = state.selectedRespKey === k;
        var item = el("button", "ivm-rules-mitem" + (isAct ? " ivm-rules-mitem-active" : ""));
        item.type = "button";
        item.setAttribute("data-resp-key", k);

        var topLine = el("div", "ivm-row-between");
        var leftBadges = el("div", "ivm-row-flex");
        leftBadges.appendChild(el("span", "ivm-badge ivm-badge-primary ivm-mono", mLbl));
        leftBadges.appendChild(el("span", "ivm-rules-mitem-title ivm-mono", oLbl));
        topLine.appendChild(leftBadges);
        if (sp.http_status) {
          topLine.appendChild(el("span", "ivm-badge ivm-badge-ok ivm-mono", "HTTP " + sp.http_status));
        }
        item.appendChild(topLine);

        var hdrCnt = sp.headers && typeof sp.headers === "object" ? Object.keys(sp.headers).length : 0;
        var subParts = [];
        if (sp.body_template) subParts.push("Body JSON tùy biến");
        else subParts.push("Body mặc định");
        if (hdrCnt > 0) subParts.push(hdrCnt + " header");
        item.appendChild(el("div", "ivm-src-sample", subParts.join(" · ")));

        item.addEventListener("click", function () {
          state.selectedRespKey = k;
          renderResponseTemplatesTab();
        });
        mList.appendChild(item);
      })(keys[i]);
    }
    if (!state.locked && state.selectedRespKey === null && keys.length > 0) {
      var draftCard = el("div", "ivm-rules-mitem ivm-rules-mitem-active");
      draftCard.appendChild(el("span", "ivm-rules-mitem-title", "Mẫu mới (chưa lưu)"));
      draftCard.appendChild(el("div", "ivm-src-sample", "Chọn Method & Trạng thái bên phải rồi bấm Lưu"));
      mList.appendChild(draftCard);
    }
    leftCard.appendChild(mList);

    // Right Card (Detail): Thuộc tính mẫu Response đang chọn
    var rightCard = el("div", "ivm-json-card");
    var isEditing = state.selectedRespKey !== null && Boolean(tplMap[state.selectedRespKey]);
    var curSpec = isEditing ? tplMap[state.selectedRespKey] : null;
    var curParts = isEditing ? state.selectedRespKey.split(":") : ["POST", "SUCCESS"];
    var curMethod = curParts[0] || "POST";
    var curOutcome = curParts[1] || "SUCCESS";
    var dis = state.locked;

    var rightHead = el("div", "ivm-rules-master-head");
    var rTitleGrp = el("div", "ivm-row-flex");
    rTitleGrp.appendChild(
      el("span", "ivm-col-title", isEditing ? "Thuộc tính mẫu phản hồi" : "Tạo mẫu phản hồi tùy biến")
    );
    if (isEditing) {
      rTitleGrp.appendChild(el("span", "ivm-badge ivm-badge-primary ivm-mono", state.selectedRespKey));
    }
    rightHead.appendChild(rTitleGrp);

    var rBtns = el("div", "ivm-row-flex");
    var sampleBtn = null;
    var saveBtn = null;
    if (!dis) {
      sampleBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-soft", "Mẫu gợi ý");
      sampleBtn.type = "button";
      sampleBtn.id = "ivm-resp-btn-sample";
      rBtns.appendChild(sampleBtn);

      saveBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-primary", "Lưu");
      saveBtn.type = "button";
      saveBtn.id = "ivm-resp-btn-save";
      rBtns.appendChild(saveBtn);

      if (isEditing) {
        var delBtn = el("button", "ivm-btn ivm-btn-xs ivm-btn-danger", "Xóa mẫu");
        delBtn.type = "button";
        delBtn.id = "ivm-resp-btn-delete";
        delBtn.addEventListener("click", function () {
          delete state.postAction.response_templates[state.selectedRespKey];
          var rem = Object.keys(state.postAction.response_templates).sort();
          state.selectedRespKey = rem.length > 0 ? rem[0] : null;
          updateResponseTabBadge();
          renderResponseTemplatesTab();
          pushDraftToDash(true);
        });
        rBtns.appendChild(delBtn);
      }
    }
    rightHead.appendChild(rBtns);
    rightCard.appendChild(rightHead);

    var rightScroll = el("div", "ivm-col-scroll");
    if (dis && !isEditing) {
      rightScroll.appendChild(
        el("div", "ivm-empty-hint", "API này đang dùng phản hồi mặc định của ReconHub (chưa cấu hình mẫu tùy biến).")
      );
      rightCard.appendChild(rightScroll);
      host.appendChild(leftCard);
      host.appendChild(rightCard);
      return;
    }

    var form = el("div", "ivm-rule-form");
    var errSlot = el("div", "ivm-badge ivm-badge-crit");
    errSlot.id = "ivm-resp-err";
    errSlot.style.display = "none";
    form.appendChild(errSlot);

    var topG = el("div", "ivm-grid-3");
    var mW = el("div", "");
    mW.appendChild(el("span", "ivm-field-lbl", "Phương thức HTTP"));
    var mSel = makeSelect(RESP_METHOD_OPTIONS, curMethod, "ivm-select ivm-mono", dis);
    mSel.id = "ivm-resp-method";
    mW.appendChild(mSel);

    var oW = el("div", "");
    oW.appendChild(el("span", "ivm-field-lbl", "Trạng thái kết quả (Outcome)"));
    var oSel = makeSelect(RESP_OUTCOME_OPTIONS, curOutcome, "ivm-select", dis);
    oSel.id = "ivm-resp-outcome";
    oW.appendChild(oSel);

    var sW = el("div", "");
    sW.appendChild(el("span", "ivm-field-lbl", "Mã HTTP Status (200..599)"));
    var stInp = makeInput(
      curSpec && curSpec.http_status !== undefined && curSpec.http_status !== null ? curSpec.http_status : "",
      "200 / 201 / 422 (để trống = mặc định)",
      "ivm-input ivm-mono",
      dis,
      "ivm-resp-status"
    );
    sW.appendChild(stInp);

    topG.appendChild(mW);
    topG.appendChild(oW);
    topG.appendChild(sW);
    form.appendChild(topG);

    var bodyW = el("div", "");
    bodyW.appendChild(el("span", "ivm-field-lbl", "Body JSON Template (dùng {{$master[0].__ID}}, {{$request.*}}, {{$result.*}}, {{$error.*}})"));
    var bodyTa = el("textarea", "ivm-textarea ivm-mono ivm-resp-body-ta");
    bodyTa.id = "ivm-resp-body-ta";
    bodyTa.disabled = dis;
    bodyTa.placeholder = '{\n  "responseCode": "00",\n  "id": "{{$master[0].__ID}}",\n  "inserted": "{{$result.inserted}}"\n}';
    bodyTa.value =
      curSpec && curSpec.body_template !== undefined && curSpec.body_template !== null
        ? JSON.stringify(curSpec.body_template, null, 2)
        : "";
    bodyW.appendChild(bodyTa);
    form.appendChild(bodyW);

    if (!dis) {
      var chipWrap = el("div", "ivm-resp-var-wrap");
      chipWrap.appendChild(
        el(
          "span",
          "ivm-field-lbl",
          "Chèn nhanh biến ngữ cảnh động (tự động đọc từ cột bảng Master DB & JSON mẫu của API này)"
        )
      );
      var varGroups = buildDynamicResponseVarGroups();
      var groupsBox = el("div", "ivm-resp-var-groups");
      groupsBox.id = "ivm-resp-var-groups";
      for (var gi = 0; gi < varGroups.length; gi++) {
        var grp = varGroups[gi];
        var gDiv = el("div", "ivm-resp-var-group");
        gDiv.appendChild(el("div", "ivm-resp-var-group-title", grp.title));
        var chipBar = el("div", "ivm-row-flex");
        for (var ci2 = 0; ci2 < grp.items.length; ci2++) {
          (function (item) {
            var ch = el("button", "ivm-fn-chip", item.token);
            ch.type = "button";
            ch.title = item.hint || item.token;
            ch.setAttribute("data-resp-var", item.token);
            ch.addEventListener("click", function () {
              var pos = typeof bodyTa.selectionStart === "number" ? bodyTa.selectionStart : bodyTa.value.length;
              var endPos = typeof bodyTa.selectionEnd === "number" ? bodyTa.selectionEnd : pos;
              bodyTa.value = bodyTa.value.slice(0, pos) + item.token + bodyTa.value.slice(endPos);
              bodyTa.focus();
            });
            chipBar.appendChild(ch);
          })(grp.items[ci2]);
        }
        gDiv.appendChild(chipBar);
        groupsBox.appendChild(gDiv);
      }
      chipWrap.appendChild(groupsBox);
      form.appendChild(chipWrap);
    }

    var hdrW = el("div", "");
    hdrW.appendChild(el("span", "ivm-field-lbl", "Response Headers tùy chọn (JSON object, vd {\"X-Record-Id\": \"{{$master[0].__ID}}\"})"));
    var hdrTa = el("textarea", "ivm-textarea ivm-mono ivm-resp-headers-ta");
    hdrTa.id = "ivm-resp-headers-ta";
    hdrTa.disabled = dis;
    hdrTa.placeholder = '{"X-Record-Id": "{{$master[0].__ID}}"}';
    hdrTa.value =
      curSpec && curSpec.headers && Object.keys(curSpec.headers).length
        ? JSON.stringify(curSpec.headers, null, 2)
        : "";
    hdrW.appendChild(hdrTa);
    form.appendChild(hdrW);

    if (sampleBtn) {
      sampleBtn.addEventListener("click", function () {
        var preset = buildSampleResponsePreset(mSel.value, oSel.value);
        stInp.value = String(preset.http_status);
        bodyTa.value = JSON.stringify(preset.body_template, null, 2);
        hdrTa.value = Object.keys(preset.headers).length ? JSON.stringify(preset.headers, null, 2) : "";
        errSlot.style.display = "none";
      });
    }

    if (saveBtn) {
      saveBtn.addEventListener("click", function () {
        errSlot.style.display = "none";
        var newKey = mSel.value + ":" + oSel.value;

        var stVal = null;
        var stRaw = stInp.value.trim();
        if (stRaw !== "") {
          var parsedSt = parseNonNegInt(stRaw);
          if (parsedSt === null || parsedSt < 200 || parsedSt > 599) {
            errSlot.textContent = "Mã HTTP Status phải là số nguyên từ 200 đến 599.";
            errSlot.style.display = "inline-flex";
            return;
          }
          stVal = parsedSt;
        }

        var parsedBody = null;
        var bodyRaw = bodyTa.value.trim();
        if (bodyRaw !== "") {
          try {
            parsedBody = JSON.parse(bodyRaw);
          } catch (_e) {
            errSlot.textContent = "Body JSON Template không đúng cú pháp JSON.";
            errSlot.style.display = "inline-flex";
            return;
          }
          if (parsedBody === null || typeof parsedBody !== "object") {
            errSlot.textContent = "Body JSON Template phải là đối tượng JSON ({...}) hoặc mảng ([...]).";
            errSlot.style.display = "inline-flex";
            return;
          }
        }

        var parsedHeaders = {};
        var hdrRaw = hdrTa.value.trim();
        if (hdrRaw !== "") {
          try {
            var hObj = JSON.parse(hdrRaw);
            if (!hObj || typeof hObj !== "object" || Array.isArray(hObj)) {
              throw new Error("not-object");
            }
            var hKeys = Object.keys(hObj);
            if (hKeys.length > 20) {
              errSlot.textContent = "Tối đa 20 HTTP response header tùy biến.";
              errSlot.style.display = "inline-flex";
              return;
            }
            for (var hi = 0; hi < hKeys.length; hi++) {
              var hk = String(hKeys[hi]).trim();
              var hv = String(hObj[hKeys[hi]]);
              if (!RESP_HEADER_NAME_RE.test(hk)) {
                errSlot.textContent = "Tên header không hợp lệ: " + hk;
                errSlot.style.display = "inline-flex";
                return;
              }
              if (FORBIDDEN_RESP_HEADERS[hk.toLowerCase()]) {
                errSlot.textContent = "Không được ghi đè header hệ thống / bảo mật: " + hk;
                errSlot.style.display = "inline-flex";
                return;
              }
              if (/[\r\n\x00]/.test(hv) || hv.length > 512) {
                errSlot.textContent = "Giá trị header '" + hk + "' không hợp lệ hoặc quá 512 ký tự.";
                errSlot.style.display = "inline-flex";
                return;
              }
              parsedHeaders[hk] = hv;
            }
          } catch (_e2) {
            errSlot.textContent = "Response Headers phải là đối tượng JSON dạng {\"X-Header\": \"giá trị\"}.";
            errSlot.style.display = "inline-flex";
            return;
          }
        }

        if (isEditing && state.selectedRespKey !== newKey) {
          delete state.postAction.response_templates[state.selectedRespKey];
        }
        var specOut = { headers: parsedHeaders };
        if (stVal !== null) specOut.http_status = stVal;
        if (parsedBody !== null) specOut.body_template = parsedBody;
        state.postAction.response_templates[newKey] = specOut;
        state.selectedRespKey = newKey;
        updateResponseTabBadge();
        renderResponseTemplatesTab();
        pushDraftToDash(true);
      });
    }

    rightScroll.appendChild(form);
    rightCard.appendChild(rightScroll);
    host.appendChild(leftCard);
    host.appendChild(rightCard);
  }

  /* ==================== Hydration & Public API ==================== */

  function hydrate(initData) {
    if (!initData || typeof initData !== "object") return;
    if (state.debounceTimer) {
      clearTimeout(state.debounceTimer);
      state.debounceTimer = null;
    }
    state.nonce = initData.nonce || Date.now();
    var myNonce = state.nonce;
    state.locked = Boolean(initData.locked);
    state.apiCode = initData.api_code || "PREVIEW";
    state.deletePolicy = initData.delete_policy || "SOFT_DELETE";
    state.eventVersionCol = initData.event_version_col || null;
    state.actionModeConfig = deepClone(
      initData.action_mode_config || { mode: "PAYLOAD_FIELD", action_field: "action", default_action: "UPSERT" }
    );
    state.rules = deepClone(initData.rules || { records_path: "$", fields: [], conditional: [], cross_field: [], referential: [] });
    if (!Array.isArray(state.rules.fields)) state.rules.fields = [];
    if (!Array.isArray(state.rules.conditional)) state.rules.conditional = [];
    if (!Array.isArray(state.rules.cross_field)) state.rules.cross_field = [];
    if (!Array.isArray(state.rules.referential)) state.rules.referential = [];
    state.targets = deepClone(initData.targets || []);
    state.postAction = deepClone(
      initData.post_action || {
        emit_outbound_event: true,
        event_type: "INBOUND_API_APPLIED",
        pre_write_hook_code: null,
        post_write_hook_code: null,
        target_hooks: {},
        response_templates: {},
      }
    );
    if (!state.postAction.target_hooks) state.postAction.target_hooks = {};
    if (!state.postAction.response_templates || typeof state.postAction.response_templates !== "object") {
      state.postAction.response_templates = {};
    }
    var initRespKeys = Object.keys(state.postAction.response_templates).sort();
    state.selectedRespKey = initRespKeys.length > 0 ? initRespKeys[0] : null;
    state.meta = deepClone(initData.meta || { datasets: [], lookup_types: [], hooks: [] });
    state.presets = deepClone(initData.presets || []);
    state.sampleJson = initData.sample_json || "";
    if (!state.sampleJson && state.presets.length) {
      state.sampleJson = JSON.stringify(state.presets[0].payload, null, 2);
    }
    state.sampleTree = parseSampleJsonToTree(state.sampleJson);
    state.parsedSampleJson = state.sampleJson;
    state.activeTargetIdx = Number(initData.initial_target_idx || 0);
    if (state.activeTargetIdx < 0 || state.activeTargetIdx >= state.targets.length) state.activeTargetIdx = 0;
    state.activeTab = "mapping";
    state.activeColName = null;
    state.searchQuery = "";
    state.collapsedBranches = {};
    state.previewMethod = initData.http_method || "POST";
    state.hoveredSrc = null;
    state.hoveredColName = null;
    state.rulesPopupOpen = false;
    state.rulesMode = "field";
    state.rulesTargetField = null;
    state.rulesRecKind = "conditional";
    state.selectedRuleIdx = null;

    var attempts = 0;
    function mountWhenReady() {
      if (state.nonce !== myNonce) return;
      var leftHost = document.getElementById("ivm-left-host");
      var midHost = document.getElementById("ivm-mid-host");
      var jsonHost = document.getElementById("ivm-json-host");
      if (!leftHost || !midHost || !jsonHost) {
        if (attempts < 24) {
          attempts += 1;
          window.requestAnimationFrame(mountWhenReady);
        }
        return;
      }
      var overlay = document.getElementById("ivm-rules-overlay");
      if (overlay) overlay.classList.remove("ivm-rules-open");
      bindModalListeners();
      renderJsonSampleTab();
      renderLeftColumn();
      renderMiddleColumn();
      renderResponseTemplatesTab();
      updateRulesTotalBadge();
      updateResponseTabBadge();
      setActiveTab("mapping");
      syncSourcePortLinks();
      setTimeout(scheduleDrawConnectors, 120);
      setTimeout(scheduleDrawConnectors, 320);
      pushDraftToDash(true);
    }
    window.requestAnimationFrame(mountWhenReady);
  }

  function setPreviewMethod(method) {
    state.previewMethod = String(method || "POST").toUpperCase();
    pushDraftToDash(true);
  }

  window.addEventListener(
    "keydown",
    function (ev) {
      if (ev.key === "Escape" && state.rulesPopupOpen) {
        var ov = document.getElementById("ivm-rules-overlay");
        if (!ov || !ov.isConnected || !ov.classList.contains("ivm-rules-open")) {
          state.rulesPopupOpen = false;
          return;
        }
        ev.preventDefault();
        ev.stopImmediatePropagation();
        ev.stopPropagation();
        closeRulesPopup();
      }
    },
    true
  );

  window.ReconInboundMapper = {
    hydrate: hydrate,
    setPreviewMethod: setPreviewMethod,
    getSnapshot: buildDraftSnapshot,
  };
})();
