/**
 * ReconHub — Mail Template Studio V2 Clientside Interactions:
 * 1. HTML5 Drag & Drop sắp xếp thứ tự các khối trên Canvas (mail-studio-reorder-store).
 * 2. Chèn {{token}} trực tiếp tại vị trí con trỏ (selectionStart/selectionEnd) của ô nhập
 *    vừa focus gần nhất và đồng bộ qua window.dash_clientside.set_props.
 * 3. Tìm kiếm & lọc tức thì danh sách thẻ Token theo key và nhãn tiếng Việt.
 */
(function () {
  'use strict';

  const ALLOWED_TOKEN_INPUT_IDS = [
    'mail-studio-subject-input',
    'mail-studio-preheader-input',
    'mail-studio-prop-text',
    'mail-studio-prop-callout-title',
    'mail-studio-prop-ind-text',
    'mail-studio-prop-kv-text',
    'mail-studio-prop-kpi-text',
  ];

  let draggedBlockId = null;
  let lastSentTs = 0;
  let lastFocusedInputId = null;
  let lastSelectionStart = null;
  let lastSelectionEnd = null;

  /* ------------------------------------------------------------------ *
   * 1. Drag & Drop Reorder                                             *
   * ------------------------------------------------------------------ */
  function sendReorderEvent(fromId, toId) {
    if (!fromId || !toId || fromId === toId) return;
    const now = Date.now();
    if (now - lastSentTs < 250) return;
    lastSentTs = now;

    if (window.dash_clientside && typeof window.dash_clientside.set_props === 'function') {
      try {
        window.dash_clientside.set_props('mail-studio-reorder-store', {
          data: {
            from_id: Number(fromId),
            to_id: Number(toId),
            _ts: now,
          },
        });
      } catch (err) {
        console.error('sendReorderEvent set_props error:', err);
      }
    }
  }

  function cleanupDrag() {
    draggedBlockId = null;
    document.querySelectorAll('.mail-item-dragging').forEach(function (el) {
      el.classList.remove('mail-item-dragging');
    });
    document.querySelectorAll('.mail-item-drag-over-top, .mail-item-drag-over-bottom').forEach(function (el) {
      el.classList.remove('mail-item-drag-over-top', 'mail-item-drag-over-bottom');
    });
  }

  function enableDraggable(e) {
    if (!e.target || typeof e.target.closest !== 'function') return;
    const handle = e.target.closest('.mail-drag-handle');
    if (handle) {
      const item = handle.closest('.mail-drag-item');
      if (item && item.getAttribute('draggable') !== 'true') {
        item.setAttribute('draggable', 'true');
      }
    }
  }

  document.addEventListener('mouseover', enableDraggable);
  document.addEventListener('mousedown', enableDraggable);

  document.addEventListener('dragstart', function (e) {
    if (!e.target || typeof e.target.closest !== 'function') return;
    const item = e.target.closest('.mail-drag-item');
    if (!item) return;

    draggedBlockId = item.getAttribute('data-block-id');
    if (e.dataTransfer) {
      e.dataTransfer.setData('text/plain', draggedBlockId || '');
      e.dataTransfer.effectAllowed = 'move';
    }
    item.classList.add('mail-item-dragging');
  });

  document.addEventListener('dragover', function (e) {
    if (!draggedBlockId || !e.target || typeof e.target.closest !== 'function') return;
    const targetItem = e.target.closest('.mail-drag-item');
    if (targetItem && targetItem.getAttribute('data-block-id') !== draggedBlockId) {
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';

      const rect = targetItem.getBoundingClientRect();
      const midY = rect.top + rect.height / 2;
      if (e.clientY < midY) {
        targetItem.classList.add('mail-item-drag-over-top');
        targetItem.classList.remove('mail-item-drag-over-bottom');
      } else {
        targetItem.classList.add('mail-item-drag-over-bottom');
        targetItem.classList.remove('mail-item-drag-over-top');
      }
    }
  });

  document.addEventListener('dragleave', function (e) {
    if (!e.target || typeof e.target.closest !== 'function') return;
    const targetItem = e.target.closest('.mail-drag-item');
    if (targetItem && e.relatedTarget && !targetItem.contains(e.relatedTarget)) {
      targetItem.classList.remove('mail-item-drag-over-top', 'mail-item-drag-over-bottom');
    }
  });

  document.addEventListener('drop', function (e) {
    if (!draggedBlockId || !e.target || typeof e.target.closest !== 'function') return;
    e.preventDefault();
    const targetItem = e.target.closest('.mail-drag-item');
    if (targetItem) {
      const targetBlockId = targetItem.getAttribute('data-block-id');
      if (targetBlockId && targetBlockId !== draggedBlockId) {
        sendReorderEvent(draggedBlockId, targetBlockId);
      }
    }
    cleanupDrag();
  });

  document.addEventListener('dragend', cleanupDrag);

  /* ------------------------------------------------------------------ *
   * 2. Caret Tracking & Direct Token Insertion                         *
   * ------------------------------------------------------------------ */
  function findNativeInputById(compId) {
    if (!compId) return null;
    const el = document.getElementById(compId);
    if (!el) return null;
    if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') {
      return el;
    }
    return el.querySelector('textarea, input');
  }

  function isElementVisible(el) {
    if (!el) return false;
    return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  }

  function matchAllowedInputId(target) {
    if (!target || (target.tagName !== 'INPUT' && target.tagName !== 'TEXTAREA')) {
      return null;
    }
    if (target.id && ALLOWED_TOKEN_INPUT_IDS.indexOf(target.id) !== -1) {
      return target.id;
    }
    for (let i = 0; i < ALLOWED_TOKEN_INPUT_IDS.length; i += 1) {
      const cid = ALLOWED_TOKEN_INPUT_IDS[i];
      const host = document.getElementById(cid);
      if (host && host.contains(target)) {
        return cid;
      }
    }
    return null;
  }

  function recordCaretState(e) {
    const matchedId = matchAllowedInputId(e.target);
    if (!matchedId) return;
    const el = e.target;
    lastFocusedInputId = matchedId;
    if (typeof el.selectionStart === 'number') {
      lastSelectionStart = el.selectionStart;
      lastSelectionEnd = typeof el.selectionEnd === 'number' ? el.selectionEnd : el.selectionStart;
    } else {
      const len = (el.value || '').length;
      lastSelectionStart = len;
      lastSelectionEnd = len;
    }
  }

  document.addEventListener('focusin', recordCaretState);
  document.addEventListener('input', recordCaretState);
  document.addEventListener('change', recordCaretState);
  document.addEventListener('keyup', recordCaretState);
  document.addEventListener('mouseup', recordCaretState);
  document.addEventListener('select', recordCaretState);

  function resolveTargetInputForInsertion() {
    if (lastFocusedInputId) {
      const lastEl = findNativeInputById(lastFocusedInputId);
      if (lastEl && isElementVisible(lastEl)) {
        return { id: lastFocusedInputId, el: lastEl, hadFocusHistory: true };
      }
    }
    const defaultPropText = findNativeInputById('mail-studio-prop-text');
    if (defaultPropText && isElementVisible(defaultPropText)) {
      return { id: 'mail-studio-prop-text', el: defaultPropText, hadFocusHistory: false };
    }
    const fallbackSubj = findNativeInputById('mail-studio-subject-input');
    if (fallbackSubj) {
      return { id: 'mail-studio-subject-input', el: fallbackSubj, hadFocusHistory: false };
    }
    return null;
  }

  // Ngăn blur ô đang focus khi nhấn chuột xuống thẻ token
  document.addEventListener('mousedown', function (e) {
    if (!e.target || typeof e.target.closest !== 'function') return;
    const card = e.target.closest('.mail-token-card[data-token]');
    if (card) {
      e.preventDefault();
    }
  });

  document.addEventListener('click', function (e) {
    if (!e.target || typeof e.target.closest !== 'function') return;
    const card = e.target.closest('.mail-token-card[data-token]');
    if (!card) return;

    const rawToken = (card.getAttribute('data-token') || '').trim();
    if (!rawToken) return;

    const resolved = resolveTargetInputForInsertion();
    if (!resolved || !resolved.el) return;

    const inputEl = resolved.el;
    const compId = resolved.id;
    const tokenExpr = '{{' + rawToken + '}}';
    const curVal = inputEl.value || '';

    let start = curVal.length;
    let end = curVal.length;

    if (document.activeElement === inputEl && typeof inputEl.selectionStart === 'number') {
      start = inputEl.selectionStart;
      end = typeof inputEl.selectionEnd === 'number' ? inputEl.selectionEnd : start;
    } else if (resolved.hadFocusHistory && typeof lastSelectionStart === 'number') {
      start = Math.min(Math.max(0, lastSelectionStart), curVal.length);
      end = Math.min(Math.max(start, lastSelectionEnd || start), curVal.length);
    }

    const newVal = curVal.slice(0, start) + tokenExpr + curVal.slice(end);
    const nextPos = start + tokenExpr.length;

    inputEl.value = newVal;
    try {
      inputEl.focus();
      if (typeof inputEl.setSelectionRange === 'function') {
        inputEl.setSelectionRange(nextPos, nextPos);
      }
    } catch (_err) {
      // Ignore selection range errors on unsupported input types
    }

    lastFocusedInputId = compId;
    lastSelectionStart = nextPos;
    lastSelectionEnd = nextPos;

    if (window.dash_clientside && typeof window.dash_clientside.set_props === 'function') {
      try {
        window.dash_clientside.set_props(compId, { value: newVal });
      } catch (err) {
        console.error('Token insertion set_props error:', err);
      }
    }
  });

  /* ------------------------------------------------------------------ *
   * 3. Instant Clientside Token Search Filter                          *
   * ------------------------------------------------------------------ */
  function applyTokenSearchFilter(rawQuery) {
    const container = document.getElementById('mail-studio-tokens-container');
    if (!container) return;
    const q = (rawQuery || '').trim().toLowerCase();
    const cards = container.querySelectorAll('.mail-token-card');
    cards.forEach(function (card) {
      if (!q) {
        card.style.display = '';
        return;
      }
      const hay = (card.getAttribute('data-search') || card.textContent || '').toLowerCase();
      card.style.display = hay.indexOf(q) !== -1 ? '' : 'none';
    });
  }

  document.addEventListener('input', function (e) {
    if (!e.target) return;
    if (e.target.id === 'mail-studio-token-search') {
      applyTokenSearchFilter(e.target.value);
    }
  });

  /* ------------------------------------------------------------------ *
   * 4. Auto-size Preview Iframe Height (không sinh thanh cuộn lồng)     *
   * ------------------------------------------------------------------ */
  function syncPreviewIframeHeight(iframe) {
    if (!iframe || iframe.id !== 'mail-studio-preview-iframe') return;
    try {
      const doc = iframe.contentDocument || (iframe.contentWindow && iframe.contentWindow.document);
      if (!doc || !doc.documentElement) return;
      doc.documentElement.style.overflow = 'hidden';
      if (doc.body) {
        doc.body.style.overflow = 'hidden';
      }
      const h = Math.max(
        doc.documentElement.scrollHeight || 0,
        doc.body ? doc.body.scrollHeight : 0,
        120
      );
      iframe.style.height = h + 'px';
    } catch (_err) {
      // Ignore transient load states
    }
  }

  document.addEventListener(
    'load',
    function (e) {
      if (e.target && e.target.id === 'mail-studio-preview-iframe') {
        syncPreviewIframeHeight(e.target);
      }
    },
    true
  );
})();
