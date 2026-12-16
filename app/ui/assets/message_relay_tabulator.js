/**
 * ReconHub - Tabulator Controllers cho Trung chuyển bản tin bất đồng bộ (/message-relay)
 *
 * Exports:
 * - window.reconRelayCopyText(text)
 * - window.messageRelayMessagesCtrl  (Tab 1: Messages Grid + Saved Views + Ẩn/hiện cột)
 * - window.messageRelayRoutesCtrl    (Tab 2: Routes Grid)
 * - window.messageRelayHealthCtrl    (Tab 3: Heartbeat & Circuit Breaker Grid)
 */

(function () {
    "use strict";

    var S = window.ReconTabulatorShared;

    // -------------------------------------------------------------------------
    // 1. Clipboard helper (HTTPS Clipboard API + execCommand fallback)
    // -------------------------------------------------------------------------
    function fallbackCopyText(str) {
        var ta = document.createElement("textarea");
        ta.value = str;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.top = "-9999px";
        ta.style.left = "-9999px";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        var ok = false;
        try {
            ta.focus();
            ta.select();
            ta.setSelectionRange(0, str.length);
            ok = document.execCommand("copy");
        } catch (_err) {
            ok = false;
        } finally {
            if (ta.parentNode) {
                ta.parentNode.removeChild(ta);
            }
        }
        return ok;
    }

    window.reconRelayCopyText = function (text) {
        var str = String(text == null ? "" : text);
        if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
            try {
                navigator.clipboard.writeText(str).catch(function () {
                    fallbackCopyText(str);
                });
                return true;
            } catch (_err) {
                return fallbackCopyText(str);
            }
        }
        return fallbackCopyText(str);
    };

    // -------------------------------------------------------------------------
    // 2. Shared XSS-safe helpers, SVG icons & semantic status badge renderer
    // -------------------------------------------------------------------------
    function getShared() {
        return S || window.ReconTabulatorShared || null;
    }

    function esc(v) {
        var shared = getShared();
        if (shared && typeof shared.escapeHtml === "function") {
            return shared.escapeHtml(v);
        }
        return String(v == null ? "" : v)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function substringFilterFunc(headerValue, rowValue) {
        if (headerValue === undefined || headerValue === null || headerValue === "") return true;
        var needle = String(headerValue).trim().toLowerCase();
        if (!needle) return true;
        var hay = String(rowValue === undefined || rowValue === null ? "" : rowValue).toLowerCase();
        return hay.indexOf(needle) !== -1;
    }

    function boolFilterFunc(headerValue, rowValue) {
        if (headerValue === undefined || headerValue === null || headerValue === "") return true;
        var want = String(headerValue).toLowerCase() === "true";
        return Boolean(rowValue) === want;
    }

    function safeRedraw(ctrl) {
        if (
            ctrl &&
            ctrl.table &&
            ctrl.table.element &&
            ctrl.table.element.isConnected &&
            ctrl.table.element.offsetParent !== null
        ) {
            try {
                ctrl.table.redraw(true);
            } catch (_err) {}
        }
    }

    function ensureTabulatorReady(fn) {
        if (typeof Tabulator !== "undefined") {
            fn();
            return;
        }
        if (window.reconLazy && typeof window.reconLazy.ensureTabulator === "function") {
            window.reconLazy.ensureTabulator().then(fn).catch(function (err) {
                console.error("[messageRelayTabulator] Không tải được Tabulator:", err);
            });
        }
    }

    function findRowRecordById(table, rawId) {
        if (!table || rawId === undefined || rawId === null || rawId === "") {
            return { row: null, data: null, id: rawId };
        }
        try {
            var direct = table.getRow(rawId);
            if (direct) {
                var dd = direct.getData() || {};
                return { row: direct, data: dd, id: dd.id !== undefined ? dd.id : rawId };
            }
        } catch (_err) {}
        try {
            var rows = table.getRows() || [];
            var targetStr = String(rawId);
            for (var i = 0; i < rows.length; i++) {
                var d = rows[i].getData() || {};
                if (d.id !== undefined && d.id !== null && String(d.id) === targetStr) {
                    return { row: rows[i], data: d, id: d.id };
                }
            }
        } catch (_err2) {}
        return { row: null, data: null, id: rawId };
    }

    function applySelectedRowHighlight(table, selectedId) {
        if (!table) return;
        try {
            var hasSel = selectedId !== undefined && selectedId !== null && selectedId !== "";
            var selStr = hasSel ? String(selectedId) : "";
            var rows = table.getRows() || [];
            rows.forEach(function (r) {
                var el = r.getElement();
                if (!el) return;
                var d = r.getData() || {};
                if (hasSel && d.id !== undefined && d.id !== null && String(d.id) === selStr) {
                    el.classList.add("mr-row-selected");
                } else {
                    el.classList.remove("mr-row-selected");
                }
            });
        } catch (_err) {}
    }

    var SVG_EYE =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" ' +
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/>' +
        '<circle cx="12" cy="12" r="3"/></svg>';

    var SVG_MORE =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" ' +
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<circle cx="12" cy="12" r="1"/><circle cx="12" cy="5" r="1"/><circle cx="12" cy="19" r="1"/></svg>';

    var SVG_REPLAY_B =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" ' +
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/>' +
        '<path d="M21 3v5h-5"/>' +
        '<path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/>' +
        '<path d="M8 16H3v5"/></svg>';

    var SVG_REPLAY_A =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" ' +
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/></svg>';

    var SVG_EDIT =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" ' +
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="M12 20h9"/>' +
        '<path d="M16.376 3.622a1 1 0 0 1 3.002 3.002L7.368 18.635a2 2 0 0 1-.855.506l-2.872.838a.5.5 0 0 1-.62-.62l.838-2.872a2 2 0 0 1 .506-.854z"/></svg>';

    var SVG_POWER =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" ' +
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.77.04"/></svg>';

    var SVG_TRASH =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" ' +
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/>' +
        '<path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/></svg>';

    var TONE_TOKENS = {
        ok: { fg: "var(--ok)", bg: "var(--ok-soft)" },
        info: { fg: "var(--info)", bg: "var(--info-soft)" },
        warn: { fg: "var(--warn)", bg: "var(--warn-soft)" },
        crit: { fg: "var(--crit)", bg: "var(--crit-soft)" },
        off: { fg: "var(--off)", bg: "var(--off-soft)" },
        purple: { fg: "var(--purple)", bg: "var(--purple-soft)" }
    };

    var STATUS_META = {
        ACCEPTED: { label: "Đã tiếp nhận", tone: "info" },
        SENDING_TO_B: { label: "Đang gửi B", tone: "info" },
        SENDING: { label: "Đang gửi B", tone: "info" },
        WAITING_B_RESULT: { label: "Chờ B callback", tone: "purple" },
        B_COMPLETED: { label: "B đã trả KQ", tone: "info" },
        CALLBACK_RECEIVED: { label: "B đã trả KQ", tone: "info" },
        DELIVERING_TO_A: { label: "Đang Push A", tone: "info" },
        COMPLETED: { label: "Hoàn tất", tone: "ok" },
        DELIVERED: { label: "Hoàn tất", tone: "ok" },
        SEND_B_FAILED: { label: "Lỗi gửi B", tone: "warn" },
        TIMEOUT_WAITING_B: { label: "Quá hạn chờ B", tone: "crit" },
        B_ERROR: { label: "B báo lỗi", tone: "crit" },
        CALLBACK_ERROR: { label: "B báo lỗi", tone: "crit" },
        PUSH_A_FAILED: { label: "Lỗi Push A", tone: "warn" },
        PUSH_FAILED: { label: "Lỗi Push A", tone: "warn" },
        DLQ: { label: "DLQ", tone: "crit" },
        PENDING_SEND: { label: "Chờ gửi B", tone: "off" },
        PENDING_PUSH: { label: "Chờ Push A", tone: "info" },
        NOT_READY: { label: "Chưa sẵn sàng", tone: "off" },
        SKIPPED: { label: "Bỏ qua Push", tone: "off" },
        UP: { label: "UP", tone: "ok" },
        DEGRADED: { label: "DEGRADED", tone: "warn" },
        DOWN: { label: "DOWN", tone: "crit" },
        CLOSED: { label: "CLOSED", tone: "ok" },
        OPEN: { label: "OPEN", tone: "crit" },
        HALF_OPEN: { label: "HALF_OPEN", tone: "warn" }
    };

    var OVERALL_STATUS_OPTIONS = [
        { value: "ACCEPTED", label: "Đã tiếp nhận" },
        { value: "SENDING_TO_B", label: "Đang gửi B" },
        { value: "WAITING_B_RESULT", label: "Chờ B callback" },
        { value: "B_COMPLETED", label: "B đã trả KQ" },
        { value: "DELIVERING_TO_A", label: "Đang Push A" },
        { value: "COMPLETED", label: "Hoàn tất" },
        { value: "SEND_B_FAILED", label: "Lỗi gửi B" },
        { value: "TIMEOUT_WAITING_B", label: "Quá hạn chờ B" },
        { value: "B_ERROR", label: "B báo lỗi" },
        { value: "PUSH_A_FAILED", label: "Lỗi Push A" },
        { value: "DLQ", label: "DLQ" }
    ];

    var B_STATUS_OPTIONS = [
        { value: "PENDING_SEND", label: "Chờ gửi B" },
        { value: "SENDING", label: "Đang gửi B" },
        { value: "WAITING_B_RESULT", label: "Chờ B callback" },
        { value: "CALLBACK_RECEIVED", label: "B đã trả KQ" },
        { value: "SEND_B_FAILED", label: "Lỗi gửi B" },
        { value: "TIMEOUT_WAITING_B", label: "Quá hạn chờ B" },
        { value: "CALLBACK_ERROR", label: "B báo lỗi" },
        { value: "DLQ", label: "DLQ" }
    ];

    var A_PUSH_STATUS_OPTIONS = [
        { value: "NOT_READY", label: "Chưa sẵn sàng" },
        { value: "PENDING_PUSH", label: "Chờ Push A" },
        { value: "SENDING", label: "Đang Push A" },
        { value: "DELIVERED", label: "Hoàn tất" },
        { value: "PUSH_FAILED", label: "Lỗi Push A" },
        { value: "SKIPPED", label: "Bỏ qua Push" },
        { value: "DLQ", label: "DLQ" }
    ];

    var HEALTH_STATUS_OPTIONS = [
        { value: "UP", label: "UP" },
        { value: "DEGRADED", label: "DEGRADED" },
        { value: "DOWN", label: "DOWN" }
    ];

    var CB_STATE_OPTIONS = [
        { value: "CLOSED", label: "CLOSED" },
        { value: "OPEN", label: "OPEN" },
        { value: "HALF_OPEN", label: "HALF_OPEN" }
    ];

    var ROUTE_ACTIVE_OPTIONS = [
        { value: "true", label: "Hoạt động" },
        { value: "false", label: "Đang khóa" }
    ];

    function renderBadgeChip(label, tone, extraStyle) {
        var tk = TONE_TOKENS[tone] || TONE_TOKENS.off;
        var extra = extraStyle ? String(extraStyle) : "";
        return (
            '<span class="mr-status-chip" style="display:inline-flex;align-items:center;gap:5px;' +
            "padding:2px 8px;border-radius:var(--radius-pill,999px);" +
            "font-size:var(--type-chip-size,11px);font-weight:var(--type-chip-weight,600);line-height:1.35;" +
            "white-space:nowrap;color:" + tk.fg + ";background:" + tk.bg + ";" +
            "border:1px solid color-mix(in srgb, " + tk.fg + " 24%, transparent);" + extra + '">' +
            '<span style="width:6px;height:6px;border-radius:50%;background:' + tk.fg + ';flex:0 0 auto;"></span>' +
            "<span>" + esc(label) + "</span></span>"
        );
    }

    function renderStatusBadge(rawStatus, fallbackText) {
        if (rawStatus === undefined || rawStatus === null || String(rawStatus).trim() === "") {
            return '<span class="tab-cell-muted">' + esc(fallbackText || "—") + "</span>";
        }
        var key = String(rawStatus).trim().toUpperCase();
        var meta = STATUS_META[key];
        if (meta) {
            return renderBadgeChip(meta.label, meta.tone);
        }
        return renderBadgeChip(String(rawStatus).trim(), "off");
    }

    function renderHttpBadge(val) {
        if (val === undefined || val === null || val === "" || val === "—") {
            return '<span class="tab-cell-muted">—</span>';
        }
        var num = Number(val);
        if (!isNaN(num) && num > 0) {
            var tone = num >= 200 && num < 300 ? "ok" : (num >= 500 ? "crit" : (num >= 400 ? "warn" : "info"));
            return renderBadgeChip(String(num), tone, "font-family:var(--font-mono);");
        }
        return renderBadgeChip(String(val), "off", "font-family:var(--font-mono);");
    }

    function renderMonoEllipsis(rawVal, isCode) {
        var txt = String(rawVal === undefined || rawVal === null ? "" : rawVal).trim();
        if (!txt) {
            return '<span class="tab-cell-muted">—</span>';
        }
        var cls = isCode ? "tab-cell-code" : "";
        return (
            '<span class="' + cls + '" ' +
            'style="display:inline-block;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;' +
            'font-family:var(--font-mono);" title="' + esc(txt) + '">' + esc(txt) + "</span>"
        );
    }

    // -------------------------------------------------------------------------
    // 3. Controller 1: window.messageRelayMessagesCtrl (Tab 1 Messages Grid)
    // -------------------------------------------------------------------------
    var MSG_PREFIX = "mr-msg";
    var MSG_CONTAINER_ID = "mr-msg-grid";
    var MSG_TRIGGER_ID = "mr-msg-row-action-trigger";
    var MSG_MENU_ID = "mr-msg-floating-menu";
    var MSG_STORAGE_KEY = "reconhub_mr_msg_views_v1";

    function mergeMsgLayout(instance, rawLayout) {
        if (window.ReconTabulatorDFF) {
            return window.ReconTabulatorDFF.mergeControllerLayout(
                instance.dffPrefix,
                rawLayout,
                instance.pickerBaseCols,
                instance.allExtCols,
                { actionsPosition: "left", actionsWidth: 76, hasDff: false }
            );
        }
        return rawLayout;
    }

    var msgSavedViewMixin = (S && typeof S.createSavedViewMethods === "function")
        ? S.createSavedViewMethods({
            selectId: "mr-msg-view-select",
            notifyId: "mr-msg-grid-notification",
            fallbackViewName: "View cá nhân",
            getInitialDefaultLayout: function (instance) {
                return instance._getBaseDefaultLayout();
            },
            prepareViewLayout: mergeMsgLayout
        })
        : {};

    var messageRelayMessagesCtrl = {
        table: null,
        storageKey: MSG_STORAGE_KEY,
        dffPrefix: MSG_PREFIX,
        colPickerPrefix: MSG_PREFIX,
        pickerBaseCols: [
            { field: "correlation_id", label: "Mã đối chiếu", width: 175, locked: true },
            { field: "route_code", label: "Tuyến", width: 130 },
            { field: "overall_status", label: "Trạng thái tổng", width: 145 },
            { field: "b_status", label: "Hệ thống B", width: 135 },
            { field: "a_push_status", label: "Push về A", width: 125 },
            { field: "a_pull_count", label: "Lượt Pull", width: 85 },
            { field: "b_ack_ref", label: "Mã ACK B", width: 145 },
            { field: "external_ref", label: "Mã tham chiếu", width: 130 },
            { field: "created_at", label: "Thời điểm nhận", width: 145 }
        ],
        allExtCols: [],
        hasDff: false,
        coreColumnDefs: null,
        baseColumnDefs: null,
        activeViewId: null,
        resizeObserver: null,
        canOperate: false,
        selectedId: null,
        _container: null,
        _headerFilterFn: null,
        _docClickBound: false,
        _built: false,
        _building: false,
        _latestPayload: null,
        _pendingPayload: null,

        escapeHtml: esc,

        _getBaseDefaultLayout: function () {
            var out = [{ field: "actions", width: 76 }];
            this.pickerBaseCols.forEach(function (c) {
                out.push({ field: c.field, width: c.width });
            });
            return out;
        },

        getDefaultLayout: function () {
            return mergeMsgLayout(this, this._getBaseDefaultLayout());
        },

        _buildCoreColumnDefs: function (shared) {
            var filterFn = function (ph) { return shared.createHeaderInputFilter(ph); };
            this._headerFilterFn = filterFn;

            return [
                {
                    title: "Thao tác",
                    field: "actions",
                    width: 76,
                    minWidth: 72,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerSort: false,
                    resizable: false,
                    frozen: false,
                    formatter: function (cell) {
                        var data = cell.getData() || {};
                        var id = data.id !== undefined && data.id !== null ? data.id : "";
                        var safeId = esc(id);
                        return (
                            '<div class="tab-actions-group">' +
                            '<button type="button" class="tab-icon-btn" data-mr-msg-action="select_row" data-mr-msg-id="' + safeId + '" ' +
                            'title="Xem Workflow" aria-label="Xem Workflow">' + SVG_EYE + "</button>" +
                            '<button type="button" class="tab-icon-btn" data-mr-msg-menu-btn="1" data-mr-msg-id="' + safeId + '" ' +
                            'title="Thao tác message" aria-label="Thao tác message">' + SVG_MORE + "</button>" +
                            "</div>"
                        );
                    }
                },
                {
                    title: "Mã đối chiếu",
                    field: "correlation_id",
                    width: 175,
                    minWidth: 130,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc mã..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderMonoEllipsis(cell.getValue(), true);
                    }
                },
                {
                    title: "Tuyến",
                    field: "route_code",
                    width: 130,
                    minWidth: 95,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc tuyến..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderMonoEllipsis(cell.getValue(), true);
                    }
                },
                {
                    title: "Trạng thái tổng",
                    field: "overall_status",
                    width: 145,
                    minWidth: 115,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: shared.createSelectHeaderFilter(OVERALL_STATUS_OPTIONS),
                    headerFilterFunc: shared.caseInsensitiveFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderStatusBadge(cell.getValue());
                    }
                },
                {
                    title: "Hệ thống B",
                    field: "b_status",
                    width: 135,
                    minWidth: 110,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: shared.createSelectHeaderFilter(B_STATUS_OPTIONS),
                    headerFilterFunc: shared.caseInsensitiveFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderStatusBadge(cell.getValue());
                    }
                },
                {
                    title: "Push về A",
                    field: "a_push_status",
                    width: 125,
                    minWidth: 105,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: shared.createSelectHeaderFilter(A_PUSH_STATUS_OPTIONS),
                    headerFilterFunc: shared.caseInsensitiveFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        var raw = cell.getValue();
                        var normalized = String(raw == null ? "" : raw).trim().toUpperCase();
                        return renderStatusBadge(normalized === "SENDING" ? "DELIVERING_TO_A" : raw);
                    }
                },
                {
                    title: "Lượt Pull",
                    field: "a_pull_count",
                    width: 85,
                    minWidth: 72,
                    hozAlign: "right",
                    headerHozAlign: "center",
                    headerSort: true,
                    formatter: function (cell) {
                        var v = cell.getValue();
                        var num = v === undefined || v === null || v === "" ? 0 : v;
                        return '<span style="font-family:var(--font-mono);">' + esc(num) + "</span>";
                    }
                },
                {
                    title: "Mã ACK B",
                    field: "b_ack_ref",
                    width: 145,
                    minWidth: 105,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc ACK..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderMonoEllipsis(cell.getValue(), false);
                    }
                },
                {
                    title: "Mã tham chiếu",
                    field: "external_ref",
                    width: 130,
                    minWidth: 100,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc tham chiếu..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderMonoEllipsis(cell.getValue(), false);
                    }
                },
                {
                    title: "Thời điểm nhận",
                    field: "created_at",
                    width: 145,
                    minWidth: 120,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Thời gian..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        var v = cell.getValue();
                        if (!v) return '<span class="tab-cell-muted">—</span>';
                        return '<span class="tab-cell-muted" style="font-family:var(--font-mono);">' + esc(v) + "</span>";
                    }
                }
            ];
        },

        _syncBaseColumnDefs: function () {
            var coreList = Array.isArray(this.coreColumnDefs) ? this.coreColumnDefs : [];
            this.baseColumnDefs = window.ReconTabulatorDFF
                ? window.ReconTabulatorDFF.buildVisibleColumnDefs(
                    this.dffPrefix,
                    coreList,
                    this.pickerBaseCols,
                    this.allExtCols,
                    {
                        filterFn: this._headerFilterFn,
                        hasDff: false
                    }
                )
                : coreList.slice();
        },

        syncPickerColumnsBeforeApply: function () {
            this._syncBaseColumnDefs();
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.mountColumnPicker(this, MSG_PREFIX, this.pickerBaseCols, []);
            }
        },

        rebuildColumns: function () {
            if (!this.table) return;
            this._syncBaseColumnDefs();
            var currentLayout = this.getCurrentColumnLayout() || this._getBaseDefaultLayout();
            this.applyLayoutDirectly(mergeMsgLayout(this, currentLayout));
        },

        rebuildExtColumns: function () {
            this.rebuildColumns();
        },

        closeFloatingMenu: function () {
            var shared = getShared();
            if (shared) shared.closeFloatingMenu(MSG_MENU_ID);
        },

        triggerRowAction: function (action, rowId) {
            var shared = getShared();
            if (shared) shared.triggerRowAction(MSG_TRIGGER_ID, MSG_MENU_ID, action, rowId);
        },

        openFloatingMenu: function (btnEl, rowId) {
            var shared = getShared();
            if (!shared) return;
            var self = this;
            var items = [
                {
                    action: "select_row",
                    label: "Xem Workflow",
                    icon: SVG_EYE
                }
            ];
            if (this.canOperate) {
                items.push({ divider: true });
                items.push({
                    action: "replay_b",
                    label: "Gửi lại sang B",
                    icon: SVG_REPLAY_B
                });
                items.push({
                    action: "replay_a",
                    label: "Đẩy lại về A",
                    icon: SVG_REPLAY_A
                });
            }
            shared.openFloatingMenu(MSG_MENU_ID, btnEl, rowId, items, function (action, id) {
                if (action === "select_row") {
                    self.selectedId = id;
                    applySelectedRowHighlight(self.table, id);
                }
                self.triggerRowAction(action, id);
            });
        },

        getCurrentColumnLayout: function () {
            var shared = getShared();
            return shared ? shared.getCurrentColumnLayout(this.table) : null;
        },

        applyLayoutDirectly: function (layout) {
            var shared = getShared();
            if (!shared || !this.table || !layout || !this.baseColumnDefs) return;
            var self = this;
            try {
                var items = shared.normalizeLayoutItems(layout);
                if (!items.length) return;
                var reordered = shared.reconcileColumns(this.baseColumnDefs, items, {
                    growField: null,
                    canRestoreWidth: function (f) { return f !== "actions" && f !== "dff_open"; }
                });
                this._building = true;
                try {
                    this.table.setColumns(reordered);
                } finally {
                    this._building = false;
                }
                setTimeout(function () { safeRedraw(self); }, 50);
                setTimeout(function () { safeRedraw(self); }, 150);
            } catch (err) {
                console.warn("[messageRelayMessagesCtrl] Layout setColumns error:", err);
            }
        },

        resetToDefault: function () {
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.clearVisibilityOverrides(this.dffPrefix);
                window.ReconTabulatorDFF.mountColumnPicker(this, MSG_PREFIX, this.pickerBaseCols, []);
            }
            this._syncBaseColumnDefs();
            if (this.table && this.baseColumnDefs) {
                this.applyLayoutDirectly(this.getDefaultLayout());
                if (typeof this.showStatusNotification === "function") {
                    this.showStatusNotification("Đã khôi phục vị trí cột mặc định.");
                }
            }
        },

        resetDefault: function () {
            this.resetToDefault();
        },

        redraw: function () {
            safeRedraw(this);
        },

        _mountNow: function (attempt) {
            var shared = getShared();
            var container = document.getElementById(MSG_CONTAINER_ID);
            if (!container) {
                if ((attempt || 0) < 8) {
                    var selfRetry = this;
                    setTimeout(function () {
                        selfRetry._mountNow((attempt || 0) + 1);
                    }, 60);
                }
                return;
            }
            if (!shared || typeof Tabulator === "undefined") return;

            var payload = this._latestPayload || {};
            var rows = Array.isArray(payload.rows) ? payload.rows : [];
            var hasSelected = Object.prototype.hasOwnProperty.call(payload, "selected_id");
            var nextSelected = hasSelected ? payload.selected_id : this.selectedId;
            this.canOperate = Boolean(payload.can_operate);
            this.selectedId = nextSelected;

            if (this.table && this._container === container && container.isConnected) {
                if (!this._built) {
                    this._pendingPayload = payload;
                    return;
                }
                var selfUpd = this;
                if (window.ReconTabulatorDFF) {
                    var slot = document.getElementById(MSG_PREFIX + "-ext-cols-slot");
                    if (slot && !slot.firstChild) {
                        window.ReconTabulatorDFF.mountColumnPicker(this, MSG_PREFIX, this.pickerBaseCols, []);
                    }
                }
                try {
                    this.table.replaceData(rows).then(function () {
                        applySelectedRowHighlight(selfUpd.table, selfUpd.selectedId);
                        safeRedraw(selfUpd);
                    }).catch(function () {});
                } catch (_err) {
                    try {
                        this.table.setData(rows);
                        applySelectedRowHighlight(selfUpd.table, selfUpd.selectedId);
                    } catch (_err2) {}
                }
                return;
            }

            if (this.resizeObserver) {
                try { this.resizeObserver.disconnect(); } catch (_e1) {}
                this.resizeObserver = null;
            }
            if (this.table) {
                try { this.table.destroy(); } catch (_e2) {}
                this.table = null;
            }

            this._container = container;
            this._built = false;
            this._pendingPayload = null;
            container.innerHTML = "";
            this.closeFloatingMenu();
            shared.bindFloatingMenuDismiss(this, MSG_MENU_ID, "[data-mr-msg-menu-btn]");

            this.coreColumnDefs = this._buildCoreColumnDefs(shared);
            this._syncBaseColumnDefs();
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.mountColumnPicker(this, MSG_PREFIX, this.pickerBaseCols, []);
            }

            var self = this;
            if (!container._rh_mr_msg_bound) {
                container._rh_mr_msg_bound = true;
                container.addEventListener("click", function (e) {
                    var menuBtn = e.target && e.target.closest ? e.target.closest("[data-mr-msg-menu-btn]") : null;
                    if (menuBtn) {
                        e.stopPropagation();
                        var rawId = menuBtn.getAttribute("data-mr-msg-id");
                        var rec = findRowRecordById(self.table, rawId);
                        self.openFloatingMenu(menuBtn, rec.id);
                        return;
                    }
                    var actBtn = e.target && e.target.closest ? e.target.closest("[data-mr-msg-action]") : null;
                    if (actBtn) {
                        e.stopPropagation();
                        var act = actBtn.getAttribute("data-mr-msg-action");
                        var rawActId = actBtn.getAttribute("data-mr-msg-id");
                        var actRec = findRowRecordById(self.table, rawActId);
                        if (act === "select_row") {
                            self.selectedId = actRec.id;
                            applySelectedRowHighlight(self.table, actRec.id);
                        }
                        self.triggerRowAction(act, actRec.id);
                    }
                });
            }

            this.table = new Tabulator(container, {
                data: rows,
                columns: this.baseColumnDefs.slice(),
                height: "100%",
                layout: "fitData",
                movableColumns: true,
                resizableColumnFit: false,
                resizableColumnGuide: true,
                headerFilterLiveFilter: true,
                placeholder: "Chưa có message trung chuyển nào",
                pagination: true,
                paginationSize: 25,
                paginationSizeSelector: [15, 25, 50, 100],
                persistence: false,
                rowFormatter: function (row) {
                    var el = row.getElement();
                    if (!el) return;
                    el.classList.add("mr-clickable-row");
                    var d = row.getData() || {};
                    var hasSel = self.selectedId !== undefined && self.selectedId !== null && self.selectedId !== "";
                    if (hasSel && d.id !== undefined && d.id !== null && String(d.id) === String(self.selectedId)) {
                        el.classList.add("mr-row-selected");
                    } else {
                        el.classList.remove("mr-row-selected");
                    }
                }
            });

            this.table.on("rowClick", function (e, row) {
                if (e && e.target && e.target.closest && e.target.closest("[data-mr-msg-action], [data-mr-msg-menu-btn]")) {
                    return;
                }
                var d = row ? row.getData() : null;
                if (d && d.id !== undefined && d.id !== null) {
                    self.selectedId = d.id;
                    applySelectedRowHighlight(self.table, d.id);
                    shared.triggerRowAction(MSG_TRIGGER_ID, MSG_MENU_ID, "select_row", d.id);
                }
            });

            this.table.on("tableBuilt", function () {
                self._built = true;
                try {
                    if (typeof self.getViews === "function") {
                        var views = self.getViews();
                        var targetView = self.activeViewId
                            ? views.find(function (v) { return v.id === self.activeViewId; })
                            : null;
                        if (!targetView) {
                            targetView = views.find(function (v) { return v.isDefault; }) || views[0];
                        }
                        if (targetView && targetView.layout) {
                            self.activeViewId = targetView.id;
                            self.applyLayoutDirectly(mergeMsgLayout(self, targetView.layout));
                        }
                    }
                    if (window.ReconTabulatorDFF) {
                        window.ReconTabulatorDFF.mountColumnPicker(self, MSG_PREFIX, self.pickerBaseCols, []);
                    }
                    if (typeof self.refreshToolbarUI === "function") {
                        self.refreshToolbarUI(self.activeViewId);
                    }
                    if (self._pendingPayload) {
                        var latest = self._pendingPayload;
                        self._pendingPayload = null;
                        self.canOperate = Boolean(latest.can_operate);
                        if (Object.prototype.hasOwnProperty.call(latest, "selected_id")) {
                            self.selectedId = latest.selected_id;
                        }
                        try {
                            self.table.replaceData(Array.isArray(latest.rows) ? latest.rows : []);
                        } catch (_e3) {}
                    }
                    applySelectedRowHighlight(self.table, self.selectedId);
                    var redrawFn = function () { safeRedraw(self); };
                    shared.bindResizeAndSidebarRedraw(self, container, "_rh_mr_msg_sb_bound", redrawFn);
                    setTimeout(redrawFn, 80);
                } catch (err) {
                    console.warn("[messageRelayMessagesCtrl] Lỗi tableBuilt:", err);
                }
            });

            shared.bindColumnMoveResizeNotify(this, MSG_MENU_ID);
        },

        mountOrUpdate: function (payload) {
            this._latestPayload = payload && typeof payload === "object" ? payload : { rows: [] };
            var self = this;
            ensureTabulatorReady(function () {
                self._mountNow(0);
            });
        }
    };

    Object.assign(messageRelayMessagesCtrl, msgSavedViewMixin);
    window.messageRelayMessagesCtrl = messageRelayMessagesCtrl;

    // -------------------------------------------------------------------------
    // 4. Controller 2: window.messageRelayRoutesCtrl (Tab 2 Routes Grid)
    // -------------------------------------------------------------------------
    var RT_CONTAINER_ID = "mr-rt-grid";
    var RT_TRIGGER_ID = "mr-rt-row-action-trigger";
    var RT_MENU_ID = "mr-rt-floating-menu";

    var messageRelayRoutesCtrl = {
        table: null,
        resizeObserver: null,
        canEdit: false,
        selectedId: null,
        _container: null,
        _docClickBound: false,
        _built: false,
        _latestPayload: null,
        _pendingPayload: null,

        closeFloatingMenu: function () {
            var shared = getShared();
            if (shared) shared.closeFloatingMenu(RT_MENU_ID);
        },

        triggerRowAction: function (action, rowId) {
            var shared = getShared();
            if (shared) shared.triggerRowAction(RT_TRIGGER_ID, RT_MENU_ID, action, rowId);
        },

        openFloatingMenu: function (btnEl, rowId, rowData) {
            var shared = getShared();
            if (!shared) return;
            var self = this;
            var isActive = Boolean(rowData && rowData.is_active);
            var items = [
                {
                    action: "select_route",
                    label: "Chỉnh sửa / Xem",
                    icon: SVG_EDIT
                }
            ];
            if (this.canEdit) {
                items.push({ divider: true });
                items.push({
                    action: "toggle_active",
                    label: isActive ? "Khóa tuyến" : "Bật tuyến",
                    tone: isActive ? "warn" : undefined,
                    icon: SVG_POWER
                });
                items.push({
                    action: "delete_route",
                    label: "Xóa tuyến",
                    tone: "danger",
                    icon: SVG_TRASH
                });
            }
            shared.openFloatingMenu(RT_MENU_ID, btnEl, rowId, items, function (action, id) {
                if (action === "select_route") {
                    self.selectedId = id;
                    applySelectedRowHighlight(self.table, id);
                }
                self.triggerRowAction(action, id);
            });
        },

        _buildColumns: function (shared) {
            var filterFn = function (ph) { return shared.createHeaderInputFilter(ph); };
            return [
                {
                    title: "Thao tác",
                    field: "actions",
                    width: 76,
                    minWidth: 72,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerSort: false,
                    resizable: false,
                    formatter: function (cell) {
                        var data = cell.getData() || {};
                        var id = data.id !== undefined && data.id !== null ? data.id : "";
                        var safeId = esc(id);
                        return (
                            '<div class="tab-actions-group">' +
                            '<button type="button" class="tab-icon-btn" data-mr-rt-action="select_route" data-mr-rt-id="' + safeId + '" ' +
                            'title="Chỉnh sửa / Xem" aria-label="Chỉnh sửa / Xem">' + SVG_EDIT + "</button>" +
                            '<button type="button" class="tab-icon-btn" data-mr-rt-menu-btn="1" data-mr-rt-id="' + safeId + '" ' +
                            'title="Thao tác tuyến" aria-label="Thao tác tuyến">' + SVG_MORE + "</button>" +
                            "</div>"
                        );
                    }
                },
                {
                    title: "Mã tuyến",
                    field: "code",
                    width: 155,
                    minWidth: 115,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc mã..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderMonoEllipsis(cell.getValue(), true);
                    }
                },
                {
                    title: "Tên tuyến",
                    field: "name",
                    width: 210,
                    minWidth: 145,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc tên..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        var v = cell.getValue();
                        if (!v) return '<span class="tab-cell-muted">—</span>';
                        return '<span class="tab-cell-name" title="' + esc(v) + '">' + esc(v) + "</span>";
                    }
                },
                {
                    title: "Trạng thái",
                    field: "is_active",
                    width: 120,
                    minWidth: 100,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: shared.createSelectHeaderFilter(ROUTE_ACTIVE_OPTIONS),
                    headerFilterFunc: boolFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return cell.getValue()
                            ? renderBadgeChip("Hoạt động", "ok")
                            : renderBadgeChip("Đang khóa", "off");
                    }
                },
                {
                    title: "Nhúng Callback",
                    field: "b_callback_embed_mode",
                    width: 140,
                    minWidth: 115,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Chế độ..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        var v = String(cell.getValue() || "").trim();
                        if (!v) return '<span class="tab-cell-muted">—</span>';
                        var tone = v.toUpperCase() === "NONE" ? "off" : "info";
                        return renderBadgeChip(v, tone, "font-family:var(--font-mono);");
                    }
                },
                {
                    title: "Push A",
                    field: "a_push_enabled",
                    width: 110,
                    minWidth: 95,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerSort: true,
                    formatter: function (cell) {
                        return cell.getValue()
                            ? renderBadgeChip("Bật Push", "ok")
                            : renderBadgeChip("Chỉ Pull", "off");
                    }
                },
                {
                    title: "Đích hệ thống B",
                    field: "b_target_url",
                    width: 260,
                    minWidth: 170,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc URL..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderMonoEllipsis(cell.getValue(), false);
                    }
                },
                {
                    title: "Cập nhật",
                    field: "updated_at",
                    width: 145,
                    minWidth: 120,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Ngày giờ..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        var v = cell.getValue();
                        if (!v) return '<span class="tab-cell-muted">—</span>';
                        return '<span class="tab-cell-muted" style="font-family:var(--font-mono);">' + esc(v) + "</span>";
                    }
                }
            ];
        },

        redraw: function () {
            safeRedraw(this);
        },

        _mountNow: function (attempt) {
            var shared = getShared();
            var container = document.getElementById(RT_CONTAINER_ID);
            if (!container) {
                if ((attempt || 0) < 8) {
                    var selfRetry = this;
                    setTimeout(function () {
                        selfRetry._mountNow((attempt || 0) + 1);
                    }, 60);
                }
                return;
            }
            if (!shared || typeof Tabulator === "undefined") return;

            var payload = this._latestPayload || {};
            var rows = Array.isArray(payload.rows) ? payload.rows : [];
            var hasSelected = Object.prototype.hasOwnProperty.call(payload, "selected_id");
            this.canEdit = Boolean(payload.can_edit);
            this.selectedId = hasSelected ? payload.selected_id : this.selectedId;

            if (this.table && this._container === container && container.isConnected) {
                if (!this._built) {
                    this._pendingPayload = payload;
                    return;
                }
                var selfUpd = this;
                try {
                    this.table.replaceData(rows).then(function () {
                        applySelectedRowHighlight(selfUpd.table, selfUpd.selectedId);
                        safeRedraw(selfUpd);
                    }).catch(function () {});
                } catch (_err) {
                    try {
                        this.table.setData(rows);
                        applySelectedRowHighlight(selfUpd.table, selfUpd.selectedId);
                    } catch (_err2) {}
                }
                return;
            }

            if (this.resizeObserver) {
                try { this.resizeObserver.disconnect(); } catch (_e1) {}
                this.resizeObserver = null;
            }
            if (this.table) {
                try { this.table.destroy(); } catch (_e2) {}
                this.table = null;
            }

            this._container = container;
            this._built = false;
            this._pendingPayload = null;
            container.innerHTML = "";
            this.closeFloatingMenu();
            shared.bindFloatingMenuDismiss(this, RT_MENU_ID, "[data-mr-rt-menu-btn]");

            var self = this;
            if (!container._rh_mr_rt_bound) {
                container._rh_mr_rt_bound = true;
                container.addEventListener("click", function (e) {
                    var menuBtn = e.target && e.target.closest ? e.target.closest("[data-mr-rt-menu-btn]") : null;
                    if (menuBtn) {
                        e.stopPropagation();
                        var rawId = menuBtn.getAttribute("data-mr-rt-id");
                        var rec = findRowRecordById(self.table, rawId);
                        self.openFloatingMenu(menuBtn, rec.id, rec.data);
                        return;
                    }
                    var actBtn = e.target && e.target.closest ? e.target.closest("[data-mr-rt-action]") : null;
                    if (actBtn) {
                        e.stopPropagation();
                        var act = actBtn.getAttribute("data-mr-rt-action");
                        var rawActId = actBtn.getAttribute("data-mr-rt-id");
                        var actRec = findRowRecordById(self.table, rawActId);
                        if (act === "select_route") {
                            self.selectedId = actRec.id;
                            applySelectedRowHighlight(self.table, actRec.id);
                        }
                        self.triggerRowAction(act, actRec.id);
                    }
                });
            }

            this.table = new Tabulator(container, {
                data: rows,
                columns: this._buildColumns(shared),
                height: "100%",
                layout: "fitDataStretch",
                movableColumns: true,
                resizableColumnFit: false,
                resizableColumnGuide: true,
                headerFilterLiveFilter: true,
                placeholder: "Chưa có tuyến trung chuyển nào",
                pagination: true,
                paginationSize: 20,
                paginationSizeSelector: [10, 20, 50, 100],
                persistence: false,
                rowFormatter: function (row) {
                    var el = row.getElement();
                    if (!el) return;
                    el.classList.add("mr-clickable-row");
                    var d = row.getData() || {};
                    var hasSel = self.selectedId !== undefined && self.selectedId !== null && self.selectedId !== "";
                    if (hasSel && d.id !== undefined && d.id !== null && String(d.id) === String(self.selectedId)) {
                        el.classList.add("mr-row-selected");
                    } else {
                        el.classList.remove("mr-row-selected");
                    }
                }
            });

            this.table.on("rowClick", function (e, row) {
                if (e && e.target && e.target.closest && e.target.closest("[data-mr-rt-action], [data-mr-rt-menu-btn]")) {
                    return;
                }
                var d = row ? row.getData() : null;
                if (d && d.id !== undefined && d.id !== null) {
                    self.selectedId = d.id;
                    applySelectedRowHighlight(self.table, d.id);
                    shared.triggerRowAction(RT_TRIGGER_ID, RT_MENU_ID, "select_route", d.id);
                }
            });

            this.table.on("tableBuilt", function () {
                self._built = true;
                if (self._pendingPayload) {
                    var latest = self._pendingPayload;
                    self._pendingPayload = null;
                    self.canEdit = Boolean(latest.can_edit);
                    if (Object.prototype.hasOwnProperty.call(latest, "selected_id")) {
                        self.selectedId = latest.selected_id;
                    }
                    try {
                        self.table.replaceData(Array.isArray(latest.rows) ? latest.rows : []);
                    } catch (_e3) {}
                }
                applySelectedRowHighlight(self.table, self.selectedId);
                var redrawFn = function () { safeRedraw(self); };
                shared.bindResizeAndSidebarRedraw(self, container, "_rh_mr_rt_sb_bound", redrawFn);
                setTimeout(redrawFn, 80);
            });
        },

        mountOrUpdate: function (payload) {
            this._latestPayload = payload && typeof payload === "object" ? payload : { rows: [] };
            var self = this;
            ensureTabulatorReady(function () {
                self._mountNow(0);
            });
        }
    };

    window.messageRelayRoutesCtrl = messageRelayRoutesCtrl;

    // -------------------------------------------------------------------------
    // 5. Controller 3: window.messageRelayHealthCtrl (Tab 3 Heartbeat Grid)
    // -------------------------------------------------------------------------
    var HLTH_CONTAINER_ID = "mr-hlth-grid";
    var HLTH_TRIGGER_ID = "mr-hlth-row-action-trigger";

    var messageRelayHealthCtrl = {
        table: null,
        resizeObserver: null,
        canOperate: false,
        _container: null,
        _built: false,
        _latestPayload: null,
        _pendingPayload: null,

        _buildColumns: function (shared) {
            var self = this;
            var filterFn = function (ph) { return shared.createHeaderInputFilter(ph); };
            return [
                {
                    title: "Tuyến",
                    field: "route_code",
                    width: 150,
                    minWidth: 110,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc tuyến..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderMonoEllipsis(cell.getValue(), true);
                    }
                },
                {
                    title: "Đầu cuối",
                    field: "target_side",
                    width: 115,
                    minWidth: 90,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Đầu cuối..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        var v = String(cell.getValue() || "").trim();
                        if (!v) return '<span class="tab-cell-muted">—</span>';
                        var upper = v.toUpperCase();
                        var tone = upper.indexOf("B") !== -1 ? "info" : (upper.indexOf("A") !== -1 ? "purple" : "off");
                        return renderBadgeChip(v, tone, "font-family:var(--font-mono);");
                    }
                },
                {
                    title: "Sức khỏe",
                    field: "health_status",
                    width: 120,
                    minWidth: 100,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: shared.createSelectHeaderFilter(HEALTH_STATUS_OPTIONS),
                    headerFilterFunc: shared.caseInsensitiveFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderStatusBadge(cell.getValue());
                    }
                },
                {
                    title: "Circuit Breaker",
                    field: "cb_state",
                    width: 135,
                    minWidth: 110,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: shared.createSelectHeaderFilter(CB_STATE_OPTIONS),
                    headerFilterFunc: shared.caseInsensitiveFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderStatusBadge(cell.getValue());
                    }
                },
                {
                    title: "HTTP",
                    field: "http_status",
                    width: 85,
                    minWidth: 72,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerSort: true,
                    formatter: function (cell) {
                        return renderHttpBadge(cell.getValue());
                    }
                },
                {
                    title: "Độ trễ",
                    field: "latency_ms",
                    width: 95,
                    minWidth: 80,
                    hozAlign: "right",
                    headerHozAlign: "center",
                    headerSort: true,
                    formatter: function (cell) {
                        var v = cell.getValue();
                        if (v === undefined || v === null || v === "") {
                            return '<span class="tab-cell-muted">—</span>';
                        }
                        return '<span style="font-family:var(--font-mono);">' + esc(v) + " ms</span>";
                    }
                },
                {
                    title: "Lỗi liên tiếp",
                    field: "consecutive_fails",
                    width: 110,
                    minWidth: 90,
                    hozAlign: "right",
                    headerHozAlign: "center",
                    headerSort: true,
                    formatter: function (cell) {
                        var v = cell.getValue();
                        var num = Number(v == null ? 0 : v);
                        if (!isNaN(num) && num > 0) {
                            return '<span style="font-family:var(--font-mono);font-weight:600;color:var(--crit);">' + esc(num) + "</span>";
                        }
                        return '<span style="font-family:var(--font-mono);">' + esc(v == null ? 0 : v) + "</span>";
                    }
                },
                {
                    title: "URL Heartbeat",
                    field: "health_url",
                    width: 260,
                    minWidth: 165,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc URL..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderMonoEllipsis(cell.getValue(), false);
                    }
                },
                {
                    title: "Kiểm tra lúc",
                    field: "checked_at",
                    width: 145,
                    minWidth: 120,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerSort: true,
                    formatter: function (cell) {
                        var v = cell.getValue();
                        if (!v) return '<span class="tab-cell-muted">—</span>';
                        return '<span class="tab-cell-muted" style="font-family:var(--font-mono);">' + esc(v) + "</span>";
                    }
                },
                {
                    title: "Thao tác",
                    field: "actions",
                    width: 105,
                    minWidth: 96,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerSort: false,
                    resizable: false,
                    formatter: function (cell) {
                        var data = cell.getData() || {};
                        var routeId = data.route_id !== undefined && data.route_id !== null ? data.route_id : "";
                        var side = data.target_side !== undefined && data.target_side !== null ? data.target_side : "";
                        var disabledAttr = self.canOperate ? "" : ' disabled title="Không đủ quyền"';
                        return (
                            '<button type="button" class="tab-btn-detail" data-mr-hlth-ping="1" ' +
                            'data-route-id="' + esc(routeId) + '" data-side="' + esc(side) + '"' + disabledAttr + ">" +
                            "Ping ngay</button>"
                        );
                    }
                }
            ];
        },

        redraw: function () {
            safeRedraw(this);
        },

        _mountNow: function (attempt) {
            var shared = getShared();
            var container = document.getElementById(HLTH_CONTAINER_ID);
            if (!container) {
                if ((attempt || 0) < 8) {
                    var selfRetry = this;
                    setTimeout(function () {
                        selfRetry._mountNow((attempt || 0) + 1);
                    }, 60);
                }
                return;
            }
            if (!shared || typeof Tabulator === "undefined") return;

            var payload = this._latestPayload || {};
            var rows = Array.isArray(payload.rows) ? payload.rows : [];
            this.canOperate = Boolean(payload.can_operate);

            if (this.table && this._container === container && container.isConnected) {
                if (!this._built) {
                    this._pendingPayload = payload;
                    return;
                }
                var selfUpd = this;
                try {
                    this.table.replaceData(rows).then(function () {
                        safeRedraw(selfUpd);
                    }).catch(function () {});
                } catch (_err) {
                    try {
                        this.table.setData(rows);
                    } catch (_err2) {}
                }
                return;
            }

            if (this.resizeObserver) {
                try { this.resizeObserver.disconnect(); } catch (_e1) {}
                this.resizeObserver = null;
            }
            if (this.table) {
                try { this.table.destroy(); } catch (_e2) {}
                this.table = null;
            }

            this._container = container;
            this._built = false;
            this._pendingPayload = null;
            container.innerHTML = "";

            var self = this;
            if (!container._rh_mr_hlth_bound) {
                container._rh_mr_hlth_bound = true;
                container.addEventListener("click", function (e) {
                    var btn = e.target && e.target.closest ? e.target.closest("[data-mr-hlth-ping]") : null;
                    if (!btn || btn.disabled || !self.canOperate) return;
                    e.stopPropagation();
                    var rawRouteId = btn.getAttribute("data-route-id") || "";
                    var side = btn.getAttribute("data-side") || "";
                    var parsedRouteId = /^\d+$/.test(rawRouteId) ? Number(rawRouteId) : rawRouteId;
                    shared.triggerRowAction(HLTH_TRIGGER_ID, null, "ping", {
                        route_id: parsedRouteId,
                        target_side: side
                    });
                });
            }

            this.table = new Tabulator(container, {
                data: rows,
                columns: this._buildColumns(shared),
                height: "100%",
                layout: "fitDataStretch",
                movableColumns: true,
                resizableColumnFit: false,
                resizableColumnGuide: true,
                headerFilterLiveFilter: true,
                placeholder: "Chưa có dữ liệu giám sát Heartbeat",
                pagination: true,
                paginationSize: 20,
                paginationSizeSelector: [10, 20, 50, 100],
                persistence: false
            });

            this.table.on("tableBuilt", function () {
                self._built = true;
                if (self._pendingPayload) {
                    var latest = self._pendingPayload;
                    self._pendingPayload = null;
                    self.canOperate = Boolean(latest.can_operate);
                    try {
                        self.table.replaceData(Array.isArray(latest.rows) ? latest.rows : []);
                    } catch (_e3) {}
                }
                var redrawFn = function () { safeRedraw(self); };
                shared.bindResizeAndSidebarRedraw(self, container, "_rh_mr_hlth_sb_bound", redrawFn);
                setTimeout(redrawFn, 80);
            });
        },

        mountOrUpdate: function (payload) {
            this._latestPayload = payload && typeof payload === "object" ? payload : { rows: [] };
            var self = this;
            ensureTabulatorReady(function () {
                self._mountNow(0);
            });
        }
    };

    window.messageRelayHealthCtrl = messageRelayHealthCtrl;
})();
