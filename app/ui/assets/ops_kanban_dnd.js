/**
 * ReconHub — Task 1008: HTML5 Drag & Drop cho bảng Kanban điều phối Bug/Công việc.
 * Mọi transition vẫn đi qua `ops-tkt-kanban-drop-store` -> server validate State Machine & RBAC.
 */
(function () {
  'use strict';

  let dragPayload = null;

  function clearDragVisuals() {
    document.querySelectorAll('.ops-kb-dragging').forEach(function (el) {
      el.classList.remove('ops-kb-dragging');
    });
    document.querySelectorAll('.ops-kb-col-over').forEach(function (el) {
      el.classList.remove('ops-kb-col-over');
    });
  }

  document.addEventListener('dragstart', function (e) {
    if (!e.target || typeof e.target.closest !== 'function') return;
    const card = e.target.closest('.ops-kanban-card');
    if (!card) return;
    const tid = card.getAttribute('data-ticket-id');
    const st = card.getAttribute('data-status');
    const rv = card.getAttribute('data-row-version');
    if (!tid || !st) return;

    dragPayload = {
      ticket_id: Number(tid),
      from_status: st,
      row_version: Number(rv || '1'),
    };
    card.classList.add('ops-kb-dragging');
    if (e.dataTransfer) {
      e.dataTransfer.effectAllowed = 'move';
      try {
        e.dataTransfer.setData('text/plain', String(tid));
      } catch (_err) {
        // Ignore browser restrictions on custom synthetic events
      }
    }
  });

  document.addEventListener('dragover', function (e) {
    if (!dragPayload) return;
    if (!e.target || typeof e.target.closest !== 'function') return;
    const col = e.target.closest('.ops-kanban-col');
    if (!col) return;
    e.preventDefault();
    if (e.dataTransfer) {
      e.dataTransfer.dropEffect = 'move';
    }
    document.querySelectorAll('.ops-kb-col-over').forEach(function (other) {
      if (other !== col) other.classList.remove('ops-kb-col-over');
    });
    col.classList.add('ops-kb-col-over');
  });

  document.addEventListener('dragleave', function (e) {
    if (!dragPayload || !e.target || typeof e.target.closest !== 'function') return;
    const col = e.target.closest('.ops-kanban-col');
    if (!col) return;
    if (!e.relatedTarget || !col.contains(e.relatedTarget)) {
      col.classList.remove('ops-kb-col-over');
    }
  });

  document.addEventListener('drop', function (e) {
    if (!dragPayload || !e.target || typeof e.target.closest !== 'function') return;
    const col = e.target.closest('.ops-kanban-col');
    if (!col) return;
    e.preventDefault();
    const targetStatus = col.getAttribute('data-target-status');
    const payload = Object.assign({}, dragPayload, {
      target_status: targetStatus || '',
      _ts: Date.now(),
    });
    dragPayload = null;
    clearDragVisuals();

    if (!targetStatus || !window.dash_clientside || typeof window.dash_clientside.set_props !== 'function') {
      return;
    }
    try {
      window.dash_clientside.set_props('ops-tkt-kanban-drop-store', { data: payload });
    } catch (err) {
      console.error('ops_kanban_dnd set_props error:', err);
    }
  });

  document.addEventListener('dragend', function () {
    dragPayload = null;
    clearDragVisuals();
  });

  // Task 1011 — Enter gửi tin nhắn trong khung Chat phiếu (Shift+Enter xuống dòng)
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter' || e.shiftKey || e.isComposing) return;
    if (!e.target || typeof e.target.closest !== 'function') return;
    const wrap = e.target.closest('.ops-chat-enter-input');
    if (!wrap) return;
    const bar = wrap.closest('.ops-composer-bar');
    if (!bar) return;
    const sendBtn = bar.querySelector('.ops-chat-send-btn');
    if (sendBtn && !sendBtn.disabled) {
      e.preventDefault();
      window.setTimeout(function () {
        if (!sendBtn.disabled) sendBtn.click();
      }, 20);
    }
  });
})();
