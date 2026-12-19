/**
 * ReconHub — Semantic Model Studio Clientside Renderer & Interactions (UI-012).
 *
 * Render cả Model Explorer lẫn Star Schema Canvas bằng DOM thuần
 * (DocumentFragment + createElement/createElementNS + textContent, tuyệt đối
 * không dùng innerHTML với dữ liệu động) vào 2 host div rỗng tách biệt khỏi React:
 * - #rms-explorer-body: cây Fact/Dim/Bridge/Chưa gán, Cột, Quan hệ, Measures
 * - #rm-canvas-container: Entity Cards, SVG Bezier connectors, Zoom/Fit/Drag/Connect
 *
 * Đảm bảo:
 * - Tìm kiếm Explorer, đóng/mở cột, chọn/highlight, Zoom/Fit chạy 0ms clientside.
 * - Loại bỏ toàn bộ dict ID pattern-matching trên Explorer & Canvas (giảm ~770 Dash nodes).
 * - Không gọi external CDN Iconify cho icon lặp lại trong Explorer/Canvas.
 */
(function () {
  'use strict';

  var NS = 'http://www.w3.org/2000/svg';
  var CONTAINER_ID = 'rm-canvas-container';
  var INNER_ID = 'rm-canvas-inner';
  var SVG_HOST_ID = 'rms-rel-svg-layer';
  var EXPLORER_HOST_ID = 'rms-explorer-body';

  var CARD_WIDTH = 252;
  var CARD_HEADER_H = 34;
  var COL_ROW_H = 24;
  var CARD_PAD_BOTTOM = 8;
  var MAX_CARD_COLS = 16;
  var MIN_CARD_H = 68;
  var MIN_CANVAS_W = 1120;
  var MIN_CANVAS_H = 680;

  var ROLE_GROUPS = [
    { code: 'FACT', label: 'Fact', cls: 'role-blue' },
    { code: 'DIMENSION', label: 'Dimension', cls: 'role-teal' },
    { code: 'BRIDGE', label: 'Bridge', cls: 'role-grape' },
    { code: 'UNCLASSIFIED', label: 'Chưa phân loại', cls: 'role-gray' },
  ];
  var ROLE_SHORT = {
    FACT: 'FACT',
    DIMENSION: 'DIM',
    BRIDGE: 'BRIDGE',
    UNCLASSIFIED: 'CHƯA GÁN',
  };
  var ROLE_CLS = {
    FACT: 'role-blue',
    DIMENSION: 'role-teal',
    BRIDGE: 'role-grape',
    UNCLASSIFIED: 'role-gray',
  };

  var state = {
    bundle: null,
    selection: null,
    expanded: [],
    zoom: 1.0,
    lastFocusSeq: 0,
    lastZoomFitClick: 0,
    lastZoomInClick: 0,
    lastZoomOutClick: 0,
    skipObserver: false,
  };

  var mode = null; // 'card' | 'connect' | 'pan' | null
  var dragState = {};
  var suppressClick = false;
  var rafScheduled = false;

  function setProps(id, props) {
    if (window.dash_clientside && typeof window.dash_clientside.set_props === 'function') {
      try {
        window.dash_clientside.set_props(id, props);
      } catch (err) {
        console.error('semantic_model_canvas set_props error:', id, err);
      }
    }
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgEl(tag, attrs) {
    var node = document.createElementNS(NS, tag);
    if (attrs) {
      var keys = Object.keys(attrs);
      for (var i = 0; i < keys.length; i++) {
        node.setAttribute(keys[i], String(attrs[keys[i]]));
      }
    }
    return node;
  }

  function makeIcon(name, size) {
    var px = size || 12;
    var s = svgEl('svg', {
      width: px,
      height: px,
      viewBox: '0 0 24 24',
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': '2',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true',
      class: 'rms-inline-icon',
    });
    if (name === 'chevron-down') {
      s.appendChild(svgEl('path', { d: 'm6 9 6 6 6-6' }));
    } else if (name === 'chevron-right') {
      s.appendChild(svgEl('path', { d: 'm9 18 6-6-6-6' }));
    } else if (name === 'key') {
      s.appendChild(svgEl('circle', { cx: '7.5', cy: '15.5', r: '4.5' }));
      s.appendChild(svgEl('path', { d: 'm10.7 12.3 9.3-9.3' }));
      s.appendChild(svgEl('path', { d: 'm16.5 6.5 3 3' }));
    } else if (name === 'link') {
      s.appendChild(svgEl('path', { d: 'M9 17H7A5 5 0 0 1 7 7h2' }));
      s.appendChild(svgEl('path', { d: 'M15 7h2a5 5 0 1 1 0 10h-2' }));
      s.appendChild(svgEl('path', { d: 'M8 12h8' }));
    } else if (name === 'eye-off') {
      s.appendChild(svgEl('path', { d: 'M10.7 5.1A10.9 10.9 0 0 1 12 5c7 0 10 7 10 7a13 13 0 0 1-1.7 2.7' }));
      s.appendChild(svgEl('path', { d: 'M6.6 6.6A13.5 13.5 0 0 0 2 12s3 7 10 7a9.7 9.7 0 0 0 5.4-1.6' }));
      s.appendChild(svgEl('path', { d: 'm2 2 20 20' }));
    } else if (name === 'rel') {
      s.appendChild(svgEl('circle', { cx: '12', cy: '12', r: '3' }));
      s.appendChild(svgEl('path', { d: 'M3 12h6M15 12h6' }));
    } else if (name === 'sigma') {
      s.appendChild(svgEl('path', { d: 'M18 7V4H6l6 8-6 8h12v-3' }));
    } else {
      s.appendChild(svgEl('rect', { x: '3', y: '3', width: '18', height: '18', rx: '2' }));
      s.appendChild(svgEl('path', { d: 'M9 3v18M15 3v18' }));
    }
    return s;
  }

  function sameSelection(a, b) {
    if (!a && !b) return true;
    if (!a || !b) return false;
    return (
      String(a.kind || '') === String(b.kind || '') &&
      String(a.id == null ? '' : a.id) === String(b.id == null ? '' : b.id) &&
      String(a.table_id == null ? '' : a.table_id) === String(b.table_id == null ? '' : b.table_id)
    );
  }

  function getVisibleFields(tbl) {
    var fields = Array.isArray(tbl && tbl.fields) ? tbl.fields : [];
    return fields.slice(0, MAX_CARD_COLS);
  }

  function tableBox(tbl) {
    var fields = Array.isArray(tbl && tbl.fields) ? tbl.fields : [];
    var vis = getVisibleFields(tbl);
    var extraFooter = fields.length > MAX_CARD_COLS ? 20 : 0;
    var h = Math.max(MIN_CARD_H, CARD_HEADER_H + vis.length * COL_ROW_H + CARD_PAD_BOTTOM + extraFooter);
    return {
      x: parseInt(tbl.pos_x || 0, 10) || 0,
      y: parseInt(tbl.pos_y || 0, 10) || 0,
      w: CARD_WIDTH,
      h: h,
    };
  }

  function computeCanvasFit(tables, viewportW, viewportH) {
    if (!Array.isArray(tables) || !tables.length) return 1.0;
    var vw = viewportW || 800;
    var vh = viewportH || 560;
    var maxX = 0;
    var maxY = 0;
    for (var i = 0; i < tables.length; i++) {
      var b = tableBox(tables[i]);
      if (b.x + b.w > maxX) maxX = b.x + b.w;
      if (b.y + b.h > maxY) maxY = b.y + b.h;
    }
    maxX += 64;
    maxY += 64;
    if (maxX <= 0 || maxY <= 0) return 1.0;
    var ratio = Math.min(vw / maxX, vh / maxY);
    var clamped = Math.max(0.4, Math.min(1.25, ratio));
    return Math.round(clamped * 100) / 100;
  }

  function columnYOffset(tbl, colName, boxH) {
    var vis = getVisibleFields(tbl);
    var target = String(colName || '').trim().toUpperCase();
    for (var i = 0; i < vis.length; i++) {
      if (String(vis[i].source_column || '').trim().toUpperCase() === target) {
        return CARD_HEADER_H + i * COL_ROW_H + Math.floor(COL_ROW_H / 2);
      }
    }
    return Math.min(boxH - 14, CARD_HEADER_H + 14);
  }

  function buildConnectors(tables, rels, selection) {
    var tableMap = Object.create(null);
    var boxMap = Object.create(null);
    for (var ti = 0; ti < tables.length; ti++) {
      var tbl = tables[ti];
      var tid = Number(tbl.id);
      tableMap[tid] = tbl;
      boxMap[tid] = tableBox(tbl);
    }

    var selKind = selection && selection.kind;
    var selId = selection && selection.id != null ? Number(selection.id) : null;
    var selTid = selKind === 'table' ? selId : null;
    var selRid = selKind === 'relationship' ? selId : null;
    var hasSel = selTid !== null || selRid !== null;

    var out = [];
    for (var i = 0; i < rels.length; i++) {
      var rel = rels[i];
      var rid = Number(rel.id);
      var srcId = Number(rel.from_table_id);
      var dstId = Number(rel.to_table_id);
      var sb = boxMap[srcId];
      var db = boxMap[dstId];
      if (!sb || !db) continue;

      var y1 = sb.y + columnYOffset(tableMap[srcId], rel.from_column, sb.h);
      var y2 = db.y + columnYOffset(tableMap[dstId], rel.to_column, db.h);
      var srcCx = sb.x + sb.w / 2;
      var dstCx = db.x + db.w / 2;
      var x1, x2, dirX;
      if (dstCx >= srcCx) {
        x1 = sb.x + sb.w;
        x2 = db.x;
        dirX = 1;
      } else {
        x1 = sb.x;
        x2 = db.x + db.w;
        dirX = -1;
      }
      var curve = Math.max(48, Math.floor(Math.abs(x2 - x1) / 2));
      var cx1 = x1 + dirX * curve;
      var cx2 = x2 - dirX * curve;
      var valSt = String(rel.validation_status || '').toUpperCase();
      var isActive = rel.is_active !== false;
      var stateCls = 'normal';
      if (rid === selRid) stateCls = 'selected';
      else if (selTid !== null && (srcId === selTid || dstId === selTid)) stateCls = 'related';
      else if (valSt === 'ERROR') stateCls = 'error';
      else if (valSt === 'WARNING') stateCls = 'warning';
      else if (!isActive) stateCls = 'inactive';
      else if (hasSel) stateCls = 'dimmed';

      var card = String(rel.cardinality || 'MANY_TO_ONE');
      out.push({
        id: rid,
        name: String(rel.name || ''),
        from_table_id: srcId,
        to_table_id: dstId,
        from_column: String(rel.from_column || ''),
        to_column: String(rel.to_column || ''),
        cardinality: card,
        label: card === 'MANY_TO_ONE' ? '*:1' : '1:1',
        is_active: isActive,
        mid_x: Math.round((x1 + x2) / 2),
        mid_y: Math.round((y1 + y2) / 2),
        path_d: 'M ' + x1 + ' ' + y1 + ' C ' + cx1 + ' ' + y1 + ', ' + cx2 + ' ' + y2 + ', ' + x2 + ' ' + y2,
        state_cls: stateCls,
      });
    }
    return { connectors: out, boxMap: boxMap };
  }

  function buildEmptyState(title, desc, btnLabel, actionName) {
    var box = el('div', 'rms-empty-box');
    box.appendChild(el('div', 'rms-empty-title', title));
    if (desc) box.appendChild(el('div', 'rms-empty-desc', desc));
    if (btnLabel && actionName) {
      var btn = el('button', 'rms-empty-action-btn', btnLabel);
      btn.type = 'button';
      btn.setAttribute('data-rms-empty-action', actionName);
      box.appendChild(btn);
    }
    return box;
  }

  function renderExplorer(bundle, selection, query, expandedTables) {
    var host = document.getElementById(EXPLORER_HOST_ID);
    if (!host) {
      return window.dash_clientside ? window.dash_clientside.no_update : '';
    }
    state.bundle = bundle || null;
    state.selection = selection || null;
    state.expanded = Array.isArray(expandedTables) ? expandedTables.map(Number) : [];

    var tables = Array.isArray(bundle && bundle.tables) ? bundle.tables : [];
    var rels = Array.isArray(bundle && bundle.relationships) ? bundle.relationships : [];
    var measures = Array.isArray(bundle && bundle.measures) ? bundle.measures : [];
    var q = String(query || '').trim().toLowerCase();
    var selKind = selection && selection.kind;
    var selId = selection && selection.id != null ? Number(selection.id) : null;

    var expandedSet = Object.create(null);
    if (Array.isArray(expandedTables)) {
      for (var ei = 0; ei < expandedTables.length; ei++) {
        expandedSet[Number(expandedTables[ei])] = true;
      }
    } else if (selKind === 'table' && selId != null) {
      expandedSet[selId] = true;
    } else if (selKind === 'field' && selection && selection.table_id != null) {
      expandedSet[Number(selection.table_id)] = true;
    }

    var frag = document.createDocumentFragment();
    if (!tables.length) {
      var empWrap = el('div', 'rms-exp-pad');
      empWrap.appendChild(
        buildEmptyState(
          'Mô hình chưa có bảng nào',
          'Bấm Thêm bảng để nạp bảng/view từ Data Source.',
          'Thêm bảng',
          'add-table'
        )
      );
      frag.appendChild(empWrap);
      host.replaceChildren(frag);
      return '';
    }

    var tableById = Object.create(null);
    for (var ti = 0; ti < tables.length; ti++) {
      tableById[Number(tables[ti].id)] = tables[ti];
    }

    var root = el('div', 'rms-exp-root');
    var matchedAny = false;

    for (var gi = 0; gi < ROLE_GROUPS.length; gi++) {
      var grp = ROLE_GROUPS[gi];
      var roleTables = [];
      for (var rti = 0; rti < tables.length; rti++) {
        var rRole = String(tables[rti].table_role || 'UNCLASSIFIED').toUpperCase();
        if (rRole === grp.code) roleTables.push(tables[rti]);
      }
      if (!roleTables.length) continue;

      var groupNodes = [];
      for (var k = 0; k < roleTables.length; k++) {
        var tbl = roleTables[k];
        var tid = Number(tbl.id);
        var fields = Array.isArray(tbl.fields) ? tbl.fields : [];
        var tblHay = (
          String(tbl.alias || '') + ' ' +
          String(tbl.source_object || '') + ' ' +
          String(tbl.display_name || '')
        ).toLowerCase();
        var tblMatch = !q || tblHay.indexOf(q) !== -1;

        var matchedFieldIds = Object.create(null);
        var matchedFieldCount = 0;
        if (q) {
          for (var fi = 0; fi < fields.length; fi++) {
            var ff = fields[fi];
            var fHay = (
              String(ff.source_column || '') + ' ' +
              String(ff.field_code || '') + ' ' +
              String(ff.display_name || '')
            ).toLowerCase();
            if (fHay.indexOf(q) !== -1) {
              matchedFieldIds[Number(ff.id)] = true;
              matchedFieldCount++;
            }
          }
        }
        if (q && !tblMatch && matchedFieldCount === 0) continue;

        matchedAny = true;
        var isExpanded = matchedFieldCount > 0 || Boolean(expandedSet[tid]);
        var isSelected = selKind === 'table' && selId === tid;

        var btn = el('button', isSelected ? 'rms-table-row active' : 'rms-table-row');
        btn.type = 'button';
        btn.setAttribute('data-rms-exp-kind', 'table');
        btn.setAttribute('data-rms-id', String(tid));
        btn.setAttribute('aria-label', 'Bảng ' + String(tbl.source_object || tbl.alias || ''));

        var innerRow = el('span', 'rms-exp-tbl-inner');
        var left = el('span', 'rms-exp-tbl-left');
        left.appendChild(makeIcon(isExpanded ? 'chevron-down' : 'chevron-right', 13));
        left.appendChild(el('span', 'rh-code rms-exp-tbl-name', tbl.alias || tbl.source_object || ''));
        innerRow.appendChild(left);
        innerRow.appendChild(el('span', 'rms-card-role-badge ' + grp.cls, String(fields.length)));
        btn.appendChild(innerRow);
        groupNodes.push(btn);

        if (isExpanded && fields.length) {
          var colStack = el('div', 'rms-exp-col-stack');
          for (var ci = 0; ci < fields.length; ci++) {
            var fld = fields[ci];
            var fid = Number(fld.id);
            var isFMatch = q && Boolean(matchedFieldIds[fid]);
            var fSel = selKind === 'field' && selId === fid;
            var fCls = isFMatch
              ? 'rms-col-item rms-match'
              : (fSel ? 'rms-col-item active' : 'rms-col-item');
            var iconName = fld.is_pk
              ? 'key'
              : (fld.is_fk ? 'link' : (fld.is_visible === false ? 'eye-off' : 'col'));

            var fBtn = el('button', fCls);
            fBtn.type = 'button';
            fBtn.setAttribute('data-rms-exp-kind', 'field');
            fBtn.setAttribute('data-rms-id', String(fid));
            fBtn.setAttribute('data-rms-table-id', String(tid));
            fBtn.setAttribute('aria-label', 'Cột ' + String(fld.source_column || ''));

            var fRow = el('span', 'rms-exp-col-row');
            fRow.appendChild(makeIcon(iconName, 12));
            fRow.appendChild(el('span', 'rh-code rms-exp-col-name', fld.source_column || fld.field_code || ''));
            fRow.appendChild(el('span', 'rms-exp-col-type', fld.data_type || ''));
            fBtn.appendChild(fRow);
            colStack.appendChild(fBtn);
          }
          groupNodes.push(colStack);
        }
      }

      if (groupNodes.length) {
        var sec = el('div', 'rms-exp-section');
        sec.appendChild(el('div', 'rms-exp-section-title', grp.label + ' (' + roleTables.length + ')'));
        var list = el('div', 'rms-exp-list');
        for (var gn = 0; gn < groupNodes.length; gn++) list.appendChild(groupNodes[gn]);
        sec.appendChild(list);
        root.appendChild(sec);
      }
    }

    if (q && !matchedAny) {
      var noMatchWrap = el('div', 'rms-exp-pad');
      noMatchWrap.appendChild(
        buildEmptyState(
          'Không khớp bảng hoặc cột',
          'Thử từ khóa khác hoặc xóa bộ lọc trong Explorer.',
          'Xóa tìm kiếm',
          'clear-search'
        )
      );
      frag.appendChild(noMatchWrap);
      host.replaceChildren(frag);
      return '';
    }

    var relSec = el('div', 'rms-exp-section');
    relSec.appendChild(el('div', 'rms-exp-section-title rms-exp-section-mt', 'Quan hệ (' + rels.length + ')'));
    var relList = el('div', 'rms-exp-list');
    var relCount = 0;
    for (var ri = 0; ri < rels.length; ri++) {
      var rel = rels[ri];
      var rid = Number(rel.id);
      var srcT = (tableById[Number(rel.from_table_id)] || {}).alias || ('T#' + rel.from_table_id);
      var dstT = (tableById[Number(rel.to_table_id)] || {}).alias || ('T#' + rel.to_table_id);
      var rLabel = srcT + ' → ' + dstT;
      if (q && (rLabel + ' ' + String(rel.name || '')).toLowerCase().indexOf(q) === -1) continue;
      relCount++;
      var isRelSel = selKind === 'relationship' && selId === rid;
      var rBtn = el('button', isRelSel ? 'rms-table-row active' : 'rms-table-row');
      rBtn.type = 'button';
      rBtn.setAttribute('data-rms-exp-kind', 'relationship');
      rBtn.setAttribute('data-rms-id', String(rid));
      rBtn.setAttribute('aria-label', 'Quan hệ ' + rLabel);
      var rRow = el('span', 'rms-exp-col-row');
      rRow.appendChild(makeIcon('rel', 13));
      rRow.appendChild(el('span', 'rh-code rms-exp-col-name', rLabel));
      rRow.appendChild(el('span', 'rms-card-role-badge role-blue', rel.cardinality === 'MANY_TO_ONE' ? '*:1' : '1:1'));
      rBtn.appendChild(rRow);
      relList.appendChild(rBtn);
    }
    if (!relCount) relList.appendChild(el('div', 'rms-exp-empty-line', 'Chưa có quan hệ nào.'));
    relSec.appendChild(relList);
    root.appendChild(relSec);

    var mSec = el('div', 'rms-exp-section');
    mSec.appendChild(el('div', 'rms-exp-section-title rms-exp-section-mt', 'Measures (' + measures.length + ')'));
    var mList = el('div', 'rms-exp-list');
    if (measures.length) {
      for (var mi = 0; mi < measures.length; mi++) {
        var m = measures[mi];
        var mid = Number(m.id);
        var isMSel = selKind === 'measure' && selId === mid;
        var mBtn = el('button', isMSel ? 'rms-table-row active' : 'rms-table-row');
        mBtn.type = 'button';
        mBtn.setAttribute('data-rms-exp-kind', 'measure');
        mBtn.setAttribute('data-rms-id', String(mid));
        mBtn.setAttribute('aria-label', 'Measure ' + String(m.code || ''));
        var mRow = el('span', 'rms-exp-col-row');
        mRow.appendChild(makeIcon('sigma', 13));
        mRow.appendChild(el('span', 'rms-exp-col-name', m.name || m.code || ''));
        mRow.appendChild(el('span', 'rms-card-role-badge role-grape', m.measure_type || 'SIMPLE'));
        mBtn.appendChild(mRow);
        mList.appendChild(mBtn);
      }
    } else {
      mList.appendChild(el('div', 'rms-exp-empty-line', 'Chưa có measure.'));
    }
    mSec.appendChild(mList);
    root.appendChild(mSec);

    frag.appendChild(root);
    host.replaceChildren(frag);
    return '';
  }

  function renderCanvas(bundle, selection, zoom, focusSeq) {
    var container = document.getElementById(CONTAINER_ID);
    if (!container) {
      return window.dash_clientside ? window.dash_clientside.no_update : '';
    }
    var z = Number(zoom || 1.0);
    if (isNaN(z) || z <= 0) z = 1.0;
    state.bundle = bundle || null;
    state.selection = selection || null;
    state.zoom = z;

    var zoomLbl = document.getElementById('rms-zoom-label');
    if (zoomLbl) zoomLbl.textContent = Math.round(z * 100) + '%';

    var tables = Array.isArray(bundle && bundle.tables) ? bundle.tables : [];
    var rels = Array.isArray(bundle && bundle.relationships) ? bundle.relationships : [];
    var frag = document.createDocumentFragment();

    if (!tables.length) {
      frag.appendChild(
        buildEmptyState(
          'Canvas mô hình đang trống',
          'Thêm các bảng Fact / Dimension từ Explorer để bắt đầu vẽ mô hình.',
          'Thêm bảng',
          'add-table'
        )
      );
      state.skipObserver = true;
      container.replaceChildren(frag);
      state.skipObserver = false;
      return '';
    }

    var built = buildConnectors(tables, rels, selection);
    var connectors = built.connectors;
    var boxMap = built.boxMap;

    var selKind = selection && selection.kind;
    var selId = selection && selection.id != null ? Number(selection.id) : null;
    var relatedTables = Object.create(null);
    var hasRelated = false;
    if (selKind === 'table' && selId != null) {
      relatedTables[selId] = true;
      hasRelated = true;
      for (var ci1 = 0; ci1 < connectors.length; ci1++) {
        var cc1 = connectors[ci1];
        if (cc1.from_table_id === selId || cc1.to_table_id === selId) {
          relatedTables[cc1.from_table_id] = true;
          relatedTables[cc1.to_table_id] = true;
        }
      }
    } else if (selKind === 'relationship' && selId != null) {
      for (var ci2 = 0; ci2 < connectors.length; ci2++) {
        var cc2 = connectors[ci2];
        if (cc2.id === selId) {
          relatedTables[cc2.from_table_id] = true;
          relatedTables[cc2.to_table_id] = true;
          hasRelated = true;
        }
      }
    }

    var maxRight = 0;
    var maxBottom = 0;
    for (var bi = 0; bi < tables.length; bi++) {
      var bb = boxMap[Number(tables[bi].id)];
      if (bb.x + bb.w > maxRight) maxRight = bb.x + bb.w;
      if (bb.y + bb.h > maxBottom) maxBottom = bb.y + bb.h;
    }
    var canvasW = Math.max(MIN_CANVAS_W, maxRight + 120);
    var canvasH = Math.max(MIN_CANVAS_H, maxBottom + 120);

    var inner = el('div');
    inner.id = INNER_ID;
    inner.style.position = 'relative';
    inner.style.width = canvasW + 'px';
    inner.style.height = canvasH + 'px';
    inner.style.transform = 'scale(' + z + ')';
    inner.style.transformOrigin = '0 0';
    inner.setAttribute('data-zoom', String(z));
    inner.setAttribute('data-w', String(canvasW));
    inner.setAttribute('data-h', String(canvasH));

    var svgHost = el('div', 'rms-rel-svg');
    svgHost.id = SVG_HOST_ID;
    svgHost.style.width = canvasW + 'px';
    svgHost.style.height = canvasH + 'px';
    svgHost.setAttribute('data-width', String(canvasW));
    svgHost.setAttribute('data-height', String(canvasH));
    svgHost.setAttribute('data-rels', JSON.stringify(connectors));
    inner.appendChild(svgHost);

    for (var rci = 0; rci < connectors.length; rci++) {
      var c = connectors[rci];
      var chip = el('button', 'rms-rel-chip ' + c.state_cls, c.label);
      chip.type = 'button';
      chip.style.left = Math.max(4, c.mid_x - 18) + 'px';
      chip.style.top = Math.max(4, c.mid_y - 11) + 'px';
      chip.title = c.name + ' (' + c.from_column + ' → ' + c.to_column + ')';
      chip.setAttribute('data-rel-id', String(c.id));
      chip.setAttribute('aria-label', 'Quan hệ ' + c.name + ' ' + c.label);
      inner.appendChild(chip);
    }

    for (var ti = 0; ti < tables.length; ti++) {
      var tbl = tables[ti];
      var tid = Number(tbl.id);
      var box = boxMap[tid];
      var role = String(tbl.table_role || 'UNCLASSIFIED').toUpperCase();
      var fields = Array.isArray(tbl.fields) ? tbl.fields : [];
      var visFields = getVisibleFields(tbl);

      var cardCls = 'rms-entity-card';
      if (selKind === 'table' && selId === tid) cardCls += ' selected';
      else if (selKind === 'field' && selection && Number(selection.table_id) === tid) cardCls += ' selected';
      else if (hasRelated && relatedTables[tid]) cardCls += ' related';
      else if (hasRelated) cardCls += ' dimmed';

      var card = el('div', cardCls);
      card.style.left = box.x + 'px';
      card.style.top = box.y + 'px';
      card.style.width = box.w + 'px';
      card.style.minHeight = box.h + 'px';
      card.style.zIndex = '2';
      card.setAttribute('data-table-id', String(tid));

      var hdr = el('div', 'rms-entity-header');
      hdr.setAttribute('data-drag-handle', String(tid));
      hdr.appendChild(el('span', 'rh-code rms-card-title', tbl.alias || tbl.source_object || ''));
      hdr.appendChild(
        el('span', 'rms-card-role-badge ' + (ROLE_CLS[role] || 'role-gray'), ROLE_SHORT[role] || role)
      );
      card.appendChild(hdr);

      var colWrap = el('div');
      var tblAlias = String(tbl.alias || tbl.source_object || '');
      for (var fi = 0; fi < visFields.length; fi++) {
        var fld = visFields[fi];
        var fid = Number(fld.id);
        var colName = String(fld.source_column || '');
        var isFSel = selKind === 'field' && selId === fid;
        var colRow = el('div', isFSel ? 'rms-entity-col selected' : 'rms-entity-col');
        colRow.setAttribute('data-table-id', String(tid));
        colRow.setAttribute('data-field-id', String(fid));
        colRow.setAttribute('data-column', colName);

        var cLeft = el('div', 'rms-col-left');
        var dotL = el('span', 'rms-port-dot rms-port-left');
        dotL.title = 'Kéo nối từ ' + tblAlias + '.' + colName;
        dotL.setAttribute('data-table-id', String(tid));
        dotL.setAttribute('data-column', colName);
        cLeft.appendChild(dotL);

        var hasKeyBadge = false;
        if (fld.is_pk) {
          cLeft.appendChild(el('span', 'rms-col-badge is-pk', 'PK'));
          hasKeyBadge = true;
        }
        if (fld.is_fk) {
          cLeft.appendChild(el('span', 'rms-col-badge is-fk', 'FK'));
          hasKeyBadge = true;
        }
        if (!hasKeyBadge && fld.field_role === 'MEASURE_CANDIDATE') {
          cLeft.appendChild(el('span', 'rms-col-badge is-meas', 'Σ'));
        }
        if (fld.is_visible === false) {
          cLeft.appendChild(makeIcon('eye-off', 11));
        }
        cLeft.appendChild(el('span', 'rh-code rms-col-name', colName));

        var cRight = el('div', 'rms-col-right');
        cRight.appendChild(el('span', 'rh-code rms-col-type', fld.data_type || ''));
        var dotR = el('span', 'rms-port-dot rms-port-right');
        dotR.title = 'Kéo nối từ ' + tblAlias + '.' + colName;
        dotR.setAttribute('data-table-id', String(tid));
        dotR.setAttribute('data-column', colName);
        cRight.appendChild(dotR);

        colRow.appendChild(cLeft);
        colRow.appendChild(cRight);
        colWrap.appendChild(colRow);
      }

      if (fields.length > MAX_CARD_COLS) {
        colWrap.appendChild(
          el('div', 'rms-col-more', '+' + (fields.length - MAX_CARD_COLS) + ' cột nữa (xem ở Explorer)')
        );
      }
      card.appendChild(colWrap);
      inner.appendChild(card);
    }

    frag.appendChild(inner);
    state.skipObserver = true;
    container.replaceChildren(frag);
    state.skipObserver = false;

    renderSvgLayer();

    var fSeq = Number(focusSeq || 0);
    if (fSeq > 0 && fSeq !== state.lastFocusSeq) {
      state.lastFocusSeq = fSeq;
      var target = inner.querySelector('.rms-entity-card.selected') || inner.querySelector('.rms-rel-chip.selected');
      if (target && target.scrollIntoView) {
        target.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'center' });
      }
    }
    return '';
  }

  function handleZoomButtons(zoomIn, zoomOut, zoomFit, curZoom, bundle) {
    var no = window.dash_clientside ? window.dash_clientside.no_update : null;
    var ctx = window.dash_clientside && window.dash_clientside.callback_context;
    if (!ctx || !ctx.triggered || !ctx.triggered.length) return no;
    var item = ctx.triggered[0];
    if (!item || !item.value) return no;
    var pid = item.prop_id || '';
    var z = Number(curZoom || state.zoom || 1.0);
    var nextZ = z;
    if (pid.indexOf('rms-zoom-in-btn') === 0) {
      if (Number(zoomIn || 0) === state.lastZoomInClick) return no;
      state.lastZoomInClick = Number(zoomIn || 0);
      nextZ = Math.round(Math.min(1.6, z + 0.15) * 100) / 100;
    } else if (pid.indexOf('rms-zoom-out-btn') === 0) {
      if (Number(zoomOut || 0) === state.lastZoomOutClick) return no;
      state.lastZoomOutClick = Number(zoomOut || 0);
      nextZ = Math.round(Math.max(0.4, z - 0.15) * 100) / 100;
    } else if (pid.indexOf('rms-zoom-fit-btn') === 0) {
      if (Number(zoomFit || 0) === state.lastZoomFitClick) return no;
      state.lastZoomFitClick = Number(zoomFit || 0);
      var tbls = Array.isArray(bundle && bundle.tables) ? bundle.tables : [];
      nextZ = computeCanvasFit(tbls);
    } else {
      return no;
    }
    if (nextZ === z) return no;
    return nextZ;
  }

  function getZoom(inner) {
    if (!inner) return 1;
    var z = parseFloat(inner.getAttribute('data-zoom') || '1');
    return isNaN(z) || z <= 0 ? 1 : z;
  }

  function clientToCanvas(container, inner, clientX, clientY) {
    var rect = inner.getBoundingClientRect();
    var z = getZoom(inner);
    return {
      x: (clientX - rect.left) / z,
      y: (clientY - rect.top) / z,
    };
  }

  function getCardBox(inner, tableId) {
    var cardEl = inner.querySelector('.rms-entity-card[data-table-id="' + tableId + '"]');
    if (!cardEl) return null;
    return {
      el: cardEl,
      x: parseFloat(cardEl.style.left || '0') || 0,
      y: parseFloat(cardEl.style.top || '0') || 0,
      w: cardEl.offsetWidth || CARD_WIDTH,
      h: cardEl.offsetHeight || 120,
    };
  }

  function getColumnCenterY(box, colName) {
    var cols = box.el.querySelectorAll('.rms-entity-col');
    var targetUpper = String(colName || '').toUpperCase();
    for (var i = 0; i < cols.length; i++) {
      var c = cols[i];
      if (String(c.getAttribute('data-column') || '').toUpperCase() === targetUpper) {
        return box.y + c.offsetTop + c.offsetHeight / 2;
      }
    }
    return box.y + Math.min(box.h - 14, 48);
  }

  function buildPathFromBoxes(srcBox, dstBox, y1, y2) {
    var srcCx = srcBox.x + srcBox.w / 2;
    var dstCx = dstBox.x + dstBox.w / 2;
    var x1, x2, dir;
    if (dstCx >= srcCx) {
      x1 = srcBox.x + srcBox.w;
      x2 = dstBox.x;
      dir = 1;
    } else {
      x1 = srcBox.x;
      x2 = dstBox.x + dstBox.w;
      dir = -1;
    }
    var curve = Math.max(48, Math.abs(x2 - x1) / 2);
    var cx1 = x1 + dir * curve;
    var cx2 = x2 - dir * curve;
    return {
      d: 'M ' + x1 + ' ' + y1 + ' C ' + cx1 + ' ' + y1 + ', ' + cx2 + ' ' + y2 + ', ' + x2 + ' ' + y2,
      midX: Math.round((x1 + x2) / 2),
      midY: Math.round((y1 + y2) / 2),
    };
  }

  function renderSvgLayer() {
    var host = document.getElementById(SVG_HOST_ID);
    var inner = document.getElementById(INNER_ID);
    if (!host || !inner) return;
    var relsJson = host.getAttribute('data-rels');
    var w = parseInt(host.getAttribute('data-width') || String(MIN_CANVAS_W), 10);
    var h = parseInt(host.getAttribute('data-height') || String(MIN_CANVAS_H), 10);
    var rels = [];
    try {
      rels = relsJson ? JSON.parse(relsJson) : [];
    } catch (_e) {
      rels = [];
    }

    var svg = host.querySelector('svg');
    if (!svg) {
      svg = svgEl('svg', { class: 'rms-rel-svg-el' });
      host.replaceChildren(svg);
    }
    svg.setAttribute('width', String(w));
    svg.setAttribute('height', String(h));
    svg.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
    var svgFrag = document.createDocumentFragment();

    for (var i = 0; i < rels.length; i++) {
      var rel = rels[i];
      var sb = getCardBox(inner, rel.from_table_id);
      var db = getCardBox(inner, rel.to_table_id);
      var pathD = rel.path_d;
      var midX = rel.mid_x;
      var midY = rel.mid_y;
      if (sb && db) {
        var y1 = getColumnCenterY(sb, rel.from_column);
        var y2 = getColumnCenterY(db, rel.to_column);
        var geom = buildPathFromBoxes(sb, db, y1, y2);
        pathD = geom.d;
        midX = geom.midX;
        midY = geom.midY;
      }

      var chip = inner.querySelector('.rms-rel-chip[data-rel-id="' + rel.id + '"]');
      if (chip) {
        chip.style.left = Math.max(4, midX - 18) + 'px';
        chip.style.top = Math.max(4, midY - 11) + 'px';
      }

      var g = svgEl('g');
      var visAttrs = {
        d: pathD,
        fill: 'none',
        class: 'rms-svg-path ' + (rel.state_cls || 'normal'),
      };
      if (!rel.is_active) visAttrs['stroke-dasharray'] = '5,4';
      g.appendChild(svgEl('path', visAttrs));
      g.appendChild(
        svgEl('path', {
          d: pathD,
          fill: 'none',
          stroke: 'transparent',
          'stroke-width': '14',
          class: 'rms-rel-hit',
          'data-rel-id': String(rel.id),
        })
      );
      svgFrag.appendChild(g);
    }

    var tempPath = svgEl('path', {
      id: 'rms-drag-temp-path',
      fill: 'none',
      class: 'rms-svg-path temp',
      'stroke-dasharray': '6,4',
    });
    tempPath.style.display = 'none';
    svgFrag.appendChild(tempPath);
    svg.replaceChildren(svgFrag);
  }

  function ensureExpanded(tid) {
    var num = Number(tid);
    if (!num) return;
    var cur = Array.isArray(state.expanded) ? state.expanded : [];
    if (cur.indexOf(num) === -1) {
      var next = cur.concat([num]).sort(function (a, b) { return a - b; });
      state.expanded = next;
      setProps('rms-expanded-tables-store', { data: next });
    }
  }

  function applySelection(nextSel) {
    if (sameSelection(state.selection, nextSel)) return;
    state.selection = nextSel;
    setProps('rms-selection-store', { data: nextSel });
  }

  function handleEmptyAction(action) {
    if (action === 'add-table') {
      setProps('rms-add-table-drawer', { opened: true });
      setProps('rms-picker-progress-wrap', { style: { display: 'block' } });
      setProps('rms-picker-fetch-req', { data: { ts: Date.now(), refresh: false } });
    } else if (action === 'clear-search') {
      setProps('rms-explorer-search', { value: '' });
    }
  }

  document.addEventListener('pointerdown', function (e) {
    if (e.button !== 0 && e.button !== 1) return;
    var container = document.getElementById(CONTAINER_ID);
    var inner = document.getElementById(INNER_ID);
    if (!container || !inner || !container.contains(e.target)) return;

    var portDot = e.target.closest('.rms-port-dot');
    if (portDot && e.button === 0) {
      e.preventDefault();
      var srcTid = parseInt(portDot.getAttribute('data-table-id') || '0', 10);
      var srcCol = portDot.getAttribute('data-column') || '';
      var pt = clientToCanvas(container, inner, e.clientX, e.clientY);
      mode = 'connect';
      suppressClick = false;
      dragState = {
        srcTid: srcTid,
        srcCol: srcCol,
        startX: pt.x,
        startY: pt.y,
        rawX: e.clientX,
        rawY: e.clientY,
      };
      return;
    }

    var handle = e.target.closest('.rms-entity-header[data-drag-handle]');
    if (handle && e.button === 0) {
      e.preventDefault();
      var card = handle.closest('.rms-entity-card');
      if (!card) return;
      mode = 'card';
      suppressClick = false;
      dragState = {
        card: card,
        tableId: parseInt(card.getAttribute('data-table-id') || '0', 10),
        origLeft: parseFloat(card.style.left || '0') || 0,
        origTop: parseFloat(card.style.top || '0') || 0,
        startX: e.clientX,
        startY: e.clientY,
        zoom: getZoom(inner),
      };
      return;
    }

    if (!e.target.closest('.rms-entity-card') && !e.target.closest('.rms-rel-chip') && !e.target.closest('.rms-rel-hit')) {
      mode = 'pan';
      suppressClick = false;
      dragState = {
        container: container,
        startX: e.clientX,
        startY: e.clientY,
        scrollLeft: container.scrollLeft,
        scrollTop: container.scrollTop,
      };
    }
  });

  document.addEventListener('pointermove', function (e) {
    if (!mode) return;
    var container = document.getElementById(CONTAINER_ID);
    var inner = document.getElementById(INNER_ID);
    if (!container || !inner) return;

    if (mode === 'card' && dragState.card) {
      var dxRaw = e.clientX - dragState.startX;
      var dyRaw = e.clientY - dragState.startY;
      if (Math.abs(dxRaw) > 3 || Math.abs(dyRaw) > 3) suppressClick = true;
      var nx = Math.max(16, Math.round(dragState.origLeft + dxRaw / dragState.zoom));
      var ny = Math.max(16, Math.round(dragState.origTop + dyRaw / dragState.zoom));
      dragState.card.style.left = nx + 'px';
      dragState.card.style.top = ny + 'px';
      dragState.lastX = nx;
      dragState.lastY = ny;
      window.requestAnimationFrame(renderSvgLayer);
      return;
    }

    if (mode === 'connect') {
      if (Math.abs(e.clientX - dragState.rawX) > 3 || Math.abs(e.clientY - dragState.rawY) > 3) {
        suppressClick = true;
      }
      var tempPath = document.getElementById('rms-drag-temp-path');
      if (tempPath) {
        var pt = clientToCanvas(container, inner, e.clientX, e.clientY);
        var x1 = dragState.startX;
        var y1 = dragState.startY;
        var x2 = pt.x;
        var y2 = pt.y;
        var dir = x2 >= x1 ? 1 : -1;
        var curve = Math.max(36, Math.abs(x2 - x1) / 2);
        tempPath.setAttribute('d', 'M ' + x1 + ' ' + y1 + ' C ' + (x1 + dir * curve) + ' ' + y1 + ', ' + (x2 - dir * curve) + ' ' + y2 + ', ' + x2 + ' ' + y2);
        tempPath.style.display = '';
      }
      inner.querySelectorAll('.rms-entity-col.drop-target').forEach(function (node) {
        node.classList.remove('drop-target');
      });
      var hoveredCol = e.target && e.target.closest ? e.target.closest('.rms-entity-col[data-table-id]') : null;
      if (hoveredCol) {
        var hTid = parseInt(hoveredCol.getAttribute('data-table-id') || '0', 10);
        if (hTid && hTid !== dragState.srcTid) {
          hoveredCol.classList.add('drop-target');
        }
      }
      return;
    }

    if (mode === 'pan' && dragState.container) {
      var pdx = e.clientX - dragState.startX;
      var pdy = e.clientY - dragState.startY;
      if (Math.abs(pdx) > 4 || Math.abs(pdy) > 4) suppressClick = true;
      dragState.container.scrollLeft = dragState.scrollLeft - pdx;
      dragState.container.scrollTop = dragState.scrollTop - pdy;
    }
  });

  document.addEventListener('pointerup', function (e) {
    if (!mode) return;
    var currentMode = mode;
    mode = null;

    if (currentMode === 'card' && suppressClick && dragState.tableId) {
      setProps('rms-drag-pos-store', {
        data: {
          table_id: dragState.tableId,
          pos_x: dragState.lastX != null ? dragState.lastX : dragState.origLeft,
          pos_y: dragState.lastY != null ? dragState.lastY : dragState.origTop,
          ts: Date.now(),
        },
      });
    } else if (currentMode === 'connect') {
      var tempPath = document.getElementById('rms-drag-temp-path');
      if (tempPath) tempPath.style.display = 'none';
      var inner = document.getElementById(INNER_ID);
      if (inner) {
        inner.querySelectorAll('.rms-entity-col.drop-target').forEach(function (node) {
          node.classList.remove('drop-target');
        });
      }
      var targetEl = document.elementFromPoint(e.clientX, e.clientY);
      var colTarget = targetEl && targetEl.closest ? targetEl.closest('.rms-entity-col[data-table-id]') : null;
      if (colTarget) {
        var dstTid = parseInt(colTarget.getAttribute('data-table-id') || '0', 10);
        var dstCol = colTarget.getAttribute('data-column') || '';
        if (dstTid && dstTid !== dragState.srcTid && dstCol) {
          setProps('rms-connect-draft-store', {
            data: {
              from_table_id: dragState.srcTid,
              from_column: dragState.srcCol,
              to_table_id: dstTid,
              to_column: dstCol,
              ts: Date.now(),
            },
          });
        }
      }
    }
    dragState = {};
  });

  document.addEventListener(
    'click',
    function (e) {
      var emptyBtn = e.target && e.target.closest ? e.target.closest('[data-rms-empty-action]') : null;
      if (emptyBtn) {
        var action = emptyBtn.getAttribute('data-rms-empty-action');
        if (action) handleEmptyAction(action);
        return;
      }

      // 1. Delegated click inside Explorer (0 dict IDs, 0 HTTP round-trip on toggle!)
      var expHost = document.getElementById(EXPLORER_HOST_ID);
      if (expHost && expHost.contains(e.target)) {
        var expItem = e.target.closest('[data-rms-exp-kind]');
        if (!expItem) return;
        var kind = expItem.getAttribute('data-rms-exp-kind');
        var id = parseInt(expItem.getAttribute('data-rms-id') || '0', 10);
        if (!id) return;
        if (kind === 'table') {
          var curExp = Array.isArray(state.expanded) ? state.expanded.slice() : [];
          var idx = curExp.indexOf(id);
          if (idx === -1) curExp.push(id);
          else curExp.splice(idx, 1);
          curExp.sort(function (a, b) { return a - b; });
          state.expanded = curExp;
          setProps('rms-expanded-tables-store', { data: curExp });
          applySelection({ kind: 'table', id: id });
        } else if (kind === 'field') {
          var ftid = parseInt(expItem.getAttribute('data-rms-table-id') || '0', 10);
          ensureExpanded(ftid);
          applySelection({ kind: 'field', id: id, table_id: ftid });
        } else if (kind === 'relationship') {
          applySelection({ kind: 'relationship', id: id });
        } else if (kind === 'measure') {
          applySelection({ kind: 'measure', id: id });
        }
        return;
      }

      // 2. Delegated click inside Canvas (0ms highlight + expand, 1 small server call for Properties)
      var container = document.getElementById(CONTAINER_ID);
      if (!container || !container.contains(e.target)) return;
      if (suppressClick) {
        suppressClick = false;
        return;
      }
      var relHit = e.target.closest('.rms-rel-hit');
      if (relHit) {
        var rid = parseInt(relHit.getAttribute('data-rel-id') || '0', 10);
        if (rid) applySelection({ kind: 'relationship', id: rid });
        return;
      }
      var relChip = e.target.closest('.rms-rel-chip[data-rel-id]');
      if (relChip) {
        var cid = parseInt(relChip.getAttribute('data-rel-id') || '0', 10);
        if (cid) applySelection({ kind: 'relationship', id: cid });
        return;
      }
      var colEl = e.target.closest('.rms-entity-col[data-field-id]');
      if (colEl && !e.target.closest('.rms-port-dot')) {
        var fid = parseInt(colEl.getAttribute('data-field-id') || '0', 10);
        var ftid2 = parseInt(colEl.getAttribute('data-table-id') || '0', 10);
        if (fid) {
          ensureExpanded(ftid2);
          applySelection({ kind: 'field', id: fid, table_id: ftid2 });
        }
        return;
      }
      var cardEl = e.target.closest('.rms-entity-card[data-table-id]');
      if (cardEl) {
        var tid = parseInt(cardEl.getAttribute('data-table-id') || '0', 10);
        if (tid) {
          ensureExpanded(tid);
          applySelection({ kind: 'table', id: tid });
        }
        return;
      }
      applySelection(null);
    },
    true
  );

  document.addEventListener(
    'dblclick',
    function (e) {
      var container = document.getElementById(CONTAINER_ID);
      if (!container || !container.contains(e.target)) return;
      var cardEl = e.target.closest('.rms-entity-card[data-table-id]');
      if (!cardEl) return;
      var tid = parseInt(cardEl.getAttribute('data-table-id') || '0', 10);
      if (!tid) return;
      cardEl.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'center' });
      if (state.zoom !== 1.15) {
        state.zoom = 1.15;
        setProps('rms-zoom-store', { data: 1.15 });
      }
      ensureExpanded(tid);
      applySelection({ kind: 'table', id: tid });
    },
    true
  );

  function scheduleRender() {
    if (rafScheduled || state.skipObserver) return;
    rafScheduled = true;
    window.requestAnimationFrame(function () {
      rafScheduled = false;
      if (document.getElementById(SVG_HOST_ID)) {
        renderSvgLayer();
      }
    });
  }

  window.addEventListener('rms:layout-changed', scheduleRender);
  window.addEventListener('load', scheduleRender);

  window.dash_clientside = window.dash_clientside || {};
  window.dash_clientside.rms_studio = {
    renderExplorer: renderExplorer,
    renderCanvas: renderCanvas,
    handleZoomButtons: handleZoomButtons,
  };
})();
