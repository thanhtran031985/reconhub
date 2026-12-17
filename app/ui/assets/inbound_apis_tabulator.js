/**
 * ReconHub - Tabulator Controllers cho Inbound Data API Studio (/inbound-apis — Task 1016)
 *
 * Exports:
 * - window.reconInboundCopyText(text)
 * - window.inboundApiListCtrl        (Tab 1: API List Grid + Saved Views + Ẩn/hiện cột + 3-dot Menu)
 * - window.inboundApiLogsCtrl        (Tab 3: Logs & Queue Grid)
 * - window.reconInboundRedrawActive(tabValue)
 */

(function () {
    "use strict";

    var S = window.ReconTabulatorShared;

    // -------------------------------------------------------------------------
    // 1. Clipboard helper (HTTPS Clipboard API + execCommand textarea fallback)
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

    window.reconInboundCopyText = function (text) {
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
    // 2. Shared XSS-safe helpers, SVG icons & semantic badge renderers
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
                console.error("[inboundApisTabulator] Không tải được Tabulator:", err);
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
                    el.classList.add("ia-row-selected");
                } else {
                    el.classList.remove("ia-row-selected");
                }
            });
        } catch (_err) {}
    }

    var SVG_MORE =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" ' +
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<circle cx="12" cy="12" r="1"/><circle cx="12" cy="5" r="1"/><circle cx="12" cy="19" r="1"/></svg>';

    var SVG_EDIT =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" ' +
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="M12 20h9"/>' +
        '<path d="M16.376 3.622a1 1 0 0 1 3.002 3.002L7.368 18.635a2 2 0 0 1-.855.506l-2.872.838a.5.5 0 0 1-.62-.62l.838-2.872a2 2 0 0 1 .506-.854z"/></svg>';

    var SVG_POWER =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" ' +
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.77.04"/></svg>';

    var SVG_COPY =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" ' +
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<rect width="14" height="14" x="8" y="8" rx="2" ry="2"/>' +
        '<path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>';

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

    var AUTH_TYPE_META = {
        HMAC_SHA256: { label: "HMAC-SHA256", tone: "info" },
        BEARER_TOKEN: { label: "Bearer Token", tone: "info" },
        API_KEY: { label: "API Key", tone: "warn" },
        OAUTH2_CLIENT_CREDENTIALS: { label: "OAuth2 Client", tone: "purple" }
    };

    var LOG_STATUS_META = {
        ACCEPTED: { label: "Đã tiếp nhận", tone: "info" },
        PROCESSING: { label: "Đang xử lý", tone: "info" },
        VALIDATED: { label: "Đã kiểm tra", tone: "purple" },
        APPLIED: { label: "Đã ghi dữ liệu", tone: "ok" },
        VALIDATION_FAILED: { label: "Lỗi dữ liệu (422)", tone: "warn" },
        FAILED: { label: "Thất bại", tone: "crit" },
        DLQ: { label: "Hàng đợi lỗi (DLQ)", tone: "crit" }
    };

    var AUTH_TYPE_OPTIONS = [
        { value: "HMAC_SHA256", label: "HMAC-SHA256" },
        { value: "BEARER_TOKEN", label: "Bearer Token" },
        { value: "API_KEY", label: "API Key" },
        { value: "OAUTH2_CLIENT_CREDENTIALS", label: "OAuth2 Client" }
    ];

    var EXEC_MODE_OPTIONS = [
        { value: "SYNC", label: "SYNC" },
        { value: "ASYNC", label: "ASYNC" }
    ];

    var API_ACTIVE_OPTIONS = [
        { value: "true", label: "Đang bật" },
        { value: "false", label: "Tạm ngưng" }
    ];

    var METHOD_OPTIONS = [
        { value: "POST", label: "POST" },
        { value: "PUT", label: "PUT" },
        { value: "DELETE", label: "DELETE" }
    ];

    var LOG_STATUS_OPTIONS = [
        { value: "ACCEPTED", label: "Đã tiếp nhận" },
        { value: "PROCESSING", label: "Đang xử lý" },
        { value: "VALIDATED", label: "Đã kiểm tra" },
        { value: "APPLIED", label: "Đã ghi dữ liệu" },
        { value: "VALIDATION_FAILED", label: "Lỗi dữ liệu (422)" },
        { value: "FAILED", label: "Thất bại" },
        { value: "DLQ", label: "Hàng đợi lỗi (DLQ)" }
    ];

    function renderBadgeChip(label, tone, extraStyle) {
        var tk = TONE_TOKENS[tone] || TONE_TOKENS.off;
        var extra = extraStyle ? String(extraStyle) : "";
        return (
            '<span class="ia-status-chip" style="display:inline-flex;align-items:center;gap:5px;' +
            "padding:2px 8px;border-radius:var(--radius-pill,999px);" +
            "font-size:var(--type-chip-size,11px);font-weight:var(--type-chip-weight,600);line-height:1.35;" +
            "white-space:nowrap;color:" + tk.fg + ";background:" + tk.bg + ";" +
            "border:1px solid color-mix(in srgb, " + tk.fg + " 24%, transparent);" + extra + '">' +
            '<span style="width:6px;height:6px;border-radius:50%;background:' + tk.fg + ';flex:0 0 auto;"></span>' +
            "<span>" + esc(label) + "</span></span>"
        );
    }

    function renderLogStatusBadge(rawStatus) {
        if (rawStatus === undefined || rawStatus === null || String(rawStatus).trim() === "") {
            return '<span class="tab-cell-muted">—</span>';
        }
        var key = String(rawStatus).trim().toUpperCase();
        var meta = LOG_STATUS_META[key];
        if (meta) {
            return renderBadgeChip(meta.label, meta.tone);
        }
        return renderBadgeChip(String(rawStatus).trim(), "off");
    }

    function renderAuthBadge(rawAuth) {
        if (rawAuth === undefined || rawAuth === null || String(rawAuth).trim() === "") {
            return '<span class="tab-cell-muted">—</span>';
        }
        var key = String(rawAuth).trim().toUpperCase();
        var meta = AUTH_TYPE_META[key];
        if (meta) {
            return renderBadgeChip(meta.label, meta.tone);
        }
        return renderBadgeChip(String(rawAuth).trim(), "off");
    }

    function renderExecModeBadge(rawMode) {
        var mode = String(rawMode || "").trim().toUpperCase();
        if (!mode) return '<span class="tab-cell-muted">—</span>';
        var tone = mode === "ASYNC" ? "purple" : "info";
        return renderBadgeChip(mode, tone, "font-family:var(--font-mono);");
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
    // 3. Controller 1: window.inboundApiListCtrl (Tab 1 Left Master Grid)
    // -------------------------------------------------------------------------
    var API_PREFIX = "ia-api";
    var API_CONTAINER_ID = "ia-api-grid-host";
    var API_TRIGGER_ID = "ia-api-row-action-trigger";
    var API_MENU_ID = "ia-api-floating-menu";
    var API_STORAGE_KEY = "reconhub_saved_views_ia_api_v1";

    function mergeApiLayout(instance, rawLayout) {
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

    var apiSavedViewMixin = (S && typeof S.createSavedViewMethods === "function")
        ? S.createSavedViewMethods({
            selectId: "ia-api-view-select",
            notifyId: "ia-api-grid-notification",
            fallbackViewName: "View cá nhân",
            getInitialDefaultLayout: function (instance) {
                return instance._getBaseDefaultLayout();
            },
            prepareViewLayout: mergeApiLayout
        })
        : {};

    var inboundApiListCtrl = {
        table: null,
        storageKey: API_STORAGE_KEY,
        dffPrefix: API_PREFIX,
        colPickerPrefix: API_PREFIX,
        pickerBaseCols: [
            { field: "code", label: "Mã API", width: 165, locked: true },
            { field: "name", label: "Tên API", width: 205 },
            { field: "auth_type", label: "Xác thực", width: 145 },
            { field: "execution_mode", label: "Chế độ", width: 110 },
            { field: "is_active", label: "Trạng thái", width: 120 },
            { field: "targets_count", label: "Số bảng đích", width: 105 },
            { field: "updated_at", label: "Cập nhật", width: 145 }
        ],
        allExtCols: [],
        hasDff: false,
        coreColumnDefs: null,
        baseColumnDefs: null,
        activeViewId: null,
        resizeObserver: null,
        canEdit: false,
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
            return mergeApiLayout(this, this._getBaseDefaultLayout());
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
                    frozen: true,
                    formatter: function (cell) {
                        var data = cell.getData() || {};
                        var id = data.id !== undefined && data.id !== null ? data.id : "";
                        var safeId = esc(id);
                        return (
                            '<div class="tab-actions-group">' +
                            '<button type="button" class="tab-icon-btn" data-ia-api-menu-btn="1" data-ia-api-id="' + safeId + '" ' +
                            'title="Thao tác API" aria-label="Thao tác API">' + SVG_MORE + "</button>" +
                            "</div>"
                        );
                    }
                },
                {
                    title: "Mã API",
                    field: "code",
                    width: 165,
                    minWidth: 120,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc mã..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderMonoEllipsis(cell.getValue(), true);
                    }
                },
                {
                    title: "Tên API",
                    field: "name",
                    width: 205,
                    minWidth: 140,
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
                    title: "Xác thực",
                    field: "auth_type",
                    width: 145,
                    minWidth: 115,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: shared.createSelectHeaderFilter(AUTH_TYPE_OPTIONS),
                    headerFilterFunc: shared.caseInsensitiveFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderAuthBadge(cell.getValue());
                    }
                },
                {
                    title: "Chế độ",
                    field: "execution_mode",
                    width: 110,
                    minWidth: 92,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: shared.createSelectHeaderFilter(EXEC_MODE_OPTIONS),
                    headerFilterFunc: shared.caseInsensitiveFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderExecModeBadge(cell.getValue());
                    }
                },
                {
                    title: "Trạng thái",
                    field: "is_active",
                    width: 120,
                    minWidth: 100,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: shared.createSelectHeaderFilter(API_ACTIVE_OPTIONS),
                    headerFilterFunc: boolFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return cell.getValue()
                            ? renderBadgeChip("Đang bật", "ok")
                            : renderBadgeChip("Tạm ngưng", "off");
                    }
                },
                {
                    title: "Số bảng đích",
                    field: "targets_count",
                    width: 105,
                    minWidth: 85,
                    hozAlign: "right",
                    headerHozAlign: "center",
                    headerSort: true,
                    formatter: function (cell) {
                        var data = cell.getData() || {};
                        var raw = cell.getValue();
                        var val = (raw !== undefined && raw !== null && raw !== "")
                            ? raw
                            : (data.target_count !== undefined && data.target_count !== null ? data.target_count : 0);
                        return '<span style="font-family:var(--font-mono);">' + esc(val) + "</span>";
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
                window.ReconTabulatorDFF.mountColumnPicker(this, API_PREFIX, this.pickerBaseCols, []);
            }
        },

        rebuildColumns: function () {
            if (!this.table) return;
            this._syncBaseColumnDefs();
            var currentLayout = this.getCurrentColumnLayout() || this._getBaseDefaultLayout();
            this.applyLayoutDirectly(mergeApiLayout(this, currentLayout));
        },

        rebuildExtColumns: function () {
            this.rebuildColumns();
        },

        closeFloatingMenu: function () {
            var shared = getShared();
            if (shared) shared.closeFloatingMenu(API_MENU_ID);
        },

        triggerRowAction: function (action, rowId) {
            var shared = getShared();
            if (shared) shared.triggerRowAction(API_TRIGGER_ID, API_MENU_ID, action, rowId);
        },

        openFloatingMenu: function (btnEl, rowId, rowData) {
            var shared = getShared();
            if (!shared) return;
            var self = this;
            var isActive = Boolean(rowData && rowData.is_active);
            var canEdit = Boolean(this.canEdit);
            var disabledMap = {
                toggle: !canEdit,
                duplicate: !canEdit,
                "delete": !canEdit || isActive
            };
            var disabledTitles = {
                toggle: "Chỉ Quản trị viên hoặc Chủ mẫu mới được bật/tạm ngưng API",
                duplicate: "Chỉ Quản trị viên hoặc Chủ mẫu mới được nhân bản API",
                "delete": !canEdit
                    ? "Chỉ Quản trị viên hoặc Chủ mẫu mới được xóa API"
                    : "Tạm ngưng API trước khi xóa"
            };

            var items = [
                {
                    action: "edit",
                    label: "Xem / Sửa",
                    icon: SVG_EDIT
                },
                {
                    action: "toggle",
                    label: isActive ? "Tạm ngưng" : "Bật API",
                    tone: isActive ? "warn" : undefined,
                    icon: SVG_POWER
                },
                {
                    action: "duplicate",
                    label: "Nhân bản",
                    icon: SVG_COPY
                },
                { divider: true },
                {
                    action: "delete",
                    label: "Xóa API",
                    tone: "danger",
                    icon: SVG_TRASH
                }
            ];

            shared.openFloatingMenu(API_MENU_ID, btnEl, rowId, items, function (action, id) {
                if (disabledMap[action]) {
                    return;
                }
                if (action === "edit") {
                    self.selectedId = id;
                    applySelectedRowHighlight(self.table, id);
                }
                self.triggerRowAction(action, id);
            });

            var menuEl = document.getElementById(API_MENU_ID);
            if (menuEl) {
                var btns = menuEl.querySelectorAll("button.tab-floating-menu-item");
                var actionItems = items.filter(function (it) { return it && !it.divider; });
                for (var i = 0; i < btns.length && i < actionItems.length; i++) {
                    var actKey = actionItems[i].action;
                    btns[i].setAttribute("data-ia-menu-action", actKey);
                    if (disabledMap[actKey]) {
                        btns[i].disabled = true;
                        btns[i].setAttribute("aria-disabled", "true");
                        if (disabledTitles[actKey]) {
                            btns[i].setAttribute("title", disabledTitles[actKey]);
                        }
                    }
                }
            }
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
                console.warn("[inboundApiListCtrl] Layout setColumns error:", err);
            }
        },

        resetToDefault: function () {
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.clearVisibilityOverrides(this.dffPrefix);
                window.ReconTabulatorDFF.mountColumnPicker(this, API_PREFIX, this.pickerBaseCols, []);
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
            var container = document.getElementById(API_CONTAINER_ID);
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
                if (window.ReconTabulatorDFF) {
                    var slot = document.getElementById(API_PREFIX + "-ext-cols-slot");
                    if (slot && !slot.firstChild) {
                        window.ReconTabulatorDFF.mountColumnPicker(this, API_PREFIX, this.pickerBaseCols, []);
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
            shared.bindFloatingMenuDismiss(this, API_MENU_ID, "[data-ia-api-menu-btn]");

            this.coreColumnDefs = this._buildCoreColumnDefs(shared);
            this._syncBaseColumnDefs();
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.mountColumnPicker(this, API_PREFIX, this.pickerBaseCols, []);
            }

            var self = this;
            if (!container._rh_ia_api_bound) {
                container._rh_ia_api_bound = true;
                container.addEventListener("click", function (e) {
                    var menuBtn = e.target && e.target.closest ? e.target.closest("[data-ia-api-menu-btn]") : null;
                    if (menuBtn) {
                        e.stopPropagation();
                        var rawId = menuBtn.getAttribute("data-ia-api-id");
                        var rec = findRowRecordById(self.table, rawId);
                        self.openFloatingMenu(menuBtn, rec.id, rec.data);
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
                placeholder: "Chưa có Inbound API nào",
                pagination: true,
                paginationSize: 20,
                paginationSizeSelector: [10, 20, 50, 100],
                persistence: false,
                rowFormatter: function (row) {
                    var el = row.getElement();
                    if (!el) return;
                    el.classList.add("ia-clickable-row");
                    var d = row.getData() || {};
                    var hasSel = self.selectedId !== undefined && self.selectedId !== null && self.selectedId !== "";
                    if (hasSel && d.id !== undefined && d.id !== null && String(d.id) === String(self.selectedId)) {
                        el.classList.add("ia-row-selected");
                    } else {
                        el.classList.remove("ia-row-selected");
                    }
                }
            });

            this.table.on("rowClick", function (e, row) {
                if (e && e.target && e.target.closest && e.target.closest("[data-ia-api-menu-btn]")) {
                    return;
                }
                var d = row ? row.getData() : null;
                if (d && d.id !== undefined && d.id !== null) {
                    self.selectedId = d.id;
                    applySelectedRowHighlight(self.table, d.id);
                    shared.triggerRowAction(API_TRIGGER_ID, API_MENU_ID, "select", d.id);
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
                            self.applyLayoutDirectly(mergeApiLayout(self, targetView.layout));
                        }
                    }
                    if (window.ReconTabulatorDFF) {
                        window.ReconTabulatorDFF.mountColumnPicker(self, API_PREFIX, self.pickerBaseCols, []);
                    }
                    if (typeof self.refreshToolbarUI === "function") {
                        self.refreshToolbarUI(self.activeViewId);
                    }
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
                    shared.bindResizeAndSidebarRedraw(self, container, "_rh_ia_api_sb_bound", redrawFn);
                    setTimeout(redrawFn, 80);
                } catch (err) {
                    console.warn("[inboundApiListCtrl] Lỗi tableBuilt:", err);
                }
            });

            shared.bindColumnMoveResizeNotify(this, API_MENU_ID);
        },

        mountOrUpdate: function (payload) {
            this._latestPayload = payload && typeof payload === "object" ? payload : { rows: [] };
            var self = this;
            ensureTabulatorReady(function () {
                self._mountNow(0);
            });
        }
    };

    Object.assign(inboundApiListCtrl, apiSavedViewMixin);
    window.inboundApiListCtrl = inboundApiListCtrl;

    // -------------------------------------------------------------------------
    // 4. Controller 2: window.inboundApiLogsCtrl (Tab 3 Left Master Grid)
    // -------------------------------------------------------------------------
    var LOGS_CONTAINER_ID = "ia-logs-grid-host";
    var LOGS_TRIGGER_ID = "ia-log-row-action-trigger";
    var LOGS_MENU_ID = "ia-logs-floating-menu";

    var inboundApiLogsCtrl = {
        table: null,
        resizeObserver: null,
        selectedId: null,
        _container: null,
        _built: false,
        _latestPayload: null,
        _pendingPayload: null,

        _buildColumns: function (shared) {
            var filterFn = function (ph) { return shared.createHeaderInputFilter(ph); };
            return [
                {
                    title: "#",
                    field: "id",
                    width: 72,
                    minWidth: 60,
                    hozAlign: "right",
                    headerHozAlign: "center",
                    headerSort: true,
                    formatter: function (cell) {
                        var v = cell.getValue();
                        if (v === undefined || v === null || v === "") return '<span class="tab-cell-muted">—</span>';
                        return '<span class="tab-cell-code" style="font-family:var(--font-mono);">' + esc(v) + "</span>";
                    }
                },
                {
                    title: "Mã API",
                    field: "api_code",
                    width: 150,
                    minWidth: 110,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc API..."),
                    headerFilterFunc: substringFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderMonoEllipsis(cell.getValue(), true);
                    }
                },
                {
                    title: "Method",
                    field: "http_method",
                    width: 88,
                    minWidth: 76,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: shared.createSelectHeaderFilter(METHOD_OPTIONS),
                    headerFilterFunc: shared.caseInsensitiveFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        var m = String(cell.getValue() || "").trim().toUpperCase();
                        if (!m) return '<span class="tab-cell-muted">—</span>';
                        var tone = m === "DELETE" ? "crit" : (m === "PUT" ? "warn" : "info");
                        return renderBadgeChip(m, tone, "font-family:var(--font-mono);");
                    }
                },
                {
                    title: "Chế độ",
                    field: "execution_mode",
                    width: 102,
                    minWidth: 88,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: shared.createSelectHeaderFilter(EXEC_MODE_OPTIONS),
                    headerFilterFunc: shared.caseInsensitiveFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderExecModeBadge(cell.getValue());
                    }
                },
                {
                    title: "Trạng thái",
                    field: "status",
                    width: 148,
                    minWidth: 120,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: shared.createSelectHeaderFilter(LOG_STATUS_OPTIONS),
                    headerFilterFunc: shared.caseInsensitiveFilterFunc,
                    headerSort: true,
                    formatter: function (cell) {
                        return renderLogStatusBadge(cell.getValue());
                    }
                },
                {
                    title: "HTTP",
                    field: "http_status",
                    width: 82,
                    minWidth: 70,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerSort: true,
                    formatter: function (cell) {
                        return renderHttpBadge(cell.getValue());
                    }
                },
                {
                    title: "+I / ~U / -D",
                    field: "rows_summary",
                    width: 125,
                    minWidth: 105,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerSort: false,
                    formatter: function (cell) {
                        var raw = cell.getValue();
                        if (raw !== undefined && raw !== null && String(raw).trim() !== "") {
                            return '<span style="font-family:var(--font-mono);">' + esc(raw) + "</span>";
                        }
                        var d = cell.getData() || {};
                        var ins = Number(d.rows_inserted || 0);
                        var upd = Number(d.rows_updated || 0);
                        var del = Number(d.rows_deleted || 0);
                        return (
                            '<span style="font-family:var(--font-mono);">' +
                            "+" + esc(ins) + " / ~" + esc(upd) + " / -" + esc(del) +
                            "</span>"
                        );
                    }
                },
                {
                    title: "Thử lại",
                    field: "retry_count",
                    width: 82,
                    minWidth: 70,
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
                    title: "Thời điểm nhận",
                    field: "received_at",
                    width: 150,
                    minWidth: 125,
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
            var container = document.getElementById(LOGS_CONTAINER_ID);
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

            var self = this;
            this.table = new Tabulator(container, {
                data: rows,
                columns: this._buildColumns(shared),
                height: "100%",
                layout: "fitDataStretch",
                movableColumns: true,
                resizableColumnFit: false,
                resizableColumnGuide: true,
                headerFilterLiveFilter: true,
                placeholder: "Chưa có nhật ký tiếp nhận Inbound API nào",
                pagination: true,
                paginationSize: 25,
                paginationSizeSelector: [15, 25, 50, 100],
                persistence: false,
                rowFormatter: function (row) {
                    var el = row.getElement();
                    if (!el) return;
                    el.classList.add("ia-clickable-row");
                    var d = row.getData() || {};
                    var hasSel = self.selectedId !== undefined && self.selectedId !== null && self.selectedId !== "";
                    if (hasSel && d.id !== undefined && d.id !== null && String(d.id) === String(self.selectedId)) {
                        el.classList.add("ia-row-selected");
                    } else {
                        el.classList.remove("ia-row-selected");
                    }
                }
            });

            this.table.on("rowClick", function (_e, row) {
                var d = row ? row.getData() : null;
                if (d && d.id !== undefined && d.id !== null) {
                    self.selectedId = d.id;
                    applySelectedRowHighlight(self.table, d.id);
                    shared.triggerRowAction(LOGS_TRIGGER_ID, LOGS_MENU_ID, "select", d.id);
                }
            });

            this.table.on("tableBuilt", function () {
                self._built = true;
                if (self._pendingPayload) {
                    var latest = self._pendingPayload;
                    self._pendingPayload = null;
                    if (Object.prototype.hasOwnProperty.call(latest, "selected_id")) {
                        self.selectedId = latest.selected_id;
                    }
                    try {
                        self.table.replaceData(Array.isArray(latest.rows) ? latest.rows : []);
                    } catch (_e3) {}
                }
                applySelectedRowHighlight(self.table, self.selectedId);
                var redrawFn = function () { safeRedraw(self); };
                shared.bindResizeAndSidebarRedraw(self, container, "_rh_ia_logs_sb_bound", redrawFn);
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

    window.inboundApiLogsCtrl = inboundApiLogsCtrl;

    // -------------------------------------------------------------------------
    // 5. Tab switch redraw helper
    // -------------------------------------------------------------------------
    window.reconInboundRedrawActive = function () {
        var doRedraw = function () {
            safeRedraw(window.inboundApiListCtrl);
            safeRedraw(window.inboundApiLogsCtrl);
        };
        doRedraw();
        setTimeout(doRedraw, 60);
        setTimeout(doRedraw, 180);
    };
})();
