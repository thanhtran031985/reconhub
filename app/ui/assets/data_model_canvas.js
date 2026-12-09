/**
 * ReconHub — Data Model Explorer clientside renderer, SVG Bezier connectors,
 * Auto Layout / Undo / Fit / Drag & Pan, singleton menu & event delegation (task 31 & 127).
 *
 * Render Schema Explorer (75 bảng) và ER Canvas (75 bảng + 1.007 cột + 94 FK SVG Bezier)
 * bằng DOM thuần (DocumentFragment + createElement/createElementNS + textContent, tuyệt đối
 * không dùng innerHTML với dữ liệu động) vào 2 host div rỗng tách biệt khỏi React.
 */
(function () {
  'use strict';

  var SVG_NS = 'http://www.w3.org/2000/svg';
  var DBLCLICK_STORE_ID = 'data-model-dblclick-store';
  var SELECTION_STORE_ID = 'data-model-selection-store';
  var MENU_ACTION_STORE_ID = 'data-model-menu-action-store';
  var ROW_MENU_ID = 'data-model-row-menu';
  var SVG_ID = 'dm-rel-svg-layer';
  var MAX_UNDO_HISTORY = 25;

  var lastMenuOpenAt = 0;
  var currentLines = [];
  var currentSelection = null;
  var undoStack = [];

  // Trạng thái kéo thả card / pan canvas (60fps giống semantic_model_canvas.js)
  var pointerMode = null; // 'card' | 'pan' | null
  var dragState = {};
  var suppressClick = false;
  var svgRafPending = false;

  function setStoreProps(storeId, data) {
    if (!window.dash_clientside || typeof window.dash_clientside.set_props !== 'function') {
      return;
    }
    try {
      window.dash_clientside.set_props(storeId, { data: data });
    } catch (err) {
      console.error('data-model set_props error:', storeId, err);
    }
  }

  function closeRowMenu() {
    var menu = document.getElementById(ROW_MENU_ID);
    if (menu && menu.style.display !== 'none') {
      menu.style.display = 'none';
      menu.removeAttribute('data-table');
    }
  }

  function toggleRowMenu(btn, table) {
    var menu = document.getElementById(ROW_MENU_ID);
    if (!menu) return;
    if (menu.style.display !== 'none' && menu.getAttribute('data-table') === table) {
      closeRowMenu();
      return;
    }
    var rect = btn.getBoundingClientRect();
    var menuW = 204;
    var menuH = 180;
    var left = Math.max(8, Math.min(rect.right - menuW, window.innerWidth - menuW - 8));
    var top = rect.bottom + 4;
    if (top + menuH > window.innerHeight - 8) {
      top = Math.max(8, rect.top - menuH - 4);
    }
    menu.setAttribute('data-table', table);
    menu.style.left = Math.round(left) + 'px';
    menu.style.top = Math.round(top) + 'px';
    menu.style.display = 'flex';
    lastMenuOpenAt = Date.now();
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function buildEmptyBox(title, description, actionLabel, actionAttr) {
    var wrap = el('div', 'dm-empty-box');
    wrap.appendChild(el('div', 'dm-empty-title', title));
    if (description) {
      wrap.appendChild(el('div', 'dm-empty-desc', description));
    }
    if (actionLabel && actionAttr) {
      var btn = el('button', 'dm-empty-action-btn', actionLabel);
      btn.type = 'button';
      btn.setAttribute('data-dm-empty-action', actionAttr);
      wrap.appendChild(btn);
    }
    return wrap;
  }

  function buildSingletonMenu() {
    var menu = el('div', 'dm-context-menu');
    menu.id = ROW_MENU_ID;
    menu.style.display = 'none';
    menu.setAttribute('role', 'menu');
    var actions = [
      ['center', 'Center trong ER Diagram'],
      ['columns', 'Xem columns'],
      ['relationships', 'Xem relationships'],
      ['history', 'Xem lịch sử thay đổi'],
      ['copy', 'Copy table name'],
    ];
    for (var i = 0; i < actions.length; i++) {
      var item = el('button', 'dm-table-menu-item', actions[i][1]);
      item.type = 'button';
      item.setAttribute('role', 'menuitem');
      item.setAttribute('data-action', actions[i][0]);
      menu.appendChild(item);
    }
    return menu;
  }

  function renderExplorerDom(spec) {
    var skel = document.getElementById('data-model-explorer-skeleton');
    if (skel) skel.style.display = 'none';
    var host = document.getElementById('data-model-explorer-host');
    if (!host) return;

    var frag = document.createDocumentFragment();
    if (spec.error) {
      frag.appendChild(el('div', 'dm-error-box', spec.error));
      host.replaceChildren(frag);
      return;
    }
    if (spec.empty_schema) {
      frag.appendChild(
        buildEmptyBox(
          'Chưa có table nào trong mô hình.',
          'Manifest trống. Bấm Đồng bộ lại để quét schema từ model và migrations.',
          'Đồng bộ lại',
          'resync'
        )
      );
      host.replaceChildren(frag);
      return;
    }
    if (spec.empty_search) {
      frag.appendChild(
        buildEmptyBox(
          'Không tìm thấy table hoặc column phù hợp.',
          'Thử từ khóa khác hoặc xóa bộ lọc để xem toàn bộ schema.',
          'Xóa bộ lọc',
          'clear-filter'
        )
      );
      host.replaceChildren(frag);
      return;
    }

    var list = el('div', 'dm-explorer-list');
    var groups = (spec.explorer && spec.explorer.groups) || [];
    for (var g = 0; g < groups.length; g++) {
      var grp = groups[g];
      var expanded = grp.expanded !== false;
      var headerBtn = el('button', 'dm-group-header');
      headerBtn.type = 'button';
      headerBtn.setAttribute('data-domain', grp.code);
      headerBtn.setAttribute('aria-expanded', expanded ? 'true' : 'false');

      var inner = el('span', 'dm-group-inner');
      inner.appendChild(el('span', 'dm-chevron', expanded ? '▾' : '▸'));
      inner.appendChild(el('span', '', grp.label + ' (' + grp.tables.length + ')'));
      headerBtn.appendChild(inner);
      list.appendChild(headerBtn);

      var rowsWrap = el('div', 'dm-group-rows');
      rowsWrap.setAttribute('data-domain-rows', grp.code);
      if (!expanded) rowsWrap.style.display = 'none';

      for (var t = 0; t < grp.tables.length; t++) {
        var tbl = grp.tables[t];
        var row = el('div', 'dm-table-row');

        var rowBtn = el('button', tbl.selected ? 'dm-table-item active' : 'dm-table-item');
        rowBtn.type = 'button';
        rowBtn.title = tbl.desc || tbl.name;
        rowBtn.setAttribute('aria-selected', tbl.selected ? 'true' : 'false');
        rowBtn.setAttribute('data-table', tbl.name);
        rowBtn.appendChild(el('span', 'dm-dot'));
        rowBtn.appendChild(el('span', 'dm-table-name rh-code', tbl.name));
        rowBtn.appendChild(el('span', 'dm-table-cnt', tbl.col_count + ' cột'));
        if (tbl.matched && tbl.matched.length) {
          rowBtn.appendChild(el('span', 'dm-match dm-table-match', tbl.matched.join(' · ')));
        }

        var moreBtn = el('button', 'dm-more-btn', '⋮');
        moreBtn.type = 'button';
        moreBtn.setAttribute('aria-label', 'Thao tác ' + tbl.name);
        moreBtn.setAttribute('aria-haspopup', 'menu');
        moreBtn.setAttribute('data-table', tbl.name);

        row.appendChild(rowBtn);
        row.appendChild(moreBtn);
        rowsWrap.appendChild(row);
      }
      list.appendChild(rowsWrap);
    }

    list.appendChild(buildSingletonMenu());
    frag.appendChild(list);
    host.replaceChildren(frag);
  }

  // --- SVG Cubic Bezier Connectors (giống /report-models/1) ---

  function collectCardBoxes(inner) {
    var boxes = {};
    var cards = inner.querySelectorAll('.dm-entity[data-table]');
    for (var i = 0; i < cards.length; i++) {
      var card = cards[i];
      var name = card.getAttribute('data-table');
      if (!name) continue;
      boxes[name] = {
        el: card,
        x: parseFloat(card.style.left || '0') || 0,
        y: parseFloat(card.style.top || '0') || 0,
        w: card.offsetWidth || parseFloat(card.style.width || '240') || 240,
        h: card.offsetHeight || parseFloat(card.style.minHeight || card.style.height || '40') || 40,
      };
    }
    return boxes;
  }

  function getColumnCenterY(box, colName) {
    if (!box || !box.el) return 0;
    var targetUpper = String(colName || '').toUpperCase();
    var rows = box.el.querySelectorAll('.dm-col-row[data-column]');
    for (var i = 0; i < rows.length; i++) {
      var r = rows[i];
      if (String(r.getAttribute('data-column') || '').toUpperCase() === targetUpper) {
        return box.y + r.offsetTop + r.offsetHeight / 2;
      }
    }
    return box.y + Math.min(box.h / 2, 20);
  }

  function buildBezierGeometry(srcBox, dstBox, y1, y2) {
    // Tự tham chiếu (ví dụ RECON_MENU.PARENT_CODE -> RECON_MENU.CODE)
    if (srcBox.el === dstBox.el) {
      var sx = srcBox.x + srcBox.w;
      var loop = 42;
      var sy1 = y1;
      var sy2 = Math.abs(y2 - y1) < 8 ? y1 + 14 : y2;
      return {
        x1: sx,
        y1: sy1,
        x2: sx,
        y2: sy2,
        d:
          'M ' + sx + ' ' + sy1 +
          ' C ' + (sx + loop) + ' ' + sy1 +
          ', ' + (sx + loop) + ' ' + sy2 +
          ', ' + sx + ' ' + sy2,
      };
    }

    var srcCx = srcBox.x + srcBox.w / 2;
    var dstCx = dstBox.x + dstBox.w / 2;
    // Hai bảng nằm cùng một cột dọc (cùng phân hệ): nối vòng mượt ở cạnh phải để không cắt xuyên card ở giữa.
    if (Math.abs(dstCx - srcCx) < 20) {
      var rx1 = srcBox.x + srcBox.w;
      var rx2 = dstBox.x + dstBox.w;
      var arc = Math.min(76, Math.max(30, Math.abs(y2 - y1) * 0.22));
      return {
        x1: rx1,
        y1: y1,
        x2: rx2,
        y2: y2,
        d:
          'M ' + rx1 + ' ' + y1 +
          ' C ' + (rx1 + arc) + ' ' + y1 +
          ', ' + (rx2 + arc) + ' ' + y2 +
          ', ' + rx2 + ' ' + y2,
      };
    }

    var x1, x2, dir;
    if (dstCx > srcCx) {
      x1 = srcBox.x + srcBox.w;
      x2 = dstBox.x;
      dir = 1;
    } else {
      x1 = srcBox.x;
      x2 = dstBox.x + dstBox.w;
      dir = -1;
    }
    var curve = Math.max(34, Math.min(180, Math.abs(x2 - x1) * 0.48));
    var cx1 = x1 + dir * curve;
    var cx2 = x2 - dir * curve;
    return {
      x1: x1,
      y1: y1,
      x2: x2,
      y2: y2,
      d: 'M ' + x1 + ' ' + y1 + ' C ' + cx1 + ' ' + y1 + ', ' + cx2 + ' ' + y2 + ', ' + x2 + ' ' + y2,
    };
  }

  function updateCanvasBounds(inner, boxes) {
    var maxX = 400;
    var maxY = 240;
    var keys = Object.keys(boxes);
    for (var i = 0; i < keys.length; i++) {
      var b = boxes[keys[i]];
      if (b.x + b.w + 90 > maxX) maxX = b.x + b.w + 90;
      if (b.y + b.h + 40 > maxY) maxY = b.y + b.h + 40;
    }
    inner.style.width = Math.ceil(maxX) + 'px';
    inner.style.height = Math.ceil(maxY) + 'px';
    inner.setAttribute('data-w', String(Math.ceil(maxX)));
    inner.setAttribute('data-h', String(Math.ceil(maxY)));
    return { w: Math.ceil(maxX), h: Math.ceil(maxY) };
  }

  function computeSelectionState(selection) {
    var selTable = selection && selection.kind === 'table' && selection.table ? selection.table : null;
    var selRel = selection && selection.kind === 'relationship' ? selection : null;
    var hasSel = !!(selTable || selRel);
    var related = {};
    var relatedIdx = {};
    if (hasSel) {
      if (selTable) related[selTable] = true;
      for (var i = 0; i < currentLines.length; i++) {
        var ln = currentLines[i];
        var isRel = false;
        if (selTable) {
          isRel = ln.source === selTable || ln.target === selTable;
        } else if (selRel) {
          isRel = ln.source === selRel.source && ln.target === selRel.target && ln.column === selRel.column;
        }
        if (isRel) {
          relatedIdx[i] = true;
          related[ln.source] = true;
          related[ln.target] = true;
        }
      }
    }
    return { selTable: selTable, selRel: selRel, hasSel: hasSel, related: related, relatedIdx: relatedIdx };
  }

  function renderSvgLayer() {
    var inner = document.getElementById('data-model-canvas-inner');
    if (!inner) return;
    var boxes = collectCardBoxes(inner);
    var bounds = updateCanvasBounds(inner, boxes);

    var svg = document.getElementById(SVG_ID);
    if (!svg) {
      svg = document.createElementNS(SVG_NS, 'svg');
      svg.setAttribute('id', SVG_ID);
      svg.setAttribute('class', 'dm-rel-svg');
      inner.insertBefore(svg, inner.firstChild);
    }
    svg.setAttribute('width', String(bounds.w));
    svg.setAttribute('height', String(bounds.h));
    svg.setAttribute('viewBox', '0 0 ' + bounds.w + ' ' + bounds.h);

    var selState = computeSelectionState(currentSelection);
    var frag = document.createDocumentFragment();
    var relGroups = [];

    for (var i = 0; i < currentLines.length; i++) {
      var ln = currentLines[i];
      var sb = boxes[ln.source];
      var db = boxes[ln.target];
      if (!sb || !db) continue;

      var y1 = getColumnCenterY(sb, ln.column);
      var y2 = getColumnCenterY(db, ln.references_column);
      var geom = buildBezierGeometry(sb, db, y1, y2);

      var stateCls = '';
      if (selState.hasSel) {
        stateCls = selState.relatedIdx[i] ? ' related' : ' dimmed';
      }

      var g = document.createElementNS(SVG_NS, 'g');
      g.setAttribute('class', 'dm-rel-group');

      var visPath = document.createElementNS(SVG_NS, 'path');
      visPath.setAttribute('d', geom.d);
      visPath.setAttribute('fill', 'none');
      visPath.setAttribute('class', 'dm-svg-path' + stateCls);
      visPath.setAttribute('data-rel-idx', String(i));

      var dot1 = document.createElementNS(SVG_NS, 'circle');
      dot1.setAttribute('cx', String(geom.x1));
      dot1.setAttribute('cy', String(geom.y1));
      dot1.setAttribute('r', '3');
      dot1.setAttribute('class', 'dm-svg-dot' + stateCls);

      var dot2 = document.createElementNS(SVG_NS, 'circle');
      dot2.setAttribute('cx', String(geom.x2));
      dot2.setAttribute('cy', String(geom.y2));
      dot2.setAttribute('r', '3');
      dot2.setAttribute('class', 'dm-svg-dot' + stateCls);

      var hitPath = document.createElementNS(SVG_NS, 'path');
      hitPath.setAttribute('d', geom.d);
      hitPath.setAttribute('fill', 'none');
      hitPath.setAttribute('stroke', 'transparent');
      hitPath.setAttribute('stroke-width', '14');
      hitPath.setAttribute('class', 'dm-rel-hit dm-rel-line' + stateCls);
      hitPath.setAttribute('data-source', ln.source);
      hitPath.setAttribute('data-target', ln.target);
      hitPath.setAttribute('data-column', ln.column);
      hitPath.setAttribute('data-ref-col', ln.references_column || '');
      hitPath.setAttribute('data-constraint', ln.constraint_name || '');
      hitPath.setAttribute('data-on-delete', ln.on_delete || '');
      var titleEl = document.createElementNS(SVG_NS, 'title');
      titleEl.textContent = ln.source + '.' + ln.column + ' → ' + ln.target + '.' + ln.references_column;
      hitPath.appendChild(titleEl);

      g.appendChild(visPath);
      g.appendChild(dot1);
      g.appendChild(dot2);
      g.appendChild(hitPath);

      // Vẽ các đường related sau cùng để luôn nổi lên trên các đường mờ.
      if (stateCls === ' related') {
        relGroups.push(g);
      } else {
        frag.appendChild(g);
      }
    }
    for (var r = 0; r < relGroups.length; r++) {
      frag.appendChild(relGroups[r]);
    }
    svg.replaceChildren(frag);
  }

  function scheduleSvgRender() {
    if (svgRafPending) return;
    svgRafPending = true;
    window.requestAnimationFrame(function () {
      svgRafPending = false;
      renderSvgLayer();
    });
  }

  function applySelectionHighlight(selection) {
    currentSelection = selection || null;
    var selState = computeSelectionState(currentSelection);

    var entities = document.querySelectorAll('.dm-entity[data-table]');
    for (var j = 0; j < entities.length; j++) {
      var ent = entities[j];
      var name = ent.getAttribute('data-table');
      var compactSuffix = ent.classList.contains('is-compact') ? ' is-compact' : '';
      var cls = 'dm-entity';
      if (selState.selTable) {
        if (name === selState.selTable) cls = 'dm-entity selected';
        else if (selState.related[name]) cls = 'dm-entity related';
        else cls = 'dm-entity dimmed';
      } else if (selState.selRel) {
        cls = selState.related[name] ? 'dm-entity related' : 'dm-entity dimmed';
      }
      ent.className = cls + compactSuffix;
    }

    renderSvgLayer();
  }

  // --- Snapshot / Auto Layout / Undo vị trí / Fit (clientside 60fps) ---

  function capturePositionsSnapshot() {
    var inner = document.getElementById('data-model-canvas-inner');
    if (!inner) return null;
    var snap = {};
    var cards = inner.querySelectorAll('.dm-entity[data-table]');
    for (var i = 0; i < cards.length; i++) {
      var card = cards[i];
      var name = card.getAttribute('data-table');
      if (!name) continue;
      snap[name] = {
        x: parseFloat(card.style.left || '0') || 0,
        y: parseFloat(card.style.top || '0') || 0,
      };
    }
    return snap;
  }

  function pushUndoSnapshot(snap) {
    if (!snap || !Object.keys(snap).length) return;
    undoStack.push(snap);
    if (undoStack.length > MAX_UNDO_HISTORY) {
      undoStack.shift();
    }
  }

  function runAutoLayout() {
    var inner = document.getElementById('data-model-canvas-inner');
    var container = document.getElementById('data-model-canvas-container');
    if (!inner) return;
    var cards = inner.querySelectorAll('.dm-entity[data-table]');
    if (!cards.length) return;

    pushUndoSnapshot(capturePositionsSnapshot());

    // Đếm bậc kết nối FK để đưa các bảng trung tâm (nhiều FK) lên đầu mỗi phân hệ.
    var degree = {};
    for (var i = 0; i < currentLines.length; i++) {
      var ln = currentLines[i];
      degree[ln.source] = (degree[ln.source] || 0) + 1;
      degree[ln.target] = (degree[ln.target] || 0) + 1;
    }

    var domainOrder = ['core', 'recon', 'report', 'admin', 'other'];
    var buckets = {};
    for (var d = 0; d < domainOrder.length; d++) buckets[domainOrder[d]] = [];

    for (var c = 0; c < cards.length; c++) {
      var card = cards[c];
      var dom = card.getAttribute('data-domain') || 'other';
      if (!buckets[dom]) buckets[dom] = [];
      buckets[dom].push(card);
    }

    var colW = 240;
    var gapX = 88;
    var gapY = 20;
    var colIdx = 0;

    for (var di = 0; di < domainOrder.length; di++) {
      var domKey = domainOrder[di];
      var groupCards = buckets[domKey] || [];
      if (!groupCards.length) continue;

      groupCards.sort(function (a, b) {
        var na = a.getAttribute('data-table') || '';
        var nb = b.getAttribute('data-table') || '';
        var da = degree[na] || 0;
        var db = degree[nb] || 0;
        if (db !== da) return db - da;
        return na.localeCompare(nb);
      });

      var x = colIdx * (colW + gapX);
      var y = 0;
      for (var k = 0; k < groupCards.length; k++) {
        var elCard = groupCards[k];
        elCard.style.left = x + 'px';
        elCard.style.top = y + 'px';
        var h = elCard.offsetHeight || parseFloat(elCard.style.minHeight || elCard.style.height || '40') || 40;
        y += h + gapY;
      }
      colIdx += 1;
    }

    renderSvgLayer();
    if (container) {
      container.scrollTo({ left: 0, top: 0, behavior: 'smooth' });
    }
  }

  function runUndoLayout() {
    var inner = document.getElementById('data-model-canvas-inner');
    if (!inner || !undoStack.length) return;
    var snap = undoStack.pop();
    var cards = inner.querySelectorAll('.dm-entity[data-table]');
    for (var i = 0; i < cards.length; i++) {
      var card = cards[i];
      var name = card.getAttribute('data-table');
      if (name && snap[name]) {
        card.style.left = snap[name].x + 'px';
        card.style.top = snap[name].y + 'px';
      }
    }
    renderSvgLayer();
  }

  function computeFitScale() {
    var container = document.getElementById('data-model-canvas-container');
    var inner = document.getElementById('data-model-canvas-inner');
    if (!container || !inner) return null;
    var boxes = collectCardBoxes(inner);
    var keys = Object.keys(boxes);
    if (!keys.length) return null;
    var maxX = 0;
    var maxY = 0;
    for (var i = 0; i < keys.length; i++) {
      var b = boxes[keys[i]];
      if (b.x + b.w > maxX) maxX = b.x + b.w;
      if (b.y + b.h > maxY) maxY = b.y + b.h;
    }
    if (!maxX || !maxY) return null;
    var availW = Math.max(200, container.clientWidth - 36);
    var availH = Math.max(200, container.clientHeight - 36);
    var scale = Math.min(availW / maxX, availH / maxY);
    scale = Math.round(scale * 20) / 20;
    scale = Math.max(0.35, Math.min(1.35, scale));
    container.scrollTo({ left: 0, top: 0, behavior: 'smooth' });
    return scale;
  }

  function renderCanvasDom(spec) {
    var skel = document.getElementById('data-model-canvas-skeleton');
    if (skel) skel.style.display = 'none';
    var host = document.getElementById('data-model-canvas-host');
    if (!host) return;

    var frag = document.createDocumentFragment();
    if (spec.error || spec.empty_search) {
      currentLines = [];
      frag.appendChild(
        buildEmptyBox(
          'Không tìm thấy table hoặc column phù hợp.',
          'Thử từ khóa khác hoặc xóa bộ lọc để xem toàn bộ schema.'
        )
      );
      host.replaceChildren(frag);
      return;
    }
    if (spec.empty_schema) {
      currentLines = [];
      frag.appendChild(
        buildEmptyBox(
          'Chưa có table nào trong mô hình.',
          'Manifest trống. Bấm Đồng bộ lại để quét schema từ model và migrations.'
        )
      );
      host.replaceChildren(frag);
      return;
    }

    var cv = spec.canvas;
    if (!cv) return;
    currentLines = cv.lines || [];
    undoStack = [];
    var zoom = typeof cv.zoom === 'number' && isFinite(cv.zoom) ? cv.zoom : 1.0;

    var inner = el('div');
    inner.id = 'data-model-canvas-inner';
    inner.setAttribute('data-w', String(cv.w));
    inner.setAttribute('data-h', String(cv.h));
    inner.setAttribute('data-zoom', String(zoom));
    inner.style.position = 'relative';
    inner.style.width = cv.w + 'px';
    inner.style.height = cv.h + 'px';
    inner.style.transform = 'scale(' + zoom + ')';
    inner.style.transformOrigin = '0 0';

    var entities = cv.entities || [];
    var isCompact = cv.mode === 'compact';
    for (var j = 0; j < entities.length; j++) {
      var ent = entities[j];
      var cardCls = (ent.cls || 'dm-entity') + (isCompact ? ' is-compact' : '');
      var btn = el('button', cardCls);
      btn.type = 'button';
      btn.style.position = 'absolute';
      btn.style.left = ent.x + 'px';
      btn.style.top = ent.y + 'px';
      btn.style.width = ent.w + 'px';
      if (isCompact) {
        btn.style.height = ent.h + 'px';
      } else {
        btn.style.minHeight = ent.h + 'px';
      }
      btn.style.zIndex = '2';
      btn.setAttribute('data-table', ent.name);
      btn.setAttribute('data-domain', ent.domain || 'other');

      var head = el('div', 'dm-entity-head');
      head.setAttribute('data-drag-handle', ent.name);
      head.appendChild(el('span', 'dm-entity-name rh-code', ent.name));
      var headMeta = el('span', 'dm-entity-head-meta');
      if (ent.domain_label) {
        var domCode = ent.domain || 'other';
        headMeta.appendChild(el('span', 'dm-domain-pill dm-domain-' + domCode, ent.domain_label));
      }
      headMeta.appendChild(el('span', 'dm-entity-cnt', ent.col_count + ' cột'));
      head.appendChild(headMeta);
      btn.appendChild(head);

      var cols = ent.columns || [];
      if (cols.length) {
        var colsWrap = el('div', 'dm-entity-cols');
        for (var c = 0; c < cols.length; c++) {
          var col = cols[c];
          var row = el('div', col.matched ? 'dm-col-row dm-match' : 'dm-col-row');
          row.setAttribute('data-column', col.name);

          var leftSide = el('span', 'dm-col-left');
          if (col.is_pk) {
            var pkBadge = el('span', 'dm-col-badge dm-badge-pk', 'PK');
            pkBadge.title = 'Khóa chính';
            leftSide.appendChild(pkBadge);
          }
          if (col.is_fk) {
            var fkBadge = el('span', 'dm-col-badge dm-badge-fk', 'FK');
            fkBadge.title = 'Khóa ngoại';
            leftSide.appendChild(fkBadge);
          }
          if (!col.is_pk && !col.is_fk && col.is_uq) {
            var uqBadge = el('span', 'dm-col-badge dm-badge-uq', 'UQ');
            uqBadge.title = 'Giá trị duy nhất';
            leftSide.appendChild(uqBadge);
          }
          leftSide.appendChild(el('span', 'dm-col-name rh-code', col.name));

          row.appendChild(leftSide);
          row.appendChild(el('span', 'dm-col-type rh-code', col.type || ''));
          colsWrap.appendChild(row);
        }
        btn.appendChild(colsWrap);
      }
      inner.appendChild(btn);
    }

    frag.appendChild(inner);
    host.replaceChildren(frag);

    // Sau khi card đã gắn vào DOM và có offsetTop/offsetHeight thật -> vẽ lớp SVG Bezier nối chính xác cột-tới-cột.
    renderSvgLayer();
  }

  window.reconHubDataModel = {
    renderWorkspace: function (spec) {
      if (!spec) return;
      closeRowMenu();
      if (spec.update_explorer !== false) {
        renderExplorerDom(spec);
      }
      renderCanvasDom(spec);
    },
    syncSelection: applySelectionHighlight,
    autoLayout: runAutoLayout,
    undoLayout: runUndoLayout,
    computeFitScale: computeFitScale,
    renderSvgLayer: renderSvgLayer,
  };

  // --- Pointer Events: kéo thả card & pan canvas (60fps) ---

  document.addEventListener('pointerdown', function (e) {
    if (e.button !== 0 && e.button !== 1) return;
    var container = document.getElementById('data-model-canvas-container');
    var inner = document.getElementById('data-model-canvas-inner');
    if (!container || !inner || !container.contains(e.target)) return;

    var handle = e.target.closest ? e.target.closest('.dm-entity-head[data-drag-handle]') : null;
    if (handle && e.button === 0) {
      var card = handle.closest('.dm-entity[data-table]');
      if (!card) return;
      pointerMode = 'card';
      suppressClick = false;
      var zoom = parseFloat(inner.getAttribute('data-zoom') || '1') || 1;
      dragState = {
        card: card,
        snapshotBefore: capturePositionsSnapshot(),
        origLeft: parseFloat(card.style.left || '0') || 0,
        origTop: parseFloat(card.style.top || '0') || 0,
        startX: e.clientX,
        startY: e.clientY,
        zoom: zoom,
        moved: false,
      };
      return;
    }

    if (
      e.target.closest &&
      !e.target.closest('.dm-entity') &&
      !e.target.closest('.dm-rel-hit') &&
      !e.target.closest('.dm-rel-line')
    ) {
      pointerMode = 'pan';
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
    if (!pointerMode) return;
    if (pointerMode === 'card' && dragState.card) {
      var dx = e.clientX - dragState.startX;
      var dy = e.clientY - dragState.startY;
      if (Math.abs(dx) > 4 || Math.abs(dy) > 4) {
        suppressClick = true;
        dragState.moved = true;
      }
      if (!dragState.moved) return;
      var nx = Math.max(0, Math.round(dragState.origLeft + dx / dragState.zoom));
      var ny = Math.max(0, Math.round(dragState.origTop + dy / dragState.zoom));
      dragState.card.style.left = nx + 'px';
      dragState.card.style.top = ny + 'px';
      scheduleSvgRender();
      return;
    }

    if (pointerMode === 'pan' && dragState.container) {
      var pdx = e.clientX - dragState.startX;
      var pdy = e.clientY - dragState.startY;
      if (Math.abs(pdx) > 4 || Math.abs(pdy) > 4) {
        suppressClick = true;
      }
      dragState.container.scrollLeft = dragState.scrollLeft - pdx;
      dragState.container.scrollTop = dragState.scrollTop - pdy;
    }
  });

  document.addEventListener('pointerup', function () {
    if (!pointerMode) return;
    if (pointerMode === 'card' && dragState.moved && dragState.snapshotBefore) {
      pushUndoSnapshot(dragState.snapshotBefore);
      renderSvgLayer();
    }
    pointerMode = null;
    dragState = {};
  });

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') {
      closeRowMenu();
    }
  });

  document.addEventListener(
    'scroll',
    function (e) {
      if (e.target && e.target.id === 'data-model-explorer-container' && Date.now() - lastMenuOpenAt > 150) {
        closeRowMenu();
      }
    },
    true
  );

  document.addEventListener(
    'dblclick',
    function (e) {
      var target = e.target;
      if (!target || typeof target.closest !== 'function') return;
      var entity = target.closest('.dm-entity');
      if (!entity) return;
      var table = entity.getAttribute('data-table');
      if (!table) return;
      setStoreProps(DBLCLICK_STORE_ID, { table: table, ts: Date.now() });
    },
    true
  );

  document.addEventListener(
    'click',
    function (e) {
      var target = e.target;
      if (!target || typeof target.closest !== 'function') return;

      // 0a. Nút Auto Layout / Undo vị trí trên toolbar ER Diagram.
      if (target.closest('#data-model-auto-layout-btn')) {
        runAutoLayout();
        return;
      }
      if (target.closest('#data-model-undo-layout-btn')) {
        runUndoLayout();
        return;
      }

      // 0b. Nút hành động trong empty state (Xóa bộ lọc / Đồng bộ lại).
      var emptyAct = target.closest('[data-dm-empty-action]');
      if (emptyAct) {
        var actKind = emptyAct.getAttribute('data-dm-empty-action');
        if (actKind === 'clear-filter') {
          setStoreProps('data-model-search', { value: '' });
          setStoreProps('data-model-domain-filter', { value: 'all' });
        } else if (actKind === 'resync') {
          var syncBtn = document.getElementById('data-model-sync-btn');
          if (syncBtn) syncBtn.click();
        }
        return;
      }

      // 0c. Collapse/expand nhóm domain ngay trên clientside (0ms, không round-trip server).
      var groupHdr = target.closest('.dm-group-header');
      if (groupHdr) {
        var domCode = groupHdr.getAttribute('data-domain');
        if (domCode) {
          var rowsEl = document.querySelector('[data-domain-rows="' + domCode + '"]');
          if (rowsEl) {
            var isOpen = groupHdr.getAttribute('aria-expanded') !== 'false';
            groupHdr.setAttribute('aria-expanded', isOpen ? 'false' : 'true');
            rowsEl.style.display = isOpen ? 'none' : '';
            var chev = groupHdr.querySelector('.dm-chevron');
            if (chev) chev.textContent = isOpen ? '▸' : '▾';
          }
        }
        return;
      }

      // 1. Nút 3 chấm trên từng dòng table -> mở/đóng singleton context menu.
      var moreBtn = target.closest('.dm-more-btn');
      if (moreBtn) {
        var btnTable = moreBtn.getAttribute('data-table');
        if (btnTable) {
          toggleRowMenu(moreBtn, btnTable);
        }
        return;
      }

      // 2. Click mục hành động trong singleton context menu.
      var menuItem = target.closest('.dm-table-menu-item');
      if (menuItem) {
        var menuEl = document.getElementById(ROW_MENU_ID);
        var menuTable =
          menuItem.getAttribute('data-table') || (menuEl ? menuEl.getAttribute('data-table') : null);
        var menuAction = menuItem.getAttribute('data-action');
        closeRowMenu();
        if (menuTable && menuAction) {
          setStoreProps(MENU_ACTION_STORE_ID, {
            table: menuTable,
            action: menuAction,
            ts: Date.now(),
          });
        }
        return;
      }

      // Đóng context menu khi click bất kỳ vùng nào khác.
      closeRowMenu();

      // 3. Click dòng table trong Schema Explorer.
      var tableItem = target.closest('.dm-table-item');
      if (tableItem) {
        var rowTable = tableItem.getAttribute('data-table');
        if (rowTable) {
          setStoreProps(SELECTION_STORE_ID, { kind: 'table', table: rowTable });
        }
        return;
      }

      // 4. Click bên trong khung cuộn của ER Canvas.
      if (!target.closest('#data-model-canvas-container')) return;

      if (suppressClick) {
        suppressClick = false;
        return;
      }

      var entity = target.closest('.dm-entity');
      if (entity) {
        var entTable = entity.getAttribute('data-table');
        if (entTable) {
          setStoreProps(SELECTION_STORE_ID, { kind: 'table', table: entTable });
        }
        return;
      }

      var relLine = target.closest('.dm-rel-hit, .dm-rel-line');
      if (relLine) {
        var src = relLine.getAttribute('data-source');
        var tgt = relLine.getAttribute('data-target');
        var col = relLine.getAttribute('data-column');
        if (src && tgt && col) {
          setStoreProps(SELECTION_STORE_ID, {
            kind: 'relationship',
            source: src,
            target: tgt,
            column: col,
            references_column: relLine.getAttribute('data-ref-col') || '',
            constraint: relLine.getAttribute('data-constraint') || null,
            on_delete: relLine.getAttribute('data-on-delete') || null,
          });
        }
        return;
      }

      // 5. Click vào vùng trống của canvas -> xóa selection để quay về trạng thái mặc định.
      setStoreProps(SELECTION_STORE_ID, null);
    },
    true
  );
})();
