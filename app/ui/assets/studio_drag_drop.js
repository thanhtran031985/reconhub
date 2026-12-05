/**
 * ReconHub — Drag & Drop cho Report Studio Designer (Task 109 Bước 4).
 * Sử dụng HTML5 Drag and Drop API thuần và window.dash_clientside.set_props,
 * theo mẫu mail_drag_drop.js / drag_drop_reporting.js.
 *
 * - Kéo field/measure ở panel trái (.rs-field-row) thả vào Data Well
 *   (.rs-well-drop) -> gửi {kind: 'field-drop', ...} vào 'rs-dnd-store'.
 * - Kéo card visual trên canvas (.rs-visual-card, qua tay cầm
 *   .rs-drag-handle) thả lên card khác -> gửi {kind: 'visual-reorder', ...}.
 * - Theo dõi data-mantine-color-scheme (toggle sáng/tối của app) và ghi
 *   vào 'rs-dark-mode-store' để biểu đồ Plotly đổi palette kịp thời.
 */
(function () {
  'use strict';

  var draggedField = null; // {kind, id}
  var draggedVisual = null; // code
  var draggedChip = null; // {visualCode, fieldIdx, wellGroup}
  var draggedParamCode = null; // code trong modal tham số 12 cột
  var lastSentTs = 0;

  function sendDndEvent(payload, storeId) {
    if (!payload) return;
    var now = Date.now();
    if (now - lastSentTs < 250) return; // Debounce
    lastSentTs = now;
    payload._ts = now;

    if (window.dash_clientside && typeof window.dash_clientside.set_props === 'function') {
      try {
        window.dash_clientside.set_props(storeId || 'rs-dnd-store', { data: payload });
      } catch (err) {
        console.error('studio_drag_drop set_props error:', err);
      }
    }
  }

  function sendDarkMode() {
    var scheme = 'light';
    try {
      scheme = document.documentElement.getAttribute('data-mantine-color-scheme') || 'light';
    } catch (err) {
      scheme = 'light';
    }
    if (window.dash_clientside && typeof window.dash_clientside.set_props === 'function') {
      try {
        window.dash_clientside.set_props('rs-dark-mode-store', { data: scheme === 'dark' });
      } catch (err) {
        // Store chưa mount (không ở trang designer) -> bỏ qua.
      }
      // Task 109 Bước 5: Viewer dùng chung observer này để chart đổi
      // palette kịp thời khi đổi theme.
      try {
        window.dash_clientside.set_props('viewer-dark-mode-store', { data: scheme === 'dark' });
      } catch (err) {
        // Store chưa mount (không ở trang viewer) -> bỏ qua.
      }
    }
  }

  function cleanup() {
    draggedField = null;
    draggedVisual = null;
    draggedChip = null;
    draggedParamCode = null;
    document.querySelectorAll('.rs-dragging').forEach(function (el) {
      el.classList.remove('rs-dragging');
    });
    document.querySelectorAll('.rs-drag-over').forEach(function (el) {
      el.classList.remove('rs-drag-over');
    });
  }

  function isDesignerEditable() {
    var page = document.getElementById('rs-page');
    return !page || page.getAttribute('data-editable') !== 'false';
  }

  // Bật draggable khi di chuột/bấm vào tay cầm kéo hoặc chip trên canvas.
  function enableDraggable(e) {
    if (!isDesignerEditable()) return;
    if (!e.target || typeof e.target.closest !== 'function') return;
    var paramHandle = e.target.closest('.rs-pmodal-drag-handle');
    if (paramHandle) {
      var paramCard = paramHandle.closest('.rs-pmodal-canvas-card');
      if (paramCard && paramCard.getAttribute('draggable') !== 'true') {
        paramCard.setAttribute('draggable', 'true');
      }
      return;
    }
    var chip = e.target.closest('.rs-field-chip');
    if (chip && !e.target.closest('button')) {
      if (chip.getAttribute('draggable') !== 'true') {
        chip.setAttribute('draggable', 'true');
      }
      return;
    }
    var handle = e.target.closest('.rs-drag-handle');
    if (handle) {
      var fieldRow = handle.closest('.rs-field-row');
      if (fieldRow && fieldRow.getAttribute('draggable') !== 'true') {
        fieldRow.setAttribute('draggable', 'true');
      }
      var card = handle.closest('.rs-visual-card');
      if (card && card.getAttribute('draggable') !== 'true') {
        card.setAttribute('draggable', 'true');
      }
      return;
    }
    var vTab = e.target.closest('.rs-canvas-tab');
    if (vTab && vTab.getAttribute('draggable') !== 'true') {
      vTab.setAttribute('draggable', 'true');
    }
  }

  document.addEventListener('mouseover', enableDraggable);
  document.addEventListener('mousedown', enableDraggable);

  document.addEventListener('dragstart', function (e) {
    if (!isDesignerEditable()) return;
    if (!e.target || typeof e.target.closest !== 'function') return;
    var paramCard = e.target.closest('.rs-pmodal-canvas-card');
    if (paramCard) {
      if (e.target.closest('input, button, select, textarea')) return;
      e.stopPropagation();
      draggedParamCode = paramCard.getAttribute('data-param-code') || '';
      if (e.dataTransfer) {
        e.dataTransfer.setData('text/plain', 'pmodal:' + draggedParamCode);
        e.dataTransfer.effectAllowed = 'move';
      }
      paramCard.classList.add('rs-dragging');
      return;
    }
    var chip = e.target.closest('.rs-field-chip');
    if (chip && !e.target.closest('button')) {
      e.stopPropagation();
      draggedChip = {
        visualCode: chip.getAttribute('data-visual-code') || '',
        fieldIdx: Number(chip.getAttribute('data-field-idx') || '-1'),
        wellGroup: chip.getAttribute('data-well-group') || '',
      };
      if (e.dataTransfer) {
        e.dataTransfer.setData('text/plain', 'chip:' + draggedChip.visualCode + ':' + draggedChip.fieldIdx);
        e.dataTransfer.effectAllowed = 'move';
      }
      chip.classList.add('rs-dragging');
      return;
    }
    var fieldRow = e.target.closest('.rs-field-row');
    if (fieldRow) {
      draggedField = {
        kind: fieldRow.getAttribute('data-kind') || 'field',
        id: fieldRow.getAttribute('data-field-id') || '',
      };
      if (e.dataTransfer) {
        e.dataTransfer.setData('text/plain', 'field:' + draggedField.kind + ':' + draggedField.id);
        e.dataTransfer.effectAllowed = 'copy';
      }
      fieldRow.classList.add('rs-dragging');
      return;
    }
    var vTab = e.target.closest('.rs-canvas-tab');
    if (vTab && vTab.getAttribute('data-visual-tab')) {
      draggedVisual = vTab.getAttribute('data-visual-tab') || '';
      if (e.dataTransfer) {
        e.dataTransfer.setData('text/plain', 'visual:' + draggedVisual);
        e.dataTransfer.effectAllowed = 'move';
      }
      vTab.classList.add('rs-dragging');
      return;
    }
    var card = e.target.closest('.rs-visual-card');
    if (card) {
      draggedVisual = card.getAttribute('data-visual-code') || '';
      if (e.dataTransfer) {
        e.dataTransfer.setData('text/plain', 'visual:' + draggedVisual);
        e.dataTransfer.effectAllowed = 'move';
      }
      card.classList.add('rs-dragging');
    }
  });

  document.addEventListener('dragover', function (e) {
    if (!e.target || typeof e.target.closest !== 'function') return;
    if (draggedParamCode) {
      var targetParamCard = e.target.closest('.rs-pmodal-canvas-card');
      if (targetParamCard && targetParamCard.getAttribute('data-param-code') !== draggedParamCode) {
        e.preventDefault();
        e.stopPropagation();
        if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
        targetParamCard.classList.add('rs-drag-over');
        return;
      }
      var targetParamRow = e.target.closest('.rs-pmodal-canvas-row, .rs-pmodal-canvas-row-over');
      if (targetParamRow) {
        e.preventDefault();
        e.stopPropagation();
        if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
        targetParamRow.classList.add('rs-drag-over');
        return;
      }
    }
    var targetChip = e.target.closest('.rs-field-chip');
    if (draggedChip && targetChip && targetChip.getAttribute('data-visual-code') === draggedChip.visualCode) {
      var targetIdx = Number(targetChip.getAttribute('data-field-idx') || '-1');
      if (targetIdx !== draggedChip.fieldIdx) {
        e.preventDefault();
        e.stopPropagation();
        if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
        targetChip.classList.add('rs-drag-over');
        return;
      }
    }
    var well = e.target.closest('.rs-well-drop');
    if (well && draggedField) {
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
      well.classList.add('rs-drag-over');
      return;
    }
    var targetVTab = e.target.closest('.rs-canvas-tab');
    if (targetVTab && draggedVisual && targetVTab.getAttribute('data-visual-tab') !== draggedVisual) {
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
      targetVTab.classList.add('rs-drag-over');
      return;
    }
    var card = e.target.closest('.rs-visual-card');
    if (card && draggedVisual && card.getAttribute('data-visual-code') !== draggedVisual) {
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
      card.classList.add('rs-drag-over');
    }
  });

  document.addEventListener('dragleave', function (e) {
    if (!e.target || typeof e.target.closest !== 'function') return;
    var pCard = e.target.closest('.rs-pmodal-canvas-card');
    if (pCard) pCard.classList.remove('rs-drag-over');
    var pRow = e.target.closest('.rs-pmodal-canvas-row, .rs-pmodal-canvas-row-over');
    if (pRow) pRow.classList.remove('rs-drag-over');
    var chip = e.target.closest('.rs-field-chip');
    if (chip) chip.classList.remove('rs-drag-over');
    var well = e.target.closest('.rs-well-drop');
    if (well) well.classList.remove('rs-drag-over');
    var vTab = e.target.closest('.rs-canvas-tab');
    if (vTab) vTab.classList.remove('rs-drag-over');
    var card = e.target.closest('.rs-visual-card');
    if (card) card.classList.remove('rs-drag-over');
  });

  document.addEventListener('drop', function (e) {
    if (!e.target || typeof e.target.closest !== 'function') return;
    if (draggedParamCode) {
      var targetParamCard = e.target.closest('.rs-pmodal-canvas-card');
      var targetParamRow = e.target.closest('.rs-pmodal-canvas-row, .rs-pmodal-canvas-row-over');
      if (targetParamCard && targetParamCard.getAttribute('data-param-code') !== draggedParamCode) {
        e.preventDefault();
        e.stopPropagation();
        sendDndEvent(
          {
            kind: 'studio-param-reorder',
            from_code: draggedParamCode,
            to_code: targetParamCard.getAttribute('data-param-code') || '',
            to_row: Number(targetParamCard.getAttribute('data-row') || '1'),
          },
          'rs-pmodal-drag-store'
        );
        cleanup();
        return;
      }
      if (targetParamRow) {
        e.preventDefault();
        e.stopPropagation();
        sendDndEvent(
          {
            kind: 'studio-param-reorder',
            from_code: draggedParamCode,
            to_code: '',
            to_row: Number(targetParamRow.getAttribute('data-canvas-row') || '1'),
          },
          'rs-pmodal-drag-store'
        );
        cleanup();
        return;
      }
    }
    var targetChip = e.target.closest('.rs-field-chip');
    if (draggedChip && targetChip && targetChip.getAttribute('data-visual-code') === draggedChip.visualCode) {
      var toIdx = Number(targetChip.getAttribute('data-field-idx') || '-1');
      if (toIdx >= 0 && toIdx !== draggedChip.fieldIdx) {
        e.preventDefault();
        e.stopPropagation();
        sendDndEvent({
          kind: 'visual-field-reorder',
          visual_code: draggedChip.visualCode,
          from_idx: draggedChip.fieldIdx,
          to_idx: toIdx,
        });
        cleanup();
        return;
      }
    }
    var well = e.target.closest('.rs-well-drop');
    if (well && draggedField) {
      e.preventDefault();
      sendDndEvent({
        kind: 'field-drop',
        field_kind: draggedField.kind,
        field_id: Number(draggedField.id),
        visual_code: well.getAttribute('data-visual-code') || '',
        well_role: well.getAttribute('data-well-role') || '',
      });
      cleanup();
      return;
    }
    var targetVTabDrop = e.target.closest('.rs-canvas-tab');
    if (targetVTabDrop && draggedVisual) {
      var toTabCode = targetVTabDrop.getAttribute('data-visual-tab') || '';
      if (toTabCode && toTabCode !== draggedVisual) {
        e.preventDefault();
        sendDndEvent({
          kind: 'visual-reorder',
          from_code: draggedVisual,
          to_code: toTabCode,
        });
        cleanup();
        return;
      }
    }
    var card = e.target.closest('.rs-visual-card');
    if (card && draggedVisual) {
      e.preventDefault();
      sendDndEvent({
        kind: 'visual-reorder',
        from_code: draggedVisual,
        to_code: card.getAttribute('data-visual-code') || '',
      });
      cleanup();
    }
  });

  document.addEventListener('dragend', cleanup);

  function resizeVisibleCanvasPlots() {
    window.requestAnimationFrame(function () {
      var plots = document.querySelectorAll('#rs-canvas-body .js-plotly-plot');
      plots.forEach(function (el) {
        if (el.offsetParent !== null && window.Plotly && window.Plotly.Plots) {
          try {
            window.Plotly.Plots.resize(el);
          } catch (_err) {
            // ignore
          }
        }
      });
      try {
        window.dispatchEvent(new Event('resize'));
      } catch (_err2) {
        // ignore
      }
    });
  }

  // Click vùng khung/chip -> chọn visual card; click Tab Canvas -> resize Plotly nếu có.
  document.addEventListener('click', function (e) {
    if (!e.target || typeof e.target.closest !== 'function') return;
    if (e.target.closest('.rs-canvas-tab')) {
      setTimeout(resizeVisibleCanvasPlots, 30);
      return;
    }
    if (e.target.closest('button, a, input, select')) return;
    var wire = e.target.closest('.rs-card-wire');
    if (!wire) return;
    var card = wire.closest('.rs-visual-card');
    var body = card && card.querySelector('.rs-visual-card-body');
    if (body) body.click();
  });

  // ─── Clientside helpers cho Report Studio (0ms round-trip) ─────────────────
  var ROLE_SHORT_TAGS = {
    X: 'X',
    Y: 'Y',
    Y2: 'Y2',
    SERIES: 'Chuỗi',
    ROWS: 'Hàng',
    COLUMNS: 'Cột',
    VALUES: 'GT',
    VALUE: 'M',
  };
  var MEASURE_WELLS = { Y: true, Y2: true, VALUES: true, VALUE: true };
  var EDITABLE_STATUSES = { DRAFT: true, DRY_RUN_OK: true };

  function isDraftEditable(draft) {
    var st = (((draft || {}).version || {}).status || 'DRAFT').toUpperCase();
    return !!EDITABLE_STATUSES[st];
  }

  function computeUsage(draft, selection) {
    var activeRoles = {}; // key -> [{tag, meas}]
    var otherUsed = {};
    var visuals = (draft && draft.visuals) || [];
    var selCode = (selection && selection.visual_code) ? String(selection.visual_code) : '';
    for (var i = 0; i < visuals.length; i++) {
      var vis = visuals[i] || {};
      var vcode = String(vis.code || '');
      var vtype = String(vis.visual_type || 'TABLE').toUpperCase();
      var isSelected = Boolean(selCode) && vcode === selCode;
      var fields = vis.fields || [];
      for (var j = 0; j < fields.length; j++) {
        var f = fields[j] || {};
        var key = null;
        var isMeasKind = false;
        if (f.measure_id) {
          key = 'measure:' + Number(f.measure_id);
          isMeasKind = true;
        } else if (f.field_id) {
          key = 'field:' + Number(f.field_id);
        } else {
          continue;
        }
        if (!isSelected) {
          otherUsed[key] = true;
          continue;
        }
        var role = String(f.well_role || '');
        var isMeasStyle = isMeasKind || !!MEASURE_WELLS[role];
        var tag = (vtype === 'TABLE' && isMeasStyle) ? 'M' : (ROLE_SHORT_TAGS[role] || role);
        if (!activeRoles[key]) activeRoles[key] = [];
        var bucket = activeRoles[key];
        var exists = false;
        for (var k = 0; k < bucket.length; k++) {
          if (bucket[k].tag === tag && bucket[k].meas === isMeasStyle) {
            exists = true;
            break;
          }
        }
        if (!exists) bucket.push({ tag: tag, meas: isMeasStyle });
      }
    }
    Object.keys(activeRoles).forEach(function (k) {
      delete otherUsed[k];
    });
    return { activeRoles: activeRoles, otherUsed: otherUsed, selCode: selCode };
  }

  window.dash_clientside = window.dash_clientside || {};
  window.dash_clientside.recon_studio = {
    syncFieldsAndHint: function (query, usageFilter, selection, draft, modelBundle) {
      if (!draft) {
        return [window.dash_clientside.no_update, window.dash_clientside.no_update];
      }
      var editable = isDraftEditable(draft);
      var q = String(query || '').trim().toLowerCase();
      var mode = String(usageFilter || 'all');
      var usage = computeUsage(draft, selection);
      var activeRoles = usage.activeRoles;
      var otherUsed = usage.otherUsed;
      var hasSel = Boolean(usage.selCode);

      var rows = document.querySelectorAll('#rs-fields-body .rs-field-row');
      var totalCount = rows.length;
      if (totalCount === 0 && modelBundle) {
        var tbls = modelBundle.tables || [];
        for (var ti = 0; ti < tbls.length; ti++) {
          if (tbls[ti].is_hidden) continue;
          var flds = tbls[ti].fields || [];
          for (var fi = 0; fi < flds.length; fi++) {
            if (flds[fi].is_visible && String(flds[fi].field_role || '').toUpperCase() !== 'HIDDEN') {
              totalCount += 1;
            }
          }
        }
        totalCount += ((modelBundle.measures || []).length);
      }

      var usedCount = 0;
      var shownCount = 0;
      rows.forEach(function (row) {
        var kind = row.getAttribute('data-kind') || 'field';
        var fid = row.getAttribute('data-field-id') || '0';
        var code = row.getAttribute('data-code') || '';
        var hay = row.getAttribute('data-search') || '';
        var key = kind + ':' + Number(fid);
        var roles = activeRoles[key] || null;
        var isActive = Boolean(roles && roles.length > 0);
        var isOther = Boolean(otherUsed[key]);
        var isUsedForFilter = hasSel ? isActive : (isActive || isOther);
        if (isUsedForFilter) usedCount += 1;

        var isMeasStyle = false;
        if (roles) {
          for (var r = 0; r < roles.length; r++) {
            if (roles[r].meas) { isMeasStyle = true; break; }
          }
        }
        if (isActive && kind === 'measure') isMeasStyle = true;

        var matchedQuery = !q || hay.indexOf(q) !== -1;
        var keptByMode = mode === 'used' ? isUsedForFilter : (mode === 'unused' ? !isUsedForFilter : true);
        var visible = matchedQuery && keptByMode;

        var cls = 'rs-field-row';
        if (isActive) cls += isMeasStyle ? ' rs-field-active-meas' : ' rs-field-active-dim';
        if (q && matchedQuery) cls += ' rs-match';
        if (row.className !== cls) row.className = cls;

        var dotSlot = row.querySelector('.rs-dot-slot');
        if (dotSlot) {
          var wantDot = '';
          if (isActive) {
            wantDot = '<span class="rs-used-dot ' + (isMeasStyle ? 'rs-dot-meas' : 'rs-dot-dim') + '" title="Đang dùng trong visual đang chọn"></span>';
          } else if (isOther) {
            wantDot = '<span class="rs-used-dot rs-dot-other" title="Đang dùng ở visual khác"></span>';
          }
          if (dotSlot.innerHTML !== wantDot) dotSlot.innerHTML = wantDot;
        }

        var roleSlot = row.querySelector('.rs-role-slot');
        if (roleSlot) {
          var wantRole = '';
          if (isActive && roles) {
            var tagText = roles.map(function (x) { return x.tag; }).join('·');
            wantRole = '<span class="rs-role-tag ' + (isMeasStyle ? 'rs-role-meas' : 'rs-role-dim') + '">' + tagText + '</span>';
          }
          if (roleSlot.innerHTML !== wantRole) roleSlot.innerHTML = wantRole;
        }

        var btn = row.querySelector('.rs-field-action-badge');
        if (btn) {
          var showRemove = editable && isActive;
          var wantAria = showRemove ? ('Gỡ trường ' + code + ' khỏi visual') : ('Thêm trường ' + code + ' vào visual');
          var wantTitle = showRemove
            ? 'Đang dùng trong visual này — bấm để gỡ khỏi visual'
            : 'Thêm vào visual đang chọn (hoặc tạo Bảng mới nếu chưa chọn)';
          if (btn.getAttribute('aria-label') !== wantAria) btn.setAttribute('aria-label', wantAria);
          if (btn.getAttribute('title') !== wantTitle) btn.setAttribute('title', wantTitle);
          var iconSpan = btn.querySelector('.rs-icon-plus, .rs-icon-check');
          var wantIconCls = showRemove ? 'rs-icon-check' : 'rs-icon-plus';
          if (iconSpan && iconSpan.className !== wantIconCls) iconSpan.className = wantIconCls;
          btn.setAttribute('data-variant', showRemove ? 'light' : 'subtle');
        }

        row.style.display = visible ? '' : 'none';
        if (visible) shownCount += 1;
      });

      var groups = document.querySelectorAll('#rs-fields-body .rs-field-group');
      groups.forEach(function (grp) {
        var anyVis = false;
        grp.querySelectorAll('.rs-field-row').forEach(function (r) {
          if (r.style.display !== 'none') anyVis = true;
        });
        grp.style.display = anyVis ? '' : 'none';
      });

      var emptyEl = document.getElementById('rs-fields-client-empty');
      if (emptyEl) {
        if (rows.length > 0 && shownCount === 0) {
          var msg = 'Không tìm thấy trường — thử từ khóa khác hoặc xóa bộ lọc.';
          if (mode === 'used' && !q) msg = 'Chưa có trường nào được kéo — bấm + để thêm trường vào visual.';
          else if (mode === 'unused' && !q) msg = 'Tất cả trường đã được kéo vào Data Well.';
          emptyEl.textContent = msg;
          emptyEl.style.display = 'block';
        } else {
          emptyEl.style.display = 'none';
        }
      }

      var segData = [
        { label: 'Tất cả (' + totalCount + ')', value: 'all' },
        { label: 'Đã kéo (' + usedCount + ')', value: 'used' },
        { label: 'Chưa kéo (' + Math.max(0, totalCount - usedCount) + ')', value: 'unused' },
      ];

      var hintTxt = 'Báo cáo đang ở chế độ chỉ đọc.';
      if (editable) {
        var visuals = draft.visuals || [];
        var selectedVis = null;
        if (usage.selCode) {
          for (var vi = 0; vi < visuals.length; vi++) {
            if (String(visuals[vi].code || '') === usage.selCode) {
              selectedVis = visuals[vi];
              break;
            }
          }
        }
        if (!selectedVis) {
          hintTxt = 'Chưa chọn visual · Bấm + để tạo Bảng mới hoặc chọn loại ở Canvas.';
        } else {
          hintTxt = 'Đang gắn vào: ' + String(selectedVis.title || selectedVis.code || '') + ' · Bấm + hoặc kéo thả vào Data Well.';
        }
      }
      return [segData, hintTxt];
    },

    syncCheckedFields: function (checkedList, checkIds, draft) {
      var list = checkedList || [];
      var ids = checkIds || [];
      var out = [];
      for (var i = 0; i < list.length; i++) {
        if (!list[i]) continue;
        var ident = ids[i] || {};
        out.push({ kind: String(ident.kind || 'field'), id: Number(ident.id || 0) });
      }
      var editable = draft ? isDraftEditable(draft) : true;
      var label = out.length > 0 ? ('+ Đã chọn (' + out.length + ')') : '+ Đã chọn';
      return [out, out.length === 0 || !editable, label];
    },

    afterPanelsToggle: function (_state) {
      setTimeout(resizeVisibleCanvasPlots, 50);
      return window.dash_clientside.no_update;
    },
  };

  // Đồng bộ chế độ sáng/tối cho biểu đồ Plotly.
  sendDarkMode();
  if (typeof MutationObserver !== 'undefined') {
    var observer = new MutationObserver(function (mutations) {
      for (var i = 0; i < mutations.length; i++) {
        if (mutations[i].attributeName === 'data-mantine-color-scheme') {
          sendDarkMode();
          break;
        }
      }
    });
    observer.observe(document.documentElement, { attributes: true });
  }
})();
