/**
 * ReconHub - Tabulator Controller cho Report Studio Center (/report-studio)
 * Phong cách Fluent Compact + Oracle APEX Interactive Grid (task 110).
 */

(function() {
    var S = window.ReconTabulatorShared;
    var MENU_ID = "rs-floating-action-menu";
    var STATUS_OPTIONS = [
        { value: "DRAFT", label: "Bản nháp" },
        { value: "DRY_RUN_OK", label: "Đã kiểm tra" },
        { value: "ACTIVE", label: "Đang phát hành" },
        { value: "ARCHIVED", label: "Đã lưu trữ" }
    ];

    function mergeExtLayout(instance, rawLayout) {
        if (window.ReconTabulatorDFF) {
            return window.ReconTabulatorDFF.mergeControllerLayout(
                instance.dffPrefix,
                rawLayout,
                instance.pickerBaseCols,
                instance.allExtCols,
                { actionsPosition: "left", actionsWidth: 110, hasDff: instance.hasDff }
            );
        }
        return rawLayout;
    }

    var savedViewMixin = S.createSavedViewMethods({
        selectId: "rs-view-select",
        notifyId: "rs-grid-notification",
        fallbackViewName: "View cá nhân",
        getInitialDefaultLayout: function(instance) {
            return instance._getBaseDefaultLayout();
        },
        prepareViewLayout: mergeExtLayout
    });

    var ctrl = {
        table: null,
        storageKey: "reconhub_report_studio_views",
        dffPrefix: "rs",
        colPickerPrefix: "rs",
        pickerBaseCols: [],
        coreColumnDefs: null,
        baseColumnDefs: null,
        activeViewId: null,
        resizeObserver: null,
        isAdmin: false,
        modelOptions: [],
        allExtCols: [],
        extColumns: [],
        hasDff: false,
        _headerFilterFn: null,
        _container: null,
        _docClickBound: false,

        escapeHtml: function(str) {
            return S.escapeHtml(str);
        },

        _getBaseDefaultLayout: function() {
            return [
                { field: "actions", width: 110 },
                { field: "code", width: 155 },
                { field: "name", width: null },
                { field: "model_code", width: 150 },
                { field: "version_label", width: 90 },
                { field: "visual_count", width: 80 },
                { field: "status", width: 130 }
            ];
        },

        getDefaultLayout: function() {
            return mergeExtLayout(this, this._getBaseDefaultLayout());
        },

        _syncBaseColumnDefs: function() {
            var coreList = Array.isArray(this.coreColumnDefs) ? this.coreColumnDefs : [];
            this.baseColumnDefs = window.ReconTabulatorDFF
                ? window.ReconTabulatorDFF.buildVisibleColumnDefs(
                    this.dffPrefix,
                    coreList,
                    this.pickerBaseCols,
                    this.allExtCols,
                    {
                        filterFn: this._headerFilterFn,
                        hasDff: this.hasDff,
                        globalControllerExpr: "window.reportStudioTabulator"
                    }
                )
                : coreList.slice();
        },

        syncPickerColumnsBeforeApply: function() {
            this._syncBaseColumnDefs();
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.mountColumnPicker(this, this.dffPrefix, this.pickerBaseCols, this.allExtCols);
            }
        },

        rebuildColumns: function() {
            if (!this.table) return;
            this._syncBaseColumnDefs();
            var currentLayout = this.getCurrentColumnLayout() || this._getBaseDefaultLayout();
            this.applyLayoutDirectly(mergeExtLayout(this, currentLayout));
        },

        rebuildExtColumns: function() {
            this.rebuildColumns();
        },

        closeFloatingMenu: function() {
            S.closeFloatingMenu(MENU_ID);
        },

        triggerRowAction: function(action, rowId) {
            S.triggerRowAction("rs-row-action-trigger", MENU_ID, action, rowId);
        },

        openFloatingMenu: function(btnEl, rowId, rowData) {
            var self = this;
            var isArchived = !!(rowData && rowData.is_archived);
            var canPublish = !!(rowData && rowData.can_publish);
            var items = [
                {
                    action: "view",
                    label: "Xem",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/><circle cx="12" cy="12" r="3"/></svg>'
                },
                {
                    action: "clone",
                    label: "Nhân bản",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>'
                }
            ];
            if (canPublish) {
                items.push({
                    action: "publish",
                    label: "Phát hành",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 14.899A7 7 0 1 1 15.71 8h1.79a4.5 4.5 0 0 1 2.5 8.242"/><path d="M12 12v9"/><path d="m16 16-4-4-4 4"/></svg>'
                });
            }
            items.push({
                action: "impact",
                label: "Ảnh hưởng",
                icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M13 6h3a2 2 0 0 1 2 2v7"/><path d="M11 18H8a2 2 0 0 1-2-2V9"/></svg>'
            });
            if (!isArchived) {
                items.push({ divider: true });
                items.push({
                    action: "archive",
                    label: "Lưu trữ",
                    tone: "warn",
                    icon: '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="5" x="2" y="3" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8"/><path d="M10 12h4"/></svg>'
                });
            }
            S.openFloatingMenu(MENU_ID, btnEl, rowId, items, function(action, id) {
                self.triggerRowAction(action, id);
            });
        },

        init: function(containerId, rowData, isAdmin, modelOptions, extColumns) {
            var container = document.getElementById(containerId);
            if (!container || typeof Tabulator === "undefined") return;

            var self = this;
            this.isAdmin = !!isAdmin;
            this.modelOptions = Array.isArray(modelOptions) ? modelOptions : [];
            this.allExtCols = Array.isArray(extColumns) ? extColumns : [];
            this.extColumns = this.allExtCols;
            this.hasDff = this.allExtCols.length > 0 || (Array.isArray(rowData) && rowData.some(function(r) { return !!(r && r.has_dff); }));
            this._container = container;
            this.closeFloatingMenu();
            S.bindFloatingMenuDismiss(this, MENU_ID, "[data-rs-menu-btn]");

            var filterFn = function(ph) { return S.createHeaderInputFilter(ph); };
            this._headerFilterFn = filterFn;

            this.coreColumnDefs = [
                {
                    title: "Thao tác",
                    field: "actions",
                    width: 110,
                    minWidth: 85,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerSort: false,
                    resizable: false,
                    formatter: function(cell) {
                        var id = (cell.getData() && cell.getData().id) || "";
                        return '<div class="tab-actions-group">' +
                            '<a href="/report-studio/' + encodeURIComponent(String(id)) + '" class="tab-icon-btn" title="Thiết kế" aria-label="Thiết kế">' +
                            '<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                            '<path d="M12 20h9"></path><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"></path></svg></a>' +
                            '<button type="button" class="tab-icon-btn" data-rs-menu-btn="1" data-rs-id="' + self.escapeHtml(id) + '" title="Thao tác khác" aria-label="Thao tác khác">' +
                            '<svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                            '<circle cx="12" cy="12" r="1"></circle><circle cx="12" cy="5" r="1"></circle><circle cx="12" cy="19" r="1"></circle></svg></button></div>';
                    }
                },
                {
                    title: "Mã báo cáo",
                    field: "code",
                    width: 155,
                    minWidth: 80,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc mã..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var data = cell.getData() || {};
                        return '<a href="/report-studio/' + encodeURIComponent(String(data.id || "")) + '" class="rh-code tab-cell-code">' +
                            self.escapeHtml(cell.getValue() || "") + "</a>";
                    }
                },
                {
                    title: "Tên báo cáo",
                    field: "name",
                    minWidth: 80,
                    widthGrow: 3,
                    headerHozAlign: "center",
                    headerFilter: filterFn("Lọc tên..."),
                    headerSort: true,
                    formatter: function(cell) {
                        return '<div class="tab-cell-name-box"><div class="tab-cell-name">' + self.escapeHtml(cell.getValue() || "") + "</div></div>";
                    }
                },
                {
                    title: "Semantic Model",
                    field: "model_code",
                    width: 150,
                    minWidth: 90,
                    headerHozAlign: "center",
                    headerFilter: S.createSelectHeaderFilter(function() { return self.modelOptions; }),
                    headerFilterFunc: function(headerValue, rowValue) {
                        return !headerValue || String(rowValue) === String(headerValue);
                    },
                    headerSort: true,
                    formatter: function(cell) {
                        return '<span class="tab-cell-code">' + self.escapeHtml(cell.getValue() || "—") + "</span>";
                    }
                },
                {
                    title: "Phiên bản",
                    field: "version_label",
                    width: 90,
                    minWidth: 70,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Ver..."),
                    headerSort: true,
                    formatter: function(cell) {
                        return '<span class="tab-pill tab-pill-outline">' + self.escapeHtml(cell.getValue() || "—") + "</span>";
                    }
                },
                {
                    title: "Visual",
                    field: "visual_count",
                    width: 80,
                    minWidth: 70,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: filterFn("Số..."),
                    headerSort: true,
                    formatter: function(cell) {
                        var n = Number(cell.getValue() || 0);
                        return '<span class="' + (n > 0 ? "tab-pill tab-pill-blue" : "tab-pill tab-pill-gray") + '">' + n + " visual</span>";
                    }
                },
                {
                    title: "Trạng thái",
                    field: "status",
                    width: 130,
                    minWidth: 85,
                    hozAlign: "center",
                    headerHozAlign: "center",
                    headerFilter: S.createSelectHeaderFilter(STATUS_OPTIONS),
                    headerFilterFunc: S.caseInsensitiveFilterFunc,
                    headerSort: true,
                    formatter: function(cell) {
                        var data = cell.getData() || {};
                        var val = String(cell.getValue() || "DRAFT").toUpperCase();
                        var cls = val === "ACTIVE" ? "tab-status-active" : (val === "DRY_RUN_OK" ? "tab-status-validated" : (val === "ARCHIVED" ? "tab-status-archived" : "tab-status-draft"));
                        return '<span class="tab-status-chip ' + cls + '">● ' + self.escapeHtml(data.status_label || val) + "</span>";
                    }
                }
            ];

            this.pickerBaseCols = [
                { field: "code", label: "Mã báo cáo", width: 155 },
                { field: "name", label: "Tên báo cáo", width: null },
                { field: "model_code", label: "Semantic Model", width: 150 },
                { field: "version_label", label: "Phiên bản", width: 90 },
                { field: "visual_count", label: "Visual", width: 80 },
                { field: "status", label: "Trạng thái", width: 130 }
            ];
            this._syncBaseColumnDefs();
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.mountColumnPicker(this, this.dffPrefix, this.pickerBaseCols, this.allExtCols);
            }

            if (this.table) {
                try { this.table.destroy(); } catch (e) {}
                this.table = null;
            }
            container.innerHTML = "";

            if (!container._rh_actions_bound) {
                container._rh_actions_bound = true;
                container.addEventListener("click", function(e) {
                    var menuBtn = e.target && e.target.closest ? e.target.closest("[data-rs-menu-btn]") : null;
                    if (menuBtn) {
                        e.stopPropagation();
                        var id = menuBtn.getAttribute("data-rs-id");
                        var row = null;
                        if (self.table) {
                            try {
                                var r = self.table.getRow(id);
                                row = r ? r.getData() : null;
                            } catch (err) {}
                        }
                        self.openFloatingMenu(menuBtn, id, row);
                    }
                });
            }

            this.table = new Tabulator("#" + containerId, {
                data: rowData || [],
                columns: this.baseColumnDefs.slice(),
                height: "100%",
                layout: "fitColumns",
                movableColumns: true,
                resizableColumnFit: true,
                resizableColumnGuide: true,
                headerFilterLiveFilter: true,
                placeholder: "Không có dữ liệu phù hợp",
                pagination: true,
                paginationSize: 20,
                paginationSizeSelector: [10, 20, 50, 100],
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
                    if (targetView && targetView.layout) {
                        self.activeViewId = targetView.id;
                        self.applyLayoutDirectly(mergeExtLayout(self, targetView.layout));
                    }
                    if (window.ReconTabulatorDFF) {
                        window.ReconTabulatorDFF.mountColumnPicker(self, self.dffPrefix, self.pickerBaseCols, self.allExtCols);
                    }
                    self.refreshToolbarUI(self.activeViewId);

                    var redrawFn = function() {
                        if (self.table && self.table.element && self.table.element.isConnected && self.table.element.offsetParent !== null) {
                            try {
                                self.table.redraw(true);
                            } catch (e) {}
                        }
                    };
                    S.bindResizeAndSidebarRedraw(self, container, "_rh_rs_tab_bound", redrawFn);
                    setTimeout(redrawFn, 100);
                } catch (err) {
                    console.warn("[reportStudioTabulator] Lỗi tableBuilt:", err);
                }
            });

            this.table.on("dataFiltered", function(filters) {
                if (!window.dash_clientside || typeof window.dash_clientside.set_props !== "function") return;
                try {
                    var searchVal = "";
                    var statusVal = "";
                    var modelVal = "";
                    (filters || []).forEach(function(f) {
                        if (f.field === "status" && f.value) statusVal = String(f.value);
                        else if (f.field === "model_code" && f.value) modelVal = String(f.value);
                        else if ((f.field === "name" || f.field === "code") && f.value && !searchVal) searchVal = String(f.value);
                    });
                    window.dash_clientside.set_props("rs-filter-search", { value: searchVal });
                    window.dash_clientside.set_props("rs-filter-status", { value: statusVal });
                    window.dash_clientside.set_props("rs-filter-model", { value: modelVal });
                } catch (e) {}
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
                    growField: "name",
                    canRestoreWidth: function(f) { return f !== "actions" && f !== "dff_open"; }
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
                console.warn("[reportStudioTabulator] Layout setColumns error:", err);
            }
        },

        saveCurrentView: savedViewMixin.saveCurrentView,
        applyView: savedViewMixin.applyView,

        resetToDefault: function() {
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.clearVisibilityOverrides(this.dffPrefix);
                window.ReconTabulatorDFF.mountColumnPicker(this, this.dffPrefix, this.pickerBaseCols, this.allExtCols);
            }
            this._syncBaseColumnDefs();
            if (this.table && this.baseColumnDefs) {
                this.applyLayoutDirectly(this.getDefaultLayout());
                this.showStatusNotification("Đã khôi phục vị trí cột mặc định.");
            }
        },

        resetDefault: function() {
            this.resetToDefault();
        }
    };

    Object.assign(ctrl, savedViewMixin);
    window.reportStudioTabulator = ctrl;
})();
