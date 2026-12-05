/**
 * ReconHub - Tabulator Controller cho Màn hình Lịch sử báo cáo (/report-runs)
 * Đồng bộ 100% sang Interactive Grid (Tabulator) + Saved Views + Ẩn/hiện cột (Task 119).
 */

(function() {
    var S = window.ReconTabulatorShared;
    var MENU_ID = "rruns-floating-action-menu";
    var STATUS_OPTIONS = [
        { value: "Đang chờ", label: "Đang chờ" },
        { value: "Đang chạy", label: "Đang chạy" },
        { value: "Hoàn tất", label: "Hoàn tất" },
        { value: "Lỗi", label: "Lỗi" },
        { value: "Đã hủy", label: "Đã hủy" }
    ];

    function mergeRunsLayout(instance, rawLayout) {
        var baseLayout = (Array.isArray(rawLayout) && rawLayout.length > 0)
            ? rawLayout
            : instance._getBaseDefaultLayout();
        if (window.ReconTabulatorDFF) {
            return window.ReconTabulatorDFF.mergeControllerLayout(
                instance.colPickerPrefix,
                baseLayout,
                instance.pickerBaseCols,
                [],
                { actionsPosition: "left", actionsWidth: 115, hasDff: false }
            );
        }
        return baseLayout;
    }

    var savedViewMixin = S.createSavedViewMethods({
        selectId: "rruns-view-select",
        notifyId: "rruns-grid-notification",
        fallbackViewName: "View cá nhân",
        getInitialDefaultLayout: function(instance) {
            return instance._getBaseDefaultLayout();
        },
        prepareViewLayout: mergeRunsLayout
    });

    var ctrl = {
        table: null,
        storageKey: "reconhub_report_runs_views",
        colPickerPrefix: "rruns",
        pickerBaseCols: [],
        coreColumnDefs: null,
        baseColumnDefs: null,
        activeViewId: null,
        resizeObserver: null,
        canDelete: false,
        _container: null,
        _docClickBound: false,

        escapeHtml: function(str) {
            return S.escapeHtml(str);
        },

        _getBaseDefaultLayout: function() {
            return [
                { field: "actions", width: 115 },
                { field: "run", width: 80 },
                { field: "report", width: null },
                { field: "category", width: 105 },
                { field: "runner", width: 105 },
                { field: "rows", width: 85 },
                { field: "status", width: 120 },
                { field: "started", width: 145 },
                { field: "finished", width: 145 },
                { field: "duration", width: 85 },
                { field: "file", width: 120 },
                { field: "params", width: 200 }
            ];
        },

        getDefaultLayout: function() {
            return mergeRunsLayout(this, this._getBaseDefaultLayout());
        },

        _syncBaseColumnDefs: function() {
            var coreList = Array.isArray(this.coreColumnDefs) ? this.coreColumnDefs : [];
            this.baseColumnDefs = window.ReconTabulatorDFF
                ? window.ReconTabulatorDFF.buildVisibleColumnDefs(
                    this.colPickerPrefix,
                    coreList,
                    this.pickerBaseCols,
                    [],
                    { hasDff: false }
                )
                : coreList.slice();
        },

        syncPickerColumnsBeforeApply: function() {
            this._syncBaseColumnDefs();
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.mountColumnPicker(this, this.colPickerPrefix, this.pickerBaseCols, []);
            }
        },

        rebuildColumns: function() {
            if (!this.table) return;
            this._syncBaseColumnDefs();
            var currentLayout = this.getCurrentColumnLayout() || this._getBaseDefaultLayout();
            this.applyLayoutDirectly(mergeRunsLayout(this, currentLayout));
        },

        closeFloatingMenu: function() {
            S.closeFloatingMenu(MENU_ID);
        },

        triggerRowAction: function(action, rowId) {
            S.triggerRowAction("rruns-row-action-trigger", MENU_ID, action, rowId);
        },

        openFloatingMenu: function(btnEl, rowId, rowData) {
            var self = this;
            var data = rowData || {};
            var exp = data._export || null;
            var expSt = exp && exp.status ? String(exp.status).toUpperCase() : "";
            var reportId = data._report_id;

            var items = [
                {
                    action: "rerun_link",
                    label: "Chạy lại trên Viewer",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polygon points="10 8 16 12 10 16 10 8"/></svg>'
                },
                {
                    action: "rerun",
                    label: "Xuất lại Excel",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M8 13h2"/><path d="M14 13h2"/><path d="M8 17h2"/><path d="M14 17h2"/></svg>'
                }
            ];

            if (exp && (expSt === "QUEUED" || expSt === "RUNNING")) {
                items.push({ divider: true });
                items.push({
                    action: "cancel",
                    label: "Hủy xuất file",
                    tone: "warn",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>'
                });
            } else if (exp && expSt === "FAILED") {
                items.push({ divider: true });
                items.push({
                    action: "retry",
                    label: "Thử lại xuất file",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/></svg>'
                });
            }

            if (this.canDelete && exp && (expSt === "DONE" || expSt === "FAILED" || expSt === "CANCELLED")) {
                items.push({ divider: true });
                items.push({
                    action: "delete",
                    label: "Xóa file export",
                    tone: "danger",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/></svg>'
                });
            }

            S.openFloatingMenu(MENU_ID, btnEl, rowId, items, function(action, id) {
                self.closeFloatingMenu();
                if (action === "rerun_link") {
                    if (reportId !== undefined && reportId !== null) {
                        window.location.href = "/reports/" + encodeURIComponent(String(reportId)) + "?rerun_from=" + encodeURIComponent(String(id));
                    }
                    return;
                }
                self.triggerRowAction(action, id);
            });
        },

        initOrUpdate: function(containerId, rowData, canDelete) {
            var container = document.getElementById(containerId);
            if (!container || typeof Tabulator === "undefined") return;
            var nextCanDelete = !!canDelete;
            if (
                this.table &&
                this.table.element &&
                this.table.element.isConnected &&
                this._container === container &&
                this.canDelete === nextCanDelete &&
                typeof this.table.replaceData === "function"
            ) {
                this.table.replaceData(rowData || []);
                return;
            }
            this.init(containerId, rowData, nextCanDelete);
        },

        init: function(containerId, rowData, canDelete) {
            var targetId = containerId || "report-runs-grid";
            var container = document.getElementById(targetId);
            if (!container || typeof Tabulator === "undefined") return;

            var self = this;
            this.canDelete = !!canDelete;
            this._container = container;
            this.closeFloatingMenu();
            S.bindFloatingMenuDismiss(this, MENU_ID, "[data-rruns-menu-btn]");

            var filterFn = function(ph) { return S.createHeaderInputFilter(ph); };

            this.coreColumnDefs = [
                {
                    title: "Thao tác",
                    field: "actions",
                    width: 115,
                    minWidth: 95,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerSort: false,
                    resizable: false,
                    formatter: function(cell) {
                        var data = cell.getData() || {};
                        var rid = data.id !== undefined && data.id !== null ? data.id : "";
                        var rptId = data._report_id !== undefined && data._report_id !== null ? data._report_id : "";
                        var rerunHref = "/reports/" + encodeURIComponent(String(rptId)) + "?rerun_from=" + encodeURIComponent(String(rid));
                        return '<div class="tab-actions-group">' +
                            '<a href="' + rerunHref + '" class="tab-icon-btn" title="Chạy lại với tham số này" aria-label="Chạy lại">' +
                            '<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                            '<circle cx="12" cy="12" r="10"></circle><polygon points="10 8 16 12 10 16 10 8"></polygon></svg></a>' +
                            '<button type="button" class="tab-icon-btn" data-rruns-action="rerun" data-rruns-id="' + self.escapeHtml(rid) + '" title="Xuất lại Excel chạy ngầm" aria-label="Xuất lại">' +
                            '<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                            '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"></path><path d="M14 2v4a2 2 0 0 0 2 2h4"></path>' +
                            '<path d="M8 13h2"></path><path d="M14 13h2"></path><path d="M8 17h2"></path><path d="M14 17h2"></path></svg></button>' +
                            '<button type="button" class="tab-icon-btn" data-rruns-menu-btn="1" data-rruns-id="' + self.escapeHtml(rid) + '" title="Thao tác khác" aria-label="Thao tác khác">' +
                            '<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                            '<circle cx="12" cy="12" r="1"></circle><circle cx="12" cy="5" r="1"></circle><circle cx="12" cy="19" r="1"></circle></svg></button></div>';
                    }
                },
                {
                    title: "Run",
                    field: "run",
                    width: 80,
                    minWidth: 65,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc #..."),
                    headerSort: true,
                    formatter: function(cell) {
                        return '<span class="rh-code tab-cell-code">' + self.escapeHtml(cell.getValue() || "") + "</span>";
                    }
                },
                {
                    title: "Báo cáo",
                    field: "report",
                    minWidth: 130,
                    widthGrow: 3,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc báo cáo..."),
                    headerSort: true,
                    formatter: function(cell) {
                        return '<div class="tab-cell-name-box"><div class="tab-cell-name">' + self.escapeHtml(cell.getValue() || "") + "</div></div>";
                    }
                },
                {
                    title: "Nhóm",
                    field: "category",
                    width: 105,
                    minWidth: 80,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Nhóm..."),
                    headerSort: true,
                    formatter: function(cell) {
                        return '<span class="tab-pill tab-pill-outline">' + self.escapeHtml(cell.getValue() || "—") + "</span>";
                    }
                },
                {
                    title: "Người chạy",
                    field: "runner",
                    width: 105,
                    minWidth: 75,
                    headerHozAlign: "center",
                    headerFilter: filterFn("User..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var v = cell.getValue();
                        return '<span class="tab-cell-muted">' + (v ? "@" + self.escapeHtml(v) : "—") + "</span>";
                    }
                },
                {
                    title: "Dòng",
                    field: "rows",
                    width: 85,
                    minWidth: 65,
                    hozAlign: "right",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Số..."),
                    headerSort: true,
                    formatter: function(cell) {
                        return '<span class="tab-cell-num">' + self.escapeHtml(cell.getValue() || "—") + "</span>";
                    }
                },
                {
                    title: "Trạng thái",
                    field: "status",
                    width: 120,
                    minWidth: 85,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: S.createSelectHeaderFilter(STATUS_OPTIONS),
                    headerFilterFunc: S.caseInsensitiveFilterFunc,
                    headerSort: true,
                    formatter: function(cell) {
                        var data = cell.getData() || {};
                        var code = String(data.status_code || "").toUpperCase();
                        var cls = code === "DONE"
                            ? "tab-status-active"
                            : (code === "RUNNING"
                                ? "tab-status-validated"
                                : (code === "FAILED" ? "tab-pill-red" : "tab-status-archived"));
                        return '<span class="tab-status-chip ' + cls + '">● ' + self.escapeHtml(cell.getValue() || code || "—") + "</span>";
                    }
                },
                {
                    title: "Bắt đầu",
                    field: "started",
                    width: 145,
                    minWidth: 110,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Ngày..."),
                    headerSort: true,
                    formatter: function(cell) {
                        return '<span class="tab-cell-muted">' + self.escapeHtml(cell.getValue() || "—") + "</span>";
                    }
                },
                {
                    title: "Kết thúc",
                    field: "finished",
                    width: 145,
                    minWidth: 110,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Ngày..."),
                    headerSort: true,
                    formatter: function(cell) {
                        return '<span class="tab-cell-muted">' + self.escapeHtml(cell.getValue() || "—") + "</span>";
                    }
                },
                {
                    title: "Tổng",
                    field: "duration",
                    width: 85,
                    minWidth: 65,
                    hozAlign: "right",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Giây..."),
                    headerSort: true,
                    formatter: function(cell) {
                        return '<span class="tab-cell-num">' + self.escapeHtml(cell.getValue() || "—") + "</span>";
                    }
                },
                {
                    title: "File",
                    field: "file",
                    width: 120,
                    minWidth: 90,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("File..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var data = cell.getData() || {};
                        var exp = data._export || null;
                        if (!exp) return '<span class="tab-cell-muted">—</span>';
                        var st = String(exp.status || "").toUpperCase();
                        if (st === "DONE") {
                            var href = "/download/report-export/" + encodeURIComponent(String(exp.id || ""));
                            return '<a href="' + href + '" target="_blank" rel="noopener" class="tab-pill tab-pill-teal" title="Tải file Excel">' +
                                '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                                '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/></svg> Tải file</a>';
                        }
                        if (st === "RUNNING") {
                            return '<span class="tab-pill tab-pill-blue">Đang xuất ' + self.escapeHtml(exp.progress_pct || 0) + "%</span>";
                        }
                        if (st === "QUEUED") {
                            return '<span class="tab-pill tab-pill-gray">Đang chờ</span>';
                        }
                        if (st === "FAILED") {
                            return '<span class="tab-pill tab-pill-red">Lỗi</span>';
                        }
                        if (st === "CANCELLED") {
                            return '<span class="tab-cell-muted">Đã hủy</span>';
                        }
                        return '<span class="tab-cell-muted">' + self.escapeHtml(st) + "</span>";
                    }
                },
                {
                    title: "Tham số",
                    field: "params",
                    width: 200,
                    minWidth: 130,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc tham số..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var v = cell.getValue() || "—";
                        var safe = self.escapeHtml(v);
                        return '<span class="rh-code" title="' + safe + '">' + safe + "</span>";
                    }
                }
            ];

            this.pickerBaseCols = [
                { field: "run", label: "Run", width: 80 },
                { field: "report", label: "Báo cáo", width: null },
                { field: "category", label: "Nhóm", width: 105 },
                { field: "runner", label: "Người chạy", width: 105 },
                { field: "rows", label: "Dòng", width: 85 },
                { field: "status", label: "Trạng thái", width: 120 },
                { field: "started", label: "Bắt đầu", width: 145 },
                { field: "finished", label: "Kết thúc", width: 145 },
                { field: "duration", label: "Tổng", width: 85 },
                { field: "file", label: "File", width: 120 },
                { field: "params", label: "Tham số", width: 200 }
            ];

            this._syncBaseColumnDefs();
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.mountColumnPicker(this, this.colPickerPrefix, this.pickerBaseCols, []);
            }

            if (this.table) {
                try { this.table.destroy(); } catch (e) {}
                this.table = null;
            }
            container.innerHTML = "";

            if (!container._rh_rruns_actions_bound) {
                container._rh_rruns_actions_bound = true;
                container.addEventListener("click", function(e) {
                    var actBtn = e.target && e.target.closest ? e.target.closest("[data-rruns-action]") : null;
                    if (actBtn) {
                        e.stopPropagation();
                        self.triggerRowAction(actBtn.getAttribute("data-rruns-action"), actBtn.getAttribute("data-rruns-id"));
                        return;
                    }
                    var menuBtn = e.target && e.target.closest ? e.target.closest("[data-rruns-menu-btn]") : null;
                    if (menuBtn) {
                        e.stopPropagation();
                        var id = menuBtn.getAttribute("data-rruns-id");
                        var row = null;
                        if (self.table && typeof self.table.getRow === "function") {
                            try {
                                var r = self.table.getRow(Number(id) || id);
                                row = r ? r.getData() : null;
                            } catch (err) {}
                        }
                        self.openFloatingMenu(menuBtn, id, row);
                    }
                });
            }

            this.table = new Tabulator("#" + targetId, {
                data: rowData || [],
                columns: this.baseColumnDefs.slice(),
                height: "100%",
                layout: "fitColumns",
                movableColumns: true,
                resizableColumnFit: true,
                resizableColumnGuide: true,
                headerFilterLiveFilter: true,
                placeholder: "Chưa có run nào. Chạy một báo cáo ở Trung tâm báo cáo để xem lịch sử tại đây.",
                pagination: false,
                persistence: false
            });

            this.table.on("tableBuilt", function() {
                try {
                    var views = self.getViews();
                    var targetView = self.activeViewId
                        ? views.find(function(v) { return v.id === self.activeViewId; })
                        : null;
                    if (!targetView) {
                        targetView = views.find(function(v) { return v.isDefault; }) || views[0];
                    }
                    if (targetView) {
                        self.activeViewId = targetView.id;
                        self.applyLayoutDirectly(mergeRunsLayout(self, targetView.layout));
                    }
                    if (window.ReconTabulatorDFF) {
                        window.ReconTabulatorDFF.mountColumnPicker(self, self.colPickerPrefix, self.pickerBaseCols, []);
                    }
                    self.refreshToolbarUI(self.activeViewId);

                    var redrawFn = function() {
                        if (self.table && self.table.element && self.table.element.isConnected && self.table.element.offsetParent !== null) {
                            try {
                                self.table.redraw(true);
                            } catch (e) {}
                        }
                    };
                    S.bindResizeAndSidebarRedraw(self, container, "_rh_rruns_tab_bound", redrawFn);
                    setTimeout(redrawFn, 100);
                } catch (err) {
                    console.warn("[reportRunsViews] Lỗi tableBuilt:", err);
                }
            });

            S.bindColumnMoveResizeNotify(this, MENU_ID);
        },

        getCurrentColumnLayout: function() {
            return S.getCurrentColumnLayout(this.table);
        },

        applyLayoutDirectly: function(layout) {
            if (!this.table || !layout || !this.baseColumnDefs) return;
            var self = this;
            try {
                var items = S.normalizeLayoutItems(layout);
                if (!items.length) return;
                var reordered = S.reconcileColumns(this.baseColumnDefs, items, {
                    growField: "report",
                    canRestoreWidth: function(f) { return f !== "actions"; }
                });
                this.table.setColumns(reordered);
                var redraw = function() {
                    if (self.table && self.table.element && self.table.element.isConnected && self.table.element.offsetParent !== null) {
                        try {
                            self.table.redraw(true);
                        } catch (e) {}
                    }
                };
                setTimeout(redraw, 50);
                setTimeout(redraw, 150);
            } catch (err) {
                console.warn("[reportRunsViews] Layout setColumns error:", err);
            }
        },

        saveCurrentView: savedViewMixin.saveCurrentView,
        applyView: savedViewMixin.applyView,

        resetToDefault: function() {
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.clearVisibilityOverrides(this.colPickerPrefix);
                window.ReconTabulatorDFF.mountColumnPicker(this, this.colPickerPrefix, this.pickerBaseCols, []);
            }
            this._syncBaseColumnDefs();
            if (this.table && this.baseColumnDefs) {
                this.applyLayoutDirectly(this.getDefaultLayout());
                this.showStatusNotification("Đã khôi phục vị trí cột mặc định.");
            }
        }
    };

    Object.assign(ctrl, savedViewMixin);
    window.reportRunsViews = ctrl;
})();
