/**
 * ReconHub — Visual Webhook Payload Mapper (Clientside Engine & Drag-Drop)
 *
 * Bảo mật & kiến trúc:
 * - 100% DOM chuẩn (document.createElement + textContent / .value / setAttribute).
 * - Tương thích hai chiều với AST của app/engine/webhook_payload.py và
 *   app/engine/webhook_payload_mapper.py.
 * - Mọi thao tác kéo thả, tìm kiếm và chỉnh sửa cây chạy hoàn toàn tại trình duyệt;
 *   chỉ đẩy chuỗi mẫu về Dash (wpm-sync-template-store) sau debounce 250ms hoặc ngay lập tức
 *   khi áp dụng Preset / Import JSON đối tác / đổi chế độ.
 */
(function () {
  'use strict';

  var MAX_PAYLOAD_TEMPLATE_CHARS = 16384;
  var MAX_MAPPER_TREE_DEPTH = 12;
  var MAX_MAPPER_TREE_NODES = 400;
  var DEBOUNCE_MS = 250;

  var VAR_PATH_RE = /^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*$/;
  var STRING_PLACEHOLDER_RE = /\{\{([\s\S]*?)\}\}/g;
  var FULL_PLACEHOLDER_RE = /^\s*\{\{([\s\S]*?)\}\}\s*$/;
  var RAW_SLOT_PREFIX = '__RECONHUB_AST_RAW_SLOT_9f3c7a_';
  var RAW_SLOT_SUFFIX = '__';
  var SVG_NS = 'http://www.w3.org/2000/svg';

  var NODE_TYPE_OPTIONS = [
    { value: 'string', label: 'Chuỗi' },
    { value: 'raw_expr', label: 'Biến giữ kiểu' },
    { value: 'number', label: 'Số' },
    { value: 'boolean', label: 'Đúng/Sai' },
    { value: 'null', label: 'Null' },
    { value: 'object', label: 'Đối tượng {}' },
    { value: 'array', label: 'Mảng []' },
  ];

  var ROOT_TYPE_OPTIONS = [
    { value: 'object', label: 'Đối tượng {}' },
    { value: 'array', label: 'Mảng []' },
    { value: 'raw_expr', label: 'Biến giữ kiểu' },
  ];

  var TYPE_BADGE_MAP = {
    string: { label: 'str', cls: 'wpm-type-str' },
    number: { label: 'num', cls: 'wpm-type-num' },
    boolean: { label: 'bool', cls: 'wpm-type-bool' },
    null: { label: 'null', cls: 'wpm-type-null' },
    object: { label: 'obj', cls: 'wpm-type-obj' },
    array: { label: 'arr', cls: 'wpm-type-arr' },
  };

  var state = {
    sourceTree: [],
    presets: {},
    sampleEventType: 'INGEST_COMPLETED',
    tree: null,
    templateText: '',
    mode: 'visual',
    treeDirty: false,
    compileError: null,
    searchQuery: '',
    collapsedSourcePaths: {},
    collapsedTargetPaths: {},
  };

  var nodeRegistry = [];
  var dragState = null;
  var nodeDragState = null;
  var nodeDropTargetState = null;
  var syncTimer = null;
  var isProgrammaticTextareaSync = false;
  var mountRetryGen = 0;

  var lastFocusedEl = null;
  var lastSelectionStart = null;
  var lastSelectionEnd = null;

  /* ------------------------------------------------------------------------ *
   * 1. Helpers chung & DOM lookup                                            *
   * ------------------------------------------------------------------------ */
  function deepClone(obj) {
    if (obj === null || typeof obj !== 'object') {
      return obj;
    }
    return JSON.parse(JSON.stringify(obj));
  }

  function clearElement(el) {
    if (!el) return;
    while (el.firstChild) {
      el.removeChild(el.firstChild);
    }
  }

  function appendSvgNode(svg, tagName, attrs) {
    var el = document.createElementNS(SVG_NS, tagName);
    var keys = Object.keys(attrs);
    for (var i = 0; i < keys.length; i += 1) {
      el.setAttribute(keys[i], String(attrs[keys[i]]));
    }
    svg.appendChild(el);
    return el;
  }

  function createSvgIcon(iconName) {
    var svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('width', '14');
    svg.setAttribute('height', '14');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '2');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    svg.setAttribute('class', 'wpm-svg-icon');

    if (iconName === 'plus') {
      appendSvgNode(svg, 'path', { d: 'M5 12h14' });
      appendSvgNode(svg, 'path', { d: 'M12 5v14' });
    } else if (iconName === 'braces-plus') {
      appendSvgNode(svg, 'path', { d: 'M7 4H6a2 2 0 0 0-2 2v3a2 2 0 0 1-2 2 2 2 0 0 1 2 2v3a2 2 0 0 0 2 2h1' });
      appendSvgNode(svg, 'path', { d: 'M17 4h1a2 2 0 0 1 2 2v3a2 2 0 0 0 2 2 2 2 0 0 0-2 2v3a2 2 0 0 1-2 2h-1' });
      appendSvgNode(svg, 'path', { d: 'M9 12h6' });
      appendSvgNode(svg, 'path', { d: 'M12 9v6' });
    } else if (iconName === 'expand') {
      appendSvgNode(svg, 'polyline', { points: '15 3 21 3 21 9' });
      appendSvgNode(svg, 'polyline', { points: '9 21 3 21 3 15' });
      appendSvgNode(svg, 'line', { x1: '21', y1: '3', x2: '14', y2: '10' });
      appendSvgNode(svg, 'line', { x1: '3', y1: '21', x2: '10', y2: '14' });
    } else if (iconName === 'chevron-down') {
      appendSvgNode(svg, 'path', { d: 'm6 9 6 6 6-6' });
    } else if (iconName === 'chevron-right') {
      appendSvgNode(svg, 'path', { d: 'm9 18 6-6-6-6' });
    } else if (iconName === 'x') {
      appendSvgNode(svg, 'path', { d: 'M18 6 6 18' });
      appendSvgNode(svg, 'path', { d: 'm6 6 12 12' });
    }

    return svg;
  }

  function getModalRoot() {
    return document.getElementById('wpm-modal-root');
  }

  function isInsideModalRoot(el) {
    if (!el || typeof el.closest !== 'function') return false;
    var root = getModalRoot();
    if (!root) return false;
    return root === el || root.contains(el);
  }

  function findRawTextarea() {
    var el = document.getElementById('wpm-raw-json-input');
    if (!el) return null;
    if (el.tagName === 'TEXTAREA') return el;
    return el.querySelector('textarea');
  }

  function findSourceSearchInput() {
    var el = document.getElementById('wpm-source-search');
    if (!el) return null;
    if (el.tagName === 'INPUT') return el;
    return el.querySelector('input');
  }

  function isElementVisible(el) {
    if (!el || !el.isConnected) return false;
    if (el.closest('.wpm-hidden')) return false;
    return Boolean(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  }

  function normalizePresets(rawPresets) {
    var map = {};
    if (Array.isArray(rawPresets)) {
      for (var i = 0; i < rawPresets.length; i += 1) {
        var item = rawPresets[i];
        if (item && typeof item.key === 'string') {
          map[item.key.trim().toUpperCase()] = item;
        }
      }
    } else if (rawPresets && typeof rawPresets === 'object') {
      var keys = Object.keys(rawPresets);
      for (var k = 0; k < keys.length; k += 1) {
        var key = keys[k];
        if (rawPresets[key]) {
          map[String(key).trim().toUpperCase()] = rawPresets[key];
        }
      }
    }
    return map;
  }

  function setParseNotice(message, isError) {
    var host = document.getElementById('wpm-tree-parse-notice');
    if (!host) return;
    var text = typeof message === 'string' ? message.trim() : '';
    if (!text) {
      host.textContent = '';
      host.classList.add('wpm-hidden');
      host.classList.remove('wpm-parse-notice--error');
      return;
    }
    host.textContent = text;
    host.classList.remove('wpm-hidden');
    host.classList.add('wpm-parse-notice');
    if (isError) {
      host.classList.add('wpm-parse-notice--error');
    } else {
      host.classList.remove('wpm-parse-notice--error');
    }
  }

  function applyModeVisibility(mode) {
    var effMode = mode === 'code' ? 'code' : 'visual';
    var visualPane = document.getElementById('wpm-tree-editor-host');
    var ta = findRawTextarea();
    var codePane = (ta && ta.closest('.wpm-code-wrap')) || ta;

    if (visualPane) {
      if (effMode === 'visual') {
        visualPane.classList.remove('wpm-hidden');
      } else {
        visualPane.classList.add('wpm-hidden');
      }
    }
    if (codePane) {
      if (effMode === 'code') {
        codePane.classList.remove('wpm-hidden');
      } else {
        codePane.classList.add('wpm-hidden');
      }
    }

    var modalRoot = getModalRoot();
    if (modalRoot) {
      modalRoot.setAttribute('data-wpm-mode', effMode);
    }
  }

  function syncTextareaValue(text) {
    var ta = findRawTextarea();
    if (!ta) return;
    var strVal = typeof text === 'string' ? text : '';
    if (ta.value === strVal) return;

    isProgrammaticTextareaSync = true;
    try {
      var syncedViaDash = false;
      if (
        window.dash_clientside &&
        typeof window.dash_clientside.set_props === 'function'
      ) {
        try {
          window.dash_clientside.set_props('wpm-raw-json-input', { value: strVal });
          syncedViaDash = true;
        } catch (_err) {
          syncedViaDash = false;
        }
      }

      if (ta.value !== strVal) {
        var proto = window.HTMLTextAreaElement && window.HTMLTextAreaElement.prototype;
        var desc = proto ? Object.getOwnPropertyDescriptor(proto, 'value') : null;
        if (desc && typeof desc.set === 'function') {
          desc.set.call(ta, strVal);
        } else {
          ta.value = strVal;
        }
        if (!syncedViaDash) {
          ta.dispatchEvent(new Event('input', { bubbles: true }));
          ta.dispatchEvent(new Event('change', { bubbles: true }));
        }
      }
    } finally {
      isProgrammaticTextareaSync = false;
    }
  }

  function emitLatestTemplateNow(templateText, mode, compileErr) {
    if (
      window.dash_clientside &&
      typeof window.dash_clientside.set_props === 'function'
    ) {
      try {
        window.dash_clientside.set_props('wpm-latest-template-store', {
          data: {
            template: typeof templateText === 'string' ? templateText : '',
            mode: mode === 'code' ? 'code' : 'visual',
            compile_error: compileErr || null,
            _ts: Date.now(),
          },
        });
      } catch (_err) {
        // Bỏ qua khi thành phần lưu trữ chưa gắn vào cây Dash
      }
    }
  }

  function emitDashSyncNow(templateText, mode, compileErr) {
    if (
      window.dash_clientside &&
      typeof window.dash_clientside.set_props === 'function'
    ) {
      try {
        window.dash_clientside.set_props('wpm-sync-template-store', {
          data: {
            template: typeof templateText === 'string' ? templateText : '',
            mode: mode === 'code' ? 'code' : 'visual',
            compile_error: compileErr || null,
            _ts: Date.now(),
          },
        });
      } catch (_err) {
        // Bỏ qua khi thành phần lưu trữ chưa gắn vào cây Dash
      }
    }
  }

  function pushTemplateToDash(compiledText, mode, immediate, compileErr) {
    var effMode = mode || state.mode;
    var effErr = compileErr || null;
    if (syncTimer !== null) {
      clearTimeout(syncTimer);
      syncTimer = null;
    }
    if (immediate) {
      emitDashSyncNow(compiledText, effMode, effErr);
      return;
    }
    syncTimer = setTimeout(function () {
      syncTimer = null;
      emitDashSyncNow(compiledText, effMode, effErr);
    }, DEBOUNCE_MS);
  }

  /* ------------------------------------------------------------------------ *
   * 2. Bộ phân tích & biên dịch 2 chiều (Mapper Tree <-> CUSTOM_JSON AST)    *
   * ------------------------------------------------------------------------ */
  function parseFallbackLiteral(rawFb) {
    if (rawFb === '') return '';
    if (rawFb.length >= 2 && rawFb.charAt(0) === "'" && rawFb.charAt(rawFb.length - 1) === "'") {
      return rawFb.slice(1, -1);
    }
    try {
      var parsed = JSON.parse(rawFb);
      if (typeof parsed === 'number' && !Number.isFinite(parsed)) {
        return rawFb;
      }
      return parsed;
    } catch (_err) {
      return rawFb;
    }
  }

  function parsePlaceholderExpr(rawExpr) {
    var expr = String(rawExpr || '').trim();
    if (!expr) {
      throw new Error("Biến mẫu Payload '{{}}' không được để trống.");
    }

    var varPath = expr;
    var hasFallback = false;
    var fbVal = null;

    var pipeIdx = expr.indexOf('|');
    if (pipeIdx !== -1) {
      var pathPart = expr.slice(0, pipeIdx);
      var fbPart = expr.slice(pipeIdx + 1);
      varPath = pathPart.trim();
      hasFallback = true;
      fbVal = parseFallbackLiteral(fbPart.trim());
    }

    if (!VAR_PATH_RE.test(varPath)) {
      throw new Error(
        "Tên biến mẫu Payload '" +
          varPath +
          "' không hợp lệ (chỉ dùng chữ cái, chữ số, gạch dưới và dấu chấm)."
      );
    }

    return {
      var_path: varPath,
      has_fallback: hasFallback,
      fallback: fbVal,
    };
  }

  function isRawSlotString(text, rawSlots) {
    if (typeof text !== 'string' || !rawSlots || !rawSlots.length) return -1;
    if (
      text.indexOf(RAW_SLOT_PREFIX) === 0 &&
      text.slice(-RAW_SLOT_SUFFIX.length) === RAW_SLOT_SUFFIX
    ) {
      var slotStr = text.slice(RAW_SLOT_PREFIX.length, -RAW_SLOT_SUFFIX.length);
      if (/^\d+$/.test(slotStr)) {
        var idx = parseInt(slotStr, 10);
        if (idx >= 0 && idx < rawSlots.length) {
          return idx;
        }
      }
    }
    return -1;
  }

  function validateStringLiteralTokens(text, rawSlots) {
    if (isRawSlotString(text, rawSlots) !== -1) {
      return;
    }
    var stripped = text.replace(STRING_PLACEHOLDER_RE, '');
    if (stripped.indexOf('{{') !== -1 || stripped.indexOf('}}') !== -1) {
      throw new Error("Chuỗi trong mẫu JSON Payload có dấu '{{' hoặc '}}' chưa khớp cặp.");
    }
    STRING_PLACEHOLDER_RE.lastIndex = 0;
    var m = STRING_PLACEHOLDER_RE.exec(text);
    while (m !== null) {
      parsePlaceholderExpr(m[1]);
      m = STRING_PLACEHOLDER_RE.exec(text);
    }
  }

  function validateAstStringPlaceholders(node, rawSlots) {
    if (Array.isArray(node)) {
      for (var i = 0; i < node.length; i += 1) {
        validateAstStringPlaceholders(node[i], rawSlots);
      }
      return;
    }
    if (node !== null && typeof node === 'object') {
      var keys = Object.keys(node);
      for (var k = 0; k < keys.length; k += 1) {
        var key = keys[k];
        validateStringLiteralTokens(key, rawSlots);
        validateAstStringPlaceholders(node[key], rawSlots);
      }
      return;
    }
    if (typeof node === 'string') {
      validateStringLiteralTokens(node, rawSlots);
    }
  }

  function checkBudget(depth, counter) {
    if (depth > MAX_MAPPER_TREE_DEPTH) {
      throw new Error(
        'Cây JSON vượt quá độ sâu tối đa cho phép (' + MAX_MAPPER_TREE_DEPTH + ' cấp).'
      );
    }
    counter.count += 1;
    if (counter.count > MAX_MAPPER_TREE_NODES) {
      throw new Error(
        'Cây JSON vượt quá số lượng nút tối đa cho phép (' + MAX_MAPPER_TREE_NODES + ' nút).'
      );
    }
  }

  function astToMapperTree(node, rawSlots, depth, counter) {
    checkBudget(depth, counter);

    if (Array.isArray(node)) {
      var items = [];
      for (var i = 0; i < node.length; i += 1) {
        items.push(astToMapperTree(node[i], rawSlots, depth + 1, counter));
      }
      return { type: 'array', items: items };
    }

    if (node !== null && typeof node === 'object') {
      var keys = Object.keys(node);
      var children = [];
      for (var k = 0; k < keys.length; k += 1) {
        var key = keys[k];
        children.push({
          key: key,
          node: astToMapperTree(node[key], rawSlots, depth + 1, counter),
        });
      }
      return { type: 'object', children: children };
    }

    if (typeof node === 'string') {
      var slotIdx = isRawSlotString(node, rawSlots);
      if (slotIdx !== -1) {
        var slot = rawSlots[slotIdx];
        return {
          type: 'raw_expr',
          var_path: slot.var_path,
          has_fallback: Boolean(slot.has_fallback),
          fallback: slot.fallback,
        };
      }
      return { type: 'string', value: node };
    }

    if (typeof node === 'boolean') {
      return { type: 'boolean', value: node };
    }

    if (typeof node === 'number') {
      if (!Number.isFinite(node)) {
        throw new Error('Giá trị số trong JSON không được là NaN hoặc Infinity.');
      }
      return { type: 'number', value: node };
    }

    if (node === null) {
      return { type: 'null', value: null };
    }

    return { type: 'string', value: String(node) };
  }

  function parseTemplateToMapperTree(templateText) {
    var cleaned = String(templateText || '').trim();
    if (!cleaned) {
      throw new Error('Mẫu JSON Payload tùy chỉnh không được để trống.');
    }
    if (cleaned.length > MAX_PAYLOAD_TEMPLATE_CHARS) {
      throw new Error(
        'Mẫu JSON Payload vượt quá giới hạn ' + MAX_PAYLOAD_TEMPLATE_CHARS + ' ký tự.'
      );
    }

    var rawSlots = [];
    var outChars = [];
    var inString = false;
    var escaped = false;
    var idx = 0;
    var len = cleaned.length;

    while (idx < len) {
      var ch = cleaned.charAt(idx);
      if (inString) {
        outChars.push(ch);
        if (escaped) {
          escaped = false;
        } else if (ch === '\\') {
          escaped = true;
        } else if (ch === '"') {
          inString = false;
        }
        idx += 1;
        continue;
      }

      if (ch === '"') {
        inString = true;
        outChars.push(ch);
        idx += 1;
        continue;
      }

      if (ch === '{' && idx + 1 < len && cleaned.charAt(idx + 1) === '{') {
        var endIdx = cleaned.indexOf('}}', idx + 2);
        if (endIdx === -1) {
          throw new Error("Mẫu JSON Payload có cặp ngoặc biến '{{' chưa được đóng '}}'.");
        }
        var innerExpr = cleaned.slice(idx + 2, endIdx);
        var parsedSlot = parsePlaceholderExpr(innerExpr);
        var slotNo = rawSlots.length;
        rawSlots.push(parsedSlot);
        outChars.push('"' + RAW_SLOT_PREFIX + slotNo + RAW_SLOT_SUFFIX + '"');
        idx = endIdx + 2;
        continue;
      }

      outChars.push(ch);
      idx += 1;
    }

    var preprocessed = outChars.join('');
    var astRoot;
    try {
      astRoot = JSON.parse(preprocessed);
    } catch (err) {
      throw new Error('Cú pháp mẫu JSON Payload không hợp lệ: ' + (err && err.message ? err.message : 'lỗi phân tích JSON') + '.');
    }

    validateAstStringPlaceholders(astRoot, rawSlots);

    var isRootValid =
      Array.isArray(astRoot) ||
      (astRoot !== null && typeof astRoot === 'object') ||
      isRawSlotString(astRoot, rawSlots) !== -1;
    if (!isRootValid) {
      throw new Error('Mẫu JSON Payload phải là đối tượng JSON ({...}) hoặc mảng JSON ([...]).');
    }

    return astToMapperTree(astRoot, rawSlots, 0, { count: 0 });
  }

  function formatRawExprNode(node) {
    var varPath = String((node && node.var_path) || '').trim();
    if (!varPath || !VAR_PATH_RE.test(varPath)) {
      throw new Error(
        "Đường dẫn biến '" +
          varPath +
          "' không hợp lệ (chỉ dùng chữ cái, chữ số, gạch dưới và dấu chấm)."
      );
    }

    if (!node.has_fallback) {
      return '{{' + varPath + '}}';
    }

    var fb = node.fallback;
    if (typeof fb === 'number' && !Number.isFinite(fb)) {
      throw new Error('Giá trị mặc định dạng số không được là NaN hoặc Infinity.');
    }

    var fbLiteral;
    try {
      fbLiteral = JSON.stringify(fb);
    } catch (_err) {
      throw new Error("Giá trị mặc định cho biến '" + varPath + "' không hợp lệ.");
    }
    if (typeof fbLiteral !== 'string') {
      fbLiteral = 'null';
    }

    if (typeof fb === 'string' && fbLiteral.indexOf('}}') !== -1) {
      fbLiteral = fbLiteral.split('}}').join('\\u007d\\u007d');
    } else if (fbLiteral.indexOf('}}') !== -1) {
      throw new Error("Giá trị mặc định không được chứa chuỗi '}}'.");
    }

    if (fbLiteral.charAt(fbLiteral.length - 1) === '}') {
      return '{{' + varPath + ' | ' + fbLiteral + ' }}';
    }
    return '{{' + varPath + ' | ' + fbLiteral + '}}';
  }

  function repeatSpaces(count) {
    var s = '';
    for (var i = 0; i < count; i += 1) {
      s += ' ';
    }
    return s;
  }

  function compileNode(node, depth, indent, counter) {
    if (!node || typeof node !== 'object') {
      throw new Error('Nút trong cây Mapper phải là đối tượng hợp lệ.');
    }
    checkBudget(depth, counter);

    var nodeType = String(node.type || '').trim().toLowerCase();

    if (nodeType === 'object') {
      var children = Array.isArray(node.children) ? node.children : [];
      if (!children.length) return '{}';

      var childPad = indent > 0 ? repeatSpaces(indent * (depth + 1)) : '';
      var closePad = indent > 0 ? repeatSpaces(indent * depth) : '';
      var lines = [];
      var seenKeys = Object.create(null);

      for (var i = 0; i < children.length; i += 1) {
        var entry = children[i];
        if (!entry || typeof entry.key !== 'string' || !entry.key.trim()) {
          throw new Error('Tên khóa JSON không được để trống.');
        }
        var key = entry.key;
        if (Object.prototype.hasOwnProperty.call(seenKeys, key)) {
          throw new Error("Khóa JSON '" + key + "' bị trùng lặp trong cùng đối tượng.");
        }
        seenKeys[key] = true;
        var escapedKey = JSON.stringify(key);
        var compiledVal = compileNode(entry.node, depth + 1, indent, counter);
        if (indent > 0) {
          lines.push(childPad + escapedKey + ': ' + compiledVal);
        } else {
          lines.push(escapedKey + ': ' + compiledVal);
        }
      }

      if (indent > 0) {
        return '{\n' + lines.join(',\n') + '\n' + closePad + '}';
      }
      return '{' + lines.join(', ') + '}';
    }

    if (nodeType === 'array') {
      var items = Array.isArray(node.items) ? node.items : [];
      if (!items.length) return '[]';

      var itemPad = indent > 0 ? repeatSpaces(indent * (depth + 1)) : '';
      var arrClosePad = indent > 0 ? repeatSpaces(indent * depth) : '';
      var compiledItems = [];

      for (var j = 0; j < items.length; j += 1) {
        var valStr = compileNode(items[j], depth + 1, indent, counter);
        if (indent > 0) {
          compiledItems.push(itemPad + valStr);
        } else {
          compiledItems.push(valStr);
        }
      }

      if (indent > 0) {
        return '[\n' + compiledItems.join(',\n') + '\n' + arrClosePad + ']';
      }
      return '[' + compiledItems.join(', ') + ']';
    }

    if (nodeType === 'string') {
      var textVal = node.value === null || node.value === undefined ? '' : String(node.value);
      return JSON.stringify(textVal);
    }

    if (nodeType === 'raw_expr') {
      return formatRawExprNode(node);
    }

    if (nodeType === 'number') {
      if (typeof node.value !== 'number' || !Number.isFinite(node.value)) {
        throw new Error('Giá trị của nút số phải là số hợp lệ.');
      }
      return JSON.stringify(node.value);
    }

    if (nodeType === 'boolean') {
      return node.value ? 'true' : 'false';
    }

    if (nodeType === 'null') {
      return 'null';
    }

    throw new Error("Kiểu nút không hợp lệ trong cây Mapper: '" + nodeType + "'.");
  }

  function compileMapperTreeToTemplate(treeNode, indent) {
    var effIndent = typeof indent === 'number' ? indent : 2;
    if (!treeNode || typeof treeNode !== 'object') {
      throw new Error('Cây Mapper không hợp lệ.');
    }
    var rootType = String(treeNode.type || '').trim().toLowerCase();
    if (rootType !== 'object' && rootType !== 'array' && rootType !== 'raw_expr') {
      throw new Error(
        'Gốc của mẫu JSON Payload phải là đối tượng, mảng hoặc biểu thức giữ kiểu.'
      );
    }
    return compileNode(treeNode, 0, effIndent, { count: 0 });
  }

  /* ------------------------------------------------------------------------ *
   * 3. Đồng bộ sau mỗi thay đổi trên cây trực quan                           *
   * ------------------------------------------------------------------------ */
  function commitTreeMutation(immediate) {
    if (!state.tree) return;
    state.treeDirty = true;
    var hadCompileError = Boolean(state.compileError);
    try {
      var compiled = compileMapperTreeToTemplate(state.tree, 2);
      state.compileError = null;
      state.templateText = compiled;
      setParseNotice('', false);
      syncTextareaValue(compiled);
      emitLatestTemplateNow(compiled, state.mode, null);
      pushTemplateToDash(compiled, state.mode, Boolean(immediate) || hadCompileError, null);
    } catch (err) {
      var msg =
        err && err.message ? err.message : 'Cây JSON hiện có giá trị chưa hợp lệ.';
      state.compileError = msg;
      setParseNotice(msg, true);
      if (syncTimer !== null) {
        clearTimeout(syncTimer);
        syncTimer = null;
      }
      emitLatestTemplateNow(state.templateText, state.mode, msg);
      emitDashSyncNow(state.templateText, state.mode, msg);
    }
  }

  /* ------------------------------------------------------------------------ *
   * 4. Render Cột trái — Cây trường dữ liệu nguồn (Source Tree)              *
   * ------------------------------------------------------------------------ */
  function filterNodesRecursive(nodes, q) {
    if (!Array.isArray(nodes)) return [];
    if (!q) return nodes;

    var out = [];
    for (var i = 0; i < nodes.length; i += 1) {
      var n = nodes[i];
      if (!n) continue;
      var hayPath = String(n.path || '').toLowerCase();
      var hayKey = String(n.key || '').toLowerCase();
      var hayPrev = String(n.sample_preview || '').toLowerCase();
      var selfMatches =
        hayPath.indexOf(q) !== -1 ||
        hayKey.indexOf(q) !== -1 ||
        hayPrev.indexOf(q) !== -1;

      var matchedChildren = filterNodesRecursive(n.children || [], q);
      if (selfMatches) {
        out.push({
          key: n.key,
          path: n.path,
          value_type: n.value_type,
          sample_preview: n.sample_preview,
          token_string: n.token_string,
          token_raw: n.token_raw,
          default_fallback: n.default_fallback,
          children: matchedChildren.length ? matchedChildren : n.children || [],
        });
      } else if (matchedChildren.length) {
        out.push({
          key: n.key,
          path: n.path,
          value_type: n.value_type,
          sample_preview: n.sample_preview,
          token_string: n.token_string,
          token_raw: n.token_raw,
          default_fallback: n.default_fallback,
          children: matchedChildren,
        });
      }
    }
    return out;
  }

  function buildSourceBranchEl(node, forceExpand) {
    var branch = document.createElement('div');
    branch.className = 'wpm-src-branch';

    var children = Array.isArray(node.children) ? node.children : [];
    var hasChildren = children.length > 0;
    var pathStr = String(node.path || node.key || '');
    var isCollapsed = !forceExpand && Boolean(state.collapsedSourcePaths[pathStr]);

    var row = document.createElement('div');
    row.className = 'wpm-src-row';
    row.setAttribute('draggable', 'true');
    row.setAttribute('data-wpm-source-path', pathStr);
    row.setAttribute('data-wpm-source-type', String(node.value_type || 'string'));
    row.setAttribute(
      'data-wpm-token-string',
      String(node.token_string || '{{' + pathStr + '}}')
    );
    row.setAttribute(
      'data-wpm-token-raw',
      String(node.token_raw || '{{' + pathStr + ' | null}}')
    );
    var defaultFbJson = 'null';
    try {
      defaultFbJson = JSON.stringify(
        node.default_fallback === undefined ? null : node.default_fallback
      );
    } catch (_err) {
      defaultFbJson = 'null';
    }
    row.setAttribute('data-wpm-default-fallback', defaultFbJson);

    if (hasChildren) {
      var toggleBtn = document.createElement('button');
      toggleBtn.type = 'button';
      toggleBtn.className = 'wpm-src-toggle';
      toggleBtn.setAttribute('aria-label', isCollapsed ? 'Mở rộng nhánh' : 'Thu gọn nhánh');
      toggleBtn.textContent = isCollapsed ? '▸' : '▾';
      toggleBtn.addEventListener('click', function (ev) {
        ev.stopPropagation();
        state.collapsedSourcePaths[pathStr] = !state.collapsedSourcePaths[pathStr];
        renderSourceTree();
      });
      row.appendChild(toggleBtn);
    } else {
      var spacer = document.createElement('span');
      spacer.className = 'wpm-src-toggle-spacer';
      row.appendChild(spacer);
    }

    var main = document.createElement('div');
    main.className = 'wpm-src-main';

    var head = document.createElement('div');
    head.className = 'wpm-src-head';

    var keyEl = document.createElement('span');
    keyEl.className = 'wpm-src-key';
    keyEl.textContent = String(node.key || pathStr);
    keyEl.title = pathStr;
    head.appendChild(keyEl);

    var badgeInfo = TYPE_BADGE_MAP[node.value_type] || TYPE_BADGE_MAP.string;
    var badgeEl = document.createElement('span');
    badgeEl.className = 'wpm-type-badge ' + badgeInfo.cls;
    badgeEl.textContent = badgeInfo.label;
    head.appendChild(badgeEl);

    main.appendChild(head);

    var previewEl = document.createElement('div');
    previewEl.className = 'wpm-src-preview';
    previewEl.textContent = String(
      node.sample_preview === undefined || node.sample_preview === null
        ? ''
        : node.sample_preview
    );
    previewEl.title = previewEl.textContent;
    main.appendChild(previewEl);

    row.appendChild(main);

    var insertBtn = document.createElement('button');
    insertBtn.type = 'button';
    insertBtn.className = 'wpm-src-insert-btn';
    insertBtn.title = 'Chèn biến vào ô đang chọn';
    insertBtn.setAttribute('aria-label', 'Chèn biến ' + pathStr);
    insertBtn.textContent = '+';
    row.appendChild(insertBtn);

    branch.appendChild(row);

    if (hasChildren && !isCollapsed) {
      var childBox = document.createElement('div');
      childBox.className = 'wpm-src-children';
      for (var c = 0; c < children.length; c += 1) {
        childBox.appendChild(buildSourceBranchEl(children[c], forceExpand));
      }
      branch.appendChild(childBox);
    }

    return branch;
  }

  function renderSourceTree() {
    var host = document.getElementById('wpm-source-tree-host');
    if (!host) return;
    clearElement(host);

    var q = String(state.searchQuery || '').trim().toLowerCase();
    var filtered = filterNodesRecursive(state.sourceTree, q);

    if (!filtered.length) {
      var empty = document.createElement('div');
      empty.className = 'wpm-src-empty';
      empty.textContent = q
        ? 'Không tìm thấy trường dữ liệu khớp với từ khóa.'
        : 'Chưa có dữ liệu mẫu cho sự kiện đã chọn.';
      host.appendChild(empty);
      return;
    }

    var treeWrap = document.createElement('div');
    treeWrap.className = 'wpm-src-tree';
    var forceExpand = Boolean(q);
    for (var i = 0; i < filtered.length; i += 1) {
      treeWrap.appendChild(buildSourceBranchEl(filtered[i], forceExpand));
    }
    host.appendChild(treeWrap);
  }

  /* ------------------------------------------------------------------------ *
   * 5. Render Cột giữa — Cây JSON trực quan (Visual Target Tree)             *
   * ------------------------------------------------------------------------ */
  function registerNode(entry) {
    var id = nodeRegistry.length;
    nodeRegistry.push(entry);
    return id;
  }

  function formatFallbackForInput(node) {
    if (!node || !node.has_fallback) return '';
    var fb = node.fallback;
    if (fb === null) return 'null';
    if (typeof fb === 'boolean') return fb ? 'true' : 'false';
    if (typeof fb === 'number') return String(fb);
    if (typeof fb === 'string') return JSON.stringify(fb);
    try {
      return JSON.stringify(fb);
    } catch (_err) {
      return '';
    }
  }

  function findSourceNodeByPath(nodes, targetPath) {
    var cleanPath = String(targetPath || '').trim();
    if (!cleanPath || !Array.isArray(nodes)) return null;
    for (var i = 0; i < nodes.length; i += 1) {
      var item = nodes[i];
      if (!item || typeof item !== 'object') continue;
      if (String(item.path || '') === cleanPath) {
        return item;
      }
      if (Array.isArray(item.children) && item.children.length) {
        var found = findSourceNodeByPath(item.children, cleanPath);
        if (found) return found;
      }
    }
    return null;
  }

  function expandSourceObjectToMapperNode(sourceNode) {
    var children = [];
    var srcKids = sourceNode && Array.isArray(sourceNode.children) ? sourceNode.children : [];
    for (var i = 0; i < srcKids.length; i += 1) {
      var ch = srcKids[i];
      if (!ch || !ch.key || !ch.path) continue;
      var vt = String(ch.value_type || 'string');
      var childMapperNode;
      if (vt === 'string') {
        childMapperNode = { type: 'string', value: '{{' + ch.path + '}}' };
      } else if (vt === 'number') {
        childMapperNode = {
          type: 'raw_expr',
          var_path: ch.path,
          has_fallback: true,
          fallback: typeof ch.default_fallback === 'number' ? ch.default_fallback : 0,
        };
      } else if (vt === 'boolean') {
        childMapperNode = {
          type: 'raw_expr',
          var_path: ch.path,
          has_fallback: true,
          fallback: typeof ch.default_fallback === 'boolean' ? ch.default_fallback : false,
        };
      } else {
        childMapperNode = {
          type: 'raw_expr',
          var_path: ch.path,
          has_fallback: true,
          fallback: null,
        };
      }
      children.push({
        key: String(ch.key),
        node: childMapperNode,
      });
    }
    return { type: 'object', children: children };
  }

  function convertNodeType(oldNode, nextType) {
    if (nextType === 'object') {
      if (oldNode && oldNode.type === 'raw_expr' && oldNode.var_path) {
        var srcObj = findSourceNodeByPath(state.sourceTree, oldNode.var_path);
        if (srcObj && srcObj.value_type === 'object' && Array.isArray(srcObj.children) && srcObj.children.length) {
          return expandSourceObjectToMapperNode(srcObj);
        }
      }
      return { type: 'object', children: [] };
    }
    if (nextType === 'array') {
      return { type: 'array', items: [] };
    }
    if (nextType === 'null') {
      return { type: 'null', value: null };
    }
    if (nextType === 'boolean') {
      var bVal = false;
      if (oldNode && oldNode.type === 'boolean') bVal = Boolean(oldNode.value);
      else if (oldNode && oldNode.type === 'string') bVal = oldNode.value === 'true';
      else if (oldNode && oldNode.type === 'number') bVal = Boolean(oldNode.value);
      return { type: 'boolean', value: bVal };
    }
    if (nextType === 'number') {
      var nVal = 0;
      if (oldNode && oldNode.type === 'number' && Number.isFinite(oldNode.value)) {
        nVal = oldNode.value;
      } else if (oldNode && oldNode.type === 'string') {
        var parsedNum = Number(oldNode.value);
        if (Number.isFinite(parsedNum) && String(oldNode.value).trim() !== '') {
          nVal = parsedNum;
        }
      }
      return { type: 'number', value: nVal };
    }
    if (nextType === 'raw_expr') {
      if (oldNode && oldNode.type === 'raw_expr') {
        return deepClone(oldNode);
      }
      if (oldNode && oldNode.type === 'string') {
        var m = FULL_PLACEHOLDER_RE.exec(String(oldNode.value || ''));
        if (m && m[1].indexOf('{{') === -1 && m[1].indexOf('}}') === -1) {
          try {
            var parsed = parsePlaceholderExpr(m[1]);
            return {
              type: 'raw_expr',
              var_path: parsed.var_path,
              has_fallback: parsed.has_fallback,
              fallback: parsed.fallback,
            };
          } catch (_err) {
            // Chuyển sang mặc định nếu chuỗi không phải biến đơn
          }
        }
      }
      return {
        type: 'raw_expr',
        var_path: 'data',
        has_fallback: false,
        fallback: null,
      };
    }

    // Mặc định sang string
    if (oldNode && oldNode.type === 'raw_expr') {
      var rawStr = '';
      try {
        rawStr = formatRawExprNode(oldNode);
      } catch (_err) {
        rawStr = oldNode.var_path ? '{{' + oldNode.var_path + '}}' : '';
      }
      return { type: 'string', value: rawStr };
    }
    if (oldNode && (oldNode.type === 'number' || oldNode.type === 'boolean')) {
      return { type: 'string', value: String(oldNode.value) };
    }
    return { type: 'string', value: '' };
  }

  function nextUniqueObjectKey(children, basePrefix) {
    var used = Object.create(null);
    for (var i = 0; i < children.length; i += 1) {
      if (children[i] && typeof children[i].key === 'string') {
        used[children[i].key] = true;
      }
    }
    var prefix = typeof basePrefix === 'string' && basePrefix ? basePrefix : 'truong_moi_';
    var n = 1;
    while (used[prefix + n]) {
      n += 1;
    }
    return prefix + n;
  }

  function nextUniqueKeyFromBase(children, baseKey) {
    var used = Object.create(null);
    for (var i = 0; i < children.length; i += 1) {
      if (children[i] && typeof children[i].key === 'string') {
        used[children[i].key] = true;
      }
    }
    var clean = String(baseKey || '').trim() || 'truong_moi';
    if (!used[clean]) return clean;
    var n = 2;
    while (used[clean + '_' + n]) {
      n += 1;
    }
    return clean + '_' + n;
  }

  function isDescendantNode(ancestorNode, candidateNode) {
    if (!ancestorNode || !candidateNode) return false;
    if (ancestorNode === candidateNode) return true;
    if (ancestorNode.type === 'object' && Array.isArray(ancestorNode.children)) {
      for (var i = 0; i < ancestorNode.children.length; i += 1) {
        if (isDescendantNode(ancestorNode.children[i].node, candidateNode)) {
          return true;
        }
      }
    } else if (ancestorNode.type === 'array' && Array.isArray(ancestorNode.items)) {
      for (var j = 0; j < ancestorNode.items.length; j += 1) {
        if (isDescendantNode(ancestorNode.items[j], candidateNode)) {
          return true;
        }
      }
    }
    return false;
  }

  function focusKeyInputByValue(keyText) {
    var host = document.getElementById('wpm-tree-editor-host');
    if (!host) return;
    var inputs = host.querySelectorAll('.wpm-node-key-input');
    for (var i = inputs.length - 1; i >= 0; i -= 1) {
      if (inputs[i].value === keyText) {
        inputs[i].focus();
        if (typeof inputs[i].select === 'function') {
          inputs[i].select();
        }
        break;
      }
    }
  }

  function buildTypeSelect(currentType, isRoot, onChangeType) {
    var select = document.createElement('select');
    select.className = 'wpm-node-type-select';
    select.setAttribute('aria-label', 'Kiểu giá trị');

    var opts = isRoot ? ROOT_TYPE_OPTIONS : NODE_TYPE_OPTIONS;
    for (var i = 0; i < opts.length; i += 1) {
      var opt = document.createElement('option');
      opt.value = opts[i].value;
      opt.textContent = opts[i].label;
      if (opts[i].value === currentType) {
        opt.selected = true;
      }
      select.appendChild(opt);
    }

    select.addEventListener('change', function () {
      onChangeType(select.value);
    });
    return select;
  }

  function buildLeafValueControl(node, nodeId) {
    var wrap = document.createElement('div');
    wrap.className = 'wpm-node-val-wrap';

    if (node.type === 'string') {
      var strInput = document.createElement('input');
      strInput.type = 'text';
      strInput.className = 'wpm-node-val-input';
      strInput.value = node.value === null || node.value === undefined ? '' : String(node.value);
      strInput.placeholder = 'Nhập chuỗi hoặc kéo trường nguồn vào đây';
      strInput.setAttribute('aria-label', 'Giá trị chuỗi');
      strInput.setAttribute('data-wpm-drop-target', 'true');
      strInput.setAttribute('data-wpm-node-kind', 'string');
      strInput.setAttribute('data-wpm-node-id', String(nodeId));

      strInput.addEventListener('input', function () {
        node.value = strInput.value;
        commitTreeMutation(false);
      });

      wrap.appendChild(strInput);
      return wrap;
    }

    if (node.type === 'raw_expr') {
      var varInput = document.createElement('input');
      varInput.type = 'text';
      varInput.className = 'wpm-node-val-input';
      varInput.value = String(node.var_path || '');
      varInput.placeholder = 'data.row_count';
      varInput.title = 'Biến nguồn giữ nguyên kiểu dữ liệu';
      varInput.setAttribute('aria-label', 'Biến nguồn');
      varInput.setAttribute('data-wpm-drop-target', 'true');
      varInput.setAttribute('data-wpm-node-kind', 'raw_expr');
      varInput.setAttribute('data-wpm-node-id', String(nodeId));

      var fbInput = document.createElement('input');
      fbInput.type = 'text';
      fbInput.className = 'wpm-node-fb-input';
      fbInput.value = formatFallbackForInput(node);
      fbInput.placeholder = '0 / false / null';
      fbInput.title = 'Giá trị mặc định khi biến nguồn trống';
      fbInput.setAttribute('aria-label', 'Giá trị mặc định');
      fbInput.setAttribute('data-wpm-node-id', String(nodeId));

      varInput.addEventListener('input', function () {
        node.var_path = varInput.value.trim();
        commitTreeMutation(false);
      });

      fbInput.addEventListener('input', function () {
        var rawText = fbInput.value.trim();
        if (!rawText) {
          node.has_fallback = false;
          node.fallback = null;
        } else {
          node.has_fallback = true;
          node.fallback = parseFallbackLiteral(rawText);
        }
        commitTreeMutation(false);
      });

      wrap.appendChild(varInput);
      wrap.appendChild(fbInput);
      return wrap;
    }

    if (node.type === 'number') {
      var numInput = document.createElement('input');
      numInput.type = 'text';
      numInput.inputMode = 'decimal';
      numInput.className = 'wpm-node-val-input';
      numInput.value =
        typeof node.value === 'number' && Number.isFinite(node.value)
          ? String(node.value)
          : '0';
      numInput.placeholder = 'Nhập số';
      numInput.setAttribute('aria-label', 'Giá trị số');
      numInput.setAttribute('data-wpm-node-kind', 'number');
      numInput.setAttribute('data-wpm-node-id', String(nodeId));

      numInput.addEventListener('input', function () {
        var trimmed = numInput.value.trim();
        var parsed = trimmed ? Number(trimmed) : NaN;
        if (!trimmed || !Number.isFinite(parsed)) {
          node.value = NaN;
          state.treeDirty = true;
          commitTreeMutation(false);
          return;
        }
        node.value = parsed;
        commitTreeMutation(false);
      });

      wrap.appendChild(numInput);
      return wrap;
    }

    if (node.type === 'boolean') {
      var boolSelect = document.createElement('select');
      boolSelect.className = 'wpm-node-bool-select';
      boolSelect.setAttribute('aria-label', 'Giá trị đúng hoặc sai');

      var optTrue = document.createElement('option');
      optTrue.value = 'true';
      optTrue.textContent = 'true';
      optTrue.selected = Boolean(node.value);

      var optFalse = document.createElement('option');
      optFalse.value = 'false';
      optFalse.textContent = 'false';
      optFalse.selected = !node.value;

      boolSelect.appendChild(optTrue);
      boolSelect.appendChild(optFalse);

      boolSelect.addEventListener('change', function () {
        node.value = boolSelect.value === 'true';
        commitTreeMutation(false);
      });

      wrap.appendChild(boolSelect);
      return wrap;
    }

    var nullPill = document.createElement('span');
    nullPill.className = 'wpm-node-null-pill';
    nullPill.textContent = 'null';
    wrap.appendChild(nullPill);
    return wrap;
  }

  function buildContainerAddButton(node, focusSelectorAfterAdd, nodePath) {
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'wpm-node-btn wpm-node-icon-btn wpm-node-btn--add';
    var tip = node.type === 'array' ? 'Thêm phần tử' : 'Thêm khóa';
    btn.title = tip;
    btn.setAttribute('data-tooltip', tip);
    btn.setAttribute('aria-label', tip);
    btn.appendChild(createSvgIcon('plus'));

    if (node.type === 'object') {
      btn.addEventListener('click', function () {
        if (!Array.isArray(node.children)) node.children = [];
        if (nodePath) {
          delete state.collapsedTargetPaths[nodePath];
        }
        var newKey = nextUniqueObjectKey(node.children);
        node.children.push({
          key: newKey,
          node: { type: 'string', value: '' },
        });
        renderVisualTree();
        commitTreeMutation(false);
        if (focusSelectorAfterAdd) {
          focusKeyInputByValue(newKey);
        }
      });
    } else if (node.type === 'array') {
      btn.addEventListener('click', function () {
        if (!Array.isArray(node.items)) node.items = [];
        if (nodePath) {
          delete state.collapsedTargetPaths[nodePath];
        }
        node.items.push({ type: 'string', value: '' });
        renderVisualTree();
        commitTreeMutation(false);
      });
    }
    return btn;
  }

  function buildContainerAddObjectButton(node, focusSelectorAfterAdd, nodePath) {
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'wpm-node-btn wpm-node-icon-btn wpm-node-btn--add-obj';
    var tip = 'Thêm đối tượng con';
    btn.title = tip;
    btn.setAttribute('data-tooltip', tip);
    btn.setAttribute('aria-label', tip);
    btn.appendChild(createSvgIcon('braces-plus'));

    if (node.type === 'object') {
      btn.addEventListener('click', function () {
        if (!Array.isArray(node.children)) node.children = [];
        if (nodePath) {
          delete state.collapsedTargetPaths[nodePath];
        }
        var newKey = nextUniqueObjectKey(node.children, 'doi_tuong_');
        node.children.push({
          key: newKey,
          node: {
            type: 'object',
            children: [{ key: 'truong_moi_1', node: { type: 'string', value: '' } }],
          },
        });
        renderVisualTree();
        commitTreeMutation(false);
        if (focusSelectorAfterAdd) {
          focusKeyInputByValue(newKey);
        }
      });
    } else if (node.type === 'array') {
      btn.addEventListener('click', function () {
        if (!Array.isArray(node.items)) node.items = [];
        if (nodePath) {
          delete state.collapsedTargetPaths[nodePath];
        }
        node.items.push({
          type: 'object',
          children: [{ key: 'truong_moi_1', node: { type: 'string', value: '' } }],
        });
        renderVisualTree();
        commitTreeMutation(false);
      });
    }
    return btn;
  }

  function buildVisualNodeCard(node, meta) {
    var card = document.createElement('div');
    card.className = meta.isRoot ? 'wpm-node-card wpm-node-card--root' : 'wpm-node-card';

    var nodePath = (meta && meta.nodePath) || '$';
    var isContainer = node.type === 'object' || node.type === 'array';
    var isCollapsed = isContainer && Boolean(state.collapsedTargetPaths[nodePath]);

    var nodeId = registerNode({
      node: node,
      meta: meta,
    });
    card.setAttribute('data-wpm-card-node-id', String(nodeId));

    var row = document.createElement('div');
    row.className = 'wpm-node-row';

    if (!meta.isRoot) {
      var dragHandle = document.createElement('span');
      dragHandle.className = 'wpm-node-drag-handle';
      dragHandle.setAttribute('draggable', 'true');
      dragHandle.setAttribute('data-wpm-drag-node-id', String(nodeId));
      dragHandle.setAttribute('role', 'button');
      dragHandle.setAttribute('aria-label', 'Kéo để đổi vị trí khóa');
      dragHandle.title = 'Kéo để đổi vị trí hoặc thả vào giữa một đối tượng khác';
      dragHandle.textContent = '⋮⋮';
      row.appendChild(dragHandle);
    }

    if (isContainer) {
      var toggleBtn = document.createElement('button');
      toggleBtn.type = 'button';
      toggleBtn.className = 'wpm-node-btn wpm-node-icon-btn wpm-node-toggle-btn';
      var toggleTip =
        node.type === 'array'
          ? isCollapsed
            ? 'Mở rộng mảng'
            : 'Thu gọn mảng'
          : isCollapsed
            ? 'Mở rộng đối tượng'
            : 'Thu gọn đối tượng';
      toggleBtn.title = toggleTip;
      toggleBtn.setAttribute('data-tooltip', toggleTip);
      toggleBtn.setAttribute('aria-label', toggleTip);
      toggleBtn.setAttribute('aria-expanded', isCollapsed ? 'false' : 'true');
      toggleBtn.setAttribute('data-wpm-toggle-path', nodePath);
      toggleBtn.appendChild(createSvgIcon(isCollapsed ? 'chevron-right' : 'chevron-down'));
      toggleBtn.addEventListener('click', function () {
        if (state.collapsedTargetPaths[nodePath]) {
          delete state.collapsedTargetPaths[nodePath];
        } else {
          state.collapsedTargetPaths[nodePath] = true;
        }
        renderVisualTree();
      });
      row.appendChild(toggleBtn);
    }

    if (meta.isRoot) {
      var rootLabel = document.createElement('span');
      rootLabel.className = 'wpm-node-root-label';
      rootLabel.textContent = 'Gốc JSON';
      row.appendChild(rootLabel);
    } else if (meta.parentType === 'object') {
      var keyInput = document.createElement('input');
      keyInput.type = 'text';
      keyInput.className = 'wpm-node-key-input';
      keyInput.value = String(meta.entry.key || '');
      keyInput.placeholder = 'Tên khóa';
      keyInput.setAttribute('aria-label', 'Tên khóa JSON');
      keyInput.addEventListener('input', function () {
        var oldPath = meta.nodePath;
        meta.entry.key = keyInput.value;
        if (meta.parentPath && oldPath) {
          var nextPath = meta.parentPath + '.' + (keyInput.value || '#' + meta.index);
          if (oldPath !== nextPath && state.collapsedTargetPaths[oldPath]) {
            state.collapsedTargetPaths[nextPath] = true;
            delete state.collapsedTargetPaths[oldPath];
          }
          meta.nodePath = nextPath;
        }
        commitTreeMutation(false);
      });
      row.appendChild(keyInput);
    } else if (meta.parentType === 'array') {
      var idxBadge = document.createElement('span');
      idxBadge.className = 'wpm-node-index-badge';
      idxBadge.textContent = '[' + meta.index + ']';
      row.appendChild(idxBadge);
    }

    var typeSelect = buildTypeSelect(node.type, meta.isRoot, function (nextType) {
      var converted = convertNodeType(node, nextType);
      delete state.collapsedTargetPaths[nodePath];
      if (meta.isRoot) {
        state.tree = converted;
      } else if (meta.parentType === 'object') {
        meta.entry.node = converted;
      } else if (meta.parentType === 'array') {
        meta.parentNode.items[meta.index] = converted;
      }
      renderVisualTree();
      commitTreeMutation(false);
    });
    row.appendChild(typeSelect);

    if (!isContainer) {
      row.appendChild(buildLeafValueControl(node, nodeId));
    } else if (isCollapsed) {
      var collapsedBadge = document.createElement('span');
      collapsedBadge.className = 'wpm-node-collapsed-badge';
      if (node.type === 'object') {
        var objCount = Array.isArray(node.children) ? node.children.length : 0;
        collapsedBadge.textContent = '{' + objCount + ' khóa}';
      } else {
        var arrCount = Array.isArray(node.items) ? node.items.length : 0;
        collapsedBadge.textContent = '[' + arrCount + ' mục]';
      }
      row.appendChild(collapsedBadge);
    }

    var actions = document.createElement('div');
    actions.className = 'wpm-node-actions';

    if (isContainer) {
      actions.appendChild(buildContainerAddButton(node, true, nodePath));
      actions.appendChild(buildContainerAddObjectButton(node, true, nodePath));
    } else if (node.type === 'raw_expr' && node.var_path) {
      var expandableSrc = findSourceNodeByPath(state.sourceTree, node.var_path);
      if (
        expandableSrc &&
        expandableSrc.value_type === 'object' &&
        Array.isArray(expandableSrc.children) &&
        expandableSrc.children.length
      ) {
        var expandBtn = document.createElement('button');
        expandBtn.type = 'button';
        expandBtn.className = 'wpm-node-btn wpm-node-icon-btn wpm-node-btn--expand';
        var expandTip = 'Bung thành đối tượng gồm các trường con';
        expandBtn.title = expandTip;
        expandBtn.setAttribute('data-tooltip', expandTip);
        expandBtn.setAttribute('aria-label', expandTip);
        expandBtn.appendChild(createSvgIcon('expand'));
        expandBtn.addEventListener('click', function () {
          var expanded = expandSourceObjectToMapperNode(expandableSrc);
          delete state.collapsedTargetPaths[nodePath];
          if (meta.isRoot) {
            state.tree = expanded;
          } else if (meta.parentType === 'object') {
            meta.entry.node = expanded;
          } else if (meta.parentType === 'array') {
            meta.parentNode.items[meta.index] = expanded;
          }
          renderVisualTree();
          commitTreeMutation(false);
        });
        actions.appendChild(expandBtn);
      }
    }

    if (!meta.isRoot) {
      var delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'wpm-node-btn wpm-node-icon-btn wpm-node-btn--danger';
      var delTip = meta.parentType === 'array' ? 'Xóa phần tử' : 'Xóa khóa';
      delBtn.title = delTip;
      delBtn.setAttribute('data-tooltip', delTip);
      delBtn.setAttribute('aria-label', delTip);
      delBtn.appendChild(createSvgIcon('x'));
      delBtn.addEventListener('click', function () {
        delete state.collapsedTargetPaths[nodePath];
        if (meta.parentType === 'object' && Array.isArray(meta.parentNode.children)) {
          meta.parentNode.children.splice(meta.index, 1);
        } else if (meta.parentType === 'array' && Array.isArray(meta.parentNode.items)) {
          meta.parentNode.items.splice(meta.index, 1);
        }
        renderVisualTree();
        commitTreeMutation(false);
      });
      actions.appendChild(delBtn);
    }

    if (actions.childNodes.length) {
      row.appendChild(actions);
    }

    card.appendChild(row);

    if (node.type === 'object' && !isCollapsed) {
      var childrenBox = document.createElement('div');
      childrenBox.className = 'wpm-node-children';
      var objChildren = Array.isArray(node.children) ? node.children : [];
      if (!objChildren.length) {
        var emptyObj = document.createElement('div');
        emptyObj.className = 'wpm-node-empty-hint';
        emptyObj.textContent = 'Đối tượng rỗng, nhấn nút thêm khóa để bổ sung trường.';
        childrenBox.appendChild(emptyObj);
      } else {
        for (var i = 0; i < objChildren.length; i += 1) {
          var childEntry = objChildren[i];
          var childPath = nodePath + '.' + (childEntry.key ? String(childEntry.key) : '#' + i);
          childrenBox.appendChild(
            buildVisualNodeCard(childEntry.node, {
              isRoot: false,
              parentType: 'object',
              parentNode: node,
              entry: childEntry,
              index: i,
              parentPath: nodePath,
              nodePath: childPath,
            })
          );
        }
      }
      card.appendChild(childrenBox);
    } else if (node.type === 'array' && !isCollapsed) {
      var itemsBox = document.createElement('div');
      itemsBox.className = 'wpm-node-children';
      var arrItems = Array.isArray(node.items) ? node.items : [];
      if (!arrItems.length) {
        var emptyArr = document.createElement('div');
        emptyArr.className = 'wpm-node-empty-hint';
        emptyArr.textContent = 'Mảng rỗng, nhấn nút thêm phần tử để bổ sung mục.';
        itemsBox.appendChild(emptyArr);
      } else {
        for (var j = 0; j < arrItems.length; j += 1) {
          var itemPath = nodePath + '[' + j + ']';
          itemsBox.appendChild(
            buildVisualNodeCard(arrItems[j], {
              isRoot: false,
              parentType: 'array',
              parentNode: node,
              index: j,
              parentPath: nodePath,
              nodePath: itemPath,
            })
          );
        }
      }
      card.appendChild(itemsBox);
    }

    return card;
  }

  function renderVisualTree() {
    var host = document.getElementById('wpm-tree-editor-host');
    if (!host) return;
    clearElement(host);
    nodeRegistry = [];

    if (!state.tree) {
      return;
    }

    var rootWrap = document.createElement('div');
    rootWrap.className = 'wpm-tree-root';
    rootWrap.appendChild(
      buildVisualNodeCard(state.tree, {
        isRoot: true,
        parentType: null,
        parentNode: null,
        entry: null,
        index: -1,
        parentPath: '',
        nodePath: '$',
      })
    );
    host.appendChild(rootWrap);
  }

  /* ------------------------------------------------------------------------ *
   * 6. Drag & Drop + Quick Insert (+) Delegation trong #wpm-modal-root       *
   * ------------------------------------------------------------------------ */
  function readSourceMetadata(srcRow) {
    if (!srcRow) return null;
    var path = (srcRow.getAttribute('data-wpm-source-path') || '').trim();
    if (!path) return null;

    var valueType = (srcRow.getAttribute('data-wpm-source-type') || 'string').trim();
    var tokenString =
      (srcRow.getAttribute('data-wpm-token-string') || '').trim() || '{{' + path + '}}';
    var tokenRaw =
      (srcRow.getAttribute('data-wpm-token-raw') || '').trim() || '{{' + path + ' | null}}';
    var defaultFallback = null;
    var rawFbAttr = srcRow.getAttribute('data-wpm-default-fallback');
    if (rawFbAttr !== null) {
      try {
        defaultFallback = JSON.parse(rawFbAttr);
      } catch (_err) {
        defaultFallback = null;
      }
    }

    return {
      path: path,
      valueType: valueType,
      tokenString: tokenString,
      tokenRaw: tokenRaw,
      defaultFallback: defaultFallback,
    };
  }

  function resolveDropPayload(dataTransfer) {
    if (dragState && dragState.path) {
      return dragState;
    }
    if (!dataTransfer || typeof dataTransfer.getData !== 'function') {
      return null;
    }

    var jsonRaw = '';
    try {
      jsonRaw = dataTransfer.getData('application/x-wpm-source') || '';
    } catch (_err) {
      jsonRaw = '';
    }
    if (jsonRaw) {
      try {
        var parsed = JSON.parse(jsonRaw);
        if (parsed && parsed.path) return parsed;
      } catch (_err2) {
        // Bỏ qua nếu không phải JSON
      }
    }

    var plain = '';
    try {
      plain = (dataTransfer.getData('text/plain') || '').trim();
    } catch (_err3) {
      plain = '';
    }
    if (!plain) return null;

    var path = plain;
    var m = FULL_PLACEHOLDER_RE.exec(plain);
    if (m && m[1].indexOf('{{') === -1 && m[1].indexOf('}}') === -1) {
      try {
        path = parsePlaceholderExpr(m[1]).var_path;
      } catch (_err4) {
        path = plain;
      }
    }
    if (!VAR_PATH_RE.test(path)) return null;

    return {
      path: path,
      valueType: 'string',
      tokenString: '{{' + path + '}}',
      tokenRaw: '{{' + path + ' | null}}',
      defaultFallback: null,
    };
  }

  function findDropTarget(targetEl) {
    if (!targetEl || typeof targetEl.closest !== 'function') return null;
    if (!isInsideModalRoot(targetEl)) return null;

    var nodeTarget = targetEl.closest('[data-wpm-drop-target="true"]');
    if (nodeTarget && isInsideModalRoot(nodeTarget)) {
      return nodeTarget;
    }

    var ta = findRawTextarea();
    if (ta && (targetEl === ta || (targetEl.id === 'wpm-raw-json-input' && targetEl.contains(ta)))) {
      return ta;
    }
    return null;
  }

  function clearDropHighlights() {
    var root = getModalRoot();
    var scope = root || document;
    var activeEls = scope.querySelectorAll(
      '.wpm-drop-active, .wpm-node-drop-before, .wpm-node-drop-after, .wpm-node-drop-inside'
    );
    for (var i = 0; i < activeEls.length; i += 1) {
      activeEls[i].classList.remove(
        'wpm-drop-active',
        'wpm-node-drop-before',
        'wpm-node-drop-after',
        'wpm-node-drop-inside'
      );
    }
    nodeDropTargetState = null;
  }

  function cleanupDrag() {
    dragState = null;
    nodeDragState = null;
    clearDropHighlights();
    var root = getModalRoot();
    var scope = root || document;
    var draggingEls = scope.querySelectorAll('.wpm-dragging, .wpm-node-dragging');
    for (var i = 0; i < draggingEls.length; i += 1) {
      draggingEls[i].classList.remove('wpm-dragging', 'wpm-node-dragging');
    }
  }

  function moveTreeNode(sourceNodeId, targetNodeId, position) {
    var srcReg = nodeRegistry[sourceNodeId];
    var tgtReg = nodeRegistry[targetNodeId];
    if (!srcReg || !tgtReg) return false;
    var srcMeta = srcReg.meta;
    var tgtMeta = tgtReg.meta;
    if (!srcMeta || srcMeta.isRoot || !srcMeta.parentNode) return false;
    if (sourceNodeId === targetNodeId) return false;
    if (isDescendantNode(srcReg.node, tgtReg.node)) return false;

    var pos = position === 'before' || position === 'after' || position === 'inside' ? position : 'after';
    if (tgtMeta.isRoot) {
      if (tgtReg.node.type !== 'object' && tgtReg.node.type !== 'array') return false;
      pos = 'inside';
    }
    if (pos === 'inside' && tgtReg.node.type !== 'object' && tgtReg.node.type !== 'array') {
      pos = 'after';
    }

    var destParent = pos === 'inside' ? tgtReg.node : tgtMeta.parentNode;
    var destParentType = pos === 'inside' ? tgtReg.node.type : tgtMeta.parentType;
    if (!destParent || (destParentType !== 'object' && destParentType !== 'array')) return false;

    var srcParent = srcMeta.parentNode;
    var srcParentType = srcMeta.parentType;
    var srcIndex = srcMeta.index;
    var movedKey = srcParentType === 'object' && srcMeta.entry ? srcMeta.entry.key : null;
    var movedNode = srcReg.node;

    // Gỡ nút nguồn khỏi cha cũ
    if (srcParentType === 'object' && Array.isArray(srcParent.children)) {
      srcParent.children.splice(srcIndex, 1);
    } else if (srcParentType === 'array' && Array.isArray(srcParent.items)) {
      srcParent.items.splice(srcIndex, 1);
    } else {
      return false;
    }

    var insertIdx;
    if (pos === 'inside') {
      insertIdx =
        destParentType === 'object'
          ? (Array.isArray(destParent.children) ? destParent.children.length : 0)
          : (Array.isArray(destParent.items) ? destParent.items.length : 0);
    } else {
      insertIdx = tgtMeta.index + (pos === 'after' ? 1 : 0);
      if (srcParent === destParent && srcIndex < insertIdx) {
        insertIdx -= 1;
      }
    }

    if (destParentType === 'object') {
      if (!Array.isArray(destParent.children)) destParent.children = [];
      var effKey =
        srcParent === destParent && movedKey !== null
          ? movedKey
          : nextUniqueKeyFromBase(destParent.children, movedKey || 'truong_moi');
      var clampedObjIdx = Math.max(0, Math.min(insertIdx, destParent.children.length));
      destParent.children.splice(clampedObjIdx, 0, { key: effKey, node: movedNode });
    } else {
      if (!Array.isArray(destParent.items)) destParent.items = [];
      var clampedArrIdx = Math.max(0, Math.min(insertIdx, destParent.items.length));
      destParent.items.splice(clampedArrIdx, 0, movedNode);
    }

    if (pos === 'inside' && tgtMeta && tgtMeta.nodePath) {
      delete state.collapsedTargetPaths[tgtMeta.nodePath];
    }

    renderVisualTree();
    commitTreeMutation(false);
    return true;
  }

  function computeNodeDropPosition(cardEl, clientY, targetReg) {
    if (!targetReg || !targetReg.meta) return null;
    if (targetReg.meta.isRoot) {
      return targetReg.node.type === 'object' || targetReg.node.type === 'array' ? 'inside' : null;
    }
    var rect = cardEl.getBoundingClientRect();
    var relY = rect.height > 0 ? (clientY - rect.top) / rect.height : 0.5;
    var isCont = targetReg.node.type === 'object' || targetReg.node.type === 'array';
    if (isCont && relY >= 0.25 && relY <= 0.75) {
      return 'inside';
    }
    return relY < 0.5 ? 'before' : 'after';
  }

  function insertTextAtCaret(inputEl, snippet, preferReplaceWhenEmpty) {
    var curVal = inputEl.value || '';
    if (preferReplaceWhenEmpty && curVal === '') {
      return { value: snippet, caret: snippet.length };
    }

    var start = curVal.length;
    var end = curVal.length;
    if (document.activeElement === inputEl && typeof inputEl.selectionStart === 'number') {
      start = inputEl.selectionStart;
      end = typeof inputEl.selectionEnd === 'number' ? inputEl.selectionEnd : start;
    } else if (lastFocusedEl === inputEl && typeof lastSelectionStart === 'number') {
      start = Math.min(Math.max(0, lastSelectionStart), curVal.length);
      end = Math.min(Math.max(start, lastSelectionEnd || start), curVal.length);
    }

    var nextVal = curVal.slice(0, start) + snippet + curVal.slice(end);
    return { value: nextVal, caret: start + snippet.length };
  }

  function applySourceToTarget(targetEl, payload) {
    if (!targetEl || !payload || !payload.path) return false;

    var rawTa = findRawTextarea();
    if (rawTa && targetEl === rawTa) {
      var resCode = insertTextAtCaret(rawTa, payload.tokenString, false);
      syncTextareaValue(resCode.value);
      state.templateText = resCode.value;
      state.treeDirty = false;
      state.compileError = null;
      try {
        rawTa.focus();
        if (typeof rawTa.setSelectionRange === 'function') {
          rawTa.setSelectionRange(resCode.caret, resCode.caret);
        }
      } catch (_err) {
        // Bỏ qua lỗi selection trên phần tử không hỗ trợ
      }
      lastFocusedEl = rawTa;
      lastSelectionStart = resCode.caret;
      lastSelectionEnd = resCode.caret;
      emitLatestTemplateNow(resCode.value, state.mode, null);
      pushTemplateToDash(resCode.value, state.mode, false, null);
      return true;
    }

    var nodeKind = targetEl.getAttribute('data-wpm-node-kind');
    var nodeIdStr = targetEl.getAttribute('data-wpm-node-id');
    var nodeId = nodeIdStr !== null ? parseInt(nodeIdStr, 10) : -1;
    var regEntry = nodeId >= 0 && nodeId < nodeRegistry.length ? nodeRegistry[nodeId] : null;
    if (!regEntry || !regEntry.node) return false;
    var node = regEntry.node;

    if (nodeKind === 'raw_expr') {
      node.var_path = payload.path;
      targetEl.value = payload.path;

      var wrap = targetEl.parentElement;
      var fbInput = wrap ? wrap.querySelector('.wpm-node-fb-input') : null;
      if (fbInput && !fbInput.value.trim() && payload.path !== 'data') {
        node.has_fallback = true;
        node.fallback =
          payload.defaultFallback === undefined ? null : payload.defaultFallback;
        fbInput.value = formatFallbackForInput(node);
      }

      if (payload.valueType === 'object') {
        renderVisualTree();
      } else {
        try {
          targetEl.focus();
        } catch (_err2) {
          // Bỏ qua lỗi focus
        }
        lastFocusedEl = targetEl;
        lastSelectionStart = targetEl.value.length;
        lastSelectionEnd = targetEl.value.length;
      }
      commitTreeMutation(false);
      return true;
    }

    if (nodeKind === 'string') {
      var resStr = insertTextAtCaret(targetEl, payload.tokenString, true);
      node.value = resStr.value;
      targetEl.value = resStr.value;
      try {
        targetEl.focus();
        if (typeof targetEl.setSelectionRange === 'function') {
          targetEl.setSelectionRange(resStr.caret, resStr.caret);
        }
      } catch (_err3) {
        // Bỏ qua lỗi selection
      }
      lastFocusedEl = targetEl;
      lastSelectionStart = resStr.caret;
      lastSelectionEnd = resStr.caret;
      commitTreeMutation(false);
      return true;
    }

    return false;
  }

  function resolveTargetForQuickInsert() {
    if (state.mode === 'code') {
      var ta = findRawTextarea();
      if (ta && isElementVisible(ta)) {
        return ta;
      }
    }

    if (
      lastFocusedEl &&
      isElementVisible(lastFocusedEl) &&
      isInsideModalRoot(lastFocusedEl) &&
      (lastFocusedEl.getAttribute('data-wpm-drop-target') === 'true' ||
        lastFocusedEl === findRawTextarea())
    ) {
      return lastFocusedEl;
    }

    var treeHost = document.getElementById('wpm-tree-editor-host');
    if (treeHost && isElementVisible(treeHost)) {
      var firstTarget = treeHost.querySelector('[data-wpm-drop-target="true"]');
      if (firstTarget && isElementVisible(firstTarget)) {
        return firstTarget;
      }
    }

    var fallbackTa = findRawTextarea();
    if (fallbackTa && isElementVisible(fallbackTa)) {
      return fallbackTa;
    }
    return null;
  }

  function recordFocusAndCaret(e) {
    var target = e.target;
    if (!target || !isInsideModalRoot(target)) return;
    var isDropInput = target.getAttribute && target.getAttribute('data-wpm-drop-target') === 'true';
    var isRawTa = target === findRawTextarea();
    if (!isDropInput && !isRawTa) return;

    lastFocusedEl = target;
    if (typeof target.selectionStart === 'number') {
      lastSelectionStart = target.selectionStart;
      lastSelectionEnd =
        typeof target.selectionEnd === 'number' ? target.selectionEnd : target.selectionStart;
    } else {
      var len = (target.value || '').length;
      lastSelectionStart = len;
      lastSelectionEnd = len;
    }
  }

  document.addEventListener('focusin', recordFocusAndCaret);
  document.addEventListener('keyup', recordFocusAndCaret);
  document.addEventListener('mouseup', recordFocusAndCaret);
  document.addEventListener('select', recordFocusAndCaret);

  document.addEventListener('input', function (e) {
    var target = e.target;
    if (!target) return;

    // Lọc cây nguồn tức thì khi gõ vào #wpm-source-search
    if (
      target.id === 'wpm-source-search' ||
      (typeof target.closest === 'function' && target.closest('#wpm-source-search'))
    ) {
      filterSourceTree(target.value);
      return;
    }

    // Gõ trực tiếp trong chế độ Mã JSON (#wpm-raw-json-input)
    var rawTa = findRawTextarea();
    if (rawTa && target === rawTa) {
      recordFocusAndCaret(e);
      if (isProgrammaticTextareaSync) return;
      state.templateText = rawTa.value;
      state.treeDirty = false;
      state.compileError = null;
      setParseNotice('', false);
      emitLatestTemplateNow(state.templateText, state.mode, null);
      pushTemplateToDash(state.templateText, state.mode, false, null);
      return;
    }

    recordFocusAndCaret(e);
  });

  // Ngăn blur ô đang focus khi nhấn nút chèn nhanh (+)
  document.addEventListener('mousedown', function (e) {
    if (!e.target || typeof e.target.closest !== 'function') return;
    var btn = e.target.closest('.wpm-src-insert-btn');
    if (btn && isInsideModalRoot(btn)) {
      e.preventDefault();
    }
  });

  document.addEventListener('click', function (e) {
    if (!e.target || typeof e.target.closest !== 'function') return;
    var btn = e.target.closest('.wpm-src-insert-btn');
    if (!btn || !isInsideModalRoot(btn)) return;

    e.preventDefault();
    e.stopPropagation();

    var srcRow = btn.closest('.wpm-src-row[data-wpm-source-path]');
    var payload = readSourceMetadata(srcRow);
    if (!payload) return;

    var target = resolveTargetForQuickInsert();
    if (!target) return;
    applySourceToTarget(target, payload);
  });

  document.addEventListener('dragstart', function (e) {
    if (!e.target || typeof e.target.closest !== 'function') return;

    // 1. Kéo tay cầm đổi vị trí khóa/phần tử trong Cột giữa
    var handle = e.target.closest('.wpm-node-drag-handle[data-wpm-drag-node-id]');
    if (handle && isInsideModalRoot(handle)) {
      var dragNodeId = Number(handle.getAttribute('data-wpm-drag-node-id'));
      if (!Number.isInteger(dragNodeId) || !nodeRegistry[dragNodeId]) return;
      nodeDragState = { nodeId: dragNodeId };
      dragState = null;
      var dragCard = handle.closest('.wpm-node-card');
      if (dragCard) {
        dragCard.classList.add('wpm-node-dragging');
      }
      if (e.dataTransfer) {
        try {
          e.dataTransfer.setData('application/x-wpm-node', String(dragNodeId));
          e.dataTransfer.setData('text/plain', 'wpm-node:' + dragNodeId);
          e.dataTransfer.effectAllowed = 'move';
        } catch (_err0) {
          // Một số sự kiện giả lập có thể hạn chế setData
        }
      }
      return;
    }

    // 2. Kéo trường nguồn từ Cột trái
    var srcRow = e.target.closest('.wpm-src-row[data-wpm-source-path]');
    if (!srcRow || !isInsideModalRoot(srcRow)) return;

    var payload = readSourceMetadata(srcRow);
    if (!payload) return;

    dragState = payload;
    nodeDragState = null;
    srcRow.classList.add('wpm-dragging');

    if (e.dataTransfer) {
      try {
        e.dataTransfer.setData('application/x-wpm-source', JSON.stringify(payload));
        e.dataTransfer.setData('text/plain', payload.tokenString);
        e.dataTransfer.effectAllowed = 'copy';
      } catch (_err) {
        // Một số sự kiện giả lập có thể hạn chế setData
      }
    }
  });

  document.addEventListener('dragover', function (e) {
    // 1. Đang kéo đổi vị trí khóa trong Cột giữa
    if (nodeDragState) {
      if (!e.target || typeof e.target.closest !== 'function') return;
      var targetCard = e.target.closest('.wpm-node-card[data-wpm-card-node-id]');
      if (!targetCard || !isInsideModalRoot(targetCard)) return;
      var targetId = Number(targetCard.getAttribute('data-wpm-card-node-id'));
      var srcReg = nodeRegistry[nodeDragState.nodeId];
      var tgtReg = nodeRegistry[targetId];
      if (!srcReg || !tgtReg || targetId === nodeDragState.nodeId || isDescendantNode(srcReg.node, tgtReg.node)) {
        return;
      }
      var pos = computeNodeDropPosition(targetCard, e.clientY, tgtReg);
      if (!pos) return;
      e.preventDefault();
      if (e.dataTransfer) {
        e.dataTransfer.dropEffect = 'move';
      }
      clearDropHighlights();
      nodeDropTargetState = { targetNodeId: targetId, position: pos };
      targetCard.classList.add('wpm-node-drop-' + pos);
      return;
    }

    // 2. Đang kéo trường nguồn từ Cột trái
    var dropTarget = findDropTarget(e.target);
    if (!dropTarget) return;
    if (!dragState && (!e.dataTransfer || !e.dataTransfer.types || !e.dataTransfer.types.length)) {
      return;
    }
    e.preventDefault();
    if (e.dataTransfer) {
      e.dataTransfer.dropEffect = 'copy';
    }
    clearDropHighlights();
    dropTarget.classList.add('wpm-drop-active');
  });

  document.addEventListener('dragleave', function (e) {
    if (nodeDragState) {
      if (!e.target || typeof e.target.closest !== 'function') return;
      var leaveCard = e.target.closest('.wpm-node-card[data-wpm-card-node-id]');
      if (leaveCard && (!e.relatedTarget || !leaveCard.contains(e.relatedTarget))) {
        leaveCard.classList.remove('wpm-node-drop-before', 'wpm-node-drop-after', 'wpm-node-drop-inside');
      }
      return;
    }
    var dropTarget = findDropTarget(e.target);
    if (!dropTarget) return;
    if (!e.relatedTarget || !dropTarget.contains(e.relatedTarget)) {
      dropTarget.classList.remove('wpm-drop-active');
    }
  });

  document.addEventListener('drop', function (e) {
    // 1. Thả đổi vị trí khóa trong Cột giữa
    if (nodeDragState) {
      e.preventDefault();
      e.stopPropagation();
      var srcId = nodeDragState.nodeId;
      var dropInfo = nodeDropTargetState;
      if (!dropInfo && e.target && typeof e.target.closest === 'function') {
        var fallbackCard = e.target.closest('.wpm-node-card[data-wpm-card-node-id]');
        if (fallbackCard && isInsideModalRoot(fallbackCard)) {
          var fbId = Number(fallbackCard.getAttribute('data-wpm-card-node-id'));
          var fbPos = computeNodeDropPosition(fallbackCard, e.clientY, nodeRegistry[fbId]);
          if (fbPos) {
            dropInfo = { targetNodeId: fbId, position: fbPos };
          }
        }
      }
      cleanupDrag();
      if (dropInfo) {
        moveTreeNode(srcId, dropInfo.targetNodeId, dropInfo.position);
      }
      return;
    }

    // 2. Thả trường nguồn từ Cột trái
    var dropTarget = findDropTarget(e.target);
    if (!dropTarget) {
      if (dragState) cleanupDrag();
      return;
    }

    var payload = resolveDropPayload(e.dataTransfer);
    if (!payload) {
      cleanupDrag();
      return;
    }

    e.preventDefault();
    e.stopPropagation();
    applySourceToTarget(dropTarget, payload);
    cleanupDrag();
  });

  document.addEventListener('dragend', function () {
    if (dragState || nodeDragState) {
      cleanupDrag();
    } else {
      clearDropHighlights();
    }
  });

  /* ------------------------------------------------------------------------ *
   * 7. Public API: window.ReconWebhookMapper                                 *
   * ------------------------------------------------------------------------ */
  function mountAllViews(pendingParseNotice) {
    renderSourceTree();
    renderVisualTree();
    syncTextareaValue(state.templateText);
    applyModeVisibility(state.mode);
    if (pendingParseNotice) {
      setParseNotice(pendingParseNotice, true);
    } else {
      setParseNotice('', false);
    }
  }

  function scheduleMountRetry(pendingParseNotice, preserveOnly) {
    mountRetryGen += 1;
    var gen = mountRetryGen;
    var attempts = 0;

    function tick() {
      if (gen !== mountRetryGen) return;
      var srcHost = document.getElementById('wpm-source-tree-host');
      var treeHost = document.getElementById('wpm-tree-editor-host');
      if (srcHost && (preserveOnly || treeHost)) {
        if (preserveOnly) {
          renderSourceTree();
        } else {
          mountAllViews(pendingParseNotice);
        }
        return;
      }
      attempts += 1;
      if (attempts < 25) {
        setTimeout(tick, 30);
      }
    }

    tick();
  }

  function initContext(ctxData) {
    if (!ctxData || typeof ctxData !== 'object') {
      return { ok: false, mode: state.mode };
    }

    state.sourceTree = Array.isArray(ctxData.source_tree) ? ctxData.source_tree : [];
    state.presets = normalizePresets(ctxData.presets);
    if (ctxData.sample_event_type) {
      state.sampleEventType = String(ctxData.sample_event_type);
    }

    var searchInput = findSourceSearchInput();
    state.searchQuery = searchInput ? String(searchInput.value || '') : state.searchQuery;

    var preserve = Boolean(ctxData.preserve_template_on_event_change);
    if (preserve) {
      if (document.getElementById('wpm-source-tree-host')) {
        renderSourceTree();
      } else {
        scheduleMountRetry('', true);
      }
      return { ok: true, mode: state.mode, preserved: true };
    }

    if (syncTimer !== null) {
      clearTimeout(syncTimer);
      syncTimer = null;
    }
    state.compileError = null;
    state.collapsedSourcePaths = {};
    state.collapsedTargetPaths = {};
    state.treeDirty = false;
    var initialTpl = typeof ctxData.initial_template === 'string' ? ctxData.initial_template : '';
    state.templateText = initialTpl;

    var parseNotice = '';
    if (ctxData.initial_tree && !ctxData.parse_error) {
      state.tree = deepClone(ctxData.initial_tree);
      state.mode = 'visual';
    } else {
      state.tree = null;
      state.mode = 'code';
      parseNotice =
        typeof ctxData.parse_error === 'string' && ctxData.parse_error.trim()
          ? ctxData.parse_error.trim()
          : 'Mẫu JSON hiện tại chưa đúng cú pháp nên đã chuyển sang chế độ Mã JSON để giữ nguyên nội dung.';
    }

    if (
      document.getElementById('wpm-source-tree-host') &&
      document.getElementById('wpm-tree-editor-host')
    ) {
      mountAllViews(parseNotice);
    } else {
      scheduleMountRetry(parseNotice, false);
    }

    return {
      ok: true,
      mode: state.mode,
      hasParseError: Boolean(parseNotice),
      template: state.templateText,
    };
  }

  function applyPreset(presetKey) {
    var key = String(presetKey || '').trim().toUpperCase();
    var preset = state.presets[key];
    if (!preset || !preset.tree) {
      return { ok: false, mode: state.mode, error: 'Không tìm thấy mẫu cấu hình phù hợp.' };
    }

    state.tree = deepClone(preset.tree);
    var tpl =
      typeof preset.template === 'string' && preset.template.trim()
        ? preset.template
        : compileMapperTreeToTemplate(state.tree, 2);

    state.compileError = null;
    state.collapsedTargetPaths = {};
    state.templateText = tpl;
    state.treeDirty = false;
    state.mode = 'visual';
    setParseNotice('', false);
    syncTextareaValue(tpl);
    renderVisualTree();
    applyModeVisibility('visual');
    emitLatestTemplateNow(tpl, 'visual', null);
    pushTemplateToDash(tpl, 'visual', true, null);

    return { ok: true, mode: 'visual', template: tpl };
  }

  function applyImportedTree(tree, templateText) {
    if (!tree || typeof tree !== 'object' || !tree.type) {
      return { ok: false, mode: state.mode, error: 'Cây cấu trúc nhập vào không hợp lệ.' };
    }

    if (syncTimer !== null) {
      clearTimeout(syncTimer);
      syncTimer = null;
    }

    state.tree = deepClone(tree);
    var tpl =
      typeof templateText === 'string' && templateText.trim()
        ? templateText
        : compileMapperTreeToTemplate(state.tree, 2);

    state.compileError = null;
    state.collapsedTargetPaths = {};
    state.templateText = tpl;
    state.treeDirty = false;
    state.mode = 'visual';
    setParseNotice('', false);
    syncTextareaValue(tpl);
    renderVisualTree();
    applyModeVisibility('visual');
    emitLatestTemplateNow(tpl, 'visual', null);

    return { ok: true, mode: 'visual', template: tpl };
  }

  function setMode(mode) {
    var targetMode = mode === 'code' ? 'code' : 'visual';

    if (targetMode === 'code') {
      if (state.treeDirty && state.tree) {
        try {
          var compiled = compileMapperTreeToTemplate(state.tree, 2);
          state.compileError = null;
          state.templateText = compiled;
          state.treeDirty = false;
          syncTextareaValue(compiled);
          setParseNotice('', false);
        } catch (err) {
          var compErr =
            err && err.message
              ? err.message
              : 'Không thể biên dịch cây trực quan sang Mã JSON.';
          state.compileError = compErr;
          setParseNotice(compErr, true);
          if (syncTimer !== null) {
            clearTimeout(syncTimer);
            syncTimer = null;
          }
          emitLatestTemplateNow(state.templateText, state.mode, compErr);
          emitDashSyncNow(state.templateText, state.mode, compErr);
          return { ok: false, mode: state.mode, error: compErr, template: state.templateText };
        }
      } else {
        // API-001: giữ nguyên nguyên văn nội dung trong #wpm-raw-json-input khi chưa chỉnh cây
        var existingTa = findRawTextarea();
        if (existingTa) {
          state.templateText = existingTa.value;
        }
      }

      state.compileError = null;
      state.mode = 'code';
      applyModeVisibility('code');
      emitLatestTemplateNow(state.templateText, 'code', null);
      pushTemplateToDash(state.templateText, 'code', true, null);
      return { ok: true, mode: 'code', error: null, template: state.templateText };
    }

    // Chuyển sang "visual"
    var rawTa = findRawTextarea();
    var rawText = rawTa ? rawTa.value : state.templateText;

    if (state.mode === 'visual' && state.tree) {
      applyModeVisibility('visual');
      return { ok: true, mode: 'visual', error: null, template: state.templateText };
    }

    try {
      var parsedTree = parseTemplateToMapperTree(rawText);
      state.tree = parsedTree;
      state.collapsedTargetPaths = {};
      state.templateText = rawText;
      state.treeDirty = false;
      state.compileError = null;
      state.mode = 'visual';
      setParseNotice('', false);
      renderVisualTree();
      applyModeVisibility('visual');
      emitLatestTemplateNow(state.templateText, 'visual', null);
      pushTemplateToDash(state.templateText, 'visual', true, null);
      return { ok: true, mode: 'visual', error: null, template: state.templateText };
    } catch (err2) {
      var parseErr =
        err2 && err2.message
          ? err2.message
          : 'Mẫu JSON hiện chưa hợp lệ nên chưa thể chuyển sang chế độ Trực quan.';
      state.mode = 'code';
      applyModeVisibility('code');
      setParseNotice(parseErr, true);
      emitLatestTemplateNow(rawText, 'code', null);
      return { ok: false, mode: 'code', error: parseErr, template: rawText };
    }
  }

  function filterSourceTree(queryText) {
    var nextQuery = typeof queryText === 'string' ? queryText : '';
    if (nextQuery === state.searchQuery) {
      return { ok: true, query: state.searchQuery };
    }
    state.searchQuery = nextQuery;
    renderSourceTree();
    return { ok: true, query: state.searchQuery };
  }

  function fallbackCopyText(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.left = '-9999px';
    ta.style.top = '0';
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand('copy');
    } catch (_err) {
      // Bỏ qua nếu trình duyệt chặn execCommand
    }
    document.body.removeChild(ta);
  }

  function copyPreviewText() {
    var pre = document.getElementById('wpm-live-preview-pre');
    var text = pre ? pre.textContent || '' : '';
    if (!text) {
      return { ok: false, copied: false, ts: Date.now() };
    }

    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      navigator.clipboard.writeText(text).catch(function () {
        fallbackCopyText(text);
      });
    } else {
      fallbackCopyText(text);
    }

    return { ok: true, copied: true, ts: Date.now() };
  }

  window.ReconWebhookMapper = {
    initContext: initContext,
    applyPreset: applyPreset,
    applyImportedTree: applyImportedTree,
    setMode: setMode,
    filterSourceTree: filterSourceTree,
    copyPreviewText: copyPreviewText,
    parseTemplateToMapperTree: parseTemplateToMapperTree,
    compileMapperTreeToTemplate: compileMapperTreeToTemplate,
    convertNodeType: convertNodeType,
    moveTreeNode: moveTreeNode,
    getState: function () {
      return {
        mode: state.mode,
        treeDirty: state.treeDirty,
        compileError: state.compileError,
        sampleEventType: state.sampleEventType,
        templateText: state.templateText,
      };
    },
  };
})();
